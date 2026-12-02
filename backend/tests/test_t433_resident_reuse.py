"""T-433 · 常驻内核「每轮都在重启」的回归测试。

不 spawn 真 node、不联网、不动模型配置：用傀儡内核（与 P-10 的 --resident 同一份协议）
+ 猴补 profile/env，断言的是**进程生命周期**这一层：

  1. 进程身份不含模型（换模型不许换进程身份）；
  2. 连续三轮命中同一个 pid，第 2/3 轮 t_boot_s = 0（首字里没有挂载时间）；
  3. 模型钉死：候选顺序变了也沿用同一个模型，不再每轮重新解析；
  4. 失效条件：用户换选中模型 / 钉死的模型进冷却 / 模型从配置里消失 ⇒ 才重建；
  5. 崩溃自愈保留（进程被杀 ⇒ 下一轮自动重启，模型不跟着乱换）；
  6. 空闲回收门槛 ≥ 10 分钟，且真的会回收（可配置缩短，日志留痕）。

真机数字见 docs/T-433-常驻内核复用.md。
"""
import asyncio
import json
import os
import sys
import textwrap

import pytest

from app.core import dsh_bridge, dsh_resident


# 傀儡内核：与 P-10 的 headless --resident 同一份协议（行请求 / NDJSON / turn_end）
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
        write({"type": "session", "sessionId": req.get("sessionId") or "session-t433"})
        write({"type": "status", "phase": "turn_start", "turn": turn})
        write({"type": "thinking", "content": "想法"})
        write({"type": "text", "text": "收到"})
        write({"type": "final", "text": "收到"})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


@pytest.fixture()
def fake_cmd(tmp_path):
    script = tmp_path / "fake_resident_t433.py"
    script.write_text(FAKE_KERNEL, encoding="utf-8")
    return [sys.executable, str(script)]


@pytest.fixture(autouse=True)
def _clean_resident_state():
    """每个用例一份干净登记表。

    进程一律在用例自己的事件循环里停（见各 scenario 的 kernel.stop()）：
    在**另一个**循环里 stop 上一轮的子进程 transport 只会换来
    "Event loop is closed" 噪音，测不出任何东西。
    """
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


def _patch_kernel(monkeypatch, fake_cmd):
    """把「造内核」换成傀儡内核；profile/env 一律成功（这一层不是被测对象）。"""
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "test"))
    monkeypatch.setattr(
        dsh_bridge, "_build_env", lambda *a, **kw: ({"PYTHONIOENCODING": "utf-8"}, "test")
    )

    async def _fake_kernel(name, env, signature, label=""):
        return dsh_resident.ResidentKernel(
            key=signature,
            cmd=fake_cmd,
            env=env or {"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label=label or name,
        )

    monkeypatch.setattr(dsh_bridge, "_resident_kernel", _fake_kernel)


async def _round(candidates, *, novel_id=None, web_search=None):
    timings: dict = {}
    attempts: list = []
    events = []
    async for evt in dsh_bridge._resident_stream(
        "只回答两个字：收到",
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
        novel_id=novel_id,
        web_search=web_search,
    ):
        events.append(evt)
    return events, timings, attempts


AGNES = {"provider": "agnes", "modelId": "agnes-2.5-flash", "baseUrl": "https://a/v1"}
NVIDIA = {"provider": "nvidia", "modelId": "nvidia/nemotron", "baseUrl": "https://n/v1"}
DEEPSEEK = {"provider": "deepseek", "modelId": "deepseek-chat", "baseUrl": "https://d/v1"}


def test_signature_has_no_model_and_is_stable_across_turns():
    """1) 进程身份只含不变维度：同配置恒等，且不含模型/作品/联网字样（T-434）。"""
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    assert sig == dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    assert "agnes" not in sig and "nvidia" not in sig
    # T-434：作品作用域 / 联网开关**不再是**进程身份 —— 它们随每轮请求下发
    assert "novel=" not in sig and "web=" not in sig
    # T-456：权限档也不再是进程身份（会话属性，每轮 P-13 下发）⇒ 两档同一个进程
    assert dsh_bridge.resident_signature("lzh-brain-rw", "read_only") == sig
    assert dsh_bridge.resident_signature("lzh-brain-rw", "full") == sig
    # 真正的进程属性照旧算数：换 profile 就是换进程
    assert dsh_bridge.resident_signature("lzh-brain-full", "auto") != sig


def test_three_rounds_share_one_pid_and_second_round_has_no_boot(monkeypatch, fake_cmd):
    """2) 连续三轮同一个 pid；第 2/3 轮 reused=True 且 t_boot_s=0（首字不含挂载）。"""
    _patch_kernel(monkeypatch, fake_cmd)

    async def scenario():
        r1, t1, _ = await _round([AGNES, NVIDIA])
        pid = (r1[-1].get("resident") or {}).get("pid")
        r2, t2, _ = await _round([AGNES, NVIDIA])
        r3, t3, _ = await _round([AGNES, NVIDIA])
        kernel = dsh_resident.running_kernels()[0]
        stats = kernel.stats()
        await kernel.stop()
        return (pid, t1, (r2[-1], t2), (r3[-1], t3), stats)

    pid, t1, (done2, t2), (done3, t3), stats = asyncio.run(scenario())
    assert pid and pid > 0
    assert t1["t_boot_s"] > 0                      # 第一轮真的付了挂载
    assert done2["type"] == "done" and done3["type"] == "done"
    assert done2["resident"]["pid"] == pid         # 三轮同一个 pid
    assert done3["resident"]["pid"] == pid
    assert done2["resident"]["reused"] is True
    assert done3["resident"]["reused"] is True
    assert t2["t_boot_s"] == 0.0                   # 复用轮：首字里没有挂载时间
    assert t3["t_boot_s"] == 0.0
    assert stats["turns"] == 3                     # 同一个进程跑了三轮
    # 模型钉在进程上：三轮报出来的模型都是第一轮那条（不每轮重新解析）
    assert [a.provider for a in done3["attempts"]] == ["agnes"]


def test_plan_reuses_process_and_hot_switches_within_provider():
    """3) T-434：同一供应商换模型走**进程内热切换**（不重建，trials[0] = 这一轮的模型）。

    进程挂在 nvidia 上（上一轮退到 nvidia/nemotron），用户把选中的换成了同供应商的
    nvidia 另一条 ⇒ 不需要新进程，每轮 model 覆盖即可。
    """
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    dsh_bridge._pin_resident(sig, NVIDIA, selected=AGNES)
    same_provider = {"provider": "nvidia", "modelId": "nvidia/nemotron-2", "baseUrl": "https://n/v1"}

    async def scenario():
        return await dsh_bridge._resident_plan(sig, [same_provider, NVIDIA])

    trials, reuse_first = asyncio.run(scenario())
    assert reuse_first is True
    assert trials[0]["modelId"] == "nvidia/nemotron-2"     # 这一轮真的换成它（热切换）
    assert [c["modelId"] for c in trials[1:]] == ["nvidia/nemotron"]
    assert dsh_bridge.resident_pin(sig) is not None


def test_plan_keeps_pinned_model_when_selected_one_merely_cools(monkeypatch):
    """3b) 选中模型因为冷却被沉底（是我们自己排的序）⇒ 不是用户换模型，继续复用。"""
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    dsh_bridge._pin_resident(sig, NVIDIA, selected=AGNES)
    dsh_bridge.record_candidate_failure(AGNES, kind="timeout", reason="超时")

    async def _stop(key, *, reason=""):
        return True

    monkeypatch.setattr(dsh_resident, "stop_kernel", _stop)

    async def scenario():
        ordered = dsh_bridge.order_candidates_for_attempt([AGNES, NVIDIA])
        return await dsh_bridge._resident_plan(sig, ordered)

    trials, reuse_first = asyncio.run(scenario())
    assert reuse_first is True
    assert trials[0]["provider"] == "nvidia"
    assert dsh_bridge.resident_pin(sig) is not None


def test_plan_rebuilds_only_for_cross_provider_switch(monkeypatch):
    """4a) T-434：换**供应商**仍要重建一次 —— 受管路由段只登记一家供应商。

    这是唯一剩下的"必须换进程"的模型场景；日志里必须写明原因（不是静默换 pid）。
    """
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    dsh_bridge._pin_resident(sig, NVIDIA, selected=AGNES)
    stopped = []

    async def _stop(key, *, reason=""):
        stopped.append((key, reason))
        return True

    monkeypatch.setattr(dsh_resident, "stop_kernel", _stop)

    async def scenario():
        return await dsh_bridge._resident_plan(sig, [DEEPSEEK, AGNES, NVIDIA])

    trials, reuse_first = asyncio.run(scenario())
    assert reuse_first is False
    assert trials[0]["provider"] == "deepseek"
    assert stopped and "跨供应商" in stopped[0][1]
    assert dsh_bridge.resident_pin(sig) is None


def test_plan_drops_pin_when_pinned_model_cools(monkeypatch):
    """4b) 钉死的模型自己刚失败过（冷却中）且首选是另一家 ⇒ 让位（重建一次）。"""
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    dsh_bridge._pin_resident(sig, NVIDIA, selected=NVIDIA)
    dsh_bridge.record_candidate_failure(NVIDIA, kind="timeout", reason="超时")

    async def _stop(key, *, reason=""):
        return True

    monkeypatch.setattr(dsh_resident, "stop_kernel", _stop)

    async def scenario():
        ordered = dsh_bridge.order_candidates_for_attempt([NVIDIA, AGNES])
        return await dsh_bridge._resident_plan(sig, ordered)

    trials, reuse_first = asyncio.run(scenario())
    assert reuse_first is False
    assert trials[0]["provider"] == "agnes"


def test_plan_drops_pin_when_model_removed(monkeypatch):
    """4c) 钉死的模型已从配置里删掉 ⇒ 按配置重新选。"""
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    dsh_bridge._pin_resident(sig, NVIDIA, selected=NVIDIA)

    async def _stop(key, *, reason=""):
        return True

    monkeypatch.setattr(dsh_resident, "stop_kernel", _stop)

    async def scenario():
        return await dsh_bridge._resident_plan(sig, [AGNES])

    trials, reuse_first = asyncio.run(scenario())
    assert reuse_first is False
    assert trials[0]["provider"] == "agnes"


def test_crash_restarts_and_keeps_pinned_model(monkeypatch, fake_cmd):
    """5) 崩溃自愈保留：进程被杀 ⇒ 下一轮自动重启、pid 变了、模型不跟着换。"""
    _patch_kernel(monkeypatch, fake_cmd)

    async def scenario():
        r1, _t1, _ = await _round([NVIDIA, AGNES])
        old_pid = (r1[-1].get("resident") or {}).get("pid")
        kernel = dsh_resident.running_kernels()[0]
        kernel._proc.kill()
        await kernel._proc.wait()
        # 再走一轮：管理器应当自己把进程拉回来（同一签名 = 同一模型）
        r2, t2, _ = await _round([NVIDIA, AGNES])
        fresh = dsh_resident.running_kernels()[0]
        stats = fresh.stats()
        alive = fresh.alive
        await fresh.stop()
        return old_pid, r2[-1], t2, stats, alive

    old_pid, done2, t2, stats, alive = asyncio.run(scenario())
    assert done2["type"] == "done"
    assert done2["resident"]["pid"] != old_pid      # 真的换了进程（被杀的那个回不来）
    assert stats["restarts"] >= 1                   # 记了重启次数（日志里也有）
    assert t2["t_boot_s"] > 0                       # 重启这一轮重新付了挂载
    assert alive


def test_idle_limit_is_at_least_ten_minutes(monkeypatch):
    """6a) 回收门槛 ≥ 10 分钟（"几乎每轮回收"是病，不是策略）。"""
    monkeypatch.delenv(dsh_resident.IDLE_ENV, raising=False)
    assert dsh_resident.DEFAULT_IDLE_S >= 600.0
    assert dsh_resident.idle_timeout_s() >= 600.0
    monkeypatch.setenv(dsh_resident.IDLE_ENV, "0.05")
    assert dsh_resident.idle_timeout_s() == pytest.approx(0.05)


def test_idle_reaps_process_and_logs(monkeypatch, fake_cmd, caplog):
    """6b) 到点回收真的发生，并且日志写明是"空闲回收"（不是静默消失）。"""
    monkeypatch.setenv(dsh_resident.IDLE_ENV, "0.05")
    orig_sleep = asyncio.sleep

    async def _fast_sleep(_seconds, *a, **kw):
        await orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    async def scenario():
        kernel = dsh_resident.ResidentKernel(
            key="test|idle",
            cmd=fake_cmd,
            env={"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label="idle",
        )
        ok, why = await kernel.start()
        assert ok, why
        pid = kernel.pid
        await asyncio.wait_for(kernel._idle_task, timeout=10)
        return kernel, pid

    with caplog.at_level("INFO"):
        kernel, pid = asyncio.run(scenario())
    assert kernel.alive is False
    assert kernel.pid == pid
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "空闲" in text and "回收" in text


def test_kernel_for_reuses_same_process_and_evicts_only_on_signature_change(monkeypatch, fake_cmd):
    """7) 同一签名恒等复用；不同签名**并存**（T-456：不再一换签名就踢掉别人）。"""
    dsh_resident.register_factory("test|reuse", _factory_for(fake_cmd))

    async def scenario():
        k1 = await dsh_resident.kernel_for("test|reuse")
        k2 = await dsh_resident.kernel_for("test|reuse")
        same = k1 is k2 and k1.pid == k2.pid
        dsh_resident.register_factory("test|other", _factory_for(fake_cmd))
        k3 = await dsh_resident.kernel_for("test|other")
        different = k3 is not k1 and k3.pid != k1.pid
        # T-456：另一个签名起来时，前一个进程**仍然活着** —— 两个工作区/两份 profile
        # 各自服务自己的会话，谁也不许把对方踢掉（旧实现在这里会 stop 掉 k1）
        both_alive = k1.alive and k3.alive
        await k3.stop()
        await k1.stop()
        return same, different, both_alive

    same, different, both_alive = asyncio.run(scenario())
    assert same, "同一签名必须复用同一个进程"
    assert different, "签名变了才换进程"
    assert both_alive, "不同签名要并存（换签名不再踢掉别人的进程）"


def test_kernel_registry_is_bounded_and_skips_busy_processes(monkeypatch, fake_cmd):
    """7b) 进程上限：超过上限按 LRU 回收最久没用的，正在跑的绝不动。"""
    monkeypatch.setenv(dsh_resident.KERNEL_CAP_ENV, "2")

    async def scenario():
        keys = ["cap|a", "cap|b", "cap|c"]
        started = []
        for key in keys:
            dsh_resident.register_factory(key, _factory_for(fake_cmd))
            started.append(await dsh_resident.kernel_for(key))
        alive = [k.alive for k in started]
        await dsh_resident.stop_all()
        return alive

    alive = asyncio.run(scenario())
    assert alive == [False, True, True], "超上限时必须回收最久没用的那一个（这里是最早的 a）"


def test_tier_per_process_switch_restores_old_kill_all(monkeypatch, fake_cmd):
    """7c) 降级开关 LZH_TIER_PER_PROCESS=1 ⇒ 回到「一个进程一份配置」。"""
    monkeypatch.setenv(dsh_resident.TIER_PER_PROCESS_ENV, "1")
    dsh_resident.register_factory("deg|a", _factory_for(fake_cmd))

    async def scenario():
        k1 = await dsh_resident.kernel_for("deg|a")
        dsh_resident.register_factory("deg|b", _factory_for(fake_cmd))
        k2 = await dsh_resident.kernel_for("deg|b")
        old_dead = not k1.alive
        await k2.stop()
        return old_dead

    assert asyncio.run(scenario()), "降级模式下换签名必须停掉旧进程（旧的唯一进程行为）"


def _factory_for(fake_cmd):
    async def _factory():
        return dsh_resident.ResidentKernel(
            key="test",
            cmd=fake_cmd,
            env={"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label="fake",
        )

    return _factory
