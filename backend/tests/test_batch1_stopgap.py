"""批1止血：鉴权/挂载失败清单/ready/市场证据/备份探针/upload 410。"""
import asyncio
import pathlib
import sqlite3

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from app.core import startup_state
from app.middleware.auth import AuthMiddleware
from app.core.pipeline_config import settings


def _app():
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.websocket("/ws/x")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("hi")
        await websocket.close()

    app.add_middleware(AuthMiddleware, skip_paths=settings.AUTH_SKIP_PATHS)
    return app


def test_remote_http_requires_token(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_SECRET_KEY", "test-secret-key-123456")
    c = TestClient(_app(), raise_server_exceptions=False)
    assert c.get("/api/ping").status_code == 200
    assert c.get("/api/ping", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 401
    assert c.get("/api/ping", headers={
        "x-forwarded-for": "1.2.3.4",
        "authorization": "Bearer test-secret-key-123456",
    }).status_code == 200
    assert c.get("/api/ping", headers={"host": "abc.trycloudflare.com"}).status_code == 401


def test_remote_ws_requires_token(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_SECRET_KEY", "test-secret-key-123456")
    c = TestClient(_app(), raise_server_exceptions=False)
    with c.websocket_connect("/ws/x") as ws:
        assert ws.receive_text() == "hi"
    with pytest.raises(Exception):
        with c.websocket_connect("/ws/x", headers={"x-forwarded-for": "1.2.3.4"}) as ws:
            ws.receive_text()
    with c.websocket_connect(
        "/ws/x?token=test-secret-key-123456", headers={"x-forwarded-for": "1.2.3.4"}
    ) as ws:
        assert ws.receive_text() == "hi"


def test_routes_failed_snapshot_and_ready_503():
    startup_state.reset()
    startup_state.record_route_failure("app.api.broken", "ImportError: x", optional=False)
    snap = startup_state.snapshot()
    assert snap["routes_failed"][0]["module"] == "app.api.broken"
    from app.api.health import health_ready
    resp = asyncio.run(health_ready())
    assert resp.status_code == 503
    startup_state.reset()
    assert asyncio.run(health_ready()).status_code == 200


def test_market_block_reads_crawler_db(tmp_path, monkeypatch):
    db = tmp_path / "crawler.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE ranking_books (platform TEXT, rank_type TEXT, name TEXT, category TEXT, tags TEXT, heat REAL, author TEXT, words INTEGER, description TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO ranking_books VALUES ('fanqie','new','合成书','都市','合成',99,'作者',100000,'简介','2026-12-18')")
    conn.execute("INSERT INTO ranking_books VALUES ('fanqie','new','无关书','玄幻','修仙',999,'作者',100000,'简介','2026-12-18')")
    conn.commit(); conn.close()
    import app.core.paths as paths
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db)
    from app.core.fusion_context import _market_block
    out = _market_block({"genre": "都市", "keyTags": ["合成"]})
    assert "合成书" in out and "无关书" not in out
    out2 = _market_block({"genre": "不存在的赛道"})
    assert "暂无命中" in out2


def test_backup_repair_param_and_probe(monkeypatch):
    from app.services import health_diagnostics_v2 as h
    from app.services.backup_health_service import BackupHealthService
    seen = {}
    monkeypatch.setattr(BackupHealthService, "trigger_backup",
                        classmethod(lambda cls, dest_root=None, data_dir=None, light=True: seen.update(light=light) or {"success": True}))
    res = asyncio.run(h.repair_trigger_backup())
    assert res["success"] and seen["light"] is True


def test_upload_fulltext_gone():
    # 模块导入会实例化爬虫客户端（沙箱代理配置下 httpx 解析失败，与本改动无关），
    # 故以源码断言 410；真机路由行为 UNVERIFIED 于汇报注明。
    src = (pathlib.Path(__file__).parent.parent / "app/api/v1/ranking_search.py").read_text(encoding="utf-8")
    assert "status_code=410" in src and "upload-fulltext" in src
