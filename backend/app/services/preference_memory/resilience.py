from __future__ import annotations
import time
from typing import Dict, Any, Callable

# 弹性与恢复层：只读校验 + 带退避的重试，不新增状态机、不改 Ranking。


def verify_recovery(user_id: str) -> Dict[str, Any]:
    """重启恢复校验：重建表结构后，candidate/active/rejected/expired/revoked 状态保持正确。
    - revoked 仍阻断
    - active 仍有 confirmation 来源
    - lifecycle 无非法跳转
    """
    from .store import init_db, get_active_preferences, is_revoked
    from .audit import init_audit_db, verify_lifecycle, verify_active_has_confirmation
    init_db()
    init_audit_db()
    checks: Dict[str, Any] = {}
    checks["lifecycle"] = verify_lifecycle(user_id)
    checks["confirmation"] = verify_active_has_confirmation(user_id)
    revoked_leak = []
    for p in get_active_preferences(user_id):
        if is_revoked(user_id, p["key"], p["value"]):
            revoked_leak.append(f"{p['key']}={p['value']}")
    checks["tombstone"] = {"ok": len(revoked_leak) == 0, "leak": revoked_leak}
    ok = all(v.get("ok") for v in checks.values())
    return {"ok": ok, "checks": checks}


def with_retry(fn: Callable[[], Any], attempts: int = 3, base_delay: float = 0.05) -> Any:
    """API retry：数据库 locked/瞬时失败时退避重试；幂等操作重试安全。"""
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            last = e
            # 仅对锁冲突/瞬时错误重试
            msg = str(e).lower()
            if "locked" not in msg and "busy" not in msg and "timeout" not in msg:
                raise
            time.sleep(base_delay * (2 ** i))
    assert last is not None
    raise last


def invalid_transition_cases() -> list:
    """非法跳转清单（文档化，供测试引用）。"""
    return [
        (None, "active"),
        ("revoked", "active"),
        ("revoked", "candidate"),
        ("rejected", "active"),
        ("expired", "active"),
        ("active", "candidate"),
    ]
