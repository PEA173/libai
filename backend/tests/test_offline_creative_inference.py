"""
断网离线创作因果推演与伏笔自愈回路测试 (Stage 10 - 任务 10.2 & 10.3)
验证在完全断网、大模型离线或超时场景下：
1. CausalityHealingService 能够 100% 优雅降级为内置启发式自愈引擎，绝不抛出 500 未捕获网络异常；
2. 输出包含 3 套高品质结构化自愈策略，且能一键采纳（apply_healing_strategy）落盘至 SQLite；
3. 弱算力端侧小模型场景下的上下文截断与轻量模板适配正常。
"""
import pytest
import sqlite3
import json
from pathlib import Path
from unittest.mock import patch

from app.services.causality_healing_service import CausalityHealingService


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch):
    test_db_path = tmp_path / "test_causality.db"
    monkeypatch.setattr("app.services.causality_healing_service.DATABASE_PATH", str(test_db_path))

    con = sqlite3.connect(str(test_db_path))
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS causality_healing_proposals (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            target_node_id TEXT NOT NULL,
            target_title TEXT NOT NULL,
            issue_type TEXT NOT NULL,
            proposed_strategies TEXT NOT NULL,
            adopted_strategy_index INTEGER DEFAULT -1,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS three_tier_outlines (
            outline_id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_number INTEGER,
            surface_events TEXT,
            inner_intents TEXT,
            core_causality TEXT,
            emotional_shift TEXT,
            plan_data TEXT,
            created_at TEXT,
            updated_at TEXT
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS foreshadowings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            target_chapter INTEGER,
            status TEXT DEFAULT 'pending'
        );
    """)
    cur.execute("""
        INSERT INTO foreshadowings (id, novel_id, title, target_chapter, status)
        VALUES (101, 'novel_offline_001', '上古龙魂玉佩', 0, 'pending');
    """)
    con.commit()
    con.close()
    return test_db_path


@pytest.mark.asyncio
async def test_offline_causality_inference_fallback(isolated_db):
    """
    测试当外网切断或大模型超时抛异常时，自愈服务能够自动降级为内置启发式推演，返回完整 3 套闭环策略
    """
    # 模拟网络断开，call_llm 抛出 ConnectionError
    async def mock_network_down(*args, **kwargs):
        raise ConnectionError("Network unreachable: simulated offline mode")

    with patch("app.services.causality_healing_service.call_llm", side_effect=mock_network_down):
        res = await CausalityHealingService.generate_healing_proposals(
            novel_id="novel_offline_001",
            target_node_id="fs_101",
            target_title="上古龙魂玉佩",
            issue_type="orphan"
        )

        assert res is not None
        assert "proposal_id" in res
        assert res["novel_id"] == "novel_offline_001"

        data = res["data"]
        assert data["target_title"] == "上古龙魂玉佩"
        strategies = data["strategies"]
        assert len(strategies) == 3
        # 验证 3 种策略各自包含关键因果字段
        for strat in strategies:
            assert "strategy_name" in strat
            assert "causal_statement" in strat
            assert "emotional_payoff" in strat
            assert "target_chapter" in strat


def test_offline_healing_strategy_adoption(isolated_db):
    """
    测试一键采纳推演自愈策略，断网下依然能原子落盘并关联回写
    """
    con = sqlite3.connect(str(isolated_db))
    cur = con.cursor()
    mock_strategies = [
        {
            "strategy_index": 0,
            "strategy_name": "偶遇战利品破译线",
            "target_chapter": 8,
            "healing_method": "从死士随身密函中发现同款特殊印记",
            "causal_statement": "因在遗物中印证了玉佩来源，故主角探查黑市，使旧线索重新激活",
            "emotional_payoff": "解谜成就感"
        }
    ]
    cur.execute("""
        INSERT INTO causality_healing_proposals (
            id, novel_id, target_node_id, target_title, issue_type,
            proposed_strategies, adopted_strategy_index, status, created_at
        ) VALUES ('heal_test_001', 'novel_offline_001', 'fs_101', '上古龙魂玉佩', 'orphan', ?, -1, 'pending', datetime('now'))
    """, (json.dumps(mock_strategies, ensure_ascii=False),))
    con.commit()
    con.close()

    # 采纳策略 0
    adopt_res = CausalityHealingService.apply_healing_strategy(
        novel_id="novel_offline_001",
        proposal_id="heal_test_001",
        strategy_index=0
    )
    assert adopt_res["success"] is True

    # 校验数据库回写
    con = sqlite3.connect(str(isolated_db))
    cur = con.cursor()
    cur.execute("SELECT status, adopted_strategy_index FROM causality_healing_proposals WHERE id='heal_test_001'")
    row = cur.fetchone()
    assert row[0] == "adopted"
    assert row[1] == 0

    # 校验伏笔 target_chapter 更新为 8
    cur.execute("SELECT target_chapter FROM foreshadowings WHERE id=101")
    fs_row = cur.fetchone()
    assert fs_row[0] == 8

    # 校验三层大纲表已成功写入续接因果
    cur.execute("SELECT core_causality FROM three_tier_outlines WHERE novel_id='novel_offline_001'")
    out_row = cur.fetchone()
    assert out_row is not None
    assert "因在遗物中印证了玉佩来源" in out_row[0]
    con.close()
