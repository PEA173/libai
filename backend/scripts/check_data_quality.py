"""检查重提后的数据质量。"""
import sqlite3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.core.paths import DATABASE_PATH

NOVEL_ID = "1785351239165"
conn = sqlite3.connect(str(DATABASE_PATH))

# 实体类型分布
ents = conn.execute(
    "SELECT entity_type, COUNT(*) FROM world_entities WHERE novel_id=? GROUP BY entity_type",
    (NOVEL_ID,),
).fetchall()
print("=== 实体类型分布 ===")
for e in ents:
    print(f"  {e[0]}: {e[1]}")

# 关系类型分布
rels = conn.execute(
    "SELECT predicate, COUNT(*) FROM world_relationships WHERE novel_id=? GROUP BY predicate ORDER BY COUNT(*) DESC",
    (NOVEL_ID,),
).fetchall()
print("\n=== 关系类型分布 ===")
for r in rels:
    print(f"  {r[0]}: {r[1]}")

# 检查地名误判为人名
LOCATION_SUFFIXES = "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
loc_as_char = conn.execute(
    "SELECT name FROM world_entities WHERE novel_id=? AND entity_type='character'",
    (NOVEL_ID,),
).fetchall()
bad = [r[0] for r in loc_as_char if r[0] and r[0][-1] in LOCATION_SUFFIXES]
print(f"\n=== 地名误判为人名: {len(bad)} 个 ===")
for b in bad:
    print(f"  {b}")

# 检查人际关系端点是否都是 character
bad_rels = conn.execute(
    """SELECT r.predicate, e1.name, e1.entity_type, e2.name, e2.entity_type
    FROM world_relationships r
    JOIN world_entities e1 ON r.source_id = e1.id
    JOIN world_entities e2 ON r.target_id = e2.id
    WHERE r.novel_id = ?
      AND r.predicate IN ('parent_of','child_of','spouse_of','mentor_of','enemy_of','ally_of')
      AND (e1.entity_type != 'character' OR e2.entity_type != 'character')""",
    (NOVEL_ID,),
).fetchall()
print(f"\n=== 人际关系端点类型错误: {len(bad_rels)} 个 ===")
for b in bad_rels:
    print(f"  {b[1]}({b[2]}) --{b[0]}--> {b[3]}({b[4]})")

# 前 10 个关系示例
sample_rels = conn.execute(
    """SELECT r.predicate, r.label, e1.name, e2.name, r.confidence
    FROM world_relationships r
    JOIN world_entities e1 ON r.source_id = e1.id
    JOIN world_entities e2 ON r.target_id = e2.id
    WHERE r.novel_id = ? LIMIT 10""",
    (NOVEL_ID,),
).fetchall()
print(f"\n=== 前 10 个关系示例 ===")
for r in sample_rels:
    print(f"  {r[2]} --{r[0]}({r[1]})--> {r[3]} conf={r[4]}")

conn.close()
