# backend/tests/test_v11_1_evolution.py
"""
V11.1 自愈编译与脑部自发进化全量集成测试套件

验证三大核心维度：
1. Zone 1 物理沙箱隔离防线（阻止越权写入核心目录）
2. RSI 自进化技能编写、沙箱验证、importlib 热加载与动态执行
3. 智能体大五人格基因变异繁衍与数据库持久化
"""

import pytest
import os
import sys
import asyncio
from unittest.mock import patch, AsyncMock

# 确保 backend 目录在 Python 路径中
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)


@pytest.mark.asyncio
async def test_sandbox_write_barrier_enforcement():
    """
    验证 1：测试 V10 物理沙箱是否能够严格阻断越权写入限制区（如 app/core/ 目录）。

    V10EvolutionSandbox.verify_write_path() 对核心路径必须返回 (False, reason)。
    """
    from app.core.paths import ROOT_DIR
    from app.evolution.sandbox_enforcer import V10EvolutionSandbox

    # 模拟一个恶意或错误的写入尝试：企图自我改写核心路径 paths.py
    malicious_path = os.path.join(str(ROOT_DIR), "app", "core", "paths.py")

    # 验证：物理沙箱必须返回 False，将其阻断
    is_allowed, reason = V10EvolutionSandbox.verify_write_path(malicious_path)
    assert is_allowed is False, (
        f"沙箱未阻断核心路径写入: {malicious_path}, reason: {reason}"
    )


@pytest.mark.asyncio
async def test_rsi_skill_mutation_and_hot_loading():
    """
    验证 2：测试 AGI 自主编写 Python 函数、写入隔离区、动态 importlib 编译热加载、
    并成功注册为总线新工具。

    使用 mock 模拟 LLM 返回，避免测试依赖实际大模型服务。
    """
    from app.services.skill_mutator import SkillMutator
    from app.core.agent_tool_registry import AgentToolRegistry

    skill_name = "test_calculate_ratio"
    requirement = "接收一个字符串，计算中文字符与英文字符的比例，返回一个浮点数值。"

    # 模拟 LLM 返回的 Python 代码
    mock_code = '''
async def test_calculate_ratio(args: dict) -> dict:
    """
    计算中文字符与英文字符的比例。
    args: {"text": "输入文本"}
    返回: {"ratio": float, "chinese_count": int, "english_count": int}
    """
    text = args.get("text", "")
    chinese_count = sum(1 for c in text if '\\u4e00' <= c <= '\\u9fff')
    english_count = sum(1 for c in text if c.isascii() and c.isalpha())
    total = chinese_count + english_count
    ratio = chinese_count / total if total > 0 else 0.0
    return {"ratio": round(ratio, 4), "chinese_count": chinese_count, "english_count": english_count}
'''

    # 使用 mock 避免依赖实际 LLM 服务
    with patch("app.services.skill_mutator.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = mock_code

        # 1. 运行自愈变异器，自动生成代码并执行热加载
        result = await SkillMutator.mutate_and_load_new_skill(skill_name, requirement)

    assert result["success"] is True, f"技能变异失败: {result.get('error')}"
    assert result["skill_name"] == skill_name
    assert os.path.exists(result["file_path"]), "物理代码文件未落盘"

    # 2. 检查工具总线：验证新技能是否已被成功注册
    tools = AgentToolRegistry.get_all_tools_metadata()
    tool_names = [t["name"] for t in tools]
    assert skill_name in tool_names, f"技能 {skill_name} 未在工具总线中找到"

    # 3. 物理执行测试：验证热加载后的新技能能否接收参数并执行
    execution_result = await AgentToolRegistry.execute_tool(
        skill_name,
        {"args": {"text": "梨最好食 Novel OS V11.1"}},
    )
    assert execution_result is not None, "技能执行返回 None"
    assert execution_result.get("success") is True, (
        f"技能执行失败: {execution_result}"
    )

    # 清理：注销测试工具
    AgentToolRegistry.unregister_tool(skill_name)


@pytest.mark.asyncio
async def test_agent_swarm_breeding_and_genome_mutation():
    """
    验证 3：测试父智能体克隆并繁衍题材专属子 Agent，并成功并入 Swarm 辩论大厅。

    科幻流派需要极高的 Openness（开放度）基因。
    """
    from app.services.agent_breeder import AgentBreeder
    from app.core.database import get_standalone_db

    parent_id = "did:agent:0x_parent_aris"
    genre = "科幻"

    # 1. 运行繁衍管理器，产生子智能体并自动进行大五人格基因变异
    breed_result = await AgentBreeder.breed_new_symbiotic_agent(parent_id, genre)

    assert breed_result["success"] is True, f"繁衍失败: {breed_result.get('error')}"
    assert breed_result["genre"] == genre

    # 2. 验证基因变异正确性：科幻流派需要极高的 Openness (开放度) 基因
    child_personality = breed_result["genome"]["personality"]
    assert child_personality["openness"] >= 0.90, (
        f"科幻流派子智能体 openness 应 >= 0.90, 实际: {child_personality['openness']}"
    )

    # 3. 验证数据库持久化：子智能体作为角色，必须成功存入 characters 表
    # characters 表使用 AUTOINCREMENT id，所以通过 alias 查询
    child_alias = f"AGI_Copilot_{genre}"
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT * FROM characters WHERE alias = ? ORDER BY created_at DESC LIMIT 1",
            (child_alias,),
        )
        row = await cursor.fetchone()
        assert row is not None, (
            f"子智能体未持久化到 characters 表 (alias={child_alias})"
        )
        assert row["alias"] == child_alias, (
            f"alias 不匹配: 期望 {child_alias}, 实际 {row['alias']}"
        )
    finally:
        await db.close()
