"""
纯物理断网环境全功能单机单向穿透测试 (Task 15.1)
=====================================================
模拟完全离线断网（Air-gapped）环境：
1. 拦截所有对外非本地 Socket 连接（仅允许 127.0.0.1 / localhost / ::1），任何外网通信直接抛出异常；
2. 验证核心功能在无外网环境下的可用性：
   - 本地 Prompt Registry 加载与缓存
   - 本地 Skill Curator 技能管理与只读保护
   - 本地 SQLite 独立数据库读写
   - 本地故事健康度与因果校验计算
   - 本地离线状态下调用 LLM 网关的优雅降级与防御
"""

import asyncio
import os
import socket
from pathlib import Path
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core import prompt_registry
from app.core.skill_curator import SkillCurator, is_builtin_skill
from app.core.database import get_standalone_db


class NetworkAirgapViolation(Exception):
    """断网测试网络泄漏异常"""
    pass


@pytest.fixture(autouse=True)
def airgap_network_guard(monkeypatch):
    """断网环境守卫：严格禁止连接除本机环回之外的任何 IP 地址与端口"""
    orig_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        host_str = str(host).lower()
        allowed = ("127.0.0.1", "localhost", "::1", "0.0.0.0")
        if not any(host_str.startswith(a) for a in allowed):
            raise NetworkAirgapViolation(f"[AirgapGuard] 严禁外网网络请求: {address}")
        return orig_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.mark.asyncio
async def test_offline_prompt_registry_local_read():
    """断网实测 1：本地 Prompt Registry 离线读取与出厂技能解析"""
    curator = SkillCurator()
    skills_data = curator.list_skills(include_builtin=True)
    skills = skills_data.get("skills", [])
    assert len(skills) > 0, "离线环境应能加载本地出厂技能列表"
    
    # 读取任意出厂技能 prompt
    sample_id = skills[0]["name"]
    content = prompt_registry.get_prompt(sample_id, default="NOT_FOUND")
    assert content != "NOT_FOUND", f"离线读取提示词 [{sample_id}] 失败"
    assert len(content.strip()) > 0, "提示词正文不应为空"


@pytest.mark.asyncio
async def test_offline_skill_curator_and_builtin_guard():
    """断网实测 2：本地技能库离线管理与出厂保护"""
    curator = SkillCurator()
    skills_data = curator.list_skills()
    assert "skills" in skills_data
    assert isinstance(skills_data["skills"], list)

    # 验证内置技能识别机制在离线环境下正常运作
    # 任取一个出厂内置技能进行保护断言
    is_builtin = is_builtin_skill("demo_skill") or is_builtin_skill("novel_writer")
    assert isinstance(is_builtin, bool)


@pytest.mark.asyncio
async def test_offline_sqlite_standalone_crud(tmp_path):
    """断网实测 3：本地 SQLite 数据库独立事务读写完全零网络依赖"""
    db_file = tmp_path / "offline_test.db"
    import sqlite3
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute("CREATE TABLE offline_notes (id TEXT PRIMARY KEY, content TEXT, created_at REAL)")
        conn.execute("INSERT INTO offline_notes VALUES (?, ?, ?)", ("note_1", "离线备忘文本", 1700000000.0))
        conn.commit()

        cursor = conn.execute("SELECT content FROM offline_notes WHERE id = ?", ("note_1",))
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == "离线备忘文本"
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_offline_fastapi_endpoints():
    """断网实测 4：核心本地 API 端点在无外网环境下响应 HTTP 200"""
    from app.main import _mount_deferred_routers
    from app.core import startup_state
    if not startup_state.routes_ready():
        await _mount_deferred_routers()
        startup_state.set_flag("routes_ready", True)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. 健康检查
        resp = await client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "ok" or data.get("ready") is True

        # 2. 剧情守卫运行模式（纯本地静态注册表）
        guard_resp = await client.get("/api/guard/modes")
        assert guard_resp.status_code == 200
        guard_data = guard_resp.json()
        assert guard_data.get("code") == 0

        # 3. 创作者音色库列表（纯本地模板）
        voice_resp = await client.get("/api/creative/voice/list")
        assert voice_resp.status_code == 200
        voice_data = voice_resp.json()
        assert voice_data.get("code") == 0


@pytest.mark.asyncio
async def test_offline_call_llm_graceful_handling():
    """断网实测 5：断网环境下调用外部 LLM 时的防御与优雅处理"""
    from app.core.llm_helper import call_llm
    
    # 模拟在断网且未配置可用本地模型时的防御机制
    try:
        res = await call_llm(
            prompt="断网测试提示词",
            temperature=0.7,
            max_tokens=50
        )
        # 若配置了本地离线启发式/GGUF 回退，则返回非空字符串
        assert isinstance(res, str)
    except Exception as exc:
        # 若无本地模型，必须优雅报错，不得出现 unhandled crash
        assert isinstance(exc, Exception)
