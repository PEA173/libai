"""
T-217 统一对话线程：三个入口（global / incubation / editor）共用一套落库规则的闸门。

覆盖：
  a. 创作面板消息 scope=editor 且 project_id/chapter_id 正确
  b. 进入入口时恢复该范围最近一条线程的历史消息（接着上次说）
  c. 全局与孵化写同一套表，scope 各自为 global / incubation
  d. 重生成只加引用，旧消息仍在库（行数不减）
  e. 关键词搜索命中并返回所在线程
  f. 旧 50 会话 / 140 消息迁移后仍可列出、可读
  g. 存储路径是 backend/data/app.db
  h. 删除线程是软删（archived=1），默认查不到、库里仍在
  i. 并发写同一线程不丢消息（msg_key 唯一 + 事务）
  j. 标题自动生成且不覆盖用户改名
"""
import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import aiosqlite
import pytest

from app.core import database, paths
from app.services import chat_thread_service as svc

BACKEND_DIR = Path(__file__).resolve().parent.parent

_LEGACY_DDL = [
    """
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
    """,
    """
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
    """,
]


async def _connect(db_path: str) -> aiosqlite.Connection:
    """与生产同口径：autocommit（isolation_level=None）+ 宽 busy_timeout"""
    conn = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
    await conn.execute("PRAGMA journal_mode=WAL;")
    await conn.execute("PRAGMA busy_timeout=30000;")
    return conn


async def _seed_legacy(db, sessions: int = 50, messages: int = 140) -> None:
    """造出与线上同规模的旧数据：50 个会话、140 条消息。"""
    for i in range(1, sessions + 1):
        await db.execute(
            "INSERT INTO chat_sessions (title, novel_id, chapter_id, model) "
            "VALUES (?, ?, ?, ?)",
            (f"旧对话 {i}", f"n{i % 5}", f"c{i}", "deepseek-chat"),
        )
    # 140 条消息摊到 50 个会话里（前 40 个会话各 3 条，其余各 1 条 → 120+10=130，再补 10 条）
    plan = []
    for sid in range(1, 41):
        plan.extend([(sid, "user"), (sid, "assistant"), (sid, "user")])
    for sid in range(41, 51):
        plan.append((sid, "user"))
    for sid in range(1, 11):
        plan.append((sid, "assistant"))
    assert len(plan) == messages, len(plan)
    for idx, (sid, role) in enumerate(plan):
        await db.execute(
            "INSERT INTO chat_messages (session_id, role, content) VALUES (?, ?, ?)",
            (sid, role, f"旧消息 {idx} 关于灵感与伏笔"),
        )


@pytest.fixture
async def chatted_db(tmp_path):
    db_path = str(tmp_path / "app.db")
    db = await _connect(db_path)
    for ddl in _LEGACY_DDL:
        await db.execute(ddl)
    await _seed_legacy(db)
    await database._init_chat_thread_tables(db)
    await db.commit()
    yield db_path, db
    await db.close()


@pytest.fixture
async def fresh_db(tmp_path):
    db_path = str(tmp_path / "app_fresh.db")
    db = await _connect(db_path)
    for ddl in _LEGACY_DDL:
        await db.execute(ddl)
    await database._init_chat_thread_tables(db)
    await db.commit()
    yield db_path, db
    await db.close()


# ---------- a. 创作面板落库 ----------

async def test_a_editor_message_persisted_with_scope_and_ids(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "novel_7", "chapter_42")
    assert thread["scope"] == "editor"
    assert thread["projectId"] == "novel_7"
    assert thread["chapterId"] == "chapter_42"

    sent = await svc.append_message(
        db, thread["id"], "user", "帮我把这段改成冷色调", msg_key="m-1"
    )
    row = await (
        await db.execute(
            "SELECT m.content, m.role, t.scope, t.project_id, t.chapter_id "
            "FROM chat_messages m JOIN chat_threads t ON t.id=m.thread_id "
            "WHERE m.id=?",
            (sent["id"],),
        )
    ).fetchone()
    assert row[0] == "帮我把这段改成冷色调"
    assert row[1] == "user"
    assert row[2] == "editor"
    assert row[3] == "novel_7"
    assert row[4] == "chapter_42"

    # 另一章节是另一条线程（按章节隔离）
    other = await svc.ensure_thread(db, "editor", "novel_7", "chapter_43")
    assert other["id"] != thread["id"]


async def test_a2_editor_requires_ids_boundary(fresh_db):
    _path, db = fresh_db
    # 只给项目不给章节仍是同一条 editor 线程（区间键区分），但两者都记下来了
    t1 = await svc.ensure_thread(db, "editor", "novel_1", "")
    assert t1["scope"] == "editor"


# ---------- b. 恢复历史 ----------

async def test_b_resume_restores_previous_messages(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "novel_9", "chapter_1")
    await svc.append_message(db, thread["id"], "user", "上一轮的提问", msg_key="b-1")
    await svc.append_message(db, thread["id"], "assistant", "上一轮的回复", msg_key="b-2")

    # 关掉页面 = 丢掉前端内存；重新进来只带 range 信息
    resumed = await svc.resume_thread(db, "editor", "novel_9", "chapter_1")
    assert resumed["thread"]["id"] == thread["id"]
    assert [m["content"] for m in resumed["messages"]] == ["上一轮的提问", "上一轮的回复"]
    assert [m["role"] for m in resumed["messages"]] == ["user", "assistant"]


async def test_b2_resume_scoped_to_chapter(fresh_db):
    _path, db = fresh_db
    t1 = await svc.ensure_thread(db, "editor", "novel_9", "chapter_1")
    await svc.append_message(db, t1["id"], "user", "第一章的话", msg_key="b2-1")

    resumed = await svc.resume_thread(db, "editor", "novel_9", "chapter_2")
    assert resumed["thread"]["id"] != t1["id"]
    assert resumed["messages"] == []


# ---------- c. 三个入口同一套表 ----------

async def test_c_global_and_incubation_share_tables(fresh_db):
    _path, db = fresh_db
    g = await svc.ensure_thread(db, "global")
    i = await svc.ensure_thread(db, "incubation", "proj_abc", "", "outline")
    e = await svc.ensure_thread(db, "editor", "novel_1", "ch_1")

    await svc.append_message(db, g["id"], "user", "全局助手的问题", msg_key="c-1")
    await svc.append_message(db, i["id"], "user", "孵化 AI 的问题", msg_key="c-2")
    await svc.append_message(db, e["id"], "user", "创作面板的问题", msg_key="c-3")

    rows = await (
        await db.execute(
            "SELECT t.scope, m.content FROM chat_messages m "
            "JOIN chat_threads t ON t.id=m.thread_id ORDER BY m.id"
        )
    ).fetchall()
    scopes = {r[0] for r in rows}
    assert scopes == {"global", "incubation", "editor"}

    # 都落在同一张消息表
    total = await (await db.execute("SELECT COUNT(*) FROM chat_messages WHERE thread_id IS NOT NULL")).fetchone()
    assert total[0] == 3

    listed = await svc.list_threads(db, scope="incubation")
    assert [t["id"] for t in listed] == [i["id"]]
    assert listed[0]["stage"] == "outline"
    assert listed[0]["projectId"] == "proj_abc"


async def test_c2_invalid_scope_rejected(fresh_db):
    _path, db = fresh_db
    with pytest.raises(ValueError):
        await svc.ensure_thread(db, "unknown_scope")
    with pytest.raises(ValueError):
        await svc.list_threads(db, scope="nope")


# ---------- d. 重生成不覆盖原文 ----------

async def test_d_regenerate_keeps_original_message(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "n1", "c1")
    first = await svc.append_message(db, thread["id"], "assistant", "第一版回复", msg_key="d-1")
    before = await (await db.execute("SELECT COUNT(*) FROM chat_messages")).fetchone()

    second = await svc.order_message_as_new_version(
        db, thread["id"], "assistant", "第二版回复", supersedes=first["id"], msg_key="d-2"
    )
    after = await (await db.execute("SELECT COUNT(*) FROM chat_messages")).fetchone()

    assert after[0] == before[0] + 1  # 只多一行，旧行没删
    original = await (
        await db.execute(
            "SELECT content, superseded_by FROM chat_messages WHERE id=?", (first["id"],)
        )
    ).fetchone()
    assert original[0] == "第一版回复"
    assert original[1] == second["id"]

    # 默认读回仍然带着原始消息
    msgs = await svc.list_messages(db, thread["id"])
    assert [m["content"] for m in msgs] == ["第一版回复", "第二版回复"]
    # 只要"当前版本"时可以过滤掉被替换的
    current = await svc.list_messages(db, thread["id"], include_superseded=False)
    assert [m["content"] for m in current] == ["第二版回复"]


async def test_d2_supersede_missing_message(fresh_db):
    _path, db = fresh_db
    assert await svc.supersede_message(db, 999999, 1) is False


# ---------- e. 搜索 ----------

async def test_e_search_returns_snippet_and_thread(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "novel_x", "ch_x")
    await svc.append_message(
        db, thread["id"], "user",
        "这一段要写雪落无声的感觉，最好带一点铁锈味", msg_key="e-1",
    )
    await svc.append_message(db, thread["id"], "user", "无关的一条消息", msg_key="e-2")

    hits = await svc.search_messages(db, "铁锈味")
    assert len(hits) == 1
    assert "铁锈味" in hits[0]["snippet"]
    assert hits[0]["threadId"] == thread["id"]
    assert hits[0]["threadTitle"] == thread["title"]
    assert hits[0]["scope"] == "editor"
    assert hits[0]["projectId"] == "novel_x"

    assert await svc.search_messages(db, "   ") == []


async def test_e2_search_escapes_like_wildcards(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "global")
    await svc.append_message(db, thread["id"], "user", "完成度 100% 的那版", msg_key="e2-1")
    hits = await svc.search_messages(db, "100%")
    assert len(hits) == 1
    # % 被转义成字面量，不会把无关消息也捞出来
    assert await svc.search_messages(db, "99%") == []


# ---------- f. 旧数据 ----------

async def test_f_legacy_sessions_and_messages_still_readable(chatted_db):
    _path, db = chatted_db
    sessions = await (await db.execute("SELECT COUNT(*) FROM chat_sessions")).fetchone()
    messages = await (await db.execute("SELECT COUNT(*) FROM chat_messages")).fetchone()
    assert sessions[0] == 50
    assert messages[0] == 140

    threads = await svc.list_threads(db, scope="global", limit=200)
    legacy_threads = [t for t in threads if t["legacySessionId"]]
    assert len(legacy_threads) == 50
    assert all(t["scope"] == "global" for t in legacy_threads)

    # 旧接口口径（按 session_id 读）一条不少
    readable = 0
    for sid in range(1, 51):
        rows = await (
            await db.execute("SELECT COUNT(*) FROM chat_messages WHERE session_id=?", (sid,))
        ).fetchone()
        readable += rows[0]
    assert readable == 140

    # 旧消息也补上了 thread_id 引用
    unmapped = await (
        await db.execute("SELECT COUNT(*) FROM chat_messages WHERE thread_id IS NULL")
    ).fetchone()
    assert unmapped[0] == 0


async def test_f2_legacy_migration_is_idempotent(chatted_db):
    _path, db = chatted_db
    state1 = await svc.legacy_migration_state(db)
    state2 = await svc.legacy_migration_state(db)
    assert state1 == state2
    assert state1["legacySessions"] == 50
    assert state1["legacyMessages"] == 140
    assert state1["mappedSessions"] == 50
    assert state1["legacyThreads"] == 50


async def test_f3_legacy_threads_do_not_hijack_global_entry(chatted_db):
    """旧会话迁移后必须独占 legacy 范围：否则全局入口的"最近一条线程"会被旧会话抢走，
    新写的全局对话会落进某条旧会话里（该缺陷已在 T-217 实测中触发过一次）。"""
    _path, db = chatted_db
    native = await svc.ensure_thread(db, "global")
    assert native["legacySessionId"] is None
    assert native["rangeKey"] == "global|||"

    resumed = await svc.resume_thread(db, "global", create=False)
    assert resumed["thread"]["id"] == native["id"]

    legacy = [
        t for t in await svc.list_threads(db, scope="global", limit=200)
        if t["legacySessionId"]
    ]
    assert len(legacy) == 50
    assert all(t["rangeKey"].startswith("global|||#legacy") for t in legacy)


# ---------- g. 存储路径 ----------

def test_g_database_path_is_backend_data_app_db():
    # 运行时一致性：服务读写的路径就是 paths.DATABASE_PATH
    assert paths.DATABASE_PATH.name == "app.db"
    assert paths.DATABASE_PATH.parent == paths.DATA_DIR
    assert (paths.DATA_DIR / "app.db") == paths.DATABASE_PATH

    # 默认值（未改道）必须是 backend/data/app.db
    env = {k: v for k, v in os.environ.items() if k != "LIZUI_DATA_DIR"}
    env["PYTHONIOENCODING"] = "utf-8"
    out = subprocess.run(
        [sys.executable, "-c",
         "from app.core import paths; print(paths.DATABASE_PATH)"],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=180,
    )
    assert out.returncode == 0, out.stderr
    printed = Path(out.stdout.strip())
    assert printed.name == "app.db"
    assert printed.parent.name == "data"
    assert printed.parent.parent == BACKEND_DIR


async def test_h_delete_messages_by_keys_only_removes_listed_messages(fresh_db, monkeypatch):
    _path, db = fresh_db
    from app.api import chat_threads as api

    async def fake_standalone():
        # 与生产一致：每次调用独立开连接；fixture 的连接继续负责断言查询。
        return await _connect(_path)

    monkeypatch.setattr(api, "get_standalone_db", fake_standalone)
    thread = await svc.ensure_thread(db, "global")
    await svc.append_message(db, thread["id"], "user", "A 会话问题", msg_key="global|::msg-a1")
    await svc.append_message(db, thread["id"], "assistant", "A 会话回答", msg_key="global|::msg-a2")
    await svc.append_message(db, thread["id"], "user", "B 会话必须保留", msg_key="global|::msg-b1")

    result = await api.delete_thread_messages_by_keys(
        thread["id"],
        api.DeleteMessagesByKeysRequest(msg_keys=["global|::msg-a1", "global|::msg-a2"]),
    )
    assert result["data"]["deleted"] == 2
    rows = await (await db.execute("SELECT msg_key FROM chat_messages WHERE thread_id=?", (thread["id"],))).fetchall()
    assert [r[0] for r in rows] == ["global|::msg-b1"]


# ---------- h. 软删 ----------

async def test_h_delete_is_soft(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "n2", "c2")
    await svc.append_message(db, thread["id"], "user", "删掉前的一条", msg_key="h-1")

    assert await svc.soft_delete_thread(db, thread["id"]) is True

    # 默认查询看不到
    assert await svc.list_threads(db, scope="editor", project_id="n2") == []
    # 显式要归档的还能看到
    archived = await svc.list_threads(
        db, scope="editor", project_id="n2", include_archived=True
    )
    assert [t["id"] for t in archived] == [thread["id"]]
    # 数据库里线程与消息都还在
    row = await (
        await db.execute("SELECT archived FROM chat_threads WHERE id=?", (thread["id"],))
    ).fetchone()
    assert row[0] == 1
    msgs = await (
        await db.execute("SELECT COUNT(*) FROM chat_messages WHERE thread_id=?", (thread["id"],))
    ).fetchone()
    assert msgs[0] == 1
    # 软删后新写会另起一条线程，不复用被删的那条
    fresh = await svc.ensure_thread(db, "editor", "n2", "c2")
    assert fresh["id"] != thread["id"]


# ---------- i. 并发写 ----------

async def test_i_concurrent_writes_lose_nothing(fresh_db):
    db_path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "n3", "c3")

    conn_a = await _connect(db_path)
    conn_b = await _connect(db_path)
    try:
        async def writer(conn, tag: str):
            for i in range(25):
                await svc.append_message(
                    conn, thread["id"], "user", f"{tag}-{i}", msg_key=f"{tag}-{i}"
                )

        await asyncio.gather(writer(conn_a, "A"), writer(conn_b, "B"))
    finally:
        await conn_a.close()
        await conn_b.close()

    rows = await (
        await db.execute("SELECT COUNT(*) FROM chat_messages WHERE thread_id=?", (thread["id"],))
    ).fetchone()
    assert rows[0] == 50

    # 同一 msg_key 两边重复写 → 只落地一行
    conn_a = await _connect(db_path)
    conn_b = await _connect(db_path)
    try:
        res = await asyncio.gather(
            svc.append_message(conn_a, thread["id"], "user", "同一条", msg_key="shared-key"),
            svc.append_message(conn_b, thread["id"], "user", "同一条", msg_key="shared-key"),
        )
    finally:
        await conn_a.close()
        await conn_b.close()
    assert res[0]["id"] == res[1]["id"]
    dup = await (
        await db.execute("SELECT COUNT(*) FROM chat_messages WHERE msg_key='shared-key'")
    ).fetchone()
    assert dup[0] == 1


# ---------- j. 标题 ----------

async def test_j_auto_title_not_overwriting_user_rename(fresh_db):
    _path, db = fresh_db
    thread = await svc.ensure_thread(db, "editor", "n4", "c4")
    assert thread["title"] == "新对话"

    assert await svc.auto_title(db, thread["id"], svc.derive_title("帮我写一段雪夜追杀")) is True
    assert (await svc.get_thread(db, thread["id"]))["title"] == "帮我写一段雪夜追杀"

    # 用户改名 → 锁住
    await svc.rename_thread(db, thread["id"], "我的雪夜")
    assert await svc.auto_title(db, thread["id"], "另一段自动标题") is False
    assert (await svc.get_thread(db, thread["id"]))["title"] == "我的雪夜"


async def test_j2_derive_title_flattens_and_truncates():
    assert svc.derive_title("  多行\n标题   测试 ") == "多行 标题 测试"
    assert svc.derive_title("") == "新对话"
    assert len(svc.derive_title("字" * 100)) == svc.TITLE_MAX_LEN
