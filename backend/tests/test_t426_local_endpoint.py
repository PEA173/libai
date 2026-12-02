# -*- coding: utf-8 -*-
"""T-426：本地模型被当成云端、要求 API 密钥 —— 判定规则 / 数据归属 / 状态口径。

现场（用户截图）：模型配置里那一行

    本地视觉模型 Qwen2.5-VL-3B（封面分析）   ● 连接失败
    custom · qwen2.5-vl-3b-instruct · ⚠ 未配密钥

可这是本机 llama-server（127.0.0.1:8090），本来就不要密钥；引擎那时只是没启动。

钉住四件事：
  a. is_local_endpoint 是唯一判据：回环 / 私网 ⇒ 真，公网 ⇒ 假（8 例参数化）
  b. 本地模型行永远不需要密钥，状态只回答「引擎是否在跑」（未启动 / 启动中 / 运行中）
  c. 数据归属：迁移后该行 provider == local-engine（云端 custom 一个字都不动）
  d. 路由等价：改前（custom）改后（local-engine）解析出的 baseUrl 相同，
     且 local-engine 在 llm_helper 的 OpenAI 兼容名单里（否则真调用会被判「不支持的 provider」）
"""

from __future__ import annotations

import asyncio
import copy

import pytest

from app.core import model_provider_store as store


# ---------------------------------------------------------------- 现场数据
VISION_ROW = {
    "id": "1793398897609",
    "name": "本地视觉模型 Qwen2.5-VL-3B（封面分析）",
    "provider": "custom",
    "providerId": "local-engine",
    "baseUrl": "http://127.0.0.1:8090/v1",
    "modelId": "qwen2.5-vl-3b-instruct",
    "capabilities": ["chat", "vision"],
    "enabled": True,
    "apiKeys": [],
}

CLOUD_ROW = {
    "id": "cloud-agnes",
    "name": "agnes-2.5-flash",
    "provider": "custom",
    "providerId": "agnes",
    "baseUrl": "https://api.agnes-ai.cn/v1",
    "modelId": "agnes-2.5-flash",
    "capabilities": ["chat"],
    "enabled": True,
    "apiKeys": [],
}

PROVIDERS = [
    {"id": "local-engine", "name": "本机视觉引擎", "baseUrl": "http://127.0.0.1:8090/v1",
     "protocol": "openai", "apiKeys": [], "enabled": True},
    {"id": "agnes", "name": "Agnes AI", "baseUrl": "https://api.agnes-ai.cn/v1",
     "protocol": "openai", "apiKeys": [{"keyId": "k1", "key": "sk-test", "label": "密钥 1"}],
     "enabled": True},
]


def _config() -> dict:
    return {"models": [copy.deepcopy(VISION_ROW), copy.deepcopy(CLOUD_ROW)],
            "providers": copy.deepcopy(PROVIDERS)}


# ------------------------------------------------------- a. 判定规则（8 例）
@pytest.mark.parametrize("base_url,expected", [
    ("http://127.0.0.1:8090/v1", True),
    ("http://localhost:11434", True),
    ("http://[::1]:8090/v1", True),
    ("http://10.1.2.3/v1", True),
    ("http://192.168.1.5:8080/v1", True),
    ("http://172.20.0.1:8000/v1", True),
    ("https://api.agnes-ai.cn/v1", False),
    ("http://8.8.8.8/v1", False),
])
def test_is_local_endpoint(base_url, expected):
    assert store.is_local_endpoint(base_url) is expected


def test_is_local_endpoint_by_provider_family():
    """provider 属于本地家族 ⇒ 本地（地址写成什么都不影响）。"""
    assert store.is_local_endpoint("", "local-engine") is True
    assert store.is_local_endpoint("https://example.com/v1", "ollama") is True
    assert store.is_local_endpoint("https://example.com/v1", "custom") is False


def test_is_local_model_reads_row():
    assert store.is_local_model(VISION_ROW) is True          # providerId=local-engine
    dirty = dict(VISION_ROW, provider="custom", providerId="")
    assert store.is_local_model(dirty) is True               # 只剩回环地址也认
    assert store.is_local_model(CLOUD_ROW) is False


# ------------------------------------------------ b. 本地模型行：免 Key + 引擎状态
def _stub_engine(monkeypatch, state: str):
    from app.services import vision_engine

    class _Stub:
        async def status(self):
            return {"state": state}

    monkeypatch.setattr(vision_engine, "get_manager", lambda: _Stub())


@pytest.mark.parametrize("state,status,label", [
    ("stopped", "stopped", "未启动"),
    ("ready", "connected", "运行中"),
])
def test_local_endpoint_status_is_engine_state(monkeypatch, state, status, label):
    from app.api import ai

    _stub_engine(monkeypatch, state)
    result = asyncio.run(ai._local_endpoint_test(
        "http://127.0.0.1:8090/v1", "local-engine", "qwen2.5-vl-3b-instruct"))
    assert result["status"] == status
    assert result["message"] == label
    assert result["local"] is True
    assert result["noKeyRequired"] is True
    if state == "stopped":
        # 未启动时给一句可执行下一步，而不是「连接失败」
        assert result["hint"] == "去『本地推理引擎』点启动"
    else:
        assert "hint" not in result


def test_local_model_test_never_asks_for_api_key(monkeypatch):
    """没有密钥也不该抛 400「API Key 不能为空」——本地端点永远不要密钥。"""
    from app.api import ai

    _stub_engine(monkeypatch, "stopped")
    ai._MODEL_TEST_CACHE.clear()
    result = asyncio.run(ai.test_model_connection({
        "provider": "local-engine",
        "baseUrl": "http://127.0.0.1:8090/v1",
        "modelId": "qwen2.5-vl-3b-instruct",
    }))
    assert result["local"] is True
    assert result["message"] == "未启动"
    assert "API Key" not in str(result)


# ------------------------------------------------------- c/d. 数据归属 + 云端不变
def test_migrate_local_route_to_ledger_id():
    config = _config()
    report = store.migrate_config(config)
    rows = {m["id"]: m for m in config["models"]}
    assert rows["1793398897609"]["provider"] == "local-engine"
    assert report["routes_fixed"] == 1
    # 云端那一行一个字都不动：custom 是有效的 OpenAI 兼容路由
    assert rows["cloud-agnes"]["provider"] == "custom"
    # 展示名统一成「本地引擎」
    names = {p["id"]: p["name"] for p in config["providers"]}
    assert names["local-engine"] == "本地引擎"


def test_migrate_is_idempotent_for_local_route():
    config = _config()
    store.migrate_config(config)
    again = store.migrate_config(config)
    assert again["changed"] is False
    assert again["routes_fixed"] == 0


def test_route_equivalence_before_and_after():
    """改前 provider=custom、改后 provider=local-engine：解析出的 baseUrl 必须相同。"""
    before = _config()
    before_base = store.resolve_route("custom", before)["baseUrl"]

    after = _config()
    store.migrate_config(after)
    after_base = store.resolve_route("local-engine", after)["baseUrl"]

    assert before_base == "http://127.0.0.1:8090/v1"
    assert after_base == before_base


def test_local_engine_route_is_openai_compatible():
    """路由串改成账本 id 后，llm_helper 必须仍认得它（否则真调用 400 不支持的 provider）。"""
    from app.core.llm_helper import OPENAI_COMPATIBLE_PROVIDERS

    assert "local-engine" in OPENAI_COMPATIBLE_PROVIDERS


def test_hydrate_projects_local_flags():
    config = _config()
    store.migrate_config(config)
    store.hydrate_models(config)
    rows = {m["id"]: m for m in config["models"]}
    local = rows["1793398897609"]
    assert local["provider"] == "local-engine"
    assert local["providerName"] == "本地引擎"
    assert local["localEndpoint"] is True
    assert local["localNoKey"] is True
    cloud = rows["cloud-agnes"]
    assert cloud["provider"] == "custom"
    assert cloud["localEndpoint"] is False


def test_backup_written_before_migration(tmp_path):
    """.bak 必须在写盘之前落下（回滚靠它）。"""
    path = tmp_path / "model_config.json"
    path.write_text('{"models": []}', encoding="utf-8")
    backup = store.backup_config(path)
    assert backup is not None and backup.is_file()
    assert path.name + ".bak-" in backup.name
