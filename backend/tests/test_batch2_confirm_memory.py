"""批2确认链收敛+记忆真隔离单测。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from app.core import agent_cards as cards
from app.core import agent_tasks as tasks


def _db(tmp_path):
    return str(tmp_path / "t.db")


def test_card_dedupe_unique_call_and_tool_call(tmp_path):
    db = _db(tmp_path)
    a = cards.create_card("s1", "question", {"call_id": "c1", "questions": []}, db_path=db)
    b = cards.create_card("s1", "question", {"call_id": "c1", "questions": []}, db_path=db)
    assert a["card_id"] == b["card_id"]
    x = cards.create_card("s1", "confirm", {"tool": "t", "tool_call_id": "tc1"}, db_path=db)
    y = cards.create_card("s1", "confirm", {"tool": "t", "tool_call_id": "tc1"}, db_path=db)
    assert x["card_id"] == y["card_id"]
    conn = sqlite3.connect(db)
    idx = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name='idx_agent_cards_dedupe'").fetchone()
    assert idx and "UNIQUE" in idx[0].upper()
    assert conn.execute("SELECT COUNT(*) FROM agent_cards").fetchone()[0] == 2


def test_card_actions_idempotent_unique(tmp_path):
    db = _db(tmp_path)
    card = cards.create_card("s1", "choice", {"options": ["a", "b"]}, db_path=db)
    r1 = cards.act_on_card(card["card_id"], "a", idempotency_key="k1", db_path=db)
    r2 = cards.act_on_card(card["card_id"], "a", idempotency_key="k1", db_path=db)
    assert r1["ok"] and r2["ok"] and r2.get("deduplicated")
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM agent_card_actions").fetchone()[0] == 1


def test_waiting_ttl_expires_and_cross_session_window(tmp_path):
    db = _db(tmp_path)
    tasks.set_waiting_user("s-old", "call-old", [{"id": "q"}], db_path=db)
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    conn = sqlite3.connect(db)
    conn.execute("UPDATE agent_tasks SET updated_at = ?", (old,))
    conn.commit(); conn.close()
    assert tasks.get_latest_waiting(db_path=db) is None
    snap = tasks.get_snapshot("s-old", db_path=db)
    assert snap["status"] == "cancelled" and snap["pending_question"] is None


def test_clear_waiting_verifies_call_id(tmp_path):
    db = _db(tmp_path)
    tasks.set_waiting_user("s1", "call-new", [{"id": "q"}], db_path=db)
    out = tasks.clear_waiting_user("s1", "call-old", db_path=db)
    assert out["status"] == "waiting_user"
    assert out["pending_question"]["call_id"] == "call-new"
    out = tasks.clear_waiting_user("s1", "call-new", db_path=db)
    assert out["status"] == "running" and out["pending_question"] is None


def test_unfinished_task_unique_index(tmp_path):
    db = _db(tmp_path)
    tasks.ensure_running_task("s1", db_path=db)
    tasks.ensure_running_task("s1", db_path=db)
    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT COUNT(*) FROM agent_tasks WHERE session_id='s1'").fetchone()[0] == 1
    assert conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='idx_agent_tasks_unfinished_unique'"
    ).fetchone()


def test_ticket_reuse_same_session_only_and_approve_renews():
    from app.core.ai_write_permission import WriteTicketRegistry

    reg = WriteTicketRegistry()
    a = reg.open(tool="save_chapter_content", arguments={"x": 1}, session_id="s1")
    b = reg.open(tool="save_chapter_content", arguments={"x": 1}, session_id="s2")
    c = reg.open(tool="save_chapter_content", arguments={"x": 1}, session_id="s1")
    assert a.ticket_id != b.ticket_id and c.ticket_id == a.ticket_id
    a.expires_at = a.created_at + 10
    approved, err = reg.approve(a.ticket_id)
    assert not err and approved.expires_at > a.created_at + 60
    claimed = reg.claim("save_chapter_content", {"x": 1}, session_id="s1")
    assert claimed is not None and claimed.ticket_id == a.ticket_id


def test_answer_fake_success_blocked(monkeypatch, tmp_path):
    """过期/不存在的提问 answer 报 false；pending 才写内核。"""
    from app.api import ai as ai_api
    from app.core import agent_cards as ac
    from app.core import agent_tasks as at
    from app.core import dsh_bridge

    db = _db(tmp_path)
    # 把 cards/tasks 指向临时库
    monkeypatch.setattr(ac, "_connect", lambda db_path=None: _conn(db, ac))
    monkeypatch.setattr(at, "_connect", lambda db_path=None: _conn(db, at))
    calls = []

    async def fake_answer(sid, call_id, answers):
        calls.append((sid, call_id))
        return True

    monkeypatch.setattr(dsh_bridge, "answer_active_question", fake_answer)

    # 不存在的 call：不写内核、报 false
    out = asyncio.run(ai_api.ai_chat_answer(
        {"session_id": "s1", "call_id": "nope", "answers": []}))
    assert out["data"]["answered"] is False and calls == []

    # pending 提问：写内核、报 true；重复答幂等
    at.set_waiting_user("s1", "c1", [{"id": "q"}], db_path=db)
    ac.create_card("s1", "question", {"call_id": "c1", "questions": []}, db_path=db)
    out = asyncio.run(ai_api.ai_chat_answer(
        {"session_id": "s1", "call_id": "c1",
         "answers": [{"id": "q", "selected": ["a"]}]}))
    assert out["data"]["answered"] is True and len(calls) == 1
    out = asyncio.run(ai_api.ai_chat_answer(
        {"session_id": "s1", "call_id": "c1",
         "answers": [{"id": "q", "selected": ["a"]}]}))
    assert out["data"]["answered"] is True and out["data"].get("idempotent")
    assert len(calls) == 1


def _conn(db, module):
    conn = sqlite3.connect(db, timeout=30.0)
    conn.row_factory = sqlite3.Row
    module.ensure_tables(conn)
    return conn


def test_episodic_tools_carry_scope(monkeypatch, tmp_path):
    from app.core import episodic_memory as em
    from app.core.memory_scope import reset_current_scope, set_current_scope

    mem = em.EpisodicMemory(base_dir=str(tmp_path))
    monkeypatch.setattr(em, "_episodic_memory", mem)
    em.initialize_episodic_memory_tools()
    from app.core.agent_tool_registry import AgentToolRegistry

    async def run():
        # 无上下文 record 拒绝，不写 global
        out = await AgentToolRegistry.execute_tool(
            "episodic_record", {"role": "user", "content": "重要决定：主角叫阿梨"})
        assert out["success"] is False
        token = set_current_scope("novel:42")
        try:
            out = await AgentToolRegistry.execute_tool(
                "episodic_record",
                {"role": "user", "content": "重要决定：主角叫阿梨，记住这个设定"})
            assert out["success"] is True and out["scope_key"] == "novel:42"
            hits = await AgentToolRegistry.execute_tool(
                "episodic_recall", {"query": "阿梨"})
            hits = hits.get("data") if isinstance(hits, dict) else hits
            assert any(h["scope_key"] == "novel:42" for h in hits), hits
        finally:
            reset_current_scope(token)
        # global 召回看不到 novel 分区
        hits = await AgentToolRegistry.execute_tool(
            "episodic_recall", {"query": "阿梨"})
        hits = hits.get("data") if isinstance(hits, dict) else hits
        assert not any(h["scope_key"] == "novel:42" for h in hits)

    asyncio.run(run())


def test_manifest_removable_truth_and_fusion_item():
    from app.api.ai import _context_manifest_items

    items = _context_manifest_items(
        msgs=[{"role": "system", "content": "sys"},
              {"role": "user", "content": "hi"}],
        mem_block="记忆块",
        mem_recall={"injected": 1, "lexical": 1, "explicit": 0, "ids": ["e1"],
                    "context_items": [
                        {"id": "global_capsule", "label": "胶囊", "kind": "auto",
                         "chars": 10, "removable": True},
                        {"id": "persona", "label": "人设", "kind": "always",
                         "chars": 10, "removable": True},
                    ]},
        fusion_block="熔炼组装块" * 100,
        fusion_info={"books": 5, "digests": 3, "skill_id": "sk",
                     "cognition_chars": 123},
        contracts_manifest=[
            {"file": "identity.md", "chars": 100, "removable": False},
            {"file": "domain/wangwen-cognition.md·熔炼裁剪版", "chars": 123,
             "removable": True},
        ],
        ref_kb_block="参考", ref_kb_titles=["书A"], task_summary="任务",
    )
    by_id = {i["id"]: i for i in items}
    assert by_id["fusion_context"]["chars"] == 500
    assert by_id["fusion_context"]["removable"] is False
    assert by_id["contracts"]["chars"] == 100  # 裁剪版不重复计
    assert by_id["global_capsule"]["removable"] is True
    assert by_id["persona"]["removable"] is False
    assert by_id["reference_kb"]["removable"] is False
    assert by_id["agent_task"]["removable"] is False
    assert by_id["system"]["removable"] is False


def test_approvals_channel_deleted():
    from app.api import agent as agent_api

    paths = {getattr(r, "path", "") for r in agent_api.agent_router.routes}
    assert not any("/agent/approvals" in p for p in paths), paths
