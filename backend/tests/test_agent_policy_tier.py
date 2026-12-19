"""2026-12-19 权限统一一套：取消全局/孵化/创作三场景区分。

钉：tier 参数只为旧客户端兼容、被忽略；策略只落统一行 agent_security_policy；
GET 不再返回 ceiling/presets/locked；旧场景行迁移保留用户已选放手程度（取更窄）；
审计 tier 恒 global；HTTP 层同口径。
"""
import json

import pytest
from starlette.requests import Request

from app.api import settings as settings_api


class _FakeCursor:
    def __init__(self, row=None):
        self._row = row

    async def fetchone(self):
        return self._row


class _FakeDB:
    def __init__(self, store):
        self._store = store

    async def execute(self, sql, params=()):
        if sql.strip().split()[0].upper() == "SELECT":
            value = self._store.get(params[0]) if params else None
            return _FakeCursor(None if value is None else (value,))
        self._store[params[0]] = params[1]
        return _FakeCursor(None)

    async def commit(self):
        return None

    async def close(self):
        return None


@pytest.fixture
def policy_store(monkeypatch):
    store = {}

    async def _fake_get_standalone_db(_name):
        return _FakeDB(store)

    monkeypatch.setattr(settings_api, "get_standalone_db", _fake_get_standalone_db)
    return store


def _http_request(operator="pytest-agent"):
    return Request({
        "type": "http",
        "method": "POST",
        "headers": [(b"x-agent-operator", operator.encode("utf-8"))],
        "client": ("127.0.0.1", 12345),
    })


async def test_tier_param_ignored_unified_row(policy_store):
    request = settings_api.AgentSecurityPolicyRequest(
        mutation_gate_mode="always_ask",
        allow_terminal=True,
        autonomous_whitelist=[],
        capabilities={"computer_use": True, "app_launch": True, "browser_control": False},
        access_mode="workspace_write",
        tier="incubation",
    )
    resp = await settings_api.update_agent_security_policy(request, _http_request())
    assert resp["success"] is True
    assert "agent_security_policy" in policy_store
    assert "agent_security_policy::incubation" not in policy_store
    stored = json.loads(policy_store["agent_security_policy"])
    assert stored["access_mode"] == "workspace_write"
    assert stored["capabilities"]["computer_use"] is True
    audit = json.loads(policy_store["agent_policy_audit_log"])
    assert audit[-1]["tier"] == "global"


async def test_get_no_ceiling_presets_locked(policy_store):
    got = await settings_api.get_agent_security_policy(tier="creative")
    data = got["data"]
    assert "ceiling" not in data
    assert "presets" not in data
    assert "locked_capabilities" not in data
    assert data["storage_key"] == "agent_security_policy"


async def test_legacy_scene_rows_migrate_narrower_mode(policy_store):
    policy_store["agent_security_policy::incubation"] = json.dumps({
        "access_mode": "workspace_write",
        "capabilities": {"computer_use": True},
    })
    policy_store["agent_security_policy::creative"] = json.dumps({
        "access_mode": "full",
        "capabilities": {"browser_control": True},
    })
    got = await settings_api.get_agent_security_policy()
    data = got["data"]
    # 不丢用户已选、也不放宽：取更窄的 workspace_write，能力 OR 合并
    assert data["access_mode"] == "workspace_write"
    assert data["capabilities"]["computer_use"] is True
    assert data["capabilities"]["browser_control"] is True
    assert "agent_security_policy" in policy_store


def test_http_layer_unified(policy_store):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(settings_api.router)
    client = TestClient(app)

    for tier in (None, "creative", "incubation", "global"):
        params = {} if tier is None else {"tier": tier}
        resp = client.get("/api/settings/agent-policy", params=params)
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["storage_key"] == "agent_security_policy"
        assert "presets" not in data

    saved = client.post("/api/settings/agent-policy", json={
        "mutation_gate_mode": "read_only",
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
        "tier": "incubation",
    }, headers={"X-Agent-Operator": "settings-ui"})
    assert saved.status_code == 200
    assert "agent_security_policy::incubation" not in policy_store
    audit = client.get("/api/settings/agent-policy/audit")
    entries = audit.json()["data"]["entries"]
    assert entries and entries[0]["tier"] == "global"
