"""只读 workflow 运行时（P0-4 最小 DAG 实现）。

支持：
- step.id + step.depends_on 的 DAG（拓扑排序）
- 只允许 READ 工具
- 失败即停
- 最多 8 步

不做：条件分支、循环、并行、写工具嵌套、持久化。
写操作仍必须走确认门，不能由一个“工作流”绕过。

T-013i：每一步真正执行前都必须过 authorize_tool（与 job 同一道门）。档位来自
调用方会话 ctx（workflow_run(steps, ctx=...) / bind_caller_ctx()），缺 ctx 即
None = global；被拒的步骤不执行，拒绝体写进该步结果，其余步骤按“失败即停”语义不再执行。
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.core.agent_tool_registry import AgentToolRegistry
from app.core.job_runtime import authorize_step, caller_tier

MAX_WORKFLOW_STEPS = 8


def _topo_steps(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 id/depends_on 做稳定拓扑排序；检测重复 id、缺失依赖、环。"""
    indexed: List[tuple[int, str, Dict[str, Any]]] = []
    seen: set[str] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError(f"step {index} 不是对象")
        sid = str(step.get("id") or f"step_{index}").strip()
        if not sid:
            raise ValueError(f"step {index} 的 id 为空")
        if sid in seen:
            raise ValueError(f"step id 重复: {sid}")
        seen.add(sid)
        indexed.append((index, sid, step))

    by_id = {sid: (index, step) for index, sid, step in indexed}
    deps: Dict[str, List[str]] = {}
    for index, sid, step in indexed:
        raw = step.get("depends_on") or []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            raise ValueError(f"step {sid} 的 depends_on 必须是数组")
        cleaned = [str(d).strip() for d in raw if str(d).strip()]
        for d in cleaned:
            if d not in by_id:
                raise ValueError(f"step {sid} 依赖不存在的 step: {d}")
        deps[sid] = cleaned

    order: List[str] = []
    ready = [sid for _, sid, _ in indexed if not deps[sid]]
    ready.sort(key=lambda s: by_id[s][0])
    while ready:
        sid = ready.pop(0)
        order.append(sid)
        for _, other, _ in indexed:
            if sid in deps[other]:
                deps[other] = [d for d in deps[other] if d != sid]
                if not deps[other] and other not in order and other not in ready:
                    ready.append(other)
        ready.sort(key=lambda s: by_id[s][0])

    if len(order) != len(indexed):
        remaining = [sid for _, sid, _ in indexed if sid not in order]
        raise ValueError(f"workflow 存在循环依赖: {remaining}")
    return [by_id[sid][1] for sid in order]


async def run_workflow(steps: List[Dict[str, Any]], *, ctx: Any = None) -> Dict[str, Any]:
    """按 DAG 顺序执行只读步骤。

    ctx 只由进程内调用方显式注入（会话 RuntimeContext / LoopContext），用于取档位；
    它不是工具参数，schema 里没有 tier。
    """
    tier = caller_tier(ctx)
    if not isinstance(steps, list) or not steps:
        return {"success": False, "error": "steps 必须是非空数组"}
    if len(steps) > MAX_WORKFLOW_STEPS:
        return {"success": False, "error": f"steps 最多 {MAX_WORKFLOW_STEPS} 步"}
    try:
        ordered = _topo_steps(steps)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    readonly = AgentToolRegistry.get_read_only_tool_names()
    results: List[Dict[str, Any]] = []
    for index, step in enumerate(ordered):
        name = str(step.get("tool") or step.get("name") or "").strip()
        args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        sid = str(step.get("id") or f"step_{index}").strip()
        if not name:
            return {"success": False, "error": f"step {sid} 缺少 tool", "steps": results}
        if name == "workflow_run":
            return {"success": False, "error": "workflow_run 不允许嵌套自身", "steps": results}
        if name not in readonly:
            return {
                "success": False,
                "error": f"step {sid} 的 {name} 不是只读工具；workflow 不允许写操作",
                "steps": results,
            }

        denial = authorize_step(name, tier, AgentToolRegistry)
        if denial is not None:
            # 门禁拒绝：该步不执行，拒绝体即为该步结果；沿用“失败即停”语义（后续步骤不再执行）
            results.append({
                "index": index,
                "id": sid,
                "tool": name,
                "arguments": args,
                "success": False,
                "denied": True,
                "result": denial,
            })
            return {
                "success": False,
                "error": f"step {sid} 被门禁拒绝（{denial.get('code')}）",
                "steps": results,
                "tier": tier,
            }

        result = await AgentToolRegistry.execute_tool(name, args)
        ok = bool(result.get("success")) if isinstance(result, dict) else False
        results.append({
            "index": index,
            "id": sid,
            "tool": name,
            "arguments": args,
            "success": ok,
            "result": result,
        })
        if not ok:
            return {"success": False, "error": f"step {sid} 执行失败", "steps": results, "tier": tier}

    return {"success": True, "steps": results, "count": len(results), "tier": tier}


async def workflow_run_tool(
    steps: List[Dict[str, Any]] = None, *, ctx: Any = None
) -> Dict[str, Any]:
    """Agent 工具入口：steps=[{id?, tool, arguments?, depends_on?}, ...]（只读）。

    ctx 同样是进程内注入的会话上下文（模型侧 schema 里没有 tier）。
    """
    return await run_workflow(steps or [], ctx=ctx)


def register_workflow_tool() -> None:
    AgentToolRegistry.register_tool(
        name="workflow_run",
        description="执行最多 8 步的只读 DAG workflow（depends_on 拓扑排序；写操作仍走确认门）",
        func=workflow_run_tool,
        schema={
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "tool": {"type": "string"},
                            "arguments": {"type": "object"},
                            "depends_on": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["tool"],
                    },
                },
            },
            "required": ["steps"],
        },
        category="system",
        permission_level="READ",
    )
