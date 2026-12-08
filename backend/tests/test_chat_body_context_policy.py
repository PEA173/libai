"""认知 P0：正文不自动进模型（非流式入口）。

口径（2026-12-08）：
- 只传 novel_id 时，不再自动检索当前作品正文；
- 用户显式勾选的 reference_novel_ids 仍按引用注入（可追溯）；
- 需要正文时由用户显式引用，或由模型经工具按需读取。
"""
import asyncio

from app.api import ai as ai_api


_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食 AI 助手"},
        {"role": "user", "content": "帮我分析这本书的核心卖点"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": "sk-test",
    "novel_id": "123",
}


def _isolate(monkeypatch, seen=None):
    """挡掉凭据刷新、质量门禁、情节写入与真实内核 spawn。"""
    from app.core import dsh_bridge
    import app.services.assistant_context as ctx_mod

    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)

    async def _no_bridge(novel_id):
        return None

    monkeypatch.setattr(ai_api, "_ensure_reader_bridge", _no_bridge)

    async def _record(user_message, answer, novel_id=None, session_key=""):
        return True

    monkeypatch.setattr(ctx_mod, "record_chat_turn_memory", _record)

    async def _fake_run(prompt, *, tier=None, **kwargs):
        if seen is not None:
            seen.append(prompt)
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text="ok", exit_code=0, elapsed_s=0.01,
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake_run)


def _spy_kb(monkeypatch):
    calls = []

    async def _kb(reader_id, query):
        calls.append((reader_id, query))
        return {
            "context": "第三章正文片段",
            "sources": [3],
            "novel_title": "测试书",
            "novel_id": reader_id,
        }

    import app.reader_v2.services.query_service as query_service
    monkeypatch.setattr(query_service, "build_knowledge_context", _kb)
    return calls


def test_current_novel_body_is_not_auto_injected(monkeypatch):
    """只给 novel_id：不得自动检索当前作品正文。"""
    calls = _spy_kb(monkeypatch)
    _isolate(monkeypatch)

    body = asyncio.run(ai_api._ai_chat_core(dict(_REQUEST)))

    assert body["code"] == 0
    assert calls == [], f"当前作品正文不应自动注入：{calls}"


def test_explicit_reference_novel_is_still_injected(monkeypatch):
    """用户显式勾选参考作品：仍应检索并注入（引用可追溯）。"""
    calls = _spy_kb(monkeypatch)
    _isolate(monkeypatch)

    request = {**_REQUEST, "reference_novel_ids": ["456"]}
    body = asyncio.run(ai_api._ai_chat_core(dict(request)))

    assert body["code"] == 0
    assert calls, "显式参考作品必须仍被检索"
    assert calls[0][0] == "bridge-456"


def test_minimal_gate_ranking_lookup_is_minimal():
    """外部榜单查询应走极简（不再被单字「第」或创作白名单误伤）。"""
    assert ai_api._is_minimal_context_request("搜一下番茄榜单") is True
    assert ai_api._is_minimal_context_request("帮我扫一下起点排行") is True
    assert ai_api._is_minimal_context_request("查一下第 3 名的番茄排行") is True


def test_minimal_gate_ranking_analysis_stays_creative():
    """应用内榜单分析仍属创意语境，不能误判成极简。"""
    assert ai_api._is_minimal_context_request("结合当前榜单分析一下") is False
    assert ai_api._is_minimal_context_request("分析番茄小说的题材趋势") is False


def test_memory_recall_can_be_disabled(monkeypatch):
    """include_memory=false：本轮不得召回跨会话记忆。"""
    async def _boom(*args, **kwargs):
        raise AssertionError("include_memory=false 时不该召回记忆")

    monkeypatch.setattr(ai_api, "_memory_recall_for_turn", _boom)
    seen = []
    _isolate(monkeypatch, seen)

    body = asyncio.run(ai_api._ai_chat_core({**_REQUEST, "include_memory": False}))

    assert body["code"] == 0
    assert "跨会话记忆" not in seen[0]


def test_workbench_contract_can_be_disabled(monkeypatch):
    """include_workbench_contract=false：本轮不得注入工作台契约。"""
    import app.core.workbench_contract as wc

    calls = []

    def _fake_inject(messages, **kwargs):
        calls.append(1)
        return [{"role": "system", "content": "[LIZUI_WORKBENCH_CONTRACT]\n假合同"}, *messages]

    monkeypatch.setattr(wc, "inject_workbench_contract", _fake_inject)
    seen = []
    _isolate(monkeypatch, seen)

    body = asyncio.run(ai_api._ai_chat_core({**_REQUEST, "include_workbench_contract": False}))

    assert body["code"] == 0
    assert calls == []
    assert "[LIZUI_WORKBENCH_CONTRACT]" not in seen[0]


def test_dedupe_system_blocks_removes_exact_duplicates_only():
    messages = [
        {"role": "system", "content": "A\n\nB\n\nA"},
        {"role": "user", "content": "A\n\nA"},
    ]

    out, removed = ai_api._dedupe_system_blocks(messages)

    assert removed == 1
    assert out[0]["content"] == "A\n\nB"
    # 用户原话一个字都不动
    assert out[1]["content"] == "A\n\nA"
