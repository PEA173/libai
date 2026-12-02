# backend/tests/test_t181_assistant_hub.py
"""T-181：历史对话 / 助手模式的存储层（自有库落点、继续对话不污染旧会话、内核文件只读）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from app.services import assistant_hub as hub
from app.core.paths import DATABASE_PATH, DATA_DIR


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
def db(tmp_path):
    conn = _Conn(sqlite3.connect(str(tmp_path / "app.db")))
    yield conn
    try:
        conn._raw.close()
    except Exception:
        pass


async def _seed(db):
    await hub.ensure_tables(db)
    return await hub.create_session(
        db, title="第一章改写", model="v4-flash", mode="standard",
        messages=[
            {"role": "user", "content": "帮我把第一章开头写得更有画面感"},
            {"role": "assistant", "content": "好的，先给三个改写方向"},
        ],
    )


class TestStorageLocation:
    def test_storage_stays_inside_software_dir(self):
        info = hub.storage_info()
        db_path = Path(info["db_path"])
        assert db_path.is_absolute()
        assert db_path == DATABASE_PATH
        assert "appdata" not in str(db_path).lower()
        assert Path(DATA_DIR) in db_path.parents
        assert info["sessions_table"] == "assistant_chat_sessions"

    def test_kernel_sessions_root_is_read_only_source(self):
        root = hub.kernel_sessions_root()
        assert str(root).replace("\\", "/").endswith("sessions")


class TestSessions:
    async def test_create_and_list_fields(self, db):
        await _seed(db)
        rows = await hub.list_local_sessions(db)
        assert len(rows) == 1
        row = rows[0]
        assert row["title"] == "第一章改写"
        assert row["model"] == "v4-flash"
        assert row["message_count"] == 2
        assert row["read_only"] is False
        assert row["updated_at"]

    async def test_search_hits_title_and_content(self, db):
        await _seed(db)
        await hub.create_session(db, title="另一条", messages=[
            {"role": "user", "content": "关于结局的讨论"},
        ])
        assert len(await hub.list_local_sessions(db, query="第一章")) == 1
        assert len(await hub.list_local_sessions(db, query="三个改写方向")) == 1
        assert len(await hub.list_local_sessions(db, query="不存在的词")) == 0

    async def test_continue_forks_into_new_session(self, db):
        origin = await _seed(db)
        forked = await hub.continue_session(db, origin["id"], mode="minimal")
        assert forked is not None and forked["id"] != origin["id"]
        # 续聊也是一条新会话，模式取当前选中的那个
        assert forked["mode"] == "minimal"
        assert [m["content"] for m in forked["messages"]] == [
            "帮我把第一章开头写得更有画面感", "好的，先给三个改写方向",
        ]
        # 新消息只进新会话
        await hub.append_message(db, forked["id"], "user", "继续第二个方向")
        origin_after = await hub.get_local_session(db, origin["id"])
        assert origin_after["message_count"] == 2
        forked_after = await hub.get_local_session(db, forked["id"])
        assert forked_after["message_count"] == 3

    async def test_rename_and_delete_only_touch_target(self, db):
        first = await _seed(db)
        second = await hub.create_session(db, title="保留的会话")
        renamed = await hub.rename_session(db, first["id"], "改名后的会话")
        assert renamed["title"] == "改名后的会话"
        assert await hub.delete_session(db, first["id"]) is True
        rows = await hub.list_local_sessions(db)
        assert [r["id"] for r in rows] == [second["id"]]

    async def test_clear_removes_everything(self, db):
        await _seed(db)
        await hub.create_session(db, title="第二条")
        removed = await hub.clear_sessions(db)
        assert removed == 2
        assert await hub.list_local_sessions(db) == []

    async def test_append_to_missing_session_returns_none(self, db):
        await hub.ensure_tables(db)
        assert await hub.append_message(db, "as_missing", "user", "x") is None


class TestKernelImport:
    def test_missing_root_yields_empty_not_fake_rows(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DSH_HOME", str(tmp_path / "no-such-home"))
        assert hub.scan_kernel_sessions() == []

    def test_parses_session_file_without_writing_it(self, tmp_path, monkeypatch):
        zstandard = pytest.importorskip("zstandard")
        home = tmp_path / "home"
        session_dir = home / "sessions" / "proj" / "session-abc"
        session_dir.mkdir(parents=True)
        target = session_dir / "session.v4.jsonl.zstd"
        events = [
            {"type": "session", "version": 4, "id": "session-abc", "createdAt": 1793044727113},
            {"type": "user/message", "seq": 1, "time": 1793044727305,
             "data": {"content": [{"type": "text", "text": "帮我看看这个开头"}], "role": "user"}},
            {"type": "request/header", "seq": 2, "time": 1793044727306,
             "data": {"header": {"config": {"provider": "p", "model": "v4-flash"}}}},
            {"type": "assistant/message", "seq": 3, "time": 1793044727620,
             "data": {"message": {"role": "assistant", "content": [{"type": "text", "text": "可以这样改"}]}}},
            {"type": "session/title", "seq": 4, "time": 1793044727700, "data": {"title": "开头改写"}},
        ]
        payload = "\n".join(json.dumps(e, ensure_ascii=False) for e in events).encode("utf-8")
        target.write_bytes(zstandard.ZstdCompressor().compress(payload))
        before = target.stat().st_mtime_ns
        monkeypatch.setenv("DSH_HOME", str(home))

        sessions = hub.scan_kernel_sessions()
        assert len(sessions) == 1
        item = sessions[0]
        assert item["id"] == "kernel:session-abc"
        assert item["read_only"] is True
        assert item["source"] == "kernel"
        assert item["title"] == "开头改写"
        assert item["model"] == "v4-flash"
        assert [m["content"] for m in item["messages"]] == ["帮我看看这个开头", "可以这样改"]
        # 只读：文件内容与修改时间都没变
        assert target.stat().st_mtime_ns == before


class TestModes:
    def test_three_modes_with_real_tool_counts(self):
        payload = hub.list_modes("standard")
        ids = [m["id"] for m in payload["modes"]]
        assert ids == ["minimal", "standard", "custom"]
        counts = hub.tool_counts()
        by_id = {m["id"]: m for m in payload["modes"]}
        assert by_id["minimal"]["tool_count"] == counts["read_only"]
        assert by_id["standard"]["tool_count"] == counts["workspace_write"]
        assert by_id["custom"]["tool_count"] == counts["full"]

    def test_unwired_mode_is_not_selectable(self):
        payload = hub.list_modes("custom")
        by_id = {m["id"]: m for m in payload["modes"]}
        assert by_id["custom"]["available"] is False
        assert by_id["custom"]["selected"] is False
        assert payload["current"] == "standard"
        assert hub.is_selectable("custom") is False

    async def test_mode_round_trip(self, db):
        await hub.ensure_tables(db)
        assert await hub.get_current_mode(db) == "standard"
        await hub.set_current_mode(db, "minimal")
        assert await hub.get_current_mode(db) == "minimal"
        # 存了不可用的值 → 读回时回落到标准，不会把界面卡在选不了的档
        await hub.set_setting(db, hub.MODE_SETTING_KEY, "custom")
        assert await hub.get_current_mode(db) == "standard"
