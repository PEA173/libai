"""T-180：拒绝消息不回显内部名词（内部码 / 枚举名 / 端点名 / HTTP 状态码）。

真实回归现场（T-179 实测原文）：门禁拒绝写工具时，用户与模型看到的是
「该调用需要确认，DSH 侧无法完成确认，已拒绝：write_needs_approval」——
内部结论码 write_needs_approval 被拼进了人话。

现在的契约（本文件断言的就是它）：
  1. message 只留人话，正则上不含任何内部名词；
  2. 内部码仍在**结构化字段**里（data.code / data.reason_code / data.reason），信息没丢；
  3. 内部码同时进日志（可 grep 得到），排障不靠猜。
"""
from __future__ import annotations

import logging
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.agent import _gate_denial, agent_router
from app.core import agent_runtime as ar

# 「内部名词」的机器判据：任一命中即视为把内部东西漏给了使用者/模型
INTERNAL_PATTERNS = (
    (r"[a-z][a-z0-9]*_[a-z0-9_]+", "内部码（snake_case）"),
    (r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", "枚举名（UPPER_SNAKE）"),
    (r"/api/", "端点路径"),
    (r"\b[1-5]\d\d\b", "HTTP 状态码"),
    (r"\b(?:authorize|deny|confirm_sse|confirm_trust_dialog|execute|mock)\b", "枚举值"),
    (r"DSH", "内核名"),
)


def _leaked(message: str) -> list:
    """消息里命中的内部名词（空列表 = 干净）。"""
    return [why for pattern, why in INTERNAL_PATTERNS if re.search(pattern, message or "")]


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


def _verdict(action_name: str, *, reason: str = "", error=None):
    return SimpleNamespace(
        action=getattr(ar.AuthAction, action_name),
        reason=reason,
        error=error,
        permission_level="READ",
    )


# ---------------------------------------------------------------- a. 消息不含内部名词
def test_a1_写工具需确认时消息只有人话(client, monkeypatch):
    """T-179 原现场：reason 就是内部码 write_needs_approval。"""
    monkeypatch.setattr(ar, "authorize_tool", _fake("CONFIRM_TRUST_DIALOG", reason="write_needs_approval"))
    body = client.post("/api/agent/authorize", json={"tool": "save_chapter_content"}).json()
    assert body["allowed"] is False
    assert body["message"] == "这一步需要你确认后才能执行"
    assert _leaked(body["message"]) == [], "message 里还有内部名词: %r" % (_leaked(body["message"]),)


def test_a2_策略拒绝时消息只有人话(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("DENY", reason="permission_blocked"))
    body = client.post("/api/agent/authorize", json={"tool": "delete_novel"}).json()
    assert body["message"] == "这一步没有通过检查，未执行"
    assert _leaked(body["message"]) == []


def test_a3_门禁给出结构化错误时消息也不回显码与档位名(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("DENY", error={
        "code": "tier_denied",
        "message": "该工具属于更高档（创作（creative）），全局（global）只能在自身上限内收窄",
        "data": {"tool": "web_search"},
    }))
    body = client.post("/api/agent/authorize", json={"tool": "web_search"}).json()
    assert body["message"] == "这一步没有通过检查，未执行"
    assert _leaked(body["message"]) == []
    assert "tier_denied" not in body["message"]
    assert "creative" not in body["message"]


def test_a4_门禁异常时消息不含异常原文与端点(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("gate exploded at /api/agent/authorize")
    monkeypatch.setattr(ar, "authorize_tool", boom)
    body = client.post("/api/agent/authorize", json={"tool": "query_novels"}).json()
    assert body["message"] == "这一步没有通过检查，未执行"
    assert _leaked(body["message"]) == []


def test_a5_领域工具门禁拒绝的消息同样只有人话():
    """_gate_denial 是 /api/agent/tools/{tool} 的拒绝文案源，契约与 authorize 一致。"""
    code, message, _raw = _gate_denial(_verdict("DENY", reason="write_needs_approval"))
    assert code == "not_allowed"
    assert _leaked(message) == []
    assert code, "结构化 code 不能为空（下游 error_code 依赖它）"


# ------------------------------------------------- b. 结构化字段里仍能查到该 code
def test_b1_拒绝码留在结构化字段里可诊断(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("CONFIRM_TRUST_DIALOG", reason="write_needs_approval"))
    body = client.post("/api/agent/authorize", json={"tool": "save_chapter_content"}).json()
    assert body["data"]["reason_code"] == "write_needs_approval"
    # 结构化字段沿用历史形态（"AuthAction.CONFIRM_TRUST_DIALOG"）—— 它不上屏，只供诊断
    assert "CONFIRM_TRUST_DIALOG" in body["data"]["action"]
    assert body["data"]["tool"] == "save_chapter_content"


def test_b2_结构化错误码与原因进data而非message(client, monkeypatch):
    monkeypatch.setattr(ar, "authorize_tool", _fake("DENY", error={
        "code": "access_mode_denied",
        "message": "当前权限档为仅可查看",
        "data": {"access_mode": "read_only"},
    }))
    body = client.post("/api/agent/authorize", json={"tool": "save_chapter_content"}).json()
    assert body["data"]["code"] == "access_mode_denied"
    assert body["data"]["reason"] == "当前权限档为仅可查看"
    assert body["data"]["detail"] == {"access_mode": "read_only"}


def test_b3_领域工具门禁拒绝把技术原文当第三项交回():
    code, message, raw = _gate_denial(_verdict("DENY", error={
        "code": "access_mode_denied",
        "message": "该工具属于更高档（创作（creative））",
    }))
    assert code == "access_mode_denied"
    assert message == "这一步没有通过检查，未执行"
    assert raw == "该工具属于更高档（创作（creative））", "技术原文必须能进 data/审计，信息不许丢"


# ---------------------------------------------------------------- c. 日志里有该 code
def test_c1_拒绝码进日志(client, monkeypatch, caplog):
    monkeypatch.setattr(ar, "authorize_tool", _fake("CONFIRM_TRUST_DIALOG", reason="write_needs_approval"))
    with caplog.at_level(logging.WARNING, logger="app.api.agent"):
        client.post("/api/agent/authorize", json={"tool": "save_chapter_content"})
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.api.agent")
    assert "write_needs_approval" in text, "日志里没找到内部码: %r" % (text,)


def test_c2_结构化错误码进日志(client, monkeypatch, caplog):
    monkeypatch.setattr(ar, "authorize_tool", _fake("DENY", error={
        "code": "access_mode_denied", "message": "当前权限档为仅可查看",
    }))
    with caplog.at_level(logging.WARNING, logger="app.api.agent"):
        client.post("/api/agent/authorize", json={"tool": "save_chapter_content"})
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.api.agent")
    assert "access_mode_denied" in text, "日志里没找到结构化错误码: %r" % (text,)
