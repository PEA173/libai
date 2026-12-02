#!/usr/bin/env python3
"""P1-8 · 会话账本（session ledger）数据层。

「轨迹」此前只有业务审计台账（REQUEST_RECEIVED / QUALITY_GATE_*，trace_event_bus），
用户看不到「模型这一轮实际收到什么、回了什么、用了哪个工具」。本模块把 **DSH 内核
每轮 NDJSON 的原始事件**（词汇表见内核 packages/core/session/src/known-event-types.ts）
按会话投影成账本，供前端「轨迹 = 会话账本」页读取。

纪律：
  · **原样投影**：payload 存内核事件原文（JSON），kind 只是归类视图 —— 这样
    「与 DSH session log 对得上」是结构性的，不靠手工同步；
  · 单条 64KB 截断并打 truncated 标记（tool_result 可能巨大；账本供人读，不喂回模型）；
  · 落账失败绝不反噬对话（调用方 try/except，与作者规则同一条纪律）；
  · 独立库 `data/session_ledger.db`：与业务审计（trace_event_bus 的库）、孵化库互不沾。
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DB_NAME = "session_ledger.db"
#: 单条 payload 上限（字节）。超过截断并打 truncated 标记。
MAX_PAYLOAD_BYTES = 64 * 1024

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_ledger(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_session_id TEXT NOT NULL,
  dsh_session_id TEXT,
  entry_index INTEGER NOT NULL,
  kind TEXT NOT NULL,
  event_type TEXT NOT NULL,
  payload TEXT NOT NULL,
  truncated INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_session
  ON session_ledger(chat_session_id, entry_index);
"""


def db_path() -> Path:
    return _DATA_DIR / DB_NAME


_inited = False


def _connect() -> sqlite3.Connection:
    global _inited
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path()))
    if not _inited:
        conn.executescript(_SCHEMA)
        _inited = True
    return conn


def classify(event_type: str) -> str:
    """事件 type → 账本粗类。

    两套形态都要认：**流形态**（内核 stdout 直出的 session/status/text_delta/tool_call…，
    每轮真实经过的原始事件）与**词汇表形态**（known-event-types.ts 的 user/message…，
    持久化 session log 的读写路径）。
    """
    et = (event_type or "").strip()
    if et in ("user/message", "developer/message", "user"):
        return "user"
    if (et.startswith("assistant/") or et in ("text", "text_delta", "content", "final")
            or et in ("thinking", "thinking_delta")):
        return "message"
    if et.startswith("request/"):
        return "context"
    if et.startswith("compaction/"):
        return "compacted"
    if (et.startswith("tool/") or et.startswith("tool-workflow/")
            or et in ("tool", "tool_call", "tool_result")):
        return "tool"
    if et.startswith("subagent/") or et.startswith("team/"):
        return "subtool"
    if et.startswith(("system/", "session", "model/", "permission/", "sandbox/",
                      "turn/", "step/", "approval/", "plan/", "goal/", "hook/",
                      "command/", "job/", "schedule/", "todo/", "agent", "workspace/",
                      "working-directory/", "deliverables/", "llm/", "image/", "web/", "feedback/",
                      "status", "error")):
        return "system"
    return "other"


def append(chat_session_id: str, dsh_session_id: str | None, event: dict[str, Any]) -> int | None:
    """把一条内核事件写入账本，返回 seq；event 不是 dict / 落库失败返回 None。

    chat_session_id 为空时拒绝（无主账本查不到，等于没记）。
    """
    chat = str(chat_session_id or "").strip()
    if not chat or not isinstance(event, dict):
        return None
    et = str(event.get("type") or "")
    payload = json.dumps(event, ensure_ascii=False, default=str)
    truncated = 0
    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        payload = payload[: MAX_PAYLOAD_BYTES // 4]  # 按 utf-8 最坏 4B/字保守截断
        truncated = 1
    conn = None
    try:
        conn = _connect()
        cur = conn.execute(
            "SELECT COALESCE(MAX(entry_index), -1) + 1 FROM session_ledger WHERE chat_session_id=?",
            (chat,),
        )
        next_idx = int(cur.fetchone()[0])
        cur = conn.execute(
            "INSERT INTO session_ledger(chat_session_id, dsh_session_id, entry_index,"
            " kind, event_type, payload, truncated, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (chat, (str(dsh_session_id) if dsh_session_id else None), next_idx,
             classify(et), et, payload, truncated,
             time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        conn.commit()
        return int(cur.lastrowid)
    except Exception:
        return None
    finally:
        if conn is not None:
            conn.close()


def read(chat_session_id: str, limit: int = 500) -> list[dict[str, Any]]:
    """按会话正序读账本（entry_index 升序），limit 取最近的 N 条再转正序。"""
    chat = str(chat_session_id or "").strip()
    if not chat:
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT seq, chat_session_id, dsh_session_id, entry_index, kind,"
            " event_type, payload, truncated, created_at"
            " FROM session_ledger WHERE chat_session_id=?"
            " ORDER BY entry_index DESC LIMIT ?",
            (chat, max(1, int(limit))),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for seq, csid, dsid, idx, kind, et, payload, truncated, created in reversed(rows):
        try:
            event = json.loads(payload)
        except ValueError:
            event = {"type": et, "_raw": payload[:200]}
        out.append({
            "seq": seq, "chat_session_id": csid, "dsh_session_id": dsid,
            "entry_index": idx, "kind": kind, "event_type": et,
            "event": event, "truncated": bool(truncated), "created_at": created,
        })
    return out


def count(chat_session_id: str) -> int:
    chat = str(chat_session_id or "").strip()
    if not chat:
        return 0
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM session_ledger WHERE chat_session_id=?", (chat,)
        ).fetchone()
        return int(row[0])
    finally:
        conn.close()


def list_sessions(limit: int = 20) -> list[dict[str, Any]]:
    """列出最近的会话（P2-6 桥工具 lzh_session_ledger 的 list 动作）。

    只给元数据（id / 条目数 / 起止时间 / 内核会话号 / 最后事件类型），
    不给 payload —— 明细用 read(chat_session_id) 按需取，一条工具两个动作。
    """
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT chat_session_id,"
            " MAX(dsh_session_id) FILTER (WHERE dsh_session_id IS NOT NULL) AS dsh_session_id,"
            " COUNT(*) AS entries,"
            " MIN(created_at) AS first_at,"
            " MAX(created_at) AS last_at,"
            " (SELECT event_type FROM session_ledger s2"
            "  WHERE s2.chat_session_id = s.chat_session_id"
            "  ORDER BY seq DESC LIMIT 1) AS last_event_type"
            " FROM session_ledger s"
            " GROUP BY chat_session_id"
            " ORDER BY MAX(seq) DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "chat_session_id": csid,
            "dsh_session_id": dsid,
            "entries": int(entries),
            "first_at": first_at,
            "last_at": last_at,
            "last_event_type": last_et,
        }
        for csid, dsid, entries, first_at, last_at, last_et in rows
    ]


# ----------------------------------------------------------------- 聚合（展示视图）
def _event_text(event: dict[str, Any]) -> str:
    """流事件里的文本字段：thinking_delta/text_delta 用 text，归一化形态用 content。"""
    for key in ("text", "content"):
        v = event.get(key)
        if isinstance(v, str):
            return v
    return ""


def aggregate(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把原样账本聚合成可读段落（P1-8 展示视图；存储层保持原样不动）。

    · 连续 `thinking_delta`/`thinking` 聚成一段 thinking；
    · 连续 `text_delta`/`text`/`content` 聚成一段 assistant 正文；
    · 其余（status/session/final/tool_*/error…）原样成行，event 保留原文（已截断的带标志）。
    """
    out: list[dict[str, Any]] = []
    buf: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal buf
        if buf is None:
            return
        out.append({
            "kind": buf["kind"],
            "event_type": buf["event_type"],
            "text": "".join(buf["parts"]),
            "chars": sum(len(p) for p in buf["parts"]),
            "seq_start": buf["seq_start"],
            "seq_end": buf["seq_end"],
        })
        buf = None

    for e in entries:
        et = str(e.get("event_type") or "")
        seq = e.get("seq")
        if et in ("thinking", "thinking_delta"):
            kind, etype = "message", "thinking"
        elif et in ("text", "text_delta", "content"):
            kind, etype = "message", "assistant_text"
        else:
            flush()
            out.append({
                "kind": e.get("kind"), "event_type": et,
                "event": e.get("event"), "truncated": bool(e.get("truncated")),
                "seq": seq, "created_at": e.get("created_at"),
            })
            continue
        text = _event_text(e.get("event") or {})
        if buf is not None and buf["event_type"] == etype:
            buf["parts"].append(text)
            buf["seq_end"] = seq
        else:
            flush()
            buf = {"kind": kind, "event_type": etype, "parts": [text],
                   "seq_start": seq, "seq_end": seq}
    flush()
    return out
