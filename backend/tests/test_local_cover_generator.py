"""
test_local_cover_generator.py
本地极简封面生成器专项单元测试
"""

import io
import pytest
from PIL import Image
from app.services.local_cover_generator import (
    LocalCoverGenerator,
    COVER_WIDTH,
    COVER_HEIGHT,
    _match_genre_key,
)


def test_genre_matching_rules():
    """测试题材类型配色关键词识别匹配"""
    assert _match_genre_key("凡人修仙") == "xianxia"
    assert _match_genre_key("大明历史争霸") == "history"
    assert _match_genre_key("星际战舰与赛博纪元") == "scifi"
    assert _match_genre_key("都市重生神医") == "urban"
    assert _match_genre_key("深夜怪谈悬疑") == "suspense"
    assert _match_genre_key("纯文学随笔") == "default"


def test_generate_cover_dimensions_and_png_header():
    """验证生成的封面为标准 600x800 PNG 图片"""
    png_bytes = LocalCoverGenerator.generate(
        title="万道剑尊",
        author="打死都要钱",
        genre="玄幻仙侠",
    )

    assert isinstance(png_bytes, bytes)
    assert len(png_bytes) > 1000
    # 验证标准 PNG 文件头魔数
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    # 验证图片尺寸
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.size == (COVER_WIDTH, COVER_HEIGHT)
        assert img.format == "PNG"


def test_generate_cover_long_title_wrapping():
    """验证超长书名能够自动降级字号并折行排版"""
    long_title = "重生之我在玄幻大世界炼气三千年终成神话"
    png_bytes = LocalCoverGenerator.generate(
        title=long_title,
        author="青衫客",
        genre="仙侠修真",
    )

    assert isinstance(png_bytes, bytes)
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.size == (COVER_WIDTH, COVER_HEIGHT)


def test_generate_and_save_creates_file(tmp_path):
    """验证 generate_and_save 正确落盘封面文件"""
    covers_dir = tmp_path / "covers"

    res = LocalCoverGenerator.generate_and_save(
        novel_id="test_book_999",
        title="遮天蔽日",
        author="辰东",
        genre="玄幻仙侠",
        output_dir=covers_dir,
    )

    assert res["novel_id"] == "test_book_999"
    assert res["filename"] == "test_book_999_local_cover.png"
    assert "test_book_999_local_cover.png" in res["cover_url"]

    saved_file = covers_dir / "test_book_999_local_cover.png"
    assert saved_file.exists()
    assert saved_file.stat().st_size > 0
