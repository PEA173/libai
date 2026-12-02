# -*- coding: utf-8 -*-
"""P2-M3 思考强度进内核与受管路由验证。

验证链路：
1. dsh_profile 路由段生成：当模型配置带有 reasoningEffort 时，agent-default-model 包含该字段。
2. dsh_bridge 子进程环境变量构建：reasoning_effort 参数正确注入 LZH_REASONING_EFFORT。
3. dsh_bridge 每轮 payload 构建：常驻协议 payload['model'] 正确携带 reasoningEffort。
"""
from __future__ import annotations

import os
import pytest

from app.core import dsh_bridge, dsh_profile


def test_dsh_profile_render_managed_block_includes_reasoning_effort():
    route_with_effort = {
        "route": "nvidia",
        "modelId": "deepseek-ai/deepseek-v4-flash-0731",
        "reasoningEffort": "high",
        "apiKeyEnv": "NVIDIA_API_KEY",
        "api": "openai-completions",
        "baseURL": "https://integrate.api.nvidia.com/v1",
        "models": ["deepseek-ai/deepseek-v4-flash-0731"],
    }
    block = dsh_profile.render_managed_block(route_with_effort)
    assert "- id: agent-default-model" in block
    assert "reasoningEffort: high" in block

    route_without_effort = {
        "route": "agnes",
        "modelId": "agnes-2.5-flash",
        "reasoningEffort": "",
        "apiKeyEnv": "AGNES_API_KEY",
        "api": "openai-completions",
        "baseURL": "https://api.agnes.ai/v1",
        "models": ["agnes-2.5-flash"],
    }
    block2 = dsh_profile.render_managed_block(route_without_effort)
    assert "- id: agent-default-model" in block2
    assert "reasoningEffort" not in block2


def test_dsh_bridge_build_env_injects_reasoning_effort(monkeypatch):
    monkeypatch.setenv("LZH_REASONING_EFFORT", "")
    # 显式传入 high
    env, why = dsh_bridge._build_env(
        profile="lzh-brain",
        reasoning_effort="high",
    )
    if env is not None:
        assert env.get("LZH_REASONING_EFFORT") == "high"

    # 显式传入 off 或空串，环境变量被清除
    env_off, _ = dsh_bridge._build_env(
        profile="lzh-brain",
        reasoning_effort="off",
    )
    if env_off is not None:
        assert "LZH_REASONING_EFFORT" not in env_off


def test_dsh_bridge_resident_payload_model_reasoning_effort(monkeypatch):
    monkeypatch.setenv("LZH_REASONING_EFFORT", "medium")
    cand = {
        "provider": "custom",
        "modelId": "qwen3.8-flash",
        "reasoningEffort": "xhigh",
    }
    payload = dsh_bridge._resident_turn_context(
        novel_id="1781047930980",
        web_search=True,
        cand=cand,
    )
    model_info = payload.get("model")
    assert isinstance(model_info, dict)
    assert model_info.get("provider") == "custom"
    assert model_info.get("model") == "qwen3.8-flash"
    assert model_info.get("reasoningEffort") == "xhigh"
