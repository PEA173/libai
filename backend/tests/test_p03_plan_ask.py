"""P0-3：DSH 原生 Ask User / Plan Mode 的协议层测试。"""
import pytest

from app.core import dsh_bridge
from app.core.dsh_resident import ResidentKernel


class _FakeKernel:
    def __init__(self):
        self.answered = []
        self.plans = []

    async def answer_question(self, call_id, answers):
        self.answered.append((call_id, answers))
        return True

    async def set_plan_mode(self, active):
        self.plans.append(active)
        return True


@pytest.mark.asyncio
async def test_answer_question_writes_p15_op(monkeypatch):
    kernel = ResidentKernel(key="sig", cmd=["node"], env={}, cwd=".", label="test")
    writes = []

    async def _fake_write(payload):
        writes.append(payload)

    monkeypatch.setattr(ResidentKernel, "alive", property(lambda self: True))
    monkeypatch.setattr(kernel, "_write_line", _fake_write)

    answers = [{"id": "q1", "selected": ["开始"]}]
    assert await kernel.answer_question("q-1", answers) is True
    assert writes == [{"op": "answer", "callId": "q-1", "answers": answers}]


@pytest.mark.asyncio
async def test_plan_mode_writes_p15_op(monkeypatch):
    kernel = ResidentKernel(key="sig", cmd=["node"], env={}, cwd=".", label="test")
    writes = []

    async def _fake_write(payload):
        writes.append(payload)

    monkeypatch.setattr(ResidentKernel, "alive", property(lambda self: True))
    monkeypatch.setattr(kernel, "_write_line", _fake_write)

    assert await kernel.set_plan_mode(True) is True
    assert writes == [{"op": "plan", "active": True}]


def test_parse_user_question_and_plan_mode():
    events = dsh_bridge.parse_dsh_event({
        "type": "user_question",
        "callId": "q-9",
        "questions": [{"id": "q1", "question": "选哪个方向？", "detail": "# 计划"}],
    })
    assert events[0]["type"] == "user_question"
    assert events[0]["call_id"] == "q-9"
    assert events[0]["questions"][0]["question"] == "选哪个方向？"

    plan = dsh_bridge.parse_dsh_event({"type": "plan_mode", "active": True, "outcome": "committed"})
    assert plan[0] == {"type": "plan_mode", "active": True, "outcome": "committed"}


def test_ask_user_fallback_synthesizes_question_and_rewrites_result():
    """当前 headless 内核没有提问应答器：失败要合成提问卡，并让模型收口等回答。"""
    args = {
        "questions": [{
            "id": "output_style",
            "header": "交付形式",
            "question": "多书融合最终交付形式选哪种？",
            "options": [{"label": "A：熔炼总纲", "description": "直接落地"}],
        }]
    }
    evt, result = dsh_bridge._ask_user_fallback(
        "ask_user_question",
        args,
        "Error: no user-questions answerer accepted the request",
        "call-1",
    )
    assert evt is not None and evt["type"] == "user_question"
    assert evt["call_id"] == "call-1"
    assert evt["questions"][0]["question"].startswith("多书融合")
    assert result and "等待用户回答" in result


def test_ask_user_fallback_ignores_other_tools_and_errors():
    assert dsh_bridge._ask_user_fallback(
        "read_chapter", {}, "no user-questions answerer accepted the request", "x"
    ) == (None, None)
    assert dsh_bridge._ask_user_fallback(
        "ask_user_question", {"questions": []}, "正常工具结果", "x"
    ) == (None, None)


def test_ask_user_fallback_without_questions_still_rewrites_result():
    evt, result = dsh_bridge._ask_user_fallback(
        "ask_user_question", {}, "no user-questions answerer accepted the request", "x"
    )
    assert evt is None
    assert result and "等待用户回答" in result


@pytest.mark.asyncio
async def test_active_turn_registry_answer_and_plan():
    fake = _FakeKernel()
    dsh_bridge._ACTIVE_TURNS["chat-p03"] = {"kernel": fake, "signature": "sig"}

    answers = [{"id": "q1", "selected": ["A"]}]
    assert await dsh_bridge.answer_active_question("chat-p03", "q-1", answers) is True
    assert fake.answered == [("q-1", answers)]
    assert await dsh_bridge.set_active_plan_mode("chat-p03", True) is True
    assert fake.plans == [True]


@pytest.mark.asyncio
async def test_answer_api_and_plan_api(monkeypatch):
    from app.api.ai import ai_chat_answer, ai_chat_plan

    async def _answer_ok(session_id, call_id, answers):
        return True

    async def _plan_ok(session_id, active):
        return True

    monkeypatch.setattr(dsh_bridge, "answer_active_question", _answer_ok)
    monkeypatch.setattr(dsh_bridge, "set_active_plan_mode", _plan_ok)

    answered = await ai_chat_answer({
        "session_id": "chat-1",
        "call_id": "q-1",
        "answers": [{"id": "q1", "selected": ["A"]}],
    })
    assert answered["code"] == 0
    assert answered["data"]["answered"] is True

    planned = await ai_chat_plan({"session_id": "chat-1", "active": True})
    assert planned["code"] == 0
    assert planned["data"]["active"] is True
