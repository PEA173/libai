"""name_resolver — 提取时统一 canonical 名称 (v4.1 #17 ADAPT 移植).

来源: AI-Reader-V2 backend/src/extraction/name_resolver.py
缝合决策: 【ADAPT】(P1) — 保留"提取时统一 canonical 名称"的核心概念
(别名碎片化的上游修复: 在提取时统一名称, 下游关系边与别名组自动去重),
适配为梨最好食 dict 型 SER 输出 (entities/relationships)。

Safety: 只合并显式别名映射, 无模糊匹配。
所有名称决策委托 name_authority (单一来源)。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.services import name_authority

logger = logging.getLogger(__name__)


def resolve_entities(
    entities: List[Dict[str, Any]],
    alias_map: Dict[str, str],
) -> List[Dict[str, Any]]:
    """将 SER 实体列表中的名称变体统一为 canonical 名称。

    就地修改并返回 entities。每个实体 dict:
      - name: 若在 alias_map 中, 替换为 canonical
      - aliases: 过滤 blocked 名称, 移除与 canonical 相同的项

    Args:
        entities: SER 输出的实体 dict 列表 (含 name/aliases/type/confidence)。
        alias_map: alias -> canonical 映射 (来自 alias_resolver.build_alias_map)。

    Returns:
        处理后的实体列表 (就地修改)。
    """
    if not alias_map:
        return entities

    resolved_count = 0
    for ent in entities:
        name = ent.get("name", "")
        if not name:
            continue
        canonical = alias_map.get(name)
        if canonical:
            ent["name"] = canonical
            resolved_count += 1

        # 清理 aliases: 移除 blocked 名称与 canonical 自身
        aliases = ent.get("aliases") or []
        if aliases:
            cleaned = []
            for a in aliases:
                if not a or a == ent["name"]:
                    continue
                if name_authority.is_blocked_name(a):
                    continue
                cleaned.append(alias_map.get(a, a))
            ent["aliases"] = cleaned

    if resolved_count:
        logger.debug("NameResolver: resolved %d entity names", resolved_count)
    return entities


def resolve_relationships(
    relationships: List[Dict[str, Any]],
    alias_map: Dict[str, str],
) -> List[Dict[str, Any]]:
    """将 SER 关系列表中的端点名称统一为 canonical 名称。

    就地修改并返回 relationships。每个关系 dict 的 source/target
    若在 alias_map 中, 替换为 canonical。

    Args:
        relationships: SER 输出的关系 dict 列表 (含 source/target/predicate)。
        alias_map: alias -> canonical 映射。

    Returns:
        处理后的关系列表 (就地修改)。
    """
    if not alias_map:
        return relationships

    resolved_count = 0
    for rel in relationships:
        src = rel.get("source", "")
        if src:
            canonical = alias_map.get(src)
            if canonical:
                rel["source"] = canonical
                resolved_count += 1
        tgt = rel.get("target", "")
        if tgt:
            canonical = alias_map.get(tgt)
            if canonical:
                rel["target"] = canonical
                resolved_count += 1

    if resolved_count:
        logger.debug("NameResolver: resolved %d relationship endpoints", resolved_count)
    return relationships


def build_entity_sources(
    entities: List[Dict[str, Any]],
) -> List["AliasSource"]:
    """将 SER 实体 dict 列表转换为 AliasSource 列表 (供 build_alias_map 使用)。

    Args:
        entities: SER 输出的实体 dict 列表 (含 name/aliases/type/confidence)。

    Returns:
        AliasSource 列表。frequency 从 confidence 映射 (0-1 → 0-100 整数),
        无 confidence 时取 1。
    """
    from app.services.alias_resolver import AliasSource

    sources: List[AliasSource] = []
    for ent in entities:
        name = ent.get("name", "")
        if not name:
            continue
        conf = ent.get("confidence")
        freq = int(round((conf or 0.5) * 100)) if conf is not None else 1
        sources.append(
            AliasSource(
                name=name,
                aliases=list(ent.get("aliases") or []),
                frequency=max(freq, 1),
                entity_type=ent.get("type", "character") or "character",
            )
        )
    return sources
