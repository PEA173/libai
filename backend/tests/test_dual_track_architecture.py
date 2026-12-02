"""
test_dual_track_architecture.py — 确定性与模型解耦双轨驱动架构单测与回归验证
"""
import json
import pytest
from app.core.deterministic_intent_router import (
    DeterministicIntentRouter,
    parse_chinese_number,
)
from app.core.react_action_parser import (
    parse_react_actions,
    clean_react_content,
    build_react_tool_system_prompt,
    filter_tools_dynamically,
    detect_action_hallucination,
)


# =========================================================================
# Track 1: 确定性快轨单测 (Deterministic Intent Fast Track)
# =========================================================================

def test_parse_chinese_number():
    assert parse_chinese_number("3") == 3
    assert parse_chinese_number("第3章") == 3
    assert parse_chinese_number("一") == 1
    assert parse_chinese_number("第十二章") == 12
    assert parse_chinese_number("二十五") == 25
    assert parse_chinese_number("一百零八") == 108
    assert parse_chinese_number("两千") == 2000
    assert parse_chinese_number("invalid") is None
    assert parse_chinese_number("") is None


def test_deterministic_router_slash_commands():
    # 1. /open
    res = DeterministicIntentRouter.route("/open 3", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "open_chapter_in_editor"
    assert res.arguments["chapter_number"] == 3
    assert res.is_direct_ui_action is True
    assert res.confidence == 1.0

    # 2. /read
    res = DeterministicIntentRouter.route("/read 5", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "read_chapter_content"
    assert res.arguments["chapter_number"] == 5
    assert res.is_direct_ui_action is False

    # 3. /char
    res = DeterministicIntentRouter.route("/char 李逍遥", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "query_characters"
    assert res.arguments["name"] == "李逍遥"

    # 4. /outline
    res = DeterministicIntentRouter.route("/outline", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "list_outline_versions"

    # 5. /foreshadow
    res = DeterministicIntentRouter.route("/foreshadow", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "query_foreshadows"

    # 6. /goto
    res = DeterministicIntentRouter.route("/goto /workspace")
    assert res.matched is True
    assert res.tool_name == "navigate_to_page"
    assert res.arguments["path"] == "/workspace"
    assert res.is_direct_ui_action is True

    # 7. /review
    res = DeterministicIntentRouter.route("/review", novel_id="101", current_chapter_id="999")
    assert res.matched is True
    assert res.tool_name == "review_chapter"
    assert res.arguments["chapter_id"] == "999"


def test_deterministic_router_natural_language():
    # 1. 打开章节 (中文数字 + 自然语言)
    res = DeterministicIntentRouter.route("帮我打开第三章", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "open_chapter_in_editor"
    assert res.arguments["chapter_number"] == 3
    assert res.is_direct_ui_action is True

    # 2. 读取章节正文
    res = DeterministicIntentRouter.route("读一下第5章正文", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "read_chapter_content"
    assert res.arguments["chapter_number"] == 5
    assert res.is_direct_ui_action is False

    # 3. 查角色设定
    res = DeterministicIntentRouter.route("查一下角色李逍遥的设定", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "query_characters"
    assert res.arguments["name"] == "李逍遥"

    # 4. 查角色列表
    res = DeterministicIntentRouter.route("角色列表", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "query_characters"
    assert "name" not in res.arguments

    # 5. 查伏笔
    res = DeterministicIntentRouter.route("查看伏笔列表", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "query_foreshadows"

    # 6. 查大纲
    res = DeterministicIntentRouter.route("查看大纲版本", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "list_outline_versions"

    # 7. 页面跳转
    res = DeterministicIntentRouter.route("去大纲页", novel_id="101")
    assert res.matched is True
    assert res.tool_name == "navigate_to_page"
    assert res.arguments["path"] == "/outline/101"
    assert res.is_direct_ui_action is True

    # 8. 章节质检
    res = DeterministicIntentRouter.route("质检当前章节", novel_id="101", current_chapter_id="ch_1")
    assert res.matched is True
    assert res.tool_name == "review_chapter"

    # 9. 普通自由创作闲聊不误伤
    res = DeterministicIntentRouter.route("帮我写一段李逍遥拔剑斩妖的精彩打斗描写", novel_id="101")
    assert res.matched is False


# =========================================================================
# Track 2: 模型解耦与 ReAct 动作解析单测 (Model Decoupled ReAct Track)
# =========================================================================

def test_parse_react_actions_xml_tags():
    # 标签内 JSON
    text = '思考中...我需要读取第三章。\n<action name="read_chapter_content">{"chapter_number": 3, "novel_id": 101}</action>\n然后分析。'
    calls = parse_react_actions(text)
    assert len(calls) == 1
    assert calls[0]["name"] == "read_chapter_content"
    assert calls[0]["arguments"]["chapter_number"] == 3
    assert calls[0]["arguments"]["novel_id"] == 101

    # 自闭合标签
    text2 = '<action tool="open_chapter_in_editor" arguments=\'{"chapter_number": 5}\' />'
    calls2 = parse_react_actions(text2)
    assert len(calls2) == 1
    assert calls2[0]["name"] == "open_chapter_in_editor"
    assert calls2[0]["arguments"]["chapter_number"] == 5


def test_parse_react_actions_codeblocks_and_react_format():
    # Markdown 代码块
    text = '''我来帮您查看大纲。
```action
{"name": "list_outline_versions", "arguments": {"novel_id": 101}}
```
请稍候。'''
    calls = parse_react_actions(text)
    assert len(calls) == 1
    assert calls[0]["name"] == "list_outline_versions"
    assert calls[0]["arguments"]["novel_id"] == 101

    # 经典 ReAct 格式
    text_react = '''Thought: 我需要查询角色李逍遥。
Action: query_characters
Action Input: {"novel_id": 101, "name": "李逍遥"}
'''
    calls_react = parse_react_actions(text_react)
    assert len(calls_react) == 1
    assert calls_react[0]["name"] == "query_characters"
    assert calls_react[0]["arguments"]["name"] == "李逍遥"


def test_clean_react_content():
    raw = '好的，我先调取正文。<action name="read_chapter">{"id": 1}</action>获取完毕。'
    cleaned = clean_react_content(raw)
    assert "<action" not in cleaned
    assert "好的，我先调取正文。" in cleaned
    assert "获取完毕。" in cleaned


def test_build_react_tool_system_prompt():
    tools = [
        {
            "function": {
                "name": "open_chapter_in_editor",
                "description": "打开编辑器",
                "parameters": {"properties": {"chapter_number": {"type": "integer"}}},
            }
        }
    ]
    prompt = build_react_tool_system_prompt(tools, "你是一个写作助手。")
    assert "## 可用软件工具（动作协议）" in prompt
    assert "<action name=" in prompt
    assert "open_chapter_in_editor" in prompt


def test_filter_tools_dynamically():
    tools = [
        {"name": "query_chapters", "function": {"name": "query_chapters"}},
        {"name": "read_chapter_content", "function": {"name": "read_chapter_content"}},
        {"name": "open_chapter_in_editor", "function": {"name": "open_chapter_in_editor"}},
        {"name": "list_outline_versions", "function": {"name": "list_outline_versions"}},
        {"name": "web_search", "function": {"name": "web_search"}},
        {"name": "navigate_to_page", "function": {"name": "navigate_to_page"}},
        {"name": "reach_bilibili_search", "function": {"name": "reach_bilibili_search"}},
        {"name": "query_learning_method_cards", "function": {"name": "query_learning_method_cards"}},
    ]
    # 编辑器相关指令
    scoped = filter_tools_dynamically(tools, "帮我修改第3章的正文和字数", max_tools=4)
    scoped_names = [t["name"] for t in scoped]
    assert "read_chapter_content" in scoped_names or "query_chapters" in scoped_names
    assert len(scoped) <= 4


def test_detect_action_hallucination():
    # 模型声称打开了第三章，但实际 executed_tools 为空
    content = "好的，我已经为您打开了第三章，请在右侧编辑器中查看。"
    hallu = detect_action_hallucination(content, executed_tools=set(), user_message="打开第3章")
    assert hallu is not None
    assert hallu["claimed_tool"] == "open_chapter_in_editor"

    # 若工具确实调用过，则不误报
    no_hallu = detect_action_hallucination(content, executed_tools={"open_chapter_in_editor"}, user_message="打开第3章")
    assert no_hallu is None


# =========================================================================
# Track 2: run_assistant_tool_loop 异步端到端与解耦验证
# =========================================================================

from unittest.mock import AsyncMock, patch
from app.core.assistant_tool_loop import run_assistant_tool_loop, AssistantToolOutcome
from app.core.agent_tool_registry import initialize_v10_tools
from app.core.frontend_action_tools import initialize_frontend_action_tools

initialize_v10_tools()
initialize_frontend_action_tools()


@pytest.mark.asyncio
async def test_ollama_react_tool_loop_e2e():
    """验证 provider=ollama 不再被拒绝，而是无缝启用 ReAct 纯文本动作协议执行工具！"""
    outcome = AssistantToolOutcome()
    events = []

    async def mock_emit(evt_type, data):
        events.append((evt_type, data))
        yield f"data: {evt_type}\n\n"

    # 模拟两轮调用：第一轮吐出 <action>，第二轮吐出 <DONE>
    responses = [
        '<action name="query_characters">{"novel_id": 101, "name": "李逍遥"}</action>',
        '<DONE> 已经查到李逍遥的设定了。',
    ]

    async def mock_call_llm(*args, **kwargs):
        if responses:
            return responses.pop(0)
        return "<DONE>"

    with patch("app.core.llm_helper.call_llm", side_effect=mock_call_llm):
        with patch("app.core.agent_tool_registry.AgentToolRegistry.execute_tool", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = {"success": True, "data": {"name": "李逍遥", "role": "主角"}}

            async for _ in run_assistant_tool_loop(
                user_message="李逍遥是谁？",
                history_messages=[],
                novel_id="101",
                emit=mock_emit,
                outcome=outcome,
                provider="ollama",
                api_key="",
                base_url="http://localhost:11434",
                model="qwen2.5:7b",
            ):
                pass

    # 核心断言：Ollama 成功接管，执行了工具，且模式为 REACT_TEXT_ACTION！
    assert outcome.took_over is True
    assert outcome.tool_calls_executed == 1
    assert outcome.tool_decision["mode"] == "REACT_TEXT_ACTION"
    assert len(outcome.kb_extra_context) >= 1
    assert "query_characters" in outcome.kb_extra_context[0]


@pytest.mark.asyncio
async def test_native_fc_with_react_fallback_e2e():
    """验证高端模型若由于输出格式偏离未返回 tool_calls，仍可被 ReAct 动作提取器兜底捕获！"""
    outcome = AssistantToolOutcome()
    events = []

    async def mock_emit(evt_type, data):
        events.append((evt_type, data))
        yield f"data: {evt_type}\n\n"

    structured_responses = [
        # 第一轮：无 tool_calls，但 content 中包含动作标签
        {"tool_calls": [], "content": '<action name="query_foreshadows">{"novel_id": 101}</action>'},
        # 第二轮：无 tool_calls，完成
        {"tool_calls": [], "content": "<DONE>"},
    ]

    async def mock_call_structured(*args, **kwargs):
        if structured_responses:
            return structured_responses.pop(0)
        return {"tool_calls": [], "content": "<DONE>"}

    with patch("app.core.llm_helper.call_llm_structured", side_effect=mock_call_structured):
        with patch("app.core.agent_tool_registry.AgentToolRegistry.execute_tool", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = {"success": True, "data": [{"id": 1, "title": "神秘玉佩"}]}

            async for _ in run_assistant_tool_loop(
                user_message="查看伏笔",
                history_messages=[],
                novel_id="101",
                emit=mock_emit,
                outcome=outcome,
                provider="deepseek",
                api_key="mock_key",
                base_url="https://api.deepseek.com",
                model="deepseek-reasoner",
            ):
                pass

    # 核心断言：即使 tool_calls 为空，依然被 ReAct 兜底接管执行！
    assert outcome.took_over is True
    assert outcome.tool_calls_executed == 1
    assert len(outcome.kb_extra_context) >= 1


@pytest.mark.asyncio
async def test_deterministic_fast_track_stream_e2e():
    """验证通过 /api/ai/chat/stream 调用确定性快轨指令时，0 Token、0秒延迟直出！"""
    from httpx import AsyncClient, ASGITransport
    from app.main import app
    from app.core.agent_tool_registry import initialize_v10_tools

    initialize_v10_tools()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream(
            "POST",
            "/api/ai/chat/stream",
            json={"messages": [{"role": "user", "content": "/goto /workspace"}]},
        ) as resp:
            assert resp.status_code == 200
            events = []
            async for line in resp.aiter_lines():
                if line.startswith("data: "):
                    try:
                        events.append(json.loads(line[6:]))
                    except Exception:
                        pass

            # 必须包含 tool_decision
            types = [e.get("type") for e in events if isinstance(e, dict)]
            assert "tool_decision" in types
            decisions = [e for e in events if isinstance(e, dict) and e.get("type") == "tool_decision"]
            assert decisions[0].get("mode") == "DETERMINISTIC_FAST_TRACK"
            assert decisions[0].get("tool") == "navigate_to_page"

            # 必须包含 direct response chunk/content
            chunks = [e.get("content") for e in events if isinstance(e, dict) and e.get("type") in ("chunk", "content")]
            assert any("导航" in (c or "") for c in chunks)




