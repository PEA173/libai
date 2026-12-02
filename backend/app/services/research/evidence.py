"""
Evidence Binding - 每条候选绑定证据，区分 FACT/INFERENCE/OPINION
"""
from typing import List, Dict, Any
from urllib.parse import urlparse
from .models import Candidate, Evidence, FilterVerdict

def canonical_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        # 去掉 www.
        if host.startswith("www."):
            host = host[4:]
        return host
    except:
        return url

def deduce_source_type(url: str, title: str = "") -> str:
    domain = canonical_domain(url)
    # 官方优先
    if any(d in domain for d in ["qidian.com", "fanqienovel.com", "docs.python.org", "rfc-editor.org", "python.org"]):
        return "官方"
    if any(d in domain for d in ["arxiv.org", "nature.com", "ieee.org"]):
        return "权威机构"
    if any(d in domain for d in ["zhihu.com", "sohu.com", "csdn.net", "juejin.cn", "tencent.com"]):
        return "专业媒体"
    if any(d in domain for d in ["reddit.com", "tieba.baidu.com", "douban.com"]):
        return "社区"
    return "网络"

def build_evidence(candidate: Candidate, verdict: FilterVerdict, claim: str = "") -> Evidence:
    # V2 + GPT-like：FACT 必须绑定原始页面证据，snippet 仅作线索
    # fetch_failed → 明确低可信 INFERENCE，不得伪造；有URL无归因视为假 Evidence（低置信）
    meta = candidate.metadata or {}
    _fetch = meta.get("fetch_status")
    if _fetch == "fetch_failed":
        # 页面无法访问：已标记，需替代来源，不得作为 FACT
        _sup = (candidate.snippet or "")[:200]
        _sup = f"[fetch_failed 页面无法访问，仅线索] {_sup}" if _sup else "[fetch_failed 页面无法访问，无可用证据]"
        _conf = 0.2 if verdict.result.value == "UNKNOWN" else 0.2
        _type = "INFERENCE"
        if "我认为" in _sup or "觉得" in _sup:
            _type = "OPINION"
        return Evidence(
            claim=claim or candidate.title,
            source_url=candidate.url,
            source_type=deduce_source_type(candidate.url, candidate.title),
            supporting_text=_sup[:400],
            confidence=_conf,
            evidence_type=_type
        )
    # 优先使用原始页面中的结构化证据
    if meta.get("has_structured") and meta.get("original_page"):
        # 从原始页提取最相关的证据片段：优先展示 字数/状态/分类
        original = meta["original_page"]
        # 截取包含关键字段的片段
        snippet_candidates = []
        for kw in ["万字", "连载", "完结", "作者", "都市", "高武"]:
            idx = original.find(kw)
            if idx >= 0:
                snippet_candidates.append(original[max(0, idx-60): idx+80])
        if snippet_candidates:
            supporting = " | ".join(snippet_candidates)[:400]
        else:
            supporting = original[:400]
        # 若结构化字段完整，则高置信 FACT
        has_struct = any(meta.get(k) is not None for k in ["word_count", "status", "category", "author"])
        if verdict.result.value == "PASS" and has_struct:
            conf = 0.95
            ev_type = "FACT"
        elif verdict.result.value == "PASS":
            conf = 0.85
            ev_type = "FACT"
        else:
            conf = 0.5 if verdict.result.value == "UNKNOWN" else 0.0
            ev_type = "INFERENCE" if verdict.result.value == "UNKNOWN" else "FACT"
    else:
        # 回退：无结构化页，snippet 仅为 INFERENCE
        supporting = candidate.snippet[:300] if candidate.snippet else candidate.raw_text[:300]
        if verdict.result.value == "UNKNOWN":
            conf = 0.5
            ev_type = "INFERENCE"
        elif verdict.result.value == "PASS":
            # 无原始页的 PASS 只能为 INFERENCE（禁止高置信）
            conf = 0.6
            ev_type = "INFERENCE"
        else:
            conf = 0.0
            ev_type = "FACT"
        if "我认为" in supporting or "觉得" in supporting:
            ev_type = "OPINION"

    return Evidence(
        claim=claim or candidate.title,
        source_url=candidate.url,
        source_type=deduce_source_type(candidate.url, candidate.title),
        supporting_text=supporting,
        confidence=conf,
        evidence_type=ev_type
    )

def dedup_sources(candidates: List[Candidate]) -> List[Dict[str, str]]:
    """
    基于 canonical_domain 去重，返回去重后来源列表
    """
    seen = set()
    result = []
    for cand in candidates:
        dom = canonical_domain(cand.url or "")
        if not dom:
            continue
        if dom not in seen:
            seen.add(dom)
            result.append({
                "url": cand.url,
                "title": cand.title[:40],
                "type": deduce_source_type(cand.url, cand.title),
                "domain": dom
            })
    return result

def count_independent_sources(evidence_list: List[Evidence]) -> int:
    domains = set(canonical_domain(e.source_url) for e in evidence_list if e.source_url)
    return len(domains)
