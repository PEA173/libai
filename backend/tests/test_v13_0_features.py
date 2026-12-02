# backend/tests/test_v13_0_features.py
"""
V13.0 特性 E2E 测试套件

验证两大核心特性：
1. V13.1 多维时空图谱与叙事分支冲突引擎
2. V13.2 Swarm 内阁辩论之作者旁听与干预协议
"""

import pytest
import asyncio
import os
import sys
import json
from unittest.mock import AsyncMock, patch

# 确保 backend 目录在 Python 路径中
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)


# ============================================================
# V13.1 多维时空图谱测试
# ============================================================

@pytest.mark.asyncio
async def test_v13_1_create_and_list_timelines():
    """
    验证 V13.1：创建时间线分支并列出。
    """
    from app.services.spatiotemporal_graph_engine import SpatiotemporalGraphEngine
    from app.core.database import run_v13_cognitive_migrations

    # 1. 确保数据库表已创建
    await run_v13_cognitive_migrations()

    # 2. 创建原始时间线
    import time as _time
    test_novel_id = int(_time.time()) % 100000 + 900000  # 唯一 ID 避免数据残留

    result_original = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=test_novel_id,
        name="原始时间线",
        branch_type="original",
        description="主线剧情",
    )
    assert result_original["success"] is True
    original_id = result_original["timeline_id"]

    # 3. 创建重生时间线（父时间线为原始时间线）
    result_rebirth = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=test_novel_id,
        name="重生时间线 A",
        branch_type="rebirth",
        parent_timeline_id=original_id,
        description="主角重生后的时间线",
    )
    assert result_rebirth["success"] is True

    # 4. 列出所有时间线
    timelines = await SpatiotemporalGraphEngine.list_timelines(test_novel_id)
    assert len(timelines) >= 2, f"应至少有 2 条时间线，实际 {len(timelines)}"

    # 5. 验证时间线属性
    rebirth_tl = next((t for t in timelines if t["branch_type"] == "rebirth"), None)
    assert rebirth_tl is not None, "未找到重生时间线"
    assert rebirth_tl["parent_timeline_id"] == original_id, "父时间线 ID 不正确"

    print(f"✅ V13.1 时间线创建与列表测试通过: {len(timelines)} 条时间线")


@pytest.mark.asyncio
async def test_v13_1_add_nodes_and_get_graph():
    """
    验证 V13.1：添加时空节点并获取完整图谱数据。
    """
    from app.services.spatiotemporal_graph_engine import SpatiotemporalGraphEngine

    # 1. 创建时间线
    tl_result = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=99998,
        name="测试时间线",
        branch_type="original",
    )
    timeline_id = tl_result["timeline_id"]

    # 2. 添加多个时空节点
    for i in range(3):
        await SpatiotemporalGraphEngine.add_spatiotemporal_node(
            novel_id=99998,
            timeline_id=timeline_id,
            chapter_id=None,
            event_title=f"事件 {i}",
            event_description=f"这是第 {i} 个测试事件",
            time_label=f"第{i}天",
            spatial_location="测试地点",
            character_ids="[1, 2]",
            event_metadata='{"power_level": "元婴期"}' if i == 0 else "{}",
        )

    # 3. 获取完整图谱数据
    graph = await SpatiotemporalGraphEngine.get_graph_data(99998)

    # 4. 断言图谱结构正确
    assert len(graph["timelines"]) >= 1, "应至少有 1 条时间线"
    assert len(graph["nodes"]) >= 3, f"应至少有 3 个节点，实际 {len(graph['nodes'])}"
    assert len(graph["edges"]) >= 2, f"应至少有 2 条时序边，实际 {len(graph['edges'])}"

    # 5. 验证边类型
    temporal_edges = [e for e in graph["edges"] if e["type"] == "temporal"]
    assert len(temporal_edges) >= 2, "应至少有 2 条时序边"

    print(f"✅ V13.1 时空节点与图谱数据测试通过: {len(graph['nodes'])} 节点, {len(graph['edges'])} 边")


@pytest.mark.asyncio
async def test_v13_1_detect_conflicts():
    """
    验证 V13.1：跨时间线冲突检测。
    同一角色在不同时间线中能力等级不一致时，应检测到冲突。
    """
    from app.services.spatiotemporal_graph_engine import SpatiotemporalGraphEngine

    # 1. 创建两条时间线
    tl_a = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=99997, name="时间线A", branch_type="original"
    )
    tl_b = await SpatiotemporalGraphEngine.create_timeline(
        novel_id=99997, name="时间线B", branch_type="rebirth",
        parent_timeline_id=tl_a["timeline_id"]
    )

    # 2. 在时间线 A 中添加角色状态（元婴期）
    await SpatiotemporalGraphEngine.add_spatiotemporal_node(
        novel_id=99997,
        timeline_id=tl_a["timeline_id"],
        chapter_id=None,
        event_title="角色达到元婴期",
        character_ids='[100]',
        event_metadata='{"power_level": "元婴期"}',
    )

    # 3. 在时间线 B 中添加同一角色但状态不同（练气期）
    await SpatiotemporalGraphEngine.add_spatiotemporal_node(
        novel_id=99997,
        timeline_id=tl_b["timeline_id"],
        chapter_id=None,
        event_title="角色重生回练气期",
        character_ids='[100]',
        event_metadata='{"power_level": "练气期"}',
    )

    # 4. 执行冲突检测
    conflicts = await SpatiotemporalGraphEngine.detect_conflicts(99997)

    # 5. 断言检测到了角色状态矛盾冲突
    assert len(conflicts) >= 1, f"应检测到至少 1 个冲突，实际 {len(conflicts)}"

    state_conflict = next(
        (c for c in conflicts if c["type"] == "character_state_contradiction"), None
    )
    assert state_conflict is not None, "未检测到角色状态矛盾冲突"
    assert state_conflict["severity"] == "high", "角色状态矛盾应为高严重度"

    print(f"✅ V13.1 冲突检测测试通过: 检测到 {len(conflicts)} 个冲突")


# ============================================================
# V13.2 作者干预协议测试
# ============================================================

@pytest.mark.asyncio
async def test_v13_2_author_silence_agent():
    """
    验证 V13.2：作者禁言 Agent 议员。
    """
    from app.services.roundtable_interceptor import RoundtableInterceptor
    from app.core.database import run_v13_cognitive_migrations, run_v10_cognitive_migrations, get_standalone_db

    # 1. 确保表已创建（V10 的 sw_debates + V13 的 sw_agent_status/sw_debate_interventions）
    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    # 2. 创建一条测试辩论记录
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, ?)",
            (99996, "测试辩论主题", "in_progress"),
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 3. 执行禁言操作
    with patch(
        "app.services.roundtable_interceptor.proactive_system.broadcast_raw",
        new_callable=AsyncMock,
    ):
        result = await RoundtableInterceptor.author_intervene(
            debate_id=debate_id,
            intervention_type="silence",
            target_agent="PlotAgent",
            content="你的提案不合理，暂时禁言",
        )

    # 4. 断言禁言成功
    assert result["success"] is True, f"禁言失败: {result}"
    assert "禁言" in result["message"], f"消息应包含禁言: {result['message']}"

    print(f"✅ V13.2 禁言 Agent 测试通过: {result['message']}")


@pytest.mark.asyncio
async def test_v13_2_author_cannot_silence_chief():
    """
    验证 V13.2：总编辑享有豁免权，不可被禁言。
    """
    from app.services.roundtable_interceptor import RoundtableInterceptor
    from app.core.database import run_v13_cognitive_migrations, run_v10_cognitive_migrations, get_standalone_db

    # 1. 确保表已创建
    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    # 2. 创建测试辩论
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, ?)",
            (99995, "测试辩论", "in_progress"),
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 3. 尝试禁言总编辑
    with patch(
        "app.services.roundtable_interceptor.proactive_system.broadcast_raw",
        new_callable=AsyncMock,
    ):
        result = await RoundtableInterceptor.author_intervene(
            debate_id=debate_id,
            intervention_type="silence",
            target_agent="ChiefEditor",
            content="试图禁言总编辑",
        )

    # 4. 断言操作被拒绝
    assert result["success"] is False, "总编辑不应被禁言"
    assert "豁免" in result["error"] or "不可" in result["error"], (
        f"错误信息应提及豁免权: {result['error']}"
    )

    print(f"✅ V13.2 总编辑豁免权测试通过: {result['error']}")


@pytest.mark.asyncio
async def test_v13_2_get_debate_status():
    """
    验证 V13.2：获取辩论完整状态（含 Agent 状态、干预历史、消息列表）。
    """
    from app.services.roundtable_interceptor import RoundtableInterceptor
    from app.core.database import run_v13_cognitive_migrations, run_v10_cognitive_migrations, get_standalone_db

    # 1. 确保表已创建
    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    # 2. 创建测试辩论并添加消息
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, ?)",
            (99994, "状态测试辩论", "in_progress"),
        )
        await db.commit()
        debate_id = cursor.lastrowid

        # 添加一条辩论消息
        await db.execute(
            "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number) VALUES (?, ?, ?, ?, ?)",
            (debate_id, "PlotAgent", "#ff6b6b", "我建议主角在这一章突破", 1),
        )
        await db.commit()
    finally:
        await db.close()

    # 2. 获取辩论状态
    status = await RoundtableInterceptor.get_debate_status(debate_id)

    # 3. 断言状态结构完整
    assert status["success"] is True, "获取状态失败"
    assert status["debate"]["topic"] == "状态测试辩论"
    assert "PlotAgent" in status["agents"], "应包含 PlotAgent"
    assert status["agents"]["PlotAgent"]["status"] == "active", "初始状态应为 active"
    assert status["agents"]["PlotAgent"]["can_silence"] is True, "PlotAgent 应可被禁言"
    assert status["agents"]["ChiefEditor"]["can_silence"] is False, "ChiefEditor 应享有豁免权"
    assert len(status["messages"]) >= 1, "应至少有 1 条消息"

    print(f"✅ V13.2 辩论状态获取测试通过: {len(status['agents'])} 议员, {len(status['messages'])} 消息")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
