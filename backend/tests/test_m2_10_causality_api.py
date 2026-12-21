# backend/tests/test_m2_10_causality_api.py
"""m2 处置批 B：因果视图端点（events 列表 / causal-view 聚合）+ cache 两端点已砍。"""
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.world_model.init_db import init_world_model_db
from app.world_model.m2_10.causality_api import router


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    # 批1真源后旧 vault 事件经 app.core.paths 路径迁入 timeline_events
    monkeypatch.setattr(
        "app.core.paths.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="novel1", novel_name="测试小说")
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        INSERT INTO events (id, novel_id, branch_id, event_type, description, parent_event_id, story_position)
        VALUES
            ('evt_root', 'novel1', 'main', 'political', '朝堂争端', NULL, '第1章'),
            ('evt_war', 'novel1', 'main', 'war', '边关开战', 'evt_root', '第3章'),
            ('evt_death', 'novel1', 'main', 'death', '主将战死', 'evt_war', '第5章'),
            ('evt_alt', 'novel1', 'what_if', 'war', '平行线开战', 'evt_root', '第3章');
        """
    )
    conn.commit()
    conn.close()
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_list_events_main_branch_only(client):
    r = client.get("/api/m2_10/novel1/events")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["total"] == 3
    assert data["linked_total"] == 2
    # 真源 id 为 timeline_events 整数 id，标题即旧事件描述
    assert [e["description"] for e in data["events"]] == ["朝堂争端", "边关开战", "主将战死"]
    by_desc = {e["description"]: e for e in data["events"]}
    assert by_desc["朝堂争端"]["child_count"] == 1  # what_if 子事件不计入 main
    assert by_desc["主将战死"]["child_count"] == 0


def _event_id(client, desc):
    events = client.get("/api/m2_10/novel1/events").json()["data"]["events"]
    return next(e["id"] for e in events if e["description"] == desc)


def test_causal_view_ancestors_and_descendants(client):
    war_id = _event_id(client, "边关开战")
    r = client.get(f"/api/m2_10/novel1/event/{war_id}/causal-view")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["event"]["description"] == "边关开战"
    assert [e["description"] for e in data["ancestors"]] == ["朝堂争端"]
    assert [e["description"] for e in data["descendants"]] == ["主将战死"]
    assert data["integrity"]["is_valid"] is True


def test_causal_view_root_has_no_ancestors(client):
    root_id = _event_id(client, "朝堂争端")
    r = client.get(f"/api/m2_10/novel1/event/{root_id}/causal-view")
    data = r.json()["data"]
    assert data["ancestors"] == []
    assert [e["description"] for e in data["descendants"]] == ["边关开战", "主将战死"]


def test_causal_view_missing_event_is_404(client):
    r = client.get("/api/m2_10/novel1/event/evt_nope/causal-view")
    assert r.status_code == 404


def test_cache_endpoints_removed(client):
    assert client.get("/api/m2_10/novel1/cache-stats").status_code == 404
    assert (
        client.post("/api/m2_10/novel1/event/evt_war/invalidate-cache").status_code
        == 404
    )


def test_empty_novel_events_is_explicit_empty(tmp_path, monkeypatch):
    db_path = tmp_path / "empty.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/m2_10/brand_new/events")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["events"] == []
    assert data["total"] == 0
