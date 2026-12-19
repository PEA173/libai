# -*- coding: utf-8 -*-
"""P1-3 会话单一真源（批4）。

真源定版：服务端 chat_sessions（session_key=前端会话键）+
chat_messages（session_id 归属、msg_key 幂等、meta 存结构化字段
timeline/toolCalls/thinking/userQuestions/status 等）。
其余三份降级为镜像/缓存，不再是恢复依据：
- localStorage 会话：前端缓存（刷新先显、随后与服务端对账合并）；
- chat_threads 线程表：范围镜像（消息同表，thread_id 引用保留）；
- 磁盘归档 .novel_assistant/.../chats：人类可读备份。
DSH 内核 session 映射只是续接指针，不是会话内容真源。

迁移纪律：只增不删、幂等可重复跑；跑前必须备份 app.db
（调用方负责，见 migrate 的 backup_path 参数可自动备份）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 前端 Message 中进 meta 的结构化字段（content/role/timestamp 单独列）
META_FIELDS = (
    "status", "thinking", "timeline", "toolCalls", "userQuestions",
    "errorKind", "failureReason", "failureNextStep", "partialContent",
    "durationMs", "usage", "sources", "qualityGate", "citations",
    "unverifiedClaims", "displayContent", "interrupted",
)
SESSION_META_FIELDS = (
    "scope", "projectId", "novelId", "targetTitle", "model",
    "modelProvider", "pinnedAt", "archivedAt", "titleManual",
    "summaryTitle", "summaryUpdatedAt", "summaryMessageCount",
)


def _db_path(db_path: Optional[str | Path]) -> Path:
    if db_path is not None:
        return Path(db_path)
    from app.core.paths import DATABASE_PATH

    return Path(DATABASE_PATH)


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    path = _db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def ensure_canonical_schema(conn: sqlite3.Connection) -> None:
    """补齐真源所需列/索引（幂等，只增不删）。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chat_sessions ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT DEFAULT '新对话',"
        "novel_id TEXT DEFAULT NULL, chapter_id TEXT DEFAULT NULL,"
        "model TEXT DEFAULT '', system_prompt TEXT DEFAULT '',"
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,"
        "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chat_messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL,"
        "role TEXT NOT NULL, content TEXT NOT NULL, model TEXT DEFAULT '',"
        "tokens INTEGER DEFAULT 0,"
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    sess_cols = _columns(conn, "chat_sessions")
    for col, ddl in (
        ("session_key", "ALTER TABLE chat_sessions ADD COLUMN session_key TEXT"),
        ("scope_key", "ALTER TABLE chat_sessions ADD COLUMN scope_key TEXT DEFAULT 'global'"),
        ("meta_json", "ALTER TABLE chat_sessions ADD COLUMN meta_json TEXT DEFAULT '{}'"),
    ):
        if col not in sess_cols:
            conn.execute(ddl)
    msg_cols = _columns(conn, "chat_messages")
    for col, ddl in (
        ("thread_id", "ALTER TABLE chat_messages ADD COLUMN thread_id INTEGER"),
        ("msg_key", "ALTER TABLE chat_messages ADD COLUMN msg_key TEXT"),
        ("meta", "ALTER TABLE chat_messages ADD COLUMN meta TEXT"),
        ("superseded_by", "ALTER TABLE chat_messages ADD COLUMN superseded_by INTEGER"),
    ):
        if col not in msg_cols:
            conn.execute(ddl)
    # session_key 唯一（NULL 不参与）：同前端会话键只能一行真源。
    # 存量若已有重复键，唯一索引会失败——先由 migrate 合并再建。
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_sessions_key_unique "
            "ON chat_sessions(session_key) WHERE session_key IS NOT NULL")
    except sqlite3.IntegrityError:
        logger.warning("[session_canonical] session_key 有重复，待迁移合并后建唯一索引")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_messages_msg_key "
        "ON chat_messages(msg_key) WHERE msg_key IS NOT NULL")
    conn.commit()


def backup_database(db_path: Optional[str | Path] = None,
                    backup_path: Optional[str | Path] = None) -> str:
    """SQLite 在线备份（WAL 安全），返回备份路径。"""
    src = _db_path(db_path)
    if backup_path is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_path = src.with_name(f"{src.name}.bak-{stamp}")
    dst = Path(backup_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as sconn, \
            sqlite3.connect(str(dst)) as dconn:
        sconn.backup(dconn)
    return str(dst)


def migrate_single_source(
    db_path: Optional[str | Path] = None,
    *,
    backup_path: Optional[str | Path] = None,
    make_backup: bool = True,
) -> dict[str, Any]:
    """四份存储收敛迁移（幂等，两遍结果一致）。

    1. 备份 app.db（make_backup 时）；
    2. 补列/索引；session_key 重复行合并到最早一行（消息改挂，
       重复行 meta 标 merged_into，不删行）；
    3. 线程原生消息（session_id=0 且有 thread_id）补真源会话行
       （session_key='thread:<id>'）并改挂 session_id；
    4. 返回计数报告。localStorage/磁盘归档由前端同步端点导入，
       不在此猜测文件位置。
    """
    report: dict[str, Any] = {"backup": "", "merged_sessions": 0,
                              "thread_sessions_created": 0,
                              "thread_messages_rehomed": 0}
    if make_backup:
        report["backup"] = backup_database(db_path, backup_path)
    with _connect(db_path) as conn:
        ensure_canonical_schema(conn)
        # 2. 重复 session_key 合并
        dup_keys = [r[0] for r in conn.execute(
            "SELECT session_key FROM chat_sessions "
            "WHERE session_key IS NOT NULL AND session_key != '' "
            "GROUP BY session_key HAVING COUNT(*) > 1")]
        for key in dup_keys:
            rows = conn.execute(
                "SELECT id, meta_json FROM chat_sessions WHERE session_key=? "
                "ORDER BY id ASC", (key,)).fetchall()
            keeper = rows[0]["id"]
            for row in rows[1:]:
                conn.execute(
                    "UPDATE chat_messages SET session_id=? WHERE session_id=?",
                    (keeper, row["id"]))
                try:
                    meta = json.loads(row["meta_json"] or "{}")
                except (ValueError, TypeError):
                    meta = {}
                meta["merged_into"] = keeper
                conn.execute(
                    "UPDATE chat_sessions SET session_key=NULL, meta_json=? "
                    "WHERE id=?", (json.dumps(meta, ensure_ascii=False), row["id"]))
                report["merged_sessions"] += 1
        conn.commit()
        ensure_canonical_schema(conn)  # 合并后唯一索引可建
        # 3. 线程原生消息补真源会话
        if "chat_threads" in {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}:
            thread_ids = [r[0] for r in conn.execute(
                "SELECT DISTINCT thread_id FROM chat_messages "
                "WHERE (session_id IS NULL OR session_id=0) "
                "AND thread_id IS NOT NULL")]
            now = datetime.now().isoformat()
            for tid in thread_ids:
                key = f"thread:{tid}"
                row = conn.execute(
                    "SELECT id FROM chat_sessions WHERE session_key=?",
                    (key,)).fetchone()
                if row is None:
                    trow = conn.execute(
                        "SELECT title, scope, project_id, created_at, updated_at "
                        "FROM chat_threads WHERE id=?", (tid,)).fetchone()
                    cur = conn.execute(
                        "INSERT INTO chat_sessions (title, model, session_key,"
                        " scope_key, meta_json, created_at, updated_at) "
                        "VALUES (?, '', ?, ?, ?, ?, ?)",
                        ((trow["title"] if trow else "新对话") or "新对话", key,
                         (trow["scope"] if trow else "global") or "global",
                         json.dumps({"threadId": tid,
                                     "projectId": (trow["project_id"] if trow else "") or ""},
                                    ensure_ascii=False),
                         (trow["created_at"] if trow else now) or now,
                         (trow["updated_at"] if trow else now) or now))
                    sid = cur.lastrowid
                    report["thread_sessions_created"] += 1
                else:
                    sid = row["id"]
                cur = conn.execute(
                    "UPDATE chat_messages SET session_id=? "
                    "WHERE thread_id=? AND (session_id IS NULL OR session_id=0)",
                    (sid, tid))
                report["thread_messages_rehomed"] += int(cur.rowcount or 0)
            conn.commit()
        report["sessions"] = conn.execute(
            "SELECT COUNT(*) FROM chat_sessions WHERE session_key IS NOT NULL"
        ).fetchone()[0]
        report["messages"] = conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE session_id > 0"
        ).fetchone()[0]
        report["orphan_messages"] = conn.execute(
            "SELECT COUNT(*) FROM chat_messages "
            "WHERE session_id IS NULL OR session_id=0").fetchone()[0]
    logger.info("[session_canonical] 迁移报告 %s", report)
    return report


def _session_meta(session: dict) -> dict:
    meta = {k: session[k] for k in SESSION_META_FIELDS
            if session.get(k) not in (None, "")}
    return meta


def sync_session(session: dict, messages: list[dict],
                 db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """前端会话整份同步进真源（幂等 upsert）。

    消息按 msg_key='<session_key>:<message_id>' 唯一；已存在则更新
    content/meta（流式快照→终稿同一行演进，不重复落行）。
    返回 {session_key, inserted, updated, total}。
    """
    key = str((session or {}).get("id") or "").strip()
    if not key:
        return {"ok": False, "error": "missing_session_id"}
    now = datetime.now().isoformat()
    inserted = updated = 0
    with _connect(db_path) as conn:
        ensure_canonical_schema(conn)
        meta = _session_meta(session)
        scope = str(session.get("scope") or "global")
        row = conn.execute(
            "SELECT id FROM chat_sessions WHERE session_key=?", (key,)).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO chat_sessions (title, novel_id, model, session_key,"
                " scope_key, meta_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (str(session.get("title") or "新对话"),
                 str(session.get("novelId")) if session.get("novelId") else None,
                 str(session.get("model") or ""), key, scope,
                 json.dumps(meta, ensure_ascii=False),
                 str(session.get("createdAt") or now),
                 str(session.get("updatedAt") or now)))
            sid = cur.lastrowid
        else:
            sid = row["id"]
            conn.execute(
                "UPDATE chat_sessions SET title=?, novel_id=?, model=?,"
                " scope_key=?, meta_json=?, updated_at=? WHERE id=?",
                (str(session.get("title") or "新对话"),
                 str(session.get("novelId")) if session.get("novelId") else None,
                 str(session.get("model") or ""), scope,
                 json.dumps(meta, ensure_ascii=False),
                 str(session.get("updatedAt") or now), sid))
        for msg in messages or []:
            if not isinstance(msg, dict):
                continue
            mid = str(msg.get("id") or "").strip()
            role = str(msg.get("role") or "")
            if not mid or role not in ("user", "assistant", "system"):
                continue
            content = str(msg.get("content") or "")
            msg_meta = {k: msg[k] for k in META_FIELDS
                        if msg.get(k) not in (None, "", [], {})}
            msg_key = f"{key}:{mid}"
            existing = conn.execute(
                "SELECT id FROM chat_messages WHERE msg_key=?",
                (msg_key,)).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO chat_messages (session_id, role, content,"
                    " model, msg_key, meta, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sid, role, content, str(msg.get("model") or ""), msg_key,
                     json.dumps(msg_meta, ensure_ascii=False),
                     str(msg.get("timestamp") or now)))
                inserted += 1
            else:
                conn.execute(
                    "UPDATE chat_messages SET session_id=?, role=?, content=?,"
                    " meta=? WHERE id=?",
                    (sid, role, content,
                     json.dumps(msg_meta, ensure_ascii=False), existing["id"]))
                updated += 1
        conn.commit()
        total = conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE session_id=?",
            (sid,)).fetchone()[0]
    return {"ok": True, "session_key": key, "inserted": inserted,
            "updated": updated, "total": int(total)}


def list_canonical_sessions(limit: int = 50, messages_per_session: int = 100,
                            db_path: Optional[str | Path] = None) -> list[dict]:
    """读真源会话（含结构化 meta 还原的前端 Message 形状），供前端对账。"""
    with _connect(db_path) as conn:
        ensure_canonical_schema(conn)
        rows = conn.execute(
            "SELECT * FROM chat_sessions WHERE session_key IS NOT NULL "
            "AND session_key != '' ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit), 200)),)).fetchall()
        out: list[dict] = []
        for row in rows:
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except (ValueError, TypeError):
                meta = {}
            if meta.get("merged_into"):
                continue
            msgs = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id=? "
                "ORDER BY id DESC LIMIT ?",
                (row["id"], max(1, min(int(messages_per_session), 500)))).fetchall()
            messages = []
            for m in reversed(msgs):
                try:
                    mmeta = json.loads(m["meta"] or "{}")
                except (ValueError, TypeError):
                    mmeta = {}
                msg_key = str(m["msg_key"] or "")
                mid = msg_key.split(":", 1)[1] if ":" in msg_key else str(m["id"])
                messages.append({
                    "id": mid, "role": m["role"], "content": m["content"] or "",
                    "timestamp": str(m["created_at"] or ""),
                    **{k: v for k, v in mmeta.items() if k in META_FIELDS},
                })
            out.append({
                "id": row["session_key"], "title": row["title"] or "新对话",
                "messages": messages,
                "createdAt": str(row["created_at"] or ""),
                "updatedAt": str(row["updated_at"] or ""),
                "scope": meta.get("scope") or row["scope_key"] or "global",
                **{k: v for k, v in meta.items()
                   if k in SESSION_META_FIELDS and k != "scope"},
            })
        return out


def turn_msg_keys(session_key: str, turn_key: str) -> tuple[str, str]:
    base = f"{session_key}:turn:{turn_key}"
    return f"{base}:user", f"{base}:assistant"


def persist_turn_sync(
    session_key: str, user_message: str, assistant_message: str,
    *, novel_id: Optional[str] = None, title: str = "", model: str = "",
    scope_key: str = "global", turn_key: str = "",
    meta: Optional[dict] = None,
    db_path: Optional[str | Path] = None,
) -> bool:
    """一轮对话落真源（幂等：turn_key 相同重复调用不重复落行；
    无 turn_key 时按内容指纹+分钟桶去重，防 done 重试双写）。"""
    key = str(session_key or "").strip()
    if not key or not (user_message or "").strip() \
            or not (assistant_message or "").strip():
        return False
    if not turn_key:
        digest = hashlib.sha256(
            f"{user_message}\n{assistant_message}".encode("utf-8")).hexdigest()[:16]
        turn_key = f"auto-{digest}-{int(time.time() // 60)}"
    user_key, asst_key = turn_msg_keys(key, turn_key)
    now = datetime.now().isoformat()
    try:
        with _connect(db_path) as conn:
            ensure_canonical_schema(conn)
            row = conn.execute(
                "SELECT id FROM chat_sessions WHERE session_key=?",
                (key,)).fetchone()
            if row is None:
                cur = conn.execute(
                    "INSERT INTO chat_sessions (title, novel_id, model,"
                    " session_key, scope_key, meta_json, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, '{}', ?, ?)",
                    (title or "新对话", novel_id, model or "", key,
                     scope_key or "global", now, now))
                sid = cur.lastrowid
            else:
                sid = row["id"]
            for role, content, msg_key, mmeta in (
                ("user", user_message, user_key, {}),
                ("assistant", assistant_message, asst_key, dict(meta or {})),
            ):
                conn.execute(
                    "INSERT OR IGNORE INTO chat_messages (session_id, role,"
                    " content, model, msg_key, meta, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sid, role, content, model or "", msg_key,
                     json.dumps(mmeta, ensure_ascii=False), now))
            conn.execute(
                "UPDATE chat_sessions SET updated_at=? WHERE id=?", (now, sid))
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - 持久化旁路不打断对话
        logger.warning("[session_canonical] 轮次落真源失败（旁路）: %s", exc)
        return False
