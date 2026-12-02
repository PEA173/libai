import sqlite3
import pytest
from backend.app.world_model.init_db import init_world_model_db
from backend.app.core.paths import get_world_model_db_path

def test_init_creates_all_25_tables(tmp_path, monkeypatch):
    """M2.6：25 张表全部建立（M1 的 20 张 + M2.1 的 3 张 + M2.6 的 2 张）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    conn.close()
    expected = {
        # M1（20 张）
        "world_meta", "entities_index", "relationships", "relationship_history",
        "relationship_evidence", "events_index", "event_participants", "causal_links",
        "documents_index", "document_entities", "file_index", "extraction_jobs",
        "graph_layout_positions", "world_branches", "entity_overrides",
        "relationship_overrides", "branch_snapshots", "world_change_proposals",
        "audit_log", "world_merge_requests", "legacy_id_map",
        # M2.1 新增（3 张）
        "entity_versions", "entity_branches", "entity_tags",
        # M2.6 新增（2 张）
        "events", "event_impacts",
    }
    assert expected.issubset(tables), f"缺失表: {expected - tables}"

def test_m2_1_tables_exist(tmp_path, monkeypatch):
    """M2.1 schema test：确认 entity_versions / entity_branches / entity_tags 三表存在。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    conn.close()
    assert "entity_versions" in tables, "entity_versions 表缺失"
    assert "entity_branches" in tables, "entity_branches 表缺失"
    assert "entity_tags" in tables, "entity_tags 表缺失"

def test_m2_1_indexes_exist(tmp_path, monkeypatch):
    """M2.1 索引就位（版本查询/分支查询/标签反查性能保障）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    indexes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'"
    )}
    conn.close()
    expected_indexes = {
        "idx_eversion_entity_branch", "idx_eversion_parent",
        "idx_ebranch_entity", "idx_ebranch_parent",
        "idx_etag_entity", "idx_etag_tag", "idx_etag_category",
    }
    assert expected_indexes.issubset(indexes), f"缺失索引: {expected_indexes - indexes}"

def test_entity_versions_unique_constraint(tmp_path, monkeypatch):
    """M2.1 rollback safety 基础：UNIQUE(entity_id, branch_id, version) 约束存在。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    # sqlite_master 中 UNIQUE 约束以 index 形式存在，名前缀 sqlite_autoindex_
    rows = conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name='entity_versions' AND sql LIKE '%UNIQUE%'"
    ).fetchall()
    conn.close()
    assert any("UNIQUE(entity_id, branch_id, version)" in (r[0] or "") for r in rows), \
        "entity_versions 缺少 UNIQUE(entity_id, branch_id, version) 约束"

def test_world_meta_seeded(tmp_path, monkeypatch):
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT id, novel_id, novel_name, schema_version FROM world_meta WHERE id=1"
    ).fetchone()
    conn.close()
    # schema_version 随 M2.6→M2.8→M2.9 递增至 1.4：
    #   1.2 = 新增 events + event_impacts
    #   1.3 = 新增 world_snapshots（世界状态物化缓存）
    #   1.4 = 新增 relationship_versions（关系世界状态版本）
    # 由 init_db.SEED_WORLD_META_SQL 写入，同步参见 world_model/init_db.py 顶部沿革
    assert row == (1, "test_novel_001", "测试小说", "1.4")

def test_main_branch_seeded(tmp_path, monkeypatch):
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT id, branch_type, status FROM world_branches WHERE id='main'"
    ).fetchone()
    conn.close()
    assert row == ("main", "canon", "active")

def test_no_novel_id_in_tables(tmp_path, monkeypatch):
    """冻结决策：所有表不含 novel_id 字段"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel_001", novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )]
    for t in tables:
        if t == "world_meta":
            continue  # world_meta 例外，含 novel_id 标识归属
        if t == "events":
            continue  # M2.6：events 表含 novel_id 用于 per-novel 事件隔离
        # TODO(待作者裁决)：M2.8 的 world_snapshots 沿用了 events 的 per-novel 隔离写法，
        # novel_id 为 NOT NULL 且参与 3 个复合索引（idx_ws_novel_branch_chapter /
        # idx_ws_novel_branch_valid / idx_ws_cursor_lookup），WorldSnapshot 模型也将其作为一等字段。
        # 若要回归「每表不冗余 novel_id」冻结决策，需同步改 schema.py、models.py、
        # world_snapshot_repository.py 并加迁移脚本，改动面较大，暂作为例外登记而非静默豁免。
        if t == "world_snapshots":
            continue  # M2.8：world_snapshots 含 novel_id 用于 per-novel 快照隔离（待裁决）
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
        assert "novel_id" not in cols, f"表 {t} 不应含 novel_id 字段"
    conn.close()
