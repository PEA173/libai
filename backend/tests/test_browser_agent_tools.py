"""全局 AI 必须能看见内置浏览器工具。

P1-6 之后，浏览器动作面按权限拆成两张名单（同一份交互实现不能同时挂在两个面上）：
  · 只读面 ASSISTANT_TOOL_NAMES：open / read / tabs / snapshot / assert / observe / extract / screenshot
  · 写面 ASSISTANT_WRITE_TOOL_NAMES：act / interact（点击/输入/回车可能触发提交或下载）
判据仍然是"助手通道能看见这些工具"，只是 act/interact 走确认门那一侧。
"""
from __future__ import annotations

from app.core.assistant_tool_loop import ASSISTANT_TOOL_NAMES, ASSISTANT_WRITE_TOOL_NAMES


def test_browser_tools_are_in_assistant_whitelist():
    required_read = {
        "browser.open_url",
        "browser.read_page",
        "browser.list_tabs",
        "browser.close_tab",
        "browser.snapshot",
        "browser.extract",
        "browser.observe",
        "browser.screenshot",
    }
    missing = required_read.difference(ASSISTANT_TOOL_NAMES)
    assert not missing, f"missing browser tools: {sorted(missing)}"


def test_browser_action_tools_are_on_write_face():
    required_write = {"browser.act", "browser.interact"}
    missing = required_write.difference(ASSISTANT_WRITE_TOOL_NAMES)
    assert not missing, f"浏览器动作面必须走写面（确认门）: {sorted(missing)}"
    overlap = required_write & set(ASSISTANT_TOOL_NAMES)
    assert not overlap, f"动作面不许同时挂在只读面（会绕过确认门）: {sorted(overlap)}"
