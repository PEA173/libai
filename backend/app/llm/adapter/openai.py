# backend/app/llm/adapter/openai.py
"""OpenAIAdapter - OpenAI API 适配器"""
import logging
from typing import Optional, AsyncIterator

logger = logging.getLogger(__name__)


class OpenAIAdapter:
    """
    OpenAI API Adapter

    通过 OpenAI SDK 调用 GPT 系列模型。
    API Key 通过构造函数传入，禁止硬编码。
    """

    # 默认模型
    DEFAULT_MODEL = "gpt-4-turbo"
    # 模型最大 token 配置
    MODEL_MAX_TOKENS = {
        "gpt-4": 8192,
        "gpt-4-turbo": 128000,
        "gpt-4o": 128000,
        "gpt-4o-mini": 128000,
        "gpt-3.5-turbo": 16385,
    }

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        """
        初始化 OpenAIAdapter

        Args:
            api_key: OpenAI API Key
            model: 模型名称 (默认 gpt-4-turbo)
        """
        self._api_key = api_key
        self._model = model
        # P1-10：不再持有直连 SDK 客户端；generate/embed/stream 全部走 llm_helper。
        logger.info("OpenAIAdapter 初始化完成: model=%s", model)

    @property
    def model_name(self) -> str:
        """返回当前使用的模型名称"""
        return self._model

    @property
    def max_tokens(self) -> int:
        """返回模型支持的最大 token 数"""
        # 根据模型名称匹配最大 token 数
        for model_prefix, max_tok in self.MODEL_MAX_TOKENS.items():
            if self._model.startswith(model_prefix):
                return max_tok
        # 默认返回 8192
        return 8192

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
        # P1-10：非流式生成收敛到统一 LLM 网关，不再直连 SDK。
        # stream/embed 仍保留 SDK（网关暂无对应能力），见下方说明。
        from app.core.llm_helper import call_llm

        kwargs = {}
        if response_format:
            kwargs["json_schema"] = response_format
        return await call_llm(
            [{"role": "user", "content": prompt}],
            model=self._model,
            provider="openai",
            api_key=self._api_key,
            base_url="https://api.openai.com/v1",
            temperature=temperature,
            max_tokens=max_tokens or 4096,
            **kwargs,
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
        # P1-10：流式也收敛到统一网关，不再直连 SDK。
        from app.core.llm_helper import stream_llm

        async for chunk in stream_llm(
            [{"role": "user", "content": prompt}],
            model=self._model,
            provider="openai",
            api_key=self._api_key,
            base_url="https://api.openai.com/v1",
            temperature=temperature,
        ):
            yield chunk

    async def embed(self, text: str) -> list[float]:
        """
        获取嵌入向量

        Args:
            text: 输入文本

        Returns:
            嵌入向量
        """
        # P1-10：embedding 也收敛到统一网关，不再直连 SDK。
        from app.core.llm_helper import embed_text

        return await embed_text(
            text,
            model="text-embedding-3-small",
            api_key=self._api_key,
            base_url="https://api.openai.com/v1",
        )
