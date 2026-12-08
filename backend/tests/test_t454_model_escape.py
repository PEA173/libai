"""T-454 · 选中的模型坏了，助手必须自己换到可用模型（常驻内核下）。

病史（2026-11-04 真机）：activeModelId 指到 agnes-2.5-flash，一次问答
status=nonzero_exit reason="error"、0 个 content 帧，界面只剩「AI 服务暂时不可用」；
把选中模型手动改成 nvidia/nemotron 再重启后端立刻正常 —— 不是内核坏，是
**钉死的那条模型坏了却没有任何自动逃生**。

本文件钉住四件事（不 spawn 真 node、不联网、不碰用户模型配置）：
  a) 第一条候选零输出失败 ⇒ 出「正在切换模型…」帧，跨供应商重建进程后下一条正常出字；
  b) 换过去以后，后续提问不再拿坏模型打头（冷却 + 本次会话地板）；
  c) 冷却真的记下了（默认路径也记，不只是 spawn 路径）；
  d) 全部候选都不通 ⇒ 明确「所有可用模型都试过了」+「去模型设置里检查配置」。

真机证据与设计理由见 docs/T-454-模型自动逃生.md。
"""
import asyncio
import json
import os
import sys
import textwrap

import pytest

from app.core import dsh_bridge, dsh_resident


# 傀儡内核：与 P-10 的 headless --resident 同一份协议。
# 模型 id 里带 bad 的那条模拟"坏模型"：内核**只把病灶写成一句 error**（现场证据），
# 正文一个字都不吐；其余模型正常出字。
FAKE_KERNEL = textwrap.dedent(
    '''
    import json, os, sys

    def write(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
        sys.stdout.flush()

    write({"type": "resident_ready", "pid": os.getpid()})
    turn = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        if req.get("op") == "exit":
            break
        turn += 1
        model = ((req.get("model") or {}).get("model") or "")
        if "bad" in model:
            write({"type": "error", "message": "error"})
            write({"type": "turn_end", "ok": False, "reason": "error"})
            continue
        write({"type": "session", "sessionId": req.get("sessionId") or "session-t454"})
        write({"type": "status", "phase": "turn_start", "turn": turn})
        write({"type": "thinking", "text": "想法"})
        write({"type": "text", "text": "梨"})
        write({"type": "final", "text": "梨"})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


@pytest.fixture()
def fake_cmd(tmp_path):
    script = tmp_path / "fake_resident_t454.py"
    script.write_text(FAKE_KERNEL, encoding="utf-8")
    return [sys.executable, str(script)]


@pytest.fixture(autouse=True)
def _clean_resident_state():
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    yield
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()


class _Probe:
    url = "http://127.0.0.1:8000/api/agent/authorize"
    reached = True
    detail = ""
    source = "test"


def _patch_kernel(monkeypatch, fake_cmd, created):
    """造内核换成傀儡内核；profile/env 一律成功（这一层不是被测对象）。"""
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "test"))
    monkeypatch.setattr(
        dsh_bridge, "_build_env", lambda *a, **kw: ({"PYTHONIOENCODING": "utf-8"}, "test")
    )

    async def _fake_kernel(name, env, signature, label=""):
        kernel = dsh_resident.ResidentKernel(
            key=signature,
            cmd=fake_cmd,
            env=env or {"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label=label or name,
        )
        created.append(kernel)
        return kernel

    monkeypatch.setattr(dsh_bridge, "_resident_kernel", _fake_kernel)


async def _round(candidates):
    timings: dict = {}
    attempts: list = []
    events = []
    async for evt in dsh_bridge._resident_stream(
        "只回答一个字：梨",
        name="lzh-brain-rw",
        gate_profile="global",
        access_mode="auto",
        candidates=candidates,
        session_id="",
        timeout_s=20.0,
        started=0.0,
        timings=timings,
        attempts=attempts,
        capabilities=(),
        gate_probe=_Probe(),
        novel_id=None,
        web_search=None,
    ):
        events.append(evt)
    return events, attempts


BAD = {"provider": "agnes", "modelId": "agnes-2.5-flash-bad", "baseUrl": "https://a/v1", "source": "selected"}
GOOD = {"provider": "nvidia", "modelId": "nvidia/nemotron", "baseUrl": "https://n/v1", "source": "fallback"}
BAD2 = {"provider": "deepseek", "modelId": "deepseek-chat-bad", "baseUrl": "https://d/v1", "source": "fallback"}


def _phases(events):
    return [e.get("phase") for e in events if e.get("type") == "status" and e.get("phase")]


def test_failed_pinned_model_switches_and_answers(monkeypatch, fake_cmd):
    """a) 第一条候选零输出失败 ⇒ 「正在切换模型…」→ 跨供应商重建进程 → 正常出字。"""
    created: list = []
    _patch_kernel(monkeypatch, fake_cmd, created)

    async def scenario():
        events, attempts = await _round([BAD, GOOD])
        kernel = dsh_resident.running_kernels()[0]
        stats = kernel.stats()
        alive = kernel.alive
        await kernel.stop()
        return events, attempts, stats, alive

    events, attempts, stats, alive = asyncio.run(scenario())

    switching = [e for e in events if e.get("phase") == dsh_bridge.MODEL_SWITCH_PHASE]
    assert switching, _phases(events)
    assert switching[0]["message"] == "正在切换模型…"      # 界面那一行（中性人话）
    assert switching[0]["rebuild"] is True                 # 跨供应商 ⇒ 真的重建了进程
    assert switching[0]["from_model"] == "agnes/agnes-2.5-flash-bad"
    assert switching[0]["to_model"] == "nvidia/nvidia/nemotron"
    # 真的换了进程：第一个（钉死坏模型的）已经不在，第二个是新的 pid
    assert len(created) == 2, [k.label for k in created]
    assert created[0].alive is False
    assert alive is True and created[1].pid != created[0].pid
    # 用户视角：最终正常出字（正文来自换过去的那条候选）
    assert [e.get("content") for e in events if e.get("type") == "content"] == ["梨"]
    assert events[-1]["type"] == "done"
    assert events[-1]["resident"]["pid"] == created[1].pid
    assert [a.provider for a in attempts] == ["agnes", "nvidia"]
    assert attempts[0].retryable is True                   # 零输出的那条记成"值得换"
    assert stats["turns"] == 1


def test_second_round_does_not_retry_the_broken_model(monkeypatch, fake_cmd):
    """b/c) 换过去以后：坏模型进冷却、本会话内不再排第一，第二轮直接用新模型。"""
    created: list = []
    _patch_kernel(monkeypatch, fake_cmd, created)

    async def scenario():
        await _round([BAD, GOOD])
        # 与本会话同一份内存冷却状态：第二轮按生产口径重新排序
        ordered = dsh_bridge.order_candidates_for_attempt([BAD, GOOD])
        events2, attempts2 = await _round(ordered)
        kernel = dsh_resident.running_kernels()[0]
        await kernel.stop()
        return ordered, events2, attempts2

    ordered, events2, attempts2 = asyncio.run(scenario())

    assert ordered[0]["modelId"] == GOOD["modelId"]       # 坏模型沉底
    assert dsh_bridge.cooldown_remaining(BAD) >= dsh_bridge.ESCAPE_COOLDOWN_S * 0.9
    # 第二轮第一件事就是新模型，压根没再碰坏模型（attempts 只有一条）
    assert [a.model_id for a in attempts2] == [GOOD["modelId"]]
    assert not [e for e in events2 if e.get("phase") == dsh_bridge.MODEL_SWITCH_PHASE]
    assert [e.get("content") for e in events2 if e.get("type") == "content"] == ["梨"]
    # 没有白白重建进程：两轮加起来只有"坏模型那个 + 逃生后那个"两个进程
    assert len(created) == 2


def test_all_candidates_fail_says_so_and_suggests_config(monkeypatch, fake_cmd):
    """d) 全部不通 ⇒ 明确说明「所有可用模型都试过了」+「去模型设置里检查」。"""
    from app.api import ai as ai_module

    created: list = []
    _patch_kernel(monkeypatch, fake_cmd, created)

    async def scenario():
        events, attempts = await _round([BAD, BAD2])
        for kernel in list(dsh_resident.running_kernels()):
            await kernel.stop()
        return events, attempts

    events, attempts = asyncio.run(scenario())
    errors = [e for e in events if e.get("type") == "error" and not e.get("interim")]
    assert len(errors) == 1
    terminal = errors[0]
    assert terminal["status"] == dsh_bridge.STATUS_ALL_MODELS_FAILED
    assert terminal["reason_kind"] == dsh_bridge.ALL_MODELS_FAILED_KIND
    assert "所有可用模型都试过了" in terminal["reason"]
    assert terminal["suggestion"] == "去模型设置里检查这几条模型的配置"
    # 两次都失败 ⇒ 每条候选都留了痕（账本里看得见"试过哪几条"）
    assert [a.provider for a in attempts] == ["agnes", "deepseek"]
    # 界面两句话（哪一步不行 + 下一步做什么）—— 中性，不回显模型 id / 状态码
    assert "所有可用模型都试过了" in ai_module._failure_user_message(
        dsh_bridge.ALL_MODELS_FAILED_KIND, dsh_bridge.STATUS_ALL_MODELS_FAILED
    )
    assert "agents" not in terminal["reason"]


def test_resident_failure_kind_is_switchable_even_when_kernel_says_only_error():
    """内核只写一句 "error" 时也必须判成"换下一条"（现场：agnes 就是这个形态）。"""
    assert dsh_bridge.resident_failure_kind("nonzero_exit", reason="error") == (
        True,
        dsh_bridge.RESIDENT_ERROR_KIND,
    )
    # stderr 里带着 429 的真凭据时，同一张分类表给出更准的名字（冷却时长按它算）
    assert dsh_bridge.resident_failure_kind(
        "nonzero_exit", reason="error", stderr_tail="dsh: PI_AI_ERROR: 429 Too Many Requests"
    ) == (True, "rate_limited")
    # 换模型救不回来的一律不换（T-451 的教训：别把可读的失败变成长白等）
    assert dsh_bridge.resident_failure_kind(
        "nonzero_exit", reason="未执行：需要人工确认"
    ) == (False, "business_refusal")
    assert dsh_bridge.resident_failure_kind(
        "nonzero_exit", reason="pi-ai stream aborted (ABORTED)"
    ) == (False, "aborted")
    assert dsh_bridge.resident_failure_kind(
        "nonzero_exit", reason="PI_AI_ERROR: 401 Unauthorized (AUTH)"
    ) == (False, "config_error")


@pytest.mark.asyncio
async def test_ai_stream_surfaces_switch_line_and_ledger(tmp_path, monkeypatch):
    """③ 不静默：换模型那一帧在 SSE 里是 status(phase=model_switching) + 一条轨迹账本。"""
    from app.api.ai import _ai_chat_stream_core

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        yield {
            "type": "status",
            "phase": dsh_bridge.MODEL_SWITCH_PHASE,
            "message": "正在切换模型…",
            "reason_kind": dsh_bridge.RESIDENT_ERROR_KIND,
            "attempt_index": 1,
            "attempts_total": 2,
            "from_model": "agnes/agnes-2.5-flash",
            "to_model": "nvidia/nvidia/nemotron",
            "rebuild": True,
        }
        yield {"type": "content", "content": "梨"}
        yield {
            "type": "status",
            "phase": dsh_bridge.MODEL_SWITCHED_PHASE,
            "message": "已换用可用的模型继续回答",
            "reason_kind": dsh_bridge.RESIDENT_ERROR_KIND,
            "attempt_index": 2,
            "attempts_total": 2,
            "from_model": "agnes/agnes-2.5-flash",
            "to_model": "nvidia/nvidia/nemotron",
        }
        yield {"type": "done", "engine": "dsh", "elapsed_s": 1.5, "attempts": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    response = await _ai_chat_stream_core(
        {"messages": [{"role": "user", "content": "只回答一个字：梨"}], "session_id": ""}
    )
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    frames = []
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            parsed = json.loads(line[5:].strip())
        except ValueError:
            continue
        if isinstance(parsed, dict):
            frames.append(parsed)

    status_frames = [
        f for f in frames
        if f.get("type") == "status" and f.get("phase") == dsh_bridge.MODEL_SWITCH_PHASE
    ]
    assert status_frames, [f.get("type") for f in frames]
    assert status_frames[0]["message"] == "正在切换模型…"
    assert status_frames[0]["attempts_total"] == 2
    # 账本一条：轨迹里能回看"这一轮换过模型、换到哪条、为什么换"
    ledger = [
        f for f in frames
        if f.get("type") == "assistant_trace" and f.get("event_type") == "PROGRESS"
    ]
    assert ledger, [f.get("type") for f in frames]
    assert ledger[0]["summary"] in ("正在切换模型…", "已换用可用的模型继续回答")
    assert any(e.get("summary") == "正在切换模型…" for e in ledger)
    switched = [e for e in ledger if e.get("metadata", {}).get("phase") == dsh_bridge.MODEL_SWITCHED_PHASE]
    assert switched and switched[0]["metadata"]["to_model"] == "nvidia/nvidia/nemotron"
    # 正文照常到达
    assert any(f.get("type") == "content" and f.get("content") == "梨" for f in frames)


@pytest.mark.asyncio
async def test_empty_reply_after_tools_triggers_summary_retry(tmp_path, monkeypatch):
    """工具执行完但零正文 ⇒ 同会话补发一次「基于结果直接答复」，正文正常下发。"""
    from app.api import ai as ai_module

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))
    calls: list[str] = []

    async def fake_stream(prompt, **kwargs):
        calls.append(prompt)
        if len(calls) == 1:
            yield {"type": "session", "session_id": "s-empty-reply"}
            yield {"type": "tool_call", "tool": "mcp_add_server", "tool_call_id": "t1", "arguments": {}}
            yield {
                "type": "tool_result", "tool": "mcp_add_server", "tool_call_id": "t1",
                "status": "done", "result": "connected",
            }
            yield {"type": "done", "engine": "dsh", "elapsed_s": 3.0,
                   "session_id": "s-empty-reply", "attempts": ()}
            return
        yield {"type": "session", "session_id": "s-empty-reply"}
        yield {"type": "content", "content": "工具已经执行完成，最终答复在这里。"}
        yield {"type": "done", "engine": "dsh", "elapsed_s": 1.0,
               "session_id": "s-empty-reply", "attempts": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    response = await ai_module._ai_chat_stream_core(
        {"messages": [{"role": "user", "content": "帮我把 MCP 接上"}], "session_id": ""}
    )
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    frames = []
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            parsed = json.loads(line[5:].strip())
        except ValueError:
            continue
        if isinstance(parsed, dict):
            frames.append(parsed)

    retry_frames = [
        f for f in frames
        if f.get("type") == "status" and f.get("phase") == "empty_reply_retry"
    ]
    assert retry_frames, [f.get("type") for f in frames]
    assert "补写最终答复" in retry_frames[0].get("message", "")
    assert len(calls) == 2
    assert calls[1] == ai_module._EMPTY_REPLY_NUDGE_PROMPT
    assert any(
        f.get("type") == "content" and "最终答复在这里" in (f.get("content") or "")
        for f in frames
    )
    assert any(f.get("type") == "done" for f in frames)


@pytest.mark.asyncio
async def test_new_session_seed_uses_context_compressor(tmp_path, monkeypatch):
    """无会话种子：长历史必须先过统一上下文压缩器，再交给内核 prompt。"""
    from types import SimpleNamespace

    from app.api import ai as ai_module
    import app.services.context_compressor as cc

    captured: dict = {}

    async def fake_compress(messages, **kwargs):
        return SimpleNamespace(
            compressed=True,
            degraded=False,
            messages=[
                {"role": "system", "content": "SUMMARY-MARK"},
                {"role": "user", "content": "最新问题"},
            ],
            original_tokens=90000,
            compressed_tokens=3000,
            reason="test",
            to_response=lambda: {"state": "compressed", "reason": "test"},
        )

    monkeypatch.setattr(cc, "compress_if_needed", fake_compress)

    async def fake_stream(prompt, **kwargs):
        captured["prompt"] = prompt
        yield {"type": "content", "content": "好"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-seed", "elapsed_s": 1.0, "attempts": ()}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    response = await ai_module._ai_chat_stream_core({
        "messages": [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "OLD-HISTORY-MARK"},
            {"role": "assistant", "content": "OLD-REPLY"},
            {"role": "user", "content": "最新问题"},
        ],
        "session_id": "",
    })
    async for _chunk in response.body_iterator:
        pass

    assert "SUMMARY-MARK" in captured["prompt"]
    assert "OLD-HISTORY-MARK" not in captured["prompt"]
