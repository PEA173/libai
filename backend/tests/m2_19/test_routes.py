"""M2.19 Plot API 路由层测试

验证 POST /api/v1/m2-19/generate
     GET /api/v1/m2-19/plot-plans
     PUT /api/v1/m2-19/plot-plans/{plan_id}/activate

覆盖：端点存在性、请求校验、Pydantic extra:forbid 行为。
功能漏修复批2（B-03）：三端点未实现统一 501 明示，禁止 200 空数据/假时间戳。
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

    def test_generate_returns_501_not_implemented(self):
        """验证有效请求返回 501 明示未实现（不再 200 空候选冒充成功）"""
        client = TestClient(app)
        response = client.post("/api/v1/m2-19/generate", json={
            "request_id": "req_001",
            "num_candidates": 5
        })
        assert response.status_code == 501
        assert "尚未实现" in response.json()["detail"]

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

class TestListPlotPlansEndpoint:
    """GET /api/v1/m2-19/plot-plans 端点测试（未实现 501）"""

    def test_list_plot_plans_returns_501(self):
        """验证列表端点 501 明示（不再 200 空列表冒充无计划）"""
        client = TestClient(app)
        response = client.get("/api/v1/m2-19/plot-plans")
        assert response.status_code == 501
        assert "尚未实现" in response.json()["detail"]


class TestActivatePlanEndpoint:
    """PUT /api/v1/m2-19/plot-plans/{plan_id}/activate 端点测试（未实现 501）"""

    def test_activate_returns_501_without_fake_timestamp(self):
        """验证激活 501 明示且不回假 activated_at"""
        client = TestClient(app)
        response = client.put("/api/v1/m2-19/plot-plans/plan_001/activate")
        assert response.status_code == 501
        assert "尚未实现" in response.json()["detail"]
        assert "activated_at" not in response.text

    def test_activate_rejects_extra_fields(self):
        """验证 Pydantic extra:forbid 拒绝未知字段"""
        client = TestClient(app)
        response = client.put(
            "/api/v1/m2-19/plot-plans/plan_001/activate",
            json={"approved_by": "author", "extra_field": "rejected"}
        )
        assert response.status_code == 422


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
