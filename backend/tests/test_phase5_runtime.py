"""
PHASE 5-G/5-H Runtime 生命周期 + llama-server BLOCKED 检测回归测试（T-RT-01 ~ T-RT-08）

覆盖：
- RuntimeState 状态机枚举（禁止 true/false 表达状态）
- LlamaServerRuntime 权重缺失 → BLOCKED/ERROR 检测
- 二进制缺失 → ERROR 检测
- RuntimeManager 统一委托（start/stop/restart/status/health）
- get_runtime_config / get_runtime_base_url 统一 endpoint 来源
"""
import asyncio
import copy

import pytest

from app.core import runtime_manager as rm
from app.core import llm_helper


def _run(coro):
    return asyncio.run(coro)


# ---------- T-RT-01 状态机枚举完整 ----------
def test_t_rt_01_state_machine_enum():
    expected = {
        "NOT_CONFIGURED", "STOPPED", "STARTING", "LOADING",
        "READY", "RUNNING", "ERROR", "STOPPING",
    }
    actual = {s.value for s in rm.RuntimeState}
    assert expected.issubset(actual)


# ---------- T-RT-02 权重缺失 → BLOCKED/ERROR ----------
def test_t_rt_02_missing_weights_blocked(monkeypatch):
    cfg = {
        "provider": "llama_server",
        "baseUrl": "http://127.0.0.1:8080",
        "host": "127.0.0.1",
        "port": 8080,
        "binaryPath": "backend/bin/llama-server.exe",
        "modelsDir": "backend/data/models",
        "startupArgs": {"ctxSize": 8192, "gpuLayers": 999, "threads": 0, "offline": True, "noWebui": True},
    }
    rt = rm.LlamaServerRuntime(config=cfg)
    # 强制模型解析返回空（权重不存在）
    monkeypatch.setattr(rt, "_resolve_model_path", lambda: "")
    ok = _run(rt.start())
    assert ok is False
    assert rt.state == rm.RuntimeState.ERROR
    assert "BLOCKED" in rt.error


# ---------- T-RT-03 二进制缺失 → ERROR ----------
def test_t_rt_03_binary_missing_error(monkeypatch):
    cfg = {
        "provider": "llama_server",
        "baseUrl": "http://127.0.0.1:8080",
        "host": "127.0.0.1",
        "port": 8080,
        "binaryPath": "backend/bin/llama-server-does-not-exist.exe",
        "modelsDir": "backend/data/models",
        "startupArgs": {},
    }
    rt = rm.LlamaServerRuntime(config=cfg)
    ok = _run(rt.start())
    assert ok is False
    assert rt.state == rm.RuntimeState.ERROR
    assert "二进制不存在" in rt.error


# ---------- T-RT-04 状态转换：STOPPED → STARTING → LOADING/READY ----------
def test_t_rt_04_state_transitions(monkeypatch):
    cfg = {
        "provider": "llama_server",
        "baseUrl": "http://127.0.0.1:8080",
        "host": "127.0.0.1",
        "port": 8080,
        "binaryPath": "backend/bin/llama-server.exe",
        "modelsDir": "backend/data/models",
        "startupArgs": {},
    }
    rt = rm.LlamaServerRuntime(config=cfg)
    # 初始状态：未配置（NOT_CONFIGURED），启动后进入 STARTING → LOADING → READY
    assert rt.state == rm.RuntimeState.NOT_CONFIGURED
    # 模拟权重存在 + 端口空闲 + 启动成功
    monkeypatch.setattr(rt, "_resolve_model_path", lambda: "C:/fake/model.gguf")
    monkeypatch.setattr(rm, "_is_port_open", lambda h, p: False)

    async def fake_wait(timeout=120.0):
        rt._set_state(rm.RuntimeState.LOADING)
        return True

    monkeypatch.setattr(rt, "_wait_until_ready", fake_wait)
    ok = _run(rt.start())
    assert ok is True
    assert rt.state == rm.RuntimeState.READY


# ---------- T-RT-05 stop 后回到 STOPPED ----------
def test_t_rt_05_stop_returns_stopped():
    rt = rm.LlamaServerRuntime()
    _run(rt.stop())
    assert rt.state == rm.RuntimeState.STOPPED


# ---------- T-RT-06 RuntimeManager 统一委托 ----------
def test_t_rt_06_manager_delegation():
    mgr = rm.RuntimeManager()
    assert mgr.ollama is not None
    assert mgr.llama_server is not None
    # 单例一致性
    assert rm.get_runtime_manager() is rm.get_runtime_manager()


# ---------- T-RT-07 get_runtime_config 统一 endpoint 来源 ----------
def test_t_rt_07_runtime_config_endpoint(monkeypatch):
    # 配置优先于内置默认值
    cfg = {
        "runtimeConfig": {
            "llama_server": {"baseUrl": "http://127.0.0.1:9999", "port": 9999},
            "ollama": {"baseUrl": "http://127.0.0.1:11434"},
        }
    }
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    ls_cfg = llm_helper.get_runtime_config("llama_server")
    assert ls_cfg["baseUrl"] == "http://127.0.0.1:9999"
    assert ls_cfg["port"] == 9999
    # 未配置的字段回退到内置默认值
    assert ls_cfg["host"] == "127.0.0.1"
    assert llm_helper.get_runtime_base_url("ollama") == "http://127.0.0.1:11434"


# ---------- T-RT-08 业务层禁止硬编码：endpoint 全部来自配置 ----------
def test_t_rt_08_no_hardcoded_business_endpoint(monkeypatch):
    cfg = {"runtimeConfig": {"ollama": {"baseUrl": "http://127.0.0.1:12345"}}}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: cfg)
    # 业务层读取的是配置值，而非硬编码 11434
    assert llm_helper.get_runtime_base_url("ollama") == "http://127.0.0.1:12345"
