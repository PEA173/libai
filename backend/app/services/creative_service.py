"""creative 领域长尾服务（P1-9）。

背景：``app/api/creative.py`` 的 96 条路由里，此前已有 54 条通过
``app.services.domain_services.CreativeService`` 承接服务面；剩余长尾中，「实体删除族」
与「物品轨迹族」是纯 SQLite + world_model 同步的写路径，行为可以被测试精确验证。

本模块承接这两族共 12 条路由的业务逻辑：

- 删除族（7 条）：characters / outlines / world_settings / foreshadowings /
  timeline_events / memos / items。主表删除后尽力同步 world_model.db；
  同步失败只告警、不回滚主删除——与迁移前的路由实现保持一致。
- 物品轨迹族（5 条）：item_trajectories 的列表 / 创建 / 更新 / 追加事件 / 删除。
  每次操作前幂等自愈建表；追加事件同时刷新持有者、位置、状态与最后登场章节。

路由层只保留参数校验、HTTP 状态码映射与响应封装；未 boot 时路由回退到原内联
SQL（fallback），boot 后走 ``creative`` 服务。两族方法被
``domain_services.CreativeService`` 继承，因此业务逻辑只有这一份实现。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.database import ensure_item_trajectories_table, get_standalone_db

logger = logging.getLogger(__name__)


class CreativeNotFoundError(LookupError):
    """服务层资源不存在；路由层映射为 HTTP 404，保持既有错误语义。"""


# 删除族配置：主表 -> world_model.db 同步目标。
# 表名/列名均为模块常量，不接受调用方传入，避免拼接注入。
_DELETE_TARGETS: Dict[str, Dict[str, Any]] = {
    "character": {
        "table": "characters",
        "name_column": "name",
        "wm_entity_table": "entities_index",
        "wm_entity_type": "character",
        "legacy_table": "characters",
        "soft_delete_dictionary": True,
    },
    "outline": {
        "table": "outlines",
        "name_column": "title",
        "wm_entity_table": None,
        "wm_entity_type": None,
        "legacy_table": "outlines",
        "soft_delete_dictionary": False,
    },
    "world_setting": {
        "table": "world_settings",
        "name_column": "name",
        "wm_entity_table": "entities_index",
        "wm_entity_type": "location",
        "legacy_table": "world_settings",
        "soft_delete_dictionary": False,
    },
    "foreshadowing": {
        "table": "foreshadowings",
        "name_column": "title",
        "wm_entity_table": "entities_index",
        "wm_entity_type": "event",
        "legacy_table": "foreshadowings",
        "soft_delete_dictionary": False,
    },
    "timeline_event": {
        "table": "timeline_events",
        "name_column": "title",
        "wm_entity_table": "events",
        "wm_entity_type": None,
        "legacy_table": "timeline_events",
        "soft_delete_dictionary": False,
    },
    "memo": {
        "table": "memos",
        "name_column": "title",
        "wm_entity_table": "entities_index",
        "wm_entity_type": "event",
        "legacy_table": "memos",
        "soft_delete_dictionary": False,
    },
    "item": {
        "table": "items",
        "name_column": "name",
        "wm_entity_table": "entities_index",
        "wm_entity_type": "item",
        "legacy_table": "items",
        "soft_delete_dictionary": False,
    },
}

# 物品轨迹可更新列（顺序与迁移前路由中的固定遍历顺序一致）。
_TRAJECTORY_FIELDS = (
    "item_name",
    "description",
    "current_holder",
    "current_location",
    "status",
    "first_chapter",
    "last_chapter",
)


class CreativeLongTailService:
    """creative 长尾写路由的服务实现（删除族 + 物品轨迹族）。"""

    # ------------------------------------------------------------------
    # 删除族：主表删除 + entity_dictionary / world_model.db 尽力同步
    # ------------------------------------------------------------------
    async def _sync_world_model_delete(
        self,
        novel_id: Optional[str],
        entity_name: str,
        old_id: str,
        wm_entity_table: Optional[str],
        wm_entity_type: Optional[str],
        legacy_table: str,
    ) -> bool:
        """删除 world_model.db 中的实体索引与 legacy 映射；失败只告警。"""
        if not novel_id:
            return False
        try:
            from app.core.storage_service import get_world_model_conn

            wm_conn = get_world_model_conn(novel_id)
            if not wm_conn:
                return False
            try:
                if wm_entity_table and wm_entity_type:
                    wm_conn.execute(
                        f"DELETE FROM {wm_entity_table} "
                        "WHERE name=? AND entity_type=? AND branch_id='main'",
                        (entity_name, wm_entity_type),
                    )
                elif wm_entity_table:
                    wm_conn.execute(
                        f"DELETE FROM {wm_entity_table} WHERE name=? AND branch_id='main'",
                        (entity_name,),
                    )
                wm_conn.execute(
                    "DELETE FROM legacy_id_map WHERE old_id=? AND old_table=?",
                    (old_id, legacy_table),
                )
                wm_conn.commit()
                return True
            finally:
                wm_conn.close()
        except Exception as exc:  # world_model 同步是尽力而为，主删除已提交
            logger.warning("world_model.db 同步失败（非致命）: %s", exc)
            return False

    async def _delete_entity(self, target: str, entity_id: int) -> Dict[str, Any]:
        spec = _DELETE_TARGETS[target]
        table = spec["table"]
        name_column = spec["name_column"]

        db = await get_standalone_db("app")
        try:
            async with db.execute(
                f"SELECT novel_id, {name_column} FROM {table} WHERE id=?", (entity_id,)
            ) as cursor:
                row = await cursor.fetchone()
            novel_id = str(row["novel_id"]) if row else None
            entity_name = row[name_column] if row else "unknown"

            await db.execute(f"DELETE FROM {table} WHERE id=?", (entity_id,))
            await db.commit()

            if spec["soft_delete_dictionary"]:
                try:
                    await db.execute(
                        "UPDATE entity_dictionary SET status = 'deleted', "
                        "updated_at = datetime('now') "
                        "WHERE novel_id = ? AND (canonical_name = ? OR name = ?)",
                        (novel_id, entity_name, entity_name),
                    )
                    await db.commit()
                except Exception as exc:  # 字典是旁路索引，失败不影响主删除
                    logger.warning("entity_dictionary 同步删除失败（非致命）: %s", exc)

            wm_synced = await self._sync_world_model_delete(
                novel_id=novel_id,
                entity_name=entity_name,
                old_id=str(entity_id),
                wm_entity_table=spec["wm_entity_table"],
                wm_entity_type=spec["wm_entity_type"],
                legacy_table=spec["legacy_table"],
            )
            return {"deleted_id": entity_id, "world_model_synced": wm_synced}
        finally:
            await db.close()

    async def delete_character(self, character_id: int) -> Dict[str, Any]:
        """删除角色；同步 entity_dictionary 软删与 world_model.db 实体。"""
        return await self._delete_entity("character", character_id)

    async def delete_outline(self, outline_id: int) -> Dict[str, Any]:
        """删除大纲；同步 world_model.db 的 legacy 映射。"""
        return await self._delete_entity("outline", outline_id)

    async def delete_world_setting(self, setting_id: int) -> Dict[str, Any]:
        """删除世界观设定；同步 world_model.db 的地点实体。"""
        return await self._delete_entity("world_setting", setting_id)

    async def delete_foreshadowing(self, foreshadowing_id: int) -> Dict[str, Any]:
        """删除伏笔；同步 world_model.db 的事件实体。"""
        return await self._delete_entity("foreshadowing", foreshadowing_id)

    async def delete_timeline_event(self, event_id: int) -> Dict[str, Any]:
        """删除剧情时序事件；同步 world_model.db 的事件行。"""
        return await self._delete_entity("timeline_event", event_id)

    async def delete_memo(self, memo_id: int) -> Dict[str, Any]:
        """删除备忘录；同步 world_model.db 的事件实体。"""
        return await self._delete_entity("memo", memo_id)

    async def delete_item(self, item_id: int) -> Dict[str, Any]:
        """删除道具；同步 world_model.db 的道具实体。"""
        return await self._delete_entity("item", item_id)

    # ------------------------------------------------------------------
    # 物品轨迹族：item_trajectories 的 CRUD + 时间线追加
    # ------------------------------------------------------------------
    async def list_item_trajectories(self, novel_id: Any) -> List[Dict[str, Any]]:
        """按作品列出物品轨迹（最近更新优先）。"""
        db = await get_standalone_db("app")
        try:
            await ensure_item_trajectories_table(db)
            async with db.execute(
                "SELECT * FROM item_trajectories WHERE novel_id=? ORDER BY updated_at DESC",
                [novel_id],
            ) as cursor:
                rows = await cursor.fetchall()
            return [dict(row) for row in rows]
        finally:
            await db.close()

    async def create_item_trajectory(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """创建物品轨迹档案，时间线初始为空。"""
        db = await get_standalone_db("app")
        try:
            await ensure_item_trajectories_table(db)
            now = datetime.now().isoformat()
            cursor = await db.execute(
                """INSERT INTO item_trajectories (novel_id, item_name, description, current_holder,
                   current_location, status, first_chapter, last_chapter, timeline, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?)""",
                (
                    data.get("novel_id"),
                    data.get("item_name"),
                    data.get("description"),
                    data.get("current_holder"),
                    data.get("current_location"),
                    data.get("status"),
                    data.get("first_chapter"),
                    data.get("last_chapter"),
                    now,
                    now,
                ),
            )
            await db.commit()
            return {"id": cursor.lastrowid}
        finally:
            await db.close()

    async def update_item_trajectory(
        self, trajectory_id: int, fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        """更新物品轨迹基本信息；无字段时返回 updated=False（与旧路由一致）。"""
        db = await get_standalone_db("app")
        try:
            await ensure_item_trajectories_table(db)
            assignments: List[str] = []
            params: List[Any] = []
            for column in _TRAJECTORY_FIELDS:
                value = fields.get(column)
                if value is not None:
                    assignments.append(f"{column}=?")
                    params.append(value)
            if not assignments:
                return {"id": trajectory_id, "updated": False}
            assignments.append("updated_at=?")
            params.append(datetime.now().isoformat())
            params.append(trajectory_id)
            await db.execute(
                f"UPDATE item_trajectories SET {', '.join(assignments)} WHERE id=?",
                params,
            )
            await db.commit()
            return {"id": trajectory_id, "updated": True}
        finally:
            await db.close()

    async def append_item_trajectory_event(
        self, trajectory_id: int, event: Dict[str, Any]
    ) -> Dict[str, Any]:
        """追加状态演变事件并刷新快照字段；轨迹不存在时抛 CreativeNotFoundError。"""
        db = await get_standalone_db("app")
        try:
            await ensure_item_trajectories_table(db)
            async with db.execute(
                "SELECT timeline FROM item_trajectories WHERE id=?", [trajectory_id]
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                raise CreativeNotFoundError(f"物品轨迹 #{trajectory_id} 不存在")
            try:
                timeline = json.loads(row[0]) if row[0] else []
            except (json.JSONDecodeError, TypeError):
                timeline = []
            timeline.append(
                {
                    "chapter": event.get("chapter"),
                    "holder": event.get("holder") or "",
                    "location": event.get("location") or "",
                    "event": event.get("event") or "",
                    "status": event.get("status") or "",
                    "recorded_at": datetime.now().isoformat(),
                }
            )
            updates = ["timeline=?", "last_chapter=?", "updated_at=?"]
            params: List[Any] = [
                json.dumps(timeline, ensure_ascii=False),
                event.get("chapter"),
                datetime.now().isoformat(),
            ]
            if event.get("holder"):
                updates.append("current_holder=?")
                params.append(event["holder"])
            if event.get("location"):
                updates.append("current_location=?")
                params.append(event["location"])
            if event.get("status"):
                updates.append("status=?")
                params.append(event["status"])
            params.append(trajectory_id)
            await db.execute(
                f"UPDATE item_trajectories SET {', '.join(updates)} WHERE id=?",
                params,
            )
            await db.commit()
            return {"id": trajectory_id, "event_count": len(timeline)}
        finally:
            await db.close()

    async def delete_item_trajectory(self, trajectory_id: int) -> Dict[str, Any]:
        """删除物品轨迹档案。"""
        db = await get_standalone_db("app")
        try:
            await ensure_item_trajectories_table(db)
            await db.execute("DELETE FROM item_trajectories WHERE id=?", [trajectory_id])
            await db.commit()
            return {"deleted_id": trajectory_id}
        finally:
            await db.close()
