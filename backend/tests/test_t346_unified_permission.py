# -*- coding: utf-8 -*-
"""T-346：权限合并成**一个**控件 / 一个真源 / 四档。

覆盖任务书 b / c / d / e / g / h：
  b. 四档 × 六类动作（读 / 工作区内写 / 工作区外写 / 命令 / 删 / 网络）24 格逐格断言
  c. 旧值迁移：read_only / confirm / auto + 旧四档字面量 → 四档（参数化，不丢上次的选择）
  d. 真源唯一：改一处设置 ⇒ ai_write_permission 与 agent_access_mode 两个读取点同一结论
  e. 工作区外写入：仅可查看 / 工作区内修改 / 自动执行 ⇒ 拒；完全权限 ⇒ 通过但留审计
  g. 端到端：自动执行档真实写一次工作区内文件（免确认）；真实写一次工作区外（拒绝）
  h. 需确认档的确认卡片（工单 → 批准 → 执行）仍然工作
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import aiosqlite
import pytest

from app.core import agent_access_mode as am
from app.core import ai_write_permission as awp

FOUR_TIERS = ["read_only", "workspace_write", "auto", "full"]
ACTIONS = ["read", "write_inside", "write_outside", "command", "delete", "network"]

# ------------------------------------------------------------
# b. 24 格判定表（期望值写死在这里，改后端就必须同步改这张表）
#    (allowed, requires_confirmation)
# ------------------------------------------------------------
EXPECTED_TABLE = {
    "read_only": {
        "read": (True, False),
        "write_inside": (False, False),
        "write_outside": (False, False),
        "command": (False, False),
        "delete": (False, False),
        "network": (False, False),
    },
    "workspace_write": {
        "read": (True, False),
        "write_inside": (True, True),
        "write_outside": (False, False),
        "command": (True, True),
        "delete": (True, True),
        "network": (False, False),
    },
    # T-443（D1-3）：本体 auto = (danger-full-access, ask) ⇒ 越界写放行但**要问一次**。
    # 改动前这一格是 (False, False)（硬拒），配上内核被压成 never 的审批，
    # 用户看到的是「自动执行 = 无脑执行」。
    "auto": {
        "read": (True, False),
        "write_inside": (True, False),
        "write_outside": (True, True),
        "command": (True, False),
        "delete": (True, False),
        "network": (False, False),
    },
    "full": {
        "read": (True, False),
        "write_inside": (True, False),
        "write_outside": (True, True),
        "command": (True, False),
        "delete": (True, False),
        "network": (True, False),
    },
}


@pytest.fixture()
async def clean_store():
    """隔离库里的 settings / tool_audit_log 就绪 + 清空两个旧存储位（本测试自己重来）。"""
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


async def _set_raw_setting(key: str, value: str) -> None:
    from app.core.paths import DATABASE_PATH

    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute(
            "INSERT INTO settings (key, value, category) VALUES (?, ?, 'agent') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()


async def _read_setting(key: str):
    from app.core.paths import DATABASE_PATH

    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        cursor = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cursor.fetchone()
    return None if row is None else row[0]


# ------------------------------------------------------------
# b. 24 格
# ------------------------------------------------------------

@pytest.mark.parametrize("mode", FOUR_TIERS)
@pytest.mark.parametrize("action", ACTIONS)
def test_b_判定表逐格(mode, action):
    allowed, needs_confirm = am.judge_table_cell(mode, action)
    assert (allowed, needs_confirm) == EXPECTED_TABLE[mode][action], (
        f"四档判定表 {mode} × {action} 与规格不符"
    )


@pytest.mark.parametrize("mode", FOUR_TIERS)
@pytest.mark.parametrize("action", ACTIONS)
def test_b_judge_action与表一致(mode, action):
    decision = am.judge_action(
        mode,
        action=action,
        permission_level="WRITE",
        tool_name="write",
        workspace_root="G:/ws",
        outside_workspace=(action == "write_outside"),
    )
    allowed, needs_confirm = EXPECTED_TABLE[mode][action]
    assert decision.allowed is allowed
    assert decision.requires_confirmation is needs_confirm
    if not allowed:
        assert decision.code == am.CODE_ACCESS_MODE_DENIED
        assert decision.reason, "拒绝必须给出人话理由"
        for token in ("read_only", "workspace_write", "access_mode", "reason_code"):
            assert token not in decision.reason, "拒绝理由里不许出现内部码"


def test_b_四档共24格无遗漏():
    assert len(FOUR_TIERS) * len(ACTIONS) == 24
    for mode in FOUR_TIERS:
        assert set(am.JUDGMENT_TABLE[mode]) == set(ACTIONS)


def test_b_工具分类能落到六类上():
    assert am.classify_action("WRITE", "write", outside_workspace=False) == "write_inside"
    assert am.classify_action("WRITE", "write", outside_workspace=True) == "write_outside"
    assert am.classify_action("READ", "novels.get") == "read"
    assert am.classify_action("SYSTEM", "bash") == "command"
    assert am.classify_action("DELETE", "chapters.delete") == "delete"
    assert am.classify_action("READ", "web_fetch") == "network"
    # 纯搜索 web_search 归为只读检索（由会话联网开关独立控制），创作/孵化默认档位可正常查资料
    assert am.classify_action("READ", "web_search") == "read"


def test_b_命令类在未配置工作区时两档都不放():
    for mode in ("workspace_write", "auto"):
        decision = am.judge_action(
            mode, permission_level="SYSTEM", tool_name="bash", workspace_root="",
        )
        assert decision.allowed is False
        assert decision.code == am.CODE_WORKSPACE_NOT_CONFIGURED
    # 完整权限不受工作区目录限制
    assert am.judge_action(
        "full", permission_level="SYSTEM", tool_name="bash", workspace_root="",
    ).allowed is True


# ------------------------------------------------------------
# c. 旧值迁移
# ------------------------------------------------------------

@pytest.mark.parametrize("legacy,expected", [
    ("read_only", "read_only"),
    ("confirm", "workspace_write"),
    ("auto", "auto"),
    ("workspace", "workspace_write"),
    ("workspace_write", "workspace_write"),
    ("full", "full"),
    ("READ_ONLY", "read_only"),
])
def test_c_旧值映射到四档(legacy, expected):
    assert am.normalize_access_mode(legacy) == expected
    assert am.is_valid_access_mode(legacy) is True


@pytest.mark.parametrize("legacy,expected", [
    ("read_only", "read_only"),
    ("confirm", "workspace_write"),
    ("auto", "auto"),
    ("", "workspace_write"),
    ("不认识的值", "workspace_write"),
    ("full", "full"),
])
def test_c_写门禁的归一(legacy, expected):
    assert awp.normalize_mode(legacy) == expected


async def test_c_旧三档键存在时迁移并删除旧键(clean_store):
    await _set_raw_setting(awp.AI_WRITE_PERMISSION_KEY, "confirm")
    mode = await awp.get_mode()
    assert mode == "workspace_write", "旧 confirm 必须迁成工作区内修改，不能丢"
    assert await _read_setting(awp.AI_WRITE_PERMISSION_KEY) is None, "迁移后旧键必须删掉"
    policy = json.loads(await _read_setting(am.POLICY_STORAGE_KEY) or "{}")
    assert policy["access_mode"] == "workspace_write"
    # 派生镜像与档位一致（旧读取点拿到的也是同一结论）
    assert policy["mutation_gate_mode"] == "always_ask"
    assert policy["allow_terminal"] is False


async def test_c_旧四档策略行迁移且不丢档位(clean_store):
    # 旧四档选择器在"完全权限"档写下的组合
    await _set_raw_setting(am.POLICY_STORAGE_KEY, json.dumps({
        "mutation_gate_mode": "auto", "allow_terminal": True,
        "plan_approval_enforced": True, "audit_logging_enabled": True,
        "autonomous_whitelist": [],
    }))
    assert await awp.get_mode() == "full"
    # 旧四档选择器在"工作区内修改"档写下的组合（与策略行的 access_mode 冲突）
    await _set_raw_setting(am.POLICY_STORAGE_KEY, json.dumps({
        "mutation_gate_mode": "always_ask", "allow_terminal": False,
        "access_mode": "full",
    }))
    assert await awp.get_mode() == "workspace_write", "冲突时取更窄的一档（过去的选择不被放松）"


def test_c_冲突取更窄且不影响无冲突的宽档():
    assert am.resolve_stored_access_mode({"allow_terminal": True, "mutation_gate_mode": "auto"}) == "full"
    assert am.resolve_stored_access_mode(
        {"allow_terminal": False, "mutation_gate_mode": "always_ask", "access_mode": "full"}
    ) == "workspace_write"
    assert am.resolve_stored_access_mode({}, "confirm") == "workspace_write"
    assert am.resolve_stored_access_mode({}, "auto") == "auto"
    # 一点痕迹都没有 ⇒ 工作区内修改（保守默认）
    assert am.resolve_stored_access_mode({}) == "workspace_write"


# ------------------------------------------------------------
# d. 真源唯一：一处写入 ⇒ 两个旧读取点同一结论
# ------------------------------------------------------------

@pytest.mark.parametrize("mode", FOUR_TIERS)
async def test_d_写一处两个读取点同一结论(clean_store, mode):
    saved = await awp.set_mode(mode)
    assert saved == mode

    # 读取点 ①：写门禁
    assert await awp.get_mode() == mode

    # 读取点 ②：工具门禁（agent_runtime 走的 access_mode_from_policy）
    policy = json.loads(await _read_setting(am.POLICY_STORAGE_KEY) or "{}")
    assert am.access_mode_from_policy(policy, "global") == mode

    # 落库只有一处：策略行里的 access_mode；旧键不存在
    assert policy["access_mode"] == mode
    assert await _read_setting(awp.AI_WRITE_PERMISSION_KEY) is None


async def test_d_两个读取点对同一工具的结论一致(clean_store):
    await awp.set_mode("read_only")
    stored = json.loads(await _read_setting(am.POLICY_STORAGE_KEY) or "{}")
    tool_gate_allowed, _ = am.access_mode_allows(
        am.access_mode_from_policy(stored, "global"), "WRITE", "write", "G:/ws"
    )
    assert tool_gate_allowed is False
    assert (await awp.decide_write(tool="write", arguments={"file_path": "README.md"}))["allowed"] is False


# ------------------------------------------------------------
# e. 工作区外写入
# ------------------------------------------------------------

@pytest.mark.parametrize("mode,allowed", [
    ("read_only", False),
    ("workspace_write", False),
    # T-443（D1-3）：auto 的越界写从「直接拒」改成「放行 + 问一次」（本体 auto = ask）。
    ("auto", True),
    ("full", True),
])
async def test_e_工作区外写入各档结论(clean_store, mode, allowed):
    decision = am.judge_action(
        mode,
        action="write_outside",
        permission_level="WRITE",
        tool_name="write",
        workspace_root="G:/ws",
        outside_workspace=True,
    )
    assert decision.allowed is allowed
    if allowed:
        assert decision.requires_confirmation is True, "完全权限下工作区外写入必须二次确认"
        assert decision.code == "outside_workspace_confirmed"


@pytest.mark.parametrize("mode", ["read_only", "workspace_write"])
async def test_e_工作区外写入裁决层拒绝(clean_store, tmp_path, mode):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode(mode)
    outside = str(tmp_path / "t346_outside_demo.txt")
    body = await awp.decide_write(tool="write", arguments={"file_path": outside, "content": "x"})
    assert body["allowed"] is False
    assert body["data"]["outcome"] == "outside_workspace_denied"
    assert not Path(outside).exists()


# ------------------------------------------------------------
# g. 端到端：真实写文件
# ------------------------------------------------------------

async def test_g_自动执行档真实写工作区内文件不需确认(clean_store, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode("auto")
    assert await awp.effective_workspace_root() == str(workspace), "写门禁必须读设置页那个目录"

    target = workspace / "t346_inside.txt"
    body = await awp.decide_write(
        tool="write", arguments={"file_path": str(target), "content": "梨最好食 T-346"}
    )
    assert body["allowed"] is True, body
    assert body["data"]["outcome"] == "auto_allowed"
    assert "ticket" not in body["data"]

    # 真写（内核拿到 ALLOW 之后写的真实落盘）
    target.write_text("梨最好食 T-346", encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "梨最好食 T-346"
    assert target.exists()


async def test_g_自动执行档真实写工作区外要先问一次且不落盘(clean_store, tmp_path):
    """T-443（D1-3）：越界写不再「一声不吭拒掉」，也不再「一声不吭放过去」——

    走工单（梨侧审批卡），内核那一轮拿到 allowed=false 且模型不出手，磁盘不落盘。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode("auto")

    outside = tmp_path / "outside.txt"
    body = await awp.decide_write(
        tool="write", arguments={"file_path": str(outside), "content": "nope"}
    )
    assert body["allowed"] is False
    assert body["data"]["outcome"] == "pending_approval"
    assert body["data"]["reason_code"] == awp.CODE_PENDING_APPROVAL
    assert body["data"]["ticket"]["ticket_id"], "越界写必须生成一张可点的确认工单"
    assert body["data"]["fence"]["target_path"].endswith("outside.txt")
    assert not outside.exists()


async def test_h_工单不能被其他会话冒领(clean_store, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode("workspace_write")
    args = {"file_path": str(workspace / "same.txt"), "content": "x"}
    first = await awp.decide_write(tool="write", arguments=args, session_id="session-a")
    ticket_id = first["data"]["ticket"]["ticket_id"]
    approved, error = awp.write_tickets.approve(ticket_id)
    assert approved is not None and not error

    other = await awp.decide_write(tool="write", arguments=args, session_id="session-b")
    assert other["allowed"] is False
    assert other["data"]["reason_code"] == "pending_approval"
    # 原会话仍可核销一次，证明不是工单被错误作废。
    owner = await awp.decide_write(tool="write", arguments=args, session_id="session-a")
    assert owner["allowed"] is True
    assert owner["data"]["outcome"] == "approved_retry_allowed"


async def test_g_完全权限下工作区外写入放行且留审计(clean_store, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode("full")

    outside = tmp_path / "outside_full.txt"
    body = await awp.decide_write(
        tool="write", arguments={"file_path": str(outside), "content": "ok"}
    )
    assert body["allowed"] is True, body
    assert body["data"]["outcome"] == "outside_workspace_allowed"

    rows = await awp.list_audit(limit=20)
    assert any(
        "outside_workspace_allowed" in json.dumps(row, ensure_ascii=False, default=str)
        for row in rows
    ), "完全权限下写出工作区必须留审计"


# ------------------------------------------------------------
# h. 需确认档：工单 → 批准 → 执行
# ------------------------------------------------------------

async def test_h_需确认档工单批准后执行(clean_store, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(workspace)})
    )
    await awp.set_mode("workspace_write")

    target = workspace / "t346_confirm.txt"
    args = {"file_path": str(target), "content": "梨最好食 T-346"}
    first = await awp.decide_write(tool="write", arguments=args)
    assert first["allowed"] is False
    assert first["data"]["reason_code"] == "pending_approval"
    ticket = first["data"]["ticket"]
    assert ticket["ticket_id"].startswith("wt-")

    approved, error = awp.write_tickets.approve(ticket["ticket_id"])
    assert not error and approved is not None

    second = await awp.decide_write(tool="write", arguments=args)
    assert second["allowed"] is True
    assert second["data"]["outcome"] == "approved_retry_allowed"

    target.write_text("梨最好食 T-346", encoding="utf-8")
    assert target.exists()


# ------------------------------------------------------------
# u / v / w. 工作区目录：同一个值、改了就生效、默认是软件根
# ------------------------------------------------------------

async def test_u_改工作区目录后写行为随之变化(clean_store, tmp_path):
    old_ws = tmp_path / "old_ws"
    new_ws = tmp_path / "new_ws"
    old_ws.mkdir()
    new_ws.mkdir()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(old_ws)})
    )
    await awp.set_mode("auto")
    assert await awp.effective_workspace_root() == str(old_ws)
    ok_old = await awp.decide_write(
        tool="write", arguments={"file_path": str(old_ws / "a.txt"), "content": "x"}
    )
    assert ok_old["allowed"] is True

    # 设置页改成新目录 ⇒ 立刻生效（不用重启）：新目录内放行，旧目录变成"工作区外"
    policy = json.loads(await _read_setting(am.POLICY_STORAGE_KEY) or "{}")
    policy["workspace_root"] = str(new_ws)
    await _set_raw_setting(am.POLICY_STORAGE_KEY, json.dumps(policy))
    assert await awp.effective_workspace_root() == str(new_ws)
    ok_new = await awp.decide_write(
        tool="write", arguments={"file_path": str(new_ws / "b.txt"), "content": "x"}
    )
    assert ok_new["allowed"] is True
    now_outside = await awp.decide_write(
        tool="write", arguments={"file_path": str(old_ws / "c.txt"), "content": "x"}
    )
    assert now_outside["allowed"] is False
    # T-443（D1-3）：自动执行档的越界写是「问你一次」（工单），不是硬拒。
    assert now_outside["data"]["outcome"] == "pending_approval"
    assert now_outside["data"]["reason_code"] == awp.CODE_PENDING_APPROVAL


async def test_v_写门禁与围栏同源(clean_store, tmp_path):
    """写门禁（本模块）与 agent_runtime 的 access_mode 围栏读同一个值。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    await _set_raw_setting(am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": str(ws)}))
    assert await awp.effective_workspace_root() == am.resolve_workspace_root(str(ws))


def test_w_默认工作区就是软件根():
    from app.core.paths import REPO_ROOT

    default_root = am.default_workspace_root()
    assert Path(default_root) == Path(REPO_ROOT).resolve(), "默认工作区必须是软件根（与内核 cwd 同源）"
    assert (Path(default_root) / "backend").is_dir(), "软件根里应当有 backend 目录"


# ------------------------------------------------------------
# 文案真源：后端 label / description 与前端的逐字一致
# ------------------------------------------------------------

def test_文案与前端plainCopy逐字一致():
    copy_path = (
        Path(__file__).resolve().parents[2]
        / "ui-frontend" / "src" / "design-system" / "copy" / "plainCopy.ts"
    )
    if not copy_path.exists():
        pytest.skip("前端源码不在预期位置")
    source = copy_path.read_text(encoding="utf-8")
    for mode in FOUR_TIERS:
        label = am.ACCESS_MODE_LABELS[mode]
        desc = am.ACCESS_MODE_DESCRIPTIONS[mode]
        assert f"{mode}: '{label}'" in source, f"plainCopy 缺少 {mode} 的档位名"
        assert desc in source, f"plainCopy 缺少 {mode} 的说明（后端={desc}）"


# ------------------------------------------------------------
# j / l. HTTP 层：改工作区目录 ⇒ 后端 workspace_root 真变（GET 响应为证）
#        恢复默认 ⇒ 回到软件根
# ------------------------------------------------------------

def _http_app():
    from fastapi import FastAPI
    from app.api import settings as settings_api

    app = FastAPI()
    app.include_router(settings_api.router)
    return app


def _register_write_tools():
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_creative_crud_tools()


async def _http_client():
    from httpx import AsyncClient, ASGITransport

    _register_write_tools()
    return AsyncClient(transport=ASGITransport(app=_http_app()), base_url="http://t346")


async def test_j_改工作区目录后后端真变且写行为随之变化(clean_store, tmp_path):
    old_ws = tmp_path / "old_ws"
    new_ws = tmp_path / "new_ws"
    old_ws.mkdir()
    new_ws.mkdir()

    client = await _http_client()
    async with client:
        # ① 设置页把目录设成旧目录（access_mode 一起设成自动执行）
        first = await client.post("/api/settings/agent-policy", json={
            "access_mode": "auto", "workspace_root": str(old_ws),
        })
        assert first.status_code == 200, first.text
        assert first.json()["success"] is True

        got = (await client.get("/api/settings/agent-policy", params={"tier": "global"})).json()["data"]
        assert got["workspace_root"] == os.path.realpath(str(old_ws)), "GET 必须回显真实路径"
        assert got["access_mode"] == "auto"
        assert got["workspace_root_default"] == am.default_workspace_root()

        # ② 改成新目录
        second = await client.post("/api/settings/agent-policy", json={
            "workspace_root": str(new_ws),
        })
        assert second.status_code == 200, second.text
        got2 = (await client.get("/api/settings/agent-policy", params={"tier": "global"})).json()["data"]
        assert got2["workspace_root"] == os.path.realpath(str(new_ws)), "改路径后 GET 必须真变"

    # ③ 写新目录内成功；写旧目录（现在是工作区外）被拒
    in_new = await awp.decide_write(
        tool="write", arguments={"file_path": str(new_ws / "j_new.txt"), "content": "x"}
    )
    assert in_new["allowed"] is True, in_new
    in_old = await awp.decide_write(
        tool="write", arguments={"file_path": str(old_ws / "j_old.txt"), "content": "x"}
    )
    assert in_old["allowed"] is False
    # T-443（D1-3）：auto 档越界 = 工单（问一次），磁盘仍不落盘。
    assert in_old["data"]["outcome"] == "pending_approval"
    assert not (old_ws / "j_old.txt").exists()


async def test_l_恢复默认回到软件根(clean_store, tmp_path):
    custom = tmp_path / "custom_ws"
    custom.mkdir()

    client = await _http_client()
    async with client:
        await client.post("/api/settings/agent-policy", json={"workspace_root": str(custom)})
        before = (await client.get("/api/settings/agent-policy", params={"tier": "global"})).json()["data"]
        assert before["workspace_root"] == os.path.realpath(str(custom))

        # 「恢复默认」= 前端把后端给的默认值原样提交（前端不写死路径）
        restore = await client.post("/api/settings/agent-policy", json={
            "workspace_root": before["workspace_root_default"],
        })
        assert restore.status_code == 200, restore.text
        after = (await client.get("/api/settings/agent-policy", params={"tier": "global"})).json()["data"]
        assert after["workspace_root"] == am.default_workspace_root()

    from app.core.paths import REPO_ROOT

    assert Path(after["workspace_root"]) == Path(REPO_ROOT).resolve(), "默认必须是软件根"
    assert await awp.effective_workspace_root() == am.default_workspace_root()


# ------------------------------------------------------------
# k. 与 DSH 内核实际围栏同源（同一个默认值、同一处配置）
# ------------------------------------------------------------

def test_k_默认工作区与DSH内核围栏同源():
    """内核 cwd（= DSH 的 workspaceRoot）与本模块默认值必须是同一个目录。

    证据链：
      · DSH 侧：`dsh_bridge._kernel_cwd()` 把子进程 cwd 钉成 `_workspace_root()`，
        DSH 的 sandbox-policy / fs-sandbox 用 process.cwd() 当 workspaceRoot；
      · 梨侧：`agent_access_mode.default_workspace_root()`（软件根）就是写门禁与
        agent_runtime 围栏的默认根；
      · 部署改道口：环境变量 `LZH_DSH_WORKSPACE`（dsh_bridge.WORKSPACE_ROOT_ENV），
        设置页写下的 workspace_root 与它指向同一层语义（写动作的目录边界）。
    """
    from app.core import dsh_bridge

    kernel_root = os.path.realpath(str(dsh_bridge._workspace_root()))
    assert kernel_root == am.default_workspace_root(), (
        "内核工作区根与写门禁默认根必须同源（软件根），否则又是两套围栏"
    )
    assert Path(kernel_root).name == Path(am.default_workspace_root()).name
    assert dsh_bridge.WORKSPACE_ROOT_ENV, "部署改道口必须存在（安装版搬迁时改这一处）"

    # 老库里的旧默认值（backend/data/ai-workspace）必须折成软件根，
    # 否则写门禁 / 设置页 / 内核 cwd 又是三个不同的"工作区"
    assert am.legacy_default_workspace_root() != am.default_workspace_root()
    assert am.resolve_workspace_root(am.legacy_default_workspace_root()) == am.default_workspace_root()
    assert am.ensure_workspace_dir(am.legacy_default_workspace_root()) == am.default_workspace_root()


async def test_k_库里存着旧默认目录时读出来就是软件根(clean_store, tmp_path):
    legacy = am.legacy_default_workspace_root()
    await _set_raw_setting(
        am.POLICY_STORAGE_KEY, json.dumps({"workspace_root": legacy})
    )
    assert await awp.effective_workspace_root() == am.default_workspace_root(), (
        "写门禁读到旧默认目录也必须用软件根（与内核围栏同源）"
    )

    client = await _http_client()
    async with client:
        got = (await client.get("/api/settings/agent-policy", params={"tier": "global"})).json()["data"]
        assert got["workspace_root"] == am.default_workspace_root(), "设置页显示的也必须是同一个值"

