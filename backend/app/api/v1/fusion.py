"""
融合工作台 V2 API 路由（Fusion Workspace）

输入模型重构：融合输入是 assets[]（可加工创作资产）+ recipe{}，
不再是整本书（source_books 仅兼容 legacy，本路由不接收）。

四层领域模型：
- FusionSession   → 会话 CRUD（自动保存 + 状态恢复）
- FusionAsset     → 会话内资产 CRUD（选择/改造/组合）
- FusionBlueprint → 方案生成/编辑/采用/原创检查/进入孵化
- FusionVersion   → 版本快照（查看/恢复/复制）

原则：AI 永远只生成建议（draft），作者「采用/确认」后才成为正式 Blueprint。
所有 LLM 调用统一走 app.core.llm_helper.call_llm（规则 C）。
"""
import json
import logging
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import StreamingResponse

from app.models.fusion import (
    FusionAssetCreate,
    FusionAssetUpdate,
    FusionSessionCreate,
    FusionSessionUpdate,
    FusionGenerateRequest,
    FusionBlueprintUpdate,
    FusionVersionCreate,
    FusionProposeRequest,
    FusionDecisionCreate,
    IncubateRequest,
)
from app.services import fusion_workspace_service as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/fusion", tags=["融合工作台 V2"])


# ================= 会话 =================

@router.post("/sessions")
async def create_session(payload: FusionSessionCreate):
    """创建融合会话（可携带初始资产）"""
    try:
        initial = [a.model_dump() for a in payload.initial_assets] if payload.initial_assets else []
        session = await svc.create_session(
            name=payload.name,
            status=payload.status,
            initial_assets=initial,
            skill_id=payload.skill_id,
            skill_title=payload.skill_title,
        )
        return {"session": session}
    except Exception as e:
        logger.error("[融合工作台] 创建会话失败: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sessions")
async def list_sessions(status: str | None = None, limit: int = 50):
    """列出融合会话（按最近保存倒序）"""
    sessions = await svc.list_sessions(status=status, limit=limit)
    return {"sessions": sessions}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    """获取会话（含资产列表，用于刷新后恢复）"""
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    return {"session": session}


@router.get("/sessions/{session_id}/chat-stage")
async def get_chat_stage(session_id: str):
    """AI 聊天熔炼阶段状态（页签联动真源）。

    聊天熔炼的方向/候选/挑定/扩写/蓝图阶段落 fusion_stage_state，
    此前融合方案页签读不到，用户在聊天走完仍看到「已拍板 0 条/尚未生成」。
    无记录 = 聊天还没开始（started=false），不编造阶段。
    """
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    from app.core import fusion_state as fs
    state = fs.load_state(session_id)
    if not state:
        return {"chat_stage": {"started": False, "stage": "", "direction_answers": "",
                                "picked_no": 0, "picked_title": "", "coverage_missing": []}}
    return {"chat_stage": {
        "started": True,
        "stage": state.get("stage") or "direction",
        "direction_answers": state.get("direction_answers") or "",
        "picked_no": int(state.get("picked_no") or 0),
        "picked_title": state.get("picked_title") or "",
        "coverage_missing": fs.coverage_missing(session_id),
    }}


@router.patch("/sessions/{session_id}")
async def update_session(session_id: str, payload: FusionSessionUpdate):
    """局部更新会话（自动保存语义：更新即刷新 saved_at）"""
    patch = payload.model_dump(exclude_none=True)
    session = await svc.update_session(session_id, patch)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    return {"session": session}


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    """删除融合会话及其关联资产/方案/版本"""
    ok = await svc.delete_session(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    return {"ok": True, "session_id": session_id}


# ================= 资产 =================

@router.post("/sessions/{session_id}/assets")
async def add_asset(session_id: str, payload: FusionAssetCreate):
    """添加资产到会话（资产生成：选择/拆解/对标字段映射后的资产片段）"""
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    asset_id, created = await svc.create_asset(session_id, payload.model_dump())
    asset = await svc.get_asset(session_id, asset_id)
    return {"asset": asset, "duplicate": not created}


@router.patch("/sessions/{session_id}/assets/{asset_id}")
async def update_asset(session_id: str, asset_id: str, payload: FusionAssetUpdate):
    """更新资产（标题/内容/选中状态/作者改造版本等）"""
    patch = payload.model_dump(exclude_none=True)
    asset = await svc.update_asset(session_id, asset_id, patch)
    if not asset:
        raise HTTPException(status_code=404, detail=f"资产不存在: {asset_id}")
    return {"asset": asset}


@router.delete("/sessions/{session_id}/assets/{asset_id}")
async def delete_asset(session_id: str, asset_id: str):
    """删除资产（作者中途反悔：移除资产，不影响其他内容）"""
    ok = await svc.delete_asset(session_id, asset_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"资产不存在: {asset_id}")
    return {"ok": True}


# ================= 讨论与拍板（替代"设各书占比"） =================
# 为什么不设占比（用户裁定）：①作者无法判断「《凡骨》35%」意味着成品里哪几句是谁的；
# ②占比把融合退化成加权平均，最容易产出没有作者主张的四不像；
# ③真正的决策是「从哪本借什么、为什么借、会不会撞车」——逐条、有理由的判断。

@router.post("/sessions/{session_id}/propose")
async def propose_fusion(session_id: str, payload: FusionProposeRequest):
    """AI 给出融合主张（讨论第一步）：[{topic, recommendation, why, options[], risk}]。

    **不生成任何百分比**；AI 失败返回空主张 + ai_available=false，不破坏会话。
    """
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")

    if payload.assets:
        assets = [a.model_dump() for a in payload.assets]
    else:
        assets = [a for a in session.get("assets", []) if a.get("selected", True)]
    if not assets:
        raise HTTPException(status_code=400, detail="请先选择要融合的书或熔卡")

    return await svc.propose_decisions(session_id, assets, payload.need, payload.operator)


@router.post("/sessions/{session_id}/candidates")
async def generate_fusion_candidates(session_id: str, payload: FusionProposeRequest):
    """第一阶段：自动拆解源书（通用技巧 vs 必须剥离设定）+ 生成 3 套带评分原创融合方向。"""
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")

    if payload.assets:
        assets = [a.model_dump() for a in payload.assets]
    else:
        assets = [a for a in session.get("assets", []) if a.get("selected", True)]
    if not assets:
        raise HTTPException(status_code=400, detail="请先选择要融合的书或创作资产")

    return await svc.generate_candidates(session_id, assets, payload.need, payload.operator)


@router.post("/sessions/{session_id}/decisions")
async def append_decision(session_id: str, payload: FusionDecisionCreate):
    """追加一条拍板记录（采纳 / 否决 / 改成什么），返回最新 decisions。

    同一议题以最新一次裁决为准（作者改主意是覆盖，不是叠加矛盾约束）。
    """
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    if payload.verdict not in svc.DECISION_VERDICTS:
        raise HTTPException(status_code=400, detail=f"未知裁决: {payload.verdict}")
    if not payload.topic.strip():
        raise HTTPException(status_code=400, detail="请填写决策议题")
    try:
        decisions = await svc.append_decision(session_id, payload.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"decisions": decisions}


# ================= 生成方案 =================

@router.post("/sessions/{session_id}/generate")
async def generate_blueprint(session_id: str, payload: FusionGenerateRequest):
    """生成融合方案（Blueprint 草稿）。

    输入：assets[]（可携带；为空则使用会话内已选中的资产）+ recipe{}
    （recipe.decisions = 作者逐条拍板的决策，作为生成硬约束；不再有书级权重）。
    LLM 失败：返回 ai_available=false + fallback 草稿，绝不破坏 session / 资产 / 作者内容。
    """
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")

    # 资产解析：请求体优先；否则用会话内已选中资产
    # 注意：请求体 assets 是「本次参与融合的输入快照」（含作者最新 modified_content），
    # 直接用于 prompt 构建，**不重复落库**（否则每次生成素材池资产翻倍）。
    if payload.assets:
        assets = [a.model_dump() for a in payload.assets]
    else:
        assets = [a for a in session.get("assets", []) if a.get("selected", True)]

    if not assets:
        raise HTTPException(status_code=400, detail="请至少选择一项创作资产（或在会话中加入资产）")

    recipe = payload.recipe.model_dump()
    result = await svc.generate_blueprint(session_id, assets, recipe)
    return {
        "blueprint": result["blueprint"],
        "ai_available": result["ai_available"],
        "error": result["error"] if not result["ai_available"] else "",
    }


@router.post("/sessions/{session_id}/generate/stream")
async def generate_blueprint_stream(session_id: str, request: Request, payload: FusionGenerateRequest):
    """流式生成融合方案：真实 stage 事件 + done/error。

    **进度必须是真事件，不是演出来的**（用户明确要求）。这里用「诚实合并」：
    svc.generate_blueprint 内部只有一次 call_llm，摆 analyze/fuse/compose 四个阶段就是假进度，
    所以只发两个阶段：

    1) read_sources（state=done）—— 建流之前路由确实已经把资产全部读进内存，
       detail 带可核对的 assets 数量 / 字数 / 来源数 / 已拍板条数；
    2) generate（running → done/error）—— 紧接着 await 的那一次真实 LLM 长调用：
       调用开始前发 running，返回后发 done 并带真实耗时 elapsed_ms、已填模块数。

    最后 done 带结果摘要。异常发 error 且**不发 done**。
    客户端断开（request.is_disconnected）：不调用模型、不写库、不再发任何事件。
    """
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    if payload.assets:
        assets = [a.model_dump() for a in payload.assets]
    else:
        assets = [a for a in session.get("assets", []) if a.get("selected", True)]
    if not assets:
        raise HTTPException(status_code=400, detail="请至少选择一项创作资产（或在会话中加入资产）")
    recipe = payload.recipe.model_dump()

    # read_sources 的事实必须在建流前就成立：资产此刻已经在内存里
    total_chars = sum(len(svc.effective_asset_content(a)) for a in assets)
    sources = sorted({str(a.get("source_work_title") or "").strip() for a in assets} - {""})
    decisions_count = len(recipe.get("decisions") or [])

    def _sse(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    GENERATE_LABEL = "AI 生成融合方案"

    async def event_stream():
        started = time.monotonic()

        def _at() -> int:
            return int((time.monotonic() - started) * 1000)

        async def _client_gone() -> bool:
            return bool(await request.is_disconnected())

        # ① 真实已完成：资产已在建流前全部读入（数量/字数/来源数可核对，不是预估）
        yield _sse({
            "type": "stage", "key": "read_sources", "label": "读取创作资产",
            "state": "done", "at": 0,
            "detail": {
                "assets": len(assets),
                "chars": total_chars,
                "sources": len(sources),
                "decisions": decisions_count,
            },
        })

        if await _client_gone():
            return

        # ② 真实开始：下面这一次 await 就是唯一的 LLM 长调用
        call_started = time.monotonic()
        yield _sse({
            "type": "stage", "key": "generate", "label": GENERATE_LABEL,
            "state": "running", "at": _at(),
            "detail": {"assets": len(assets), "chars": total_chars, "decisions": decisions_count},
        })
        try:
            result = await svc.generate_blueprint(session_id, assets, recipe, should_abort=_client_gone)
        except Exception as e:  # noqa: BLE001 - SSE 必须把失败变成 error 事件
            logger.exception("[融合工作台] 流式生成失败")
            yield _sse({
                "type": "stage", "key": "generate", "label": GENERATE_LABEL,
                "state": "error", "at": _at(), "detail": {"error": str(e)},
            })
            yield _sse({"type": "error", "detail": str(e), "at": _at()})
            return  # 失败不发 done

        if result.get("aborted"):
            # 客户端已断开：服务层已跳过落库，这里也不再写任何事件（socket 已经没人读了）
            logger.info("[融合工作台] 客户端断开，流式生成中止（session=%s）", session_id)
            return

        blueprint = result.get("blueprint") or {}
        modules_total = len(svc.BLUEPRINT_FIELDS)
        modules_filled = sum(
            1 for name in svc.BLUEPRINT_FIELDS if str(blueprint.get(name) or "").strip()
        )
        elapsed_ms = int((time.monotonic() - call_started) * 1000)
        ai_available = bool(result.get("ai_available"))

        # ③ 真实完成：耗时/已填模块数都是这次调用量出来的
        yield _sse({
            "type": "stage", "key": "generate", "label": GENERATE_LABEL,
            "state": "done", "at": _at(),
            "detail": {
                "elapsed_ms": elapsed_ms,
                "ai_available": ai_available,
                "modules": modules_filled,
                "modules_total": modules_total,
                "blueprint_id": str(blueprint.get("id") or ""),
            },
        })
        yield _sse({
            "type": "done",
            "at": _at(),
            "elapsed_ms": elapsed_ms,
            "data": {
                "blueprint": blueprint or None,
                "ai_available": ai_available,
                "modules": modules_filled,
                "modules_total": modules_total,
                "assets": len(assets),
                "decisions": decisions_count,
            },
        })

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/sessions/{session_id}/blueprints")
async def list_blueprints(session_id: str):
    """列出会话全部方案（版本记录）"""
    blueprints = await svc.list_blueprints(session_id)
    return {"blueprints": blueprints}


@router.patch("/blueprints/{blueprint_id}")
async def update_blueprint(blueprint_id: str, payload: FusionBlueprintUpdate):
    """作者手动编辑方案字段 / 确认采用（status → adopted）。

    作者编辑内容 = 当前真值；AI 草稿仅在作者采用后进入正式 Blueprint。
    """
    # 先定位所属 session
    bp = await _find_blueprint(blueprint_id)
    if not bp:
        raise HTTPException(status_code=404, detail=f"方案不存在: {blueprint_id}")
    patch = payload.model_dump(exclude_none=True)
    updated = await svc.update_blueprint(bp["session_id"], blueprint_id, patch)
    return {"blueprint": updated}


@router.post("/sessions/{session_id}/adopt")
async def adopt_blueprint(session_id: str, payload: dict | None = None):
    """确认采用当前方案（AI 草稿 → 正式 Blueprint），并固化版本快照。

    请求体可选 {blueprint_id}（默认会话 current_blueprint_id）。
    """
    body = payload or {}
    blueprint_id = body.get("blueprint_id") or ""
    if not blueprint_id:
        session = await svc.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
        blueprint_id = session.get("current_blueprint_id") or ""
    if not blueprint_id:
        raise HTTPException(status_code=400, detail="请先生成融合方案")

    current = await svc.get_blueprint(session_id, blueprint_id)
    if not current:
        raise HTTPException(status_code=404, detail=f"方案不存在: {blueprint_id}")
    missing = svc.unconfirmed_modules(current)
    if missing:
        # 逐模块采用是整体固化的前置：没逐项看过的模块不许被一键固化冒充确认
        raise HTTPException(
            status_code=409,
            detail=f"还有 {len(missing)} 个模块未逐项采用（{', '.join(missing)}），请逐项采用/修改/丢弃后再确认固化",
        )
    bp = await svc.update_blueprint(session_id, blueprint_id, {"status": svc.BP_ADOPTED})
    version = await svc.create_version(session_id, blueprint_id, version="")
    return {"blueprint": bp, "version": version}


# ================= 版本 =================

@router.post("/sessions/{session_id}/versions")
async def create_version(session_id: str, payload: FusionVersionCreate):
    """固化当前方案为版本快照（版本号自动递增 V1→V2→V3）"""
    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    blueprint_id = session.get("current_blueprint_id") or ""
    if not blueprint_id:
        raise HTTPException(status_code=400, detail="请先生成融合方案")
    version = await svc.create_version(
        session_id, blueprint_id,
        version=payload.version,
        recipe=payload.recipe.model_dump() if payload.recipe else {},
    )
    return {"version": version}


@router.get("/sessions/{session_id}/versions")
async def list_versions(session_id: str):
    """列出会话全部版本快照"""
    versions = await svc.list_versions(session_id)
    return {"versions": versions}


@router.post("/sessions/{session_id}/versions/{version_id}/restore")
async def restore_version(session_id: str, version_id: str):
    """恢复版本：将版本快照复制为新草稿方案（不覆盖旧方案，作者可继续编辑）"""
    try:
        blueprint = await svc.restore_version(session_id, version_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"blueprint": blueprint}


# ================= 原创性检查 =================

@router.post("/blueprints/{blueprint_id}/originality-check")
async def originality_check(blueprint_id: str):
    """原创性检查（创作相似度辅助检查，非法律结论）"""
    bp = await _find_blueprint(blueprint_id)
    if not bp:
        raise HTTPException(status_code=404, detail=f"方案不存在: {blueprint_id}")
    report = await svc.run_originality_check(bp["session_id"], blueprint_id)
    return {"originality_report": report}


# ================= 孵化写回 =================

@router.post("/blueprints/{blueprint_id}/incubate")
async def incubate_blueprint(blueprint_id: str, payload: IncubateRequest):
    """融合方案 → 孵化中心。

    孵化项目容器由前端 IndexedDB 创建（useIncubationStore.createProject），
    后端记录血缘（Blueprint ← IncubationProject）并返回方案数据供前端注入孵化上下文。
    """
    bp = await _find_blueprint(blueprint_id)
    if not bp:
        raise HTTPException(status_code=404, detail=f"方案不存在: {blueprint_id}")
    project_id = payload.project_id or ""
    if not project_id:
        raise HTTPException(status_code=400, detail="请先创建孵化项目容器")
    result = await svc.mark_incubated(bp["session_id"], blueprint_id, project_id)
    # 记忆转化继承：熔炼期 fusion 归属改挂孵化项目（best-effort，不阻断写回）
    memory_inherited = {}
    try:
        from app.core.memory_scope import inherit_memory_scope

        memory_inherited = inherit_memory_scope(
            f"fusion:{bp['session_id']}", f"project:{project_id}")
    except Exception as exc:  # noqa: BLE001
        memory_inherited = {"errors": [str(exc)]}
    effective_project_id = str((result or {}).get("incubation_project_id") or project_id)
    return {"blueprint": result, "project_id": effective_project_id,
            "already_incubated": bool((result or {}).get("already_incubated")),
            "memory_inherited": memory_inherited}


class MaterializeRequest(BaseModel):
    """融合方案落地为正式作品的可选覆盖项。"""
    title: str = ""


@router.post("/blueprints/{blueprint_id}/materialize")
async def materialize_blueprint(blueprint_id: str, payload: MaterializeRequest):
    """Step 3：把已确认的融合方案落成正式作品（幂等）。

    - 复用 /novel/from-incubation 的建书/世界观/人物/主线大纲/首章事务
    - source_incubation_final_id = fusion:<blueprint_id> 作为幂等键
    - 重复点击返回同一本书，不重复建书
    """
    bp = await _find_blueprint(blueprint_id)
    if not bp:
        raise HTTPException(status_code=404, detail=f"方案不存在: {blueprint_id}")
    if bp.get("status") != "adopted":
        raise HTTPException(status_code=409, detail="请先「确认采用」融合方案，再落地成书")

    idem = f"fusion:{blueprint_id}"
    from app.core.database import get_db

    async for db in get_db():
        try:
            cur = await db.execute(
                "SELECT id, title FROM novels WHERE source_incubation_final_id = ? LIMIT 1",
                (idem,),
            )
            row = await cur.fetchone()
            if row:
                # 幂等重试补记忆继承（熔炼 -> 作品）
                try:
                    from app.core.memory_scope import inherit_memory_scope

                    inherit_memory_scope(f"fusion:{bp['session_id']}", f"novel:{row[0]}")
                except Exception:
                    pass
                return {
                    "code": 0, "message": "already_materialized",
                    "novel_id": row[0], "title": row[1], "idempotent": True,
                }
        finally:
            await db.close()

    session = await svc.get_session(bp["session_id"])
    title = (payload.title or (session or {}).get("name") or "融合作品").strip()
    if title in ("新建融合工作台", "融合工作台"):
        title = f"{title}·{blueprint_id[-4:]}"

    from app.api.novel import FromIncubationRequest, create_novel_from_incubation

    req = FromIncubationRequest(
        title=title,
        description=bp.get("story_core") or bp.get("positioning") or "",
        one_liner=bp.get("story_core") or bp.get("positioning") or "",
        selling_point=bp.get("selling_points") or "",
        story_core=bp.get("story_core") or "",
        target_reader=bp.get("target_reader") or "",
        source_incubation_id=bp.get("session_id") or "",
        source_incubation_final_id=idem,
        world_fields={
            "cognition": bp.get("worldview") or "",
            "rule_story_binding": bp.get("main_conflict") or "",
            "evolution_blank": bp.get("commercial_strategy") or "",
        },
        characters_fields={
            "protagonist": bp.get("characters") or "",
            "behavior_logic": bp.get("writing_rules") or "",
        },
        outline_fields={
            "starting_point": bp.get("opening_hook") or "",
            "core_conflict": bp.get("main_conflict") or "",
            "main_goal": bp.get("plot_framework") or "",
            "driving_force": bp.get("pleasure_mechanism") or "",
            "key_nodes": bp.get("plot_framework") or "",
            "development_stages": bp.get("rhythm") or "",
            "final_direction": bp.get("commercial_strategy") or "",
        },
        source_texts=[str(a.get("content") or "")[:2000] for a in (bp.get("source_assets") or [])][:8],
        idempotency_key=idem,
    )
    result = await create_novel_from_incubation(req)
    return {"code": 0, "message": "materialized", **result, "idempotent": False}


# ================= 超长源书分批提炼（方案 2：百万字级无上限读入） =================

class FusionDigestRequest(BaseModel):
    max_chunk_chars: int = 32000


def _split_chapters_for_digest(content: str, max_chunk_chars: int = 32000) -> list[str]:
    """按「第 N 章」边界切分超长正文，保证每段不超过 max_chunk_chars。"""
    import re
    text = (content or "").strip()
    if not text:
        return []
    parts = re.split(r"(?=^第\s*\d+\s*章)", text, flags=re.MULTILINE)
    parts = [p.strip() for p in parts if p.strip()]
    if not parts:
        return [text[i:i + max_chunk_chars] for i in range(0, len(text), max_chunk_chars)]
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for p in parts:
        if buf_len + len(p) > max_chunk_chars and buf:
            chunks.append("\n\n".join(buf))
            buf = [p[:max_chunk_chars]]
            buf_len = len(buf[0])
        else:
            buf.append(p[:max_chunk_chars])
            buf_len += len(buf[-1])
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


@router.post("/sessions/{session_id}/digest-sources")
async def digest_session_sources(session_id: str, payload: FusionDigestRequest | None = None):
    """分批提炼当前融合会话中已落库的超长源书正文（支持百万字级），返回高密度结构化拆书骨架 + 开篇样本。"""
    import asyncio
    import re
    from app.core.llm_helper import call_llm

    session = await svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"融合会话不存在: {session_id}")
    assets = session.get("assets") or []
    book_assets = [a for a in assets if str(a.get("content") or "").strip()]
    if not book_assets:
        return {"code": 0, "data": {"session_id": session_id, "digests": [], "total_source_chars": 0}}

    max_chunk = max(12000, min(60000, int((payload.max_chunk_chars if payload else 32000) or 32000)))
    sem = asyncio.Semaphore(5)

    async def _digest_chunk(book_title: str, chunk_idx: int, total_chunks: int, chunk_text: str) -> str:
        async with sem:
            prompt = (
                f"你是资深网文爆款拆书主编。以下是参考书《{book_title}》的第 {chunk_idx}/{total_chunks} 段正文。\n"
                "请用高密度、可复用的拆书笔记格式提炼本段核心内容（400~700字），必须包含：\n"
                "1. 本段覆盖的章节号与核心事件推进（逐章一句话）；\n"
                "2. 核心卖点、金手指/信息差用法与爽点兑现手法；\n"
                "3. 情绪张力与节奏曲线（1~10分走势 + 关键卡点/章末钩子）；\n"
                "4. 可迁移的写作技法（禁止复述流水账、禁止文学赏析空话）。\n\n"
                f"【正文片段】\n{chunk_text}"
            )
            try:
                res = await call_llm(
                    messages=[
                        {"role": "system", "content": "你是资深网文主编，只输出高密度结构化拆书干货。"},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.3,
                    max_tokens=1200,
                    timeout_seconds=120,
                )
                txt = str(res or "").strip()
                if len(txt) >= 300:
                    return txt
                if txt:
                    # 骨架下限：太短的提炼（实测 103 字）重试一次，仍短则带标记返回，
                    # 不让薄骨架静默进提示词冒充拆完
                    logger.warning(
                        "[fusion digest] 骨架过短重试 (%s #%d): %d 字",
                        book_title, chunk_idx, len(txt))
                    res2 = await call_llm(
                        messages=[
                            {"role": "system", "content": "你是资深网文主编，只输出高密度结构化拆书干货。"},
                            {"role": "user", "content": prompt + "\n\n注意：上一版提炼过短不合格，本次必须写满 500~700 字，四项逐项展开。"},
                        ],
                        temperature=0.3,
                        max_tokens=1200,
                    )
                    txt2 = str(res2 or "").strip()
                    if len(txt2) > len(txt):
                        txt = txt2
                    if len(txt) < 300:
                        return f"【骨架偏薄：本段提炼仅 {len(txt)} 字，引用时须回原文查证】\n{txt}"
                    return txt
            except Exception as exc:
                logger.warning("[fusion digest] 分批提炼降级 (%s #%d): %s", book_title, chunk_idx, exc)
            # 降级：保留章节标题目录 + 首尾摘录，绝不中断
            headings = re.findall(r"^第\s*\d+\s*章[^\n]{0,40}", chunk_text, flags=re.MULTILINE)
            head_str = " / ".join(headings[:15]) if headings else f"片段 {chunk_idx}"
            return f"【章节目录】{head_str}\n【节选】{chunk_text[:600]}"

    async def _digest_one_asset(asset: dict) -> dict:
        book_title = str(asset.get("source_work_title") or asset.get("title") or "未命名作品").strip()
        content = str(asset.get("content") or "").strip()
        chunks = _split_chapters_for_digest(content, max_chunk_chars=max_chunk)
        chunk_digests = await asyncio.gather(
            *[_digest_chunk(book_title, i + 1, len(chunks), c) for i, c in enumerate(chunks)]
        )
        headings = re.findall(r"^第\s*\d+\s*章[^\n]{0,40}", content, flags=re.MULTILINE)
        # 保留开篇前 ~3500 字原文样本，让主控 AI 直接感受文风与黄金开篇
        opening_sample = content[:3500].strip()
        return {
            "asset_id": asset.get("id", ""),
            "book_title": book_title,
            "source_ref": str(asset.get("source_ref") or ""),
            "total_chars": len(content),
            "chapter_count": len(headings),
            "chapters_toc": headings[:80],
            "digest": "\n\n".join(
                f"--- 第 {i + 1}/{len(chunk_digests)} 段提炼 ---\n{d}"
                for i, d in enumerate(chunk_digests)
            ),
            "opening_sample": opening_sample,
        }

    # 骨架缓存：已提炼且原文未变的资产直接复用，不再每轮重跑模型提炼
    digests = []
    pending = []
    for a in book_assets:
        cached = str(a.get("modified_content") or "").strip()
        hit = None
        if cached.startswith("{"):
            try:
                import json as _json
                d = _json.loads(cached)
                if d.get("digest") and d.get("content_len") == len(str(a.get("content") or "").strip()):
                    hit = d
            except Exception:
                hit = None
        if hit:
            digests.append(hit)
        else:
            pending.append(a)
    if pending:
        fresh = await asyncio.gather(*[_digest_one_asset(a) for a in pending])
        # 落库缓存（modified_content 存 JSON：digest+content_len 校验原文未变）
        # 同步 sqlite 写走 to_thread：此前在 async 里直写，库锁时 timeout=5
        # 能把事件循环堵满 5s（全站请求一起卡）。
        def _write_digest_cache() -> None:
            import json as _json
            import sqlite3 as _sq
            from app.core.paths import DATABASE_PATH as _DB
            _conn = _sq.connect(str(_DB), timeout=5)
            try:
                for d in fresh:
                    d["content_len"] = d["total_chars"]
                    _conn.execute(
                        "UPDATE fusion_assets SET modified_content=? WHERE id=?",
                        (_json.dumps(d, ensure_ascii=False), d.get("asset_id", "")),
                    )
                _conn.commit()
            finally:
                _conn.close()
        try:
            await asyncio.to_thread(_write_digest_cache)
        except Exception:
            pass
        digests.extend(fresh)
    total_chars = sum(d["total_chars"] for d in digests)
    return {
        "code": 0,
        "data": {
            "session_id": session_id,
            "digests": digests,
            "total_source_chars": total_chars,
        },
    }


# ================= 工具 =================

async def _find_blueprint(blueprint_id: str) -> dict | None:
    """按 blueprint_id 在所有会话中定位（用于 blueprints/{id} 级路由）"""
    sessions = await svc.list_sessions(limit=200)
    for s in sessions:
        bp = await svc.get_blueprint(s["id"], blueprint_id)
        if bp:
            return bp
    return None
