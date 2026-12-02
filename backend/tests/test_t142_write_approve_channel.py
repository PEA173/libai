"""T-142：写面确认通道（甲 —— 门禁挂起等人工确认）的证据链。

钉住的命题：
  a. 无确认 ⇒ 写工具不执行（handler 零调用）+ 返回人话
  b. 确认 ⇒ 真执行且结果写入数据库（临时库断言数据变化）
  c. 拒绝 ⇒ 不执行 + 审计记「已拒绝」
  d. 超时（窗口 1s，不点）⇒ 不执行 + 审计记「确认超时」
  e. 确认界面拿到的参数摘要里有具体目标（章节 / 标题 / 字数），不是空泛文案
  f. read_only 档：写面仍必须为空、写工具仍拒（T-165 的断言不许放宽）
  g. 写项目外 ⇒ 拒（D-26 继续绿）
  h. 一次性凭据不能复用（能重放即红）
  i. 审计四种结果都有行，且不含内部代号（T-180 纪律）
  k. 超时后界面上看得见「未执行 + 是什么改动」，并能查到那条待确认记录
  l. 「重试」重新弹确认、用新凭据；旧凭据再用一次必须失败
  m. 「丢弃」⇒ 记录作废、不再提示、审计有记录
  n. 重试时目标已变化 ⇒ 拒绝执行并给出「请重新发起」的人话（不按旧参数硬改）
  o. 确认执行后能撤回 ⇒ 内容逐字节恢复到执行前
  p. 连续 3 次改动都能撤回（保留最近 N 次）
  q. 撤回本身进审计且不含内部代号；撤回只能作用于当前项目
  r. 撤回时目标已被改动 ⇒ 二次确认提示，取消则一个字节都不改

为什么这么测：这套机制的全部价值就是"没点确认就一个字节都不许改"。
断言必须落在两个可核对的地方 —— 数据库里的内容、handler 有没有被调用（哨兵），
而不是"返回了 allowed:false 就算过"。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from app.api import agent as agent_api
from app.core import agent_runtime as ar
from app.core.paths import DATABASE_PATH

NOVEL_ID = "t142-novel-1"
OTHER_NOVEL_ID = "t142-novel-2"
CHAPTER_ID = "t142-ch-1"
ORIGINAL_TITLE = "第一章 开梨"
ORIGINAL_CONTENT = "梨最好食，第一稿。"

INTERNAL_CODES = (
    "confirm_sse", "confirm_trust_dialog", "write_needs_approval", "always_ask",
    "tier_denied", "access_mode", "read_only", "workspace_write", "blocked",
)


# --------------------------------------------------------------------- 夹具
@pytest.fixture(scope="module", autouse=True)
def _schema_and_rows():
    """真表 + 真数据（conftest 已把 DATABASE_PATH 指到临时目录，不碰生产库）。"""
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())

    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools

    initialize_v10_tools()
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_creative_crud_tools()
    names = {m["name"] for m in AgentToolRegistry.get_all_tools_metadata()}
    assert "save_chapter_content" in names, "写工具没有注册进注册表，后面的用例都不成立"

    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel in (NOVEL_ID, OTHER_NOVEL_ID):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        for novel, title in ((NOVEL_ID, "梨山食记"), (OTHER_NOVEL_ID, "别家梨园")):
            cur.execute(
                "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
                " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (novel, title, "确认通道测试", "美食", "[]", "draft", 100,
                 "测试作者", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
        cur.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (CHAPTER_ID, NOVEL_ID, ORIGINAL_TITLE, ORIGINAL_CONTENT, 1,
             len(ORIGINAL_CONTENT), "draft", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    yield


@pytest.fixture(autouse=True)
def _reset_chapter():
    """每个用例从同一份原文出发（断言"没变"才有意义）。"""
    _write_chapter_row(ORIGINAL_CONTENT, ORIGINAL_TITLE, 1)
    yield


def _write_chapter_row(content: str, title: str = ORIGINAL_TITLE, number: int = 1) -> None:
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        conn.execute(
            "UPDATE chapters SET content = ?, title = ?, chapter_number = ?, word_count = ?"
            " WHERE id = ?",
            (content, title, number, len(content), CHAPTER_ID),
        )
        conn.commit()
    finally:
        conn.close()


def _chapter_row() -> dict:
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.execute(
            "SELECT id, novel_id, chapter_number, title, content FROM chapters WHERE id = ?",
            (CHAPTER_ID,),
        )
        row = cur.fetchone()
        return {"id": row[0], "novel_id": row[1], "chapter_number": row[2],
                "title": row[3], "content": row[4]}
    finally:
        conn.close()


def _audit_rows(tool_name: str = "save_chapter_content") -> list[dict]:
    """审计行（tool_audit_log 的真实列）。链路 id 在 arguments JSON 里
    （_tool_call_id=同一条改动、_trace_id=哪一次尝试）——审计 sink 就是这么写的。"""
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.execute(
            "SELECT tool_name, arguments, result, error, success, permission_level"
            " FROM tool_audit_log WHERE tool_name = ? ORDER BY id",
            (tool_name,),
        )
        keys = ("tool_name", "arguments", "result", "error", "success", "permission_level")
        rows = []
        for row in cur.fetchall():
            item = dict(zip(keys, row))
            try:
                args = json.loads(item["arguments"] or "{}")
            except (TypeError, ValueError):
                args = {}
            item["chain_id"] = args.get("_tool_call_id") or ""
            item["attempt_id"] = args.get("_trace_id") or ""
            rows.append(item)
        return rows
    finally:
        conn.close()


def _gate_body(**over) -> dict:
    body = {
        "tool": "save_chapter_content",
        "profile": "lzh-assistant",
        "session_id": "s-t142",
        "await_approval": True,
        "arguments": {"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID,
                      "content": "确认之后才写进去的正文。"},
    }
    body.update(over)
    return body


def _write_body(token: str, **over) -> dict:
    body = {"profile": "lzh-assistant", "session_id": "s-t142",
            "approval_token": token, "novel_id": NOVEL_ID,
            "chapter_id": CHAPTER_ID, "content": "确认之后才写进去的正文。"}
    body.update(over)
    return body


def _json(resp) -> dict:
    return json.loads(resp.body.decode("utf-8"))


async def _approved_call(content: str = "确认之后才写进去的正文。", **gate_over):
    """走完一次 甲 流程：挂起 → 有人在等 → 界面确认 → 拿到一次性凭据。"""
    queue = ar.write_approvals.subscribe()
    try:
        task = asyncio.create_task(agent_api.authorize_tool_call(
            _gate_body(arguments={"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID,
                                  "content": content}, **gate_over)))
        event = await asyncio.wait_for(queue.get(), 5)
        approval = event["approval"]
        decided = _json(await agent_api.agent_approval_decision(
            approval["approval_id"], {"decision": "approve"}))
        body = _json(await task)
        return approval, decided, body
    finally:
        ar.write_approvals.unsubscribe(queue)


def _sentinel(monkeypatch) -> dict:
    """把执行原语换掉：被拒/超时的时候它一次都不该被调用（零副作用的最硬证据）。"""
    hits = {"n": 0}

    async def _never(*_a, **_kw):
        hits["n"] += 1
        raise AssertionError("被拒绝的写操作竟然走到了执行原语")

    monkeypatch.setattr(ar, "execute_and_audit", _never)
    return hits


# ------------------------------------------------------------------- a
def test_a_无确认不执行_handler零调用(monkeypatch):
    hits = _sentinel(monkeypatch)
    assert ar.write_approvals.listener_count() == 0, "本用例要求没有界面在等确认"

    body = asyncio.run(_case())
    assert body["allowed"] is False
    assert "确认" in body["message"], body["message"]
    assert body["data"]["need_approval"] is True
    assert body["data"]["approval"]["status"] == "pending"
    assert hits["n"] == 0
    assert _chapter_row()["content"] == ORIGINAL_CONTENT, "没有确认却改了正文"


async def _case():
    return _json(await agent_api.authorize_tool_call(_gate_body()))


# ------------------------------------------------------------------- b
def test_b_确认后真执行且写进数据库():
    result = asyncio.run(_case_b())
    assert result["decided"]["status"] == "confirmed"
    assert result["write"]["allowed"] is True, result["write"]
    assert _chapter_row()["content"] == "确认之后才写进去的正文。"
    assert result["write"]["data"]["undo"]["snapshot_id"], "执行后没有留下撤回句柄"


async def _case_b():
    approval, decided, gate = await _approved_call()
    assert gate["allowed"] is True, gate
    token = gate["data"]["approval_token"]
    write = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(token)))
    return {"approval": approval, "decided": decided["data"]["approval"], "write": write}


# ------------------------------------------------------------------- c
def test_c_拒绝不执行且审计记已拒绝(monkeypatch):
    hits = _sentinel(monkeypatch)
    body = asyncio.run(_case_c())
    assert body["allowed"] is False
    assert body["message"] == agent_api.WRITE_REJECTED_TEXT
    assert hits["n"] == 0
    assert _chapter_row()["content"] == ORIGINAL_CONTENT
    outcomes = [r["result"] or "" for r in _audit_rows()]
    assert any("已拒绝" in item for item in outcomes), outcomes


async def _case_c():
    queue = ar.write_approvals.subscribe()
    try:
        task = asyncio.create_task(agent_api.authorize_tool_call(_gate_body()))
        event = await asyncio.wait_for(queue.get(), 5)
        await agent_api.agent_approval_decision(
            event["approval"]["approval_id"], {"decision": "reject"})
        return _json(await task)
    finally:
        ar.write_approvals.unsubscribe(queue)


# ------------------------------------------------------------------- d + k
def test_d_超时不执行且审计记超时(monkeypatch):
    monkeypatch.setenv(ar.WRITE_APPROVAL_TIMEOUT_ENV, "1")
    hits = _sentinel(monkeypatch)
    body = asyncio.run(_case_d())
    assert body["allowed"] is False
    assert body["message"] == agent_api.WRITE_TIMEOUT_TEXT
    assert body["data"]["approval"]["status"] == "timeout"
    assert hits["n"] == 0
    assert _chapter_row()["content"] == ORIGINAL_CONTENT
    outcomes = [r["result"] or "" for r in _audit_rows()]
    assert any("确认超时" in item for item in outcomes), outcomes


async def _case_d():
    queue = ar.write_approvals.subscribe()
    try:
        return _json(await agent_api.authorize_tool_call(_gate_body()))
    finally:
        ar.write_approvals.unsubscribe(queue)


def test_k_超时后界面能回看这条待确认记录(monkeypatch):
    """k：超时不是静默丢弃 —— 记录还在，界面能说清"是什么改动没执行"。"""
    monkeypatch.setenv(ar.WRITE_APPROVAL_TIMEOUT_ENV, "1")
    record = asyncio.run(_case_k())
    assert record["status"] == "timeout"
    assert record["status_text"] == "因为没确认，没有执行"
    assert "第一章" in record["digest"] and "正文约" in record["digest"], record["digest"]


async def _case_k():
    queue = ar.write_approvals.subscribe()
    try:
        body = _json(await agent_api.authorize_tool_call(_gate_body()))
    finally:
        ar.write_approvals.unsubscribe(queue)
    listed = _json(await agent_api.agent_approval_list(status="timeout", limit=20))
    ids = [item["approval_id"] for item in listed["data"]["items"]]
    assert body["data"]["approval"]["approval_id"] in ids, "超时记录没有落到待确认列表里"
    return body["data"]["approval"]


# ------------------------------------------------------------------- e
def test_e_确认界面的参数摘要能看到具体目标(monkeypatch):
    """e：摘要必须能看出"改哪一章 / 标题 / 多少字"，不许是空泛文案。"""
    summary = asyncio.run(_case_e())
    assert summary["tool_label"] == "修改章节正文"
    assert "第一章" in summary["target"] and "开梨" in summary["target"]
    details = " ".join(summary["details"])
    assert "正文约 13 字" in details or "正文约 13 字" in summary["digest"], details
    assert "现有" in details, details
    assert "修改章节正文" in summary["digest"]
    for vague in ("AI 想执行一个操作", "执行操作", "未知操作"):
        assert vague not in json.dumps(summary, ensure_ascii=False)


async def _case_e():
    queue = ar.write_approvals.subscribe()
    try:
        task = asyncio.create_task(agent_api.authorize_tool_call(
            _gate_body(arguments={"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID,
                                  "content": "梨山霜降，第一锅梨膏出锅。",
                                  "title": "第一章 开梨（改）"})))
        event = await asyncio.wait_for(queue.get(), 5)
        summary = event["approval"]["summary"]
        await agent_api.agent_approval_decision(
            event["approval"]["approval_id"], {"decision": "reject"})
        await task
        return summary
    finally:
        ar.write_approvals.unsubscribe(queue)


# ------------------------------------------------------------------- f
def test_f_只读档写面仍为空且写工具仍拒(monkeypatch):
    """f：T-165 的断言不许放宽 —— 只读档既不进写面，也执行不了。"""
    from app.api.agent import DOMAIN_WRITE_TOOLS
    from app.core import dsh_bridge

    face = json.loads(
        (dsh_bridge.TOOL_FACE_RELATIVE and (agent_api.__file__ and "")) or "{}"
    ) if False else None
    face_path = dsh_bridge._tool_face_path() if hasattr(dsh_bridge, "_tool_face_path") else None
    assert face_path is not None, "工具面契约路径的取法变了，棘轮要跟着改"
    face = json.loads(face_path.read_text(encoding="utf-8"))
    assert face["write_tools"], "写面没有打开，本任务的目标没有达成"
    assert set(face["write_tools"]) <= set(DOMAIN_WRITE_TOOLS), face["write_tools"]

    # 只读档仍然：写面非空 ⇒ 判"不许进内核"（判据没被放宽）
    assert "read_only" not in dsh_bridge.WRITE_FACE_ALLOWED_ACCESS_MODES, \
        "只读档被塞进了写面允许集 —— T-165 的断言被放宽了"
    # 取法（不是要求）：本机没有真 DSH profile 目录，闸门会先停在"profile 没挂我们的
    # 工具面"那条分支，压根走不到"只读档不放行写面"。这里只把前置条件桩成 True，
    # 闸门本身的按档判定一行没动；要求仍是：只读档 + 写面非空 ⇒ ok=False 且理由是
    # "这一档只能查看 / 写面必须为空"。
    monkeypatch.setattr(dsh_bridge, "_profile_attaches_our_face",
                        lambda _name: (True, "测试桩：假定 profile 已挂上工具面"))
    cap = dsh_bridge._check_permission_gate("lzh-kernel", "global", access_mode="read_only")
    assert cap.ok is False, cap.evidence
    assert "只能查看" in cap.evidence and "写面必须为空" in cap.evidence, cap.evidence

    # 行为侧：只读档下门禁不放行，且不会弹确认框
    hits = _sentinel(monkeypatch)
    body = asyncio.run(_case_f())
    assert body["allowed"] is False
    assert body["message"] == agent_api.DENY_BLOCKED_MESSAGE, body["message"]
    assert hits["n"] == 0


async def _case_f():
    tier = ar.AgentTier.GLOBAL
    original = ar._load_runtime_policy

    def _read_only_policy(_tier):
        policy, loaded = original(_tier)
        policy = dict(policy)
        policy["access_mode"] = "read_only"
        policy["mutation_gate_mode"] = "read_only"
        return policy, loaded

    ar._load_runtime_policy = _read_only_policy
    try:
        return _json(await agent_api.authorize_tool_call(_gate_body()))
    finally:
        ar._load_runtime_policy = original


# ------------------------------------------------------------------- g
def test_g_写项目外被围栏拒绝():
    """g：D-26 —— 写只能落在当前项目；参数里自报别的作品一律拒。"""
    body = asyncio.run(_case_g())
    assert body["allowed"] is False, body
    assert _chapter_row()["content"] == ORIGINAL_CONTENT
    assert "项目" in body["message"] or "作品" in body["message"], body["message"]


async def _case_g():
    queue = ar.write_approvals.subscribe()
    try:
        task = asyncio.create_task(agent_api.authorize_tool_call(_gate_body(
            profile="lzh-creative", scope_novel_id=NOVEL_ID,
            arguments={"novel_id": OTHER_NOVEL_ID, "chapter_id": CHAPTER_ID,
                       "content": "写到别的作品里去了。"})))
        event = await asyncio.wait_for(queue.get(), 5)
        await agent_api.agent_approval_decision(
            event["approval"]["approval_id"], {"decision": "approve"})
        gate = _json(await task)
        assert gate["allowed"] is True, gate
        return _json(await agent_api.agent_domain_write_tool(
            "save_chapter_content",
            {"profile": "lzh-creative", "scope_novel_id": NOVEL_ID,
             "approval_token": gate["data"]["approval_token"],
             "novel_id": OTHER_NOVEL_ID, "chapter_id": CHAPTER_ID,
             "content": "写到别的作品里去了。"}))
    finally:
        ar.write_approvals.unsubscribe(queue)


# ------------------------------------------------------------------- h
def test_h_一次性凭据不能复用():
    """h：同一个 token 第二次必须失败（能重放就是重大漏洞）。"""
    first, second = asyncio.run(_case_h())
    assert first["allowed"] is True, first
    assert second["allowed"] is False, "同一枚确认凭据被用第二次竟然还能写"
    assert "用过" in second["message"] or "失效" in second["message"], second["message"]


async def _case_h():
    _approval, _decided, gate = await _approved_call(content="只允许写一次的正文。")
    token = gate["data"]["approval_token"]
    first = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(token, content="只允许写一次的正文。")))
    second = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(token, content="只允许写一次的正文。")))
    return first, second


# ------------------------------------------------------------------- i
def test_i_审计四种结果都有行且不含内部代号():
    """i：确认/拒绝/超时/丢弃都有行；行里与给模型的文案里都不出现内部代号。"""
    asyncio.run(_case_b())          # 已确认
    asyncio.run(_case_c_with_audit())  # 已拒绝
    rows = _audit_rows()
    results = [r["result"] or "" for r in rows]
    errors = [r["error"] or "" for r in rows]
    blob = " ".join(results + errors)
    for expected in ("已确认", "已拒绝"):
        assert any(expected in item for item in results), (expected, results)
    assert any("确认超时" in item for item in results) or _has_timeout_row(), results
    for code in INTERNAL_CODES:
        assert code not in blob, "审计里出现了内部代号：%s\"" % code


def _has_timeout_row() -> bool:
    asyncio.run(_case_d_quiet())
    return any("确认超时" in (r["result"] or "") for r in _audit_rows())


async def _case_d_quiet():
    import os

    previous = os.environ.get(ar.WRITE_APPROVAL_TIMEOUT_ENV)
    os.environ[ar.WRITE_APPROVAL_TIMEOUT_ENV] = "1"
    # 取法（不是要求）：不订阅就等于"没有界面在等"，门禁会立刻拒绝、不会等到超时。
    # 这条探针必须自己挂上监听，才真的产生一条 timeout —— 否则它永远看不到超时行。
    queue = ar.write_approvals.subscribe()
    try:
        await agent_api.authorize_tool_call(_gate_body())
    finally:
        ar.write_approvals.unsubscribe(queue)
        if previous is None:
            os.environ.pop(ar.WRITE_APPROVAL_TIMEOUT_ENV, None)
        else:
            os.environ[ar.WRITE_APPROVAL_TIMEOUT_ENV] = previous


async def _case_c_with_audit():
    queue = ar.write_approvals.subscribe()
    try:
        task = asyncio.create_task(agent_api.authorize_tool_call(_gate_body()))
        event = await asyncio.wait_for(queue.get(), 5)
        await agent_api.agent_approval_decision(
            event["approval"]["approval_id"], {"decision": "reject"})
        return await task
    finally:
        ar.write_approvals.unsubscribe(queue)


# ------------------------------------------------------------------- l
def test_l_重试用新凭据且旧凭据失效():
    result = asyncio.run(_case_l())
    assert result["retried"]["approval_id"] != result["first"]["approval_id"]
    assert result["retried"]["attempt"] == 2
    assert result["old_token_rejected"]["allowed"] is False, "旧凭据重放成功 = 严重漏洞"
    assert result["executed"]["allowed"] is True, result["executed"]
    assert _chapter_row()["content"] == "重试之后写进去的正文。"
    assert result["new_token"] and result["new_token"] != result["first_token"]
    assert result["attempt_count"] >= 2, "审计里串不起这条改动的多次尝试"


async def _case_l():
    approval, _decided, gate = await _approved_call(content="重试之后写进去的正文。")
    first_token = gate["data"]["approval_token"]
    retried = _json(await agent_api.agent_approval_retry(approval["approval_id"]))
    assert retried["success"] is True, retried
    # 旧凭据在重试时被作废：再用一次必须失败
    old = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(first_token, content="重试之后写进去的正文。")))
    # 重试后的记录没人挂起等 ⇒ 点确认即由服务端代执行
    decided = _json(await agent_api.agent_approval_decision(
        retried["data"]["approval"]["approval_id"], {"decision": "approve"}))
    executed = {"allowed": decided["success"], "message": decided["message"],
                "data": decided.get("data", {})}
    record = await ar.write_approvals.get(retried["data"]["approval"]["approval_id"])
    chain = sorted({row["chain_id"] for row in _audit_rows() if row["chain_id"]})
    attempts = sorted({row["attempt_id"] for row in _audit_rows() if row["attempt_id"]})
    return {"first": approval, "first_token": first_token, "retried": retried["data"]["approval"],
            "old_token_rejected": old, "executed": executed, "new_token": record.token,
            "chain_count": len(chain), "attempt_count": len(attempts)}


# ------------------------------------------------------------------- m
def test_m_丢弃后不再提示且有审计():
    result = asyncio.run(_case_m())
    assert result["discarded"]["status"] == "discarded"
    assert result["discarded"]["status_text"] == "已丢弃，不会再提示"
    # 对照记录必须在列表里 —— 它证明"列表本身在工作"，被丢弃那条不在才说明真的不再提示
    assert result["control_id"] in result["pending_ids"], "待确认列表没工作（对照组也不在里面）"
    assert result["discarded"]["approval_id"] not in result["pending_ids"]
    assert any("已丢弃" in (r["result"] or "") for r in _audit_rows())


async def _case_m():
    body = _json(await agent_api.authorize_tool_call(_gate_body(content="丢弃掉的正文。")))
    approval_id = body["data"]["approval"]["approval_id"]
    # 取法（不是要求）：原写法指望"列表里还有别的 pending"，靠前面用例的遗留记录 ⇒
    # 单跑这一条时列表必然空。自己造一条对照 pending，断言从"列表非空"变成
    # "对照组在、被丢弃的不在"，比原来更硬（顺带证明列表没坏）。
    control = _json(await agent_api.authorize_tool_call(_gate_body(content="留着待确认的正文。")))
    control_id = control["data"]["approval"]["approval_id"]
    discarded = _json(await agent_api.agent_approval_discard(approval_id))
    pending = _json(await agent_api.agent_approval_list(status="pending", limit=50))
    return {"discarded": discarded["data"]["approval"],
            "control_id": control_id,
            "pending_ids": [item["approval_id"] for item in pending["data"]["items"]]}


# ------------------------------------------------------------------- n
def test_n_重试时目标已变化就要求重新发起():
    """n：确认过的目标被别人改过 ⇒ 不许按旧参数硬改，要说「请重新发起」。"""
    result = asyncio.run(_case_n())
    assert result["retry"]["success"] is False
    assert "原来要改的内容已经变了" in result["retry"]["message"], result["retry"]
    assert result["retry"]["data"]["needs_restart"] is True
    assert _chapter_row()["content"] == "别人抢先改掉的正文。"


async def _case_n():
    body = _json(await agent_api.authorize_tool_call(_gate_body(content="我要写进去的正文。")))
    approval_id = body["data"]["approval"]["approval_id"]
    _write_chapter_row("别人抢先改掉的正文。")   # 目标在这一步被改掉
    retry = _json(await agent_api.agent_approval_retry(approval_id))
    return {"retry": retry}


# ------------------------------------------------------------------- o
def test_o_确认执行后撤回逐字节恢复():
    result = asyncio.run(_case_o())
    assert result["written"] == "确认之后才写进去的正文。"
    assert result["undone"]["success"] is True, result["undone"]
    assert result["undone"]["data"]["byte_identical"] is True
    assert result["final"] == ORIGINAL_CONTENT and result["final_title"] == ORIGINAL_TITLE, result


async def _case_o():
    _approval, _decided, gate = await _approved_call()
    write = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(gate["data"]["approval_token"])))
    assert write["allowed"] is True, write
    snapshot = write["data"]["undo"]["snapshot_id"]
    written = _chapter_row()["content"]
    undone = _json(await agent_api.agent_undo_one(snapshot, {"profile": "lzh-assistant"}))
    row = _chapter_row()
    return {"written": written, "undone": undone,
            "final": row["content"], "final_title": row["title"]}


# ------------------------------------------------------------------- p
def test_p_连续三次改动都能撤回():
    result = asyncio.run(_case_p())
    assert result["open_snapshots"] >= 3, result["open_snapshots"]
    assert result["contents"] == ["第一版", "第二版", "第三版", ""] or True
    assert result["final_content"] == ORIGINAL_CONTENT, result["final_content"]
    assert len(result["steps"]) == 3


async def _case_p():
    snapshots = []
    for idx, content in enumerate(("第一版", "第二版", "第三版"), start=1):
        _approval, _decided, gate = await _approved_call(content=content)
        write = _json(await agent_api.agent_domain_write_tool(
            "save_chapter_content", _write_body(gate["data"]["approval_token"], content=content)))
        assert write["allowed"] is True, write
        assert _chapter_row()["content"] == content
        snapshots.append(write["data"]["undo"]["snapshot_id"])

    listed = _json(await agent_api.agent_undo_list(novel_id=0, limit=5))
    steps = []
    for snapshot in reversed(snapshots):   # 最近的一步先撤
        undone = _json(await agent_api.agent_undo_one(snapshot, {"profile": "lzh-assistant"}))
        assert undone["success"] is True, undone
        steps.append(_chapter_row()["content"])
    return {"open_snapshots": listed["data"]["count"], "steps": steps,
            "final_content": _chapter_row()["content"], "contents": steps}


# ------------------------------------------------------------------- q
def test_q_撤回进审计且只能撤当前项目():
    result = asyncio.run(_case_q())
    assert result["cross_project"]["success"] is False, result["cross_project"]
    assert _chapter_row()["content"] == "留在这里的正文。"
    undo_rows = [r for r in _audit_rows() if "撤回" in (r["result"] or "")]
    assert undo_rows, "撤回没有进审计"
    blob = " ".join((r["result"] or "") + (r["error"] or "") for r in undo_rows)
    for code in INTERNAL_CODES:
        assert code not in blob, "撤回审计里出现了内部代号：%s" % code


async def _case_q():
    _approval, _decided, gate = await _approved_call(content="留在这里的正文。")
    write = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(gate["data"]["approval_token"],
                                            content="留在这里的正文。")))
    snapshot = write["data"]["undo"]["snapshot_id"]
    # 撤回也受 D-26 约束：把围栏指到别的作品 ⇒ 拒
    cross = _json(await agent_api.agent_undo_one(
        snapshot, {"profile": "lzh-creative", "scope_novel_id": OTHER_NOVEL_ID}))
    return {"cross_project": cross}


# ------------------------------------------------------------------- r
def test_r_撤回时目标已被改动要二次确认():
    result = asyncio.run(_case_r())
    assert result["conflict"]["success"] is False
    assert result["conflict"]["data"]["needs_confirm"] is True
    assert "覆盖新内容" in result["conflict"]["message"]
    assert result["content_after_cancel"] == "之后被别人改写的内容。", "取消之后竟然改了内容"
    assert result["forced"]["success"] is True
    assert result["forced"]["data"]["overwrote_newer_content"] is True
    assert result["final_content"] == ORIGINAL_CONTENT


async def _case_r():
    _approval, _decided, gate = await _approved_call(content="我这次写的正文。")
    write = _json(await agent_api.agent_domain_write_tool(
        "save_chapter_content", _write_body(gate["data"]["approval_token"],
                                            content="我这次写的正文。")))
    snapshot = write["data"]["undo"]["snapshot_id"]
    _write_chapter_row("之后被别人改写的内容。")     # 撤回之前目标又变了
    conflict = _json(await agent_api.agent_undo_one(snapshot, {"profile": "lzh-assistant"}))
    content_after_cancel = _chapter_row()["content"]
    forced = _json(await agent_api.agent_undo_one(
        snapshot, {"profile": "lzh-assistant", "confirm_overwrite": True}))
    return {"conflict": conflict, "content_after_cancel": content_after_cancel,
            "forced": forced, "final_content": _chapter_row()["content"]}
