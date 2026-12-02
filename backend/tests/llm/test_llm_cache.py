# backend/tests/llm/test_llm_cache.py
"""M2.18 T3 - Per-Novel LLM Cache 测试 (TDD RED 阶段)"""
import asyncio
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

import pytest
import pytest_asyncio

from app.llm.cache.llm_cache import LLMCache


# === 枚举定义 ===

class AnalysisFocus(Enum):
    CHARACTER = "character"
    SCENE = "scene"
    ARCS = "arcs"
    THEMES = "themes"


class AnalysisDepth(Enum):
    QUICK = "quick"
    STANDARD = "standard"
    DEEP = "deep"


# === Mock 数据模型 ===

@dataclass
class MockIntelligenceContext:
    """
    IntelligenceContext 的轻量 Mock
    
    包含缓存键计算所需的最小字段集：
    - novel_id
    - target_characters
    - analysis_focus
    - depth
    """
    novel_id: str
    target_characters: list[str] = field(default_factory=list)
    analysis_focus: AnalysisFocus = AnalysisFocus.CHARACTER
    depth: AnalysisDepth = AnalysisDepth.STANDARD


@dataclass
class MockIntelligenceResult:
    """
    IntelligenceResult 的轻量 Mock
    
    包含缓存存储和检索所需的最小字段集：
    - request_id
    - model_version
    - prompt_version
    """
    request_id: str
    model_version: str = "gpt-4"
    prompt_version: str = "v1"
    raw_analysis: str = ""
    structured_output: Optional[dict] = None


# === 测试 Fixtures ===

@pytest_asyncio.fixture
async def cache(tmp_path):
    """创建临时 LLMCache 实例"""
    db_path = tmp_path / "test_cache.db"
    cache = LLMCache(db_path)
    await cache._init_db()
    yield cache
    await cache.close()


# === 测试用例 ===

class TestLLMCacheSetAndGet:
    """set/get 基本功能测试"""

    @pytest.mark.asyncio
    async def test_set_and_get(self, cache):
        """验证基本的缓存写入和读取"""
        context = MockIntelligenceContext(
            novel_id="novel_1",
            target_characters=["char_1"]
        )
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("test prompt", context, result)
        cached = await cache.get("test prompt", context, "gpt-4", "v1")
        assert cached is not None
        assert cached.request_id == "req_1"

    @pytest.mark.asyncio
    async def test_cache_miss_on_never_set(self, cache):
        """验证未写入的缓存返回 None"""
        context = MockIntelligenceContext(novel_id="novel_1")
        cached = await cache.get("nonexistent prompt", context, "gpt-4", "v1")
        assert cached is None


class TestLLMCacheKeyIsolation:
    """缓存键隔离测试（I-2 修复：depth 必须参与缓存键计算）"""

    @pytest.mark.asyncio
    async def test_cache_miss_different_depth(self, cache):
        """验证不同 depth 的请求缓存隔离（I-2 修复要求）"""
        context_quick = MockIntelligenceContext(
            novel_id="n1",
            target_characters=["char_1"],
            depth=AnalysisDepth.QUICK
        )
        context_deep = MockIntelligenceContext(
            novel_id="n1",
            target_characters=["char_1"],
            depth=AnalysisDepth.DEEP
        )
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context_quick, result)
        cached = await cache.get("prompt", context_deep, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_model(self, cache):
        """验证不同 model 的请求缓存隔离"""
        context = MockIntelligenceContext(
            novel_id="n1",
            target_characters=["char_1"]
        )
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context, result)
        cached = await cache.get("prompt", context, "gpt-3.5", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_novel_id(self, cache):
        """验证不同 novel_id 的请求缓存隔离"""
        context_a = MockIntelligenceContext(novel_id="novel_a")
        context_b = MockIntelligenceContext(novel_id="novel_b")
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context_a, result)
        cached = await cache.get("prompt", context_b, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_target_characters(self, cache):
        """验证不同 target_characters 的请求缓存隔离"""
        context_a = MockIntelligenceContext(
            novel_id="n1",
            target_characters=["char_1"]
        )
        context_b = MockIntelligenceContext(
            novel_id="n1",
            target_characters=["char_2"]
        )
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context_a, result)
        cached = await cache.get("prompt", context_b, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_analysis_focus(self, cache):
        """验证不同 analysis_focus 的请求缓存隔离"""
        context_char = MockIntelligenceContext(
            novel_id="n1",
            analysis_focus=AnalysisFocus.CHARACTER
        )
        context_scene = MockIntelligenceContext(
            novel_id="n1",
            analysis_focus=AnalysisFocus.SCENE
        )
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context_char, result)
        cached = await cache.get("prompt", context_scene, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_prompt_version(self, cache):
        """验证不同 prompt_version 的请求缓存隔离"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1", prompt_version="v1")
        await cache.set("prompt", context, result)
        cached = await cache.get("prompt", context, "gpt-4", "v2")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_miss_different_prompt(self, cache):
        """验证不同 prompt 内容的请求缓存隔离"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt_a", context, result)
        cached = await cache.get("prompt_b", context, "gpt-4", "v1")
        assert cached is None


class TestLLMCacheWorldStateInvalidation:
    """World State 版本失效测试"""

    @pytest.mark.asyncio
    async def test_cache_invalidation_on_world_state_change(self, cache):
        """验证 World State 版本变更后缓存失效"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context, result)
        await cache._increment_world_state_version("n1")
        cached = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_valid_before_world_state_change(self, cache):
        """验证 World State 版本变更前缓存有效"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1")
        await cache.set("prompt", context, result)
        # 不增加版本，缓存应该仍然有效
        cached = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached is not None
        assert cached.request_id == "req_1"

    @pytest.mark.asyncio
    async def test_world_state_change_only_affects_same_novel(self, cache):
        """验证 World State 版本变更只影响对应小说的缓存"""
        context_a = MockIntelligenceContext(novel_id="novel_a")
        context_b = MockIntelligenceContext(novel_id="novel_b")
        result_a = MockIntelligenceResult(request_id="req_a")
        result_b = MockIntelligenceResult(request_id="req_b")
        
        await cache.set("prompt", context_a, result_a)
        await cache.set("prompt", context_b, result_b)
        
        # 只增加 novel_a 的 World State 版本
        await cache._increment_world_state_version("novel_a")
        
        # novel_a 的缓存应该失效
        cached_a = await cache.get("prompt", context_a, "gpt-4", "v1")
        assert cached_a is None
        
        # novel_b 的缓存应该仍然有效
        cached_b = await cache.get("prompt", context_b, "gpt-4", "v1")
        assert cached_b is not None
        assert cached_b.request_id == "req_b"


class TestLLMCacheTTL:
    """TTL 过期测试"""

    @pytest.mark.asyncio
    async def test_cache_expires_after_ttl(self, cache):
        """验证 TTL 过期后缓存失效"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1")
        # 使用极短的 TTL
        await cache.set("prompt", context, result, ttl=0)
        # 等待一小段时间确保过期
        await asyncio.sleep(0.01)
        cached = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached is None

    @pytest.mark.asyncio
    async def test_cache_valid_within_ttl(self, cache):
        """验证 TTL 内缓存有效"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(request_id="req_1")
        # 使用较长的 TTL
        await cache.set("prompt", context, result, ttl=86400)
        cached = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached is not None
        assert cached.request_id == "req_1"


class TestLLMCacheSetBehavior:
    """缓存写入行为测试"""

    @pytest.mark.asyncio
    async def test_set_overwrites_existing_cache(self, cache):
        """验证重复 set 覆盖已有缓存"""
        context = MockIntelligenceContext(novel_id="n1")
        result_1 = MockIntelligenceResult(request_id="req_1")
        result_2 = MockIntelligenceResult(request_id="req_2")
        
        await cache.set("prompt", context, result_1)
        await cache.set("prompt", context, result_2)
        
        cached = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached is not None
        assert cached.request_id == "req_2"

    @pytest.mark.asyncio
    async def test_set_uses_result_model_version(self, cache):
        """验证 set 使用 result 中的 model_version 和 prompt_version"""
        context = MockIntelligenceContext(novel_id="n1")
        result = MockIntelligenceResult(
            request_id="req_1",
            model_version="gpt-4-turbo",
            prompt_version="emotion/v2"
        )
        
        await cache.set("prompt", context, result)
        
        # 使用 result 中存储的版本应该命中
        cached = await cache.get("prompt", context, "gpt-4-turbo", "emotion/v2")
        assert cached is not None
        assert cached.request_id == "req_1"
        
        # 使用不同版本应该不命中
        cached_miss = await cache.get("prompt", context, "gpt-4", "v1")
        assert cached_miss is None
