"""
Research Task Detector - 将用户问题分类为 S0..S4
§5-§7 要求可解释的 complexity_score 阈值，非粗暴关键词
"""

import logging

logger = logging.getLogger(__name__)

import re
from typing import List, Tuple
from .models import ResearchTask, TaskType

# ---------- 信号权重配置 ----------
# 每个命中项计 2-3 分，最终按 §6 阈值映射
# 0-1 => S0, 2-3 => S1, 4-6 => S2, 7-9 => S3, 10+ => S4

# 任务动词
_TASK_VERBS = {
    "找": 1, "寻找": 1, "推荐": 1, "给我找": 1, "帮我找": 1,
    "搜索": 1, "搜一下": 1, "查一下": 1,
}

# 约束数量 / 数值约束
_CONSTRAINT_SIGNALS = {
    "本": 1,  # N本
    "部": 1,
    "超过": 1, "大于": 1, "低于": 1, "至少": 1, "超过100": 1, "100万": 1, "字数": 1,
    "连载": 1, "完结": 1, "仍在连载": 2, "还在连载": 2,
    "排除": 2, "不要": 1, "但排除": 2, "非": 1, "不要纯": 1,
    "属于": 1, "题材": 1, "都市": 1, "高武": 1, "现代": 1, "非系统": 1,
}

# 筛选语义
_FILTER_SIGNALS = {
    "筛选": 1, "满足条件": 1, "符合": 1, "条件": 1,
    "只": 1, "真正": 1,
}

# 排名/榜单语义
_RANK_SIGNALS = {
    "榜单": 3, "排名": 3, "排行榜": 3, "Top": 3, "热度最高": 3,
    "前十": 2, "前10": 2, "前5": 2, "Top10": 2, "Top5": 2,
    "热门": 1, "最近热门": 1, "最新": 1, "男频": 1,
    "最近": 1, "新闻": 1,
}

# 验证语义
_VERIFY_SIGNALS = {
    "验证": 2, "核实": 2, "确认": 1, "核验": 2,
    "至少3个来源": 2, "至少找3": 2, "3个来源": 2, "依据": 1,
    "有没有依据": 2, "真假": 2,
    "官方来源": 2, "只参考": 2, "官方": 1,
    "开放": 1, "100万 token": 1,
}

# 比较语义
_COMPARE_SIGNALS = {
    "比较": 2, "对比": 2, "区别": 1, "优缺点": 1, " vs ": 1,
    "长上下文": 1, "代码": 1, "联网": 1,
}

# 研究语义
_RESEARCH_SIGNALS = {
    "研究": 3, "分析": 1, "为什么": 3, "趋势": 2, "行业": 2,
    "是否值得": 3, "值得写": 2, "机会": 1, "吸引": 1, "建议": 1,
    "判断": 1, "深入": 2, "帮我判断": 2,
}

# 简单创作（保持 NO_TOOL）
_CREATIVE_NO_TOOL_PHRASES = [
    "润色", "扩写", "压缩", "改写", "重写", "简化", "优化", "精简",
    "续写", "帮我写", "生成对话", "修改这一段", "这段", "上一段",
]

_URL_SCORE_BIAS = 0  # URL 意图不计入研究复杂度，由 url_intent 单独处理

def _hit_score(text: str, signals: dict) -> Tuple[int, List[str]]:
    # 按类别单次计分，避免重叠关键词重复加分（如“找”与“帮我找”）
    # 排除“比较火/比较多”等程度副词误触比较语义
    _effective = text.replace("比较火", "").replace("比较多", "").replace("比较新", "").replace("比较热", "") if "比较" in str(signals) or "比较" in text else text
    hit = []
    score = 0
    lower = _effective.lower()
    matched = False
    max_w = 0
    for kw, w in signals.items():
        if kw.lower() in lower or kw in _effective:
            hit.append(kw)
            max_w = max(max_w, w)
            matched = True
    if matched:
        score = max_w
    return score, hit

def _count_numeric_constraints(text: str) -> Tuple[int, List[str]]:
    hits = []
    score = 0
    # N本 / N部 / N个
    if re.search(r'\d+\s*[本部个]', text):
        score += 1
        hits.append("N本/部")
    # 字数阈值
    if re.search(r'\d+\s*万字', text):
        score += 1
        hits.append("字数阈值")
    if "100万" in text or "100 万" in text:
        score += 1
        hits.append("100万")
    # 排除
    if "排除" in text or "但排除" in text or "不要" in text:
        score += 1
        hits.append("排除")
    # 超过/低于
    if "超过" in text or "大于" in text or "至少" in text:
        score += 1
        hits.append("数值约束")
    return score, hits

def detect_task(query: str) -> ResearchTask:
    q = (query or "").strip()
    if not q:
        return ResearchTask(TaskType.S0_SIMPLE_FACT, 0, False, "空查询", reason="empty")

    # 创作类保持 NO_TOOL
    for phrase in _CREATIVE_NO_TOOL_PHRASES:
        if phrase in q and len(q) < 50:
            # 但如果同时含强研究信号，不误杀
            if not any(s in q for s in ["比较", "验证", "研究", "榜单", "至少3"]):
                return ResearchTask(TaskType.S0_SIMPLE_FACT, 0, False, q, signals=[f"creative:{phrase}"], reason="creative_no_tool")

    # URL 意图单列，不计入 S 分级，由上游直接分流
    from .url_intent import is_url_intent
    is_url, _ = is_url_intent(q)
    if is_url:
        # URL 意图本身视为 S3（需验证），但会走 web_read 而非 research loop
        return ResearchTask(TaskType.S3_VERIFIED_RESEARCH, 7, True, q, signals=["url_intent"], sources_required=1, max_queries=1, reason="url_intent")

    lower = q.lower()
    signals: List[str] = []
    score = 0

    # 网址类简单事实
    if ("网址" in q or "官网" in q) and len(q) < 30 and "榜单" not in q and "比较" not in q and "验证" not in q:
        if "起点" in q and ("网址" in q or "官网" in q):
            return ResearchTask(TaskType.S0_SIMPLE_FACT, 1, False, q, signals=["simple_fact:网址"], max_queries=1, reason="simple_fact")

    # 特殊提级：榜单类至少 S3，研究长句至少 S4（通用规则，非题材硬编码）
    _has_rank = "榜单" in q or "排名" in q or "排行榜" in q or "Top" in q
    _has_research_long = "研究" in q and len(q) > 40
    _has_why = "为什么" in q

    # 各维 scoring
    for sig_dict, name in [
        (_TASK_VERBS, "verb"),
        (_CONSTRAINT_SIGNALS, "constraint"),
        (_FILTER_SIGNALS, "filter"),
        (_RANK_SIGNALS, "rank"),
        (_VERIFY_SIGNALS, "verify"),
        (_COMPARE_SIGNALS, "compare"),
        (_RESEARCH_SIGNALS, "research"),
    ]:
        s, hits = _hit_score(q, sig_dict)
        if s:
            score += s
            signals.extend([f"{name}:{h}" for h in hits])

    # 数值约束额外
    ns, nhits = _count_numeric_constraints(q)
    score += ns
    signals.extend([f"numeric:{h}" for h in nhits])

    # 特殊组合加分（轻量，避免阈值溢出）
    if "找" in q and re.search(r'\d+\s*本', q):
        score += 1
        signals.append("combo:找+N本")
    if "榜单" in q:
        score += 1
        signals.append("combo:榜单")
    if "至少" in q and "来源" in q:
        score += 2
        signals.append("combo:至少来源")
    if "比较" in q and any(k in q for k in ["GPT", "Claude", "Gemini"]):
        score += 2
        signals.append("combo:模型比较")
    if "研究" in q and len(q) > 20:
        score += 1
        signals.append("combo:研究长句")

    # 通用提级修正（不依赖题材关键词）
    if _has_rank and score < 7:
        score = 7
        signals.append("boost:rank_to_S3")
    if _has_research_long and _has_why and score < 10:
        score = 10
        signals.append("boost:research_to_S4")
    if "值得" in q and score < 7:
        score = 7
        signals.append("boost:worth_to_S3")
    if "值得" in q and "判断" in q and score < 10:
        score = 10
        signals.append("boost:deep_judge")
    # GPT-like 自主研究：多条件发现（平台+频道+状态+字数阈值）至少 S3，保证多轮验证额度
    # 例：找起点男频都市高武最近比较火、已经完结、300万字以上 → 需榜单/详情/状态/字数/热度多轮
    _has_platform = any(k in q for k in ["起点", "番茄", "七猫", "纵横", "晋江", "qidian", "fanqie"])
    _has_channel = ("男频" in q or "女频" in q)
    _has_status = ("完结" in q or "完本" in q or "连载" in q)
    _has_wc = bool(re.search(r'\d+\s*万字', q))
    _multi_cond = sum([1 if _has_platform else 0, 1 if _has_channel else 0, 1 if _has_status else 0, 1 if _has_wc else 0])
    if _multi_cond >= 3 and score < 7:
        score = 7
        signals.append("boost:multi_condition_to_S3")

    # 阈值映射 §6
    if score <= 1:
        task_type = TaskType.S0_SIMPLE_FACT
        research_required = False
        max_q = 1
        src = 1
    elif score <= 3:
        task_type = TaskType.S1_SIMPLE_WEB
        research_required = False
        max_q = 1
        src = 1
    elif score <= 6:
        task_type = TaskType.S2_FILTERED_RETRIEVAL
        research_required = True
        max_q = 3
        src = 2
    elif score <= 9:
        task_type = TaskType.S3_VERIFIED_RESEARCH
        research_required = True
        max_q = 4
        src = 3
    else:
        task_type = TaskType.S4_DEEP_RESEARCH
        research_required = True
        max_q = 6
        src = 3

    # §7 修复 NO_TOOL 误判：只要 research_required 且 score>=4，即使原 tool_decision 为 NO_TOOL，也要联网
    # 这里不直接改 tool_decision，而是让上游根据 research_required 优先

    # 约束提取（简化 + 结构化字数/平台/频道扩展，向后兼容旧档）
    constraints = []
    if re.search(r'都市', q):
        constraints.append("都市")
    if re.search(r'高武', q):
        constraints.append("高武")
    if re.search(r'连载', q):
        # 完结+连载同时出现时不单列连载（冲突由 Gap 验证），仅完结优先在下分支处理
        if not re.search(r'完结|完本', q):
            constraints.append("连载")
    if re.search(r'完结|完本', q):
        constraints.append("完结")
    # 字数阈值：保留旧“字数>100万”兼容，同时输出精确阈值“字数>N万”
    _wc_m = re.search(r'(\d+(?:\.\d+)?)\s*万字', q)
    if _wc_m:
        try:
            _wan = int(float(_wc_m.group(1)))
            constraints.append(f"字数>{_wan}万")
        except Exception as exc:
            logger.debug("[task_detector] Suppressed: %s", exc)
    if re.search(r'100万', q):
        if "字数>100万" not in constraints:
            constraints.append("字数>100万")
    elif _wc_m:
        # 非100万阈值仍保留 100万兼容档，确保旧 Filter 分支可用
        if "字数>100万" not in constraints:
            constraints.append("字数>100万")
    if "非系统" in q or "排除系统" in q:
        constraints.append("非系统流")
    if "系统流" in q and "排除" not in q and "非系统" not in q:
        constraints.append("系统流")
    # 平台/频道作为约束（供 Filter 平台一致性使用，不影响旧单测）
    for _plat in ["起点", "番茄", "七猫", "纵横", "晋江"]:
        if _plat in q and _plat not in constraints:
            constraints.append(_plat)
            break
    for _ch in ["男频", "女频"]:
        if _ch in q and _ch not in constraints:
            constraints.append(_ch)
            break

    return ResearchTask(
        task_type=task_type,
        complexity_score=score,
        research_required=research_required,
        objective=q[:80],
        signals=signals,
        constraints=constraints,
        sources_required=src,
        max_queries=max_q,
        reason=f"score={score}"
    )
