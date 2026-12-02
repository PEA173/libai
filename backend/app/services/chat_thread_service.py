"""
T-217 统一对话线程服务

三个入口（全局 AI 助手 / 孵化 AI / 创作面板）共用同一套落库规则：
  - 线程表 chat_threads 用 scope 区分入口（global | incubation | editor）；
  - 消息一律进 chat_messages，用 thread_id 归属线程，session_id 保留旧接口兼容；
  - 重生成/改写只写 superseded_by 引用，原始消息物理保留；
  - 删除线程只置 archived=1（软删），数据库行不被删除。

所有函数都吃一个已打开的 aiosqlite 连接，事务由调用方或本模块显式管理。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from app.core.database import build_chat_range_key

logger = logging.getLogger(__name__)

SCOPE_GLOBAL = "global"
SCOPE_INCUBATION = "incubation"
SCOPE_EDITOR = "editor"
VALID_SCOPES = (SCOPE_GLOBAL, SCOPE_INCUBATION, SCOPE_EDITOR)

# 线程原生消息在旧 chat_sessions 表里没有对应会话，用 0 作哨兵值占住 NOT NULL 列。
# 旧接口按 session_id 读，真实会话 id 从 1 开始，不会撞上。
THREAD_NATIVE_SESSION_ID = 0

DEFAULT_TITLE = "新对话"
TITLE_MAX_LEN = 24

_THREAD_COLS = (
    "id, thread_key, range_key, scope, project_id, chapter_id, stage, title, "
    "title_locked, legacy_session_id, created_at, updated_at, archived"
)
_MSG_COLS = (
    "id, thread_id, session_id, role, content, model, tokens, created_at, "
    "superseded_by, msg_key, meta"
)


# ---------- 基础工具 ----------

def normalize_scope(scope: Optional[str]) -> str:
    value = (scope or SCOPE_GLOBAL).strip().lower()
    if value not in VALID_SCOPES:
        raise ValueError(f"未知对话范围: {scope}")
    return value


def derive_title(text: str, limit: int = TITLE_MAX_LEN) -> str:
    """从一条消息里提炼会话标题：压平空白、截断，绝不返回空串。"""
    flat = " ".join((text or "").split())
    if not flat:
        return DEFAULT_TITLE
    return flat[:limit]


def _now() -> str:
    return datetime.now().isoformat()


def _thread_row_to_dict(row) -> Dict[str, Any]:
    return {
        "id": row[0],
        "threadKey": row[1],
        "rangeKey": row[2],
        "scope": row[3],
        "projectId": row[4] or "",
        "chapterId": row[5] or "",
        "stage": row[6] or "",
        "title": row[7] or DEFAULT_TITLE,
        "titleLocked": bool(row[8]),
        "legacySessionId": row[9],
        "createdAt": row[10] or "",
        "updatedAt": row[11] or "",
        "archived": bool(row[12]),
    }


def _msg_row_to_dict(row) -> Dict[str, Any]:
    return {
        "id": row[0],
        "threadId": row[1],
        "legacySessionId": row[2],
        "role": row[3],
        "content": row[4] or "",
        "model": row[5] or "",
        "tokens": row[6] or 0,
        "createdAt": row[7] or "",
        "supersededBy": row[8],
        "msgKey": row[9],
        "meta": row[10],
    }


async def _fetchone(db, sql: str, params: Iterable = ()):
    cursor = await db.execute(sql, tuple(params))
    return await cursor.fetchone()


async def _fetchall(db, sql: str, params: Iterable = ()):
    cursor = await db.execute(sql, tuple(params))
    return await cursor.fetchall()


# ---------- 线程 ----------

async def get_thread(db, thread_id) -> Optional[Dict[str, Any]]:
    row = await _fetchone(
        db, f"SELECT {_THREAD_COLS} FROM chat_threads WHERE id=?", (thread_id,)
    )
    return _thread_row_to_dict(row) if row else None


async def find_active_thread(
    db,
    scope: str,
    project_id: Optional[str] = None,
    chapter_id: Optional[str] = None,
    stage: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    range_key = build_chat_range_key(scope, project_id, chapter_id, stage)
    row = await _fetchone(
        db,
        f"SELECT {_THREAD_COLS} FROM chat_threads "
        "WHERE range_key=? AND archived=0 "
        "ORDER BY updated_at DESC, id DESC LIMIT 1",
        (range_key,),
    )
    return _thread_row_to_dict(row) if row else None


async def ensure_thread(
    db,
    scope: str,
    project_id: Optional[str] = None,
    chapter_id: Optional[str] = None,
    stage: Optional[str] = None,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """取该范围最近一条在线线程；没有就建一条（并发下靠 thread_key 唯一索引兜住）。"""
    scope = normalize_scope(scope)
    existing = await find_active_thread(db, scope, project_id, chapter_id, stage)
    if existing:
        return existing

    range_key = build_chat_range_key(scope, project_id, chapter_id, stage)
    base_key = range_key or "|" * 3
    now = _now()
    candidate = base_key
    for attempt in range(8):
        suffix = "" if attempt == 0 else f"#{int(datetime.now().timestamp() * 1000)}{attempt}"
        candidate = f"{base_key}{suffix}"
        try:
            await db.execute(
                "INSERT INTO chat_threads "
                "(thread_key, range_key, scope, project_id, chapter_id, stage, title, "
                " title_locked, legacy_session_id, created_at, updated_at, archived) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, 0)",
                (
                    candidate, range_key, scope,
                    (project_id or ""), (chapter_id or ""), (stage or ""),
                    title or DEFAULT_TITLE, now, now,
                ),
            )
            await db.commit()
            break
        except Exception as exc:  # 唯一键冲突 → 换后缀重试；其它错误照旧抛出
            if "UNIQUE" not in str(exc).upper():
                raise
            logger.debug(f"[chat_threads] thread_key 冲突，换后缀重试: {candidate}")

    row = await _fetchone(
        db, f"SELECT {_THREAD_COLS} FROM chat_threads WHERE thread_key=?", (candidate,)
    )
    if row is None:
        raise RuntimeError("创建对话线程失败")
    return _thread_row_to_dict(row)


async def list_threads(
    db,
    scope: Optional[str] = None,
    project_id: Optional[str] = None,
    chapter_id: Optional[str] = None,
    stage: Optional[str] = None,
    include_archived: bool = False,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    where: List[str] = []
    params: List[Any] = []
    if scope:
        where.append("scope=?")
        params.append(normalize_scope(scope))
    if project_id is not None:
        where.append("project_id=?")
        params.append((project_id or "").strip())
    if chapter_id is not None:
        where.append("chapter_id=?")
        params.append((chapter_id or "").strip())
    if stage is not None:
        where.append("stage=?")
        params.append((stage or "").strip())
    if not include_archived:
        where.append("archived=0")
    sql = f"SELECT {_THREAD_COLS} FROM chat_threads"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 50), 500)))
    rows = await _fetchall(db, sql, params)
    return [_thread_row_to_dict(r) for r in rows]


async def rename_thread(db, thread_id, title: str) -> Optional[Dict[str, Any]]:
    """用户手动改名 → 锁住标题，之后的自动生成不再覆盖。"""
    clean = (title or "").strip() or DEFAULT_TITLE
    await db.execute(
        "UPDATE chat_threads SET title=?, title_locked=1, updated_at=? WHERE id=?",
        (clean, _now(), thread_id),
    )
    await db.commit()
    return await get_thread(db, thread_id)


async def auto_title(db, thread_id, title: str) -> bool:
    """自动标题：只在用户没改过名时生效。返回是否真的写了。"""
    clean = (title or "").strip()
    if not clean or clean == DEFAULT_TITLE:
        return False
    row = await _fetchone(
        db, "SELECT title, title_locked FROM chat_threads WHERE id=?", (thread_id,)
    )
    if row is None:
        return False
    if row[1]:
        return False
    if (row[0] or DEFAULT_TITLE) not in (DEFAULT_TITLE, ""):
        return False
    await db.execute("UPDATE chat_threads SET title=? WHERE id=?", (clean, thread_id))
    await db.commit()
    return True


async def soft_delete_thread(db, thread_id) -> bool:
    """软删：只置 archived=1，消息一行不删。"""
    await db.execute(
        "UPDATE chat_threads SET archived=1, updated_at=? WHERE id=?",
        (_now(), thread_id),
    )
    await db.commit()
    row = await _fetchone(db, "SELECT archived FROM chat_threads WHERE id=?", (thread_id,))
    return bool(row and row[0])


# ---------- 消息 ----------

async def append_message(
    db,
    thread_id,
    role: str,
    content: str,
    model: Optional[str] = None,
    msg_key: Optional[str] = None,
    meta: Optional[str] = None,
) -> Dict[str, Any]:
    """追加一条消息。

    msg_key 跨端幂等：同一个 key 重复写只有第一行落地（并发写不重复、不丢）。
    """
    if not role:
        raise ValueError("role 不能为空")
    if content is None:
        raise ValueError("content 不能为空")

    started = False
    try:
        await db.execute("BEGIN IMMEDIATE")
        started = True
    except Exception:
        started = False  # 已在事务里（调用方管事务），直接写

    try:
        now = _now()
        await db.execute(
            "INSERT OR IGNORE INTO chat_messages "
            "(session_id, thread_id, role, content, model, msg_key, meta, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                THREAD_NATIVE_SESSION_ID, thread_id, role, content,
                model or "", msg_key, meta, now,
            ),
        )
        created = True
        if msg_key:
            row = await _fetchone(
                db, "SELECT id FROM chat_messages WHERE msg_key=?", (msg_key,)
            )
            if row is None:
                raise RuntimeError("消息写入失败")
            msg_id = row[0]
            dup = await _fetchone(
                db,
                "SELECT COUNT(*) FROM chat_messages WHERE msg_key=?",
                (msg_key,),
            )
            created = bool(dup and dup[0] == 1)
        else:
            row = await _fetchone(db, "SELECT last_insert_rowid()")
            msg_id = row[0]
            created = True

        await db.execute(
            "UPDATE chat_threads SET updated_at=? WHERE id=?", (now, thread_id)
        )
        if started:
            await db.commit()
    except Exception:
        if started:
            try:
                await db.rollback()
            except Exception as _e:
                logger.warning(f"[chat_threads] 回滚失败: {_e}")
        raise

    return {"id": msg_id, "created": created, "threadId": thread_id}


async def list_messages(
    db,
    thread_id,
    limit: int = 200,
    include_superseded: bool = True,
) -> List[Dict[str, Any]]:
    """按 id 升序返回线程消息；默认把被重生成替换掉的旧消息一起带上（原始永久保留）。"""
    sql = f"SELECT {_MSG_COLS} FROM chat_messages WHERE thread_id=?"
    if not include_superseded:
        sql += " AND superseded_by IS NULL"
    sql += " ORDER BY id ASC LIMIT ?"
    rows = await _fetchall(db, sql, (thread_id, max(1, min(int(limit or 200), 2000))))
    return [_msg_row_to_dict(r) for r in rows]


async def supersede_message(db, old_message_id, new_message_id) -> bool:
    """重生成：新消息写好后，只在旧消息上留一个引用，不删不改原文。"""
    row = await _fetchone(db, "SELECT id FROM chat_messages WHERE id=?", (old_message_id,))
    if row is None:
        return False
    await db.execute(
        "UPDATE chat_messages SET superseded_by=? WHERE id=?",
        (new_message_id, old_message_id),
    )
    await db.commit()
    return True


async def order_message_as_new_version(
    db, thread_id, role: str, content: str, supersedes=None,
    model: Optional[str] = None, msg_key: Optional[str] = None,
) -> Dict[str, Any]:
    """新版本消息 + 旧版本引用：一次调用完成"重生成但原始保留"。"""
    result = await append_message(
        db, thread_id, role, content, model=model, msg_key=msg_key
    )
    if supersedes:
        await supersede_message(db, supersedes, result["id"])
    return result


# ---------- 续聊 ----------

async def resume_thread(
    db,
    scope: str,
    project_id: Optional[str] = None,
    chapter_id: Optional[str] = None,
    stage: Optional[str] = None,
    limit: int = 200,
    create: bool = True,
) -> Dict[str, Any]:
    """进入任一入口时恢复该范围最近一条线程（含历史消息）。

    create=False 只读：光打开入口不会凭空建出一条空线程。
    """
    if create:
        thread = await ensure_thread(db, scope, project_id, chapter_id, stage)
    else:
        thread = await find_active_thread(db, scope, project_id, chapter_id, stage)
    if thread is None:
        return {"thread": None, "messages": []}
    messages = await list_messages(db, thread["id"], limit=limit)
    return {"thread": thread, "messages": messages}


# ---------- 搜索 ----------

def build_snippet(content: str, keyword: str, radius: int = 40) -> str:
    text = content or ""
    lowered = text.lower()
    needle = (keyword or "").lower()
    idx = lowered.find(needle) if needle else -1
    if idx < 0:
        return text[: radius * 2]
    start = max(0, idx - radius)
    end = min(len(text), idx + len(needle) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def search_messages(
    db,
    keyword: str,
    scope: Optional[str] = None,
    project_id: Optional[str] = None,
    limit: int = 20,
    include_archived: bool = False,
) -> List[Dict[str, Any]]:
    """关键词搜历史消息，返回命中片段 + 所属线程。"""
    term = (keyword or "").strip()
    if not term:
        return []
    where = ["m.content LIKE ? ESCAPE '\\'"]
    params: List[Any] = [f"%{_escape_like(term)}%"]
    if scope:
        where.append("t.scope=?")
        params.append(normalize_scope(scope))
    if project_id is not None:
        where.append("t.project_id=?")
        params.append((project_id or "").strip())
    if not include_archived:
        where.append("t.archived=0")
    sql = (
        "SELECT m.id, m.role, m.content, m.created_at, m.thread_id, m.superseded_by, "
        "       t.scope, t.title, t.project_id, t.chapter_id, t.stage "
        "FROM chat_messages m JOIN chat_threads t ON t.id = m.thread_id "
        "WHERE " + " AND ".join(where) + " ORDER BY m.id DESC LIMIT ?"
    )
    params.append(max(1, min(int(limit or 20), 200)))
    rows = await _fetchall(db, sql, params)
    hits: List[Dict[str, Any]] = []
    for row in rows:
        hits.append({
            "messageId": row[0],
            "role": row[1],
            "snippet": build_snippet(row[2] or "", term),
            "createdAt": row[3] or "",
            "threadId": row[4],
            "supersededBy": row[5],
            "scope": row[6],
            "threadTitle": row[7] or DEFAULT_TITLE,
            "projectId": row[8] or "",
            "chapterId": row[9] or "",
            "stage": row[10] or "",
        })
    return hits


# ---------- 旧数据 ----------

async def legacy_migration_state(db) -> Dict[str, int]:
    """迁移前后行数对比：旧会话/旧消息一条都不能少。"""
    from app.core.database import _migrate_legacy_chat_sessions

    await _migrate_legacy_chat_sessions(db)
    await db.commit()

    async def _count(sql: str) -> int:
        row = await _fetchone(db, sql)
        return int(row[0]) if row else 0

    return {
        "legacySessions": await _count("SELECT COUNT(*) FROM chat_sessions"),
        "legacyMessages": await _count(
            "SELECT COUNT(*) FROM chat_messages WHERE session_id > 0"
        ),
        "mappedSessions": await _count("SELECT COUNT(*) FROM chat_legacy_migrations"),
        "legacyThreads": await _count(
            "SELECT COUNT(*) FROM chat_threads WHERE legacy_session_id IS NOT NULL"
        ),
    }
