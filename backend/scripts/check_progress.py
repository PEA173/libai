"""快速检查世界观重提进度与数据质量。"""
import sqlite3
import os

DB = r"g:\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作\backend\data\app.db"
NOVEL_ID = "1785351239165"

if not os.path.exists(DB):
    print(f"DB not found: {DB}")
    raise SystemExit(1)

conn = sqlite3.connect(DB)
c = conn.cursor()

print("=" * 60)
print("世界观重提进度与数据质量检查")
print("=" * 60)

# 1. 基础统计
print("\n=== 基础统计 ===")
for t in ["world_entities", "world_relationships", "world_relation_proposals", "world_extraction_jobs"]:
    try:
        n = c.execute(f"SELECT COUNT(*) FROM {t} WHERE novel_id=?", (NOVEL_ID,)).fetchone()[0]
        print(f"  {t}: {n}")
    except Exception as e:
        print(f"  {t}: ERR {e}")

# 2. 提取任务状态分布
print("\n=== 提取任务状态分布 ===")
try:
    for r in c.execute(
        "SELECT status, COUNT(*) FROM world_extraction_jobs WHERE novel_id=? GROUP BY status", (NOVEL_ID,)
    ).fetchall():
        print(f"  {r[0]}: {r[1]}")
except Exception as e:
    print(f"  ERR: {e}")

# 3. 章节覆盖
print("\n=== 章节覆盖 ===")
try:
    n_ch = c.execute("SELECT COUNT(*) FROM chapters WHERE novel_id=?", (NOVEL_ID,)).fetchone()[0]
    print(f"  chapters 总数: {n_ch}")
    done = c.execute(
        "SELECT COUNT(*) FROM world_extraction_jobs WHERE novel_id=? AND status='completed'",
        (NOVEL_ID,),
    ).fetchone()[0]
    print(f"  已完成提取: {done}")
    running = c.execute(
        "SELECT COUNT(*) FROM world_extraction_jobs WHERE novel_id=? AND status='running'",
        (NOVEL_ID,),
    ).fetchone()[0]
    print(f"  运行中: {running}")
    failed = c.execute(
        "SELECT COUNT(*) FROM world_extraction_jobs WHERE novel_id=? AND status='failed'",
        (NOVEL_ID,),
    ).fetchone()[0]
    print(f"  失败: {failed}")
except Exception as e:
    print(f"  ERR: {e}")

# 4. 实体类型分布
print("\n=== 实体类型分布 ===")
for r in c.execute(
    "SELECT entity_type, COUNT(*) FROM world_entities WHERE novel_id=? AND entity_status='active' GROUP BY entity_type",
    (NOVEL_ID,),
).fetchall():
    print(f"  {r[0]}: {r[1]}")

# 5. 地名误判检查
print("\n=== 地名误判为人名检查 ===")
LOCATION_SUFFIXES = "城谷山门宗阁殿宫国州郡岛湖河关营塔寺院林海漠原峡渊境界域镇村寨池"
try:
    loc_as_char = c.execute(
        "SELECT name FROM world_entities WHERE novel_id=? AND entity_type='character' AND entity_status='active'",
        (NOVEL_ID,),
    ).fetchall()
    bad = [r[0] for r in loc_as_char if r[0] and r[0][-1] in LOCATION_SUFFIXES]
    print(f"  误判数量: {len(bad)}")
    for b in bad[:20]:
        print(f"    {b}")
except Exception as e:
    print(f"  ERR: {e}")

# 6. 关系端点类型校验
print("\n=== 人际关系端点类型校验 ===")
try:
    bad_rels = c.execute(
        """SELECT r.predicate, e1.name, e1.entity_type, e2.name, e2.entity_type
        FROM world_relationships r
        JOIN world_entities e1 ON r.source_id = e1.id
        JOIN world_entities e2 ON r.target_id = e2.id
        WHERE r.novel_id = ?
          AND r.predicate IN ('parent_of','child_of','spouse_of','mentor_of','enemy_of','ally_of','disciple_of','killed_by')
          AND (e1.entity_type != 'character' OR e2.entity_type != 'character')""",
        (NOVEL_ID,),
    ).fetchall()
    print(f"  错误关系数量: {len(bad_rels)}")
    for r in bad_rels[:20]:
        print(f"    {r[1]}({r[2]}) -[{r[0]}]-> {r[3]}({r[4]})")
except Exception as e:
    print(f"  ERR: {e}")

# 7. 关系类型分布
print("\n=== 关系类型分布 ===")
for r in c.execute(
    "SELECT predicate, COUNT(*) FROM world_relationships WHERE novel_id=? GROUP BY predicate ORDER BY COUNT(*) DESC",
    (NOVEL_ID,),
).fetchall():
    print(f"  {r[0]}: {r[1]}")

# 8. 最近提取的章节(看进度)
print("\n=== 最近10个提取任务 ===")
try:
    for r in c.execute(
        """SELECT chapter_id, status, updated_at FROM world_extraction_jobs
        WHERE novel_id=? ORDER BY updated_at DESC LIMIT 10""",
        (NOVEL_ID,),
    ).fetchall():
        print(f"  ch={r[0]} status={r[1]} at={r[2]}")
except Exception as e:
    print(f"  ERR: {e}")

conn.close()
print("\n" + "=" * 60)
print("检查完成")
