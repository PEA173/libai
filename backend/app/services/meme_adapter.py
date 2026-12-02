"""
热梗 AI 适配器 — 根据当前写作语境自动改写梗文本
实现开发指令文档第三·五节：采纳后 AI 自动适配语境插入
"""

import logging
from typing import Optional

from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


class MemeAdapter:
    """
    热梗 AI 适配器

    核心逻辑：
    1. 接收原始梗文本和当前写作上下文
    2. 分析上下文的题材、情绪、节奏
    3. 使用 LLM 将梗文本自然融入上下文
    4. 返回适配后的文本
    """

    SYSTEM_PROMPT = (
        get_prompt("meme_adapter_system", "你是一位资深网络文学编辑，擅长将网络热梗自然融入小说文本。\n"
        "你的任务是：\n"
        "1. 分析当前写作上下文的题材、情绪、节奏\n"
        "2. 将提供的热梗文本改写为适合当前语境的表述\n"
        "3. 保持梗的核心含义，但调整措辞使其自然融入\n"
        "4. 输出改写后的文本（不要添加解释）\n"
        "\n"
        "注意：\n"
        "- 保持与上下文一致的人称视角\n"
        "- 保持与上下文一致的语气风格\n"
        "- 梗的长度应与上下文段落长度匹配\n"
        "- 不要改变梗的核心含义和爽点"
)    )

    async def adapt(
        self,
        meme_text: str,
        context: str,
        genre: Optional[str] = None,
        style: Optional[str] = None,
    ) -> str:
        """
        将梗文本适配到当前语境

        Args:
            meme_text: 原始梗文本
            context: 当前写作上下文（光标前后各200字）
            genre: 题材（如 仙侠、都市）
            style: 风格偏好（如 轻松、严肃）

        Returns:
            适配后的梗文本
        """
        if not meme_text or not context:
            return meme_text

        # 构建用户提示
        user_prompt = self._build_prompt(meme_text, context, genre, style)

        try:
            response = await call_llm(
                messages=[
                    {"role": "system", "content": self.SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.7,
                max_tokens=500,
            )

            # 清理响应
            adapted = self._clean_response(response)
            if adapted:
                logger.info(f"[MemeAdapter] 适配成功: {meme_text[:20]}... -> {adapted[:20]}...")
                return adapted
            else:
                logger.warning("[MemeAdapter] LLM 响应为空，返回原文")
                return meme_text

        except Exception as e:
            logger.error(f"[MemeAdapter] 适配失败: {e}")
            return meme_text

    def _build_prompt(
        self,
        meme_text: str,
        context: str,
        genre: Optional[str],
        style: Optional[str],
    ) -> str:
        """构建 LLM 提示"""
        parts = [
            f"【原始梗文本】\n{meme_text}",
            f"【当前写作上下文】\n{context}",
        ]

        if genre:
            parts.append(f"【题材】{genre}")
        if style:
            parts.append(f"【风格】{style}")

        parts.append("\n请将原始梗文本改写为适合当前上下文的表述，输出改写后的文本：")

        return "\n\n".join(parts)

    def _clean_response(self, response: str) -> str:
        """清理 LLM 响应"""
        if not response:
            return ""

        # 移除可能的引号包裹
        text = response.strip()
        if (text.startswith('"') and text.endswith('"')) or \
           (text.startswith("'") and text.endswith("'")):
            text = text[1:-1].strip()

        # 移除可能的解释文本（只保留第一段）
        lines = text.split("\n")
        if lines:
            text = lines[0].strip()

        return text


# 单例
meme_adapter = MemeAdapter()
