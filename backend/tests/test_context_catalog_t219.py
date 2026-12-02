"""T-219 闸门：上下文窗口四级兜底（声明 → models.dev 目录 → 内置目录 → 未知）。

背景：T-214 把「假装 1M」改成「认不到就显示未知」后，本机 7 个模型全都没写
contextWindow，于是界面满屏「未知」，等于数字没了。收法不是回去编数字，而是先查
「这个模型自己声明的」「models.dev 有的」「内置目录里真有的」，三级都查不到才说未知。

本文件钉住的十条：
  a. 模型声明 128k ⇒ (128000, "model:<id>")
  b. 未声明但 models.dev 有 ⇒ 目录值 + "catalog:models.dev"
  c. 前两级没有但内置目录有（agnes-2.5-flash）⇒ 512000 + "catalog:builtin"
  d. 都没有 ⇒ (0, "unknown")（界面显示未知，不编数字）
  e. 前后端一致性：内置目录里所有带 contextWindow 的模型，后端解析值 = 前端值
  f. 声明入口写回 model_config.json 后立刻生效（无需重启）；非法值（0/负数/字符串/越界）被拒
  g. 声明优先于目录（两级目录都给出不同数字时，仍以声明为准）
  h. 来源标记逐字正确（model:<id> / catalog:models.dev / catalog:builtin / unknown）
  i. 预算 API 把这些来源原样透出（界面才能标出「这个数字哪来的」）
  j. import app.main ⇒ IMPORT_OK
"""
import json
import re
from pathlib import Path

import pytest

from app.core import context_limits as cl
from app.services import model_context_catalog as catalog

FRONTEND_PRESETS = (
    Path(__file__).resolve().parents[2] / "ui-frontend" / "src" / "data" / "providerPresets.ts"
)


def _patch_models(monkeypatch, models, active_id="", reserved=8000):
    config = {
        "models": models,
        "activeModelId": active_id,
        "defaultModelId": "",
        "fallbackConfig": {"reserved_tokens": reserved},
    }
    monkeypatch.setattr("app.core.llm_helper.load_model_config", lambda: config)
    monkeypatch.setattr("app.core.llm_helper.get_active_model_id", lambda: active_id)
    return config


def _patch_models_dev(monkeypatch, table):
    """把 models.dev 的内存目录换成测试快照（不联网）。"""
    from app.api import ai as ai_module

    monkeypatch.setattr(
        ai_module, "_context_catalog_cache", {"data": table, "ts": 1.0}, raising=False
    )


@pytest.fixture(autouse=True)
def _empty_models_dev(monkeypatch):
    """默认没有 models.dev 目录：单条用例不显式喂目录时，第二级必须是「没有」。"""
    _patch_models_dev(monkeypatch, None)


# ---------------------------------------------------------------- a / b / c / d


def test_a_模型声明_128k(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m128", "contextWindow": 128_000, "enabled": True}], "m128")
    assert cl.resolve_context_window("m128") == (128_000, "model:m128")


def test_b_未声明但_models_dev_有(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m-dev", "provider": "openai", "model": "gpt-4o-x"}], "m-dev")
    _patch_models_dev(monkeypatch, {"openai": {"gpt-4o-x": {"context": 200_000, "output": None}}})
    assert cl.resolve_context_window("m-dev") == (200_000, "catalog:models.dev")


def test_c_内置目录兜底_agnes_2_5_flash(monkeypatch):
    _patch_models(
        monkeypatch,
        [{"id": "m-agnes", "provider": "agnes", "name": "agnes-2.5-flash"}],
        "m-agnes",
    )
    assert cl.resolve_context_window("m-agnes") == (512_000, "catalog:builtin")


def test_d_四级都查不到_就是未知(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m-none", "provider": "custom", "name": "网文-私有大模型-v9"}], "m-none")
    assert cl.resolve_context_window("m-none") == (0, "unknown")
    # 预算口径同样落成「未知」：没有上限数字，也没有百分比
    budget = cl.resolve_context_budget("m-none")
    assert budget.known is False and budget.percent(1_000) is None


# ---------------------------------------------------------------- e 一致性


def _parse_frontend_presets():
    """从前端 providerPresets.ts 的 MODEL_PRESETS 里读出 (provider, id, contextWindow)。"""
    src = FRONTEND_PRESETS.read_text(encoding="utf-8")
    start = src.index("export const MODEL_PRESETS")
    body = src[start : src.index("\n};", start)]
    provider = None
    rows = []
    for line in body.split("\n"):
        m = re.match(r"^  '?([A-Za-z0-9_.\-]+)'?: \[\s*$", line)
        if m:
            provider = m.group(1)
            continue
        if provider is None:
            continue
        mid = re.search(r"id: '([^']+)'", line)
        window = re.search(r"contextWindow: (\d+)", line)
        if mid and window:
            rows.append((provider, mid.group(1), int(window.group(1))))
    return rows


def test_e_前后端内置目录逐条同值(monkeypatch):
    """前端有真值的模型，后端必须查到同一个数（否则界面和预算条会各说各话）。"""
    rows = _parse_frontend_presets()
    assert len(rows) >= 60, f"前端目录解析失败（只读到 {len(rows)} 条）"
    _patch_models(monkeypatch, [], "")

    mismatched = []
    for provider, model_id, window in rows:
        backend_window, source = cl.resolve_context_window(model_id, provider)
        if (backend_window, source) != (window, "catalog:builtin"):
            mismatched.append((provider, model_id, window, backend_window, source))
    assert mismatched == [], f"前后端内置目录不一致（前 {len(mismatched)} 条）：{mismatched[:5]}"


def test_e2_后端内置表与前端条数一致():
    """后端的表由前端文件生成：条数与 provider 集合都要对得上（防漏抄/多抄）。"""
    rows = _parse_frontend_presets()
    expected = {}
    for provider, model_id, window in rows:
        expected.setdefault(provider, {})[model_id] = window
    assert catalog.BUILTIN_CONTEXT_WINDOWS == expected


# ---------------------------------------------------------------- f 声明入口


def test_f_声明写回后立刻生效(monkeypatch):
    """写回 model_config.json 的 contextWindow 立即参与解析（没有进程内缓存，无需重启）。"""
    from app.core import llm_helper

    config = llm_helper.load_model_config()
    assert config.get("models"), "测试配置里应当有模型（conftest 复制的是真实配置）"
    target = config["models"][0]
    target["contextWindow"] = 128_000
    llm_helper.save_model_config(config)

    on_disk = json.loads(Path(llm_helper.model_config_file()).read_text(encoding="utf-8"))
    saved = next(m for m in on_disk["models"] if m["id"] == target["id"])
    assert saved["contextWindow"] == 128_000

    assert cl.resolve_context_window(target["id"]) == (128_000, f"model:{target['id']}")


@pytest.mark.parametrize("bad", [0, -1, 999, 10_000_001, "not-a-number", 12.5, "0"])
def test_f2_非法声明被拒_不写进解析(monkeypatch, bad):
    """0 / 负数 / 字符串 / 低于 1k / 高于 10M 都不算声明：既不生效，也不能变成 0 或负数。"""
    _patch_models(monkeypatch, [{"id": "m-bad", "provider": "custom", "name": "私有大模型", "contextWindow": bad}], "m-bad")
    assert cl.resolve_context_window("m-bad") == (0, "unknown")


def test_f3_声明区间边界可用(monkeypatch):
    _patch_models(
        monkeypatch,
        [
            {"id": "low", "contextWindow": cl.MIN_DECLARED_CONTEXT_WINDOW},
            {"id": "high", "contextWindow": cl.MAX_DECLARED_CONTEXT_WINDOW},
        ],
        "low",
    )
    assert cl.resolve_context_window("low") == (1_000, "model:low")
    assert cl.resolve_context_window("high") == (10_000_000, "model:high")


# ---------------------------------------------------------------- g / h 优先级与来源


def test_g_声明优先于目录(monkeypatch):
    """反向验证靶子：把顺序改成「目录优先于声明」，这条立刻红。"""
    _patch_models(
        monkeypatch,
        [{"id": "m-order", "provider": "agnes", "name": "agnes-2.5-flash", "contextWindow": 64_000}],
        "m-order",
    )
    # 两级目录都给一个**不同**的数字：只要结果是 64000，就证明声明在前
    _patch_models_dev(monkeypatch, {"agnes": {"agnes-2.5-flash": {"context": 999_999, "output": None}}})
    assert cl.resolve_context_window("m-order") == (64_000, "model:m-order")


def test_g2_目录优先于内置(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m-cat", "provider": "agnes", "name": "agnes-2.5-flash"}], "m-cat")
    _patch_models_dev(monkeypatch, {"agnes": {"agnes-2.5-flash": {"context": 999_999, "output": None}}})
    assert cl.resolve_context_window("m-cat") == (999_999, "catalog:models.dev")


def test_h_来源标记逐字正确(monkeypatch):
    assert catalog.MODELS_DEV_SOURCE == "models.dev"
    assert catalog.BUILTIN_SOURCE == "builtin"
    _patch_models(
        monkeypatch,
        [
            {"id": "declared", "provider": "nvidia", "name": "nvidia/nemotron-3-super-120b-a12b", "contextWindow": 32_000},
            {"id": "builtin", "provider": "nvidia", "name": "nvidia/nemotron-3-super-120b-a12b"},
        ],
        "declared",
    )
    assert cl.resolve_context_window("declared")[1] == "model:declared"
    assert cl.resolve_context_window("builtin")[1] == "catalog:builtin"


# ---------------------------------------------------------------- i 预算 API


@pytest.mark.asyncio
async def test_i_预算接口原样透出来源(monkeypatch):
    from app.api import context_budget as cb

    _patch_models(
        monkeypatch,
        [{"id": "m-api", "provider": "nvidia", "name": "nvidia/nemotron-3-super-120b-a12b", "enabled": True}],
        "m-api",
    )
    res = await cb.get_context_budget(novel_id=None, chapter_id=None, model_id="m-api")
    data = res["data"]
    assert data["window"] == 131_072
    assert data["limit_source"] == "catalog:builtin"
    assert data["window_known"] is True
    assert data["context_limit"] == 131_072 - 8_000
    assert data["usage_pct"] == 0


@pytest.mark.asyncio
async def test_i2_预算接口_显式_provider_也走目录(monkeypatch):
    from app.api import context_budget as cb

    _patch_models(monkeypatch, [{"id": "m-raw"}], "")
    res = await cb.get_context_budget(novel_id=None, chapter_id=None, model_id="agnes-2.5-flash", provider="agnes")
    data = res["data"]
    assert (data["window"], data["limit_source"]) == (512_000, "catalog:builtin")


def test_j_import_app_main():
    import app.main  # noqa: F401  IMPORT_OK：目录层改动不破坏应用装配
    assert app.main.app is not None
