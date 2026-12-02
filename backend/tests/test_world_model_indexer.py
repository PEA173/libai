"""M1 T4: Vault Indexer 测试。

验证：
1. index_vault 全量索引：6 实体 + 2 事件 + 2 文档
2. content_hash 增量去重（二次索引 0 新增）
3. file_index 写入（>= 8 条）
4. index_file 单文件索引 + 增量跳过
5. Pydantic 强校验后落库的数据正确性
"""
import json
import sqlite3
from pathlib import Path

import pytest

from backend.app.world_model.indexer import index_vault, index_file, IndexResult
from backend.app.world_model.init_db import init_world_model_db

FIXTURE = Path(__file__).parent / "fixtures" / "test_vault" / "test_novel_001"


def _patch_db(tmp_path, monkeypatch):
    """把 world_model.db 重定向到 tmp_path，与 init_db 共享同一 monkeypatch 目标。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / f"{nid}.db",
    )


def test_index_vault_creates_all_categories(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    result = index_vault("test_novel_001", FIXTURE)
    assert isinstance(result, IndexResult)
    assert result.entities_indexed == 6  # 5 人物 + 1 地点
    assert result.documents_indexed == 2  # 2 章节
    assert result.events_indexed == 2  # 2 事件
    assert result.errors == []


def test_index_idempotent(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    index_vault("test_novel_001", FIXTURE)
    result2 = index_vault("test_novel_001", FIXTURE)  # 第二次，content_hash 相同
    assert result2.entities_indexed == 0  # 去重，无新增
    assert result2.documents_indexed == 0
    assert result2.events_indexed == 0
    assert result2.skipped == 10  # 6 实体 + 2 事件 + 2 文档


def test_index_writes_file_index(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    index_vault("test_novel_001", FIXTURE)
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    count = conn.execute("SELECT COUNT(*) FROM file_index").fetchone()[0]
    conn.close()
    assert count >= 8  # 6 实体 + 2 文档（+2 事件 = 10）


def test_index_file_single_returns_true(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    indexed = index_file(
        "test_novel_001", FIXTURE / "02_人物" / "char_aaa111李云.md"
    )
    assert indexed is True
    # 二次索引（hash 相同）→ 跳过
    indexed2 = index_file(
        "test_novel_001", FIXTURE / "02_人物" / "char_aaa111李云.md"
    )
    assert indexed2 is False


def test_index_file_unknown_dir_returns_false(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    # 未知目录的文件 → False
    fake = tmp_path / "99_未知" / "x.md"
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_text("---\nid: x\n---\n", encoding="utf-8")
    assert index_file("test_novel_001", fake) is False


def test_index_validates_and_persists_entity(tmp_path, monkeypatch):
    """Pydantic 校验后落库的数据形状正确（硬约束 3：强校验）"""
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    index_vault("test_novel_001", FIXTURE)
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id, entity_type, name, aliases, importance, status, content_hash "
        "FROM entities_index WHERE id = ?",
        ("char_aaa111",),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["entity_type"] == "character"
    assert row["name"] == "李云"
    assert json.loads(row["aliases"]) == ["李少侠", "云公子"]
    assert row["importance"] == 9
    assert row["status"] == "alive"
    assert row["content_hash"] is not None and len(row["content_hash"]) == 32  # md5


def test_index_persists_event_and_document(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    index_vault("test_novel_001", FIXTURE)
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    conn.row_factory = sqlite3.Row
    ev = conn.execute(
        "SELECT name, event_type, time_label, era FROM events_index WHERE id = ?",
        ("evt_mmm001",),
    ).fetchone()
    doc = conn.execute(
        "SELECT title, doc_type, chapter_number, volume FROM documents_index WHERE id = ?",
        ("chap_001",),
    ).fetchone()
    conn.close()
    assert ev is not None and ev["name"] == "李云拜师"
    assert ev["event_type"] == "meeting"
    assert ev["time_label"] == "建安十三年春"
    assert doc is not None and doc["title"] == "第一章 穿越"
    assert doc["chapter_number"] == 1
