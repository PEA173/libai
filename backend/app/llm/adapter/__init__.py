# backend/app/llm/adapter/__init__.py
"""Multi-Provider LLM Adapter 抽象层"""

from .base import LLMAdapter
from .openai import OpenAIAdapter
from .local_model import LocalLlamaAdapter
from .qwen import QwenAdapter


class AdapterFactory:
    """
    LLM Adapter 工厂类

    根据 provider 名称创建对应的 LLMAdapter 实例。
    支持通过 register 方法注册自定义 adapter。
    """

    _adapters: dict[str, type[LLMAdapter]] = {
        "openai": OpenAIAdapter,
        "local": LocalLlamaAdapter,
        "qwen": QwenAdapter,
    }

    @classmethod
    def create(cls, provider: str, **config) -> LLMAdapter:
        """
        创建指定 provider 的 LLMAdapter 实例

        Args:
            provider: provider 名称 (openai/local/qwen 或自定义)
            **config: 传递给 adapter 构造函数的参数

        Returns:
            LLMAdapter 实例

        Raises:
            ValueError: 当 provider 未注册时
        """
        if provider not in cls._adapters:
            raise ValueError(f"Unknown provider: {provider}")
        return cls._adapters[provider](**config)

    @classmethod
    def register(cls, name: str, adapter_cls: type[LLMAdapter]) -> None:
        """
        注册自定义 Provider

        Args:
            name: provider 名称
            adapter_cls: adapter 类（需实现 LLMAdapter Protocol）
        """
        cls._adapters[name] = adapter_cls


__all__ = [
    "LLMAdapter",
    "OpenAIAdapter",
    "LocalLlamaAdapter",
    "QwenAdapter",
    "AdapterFactory",
]
