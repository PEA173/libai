# -*- coding: utf-8 -*-
"""记忆隔离+转化继承：归属 scope_key 过滤、迁移幂等、改挂继承。"""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import curated_memory as cm
from app.core.episodic_memory import Episode, EpisodicMemory
from app.core.memory_scope import normalize_scope, resolve_scope, visible_scopes


def _mem(tmp_path):
    return EpisodicMemory(base_dir=str(tmp_path))


def _seed(mem, content, scope, role="user", importance=0.9):
    ep = Episode(
        id=f"ep_{abs(hash((content, scope))) % 10**12:012d}",
        session_id="sess_test", timestamp=1700000000.0, role=role,
        content=content, tool_calls="", importance=importance,
        tags="", token_count=10, metadata_json="{}", scope_key=scope,
    )
    assert mem.db.insert_episode(ep)
    return ep.id


def test_resolve_priority_and_visible():
    assert resolve_scope(fusion_session_id="f1", novel_id="9", project_id="p1") == "fusion:f1"
    assert resolve_scope(novel_id="bridge-9", project_id="p1") == "novel:9"
    assert resolve_scope(project_id="p1") == "project:p1"
    assert resolve_scope() == "global"
    assert normalize_scope("evil:../../x") == "global"
    assert visible_scopes("global") == ("global",)
    assert visible_scopes("project:p1") == ("project:p1", "global")


def test_cross_project_and_cross_novel_not_recalled(tmp_path):
    mem = _mem(tmp_path)
    _seed(mem, "青溪镇的渡口暗号是芦苇荡", "project:p1")
    _seed(mem, "青溪镇的渡口暗号是芦苇荡", "project:p2")
    _seed(mem, "青溪镇的渡口暗号是芦苇荡", "novel:1")
    _seed(mem, "青溪镇的渡口暗号是芦苇荡", "global")
    for scope, expect in [("project:p1", 2), ("project:p2", 2),
                          ("novel:1", 2), ("novel:2", 1), ("global", 1)]:
        hits = mem.get_injection_hits("青溪镇", top_k=10, scope_key=scope)
        scopes = {h["scope_key"] for h in hits}
        assert len(hits) == expect, (scope, hits)
        assert scopes <= set(visible_scopes(scope))


def test_explicit_memory_not_cross_talk(tmp_path):
    mem = _mem(tmp_path)
    _seed(mem, "记住，甲项目的金手指是词条合成", "project:p1")
    _seed(mem, "记住，乙项目的金手指是规则怪谈", "project:p2")
    _seed(mem, "记住，作者偏好短句", "global")
    hits = mem.recall_explicit(limit=10, scope_key="project:p1")
    contents = [h["content"] for h in hits]
    assert any("甲项目" in c for c in contents)
    assert any("短句" in c for c in contents)
    assert not any("乙项目" in c for c in contents)
    hits_g = mem.recall_explicit(limit=10, scope_key="global")
    assert [h["scope_key"] for h in hits_g] == ["global"]


def test_legacy_migration_idempotent_and_backfill(tmp_path):
    db = tmp_path / "episodic_memory.db"
    conn = sqlite3.connect(str(db))
    conn.execute("""CREATE TABLE episodes (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL, timestamp REAL NOT NULL,
        role TEXT NOT NULL, content TEXT NOT NULL, tool_calls TEXT DEFAULT '',
        importance REAL DEFAULT 0.0, tags TEXT DEFAULT '',
        token_count INTEGER DEFAULT 0, metadata_json TEXT DEFAULT '{}')""")
    conn.execute("INSERT INTO episodes VALUES ('e1','s',1,'user','旧作品记忆青溪镇','',0.9,'novel:7',1,'{}')")
    conn.execute("INSERT INTO episodes VALUES ('e2','s',2,'user','无归属旧记忆青溪镇','',0.9,'',1,'{}')")
    conn.execute("INSERT INTO episodes VALUES ('e3','s',3,'user','元数据作品记忆青溪镇','',0.9,'',1,?)",
                 (json.dumps({"novel_id": "8"}),))
    conn.commit(); conn.close()
    mem = _mem(tmp_path)
    rows = {r[0]: r[1] for r in mem.db._conn.execute(
        "SELECT id, scope_key FROM episodes")}
    assert rows == {"e1": "novel:7", "e2": "global", "e3": "novel:8"}
    # 迁移跑第二遍无副作用
    mem.db._migrate_scope_key()
    rows2 = {r[0]: r[1] for r in mem.db._conn.execute(
        "SELECT id, scope_key FROM episodes")}
    assert rows2 == rows
    # 存量 global 只在通用可见，不串进作品（作品只看自己+global 中命中的 global）
    hits = mem.get_injection_hits("青溪镇", top_k=10, scope_key="novel:99")
    assert {h["id"] for h in hits} == {"e2"}


def test_reassign_inheritance_episodic(tmp_path):
    mem = _mem(tmp_path)
    _seed(mem, "孵化期定的主角欲望是活下去青溪镇", "project:p1")
    assert mem.reassign_scope("project:p1", "novel:5") == 1
    assert mem.get_injection_hits("青溪镇", scope_key="project:p1") == []
    hits = mem.get_injection_hits("青溪镇", scope_key="novel:5")
    assert len(hits) == 1 and hits[0]["scope_key"] == "novel:5"
    # global 不许被整批改挂
    _seed(mem, "全局记忆青溪镇", "global")
    assert mem.reassign_scope("global", "novel:5") == 0


def test_curated_scope_isolation_and_supersede(tmp_path):
    db = str(tmp_path / "app.db")
    cm.remember("金手指", "甲项目词条合成", db_path=db, scope_key="project:p1")
    cm.remember("金手指", "乙项目规则怪谈", db_path=db, scope_key="project:p2")
    cm.remember("文风", "短句", db_path=db)  # global
    p1 = cm.recall_active(db_path=db, scope_key="project:p1")
    assert {e["content"] for e in p1} == {"甲项目词条合成", "短句"}
    # 同 key 不同 scope 互不 superseded（上面乙写入后甲仍 active 已证明）
    cm.remember("金手指", "甲项目改版", db_path=db, scope_key="project:p1")
    p1 = cm.recall_active(db_path=db, scope_key="project:p1")
    assert "甲项目词条合成" not in {e["content"] for e in p1}
    p2 = cm.recall_active(db_path=db, scope_key="project:p2")
    assert "乙项目规则怪谈" in {e["content"] for e in p2}
    g = cm.recall_active(db_path=db, scope_key="global")
    assert {e["content"] for e in g} == {"短句"}


def test_curated_legacy_migration_and_reassign(tmp_path):
    db = str(tmp_path / "app.db")
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE curated_memory (
        id TEXT PRIMARY KEY, key TEXT NOT NULL, content TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'explicit',
        status TEXT NOT NULL DEFAULT 'active',
        created_at REAL NOT NULL, expires_at REAL)""")
    conn.execute("INSERT INTO curated_memory VALUES ('c1','旧','存量条目','explicit','active',1,NULL)")
    conn.commit(); conn.close()
    entries = cm.recall_active(db_path=db, scope_key="global")
    assert entries[0]["scope_key"] == "global"
    cm.recall_active(db_path=db, scope_key="global")  # 幂等第二遍
    cm.remember("设定", "项目期设定", db_path=db, scope_key="project:p9")
    assert cm.reassign_scope("project:p9", "novel:3", db_path=db) == 1
    novel = cm.recall_active(db_path=db, scope_key="novel:3")
    assert "项目期设定" in {e["content"] for e in novel}


def test_assistant_context_scope_roundtrip(tmp_path, monkeypatch):
    mem = _mem(tmp_path)
    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "_episodic_memory", mem)
    from app.services.assistant_context import (
        recall_episodic_detail, record_chat_turn_memory)
    asyncio.run(record_chat_turn_memory(
        "记住甲项目暗号青溪镇芦苇", "好的，已记住青溪镇暗号",
        scope_key="project:p1", session_key="s1"))
    block, lexical, _ = asyncio.run(recall_episodic_detail(
        "青溪镇暗号是什么", scope_key="project:p2"))
    assert "芦苇" not in block and lexical == []
    block, lexical, _ = asyncio.run(recall_episodic_detail(
        "青溪镇暗号是什么", scope_key="project:p1"))
    assert lexical and "青溪镇" in block


def test_same_project_new_session_shares_and_conversion_inherits(tmp_path, monkeypatch):
    """补充验收：同项目新开对话不复制全文，但共享 scope 记忆；转化后作品对话可召回。"""
    mem = _mem(tmp_path)
    import app.core.episodic_memory as em
    import app.core.paths as paths
    monkeypatch.setattr(em, "_episodic_memory", mem)
    monkeypatch.setattr(paths, "DATABASE_PATH", tmp_path / "app.db")
    from app.core.memory_scope import inherit_memory_scope
    from app.services.assistant_context import (
        recall_episodic_detail, record_chat_turn_memory)

    # 旧会话（session s-old）在甲项目写显式情节记忆 + 策展条目 + global 作者级
    asyncio.run(record_chat_turn_memory(
        "记住甲项目暗号青溪镇芦苇", "好的，已记住青溪镇暗号",
        scope_key="project:p1", session_key="s-old"))
    cm.remember("金手指", "甲项目词条合成", scope_key="project:p1")
    cm.remember("文风", "作者偏好短句", scope_key="global")

    # 同项目新会话（不带旧会话全文，仅同 scope_key）能召回显式+策展+global
    block, lexical, explicit = asyncio.run(recall_episodic_detail(
        "青溪镇暗号是什么", scope_key="project:p1"))
    assert lexical and "青溪镇" in block
    curated = {e["content"] for e in cm.recall_active(scope_key="project:p1")}
    assert curated == {"甲项目词条合成", "作者偏好短句"}

    # 另一项目召回不到甲项目条目（只剩 global）
    block2, lexical2, _ = asyncio.run(recall_episodic_detail(
        "青溪镇暗号是什么", scope_key="project:p2"))
    assert "芦苇" not in block2 and lexical2 == []
    assert {e["content"] for e in cm.recall_active(scope_key="project:p2")} == {"作者偏好短句"}

    # 转化继承后，新作品对话（novel scope）能召回原项目条目，项目侧不再有
    result = inherit_memory_scope("project:p1", "novel:42")
    assert result["errors"] == [] and result["episodes"] >= 1 and result["curated"] == 1
    block3, lexical3, _ = asyncio.run(recall_episodic_detail(
        "青溪镇暗号是什么", scope_key="novel:42"))
    assert lexical3 and "青溪镇" in block3
    assert "甲项目词条合成" in {
        e["content"] for e in cm.recall_active(scope_key="novel:42")}
    assert "甲项目词条合成" not in {
        e["content"] for e in cm.recall_active(scope_key="project:p1")}
