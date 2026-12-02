# backend/app/llm/adapter/base.py
"""LLMAdapter Protocol 定义 - Multi-Provider 抽象接口"""
from typing import Protocol, runtime_checkable, AsyncIterator, Optional


@runtime_checkable
class LLMAdapter(Protocol):
    """
    LLM Provider 抽象接口 (D3.2)

    所有 LLM adapter 必须实现此 Protocol，提供统一的：
    - generate: 同步生成
    - generate_stream: 流式生成
    - embed: 获取嵌入向量
    """

    @property
    def model_name(self) -> str:
        """返回当前使用的模型名称"""
        ...

    @property
    def max_tokens(self) -> int:
        """返回模型支持的最大 token 数"""
        ...

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None,
    ) -> str:
        """
        同步生成（适用于短 Prompt）

        Args:
            prompt: 输入提示词
            temperature: 采样温度 (0.0-1.0)
            max_tokens: 最大生成 token 数
            response_format: 响应格式 (如 {"type": "json_object"})

        Returns:
            生成的文本
        """
        ...

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """
        流式生成（适用于长文本）

        Args:
            prompt: 输入提示词
            temperature: 采样温度 (0.0-1.0)

        Yields:
            生成的文本片段
        """
        ...

    async def embed(self, text: str) -> list[float]:
        """
        获取嵌入向量（用于缓存相似度计算）

        Args:
            text: 输入文本

        Returns:
            嵌入向量
        """
        ...
