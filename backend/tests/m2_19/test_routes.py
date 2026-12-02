"""M2.19 Plot API 路由层测试

验证 POST /api/v1/m2-19/generate
     GET /api/v1/m2-19/plot-plans
     PUT /api/v1/m2-19/plot-plans/{plan_id}/activate

覆盖：端点存在性、请求校验、响应格式、Pydantic extra:forbid 行为
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.m2_19.api.routes import router as m2_19_router

# 单元测试轻量隔离应用：直接挂载被测路由，避免全局 main.py 延迟挂载与未预热 503
app = FastAPI()
app.include_router(m2_19_router)


class TestGenerateEndpoint:
    """POST /api/v1/m2-19/generate 端点测试"""

    def test_generate_returns_200_with_valid_request(self):
        """验证有效请求返回 200"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 5
        })
        assert response.status_code == 200

    def test_generate_returns_expected_fields(self):
        """验证响应包含所有预期字段"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_m2_19_test",
            "num_candidates": 3
        })
        data = response.json()
        assert "request_id" in data
        assert "num_candidates" in data
        assert "candidates" in data
        assert "status" in data

    def test_generate_returns_correct_request_id(self):
        """验证 request_id 被正确回传"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_custom_123",
            "num_candidates": 5
        })
        data = response.json()
        assert data["request_id"] == "req_custom_123"
        assert data["num_candidates"] == 5

    def test_generate_default_num_candidates(self):
        """验证 num_candidates 默认为 5"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_default"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["num_candidates"] == 5

    def test_generate_rejects_missing_request_id(self):
        """验证缺少必填字段 request_id 返回 422"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "num_candidates": 5
        })
        assert response.status_code == 422

    def test_generate_rejects_num_candidates_out_of_range(self):
        """验证 num_candidates 超出范围返回 422"""
        client = TestClient(app)
        # 测试超过上限
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 11
        })
        assert response.status_code == 422

        # 测试低于下限
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 0
        })
        assert response.status_code == 422

    def test_generate_rejects_extra_fields(self):
        """验证 Pydantic extra:forbid 拒绝未知字段"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 5,
            "unknown_field": "should_be_rejected"
        })
        assert response.status_code == 422

    def test_generate_returns_empty_candidates_list(self):
        """验证占位实现返回空的候选列表"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 5
        })
        data = response.json()
        assert data["candidates"] == []
        assert data["status"] == "not_implemented"


class TestListPlotPlansEndpoint:
    """GET /api/v1/m2-19/plot-plans 端点测试"""

    def test_list_plot_plans_returns_200(self):
        """验证列表端点返回 200"""
        client = TestClient(app)
        response = client.get("/api/v1/m2-19/plot-plans")
        assert response.status_code == 200

    def test_list_plot_plans_returns_expected_structure(self):
        """验证响应结构正确"""
        client = TestClient(app)
        response = client.get("/api/v1/m2-19/plot-plans")
        data = response.json()
        assert "plot_plans" in data
        assert "total" in data
        assert "status" in data

    def test_list_plot_plans_returns_empty_list_initially(self):
        """验证初始状态返回空列表"""
        client = TestClient(app)
        response = client.get("/api/v1/m2-19/plot-plans")
        data = response.json()
        assert data["plot_plans"] == []
        assert data["total"] == 0

    def test_list_plot_plans_total_matches_list_length(self):
        """验证 total 字段与列表长度一致"""
        client = TestClient(app)
        response = client.get("/api/v1/m2-19/plot-plans")
        data = response.json()
        assert data["total"] == len(data["plot_plans"])


class TestActivatePlanEndpoint:
    """PUT /api/v1/m2-19/plot-plans/{plan_id}/activate 端点测试"""

    def test_activate_returns_200(self):
        """验证激活端点返回 200"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate")
        assert response.status_code == 200

    def test_activate_returns_expected_fields(self):
        """验证响应包含所有预期字段"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate")
        data = response.json()
        assert "status" in data
        assert "plan_id" in data
        assert "approved_by" in data
        assert "activated_at" in data

    def test_activate_returns_correct_plan_id(self):
        """验证 plan_id 被正确回传"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_custom_456/activate")
        data = response.json()
        assert data["plan_id"] == "plan_custom_456"

    def test_activate_default_approved_by(self):
        """验证默认 approved_by 为 'author'"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate")
        data = response.json()
        assert data["approved_by"] == "author"

    def test_activate_with_custom_approved_by(self):
        """验证自定义 approved_by 被正确传递"""
        client = TestClient(app)
        response = client.put(
            "/api/v1/m2-19/plot-plans/plan_001/activate",
            json={"approved_by": "editor_john"}
        )
        data = response.json()
        assert data["approved_by"] == "editor_john"

    def test_activate_with_empty_body(self):
        """验证空请求体也能正常工作"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate", json={})
        assert response.status_code == 200
        data = response.json()
        assert data["approved_by"] == "author"

    def test_activate_rejects_extra_fields(self):
        """验证 Pydantic extra:forbid 拒绝未知字段"""
        client = TestClient(app)
        response = client.put(
            "/api/v1/m2-19/plot-plans/plan_001/activate",
            json={"approved_by": "author", "extra_field": "rejected"}
        )
        assert response.status_code == 422

    def test_activate_returns_timestamp(self):
        """验证激活响应包含时间戳"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate")
        data = response.json()
        assert data["activated_at"] is not None
        assert len(data["activated_at"]) > 0


class TestRouteRegistration:
    """路由注册验证"""

    def test_m2_19_routes_are_registered(self):
        """验证 M2.19 路由已注册到主应用"""
        # 使用 openapi() 获取规范中的路径（更可靠）
        schema = app.openapi()
        paths = schema.get("paths", {})
        assert "/api/v1/m2-19/generate" in paths
        assert "/api/v1/m2-19/plot-plans" in paths
        assert "/api/v1/m2-19/plot-plans/{plan_id}/activate" in paths

    def test_m2_19_router_has_correct_prefix(self):
        """验证路由器具有正确的前缀"""
        from app.m2_19.api.routes import router
        assert router.prefix == "/api/v1/m2-19"

    def test_m2_19_router_has_correct_tags(self):
        """验证路由器具有正确的标签"""
        from app.m2_19.api.routes import router
        assert "m2_19" in router.tags
