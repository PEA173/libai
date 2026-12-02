"""
PHASE 5-B 统一 Active Model 回归测试（T-ACTIVE-01 ~ T-ACTIVE-06）

覆盖：
- get_active_model_id() 优先级（activeModelId → defaultModelId → 首个可用）
- set_active_model() 校验与同步
- get_default_model_from_config() 统一走 Active Model
- validate_and_resolve_model() 降级链使用 Active Model
- featureModelMapping 显式覆盖不被 Active Model 绕过
"""
import asyncio
import copy

import pytest

from app.core import llm_helper


def _run(coro):
    return asyncio.run(coro)


def _make_config(active_id="", default_id="", models=None, mapping=None):
    """构造最小化 model_config 结构（不写盘，仅用于函数级测试）"""
    if models is None:
        models = [
            {"id": "model-a", "modelId": "a-model", "provider": "openai",
             "baseUrl": "http://a", "apiKey": "k", "enabled": True},
            {"id": "model-b", "modelId": "b-model", "provider": "deepseek",
             "baseUrl": "http://b", "apiKey": "k", "enabled": True},
            {"id": "model-c", "modelId": "c-model", "provider": "ollama",
             "baseUrl": "http://c", "apiKey": "k", "enabled": False},
        ]
    return {
        "models": models,
        "defaultModelId": default_id,
        "activeModelId": active_id,
        "featureModelMapping": mapping or {},
    }


# ---------- T-ACTIVE-01 activeModelId 优先 ----------
def test_t_active_01_active_id_priority(monkeypatch):
    cfg = _make_config(active_id="model-b", default_id="model-a")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    assert llm_helper.get_active_model_id() == "model-b"


# ---------- T-ACTIVE-02 activeModelId 失效回退 defaultModelId ----------
def test_t_active_02_active_invalid_falls_back_default(monkeypatch):
    cfg = _make_config(active_id="ghost", default_id="model-a")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    assert llm_helper.get_active_model_id() == "model-a"


# ---------- T-ACTIVE-03 全部失效回退首个可用 ----------
def test_t_active_03_all_invalid_falls_back_first(monkeypatch):
    cfg = _make_config(active_id="ghost", default_id="ghost2")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    assert llm_helper.get_active_model_id() == "model-a"


# ---------- T-ACTIVE-04 无任何可用模型返回空 ----------
def test_t_active_04_no_available_returns_empty(monkeypatch):
    cfg = _make_config(models=[{"id": "x", "enabled": False}])
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    assert llm_helper.get_active_model_id() == ""


# ---------- T-ACTIVE-05 set_active_model 校验与同步 ----------
def test_t_active_05_set_active_model(monkeypatch):
    cfg = _make_config(active_id="model-a", default_id="model-a")
    saved = {}

    def fake_save(config):
        saved["config"] = copy.deepcopy(config)

    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    monkeypatch.setattr(llm_helper, "save_model_config", fake_save)

    # 切换到 model-b：activeModelId 与 defaultModelId 同步
    assert llm_helper.set_active_model("model-b") is True
    assert saved["config"]["activeModelId"] == "model-b"
    assert saved["config"]["defaultModelId"] == "model-b"

    # 拒绝不存在的模型
    assert llm_helper.set_active_model("ghost") is False
    # 拒绝未启用的模型
    assert llm_helper.set_active_model("model-c") is False


# ---------- T-ACTIVE-06 get_default_model_from_config 走 Active Model ----------
def test_t_active_06_default_uses_active(monkeypatch):
    cfg = _make_config(active_id="model-b", default_id="model-a")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    provider, model_id, api_key, base_url = llm_helper.get_default_model_from_config()
    assert model_id == "b-model"
    assert provider == "deepseek"
    assert base_url == "http://b"


# ---------- T-ACTIVE-07 validate_and_resolve_model 降级链使用 Active Model ----------
def test_t_active_07_validate_fallback_uses_active(monkeypatch):
    cfg = _make_config(active_id="model-b", default_id="model-a")
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    # 传入已删除的模型 id，应回退到 Active Model（model-b）
    provider, model_id, api_key, base_url, resolved_id = \
        llm_helper.validate_and_resolve_model(model_id="ghost")
    assert resolved_id == "model-b"
    assert model_id == "b-model"


# ---------- T-ACTIVE-08 featureModelMapping 显式覆盖 ----------
def test_t_active_08_feature_mapping_override(monkeypatch):
    cfg = _make_config(
        active_id="model-b",
        default_id="model-a",
        mapping={"ser": "model-a"},
    )
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    provider, model_id, api_key, base_url, resolved_id = \
        llm_helper.validate_and_resolve_model(feature_domain="ser")
    # 功能域显式映射优先于 Active Model
    assert resolved_id == "model-a"
    assert model_id == "a-model"
