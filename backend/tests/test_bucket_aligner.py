# backend/tests/test_bucket_aligner.py
"""BucketAligner 单元测试"""
import pytest
from app.core.bucket_aligner import BucketAligner


@pytest.fixture
def aligner():
    return BucketAligner()


def test_align_empty_history(aligner):
    """空历史应原样返回"""
    assert aligner.align([]) == []


def test_align_single_short_message(aligner):
    """单条短消息应被填充到 1024 token 边界"""
    messages = [{"role": "user", "content": "你好"}]
    result = aligner.align(messages)
    # 估算 token = len(content) // 2
    # "你好" = 2 字符 → 1 token → 需填充到 1024
    total_chars = sum(len(m["content"]) for m in result)
    estimated_tokens = total_chars // 2
    assert estimated_tokens == 1024


def test_align_1500_chars_to_1024(aligner):
    """1500 字符（750 token）的历史应被填充到下一个桶边界 1024 token = 2048 字符

    注: 原计划期望 2048 token，但 750 token 的下一个 1024 整数倍边界为 1024
    （与计划原理描述"对齐到下一个桶边界"、任务注意事项"桶大小 1024"、
    以及 test_align_exact_boundary_unchanged 注释"1024 token = 2048 字符"一致）。
    """
    content = "A" * 1500
    messages = [{"role": "user", "content": content}]
    result = aligner.align(messages)
    total_chars = sum(len(m["content"]) for m in result)
    estimated_tokens = total_chars // 2
    assert estimated_tokens == 1024  # 下一个桶边界


def test_align_exact_boundary_unchanged(aligner):
    """恰好对齐到边界的消息不需要填充"""
    # 1024 token = 2048 字符
    content = "A" * 2048
    messages = [{"role": "user", "content": content}]
    result = aligner.align(messages)
    total_chars = sum(len(m["content"]) for m in result)
    estimated_tokens = total_chars // 2
    assert estimated_tokens == 1024  # 精确对齐，无需填充


def test_align_multiple_messages(aligner):
    """多条消息的总 token 应对齐到 1024 边界"""
    messages = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！有什么可以帮你的？"},
        {"role": "user", "content": "帮我写一段开篇"},
    ]
    result = aligner.align(messages)
    total_chars = sum(len(m["content"]) for m in result)
    estimated_tokens = total_chars // 2
    assert estimated_tokens % 1024 == 0
    assert estimated_tokens > 0


def test_align_preserves_message_roles(aligner):
    """对齐后消息角色应保持不变"""
    messages = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！"},
    ]
    result = aligner.align(messages)
    assert result[0]["role"] == "user"
    assert result[1]["role"] == "assistant"


def test_align_custom_bucket_size(aligner):
    """支持自定义桶大小"""
    content = "A" * 100  # 50 tokens
    messages = [{"role": "user", "content": content}]
    result = aligner.align(messages, target_bucket=512)
    total_chars = sum(len(m["content"]) for m in result)
    estimated_tokens = total_chars // 2
    assert estimated_tokens == 512
