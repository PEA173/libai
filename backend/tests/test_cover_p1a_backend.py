"""封面创作 P1-A（提示词单一真源 + V2 本地负向 + 38 预设安全区 + 标题区亮度检测 + 记录参数持久化）定向单测。"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.data.cover_platform_presets import PLATFORM_STYLE_PRESETS


def _make_png(w: int, h: int, color: tuple[int, int, int]) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_checkerboard_png(w: int, h: int) -> bytes:
    img = Image.new("RGB", (w, h), (10, 10, 10))
    px = img.load()
    for y in range(h):
        for x in range(w):
            if ((x // 4) + (y // 4)) % 2 == 0:
                px[x, y] = (245, 245, 245)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_cover_prompt_designer_skill_is_structured_single_source():
    skill_path = Path(__file__).resolve().parents[2] / "skills" / "cover_prompt_designer" / "SKILL.md"
    text = skill_path.read_text(encoding="utf-8")
    assert "30%" in text
    assert "centered-lower" in text
    assert "no text" in text
    assert "no watermark" in text


def test_all_ai_platform_presets_have_safe_zone_and_no_text():
    from app.data.cover_platform_presets import PLATFORM_GROUPS

    assert len(PLATFORM_STYLE_PRESETS) == 40
    # P1-3：飞卢画布 5:7（500×700）
    assert PLATFORM_GROUPS["feilu"]["canvas"]["aspect_ratio"] == "5:7"
    assert PLATFORM_GROUPS["feilu"]["canvas"]["width"] == 500
    assert PLATFORM_GROUPS["feilu"]["canvas"]["height"] == 700

    # P1-4：番茄含竖排档与白底手绘涂鸦档
    fanqie_presets = [p for p in PLATFORM_STYLE_PRESETS.values() if p["platform_id"] == "fanqie"]
    assert any(p["typography"]["layout"] == "vertical_right" for p in fanqie_presets)
    assert any(p["background"]["style_type"] == "white_doodle" for p in fanqie_presets)

    ai_presets = [p for p in PLATFORM_STYLE_PRESETS.values() if p["platform_spec"]["allow_ai"]]
    assert len(ai_presets) == 34
    for p in ai_presets:
        low_p = p["prompt"].lower()
        low_n = p["negative"].lower()
        assert ("negative space" in low_p or "clean space" in low_p or "title zone" in low_p), f"{p['id']} 缺少安全留白区"
        layout = p["typography"]["layout"]
        if layout == "bottom_center":
            assert "center-upper" in low_p or "upper half" in low_p, f"{p['id']} 底部标题应为主体居中偏上"
            assert "subject blocking bottom title area" in low_n
        elif layout in ("vertical_right", "vertical_center"):
            assert "right" in low_p
            assert "subject blocking right title area" in low_n
        else:
            assert ("center-lower" in low_p or "centered-lower" in low_p or "lower half" in low_p), f"{p['id']} 缺少主体居中偏下约束"
            assert "subject blocking top title area" in low_n
        assert "no text" in low_p, f"{p['id']} 缺少 no text 约束"
        assert "no watermark" in low_p, f"{p['id']} 缺少 no watermark 约束"
        assert "watermark" in low_n and "book title" in low_n, f"{p['id']} 负向缺少禁止文字/水印约束"
        if p["platform_id"] == "yanyan":
            assert "bottom 22%" in low_p, f"{p['id']} 盐言缺少底部 22% 留白"


def test_cover_prompt_service_template_includes_safe_zone_and_centered_lower():
    from app.services.cover_prompt_service import generate_cover_prompt

    res = generate_cover_prompt({"title": "九霄剑途", "category": "玄幻", "description": "少年持剑破苍穹"})
    low_p = res["prompt"].lower()
    low_n = res["negative_prompt"].lower()
    assert "top 30%" in low_p and "negative space" in low_p
    assert "centered-lower" in low_p
    assert "no text" in low_p and "no watermark" in low_p
    assert "subject blocking top title area" in low_n


def test_video_gen_removed_from_local_model_recommendations():
    from app.services import model_recommend_engine as mre

    all_models = mre.WRITING_ZONE + mre.LEARNING_ZONE
    for m in all_models:
        uc_keys = [u["key"] for u in m.get("use_cases", [])]
        assert "video_gen" not in uc_keys
        assert "wan2.2" not in m["name"].lower()


def test_title_zone_legibility_check():
    dark_res = cover_mod._check_cover_title_zone_legibility(_make_png(300, 400, (30, 35, 45)))
    assert dark_res is not None
    assert dark_res["legibility"] == "good"
    assert dark_res["suggest_scrim"] is False

    bright_res = cover_mod._check_cover_title_zone_legibility(_make_png(300, 400, (230, 235, 240)))
    assert bright_res is not None
    assert bright_res["legibility"] == "bright"
    assert bright_res["suggest_scrim"] is True

    busy_res = cover_mod._check_cover_title_zone_legibility(_make_checkerboard_png(300, 400))
    assert busy_res is not None
    assert busy_res["legibility"] == "busy"
    assert busy_res["suggest_scrim"] is True


@pytest.mark.asyncio
async def test_v2_sd_server_sends_negative_and_returns_title_zone_check(monkeypatch):
    model_sd = {
        "id": "local-sd-server",
        "name": "本地 sd-server",
        "provider": "sd_server",
        "modelId": "flux-2-klein-4b-Q4_K_M.gguf",
    }
    assert cover_mod._v2_sends_negative(model_sd) is True

    captured = {}

    class _FakeSDRuntime:
        async def generate_image(self, prompt, *, negative_prompt="", width=600, height=800, seed=None, **kw):
            captured["prompt"] = prompt
            captured["negative_prompt"] = negative_prompt
            captured["seed"] = seed
            return _make_png(256, 340, (28, 32, 44))

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(model_sd))
    monkeypatch.setattr("app.core.sd_server_runtime.get_sd_runtime", lambda: _FakeSDRuntime())
    monkeypatch.setattr(cover_mod, "MIN_COVER_IMAGE_BYTES", 100)

    from app.core.database import _init_cover_records_table, get_db

    async for db in get_db():
        await _init_cover_records_table(db)
        await db.commit()
        break

    req = cover_mod.GenerateV2Request(
        concept=cover_mod.CoverConcept(
            concept_id="c-sd",
            concept_type=cover_mod.ConceptType.SCENE,
            title="本地测试",
            visual_story="ancient sword floating over misty canyon",
        ),
        width=256,
        height=340,
        seed=12345,
        style_preset="fanqie_01",
        negative_prompt="no blurry face",
        title="九霄剑途",
        author="松风",
        label="热推",
    )
    resp = await cover_mod.generate_cover_v2(req)
    data = resp["data"]

    assert data["negative_supported"] is True
    assert "no blurry face" in captured["negative_prompt"]
    assert data["negative_prompt_used"] == captured["negative_prompt"]
    assert captured["seed"] == 12345
    assert data["seed"] == 12345
    assert data["title_zone_check"] is not None
    assert data["title_zone_check"]["legibility"] == "good"
    assert data["record_id"]

    async for db in get_db():
        cur = await db.execute(
            "SELECT title_text, author_text, label_text FROM cover_records WHERE id = ?",
            (data["record_id"],),
        )
        row = await cur.fetchone()
        break
    assert row is not None
    assert row["title_text"] == "九霄剑途"
    assert row["author_text"] == "松风"
    assert row["label_text"] == "热推"


@pytest.mark.asyncio
async def test_auto_cover_prompt_uses_async_llm_with_template_fallback(monkeypatch):
    monkeypatch.setattr(
        "app.services.cover_prompt_service.generate_cover_prompt_async",
        AsyncMock(return_value={"prompt": "masterpiece, lone warrior, no text"}),
    )
    out = await cover_mod._auto_cover_prompt(None)
    assert out == "masterpiece, lone warrior, no text"

    monkeypatch.setattr(
        "app.services.cover_prompt_service.generate_cover_prompt_async",
        AsyncMock(side_effect=RuntimeError("llm timeout")),
    )
    fallback_out = await cover_mod._auto_cover_prompt(None)
    assert "no text" in fallback_out.lower()


@pytest.mark.asyncio
async def test_generate_prompt_endpoint_falls_back_instead_of_500(monkeypatch):
    from app.core.database import get_db, init_db

    await init_db()
    novel_id = "novel-p1a-prompt-test"
    async for db in get_db():
        await db.execute(
            "INSERT OR REPLACE INTO novels (id, title, description, genre, tags) VALUES (?, ?, ?, ?, ?)",
            (novel_id, "九霄剑途", "少年持剑破苍穹", "玄幻", '["热血","剑修"]'),
        )
        await db.commit()
        break

    with patch("app.core.llm_helper.call_llm", AsyncMock(side_effect=RuntimeError("provider down"))):
        resp = await cover_mod.generate_cover_prompt(cover_mod.CoverPromptRequest(novel_id=novel_id))

    assert resp["code"] == 0
    assert resp["data"]["fallback"] is True
    assert "no text" in resp["data"]["prompt"].lower()
