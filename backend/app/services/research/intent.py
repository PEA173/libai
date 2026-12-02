"""
Research Intent Understanding — 结构化研究目标解析
升级链路第一环：User Question → Intent Understanding（不再直接变 Query）

输出 ResearchIntent：
  intent / constraints / entities / attributes / filters
  / comparison_target / time_scope / evidence_requirements / output_format

原则：
- 用户自然语言直接驱动，不要求用户提供关键词
- 纯规则解析，无外部依赖，可解释，可测试
- 向后兼容：同时输出 legacy constraints 供旧 Filter 使用
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import re
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class ResearchIntent:
    """结构化研究目标（V3：+ ranking_preference / source_preference）"""
    raw_query: str
    intent: str = "discover_works"  # discover_works | simple_fact | ranking | compare | verify | deep_research
    goal: str = "discover works"
    constraints: List[str] = field(default_factory=list)  # legacy 兼容
    entities: Dict[str, Any] = field(default_factory=dict)  # platform/channel/genre/works/authors
    attributes: List[str] = field(default_factory=list)  # 需要提取的字段
    filters: Dict[str, Any] = field(default_factory=dict)  # 结构化过滤条件
    comparison_target: Optional[str] = None
    time_scope: Optional[str] = None  # recent | latest | None
    popularity: Optional[str] = None  # high | None
    evidence_requirements: Dict[str, Any] = field(default_factory=dict)
    output_format: Optional[str] = None
    required_fields: List[str] = field(default_factory=list)
    # V3 新增：排序偏好与来源偏好（指导 Ranking 与验证策略，不向用户索取）
    ranking_preference: Optional[str] = None  # popularity | recency | comprehensive | None
    source_preference: Optional[str] = None  # official | multi_source | any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent": self.intent,
            "goal": self.goal,
            "constraints": self.constraints,
            "entities": self.entities,
            "attributes": self.attributes,
            "filters": self.filters,
            "comparison_target": self.comparison_target,
            "time_scope": self.time_scope,
            "popularity": self.popularity,
            "evidence_requirements": self.evidence_requirements,
            "output_format": self.output_format,
            "required_fields": self.required_fields,
            "ranking_preference": self.ranking_preference,
            "source_preference": self.source_preference,
        }


_PLATFORM_MAP = {
    "起点": "起点",
    "qidian": "起点",
    "番茄": "番茄",
    "fanqie": "番茄",
    "七猫": "七猫",
    "qimao": "七猫",
    "纵横": "纵横",
    "zongheng": "纵横",
    "晋江": "晋江",
    "jjwxc": "晋江",
    "刺猬猫": "刺猬猫",
    "ciweimao": "刺猬猫",
}

_CHANNEL_MAP = {
    "男频": "男频",
    "女频": "女频",
}

_GENRE_KEYWORDS = ["都市高武", "都市异能", "都市修真", "都市生活", "高武世界", "高武", "都市", "玄幻", "仙侠", "奇幻", "武侠", "科幻"]


def _extract_platform(q: str) -> Optional[str]:
    for k, v in _PLATFORM_MAP.items():
        if k.lower() in q.lower() or k in q:
            return v
    return None


def _extract_channel(q: str) -> Optional[str]:
    for k, v in _CHANNEL_MAP.items():
        if k in q:
            return v
    return None


def _extract_genres(q: str) -> List[str]:
    found: List[str] = []
    # 优先最长匹配，避免 都市高武 被拆成 都市+高武 重复
    if "都市高武" in q:
        return ["都市", "高武", "都市高武"]
    for g in _GENRE_KEYWORDS:
        if g in q and g not in found:
            found.append(g)
    return found


def _extract_word_count_threshold(q: str) -> Optional[int]:
    """提取字数阈值（字）。支持 300万字以上 / 300万字 / 超过300万 / 300w"""
    m = re.search(r'(\d+(?:\.\d+)?)\s*万字', q)
    if m:
        try:
            return int(float(m.group(1)) * 10000)
        except Exception as exc:
            logger.debug("[ResearchIntent] Suppressed: %s", exc)
    m2 = re.search(r'(\d+(?:\.\d+)?)\s*[wW万]\s*(?:字)?\s*(?:以上|\+|\+以上|起|起步)?', q)
    # 避免误伤年份 2026 等：要求上下文含 字数/字/万字
    if m2 and any(k in q for k in ["字数", "万字", "字以上", "万字以上"]):
        try:
            return int(float(m2.group(1)) * 10000)
        except Exception as exc:
            logger.debug("[ResearchIntent] Suppressed: %s", exc)
    m3 = re.search(r'(?:超过|大于|至少|>=|≥)\s*(\d+(?:\.\d+)?)\s*万', q)
    if m3:
        try:
            return int(float(m3.group(1)) * 10000)
        except Exception as exc:
            logger.debug("[ResearchIntent] Suppressed: %s", exc)
    return None


def _extract_status(q: str) -> Optional[str]:
    if any(k in q for k in ["已经完结", "已完结", "已经完本", "已完本"]):
        return "完结"
    if "完结" in q or "完本" in q:
        # 若同时含 连载+完结，视为对比不确定，不单选
        if "连载" in q and "完结" in q:
            return None
        return "完结"
    if "连载" in q:
        return "连载"
    return None


def _extract_popularity(q: str) -> Optional[str]:
    if any(k in q for k in ["比较火", "很火", "最火", "热门", "热度", "火的", "较火", "大火", "爆火", "榜单", "排名", "排行榜", "Top"]):
        return "high"
    return None


def _extract_time_scope(q: str) -> Optional[str]:
    if any(k in q for k in ["最近", "近期", "近来", "当前", "现在", "最新", "2026", "2025", "今年"]):
        return "recent"
    return None


def _detect_intent_type(q: str) -> tuple[str, str]:
    """返回 (intent, goal)"""
    # 简单事实：某作品作者是谁？
    if re.search(r'作者是谁|是谁写的|作者是.?谁', q) and len(q) < 60:
        return "simple_fact", "lookup author"
    if re.search(r'^(.*)(多少字|多少万字|字数|连载还是完结|完结了吗|状态)', q) and len(q) < 60:
        return "simple_fact", "lookup fact"
    # 比较：排除“比较火/比较多/比较新”等程度副词误触
    _q_no_pop = q.replace("比较火", "").replace("比较多", "").replace("比较新", "").replace("比较热", "")
    if any(k in _q_no_pop for k in ["对比", "区别", "vs", "VS", "哪个好", "比较一下", "比较下"]):
        return "compare", "compare works"
    # “比较 A 和 B / 比较 GPT...” 需含两个实体才算比较
    if "比较" in _q_no_pop and re.search(r'(和|与|、|，|vs|VS)', _q_no_pop):
        return "compare", "compare works"
    if any(k in q for k in ["验证", "核实", "确认", "真假", "有没有依据"]):
        return "verify", "verify claims"
    if any(k in q for k in ["榜单", "排名", "排行榜", "Top", "前十", "前5", "前10"]):
        return "ranking", "discover ranked works"
    if any(k in q for k in ["研究", "分析", "为什么", "趋势", "值得"]):
        return "deep_research", "deep research"
    if any(k in q for k in ["找", "推荐", "有哪些", "给我", "帮我找", "搜"]):
        return "discover_works", "discover works"
    return "discover_works", "discover works"


def parse_intent(query: str) -> ResearchIntent:
    """主入口：自然语言 → 结构化 ResearchIntent"""
    q = (query or "").strip()
    intent_type, goal = _detect_intent_type(q)

    platform = _extract_platform(q)
    channel = _extract_channel(q)
    genres = _extract_genres(q)
    status = _extract_status(q)
    wc_threshold = _extract_word_count_threshold(q)
    popularity = _extract_popularity(q)
    time_scope = _extract_time_scope(q)

    entities: Dict[str, Any] = {}
    if platform:
        entities["platform"] = platform
    if channel:
        entities["channel"] = channel
    if genres:
        entities["genre"] = genres
    # 作品名：书名号
    titles = re.findall(r'《([^》]+)》', q)
    if titles:
        entities["works"] = titles

    filters: Dict[str, Any] = {}
    if platform:
        filters["platform"] = platform
    if channel:
        filters["channel"] = channel
    if genres:
        filters["genre"] = genres
    if status:
        filters["status"] = status
    if wc_threshold is not None:
        filters["word_count_gte"] = wc_threshold
    if popularity:
        filters["popularity"] = popularity
    if time_scope:
        filters["time_scope"] = time_scope

    # legacy constraints（供旧 Filter/Planner 兼容）
    constraints: List[str] = []
    if "都市" in genres or "都市" in q:
        constraints.append("都市")
    if "高武" in genres or "高武" in q:
        constraints.append("高武")
    if status == "连载":
        constraints.append("连载")
    if status == "完结":
        constraints.append("完结")
    if wc_threshold is not None:
        # 映射到旧档：100万 / 300万统一为 字数>X万
        wan = wc_threshold // 10000
        constraints.append(f"字数>{wan}万")
        # 兼容旧 100万硬编码分支
        if wc_threshold >= 1000000 and "字数>100万" not in constraints:
            constraints.append("字数>100万")
    if "非系统" in q or "排除系统" in q or "不要系统" in q:
        constraints.append("非系统流")
    if channel:
        constraints.append(channel)
    if platform:
        constraints.append(platform)

    # 需要提取的属性：作品发现类默认全字段
    if intent_type in ("discover_works", "ranking"):
        attributes = ["title", "author", "status", "word_count", "rank", "popularity"]
        required_fields = ["title", "author", "status", "word_count"]
    elif intent_type == "simple_fact":
        # 按问句决定
        if "作者" in q:
            attributes = ["title", "author"]
            required_fields = ["author"]
        elif "字数" in q or "多少字" in q:
            attributes = ["title", "word_count"]
            required_fields = ["word_count"]
        elif "状态" in q or "完结" in q or "连载" in q:
            attributes = ["title", "status"]
            required_fields = ["status"]
        else:
            attributes = ["title", "author", "status", "word_count"]
            required_fields = ["title"]
    elif intent_type == "compare":
        attributes = ["title", "author", "status", "word_count", "popularity"]
        required_fields = ["title"]
    else:
        attributes = ["title", "author", "status", "word_count", "popularity"]
        required_fields = ["title", "author", "status", "word_count"]

    # 比较目标
    comparison_target = None
    if intent_type == "compare":
        # 提取 VS 两侧
        parts = re.split(r'[Vv][Ss]|对比|比较|和|与', q)
        comparison_target = " vs ".join([p.strip()[:20] for p in parts if p.strip()][:3]) or None

    # 输出格式
    output_format = None
    if any(k in q for k in ["表格", "table"]):
        output_format = "table"
    elif any(k in q for k in ["列表", "list"]):
        output_format = "list"

    evidence_requirements: Dict[str, Any] = {
        "required_fields": list(required_fields),
        "min_sources": 2 if intent_type in ("discover_works", "ranking") else 1,
        "need_second_source_for_conflict": True,
        "snippet_is_clue_only": True,
    }

    # V3：排序偏好（热度排序 / 综合排序 / 最新优先）与来源偏好（官方 / 多源 / 任意）
    ranking_preference = None
    if any(k in q for k in ["热度排序", "按热度", "热度最高"]):
        ranking_preference = "popularity"
    elif any(k in q for k in ["综合排序", "最值得"]):
        ranking_preference = "comprehensive"
    elif time_scope == "recent" or "最新" in q:
        ranking_preference = "recency"
    source_preference = "any"
    if ("官方" in q and ("只" in q or "仅" in q)) or "官方来源" in q:
        source_preference = "official"
    elif any(k in q for k in ["多源", "多个来源", "独立来源"]) or intent_type == "verify":
        source_preference = "multi_source"

    return ResearchIntent(
        raw_query=q,
        intent=intent_type,
        goal=goal,
        constraints=constraints,
        entities=entities,
        attributes=attributes,
        filters=filters,
        comparison_target=comparison_target,
        time_scope=time_scope,
        popularity=popularity,
        evidence_requirements=evidence_requirements,
        output_format=output_format,
        required_fields=required_fields,
        ranking_preference=ranking_preference,
        source_preference=source_preference,
    )
