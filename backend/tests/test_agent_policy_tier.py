"""T-013 Agent 权限三档分层：超上限 400 / 收窄成功 / 不传 tier 向后兼容 / 键名真实性。

三条验收用例（不依赖真实数据库、不依赖运行中的 FastAPI 进程）：
  ① test_post_over_ceiling_returns_400_with_per_key_reasons
  ② test_post_narrowing_within_ceiling_succeeds
  ③ test_no_tier_call_behaves_exactly_like_before
"""
import json
import pathlib
import re

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import settings as settings_api
from app.core import agent_tier


# ============================================================
# 最小 aiosqlite 替身：只实现 settings 表用到的两类语句
# ============================================================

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


def _ensure_write_tools_registered():
    """把创作 CRUD 工具注册进真实总线，保证白名单过滤与生产同构。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_creative_crud_tools()
    return {m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")}


# ============================================================
# ① 超 ceiling 的 POST：400 + 响应逐项指出「哪个键超限、属于哪个更高档」
# ============================================================

async def test_post_over_ceiling_returns_400_with_per_key_reasons(policy_store):
    registered = _ensure_write_tools_registered()
    assert "character.create" in registered, "前置条件：真实注册表里必须存在该 WRITE 工具"

    request = settings_api.AgentSecurityPolicyRequest(
        mutation_gate_mode="always_ask",
        allow_terminal=True,
        autonomous_whitelist=["plugin_install", "character.create"],
        capabilities={"computer_use": True, "app_launch": True, "browser_control": False},
        tier="incubation",
    )

    with pytest.raises(HTTPException) as exc_info:
        await settings_api.update_agent_security_policy(request, _http_request())

    exc = exc_info.value
    assert exc.status_code == 400
    assert exc.detail["success"] is False
    assert exc.detail["data"]["tier"] == "incubation"

    flagged = {item["key"]: item for item in exc.detail["data"]["violations"]}
    assert {"computer_use", "app_launch", "plugin_install", "terminal"} <= set(flagged)
    # 为什么：必须点名更高的档
    assert flagged["computer_use"]["granted_by"] == "global"
    assert "全局 AI" in flagged["computer_use"]["reason"]
    assert flagged["plugin_install"]["granted_by"] == "global"
    assert flagged["plugin_install"]["field"] == "autonomous_whitelist"
    assert flagged["terminal"]["field"] == "allow_terminal"
    # 关闭动作合法（browser_control=False 不算放开），不进违规清单
    assert "browser_control" not in flagged
    # 被拒时一个字节都不落库
    assert policy_store == {}


async def test_over_ceiling_capability_on_global_tier_is_allowed(policy_store):
    """global 档是全量上限：同样的能力集在 global 档必须通过（证明是分层而非一刀切）。"""
    request = settings_api.AgentSecurityPolicyRequest(
        mutation_gate_mode="always_ask",
        allow_terminal=True,
        autonomous_whitelist=["plugin_install"],
        capabilities={"computer_use": True, "app_launch": True},
        tier="global",
    )
    resp = await settings_api.update_agent_security_policy(request, _http_request())
    assert resp["success"] is True
    assert resp["data"]["tier"] == "global"
    assert policy_store["agent_security_policy"]


# ============================================================
# ② 在 ceiling 内收窄：成功 + 落独立存储位 + 审计 who/when/tier/from→to
# ============================================================

async def test_post_narrowing_within_ceiling_succeeds(policy_store):
    _ensure_write_tools_registered()

    request = settings_api.AgentSecurityPolicyRequest(
        mutation_gate_mode="auto",
        allow_terminal=False,
        autonomous_whitelist=["character.create", "outline.update"],
        capabilities={"computer_use": False, "browser_control": False, "app_launch": False},
        tier="creative",
    )
    resp = await settings_api.update_agent_security_policy(request, _http_request("unit-test"))

    assert resp["success"] is True
    assert resp["data"]["tier"] == "creative"
    assert "下次会话生效" in resp["message"]

    stored = json.loads(policy_store["agent_security_policy::creative"])
    assert stored["mutation_gate_mode"] == "auto"
    assert stored["autonomous_whitelist"] == ["character.create", "outline.update"]
    assert "tier" not in stored, "tier 只体现在存储键上，不污染策略 JSON"
    assert "agent_security_policy" not in policy_store, "global 档存储位不得被其它档覆盖"

    audit = json.loads(policy_store["agent_policy_audit_log"])
    entry = audit[-1]
    assert entry["tier"] == "creative"
    assert entry["tier_label"] == "创作 AI"
    assert entry["who"] == "unit-test"
    assert entry["when"]
    changed = {item["field"] for item in entry["changes"]}
    assert {"mutation_gate_mode", "autonomous_whitelist"} <= changed
    from_to = {item["field"]: (item["from"], item["to"]) for item in entry["changes"]}
    assert from_to["mutation_gate_mode"] == ("always_ask", "auto")

    # GET 该档：策略 + ceiling + 被锁键 + 三档预设 + 生效时机
    got = await settings_api.get_agent_security_policy(tier="creative")
    data = got["data"]
    assert data["tier"] == "creative"
    assert data["mutation_gate_mode"] == "auto"
    assert "character.create" in data["ceiling"]["tools"]
    assert "plugin_install" not in data["ceiling"]["tools"]
    assert data["locked_capabilities"] and all(
        item["granted_by"] == "global" for item in data["locked_capabilities"]
    )
    assert set(data["presets"]) == {"conservative", "recommended", "loose"}
    conservative = set(data["presets"]["conservative"]["tools"])
    loose = set(data["presets"]["loose"]["tools"])
    assert conservative < loose, "保守预设必须严格窄于宽松预设"
    assert loose <= set(data["ceiling"]["tools"])
    assert data["takes_effect"] == "next_session"

    # 再收窄到空集：收窄方向永远合法
    narrow = settings_api.AgentSecurityPolicyRequest(
        mutation_gate_mode="read_only",
        allow_terminal=False,
        autonomous_whitelist=[],
        capabilities={},
        tier="creative",
    )
    resp2 = await settings_api.update_agent_security_policy(narrow, _http_request())
    assert resp2["success"] is True
    assert json.loads(policy_store["agent_security_policy::creative"])["autonomous_whitelist"] == []

    # 审计可读回（最新在前）
    audit_resp = await settings_api.get_agent_policy_audit(limit=5, tier="creative")
    assert audit_resp["data"]["total"] >= 2
    assert audit_resp["data"]["entries"][0]["tier"] == "creative"


# ============================================================
# ③ 不传 tier（四个既有调用方）：行为与三档分层前逐字段一致
# ============================================================

_LEGACY_FIELDS = (
    "mutation_gate_mode",
    "plan_approval_enforced",
    "audit_logging_enabled",
    "allow_terminal",
    "autonomous_whitelist",
    "capabilities",
    # T-035：权限选择器 + 工作区两层。新增的是**追加字段**，老调用方读到的
    # 旧 6 个字段语义与取值逐位不变；这三项缺失时一律按 full / 默认工作区 / 不限作品处理。
    "access_mode",
    "workspace_root",
    "workspace_novel_id",
)


def _legacy_get_reference(store):
    """三档分层之前 GET /api/settings/agent-policy 的逻辑逐行复刻，作为对照真值。"""
    default_policy = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": dict(settings_api._DEFAULT_CAPABILITIES),
        "access_mode": "full",
        "workspace_root": settings_api.agent_access_mode.default_workspace_root(),
        "workspace_novel_id": "",
    }
    raw = store.get("agent_security_policy")
    if raw:
        policy = json.loads(raw)
        saved_caps = policy.pop("capabilities", None)
        default_policy.update(policy)
        merged_caps = dict(settings_api._DEFAULT_CAPABILITIES)
        if isinstance(saved_caps, dict):
            for key, value in saved_caps.items():
                if key in settings_api._DEFAULT_CAPABILITIES:
                    merged_caps[key] = bool(value)
        default_policy["capabilities"] = merged_caps
    return default_policy


async def test_no_tier_call_behaves_exactly_like_before(policy_store):
    _ensure_write_tools_registered()

    # (1) 默认 GET（AgentSecuritySettings / AgentPermissionPicker 的读路径）
    got = await settings_api.get_agent_security_policy()
    assert got == {"code": 0, "success": True, "data": _legacy_get_reference(policy_store)}
    assert tuple(got["data"].keys()) == _LEGACY_FIELDS, "默认 GET 不得新增/删除任何顶层字段"

    # (2) 不传 tier 的 POST：请求体、落库 JSON、响应 data 三者都不得多出 tier
    request_body = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": True,
        "autonomous_whitelist": [],
        "capabilities": {"computer_use": True, "bogus_key": True},
    }
    legacy_request = settings_api.AgentSecurityPolicyRequest(**request_body)
    assert "tier" in legacy_request.model_dump() and legacy_request.tier is None

    resp = await settings_api.update_agent_security_policy(legacy_request, _http_request("AgentPermissionPicker"))
    expected = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": True,
        "autonomous_whitelist": [],
        # 未知能力键仍被丢弃（防注入提权），已知键值强制 bool
        "capabilities": {"computer_use": True},
        # 请求未带这三项 → 落库为生效值（full / 默认工作区 / 不限作品）
        "access_mode": "full",
        "workspace_root": settings_api.agent_access_mode.default_workspace_root(),
        "workspace_novel_id": "",
    }
    assert resp["code"] == 0 and resp["success"] is True
    assert resp["message"] == "智能体安全策略已更新并生效"
    assert resp["data"] == expected
    assert tuple(resp["data"].keys()) == _LEGACY_FIELDS
    assert json.loads(policy_store["agent_security_policy"]) == expected
    assert "agent_security_policy::global" not in policy_store, "默认档必须复用历史存储键"

    # (3) 默认 GET 读回同一份策略，且与复刻逻辑一致
    got2 = await settings_api.get_agent_security_policy(tier=None)
    assert got2["data"] == _legacy_get_reference(policy_store)
    assert got2["data"]["capabilities"]["computer_use"] is True

    # (4) 默认档的变更同样进审计，但标注 tier=global
    audit = json.loads(policy_store["agent_policy_audit_log"])
    assert audit[-1]["tier"] == "global"
    assert audit[-1]["who"] == "AgentPermissionPicker"


# ============================================================
# ④ 键名真实性 + 层级不可配置的结构不变量
# ============================================================

# 注册点用「名字列表 / 循环」注册、源码字面正则看不见的键（T-013f 披露，逐个可核）：
#   · reach_*（15 个）+ system_install → app/services/agent_reach_bridge.py 的 REACH_TOOLS
#     列表（"name": "..."），由 main.py startup 循环注册；
#   · skill.list / skill.load / skill.lookup / skill.save / skill.update /
#     skill.install_github → app/core/skill_curator.py 的 for name in (...) 循环注册。
#     （下划线旧名 skill_list / skill_save 等已随「点号现役名」统一而退役，
#       注册表里不存在，留在豁免表会被下面的「只包含真实工具」断言抓住。）
# 本表只豁免「源码正则看不见」，不豁免「必须真实注册」：
# test_循环注册豁免表只包含真实注册工具 会逐个回注册表核对。
LOOP_REGISTERED_KEYS = frozenset({
    "reach_bilibili_search", "reach_doctor", "reach_exa_search", "reach_github_view",
    "reach_reddit_popular", "reach_reddit_read", "reach_reddit_search", "reach_reddit_sub",
    "reach_rss_read", "reach_twitter_read", "reach_twitter_search", "reach_v2ex_hot",
    "reach_web_read", "reach_xueqiu_stock", "reach_youtube_transcript",
    "system_install",
    "skill.list", "skill.load", "skill.lookup", "skill.save", "skill.update",
    "skill.install_github",
})


def test_tier_ceilings_are_real_keys_and_strictly_hierarchical():
    ceiling_global = agent_tier.ceiling_for(agent_tier.AgentTier.GLOBAL)
    ceiling_incubation = agent_tier.ceiling_for(agent_tier.AgentTier.INCUBATION)
    ceiling_creative = agent_tier.ceiling_for(agent_tier.AgentTier.CREATIVE)

    assert ceiling_global.capabilities == set(agent_tier.CAPABILITY_KEYS)
    assert ceiling_incubation.capabilities == set()
    assert ceiling_creative.capabilities == set()

    assert ceiling_incubation.tools < ceiling_global.tools
    assert ceiling_creative.tools < ceiling_global.tools
    # 孵化与创作同级：互不包含（同级不同集）
    assert ceiling_incubation.tools - ceiling_creative.tools
    assert ceiling_creative.tools - ceiling_incubation.tools

    # 键名必须能在真实注册点找到，禁止凭空发明
    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    source = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in app_dir.rglob("*.py")
    )
    registered = set(re.findall(r'name="([^"]+)"', source)) | set(
        re.findall(r'register_tool\(\s*"([^"]+)"', source)
    )
    for key in ceiling_global.tools | ceiling_incubation.tools | ceiling_creative.tools:
        assert key in registered or key in LOOP_REGISTERED_KEYS, (
            f"能力/工具键 '{key}' 在真实注册点找不到"
        )
    for key in agent_tier.CAPABILITY_KEYS:
        assert key in settings_api._DEFAULT_CAPABILITIES


def test_循环注册豁免表只包含真实注册工具():
    """豁免表不得变成「凭空发明键」的后门：每个名字都必须真在工具面里。

    工具面取 agent_tier.registry_tool_index()（注册表 ∪ main.py 内联 ∪ Agent-Reach 渠道）：
    reach_* / system_install 在本环境不落 AgentToolRegistry（main.py:2320 的 startup 循环
    没跑），但确实是注册点里的真实定义，由 _reach_tool_permissions() 读入。
    """
    agent_tier.refresh_ceilings(force=True)
    tool_face = set(agent_tier.registry_tool_index())
    stale = sorted(key for key in LOOP_REGISTERED_KEYS if key not in tool_face)
    assert not stale, f"豁免表里的键已不在真实工具面（删掉它并说明原因）：{stale}"


def test_unknown_tier_rejected():
    with pytest.raises(ValueError):
        agent_tier.AgentTier.parse("superuser")
    assert agent_tier.AgentTier.parse(None) is agent_tier.AgentTier.GLOBAL

# ============================================================
# ⑤ HTTP 层（真实路由 + 真实状态码）：可选 tier 查询参数与 400 响应体
# ============================================================

def _http_app():
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(settings_api.router)
    return app


def test_http_layer_tier_query_and_400_body(policy_store):
    from fastapi.testclient import TestClient

    _ensure_write_tools_registered()
    client = TestClient(_http_app())

    # 不传 tier：HTTP 200 + 与三档前一致的 6 个顶层字段
    legacy = client.get("/api/settings/agent-policy")
    assert legacy.status_code == 200
    legacy_body = legacy.json()
    assert legacy_body["code"] == 0
    assert tuple(legacy_body["data"].keys()) == _LEGACY_FIELDS

    # 传 tier：本档上限随层变化（孵化与创作同级不同集）
    creative = client.get("/api/settings/agent-policy", params={"tier": "creative"})
    assert creative.status_code == 200
    creative_data = creative.json()["data"]
    incubation = client.get("/api/settings/agent-policy", params={"tier": "incubation"})
    assert incubation.status_code == 200
    incubation_data = incubation.json()["data"]
    assert creative_data["tier"] == "creative"
    assert incubation_data["tier"] == "incubation"
    assert set(creative_data["ceiling"]["tools"]) != set(incubation_data["ceiling"]["tools"])
    assert creative_data["locked_capabilities"] and incubation_data["locked_capabilities"]

    # 非法 tier：400
    bad_tier = client.get("/api/settings/agent-policy", params={"tier": "root"})
    assert bad_tier.status_code == 400

    # 超上限 POST：400 + 逐项 violations（HTTP 语义，不是 HTTP 200 + success:false）
    over = client.post("/api/settings/agent-policy", json={
        "mutation_gate_mode": "always_ask",
        "allow_terminal": True,
        "autonomous_whitelist": [],
        "capabilities": {"app_launch": True},
        "tier": "creative",
    })
    assert over.status_code == 400
    body = over.json()
    violations = body["detail"]["data"]["violations"]
    assert {item["key"] for item in violations} == {"app_launch", "terminal"}
    assert all(item["granted_by"] == "global" for item in violations)

    # 被拒时不产生审计记录
    audit = client.get("/api/settings/agent-policy/audit")
    assert audit.status_code == 200
    assert audit.json()["data"] == {"entries": [], "total": 0}

    # 收窄保存后审计立刻可读（who 来自 X-Agent-Operator 请求头）
    saved = client.post("/api/settings/agent-policy", json={
        "mutation_gate_mode": "read_only",
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
        "tier": "incubation",
    }, headers={"X-Agent-Operator": "settings-ui"})
    assert saved.status_code == 200
    assert saved.json()["success"] is True
    audit2 = client.get("/api/settings/agent-policy/audit", params={"tier": "incubation"})
    entries = audit2.json()["data"]["entries"]
    assert len(entries) == 1
    assert entries[0]["who"] == "settings-ui"
    assert entries[0]["tier"] == "incubation"
    assert any(change["field"] == "mutation_gate_mode" for change in entries[0]["changes"])
