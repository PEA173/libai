# -*- coding: utf-8 -*-
"""复排查 Aris 防走死：列表移除/来源分档/自动生效过期/晋升真生效/暂停全挡。"""
import sqlite3
import time

from app.core import author_profile as ap
from app.core import context_compiler as cc
from app.core import curated_memory as cm
from app.core import learning_candidates as lc
from app.core import learning_signals as ls
from app.core import persona_hexagon as hx


def test_platform_replace_and_tool_removal_and_hypothetical(tmp_path):
    db = tmp_path / "app.db"
    ls.feed_turn_signals("主要发番茄，我用Trae写", session_id="s1", db_path=db)
    ls.feed_turn_signals("不发番茄了，改发起点", session_id="s2", db_path=db)
    p = ap.get_profile(db_path=db)
    assert p["fields"]["target_platforms"] == ["起点"]
    assert p["field_meta"]["target_platforms"]["items"]["起点"]["source"] == "chat"
    ls.feed_turn_signals("不用Trae了", session_id="s3", db_path=db)
    assert ap.get_profile(db_path=db)["fields"]["tools"] == []
    ls.feed_turn_signals("如果我发在七猫会怎样", session_id="s4", db_path=db)
    assert ap.get_profile(db_path=db)["fields"]["target_platforms"] == ["起点"]


def test_export_source_labels_and_context_injection(tmp_path):
    db = tmp_path / "app.db"
    ap.update_profile({"pen_name": "手动名"}, db_path=db)
    ap.auto_fill({"target_platforms": ["番茄"]}, source="chat", db_path=db)
    md = ap.export_markdown(db_path=db)
    assert "作者主动填写/确认" not in md
    assert "手动名（作者填写）" in md
    assert "番茄（对话明确陈述自动记入）" in md
    block, items, _ = cc.compile_memory_context(scope_key="global", db_path=str(db))
    assert "手动名" in block
    assert any(i["id"] == "author_profile" for i in items)


def test_auto_accept_source_expiry_and_reject_registry(tmp_path):
    db = tmp_path / "app.db"
    for i in range(3):
        r = lc.observe_signal(topic_key="偏好", statement="短篇优先",
                              signal_type="repeated_choice",
                              session_id=f"s{i}", db_path=db)
    cand = r["candidate"]
    assert cand["status"] == "accepted" and cand["expires_at"]
    assert cand["confidence"] < 1.0
    entries = cm.recall_active(db_path=db)
    assert entries and entries[0]["source"] == "learned"
    assert "[自动学到]" in cm.build_injection_block(entries)
    # 到期转观察并撤策展
    out = lc.expire_candidates(now=time.time() + 181 * 86400, db_path=db)
    assert out["accepted_expired"] == 1
    assert lc.get_candidate(cand["id"], db_path=db)["status"] == "observing"
    assert cm.recall_active(db_path=db) == []
    conn = sqlite3.connect(db)
    st = conn.execute("SELECT status FROM memory_registry WHERE source_ref=?",
                      (cand["id"],)).fetchone()[0]
    conn.close()
    assert st == "candidate"


def test_promotion_applies_and_needs_review(tmp_path):
    db = tmp_path / "app.db"
    r = lc.observe_signal(topic_key="冷色", statement="封面冷色",
                          signal_type="explicit", scope_key="novel:1",
                          session_id="s1", db_path=db)
    out = lc.request_promotion(r["candidate"]["id"], author_confirmed=True,
                               db_path=db)
    assert out["ok"] and out["promotion"]["accepted_ref"]
    assert any(e["key"] == "冷色" and e["scope_key"] == "global"
               for e in cm.recall_active(db_path=db))
    conn = sqlite3.connect(db)
    conn.execute("UPDATE learning_candidates SET last_verified_at=? "
                 "WHERE status='accepted'", (time.time() - 200 * 86400,))
    conn.commit(); conn.close()
    listed = lc.list_candidates(status="accepted", db_path=db)
    assert listed and listed[0]["needs_review"] is True


def test_paused_blocks_explicit_style(tmp_path):
    db = tmp_path / "app.db"
    hx.set_paused("global", True, db_path=db)
    before = hx.get_hexagon("global", db_path=db)["values"]["direct"]
    ls.feed_turn_signals("以后直接一点", session_id="s1", db_path=db)
    assert hx.get_hexagon("global", db_path=db)["values"]["direct"] == before
