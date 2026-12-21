"""业务域服务面（domain facade）：creative / guards / ai-caps 三个域的服务入口。

T-271：从 core 下那个已删除的旧 facade 模块原样搬出（逐行搬，逻辑零改动；
搬迁对照与验收证据见 docs/T-271-domain-services-move.md）。
搬出来的理由：这三个类承载的是**业务域服务面**，不是内核插件机制；留在 core 里让
core -> services 的依赖方向倒挂。

Step 5（T-290）：本模块只剩三个服务类本身。原先与它们同住的三个 apply_* 注册钩子
与三个「问内核」的过渡 getter 已删除——旧底座（B7）之后它们恒为空/恒不生效，
业务调用点一律直连 creative_local.CREATIVE / guards_local.GUARDS /
ai_caps_local.AI_CAPS。"""
from __future__ import annotations

import json
import logging
import secrets
from typing import Any, Dict, List

from app.services.creative_service import CreativeLongTailService

logger = logging.getLogger(__name__)


class GuardService:
    """guard_registry 的稳定服务面（薄转发，不复制业务规则）。"""

    @staticmethod
    def run_guards(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        from app.services.guards.guard_registry import run_guards

        return run_guards(*args, **kwargs)

    @staticmethod
    def run_guard(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        from app.services.guards.guard_registry import run_guard

        return run_guard(*args, **kwargs)

    @staticmethod
    def list_guards() -> List[Dict[str, Any]]:
        from app.services.guards.guard_registry import list_guards

        return list_guards()

    @staticmethod
    def registry() -> Dict[str, Any]:
        from app.services.guards.guard_registry import GUARD_REGISTRY

        return GUARD_REGISTRY

    @staticmethod
    def modes() -> Dict[str, Any]:
        from app.services.guards.guard_registry import GUARD_MODES

        return GUARD_MODES

    @staticmethod
    def run_meme_overuse(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        from app.services.guards.meme_overuse_guard import run_meme_overuse_check

        return run_meme_overuse_check(*args, **kwargs)


class AICapsService:
    """ai-caps 控制面的稳定服务面（versioning/evaluation 两个域模块）。"""

    def __init__(self) -> None:
        from app.services import prompt_evaluation, prompt_versioning

        self.versioning = prompt_versioning
        self.evaluation = prompt_evaluation


class CreativeService(CreativeLongTailService):
    """creative 领域服务面。

    既有 54 条路由的服务方法仍在本类中（历史位置）；P1-9 的长尾切片
    （实体删除族 + 物品轨迹族，12 条）已下沉到
    ``app.services.creative_service.CreativeLongTailService`` 并由本类继承，
    路由与服务共享同一份实现。
    """

    @staticmethod
    def blocking_loop_class():
        from app.core.creative_agent_loop import CreativeAgentLoop

        return CreativeAgentLoop

    @staticmethod
    async def list_characters(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT id, name, alias, description, personality, background, "
                "cognitive_state, stress_state, avatar, created_at, updated_at "
                "FROM characters WHERE novel_id=? ORDER BY id ASC",
                (str(novel_id),),
            ) as cursor:
                rows = await cursor.fetchall()
            return [
                {
                    "id": r[0], "name": r[1], "alias": r[2] or "", "description": r[3] or "",
                    "personality": r[4] or "", "background": r[5] or "", "cognitive_state": r[6] or "",
                    "stress_state": r[7] or "", "avatar": r[8] or "", "created_at": r[9], "updated_at": r[10],
                }
                for r in rows
            ]
        finally:
            await db.close()

    @staticmethod
    async def create_world_setting(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO world_settings
                   (novel_id, category, name, description, rules, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    data.get("novel_id"), data.get("category"), data.get("name"),
                    data.get("description"), data.get("rules"), now, now,
                ),
            )
            await db.commit()
            # 批1打通：地理类设定（地理空间建/抽取回写）立刻进地图真源
            try:
                from app.services.world_data_unify import sync_geography_to_map

                await sync_geography_to_map(db, str(data.get("novel_id")))
            except Exception as _sync_err:
                logger.warning("地理设定同步进地图失败（打开地图时懒同步兜底）: %s", _sync_err)
            return {
                "id": cursor.lastrowid, "novel_id": data.get("novel_id"),
                "category": data.get("category"), "name": data.get("name"),
                "description": data.get("description"), "rules": data.get("rules"),
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_world_setting(setting_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT id, novel_id FROM world_settings WHERE id=?", (setting_id,)) as cursor:
                _row = await cursor.fetchone()
                if not _row:
                    return None
                _novel_id = str(_row[1])
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            if not updates:
                return {"id": setting_id}
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), setting_id])
            await db.execute(f"UPDATE world_settings SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()
            # 批1打通：改名/改分类/改描述后地图真源跟着走（改出地理类则下图）
            try:
                from app.services.world_data_unify import sync_geography_to_map

                await sync_geography_to_map(db, _novel_id)
            except Exception as _sync_err:
                logger.warning("地理设定同步进地图失败（打开地图时懒同步兜底）: %s", _sync_err)
            return {"id": setting_id, "updated_fields": fields}
        finally:
            await db.close()

    @staticmethod
    async def list_world_settings(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT * FROM world_settings WHERE novel_id=? ORDER BY created_at DESC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def _ensure_memo_chapter_key(db) -> None:
        # 章节备忘录按章归属：旧 memos 表无 chapter_key，幂等补列
        async with db.execute("PRAGMA table_info(memos)") as cursor:
            cols = {r[1] for r in await cursor.fetchall()}
        if "chapter_key" not in cols:
            await db.execute("ALTER TABLE memos ADD COLUMN chapter_key TEXT DEFAULT ''")
            await db.commit()

    @staticmethod
    async def create_memo(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            await CreativeService._ensure_memo_chapter_key(db)
            cursor = await db.execute(
                """INSERT INTO memos (novel_id, title, content, category, is_pinned, chapter_key, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(data.get("novel_id")), data.get("title"), data.get("content"),
                    data.get("category"), data.get("is_pinned"), data.get("chapter_key") or "", now, now,
                ),
            )
            await db.commit()
            return {
                "id": cursor.lastrowid, "novel_id": str(data.get("novel_id")),
                "title": data.get("title"), "content": data.get("content"),
                "category": data.get("category"), "is_pinned": data.get("is_pinned"),
                "chapter_key": data.get("chapter_key") or "",
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_memo(memo_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            await CreativeService._ensure_memo_chapter_key(db)
            async with db.execute("SELECT id FROM memos WHERE id=?", (memo_id,)) as cursor:
                if not await cursor.fetchone():
                    return None
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            if not updates:
                return {"id": memo_id}
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), memo_id])
            await db.execute(f"UPDATE memos SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()
            return {"id": memo_id, "updated_fields": fields}
        finally:
            await db.close()

    @staticmethod
    async def list_memos(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            await CreativeService._ensure_memo_chapter_key(db)
            async with db.execute(
                "SELECT * FROM memos WHERE novel_id=? ORDER BY is_pinned DESC, created_at DESC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def story_health(novel_id):
        from app.core.database import get_standalone_db
        from app.services.proseforge.story import check_story_health

        db = await get_standalone_db("app")
        try:
            return await check_story_health(db, novel_id)
        finally:
            await db.close()

    @staticmethod
    def _arc_checker():
        from app.core.paths import DATABASE_PATH
        from app.services.proseforge.story.arc_checker import ArcChecker

        return ArcChecker(str(DATABASE_PATH))

    @staticmethod
    async def arc_check(novel_id, min_chapter=1, max_chapter=None, check_types=None):
        return await CreativeService._arc_checker().run_full_check(
            novel_id, min_chapter, max_chapter, check_types
        )

    @staticmethod
    async def arc_physical(novel_id, min_chapter=1, max_chapter=None):
        return await CreativeService._arc_checker().check_physical_continuity(
            novel_id, min_chapter, max_chapter
        )

    @staticmethod
    async def arc_emotional(novel_id, min_chapter=1, max_chapter=None):
        return await CreativeService._arc_checker().check_emotional_continuity(
            novel_id, min_chapter, max_chapter
        )

    @staticmethod
    async def arc_items(novel_id, min_chapter=1, max_chapter=None):
        return await CreativeService._arc_checker().check_item_continuity(
            novel_id, min_chapter, max_chapter
        )

    @staticmethod
    async def arc_promises(novel_id, min_chapter=1, max_chapter=None):
        return await CreativeService._arc_checker().check_promise_alignment(
            novel_id, min_chapter, max_chapter
        )

    @staticmethod
    async def arc_threads(novel_id, min_chapter=1, max_chapter=None):
        return await CreativeService._arc_checker().check_thread_dormancy(
            novel_id, min_chapter, max_chapter
        )

    @staticmethod
    async def pipeline_review(content, chapter_no=0, mode="light", context=None):
        from app.services.proseforge.agents import run_agent_review

        return await run_agent_review(
            content=content, chapter_no=chapter_no, mode=mode, context=context
        )

    @staticmethod
    async def pipeline_run_unified(text, chapter_no=1, mode="light", novel_id=""):
        from app.services.proseforge.pipeline_router import run_pipeline

        return await run_pipeline(
            text=text, chapter_no=chapter_no, mode=mode, novel_id=novel_id
        )

    @staticmethod
    def revision_adapt(agent_output, text):
        from app.services.proseforge.revision.adapters.anti_ai import adapt

        findings = adapt(agent_output, text=text)
        return {"findings": [f.to_dict() for f in findings], "count": len(findings)}

    @staticmethod
    def _findings(raw_findings):
        from app.services.proseforge.revision.schema import Finding, Severity, TextSpan

        findings = []
        for f in raw_findings or []:
            loc = None
            if f.get("location"):
                loc = TextSpan(
                    paragraph_idx=f["location"].get("paragraph_idx"),
                    sentence_idx=f["location"].get("sentence_idx"),
                    char_start=f["location"].get("char_start"),
                    char_end=f["location"].get("char_end"),
                )
            findings.append(Finding(
                source=f.get("source", ""), code=f.get("code", ""),
                severity=Severity(f.get("severity", "warning")),
                message=f.get("message", ""), evidence=f.get("evidence", ""),
                location=loc, suggestion=f.get("suggestion", ""),
            ))
        return findings

    @staticmethod
    async def apply_preview_slot(novel_id, chapter_id, slot_id=""):
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            if slot_id:
                async with db.execute(
                    "SELECT slot_id, content FROM pf_workspace_slots "
                    "WHERE novel_id = ? AND slot_id = ? AND status = 'preview'",
                    (novel_id, slot_id),
                ) as cursor:
                    row = await cursor.fetchone()
            else:
                async with db.execute(
                    "SELECT slot_id, content FROM pf_workspace_slots "
                    "WHERE novel_id = ? AND status = 'preview' "
                    "ORDER BY created_at DESC LIMIT 1",
                    (novel_id,),
                ) as cursor:
                    row = await cursor.fetchone()
            if not row:
                return {"success": False, "msg": "预览槽位为空或不存在"}
            resolved_slot_id = row[0]
            slot_content = row[1] if row[1] is not None else ""
            await db.execute(
                "UPDATE chapters SET content = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (slot_content, chapter_id),
            )
            await db.execute(
                "UPDATE pf_workspace_slots SET status = 'applied', content = NULL "
                "WHERE novel_id = ? AND slot_id = ?",
                (novel_id, resolved_slot_id),
            )
            await db.commit()
            return {
                "success": True, "msg": "预览内容已应用到主表",
                "slot_id": resolved_slot_id,
            }
        finally:
            await db.close()

    @staticmethod
    def revision_plan(raw_findings, text):
        from app.services.proseforge.revision.planner import plan

        actions = plan(CreativeService._findings(raw_findings), text)
        return {"actions": [a.to_dict() for a in actions], "count": len(actions)}

    @staticmethod
    def revision_execute(raw_actions, text):
        from app.services.proseforge.revision.action import Action, OP_REPLACE
        from app.services.proseforge.revision.executor import execute
        from app.services.proseforge.revision.schema import TextSpan

        actions = []
        for a in raw_actions or []:
            loc = a.get("location", {})
            actions.append(Action(
                op=a.get("op", OP_REPLACE),
                location=TextSpan(
                    paragraph_idx=loc.get("paragraph_idx"),
                    sentence_idx=loc.get("sentence_idx"),
                    char_start=loc.get("char_start"),
                    char_end=loc.get("char_end"),
                ),
                args=a.get("args", {}),
                source_findings=a.get("source_findings", []),
                reason=a.get("reason", ""),
            ))
        new_text, log = execute(actions, text)
        return {
            "original_length": len(text),
            "revised_length": len(new_text),
            "revised_text": new_text,
            "log": log,
            "changes_count": sum(1 for entry in log if entry.get("status") == "applied"),
        }

    @staticmethod
    def revision_full_run(text, agent_output=None, raw_findings=None):
        from app.services.proseforge.revision.adapters.anti_ai import adapt
        from app.services.proseforge.revision.executor import execute
        from app.services.proseforge.revision.planner import plan

        findings = adapt(agent_output, text=text) if agent_output else CreativeService._findings(raw_findings)
        actions = plan(findings, text)
        new_text, log = execute(actions, text)
        return {
            "findings_count": len(findings),
            "actions_count": len(actions),
            "changes_count": sum(1 for entry in log if entry.get("status") == "applied"),
            "original_length": len(text),
            "revised_length": len(new_text),
            "revised_text": new_text,
            "log": log,
        }

    @staticmethod
    async def story_contract(novel_id, chapter_no, context_pack=None):
        from app.core.database import get_standalone_db
        from app.services.proseforge.story import build_chapter_contract

        db = await get_standalone_db("app")
        try:
            return await build_chapter_contract(db, novel_id, chapter_no, context_pack)
        finally:
            await db.close()

    @staticmethod
    async def story_commit(novel_id, chapter_no, content, title=""):
        from app.core.database import get_standalone_db
        from app.services.proseforge.story import build_chapter_commit

        db = await get_standalone_db("app")
        try:
            return await build_chapter_commit(db, novel_id, chapter_no, content, title)
        finally:
            await db.close()

    @staticmethod
    async def all_anomalies(novel_id):
        from app.services.anomalies_broker import AnomaliesBroker

        return await AnomaliesBroker.collect_all_anomalies(novel_id)

    @staticmethod
    async def list_linkages(novel_id, chapter_id=None, element_type=None) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            query = (
                "SELECT id, novel_id, chapter_id, element_type, element_id, paragraph_num, "
                "snippet, associated_event, created_at FROM creative_linkages WHERE novel_id=?"
            )
            params: List[Any] = [novel_id]
            if chapter_id:
                query += " AND chapter_id=?"
                params.append(chapter_id)
            if element_type:
                query += " AND element_type=?"
                params.append(element_type)
            query += " ORDER BY created_at DESC"
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
            return [
                {
                    "id": r[0], "novel_id": r[1], "chapter_id": r[2], "element_type": r[3],
                    "element_id": r[4], "paragraph_num": r[5], "snippet": r[6] or "",
                    "associated_event": r[7] or "", "created_at": r[8],
                }
                for r in rows
            ]
        finally:
            await db.close()

    @staticmethod
    async def list_outline_versions(novel_id):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).list_outlines()

    @staticmethod
    async def add_outline_version(novel_id, content, title="", genre="", style="", tags=None):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).add_outline(
            content, title=title, genre=genre, style=style, tags=tags
        )

    @staticmethod
    async def switch_outline_version(novel_id, outline_id):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).switch_outline(outline_id)

    @staticmethod
    async def diff_outline_versions(novel_id, outline_id_1, outline_id_2):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).diff_outlines(outline_id_1, outline_id_2)

    @staticmethod
    async def rollback_outline_version(novel_id, outline_id):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).rollback_outline(outline_id)

    @staticmethod
    def outline_similarity(title1, title2, content1, content2, genre1, genre2, style1, style2):
        from app.services.proseforge.outline.similarity import OutlineSimilarity

        return OutlineSimilarity().compare(
            title1, title2, content1, content2, genre1, genre2, style1, style2
        )

    @staticmethod
    async def current_outline_version(novel_id):
        from app.services.proseforge.outline.outline_manager import OutlineManager

        return await OutlineManager(novel_id).current_outline()

    @staticmethod
    def validate_voice_pack(pack: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.proseforge.voice.voice_pack_validator import validate_voice_pack

        result = validate_voice_pack(pack)
        return {
            "pack_id": result.pack_id,
            "is_valid": result.is_valid,
            "errors": [
                {"field": e.field, "message": e.message, "severity": e.severity}
                for e in result.errors
            ],
            "warnings": [
                {"field": w.field, "message": w.message, "severity": w.severity}
                for w in result.warnings
            ],
        }

    @staticmethod
    def validate_all_voice_packs() -> Dict[str, Any]:
        from app.services.proseforge.voice.voice_pack_loader import load_voice_packs
        from app.services.proseforge.voice.voice_pack_validator import validate_all_packs

        results = validate_all_packs(load_voice_packs())
        return {
            "total": len(results),
            "valid": sum(1 for r in results if r.is_valid),
            "invalid": sum(1 for r in results if not r.is_valid),
            "results": [
                {
                    "pack_id": r.pack_id, "is_valid": r.is_valid,
                    "error_count": len(r.errors), "warning_count": len(r.warnings),
                }
                for r in results
            ],
        }

    @staticmethod
    def get_voice_pack(pack_id):
        from app.services.proseforge.voice.voice_pack_loader import load_voice_pack_by_id

        return load_voice_pack_by_id(pack_id)

    @staticmethod
    async def chapter_review(chapter_id):
        import json

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                """SELECT id, novel_id, chapter_id, review_type, summary,
                          poisons, logic_holes, style_review, created_at
                   FROM review_reports WHERE chapter_id=? ORDER BY id DESC LIMIT 1""",
                (chapter_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None
            return {
                "id": row[0], "novel_id": row[1], "chapter_id": row[2],
                "review_type": row[3], "summary": row[4] or "",
                "poisons": json.loads(row[5] or "[]"),
                "logic_holes": json.loads(row[6] or "[]"),
                "style_review": json.loads(row[7] or "{}"),
                "created_at": row[8],
            }
        finally:
            await db.close()

    @staticmethod
    def list_voice_packs():
        from app.services.proseforge.voice.voice_pack_loader import (
            list_voice_pack_ids,
            load_voice_packs,
        )

        return {"pack_ids": list_voice_pack_ids(), "packs": load_voice_packs()}

    @staticmethod
    async def list_emotions(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT * FROM timeline_events WHERE novel_id=? AND emotion_type IS NOT NULL "
                "ORDER BY sort_order ASC, created_at DESC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def create_outline(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 0, ?, ?)""",
                (
                    data.get("novel_id"), data.get("title"), data.get("content"),
                    data.get("chapter_range"), now, now,
                ),
            )
            await db.commit()
            return {
                "id": cursor.lastrowid, "novel_id": data.get("novel_id"),
                "title": data.get("title"), "content": data.get("content"),
                "chapter_range": data.get("chapter_range"), "sort_order": 0,
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_outline(outline_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT id FROM outlines WHERE id=?", (outline_id,)) as cursor:
                if not await cursor.fetchone():
                    return None
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            if not updates:
                return {"id": outline_id}
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), outline_id])
            await db.execute(f"UPDATE outlines SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()
            return {"id": outline_id, "updated_fields": fields}
        finally:
            await db.close()

    @staticmethod
    async def list_outlines(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT * FROM outlines WHERE novel_id=? ORDER BY sort_order ASC, created_at DESC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def create_timeline(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO timeline_events
                   (novel_id, title, description, time_label, chapter, event_type,
                    caused_by, emotion_intensity, emotion_type, importance, sort_order,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    data.get("novel_id"), data.get("title"), data.get("description"),
                    data.get("time_label"), data.get("chapter"), data.get("event_type"),
                    data.get("caused_by"), data.get("emotion_intensity"), data.get("emotion_type"),
                    data.get("importance"), now, now,
                ),
            )
            await db.commit()
            return {
                "id": cursor.lastrowid, "novel_id": data.get("novel_id"),
                "title": data.get("title"), "description": data.get("description"),
                "time_label": data.get("time_label"), "chapter": data.get("chapter"),
                "event_type": data.get("event_type"), "caused_by": data.get("caused_by"),
                "emotion_intensity": data.get("emotion_intensity"),
                "emotion_type": data.get("emotion_type"),
                "importance": data.get("importance"), "sort_order": 0,
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_timeline(event_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT id FROM timeline_events WHERE id=?", (event_id,)) as cursor:
                if not await cursor.fetchone():
                    return None
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            if not updates:
                return {"id": event_id}
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), event_id])
            await db.execute(f"UPDATE timeline_events SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()
            return {"id": event_id, "updated_fields": fields}
        finally:
            await db.close()

    @staticmethod
    async def list_timeline(novel_id, importance=None) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            allowed = {"high", "medium", "low", "normal"}
            imps = [v.strip() for v in (importance or "").split(",") if v.strip() in allowed]
            if imps:
                placeholders = ",".join(["?"] * len(imps))
                sql = (
                    f"SELECT * FROM timeline_events WHERE novel_id=? "
                    f"AND COALESCE(importance, 'normal') IN ({placeholders}) "
                    "ORDER BY sort_order ASC, created_at DESC"
                )
                params = (novel_id, *imps)
            else:
                sql = "SELECT * FROM timeline_events WHERE novel_id=? ORDER BY sort_order ASC, created_at DESC"
                params = (novel_id,)
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def create_foreshadowing(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO foreshadowings
                   (novel_id, title, description, category, recovery_level,
                    plant_chapter, resolve_chapter, status, priority, is_truth_file,
                    importance, is_revealed, reveal_chapter, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data.get("novel_id"), data.get("title"), data.get("description"),
                    data.get("category"), data.get("recovery_level"),
                    data.get("plant_chapter"), data.get("resolve_chapter"),
                    data.get("status"), data.get("priority"),
                    data.get("is_truth_file"), data.get("importance"),
                    data.get("is_revealed"), data.get("reveal_chapter"), now, now,
                ),
            )
            await db.commit()
            return {
                "id": cursor.lastrowid, "novel_id": data.get("novel_id"),
                "title": data.get("title"), "description": data.get("description"),
                "category": data.get("category"), "recovery_level": data.get("recovery_level"),
                "plant_chapter": data.get("plant_chapter"), "resolve_chapter": data.get("resolve_chapter"),
                "status": data.get("status"), "priority": data.get("priority"),
                "is_truth_file": data.get("is_truth_file"), "importance": data.get("importance"),
                "is_revealed": data.get("is_revealed"), "reveal_chapter": data.get("reveal_chapter"),
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_foreshadowing(foreshadowing_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT id FROM foreshadowings WHERE id=?", (foreshadowing_id,)) as cursor:
                if not await cursor.fetchone():
                    return None
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            if not updates:
                return {"id": foreshadowing_id}
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), foreshadowing_id])
            await db.execute(f"UPDATE foreshadowings SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()
            return {"id": foreshadowing_id, "updated_fields": fields}
        finally:
            await db.close()

    @staticmethod
    async def list_foreshadowings(novel_id, is_truth_file=None) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            query = "SELECT * FROM foreshadowings WHERE novel_id=?"
            params: List[Any] = [str(novel_id)]
            if is_truth_file is not None:
                query += " AND is_truth_file=?"
                params.append(is_truth_file)
            query += " ORDER BY priority DESC, created_at DESC"
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def create_item(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO items
                   (novel_id, name, icon, category, sub_category, rarity, effect,
                    acquisition, status, owner_id, location_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data.get("novel_id"), data.get("name"), data.get("icon") or "",
                    data.get("category") or "装备", data.get("sub_category") or "",
                    data.get("rarity") or "普通", data.get("effect") or "",
                    data.get("acquisition") or "", data.get("status") or "未获取",
                    data.get("owner_id") or "", data.get("location_id") or "", now, now,
                ),
            )
            item_id = cursor.lastrowid
            # 新建时已带主人/地点 → 记首条轨迹流水（之后换主人/换地点继续追加）
            if data.get("owner_id") or data.get("location_id"):
                from app.services.creative_service import record_item_change

                await record_item_change(
                    db,
                    {"id": item_id, "novel_id": data.get("novel_id"),
                     "name": data.get("name"), "owner_id": "", "location_id": "",
                     "effect": data.get("effect") or "", "status": data.get("status") or ""},
                    {"name": data.get("name"), "owner_id": data.get("owner_id") or "",
                     "location_id": data.get("location_id") or "",
                     "status": data.get("status") or ""},
                )
            await db.commit()
            return {
                "id": item_id, "novel_id": data.get("novel_id"),
                "name": data.get("name"), "icon": data.get("icon") or "",
                "category": data.get("category") or "装备",
                "sub_category": data.get("sub_category") or "",
                "rarity": data.get("rarity") or "普通",
                "effect": data.get("effect") or "",
                "acquisition": data.get("acquisition") or "",
                "status": data.get("status") or "未获取",
                "owner_id": data.get("owner_id") or "",
                "location_id": data.get("location_id") or "",
                "created_at": now, "updated_at": now,
            }
        finally:
            await db.close()

    @staticmethod
    async def update_item(item_id: int, fields: Dict[str, Any], expected_novel_id=None):
        """更新物品；expected_novel_id 给定时校验归属（不符返回 None→404，不跨作品改）。

        换主人（owner_id）/换地点（location_id）自动记一条轨迹流水；
        改名同步轨迹显示名（关联靠 item_id，历史不断链）。
        """
        from datetime import datetime

        from app.core.database import get_standalone_db

        allowed = {
            "name", "icon", "category", "sub_category", "rarity", "effect",
            "acquisition", "status", "owner_id", "location_id",
        }
        fields = {k: v for k, v in (fields or {}).items() if k in allowed}
        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT * FROM items WHERE id=?", (item_id,)) as cursor:
                before_row = await cursor.fetchone()
            if not before_row:
                return None
            before = dict(before_row)
            if expected_novel_id not in (None, "") and str(before.get("novel_id")) != str(expected_novel_id):
                return None
            if not fields:
                return {}
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            updates.append("updated_at=?")
            values.extend([datetime.now().isoformat(), item_id])
            await db.execute(f"UPDATE items SET {', '.join(updates)} WHERE id=?", values)
            from app.services.creative_service import (
                record_item_change,
                sync_item_trajectory_name,
            )

            after = {**before, **fields}
            await record_item_change(db, before, after)
            if fields.get("name"):
                await sync_item_trajectory_name(
                    db, item_id, before.get("novel_id"),
                    str(before.get("name") or ""), str(fields["name"]),
                )
            await db.commit()
            async with db.execute("SELECT * FROM items WHERE id=?", (item_id,)) as cursor:
                row = await cursor.fetchone()
            return dict(row) if row else {"id": item_id}
        finally:
            await db.close()

    @staticmethod
    async def create_character(data: Dict[str, Any]) -> Dict[str, Any]:
        from datetime import datetime

        from app.core.database import get_standalone_db

        now = datetime.now().isoformat()
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """INSERT INTO characters
                   (novel_id, name, alias, description, personality, background,
                    cognitive_state, stress_state, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data.get("novel_id"), data.get("name"), data.get("alias"),
                    data.get("description"), data.get("personality"), data.get("background"),
                    data.get("cognitive_state"), data.get("stress_state"), now, now,
                ),
            )
            await db.commit()
            character_id = cursor.lastrowid
            response = {
                "id": character_id, "novel_id": data.get("novel_id"),
                "name": data.get("name"), "alias": data.get("alias"),
                "description": data.get("description"), "personality": data.get("personality"),
                "background": data.get("background"), "cognitive_state": data.get("cognitive_state"),
                "stress_state": data.get("stress_state"), "created_at": now, "updated_at": now,
            }
            try:
                from app.core.storage_service import get_world_model_conn
                wm_id = f"char_{secrets.token_hex(8)}"
                wm_conn = get_world_model_conn(str(data.get("novel_id")))
                if wm_conn:
                    aliases_json = json.dumps([data.get("alias")] if data.get("alias") else [], ensure_ascii=False)
                    wm_conn.execute(
                        """INSERT INTO entities_index (id, entity_type, name, aliases, branch_id,
                           importance, status, parsed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (wm_id, "character", data.get("name"), aliases_json, "main", 50, "active", now),
                    )
                    wm_conn.execute(
                        "INSERT INTO legacy_id_map (old_id, old_table, new_id, new_table) VALUES (?, ?, ?, ?)",
                        (str(character_id), "characters", wm_id, "entities_index"),
                    )
                    wm_conn.commit()
                    wm_conn.close()
                    response["world_model_id"] = wm_id
            except Exception as exc:
                logger.warning("[creative:characters] world_model 同步失败: %s", exc)
            try:
                await db.execute(
                    "INSERT OR IGNORE INTO entity_dictionary "
                    "(novel_id, name, canonical_name, entity_type, source, created_at) "
                    "VALUES (?, ?, ?, 'person', 'creative_api', datetime('now'))",
                    (data.get("novel_id"), data.get("name"), data.get("name")),
                )
                await db.commit()
            except Exception as exc:
                logger.warning("[creative:characters] entity_dictionary 同步失败: %s", exc)
            return response
        finally:
            await db.close()

    @staticmethod
    async def update_character(character_id: int, fields: Dict[str, Any]):
        from datetime import datetime

        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT id, novel_id, name FROM characters WHERE id=?", (character_id,)
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None
            old = dict(row)
            old_name = old.get("name", "")
            novel_id = str(old.get("novel_id", ""))
            if not fields:
                return {"id": character_id}
            now = datetime.now().isoformat()
            updates = [f"{k}=?" for k in fields]
            values = list(fields.values())
            updates.append("updated_at=?")
            values.extend([now, character_id])
            await db.execute(f"UPDATE characters SET {', '.join(updates)} WHERE id=?", values)
            await db.commit()

            wm_synced = False
            if novel_id:
                try:
                    from app.core.storage_service import get_world_model_conn
                    wm_conn = get_world_model_conn(novel_id)
                    if wm_conn:
                        wm_row = wm_conn.execute(
                            "SELECT new_id FROM legacy_id_map WHERE old_id=? AND old_table='characters'",
                            (str(character_id),),
                        ).fetchone()
                        if wm_row:
                            wm_id = wm_row["new_id"]
                            if "name" in fields:
                                wm_conn.execute(
                                    "UPDATE entities_index SET name=? WHERE id=?",
                                    (fields["name"], wm_id),
                                )
                            if fields.get("alias"):
                                wm_conn.execute(
                                    "UPDATE entities_index SET aliases=? WHERE id=?",
                                    (json.dumps([fields["alias"]], ensure_ascii=False), wm_id),
                                )
                            wm_conn.execute(
                                "UPDATE entities_index SET parsed_at=? WHERE id=?", (now, wm_id)
                            )
                            wm_conn.commit()
                            wm_synced = True
                        wm_conn.close()
                except Exception as exc:
                    logger.warning("[creative:characters] world_model 更新失败: %s", exc)

            new_name = fields.get("name")
            if new_name and new_name != old_name:
                try:
                    await db.execute(
                        "UPDATE entity_dictionary SET canonical_name=?, updated_at=datetime('now') "
                        "WHERE novel_id=? AND (canonical_name=? OR name=?)",
                        (new_name, novel_id, old_name, old_name),
                    )
                    await db.execute(
                        "UPDATE world_entities SET canonical_name=? WHERE name=? OR canonical_name=?",
                        (new_name, old_name, old_name),
                    )
                    await db.commit()
                except Exception as exc:
                    logger.warning("[creative:characters] entity 同步更新失败: %s", exc)
            return {"id": character_id, "updated_fields": fields, "world_model_synced": wm_synced}
        finally:
            await db.close()

    @staticmethod
    async def list_items(novel_id) -> List[Dict[str, Any]]:
        from app.core.database import get_standalone_db

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                "SELECT id, name, icon, category, sub_category, rarity, effect, acquisition, "
                "status, owner_id, location_id, created_at, updated_at "
                "FROM items WHERE novel_id=? ORDER BY id ASC",
                (novel_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            return [
                {
                    "id": r[0], "name": r[1], "icon": r[2] or "", "category": r[3] or "装备",
                    "sub_category": r[4] or "", "rarity": r[5] or "普通", "effect": r[6] or "",
                    "acquisition": r[7] or "", "status": r[8] or "未获取", "owner_id": r[9] or "",
                    "location_id": r[10] or "", "created_at": r[11], "updated_at": r[12],
                }
                for r in rows
            ]
        finally:
            await db.close()
