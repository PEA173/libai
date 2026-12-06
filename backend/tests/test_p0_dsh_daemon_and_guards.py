"""Muse 综合任务书 第一部分 P0（任务一至四）与附录 A-C 双引擎回归测试。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from app.core import agent_guardrails as guardrails
from app.core import dsh_bridge
from app.core import dsh_resident
from app.core import llm_helper


@pytest.mark.asyncio
async def test_resident_kernel_early_exit_logs_stderr_and_returns_fast(caplog):
    """P0-1：子进程启动即退出码 1 时，秒级唤醒并落结构化错误日志（含 boot_id / kind / code / stderr）。"""
    cmd = [
        sys.executable,
        "-c",
        "import sys; sys.stderr.write('Error: Cannot find module bin.js\\n'); sys.stderr.flush(); sys.exit(1)",
    ]
    kernel = dsh_resident.ResidentKernel(
        key="test-early-exit",
        cmd=cmd,
        env=dict(os.environ),
        cwd=os.getcwd(),
        label="test-exit",
    )
    t0 = time.monotonic()
    with caplog.at_level("ERROR", logger="app.core.dsh_resident"):
        ok, reason = await kernel.start()
    elapsed = time.monotonic() - t0
    assert ok is False
    assert elapsed < 3.0, f"应秒级返回，实际耗时 {elapsed:.2f}s"
    assert "code=1" in reason
    assert "kind=missing_dependency" in reason
    assert "Cannot find module bin.js" in reason
    assert any("boot_id=" in r.message and "missing_dependency" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_kernel_for_enters_cooldown_after_start_failure():
    """P0-2：常驻内核启动失败后进入冷却，后续请求直接返回 None 退回每轮 spawn，不重复阻塞。"""
    key = "test-cooldown-key"
    dsh_resident._KERNELS.pop(key, None)
    dsh_resident._FAILED_START_UNTIL.pop(key, None)

    calls = 0

    async def _bad_factory():
        nonlocal calls
        calls += 1
        return dsh_resident.ResidentKernel(
            key=key,
            cmd=[sys.executable, "-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(1)"],
            env=dict(os.environ),
            cwd=os.getcwd(),
            label="bad",
        )

    dsh_resident.register_factory(key, _bad_factory)
    try:
        res1 = await dsh_resident.kernel_for(key)
        res2 = await dsh_resident.kernel_for(key)
        assert res1 is None
        assert res2 is None
        assert calls == 1
    finally:
        dsh_resident._FAILED_START_UNTIL.pop(key, None)
        dsh_resident._FACTORIES.pop(key, None)


def test_read_before_write_guard_blocks_and_exempts_and_reads_agents_md(tmp_path: Path, caplog):
    """P0-3：写前检索硬门禁拦截未检索写入、显式新建豁免落日志、运行时读取 AGENTS.md 落日志。"""
    sid = "test-rbw-session-1"
    guardrails._SESSION_DISCOVERY.pop(sid, None)

    veto = guardrails.check_read_before_write(sid, "write_file", {"path": "foo.py"})
    assert veto is not None
    assert veto.rule_id == "veto_write_without_discovery"

    missing_sid = guardrails.check_read_before_write("", "write_file", {"path": "foo.py"})
    assert missing_sid is not None
    assert missing_sid.rule_id == "veto_write_without_session"

    # 显式新建文件豁免
    assert guardrails.check_read_before_write(sid, "write_file", {"path": "new.py", "create_new": True}) is None

    # 检索后放行
    guardrails.record_session_discovery(sid, "grep_search")
    assert guardrails.check_read_before_write(sid, "write_file", {"path": "foo.py"}) is None
    guardrails._SESSION_DISCOVERY.pop(sid, None)

    # 读取 AGENTS.md
    agents_file = tmp_path / "AGENTS.md"
    agents_file.write_text("# Test Rules\nRule 1: Always test.", encoding="utf-8")
    with caplog.at_level("INFO", logger="app.core.agent_guardrails"):
        text, path_str = guardrails.load_workspace_agents_md(tmp_path)
    assert "Rule 1" in text
    assert str(agents_file) == path_str
    assert any("已读取工作区约定" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_llm_circuit_breaker_and_probe_recovery(monkeypatch):
    """P0-4：供应商连续失败熔断；冷却到期后真实最小探活成功才恢复主流量。"""
    monkeypatch.setenv("LZH_LLM_CIRCUIT_FAILS", "2")
    monkeypatch.setenv("LZH_LLM_CIRCUIT_COOLDOWN_S", "60")
    llm_helper._record_circuit_success("custom", "grok-4.7")

    assert llm_helper._is_circuit_open("custom", "grok-4.7") is False
    llm_helper._record_circuit_failure("custom", "grok-4.7")
    assert llm_helper._is_circuit_open("custom", "grok-4.7") is False
    llm_helper._record_circuit_failure("custom", "grok-4.7")
    assert llm_helper._is_circuit_open("custom", "grok-4.7") is True

    async def _fake_ok(*args, **kwargs):
        return "ok"

    monkeypatch.setattr(llm_helper, "_call_llm_inner", _fake_ok)
    recovered = await llm_helper.probe_provider_for_recovery("custom", "sk-test", "https://example.com/v1", "grok-4.7")
    assert recovered is True
    assert llm_helper._is_circuit_open("custom", "grok-4.7") is False


@pytest.mark.asyncio
async def test_resident_unknown_option_is_permanently_skipped():
    """官方 CLI 不支持 --resident：只启动一次，后续直接走每轮 spawn。"""
    key = "test-resident-unsupported"
    dsh_resident.reset_resident_support()
    dsh_resident._KERNELS.pop(key, None)
    calls = 0

    class _UnsupportedKernel:
        def carry_restart_count(self, count):
            return None

        async def start(self):
            return False, "unknown option '--resident'"

    async def _factory():
        nonlocal calls
        calls += 1
        return _UnsupportedKernel()

    dsh_resident.register_factory(key, _factory)
    try:
        assert await dsh_resident.kernel_for(key) is None
        assert await dsh_resident.kernel_for(key) is None
        assert calls == 1
        assert dsh_resident.resident_supported() is False
    finally:
        dsh_resident._FACTORIES.pop(key, None)
        dsh_resident._KERNELS.pop(key, None)
        dsh_resident.reset_resident_support()


def test_total_timeout_env_and_recovery_due(monkeypatch):
    monkeypatch.setenv("LZH_LLM_TOTAL_TIMEOUT_S", "180")
    assert llm_helper._total_timeout_s(120.0) == 180.0
    llm_helper._record_circuit_success("custom", "timeout-model")
    llm_helper._LLM_CIRCUIT_UNTIL[("custom", "timeout-model")] = time.monotonic() - 1
    assert llm_helper._is_circuit_open("custom", "timeout-model") is False
    assert llm_helper._circuit_recovery_due("custom", "timeout-model") is True


@pytest.mark.asyncio
async def test_failed_probe_keeps_circuit_and_does_not_clear_failures(monkeypatch):
    key = ("custom", "probe-fail")
    llm_helper._record_circuit_success(*key)

    async def _fail_probe(*args, **kwargs):
        raise RuntimeError("probe offline")

    monkeypatch.setattr(llm_helper, "_call_llm_inner", _fail_probe)
    assert await llm_helper.probe_provider_for_recovery(
        "custom", "sk-test", "https://example.com/v1", "probe-fail"
    ) is False
    assert llm_helper._LLM_CIRCUIT_FAILS[key] >= 1
    llm_helper._record_circuit_success(*key)


@pytest.mark.asyncio
async def test_call_llm_probes_expired_circuit_before_primary(monkeypatch):
    """单候选冷却到期也必须先探活；探活失败不得直接请求主模型。"""
    from fastapi import HTTPException

    async def _fake_log_inference(*args, **kwargs):
        return None

    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: [])
    monkeypatch.setattr(llm_helper, "_load_fallback_config", lambda: {"enabled": False})
    monkeypatch.setattr(llm_helper, "validate_and_resolve_model", lambda **kwargs: (
        "custom", "probe-primary", "sk-test", "https://example.com/v1", "cfg-probe"
    ))
    monkeypatch.setattr(llm_helper, "_record_token_usage", lambda *a, **k: None)
    monkeypatch.setattr(llm_helper, "log_inference", _fake_log_inference)
    monkeypatch.setattr(llm_helper, "get_current_session", lambda: "")
    monkeypatch.setattr(
        "app.core.key_rotator.get_key_pool_manager", lambda: _NoKeyPoolManager()
    )

    async def _probe_fail(*args, **kwargs):
        return False

    calls = []

    async def _inner(*args, **kwargs):
        calls.append(args)
        return "unexpected"

    monkeypatch.setattr(llm_helper, "probe_provider_for_recovery", _probe_fail)
    monkeypatch.setattr(llm_helper, "_call_llm_inner", _inner)
    llm_helper._record_circuit_failure("custom", "probe-primary")
    llm_helper._LLM_CIRCUIT_UNTIL[("custom", "probe-primary")] = time.monotonic() - 1
    try:
        with pytest.raises(HTTPException) as ei:
            await llm_helper.call_llm(
                [{"role": "user", "content": "hi"}],
                model="probe-primary", provider="custom",
                api_key="sk-test", base_url="https://example.com/v1",
                no_fallback=True,
            )
        assert ei.value.status_code == 503
        assert calls == [], "探活失败后不应直接调用主模型"
    finally:
        llm_helper._record_circuit_success("custom", "probe-primary")


class _NoKeyPoolManager:
    async def get_pool(self, base_url):
        return None


def test_resident_per_turn_carries_product_session_id():
    payload = dsh_bridge._resident_turn_context(
        novel_id=None, web_search=None, cand=None, chat_session_id="chat-session-a",
    )
    assert payload["env"]["LZH_SESSION_ID"] == "chat-session-a"
    cleared = dsh_bridge._resident_turn_context(
        novel_id=None, web_search=None, cand=None, chat_session_id="",
    )
    assert cleared["env"]["LZH_SESSION_ID"] is None


def test_spawn_env_injects_and_clears_product_session_id(monkeypatch):
    """spawn 不能继承父进程/上一轮的 sid；有当前会话时必须原样注入。"""
    monkeypatch.setenv("LZH_SESSION_ID", "stale-parent-session")
    monkeypatch.setattr(dsh_bridge, "_inject_provider_key", lambda env, **kwargs: (True, "ok"))
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda *args, **kwargs: (True, "ok"))
    monkeypatch.setattr(dsh_bridge, "resolve_gate_url", lambda env: ("http://127.0.0.1:8000", "test"))

    env, why = dsh_bridge._build_env(
        "lzh-assistant", "lzh-assistant", candidate={"provider": "deepseek", "modelId": "m"},
        session_id="chat-spawn-session", author_rules=False,
    )
    assert env is not None, why
    assert env["LZH_SESSION_ID"] == "chat-spawn-session"

    cleared, why2 = dsh_bridge._build_env(
        "lzh-assistant", "lzh-assistant", candidate={"provider": "deepseek", "modelId": "m"},
        session_id="", author_rules=False,
    )
    assert cleared is not None, why2
    assert "LZH_SESSION_ID" not in cleared


def test_no_hardcoded_g_drive_and_engine_switch_tracking():
    """附录 A-C：不再硬编码 G: 开发机路径；引擎切换留痕可查。"""
    assert "G:\\" not in dsh_bridge.DEFAULT_CLI_ENTRY
    rec = dsh_resident.record_engine_switch("dsh", "native_fallback", "spawn_error:missing_cli", waited_s=0.4)
    st = dsh_resident.current_engine_status()
    assert st["engine"] == "native_fallback"
    assert st["last_switch"]["reason"] == "spawn_error:missing_cli"
    assert rec["waited_s"] == 0.4
    dsh_resident.record_engine_switch("native_fallback", "dsh", "restored", waited_s=0.0)
