"""模型引擎残留第 1/2/5/6/7 项回归（沙箱审计 §5）。

1 payload apiKey/baseUrl 透传（非流式收集器 + provider 绑定不串 key）
2 baseUrl 归一化（直连与 DSH 共用口径）/ 英伟达默认模型单源 / glm 诊断提示
5 常驻换 key 指纹作废
6 DSH 非流式 step usage 落账 / cloud estimated 标注
7 健康探针 get_all_pools_status
"""
import json
import time

import pytest

from app.core import dsh_bridge
from app.core.provider_catalog import normalize_openai_base_url


# ---------- 2. baseUrl 归一化 ----------

@pytest.mark.parametrize(
    "raw,provider,expected",
    [
        # nvidia 少 /v1 自动补
        ("https://integrate.api.nvidia.com", "nvidia",
         "https://integrate.api.nvidia.com/v1"),
        ("https://integrate.api.nvidia.com/", "nvidia",
         "https://integrate.api.nvidia.com/v1"),
        # 已带 /v1 不动
        ("https://integrate.api.nvidia.com/v1", "nvidia",
         "https://integrate.api.nvidia.com/v1"),
        # 全路径去重
        ("https://integrate.api.nvidia.com/v1/chat/completions", "nvidia",
         "https://integrate.api.nvidia.com/v1"),
        ("https://api.deepseek.com/v1/chat/completions/", "deepseek",
         "https://api.deepseek.com/v1"),
        # 全路径挂根：剥完不补 /v1（端点本就挂根）
        ("https://example.com/chat/completions", "custom",
         "https://example.com"),
        # perplexity 官方根端点不补
        ("https://api.perplexity.ai", "perplexity",
         "https://api.perplexity.ai"),
        # openrouter 存成 /api 补 /v1
        ("https://openrouter.ai/api", "openrouter",
         "https://openrouter.ai/api/v1"),
        # 版本段/挂载路径原样保留
        ("https://ark.cn-beijing.volces.com/api/v3", "doubao",
         "https://ark.cn-beijing.volces.com/api/v3"),
        ("https://open.bigmodel.cn/api/paas/v4", "zhipu",
         "https://open.bigmodel.cn/api/paas/v4"),
        ("https://generativelanguage.googleapis.com/v1beta/openai", "google",
         "https://generativelanguage.googleapis.com/v1beta/openai"),
        ("https://api.deepinfra.com/v1/openai", "deepinfra",
         "https://api.deepinfra.com/v1/openai"),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qianwen",
         "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        # ollama/llama_server 根地址补 /v1（DSH 路由与直连同口径）
        ("http://127.0.0.1:11434", "ollama", "http://127.0.0.1:11434/v1"),
        ("http://127.0.0.1:8080", "llama_server", "http://127.0.0.1:8080/v1"),
        # 空/非 http 原样
        ("", "nvidia", ""),
        ("127.0.0.1:8080", "llama_server", "127.0.0.1:8080"),
    ],
)
def test_normalize_openai_base_url(raw, provider, expected):
    assert normalize_openai_base_url(raw, provider) == expected


def test_nvidia_default_model_single_source():
    """英伟达默认模型只认 llm_helper 一处，ai.py provider 列表引用它。"""
    from pathlib import Path

    from app.core.llm_helper import PROVIDER_DEFAULT_MODELS

    assert PROVIDER_DEFAULT_MODELS["nvidia"]
    ai_src = (
        Path(__file__).resolve().parents[1] / "app" / "api" / "ai.py"
    ).read_text(encoding="utf-8")
    assert 'PROVIDER_DEFAULT_MODELS.get("nvidia"' in ai_src
    assert '"defaultModel": "meta/llama-3-70b-instruct"' not in ai_src


def test_glm53_flash_no_fabricated_alias_but_diagnosis_hint():
    from app.core.llm_helper import _MODEL_ALIASES, _resolve_model_alias
    from app.core.model_diagnose import classify_failure, unverified_model_alias_hint

    # 无依据不编造映射：原样保留
    assert "z-ai/glm-5.3-flash" not in _MODEL_ALIASES
    assert _resolve_model_alias("z-ai/glm-5.3-flash") == "z-ai/glm-5.3-flash"
    # 诊断登记提示
    assert "不要改名猜测" in unverified_model_alias_hint("nvidia", "z-ai/glm-5.3-flash")
    out = classify_failure(
        404,
        body='{"detail": "Function x: Not found for account y"}',
        provider="nvidia",
        model_id="z-ai/glm-5.3-flash",
    )
    assert out["reason"] == "model_not_entitled"
    assert "不要改名猜测" in out["advice"]


# ---------- 1. provider 绑定不串 key ----------

@pytest.fixture()
def two_provider_cfg(tmp_path, monkeypatch):
    cfg = {
        "models": [
            {
                "id": "m1", "modelId": "agnes-3.0-flash", "provider": "agnes",
                "baseUrl": "https://api.agnes-ai.cn/v1", "enabled": True,
                "apiKeys": [{"key": "config-agnes-key", "enabled": True}],
            },
            {
                "id": "m2", "modelId": "custom-model", "provider": "custom",
                "baseUrl": "https://custom.example/v1", "enabled": True,
                "apiKeys": [{"key": "config-custom-key", "enabled": True}],
            },
        ],
        "providers": [],
    }
    path = tmp_path / "model_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: path)
    monkeypatch.setattr(dsh_bridge, "_profile_route_declarations", lambda name: ([], ""))
    monkeypatch.setattr(dsh_bridge, "_profile_default_model", lambda name: ("", "", ""))
    return path


def test_override_key_bound_to_provider_not_env_name(two_provider_cfg):
    """agnes/custom 同 env 名 LZH_LLM_KEY：绑 agnes 的临时 key 不串到 custom 候选。"""
    env = {}
    ok, why = dsh_bridge._inject_provider_key(
        env,
        profile="lzh-brain",
        candidate={"provider": "custom", "modelId": "custom-model",
                   "baseUrl": "https://custom.example/v1"},
        override_key="temp-agnes-key",
        override_provider="agnes",
    )
    assert ok
    assert env[dsh_bridge._key_env_for("custom")] == "config-custom-key"
    assert "temp-agnes-key" not in env.values()
    assert "未注入" in why

    env2 = {}
    ok2, _ = dsh_bridge._inject_provider_key(
        env2,
        profile="lzh-brain",
        candidate={"provider": "agnes", "modelId": "agnes-3.0-flash",
                   "baseUrl": "https://api.agnes-ai.cn/v1"},
        override_key="temp-agnes-key",
        override_provider="agnes",
    )
    assert ok2
    assert env2[dsh_bridge._key_env_for("agnes")] == "temp-agnes-key"


def test_payload_binding_and_base_url_only_on_bound_provider():
    cands = [
        {"provider": "agnes", "modelId": "a", "baseUrl": "https://a.example/v1"},
        {"provider": "custom", "modelId": "c", "baseUrl": "https://c.example/v1"},
    ]
    assert dsh_bridge._payload_override_binding("", "agnes", cands) == "agnes"
    assert dsh_bridge._payload_override_binding("custom", "agnes", cands) == "custom"
    assert dsh_bridge._payload_override_binding("", "", cands) == "agnes"
    out = dsh_bridge._apply_payload_base_url(
        cands, binding="agnes", base_url="https://temp.example/v1"
    )
    assert out[0]["baseUrl"] == "https://temp.example/v1"
    assert out[1]["baseUrl"] == "https://c.example/v1"
    # 不改原候选对象
    assert cands[0]["baseUrl"] == "https://a.example/v1"


def test_pick_model_provider_only():
    cfg = {"models": [
        {"id": "1", "modelId": "a1", "provider": "agnes", "enabled": True},
        {"id": "2", "modelId": "n1", "provider": "nvidia", "enabled": True},
        {"id": "3", "modelId": "n2", "provider": "nvidia", "enabled": False},
    ], "activeModelId": "1"}
    assert dsh_bridge._pick_model(cfg, provider="nvidia")["modelId"] == "n1"
    assert dsh_bridge._pick_model(cfg, provider="nope") is None
    assert dsh_bridge._pick_model(cfg)["modelId"] == "a1"


@pytest.mark.asyncio
async def test_collect_stream_as_task_passes_override_and_records_usage(monkeypatch):
    """非流式收集器：api_key/base_url 透传流式，step usage 聚合落账一次。"""
    seen = {}

    async def fake_stream(prompt, **kwargs):
        seen.update(kwargs)
        yield {"type": "content", "content": "你好"}
        yield {"type": "status", "phase": "step_end",
               "usage": {"inputTokens": 100, "outputTokens": 20,
                         "cacheReadTokens": 30, "totalTokens": 150}}
        yield {"type": "status", "phase": "step_end",
               "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}}
        yield {"type": "done", "session_id": "session-x"}

    recorded = []
    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(dsh_bridge, "load_dsh_session", lambda sid: "")
    monkeypatch.setattr(dsh_bridge, "remember_dsh_session", lambda sid, dsid: None)
    monkeypatch.setattr(
        dsh_bridge, "record_dsh_step_usage",
        lambda usage, **kw: recorded.append((usage, kw)) or True,
    )
    result = await dsh_bridge._collect_stream_as_task(
        "hi", tier="global", timeout_s=10, profile=None, novel_id=None,
        web_search=None, author_rules=True, reasoning_effort=None,
        model_id="m1", provider="agnes", chat_session_id="chat-1",
        started=time.monotonic(),
        api_key="temp-key", override_provider="agnes",
        base_url="https://temp.example/v1",
    )
    assert seen["api_key"] == "temp-key"
    assert seen["override_provider"] == "agnes"
    assert seen["base_url"] == "https://temp.example/v1"
    assert result.ok and result.text == "你好"
    assert result.tokens_used == 165
    # input 100 + cache 30（total 150 > 120 补 cache）+ 第二步 10
    assert result.usage == {
        "prompt_tokens": 140, "completion_tokens": 25,
        "cached_tokens": 30, "total_tokens": 165,
    }
    assert len(recorded) == 1
    assert recorded[0][1] == {"model_id": "m1", "provider": "agnes"}


@pytest.mark.asyncio
async def test_run_assistant_task_with_session_passes_override(monkeypatch):
    seen = {}

    async def fake_collect(prompt, **kwargs):
        seen.update(kwargs)
        return dsh_bridge.DshResult(ok=True, status=dsh_bridge.STATUS_OK, text="ok")

    monkeypatch.setattr(dsh_bridge, "_collect_stream_as_task", fake_collect)
    result = await dsh_bridge.run_assistant_task(
        "hi", chat_session_id="chat-1",
        api_key="temp-key", override_provider="agnes",
        base_url="https://temp.example/v1",
    )
    assert result.ok
    assert seen["api_key"] == "temp-key"
    assert seen["override_provider"] == "agnes"
    assert seen["base_url"] == "https://temp.example/v1"


def test_incubate_request_fields_parse():
    from app.api.incubate import AssistantRequest, GenerateStageRequest

    req = AssistantRequest(
        stage="title", content="x", provider="agnes",
        apiKey="temp-key", baseUrl="https://temp.example/v1",
    )
    assert (req.provider, req.apiKey, req.baseUrl) == (
        "agnes", "temp-key", "https://temp.example/v1",
    )
    stage = GenerateStageRequest(
        stage="title", provider="nvidia",
        apiKey="temp-key-2", baseUrl="https://integrate.api.nvidia.com",
    )
    assert (stage.provider, stage.apiKey) == ("nvidia", "temp-key-2")


@pytest.mark.asyncio
async def test_incubate_generation_passes_override_to_dsh(monkeypatch):
    from app.api import incubate

    seen = {}

    async def fake_task(prompt, **kwargs):
        seen.update(kwargs)
        return dsh_bridge.DshResult(ok=True, status=dsh_bridge.STATUS_OK, text="生成结果")

    monkeypatch.setattr(incubate, "INCUBATE_TOOL_LOOP", True)
    monkeypatch.setattr(dsh_bridge, "run_assistant_task", fake_task)
    out = await incubate._call_incubate_generation(
        [{"role": "user", "content": "hi"}],
        model_id="m1", provider="agnes",
        api_key_override="temp-key", base_url_override="https://temp.example/v1",
    )
    assert out == "生成结果"
    assert seen["api_key"] == "temp-key"
    assert seen["override_provider"] == "agnes"
    assert seen["base_url"] == "https://temp.example/v1"
    assert seen["provider"] == "agnes" and seen["model_id"] == "m1"


# ---------- 5. 常驻换 key ----------

@pytest.mark.asyncio
async def test_resident_pin_carries_key_fp_and_change_forgets(monkeypatch):
    sig = "test-sig-key-change"
    dsh_bridge._RESIDENT_PINS[sig] = {
        "cand": {"provider": "agnes", "modelId": "a1"},
        "selected": ("agnes", "a1"),
        "key_fp": "oldfp1234567",
    }
    try:
        pin = dsh_bridge.resident_pin(sig)
        assert pin["key_fp"] == "oldfp1234567"

        forgotten = []

        async def fake_forget(signature, *, reason):
            forgotten.append((signature, reason))
            dsh_bridge._RESIDENT_PINS.pop(signature, None)
            return True

        monkeypatch.setattr(dsh_bridge, "_forget_resident", fake_forget)
        # 指纹未变：不作废
        monkeypatch.setattr(
            dsh_bridge, "_config_key_fingerprint", lambda provider: "oldfp1234567"
        )
        assert await dsh_bridge._forget_resident_if_key_changed(sig, "agnes") is False
        assert forgotten == []
        # 换 key：作废重建
        monkeypatch.setattr(
            dsh_bridge, "_config_key_fingerprint", lambda provider: "newfp7654321"
        )
        assert await dsh_bridge._forget_resident_if_key_changed(sig, "agnes") is True
        assert forgotten == [(sig, "config_key_changed")]
        # 无钉死记录：不作废
        assert await dsh_bridge._forget_resident_if_key_changed(sig, "agnes") is False
    finally:
        dsh_bridge._RESIDENT_PINS.pop(sig, None)


# ---------- 6. cloud estimated ----------

@pytest.mark.asyncio
async def test_record_cloud_usage_marks_estimated(monkeypatch):
    from app.api import billing

    captured = {}

    class FakeDB:
        async def execute(self, sql, params=()):
            captured["sql"] = sql
            captured["params"] = params

        async def commit(self):
            captured["committed"] = True

        async def close(self):
            pass

    async def fake_get_db(*args, **kwargs):
        return FakeDB()

    monkeypatch.setattr(billing, "get_standalone_db", fake_get_db)
    await billing.record_cloud_usage(
        "m1", "deepseek", 100, 50, duration_ms=10, estimated=True
    )
    assert "estimated" in captured["sql"]
    assert captured["params"][-1] == 1
    assert captured["committed"] is True


# ---------- 7. 健康探针密钥池 ----------

def test_get_all_pools_status_no_plaintext_and_expiry():
    from app.core.key_rotator import (
        KeyPool, KeyPoolManager, KeyState, STATUS_COOLDOWN, STATUS_NORMAL,
    )

    mgr = KeyPoolManager()
    pool = KeyPool(base_url="https://x.example/v1")
    pool.keys = [
        KeyState(key_id="k1", key="secret-value-1", status=STATUS_COOLDOWN,
                 cooldown_until=time.time() + 60),
        KeyState(key_id="k2", key="secret-value-2", status=STATUS_COOLDOWN,
                 cooldown_until=time.time() - 5),  # 已到期 → normal
        KeyState(key_id="k3", key="secret-value-3", enabled=False),
    ]
    mgr._pools[pool.base_url] = pool
    status = mgr.get_all_pools_status()
    info = status["https://x.example/v1"]
    assert info["total"] == 3 and info["enabled_total"] == 2
    assert info["available"] == 1 and info["cooled"] == 1
    by_id = {k["key_id"]: k for k in info["keys"]}
    assert by_id["k1"]["status"] == STATUS_COOLDOWN
    assert by_id["k1"]["cooldown_remaining_s"] > 0
    assert by_id["k2"]["status"] == STATUS_NORMAL
    blob = json.dumps(status)
    assert "secret-value" not in blob


@pytest.mark.asyncio
async def test_health_probe_key_pool_all_cooled(tmp_path, monkeypatch):
    from app.core import key_rotator
    from app.services import health_diagnostics_v2 as hv2

    class FakeManager:
        def get_all_pools_status(self):
            return {
                "https://x.example/v1": {"keys": [
                    {"enabled": True, "status": "cooldown"},
                    {"enabled": True, "status": "permission"},
                    {"enabled": False, "status": "normal"},
                ]},
                "https://y.example/v1": {"keys": [
                    {"enabled": True, "status": "normal"},
                ]},
            }

    monkeypatch.setattr(key_rotator, "get_key_pool_manager", lambda: FakeManager())
    monkeypatch.setattr(
        "app.core.inference_journal.get_journal_dir", lambda: tmp_path
    )
    _status, _summary, issues = await hv2._check_key_pool_and_recent_errors()
    ids = [i.get("id") or i.get("issue_id") for i in issues]
    assert "key_pool_all_cooled" in ids


# ---------- 7. 回落模型引用保存 ----------
@pytest.mark.asyncio
async def test_fallback_chain_refs_resolved_server_side(monkeypatch):
    from app.api import ai as ai_mod

    cfg = {"models": [{
        "id": "m1", "provider": "agnes", "modelId": "agnes-3.0-flash",
        "baseUrl": "https://api.agnes-ai.cn/v1",
        "apiKeys": [{"keyId": "k1", "key": "sk-test", "enabled": True}],
    }]}
    saved = {}
    monkeypatch.setattr(ai_mod, "load_model_config", lambda: cfg)
    monkeypatch.setattr(ai_mod, "save_model_config", lambda c, allow_shrink=False: saved.update(c))
    resp = await ai_mod.update_model_config(
        {"fallbackChain": [{"provider": "agnes", "modelId": "agnes-3.0-flash"}]})
    assert resp["code"] == 0
    assert saved["fallbackChain"][0]["baseUrl"] == "https://api.agnes-ai.cn/v1"
    assert saved["fallbackChain"][0]["apiKey"] == "sk-test"
    bad = await ai_mod.update_model_config(
        {"fallbackChain": [{"provider": "nope", "modelId": "x"}]})
    assert bad.status_code == 400
