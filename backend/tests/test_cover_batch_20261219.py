"""封面整批 2026-12-19 后端验收：提示词排版对齐 + 记录清空守卫 + 恢复字段。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.cover import (  # noqa: E402
    CoverGenerateRequest,
    CoverRecordCreate,
    GenerateV2Request,
    _apply_prompt_layout,
    _aspect_label,
    clear_cover_records,
)


def test_bottom_title_jinjiang_prompt():
    prompt = _apply_prompt_layout(
        "a swordsman, clean darkened negative space at top 30% for book title",
        width=500, height=700, title_position="bottom",
        target_platforms=["jinjiang"],
    )
    assert "bottom 30%" in prompt
    assert "top 30%" not in prompt
    assert "vertical 5:7" in prompt
    assert "Jinjiang" in prompt


def test_aspect_labels():
    assert _aspect_label(600, 800) == "3:4"
    assert _aspect_label(500, 700) == "5:7"
    assert _aspect_label(188, 270) == "188:270"


def test_vertical_negative_space_right():
    prompt = _apply_prompt_layout(
        "ancient palace", width=500, height=700,
        title_position="top", vertical=True,
    )
    assert "right 28%" in prompt


def test_request_models_carry_layout():
    v1 = CoverGenerateRequest(
        engine="text2img", title_position="bottom",
        vertical_title=True, target_platforms=["jinjiang"],
    )
    assert v1.title_position == "bottom"
    assert v1.target_platforms == ["jinjiang"]
    fields = GenerateV2Request.model_fields
    assert "title_position" in fields and "target_platforms" in fields


def test_record_create_layout_fields():
    rec = CoverRecordCreate(
        image_url="x", text_baked=True, title_position="bottom",
        target_platforms="jinjiang,feilu", subtitle_text="小字", seal_text="精品",
    )
    assert rec.text_baked is True
    assert rec.target_platforms == "jinjiang,feilu"


def test_clear_without_novel_refused():
    result = asyncio.run(clear_cover_records())
    assert result["code"] == 1
    assert "novel_id" in result["message"]
