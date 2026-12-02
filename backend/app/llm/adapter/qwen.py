# backend/app/llm/adapter/qwen.py
"""QwenAdapter - 通义千问适配器"""
import logging
from typing import Optional, AsyncIterator

logger = logging.getLogger(__name__)


class QwenAdapter:
    """
    通义千问 Adapter (通过 DashScope SDK)

    支持调用阿里云通义千问系列模型。
    API Key 通过构造函数传入，禁止硬编码。

    TODO(I-4): DashScope SDK 当前不支持通过参数传递 api_key 给 Generation.call()，
    只能通过设置 dashscope.api_key 全局变量实现。多实例并发时存在全局状态竞争风险。
    如果未来 DashScope SDK 支持参数传递，应改为：
        Generation.call(..., api_key=self._api_key)
    或升级到支持实例化客户端的新版 SDK。
    """

    # 默认模型
    DEFAULT_MODEL = "qwen-turbo"
    # 模型最大 token 配置
    MODEL_MAX_TOKENS = {
        "qwen-turbo": 8000,
        "qwen-plus": 32000,
        "qwen-max": 32000,
        "qwen-max-longcontext": 32000,
    }

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        """
        初始化 QwenAdapter

        Args:
            api_key: DashScope API Key
            model: 模型名称 (默认 qwen-turbo)
        """
        self._api_key = api_key
        self._model = model

    @property
    def model_name(self) -> str:
        """返回当前使用的模型名称"""
        return self._model

    @property
    def max_tokens(self) -> int:
        """返回模型支持的最大 token 数"""
        for model_prefix, max_tok in self.MODEL_MAX_TOKENS.items():
            if self._model.startswith(model_prefix):
                return max_tok
        return 8000

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None,
    ) -> str:
        """
        同步生成

        Args:
            prompt: 输入提示词
            temperature: 采样温度
            max_tokens: 最大生成 token 数
            response_format: 响应格式

        Returns:
            生成的文本
        """
        try:
            import dashscope
        except ImportError:
            raise ImportError(
                "dashscope package is required for QwenAdapter. "
                "Install it with: pip install dashscope"
            )

        # TODO(I-4): 全局状态设置，多实例并发时不安全
        dashscope.api_key = self._api_key

        response = dashscope.Generation.call(
            model=self._model,
            prompt=prompt,
            temperature=temperature,
            max_tokens=max_tokens or 4096,
            result_format="message",
        )

        if response.status_code == 200:
            return response.output.choices[0].message.content
        else:
            raise RuntimeError(
                f"Qwen API error: {response.code} - {response.message}"
            )

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """
        流式生成

        Args:
            prompt: 输入提示词
            temperature: 采样温度

        Yields:
            生成的文本片段
        """
        try:
            import dashscope
        except ImportError:
            raise ImportError(
                "dashscope package is required for QwenAdapter. "
                "Install it with: pip install dashscope"
            )

        # TODO(I-4): 全局状态设置，多实例并发时不安全
        dashscope.api_key = self._api_key

        responses = dashscope.Generation.call(
            model=self._model,
            prompt=prompt,
            temperature=temperature,
            result_format="message",
            stream=True,
            output_in_full=True,
        )

        for response in responses:
            if response.status_code == 200:
                yield response.output.choices[0].message.content
            else:
                raise RuntimeError(
                    f"Qwen API error: {response.code} - {response.message}"
                )

    async def embed(self, text: str) -> list[float]:
        """
        获取嵌入向量

        Args:
            text: 输入文本

        Returns:
            嵌入向量
        """
        try:
            import dashscope
            from dashscope import TextEmbedding
        except ImportError:
            raise ImportError(
                "dashscope package is required for QwenAdapter. "
                "Install it with: pip install dashscope"
            )

        # TODO(I-4): 全局状态设置，多实例并发时不安全
        dashscope.api_key = self._api_key

        response = TextEmbedding.call(
            model=TextEmbedding.Models.text_embedding_v2,
            input=text,
        )

        if response.status_code == 200:
            return response.output["embeddings"][0]["embedding"]
        else:
            raise RuntimeError(
                f"Qwen Embedding API error: {response.code} - {response.message}"
            )
