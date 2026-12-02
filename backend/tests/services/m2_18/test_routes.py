# backend/tests/services/m2_18/test_routes.py
"""
M2.18 T13 - API Routes 测试 (TDD RED 阶段)

验证 M2.18 FastAPI 路由：
1. POST /api/v1/m2-18/novels/{novel_id}/analyze — 触发分析
2. GET /api/v1/m2-18/novels/{novel_id}/results/{task_id} — 获取结果
3. GET /api/v1/m2-18/novels/{novel_id}/cache/stats — 缓存统计
4. DELETE /api/v1/m2-18/novels/{novel_id}/cache — 清除缓存
5. WebSocket /api/v1/m2-18/novels/{novel_id}/ws — 实时进度

设计参考: docs/m2_18_llm_intelligence_layer_design.md Section 11.1
"""
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import AsyncClient, ASGITransport

from app.services.m2_18.api.routes import router as m2_18_router

# 单元测试轻量隔离应用：直接挂载被测路由，避免全局 main.py 重复生命周期引发递归与 40s 冷启动
_test_app = FastAPI()
_test_app.include_router(m2_18_router)


# ========== Fixtures ==========

@pytest.fixture
def client():
    """创建轻量隔离的同步 TestClient"""
    return TestClient(_test_app)


@pytest.fixture
def mock_celery_task():
    """创建模拟的 Celery 任务"""
    task = MagicMock()
    task.id = "test-task-id-12345"
    return task


@pytest.fixture
def mock_async_result():
    """创建模拟的 AsyncResult"""
    result = MagicMock()
    result.ready.return_value = True
    result.status = "SUCCESS"
    result.get.return_value = {
        "raw_analysis": '{"test": true}',
        "structured_output": {"emotion_deep_analysis": {"test": True}},
        "model_version": "gpt-4-turbo",
        "prompt_version": "emotion/v1",
        "confidence_score": 0.85,
        "evaluation_scores": {
            "coherence": 0.9,
            "hallucination": 0.1,
            "relevance": 0.8,
            "consistency": 0.95,
        },
        "validation_status": "passed",
        "request_id": "test-request-001",
        "processing_time_ms": 1500,
        "cache_hit": False,
    }
    return result


@pytest.fixture
def valid_analysis_request():
    """有效的分析请求数据"""
    return {
        "analyzer_type": "emotion",
        "target_characters": ["char_001"],
        "focus": "character",
        "depth": "standard",
        "prompt_version": "latest",
        "use_llm": True,
    }


# ========== POST /analyze 测试 ==========

class TestPostAnalyze:
    """POST /api/v1/m2-18/novels/{novel_id}/analyze 测试套件"""

    def test_analyze_endpoint_returns_202(self, client, mock_celery_task, valid_analysis_request):
        """验证 analyze 端点返回 202 Accepted"""
        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_task:
            mock_task.delay.return_value = mock_celery_task
            response = client.post(
                "/api/v1/m2-18/novels/test-novel-001/analyze",
                json=valid_analysis_request,
            )

        assert response.status_code == 202

    def test_analyze_endpoint_returns_task_id(self, client, mock_celery_task, valid_analysis_request):
        """验证 analyze 端点返回 task_id"""
        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_task:
            mock_task.delay.return_value = mock_celery_task
            response = client.post(
                "/api/v1/m2-18/novels/test-novel-001/analyze",
                json=valid_analysis_request,
            )

        data = response.json()
        assert "task_id" in data
        assert data["task_id"] == "test-task-id-12345"

    def test_analyze_endpoint_returns_queued_status(self, client, mock_celery_task, valid_analysis_request):
        """验证 analyze 端点返回 queued 状态"""
        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_task:
            mock_task.delay.return_value = mock_celery_task
            response = client.post(
                "/api/v1/m2-18/novels/test-novel-001/analyze",
                json=valid_analysis_request,
            )

        data = response.json()
        assert data.get("status") == "queued"

    def test_analyze_endpoint_calls_celery_delay(self, client, mock_celery_task, valid_analysis_request):
        """验证 analyze 端点调用 Celery delay 方法"""
        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_task:
            mock_task.delay.return_value = mock_celery_task
            client.post(
                "/api/v1/m2-18/novels/test-novel-001/analyze",
                json=valid_analysis_request,
            )

        mock_task.delay.assert_called_once()

    def test_analyze_endpoint_validates_request_body(self, client):
        """验证 analyze 端点校验请求体"""
        # 缺少必填字段 analyzer_type
        invalid_request = {
            "target_characters": ["char_001"],
        }
        response = client.post(
            "/api/v1/m2-18/novels/test-novel-001/analyze",
            json=invalid_request,
        )

        # 应该返回 422 验证错误
        assert response.status_code == 422

    def test_analyze_endpoint_accepts_all_analyzer_types(self, client, mock_celery_task):
        """验证 analyze 端点接受所有分析器类型"""
        analyzer_types = ["emotion", "motivation", "conflict", "summary"]

        with patch(
            "app.services.m2_18.api.routes.analyze_with_llm"
        ) as mock_task:
            mock_task.delay.return_value = mock_celery_task

            for analyzer_type in analyzer_types:
                request_data = {
                    "analyzer_type": analyzer_type,
                    "target_characters": ["char_001"],
                }
                response = client.post(
                    "/api/v1/m2-18/novels/test-novel-001/analyze",
                    json=request_data,
                )
                assert response.status_code == 202, f"Failed for analyzer_type={analyzer_type}"


# ========== GET /results/{task_id} 测试 ==========

class TestGetResult:
    """GET /api/v1/m2-18/novels/{novel_id}/results/{task_id} 测试套件"""

    def test_get_result_endpoint_exists(self, client, mock_async_result):
        """验证 result 端点存在并返回正确状态码"""
        # AsyncResult 在函数内部导入，需要 mock celery.result.AsyncResult
        with patch(
            "celery.result.AsyncResult"
        ) as mock_result_class:
            mock_result_class.return_value = mock_async_result
            response = client.get(
                "/api/v1/m2-18/novels/test-novel-001/results/test-task-id"
            )

        assert response.status_code == 200

    def test_get_result_returns_result_when_ready(self, client, mock_async_result):
        """验证任务完成时返回结果"""
        with patch(
            "celery.result.AsyncResult"
        ) as mock_result_class:
            mock_result_class.return_value = mock_async_result
            response = client.get(
                "/api/v1/m2-18/novels/test-novel-001/results/test-task-id"
            )

        data = response.json()
        assert "raw_analysis" in data or "status" in data

    def test_get_result_returns_status_when_not_ready(self, client):
        """验证任务未完成时返回状态"""
        mock_result = MagicMock()
        mock_result.ready.return_value = False
        mock_result.status = "PENDING"

        with patch(
            "celery.result.AsyncResult"
        ) as mock_result_class:
            mock_result_class.return_value = mock_result
            response = client.get(
                "/api/v1/m2-18/novels/test-novel-001/results/test-task-id"
            )

        assert response.status_code == 200
        data = response.json()
        assert data.get("status") == "PENDING"


# ========== GET /cache/stats 测试 ==========

class TestGetCacheStats:
    """GET /api/v1/m2-18/novels/{novel_id}/cache/stats 测试套件"""

    def test_cache_stats_endpoint_exists(self, client):
        """验证 cache stats 端点存在"""
        with patch(
            "app.services.m2_18.api.routes.LLMCache"
        ) as mock_cache_class:
            mock_cache = AsyncMock()
            mock_cache.get_stats = AsyncMock(return_value={
                "total_entries": 10,
                "hit_rate": 0.85,
                "size_bytes": 1024000,
            })
            mock_cache_class.return_value = mock_cache
            response = client.get(
                "/api/v1/m2-18/novels/test-novel-001/cache/stats"
            )

        assert response.status_code == 200

    def test_cache_stats_returns_stats_data(self, client):
        """验证 cache stats 返回统计数据"""
        with patch(
            "app.services.m2_18.api.routes.LLMCache"
        ) as mock_cache_class:
            mock_cache = AsyncMock()
            mock_cache.get_stats = AsyncMock(return_value={
                "total_entries": 10,
                "hit_rate": 0.85,
                "size_bytes": 1024000,
            })
            mock_cache_class.return_value = mock_cache
            response = client.get(
                "/api/v1/m2-18/novels/test-novel-001/cache/stats"
            )

        data = response.json()
        assert "total_entries" in data
        assert "hit_rate" in data


# ========== DELETE /cache 测试 ==========

class TestDeleteCache:
    """DELETE /api/v1/m2-18/novels/{novel_id}/cache 测试套件"""

    def test_clear_cache_endpoint_exists(self, client):
        """验证 clear cache 端点存在"""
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

    def test_clear_cache_returns_success_status(self, client):
        """验证 clear cache 返回成功状态"""
        with patch(
            "app.services.m2_18.api.routes.LLMCache"
        ) as mock_cache_class:
            mock_cache = AsyncMock()
            mock_cache.clear = AsyncMock(return_value=None)
            mock_cache_class.return_value = mock_cache
            response = client.delete(
                "/api/v1/m2-18/novels/test-novel-001/cache"
            )

        data = response.json()
        assert data.get("status") == "cleared"


# ========== WebSocket /ws 测试 ==========

class TestWebSocketEndpoint:
    """WebSocket /api/v1/m2-18/novels/{novel_id}/ws 测试套件"""

    def test_websocket_endpoint_exists(self, client):
        """验证 WebSocket 端点存在"""
        # WebSocket 端点测试需要使用 WebSocket 客户端
        # 这里验证路由注册正确
        from app.services.m2_18.api.routes import router
        routes = [route.path for route in router.routes]
        # 路由路径包含完整前缀 /api/v1/m2-18/
        assert "/api/v1/m2-18/novels/{novel_id}/ws" in routes

    @pytest.mark.asyncio
    async def test_websocket_connection_and_disconnect(self):
        """验证 WebSocket 连接和断开"""
        from app.services.m2_18.api.websocket import IntelligenceProgressManager

        manager = IntelligenceProgressManager()
        mock_ws = AsyncMock()
        mock_ws.accept = AsyncMock()
        mock_ws.receive_text = AsyncMock(side_effect=Exception("disconnect"))

        novel_id = "test-novel-001"

        # 模拟 WebSocket 连接
        await manager.connect(novel_id, mock_ws)
        assert manager.is_connected(novel_id)

        # 断开连接
        manager.disconnect(novel_id)
        assert not manager.is_connected(novel_id)


# ========== 路由前缀测试 ==========

class TestRoutePrefix:
    """路由前缀测试套件"""

    def test_routes_have_correct_prefix(self):
        """验证路由具有正确的前缀"""
        from app.services.m2_18.api.routes import router
        assert router.prefix == "/api/v1/m2-18"

    def test_routes_have_correct_tags(self):
        """验证路由具有正确的标签"""
        from app.services.m2_18.api.routes import router
        assert "M2.18 Intelligence" in router.tags


# ========== 请求/响应模型测试 ==========

class TestRequestResponseModels:
    """请求/响应模型测试套件"""

    def test_analysis_request_model(self):
        """验证 AnalysisRequest 模型"""
        from app.services.m2_18.api.models import AnalysisRequest

        request = AnalysisRequest(
            analyzer_type="emotion",
            target_characters=["char_001"],
            focus="character",
            depth="standard",
            prompt_version="latest",
            use_llm=True,
        )
        assert request.analyzer_type == "emotion"
        assert request.target_characters == ["char_001"]
        assert request.use_llm is True

    def test_analysis_request_defaults(self):
        """验证 AnalysisRequest 默认值"""
        from app.services.m2_18.api.models import AnalysisRequest

        request = AnalysisRequest(
            analyzer_type="emotion",
            target_characters=["char_001"],
        )
        assert request.focus == "character"
        assert request.depth == "standard"
        assert request.prompt_version == "latest"
        assert request.use_llm is True

    def test_analysis_response_model(self):
        """验证 AnalysisResponse 模型"""
        from app.services.m2_18.api.models import AnalysisResponse

        response = AnalysisResponse(
            task_id="test-task-id",
            status="queued",
            estimated_time_ms=5000,
        )
        assert response.task_id == "test-task-id"
        assert response.status == "queued"
        assert response.estimated_time_ms == 5000

    def test_analysis_response_optional_estimated_time(self):
        """验证 AnalysisResponse estimated_time_ms 可选"""
        from app.services.m2_18.api.models import AnalysisResponse

        response = AnalysisResponse(
            task_id="test-task-id",
            status="queued",
        )
        assert response.estimated_time_ms is None
