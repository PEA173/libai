"""
用实际的 world_incremental_extractor 测试单章提取,诊断"空数据"根因。
用法: python -m scripts.test_single_extract
"""
import asyncio
import os
import sys
import logging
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

# 开启 DEBUG 日志
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

import aiosqlite
from app.services.world_incremental_extractor import extract_chapter_incremental

NOVEL_ID = "1785351239165"


async def main():
    print("=" * 60)
    print("单章世界观提取测试")
    print("=" * 60)

    # 1. 查看章节内容长度
    db = await aiosqlite.connect(str(backend_root / "app.db"))
    cur = await db.execute(
        "SELECT id, chapter_number, title, length(content) as clen FROM chapters WHERE novel_id = ? ORDER BY chapter_number LIMIT 5",
        (NOVEL_ID,),
    )
    rows = await cur.fetchall()
    print(f"\n小说 {NOVEL_ID} 前5章:")
    for row in rows:
        print(f"  ch={row[1]} title={row[2][:20]} content_len={row[3]}")

    if not rows:
        print("❌ 没有找到章节,退出")
        await db.close()
        return

    # 2. 取第一章内容
    ch_id = rows[0][0]
    ch_no = rows[0][1]
    cur = await db.execute("SELECT content FROM chapters WHERE id = ?", (ch_id,))
    ch_row = await cur.fetchone()
    content = ch_row[0] if ch_row else ""
    print(f"\n选取第{ch_no}章(id={ch_id}),内容长度={len(content)}")
    print(f"内容前100字: {content[:100]}")

    # 3. 清理该章的提取状态(强制重提)
    await db.execute("DELETE FROM world_extraction_jobs WHERE novel_id = ? AND chapter_id = ?", (NOVEL_ID, ch_id))
    await db.execute("DELETE FROM entity_extraction_state WHERE novel_id = ?", (NOVEL_ID,))
    await db.commit()
    await db.close()

    # 4. 调用实际提取器
    print(f"\n=== 开始提取第{ch_no}章 ===")
    try:
        result = await extract_chapter_incremental(
            novel_id=NOVEL_ID,
            chapter_id=ch_id,
            chapter_no=ch_no,
            content=content,
            mode="incremental",
        )
        print(f"\n提取结果:")
        print(f"  status: {result.get('status')}")
        print(f"  entities: {len(result.get('entities', []))}")
        print(f"  relationships: {len(result.get('relationships', []))}")

        entities = result.get("entities", [])
        for e in entities[:5]:
            print(f"    - {e.get('name')} ({e.get('type')}): {e.get('summary', '')[:40]}")

        relationships = result.get("relationships", [])
        for r in relationships[:5]:
            print(f"    - {r.get('source')} --{r.get('predicate')}--> {r.get('target')}")

        if entities:
            print(f"\n✅ 单章提取成功! LongCat 可正常工作。")
        else:
            print(f"\n⚠️ 单章提取返回空数据,需进一步排查。")
            print(f"  完整结果: {result}")
    except Exception as e:
        print(f"\n❌ 提取异常: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
