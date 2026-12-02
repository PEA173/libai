"""T-111R：模型管理 → 内核 profile 路由的翻译层（唯一被测对象：dsh_profile）。

为什么必须有这层：内核只认 profile 里自己声明的 provider 路由，我们的模型管理它不认识。
凭据注入了、路由没声明 = 内核仍然只有一条旧路由，等于「注入了但没人读」。

反向验证放在本文件最后（test_g_reverse_*）：把 apiKeyEnv 换成与注入表不一致的名字，
一致性棘轮必须红——证明 g 不是自证。

全部用例都用 tmp_path 里的假 DSH_HOME，绝不碰真实 profile。
"""

import json

import pytest
import yaml

from app.core import dsh_bridge, dsh_profile

# 明文假 key（无 sk- 前缀，避免脱敏正则干扰断言）
PLAIN_KEY = "plain-key-for-tests-0123456789"

TEMPLATE = (
    "# Your patch layer for this dsh profile, applied after every bundle layer:\n"
    "# a top-level YAML array of loader patch entries.\n"
    "[]\n"
)

KEY_ENV_NAMES = (
    frozenset(dsh_bridge.PROVIDER_KEY_ENV.values())
    | frozenset(dsh_bridge.ROUTE_DECLARED_KEY_ENV.values())
    # T-486：本地家族（ollama）也要声明 + 注入一个占位变量名 —— 内核按 apiKeyEnv
    # 判断路由可用性，缺声明会直接 `PI_AI_ERROR: No API key for provider: ollama`。
    | frozenset(dsh_bridge.PLACEHOLDER_KEY_ENV.values())
)


# ---------------------------------------------------------------- helpers


def _model(provider: str, model_id: str, base_url: str = "", key: str = PLAIN_KEY) -> dict:
    model = {"id": f"cfg-{provider}-{model_id}", "modelId": model_id, "provider": provider}
    if base_url:
        model["baseUrl"] = base_url
    model["apiKeys"] = [{"key": key}] if key else []
    return model


def _write_cfg(path, models, active: str = ""):
    cfg = {"models": models}
    if active:
        cfg["activeModelId"] = active
        cfg["defaultModelId"] = active
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _entries(path):
    docs = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(docs, list), f"composed patch is not a YAML list: {docs!r}"
    return docs


def _by_id(path, ident):
    """按 id 取声明；同 id 多个时取最后一个（patch 层的覆盖语义）。"""
    found = None
    for entry in _entries(path):
        if isinstance(entry, dict) and entry.get("id") == ident:
            found = entry
    return found


def _route(path, provider):
    entry = _by_id(path, "llm-pi-ai")
    assert entry is not None, "llm-pi-ai 声明缺失"
    return entry["config"]["providers"][provider]


def _patch(home, profile="lzh-tools"):
    return home / "profiles" / profile / "cordis.patch.yml"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """临时 DSH_HOME，含一个模板化的受管 profile。"""
    monkeypatch.delenv("DSH_MODEL_ID", raising=False)
    root = tmp_path / "dsh-home"
    prof = root / "profiles" / "lzh-tools"
    prof.mkdir(parents=True)
    (prof / "cordis.patch.yml").write_bytes(TEMPLATE.encode("utf-8"))
    return root


@pytest.fixture()
def make_cfg(tmp_path):
    def _make(models, active: str = ""):
        return _write_cfg(tmp_path / "model_config.json", models, active)

    return _make


def _ensure(home, cfg, profile="lzh-tools"):
    return dsh_profile.ensure_profile_routes(
        profile, dsh_home=home, model_config_path=cfg
    )


# ---------------------------------------------------------------- a) agnes


def test_a_agnes_selected_writes_route_and_default_model(home, make_cfg):
    cfg = make_cfg([_model("agnes", "agnes-2.5-flash")])
    ok, why = _ensure(home, cfg)
    assert ok is True, why
    path = _patch(home)

    route = _route(path, "agnes")
    assert route["apiKeyEnv"] == "LZH_LLM_KEY"
    assert route["apiKeyEnv"] == dsh_bridge._key_env_for("agnes")
    assert route["api"] == "openai-completions"
    assert route["baseURL"] == "https://api.agnes-ai.cn/v1"  # 缺省回 PROVIDER_BASE_URLS
    assert route["models"] == [{"id": "agnes-2.5-flash"}]

    default = _by_id(path, "agent-default-model")["config"]
    assert default == {"provider": "agnes", "model": "agnes-2.5-flash"}

    # 模板注释仍然在（标记段外原样保留）
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Your patch layer for this dsh profile")
    # 空模板的 [] 占位被移除（否则是非法 YAML）
    assert "\n[]\n" not in text


# ---------------------------------------------------------------- b) nvidia


def test_b_nvidia_uses_catalog_key_env_and_config_base_url(home, make_cfg):
    cfg = make_cfg([_model("nvidia", "vendor-model-9000", base_url="https://integrate.api.nvidia.com/v1")])
    ok, why = _ensure(home, cfg)
    assert ok is True, why

    route = _route(_patch(home), "nvidia")
    assert route["apiKeyEnv"] == "NVIDIA_API_KEY"
    assert route["apiKeyEnv"] == dsh_bridge.PROVIDER_KEY_ENV["nvidia"]
    assert route["apiKeyEnv"] == dsh_bridge._key_env_for("nvidia")
    assert route["apiKeyEnv"] != dsh_bridge.PROFILE_KEY_ENV, "nvidia 走目录型变量名，不该用自造的 LZH_LLM_KEY"
    assert route["baseURL"] == "https://integrate.api.nvidia.com/v1"
    assert route["api"] == "openai-completions"


# ---------------------------------------------------------------- c) ollama


def test_c_ollama_has_route_and_base_url_with_placeholder_key(home, make_cfg):
    """T-486 口径变更：本地端点也要声明 apiKeyEnv（占位）+ OpenAI 兼容面补 /v1。

    旧口径「ollama 不声明 apiKeyEnv」被实机打脸：内核的 llm 插件对任何 provider 都要求
    路由上有 apiKeyEnv，缺了就直接 `PI_AI_ERROR: No API key for provider: ollama`；
    而 openai-completions 的调用路径是 {baseURL}/chat/completions，ollama 的兼容面在 /v1 下，
    不补就 404 page not found。
    """
    cfg = make_cfg([_model("ollama", "qwen2.5:7b", key="")])
    ok, why = _ensure(home, cfg)
    assert ok is True, why

    route = _route(_patch(home), "ollama")
    assert route["apiKeyEnv"] == "OLLAMA_API_KEY", f"本地端点也要声明占位变量名：{route}"
    assert route["baseURL"] == "http://127.0.0.1:11434/v1", "ollama 的 OpenAI 兼容面在 /v1 下"
    assert route["models"] == [{"id": "qwen2.5:7b"}]
    assert _by_id(_patch(home), "agent-default-model")["config"]["model"] == "qwen2.5:7b"


# ---------------------------------------------------------------- d) custom


def test_d_custom_uses_profile_key_env_and_config_base_url(home, make_cfg):
    cfg = make_cfg([_model("custom", "my-gateway-model", base_url="https://my-gateway.example/v1")])
    ok, why = _ensure(home, cfg)
    assert ok is True, why

    route = _route(_patch(home), "custom")
    assert route["apiKeyEnv"] == dsh_bridge.PROFILE_KEY_ENV == "LZH_LLM_KEY"
    assert route["baseURL"] == "https://my-gateway.example/v1", "custom 的端点必须取模型配置里的值"
    assert route["api"] == "openai-completions"


# ---------------------------------------------------------------- e) 幂等


def test_e_idempotent_and_preserves_everything_outside_markers(home, make_cfg):
    foreign = (
        "# 这是别人手写的层，逐字节保留\n"
        "- id: ui-settings-general\n"
        '  name: "@deepseek-ai/dsh-client-ui-settings-general"\n'
        "  config:\n"
        "    welcomeNoticeVersion: 2026-09-28.1\n"
    )
    path = _patch(home)
    path.write_bytes(foreign.encode("utf-8"))
    cfg = make_cfg(
        [
            _model("agnes", "agnes-2.5-flash"),
            _model("nvidia", "vendor-model-9000", base_url="https://integrate.api.nvidia.com/v1"),
        ],
        active="cfg-nvidia-vendor-model-9000",
    )

    ok1, why1 = _ensure(home, cfg)
    first = path.read_bytes()
    ok2, why2 = _ensure(home, cfg)
    second = path.read_bytes()

    assert ok1 and ok2, (why1, why2)
    assert first == second, "连续两次生成结果必须逐字节相同"
    assert first.startswith(foreign.encode("utf-8")), "标记段外的内容必须逐字节原样保留"
    assert why2.startswith("已是最新"), why2

    # 选中 nvidia ⇒ 只有 nvidia 一条 route，agnes 不再被声明（配置是真理）
    entry = _by_id(path, "llm-pi-ai")
    assert list(entry["config"]["providers"]) == ["nvidia"]
    assert entry["config"]["providers"]["nvidia"]["models"] == [{"id": "vendor-model-9000"}]

    # 标记段的起止都在，且只有一对
    text = first.decode("utf-8")
    assert text.count(dsh_profile.MARK_BEGIN) == 1
    assert text.count(dsh_profile.MARK_END) == 1


def test_e2_manual_edit_inside_markers_is_rebuilt(home, make_cfg):
    """标记段被手改坏了（漂移）⇒ 下一次生成直接重建，不需要人管。"""
    cfg = make_cfg([_model("agnes", "agnes-2.5-flash")])
    assert _ensure(home, cfg)[0] is True
    path = _patch(home)
    good = path.read_bytes()

    text = good.decode("utf-8").replace("apiKeyEnv: LZH_LLM_KEY", "apiKeyEnv: WRONG_NAME_I_TYPED")
    path.write_bytes(text.encode("utf-8"))
    assert b"WRONG_NAME_I_TYPED" in path.read_bytes()

    ok, why = _ensure(home, cfg)
    assert ok is True, why
    assert not why.startswith("已是最新"), why
    assert path.read_bytes() == good, "漂移必须被重建回目标状态"


# ---------------------------------------------------------------- f) 缺字段


@pytest.mark.parametrize(
    ("models", "active", "expect"),
    [
        ([_model("totally-made-up-vendor", "x-1")], "", "既没有密钥变量映射"),
        ([_model("custom", "gw", base_url="")], "", "缺 baseURL"),
        ([{"provider": "nvidia", "apiKeys": [{"key": PLAIN_KEY}]}], "", "缺少 modelId"),
        ([], "", "没有任何 model 条目"),
    ],
)
def test_f_missing_fields_fail_loudly_and_leave_file_untouched(home, make_cfg, models, active, expect):
    path = _patch(home)
    before = path.read_bytes()
    cfg = make_cfg(models, active=active)

    ok, why = _ensure(home, cfg)

    assert ok is False
    assert expect in why, why
    assert path.read_bytes() == before, "失败时绝不许写文件"


# ---------------------------------------------------------------- g) 一致性棘轮


def _injected_key_names(monkeypatch, cfg_path, home, profile="lzh-tools"):
    """在临时 DSH_HOME 里算注入名：只让该 profile 声明的路由参与，不读真实 .env。"""
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: cfg_path)
    env: dict[str, str] = {}
    ok, why = dsh_bridge._inject_provider_key(env, profile=profile)
    return ({name for name in env if name in KEY_ENV_NAMES}, ok, why)


def _configured_providers():
    providers = set(dsh_bridge.PROVIDER_KEY_ENV) | set(dsh_bridge.ROUTE_DECLARED_KEY_ENV)
    providers |= set(dsh_bridge.NO_KEY_PROVIDERS)
    return sorted(providers)


def test_g_key_env_ratchet_every_provider(home, make_cfg, monkeypatch):
    """片段的 apiKeyEnv 必须与 _inject_provider_key 真正注入的变量名逐个 provider 一致。"""
    mismatches = []
    default_urls = dsh_profile._provider_base_urls()
    for provider in _configured_providers():
        # 少数目录型 provider（如 azure）在 PROVIDER_BASE_URLS 里没有默认端点，
        # 那就必须由模型配置给出 baseUrl——否则生成侧应当拒绝（另有用例覆盖）。
        base_url = "" if default_urls.get(provider) else "https://example.invalid/v1"
        cfg = make_cfg([_model(provider, f"{provider}-model-1", base_url=base_url)])
        # 由 ensure 生成片段
        ok, why = _ensure(home, cfg)
        assert ok is True, f"{provider}: {why}"
        declared = _route(_patch(home), provider).get("apiKeyEnv")
        # 由注入侧独立算一遍「真正会被注入的变量名」
        injected, inject_ok, inject_why = _injected_key_names(monkeypatch, cfg, home)
        assert inject_ok is True, f"{provider}: {inject_why}"
        expected = {dsh_bridge._key_env_for(provider)} if dsh_bridge._key_env_for(provider) else set()
        if expected != injected:
            mismatches.append((provider, "注入侧自相矛盾", expected, injected))
        if predicted := ({declared} if declared else set()):
            if predicted != injected:
                mismatches.append((provider, "片段与注入不一致", declared, injected))
        elif injected:
            mismatches.append((provider, "片段没有 apiKeyEnv 但注入了", None, injected))
    assert mismatches == [], mismatches


def test_g_reverse_ratchet_goes_red_on_inconsistent_name(home, make_cfg, monkeypatch):
    """反向验证：把片段里的 apiKeyEnv 改成注入表里没有的名字，棘轮必须发现。"""
    monkeypatch.setattr(dsh_profile, "api_key_env_for", lambda provider: "NOT_THE_INJECTED_NAME")
    cfg = make_cfg([_model("nvidia", "vendor-model-9000", base_url="https://integrate.api.nvidia.com/v1")])
    ok, why = _ensure(home, cfg)
    assert ok is True, why
    declared = _route(_patch(home), "nvidia").get("apiKeyEnv")
    injected, _, _ = _injected_key_names(monkeypatch, cfg, home)
    assert declared == "NOT_THE_INJECTED_NAME"
    assert injected == {"NVIDIA_API_KEY"}
    assert declared not in injected, "这正是「注入了但没人读」的形态，棘轮必须能看见它"


# ---------------------------------------------------------------- 触发点


def test_h_build_env_syncs_routes_before_spawn(home, make_cfg, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(home))
    cfg = make_cfg([_model("ollama", "qwen2.5:7b", key="")])
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: cfg)

    env, why = dsh_bridge._build_env(profile="lzh-tools")

    assert env is not None, why
    assert "已同步" in why and "route=ollama" in why
    # T-486：本地端点补 /v1（OpenAI 兼容面），否则内核请求打到 /chat/completions 得 404
    assert _route(_patch(home), "ollama")["baseURL"] == "http://127.0.0.1:11434/v1"
    # T-486：本地端点必须有**非空**占位密钥，否则内核拒绝启动。
    # 只判「在且非空」不判具体值 —— 同进程里别的用例可能已往 os.environ 放过一个 key。
    assert env.get("OLLAMA_API_KEY"), "本地端点也要有占位密钥，否则内核报 No API key for provider"


def test_i_build_env_refuses_to_spawn_when_managed_route_fails(home, make_cfg, monkeypatch):
    """受管 profile 路由生成失败 ⇒ 明确拒绝启动，而不是拿旧路由硬跑。"""
    monkeypatch.setenv("DSH_HOME", str(home))
    cfg = make_cfg([_model("totally-made-up-vendor", "x-1")])
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: cfg)

    env, why = dsh_bridge._build_env(profile="lzh-tools")

    assert env is None
    assert "路由同步失败" in why and "totally-made-up-vendor" in why


def test_j_unmanaged_profile_is_never_touched(home, make_cfg, monkeypatch):
    """lzh-assistant 另有用途：一个字节都不许改。"""
    assistant = home / "profiles" / "lzh-assistant"
    assistant.mkdir(parents=True)
    patch = assistant / "cordis.patch.yml"
    original = b"- id: agent-default-model\n  config:\n    provider: agnes\n    model: agnes-2.5-flash\n"
    patch.write_bytes(original)

    monkeypatch.setenv("DSH_HOME", str(home))
    # 该 profile 的 agent-default-model 是 agnes（人工维护、不许改写）⇒ 内核真正会用的
    # 就是 agnes，所以配置里必须有一条 agnes 的 key；否则 T-114 的注入层会当场拒绝启动
    # （那是另一条用例：test_e3 在 test_dsh_credential_route_alignment.py）。
    cfg = make_cfg([_model("agnes", "agnes-2.5-flash"), _model("ollama", "qwen2.5:7b", key="")])
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: cfg)

    env, why = dsh_bridge._build_env(profile="lzh-assistant")

    assert env is not None, why
    assert "跳过路由同步" in why
    assert patch.read_bytes() == original

    ok, reason = dsh_profile.ensure_profile_routes(
        "lzh-assistant", dsh_home=home, model_config_path=cfg
    )
    assert ok is False and "不在受管列表" in reason, reason
    assert patch.read_bytes() == original
