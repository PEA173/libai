"""T-112：模型管理弹窗 - 环境认证 + 目录外模型 ID 的可执行证据。

覆盖：
a. env-key-status 对 _ENV_KEY_MAP 每个 provider 返回正确变量名（与真源遍历比对）
b. env 已设置 + 无 key ⇒ /model-config/test 不再 400，且真的发出了 HTTP 请求
c. env 未设置 + 无 key ⇒ 400，错误文案点名环境变量
d. 环境认证保存后，持久化里该模型 api_key 为空（不落明文）
e. 目录外的 model id 仍能被装配进请求体
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import llm_helper
from app.core.llm_helper import _ENV_KEY_MAP


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")  # router 自带 /ai 前缀
    return TestClient(mini)


@pytest.fixture()
def frozen_env(monkeypatch):
    """固定进程环境：/model-config/test 会先 refresh_credentials() 把 backend/.env
    重新灌进 os.environ，会让 monkeypatch.setenv/delenv 失效 —— 这里换成 no-op，
    使断言只反映「环境变量到底有没有值」这一件事。"""
    monkeypatch.setattr(ai_module, "refresh_credentials", lambda: {})
    return monkeypatch


@pytest.fixture(autouse=True)
def _clear_test_cache():
    ai_module._MODEL_TEST_CACHE.clear()
    yield
    ai_module._MODEL_TEST_CACHE.clear()


# ---------------------------------------------------------------- a. 真源一致
def test_env_key_status_matches_env_key_map(client):
    """每个 provider 都返回 _ENV_KEY_MAP 里的变量名——遍历断言，证明与真源一致。"""
    assert len(_ENV_KEY_MAP) >= 13, "环境变量映射表异常（应含 13+ provider）"
    for provider, expected in _ENV_KEY_MAP.items():
        resp = client.get("/api/ai/model-config/env-key-status", params={"provider": provider})
        assert resp.status_code == 200, provider
        body = resp.json()
        assert body["env_name"] == expected, f"{provider}: {body['env_name']} != {expected}"
        assert isinstance(body["present"], bool)
        # 只回答存在性，绝不返回值
        assert set(body.keys()) == {"code", "env_name", "present"}


def test_env_key_status_never_leaks_value(client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "sk-should-never-be-returned")
    body = client.get(
        "/api/ai/model-config/env-key-status", params={"provider": "groq"}
    ).json()
    assert body == {"code": 0, "env_name": "GROQ_API_KEY", "present": True}
    assert "sk-should-never-be-returned" not in json.dumps(body)


def test_env_key_status_unknown_provider(client):
    body = client.get(
        "/api/ai/model-config/env-key-status", params={"provider": "no-such-provider"}
    ).json()
    assert body["env_name"] == ""
    assert body["present"] is False


# ------------------------------------------------- b. env 有值 ⇒ 放行且真发请求
class _FakeResponse:
    status_code = 200
    text = "{}"

    def __init__(self, request=None):
        self.request = request

    def json(self):
        return {"choices": [{"message": {"content": "Hi"}}]}


class _FakeAsyncClient:
    """假 HTTP 层：记录真实调用参数，不触网。"""

    calls: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        _FakeAsyncClient.calls.append(("GET", url, kwargs))
        return _FakeResponse()

    async def post(self, url, **kwargs):
        _FakeAsyncClient.calls.append(("POST", url, kwargs))
        return _FakeResponse()


@pytest.fixture()
def fake_http(monkeypatch):
    class _Shim:
        AsyncClient = _FakeAsyncClient
        HTTPStatusError = Exception

        class TimeoutException(Exception):
            pass

    _FakeAsyncClient.calls = []
    monkeypatch.setattr(ai_module, "httpx", _Shim)
    return _FakeAsyncClient


def test_env_present_without_key_is_not_rejected(client, fake_http, frozen_env):
    """env 已设置 + 无 key ⇒ 不再 400，且确实带着该值发出了请求。"""
    frozen_env.setenv("NVIDIA_API_KEY", "nv-env-secret")
    model_id = "t112-env-probe-model"
    resp = client.post(
        "/api/ai/model-config/test",
        json={
            "provider": "nvidia",
            "modelId": model_id,
            "baseUrl": "https://integrate.api.nvidia.com/v1",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == 0
    assert fake_http.calls, "未发出真实请求：环境认证没有走到 HTTP 层"
    method, url, kwargs = fake_http.calls[0]
    assert method == "POST"
    assert url.endswith("/chat/completions")
    assert kwargs["headers"]["Authorization"] == "Bearer nv-env-secret"
    assert kwargs["json"]["model"] == model_id


def test_explicit_key_wins_over_env(client, fake_http, frozen_env):
    frozen_env.setenv("NVIDIA_API_KEY", "nv-env-secret")
    client.post(
        "/api/ai/model-config/test",
        json={
            "provider": "nvidia",
            "modelId": "t112-explicit-model",
            "baseUrl": "https://integrate.api.nvidia.com/v1",
            "apiKey": "sk-typed-by-user",
        },
    )
    assert fake_http.calls[0][2]["headers"]["Authorization"] == "Bearer sk-typed-by-user"


# ------------------------------------------------ c. env 也没有 ⇒ 400 且点名变量
def test_env_absent_without_key_is_rejected_with_env_name(client, fake_http, frozen_env):
    frozen_env.delenv("NVIDIA_API_KEY", raising=False)
    resp = client.post(
        "/api/ai/model-config/test",
        json={
            "provider": "nvidia",
            "modelId": "t112-missing-key-model",
            "baseUrl": "https://integrate.api.nvidia.com/v1",
        },
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "NVIDIA_API_KEY" in detail
    assert "API 密钥" in detail
    assert fake_http.calls == []


def test_local_provider_still_allowed_without_key(client, fake_http):
    resp = client.post(
        "/api/ai/model-config/test",
        json={"provider": "local", "modelId": "qwen2.5", "baseUrl": "http://127.0.0.1:11434"},
    )
    assert resp.status_code == 200


# ---------------------------------------------------- d. 环境认证保存不落明文
def _persisted_models() -> list:
    raw = Path(llm_helper.model_config_file()).read_text(encoding="utf-8")
    return json.loads(raw).get("models", [])


@pytest.fixture()
def restore_model_config(monkeypatch):
    """PUT /model-config 写的是 conftest 指到 tmp 的那份配置；这里再兜一层原样还原。

    T-453/D3：这些用例按「整份替换模型列表」构造请求（tmp 副本有 14 个模型，
    替换成 1 个），缩水闸门需要显式放行；真实文件由 conftest 改道守护。
    """
    monkeypatch.setenv(llm_helper.CONFIG_SHRINK_ALLOW_ENV, "1")
    path = Path(llm_helper.model_config_file())
    backup = path.read_text(encoding="utf-8") if path.exists() else None
    yield
    if backup is None:
        if path.exists():
            path.unlink()
    else:
        path.write_text(backup, encoding="utf-8")


def test_env_auth_save_does_not_persist_key(client, monkeypatch, restore_model_config):
    """环境认证保存：前端不提交 key ⇒ 库里该模型 api_key 为空，且没有明文泄漏。"""
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-persist-secret-must-not-land")
    model_id = "t112-env-auth-saved-model"
    payload = {
        "models": [{
            "id": "cfg-t112-env-auth",
            "name": "环境认证模型",
            "provider": "nvidia",
            "modelId": model_id,
            "baseUrl": "https://integrate.api.nvidia.com/v1",
            "maxTokens": 8192,
            "temperature": 0.7,
            "enabled": True,
        }],
        "defaultModelId": "cfg-t112-env-auth",
    }
    resp = client.put("/api/ai/model-config", json=payload)
    assert resp.status_code == 200, resp.text

    saved = [m for m in _persisted_models() if m.get("id") == "cfg-t112-env-auth"]
    assert saved, "模型未落库"
    assert not saved[0].get("apiKey"), "环境认证却写入了 apiKey"
    assert not saved[0].get("apiKeys"), "环境认证却写入了 apiKeys 池"

    # 整份持久化里都不该出现环境变量的明文值
    raw = Path(llm_helper.model_config_file()).read_text(encoding="utf-8")
    assert "nv-persist-secret-must-not-land" not in raw

    # 关系库侧同样不得落明文（模型配置不存 app.db，这条守住"没被顺手抄进去"）
    from app.core.paths import DATABASE_PATH as _DB_PATH
    db_path = Path(_DB_PATH)
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]
            for table in tables:
                cols = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
                for col in cols:
                    name = col[1]
                    try:
                        hit = conn.execute(
                            f'SELECT COUNT(*) FROM "{table}" WHERE CAST("{name}" AS TEXT) LIKE ?',
                            ("%nv-persist-secret-must-not-land%",),
                        ).fetchone()
                    except sqlite3.Error:
                        continue
                    assert not hit or hit[0] == 0, f"{table}.{name} 落入了环境变量明文"
        finally:
            conn.close()


# ------------------------------------------- e. 目录外的 model id 仍能装配进请求
def test_model_id_outside_catalog_reaches_request_body(monkeypatch):
    """目录（PROVIDER_DEFAULT_MODELS / 前端 presets 目录）里没有的 id 也照发。"""
    unknown_id = "vendor-unlisted-model-9000"
    assert unknown_id not in llm_helper.PROVIDER_DEFAULT_MODELS.values()

    # 内存态配置注入：不写盘，避免污染同一 pytest 会话里其他用例的模型配置
    cfg = {
        "models": [{
            "id": "cfg-t112-unlisted",
            "name": "目录外模型",
            "provider": "nvidia",
            "modelId": unknown_id,
            "baseUrl": "https://integrate.api.nvidia.com/v1",
            "apiKey": "sk-config-key",
            "enabled": True,
            "maxTokens": 8192,
            "temperature": 0.7,
        }],
        "defaultModelId": "cfg-t112-unlisted",
        "activeModelId": "cfg-t112-unlisted",
    }
    monkeypatch.setattr(llm_helper, "load_live_model_config", lambda: cfg)
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: [])
    monkeypatch.setattr(llm_helper, "_load_fallback_config", lambda: {"enabled": False})

    seen = {}

    async def _fake_inner(provider, api_key, base_url, model, messages, *args, **kwargs):
        seen["provider"] = provider
        seen["model"] = model
        seen["api_key"] = api_key
        seen["base_url"] = base_url
        return "ok"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", _fake_inner)

    result = asyncio.run(llm_helper.call_llm(
        messages=[{"role": "user", "content": "ping"}],
        model=unknown_id,
        no_fallback=True,
    ))
    assert result == "ok"
    assert seen["model"] == unknown_id, "目录外 model id 被改写/拦截了"
    assert seen["provider"] == "nvidia"
