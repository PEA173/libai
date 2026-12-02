"""M1 T5: 迁移脚本测试。

验证旧 app.db → per-novel vault Markdown + world_model.db 迁移：
1. migrate_novel 创建 vault + 填充 world_model.db + legacy_id_map 完整
2. 迁移前自动备份 app.db
3. 幂等：二次运行无重复（deterministic id）
4. legacy_related 关系 → classification_status='unclassified'
5. vault Markdown 可被 Parser 回读（单向流闭环）
"""
import json
import sqlite3
from pathlib import Path

import pytest

from backend.app.world_model.migration import migrate_novel, MigrationResult


def _create_old_app_db(db_path: Path) -> None:
    """创建模拟旧 app.db（含 world_entities/relationships/chapters/timeline_events/positions）。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE world_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            entity_type TEXT,
            name TEXT NOT NULL,
            aliases TEXT,
            summary TEXT,
            description TEXT,
            properties TEXT,
            importance INTEGER DEFAULT 3,
            source_chapters TEXT,
            entity_status TEXT,
            confidence REAL,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        );
        CREATE TABLE world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_id INTEGER,
            target_id INTEGER,
            relation_type TEXT DEFAULT 'related',
            label TEXT,
            weight REAL,
            description TEXT,
            confidence REAL,
            status TEXT,
            valid_from_chapter INTEGER,
            valid_to_chapter INTEGER,
            created_at TIMESTAMP
        );
        CREATE TABLE chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT,
            title TEXT,
            content TEXT,
            chapter_number INTEGER,
            word_count INTEGER,
            status TEXT,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        );
        CREATE TABLE world_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            title TEXT,
            era TEXT,
            time_label TEXT,
            description TEXT,
            linked_entities TEXT,
            sort_order INTEGER,
            auto_extracted BOOLEAN
        );
        CREATE TABLE world_entity_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER,
            view_type TEXT,
            x REAL, y REAL, z REAL,
            pinned BOOLEAN,
            updated_at TIMESTAMP
        );
        """
    )
    # 3 实体（2 character + 1 location），novel_id='test_novel_001'
    conn.execute(
        "INSERT INTO world_entities (id, novel_id, entity_type, name, aliases, summary, "
        "importance, entity_status) VALUES (1, 'test_novel_001', 'character', '李云', "
        "'[\"李少侠\"]', '青云山弟子', 9, 'alive')"
    )
    conn.execute(
        "INSERT INTO world_entities (id, novel_id, entity_type, name, aliases, "
        "importance, entity_status) VALUES (2, 'test_novel_001', 'character', '王雪', "
        "'[\"雪儿\"]', 8, 'alive')"
    )
    conn.execute(
        "INSERT INTO world_entities (id, novel_id, entity_type, name, importance, "
        "entity_status) VALUES (3, 'test_novel_001', 'location', '青云山', 8, 'active')"
    )
    # 2 关系：1 条已分类（friend），1 条 legacy 'related'
    conn.execute(
        "INSERT INTO world_relationships (id, novel_id, source_id, target_id, "
        "relation_type, label, weight, confidence) VALUES "
        "(1, 'test_novel_001', 1, 2, 'friend', '朋友', 8.0, 0.9)"
    )
    conn.execute(
        "INSERT INTO world_relationships (id, novel_id, source_id, target_id, "
        "relation_type, label, weight) VALUES "
        "(2, 'test_novel_001', 3, 1, 'related', '关联', 5.0)"
    )
    # 2 章节
    conn.execute(
        "INSERT INTO chapters (id, novel_id, title, content, chapter_number, "
        "word_count, status) VALUES ('chap_001', 'test_novel_001', '第一章 穿越', "
        "'李云睁开眼，发现自己身处一个陌生的世界。', 1, 3200, 'published')"
    )
    conn.execute(
        "INSERT INTO chapters (id, novel_id, title, content, chapter_number, "
        "word_count, status) VALUES ('chap_002', 'test_novel_001', '第二章 拜师', "
        "'李云随白衣长老上了青云山。', 2, 3500, 'published')"
    )
    conn.commit()
    conn.close()


def _patch_db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "vaults" / nid / "world_model.db",
    )


def test_migrate_creates_vault_and_db(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    result = migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    assert isinstance(result, MigrationResult)
    assert result.entities_migrated == 3
    assert result.relationships_migrated == 2
    assert result.chapters_migrated == 2
    assert result.errors == []

    # vault Markdown 生成
    assert (vault_root / "test_novel_001" / "02_人物").exists()
    assert (vault_root / "test_novel_001" / "06_章节").exists()

    # world_model.db 填充
    db = tmp_path / "vaults" / "test_novel_001" / "world_model.db"
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM entities_index").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM relationships").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM documents_index").fetchone()[0] == 2
    # legacy_id_map 完整
    assert conn.execute(
        "SELECT COUNT(*) FROM legacy_id_map WHERE old_table='world_entities'"
    ).fetchone()[0] == 3
    assert conn.execute(
        "SELECT COUNT(*) FROM legacy_id_map WHERE old_table='world_relationships'"
    ).fetchone()[0] == 2
    conn.close()


def test_migrate_backup_created(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    backups = list(tmp_path.glob("app.db.bak.*"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0


def test_migrate_idempotent(tmp_path, monkeypatch):
    """二次运行：deterministic id → 无重复，结果一致"""
    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    r1 = migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    r2 = migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    assert r2.entities_migrated == 3
    assert r2.relationships_migrated == 2

    db = tmp_path / "vaults" / "test_novel_001" / "world_model.db"
    conn = sqlite3.connect(db)
    # 无重复
    assert conn.execute("SELECT COUNT(*) FROM entities_index").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM relationships").fetchone()[0] == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM legacy_id_map WHERE old_table='world_entities'"
    ).fetchone()[0] == 3
    conn.close()


def test_migrate_legacy_related_unclassified(tmp_path, monkeypatch):
    """旧 'related' 关系 → classification_status='unclassified'（架构冻结决策）"""
    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    db = tmp_path / "vaults" / "test_novel_001" / "world_model.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT relation_type, classification_status FROM relationships ORDER BY id"
    ).fetchall()
    conn.close()
    # friend → classified; related → unclassified
    statuses = {(r["relation_type"], r["classification_status"]) for r in rows}
    assert ("friend", "classified") in statuses
    assert (None, "unclassified") in statuses


def test_migrate_vault_md_round_trips_parser(tmp_path, monkeypatch):
    """生成的 vault Markdown 可被 Parser 回读（单向流闭环验证）"""
    from backend.app.world_model.parser import parse_markdown_file

    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    # 找到李云的 md（id=char_000000000001）
    md_files = list((vault_root / "test_novel_001" / "02_人物").glob("*.md"))
    assert len(md_files) == 2
    doc = parse_markdown_file(md_files[0])
    assert doc is not None
    assert doc.frontmatter["entity_type"] == "character"
    assert doc.frontmatter["id"].startswith("char_")


def test_migrate_deterministic_id(tmp_path, monkeypatch):
    """旧 INTEGER id → 新 {prefix}_{old_id:012d}（deterministic，便于 legacy 反查）"""
    _patch_db(tmp_path, monkeypatch)
    app_db = tmp_path / "app.db"
    _create_old_app_db(app_db)
    vault_root = tmp_path / "vaults"

    migrate_novel(
        "test_novel_001", "测试小说", app_db_path=app_db, vault_root=vault_root
    )
    db = tmp_path / "vaults" / "test_novel_001" / "world_model.db"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT new_id FROM legacy_id_map WHERE old_table='world_entities' AND old_id='1'"
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["new_id"] == "char_000000000001"
