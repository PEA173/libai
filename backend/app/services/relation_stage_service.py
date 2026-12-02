"""relation_stage_service — 关系阶段聚合服务（阶段 10-4a）。

冻结契约（docs/CHARACTER_RELATION_GRAPH3D_AUDIT.md）：
- 阶段枚举 phase: 'stranger' | 'friend' | 'ally' | 'enemy' | null（无数据时 null）
- 关系阶段链 = 同一对人物 (source_id, target_id) 随章节演变的阶段序列
- 不建新表：聚合层服务计算，数据源 = world_relationships + world_relation_evidence
- 批量 SQL + 内存分组，禁止 N+1

聚合规则（参考 AI-Reader-V2 entity_aggregator 的 RelationChain/Stage）：
1. phase 映射：predicate（relation_utils 归一）+ polarity → phase
   - enemy_of / killed_by / polarity=negative / 分类 hostile → enemy
   - ally_of / spouse_of / leader_of / 分类 family/intimate/hierarchical → ally
   - friend_of / 分类 social → friend
   - 其余（related_to / member_of / 弱中性）→ stranger
2. 连续同 phase 的关系行合并为一个 stage
3. 血亲/恋人锁定：family/intimate 类关系证据 >= 3 章时该对锁定为 ally，
   后续相反 phase 且证据 < 3 章的行被忽略（强敌对证据 >= 3 章仍保留）
4. 振荡修正：phase 序列出现回访（A...A）时合并为最高频 phase 单阶段
5. at_chapter：只保留 valid_from <= at_chapter 且未结束（valid_to 为空或 >= at_chapter）
   的关系行构建阶段链，current_phase = 截至该章的当前阶段
"""

import logging
from typing import Dict, List, Optional, Tuple

from app.core.database import get_standalone_db
from app.services.relation_utils import classify_relation_category, normalize_relation_type

logger = logging.getLogger(__name__)

PHASE_STRANGER = "stranger"
PHASE_FRIEND = "friend"
PHASE_ALLY = "ally"
PHASE_ENEMY = "enemy"

PHASES = (PHASE_STRANGER, PHASE_FRIEND, PHASE_ALLY, PHASE_ENEMY)

# 血亲/恋人锁定：family/intimate 类关系证据 >= 3 章时锁定
_LOCK_EVIDENCE_MIN = 3

# 强敌对 / 强纽带英文谓词（world_relationships.predicate 混用中英文两种风格）
_ENEMY_PREDICATES = frozenset({"enemy_of", "killed_by"})
_ALLY_PREDICATES = frozenset({"ally_of", "spouse_of", "leader_of"})
_FRIEND_PREDICATES = frozenset({"friend_of"})
_WEAK_PREDICATES = frozenset({"related_to", "member_of", "related", ""})
# 英文谓词的 family/intimate 等价（锁定判定用）
_EN_FAMILY_PREDICATES = frozenset({"spouse_of", "parent_of", "child_of", "sibling_of"})


def _category_of_predicate(predicate: str) -> str:
    """谓词 → 6 类分类（兼容英文谓词与中文归一谓词）。"""
    p = (predicate or "").strip().lower()
    if p in _EN_FAMILY_PREDICATES:
        return "family"
    if p in _ALLY_PREDICATES:
        return "social" if p == "ally_of" else "family" if p == "spouse_of" else "hierarchical"
    if p in _ENEMY_PREDICATES:
        return "hostile"
    if p in _WEAK_PREDICATES:
        return "other"
    return classify_relation_category(normalize_relation_type(predicate or ""))


def _phase_for_predicate(predicate: str, polarity: str) -> str:
    """单条关系 → phase（映射规则见模块 docstring）。"""
    p = (predicate or "").strip().lower()
    pol = (polarity or "neutral").strip().lower()
    if p in _ENEMY_PREDICATES or pol == "negative":
        return PHASE_ENEMY
    if p in _ALLY_PREDICATES:
        return PHASE_ALLY
    if p in _FRIEND_PREDICATES:
        return PHASE_FRIEND
    if p in _WEAK_PREDICATES:
        return PHASE_STRANGER
    category = classify_relation_category(normalize_relation_type(predicate or ""))
    if category == "hostile":
        return PHASE_ENEMY
    if category in ("family", "intimate", "hierarchical"):
        return PHASE_ALLY
    if category == "social":
        return PHASE_FRIEND
    return PHASE_STRANGER


def _is_lockable_category(predicate: str) -> bool:
    """是否参与血亲/恋人锁定判定（family/intimate 类）。"""
    return _category_of_predicate(predicate) in ("family", "intimate")


def _row_evidence_count(rid: int, evidence_map: Dict[int, List[int]]) -> int:
    return len(evidence_map.get(rid, []))


def build_stage_chain(
    rels: List[Dict],
    evidence_map: Dict[int, List[int]],
) -> List[Dict]:
    """把同一对实体的关系行聚合为阶段链。

    rels: [{id, predicate, polarity, valid_from_chapter, valid_to_chapter}]
    evidence_map: {relationship_id: [chapter_no, ...]}（章号去重）
    返回: [{phase, from_chapter, to_chapter, relation_ids, relation_types, evidence_count}]
    """
    if not rels:
        return []

    def _from(r):
        v = r.get("valid_from_chapter")
        return v if isinstance(v, int) else 0

    def _to(r):
        v = r.get("valid_to_chapter")
        return v if isinstance(v, int) else None

    ordered = sorted(rels, key=_from)

    # 血亲/恋人锁定：family/intimate 类关系证据 >= 3 章 → 该对锁定为 ally
    locked = any(
        _is_lockable_category(r.get("predicate", ""))
        and _row_evidence_count(r.get("id"), evidence_map) >= _LOCK_EVIDENCE_MIN
        for r in ordered
    )

    # 逐行 phase（锁定后弱相反证据被忽略：非 ally 且证据 < 3 章的行跳过）
    phases: List[Tuple[Dict, str]] = []
    for r in ordered:
        phase = _phase_for_predicate(r.get("predicate", ""), r.get("polarity", ""))
        if locked and phase != PHASE_ALLY and _row_evidence_count(r.get("id"), evidence_map) < _LOCK_EVIDENCE_MIN:
            continue
        phases.append((r, phase))

    if not phases:
        return []

    # 连续同 phase 合并为 stage（evidence_count = 章号去重后的证据章数）
    stages: List[Dict] = []
    for r, phase in phases:
        rid = r.get("id")
        chapters = set(evidence_map.get(rid, []))
        if stages and stages[-1]["phase"] == phase:
            stage = stages[-1]
            stage["relation_ids"].append(rid)
            if r.get("predicate") and r["predicate"] not in stage["relation_types"]:
                stage["relation_types"].append(r["predicate"])
            stage["from_chapter"] = min(stage["from_chapter"] or 0, _from(r))
            if _to(r) is not None:
                stage["to_chapter"] = (
                    _to(r) if stage["to_chapter"] is None else max(stage["to_chapter"], _to(r))
                )
            stage["_chapters"] |= chapters
            stage["evidence_count"] = len(stage["_chapters"])
        else:
            stages.append({
                "phase": phase,
                "from_chapter": _from(r) or None,
                "to_chapter": _to(r),
                "relation_ids": [rid],
                "relation_types": [r["predicate"]] if r.get("predicate") else [],
                "evidence_count": len(chapters),
                "_chapters": chapters,
            })

    # 振荡修正：phase 序列出现回访（A...A，中间隔着别的 phase）→ 合并为最高频单阶段
    seq = [s["phase"] for s in stages]
    seen: Dict[str, int] = {}
    revisit = False
    for i, ph in enumerate(seq):
        if ph in seen and seen[ph] < i - 1:
            revisit = True
            break
        seen.setdefault(ph, i)
    if revisit:
        from collections import Counter
        freq = Counter(seq)
        max_count = max(freq.values())
        top_phase = next(ph for ph in seq if freq[ph] == max_count)  # 平手取序列最前
        merged = {
            "phase": top_phase,
            "from_chapter": stages[0]["from_chapter"],
            "to_chapter": stages[-1]["to_chapter"],
            "relation_ids": [rid for s in stages for rid in s["relation_ids"]],
            "relation_types": sorted({t for s in stages for t in s["relation_types"]}),
            "evidence_count": len({
                ch for s in stages
                for rid in s["relation_ids"]
                for ch in evidence_map.get(rid, [])
            }),
        }
        return [merged]

    for s in stages:
        s.pop("_chapters", None)
    return stages


def current_phase(stages: List[Dict]) -> Optional[str]:
    """阶段链当前阶段（无阶段时 null）。"""
    return stages[-1]["phase"] if stages else None


def _filter_at_chapter(
    rels: List[Dict],
    at_chapter: Optional[int],
) -> List[Dict]:
    """at_chapter 过滤：valid_from <= at_chapter 且未结束（与 get_world_graph 一致）。"""
    if at_chapter is None:
        return rels
    out = []
    for r in rels:
        vf = r.get("valid_from_chapter")
        if vf is not None and vf > at_chapter:
            continue
        vt = r.get("valid_to_chapter")
        if vt is not None and vt < at_chapter:
            continue
        out.append(r)
    return out


async def load_evidence_map(db, rel_ids: List[int]) -> Dict[int, List[int]]:
    """一次 IN 查询读取关系证据章号（批量，禁止逐关系查询）。

    返回: {relationship_id: [chapter_no, ...]}（章号去重排序）
    """
    if not rel_ids:
        return {}
    placeholders = ",".join("?" * len(rel_ids))
    cursor = await db.execute(
        f"SELECT relationship_id, chapter_no FROM world_relation_evidence "
        f"WHERE relationship_id IN ({placeholders})",
        rel_ids,
    )
    rows = await cursor.fetchall()
    evidence_map: Dict[int, List[int]] = {}
    for row in rows:
        rid, ch = row[0], row[1]
        if ch is None:
            continue
        evidence_map.setdefault(rid, []).append(ch)
    for rid in evidence_map:
        evidence_map[rid] = sorted(set(evidence_map[rid]))
    return evidence_map


async def get_relation_stages(
    novel_id: str,
    source_id: int,
    target_id: int,
    at_chapter: Optional[int] = None,
) -> Dict:
    """单对实体的阶段链（DB 版）。

    返回: {stages: [...], current_phase: str|null}
    """
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT id, source_id, target_id, predicate, polarity,
                      valid_from_chapter, valid_to_chapter
               FROM world_relationships
               WHERE novel_id = ? AND status = 'active'
                 AND ((source_id = ? AND target_id = ?) OR (source_id = ? AND target_id = ?))
               ORDER BY COALESCE(valid_from_chapter, 0)""",
            (novel_id, source_id, target_id, target_id, source_id),
        )
        rows = await cursor.fetchall()
        rels = [dict(r) for r in rows]
        if not rels:
            return {"stages": [], "current_phase": None}
        rels = _filter_at_chapter(rels, at_chapter)
        evidence_map = await load_evidence_map(db, [r["id"] for r in rels])
        stages = build_stage_chain(rels, evidence_map)
        return {"stages": stages, "current_phase": current_phase(stages)}
    finally:
        await db.close()


async def compute_phase_map(
    novel_id: str,
    rel_rows: List[Dict],
    at_chapter: Optional[int] = None,
    evidence_map: Optional[Dict[int, List[int]]] = None,
) -> Dict[Tuple[int, int], str]:
    """批量计算多对实体的当前 phase（供 graph 端点）。

    rel_rows: [{id, source_id, target_id, predicate, polarity,
                valid_from_chapter, valid_to_chapter}]
    evidence_map: 可选，由调用方传入时跳过内部证据查询（graph 端点复用同一连接）
    返回: {(min(source,target), max(source,target)): current_phase}
    """
    if not rel_rows:
        return {}
    rels = _filter_at_chapter(rel_rows, at_chapter)
    if not rels:
        return {}
    if evidence_map is None:
        db = await get_standalone_db()
        try:
            evidence_map = await load_evidence_map(db, [r["id"] for r in rels])
        finally:
            await db.close()
    # 内存按无序对分组（一次证据查询后全部在内存计算，无逐关系查询）
    groups: Dict[Tuple[int, int], List[Dict]] = {}
    for r in rels:
        key = (min(r["source_id"], r["target_id"]), max(r["source_id"], r["target_id"]))
        groups.setdefault(key, []).append(r)
    result: Dict[Tuple[int, int], str] = {}
    for key, group in groups.items():
        stages = build_stage_chain(group, evidence_map)
        phase = current_phase(stages)
        if phase is not None:
            result[key] = phase
    return result
