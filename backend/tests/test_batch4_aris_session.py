# -*- coding: utf-8 -*-
"""批4：Aris 学习信号接线 / 巩固调度幂等 / 方向题卡面 / P1-3 会话真源。"""
import sqlite3

from app.core import learning_candidates as lc
from app.core import learning_signals as ls
from app.core import persona_hexagon as hx
from app.core import session_canonical as canon
from app.core.fusion_quality import (
    build_fusion_ask_prompt,
    direction_question_issues,
    plan_fusion_stage1_retry,
    validate_fusion_stage1,
)

DIRECTION = (
    "方向判断：可迁移基因 X；关键分歧 Y；读者承诺 想看的 a / 恐惧的 b；"
    "主角欲望与终点 Z；标签一致性自查通过。"
)
GOOD_QUESTIONS = [
    {"id": "q1", "question": "情绪 a/b：读者想看的 a 与恐惧的 b 哪个做主项？",
     "options": [{"label": "a 为主"}, {"label": "b 为主"}]},
    {"id": "q2", "question": "主角欲望终点：最终要得到什么？",
     "options": [{"label": "复仇"}, {"label": "自由"}]},
    {"id": "q3", "question": "标签取舍：主标签保留哪个？",
     "options": [{"label": "爽文"}, {"label": "智斗"}]},
]


def test_explicit_signal_accepted_and_hexagon_moves(tmp_path):
    db = tmp_path / "app.db"
    before = hx.get_hexagon("global", db_path=db)["values"]["direct"]
    out = ls.feed_turn_signals(
        "记住：以后汇报直接一点，少废话", session_id="s1",
        source_model="prov/model-x", db_path=db)
    assert out and out[0]["signal_type"] == "explicit"
    assert out[0]["action"] == "accepted"
    assert out[0]["hexagon_applied"].get("direct")
    after = hx.get_hexagon("global", db_path=db)["values"]["direct"]
    assert after > before and after - before <= 1.2
    cands = lc.list_candidates(status="accepted", db_path=db)
    assert cands and "prov/model-x" in str(cands[0]["evidence"])


def test_correction_supersedes(tmp_path):
    db = tmp_path / "app.db"
    ls.feed_turn_signals("记住：汇报直接一点", session_id="s1", db_path=db)
    out = ls.feed_turn_signals(
        "不对，改成委婉一点", session_id="s2", db_path=db)
    assert out[0]["signal_type"] == "correction"
    assert out[0]["action"] == "superseded_and_accepted"


def test_sensitive_rejected_no_hexagon(tmp_path):
    db = tmp_path / "app.db"
    before = hx.get_hexagon("global", db_path=db)["values"]
    out = ls.feed_turn_signals(
        "记住我的银行卡和收入，直接一点", session_id="s1", db_path=db)
    assert out[0]["action"] == "rejected_sensitive"
    assert out[0]["hexagon_applied"] == {}
    assert hx.get_hexagon("global", db_path=db)["values"] == before
    rejected = lc.list_candidates(status="rejected", db_path=db)
    assert rejected and "银行卡" not in rejected[0]["statement"]


def test_repeated_choice_three_sessions_auto_accept(tmp_path):
    db = tmp_path / "app.db"
    questions = [{"id": "q1", "question": "爽点重心选哪个？",
                  "options": [{"label": "打脸"}, {"label": "升级"}]}]
    answers = [{"id": "q1", "selected": ["打脸"]}]
    actions = []
    for sid in ("s1", "s2", "s3"):
        out = ls.feed_choice_signals(questions, answers, session_id=sid,
                                     source_model="m", db_path=db)
        actions.append(out[0]["action"])
    assert actions[:2] == ["observing", "observing"]
    assert actions[2] == "accepted_auto"
    # 同会话重复不算独立重复
    out = ls.feed_choice_signals(questions, answers, session_id="s3",
                                 db_path=db)
    assert out[0]["action"] == "accepted_auto"


def test_no_signal_for_plain_chat(tmp_path):
    assert ls.extract_turn_signals("帮我看看这一章") == []
    assert ls.feed_turn_signals("今天天气不错", db_path=tmp_path / "a.db") == []


def test_scheduler_idempotent(tmp_path):
    from app.core.scheduler import (
        _aris_daily_consolidation_sync,
        _aris_weekly_growth_sync,
    )

    db = tmp_path / "app.db"
    first = _aris_daily_consolidation_sync(db_path=db)
    second = _aris_daily_consolidation_sync(db_path=db)
    assert first["skipped"] is False and second["skipped"] is True
    w1 = _aris_weekly_growth_sync(db_path=db)
    w2 = _aris_weekly_growth_sync(db_path=db)
    assert w1["skipped"] is False and w2["skipped"] is True
    assert w1["period_label"] == w2["period_label"]


def test_direction_question_card_face():
    assert direction_question_issues(GOOD_QUESTIONS) == []
    bad = [{"id": "q1", "question": "金手指形态选哪个？",
            "options": [{"label": "系统"}, {"label": "词条"}]}]
    issues = direction_question_issues(bad)
    assert issues and "a/b" in issues[0] and "欲望终点" in issues[0]
    assert direction_question_issues(None) == []  # 旧调用兼容
    # 正文齐全但卡面没问 → 质检不过；卡面问全 → 过
    assert validate_fusion_stage1(DIRECTION, "direction", questions=bad)
    assert validate_fusion_stage1(DIRECTION, "direction",
                                  questions=GOOD_QUESTIONS) == []
    plan = plan_fusion_stage1_retry(DIRECTION, True, "direction",
                                    questions=bad)
    assert plan["stage"] == "direction_pending"
    assert "情绪 a/b" in plan["prompt"] and "标签取舍" in plan["prompt"]
    ask = build_fusion_ask_prompt("direction")
    assert "情绪 a/b" in ask and "欲望终点" in ask and "标签取舍" in ask


def _seed_legacy_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE chat_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT, novel_id TEXT, chapter_id TEXT, model TEXT,
            system_prompt TEXT, created_at TEXT, updated_at TEXT,
            session_key TEXT);
        CREATE TABLE chat_messages (id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL, role TEXT, content TEXT,
            model TEXT, tokens INTEGER, created_at TEXT,
            thread_id INTEGER, msg_key TEXT, meta TEXT);
        CREATE TABLE chat_threads (id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_key TEXT, range_key TEXT, scope TEXT, project_id TEXT,
            chapter_id TEXT, stage TEXT, title TEXT, title_locked INTEGER,
            legacy_session_id INTEGER, created_at TEXT, updated_at TEXT,
            archived INTEGER);
        INSERT INTO chat_sessions VALUES (1,'旧会话',NULL,NULL,'','','2026-01-01','2026-01-01','sess-1');
        INSERT INTO chat_sessions VALUES (2,'重复会话',NULL,NULL,'','','2026-01-01','2026-01-01','sess-1');
        INSERT INTO chat_messages (session_id,role,content,created_at)
            VALUES (1,'user','你好','2026-01-01'),(2,'assistant','重复行消息','2026-01-01');
        INSERT INTO chat_threads VALUES (7,'k','global|||','global','','','','线程会话',0,NULL,'2026-01-01','2026-01-01',0);
        INSERT INTO chat_messages (session_id,role,content,created_at,thread_id,msg_key)
            VALUES (0,'assistant','线程原生消息','2026-01-01',7,'global|||::m1');
        """)
    conn.commit()
    conn.close()


def test_migration_idempotent_two_runs(tmp_path):
    db = tmp_path / "app.db"
    _seed_legacy_db(db)
    backup = tmp_path / "backup.db"
    r1 = canon.migrate_single_source(db, backup_path=backup)
    assert backup.exists() and r1["merged_sessions"] == 1
    assert r1["thread_sessions_created"] == 1
    assert r1["thread_messages_rehomed"] == 1
    assert r1["orphan_messages"] == 0
    r2 = canon.migrate_single_source(db, backup_path=tmp_path / "b2.db")
    assert r2["merged_sessions"] == 0
    assert r2["thread_sessions_created"] == 0
    assert r2["thread_messages_rehomed"] == 0
    assert r2["sessions"] == r1["sessions"]
    assert r2["messages"] == r1["messages"] == 3


def test_sync_session_structured_meta_roundtrip(tmp_path):
    db = tmp_path / "app.db"
    session = {"id": "sess-x", "title": "熔炼", "scope": "incubation",
               "projectId": "p1", "createdAt": "2026-01-01",
               "updatedAt": "2026-01-02"}
    messages = [
        {"id": "m1", "role": "user", "content": "开始熔炼",
         "timestamp": "2026-01-01"},
        {"id": "m2", "role": "assistant", "content": "方向判断…",
         "timestamp": "2026-01-01", "status": "streaming",
         "thinking": "思考", "timeline": [{"kind": "tool", "label": "读源书"}],
         "toolCalls": [{"name": "read_fusion_source_chapter"}],
         "userQuestions": [{"id": "q1", "question": "情绪 a/b？"}]},
    ]
    r1 = canon.sync_session(session, messages, db_path=db)
    assert r1["inserted"] == 2
    # 流式快照演进为终稿：同行更新不重复
    messages[1] = {**messages[1], "content": "方向判断全文", "status": "done"}
    r2 = canon.sync_session(session, messages, db_path=db)
    assert r2["inserted"] == 0 and r2["updated"] == 2 and r2["total"] == 2
    listed = canon.list_canonical_sessions(db_path=db)
    assert listed[0]["id"] == "sess-x"
    msg = listed[0]["messages"][1]
    assert msg["content"] == "方向判断全文" and msg["status"] == "done"
    assert msg["timeline"] and msg["toolCalls"] and msg["userQuestions"]
    assert listed[0]["projectId"] == "p1"


def test_persist_turn_idempotent(tmp_path):
    db = tmp_path / "app.db"
    for _ in range(2):
        assert canon.persist_turn_sync(
            "sess-y", "问题", "回答", turn_key="req-1",
            meta={"status": "done"}, db_path=db)
    listed = canon.list_canonical_sessions(db_path=db)
    assert len(listed[0]["messages"]) == 2
