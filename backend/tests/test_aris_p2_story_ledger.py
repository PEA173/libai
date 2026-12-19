# -*- coding: utf-8 -*-
"""Aris P2 长篇故事状态账：别名/时点/知情隔离/伏笔到期/资源账/
写前违规/写后低高风险/retcon 下游失效/冲突优先级/三序时间账。"""
from __future__ import annotations

import pytest

from app.core import story_consistency as cons
from app.core import story_ledger as led

SCOPE = "novel:42"


@pytest.fixture()
def db(tmp_path):
    return tmp_path / "story.db"


@pytest.fixture()
def cast(db):
    hero = led.create_entity(SCOPE, type="character", name="林烬",
                             stable_attrs={"gender": "男"},
                             aliases=[{"alias": "烬哥", "kind": "title"},
                                      {"alias": "林小二", "kind": "former_name",
                                       "valid_from": 1, "valid_to": 50}],
                             db_path=db)
    rival = led.create_entity(SCOPE, type="character", name="沈霜", db_path=db)
    sword = led.create_entity(SCOPE, type="item", name="断岳剑", db_path=db)
    return hero, rival, sword


def test_alias_resolution_and_expiry(db, cast):
    hero, _, _ = cast
    assert led.resolve_alias(SCOPE, "林烬", db_path=db)["id"] == hero["id"]
    assert led.resolve_alias(SCOPE, "烬哥", chapter=300, db_path=db)["id"] == hero["id"]
    # 旧名过期后不再解析，避免改名后串人
    assert led.resolve_alias(SCOPE, "林小二", chapter=10, db_path=db)["id"] == hero["id"]
    assert led.resolve_alias(SCOPE, "林小二", chapter=300, db_path=db) is None
    assert led.resolve_alias(SCOPE, "查无此人", db_path=db) is None
    # 异作品不串账
    assert led.resolve_alias("novel:99", "林烬", db_path=db) is None


def test_state_at_no_future(db, cast):
    hero, _, _ = cast
    led.add_fact(SCOPE, hero["id"], "realm", "炼气", valid_from=1, db_path=db)
    led.add_fact(SCOPE, hero["id"], "realm", "筑基", valid_from=120, db_path=db)
    led.add_fact(SCOPE, hero["id"], "realm", "金丹", valid_from=600,
                 status="planned", source_kind="outline_plan", db_path=db)
    led.add_fact(SCOPE, hero["id"], "location", "青云山", valid_from=1, db_path=db)
    led.add_fact(SCOPE, hero["id"], "location", "北境", valid_from=300, db_path=db)
    early = led.state_at(SCOPE, hero["id"], 100, db_path=db)
    assert early["attributes"] == {"realm": "炼气", "location": "青云山"}
    mid = led.state_at(SCOPE, hero["id"], 300, db_path=db)
    assert mid["attributes"] == {"realm": "筑基", "location": "北境"}
    # planned 不进时点状态，除非显式要求
    late = led.state_at(SCOPE, hero["id"], 600, db_path=db)
    assert late["attributes"]["realm"] == "筑基"
    planned = led.state_at(SCOPE, hero["id"], 600, include_planned=True, db_path=db)
    assert planned["attributes"]["realm"] in ("筑基", "金丹")
    assert any(f["status"] == "planned" for f in planned["facts"])


def test_conflict_priority(db, cast):
    hero, _, _ = cast
    facts = [
        {"status": "confirmed", "stale": False, "author_locked": False,
         "source_kind": "model_inference", "valid_from": 10, "created_at": 3,
         "value": "推断值"},
        {"status": "confirmed", "stale": False, "author_locked": False,
         "source_kind": "confirmed_text", "valid_from": 5, "created_at": 2,
         "value": "正文值"},
        {"status": "confirmed", "stale": False, "author_locked": True,
         "source_kind": "author_locked", "valid_from": 1, "created_at": 1,
         "value": "锁定值"},
    ]
    assert led.resolve_conflict(facts)["value"] == "锁定值"
    assert led.resolve_conflict(facts[:2])["value"] == "正文值"


def test_knowledge_isolation(db, cast):
    hero, rival, _ = cast
    led.add_knowledge(SCOPE, topic="玉佩来历", truth="上古遗物",
                      knower=led.OBJECTIVE, learned_chapter=1, db_path=db)
    led.add_knowledge(SCOPE, topic="玉佩来历", knower=hero["id"],
                      learned_chapter=30, db_path=db)
    led.add_knowledge(SCOPE, topic="玉佩来历", knower=led.READER,
                      learned_chapter=80, db_path=db)
    led.add_knowledge(SCOPE, topic="幕后黑手", truth="沈霜之父",
                      knower=led.AUTHOR_SECRET, learned_chapter=1, db_path=db)
    # 配角从未获知；主角 30 章前也不知道；读者 80 章前不知道
    assert led.knowledge_for(SCOPE, rival["id"], 500, db_path=db) == []
    assert led.knowledge_for(SCOPE, hero["id"], 29, db_path=db) == []
    assert [k["topic"] for k in led.knowledge_for(SCOPE, hero["id"], 30, db_path=db)] == ["玉佩来历"]
    assert led.knowledge_for(SCOPE, led.READER, 79, db_path=db) == []
    book = led.knowledge_ledger(SCOPE, 100, protagonist_id=hero["id"], db_path=db)
    assert len(book["objective"]) == 1 and len(book["protagonist"]) == 1
    assert len(book["reader"]) == 1 and len(book["author_secret"]) == 1
    assert rival["id"] not in book["by_entity"]


def test_foreshadow_overdue(db, cast):
    fid = led.plant_foreshadow(SCOPE, title="断剑纹路", planted_chapter=5,
                               payoff_from=50, payoff_to=80, db_path=db)
    led.plant_foreshadow(SCOPE, title="已回收的", planted_chapter=5,
                         payoff_to=10, db_path=db)
    done = led.foreshadow_ledger(SCOPE, 20, db_path=db)[1]
    led.touch_foreshadow(SCOPE, done["id"], chapter=9, action="payoff", db_path=db)
    at70 = {f["title"]: f for f in led.foreshadow_ledger(SCOPE, 70, db_path=db)}
    assert at70["断剑纹路"]["due_soon"] and not at70["断剑纹路"]["overdue"]
    at100 = {f["title"]: f for f in led.foreshadow_ledger(SCOPE, 100, db_path=db)}
    assert at100["断剑纹路"]["overdue"]
    assert at100["断剑纹路"]["untouched_chapters"] == 95
    assert not at100["已回收的"]["overdue"]
    led.touch_foreshadow(SCOPE, fid, chapter=101, action="advance",
                         clue="纹路发光", db_path=db)
    after = led.foreshadow_ledger(SCOPE, 101, db_path=db)[0]
    assert after["status"] == "advanced" and after["clues"][0]["note"] == "纹路发光"


def test_resource_ledger(db, cast):
    hero, _, _ = cast
    led.add_resource(SCOPE, hero["id"], kind="money", label="灵石", amount=100,
                     unit="块", valid_from=1, db_path=db)
    led.add_resource(SCOPE, hero["id"], kind="money", label="灵石", amount=35,
                     unit="块", valid_from=40, db_path=db)
    led.add_resource(SCOPE, hero["id"], kind="lifespan", amount=80, unit="年",
                     valid_from=1, db_path=db)
    led.add_resource(SCOPE, hero["id"], kind="cooldown", label="禁术",
                     amount=3, unit="章", valid_from=40, valid_to=42, db_path=db)
    at10 = {(r["kind"], r["label"]): r["amount"]
            for r in led.resource_ledger(SCOPE, 10, entity_id=hero["id"], db_path=db)}
    assert at10 == {("money", "灵石"): 100, ("lifespan", ""): 80}
    at41 = {(r["kind"], r["label"]): r["amount"]
            for r in led.resource_ledger(SCOPE, 41, entity_id=hero["id"], db_path=db)}
    assert at41[("money", "灵石")] == 35 and at41[("cooldown", "禁术")] == 3
    at50 = {(r["kind"], r["label"]) for r in
            led.resource_ledger(SCOPE, 50, entity_id=hero["id"], db_path=db)}
    assert ("cooldown", "禁术") not in at50


def test_timeline_three_orders(db, cast):
    # 第 100 章写倒叙（故事时间早），写作序与章节序、故事时间序分开
    led.record_event(SCOPE, chapter=100, scene="回忆", story_time="十年前",
                     story_time_seq=1.0, db_path=db)
    led.record_event(SCOPE, chapter=1, scene="开篇", story_time_seq=10.0, db_path=db)
    led.record_event(SCOPE, chapter=2, scene="拜师", story_time_seq=11.0,
                     open_promises=["三年之约"], db_path=db)
    assert [e["chapter"] for e in led.timeline(SCOPE, order="chapter", db_path=db)] == [1, 2, 100]
    assert [e["chapter"] for e in led.timeline(SCOPE, order="story_time", db_path=db)] == [100, 1, 2]
    assert [e["chapter"] for e in led.timeline(SCOPE, order="write", db_path=db)] == [100, 1, 2]
    assert led.open_promises(SCOPE, db_path=db)[0]["promise"] == "三年之约"


def test_check_before_write_violations(db, cast):
    hero, rival, sword = cast
    led.add_fact(SCOPE, rival["id"], "alive", False, valid_from=200,
                 source_ref="chapter:200", db_path=db)
    led.add_fact(SCOPE, hero["id"], "location", "青云山", valid_from=1, db_path=db)
    led.add_fact(SCOPE, sword["id"], "owner", rival["id"], valid_from=10,
                 source_ref="chapter:10", db_path=db)
    led.add_knowledge(SCOPE, topic="玉佩来历", knower=hero["id"],
                      learned_chapter=30, db_path=db)
    led.plant_foreshadow(SCOPE, title="旧伏笔", planted_chapter=5,
                         payoff_to=50, db_path=db)
    result = cons.check_before_write(
        SCOPE, chapter=300, scene_location="北境",
        participants=[
            {"entity": "沈霜", "action": "出场说话"},          # 死人出场
            {"entity": "烬哥", "uses_item": "断岳剑",           # 别名解析+物品不在手
             "reveals_topic": "幕后黑手"},                      # 不知情说秘密+位置瞬移
        ], db_path=db)
    kinds = {v["kind"] for v in result["violations"]}
    assert {"dead_appearance", "item_not_owned", "knowledge_leak",
            "location_jump", "foreshadow_overdue"} <= kinds
    assert not result["ok"]
    # 回忆场景标 flashback 后死人出场不报；知情者说已知秘密不报
    ok = cons.check_before_write(
        SCOPE, chapter=300, scene_location="青云山",
        participants=[{"entity": "沈霜", "flashback": True},
                      {"entity": "林烬", "reveals_topic": "玉佩来历"}],
        db_path=db)
    assert ok["ok"] and ok["error_count"] == 0
    assert ok["warning_count"] == 1  # 伏笔到期仍提醒


def test_review_changes_low_auto_high_pending(db, cast):
    hero, rival, _ = cast
    led.add_fact(SCOPE, hero["id"], "realm", "炼气", valid_from=1, db_path=db)
    led.add_fact(SCOPE, rival["id"], "identity", "散修", valid_from=1,
                 source_kind="confirmed_text", source_ref="chapter:1", db_path=db)
    result = cons.review_changes(SCOPE, chapter=60, changes=[
        {"entity": "林烬", "attribute": "location", "value": "坊市"},       # 低风险
        {"entity": "林烬", "attribute": "mood", "value": "警惕"},           # 低风险
        {"entity": "沈霜", "attribute": "alive", "value": False},           # 高风险:死亡
        {"entity": "林烬", "attribute": "realm", "value": "元婴"},          # 高风险:跳级
        {"entity": "沈霜", "attribute": "identity", "value": "魔教圣女"},   # 高风险:身份
    ], db_path=db)
    assert result["applied_count"] == 2 and result["pending_count"] == 3
    state = led.state_at(SCOPE, hero["id"], 60, db_path=db)
    assert state["attributes"]["location"] == "坊市"
    assert state["attributes"]["realm"] == "炼气"  # 高风险未入账
    assert "alive" not in led.state_at(SCOPE, rival["id"], 60, db_path=db)["attributes"]
    pending = led.list_pending_changes(SCOPE, db_path=db)
    assert len(pending) == 3
    identity = next(p for p in pending if p["change"]["attribute"] == "identity")
    assert identity["conflict"]["current_from_chapter"] == 1
    assert identity["conflict"]["current_source"] == "chapter:1"
    # 确认死亡变更后才入账；拒绝跳级后账上不变
    death = next(p for p in pending if p["change"]["attribute"] == "alive")
    assert led.decide_pending_change(death["id"], approve=True, db_path=db)["ok"]
    assert led.state_at(SCOPE, rival["id"], 60, db_path=db)["attributes"]["alive"] is False
    jump = next(p for p in pending if p["change"]["attribute"] == "realm")
    assert led.decide_pending_change(jump["id"], approve=False, db_path=db)["ok"]
    assert led.state_at(SCOPE, hero["id"], 60, db_path=db)["attributes"]["realm"] == "炼气"
    assert len(led.list_pending_changes(SCOPE, db_path=db)) == 1


def test_retcon_downstream_stale(db, cast):
    hero, _, sword = cast
    base = led.add_fact(SCOPE, sword["id"], "origin", "凡铁", valid_from=1, db_path=db)
    mid = led.add_fact(SCOPE, sword["id"], "power", "削铁如泥", valid_from=10,
                       depends_on=[base], db_path=db)
    leaf = led.add_fact(SCOPE, hero["id"], "reputation", "剑客", valid_from=20,
                        depends_on=[mid], db_path=db)
    result = led.retcon_fact(SCOPE, base, "陨铁", chapter=400,
                             reason="设定修正", db_path=db)
    assert result["ok"] and set(result["stale_fact_ids"]) == {mid, leaf}
    facts = {f["id"]: f for f in led.facts_for(SCOPE, sword["id"], db_path=db)}
    assert facts[base]["status"] == "retconned"  # 历史不删
    assert facts[result["new_fact_id"]]["value"] == "陨铁"
    state = led.state_at(SCOPE, sword["id"], 30, db_path=db)
    assert state["attributes"] == {"origin": "陨铁"}  # stale 下游不带出
    assert led.overview(SCOPE, db_path=db)["stale_facts"] == 2


def test_event_applies_knowledge_and_foreshadow(db, cast):
    hero, _, _ = cast
    led.record_event(
        SCOPE, chapter=30, scene="祠堂", participants=[hero["id"]],
        knowledge_changes=[{"topic": "玉佩来历", "knower": hero["id"]}],
        foreshadow_ops=[{"action": "plant", "title": "祠堂暗格",
                         "payoff_to": 90}],
        state_changes=[{"entity_id": hero["id"], "attribute": "location",
                        "value": "祠堂"}],
        apply_state_changes=True, db_path=db)
    assert led.knowledge_for(SCOPE, hero["id"], 30, db_path=db)
    assert led.foreshadow_ledger(SCOPE, 30, db_path=db)[0]["title"] == "祠堂暗格"
    assert led.state_at(SCOPE, hero["id"], 30, db_path=db)["attributes"]["location"] == "祠堂"


def test_api_router_importable():
    from app.api.story_ledger import router

    paths = {r.path for r in router.routes}
    assert "/ai/story-ledger/entities" in paths
    assert "/ai/story-ledger/check-before-write" in paths
    assert "/ai/story-ledger/pending-changes/{pending_id}/decide" in paths
