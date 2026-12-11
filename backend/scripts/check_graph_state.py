"""
检查图谱数据库当前状态 + 用真实章节测试完整 LLM 提取流程。
"""
import asyncio
import sys
import os
import json

# 添加 backend 到 path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.paths import DATABASE_PATH
import aiosqlite

NOVEL_ID = "1785351239165"

async def check_db_state():
    """检查数据库当前状态"""
    print(f"=== 数据库状态检查 ===")
    print(f"DB Path: {DATABASE_PATH}")
    print()

    db = await aiosqlite.connect(str(DATABASE_PATH))
    try:
        # 1. world_entities
        cursor = await db.execute(
            "SELECT entity_type, COUNT(*) FROM world_entities WHERE novel_id=? GROUP BY entity_type",
            (NOVEL_ID,),
        )
        rows = await cursor.fetchall()
        print("【world_entities 按类型】")
        total = 0
        for r in rows:
            print(f"  {r[0]}: {r[1]}")
            total += r[1]
        print(f"  总计: {total}")

        # 2. world_relationships
        cursor = await db.execute(
            "SELECT COUNT(*) FROM world_relationships WHERE novel_id=?", (NOVEL_ID,)
        )
        rel_count = (await cursor.fetchone())[0]
        print(f"\n【world_relationships】: {rel_count}")

        # 3. world_extraction_jobs 状态
        cursor = await db.execute(
            "SELECT status, COUNT(*) FROM world_extraction_jobs WHERE novel_id=? GROUP BY status",
            (NOVEL_ID,),
        )
        rows = await cursor.fetchall()
        print("\n【world_extraction_jobs 状态】")
        for r in rows:
            print(f"  {r[0]}: {r[1]}")

        # 4. world_change_proposals
        cursor = await db.execute(
            "SELECT status, COUNT(*) FROM world_change_proposals WHERE novel_id=? GROUP BY status",
            (NOVEL_ID,),
        )
        rows = await cursor.fetchall()
        print("\n【world_change_proposals 状态】")
        for r in rows:
            print(f"  {r[0]}: {r[1]}")

        # 5. 章节总数
        cursor = await db.execute(
            "SELECT COUNT(*) FROM chapters WHERE novel_id=?", (NOVEL_ID,)
        )
        ch_count = (await cursor.fetchone())[0]
        print(f"\n【章节总数】: {ch_count}")

        # 6. entity_extraction_state
        cursor = await db.execute(
            "SELECT * FROM entity_extraction_state WHERE novel_id=?", (NOVEL_ID,)
        )
        rows = await cursor.fetchall()
        print(f"\n【entity_extraction_state】: {len(rows)} 行")

        # 7. 查看前 20 个实体名称
        cursor = await db.execute(
            "SELECT name, entity_type, importance, confidence FROM world_entities WHERE novel_id=? LIMIT 20",
            (NOVEL_ID,),
        )
        rows = await cursor.fetchall()
        print("\n【前 20 个实体】")
        for r in rows:
            print(f"  {r[0]} ({r[1]}) imp={r[2]} conf={r[3]}")

    finally:
        await db.close()


async def test_real_chapter_extraction():
    """用真实章节测试完整的 LLM 提取流程"""
    print(f"\n\n=== 真实章节 LLM 提取测试 ===")

    db = await aiosqlite.connect(str(DATABASE_PATH))
    try:
        # 获取第 1 章内容
        cursor = await db.execute(
            "SELECT id, chapter_number, title, content FROM chapters WHERE novel_id=? ORDER BY chapter_number LIMIT 1",
            (NOVEL_ID,),
        )
        row = await cursor.fetchone()
        if not row:
            print("❌ 未找到章节")
            return
        ch_id, ch_no, ch_title, ch_content = row
        print(f"章节: 第{ch_no}章 {ch_title}")
        print(f"内容长度: {len(ch_content)} 字")
    finally:
        await db.close()

    # 直接调用 world_incremental_extractor 的 _llm_extract
    from app.services.world_incremental_extractor import _llm_extract, _local_rule_extract, _load_known_entities

    db = await aiosqlite.connect(str(DATABASE_PATH))
    try:
        known_entities = await _load_known_entities(db, NOVEL_ID)
        print(f"已知实体数: {len(known_entities)}")
    finally:
        await db.close()

    # 本地规则提取
    local_entities, local_relations = _local_rule_extract(ch_content, ch_no, known_entities)
    print(f"\n本地规则提取: entities={len(local_entities)} relations={len(local_relations)}")
    for e in local_entities[:10]:
        print(f"  [本地] {e['name']} ({e['type']}) conf={e.get('confidence', 0)}")

    # LLM 提取
    print(f"\n开始 LLM 提取...")
    db = await aiosqlite.connect(str(DATABASE_PATH))
    try:
        llm_entities, llm_relations = await _llm_extract(NOVEL_ID, ch_content, ch_no, known_entities, db)
    finally:
        await db.close()

    print(f"\nLLM 提取结果: entities={len(llm_entities)} relations={len(llm_relations)}")
    for e in llm_entities[:15]:
        print(f"  [LLM] {e['name']} ({e['type']}) conf={e.get('confidence', 0)}")
    for r in llm_relations[:10]:
        print(f"  [LLM关系] {r['source']} --{r['predicate']}--> {r['target']} conf={r.get('confidence', 0)}")


async def main():
    await check_db_state()
    await test_real_chapter_extraction()


if __name__ == "__main__":
    asyncio.run(main())
