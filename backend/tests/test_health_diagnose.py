# backend/tests/test_health_diagnose.py
"""健康诊断与一键修复测试

覆盖：
- /api/health/diagnose 结构完整性（中文问题清单、级别、修复动作字段）
- 缓存判定：未显式配置外部缓存时进程内回退不报假警，显式配置连不上才报
- /api/health/repair 非法动作返回中文错误
- 修复动作幂等（重复执行不抛异常）
"""
import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class TestHealthDiagnose:
    """诊断端点结构测试（不依赖外部服务真实状态，只验证响应形状）"""

    def test_diagnose_returns_issue_list_with_chinese_fields(self):
        """诊断必须返回列表结构，且问题标题为中文（不能是裸英文异常）"""
        r = client.get("/api/health/diagnose")
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert "healthy" in body
        assert "summary" in body
        assert isinstance(body["issues"], list)
        for issue in body["issues"]:
            # 核心字段齐全
            for key in ("id", "level", "title", "detail", "cause", "fixable", "fix_action", "needs_input", "goto"):
                assert key in issue, f"问题条目缺少字段 {key}"
            # 问题标题不能是英文原始异常串
            assert any('\u4e00' <= ch <= '\u9fff' for ch in issue["title"]), \
                f"问题标题必须包含中文: {issue['title']}"
            # id/level 为机器可读字段，保持英文
            assert issue["level"] in ("error", "warning")

    def test_diagnose_fixable_issues_have_valid_actions(self):
        """可修复的问题必须给出已知的修复动作 ID"""
        r = client.get("/api/health/diagnose")
        assert r.status_code == 200
        body = r.json()
        known_actions = {
            "start_redis", "restart_redis", "init_db", "repair_db",
            "rebuild_fts", "cleanup_cache", "start_ollama", "repair_model_config",
        }
        for issue in body["issues"]:
            if issue["fixable"]:
                assert issue["fix_action"] in known_actions, \
                    f"未知修复动作: {issue['fix_action']}"
            if issue["needs_input"]:
                # 需要人工处理的问题必须给出指引或跳转目标
                assert issue.get("guide") or issue.get("goto"), \
                    f"needs_input 问题必须带 guide 或 goto: {issue['id']}"


class TestRepairEndpoint:
    """一键修复端点测试"""

    def test_repair_unknown_action_returns_chinese_error(self):
        """非法修复动作必须返回 success=False 与中文提示，而非 500"""
        r = client.post("/api/health/repair", json={"action": "not_exist_action"})
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is False
        assert any('\u4e00' <= ch <= '\u9fff' for ch in body["message"]), \
            f"错误信息必须为中文: {body['message']}"

    def test_repair_missing_action_returns_chinese_error(self):
        """缺 action 字段由后端统一校验层以中文错误返回（422）"""
        r = client.post("/api/health/repair", json={})
        assert r.status_code == 422
        body = r.json()
        assert body["success"] is False
        assert any('\u4e00' <= ch <= '\u9fff' for ch in body.get("msg", "")), \
            f"错误信息必须为中文: {body.get('msg')}"

    @pytest.mark.asyncio
    async def test_repair_action_is_idempotent(self):
        """core utilities 修复动作（不走真实启动）重复执行不抛异常"""
        from app.api.health import _repair_cleanup_cache
        # 清缓存幂等：连续两次执行都返回 success
        r1 = await _repair_cleanup_cache()
        r2 = await _repair_cleanup_cache()
        assert r1["success"] is True
        assert r2["success"] is True
        assert "缓存" in r1["message"]


class TestDiagnoseWithMocks:
    """受控环境下验证缓存判定（2026-12-19 假报警修复口径）：
    未显式配置外部缓存时进程内回退正常、不报问题；显式配置却连不上/冲突才报。"""

    @pytest.mark.asyncio
    async def test_explicit_cache_port_conflict_detected(self):
        """显式配置外部缓存 + 端口占用但连不上 → cache_port_conflict 警告"""
        from unittest.mock import AsyncMock
        from app.api import health as health_mod
        from app.services.health_state import assess_cache

        state = assess_cache(ping_ok=False, port_open=True, explicit_external=True, in_process_ok=True)
        with patch("app.services.health_state.get_cache_state", new=AsyncMock(return_value=state)):
            result = await health_mod.health_diagnose()
        ids = {i["id"] for i in result["issues"]}
        assert "cache_port_conflict" in ids
        issue = next(i for i in result["issues"] if i["id"] == "cache_port_conflict")
        assert issue["level"] == "warning"
        assert "外部缓存" in issue["title"]

    @pytest.mark.asyncio
    async def test_explicit_cache_down_detects_missing_service(self):
        """显式配置外部缓存 + 服务未运行 → redis_down，可一键启动"""
        from unittest.mock import AsyncMock
        from app.api import health as health_mod
        from app.services.health_state import assess_cache

        state = assess_cache(ping_ok=False, port_open=False, explicit_external=True, in_process_ok=True)
        with patch("app.services.health_state.get_cache_state", new=AsyncMock(return_value=state)):
            result = await health_mod.health_diagnose()
        ids = {i["id"] for i in result["issues"]}
        assert "redis_down" in ids
        issue = next(i for i in result["issues"] if i["id"] == "redis_down")
        assert issue["fix_action"] == "start_redis"

    @pytest.mark.asyncio
    async def test_no_external_cache_configured_is_not_a_problem(self):
        """未显式配置外部缓存 + 服务未运行 → 进程内缓存正常，不进问题列表（假报警回归）"""
        from unittest.mock import AsyncMock
        from app.api import health as health_mod
        from app.services.health_state import assess_cache

        state = assess_cache(ping_ok=False, port_open=False, explicit_external=False, in_process_ok=True)
        with patch("app.services.health_state.get_cache_state", new=AsyncMock(return_value=state)):
            result = await health_mod.health_diagnose()
        ids = {i["id"] for i in result["issues"]}
        assert "redis_down" not in ids
        assert "cache_port_conflict" not in ids
        cache_check = next(c for c in result["checks"] if c["id"] == "cache_service")
        assert cache_check["status"] == "ok"
        assert "进程内缓存" in cache_check["summary"]
        # 顶部计数与问题列表一致
        assert sum(result["issue_counts"].values()) == len(result["issues"])
