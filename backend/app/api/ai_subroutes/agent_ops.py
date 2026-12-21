"""Agent 运维、记忆、技能、偏好与规划子路由"""
from pathlib import Path
from typing import Optional, Union, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException

from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel

router = APIRouter()


# ============================================================
# Agent-Reach 互联网能力管理端点
# ============================================================

@router.get("/agent-reach/status")
async def agent_reach_status():
    """获取 Agent-Reach 各渠道的健康状态。"""
    from app.services.agent_reach_bridge import get_channel_status, REACH_TOOLS
    channels = get_channel_status()
    return {
        "success": True,
        "channels": channels,
        "tools": [{"name": t["name"], "description": t["description"], "category": t["category"]} for t in REACH_TOOLS],
        "vendor_dir": str(Path(__file__).resolve().parents[4] / "vendor" / "agent-reach"),
    }


# 功能漏修复批2：触发 git pull 更新属写操作，只认设备密钥
@router.post("/agent-reach/update", dependencies=[Depends(require_destructive_auth)])
async def agent_reach_update():
    """手动触发 Agent-Reach 仓库更新(git pull)。"""
    from app.services.agent_reach_bridge import check_and_update
    result = await check_and_update(force=True)
    return {"success": result.get("status") in ("updated", "up_to_date"), **result}


# ============================================================
# P3 跨会话记忆管理（可见性 + 控制权）
# ============================================================

@router.get("/memory/stats")
async def ai_memory_stats():
    """情节记忆统计（总数/会话数/平均重要性/时间范围）"""
    from app.core.episodic_memory import get_episodic_memory
    return {"code": 0, "message": "success", "data": get_episodic_memory().get_stats()}


@router.get("/memory/list")
async def ai_memory_list(limit: int = 20):
    """最近记忆列表（时间倒序，供记忆管理 UI）"""
    from app.core.episodic_memory import get_episodic_memory
    items = get_episodic_memory().list_recent(limit)
    return {"code": 0, "message": "success", "data": items}


@router.get("/memory/search")
async def ai_memory_search(query: str = "", limit: int = 40, scope_key: str = ""):
    """跨会话全文检索（后台 SQLite FTS5 + LIKE 降级，返回关联会话、片段和相关度评分）"""
    from app.core.episodic_memory import get_episodic_memory
    q = (query or "").strip()
    if not q:
        return {"code": 0, "message": "success", "data": []}
    mem = get_episodic_memory()
    # 管理面默认全量（作者控制权）；传 scope_key 时按该归属+global 过滤
    results = mem.search_fts(query=q, limit=limit, scope_key=(scope_key or None))
    return {
        "code": 0,
        "message": "success",
        "data": [
            {
                "id": r.episode.id,
                "sessionId": r.episode.session_id,
                "role": r.episode.role,
                "content": r.episode.content,
                "score": r.score,
                "snippet": r.snippet,
                "timestamp": r.episode.timestamp,
                "scopeKey": getattr(r.episode, "scope_key", "global"),
            }
            for r in results
        ],
    }


@router.post("/memory/clear", dependencies=[Depends(require_destructive_auth)])
async def ai_memory_clear():
    """清空全部情节记忆（作者控制权兜底；前端须经确认门调用）"""
    from app.core.episodic_memory import get_episodic_memory
    deleted = get_episodic_memory().clear_all()
    return {"code": 0, "message": "success", "data": {"deleted": deleted}}


@router.delete("/memory/{episode_id}")
async def ai_memory_delete(episode_id: str):
    """删除单条情节记忆"""
    from app.core.episodic_memory import get_episodic_memory
    if not get_episodic_memory().delete_episode(episode_id):
        raise HTTPException(status_code=404, detail=f"记忆 {episode_id} 不存在或已删除")
    return {"code": 0, "message": "success", "data": {"deleted": episode_id}}


# ============================================================
# 技能管理
# ============================================================

@router.get("/skills/list")
async def ai_skills_list():
    """获取所有可用技能列表（统一定向至 skill_api 单一真源）"""
    from app.api.skill_api import list_all_skills
    return await list_all_skills()


@router.get("/skills/active")
async def ai_skills_active_get():
    """获取当前已配置激活的技能 ID 列表（统一定向至 skill_api 单一真源）"""
    from app.api.skill_api import get_active_skills
    return await get_active_skills()


@router.put("/skills/active")
async def ai_skills_active_set(request: dict):
    """保存激活技能 ID 列表（统一定向至 skill_api 单一真源）"""
    from app.api.skill_api import set_active_skills, ActiveSkillsRequest
    skill_ids = request.get("skill_ids")
    if skill_ids is None or not isinstance(skill_ids, list):
        raise HTTPException(status_code=400, detail="缺少合法的 skill_ids 列表")
    return await set_active_skills(ActiveSkillsRequest(skill_ids=skill_ids))


@router.put("/skills/active/{skill_id}")
async def ai_skills_active_toggle(skill_id: str, active: bool = True):
    """切换单个技能的激活状态（统一定向至 skill_api 单一真源）"""
    from app.api.skill_api import toggle_skill_active
    return await toggle_skill_active(skill_id=skill_id, active=active)


# ============================================================
# 偏好 UX 控制接口
# ============================================================

def _pref_display_label(source: str, status: str) -> str:
    """UI 展示标签：禁止把约束/推断/候选冒充为用户偏好。"""
    if status == "active":
        return "你的长期偏好"
    if status == "candidate":
        if source == "inferred_preference":
            return "系统推断（待确认）"
        return "待确认偏好"
    if status == "rejected":
        return "已拒绝"
    if status == "revoked":
        return "已撤销"
    if status == "expired":
        return "已过期"
    return status


@router.get("/preferences/status")
async def preferences_status(user_id: str = "default"):
    """偏好状态展示：长期偏好 / 待确认候选 / 质量状态（只读，不改 Ranking）。"""
    from app.services.preference_memory import get_active_preferences, get_candidate_display
    from app.services.preference_memory.quality import quality_label
    from app.services.preference_memory.control import get_control
    from app.services.recommendation.proactive import pending_asks
    active = get_active_preferences(user_id)
    candidates = get_candidate_display(user_id)
    pending = pending_asks(user_id)
    ask_item = pending.get("ask") if isinstance(pending, dict) else None
    asks_list = [ask_item] if isinstance(ask_item, dict) else []
    understanding_list = (
        pending.get("understanding", [])
        if isinstance(pending, dict) and isinstance(pending.get("understanding"), list)
        else []
    )
    active_items = []
    candidate_items = []
    items = []
    stale_count = 0
    for a in active:
        q_label = quality_label(a)
        if "stale" in q_label:
            stale_count += 1
        display_label = _pref_display_label(a.get("source", ""), "active")
        row = {
            "key": a.get("key"),
            "value": a.get("value"),
            "source": a.get("source"),
            "status": "active",
            "display": display_label,
            "display_label": display_label,
            "quality": q_label,
            "provenance": a.get("provenance", []),
            "scope": a.get("scope", "global"),
        }
        active_items.append(row)
        items.append(row)
    for c in candidates:
        src = c.get("source", "")
        display_label = _pref_display_label(src, "candidate")
        row = {
            "key": c.get("key"),
            "value": c.get("value"),
            "source": src,
            "status": "candidate",
            "display": display_label,
            "display_label": display_label,
            "provenance": c.get("provenance", []),
            "scope": c.get("scope", "global"),
            "confidence": c.get("confidence", 0.0),
        }
        candidate_items.append(row)
        items.append(row)
    overall_quality = (
        "stale（部分长期未使用）" if stale_count > 0 else "fresh（当前有效）"
    )
    return {
        "success": True,
        "user_id": user_id,
        "active": active_items,
        "candidates": candidate_items,
        "asks": asks_list,
        "understanding": understanding_list,
        "items": items,
        "total_active": len(active_items),
        "total_candidates": len(candidate_items),
        "pending_asks": pending,
        "control": get_control(user_id),
        "quality_status": overall_quality,
    }


def _control_status(user_id: str = "default"):
    from app.services.preference_memory.control import get_control
    ctrl = get_control(user_id)
    return {
        "success": True,
        "user_id": user_id,
        "control": ctrl,
        "proactive_enabled": ctrl.get("proactive_enabled", True),
        "ask_enabled": ctrl.get("ask_enabled", True),
    }


@router.get("/preferences/control")
async def preferences_control_get(user_id: str = "default"):
    """偏好与主动推荐总开关状态。"""
    return _control_status(user_id)


@router.post("/preferences/control")
async def preferences_control_set(request: dict):
    """设置主动推荐总开关 / 主动询问开关。"""
    from app.services.preference_memory.control import set_control
    user_id = request.get("user_id", "default")
    proactive_enabled = request.get("proactive_enabled") if "proactive_enabled" in request else None
    ask_enabled = request.get("ask_enabled") if "ask_enabled" in request else None
    ctrl = set_control(
        user_id=user_id,
        proactive_enabled=proactive_enabled,
        ask_enabled=ask_enabled,
    )
    return {
        "success": True,
        "user_id": user_id,
        "control": ctrl,
        "proactive_enabled": ctrl.get("proactive_enabled", True),
        "ask_enabled": ctrl.get("ask_enabled", True),
    }


@router.get("/preferences/transparency")
async def preferences_transparency(user_id: str = "default", query: str = "", peek: int = 5):
    """透明度接口：按用户当前 query 预览哪些偏好/任务约束会被注入，以及注入的依据。"""
    from app.services.recommendation.transparency import build_transparency
    result = build_transparency(user_id=user_id, query=query)
    return {"success": True, **result}


@router.post("/preferences/proactive")
async def preferences_proactive(request: dict):
    """触发一次主动推荐机会探测（供前端显式拉取推荐或巡检用）。"""
    from app.services.recommendation.proactive import decide_proactive
    user_id = request.get("user_id", "default")
    query = request.get("query", "")
    request_id = request.get("request_id")
    persona = request.get("persona", "neutral")
    result = decide_proactive(
        user_id=user_id, query=query, request_id=request_id, persona=persona,
    )
    return {"success": True, **result}


@router.post("/preferences/confirm")
async def preferences_confirm(request: dict):
    """用户确认一条待确认偏好（候选 → active）。"""
    from app.services.preference_memory import confirm_candidate
    user_id = request.get("user_id", "default")
    key = request.get("key", "")
    value = request.get("value", "")
    res = confirm_candidate(user_id=user_id, key=key, value=value)
    if isinstance(res, dict):
        return {"success": bool(res.get("ok", True)), **res, "key": key}
    return {"success": bool(res), "key": key}


@router.post("/preferences/reject")
async def preferences_reject(request: dict):
    """用户拒绝一条待确认偏好（候选 → rejected）。"""
    from app.services.preference_memory import reject_candidate
    user_id = request.get("user_id", "default")
    key = request.get("key", "")
    value = request.get("value", "")
    res = reject_candidate(user_id=user_id, key=key, value=value)
    if isinstance(res, dict):
        return {"success": bool(res.get("ok", True)), **res, "key": key}
    return {"success": bool(res), "key": key}


@router.post("/preferences/update")
async def preferences_update(request: dict):
    """用户显式修改/录入一条长期偏好（来源必记为 explicit_user）。"""
    from app.services.preference_memory import set_explicit_preference
    user_id = request.get("user_id", "default")
    key = request.get("key", "")
    value = request.get("value")
    scope = request.get("scope", "global")
    if not key:
        raise HTTPException(status_code=400, detail="key 不能为空")
    ok = set_explicit_preference(user_id=user_id, key=key, value=value, scope=scope)
    return {"success": ok, "key": key}


@router.post("/preferences/revoke")
async def preferences_revoke(request: dict):
    """用户撤销已生效的一条偏好（active → revoked）。"""
    from app.services.preference_memory import revoke_preference
    user_id = request.get("user_id", "default")
    key = request.get("key", "")
    ok = revoke_preference(user_id=user_id, key=key)
    return {"success": ok, "key": key}


@router.get("/preferences/trace")
async def preferences_trace(user_id: str = "default"):
    """偏好生命周期事件追溯（最近变更事件）。"""
    from app.services.preference_memory import get_preference_trace
    return {"user_id": user_id, "trace": get_preference_trace(user_id)}


@router.post("/preferences/feedback")
async def preferences_feedback(request: dict):
    """为偏好/主动推荐提供显式反馈（赞/踩/撤销）。"""
    from app.services.preference_memory import record_preference_feedback
    user_id = request.get("user_id", "default")
    key = request.get("key", "")
    signal = request.get("signal", "")
    ok = record_preference_feedback(user_id=user_id, key=key, signal=signal)
    return {"success": ok}


# ============================================================
# Agent Plan 规划执行接口
# ============================================================

@router.post("/agent-plan/generate")
async def api_generate_agent_plan(request: dict):
    """根据用户任务目标动态拆解生成 3-5 步执行计划"""
    from app.services.agent_plan_service import generate_agent_plan
    goal = request.get("goal", "")
    novel_id = request.get("novel_id")
    context = request.get("context")
    model = request.get("model")
    return await generate_agent_plan(goal=goal, novel_id=novel_id, context=context, model=model)


@router.post("/agent-plan/execute-step")
async def api_execute_agent_plan_step(request: dict):
    """调度执行单个规划步骤"""
    from app.services.agent_plan_service import execute_agent_plan_step
    step_id = request.get("step_id", "step-1")
    step = request.get("step") or {}
    goal = request.get("goal", "")
    novel_id = request.get("novel_id")
    model = request.get("model")
    task_id = request.get("task_id") or step.get("task_id") or step.get("plan_id") or ""
    plan_version = request.get("plan_version") or step.get("plan_version") or ""
    approval_ticket_id = request.get("approval_ticket_id") or request.get("ticket_id")
    return await execute_agent_plan_step(
        step_id=step_id,
        step=step,
        goal=goal,
        novel_id=novel_id,
        model=model,
        approval_ticket_id=approval_ticket_id,
        task_id=task_id,
        plan_version=plan_version,
    )


@router.post("/agent-plan/approve-step")
async def api_approve_agent_plan_step(request: dict):
    """用户审批批准 Plan Mode 中的 WRITE / SYSTEM 步骤执行"""
    from app.services.plan_approval_service import plan_approval_service
    from app.services.agent_plan_service import execute_agent_plan_step

    ticket_id = str(request.get("ticket_id") or "").strip()
    raw_action = request.get("action")

    if not ticket_id:
        raise HTTPException(status_code=400, detail="缺少审批凭据 ticket_id")

    if not raw_action or str(raw_action).strip().lower() not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="审批动作必须显式为 'approve' 或 'reject'")

    action = str(raw_action).strip().lower()

    ticket = plan_approval_service.get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="审批凭据不存在或已失效")

    # 任务与版本上下文匹配前置防御
    req_task_id = request.get("task_id")
    if req_task_id and ticket.task_id and str(req_task_id).strip() != str(ticket.task_id).strip():
        raise HTTPException(status_code=400, detail=f"任务上下文不匹配：凭据属于任务 {ticket.task_id}，但批准请求指定了 {req_task_id}")
    req_ver = request.get("plan_version")
    if req_ver and ticket.plan_version and str(req_ver).strip() != str(ticket.plan_version).strip():
        raise HTTPException(status_code=400, detail=f"计划版本不匹配：凭据属于版本 {ticket.plan_version}，但批准请求指定了 {req_ver}")

    if action == "reject":
        ok, err = plan_approval_service.reject_ticket(ticket_id)
        if not ok:
            raise HTTPException(status_code=400, detail=err or "拒绝失败")
        return {
            "code": 0,
            "success": True,
            "status": "rejected",
            "message": f"已成功拒绝写操作【{ticket.tool_name}】的执行",
        }

    # 执行批准：先通过状态机原子核准 Ticket
    ok, err = plan_approval_service.approve_ticket(ticket_id)
    if not ok:
        raise HTTPException(status_code=400, detail=err or "核准审批凭据失败")

    step = request.get("step") or {
        "id": ticket.step_id,
        "title": f"执行 {ticket.tool_name}",
        "toolCallName": ticket.tool_name,
        "targetDomain": "generic",
        "task_id": ticket.task_id,
        "plan_version": ticket.plan_version,
    }
    goal = request.get("goal") or "执行已批准的规划步骤"
    novel_id = request.get("novel_id") or ticket.novel_id
    model = request.get("model")
    task_id = request.get("task_id") or ticket.task_id or step.get("task_id") or ""
    plan_version = request.get("plan_version") or ticket.plan_version or step.get("plan_version") or ""

    return await execute_agent_plan_step(
        step_id=ticket.step_id,
        step=step,
        goal=goal,
        novel_id=novel_id,
        model=model,
        approval_ticket_id=ticket_id,
        task_id=task_id,
        plan_version=plan_version,
    )


@router.get("/agent-plan/task-status/{task_id}")
async def api_get_agent_plan_task_status(task_id: str, novel_id: Optional[Union[int, str]] = None):
    """获取指定任务的 Agent 计划状态及各步骤执行/审批结果"""
    from app.services.agent_plan_service import get_task_plan_status
    return get_task_plan_status(task_id=task_id, novel_id=novel_id)



