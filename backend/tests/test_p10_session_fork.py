"""P0-10：会话 fork / branch（产品级分支）验收用例

钉住：
1. 从第 N 条消息分叉 ⇒ 新会话只含前 N 条，父会话原样不动；
2. 两边可独立继续追加；
3. 分支关系（parent_id / fork_turn）落库，重开连接仍在；
4. 父会话不在库里（全局助手 localStorage）⇒ 用前端种子落库；
5. 老库无分叉字段 ⇒ ensure_tables 幂等补列，不丢数据；
6. `/api/ai/chat/fork` 路由真的存在，且明确 kernel_fork=false（不谎称内核 fork）。
"""
import sqlite3

import pytest

from app.services import assistant_hub as hub


class _Conn:
    """把 sqlite3 连接包成 aiosqlite 形状（store 只用 execute/commit/close 三件事）。"""

    def __init__(self, raw):
        self._raw = raw

    async def execute(self, sql, params=()):
        cursor = self._raw.execute(sql, params)
        return _Cursor(cursor)

    async def commit(self):
        self._raw.commit()

    async def close(self):
        self._raw.close()


class _Cursor:
    def __init__(self, cursor):
        self._cursor = cursor

    async def fetchone(self):
        return self._cursor.fetchone()

    async def fetchall(self):
        return self._cursor.fetchall()


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture()
def db(db_path):
    conn = _Conn(sqlite3.connect(str(db_path)))
    yield conn
    try:
        conn._raw.close()
    except Exception:
        pass


async def _seed(db, messages=6):
    await hub.ensure_tables(db)
    items = []
    for i in range(1, messages + 1):
        items.append({
            "role": "user" if i % 2 else "assistant",
            "content": f"第 {i} 条消息",
        })
    return await hub.create_session(
        db, title="原会话", model="v4-flash", mode="standard", messages=items
    )


@pytest.mark.asyncio
async def test_从第三轮分叉_只继承前三轮_父会话不动(db):
    origin = await _seed(db, 6)
    forked = await hub.fork_session(db, origin["id"], 3, new_session_id="fork-abc")

    assert forked is not None
    assert forked["kernel_fork"] is False
    assert forked["parent_found"] is True
    assert forked["parent_session_id"] == origin["id"]
    assert forked["fork_turn"] == 3
    session = forked["session"]
    assert session["parent_id"] == origin["id"]
    assert session["fork_turn"] == 3
    assert [m["content"] for m in session["messages"]] == [
        "第 1 条消息", "第 2 条消息", "第 3 条消息",
    ]
    assert "分支" in session["title"]

    origin_after = await hub.get_local_session(db, origin["id"])
    assert origin_after["message_count"] == 6
    assert len(origin_after["messages"]) == 6


@pytest.mark.asyncio
async def test_两边可独立继续(db):
    origin = await _seed(db, 4)
    forked = await hub.fork_session(db, origin["id"], 2)
    await hub.append_message(db, origin["id"], "user", "父会话继续")
    await hub.append_message(db, forked["session_id"], "user", "分支继续")

    origin_after = await hub.get_local_session(db, origin["id"])
    forked_after = await hub.get_local_session(db, forked["session_id"])
    assert origin_after["message_count"] == 5
    assert forked_after["message_count"] == 3
    assert forked_after["messages"][-1]["content"] == "分支继续"
    assert origin_after["messages"][-1]["content"] == "父会话继续"


@pytest.mark.asyncio
async def test_从最新消息分叉_继承全部(db):
    origin = await _seed(db, 5)
    forked = await hub.fork_session(db, origin["id"], 0)
    assert forked["fork_turn"] == 5
    assert len(forked["session"]["messages"]) == 5


@pytest.mark.asyncio
async def test_父会话不在库里_用前端种子落库(db):
    await hub.ensure_tables(db)
    seed = [
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
        {"role": "assistant", "content": "第二答（分叉点之后不该出现）"},
    ]
    forked = await hub.fork_session(
        db, "frontend-uuid-parent", 3,
        new_session_id="frontend-uuid-branch", seed_messages=seed,
    )
    assert forked is not None
    assert forked["parent_found"] is False
    assert forked["session"]["parent_id"] == "frontend-uuid-parent"
    assert [m["content"] for m in forked["session"]["messages"]] == [
        "第一问", "第一答", "第二问",
    ]


@pytest.mark.asyncio
async def test_没有可继承消息_返回None(db):
    await hub.ensure_tables(db)
    assert await hub.fork_session(db, "missing", 1) is None
    assert await hub.fork_session(db, "missing", 1, seed_messages=[]) is None


@pytest.mark.asyncio
async def test_老库自动补分叉字段_不丢数据(db_path):
    """老库只有原 7 列：ensure_tables 必须 ALTER 补列，已有会话照常可读、可分叉。"""
    raw = sqlite3.connect(str(db_path))
    raw.execute(
        """
        CREATE TABLE assistant_chat_sessions (
            id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'local',
            created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    raw.execute(
        """
        CREATE TABLE assistant_chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            seq INTEGER NOT NULL, role TEXT NOT NULL DEFAULT 'user',
            content TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    raw.execute(
        "INSERT INTO assistant_chat_sessions (id, title, created_at, updated_at)"
        " VALUES ('old-1', '老会话', '2026-01-01', '2026-01-01')"
    )
    raw.execute(
        "INSERT INTO assistant_chat_messages (session_id, seq, role, content)"
        " VALUES ('old-1', 1, 'user', '老消息'), ('old-1', 2, 'assistant', '老回答')"
    )
    raw.commit()
    raw.close()

    conn = _Conn(sqlite3.connect(str(db_path)))
    await hub.ensure_tables(conn)
    old = await hub.get_local_session(conn, "old-1")
    assert old is not None
    assert old["message_count"] == 2
    assert old["parent_id"] == ""
    assert old["fork_turn"] == 0

    forked = await hub.fork_session(conn, "old-1", 1)
    assert forked["session"]["messages"][0]["content"] == "老消息"
    assert forked["session"]["parent_id"] == "old-1"
    await conn.close()


def test_fork_route_exists_and_is_product_level():
    from app.api.ai import router

    paths = {getattr(r, "path", "") for r in router.routes}
    assert "/ai/chat/fork" in paths
