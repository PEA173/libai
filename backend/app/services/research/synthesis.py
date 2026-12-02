"""
Answer Synthesizer — V3 §二/§五：基于最佳证据直接回答
- 只返回对应 AI 对话，绝不写回创作数据（写回禁令由 context 层保证）
- 预算耗尽 / 证据不足时仍正常回答，并明确哪些内容无法确认
- 不得编造；无法确认必须明确说“未找到可靠证据”
- 本模块不做门禁（不限 PASS/FAIL/BLOCK），只做证据整理
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import List, Dict, Any


UNVERIFIABLE_MARKERS = ["未找到可靠证据", "无法确认", "信息不足"]


def build_answer_context(verified: List[Dict[str, Any]], unverified: List[Dict[str, Any]], intent=None,
                         conflict_resolutions: List[Dict[str, Any]] = None,
                         status: str = "DONE") -> str:
    """V3：把研究结果整理为可直接回答的上下文：最佳证据＋冲突说明＋无法确认项"""
    lines: List[str] = []
    lines.append("【回答要求】基于下面【研究结果】直接回答用户问题。")
    lines.append("如实引用已验证事实；不得编造；无法确认的内容必须明确说“未找到可靠证据”。")
    lines.append("")
    if verified:
        lines.append("【已验证事实】（仅这些可进入最终答案，每条均有证据绑定）")
        for idx, item in enumerate(verified, 1):
            cand = item.get("candidate")
            ev = item.get("evidence")
            meta = getattr(cand, "metadata", None) or {}
            graph = item.get("evidence_graph")
            ginfo = ""
            if graph is not None:
                try:
                    ginfo = f" 证据完整度:{graph.completeness:.2f}"
                except Exception as exc:
                    logger.debug("[ResearchSynthesis] Suppressed: %s", exc)
            _author = (getattr(cand, "author", "") or "") or (meta.get("author") or "")
            _author_txt = f" 作者:{_author}" if _author else " 作者:未找到可靠证据"
            lines.append(
                f"{idx}. 《{getattr(cand, 'title', '?')}》"
                f"{_author_txt}"
                f" | 状态:{meta.get('status_raw') or meta.get('status') or '未找到可靠证据'}"
                f" | 字数:{meta.get('word_count_text') or ('未知（未找到可靠证据）' if meta.get('word_count') is None else str(meta.get('word_count')))}"
                f" | 平台:{meta.get('platform') or '未知'}"
                f" | 来源:{getattr(cand, 'url', '')}{ginfo}"
            )
            if ev is not None:
                lines.append(f"   证据({getattr(ev, 'evidence_type', '')},置信{getattr(ev, 'confidence', 0):.2f}): {getattr(ev, 'supporting_text', '')[:200]}")
    else:
        lines.append("【已验证事实】无（本次研究未获得有效证据，不得编造任何作品细节）")
    lines.append("")
    if conflict_resolutions:
        lines.append("【冲突裁决（已自动验证，请如实转述，勿当作定论隐瞒分歧）】")
        for r in conflict_resolutions[:5]:
            try:
                state = "已解决" if r.get("resolved") else "仍存在分歧"
                lines.append(f"- 《{r.get('title')}》{r.get('field')}：{state}，当前判断 {r.get('chosen')}（{r.get('reason')}）")
            except Exception as exc:
                logger.debug("[ResearchSynthesis] Suppressed: %s", exc)
        lines.append("")
    if unverified:
        lines.append("【无法确认项（回答中必须明确标注“未找到可靠证据”，不得编造）】")
        for item in unverified[:5]:
            cand = item.get("candidate")
            verdict = item.get("verdict")
            lines.append(f"- 《{getattr(cand, 'title', '?')}》原因：{getattr(verdict, 'reason', '')}")
        lines.append("")
    lines.append("【最终要求】答案中每个作品的 author/status/word_count 若无上面证据支持，必须写“未找到可靠证据”，不得猜测。")
    return "\n".join(lines)


def filter_supported_for_gate(verified: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """仅保留有 FACT 证据的 verified（供 Quality Gate 使用）"""
    out = []
    for item in verified:
        ev = item.get("evidence")
        if ev is None:
            continue
        if getattr(ev, "evidence_type", "") == "FACT" and getattr(ev, "confidence", 0) >= 0.5:
            out.append(item)
    return out


def build_gate_evidence_map(claims, research_pack) -> Dict[str, List[Any]]:
    """
    将 Research Pack 的 verified 证据映射到 Quality Gate 的 claim.id。
    解决“9 个声明没有有效证据支持”：Gate 前必须有 Claim↔Evidence 绑定。
    匹配规则：claim.text/entity 中出现 verified 作品标题 → 绑定该作品证据（SUPPORTED）。
    无匹配 → 空列表（Gate 会判为 unsupported，不得伪造）。
    """
    from app.services.answer_quality.models import EvidenceItem as _EI
    cmap: Dict[str, List[Any]] = {}
    if research_pack is None:
        return {getattr(c, "id", ""): [] for c in (claims or [])}
    verified = getattr(research_pack, "verified", None) or []
    # 预处理 verified 标题
    _vres = []
    for _it in verified:
        try:
            _cand = _it.get("candidate")
            _ev = _it.get("evidence")
            _title = (getattr(_cand, "title", "") or "").strip()
            if not _title:
                continue
            _meta = getattr(_cand, "metadata", None) or {}
            _stype = "official" if getattr(_ev, "source_type", "") == "官方" else (
                "authoritative" if getattr(_ev, "source_type", "") == "权威机构" else (
                    "professional" if getattr(_ev, "source_type", "") == "专业媒体" else "web"))
            _sup = (getattr(_ev, "supporting_text", "") or "")[:400]
            _conf = float(getattr(_ev, "confidence", 0) or 0)
            _ent = "SUPPORTED" if getattr(_ev, "evidence_type", "") == "FACT" and _conf >= 0.5 else "INSUFFICIENT"
            _vres.append((_title, _cand, _ev, _stype, _sup, _conf, _ent))
        except Exception:
            continue
    for _cl in (claims or []):
        _cid = getattr(_cl, "id", "")
        _text = f"{getattr(_cl, 'text', '')} {getattr(_cl, 'entity', '') or ''}"
        _items: List[Any] = []
        for (_title, _cand, _ev, _stype, _sup, _conf, _ent) in _vres:
            # 标题子串匹配（去书名号）
            _t = _title.strip("《》")
            if _t and (_t in _text or _title in _text):
                try:
                    _items.append(_EI(
                        claim_id=_cid,
                        source_url=getattr(_cand, "url", "") or "",
                        source_type=_stype,
                        supporting_text=_sup or getattr(_cand, "snippet", "")[:200],
                        confidence=_conf,
                        entailment=_ent,
                    ))
                except Exception as exc:
                    logger.debug("[ResearchSynthesis] Suppressed: %s", exc)
        # 通用回退：若 claim 为书籍推荐但无标题命中，且有 verified，则绑定首个 verified 作为弱证据？
        # 不伪造：无命中即空，Gate 会判 unsupported（符合“无证据禁止进入答案”）
        cmap[_cid] = _items
    return cmap
