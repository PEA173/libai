"""启动阶段状态 —— 健康检查与启动编排共享的单一真源。

背景（2026-10-21）：为了「秒开」，重型路由与 Agent 工具初始化被挪到
startup 之后执行，但那段同步初始化直接跑在事件循环里，端口虽然 2 秒就
listen，随后 15~60 秒内所有业务请求都被堵住：前端「作品列表」转圈、
心跳 5 秒超时后状态栏写「响应超时（可能正在忙）」。用户看到的是
「启动很快，但软件完全不能用」。

本模块只做一件事：让所有入口（/api/health、启动编排、探针）看到同一份
阶段状态，前端据此区分「正在启动」与「真的坏了」。

线程安全：startup 编排在后台线程里推进阶段，HTTP 请求在主循环读取，
因此所有读写都加锁；快照返回副本，调用方拿不到内部 dict。
"""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.Lock()

_state: dict[str, Any] = {
    "started_at": 0.0,
    "phase": "booting",
    "routes_ready": False,
    "warmup_done": False,
    "routes_failed": [],
    "stages": {},
}


def reset(started_at: float | None = None) -> None:
    """进程启动时重置状态。"""
    with _lock:
        _state["started_at"] = started_at if started_at is not None else time.time()
        _state["phase"] = "booting"
        _state["routes_ready"] = False
        _state["warmup_done"] = False
        _state["routes_failed"] = []
        _state["stages"] = {}


def set_phase(phase: str) -> None:
    with _lock:
        _state["phase"] = str(phase)


def set_flag(name: str, value: bool) -> None:
    if name not in ("routes_ready", "warmup_done"):
        raise ValueError(f"未知启动标志: {name}")
    with _lock:
        _state[name] = bool(value)


def mark_stage(name: str, seconds: float) -> None:
    """记录一个启动阶段的耗时（秒），供 /api/health 暴露。"""
    with _lock:
        _state["stages"][str(name)] = round(float(seconds), 3)


def record_route_failure(module: str, error: str, optional: bool = False) -> None:
    with _lock:
        _state["routes_failed"].append(
            {"module": str(module), "error": str(error)[:500], "optional": bool(optional)}
        )


def routes_failed() -> list[dict[str, Any]]:
    with _lock:
        return [dict(x) for x in _state["routes_failed"]]


def routes_failed_required() -> list[dict[str, Any]]:
    """非可选模块失败才构成 degraded / ready 503；可选实验模块只记录。"""
    return [x for x in routes_failed() if not x.get("optional")]


def routes_ready() -> bool:
    """延迟路由是否已全部挂载（高频判断，只读一个布尔值）。"""
    with _lock:
        return bool(_state["routes_ready"])


def snapshot(compact: bool = False) -> dict[str, Any]:
    """返回状态副本。compact=True 用于高频健康检查，省略内部时间戳。"""
    with _lock:
        stages = dict(_state["stages"])
        started_at = float(_state["started_at"] or 0.0)
        phase = str(_state["phase"])
        routes_ready = bool(_state["routes_ready"])
        warmup_done = bool(_state["warmup_done"])
        failed = [dict(x) for x in _state["routes_failed"]]

    data: dict[str, Any] = {
        "phase": phase,
        "routes_ready": routes_ready,
        "warmup_done": warmup_done,
        "routes_failed": failed,
        "stages": stages,
    }
    if compact:
        data["ready"] = warmup_done
        data["elapsed_seconds"] = round(time.time() - started_at, 1) if started_at else 0.0
        data.pop("warmup_done", None)
    else:
        data["started_at"] = started_at
        data["elapsed_seconds"] = round(time.time() - started_at, 1) if started_at else 0.0
    return data
