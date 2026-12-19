# -*- coding: utf-8 -*-
"""Aris P2 · 长篇故事状态账 API（照 memory_center.py 风格）。

实体 CRUD/别名/时点状态、事件录入/查询、时间/知情/伏笔/资源四账、
写前检查、写后变更提交/待确认确认拒绝。归属 scope_key 恒 novel:<id>。
本 router 由协调者注册进 main.py（prefix=/api）；账本只存结构化事实
与来源引用，不存正文。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body, HTTPException

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/story-ledger", tags=["故事状态账"])


def _scope(scope_key: str) -> str:
    text = str(scope_key or "").strip()
    if not (text.startswith("novel:") and len(text) > 6):
        raise HTTPException(status_code=400,
                            detail="scope_key 必须为 novel:<id>")
    return text


@router.get("/overview")
async def story_overview(scope_key: str):
    from app.core import story_ledger as led

    return await asyncio.to_thread(led.overview, _scope(scope_key))


@router.get("/entities")
async def story_entities(scope_key: str, type: str = "", q: str = ""):
    from app.core import story_ledger as led

    entities = await asyncio.to_thread(
        led.list_entities, _scope(scope_key), type=type, query=q)
    return {"entities": entities}


@router.post("/entities")
async def story_create_entity(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    entity = await asyncio.to_thread(
        led.create_entity, _scope(b.get("scope_key")),
        type=str(b.get("type") or "character"), name=str(b.get("name") or ""),
        stable_attrs=b.get("stable_attrs") or {}, aliases=b.get("aliases") or [],
        created_chapter=b.get("created_chapter"))
    return {"entity": entity}


@router.put("/entities/{entity_id}")
async def story_update_entity(entity_id: str, body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    entity = await asyncio.to_thread(
        led.update_entity, entity_id, name=b.get("name"), type=b.get("type"),
        stable_attrs=b.get("stable_attrs"),
        retired_chapter=b.get("retired_chapter"))
    if entity is None:
        raise HTTPException(status_code=404, detail="entity not found")
    return {"entity": entity}


@router.post("/entities/{entity_id}/aliases")
async def story_add_alias(entity_id: str, body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    alias_id = await asyncio.to_thread(
        led.add_alias, _scope(b.get("scope_key")), entity_id,
        str(b.get("alias") or ""), kind=str(b.get("kind") or "alias"),
        valid_from=b.get("valid_from"), valid_to=b.get("valid_to"))
    return {"ok": True, "alias_id": alias_id}


@router.get("/resolve")
async def story_resolve(scope_key: str, name: str, chapter: Optional[int] = None):
    from app.core import story_ledger as led

    candidates = await asyncio.to_thread(
        led.resolve_alias_candidates, _scope(scope_key), name, chapter=chapter)
    return {"candidates": candidates,
            "entity": candidates[0] if len(candidates) == 1 else None}


@router.get("/entities/{entity_id}/state")
async def story_state_at(entity_id: str, scope_key: str, chapter: int,
                         include_planned: bool = False):
    from app.core import story_ledger as led

    return await asyncio.to_thread(
        led.state_at, _scope(scope_key), entity_id, chapter,
        include_planned=include_planned)


@router.post("/facts")
async def story_add_fact(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    fact_id = await asyncio.to_thread(
        led.add_fact, _scope(b.get("scope_key")), str(b.get("entity_id") or ""),
        str(b.get("attribute") or ""), b.get("value"),
        valid_from=int(b.get("valid_from") or 1), valid_to=b.get("valid_to"),
        status=str(b.get("status") or "confirmed"),
        source_kind=str(b.get("source_kind") or "confirmed_event"),
        source_ref=str(b.get("source_ref") or ""),
        scene_ref=str(b.get("scene_ref") or ""), knowers=b.get("knowers"),
        depends_on=b.get("depends_on"),
        author_locked=bool(b.get("author_locked")))
    return {"ok": True, "fact_id": fact_id}


@router.post("/facts/{fact_id}/retcon")
async def story_retcon(fact_id: str, body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    return await asyncio.to_thread(
        led.retcon_fact, _scope(b.get("scope_key")), fact_id, b.get("value"),
        chapter=int(b.get("chapter") or 1), reason=str(b.get("reason") or ""))


@router.post("/relations")
async def story_add_relation(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    rel_id = await asyncio.to_thread(
        led.add_relation, _scope(b.get("scope_key")),
        str(b.get("from_entity") or ""), str(b.get("to_entity") or ""),
        str(b.get("relation") or ""), valid_from=b.get("valid_from"),
        valid_to=b.get("valid_to"), source_ref=str(b.get("source_ref") or ""))
    return {"ok": True, "relation_id": rel_id}


@router.get("/events")
async def story_events(scope_key: str, chapter_from: Optional[int] = None,
                       chapter_to: Optional[int] = None):
    from app.core import story_ledger as led

    events = await asyncio.to_thread(
        led.list_events, _scope(scope_key),
        chapter_from=chapter_from, chapter_to=chapter_to)
    return {"events": events}


@router.post("/events")
async def story_record_event(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = dict(body or {})
    scope = _scope(b.pop("scope_key", ""))
    chapter = int(b.pop("chapter", 1))
    allowed = {"scene", "story_time", "story_time_seq", "location_entity_id",
               "pov_entity_id", "participants", "cause", "outcome",
               "state_changes", "knowledge_changes", "foreshadow_ops",
               "open_promises", "summary", "source_ref", "apply_state_changes"}
    kwargs = {k: v for k, v in b.items() if k in allowed}
    return await asyncio.to_thread(led.record_event, scope, chapter=chapter, **kwargs)


@router.get("/ledgers/timeline")
async def story_timeline(scope_key: str, order: str = "chapter"):
    """时间账：order=chapter|story_time|write 三序分开。"""
    from app.core import story_ledger as led

    return {"order": order,
            "events": await asyncio.to_thread(led.timeline, _scope(scope_key),
                                              order=order)}


@router.get("/ledgers/knowledge")
async def story_knowledge(scope_key: str, chapter: int, protagonist_id: str = ""):
    from app.core import story_ledger as led

    return await asyncio.to_thread(
        led.knowledge_ledger, _scope(scope_key), chapter,
        protagonist_id=protagonist_id)


@router.post("/knowledge")
async def story_add_knowledge(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    kid = await asyncio.to_thread(
        led.add_knowledge, _scope(b.get("scope_key")),
        topic=str(b.get("topic") or ""), truth=str(b.get("truth") or ""),
        knower=str(b.get("knower") or ""),
        learned_chapter=int(b.get("learned_chapter") or 1),
        secrecy=str(b.get("secrecy") or "secret"),
        source_ref=str(b.get("source_ref") or ""))
    return {"ok": True, "knowledge_id": kid}


@router.get("/ledgers/foreshadows")
async def story_foreshadows(scope_key: str, chapter: int):
    from app.core import story_ledger as led

    items = await asyncio.to_thread(
        led.foreshadow_ledger, _scope(scope_key), chapter)
    return {"foreshadows": items,
            "overdue": [f for f in items if f["overdue"]]}


@router.post("/foreshadows")
async def story_plant_foreshadow(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    fid = await asyncio.to_thread(
        led.plant_foreshadow, _scope(b.get("scope_key")),
        title=str(b.get("title") or ""),
        planted_chapter=int(b.get("planted_chapter") or 1),
        payoff_from=b.get("payoff_from"), payoff_to=b.get("payoff_to"),
        related_entities=b.get("related_entities"),
        source_ref=str(b.get("source_ref") or ""))
    return {"ok": True, "foreshadow_id": fid}


@router.get("/ledgers/resources")
async def story_resources(scope_key: str, chapter: int, entity_id: str = ""):
    from app.core import story_ledger as led

    items = await asyncio.to_thread(
        led.resource_ledger, _scope(scope_key), chapter, entity_id=entity_id)
    return {"resources": items}


@router.post("/resources")
async def story_add_resource(body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    b = body or {}
    rid = await asyncio.to_thread(
        led.add_resource, _scope(b.get("scope_key")),
        str(b.get("entity_id") or ""), kind=str(b.get("kind") or "other"),
        label=str(b.get("label") or ""), amount=b.get("amount"),
        unit=str(b.get("unit") or ""), valid_from=int(b.get("valid_from") or 1),
        valid_to=b.get("valid_to"), source_ref=str(b.get("source_ref") or ""))
    return {"ok": True, "resource_id": rid}


@router.post("/check-before-write")
async def story_check_before_write(body: Optional[dict] = Body(None)):
    from app.core import story_consistency as cons

    b = body or {}
    return await asyncio.to_thread(
        cons.check_before_write, _scope(b.get("scope_key")),
        chapter=int(b.get("chapter") or 1),
        participants=b.get("participants") or [],
        scene_location=str(b.get("scene_location") or ""))


@router.post("/review-changes")
async def story_review_changes(body: Optional[dict] = Body(None)):
    """写后变更提交：低风险自动入账，高风险进待确认。"""
    from app.core import story_consistency as cons

    b = body or {}
    return await asyncio.to_thread(
        cons.review_changes, _scope(b.get("scope_key")),
        chapter=int(b.get("chapter") or 1), changes=b.get("changes") or [])


@router.get("/pending-changes")
async def story_pending(scope_key: str, status: str = "pending"):
    from app.core import story_ledger as led

    items = await asyncio.to_thread(
        led.list_pending_changes, _scope(scope_key), status=status)
    return {"pending": items}


@router.post("/pending-changes/{pending_id}/decide")
async def story_decide_pending(pending_id: str, body: Optional[dict] = Body(None)):
    from app.core import story_ledger as led

    approve = bool((body or {}).get("approve"))
    result = await asyncio.to_thread(led.decide_pending_change, pending_id,
                                     approve=approve)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return result
