# -*- coding: utf-8 -*-
"""Aris P0：记忆注册表 + 三类胶囊 + Context Compiler。

验收口径（方案 P0）：同项目新对话只说「继续」能带胶囊；异项目不串；
上下文清单能解释每条来源；旧记忆不丢；关开关回退旧召回；
熔炼轮不注入胶囊（裁剪合同路径不回退）。
"""
import sqlite3

import pytest

from app.core import context_compiler as cc
from app.core import curated_memory as cm
from app.core import memory_capsule as cap
from app.core import memory_registry as reg


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "app.db")


def _seed_curated(db):
    cm.remember("目标", "写一本废土合成流，目标番茄男频", db_path=db,
                scope_key="project:p1")
    cm.remember("拍板决定", "主角怕死苟、极度务实", db_path=db,
                scope_key="project:p1")
    cm.remember("否掉方案", "不要系统流面板，太模板化", db_path=db,
                scope_key="project:p1")
    cm.remember("未决问题", "书名未定", db_path=db, scope_key="project:p1")
    cm.remember("下一步", "扩写第一章微试演", db_path=db, scope_key="project:p1")
    cm.remember("工作方式", "改代码先报体量等点头", db_path=db, scope_key="global")
    cm.remember("目标", "乙项目目标不该串进甲", db_path=db, scope_key="project:p2")


def test_registry_sync_idempotent_and_scoped(db, tmp_path):
    _seed_curated(db)
    pref_db = tmp_path / "preference_memory.db"
    conn = sqlite3.connect(str(pref_db))
    conn.execute(
        "CREATE TABLE preference_memory (id INTEGER PRIMARY KEY, user_id TEXT, "
        "key TEXT, value TEXT, source TEXT, confidence REAL, confirmed INTEGER, "
        "status TEXT, created_at INTEGER, expires_at INTEGER, raw_query TEXT)")
    conn.execute(
        "INSERT INTO preference_memory VALUES (1,'default','语气','直接','explicit',"
        "0.9,1,'active',0,NULL,'')")
    conn.commit()
    conn.close()
    epi_db = tmp_path / "episodic_memory.db"
    conn = sqlite3.connect(str(epi_db))
    conn.execute(
        "CREATE TABLE episodes (id TEXT, session_id TEXT, timestamp REAL, role TEXT, "
        "content TEXT, importance REAL, tags TEXT, scope_key TEXT)")
    conn.execute(
        "INSERT INTO episodes VALUES ('ep1','s1',0,'user','记住标记 MEM-1',1.0,"
        "'explicit_remember','project:p1')")
    conn.execute(
        "INSERT INTO episodes VALUES ('ep2','s1',0,'user','闲聊一句',0.1,'','global')")
    conn.commit()
    conn.close()

    first = reg.sync_from_sources(db_path=db, preference_db=pref_db, episodic_db=epi_db)
    assert first["errors"] == []
    assert first["curated"] == 7 and first["preference"] == 1 and first["episodic"] == 1
    second = reg.sync_from_sources(db_path=db, preference_db=pref_db, episodic_db=epi_db)
    assert second["overview"]["total"] == first["overview"]["total"]

    p1 = reg.list_records(scope_key="project:p1", db_path=db)
    scopes = {r["scope_key"] for r in p1}
    assert scopes <= {"project:p1", "global"}
    assert any(r["kind"] == "decision" for r in p1)
    assert any(r["kind"] == "preference" and r["author_confirmed"] for r in p1)


def test_registry_sensitive_excerpt_not_copied(db):
    reg.register(kind="curated", scope_key="global", topic_key="k", title="k",
                 excerpt="api_key=sk-should-not-copy", status="active",
                 source_type="curated_memory", source_ref="x1", db_path=db)
    rows = reg.list_records(db_path=db)
    assert "sk-should-not-copy" not in rows[0]["excerpt"]


def test_capsule_derive_sections_and_budget(db):
    _seed_curated(db)
    reg.sync_from_sources(db_path=db, preference_db="/nonexistent/p.db",
                          episodic_db="/nonexistent/e.db")
    capsule = cap.derive_capsule("project:p1", db_path=db)
    content = capsule["content"]
    assert "废土合成流" in content
    assert "怕死苟" in content
    assert "不要系统流面板" in content
    assert "书名未定" in content
    assert "微试演" in content
    assert "乙项目" not in content
    assert len(content) <= cap.SCOPE_BUDGET
    global_cap = cap.derive_capsule("global", db_path=db)
    assert "先报体量" in global_cap["content"]
    assert len(global_cap["content"]) <= cap.GLOBAL_BUDGET


def test_capsule_manual_lock_and_rederive(db):
    _seed_curated(db)
    reg.sync_from_sources(db_path=db, preference_db="/nonexistent/p.db",
                          episodic_db="/nonexistent/e.db")
    cap.save_manual_capsule("project:p1", "作者手写胶囊", db_path=db)
    again = cap.derive_capsule("project:p1", db_path=db)
    assert again["content"] == "作者手写胶囊" and again["locked"]
    forced = cap.derive_capsule("project:p1", force=True, db_path=db)
    assert "废土合成流" in forced["content"] and not forced["locked"]
    assert forced["version"] > again["version"]


def test_capsule_empty_skeleton_not_injected(db):
    block, meta = cap.capsule_block("project:empty", db_path=db)
    assert block == "" and meta["has_fact"] is False


def test_compiler_order_dedupe_budget_manifest():
    block, items = cc.compile_sections({
        "memory_evidence": "证据段",
        "persona": cc.ARIS_PERSONA_SUMMARY,
        "global_capsule": "证据段",
        "task_state": "任务" * 1000,
    }, sources={"memory_evidence": "情节召回"})
    ids = [i["id"] for i in items]
    assert ids == ["persona", "global_capsule", "task_state", "memory_evidence"]
    assert block.count("证据段") == 1
    task = next(i for i in items if i["id"] == "task_state")
    assert task["chars"] == cc.SECTION_BUDGETS["task_state"]
    assert "裁剪" in task["detail"]
    for item in items:
        assert item["why"] and item["label"]


def test_compile_memory_context_continue_and_isolation(db):
    _seed_curated(db)
    reg.sync_from_sources(db_path=db, preference_db="/nonexistent/p.db",
                          episodic_db="/nonexistent/e.db")
    block, items, ledger = cc.compile_memory_context(
        scope_key="project:p1", memory_block="", db_path=db)
    assert "Aris" in block and "废土合成流" in block and "先报体量" in block
    assert "乙项目" not in block
    assert [i["id"] for i in items] == ["persona", "global_capsule", "scope_capsule"]
    assert ledger["capsules"]


def test_compile_memory_context_fusion_and_switch_fallback(db, monkeypatch):
    block, items, _ = cc.compile_memory_context(
        scope_key="fusion:fs1", memory_block="旧块", db_path=db)
    assert block == "旧块" and items == []
    monkeypatch.setenv("LZH_ARIS_P0", "0")
    block, items, _ = cc.compile_memory_context(
        scope_key="project:p1", memory_block="旧块", db_path=db)
    assert block == "旧块" and items == []


def test_conversion_inherit_registry_and_capsule(db):
    _seed_curated(db)
    reg.sync_from_sources(db_path=db, preference_db="/nonexistent/p.db",
                          episodic_db="/nonexistent/e.db")
    cap.derive_capsule("project:p1", db_path=db)
    from app.core.memory_scope import inherit_memory_scope

    assert reg.reassign_scope("project:p1", "novel:9", db_path=db) >= 5
    assert cap.reassign_scope("project:p1", "novel:9", db_path=db) == 1
    moved = cap.get_capsule("novel:9", db_path=db)
    assert moved and "废土合成流" in moved["content"]
    assert inherit_memory_scope("global", "novel:9")["episodes"] == 0
