"""T-214 闸门：上限跟着**当前模型**的真实窗口走；窗口未知就显示「未知」，不许假装 1M。

用户原话：「上下文 0% (2k/1M)，这个上下文是窗口的上下文吗？会影响当前选择的模型的自身的
上下文么？如不会那我认为应该可以增大到无限，你认为呢？」

结论落成口径：
  · 上限 = 模型自己声明的 contextWindow − 输出预留(reserved)；
  · 模型没声明窗口 ⇒ limit_source="unknown"，窗口/上限/剩余/百分比一律 None（界面显示未知）；
  · 超长材料的正解是分块/摘要，不是「无限」——超上限时剩余夹到 0，不出现负剩余。
"""
import pytest

from app.core import context_limits as cl
from app.api import context_budget as cb


def _patch_models(monkeypatch, models, active_id="", reserved=8000):
    """把「模型配置」换成测试数据（contextWindow 只从模型声明里来）。"""
    config = {
        "models": models,
        "activeModelId": active_id,
        "defaultModelId": "",
        "fallbackConfig": {"reserved_tokens": reserved},
    }
    monkeypatch.setattr("app.core.llm_helper.load_model_config", lambda: config)
    monkeypatch.setattr("app.core.llm_helper.get_active_model_id", lambda: active_id)


class _FakeAssemblyResult:
    total_tokens = 500_000
    sections: list = []
    truncated = False


class _FakeAssembly:
    async def assemble(self, _req):  # noqa: D401 - 只服务「超上限」这一条
        return _FakeAssemblyResult()


@pytest.mark.asyncio
async def test_a_已知窗口_128k_预留_8k_上限是_120k(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m128", "contextWindow": 128_000, "enabled": True}], active_id="m128")

    res = await cb.get_context_budget(novel_id=None, chapter_id=None, model_id="m128")
    data = res["data"]

    assert data["window"] == 128_000                    # 模型自己声明的窗口
    assert data["reserved"] == 8_000                    # 输出预留
    assert data["context_limit"] == 120_000             # 上限 = 128k − 8k
    assert data["limit_source"] == "model:m128"         # 数字来源可追溯
    assert data["window_known"] is True


@pytest.mark.asyncio
async def test_b_未知窗口_不许假装_1M(monkeypatch):
    """模型没声明 contextWindow ⇒ 一条具体上限数字都不许出现（旧实现回落 100 万）。"""
    _patch_models(monkeypatch, [{"id": "nowin", "enabled": True}], active_id="nowin")

    res = await cb.get_context_budget(novel_id=None, chapter_id=None, model_id="nowin")
    data = res["data"]

    assert data["limit_source"] == "unknown"
    assert data["window_known"] is False
    assert data["window"] is None
    assert data["context_limit"] is None
    assert data["remaining"] is None
    assert data["usage_pct"] is None
    assert data["compression_status"] == "unknown"
    # 反向验证靶子：兜底 1M 不许从任何字段漏出来
    assert 1_000_000 not in (data["window"], data["context_limit"], data["remaining"])
    assert data["reserved"] == 8_000  # 预留本身仍是配置事实，但不会被当成上限展示


def test_c_百分比按已用除上限算_数值可复算(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m128", "contextWindow": 128_000}], active_id="m128")

    budget = cl.resolve_context_budget("m128")
    assert (budget.window, budget.reserved, budget.limit) == (128_000, 8_000, 120_000)
    # 6 万 / 12 万 = 50%，逐位可复算
    assert budget.percent(60_000) == 50
    assert budget.percent(60_000) == round(60_000 / 120_000 * 100)
    assert budget.percent(120_000) == 100
    assert budget.percent(240_000) == 100          # 超上限封顶，不出现 >100%
    assert cl.usage_percent(3_000, 120_000) == 3   # 2.5% 四舍五入到 3
    assert cl.usage_percent(60_000, None) is None  # 上限未知 ⇒ 没有百分比


@pytest.mark.asyncio
async def test_d_估算超上限_剩余夹到_0_不出现负数(monkeypatch):
    _patch_models(monkeypatch, [{"id": "m128", "contextWindow": 128_000}], active_id="m128")
    monkeypatch.setattr(
        "app.services.context_assembly_service.context_assembly_service", _FakeAssembly()
    )

    res = await cb.get_context_budget(novel_id=1, chapter_id=None, model_id="m128")
    data = res["data"]

    assert data["used"] == 500_000          # 估算远超 120k 上限
    assert data["over_limit"] is True
    assert data["remaining"] == 0           # 夹到 0，绝不出现负剩余
    assert data["usage_pct"] == 100


def test_e_换模型窗口不同_上限跟着变(monkeypatch):
    _patch_models(
        monkeypatch,
        [{"id": "a", "contextWindow": 128_000}, {"id": "b", "contextWindow": 200_000}],
        active_id="a",
    )
    assert cl.resolve_context_budget("a").limit == 120_000
    assert cl.resolve_context_budget("b").limit == 192_000
    # 没传 model_id 时用 Active 模型（换模型后无需任何刷新动作）
    assert cl.resolve_context_budget().window == 128_000


def test_e2_预留可覆盖且不会把上限算成负数(monkeypatch):
    _patch_models(monkeypatch, [{"id": "tiny", "contextWindow": 8_000}], active_id="tiny", reserved=8_000)
    assert cl.resolve_context_budget("tiny").limit == 0
    assert cl.resolve_context_budget("tiny").percent(1_000) is None  # 上限为 0 时没有百分比


def test_h_import_app_main():
    import app.main  # noqa: F401  IMPORT_OK：口径改动不破坏应用装配
    assert app.main.app is not None
