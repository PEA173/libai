"""Migration worker for concurrency tests.

Usage: python tests/_migrate_worker.py <db_path> [--hold SECONDS] [--loop N --gap G]

Runs ONLY migrate_creation_pipeline against an existing DB file (core
tables are created by the parent test first). --loop repeats the
migration so the parent can terminate the worker mid-flight.
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aiosqlite  # noqa: E402


async def _run(db_path: str) -> None:
    con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
    try:
        con.row_factory = aiosqlite.Row
        await con.execute("PRAGMA journal_mode=WAL;")
        await con.execute("PRAGMA busy_timeout=30000;")
        from app.core.migration_creation_pipeline import migrate_creation_pipeline
        await migrate_creation_pipeline(con)
        await con.commit()
    finally:
        await con.close()


def main() -> int:
    args = sys.argv[1:]
    db_path = args[0]
    hold = 0.0
    loop = 1
    gap = 0.0
    if "--hold" in args:
        hold = float(args[args.index("--hold") + 1])
    if "--loop" in args:
        loop = int(args[args.index("--loop") + 1])
    if "--gap" in args:
        gap = float(args[args.index("--gap") + 1])
    for _ in range(loop):
        asyncio.run(_run(db_path))
        if gap > 0:
            time.sleep(gap)
    if hold > 0:
        time.sleep(hold)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
