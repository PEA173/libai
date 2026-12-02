"""M1 T6: legacy 兼容层测试。

验证 legacy_compat 返回旧 WorldEntity/WorldRelationship 形状（id: number），
通过 legacy_id_map 把新 nanoid 映射回旧 INTEGER id，使旧前端零改动。

防御性编程（硬约束 6）：无 db 时返回空，不抛异常。
"""
import sqlite3
from pathlib import Path

import pytest

from backend.app.world_model.legacy_compat import (
    legacy_get_entities,
    legacy_get_relationships,
    legacy_get_graph,
    legacy_get_stats,
)
from backend.app.world_model.init_db import init_world_model_db


def _setup_migrated_db(tmp_path, monkeypatch):
    """模拟迁移后状态：entities_index + relationships + legacy_id_map。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / f"{nid}.db",
    )
    init_world_model_db("test_novel_001", "测试小说")
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, aliases, importance, "
        "status, branch_id) VALUES ('char_000000000001', 'character', '李云', "
        "'[\"李少侠\"]', 9, 'alive', 'main')"
    )
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, importance, status, "
        "branch_id) VALUES ('char_000000000002', 'character', '王雪', 8, 'alive', 'main')"
    )
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, "
        "classification_status, strength, branch_id) VALUES "
        "('rel_000000000001', 'char_000000000001', 'char_000000000002', 'friend', "
        "'classified', 8.0, 'main')"
    )
    conn.execute(
        "INSERT INTO legacy_id_map (old_table, old_id, new_id, entity_type) VALUES "
        "('world_entities', '1', 'char_000000000001', 'character')"
    )
    conn.execute(
        "INSERT INTO legacy_id_map (old_table, old_id, new_id, entity_type) VALUES "
        "('world_entities', '2', 'char_000000000002', 'character')"
    )
    conn.execute(
        "INSERT INTO legacy_id_map (old_table, old_id, new_id, entity_type) VALUES "
        "('world_relationships', '1', 'rel_000000000001', 'relationship')"
    )
    conn.commit()
    conn.close()


def test_legacy_get_entities_returns_number_ids(tmp_path, monkeypatch):
    _setup_migrated_db(tmp_path, monkeypatch)
    entities = legacy_get_entities("test_novel_001")
    assert len(entities) == 2
    ids = {e["id"] for e in entities}
    assert ids == {1, 2}  # 旧 INTEGER id（经 legacy_id_map 反查）
    for e in entities:
        assert isinstance(e["id"], int)  # 旧前端契约：id: number
        assert "name" in e and "entity_type" in e and "importance" in e


def test_legacy_get_entities_shape(tmp_path, monkeypatch):
    """返回旧 WorldEntity 形状（兼容 worldviewMap.ts 类型）"""
    _setup_migrated_db(tmp_path, monkeypatch)
    entities = legacy_get_entities("test_novel_001")
    e = next(e for e in entities if e["id"] == 1)
    assert e["name"] == "李云"
    assert e["entity_type"] == "character"
    assert e["importance"] == 9
    assert e["aliases"] == ["李少侠"]
    assert e["novel_id"] == "test_novel_001"


def test_legacy_get_relationships_returns_number_ids(tmp_path, monkeypatch):
    _setup_migrated_db(tmp_path, monkeypatch)
    rels = legacy_get_relationships("test_novel_001")
    assert len(rels) == 1
    r = rels[0]
    assert r["id"] == 1
    assert r["source_id"] == 1
    assert r["target_id"] == 2
    assert isinstance(r["source_id"], int) and isinstance(r["target_id"], int)
    assert r["relation_type"] == "friend"


def test_legacy_get_graph_shape(tmp_path, monkeypatch):
    """graph 形状兼容 CharacterGraph3D.tsx（nodes/links + number id）"""
    _setup_migrated_db(tmp_path, monkeypatch)
    graph = legacy_get_graph("test_novel_001")
    assert set(graph.keys()) >= {"nodes", "links"}
    assert len(graph["nodes"]) == 2
    assert len(graph["links"]) == 1
    assert isinstance(graph["nodes"][0]["id"], int)
    assert isinstance(graph["links"][0]["source"], int)
    assert isinstance(graph["links"][0]["target"], int)


def test_legacy_returns_empty_when_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时返回空（防御性编程，硬约束 6）"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "nonexistent.db",
    )
    assert legacy_get_entities("no_such_novel") == []
    assert legacy_get_relationships("no_such_novel") == []
    graph = legacy_get_graph("no_such_novel")
    assert graph == {"nodes": [], "links": []}


def test_legacy_entity_without_legacy_map_gets_synthetic_id(tmp_path, monkeypatch):
    """无 legacy_id_map 映射的新实体 → 稳定负 id（不与真实旧 id 冲突）"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / f"{nid}.db",
    )
    init_world_model_db("test_novel_001", "测试小说")
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id) VALUES "
        "('char_newpost123', 'character', '新角色', 'main')"
    )
    conn.commit()
    conn.close()
    entities = legacy_get_entities("test_novel_001")
    assert len(entities) == 1
    assert isinstance(entities[0]["id"], int)
    assert entities[0]["id"] < 0  # 合成负 id
    # 稳定：二次调用同 id
    entities2 = legacy_get_entities("test_novel_001")
    assert entities2[0]["id"] == entities[0]["id"]


# ============================================================
# M1.5: 增强 — 过滤参数 + stats
# ============================================================

def test_legacy_get_entities_filter_by_type(tmp_path, monkeypatch):
    """entity_type 过滤：只返回匹配类型的实体"""
    _setup_migrated_db(tmp_path, monkeypatch)
    # 额外插入一个 location 实体
    conn = sqlite3.connect(tmp_path / "test_novel_001.db")
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id) VALUES "
        "('loc_000000000001', 'location', '青云山', 'main')"
    )
    conn.commit()
    conn.close()

    all_entities = legacy_get_entities("test_novel_001")
    assert len(all_entities) == 3  # 2 character + 1 location

    chars = legacy_get_entities("test_novel_001", entity_type="character")
    assert len(chars) == 2
    for e in chars:
        assert e["entity_type"] == "character"

    locs = legacy_get_entities("test_novel_001", entity_type="location")
    assert len(locs) == 1
    assert locs[0]["name"] == "青云山"


def test_legacy_get_entities_search(tmp_path, monkeypatch):
    """search 过滤：按 name/aliases 模糊搜索"""
    _setup_migrated_db(tmp_path, monkeypatch)
    # 搜名字
    results = legacy_get_entities("test_novel_001", search="李")
    assert len(results) == 1
    assert results[0]["name"] == "李云"

    # 搜别名
    results = legacy_get_entities("test_novel_001", search="少侠")
    assert len(results) == 1
    assert results[0]["name"] == "李云"

    # 无匹配
    results = legacy_get_entities("test_novel_001", search="不存在的名字")
    assert len(results) == 0


def test_legacy_get_stats(tmp_path, monkeypatch):
    """legacy_get_stats 返回旧 WorldviewStats 形状"""
    _setup_migrated_db(tmp_path, monkeypatch)
    stats = legacy_get_stats("test_novel_001")
    assert stats["total_entities"] == 2
    assert stats["total_relationships"] == 1
    assert stats["entity_counts"]["character"] == 2
    # timeline/layers 新库无等价表，返回 0
    assert stats["total_timeline_events"] == 0
    assert stats["total_layers"] == 0


def test_legacy_get_stats_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时 stats 返回全零默认值"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "nonexistent.db",
    )
    stats = legacy_get_stats("no_such_novel")
    assert stats["total_entities"] == 0
    assert stats["total_relationships"] == 0
    assert stats["entity_counts"] == {}
