"""conflict_detector — 设定一致性冲突检测 (v4.1 #24 ADAPT 移植).

来源: AI-Reader-V2 backend/src/services/conflict_detector.py
缝合决策: 【ADAPT】(P2) — 保留 6 种纯规则检测器 (能力/关系/地点/死亡/方向/距离,
全部无 LLM 依赖), 数据源适配为梨最好食 world_change_proposals (逐章 SER 结果)。

职责边界 (只处理事实级冲突, 不构成双系统):
- 本模块: 基于逐章 SER 事实 (world_change_proposals.payload_json) 做事实级检查
  (能力回退 / 敌对↔亲属翻转 / 地点上级不一致 / 死亡连续性 / 方向矛盾 / 距离矛盾)。
  (DB 级 world_relationships 冲突检查曾由 world_conflict_checker 承担, 该产品层已删除)

入口:
- detect_conflicts_from_facts(parsed, alias_map): 纯函数, 直接喂事实 dict。
- detect_conflicts(novel_id, ...): 从 world_change_proposals 加载事实并检测。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


@dataclass
class Conflict:
    """一个检测到的冲突/不一致。"""

    type: str  # "ability" | "relation" | "location" | "death" | "direction" | "distance"
    severity: str  # "严重" | "一般" | "提示"
    description: str
    chapters: list[int]
    entity: str  # 主要涉及实体
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "severity": self.severity,
            "description": self.description,
            "chapters": self.chapters,
            "entity": self.entity,
            "details": self.details,
        }


def detect_conflicts_from_facts(
    parsed: list[tuple[int, dict]],
    alias_map: dict[str, str] | None = None,
) -> list[dict]:
    """对逐章事实运行全部冲突检测规则并返回排序后的冲突列表 (纯函数)。

    Args:
        parsed: [(chapter_id, fact_dict), ...]。fact_dict 支持 AI-Reader 事实格式:
            characters / relationships / locations / org_events / spatial_relationships。
        alias_map: alias -> canonical 映射 (可选)。

    Returns:
        按严重度排序的冲突 dict 列表。
    """
    if not parsed:
        return []
    alias_map = alias_map or {}

    conflicts: list[Conflict] = []
    conflicts.extend(_detect_ability_conflicts(parsed, alias_map))
    conflicts.extend(_detect_relation_conflicts(parsed, alias_map))
    conflicts.extend(_detect_location_conflicts(parsed))
    conflicts.extend(_detect_death_continuity(parsed, alias_map))
    conflicts.extend(_detect_direction_conflicts(parsed, alias_map))
    conflicts.extend(_detect_distance_conflicts(parsed, alias_map))

    # 按严重度排序
    severity_order = {"严重": 0, "一般": 1, "提示": 2}
    conflicts.sort(key=lambda c: (severity_order.get(c.severity, 3), c.chapters[0] if c.chapters else 0))

    return [c.to_dict() for c in conflicts]


async def detect_conflicts(
    novel_id: str,
    chapter_start: int | None = None,
    chapter_end: int | None = None,
) -> list[dict]:
    """从 world_change_proposals 加载逐章事实并检测冲突。

    Args:
        novel_id: 小说 ID。
        chapter_start / chapter_end: 章节范围过滤 (可选)。

    Returns:
        按严重度排序的冲突 dict 列表。
    """
    parsed = await _load_facts_from_db(novel_id, chapter_start, chapter_end)
    if not parsed:
        return []
    alias_map = await _build_alias_map(novel_id)
    return detect_conflicts_from_facts(parsed, alias_map)


def _resolve(name: str, alias_map: dict[str, str]) -> str:
    """将别名解析为 canonical 名称。"""
    return alias_map.get(name, name) if alias_map else name


# ── 能力冲突检测 ────────────────────


def _detect_ability_conflicts(
    parsed: list[tuple[int, dict]], alias_map: dict[str, str]
) -> list[Conflict]:
    """检测能力相关不一致。

    规则:
    - 同一维度能力从 X 变为 Y 又回到 X (回退)
    """
    conflicts: list[Conflict] = []

    # 每个角色的能力时间线: {canonical_name: {dimension: [(chapter, name, desc)]}}
    ability_timeline: dict[str, dict[str, list[tuple[int, str, str]]]] = {}

    for ch_id, fact in parsed:
        for char in fact.get("characters", []):
            cname = _resolve(char.get("name", ""), alias_map)
            if not cname:
                continue

            for ab in char.get("abilities_gained", []):
                dim = ab.get("dimension", "")
                name = ab.get("name", "")
                desc = ab.get("description", "")
                if not dim or not name:
                    continue

                if cname not in ability_timeline:
                    ability_timeline[cname] = {}
                if dim not in ability_timeline[cname]:
                    ability_timeline[cname][dim] = []
                ability_timeline[cname][dim].append((ch_id, name, desc))

    # 检查维度回退 (A → B → A 模式)
    for cname, dims in ability_timeline.items():
        for dim, timeline in dims.items():
            if len(timeline) < 3:
                continue
            for i in range(2, len(timeline)):
                _, name_prev, _ = timeline[i - 1]
                _, name_curr, _ = timeline[i]
                # 检查当前是否匹配更早条目 (回退)
                for j in range(i - 2, -1, -1):
                    ch_early, name_early, _ = timeline[j]
                    if name_curr == name_early and name_prev != name_curr:
                        conflicts.append(Conflict(
                            type="ability",
                            severity="一般",
                            description=(
                                f"{cname} 的{dim}从「{name_early}」(第{ch_early}章)"
                                f"变为「{name_prev}」(第{timeline[i-1][0]}章)"
                                f"又回到「{name_curr}」(第{timeline[i][0]}章)，疑似回退"
                            ),
                            chapters=[ch_early, timeline[i - 1][0], timeline[i][0]],
                            entity=cname,
                            details={"dimension": dim, "values": [name_early, name_prev, name_curr]},
                        ))
                        break

    return conflicts


# ── 关系冲突检测 ───────────────


def _detect_relation_conflicts(
    parsed: list[tuple[int, dict]], alias_map: dict[str, str]
) -> list[Conflict]:
    """检测关系逻辑冲突。

    规则:
    - 敌对 → 亲属转变 (可疑)
    - 关系类型反复 (A→B→A 模式)
    """
    conflicts: list[Conflict] = []

    # 关系时间线: {(person_a, person_b): [(chapter, type, evidence)]}
    relation_timeline: dict[tuple[str, str], list[tuple[int, str, str]]] = {}

    for ch_id, fact in parsed:
        for rel in fact.get("relationships", []):
            pa = _resolve(rel.get("person_a", ""), alias_map)
            pb = _resolve(rel.get("person_b", ""), alias_map)
            rtype = rel.get("relation_type", "")
            evidence = rel.get("evidence", "")
            if not pa or not pb or not rtype:
                continue

            key = (min(pa, pb), max(pa, pb))
            if key not in relation_timeline:
                relation_timeline[key] = []
            relation_timeline[key].append((ch_id, rtype, evidence))

    _HOSTILE = {"敌对", "仇人", "对手", "仇敌"}
    _FAMILY = {"亲属", "父子", "母子", "兄弟", "姐妹", "夫妻", "父女", "母女"}

    for (pa, pb), timeline in relation_timeline.items():
        if len(timeline) < 2:
            continue

        # 敌对 ↔ 亲属翻转
        for i in range(1, len(timeline)):
            ch_prev, type_prev, _ = timeline[i - 1]
            ch_curr, type_curr, _ = timeline[i]

            prev_hostile = any(h in type_prev for h in _HOSTILE)
            curr_family = any(f in type_curr for f in _FAMILY)
            prev_family = any(f in type_prev for f in _FAMILY)
            curr_hostile = any(h in type_curr for h in _HOSTILE)

            if prev_hostile and curr_family:
                conflicts.append(Conflict(
                    type="relation",
                    severity="一般",
                    description=(
                        f"{pa}与{pb}的关系从「{type_prev}」(第{ch_prev}章)"
                        f"变为「{type_curr}」(第{ch_curr}章)，敌对→亲属转变异常"
                    ),
                    chapters=[ch_prev, ch_curr],
                    entity=pa,
                    details={"other": pb, "from": type_prev, "to": type_curr},
                ))
            elif prev_family and curr_hostile:
                conflicts.append(Conflict(
                    type="relation",
                    severity="提示",
                    description=(
                        f"{pa}与{pb}的关系从「{type_prev}」(第{ch_prev}章)"
                        f"变为「{type_curr}」(第{ch_curr}章)，亲属→敌对（可能是叛变剧情）"
                    ),
                    chapters=[ch_prev, ch_curr],
                    entity=pa,
                    details={"other": pb, "from": type_prev, "to": type_curr},
                ))

        # 反复检测 (A→B→A)
        if len(timeline) >= 3:
            for i in range(2, len(timeline)):
                _, t0, _ = timeline[i - 2]
                _, t1, _ = timeline[i - 1]
                _, t2, _ = timeline[i]
                if t0 == t2 and t1 != t0:
                    conflicts.append(Conflict(
                        type="relation",
                        severity="提示",
                        description=(
                            f"{pa}与{pb}的关系反复：「{t0}」→「{t1}」→「{t2}」"
                            f"(第{timeline[i-2][0]}/{timeline[i-1][0]}/{timeline[i][0]}章)"
                        ),
                        chapters=[timeline[i - 2][0], timeline[i - 1][0], timeline[i][0]],
                        entity=pa,
                        details={"other": pb, "pattern": [t0, t1, t2]},
                    ))

    return conflicts


# ── 地点层级冲突检测 ─────────


# 同音/泛称易混淆地点名 (夹道/后门 等通用建筑词), 不同上级属正常
_HOMONYM_PRONE_SUFFIXES = ("夹道", "后门", "前门", "侧门", "正门", "东厢", "西厢", "后院", "前院")


def _is_homonym_prone(name: str) -> bool:
    """判断地点名是否易混淆 (通用建筑词, 不同上级属正常)。"""
    return any(name.endswith(s) for s in _HOMONYM_PRONE_SUFFIXES)


# 少数派上级至少出现的最小章节数, 低于此数视为 LLM 抽取噪音
_MIN_MINORITY_CHAPTERS = 2


def _detect_location_conflicts(parsed: list[tuple[int, dict]]) -> list[Conflict]:
    """检测地点层级不一致。

    规则:
    - 同一地点在不同章节有不同上级
    - 跳过易混淆地点名 (夹道/后门 等通用建筑词)
    - 少数派上级需在 >= 2 章出现
    """
    conflicts: list[Conflict] = []

    # 上级指派时间线: {location: [(chapter, parent)]}
    parent_timeline: dict[str, list[tuple[int, str]]] = {}

    for ch_id, fact in parsed:
        for loc in fact.get("locations", []):
            name = loc.get("name", "")
            parent = loc.get("parent")
            if not name or not parent:
                continue

            if name not in parent_timeline:
                parent_timeline[name] = []
            parent_timeline[name].append((ch_id, parent))

    for loc_name, assignments in parent_timeline.items():
        parents = set(p for _, p in assignments)
        if len(parents) <= 1:
            continue

        # 跳过通用建筑词 — 不同上级属正常
        if _is_homonym_prone(loc_name):
            continue

        # 多个不同上级
        parent_chapters: dict[str, list[int]] = {}
        for ch, p in assignments:
            if p not in parent_chapters:
                parent_chapters[p] = []
            parent_chapters[p].append(ch)

        sorted_parents = sorted(parent_chapters.items(), key=lambda x: len(x[1]), reverse=True)
        majority_parent = sorted_parents[0][0]

        for parent, chapters in sorted_parents[1:]:
            # 跳过仅出现 1 章的少数派 (大概率噪音)
            if len(chapters) < _MIN_MINORITY_CHAPTERS:
                continue
            conflicts.append(Conflict(
                type="location",
                severity="一般",
                description=(
                    f"地点「{loc_name}」的上级不一致："
                    f"多数章节为「{majority_parent}」，但第{'/'.join(str(c) for c in chapters[:3])}章为「{parent}」"
                ),
                chapters=chapters[:3],
                entity=loc_name,
                details={
                    "majority_parent": majority_parent,
                    "conflict_parent": parent,
                },
            ))

    return conflicts


# ── 死亡连续性检测 ────────────────────


def _detect_death_continuity(
    parsed: list[tuple[int, dict]], alias_map: dict[str, str]
) -> list[Conflict]:
    """检测死亡后又出现的角色。

    规则:
    - 角色有 '阵亡' org_event, 但作为参与者出现在后续事件
    - 角色被提及死亡但在后续章节行动
    """
    conflicts: list[Conflict] = []

    # 死亡事件追踪
    death_chapter: dict[str, int] = {}  # canonical_name → 死亡章节

    for ch_id, fact in parsed:
        for org_ev in fact.get("org_events", []):
            member = org_ev.get("member", "")
            action = org_ev.get("action", "")
            if member and action == "阵亡":
                cname = _resolve(member, alias_map)
                if cname and cname not in death_chapter:
                    death_chapter[cname] = ch_id

    if not death_chapter:
        return conflicts

    # 检查死亡后出现
    for ch_id, fact in parsed:
        for char in fact.get("characters", []):
            cname = _resolve(char.get("name", ""), alias_map)
            if cname in death_chapter and ch_id > death_chapter[cname]:
                conflicts.append(Conflict(
                    type="death",
                    severity="严重",
                    description=(
                        f"角色「{cname}」在第{death_chapter[cname]}章阵亡，"
                        f"但在第{ch_id}章再次出现"
                    ),
                    chapters=[death_chapter[cname], ch_id],
                    entity=cname,
                    details={"death_chapter": death_chapter[cname], "reappear_chapter": ch_id},
                ))
                # 每个角色只报一次
                del death_chapter[cname]
                break

    return conflicts


# ── 方向冲突检测 ─────────────────


# 相反方向对 — 若 source→target 在第5章为 north_of 而在第20章为 south_of, 即矛盾
_OPPOSITE_DIRECTIONS: dict[str, str] = {
    "north_of": "south_of",
    "south_of": "north_of",
    "east_of": "west_of",
    "west_of": "east_of",
    "northeast_of": "southwest_of",
    "southwest_of": "northeast_of",
    "northwest_of": "southeast_of",
    "southeast_of": "northwest_of",
}

_DIR_LABEL: dict[str, str] = {
    "north_of": "北方", "south_of": "南方",
    "east_of": "东方", "west_of": "西方",
    "northeast_of": "东北方", "northwest_of": "西北方",
    "southeast_of": "东南方", "southwest_of": "西南方",
}


def _detect_direction_conflicts(
    parsed: list[tuple[int, dict]], alias_map: dict[str, str]
) -> list[Conflict]:
    """检测同一地点对的矛盾空间方向声明。

    当章节 A 说 "X 在 Y 北边" 而章节 B 说 "X 在 Y 南边" (或反向对声明相反方向) 时触发。
    """
    conflicts: list[Conflict] = []

    # {(canonical_source, canonical_target): [(chapter, direction_value)]}
    pair_directions: dict[tuple[str, str], list[tuple[int, str]]] = {}

    for ch_id, fact in parsed:
        for sr in fact.get("spatial_relationships", []):
            if sr.get("relation_type") != "direction":
                continue
            src = _resolve(sr.get("source", ""), alias_map)
            tgt = _resolve(sr.get("target", ""), alias_map)
            value = sr.get("value", "")
            if not src or not tgt or not value:
                continue

            # 归一化配对顺序: 始终存 (min, max) 并调整方向
            if src > tgt:
                src, tgt = tgt, src
                value = _OPPOSITE_DIRECTIONS.get(value, value)

            key = (src, tgt)
            if key not in pair_directions:
                pair_directions[key] = []
            pair_directions[key].append((ch_id, value))

    for (src, tgt), records in pair_directions.items():
        if len(records) < 2:
            continue

        # 按方向值分组
        dir_chapters: dict[str, list[int]] = {}
        for ch, d in records:
            if d not in dir_chapters:
                dir_chapters[d] = []
            dir_chapters[d].append(ch)

        if len(dir_chapters) <= 1:
            continue

        # 检查相反方向对
        reported: set[tuple[str, str]] = set()
        for d1, chs1 in dir_chapters.items():
            opposite = _OPPOSITE_DIRECTIONS.get(d1)
            if opposite and opposite in dir_chapters and (d1, opposite) not in reported:
                reported.add((d1, opposite))
                reported.add((opposite, d1))
                chs2 = dir_chapters[opposite]
                label1 = _DIR_LABEL.get(d1, d1)
                label2 = _DIR_LABEL.get(opposite, opposite)
                conflicts.append(Conflict(
                    type="direction",
                    severity="一般",
                    description=(
                        f"「{src}」相对「{tgt}」的方向矛盾："
                        f"第{'/'.join(str(c) for c in chs1[:3])}章为{label1}，"
                        f"第{'/'.join(str(c) for c in chs2[:3])}章为{label2}"
                    ),
                    chapters=sorted(set(chs1[:2] + chs2[:2])),
                    entity=src,
                    details={
                        "other": tgt,
                        "direction_a": d1,
                        "direction_b": opposite,
                        "chapters_a": chs1[:3],
                        "chapters_b": chs2[:3],
                    },
                ))

    return conflicts


# ── 距离冲突检测 ──────────────────


# 距离类序数刻度
_DISTANCE_ORDINAL: dict[str, int] = {
    "near": 0,
    "medium": 1,
    "far": 2,
    "very_far": 3,
}

_DC_LABEL: dict[str, str] = {"near": "近", "medium": "中等", "far": "远", "very_far": "极远"}

# 报告冲突的最小序数差 (2 = "near" vs "far" 或更糟)
_MIN_DISTANCE_GAP = 2


def _detect_distance_conflicts(
    parsed: list[tuple[int, dict]], alias_map: dict[str, str]
) -> list[Conflict]:
    """检测同一地点对的矛盾距离声明。

    当 distance_class 相差 >= 2 个序数级 (如 "near" vs "far", 或 "near" vs "very_far") 时触发。
    单级变化 ("near" → "medium") 视为叙事变化或测量不精确, 容忍。
    """
    conflicts: list[Conflict] = []

    # {(canonical_a, canonical_b): [(chapter, distance_class)]}
    pair_distances: dict[tuple[str, str], list[tuple[int, str]]] = {}

    for ch_id, fact in parsed:
        for sr in fact.get("spatial_relationships", []):
            if sr.get("relation_type") != "distance":
                continue
            src = _resolve(sr.get("source", ""), alias_map)
            tgt = _resolve(sr.get("target", ""), alias_map)
            dc = sr.get("distance_class") or ""
            if not src or not tgt or dc not in _DISTANCE_ORDINAL:
                continue

            # 归一化配对顺序
            key = (min(src, tgt), max(src, tgt))
            if key not in pair_distances:
                pair_distances[key] = []
            pair_distances[key].append((ch_id, dc))

    for (loc_a, loc_b), records in pair_distances.items():
        if len(records) < 2:
            continue

        # 按 distance_class 分组
        dc_chapters: dict[str, list[int]] = {}
        for ch, dc in records:
            if dc not in dc_chapters:
                dc_chapters[dc] = []
            dc_chapters[dc].append(ch)

        if len(dc_chapters) <= 1:
            continue

        # 找序数差显著的类对
        classes = list(dc_chapters.keys())
        reported: set[tuple[str, str]] = set()
        for i, c1 in enumerate(classes):
            for c2 in classes[i + 1:]:
                gap = abs(_DISTANCE_ORDINAL[c1] - _DISTANCE_ORDINAL[c2])
                if gap < _MIN_DISTANCE_GAP:
                    continue
                pair_key = (min(c1, c2), max(c1, c2))
                if pair_key in reported:
                    continue
                reported.add(pair_key)

                chs1 = dc_chapters[c1]
                chs2 = dc_chapters[c2]
                label1 = _DC_LABEL.get(c1, c1)
                label2 = _DC_LABEL.get(c2, c2)
                severity = "一般" if gap >= 3 else "提示"
                conflicts.append(Conflict(
                    type="distance",
                    severity=severity,
                    description=(
                        f"「{loc_a}」与「{loc_b}」的距离矛盾："
                        f"第{'/'.join(str(c) for c in chs1[:3])}章为{label1}，"
                        f"第{'/'.join(str(c) for c in chs2[:3])}章为{label2}"
                    ),
                    chapters=sorted(set(chs1[:2] + chs2[:2])),
                    entity=loc_a,
                    details={
                        "other": loc_b,
                        "distance_a": c1,
                        "distance_b": c2,
                        "gap": gap,
                    },
                ))

    return conflicts


# ── 梨最好食数据适配 ──────────────────


async def _load_facts_from_db(
    novel_id: str,
    chapter_start: int | None = None,
    chapter_end: int | None = None,
) -> list[tuple[int, dict]]:
    """从 world_change_proposals 加载逐章 SER 事实并归一化为 AI-Reader 事实格式。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT chapter_id, proposal_type, payload_json FROM world_change_proposals "
            "WHERE novel_id = ? AND status != 'rejected' ORDER BY chapter_id",
            (novel_id,),
        )
        rows = await cursor.fetchall()
    finally:
        await db.close()

    # 按章节分组
    facts_by_chapter: dict[int, dict] = {}
    for chapter_id, ptype, payload_json in rows:
        if chapter_id is None:
            continue
        if chapter_start and chapter_id < chapter_start:
            continue
        if chapter_end and chapter_id > chapter_end:
            continue
        try:
            payload = json.loads(payload_json) if isinstance(payload_json, str) else payload_json
        except (json.JSONDecodeError, TypeError):
            continue
        fact = facts_by_chapter.setdefault(chapter_id, {})
        # SER payload 可同时含 entities + relationships, 无论 proposal_type 均合并
        if ptype in ("entities", "relationships"):
            if payload.get("entities"):
                fact.setdefault("entities", []).extend(payload.get("entities", []))
            if payload.get("relationships"):
                fact.setdefault("relationships", []).extend(payload.get("relationships", []))

    parsed: list[tuple[int, dict]] = []
    for ch_id in sorted(facts_by_chapter):
        normalized = _normalize_fact(facts_by_chapter[ch_id])
        if normalized:
            parsed.append((ch_id, normalized))
    return parsed


def _normalize_fact(payload: dict) -> dict:
    """将梨最好食 SER payload (entities/relationships) 归一化为 AI-Reader 事实格式。

    映射:
    - entities[type=character] → characters[{name}]
    - entities[type=location]  → locations[{name, parent}] (parent 由 located_in/contains 推导)
    - relationships            → relationships[{person_a, person_b, relation_type, evidence}]
    - 方向/距离谓词             → spatial_relationships (梨最好食当前不产出, 保留映射)
    """
    fact: dict = {}
    entities = payload.get("entities") or []
    relationships = payload.get("relationships") or []

    chars = [{"name": e.get("name", "")} for e in entities if e.get("type") == "character" and e.get("name")]
    if chars:
        fact["characters"] = chars

    locs = [{"name": e.get("name", "")} for e in entities if e.get("type") == "location" and e.get("name")]

    rels: list[dict] = []
    spatial: list[dict] = []
    # 地点上级推导: located_in (src 位于 tgt) / contains (tgt 包含于 src)
    loc_parents: dict[str, str] = {}
    for rel in relationships:
        src = rel.get("source", "")
        tgt = rel.get("target", "")
        pred = rel.get("predicate", "") or rel.get("label", "")
        if not src or not tgt or not pred:
            continue
        evidence = rel.get("evidence") or {}
        quote = evidence.get("quote", "") if isinstance(evidence, dict) else ""
        rels.append({
            "person_a": src,
            "person_b": tgt,
            "relation_type": pred,
            "evidence": quote,
        })
        if pred in _OPPOSITE_DIRECTIONS:
            spatial.append({"relation_type": "direction", "source": src, "target": tgt, "value": pred})
        elif pred in _DISTANCE_ORDINAL:
            spatial.append({"relation_type": "distance", "source": src, "target": tgt, "distance_class": pred})
        elif pred == "located_in":
            loc_parents[src] = tgt
        elif pred == "contains":
            loc_parents[tgt] = src

    for loc in locs:
        name = loc["name"]
        if name in loc_parents:
            loc["parent"] = loc_parents[name]

    if rels:
        fact["relationships"] = rels
    if spatial:
        fact["spatial_relationships"] = spatial
    if locs:
        fact["locations"] = locs

    return fact


async def _build_alias_map(novel_id: str) -> dict[str, str]:
    """从 world_entities 构建 alias -> canonical 映射 (复用已移植的 alias_resolver)。"""
    from app.services.alias_resolver import AliasSource, build_alias_map

    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT name, aliases, entity_type FROM world_entities WHERE novel_id = ?",
            (novel_id,),
        )
        rows = await cursor.fetchall()
    finally:
        await db.close()

    sources: list[AliasSource] = []
    for name, aliases_json, entity_type in rows:
        if not name:
            continue
        try:
            aliases = json.loads(aliases_json) if isinstance(aliases_json, str) else (aliases_json or [])
        except (json.JSONDecodeError, TypeError):
            aliases = []
        sources.append(AliasSource(name=name, aliases=list(aliases), entity_type=entity_type or "character"))

    return build_alias_map(sources)
