"""M1 T7: 新 /api/world-model/* API 测试 + M1 集成验收。

验证：
1. GET /entities — 返回实体列表（string id）
2. GET /graph — 返回 {nodes, links}（string id，兼容 CharacterGraph3D 消费形状）
3. POST /reindex — 触发 Parser→Indexer→SQLite 重索引
4. M1 集成验收：minimal test vault → Parser → Indexer → SQLite → API 全链路

防御性编程（硬约束 6）：无 db 时返回空，不抛异常。
"""
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.world_model.api import router as world_model_router
from backend.app.world_model.init_db import init_world_model_db

FIXTURE = Path(__file__).parent / "fixtures" / "test_vault" / "test_novel_001"


def _patch_db(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / f"{nid}.db",
    )


def _seed_db(db_path: Path) -> None:
    """直接 SQL 注入 2 实体 + 1 关系（模拟索引后状态）。"""
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, aliases, importance, "
        "status, branch_id) VALUES ('char_aaa111', 'character', '李云', "
        "'[\"李少侠\"]', 9, 'alive', 'main')"
    )
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, importance, status, "
        "branch_id) VALUES ('char_bbb222', 'character', '王雪', 8, 'alive', 'main')"
    )
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, "
        "classification_status, strength, branch_id) VALUES "
        "('rel_001', 'char_aaa111', 'char_bbb222', 'friend', 'classified', 8.0, 'main')"
    )
    conn.commit()
    conn.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    _patch_db(tmp_path, monkeypatch)
    init_world_model_db("test_novel_001", "测试小说")
    _seed_db(tmp_path / "test_novel_001.db")
    app = FastAPI()
    app.include_router(world_model_router, prefix="/api")
    return TestClient(app)


def test_get_entities_returns_string_ids(client):
    resp = client.get("/api/world-model/test_novel_001/entities")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    ents = body["data"]["entities"]
    assert len(ents) == 2
    for e in ents:
        assert isinstance(e["id"], str)  # 新 API：string id（nanoid）
    ids = {e["id"] for e in ents}
    assert ids == {"char_aaa111", "char_bbb222"}


def test_get_entities_filter_by_type(client):
    resp = client.get("/api/world-model/test_novel_001/entities?entity_type=character")
    assert resp.status_code == 200
    assert resp.json()["data"]["total"] == 2
    resp2 = client.get("/api/world-model/test_novel_001/entities?entity_type=location")
    assert resp2.json()["data"]["total"] == 0  # 防御性：无匹配返回空


def test_get_graph_shape(client):
    """graph 形状兼容 CharacterGraph3D.tsx（nodes/links + string id）"""
    resp = client.get("/api/world-model/test_novel_001/graph")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    g = body["data"]
    assert len(g["nodes"]) == 2
    assert len(g["links"]) == 1
    assert isinstance(g["nodes"][0]["id"], str)
    assert isinstance(g["links"][0]["source"], str)
    assert isinstance(g["links"][0]["target"], str)
    link = g["links"][0]
    assert link["relation_type"] == "friend"
    assert link["strength"] == 8.0


def test_get_entities_no_db_returns_empty(tmp_path, monkeypatch):
    """无 world_model.db 时返回空（防御性编程，硬约束 6）"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "no_such.db",
    )
    app = FastAPI()
    app.include_router(world_model_router, prefix="/api")
    c = TestClient(app)
    resp = c.get("/api/world-model/no_such_novel/entities")
    assert resp.status_code == 200
    assert resp.json()["data"]["entities"] == []


def test_reindex_full_chain(tmp_path, monkeypatch):
    """POST /reindex：minimal vault → Parser → Indexer → SQLite 全链路"""
    _patch_db(tmp_path, monkeypatch)
    # 重定向 vault 目录到 fixture
    monkeypatch.setattr(
        "backend.app.world_model.api.get_vault_dir", lambda nid: FIXTURE
    )
    init_world_model_db("test_novel_001", "测试小说")
    app = FastAPI()
    app.include_router(world_model_router, prefix="/api")
    c = TestClient(app)

    resp = c.post("/api/world-model/test_novel_001/reindex")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["entities_indexed"] == 6  # 5 人物 + 1 地点
    assert data["documents_indexed"] == 2  # 2 章节
    assert data["events_indexed"] == 2  # 2 事件
    assert data["errors"] == []

    # 验证索引后能查到
    resp2 = c.get("/api/world-model/test_novel_001/entities")
    assert resp2.json()["data"]["total"] == 6
    resp3 = c.get("/api/world-model/test_novel_001/graph")
    # 6 实体节点；关系数取决于 fixture（fixture 无 relationships md，故 0 links）
    assert len(resp3.json()["data"]["nodes"]) == 6


def test_m1_integration_acceptance(tmp_path, monkeypatch):
    """M1 集成验收：vault → Parser → Indexer → SQLite → API 全链路闭环"""
    _patch_db(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "backend.app.world_model.api.get_vault_dir", lambda nid: FIXTURE
    )
    init_world_model_db("test_novel_001", "测试小说")
    app = FastAPI()
    app.include_router(world_model_router, prefix="/api")
    c = TestClient(app)

    # 1. reindex（Parser → Indexer → SQLite）
    r1 = c.post("/api/world-model/test_novel_001/reindex")
    assert r1.json()["code"] == 0
    idx = r1.json()["data"]
    assert idx["entities_indexed"] + idx["documents_indexed"] + idx["events_indexed"] == 10

    # 2. 查询实体
    r2 = c.get("/api/world-model/test_novel_001/entities")
    assert r2.json()["data"]["total"] == 6

    # 3. 查询 graph
    r3 = c.get("/api/world-model/test_novel_001/graph")
    assert len(r3.json()["data"]["nodes"]) == 6

    # 4. 幂等：二次 reindex 全跳过
    r4 = c.post("/api/world-model/test_novel_001/reindex")
    assert r4.json()["data"]["entities_indexed"] == 0
    assert r4.json()["data"]["skipped"] == 10


# ============================================================
# M2.4 版本感知图谱 API 测试
# ============================================================


def test_get_graph_with_version_param(client):
    """M2.4：?version=1 触发 version 视图，meta.view='version', history_precision='mixed'。"""
    resp = client.get("/api/world-model/test_novel_001/graph?version=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    meta = body["data"]["meta"]
    assert meta["view"] == "version"
    assert meta["history_precision"] == "mixed"
    assert meta["version"] == 1
    assert meta["relationship_versioning"] is False


def test_get_graph_backward_compatible(client):
    """M2.4：无参数等价旧行为（current 视图），node 含 entity_type 不含旧 type 字段。"""
    resp = client.get("/api/world-model/test_novel_001/graph")
    body = resp.json()
    meta = body["data"]["meta"]
    assert meta["view"] == "current"
    assert meta["history_precision"] == "exact"
    node = body["data"]["nodes"][0]
    assert "entity_type" in node  # 新字段（M2.4）
    assert "type" not in node  # 旧字段已移除（breaking change，前端 T4 适配）
    assert "attributes" in node  # 新增字段


def test_get_graph_chapter_param(client):
    """M2.4：?at_chapter=5 触发 chapter 视图，history_precision='chapter'。"""
    resp = client.get("/api/world-model/test_novel_001/graph?at_chapter=5")
    body = resp.json()
    meta = body["data"]["meta"]
    assert meta["view"] == "chapter"
    assert meta["history_precision"] == "chapter"
    assert meta["at_chapter"] == 5
