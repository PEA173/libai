"""
Evidence Graph — Work 粒度证据图谱 + Claim ↔ Evidence 完整绑定

结构：
Work
 ├─ title / author / status / word_count / rank / popularity
 └─ evidence[]: {field, source, url, extracted_fact, supports[], confidence, fetch_status}

原则：
- 每一个最终字段都必须能追溯到证据
- snippet 只能是候选线索，不能默认作为最终事实证据
- 页面无法访问 → fetch_failed → 尝试替代来源 → 不得伪造字段
- 彻底解决"有 URL 但没有证据归因"的假 Evidence
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class FieldEvidence:
    field: str  # title/author/status/word_count/rank/popularity/category/platform
    source: str  # 域名或平台名
    url: str
    extracted_fact: str  # 从原始页提取的原文片段
    supports: List[str] = field(default_factory=list)  # 支持的声明
    confidence: float = 0.0
    fetch_status: str = "ok"  # ok | fetch_failed | snippet_only
    evidence_type: str = "FACT"  # FACT / INFERENCE / OPINION
    # V3：证据自描述（帮助判断可信度/发现冲突/支持回答，非门禁）
    page_title: str = ""
    retrieved_at: str = ""
    fact: str = ""  # 结构化事实值（如作者名/状态/字数文本），为空则取 extracted_fact


@dataclass
class WorkEvidenceGraph:
    work_id: str  # 归一化标题
    title: str
    fields: Dict[str, Any] = field(default_factory=dict)  # title/author/status/word_count/...
    evidence: List[FieldEvidence] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    completeness: float = 0.0
    fetch_status: str = "ok"

    def evidence_for(self, fld: str) -> List[FieldEvidence]:
        return [e for e in self.evidence if e.field == fld]

    def has_valid_evidence(self, fld: str) -> bool:
        """该字段是否存在有效证据（FACT 且 confidence>=0.5，且非 snippet_only）"""
        for e in self.evidence_for(fld):
            if e.fetch_status == "fetch_failed":
                continue
            if e.evidence_type == "FACT" and e.confidence >= 0.5 and e.extracted_fact:
                return True
        return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "work_id": self.work_id,
            "title": self.title,
            "fields": dict(self.fields),
            "evidence": [
                {
                    "field": e.field,
                    "source": e.source,
                    "url": e.url,
                    "page_title": e.page_title,
                    "retrieved_at": e.retrieved_at,
                    "fact": e.fact or e.extracted_fact[:300],
                    "extracted_fact": e.extracted_fact[:300],
                    "supports": e.supports,
                    "confidence": e.confidence,
                    "fetch_status": e.fetch_status,
                    "evidence_type": e.evidence_type,
                }
                for e in self.evidence
            ],
            "conflicts": list(self.conflicts),
            "completeness": self.completeness,
            "fetch_status": self.fetch_status,
        }


def _norm_title(t: str) -> str:
    return (t or "").strip().lower().replace("《", "").replace("》", "")


def build_work_graph(candidate, evidence=None, verdict=None) -> WorkEvidenceGraph:
    """从 Candidate(+Evidence+Verdict) 构建单作品证据图谱"""
    from urllib.parse import urlparse
    title = getattr(candidate, "title", "") or ""
    meta = getattr(candidate, "metadata", None) or {}
    url = getattr(candidate, "url", "") or ""
    try:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
    except Exception:
        host = url[:40]

    fetch_failed = meta.get("fetch_status") == "fetch_failed" or meta.get("fetch_failed") is True
    has_structured = bool(meta.get("has_structured")) and bool(meta.get("original_page"))
    snippet_only = not has_structured

    fields: Dict[str, Any] = {
        "title": title or None,
        "author": getattr(candidate, "author", "") or meta.get("author"),
        "status": meta.get("status"),
        "status_raw": meta.get("status_raw"),
        "normalized_status": meta.get("normalized_status", "UNKNOWN"),
        "word_count": meta.get("word_count"),
        "word_count_text": meta.get("word_count_text"),
        "platform": meta.get("platform"),
        "category": meta.get("category"),
    }
    # popularity
    for k in ("heat", "monthly_tickets", "collection", "recommend"):
        if meta.get(k) is not None:
            fields.setdefault("popularity", {})[k] = meta[k]
            fields["popularity_raw"] = meta.get(k)

    ev_list: List[FieldEvidence] = []
    original = meta.get("original_page", "") or ""

    def _fact_snippet(keywords: List[str], fallback: str) -> str:
        if original:
            for kw in keywords:
                idx = original.find(kw)
                if idx >= 0:
                    return original[max(0, idx - 60): idx + 80].strip()
            return original[:300].strip()
        return (fallback or "")[:300]

    # 每字段绑定证据
    field_conf = {
        "title": 0.95 if has_structured else 0.6,
        "author": 0.95 if (has_structured and fields.get("author")) else 0.5,
        "status": 0.95 if (has_structured and fields.get("status")) else 0.5,
        "word_count": 0.95 if (has_structured and fields.get("word_count") is not None) else 0.5,
        "category": 0.9 if (has_structured and fields.get("category")) else 0.5,
        "platform": 0.9 if fields.get("platform") else 0.5,
        "popularity": 0.85 if fields.get("popularity") else 0.4,
    }
    field_kw = {
        "title": [title[:6] if title else "标题"],
        "author": ["作者", fields.get("author", "") or "作者"],
        "status": ["连载", "完结", "完本", fields.get("status_raw", "") or "状态"],
        "word_count": ["万字", fields.get("word_count_text", "") or "字数"],
        "category": ["分类", "都市", "高武", fields.get("category", "") or "题材"],
        "platform": [fields.get("platform", "") or "平台"],
        "popularity": ["热度", "月票", "收藏", "推荐票"],
    }

    for fld in ["title", "author", "status", "word_count", "category", "platform", "popularity"]:
        val = fields.get(fld)
        # popularity 为 dict 时判断非空
        is_missing = (val is None) or (val == "") or (isinstance(val, dict) and len(val) == 0)
        if is_missing and fld in ("popularity",):
            continue  # 热度缺失不强制建证据
        if is_missing and fld not in ("author", "status", "word_count", "title"):
            continue
        if fetch_failed:
            ev_list.append(FieldEvidence(
                field=fld, source=host or "unknown", url=url,
                extracted_fact="", supports=[f"{title}:{fld}"],
                confidence=0.0, fetch_status="fetch_failed", evidence_type="INFERENCE",
            ))
        elif snippet_only:
            # snippet 仅线索：INFERENCE，低置信
            ev_list.append(FieldEvidence(
                field=fld, source=host or "unknown", url=url,
                extracted_fact=(getattr(candidate, "snippet", "") or "")[:300],
                supports=[f"{title}:{fld}"],
                confidence=0.5 if fld == "title" else 0.4,
                fetch_status="snippet_only", evidence_type="INFERENCE",
            ))
        else:
            ev_list.append(FieldEvidence(
                field=fld, source=host or "unknown", url=url,
                extracted_fact=_fact_snippet(field_kw.get(fld, []), getattr(candidate, "snippet", "")),
                supports=[f"{title}:{fld}"],
                confidence=field_conf.get(fld, 0.6),
                fetch_status="ok", evidence_type="FACT" if field_conf.get(fld, 0) >= 0.85 else "INFERENCE",
            ))

    # V3：填充证据自描述（page_title / retrieved_at / fact）
    import time as _time
    _now = _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime())
    _fact_val = {
        "title": title or "",
        "author": str(fields.get("author") or ""),
        "status": str(fields.get("status_raw") or fields.get("status") or ""),
        "word_count": str(fields.get("word_count_text") or (fields.get("word_count") if fields.get("word_count") is not None else "")),
        "category": str(fields.get("category") or ""),
        "platform": str(fields.get("platform") or ""),
        "popularity": str(fields.get("popularity_raw") or ""),
    }
    for _e in ev_list:
        try:
            if not _e.page_title:
                _e.page_title = title or ""
            if not _e.retrieved_at:
                _e.retrieved_at = _now
            if not _e.fact:
                _e.fact = _fact_val.get(_e.field, "") or _e.extracted_fact[:200]
        except Exception as exc:
            logger.debug("[evidence_graph] Suppressed: %s", exc)

    # 完整度：author/status/word_count 三字段有效证据占比
    required = ["author", "status", "word_count"]
    tmp = WorkEvidenceGraph(work_id=_norm_title(title) or url, title=title, fields=fields, evidence=ev_list,
                            fetch_status="fetch_failed" if fetch_failed else ("snippet_only" if snippet_only else "ok"))
    valid = sum(1 for f in required if tmp.has_valid_evidence(f))
    tmp.completeness = round(valid / len(required), 3) if required else 1.0
    return tmp


def build_claim_evidence_map(graphs: List[WorkEvidenceGraph]) -> Dict[str, List[Dict[str, Any]]]:
    """
    Claim ↔ Evidence 映射：每个最终声明必须有有效证据。
    key: claim_id 如 "《书名》:author"，value: evidence 列表
    """
    cmap: Dict[str, List[Dict[str, Any]]] = {}
    for g in graphs:
        for e in g.evidence:
            if e.fetch_status == "fetch_failed":
                continue
            if e.evidence_type != "FACT" or e.confidence < 0.5:
                continue
            if not e.extracted_fact:
                continue
            cid = f"{g.title}:{e.field}"
            cmap.setdefault(cid, []).append({
                "source": e.source,
                "url": e.url,
                "extracted_fact": e.extracted_fact[:300],
                "supports": e.supports,
                "confidence": e.confidence,
                "evidence_type": e.evidence_type,
            })
    return cmap


def find_unsupported_claims(graphs: List[WorkEvidenceGraph], required_fields: Optional[List[str]] = None) -> List[str]:
    """返回没有有效证据支持的声明 ID 列表（用于 Gate 阻断）"""
    required_fields = required_fields or ["author", "status", "word_count"]
    unsupported: List[str] = []
    for g in graphs:
        for fld in required_fields:
            if fld == "title":
                continue
            if g.fields.get(fld) is None or g.fields.get(fld) == "":
                # 字段本身缺失 → 未支持
                unsupported.append(f"{g.title}:{fld}")
            elif not g.has_valid_evidence(fld):
                unsupported.append(f"{g.title}:{fld}")
    return unsupported
