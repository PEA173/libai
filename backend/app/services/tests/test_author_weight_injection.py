"""
Tests for author weight injection in LLM Gateway.
Covers: _build_author_weight_prompt, _inject_author_weight_to_messages, call_llm author_profile param.
"""
import sys
import pytest
from pathlib import Path
from unittest.mock import patch, AsyncMock, MagicMock

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.llm_helper import (
    _build_author_weight_prompt,
    _inject_author_weight_to_messages,
)


class TestBuildAuthorWeightPrompt:
    """Test suite for _build_author_weight_prompt"""

    def test_full_profile_veteran(self):
        profile = {
            "author_name": "老王",
            "weight": 8.5,
            "platform": "fanqie",
            "works_count": 12,
            "total_word_count": 5000000,
            "max_rank": 3,
        }
        prompt = _build_author_weight_prompt(profile)
        assert "老王" in prompt
        assert "8.5" in prompt
        assert "fanqie" in prompt
        assert "12 本作品" in prompt
        assert "5000000 字" in prompt
        assert "3" in prompt
        assert "慢热" in prompt or "叙事铺垫" in prompt

    def test_full_profile_mid_tier(self):
        profile = {
            "author_name": "小李",
            "weight": 5.0,
            "platform": "qidian",
            "works_count": 3,
            "total_word_count": 800000,
            "max_rank": 50,
        }
        prompt = _build_author_weight_prompt(profile)
        assert "小李" in prompt
        assert "5.0" in prompt
        assert "世界观延展" in prompt

    def test_full_profile_newcomer(self):
        profile = {
            "author_name": "新人",
            "weight": 1.5,
            "platform": "fanqie",
            "works_count": 1,
            "total_word_count": 50000,
            "max_rank": 999,
        }
        prompt = _build_author_weight_prompt(profile)
        assert "新人" in prompt
        assert "1.5" in prompt
        assert "黄金三章" in prompt

    def test_empty_profile_returns_empty(self):
        assert _build_author_weight_prompt({}) == ""
        assert _build_author_weight_prompt(None) == ""

    def test_none_values_graceful(self):
        prompt = _build_author_weight_prompt({"author_name": "测试"})
        assert "测试" in prompt
        assert "未知平台" in prompt

    def test_boundary_weight_exactly_7(self):
        profile = {
            "author_name": "边界",
            "weight": 7.0,
            "platform": "fanqie",
            "works_count": 5,
            "total_word_count": 1000000,
            "max_rank": 10,
        }
        prompt = _build_author_weight_prompt(profile)
        assert "慢热" in prompt or "叙事铺垫" in prompt

    def test_boundary_weight_exactly_3(self):
        profile = {
            "author_name": "边界",
            "weight": 3.0,
            "platform": "fanqie",
            "works_count": 2,
            "total_word_count": 200000,
            "max_rank": 100,
        }
        prompt = _build_author_weight_prompt(profile)
        assert "世界观延展" in prompt


class TestInjectAuthorWeightToMessages:
    """Test suite for _inject_author_weight_to_messages"""

    def test_inject_into_existing_system(self):
        messages = [
            {"role": "system", "content": "你是一个助手"},
            {"role": "user", "content": "你好"},
        ]
        result = _inject_author_weight_to_messages(messages, "[权重提示]")
        assert len(result) == 2
        assert "[权重提示]" in result[0]["content"]
        assert "你是一个助手" in result[0]["content"]

    def test_inject_no_system_message(self):
        messages = [
            {"role": "user", "content": "你好"},
        ]
        result = _inject_author_weight_to_messages(messages, "[权重提示]")
        assert len(result) == 2
        assert result[0]["role"] == "system"
        assert "[权重提示]" in result[0]["content"]

    def test_empty_weight_prompt_returns_original(self):
        messages = [{"role": "user", "content": "你好"}]
        result = _inject_author_weight_to_messages(messages, "")
        assert result == messages

    def test_does_not_mutate_original(self):
        original = [{"role": "system", "content": "原内容"}, {"role": "user", "content": "你好"}]
        result = _inject_author_weight_to_messages(original, "[新提示]")
        assert original[0]["content"] == "原内容"
        assert "原内容" in result[0]["content"]
        assert "[新提示]" in result[0]["content"]

    def test_multiple_system_messages_uses_first(self):
        messages = [
            {"role": "system", "content": "系统1"},
            {"role": "system", "content": "系统2"},
            {"role": "user", "content": "你好"},
        ]
        result = _inject_author_weight_to_messages(messages, "[权重提示]")
        assert "[权重提示]" in result[0]["content"]
        assert "系统1" in result[0]["content"]
        assert "系统2" not in result[0]["content"]


class TestCallLlmAuthorProfileIntegration:
    """Integration test: call_llm with author_profile parameter"""

    @pytest.mark.asyncio
    async def test_author_profile_injected_into_messages(self):
        from app.core.llm_helper import call_llm

        captured_messages = {}

        async def fake_inner(*args, **kwargs):
            captured_messages["messages"] = args[4] if len(args) > 4 else kwargs.get("messages", [])
            return "mock response"

        author_profile = {
            "author_name": "测试作者",
            "weight": 6.0,
            "platform": "fanqie",
            "works_count": 5,
            "total_word_count": 1000000,
            "max_rank": 20,
        }

        with patch("app.core.llm_helper._call_llm_inner", new=fake_inner), \
             patch("app.core.llm_helper._get_provider_semaphore") as mock_sem:
            mock_sem.return_value.__aenter__ = AsyncMock()
            mock_sem.return_value.__aexit__ = AsyncMock()
            messages = [{"role": "user", "content": "写一段话"}]
            result = await call_llm(
                messages=messages,
                model="test-model",
                provider="deepseek",
                api_key="fake-key",
                base_url="http://fake.url",
                author_profile=author_profile,
            )

        assert result == "mock response"
        injected = captured_messages.get("messages", [])
        system_msgs = [m for m in injected if m.get("role") == "system"]
        assert len(system_msgs) >= 1
        assert "测试作者" in system_msgs[0]["content"]
        assert "6.0" in system_msgs[0]["content"]
        assert "fanqie" in system_msgs[0]["content"]

    @pytest.mark.asyncio
    async def test_no_author_profile_no_injection(self):
        from app.core.llm_helper import call_llm

        captured_messages = {}

        async def fake_inner(*args, **kwargs):
            captured_messages["messages"] = args[4] if len(args) > 4 else kwargs.get("messages", [])
            return "mock response"

        with patch("app.core.llm_helper._call_llm_inner", new=fake_inner), \
             patch("app.core.llm_helper._get_provider_semaphore") as mock_sem:
            mock_sem.return_value.__aenter__ = AsyncMock()
            mock_sem.return_value.__aexit__ = AsyncMock()
            messages = [{"role": "user", "content": "写一段话"}]
            result = await call_llm(
                messages=messages,
                model="test-model",
                provider="deepseek",
                api_key="fake-key",
                base_url="http://fake.url",
            )

        assert result == "mock response"
        injected = captured_messages.get("messages", [])
        # 公理锁（V10.3）会恒定前置 system 消息，messages 不再逐字节相等；
        # 本测试守的是「无 author_profile 时无作者权重注入」：用户消息原样保留，
        # 且 system 里不出现权重特征词。
        user_msgs = [m for m in injected if m.get("role") == "user"]
        assert user_msgs == messages
        system_contents = [m.get("content", "") for m in injected if m.get("role") == "system"]
        assert all("测试作者" not in c for c in system_contents)
        assert all("6.0" not in c for c in system_contents)
        assert all("fanqie" not in c for c in system_contents)
