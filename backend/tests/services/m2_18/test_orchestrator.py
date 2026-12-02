# backend/tests/services/m2_18/test_orchestrator.py
"""
M2.18 T11 - Celery 异步管道测试 (TDD RED 阶段)

验证 LLMOrchestrator 和 analyze_with_llm Celery 任务：
1. 缓存命中时立即返回
2. 缓存未命中时调用 LLM
3. 验证后写入缓存
4. 失败时重试
5. WebSocket 进度推送 (0% -> 20% -> 80% -> 100%)
"""
import pytest
import pytest_asyncio
import tempfile
import os
from unittest.mock import AsyncMock, MagicMock, patch, call
from pathlib import Path


@pytest.fixture
def project_temp_dir():
    """创建项目目录下的临时目录（避免 Windows 权限问题）"""
    temp_dir = Path(__file__).resolve().parent.parent.parent.parent / "tests" / ".pytest_tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    # 创建唯一子目录
    import uuid
    unique_dir = temp_dir / str(uuid.uuid4())[:8]
    unique_dir.mkdir(exist_ok=True)
    yield unique_dir
    # 清理
    try:
        import shutil
        shutil.rmtree(unique_dir, ignore_errors=True)
    except Exception:
        pass

from app.services.m2_18.models.intelligence_context import (
    IntelligenceContext,
    WorldSnapshot,
    NarrativeContext,
    EnhancementResult,
)
from app.services.m2_18.models.intelligence_result import (
    IntelligenceResult,
    StructuredIntelligence,
    EvaluationScores,
)
from app.services.m2_18.models.enums import (
    AnalysisFocus,
    AnalysisDepth,
    ValidationStatus,
)


# ========== 辅助函数 ==========

def _create_mock_context() -> IntelligenceContext:
    """创建用于测试的 IntelligenceContext 实例"""
    return IntelligenceContext(
        world_snapshot=WorldSnapshot(
            characters={"char_001": {"name": "Test Character", "age": 25}},
            locations={"loc_001": {"name": "Test Location"}},
            events=[{"id": "evt_001", "description": "Test event"}],
        ),
        narrative_context=NarrativeContext(
            recent_events=[{"id": "evt_001"}],
            active_arcs=[{"id": "arc_001"}],
            tension_level=0.5,
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"joy": 0.6, "sadness": 0.3},
            motivation_chains=[],
            conflict_predictions=[],
        ),
        target_characters=["char_001"],
        analysis_focus=AnalysisFocus.CHARACTER,
        depth=AnalysisDepth.STANDARD,
        novel_id="test-novel-001",
        timestamp=1700000000.0,
        request_id="test-request-001",
    )


def _create_mock_result() -> IntelligenceResult:
    """创建用于测试的 IntelligenceResult 实例"""
    return IntelligenceResult(
        raw_analysis='{"emotion_deep_analysis": {"surface_emotions": []}}',
        structured_output=StructuredIntelligence(
            emotion_deep_analysis={"surface_emotions": []}
        ),
        model_version="gpt-4-turbo",
        prompt_version="emotion/v1",
        confidence_score=0.85,
        evaluation_scores=EvaluationScores(
            coherence=0.9,
            hallucination=0.1,
            relevance=0.85,
            consistency=0.9,
        ),
        validation_status=ValidationStatus.PASSED,
        validation_messages=[],
        request_id="test-request-001",
        processing_time_ms=1500,
    )


# ========== LLMOrchestrator 测试 ==========

class TestLLMOrchestrator:
    """LLMOrchestrator 测试套件"""

    @pytest.fixture
    def mock_llm_adapter(self):
        """创建 LLM Adapter Mock"""
        adapter = AsyncMock()
        adapter.generate = AsyncMock(
            return_value='{"emotion_deep_analysis": {"surface_emotions": []}}'
        )
        adapter.model_name = "gpt-4-turbo"
        return adapter

    @pytest.fixture
    def mock_prompt_resolver(self):
        """创建 Prompt Resolver Mock"""
        resolver = MagicMock()
        resolver.render = MagicMock(return_value="rendered prompt for emotion analysis")
        return resolver

    @pytest.fixture
    def mock_cache(self):
        """创建 LLMCache Mock"""
        cache = AsyncMock()
        cache.get = AsyncMock(return_value=None)  # 默认缓存未命中
        cache.set = AsyncMock(return_value=None)
        return cache

    @pytest.fixture
    def mock_validator(self):
        """创建 TwoPhaseValidator Mock"""
        validator = MagicMock()
        validator.validate_phase1 = MagicMock(
            return_value=StructuredIntelligence(
                emotion_deep_analysis={"surface_emotions": []}
            )
        )
        validator.validate_phase2 = AsyncMock(
            return_value=EvaluationScores(
                coherence=0.9,
                hallucination=0.1,
                relevance=0.85,
                consistency=0.9,
            )
        )
        return validator

    @pytest.fixture
    def mock_ws_manager(self):
        """创建 WebSocket Progress Manager Mock"""
        manager = AsyncMock()
        manager.push_progress = AsyncMock(return_value=None)
        return manager

    @pytest.fixture
    def orchestrator(
        self,
        mock_llm_adapter,
        mock_prompt_resolver,
        mock_cache,
        mock_validator,
        mock_ws_manager,
    ):
        """创建配置好的 LLMOrchestrator 实例"""
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator

        return LLMOrchestrator(
            llm_adapter=mock_llm_adapter,
            prompt_resolver=mock_prompt_resolver,
            cache=mock_cache,
            validator=mock_validator,
            ws_manager=mock_ws_manager,
        )

    @pytest.mark.asyncio
    async def test_cache_hit_returns_immediately(
        self, orchestrator, mock_cache
    ):
        """验证缓存命中时立即返回结果，不调用 LLM"""
        # 设置缓存命中
        cached_result = _create_mock_result()
        cached_result.cache_hit = True
        mock_cache.get = AsyncMock(return_value=cached_result)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证返回缓存结果
        assert result is not None
        assert result.cache_hit is True
        # 验证 LLM 未被调用
        orchestrator.llm.generate.assert_not_called()
        # 验证缓存被查询
        mock_cache.get.assert_called_once()

    @pytest.mark.asyncio
    async def test_cache_miss_calls_llm(
        self, orchestrator, mock_cache
    ):
        """验证缓存未命中时调用 LLM"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证 LLM 被调用
        orchestrator.llm.generate.assert_called_once()
        # 验证结果不为 None
        assert result is not None
        assert result.cache_hit is False

    @pytest.mark.asyncio
    async def test_result_written_to_cache_after_llm_call(
        self, orchestrator, mock_cache
    ):
        """验证 LLM 调用后结果写入缓存"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证缓存被写入
        mock_cache.set.assert_called_once()

    @pytest.mark.asyncio
    async def test_websocket_progress_pushed(
        self, orchestrator, mock_ws_manager, mock_cache
    ):
        """验证 WebSocket 进度推送 (0% -> 20% -> 80% -> 100%)"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证进度推送被调用
        assert mock_ws_manager.push_progress.call_count >= 2
        # 验证包含 100% 完成进度
        # push_progress 签名: push_progress(novel_id, data={...})
        progress_values = []
        for call_args in mock_ws_manager.push_progress.call_args_list:
            # 从 kwargs 或 args 获取 data 字典
            if 'data' in call_args.kwargs:
                data = call_args.kwargs['data']
            elif len(call_args.args) >= 2:
                data = call_args.args[1]
            else:
                continue
            if isinstance(data, dict) and 'progress' in data:
                progress_values.append(data['progress'])

        assert 100 in progress_values, f"Expected 100 in progress values, got {progress_values}"

    @pytest.mark.asyncio
    async def test_validation_performed_on_llm_output(
        self, orchestrator, mock_cache
    ):
        """验证 LLM 输出经过两阶段验证"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证 Phase 1 验证被调用
        orchestrator._validator.validate_phase1.assert_called_once()
        # 验证 Phase 2 验证被调用
        orchestrator._validator.validate_phase2.assert_called_once()
        # 验证结果包含评估分数
        assert result.evaluation_scores is not None

    @pytest.mark.asyncio
    async def test_retry_on_failure(
        self, orchestrator, mock_cache, mock_ws_manager
    ):
        """验证失败时重试机制"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)
        # 设置 LLM 调用失败
        orchestrator.llm.generate = AsyncMock(
            side_effect=Exception("LLM API error")
        )

        context = _create_mock_context()

        # 验证异常被抛出（由 Celery 处理重试）
        with pytest.raises(Exception) as exc_info:
            await orchestrator.analyze(
                novel_id="test-novel-001",
                analyzer_type="emotion",
                context=context,
                prompt_version="v1",
            )

        assert "LLM API error" in str(exc_info.value)
        # 验证错误进度推送
        mock_ws_manager.push_progress.assert_called()

    @pytest.mark.asyncio
    async def test_prompt_rendered_with_context(
        self, orchestrator, mock_cache
    ):
        """验证 Prompt 使用上下文渲染"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证 Prompt 渲染被调用
        orchestrator.prompts.render.assert_called_once()
        # 验证渲染参数包含 analyzer_type
        call_args = orchestrator.prompts.render.call_args
        assert call_args[0][0] == "emotion"

    @pytest.mark.asyncio
    async def test_result_contains_model_version(
        self, orchestrator, mock_cache
    ):
        """验证结果包含模型版本信息"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证模型版本来自 LLM Adapter
        assert result.model_version == "gpt-4-turbo"

    @pytest.mark.asyncio
    async def test_result_contains_request_id(
        self, orchestrator, mock_cache
    ):
        """验证结果包含请求 ID"""
        # 设置缓存未命中
        mock_cache.get = AsyncMock(return_value=None)

        context = _create_mock_context()
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证请求 ID 来自上下文
        assert result.request_id == context.request_id


# ========== analyze_with_llm Celery 任务测试 ==========

class TestAnalyzeWithLLMTask:
    """analyze_with_llm Celery 任务测试套件"""

    @pytest.fixture
    def mock_orchestrator(self):
        """创建 LLMOrchestrator Mock"""
        orchestrator = AsyncMock()
        orchestrator.analyze = AsyncMock(return_value=_create_mock_result())
        return orchestrator

    @pytest.mark.asyncio
    async def test_task_calls_orchestrator_analyze(self, mock_orchestrator):
        """验证 Celery 任务调用 LLMOrchestrator.analyze"""
        from app.services.m2_18.orchestrator.tasks import analyze_with_llm

        context = _create_mock_context()
        context_dict = context.model_dump()

        # 模拟任务执行
        with patch(
            "app.services.m2_18.orchestrator.tasks._get_orchestrator",
            return_value=mock_orchestrator,
        ):
            result = await analyze_with_llm.run(
                novel_id="test-novel-001",
                analyzer_type="emotion",
                context_dict=context_dict,
                prompt_version="v1",
            )

        # 验证 orchestrator.analyze 被调用
        mock_orchestrator.analyze.assert_called_once()
        # 验证返回结果
        assert result is not None

    @pytest.mark.asyncio
    async def test_task_handles_cache_hit(self, mock_orchestrator):
        """验证 Celery 任务处理缓存命中"""
        from app.services.m2_18.orchestrator.tasks import analyze_with_llm

        cached_result = _create_mock_result()
        cached_result.cache_hit = True
        mock_orchestrator.analyze = AsyncMock(return_value=cached_result)

        context = _create_mock_context()
        context_dict = context.model_dump()

        with patch(
            "app.services.m2_18.orchestrator.tasks._get_orchestrator",
            return_value=mock_orchestrator,
        ):
            result = await analyze_with_llm.run(
                novel_id="test-novel-001",
                analyzer_type="emotion",
                context_dict=context_dict,
                prompt_version="v1",
            )

        # 验证缓存命中 (result 是 dict)
        if isinstance(result, dict):
            assert result.get("cache_hit") is True
        else:
            assert result.cache_hit is True

    @pytest.mark.asyncio
    async def test_task_retries_on_failure(self):
        """验证 Celery 任务失败时重试"""
        from app.services.m2_18.orchestrator.tasks import analyze_with_llm

        context = _create_mock_context()
        context_dict = context.model_dump()

        # 模拟 orchestrator 抛出异常
        mock_orchestrator = AsyncMock()
        mock_orchestrator.analyze = AsyncMock(
            side_effect=Exception("LLM service unavailable")
        )

        with patch(
            "app.services.m2_18.orchestrator.tasks._get_orchestrator",
            return_value=mock_orchestrator,
        ):
            # 验证异常被抛出（Celery 会捕获并触发重试）
            with pytest.raises(Exception) as exc_info:
                await analyze_with_llm.run(
                    novel_id="test-novel-001",
                    analyzer_type="emotion",
                    context_dict=context_dict,
                    prompt_version="v1",
                )

            assert "LLM service unavailable" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_task_pushes_progress_via_websocket(self, mock_orchestrator):
        """验证 Celery 任务通过 WebSocket 推送进度"""
        from app.services.m2_18.orchestrator.tasks import analyze_with_llm

        context = _create_mock_context()
        context_dict = context.model_dump()

        with patch(
            "app.services.m2_18.orchestrator.tasks._get_orchestrator",
            return_value=mock_orchestrator,
        ):
            await analyze_with_llm.run(
                novel_id="test-novel-001",
                analyzer_type="emotion",
                context_dict=context_dict,
                prompt_version="v1",
            )

        # 验证进度推送由 orchestrator 内部处理
        mock_orchestrator.analyze.assert_called_once()


# ========== 集成测试 ==========

class TestOrchestratorIntegration:
    """LLMOrchestrator 集成测试套件"""

    @pytest.mark.asyncio
    async def test_full_pipeline_cache_miss(self, project_temp_dir):
        """验证完整流程：缓存未命中 -> LLM 调用 -> 验证 -> 缓存写入"""
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator

        # 创建真实依赖
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(
            return_value='{"emotion_deep_analysis": {"surface_emotions": [{"emotion": "joy", "intensity": 0.8}]}}'
        )
        llm_adapter.model_name = "gpt-4-turbo"

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        # 使用临时数据库创建真实缓存
        db_path = project_temp_dir / "test_cache.db"
        cache = LLMCache(db_path)
        await cache._init_db()

        validator = TwoPhaseValidator()

        ws_manager = AsyncMock()
        ws_manager.push_progress = AsyncMock()

        orchestrator = LLMOrchestrator(
            llm_adapter=llm_adapter,
            prompt_resolver=prompt_resolver,
            cache=cache,
            validator=validator,
            ws_manager=ws_manager,
        )

        context = _create_mock_context()

        # 第一次调用：缓存未命中
        result1 = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        assert result1 is not None
        assert result1.cache_hit is False
        assert result1.model_version == "gpt-4-turbo"

        # 第二次调用：缓存命中
        result2 = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        assert result2 is not None
        # 验证 LLM 只被调用一次（第二次命中缓存）
        assert llm_adapter.generate.call_count == 1

        await cache.close()

    @pytest.mark.asyncio
    async def test_full_pipeline_cache_hit(self, project_temp_dir):
        """验证完整流程：缓存命中 -> 直接返回"""
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator

        # 创建真实依赖
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(
            return_value='{"emotion_deep_analysis": {"surface_emotions": []}}'
        )
        llm_adapter.model_name = "gpt-4-turbo"

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        db_path = project_temp_dir / "test_cache.db"
        cache = LLMCache(db_path)
        await cache._init_db()

        validator = TwoPhaseValidator()

        ws_manager = AsyncMock()
        ws_manager.push_progress = AsyncMock()

        orchestrator = LLMOrchestrator(
            llm_adapter=llm_adapter,
            prompt_resolver=prompt_resolver,
            cache=cache,
            validator=validator,
            ws_manager=ws_manager,
        )

        context = _create_mock_context()

        # 第一次调用
        await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 第二次调用应该命中缓存
        result = await orchestrator.analyze(
            novel_id="test-novel-001",
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        assert result is not None
        # LLM 只被调用一次
        assert llm_adapter.generate.call_count == 1

        await cache.close()
