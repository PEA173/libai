"""外来工具调用语法的识别与处置（真实事故回归）

**事故**：2026-10-19 / 10-21 两份用户导出的真实对话记录里，接进来的模型把**别的 agent
宿主**的工具协议当纯文本吐了出来：
  - `<tool_call>` + `{"name": "bash", "arguments": {"command": "dsh plugin --profile web list"}}`
  - `<invoke name="bash"><parameter name="command">ls -la</parameter></invoke>`
  - `「function_call」` 噪声行、`</function_calls>` 残尾
本解析器当时只认自家的 `<action name="...">`，于是：
  1. 这些语法**一字不改地进了最终回答** —— 用户看到一屏 tool 语法，拿不到任何答案；
  2. 因为「没识别到工具调用」，循环判定本轮完成 —— 用户追问「修好了吗？」只会再来一屏；
  3. 两份记录里模型一共吐了几十条这样的假调用，用户的问题（修复插件 / 修复 MCP）始终没被回答。

本文件用**记录里的真实文本**钉住修复。
"""
import pytest

from app.core.react_action_parser import (
    clean_react_content,
    detect_foreign_tool_syntax,
    map_tool_alias,
    parse_react_actions,
)

# 摘自 AI对话记录_2026-10-21.md 第 19-21 行（原样保留，含「function_call」噪声）
REAL_TOOL_CALL_10_21 = '''我来帮你排查和修复 whale-girl 插件的问题。先收集当前状态信息。

<tool_call>
「function_call」
{"name": "bash", "arguments": {"command": "dsh plugin --profile web list 2>&1 | grep -A5 -i whale"}}
<tool_call>
「function_call」
{"name": "bash", "arguments": {"command": "cat ~/.config/dsh/plugins/web/whale-girl/package.json"}}
'''

# 摘自 AI对话记录_2026-10-19.md 第 257-261 行（残缺的 XML 残尾）
REAL_INVOKE_TAIL_10_19 = '''<tool_call>
「function_FUNCTION_CALL_OUTPUT_PLACEHOLDER"}
</function_calls>
<invoke name="bash">
<parameter name="command">ls -la /tmp/mcp_server/</parameter>
</invoke>
</function_calls>'''

REAL_INVOKE_SIMPLE = '<invoke name="bash"><parameter name="command">ls -la</parameter></invoke>'


# --------------------------------------------------------------------------
# 识别
# --------------------------------------------------------------------------

def test_识别真实记录里的_tool_call_语法():
    found = detect_foreign_tool_syntax(REAL_TOOL_CALL_10_21)
    assert found["found"] is True
    assert "tool_call" in found["kinds"]
    assert "bash" in found["names"]


def test_识别真实记录里的_invoke_语法与残尾():
    found = detect_foreign_tool_syntax(REAL_INVOKE_TAIL_10_19)
    assert found["found"] is True
    assert "invoke" in found["kinds"]
    assert "function_calls" in found["kinds"]
    assert "bash" in found["names"]


def test_正常回答不会被误判():
    """不存在伪语法时必须静默——否则每句话都要弹「已拦截」，那是新的噪声。"""
    for text in ("开篇钩子我建议压在第一屏。", "已为你读了三章内容，节奏偏慢。", ""):
        assert detect_foreign_tool_syntax(text)["found"] is False


# --------------------------------------------------------------------------
# 处置：能映射的变成**真实**调用
# --------------------------------------------------------------------------

def test_外来_bash_被映射成本软件的_terminal():
    """关键修复：不再把 bash 当文本展示，而是变成真实工具调用（terminal 走确认门）。"""
    assert map_tool_alias("bash") == "terminal"
    assert map_tool_alias("shell") == "terminal"
    assert map_tool_alias("run_terminal_cmd") == "terminal"
    assert map_tool_alias("write_file") == "file_write"
    # 本软件已有的名字原样保留
    assert map_tool_alias("web_search") == "web_search"
    # 认不出来的不硬塞
    assert map_tool_alias("some_unknown_tool") == "some_unknown_tool"


def test_真实记录的_tool_call_被解析成真实调用():
    calls = parse_react_actions(REAL_TOOL_CALL_10_21)
    assert len(calls) == 2, calls
    assert all(c["name"] == "terminal" for c in calls), calls
    cmds = [c["arguments"].get("command", "") for c in calls]
    assert any("dsh plugin" in c for c in cmds)
    assert any("package.json" in c for c in cmds)


def test_真实记录的_invoke_残尾被解析且不重复():
    calls = parse_react_actions(REAL_INVOKE_TAIL_10_19)
    assert len(calls) == 1, f"完整 invoke 不应被重复计一次空调用: {calls}"
    assert calls[0]["name"] == "terminal"
    assert calls[0]["arguments"]["command"] == "ls -la /tmp/mcp_server/"


def test_自闭合与参数化_invoke_都能解析():
    calls = parse_react_actions(REAL_INVOKE_SIMPLE)
    assert len(calls) == 1
    assert calls[0]["name"] == "terminal"
    assert calls[0]["arguments"]["command"] == "ls -la"


def test_自家_action_语法仍然可用_没有回归():
    calls = parse_react_actions('<action name="web_search">{"query": "开篇钩子"}</action>')
    assert len(calls) == 1
    assert calls[0]["name"] == "web_search"
    assert calls[0]["arguments"]["query"] == "开篇钩子"


# --------------------------------------------------------------------------
# 处置：剔除干净，绝不让协议语法进正文
# --------------------------------------------------------------------------

def test_清洗后正文不含任何协议语法():
    cleaned = clean_react_content(REAL_TOOL_CALL_10_21)
    assert "tool_call" not in cleaned
    assert "function_call" not in cleaned
    assert "bash" not in cleaned
    assert "{" not in cleaned
    # 人话部分要保留下来
    assert "whale-girl" in cleaned


def test_清洗残缺_invoke_不会留下半截命令():
    cleaned = clean_react_content(REAL_INVOKE_TAIL_10_19)
    assert "invoke" not in cleaned
    assert "ls -la" not in cleaned, "半截命令必须一起清掉"
    assert "function_calls" not in cleaned


def test_清洗纯协议文本后为空():
    """整段都是协议语法时，清洗结果为空 —— 调用方据此判定「没拿到答案」并如实告知。"""
    assert clean_react_content(REAL_INVOKE_SIMPLE).strip() == ""
