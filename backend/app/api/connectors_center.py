# -*- coding: utf-8 -*-
"""Aris P3/P4 · 连接器中心 API（照 memory_center 风格）。

连接器列表 / 绑定 / 扫描 / 只读检索 / 受管投影导出 / 双向导入 /
冲突列表与裁决 / 墓碑确认。**不注册 main.py**，由协调者集成；
本文件可独立 import。外部笔记默认资料非指令，导入只生成候选，
人设/作者档案外部修改只生成待确认草稿。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/connectors-center", tags=["连接器"])


def _store():
    from app.core.connectors.base import ConnectorStore

    return ConnectorStore()


def _connector(binding_id: str):
    from app.core.connectors import make_connector

    binding = _store().get_binding(binding_id)
    if not binding:
        return None
    return make_connector(binding)


@router.get("")
@router.get("/")
async def connectors_overview():
    """连接器列表：类型、绑定、方向、信任等级、健康、冲突数。"""
    from app.core.connectors import CONNECTOR_TYPES

    def _load():
        store = _store()
        bindings = store.list_bindings()
        out_bindings = []
        for b in bindings:
            conn = _connector(b["id"])
            conflicts = store.list_conflicts(connector_id=b["connector_id"])
            out_bindings.append({
                **b,
                "health": conn.health() if conn else {"ok": False},
                "permissions": conn.permissions().to_dict() if conn else {},
                "open_conflicts": len([
                    c for c in conflicts
                    if c.get("binding_id") in ("", b["id"])]),
                "tombstones_pending": len(store.list_mappings(
                    connector_id=b["connector_id"], status="tombstone_pending")),
            })
        return {
            "connectors": [
                {"connector_id": cid, "display_name": cls.display_name}
                for cid, cls in CONNECTOR_TYPES.items()
            ],
            "bindings": out_bindings,
        }

    return await asyncio.to_thread(_load)


@router.post("/bindings")
async def connectors_bind(body: Optional[dict] = Body(None)):
    """绑定 Vault/文件夹到归属 scope（多 Vault 各绑各的 scope）。"""
    body = body or {}

    def _bind():
        binding = _store().upsert_binding(
            connector_id=str(body.get("connector_id") or "obsidian"),
            root_path=str(body.get("root_path") or ""),
            scope_key=str(body.get("scope_key") or "global"),
            direction=str(body.get("direction") or "read_only"),
            trust_level=str(body.get("trust_level") or "external_data"),
            label=str(body.get("label") or ""),
        )
        conn = _connector(binding["id"])
        # 绑定即扫描：不扫就没有索引，检索永远空——绑定成功必须带真实扫描结果
        scan = None
        scan_error = ""
        if conn is not None:
            try:
                scan = conn.scan()
            except Exception as exc:  # 扫描失败如实回传，不报假成功
                scan_error = str(exc)
                logger.warning("[Connectors] 绑定后扫描失败: %s", exc)
        return {"ok": scan is not None, "binding": binding,
                "health": conn.health() if conn else {"ok": False},
                "scan": ({"changed": len(scan.get("changed") or []),
                          "unchanged": scan.get("unchanged", 0),
                          "deleted": len(scan.get("deleted") or []),
                          "rejected": len(scan.get("rejected") or [])}
                         if scan else None),
                "scan_error": scan_error}

    return await asyncio.to_thread(_bind)


@router.post("/bindings/{binding_id}/unbind")
async def connectors_unbind(binding_id: str):
    """解绑只停用绑定，梨白记忆与映射保留。"""
    ok = await asyncio.to_thread(_store().disable_binding, binding_id)
    return {"ok": ok}


@router.post("/bindings/{binding_id}/scan")
async def connectors_scan(binding_id: str):
    """增量扫描索引（哈希比对只处理变化）。"""
    conn = _connector(binding_id)
    if conn is None:
        return {"ok": False, "reason": "no_binding"}
    return {"ok": True, **await asyncio.to_thread(conn.scan)}


@router.get("/search")
async def connectors_search(q: str = "", scope_key: str = "global",
                            limit: int = 50):
    """只读检索：按 scope 返回来源引用，未绑定笔记只在此出现。"""
    results = await asyncio.to_thread(
        _store().search_index, query=q, scope_key=scope_key, limit=limit)
    return {"results": results}


@router.post("/bindings/{binding_id}/export")
async def connectors_export(binding_id: str, body: Optional[dict] = Body(None)):
    """受管投影导出：kind=capsule/curated/profile/documents/entities/
    foreshadows。只更新受管区，不覆盖手写区；情节不逐条同步。"""
    body = body or {}
    conn = _connector(binding_id)
    if conn is None:
        return {"ok": False, "reason": "no_binding"}

    def _export():
        from app.core.connectors.base import MemoryDocument

        kind = str(body.get("kind") or "capsule")
        scope = str(body.get("scope_key") or conn.scope_key)
        label = str(body.get("label") or "")
        try:
            if kind == "capsule":
                return {"ok": True, "results": [conn.export_capsule(scope, label)]}
            if kind == "curated":
                return {"ok": True, "results": conn.export_curated(scope, label)}
            if kind == "profile":
                return {"ok": True, "results": [conn.export_author_profile(
                    str(body.get("body") or ""),
                    title=str(body.get("title") or "作者档案"),
                    doc_type=str(body.get("doc_type") or "profile"))]}
            if kind in ("entities", "foreshadows"):
                return {"ok": True, "results": conn.export_entities(
                    body.get("items") or [], scope, label,
                    doc_type="entity" if kind == "entities" else "foreshadow")}
            if kind == "documents":
                docs = [MemoryDocument(
                    title=str(d.get("title") or "未命名"),
                    body=str(d.get("body") or ""),
                    scope_key=str(d.get("scope_key") or scope),
                    doc_type=str(d.get("doc_type") or "curated"),
                    memory_id=str(d.get("memory_id") or ""),
                    entity_id=str(d.get("entity_id") or ""),
                ) for d in (body.get("documents") or [])]
                return {"ok": True, "results": conn.project_documents(docs, label)}
            return {"ok": False, "reason": f"unknown_kind:{kind}"}
        except (PermissionError, ValueError) as exc:
            return {"ok": False, "reason": str(exc)}

    return await asyncio.to_thread(_export)


@router.post("/bindings/{binding_id}/import")
async def connectors_import(binding_id: str, body: Optional[dict] = Body(None)):
    """双向导入：受管/marked 笔记生成候选，人设档案生成草稿差异，
    两边同时改生成冲突，外部删除打墓碑。"""
    body = body or {}
    conn = _connector(binding_id)
    if conn is None:
        return {"ok": False, "reason": "no_binding"}

    def _import():
        try:
            return {"ok": True, **conn.import_changes(body.get("local_bodies"))}
        except PermissionError as exc:
            return {"ok": False, "reason": str(exc)}

    return await asyncio.to_thread(_import)


@router.post("/bindings/{binding_id}/reassign-scope")
async def connectors_reassign(binding_id: str, body: Optional[dict] = Body(None)):
    """转化继承改挂：目录/frontmatter 迁移，libai_id 不变。"""
    body = body or {}
    conn = _connector(binding_id)
    if conn is None:
        return {"ok": False, "reason": "no_binding"}
    return await asyncio.to_thread(
        conn.reassign_scope,
        str(body.get("from_scope") or ""), str(body.get("to_scope") or ""),
        str(body.get("label") or ""))


@router.get("/conflicts")
async def connectors_conflicts(connector_id: str = "", status: str = "open"):
    conflicts = await asyncio.to_thread(
        _store().list_conflicts, connector_id=connector_id, status=status)
    return {"conflicts": conflicts}


@router.post("/conflicts/{conflict_id}/resolve")
async def connectors_resolve_conflict(conflict_id: str,
                                     body: Optional[dict] = Body(None)):
    """冲突裁决：keep_external / keep_local，不静默丢弃另一边。"""
    body = body or {}
    conflict = _store().get_conflict(conflict_id)
    if not conflict:
        return {"ok": False, "reason": "no_conflict"}
    conn = _connector(str(conflict.get("binding_id") or ""))
    if conn is None:
        return {"ok": False, "reason": "no_binding"}
    return await asyncio.to_thread(
        conn.resolve_conflict, conflict_id,
        str(body.get("choice") or "keep_external"))


@router.get("/tombstones")
async def connectors_tombstones(connector_id: str = ""):
    mappings = await asyncio.to_thread(
        _store().list_mappings, connector_id=connector_id,
        status="tombstone_pending")
    return {"tombstones": mappings}


@router.post("/tombstones/{mapping_id}/confirm")
async def connectors_confirm_tombstone(mapping_id: str,
                                       body: Optional[dict] = Body(None)):
    """墓碑确认：默认保留梨白记忆，delete_memory=true 才禁用条目。"""
    body = body or {}
    return await asyncio.to_thread(
        _store().confirm_tombstone, mapping_id,
        delete_memory=bool(body.get("delete_memory")))
