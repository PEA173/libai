"""M2.15 模拟持久化存储（V23）

修复「刷新即丢」：剧情模拟的分支与提交记录写入 SQLite（app.db 独立表），
与时间线分支（timeline_branches）同级，commit 可挂靠世界分支 world_branch_id。

表（中文注释）：
- m2_simulation_branches：剧情模拟分支定义。
  id=分支唯一标识, novel_id=所属小说, name=分支名（如「张三死亡假设」）,
  parent=父分支 id, world_branch_id=挂靠的时间线世界分支 id（可为空）。
- m2_simulation_commits：已提交的模拟结果快照。
  simulation_id=模拟运行 id, novel_id, branch_id, name, world_branch_id,
  response_json=完整 SimulationResponse 序列化（供刷新后还原展示）。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger("app")

_BRANCHES_DDL = """
CREATE TABLE IF NOT EXISTS m2_simulation_branches (
    id              TEXT PRIMARY KEY,
    novel_id        TEXT NOT NULL,
    name            TEXT DEFAULT '',
    -- parent: 父分支 id（从哪条分支分裂出来，main 分支为 NULL）
    parent          TEXT,
    -- world_branch_id: 挂靠的 timeline_branches 世界分支 id（可选，实现「模拟即新世界线」）
    world_branch_id TEXT,
    created_at      TEXT DEFAULT (datetime('now'))
)
"""

_COMMITS_DDL = """
CREATE TABLE IF NOT EXISTS m2_simulation_commits (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    simulation_id   TEXT NOT NULL UNIQUE,
    novel_id        TEXT NOT NULL,
    branch_id       TEXT NOT NULL,
    name            TEXT DEFAULT '',
    world_branch_id TEXT,
    -- response_json: SimulationResponse 完整快照，刷新页面后可还原展示
    response_json   TEXT NOT NULL,
    created_at      TEXT DEFAULT (datetime('now'))
)
"""

_INDEXES_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_m2_branches_novel ON m2_simulation_branches(novel_id)",
    "CREATE INDEX IF NOT EXISTS idx_m2_commits_novel ON m2_simulation_commits(novel_id, created_at)",
]


async def _db():
    from app.core.database import get_standalone_db

    return await get_standalone_db("app")


async def ensure_tables() -> None:
    """建表（幂等，访问前调用）。"""
    db = await _db()
    try:
        await db.execute(_BRANCHES_DDL)
        await db.execute(_COMMITS_DDL)
        for ddl in _INDEXES_DDL:
            await db.execute(ddl)
        await db.commit()
    finally:
        await db.close()


async def create_branch(
    novel_id: str,
    branch_id: str,
    name: str,
    parent: str | None,
    world_branch_id: str | None = None,
) -> dict:
    """写入一条模拟分支（已存在则跳过，幂等）。"""
    await ensure_tables()
    db = await _db()
    try:
        await db.execute(
            """INSERT OR IGNORE INTO m2_simulation_branches
               (id, novel_id, name, parent, world_branch_id, created_at)
               VALUES (?, ?, ?, ?, ?, datetime('now'))""",
            (branch_id, novel_id, name, parent, world_branch_id),
        )
        await db.commit()
        return {
            "id": branch_id,
            "novel_id": novel_id,
            "name": name,
            "parent": parent,
            "world_branch_id": world_branch_id,
        }
    finally:
        await db.close()


async def create_commit(
    novel_id: str,
    simulation_id: str,
    branch_id: str,
    name: str,
    world_branch_id: str | None,
    response: Any,
) -> dict:
    """写入一条模拟提交记录（response 序列化为 JSON 快照）。"""
    await ensure_tables()
    db = await _db()
    try:
        await db.execute(
            """INSERT OR REPLACE INTO m2_simulation_commits
               (simulation_id, novel_id, branch_id, name, world_branch_id, response_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, datetime('now'))""",
            (
                simulation_id,
                novel_id,
                branch_id,
                name,
                world_branch_id,
                json.dumps(response, ensure_ascii=False, default=str),
            ),
        )
        await db.commit()
        return {"simulation_id": simulation_id, "branch_id": branch_id}
    finally:
        await db.close()


async def list_branches(novel_id: str) -> list[dict]:
    """列出某本书的全部模拟分支（main 兜底 + 持久化分支，新→旧）。"""
    await ensure_tables()
    db = await _db()
    try:
        cursor = await db.execute(
            """SELECT id, novel_id, name, parent, world_branch_id, created_at
               FROM m2_simulation_branches WHERE novel_id = ?
               ORDER BY created_at ASC""",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        branches = [
            {
                "id": r["id"],
                "novel_id": r["novel_id"],
                "name": r["name"] or "",
                "parent": r["parent"],
                "world_branch_id": r["world_branch_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        # main 主线始终存在（未显式创建时补一根）
        if not any(b["id"] == "main" for b in branches):
            branches.insert(
                0,
                {
                    "id": "main",
                    "novel_id": novel_id,
                    "name": "主线",
                    "parent": None,
                    "world_branch_id": None,
                    "created_at": "",
                },
            )
        return branches
    finally:
        await db.close()


async def get_commit(simulation_id: str, novel_id: str | None = None) -> dict | None:
    """按 simulation_id 查一条提交记录（刷新后还原用；novel_id 为空时仅按 simulation_id）。"""
    await ensure_tables()
    db = await _db()
    try:
        if novel_id:
            cursor = await db.execute(
                """SELECT simulation_id, novel_id, branch_id, name, world_branch_id, response_json, created_at
                   FROM m2_simulation_commits
                   WHERE novel_id = ? AND simulation_id = ?""",
                (novel_id, simulation_id),
            )
        else:
            cursor = await db.execute(
                """SELECT simulation_id, novel_id, branch_id, name, world_branch_id, response_json, created_at
                   FROM m2_simulation_commits
                   WHERE simulation_id = ?""",
                (simulation_id,),
            )
        row = await cursor.fetchone()
        await cursor.close()
    finally:
        await db.close()
    if not row:
        return None
    try:
        response = json.loads(row["response_json"])
    except Exception:
        response = None
    return {
        "simulation_id": row["simulation_id"],
        "novel_id": row["novel_id"],
        "branch_id": row["branch_id"],
        "name": row["name"],
        "world_branch_id": row["world_branch_id"],
        "response": response,
        "created_at": row["created_at"],
    }


async def list_commits(novel_id: str) -> list[dict]:
    """列出某本书的全部提交记录（新→旧，不含 response 大字段，仅摘要）。"""
    await ensure_tables()
    db = await _db()
    try:
        cursor = await db.execute(
            """SELECT simulation_id, novel_id, branch_id, name, world_branch_id, created_at
               FROM m2_simulation_commits WHERE novel_id = ?
               ORDER BY created_at DESC""",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [
            {
                "simulation_id": r["simulation_id"],
                "novel_id": r["novel_id"],
                "branch_id": r["branch_id"],
                "name": r["name"],
                "world_branch_id": r["world_branch_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    finally:
        await db.close()
