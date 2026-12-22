"""T-445 远程访问：后端静态托管 / 预压缩 / SSE 不缓冲 的守卫测试。

不连真隧道：用临时 dist 目录验证托管行为本身（缓存头、预压缩变体、SPA 回退、
接口优先、SSE 头），隧道侧的数字见 docs/T-445-远程访问优化.md。
"""
import gzip
import json

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from starlette.testclient import TestClient


@pytest.fixture()
def dist_dir(tmp_path, monkeypatch):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    asset = (root / "assets" / "app-1a2b3c4d.js").write_text("console.log('hi');" * 40, encoding="utf-8")
    raw = (root / "assets" / "app-1a2b3c4d.js").read_bytes()
    (root / "assets" / "app-1a2b3c4d.js.gz").write_bytes(gzip.compress(raw))
    (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (root / "logo.png").write_bytes(b"\x89PNG-fake-logo")
    monkeypatch.setenv("LZH_WEB_DIST", str(root))
    monkeypatch.delenv("LZH_WEB_STATIC", raising=False)
    return root


def _build_app() -> FastAPI:
    from app.core.remote_web import install_remote_web

    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/missing")
    async def missing():
        return {"ok": True}

    @app.get("/api/stream")
    async def stream():
        async def gen():
            for i in range(3):
                yield f"data: {i}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    install_remote_web(app, enable_static=True)
    return app


@pytest.fixture()
def client(dist_dir):
    with TestClient(_build_app()) as c:
        yield c


def test_root_serves_index_without_cache(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "id=root" in res.text
    assert "no-store" in res.headers["cache-control"]


def test_spa_deep_link_falls_back_to_index(client):
    res = client.get("/bookshelf/42", headers={"accept": "text/html"})
    assert res.status_code == 200
    assert "id=root" in res.text


def test_hashed_asset_is_immutable(client):
    res = client.get("/assets/app-1a2b3c4d.js")
    assert res.status_code == 200
    assert "immutable" in res.headers["cache-control"]
    assert "javascript" in res.headers["content-type"]


def test_unhashed_public_asset_revalidates_every_time(client):
    # logo.png/favicon 这类无哈希公共文件升级会换内容：必须 no-cache 每次校验，
    # 不能给 max-age（2026-12-22 安装版升级后旧 logo 继续显示的根因）。
    for path in ("/logo.png", "/favicon.svg"):
        res = client.get(path)
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-cache"
        etag = res.headers.get("etag")
        assert etag
        again = client.get(path, headers={"if-none-match": etag})
        assert again.status_code == 304


def test_precompressed_gzip_variant_served(client):
    res = client.get("/assets/app-1a2b3c4d.js", headers={"accept-encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    assert b"console.log" in res.content


def test_api_paths_are_not_swallowed_by_static_host(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_unknown_asset_returns_404_not_index(client):
    res = client.get("/assets/not-exist.js")
    assert res.status_code == 404
    assert "id=root" not in res.text


def test_sse_response_gets_no_buffer_header(client):
    res = client.get("/api/stream")
    assert res.status_code == 200
    assert res.headers.get("x-accel-buffering") == "no"
    # 事件逐条送达，没有被攒成一整块
    assert res.text.count("data:") == 3


def test_static_host_disabled_when_env_off(tmp_path, monkeypatch):
    from app.core.remote_web import static_host_enabled

    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text("x", encoding="utf-8")
    monkeypatch.setenv("LZH_WEB_DIST", str(root))

    monkeypatch.setenv("LZH_WEB_STATIC", "off")
    assert static_host_enabled() is False

    monkeypatch.delenv("LZH_WEB_STATIC")
    assert static_host_enabled() is True
