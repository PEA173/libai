"""P0-7：todo / goal / schedule 工具的投影（DshStateTracker）。

只钉投影，不钉权限与执行：
  · todo_write 入参就是全量清单，投影一次即可；
  · goal 结果 JSON ``{goal:...|null}`` → 前端目标状态；
  · schedule_list/create/update/delete 结果 JSON → 提醒列表。
"""
from __future__ import annotations

import json

from app.core.dsh_bridge import DshStateTracker, map_dsh_ndjson


def _call(tool: str, call_id: str, args: dict) -> dict:
    return {"type": "tool_call", "tool": tool, "tool_call_id": call_id, "arguments": args}


def _result(call_id: str, payload, *, tool: str = "", status: str = "done") -> dict:
    return {
        "type": "tool_result",
        "tool_call_id": call_id,
        "tool": tool,
        "status": status,
        "result": payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
    }


def test_todo_write_投影全量清单与计数():
    tracker = DshStateTracker()
    events = tracker.feed(_call("todo_write", "c1", {"todos": [
        {"content": "读大纲", "status": "completed"},
        {"content": "写第一章", "status": "in_progress"},
        {"content": "自检", "status": "pending"},
    ]}))
    assert events == [{
        "type": "todo",
        "todos": [
            {"content": "读大纲", "status": "completed"},
            {"content": "写第一章", "status": "in_progress"},
            {"content": "自检", "status": "pending"},
        ],
        "counts": {"pending": 1, "inProgress": 1, "completed": 1},
    }]


def test_goal_创建中到真实状态():
    tracker = DshStateTracker()
    pending = tracker.feed(_call("create_goal", "c2", {"objective": "完成第一章并自检"}))
    assert pending[0]["type"] == "goal" and pending[0]["pending"] is True
    assert pending[0]["objective"] == "完成第一章并自检"

    goal_events = tracker.feed(_result("c2", {"goal": {
        "id": "g-1", "revision": 1, "objective": "完成第一章并自检",
        "phase": "active", "roundsStarted": 0, "maxGoalRounds": 12,
    }}, tool="create_goal"))
    assert goal_events == [{"type": "goal", "goal": {
        "id": "g-1", "revision": 1, "objective": "完成第一章并自检",
        "phase": "active", "roundsStarted": 0, "maxGoalRounds": 12,
    }}]


def test_goal_读取为空时清空():
    tracker = DshStateTracker()
    tracker.feed(_call("get_goal", "c3", {}))
    events = tracker.feed(_result("c3", {"goal": None}))
    assert events == [{"type": "goal", "goal": None}]


def test_schedule_列表创建与删除():
    tracker = DshStateTracker()
    tracker.feed(_call("schedule_list", "c4", {}))
    listed = tracker.feed(_result("c4", [
        {"id": "s-1", "title": "每日复盘", "prompt": "复盘昨天的稿子",
         "scheduledAt": "2026-11-09T09:00:00+08:00", "state": "scheduled",
         "deliveryMode": "host", "kind": "daily", "time": "09:00", "timeZone": "Asia/Shanghai"},
        {"id": "s-2", "title": "周报", "prompt": "整理本周进度",
         "scheduledAt": "2026-11-10T09:00:00+08:00", "state": "scheduled",
         "deliveryMode": "host", "kind": "weekly"},
    ]))
    assert listed[0]["type"] == "schedule" and listed[0]["action"] == "list"
    assert [item["id"] for item in listed[0]["items"]] == ["s-1", "s-2"]
    assert listed[0]["items"][0]["title"] == "每日复盘"

    tracker.feed(_call("schedule_create", "c5", {"title": "新提醒", "prompt": "喝水", "every_seconds": 3600}))
    created = tracker.feed(_result("c5", {
        "id": "s-3", "title": "新提醒", "prompt": "喝水",
        "scheduledAt": "2026-11-08T12:00:00+08:00", "state": "scheduled",
        "deliveryMode": "host", "kind": "every", "everySeconds": 3600,
    }, tool="schedule_create"))
    assert created[0]["action"] == "create" and created[0]["item"]["id"] == "s-3"

    tracker.feed(_call("schedule_delete", "c6", {"id": "s-1"}))
    deleted = tracker.feed(_result("c6", {"id": "s-1"}, tool="schedule_delete"))
    assert deleted == [{"type": "schedule", "action": "delete", "items": [],
                        "item": None, "id": "s-1"}]


def test_失败结果不投影():
    tracker = DshStateTracker()
    tracker.feed(_call("schedule_create", "c7", {"title": "x", "prompt": "y"}))
    assert tracker.feed(_result("c7", {"code": "invalid_rule", "message": "时间写法不对"},
                                tool="schedule_create", status="error")) == []


def test_无关工具不投影():
    tracker = DshStateTracker()
    assert tracker.feed(_call("read", "c8", {"file_path": "a.md"})) == []
    assert tracker.feed(_result("c8", "文件内容", tool="read")) == []


def test_map_dsh_ndjson_带出状态事件():
    ndjson = "\n".join([
        json.dumps(_call("todo_write", "c9", {"todos": [
            {"content": "读大纲", "status": "in_progress"},
        ]}), ensure_ascii=False),
        json.dumps({"type": "final", "text": "好"}, ensure_ascii=False),
    ])
    events = map_dsh_ndjson(ndjson)
    assert any(event["type"] == "todo" for event in events), events
    assert events[-1]["type"] == "done"
