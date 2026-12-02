"""
SER 事实级 Schema 校验器（v4.1 #22 P1 缝合）

来源: AI-Reader-V2 backend/src/services/fact_validator.py（枚举校验 + 地理后缀 + 名称归一化 + 泛称过滤）

职责（单一职责）:
- 在 Pydantic Schema 强校验（app/schemas/world_extraction.py）之后, 追加业务语义校验:
  1. 枚举校验: 实体类型 / 关系谓词 / 极性 白名单
  2. 地理后缀: 地点形态学规则（24 条后缀 + 层级分类）
  3. 名称归一化: canonical 名称决策（委托 name_authority 单一来源）
  4. 泛称过滤: 集合/亲属/称谓等泛称硬屏蔽（委托 name_authority 单一来源）

与梨最好食现有校验器的关系:
- character_name_validator: 布尔"是否合法角色名"（保留, 入库前过滤）
- app/schemas/world_extraction.py: Pydantic 强校验（保留, 结构校验）
- name_authority: 角色名称决策唯一来源（canonical/泛称/昵称, 本模块委托调用, 禁止重复实现）
- 本模块: 业务语义校验（新增, 在两者之后执行）, 输出逐条 (valid, reason)

不修改 Schema, 不抛出异常, 只做防御性过滤。
"""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

# 名称决策委托 name_authority（v4.1 单一来源, 禁止在本模块重复实现）
from app.services.name_authority import (
    alias_safety_level,
    is_blocked_name,
    is_nickname_or_title,
    pick_canonical,
)

logger = logging.getLogger(__name__)

# ============ 1. 枚举白名单 ============

ENTITY_TYPES = frozenset({
    "character", "faction", "location", "artifact", "event", "concept", "creature",
})

RELATION_PREDICATES = frozenset({
    "parent_of", "child_of", "mentor_of", "disciple_of", "spouse_of",
    "enemy_of", "ally_of", "leader_of", "member_of", "located_in",
    "contains", "adjacent_to", "route", "portal", "owns", "killed_by",
    "related_to", "sibling_of",
})

POLARITIES = frozenset({"positive", "negative", "neutral", "mixed"})

# ============ 2. 地理后缀形态学规则（AI-Reader fact_validator 24 条地点规则） ============

# 层级后缀 → tier 分类（AI-Reader TierClassifier 两阶段: 后缀分类 + 多特征精化）
LOCATION_TIER_BY_SUFFIX: Dict[str, str] = {
    "州": "province", "郡": "province", "府": "province", "国": "country",
    "城": "city", "镇": "city", "村": "village", "寨": "village",
    "山": "mountain", "峰": "mountain", "岭": "mountain", "岳": "mountain",
    "谷": "mountain", "崖": "mountain", "岩": "mountain", "坡": "mountain",
    "江": "river", "河": "river", "湖": "lake", "海": "sea", "洋": "sea",
    "岛": "island", "洲": "island", "湾": "island", "港": "city",
    "关": "fortress", "营": "fortress", "堡": "fortress", "寨": "village",
    "寺": "building", "庙": "building", "观": "building", "塔": "building",
    "殿": "building", "阁": "building", "宫": "building", "府邸": "building",
    "宗": "faction", "门": "faction", "派": "faction", "教": "faction",
    "林": "forest", "漠": "desert", "原": "plain", "峡": "canyon",
    "渊": "canyon", "境": "realm", "界": "realm", "域": "realm",
}

# 地点后缀（与 world_incremental_extractor.LOCATION_SUFFIXES 同源, 此处为完整形态学表）
LOCATION_SUFFIXES = frozenset(
    "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
    "峰岭岳崖岩坡江洋湾港堡庙观"
)

# 泛称地点（集合/指代, 非具体地点）
GENERIC_LOCATION_NAMES = frozenset({
    "天下", "人间", "凡间", "仙界", "魔界", "妖界", "人间界", "上界", "下界",
    "大陆", "世界", "四海", "九州", "中原", "边疆", "边关", "城中", "城内",
    "门外", "山外", "村口", "路口", "街头", "巷尾", "远处", "近处", "前方",
})

# ============ 3. 泛称过滤（委托 name_authority 单一来源, v4.1 禁止本模块重复实现） ============
#
# alias_safety_level / is_blocked_name / is_nickname_or_title / pick_canonical
# 均从 name_authority 导入（见文件顶部 import）。本模块不再保留这些函数的
# 独立副本, 避免出现两套"名称决策"逻辑。
#
# is_generic_name 是本模块保留的薄包装, 语义等同于 is_blocked_name: True 时
# 表示该名称为亲属/集合/称谓等泛称, 不可作为 character canonical 名称或实体键。


def is_generic_name(name: str) -> bool:
    """泛称/亲属/称谓判断（用于实体过滤）。

    语义与 name_authority.is_blocked_name 一致（level == 0 即屏蔽）。
    保留此封装为向上兼容, 避免外部调用方散落各处判断逻辑。
    """
    return alias_safety_level(name) == 0


# ============ 4. 地点形态学校验（24 条规则核心） ============

def classify_location_tier(name: str) -> str:
    """按后缀分类地点层级（AI-Reader TierClassifier 后缀分类阶段）。"""
    if not name:
        return "unknown"
    for suffix in sorted(LOCATION_TIER_BY_SUFFIX, key=len, reverse=True):
        if name.endswith(suffix):
            return LOCATION_TIER_BY_SUFFIX[suffix]
    return "unknown"


def is_likely_location(name: str) -> bool:
    """地点形态学判定: 末字为地点后缀, 或含层级后缀。"""
    if not name:
        return False
    if name in GENERIC_LOCATION_NAMES:
        return True
    return name[-1] in LOCATION_SUFFIXES


def validate_entity(entity: Dict[str, Any]) -> Tuple[bool, str]:
    """单条实体业务语义校验。返回 (valid, reason)。"""
    if not isinstance(entity, dict):
        return False, "not_dict"
    name = entity.get("name", "")
    etype = entity.get("type", "")

    if not isinstance(name, str) or not name.strip():
        return False, "empty_name"
    name = name.strip()

    # 枚举校验
    if etype not in ENTITY_TYPES:
        return False, f"invalid_type:{etype}"

    # 泛称过滤（character 泛称/亲属/称谓）
    if etype == "character":
        if is_generic_name(name):
            return False, f"generic_name:{name}"
        if len(name) > 6:
            return False, f"too_long:{name}"

    # 地点形态学: 声明为 location 但完全无地点特征 → 低置信, 但保留（由置信度门禁兜底）
    if etype == "location":
        if name in GENERIC_LOCATION_NAMES:
            return False, f"generic_location:{name}"
        if not is_likely_location(name) and len(name) <= 2:
            return False, f"unlikely_location:{name}"

    # character 名末字为地点后缀 → 类型纠正建议
    if etype == "character" and is_likely_location(name):
        return False, f"should_be_location:{name}"

    return True, "ok"


def validate_relationship(rel: Dict[str, Any]) -> Tuple[bool, str]:
    """单条关系业务语义校验。返回 (valid, reason)。"""
    if not isinstance(rel, dict):
        return False, "not_dict"
    source = rel.get("source", "")
    target = rel.get("target", "")
    predicate = rel.get("predicate", "")
    polarity = rel.get("polarity", "neutral")

    if not isinstance(source, str) or not source.strip():
        return False, "empty_source"
    if not isinstance(target, str) or not target.strip():
        return False, "empty_target"
    if source == target:
        return False, "self_loop"

    # 枚举校验
    if predicate not in RELATION_PREDICATES:
        return False, f"invalid_predicate:{predicate}"
    if polarity not in POLARITIES:
        return False, f"invalid_polarity:{polarity}"

    # 泛称端点过滤
    if is_generic_name(source) or is_generic_name(target):
        return False, "generic_endpoint"

    return True, "ok"


def validate_extraction(
    entities: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """批量校验实体与关系, 返回 (valid_entities, valid_relations, stats)。

    stats 记录被过滤条目的原因分布, 便于审计与调试。
    """
    valid_entities: List[Dict[str, Any]] = []
    valid_relations: List[Dict[str, Any]] = []
    stats: Dict[str, int] = {"entity_rejected": 0, "relation_rejected": 0}

    for ent in entities:
        ok, reason = validate_entity(ent)
        if ok:
            valid_entities.append(ent)
        else:
            stats["entity_rejected"] += 1
            logger.debug("[FactValidator] 拒绝实体 %r: %s", ent.get("name"), reason)

    for rel in relationships:
        ok, reason = validate_relationship(rel)
        if ok:
            valid_relations.append(rel)
        else:
            stats["relation_rejected"] += 1
            logger.debug("[FactValidator] 拒绝关系 %s->%s %s: %s",
                         rel.get("source"), rel.get("target"), rel.get("predicate"), reason)

    return valid_entities, valid_relations, stats
