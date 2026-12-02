"""封面出图尺寸归一化。"""
from __future__ import annotations

from io import BytesIO

from PIL import Image

from app.api.cover import _normalize_cover_image


def _png(w: int, h: int) -> bytes:
    img = Image.new("RGB", (w, h), (20, 30, 40))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def test_square_is_cropped_to_portrait():
    data = _normalize_cover_image(_png(1024, 1024), 1080, 1440)
    with Image.open(BytesIO(data)) as img:
        assert img.size == (1080, 1440)


def test_already_correct_size_is_untouched():
    original = _png(800, 1200)
    assert _normalize_cover_image(original, 800, 1200) == original


def test_wide_is_cropped_to_square():
    data = _normalize_cover_image(_png(1200, 600), 512, 512)
    with Image.open(BytesIO(data)) as img:
        assert img.size == (512, 512)
