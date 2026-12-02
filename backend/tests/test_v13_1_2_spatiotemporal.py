# backend/tests/test_v13_1_2_spatiotemporal.py
"""
V13.1 + V13.2 全栈集成测试套件

验证两大核心特性：
1. V13.1 4D 时空分支引擎：时间线分支创建、父子链递归合并、时空矛盾检测
2. V13.2 单步辩论控制器：天神神谕注入、议员禁言、单步推进
"""

import pytest
import asyncio
import os
import sys
import json
import time as _time
from unittest.mock import AsyncMock, patch

# 确保 backend 目录在 Python 路径中
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)


# ============================================================
# V13.1 多维时空图谱测试
# ============================================================

@pytest.mark.asyncio
async def test_v13_1_create_and_list_timeline_branches():
    """
    验证 V13.1：创建时间线分支并列出，验证父子关系。
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine
    from app.core.database import run_v13_cognitive_migrations

    # 1. 确保数据库表已创建
    await run_v13_cognitive_migrations()

    # 2. 创建主时间线
    test_novel_id = int(_time.time()) % 100000 + 910000

    result_main = await SpatiotemporalEngine.create_timeline_branch(
        novel_id=test_novel_id,
        branch_id=f"branch_main_{test_novel_id}",
        branch_name="前世主线",
        parent_branch_id=None,
        split_chapter_no=0
    )
    assert result_main["success"] is True

    # 3. 创建重生分支（父分支为主时间线）
    result_rebirth = await SpatiotemporalEngine.create_timeline_branch(
        novel_id=test_novel_id,
        branch_id=f"branch_rebirth_{test_novel_id}",
        branch_name="重生逆袭线",
        parent_branch_id=f"branch_main_{test_novel_id}",
        split_chapter_no=10
    )
    assert result_rebirth["success"] is True

    # 4. 列出所有分支
    branches = await SpatiotemporalEngine.list_timeline_branches(test_novel_id)
    assert len(branches) >= 2
    # 验证父子关系
    rebirth_branch = next(b for b in branches if "rebirth" in b["id"])
    assert rebirth_branch["parent_branch_id"] == f"branch_main_{test_novel_id}"
    assert rebirth_branch["parent_name"] == "前世主线"


@pytest.mark.asyncio
async def test_v13_1_resolve_active_world_state_with_parent_chain():
    """
    验证 V13.1：resolve_active_world_state 递归合并父子分支事实，
    子分支属性覆盖父分支属性。
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine
    from app.core.database import run_v13_cognitive_migrations, get_standalone_db

    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 920000
    main_branch = f"st_main_{test_novel_id}"
    child_branch = f"st_child_{test_novel_id}"

    # 1. 创建父子分支
    await SpatiotemporalEngine.create_timeline_branch(
        novel_id=test_novel_id, branch_id=main_branch,
        branch_name="主时间线", split_chapter_no=0
    )
    await SpatiotemporalEngine.create_timeline_branch(
        novel_id=test_novel_id, branch_id=child_branch,
        branch_name="重生分支", parent_branch_id=main_branch,
        split_chapter_no=5
    )

    # 2. 父分支写入角色存活事实
    await SpatiotemporalEngine.add_spatiotemporal_fact(
        novel_id=test_novel_id, branch_id=main_branch,
        entity_type="character", entity_id="char_001",
        attribute_name="status", attribute_value="alive",
        valid_from_chapter=1, valid_to_chapter=9999
    )

    # 3. 子分支写入角色死亡事实（覆盖父分支）
    await SpatiotemporalEngine.add_spatiotemporal_fact(
        novel_id=test_novel_id, branch_id=child_branch,
        entity_type="character", entity_id="char_001",
        attribute_name="status", attribute_value="dead",
        valid_from_chapter=6, valid_to_chapter=9999
    )

    # 4. 在子分支第 10 章解析世界状态 → 角色应为 dead
    world_state = await SpatiotemporalEngine.resolve_active_world_state(
        novel_id=test_novel_id, branch_id=child_branch,
        current_chapter_no=10
    )
    key = "character_char_001_status"
    assert key in world_state, f"世界状态中未找到 {key}: {world_state}"
    assert world_state[key] == "dead", f"子分支应覆盖为 dead，实际: {world_state[key]}"

    # 5. 在子分支第 3 章（分裂前）解析 → 角色应为 alive（继承父分支）
    world_state_early = await SpatiotemporalEngine.resolve_active_world_state(
        novel_id=test_novel_id, branch_id=child_branch,
        current_chapter_no=3
    )
    assert world_state_early.get(key) == "alive", \
        f"分裂前应继承父分支 alive，实际: {world_state_early.get(key)}"


@pytest.mark.asyncio
async def test_v13_1_detect_temporal_contradictions():
    """
    验证 V13.1：detect_temporal_contradictions 检测死亡角色在正文中出现。
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine
    from app.core.database import run_v13_cognitive_migrations, get_standalone_db

    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 930000
    branch_id = f"contra_branch_{test_novel_id}"

    # 1. 创建分支
    await SpatiotemporalEngine.create_timeline_branch(
        novel_id=test_novel_id, branch_id=branch_id,
        branch_name="测试分支", split_chapter_no=0
    )

    # 2. 创建角色
    db = await get_standalone_db("app")
    try:
        # 先创建小说
        await db.execute(
            "INSERT OR IGNORE INTO novels (id, title, author) VALUES (?, ?, ?)",
            (test_novel_id, "测试小说_V13", "测试作者")
        )
        await db.commit()

        # 创建角色
        await db.execute(
            "INSERT INTO characters (novel_id, name) VALUES (?, ?)",
            (test_novel_id, "林月如")
        )
        await db.commit()

        cursor = await db.execute("SELECT id FROM characters WHERE novel_id = ? AND name = ?", (test_novel_id, "林月如"))
        char_row = await cursor.fetchone()
        await cursor.close()
        char_id = str(char_row["id"])
    finally:
        await db.close()

    # 3. 写入角色死亡事实
    await SpatiotemporalEngine.add_spatiotemporal_fact(
        novel_id=test_novel_id, branch_id=branch_id,
        entity_type="character", entity_id=char_id,
        attribute_name="status", attribute_value="dead",
        valid_from_chapter=1, valid_to_chapter=9999
    )

    # 4. 检测矛盾：正文中出现了死亡角色
    text_with_dead_char = "林月如微微一笑，说道：'一切都结束了。'"
    contradictions = await SpatiotemporalEngine.detect_temporal_contradictions(
        novel_id=test_novel_id, branch_id=branch_id,
        current_chapter_no=5, text=text_with_dead_char
    )

    assert len(contradictions) > 0, "应检测到时空矛盾"
    assert contradictions[0]["severity"] == "critical"
    assert "林月如" in contradictions[0]["detail"]

    # 5. 正文中不包含死亡角色 → 无矛盾
    text_safe = "天空晴朗，微风拂过山岗。"
    contradictions_safe = await SpatiotemporalEngine.detect_temporal_contradictions(
        novel_id=test_novel_id, branch_id=branch_id,
        current_chapter_no=5, text=text_safe
    )
    assert len(contradictions_safe) == 0, "安全文本不应检测到矛盾"


# ============================================================
# V13.2 单步辩论 + 天神神谕 + 议员禁言测试
# ============================================================

@pytest.mark.asyncio
async def test_v13_2_step_debate_single_step():
    """
    验证 V13.2：单步推进辩论，第一个议员 (PlotAgent) 发言。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    # 确保表存在（V10 创建 sw_debates，V13 添加 ALTER 列）
    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 940000

    # 1. 创建测试辩论
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：主角是否应该重生", )
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    assert debate_id is not None

    # 2. Mock call_llm 避免真实调用
    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "作为剧情 Agent，我建议主角在第5章遭遇车祸重生。"

        # 3. 单步推进 → 第一个议员 PlotAgent 应发言
        result = await SwarmRoundtable.step_debate(
            novel_id=test_novel_id, debate_id=debate_id
        )

    assert result["success"] is True
    assert result["status"] == "debating"
    assert result["next_agent"] == "PlotAgent"
    assert "重生" in result["speech"]


@pytest.mark.asyncio
async def test_v13_2_oracle_injection():
    """
    验证 V13.2：天神神谕注入，oracle 消息被写入并标记 is_oracle=1。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 950000

    # 1. 创建测试辩论
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：神谕干预验证")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 2. 注入神谕
    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "遵命！按照神谕指示调整方案。"

        result = await SwarmRoundtable.step_debate(
            novel_id=test_novel_id, debate_id=debate_id,
            user_oracle="驳回！主角不能重生，改为穿越到异世界。"
        )

    assert result["success"] is True

    # 3. 验证神谕消息已写入数据库
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT agent_name, content, is_oracle FROM sw_debate_messages WHERE debate_id = ? AND is_oracle = 1",
            (debate_id,)
        )
        oracle_msg = await cursor.fetchone()
        await cursor.close()
    finally:
        await db.close()

    assert oracle_msg is not None, "神谕消息未写入数据库"
    assert oracle_msg["agent_name"] == "AuthorOracle"
    assert "驳回" in oracle_msg["content"]


@pytest.mark.asyncio
async def test_v13_2_agent_silencing():
    """
    验证 V13.2：议员禁言功能，被禁言的议员在单步推进时被跳过。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 960000

    # 1. 创建测试辩论
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：禁言验证")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 2. 禁言 PlotAgent
    result = await SwarmRoundtable.update_silenced_agents(
        debate_id=debate_id, silenced_list=["PlotAgent"]
    )
    assert result["success"] is True
    assert "PlotAgent" in result["silenced_agents"]

    # 3. 单步推进 → PlotAgent 被跳过，CharacterAgent 应发言
    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "作为人设 Agent，我审查后认为方案可行。"

        step_result = await SwarmRoundtable.step_debate(
            novel_id=test_novel_id, debate_id=debate_id
        )

    assert step_result["success"] is True
    assert step_result["next_agent"] == "CharacterAgent", \
        f"PlotAgent 被禁言后应跳到 CharacterAgent，实际: {step_result.get('next_agent')}"


@pytest.mark.asyncio
async def test_v13_2_debate_completion():
    """
    验证 V13.2：所有议员发言完毕后，辩论自动标记为 completed。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 970000

    # 1. 创建测试辩论
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：完成验证")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 2. Mock call_llm 并逐步推进 4 轮
    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "测试发言内容"

        # 第 1 步：PlotAgent
        r1 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r1["next_agent"] == "PlotAgent"

        # 第 2 步：CharacterAgent
        r2 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r2["next_agent"] == "CharacterAgent"

        # 第 3 步：ProseAgent
        r3 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r3["next_agent"] == "ProseAgent"

        # 第 4 步：ChiefEditor
        r4 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r4["next_agent"] == "ChiefEditor"

        # 第 5~8 步：一轮讲完不散会，进入第 2 轮（ROUNDTABLE_MAX_ROUNDS=2）
        r5 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r5["next_agent"] == "PlotAgent"
        r6 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r6["next_agent"] == "CharacterAgent"
        r7 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r7["next_agent"] == "ProseAgent"
        r8 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r8["next_agent"] == "ChiefEditor"

        # 第 9 步：每位议员各讲满 2 轮 → completed
        r9 = await SwarmRoundtable.step_debate(test_novel_id, debate_id)
        assert r9["status"] == "completed"
