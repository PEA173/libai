# backend/app/core/session_journal.py
"""
会话事件流（append-only）—— 对齐 DeepSeek Harness 的 session log / deriveMessages。

Harness 的核心约束是 "Model-visible means logged"：
    模型看到的每一样东西都必须能从日志重建，历史不是被各循环各存一份，
    而是由 `derive_messages()` 从同一份事件流投影出来。

本模块提供：
    - append()         追加一条 durable 事件（turn/step/tool/message...）
    - read()           读取某会话的全部事件
    - derive_messages() 从事件流投影出模型可见的 messages
    - fork()           在指定事件处复制出一个新会话（分叉实验）
    - list_sessions()  列出已有会话

存储：data/sessions/<session_id>/events.jsonl（按会话分目录，便于导出与分叉）

设计约束：
    - 旁路异步写，绝不阻塞主链路；任何异常只告警
    - 单字段超限截断，避免长上下文撑爆慢盘
    - 事件只追加，绝不改写历史
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.paths import DATA_DIR
from app.core import kernel_dispatch

logger = logging.getLogger(__name__)

# 当前请求链路的会话 ID：循环入口 set 一次，llm_helper 等下游据此自动落事件，
# 避免每套循环各自实现一遍记录逻辑（Harness 的「模型可见即已记录」）。
_current_session: contextvars.ContextVar[str] = contextvars.ContextVar(
    "session_journal_id", default=""
)

# 当前 turn / step：由 Agent 运行时在 begin_turn / begin_step 时设置，
# 下游（llm_helper / inference_journal）据此把每次推理挂到正确的轮次与步骤上。
_current_turn: contextvars.ContextVar[str] = contextvars.ContextVar(
    "session_journal_turn", default=""
)
_current_step: contextvars.ContextVar[str] = contextvars.ContextVar(
    "session_journal_step", default=""
)

SESSIONS_DIR = DATA_DIR / "sessions"
_ENABLED = os.getenv("SESSION_JOURNAL", "1") != "0"
_MAX_FIELD_CHARS = 60_000
_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]")

# 事件序号：进程内单调递增（微秒级），避免同一毫秒内多条事件共享 seq
# 导致 fork(upto_seq) 无法精确切分。跨进程仍以文件追加顺序为准。
_SEQ_LOCK = threading.Lock()
_LAST_SEQ = 0


def _next_seq() -> int:
    global _LAST_SEQ
    with _SEQ_LOCK:
        now = int(time.time() * 1_000_000)
        _LAST_SEQ = max(_LAST_SEQ + 1, now)
        return _LAST_SEQ

# durable 事件类型（会被 derive_messages 投影）
EVENT_USER_MESSAGE = "user/message"
EVENT_ASSISTANT_MESSAGE = "assistant/message"
EVENT_TOOL_CALL = "tool/call"
EVENT_TOOL_RESULT = "tool/result"


def enabled() -> bool:
    return _ENABLED


def new_session_id(prefix: str = "s") -> str:
    return f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def set_current_session(session_id: str) -> None:
    """设置当前请求链路的会话 ID（供 llm_helper 等下游自动落事件）。"""
    _current_session.set(str(session_id or ""))


def get_current_session() -> str:
    """读取当前请求链路的会话 ID；未设置时返回空串（下游据此跳过记录）。"""
    return _current_session.get()


def set_current_turn(turn_id: str) -> None:
    _current_turn.set(str(turn_id or ""))


def get_current_turn() -> str:
    return _current_turn.get()


def set_current_step(step_id: str) -> None:
    _current_step.set(str(step_id or ""))


def get_current_step() -> str:
    return _current_step.get()


def _safe_id(session_id: str) -> str:
    cleaned = _SAFE_ID.sub("_", str(session_id or "")).strip("._-")
    return cleaned or new_session_id()


def _session_dir(session_id: str) -> Path:
    return SESSIONS_DIR / _safe_id(session_id)


def _truncate(value: Any) -> Tuple[str, bool]:
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    if len(value) <= _MAX_FIELD_CHARS:
        return value, False
    dropped = len(value) - _MAX_FIELD_CHARS
    return f"{value[:_MAX_FIELD_CHARS]}\n...[truncated {dropped} chars]", True


def _write_event(session_id: str, record: dict) -> None:
    try:
        d = _session_dir(session_id)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.warning(f"[SessionJournal] 写入失败: {e}")


async def append(
    session_id: str,
    event_type: str,
    payload: Optional[dict] = None,
    *,
    turn_id: str = "",
    step_id: str = "",
    seq: Optional[int] = None,
) -> None:
    """追加一条 durable 事件。写失败只告警，绝不影响业务调用。

    Harness 机制①：若内核挂载了别的 `sessions` 实现，事件写入随之改道——
    否则「换插件」对会话日志毫无作用。
    """
    _override = kernel_dispatch.override_for("sessions", "append", append)
    if _override is not None:
        with kernel_dispatch.dispatching():
            await _override(
                session_id, event_type, payload,
                turn_id=turn_id, step_id=step_id, seq=seq,
            )
        return

    if not _ENABLED or not session_id:
        return
    try:
        body = dict(payload or {})
        truncated = False
        for key, value in list(body.items()):
            if isinstance(value, (str, list, dict)):
                text, cut = _truncate(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
                if cut:
                    body[key] = text
                    truncated = True
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "session_id": _safe_id(session_id),
            "type": event_type,
            "turn_id": turn_id,
            "step_id": step_id,
            "seq": seq if seq is not None else _next_seq(),
            "payload": body,
        }
        if truncated:
            record["truncated"] = True
        await asyncio.to_thread(_write_event, session_id, record)
    except Exception as e:
        logger.warning(f"[SessionJournal] 追加事件失败: {e}")


def read(session_id: str) -> List[Dict[str, Any]]:
    """读取某会话的全部事件（按写入顺序）。"""
    path = _session_dir(session_id) / "events.jsonl"
    if not path.is_file():
        return []
    events: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    events.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
    except Exception as e:
        logger.warning(f"[SessionJournal] 读取 {session_id} 失败: {e}")
    return events


def derive_messages(session_id: str, include_system: bool = False) -> List[dict]:
    """
    从事件流投影出模型可见的 messages（Harness 的 deriveMessages）。

    投影规则：
        user/message      → {"role": "user"}
        assistant/message → {"role": "assistant"}
        tool/call         → 并入前一条 assistant 的 tool_calls
        tool/result       → {"role": "tool"}
        system/message    → 仅当 include_system=True 时作为首条 system
    """
    messages: List[dict] = []
    for ev in read(session_id):
        etype = ev.get("type", "")
        payload = ev.get("payload", {}) or {}
        if etype == "system/message":
            if include_system:
                messages.append({"role": "system", "content": payload.get("content", "")})
        elif etype == EVENT_USER_MESSAGE:
            messages.append({"role": "user", "content": payload.get("content", "")})
        elif etype == EVENT_ASSISTANT_MESSAGE:
            messages.append({"role": "assistant", "content": payload.get("content", "")})
        elif etype == EVENT_TOOL_CALL:
            call = {
                "id": payload.get("call_id", ""),
                "type": "function",
                "function": {
                    "name": payload.get("name", ""),
                    "arguments": payload.get("arguments", "{}"),
                },
            }
            if messages and messages[-1].get("role") == "assistant":
                messages[-1].setdefault("tool_calls", []).append(call)
            else:
                messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        elif etype == EVENT_TOOL_RESULT:
            messages.append({
                "role": "tool",
                "tool_call_id": payload.get("call_id", ""),
                "content": payload.get("result", ""),
            })
    return messages


def fork(session_id: str, new_id: str = "", upto_seq: Optional[int] = None) -> str:
    """
    在指定事件处复制出一个新会话（分叉实验）。

    upto_seq 为空时复制全部事件；否则只复制 seq <= upto_seq 的事件。
    """
    if not _ENABLED:
        return ""
    target = new_id or new_session_id("fork")
    events = read(session_id)
    if upto_seq is not None:
        events = [e for e in events if int(e.get("seq", 0)) <= int(upto_seq)]
    try:
        d = _session_dir(target)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "events.jsonl", "w", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        logger.info(f"[SessionJournal] 会话分叉完成: {session_id} → {target}（{len(events)} 事件）")
    except Exception as e:
        logger.warning(f"[SessionJournal] 分叉失败: {e}")
        return ""
    return target


def list_sessions(limit: int = 50) -> List[Dict[str, Any]]:
    """列出已有会话（按最后写入时间倒序）。"""
    if not SESSIONS_DIR.is_dir():
        return []
    rows: List[Dict[str, Any]] = []
    for d in SESSIONS_DIR.iterdir():
        path = d / "events.jsonl"
        if not path.is_file():
            continue
        try:
            st = path.stat()
            rows.append({
                "session_id": d.name,
                "events": sum(1 for _ in open(path, "r", encoding="utf-8")),
                "updated_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                "bytes": st.st_size,
            })
        except Exception as e:
            logger.warning(f"[SessionJournal] 统计 {d.name} 失败: {e}")
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    return rows[:limit]
