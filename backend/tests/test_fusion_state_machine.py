# -*- coding: utf-8 -*-
"""熔炼四项修复单测（accept1 缺陷回归）：通读覆盖落库 / 候选抽块与
差异度 / 阶段状态机 / 提问卡幂等。"""
import json
import sqlite3

import pytest

from app.core import agent_cards, fusion_state
from app.core.fusion_quality import (
    _candidate_blocks,
    plan_fusion_stage1_retry,
    validate_fusion_stage1,
)


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE fusion_assets (id TEXT, session_id TEXT,"
        " source_work_title TEXT, title TEXT, source_ref TEXT, selected INTEGER)"
    )
    for i, title in enumerate(["甲书", "乙书"]):
        conn.execute(
            "INSERT INTO fusion_assets VALUES (?,?,?,?,?,1)",
            (f"a{i}", "fs1", title, title, "chapters:1-10"),
        )
    conn.commit()
    conn.close()
    return str(path)


def _read_result(title, chapters, has_more=False):
    return json.dumps({"tool": "read_fusion_source_chapter", "result": {
        "success": True, "data": {
            "book_title": title, "available_chapters": "1-10（共 10 章）",
            "chapters_returned": chapters, "has_more": has_more}}})


def test_zero_read_claim_not_covered(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼：《甲书》、《乙书》", db)
    missing = fusion_state.coverage_missing("fs1", db)
    assert len(missing) == 2


def test_coverage_accumulates_and_persists(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    fusion_state.record_read_result("fs1", _read_result("甲书", list(range(1, 6)), True), db)
    assert any("甲书" in m for m in fusion_state.coverage_missing("fs1", db))
    fusion_state.record_read_result("fs1", _read_result("甲书", list(range(6, 11))), db)
    fusion_state.record_read_result("fs1", _read_result("乙书", list(range(1, 11))), db)
    assert fusion_state.coverage_missing("fs1", db) == []
    # 重读落库状态（模拟后端重启）覆盖不丢
    assert fusion_state.load_state("fs1", db)["read_coverage"]["甲书"]["chapters"] == list(range(1, 11))


def test_failed_read_not_recorded(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    bad = json.dumps({"result": {"success": False, "data": {"error": "未找到参考书"}}})
    assert fusion_state.record_read_result("fs1", bad, db) is None
    assert len(fusion_state.coverage_missing("fs1", db)) == 2


def test_stage_machine_pick_not_regressed(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    st = fusion_state.apply_user_turn("fs1", "方向选词条随机，暗黑求生", db)
    assert st["stage"] == "candidates" and st["direction_answers"]
    st = fusion_state.apply_user_turn("fs1", "我挑候选 9，先抑后扬那个", db)
    assert st["stage"] == "expansion" and st["picked_no"] == 9
    # 重复短指令/追问不回退
    assert fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)["stage"] == "expansion"
    assert fusion_state.apply_user_turn("fs1", "候选清单再看看", db)["stage"] == "expansion"


def test_mark_asked_once(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    assert fusion_state.mark_asked("fs1", "direction", db) is True
    assert fusion_state.mark_asked("fs1", "direction", db) is False


CANDIDATES = "\n".join(
    f"**候选 {i}｜灵感类型：{'设定' if i % 2 else '情绪'}**\n"
    f"- 变量表：机制=机制{i}；欲望=欲望{i}；冲突=冲突{i}；回报=回报{i}；舞台=舞台{i}\n"
    f"- 主发动机：引擎{i}，源书基因：甲书，赛道标签：废土"
    for i in range(1, 12)
)


def test_candidate_blocks_actual_format():
    blocks = _candidate_blocks(CANDIDATES)
    assert len(blocks) == 11
    assert validate_fusion_stage1(CANDIDATES, "candidates") == []


def test_candidate_zero_blocks_not_short_circuited():
    issues = validate_fusion_stage1("候选凑不满 8 个，真差异不足，先这样。", "candidates")
    assert any("未识别到候选" in i for i in issues)


def test_candidate_kin_pairs_blocked():
    kin = "\n".join(
        f"**候选 {i}｜灵感类型：设定**\n"
        "- 变量表：机制=残骸合成；欲望=活下去；冲突=资源争夺；回报=价格信息差；舞台=垃圾场\n"
        "- 主发动机：合成，源书基因：甲书"
        for i in range(1, 10)
    )
    issues = validate_fusion_stage1(kin, "candidates")
    assert any("近亲" in i or "差异度" in i for i in issues)


def test_expansion_stage_relist_blocked():
    plan = plan_fusion_stage1_retry(CANDIDATES, asked_user=False,
                                    expected_stage="expansion")
    assert plan["stage"] == "expansion_incomplete"
    assert "重列" in "；".join(plan["issues"])


def test_expansion_missing_items_retry_not_relist():
    plan = plan_fusion_stage1_retry(
        "核心脑洞：拾荒合成。书名《废土词条》自评 94/100。简介：卖点齐全。",
        asked_user=False, expected_stage="expansion")
    assert plan["stage"] == "expansion_incomplete"
    assert "微试演" in plan["prompt"] and "不要重列候选" in plan["prompt"]


def test_question_card_idempotent(tmp_path):
    db = str(tmp_path / "cards.db")
    c1 = agent_cards.create_card("s1", "question", {"call_id": "q1", "questions": []}, db_path=db)
    c2 = agent_cards.create_card("s1", "question", {"call_id": "q1", "questions": []}, db_path=db)
    assert c1["card_id"] == c2["card_id"]
    agent_cards.resolve_by_payload_match("s1", "question", "call_id", "q1",
                                         {"answered": True}, db_path=db)
    found = agent_cards.find_card_by_payload("s1", "question", "call_id", "q1", db_path=db)
    assert found["status"] == "resolved"
    # 已答后重复建同 call_id 仍返回旧卡，不再弹新卡
    c3 = agent_cards.create_card("s1", "question", {"call_id": "q1", "questions": []}, db_path=db)
    assert c3["card_id"] == c1["card_id"] and c3["status"] == "resolved"
