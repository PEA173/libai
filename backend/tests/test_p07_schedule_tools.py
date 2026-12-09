"""P0-7 闭环：产品侧定时提醒工具 + 网关投影 + 到期领取。

背景（必须记住的事实）：headless 内核**没有** schedule_* —— `tool-schedule`
依赖 host 服务，只 insert 条目不注册工具。所以产品侧用 `lzh_schedule_*`
补位，经 P0-1 网关（`lzh_tools_call`）暴露给模型；`DshStateTracker` 把外壳
拆开，投影成与内核 schedule_* 同形的 `schedule` 事件。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.core import paths, schedule_tools
from app.core.dsh_bridge import DshStateTracker


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    return tmp_path / "schedule_tasks.json"


def _iso_after(seconds: int) -> str:
    return (datetime.now().astimezone() + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _call(inner: str, call_id: str, args: dict) -> dict:
    return {
        "type": "tool_call",
        "tool": "lzh_tools_call",
        "tool_call_id": call_id,
        "arguments": {"tool": inner, "arguments": args},
    }


def _result(call_id: str, inner_result, *, success: bool = True, status: str = "done") -> dict:
    return {
        "type": "tool_result",
        "tool": "lzh_tools_call",
        "tool_call_id": call_id,
        "status": status,
        "result": json.dumps({
            "code": 0,
            "success": success,
            "allowed": True,
            "data": {
                "tool": "lzh_schedule_create",
                "result": inner_result,
            },
        }, ensure_ascii=False),
    }


def test_创建列表删除按会话隔离(store):
    created = schedule_tools.create_task(
        prompt="复盘昨天的稿子", title="每日复盘",
        scheduled_at=_iso_after(3600), session_id="chat-a",
    )
    assert created["success"] is True
    item = created["item"]
    assert item["state"] == "pending" and item["kind"] == "once"

    other = schedule_tools.list_tasks("chat-b")
    assert other["count"] == 0, "一个会话不能看到另一个会话的提醒"

    listed = schedule_tools.list_tasks("chat-a")
    assert listed["count"] == 1 and listed["items"][0]["id"] == item["id"]

    # 另一个会话不能删它
    denied = schedule_tools.delete_task(item["id"], session_id="chat-b")
    assert denied["success"] is False

    deleted = schedule_tools.delete_task(item["id"], session_id="chat-a")
    assert deleted["success"] is True
    assert schedule_tools.list_tasks("chat-a")["count"] == 0

    # 落盘是原子保存的 JSON，不是内存态
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["version"] == 1 and isinstance(saved["tasks"], list)


def test_工具schema的camelCase参数可以直接传(store):
    """真实模型按 schema 传 scheduledAt/everySeconds；实现必须收，不能 TypeError。"""
    created = schedule_tools.create_task(
        prompt="喝水", title="提醒", session_id="chat-a",
        **{"scheduledAt": _iso_after(3600), "everySeconds": 7200},
    )
    assert created["success"] is True
    assert created["item"]["everySeconds"] == 7200

    updated = schedule_tools.update_task(
        id=created["item"]["id"], session_id="chat-a",
        **{"scheduledAt": _iso_after(7200)},
    )
    assert updated["success"] is True
    assert updated["item"]["scheduledAt"].startswith(_iso_after(7200)[:16])


def test_网关路径无会话标识时落全局桶并可被任意会话领取(store):
    """headless 常驻内核拿不到产品会话 id：提醒必须落全局桶，否则读写全失败。"""
    created = schedule_tools.create_task(
        prompt="起床喝水", title="全局提醒", scheduled_at=_iso_after(60),
    )
    assert created["success"] is True
    item = created["item"]
    assert schedule_tools.list_tasks("")["count"] == 1
    assert schedule_tools.list_tasks("chat-any")["count"] == 1

    saved = json.loads(store.read_text(encoding="utf-8"))
    for task in saved["tasks"]:
        task["scheduledAt"] = _iso_after(-1)
    store.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    claimed = schedule_tools.claim_due("chat-any")
    assert [x["id"] for x in claimed] == [item["id"]]
    assert schedule_tools.list_tasks("chat-any")["items"][0]["state"] == "delivered"


def test_时间写法校验不硬猜(store):
    bad = schedule_tools.create_task(prompt="喝水", scheduled_at="明天早上", session_id="chat-a")
    assert bad["success"] is False
    assert "ISO 8601" in bad["error"]

    past = schedule_tools.create_task(prompt="喝水", scheduled_at=_iso_after(-60), session_id="chat-a")
    assert past["success"] is False and "已经过去" in past["error"]


def test_到期领取一次性标记delivered_重复推进下一次(store):
    past = schedule_tools.create_task(
        prompt="交稿", scheduled_at=_iso_after(-5), session_id="chat-a",
    )
    assert past["success"] is False, "一次性提醒不允许创建在过去的时间"

    one_off = schedule_tools.create_task(
        prompt="交稿", scheduled_at=_iso_after(120), session_id="chat-a",
    )
    assert one_off["success"] is True
    oid = one_off["item"]["id"]

    # 到期由时间推进产生：把落盘时间改到过去（模拟时间走过去了）
    saved = json.loads(store.read_text(encoding="utf-8"))
    for task in saved["tasks"]:
        if task["id"] == oid:
            task["scheduledAt"] = _iso_after(-1)
    store.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    # 重复提醒：给 everySeconds，初始时间可以落在过去（立刻到期）
    recurring = schedule_tools.create_task(
        prompt="喝水", every_seconds=3600, scheduled_at=_iso_after(-5), session_id="chat-a",
    )
    assert recurring["success"] is True
    rid = recurring["item"]["id"]

    claimed = schedule_tools.claim_due("chat-a")
    assert {item["id"] for item in claimed} == {oid, rid}

    items = schedule_tools.list_tasks("chat-a")["items"]
    by_id = {item["id"]: item for item in items}
    assert by_id[oid]["state"] == "delivered", "一次性提醒领取后标记 delivered"
    assert by_id[rid]["state"] == "pending", "重复提醒领取后仍应 pending"
    assert by_id[rid]["deliveryCount"] == 1
    assert by_id[rid]["scheduledAt"] > _iso_after(0)

    assert schedule_tools.claim_due("chat-a") == [], "未到点不重复投递"
    assert schedule_tools.claim_due("chat-b") == [], "别的会话领不到"


def test_通知轮询可领取全部会话且不重复(store):
    a = schedule_tools.create_task(prompt="A 的提醒", scheduled_at=_iso_after(60), session_id="chat-a")
    b = schedule_tools.create_task(prompt="B 的提醒", scheduled_at=_iso_after(60), session_id="chat-b")
    assert a["success"] and b["success"]
    saved = json.loads(store.read_text(encoding="utf-8"))
    for task in saved["tasks"]:
        task["scheduledAt"] = _iso_after(-1)
    store.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    claimed = schedule_tools.claim_due("chat-a", include_all_sessions=True)
    assert {item["id"] for item in claimed} == {a["item"]["id"], b["item"]["id"]}
    by_id = {item["id"]: item for item in claimed}
    assert by_id[b["item"]["id"]]["session_id"] == "chat-b"
    assert schedule_tools.claim_due("chat-a", include_all_sessions=True) == []


def test_tracker_识别网关内层schedule调用():
    tracker = DshStateTracker()
    pending = tracker.feed(_call("lzh_schedule_create", "c1", {
        "title": "新提醒", "prompt": "喝水",
        "scheduledAt": "2026-11-09T09:00:00+08:00",
    }))
    assert pending == [{
        "type": "schedule", "action": "create", "pending": True,
        "item": None, "items": [], "title": "新提醒", "prompt": "喝水",
    }]

    created = tracker.feed(_result("c1", {
        "success": True,
        "item": {
            "id": "sch_1", "title": "新提醒", "prompt": "喝水",
            "scheduledAt": "2026-11-09T09:00:00+08:00",
            "state": "pending", "kind": "once",
        },
    }))
    assert created == [{
        "type": "schedule", "action": "create", "items": [],
        "item": {
            "id": "sch_1", "title": "新提醒", "prompt": "喝水",
            "scheduledAt": "2026-11-09T09:00:00+08:00",
            "state": "pending", "kind": "once",
        },
        "id": "sch_1",
    }]


def test_tracker_网关列表与删除():
    tracker = DshStateTracker()
    tracker.feed(_call("lzh_schedule_list", "c2", {}))
    listed = tracker.feed(_result("c2", {
        "success": True, "count": 1,
        "items": [{
            "id": "sch_1", "title": "每日复盘", "prompt": "复盘昨天的稿子",
            "scheduledAt": "2026-11-09T09:00:00+08:00",
            "state": "pending", "kind": "every", "everySeconds": 86400,
        }],
    }))
    assert listed[0]["action"] == "list"
    assert listed[0]["items"][0]["id"] == "sch_1"

    tracker.feed(_call("lzh_schedule_delete", "c3", {"id": "sch_1"}))
    deleted = tracker.feed(_result("c3", {"success": True, "id": "sch_1"}))
    assert deleted == [{
        "type": "schedule", "action": "delete", "items": [],
        "item": None, "id": "sch_1",
    }]


def test_tracker_网关失败不投影():
    tracker = DshStateTracker()
    tracker.feed(_call("lzh_schedule_create", "c4", {"prompt": "喝水"}))
    assert tracker.feed(_result(
        "c4", {"success": False, "error": "时间写法无法识别"},
        success=False, status="error",
    )) == []


@pytest.mark.asyncio
async def test_DSH流式开跑前投递到期提醒(store, tmp_path, monkeypatch):
    """到期提醒必须真的进入本轮 prompt 并下发 schedule 事件，而不是只存不投。"""
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))
    sid = "chat-p07-deliver"
    created = schedule_tools.create_task(
        prompt="复盘昨天的稿子", title="每日复盘",
        scheduled_at=_iso_after(60), session_id=sid,
    )
    assert created["success"] is True
    saved = json.loads(store.read_text(encoding="utf-8"))
    for task in saved["tasks"]:
        task["scheduledAt"] = _iso_after(-1)
    store.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    captured: dict = {}

    async def fake_stream(prompt, **kwargs):
        captured["prompt"] = prompt
        yield {"type": "content", "content": "提醒已到点：每日复盘。"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-p07",
               "elapsed_s": 1.0, "attempts": ()}

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)

    response = await ai_api._ai_chat_stream_core({
        "messages": [{"role": "user", "content": "在吗"}],
        "session_id": sid,
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    assert "已到点的定时提醒" in captured["prompt"]
    assert "每日复盘" in captured["prompt"]
    assert '"type": "schedule"' in body
    items = schedule_tools.list_tasks(sid)["items"]
    assert items and items[0]["state"] == "delivered"


def test_注册表登记与网关会话参数可见():
    from app.core.agent_tool_registry import AgentToolRegistry

    schedule_tools.register_schedule_tools()
    metas = {m["name"]: m for m in AgentToolRegistry.get_all_tools_metadata()}
    for name in ("lzh_schedule_list", "lzh_schedule_create",
                 "lzh_schedule_update", "lzh_schedule_delete"):
        assert name in metas, name
    assert metas["lzh_schedule_list"]["permission_level"] == "READ"
    assert metas["lzh_schedule_create"]["permission_level"] == "WRITE"
    assert AgentToolRegistry.accepts_argument("lzh_schedule_create", "session_id") is True
    assert AgentToolRegistry.accepts_argument("novels.list", "session_id") is False
