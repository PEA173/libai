"""T-114：凭据注入必须按 **profile 声明的路由** 对齐，而不是只按「选中模型的 provider」。

失败现场（真 spawn，2026-10-27）：
    dsh: MISSING_CREDENTIAL: llm-pi-ai: no credential for provider route "agnes";
         its profile resolves LZH_LLM_KEY, which is not set
原因：模型管理里选 nvidia ⇒ 注入 NVIDIA_API_KEY；profile 声明 agnes⇒LZH_LLM_KEY
⇒ 两个名字对不上，内核拿不到 key。本文件的五组用例就是这条链的棘轮：
  a) 声明的 agnes + 选中的 nvidia ⇒ LZH_LLM_KEY 与 NVIDIA_API_KEY **都**注入；
  b) 声明多个 route ⇒ 逐个注入，缺 key 的在原因里**点名**；
  c) profile 没声明的 route ⇒ 一个多余变量都不许注入（不把全仓 key 倒进子进程）；
  d) 受管 profile 生成路由后，标记段外逐字节不变、连续两次相同（幂等）；
  e) 非受管 profile（lzh-assistant）⇒ 明确报「不在受管列表」，绝不静默成功、绝不改字节。
反向验证（末尾 test_z_reverse_*）：把「按 profile 声明注入」关掉 ⇒ a 必须红。

全部用例都用 tmp_path 里的假 DSH_HOME + 假模型配置，绝不碰真实 profile，也不读 backend/.env。
"""

import asyncio
import json
import shutil
import subprocess
import sys

import pytest

from app.core import dsh_bridge, dsh_profile

A_KEY = "agnes-key-PLAIN-0123456789"
N_KEY = "nvidia-key-PLAIN-9876543210"
D_KEY = "deepseek-key-PLAIN-5555555555"

MANAGED = "lzh-app"
UNMANAGED = "lzh-assistant"


# ---------------------------------------------------------------- helpers


def _model(provider: str, model_id: str, key: str, base_url: str = "") -> dict:
    model = {"id": f"cfg-{provider}-{model_id}", "modelId": model_id, "provider": provider}
    if base_url:
        model["baseUrl"] = base_url
    model["apiKeys"] = [{"key": key}] if key else []
    return model


def _declaring(*routes: tuple[str, str]) -> str:
    """写一段「profile 声明了哪些 route → 要哪个 apiKeyEnv」的 patch 文本。"""
    lines = ["- id: llm-pi-ai", "  config:", "    providers:"]
    for route, key_env in routes:
        lines.append(f"      {route}:")
        if key_env:
            lines.append(f"        apiKeyEnv: {key_env}")
        lines += [
            "        api: openai-completions",
            "        baseURL: https://example.invalid/v1",
            "        models:",
            f"          - id: {route}-model-1",
        ]
    return "\n".join(lines) + "\n"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """隔离三层：临时 DSH_HOME、临时模型配置、不读 backend/.env（部署凭据层）。"""
    monkeypatch.delenv("DSH_MODEL_ID", raising=False)
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    home = tmp_path / "dsh-home"
    (home / "profiles").mkdir(parents=True)
    monkeypatch.setenv("DSH_HOME", str(home))
    # 部署凭据层单独用 test_deployment_layer 覆盖，其余用例不许被本机 .env 影响。
    # 注意：llm_helper 里确实有 load_dotenv(override=True)（别的用例导入它就够了），
    # 所以 pytest 进程的 os.environ 里可能已有真 key —— 必须一并清掉才能做断言。
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "")
    for key_env in dsh_bridge._ALL_KEY_ENV_NAMES:
        monkeypatch.delenv(key_env, raising=False)

    def _write_profile(name: str, text: str):
        prof = home / "profiles" / name
        prof.mkdir(parents=True, exist_ok=True)
        (prof / "cordis.patch.yml").write_bytes(text.encode("utf-8"))
        return prof

    def _write_cfg(models, active: str = ""):
        cfg = {"models": models}
        if active:
            cfg["activeModelId"] = active
            cfg["defaultModelId"] = active
        path = tmp_path / "model_config.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: path)
        return path

    return type(
        "Lab",
        (),
        {
            "home": home,
            "profile": _write_profile,
            "cfg": _write_cfg,
            "patch": lambda name: home / "profiles" / name / "cordis.patch.yml",
        },
    )


# ---------------------------------------------------------------- a) 双注入


def test_a_declared_route_and_selected_provider_both_injected(lab):
    """profile 声明 agnes→LZH_LLM_KEY，选中的却是 nvidia 模型 ⇒ 两个变量都要有。"""
    lab.profile(MANAGED, _declaring(("agnes", dsh_bridge.PROFILE_KEY_ENV)))
    lab.cfg(
        [_model("agnes", "agnes-2.5-flash", A_KEY), _model("nvidia", "vendor-x", N_KEY)],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, reason
    assert env[dsh_bridge.PROFILE_KEY_ENV] == A_KEY, "agnes 声明的 LZH_LLM_KEY 没注入 = 内核仍报缺凭据"
    assert env["NVIDIA_API_KEY"] == N_KEY, "选中模型的 provider 也必须注入"
    assert dsh_bridge.PROFILE_KEY_ENV in reason and "NVIDIA_API_KEY" in reason, reason


def test_a2_agnes_key_is_not_taken_from_nvidia_entry(lab):
    """同一把 key 不许跨 provider 乱搬：agnes 的变量只能取 agnes 那条配置的 key。"""
    lab.profile(MANAGED, _declaring(("agnes", dsh_bridge.PROFILE_KEY_ENV)))
    lab.cfg(
        [_model("nvidia", "vendor-x", N_KEY)],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, f"选中模型有 key ⇒ 应当能启动，却失败了：{reason}"
    assert env["NVIDIA_API_KEY"] == N_KEY
    assert dsh_bridge.PROFILE_KEY_ENV not in env, "agnes 没有 key 时绝不能拿 nvidia 的 key 顶上"
    assert dsh_bridge.PROFILE_KEY_ENV in reason and "agnes" in reason, "缺的那条必须点名"


# ---------------------------------------------------------------- b) 多条 route


def test_b_every_declared_route_injected_and_missing_ones_named(lab):
    lab.profile(
        MANAGED,
        _declaring(
            ("agnes", dsh_bridge.PROFILE_KEY_ENV),
            ("nvidia", "NVIDIA_API_KEY"),
            ("mystery", "MYSTERY_API_KEY"),  # 模型管理里没有 mystery 的 key
        ),
    )
    lab.cfg(
        [_model("agnes", "agnes-2.5-flash", A_KEY), _model("nvidia", "vendor-x", N_KEY)],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, reason
    assert env[dsh_bridge.PROFILE_KEY_ENV] == A_KEY
    assert env["NVIDIA_API_KEY"] == N_KEY
    assert "MYSTERY_API_KEY" not in env, "拿不到 key 的 route 不许瞎填"
    assert "MYSTERY_API_KEY" in reason and "mystery" in reason, f"缺 key 的 route 必须逐项点名：{reason}"


def test_b2_selected_model_without_key_refuses_to_start(lab):
    """内核会用到的那条路由没 key ⇒ 明确失败，且一个变量都不写（不许假成功）。"""
    lab.profile(MANAGED, _declaring(("nvidia", "NVIDIA_API_KEY")))
    lab.cfg([_model("nvidia", "vendor-x", "")], active="cfg-nvidia-vendor-x")

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is False
    assert "NVIDIA_API_KEY" in reason
    assert env == {}, "失败时绝不许写任何变量"


# ---------------------------------------------------------------- c) 不多注入


def test_c_no_extra_variables_for_routes_the_profile_never_declared(lab):
    """profile 只声明 agnes ⇒ 仓库里其它 provider 的 key 一个都不许进子进程。"""
    lab.profile(MANAGED, _declaring(("agnes", dsh_bridge.PROFILE_KEY_ENV)))
    lab.cfg(
        [
            _model("agnes", "agnes-2.5-flash", A_KEY),
            _model("nvidia", "vendor-x", N_KEY),
            _model("deepseek", "deepseek-chat", D_KEY),
            _model("openai", "gpt-x", "sk-oaic-PLAIN-7777777777"),
        ],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)
    assert ok is True, reason

    # 允许出现的只有「声明的那条」＋「选中模型的 provider」
    assert set(env) == {dsh_bridge.PROFILE_KEY_ENV, "NVIDIA_API_KEY"}, env.keys()
    assert "DEEPSEEK_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env


def test_c2_profile_without_declarations_only_injects_selected_provider(lab):
    lab.profile(MANAGED, "# 没有任何路由声明的 profile\n")
    lab.cfg(
        [_model("nvidia", "vendor-x", N_KEY), _model("deepseek", "deepseek-chat", D_KEY)],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, reason
    assert set(env) == {"NVIDIA_API_KEY"}


# ---------------------------------------------------------------- d) 幂等 + 不改标记段外


FOREIGN = (
    "# 这段是别人手写的层，必须逐字节保留\n"
    "- id: ui-settings-general\n"
    '  name: "@deepseek-ai/dsh-client-ui-settings-general"\n'
    "  config:\n"
    "    welcomeNoticeVersion: 2026-09-28.1\n"
)
TOOL_DISABLES = (
    "# 关掉所有工具提供方（模型侧工具面归零）\n"
    "- id: tool-bash\n"
    "  disabled: true\n"
    "- id: tool-pwsh\n"
    "  disabled: true\n"
    "- id: tool-fs\n"
    "  disabled: true\n"
)


def _outside_markers(text: str) -> str:
    """去掉受管标记段（含标记行）后的全文 —— 必须逐字节不变的那部分。"""
    lines = text.splitlines(keepends=True)
    begin = next(i for i, ln in enumerate(lines) if ln.strip() == dsh_profile.MARK_BEGIN)
    end = next(i for i, ln in enumerate(lines) if ln.strip() == dsh_profile.MARK_END)
    return "".join(lines[:begin] + lines[end + 1 :])


def test_d_managed_profile_keeps_everything_outside_markers_byte_for_byte(lab):
    original = FOREIGN + dsh_profile.MARK_BEGIN + "\n" + dsh_profile.MARK_END + "\n" + TOOL_DISABLES
    lab.profile(MANAGED, original)
    cfg = lab.cfg(
        [_model("nvidia", "vendor-x", N_KEY, base_url="https://integrate.api.nvidia.com/v1")],
        active="cfg-nvidia-vendor-x",
    )
    path = lab.patch(MANAGED)

    ok1, why1 = dsh_profile.ensure_profile_routes(MANAGED, dsh_home=lab.home, model_config_path=cfg)
    first = path.read_bytes()
    ok2, why2 = dsh_profile.ensure_profile_routes(MANAGED, dsh_home=lab.home, model_config_path=cfg)
    second = path.read_bytes()

    assert ok1 and ok2, (why1, why2)
    assert first == second, "连续两次生成必须逐字节相同"
    assert why2.startswith("已是最新"), why2
    assert _outside_markers(first.decode("utf-8")) == _outside_markers(original), "标记段外被改动了"
    assert first.decode("utf-8").startswith(FOREIGN), "别人手写的层必须原样在最前面"
    # 生成出来的 apiKeyEnv 必须正是注入侧会写的那个名字（否则又是「注入了没人读」）
    route_line = [ln for ln in first.decode("utf-8").splitlines() if "apiKeyEnv" in ln]
    assert route_line and "NVIDIA_API_KEY" in route_line[0], route_line
    assert dsh_bridge._key_env_for("nvidia") in route_line[0]


# ---------------------------------------------------------------- e) 不受管就明说


def test_e_unmanaged_profile_reports_and_never_rewrites(lab):
    original = "# 人工维护的层（不在 lzh-managed 标记段里，一个字节都不许动）\n"
    lab.profile(UNMANAGED, original)
    cfg = lab.cfg([_model("nvidia", "vendor-x", N_KEY)], active="cfg-nvidia-vendor-x")
    path = lab.patch(UNMANAGED)

    ok, reason = dsh_profile.ensure_profile_routes(UNMANAGED, dsh_home=lab.home, model_config_path=cfg)
    assert ok is False, "不受管 profile 不许改写"
    assert "不在受管列表" in reason and UNMANAGED in reason, reason
    assert path.read_bytes() == original.encode("utf-8")

    env, why = dsh_bridge._build_env(profile=UNMANAGED)
    assert env is not None, why
    assert "跳过路由同步" in why
    assert path.read_bytes() == original.encode("utf-8")
    assert env["NVIDIA_API_KEY"] == N_KEY


def test_e3_profile_fixed_on_another_model_is_refused_not_silently_started(lab):
    """lzh-assistant 的真实形态：内核默认模型 agnes、模型管理选 nvidia、没有 agnes 的 key。

    这时 nvidia 注入了也没用 —— 内核起来只会在 agnes 上报 MISSING_CREDENTIAL（T-114 现场）。
    所以必须**当场**拒绝启动，并把缺的那条路由点名，而不是「注入成功」然后下一层炸。
    """
    lab.profile(
        UNMANAGED,
        "- id: agent-default-model\n  config:\n    provider: agnes\n    model: agnes-2.5-flash\n",
    )
    lab.cfg([_model("nvidia", "vendor-x", N_KEY)], active="cfg-nvidia-vendor-x")

    env, why = dsh_bridge._build_env(profile=UNMANAGED)

    assert env is None, "内核要用的那条 route 拿不到 key 时不许启动"
    assert "agnes" in why and dsh_bridge.PROFILE_KEY_ENV in why, why
    assert "不瞎填" in why or "拒绝启动内核" in why, why


def test_e2_default_profile_is_a_managed_tool_enabled_profile():
    """助手默认 profile 必须受管（否则「选中的模型」进不了内核）且**带工具面**（T-326）。

    D-22：二开 ≠ 阉割。默认入口不再是零工具面的 lzh-brain，而是完全权限档的
    lzh-brain-full；lzh-brain 退为只读档基线（仍受管、仍零原生提供方）。
    """
    assert dsh_bridge.DEFAULT_PROFILE == dsh_profile.TIER_PROFILES["full"], dsh_bridge.DEFAULT_PROFILE
    assert dsh_profile.is_managed_profile(dsh_bridge.DEFAULT_PROFILE)
    assert dsh_profile.profile_for_access_mode("read_only") == "lzh-brain"
    assert not dsh_profile.is_managed_profile(UNMANAGED), "lzh-assistant 仍归人工维护"


# ---------------------------------------------------------------- 部署凭据层


def test_deployment_layer_supplies_key_when_model_config_has_none(lab, monkeypatch):
    """backend/.env 里配好的同名变量也是「我们真有的 key」——旧实现让它永远进不了子进程。"""
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "from-backend-env" if name == "NVIDIA_API_KEY" else "")
    lab.profile(MANAGED, "")
    lab.cfg([_model("nvidia", "vendor-x", "")], active="cfg-nvidia-vendor-x")

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, reason
    assert env["NVIDIA_API_KEY"] == "from-backend-env"


# ---------------------------------------------------------------- 桩环境 spawn 证据


_PROBE_CLI = """
import os
import sys

names = ["LZH_LLM_KEY", "NVIDIA_API_KEY", "DEEPSEEK_API_KEY"]
print("ARGS " + " ".join(sys.argv[1:]))
for name in names:
    value = os.environ.get(name)
    print("ENV %s %s %d" % (name, "PRESENT" if value else "MISSING", len(value or "")))
sys.exit(0)
"""


def test_spawn_carries_both_names_into_the_child_process(lab, tmp_path, monkeypatch):
    """真起一个子进程（假 CLI）：声明名与选中 provider 名都必须真的在它的环境里。

    这里用**人工维护的** lzh-assistant（声明 agnes→LZH_LLM_KEY、恰好是出事现场）：
    内核真正读到的那份 env 必须同时带 LZH_LLM_KEY 与 NVIDIA_API_KEY。
    """
    lab.profile(UNMANAGED, _declaring(("agnes", dsh_bridge.PROFILE_KEY_ENV)))
    lab.cfg(
        [_model("agnes", "agnes-2.5-flash", A_KEY), _model("nvidia", "vendor-x", N_KEY)],
        active="cfg-nvidia-vendor-x",
    )
    cli = tmp_path / "fake_dsh.py"
    cli.write_text(_PROBE_CLI, encoding="utf-8")
    monkeypatch.setenv("DSH_NODE", sys.executable)
    monkeypatch.setenv("DSH_CLI_ENTRY", str(cli))

    result = asyncio.run(dsh_bridge.run_dsh_task("回一句话", profile=UNMANAGED, timeout_s=120.0))

    assert result.ok is True, result.reason + result.stderr_tail
    assert f"ENV {dsh_bridge.PROFILE_KEY_ENV} PRESENT {len(A_KEY)}" in result.text, result.text
    assert f"ENV NVIDIA_API_KEY PRESENT {len(N_KEY)}" in result.text, result.text
    assert "ENV DEEPSEEK_API_KEY MISSING 0" in result.text, "没声明的 provider 不许被倒进子进程"
    assert f"--profile {UNMANAGED}" in result.text, result.text


# ---------------------------------------------------------------- 反向验证


def test_z_reverse_only_selected_provider_goes_red(lab, monkeypatch):
    """把「按 profile 声明注入」关掉（回到 T-092 的行为）⇒ a 的断言必须红。"""
    monkeypatch.setattr(dsh_bridge, "_profile_route_declarations", lambda profile_name: ([], ""))
    lab.profile(MANAGED, _declaring(("agnes", dsh_bridge.PROFILE_KEY_ENV)))
    lab.cfg(
        [_model("agnes", "agnes-2.5-flash", A_KEY), _model("nvidia", "vendor-x", N_KEY)],
        active="cfg-nvidia-vendor-x",
    )

    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env, profile=MANAGED)

    assert ok is True, reason
    assert env["NVIDIA_API_KEY"] == N_KEY
    assert dsh_bridge.PROFILE_KEY_ENV not in env, (
        "旧行为下 profile 声明的名字拿不到值 —— 这正是内核报 MISSING_CREDENTIAL 的形态"
    )
