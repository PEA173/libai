# -*- coding: utf-8 -*-
"""Aris P0 · 记忆中心只读版 API。

设置「模型与 Agent › 人设与记忆」的数据面：胶囊、注册表条目、来源、
状态只读查看。overview 打开时先幂等同步注册表（只登记引用，不搬旧库）。
写操作只保留两条作者控制权：胶囊整份编辑保存（人工锁定）与注册表
条目禁用/恢复；自动学习、六边形编辑、连接器是 P1+，本文件不做。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/memory-center", tags=["人设与记忆"])


@router.get("/overview")
async def memory_center_overview(scope_key: str = ""):
    """总览：先同步注册表，再回计数 + 胶囊清单 + 开关状态。"""
    from app.core import memory_capsule as cap
    from app.core import memory_registry as reg

    sync = await asyncio.to_thread(reg.sync_from_sources)
    await asyncio.to_thread(cap.derive_capsule, "global")
    if scope_key and scope_key != "global":
        await asyncio.to_thread(cap.derive_capsule, scope_key)
    capsules = await asyncio.to_thread(cap.list_capsules)
    return {
        "enabled": reg.registry_enabled(),
        "sync": {k: v for k, v in sync.items() if k != "overview"},
        "registry": sync.get("overview") or {},
        "capsules": capsules,
    }


@router.get("/registry")
async def memory_center_registry(
    q: str = "", kind: str = "", status: str = "", scope_key: str = "",
    limit: int = 200,
):
    """注册表条目：搜索/按 kind/status/归属筛选。scope_key 空=管理面全量。"""
    from app.core import memory_registry as reg

    entries = await asyncio.to_thread(
        reg.list_records,
        scope_key=scope_key or None, kind=kind, status=status,
        query=q, limit=limit,
    )
    return {"entries": entries}


@router.post("/registry/{entry_id}/status")
async def memory_center_set_status(entry_id: str, body: Optional[dict] = Body(None)):
    """禁用/恢复一条注册表记录（只改注册表，不动源表）。"""
    from app.core import memory_registry as reg

    status = str((body or {}).get("status") or "")
    ok = await asyncio.to_thread(reg.set_status, entry_id, status)
    return {"ok": ok, "status": status}


@router.get("/capsules")
async def memory_center_capsules():
    from app.core import memory_capsule as cap

    return {"capsules": await asyncio.to_thread(cap.list_capsules)}


@router.get("/capsules/{scope_key:path}")
async def memory_center_capsule(scope_key: str):
    """取一份胶囊（不存在则现派生）。scope_key 形如 global/project:1/novel:2。"""
    from app.core import memory_capsule as cap

    capsule = await asyncio.to_thread(cap.derive_capsule, scope_key)
    return {"capsule": capsule}


@router.put("/capsules/{scope_key:path}")
async def memory_center_save_capsule(scope_key: str, body: Optional[dict] = Body(None)):
    """作者整份编辑保存胶囊（人工锁定，派生不再覆盖）。"""
    from app.core import memory_capsule as cap

    content = str((body or {}).get("content") or "")
    capsule = await asyncio.to_thread(cap.save_manual_capsule, scope_key, content)
    return {"capsule": capsule}


@router.post("/capsules/{scope_key:path}/rederive")
async def memory_center_rederive_capsule(scope_key: str):
    """主动重新派生（解锁人工版，按当前注册表重算）。"""
    from app.core import memory_capsule as cap
    from app.core import memory_registry as reg

    await asyncio.to_thread(reg.sync_from_sources)
    capsule = await asyncio.to_thread(cap.derive_capsule, scope_key, force=True)
    return {"capsule": capsule}
