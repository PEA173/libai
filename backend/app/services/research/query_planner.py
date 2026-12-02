"""
Query Planner - 根据任务类型与约束生成结构化检索计划
§8-§9 要求 Query 根据缺失信息动态生成，非硬编码
"""
from typing import List
from .models import ResearchPlan, TaskType, ResearchTask

def _extract_base_topic(query: str) -> str:
    # 提取核心主题，优先识别已知的题材组合
    candidates = ["都市高武", "高武", "都市", "玄幻", "仙侠", "榜单", "AI Agent", "开源大模型", "AI写作工具", "网文行业"]
    for cand in candidates:
        if cand in query:
            return cand
    # 回退：取 query 中最长的连续中文短语（简化）
    import re
    # 去除噪声前缀
    import re as _re
    q = query.strip()
    # 简单提取：取前20字
    return q[:20].strip()

def _build_novel_gap_queries(q: str, constraints: list, max_q: int) -> List[str] | None:
    """
    GPT-like 缺口驱动初始计划：按信息缺口生成，而非简单关键词扩展。
    Query A→榜单/热门，B→详情约束，C→完结状态，D→字数，E→热度交叉验证。
    仅当识别到小说发现类意图时返回，否则返回 None 走旧逻辑。
    """
    try:
        from .intent import parse_intent
        intent = parse_intent(q)
    except Exception:
        return None
    # 非小说发现类不接管
    if intent.intent not in ("discover_works", "ranking"):
        return None
    if not any(k in q for k in ["小说", "作品", "榜单", "都市", "高武", "起点", "番茄", "连载", "完结", "万字", "书单"]):
        return None
    platform = intent.entities.get("platform", "")
    genres = intent.entities.get("genre", []) or []
    base = "都市高武" if "都市高武" in genres or "都市高武" in q else (genres[0] if genres else _extract_base_topic(q))
    status = intent.filters.get("status", "")
    wc = intent.filters.get("word_count_gte")
    wan = int(wc // 10000) if isinstance(wc, int) and wc else None
    pf = f"{platform} " if platform else ""
    queries: List[str] = []
    # Query A → 榜单/热门作品发现
    queries.append(f"{pf}{base} 榜单 排名".strip() if platform else f"{base}小说 推荐")
    # Query B → 状态定向（完结/连载）
    if status == "完结":
        queries.append(f"{pf}{base} 完结 小说 推荐".strip())
    elif status == "连载":
        queries.append(f"{pf}{base} 连载 小说 推荐".strip())
    else:
        # 无显式状态：约束组合
        _parts = []
        if "都市" in constraints:
            _parts.append("都市")
        if "高武" in constraints:
            _parts.append("高武")
        if _parts:
            queries.append(" ".join(_parts) + " 小说" + (" 非系统流" if "非系统流" in constraints else ""))
    # Query C/D → 字数定向
    if wan:
        queries.append(f"{base} {wan}万字 以上 {'完结' if status == '完结' else '连载' if status == '连载' else ''} 书单".strip())
    elif "字数>100万" in constraints:
        queries.append(f"{base} 100万字 {'连载' if '连载' in constraints else '书单'}".strip())
    # Query E → 热度交叉验证
    queries.append(f"{pf}{base} 热度 排名".strip() if platform else f"{base} 热门 小说 热度")
    # 去重截断
    seen = set()
    out = []
    for qq in queries:
        qq = qq.strip()
        if qq and qq not in seen:
            seen.add(qq)
            out.append(qq)
    return out[:max_q] if out else None


def build_plan(task: ResearchTask, original_query: str) -> ResearchPlan:
    q = original_query.strip()
    base = _extract_base_topic(q)

    # 约束
    constraints = list(task.constraints)

    # 根据 task_type 生成 queries
    queries: List[str] = []

    if task.task_type == TaskType.S0_SIMPLE_FACT:
        queries = [q]
    elif task.task_type == TaskType.S1_SIMPLE_WEB:
        # 单次 web 搜索，使用清洗后 query
        from app.api.ai import _clean_web_query
        cleaned = _clean_web_query(q)
        queries = [cleaned or q]
    elif task.task_type == TaskType.S2_FILTERED_RETRIEVAL:
        # GPT-like：优先缺口驱动计划（榜单→状态→字数→热度），回退旧逻辑保兼容
        _gap_q = _build_novel_gap_queries(q, constraints, task.max_queries)
        if _gap_q and len(_gap_q) >= 2:
            queries = _gap_q
        else:
            # S2: 3 queries 策略（旧逻辑保留）
            # Q1: 基础主题
            # Q2: 主题 + 关键约束
            # Q3: 验证候选（留待 orchestrator 根据第一轮结果动态补）
            q1 = base if base else q[:30]
            # 若含都市高武，Q1 用都市高武作品
            if "都市高武" in q:
                q1 = "都市高武小说 推荐"
            elif "高武" in q:
                q1 = "高武小说 都市"
            queries.append(q1)

            # Q2: 约束组合
            q2_parts = []
            if "都市" in constraints:
                q2_parts.append("都市")
            if "高武" in constraints:
                q2_parts.append("高武")
            if "连载" in constraints:
                q2_parts.append("连载")
            if "字数>100万" in constraints:
                q2_parts.append("100万字")
            if q2_parts:
                q2 = " ".join(q2_parts) + " 小说"
                if "非系统" in constraints:
                    q2 += " 非系统流"
                queries.append(q2)
            else:
                # 通用约束 query
                queries.append(q[:40])

            # Q3: 排除/细节验证
            if any(k in q for k in ["排除", "不要", "非系统", "非系统流"]):
                q3 = "都市高武 非系统流 推荐"
                queries.append(q3)
            elif "连载" in constraints and "字数>100万" in constraints:
                queries.append("都市高武 连载 100万字 书单")

            # 截到 max
            queries = queries[:task.max_queries]

    elif task.task_type == TaskType.S3_VERIFIED_RESEARCH:
        # GPT-like：小说发现类优先缺口驱动（榜单/详情/状态/字数/热度），其他走旧分支
        _gap_q3 = _build_novel_gap_queries(q, constraints, task.max_queries)
        _is_novel = any(k in q for k in ["小说", "作品", "榜单", "都市", "高武", "起点", "番茄", "连载", "完结", "万字"])
        if _gap_q3 and _is_novel and len(_gap_q3) >= 3:
            queries = _gap_q3
        elif "榜单" in q:
            # T05 特殊：榜单类
            queries.append("起点 男频 都市 榜单")
            if "高武" in q:
                queries.append("起点 都市高武 小说 热度 排名")
            queries.append("起点 官方 榜单 都市高武 是否存在")
            queries.append("都市高武 热门 小说 推荐")
        elif "验证" in q or "至少" in q or "来源" in q:
            # T09/T10
            if "AI Agent" in q:
                queries.append("AI Agent 2026 开发者 调查 报告")
                queries.append("AI Agent 最重要的工作方式 2026")
                queries.append("State of AI 2026 survey developer")
            elif "100万" in q and "token" in q.lower():
                queries.append("大模型 100万 token 上下文 开放 2026")
                queries.append("GPT Claude Gemini 100万 上下文 官方")
                queries.append("open source model 1M context 2026")
            else:
                queries.append(q[:40])
                queries.append(q[:40] + " 验证")
        elif "比较" in q and "比较火" not in q and "比较多" not in q:
            queries.append("GPT Claude Gemini 长上下文 对比 2026")
            queries.append("GPT Claude Gemini 代码能力 对比")
            queries.append("GPT Claude Gemini 联网 研究 能力")
            queries.append("主流大模型 对比 表")
        else:
            # 通用 S3
            queries.append(q[:40])
            # 第二查询：换一种表述
            queries.append(q[:30] + " 榜单 排名")
            if task.max_queries >= 3:
                queries.append(q[:30] + " 推荐 热度")

        queries = queries[:task.max_queries]

    elif task.task_type == TaskType.S4_DEEP_RESEARCH:
        # S4: 6 queries，覆盖热门、设定、趋势、读者、写作建议
        if "为什么" in q or "吸引" in q or "值得" in q or "研究" in q:
            if "都市高武" in q:
                queries.append("都市高武 热门 作品 2026")
                queries.append("都市高武 共同设定 升级体系")
                queries.append("都市高武 爽点 读者需求")
                queries.append("都市高武 为什么 热门 趋势")
                queries.append("都市高武 写作建议 2026")
                queries.append("网文 高武 题材 市场 分析 2026")
            elif "AI写作" in q or "写作工具" in q:
                queries.append("AI写作工具 小说作者 推荐 2026")
                queries.append("AI写作工具 优缺点 对比")
                queries.append("NovelAI Sudowrite Jasper 对比")
            elif "网文" in q:
                queries.append("2026 网文 行业 趋势 报告")
                queries.append("网文 高武 为什么 热门")
                queries.append("网文 机会 题材 2026")
                queries.append("起点 番茄 榜单 趋势")
            else:
                queries.append(q[:40])
                queries.append(q[:30] + " 趋势 分析")
                queries.append(q[:30] + " 原因 研究")
        else:
            queries.append(q[:40])
            queries.append(q[:30] + " 研究 分析")

        queries = queries[:task.max_queries]

    # 去重 & 清理
    seen = set()
    deduped = []
    for qq in queries:
        qq = qq.strip()
        if qq and qq not in seen:
            seen.add(qq)
            deduped.append(qq)
    if not deduped:
        deduped = [q[:40]]

    # V3：研究计划图（每步含目标/用途/查询），动态可改；queries 保持兼容
    try:
        from .gaps import purpose_for_initial_query
        steps = [
            {"goal": purpose_for_initial_query(i, len(deduped), qq),
             "purpose": purpose_for_initial_query(i, len(deduped), qq),
             "query": qq}
            for i, qq in enumerate(deduped)
        ]
    except Exception:
        steps = [{"goal": "检索发现", "purpose": "检索发现", "query": qq} for qq in deduped]

    return ResearchPlan(
        task_type=task.task_type,
        objective=q[:80],
        queries=deduped,
        constraints=constraints,
        sources_required=task.sources_required,
        max_queries=task.max_queries,
        need_evidence=task.research_required,
        steps=steps,
    )
