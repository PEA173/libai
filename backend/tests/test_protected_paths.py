"""
系统文件强制保护层与四档权限门禁测试：

1. paths.py 保护层：is_protected_system_path / is_sensitive_file
2. terminal_security.py：系统目录破坏模式分类 + find_protected_target 兜底扫描
3. terminal_execute / file_write / file_read 全通道强制保护（任何权限档位不可关闭）
4. agent_runtime auto 档（对标 acceptEdits）：WRITE 放行、终端/DELETE 仍受控
5. capability 门禁：未开启 DENY，已开启仍强制人工确认
"""

import json
import sqlite3
from types import SimpleNamespace

import pytest
from unittest.mock import patch

from app.core.paths import is_protected_system_path, is_sensitive_file
from app.core.terminal_security import (
    classify_command,
    CommandRiskLevel,
    find_protected_target,
)
from app.core.creative_crud_tools import terminal_execute, file_write, file_read
from app.core.agent_runtime import authorize_tool, Channel, AuthAction


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Ensure tests run isolated from production database and vaults."""
    fake_db = tmp_path / "test_app.db"
    fake_db.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_PATH", str(fake_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")
    with patch("app.core.paths.DATABASE_PATH", fake_db):
        yield fake_db


def _enable_terminal(db_path, extra_policy=None):
    policy = {"allow_terminal": True}
    if extra_policy:
        policy.update(extra_policy)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps(policy),)
        )


# ============================================================
# 1. paths.py 保护层
# ============================================================

def test_protected_system_path_hits_windows_dir():
    hit, reason = is_protected_system_path("C:\\Windows\\System32\\drivers\\etc\\hosts")
    assert hit is True
    assert "受保护系统目录" in reason


def test_protected_system_path_hits_program_files():
    hit, _ = is_protected_system_path("C:\\Program Files\\SomeApp\\x.dll")
    assert hit is True


def test_protected_system_path_workspace_dir_not_protected(tmp_path):
    hit, _ = is_protected_system_path(str(tmp_path / "novel.txt"))
    assert hit is False


def test_sensitive_file_env():
    hit, reason = is_sensitive_file("G:/some/repo/.env")
    assert hit is True
    assert "敏感文件" in reason


def test_sensitive_file_ssh_key_and_cert():
    assert is_sensitive_file("C:/Users/x/.ssh/id_rsa")[0] is True
    assert is_sensitive_file("G:/repo/certs/server.pem")[0] is True
    assert is_sensitive_file("G:/repo/config/credentials.json")[0] is True


def test_sensitive_file_normal_file_not_sensitive():
    assert is_sensitive_file("G:/repo/章纲.md")[0] is False
    assert is_sensitive_file("G:/repo/main.py")[0] is False


# ============================================================
# 2. terminal_security 分类与兜底扫描
# ============================================================

def test_classify_command_blocks_windows_del():
    level, reason = classify_command("del C:\\Windows\\System32\\drivers\\test.sys")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK
    assert "系统关键目录" in reason or "破坏" in reason


def test_classify_command_blocks_rd_program_files():
    level, _ = classify_command("rd /s /q C:\\Program Files\\SomeApp")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK


def test_classify_command_blocks_remove_item_windows():
    level, _ = classify_command("Remove-Item -Recurse -Force C:\\Windows\\Temp")
    assert level == CommandRiskLevel.DESTRUCTIVE_BLOCK


def test_find_protected_target_catches_copy_into_windows():
    reason = find_protected_target("copy C:\\tmp\\virus.dll C:\\Windows\\System32\\virus.dll")
    assert reason is not None
    assert "受保护系统目录" in reason


def test_find_protected_target_safe_read_allows_system_dir_browse():
    # 只读命令允许浏览系统目录（include_protected_dirs=False）
    assert find_protected_target("dir C:\\Windows", include_protected_dirs=False) is None


def test_find_protected_target_blocks_env_read_even_safe_read():
    # 凭据文件保护不受只读豁免：type .env 任何通道都拦截
    reason = find_protected_target("type G:\\repo\\.env", include_protected_dirs=False)
    assert reason is not None
    assert "敏感文件" in reason


# ============================================================
# 3. terminal_execute / file_write / file_read 强制保护集成
# ============================================================

@pytest.mark.asyncio
async def test_terminal_blocks_del_windows_even_with_full_permission(isolated_env):
    _enable_terminal(isolated_env)
    res = await terminal_execute("del C:\\Windows\\System32\\drivers\\test.sys", actor="agent")
    assert res["success"] is False
    assert res.get("blocked") is True


@pytest.mark.asyncio
async def test_terminal_blocks_copy_into_windows(isolated_env):
    _enable_terminal(isolated_env)
    res = await terminal_execute("copy C:\\tmp\\virus.dll C:\\Windows\\System32\\virus.dll", actor="user")
    assert res["success"] is False
    assert res.get("blocked") is True
    assert "系统保护" in res.get("error", "") or "受保护系统目录" in res.get("stderr", "")


@pytest.mark.asyncio
async def test_terminal_blocks_env_read(isolated_env):
    _enable_terminal(isolated_env)
    res = await terminal_execute("type G:\\repo\\.env", actor="user")
    assert res["success"] is False
    assert res.get("blocked") is True


@pytest.mark.asyncio
async def test_file_write_rejects_sensitive_env_in_workspace():
    # 工作区内的 .env 命中凭据保护（路径在工作区内、但凭据文件不可写）
    res = await file_write(path=".env", content="SECRET=1")
    assert res["success"] is False
    assert "凭据" in res["error"] or "敏感文件" in res["error"]


@pytest.mark.asyncio
async def test_file_write_rejects_windows_system_target():
    res = await file_write(path="C:\\Windows\\Temp\\evil.txt", content="x")
    assert res["success"] is False


@pytest.mark.asyncio
async def test_file_read_rejects_env_even_in_workspace():
    res = await file_read(path=".env")
    assert res["success"] is False
    assert "凭据" in res["error"] or "敏感文件" in res["error"]


@pytest.mark.asyncio
async def test_file_read_rejects_ssh_private_key():
    res = await file_read(path="C:/Users/x/.ssh/id_rsa")
    assert res["success"] is False


# ============================================================
# 4. auto 档门禁（对标 acceptEdits）
# ============================================================

def _make_registry(**tools):
    """构造带 _registry 字典的最小注册表桩。tools: name -> metadata dict"""
    return SimpleNamespace(_registry=dict(tools))


def _write_policy(db_path, policy: dict):
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps(policy),)
        )


class _Ctx:
    """最小 ToolContext 桩（非沙箱、无 ticket、无 allowed_tools）"""
    session_type = None
    novel_id = None
    allowed_tools = None
    approval_ticket = None


def test_auto_mode_allows_workspace_write_blocking(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "auto", "allow_terminal": False})
    registry = _make_registry(file_write={"permission_level": "WRITE"})
    result = authorize_tool("file_write", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.EXECUTE
    assert result.reason == "auto_mode_workspace_write"


def test_auto_mode_allows_workspace_write_stream(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "auto", "allow_terminal": False})
    registry = _make_registry(file_write={"permission_level": "WRITE"})
    result = authorize_tool("file_write", _Ctx(), channel=Channel.STREAM, registry=registry)
    assert result.action == AuthAction.EXECUTE
    assert result.reason == "auto_mode_workspace_write"


def test_auto_mode_still_denies_terminal_when_disabled(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "auto", "allow_terminal": False})
    registry = _make_registry(terminal={"permission_level": "SYSTEM"})
    result = authorize_tool("terminal", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.DENY
    assert result.reason == "policy_terminal_disabled"


def test_auto_mode_does_not_affect_delete_blocking(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "auto", "allow_terminal": False})
    registry = _make_registry(**{"character.delete": {"permission_level": "DELETE"}})
    result = authorize_tool("character.delete", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.DENY


def test_always_ask_mode_still_confirms_write(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "always_ask", "allow_terminal": False})
    registry = _make_registry(file_write={"permission_level": "WRITE"})
    result = authorize_tool("file_write", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.CONFIRM_TRUST_DIALOG


# ============================================================
# 5. capability 门禁（computer_use / browser_control / app_launch）
# ============================================================

def test_capability_disabled_denies_tool(isolated_env):
    _write_policy(isolated_env, {"mutation_gate_mode": "auto", "allow_terminal": True, "capabilities": {}})
    registry = _make_registry(**{"computer.click": {"permission_level": "SYSTEM", "capability": "computer_use"}})
    result = authorize_tool("computer.click", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.DENY
    assert result.reason == "capability_disabled"


def test_capability_enabled_still_requires_confirmation(isolated_env):
    # 对标主流 Agent：能力开启后仍逐次人工确认，完全权限（bypass 语义）也不豁免
    _write_policy(isolated_env, {
        "mutation_gate_mode": "auto",
        "allow_terminal": True,
        "capabilities": {"computer_use": True},
    })
    registry = _make_registry(**{"computer.click": {"permission_level": "SYSTEM", "capability": "computer_use"}})
    result = authorize_tool("computer.click", _Ctx(), channel=Channel.BLOCKING, registry=registry)
    assert result.action == AuthAction.CONFIRM_TRUST_DIALOG
    assert result.reason == "capability_needs_confirmation"

    result_stream = authorize_tool("computer.click", _Ctx(), channel=Channel.STREAM, registry=registry)
    assert result_stream.action == AuthAction.CONFIRM_SSE
