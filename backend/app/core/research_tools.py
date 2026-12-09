"""深度研究工具：把既有 ResearchController 接回 DSH 主链路。

职责边界：
- Controller 负责检索、阅读、证据绑定与冲突整理；
- 本工具只返回证据上下文和来源，不单独调用 LLM 生成第二份最终回答；
- DSH 主模型拿到结果后负责综合成文并保留来源。
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Dict

logger = logging.getLogger(__name__)


async def deep_research(
    query: str,
    depth: str = "verified",
    novel_id: str = "",
) -> Dict[str, Any]:
    """执行多源研究并返回可追溯证据；任何预算内失败都回落为最佳证据。"""
    topic = str(query or "").strip()
    if not topic:
        return {"success": False, "error": "研究目标不能为空"}

    from app.services.research.context import resolve as resolve_context
    from app.services.research.controller import ResearchController
    from app.services.research.query_planner import build_plan
    from app.services.research.synthesis import build_answer_context
    from app.services.research.task_detector import detect_task

    try:
        task = detect_task(topic)
        # 模型只有在需要多源研究时才调用本工具，因此即使关键词判成 S0/S1，
        # 也按调用方要求提升到 S2/S3；不改变普通对话的任务判定。
        wanted = str(depth or "verified").strip().lower()
        if wanted in {"deep", "s4", "深度"}:
            from app.services.research.models import TaskType
            task = replace(
                task,
                task_type=TaskType.S4_DEEP_RESEARCH,
                research_required=True,
                sources_required=max(2, task.sources_required),
                max_queries=max(4, task.max_queries),
            )
        elif not task.research_required or task.task_type.value in {"S0", "S1"}:
            from app.services.research.models import TaskType
            task = replace(
                task,
                task_type=TaskType.S2_FILTERED_RETRIEVAL,
                research_required=True,
                sources_required=max(2, task.sources_required),
                max_queries=max(3, task.max_queries),
            )

        plan = build_plan(task, topic)
        context = resolve_context(topic, novel_id=str(novel_id or "").strip() or None)
        controller = ResearchController(plan, topic, task, context=context)
        pack = await controller.run()
        answer_context = build_answer_context(
            pack.verified,
            pack.unverified,
            intent=pack.intent,
            conflict_resolutions=pack.conflict_resolutions,
            status=pack.status,
        )
        unknowns = list(getattr(pack, "unknowns", None) or pack.conflicts or [])
        if unknowns:
            answer_context += "\n\n【仍需说明的不确定性】\n" + "\n".join(
                f"- {str(item)[:300]}" for item in unknowns[:8]
            )

        sources = []
        seen = set()
        for source in pack.sources or []:
            if not isinstance(source, dict):
                continue
            url = str(source.get("url") or "").strip()
            key = url or str(source.get("title") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            sources.append({
                "title": str(source.get("title") or "")[:300],
                "url": url,
                "source_type": str(source.get("source_type") or source.get("type") or "")[:80],
            })

        return {
            "success": True,
            "status": str(pack.status or "DONE"),
            "objective": pack.objective,
            "summary": pack.summary,
            "answer_context": answer_context[:40000],
            "sources": sources[:30],
            "verified_count": len(pack.verified or []),
            "unverified_count": len(pack.unverified or []),
            "queries": list(pack.queries or [])[:20],
            "pages_read": int(getattr(pack, "pages_read", 0) or 0),
            "unknowns": [str(item)[:500] for item in unknowns[:8]],
            "instruction": "请只依据 answer_context 中的证据写最终报告；保留 sources 中对应 URL，无法确认处明确说明。",
        }
    except Exception as exc:  # noqa: BLE001 - 工具错误必须回到模型，不中断整个对话
        logger.warning("[ResearchTools] 研究失败: %s", exc, exc_info=True)
        return {
            "success": False,
            "error": "研究过程未能完成，请稍后重试或缩小研究范围",
            "error_kind": type(exc).__name__,
        }


def initialize_research_tools() -> None:
    """注册到统一工具总线，供 DSH 的 lzh_tools_search/lzh_tools_call 发现。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    AgentToolRegistry.register_tool(
        name="research.deep",
        description=(
            "对需要多源核验的主题执行深度研究：搜索、读取、证据绑定、冲突检查，"
            "返回可直接用于写报告的事实上下文、URL 来源和未确认项。"
            "适合市场/竞品/行业/作品资料研究；普通单句问答不要调用。"
        ),
        func=deep_research,
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "明确的研究目标、对象与约束"},
                "depth": {
                    "type": "string",
                    "enum": ["verified", "deep"],
                    "description": "verified=多源筛选验证；deep=更多查询与轮次",
                    "default": "verified",
                },
                "novel_id": {"type": "string", "description": "可选：研究所属作品上下文"},
            },
            "required": ["query"],
        },
        category="research",
        permission_level="READ",
    )
    logger.info("[ResearchTools] research.deep 已注册")
