"""孵化项目同步层的"删除"语义守卫（2026-10-04 数据事故复盘）。

事故现场：库里 74 条记录全是墓碑，`data` 一律被写成 '{}'，活着的 0 条；
前端又把"远端没提到这条"当成"这条该删"，于是每个浏览器在下一次轮询里
把自己的 IndexedDB 副本一起 `clear()` 掉。两个动作叠在一起，删除才变成不可逆。

这里钉四条：
1. 墓碑必须**留着最后一份正文**（删除只翻标记，不清内容）；
2. 墓碑要有 `deleted_at`，且 GET 要把墓碑清单一起给出（前端才能做精确删除）；
3. PUT 复活时清掉 `deleted_at`，别让一条记录同时出现在两份清单里；
4. 老库（没有 deleted_at 列）打开时自动补列，不重建表、不丢数据。
"""
import json
from pathlib import Path

import aiosqlite
import pytest

from app.api import incubate
from app.api.incubate import (
    IncubationSyncPutBody,
    _open_incubation_sync_db,
    incubation_sync_delete,
    incubation_sync_projects,
    incubation_sync_put,
)


@pytest.fixture()
def sync_db(tmp_path: Path, monkeypatch):
    """把同步库指到临时文件——绝不碰 backend/data/incubation.db"""
    path = tmp_path / "incubation.db"
    monkeypatch.setattr(incubate, "INCUBATION_SYNC_DB_PATH", path)
    return path


def _payload(pid: str, name: str = "青玉坠的身世之谜") -> str:
    return json.dumps(
        {
            "project_id": pid,
            "project_name": name,
            "blueprint": {"title": name},
            "stage_contents": {"outline": {"draft": "第三章：当铺里的第二次相遇"}},
            "updated_at": "2026-10-04T00:00:00.000Z",
        },
        ensure_ascii=False,
    )


@pytest.mark.asyncio
async def test_tombstone_keeps_the_last_payload(sync_db):
    pid = "ip_keep_data_1"
    await incubation_sync_put(pid, IncubationSyncPutBody(data=_payload(pid)))

    await incubation_sync_delete(pid)

    snap = await incubation_sync_projects()
    assert snap["projects"] == [], "删除后活列表里不该再有它"
    assert [d["project_id"] for d in snap["deleted"]] == [pid], "墓碑清单必须给出它"

    async with aiosqlite.connect(str(sync_db)) as db:
        row = await (
            await db.execute("SELECT data, is_deleted, deleted_at FROM incubation_projects WHERE project_id=?", (pid,))
        ).fetchone()
    stored, is_deleted, deleted_at = row
    assert is_deleted == 1
    assert deleted_at, "墓碑必须记下删除时间"
    assert json.loads(stored)["blueprint"]["title"] == "青玉坠的身世之谜", (
        "墓碑把 data 写成 '{}' 就等于删除即不可恢复——旧做法就是这么把 74 条正文清干净的"
    )


@pytest.mark.asyncio
async def test_put_resurrects_and_clears_the_tombstone_stamp(sync_db):
    pid = "ip_resurrect_1"
    await incubation_sync_put(pid, IncubationSyncPutBody(data=_payload(pid)))
    await incubation_sync_delete(pid)

    await incubation_sync_put(pid, IncubationSyncPutBody(data=_payload(pid)))

    snap = await incubation_sync_projects()
    assert [pid] == [json.loads(s)["project_id"] for s in snap["projects"]]
    assert pid not in [d["project_id"] for d in snap["deleted"]], "复活后还留在墓碑清单里"
    async with aiosqlite.connect(str(sync_db)) as db:
        deleted_at = await (
            await db.execute("SELECT deleted_at FROM incubation_projects WHERE project_id=?", (pid,))
        ).fetchone()
    assert deleted_at[0] == "", "复活必须清掉 deleted_at"


@pytest.mark.asyncio
async def test_delete_of_unknown_project_is_a_plain_tombstone(sync_db):
    """从没推送上来的项目被删除：补一条空墓碑即可，不许报错、也不许顺手清掉别人的行"""
    await incubation_sync_put("ip_other", IncubationSyncPutBody(data=_payload("ip_other")))
    snap = await incubation_sync_projects()
    assert len(snap["projects"]) == 1

    await incubation_sync_delete("ip_never_pushed")

    after = await incubation_sync_projects()
    assert len(after["projects"]) == 1, "删一个不存在的 id 不该波及其他项目"
    assert "ip_never_pushed" in [d["project_id"] for d in after["deleted"]]


@pytest.mark.asyncio
async def test_old_schema_gets_the_column_without_losing_rows(sync_db):
    """老库（无 deleted_at）打开时补列，原有正文一条都不能少"""
    async with aiosqlite.connect(str(sync_db)) as db:
        await db.execute(
            "CREATE TABLE incubation_projects ("
            "project_id TEXT PRIMARY KEY, data TEXT NOT NULL, "
            "updated_at TEXT NOT NULL, is_deleted INTEGER NOT NULL DEFAULT 0)"
        )
        await db.execute(
            "INSERT INTO incubation_projects VALUES(?,?,?,0)", ("ip_legacy", _payload("ip_legacy"), "2026-08-01")
        )
        await db.commit()

    db = await _open_incubation_sync_db()
    try:
        cols = {r[1] for r in await (await db.execute("PRAGMA table_info(incubation_projects)")).fetchall()}
        assert "deleted_at" in cols
        rows = await (await db.execute("SELECT project_id, data FROM incubation_projects")).fetchall()
    finally:
        await db.close()

    assert [r[0] for r in rows] == ["ip_legacy"], "补列不许弄丢已有记录"
    assert json.loads(rows[0][1])["project_name"] == "青玉坠的身世之谜"
