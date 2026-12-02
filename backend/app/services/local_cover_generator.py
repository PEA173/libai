"""
本地极简书籍封面生成器 (LocalCoverGenerator)

设计目标：
- 100% 纯本地离线运行（无任何三方大模型/图像 API 依赖）
- 依据作品类型（仙侠/历史/科幻/都市/悬疑）自适应色彩与排版版式
- 生成符合网文平台与出版级标准规范的 600x800 高清封面图
- 自动检测并加载 Windows/跨平台中文字体（微软雅黑 / 黑体 / 宋体），自动折行自适应字号
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Dict, Any, Tuple, Optional
from PIL import Image, ImageDraw, ImageFont

from app.core.config import settings

# 封面标准尺寸（番茄/起点/微信读书通用 3:4 比例）
COVER_WIDTH = 600
COVER_HEIGHT = 800

# 色彩预设方案：(渐变起始色, 渐变结束色, 边框装饰色, 标题文字色, 副标/作者色)
GENRE_PALETTES: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]] = {
    "xianxia": (
        (13, 27, 42),      # 深青墨色
        (27, 38, 59),
        (201, 162, 77),    # 哑光金
        (245, 235, 220),   # 暖象牙白
        (180, 160, 130),
    ),
    "history": (
        (43, 9, 9),        # 故宫深绛红
        (74, 18, 18),
        (218, 165, 32),    # 鎏金
        (250, 240, 230),
        (190, 170, 150),
    ),
    "scifi": (
        (8, 28, 36),       # 赛博深青石
        (13, 50, 64),
        (0, 229, 255),     # 霓虹电青
        (240, 250, 255),
        (140, 190, 210),
    ),
    "urban": (
        (26, 26, 36),      # 现代夜色炭灰
        (45, 45, 58),
        (140, 150, 170),   # 冷银灰
        (255, 255, 255),
        (180, 185, 195),
    ),
    "suspense": (
        (17, 17, 17),      # 暗夜影黑
        (34, 34, 34),
        (180, 40, 40),     # 沉郁绯红
        (230, 230, 230),
        (160, 150, 150),
    ),
    "default": (
        (18, 24, 32),      # 典藏深黛蓝
        (30, 38, 51),
        (160, 140, 100),   # 古铜金
        (245, 240, 235),
        (170, 165, 155),
    ),
}


def _match_genre_key(genre_str: str) -> str:
    """根据类型关键词匹配配色方案"""
    g = genre_str.lower()
    if any(k in g for k in ["仙侠", "修真", "玄幻", "奇幻", "修仙"]):
        return "xianxia"
    if any(k in g for k in ["历史", "古代", "军事", "架空", "宫廷", "王朝"]):
        return "history"
    if any(k in g for k in ["科幻", "未来", "末世", "星际", "机甲", "赛博"]):
        return "scifi"
    if any(k in g for k in ["都市", "现实", "商战", "职场", "青春", "校园", "言情"]):
        return "urban"
    if any(k in g for k in ["悬疑", "惊悚", "推理", "灵异", "恐怖"]):
        return "suspense"
    return "default"


def _get_font(font_size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """获取可用系统字体，优先微软雅黑/黑体/宋体"""
    windir = os.environ.get("WINDIR", "C:\\Windows")
    font_candidates = [
        os.path.join(windir, "Fonts", "msyhbd.ttc" if bold else "msyh.ttc"),
        os.path.join(windir, "Fonts", "simhei.ttf"),
        os.path.join(windir, "Fonts", "simsun.ttc"),
        "C:\\Windows\\Fonts\\msyh.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in font_candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, font_size)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_gradient(img: Image.Image, color_top: Tuple[int, int, int], color_bottom: Tuple[int, int, int]):
    """绘制细腻的双色纵向渐变背景"""
    draw = ImageDraw.Draw(img)
    w, h = img.size
    r1, g1, b1 = color_top
    r2, g2, b2 = color_bottom
    for y in range(h):
        ratio = y / float(h)
        r = int(r1 + (r2 - r1) * ratio)
        g = int(g1 + (g2 - g1) * ratio)
        b = int(b1 + (b2 - b1) * ratio)
        draw.line([(0, y), (w, y)], fill=(r, g, b))


class LocalCoverGenerator:
    """本地封面离线排版生成引擎"""

    @classmethod
    def generate(
        cls,
        title: str,
        author: str = "佚名",
        genre: str = "小说",
        subtitle: Optional[str] = None,
    ) -> bytes:
        """生成 600x800 PNG 封面图片二进制流"""
        clean_title = (title or "未命名作品").strip()
        clean_author = (author or "佚名").strip()
        clean_genre = (genre or "小说").strip()

        genre_key = _match_genre_key(clean_genre)
        c_top, c_bot, c_border, c_title, c_meta = GENRE_PALETTES[genre_key]

        # 1. 建立画布与渐变背景
        img = Image.new("RGB", (COVER_WIDTH, COVER_HEIGHT), c_top)
        _draw_gradient(img, c_top, c_bot)
        draw = ImageDraw.Draw(img)

        # 2. 绘制雅致外边框线与内边框
        padding_outer = 24
        padding_inner = 30
        draw.rectangle(
            [padding_outer, padding_outer, COVER_WIDTH - padding_outer, COVER_HEIGHT - padding_outer],
            outline=c_border,
            width=2,
        )
        draw.rectangle(
            [padding_inner, padding_inner, COVER_WIDTH - padding_inner, COVER_HEIGHT - padding_inner],
            outline=(c_border[0], c_border[1], c_border[2]),
            width=1,
        )

        # 3. 顶部类型标签（居中药丸/括号标记）
        genre_label = f"「 {clean_genre} 」"
        genre_font = _get_font(20, bold=False)
        genre_bbox = draw.textbbox((0, 0), genre_label, font=genre_font)
        genre_w = genre_bbox[2] - genre_bbox[0]
        draw.text(
            ((COVER_WIDTH - genre_w) / 2, 75),
            genre_label,
            font=genre_font,
            fill=c_meta,
        )

        # 4. 中间主书名（自适应字号与折行）
        # 字符少于 5 字用 54px，6-9 字用 44px，10 字以上折行
        title_len = len(clean_title)
        if title_len <= 5:
            font_size = 54
            lines = [clean_title]
        elif title_len <= 8:
            font_size = 46
            lines = [clean_title]
        elif title_len <= 14:
            font_size = 38
            # 自动二等分折行
            mid = (title_len + 1) // 2
            lines = [clean_title[:mid], clean_title[mid:]]
        else:
            font_size = 32
            mid = (title_len + 1) // 2
            lines = [clean_title[:mid], clean_title[mid:]]

        title_font = _get_font(font_size, bold=True)
        line_height = int(font_size * 1.35)
        total_title_h = len(lines) * line_height
        start_y = int(COVER_HEIGHT * 0.38 - total_title_h / 2)

        for i, line_text in enumerate(lines):
            t_bbox = draw.textbbox((0, 0), line_text, font=title_font)
            t_w = t_bbox[2] - t_bbox[0]
            draw.text(
                ((COVER_WIDTH - t_w) / 2, start_y + i * line_height),
                line_text,
                font=title_font,
                fill=c_title,
            )

        # 5. 副标题 / 装饰小横线
        decor_y = start_y + total_title_h + 25
        decor_half_w = 40
        center_x = COVER_WIDTH / 2
        draw.line(
            [(center_x - decor_half_w, decor_y), (center_x + decor_half_w, decor_y)],
            fill=c_border,
            width=2,
        )

        # 6. 底部作者名与文库标识
        author_label = f"著  /  {clean_author}"
        author_font = _get_font(24, bold=False)
        auth_bbox = draw.textbbox((0, 0), author_label, font=author_font)
        auth_w = auth_bbox[2] - auth_bbox[0]
        draw.text(
            ((COVER_WIDTH - auth_w) / 2, COVER_HEIGHT - 160),
            author_label,
            font=author_font,
            fill=c_meta,
        )

        hallmark_label = "梨最好食文库 · 标准典藏本"
        hallmark_font = _get_font(14, bold=False)
        hall_bbox = draw.textbbox((0, 0), hallmark_label, font=hallmark_font)
        hall_w = hall_bbox[2] - hall_bbox[0]
        draw.text(
            ((COVER_WIDTH - hall_w) / 2, COVER_HEIGHT - 70),
            hallmark_label,
            font=hallmark_font,
            fill=(c_meta[0] // 2, c_meta[1] // 2, c_meta[2] // 2),
        )

        buffer = io.BytesIO()
        img.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()

    @classmethod
    def generate_and_save(
        cls,
        novel_id: str,
        title: str,
        author: str = "佚名",
        genre: str = "小说",
        output_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """生成封面并落盘至 covers 目录"""
        png_bytes = cls.generate(title=title, author=author, genre=genre)

        if output_dir is not None:
            covers_dir = Path(output_dir)
        else:
            covers_dir = settings.data_path / "covers"
        covers_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{novel_id}_local_cover.png"
        file_path = covers_dir / filename
        with open(file_path, "wb") as f:
            f.write(png_bytes)

        return {
            "novel_id": novel_id,
            "filename": filename,
            "file_path": str(file_path),
            "file_size": len(png_bytes),
            "cover_url": f"/api/reader/covers/{filename}",
        }
