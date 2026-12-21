"""模型任务登记表：谁正在占用模型、已跑多久（AI 等待明示用）。

背景（2026-12-21）：导入识别（全书设定抽取）在后台挤同一模型时，
作者点 AI 续写/抽取设定要干等 260 秒、界面毫无解释——后端没有
「前面有什么在跑」的任何信息，前端只能转圈。

口径：
- 每个耗模型的长任务开始时 register(label)，结束时 finish(token)；
- snapshot() 给前端轮询：正在跑的任务名 + 已等待秒数；
- 只登记、不调度：不改变任何调用的并发/顺序，纯明示。
"""
from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List

_lock = threading.Lock()
_active: Dict[str, Dict[str, Any]] = {}


def register(label: str) -> str:
    token = uuid.uuid4().hex[:12]
    with _lock:
        _active[token] = {"label": str(label or "模型任务"), "started_at": time.time()}
    return token


def finish(token: str) -> None:
    with _lock:
        _active.pop(token, None)


@contextmanager
def tracked(label: str) -> Iterator[str]:
    token = register(label)
    try:
        yield token
    finally:
        finish(token)


def snapshot(exclude_token: str = "") -> List[Dict[str, Any]]:
    now = time.time()
    with _lock:
        items = [
            {
                "label": v["label"],
                "elapsed_seconds": max(0, int(now - v["started_at"])),
            }
            for k, v in _active.items()
            if k != exclude_token
        ]
    items.sort(key=lambda x: -x["elapsed_seconds"])
    return items
