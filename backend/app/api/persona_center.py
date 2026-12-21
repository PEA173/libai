# -*- coding: utf-8 -*-
"""Aris P1 · 人设中心 API（六边形/作者档案/待确认学习/编译预览）。

照 memory_center.py 风格：router 前缀 /ai/persona-center（main.py 以
prefix=/api 挂载后为 /api/ai/persona-center/*）。本文件不自行注册，
由协调者集成到 main.py。写操作均为作者控制权或强信号入口；
自动学习信号只接受显式/纠正/重复选择等强信号，敏感类别后端拒绝。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/persona-center", tags=["人设与记忆"])


# ---- 六边形 ---------------------------------------------------------------

@router.get("/hexagon")
async def persona_hexagon_get(scene: str = "global"):
    from app.core import persona_hexagon as hx

    return {"hexagon": await asyncio.to_thread(hx.get_hexagon, scene)}


@router.post("/hexagon/signal")
async def persona_hexagon_signal(body: Optional[dict] = Body(None)):
    """强信号入口：deltas 或 targets，实际移动受无跳帧上限约束。"""
    from app.core import persona_hexagon as hx

    b = body or {}
    result = await asyncio.to_thread(
        hx.apply_signal,
        str(b.get("scene") or "global"),
        b.get("deltas") or None,
        targets=b.get("targets") or None,
        evidence=str(b.get("evidence") or ""),
        source=str(b.get("source") or "correction"),
        source_model=str(b.get("source_model") or ""),
    )
    return result


@router.post("/hexagon/manual")
async def persona_hexagon_manual(body: Optional[dict] = Body(None)):
    from app.core import persona_hexagon as hx

    b = body or {}
    return await asyncio.to_thread(
        hx.set_manual, str(b.get("scene") or "global"), b.get("values") or {},
    )


@router.post("/hexagon/lock")
async def persona_hexagon_lock(body: Optional[dict] = Body(None)):
    from app.core import persona_hexagon as hx

    b = body or {}
    return await asyncio.to_thread(
        hx.set_locked, str(b.get("scene") or "global"),
        str(b.get("dimension") or ""), bool(b.get("locked")),
    )


@router.post("/hexagon/pause")
async def persona_hexagon_pause(body: Optional[dict] = Body(None)):
    from app.core import persona_hexagon as hx

    b = body or {}
    return await asyncio.to_thread(
        hx.set_paused, str(b.get("scene") or "global"), bool(b.get("paused")),
    )


@router.get("/hexagon/versions")
async def persona_hexagon_versions(scene: str = "global", limit: int = 50):
    from app.core import persona_hexagon as hx

    versions = await asyncio.to_thread(hx.list_versions, scene, limit=limit)
    return {"versions": versions}


@router.get("/hexagon/changes")
async def persona_hexagon_changes(scene: str = "global", dimension: str = "",
                                  limit: int = 50):
    from app.core import persona_hexagon as hx

    changes = await asyncio.to_thread(
        hx.list_changes, scene, dimension=dimension, limit=limit)
    return {"changes": changes}


@router.post("/hexagon/rollback")
async def persona_hexagon_rollback(body: Optional[dict] = Body(None)):
    from app.core import persona_hexagon as hx

    b = body or {}
    return await asyncio.to_thread(
        hx.rollback, str(b.get("scene") or "global"), int(b.get("version") or 0),
    )


# ---- 作者档案 -------------------------------------------------------------

@router.get("/author-profile")
async def author_profile_get():
    from app.core import author_profile as ap

    profile = await asyncio.to_thread(ap.get_profile)
    markdown = await asyncio.to_thread(ap.export_markdown, profile)
    return {"profile": profile, "markdown": markdown}


@router.put("/author-profile")
async def author_profile_put(body: Optional[dict] = Body(None)):
    from app.core import author_profile as ap

    b = body or {}
    profile = await asyncio.to_thread(
        ap.update_profile, b.get("fields") or b, source="manual")
    markdown = await asyncio.to_thread(ap.export_markdown, profile)
    return {"profile": profile, "markdown": markdown}


@router.post("/author-profile/guide")
async def author_profile_guide(body: Optional[dict] = Body(None)):
    """首次引导卡：action=complete 保存三项（可部分空）/ skip 别再问。"""
    from app.core import author_profile as ap

    b = body or {}
    if str(b.get("action") or "") == "skip":
        profile = await asyncio.to_thread(ap.skip_guide)
    else:
        profile = await asyncio.to_thread(
            ap.complete_guide, b.get("fields") or {})
    return {"profile": profile}


@router.get("/author-profile/versions")
async def author_profile_versions(limit: int = 30):
    from app.core import author_profile as ap

    return {"versions": await asyncio.to_thread(ap.list_versions, limit=limit)}


@router.post("/author-profile/rollback")
async def author_profile_rollback(body: Optional[dict] = Body(None)):
    from app.core import author_profile as ap

    b = body or {}
    return await asyncio.to_thread(ap.rollback_profile, int(b.get("version") or 0))


# ---- 待确认学习 -----------------------------------------------------------

@router.get("/candidates")
async def candidates_list(status: str = "", scope_key: str = "", limit: int = 100):
    from app.core import learning_candidates as lc

    # 列表前顺手过期清理（一次推断不长期化）
    await asyncio.to_thread(lc.expire_candidates)
    candidates = await asyncio.to_thread(
        lc.list_candidates, status=status, scope_key=scope_key, limit=limit)
    return {"candidates": candidates}


@router.post("/candidates/observe")
async def candidates_observe(body: Optional[dict] = Body(None)):
    from app.core import learning_candidates as lc

    b = body or {}
    return await asyncio.to_thread(
        lc.observe_signal,
        topic_key=str(b.get("topic_key") or ""),
        statement=str(b.get("statement") or ""),
        signal_type=str(b.get("signal_type") or "inference"),
        scope_key=str(b.get("scope_key") or "global"),
        category=str(b.get("category") or "preference"),
        session_id=str(b.get("session_id") or ""),
        project_key=str(b.get("project_key") or ""),
        evidence=str(b.get("evidence") or ""),
        source=str(b.get("source") or ""),
    )


@router.post("/candidates/{candidate_id}/accept")
async def candidates_accept(candidate_id: str):
    from app.core import learning_candidates as lc

    return await asyncio.to_thread(lc.accept_candidate, candidate_id)


@router.post("/candidates/{candidate_id}/reject")
async def candidates_reject(candidate_id: str):
    from app.core import learning_candidates as lc

    return await asyncio.to_thread(lc.reject_candidate, candidate_id)


@router.post("/candidates/{candidate_id}/promote")
async def candidates_promote(candidate_id: str, body: Optional[dict] = Body(None)):
    from app.core import learning_candidates as lc

    b = body or {}
    return await asyncio.to_thread(
        lc.request_promotion, candidate_id,
        author_confirmed=bool(b.get("author_confirmed")),
    )


# ---- Persona Compiler -----------------------------------------------------

@router.post("/compile-preview")
async def compile_preview(body: Optional[dict] = Body(None)):
    """编译预览：按场景六维 + provider/model 适配档案生成约束文本。"""
    from app.core import persona_compiler as pc

    b = body or {}
    values = b.get("values")
    if isinstance(values, dict) and values:
        result = await asyncio.to_thread(
            pc.compile_persona, values,
            scene=str(b.get("scene") or "global"),
            provider=str(b.get("provider") or ""),
            model=str(b.get("model") or ""),
        )
    else:
        result = await asyncio.to_thread(
            pc.compile_for_scene, str(b.get("scene") or "global"),
            provider=str(b.get("provider") or ""),
            model=str(b.get("model") or ""),
        )
    return {"compiled": result}


@router.post("/check-output")
async def check_output(body: Optional[dict] = Body(None)):
    from app.core import persona_compiler as pc

    b = body or {}
    issues = pc.check_output(
        str(b.get("text") or ""),
        values=b.get("values") or None,
        expect_report=bool(b.get("expect_report")),
        foreign_markers=b.get("foreign_markers") or None,
    )
    return {"issues": issues}


@router.get("/model-profile")
async def model_profile_get(provider: str = "", model: str = ""):
    from app.core import persona_compiler as pc

    return {"profile": await asyncio.to_thread(pc.get_model_profile, provider, model)}


@router.put("/model-profile")
async def model_profile_put(body: Optional[dict] = Body(None)):
    from app.core import persona_compiler as pc

    b = body or {}
    profile = await asyncio.to_thread(
        pc.upsert_model_profile, str(b.get("provider") or ""),
        str(b.get("model") or ""), b.get("patch") or {},
    )
    return {"profile": profile}
