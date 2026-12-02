"""T-407：全局助手（`/api/ai/chat` 与 `/api/ai/chat/stream`）的「联网=关」真落成内核 spawn env。

T-404 已经把禁网做进了内核（`LZH_WEB_OFF=1` ⇒ 插件浏览器 4 动作不注册 + 内核原生
web_search/web_fetch 被 `tools.guard` 在 dispatch 前拒绝），但只接了孵化链
（`incubate.py`）。全局助手这一侧漏了一段：面板点「关」，请求体 `web_search: false`
确实到了后端，却没交给桥 —— 停在提示词级，模型的工具面照旧是全的。

本文件锁两层，缺一层都只是半个证据：

  ① 接线（6 例 = 2 个入口 × 3 态）：全局助手的两个内核入口把请求体哪个字段交了下去。
     桩掉 `run_assistant_task` / `run_assistant_stream`，把同一份 kwargs 转交给**真**
     `run_dsh_task`，于是"请求体字段 → 桥调用参数"这条线是实测出来的，不是读代码看来的。
  ② 效果（3 例）：真 `run_dsh_task` → 真 `_build_env` → 桩 spawn 的 env。
     None（自判）/ True（强制）⇒ env 里**没有** LZH_WEB_OFF；False（关）⇒ 恰好 "1"。

spawn 本身桩掉：本文件验证的是"env 该不该有那个键"，不是"内核跑得怎么样"
（内核行为由 dsh/lzh-plugin/tests 与本任务文档里的真机 stderr 负责）。
"""

from pathlib import Path

import pytest

from app.core import dsh_bridge


class _FakeProc:
    """够 run_dsh_task 用就行（communicate/wait/kill 都是它在收尾时会碰的）。"""

    returncode = 0
    pid = 424242

    async def communicate(self):
        return b"ok", b"[lzh-plugin] tool face = 11 tools"

    async def wait(self):
        return 0

    def kill(self):
        return None


def _stub_spawn(monkeypatch, captured: dict) -> None:
    """把真 spawn 换成收 env 的桩（env 是 `_build_env` 算出来的那一份，不做二次加工）。"""
    monkeypatch.setattr(
        dsh_bridge, "dsh_available", lambda profile=None: (True, "测试桩：可启动")
    )

    async def _fake_spawn(*cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return _FakeProc()

    monkeypatch.setattr(dsh_bridge.asyncio, "create_subprocess_exec", _fake_spawn)

    # spawn 前自检门禁探的是本机 8000 —— 测试机不一定起着后端，探不通就一条候选都不
    # spawn（status=gate_unreachable），env 也就无从断言。门禁可达与否不是本文件主题：
    # 直接按"已探通"过，让流程走到真 _build_env + 桩 spawn。
    async def _probe_reached(*_args, **_kwargs):
        url = "http://127.0.0.1:8000/api/agent/authorize"
        return dsh_bridge.GateProbe(
            url=url,
            base_url="http://127.0.0.1:8000",
            source="测试桩",
            reached=True,
            detail="测试桩：门禁已探通",
        )

    monkeypatch.setattr(dsh_bridge, "probe_gate_url", _probe_reached)


@pytest.fixture
def spawn_env_ready():
    """让 _build_env 真的能构建出 env（否则这组用例只能跳过，等于没验）。

    conftest 的 T-116 隔离把 DSH_HOME 指到 tmp，并按"真实 home 的 profile 目录名"
    镜像空目录；但本机 DEFAULT_DSH_HOME 本身落在被重定向的数据目录（那里不存在），
    镜像出来是空的 ⇒ ensure_profile_routes 判「profile 目录不存在」，env 构建不出来
    （这与门的地址无关，T-404 的文档里记过同一个环境现象）。
    这里按**受管清单**（dsh_profile.MANAGED_PROFILES，不另写一份）补建空目录：
    只建目录、不复制内容，写入全落 tmp，真实 home 一个字节都不碰。
    """
    from app.core import dsh_profile

    home = Path(dsh_bridge._dsh_home())
    for name in dsh_profile.MANAGED_PROFILES:
        (home / "profiles" / name).mkdir(parents=True, exist_ok=True)
    env, why = dsh_bridge._build_env(None, "lzh-assistant")
    if env is None:
        pytest.skip(f"本机缺密钥/模型配置，构建不出 spawn env：{why}")


def _clean_web_env(monkeypatch) -> None:
    """父进程残留的 LZH_WEB_OFF 会被 _build_env 显式清掉，但测试不该依赖这一点：
    先清干净，断言才只反映"这一轮传了什么"。"""
    monkeypatch.delenv(dsh_bridge.WEB_OFF_ENV, raising=False)


def _assert_web_off_env(captured: dict, expect_off: bool) -> None:
    env = captured.get("env")
    assert env, f"没有发生 spawn（env 未捕获）：{captured.keys()}"
    assert ("LZH_WEB_OFF" in env) is expect_off, (
        f"LZH_WEB_OFF 的在场性与预期不符：expect_off={expect_off} "
        f"实际={'有' if 'LZH_WEB_OFF' in env else '无'}（env 里＝{env.get('LZH_WEB_OFF')!r}）"
    )
    if expect_off:
        assert env["LZH_WEB_OFF"] == "1", env["LZH_WEB_OFF"]


# ============================================================
# ① 接线 + ② 效果：全局助手两个入口 × 三态
# （请求体 web_search 的三种取值：不传 / True / False）
# ============================================================

@pytest.mark.parametrize(
    "flag,expect_off",
    [(None, False), (True, False), (False, True)],
    ids=["自判-不传", "强制-True", "关-False"],
)
async def test_全局助手非流式入口的三态落成spawn_env(
    monkeypatch, spawn_env_ready, flag, expect_off
):
    _clean_web_env(monkeypatch)
    captured: dict = {}
    _stub_spawn(monkeypatch, captured)

    from app.api import ai as ai_mod

    real_run_dsh_task = dsh_bridge.run_dsh_task

    async def _passthrough(prompt, *, tier=None, timeout_s=110.0, profile=None,
                           model_fallback=True, novel_id=None, web_search=None):
        # 把 ai.py 交下来的 kwargs 原样转给真桥：这一行是"实测下来的现场"，不是复述。
        captured["web_search"] = web_search
        captured["tier"] = tier
        return await real_run_dsh_task(
            prompt,
            profile="lzh-brain",
            gate_profile="lzh-assistant",
            timeout_s=5.0,
            web_search=web_search,
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _passthrough)
    # 「强制」这一态会走本进程先检索那条路（真网络）；本文件只关心交给桥的值。
    async def _no_web(*_a, **_k):
        return []

    monkeypatch.setattr(ai_mod, "_ddg_search", _no_web)

    request = {"messages": [{"role": "user", "content": "你好"}]}
    if flag is not None:
        request["web_search"] = flag
    await ai_mod._ai_chat_core(request)

    assert "web_search" in captured, "ai.py 没有调用 run_assistant_task"
    assert captured["web_search"] is flag, (
        f"请求体 web_search={flag!r} 传成 {captured['web_search']!r}"
    )
    _assert_web_off_env(captured, expect_off)


@pytest.mark.parametrize(
    "flag,expect_off",
    [(None, False), (True, False), (False, True)],
    ids=["自判-不传", "强制-True", "关-False"],
)
async def test_全局助手流式入口的三态落成spawn_env(
    monkeypatch, spawn_env_ready, flag, expect_off
):
    _clean_web_env(monkeypatch)
    captured: dict = {}
    _stub_spawn(monkeypatch, captured)

    from app.api import ai as ai_mod

    real_run_dsh_task = dsh_bridge.run_dsh_task

    async def _fake_stream(prompt, *, tier=None, timeout_s=110.0, profile=None,
                           novel_id=None, session_id="", debug_events=False,
                           web_search=None, chat_session_id=""):
        captured["web_search"] = web_search
        captured["tier"] = tier
        await real_run_dsh_task(
            prompt,
            profile="lzh-brain",
            gate_profile="lzh-assistant",
            timeout_s=5.0,
            web_search=web_search,
        )
        yield {"type": "content", "content": "答案"}
        yield {"type": "done", "elapsed_s": 0.1}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", _fake_stream)

    request = {"messages": [{"role": "user", "content": "你好"}]}
    if flag is not None:
        request["web_search"] = flag
    response = await ai_mod._ai_chat_stream_core(request)
    iterator = response.body_iterator
    try:
        async for _chunk in iterator:
            if "web_search" in captured:
                break
    finally:
        await iterator.aclose()

    assert "web_search" in captured, "ai.py 没有调用 run_assistant_stream"
    assert captured["web_search"] is flag, (
        f"请求体 web_search={flag!r} 传成 {captured['web_search']!r}"
    )
    _assert_web_off_env(captured, expect_off)


# ============================================================
# ② 效果（不经 ai.py 的那一半）：真 run_assistant_task 也不许在回退链上把「关」换成「开」
# ============================================================

@pytest.mark.parametrize(
    "flag,expect_off",
    [(None, False), (True, False), (False, True)],
    ids=["自判-不传", "强制-True", "关-False"],
)
async def test_真助手入口把三态落成spawn_env(monkeypatch, spawn_env_ready, flag, expect_off):
    _clean_web_env(monkeypatch)
    captured: dict = {}
    _stub_spawn(monkeypatch, captured)
    # 闸门（工具面白名单/权限档/领域端点/凭据路由）不是本文件的主题：按"已接通"过。
    monkeypatch.setattr(
        dsh_bridge,
        "assess_assistant_capabilities",
        lambda *args, **kwargs: tuple(
            dsh_bridge.DshCapability(key, label, True, "测试桩：已接通")
            for key, label in (
                ("tool_whitelist", "① 工具面白名单"),
                ("permission_gate", "② 权限档位与确认门"),
                ("domain_endpoints", "③ 领域工具端点"),
                ("credentials_routes", "④ 凭据注入与路由生成"),
            )
        ),
    )

    result = await dsh_bridge.run_assistant_task(
        "你好", tier="global", timeout_s=5.0, model_fallback=False, web_search=flag
    )
    assert captured, f"没有发生 spawn（status={result.status} reason={result.reason}）"
    _assert_web_off_env(captured, expect_off)
