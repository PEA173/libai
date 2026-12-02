"""第三道门不能只说"这里烂"，要能答"那我怎么写"——改写方向必须随检测结果一起给。

来源：提示词侧的 13 条禁句清单被 A/B 否掉（不进模型），但它对**人**仍然有用：
`cliche_sentence` 的 metrics.by_pattern 已经知道扣在哪一类套话上，
过去只把类名拼进 headline，作者看到的是"掌控…命运 ×2"却不知道换成什么。
"""
import io
import sys

import pytest

sys.path.insert(0, "..")

from app.api.incubate import ProseCheckRequest, prose_check
from app.services.guards.human_texture_quality import CLICHE_PATTERNS

TEXT = (
    "他终于掌控了这个小区的命运，成为规则的制定者。"
    "林默淡淡一笑，跪求他的人络绎不绝，这背后是人性的崩塌与博弈。"
    "他要付出巨大的代价，才能确立新的秩序，一切都做到了极致的高效。"
) * 4


@pytest.mark.asyncio
async def test_prose_check_returns_fix_hints_for_hit_labels():
    res = await prose_check(ProseCheckRequest(text=TEXT))
    data = res["data"]
    hints = data.get("fix_hints")
    assert isinstance(hints, dict) and hints, "没返回改写方向"
    cliché = next(c for c in data["cards"] if c["key"] == "cliche_sentence")
    hit_labels = set(cliché["metrics"].get("by_pattern") or {})
    assert hit_labels, "这段文本本应命中套话"
    for label in hit_labels:
        assert label in hints, f"扣了「{label}」却没给改写方向"
        assert "→" in hints[label] or len(hints[label]) >= 8


@pytest.mark.asyncio
async def test_every_guard_label_has_a_human_hint():
    """清单必须与守卫判据一一对应：新加判据却忘了写"怎么改"，这里就会红"""
    from app.services.guards.human_texture_quality import CLICHE_FIX_HINTS

    for _pattern, label in CLICHE_PATTERNS:
        assert label in CLICHE_FIX_HINTS, f"「{label}」缺改写方向"
        assert CLICHE_FIX_HINTS[label].strip()


@pytest.mark.asyncio
async def test_hints_stay_short_enough_to_render():
    res = await prose_check(ProseCheckRequest(text=TEXT))
    for label, hint in (res["data"].get("fix_hints") or {}).items():
        assert len(hint) <= 60, f"{label} 的改写方向太长，面板放不下：{len(hint)}"
