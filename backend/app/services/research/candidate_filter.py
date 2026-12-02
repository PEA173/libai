"""
Candidate Filter - 通用条件筛选
支持 include/exclude/numeric/boolean/status 规则，输出 PASS/FAIL/UNKNOWN
核心原则：UNKNOWN != PASS (§14-§15 宁缺毋滥)
"""

import logging

logger = logging.getLogger(__name__)

import re
from typing import Dict, Any, List
from .models import Candidate, FilterVerdict, FilterResult

def _contains(text: str, kw: str) -> bool:
    return kw.lower() in (text or "").lower()

def _extract_word_count(text: str) -> int | None:
    # 尝试从标题/简介中提取 "321.9万字" / "100万字" / "319万字"
    m = re.search(r'(\d+(?:\.\d+)?)\s*万字', text or "")
    if m:
        try:
            return int(float(m.group(1)) * 10000)
        except:
            return None
    m2 = re.search(r'(\d+)\s*字', text or "")
    if m2:
        try:
            return int(m2.group(1))
        except:
            return None
    return None

def evaluate_candidate(candidate: Candidate, constraints: List[str], original_query: str) -> FilterVerdict:
    """
    V2: 优先使用结构化 metadata（来自原始详情页），snippet 仅作线索
    若 metadata 存在，则以 FACT 为准；否则回退到文本匹配并标记 UNKNOWN
    """
    text = f"{candidate.title} {candidate.snippet} {candidate.raw_text} {candidate.author}"
    text_lower = text.lower()
    q_lower = (original_query or "").lower()
    meta = candidate.metadata or {}

    # 排除类优先：若命中排除项直接 FAIL（优先查结构化 + 文本）
    if "排除系统流" in q_lower or "非系统" in q_lower or "不要系统" in q_lower:
        # 结构化判断：若 metadata 明确含系统标签则 FAIL
        # 文本层：snip 明确系统流则 FAIL
        if any(k in text_lower for k in ["系统流", "系统", "金手指 系统"]) and "非系统" not in text_lower:
            if "系统" in text:
                if re.search(r'系统\s*流|绑定系统|系统\s*赋予', text):
                    return FilterVerdict(FilterResult.FAIL, "排除系统流但候选含系统流", meta.get("original_page", text)[:200])

    # 异世界/纯玄幻排除优先于都市缺失判断（避免UNKNOWN掩盖FAIL）
    if "不要异世界" in q_lower or "不要纯玄幻" in q_lower or "不要异世界高武" in q_lower:
        if "异世界" in text or "异界" in text:
            return FilterVerdict(FilterResult.FAIL, "含异世界", text[:200])
        if "纯玄幻" in text and "都市" not in text:
            return FilterVerdict(FilterResult.FAIL, "纯玄幻", text[:200])

    # 具体排除：纯异能、纯都市修真（T08）
    if "纯异能" in q_lower or "排除" in q_lower:
        if "纯异能" in text_lower:
            return FilterVerdict(FilterResult.FAIL, "排除纯异能", text[:200])
    if "纯都市修真" in q_lower or "都市修真" in q_lower:
        if "修真" in text and "都市" in text and "高武" not in text:
            # 模糊，标记 UNKNOWN
            pass

    # 必须包含：都市（优先结构化 category，其次文本）
    if "都市" in constraints or "都市" in q_lower:
        meta_cat = meta.get("category") or ""
        if "都市" in meta_cat:
            pass  # 结构化确认
        elif "都市" not in text:
            # 若有结构化但无都市，且文本也无，UNKNOWN（仅当原始页已读仍无）
            if meta.get("has_structured"):
                return FilterVerdict(FilterResult.FAIL, "结构化分类不含都市", meta.get("original_page", text)[:200])
            return FilterVerdict(FilterResult.UNKNOWN, "未明确都市背景", text[:200])

    # 必须包含：高武（优先结构化）
    if "高武" in constraints or "高武" in q_lower:
        meta_cat = meta.get("category") or ""
        if "高武" in meta_cat:
            pass
        elif "高武" not in text:
            if not any(k in text for k in ["高武", "武道", "气血", "武者"]):
                if meta.get("has_structured"):
                    return FilterVerdict(FilterResult.FAIL, "结构化分类不含高武", meta.get("original_page", text)[:200])
                return FilterVerdict(FilterResult.UNKNOWN, "未明确高武题材", text[:200])

    # 连载状态（V3 优先 normalized_status：ACTIVE/COMPLETED/PAUSED/UNKNOWN）
    if "连载" in constraints:
        meta_norm = meta.get("normalized_status")
        meta_status_raw = meta.get("status_raw") or meta.get("status")
        if meta_norm:
            if meta_norm == "COMPLETED":
                return FilterVerdict(FilterResult.FAIL, f"结构化状态为完结({meta_status_raw})", meta.get("original_page", text)[:400])
            if meta_norm == "PAUSED":
                return FilterVerdict(FilterResult.FAIL, f"结构化状态为暂停({meta_status_raw})，不满足连载", meta.get("original_page", text)[:400])
            if meta_norm == "ACTIVE":
                pass
            elif meta_norm == "UNKNOWN":
                return FilterVerdict(FilterResult.UNKNOWN, "状态UNKNOWN(结构化无法确认)", text[:200])
            else:
                # 兼容旧中文 status
                if meta.get("status") == "完结":
                    return FilterVerdict(FilterResult.FAIL, "结构化状态为完结", meta.get("original_page", text)[:400])
                if meta.get("status") == "连载":
                    pass
        else:
            # 无结构化，回退文本
            if "完结" in text or "已完结" in text or "完本" in text:
                return FilterVerdict(FilterResult.FAIL, "要求连载但候选为完结", text[:200])
            if "连载" not in text:
                return FilterVerdict(FilterResult.UNKNOWN, "连载状态未确认", text[:200])

    # 字数阈值（通用：字数>N万，兼容旧 字数>100万）
    # 提取所有 字数>N万 约束，取最大值作为阈值
    _wc_threshold = None
    for _c in constraints:
        _m = re.match(r'字数>(\d+)万', _c)
        if _m:
            try:
                _v = int(_m.group(1)) * 10000
                _wc_threshold = max(_wc_threshold or 0, _v)
            except Exception as exc:
                logger.debug("[candidate_filter] Suppressed: %s", exc)
    if _wc_threshold is not None:
        _wan = _wc_threshold // 10000
        meta_wc = meta.get("word_count")
        if meta_wc is not None:
            if meta_wc < _wc_threshold:
                return FilterVerdict(FilterResult.FAIL, f"结构化字数{meta_wc} <{_wan}万", meta.get("original_page", text)[:200])
            else:
                pass
        else:
            wc = _extract_word_count(text)
            if wc is not None:
                if wc < _wc_threshold:
                    return FilterVerdict(FilterResult.FAIL, f"字数{wc} <{_wan}万", text[:200])
                else:
                    pass
            else:
                if meta.get("has_structured"):
                    return FilterVerdict(FilterResult.FAIL, f"结构化字数缺失视为不满足>{_wan}万", text[:200])
                return FilterVerdict(FilterResult.UNKNOWN, "字数未确认", text[:200])

    # 完结状态（与连载镜像：要求完结但候选为连载则 FAIL）
    if "完结" in constraints:
        meta_norm = meta.get("normalized_status")
        meta_status_raw = meta.get("status_raw") or meta.get("status")
        if meta_norm:
            if meta_norm == "ACTIVE":
                return FilterVerdict(FilterResult.FAIL, f"结构化状态为连载({meta_status_raw})，不满足完结", meta.get("original_page", text)[:400])
            if meta_norm == "PAUSED":
                return FilterVerdict(FilterResult.FAIL, f"结构化状态为暂停({meta_status_raw})，不满足完结", meta.get("original_page", text)[:400])
            if meta_norm == "COMPLETED":
                pass
            elif meta_norm == "UNKNOWN":
                return FilterVerdict(FilterResult.UNKNOWN, "状态UNKNOWN(结构化无法确认)", text[:200])
        else:
            if "连载" in text and "完结" not in text and "完本" not in text:
                # 文本明确连载且无完结 → 不满足完结
                return FilterVerdict(FilterResult.FAIL, "要求完结但候选为连载", text[:200])
            if "完结" not in text and "完本" not in text and "已完结" not in text:
                return FilterVerdict(FilterResult.UNKNOWN, "完结状态未确认", text[:200])

    # 平台约束（仅结构化可用时硬过滤，避免 snippet 缺平台误杀）
    _plat_constraint = None
    for _pc in ["起点", "番茄", "七猫", "纵横", "晋江", "刺猬猫"]:
        if _pc in constraints:
            _plat_constraint = _pc
            break
    if _plat_constraint:
        _meta_plat = meta.get("platform") or ""
        _url_lower = (candidate.url or "").lower()
        _plat_domain = {"起点": "qidian", "番茄": "fanqie", "七猫": "qimao", "纵横": "zongheng", "晋江": "jjwxc", "刺猬猫": "ciweimao"}.get(_plat_constraint, "")
        if _meta_plat:
            if _plat_constraint not in _meta_plat and _plat_domain and _plat_domain not in _url_lower:
                return FilterVerdict(FilterResult.FAIL, f"平台不符：要求{_plat_constraint}但为{_meta_plat}", meta.get("original_page", text)[:200])
        elif _plat_domain and _plat_domain in _url_lower:
            pass  # URL 暗示平台一致
        elif meta.get("has_structured"):
            return FilterVerdict(FilterResult.FAIL, f"平台未知不满足{_plat_constraint}", text[:200])
        # 无结构化且 URL 无暗示 → 不硬判，留待富化后验证（避免首轮误杀）

    # 现代中国背景（T19）
    if "现代中国" in q_lower or "现代" in q_lower and "背景" in q_lower:
        if "异世界" in text or "穿越异界" in text:
            return FilterVerdict(FilterResult.FAIL, "异世界背景不符合现代中国", text[:200])

    # 现代中国背景已在上游处理，此处不再重复
    # 异世界排除已在顶部优先处理

    # 若全部约束显式满足，PASS
    # 若存在 UNKNOWN 字段，则返回 UNKNOWN
    # 否则 PASS
    # 检查是否所有约束都有明确 PASS 证据
    # 简化：只要未被 FAIL 且至少命中一个核心词，视为 PASS
    # 但对于 UNKNOWN 情况已提前返回，所以此处 PASS

    # 额外评分：若标题含核心词且有一定热度信息，PASS
    if any(k in text for k in ["高武", "都市"]):
        return FilterVerdict(FilterResult.PASS, "符合核心条件", text[:200])

    return FilterVerdict(FilterResult.UNKNOWN, "信息不足无法判定", text[:200])

def filter_candidates(candidates: List[Candidate], constraints: List[str], original_query: str, target_count: int = 5) -> tuple[List[tuple[Candidate, FilterVerdict]], List[tuple[Candidate, FilterVerdict]], List[tuple[Candidate, FilterVerdict]]]:
    """
    返回 (pass_list, fail_list, unknown_list)
    """
    pass_l = []
    fail_l = []
    unknown_l = []
    for cand in candidates:
        verdict = evaluate_candidate(cand, constraints, original_query)
        if verdict.result == FilterResult.PASS:
            pass_l.append((cand, verdict))
        elif verdict.result == FilterResult.FAIL:
            fail_l.append((cand, verdict))
        else:
            unknown_l.append((cand, verdict))
    return pass_l, fail_l, unknown_l
