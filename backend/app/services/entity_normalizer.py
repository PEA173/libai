"""entity_normalizer — SER 抽取后统一 canonical 名称 (v4.1 #17 P1 缝合).

AI-Reader-V2 能力 (AliasResolver / NameResolver / PersonKnowledgePrior / NameAuthority)
进入梨最好食现有 SER 抽取链路 (world_incremental_extractor / world_fast_extractor)。

职责:
- 从已知实体 + 新抽取实体构建 Union-Find 别名组
- 注入名著人物别名先验 (西游记/红楼梦/水浒/三国)
- 将实体名与关系端点统一为 canonical 名称

调用链:
world_incremental_extractor._run_extraction / batch_llm_extract
world_fast_extractor.fast_extract_all
  ↓
normalize_extraction
  ↓
alias_resolver.build_alias_map (Union-Find + 知识先验)
name_resolver.resolve_entities / resolve_relationships
  ↓
world_engine.upsert_entity / upsert_relationship (canonical 名称落库)
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


def _safe_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


async def _get_novel_title(novel_id: str) -> str:
    """查询小说标题 (用于名著别名先验匹配)。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute("SELECT title FROM novels WHERE id = ?", (novel_id,))
        row = await cursor.fetchone()
        return (row[0] or "") if row else ""
    finally:
        await db.close()


async def _load_known_entity_sources(novel_id: str) -> list:
    """从 world_entities 加载已知实体为 AliasSource 列表。

    已知实体作为 dict_primary_names 参与 Union-Find, 防止新抽取别名
    错误合并已存在的不同实体。
    """
    from app.services.alias_resolver import AliasSource

    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT name, canonical_name, aliases, entity_type, importance "
            "FROM world_entities WHERE novel_id = ? AND entity_status = 'active'",
            (novel_id,),
        )
        rows = await cursor.fetchall()
    finally:
        await db.close()

    sources: list = []
    for name, _canonical_name, aliases_json, entity_type, importance in rows:
        if not name:
            continue
        aliases = _safe_json(aliases_json, [])
        sources.append(
            AliasSource(
                name=name,
                aliases=list(aliases),
                frequency=int(importance or 3) * 10,
                entity_type=entity_type or "character",
            )
        )
    return sources


async def normalize_extraction(
    novel_id: str,
    entities: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, str]]:
    """SER 抽取后统一 canonical 名称 (v4.1 #17 P1 缝合)。

    Args:
        novel_id: 小说 ID。
        entities: SER 抽取的实体 dict 列表 (含 name/aliases/type/confidence)。
        relationships: SER 抽取的关系 dict 列表 (含 source/target/predicate)。

    Returns:
        (entities, relationships, alias_map) — 名称已统一为 canonical 的列表,
        以及 alias -> canonical 映射 (供幻觉过滤等后续步骤复用)。
    """
    if not entities:
        return entities, relationships, {}

    from app.services.alias_resolver import build_alias_map
    from app.services.name_resolver import (
        build_entity_sources,
        resolve_entities,
        resolve_relationships,
    )

    # 1. 已知实体 + 新实体 → AliasSource
    sources = await _load_known_entity_sources(novel_id)
    sources.extend(build_entity_sources(entities))

    # 2. 知识先验 (名著别名组) + Union-Find 别名合并
    novel_title = await _get_novel_title(novel_id)
    alias_map = build_alias_map(sources, novel_title=novel_title)
    if not alias_map:
        return entities, relationships, {}

    # 3. 统一 canonical 名称
    resolve_entities(entities, alias_map)
    resolve_relationships(relationships, alias_map)

    logger.info(
        "EntityNormalizer: novel=%s resolved %d entities / %d relationships via %d aliases",
        novel_id,
        len(entities),
        len(relationships),
        len(alias_map),
    )
    return entities, relationships, alias_map
