"""T-456 · 权限档从「进程身份」改成「会话属性」的回归测试。

不 spawn 真 node、不联网、不动模型配置：用傀儡内核（与 P-10/P-13 同一份协议）
+ 猴补 profile/env，断言的是**会话级权限**这一层：

  1. 进程身份只含进程属性 ⇒ 四个权限档命中同一个 key、同一个 profile；
  2. 一个进程同时服务两个不同档的会话：两个都答完、pid 只有一个，
     且每轮请求体各自带着自己的 permission（P-13 的字段）；
  3. 只读档的沙箱档是 read-only（写被内核拒），auto/完全档是 danger-full-access；
     审批策略四档一律 ask（T-443 不许被沙箱放开拖成 never）；
  4. 部署显式改道（LZH_DSH_KERNEL_SANDBOX）只许更严 —— 不许把只读会话放开；
  5. 会话台账有界（LRU 上限 + 过期清理）；进程登记表也有上限且不敢动正在跑的；
  6. 降级开关 LZH_TIER_PER_PROCESS=1 整条退回旧行为（换档 = 换进程）。

真机数字与权限拒绝证据见 docs/T-456-会话级权限.md。
"""
import asyncio
import json
import os
import sys
import textwrap

import pytest

from app.core import dsh_bridge, dsh_resident


FAKE_KERNEL = textwrap.dedent(
    '''
    import json, os, sys

    LOG = os.environ.get("FAKE_LOG") or ""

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
        if LOG:
            with open(LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "sessionId": req.get("sessionId"),
                    "permission": req.get("permission"),
                    "turn": turn,
                }, ensure_ascii=False) + "\\n")
        write({"type": "session", "sessionId": req.get("sessionId") or "session-t456"})
        write({"type": "status", "phase": "turn_start", "turn": turn})
        write({"type": "thinking", "content": "想法"})
        write({"type": "text", "text": "收到"})
        write({"type": "final", "text": "收到"})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


class _Probe:
    url = "http://127.0.0.1:8108/api/agent/authorize"
    reached = True
    detail = "test"


@pytest.fixture()
def fake_cmd(tmp_path):
    script = tmp_path / "fake_resident_t456.py"
    script.write_text(FAKE_KERNEL, encoding="utf-8")
    return [sys.executable, str(script)]


@pytest.fixture()
def fake_log(tmp_path, monkeypatch):
    path = tmp_path / "requests.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(path))
    return path


@pytest.fixture(autouse=True)
def _clean_state():
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    dsh_resident.reset_session_permissions()
    yield
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()
    dsh_resident.reset_session_permissions()


CAND = {"provider": "nvidia", "modelId": "nvidia/nemotron", "baseUrl": "https://n/v1"}


def _patch_kernel(monkeypatch, fake_cmd):
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "test"))
    monkeypatch.setattr(
        dsh_bridge,
        "_build_env",
        lambda *a, **kw: (
            {"PYTHONIOENCODING": "utf-8", "FAKE_LOG": os.environ.get("FAKE_LOG") or ""},
            "test",
        ),
    )

    async def _fake_kernel(name, env, signature, label=""):
        return dsh_resident.ResidentKernel(
            key=signature,
            cmd=fake_cmd,
            env=env,
            cwd=os.getcwd(),
            label=label or name,
        )

    monkeypatch.setattr(dsh_bridge, "_resident_kernel", _fake_kernel)


async def _round(*, access_mode: str, session_id: str = "", name: str = "lzh-brain-full"):
    timings: dict = {}
    events: list = []
    async for evt in dsh_bridge._resident_stream(
        "只回答两个字：收到",
        name=name,
        gate_profile="global",
        access_mode=access_mode,
        candidates=[CAND],
        session_id=session_id,
        timeout_s=20.0,
        started=0.0,
        timings=timings,
        attempts=[],
        capabilities=(),
        gate_probe=_Probe(),
        novel_id=None,
        web_search=None,
    ):
        events.append(evt)
    return events, timings


# ---------------------------------------------------------------- a) 进程身份
def test_process_identity_ignores_permission_tier(monkeypatch):
    """1) 四个权限档 = 同一份进程身份与同一份 profile（工具面是进程级）。"""
    monkeypatch.delenv(dsh_bridge.TIER_PER_PROCESS_ENV, raising=False)
    monkeypatch.delenv(dsh_bridge.TIER_PER_PROCESS_ENV.replace("LZH", "ASSISTANT"), raising=False)
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    modes = ["read_only", "workspace_write", "auto", "full"]
    sigs = {mode: dsh_bridge.resident_signature("lzh-brain-full", mode) for mode in modes}
    assert len(set(sigs.values())) == 1, sigs
    profiles = {mode: dsh_bridge.kernel_run_profile(None, mode) for mode in modes}
    assert set(profiles.values()) == {dsh_bridge.RESIDENT_PROFILE}, profiles


def test_degraded_switch_restores_tier_as_process_identity(monkeypatch):
    """1b) 降级开关：换档重新变成换进程（profile 也按档取）。"""
    monkeypatch.setenv(dsh_bridge.TIER_PER_PROCESS_ENV, "1")
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    auto = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    ro = dsh_bridge.resident_signature("lzh-brain", "read_only")
    assert auto != ro
    assert dsh_bridge.kernel_run_profile(None, "read_only") == "lzh-brain"
    assert dsh_bridge.kernel_run_profile(None, "auto") == "lzh-brain-rw"


# ------------------------------------------------------- b) 一个进程两个档
def test_one_process_serves_two_sessions_with_different_permissions(
    monkeypatch, fake_cmd, fake_log
):
    """2) 两窗口不同档并发提问：两个都答完、pid 只有一个、各自带自己的权限。"""
    monkeypatch.delenv(dsh_bridge.TIER_PER_PROCESS_ENV, raising=False)
    _patch_kernel(monkeypatch, fake_cmd)

    async def scenario():
        (auto_evts, _auto_t), (ro_evts, _ro_t) = await asyncio.gather(
            _round(access_mode="auto", session_id="session-window-a"),
            _round(access_mode="read_only", session_id="session-window-b"),
        )
        kernel = dsh_resident.running_kernels()[0]
        stats = kernel.stats()
        ledger = dsh_resident.SESSION_PERMISSIONS.stats()
        pid = kernel.pid
        await kernel.stop()
        return auto_evts, ro_evts, stats, ledger, pid

    auto_evts, ro_evts, stats, ledger, pid = asyncio.run(scenario())

    assert auto_evts and ro_evts, (auto_evts, ro_evts)
    assert auto_evts[-1]["type"] == "done"
    assert ro_evts[-1]["type"] == "done"
    assert auto_evts[-1]["resident"]["pid"] == ro_evts[-1]["resident"]["pid"] == pid
    assert stats["turns"] == 2, "两轮都跑在同一个进程上"

    seen = [json.loads(line) for line in fake_log.read_text(encoding="utf-8").splitlines() if line]
    assert len(seen) == 2
    by_session = {item["sessionId"]: item["permission"] for item in seen}
    assert by_session["session-window-a"]["sandbox"] == "danger-full-access"
    assert by_session["session-window-b"]["sandbox"] == "read-only"
    # 审批策略不许因为沙箱放开而变成 never（T-443）
    assert {item["approval"] for item in by_session.values()} == {"ask"}
    assert ledger["sessions"] == 2, ledger


def test_same_process_second_turn_has_no_mount_time(monkeypatch, fake_cmd):
    """2b) 换档不重建：同一会话 auto → read_only，pid 不变、第二轮 t_boot_s=0。"""
    monkeypatch.delenv(dsh_bridge.TIER_PER_PROCESS_ENV, raising=False)
    _patch_kernel(monkeypatch, fake_cmd)

    async def scenario():
        first, t1 = await _round(access_mode="auto", session_id="session-switch")
        second, t2 = await _round(access_mode="read_only", session_id="session-switch")
        kernel = dsh_resident.running_kernels()[0]
        pid = kernel.pid
        await kernel.stop()
        return first, t1, second, t2, pid

    first, t1, second, t2, pid = asyncio.run(scenario())
    assert first[-1]["resident"]["pid"] == second[-1]["resident"]["pid"] == pid
    assert t1["t_boot_s"] > 0, "首轮付了挂载"
    assert t2["t_boot_s"] == 0.0, "换档后的这一轮不含挂载时间"
    assert second[-1]["resident"]["reused"] is True


# ------------------------------------------------------------- c) 档位映射
def test_sandbox_mapping_is_per_tier(monkeypatch):
    """3) 只读会话必须真的只读；auto/完全档放开围栏（越界交给梨侧门禁）。"""
    monkeypatch.delenv(dsh_bridge.KERNEL_SANDBOX_ENV, raising=False)
    assert dsh_bridge.resident_sandbox_mode("read_only") == "read-only"
    assert dsh_bridge.resident_sandbox_mode("workspace_write") == "workspace-write"
    assert dsh_bridge.resident_sandbox_mode("auto") == "danger-full-access"
    assert dsh_bridge.resident_sandbox_mode("full") == "danger-full-access"


def test_deployment_override_can_only_tighten(monkeypatch):
    """4) 部署改道只许更严：不许把只读会话放开成可写。"""
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "danger-full-access")
    assert dsh_bridge.resident_sandbox_mode("read_only") == "read-only"
    assert dsh_bridge.resident_sandbox_mode("auto") == "danger-full-access"
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "read-only")
    assert dsh_bridge.resident_sandbox_mode("auto") == "read-only"
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "workspace-write")
    assert dsh_bridge.resident_sandbox_mode("workspace_write") == "workspace-write"
    assert dsh_bridge.resident_sandbox_mode("full") == "workspace-write"


def test_session_permission_keeps_approval_ask_even_for_full(monkeypatch):
    """3b) 四档一律 ask（T-443：沙箱放开不等于不再问）。"""
    monkeypatch.delenv(dsh_bridge.APPROVAL_OVERRIDE_ENV, raising=False)
    for mode in ("read_only", "workspace_write", "auto", "full"):
        assert dsh_bridge.resident_session_permission(mode)["approval"] == "ask"


# ------------------------------------------------------------- e) 有界内存
def test_session_ledger_is_bounded(monkeypatch):
    """5) 会话台账：LRU 上限 + 过期清理（跑多少会话都不许无限涨）。"""
    ledger = dsh_resident.SessionPermissions(cap=3, ttl_s=60.0)
    for index in range(10):
        ledger.remember("session-%d" % index, {"sandbox": "read-only"})
    stats = ledger.stats()
    assert stats["sessions"] == 3
    assert ledger.get("session-0") is None
    assert ledger.get("session-9") == {"sandbox": "read-only"}

    # 过期：把 TTL 缩到极小 ⇒ 下一次读就清掉
    ledger = dsh_resident.SessionPermissions(cap=8, ttl_s=0.01)
    ledger.remember("session-x", {"sandbox": "auto"})
    import time as _time

    _time.sleep(0.05)
    assert ledger.get("session-x") is None
    assert ledger.stats()["sessions"] == 0


def test_session_ledger_reads_env_cap(monkeypatch):
    """5b) 上限可由环境变量改，reset 之后生效（运维口径）。"""
    monkeypatch.setenv(dsh_resident.SESSION_CAP_ENV, "5")
    dsh_resident.reset_session_permissions()
    assert dsh_resident.SESSION_PERMISSIONS.stats()["cap"] == 5
    assert dsh_resident.session_cap() == 5


# ------------------------------------------------- d) 能力闸门（resident 口径）
def _fake_profile_full(monkeypatch):
    monkeypatch.setattr(
        dsh_bridge, "_profile_tool_surface",
        lambda name: (dsh_bridge.NATIVE_ALLOWED_FULL, frozenset(), ""),
    )
    monkeypatch.setattr(dsh_bridge, "_load_tool_face", lambda: ({"tools": [], "write_tools": []}, ""))
    monkeypatch.setattr(dsh_bridge, "_profile_attaches_our_face", lambda name: (True, "ok"))


def test_capability_check_judges_session_sandbox_in_resident_mode(monkeypatch):
    """6) 常驻口径：工具面是进程级的，窄档靠会话级沙箱兜 —— 证据必须写出来。"""
    monkeypatch.delenv(dsh_bridge.KERNEL_SANDBOX_ENV, raising=False)
    _fake_profile_full(monkeypatch)

    cap = dsh_bridge._check_tool_whitelist(
        dsh_bridge.RESIDENT_PROFILE, "global", access_mode="read_only", resident=True
    )
    assert cap.ok, cap.evidence
    assert "会话级" in cap.evidence and "read-only" in cap.evidence

    strict = dsh_bridge._check_tool_whitelist(
        dsh_bridge.RESIDENT_PROFILE, "global", access_mode="read_only", resident=False
    )
    assert not strict.ok, "非常驻口径仍按静态允许集判（棘轮不许被拆掉）"
    assert "越出本档权限" in strict.evidence


def test_capability_check_refuses_loosened_read_only(monkeypatch):
    """6b) 只读档的会话级沙箱被放宽 ⇒ 判未接通（不许静默放宽）。"""
    _fake_profile_full(monkeypatch)
    monkeypatch.setattr(dsh_bridge, "resident_sandbox_mode", lambda mode=None: "workspace-write")
    cap = dsh_bridge._check_tool_whitelist(
        dsh_bridge.RESIDENT_PROFILE, "global", access_mode="read_only", resident=True
    )
    assert not cap.ok
    assert "被放宽" in cap.evidence
