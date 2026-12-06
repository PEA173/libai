"""T-043：工具调用门禁端点 /api/agent/authorize。

只测端点契约：profile→tier 映射（tier 不来自请求体）、放行/拒绝/需确认三态、
门禁异常 fail-closed。**不测门禁本身**（那由 test_access_mode / test_agent_tier_runtime_gate 覆盖）。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.agent import agent_router
from app.core import agent_runtime as ar


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(agent_router, prefix="/api/agent")
    return TestClient(mini)


def _fake(action_name: str, *, reason: str = "", error=None):
    def _call(tool_name, ctx, **kwargs):
        res = ar.AuthResult(action=getattr(ar.AuthAction, action_name), reason=reason)
        res.error = error
        return res
    return _call


def test_缺少tool返回400(client):
    r = client.post("/api/agent/authorize", json={})
    assert r.status_code == 400
    body = r.json()
    assert body["allowed"] is False and body["code"] == 400


def test_未登记profile按拒绝处理(client):
    r = client.post("/api/agent/authorize", json={"tool": "query_novels", "profile": "whatever"})
    assert r.status_code == 403
    body = r.json()
    assert body["allowed"] is False
    assert body["data"]["profile"] == "whatever"
    # T-180：profile 名是内部标识 —— 不在 message 里回显
    assert body["message"] == "这一步没有通过检查，未执行"
    assert body["data"]["reason_code"] == "unknown_profile"


def test_放行时返回tier且不采信请求体里的tier(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("EXECUTE", reason="ok"))
    r = client.post("/api/agent/authorize", json={
        "tool": "query_novels", "profile": "lzh-creative",
        "tier": "global",           # 请求体越权尝试，必须被忽略
    })
    assert r.status_code == 200
    body = r.json()
    assert body["allowed"] is True
    assert body["data"]["tier"] == "creative", "tier 必须来自 profile 映射，不能来自请求体"


def test_权限档拒绝时透出结构化原因(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("DENY", error={
        "code": "access_mode_denied",
        "message": "当前权限档为仅可查看",
        "data": {"access_mode": "read_only"},
    }))
    r = client.post("/api/agent/authorize", json={"tool": "save_chapter_content"})
    body = r.json()
    assert r.status_code == 200
    assert body["allowed"] is False
    assert body["data"]["code"] == "access_mode_denied"
    # T-180：技术原因只进结构化字段，message 只留人话（不回显内部码/枚举名）
    assert body["data"]["reason"] == "当前权限档为仅可查看"
    assert body["message"] == "这一步没有通过检查，未执行"


def test_需要确认时不放行(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("CONFIRM_TRUST_DIALOG", reason="需要信任确认"))
    body = client.post("/api/agent/authorize", json={"tool": "file_write"}).json()
    assert body["allowed"] is False
    assert body["message"] == "这一步需要你确认后才能执行"
    # 内部结论码仍在结构化字段里（这里 reason 是门禁给的人话，故另存 reason_code）
    assert body["data"]["reason_code"] == "需要信任确认"


def test_门禁自身异常时fail_closed(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("gate exploded")
    monkeypatch.setattr(ar, "authorize_tool", boom)
    r = client.post("/api/agent/authorize", json={"tool": "query_novels"})
    assert r.status_code == 500
    body = r.json()
    assert body["allowed"] is False
    # T-180：异常原文（内含类型/消息）只进 data.exception 与日志
    assert body["message"] == "这一步没有通过检查，未执行"
    assert "gate exploded" in body["data"]["exception"]


def test_authorize_receives_real_arguments(client, monkeypatch):
    captured = {}

    def _capture(tool_name, ctx, **kwargs):
        captured["tool"] = tool_name
        captured["session_id"] = ctx.session_id
        captured["arguments"] = kwargs.get("arguments")
        return ar.AuthResult(action=ar.AuthAction.EXECUTE, reason="ok")

    monkeypatch.setattr(ar, "authorize_tool", _capture)
    response = client.post("/api/agent/authorize", json={
        "tool": "file_write",
        "profile": "lzh-assistant",
        "session_id": "chat-real-args",
        "arguments": {"path": "chapter.md", "content": "正文", "create_new": True},
    })
    assert response.status_code == 200, response.text
    assert captured["session_id"] == "chat-real-args"
    assert captured["arguments"] == {
        "path": "chapter.md", "content": "正文", "create_new": True,
    }


def test_三个profile各自映射到正确档位(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("EXECUTE"))
    for profile, tier in (("lzh-assistant", "global"), ("lzh-incubate", "incubation"),
                          ("lzh-creative", "creative")):
        body = client.post("/api/agent/authorize", json={"tool": "x", "profile": profile}).json()
        assert body["data"]["tier"] == tier, profile
