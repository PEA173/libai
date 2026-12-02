"""
实体重要性后处理脚本 - 基于关系数量计算 importance,让 galaxy_layout 能正确分层。

galaxyLayout 分层:
  - core (9-10): 半径 0-30,最多关系的核心实体
  - inner (7-8): 半径 60-90,重要实体
  - middle (5-6): 半径 120-160,中等实体
  - outer (1-4): 半径 200-280,边缘实体

计算规则:
  - 关系数 >= 10: importance=10 (core)
  - 关系数 7-9: importance=8 (inner)
  - 关系数 4-6: importance=6 (middle)
  - 关系数 1-3: importance=3 (outer)
  - 关系数 0: importance=1 (outer edge)

  另外按实体类型加权:
  - character: +1 (人物更重要)
  - location: +1 (地点更重要)
  - faction: +0.5

用法:
  python -m scripts.fix_importance --novel-id 1785351239165
  python -m scripts.fix_importance --novel-id 1785351239165 --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import aiosqlite
from app.core.paths import DATABASE_PATH


TYPE_BONUS = {
    "character": 1.0,
    "location": 1.0,
    "faction": 0.5,
    "artifact": 0.0,
    "concept": 0.0,
    "event": 0.0,
}


def _calc_importance(rel_count: int, entity_type: str) -> int:
    """根据关系数和类型计算 importance。"""
    bonus = TYPE_BONUS.get(entity_type, 0)
    if rel_count >= 10:
        base = 10
    elif rel_count >= 7:
        base = 8
    elif rel_count >= 4:
        base = 6
    elif rel_count >= 1:
        base = 3
    else:
        base = 1
    return min(10, int(base + bonus))


async def main():
    parser = argparse.ArgumentParser(description="基于关系数量修正实体 importance")
    parser.add_argument("--novel-id", required=True)
    parser.add_argument("--dry-run", action="store_true", help="只打印不执行")
    args = parser.parse_args()

    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row

    # 查询每个实体的关系数
    cur = await db.execute(
        """
        SELECT e.id, e.name, e.entity_type, e.importance,
               (SELECT COUNT(*) FROM world_relationships r
                WHERE r.novel_id = e.novel_id AND r.status = 'active'
                AND (r.source_id = e.id OR r.target_id = e.id)) AS rel_count
        FROM world_entities e
        WHERE e.novel_id = ? AND e.entity_status = 'active'
        ORDER BY rel_count DESC
        """,
        (args.novel_id,),
    )
    entities = await cur.fetchall()

    print(f"\n=== 实体重要性修正 ({'DRY-RUN' if args.dry_run else 'APPLY'}) ===")
    print(f"  总实体数: {len(entities)}")
    print(f"  {'name':<20} {'type':<12} {'rels':>5} {'old_imp':>8} {'new_imp':>8}")
    print(f"  {'-'*60}")

    updates = 0
    tier_counts = {"core": 0, "inner": 0, "middle": 0, "outer": 0}

    for e in entities:
        old_imp = e["importance"] or 3
        new_imp = _calc_importance(e["rel_count"], e["entity_type"])
        if new_imp >= 9:
            tier_counts["core"] += 1
        elif new_imp >= 7:
            tier_counts["inner"] += 1
        elif new_imp >= 5:
            tier_counts["middle"] += 1
        else:
            tier_counts["outer"] += 1
        if old_imp != new_imp:
            updates += 1
            print(f"  {e['name'][:18]:<20} {e['entity_type']:<12} {e['rel_count']:>5} {old_imp:>8} {new_imp:>8}")
            if not args.dry_run:
                await db.execute(
                    "UPDATE world_entities SET importance=? WHERE id=?",
                    (new_imp, e["id"]),
                )

    if not args.dry_run:
        await db.commit()

    print(f"\n=== 分层分布 ===")
    print(f"  core (9-10):   {tier_counts['core']} 个 (半径 0-30)")
    print(f"  inner (7-8):   {tier_counts['inner']} 个 (半径 60-90)")
    print(f"  middle (5-6):  {tier_counts['middle']} 个 (半径 120-160)")
    print(f"  outer (1-4):   {tier_counts['outer']} 个 (半径 200-280)")
    print(f"\n  修正数量: {updates}/{len(entities)}")
    if not args.dry_run:
        print(f"  ✅ 已提交")

    await db.close()


asyncio.run(main())
