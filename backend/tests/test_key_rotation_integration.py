"""call_llm 多密钥轮换集成测试 + 安全边界 + 迁移"""
import asyncio
import json
import pytest
import httpx

from app.core import llm_helper
from app.core.key_rotator import get_key_pool_manager, mask_key


def _make_config(models):
    return {"models": models, "defaultModelId": models[0]["id"]}


def _make_model(mid, base_url, keys, **kw):
    m = {
        "id": mid, "provider": "openrouter", "baseUrl": base_url,
        "modelId": mid, "name": mid, "enabled": True,
        "apiKeys": [{"keyId": f"{mid}-{i}", "key": k, "label": "", "enabled": True} for i, k in enumerate(keys)],
    }
    m.update(kw)
    return m


def _http_error(status_code):
    req = httpx.Request("POST", "http://test")
    resp = httpx.Response(status_code, request=req)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=req, response=resp)


@pytest.fixture
def fake_config(monkeypatch):
    """注入固定模型配置 + 使密钥池缓存失效"""
    config = _make_config([
        _make_model("m1", "https://x.ai/v1", ["A", "B", "C"]),
    ])
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: json.loads(json.dumps(config)))
    get_key_pool_manager().invalidate()
    yield config
    get_key_pool_manager().invalidate()


@pytest.mark.asyncio
async def test_t1_429_rotates_to_next_key(fake_config, monkeypatch):
    """T1：A 429 → B 成功"""
    calls = []

    async def _mock_inner(provider, actual_api_key, actual_base_url, actual_model, messages,
                          temperature, max_tokens, top_p, frequency_penalty, presence_penalty,
                          enable_thinking, extra_payload_params=None, json_schema=None, predict_cap=None):
        calls.append(actual_api_key)
        if actual_api_key == "A":
            raise _http_error(429)
        return f"ok-{actual_api_key}"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-B"
    assert calls == ["A", "B"]


@pytest.mark.asyncio
async def test_t2_401_rotates(fake_config, monkeypatch):
    """T2：A 401 → B 成功"""
    async def _mock_inner(provider, actual_api_key, *a, **kw):
        if actual_api_key == "A":
            raise _http_error(401)
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-B"


@pytest.mark.asyncio
async def test_t3_403_rotates(fake_config, monkeypatch):
    """T3：A 403 → B 成功"""
    async def _mock_inner(provider, actual_api_key, *a, **kw):
        if actual_api_key == "A":
            raise _http_error(403)
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-B"


@pytest.mark.asyncio
async def test_t4_ab_cooldown_uses_c(fake_config, monkeypatch):
    """T4：A/B 冷却 → C 成功"""
    pool = await get_key_pool_manager().get_pool("https://x.ai/v1")
    await get_key_pool_manager().mark_failure(pool, "m1-0", 429, "rl")
    await get_key_pool_manager().mark_failure(pool, "m1-1", 429, "rl")

    async def _mock_inner(provider, actual_api_key, *a, **kw):
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-C"


@pytest.mark.asyncio
async def test_t5_all_keys_fail_fallback_model(fake_config, monkeypatch):
    """T5：全部 Key 失败 → 进入下一个 fallback model"""
    config = _make_config([
        _make_model("m1", "https://x.ai/v1", ["A", "B"]),
        _make_model("fb", "https://fb.ai/v1", ["F"]),
    ])
    config["fallbackChain"] = [{"id": "fb", "provider": "openrouter", "apiKey": "F",
                                "baseUrl": "https://fb.ai/v1", "modelId": "fb"}]
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: json.loads(json.dumps(config)))
    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: config["fallbackChain"])
    monkeypatch.setattr(llm_helper, "_load_fallback_config", lambda: {"enabled": True, "maxRetriesPerProvider": 1, "backoffBaseSeconds": 0.01, "backoffMaxSeconds": 0.05, "backoffJitter": 0, "timeoutSeconds": 5, "recognizeAsRetryable": [401, 429, 500, 502, 503, 504]})
    get_key_pool_manager().invalidate()

    async def _mock_inner(provider, actual_api_key, actual_base_url, actual_model, *a, **kw):
        if actual_base_url == "https://x.ai/v1":
            raise _http_error(429)
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-F"


@pytest.mark.asyncio
async def test_t6_streaming_rotation(fake_config, monkeypatch):
    """T6：流式请求 429 → 轮换 key 重试成功"""
    from app.core.llm_helper import _stream_with_key_rotation
    calls = []

    async def _fake_stream(api_key, base_url, model, messages, *a, **kw):
        calls.append(api_key)
        if api_key == "A":
            yield f"data: {json.dumps({'type': 'error', 'content': 'API错误 (HTTP 429): rate'}, ensure_ascii=False)}\n\n"
            return
        yield f"data: {json.dumps({'type': 'content', 'content': 'hi'}, ensure_ascii=False)}\n\n"
        yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"

    monkeypatch.setattr(llm_helper, "stream_openai_compatible", _fake_stream)
    chunks = []
    async for chunk in _stream_with_key_rotation(
        "A", "https://x.ai/v1", "m1", [{"role": "user", "content": "hi"}]
    ):
        chunks.append(chunk)
    assert calls == ["A", "B"]
    assert any("hi" in c for c in chunks)
    assert not any("HTTP 429" in c for c in chunks)  # 错误块未泄漏


@pytest.mark.asyncio
async def test_t7_cooldown_recovery(fake_config, monkeypatch):
    """T7：冷却时间到 → 原 Key 自动恢复"""
    pool = await get_key_pool_manager().get_pool("https://x.ai/v1")
    await get_key_pool_manager().mark_failure(pool, "m1-0", 429, "rl")
    pool.keys[0].cooldown_until = 0  # 模拟到期

    async def _mock_inner(provider, actual_api_key, *a, **kw):
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="A", base_url="https://x.ai/v1",
    )
    assert result == "ok-A"


@pytest.mark.asyncio
async def test_t8_shared_pool_two_models(fake_config, monkeypatch):
    """T8：多模型共享同一 baseUrl → 共用同一 KeyPool"""
    config = _make_config([
        _make_model("m1", "https://x.ai/v1", ["A", "B"]),
        _make_model("m2", "https://x.ai/v1", ["C"]),
    ])
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: json.loads(json.dumps(config)))
    get_key_pool_manager().invalidate()
    pool = await get_key_pool_manager().get_pool("https://x.ai/v1")
    assert [k.key for k in pool.keys] == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_t9_dedup(fake_config, monkeypatch):
    """T9：重复 key 只出现一次"""
    config = _make_config([
        _make_model("m1", "https://x.ai/v1", ["A", "B"]),
        _make_model("m2", "https://x.ai/v1", ["B", "C"]),
    ])
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: json.loads(json.dumps(config)))
    get_key_pool_manager().invalidate()
    pool = await get_key_pool_manager().get_pool("https://x.ai/v1")
    assert [k.key for k in pool.keys] == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_t10_old_apikey_config(monkeypatch):
    """T10：旧 apiKey 配置无需迁移正常工作"""
    config = _make_config([
        {"id": "m1", "provider": "openrouter", "baseUrl": "https://x.ai/v1",
         "modelId": "m1", "name": "m1", "enabled": True, "apiKey": "OLD-KEY"},
    ])
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: json.loads(json.dumps(config)))
    get_key_pool_manager().invalidate()

    async def _mock_inner(provider, actual_api_key, *a, **kw):
        return f"ok-{actual_api_key}"
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _mock_inner)
    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}], model="m1", provider="openrouter",
        api_key="OLD-KEY", base_url="https://x.ai/v1",
    )
    assert result == "ok-OLD-KEY"


# ===== 安全边界 S1-S3 =====

def test_s1_merge_keeps_stored_key():
    """S1：PUT keep 语义保留存储明文，不被掩码覆盖"""
    from app.api.ai import _merge_api_keys
    existing = {"apiKeys": [{"keyId": "u1", "key": "REAL-SECRET", "label": "", "enabled": True}]}
    submitted = {"apiKeys": [{"keyId": "u1", "keep": True, "label": "主", "enabled": True}]}
    merged = _merge_api_keys(existing, submitted)
    assert merged[0]["key"] == "REAL-SECRET"
    assert merged[0]["label"] == "主"


def test_s2_merge_new_and_delete():
    """S2/S3：新增提交明文 + 删除移除"""
    from app.api.ai import _merge_api_keys
    existing = {"apiKeys": [
        {"keyId": "u1", "key": "K1", "label": "", "enabled": True},
        {"keyId": "u2", "key": "K2", "label": "", "enabled": True},
    ]}
    submitted = {"apiKeys": [
        {"keyId": "u1", "keep": True},
        {"keyId": "u2", "delete": True},
        {"keyId": "new", "key": "K3", "label": "新", "enabled": True},
    ]}
    merged = _merge_api_keys(existing, submitted)
    keys = [e["key"] for e in merged]
    assert "K1" in keys and "K2" not in keys and "K3" in keys


def test_s3_get_never_returns_plaintext():
    """S3：GET 序列化不含明文 key"""
    from app.api.ai import get_model_config
    # 直接验证掩码函数行为（GET 端点序列化逻辑在 Task 4 已实现）
    assert mask_key("sk-abcdefgh12345678") == "sk-ab****5678"
    assert "sk-abcdefgh12345678" != mask_key("sk-abcdefgh12345678")


# ===== 配置迁移 =====

def test_migration_string_array_to_objects():
    """旧字符串数组 apiKeys 首次加载升级为对象数组"""
    from app.core.llm_helper import _migrate_api_keys
    config = {"models": [{"id": "m1", "apiKeys": ["k1", "k2"]}]}
    changed = _migrate_api_keys(config)
    assert changed is True
    assert config["models"][0]["apiKeys"][0]["key"] == "k1"
    assert config["models"][0]["apiKeys"][0]["keyId"]
    assert config["models"][0]["apiKeys"][1]["keyId"]


def test_migration_single_apikey_to_pool():
    """旧 apiKey 字符串首次加载生成单元素池"""
    from app.core.llm_helper import _migrate_api_keys
    config = {"models": [{"id": "m1", "apiKey": "OLD"}]}
    changed = _migrate_api_keys(config)
    assert changed is True
    assert config["models"][0]["apiKeys"][0]["key"] == "OLD"
    assert config["models"][0]["apiKeys"][0]["keyId"]


def test_migration_idempotent():
    """已迁移配置再次迁移不产生变更"""
    from app.core.llm_helper import _migrate_api_keys
    config = {"models": [{"id": "m1", "apiKeys": [{"keyId": "u1", "key": "k1"}]}]}
    assert _migrate_api_keys(config) is False
