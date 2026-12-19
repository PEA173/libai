"""P1 会话收编：persist_chat_turn 的 SQLite 落库契约

钉三条：
1. session_key（前端 uuid）→ chat_sessions.session_key 映射，消息行挂内部自增 id；
2. 同一 session_key 复用会话行，不重复建会话；
3. 空 session_id 不落库（不编造）；DB 异常只返回 False（旁路纪律）。

用临时文件库而非 :memory:：persist_chat_turn 每次调用自带 open/close（生产语义），
内存库会在第一次调用后被 close 掉。
"""
import aiosqlite
import pytest

from app.services import chat_archive_service


_SCHEMA_SESSIONS = """
    CREATE TABLE chat_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT DEFAULT '新对话',
        novel_id TEXT DEFAULT NULL,
        chapter_id TEXT DEFAULT NULL,
        model TEXT DEFAULT '',
        system_prompt TEXT DEFAULT '',
        session_key TEXT DEFAULT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
"""

_SCHEMA_MESSAGES = """
    CREATE TABLE chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        model TEXT DEFAULT '',
        tokens INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
    )
"""


@pytest.fixture
async def chat_db(tmp_path):
    """临时文件库：建好 schema 后关闭；测试内每次 fake_standalone() 开新连接"""
    db_path = str(tmp_path / "chat_test.db")
    db = await aiosqlite.connect(db_path)
    await db.execute(_SCHEMA_SESSIONS)
    await db.execute(_SCHEMA_MESSAGES)
    await db.commit()
    await db.close()
    return db_path


def _patch_standalone(monkeypatch, db_path):
    """批4 P1-3：persist_chat_turn 改走 session_canonical 同步真源，
    测试接缝改为 db_path 参数（不再 patch get_standalone_db）。"""
    orig = chat_archive_service.persist_chat_turn

    async def patched(*args, **kwargs):
        kwargs.setdefault("db_path", db_path)
        return await orig(*args, **kwargs)

    monkeypatch.setattr(chat_archive_service, "persist_chat_turn", patched)


@pytest.mark.asyncio
async def test_persist_turn_creates_session_and_two_messages(monkeypatch, chat_db):
    _patch_standalone(monkeypatch, chat_db)

    ok = await chat_archive_service.persist_chat_turn(
        "uuid-abc-1", "写个开头", "夜色像浸了水的绒布……",
        novel_id="123", title="测试会话", model="deepseek/test-model",
    )
    assert ok is True

    db = await aiosqlite.connect(chat_db)
    cur = await db.execute("SELECT session_key, novel_id, model FROM chat_sessions")
    row = await cur.fetchone()
    assert row[0] == "uuid-abc-1"
    assert row[1] == "123"
    assert row[2] == "deepseek/test-model"

    cur = await db.execute("SELECT session_id, role, content FROM chat_messages ORDER BY id")
    rows = await cur.fetchall()
    assert [(r[1], r[2]) for r in rows] == [("user", "写个开头"), ("assistant", "夜色像浸了水的绒布……")]
    # 消息行挂内部自增 id，不是前端 uuid
    assert all(isinstance(r[0], int) for r in rows)
    await db.close()


@pytest.mark.asyncio
async def test_persist_turn_reuses_same_session_key(monkeypatch, chat_db):
    _patch_standalone(monkeypatch, chat_db)

    for i in range(2):
        ok = await chat_archive_service.persist_chat_turn(
            "uuid-abc-1", f"问{i}", f"答{i}",
        )
        assert ok is True

    db = await aiosqlite.connect(chat_db)
    cur = await db.execute("SELECT COUNT(*) FROM chat_sessions")
    assert (await cur.fetchone())[0] == 1
    cur = await db.execute("SELECT COUNT(*) FROM chat_messages")
    assert (await cur.fetchone())[0] == 4
    await db.close()


@pytest.mark.asyncio
async def test_persist_turn_skips_empty_session_id(monkeypatch, chat_db):
    _patch_standalone(monkeypatch, chat_db)

    assert await chat_archive_service.persist_chat_turn("", "问", "答") is False
    assert await chat_archive_service.persist_chat_turn(None, "问", "答") is False
    assert await chat_archive_service.persist_chat_turn("  ", "问", "答") is False

    db = await aiosqlite.connect(chat_db)
    cur = await db.execute("SELECT COUNT(*) FROM chat_sessions")
    assert (await cur.fetchone())[0] == 0
    await db.close()


@pytest.mark.asyncio
async def test_persist_turn_swallows_db_errors(monkeypatch):
    """旁路纪律：DB 挂了只返回 False，不许把异常抛进对话链路"""

    # db_path 指向目录 → sqlite 打开失败 → 只返回 False
    ok = await chat_archive_service.persist_chat_turn(
        "uuid-1", "问", "答", db_path="/etc/hosts/db")
    assert ok is False


@pytest.mark.asyncio
async def test_delete_session_by_uuid_key_removes_internal_messages(monkeypatch, chat_db):
    _patch_standalone(monkeypatch, chat_db)
    from app.api import chat as chat_api

    async def fake_standalone():
        return await aiosqlite.connect(chat_db)

    # chat.py 在导入时持有自己的 get_standalone_db 引用，必须 patch 使用点。
    monkeypatch.setattr(chat_api, "get_standalone_db", fake_standalone)
    assert await chat_archive_service.persist_chat_turn("uuid-delete-me", "问", "答") is True

    result = await chat_api.delete_session("uuid-delete-me")
    assert result["data"]["deleted"] is True
    internal_id = result["data"]["internal_id"]

    db = await aiosqlite.connect(chat_db)
    cur = await db.execute("SELECT COUNT(*) FROM chat_sessions WHERE id=?", (internal_id,))
    assert (await cur.fetchone())[0] == 0
    cur = await db.execute("SELECT COUNT(*) FROM chat_messages WHERE session_id=?", (internal_id,))
    assert (await cur.fetchone())[0] == 0
    await db.close()

    # 再删一次保持幂等，但不能谎报 deleted=true。
    again = await chat_api.delete_session("uuid-delete-me")
    assert again["data"]["deleted"] is False


@pytest.mark.asyncio
async def test_delete_session_supports_legacy_numeric_internal_id(monkeypatch, chat_db):
    _patch_standalone(monkeypatch, chat_db)
    from app.api import chat as chat_api

    async def fake_standalone():
        return await aiosqlite.connect(chat_db)

    monkeypatch.setattr(chat_api, "get_standalone_db", fake_standalone)
    assert await chat_archive_service.persist_chat_turn("uuid-numeric", "问", "答") is True

    db = await aiosqlite.connect(chat_db)
    cur = await db.execute("SELECT id FROM chat_sessions WHERE session_key='uuid-numeric'")
    internal_id = (await cur.fetchone())[0]
    await db.close()

    result = await chat_api.delete_session(str(internal_id))
    assert result["data"]["deleted"] is True
    assert result["data"]["internal_id"] == internal_id
