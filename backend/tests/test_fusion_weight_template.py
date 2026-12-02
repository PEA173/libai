"""融合配方契约：模板 + 作者逐条拍板的决策进入 prompt；书级权重已弃用。

T-066 变更（用户裁定）：百书熔炉不再"设各书占比"——占比字段只在读旧版本时兼容，
生成提示词里不再出现任何"权重/占比"，改由 decisions（逐条拍板）作为硬约束。
"""
from __future__ import annotations

from app.models.fusion import FusionBook, FusionDecision, FusionRecipe
from app.services.fusion_workspace_service import (
    _build_assets_prompt_text,
    decisions_prompt_text,
)


def test_recipe_defaults_and_decisions():
    r = FusionRecipe()
    assert r.template == "double_deep"
    assert r.books == []
    assert r.decisions == []

    r2 = FusionRecipe(
        template="triple_puzzle",
        decisions=[FusionDecision(topic="金手指", chosen="灵石即寿命")],
    )
    assert r2.template == "triple_puzzle"
    assert r2.decisions[0].topic == "金手指"


def test_prompt_groups_by_book_without_weight():
    assets = [
        {"source_work_title": "A", "asset_type": "worldview", "title": "规则", "content": "A 的世界规则"},
        {"source_work_title": "B", "asset_type": "character", "title": "人设", "content": "B 的人设"},
    ]
    text = _build_assets_prompt_text(assets)
    assert "《A》：" in text and "《B》：" in text
    assert "A 的世界规则" in text and "B 的人设" in text
    assert "权重" not in text and "%" not in text


def test_legacy_books_weight_readable_but_not_used_in_prompt():
    """旧版本带 books/weight 的快照仍可读（不破坏历史版本），但不再进 prompt。"""
    legacy = FusionRecipe(books=[FusionBook(title="A", weight=0.6), FusionBook(title="B", weight=0.4)])
    assert [b.weight for b in legacy.books] == [0.6, 0.4]

    assets = [{"source_work_title": "A", "asset_type": "worldview", "title": "规则", "content": "内容"}]
    text = _build_assets_prompt_text(assets)
    assert "60%" not in text and "书级权重" not in text


def test_decisions_prompt_text_separates_adopted_and_rejected():
    text = decisions_prompt_text([
        {"topic": "金手指", "verdict": "adopt", "chosen": "灵石即寿命"},
        {"topic": "升级曲线", "verdict": "reject", "rationale": "两套并行会过快"},
    ])
    assert "必须照此写" in text and "灵石即寿命" in text
    assert "禁止使用" in text and "两套并行会过快" in text
