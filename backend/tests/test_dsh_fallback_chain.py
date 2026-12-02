"""T-129：内核这条大脑路线的**模型回退链**（一条模型挂了自动换下一条）。

真实事故：用户选中的 deepseek-ai/deepseek-v4-flash-0731 被 NVIDIA 判 EOL（HTTP 410
Gone）。legacy 有 4 条 fallbackChain，自动换到 nvidia/nemotron-3.5-lightning-30b-a3b
答完；内核路径只有一条路由，直接把「AI 服务暂时不可用」摆给用户。

本文件的桩怎么驱动（不联网、不花配额、不碰真实配置）：
  · 假 CLI：用 python 自己当 "node"（DSH_NODE=sys.executable），它**读 profile 的
    agent-default-model** 决定"我是哪条模型"，再按 FAKE_DSH_SPEC 里配的行为回应
    （ok / 410 / 429 / 门禁拒 / abort / 空正文 / 慢 410）。于是「换了候选」不是靠桩
    记账，而是靠内核真会读的那一段路由真的变了才算数。
  · 假 DSH_HOME / 假模型配置一律落在 tmp（conftest 的 T-116 熔断盯着真实文件）。
  · 能力闸门打桩为四项已接通：闸门本身由 test_assistant_engine_switch.py 负责钉住，
    本文件只测闸门之后那条回退链。

反向验证在同名 test_反向_* 里：把"只有模型级故障才换"放宽成"任何失败都换" ⇒ e/f
的核心断言必须红；把回退关掉 ⇒ a 的核心断言必须红。
"""

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.core import dsh_bridge, dsh_profile

# ---------------------------------------------------------------- 真实用户配置：只读哨兵
# T-116 事故（2026-10-27）：测试把用户真实的 backend/config/model_config.json 写成了
# 只剩 1 条虚构模型，用户「所有模型消失」。conftest 有一道熔断，但本文件**不依赖它**：
# 自己算真实文件的 sha256，自己判"解析出来的路径是不是真实文件"，红了就是本文件的责任。
REAL_CONFIG_PATH = (Path(__file__).resolve().parents[1] / "config" / "model_config.json").resolve()
_REAL_SHA_AT_IMPORT = (
    hashlib.sha256(REAL_CONFIG_PATH.read_bytes()).hexdigest() if REAL_CONFIG_PATH.is_file() else ""
)


def _real_sha() -> str:
    return hashlib.sha256(REAL_CONFIG_PATH.read_bytes()).hexdigest() if REAL_CONFIG_PATH.is_file() else ""

PROFILE = "lzh-brain"

# 三条候选（provider 覆盖 nvidia 与 custom 两家，用的变量名不同：NVIDIA_API_KEY / LZH_LLM_KEY，
# 顺带把"换候选要换密钥"这条也钉住）
DEAD = "deepseek-ai/deepseek-v4-flash-0731"
LIGHTNING = "nvidia/nemotron-3.5-lightning-30b-a3b"
SUPER = "nvidia/nemotron-3-super-120b-a12b"
NANO = "nemotron-3-nano:30b"

NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
OLLAMA_URL = "https://ollama.com/v1"

TEMPLATE = (
    "# Your patch layer for this dsh profile, applied after every bundle layer:\n"
    "# a top-level YAML array of loader patch entries.\n"
    "[]\n"
)

# 假 CLI：唯一职责是"像内核一样，先看 profile 说我是哪条模型，再按剧本演"
FAKE_CLI_SOURCE = r'''
import json
import os
import sys
import time

argv = sys.argv[1:]
try:
    profile = argv[argv.index("--profile") + 1]
except (ValueError, IndexError):
    profile = ""
prompt = argv[-1] if argv else ""

home = os.environ.get("DSH_HOME", "")
patch = os.path.join(home, "profiles", profile, "cordis.patch.yml")
model = ""
if os.path.isfile(patch):
    lines = open(patch, encoding="utf-8").read().splitlines()
    for i, line in enumerate(lines):
        if line.strip() == "- id: agent-default-model":
            for follow in lines[i + 1:i + 8]:
                if follow.strip().startswith("model:"):
                    model = follow.split(":", 1)[1].strip().strip("\"'")
                    break
            break

spec = {}
spec_path = os.environ.get("FAKE_DSH_SPEC", "")
if spec_path and os.path.isfile(spec_path):
    spec = json.load(open(spec_path, encoding="utf-8"))

log = os.environ.get("FAKE_DSH_LOG", "")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(model + "\n")

behave = spec.get(model, spec.get("*", "ok"))

if behave == "ok":
    print("answer from " + model)
    sys.exit(0)

if behave == "410":
    sys.stderr.write(
        'PI_AI_ERROR: 410 Gone: the model "'
        + model
        + '" has reached its end of life\n'
    )
    sys.exit(1)

if behave == "429":
    sys.stderr.write("PI_AI_ERROR: 429 Too Many Requests (RATE_LIMIT)\n")
    sys.exit(1)

if behave == "gate":
    sys.stderr.write(
        "DENY(gate) novel.search profile=lzh-assistant reason=被权限档拒绝\n"
        "未执行：需要人工确认后才能执行\n"
    )
    sys.exit(1)

if behave == "abort":
    sys.stderr.write("pi-ai stream aborted (ABORTED): 用户已取消\n")
    sys.exit(1)

if behave == "empty":
    print("")
    sys.exit(0)

if behave == "slow410":
    time.sleep(float(os.environ.get("FAKE_DSH_SLOW_S", "6")))
    sys.stderr.write("PI_AI_ERROR: 410 Gone: reached its end of life\n")
    sys.exit(1)

sys.stderr.write("fake dsh: unknown behaviour " + behave + "\n")
sys.exit(2)
'''


# ---------------------------------------------------------------- helpers


async def _reachable_probe(url: str = "", **_kwargs):
    """T-130 测试桩：宣称门禁可达（探测的真实行为在 test_dsh_gate_address.py 里钉）。"""
    resolved = url or "http://127.0.0.1:8000/api/agent/authorize"
    return dsh_bridge.GateProbe(
        url=resolved,
        base_url=resolved.rsplit("/api/", 1)[0],
        source="测试桩",
        reached=True,
        detail="测试桩：门禁可达",
    )


def _model(entry_id, provider, model_id, base_url, key="plain-test-key"):
    return {
        "id": entry_id,
        "provider": provider,
        "modelId": model_id,
        "baseUrl": base_url,
        "apiKeys": [{"key": key}],
    }


def _base_config():
    """选中模型 = 那条 410 的模型（复现事故现场），fallbackChain 复刻真实 4 条。"""
    models = [
        _model("m-dead", "nvidia", DEAD, NVIDIA_URL, "plain-nvidia-key"),
        _model("m-light", "nvidia", LIGHTNING, NVIDIA_URL, "plain-nvidia-key"),
        _model("m-super", "nvidia", SUPER, NVIDIA_URL, "plain-nvidia-key"),
        _model("m-nano", "custom", NANO, OLLAMA_URL, "plain-ollama-key"),
        _model("m-osuper", "custom", "nemotron-3-super", OLLAMA_URL, "plain-ollama-key"),
    ]
    chain = [
        {"id": LIGHTNING, "provider": "nvidia", "modelId": LIGHTNING, "baseUrl": NVIDIA_URL},
        {"id": SUPER, "provider": "nvidia", "modelId": SUPER, "baseUrl": NVIDIA_URL},
        {"id": NANO, "provider": "custom", "modelId": NANO, "baseUrl": OLLAMA_URL},
        {"id": "nemotron-3-super", "provider": "custom", "modelId": "nemotron-3-super", "baseUrl": OLLAMA_URL},
    ]
    return {
        "models": models,
        "activeModelId": "m-dead",
        "defaultModelId": "m-dead",
        "fallbackConfig": {"enabled": True, "maxCandidates": 3, "totalBudgetSeconds": 120},
        "fallbackChain": chain,
    }


def _patch_entries(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _default_model(path):
    """profile 里内核**真会读**的那条默认模型：(provider, model)。"""
    for entry in _patch_entries(path):
        if isinstance(entry, dict) and entry.get("id") == "agent-default-model":
            cfg = entry.get("config") or {}
            return cfg.get("provider"), cfg.get("model")
    return None, None


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """假 DSH_HOME + 假 CLI + 假模型配置；闸门打桩为四项已接通。

    隔离手段是**两层**，而且第二层不靠环境变量（环境变量被谁清掉都不影响）：
      ① LZH_MODEL_CONFIG_PATH → tmp；
      ② 直接把 app.core.paths.model_config_path 换成返回 tmp 的函数——生产代码
         （dsh_bridge._model_config_path）是**调用时**才 import 这个名字的，
         换掉属性就换了它的全部读写口。
    再加一道自证：
      ③ 写之前断言"解析出来的配置路径不是真实用户配置"；
      ④ 整段前后比对真实文件的 sha256，变了就当场 fail 并把责任说清楚。
    """
    monkeypatch.delenv("DSH_MODEL_ID", raising=False)
    monkeypatch.delenv(dsh_bridge.FALLBACK_ENABLED_ENV, raising=False)
    monkeypatch.delenv(dsh_bridge.FALLBACK_MAX_CANDIDATES_ENV, raising=False)
    monkeypatch.delenv(dsh_bridge.FALLBACK_BUDGET_ENV, raising=False)

    home = tmp_path / "dsh-home"
    profile_dir = home / "profiles" / PROFILE
    profile_dir.mkdir(parents=True)
    patch_path = profile_dir / "cordis.patch.yml"
    patch_path.write_bytes(TEMPLATE.encode("utf-8"))

    cli = tmp_path / "fake_dsh.py"
    cli.write_text(FAKE_CLI_SOURCE, encoding="utf-8")
    spec_path = tmp_path / "spec.json"
    log_path = tmp_path / "calls.log"
    spec_path.write_text(json.dumps({"*": "ok"}), encoding="utf-8")
    log_path.write_text("", encoding="utf-8")

    monkeypatch.setenv("DSH_NODE", sys.executable)
    monkeypatch.setenv("DSH_CLI_ENTRY", str(cli))
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.setenv("DSH_PROFILE", PROFILE)
    monkeypatch.setenv("FAKE_DSH_SPEC", str(spec_path))
    monkeypatch.setenv("FAKE_DSH_LOG", str(log_path))

    # 模型配置：两层隔离之后才允许写（见上面 docstring ①②③④）
    from app.core import paths as app_paths

    tmp_cfg = tmp_path / "t129-model_config.json"
    monkeypatch.setattr(app_paths, "model_config_path", lambda: tmp_cfg, raising=True)
    real_sha_before = _real_sha()

    cfg_path = app_paths.model_config_path()
    assert cfg_path.resolve() != REAL_CONFIG_PATH, (
        "T-129 测试自证失败：模型配置解析成了**真实用户配置** "
        f"{cfg_path}；本文件绝不允许读写它"
    )
    cfg_path.write_text(json.dumps(_base_config(), ensure_ascii=False), encoding="utf-8")

    # 闸门不是本文件被测对象（见模块 docstring）
    caps = tuple(
        dsh_bridge.DshCapability(key, label, True, "测试桩：四项已接通")
        for key, label in (
            ("tool_whitelist", "① 工具面白名单"),
            ("permission_gate", "② 权限档位与确认门"),
            ("domain_endpoints", "③ 领域工具端点"),
            ("credentials_routes", "④ 凭据注入与路由生成"),
        )
    )
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kw: caps)
    # T-130：闸门通过之后、spawn 之前还有一道「门禁自检」（真去 GET 后端 /api/health）。
    # 它同样不是本文件被测对象，给可达桩；探测的真实行为（真服务 / 真不可达）
    # 由 tests/test_dsh_gate_address.py 钉住。
    monkeypatch.setattr(dsh_bridge, "probe_gate_url", _reachable_probe)

    def calls():
        text = log_path.read_text(encoding="utf-8").strip()
        return [line for line in text.splitlines() if line]

    def set_spec(mapping):
        spec_path.write_text(json.dumps(mapping), encoding="utf-8")

    def set_config(cfg):
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def config():
        return json.loads(cfg_path.read_text(encoding="utf-8"))

    yield SimpleNamespace(
        home=home,
        profile_dir=profile_dir,
        patch_path=patch_path,
        cfg_path=cfg_path,
        cli=cli,
        calls=calls,
        set_spec=set_spec,
        set_config=set_config,
        config=config,
        caps=caps,
    )

    # ④ 收尾自证：真实用户配置一个字节都不许变（不依赖 conftest 的熔断）
    real_sha_after = _real_sha()
    assert real_sha_after == real_sha_before, (
        "[T-129 自证] 本用例把真实用户配置写坏了："
        f"{REAL_CONFIG_PATH} sha256 {real_sha_before} → {real_sha_after}"
    )


def _run(prompt="问一句", **kwargs):
    kwargs.setdefault("timeout_s", 30.0)
    return asyncio.run(dsh_bridge.run_assistant_task(prompt, tier="global", **kwargs))


# ---------------------------------------------------------------- a) 410 → 换下一条


def test_a_第一条候选410时自动换第二条并最终成功(lab):
    lab.set_spec({DEAD: "410", LIGHTNING: "ok"})

    result = _run()

    assert result.ok is True, result.reason
    assert result.text.startswith("answer from " + LIGHTNING)
    # 真的 spawn 了两次，顺序＝先选中、再 fallbackChain 第一条
    assert lab.calls() == [DEAD, LIGHTNING]

    assert [a.model_id for a in result.attempts] == [DEAD, LIGHTNING]
    first, second = result.attempts
    assert (first.source, second.source) == ("selected", "fallback")
    assert (first.index, second.index) == (1, 2)
    assert first.status == dsh_bridge.STATUS_NONZERO_EXIT
    assert first.retryable is True and first.kind == "model_unavailable"
    # 失败原因必须写清"为什么"（410 与 EOL 文案都在）
    assert "410" in first.reason and "end of life" in first.reason
    assert first.elapsed_s >= 0.0
    assert second.kind == "success" and second.retryable is False
    # 候选三元组齐全，能被上层结构化消费
    assert (second.provider, second.model_id, second.base_url) == ("nvidia", LIGHTNING, NVIDIA_URL)


# ---------------------------------------------------------------- b) 第一条成功 ⇒ 只 spawn 一次


def test_b_第一条就成功时只spawn一次(lab):
    lab.set_spec({"*": "ok"})

    result = _run()

    assert result.ok is True
    assert result.text.startswith("answer from " + DEAD)
    assert lab.calls() == [DEAD], "第一条就成功，回退链不得被触发"
    assert len(result.attempts) == 1
    assert result.attempts[0].kind == "success"


# ---------------------------------------------------------------- c) 三条全失败 ⇒ 结构化 + 中性文案


def test_c_三条候选全失败时给结构化错误且用户文案中性(lab):
    lab.set_spec({"*": "410"})

    result = _run()

    assert result.ok is False
    assert result.status == dsh_bridge.STATUS_ALL_MODELS_FAILED
    assert len(result.attempts) == 3
    assert [a.model_id for a in result.attempts] == [DEAD, LIGHTNING, SUPER]
    assert all(a.kind == "model_unavailable" and a.retryable for a in result.attempts)
    # 「试过哪几条、各自为什么失败」写进 reason（内部字段）
    for a in result.attempts:
        assert f"#{a.index} {a.provider}/{a.model_id}" in result.reason
        assert a.reason in result.reason

    # 用户可见文案必须中性：不含端点名 / 模型 id / 内部状态码 / 内部码
    from app.api import ai as ai_api

    payload = ai_api._engine_error_response(
        result.status, result.reason, result.capabilities, result.attempts
    )
    assert payload["msg"] == "AI 服务暂时不可用，请稍后再试"
    for leak in (NVIDIA_URL, "integrate.api.nvidia", DEAD, LIGHTNING, SUPER, "410",
                 "PI_AI_ERROR", "all_models_failed", "model_unavailable", "nvidia"):
        assert leak not in payload["msg"], "面向用户的 msg 不得回显：" + leak
    # 明细只在 engine 里（结构化），一条不少
    assert len(payload["engine"]["attempts"]) == 3
    assert payload["engine"]["attempts"][0]["model_id"] == DEAD


# ---------------------------------------------------------------- d) 429 限流


def test_d_429限流也触发回退(lab):
    lab.set_spec({DEAD: "429", LIGHTNING: "ok"})

    result = _run()

    assert result.ok is True
    assert lab.calls() == [DEAD, LIGHTNING]
    assert result.attempts[0].kind == "rate_limited"
    assert result.attempts[0].retryable is True
    assert "429" in result.attempts[0].reason


# ---------------------------------------------------------------- e) 工具被门禁拒 ⇒ 不换


def test_e_工具被门禁拒绝时不触发回退(lab):
    """门禁拒是**业务拒绝**：换模型也一模一样，绝不能烧三条候选的时长。"""
    lab.set_spec({DEAD: "gate", LIGHTNING: "ok"})

    result = _run()

    assert lab.calls() == [DEAD], "业务拒绝不得触发回退（spawn 必须只有 1 次）"
    assert result.ok is False
    assert len(result.attempts) == 1
    assert result.attempts[0].kind == "business_refusal"
    assert result.attempts[0].retryable is False


# ---------------------------------------------------------------- f) 用户 abort ⇒ 不换


def test_f_用户abort时不触发回退(lab):
    lab.set_spec({DEAD: "abort", LIGHTNING: "ok"})

    result = _run()

    assert lab.calls() == [DEAD], "用户主动中止不得触发回退"
    assert result.ok is False
    assert result.attempts[0].kind == "aborted"
    assert result.attempts[0].retryable is False


def test_f2_spawn期间被取消时_不换候选且路由还原(lab, monkeypatch):
    """CancelledError（进程级取消）必须原样上抛，且不许把用户配置留在半路。"""
    seen = []

    async def _cancelled(prompt, **kwargs):
        seen.append(kwargs.get("candidate", {}).get("modelId"))
        raise asyncio.CancelledError()

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _cancelled)

    with pytest.raises(asyncio.CancelledError):
        _run()

    assert seen == [DEAD], "取消只发生过一次，说明没有换下一条"
    # 收尾把路由还原成"模型管理里选中的那条"
    assert _default_model(lab.patch_path) == ("nvidia", DEAD)


# ---------------------------------------------------------------- g) 路由段：生效/还原


def test_g_回退成功后受管路由段指向生效的那条(lab):
    lab.set_spec({DEAD: "410", LIGHTNING: "ok"})

    result = _run()

    assert result.ok is True
    assert _default_model(lab.patch_path) == ("nvidia", LIGHTNING)
    # 受管段里那条 route 也必须是候选的端点（内核读的就是它）
    docs = _patch_entries(lab.patch_path)
    route = next(e for e in docs if isinstance(e, dict) and e.get("id") == "llm-pi-ai")
    assert route["config"]["providers"]["nvidia"]["baseURL"] == NVIDIA_URL
    assert {"id": LIGHTNING} in route["config"]["providers"]["nvidia"]["models"]


def test_g2_全部失败后受管路由段回到原选中模型(lab):
    lab.set_spec({"*": "410"})

    result = _run()

    assert result.ok is False
    assert _default_model(lab.patch_path) == ("nvidia", DEAD), "失败后必须还原成用户选中的那条"


def test_g3_回退到另一家provider时密钥变量按候选对齐(lab):
    """候选跨 provider（nvidia → custom）时，route 的 apiKeyEnv 必须跟着换。"""
    cfg = _base_config()
    cfg["fallbackChain"] = [
        {"id": NANO, "provider": "custom", "modelId": NANO, "baseUrl": OLLAMA_URL}
    ]
    lab.set_config(cfg)
    lab.set_spec({DEAD: "410", NANO: "ok"})

    result = _run()

    assert result.ok is True, result.reason
    assert lab.calls() == [DEAD, NANO]
    assert _default_model(lab.patch_path) == ("custom", NANO)
    docs = _patch_entries(lab.patch_path)
    route = next(e for e in docs if isinstance(e, dict) and e.get("id") == "llm-pi-ai")
    assert route["config"]["providers"]["custom"]["apiKeyEnv"] == dsh_bridge.KEY_ENV_NAME


# ---------------------------------------------------------------- h) 候选去重


def test_h_候选去重_与选中模型重复的不重复试(lab):
    cfg = _base_config()
    cfg["fallbackChain"] = [
        {"id": DEAD, "provider": "nvidia", "modelId": DEAD, "baseUrl": NVIDIA_URL},
        {"id": LIGHTNING, "provider": "nvidia", "modelId": LIGHTNING, "baseUrl": NVIDIA_URL},
        {"id": "dup-lightning", "provider": "nvidia", "modelId": LIGHTNING, "baseUrl": NVIDIA_URL},
        {"id": NANO, "provider": "custom", "modelId": NANO, "baseUrl": OLLAMA_URL},
    ]
    lab.set_config(cfg)
    lab.set_spec({DEAD: "410", LIGHTNING: "ok"})

    result = _run()

    assert lab.calls() == [DEAD, LIGHTNING], "重复候选（含选中那条）不得重复试"
    assert [a.model_id for a in result.attempts] == [DEAD, LIGHTNING]


def test_h2_候选上限默认三条且可配(lab):
    candidates = dsh_bridge.fallback_candidates(lab.config())
    assert [c["modelId"] for c in candidates] == [DEAD, LIGHTNING, SUPER]
    assert dsh_bridge.fallback_policy(lab.config()).max_candidates == 3

    import os

    os.environ[dsh_bridge.FALLBACK_MAX_CANDIDATES_ENV] = "2"
    try:
        assert [c["modelId"] for c in dsh_bridge.fallback_candidates(lab.config())] == [DEAD, LIGHTNING]
    finally:
        del os.environ[dsh_bridge.FALLBACK_MAX_CANDIDATES_ENV]


# ---------------------------------------------------------------- i) 错误分类表


@pytest.mark.parametrize(
    "status,reason,stderr_tail,expected",
    [
        # ---- 换（模型级故障）----
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 410 Gone: reached its end of life", (True, "model_unavailable")),
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 404 model not found", (True, "model_unavailable")),
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 400 invalid model 'x'", (True, "invalid_model")),
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 429 Too Many Requests (RATE_LIMIT)", (True, "rate_limited")),
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 503 Service Unavailable (SERVER)", (True, "upstream_server")),
        ("timeout", "超时 110.0s，已终止子进程", "", (True, "timeout")),
        ("nonzero_exit", "子进程退出码 1", "fetch failed: ECONNRESET (TRANSPORT)", (True, "network")),
        # ---- 不换（业务拒绝 / 配置 / 用户 / 空回复）----
        ("nonzero_exit", "子进程退出码 1", "DENY(gate) reason=被权限档拒绝\n未执行：需要人工确认", (False, "business_refusal")),
        ("nonzero_exit", "子进程退出码 1", "tool call refused: allowed: false", (False, "business_refusal")),
        ("nonzero_exit", "子进程退出码 1", "pi-ai stream aborted (ABORTED)", (False, "aborted")),
        ("spawn_error", "prompt 为空，拒绝调用", "", (False, "empty_prompt")),
        ("capability_gap", "① 工具面白名单 未接通：缺 T-021 桥", "", (False, "capability_gap")),
        ("not_configured", "profile 路由同步失败：provider=custom 缺 baseURL", "", (False, "config_error")),
        ("nonzero_exit", "子进程退出码 1", "PI_AI_ERROR: 401 Unauthorized (AUTH)", (False, "config_error")),
        ("ok", "", "", (False, "empty_reply")),
        ("nonzero_exit", "子进程退出码 1", "段错误（认不出来的失败）", (False, "other")),
    ],
)
def test_i_错误分类表逐项(status, reason, stderr_tail, expected):
    """这张表就是"哪些换、哪些不换"的唯一实现，逐项钉住。"""
    assert dsh_bridge.classify_dsh_failure(
        status, reason=reason, stderr_tail=stderr_tail, text=""
    ) == expected


def test_i2_分类表的两个集合互斥且覆盖全部kind(lab):
    overlap = dsh_bridge.RETRYABLE_KINDS & dsh_bridge.NON_RETRYABLE_KINDS
    assert not overlap, f"一个 kind 不能既换又不换：{overlap}"
    assert "success" not in dsh_bridge.RETRYABLE_KINDS


# ---------------------------------------------------------------- j) attempts 结构


def test_j_attempts的数据结构(lab):
    """engine 返回给上层的结构（不含 key、不含 prompt）：键集在此钉住。"""
    lab.set_spec({DEAD: "410", LIGHTNING: "ok"})

    result = _run()
    attempt = result.attempts[0]

    for field in ("index", "provider", "model_id", "base_url", "source",
                  "status", "kind", "reason", "elapsed_s", "retryable"):
        assert hasattr(attempt, field), field
    assert set(attempt.to_dict()) == {
        "index", "provider", "model_id", "base_url", "source",
        "status", "kind", "reason", "elapsed_s", "retryable",
    }
    assert isinstance(attempt.to_dict()["elapsed_s"], float)
    assert isinstance(attempt.to_dict()["retryable"], bool)
    # 结构里不许出现密钥原文
    dumped = json.dumps([a.to_dict() for a in result.attempts])
    assert "plain-nvidia-key" not in dumped and "plain-ollama-key" not in dumped


# ---------------------------------------------------------------- k) 开关与预算


def test_k_回退关掉时只试选中那条(lab, monkeypatch):
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")
    lab.set_spec({"*": "410"})

    result = _run()

    assert lab.calls() == [DEAD], "关掉回退就只许试选中的那条"
    assert len(result.attempts) == 1
    # 单次尝试：状态原样上抛（不改成 all_models_failed）
    assert result.status == dsh_bridge.STATUS_NONZERO_EXIT


def test_k2_总时长上限会夹住每次spawn的超时(lab, monkeypatch):
    """预算 40s、单次超时给 110s ⇒ 每次 spawn 的 timeout 必须被预算夹到 ≈40s。"""
    monkeypatch.setenv(dsh_bridge.FALLBACK_BUDGET_ENV, "40")
    seen = []

    async def _fake(prompt, *, timeout_s=180.0, **kwargs):
        seen.append(timeout_s)
        return dsh_bridge.DshResult(ok=False, status="nonzero_exit", reason="子进程退出码 1",
                                    stderr_tail="PI_AI_ERROR: 410 Gone")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _fake)

    result = _run(timeout_s=110.0)

    assert len(seen) == 3 and all(t <= 40.0 + 0.001 for t in seen), seen
    assert result.status == dsh_bridge.STATUS_ALL_MODELS_FAILED


def test_k3_预算用尽后不再开新的一条(lab, monkeypatch):
    monkeypatch.setenv(dsh_bridge.FALLBACK_BUDGET_ENV, "5")
    monkeypatch.setenv("FAKE_DSH_SLOW_S", "6")
    lab.set_spec({"*": "slow410"})

    result = _run(timeout_s=60.0)

    assert lab.calls() == [DEAD], "第一条就吃光了总预算，不许再开第二条"
    assert len(result.attempts) == 1


# ---------------------------------------------------------------- 隔离自证


def test_z_隔离自证_读写都不碰真实用户配置(lab, monkeypatch):
    """T-116 的账不能再记到这套测试头上：这里自己算、自己断言。

    · 解析出来的配置路径必须落在 pytest 的 tmp 里，且**不等于**真实文件；
    · 本文件所有读写都发生在那份 tmp 副本上；
    · 真实用户配置的 sha256 与 import 时逐字节相同。
    """
    from app.core.paths import model_config_path

    resolved = Path(model_config_path()).resolve()
    assert resolved != REAL_CONFIG_PATH, f"解析到了真实用户配置：{resolved}"
    assert resolved == lab.cfg_path.resolve() == lab.cfg_path
    assert "pytest" in str(resolved).lower() or "tmp" in str(resolved).lower(), resolved
    # 第二层隔离不靠环境变量：把变量整条摘掉，解析结果仍然是 tmp（monkeypatch 换的是函数）
    monkeypatch.delenv("LZH_MODEL_CONFIG_PATH", raising=False)
    from app.core.paths import model_config_path as _resolve_again

    assert Path(_resolve_again()).resolve() == lab.cfg_path.resolve(), (
        "环境变量被摘掉后就指回真实配置了 —— 说明隔离只靠 env，等于没有隔离"
    )
    assert _real_sha() == _REAL_SHA_AT_IMPORT, "真实用户配置在本次运行中被改动了"
    # 真实文件里仍然是用户那 7 条模型与"可用的那条"被选中（不是测试数据）
    real = json.loads(REAL_CONFIG_PATH.read_text(encoding="utf-8"))
    assert len(real.get("models") or []) >= 1
    assert real.get("activeModelId") != "m-dead", "测试数据漏进了真实配置"


# ---------------------------------------------------------------- 反向验证


def test_反向_任何失败都重试时门禁拒绝与abort也会换模型(lab, monkeypatch):
    """把"只有模型级故障才换"放宽成"任何失败都换" ⇒ e/f 的核心断言必须红。

    e/f 断言的是 spawn 次数恒为 1；放宽分类器后次数必然 > 1，e/f 会当场失败——
    这就是它们不是自证的证据。
    """
    monkeypatch.setattr(dsh_bridge, "classify_dsh_failure", lambda *a, **k: (True, "other"))
    lab.set_spec({DEAD: "gate", LIGHTNING: "ok"})

    result = _run()

    assert lab.calls() != [DEAD], "放宽后本该红：门禁拒绝被当成可重试"
    assert len(result.attempts) > 1


def test_反向_回退关掉后a的第二条成功不再发生(lab, monkeypatch):
    """把回退关掉 ⇒ a 的核心断言（换到第二条并成功）必须红。"""
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")
    lab.set_spec({DEAD: "410", LIGHTNING: "ok"})

    result = _run()

    assert result.ok is False, "回退关掉后本该红：第一条 410 就是最终结果"
    assert lab.calls() == [DEAD]
