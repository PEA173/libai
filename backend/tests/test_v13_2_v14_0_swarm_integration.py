# backend/tests/test_v13_2_v14_0_swarm_integration.py
"""
V13.2 + V14.0 全栈集成测试套件

验证两大核心特性：
1. V13.2 单步辩论 + 天神神谕 + 议员禁言（update_mute_status 别名兼容）
2. V14.0 多智能体协作共创引擎（SwarmCoDraftEngine）
3. V14.0 实时写作反馈引擎（ProactiveFeedbackEngine）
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
# V13.2 单步辩论 + 神谕注入 + 禁言测试
# ============================================================

@pytest.mark.asyncio
async def test_v13_2_step_debate_first_agent():
    """
    验证 V13.2：单步推进辩论，第一个议员 (PlotAgent) 发言。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 940000

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：主角是否应该重生")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    assert debate_id is not None

    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "作为剧情 Agent，我建议主角在第5章遭遇车祸重生。"
        result = await SwarmRoundtable.step_debate(test_novel_id, debate_id)

    assert result["success"] is True
    assert result["status"] == "debating"
    assert result["next_agent"] == "PlotAgent"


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

    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "遵命！按照神谕指示调整方案。"
        result = await SwarmRoundtable.step_debate(
            test_novel_id, debate_id,
            user_oracle="驳回！主角不能重生，改为穿越到异世界。"
        )

    assert result["success"] is True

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

    assert oracle_msg is not None
    assert oracle_msg["agent_name"] == "AuthorOracle"
    assert "驳回" in oracle_msg["content"]


@pytest.mark.asyncio
async def test_v13_2_update_mute_status_alias():
    """
    验证 V13.2：update_mute_status 作为 update_silenced_agents 的别名可正常调用。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 960000

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：禁言别名验证")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 通过 update_mute_status 别名调用
    result = await SwarmRoundtable.update_mute_status(debate_id, ["PlotAgent"])
    assert result["success"] is True

    # 验证写入数据库
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute("SELECT silenced_agents FROM sw_debates WHERE id = ?", (debate_id,))
        row = await cursor.fetchone()
        await cursor.close()
    finally:
        await db.close()

    silenced = json.loads(row["silenced_agents"])
    assert "PlotAgent" in silenced


@pytest.mark.asyncio
async def test_v13_2_agent_silencing_skips_muted():
    """
    验证 V13.2：被禁言的议员在单步推进时被跳过。
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import run_v10_cognitive_migrations, run_v13_cognitive_migrations, get_standalone_db

    await run_v10_cognitive_migrations()
    await run_v13_cognitive_migrations()

    test_novel_id = int(_time.time()) % 100000 + 970000

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "INSERT INTO sw_debates (novel_id, topic, status) VALUES (?, ?, 'debating')",
            (test_novel_id, "测试议题：禁言跳过验证")
        )
        await db.commit()
        debate_id = cursor.lastrowid
    finally:
        await db.close()

    # 禁言 PlotAgent
    await SwarmRoundtable.update_mute_status(debate_id, ["PlotAgent"])

    with patch("app.services.swarm_roundtable.call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "作为人设 Agent，我审查后认为方案可行。"
        step_result = await SwarmRoundtable.step_debate(test_novel_id, debate_id)

    assert step_result["success"] is True
    assert step_result["next_agent"] == "CharacterAgent", \
        f"PlotAgent 被禁言后应跳到 CharacterAgent，实际: {step_result.get('next_agent')}"


# ============================================================
# V14.0 多智能体协作共创引擎测试
# ============================================================

@pytest.mark.asyncio
async def test_v14_0_co_draft_pipeline():
    """
    验证 V14.0：SwarmCoDraftEngine 4 级 Agent 串行协作生成正文。
    """
    from app.services.swarm_co_draft import SwarmCoDraftEngine
    from app.core.database import get_standalone_db

    test_novel_id = int(_time.time()) % 100000 + 980000

    # 1. 创建测试小说
    db = await get_standalone_db("app")
    try:
        await db.execute(
            "INSERT OR IGNORE INTO novels (id, title) VALUES (?, ?)",
            (test_novel_id, "测试小说_V14")
        )
        await db.commit()
    finally:
        await db.close()

    # 2. Mock call_llm 返回 4 段不同的 Agent 输出
    call_count = [0]
    async def mock_call_llm(messages, **kwargs):
        call_count[0] += 1
        responses = [
            "【剧情骨架】第5章：主角遭遇追杀，利用机械陷阱脱身。张力峰值在第3幕。",
            "【人设约束】主角此时心率飙升，声纹沙哑，动机为保护同伴。",
            "雨水混着血迹滑过他的脸颊，机械齿轮在黑暗中发出不祥的咬合声...",
            "雨夜中，他猛然翻身滚入废墟的阴影。齿轮咬合的声响如同死神的低语..."
        ]
        return responses[min(call_count[0] - 1, len(responses) - 1)]

    with patch("app.services.swarm_co_draft.call_llm", side_effect=mock_call_llm):
        result = await SwarmCoDraftEngine.execute_co_draft(
            novel_id=test_novel_id,
            chapter_no=5,
            instruction="写一个男主角在雨夜遭遇追杀的场景"
        )

    assert result["success"] is True
    assert "draft_text" in result
    assert len(result["draft_text"]) > 0
    assert "plot_plan" in result
    assert "character_plan" in result
    assert call_count[0] == 4, f"应调用 4 次 LLM，实际: {call_count[0]}"

    # 3. 验证定稿已写入 -1 预览沙盒
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT * FROM pf_workspace_slots WHERE slot_id = '-1' AND novel_id = ?",
            (test_novel_id,)
        )
        slot = await cursor.fetchone()
        await cursor.close()
    finally:
        await db.close()

    assert slot is not None, "定稿应写入 pf_workspace_slots 的 -1 号槽位"
    assert slot["status"] == "preview"


@pytest.mark.asyncio
async def test_v14_0_co_draft_nonexistent_novel():
    """
    验证 V14.0：不存在的小说 ID 应返回错误。
    """
    from app.services.swarm_co_draft import SwarmCoDraftEngine

    result = await SwarmCoDraftEngine.execute_co_draft(
        novel_id=999999999,
        chapter_no=1,
        instruction="测试指令"
    )

    assert result["success"] is False
    assert "不存在" in result.get("error", "")


# ============================================================
# V14.0 实时写作反馈引擎测试
# ============================================================

@pytest.mark.asyncio
async def test_v14_0_feedback_analyze_normal_text():
    """
    验证 V14.0：正常文本（无异常）不应触发警报。
    """
    from app.services.proactive_feedback import ProactiveFeedbackEngine

    with patch("app.services.proactive_feedback.AnomaliesBroker") as mock_broker:
        # Mock 返回高评分（无异常）
        mock_broker.collect_all_anomalies = AsyncMock(return_value={
            "status": "OK",
            "score": 100,
            "total_anomalies": 0,
            "anomalies": []
        })

        result = await ProactiveFeedbackEngine.analyze_writing_state(
            novel_id=999999,
            text="这是一段非常精彩的正文内容，角色刻画深入，情节紧凑。"
        )

    assert result["success"] is True
    assert result["triggered_alert"] is False


@pytest.mark.asyncio
async def test_v14_0_feedback_analyze_triggers_alert():
    """
    验证 V14.0：低评分文本应触发 AGI 确定性跌落与 WebSocket 警报。
    """
    from app.services.proactive_feedback import ProactiveFeedbackEngine

    with patch("app.services.proactive_feedback.AnomaliesBroker") as mock_broker, \
         patch("app.services.proactive_feedback.proactive_system") as mock_proactive:

        # Mock 返回低评分（有异常）
        mock_broker.collect_all_anomalies = AsyncMock(return_value={
            "status": "ERROR",
            "score": 50,
            "total_anomalies": 3,
            "anomalies": [{"detail": "伏笔断裂：角色出场不一致"}]
        })
        mock_proactive.broadcast_raw = AsyncMock()

        result = await ProactiveFeedbackEngine.analyze_writing_state(
            novel_id=999999,
            text="这段正文存在严重的逻辑矛盾和角色出场不一致问题。"
        )

    assert result["success"] is True
    assert result["triggered_alert"] is True
    assert result["score"] < 70

    # 验证 WebSocket 广播被调用（警报 + UI 展开 + 路由随动 共 3 次）
    assert mock_proactive.broadcast_raw.call_count == 3
    broadcast_payload = mock_proactive.broadcast_raw.call_args_list[0][0][0]
    assert broadcast_payload["action"] == "assist_intention"
    assert "写作质量异常" in broadcast_payload["data"]["active_intention"]


@pytest.mark.asyncio
async def test_v14_0_feedback_analyze_short_text_skipped():
    """
    验证 V14.0：过短文本应被跳过，不触发分析。
    """
    from app.services.proactive_feedback import ProactiveFeedbackEngine

    result = await ProactiveFeedbackEngine.analyze_writing_state(
        novel_id=999999,
        text="短"
    )

    assert result["success"] is True
    assert result["triggered_alert"] is False
    assert result["score"] == 100
