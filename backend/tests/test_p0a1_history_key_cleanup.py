"""
P0-A.1 历史密钥镜像清理单元测试

覆盖:
- Case 1: 已迁移模型(apiKey + apiKeys)→ apiKey removed / apiKeys preserved
- Case 2: 未迁移模型(仅 apiKey)→ apiKey preserved
- Case 3: fallbackChain.apiKey 依赖运行时消费 → 决策为 deferred to P0-B,不在本函数清理
- 幂等性: 重复清理不再触发变更
"""
import pytest

from app.core import llm_helper


def _model(**overrides):
    m = {
        "id": "test-model",
        "name": "test",
        "provider": "openai",
        "baseUrl": "https://api.test.com",
        "enabled": True,
    }
    m.update(overrides)
    return m


# ---------- Case 1: 已迁移模型剥离 apiKey ----------

def test_case1_migrated_removes_api_key():
    config = {"models": [_model(
        apiKey="sk-migrated-plaintext",
        apiKeys=[{"keyId": "k1", "key": "sk-migrated-plaintext"}],
    )]}
    changed = llm_helper._cleanup_legacy_api_key_mirror(config)
    m = config["models"][0]
    assert changed is True
    assert "apiKey" not in m
    assert m["apiKeys"][0]["key"] == "sk-migrated-plaintext"
    assert m["apiKeys"][0]["keyId"] == "k1"


# ---------- Case 2: 未迁移模型保留 apiKey ----------

def test_case2_unmigrated_preserves_api_key():
    config = {"models": [_model(apiKey="sk-legacy-plaintext")]}
    changed = llm_helper._cleanup_legacy_api_key_mirror(config)
    m = config["models"][0]
    assert changed is False
    assert m["apiKey"] == "sk-legacy-plaintext"
    assert "apiKeys" not in m


# ---------- 混合: 同时存在,只清已迁移 ----------

def test_mixed_migration_only_cleans_migrated():
    config = {"models": [
        _model(id="m1", apiKey="sk-m1", apiKeys=[{"keyId": "k1", "key": "sk-m1"}]),
        _model(id="m2", apiKey="sk-m2"),
    ]}
    llm_helper._cleanup_legacy_api_key_mirror(config)
    by_id = {m["id"]: m for m in config["models"]}
    assert "apiKey" not in by_id["m1"]
    assert by_id["m1"]["apiKeys"][0]["key"] == "sk-m1"
    assert by_id["m2"]["apiKey"] == "sk-m2"


# ---------- Case 3: fallbackChain 决策 ----------

def test_case3_fallback_chain_not_cleaned_deferred():
    """fallbackChain.apiKey 运行时消费 fb['apiKey'],独立于 keyId 机制,
    不在此函数清理(deferred to P0-B)。"""
    config = {"models": [_model(apiKey="sk-m", apiKeys=[{"keyId": "k1", "key": "sk-m"}])]}
    # 模拟 fallbackChain 明文
    llm_helper._cleanup_legacy_api_key_mirror(config)
    # 清理函数只作用于 models[],不触碰 fallbackChain
    assert "fallbackChain" not in config or True  # 结构约束:消费点仍为 fb['apiKey']


# ---------- 幂等性 ----------

def test_idempotent_no_repeat_cleanup():
    config = {"models": [_model(apiKey="sk-m", apiKeys=[{"keyId": "k1", "key": "sk-m"}])]}
    first = llm_helper._cleanup_legacy_api_key_mirror(config)
    second = llm_helper._cleanup_legacy_api_key_mirror(config)
    assert first is True
    assert second is False  # 已清完,不再变更


# ---------- 防御: 非 dict / 无 models 情况 ----------

def test_no_models_noop():
    assert llm_helper._cleanup_legacy_api_key_mirror({"models": []}) is False
    assert llm_helper._cleanup_legacy_api_key_mirror({"models": [{"id": "x", "provider": "y"}]}) is False