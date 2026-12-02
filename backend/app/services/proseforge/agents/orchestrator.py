"""Multi-agent review orchestrator — migrated from ProseForge."""
from typing import Any, Dict

from .continuity import ContinuityAgent
from .character import CharacterAgent
from .prose import ProseAgent
from .plot import PlotAgent
from .reader import ReaderAgent
from .detail import DetailAgent
from .chief_editor import ChiefEditor


AGENT_REGISTRY = {
    "continuity": ContinuityAgent,
    "character": CharacterAgent,
    "prose": ProseAgent,
    "plot": PlotAgent,
    "reader": ReaderAgent,
    "detail": DetailAgent,
}

MODE_AGENTS = {
    "light": ["continuity", "prose", "plot"],
    "full": ["continuity", "character", "prose", "plot", "reader", "detail"],
}


async def run_agent_review(
    content: str,
    chapter_no: int = 0,
    mode: str = "light",
    context: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run multi-agent review and return comprehensive report."""
    context = context or {}
    config = config or {}
    agent_configs = config.get("agents", {})
    
    agent_names = MODE_AGENTS.get(mode, MODE_AGENTS["light"])
    
    agent_results = []
    for name in agent_names:
        agent_cls = AGENT_REGISTRY.get(name)
        if agent_cls is None:
            continue
        agent_cfg = agent_configs.get(name, {})
        agent = agent_cls(config=agent_cfg)
        try:
            result = await agent.review(content, chapter_no, context)
            agent_results.append(result)
        except Exception as exc:
            agent_results.append({
                "agent": name,
                "chapter": chapter_no,
                "score": 100,
                "status": "FAIL",
                "findings": [{"level": "FAIL", "message": f"Agent异常: {exc}", "evidence": "", "suggestion": "", "source": name}],
                "error": str(exc),
            })
    
    # Chief Editor synthesis
    chief = ChiefEditor(config=agent_configs.get("chief_editor", {}))
    chief_result = await chief.review(content, chapter_no, {"agent_results": agent_results})
    
    # Compute overall
    statuses = [r.get("status", "PASS") for r in agent_results]
    scores = [r.get("score", 0) for r in agent_results]
    fail_count = sum(1 for s in statuses if s == "FAIL")
    warn_count = sum(1 for s in statuses if s == "WARNING")
    
    if fail_count > 0:
        overall_status = "FAIL"
    elif warn_count >= 3:
        overall_status = "WARNING"
    else:
        overall_status = "PASS"
    
    overall_score = int(sum(scores) / max(1, len(scores)))
    
    return {
        "chapter": chapter_no,
        "mode": mode,
        "overall_score": overall_score,
        "status": overall_status,
        "agents": agent_results,
        "chief_editor": chief_result,
        "summary": {
            "total_agents": len(agent_results),
            "pass_count": sum(1 for s in statuses if s == "PASS"),
            "warn_count": warn_count,
            "fail_count": fail_count,
            "must_fix_count": len(chief_result.get("must_fix", [])),
            "should_fix_count": len(chief_result.get("should_fix", [])),
        },
    }