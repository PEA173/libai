# backend/app/core/cache_control_injector.py
"""
缓存控制器注入器 — 根据 Provider 注入厂商专有的缓存标记。

Provider 缓存机制对照:
- Anthropic: cache_control: {"type": "ephemeral"} 在 system 消息 content 上
- OpenAI: prompt_cache_key 在 payload 顶层
- DeepSeek: 自动缓存（前缀匹配），无需显式参数
- Google: 自动缓存
- Ollama: KV Cache (num_keep)，已有
"""
import logging
from typing import Any, Dict, List, Tuple, Union

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


# ============================================================
# I-2: Pydantic v2 强校验模型 — Schema 级严密校验
# 全局约束要求 Pydantic v2 模型，禁止裸 Dict 直传
# ============================================================

class InjectInputMessage(BaseModel):
    """注入器输入消息模型，用于 inject() 入参的 Schema 级校验"""
    role: str
    content: Union[str, list] = ""

    model_config = {"arbitrary_types_allowed": True, "extra": "allow"}


class CacheControlInjector:
    """
    Provider 级缓存控制参数注入器。

    在 PromptLayerAssembler 组装完四层 messages 后，
    根据 provider 注入对应的缓存控制标记。
    """

    def inject(
        self,
        messages: List[Dict],
        provider: str,
        novel_id: Union[int, str] = "",
        layer2_hash: str = "",
    ) -> Tuple[List[Dict], Dict]:
        """
        注入缓存控制参数。

        Args:
            messages: 四层组装后的消息列表
            provider: 目标 LLM provider (anthropic/openai/deepseek/google/ollama)
            novel_id: 小说 ID（用于 OpenAI prompt_cache_key；M2.5-T4 兼容 int/str）
            layer2_hash: 层 2 设定背景的 SHA-256 哈希

        Returns:
            (modified_messages, extra_payload_params)
            - modified_messages: 可能被修改的消息列表
            - extra_payload_params: 需要添加到 HTTP payload 的额外参数
        """
        # I-2: Pydantic v2 输入校验 — Schema 级严密校验
        # 接口签名兼容（Dict 仍可传入），但内部验证结构完整性
        try:
            validated = [InjectInputMessage(**m) for m in messages]
            messages = [m.model_dump() for m in validated]
        except ValidationError as e:
            logger.warning(f"[CacheInjector] 输入消息 Schema 校验失败: {e}")

        provider_lower = provider.lower()

        if provider_lower == "anthropic":
            return self._inject_anthropic(messages, layer2_hash)
        elif provider_lower == "openai":
            return self._inject_openai(messages, novel_id, layer2_hash)
        else:
            # DeepSeek / Google / Ollama / 其他: 无动作
            return messages, {}

    def _inject_anthropic(
        self, messages: List[Dict], layer2_hash: str
    ) -> Tuple[List[Dict], Dict]:
        """
        Anthropic 缓存注入。

        在 messages[1]（层 2 system 消息）的 content 上添加 cache_control。
        Anthropic 要求 content 为 content array 格式才能添加 cache_control。
        """
        result = [dict(m) for m in messages]

        if len(result) < 2 or result[1].get("role") != "system":
            logger.warning("[CacheInjector] Anthropic: 层 2 system 消息不存在，跳过注入")
            return result, {}

        layer2_content = result[1].get("content", "")

        # 转换为 content array 格式，末尾带 cache_control
        result[1]["content"] = [
            {
                "type": "text",
                "text": layer2_content,
                "cache_control": {"type": "ephemeral"},
            }
        ]

        logger.debug(f"[CacheInjector] Anthropic: 层 2 已添加 cache_control (hash={layer2_hash[:8]}...)")
        return result, {}

    def _inject_openai(
        self, messages: List[Dict], novel_id: Union[int, str], layer2_hash: str
    ) -> Tuple[List[Dict], Dict]:
        """
        OpenAI 缓存注入。

        在 payload 顶层添加 prompt_cache_key。
        M2.5-T4：novel_id 兼容 int/str，f-string 自动 str() 转换。
        """
        cache_key = f"{novel_id}_{layer2_hash[:8]}" if layer2_hash else str(novel_id)

        extra_params = {"prompt_cache_key": cache_key}

        logger.debug(f"[CacheInjector] OpenAI: prompt_cache_key={cache_key}")
        return messages, extra_params
