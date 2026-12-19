# -*- coding: utf-8 -*-
"""Aris P1 · 六边形人设 / 作者档案 / 待确认学习 / Persona Compiler 测试。

验收口径（方案 P1）：一次推断不生效；三次独立重复进待确认；纠正立即
supersede；无跳帧（单次≤1.2、单日≤3）；锁定不动；回滚恢复旧版本；
场景隔离；敏感类别拒绝自动学习；编译输出含行为约束。
"""
import pytest

from app.core import author_profile as ap
from app.core import learning_candidates as lc
from app.core import persona_compiler as pc
from app.core import persona_hexagon as hx

DAY = 86400.0
T0 = 1_800_000_000.0


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "persona.db")


def test_single_signal_capped_at_1_2(db):
    before = hx.get_hexagon("global", db_path=db)["values"]["direct"]
    r = hx.apply_signal("global", {"direct": 50}, evidence="别绕弯",
                        now=T0, db_path=db)
    assert r["applied"]["direct"] == pytest.approx(1.2)
    assert r["state"]["values"]["direct"] == pytest.approx(before + 1.2)


def test_daily_cap_3_points(db):
    for i in range(5):
        r = hx.apply_signal("global", {"warmth": 1.2}, evidence=f"信号{i}",
                            now=T0 + i * 60, db_path=db)
    base = hx.DEFAULT_BASELINE["global"]["warmth"]
    assert r["state"]["values"]["warmth"] == pytest.approx(base + 3.0)
    assert r["applied"] == {}
    r2 = hx.apply_signal("global", {"warmth": 1.2}, now=T0 + DAY, db_path=db)
    assert r2["applied"]["warmth"] == pytest.approx(1.2)


def test_locked_dimension_never_moves(db):
    hx.set_locked("global", "humor", True, now=T0, db_path=db)
    before = hx.get_hexagon("global", db_path=db)["values"]["humor"]
    r = hx.apply_signal("global", {"humor": 1.2, "direct": 1.0},
                        now=T0, db_path=db)
    assert r["skipped"]["humor"] == "locked"
    assert r["state"]["values"]["humor"] == before
    assert r["applied"]["direct"] == pytest.approx(1.0)


def test_reverse_signal_cancels_momentum_first(db):
    hx.apply_signal("global", {"explore": 1.2}, now=T0, db_path=db)
    mid = hx.get_hexagon("global", db_path=db)["values"]["explore"]
    r = hx.apply_signal("global", {"explore": -1.2}, now=T0 + 60, db_path=db)
    assert r["applied"] == {}
    assert r["state"]["values"]["explore"] == mid


def test_explicit_target_steps_toward(db):
    base = hx.get_hexagon("code", db_path=db)["values"]["direct"]
    r = hx.apply_signal("code", targets={"direct": base + 10},
                        source="explicit", evidence="以后更直接些",
                        now=T0, db_path=db)
    assert r["applied"]["direct"] == pytest.approx(1.2)
    assert r["state"]["targets"]["direct"] == pytest.approx(base + 10)
    r2 = hx.advance_targets("code", now=T0 + DAY, db_path=db)
    assert r2["applied"]["direct"] == pytest.approx(1.2)


def test_manual_set_direct_and_updates_baseline(db):
    r = hx.set_manual("ranking", {"direct": 95}, now=T0, db_path=db)
    assert r["state"]["values"]["direct"] == 95
    assert r["state"]["baseline"]["direct"] == 95


def test_scene_isolation(db):
    hx.apply_signal("novel", {"humor": 1.2}, now=T0, db_path=db)
    hx.set_manual("code", {"humor": 10}, now=T0, db_path=db)
    assert hx.get_hexagon("global", db_path=db)["values"]["humor"] == \
        hx.DEFAULT_BASELINE["global"]["humor"]
    assert hx.get_hexagon("code", db_path=db)["values"]["humor"] == 10
    assert hx.get_hexagon("novel", db_path=db)["values"]["humor"] == \
        pytest.approx(hx.DEFAULT_BASELINE["novel"]["humor"] + 1.2)


def test_rollback_restores_version(db):
    v1 = hx.get_hexagon("global", db_path=db)
    hx.set_manual("global", {"direct": 30, "warmth": 90}, now=T0, db_path=db)
    assert hx.get_hexagon("global", db_path=db)["values"]["direct"] == 30
    r = hx.rollback("global", v1["version"], now=T0 + 60, db_path=db)
    assert r["ok"] is True
    assert r["state"]["values"] == v1["values"]
    assert r["state"]["version"] > v1["version"]
    versions = hx.list_versions("global", db_path=db)
    assert len(versions) >= 3
    assert hx.rollback("global", 9999, db_path=db)["ok"] is False


def test_change_log_has_evidence_and_model(db):
    hx.apply_signal("global", {"detail": 1.0}, evidence="作者纠正：给行号",
                    source="correction", source_model="model-x",
                    now=T0, db_path=db)
    changes = hx.list_changes("global", dimension="detail", db_path=db)
    assert changes and changes[0]["evidence"] == "作者纠正：给行号"
    assert changes[0]["source_model"] == "model-x"
    assert changes[0]["new_value"] > changes[0]["old_value"]


def test_decay_toward_baseline_after_idle(db):
    hx.apply_signal("global", {"direct": 1.2}, now=T0, db_path=db)
    moved = hx.get_hexagon("global", db_path=db)["values"]["direct"]
    r = hx.decay_toward_baseline("global", now=T0 + 3 * DAY, db_path=db)
    assert r["applied"] == {}
    r = hx.decay_toward_baseline("global", now=T0 + 40 * DAY, db_path=db)
    assert r["applied"]["direct"] < 0
    assert abs(r["applied"]["direct"]) <= hx.DECAY_MAX_PER_CALL
    assert r["state"]["values"]["direct"] < moved


def test_paused_blocks_auto_signal(db):
    hx.set_paused("global", True, db_path=db)
    r = hx.apply_signal("global", {"direct": 1.0}, now=T0, db_path=db)
    assert r["applied"] == {}
    assert r["skipped"]["direct"] == "paused"


def test_author_profile_versioned_and_markdown(db):
    p = ap.update_profile(
        {"display_name": "作者", "taboos": ["不要讨好", "正文不自动进模型"],
         "work_style": ["先报体量等点头"]},
        now=T0, db_path=db)
    assert p["version"] == 2
    assert p["fields"]["taboos"] == ["不要讨好", "正文不自动进模型"]
    md = ap.export_markdown(p)
    assert "【作者档案】" in md and "不要讨好" in md and "先报体量等点头" in md
    p2 = ap.update_profile({"language": "中文"}, now=T0 + 60, db_path=db)
    assert p2["fields"]["display_name"] == "作者"
    r = ap.rollback_profile(2, now=T0 + 120, db_path=db)
    assert r["ok"] and r["profile"]["fields"]["language"] == ""


def test_single_inference_not_effective_and_expires(db):
    r = lc.observe_signal(topic_key="汇报密度", statement="作者喜欢短汇报",
                          signal_type="inference", session_id="s1",
                          now=T0, db_path=db)
    assert r["action"] == "observing"
    assert r["candidate"]["status"] == "observing"
    out = lc.expire_candidates(now=T0 + 31 * DAY, db_path=db)
    assert out["expired"] == 1
    assert lc.get_candidate(r["candidate"]["id"], db_path=db)["status"] == "expired"


def test_three_independent_repeats_auto_accept(db):
    for i in range(3):
        r = lc.observe_signal(topic_key="候选制", statement="先列候选再拍板",
                              signal_type="repeated_choice",
                              session_id=f"s{i}", evidence=f"第{i}次选择",
                              now=T0 + i * DAY, db_path=db)
    # 自适应：证据够自动生效，不再等点头
    assert r["candidate"]["status"] == "accepted"
    assert r["candidate"]["occurrences"] == 3
    assert len(r["candidate"]["evidence"]) == 3
    lc.observe_signal(topic_key="另一偏好", statement="x",
                      signal_type="repeated_choice", session_id="same",
                      now=T0, db_path=db)
    r3 = lc.observe_signal(topic_key="另一偏好", statement="x",
                           signal_type="repeated_choice", session_id="same",
                           now=T0 + 60, db_path=db)
    assert r3["candidate"]["occurrences"] == 1
    assert r3["candidate"]["status"] == "observing"


def test_explicit_remember_accepted_immediately(db):
    r = lc.observe_signal(topic_key="称呼", statement="叫我洹哥",
                          signal_type="explicit", evidence="记住：叫我洹哥",
                          now=T0, db_path=db)
    assert r["action"] == "accepted"
    assert r["candidate"]["status"] == "accepted"
    assert r["candidate"]["accepted_ref"]


def test_correction_supersedes_old(db):
    lc.observe_signal(topic_key="汇报方式", statement="每天汇报一次",
                      signal_type="explicit", now=T0, db_path=db)
    r = lc.observe_signal(topic_key="汇报方式", statement="每两天汇报一次",
                          signal_type="correction", evidence="纠正：改成每两天",
                          now=T0 + DAY, db_path=db)
    assert r["action"] == "superseded_and_accepted"
    old = [c for c in lc.list_candidates(db_path=db)
           if c["statement"] == "每天汇报一次"]
    assert old and old[0]["status"] == "superseded"


def test_sensitive_category_rejected_for_auto_learning(db):
    r = lc.observe_signal(topic_key="健康", statement="作者有某种疾病在用药",
                          signal_type="inference", category="health",
                          session_id="s1", now=T0, db_path=db)
    assert r["action"] == "rejected_sensitive"
    assert "疾病" not in r["candidate"]["statement"]
    r2 = lc.observe_signal(topic_key="财务", statement="作者收入很高",
                           signal_type="repeated_choice", session_id="s1",
                           now=T0, db_path=db)
    assert r2["action"] == "rejected_sensitive"


def test_auto_accept_and_undo(db):
    for i in range(3):
        r = lc.observe_signal(topic_key="封面风格", statement="冷色水墨",
                              signal_type="repeated_choice",
                              session_id=f"s{i}", now=T0 + i * DAY, db_path=db)
    cid = r["candidate"]["id"]
    out = lc.accept_candidate(cid, now=T0 + 4 * DAY, db_path=db)
    assert out["ok"] and out["candidate"]["status"] == "accepted"
    r2 = lc.observe_signal(topic_key="标题风格", statement="短标题",
                           signal_type="inference", session_id="s9",
                           now=T0, db_path=db)
    out2 = lc.reject_candidate(r2["candidate"]["id"], now=T0, db_path=db)
    assert out2["ok"] and out2["candidate"]["status"] == "rejected"


def test_project_promotion_needs_cross_project_or_confirm(db):
    r = lc.observe_signal(topic_key="开篇", statement="开篇先给冲突",
                          signal_type="repeated_choice", scope_key="novel:1",
                          session_id="s1", now=T0, db_path=db)
    cid = r["candidate"]["id"]
    denied = lc.request_promotion(cid, now=T0, db_path=db)
    assert denied["ok"] is False
    r2 = lc.observe_signal(topic_key="开篇", statement="开篇先给冲突",
                           signal_type="repeated_choice", scope_key="novel:2",
                           session_id="s2", now=T0 + DAY, db_path=db)
    assert r2["action"] == "promotion_accepted"
    assert r2["promotion"]["scope_key"] == "global"
    assert r2["promotion"]["status"] == "accepted"


def test_compile_contains_constraints_and_examples(db):
    values = {"direct": 85, "proactive": 60, "detail": 80,
              "warmth": 50, "humor": 20, "explore": 55}
    out = pc.compile_persona(values, scene="code",
                             provider="x", model="strong-pro", db_path=db)
    assert "人设约束" in out["text"]
    assert "直接" in out["text"] and "正例" in out["text"] and "反例" in out["text"]
    assert "核心层" in out["text"]
    assert len(out["constraints"]) == 6


def test_weak_model_short_constraints_low_temperature(db):
    values = {d: 60 for d in hx.DIMENSIONS}
    weak = pc.compile_persona(values, provider="ollama", model="qwen-8b",
                              db_path=db)
    strong = pc.compile_persona(values, provider="x", model="opus-max",
                                db_path=db)
    assert weak["tier"] == "weak" and weak["temperature"] <= 0.2
    assert "正例" not in weak["text"]
    assert len(weak["text"]) < len(strong["text"])


def test_model_profile_upsert(db):
    p = pc.upsert_model_profile("prov", "m1", {"tier": "weak",
                                               "temperature": 0.1}, db_path=db)
    assert p["tier"] == "weak" and p["temperature"] == 0.1
    assert pc.get_model_profile("prov", "m1", db_path=db)["temperature"] == 0.1


def test_compile_for_scene_uses_hexagon_values(db):
    hx.set_manual("ranking", {"direct": 90}, now=T0, db_path=db)
    out = pc.compile_for_scene("ranking", provider="x", model="m", db_path=db)
    assert out["values"]["direct"] == 90
    assert "扫榜" in out["text"]


def test_check_output_flags_deviation():
    issues = pc.check_output(
        "您说得太对了！非常棒的问题！也许大概可能或许从某种角度看值得注意的是……",
        values={"direct": 90, "warmth": 40}, expect_report=True)
    types = {i["type"] for i in issues}
    assert "hedging" in types and "flattery" in types
    assert "missing_report" in types
    ok = pc.check_output("已修完，结果：3 处通过，下一步跑回归。",
                         values={"direct": 90}, expect_report=True)
    assert ok == []
    cross = pc.check_output("这本《别的书》的设定是……",
                            foreign_markers=["《别的书》"])
    assert cross and cross[0]["type"] == "cross_project"


def test_api_router_importable():
    from app.api.persona_center import router
    paths = {r.path for r in router.routes}
    assert "/ai/persona-center/hexagon" in paths
    assert "/ai/persona-center/candidates" in paths
    assert "/ai/persona-center/compile-preview" in paths
