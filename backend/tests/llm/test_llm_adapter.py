# backend/tests/llm/test_llm_adapter.py
"""M2.18 T1 - LLM Adapter 基础架构测试 (TDD RED 阶段)"""
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.llm.adapter.base import LLMAdapter
from app.llm.adapter.openai import OpenAIAdapter
from app.llm.adapter.local_model import LocalLlamaAdapter
from app.llm.adapter.qwen import QwenAdapter
from app.llm.adapter import AdapterFactory


# === 辅助函数：创建 mock 模块 ===

def _create_mock_llama_module():
    """创建 mock 的 llama_cpp 模块"""
    mock_module = MagicMock()
    mock_module.Llama = MagicMock()
    return mock_module


def _create_mock_openai_module():
    """创建 mock 的 openai 模块"""
    mock_module = MagicMock()
    mock_module.AsyncOpenAI = MagicMock()
    return mock_module


# === 测试用例 ===

class TestLLMAdapterProtocol:
    """LLMAdapter Protocol 定义测试"""

    def test_protocol_is_runtime_checkable(self):
        """验证 Protocol 是 runtime_checkable"""
        is_protocol = (
            hasattr(LLMAdapter, '_is_runtime_checkable') or
            hasattr(LLMAdapter, '__protocol_attrs__') or
            hasattr(LLMAdapter, '_is_protocol')
        )
        assert is_protocol, "LLMAdapter 应该是一个 Protocol"


class TestAdapterFactory:
    """AdapterFactory 工厂模式测试"""

    def test_adapter_factory_create_openai(self):
        """验证工厂能创建 OpenAIAdapter 实例"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = AdapterFactory.create("openai", api_key="test", model="gpt-4")
        assert isinstance(adapter, OpenAIAdapter)
        assert adapter.model_name == "gpt-4"

    def test_adapter_factory_create_local(self):
        """验证工厂能创建 LocalLlamaAdapter 实例"""
        mock_llama_mod = _create_mock_llama_module()
        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = AdapterFactory.create("local", model_path="/path/to/model")
        assert isinstance(adapter, LocalLlamaAdapter)
        assert "local" in adapter.model_name

    def test_adapter_factory_create_qwen(self):
        """验证工厂能创建 QwenAdapter 实例"""
        adapter = AdapterFactory.create("qwen", api_key="test")
        assert isinstance(adapter, QwenAdapter)

    def test_adapter_factory_unknown_provider(self):
        """验证未知 provider 抛出 ValueError"""
        with pytest.raises(ValueError, match="Unknown provider"):
            AdapterFactory.create("unknown")

    def test_adapter_factory_register_custom(self):
        """验证 register 方法允许注册自定义 adapter"""
        class CustomAdapter:
            @property
            def model_name(self) -> str:
                return "custom"

            async def generate(self, prompt: str, **kwargs) -> str:
                return ""

        AdapterFactory.register("custom", CustomAdapter)
        adapter = AdapterFactory.create("custom")
        assert adapter.model_name == "custom"


class TestOpenAIAdapter:
    """OpenAIAdapter 属性测试"""

    def test_model_name_property(self):
        """验证 model_name 属性返回正确的模型名"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = OpenAIAdapter(api_key="test", model="gpt-4-turbo")
        assert adapter.model_name == "gpt-4-turbo"

    def test_max_tokens_property(self):
        """验证 max_tokens 属性返回正整数"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = OpenAIAdapter(api_key="test")
        assert adapter.max_tokens > 0

    def test_no_direct_sdk_client(self):
        """P1-10: adapter 不再持有直连 SDK 客户端，全部走 llm_helper。"""
        adapter = OpenAIAdapter(api_key="test-key", model="gpt-4")
        assert not hasattr(adapter, "_client")

    @pytest.mark.asyncio
    async def test_generate_uses_llm_helper(self, monkeypatch):
        """P1-10：非流式 generate 必须走统一网关，不直连 SDK。"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = OpenAIAdapter(api_key="test", model="gpt-4")
        calls = []

        async def fake_call_llm(messages, **kwargs):
            calls.append((messages, kwargs))
            return "gateway-ok"

        monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)
        out = await adapter.generate("hello", temperature=0.2, max_tokens=32)
        assert out == "gateway-ok"
        assert calls and calls[0][1]["provider"] == "openai"
        assert calls[0][1]["max_tokens"] == 32

    @pytest.mark.asyncio
    async def test_generate_stream_yields_chunks(self, monkeypatch):
        """P1-10: generate_stream 经统一 stream_llm，不再直连 SDK。"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = OpenAIAdapter(api_key="test", model="gpt-4")

        calls = []

        async def fake_stream(messages, **kwargs):
            calls.append((messages, kwargs))
            for item in ["Hello", " World", "!"]:
                yield item

        monkeypatch.setattr("app.core.llm_helper.stream_llm", fake_stream)
        chunks = []
        async for chunk in adapter.generate_stream("test prompt"):
            chunks.append(chunk)

        assert chunks == ["Hello", " World", "!"]
        assert calls and calls[0][1]["model"] == "gpt-4"
        assert calls[0][1]["provider"] == "openai"

    @pytest.mark.asyncio
    async def test_embed_returns_vector(self, monkeypatch):
        """P1-10: embed 经统一 llm_helper.embed_text，不再直连 SDK。"""
        mock_openai_mod = _create_mock_openai_module()
        with patch.dict(sys.modules, {'openai': mock_openai_mod}):
            adapter = OpenAIAdapter(api_key="test", model="gpt-4")

        calls = []

        async def fake_embed(text, **kwargs):
            calls.append((text, kwargs))
            return [0.1, 0.2, 0.3, 0.4, 0.5]

        monkeypatch.setattr("app.core.llm_helper.embed_text", fake_embed)
        result = await adapter.embed("test text")
        assert result == [0.1, 0.2, 0.3, 0.4, 0.5]
        assert calls and calls[0][0] == "test text"
        assert calls[0][1]["model"] == "text-embedding-3-small"


class TestLocalLlamaAdapter:
    """LocalLlamaAdapter 属性测试"""

    def test_model_name_contains_local(self):
        """验证 model_name 包含 'local' 和 'llama'"""
        mock_model = MagicMock()
        mock_llama_mod = MagicMock()
        mock_llama_mod.Llama = MagicMock(return_value=mock_model)

        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = LocalLlamaAdapter(model_path="/models/llama-2-7b.gguf")
        assert "local" in adapter.model_name
        assert "llama" in adapter.model_name

    def test_model_loaded_in_init(self):
        """I-1: 验证模型在 __init__ 中加载一次"""
        mock_instance = MagicMock()
        mock_llama_mod = MagicMock()
        mock_llama_mod.Llama = MagicMock(return_value=mock_instance)

        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = LocalLlamaAdapter(model_path="/models/test.gguf", n_ctx=2048)

        # 验证 Llama 被调用一次，参数正确
        mock_llama_mod.Llama.assert_called_once_with(model_path="/models/test.gguf", n_ctx=2048)
        # 验证 _model 是 mock 实例
        assert adapter._model is mock_instance

    @pytest.mark.asyncio
    async def test_generate_uses_existing_model(self):
        """I-1: 验证 generate 复用已加载的模型"""
        mock_model = MagicMock()
        mock_model.return_value = {
            "choices": [{"text": "Generated text"}]
        }
        mock_llama_mod = MagicMock()
        mock_llama_mod.Llama = MagicMock(return_value=mock_model)

        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = LocalLlamaAdapter(model_path="/models/test.gguf")
            result = await adapter.generate("test prompt")

        assert result == "Generated text"
        mock_model.assert_called_once_with(
            "test prompt",
            temperature=0.7,
            max_tokens=2048,
        )

    @pytest.mark.asyncio
    async def test_generate_stream_yields_chunks(self):
        """I-2 & I-5: 验证 generate_stream 真正逐块 yield"""
        # 模拟 llama-cpp-python 的流式输出
        stream_chunks = [
            {"choices": [{"text": "chunk1"}]},
            {"choices": [{"text": "chunk2"}]},
            {"choices": [{"text": "chunk3"}]},
        ]
        mock_model = MagicMock()
        mock_model.return_value = iter(stream_chunks)
        mock_llama_mod = MagicMock()
        mock_llama_mod.Llama = MagicMock(return_value=mock_model)

        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = LocalLlamaAdapter(model_path="/models/test.gguf")
            chunks = []
            async for chunk in adapter.generate_stream("test prompt"):
                chunks.append(chunk)

        assert chunks == ["chunk1", "chunk2", "chunk3"]

    @pytest.mark.asyncio
    async def test_embed_returns_vector(self):
        """I-5: 验证 embed 返回嵌入向量"""
        mock_model = MagicMock()
        mock_model.embed.return_value = [0.1, 0.2, 0.3]
        mock_llama_mod = MagicMock()
        mock_llama_mod.Llama = MagicMock(return_value=mock_model)

        with patch.dict(sys.modules, {'llama_cpp': mock_llama_mod}):
            adapter = LocalLlamaAdapter(model_path="/models/test.gguf")
            result = await adapter.embed("test text")

        assert result == [0.1, 0.2, 0.3]
        mock_model.embed.assert_called_once_with("test text")


class TestQwenAdapter:
    """QwenAdapter 属性测试"""

    def test_model_name_property(self):
        """验证 model_name 属性返回正确的模型名"""
        adapter = QwenAdapter(api_key="test", model="qwen-turbo")
        assert adapter.model_name == "qwen-turbo"

    @pytest.mark.asyncio
    async def test_generate_stream_yields_chunks(self):
        """I-5: 验证 generate_stream 正确 yield 流式块"""
        mock_response_1 = MagicMock()
        mock_response_1.status_code = 200
        mock_response_1.output.choices[0].message.content = "Hello"

        mock_response_2 = MagicMock()
        mock_response_2.status_code = 200
        mock_response_2.output.choices[0].message.content = " World"

        mock_dashscope = MagicMock()
        mock_dashscope.api_key = None
        mock_dashscope.Generation.call.return_value = iter([mock_response_1, mock_response_2])

        with patch.dict(sys.modules, {'dashscope': mock_dashscope}):
            adapter = QwenAdapter(api_key="test-key", model="qwen-turbo")
            chunks = []
            async for chunk in adapter.generate_stream("test prompt"):
                chunks.append(chunk)

        assert chunks == ["Hello", " World"]

    @pytest.mark.asyncio
    async def test_embed_returns_vector(self):
        """I-5: 验证 embed 返回嵌入向量"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.output = {
            "embeddings": [{"embedding": [0.1, 0.2, 0.3, 0.4, 0.5]}]
        }

        mock_text_embedding = MagicMock()
        mock_text_embedding.call.return_value = mock_response

        mock_dashscope = MagicMock()
        mock_dashscope.api_key = None
        mock_dashscope.TextEmbedding = mock_text_embedding

        with patch.dict(sys.modules, {'dashscope': mock_dashscope}):
            adapter = QwenAdapter(api_key="test-key", model="qwen-turbo")
            result = await adapter.embed("test text")

        assert result == [0.1, 0.2, 0.3, 0.4, 0.5]
