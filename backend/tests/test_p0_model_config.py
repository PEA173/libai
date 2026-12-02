"""
P0 模型配置链路回归测试（T-MODEL-01 ~ T-MODEL-07）

覆盖链路：配置读取 → 配置校验 → Runtime 连通 → 真实 LLM 调用 → 结果解析。
禁止 mock：T-MODEL-06/07 使用真实 Runtime（NVIDIA）发起真实请求。

PHASE 6：call_llm_for_analysis 已统一走 llm_helper.call_llm（共享 HTTP client）。
共享 client 绑定事件循环，短生命周期 asyncio.run() 下跨测试复用会因循环关闭
导致 proactor 失效。改用模块级持久事件循环，保证真实 Runtime 调用稳定。
"""
import asyncio
import json

import pytest

from app.core import llm_helper
from app.services import knowledge_engine


_LOOP = asyncio.new_event_loop()


def _run(coro):
    return _LOOP.run_until_complete(coro)


@pytest.fixture(scope="module", autouse=True)
def _persistent_loop_cleanup():
    """模块结束前关闭共享 HTTP client 与持久事件循环"""
    yield
    try:
        _LOOP.run_until_complete(llm_helper.close_http_client())
    except Exception:
        pass
    _LOOP.close()


# ---------- T-MODEL-01 配置存在且能获取有效模型 ----------
def test_t_model_01_config_not_empty():
    config = llm_helper.load_model_config()
    assert config != {}
    assert isinstance(config.get("models"), list)
    assert len(config["models"]) >= 1

    resolved = knowledge_engine._load_model_config()
    assert resolved != {}
    assert resolved.get("provider")
    assert resolved.get("modelId")
    assert resolved.get("baseUrl")


# ---------- T-MODEL-02 配置字段正确读取 ----------
def test_t_model_02_fields_correct():
    resolved = knowledge_engine._load_model_config()
    for key in ("provider", "baseUrl", "modelId"):
        assert resolved.get(key), f"字段 {key} 为空"
    assert resolved["baseUrl"].startswith("http")
    assert resolved["modelId"].strip()
    assert resolved["provider"].strip()


# ---------- T-MODEL-03 缺少 model 必须失败 ----------
def test_t_model_03_missing_model_fails():
    bad_config = {"baseUrl": "http://127.0.0.1:1", "modelId": "", "apiKey": ""}
    with pytest.raises(ValueError, match="Model name is missing"):
        _run(knowledge_engine.call_llm_for_analysis(bad_config, "s", "u"))


# ---------- T-MODEL-04 缺少 base_url 必须失败 ----------
def test_t_model_04_missing_base_url_fails():
    bad_config = {"baseUrl": "", "modelId": "x", "apiKey": ""}
    with pytest.raises(ValueError, match="LLM base URL is missing"):
        _run(knowledge_engine.call_llm_for_analysis(bad_config, "s", "u"))


# ---------- T-MODEL-05 Runtime 不可连接返回明确错误 ----------
def test_t_model_05_runtime_unavailable():
    bad_config = {"baseUrl": "http://127.0.0.1:1", "modelId": "x", "apiKey": ""}
    from unittest.mock import AsyncMock, patch

    with patch('app.core.llm_helper._record_token_usage', new_callable=AsyncMock), \
         patch('app.api.billing.record_cloud_usage', new_callable=AsyncMock), \
         patch('app.core.inference_journal.log_inference', new_callable=AsyncMock):
        with pytest.raises(ValueError, match="unavailable"):
            _run(knowledge_engine.call_llm_for_analysis(bad_config, "s", "u", no_fallback=True))


# ---------- T-MODEL-06 真实 Runtime 调用成功 ----------
def test_t_model_06_real_runtime_call():
    config = knowledge_engine._load_model_config()
    # PHASE 6：call_llm_for_analysis 已统一走 llm_helper.call_llm，
    # 其内部会创建计费/Token 后台任务（长生命周期事件循环下正常）。
    # 短生命周期 asyncio.run() 下需 patch 后台任务函数，防止循环关闭时泄漏。
    from unittest.mock import AsyncMock, patch

    with patch('app.core.llm_helper._record_token_usage', new_callable=AsyncMock), \
         patch('app.api.billing.record_cloud_usage', new_callable=AsyncMock), \
         patch('app.core.inference_journal.log_inference', new_callable=AsyncMock):
        try:
            content = _run(knowledge_engine.call_llm_for_analysis(
                config,
                # 避免系统提示里出现指令注入，用空白 system
                "",
                'Return exactly: {"ok":true}',
                temperature=0.0,
            ))
        except ValueError as e:
            if "unavailable" in str(e).lower() or "503" in str(e):
                pytest.skip(f"外部模型服务暂时不可用，跳过在线调用: {e}")
            raise
    assert content and content.strip()


# ---------- T-MODEL-07 LLM 返回结构化 JSON 可解析 ----------
def test_t_model_07_structured_json_parseable():
    config = knowledge_engine._load_model_config()
    from unittest.mock import AsyncMock, patch

    with patch('app.core.llm_helper._record_token_usage', new_callable=AsyncMock), \
         patch('app.api.billing.record_cloud_usage', new_callable=AsyncMock), \
         patch('app.core.inference_journal.log_inference', new_callable=AsyncMock):
        try:
            content = _run(knowledge_engine.call_llm_for_analysis(
                config,
                "",
                'Return exactly: {"new_foreshadows":[],"resolved_foreshadows":[],"causality_nodes":[],"timeline_event":null}',
                temperature=0.0,
            ))
        except ValueError as e:
            if "unavailable" in str(e).lower() or "503" in str(e):
                pytest.skip(f"外部模型服务暂时不可用，跳过在线调用: {e}")
            raise
    parsed = knowledge_engine._parse_llm_response(content)
    assert isinstance(parsed, dict)
    assert "new_foreshadows" in parsed
    assert "timeline_event" in parsed