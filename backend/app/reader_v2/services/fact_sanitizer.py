"""ChapterFact 读取层净化（V22.25）。

修复小模型（≤3B Ollama）提取的常见错误，对已入库的旧数据立即生效：

1. **非人物实体从 characters 剔除并重新归类**：店铺/食物/地点/能力名被
   LLM 误识别为角色（如「义盛轩炸鸡」「曹氏猪脚饭」「灵堂」「言灵天赋」）。
   判定为"明显非人"后才剔除：名称命中非人后缀 **且** 无外貌描写 **且**
   未参与任何 relationships（独立对话/行为/关系的角色保留，避免误杀
   江父/江母这类无外貌但有关系的真实角色）。
2. **顶层 locations 回填**：小模型常把地点只填进 characters[].locations_in_chapter
   而顶层 locations 为空 → 地图/时间线/百科地点全部缺失。此处去重回填。
3. **亲属称谓别名剥离**：new_aliases 中的「江父/江母/韩叔」等亲属称谓
   不是本人别名（称谓指向另一人），从别名词典移除。
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# 场所/店铺类强信号后缀（误识别为角色的高频来源 → 归入 locations）
_PLACE_SUFFIXES = (
    "店", "饭", "铺", "摊", "庄", "馆", "楼", "斋", "行", "坊", "阁",
    "炸鸡", "烧烤", "火锅", "奶茶", "咖啡", "小吃",
)
# 产品/食物类强信号后缀（→ 归入 new_concepts）
_PRODUCT_SUFFIXES = (
    "乳", "奶", "茶", "糕", "糖", "饼", "汤", "汁",
)
# 能力/功法/概念类强信号后缀
_CONCEPT_SUFFIXES = (
    "天赋", "守护", "功法", "秘术", "神通", "法术", "武技", "心法",
    "结界", "封印", "阵法", "引渡",
)
# 明确是地点的常见名词（出现在角色列表里基本是误识别）
_LOCATION_WORDS = {
    "灵堂", "祠堂", "大殿", "后山", "城门", "校场", "集市", "街道",
    "厨房", "客厅", "卧室", "院子", "凉皮店", "炸鸡店",
}

# 亲属称谓别名模式：X父/X母/X爸/X妈/韩叔/二叔/三婶/大伯/小姨…（1-2 字前缀 + 称谓）
_KINSHIP_ALIAS_RE = re.compile(
    r"^[\u4e00-\u9fa5]{1,2}(父|母|爸|妈|叔|伯|婶|姨|舅|姑|爷|奶|兄|弟|姐|妹)$"
)


def _is_non_person_character(name: str, char: dict, relation_names: set[str]) -> bool:
    """判定 characters 条目是否为被误识别为非人物实体的非人实体。"""
    if not name:
        return False
    # 参与过关系（作为关系两端之一）→ 视为真实角色，绝不剔除
    if name in relation_names:
        return False
    # 有明显外貌/能力描写 → 更像真实角色，保留
    if char.get("appearance") or char.get("abilities_gained"):
        return False
    if name in _LOCATION_WORDS:
        return True
    if name.endswith(_CONCEPT_SUFFIXES):
        return True
    if name.endswith(_PRODUCT_SUFFIXES) and len(name) >= 2:
        return True
    if name.endswith(_PLACE_SUFFIXES) and len(name) >= 2:
        return True
    return False


def sanitize_fact(fact: dict[str, Any]) -> dict[str, Any]:
    """净化单章 fact（原地修改并返回，兼容 dict 输入）。"""
    if not isinstance(fact, dict):
        return fact

    characters = fact.get("characters") or []
    relationships = fact.get("relationships") or []
    locations = fact.get("locations") or []

    relation_names: set[str] = set()
    for rel in relationships:
        if isinstance(rel, dict):
            s = rel.get("source") or rel.get("person_a") or ""
            t = rel.get("target") or rel.get("person_b") or ""
            if s:
                relation_names.add(s)
            if t:
                relation_names.add(t)

    # ── 1. 非人物实体从 characters 剔除（场所/产品 → locations，能力 → concepts）──
    kept: list[dict] = []
    shop_names: list[str] = []
    concept_names: list[str] = []
    for char in characters:
        if not isinstance(char, dict):
            kept.append(char)
            continue
        name = char.get("name") or ""
        if _is_non_person_character(name, char, relation_names):
            if name.endswith(_CONCEPT_SUFFIXES) or name.endswith(_PRODUCT_SUFFIXES):
                concept_names.append(name)
            else:
                shop_names.append(name)
            logger.debug(f"[FactSanitizer] 剔除误识别角色: {name}")
            continue
        # 亲属称谓别名剥离：江父/江母/韩叔 不是本人别名
        aliases = char.get("new_aliases") or []
        if aliases:
            cleaned = [a for a in aliases if not _KINSHIP_ALIAS_RE.match(a)]
            if len(cleaned) != len(aliases):
                char["new_aliases"] = cleaned
        kept.append(char)
    fact["characters"] = kept

    # 被剔除的场所名 → 补入顶层 locations（至少让地图/百科地点不缺失）
    if shop_names:
        existing = {loc.get("name") for loc in locations if isinstance(loc, dict)}
        for sname in shop_names:
            if sname not in existing:
                locations.append({
                    "name": sname,
                    "type": "建筑",
                    "parent": None,
                    "role": "setting",
                })
                existing.add(sname)

    # 被剔除的产品/能力名 → 补入 new_concepts（不丢失信息）
    if concept_names:
        concepts = fact.get("new_concepts") or []
        existing_c = {c.get("name") for c in concepts if isinstance(c, dict)}
        for cname in concept_names:
            if cname not in existing_c:
                concepts.append({
                    "name": cname,
                    "category": "功法",
                    "definition": "",
                })
                existing_c.add(cname)
        fact["new_concepts"] = concepts

    # ── 2. 顶层 locations 回填：characters[].locations_in_chapter 去重合并 ──
    existing = {loc.get("name") for loc in locations if isinstance(loc, dict)}
    added = False
    for char in characters:
        if not isinstance(char, dict):
            continue
        for loc_name in (char.get("locations_in_chapter") or []):
            if loc_name and loc_name not in existing:
                locations.append({
                    "name": loc_name,
                    "type": "地点",
                    "parent": None,
                    "role": "setting",
                })
                existing.add(loc_name)
                added = True
    if added:
        logger.debug(f"[FactSanitizer] locations 回填 {len(locations)} 条")

    fact["locations"] = locations
    return fact
