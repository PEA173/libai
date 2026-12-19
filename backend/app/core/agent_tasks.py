"""P0-2 持久任务对象：梨侧任务真源。

此前 todo/goal/ask_user 只是流事件投影，存前端 localStorage，挂载不向后端
对账；内核 session 一丢，任务接不回来（微信 MCP 翻车同款：第二轮短句被当
新任务）。这里把任务落到现有 SQLite（与 chat_threads 同库，不新起引擎）：

- 内核事件是输入，agent_tasks 表是真源；前端挂载先拉快照对账再订阅增量。
- 状态迁移只走本模块函数，非法迁移拒绝并落 agent_task_events 审计。
- 新一轮组 prompt 时注入未完成任务摘要（上限字数、不含章节正文），
  跨轮接续以任务表为准，不再只靠模型读最近 20 条历史自己接。

一个会话同时只维护一个未完成任务（内核 todo/goal 本就是会话级单例）；
任务 done/failed/cancelled 后，下一批 todo/goal 事件新建任务行。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

STATUSES = (
    "pending", "running", "waiting_user", "waiting_confirm",
    "paused", "done", "failed", "cancelled",
)
UNFINISHED = ("pending", "running", "waiting_user", "waiting_confirm", "paused")

# waiting_user TTL：与提问卡 3600s 对齐。过期等待落 cancelled 并清 pending_question，
# 不再被快照/自愈轮询跨会话反复复活成幽灵卡（批2）。
WAITING_USER_TTL_SECONDS = 3600
# 跨会话兜底只认最近 30 分钟的等待（桌面壳/Edge 会话 id 不一致时的恢复窗）
CROSS_SESSION_WAITING_SECONDS = 1800

# 合法迁移：终态不可再迁出（新任务另起一行）；paused 只能回 running/cancelled。
_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"running", "waiting_user", "waiting_confirm", "paused", "done", "failed", "cancelled"},
    "running": {"pending", "waiting_user", "waiting_confirm", "paused", "done", "failed", "cancelled"},
    "waiting_user": {"running", "pending", "paused", "done", "failed", "cancelled"},
    "waiting_confirm": {"running", "pending", "paused", "done", "failed", "cancelled"},
    "paused": {"running", "cancelled"},
    "done": set(),
    "failed": set(),
    "cancelled": set(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    if db_path is None:
        from app.core.paths import DATABASE_PATH

        db_path = DATABASE_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    ensure_tables(conn)
    return conn


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_tasks (
            task_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            goal TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            steps TEXT NOT NULL DEFAULT '[]',
            pending_question TEXT NOT NULL DEFAULT '',
            failure_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_tasks_session "
        "ON agent_tasks(session_id, status, updated_at)"
    )
    _ensure_unfinished_unique(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            event TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.commit()


def _ensure_unfinished_unique(conn: sqlite3.Connection) -> None:
    """(session_id) 未完成任务唯一部分索引。旧库若有重复未完成行，
    先把旧的落 cancelled（保留最新一条）再建索引。"""
    has = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' "
        "AND name='idx_agent_tasks_unfinished_unique'").fetchone()
    if has:
        return
    marks = ",".join("?" for _ in UNFINISHED)
    rows = conn.execute(
        f"SELECT task_id, session_id FROM agent_tasks WHERE status IN ({marks}) "
        "ORDER BY updated_at, rowid", UNFINISHED).fetchall()
    seen: dict[str, str] = {}
    for row in rows:
        sid = row["session_id"]
        if sid in seen:
            conn.execute(
                "UPDATE agent_tasks SET status = 'cancelled', pending_question = '', "
                "failure_reason = '重复未完成任务收敛（批2）', updated_at = ? "
                "WHERE task_id = ?", (_now(), seen[sid]))
        seen[sid] = row["task_id"]
    literals = ",".join(f"'{st}'" for st in UNFINISHED)  # 内部常量，非用户输入
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_tasks_unfinished_unique "
        f"ON agent_tasks(session_id) WHERE status IN ({literals})")


def expire_stale_waiting(conn: sqlite3.Connection,
                         ttl_seconds: int = WAITING_USER_TTL_SECONDS) -> int:
    """过期 waiting_user 落 cancelled + 清 pending_question + 审计。返回清理数。"""
    cutoff = (datetime.now(timezone.utc)
              - timedelta(seconds=max(60, ttl_seconds))).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT task_id, session_id FROM agent_tasks "
        "WHERE status = 'waiting_user' AND updated_at != '' AND updated_at < ?",
        (cutoff,)).fetchall()
    for row in rows:
        conn.execute(
            "UPDATE agent_tasks SET status = 'cancelled', pending_question = '', "
            "failure_reason = '等待回答超时，已过期', updated_at = ? WHERE task_id = ?",
            (_now(), row["task_id"]))
        _audit(conn, row["task_id"], row["session_id"], "waiting_expired",
               f"ttl={ttl_seconds}s")
    if rows:
        conn.commit()
    return len(rows)


def _audit(conn: sqlite3.Connection, task_id: str, session_id: str, event: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO agent_task_events (task_id, session_id, event, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (task_id, session_id, event, detail[:500], _now()),
    )


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    try:
        steps = json.loads(row["steps"] or "[]")
    except (TypeError, ValueError):
        steps = []
    try:
        question = json.loads(row["pending_question"]) if row["pending_question"] else None
    except (TypeError, ValueError):
        question = None
    return {
        "task_id": row["task_id"],
        "session_id": row["session_id"],
        "goal": row["goal"],
        "status": row["status"],
        "steps": steps if isinstance(steps, list) else [],
        "pending_question": question,
        "failure_reason": row["failure_reason"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _active_task(conn: sqlite3.Connection, session_id: str) -> Optional[sqlite3.Row]:
    marks = ",".join("?" for _ in UNFINISHED)
    return conn.execute(
        f"SELECT * FROM agent_tasks WHERE session_id = ? AND status IN ({marks}) "
        "ORDER BY updated_at DESC LIMIT 1",
        (session_id, *UNFINISHED),
    ).fetchone()


def _get_or_create(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = _active_task(conn, session_id)
    if row is not None:
        return row
    task_id = f"task-{uuid.uuid4().hex[:16]}"
    now = _now()
    cur = conn.execute(
        "INSERT OR IGNORE INTO agent_tasks (task_id, session_id, status, created_at, updated_at) "
        "VALUES (?, ?, 'pending', ?, ?)",
        (task_id, session_id, now, now),
    )
    if cur.rowcount:
        _audit(conn, task_id, session_id, "created")
    conn.commit()
    row = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
    return row if row is not None else _active_task(conn, session_id)


def _set_status(conn: sqlite3.Connection, row: sqlite3.Row, new_status: str, reason: str = "") -> bool:
    """状态迁移唯一入口。非法迁移拒绝并落审计，返回 False。"""
    current = row["status"]
    if new_status == current:
        return True
    if new_status not in _TRANSITIONS.get(current, set()):
        _audit(conn, row["task_id"], row["session_id"], "transition_rejected",
               f"{current} -> {new_status} {reason}".strip())
        conn.commit()
        logger.warning("[agent_tasks] 非法迁移拒绝 %s: %s -> %s", row["task_id"], current, new_status)
        return False
    conn.execute(
        "UPDATE agent_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
        (new_status, _now(), row["task_id"]),
    )
    _audit(conn, row["task_id"], row["session_id"], "status", f"{current} -> {new_status} {reason}".strip())
    conn.commit()
    return True


def _derive_status(steps: list[dict[str, Any]]) -> str:
    if steps and all(str(s.get("status") or "") in ("completed", "done") for s in steps):
        return "done"
    if any(str(s.get("status") or "") in ("in_progress", "running") for s in steps):
        return "running"
    return "pending"


def ensure_running_task(session_id: str, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """事件归属兜底：本轮还没有 todo/goal/提问建任务时，先建 running 任务，
    免得工具事件 task_id 为空、事件链断在归属上（熔炼实测）。"""
    if not session_id:
        return None
    with _connect(db_path) as conn:
        row = _get_or_create(conn, session_id)
        if row["status"] == "pending":
            _set_status(conn, row, "running", "ensure")
            row = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone()
        return _row_to_task(row)


def upsert_from_todo(session_id: str, todos: Any, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """内核 todo_write 全量清单落任务表（步骤真源）。"""
    if not session_id or not isinstance(todos, list):
        return None
    steps = [
        {
            "title": str(t.get("content") or t.get("title") or t.get("text") or "")[:200],
            "status": str(t.get("status") or "pending"),
        }
        for t in todos if isinstance(t, dict)
    ]
    with _connect(db_path) as conn:
        row = _get_or_create(conn, session_id)
        conn.execute(
            "UPDATE agent_tasks SET steps = ?, updated_at = ? WHERE task_id = ?",
            (json.dumps(steps, ensure_ascii=False), _now(), row["task_id"]),
        )
        conn.commit()
        # waiting_user/paused 期间 todo 更新不抢状态（等用户/暂停优先）
        if row["status"] not in ("waiting_user", "waiting_confirm", "paused"):
            _set_status(conn, row, _derive_status(steps), "todo")
        return _row_to_task(conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone())


def upsert_from_goal(session_id: str, goal: Any, objective: str = "",
                     db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """内核 goal 事件落任务表（目标真源）。goal=null 表示已清空，不删任务行。"""
    if not session_id:
        return None
    text = ""
    if isinstance(goal, dict):
        text = str(goal.get("objective") or goal.get("title") or goal.get("goal") or "")
    text = (text or objective or "").strip()[:500]
    if not text:
        return None
    with _connect(db_path) as conn:
        row = _get_or_create(conn, session_id)
        conn.execute(
            "UPDATE agent_tasks SET goal = ?, updated_at = ? WHERE task_id = ?",
            (text, _now(), row["task_id"]),
        )
        _audit(conn, row["task_id"], session_id, "goal", text[:200])
        conn.commit()
        return _row_to_task(conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone())


def set_waiting_user(session_id: str, call_id: str, questions: Any,
                     db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """ask_user 提问落表：重启后仍是 waiting_user，回答后继续同一任务。"""
    if not session_id:
        return None
    payload = {"call_id": str(call_id or ""), "questions": questions if isinstance(questions, list) else []}
    with _connect(db_path) as conn:
        row = _get_or_create(conn, session_id)
        conn.execute(
            "UPDATE agent_tasks SET pending_question = ?, updated_at = ? WHERE task_id = ?",
            (json.dumps(payload, ensure_ascii=False), _now(), row["task_id"]),
        )
        conn.commit()
        _set_status(conn, row, "waiting_user", f"ask_user {call_id}")
        return _row_to_task(conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone())


def clear_waiting_user(session_id: str, call_id: str = "",
                       db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    if not session_id:
        return None
    with _connect(db_path) as conn:
        row = _active_task(conn, session_id)
        if row is None:
            return None
        # call_id 校验：旧答案/错会话答案不许清掉正在等的新提问（批2）
        wanted = str(call_id or "").strip()
        if wanted and row["pending_question"]:
            try:
                pending = json.loads(row["pending_question"]) or {}
            except (TypeError, ValueError):
                pending = {}
            if str(pending.get("call_id") or "") not in ("", wanted):
                logger.warning(
                    "[agent_tasks] clear_waiting call_id 不匹配，拒绝清 session=%s",
                    session_id)
                return _row_to_task(row)
        conn.execute(
            "UPDATE agent_tasks SET pending_question = '', updated_at = ? WHERE task_id = ?",
            (_now(), row["task_id"]),
        )
        conn.commit()
        if row["status"] == "waiting_user":
            _set_status(conn, row, "running", f"answered {call_id}")
        return _row_to_task(conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone())


def record_evidence(
    task_id: str, evidence: str, *, db_path: Optional[str | Path] = None
) -> bool:
    """P2-3：验证证据落任务表（测试输出/重读核对/显式未验证+原因）。"""
    text = str(evidence or "").strip()
    if not text:
        return False
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            return False
        _audit(conn, task_id, row["session_id"], "evidence", text[:1000])
        conn.commit()
    return True


def _has_evidence(conn: sqlite3.Connection, task_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM agent_task_events WHERE task_id = ? AND event = 'evidence' LIMIT 1",
        (task_id,),
    ).fetchone()
    return row is not None


def transition(task_id: str, new_status: str, reason: str = "",
               db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """类型化控制端点用：暂停/恢复/取消/失败都走这里，非法迁移返回原任务且不改状态。"""
    if new_status not in STATUSES:
        return None
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        # P2-3：宣称完成必须有验证证据（测试输出/重读核对/显式未验证+原因），
        # 无证据的完成迁移服务端拒绝并落审计——未验证不许宣称完成进代码层。
        if new_status == "done" and not _has_evidence(conn, task_id):
            _audit(conn, task_id, row["session_id"], "done_rejected_no_evidence", reason)
            conn.commit()
            logger.warning("[agent_tasks] 拒绝无证据完成 task=%s", task_id)
            return _row_to_task(row)
        if new_status == "failed" and reason:
            conn.execute(
                "UPDATE agent_tasks SET failure_reason = ? WHERE task_id = ?",
                (reason[:500], task_id),
            )
            conn.commit()
        _set_status(conn, row, new_status, reason)
        return _row_to_task(conn.execute(
            "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone())


def get_snapshot(session_id: str, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """前端挂载/重连对账：优先未完成任务，没有则给最近一条（含终态，供明示失败）。"""
    if not session_id:
        return None
    with _connect(db_path) as conn:
        expire_stale_waiting(conn)
        row = _active_task(conn, session_id) or conn.execute(
            "SELECT * FROM agent_tasks WHERE session_id = ? ORDER BY updated_at DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        return _row_to_task(row) if row is not None else None


def get_latest_waiting(db_path: Optional[str | Path] = None,
                       max_age_seconds: int = CROSS_SESSION_WAITING_SECONDS,
                       ) -> Optional[dict[str, Any]]:
    """最近一条等用户回答的任务（跨会话兜底恢复提问卡，单机单用户）。

    只认 max_age_seconds 内的等待：过期等待先落 cancelled，
    旧幽灵卡不再跨会话复活（批2）。"""
    with _connect(db_path) as conn:
        expire_stale_waiting(conn)
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(seconds=max(60, max_age_seconds))).isoformat(timespec="seconds")
        row = conn.execute(
            "SELECT * FROM agent_tasks WHERE status = 'waiting_user' AND updated_at >= ? "
            "ORDER BY updated_at DESC LIMIT 1", (cutoff,)
        ).fetchone()
        return _row_to_task(row) if row is not None else None


def build_summary(session_id: str, max_chars: int = 800,
                  db_path: Optional[str | Path] = None) -> str:
    """未完成任务摘要，注入下一轮 system。不含章节正文；无未完成任务返回空串。"""
    if not session_id:
        return ""
    with _connect(db_path) as conn:
        row = _active_task(conn, session_id)
    if row is None:
        return ""
    task = _row_to_task(row)
    lines = ["【未完成任务（跨轮接续以此为准，不要当成新任务从零执行）】"]
    if task["goal"]:
        lines.append(f"目标：{task['goal']}")
    lines.append(f"状态：{task['status']}")
    steps = task["steps"]
    if steps:
        done = [s for s in steps if str(s.get("status")) in ("completed", "done")]
        todo = [s for s in steps if str(s.get("status")) not in ("completed", "done")]
        lines.append(f"步骤：已完成 {len(done)}/{len(steps)}")
        for s in todo[:8]:
            lines.append(f"- 待办[{s.get('status')}] {s.get('title')}")
    if task["pending_question"]:
        lines.append("正在等用户回答上一个提问，用户的回复是对该提问的回答。")
    if task["failure_reason"]:
        lines.append(f"上次失败原因：{task['failure_reason']}")
    # P0-3：最近一次确认执行结果回灌摘要——批准/拒绝/成败/写验，模型不假装不重试
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                "SELECT result FROM agent_cards WHERE session_id = ? AND type = 'confirm' "
                "AND status = 'resolved' ORDER BY updated_at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        if row is not None and row["result"]:
            res = json.loads(row["result"])
            if isinstance(res, dict):
                lines.append(
                    "最近一次确认结果：工具 %s，批准=%s，执行=%s，写验=%s%s"
                    % (
                        res.get("tool") or "?",
                        res.get("approved"),
                        res.get("executed"),
                        res.get("verified"),
                        f"，错误：{res.get('error')}" if res.get("error") else "",
                    )
                )
    except Exception:  # noqa: BLE001 - 卡片表不存在（旧库）时摘要照常
        pass
    return "\n".join(lines)[:max_chars]
