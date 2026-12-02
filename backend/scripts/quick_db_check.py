"""快速同步检查 data/app.db 世界观数据"""
import sqlite3
from pathlib import Path

db_path = Path(__file__).resolve().parent.parent / "data" / "app.db"
print(f"DB: {db_path}")
print(f"Size: {db_path.stat().st_size / 1024 / 1024:.1f} MB")

NOVEL_ID = "1785351239165"
conn = sqlite3.connect(str(db_path), timeout=10)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

# 章节数
cur.execute("SELECT COUNT(*) FROM chapters WHERE novel_id = ?", (NOVEL_ID,))
print(f"\n章节数: {cur.fetchone()[0]}")

# 世界实体
try:
    cur.execute("SELECT COUNT(*) FROM world_entities WHERE novel_id = ?", (NOVEL_ID,))
    ent = cur.fetchone()[0]
    print(f"世界实体数: {ent}")

    cur.execute("SELECT COUNT(*) FROM world_relationships WHERE novel_id = ?", (NOVEL_ID,))
    rel = cur.fetchone()[0]
    print(f"世界关系数: {rel}")

    if ent > 0:
        cur.execute("SELECT entity_type, COUNT(*) as c FROM world_entities WHERE novel_id = ? GROUP BY entity_type ORDER BY c DESC", (NOVEL_ID,))
        print("\n实体类型分布:")
        for row in cur.fetchall():
            print(f"  {row['entity_type']}: {row['c']}")

        cur.execute("SELECT name, entity_type, importance FROM world_entities WHERE novel_id = ? ORDER BY importance DESC LIMIT 8", (NOVEL_ID,))
        print("\n前8实体:")
        for row in cur.fetchall():
            print(f"  {row['name']} ({row['entity_type']}) imp={row['importance']}")
    else:
        print("\n❌ 无世界观数据")
except Exception as e:
    print(f"表查询失败: {e}")

conn.close()
