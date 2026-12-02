"""
统一 AI 工具决策层 (Tool Decision)

严格区分三种检索能力：
- project_search : 项目内部检索（世界模型 / 灵感 / 素材 / 人物 / 大纲 / 章节 FTS+Chroma）
- web_search     : 真实互联网搜索（返回 title/url/snippet/source/published_at）
- llm_knowledge  : 模型自身知识，不调用任何工具

输出四态 mode + reason_code + confidence：
- NO_TOOL                        : 仅 LLM Knowledge / 纯创作操作（润色、扩写等）
- PROJECT_SEARCH                 : 仅项目内检索
- WEB_SEARCH                     : 仅联网检索
- PROJECT_SEARCH_AND_WEB_SEARCH  : 两者都要（混合研究）

实现为数据驱动的加权信号打分（非简单关键词硬触发）。
reason_code 仅用于调试与审计，不把内部推理暴露给用户。

策略对齐：
- 全局 AI（无项目上下文）: enable_web=True → 允许联网，但对纯创作/纯知识问题不联网
- 创作 AI（有项目上下文）: enable_project=True，按需条件联网
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class ToolMode(str, Enum):
    NO_TOOL = "NO_TOOL"
    PROJECT_SEARCH = "PROJECT_SEARCH"
    WEB_SEARCH = "WEB_SEARCH"
    PROJECT_SEARCH_AND_WEB_SEARCH = "PROJECT_SEARCH_AND_WEB_SEARCH"


@dataclass
class ToolDecision:
    mode: ToolMode
    reason_code: str = "unknown"
    confidence: float = 0.0
    signals: List[str] = field(default_factory=list)  # 命中的信号类别（仅供调试/审计）

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "reason_code": self.reason_code,
            "confidence": round(self.confidence, 3),
            "signals": list(self.signals),
        }


# ============================================================
# 信号规则（可配置）：signal key -> (权重, 关键词数组)
# 权重反映该信号对「是否联网 / 是否项目检索」的指示强度。
# ============================================================

# ---- 联网（Web）信号 ----
WEB_SIGNALS: dict[str, tuple[float, list[str]]] = {
    "real_time": (2.0, [
        "最近", "近期", "本周", "本月", "今年", "当下", "最新", "如今的",
        "如今", "时下", "新趋势", "新动向", "热门", "爆火", "火了", "行情",
        "走势", "上涨", "下跌", "涨了", "跌了", "最近三个月", "最近几年",
    ]),
    "market_trend": (4.0, [
        "哪个题材", "题材趋势", "题材", "网文趋势", "市场需求", "市场趋势",
        "反套路", "套路", "品类分析", "行业分析", "收益", "变现", "商业化",
        "数据报告", "大盘", "网文", "榜单",
    ]),
    "external_fact": (4.0, [
        "现实", "现实世界", "现实中", "历史上", "历史中", "19世纪", "18世纪",
        "世纪", "国外", "国外", "英文", "英语", "贵族学院", "贫民窟", "服饰",
        "衣着", "习俗", "礼仪", "文化背景", "法律", "规定", "史料", "百科",
        "维基", "实际", "真实情况", "资料", "来源", "出处", "教科书",
    ]),
    "current_event": (3.0, [
        "新闻", "热点", "事件", "报道", "今天", "最新消息", "发生了什么",
        "happening", "recent", "latest", "news", "2026", "2025",
    ]),
    "web_intent": (2.0, [
        "搜索", "查一下", "搜一下", "网上", "互联网", "网络搜索", "联网",
        "google", "查资料", "look up", "search",
    ]),
    "internet_platform": (5.0, [
        "b站", "bilibili", "哔哩哔哩", "哔哩", "youtube", "油管", "推特",
        "twitter", "x.com", "reddit", "v2ex", "雪球", "rss", "github",
        "读一下这个网页", "看一下这个网站", "读取这个链接", "打开这个网址",
        "网页内容", "这个网页", "这个网站", "这个链接",
    ]),
}

# ---- 项目内（Project）信号 ----
PROJECT_SIGNALS: dict[str, tuple[float, list[str]]] = {
    "entity_relation": (3.0, [
        "这个人物", "这个角色", "这个人物之前", "之前发生了什么", "和谁",
        "跟谁", "谁的关系", "关系最接近", "人物关系", "角色关系", "主角",
        "配角", "反角", "萧婉儿", "该角色", "这个角色",
    ]),
    "project_anchor": (3.5, [
        "我的", "我们", "我这", "这本", "这部", "这部小说", "我的小说",
        "我的书", "当前作品", "当前小说", "我们的小说", "这个小说", "本作品",
    ]),
    "story_element": (2.5, [
        "人物", "角色", "世界观", "世界设定", "大纲", "章节", "伏笔", "灵感",
        "素材", "时间线", "剧情", "冲突", "主线", "学院体系", "主角", "配角",
    ]),
}

# ---- 纯创作（NO_TOOL）信号 ----
STYLE_SIGNALS: dict[str, tuple[float, list[str]]] = {
    "style_edit": (3.0, [
        "润色", "扩写", "压缩", "改写", "重写", "简化", "优化", "精简",
        "增强", "减弱", "改变语气", "换一种语气", "压迫感", "加强", "减弱",
        "写一段", "续写", "接下去", "接着写", "帮我写", "生成对话", "修改",
        "润色这一段", "这段", "这一段", "上一段", "下一段",
    ]),
    "knowledge_base": (1.0, [
        "是什么", "什么是", "含义", "意思", "概念", "解释", "原理",
        "怎么理解", "如何理解",
    ]),
}


def _match(text: str, category: str, rules: dict[str, tuple[float, list[str]]]) -> tuple[bool, float]:
    """返回 (是否命中该信号类别, 命中的信号权重)。命中即返回该类别最高权重。"""
    weight, keywords = rules[category]
    for kw in keywords:
        if kw and kw.lower() in text.lower():
            return True, weight
    return False, 0.0


def _score_by_category(
    text: str,
    rules: dict[str, tuple[float, list[str]]],
) -> tuple[float, list[str]]:
    """对一组合并规则打分，返回 (总权重, 命中的类别列表)。"""
    total = 0.0
    hit = []
    for cat in rules:
        ok, w = _match(text, cat, rules)
        if ok:
            total += w
            hit.append(cat)
    # 同一类别内出现多个关键词不重复加分，一类命中记一次其权重
    return total, hit


def decide_tools(
    query: str,
    *,
    has_project_context: bool,
    enable_web: bool = True,
    enable_project: bool = True,
) -> ToolDecision:
    """根据用户问题 + 当前上下文，决定工具组合模式。

    参数：
    - query                : 用户输入原文
    - has_project_context  : 当前是否存在项目（作品/章节）上下文
    - enable_web           : 是否允许联网（全局 AI 默认 True；创作 AI 条件触发）
    - enable_project       : 是否允许项目内检索（全局 AI 无项目则为 False）
    """
    text = (query or "").strip()
    if not text:
        return ToolDecision(ToolMode.NO_TOOL, "empty_query", 1.0)

    # 纯创作意图（润色/扩写/改语气等）高于一切 → 不联网
    style_total, style_hits = _score_by_category(text, STYLE_SIGNALS)
    has_style_violent = style_total >= 2.5 and "style_edit" in style_hits
    # 知识性设问（什么是X/含义）默认走 LLM Knowledge，不主动联网
    has_knowledge_question = "knowledge_base" in style_hits

    web_total, web_hits = _score_by_category(text, WEB_SIGNALS)
    proj_total, proj_hits = _score_by_category(text, PROJECT_SIGNALS)

    signals = [
        *(f"web:{c}" for c in web_hits),
        *(f"proj:{c}" for c in proj_hits),
        *(f"style:{c}" for c in style_hits),
    ]

    # 归一化置信度（0~1）
    max_signal = max(web_total, proj_total, style_total, 1.0)
    confidence = min(1.0, (web_total + proj_total + style_total) / (2.0 * max_signal + 1e-9))

    # ---- 规则优先级 ----
    # 1) 纯创作操作 → NO_TOOL（即使包含外部词也以修改任务为主）
    if has_style_violent and web_total < 2.0 and proj_total < 1.5:
        return ToolDecision(ToolMode.NO_TOOL, "style_edit_task", confidence, signals)

    # 2) 纯知识性设问且无任何联网/项目强信号 → NO_TOOL（LLM Knowledge）
    if has_knowledge_question and web_total < 1.5 and proj_total < 1.5:
        return ToolDecision(ToolMode.NO_TOOL, "llm_knowledge", confidence, signals)

    # 3) 混合研究：明确的项目锚点 + 明确的外部事实/趋势 → 两者都要
    mixed_web = any(s in {"external_fact", "market_trend", "real_time", "current_event"} for s in web_hits)
    mixed_proj = any(s in {"project_anchor", "story_element", "entity_relation"} for s in proj_hits)
    if enable_project and mixed_web and (mixed_proj or proj_total >= 2.0):
        if web_total >= 2.5 and proj_total >= 2.0:
            return ToolDecision(ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH, "mixed_proj_web", confidence, signals)

    # 4) 强联网信号（含项目锚点但仍以外部事实为主，但项目信号足够时视为混合已处理）
    if enable_web and web_total >= 2.5:
        # 若同时存在较强的项目意图，且允许项目检索 → 混合
        if enable_project and proj_total >= 2.0 and web_total >= 2.5:
            return ToolDecision(ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH, "mixed_proj_web", confidence, signals)
        return ToolDecision(ToolMode.WEB_SEARCH, "external_or_trend", confidence, signals)

    # 5) 项目内检索
    if enable_project and proj_total >= 2.0:
        return ToolDecision(ToolMode.PROJECT_SEARCH, "project_query", confidence, signals)

    # 6) 有项目上下文但既无明确项目也无明确联网 → 保守给 PROJECT_SEARCH（语境存在）
    if enable_project and has_project_context:
        return ToolDecision(ToolMode.PROJECT_SEARCH, "default_in_context", confidence, signals)

    # 7) 兜底 → 不调用工具（LLM Knowledge）
    return ToolDecision(ToolMode.NO_TOOL, "default_no_tool", confidence, signals)


def wants_web(decision: ToolDecision) -> bool:
    return decision.mode in (ToolMode.WEB_SEARCH, ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH)


def wants_project(decision: ToolDecision) -> bool:
    return decision.mode in (ToolMode.PROJECT_SEARCH, ToolMode.PROJECT_SEARCH_AND_WEB_SEARCH)