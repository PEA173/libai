"""T-033 DSH 桥接测试：全程用假 CLI，不联网、不依赖真实模型。

假 CLI 用 python 自身当 "node"（DSH_NODE=sys.executable），因此测试与 node 是否存在无关。
"""

import asyncio
import ctypes
import os
import sys
import time
from types import SimpleNamespace

import pytest

from app.core import dsh_bridge, dsh_profile

# 故意不带 sk- 前缀：验证"已知密钥原文"脱敏路径（而非 sk- 正则路径）
FAKE_SECRET = "agnesFAKEsecret-wxyz9876"
# 形如 sk- 的假 key：验证正则脱敏路径
FAKE_SK = "sk-liveFAKE1234567890"
PROFILE = "lzh-headless"

FAKE_CLI_SOURCE = '''
import os
import sys
import time

prompt = sys.argv[-1] if len(sys.argv) > 1 else ""

if prompt == "say-hello":
    print("hello from fake dsh")
    sys.exit(0)

if prompt == "fail":
    print("boom: fake failure", file=sys.stderr)
    sys.exit(3)

if prompt == "hang":
    pid_file = os.environ.get("FAKE_DSH_PID_FILE", "")
    if pid_file:
        with open(pid_file, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
    time.sleep(60)
    sys.exit(0)

if prompt == "leak":
    print("using key " + os.environ.get("LZH_LLM_KEY", ""), file=sys.stderr)
    print("bearer sk-liveFAKE1234567890", file=sys.stderr)
    print("done")
    sys.exit(0)

print("unknown prompt", file=sys.stderr)
sys.exit(2)
'''


def _pid_alive(pid: int) -> bool:
    """跨平台判活；Windows 用 OpenProcess（os.kill(pid, 0) 会真的杀进程）。"""
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    """把 DSH 的三个路径全部重定向到临时假实现。"""
    home = tmp_path / "dsh-home"
    (home / "profiles" / PROFILE).mkdir(parents=True)
    cli = tmp_path / "fake_dsh.py"
    cli.write_text(FAKE_CLI_SOURCE, encoding="utf-8")
    pid_file = tmp_path / "fake.pid"
    monkeypatch.setenv("DSH_NODE", sys.executable)
    monkeypatch.setenv("DSH_CLI_ENTRY", str(cli))
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.setenv("DSH_PROFILE", PROFILE)
    monkeypatch.setenv("FAKE_DSH_PID_FILE", str(pid_file))
    monkeypatch.setenv(dsh_bridge.KEY_ENV_NAME, FAKE_SECRET)
    return SimpleNamespace(cli=cli, home=home, pid_file=pid_file)


def test_dsh_available_true_with_fake_cli(fake_cli):
    ok, reason = dsh_bridge.dsh_available()
    assert ok is True, reason
    assert "profile" in reason


@pytest.mark.asyncio
async def test_success_returns_text(fake_cli):
    result = await dsh_bridge.run_dsh_task("say-hello")
    assert result.ok is True
    assert result.status == dsh_bridge.STATUS_OK
    assert result.text == "hello from fake dsh"
    assert result.exit_code == 0
    assert result.elapsed_s >= 0.0
    assert result.stderr_tail == ""
    assert bool(result) is True


@pytest.mark.asyncio
async def test_nonzero_exit_status(fake_cli):
    result = await dsh_bridge.run_dsh_task("fail")
    assert result.ok is False
    assert result.status == dsh_bridge.STATUS_NONZERO_EXIT
    assert result.exit_code == 3
    assert "boom: fake failure" in result.stderr_tail


@pytest.mark.asyncio
async def test_timeout_kills_subprocess(fake_cli):
    # T-326：本机 python 冷启动 ≈1.3s（G: 盘 + 杀软），1.0s 的超时会让子进程连
    # pid 文件都来不及写就被 kill —— 那时用例测的已经不是"kill 生不生效"了。
    result = await dsh_bridge.run_dsh_task("hang", timeout_s=3.0)
    assert result.ok is False
    assert result.status == dsh_bridge.STATUS_TIMEOUT
    assert result.elapsed_s < 15.0, "超时返回过慢，说明 kill 没生效"

    # T-326：spawn cwd 改成软件根目录后，假 CLI 的 python 启动比 tmp 目录慢一点，
    # 固定"立刻读 pid 文件"会抢在子进程写盘之前（偶发 FileNotFound）。等它落盘。
    wait_deadline = time.monotonic() + 5.0
    while not fake_cli.pid_file.exists() and time.monotonic() < wait_deadline:
        await asyncio.sleep(0.05)
    pid = int(fake_cli.pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 5.0
    while _pid_alive(pid) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert not _pid_alive(pid), f"超时后子进程 {pid} 仍存活（kill 未彻底）"


@pytest.mark.asyncio
async def test_missing_cli_entry_is_not_configured(fake_cli, tmp_path):
    os.environ["DSH_CLI_ENTRY"] = str(tmp_path / "nope-bin.js")
    try:
        ok, reason = dsh_bridge.dsh_available()
        assert ok is False
        assert "入口不存在" in reason
        result = await dsh_bridge.run_dsh_task("say-hello")
        assert result.ok is False
        assert result.status == dsh_bridge.STATUS_NOT_CONFIGURED
        assert result.exit_code is None
        assert "入口不存在" in result.reason
    finally:
        os.environ["DSH_CLI_ENTRY"] = str(fake_cli.cli)


@pytest.mark.asyncio
async def test_missing_profile_dir_is_not_configured(fake_cli, tmp_path):
    os.environ["DSH_HOME"] = str(tmp_path / "empty-home")
    try:
        ok, reason = dsh_bridge.dsh_available()
        assert ok is False
        assert "profile" in reason
        result = await dsh_bridge.run_dsh_task("say-hello")
        assert result.status == dsh_bridge.STATUS_NOT_CONFIGURED
    finally:
        os.environ["DSH_HOME"] = str(fake_cli.home)


@pytest.mark.asyncio
async def test_stderr_is_redacted(fake_cli):
    result = await dsh_bridge.run_dsh_task("leak")
    assert result.status == dsh_bridge.STATUS_OK
    assert "***" in result.stderr_tail
    assert FAKE_SECRET not in result.stderr_tail
    assert FAKE_SK not in result.stderr_tail
    assert "sk-" not in result.stderr_tail


@pytest.mark.asyncio
async def test_key_never_in_repr(fake_cli):
    result = await dsh_bridge.run_dsh_task("leak")
    dumped = repr(result)
    assert FAKE_SECRET not in dumped
    assert FAKE_SK not in dumped

    handcrafted = dsh_bridge.DshResult(
        ok=True,
        status="ok",
        text="leaked " + FAKE_SK,
        stderr_tail="leaked " + FAKE_SK,
        reason="leaked " + FAKE_SK,
    )
    assert "sk-" not in repr(handcrafted)


def test_inject_provider_key_prefers_env(fake_cli):
    env = {dsh_bridge.KEY_ENV_NAME: "already-set-value"}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env[dsh_bridge.KEY_ENV_NAME] == "already-set-value"


# ============================================================
# T-020a2：默认 profile = 无工具面的 lzh-assistant（仍可被 DSH_PROFILE / 参数覆盖）
# ============================================================

# 内核自带的工具提供方里，一旦启用就等于「模型能在本机跑命令 / 改文件」的那批。
# 证据：lzh-headless 挂 @deepseek-ai/dsh-tools 时实测真的执行了 pwsh Get-Date
# （docs/改造执行方案.md 2026-10-25），以及 dsh_bridge.WRITE_CAPABLE_TOOL_PROVIDERS。
DANGEROUS_TOOL_PROVIDERS = frozenset({
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-fs",
    "tool-fs-search",
    "tool-working-directory",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-workflow",
    "mcp-resources",
})

# 零工具面 profile 必须**显式** disabled 的提供方（「没写」不等于「关掉了」）。
# 注意不含 "tools"：它是 agent-loop 的 required 依赖（关掉内核起不来），只是注册表外壳。
MUST_BE_DISABLED = DANGEROUS_TOOL_PROVIDERS | frozenset({
    "tool-skill",
    "tool-todo",
    "tool-goal",
    "tool-web",
    "tool-subagent-control",
    "tool-subagent-list-agents",
    "plan-mode",
})


def _is_our_gate_provider(provider_id: str) -> bool:
    """我们的门禁插件（每次工具调用都回 /api/agent/authorize）——唯一允许出现的内核工具面。"""
    return provider_id.startswith("lzh") or provider_id == dsh_bridge.TOOL_FACE_PLUGIN


def test_默认profile是零工具面且受管(monkeypatch):
    """T-020a2 的历史意图 + T-114 的判据：判**属性**，不判字面量名字。

    历史意图（一个字都没变）：用户聊天绝不能落到「模型能在本机执行命令」的 profile 上。
    T-114 只把默认值从人工维护的 lzh-assistant 换成受管 profile（受管才谈得上「按选中
    的模型生成内核路由」），所以这里不再比较 profile 叫什么，而是直接静态解析默认
    profile 的 cordis.patch.yml：
      · 内核自带的危险提供方一个都不许启用（bash / pwsh / fs / jobs / …）；
      · 唯一允许出现的提供方是我们自己的门禁插件（不放行即零副作用）；
      · 这批提供方必须被**显式** disabled，不是「没写」；
      · 默认 profile 还必须受管，否则「模型管理里选中的模型」永远进不了内核路由。
    """
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    name = dsh_bridge._profile_name(None)
    assert name == dsh_bridge.DEFAULT_PROFILE, name

    enabled, disabled, why = dsh_bridge._profile_tool_surface(name)
    if why:
        pytest.skip(f"本机没有 {name} 的 cordis.patch.yml，无法静态校验工具面：{why}")

    out_of_scope = sorted(pid for pid in enabled if not _is_our_gate_provider(pid))
    assert out_of_scope == [], (
        f"{name} 启用了内核自带的工具提供方 {out_of_scope} ⇒ 模型能在用户机器上执行命令/改文件，"
        "这不是零工具面"
    )
    assert sorted(enabled & DANGEROUS_TOOL_PROVIDERS) == [], "危险提供方一律不许启用"
    missing = sorted(MUST_BE_DISABLED - disabled)
    assert missing == [], f"{name} 没有显式 disabled 这些提供方：{missing}"

    assert dsh_profile.is_managed_profile(name), (
        "默认 profile 必须是受管 profile，否则「选中的模型」写不进内核路由，"
        "内核起来就报 MISSING_CREDENTIAL"
    )


def test_profile可被环境变量与显式参数覆盖(monkeypatch):
    monkeypatch.setenv("DSH_PROFILE", "lzh-headless")
    assert dsh_bridge._profile_name(None) == "lzh-headless", "环境变量必须仍能覆盖默认"
    assert dsh_bridge._profile_name("lzh-assistant") == "lzh-assistant", "显式参数优先级最高"


def test_inject_provider_key_reports_missing_secret(monkeypatch):
    try:
        from app.core.pipeline_config import settings
    except ImportError as exc:  # pragma: no cover - 仅在缺配置环境触发
        pytest.skip(f"pipeline_config 不可导入：{exc}")

    # 只摘掉 LZH_LLM_KEY 不够：backend/.env 里任何一家 provider 的密钥变量（例如
    # NVIDIA_API_KEY）都会让注入走「沿用环境变量」分支（T-092 的优先级设计），
    # 而本用例验的是**解密失败**路径。T-111R：配置选中 provider 换成 nvidia 后暴露。
    env = {k: v for k, v in os.environ.items() if k not in dsh_bridge._ALL_KEY_ENV_NAMES}
    # 部署凭据层（backend/.env）在 T-114 之后也是一条来源；本用例验的是**解密失败**路径，
    # 所以把它关掉，否则 .env 里的真 key 会让注入成功、断言失去意义。
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "")
    monkeypatch.setattr(settings, "SECRET_KEY", "")
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is False
    assert "SECRET_KEY" in reason
    assert dsh_bridge.KEY_ENV_NAME not in env
