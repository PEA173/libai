"""T-088 确认门一次性凭据：签发 → 核销 → 重跑门 → execute_and_audit

被钉住的缺陷（T-085 实测）：POST /ai/agent-tool/execute 此前只判「工具名在
WRITE/SYSTEM 白名单里」就 AgentToolRegistry.execute_tool，因此
  ① 不重跑 authorize_tool → 档位 / access_mode 限制被绕过；
  ② 不走 execute_and_audit → 绕过工作区围栏与审计形状；
  ③ 不校验参数与作者确认时看到的那份一致 → 确认后篡改参数 / 复放旧调用仍执行。

每条用例都验证**副作用**（marker 文件行数 / 审计条数），不只断言返回码：
marker 文件每真执行一次追加一行，所以"没执行"是可数的。
"""
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import aiosqlite
import pytest
from fastapi import HTTPException

from app.core.agent_tool_registry import AgentToolRegistry
from app.api.ai import (
    agent_tool_execute,
    consume_tool_confirm_credential,
    issue_tool_confirm_credential,
)

MARKER_TOOL = "test.marker_write"
FILE_TOOL = "file_write"

# 真实执行的唯一证据：每次真正跑起来就追加一行
_MARKER: dict = {"path": ""}


async def _fake_execute(cls, name, arguments, preview_mode=False):
    path = Path(_MARKER["path"])
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(
        current + f"{name}:{json.dumps(arguments, sort_keys=True, ensure_ascii=False)}\n",
        encoding="utf-8",
    )
    return {"success": True, "data": {"written": True}}


def _tool_meta(name: str, level: str = "WRITE") -> dict:
    return {
        "name": name,
        "description": "T-088 测试工具",
        "form": {},
        "schema": {"type": "object", "properties": {"path": {"type": "string"}}},
        "category": "test",
        "is_async": True,
        "permission_level": level,
        "server_name": None,
        "capability": None,
        "timeout": None,
    }


@pytest.fixture(autouse=True)
def isolated_confirm_store():
    """凭据是进程内存态：每个用例前后清空，避免用例之间互相影响。

    顺带把假工具从注册表和 tier ceiling 缓存里撤干净——ceiling 由注册表派生并缓存，
    假工具残留会让别的用例把 'test.marker_write' 当成真实工具键（跨用例污染）。
    """
    from app.api import ai as ai_module
    from app.core import agent_tier

    ai_module._TOOL_CONFIRM_STORE.clear()
    yield
    ai_module._TOOL_CONFIRM_STORE.clear()
    for fake in (MARKER_TOOL, FILE_TOOL):
        AgentToolRegistry._registry.pop(fake, None)
    agent_tier.refresh_ceilings(force=True)


@pytest.fixture
def marker(tmp_path):
    _MARKER["path"] = str(tmp_path / "executed.log")
    return Path(_MARKER["path"])


@pytest.fixture
async def audit_db(tmp_path):
    """隔离审计库（绝不碰生产库）+ 可选的策略行。"""
    db_file = tmp_path / "t088_confirm_audit.db"
    async with aiosqlite.connect(str(db_file)) as db:
        await db.execute(
            """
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
            """
        )
        await db.commit()

    async def get_test_isolated_db(*args, **kwargs):
        conn = await aiosqlite.connect(str(db_file), timeout=30.0)
        conn.row_factory = aiosqlite.Row
        return conn

    with patch("app.core.database.get_standalone_db", side_effect=get_test_isolated_db), patch(
        "app.core.paths.DATABASE_PATH", db_file
    ):
        yield db_file


def _write_policy_row(db_file: Path, policy: dict, tier_key: str = "agent_security_policy") -> None:
    """写一条运行时策略行（global 档的键与 settings.py 同构）。"""
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (tier_key, json.dumps(policy, ensure_ascii=False)),
        )
        conn.commit()


async def _audit_rows(db_file: Path, tool_name: str) -> list:
    async with aiosqlite.connect(str(db_file)) as db:
        cursor = await db.execute(
            "SELECT tool_name, arguments, success, error FROM tool_audit_log WHERE tool_name = ?",
            (tool_name,),
        )
        return list(await cursor.fetchall())


def _executions(marker: Path) -> int:
    if not marker.exists():
        return 0
    return len([line for line in marker.read_text(encoding="utf-8").splitlines() if line.strip()])


# ---------------------------------------------------------------------------
# a. 正常路径：签发 → 相同参数执行 → 成功 + 审计有记录 + marker 真落盘
# ---------------------------------------------------------------------------
async def test_confirm_credential_executes_with_same_args_and_audits(
    monkeypatch, marker, audit_db
):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    args = {"novel_id": 7, "tag": "允许的那一次"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-a",
        session_id="sess-a", novel_id=7, session_tier=None,
    )

    r = await agent_tool_execute({
        "name": MARKER_TOOL, "arguments": args,
        "confirm_token": cred["confirm_token"], "session_id": "sess-a",
    })

    assert r["code"] == 0, r
    assert _executions(marker) == 1, "参数一致时应当真执行一次"
    assert r["verified"] is True
    rows = await _audit_rows(audit_db, MARKER_TOOL)
    assert len(rows) == 1, "放行必须留下审计记录"
    assert rows[0][2] == 1
    assert "允许的那一次" in rows[0][1]


# ---------------------------------------------------------------------------
# b. 参数被篡改：签发 {a:1} → 执行 {a:2} ⇒ 拒绝，且命令真的没跑
# ---------------------------------------------------------------------------
async def test_tampered_arguments_are_rejected_without_execution(
    monkeypatch, marker, audit_db
):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    signed_args = {"novel_id": 7, "a": 1}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=signed_args, tool_call_id="call-b", novel_id=7,
    )

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL,
            "arguments": {"novel_id": 7, "a": 2},   # 确认之后被改过
            "confirm_token": cred["confirm_token"],
        })

    assert ei.value.status_code == 403
    assert "参数在确认后被改动" in ei.value.detail
    assert _executions(marker) == 0, "被拒绝的调用绝不允许产生副作用"
    rows = await _audit_rows(audit_db, MARKER_TOOL)
    assert len(rows) == 1 and rows[0][2] == 0, "被拒也必须留痕"


# ---------------------------------------------------------------------------
# c. 复放：同一凭据第二次执行 ⇒ 拒绝（一次性）
# ---------------------------------------------------------------------------
async def test_replayed_credential_is_rejected(monkeypatch, marker, audit_db):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    args = {"novel_id": 7, "tag": "只允许一次"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-c", novel_id=7,
    )

    first = await agent_tool_execute({
        "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
    })
    assert first["code"] == 0
    assert _executions(marker) == 1

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert "一次性" in ei.value.detail
    assert _executions(marker) == 1, "复放不得产生第二次副作用"

    # 凭据在核销时即置为已使用（不在执行成功后才置）
    record, denial = consume_tool_confirm_credential(
        cred["confirm_token"], tool_name=MARKER_TOOL, arguments=args,
    )
    assert record is None and "一次性" in denial


# ---------------------------------------------------------------------------
# d. 过期：伪造过期凭据 ⇒ 拒绝
# ---------------------------------------------------------------------------
async def test_expired_credential_is_rejected(monkeypatch, marker, audit_db):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    args = {"novel_id": 7, "tag": "过期"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-d", novel_id=7,
        ttl_seconds=-1,   # 签发即过期
    )

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert "过期" in ei.value.detail
    assert _executions(marker) == 0
    assert len(await _audit_rows(audit_db, MARKER_TOOL)) == 1


# ---------------------------------------------------------------------------
# e1. 档位绕过：access_mode 收窄为 read_only ⇒ authorize_tool 仍拒（不靠白名单放行）
# ---------------------------------------------------------------------------
async def test_access_mode_read_only_denies_even_with_valid_credential(
    monkeypatch, marker, audit_db
):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))
    _write_policy_row(audit_db, {"access_mode": "read_only"})

    args = {"novel_id": 7, "tag": "权限档已收窄"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-e1", novel_id=7,
    )

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert "仅可查看" in ei.value.detail, ei.value.detail
    assert _executions(marker) == 0, "权限档拒绝必须发生在执行之前"
    rows = await _audit_rows(audit_db, MARKER_TOOL)
    assert len(rows) == 1 and rows[0][2] == 0


# ---------------------------------------------------------------------------
# e2. 档位绕过：创作档 ceiling ⇒ tier_denied（同样发生在执行之前）
# ---------------------------------------------------------------------------
async def test_tier_ceiling_denies_even_with_valid_credential(monkeypatch, marker, audit_db):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    args = {"novel_id": 7, "tag": "档位之外"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-e2", novel_id=7,
        session_tier="creative",   # 该档 ceiling 里没有这个工具
    )

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert "无权调用" in ei.value.detail, ei.value.detail
    assert _executions(marker) == 0


# ---------------------------------------------------------------------------
# f. 工作区围栏：凭据合法、权限档 full，但路径越界 ⇒ execute_and_audit 判死
# ---------------------------------------------------------------------------
async def test_workspace_fence_denies_without_execution(monkeypatch, marker, audit_db, tmp_path):
    monkeypatch.setitem(AgentToolRegistry._registry, FILE_TOOL, _tool_meta(FILE_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write_policy_row(audit_db, {"access_mode": "full", "workspace_root": str(workspace)})

    args = {"path": "../../escape.txt"}
    cred = issue_tool_confirm_credential(
        tool_name=FILE_TOOL, arguments=args, tool_call_id="call-f", novel_id=0,
    )

    r = await agent_tool_execute({
        "name": FILE_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
    })
    assert r["code"] == 1, r
    assert "越界" in (r["message"] or ""), r["message"]
    assert _executions(marker) == 0, "围栏拒绝时工具函数从未被调用"
    rows = await _audit_rows(audit_db, FILE_TOOL)
    assert len(rows) == 1 and rows[0][2] == 0


# ---------------------------------------------------------------------------
# h. 签发接线：tool_confirm 事件真的带出服务端签发的凭据（不是前端自报）
# ---------------------------------------------------------------------------
async def test_tool_confirm_event_carries_signed_credential():
    from app.api.ai import _issuing_emit

    seen: dict = {}

    async def _inner(event_type, data):
        seen[event_type] = data
        yield f"data: {event_type}\n\n"

    emit = _issuing_emit(_inner, session_tier=None, session_id="sess-h", novel_id=3)
    chunks = [c async for c in emit(
        "tool_confirm",
        {"tool": MARKER_TOOL, "tool_call_id": "call-h", "arguments": {"a": 1}},
    )]

    assert chunks == ["data: tool_confirm\n\n"], "SSE 形态必须逐字节不变"
    payload = seen["tool_confirm"]
    assert payload["confirm_token"], "tool_confirm 必须带出服务端签发的凭据"
    assert payload["args_fingerprint"] and payload["confirm_expires_at"]

    # 凭据绑定的是签发时那份参数与会话/档位
    record, denial = consume_tool_confirm_credential(
        payload["confirm_token"], tool_name=MARKER_TOOL, arguments={"a": 1},
    )
    assert record is not None and denial == ""
    assert record["tool_call_id"] == "call-h"
    assert record["session_id"] == "sess-h"
    assert record["novel_id"] == 3
    assert record["session_tier"] is None

    # 同一凭据换参数/复放都不行
    bad, bad_reason = consume_tool_confirm_credential(
        payload["confirm_token"], tool_name=MARKER_TOOL, arguments={"a": 2},
    )
    assert bad is None and "一次性" in bad_reason


def test_confirm_tier_is_taken_from_server_entry(monkeypatch):
    """档位来源只能是服务端入口（ai_chat_stream / agent_run），绝不读请求体。"""
    from app.core import agent_tier
    from app.api.ai import _iter_stream_tool_loop_global, _stream_confirm_tier
    from app.api.agent import _iter_stream_tool_loop_creative

    monkeypatch.delenv(agent_tier.TIER_ENFORCEMENT_ENV, raising=False)
    # 同时清掉 .env 兜底，否则用例依赖本机 backend/.env（同 test_agent_tier_entry_wiring）
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)
    assert _stream_confirm_tier(_iter_stream_tool_loop_global) is None
    assert _stream_confirm_tier(_iter_stream_tool_loop_creative) is None

    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    assert _stream_confirm_tier(_iter_stream_tool_loop_global) == "global"
    assert _stream_confirm_tier(_iter_stream_tool_loop_creative) == "creative"


# ---------------------------------------------------------------------------
# g. 无凭据 / 工具名不符：确认门不是"永远通过"
# ---------------------------------------------------------------------------
async def test_missing_or_mismatched_credential_is_rejected(monkeypatch, marker, audit_db):
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({"name": MARKER_TOOL, "arguments": {"novel_id": 7}})
    assert ei.value.status_code == 403
    assert "缺少确认凭据" in ei.value.detail

    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments={"novel_id": 7}, tool_call_id="call-g",
    )
    with pytest.raises(HTTPException) as ei2:
        await agent_tool_execute({
            "name": "character.create", "arguments": {"novel_id": 7},
            "confirm_token": cred["confirm_token"],
        })
    assert ei2.value.status_code == 403
    assert "工具名不一致" in ei2.value.detail
    assert _executions(marker) == 0
