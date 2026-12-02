"""
backend/tests/test_workspace_trust_and_terminal.py — 工作区信任模型与终端安全深度对标测试
对标 VS Code (Workspace Trust) / Claude Code (Command Sandboxing)
"""

import asyncio
import json
import os
import sqlite3
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.paths import (
    REPO_ROOT,
    ROOT_DIR,
    DATA_DIR,
    VAULTS_DIR,
    get_trusted_workspace_roots,
    resolve_workspace_path,
)
from app.core.terminal_security import (
    classify_command,
    parse_cd_target,
    CommandRiskLevel,
)
from app.core.creative_crud_tools import (
    terminal_execute,
    file_write,
    file_read,
    get_terminal_session_cwd,
    set_terminal_session_cwd,
    _TERMINAL_SESSION_CWDS,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """确保单测在完全隔离的临时数据库中运行"""
    fake_db = tmp_path / "test_app.db"
    fake_vaults = tmp_path / "test_vaults"
    fake_vaults.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_PATH", str(fake_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")

    with patch("app.core.paths.DATABASE_PATH", fake_db):
        yield fake_db


def test_repo_root_and_trusted_workspace_roots():
    """验证 Monorepo 仓库主工作区解析及多工作区根目录"""
    assert REPO_ROOT.exists()
    assert (REPO_ROOT / "backend").exists()
    assert (REPO_ROOT / "ui-frontend").exists()

    roots = get_trusted_workspace_roots()
    assert REPO_ROOT.resolve() in roots
    assert ROOT_DIR.resolve() in roots
    assert DATA_DIR.resolve() in roots
    assert VAULTS_DIR.resolve() in roots

    # 指定 novel_id 时包含小说专属 vault
    novel_roots = get_trusted_workspace_roots(novel_id="novel_100")
    novel_vault = (VAULTS_DIR / "novel_100").resolve()
    assert novel_vault in novel_roots


def test_resolve_workspace_path_within_monorepo():
    """验证工作区内各子目录（前端/后端/根脚本）被正确信任"""
    ok, resolved, reason = resolve_workspace_path("ui-frontend")
    assert ok is True
    assert resolved == (REPO_ROOT / "ui-frontend").resolve()

    ok2, resolved2, _ = resolve_workspace_path("ui-frontend/src")
    assert ok2 is True
    assert resolved2 == (REPO_ROOT / "ui-frontend" / "src").resolve()

    ok3, resolved3, _ = resolve_workspace_path("backend/app")
    assert ok3 is True
    assert resolved3 == (REPO_ROOT / "backend" / "app").resolve()


def test_resolve_workspace_path_security_attacks():
    """验证防御路径逃逸、UNC 网络共享、NTFS 流与保留设备名"""
    # 1. 路径穿越到项目外
    forbidden = "C:\\Windows\\System32" if os.name == "nt" else "/etc/passwd"
    ok, _, reason = resolve_workspace_path(forbidden)
    assert ok is False
    assert "超出允许的项目边界" in reason

    # 2. UNC 网络路径
    ok_unc, _, reason_unc = resolve_workspace_path(r"\\192.168.1.100\share\evil.exe")
    assert ok_unc is False
    assert "UNC" in reason_unc

    # 3. NTFS 备用数据流 (::$DATA)
    ok_ads, _, reason_ads = resolve_workspace_path("notes.txt::$DATA")
    assert ok_ads is False
    assert "NTFS" in reason_ads

    # 4. Windows 保留设备文件名 (CON, NUL, AUX)
    ok_dev, _, reason_dev = resolve_workspace_path("CON.txt")
    assert ok_dev is False
    assert "Windows 保留设备名" in reason_dev


def test_command_risk_classification():
    """验证命令风险等级引擎对只读、修改与高危破坏指令的精准分类"""
    # Safe Read 只读探测
    level, _ = classify_command("git status -s")
    assert level == CommandRiskLevel.SAFE_READ

    level, _ = classify_command("git diff --stat")
    assert level == CommandRiskLevel.SAFE_READ

    level, _ = classify_command("dir")
    assert level == CommandRiskLevel.SAFE_READ

    level, _ = classify_command("ls -la")
    assert level == CommandRiskLevel.SAFE_READ

    level, _ = classify_command("pytest tests/")
    assert level == CommandRiskLevel.SAFE_READ

    level, _ = classify_command("node -v")
    assert level == CommandRiskLevel.SAFE_READ

    # Workspace Mutate 工作区常规操作
    level, _ = classify_command("npm run build")
    assert level == CommandRiskLevel.WORKSPACE_MUTATE

    level, _ = classify_command("git commit -m 'feat: test'")
    assert level == CommandRiskLevel.WORKSPACE_MUTATE

    # Destructive Block 高危破坏指令（全通道硬拦截）
    level, _ = classify_command("rm -rf /")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK

    level, _ = classify_command("format c:")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK

    level, _ = classify_command("del /f /s /q c:")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK

    level, _ = classify_command("shutdown -s -t 0")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK


def test_parse_cd_target():
    """验证 cd 意图解析器支持常见格式并拒绝复合命令逃逸"""
    assert parse_cd_target("cd ui-frontend") == "ui-frontend"
    assert parse_cd_target("cd ..") == ".."
    assert parse_cd_target('cd "ui-frontend/src"') == "ui-frontend/src"
    assert parse_cd_target("cd /d ui-frontend") == "ui-frontend"
    assert parse_cd_target("cd") == "."
    assert parse_cd_target("pwd") == "."
    assert parse_cd_target("Set-Location ui-frontend") == "ui-frontend"

    # 复合命令不单独提取 cd，由 shell 统一解释
    assert parse_cd_target("cd ui-frontend && npm test") is None
    assert parse_cd_target("cd dir ; ls") is None


@pytest.mark.asyncio
async def test_stateful_session_cwd_navigation(isolated_env):
    """验证终端有状态 CWD 会话切换与越界拦截"""
    session_id = "test_sess_cwd_1"
    _TERMINAL_SESSION_CWDS.pop(session_id, None)

    # 1. 切换到 ui-frontend
    res = await terminal_execute("cd ui-frontend", process_session_id=session_id, actor="user")
    assert res["success"] is True
    assert res.get("is_cd") is True
    assert "ui-frontend" in res["current_cwd"]
    assert get_terminal_session_cwd(session_id) == (REPO_ROOT / "ui-frontend").resolve()

    # 2. 查询当前工作目录
    res_pwd = await terminal_execute("cd", process_session_id=session_id, actor="user")
    assert res_pwd["success"] is True
    assert "ui-frontend" in res_pwd["stdout"]

    # 3. 试图逃逸到项目根目录外（例如 cd ../../../../../..）
    res_escape = await terminal_execute("cd ../../../../../..", process_session_id=session_id, actor="user")
    assert res_escape["success"] is False
    assert res_escape.get("blocked") is True
    assert "超出允许的项目边界" in res_escape.get("stderr", "")
    # CWD 依然保持在原合法路径，不被非法窜改
    assert get_terminal_session_cwd(session_id) == (REPO_ROOT / "ui-frontend").resolve()


@pytest.mark.asyncio
async def test_dual_track_permissions_user_vs_agent(isolated_env):
    """
    验证双轨制权限：
      - actor='user'：开发者交互控制台，在受信任工作区内直接执行
      - actor='agent'：AI 智能体工具调用，未开 allow_terminal 时 Fail-Closed 阻断
    """
    # 数据库中默认 allow_terminal=False
    cmd = "echo user_ok"
    
    # 1. 用户控制台执行 -> 允许
    res_user = await terminal_execute(cmd, actor="user")
    assert res_user["success"] is True
    assert "user_ok" in res_user["stdout"]

    # 2. Agent 自动调用 -> 严格拦截
    res_agent = await terminal_execute(cmd, actor="agent")
    assert res_agent["success"] is False
    assert res_agent.get("blocked") is True
    assert "禁用" in res_agent["stderr"]

    # 3. 开启 allow_terminal 后，Agent 调用放行
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": True}),)
        )

    res_agent_enabled = await terminal_execute(cmd, actor="agent")
    assert res_agent_enabled["success"] is True
    assert "user_ok" in res_agent_enabled["stdout"]


@pytest.mark.asyncio
async def test_file_read_and_write_across_trusted_workspace(tmp_path, monkeypatch):
    """验证工作区文件读写支持 Monorepo 范围并防御边界逃逸"""
    # 写入工作区内文件
    test_rel_path = "backend/data/test_workspace_file.txt"
    res_w = await file_write(test_rel_path, "Hello Workspace Trust!")
    assert res_w["success"] is True
    assert (REPO_ROOT / test_rel_path).exists()

    # 读取工作区内文件
    res_r = await file_read(test_rel_path)
    assert res_r["success"] is True
    assert "Hello Workspace Trust!" in res_r["content"]

    # 尝试写入工作区外文件 -> 拦截
    res_bad = await file_write("C:\\Windows\\hacker.txt" if os.name == "nt" else "/etc/hacker.txt", "bad")
    assert res_bad["success"] is False
    assert "超出项目工作区范围" in res_bad["error"]

    # 清理测试写入的文件
    try:
        (REPO_ROOT / test_rel_path).unlink()
    except Exception:
        pass
