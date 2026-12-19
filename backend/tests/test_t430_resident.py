"""T-430 · 常驻内核（P-10 --resident）的管理器测试。

不 spawn 真内核、不联网、不动模型：用一个 python 傀儡进程实现**同一份协议**
（挂载完成吐 resident_ready、stdin 一行一请求、每轮以 turn_end 收尾），
断言的是「进程生命周期 + 轮次协议 + 崩溃重启」这一层。

真内核的时延数字见 docs/T-430-内核常驻.md（那是实测，不在这里断言）。
"""
import asyncio
import json
import sys
import textwrap

import pytest

from app.core import dsh_bridge, dsh_resident


# 傀儡内核：与 P-10 的 headless --resident 同一份协议（行请求 / NDJSON 事件 / turn_end）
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
        try:
            req = json.loads(line)
        except ValueError:
            write({"type": "error", "message": "bad json"})
            continue
        if req.get("op") == "exit":
            break
        turn += 1
        session = req.get("sessionId") or "session-fake-0000"
        write({"type": "session", "sessionId": session, "cwd": os.getcwd()})
        write({"type": "status", "phase": "turn_start", "turn": turn})
        write({"type": "thinking", "text": "第%d轮的想法。" % turn})
        write({"type": "text", "text": "第%d轮的回答。" % turn})
        write({"type": "final", "text": "第%d轮的回答。" % turn})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


@pytest.fixture()
def fake_kernel_cmd(tmp_path):
    script = tmp_path / "fake_resident.py"
    script.write_text(FAKE_KERNEL, encoding="utf-8")
    return [sys.executable, str(script)]


def _kernel(fake_kernel_cmd, *, key="test|resident"):
    return dsh_resident.ResidentKernel(
        key=key,
        cmd=fake_kernel_cmd,
        env={"PYTHONIOENCODING": "utf-8"},
        cwd=str(__import__("pathlib").Path.cwd()),
        label="fake",
    )


async def _run_turn(kernel, task, session_id=""):
    events = []
    async for evt in kernel.ask(task, session_id=session_id, timeout_s=20):
        events.append(evt)
        if evt.get("type") == dsh_resident.TURN_END_EVENT:
            break
    return events


def test_resident_two_turns_share_one_process(fake_kernel_cmd):
    """a) 进程只起一次：两轮同一个 pid、同一个内核会话、second 轮不再有 ready。"""

    async def scenario():
        kernel = _kernel(fake_kernel_cmd)
        ok, why = await kernel.start()
        assert ok, why
        pid = kernel.pid
        assert kernel.ready

        first = await _run_turn(kernel, "第一问")
        second = await _run_turn(kernel, "第二问", session_id="session-keep-me")

        assert kernel.pid == pid                    # 进程没换
        assert kernel.alive
        assert kernel.turns == 2                    # 同一个进程跑了两轮
        assert kernel.boot_s > 0                    # 挂载耗时只量到一次
        await kernel.stop()
        return first, second, kernel

    first, second, kernel = asyncio.run(scenario())
    types = [e["type"] for e in first]
    assert "session" in types and "thinking" in types and "text" in types
    assert types[-1] == dsh_resident.TURN_END_EVENT
    # 第二轮沿用调用方给的会话 id（会话续接不靠重启进程）
    assert second[0]["type"] == "session"
    assert second[0]["sessionId"] == "session-keep-me"
    assert kernel.alive is False


def test_resident_auto_restarts_after_crash(fake_kernel_cmd):
    """b) 进程被杀 ⇒ 下一轮自动重启并照常回答（不许静默挂掉）。"""

    async def scenario():
        kernel = _kernel(fake_kernel_cmd)
        ok, why = await kernel.start()
        assert ok, why
        old_pid = kernel.pid
        await _run_turn(kernel, "第一问")

        # 模拟崩溃：外部杀掉进程，管理器还没被告知（真实场景就是 node 被 OOM/任务管理器干掉）
        kernel._proc.kill()
        await kernel._proc.wait()

        events = await _run_turn(kernel, "崩了以后再问")
        # 事件循环里取存活状态：出了 asyncio.run 子进程传输已关闭，returncode 会被填上
        return kernel, old_pid, events, kernel.alive

    kernel, old_pid, events, alive_now = asyncio.run(scenario())
    assert kernel.restarts == 1
    assert kernel.pid != old_pid
    assert alive_now
    assert any(e.get("type") == "text" for e in events)
    assert events[-1]["type"] == dsh_resident.TURN_END_EVENT


def test_resident_stop_sends_exit_and_clears(fake_kernel_cmd):
    """c) 关停：发 exit 请求、进程退出、状态回到死。"""

    async def scenario():
        kernel = _kernel(fake_kernel_cmd)
        ok, _why = await kernel.start()
        assert ok
        pid = kernel.pid
        await kernel.stop()
        return kernel, pid

    kernel, pid = asyncio.run(scenario())
    assert kernel.alive is False
    assert kernel.pid == pid        # pid 留着做日志/验收，不是"还在跑"


def test_resident_switch_and_env_toggle(monkeypatch):
    """d) 开关与签名：默认开、显式关；签名只随**进程属性**变化（T-456 起不含权限档）。"""
    monkeypatch.delenv(dsh_resident.RESIDENT_ENV, raising=False)
    assert dsh_resident.residency_enabled() is True
    monkeypatch.setenv(dsh_resident.RESIDENT_ENV, "0")
    assert dsh_resident.residency_enabled() is False
    monkeypatch.setenv(dsh_resident.RESIDENT_ENV, "1")
    assert dsh_resident.residency_enabled() is True

    base = dsh_bridge.resident_signature("lzh-assistant", "global")
    same = dsh_bridge.resident_signature("lzh-assistant", "global")
    other_profile = dsh_bridge.resident_signature("lzh-brain-rw", "global")
    other_mode = dsh_bridge.resident_signature("lzh-assistant", "read_only")
    assert base == same
    assert base != other_profile        # 换 profile ⇒ 换进程
    # T-456：权限档**不再是**进程身份 —— 它是会话属性，每轮随请求下发（P-13 的
    # permission）。两个窗口不同档必须命中同一个 pid，否则又会互相踢。
    assert base == other_mode
    # 降级开关一开，旧口径整条回来：换档 ⇒ 换进程
    monkeypatch.setenv(dsh_bridge.TIER_PER_PROCESS_ENV, "1")
    assert (
        dsh_bridge.resident_signature("lzh-assistant", "global")
        != dsh_bridge.resident_signature("lzh-assistant", "read_only")
    )
    monkeypatch.delenv(dsh_bridge.TIER_PER_PROCESS_ENV, raising=False)
    # T-434：作品 / 联网 / 模型都**不在**签名里 —— 它们是每轮事实（P-11 的 env / model
    # 覆盖），换它们不许改变进程身份（改了就等于"切作品要重建"，那正是本任务去掉的）
    assert "nvidia" not in base and "agnes" not in base
    assert "novel=" not in base and "web=" not in base


def test_resident_stream_yields_nothing_when_env_unbuildable(monkeypatch):
    """e) 回退安全：常驻这条快路起不来时必须一条都不 yield，好让老路径接手。"""

    async def scenario():
        monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand: (True, ""))
        monkeypatch.setattr(
            dsh_bridge, "_build_env",
            lambda *a, **kw: (None, "no key"),
        )
        events = []
        async for evt in dsh_bridge._resident_stream(
            "问一句",
            name="lzh-assistant",
            gate_profile="lzh-assistant",
            access_mode="global",
            candidates=[{"provider": "p", "modelId": "m"}],
            session_id="",
            timeout_s=5.0,
            started=0.0,
            timings={},
            attempts=[],
            capabilities=(),
            gate_probe=type("P", (), {"url": "", "reached": True})(),
            novel_id=None,
            web_search=None,
        ):
            events.append(evt)
        return events

    assert asyncio.run(scenario()) == []


def test_resident_argv_uses_env_switch():
    """f) 二开：不再传官方不认的 --resident，改由 LZH_DSH_RESIDENT=1 切常驻循环。"""
    cmd, cwd = dsh_bridge._resident_argv("lzh-assistant")
    assert "--resident" not in cmd
    assert dsh_bridge.DSH_JSON_FLAG in cmd
    assert "--profile" in cmd and "lzh-assistant" in cmd
    assert cwd and isinstance(cwd, str)
    from app.core import dsh_resident as R

    assert R._resident_env({})["LZH_DSH_RESIDENT"] == "1"



def test_resident_ping_and_alive_poll(fake_kernel_cmd):
    """g) 心跳探活与 poll 感知：alive 在底层进程被 kill 时无需外部 wait 即可感知死亡。"""

    async def scenario():
        kernel = _kernel(fake_kernel_cmd)
        ok, why = await kernel.start()
        assert ok, why
        assert await kernel.ping() is True

        # 直接杀底层子进程
        transport = getattr(kernel._proc, "_transport", None)
        subproc = getattr(transport, "_proc", None) if transport else None
        if subproc and hasattr(subproc, "kill"):
            subproc.kill()
            # 稍作等待让操作系统回收底层 pid
            await asyncio.sleep(0.05)
            # 此时尚未在 asyncio 层面调用 wait，但 alive 能够通过 poll 立即感知
            assert kernel.alive is False
            assert await kernel.ping() is False

        await kernel.stop()

    asyncio.run(scenario())


def test_resident_write_failure_auto_heals(fake_kernel_cmd):
    """h) 写请求失败自愈：在写入 stdin 瞬间遇到 BrokenPipe 时，自动就地重启并完成写入。"""

    async def scenario():
        kernel = _kernel(fake_kernel_cmd)
        ok, why = await kernel.start()
        assert ok, why
        old_pid = kernel.pid

        # 模拟 stdin 被关闭导致写入异常
        if kernel._proc and kernel._proc.stdin:
            kernel._proc.stdin.close()

        # 提问应触发就地自愈重启并重试写入，最终成功完成这一轮
        events = await _run_turn(kernel, "写入失败自愈测试")
        assert kernel.pid != old_pid
        assert kernel.restarts >= 1
        assert any(e.get("type") == "text" for e in events)
        assert events[-1]["type"] == dsh_resident.TURN_END_EVENT
        await kernel.stop()

    asyncio.run(scenario())


FAKE_ASK_KERNEL = textwrap.dedent(
    '''
    import json, os, sys

    def write(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
        sys.stdout.flush()

    write({"type": "resident_ready", "pid": os.getpid()})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        op = req.get("op")
        if op == "exit":
            break
        if op == "cancel":
            write({"type": "turn_end", "ok": False, "reason": "cancelled"})
            continue
        if op == "answer":
            write({"type": "user_question_answered", "callId": req.get("callId")})
            write({"type": "text", "text": "已回答"})
            write({"type": "turn_end", "ok": True, "reason": "completed"})
            continue
        if req.get("sessionId") == "park-question":
            write({"type": "user_question", "callId": "q-1", "questions": [{"id": "q", "question": "选哪个？", "options": [{"label": "A"}]}]})
            continue
        write({"type": "text", "text": "ok"})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


def test_resident_new_turn_preempts_question_parked_previous(tmp_path):
    """上一轮停在 ask_user_question 等回答（无人作答）时，新消息必须自动打断旧轮而不是永远排队。"""
    script = tmp_path / "fake_ask_resident.py"
    script.write_text(FAKE_ASK_KERNEL, encoding="utf-8")
    cmd = [sys.executable, str(script)]

    async def scenario():
        kernel = _kernel(cmd)
        ok, why = await kernel.start()
        assert ok, why
        pid = kernel.pid
        parked_seen = []

        async def parked_turn():
            async for evt in kernel.ask("旧问题", session_id="park-question", timeout_s=20):
                parked_seen.append(evt)

        parked_task = asyncio.create_task(parked_turn())
        for _ in range(150):
            if kernel._question_turn:
                break
            await asyncio.sleep(0.02)
        assert kernel._question_turn, "旧轮应停在提问上"

        events = []
        async for evt in kernel.ask("用户发来新消息", session_id="fresh", timeout_s=20):
            events.append(evt)

        await asyncio.wait_for(parked_task, timeout=2)
        assert kernel.pid == pid, "打断旧轮即可释放锁，不需要重启内核"
        assert kernel._question_turn == 0
        assert any(e.get("type") == "text" for e in events)
        assert events[-1]["type"] == dsh_resident.TURN_END_EVENT
        assert any(e.get("reason") == "cancelled" for e in parked_seen)
        await kernel.stop()

    asyncio.run(scenario())


def test_resident_check_and_heal_all(fake_kernel_cmd):
    """i) 心跳巡检与全局自愈：遍历登记表发现死亡内核时自动重拉。"""

    async def scenario():
        key = "test|heal_all_target"
        dsh_resident.register_factory(key, lambda: _kernel(fake_kernel_cmd, key=key))
        k = await dsh_resident.kernel_for(key)
        assert k is not None and k.alive
        old_pid = k.pid

        # 关掉该内核模拟意外崩溃
        await k.stop(reason="模拟意外退出")
        assert not k.alive

        # 执行心跳巡检与全局自愈
        results = await dsh_resident.check_and_heal_all()
        assert results.get(key) is True

        new_k = await dsh_resident.kernel_for(key)
        assert new_k is not None and new_k.alive
        assert new_k.pid != old_pid
        await dsh_resident.stop_kernel(key)

    asyncio.run(scenario())
