"""
检查实际数据库中的世界观数据状态。
用法: python -m scripts.check_world_data
"""
import asyncio
import os
from pathlib import Path

backend_root = Path(__file__).resolve().parent.parent
os.chdir(backend_root)

# 加载 .env
env_path = backend_root / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if k and k not in os.environ:
            os.environ[k] = v

import aiosqlite
from app.core.paths import DATABASE_PATH

NOVEL_ID = "1785351239165"


async def main():
    print(f"数据库路径: {DATABASE_PATH}")
    print(f"数据库大小: {DATABASE_PATH.stat().st_size / 1024 / 1024:.1f} MB")
    print()

    db = await aiosqlite.connect(str(DATABASE_PATH))

    # 1. 章节数量
    cur = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id = ?", (NOVEL_ID,))
    ch_count = (await cur.fetchone())[0]
    print(f"章节数: {ch_count}")

    # 2. 世界观实体
    cur = await db.execute("SELECT COUNT(*) FROM world_entities WHERE novel_id = ?", (NOVEL_ID,))
    ent_count = (await cur.fetchone())[0]
    print(f"世界实体数: {ent_count}")

    # 3. 世界观关系
    cur = await db.execute("SELECT COUNT(*) FROM world_relationships WHERE novel_id = ?", (NOVEL_ID,))
    rel_count = (await cur.fetchone())[0]
    print(f"世界关系数: {rel_count}")

    # 4. 提取任务状态
    cur = await db.execute(
        "SELECT status, COUNT(*) FROM world_extraction_jobs WHERE novel_id = ? GROUP BY status",
        (NOVEL_ID,),
    )
    jobs = await cur.fetchall()
    print(f"\n提取任务状态:")
    for status, count in jobs:
        print(f"  {status}: {count}")

    # 5. 如果有实体,显示前10个
    if ent_count > 0:
        cur = await db.execute(
            "SELECT name, entity_type, importance, confidence FROM world_entities WHERE novel_id = ? ORDER BY importance DESC LIMIT 10",
            (NOVEL_ID,),
        )
        entities = await cur.fetchall()
        print(f"\n前10个实体(按重要性):")
        for name, etype, imp, conf in entities:
            print(f"  {name} ({etype}) importance={imp} confidence={conf}")

        # 实体类型分布
        cur = await db.execute(
            "SELECT entity_type, COUNT(*) FROM world_entities WHERE novel_id = ? GROUP BY entity_type ORDER BY COUNT(*) DESC",
            (NOVEL_ID,),
        )
        dist = await cur.fetchall()
        print(f"\n实体类型分布:")
        for etype, count in dist:
            print(f"  {etype}: {count}")

    # 6. 如果有关系,显示前10个
    if rel_count > 0:
        cur = await db.execute(
            "SELECT source_name, predicate, target_name, weight FROM world_relationships WHERE novel_id = ? LIMIT 10",
            (NOVEL_ID,),
        )
        rels = await cur.fetchall()
        print(f"\n前10个关系:")
        for src, pred, tgt, w in rels:
            print(f"  {src} --{pred}--> {tgt} (w={w})")

    # 7. 提取游标状态
    cur = await db.execute(
        "SELECT novel_id, last_chapter_no, total_extracted FROM entity_extraction_state WHERE novel_id = ?",
        (NOVEL_ID,),
    )
    state = await cur.fetchone()
    print(f"\n提取游标: {state if state else '无(未开始或已重置)'}")

    await db.close()

    print(f"\n{'=' * 50}")
    if ent_count > 0:
        print(f"✅ 数据库有 {ent_count} 个实体, {rel_count} 个关系")
    else:
        print(f"❌ 数据库无世界观数据(需要重新提取)")


if __name__ == "__main__":
    asyncio.run(main())
