"""上下文窗口口径测试（T-214 起）：窗口只认模型自己声明的 contextWindow。

回归背景（2026-10-20）：面板一直显示 /128k，因为预算 API 与压缩器各自写死 128000。
2026-10-27（T-214）用户追问「窗口上限是不是当前模型自己的」后，口径再收一次：
  · 模型声明了 contextWindow ⇒ (窗口, "model:<id>")；
  · 没有任何模型声明 ⇒ (0, "unknown")，界面显示「未知」——不回落成 1M 冒充真实上限。
DEFAULT_CONTEXT_WINDOW=1M 只留给内部计算（压缩器四层阈值、Agent 迭代预算）兜底。
"""
from app.core import context_limits as cl
from app.core import context_compressor as cc


def _patch_models(monkeypatch, models, active_id=""):
    monkeypatch.setattr(
        "app.core.llm_helper.load_model_config",
        lambda: {"models": models, "activeModelId": active_id, "defaultModelId": ""},
    )
    monkeypatch.setattr("app.core.llm_helper.get_active_model_id", lambda: active_id)


def test_未知窗口返回_unknown_而不是_1M(monkeypatch):
    """T-214 反向验证靶子：把「未知就未知」改回「回落 1M」，这条立刻红。"""
    _patch_models(monkeypatch, [], "")
    window, source = cl.resolve_context_window()
    assert window == cl.UNKNOWN_CONTEXT_WINDOW == 0
    assert source == "unknown"
    # 兜底常量仍然存在，但只用于内部计算，不再是界面展示的窗口上限
    assert cl.DEFAULT_CONTEXT_WINDOW == 1_000_000


def test_模型声明的_contextWindow_优先(monkeypatch):
    _patch_models(
        monkeypatch,
        [{"id": "agnes-2.5-flash", "contextWindow": 1_000_000, "enabled": True}],
        active_id="agnes-2.5-flash",
    )
    window, source = cl.resolve_context_window()
    assert window == 1_000_000
    assert source == "model:agnes-2.5-flash"


def test_显式传入_model_id_覆盖_active(monkeypatch):
    _patch_models(
        monkeypatch,
        [
            {"id": "small", "contextWindow": 32_000},
            {"id": "big", "contextWindow": 1_000_000},
        ],
        active_id="small",
    )
    assert cl.resolve_context_window("big") == (1_000_000, "model:big")
    assert cl.resolve_context_window("small") == (32_000, "model:small")


def test_兼容_snake_case_与非法值(monkeypatch):
    _patch_models(
        monkeypatch,
        [
            {"id": "snake", "context_window": 200_000},
            {"id": "bad", "contextWindow": "not-a-number"},
            {"id": "zero", "contextWindow": 0},
        ],
        active_id="snake",
    )
    assert cl.resolve_context_window("snake") == (200_000, "model:snake")
    # 非法值不能把窗口搞成 0/负数，也不能编个 1M 出来：一律报「未知」
    assert cl.resolve_context_window("bad") == (0, "unknown")
    assert cl.resolve_context_window("zero") == (0, "unknown")


def test_未知_model_id_返回未知(monkeypatch):
    _patch_models(monkeypatch, [{"id": "known", "contextWindow": 500_000}], active_id="known")
    assert cl.resolve_context_window("does-not-exist") == (0, "unknown")


def test_预算等于窗口减预留(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m128", "contextWindow": 128_000}], active_id="m128")
    budget = cl.resolve_context_budget("m128")
    assert (budget.window, budget.reserved, budget.limit) == (128_000, 8_000, 120_000)
    assert budget.source == "model:m128"
    assert budget.known is True
    # 未知窗口：没有可用上限，也没有百分比
    unknown = cl.ContextWindowBudget(window=None, reserved=8_000, limit=None, source="unknown")
    assert unknown.known is False and unknown.percent(10_000) is None


def test_压缩器预算与内部兜底同源():
    """压缩器曾经写死 128000，导致 1M 窗口的模型在 ~96k 就被折叠。"""
    compressor = cc.FourLayerCompressor()
    assert compressor.max_tokens == cl.DEFAULT_CONTEXT_WINDOW
    # 显式传入仍然生效（不允许被默认值覆盖）
    assert cc.FourLayerCompressor(max_tokens=64_000).max_tokens == 64_000
