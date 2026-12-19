"""2026-12-19 权限统一一套：场景 enforcement 已取消。

钉：tier_for_entry 对任何入口恒 None（=统一策略）；旧环境开关
AGENT_TIER_ENFORCEMENT 设与不设都不改变判定；tier_denied 不再产生。
孵化/创作标签仅保留作会话作品范围隔离标识（见 t137 围栏测试）。
"""
import pytest

from app.core.agent_runtime import tier_denied_error
from app.core.agent_tier import tier_for_entry


@pytest.mark.parametrize("entry", [
    "ai_chat", "ai_chat_stream", "agent_run", "incubate_assistant",
    "creative", "sub_agent", "unknown_entry", "",
])
def test_所有入口恒统一策略(entry):
    assert tier_for_entry(entry) is None


def test_旧环境开关不再生效(monkeypatch):
    monkeypatch.setenv("AGENT_TIER_ENFORCEMENT", "1")
    assert tier_for_entry("incubate_assistant") is None
    monkeypatch.setenv("AGENT_TIER_ENFORCEMENT", "0")
    assert tier_for_entry("incubate_assistant") is None


def test_场景天花板拒绝已取消():
    for tier in ("global", "incubation", "creative", None):
        assert tier_denied_error("terminal", tier) is None
        assert tier_denied_error("plugin_install", tier) is None
