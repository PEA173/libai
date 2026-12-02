# backend/tests/test_writing_swarm.py
import pytest
from app.core.writing_swarm import (
    WritingSwarmRole,
    WritingSwarmOrchestrator,
    ROLE_SYSTEM_PROMPT_DEFAULTS,
    ROLE_TOOL_WHITELISTS,
    ROLE_TO_AGENT_TYPE,
    ROLE_CONFIG,
    swarm_delegate,
    _writing_swarm,
)
from app.core.sub_agent import SubAgentType


def test_three_roles_defined():
    """应有 3 种预设角色"""
    assert len(WritingSwarmRole) == 3
    assert WritingSwarmRole.RESEARCHER in WritingSwarmRole
    assert WritingSwarmRole.POLISHER in WritingSwarmRole
    assert WritingSwarmRole.REVIEWER in WritingSwarmRole


def test_each_role_has_system_prompt():
    """每个角色应有系统提示词"""
    for role in WritingSwarmRole:
        prompt = ROLE_SYSTEM_PROMPT_DEFAULTS[role]
        assert len(prompt) > 50, f"角色 {role} 的提示词太短"
        assert "职责" in prompt or "负责" in prompt


def test_each_role_has_tool_whitelist():
    """每个角色应有工具白名单"""
    for role in WritingSwarmRole:
        tools = ROLE_TOOL_WHITELISTS[role]
        assert len(tools) >= 3, f"角色 {role} 的工具白名单太短"
        # 所有工具名应为字符串
        for tool in tools:
            assert isinstance(tool, str)


def test_role_to_agent_type_mapping():
    """角色应正确映射到 SubAgentType"""
    assert ROLE_TO_AGENT_TYPE[WritingSwarmRole.RESEARCHER] == SubAgentType.EXPLORE
    assert ROLE_TO_AGENT_TYPE[WritingSwarmRole.POLISHER] == SubAgentType.WRITE
    assert ROLE_TO_AGENT_TYPE[WritingSwarmRole.REVIEWER] == SubAgentType.REVIEW


def test_task_role_mapping_complete():
    """任务类型映射应覆盖 6 种常见任务"""
    orchestrator = WritingSwarmOrchestrator()
    assert len(orchestrator.TASK_ROLE_MAPPING) >= 6
    # optimize_chapter 应包含全部 3 个角色
    assert len(orchestrator.TASK_ROLE_MAPPING["optimize_chapter"]) == 3


def test_build_config_max_iterations():
    """子 Agent 配置的 max_iterations 应按角色读取（I-6: Researcher=3, Polisher=3, Reviewer=2）"""
    orchestrator = WritingSwarmOrchestrator()
    config = orchestrator._build_config(
        WritingSwarmRole.RESEARCHER, "测试任务", novel_id=1
    )
    assert config.max_iterations == ROLE_CONFIG[WritingSwarmRole.RESEARCHER]["max_iterations"]
    assert config.max_iterations == 3
    assert config.agent_type == SubAgentType.EXPLORE
    assert "mcp.list_resources" in config.allowed_tools


def test_build_config_all_roles():
    """所有角色都应能构建有效配置，max_iterations 按 ROLE_CONFIG 读取"""
    orchestrator = WritingSwarmOrchestrator()
    for role in WritingSwarmRole:
        config = orchestrator._build_config(role, "测试", novel_id=1)
        assert config.max_iterations == ROLE_CONFIG[role]["max_iterations"]
        assert config.max_iterations in (2, 3)  # 项目约束 3-5 范围内的合理值
        assert config.parent_novel_id == 1
        assert len(config.allowed_tools) >= 3


def test_writing_swarm_singleton():
    """_writing_swarm 应为模块级单例"""
    assert _writing_swarm is not None
    assert isinstance(_writing_swarm, WritingSwarmOrchestrator)

