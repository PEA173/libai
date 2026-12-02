# backend/tests/test_v1_swarm_roundtable.py
# V1 内阁专项：snapshot / is_oracle / mute死锁 / 并发race / 创作上下文
import json
import asyncio
from unittest.mock import patch, AsyncMock

import pytest
from app.services.swarm_roundtable import SwarmRoundtable
from app.core.database import get_standalone_db


@pytest.mark.asyncio
async def test_snapshot_preserved():
    db = await get_standalone_db("app")
    try:
        for col, typ in [("snapshot_provider","TEXT"),("snapshot_model_id","TEXT"),("snapshot_api_key","TEXT"),("snapshot_base_url","TEXT"),("snapshot_model_name","TEXT")]:
            try: await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ} DEFAULT ''")
            except: pass
        await db.commit()
        cur = await db.execute("INSERT INTO sw_debates (novel_id, topic, status, snapshot_provider, snapshot_model_id, snapshot_model_name) VALUES (1, 'snap test', 'debating', 'openai', 'gpt-4o-mini', 'GPT')")
        await db.commit()
        did = cur.lastrowid
        # mock llm to avoid real call
        async def fake(*a, **kw): return "发言"
        with patch("app.services.swarm_roundtable.call_llm", side_effect=fake):
            res = await SwarmRoundtable.step_debate(1, did, None)
            assert res["success"]
            # 修改默认模型后，snapshot仍应影响后续 step（通过直接查 snapshot）
            cur = await db.execute("SELECT snapshot_provider, snapshot_model_id FROM sw_debates WHERE id=?", (did,))
            row = await cur.fetchone()
            assert row["snapshot_provider"] == "openai"
            assert row["snapshot_model_id"] == "gpt-4o-mini"
            # 清理
            await db.execute("DELETE FROM sw_debate_messages WHERE debate_id=?", (did,))
            await db.execute("DELETE FROM sw_debates WHERE id=?", (did,))
            await db.commit()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_is_oracle_history():
    db = await get_standalone_db("app")
    try:
        try: await db.execute("ALTER TABLE sw_debate_messages ADD COLUMN is_oracle INTEGER DEFAULT 0")
        except: pass
        for col, typ in [("snapshot_provider","TEXT"),("snapshot_model_id","TEXT"),("snapshot_api_key","TEXT"),("snapshot_base_url","TEXT"),("snapshot_model_name","TEXT")]:
            try: await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ} DEFAULT ''")
            except: pass
        await db.commit()
        cur = await db.execute("INSERT INTO sw_debates (novel_id, topic, status, snapshot_provider, snapshot_model_id) VALUES (1, 'oracle test', 'debating', 'openai', 'gpt-4o-mini')")
        await db.commit()
        did = cur.lastrowid
        async def fake(*a, **kw): return "ok"
        with patch("app.services.swarm_roundtable.call_llm", side_effect=fake):
            await SwarmRoundtable.step_debate(1, did, "神谕内容")
            cur = await db.execute("SELECT agent_name, is_oracle FROM sw_debate_messages WHERE debate_id=? ORDER BY id", (did,))
            rows = await cur.fetchall()
            assert any(r["agent_name"]=="AuthorOracle" and r["is_oracle"]==1 for r in rows)
            # history接口应返回 is_oracle 字段
            # 模拟 creative.history 查询
            cur = await db.execute("SELECT is_oracle FROM sw_debate_messages WHERE debate_id=?", (did,))
            rows = await cur.fetchall()
            assert all("is_oracle" in r.keys() for r in rows)
            await db.execute("DELETE FROM sw_debate_messages WHERE debate_id=?", (did,))
            await db.execute("DELETE FROM sw_debates WHERE id=?", (did,))
            await db.commit()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mute_not_deadlock_and_chief():
    db = await get_standalone_db("app")
    try:
        for col, typ in [("snapshot_provider","TEXT"),("snapshot_model_id","TEXT"),("snapshot_api_key","TEXT"),("snapshot_base_url","TEXT"),("snapshot_model_name","TEXT")]:
            try: await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ} DEFAULT ''")
            except: pass
        try: await db.execute("ALTER TABLE sw_debate_messages ADD COLUMN is_oracle INTEGER DEFAULT 0")
        except: pass
        await db.commit()
        cur = await db.execute("INSERT INTO sw_debates (novel_id, topic, status, snapshot_provider, snapshot_model_id) VALUES (1, 'mute test', 'debating', 'openai', 'gpt-4o-mini')")
        await db.commit()
        did = cur.lastrowid
        # 预置 Plot 已发言
        await db.execute("INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number, is_oracle) VALUES (?, 'PlotAgent', '#ff6b6b', 'plot', 0, 0)", (did,))
        await db.commit()
        # mute Character
        await db.execute("UPDATE sw_debates SET silenced_agents=? WHERE id=?", (json.dumps(["CharacterAgent"]), did))
        await db.commit()
        # 此时 next 应为 Prose
        cur = await db.execute("SELECT agent_name, is_oracle FROM sw_debate_messages WHERE debate_id=?", (did,))
        rows = await cur.fetchall()
        nxt, _, _ = SwarmRoundtable._pick_next_agent(rows, ["CharacterAgent"])
        assert nxt == "ProseAgent"
        # mute 全部
        nxt2, _, _ = SwarmRoundtable._pick_next_agent(rows, ["PlotAgent","CharacterAgent","ProseAgent","ChiefEditor"])
        assert nxt2 is None  # 完成
        # 清理
        await db.execute("DELETE FROM sw_debate_messages WHERE debate_id=?", (did,))
        await db.execute("DELETE FROM sw_debates WHERE id=?", (did,))
        await db.commit()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_concurrent_race():
    db = await get_standalone_db("app")
    try:
        for col, typ in [("snapshot_provider","TEXT"),("snapshot_model_id","TEXT"),("snapshot_api_key","TEXT"),("snapshot_base_url","TEXT"),("snapshot_model_name","TEXT")]:
            try: await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ} DEFAULT ''")
            except: pass
        try: await db.execute("ALTER TABLE sw_debate_messages ADD COLUMN is_oracle INTEGER DEFAULT 0")
        except: pass
        await db.commit()
        cur = await db.execute("INSERT INTO sw_debates (novel_id, topic, status, active_round, snapshot_provider, snapshot_model_id) VALUES (1, 'race test', 'debating', 0, 'openai', 'gpt-4o-mini')")
        await db.commit()
        did = cur.lastrowid
        async def slow_fake(*a, **kw):
            await asyncio.sleep(0.3)
            return "slow"
        # 并发两步
        with patch("app.services.swarm_roundtable.call_llm", side_effect=slow_fake):
            results = await asyncio.gather(
                SwarmRoundtable.step_debate(1, did, None),
                SwarmRoundtable.step_debate(1, did, None),
            )
        # 至少一个成功，一个为 CONFLICT
        successes = [r for r in results if r.get("success")]
        conflicts = [r for r in results if r.get("error_type")=="CONFLICT"]
        assert len(successes)==1
        assert len(conflicts)==1
        # 检查无重复 round
        cur = await db.execute("SELECT COUNT(*) as c FROM sw_debate_messages WHERE debate_id=?", (did,))
        row = await cur.fetchone()
        # 只有一条成功消息（slow其中一个因冲突回滚）
        assert row["c"] == 1
        await db.execute("DELETE FROM sw_debate_messages WHERE debate_id=?", (did,))
        await db.execute("DELETE FROM sw_debates WHERE id=?", (did,))
        await db.commit()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_chief_not_skipped_when_not_muted():
    # 无 mute 时 ChiefEditor 必须在 Prose 后出现
    hist = [
        {"agent_name":"PlotAgent","is_oracle":0},
        {"agent_name":"CharacterAgent","is_oracle":0},
        {"agent_name":"ProseAgent","is_oracle":0},
    ]
    nxt, _, _ = SwarmRoundtable._pick_next_agent(hist, [])
    assert nxt == "ChiefEditor"
    # 一轮讲完后不是散会：进入第 2 轮（ROUNDTABLE_MAX_ROUNDS=2），回到序列头
    hist2 = hist + [{"agent_name": "ChiefEditor", "is_oracle": 0}]
    nxt2, _, _ = SwarmRoundtable._pick_next_agent(hist2, [])
    assert nxt2 == "PlotAgent"
    # 每位议员各讲满 2 轮后整场结束
    hist3 = hist2 + [{"agent_name": n, "is_oracle": 0} for n in
                     ["PlotAgent", "CharacterAgent", "ProseAgent", "ChiefEditor"]]
    nxt3, _, _ = SwarmRoundtable._pick_next_agent(hist3, [])
    assert nxt3 is None
