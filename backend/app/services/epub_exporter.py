"""
epub_exporter.py - 标准 EPUB 电子书生成引擎（完整支持排版/段评/分册/插图/封面/书评设置）

特性：
1. 完全符合 IDPF EPUB 3 标准
2. 支持动态行距、段间距、卷目录分组、封面首页、另存封面图片
3. 支持下载并内嵌插图 + WebP 转 JPEG/PNG 兼容模式（适配 Kindle 等老阅读器）
4. 支持按章数或大小分册导出（文件名追加“（第 N 册）”，尽量在卷首分册）
5. 支持完整段评导出参数（最低点赞数、每段条数、角标/气泡样式、分隔线、标题样式、章节导出说明、实际条数统计）与独立书评页
"""

from __future__ import annotations

import html
import io
import os
import re
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger
from ebooklib import epub

BASE_CSS_TEMPLATE = """
@charset "utf-8";
body {{
    margin: 5% 8%;
    font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    {line_height_rule}
    text-align: justify;
    color: #2c3e50;
}}
h1, h2, h3 {{
    text-align: center;
    font-weight: 600;
    margin-top: 2em;
    margin-bottom: 1.5em;
    color: #1a1a1a;
}}
p {{
    text-indent: 2em;
    margin-top: {para_spacing};
    margin-bottom: {para_spacing};
}}
.author-note {{
    margin-top: 2em;
    padding: 1em 1.2em;
    background-color: #f8f9fa;
    border-left: 4px solid #7c3aed;
    border-radius: 4px;
    font-size: 0.9em;
    color: #555;
}}
.author-note-title {{
    font-weight: bold;
    margin-bottom: 0.5em;
    color: #7c3aed;
}}
.comment-badge-blue {{
    font-size: 0.72em;
    color: #2563eb;
    vertical-align: super;
    text-decoration: none;
    margin-left: 3px;
    font-weight: 600;
}}
.comment-badge-bubble {{
    display: inline-block;
    font-size: 0.72em;
    color: #2563eb;
    background-color: #eff6ff;
    border: 1px solid #bfdbfe;
    border-radius: 10px;
    padding: 0 5px;
    margin-left: 4px;
    text-decoration: none;
    text-indent: 0;
}}
.comment-badge-plain {{
    font-size: 0.78em;
    color: #64748b;
    margin-left: 4px;
    text-decoration: none;
}}
.comment-section {{
    margin-top: 1.5em;
    padding-top: 0.8em;
    border-top: 1px dashed #cbd5e1;
}}
.comment-heading {{
    font-size: 0.88em;
    font-weight: 600;
    color: #334155;
    margin: 0.8em 0 0.35em 0;
    text-indent: 0;
}}
.comment-footnote {{
    font-size: 0.85em;
    color: #475569;
    margin: 0.25em 0;
    padding-left: 1.2em;
    border-left: 2px solid #cbd5e1;
    text-indent: 0;
}}
.comment-divider-dashed {{
    border: none;
    border-top: 1px dashed #cbd5e1;
    margin: 0.35em 0;
}}
.comment-divider-solid {{
    border: none;
    border-top: 1px solid #cbd5e1;
    margin: 0.35em 0;
}}
.comment-note {{
    font-size: 0.82em;
    color: #64748b;
    background-color: #f8fafc;
    padding: 0.6em 0.9em;
    border-radius: 4px;
    margin-top: 1.2em;
    text-indent: 0;
}}
.epub-illustration {{
    display: block;
    max-width: 100%;
    height: auto;
    margin: 1em auto;
}}
"""


def _convert_image_compat(img_bytes: bytes, compat_mode: str) -> Tuple[bytes, str, str]:
    """根据兼容模式决定是否把 WebP 等图片转为 JPEG / PNG。返回 (bytes, ext, media_type)。"""
    is_png = img_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    is_webp = img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP"
    default_ext = "png" if is_png else ("webp" if is_webp else "jpg")
    default_mime = "image/png" if is_png else ("image/webp" if is_webp else "image/jpeg")

    if compat_mode not in ("jpeg", "png"):
        return img_bytes, default_ext, default_mime

    try:
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(img_bytes)) as im:
            out = io.BytesIO()
            if compat_mode == "jpeg":
                if im.mode in ("RGBA", "P", "LA"):
                    im = im.convert("RGB")
                im.save(out, format="JPEG", quality=88)
                return out.getvalue(), "jpg", "image/jpeg"
            im.save(out, format="PNG")
            return out.getvalue(), "png", "image/png"
    except Exception as exc:
        logger.debug(f"[EpubExporter] 图片兼容转换跳过（保留原图）: {exc}")
        return img_bytes, default_ext, default_mime


def _download_bytes(url: str, timeout: int = 6) -> Optional[bytes]:
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as exc:
        logger.debug(f"[EpubExporter] 下载图片失败 {url[:60]}: {exc}")
        return None


def _filter_paragraph_comments(
    raw_list: Any,
    min_likes: int,
    max_per_para: int,
) -> List[Dict[str, Any]]:
    """标准化并过滤单段评论列表（与 TXT 共用 comment_export 实现，口径一致）。"""
    from app.services.comment_export import filter_paragraph_comments

    return filter_paragraph_comments(raw_list, min_likes, max_per_para)


def _split_chapters(
    chapters: List[Dict[str, Any]],
    split_mode: str,
) -> List[List[Dict[str, Any]]]:
    """按配置将章节切分为多册，尽量在卷首处切分。"""
    if not chapters or split_mode == "none":
        return [chapters]

    chapter_limit = 0
    size_limit = 0
    if split_mode == "by_chapters_500":
        chapter_limit = 500
    elif split_mode == "by_chapters_1000":
        chapter_limit = 1000
    elif split_mode == "by_size_10mb":
        size_limit = 10 * 1024 * 1024
    elif split_mode == "by_size_20mb":
        size_limit = 20 * 1024 * 1024
    else:
        return [chapters]

    volumes: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    current_bytes = 0

    for chap in chapters:
        chap_bytes = len((chap.get("content") or "").encode("utf-8"))
        exceed_chap = chapter_limit > 0 and len(current) >= chapter_limit
        exceed_size = size_limit > 0 and current and (current_bytes + chap_bytes > size_limit)
        if exceed_chap or exceed_size:
            volumes.append(current)
            current = []
            current_bytes = 0
        current.append(chap)
        current_bytes += chap_bytes

    if current:
        volumes.append(current)
    return volumes or [chapters]


class EpubExporter:
    """标准 EPUB 电子书生成器"""

    def export_novel_epub(
        self,
        output_path: str,
        title: str,
        author: str,
        chapters: List[Dict[str, Any]],
        description: str = "",
        cover_image_bytes: Optional[bytes] = None,
        cover_url: Optional[str] = None,
        include_comments: bool = False,
        settings: Optional[Dict[str, Any]] = None,
        book_reviews: Optional[List[Dict[str, Any]]] = None,
        book_reviews_note: str = "",
    ) -> bool:
        """生成标准 EPUB 电子书（支持分册与全量排版/段评配置）"""
        cfg = settings or {}
        eff_include_comments = bool(include_comments or cfg.get("export_include_comments", False))
        min_likes = int(cfg.get("comment_min_likes", 0) or 0)
        max_per_para = int(cfg.get("comment_max_per_paragraph", 5) or 5)
        marker_style = str(cfg.get("comment_marker_style", "blue_badge") or "blue_badge")
        divider_style = str(cfg.get("comment_divider", "none") or "none")
        heading_style = str(cfg.get("comment_heading_style", "index_with_orig") or "index_with_orig")
        write_chapter_note = bool(cfg.get("comment_write_chapter_note", True))
        show_exported_count = bool(cfg.get("comment_show_exported_count", False))
        include_book_reviews = bool(cfg.get("epub_include_book_reviews", False))

        keep_volume_toc = bool(cfg.get("epub_keep_volume_toc", True))
        embed_illustrations = bool(cfg.get("epub_embed_illustrations", True))
        image_compat_mode = str(cfg.get("epub_image_compat_mode", "off") or "off")
        split_mode = str(cfg.get("epub_split_mode", "none") or "none")
        line_height = str(cfg.get("epub_line_height", "default") or "default")
        para_spacing = str(cfg.get("epub_paragraph_spacing", "default") or "default")
        embed_cover = bool(cfg.get("epub_embed_cover", True))
        save_cover_sidecar = bool(cfg.get("export_save_cover_image", False))

        try:
            out_dir = os.path.dirname(os.path.abspath(output_path))
            os.makedirs(out_dir, exist_ok=True)

            # 封面获取（用于内嵌和/或另存图片）
            if (embed_cover or save_cover_sidecar) and not cover_image_bytes and cover_url:
                cover_image_bytes = _download_bytes(cover_url, timeout=6)

            if save_cover_sidecar and cover_image_bytes:
                try:
                    stem, _ = os.path.splitext(output_path)
                    c_bytes, c_ext, _ = _convert_image_compat(cover_image_bytes, image_compat_mode)
                    cover_sidecar_path = f"{stem}.{c_ext}"
                    with open(cover_sidecar_path, "wb") as cf:
                        cf.write(c_bytes)
                    logger.info(f"[EpubExporter] 已另存封面图片: {cover_sidecar_path}")
                except Exception as exc:
                    logger.warning(f"[EpubExporter] 另存封面图片失败: {exc}")

            chapter_chunks = _split_chapters(chapters, split_mode)
            total_parts = len(chapter_chunks)
            stem, ext = os.path.splitext(output_path)

            for part_idx, chunk in enumerate(chapter_chunks, start=1):
                part_path = output_path if total_parts == 1 else f"{stem}（第 {part_idx} 册）{ext}"
                part_title = title if total_parts == 1 else f"{title}（第 {part_idx} 册）"
                ok = self._build_single_epub(
                    output_path=part_path,
                    title=part_title,
                    author=author,
                    chapters=chunk,
                    description=description,
                    cover_image_bytes=cover_image_bytes if embed_cover else None,
                    include_comments=eff_include_comments,
                    min_likes=min_likes,
                    max_per_para=max_per_para,
                    marker_style=marker_style,
                    divider_style=divider_style,
                    heading_style=heading_style,
                    write_chapter_note=write_chapter_note,
                    show_exported_count=show_exported_count,
                    include_book_reviews=include_book_reviews and part_idx == 1,
                    book_reviews=book_reviews or [],
                    book_reviews_note=book_reviews_note,
                    keep_volume_toc=keep_volume_toc,
                    embed_illustrations=embed_illustrations,
                    image_compat_mode=image_compat_mode,
                    line_height=line_height,
                    para_spacing=para_spacing,
                )
                if not ok:
                    return False

            logger.info(
                f"[EpubExporter] EPUB 电子书导出成功: {output_path} (共 {len(chapters)} 章, {total_parts} 册)"
            )
            return True
        except Exception as e:
            logger.error(f"[EpubExporter] EPUB 导出失败: {e}", exc_info=True)
            return False

    def _build_single_epub(
        self,
        *,
        output_path: str,
        title: str,
        author: str,
        chapters: List[Dict[str, Any]],
        description: str,
        cover_image_bytes: Optional[bytes],
        include_comments: bool,
        min_likes: int,
        max_per_para: int,
        marker_style: str,
        divider_style: str,
        heading_style: str,
        write_chapter_note: bool,
        show_exported_count: bool,
        include_book_reviews: bool,
        book_reviews: List[Dict[str, Any]],
        book_reviews_note: str = "",
        keep_volume_toc: bool,
        embed_illustrations: bool,
        image_compat_mode: str,
        line_height: str,
        para_spacing: str,
    ) -> bool:
        book = epub.EpubBook()
        clean_title = title.strip() or "未命名小说"
        clean_author = author.strip() or "佚名"
        book.set_identifier(f"lybook-fanqie-{abs(hash(clean_title + clean_author))}")
        book.set_title(clean_title)
        book.set_language("zh-CN")
        book.add_author(clean_author)
        if description:
            book.add_metadata("DC", "description", description.strip())

        lh_rule = "" if line_height == "default" else f"line-height: {line_height};"
        ps_val = "0.6em" if para_spacing == "default" else ("0" if para_spacing == "0" else f"{para_spacing}em")
        css_text = BASE_CSS_TEMPLATE.format(line_height_rule=lh_rule, para_spacing=ps_val)

        style_item = epub.EpubItem(
            uid="style_default",
            file_name="style/default.css",
            media_type="text/css",
            content=css_text.encode("utf-8"),
        )
        book.add_item(style_item)

        if cover_image_bytes:
            try:
                c_bytes, c_ext, _ = _convert_image_compat(cover_image_bytes, image_compat_mode)
                book.set_cover(f"cover.{c_ext}", c_bytes, create_page=True)
            except Exception as e:
                logger.warning(f"[EpubExporter] 设置封面失败: {e}")

        spine: List[Any] = ["nav"]
        toc: List[Any] = []

        # 简介页
        intro_item: Optional[epub.EpubHtml] = None
        if description or include_book_reviews:
            intro_content = f"<h1>{html.escape(clean_title)}</h1><p><b>作者：</b>{html.escape(clean_author)}</p><hr/><h3>【作品简介】</h3>"
            for line in (description or "暂无简介").splitlines():
                if line.strip():
                    intro_content += f"<p>{html.escape(line.strip())}</p>"
            if include_book_reviews:
                intro_content += "<p style='text-indent:0;margin-top:1.5em;'><a href='reviews.xhtml'>📖 查看更多书评</a></p>"
            intro_item = epub.EpubHtml(title="作品简介", file_name="intro.xhtml", lang="zh-CN")
            intro_item.content = (
                f"<html><head><link rel='stylesheet' href='style/default.css'/></head>"
                f"<body>{intro_content}</body></html>"
            )
            intro_item.add_item(style_item)
            book.add_item(intro_item)
            spine.append(intro_item)
            toc.append(intro_item)

        # 独立书评页
        if include_book_reviews:
            rev_html = f"<h2>《{html.escape(clean_title)}》热门书评</h2>"
            if book_reviews:
                for idx, rv in enumerate(book_reviews, start=1):
                    r_user = html.escape(str(rv.get("user_name") or rv.get("author") or "热心书友"))
                    r_text = html.escape(str(rv.get("content") or rv.get("text") or "").strip())
                    r_likes = int(rv.get("digg_count") or rv.get("likes") or 0)
                    if not r_text:
                        continue
                    rev_html += f"<div class='comment-footnote'><b>#{idx} {r_user}</b>（👍 {r_likes}）：{r_text}</div>"
            else:
                rev_html += (
                    f"<p class='comment-note'>{html.escape(book_reviews_note or '当前书籍暂无可收录的公开热门书评。')}</p>"
                )
            rev_item = epub.EpubHtml(title="热门书评", file_name="reviews.xhtml", lang="zh-CN")
            rev_item.content = (
                f"<html><head><link rel='stylesheet' href='style/default.css'/></head>"
                f"<body>{rev_html}</body></html>"
            )
            rev_item.add_item(style_item)
            book.add_item(rev_item)
            spine.append(rev_item)
            toc.append(rev_item)

        img_counter = 0
        volume_groups: Dict[str, List[epub.EpubHtml]] = {}
        volume_order: List[str] = []
        flat_chapters: List[epub.EpubHtml] = []

        img_tag_pattern = re.compile(r'<img[^>]+src=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)
        p_pattern = re.compile(r'<p\s+idx=["\']?(\d+)["\']?[^>]*>(.*?)</p>', re.DOTALL | re.IGNORECASE)

        for i, chap in enumerate(chapters):
            chap_title = str(chap.get("title") or f"第{i+1}章")
            raw_content = str(chap.get("content") or "")
            author_say = str(chap.get("author_say") or "")
            para_comments = chap.get("comments") or {}
            para_total_counts = chap.get("comment_counts") or {}

            body_html = f"<h2>{html.escape(chap_title)}</h2>\n"
            footnotes_html: List[str] = []
            exported_para_num = 0
            exported_comment_num = 0

            matches = list(p_pattern.finditer(raw_content))
            if matches:
                paragraphs_iter: List[Tuple[int, str, str]] = [
                    (int(m.group(1)), re.sub(r"<[^>]+>", "", m.group(2)).strip(), m.group(2))
                    for m in matches
                ]
            else:
                lines = [ln.strip() for ln in re.sub(r"<[^>]+>", "\n", raw_content).splitlines() if ln.strip()]
                paragraphs_iter = [(idx, ln, ln) for idx, ln in enumerate(lines)]

            # 插图处理（当启用内嵌插图时，下载章节中的 <img> 并转码内嵌）
            if embed_illustrations:
                for img_m in img_tag_pattern.finditer(raw_content):
                    img_url = img_m.group(1).strip()
                    img_bytes = _download_bytes(img_url, timeout=5)
                    if img_bytes:
                        img_counter += 1
                        c_bytes, c_ext, c_mime = _convert_image_compat(img_bytes, image_compat_mode)
                        img_fname = f"images/img_{img_counter:04d}.{c_ext}"
                        img_item = epub.EpubItem(
                            uid=f"img_{img_counter:04d}",
                            file_name=img_fname,
                            media_type=c_mime,
                            content=c_bytes,
                        )
                        book.add_item(img_item)
                        body_html += f"<img class='epub-illustration' src='{img_fname}' alt='插图'/>\n"

            for p_idx, text, _raw_inner in paragraphs_iter:
                if not text:
                    continue
                badge_html = ""
                if include_comments and exported_para_num < 30:
                    raw_c = para_comments.get(p_idx) or para_comments.get(str(p_idx))
                    filtered = _filter_paragraph_comments(raw_c, min_likes, max_per_para)
                    if filtered:
                        exported_para_num += 1
                        exported_comment_num += len(filtered)
                        anchor_id = f"cmt_{i+1}_{exported_para_num}"
                        real_count = int(
                            para_total_counts.get(p_idx)
                            or para_total_counts.get(str(p_idx))
                            or len(filtered)
                        )
                        if marker_style == "bubble_count":
                            badge_html = f"<a class='comment-badge-bubble' href='#{anchor_id}'>{real_count}</a>"
                        elif marker_style == "plain_bracket":
                            badge_html = f"<a class='comment-badge-plain' href='#{anchor_id}'>[段评{exported_para_num}]</a>"
                        else:
                            badge_html = f"<a class='comment-badge-blue' href='#{anchor_id}'>[{exported_para_num}]</a>"

                        block_parts: List[str] = []
                        if heading_style == "index_with_orig":
                            block_parts.append(
                                f"<div id='{anchor_id}' class='comment-heading'>段评{exported_para_num}（原始段索引：{p_idx}）</div>"
                            )
                        elif heading_style == "index_only":
                            block_parts.append(
                                f"<div id='{anchor_id}' class='comment-heading'>段评{exported_para_num}</div>"
                            )
                        else:
                            block_parts.append(f"<div id='{anchor_id}'></div>")

                        for c_i, c_obj in enumerate(filtered):
                            if c_i > 0:
                                if divider_style == "dashed":
                                    block_parts.append("<hr class='comment-divider-dashed'/>")
                                elif divider_style == "solid":
                                    block_parts.append("<hr class='comment-divider-solid'/>")
                                elif divider_style == "blank_line":
                                    block_parts.append("<div style='height:0.5em;'></div>")
                            user_prefix = f"<b>{html.escape(c_obj['user'])}</b>：" if c_obj["user"] else ""
                            like_suffix = f"（👍 {c_obj['likes']}）" if c_obj["likes"] > 0 else ""
                            block_parts.append(
                                f"<div class='comment-footnote'>{user_prefix}{html.escape(c_obj['text'])}{like_suffix}</div>"
                            )
                        footnotes_html.append("\n".join(block_parts))

                body_html += f"<p>{html.escape(text)}{badge_html}</p>\n"

            if author_say:
                body_html += (
                    f"<div class='author-note'><div class='author-note-title'>📢 作者有话说</div>"
                    f"<p>{html.escape(author_say)}</p></div>\n"
                )

            if include_comments and footnotes_html:
                body_html += "<div class='comment-section'>\n" + "\n".join(footnotes_html) + "\n</div>\n"
                if write_chapter_note:
                    body_html += (
                        f"<p class='comment-note'>段评导出说明：本章按正文顺序收录 {exported_para_num} 个有评段落，"
                        f"共 {exported_comment_num} 条热门段评（每段最多 {max_per_para} 条"
                        f"{f'，最低点赞 ≥ {min_likes}' if min_likes > 0 else ''}）。</p>\n"
                    )
                # 实际条数是独立开关：与章节说明同时开启时也单独显示（此前 elif 吞掉）
                if show_exported_count:
                    body_html += (
                        f"<p class='comment-note'>本章实际收录 {exported_para_num} 个段落，共 {exported_comment_num} 条段评。</p>\n"
                    )
            if include_comments:
                # 无段评/抓取失败必须明示，不假装附带了段评；失败说明不受章节说明开关影响
                fetch_note = str(chap.get("comment_fetch_note") or "").strip()
                if fetch_note:
                    body_html += (
                        f"<p class='comment-note'>段评导出说明：{html.escape(fetch_note)}</p>\n"
                    )
                elif not footnotes_html and write_chapter_note:
                    body_html += (
                        "<p class='comment-note'>段评导出说明：本章未取到可收录的段评。</p>\n"
                    )

            file_name = f"chapter_{i+1:04d}.xhtml"
            chap_item = epub.EpubHtml(title=chap_title, file_name=file_name, lang="zh-CN")
            chap_item.content = (
                f"<html><head><title>{html.escape(chap_title)}</title>"
                f"<link rel='stylesheet' href='style/default.css'/></head>"
                f"<body>{body_html}</body></html>"
            )
            chap_item.add_item(style_item)
            book.add_item(chap_item)
            spine.append(chap_item)
            flat_chapters.append(chap_item)

            vol_name = str(chap.get("volume_name") or chap.get("volume") or "").strip()
            if not vol_name:
                vol_m = re.match(r"^(第[0-9一二三四五六七八九十百千万]+[卷部篇]\s*[^第]*)", chap_title)
                vol_name = vol_m.group(1).strip() if vol_m else ""
            if vol_name:
                if vol_name not in volume_groups:
                    volume_groups[vol_name] = []
                    volume_order.append(vol_name)
                volume_groups[vol_name].append(chap_item)

        if keep_volume_toc and volume_order:
            grouped_set = {c for items in volume_groups.values() for c in items}
            for c in flat_chapters:
                if c not in grouped_set:
                    toc.append(c)
            for vol_name in volume_order:
                toc.append((epub.Section(vol_name), tuple(volume_groups[vol_name])))
        else:
            toc.extend(flat_chapters)

        book.toc = tuple(toc)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = spine
        epub.write_epub(output_path, book, {})
        return True


# 全局单例
epub_exporter = EpubExporter()
