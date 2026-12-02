"""P1-9 creative 长尾插件边界测试。

覆盖：
- 服务解析：B7/Step 5 之后内核入口永不存在，S8（T-311）连那个本地空壳也删了（取不到属性）；
- 本地长尾实现暴露全部 12 个长尾方法；
- 删除族 7 条服务方法：主表删除 + entity_dictionary 软删 + world_model.db 同步；
- 物品轨迹族 5 条服务方法：列表 / 创建 / 更新 / 追加事件 / 删除；
- 至少 3 条已迁路由的 HTTP happy path；
- 1 条错误路径（不存在的物品轨迹追加事件 → 404）；
- 路由直连本地实现 CREATIVE（B5 换注入点后内核服务不再是派发目标）。

测试使用临时 SQLite 数据库与 TestClient，不依赖 8000 端口，也不碰生产 data/vaults。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import creative as creative_api
from app.services.creative_service import CreativeLongTailService, CreativeNotFoundError

_SCHEMA = """
CREATE TABLE characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE outlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL
);
CREATE TABLE world_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE foreshadowings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL
);
CREATE TABLE timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL
);
CREATE TABLE memos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE entity_dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    canonical_name TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

_DELETE_CASES = [
    ("characters", "name", "delete_character"),
    ("outlines", "title", "delete_outline"),
    ("world_settings", "name", "delete_world_setting"),
    ("foreshadowings", "title", "delete_foreshadowing"),
    ("timeline_events", "title", "delete_timeline_event"),
    ("memos", "title", "delete_memo"),
    ("items", "name", "delete_item"),
]

_HTTP_DELETE_CASES = [
    ("characters", "name", "/api/creative/characters/{row_id}"),
    ("memos", "title", "/api/creative/memos/{row_id}"),
    ("items", "name", "/api/creative/items/{row_id}"),
]


@pytest.fixture
def creative_db(tmp_path, monkeypatch):
    """隔离的 app.db + vaults，返回临时 DB 路径。"""
    from app.core import paths

    db_path = tmp_path / "app.db"
    vaults_dir = tmp_path / "vaults"
    vaults_dir.mkdir()
    monkeypatch.setattr(paths, "DATABASE_PATH", db_path)
    monkeypatch.setattr(paths, "VAULTS_DIR", vaults_dir)

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    return db_path


@pytest.fixture
def service(creative_db) -> CreativeLongTailService:
    return CreativeLongTailService()


@pytest.fixture
def client(creative_db) -> TestClient:
    """只挂 creative 路由的最小应用；B7 之后「未 boot」就是唯一形态。"""
    app = FastAPI()
    app.include_router(creative_api.router, prefix="/api")
    with TestClient(app) as test_client:
        yield test_client


def _insert(db_path, table: str, **fields: Any) -> int:
    conn = sqlite3.connect(db_path)
    try:
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        cursor = conn.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
            tuple(fields.values()),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def _scalar(db_path, sql: str, params: tuple = ()) -> Any:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 服务解析 / fallback
# ---------------------------------------------------------------------------
async def test_kernel_service_entry_is_gone() -> None:
    """B7/S8：内核世界已删，S8 连那个恒 None 的本地空壳也删了 —— 属性不复存在。"""
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后域解析点不该再挂在模块上"


def test_local_service_exposes_long_tail_slice() -> None:
    """长尾切片由本地实现提供（原来这条断言挂在 boot 后的内核服务上）。"""
    svc = CreativeLongTailService()
    for method_name in (
        "delete_character",
        "delete_outline",
        "delete_world_setting",
        "delete_foreshadowing",
        "delete_timeline_event",
        "delete_memo",
        "delete_item",
        "list_item_trajectories",
        "create_item_trajectory",
        "update_item_trajectory",
        "append_item_trajectory_event",
        "delete_item_trajectory",
    ):
        assert callable(getattr(svc, method_name)), method_name


# ---------------------------------------------------------------------------
# 删除族：服务方法
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("table,label_column,method_name", _DELETE_CASES)
async def test_delete_service_removes_row(
    service, creative_db, table, label_column, method_name
) -> None:
    row_id = _insert(
        creative_db, table, novel_id="p19-novel", **{label_column: "待删实体"}
    )
    if table == "characters":
        _insert(
            creative_db,
            "entity_dictionary",
            novel_id="p19-novel",
            name="待删实体",
            canonical_name="待删实体",
        )

    result = await getattr(service, method_name)(row_id)

    assert result == {"deleted_id": row_id, "world_model_synced": False}
    assert _scalar(
        creative_db, f"SELECT COUNT(*) FROM {table} WHERE id=?", (row_id,)
    ) == 0
    if table == "characters":
        assert _scalar(
            creative_db,
            "SELECT status FROM entity_dictionary WHERE name='待删实体'",
        ) == "deleted"


async def test_delete_service_missing_row_is_idempotent(service, creative_db) -> None:
    """与迁移前一致：删除不存在的 id 仍返回 success，不抛 404。"""
    result = await service.delete_memo(999999)
    assert result == {"deleted_id": 999999, "world_model_synced": False}


async def test_delete_character_syncs_world_model(service, creative_db) -> None:
    from app.core import paths

    character_id = _insert(creative_db, "characters", novel_id="p19-novel", name="阿宁")
    vault = paths.VAULTS_DIR / "p19-novel"
    vault.mkdir(parents=True)
    wm = sqlite3.connect(vault / "world_model.db")
    try:
        wm.executescript(
            """
            CREATE TABLE entities_index (
                id TEXT PRIMARY KEY,
                name TEXT,
                entity_type TEXT,
                branch_id TEXT
            );
            CREATE TABLE legacy_id_map (
                old_id TEXT,
                old_table TEXT,
                new_id TEXT,
                new_table TEXT
            );
            """
        )
        wm.execute(
            "INSERT INTO entities_index (id, name, entity_type, branch_id) "
            "VALUES ('wm-1', '阿宁', 'character', 'main')"
        )
        wm.execute(
            "INSERT INTO legacy_id_map (old_id, old_table, new_id, new_table) "
            "VALUES (?, 'characters', 'wm-1', 'entities_index')",
            (str(character_id),),
        )
        wm.commit()
    finally:
        wm.close()

    result = await service.delete_character(character_id)

    assert result["world_model_synced"] is True
    wm = sqlite3.connect(vault / "world_model.db")
    try:
        assert wm.execute(
            "SELECT COUNT(*) FROM entities_index WHERE id='wm-1'"
        ).fetchone()[0] == 0
        assert wm.execute(
            "SELECT COUNT(*) FROM legacy_id_map WHERE old_id=?", (str(character_id),)
        ).fetchone()[0] == 0
    finally:
        wm.close()


# ---------------------------------------------------------------------------
# 物品轨迹族：服务方法
# ---------------------------------------------------------------------------
async def test_item_trajectory_service_lifecycle(service, creative_db) -> None:
    created = await service.create_item_trajectory(
        {
            "novel_id": 990001,
            "item_name": "青铜镜",
            "description": "照见旧事",
            "current_holder": "阿宁",
            "current_location": "城南",
            "status": "active",
            "first_chapter": "第1章",
            "last_chapter": "第1章",
        }
    )
    trajectory_id = created["id"]
    assert trajectory_id > 0

    rows = await service.list_item_trajectories(990001)
    assert [row["item_name"] for row in rows] == ["青铜镜"]

    updated = await service.update_item_trajectory(
        trajectory_id, {"current_holder": "沈砚"}
    )
    assert updated == {"id": trajectory_id, "updated": True}

    noop = await service.update_item_trajectory(trajectory_id, {})
    assert noop == {"id": trajectory_id, "updated": False}

    appended = await service.append_item_trajectory_event(
        trajectory_id,
        {
            "chapter": "第3章",
            "holder": "阿宁",
            "location": "渡口",
            "event": "易手",
            "status": "active",
        },
    )
    assert appended == {"id": trajectory_id, "event_count": 1}

    rows = await service.list_item_trajectories(990001)
    row = rows[0]
    assert row["current_holder"] == "阿宁"
    assert row["current_location"] == "渡口"
    assert row["last_chapter"] == "第3章"
    assert "易手" in row["timeline"]

    assert await service.delete_item_trajectory(trajectory_id) == {
        "deleted_id": trajectory_id
    }
    assert await service.list_item_trajectories(990001) == []


async def test_append_event_missing_trajectory_raises_service_error(
    service, creative_db
) -> None:
    with pytest.raises(CreativeNotFoundError):
        await service.append_item_trajectory_event(123456, {"chapter": "第1章"})


# ---------------------------------------------------------------------------
# 路由层：未 boot fallback happy path + 错误路径
# ---------------------------------------------------------------------------
def test_service_is_not_booted_for_fallback_routes(client) -> None:
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后域解析点不该再挂在模块上"


@pytest.mark.parametrize("table,label_column,path_template", _HTTP_DELETE_CASES)
def test_delete_routes_happy_path(client, creative_db, table, label_column, path_template) -> None:
    row_id = _insert(creative_db, table, novel_id="p19-novel", **{label_column: "待删实体"})
    response = client.delete(path_template.format(row_id=row_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 0
    assert body["message"] == "success"
    assert body["data"] == {"deleted_id": row_id, "world_model_synced": False}
    assert _scalar(creative_db, f"SELECT COUNT(*) FROM {table} WHERE id=?", (row_id,)) == 0


def test_item_trajectory_routes_happy_path(client) -> None:
    created = client.post(
        "/api/creative/item-trajectories",
        json={
            "novel_id": 990002,
            "item_name": "青铜镜",
            "description": "照见旧事",
            "current_holder": "阿宁",
            "current_location": "城南",
            "status": "active",
            "first_chapter": "第1章",
            "last_chapter": "第1章",
        },
    )
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body["code"] == 0
    trajectory_id = created_body["data"]["id"]

    listed = client.get("/api/creative/item-trajectories/list", params={"novel_id": 990002})
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"]["total"] == 1

    updated = client.put(
        f"/api/creative/item-trajectories/{trajectory_id}",
        json={"current_holder": "沈砚"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"] == {"id": trajectory_id, "updated": True}

    appended = client.post(
        f"/api/creative/item-trajectories/{trajectory_id}/events",
        json={"chapter": "第3章", "holder": "阿宁", "location": "渡口", "event": "易手"},
    )
    assert appended.status_code == 200, appended.text
    assert appended.json()["data"] == {"id": trajectory_id, "event_count": 1}

    deleted = client.delete(f"/api/creative/item-trajectories/{trajectory_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {"deleted_id": trajectory_id}

    remaining = client.get(
        "/api/creative/item-trajectories/list", params={"novel_id": 990002}
    )
    assert remaining.json()["data"]["total"] == 0


def test_append_event_missing_trajectory_returns_404(client) -> None:
    response = client.post(
        "/api/creative/item-trajectories/999999/events",
        json={"chapter": "第1章"},
    )
    assert response.status_code == 404
    assert "不存在" in response.json()["detail"]


# ---------------------------------------------------------------------------
# 路由层：直连本地实现 CREATIVE（内核服务已随 B7 归零）
# ---------------------------------------------------------------------------
async def test_route_dispatches_to_local_creative_not_kernel(
    monkeypatch, creative_db
) -> None:
    """B7：内核世界已删，路由只能直连本地 CREATIVE。

    断言保持 B5 的强度：本地实现被调到且只被调到一次；内核 getter 连服务都不存在。
    """
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后域解析点连属性都不该在"
    memo_id = _insert(creative_db, "memos", novel_id="p19-novel", title="待删备忘")

    local_calls: List[int] = []
    real_local = creative_api.CREATIVE

    class _LocalSpy:
        async def delete_memo(self, target_id: int) -> Dict[str, Any]:
            local_calls.append(target_id)
            return await real_local.delete_memo(target_id)

    monkeypatch.setattr(creative_api, "CREATIVE", _LocalSpy())
    response = await creative_api.delete_memo(memo_id)

    assert local_calls == [memo_id], "路由必须直连 CREATIVE"
    assert response == {
        "code": 0,
        "message": "success",
        "data": {"deleted_id": memo_id, "world_model_synced": False},
    }
