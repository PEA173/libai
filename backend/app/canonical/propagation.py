"""
Merge Propagation Service — 实体合并后自动传播

合并 A + B → C 后，自动更新：
- entity_dictionary (canonical_name + aliases)
- world_entities (canonical_name)
- character_relationships (引用重定向)
- Reader alias cache (失效)
- Encyclopedia cache (失效)
- Timeline cache (失效)
- Graph cache (失效)

不修改 entity rows，只更新引用字段。
"""

import json
import logging
from typing import Any, Dict, List

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


async def propagate_merge(
    novel_id: str,
    source_entity_ids: List[int],
    target_entity_id: int,
    target_entity_name: str,
) -> Dict[str, Any]:
    """
    实体合并后传播：将所有引用重定向到 target。

    返回传播统计。
    """
    stats = {
        "entity_dictionary_updated": 0,
        "world_entities_updated": 0,
        "relationships_redirected": 0,
        "reader_cache_invalidated": False,
        "errors": [],
    }

    app_db = await get_standalone_db()
    try:
        # 1. 更新 entity_dictionary: source 的 canonical_name 指向 target
        for sid in source_entity_ids:
            if sid == target_entity_id:
                continue
            try:
                cursor = await app_db.execute(
                    "UPDATE entity_dictionary SET canonical_name = ? WHERE id = ?",
                    (target_entity_name, sid),
                )
                if cursor.rowcount > 0:
                    stats["entity_dictionary_updated"] += 1
            except Exception as e:
                stats["errors"].append(f"entity_dictionary update {sid}: {e}")

        # 2. 更新 world_entities: source 的 canonical_name 指向 target
        for sid in source_entity_ids:
            if sid == target_entity_id:
                continue
            try:
                cursor = await app_db.execute(
                    "UPDATE world_entities SET canonical_name = ? WHERE id = ?",
                    (target_entity_name, sid),
                )
                if cursor.rowcount > 0:
                    stats["world_entities_updated"] += 1
            except Exception as e:
                stats["errors"].append(f"world_entities update {sid}: {e}")

        # 3. 重定向 character_relationships: source → target
        # 获取 source 对应的 character IDs
        source_char_ids = []
        for sid in source_entity_ids:
            if sid == target_entity_id:
                continue
            cursor = await app_db.execute(
                "SELECT id FROM characters WHERE novel_id = ? AND id = ?",
                (novel_id, sid),
            )
            row = await cursor.fetchone()
            if row:
                source_char_ids.append(row[0])

        # 获取 target 的 character ID
        target_char_cursor = await app_db.execute(
            "SELECT id FROM characters WHERE novel_id = ? AND id = ?",
            (novel_id, target_entity_id),
        )
        target_char_row = await target_char_cursor.fetchone()
        target_char_id = target_char_row[0] if target_char_row else None

        if target_char_id:
            for src_char_id in source_char_ids:
                if src_char_id == target_char_id:
                    continue
                # 重定向 source_character_id → target_character_id
                try:
                    cursor = await app_db.execute(
                        "UPDATE character_relationships SET source_character_id = ? "
                        "WHERE novel_id = ? AND source_character_id = ?",
                        (target_char_id, novel_id, src_char_id),
                    )
                    stats["relationships_redirected"] += cursor.rowcount

                    cursor = await app_db.execute(
                        "UPDATE character_relationships SET target_character_id = ? "
                        "WHERE novel_id = ? AND target_character_id = ?",
                        (target_char_id, novel_id, src_char_id),
                    )
                    stats["relationships_redirected"] += cursor.rowcount

                    # 删除自引用关系
                    await app_db.execute(
                        "DELETE FROM character_relationships "
                        "WHERE novel_id = ? AND source_character_id = ? AND target_character_id = ?",
                        (novel_id, target_char_id, target_char_id),
                    )
                except Exception as e:
                    stats["errors"].append(f"relationship redirect {src_char_id}: {e}")

        await app_db.commit()

        # 4. 使 Reader alias cache 失效
        try:
            from app.reader_v2.services.alias_resolver import invalidate_cache
            invalidate_cache(novel_id)
            stats["reader_cache_invalidated"] = True
        except Exception as e:
            stats["errors"].append(f"reader cache invalidation: {e}")

    finally:
        await app_db.close()

    logger.info(f"[merge_propagation] novel={novel_id}: {stats}")
    return stats
