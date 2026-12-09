"""批次 E：多模型群聊并行（云端并发；含本地模型自动回退串行）。"""
import asyncio

import pytest

from app.api import group_chat as gc


def _models(*providers):
    return [
        {"id": f"m{i}", "name": f"模型{i}", "provider": p}
        for i, p in enumerate(providers)
    ]


@pytest.fixture
def chat_env(monkeypatch):
    state = {"active": 0, "max_active": 0}

    monkeypatch.setattr(
        gc, "resolve_model_credentials",
        lambda conf, config: ("key", "http://127.0.0.1:9", conf["id"], conf.get("provider") or "deepseek"),
    )

    async def fake_quota(provider, api_key):
        return {"has_quota": True, "msg": ""}

    async def fake_llm(context_messages, model_id, provider, temperature, max_tokens, api_key, base_url):
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        await asyncio.sleep(0.12)
        state["active"] -= 1
        return f"来自 {model_id} 的回答", 120.0, None, None

    async def no_memory(*args, **kwargs):
        return None

    async def noop(*args, **kwargs):
        return None

    async def vram_ok(model_id):
        return True, ""

    monkeypatch.setattr(gc, "check_api_quota", fake_quota)
    monkeypatch.setattr(gc, "call_llm_with_retry", fake_llm)
    monkeypatch.setattr(gc, "load_memory", no_memory)
    monkeypatch.setattr(gc, "extract_session_memory", no_memory)
    monkeypatch.setattr(gc, "save_memory", noop)
    monkeypatch.setattr(gc, "check_vram_available", vram_ok)
    monkeypatch.setattr(gc, "unload_ollama_model", noop)
    monkeypatch.setattr(gc, "begin_usage_capture", lambda: None)
    return state


@pytest.mark.asyncio
async def test_parallel_round_runs_cloud_models_concurrently(chat_env):
    events = [
        ev async for ev in gc._run_group_chat_core(
            _models("deepseek", "deepseek", "deepseek"),
            "讨论一下这个选题的冲突设计", 1, 0.7, 256, parallel=True,
        )
    ]

    assert chat_env["max_active"] >= 2  # 真的并发，而不是串行排队
    completed = [e for e in events if e["type"] == "model_completed"]
    assert len(completed) == 3
    assert any(
        e["type"] == "status" and e.get("phase") == "collaboration_mode"
        and e.get("mode") == "parallel"
        for e in events
    )

    final = events[-1]
    assert final["type"] == "complete" and final["success"] is True
    # 轮末按模型顺序入史：下一轮才是「互相可见」的确定顺序
    assistant = [e for e in final["conversation"] if e.get("role") == "assistant"]
    assert [e["model_id"] for e in assistant] == ["m0", "m1", "m2"]


@pytest.mark.asyncio
async def test_parallel_with_local_model_falls_back_to_serial(chat_env):
    events = [
        ev async for ev in gc._run_group_chat_core(
            _models("deepseek", "ollama"),
            "讨论一下这个选题的冲突设计", 1, 0.7, 256, parallel=True,
        )
    ]

    assert any(
        e["type"] == "status" and e.get("phase") == "parallel_fallback" for e in events
    )
    assert chat_env["max_active"] == 1  # 本地模型不并发
    final = events[-1]
    assert final["type"] == "complete"
    assert final["success"] is True
    assert final["success_count"] == 2


@pytest.mark.parametrize(
    "question,expected",
    [
        ("先分析人物动机，再给出章节大纲", "serial"),
        ("请从多角度评估这个方案的风险与可行性", "parallel"),
        ("综合以上各模型回答，给出最终结论", "hybrid"),
        ("帮我看看这段剧情", "parallel"),
    ],
)
def test_auto_mode_resolves_by_task_structure(chat_env, question, expected):
    mode, reason = gc.resolve_collaboration_mode(
        "auto", question, _models("deepseek", "deepseek"), {},
    )
    assert mode == expected
    assert reason


def test_auto_mode_serial_when_local_model_present(chat_env):
    mode, reason = gc.resolve_collaboration_mode(
        "auto", "请从多角度对比这几个方案", _models("deepseek", "ollama"), {},
    )
    assert mode == "serial"
    assert "本地模型" in reason


@pytest.mark.asyncio
async def test_hybrid_runs_parallel_then_aggregator(chat_env):
    events = [
        ev async for ev in gc._run_group_chat_core(
            _models("deepseek", "deepseek"),
            "综合各模型意见给出最终结论", 1, 0.7, 256,
            collaboration_mode="hybrid", reviewer_model_id="m1",
        )
    ]

    assert any(
        e["type"] == "status" and e.get("phase") == "collaboration_mode"
        and e.get("mode") == "hybrid"
        for e in events
    )
    completed = [e for e in events if e["type"] == "model_completed"]
    assert len(completed) == 3  # 2 个模型 + 1 次评审聚合
    aggregator = completed[-1]["entry"]
    assert aggregator.get("is_aggregator") is True
    assert aggregator.get("role_label") == "评审"
    assert aggregator.get("model_id") == "m1"  # 指定的评审模型生效

    final = events[-1]
    assert final["type"] == "complete" and final["success"] is True
    assistant = [e for e in final["conversation"] if e.get("role") == "assistant"]
    assert len(assistant) == 3
    assert assistant[-1].get("is_aggregator") is True


@pytest.mark.asyncio
async def test_hybrid_invalid_reviewer_falls_back_to_first(chat_env):
    events = [
        ev async for ev in gc._run_group_chat_core(
            _models("deepseek", "deepseek"),
            "综合各模型意见给出最终结论", 1, 0.7, 256,
            collaboration_mode="hybrid", reviewer_model_id="not-in-group",
        )
    ]

    assert any(
        e["type"] == "status" and e.get("phase") == "reviewer_fallback" for e in events
    )
    completed = [e for e in events if e["type"] == "model_completed"]
    assert completed[-1]["entry"].get("model_id") == "m0"  # 回退到第一个模型


@pytest.mark.asyncio
async def test_auto_pipeline_question_runs_serial(chat_env):
    events = [
        ev async for ev in gc._run_group_chat_core(
            _models("deepseek", "deepseek"),
            "先分析人物动机，再给出章节大纲", 1, 0.7, 256,
            collaboration_mode="auto",
        )
    ]

    assert any(
        e["type"] == "status" and e.get("phase") == "collaboration_mode"
        and e.get("mode") == "serial"
        for e in events
    )
    assert chat_env["max_active"] == 1
