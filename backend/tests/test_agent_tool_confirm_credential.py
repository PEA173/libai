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
            "SELECT tool_name, arguments, success, error, result FROM tool_audit_log WHERE tool_name = ?",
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
    # 一条 decide_write 决策审计（session=ai-write-permission）+ 一条执行审计。
    assert len(rows) == 2, f"放行必须同时留下决策与执行审计，实际 {len(rows)} 条"
    assert all(row[2] == 1 for row in rows)
    assert any("允许的那一次" in row[1] for row in rows)
    assert any("auto_allowed" in (row[4] or "") for row in rows)


async def test_non_full_mode_calls_decide_write_before_execution(
    monkeypatch, marker, audit_db
):
    """非 full 档不能只凭确认凭据绕过统一写裁决；裁决放行后才执行。"""
    from app.core import ai_write_permission

    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    async def _mode_auto():
        return ai_write_permission.MODE_AUTO

    calls = []

    async def _decide(**kwargs):
        calls.append(kwargs)
        return {"allowed": True, "code": "auto_allowed", "message": "按当前设置直接放行", "data": {}}

    monkeypatch.setattr(ai_write_permission, "get_mode", _mode_auto)
    monkeypatch.setattr(ai_write_permission, "decide_write", _decide)
    args = {"novel_id": 7, "tag": "自动档裁决"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-decide-ok",
        session_id="sess-decide", novel_id=7,
    )
    result = await agent_tool_execute({
        "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
    })
    assert result["code"] == 0
    assert _executions(marker) == 1
    assert len(calls) == 1 and calls[0]["tool"] == MARKER_TOOL
    assert calls[0]["arguments"] == args


def test_delete_proposal_requires_signed_candidate_subset(monkeypatch):
    from app.api import ai as ai_api

    executed = []

    async def fake_cascade(ids):
        executed.append(list(ids))
        return {"deleted_ids": list(ids), "deleted_count": len(ids)}

    monkeypatch.setattr("app.api.novel._cascade_delete_novels", fake_cascade)
    payload = ai_api._issue_delete_proposal(
        {
            "a2ui_type": "confirm_delete_novels",
            "novels": [{"id": "n1", "title": "一"}, {"id": "n2", "title": "二"}],
        },
        session_id="chat-delete", session_tier=None, novel_id=0,
    )
    assert payload["proposal_ids"] == ["n1", "n2"]
    assert payload["confirm_token"]

    record, why = ai_api.consume_tool_confirm_credential(
        payload["confirm_token"],
        tool_name="confirm_delete_novels",
        arguments={},
        verify_arguments=False,
    )
    assert record is not None and why == ""
    assert record["proposal_ids"] == ["n1", "n2"]


async def test_delete_execute_allows_signed_subset_once(monkeypatch, audit_db, tmp_path):
    """真实执行器 + 真实 SQLite：只删除勾选的 n1，候选 n2 保留，token 不可重放。"""
    import aiosqlite
    from app.api import ai as ai_api
    from app.api import novel as novel_api
    from app.core import ai_write_permission

    db_file = tmp_path / "delete_subset.db"
    async with aiosqlite.connect(str(db_file)) as db:
        await db.execute("CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT)")
        await db.executemany(
            "INSERT INTO novels (id, title) VALUES (?, ?)",
            [("n1", "一"), ("n2", "二")],
        )
        await db.commit()

    async def _delete_db():
        conn = await aiosqlite.connect(str(db_file))
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(novel_api, "get_db", _delete_db)

    def _no_file_cleanup(*_args, **_kwargs):
        return None

    monkeypatch.setattr(novel_api, "_cleanup_novel_files", _no_file_cleanup)

    # 必须使用生产注册表里的真实 _confirm_delete_novels，而不是测试重写一份
    # 子集校验；否则“删的是所选子集”仍然可能只是 mock 的自我证明。
    from app.core.agent_tool_registry import initialize_v10_tools

    initialize_v10_tools()
    real_meta = AgentToolRegistry.get_tool_metadata("confirm_delete_novels")
    assert real_meta is not None and callable(real_meta.get("func"))
    monkeypatch.setitem(AgentToolRegistry._registry, "confirm_delete_novels", real_meta)

    async def _allow(**kwargs):
        return {"allowed": True, "code": "auto_allowed", "message": "ok", "data": {}}

    monkeypatch.setattr(ai_write_permission, "decide_write", _allow)
    payload = ai_api._issue_delete_proposal(
        {
            "a2ui_type": "confirm_delete_novels",
            "novels": [{"id": "n1", "title": "一"}, {"id": "n2", "title": "二"}],
        },
        session_id="chat-delete", session_tier=None, novel_id=0,
    )
    body = {
        "name": "confirm_delete_novels",
        "arguments": {"novel_ids": ["n1"], "proposal_ids": ["n1", "n2"]},
        "proposal_token": payload["confirm_token"],
    }
    result = await ai_api.agent_tool_execute(body)
    assert result["code"] == 0, result
    assert result["data"]["data"]["deleted_ids"] == ["n1"]

    async with aiosqlite.connect(str(db_file)) as db:
        rows = await db.execute_fetchall("SELECT id FROM novels ORDER BY id")
    assert [row[0] for row in rows] == ["n2"], "实际删除集必须严格等于用户勾选子集"

    with pytest.raises(HTTPException) as ei:
        await ai_api.agent_tool_execute(body)
    assert ei.value.status_code == 403
    assert "一次性" in ei.value.detail
    async with aiosqlite.connect(str(db_file)) as db:
        rows_after_replay = await db.execute_fetchall("SELECT id FROM novels ORDER BY id")
    assert [row[0] for row in rows_after_replay] == ["n2"]


async def test_delete_execute_rejects_outside_proposal_before_execution(
    monkeypatch, audit_db
):
    from app.api import ai as ai_api

    executed = []

    async def fake_cascade(ids):
        executed.append(list(ids))
        return {"deleted_ids": list(ids), "deleted_count": len(ids)}

    monkeypatch.setattr("app.api.novel._cascade_delete_novels", fake_cascade)
    payload = ai_api._issue_delete_proposal(
        {
            "a2ui_type": "confirm_delete_novels",
            "novels": [{"id": "n1", "title": "一"}, {"id": "n2", "title": "二"}],
        },
        session_id="chat-delete", session_tier=None, novel_id=0,
    )
    with pytest.raises(HTTPException) as ei:
        await ai_api.agent_tool_execute({
            "name": "confirm_delete_novels",
            "arguments": {"novel_ids": ["n1", "n3"], "proposal_ids": ["n1", "n2"]},
            "proposal_token": payload["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert executed == [], "提案清单外的 ID 不得触发删除"


async def test_decide_write_denial_has_zero_side_effect(monkeypatch, marker, audit_db):
    from app.core import ai_write_permission

    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))

    async def _mode_auto():
        return ai_write_permission.MODE_AUTO

    async def _deny(**kwargs):
        return {"allowed": False, "code": "workspace_denied", "message": "这一步没有通过检查，未执行", "data": {}}

    monkeypatch.setattr(ai_write_permission, "get_mode", _mode_auto)
    monkeypatch.setattr(ai_write_permission, "decide_write", _deny)
    args = {"novel_id": 7, "tag": "裁决拒绝"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-decide-no",
        session_id="sess-decide", novel_id=7,
    )
    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert _executions(marker) == 0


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


async def test_legacy_read_only_deny_still_records_write_decision(
    monkeypatch, marker, audit_db
):
    """mutation_gate_mode=read_only 的 DENY 无 auth.error：仍须先落 decide_write 审计。"""
    monkeypatch.setitem(AgentToolRegistry._registry, MARKER_TOOL, _tool_meta(MARKER_TOOL))
    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))
    _write_policy_row(audit_db, {
        "access_mode": "full",
        "mutation_gate_mode": "read_only",
        "allow_terminal": False,
    })

    args = {"novel_id": 7, "tag": "旧只读档"}
    cred = issue_tool_confirm_credential(
        tool_name=MARKER_TOOL, arguments=args, tool_call_id="call-e1b", novel_id=7,
    )
    with pytest.raises(HTTPException) as ei:
        await agent_tool_execute({
            "name": MARKER_TOOL, "arguments": args, "confirm_token": cred["confirm_token"],
        })
    assert ei.value.status_code == 403
    assert _executions(marker) == 0
    rows = await _audit_rows(audit_db, MARKER_TOOL)
    assert len(rows) == 2 and all(row[2] == 0 for row in rows)
    assert any("read_only_denied" in (row[4] or "") for row in rows)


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
    # full 档写决策允许越界并留成功审计；随后执行层围栏仍独立拒绝，且 handler 零调用。
    assert len(rows) == 2
    assert any(row[2] == 1 and "outside_workspace_allowed" in (row[4] or "") for row in rows)
    assert any(row[2] == 0 and "越界" in (row[3] or "") for row in rows)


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
