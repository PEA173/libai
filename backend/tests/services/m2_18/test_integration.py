# backend/tests/services/m2_18/test_integration.py
"""
M2.18 T15 - 端到端集成测试

验证完整流程：触发分析 -> Celery 任务 -> LLM 调用 -> 验证 -> 结果 -> 缓存
同时验证 M2.18 与 M2.17 的协同工作（Fallback 路径）。

设计参考: docs/m2_18_llm_intelligence_layer_design.md
"""
import pytest
import pytest_asyncio
import tempfile
import time
import uuid
from unittest.mock import AsyncMock, MagicMock, patch, call
from pathlib import Path


# ========== Fixtures ==========

@pytest.fixture
def project_temp_dir():
    """创建项目目录下的临时目录（避免 Windows 权限问题）"""
    temp_dir = Path(__file__).resolve().parent.parent.parent.parent / "tests" / ".pytest_tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    # 创建唯一子目录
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


# ========== Helper Functions ==========

def _create_mock_context(
    novel_id: str = "test-novel-001",
    request_id: str = "test-request-001",
) -> IntelligenceContext:
    """创建用于集成测试的 IntelligenceContext 实例"""
    return IntelligenceContext(
        world_snapshot=WorldSnapshot(
            characters={
                "char_001": {"name": "Test Character", "age": 25, "role": "protagonist"},
                "char_002": {"name": "Supporting Character", "age": 30, "role": "antagonist"},
            },
            locations={"loc_001": {"name": "Test Location", "type": "indoor"}},
            events=[
                {"id": "evt_001", "description": "Test event 1", "timestamp": 1700000000.0},
                {"id": "evt_002", "description": "Test event 2", "timestamp": 1700000100.0},
            ],
        ),
        narrative_context=NarrativeContext(
            recent_events=[
                {"id": "evt_001", "impact": 0.7},
                {"id": "evt_002", "impact": 0.5},
            ],
            active_arcs=[{"id": "arc_001", "name": "Main Arc", "progress": 0.3}],
            tension_level=0.65,
        ),
        enhancement_result=EnhancementResult(
            emotion_scores={"joy": 0.4, "sadness": 0.3, "anger": 0.2, "fear": 0.1},
            motivation_chains=[
                {"character_id": "char_001", "chain": ["revenge", "justice"]},
            ],
            conflict_predictions=[
                {"type": "interpersonal", "intensity": 0.8, "characters": ["char_001", "char_002"]},
            ],
        ),
        target_characters=["char_001"],
        analysis_focus=AnalysisFocus.CHARACTER,
        depth=AnalysisDepth.STANDARD,
        novel_id=novel_id,
        timestamp=time.time(),
        request_id=request_id,
    )


def _create_mock_result(
    request_id: str = "test-request-001",
    cache_hit: bool = False,
) -> IntelligenceResult:
    """创建用于集成测试的 IntelligenceResult 实例"""
    return IntelligenceResult(
        raw_analysis='{"emotion_deep_analysis": {"surface_emotions": [{"emotion": "anger", "intensity": 0.8, "trigger": "betrayal"}]}}',
        structured_output=StructuredIntelligence(
            emotion_deep_analysis={
                "surface_emotions": [
                    {"emotion": "anger", "intensity": 0.8, "trigger": "betrayal"},
                ],
                "deep_emotions": [
                    {"emotion": "trust issues", "root_cause": "childhood trauma"},
                ],
                "trajectory": {"direction": "escalating", "confidence": 0.85},
            }
        ),
        model_version="gpt-4-turbo-2024-04-09",
        prompt_version="emotion/v1",
        confidence_score=0.85,
        evaluation_scores=EvaluationScores(
            coherence=0.9,
            hallucination=0.1,
            relevance=0.85,
            consistency=0.9,
        ),
        validation_status=ValidationStatus.PASSED,
        validation_messages=["Phase 1 validation passed", "Phase 2 coherence check passed"],
        request_id=request_id,
        processing_time_ms=1500,
        cache_hit=cache_hit,
    )


def _create_mock_m2_17_fallback_result() -> dict:
    """创建 M2.17 Fallback 结果"""
    return {
        "emotion_scores": {"joy": 0.4, "sadness": 0.3, "anger": 0.2, "fear": 0.1},
        "analysis_method": "deterministic",
        "confidence": 0.6,
    }


# ========== End-to-End Flow Integration Tests ==========

class TestEndToEndFlow:
    """
    端到端流程集成测试
    
    验证完整流程：触发分析 -> Celery 任务 -> LLM 调用 -> 验证 -> 结果 -> 缓存
    """

    @pytest.mark.asyncio
    async def test_full_pipeline_trigger_to_cache(self, project_temp_dir):
        """
        测试完整端到端流程：
        1. 触发分析（构建 Context）
        2. 检查缓存（未命中）
        3. 调用 LLM
        4. 两阶段验证
        5. 写入缓存
        6. 再次请求（命中缓存）
        """
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator

        # === 准备阶段：创建 Mock 和真实依赖 ===
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(
            return_value='{"emotion_deep_analysis": {"surface_emotions": [{"emotion": "anger", "intensity": 0.8, "trigger": "betrayal"}], "deep_emotions": [{"emotion": "trust issues", "root_cause": "childhood trauma"}], "trajectory": {"direction": "escalating", "confidence": 0.85}}}'
        )
        llm_adapter.model_name = "gpt-4-turbo-2024-04-09"
        llm_adapter.max_tokens = 4096

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt for emotion analysis")

        db_path = project_temp_dir / "integration_cache.db"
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

        # === 阶段 1: 首次请求（缓存未命中）===
        result1 = await orchestrator.analyze(
            novel_id=context.novel_id,
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证结果完整性
        assert result1 is not None
        assert result1.cache_hit is False
        assert result1.model_version == "gpt-4-turbo-2024-04-09"
        assert result1.request_id == context.request_id
        assert result1.validation_status == ValidationStatus.PASSED
        assert result1.evaluation_scores is not None
        assert result1.evaluation_scores.coherence > 0
        assert result1.processing_time_ms >= 0

        # 验证 LLM 被调用
        llm_adapter.generate.assert_called_once()

        # 验证缓存被写入
        cache_set_called = cache.set.call_count if hasattr(cache.set, 'call_count') else True
        # 注意：真实 cache 没有 call_count，我们通过第二次请求验证

        # === 阶段 2: 第二次请求（缓存命中）===
        result2 = await orchestrator.analyze(
            novel_id=context.novel_id,
            analyzer_type="emotion",
            context=context,
            prompt_version="v1",
        )

        # 验证结果来自缓存
        assert result2 is not None
        # LLM 只被调用一次（第二次命中缓存）
        assert llm_adapter.generate.call_count == 1

        # === 阶段 3: 验证 WebSocket 进度推送 ===
        assert ws_manager.push_progress.call_count >= 2
        progress_values = []
        for call_args in ws_manager.push_progress.call_args_list:
            if 'data' in call_args.kwargs:
                data = call_args.kwargs['data']
            elif len(call_args.args) >= 2:
                data = call_args.args[1]
            else:
                continue
            if isinstance(data, dict) and 'progress' in data:
                progress_values.append(data['progress'])

        assert 100 in progress_values, f"Expected 100 in progress values, got {progress_values}"

        await cache.close()

    @pytest.mark.asyncio
    async def test_pipeline_with_validation_failure(self, project_temp_dir):
        """
        测试验证失败流程：
        1. 触发分析
        2. LLM 返回无效 JSON
        3. Phase 1 验证失败
        4. 抛出 IntelligenceValidationError（由调用方处理）
        """
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator
        from app.llm.evaluation.validator import IntelligenceValidationError

        # === 准备阶段 ===
        llm_adapter = AsyncMock()
        # 返回无效 JSON（验证应失败）
        llm_adapter.generate = AsyncMock(return_value='invalid json {not valid')
        llm_adapter.model_name = "gpt-4-turbo"

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        db_path = project_temp_dir / "validation_fail_cache.db"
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

        # === 执行：LLM 返回无效 JSON，验证失败抛出异常 ===
        with pytest.raises(IntelligenceValidationError) as exc_info:
            await orchestrator.analyze(
                novel_id=context.novel_id,
                analyzer_type="emotion",
                context=context,
                prompt_version="v1",
            )

        # 验证错误信息有意义
        assert "JSON" in str(exc_info.value) or "解析" in str(exc_info.value)

        await cache.close()

    @pytest.mark.asyncio
    async def test_pipeline_with_llm_failure_fallback_to_m2_17(self, project_temp_dir):
        """
        测试 LLM 失败时的 M2.17 Fallback 流程：
        1. 触发分析
        2. LLM 调用失败（网络错误/API 不可用）
        3. 异常被抛出（由上层 Analyzer 处理 Fallback）

        注意：LLMOrchestrator 本身不处理 Fallback，而是由 EmotionLLMAnalyzer 等
        上层 Analyzer 捕获异常并调用 analyze_deterministic。
        """
        from app.services.m2_18.orchestrator.llm_orchestrator import LLMOrchestrator
        from app.llm.cache.llm_cache import LLMCache
        from app.llm.evaluation.validator import TwoPhaseValidator

        # === 准备阶段 ===
        llm_adapter = AsyncMock()
        # 模拟 LLM API 失败
        llm_adapter.generate = AsyncMock(
            side_effect=Exception("LLM API unavailable: connection timeout")
        )
        llm_adapter.model_name = "gpt-4-turbo"

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        db_path = project_temp_dir / "fallback_cache.db"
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

        # === 执行：LLM 失败，Orchestrator 抛出异常 ===
        with pytest.raises(Exception) as exc_info:
            await orchestrator.analyze(
                novel_id=context.novel_id,
                analyzer_type="emotion",
                context=context,
                prompt_version="v1",
            )

        # 验证异常信息包含 LLM 错误
        assert "LLM API unavailable" in str(exc_info.value) or "connection timeout" in str(exc_info.value)
        # 验证 LLM 确实被调用过（但失败了）
        llm_adapter.generate.assert_called_once()

        await cache.close()


# ========== M2.18 与 M2.17 协同工作集成测试 ==========

class TestM2_18M2_17Integration:
    """
    M2.18 与 M2.17 协同工作集成测试
    
    验证 M2.18 正确调用 M2.17 作为 Fallback，
    以及 M2.18 读取 M2.17 的 EnhancementResult 作为输入。
    """

    @pytest.mark.asyncio
    async def test_m2_18_consumes_m2_17_enhancement_result(self):
        """
        验证 M2.18 IntelligenceContext 正确包含 M2.17 EnhancementResult。
        
        根据设计文档 Section 3.1，M2.18 的输入契约必须包含
        M2.17 的增强分析结果作为 enhancement_result 字段。
        """
        # 创建包含 M2.17 结果的上下文
        context = _create_mock_context()

        # 验证 M2.17 EnhancementResult 正确嵌入
        assert context.enhancement_result is not None
        assert context.enhancement_result.emotion_scores is not None
        assert len(context.enhancement_result.emotion_scores) > 0
        assert context.enhancement_result.motivation_chains is not None
        assert context.enhancement_result.conflict_predictions is not None

    @pytest.mark.asyncio
    async def test_m2_18_fallback_uses_m2_17_deterministic_analyzer(self):
        """
        验证 M2.18 Fallback 路径正确调用 M2.17 确定性分析器。
        
        根据设计文档 Section 10.2，EmotionLLMAnalyzer 在 LLM 失败时
        应调用 M2.17 EmotionAnalyzerService 作为 Fallback。
        """
        from app.services.m2_18.analyzers.emotion import EmotionLLMAnalyzer

        # 创建 LLM Adapter Mock（模拟失败）
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(side_effect=Exception("LLM API error"))
        llm_adapter.model_name = "gpt-4-turbo"

        # 创建 Prompt Resolver Mock
        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="rendered prompt")

        # 创建 M2.17 Fallback Mock
        m2_17_fallback = MagicMock()
        m2_17_fallback.analyze = MagicMock(return_value={
            "emotion_scores": {"joy": 0.4, "sadness": 0.3},
            "analysis_method": "deterministic",
        })

        # 创建 EmotionLLMAnalyzer
        analyzer = EmotionLLMAnalyzer(llm_adapter, prompt_resolver, m2_17_fallback)

        context = _create_mock_context()

        # 执行分析（应触发 Fallback）
        result = await analyzer.analyze(context, use_llm=True)

        # 验证 Fallback 被调用
        assert result is not None
        assert result.model_version == "m2_17_deterministic"
        m2_17_fallback.analyze.assert_called_once()

    @pytest.mark.asyncio
    async def test_m2_18_does_not_modify_m2_17_data(self):
        """
        验证 M2.18 不会修改 M2.17 数据（只读约束）。
        
        根据设计文档 Section 12.1，M2.18 只能读取 M2.17 数据，
        不能写入或修改 M2.17 表。
        """
        # 创建模拟的 M2.17 EnhancementResult
        enhancement_result = EnhancementResult(
            emotion_scores={"joy": 0.5, "sadness": 0.3},
            motivation_chains=[{"character_id": "char_001", "chain": ["revenge"]}],
            conflict_predictions=[{"type": "interpersonal", "intensity": 0.7}],
        )

        # 记录原始状态
        original_scores = enhancement_result.emotion_scores.copy()
        original_chains = enhancement_result.motivation_chains.copy()
        original_predictions = enhancement_result.conflict_predictions.copy()

        # 创建 M2.18 上下文
        context = IntelligenceContext(
            world_snapshot=WorldSnapshot(
                characters={"char_001": {"name": "Test"}},
                locations={},
                events=[],
            ),
            narrative_context=NarrativeContext(
                recent_events=[],
                active_arcs=[],
                tension_level=0.5,
            ),
            enhancement_result=enhancement_result,
            target_characters=["char_001"],
            analysis_focus=AnalysisFocus.CHARACTER,
            depth=AnalysisDepth.STANDARD,
            novel_id="test-novel",
            timestamp=time.time(),
            request_id="test-request",
        )

        # 验证 M2.18 读取 M2.17 数据
        assert context.enhancement_result.emotion_scores == original_scores
        assert context.enhancement_result.motivation_chains == original_chains
        assert context.enhancement_result.conflict_predictions == original_predictions

        # 验证原始数据未被修改（只读约束）
        assert enhancement_result.emotion_scores == original_scores
        assert enhancement_result.motivation_chains == original_chains
        assert enhancement_result.conflict_predictions == original_predictions


# ========== Cache Integration Tests ==========

class TestCacheIntegration:
    """
    缓存集成测试
    
    验证 Per-Novel LLM 缓存的正确性：
    1. 缓存写入和读取
    2. 缓存失效（World State 版本变化）
    3. 缓存 TTL 过期
    """

    @pytest.mark.asyncio
    async def test_cache_write_and_read(self, project_temp_dir):
        """
        验证缓存正确写入和读取。
        """
        from app.llm.cache.llm_cache import LLMCache

        db_path = project_temp_dir / "cache_test.db"
        cache = LLMCache(db_path)
        await cache._init_db()

        context = _create_mock_context()
        result = _create_mock_result()

        # 写入缓存
        await cache.set(
            prompt="test prompt",
            context=context,
            result=result,
        )

        # 读取缓存（使用正确的 model 和 prompt_version）
        cached = await cache.get(
            prompt="test prompt",
            context=context,
            model="gpt-4-turbo-2024-04-09",
            prompt_version="emotion/v1",
        )

        assert cached is not None
        assert cached.request_id == result.request_id
        assert cached.model_version == result.model_version

        await cache.close()

    @pytest.mark.asyncio
    async def test_cache_invalidation_on_world_state_change(self, project_temp_dir):
        """
        验证 World State 变化时缓存失效。
        
        根据设计文档 Section 8.2，World State 变更应导致该小说所有缓存失效。
        """
        from app.llm.cache.llm_cache import LLMCache

        db_path = project_temp_dir / "cache_invalidation_test.db"
        cache = LLMCache(db_path)
        await cache._init_db()

        context = _create_mock_context()
        result = _create_mock_result()

        # 写入缓存
        await cache.set(
            prompt="test prompt",
            context=context,
            result=result,
        )

        # 验证缓存存在（使用正确的 model 和 prompt_version）
        cached = await cache.get(
            prompt="test prompt",
            context=context,
            model="gpt-4-turbo-2024-04-09",
            prompt_version="emotion/v1",
        )
        assert cached is not None

        # 模拟 World State 版本变化（清除缓存）
        await cache.clear()

        # 验证缓存已清除
        cached_after_clear = await cache.get(
            prompt="test prompt",
            context=context,
            model="gpt-4-turbo-2024-04-09",
            prompt_version="emotion/v1",
        )
        assert cached_after_clear is None

        await cache.close()

    @pytest.mark.asyncio
    async def test_per_novel_cache_isolation(self, project_temp_dir):
        """
        验证 Per-Novel 缓存隔离：不同小说的缓存互不影响。
        """
        from app.llm.cache.llm_cache import LLMCache

        # 小说 1 的缓存
        db_path_1 = project_temp_dir / "novel_1_cache.db"
        cache_1 = LLMCache(db_path_1)
        await cache_1._init_db()

        # 小说 2 的缓存
        db_path_2 = project_temp_dir / "novel_2_cache.db"
        cache_2 = LLMCache(db_path_2)
        await cache_2._init_db()

        context_1 = _create_mock_context(novel_id="novel-001", request_id="req-001")
        context_2 = _create_mock_context(novel_id="novel-002", request_id="req-002")
        result_1 = _create_mock_result(request_id="req-001")
        result_2 = _create_mock_result(request_id="req-002")

        # 分别写入缓存
        await cache_1.set("prompt", context_1, result_1)
        await cache_2.set("prompt", context_2, result_2)

        # 验证缓存隔离（使用正确的 model 和 prompt_version）
        cached_1 = await cache_1.get("prompt", context_1, "gpt-4-turbo-2024-04-09", "emotion/v1")
        cached_2 = await cache_2.get("prompt", context_2, "gpt-4-turbo-2024-04-09", "emotion/v1")

        assert cached_1 is not None
        assert cached_2 is not None
        assert cached_1.request_id == "req-001"
        assert cached_2.request_id == "req-002"

        # 清除小说 1 的缓存不应影响小说 2
        await cache_1.clear()
        cached_1_after = await cache_1.get("prompt", context_1, "gpt-4-turbo-2024-04-09", "emotion/v1")
        cached_2_after = await cache_2.get("prompt", context_2, "gpt-4-turbo-2024-04-09", "emotion/v1")
        assert cached_1_after is None
        assert cached_2_after is not None

        await cache_1.close()
        await cache_2.close()


# ========== WebSocket Integration Tests ==========

class TestWebSocketIntegration:
    """
    WebSocket 进度推送集成测试
    
    验证 LLM 分析过程中的实时进度推送。
    """

    @pytest.mark.asyncio
    async def test_progress_sequence_matches_pipeline_stages(self):
        """
        验证进度序列匹配管道阶段：
        - 0%: 任务开始
        - 20%: 缓存未命中，调用 LLM
        - 80%: LLM 返回，验证中
        - 100%: 完成
        """
        from app.services.m2_18.api.websocket import IntelligenceProgressManager

        manager = IntelligenceProgressManager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        ws.send_json = AsyncMock()

        novel_id = "test-novel-ws"

        # 连接
        await manager.connect(novel_id, ws)
        assert manager.is_connected(novel_id)

        # 模拟完整进度序列
        progress_sequence = [
            {"progress": 0, "message": "任务开始"},
            {"progress": 20, "message": "调用 LLM"},
            {"progress": 80, "message": "验证结果"},
            {"progress": 100, "message": "完成", "cache_hit": False},
        ]

        for step in progress_sequence:
            await manager.push_progress(novel_id, step)

        # 验证发送了所有进度
        assert ws.send_json.call_count == 4

        # 验证进度值
        progress_values = []
        for call_args in ws.send_json.call_args_list:
            data = call_args[0][0]
            progress_values.append(data["progress"])

        assert progress_values == [0, 20, 80, 100]

    @pytest.mark.asyncio
    async def test_cache_hit_progress_notification(self):
        """
        验证缓存命中时的进度通知。
        """
        from app.services.m2_18.api.websocket import IntelligenceProgressManager

        manager = IntelligenceProgressManager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        ws.send_json = AsyncMock()

        novel_id = "test-novel-cache-hit"

        await manager.connect(novel_id, ws)

        # 缓存命中时直接推送 100%
        await manager.push_progress(novel_id, {
            "progress": 100,
            "message": "完成（缓存命中）",
            "cache_hit": True,
        })

        # 验证消息包含 cache_hit 标记
        call_args = ws.send_json.call_args[0][0]
        assert call_args["progress"] == 100
        assert call_args["cache_hit"] is True


# ========== Multi-Analyzer Integration Tests ==========

class TestMultiAnalyzerIntegration:
    """
    多分析器集成测试
    
    验证 Emotion、Motivation、Conflict、Summary 四个分析器
    能够协同工作，共享缓存和 WebSocket 连接。
    """

    @pytest.mark.asyncio
    async def test_all_analyzer_types_share_cache(self, project_temp_dir):
        """
        验证所有分析器类型共享同一缓存实例。
        """
        from app.llm.cache.llm_cache import LLMCache

        db_path = project_temp_dir / "shared_cache.db"
        cache = LLMCache(db_path)
        await cache._init_db()

        context = _create_mock_context()

        # 模拟不同分析器类型写入缓存
        analyzer_types = ["emotion", "motivation", "conflict", "summary"]
        for analyzer_type in analyzer_types:
            result = _create_mock_result(request_id=f"req-{analyzer_type}")
            await cache.set(
                prompt=f"prompt for {analyzer_type}",
                context=context,
                result=result,
            )

        # 验证每种类型都能从缓存读取（使用正确的 prompt_version）
        for analyzer_type in analyzer_types:
            cached = await cache.get(
                prompt=f"prompt for {analyzer_type}",
                context=context,
                model="gpt-4-turbo-2024-04-09",
                prompt_version="emotion/v1",
            )
            assert cached is not None
            assert cached.request_id == f"req-{analyzer_type}"

        await cache.close()

    @pytest.mark.asyncio
    async def test_deterministic_fallback_for_all_analyzers(self):
        """
        验证所有分析器类型都支持 Deterministic Fallback。
        
        根据设计文档 Section 10.1，每个分析器必须实现
        analyze_deterministic 方法。
        """
        # 验证 EmotionLLMAnalyzer 有 deterministic fallback
        from app.services.m2_18.analyzers.emotion import EmotionLLMAnalyzer

        llm_adapter = AsyncMock()
        prompt_resolver = MagicMock()
        fallback = MagicMock()
        fallback.analyze = MagicMock(return_value={"test": True})

        analyzer = EmotionLLMAnalyzer(llm_adapter, prompt_resolver, fallback)

        # 验证接口存在
        assert hasattr(analyzer, 'analyze_deterministic')
        assert callable(analyzer.analyze_deterministic)

        context = _create_mock_context()

        # 验证 deterministic 分析可用
        result = await analyzer.analyze_deterministic(context)
        assert result is not None
        assert result.model_version == "m2_17_deterministic"


# ========== Error Handling Integration Tests ==========

class TestErrorHandlingIntegration:
    """
    错误处理集成测试
    
    验证系统在各种错误场景下的行为：
    1. LLM API 不可用
    2. 验证失败
    3. 缓存写入失败
    """

    @pytest.mark.asyncio
    async def test_graceful_degradation_on_llm_failure(self):
        """
        验证 LLM 失败时的优雅降级。
        
        系统应自动切换到 Deterministic Fallback，
        不应导致整个分析流程中断。
        """
        from app.services.m2_18.analyzers.emotion import EmotionLLMAnalyzer

        # LLM Adapter 始终失败
        llm_adapter = AsyncMock()
        llm_adapter.generate = AsyncMock(side_effect=Exception("LLM API down"))
        llm_adapter.model_name = "gpt-4-turbo"

        prompt_resolver = MagicMock()
        prompt_resolver.render = MagicMock(return_value="prompt")

        # Fallback 正常工作
        fallback = MagicMock()
        fallback.analyze = MagicMock(return_value={"fallback": True, "confidence": 0.6})

        analyzer = EmotionLLMAnalyzer(llm_adapter, prompt_resolver, fallback)
        context = _create_mock_context()

        # 执行分析（LLM 失败，应降级到 Fallback）
        result = await analyzer.analyze(context, use_llm=True)

        # 验证仍然返回有效结果
        assert result is not None
        assert result.validation_status == ValidationStatus.PASSED
        assert result.model_version == "m2_17_deterministic"

    @pytest.mark.asyncio
    async def test_validation_error_returns_meaningful_message(self):
        """
        验证验证失败时返回有意义的错误信息。
        
        根据规则 9，catch 块必须向用户显示有意义的错误信息。
        """
        from app.llm.evaluation.validator import TwoPhaseValidator

        validator = TwoPhaseValidator()

        # 无效 JSON 输入
        invalid_json = "not valid json"

        # 验证 Phase 1 失败时抛出异常
        with pytest.raises(Exception) as exc_info:
            validator.validate_phase1(invalid_json)

        # 验证错误信息有意义
        assert "Phase 1 failed" in str(exc_info.value) or "JSON" in str(exc_info.value)


# ========== API Integration Tests ==========

class TestAPIIntegration:
    """
    API 层集成测试
    
    验证 M2.18 API Routes 与其他组件的集成。
    """

    def test_analyze_endpoint_integration(self):
        """
        验证 analyze 端点与其他组件的集成。
        """
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.services.m2_18.api.routes import router as m2_18_router
        from unittest.mock import patch, MagicMock

        _test_app = FastAPI()
        _test_app.include_router(m2_18_router)
        client = TestClient(_test_app)

        mock_task = MagicMock()
        mock_task.id = "test-task-integration-001"

        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_celery_task:
            mock_celery_task.delay.return_value = mock_task

            response = client.post(
                "/api/v1/m2-18/novels/test-novel-001/analyze",
                json={
                    "analyzer_type": "emotion",
                    "target_characters": ["char_001"],
                    "focus": "character",
                    "depth": "standard",
                    "prompt_version": "latest",
                    "use_llm": True,
                },
            )

        assert response.status_code == 202
        data = response.json()
        assert data["task_id"] == "test-task-integration-001"
        assert data["status"] == "queued"

    def test_cache_clear_integration(self):
        """
        验证缓存清除端点的集成。
        """
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.services.m2_18.api.routes import router as m2_18_router
        from unittest.mock import patch, AsyncMock

        _test_app = FastAPI()
        _test_app.include_router(m2_18_router)
        client = TestClient(_test_app)

        with patch(
            "app.services.m2_18.api.routes.LLMCache"
        ) as mock_cache_class:
            mock_cache = AsyncMock()
            mock_cache.clear = AsyncMock(return_value=None)
            mock_cache_class.return_value = mock_cache

            response = client.delete(
                "/api/v1/m2-18/novels/test-novel-001/cache"
            )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "cleared"
