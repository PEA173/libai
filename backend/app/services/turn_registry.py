"""可恢复回合注册表（批次 D：长任务恢复）。

默认行为不变：只有请求同时带 `session_id` + `turn_id` 时才启用本注册表。

三条语义（与既有 SSE/WS 前端协议完全兼容，帧原样透传）：
1. **同 key 只跑一份生产者**：同一 (session_id, turn_id) 的重复请求 = 附着（attach），
   重放已缓冲帧后继续跟 live，不会重复执行模型/工具 —— 断线重连天然幂等。
2. **断连不杀回合**：客户端断开只注销订阅者，生产者继续跑完并照常归档；
   只有显式 cancel（用户停止 / 看门狗放弃 / WS cancel 帧）才真正取消。
3. **重启诚实中断**：进程重启无法恢复协程，启动时把 running 记录改为 interrupted；
   之后带同一 turn_id 的附着请求收到明确中断提示，**绝不自动重跑**（可能有工具副作用）。

缓冲上限与 TTL 只影响「还能不能回放」，不影响回合本身：
- 单回合缓冲约 8M 字符，超出即停止缓冲并如实报错收尾；
- 已结束记录保留 15 分钟供迟到重连回放，最多 32 条。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import aclosing
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

Frame = Tuple[Optional[str], Dict[str, Any]]

_TURN_TTL_S = 15 * 60
_MAX_RECORDS = 32
_MAX_BUFFER_CHARS = 8_000_000
_TURN_FILE = Path(__file__).resolve().parents[2] / "data" / "turn_records.json"

# key = f"{session_id}::{turn_id}"
_RECORDS: Dict[str, Dict[str, Any]] = {}
_TASKS: Dict[str, asyncio.Task] = {}

# 只有元数据落盘（帧不落盘：归档里有最终正文，回放缓存只活在本进程）
_PERSIST_FIELDS = (
    "session_id", "turn_id", "status", "started_at", "finished_at", "tool_seen",
)


def make_turn_key(session_id: str, turn_id: str) -> str:
    return f"{str(session_id or '').strip()}::{str(turn_id or '').strip()}"


def _persist() -> None:
    try:
        _TURN_FILE.parent.mkdir(parents=True, exist_ok=True)
        rows = [
            {k: rec.get(k) for k in _PERSIST_FIELDS}
            for rec in _RECORDS.values()
        ]
        tmp = _TURN_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, _TURN_FILE)
    except Exception as exc:
        logger.warning("[turn_registry] persist failed: %s", exc)


def _new_record(session_id: str, turn_id: str, status: str) -> Dict[str, Any]:
    return {
        "session_id": session_id,
        "turn_id": turn_id,
        "status": status,
        "frames": [],
        "buffer_chars": 0,
        "buffer_lost": False,
        "error_seen": False,
        "tool_seen": False,
        "terminal": False,
        "subscribers": set(),
        "started_at": time.time(),
        "finished_at": None,
    }


def _load() -> None:
    """启动时读元数据；running 一律诚实地改成 interrupted。"""
    _RECORDS.clear()
    if not _TURN_FILE.is_file():
        return
    try:
        rows = json.loads(_TURN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        session_id = str(row.get("session_id") or "").strip()
        turn_id = str(row.get("turn_id") or "").strip()
        if not session_id or not turn_id:
            continue
        status = str(row.get("status") or "interrupted")
        if status == "running":
            status = "interrupted"
        rec = _new_record(session_id, turn_id, status)
        rec["terminal"] = True
        rec["tool_seen"] = bool(row.get("tool_seen"))
        rec["started_at"] = row.get("started_at") or rec["started_at"]
        rec["finished_at"] = row.get("finished_at") or time.time()
        _RECORDS[make_turn_key(session_id, turn_id)] = rec


def _prune() -> None:
    now = time.time()
    for key, rec in list(_RECORDS.items()):
        finished = rec.get("finished_at") or 0
        if rec.get("terminal") and finished and now - finished > _TURN_TTL_S:
            _RECORDS.pop(key, None)
    if len(_RECORDS) <= _MAX_RECORDS:
        return
    finished_rows = sorted(
        ((k, r) for k, r in _RECORDS.items() if r.get("terminal")),
        key=lambda kv: kv[1].get("finished_at") or 0,
    )
    for key, _rec in finished_rows[: max(0, len(_RECORDS) - _MAX_RECORDS)]:
        _RECORDS.pop(key, None)


def _notify(rec: Dict[str, Any]) -> None:
    for ev in list(rec["subscribers"]):
        ev.set()


def _append(rec: Dict[str, Any], frame: Frame) -> None:
    rec["frames"].append(frame)
    payload = frame[1] if isinstance(frame, tuple) and len(frame) > 1 else {}
    ftype = str((payload or {}).get("type") or "") if isinstance(payload, dict) else ""
    if ftype in ("tool_call", "tool_result", "tool_progress"):
        rec["tool_seen"] = True
    if ftype == "error":
        rec["error_seen"] = True
    content = payload.get("content") if isinstance(payload, dict) else ""
    rec["buffer_chars"] += len(content) if isinstance(content, str) else 0
    _notify(rec)


async def _consume(key: str, rec: Dict[str, Any], source_factory: Callable[[], AsyncIterator[Frame]]) -> None:
    src = source_factory()
    try:
        async with aclosing(src):  # type: ignore[arg-type]
            async for frame in src:
                _append(rec, frame)
                if rec["buffer_chars"] > _MAX_BUFFER_CHARS and not rec["buffer_lost"]:
                    rec["buffer_lost"] = True
                    _append(rec, (None, {
                        "type": "error",
                        "reason_kind": "turn_buffer_overflow",
                        "content": "本轮内容过长，服务端已停止缓冲；已生成内容仍会照常归档",
                    }))
                    _append(rec, (None, {"type": "done"}))
                    break
        rec["status"] = "failed" if rec["error_seen"] else "completed"
    except asyncio.CancelledError:
        rec["status"] = "cancelled"
        raise
    except Exception as exc:  # 生产者自身异常：转成帧，订阅者不悬挂
        logger.error("[turn_registry] producer error key=%s: %s", key, exc, exc_info=True)
        rec["status"] = "failed"
        _append(rec, (None, {
            "type": "error",
            "reason_kind": "turn_producer_error",
            "content": f"服务异常: {str(exc)[:120]}",
        }))
        _append(rec, (None, {"type": "done"}))
    finally:
        rec["terminal"] = True
        rec["finished_at"] = time.time()
        _TASKS.pop(key, None)
        _notify(rec)
        _persist()


async def _subscribe(rec: Dict[str, Any]) -> AsyncIterator[Frame]:
    cursor = 0
    ev = asyncio.Event()
    rec["subscribers"].add(ev)
    try:
        while True:
            # 先清事件再排空缓冲：排空期间新帧会重新 set，不会丢唤醒。
            ev.clear()
            while cursor < len(rec["frames"]):
                frame = rec["frames"][cursor]
                cursor += 1
                yield frame
            if rec["terminal"]:
                return
            await ev.wait()
    finally:
        rec["subscribers"].discard(ev)


def _dead_turn_frames(rec: Dict[str, Any]) -> List[Frame]:
    """无回放缓存的终态回合：给前端一句可执行的中性结论，绝不自动重跑。"""
    status = str(rec.get("status") or "")
    if status == "interrupted":
        hint = "上一轮在软件重启时中断"
        if rec.get("tool_seen"):
            hint += "，部分操作可能已经生效"
        return [
            (None, {
                "type": "error",
                "reason_kind": "turn_interrupted",
                "content": hint,
                "suggestion": "请先核对执行结果，再决定是否重新发送",
                "turn_recovered": False,
            }),
            (None, {"type": "done"}),
        ]
    if status == "completed":
        return [
            (None, {
                "type": "error",
                "reason_kind": "turn_result_archived",
                "content": "这一轮已在服务端完成",
                "suggestion": "请刷新会话查看最新回复",
                "turn_recovered": False,
            }),
            (None, {"type": "done"}),
        ]
    label = {"failed": "失败", "cancelled": "已取消"}.get(status, status or "已结束")
    return [
        (None, {
            "type": "error",
            "reason_kind": "turn_not_resumable",
            "content": f"上一轮{label}，没有可回放的缓存",
            "suggestion": "请直接重新发送",
            "turn_recovered": False,
        }),
        (None, {"type": "done"}),
    ]


async def attach_or_start_turn(
    session_id: str,
    turn_id: str,
    source_factory: Callable[[], AsyncIterator[Frame]],
) -> AsyncIterator[Frame]:
    """同一 (session_id, turn_id) 只启动一份生产者；重复调用 = 附着回放 + 跟随。"""
    session_id = str(session_id or "").strip()
    turn_id = str(turn_id or "").strip()
    if not session_id or not turn_id:
        async with aclosing(source_factory()) as src:  # type: ignore[arg-type]
            async for frame in src:
                yield frame
        return

    key = make_turn_key(session_id, turn_id)
    rec = _RECORDS.get(key)
    if rec is None:
        _prune()
        rec = _new_record(session_id, turn_id, "running")
        _RECORDS[key] = rec
        _persist()
        _TASKS[key] = asyncio.create_task(_consume(key, rec, source_factory))
    elif rec["terminal"] and not rec["frames"]:
        for frame in _dead_turn_frames(rec):
            yield frame
        return

    async with aclosing(_subscribe(rec)) as sub:  # type: ignore[arg-type]
        async for frame in sub:
            yield frame


def cancel_turn(session_id: str, turn_id: str) -> bool:
    """显式取消（用户停止 / 看门狗 / WS cancel 帧）。找不到或已结束返回 False。"""
    key = make_turn_key(session_id, turn_id)
    rec = _RECORDS.get(key)
    if rec is None or rec.get("terminal"):
        return False
    task = _TASKS.get(key)
    if task is not None and not task.done():
        task.cancel()
        return True
    return False


def get_turn_status(session_id: str, turn_id: str) -> Optional[Dict[str, Any]]:
    """运维/测试查询：只暴露元数据，不返回帧内容。"""
    rec = _RECORDS.get(make_turn_key(session_id, turn_id))
    if rec is None:
        return None
    return {
        "session_id": rec["session_id"],
        "turn_id": rec["turn_id"],
        "status": rec["status"],
        "terminal": rec["terminal"],
        "tool_seen": rec["tool_seen"],
        "started_at": rec["started_at"],
        "finished_at": rec["finished_at"],
    }


def _reset_for_test() -> None:
    """测试专用：清空内存态并重新从磁盘装载（模拟进程重启）。"""
    for task in list(_TASKS.values()):
        if not task.done():
            task.cancel()
    _TASKS.clear()
    _RECORDS.clear()
    _load()


_load()
