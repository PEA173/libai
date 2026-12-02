"""
内核分发（Harness 机制①：「没有特权核心」的消费侧）

机制① 容易只做一半：把能力声明成插件、能挂载、能热启停，**但热路径仍然直接调本地函数**，
于是换掉插件什么也不会发生。本模块解决的就是这一步——热路径在调本地实现前先问内核：

- 内核里挂着**别的**实现 → 改道到插件实现；
- 没有插件 / 还是内置实现 → 走本地实现，零额外行为；
- 分发过程本身再调回同一路径 → 用深度计数器挡住，避免无限递归。

判定「还是内置实现」有两条依据：函数对象同一性（staticmethod 直接包函数的场景），
以及实现方自己打的 `_kernel_builtin` 标记（服务里再包一层的场景）。
"""

from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

BUILTIN_MARK = "_kernel_builtin"

_DEPTH: contextvars.ContextVar[int] = contextvars.ContextVar(
    "kernel_dispatch_depth", default=0
)


def mark_builtin(fn: Callable) -> Callable:
    """把「这就是内置实现」标在函数上，供分发判定跳过（避免自调）。"""
    try:
        setattr(fn, BUILTIN_MARK, True)
    except (AttributeError, TypeError) as exc:  # 不可写对象只记日志，不影响功能
        logger.debug(f"[kernel] 无法标记内置实现 {fn!r}: {exc}")
    return fn


@contextmanager
def dispatching():
    """分发期间抬高深度：内层再问内核一律返回 None，落到本地实现。"""
    token = _DEPTH.set(_DEPTH.get() + 1)
    try:
        yield
    finally:
        _DEPTH.reset(token)


def override_for(
    service: str,
    method: str,
    local_impl: Optional[Callable] = None,
) -> Optional[Callable]:
    """取插件提供的替代实现；没有/仍是内置实现时返回 None。"""
    # 旧底座删除后（B7）本仓没有可派发的插件树：恒无替代实现，调用方一律走本地实现。
    return None


def dispatching_active() -> bool:
    """当前是否处于某次插件分发内部（用于避免「适配器再调回主链路」的绕环）。"""
    return _DEPTH.get() > 0
