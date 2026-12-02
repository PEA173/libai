import pytest
from app.core import dsh_bridge


def test_fallback_candidates_auto_fill_from_models():
    """测试当 fallbackChain 未配置或为空时，自动从 models 中提取后续可用模型作为兜底"""
    cfg = {
        "activeModelId": "agnes-2.5-flash",
        "models": [
            {"provider": "agnes", "modelId": "agnes-2.5-flash", "baseUrl": "https://api.agnes.ai"},
            {"provider": "deepseek", "modelId": "deepseek-chat", "baseUrl": "https://api.deepseek.com"},
            {"provider": "custom", "modelId": "gemini-3.8-flash", "baseUrl": "https://custom.api/v1"},
        ],
        "fallbackPolicy": {
            "enabled": True,
            "maxCandidates": 3,
        },
    }

    candidates = dsh_bridge.fallback_candidates(cfg)
    assert len(candidates) == 3
    # 第一位是用户选中的
    assert candidates[0]["provider"] == "agnes"
    assert candidates[0]["modelId"] == "agnes-2.5-flash"
    assert candidates[0]["source"] == "selected"

    # 第二位和第三位从 models 自动补充
    assert candidates[1]["provider"] == "deepseek"
    assert candidates[1]["modelId"] == "deepseek-chat"
    assert candidates[1]["source"] == "config_models"

    assert candidates[2]["provider"] == "custom"
    assert candidates[2]["modelId"] == "gemini-3.8-flash"
    assert candidates[2]["source"] == "config_models"


def test_fallback_candidates_respects_fallback_chain_first():
    """测试若 fallbackChain 已经显式指定了候选，优先采用 fallbackChain，不足时再补 models"""
    cfg = {
        "activeModelId": "agnes-2.5-flash",
        "models": [
            {"provider": "agnes", "modelId": "agnes-2.5-flash", "baseUrl": "https://api.agnes.ai"},
            {"provider": "deepseek", "modelId": "deepseek-chat", "baseUrl": "https://api.deepseek.com"},
            {"provider": "custom", "modelId": "gemini-3.8-flash", "baseUrl": "https://custom.api/v1"},
        ],
        "fallbackChain": [
            {"provider": "custom", "modelId": "gemini-3.8-flash", "baseUrl": "https://custom.api/v1"},
        ],
        "fallbackPolicy": {
            "enabled": True,
            "maxCandidates": 3,
        },
    }

    candidates = dsh_bridge.fallback_candidates(cfg)
    assert len(candidates) == 3
    assert candidates[0]["modelId"] == "agnes-2.5-flash"
    # fallbackChain 中指定的排在前面
    assert candidates[1]["modelId"] == "gemini-3.8-flash"
    assert candidates[1]["source"] == "fallback"
    # 剩下的一个槽位从 models 中去重补充
    assert candidates[2]["modelId"] == "deepseek-chat"
    assert candidates[2]["source"] == "config_models"


def test_order_candidates_after_rate_limit_failure():
    """测试首选模型遭遇 rate_limited (429) 后，排序时沉底，第二候选跃升为首位"""
    cand1 = {"provider": "agnes", "modelId": "agnes-2.5-flash"}
    cand2 = {"provider": "deepseek", "modelId": "deepseek-chat"}
    candidates = [cand1, cand2]

    # 模拟首选模型遭遇 429 报错并触发冷却
    dsh_bridge.record_candidate_failure(cand1, kind="rate_limited")

    # 排序候选
    ordered = dsh_bridge.order_candidates_for_attempt(candidates)
    assert len(ordered) == 2
    # 此时未冷却的 deepseek 跃升第一位
    assert ordered[0]["provider"] == "deepseek"
    assert ordered[1]["provider"] == "agnes"
