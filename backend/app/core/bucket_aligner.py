# backend/app/core/bucket_aligner.py
"""
对话历史桶装对齐器 — 防止历史增长打破云端 Prefix Cache。

原理：
- 桶边界: 1024, 2048, 4096, 8192 Token
- Token 估算: len(text) // 2（中文约 2 字符/token）
- 对齐算法: 计算历史消息总 token，填充到最后一条消息末尾，使其精确对齐到下一个桶边界
"""
import logging
from typing import Dict, List

logger = logging.getLogger(__name__)

# 桶边界（2 的幂次）
BUCKET_STEPS = [1024, 2048, 4096, 8192, 16384, 32768]


class BucketAligner:
    """
    对话历史桶装对齐器。

    将历史消息的总 token 数填充到最近的 1024 整数倍边界，
    确保相邻两轮请求的历史前缀在 API 层面判定为完全一致。
    """

    def _estimate_tokens(self, text: str) -> int:
        """快速 token 估算: len(text) // 2"""
        return len(text) // 2

    def _find_next_bucket(self, token_count: int, target_bucket: int = 1024) -> int:
        """
        找到 >= token_count 的最小桶边界。

        Args:
            token_count: 当前 token 数
            target_bucket: 基准桶大小（默认 1024）

        Returns:
            下一个桶边界的 token 数
        """
        if token_count <= 0:
            return target_bucket

        # 找到 >= token_count 的最小 target_bucket 整数倍
        k = (token_count + target_bucket - 1) // target_bucket
        return k * target_bucket

    def align(self, messages: List[Dict], target_bucket: int = 1024) -> List[Dict]:
        """
        对齐历史消息到桶边界。

        在最后一条消息末尾追加空格 Padding，使总 token 数精确等于桶边界。

        Args:
            messages: 历史消息列表
            target_bucket: 基准桶大小（默认 1024）

        Returns:
            对齐后的消息列表（原地修改最后一条消息的 content）
        """
        if not messages:
            return []

        # 复制避免修改原始数据
        result = [dict(m) for m in messages]

        # 计算总 token
        total_tokens = sum(self._estimate_tokens(m.get("content", "")) for m in result)

        # 找到下一个桶边界
        target_tokens = self._find_next_bucket(total_tokens, target_bucket)

        # 需要填充的 token 数
        padding_tokens = target_tokens - total_tokens

        if padding_tokens <= 0:
            # 已对齐，无需填充
            return result

        # 在最后一条消息末尾追加空格（1 token = 2 字符）
        padding_chars = padding_tokens * 2
        padding_text = " " * padding_chars

        result[-1]["content"] = result[-1].get("content", "") + padding_text

        logger.debug(
            f"[BucketAligner] 总 token {total_tokens} → {target_tokens} "
            f"(填充 {padding_tokens} tokens = {padding_chars} 空格)"
        )

        return result
