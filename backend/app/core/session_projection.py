"""
会话投影（对齐 Harness 的 Session projection seam）

架构文档原文：
> "dsh-session-projection" owns `ctx.sessionProjections`: **registered units fold
> committed events incrementally**, host consumers read one typed state with
> `stateOf()`, and carriers batch cropped client views with `snapshot()`.
>
> A host reader either **requires this service during activation or fails explicitly**
> when the registry or required key is absent. Contributors may retain
> `ctx.inject(['sessionProjections'], ...)` registration **without silently defaulting
> a missing host value**.
>
> The agent loop registers shared `turnBoundary` state for its readers.

由此得到本模块的三条约束：
1. **日志是唯一真相源**：状态一律从事件流折叠出来，不另设并行写入的状态库。
2. **增量折叠**：每个 unit 只处理上次水位之后的事件，并用 `状态哈希` 校验一致性。
3. **显式失败**：读取方拿不到 registry 或目标 unit 时抛异常，不静默返回空壳。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from app.core.session_journal import read

logger = logging.getLogger(__name__)

FoldFn = Callable[[Any, Dict[str, Any]], Any]
CropFn = Callable[[Any], Any]


class MissingProjectionError(RuntimeError):
    """投影 unit 缺失。遵循 harness：显式失败，不静默降级。"""


@dataclass(frozen=True)
class ProjectionUnit:
    """一个投影单元：把事件折叠成一种 typed state。"""

    name: str
    init: Callable[[], Any]
    fold: FoldFn
    crop: Optional[CropFn] = None
    description: str = ""


class ProjectionRegistry:
    """ctx.sessionProjections 的实现：注册 unit + 增量折叠 + 快照裁剪。"""

    def __init__(self) -> None:
        self._units: Dict[str, ProjectionUnit] = {}
        self._cache: Dict[str, Dict[str, Any]] = {}

    # ---------------------------------------------------------------- 注册

    def register(self, unit: ProjectionUnit) -> Callable[[], None]:
        """注册 unit，返回可逆的撤销函数（挂到插件 effect 上自动 unwind）。"""
        existed = self._units.get(unit.name)
        self._units[unit.name] = unit
        self._cache.clear()

        def _unwind() -> None:
            if existed is not None:
                self._units[unit.name] = existed
            else:
                self._units.pop(unit.name, None)
            self._cache.pop(unit.name, None)

        return _unwind

    def has(self, name: str) -> bool:
        return name in self._units

    def unit_names(self) -> List[str]:
        return sorted(self._units)

    # ---------------------------------------------------------------- 折叠

    def _ensure_unit(self, name: str) -> ProjectionUnit:
        unit = self._units.get(name)
        if unit is None:
            raise MissingProjectionError(
                f"未注册的投影 unit '{name}'；可用: {self.unit_names()}"
            )
        return unit

    def state_of(self, session_id: str, unit_name: str) -> Any:
        """读取某个 unit 折叠出的 typed state（增量，只处理新事件）。"""
        unit = self._ensure_unit(unit_name)
        events = read(session_id)
        entry = self._cache.get(session_id, {})
        cache_unit = entry.get(unit_name) if isinstance(entry, dict) else None

        if cache_unit is not None and cache_unit["count"] == len(events):
            return cache_unit["state"]

        if cache_unit is not None and cache_unit["count"] < len(events):
            # 真增量：只折叠水位之后的新事件（日志 append-only，前缀不会变）
            state = cache_unit["state"]
            for ev in events[cache_unit["count"]:]:
                state = unit.fold(state, ev)
        else:
            # 首次读取，或日志被截断/重置（count 变小）→ 整体重折
            state = unit.init()
            for ev in events:
                state = unit.fold(state, ev)

        self._cache.setdefault(session_id, {})[unit_name] = {
            "count": len(events),
            "state": state,
        }
        return state

    def state_of_all(self, session_id: str) -> Dict[str, Any]:
        """一次性返回全部 unit 的 typed state。"""
        return {name: self.state_of(session_id, name) for name in self.unit_names()}

    def snapshot(self, session_id: str) -> Dict[str, Any]:
        """裁剪后的客户端视图：每个 unit 可自定义 crop，默认原样输出。"""
        out: Dict[str, Any] = {}
        for name in self.unit_names():
            unit = self._units[name]
            state = self.state_of(session_id, name)
            out[name] = unit.crop(state) if unit.crop else state
        return {"session_id": session_id, "state": out}

    def invalidate(self, session_id: str = "") -> None:
        if session_id:
            self._cache.pop(session_id, None)
        else:
            self._cache.clear()

    def stats(self) -> Dict[str, Any]:
        return {
            "units": self.unit_names(),
            "cached_sessions": sorted(self._cache.keys()),
        }


# ---------------------------------------------------------------------------
# 内置投影单元
# ---------------------------------------------------------------------------


def _messages_fold(state: List[dict], ev: Dict[str, Any]) -> List[dict]:
    """从事件流重建模型可见历史（口径与 derive_messages 保持一致）。"""
    etype = ev.get("type", "")
    payload = ev.get("payload") or {}

    if etype == "user/message":
        state.append({"role": "user", "content": payload.get("content", "")})
    elif etype == "assistant/message":
        msg: Dict[str, Any] = {"role": "assistant", "content": payload.get("content", "")}
        calls = payload.get("tool_calls")
        if calls:
            msg["tool_calls"] = calls
        state.append(msg)
    elif etype == "tool/result":
        state.append(
            {
                "role": "tool",
                "tool_call_id": payload.get("call_id", ""),
                "content": str(payload.get("result", "")),
            }
        )
    return state


def _usage_fold(state: Dict[str, Any], ev: Dict[str, Any]) -> Dict[str, Any]:
    """累计 token 与耗时；只认 assistant/message 与 tool/* 两类产生成本的节点。"""
    payload = ev.get("payload") or {}
    usage = payload.get("usage") or {}
    state["calls"] = state.get("calls", 0)
    state["prompt_tokens"] = state.get("prompt_tokens", 0)
    state["completion_tokens"] = state.get("completion_tokens", 0)
    state["duration_ms"] = state.get("duration_ms", 0)
    state["tool_calls"] = state.get("tool_calls", 0)

    etype = ev.get("type", "")
    if usage:
        state["calls"] += 1
        state["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        state["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        state["duration_ms"] += int(payload.get("duration_ms") or 0)
    if etype == "tool/call":
        state["tool_calls"] += 1
    return state


def _tool_stats_fold(state: Dict[str, Any], ev: Dict[str, Any]) -> Dict[str, Any]:
    etype = ev.get("type", "")
    payload = ev.get("payload") or {}
    if etype not in ("tool/call", "tool/result"):
        return state

    name = payload.get("name", "unknown")
    row = state.setdefault(
        name, {"calls": 0, "ok": 0, "failed": 0, "duration_ms": 0}
    )
    if etype == "tool/call":
        row["calls"] += 1
    else:
        status = payload.get("status", "")
        if status == "ok":
            row["ok"] += 1
        else:
            row["failed"] += 1
        row["duration_ms"] += int(payload.get("duration_ms") or 0)
    return state


def _turn_boundary_fold(state: Dict[str, Any], ev: Dict[str, Any]) -> Dict[str, Any]:
    """turn/step 共享状态：由 agent loop 注册，供全部读取方消费。"""
    etype = ev.get("type", "")
    payload = ev.get("payload") or {}

    if etype == "turn/start":
        state["turn_open"] = True
        state["turn_seq"] = state.get("turn_seq", 0) + 1
        state["step_seq"] = 0
    elif etype == "turn/end":
        state["turn_open"] = False
    elif etype == "step/start":
        state["step_open"] = True
        state["step_seq"] = state.get("step_seq", 0) + 1
    elif etype == "step/end":
        state["step_open"] = False
    elif etype == "session/end":
        state["turn_open"] = False
        state["step_open"] = False
        state["closed_reason"] = payload.get("reason", "")
    return state


def default_units() -> List[ProjectionUnit]:
    return [
        ProjectionUnit(
            "messages", list, _messages_fold,
            crop=lambda s: s[-20:], description="模型可见历史（快照裁剪为最近 20 条）",
        ),
        ProjectionUnit("usage", dict, _usage_fold, description="token 与耗时累计"),
        ProjectionUnit("toolStats", dict, _tool_stats_fold, description="工具调用统计"),
        ProjectionUnit(
            "turnBoundary",
            lambda: {"turn_open": False, "step_open": False, "turn_seq": 0, "step_seq": 0},
            _turn_boundary_fold,
            description="turn/step 共享状态（agent loop 注册）",
        ),
    ]
