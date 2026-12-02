"""ask_user_question 主动提问工具测试（对齐 DSH 同名工具语义）

背景（2026-10-21 用户反馈「全局 ai 助手还不主动提问」）：
此前系统里**根本没有**提问能力，助手遇到信息不足只会猜。这里钉住：
1. 归一化是「宽松入参、严格出参」——模型传错形状也不能让整轮对话失败；
2. 给出可点击选项（2-6 个），空问题/空选项被丢掉；
3. 有上限，防止一次抛二十个问题淹没界面；
4. 白名单与规划器提示必须都挂上（只做一半等于没做）。
"""
import inspect

import pytest

from app.core import assistant_tool_loop as atl
from app.core.ask_user_tool import (
    MAX_OPTIONS,
    MAX_QUESTIONS,
    ask_user_question,
    normalize_questions,
)


def test_标准形状原样通过():
    result = normalize_questions([
        {
            "id": "scope",
            "header": "确认",
            "question": "这次要改哪一部作品？",
            "options": [
                {"label": "《别叫我恶魔》", "description": "当前作品"},
                {"label": "《我不是戏神》"},
            ],
        },
    ])
    assert len(result) == 1
    q = result[0]
    assert q["id"] == "scope"
    assert q["header"] == "确认"
    assert q["question"] == "这次要改哪一部作品？"
    assert [o["label"] for o in q["options"]] == ["《别叫我恶魔》", "《我不是戏神》"]
    assert q["options"][0]["description"] == "当前作品"
    assert q["multi_select"] is False


def test_宽松入参_包裹对象与纯字符串都能吃():
    # {"questions": [...]}
    assert len(normalize_questions({"questions": [{"question": "A?"}]})) == 1
    # 直接给单条对象
    assert normalize_questions({"question": "只有一句"})[0]["question"] == "只有一句"
    # 直接给字符串
    assert normalize_questions("就一个问题？")[0]["question"] == "就一个问题？"
    # 字符串数组
    assert [q["question"] for q in normalize_questions(["甲？", "乙？"])] == ["甲？", "乙？"]
    # 完全无法解析 → 空（不抛错）
    assert normalize_questions(None) == []
    assert normalize_questions(12345) == []
    assert normalize_questions({"foo": "bar"}) == []


def test_空问题与非字典项被丢掉():
    result = normalize_questions([
        {"question": "   "},
        {"question": "有效问题"},
        "纯字符串",
        None,
        42,
        {"options": [{"label": "没有正文"}]},
    ])
    assert [q["question"] for q in result] == ["有效问题", "纯字符串"]


def test_空选项被丢弃_选项可写成纯字符串():
    result = normalize_questions([
        {"question": "选一个", "options": ["甲", {"label": "乙"}, {"label": "  "}, "", 123]},
    ])
    assert [o["label"] for o in result[0]["options"]] == ["甲", "乙"]


def test_有上限_防止淹没界面():
    many_q = [{"question": f"问题{i}"} for i in range(20)]
    assert len(normalize_questions(many_q)) == MAX_QUESTIONS

    many_opts = [{"question": "选", "options": [f"选项{i}" for i in range(20)]}]
    assert len(normalize_questions(many_opts)[0]["options"]) == MAX_OPTIONS


def test_缺_id_自动补号_不重复丢失():
    result = normalize_questions([{"question": "A"}, {"question": "B"}, {"id": "自定义", "question": "C"}])
    assert [q["id"] for q in result] == ["q1", "q2", "自定义"]


@pytest.mark.asyncio
async def test_工具函数_空问题返回失败而不是抛错():
    bad = await ask_user_question(questions=[])
    assert bad["success"] is False
    assert "error" in bad
    assert bad.get("data") is None

    good = await ask_user_question(questions=[{"question": "继续吗？", "options": ["继续", "停"]}])
    assert good["success"] is True
    assert good["data"]["count"] == 1


def test_白名单必须包含该工具():
    """只注册工具但不进白名单 = 模型根本看不到它（这是最容易漏的一半）。"""
    assert "ask_user_question" in atl.ASSISTANT_TOOL_NAMES


def test_规划器提示必须教它先问再做():
    prompt = atl.PLAN_SYSTEM_TEMPLATE
    assert "ask_user_question" in prompt
    assert "先问再做" in prompt
    # 也要有「别问能自己推断的东西」的反向约束，否则会退化成什么都问
    assert "不要" in prompt and "推断" in prompt


@pytest.mark.asyncio
async def test_工具循环会发出_user_question_事件(monkeypatch):
    """端到端契约：工具执行成功后必须 emit user_question，且 outcome 记下问题。"""
    from app.core.agent_tool_registry import AgentToolRegistry
    from tests.llm.test_assistant_tool_loop import _make_emit, _patch_llm, _tc

    meta = [
        {"name": "web_search", "description": "搜索互联网", "category": "search",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
         "permission_level": "READ"},
        {"name": "ask_user_question", "description": "主动提问", "category": "interaction",
         "parameters": {"type": "object", "properties": {"questions": {"type": "array"}}, "required": ["questions"]},
         "permission_level": "READ"},
    ]
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(
        AgentToolRegistry, "get_read_only_tool_names",
        classmethod(lambda cls: {"web_search", "ask_user_question"}),
    )
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        "web_search": {"name": "web_search", "category": "search", "permission_level": "READ"},
        "ask_user_question": {"name": "ask_user_question", "category": "interaction", "permission_level": "READ"},
    })

    async def fake_execute(cls, name, args, preview_mode=False):
        if name == "ask_user_question":
            return await ask_user_question(questions=args.get("questions"))
        return {"success": True, "data": {}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))

    _patch_llm(monkeypatch, [
        {"content": "", "tool_calls": [_tc("ask_user_question", questions=[{"question": "改哪部作品？"}])],
         "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ])

    events, outcome = [], atl.AssistantToolOutcome()
    async for _ in atl.run_assistant_tool_loop(
        user_message="帮我改一下", history_messages=[], novel_id="123",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="test-model",
    ):
        pass

    kinds = [e[0] for e in events]
    assert "user_question" in kinds, f"缺少 user_question 事件，实际事件：{kinds}"
    payload = next(e[1] for e in events if e[0] == "user_question")
    assert payload["questions"][0]["question"] == "改哪部作品？"
    assert outcome.asked_questions and outcome.asked_questions[0]["question"] == "改哪部作品？"


def test_提问工具是只读的_不得有副作用():
    """提问绝不能落库或改文件；权限必须是 READ。"""
    src = inspect.getsource(__import__("app.core.ask_user_tool", fromlist=["x"]))
    # 源码里不得出现写操作（这是防"顺手加个落库"的棘轮）
    for banned in ("INSERT INTO", "UPDATE ", "DELETE FROM", "open(", "write_text"):
        assert banned not in src, f"提问工具源码里不应出现 {banned}"
