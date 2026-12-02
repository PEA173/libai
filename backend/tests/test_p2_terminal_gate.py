# -*- coding: utf-8 -*-
"""P2-1 持久终端：六个内核原生工具的门禁登记与三档裁决。

为什么必须钉死：工具能否被模型看到由内核 bundle 决定，但**能不能执行**由
``/api/agent/authorize`` 说了算。KERNEL_TOOL_METADATA 漏登一个名字，那个工具就会
在运行时被 fail-closed 拒掉，界面却还是显示它 —— 正是 P2-1 最容易回归的地方。

裁决口径（用户拍板）：只读动作自动放行；写动作在免确认档放行但逐条留审计；
低档一律拒绝；未登记的门禁身份一律拒绝。
"""
from __future__ import annotations

import json

import pytest

from app.api import agent
from app.core import ai_write_permission

READ_TOOLS = ("terminal_list", "terminal_read")
WRITE_TOOLS = ("terminal_open", "terminal_send", "terminal_signal", "terminal_close")
ALL_TOOLS = READ_TOOLS + WRITE_TOOLS
LOW_TIER_PROFILES = ("lzh-incubate", "lzh-creative")


def _body(resp):
    if hasattr(resp, "body"):
        return json.loads(bytes(resp.body).decode("utf-8"))
    return resp


async def _authorize(tool: str, profile: str) -> dict:
    return _body(await agent.authorize_tool_call({
        "tool": tool,
        "profile": profile,
        "source": "kernel",
        "session_id": "pytest-p2-terminal",
        "novel_id": "1781047930980",
        "arguments": {"sessionId": "probe", "text": "echo hi"},
    }))


@pytest.mark.parametrize("tool", ALL_TOOLS)
def test_六个终端工具全部登记在内核门禁元数据(tool):
    assert tool in agent.KERNEL_TOOL_METADATA, f"{tool} 没登记 ⇒ 运行时必被 fail-closed 拒掉"


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_列出与读输出是只读(tool):
    assert agent.KERNEL_TOOL_METADATA[tool][0] == "READ"


@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_打开发送信号关闭是写(tool):
    assert agent.KERNEL_TOOL_METADATA[tool][0] == "WRITE"


@pytest.mark.parametrize("profile", LOW_TIER_PROFILES)
@pytest.mark.parametrize("tool", ALL_TOOLS)
async def test_低档一律拒绝终端工具(profile, tool):
    out = await _authorize(tool, profile)
    assert out.get("allowed") is False
    # 档位拒绝走 err 分支：机器码在 data.code（不是 reason_code）
    assert (out.get("data") or {}).get("code") == "tier_denied"


async def test_未登记的门禁身份拒绝():
    out = await _authorize("terminal_list", "lzh-brain-full")
    assert out.get("allowed") is False
    assert (out.get("data") or {}).get("reason_code") == "unknown_profile"


@pytest.mark.parametrize("tool", READ_TOOLS)
async def test_全局助手档只读动作自动放行(tool):
    out = await _authorize(tool, "lzh-assistant")
    assert out.get("allowed") is True
    data = out.get("data") or {}
    assert data.get("permission_level") == "READ"
    assert data.get("reason") == "permission_ok"


@pytest.mark.parametrize("tool", WRITE_TOOLS)
async def test_免确认档写动作放行且带审计口径(tool, monkeypatch):
    async def _auto():
        return ai_write_permission.MODE_AUTO

    monkeypatch.setattr(ai_write_permission, "get_mode", _auto)
    out = await _authorize(tool, "lzh-assistant")
    assert out.get("allowed") is True
    data = out.get("data") or {}
    assert data.get("permission_level") == "WRITE"
    # verdict 是 T-461 写权限裁决通道独有的顶层字段：有它就证明这一步真的
    # 走过了 decide_write（落审计），不是被某条旁路直接放行。
    assert out.get("verdict"), "写动作必须留下可判定的裁决码"


@pytest.mark.parametrize("tool", WRITE_TOOLS)
async def test_只读档写动作被拒(tool, monkeypatch):
    async def _ro():
        return ai_write_permission.MODE_READ_ONLY

    monkeypatch.setattr(ai_write_permission, "get_mode", _ro)
    out = await _authorize(tool, "lzh-assistant")
    assert out.get("allowed") is False
