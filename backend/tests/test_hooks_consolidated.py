"""钩子三套处置（2026-12-19 用户拍板：有用合并、无用下线）防回潮。

判定证据：
- app.core.plugin_hooks：唯一触发点是 sub_agent 生命周期，事件名不在其
  30 种合法名单内、API 拒绝注册，生产零注册者，prompt_inject 从未被消费。
- app.services.hook_system + builtin_hooks：启动注册 24 个打日志空壳，
  全仓零 emit 调用，从未触发。
- app.core.agent_runtime.HookBus：assistant_tool_loop / creative_agent_loop
  真实 fire，会话生命周期落 journal —— 保留为唯一钩子真源。
"""
import asyncio
import importlib

import pytest


@pytest.mark.parametrize("mod", [
    "app.core.plugin_hooks",
    "app.services.hook_system",
    "app.services.builtin_hooks",
])
def test_dead_hook_registries_removed(mod):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(mod)


def test_no_agent_hooks_routes():
    from app.api.agent import agent_router

    paths = {getattr(r, "path", "") for r in agent_router.routes}
    assert not any(p.startswith("/agent/hooks") for p in paths)


def test_hookbus_is_single_source_and_fires():
    from app.core.agent_runtime import HookBus

    bus = HookBus()
    seen = []
    bus.register("pre_llm_call", lambda ctx, data: seen.append(data) or "rewritten")
    result = asyncio.run(bus.fire("pre_llm_call", object(), "orig"))
    assert seen == ["orig"]
    assert result == "rewritten"
