# backend/app/core/type_registry.py
"""实体/关系类型注册表（融合契约八：EntityTypeRegistry / RelationTypeRegistry）。

- 内置类型作为种子数据（novel_id 为空行，对所有小说可见）
- novel 级自定义类型写入 world_entity_types / world_relation_types（database.py 唯一 schema）
- 新增类型零建表：类型特有字段由 world_entities.properties JSON 承载
- 内置实体类型：人物/地点/势力/物品/事件/概念/组织/种族/职业/功法/宝物/生物/世界规则
- 内置关系类型：relation_utils 归一化谓词 + 6 类分类（family/intimate/social/hostile/hierarchical/other）
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

# ============================================================
# 内置实体类型种子（icon 使用 emoji，前端直接渲染）
# ============================================================
BUILTIN_ENTITY_TYPES: List[Dict[str, Any]] = [
    {"type_key": "character", "label": "人物", "icon": "👤", "color": "#3b82f6", "sort_order": 10, "description": "小说角色（含主角/配角/路人）"},
    {"type_key": "location", "label": "地点", "icon": "📍", "color": "#10b981", "sort_order": 20, "description": "地理地点/建筑/区域"},
    {"type_key": "faction", "label": "势力", "icon": "🏰", "color": "#f59e0b", "sort_order": 30, "description": "宗门/家族/国家/组织等势力"},
    {"type_key": "item", "label": "物品", "icon": "⚔️", "color": "#ef4444", "sort_order": 40, "description": "法器/丹药/宝物/日常物品"},
    {"type_key": "artifact", "label": "法宝", "icon": "🪄", "color": "#a855f7", "sort_order": 50, "description": "特殊法宝/神器（兼容 AI-Reader 类型）"},
    {"type_key": "event", "label": "事件", "icon": "🎬", "color": "#06b6d4", "sort_order": 60, "description": "剧情事件/大事件"},
    {"type_key": "concept", "label": "概念", "icon": "💡", "color": "#64748b", "sort_order": 70, "description": "功法/规则/世界观概念"},
    {"type_key": "organization", "label": "组织", "icon": "🏛️", "color": "#84cc16", "sort_order": 80, "description": "机构/帮派/教会等组织"},
    {"type_key": "creature", "label": "生物", "icon": "🐉", "color": "#22c55e", "sort_order": 90, "description": "妖兽/神兽/怪物"},
    {"type_key": "race", "label": "种族", "icon": "🧬", "color": "#8b5cf6", "sort_order": 100, "description": "种族/族群"},
    {"type_key": "profession", "label": "职业", "icon": "🎭", "color": "#ec4899", "sort_order": 110, "description": "职业/身份"},
    {"type_key": "skill", "label": "技能", "icon": "🌀", "color": "#0ea5e9", "sort_order": 120, "description": "技能/法术/天赋"},
    {"type_key": "world_rule", "label": "世界规则", "icon": "🌐", "color": "#14b8a6", "sort_order": 130, "description": "世界法则/设定规则"},
]

# ============================================================
# 内置关系类型种子（归一化谓词 + 6 类分类，与 relation_utils 一致）
# ============================================================
BUILTIN_RELATION_TYPES: List[Dict[str, Any]] = [
    # 血缘/家庭（family）
    {"type_key": "父子", "label": "父子", "category": "family", "symmetric": 0, "sort_order": 10},
    {"type_key": "母子", "label": "母子", "category": "family", "symmetric": 0, "sort_order": 11},
    {"type_key": "兄弟", "label": "兄弟", "category": "family", "symmetric": 1, "sort_order": 12},
    {"type_key": "姐妹", "label": "姐妹", "category": "family", "symmetric": 1, "sort_order": 13},
    {"type_key": "夫妻", "label": "夫妻", "category": "family", "symmetric": 1, "sort_order": 14},
    {"type_key": "师徒", "label": "师徒", "category": "hierarchical", "symmetric": 0, "sort_order": 15},
    {"type_key": "主仆", "label": "主仆", "category": "hierarchical", "symmetric": 0, "sort_order": 16},
    {"type_key": "君臣", "label": "君臣", "category": "hierarchical", "symmetric": 0, "sort_order": 17},
    {"type_key": "上下级", "label": "上下级", "category": "hierarchical", "symmetric": 0, "sort_order": 18},
    {"type_key": "恋人", "label": "恋人", "category": "intimate", "symmetric": 1, "sort_order": 20},
    {"type_key": "结拜兄弟", "label": "结拜兄弟", "category": "intimate", "symmetric": 1, "sort_order": 21},
    {"type_key": "朋友", "label": "朋友", "category": "social", "symmetric": 1, "sort_order": 30},
    {"type_key": "同学", "label": "同学", "category": "social", "symmetric": 1, "sort_order": 31},
    {"type_key": "同事", "label": "同事", "category": "social", "symmetric": 1, "sort_order": 32},
    {"type_key": "邻居", "label": "邻居", "category": "social", "symmetric": 1, "sort_order": 33},
    {"type_key": "盟友", "label": "盟友", "category": "social", "symmetric": 1, "sort_order": 34},
    {"type_key": "同门", "label": "同门", "category": "social", "symmetric": 1, "sort_order": 35},
    {"type_key": "敌对", "label": "敌对", "category": "hostile", "symmetric": 1, "sort_order": 40},
    {"type_key": "情敌", "label": "情敌", "category": "hostile", "symmetric": 1, "sort_order": 41},
    {"type_key": "仇人", "label": "仇人", "category": "hostile", "symmetric": 1, "sort_order": 42},
    {"type_key": "恩人", "label": "恩人", "category": "social", "symmetric": 0, "sort_order": 43},
    {"type_key": "世交", "label": "世交", "category": "social", "symmetric": 1, "sort_order": 44},
    {"type_key": "located_in", "label": "位于", "category": "other", "symmetric": 0, "sort_order": 50, "description": "空间隶属（地点层级）"},
    {"type_key": "contains", "label": "包含", "category": "other", "symmetric": 0, "sort_order": 51, "description": "空间包含"},
    {"type_key": "adjacent_to", "label": "相邻", "category": "other", "symmetric": 1, "sort_order": 52, "description": "空间相邻"},
    {"type_key": "member_of", "label": "属于", "category": "other", "symmetric": 0, "sort_order": 53, "description": "成员隶属（人物→势力）"},
    {"type_key": "leader_of", "label": "统领", "category": "other", "symmetric": 0, "sort_order": 54, "description": "首领→势力"},
    {"type_key": "owns", "label": "拥有", "category": "other", "symmetric": 0, "sort_order": 55, "description": "持有关系"},
    {"type_key": "created_by", "label": "创造者", "category": "other", "symmetric": 0, "sort_order": 56, "description": "创造关系"},
]

# ============================================================
# 注册表服务
# ============================================================


def _rows_to_dicts(rows: List[Any]) -> List[Dict[str, Any]]:
    return [
        {
            "type_key": r[0],
            "label": r[1],
            "category": r[2] if len(r) > 2 else "",
            "symmetric": bool(r[3]) if len(r) > 3 else False,
            "icon": r[4] if len(r) > 4 else "",
            "color": r[5] if len(r) > 5 else "",
            "sort_order": r[6] if len(r) > 6 else 0,
            "builtin": bool(r[7]) if len(r) > 7 else False,
            "description": r[8] if len(r) > 8 else "",
        }
        for r in rows
    ]


async def _ensure_builtin_entity_types(db) -> None:
    """确保内置实体类型存在（novel_id 为空行，幂等）。"""
    for item in BUILTIN_ENTITY_TYPES:
        await db.execute(
            """INSERT OR IGNORE INTO world_entity_types
               (novel_id, type_key, label, icon, color, sort_order, builtin, description)
               VALUES ('', ?, ?, ?, ?, ?, 1, ?)""",
            (
                item["type_key"],
                item["label"],
                item.get("icon", ""),
                item.get("color", ""),
                item.get("sort_order", 0),
                item.get("description", ""),
            ),
        )
    await db.commit()


async def _ensure_builtin_relation_types(db) -> None:
    """确保内置关系类型存在（novel_id 为空行，幂等）。"""
    for item in BUILTIN_RELATION_TYPES:
        await db.execute(
            """INSERT OR IGNORE INTO world_relation_types
               (novel_id, type_key, label, category, symmetric, sort_order, builtin, description)
               VALUES ('', ?, ?, ?, ?, ?, 1, ?)""",
            (
                item["type_key"],
                item["label"],
                item.get("category", "other"),
                int(bool(item.get("symmetric", False))),
                item.get("sort_order", 0),
                item.get("description", ""),
            ),
        )
    await db.commit()


async def list_entity_types(novel_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出实体类型：内置类型 + 该小说的自定义类型。"""
    db = await get_standalone_db()
    try:
        await _ensure_builtin_entity_types(db)
        cursor = await db.execute(
            """SELECT type_key, label, '', 0, icon, color, sort_order, builtin, description
               FROM world_entity_types WHERE novel_id = '' OR novel_id = ?
               ORDER BY sort_order, type_key""",
            (novel_id or "",),
        )
        rows = await cursor.fetchall()
        return _rows_to_dicts(rows)
    finally:
        await db.close()


async def register_entity_type(
    novel_id: str,
    type_key: str,
    label: str,
    icon: str = "",
    color: str = "#8b5cf6",
    description: str = "",
) -> Dict[str, Any]:
    """注册自定义实体类型（novel 级）。"""
    db = await get_standalone_db()
    try:
        # 与内置类型冲突时覆盖为自定义定义（同一 type_key 是扩展而非重复）
        await db.execute(
            """INSERT INTO world_entity_types
               (novel_id, type_key, label, icon, color, sort_order, builtin, description)
               VALUES (?, ?, ?, ?, ?, 500, 0, ?)
               ON CONFLICT(novel_id, type_key) DO UPDATE SET
                 label=excluded.label, icon=excluded.icon, color=excluded.color,
                 description=excluded.description""",
            (novel_id, type_key, label, icon, color, description),
        )
        await db.commit()
        return {"novel_id": novel_id, "type_key": type_key, "label": label, "icon": icon, "color": color, "builtin": False, "description": description}
    finally:
        await db.close()


async def list_relation_types(novel_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出关系类型：内置 + 该小说自定义。"""
    db = await get_standalone_db()
    try:
        await _ensure_builtin_relation_types(db)
        cursor = await db.execute(
            """SELECT type_key, label, category, symmetric, '', '', sort_order, builtin, description
               FROM world_relation_types WHERE novel_id = '' OR novel_id = ?
               ORDER BY sort_order, type_key""",
            (novel_id or "",),
        )
        rows = await cursor.fetchall()
        return _rows_to_dicts(rows)
    finally:
        await db.close()


async def register_relation_type(
    novel_id: str,
    type_key: str,
    label: str,
    category: str = "other",
    symmetric: bool = False,
    description: str = "",
) -> Dict[str, Any]:
    """注册自定义关系类型（novel 级）。"""
    db = await get_standalone_db()
    try:
        await db.execute(
            """INSERT INTO world_relation_types
               (novel_id, type_key, label, category, symmetric, sort_order, builtin, description)
               VALUES (?, ?, ?, ?, ?, 600, 0, ?)
               ON CONFLICT(novel_id, type_key) DO UPDATE SET
                 label=excluded.label, category=excluded.category,
                 symmetric=excluded.symmetric, description=excluded.description""",
            (novel_id, type_key, label, category, int(bool(symmetric)), description),
        )
        await db.commit()
        return {"novel_id": novel_id, "type_key": type_key, "label": label, "category": category, "symmetric": symmetric, "builtin": False, "description": description}
    finally:
        await db.close()
