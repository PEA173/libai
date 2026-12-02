"""T-252 第一步：档位声明层 / provider 特判搬迁 / 非法档位日志的单测。

口径：
1. 声明层四级来源（模型声明 → 目录 → 家族表 → 无），source 与 supported 必须如实；
2. 搬走 llm_helper 的 provider 硬编码后，行为必须与改造前逐条一致 —— 唯一例外是
   「声明集里没有 high 却发出 high」的自相矛盾（T-237 F5：agnes-2.5-flash 只声明 max）；
3. max 只有在支持集含 max 时才存在；声明外的档位仍然不发，但要记日志。
"""

import pytest

from app.core import effort_declaration as decl
from app.core import llm_helper
from app.core.effort_declaration import (
    TOGGLE_STYLES,
    declaration_supports_efforts,
    resolve_effort_declaration,
)
from app.core.llm_helper import (
    GENERIC_REASONING_EFFORTS,
    _normalize_reasoning_effort,
    _reasoning_thinking_budget,
)

_FULL = ["low", "medium", "high"]
_FULL_MAX = ["low", "medium", "high", "max"]
_ONLY_MAX = ["max"]

# T-237 表A-1：model_config.json 的 7 条模型（固定副本，配置漂移不影响本用例）
_CONFIG_MODELS = [
    {"id": "c1", "modelId": "agnes-2.0-flash", "provider": "agnes"},
    {"id": "c2", "modelId": "agnes-image-2.5-flash", "provider": "agnes"},
    {"id": "c3", "modelId": "nvidia/nemotron-3.5-lightning-30b-a3b", "provider": "nvidia"},
    {"id": "c4", "modelId": "nemotron-3-nano:30b", "provider": "custom"},
    {
        "id": "c5",
        "modelId": "deepseek-ai/deepseek-v4-flash-0731",
        "provider": "nvidia",
        "reasoningEfforts": _FULL,
        "defaultReasoningEffort": "medium",
    },
    {"id": "c6", "modelId": "nemotron-3-super", "provider": "custom"},
    {"id": "c7", "modelId": "nvidia/nemotron-3-super-120b-a12b", "provider": "nvidia"},
]


def _legacy_normalize(effort, provider, declared=None):
    """改造前实现（逐字冻结，仅用于等价对照；业务代码不得使用）。"""
    value = (effort or "").strip().lower()
    if not value or value == "off":
        return ""
    if declared:
        if value not in declared:
            return ""
    elif value not in GENERIC_REASONING_EFFORTS:
        return ""
    if value == "max" and provider != "deepseek":
        return "high"
    return value


class _LogRecorder:
    def __init__(self):
        self.calls = []

    def __call__(self, message, *args, **kwargs):
        self.calls.append((message, args))


@pytest.fixture(autouse=True)
def _isolate_catalog():
    decl.clear_catalog_declarations()
    yield
    decl.clear_catalog_declarations()


def _patch_models(monkeypatch, models):
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: {"models": models})


# ── a. 声明层四级回退 ────────────────────────────────────────────────────


def test_source_model_declaration_wins(monkeypatch):
    _patch_models(monkeypatch, [
        {
            "id": "cfg-d",
            "modelId": "declared-model",
            "provider": "nvidia",
            "reasoningEfforts": ["low", "high", "off", "ULTRA"],
            "defaultReasoningEffort": "high",
        },
    ])
    result = resolve_effort_declaration("declared-model", "nvidia")
    assert result["source"] == "model"
    assert result["supported"] == ["low", "high"]
    assert result["wire"] == {"low": "low", "high": "high"}
    assert result["default"] == "high"
    assert result["toggle_style"] in TOGGLE_STYLES
    assert declaration_supports_efforts(result) is True


def test_source_catalog_used_when_config_has_no_declaration(monkeypatch):
    _patch_models(monkeypatch, [{"id": "cfg-x", "modelId": "catalog-model", "provider": "agnes"}])
    decl.register_catalog_declaration("catalog-model", "agnes", ["low", "max"], default="max")
    result = resolve_effort_declaration("catalog-model", "agnes")
    assert result["source"] == "catalog"
    assert result["supported"] == ["low", "max"]
    # agnes 不是原生 max 路由，且 high 不在声明集 → 不许跨界发 high，原样发 max
    assert result["wire"] == {"low": "low", "max": "max"}
    assert result["default"] == "max"


@pytest.mark.parametrize("provider", ["deepseek", "nvidia", "agnes", "DeepSeek-ai"])
def test_source_family_table(monkeypatch, provider):
    _patch_models(monkeypatch, [])
    result = resolve_effort_declaration("whatever-model", provider)
    assert result["source"] == "family"
    assert result["supported"] == ["low", "medium", "high"]
    assert result["wire"] == {"low": "low", "medium": "medium", "high": "high"}
    assert result["default"] == ""


@pytest.mark.parametrize("provider", ["custom", "openai", "zhipu", "mistral", ""])
def test_source_none_when_nothing_found(monkeypatch, provider):
    _patch_models(monkeypatch, [])
    result = resolve_effort_declaration("mystery-model", provider)
    assert result["source"] == "none"
    assert result["supported"] == []
    assert result["wire"] == {}
    assert result["default"] == ""
    assert result["toggle_style"] in TOGGLE_STYLES
    assert declaration_supports_efforts(result) is False


@pytest.mark.parametrize(
    "provider,expected",
    [
        ("openai", "chat_template_thinking_false"),
        ("deepseek", "chat_template_thinking_false"),
        ("custom", "chat_template_thinking_false"),
        ("anthropic", "omit"),
        ("google", "omit"),
        ("ollama", "omit"),
        ("mistral", "omit"),
    ],
)
def test_toggle_style_is_within_user_domain(monkeypatch, provider, expected):
    _patch_models(monkeypatch, [])
    result = resolve_effort_declaration("any-model", provider)
    assert result["toggle_style"] == expected
    assert result["toggle_style"] in TOGGLE_STYLES


# ── b. 行为等价（改造前 vs 改造后，逐条）──────────────────────────────────

_EQUIVALENCE_CASES = [
    # (model, provider, declared, 请求档位, 改造前, 改造后, 修复理由)
    ("agnes-2.0-flash", "agnes", [], "low", "low", "low", ""),
    ("agnes-2.0-flash", "agnes", [], "high", "high", "high", ""),
    ("agnes-2.0-flash", "agnes", [], "max", "", "", ""),
    ("agnes-image-2.5-flash", "agnes", [], "low", "low", "low", ""),
    ("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia", [], "medium", "medium", "medium", ""),
    ("nemotron-3-nano:30b", "custom", [], "low", "low", "low", ""),
    ("nemotron-3-super", "custom", [], "high", "high", "high", ""),
    ("nvidia/nemotron-3-super-120b-a12b", "nvidia", [], "max", "", "", ""),
    ("deepseek-ai/deepseek-v4-flash-0731", "nvidia", _FULL, "medium", "medium", "medium", ""),
    ("deepseek-ai/deepseek-v4-flash-0731", "nvidia", _FULL, "high", "high", "high", ""),
    ("deepseek-ai/deepseek-v4-flash-0731", "nvidia", _FULL, "max", "", "", ""),
    ("deepseek-chat", "deepseek", [], "low", "low", "low", ""),
    ("deepseek-chat", "deepseek", [], "max", "", "", ""),
    ("deepseek-reasoner", "deepseek", _FULL_MAX, "max", "max", "max", ""),
    ("deepseek-reasoner", "deepseek", _FULL_MAX, "high", "high", "high", ""),
    ("claude-3-7-sonnet-20250219", "anthropic", _FULL_MAX, "max", "high", "high", ""),
    ("claude-3-7-sonnet-20250219", "anthropic", _FULL_MAX, "low", "low", "low", ""),
    ("deepseek-ai/DeepSeek-R1", "siliconflow", _FULL_MAX, "max", "high", "high", ""),
    ("o3-mini", "openai", _FULL, "max", "", "", ""),
    ("o3-mini", "openai", _FULL, "high", "high", "high", ""),
    ("gpt-4o", "openai", [], "medium", "medium", "medium", ""),
    ("gpt-4o", "openai", [], "off", "", "", ""),
    ("gpt-4o", "openai", [], "ULTRA", "", "", ""),
    # 旧列表路径（3 个注入点今天仍走它）保持通用集，第二步切换声明层 dict 后再收紧
    ("mystery-model", "custom", [], "low", "low", "low", ""),
    # ↓ 唯一的行为变化：声明集里没有 high，就不许发 high（T-237 F5）
    (
        "agnes-2.5-flash",
        "agnes",
        _ONLY_MAX,
        "max",
        "high",
        "max",
        "只声明 max 的模型过去被硬编码降级成 high（声明集外的值）",
    ),
    ("agnes-2.5-flash", "agnes", _ONLY_MAX, "low", "", "", ""),
]


@pytest.mark.parametrize("model,provider,declared,requested,before,after,reason", _EQUIVALENCE_CASES)
def test_behavior_equivalence_table(model, provider, declared, requested, before, after, reason):
    assert _legacy_normalize(requested, provider, declared) == before  # 改造前基线可复现
    assert _normalize_reasoning_effort(requested, provider, declared, model_id=model) == after
    if reason:
        assert before != after, f"{model} 被标记为语义修复的用例必须真的发生变化"
    else:
        assert before == after, f"{model} 的档位映射不应发生变化"


def test_equivalent_for_all_configured_models(monkeypatch):
    """T-237 表A-1 的 7 条在库模型：逐条逐档位比对改造前后输出。"""
    _patch_models(monkeypatch, _CONFIG_MODELS)
    requests = ("low", "medium", "high", "max", "off", "", "ultra")
    compared = 0
    for entry in _CONFIG_MODELS:
        declared = list(entry.get("reasoningEfforts") or [])
        for requested in requests:
            before = _legacy_normalize(requested, entry["provider"], declared)
            after = _normalize_reasoning_effort(
                requested, entry["provider"], declared, model_id=entry["modelId"]
            )
            assert after == before, f"{entry['modelId']} 请求 {requested!r} 行为变了"
            compared += 1
    assert compared == len(_CONFIG_MODELS) * len(requests)


def test_equivalent_for_live_model_config():
    """真实配置里存在的模型同样逐条等价（配置为空时无从比对，不算失败）。"""
    for entry in llm_helper.load_model_config().get("models", []) or []:
        if not isinstance(entry, dict):
            continue
        declared = llm_helper.get_model_reasoning_efforts(entry)
        for requested in ("low", "medium", "high", "max", "off"):
            before = _legacy_normalize(requested, entry.get("provider", ""), declared)
            after = _normalize_reasoning_effort(
                requested, entry.get("provider", ""), declared, model_id=entry.get("modelId", "")
            )
            assert after == before


def test_anthropic_budget_unchanged_by_wire_mapping():
    assert _reasoning_thinking_budget(_normalize_reasoning_effort("max", "anthropic", _FULL_MAX)) == 16384
    assert _reasoning_thinking_budget(_normalize_reasoning_effort("low", "anthropic", [])) == 2048


# ── c. max 只在 supported 含 max 时出现 ──────────────────────────────────


def test_max_only_supported_model_keeps_max():
    """agnes-2.5-flash 只声明 max 必须发 max，不能落成声明集外的 high。"""
    assert _normalize_reasoning_effort("max", "agnes", _ONLY_MAX, model_id="agnes-2.5-flash") == "max"
    assert (
        _normalize_reasoning_effort("max", "agnes", {"supported": _ONLY_MAX, "source": "model"}) == "max"
    )


def test_max_refused_with_warning_when_not_declared():
    recorder = _LogRecorder()
    original = llm_helper.logger.warning
    llm_helper.logger.warning = recorder
    try:
        assert _normalize_reasoning_effort("max", "openai", _FULL, model_id="o3-mini") == ""
    finally:
        llm_helper.logger.warning = original
    assert len(recorder.calls) == 1
    message, args = recorder.calls[0]
    assert "档位不在可选集内" in message
    assert args == ("o3-mini", "openai", "max", ["low", "medium", "high"], "model")


def test_max_wire_target_is_data_not_provider_branch():
    """max 的 wire 去向来自声明层数据：deepseek 原样、其它路由降 high（仅当在集内）。"""
    assert decl.MAX_NATIVE_PROVIDERS == ("deepseek",)
    assert decl.map_effort_to_wire("max", _FULL_MAX, "deepseek") == "max"
    assert decl.map_effort_to_wire("max", _FULL_MAX, "nvidia") == "high"
    assert decl.map_effort_to_wire("max", _ONLY_MAX, "agnes") == "max"
    assert decl.map_effort_to_wire("max", ["low"], "agnes") == ""
    assert decl.map_effort_to_wire("medium", ["low", "medium"], "custom") == "medium"


# ── d. 非法档位：返回值不变（仍空串），但必须留日志 ──────────────────────


@pytest.mark.parametrize(
    "requested,declared,provider,expected_set",
    [
        ("ultra", _FULL, "agnes", _FULL),
        ("max", _FULL, "nvidia", _FULL),
        ("max", [], "openai", list(GENERIC_REASONING_EFFORTS)),
    ],
)
def test_illegal_effort_logs_warning_and_still_sends_nothing(requested, declared, provider, expected_set):
    recorder = _LogRecorder()
    original = llm_helper.logger.warning
    llm_helper.logger.warning = recorder
    try:
        assert _normalize_reasoning_effort(requested, provider, declared, model_id="m-1") == ""
    finally:
        llm_helper.logger.warning = original
    assert len(recorder.calls) == 1
    message, args = recorder.calls[0]
    assert "档位不在可选集内" in message
    assert args[0] == "m-1"
    assert args[1] == provider
    assert args[2] == requested
    assert args[3] == expected_set
    assert args[4] in ("model", "generic")


def test_legal_effort_does_not_log():
    recorder = _LogRecorder()
    original = llm_helper.logger.warning
    llm_helper.logger.warning = recorder
    try:
        assert _normalize_reasoning_effort("high", "nvidia", _FULL) == "high"
        assert _normalize_reasoning_effort("off", "nvidia", _FULL) == ""
        assert _normalize_reasoning_effort("", "nvidia", _FULL) == ""
    finally:
        llm_helper.logger.warning = original
    assert recorder.calls == []


# ── e. supported 为空 ⇒ 任何档位都不发，且调用方可识别 ────────────────────


@pytest.mark.parametrize("requested", ["low", "medium", "high", "max", "off", ""])
def test_model_without_tier_support_sends_nothing(monkeypatch, requested):
    _patch_models(monkeypatch, [{"id": "cfg-c", "modelId": "nemotron-3-super", "provider": "custom"}])
    declaration = resolve_effort_declaration("nemotron-3-super", "custom")
    assert declaration["source"] == "none"
    assert declaration["supported"] == []
    assert declaration_supports_efforts(declaration) is False
    assert _normalize_reasoning_effort(requested, "custom", declaration) == ""


def test_empty_supported_declaration_does_not_fall_back_to_generic():
    declaration = {"supported": [], "wire": {}, "source": "none"}
    for requested in GENERIC_REASONING_EFFORTS:
        assert _normalize_reasoning_effort(requested, "custom", declaration) == ""


def test_legacy_none_declaration_still_uses_generic_set():
    """旧列表路径（3 个注入点今天仍走它）未声明时保持通用集 —— 第二步再收紧。"""
    for requested in GENERIC_REASONING_EFFORTS:
        assert _normalize_reasoning_effort(requested, "custom", None) == requested
        assert _normalize_reasoning_effort(requested, "custom", []) == requested
