"""2026-12-19 权限统一一套（取代 T-013b 三档运行时门禁）。

钉：场景标签不再产生 tier_denied；统一策略的只看不改仍真拦写工具；
外部操控能力未批准仍真拦（临时/总是/拒绝见 test_perm_slim_20261219）。
"""
import json
import sqlite3

import pytest

from app.core.agent_runtime import AuthAction, Channel, RuntimeContext, authorize_tool

REGISTRY = {
    "save_chapter_content": {"permission_level": "WRITE"},
    "query_novels": {"permission_level": "READ"},
    "plugin_install": {"permission_level": "SYSTEM"},
}


class _R:
    _registry = REGISTRY


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    db_path = tmp_path / "gate.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


def _write(db_path, payload):
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'agent')",
            ("agent_security_policy", json.dumps(payload)),
        )
        conn.commit()


def _policy(mode):
    return {
        "access_mode": mode,
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
    }


@pytest.mark.parametrize("tier", ["incubation", "creative", None])
def test_场景标签不再拒绝(policy_db, tier):
    _write(policy_db, _policy("full"))
    result = authorize_tool(
        "save_chapter_content", RuntimeContext(tier=tier),
        channel=Channel.STREAM, registry=_R(),
    )
    assert result.reason != "tier_denied"


def test_只看不改仍真拦写工具(policy_db):
    _write(policy_db, _policy("read_only"))
    result = authorize_tool(
        "save_chapter_content", RuntimeContext(tier="creative"),
        channel=Channel.BLOCKING, registry=_R(),
    )
    assert result.action == AuthAction.DENY
    assert (result.error or {}).get("code") == "access_mode_denied"
    ok = authorize_tool(
        "query_novels", RuntimeContext(tier="creative"),
        channel=Channel.BLOCKING, registry=_R(),
    )
    assert ok.action != AuthAction.DENY
