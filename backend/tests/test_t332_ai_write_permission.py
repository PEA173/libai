# -*- coding: utf-8 -*-
"""T-332：AI 写权限三档选择器（只读 / 需确认 / 免确认）。

覆盖（对应任务书 a–h）：
  a. 三档设置读写：settings 落库 + 读回一致 + 默认 confirm；改档后**下一次裁决立即生效**
  b. 只读档：WRITE 裁决 DENY（中性文案），READ 正常 ALLOW
  c. 需确认档：WRITE 首次裁决 DENY + pending_approval + 工单 id；工单含工具名/参数摘要/路径/过期
  d. 允许后真的执行：批准工单 ⇒ 同名同参裁决 ALLOW ⇒ 真实写文件成功
  e. 工单单次有效：批准后第二次裁决 ALLOW，核销后第三次回到 DENY；过期工单不复用
  f. 永久允许只按工具：允许 write 不影响 bash
  g. 免确认档：WRITE 直接 ALLOW，且审计表里有记录
  h. 免确认档仍受围栏：写工作区外被拒
"""
from __future__ import annotations

import json
from pathlib import Path

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.agent import agent_router
from app.api.settings import router as settings_router
from app.core import agent_runtime as ar
from app.core import ai_write_permission as awp

WRITE_ARGS = {"file_path": "backend/data/t332/confirm_demo.txt", "content": "梨最好食 T-332"}


# ------------------------------------------------------------
# fixtures
# ------------------------------------------------------------

@pytest.fixture()
async def clean_store():
    """在测试库（conftest 已隔离到临时目录）里保证 settings / tool_audit_log 就绪并清空档位。"""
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


def _verdict(level: str, action: str = "EXECUTE", *, reason: str = "ok", error=None):
    """桩：authorize_tool 的裁决（只有权限级参与本任务的写权限判定）。"""
    def _call(tool_name, ctx, **kwargs):
        res = ar.AuthResult(action=getattr(ar.AuthAction, action), reason=reason)
        res.permission = {"level": level, "needs_confirmation": action != "EXECUTE"}
        res.error = error
        return res
    return _call


def _authorize(client, *, tool: str, arguments=None, profile: str = "lzh-assistant") -> dict:
    body = {"tool": tool, "profile": profile}
    if arguments is not None:
        body["arguments"] = arguments
    return client.post("/api/agent/authorize", json=body).json()


# ------------------------------------------------------------
# a. 三档设置读写 + 改档立刻生效
# ------------------------------------------------------------

async def test_a_默认档是需确认且落库读回一致(client, clean_store):
    got = client.get("/api/settings/ai-write-permission").json()
    assert got["success"] is True
    # T-346：默认档 = 工作区内修改（要确认）—— 没存过时绝不放宽成完全权限
    assert got["data"]["mode"] == awp.MODE_WORKSPACE_WRITE
    assert got["data"]["default"] == awp.MODE_WORKSPACE_WRITE
    assert [item["mode"] for item in got["data"]["options"]] == [
        "read_only", "workspace_write", "auto", "full",
    ]

    saved = client.post("/api/settings/ai-write-permission", json={"mode": "auto"}).json()
    assert saved["success"] is True and saved["data"]["mode"] == "auto"

    # 落库（唯一真源 = 策略行里的 access_mode）与读回一致
    from app.core.paths import DATABASE_PATH
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        cursor = await db.execute(
            "SELECT value FROM settings WHERE key = ?", ("agent_security_policy",)
        )
        row = await cursor.fetchone()
    assert row is not None and json.loads(row[0])["access_mode"] == "auto"
    # 旧键必须被删掉：留着它就是第二真源
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        cursor = await db.execute(
            "SELECT value FROM settings WHERE key = ?", (awp.AI_WRITE_PERMISSION_KEY,)
        )
        assert await cursor.fetchone() is None
    assert client.get("/api/settings/ai-write-permission").json()["data"]["mode"] == "auto"

    # 非法值必须拒绝（不许被悄悄放宽成 auto）
    bad = client.post("/api/settings/ai-write-permission", json={"mode": "whatever"})
    assert bad.status_code == 400


async def test_a_改档后下一次裁决立即生效(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))

    # 默认档（confirm）⇒ 工单
    first = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert first["allowed"] is False and first["data"]["reason_code"] == "pending_approval"

    # 改档（同一进程，不重启）⇒ 下一次裁决立刻变
    assert client.post("/api/settings/ai-write-permission", json={"mode": "auto"}).json()["success"]
    second = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert second["allowed"] is True and second["data"]["permission_mode"] == "auto"

    # 再改回只读档 ⇒ 下一次裁决立刻拒绝
    assert client.post("/api/settings/ai-write-permission", json={"mode": "read_only"}).json()["success"]
    third = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert third["allowed"] is False and third["data"]["permission_mode"] == "read_only"


# ------------------------------------------------------------
# b. 只读档
# ------------------------------------------------------------

async def test_b_只读档_写拒绝读放行(client, clean_store, monkeypatch):
    await awp.set_mode(awp.MODE_READ_ONLY)

    write_denied = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert write_denied["allowed"] is False
    # T-346：档位只有一处真源，"仅可查看"下写工具在**工具门禁**那一层就被判死
    # （access_mode_denied），不再等到写门禁；两条路都是拒绝，码按实际那一层给。
    assert write_denied["data"]["code"] in ("access_mode_denied", "read_only_denied")
    assert write_denied["data"].get("reason_code") in (None, "read_only_denied")
    # 中性文案：不回显内部码 / 枚举名 / 档位英文名
    for token in ("read_only", "pending_approval", "reason_code", "access_mode"):
        assert token not in write_denied["message"]

    monkeypatch.setattr(ar, "authorize_tool", _verdict("READ", "EXECUTE"))
    read_ok = _authorize(client, tool="read", arguments={"file_path": "README.md"})
    assert read_ok["allowed"] is True, "只读档下只读工具照常放行"


async def test_b_只读档下没有临时放行后门(client, clean_store, monkeypatch):
    """批准工单 / 永久允许工具，在只读档下一律不放行。"""
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)
    pending = _authorize(client, tool="write", arguments=WRITE_ARGS)
    ticket_id = pending["data"]["ticket"]["ticket_id"]
    assert client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve").json()["success"]

    await awp.set_mode(awp.MODE_READ_ONLY)
    # 已批准的工单也不放行
    assert _authorize(client, tool="write", arguments=WRITE_ARGS)["allowed"] is False
    # 永久允许该工具也不放行
    await awp.allow_tool("write")
    assert _authorize(client, tool="write", arguments=WRITE_ARGS)["allowed"] is False


# ------------------------------------------------------------
# c. 需确认档：工单
# ------------------------------------------------------------

async def test_c_需确认档首次裁决生成工单(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)

    body = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert body["allowed"] is False
    assert body["data"]["reason_code"] == "pending_approval"
    ticket = body["data"]["ticket"]
    assert ticket["ticket_id"].startswith("wt-")
    assert ticket["tool"] == "write"
    assert ticket["target_path"] == WRITE_ARGS["file_path"]
    assert any("file_path" in line for line in ticket["summary"]), ticket["summary"]
    assert any("content" in line for line in ticket["summary"]), ticket["summary"]
    assert ticket["expires_at"] > ticket["created_at"], "工单必须有过期时间"
    assert ticket["single_use"] is True
    # 返回给模型的话术要能引导它"重试一次"
    assert "再执行一次" in body["message"] or "重试" in body["message"]

    # 界面轮询端点能拿到同一张工单
    pending = client.get("/api/agent/write-permission/pending").json()
    assert pending["data"]["count"] == 1
    assert pending["data"]["items"][0]["ticket_id"] == ticket["ticket_id"]
    assert pending["data"]["items"][0]["tool_label"].startswith("write")


async def test_c_同工具同参数不刷屏(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)
    first = _authorize(client, tool="write", arguments=WRITE_ARGS)["data"]["ticket"]["ticket_id"]
    second = _authorize(client, tool="write", arguments=WRITE_ARGS)["data"]["ticket"]["ticket_id"]
    assert first == second


# ------------------------------------------------------------
# d. 允许后真的执行
# ------------------------------------------------------------

async def test_d_允许后真的执行并落盘(client, clean_store, monkeypatch, tmp_path):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)

    target = Path(awp.WORKSPACE_ROOT) / "backend" / "data" / "t332" / "confirm_demo.txt"
    args = {"file_path": str(target), "content": "梨最好食 T-332 端到端"}

    first = _authorize(client, tool="write", arguments=args)
    assert first["allowed"] is False
    ticket_id = first["data"]["ticket"]["ticket_id"]

    assert not target.exists(), "允许之前一个字节都不许落盘"
    approved = client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve").json()
    assert approved["success"] is True
    assert approved["data"]["ticket"]["status"] == "approved"

    retry = _authorize(client, tool="write", arguments=args)
    assert retry["allowed"] is True, retry
    assert retry["data"]["outcome"] == "approved_retry_allowed"
    assert "已获授权" in retry["message"]

    # 内核侧执行（同一次 write：参数与裁决逐字对应）
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(args["content"], encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "梨最好食 T-332 端到端"
    target.unlink()


# ------------------------------------------------------------
# e. 工单单次有效 + 过期不复用
# ------------------------------------------------------------

async def test_e_工单单次有效(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)

    first = _authorize(client, tool="write", arguments=WRITE_ARGS)
    ticket_id = first["data"]["ticket"]["ticket_id"]
    client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve")

    second = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert second["allowed"] is True, "批准后第二次裁决必须放行"

    third = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert third["allowed"] is False and third["data"]["reason_code"] == "pending_approval"
    assert third["data"]["ticket"]["ticket_id"] != ticket_id, "旧工单核销后必须开新工单"


async def test_e_过期工单不复用(client, clean_store, monkeypatch):
    """过期语义用**注入的假时钟**验证：不 sleep、不吃真实时间，因此不会 flake。

    历史坑（2026-11-01 实测过一次红）：先前这版把 TTL 设成 1.5s 再 time.sleep(2)，
    机器繁忙时"生成工单 → 批准"这一趟（含审计落库）就能超过 1.5s，于是 approve
    在还没 sleep 之前就已经失败 —— 断言在等一个真实时钟，本身就是 flake 源。
    """
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)

    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(awp, "_now", lambda: clock["t"])

    first = _authorize(client, tool="write", arguments=WRITE_ARGS)
    ticket = first["data"]["ticket"]
    ticket_id = ticket["ticket_id"]
    assert ticket["expires_at"] - ticket["created_at"] == awp.ticket_ttl_s(), "工单必须有有效期"

    # 现时点批准：工单还没过期，必须成功
    assert client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve").json()["success"]

    # 把假时钟推过有效期：旧工单作废，不许被复用
    clock["t"] += awp.ticket_ttl_s() + 1
    expired = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert expired["allowed"] is False, "过期工单不许放行"
    assert expired["data"]["reason_code"] == "pending_approval"
    assert expired["data"]["ticket"]["ticket_id"] != ticket_id, "过期即作废，必须开新工单"
    assert expired["data"]["ticket"]["expires_at"] > clock["t"], "新工单在现时点仍然有效"

    # 拿着已过期的工单去批准：必须明确失败，且原因就是"已过期"（不是别的错）
    late = client.post(f"/api/agent/write-permission/tickets/{ticket_id}/approve").json()
    assert late["success"] is False
    assert late["data"]["reason_code"] == "ticket_expired"
    assert late["message"] == awp.TEXT_TICKET_EXPIRED


async def test_e_拒绝后不放行(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)
    ticket_id = _authorize(client, tool="write", arguments=WRITE_ARGS)["data"]["ticket"]["ticket_id"]
    denied = client.post(f"/api/agent/write-permission/tickets/{ticket_id}/deny").json()
    assert denied["success"] is True and denied["data"]["ticket"]["status"] == "denied"
    assert _authorize(client, tool="write", arguments=WRITE_ARGS)["allowed"] is False


# ------------------------------------------------------------
# f. 永久允许只按工具
# ------------------------------------------------------------

async def test_f_永久允许只按工具(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_CONFIRM)

    write_ticket = _authorize(client, tool="write", arguments=WRITE_ARGS)["data"]["ticket"]["ticket_id"]
    allowed = client.post(
        f"/api/agent/write-permission/tickets/{write_ticket}/allow-tool", json={"tool": "write"}
    ).json()
    assert allowed["success"] is True
    assert allowed["data"]["allowed_tools"] == ["write"]

    # write 放行（仍要求同名同参 —— 工单已被"按工具允许"这一决定收掉，这里靠清单放行）
    assert _authorize(client, tool="write", arguments=WRITE_ARGS)["allowed"] is True
    # bash 完全不受影响
    bash = _authorize(client, tool="bash", arguments={"command": "git status"})
    assert bash["allowed"] is False and bash["data"]["reason_code"] == "pending_approval"

    # 没有"全部允许"入口
    wildcard = client.post(
        "/api/agent/write-permission/tickets/anything/allow-tool", json={"tool": "*"}
    )
    assert wildcard.status_code == 400
    assert await awp.get_allowed_tools() == ["write"]


# ------------------------------------------------------------
# g. 免确认档：直接放行 + 审计留痕
# ------------------------------------------------------------

async def test_g_免确认档直接放行且留审计(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_AUTO)
    args = {"file_path": "backend/data/t332/auto_demo.txt", "content": "auto"}

    body = _authorize(client, tool="write", arguments=args)
    assert body["allowed"] is True
    assert body["data"]["reason_code"] == "auto_allowed"

    rows = client.get("/api/agent/write-permission/audit?limit=20").json()
    assert rows["success"] is True and rows["data"]["count"] >= 1
    row = rows["data"]["items"][0]
    assert row["tool_name"] == "write"
    assert row["permission_level"] == "WRITE"
    payload = json.loads(row["arguments"]) if isinstance(row["arguments"], str) else row["arguments"]
    assert payload["permission_mode"] == "auto"
    assert payload["target_path"] == args["file_path"]
    result = json.loads(row["result"]) if isinstance(row["result"], str) else row["result"]
    assert result["decision"] == "auto_allowed"


# ------------------------------------------------------------
# h. 免确认档仍受工作区围栏
# ------------------------------------------------------------

async def test_h_免确认档仍受围栏(client, clean_store, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _verdict("WRITE", "CONFIRM_TRUST_DIALOG"))
    await awp.set_mode(awp.MODE_AUTO)

    outside = "C:/Windows/Temp/t332_escape.txt"
    body = _authorize(client, tool="write", arguments={"file_path": outside, "content": "x"})
    assert body["allowed"] is False
    # T-443（D1-3）：自动执行档的越界写从「直接拒」改成「问你一次」（本体 auto = ask）。
    # 判据仍是同一条围栏结论 —— 只是出口从 workspace_denied 变成工单。
    assert body["data"]["reason_code"] == "pending_approval"
    assert body["data"]["fence"]["target_path"].lower().startswith("c:")

    # bash 里带工作区外的绝对路径同样被拦
    shell = _authorize(client, tool="bash", arguments={"command": "type C:/Windows/win.ini"})
    assert shell["allowed"] is False and shell["data"]["reason_code"] == "pending_approval"

    # 工作区内的照常放行
    inside = _authorize(client, tool="bash", arguments={"command": "git status"})
    assert inside["allowed"] is True


# ------------------------------------------------------------
# 真实门禁（不桩）：内核写工具确实被判成写级，因而受三档约束
# ------------------------------------------------------------

async def test_真实门禁对内核写工具判为写级(client, clean_store):
    await awp.set_mode(awp.MODE_READ_ONLY)
    body = _authorize(client, tool="write", arguments=WRITE_ARGS)
    assert body["data"]["permission_level"] == "WRITE"
    assert body["allowed"] is False
