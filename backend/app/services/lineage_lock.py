"""
血缘锁定 + 频次投票（v4.1 #21 P1 缝合）

来源: AI-Reader-V2 backend/src/services/entity_aggregator.py L275-341
（血缘锁定 + 频次投票, 解决"兄妹 vs 恋人"类关系类型冲突; 血缘需 ≥3 章证据）

职责（单一职责）:
- 对同一实体对 (A, B) 跨章节收集关系类型投票
- 血缘锁定: 血缘类关系（family）若 ≥3 章证据, 锁定该类型, 非血缘类型不得覆盖
- 频次投票: 无血缘锁定时, 最高频关系类型胜出
- 输出: 每对实体的最终关系类型 + 是否被血缘锁定

与现有链路关系:
- 在 SER 提取（world_incremental_extractor / world_fast_extractor）聚合阶段调用
- 输入: 已合并的实体对关系列表（含 chapter 信息）
- 输出: 关系类型冲突消解后的关系列表
"""
import logging
from collections import Counter, defaultdict
from typing import Any, Dict, List, Tuple

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

# ============ 血缘类关系（family） ============

# 血缘关系谓词（family 类, 触发血缘锁定）
BLOOD_RELATIONS = frozenset({
    "parent_of", "child_of", "sibling_of",
})

# 非血缘关系谓词（与血缘冲突时, 若无足够证据则被血缘锁定压制）
NON_BLOOD_RELATIONS = frozenset({
    "spouse_of", "mentor_of", "disciple_of", "enemy_of",
    "ally_of", "leader_of", "member_of", "related_to",
})

# 血缘锁定所需最少章节证据数（AI-Reader entity_aggregator: 血缘需 ≥3 章证据）
LINEAGE_LOCK_MIN_CHAPTERS = 3

# 关系类型冲突对（同一实体对, 这些类型互斥, 需投票/锁定裁决）
CONFLICTING_PAIRS: List[Tuple[str, str]] = [
    ("parent_of", "spouse_of"),
    ("child_of", "spouse_of"),
    ("sibling_of", "spouse_of"),
    ("parent_of", "mentor_of"),
    ("child_of", "disciple_of"),
    ("sibling_of", "enemy_of"),
    ("parent_of", "enemy_of"),
    ("child_of", "enemy_of"),
]


def _is_conflicting(a: str, b: str) -> bool:
    """判断两个关系类型是否冲突（互斥）。"""
    if a == b:
        return False
    if a in BLOOD_RELATIONS and b in BLOOD_RELATIONS:
        return False  # 血缘内部不冲突（父子/兄弟可并存）
    # 非血缘内部（师徒/盟友/敌对...）在同一实体对上仍视为互斥:
    # 同一对 A-B 不能既为师徒又为敌人或盟友——这是 AI-Reader 频次投票的核心场景.
    for x, y in CONFLICTING_PAIRS:
        if (a == x and b == y) or (a == y and b == x):
            return True
    # v4.1 #21: 非血缘冲突对的显式扩展（不止 CONFLICTING_PAIRS 列出的那 8 对）.
    # 任意两个不同非血缘类型若远离互斥语义表, 也视为冲突——同一对 A-B 的关系
    # 谓词唯一, 不应并存两种类型.
    if a in NON_BLOOD_RELATIONS and b in NON_BLOOD_RELATIONS:
        return True
    if a in NON_BLOOD_RELATIONS and b in BLOOD_RELATIONS:
        return True
    if a in BLOOD_RELATIONS and b in NON_BLOOD_RELATIONS:
        return True
    return False


def resolve_relationship_types(
    relations: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """对同一实体对的关系类型冲突做血缘锁定 + 频次投票。

    输入: 关系列表, 每条含 source/target/predicate/valid_from_chapter（或 chapter_no）
    输出: (消解后的关系列表, 统计信息)

    规则:
    1. 按 (source, target) 分组收集所有关系类型 + 章节证据
    2. 若某对存在冲突类型:
       - 血缘类型 ≥3 章证据 → 血缘锁定, 保留血缘类型, 丢弃冲突的非血缘类型
       - 否则 → 频次投票, 保留最高频类型
    3. 无冲突的对原样保留
    """
    if not relations:
        return relations, {"pairs": 0, "locked": 0, "voted": 0}

    # 归一化: 无向对 key（A-B 与 B-A 视为同一对）
    pair_groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for rel in relations:
        src = rel.get("source", "")
        tgt = rel.get("target", "")
        if not src or not tgt or src == tgt:
            continue
        key = tuple(sorted([src, tgt]))
        pair_groups[key].append(rel)

    stats = {"pairs": len(pair_groups), "locked": 0, "voted": 0, "dropped": 0}
    resolved: List[Dict[str, Any]] = []

    for (a, b), rels in pair_groups.items():
        # 收集类型投票 + 章节证据
        type_votes: Counter = Counter()
        type_chapters: Dict[str, set] = defaultdict(set)
        for rel in rels:
            pred = rel.get("predicate", "related_to")
            type_votes[pred] += 1
            ch = rel.get("valid_from_chapter") or rel.get("chapter_no")
            if ch is not None:
                type_chapters[pred].add(ch)

        # 检测冲突
        types = list(type_votes.keys())
        has_conflict = any(
            _is_conflicting(types[i], types[j])
            for i in range(len(types)) for j in range(i + 1, len(types))
        )

        if not has_conflict:
            resolved.extend(rels)
            continue

        # 冲突裁决
        blood_types = [t for t in types if t in BLOOD_RELATIONS]
        if blood_types:
            # 血缘锁定: 血缘类型 ≥3 章证据 → 锁定
            best_blood = max(blood_types, key=lambda t: (len(type_chapters[t]), type_votes[t]))
            if len(type_chapters[best_blood]) >= LINEAGE_LOCK_MIN_CHAPTERS:
                # 保留血缘类型, 丢弃冲突的非血缘类型
                kept = [r for r in rels if r.get("predicate", "related_to") == best_blood]
                resolved.extend(kept)
                stats["locked"] += 1
                stats["dropped"] += len(rels) - len(kept)
                logger.info(
                    f"[血缘锁定] {a}-{b}: 锁定 {best_blood} "
                    f"({len(type_chapters[best_blood])}章证据), 丢弃冲突类型 {len(rels) - len(kept)} 条"
                )
                continue

        # 频次投票: 最高频类型胜出
        best_type = type_votes.most_common(1)[0][0]
        kept = [r for r in rels if r.get("predicate", "related_to") == best_type]
        resolved.extend(kept)
        stats["voted"] += 1
        stats["dropped"] += len(rels) - len(kept)
        logger.info(
            f"[频次投票] {a}-{b}: {dict(type_votes)} → 保留 {best_type}, 丢弃 {len(rels) - len(kept)} 条"
        )

    return resolved, stats


async def resolve_novel_relationship_conflicts(novel_id: str) -> Dict[str, Any]:
    """全书级关系类型冲突消解（血缘锁定 + 频次投票）。

    读取 world_relationships 全部 active 关系, 按实体对分组,
    对存在类型冲突的实体对调用 resolve_relationship_types 裁决,
    落败的关系标记 status='superseded'（软删除, 保留证据与审计）。
    用户已确认的关系 (user_confirmed=1) 不参与消解。

    Args:
        novel_id: 小说ID

    Returns:
        {"pairs": N, "locked": M, "voted": K, "superseded": S}
    """
    # get_standalone_db 在模块顶部导入, 允许测试通过 monkeypatch.setattr 替换.
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            """SELECT r.id, e1.name, e2.name, r.predicate, r.valid_from_chapter, r.user_confirmed
               FROM world_relationships r
               JOIN world_entities e1 ON r.source_id = e1.id
               JOIN world_entities e2 ON r.target_id = e2.id
               WHERE r.novel_id = ? AND r.status = 'active'""",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        if not rows:
            return {"pairs": 0, "locked": 0, "voted": 0, "superseded": 0}

        # 用户已确认的关系不参与自动消解（人工判定优先）
        confirmed_ids = {r[0] for r in rows if r[5]}

        # 按实体对分组（无向, A-B 与 B-A 视为同一对）
        pair_groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for rid, src, tgt, pred, ch, _confirmed in rows:
            if rid in confirmed_ids:
                continue
            key = tuple(sorted([src, tgt]))
            pair_groups[key].append({
                "id": rid, "source": src, "target": tgt,
                "predicate": pred, "valid_from_chapter": ch,
            })

        supersede_ids: List[int] = []
        locked = voted = 0
        for key, rels in pair_groups.items():
            resolved, stats = resolve_relationship_types(rels)
            locked += stats.get("locked", 0)
            voted += stats.get("voted", 0)
            kept_ids = {r["id"] for r in resolved}
            for r in rels:
                if r["id"] not in kept_ids:
                    supersede_ids.append(r["id"])

        if supersede_ids:
            placeholders = ",".join("?" * len(supersede_ids))
            await db.execute(
                f"UPDATE world_relationships SET status='superseded', updated_at=CURRENT_TIMESTAMP "
                f"WHERE id IN ({placeholders})",
                supersede_ids,
            )
            await db.commit()
            logger.info(
                f"[血缘锁定] novel={novel_id}: 锁定={locked} 投票={voted} "
                f"软删除冲突关系={len(supersede_ids)}"
            )
        return {
            "pairs": len(pair_groups), "locked": locked, "voted": voted,
            "superseded": len(supersede_ids),
        }
    finally:
        await db.close()
