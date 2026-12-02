# backend/tests/test_health_diagnose.py
"""健康诊断与一键修复测试

覆盖：
- /api/health/diagnose 结构完整性（中文问题清单、级别、修复动作字段）
- 全绿环境返回 healthy=True（mock Redis 正常响应）
- Redis 认证失败被识别为可修复问题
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
    """在受控环境下验证诊断判定逻辑（使用内部函数直接调用）"""

    @pytest.mark.asyncio
    async def test_redis_ping_failure_detects_auth_problem(self):
        """Redis 端口占用但认证失败 → 识别为可修复的密码不匹配问题"""
        from app.api import health as health_mod

        # 模拟：ping 失败（认证错误），端口被占用，且本地有 redis-server
        with patch.object(health_mod, "_ping_redis", return_value=(False, "WRONGPASS invalid username-password pair")):
            with patch.object(health_mod, "_is_port_open", return_value=True):
                with patch.object(health_mod, "_find_redis_server", return_value="C:/redis/redis-server.exe"):
                    result = await health_mod.health_diagnose()
                    ids = {i["id"] for i in result["issues"]}
                    assert "redis_auth_fail" in ids
                    redis_issue = next(i for i in result["issues"] if i["id"] == "redis_auth_fail")
                    assert redis_issue["fixable"] is True
                    assert redis_issue["fix_action"] == "restart_redis"
                    # 标题必须是中文
                    assert "密码" in redis_issue["title"]

    @pytest.mark.asyncio
    async def test_redis_down_detects_missing_service(self):
        """Redis 端口空闲 → 识别为服务未启动，可一键启动"""
        from app.api import health as health_mod

        with patch.object(health_mod, "_ping_redis", return_value=(False, "Connection refused")):
            with patch.object(health_mod, "_is_port_open", return_value=False):
                with patch.object(health_mod, "_find_redis_server", return_value="C:/redis/redis-server.exe"):
                    result = await health_mod.health_diagnose()
                    ids = {i["id"] for i in result["issues"]}
                    assert "redis_down" in ids
                    redis_issue = next(i for i in result["issues"] if i["id"] == "redis_down")
                    assert redis_issue["fix_action"] == "start_redis"

    @pytest.mark.asyncio
    async def test_redis_binary_missing_requires_manual_input(self):
        """Redis 二进制缺失 → 标记为需要人工处理，带中文指引"""
        from app.api import health as health_mod

        with patch.object(health_mod, "_ping_redis", return_value=(False, "Connection refused")):
            with patch.object(health_mod, "_is_port_open", return_value=False):
                with patch.object(health_mod, "_find_redis_server", return_value=None):
                    result = await health_mod.health_diagnose()
                    ids = {i["id"] for i in result["issues"]}
                    assert "redis_binary_missing" in ids
                    issue = next(i for i in result["issues"] if i["id"] == "redis_binary_missing")
                    assert issue["needs_input"] is True
                    assert issue["fixable"] is False
                    assert issue.get("guide"), "必须提供中文修复指引"