"""2026-12-19 权限统一一套（取代 T-177 三档默认值）。

钉：统一策略缺行默认 full（直接干，与对话面板默认一致）；旧场景行
仅作只读回退且取更窄模式，不丢用户已选放手程度、不放宽。
"""
import json
import sqlite3

import pytest

from app.core import agent_runtime as ar


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    db_path = tmp_path / "policy.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


def _write(db_path, key, payload):
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'agent')",
            (key, json.dumps(payload)),
        )
        conn.commit()


def test_缺行默认直接干(policy_db):
    policy, _loaded = ar._load_runtime_policy(None)
    assert policy["access_mode"] == "full"


def test_旧场景行回退取更窄(policy_db):
    _write(policy_db, "agent_security_policy::incubation", {"access_mode": "workspace_write"})
    _write(policy_db, "agent_security_policy::creative", {"access_mode": "full"})
    policy, _loaded = ar._load_runtime_policy(None)
    assert policy["access_mode"] == "workspace_write"


def test_统一行优先于旧场景行(policy_db):
    _write(policy_db, "agent_security_policy", {"access_mode": "read_only"})
    _write(policy_db, "agent_security_policy::creative", {"access_mode": "full"})
    policy, _loaded = ar._load_runtime_policy(None)
    assert policy["access_mode"] == "read_only"
