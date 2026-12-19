# -*- coding: utf-8 -*-
"""Aris P3/P4 · Obsidian 联动与通用连接器（tmp Vault 验证）。

真实 Obsidian 未装：用 tmp 目录造 Vault（.obsidian/ + markdown），
验证绑定扫描索引、scope 检索来源、投影受管区不覆盖手写区、符号
链接逃逸拒绝、增量只处理变化、双向导入、冲突三方、墓碑、转化改挂。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core import memory_registry as reg
from app.core.connectors import make_connector
from app.core.connectors.base import ConnectorStore, MemoryDocument
from app.core.connectors.obsidian import (
    MANAGED_END, MANAGED_START, ObsidianConnector, draft_diff,
    parse_frontmatter, safe_resolve,
)


@pytest.fixture()
def env(tmp_path):
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    db = tmp_path / "libai.db"
    store = ConnectorStore(db)

    def bind(scope="novel:1", direction="bidirectional", root=None):
        binding = store.upsert_binding(
            connector_id="obsidian", root_path=str(root or vault),
            scope_key=scope, direction=direction)
        return ObsidianConnector(binding, db_path=db), binding

    return vault, db, store, bind


def write_note(vault: Path, rel: str, text: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_bind_scan_index_and_scope_search(env):
    vault, db, store, bind = env
    write_note(vault, "资料/合成流考据.md", "# 合成流\n词条合成的考据笔记。")
    write_note(vault, "梨白记忆/作品/1/记忆胶囊.md",
               "---\nlibai_id: capsule:novel:1\nlibai_scope: novel:1\n"
               "libai_type: capsule\n---\n\n胶囊正文：主角靠合成翻身。")
    conn, binding = bind()
    assert conn.discover()["is_obsidian_vault"] is True
    result = conn.scan()
    assert len(result["changed"]) == 2 and result["unchanged"] == 0

    hits = conn.search("合成", scope_key="novel:1")
    assert {h["path"] for h in hits} == {
        "资料/合成流考据.md", "梨白记忆/作品/1/记忆胶囊.md"}
    for h in hits:  # 来源引用 + 资料非指令标记
        assert h["source_ref"].startswith("obsidian:")
        assert h["is_instruction"] is False
    plain = next(h for h in hits if h["path"].startswith("资料"))
    assert plain["managed"] is False and plain["importable"] is False
    assert plain["trust"] == "external_data"

    # 绑定作品目录只召回该作品：global 检索看不到 novel:1 的笔记
    assert conn.search("合成", scope_key="global") == []
    assert conn.search("合成", scope_key="novel:2") == []

    # 未绑定普通笔记不自动变长期记忆
    assert reg.list_records(db_path=db) == []


def test_incremental_scan_only_changed(env):
    vault, db, store, bind = env
    write_note(vault, "a.md", "甲")
    write_note(vault, "b.md", "乙")
    conn, _ = bind()
    assert len(conn.scan()["changed"]) == 2
    again = conn.scan()
    assert again["changed"] == [] and again["unchanged"] == 2
    write_note(vault, "a.md", "甲改")
    third = conn.scan()
    assert [c["path"] for c in third["changed"]] == ["a.md"]
    assert third["unchanged"] == 1


def test_projection_managed_zone_preserves_handwriting(env):
    vault, db, store, bind = env
    conn, _ = bind()
    doc = MemoryDocument(title="记忆胶囊", body="第一版胶囊",
                         scope_key="novel:1", doc_type="capsule",
                         memory_id="capsule:novel:1")
    out = conn.project_document(doc, label="残骸词条合成")
    rel = out["external_id"]
    assert rel == "梨白记忆/作品/1-残骸词条合成/记忆胶囊.md"
    path = vault / rel
    text = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)
    assert meta["libai_id"] == "capsule:novel:1"
    assert meta["libai_scope"] == "novel:1"
    assert meta["libai_type"] == "capsule"
    assert MANAGED_START in body and "第一版胶囊" in body

    # 作者在受管区外手写 + 加自己的 frontmatter 字段，再投影新版
    text = text.replace("libai_memory: true",
                        "libai_memory: true\nmy_tag: 重要")
    path.write_text(text + "\n我的手写批注，不要动。\n", encoding="utf-8")
    conn.project_document(MemoryDocument(
        title="记忆胶囊", body="第二版胶囊", scope_key="novel:1",
        doc_type="capsule", memory_id="capsule:novel:1"), label="残骸词条合成")
    text2 = path.read_text(encoding="utf-8")
    assert "第二版胶囊" in text2 and "第一版胶囊" not in text2
    assert "我的手写批注，不要动。" in text2
    assert "my_tag: 重要" in text2
    # 映射幂等：同一 external_id 只有一条
    mappings = store.list_mappings(connector_id="obsidian")
    assert len(mappings) == 1
    assert mappings[0]["memory_id"] == "capsule:novel:1"
    # outbox 已落账且幂等（同内容重投不重复）
    conn.project_document(MemoryDocument(
        title="记忆胶囊", body="第二版胶囊", scope_key="novel:1",
        doc_type="capsule", memory_id="capsule:novel:1"), label="残骸词条合成")
    assert len(store.list_queue("connector_outbox")) == 2


def test_projection_rejects_episodic_and_redacts_secret(env):
    vault, db, store, bind = env
    conn, _ = bind()
    with pytest.raises(ValueError):
        MemoryDocument(title="情节", body="原始情节", doc_type="episodic")
    out = conn.export_author_profile("作者偏好杀伐果断。api_key: sk-123456")
    text = (vault / out["external_id"]).read_text(encoding="utf-8")
    assert "sk-123456" not in text and "杀伐果断" in text
    assert out["external_id"] == "梨白记忆/作者/作者档案.md"


def test_symlink_escape_rejected(env, tmp_path):
    vault, db, store, bind = env
    outside = tmp_path / "outside.md"
    outside.write_text("根外秘密", encoding="utf-8")
    os.symlink(outside, vault / "逃逸.md")
    write_note(vault, "正常.md", "正常笔记")
    conn, _ = bind()
    result = conn.scan()
    assert [r["path"] for r in result["rejected"]] == ["逃逸.md"]
    assert result["rejected"][0]["reason"] == "symlink_escape"
    assert conn.search("秘密", scope_key="novel:1") == []
    with pytest.raises(ValueError):
        safe_resolve(vault, "../outside.md")
    with pytest.raises(ValueError):
        conn.read("逃逸.md")


def test_bidirectional_import_candidate_and_draft(env):
    vault, db, store, bind = env
    conn, _ = bind()
    conn.project_document(MemoryDocument(
        title="决策与否决", body="已拍板：合成流。", scope_key="novel:1",
        doc_type="decision", memory_id="dec-1"), label="书")
    conn.export_author_profile("作者档案 v1")
    conn.scan()

    # 外部改受管决策 + 作者档案；普通笔记改了也不导入
    dec = vault / "梨白记忆/作品/1-书/决策与否决.md"
    dec.write_text(dec.read_text(encoding="utf-8").replace(
        "已拍板：合成流。", "已拍板：合成流加职业觉醒。"), encoding="utf-8")
    prof = vault / "梨白记忆/作者/作者档案.md"
    prof.write_text(prof.read_text(encoding="utf-8").replace(
        "作者档案 v1", "作者档案 v2 外部改"), encoding="utf-8")
    write_note(vault, "随手记.md", "普通笔记内容")

    result = conn.import_changes(local_bodies={"profile:global": "作者档案 v1"})
    assert [i["doc_type"] for i in result["imported"]] == ["decision"]
    assert result["imported"][0]["status"] == "candidate"
    assert len(result["drafts"]) == 1
    assert result["drafts"][0]["status"] == "pending_confirmation"
    assert "作者档案 v2 外部改" in result["drafts"][0]["diff"]
    assert any(s["external_id"] == "随手记.md" for s in result["skipped"])
    # 候选进注册表待确认，不直接生效；档案外部改不进注册表
    entries = reg.list_records(db_path=db)
    assert len(entries) == 1
    assert entries[0]["status"] == "candidate"
    assert entries[0]["kind"] == "decision"
    # 重复导入幂等：不再产生新候选
    again = conn.import_changes()
    assert again["imported"] == [] and len(reg.list_records(db_path=db)) == 1


def test_marked_note_outside_managed_dir_imports(env):
    vault, db, store, bind = env
    write_note(vault, "我的记忆.md",
               "---\nlibai_memory: true\nlibai_scope: novel:1\n"
               "libai_type: curated\naliases: [合成, 词条]\n"
               "valid_from_chapter: 12\n---\n\n手动标记的记忆。")
    conn, _ = bind()
    result = conn.import_changes()
    assert len(result["imported"]) == 1
    record = conn.read("我的记忆.md")
    assert record.aliases == ["合成", "词条"]
    assert record.valid_from_chapter == 12


def test_three_way_conflict_no_silent_overwrite(env):
    vault, db, store, bind = env
    conn, _ = bind()
    conn.project_document(MemoryDocument(
        title="记忆胶囊", body="base 版", scope_key="novel:1",
        doc_type="capsule", memory_id="capsule:novel:1"))
    path = vault / "梨白记忆/作品/1/记忆胶囊.md"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "base 版", "外部改的版"), encoding="utf-8")
    # 梨白这边也改了（local 与 base 不同）→ 冲突，不导入不覆盖
    result = conn.import_changes(
        local_bodies={"capsule:novel:1": "梨白改的版"})
    assert result["imported"] == []
    assert len(result["conflicts"]) == 1
    conflict = result["conflicts"][0]
    assert conflict["kind"] == "both_changed"
    assert conflict["local_body"] == "梨白改的版"
    assert conflict["external_body"] == "外部改的版"
    assert "外部改的版" in path.read_text(encoding="utf-8")  # 文件未被覆盖

    # 裁决 keep_local：梨白版写回受管区，冲突关闭
    resolved = conn.resolve_conflict(conflict["id"], "keep_local")
    assert resolved["ok"] is True
    assert "梨白改的版" in path.read_text(encoding="utf-8")
    assert store.list_conflicts(connector_id="obsidian") == []


def test_external_delete_tombstone(env):
    vault, db, store, bind = env
    conn, _ = bind()
    out = conn.project_document(MemoryDocument(
        title="伏笔账", body="伏笔：残骸来历", scope_key="novel:1",
        doc_type="foreshadow", memory_id="fs-1"))
    (vault / out["external_id"]).unlink()
    result = conn.import_changes()
    assert len(result["tombstones"]) == 1
    assert result["tombstones"][0]["pending_confirmation"] is True
    mapping = store.find_mapping("obsidian", out["external_id"])
    assert mapping["status"] == "tombstone_pending"
    # 确认墓碑默认保留梨白记忆
    confirmed = store.confirm_tombstone(mapping["id"])
    assert confirmed["ok"] is True and confirmed["memory_disabled"] is False
    assert store.get_mapping(mapping["id"])["status"] == "tombstoned"


def test_reassign_scope_keeps_libai_id(env):
    vault, db, store, bind = env
    conn, _ = bind(scope="fusion:s1")
    out = conn.project_document(MemoryDocument(
        title="记忆胶囊", body="熔炼胶囊", scope_key="fusion:s1",
        doc_type="capsule", memory_id="capsule:fusion:s1"))
    assert out["external_id"].startswith("梨白记忆/孵化项目/s1/")
    result = conn.reassign_scope("fusion:s1", "novel:9", label="新书")
    assert result["ok"] is True and len(result["moved"]) == 1
    moved = result["moved"][0]
    assert moved["libai_id"] == "capsule:fusion:s1"
    assert moved["to"] == "梨白记忆/作品/9-新书/记忆胶囊.md"
    assert not (vault / moved["from"]).exists()
    meta, _ = parse_frontmatter(
        (vault / moved["to"]).read_text(encoding="utf-8"))
    assert meta["libai_scope"] == "novel:9"
    assert meta["libai_id"] == "capsule:fusion:s1"
    active = [m for m in store.list_mappings(connector_id="obsidian")
              if m["status"] == "active"]
    assert len(active) == 1 and active[0]["scope_key"] == "novel:9"


def test_read_only_direction_blocks_write_and_import(env):
    vault, db, store, bind = env
    conn, _ = bind(direction="read_only")
    assert conn.permissions().can_write is False
    with pytest.raises(PermissionError):
        conn.project_document(MemoryDocument(title="x", body="y"))
    with pytest.raises(PermissionError):
        conn.import_changes()
    # 只读扫描/检索可用
    write_note(vault, "a.md", "只读笔记")
    assert len(conn.scan()["changed"]) == 1


def test_multi_vault_bindings_isolated(env, tmp_path):
    vault, db, store, bind = env
    vault2 = tmp_path / "vault2"
    (vault2 / ".obsidian").mkdir(parents=True)
    write_note(vault, "甲.md", "一号库合成笔记")
    write_note(vault2, "乙.md", "二号库合成笔记")
    conn1, _ = bind(scope="novel:1")
    conn2, _ = bind(scope="novel:2", root=vault2)
    conn1.scan(); conn2.scan()
    hits1 = conn1.search("合成", scope_key="novel:1")
    hits2 = conn2.search("合成", scope_key="novel:2")
    assert [h["path"] for h in hits1] == ["甲.md"]
    assert [h["path"] for h in hits2] == ["乙.md"]


def test_export_capsule_and_entities(env):
    vault, db, store, bind = env
    from app.core import memory_capsule as cap
    cap.save_manual_capsule("novel:1", "当前目标：写合成流开篇。", db_path=db)
    conn, _ = bind()
    out = conn.export_capsule("novel:1", label="书")
    assert "合成流开篇" in (vault / out["external_id"]).read_text(encoding="utf-8")
    results = conn.export_entities(
        [{"name": "林晚", "body": "女主，合成师。", "entity_id": "e1",
          "aliases": ["晚晚"]}],
        scope_key="novel:1", label="书")
    assert results[0]["external_id"] == "梨白记忆/作品/1-书/人物/林晚.md"
    meta, _ = parse_frontmatter(
        (vault / results[0]["external_id"]).read_text(encoding="utf-8"))
    assert meta["entity_id"] == "e1" and meta["aliases"] == ["晚晚"]
    fs = conn.export_entities(
        [{"name": "残骸来历", "summary": "第 30 章回收", "valid_from_chapter": 3}],
        scope_key="novel:1", label="书", doc_type="foreshadow")
    assert fs[0]["external_id"] == "梨白记忆/作品/1-书/伏笔账/残骸来历.md"


def test_draft_diff_and_factory(env):
    vault, db, store, bind = env
    d = draft_diff("旧\n行", "新\n行")
    assert d["changed"] is True and d["added_lines"] == 1
    _, binding = bind()
    conn = make_connector({**binding, "connector_id": "local_markdown"},
                          db_path=db)
    assert isinstance(conn, ObsidianConnector)
    assert conn.health()["ok"] is True
    assert conn.watch_changes() == []


def test_api_router_importable():
    from app.api.connectors_center import router
    paths = {r.path for r in router.routes}
    assert "/ai/connectors-center/bindings" in paths
    assert "/ai/connectors-center/conflicts" in paths
    assert "/ai/connectors-center/tombstones/{mapping_id}/confirm" in paths
