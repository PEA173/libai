# backend/tests/test_cache_control_injector.py
"""CacheControlInjector 单元测试"""
import pytest
from app.core.cache_control_injector import CacheControlInjector


@pytest.fixture
def injector():
    return CacheControlInjector()


def test_inject_anthropic_adds_cache_control(injector):
    """Anthropic provider 应在层 2 system 消息上添加 cache_control"""
    messages = [
        {"role": "system", "content": "层1静态规则"},
        {"role": "system", "content": "层2设定背景"},
        {"role": "user", "content": "你好"},
    ]
    result, extra = injector.inject(messages, "anthropic", novel_id=1, layer2_hash="abc123def456")

    # 层 2 的 content 应变为 content array 格式，末尾带 cache_control
    layer2 = result[1]
    assert isinstance(layer2["content"], list), "Anthropic 层 2 content 应为 list 格式"
    last_block = layer2["content"][-1]
    assert last_block.get("cache_control") == {"type": "ephemeral"}

    # 无额外 payload 参数
    assert extra == {}


def test_inject_openai_adds_prompt_cache_key(injector):
    """OpenAI provider 应返回 prompt_cache_key"""
    messages = [
        {"role": "system", "content": "层1"},
        {"role": "system", "content": "层2"},
        {"role": "user", "content": "你好"},
    ]
    result, extra = injector.inject(messages, "openai", novel_id=42, layer2_hash="abc123def456")

    # 消息不变
    assert result == messages
    # payload 附加参数
    assert "prompt_cache_key" in extra
    assert "42" in extra["prompt_cache_key"]
    assert "abc123de" in extra["prompt_cache_key"]  # hash 前 8 位


def test_inject_deepseek_no_action(injector):
    """DeepSeek provider 无动作（靠前缀稳定性自动缓存）"""
    messages = [
        {"role": "system", "content": "层1"},
        {"role": "system", "content": "层2"},
        {"role": "user", "content": "你好"},
    ]
    result, extra = injector.inject(messages, "deepseek", novel_id=1, layer2_hash="hash123")

    assert result == messages
    assert extra == {}


def test_inject_ollama_no_action(injector):
    """Ollama provider 无动作"""
    messages = [
        {"role": "system", "content": "层1"},
        {"role": "user", "content": "你好"},
    ]
    result, extra = injector.inject(messages, "ollama", novel_id=1, layer2_hash="hash123")

    assert result == messages
    assert extra == {}


def test_inject_anthropic_preserves_layer1(injector):
    """Anthropic 注入不应修改层 1"""
    messages = [
        {"role": "system", "content": "层1静态规则"},
        {"role": "system", "content": "层2设定背景"},
        {"role": "user", "content": "你好"},
    ]
    result, _ = injector.inject(messages, "anthropic", novel_id=1, layer2_hash="hash")

    # 层 1 不变
    assert result[0]["content"] == "层1静态规则"


def test_inject_google_no_action(injector):
    """Google provider 无动作"""
    messages = [
        {"role": "system", "content": "层1"},
        {"role": "user", "content": "你好"},
    ]
    result, extra = injector.inject(messages, "google", novel_id=1, layer2_hash="hash")

    assert result == messages
    assert extra == {}
