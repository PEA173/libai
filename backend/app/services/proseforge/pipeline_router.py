"""Unified Pipeline Router - chains agent review → guard check → revision"""
import logging
from app.services.proseforge.agents.orchestrator import run_agent_review
from app.services.guards.guard_registry import run_guards
from app.services.context_assembler import assemble_context

logger = logging.getLogger(__name__)


def _pick_overall_score(agents: dict | None, guards: dict | None) -> int | float:
    """取总分：审读结果优先（新键 overall_score，旧数据只有 score），其次守卫分。

    两个键同时存在且不一致时以 overall_score 为准。
    """
    if isinstance(agents, dict):
        score = agents.get("overall_score")
        if score is None:
            score = agents.get("score")
        if score is not None:
            return score
    if isinstance(guards, dict):
        score = guards.get("score")
        if score is not None:
            return score
    return 0


async def run_pipeline(
    text: str,
    chapter_no: int,
    mode: str = "light",
    novel_id: str = "",
    context: dict = None,
) -> dict:
    """
    Run unified pipeline: agents → guards → revision plan
    mode: "light" | "standard" | "deep"
    """
    results = {
        "mode": mode,
        "agents": None,
        "guards": None,
        "revision_plan": None,
        "overall_score": 0,
    }

    # Auto-populate context from DB if not provided
    if not context and novel_id:
        try:
            context_data = assemble_context(text, chapter_no, int(novel_id))
            context = {
                "characters": context_data.get("characters", []),
                "foreshadows": context_data.get("foreshadows", []),
            }
        except Exception as e:
            logger.warning(f"Context assembly failed: {e}")

    # Step 1: Agent review
    agent_mode = "light" if mode == "light" else "full"
    try:
        agent_results = await run_agent_review(
            text, chapter_no, mode=agent_mode, context=context
        )
        results["agents"] = agent_results
    except Exception as e:
        logger.warning(f"Agent review failed: {e}")
        results["agents"] = {"error": str(e)}
    
    # Step 2: Guard check
    guard_mode = "draft" if mode == "light" else "standard" if mode == "standard" else "submission"
    try:
        # run_guards 是同步函数（guard_registry.py）：这里不能 await。
        # 守卫全是内存里的正则/词表检查，耗时在毫秒级，直接调用不会阻塞事件循环，
        # 且与 /api/guard/* 端的调法一致（同一线程、同一上下文），故不加 to_thread。
        guard_results = run_guards(text, chapter_no, mode=guard_mode)
        results["guards"] = guard_results
    except Exception as e:
        logger.warning(f"Guard check failed: {e}")
        results["guards"] = {"error": str(e)}
    
    # Step 3: Calculate overall score
    results["overall_score"] = _pick_overall_score(results["agents"], results["guards"])
    
    # Step 4: Revision plan (deep mode only)
    if mode == "deep" and results["guards"]:
        findings = results["guards"].get("findings", [])
        if findings:
            try:
                from app.services.proseforge.revision.planner import generate_revision_plan
                plan = await generate_revision_plan(text, findings)
                results["revision_plan"] = plan
            except Exception as e:
                logger.warning(f"Revision planning failed: {e}")
                results["revision_plan"] = {"error": str(e)}
    
    return results
