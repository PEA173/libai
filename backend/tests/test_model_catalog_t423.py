"""T-423：内置提供商模型目录（DSH catalog 快照）。

用户原话：同一提供商、同一 API，**DSH 与我们拉取到的模型数量不同、名称不同**。
本体 `packages/llm/llm-pi-ai/src/discovery.ts` 的规矩：catalog 里有的路线直接读内置
目录、一次网络请求都不发；只有它不认识的路线才联网。这里钉住我们照做之后的四件事：

b. 内置提供商：列表**逐条等于**快照（参数化 deepseek / nvidia / google）；
c. 内置提供商：**不发起任何网络请求**（桩客户端的调用记录必须为空）；
d. 自定义路线：仍走网络（桩返回 3 条就 3 条），失败仍按 reason 分类；
e. 快照带版本号，版本/结构对不上时自检能发现并就地重生成，绝不静默用旧数据。
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.api import model_list_adapters as adapters
from app.core import model_catalog


# ---------------------------------------------------------------- 桩与工具
class _Resp:
    def __init__(self, status_code: int = 200, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("响应没有 JSON 体")
        return self._payload


def _install(monkeypatch, *, response=None, raises=None, sink=None):
    """把 httpx.AsyncClient 换成桩；sink 收集每次实际发出的请求。"""

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, headers=None, params=None, **kwargs):
            if sink is not None:
                sink.append({"url": url, "headers": dict(headers or {})})
            if raises is not None:
                raise raises
            return response

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)


def _run(provider: str, base_url: str = "", api_key: str = "stub-key"):
    import asyncio

    return asyncio.run(adapters.fetch_provider_models(provider, base_url, api_key))


@pytest.fixture()
def no_env(monkeypatch):
    """真实快照用例：确保没有测试专用的环境变量盖住默认落点。"""
    monkeypatch.delenv(model_catalog.DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(model_catalog.SNAPSHOT_ENV, raising=False)
    model_catalog.reset_cache()
    yield
    model_catalog.reset_cache()


@pytest.fixture()
def snapshot(no_env):
    return model_catalog.load_snapshot()


def _fake_dsh_install(root: Path, *, pi_ai_version: str = "9.9.9", dsh_version: str = "9.9.9") -> Path:
    """造一份最小可用的「DSH 安装 + pi-ai 目录」，布局与真实安装一致。"""
    package_dir = root / "node_modules" / "@earendil-works" / "pi-ai"
    data_dir = package_dir / "dist" / "providers" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "package.json").write_text(
        json.dumps({"name": "@earendil-works/pi-ai", "version": pi_ai_version}), encoding="utf-8"
    )
    (root / "package.json").write_text(
        json.dumps({"name": "@deepseek-ai/dsh-desktop-runtime", "version": dsh_version}), encoding="utf-8"
    )
    demo = {
        "openai-completions": {
            "chat:demo-a": {
                "id": "demo-a", "name": "示例 A", "api": "openai-completions", "type": "chat",
                "baseUrl": "https://demo.example/v1", "input": ["text"], "contextWindow": 1000, "maxTokens": 100,
            },
            "chat:demo-b": {
                "id": "demo-b", "name": "示例 B", "api": "openai-completions", "type": "chat",
                "baseUrl": "https://demo.example/v1", "input": ["text", "image"], "contextWindow": 2000, "maxTokens": 200,
            },
        },
        "anthropic-messages": {
            "chat:demo-c": {
                "id": "demo-c", "name": "示例 C", "api": "anthropic-messages", "type": "chat",
                "baseUrl": "https://demo.example/v1", "input": ["text"], "contextWindow": 3000, "maxTokens": 300,
            },
        },
        "images": {"img:demo-image": {"id": "demo-image", "name": "图模型", "type": "image"}},
    }
    (data_dir / "demo.json").write_text(json.dumps(demo, ensure_ascii=False), encoding="utf-8")
    (data_dir / ".manifest.json").write_text(
        json.dumps({
            "schemaVersion": 6,
            "generatedAt": "2026-01-01T00:00:00.000Z",
            "structureHash": "demo-hash",
            "files": {"demo.json": "demo-file-hash"},
        }),
        encoding="utf-8",
    )
    return data_dir


# ---------------------------------------------------------------- b. 逐条相等
def test_snapshot_carries_version_and_catalog(snapshot):
    """快照本身：带版本号、带 41 家目录（typesafe 只有图/分类模型，按本体口径不入目录）。"""
    assert snapshot["schema_version"] == model_catalog.SCHEMA_VERSION
    source = snapshot["source"]
    assert source["pi_ai_version"], "快照必须记 pi-ai 版本"
    assert source["dsh_version"], "快照必须记 DSH 版本"
    assert source["files_digest"], "快照必须记目录指纹"
    assert source["structure_hash"]
    providers = snapshot["providers"]
    assert len(providers) >= 30
    assert "deepseek" in providers and "openai" in providers


@pytest.mark.parametrize("provider", ["deepseek", "nvidia", "google"])
def test_builtin_provider_matches_snapshot_row_by_row(monkeypatch, snapshot, provider):
    """b. 内置提供商：改后列表逐条等于快照（id / name / 顺序 / 上下文 / 最大输出 / 输入模态）。"""
    calls: list[dict] = []
    _install(monkeypatch, raises=RuntimeError("内置目录路线不该联网"), sink=calls)

    entry = snapshot["providers"][provider]
    result = _run(provider, entry["default_base_url"])

    assert result.ok, result.reason
    assert result.from_catalog is True
    assert result.adapter == adapters.CATALOG_ADAPTER
    assert calls == [], "内置提供商不允许发网络请求"
    assert [m["id"] for m in result.models] == [m["id"] for m in entry["models"]]
    assert [m["name"] for m in result.models] == [m["name"] for m in entry["models"]]
    assert [m["context_length"] for m in result.models] == [m["context_window"] for m in entry["models"]]
    assert [m["max_output_tokens"] for m in result.models] == [m["max_output_tokens"] for m in entry["models"]]
    assert [m["input_modalities"] for m in result.models] == [m["input"] for m in entry["models"]]


def test_snapshot_matches_live_dsh_install(snapshot):
    """快照与**本机真实 DSH 目录**对得上（对不上就说明该重跑生成脚本了）。"""
    live_dir = model_catalog.discover_data_dir(refresh=True)
    if live_dir is None:
        pytest.skip("本机没有可定位的 DSH 目录，跳过与真实目录的核对")
    live = model_catalog.fingerprint(Path(live_dir))
    source = snapshot["source"]
    assert live["files_digest"] == source["files_digest"]
    assert live["pi_ai_version"] == source["pi_ai_version"]
    assert live["structure_hash"] == source["structure_hash"]


# ---------------------------------------------------------------- c. 不联网
def test_builtin_provider_never_hits_network(monkeypatch, snapshot):
    """c. 桩 fetch 断言 0 次调用：内置提供商全程不联网，失败分支也进不来。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"data": [{"id": "网络模型"}]}), sink=calls)

    result = _run("openai", snapshot["providers"]["openai"]["default_base_url"])

    assert result.ok
    assert result.adapter == adapters.CATALOG_ADAPTER
    assert calls == []
    assert "网络模型" not in [m["id"] for m in result.models]


def test_builtin_provider_without_base_url_still_answers(monkeypatch, snapshot):
    """目录自带地址：用户没填 baseUrl 也答得出来（本体就是这么做的）。"""
    calls: list[dict] = []
    _install(monkeypatch, raises=RuntimeError("不该联网"), sink=calls)

    result = _run("deepseek", "")

    assert result.ok
    assert len(result.models) == len(snapshot["providers"]["deepseek"]["models"])
    assert calls == []


# ---------------------------------------------------------------- d. 自定义路线仍联网
def test_custom_route_still_hits_network(monkeypatch):
    """d. 自定义/未知路线：仍走网络，桩返回 3 条就 3 条。"""
    calls: list[dict] = []
    payload = {"data": [{"id": f"gw-{i}", "name": f"网关模型 {i}"} for i in range(3)]}
    _install(monkeypatch, response=_Resp(200, payload), sink=calls)

    result = _run("custom", "https://gateway.example/v1")

    assert result.ok
    assert result.from_catalog is False
    assert result.adapter == "openai"
    assert [m["id"] for m in result.models] == ["gw-0", "gw-1", "gw-2"]
    assert len(calls) == 1
    assert calls[0]["url"] == "https://gateway.example/v1/models"


def test_builtin_id_pointed_elsewhere_goes_network(monkeypatch):
    """用户把内置商指到别的地址（网关/自托管）⇒ 当自定义路线，联网查。"""
    calls: list[dict] = []
    _install(monkeypatch, response=_Resp(200, {"data": [{"id": "proxied"}]}), sink=calls)

    result = _run("deepseek", "https://my-gateway.example/v1")

    assert result.from_catalog is False
    assert [m["id"] for m in result.models] == ["proxied"]
    assert len(calls) == 1


@pytest.mark.parametrize("status,reason", [(401, "auth"), (403, "auth"), (404, "unsupported"), (500, "other")])
def test_custom_route_failure_keeps_reason(monkeypatch, status, reason):
    """d. 自定义路线失败仍按 reason 分类（目录优先没有吞掉错误口径）。"""
    _install(monkeypatch, response=_Resp(status, None, text="upstream detail"))
    result = _run("custom", "https://gateway.example/v1")
    assert result.reason == reason


# ---------------------------------------------------------------- e. 版本自检
def test_generated_snapshot_records_versions_and_flattens_chat_only(tmp_path, monkeypatch):
    """e. 生成脚本口径：只摊平 type=chat，顺序按分组 × 组内键序，且带版本号。"""
    data_dir = _fake_dsh_install(tmp_path)
    out = tmp_path / "snap.json"
    monkeypatch.setenv(model_catalog.DATA_DIR_ENV, str(data_dir))
    monkeypatch.setenv(model_catalog.SNAPSHOT_ENV, str(out))
    model_catalog.reset_cache()

    snapshot = model_catalog.generate_snapshot(data_dir, out)

    assert snapshot["source"]["pi_ai_version"] == "9.9.9"
    assert snapshot["source"]["dsh_version"] == "9.9.9"
    demo = snapshot["providers"]["demo"]
    assert [m["id"] for m in demo["models"]] == ["demo-a", "demo-b", "demo-c"], "图模型不得混进聊天目录"
    assert demo["default_base_url"] == "https://demo.example/v1"
    assert demo["models"][1]["input"] == ["text", "image"]
    model_catalog.reset_cache()


def test_staleness_detects_version_mismatch_then_regenerates(tmp_path, monkeypatch):
    """e. 快照与 DSH 版本不一致 → 自检发现 → 就地重生成（绝不静默用旧数据）。"""
    data_dir = _fake_dsh_install(tmp_path)
    out = tmp_path / "snap.json"
    monkeypatch.setenv(model_catalog.DATA_DIR_ENV, str(data_dir))
    monkeypatch.setenv(model_catalog.SNAPSHOT_ENV, str(out))
    model_catalog.reset_cache()
    model_catalog.generate_snapshot(data_dir, out)
    model_catalog.reset_cache()

    assert model_catalog.staleness()["stale"] is False
    assert model_catalog.staleness()["verified"] is True

    # 模拟 DSH 升级：pi-ai 版本与目录指纹都变了
    upgraded = _fake_dsh_install(tmp_path, pi_ai_version="9.9.10", dsh_version="9.9.10")
    monkeypatch.setenv(model_catalog.DATA_DIR_ENV, str(upgraded))
    model_catalog.reset_cache()

    report = model_catalog.staleness()
    assert report["stale"] is True
    assert report["reason"] == "version_mismatch"
    assert report["hint"] == model_catalog.STALE_HINT

    fixed = model_catalog.ensure_fresh()
    assert fixed["regenerated"] is True
    assert fixed["stale"] is False
    assert model_catalog.load_snapshot()["source"]["pi_ai_version"] == "9.9.10"
    model_catalog.reset_cache()


def test_unreadable_install_is_reported_not_hidden(tmp_path, monkeypatch):
    """e. 核对不到安装时如实标 verified=False；一个模型都没有时说 stale + 中性提示。"""
    out = tmp_path / "snap.json"
    out.write_text(json.dumps({"schema_version": 1, "source": {}, "providers": {}}), encoding="utf-8")
    monkeypatch.setenv(model_catalog.DATA_DIR_ENV, str(tmp_path / "没有这个目录"))
    monkeypatch.setenv(model_catalog.SNAPSHOT_ENV, str(out))
    monkeypatch.setenv(model_catalog.APP_ROOT_ENV, str(tmp_path / "也没有"))
    model_catalog.reset_cache()
    monkeypatch.setattr(model_catalog, "_candidate_app_roots", lambda: [])

    report = model_catalog.staleness()
    assert report["stale"] is True
    assert report["verified"] is False
    assert report["hint"] == model_catalog.STALE_HINT
    # 提示必须是中性人话：不出现内部词
    for word in ("catalog", "DSH", "pi-ai", "快照", "目录"):
        assert word not in model_catalog.STALE_HINT
    model_catalog.reset_cache()


# ---------------------------------------------------------------- 端点层
@pytest.fixture()
def api_client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")
    return TestClient(mini)


def test_endpoint_builtin_serves_catalog_names(api_client, monkeypatch, snapshot):
    """端点：内置提供商回目录的名称与条数，全程不联网，并带上版本自检结果。"""
    calls: list[dict] = []
    _install(monkeypatch, raises=RuntimeError("不该联网"), sink=calls)
    entry = snapshot["providers"]["deepseek"]

    body = api_client.post(
        "/api/ai/models/fetch-remote",
        json={"provider": "deepseek", "baseUrl": entry["default_base_url"]},
    ).json()

    assert body["code"] == 0, body
    assert body["data"]["count"] == len(entry["models"])
    assert [m["id"] for m in body["data"]["models"]] == [m["id"] for m in entry["models"]]
    assert [m["name"] for m in body["data"]["models"]] == [m["name"] for m in entry["models"]]
    assert body["data"]["adapter"] == adapters.CATALOG_ADAPTER
    assert body["data"]["catalog"]["source"] == "builtin"
    assert body["data"]["catalog"]["dsh_version"]
    assert body["data"]["catalog"]["pi_ai_version"]
    assert calls == []


def test_endpoint_builtin_accepts_missing_base_url(api_client, monkeypatch, snapshot):
    """端点：内置提供商没填地址也回目录答案；目录不认识的路线仍要地址。"""
    _install(monkeypatch, raises=RuntimeError("不该联网"))

    builtin = api_client.post("/api/ai/models/fetch-remote", json={"provider": "deepseek"}).json()
    assert builtin["code"] == 0
    assert builtin["data"]["count"] == len(snapshot["providers"]["deepseek"]["models"])

    unknown = api_client.post("/api/ai/models/fetch-remote", json={"provider": "custom"}).json()
    assert unknown["code"] == 1
    assert unknown["message"] == "请先填写接口地址"


def test_endpoint_catalog_status_has_no_paths(api_client, no_env):
    """版本自检端点：只回版本号与布尔量，不回任何本机路径。"""
    body = api_client.get("/api/ai/models/catalog-status").json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["provider_count"] >= 30
    assert isinstance(data["verified"], bool)
    assert isinstance(data["stale"], bool)
    dumped = json.dumps(body, ensure_ascii=False)
    assert "providers/data" not in dumped and "node_modules" not in dumped
