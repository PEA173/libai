"""技能显示名必须中文（展示层派生，不破坏 id）。"""
from __future__ import annotations

from app.api.skill_api import _has_cjk, _zh_display_name


def test_english_name_derives_chinese_from_description():
    name = _zh_display_name(
        {"name": "character_advisor", "description": "角色人设一致性审视与动机弧光建模，杜绝人设崩坏"},
        "character_advisor",
    )
    assert _has_cjk(name)
    assert "character_advisor" not in name


def test_existing_chinese_name_is_preserved():
    name = _zh_display_name({"display_name": "今日创作风向标", "name": "trend_wind_vane"}, "trend_wind_vane")
    assert name == "今日创作风向标"


def test_empty_meta_still_returns_chinese():
    assert _has_cjk(_zh_display_name({}, "some_english_skill"))
