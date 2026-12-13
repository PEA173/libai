"""技能显示名必须中文（展示层派生，不破坏 id）。"""
from __future__ import annotations

from pathlib import Path

from app.api.skill_api import _has_cjk, _parse_skill_frontmatter, _zh_display_name

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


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


def test_twelve_product_skills_no_longer_fall_back_to_description_prefix():
    """补齐 display_name 后，页面不应再从 description 首句截 16 字当名字。"""
    expected = {
        "character_advisor": "角色人设审视",
        "continuation_master": "续写衔接",
        "dialogue_generator": "对白生成",
        "douyin-open-cli": "抖音开放平台助手",
        "method_card_1": "方法论卡片",
        "method_cognition_cycle": "认知循环法",
        "method_contradiction_mapping": "矛盾映射法",
        "method_social_stratigraphy": "社会分层法",
        "method_stakeholder_profiling": "利益相关者画像",
        "plot_analyst": "剧情剖析",
        "polishing_expert": "精修润色",
        "world_architect": "世界观架构",
    }
    for skill_id, wanted in expected.items():
        path = SKILLS_DIR / skill_id / "SKILL.md"
        if not path.exists():
            continue  # 非仓库环境不强制
        meta = _parse_skill_frontmatter(path.read_text(encoding="utf-8"))
        assert meta.get("display_name") == wanted, f"{skill_id} 缺中文显示名"
        assert _zh_display_name(meta, skill_id) == wanted
