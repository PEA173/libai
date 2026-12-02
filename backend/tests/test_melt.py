"""熔书库纯函数单测（2026-10-22 独立域）

覆盖：分段切书（段落边界/上限）、AI 输出 JSON 提取容错、卡片归一化（类型校验/标签截断/稀有度兜底）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.melt import (  # noqa: E402
    CARD_TYPES,
    RARITIES,
    _extract_json,
    _normalize_card,
    chunk_text,
)


def test_chunk_text_prefers_paragraph_boundary():
    para = "第一段内容。" * 400  # ~2400 字
    text = f"{para}\n\n{para}\n\n{para}"
    chunks = chunk_text(text, size=3000, max_chunks=10)
    assert len(chunks) == 3
    # 优先在 \n\n 处断开，而不是把一段话劈成两半
    for c in chunks:
        assert c.endswith("。")
        assert len(c) <= 3000


def test_chunk_text_respects_max_chunks_and_hard_cut():
    text = "字" * 12000  # 无段落边界 → 硬切
    chunks = chunk_text(text, size=5000, max_chunks=2)
    assert len(chunks) == 2
    assert all(len(c) == 5000 for c in chunks)


def test_chunk_text_empty():
    assert chunk_text("", 100, 5) == []
    assert chunk_text("   \n\n  ", 100, 5) == []


def test_extract_json_tolerates_fence_and_prose():
    payload = '```json\n[{"type":"plot","title":"阶段一：越狱"}]\n```'
    assert _extract_json(f"好的，结果如下：\n{payload}\n请查收。") == [
        {"type": "plot", "title": "阶段一：越狱"}
    ]
    assert _extract_json('{"a": 1}') == {"a": 1}
    assert _extract_json("没有 JSON") is None


def test_extract_json_object_with_nested_array():
    """回归：熔合返回的对象含 tags 数组时，不能把数组当结果（旧实现先找 '[' 的 bug）。"""
    raw = '{"type": "plot", "title": "熔合卡", "content": "x", "tags": ["越狱", "双线"], "rarity": "epic"}'
    parsed = _extract_json(raw)
    assert isinstance(parsed, dict)
    assert parsed["tags"] == ["越狱", "双线"]
    # 前后有废话 + 围栏也要取到对象
    wrapped = f"结果如下：\n```json\n{raw}\n```\n以上。"
    assert _extract_json(wrapped)["title"] == "熔合卡"


def test_normalize_card_validates_and_clamps():
    good = _normalize_card(
        {
            "type": "plot",
            "title": "阶段一：越狱",
            "content": "起因-发展-高潮-结果",
            "tags": ["越狱", "反转", "群像", "多余1", "多余2"],
            "rarity": "legendary",
            "appendTo": "阶段一：越狱",
        },
        "我不是戏神",
    )
    assert good is not None
    assert good["type"] == "plot"
    assert good["tags"] == ["越狱", "反转", "群像"]  # 最多 3 个
    assert good["rarity"] == "legendary"
    assert good["append_to"] == "阶段一：越狱"
    assert good["source_title"] == "我不是戏神"

    # 非法类型 / 缺标题 / 缺正文 → 丢弃
    assert _normalize_card({"type": "bogus", "title": "x", "content": "y"}, "") is None
    assert _normalize_card({"type": "plot", "title": "", "content": "y"}, "") is None
    assert _normalize_card({"type": "plot", "title": "x", "content": ""}, "") is None

    # 稀有度兜底 common
    card = _normalize_card({"type": "setting", "title": "t", "content": "c", "rarity": "mythic"}, "")
    assert card is not None and card["rarity"] == "common"


def test_card_type_and_rarity_vocab():
    assert set(RARITIES) == {"legendary", "epic", "fine", "common"}
    assert "plot" in CARD_TYPES and "opening" in CARD_TYPES and len(CARD_TYPES) == 7
