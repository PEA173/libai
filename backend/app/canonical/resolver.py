"""
Canonical Entity Resolver — 统一实体名称解析

所有模块通过此解析器获取 canonical entity，
禁止模块内部自行查名字。

解析优先级：
1. canonical_name 精确匹配
2. aliases 匹配
3. entity_dictionary name 匹配
4. world_entities name 匹配
5. fuzzy 匹配 (包含关系)
6. 未找到 → 返回 None
"""

import json
import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class ResolvedEntity:
    """解析后的实体结果。"""

    __slots__ = ("entity_id", "canonical_name", "entity_type", "aliases", "confidence", "source")

    def __init__(
        self,
        entity_id: int,
        canonical_name: str,
        entity_type: str = "",
        aliases: Optional[List[str]] = None,
        confidence: float = 1.0,
        source: str = "entity_dictionary",
    ):
        self.entity_id = entity_id
        self.canonical_name = canonical_name
        self.entity_type = entity_type
        self.aliases = aliases or []
        self.confidence = confidence
        self.source = source

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "canonical_name": self.canonical_name,
            "entity_type": self.entity_type,
            "aliases": self.aliases,
            "confidence": self.confidence,
            "source": self.source,
        }


async def resolve_entity(
    novel_id: str,
    name: str,
    entity_type: Optional[str] = None,
) -> Optional[ResolvedEntity]:
    """
    统一实体解析：输入文本名称，输出 canonical entity。

    解析优先级：
    1. entity_dictionary canonical_name 精确匹配
    2. entity_dictionary aliases 匹配
    3. entity_dictionary name 精确匹配
    4. world_entities name 精确匹配
    5. fuzzy 匹配 (name LIKE %query%)
    """
    if not name or not name.strip():
        return None

    name = name.strip()
    app_db = await get_standalone_db()

    try:
        # 1. entity_dictionary: canonical_name 精确匹配
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases, confidence "
            "FROM entity_dictionary WHERE novel_id = ? AND canonical_name = ? "
            "AND canonical_name != '' AND canonical_name IS NOT NULL",
            (novel_id, name),
        )
        row = await cursor.fetchone()
        if row:
            return _row_to_entity(row, source="canonical_name_exact")

        # 2. entity_dictionary: aliases 匹配 (JSON 数组中包含 name)
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases, confidence "
            "FROM entity_dictionary WHERE novel_id = ? AND aliases != '' AND aliases IS NOT NULL",
            (novel_id,),
        )
        async for row in cursor:
            eid, ename, etype, canonical, aliases_raw, conf = row
            try:
                aliases = json.loads(aliases_raw) if aliases_raw else []
            except (json.JSONDecodeError, TypeError):
                aliases = []
            if name in aliases:
                return ResolvedEntity(
                    entity_id=eid,
                    canonical_name=canonical or ename,
                    entity_type=etype or "",
                    aliases=aliases,
                    confidence=conf or 1.0,
                    source="aliases_match",
                )

        # 3. entity_dictionary: name 精确匹配
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases, confidence "
            "FROM entity_dictionary WHERE novel_id = ? AND name = ?",
            (novel_id, name),
        )
        row = await cursor.fetchone()
        if row:
            return _row_to_entity(row, source="name_exact")

        # 4. world_entities: name 精确匹配
        type_filter = ""
        params: list = [novel_id, name]
        if entity_type:
            type_filter = " AND entity_type = ?"
            params.append(entity_type)

        cursor = await app_db.execute(
            f"SELECT id, name, entity_type, canonical_name, aliases "
            f"FROM world_entities WHERE novel_id = ? AND name = ?{type_filter}",
            params,
        )
        row = await cursor.fetchone()
        if row:
            eid, ename, etype, canonical, aliases_raw = row
            try:
                aliases = json.loads(aliases_raw) if aliases_raw else []
            except (json.JSONDecodeError, TypeError):
                aliases = []
            return ResolvedEntity(
                entity_id=eid,
                canonical_name=canonical or ename,
                entity_type=etype or "",
                aliases=aliases,
                confidence=1.0,
                source="world_entities",
            )

        # 5. fuzzy 匹配 (name LIKE %query%)
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases, confidence "
            "FROM entity_dictionary WHERE novel_id = ? AND name LIKE ?",
            (novel_id, f"%{name}%"),
        )
        row = await cursor.fetchone()
        if row:
            return _row_to_entity(row, source="fuzzy_match")

        return None

    finally:
        await app_db.close()


async def resolve_entities_batch(
    novel_id: str,
    names: List[str],
    entity_type: Optional[str] = None,
) -> Dict[str, Optional[ResolvedEntity]]:
    """批量解析实体名称。返回 {name: ResolvedEntity|None}。"""
    results = {}
    for name in names:
        results[name] = await resolve_entity(novel_id, name, entity_type)
    return results


async def get_entity_by_id(
    novel_id: str,
    entity_id: int,
) -> Optional[ResolvedEntity]:
    """通过 ID 获取 canonical entity。"""
    app_db = await get_standalone_db()
    try:
        # 先查 entity_dictionary
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases, confidence "
            "FROM entity_dictionary WHERE novel_id = ? AND id = ?",
            (novel_id, entity_id),
        )
        row = await cursor.fetchone()
        if row:
            return _row_to_entity(row, source="entity_dictionary")

        # 再查 world_entities
        cursor = await app_db.execute(
            "SELECT id, name, entity_type, canonical_name, aliases "
            "FROM world_entities WHERE novel_id = ? AND id = ?",
            (novel_id, entity_id),
        )
        row = await cursor.fetchone()
        if row:
            eid, ename, etype, canonical, aliases_raw = row
            try:
                aliases = json.loads(aliases_raw) if aliases_raw else []
            except (json.JSONDecodeError, TypeError):
                aliases = []
            return ResolvedEntity(
                entity_id=eid,
                canonical_name=canonical or ename,
                entity_type=etype or "",
                aliases=aliases,
                confidence=1.0,
                source="world_entities",
            )

        return None
    finally:
        await app_db.close()


def _row_to_entity(row: tuple, source: str = "entity_dictionary") -> ResolvedEntity:
    """将数据库行转换为 ResolvedEntity。"""
    eid, name, entity_type, canonical, aliases_raw, *rest = row
    conf = rest[0] if rest else 1.0
    try:
        aliases = json.loads(aliases_raw) if aliases_raw else []
    except (json.JSONDecodeError, TypeError):
        aliases = []
    return ResolvedEntity(
        entity_id=eid,
        canonical_name=canonical or name,
        entity_type=entity_type or "",
        aliases=aliases,
        confidence=conf or 1.0,
        source=source,
    )
