# backend/tests/test_perm_slim_20261219.py
"""2026-12-19 助手与权限瘦身：工具分级真源 + 外部操控临时/总是允许 + 助手模式恒自适应。

钉四件事：
1. 副作用工具不得标 READ（add_outline 等 24 项注册入口强制纠正，set_permission_level
   也降不回去）；纯视觉 a2ui.emit 保留 READ。
2. 外部操控能力门禁真拦：开关关 + 无临时授权 ⇒ BLOCKING 拒绝（capability_disabled，
   带临时/总是/拒绝选项）；临时授权只对本会话有效；开关开（总是允许）不再拦。
3. get_all_tools_metadata 透传 capability（丢字段会让门禁视图绕过能力确认）。
4. 助手模式恒自适应：目录只有 auto，旧手动值解析/迁移为 auto。
"""
import pytest

from app.core import agent_runtime as ar
from app.core.agent_runtime import AuthAction, Channel, RuntimeContext, authorize_tool
from app.core.agent_tool_registry import SIDE_EFFECT_TOOL_LEVELS, AgentToolRegistry


@pytest.fixture(scope="module", autouse=True)
def _ensure_tools_registered():
    from app.core.agent_tool_registry import initialize_v10_tools
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_v10_tools()
    initialize_creative_crud_tools()
    yield


def test_副作用工具分级不得只读():
    assert SIDE_EFFECT_TOOL_LEVELS["add_outline"] == "WRITE"
    for name, level in SIDE_EFFECT_TOOL_LEVELS.items():
        assert level in {"WRITE", "DELETE", "SYSTEM"}, name
        info = AgentToolRegistry.get_tool_metadata(name)
        if info is not None:
            assert info.get("permission_level") == level, name


def test_add_outline注册为WRITE且降不回READ():
    info = AgentToolRegistry.get_tool_metadata("add_outline")
    assert info is not None
    assert info["permission_level"] == "WRITE"
    AgentToolRegistry.set_permission_level("add_outline", "READ")
    assert AgentToolRegistry.get_tool_metadata("add_outline")["permission_level"] == "WRITE"


def test_纯视觉a2ui保留READ():
    info = AgentToolRegistry.get_tool_metadata("a2ui.emit")
    if info is not None:
        assert info["permission_level"] == "READ"


def test_元数据透传capability():
    metas = {m["name"]: m for m in AgentToolRegistry.get_all_tools_metadata()}
    host = metas.get("host.capture_screen")
    if host is not None:
        assert host.get("capability") == "computer_use"


class _Registry:
    def __init__(self):
        self._registry = {
            "host.capture_screen": {
                "name": "host.capture_screen",
                "description": "截屏",
                "category": "host",
                "permission_level": "SYSTEM",
                "capability": "computer_use",
            }
        }


def _policy(cap_on: bool):
    return {
        "access_mode": "full",
        "capabilities": {"computer_use": cap_on, "browser_control": False, "app_launch": False},
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
    }


def _authorize(monkeypatch, *, cap_on: bool, session_id: str):
    monkeypatch.setattr(ar, "_load_runtime_policy", lambda tier: (_policy(cap_on), True))
    ctx = RuntimeContext(session_id=session_id)
    return authorize_tool(
        "host.capture_screen", ctx, channel=Channel.BLOCKING, registry=_Registry(), arguments={},
    )


def test_能力关闭未批准真拦(monkeypatch):
    ar.clear_temp_capabilities("cap-test-a")
    result = _authorize(monkeypatch, cap_on=False, session_id="cap-test-a")
    assert result.action is AuthAction.DENY
    assert result.reason == "capability_disabled"
    perm = result.permission or {}
    assert perm.get("capability") == "computer_use"
    assert perm.get("capability_grant_options") == ["temp", "always", "deny"]


def test_临时允许仅本会话(monkeypatch):
    ar.clear_temp_capabilities("cap-test-b")
    ar.clear_temp_capabilities("cap-test-c")
    ar.grant_temp_capability("cap-test-b", "computer_use")
    ok = _authorize(monkeypatch, cap_on=False, session_id="cap-test-b")
    assert ok.reason != "capability_disabled"
    other = _authorize(monkeypatch, cap_on=False, session_id="cap-test-c")
    assert other.reason == "capability_disabled"
    ar.clear_temp_capabilities("cap-test-b")
    expired = _authorize(monkeypatch, cap_on=False, session_id="cap-test-b")
    assert expired.reason == "capability_disabled"


def test_总是允许开关开不再拦(monkeypatch):
    result = _authorize(monkeypatch, cap_on=True, session_id="cap-test-d")
    assert result.reason != "capability_disabled"


def test_助手模式恒自适应():
    from app.services import assistant_hub as hub

    assert [m["id"] for m in hub.MODE_CATALOG] == ["auto"]
    listed = hub.list_modes(current="minimal")
    assert listed["current"] == "auto"
    assert [m["id"] for m in listed["modes"]] == ["auto"]
    assert hub.is_selectable("minimal") is False
    assert hub.is_selectable("auto") is True
    resolved = hub.resolve_adaptive_mode("写一章", configured_mode="custom")
    assert resolved["configured_mode"] == "auto"
