"""封面风格预设 / 风格强度 / 负向约束。"""
from __future__ import annotations

from app.api.cover import (
    CoverConcept,
    ConceptType,
    STYLE_PRESETS,
    _build_v2_negative,
    _build_v2_prompt,
)


def _concept() -> CoverConcept:
    return CoverConcept(
        concept_id="c1",
        concept_type=ConceptType.CHARACTER,
        title="测试概念",
        visual_story="A lone cultivator stands before a mountain gate",
        subject="a young cultivator",
        character="white robes, long black hair",
        environment="mountain gate at dawn",
        action="drawing a sword",
        composition="centered",
        camera="medium shot",
        focal_point="the sword",
        color_palette=["#0b1f33", "#c9a227"],
        lighting="rim light",
        mood="epic",
    )


def test_all_presets_have_required_fields():
    assert len(STYLE_PRESETS) >= 6
    for key, preset in STYLE_PRESETS.items():
        assert preset["label"] and preset["description"]
        assert preset["prompt"] and preset["negative"]
        assert len(preset["palette"]) >= 2, key


def test_prompt_injects_preset_and_strength_controls_length():
    concept = _concept()
    low = _build_v2_prompt(concept, style_preset="cinematic_realism", style_strength=0.2)
    high = _build_v2_prompt(concept, style_preset="cinematic_realism", style_strength=1.0)
    assert "art style:" in low and "cinematic" in low
    assert "art style:" in high and "cinematic" in high
    assert len(high) > len(low)


def test_negative_includes_preset_constraints_at_half_strength():
    concept = _concept()
    weak = _build_v2_negative(concept, style_preset="cinematic_realism", style_strength=0.3)
    strong = _build_v2_negative(concept, style_preset="cinematic_realism", style_strength=0.8)
    assert "anime" not in weak
    assert "anime" in strong


def test_unknown_preset_is_ignored():
    concept = _concept()
    prompt = _build_v2_prompt(concept, style_preset="not-exist", style_strength=0.8)
    assert "art style:" not in prompt
