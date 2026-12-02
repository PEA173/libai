"""T-092：dsh_bridge 的凭据注入必须写进 **DSH 真正读取** 的变量名。

事实来源（dsh 0.2.1-rc.3，勿凭印象改）：
- 目录型 provider 的默认密钥变量名：
  packages/llm/llm-pi-ai/src/provider-data.generated.ts:9-51
- 路由显式 apiKeyEnv 优先，且一旦命名、取不到就失败（不静默回落）：
  packages/llm/llm-pi-ai/src/index.ts:188-198
- 名字从启动环境（process env 为最可信层）取：
  packages/llm/llm-pi-ai/src/auth.ts:203-215
- llm-deepseek 插件另读端点变量 $DEEPSEEK_BASE_URL：
  packages/llm/llm-deepseek/src/config.ts:115-119
- 非目录型 provider（agnes / custom）的名字由 profile 的 apiKeyEnv 决定，
  我们的 profile 声明 LZH_LLM_KEY：
  dsh-home/profiles/lzh-assistant/cordis.patch.yml:23
"""

import json
import shutil
import subprocess

import pytest

from app.core import dsh_bridge

# 明文假 key（不带 sk- 前缀，避免脱敏正则掩盖真实断言）
PLAIN_KEY = "deepseek-PLAIN-key-0123456789"
PROFILE_NAME = dsh_bridge.PROFILE_KEY_ENV


def _model(provider: str, key: str = "", **extra):
    model = {
        "id": "m1",
        "modelId": f"{provider}-chat",
        "provider": provider,
        "apiKeys": [{"key": key}] if key else [],
    }
    model.update(extra)
    return model


@pytest.fixture()
def use_cfg(tmp_path, monkeypatch):
    """把模型配置换成给定的 mock（同时清干净可能污染选择的环境变量）。"""
    monkeypatch.delenv("DSH_MODEL_ID", raising=False)

    def _apply(models):
        path = tmp_path / "model_config.json"
        path.write_text(json.dumps({"models": models}), encoding="utf-8")
        monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: path)
        return path

    return _apply


@pytest.fixture(autouse=True)
def _isolate_t114_layers(tmp_path, monkeypatch):
    """本文件只验「provider → 变量名」这张映射表本身。

    T-114 之后注入多了两层输入：profile 声明的路由、backend/.env 部署凭据。它们属于
    部署事实、随机器而变；映射用例必须只走「选中的模型」这一条路径，否则同一份代码
    会因为别人机器 .env 里多一个变量而红。两层各自的用例在
    tests/test_dsh_credential_route_alignment.py。
    """
    monkeypatch.setattr(dsh_bridge, "_profile_route_declarations", lambda profile_name: ([], ""))
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "")
    monkeypatch.setattr(dsh_bridge, "_profile_default_model", lambda profile_name: ("", "", "已隔离"))
    # 默认 profile 现在是**受管**的 lzh-brain，_build_env() 会真的去生成路由 ——
    # 所以 DSH_HOME 必须指向临时目录，绝不能把 mock 模型写进用户真实 profile。
    home = tmp_path / "dsh-home"
    prof = home / "profiles" / dsh_bridge.DEFAULT_PROFILE
    prof.mkdir(parents=True)
    (prof / "cordis.patch.yml").write_bytes(b"- id: ui-settings-general\n  disabled: true\n")
    monkeypatch.setenv("DSH_HOME", str(home))


# ============================================================
# 1) 目录型 provider ⇒ DSH 自带变量名，且不出现自造名
# ============================================================

@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("deepseek", "DEEPSEEK_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("anthropic", "ANTHROPIC_API_KEY"),
        ("nvidia", "NVIDIA_API_KEY"),
    ],
)
def test_provider_maps_to_canonical_env(use_cfg, provider, expected):
    use_cfg([_model(provider, PLAIN_KEY)])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env[expected] == PLAIN_KEY
    assert env.get(PROFILE_NAME) is None, f"{provider} 不该注入自造名 {PROFILE_NAME}"
    assert expected in reason and PROFILE_NAME not in reason


def test_agnes_uses_profile_declared_name(use_cfg):
    """agnes 不在 pi-ai 目录里：DSH 读的就是 profile 声明的 apiKeyEnv。"""
    use_cfg([_model("agnes", PLAIN_KEY)])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env == {PROFILE_NAME: PLAIN_KEY}
    assert PROFILE_NAME in reason


def test_deepseek_also_sets_base_url_env(use_cfg):
    """$DEEPSEEK_BASE_URL 是 llm-deepseek 插件真读的端点变量。"""
    use_cfg([_model("deepseek", PLAIN_KEY, baseUrl="https://api.deepseek.com/v1")])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env["DEEPSEEK_BASE_URL"] == "https://api.deepseek.com/v1"


def test_openai_has_no_base_url_env(use_cfg):
    """openai 路由的端点来自 profile config，没有 baseURL 环境变量。"""
    use_cfg([_model("openai", PLAIN_KEY, baseUrl="https://example.invalid/v1")])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert "OPENAI_BASE_URL" not in env
    assert set(env) == {"OPENAI_API_KEY"}


# ============================================================
# 2) 认不出的 provider / 没有 apiKey ⇒ 明确失败（不许静默成功）
# ============================================================

def test_unknown_provider_fails_loudly(use_cfg):
    use_cfg([_model("totally-made-up-vendor", PLAIN_KEY)])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is False
    assert "totally-made-up-vendor" in reason
    assert "已知映射" in reason
    assert env == {}, "失败时不许写任何变量"


def test_missing_api_key_fails_loudly(use_cfg):
    use_cfg([_model("deepseek")])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is False
    assert "apiKeys" in reason
    assert env == {}


def test_empty_key_fails_loudly(use_cfg):
    use_cfg([{"id": "m1", "modelId": "x", "provider": "deepseek", "apiKeys": [{"key": ""}]}])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is False
    assert "为空" in reason


def test_read_model_key_skips_disabled_first_key():
    """P1：apiKeys[0] 被禁用时，必须继续用后面启用的 key。"""
    model = {
        "modelId": "x",
        "apiKeys": [
            {"keyId": "k1", "key": "sk-disabled", "enabled": False},
            {"keyId": "k2", "key": "sk-enabled", "enabled": True},
        ],
    }
    key, why = dsh_bridge._read_model_key(model)
    assert key == "sk-enabled", why

def test_local_ollama_needs_no_key(use_cfg):
    """本地端点不需要真密钥；但内核要求路由声明 apiKeyEnv（T-486），所以注入占位值。"""
    use_cfg([_model("ollama")])
    env: dict[str, str] = {}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True
    # T-486：本地家族也必须有占位变量，否则内核会报 No API key for provider。
    assert env == {"OLLAMA_API_KEY": "local-no-key"}
    assert "不需要真密钥" in reason


# ============================================================
# 3) 外部已提供目标变量 ⇒ 沿用现有值、跳过解密
# ============================================================

def test_existing_env_wins_over_decryption(use_cfg):
    """密文坏掉也无所谓：env 里已有目标变量就直接用它（优先级：env > 配置）。"""
    use_cfg([{"id": "m1", "modelId": "x", "provider": "deepseek",
              "apiKeys": [{"key": "gAAAAABnot-a-real-token", "encrypted": True}]}])
    env = {"DEEPSEEK_API_KEY": "from-real-environment"}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env["DEEPSEEK_API_KEY"] == "from-real-environment"
    assert "沿用" in reason


def test_profile_name_env_still_works_for_agnes(use_cfg):
    use_cfg([_model("agnes", "")])
    env = {PROFILE_NAME: "already-set"}
    ok, reason = dsh_bridge._inject_provider_key(env)
    assert ok is True, reason
    assert env[PROFILE_NAME] == "already-set"


# ============================================================
# 4) 端到端：用 _build_env() 的真 env 起 node，证明 DSH 侧能看见
# ============================================================

_PROBE_JS = (
    "const n=process.argv[1];const v=process.env[n];"
    "console.log('PROBE '+n+' '+(v===undefined?'MISSING':'PRESENT')+' '+(v?v.length:0))"
)


def _node_probe(env: dict[str, str], name: str) -> str:
    """真起一个 node 子进程，打印「目标变量是否存在 + 长度」（不打印 key 本身）。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过 DSH 侧可见性端到端")
    out = subprocess.run(
        [node, "-e", _PROBE_JS, name],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.fixture()
def clean_provider_env(monkeypatch):
    for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "NVIDIA_API_KEY", PROFILE_NAME):
        monkeypatch.delenv(name, raising=False)


def test_e2e_dsh_side_sees_deepseek_key(use_cfg, clean_provider_env):
    use_cfg([_model("deepseek", PLAIN_KEY)])
    env, why = dsh_bridge._build_env()
    assert env is not None, why
    probe = _node_probe(env, "DEEPSEEK_API_KEY")
    assert probe == f"PROBE DEEPSEEK_API_KEY PRESENT {len(PLAIN_KEY)}", probe
    # 反向确认：自造名没有被注入，子进程看不到
    assert _node_probe(env, PROFILE_NAME) == f"PROBE {PROFILE_NAME} MISSING 0"
    # 也不许把明文写进日志原因里
    assert PLAIN_KEY not in why


def test_e2e_agnes_side_sees_profile_name(use_cfg, clean_provider_env):
    use_cfg([_model("agnes", PLAIN_KEY)])
    env, why = dsh_bridge._build_env()
    assert env is not None, why
    assert _node_probe(env, PROFILE_NAME) == f"PROBE {PROFILE_NAME} PRESENT {len(PLAIN_KEY)}"


def test_e2e_probe_would_go_red_on_the_old_mapping(use_cfg, clean_provider_env, monkeypatch):
    """反向验证：把映射退回自造名，DSH 侧就看不见 DEEPSEEK_API_KEY。

    这正是 T-092 修的缺陷——「注入成功、无人读取」。本用例证明 step 4 的断言真有效。
    """
    use_cfg([_model("deepseek", PLAIN_KEY)])
    monkeypatch.setitem(dsh_bridge.PROVIDER_KEY_ENV, "deepseek", PROFILE_NAME)
    env, why = dsh_bridge._build_env()
    assert env is not None, why
    assert _node_probe(env, "DEEPSEEK_API_KEY") == "PROBE DEEPSEEK_API_KEY MISSING 0"
    # 旧映射下「看起来注入了」，但注的是 DSH 不读的名字
    assert env[PROFILE_NAME] == PLAIN_KEY
