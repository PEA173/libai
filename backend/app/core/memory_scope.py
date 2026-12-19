# -*- coding: utf-8 -*-
"""记忆归属 scope_key：global / project:<id> / novel:<id> / fusion:<id>。

召回可见集 = 当前归属 + global（作者级）。global 对话只看 global，
项目/作品/熔炼记忆不串进通用对话，也不串进彼此。
存量无归属条目按 global 处理（只在通用对话召回，不丢弃）。
偏好记忆是作者级习惯，保持全局，不走本模块。
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Any, Iterable, Optional

GLOBAL = "global"
_SCOPE_RE = re.compile(r"^(global|(project|novel|fusion):[^\s:]{1,128})$")


def normalize_scope(value: Any) -> str:
    """合法 scope_key 原样返回，其余一律 global（不让脏值开新归属）。"""
    text = str(value or "").strip()
    return text if _SCOPE_RE.match(text) else GLOBAL


def resolve_scope(
    *,
    fusion_session_id: Any = None,
    novel_id: Any = None,
    project_id: Any = None,
) -> str:
    """本轮归属优先级：熔炼 > 正式作品 > 孵化项目 > global。

    熔炼轮即使带着旧 novel/project 上下文，记忆也归熔炼会话本身，
    转化时再改挂 project/novel，避免提前污染目标分区。
    """
    fusion = str(fusion_session_id or "").strip()
    if fusion:
        return normalize_scope(f"fusion:{fusion}")
    novel = str(novel_id or "").strip()
    if novel.startswith("bridge-"):
        novel = novel[len("bridge-"):].strip()
    if novel:
        return normalize_scope(f"novel:{novel}")
    project = str(project_id or "").strip()
    if project:
        return normalize_scope(f"project:{project}")
    return GLOBAL


def visible_scopes(scope_key: Any) -> tuple[str, ...]:
    """召回可见集：当前归属 + global；global 只看 global。"""
    scope = normalize_scope(scope_key)
    return (GLOBAL,) if scope == GLOBAL else (scope, GLOBAL)


def scope_sql(scope_key: Any, column: str = "scope_key") -> tuple[str, list[str]]:
    """生成 `column IN (?,...)` 片段与参数；空值/NULL 按 global 计。"""
    scopes = visible_scopes(scope_key)
    placeholders = ",".join("?" * len(scopes))
    clause = f"(COALESCE(NULLIF({column}, ''), 'global') IN ({placeholders}))"
    return clause, list(scopes)


def reassign_scope(
    conn: Any,
    table: str,
    from_scope: str,
    to_scope: str,
) -> int:
    """把一张记忆表的归属整批改挂（转化继承）。表名只许内部常量调用。"""
    src, dst = normalize_scope(from_scope), normalize_scope(to_scope)
    if src == GLOBAL or dst == GLOBAL or src == dst:
        return 0
    if table not in ("episodes", "curated_memory"):
        raise ValueError(f"unsupported memory table: {table}")
    cur = conn.execute(
        f"UPDATE {table} SET scope_key = ? WHERE scope_key = ?", (dst, src)
    )
    return int(cur.rowcount or 0)


def inherit_memory_scope(from_scope: str, to_scope: str) -> dict:
    """转化继承：情节+策展记忆整批改挂。best-effort，单边失败不拖另一边。

    返回 {"episodes": n, "curated": n, "errors": [...]}，调用方只警告不回滚。
    """
    result: dict = {"episodes": 0, "curated": 0, "errors": []}
    src, dst = normalize_scope(from_scope), normalize_scope(to_scope)
    if src == GLOBAL or dst == GLOBAL or src == dst:
        return result
    try:
        from app.core.episodic_memory import get_episodic_memory

        result["episodes"] = int(get_episodic_memory().reassign_scope(src, dst))
    except Exception as exc:  # noqa: BLE001 - 继承失败不回滚建书
        result["errors"].append(f"episodes: {exc}")
    try:
        from app.core import curated_memory as _cm

        result["curated"] = int(_cm.reassign_scope(src, dst))
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"curated: {exc}")
    # Aris P0：注册表与胶囊随转化改挂（best-effort，失败只警告）
    try:
        from app.core import memory_registry as _reg

        result["registry"] = int(_reg.reassign_scope(src, dst))
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"registry: {exc}")
    try:
        from app.core import memory_capsule as _cap

        result["capsule"] = int(_cap.reassign_scope(src, dst))
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"capsule: {exc}")
    return result


# 本轮工具执行归属（服务端注入，模型参数不许自选 scope）。
# None = 无上下文：工具召回只读 global，record 拒绝（fail-closed，不写 global 串台）。
_current_scope: ContextVar[Optional[str]] = ContextVar(
    "libai_memory_scope", default=None)


def set_current_scope(scope_key: Any):
    """设置本轮归属，返回 reset token。"""
    return _current_scope.set(normalize_scope(scope_key))


def reset_current_scope(token: Any) -> None:
    try:
        _current_scope.reset(token)
    except (ValueError, LookupError):
        _current_scope.set(None)


def current_scope() -> Optional[str]:
    return _current_scope.get()
