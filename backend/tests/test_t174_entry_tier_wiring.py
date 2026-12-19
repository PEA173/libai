"""2026-12-19 权限统一一套（取代 T-174 三入口分档）。

钉：三个入口读同一行统一策略 agent_security_policy；请求体塞 tier
不改变判定；存储键恒为统一键。
"""
from app.core.agent_runtime import agent_policy_storage_key
from app.core.agent_tier import AgentTier, tier_for_entry


def test_存储键恒统一():
    for tier in (AgentTier.GLOBAL, AgentTier.INCUBATION, AgentTier.CREATIVE, None, "creative"):
        assert agent_policy_storage_key(tier) == "agent_security_policy"


def test_入口不分场景():
    assert tier_for_entry("ai_chat") is None
    assert tier_for_entry("incubate_assistant") is None
    assert tier_for_entry("agent_run") is None
