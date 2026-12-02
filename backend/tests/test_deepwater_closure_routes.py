import pytest
from fastapi.testclient import TestClient
from app.main import app, _mount_deferred_routers
import asyncio

@pytest.fixture(scope="module")
def client():
    # 确保挂载全部延迟路由
    asyncio.run(_mount_deferred_routers())
    with TestClient(app) as c:
        yield c

def test_three_tier_outline_endpoints(client):
    """验证三层大纲校验与分块端点"""
    resp_verify = client.get("/api/creative/three-tier-outline/verify/test_novel")
    assert resp_verify.status_code in [200, 500]  # 确保不是 404
    assert resp_verify.status_code != 404

    resp_chunk = client.post("/api/creative/three-tier-outline/breakdown-chunk", json={
        "novel_id": "test_novel",
        "chunk_id": "c1",
        "chunk_causal_story": "遭遇打压绝境反击",
        "start_chapter": 1,
        "chapter_count": 3
    })
    assert resp_chunk.status_code != 404

def test_information_gap_secret_alias(client):
    """验证知情差沙盘别名端点"""
    resp = client.post("/api/creative/info-gap/secret", json={
        "novel_id": "test_novel",
        "title": "绝密身世",
        "secret_content": "主角非凡身世",
        "origin_chapter": 1,
        "severity": "high"
    })
    assert resp.status_code != 404

def test_dreaming_engine_aliases(client):
    """验证梦境推演别名端点"""
    resp_list = client.get("/api/creative/dreaming/list/test_novel")
    assert resp_list.status_code != 404

def test_production_bible_aliases(client):
    """验证故事圣经编译与导出端点"""
    resp_compile = client.get("/api/creative/bible/compile/test_novel")
    assert resp_compile.status_code != 404

    resp_zip = client.post("/api/creative/bible/export-zip", json={"novel_id": "test_novel"})
    assert resp_zip.status_code != 404

def test_platform_presets_endpoints(client):
    """验证网文平台风格预设端点"""
    resp_list = client.get("/api/creative/platform-presets")
    assert resp_list.status_code == 200
    data = resp_list.json().get("data", {}).get("presets", [])
    assert len(data) >= 5

    resp_apply = client.post("/api/creative/platform-presets/apply", json={
        "preset_id": "fanqie_burst",
        "novel_id": "test_novel"
    })
    assert resp_apply.status_code == 200

def test_mobile_network_ips_alias(client):
    """验证移动端 IP 列表别名端点"""
    resp = client.get("/api/settings/mobile/ips")
    assert resp.status_code == 200
    assert "ips" in resp.json().get("data", {})

def test_ranking_endpoints_without_v1(client):
    """验证排行榜不带 v1 的兼容端点"""
    resp = client.get("/api/ranking/platform-timestamps")
    assert resp.status_code != 404

def test_ollama_hardware_wizard_alias(client):
    """验证显存向导别名端点"""
    resp = client.get("/api/ollama/hardware-wizard")
    assert resp.status_code != 404
