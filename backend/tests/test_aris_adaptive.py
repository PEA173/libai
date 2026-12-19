# -*- coding: utf-8 -*-
"""Aris 自适应（2026-12-19）：种子迁移/场景判定/风格信号/自动生效撤销/档案自动填。"""
import json
import sqlite3

from app.core import author_profile as ap
from app.core import learning_candidates as lc
from app.core import learning_signals as ls
from app.core import persona_hexagon as hx


def test_legacy_seed_migrates_only_when_untouched(tmp_path):
    db = tmp_path / "app.db"
    hx.get_hexagon("global", db_path=db)
    old = json.dumps({"direct": 72, "proactive": 62, "detail": 68,
                      "warmth": 55, "humor": 38, "explore": 58})
    conn = sqlite3.connect(db)
    conn.execute("UPDATE persona_hexagon_state SET values_json=?, "
                 "baseline_json=?, version=1 WHERE scene='global'", (old, old))
    conn.execute("DELETE FROM persona_hexagon_versions WHERE version>1")
    conn.commit(); conn.close()
    st = hx.get_hexagon("global", db_path=db)
    assert st["values"] == {"direct": 80, "proactive": 70, "detail": 75,
                            "warmth": 60, "humor": 45, "explore": 75}
    assert st["locked"] == [] and st["paused"] is False
    # 手动调过后不再迁移覆盖
    hx.set_manual("global", {"direct": 50}, db_path=db)
    assert hx.get_hexagon("global", db_path=db)["values"]["direct"] == 50


def test_resolve_scene_single_source():
    assert hx.resolve_scene("novel:1", "/ranking") == "novel"
    assert hx.resolve_scene("project:2", "") == "incubation"
    assert hx.resolve_scene("fusion:3", "") == "incubation"
    assert hx.resolve_scene("global", "/ranking/insight") == "ranking"
    assert hx.resolve_scene("global", "/cover") == "cover"
    assert hx.resolve_scene("global", "/plugins") == "code"
    assert hx.resolve_scene("global", "/settings") == "global"


def test_style_only_instruction_moves_hexagon(tmp_path):
    db = tmp_path / "app.db"
    out = ls.feed_turn_signals("以后直接一点，太啰嗦了", session_id="s1", db_path=db)
    assert out and out[0]["hexagon_applied"].get("direct")
    assert hx.list_changes("global", db_path=db)


def test_auto_accept_undo_and_legacy_pending(tmp_path):
    db = tmp_path / "app.db"
    for i in range(3):
        r = lc.observe_signal(topic_key="偏好", statement="短篇优先",
                              signal_type="repeated_choice",
                              session_id=f"s{i}", db_path=db)
    assert r["candidate"]["status"] == "accepted"
    cid = r["candidate"]["id"]
    assert lc.reject_candidate(cid, db_path=db)["ok"]
    assert lc.get_candidate(cid, db_path=db)["status"] == "rejected"
    r = lc.observe_signal(topic_key="旧待确认", statement="冷色",
                          signal_type="repeated_choice", session_id="a",
                          db_path=db)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE learning_candidates SET status='pending', "
                 "occurrences=3 WHERE topic_key='旧待确认'")
    conn.commit(); conn.close()
    assert lc.auto_accept_pending(db_path=db) == 1


def test_author_profile_auto_fill_manual_lock(tmp_path):
    db = tmp_path / "app.db"
    ls.feed_turn_signals("我的笔名是梨白君，主要发番茄，我用Trae写",
                         session_id="s1", db_path=db)
    p = ap.get_profile(db_path=db)
    assert p["fields"]["pen_name"] == "梨白君"
    assert p["fields"]["target_platforms"] == ["番茄"]
    assert p["field_meta"]["pen_name"]["source"] == "chat"
    ap.update_profile({"pen_name": "手动名"}, db_path=db)
    ls.feed_turn_signals("我的笔名是新名字", session_id="s2", db_path=db)
    assert ap.get_profile(db_path=db)["fields"]["pen_name"] == "手动名"
    ap.update_profile({"pen_name": ""}, db_path=db)
    ls.feed_turn_signals("我的笔名是新名字", session_id="s3", db_path=db)
    assert ap.get_profile(db_path=db)["fields"]["pen_name"] == "新名字"
