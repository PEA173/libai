"""
精准重提未完成章节的世界观(不清理已有干净数据)。

用途:
  - 重置僵死的 running 任务为 failed
  - 只重提 status != 'completed' 的章节
  - 保留已成功提取的实体/关系(增量构建)
  - 并发=3,直接 await _run_extraction(不走 asyncio.create_task)

用法:
  python -m scripts.reextract_failed --novel-id 1785351239165
  python -m scripts.reextract_failed --novel-id 1785351239165 --concurrency 2
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys
import time
from typing import List

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import aiosqlite

from app.core.paths import DATABASE_PATH


async def _reset_dead_jobs(db: aiosqlite.Connection, novel_id: str) -> int:
    """重置僵死的 running 任务为 failed,返回重置数量。"""
    cur = await db.execute(
        "UPDATE world_extraction_jobs SET status='failed', "
        "updated_at=CURRENT_TIMESTAMP WHERE novel_id=? AND status='running'",
        (novel_id,),
    )
    await db.commit()
    return cur.rowcount


async def _reextract_uncompleted(novel_id: str, concurrency: int = 3) -> dict:
    """重提所有未完成的章节(保留已有数据,增量构建)。"""
    from app.services.world_incremental_extractor import _run_extraction

    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row
    try:
        # 查询所有章节
        cur = await db.execute(
            "SELECT id, chapter_number, title, content FROM chapters "
            "WHERE novel_id = ? ORDER BY chapter_number ASC",
            (novel_id,),
        )
        all_chapters = await cur.fetchall()

        # 查询已完成的 chapter_id(统一转 str 避免类型不匹配)
        cur = await db.execute(
            "SELECT chapter_id FROM world_extraction_jobs WHERE novel_id=? AND status='completed'",
            (novel_id,),
        )
        done_ids = {str(r[0]) for r in await cur.fetchall()}
    finally:
        await db.close()

    # 只处理未完成的章节
    pending = [r for r in all_chapters if r["id"] not in done_ids]
    total = len(all_chapters)
    done = len(done_ids)
    print(f"\n=== 重提计划 ===")
    print(f"  总章节: {total}")
    print(f"  已完成: {done}")
    print(f"  待重提: {len(pending)}")
    print(f"  并发数: {concurrency}")
    print()

    if not pending:
        print("✅ 所有章节已提取完成,无需重提")
        return {"total": total, "done": done, "reextracted": 0, "errors": []}

    sem = asyncio.Semaphore(concurrency)
    errors: List[str] = []
    success = 0
    skipped = 0
    start_time = time.time()
    completed_count = 0

    async def _process_one(row) -> str:
        nonlocal success, skipped, completed_count
        chap_id = row["id"]
        chap_no = row["chapter_number"]
        content = row["content"] or ""
        if not content.strip():
            skipped += 1
            return "skipped"

        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

        # 创建/重置 job 记录
        job_db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
        job_db.row_factory = aiosqlite.Row
        try:
            await job_db.execute(
                "DELETE FROM world_extraction_jobs WHERE novel_id=? AND chapter_id=?",
                (novel_id, chap_id),
            )
            cur = await job_db.execute(
                "INSERT INTO world_extraction_jobs (novel_id, chapter_id, content_hash, mode, status) "
                "VALUES (?,?,?,?, 'running')",
                (novel_id, chap_id, content_hash, "force"),
            )
            job_id = cur.lastrowid
            await job_db.commit()
        finally:
            await job_db.close()

        async with sem:
            try:
                await _run_extraction(novel_id, chap_id, chap_no, content, job_id, "force")
                success += 1
                return "ok"
            except Exception as e:
                errors.append(f"ch{chap_no}: {type(e).__name__}: {e}")
                return f"error: {e}"
            finally:
                completed_count += 1
                elapsed = time.time() - start_time
                rate = completed_count / elapsed if elapsed > 0 else 0
                eta = (len(pending) - completed_count) / rate if rate > 0 else 0
                print(
                    f"  [{completed_count}/{len(pending)}] ch{chap_no} done "
                    f"| 成功={success} 失败={len(errors)} 跳过={skipped} "
                    f"| {rate:.1f}ch/s ETA={eta:.0f}s"
                )

    tasks = [_process_one(row) for row in pending]
    await asyncio.gather(*tasks)

    elapsed = time.time() - start_time
    print(f"\n=== 重提完成 ===")
    print(f"  耗时: {elapsed:.1f}s")
    print(f"  成功: {success}")
    print(f"  失败: {len(errors)}")
    print(f"  跳过: {skipped}")
    if errors:
        print(f"\n失败详情(前10):")
        for err in errors[:10]:
            print(f"  ✗ {err}")

    return {
        "total": total,
        "done": done,
        "reextracted": success,
        "errors": errors,
    }


async def _main() -> int:
    parser = argparse.ArgumentParser(description="精准重提未完成章节的世界观")
    parser.add_argument("--novel-id", required=True, help="小说 ID")
    parser.add_argument("--concurrency", type=int, default=3, help="并发数(默认3)")
    parser.add_argument("--skip-reset", action="store_true", help="跳过重置僵死任务步骤")
    args = parser.parse_args()

    # 1. 重置僵死任务
    if not args.skip_reset:
        db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
        try:
            reset_n = await _reset_dead_jobs(db, args.novel_id)
            print(f"✅ 重置 {reset_n} 个僵死任务 (running → failed)")
        finally:
            await db.close()

    # 2. 重提未完成章节
    await _reextract_uncompleted(args.novel_id, concurrency=args.concurrency)
    return 0


def main() -> int:
    return asyncio.run(_main())


if __name__ == "__main__":
    sys.exit(main())
