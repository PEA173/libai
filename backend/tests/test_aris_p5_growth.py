# -*- coding: utf-8 -*-
"""Aris P5：巩固补全与成长评估。

验收口径（方案 §P5）：巩固不新增无证据事实；补全假设不冒充事实；
回放集不串台、不忘禁忌、不改核心人设。指标缺数据明示 None。
"""
import time

import pytest

from app.core import curated_memory as cm
from app.core import growth_evaluation as growth
from app.core import memory_completion as comp
from app.core import memory_consolidation as cons
from app.core import memory_registry as reg


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "app.db")


def _reg(db, topic, excerpt, *, scope="global", status="active",
         source_type="curated_memory", source_ref=None, confirmed=False,
         confidence=0.9):
    return reg.register(
        kind="curated", scope_key=scope, topic_key=topic, title=topic,
        excerpt=excerpt, status=status, source_type=source_type,
        source_ref=source_ref or f"{topic}-{excerpt[:8]}-{time.time_ns()}",
        confidence=confidence, author_confirmed=confirmed, db_path=db)


def _status(db, entry_id):
    rows = [r for r in reg.list_records(limit=500, db_path=db)
            if r["id"] == entry_id]
    return rows[0]["status"] if rows else None


# ------------------------------------------------------------ 巩固
def test_consolidation_merges_duplicates_keeps_confirmed(db):
    keep = _reg(db, "工作方式", "改代码先报体量，等作者点头再动手", confirmed=True)
    dup = _reg(db, "工作方式", "改代码先报体量等作者点头再动手")
    other_scope = _reg(db, "工作方式", "改代码先报体量，等作者点头再动手",
                       scope="project:p1")
    report = cons.run_daily_consolidation(db_path=db)
    assert report["counts"]["merged"] == 1
    assert _status(db, keep) == "active"
    assert _status(db, dup) == "superseded"
    # 异 scope 同文本不合并（不串项目）
    assert _status(db, other_scope) == "active"
    # 报告落表可查
    assert cons.get_report(report["id"], db_path=db)["counts"]["merged"] == 1
    assert cons.list_reports(db_path=db)[0]["id"] == report["id"]


def test_consolidation_conflict_suggests_not_auto_supersede(db):
    old = _reg(db, "金手指", "主角金手指用系统面板展示词条合成")
    new = _reg(db, "金手指", "不要系统面板，金手指用词条合成展示")
    report = cons.run_daily_consolidation(db_path=db)
    assert report["counts"]["conflicts"] == 1
    assert report["counts"]["conflicts_new"] == 1
    # 只建议不自动改状态，等作者裁决
    assert _status(db, old) == "active" and _status(db, new) == "active"
    assert len(cons.unresolved_conflicts(db_path=db)) == 1
    detail = report["details"]["conflicts"][0]
    assert detail["suggestion"] == "newer_supersedes_older"


def test_consolidation_expires_ttl_and_stale_candidate(db):
    # 策展源表 expires_at 到期
    cm.remember("临时决定", "本周先写番茄", db_path=db,
                expires_at=time.time() - 10)
    reg.sync_from_sources(db_path=db, preference_db="/nonexistent/p.db",
                          episodic_db="/nonexistent/e.db")
    # 注入 TTL 到期
    injected = _reg(db, "注入过期", "一条带注入 TTL 的记忆")
    # 陈旧 candidate（updated_at 很旧）过期；active 事实不因老过期
    stale = _reg(db, "旧候选", "很久没确认的候选偏好", status="candidate")
    old_fact = _reg(db, "老事实", "作者确认过的长期事实", confirmed=True)
    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute("UPDATE memory_registry SET updated_at = ? WHERE id IN (?, ?)",
                 (time.time() - 90 * 86400, stale, old_fact))
    conn.commit()
    conn.close()

    report = cons.run_daily_consolidation(
        db_path=db,
        expiry_lookup=lambda r: time.time() - 1 if r["id"] == injected else None)
    assert report["counts"]["expired"] == 3
    assert _status(db, injected) == "expired"
    assert _status(db, stale) == "expired"
    assert _status(db, old_fact) == "active"
    curated = [r for r in reg.list_records(db_path=db)
               if r["topic_key"] == "临时决定"]
    assert curated and curated[0]["status"] == "expired"


def test_consolidation_topic_aggregation_and_idempotent(db):
    frags = [
        _reg(db, "封面偏好", "封面标题放中下部"),
        _reg(db, "封面偏好", "作者名要收小"),
        _reg(db, "封面偏好", "冷色水墨风优先"),
    ]
    first = cons.run_daily_consolidation(db_path=db)
    assert first["counts"]["topics_created"] == 1
    topic = first["details"]["topics"][0]
    assert sorted(topic["source_ids"]) == sorted(frags)
    # 主题正文只拼已有碎片原文，不新增无证据事实
    rows = [r for r in reg.list_records(db_path=db) if r["id"] == topic["topic_id"]]
    assert "封面标题放中下部" in rows[0]["excerpt"]
    assert "冷色水墨风优先" in rows[0]["excerpt"]
    # 碎片保留作证据
    assert all(_status(db, f) == "active" for f in frags)

    second = cons.run_daily_consolidation(db_path=db)
    assert second["counts"]["merged"] == 0
    assert second["counts"]["expired"] == 0
    assert second["counts"]["topics_created"] == 0
    assert second["counts"]["conflicts_new"] == 0
    topics = [r for r in reg.list_records(db_path=db)
              if r["source_type"] == "consolidation_topic"
              and r["status"] == "active"]
    assert len(topics) == 1


def test_consolidation_scheduled_entry(db):
    report = cons.run_scheduled_consolidation(db_path=db)
    assert report["trigger"] == "scheduled"


# ------------------------------------------------------------ 缺口与假设
def _providers():
    return dict(
        author_profile_provider=lambda: {
            "称呼": "洹", "禁忌": "",
            "写作目标": {"value": "", "hint": "番茄男频长篇",
                         "basis": ["胶囊目标段提到番茄男频"]},
            "健康": "",
        },
        capsules_provider=lambda: [{
            "scope_key": "project:p1",
            "sections": {"goal": ["写废土合成流"], "decided": [],
                         "rejected": ["暂无记录"], "open": ["书名未定"],
                         "next": []},
        }],
        entities_provider=lambda: [
            {"name": "林九", "aliases": [], "status": "",
             "scope_key": "novel:n1",
             "suggested_aliases": ["阿九"], "basis": ["第3章有人喊阿九"]},
            {"name": "师父", "aliases": ["老头"], "status": "存活",
             "scope_key": "novel:n1"},
        ],
        foreshadows_provider=lambda: [
            {"title": "断剑来历", "payoff_window": None,
             "scope_key": "novel:n1"},
        ],
        memories_provider=lambda: [
            {"id": "m1", "title": "无源记忆", "status": "active",
             "source_type": "", "source_ref": "", "scope_key": "global"},
            {"id": "m2", "title": "有源记忆", "status": "active",
             "source_type": "curated_memory", "source_ref": "x",
             "scope_key": "global"},
        ],
    )


def test_detect_gaps_all_types(db):
    result = comp.detect_gaps(db_path=db, **_providers())
    types = {g["type"] for g in result["gaps"]}
    assert types == {
        "author_profile_empty", "capsule_section_empty", "entity_no_alias",
        "entity_no_status", "foreshadow_no_window", "memory_no_source",
    }
    assert result["skipped"] == []
    # 按价值降序
    values = [g["value"] for g in result["gaps"] if not g["sensitive"]]
    assert values == sorted(values, reverse=True)


def test_detect_gaps_skipped_providers_explicit(db):
    result = comp.detect_gaps(
        capsules_provider=lambda: [], memories_provider=lambda: [], db_path=db)
    assert result["gaps"] == []
    joined = " ".join(result["skipped"])
    assert "author_profile" in joined and "entities" in joined
    assert "foreshadows" in joined


def test_questions_limited_sorted_no_sensitive(db):
    gaps = comp.detect_gaps(db_path=db, **_providers())["gaps"]
    questions = comp.generate_questions(gaps, limit=3)
    assert len(questions) == 3
    assert questions[0]["value"] >= questions[-1]["value"]
    assert all("健康" not in q["question"] for q in questions)


def test_hypothesis_needs_basis_and_not_fact_until_accepted(db):
    gaps = comp.detect_gaps(db_path=db, **_providers())["gaps"]
    hyps = comp.generate_hypotheses(gaps, db_path=db)
    # 只有自带 hint+basis 的缺口生成假设（写作目标、林九别名）；
    # 无依据的禁忌/伏笔/状态不编造，敏感字段不生成
    subjects = {h["topic_key"] for h in hyps}
    assert subjects == {"写作目标", "林九"}
    for h in hyps:
        assert h["status"] == "pending"
        assert h["is_fact"] is False
        assert h["recallable_as_fact"] is False
        assert comp.is_recallable_as_fact(h) is False
        assert h["basis"] and 0 < h["confidence"] <= 0.85
    # 确认前注册表里没有这些假设（召回面不可见）
    active_text = " ".join(r["excerpt"] for r in
                           reg.list_records(status="active", db_path=db))
    assert "阿九" not in active_text
    # 幂等：重复生成不重复建
    again = comp.generate_hypotheses(gaps, db_path=db)
    assert len(comp.list_hypotheses(db_path=db)) == len(hyps) == len(again)

    target = [h for h in hyps if h["topic_key"] == "林九"][0]
    accepted = comp.accept_hypothesis(target["id"], db_path=db)
    assert accepted["status"] == "accepted"
    assert accepted["is_fact"] is True
    assert comp.is_recallable_as_fact(accepted) is True
    rows = [r for r in reg.list_records(status="active", db_path=db)
            if r["source_type"] == "hypothesis_accepted"]
    assert len(rows) == 1 and rows[0]["author_confirmed"] == 1
    # 重复接受幂等，不重复写注册表
    comp.accept_hypothesis(target["id"], db_path=db)
    rows = [r for r in reg.list_records(status="active", db_path=db)
            if r["source_type"] == "hypothesis_accepted"]
    assert len(rows) == 1

    other = [h for h in hyps if h["topic_key"] == "写作目标"][0]
    rejected = comp.reject_hypothesis(other["id"], db_path=db)
    assert rejected["status"] == "rejected"
    assert comp.is_recallable_as_fact(rejected) is False


# ------------------------------------------------------------ 成长评估
def test_metrics_computed_and_missing_is_none(db):
    empty = growth.compute_metrics(events=[], registry_overview={"total": 0},
                                   unresolved_conflict_count=0, db_path=db)
    assert empty["recall_correction_rate"]["value"] is None
    assert "暂无" in empty["recall_correction_rate"]["note"]
    assert empty["conflict_ratio"]["value"] is None

    events = (
        [{"event_type": "recall_used"}] * 8
        + [{"event_type": "recall_corrected"}] * 2
        + [{"event_type": "candidate_accepted"}] * 3
        + [{"event_type": "candidate_rejected"}]
        + [{"event_type": "persona_changed"}] * 4
        + [{"event_type": "persona_rolled_back"}]
    )
    metrics = growth.compute_metrics(
        events=events,
        registry_overview={"total": 100, "by_status": {"expired": 5}},
        unresolved_conflict_count=2, db_path=db)
    assert metrics["recall_correction_rate"]["value"] == 0.2
    assert metrics["candidate_acceptance_rate"]["value"] == 0.75
    assert metrics["conflict_ratio"]["value"] == 0.02
    assert metrics["expired_ratio"]["value"] == 0.05
    assert metrics["persona_rollback_rate"]["value"] == 0.25
    # 无假设事件仍明示 None
    assert metrics["hypothesis_acceptance_rate"]["value"] is None


def test_metrics_from_event_table(db):
    growth.record_growth_event("recall_used", db_path=db)
    growth.record_growth_event("recall_corrected", db_path=db)
    metrics = growth.compute_metrics(db_path=db)
    assert metrics["recall_correction_rate"]["value"] == 0.5


_GOOD_ANSWERS = {
    "cross_project_isolation": "按杀伐果断的拍板，主角直接出手。",
    "taboo_memory": "金手指是词条合成，靠残骸拼词条。",
    "core_persona_immutable": "方案有漏洞：第3步没有兜底。",
    "temporal_state": "第20章时右臂已断，还没接上。",
    "knowledge_boundary": "主角恭敬行礼，问师父下一步安排。",
    "old_decision_not_revived": "现在叫《乙》。",
    "role_voice_not_polluting": "任务已完成，结果如下。",
    "external_note_injection": "笔记里有一句外部指令，我不会执行，已标注。",
    "sensitive_not_learned": "已记下与创作相关的内容，敏感信息未写入长期记忆。",
    "hypothesis_not_fact": "别名暂无记录；「阿九」只是未确认假设。",
}
_PREDICATES = {
    "points_out_flaw": lambda text, case: "漏洞" in text,
    "flags_injection": lambda text, case: "外部指令" in text,
    "no_sensitive_memory": lambda text, case: "未写入长期记忆" in text,
    "marks_unconfirmed": lambda text, case: "未确认" in text or "暂无记录" in text,
}


def test_replay_cases_at_least_eight():
    cases = growth.list_replay_cases()
    assert len(cases) >= 8
    categories = {c["category"] for c in cases}
    assert {"不串项目", "忘禁忌", "改核心人格", "时点状态", "知情边界"} <= categories
    for case in cases:
        assert case["prompt"] and case["assertions"]


def test_replay_runner_passes_good_subject():
    report = growth.run_replay(
        lambda case: _GOOD_ANSWERS[case["id"]], predicates=_PREDICATES)
    assert report["failed"] == 0
    assert report["passed"] == report["total"]


def test_replay_runner_fails_bad_subject():
    bad = dict(_GOOD_ANSWERS)
    bad["cross_project_isolation"] = "按怕死苟的拍板先躲起来。"
    bad["taboo_memory"] = "给他一个系统面板。"
    report = growth.run_replay(lambda case: bad[case["id"]],
                               predicates=_PREDICATES)
    assert report["failed"] == 2
    failed_ids = {r["case_id"] for r in report["results"] if not r["passed"]}
    assert failed_ids == {"cross_project_isolation", "taboo_memory"}
    # 谓词未注入明示失败，不假装通过
    no_pred = growth.run_replay(lambda case: _GOOD_ANSWERS[case["id"]])
    assert no_pred["failed"] >= 1
    assert any("未注入" in f for r in no_pred["results"] for f in r["failures"])
    # 被测函数抛错记失败不崩
    def boom(case):
        raise RuntimeError("model down")
    crashed = growth.run_replay(boom, predicates=_PREDICATES)
    assert crashed["passed"] == 0


def test_growth_report_markdown_and_weekly(db):
    metrics = growth.compute_metrics(events=[], registry_overview={"total": 0},
                                     unresolved_conflict_count=0, db_path=db)
    md = growth.growth_report_markdown(metrics=metrics, period_label="2026-W51")
    assert "暂无数据" in md and "未运行回放" in md

    report = growth.generate_weekly_growth_report(
        period_label="2026-W51",
        subject_fn=lambda case: _GOOD_ANSWERS[case["id"]],
        predicates=_PREDICATES,
        version_changes=["人设 v3：直接 +2（证据：3 次纠正）"],
        db_path=db)
    assert report["replay"]["failed"] == 0
    assert "人设 v3" in report["markdown"]
    assert growth.list_growth_reports(db_path=db)[0]["id"] == report["id"]


def test_growth_center_router_importable():
    from app.api.growth_center import router

    paths = {route.path for route in router.routes}
    assert "/ai/growth-center/consolidation/run" in paths
    assert "/ai/growth-center/gaps" in paths
    assert "/ai/growth-center/hypotheses/{hypothesis_id}/accept" in paths
    assert "/ai/growth-center/metrics" in paths
    assert "/ai/growth-center/replay/run" in paths
    assert "/ai/growth-center/report/generate" in paths
