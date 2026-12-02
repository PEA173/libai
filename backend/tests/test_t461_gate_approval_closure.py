# -*- coding: utf-8 -*-
"""T-461：门禁确认闭环（相对路径不误判 + pending_approval 等裁决 + 拒绝/等待的话能读懂）。

覆盖任务书 ①②③：
  ① 相对路径以**内核工作区根**（LZH_DSH_WORKSPACE）为基准解析 —— 工作区内直接放行，
     且能证明"按后端进程 cwd 解析"（旧行为）会落到工作区外；
  ② pending_approval 带工单号 + 等待预算；批准 ⇒ 等待通道当场放行并核销（单次有效）；
     拒绝 ⇒ 不放行且理由传到模型那一侧；超时 ⇒ 不承诺界面上没有的按钮；
  ③ 三类话术都包含"哪一步 / 为什么 / 下一步做什么"，且不含内部码与端点名。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.agent import agent_router
from app.api.settings import router as settings_router
from app.core import ai_write_permission as awp

# 内部码 / 端点名 / 枚举名一律不许出现在给人看（也给模型看）的 message 里
FORBIDDEN_IN_COPY = (
    "pending_approval", "reason_code", "access_mode", "workspace_denied",
    "LZH_", "/api/", "workspace_write", "auto_allowed",
)


@pytest.fixture()
async def clean_store():
    from app.core.paths import DATABASE_PATH

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                category TEXT DEFAULT 'general',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tool_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                novel_id INTEGER,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                error TEXT,
                success INTEGER DEFAULT 1,
                duration_ms REAL DEFAULT 0,
                permission_level TEXT DEFAULT 'READ',
                created_at TEXT NOT NULL
            )
        """)
        await db.execute(
            "DELETE FROM settings WHERE key LIKE 'ai_write_permission%' "
            "OR key LIKE 'agent_security_policy%'"
        )
        await db.commit()
    awp.write_tickets.clear()
    yield
    awp.write_tickets.clear()
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute(
            "DELETE FROM settings WHERE key LIKE 'ai_write_permission%' "
            "OR key LIKE 'agent_security_policy%'"
        )
        await db.commit()


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(agent_router, prefix="/api")
    mini.include_router(settings_router)
    return TestClient(mini)


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    """一个隔离的"内核工作区根"：LZH_DSH_WORKSPACE 指它，策略工作区也指它。"""
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(awp.KERNEL_WORKSPACE_ENV, str(root))
    monkeypatch.setattr(awp, "effective_workspace_root", _async_return(str(root)))
    return root


def _async_return(value):
    async def _call(*_args, **_kwargs):
        return value
    return _call


def _verdict(level: str = "WRITE", action: str = "EXECUTE"):
    def _call(tool_name, ctx, **kwargs):
        from app.core import agent_runtime as ar

        res = ar.AuthResult(action=getattr(ar.AuthAction, action), reason="ok")
        res.permission = {"level": level, "needs_confirmation": action != "EXECUTE"}
        res.error = None
        return res
    return _call


def _authorize(client, *, tool: str, arguments=None) -> dict:
    body = {"tool": tool, "profile": "lzh-assistant"}
    if arguments is not None:
        body["arguments"] = arguments
    return client.post("/api/agent/authorize", json=body).json()


def _await_decision(client, ticket_id: str, timeout_ms: int = 500) -> dict:
    return client.post("/api/agent/authorize/await", json={
        "source": "kernel", "tool": "write", "ticket_id": ticket_id, "timeout_ms": timeout_ms,
    }).json()


# ------------------------------------------------------------
# ① 相对路径：以内核工作区根为基准，不按后端进程 cwd
# ------------------------------------------------------------

async def test_相对路径以内核工作区根解析_工作区内直接放行(client, clean_store, ws, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    await awp.set_mode(awp.MODE_AUTO)

    # 基准 = LZH_DSH_WORKSPACE（内核 spawn cwd），不是本进程 cwd
    assert Path(awp.kernel_workspace_root()).resolve() == ws.resolve()
    assert Path(awp.resolve_base_dir(str(ws))).resolve() == ws.resolve()
    # 旧行为（按后端进程 cwd 解析）会落到工作区外 —— 这正是不该再发生的那次误判
    old_style = (Path.cwd() / "wechat_group_mcp.py").resolve()
    assert ws.resolve() not in old_style.parents, "用例前提：进程 cwd 不在隔离工作区内"

    body = _authorize(client, tool="write", arguments={"file_path": "wechat_group_mcp.py"})
    assert body["allowed"] is True
    assert body["data"]["reason_code"] == "auto_allowed"


async def test_相对路径用_点_点逃逸仍然判越界(ws):
    fenced = awp.fence_denial("write", {"file_path": "../../evil.py"}, str(ws))
    assert fenced is not None and fenced["code"] == "workspace_denied"
    # 报出来的落点是**解析后**的绝对路径（判决可复核），不是原样的相对串
    assert Path(fenced["data"]["target_path"]).is_absolute()
    assert fenced["data"]["base_dir"] == str(ws)


async def test_围栏根比内核根更窄时基准退回围栏根(tmp_path, monkeypatch):
    """用户把工作区收窄成子目录：相对路径不能因为"一律越界"而全废掉。"""
    narrow = tmp_path / "narrow"
    narrow.mkdir()
    monkeypatch.setenv(awp.KERNEL_WORKSPACE_ENV, str(tmp_path))
    assert Path(awp.resolve_base_dir(str(narrow))).resolve() == narrow.resolve()


# ------------------------------------------------------------
# ② pending_approval：带工单号与等待预算；批准/拒绝/超时三态
# ------------------------------------------------------------

async def test_越界写回工单号与等待预算(client, clean_store, ws, tmp_path, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    await awp.set_mode(awp.MODE_AUTO)
    outside = tmp_path / "outside" / "x.py"
    outside.parent.mkdir(parents=True, exist_ok=True)

    body = _authorize(client, tool="write", arguments={"file_path": str(outside), "content": "x"})
    assert body["allowed"] is False
    assert body["verdict"] == awp.CODE_PENDING_APPROVAL
    assert body["ticket_id"].startswith("wt-")
    assert body["await_ms"] == awp.approval_wait_ms() > 0
    # 话术：哪一步 / 为什么 / 下一步（带工单号，不承诺界面上没有的东西）
    assert body["ticket_id"] in body["message"]
    assert "工作区之外" in body["message"]
    for token in FORBIDDEN_IN_COPY:
        assert token not in body["message"]


async def test_批准后等待通道当场放行并核销(client, clean_store, ws, tmp_path, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    await awp.set_mode(awp.MODE_AUTO)
    outside = tmp_path / "outside" / "y.py"
    outside.parent.mkdir(parents=True, exist_ok=True)

    pending = _authorize(client, tool="write", arguments={"file_path": str(outside)})
    ticket_id = pending["ticket_id"]

    result: dict = {}

    def _wait():
        result["verdict"] = _await_decision(client, ticket_id, timeout_ms=5000)

    thread = threading.Thread(target=_wait)
    thread.start()
    time.sleep(0.4)
    approved = client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve", json={}).json()
    assert approved["success"] is True
    thread.join(timeout=15)
    assert result["verdict"]["allowed"] is True
    assert result["verdict"]["verdict"] == "approved"
    # 单次有效：同一张工单不会再放行第二次
    again = _await_decision(client, ticket_id)
    assert again["allowed"] is False and again["verdict"] == "ticket_gone"


async def test_拒绝把理由带回模型侧且不重试(client, clean_store, ws, tmp_path, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    await awp.set_mode(awp.MODE_AUTO)
    outside = tmp_path / "outside" / "z.py"
    outside.parent.mkdir(parents=True, exist_ok=True)

    pending = _authorize(client, tool="write", arguments={"file_path": str(outside)})
    ticket_id = pending["ticket_id"]
    client.post(f"/api/agent/write-permission/tickets/{ticket_id}/deny",
                json={"reason": "这个脚本先别写"})

    denied = _await_decision(client, ticket_id)
    assert denied["allowed"] is False and denied["verdict"] == "denied"
    assert "这个脚本先别写" in denied["message"]
    assert "不要重复同一次写入" in denied["message"]
    for token in FORBIDDEN_IN_COPY:
        assert token not in denied["message"]


async def test_等到超时不承诺界面上的按钮(client, clean_store, ws, tmp_path, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    monkeypatch.setenv(awp.APPROVAL_WAIT_ENV, "300")
    await awp.set_mode(awp.MODE_AUTO)
    outside = tmp_path / "outside" / "t.py"
    outside.parent.mkdir(parents=True, exist_ok=True)

    pending = _authorize(client, tool="write", arguments={"file_path": str(outside)})
    out = _await_decision(client, pending["ticket_id"], timeout_ms=300)
    assert out["allowed"] is False and out["verdict"] == "approval_timeout"
    assert "还没有收到你的决定" in out["message"]
    # 工单仍在等你（没有因为超时被核销成"已用"）
    status, _ticket = awp.write_tickets.poll(pending["ticket_id"])
    assert status == awp.STATUS_PENDING


# ------------------------------------------------------------
# ③ 拒绝/等待之外：硬拒绝也要说清为什么
# ------------------------------------------------------------

async def test_越界硬拒绝的话术说清落点与出路(client, clean_store, ws, tmp_path, monkeypatch):
    from app.core import agent_runtime as ar

    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "EXECUTE"))
    await awp.set_mode(awp.MODE_WORKSPACE_WRITE)
    outside = tmp_path / "outside" / "hard.py"
    outside.parent.mkdir(parents=True, exist_ok=True)

    body = _authorize(client, tool="write", arguments={"file_path": str(outside)})
    assert body["allowed"] is False
    assert body["data"]["reason_code"] == "workspace_denied"
    assert "工作区之外" in body["message"]
    assert "工作区内" in body["message"]
    for token in FORBIDDEN_IN_COPY:
        assert token not in body["message"]


# ------------------------------------------------------------
# 内核侧：等待通道真的在补丁里（checkout 产物与补丁同源）
# ------------------------------------------------------------

def test_内核补丁带确认等待通道():
    root = Path(__file__).resolve().parents[2] / "dsh" / "patches"
    patch = (root / "P-05-kernel-tool-gate.patch").read_text(encoding="utf-8")
    assert "lzhAwaitApproval" in patch
    assert "LZH_AWAIT_SUFFIX" in patch
    assert "LZH_APPROVAL_WAIT_MS" in patch
    # 等待通道的预算与梨侧下发字段对得上（await_ms / ticket_id）
    assert "await_ms" in patch and "ticket_id" in patch
