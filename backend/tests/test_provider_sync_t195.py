"""T-195：供应商目录自动同步 + 前端只吃后端那一份。

覆盖任务书写明的 e..j（前端 a..d 在 vitest 里，见
ui-frontend/src/components/ai/__tests__/ModelManagerModal.t195.test.tsx）：

e. 上游新增 1 家 ⇒ 合并结果多 1 家且 needs_review=True
f. 上游改 api ⇒ 我们的覆盖层不被覆盖，但出 diff 记录
g. 上游删某家 ⇒ 条目仍保留且标 removed_upstream=True（绝不自动删除）
h. 同步失败（网络桩）⇒ 目录不变、CLI 退出码非 0、错误中性
i. 离线：有磁盘缓存时无网络也能出目录
j. 一致性闸门：前端没有第二份供应商表，下拉只映射后端返回

全部用例不发网络请求。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Dict, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import provider_catalog as pc
from app.services import provider_sync as ps

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SRC = REPO_ROOT / "ui-frontend" / "src"


def _fake_upstream(count: int = 60, overrides: Dict[str, dict] | None = None) -> Dict[str, ps.UpstreamProvider]:
    """合成一份"可信规模"的上游快照：默认 60 家假 id，再叠加指定条目。"""
    raw: Dict[str, dict] = {}
    for i in range(count):
        raw[f"fake-provider-{i:03d}"] = {
            "id": f"fake-provider-{i:03d}",
            "name": f"Fake Provider {i}",
            "env": [f"FAKE_{i}_API_KEY"],
            "api": f"https://fake-{i}.example.com/v1",
            "doc": f"https://fake-{i}.example.com/docs",
            "npm": "@fake/sdk",
            "models": {"m1": {}, "m2": {}},
        }
    for pid, data in (overrides or {}).items():
        raw[pid] = {"id": pid, **data}
    return ps.normalize_upstream(raw)


def _ids(providers: List[dict]) -> List[str]:
    return [str(p.get("id")) for p in providers]


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")
    return TestClient(mini)


@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    """把缓存路径指到临时目录：测试永不碰仓库里的 backend/data。"""
    target = tmp_path / "provider-upstream.json"
    monkeypatch.setattr(ps, "upstream_cache_path", lambda: target)
    return target


# --------------------------------------------------------------------- e
def test_e_upstream_new_provider_is_added_and_flagged():
    """上游新增 1 家 ⇒ 合并结果多 1 家，且 needs_review=True（分类/中文名不猜）。"""
    upstream = _fake_upstream(overrides={
        "brandnew-ai": {
            "name": "BrandNew AI",
            "env": ["BRANDNEW_API_KEY"],
            "api": "https://api.brandnew.example.com/v1",
            "doc": "https://docs.brandnew.example.com",
            "models": {"nb-1": {}},
        },
    })
    report = ps.merge(upstream)
    ids = _ids(report["providers"])

    assert pc.PROVIDERS.keys().isdisjoint(ids) is False  # 覆盖层还在
    assert len(report["providers"]) == len(pc.PROVIDERS) + len(upstream)
    assert "brandnew-ai" in ids
    added_ids = [a["id"] for a in report["added"]]
    assert "brandnew-ai" in added_ids

    entry = next(p for p in report["providers"] if p["id"] == "brandnew-ai")
    assert entry["needs_review"] is True
    assert entry["category"] == ""          # 不猜分类
    assert entry["overlay"]["zh_name"] == ""  # 不猜中文名
    assert entry["base_url"] == "https://api.brandnew.example.com/v1"
    assert entry["key_env"] == "BRANDNEW_API_KEY"

    # 覆盖层里的老条目一个都不能少
    for pid in ("openai", "deepseek", "zhipu", "agnes", "custom", "ollama"):
        assert pid in ids, pid


# --------------------------------------------------------------------- f
def test_f_upstream_api_change_only_produces_diff():
    """上游改 api ⇒ 我们的覆盖层不被覆盖，但出 diff 记录。"""
    ours = pc.get_provider("deepseek")
    assert ours is not None
    our_api = ours.upstream.api
    upstream = _fake_upstream(overrides={
        "deepseek": {
            "name": "DeepSeek",
            "env": [ours.key_env],
            "api": "https://api.deepseek.com/CHANGED-BY-UPSTREAM",
            "doc": ours.docs_url,
            "models": {},
        },
    })
    report = ps.merge(upstream)
    merged = next(p for p in report["providers"] if p["id"] == "deepseek")

    # 我们的地址没被上游改写
    assert merged["upstream"]["api"] == our_api
    assert merged["overlay"] == pc.entry_payload(ours)["overlay"]
    assert our_api not in merged["upstream"]["api"] or merged["upstream"]["api"] == our_api

    # diff 记录必须出现，且写明两边
    diff = [d for d in report["changed"] if d["id"] == "deepseek" and d["field"] == "api"]
    assert len(diff) == 1, report["changed"][:5]
    assert diff[0]["ours"] == our_api
    assert diff[0]["upstream"] == "https://api.deepseek.com/CHANGED-BY-UPSTREAM"

    # 合并结果里 deepseek 的对外地址仍是我们的（没被覆盖）
    assert merged["base_url"] == pc.resolve_base_url("deepseek", "auto")

    # 目录本体一个字节都没动
    assert pc.get_provider("deepseek").upstream.api == our_api


# --------------------------------------------------------------------- g
def test_g_upstream_deleted_provider_is_kept_and_flagged():
    """上游删某家 ⇒ 条目仍保留且标 removed_upstream=True（绝不自动删除）。"""
    upstream = _fake_upstream()  # 60 家假 id，完全没有 kimi
    report = ps.merge(upstream)
    ids = _ids(report["providers"])

    assert "kimi" in ids, "上游删除不得让条目消失"
    assert "kimi" in pc.PROVIDERS, "目录本体不得被删"
    entry = next(p for p in report["providers"] if p["id"] == "kimi")
    assert entry["removed_upstream"] is True
    assert any(r["id"] == "kimi" for r in report["removed"])

    # 上游抖动（家数异常少）时不许大面积标"已删除"：低于可信下限一律不标
    thin = ps.normalize_upstream({"deepseek": {"id": "deepseek", "name": "DeepSeek", "api": "x"}})
    thin_report = ps.merge(thin)
    assert thin_report["removed"] == []
    assert not any("removed_upstream" in p for p in thin_report["providers"])


# --------------------------------------------------------------------- h
def test_h_sync_failure_keeps_catalog_and_returns_neutral_error(isolated_cache, client, monkeypatch):
    """同步失败 ⇒ 目录不变、缓存不写、错误中性。"""
    before = client.get("/api/ai/providers").json()["data"]["providers"]

    def boom(*_a, **_kw):
        raise ps.UpstreamFetchError(ps.NEUTRAL_FETCH_ERROR)

    monkeypatch.setattr(ps, "fetch_upstream", boom)

    report = ps.sync(fetcher=lambda: boom())
    assert report["ok"] is False
    assert report["cache_written"] is False
    assert not isolated_cache.exists()

    message = str(report["error"])
    assert message == ps.NEUTRAL_FETCH_ERROR
    for leak in ("http", "models.dev", "Traceback", "500", "429"):
        assert leak not in message, leak

    after = client.get("/api/ai/providers").json()["data"]["providers"]
    assert before == after

    # 端点同样：失败时 code=1 + 中性文案，目录不变
    resp = client.post("/api/ai/providers/sync")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 1
    assert body["message"] == ps.NEUTRAL_FETCH_ERROR


def test_h_cli_exit_code_is_non_zero_on_failure(monkeypatch, capsys):
    """CLI：上游桩失败时退出码非 0，打印中性文案。"""
    script = REPO_ROOT / "backend" / "scripts" / "sync_providers.py"
    spec = importlib.util.spec_from_file_location("sync_providers_cli_t195", script)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    def boom(timeout=None):  # noqa: ANN001 - 与 fetch_upstream 的签名对齐
        raise ps.UpstreamFetchError(ps.NEUTRAL_FETCH_ERROR)

    monkeypatch.setattr(ps, "fetch_upstream", boom)
    code = module.main(["--dry-run"])
    out = capsys.readouterr().out
    assert code == 1
    assert ps.NEUTRAL_FETCH_ERROR in out
    assert "http" not in out.lower()


# --------------------------------------------------------------------- i
def test_i_offline_uses_disk_cache_without_network(isolated_cache, monkeypatch):
    """离线：有磁盘缓存时不需要网络也能出目录（含上游新增项）。"""
    upstream = _fake_upstream(count=40, overrides={
        "offline-extra": {
            "name": "Offline Extra",
            "env": ["OFFLINE_API_KEY"],
            "api": "https://api.offline.example.com/v1",
            "models": {},
        },
    })
    ps.save_cached_snapshot(upstream, path=isolated_cache)
    assert isolated_cache.exists()

    def no_network(*_a, **_kw):
        raise AssertionError("离线模式不得发网络请求")

    monkeypatch.setattr(ps, "fetch_upstream", no_network)
    monkeypatch.setattr(ps, "normalize_upstream", ps.normalize_upstream)  # 保持真实实现

    merged = ps.merged_catalog("auto")
    ids = _ids(merged["providers"])
    assert merged["sync"]["cache_present"] is True
    assert merged["sync"]["source"] == "cache"
    assert len(ids) > len(pc.PROVIDERS)
    assert "offline-extra" in ids

    # 缓存文件不进版本库（.gitignore 必须覆盖它）
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "provider-upstream.json" in gitignore


def test_i_cache_survives_corrupt_file(isolated_cache):
    """缓存损坏 ⇒ 当作没有缓存，不抛、不编数据。"""
    isolated_cache.write_text("{不是 JSON", encoding="utf-8")
    assert ps.load_cached_snapshot(isolated_cache) is None
    merged = ps.merged_catalog("auto", snapshot=None)
    assert merged["sync"]["cache_present"] is False
    assert len(merged["providers"]) == len(pc.PROVIDERS)


def test_i_endpoint_serves_merged_catalog_from_cache(isolated_cache, client):
    """端点读缓存：上游新增项出现在下拉数据里，并带 needs_review。"""
    upstream = _fake_upstream(count=40, overrides={
        "cache-only-new": {
            "name": "Cache Only New",
            "env": ["CACHE_ONLY_KEY"],
            "api": "https://api.cache-only.example.com/v1",
            "models": {},
        },
    })
    ps.save_cached_snapshot(upstream, path=isolated_cache)
    data = client.get("/api/ai/providers").json()["data"]
    by_id = {p["id"]: p for p in data["providers"]}
    assert by_id["cache-only-new"]["needs_review"] is True
    assert data["sync"]["cache_present"] is True
    assert data["total"] == len(data["providers"])


# --------------------------------------------------------------------- j
def test_j_frontend_has_no_second_provider_table():
    """一致性闸门（源码侧）：前端不许自有一份供应商表。"""
    # 判据只盯「供应商表」本身，不盯输入框占位符：
    # 占位符 https://api.example.com/v1 属 UI 提示文案，不是地址真源
    # （早前用 "https://api." 当 token 会把占位符误判成违规 —— T-195 自查时修正）。
    must_not_contain = {
        "components/ai/ModelManagerModal.tsx": (
            "PROVIDER_PRESETS", "providerDefaultBaseUrl", "PROVIDER_BASE_URLS",
            "'agnes': {", "\"agnes\": {",
        ),
        "views/ai-tools/ModelConfig.tsx": (
            "PROVIDER_PRESETS", "providerDefaultBaseUrl", "PROVIDER_BASE_URLS",
            "'agnes': {", "\"agnes\": {",
        ),
        "data/providerPresets.ts": (
            "PROVIDER_PRESETS", "providerDefaultBaseUrl", "PROVIDER_BASE_URLS",
            "'agnes': {", "\"agnes\": {",
        ),
    }
    for relative, banned in must_not_contain.items():
        source = (FRONTEND_SRC / relative).read_text(encoding="utf-8")
        for token in banned:
            assert token not in source, f"{relative} 仍带着本地供应商表痕迹：{token}"

    # 下拉必须来自后端端点
    modal = (FRONTEND_SRC / "components" / "ai" / "ModelManagerModal.tsx").read_text(encoding="utf-8")
    assert "useProviderCatalog" in modal
    api_module_src = (FRONTEND_SRC / "api" / "providers.ts").read_text(encoding="utf-8")
    assert "/ai/providers" in api_module_src


def test_j_backend_and_frontend_sets_match(isolated_cache, client):
    """一致性闸门（数据侧）：后端返回的集合就是前端唯一可见的集合。

    前端把端点返回的 providers 原样映射成下拉项（源码断言见上一条），
    所以"两边集合相等"等价于：端点返回什么，界面就有什么。这里钉住端点侧，
    并把 items 的唯一 id 集合与 count 对齐，防"多算少给"。
    """
    upstream = _fake_upstream(count=40, overrides={
        "gate-new": {"name": "Gate New", "env": ["GATE_KEY"], "api": "https://gate.example.com/v1", "models": {}},
    })
    ps.save_cached_snapshot(upstream, path=isolated_cache)
    data = client.get("/api/ai/providers").json()["data"]
    ids = [p["id"] for p in data["providers"]]
    assert len(ids) == len(set(ids)), "端点返回了重复 id"
    assert data["total"] == len(ids) == len(set(ids))
    # 覆盖层全集 + 上游新增全集，一个不少一个不多
    expected = set(pc.PROVIDERS) | set(upstream)
    assert set(ids) == expected
    # 每家都必须有可视化需要的字段（前端不许再补表）
    for item in data["providers"]:
        assert item["name"] and isinstance(item["name"], str)
        assert "base_url" in item and "base_urls" in item
        assert "requires_key" in item
