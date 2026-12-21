"""
稿件排版级正文导出服务 (ManuscriptExportService)
支持将正文全书或指定章节导出为标准排版文档：
1. .docx (Microsoft Word): 标准出版/审读排版（宋体小四、首行2字符全角缩进、行距1.35x、分卷/分页符、元数据卡片）
2. .txt: 规范中文排版文本（全角两字符缩进 \u3000\u3000、标准化目录、分卷章节隔离线）
3. .md: Markdown 格式（供 Obsidian、写作库或静态文档使用）

通过 export_path_service 落盘到 backend/data/exports/{书名}/，并写入 export_records 历史记录。
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from datetime import datetime
from typing import Optional, List, Dict, Any

from app.core.database import get_standalone_db
from app.reader_v2.services import export_path_service as eps

logger = logging.getLogger(__name__)

# 中文全角空格（标准网文两字符缩进）
FULL_WIDTH_INDENT = "\u3000\u3000"


def clean_html_to_paragraphs(raw_html: str) -> list[str]:
    """将 HTML/TipTap 富文本内容纯净化解析为段落列表。"""
    if not raw_html:
        return []
    # 替换 br 为换行
    text = re.sub(r'<br\s*/?>', '\n', raw_html, flags=re.IGNORECASE)
    # 拆分段落
    blocks = re.split(r'</p>|</div>', text, flags=re.IGNORECASE)
    paragraphs: list[str] = []
    for b in blocks:
        # 去除所有标签
        clean = re.sub(r'<[^>]+>', '', b).strip()
        if clean:
            for sub in clean.split('\n'):
                sub_clean = sub.strip()
                # 剔除首尾已有的全角或半角空格，统一由排版引擎注入
                sub_clean = sub_clean.lstrip("\u3000 ").rstrip()
                if sub_clean:
                    paragraphs.append(sub_clean)
    return paragraphs


class ManuscriptExportService:
    """正文稿件标准化排版导出引擎"""

    # ===== 投稿平台格式配置表 =====
    # 格式: platform_key -> { chapter_prefix, volume_prefix, paragraph_indent, chapter_sep }
    PLATFORM_CONFIGS: Dict[str, Dict[str, str]] = {
        "fanqie": {
            # 番茄小说：章节标题直接写，不加"第X章"前缀，正文首行空两格
            "chapter_prefix": "",
            "volume_prefix": "",
            "paragraph_indent": "\u3000\u3000",
            "chapter_sep": "\n\n",
            "divider": "",
        },
        "qidian": {
            # 起点中文网：章节标题前加「第X章」或直接写，正文首行两格
            "chapter_prefix": "",
            "volume_prefix": "",
            "paragraph_indent": "\u3000\u3000",
            "chapter_sep": "\n\n\n",
            "divider": "",
        },
        "qimao": {
            # 七猫小说：章节间三空行分隔，首行两格
            "chapter_prefix": "",
            "volume_prefix": "",
            "paragraph_indent": "\u3000\u3000",
            "chapter_sep": "\n\n\n",
            "divider": "",
        },
    }

    # 出版级版心排版预设字典（J.2 版心比例与字体自适应沙盒）
    TYPESETTING_PRESETS = {
        "classic": {
            "name": "经典文学",
            "desc": "宋体出版级排版，行距宽松，适合印刷与严肃文学",
            "docx": {
                "body_font": "宋体",
                "title_font": "黑体",
                "body_size_pt": 12.0,
                "line_spacing": 1.4,
                "space_after_pt": 4.0,
                "margin_inches": 1.0,
            },
            "epub_css": {
                "font_family": '"Songti SC", "SimSun", "STSong", "FangSong", serif',
                "line_height": "1.85",
                "margin": "5% 7%",
                "p_margin": "0.7em 0",
            },
        },
        "modern": {
            "name": "现代小说",
            "desc": "黑体/微软雅黑中性阅读，行距适中，适合移动屏幕与现代题材",
            "docx": {
                "body_font": "微软雅黑",
                "title_font": "微软雅黑",
                "body_size_pt": 11.0,
                "line_spacing": 1.3,
                "space_after_pt": 5.0,
                "margin_inches": 0.9,
            },
            "epub_css": {
                "font_family": '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif',
                "line_height": "1.75",
                "margin": "4% 6%",
                "p_margin": "0.6em 0",
            },
        },
        "compact": {
            "name": "网文精排",
            "desc": "高信息密度呼吸感，紧凑行间距，适合长篇扫读与网文连载",
            "docx": {
                "body_font": "仿宋",
                "title_font": "黑体",
                "body_size_pt": 10.5,
                "line_spacing": 1.25,
                "space_after_pt": 3.0,
                "margin_inches": 0.8,
            },
            "epub_css": {
                "font_family": '"PingFang SC", "Microsoft YaHei", sans-serif',
                "line_height": "1.6",
                "margin": "3% 4.5%",
                "p_margin": "0.45em 0",
            },
        },
    }

    @classmethod
    async def export(
        cls,
        novel_id: str,
        export_format: str = "docx",
        include_toc: bool = True,
        include_synopsis: bool = True,
        page_break: bool = True,
        chapter_ids: Optional[List[int]] = None,
        platform: Optional[str] = None,
        typesetting_preset: str = "classic",
        editorial_mode: str = "clean",
    ) -> Dict[str, Any]:
        """执行正文排版导出。

        Args:
            platform: 投稿平台专项格式（fanqie | qidian | qimao）。
                      指定后会强制 format=txt 并输出符合该平台规范的纯文本。
            editorial_mode: 审校流水线模式（clean: 纯净终审稿，彻底剥离批注与记号；annotated: 审校双轨稿，保留批注）。
        """
        # 平台投稿模式：仅在 export_format 属于 txt/txt_platform 时应用
        platform = (platform or "").lower().strip() or None
        if platform and platform not in cls.PLATFORM_CONFIGS:
            raise ValueError(f"不支持的投稿平台: {platform}，仅支持 fanqie, qidian, qimao")
        if platform and export_format in {"txt", "txt_platform"}:
            export_format = "txt_platform"
        elif not platform and export_format == "txt_platform":
            platform = "fanqie"

        export_format = (export_format or "docx").lower().strip()
        if export_format not in {"docx", "txt", "md", "epub", "txt_platform"}:
            raise ValueError(f"不支持的导出格式: {export_format}，仅支持 docx, txt, md, epub")

        # 1. 查询作品信息
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                """SELECT id, title, description, author, word_count, genre
                   FROM novels WHERE id = ?""",
                (novel_id,),
            )
            novel_row = await cur.fetchone()
            if not novel_row:
                raise ValueError(f"小说不存在 (ID: {novel_id})")

            novel_info = {
                "id": str(novel_row[0]),
                "title": novel_row[1] or "未命名作品",
                "description": novel_row[2] or "",
                "author": novel_row[3] or "佚名",
                "word_count": novel_row[4] or 0,
                "genre": novel_row[5] or "小说",
            }

            # 2. 查询章节列表
            if chapter_ids and len(chapter_ids) > 0:
                placeholders = ",".join("?" for _ in chapter_ids)
                query = f"""
                    SELECT id, title, content, chapter_number, word_count
                    FROM chapters
                    WHERE novel_id = ? AND id IN ({placeholders})
                    ORDER BY chapter_number ASC, id ASC
                """
                params = [novel_id] + chapter_ids
            else:
                query = """
                    SELECT id, title, content, chapter_number, word_count
                    FROM chapters
                    WHERE novel_id = ?
                    ORDER BY chapter_number ASC, id ASC
                """
                params = [novel_id]

            cur = await db.execute(query, params)
            chapter_rows = await cur.fetchall()
        finally:
            await db.close()

        if not chapter_rows:
            raise ValueError("没有可导出的章节内容")

        # 长篇残留线C：空模板章（建书自带 0 字「第一章」）不进导出目录/正文，
        # 否则真第1章在导出里变成第二章。仅当另有非空章时过滤并明示跳过数；
        # 全书皆空时保留原样（作者确实只有空章，导出空稿而非报错改口径）。
        def _row_has_text(row) -> bool:
            return bool(re.sub(r"<[^>]*>|&nbsp;|\s", "", row[2] or ""))

        skipped_empty_chapters = 0
        if any(_row_has_text(r) for r in chapter_rows):
            kept = [r for r in chapter_rows if _row_has_text(r)]
            skipped_empty_chapters = len(chapter_rows) - len(kept)
            chapter_rows = kept

        # 整理章节数据（接入出版审校双轨流水线）
        from app.services.editorial_review_service import EditorialReviewService

        editorial_mode = (editorial_mode or "clean").lower().strip()
        all_annotations = []
        if editorial_mode == "annotated":
            all_annotations = await EditorialReviewService.list_annotations(novel_id)

        annot_by_chapter: Dict[str, List[Dict[str, Any]]] = {}
        for a in all_annotations:
            annot_by_chapter.setdefault(str(a.get("chapter_id")), []).append(a)

        chapters = []
        total_exported_words = 0
        for r in chapter_rows:
            cid, ctitle, ccontent, cnum, cwords = r[0], r[1], r[2], r[3], r[4]
            raw_paragraphs = clean_html_to_paragraphs(ccontent or "")

            if editorial_mode == "clean":
                paragraphs = [EditorialReviewService.strip_internal_notes_to_clean(p) for p in raw_paragraphs]
                paragraphs = [p for p in paragraphs if p]
            elif editorial_mode == "annotated":
                chap_annots = annot_by_chapter.get(str(cid), [])
                if chap_annots:
                    annotated_text = EditorialReviewService.apply_annotations_to_annotated_text("\n".join(raw_paragraphs), chap_annots)
                    paragraphs = [p.strip() for p in annotated_text.split("\n") if p.strip()]
                else:
                    paragraphs = raw_paragraphs
            else:
                paragraphs = raw_paragraphs

            words = sum(len(p) for p in paragraphs)
            total_exported_words += words
            chapters.append({
                "id": cid,
                "title": ctitle or f"第{cnum or len(chapters)+1}章",
                "number": cnum or (len(chapters) + 1),
                "words": words,
                "paragraphs": paragraphs,
            })

        # 3. 按格式渲染内容
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        date_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_title = eps.safe_filename(novel_info["title"])
        mode_tag = "_审校双轨稿" if editorial_mode == "annotated" else "_终审纯净出版稿"

        if export_format == "txt_platform":
            filename = f"{safe_title}_{platform}_投稿标准稿_{date_tag}.txt"
        else:
            filename = f"{safe_title}{mode_tag}_{date_tag}.{export_format}"

        if export_format == "docx":
            file_bytes = await asyncio.to_thread(
                cls._render_docx,
                novel_info=novel_info,
                chapters=chapters,
                total_words=total_exported_words,
                include_toc=include_toc,
                include_synopsis=include_synopsis,
                page_break=page_break,
                export_time=now_str,
                typesetting_preset=typesetting_preset,
            )
        elif export_format == "txt":
            file_str = await asyncio.to_thread(
                cls._render_txt,
                novel_info=novel_info,
                chapters=chapters,
                total_words=total_exported_words,
                include_toc=include_toc,
                include_synopsis=include_synopsis,
                export_time=now_str,
            )
            file_bytes = file_str.encode("utf-8")
        elif export_format == "txt_platform":
            file_str = await asyncio.to_thread(
                cls._render_txt_platform,
                novel_info=novel_info,
                chapters=chapters,
                platform=platform or "fanqie",
                include_synopsis=include_synopsis,
            )
            file_bytes = file_str.encode("utf-8")
        elif export_format == "epub":
            file_bytes = await asyncio.to_thread(
                cls._render_epub,
                novel_info=novel_info,
                chapters=chapters,
                total_words=total_exported_words,
                include_toc=include_toc,
                include_synopsis=include_synopsis,
                export_time=now_str,
                typesetting_preset=typesetting_preset,
            )
        else:  # md
            file_str = await asyncio.to_thread(
                cls._render_md,
                novel_info=novel_info,
                chapters=chapters,
                total_words=total_exported_words,
                include_toc=include_toc,
                include_synopsis=include_synopsis,
                export_time=now_str,
            )
            file_bytes = file_str.encode("utf-8")

        # 4. 落盘并写入导出历史记录
        saved = await eps.write_export_file(
            novel_id=novel_id,
            novel_title=novel_info["title"],
            export_type=f"manuscript_{export_format}",
            filename=filename,
            content=file_bytes,
        )

        return {
            "record_id": saved["record_id"],
            "filename": saved["filename"],
            "filepath": saved["path"],
            "file_size": saved["size_bytes"],
            "format": export_format,
            "total_chapters": len(chapters),
            "skipped_empty_chapters": skipped_empty_chapters,
            "total_words": total_exported_words,
            "novel_title": novel_info["title"],
            "download_url": f"/api/reader/export/records/{saved['record_id']}/download",
        }

    @classmethod
    def _render_docx(
        cls,
        novel_info: dict,
        chapters: list[dict],
        total_words: int,
        include_toc: bool,
        include_synopsis: bool,
        page_break: bool,
        export_time: str,
        typesetting_preset: str = "classic",
    ) -> bytes:
        """生成符合出版社与网文平台审阅标准的 Microsoft Word (.docx) 文件。"""
        import docx
        from docx.shared import Pt, Inches, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml.ns import qn

        preset = cls.TYPESETTING_PRESETS.get(typesetting_preset, cls.TYPESETTING_PRESETS["classic"])
        d_cfg = preset["docx"]
        margin_in = d_cfg.get("margin_inches", 1.0)
        body_font = d_cfg.get("body_font", "宋体")
        title_font = d_cfg.get("title_font", "黑体")
        body_size = d_cfg.get("body_size_pt", 12.0)
        line_spacing = d_cfg.get("line_spacing", 1.4)
        space_after = d_cfg.get("space_after_pt", 4.0)

        doc = docx.Document()

        # 页面边距：自适应预设
        for s in doc.sections:
            s.top_margin = Inches(margin_in)
            s.bottom_margin = Inches(margin_in)
            s.left_margin = Inches(margin_in)
            s.right_margin = Inches(margin_in)

        # 1. 书名（大标题）
        p_title = doc.add_paragraph()
        p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_title.paragraph_format.space_before = Pt(36)
        p_title.paragraph_format.space_after = Pt(12)
        r_title = p_title.add_run(f"《{novel_info['title']}》")
        r_title.font.size = Pt(26)
        r_title.font.bold = True
        r_title.font.name = "黑体"
        r_title._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

        # 2. 作品元信息栏
        p_meta = doc.add_paragraph()
        p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_meta.paragraph_format.space_after = Pt(20)
        meta_text = (
            f"作者：{novel_info['author']}    |    "
            f"类型：{novel_info['genre']}    |    "
            f"正文字数：{total_words:,} 字    |    "
            f"章节数：共 {len(chapters)} 章\n"
            f"导出日期：{export_time}"
        )
        r_meta = p_meta.add_run(meta_text)
        r_meta.font.size = Pt(10)
        r_meta.font.color.rgb = RGBColor(100, 100, 100)

        # 3. 作品简介
        if include_synopsis and novel_info["description"]:
            p_syn_h = doc.add_paragraph()
            p_syn_h.paragraph_format.space_before = Pt(12)
            p_syn_h.paragraph_format.space_after = Pt(6)
            r_syn_h = p_syn_h.add_run("【作品简介】")
            r_syn_h.font.size = Pt(12)
            r_syn_h.font.bold = True
            r_syn_h.font.name = "黑体"
            r_syn_h._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

            p_syn = doc.add_paragraph()
            p_syn.paragraph_format.first_line_indent = Pt(24)
            p_syn.paragraph_format.line_spacing = 1.3
            p_syn.paragraph_format.space_after = Pt(18)
            r_syn = p_syn.add_run(novel_info["description"].strip())
            r_syn.font.size = Pt(10.5)
            r_syn.font.name = "楷体"
            r_syn._element.rPr.rFonts.set(qn("w:eastAsia"), "楷体")

        # 4. 目录
        if include_toc and len(chapters) > 1:
            doc.add_page_break()
            p_toc_h = doc.add_paragraph()
            p_toc_h.paragraph_format.space_before = Pt(18)
            p_toc_h.paragraph_format.space_after = Pt(12)
            r_toc_h = p_toc_h.add_run("【章节目录】")
            r_toc_h.font.size = Pt(14)
            r_toc_h.font.bold = True
            r_toc_h.font.name = "黑体"
            r_toc_h._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

            for ch in chapters:
                p_item = doc.add_paragraph()
                p_item.paragraph_format.line_spacing = 1.2
                p_item.paragraph_format.space_after = Pt(2)
                r_item = p_item.add_run(f"• {ch['title']}（{ch['words']:,} 字）")
                r_item.font.size = Pt(10)
                r_item.font.name = "宋体"
                r_item._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

        # 5. 正文各章节
        for idx, ch in enumerate(chapters):
            # 每章分页符
            if page_break or (idx == 0 and (include_toc or include_synopsis)):
                doc.add_page_break()

            # 章节标题
            p_ch = doc.add_paragraph()
            p_ch.paragraph_format.space_before = Pt(18)
            p_ch.paragraph_format.space_after = Pt(10)
            r_ch = p_ch.add_run(ch["title"])
            r_ch.font.size = Pt(16)
            r_ch.font.bold = True
            r_ch.font.name = title_font
            r_ch._element.rPr.rFonts.set(qn("w:eastAsia"), title_font)

            # 正文各段落
            for p_text in ch["paragraphs"]:
                p_body = doc.add_paragraph()
                p_body.paragraph_format.first_line_indent = Pt(24)  # 中文全角首行缩进两字符
                p_body.paragraph_format.line_spacing = line_spacing  # 版心自适应行距
                p_body.paragraph_format.space_after = Pt(space_after)
                r_body = p_body.add_run(p_text)
                r_body.font.size = Pt(body_size)                    # 版心自适应字号
                r_body.font.name = body_font
                r_body._element.rPr.rFonts.set(qn("w:eastAsia"), body_font)

        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    @classmethod
    def _render_txt(
        cls,
        novel_info: dict,
        chapters: list[dict],
        total_words: int,
        include_toc: bool,
        include_synopsis: bool,
        export_time: str,
    ) -> str:
        """生成标准全角两字符缩进的网文标准格式 TXT 文件。"""
        divider = "=" * 70
        sub_divider = "-" * 70

        lines = [
            divider,
            f"《{novel_info['title']}》",
            f"作者：{novel_info['author']}",
            f"类型：{novel_info['genre']}",
            f"正文字数：{total_words:,} 字",
            f"章节数量：共 {len(chapters)} 章",
            f"导出时间：{export_time}",
            divider,
            "",
        ]

        if include_synopsis and novel_info["description"]:
            lines.extend([
                "【作品简介】",
                f"{FULL_WIDTH_INDENT}{novel_info['description'].strip()}",
                "",
                sub_divider,
                "",
            ])

        if include_toc and len(chapters) > 1:
            lines.append("【目录】")
            for ch in chapters:
                lines.append(f"{ch['title']} （{ch['words']:,} 字）")
            lines.extend(["", sub_divider, ""])

        for ch in chapters:
            lines.extend([
                divider,
                ch["title"],
                f"本章字数：{ch['words']:,} 字",
                divider,
                "",
            ])
            for p_text in ch["paragraphs"]:
                lines.append(f"{FULL_WIDTH_INDENT}{p_text}")
                lines.append("")  # 空行分隔
            lines.append("")

        return "\n".join(lines)

    @classmethod
    def _render_md(
        cls,
        novel_info: dict,
        chapters: list[dict],
        total_words: int,
        include_toc: bool,
        include_synopsis: bool,
        export_time: str,
    ) -> str:
        """生成 Markdown 格式文件。"""
        lines = [
            f"# 《{novel_info['title']}》",
            "",
            f"> **作者**：{novel_info['author']}  |  "
            f"**类型**：{novel_info['genre']}  |  "
            f"**总字数**：{total_words:,} 字  |  "
            f"**章节数**：共 {len(chapters)} 章  |  "
            f"**导出时间**：{export_time}",
            "",
        ]

        if include_synopsis and novel_info["description"]:
            lines.extend([
                "### 作品简介",
                "",
                novel_info["description"].strip(),
                "",
                "---",
                "",
            ])

        if include_toc and len(chapters) > 1:
            lines.append("### 章节目录")
            lines.append("")
            for ch in chapters:
                lines.append(f"- **{ch['title']}**（{ch['words']:,} 字）")
            lines.extend(["", "---", ""])

        for ch in chapters:
            lines.extend([
                f"## {ch['title']}",
                "",
                f"*字数：{ch['words']:,}*",
                "",
            ])
            for p_text in ch["paragraphs"]:
                lines.append(p_text)
                lines.append("")

        return "\n".join(lines)

    @classmethod
    def _render_txt_platform(
        cls,
        novel_info: dict,
        chapters: list[dict],
        platform: str = "fanqie",
        include_synopsis: bool = True,
    ) -> str:
        """生成符合番茄/起点/七猫等主流平台投稿审核规范的纯文本格式稿件。

        规范特点：
        - 标题严格规范（第X章 章节名称），消除无用字符与修饰线
        - 正文统一首行全角两格缩进 \\u3000\\u3000
        - 章节间规范换行（番茄 2 空行，起点/七猫 3 空行）
        - 段落间单空行分隔，无多余空行或非法制表符
        - 顶部可选附带作品简介与作者信息
        """
        lines = []

        # 顶部作品信息
        header_text = ""
        if include_synopsis and novel_info.get("description"):
            header_lines = [
                f"书名：{novel_info['title']}",
                f"作者：{novel_info['author']}",
                f"类型：{novel_info['genre']}",
                "简介：",
            ]
            for desc_p in novel_info["description"].strip().split("\n"):
                if desc_p.strip():
                    header_lines.append(f"{FULL_WIDTH_INDENT}{desc_p.strip()}")
            header_lines.append("")
            header_lines.append("=" * 40)
            header_lines.append("")
            header_text = "\n".join(header_lines)

        sep_count = 3 if platform in {"qidian", "qimao"} else 2
        chapter_sep = "\n" * sep_count

        chapter_blocks = []
        for ch in chapters:
            ch_lines = []
            # 规范化章节标题
            raw_title = ch["title"].strip()
            # 如果标题本身没有以第X章开头，且有序号，则规范化标题
            if not re.match(r"^第[0-9一二三四五六七八九十百千万]+[章回卷节篇]", raw_title):
                clean_title = f"第{ch['number']}章 {raw_title}"
            else:
                clean_title = raw_title

            ch_lines.append(clean_title)
            ch_lines.append("")

            for p in ch["paragraphs"]:
                ch_lines.append(f"{FULL_WIDTH_INDENT}{p}")
                ch_lines.append("")

            chapter_blocks.append("\n".join(ch_lines).strip())

        body_text = chapter_sep.join(chapter_blocks)
        if header_text:
            return f"{header_text}\n{body_text}"
        return body_text

    @classmethod
    def _render_epub(
        cls,
        novel_info: dict,
        chapters: list[dict],
        total_words: int,
        include_toc: bool,
        include_synopsis: bool,
        export_time: str,
        typesetting_preset: str = "classic",
    ) -> bytes:
        """生成标准出版级 EPUB 3/2 规范电子书。"""
        import html
        import uuid
        import zipfile

        preset = cls.TYPESETTING_PRESETS.get(typesetting_preset, cls.TYPESETTING_PRESETS["classic"])
        css_cfg = preset["epub_css"]

        buffer = io.BytesIO()
        book_uuid = f"urn:uuid:{uuid.uuid4()}"
        title = novel_info.get("title", "未命名作品")
        author = novel_info.get("author", "佚名")
        genre = novel_info.get("genre", "小说")
        description = novel_info.get("description", "").strip()

        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            # 1. mimetype (必须首个文件且无压缩)
            zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)

            # 2. META-INF/container.xml
            container_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
                '  <rootfiles>\n'
                '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
                '  </rootfiles>\n'
                '</container>'
            )
            zf.writestr("META-INF/container.xml", container_xml)

            # 3. OEBPS/style.css
            style_css = (
                '@charset "utf-8";\n'
                'body {\n'
                f'  font-family: {css_cfg["font_family"]};\n'
                f'  line-height: {css_cfg["line_height"]};\n'
                f'  margin: {css_cfg["margin"]};\n'
                '  text-align: justify;\n'
                '  color: #2c2c2c;\n'
                '}\n'
                'h1.book-title { text-align: center; font-size: 1.8em; margin: 2em 0 0.5em; }\n'
                'div.book-meta { text-align: center; font-size: 0.9em; color: #666; margin-bottom: 2em; }\n'
                'h2.chapter-title { text-align: center; font-size: 1.4em; margin: 2em 0 1.2em; border-bottom: 1px solid #eee; padding-bottom: 0.5em; }\n'
                f'p {{ text-indent: 2em; margin: {css_cfg["p_margin"]}; }}\n'
                'div.synopsis { background: #f9f9f9; border-left: 4px solid #8b5cf6; padding: 12px 16px; margin: 2em 0; }\n'
            )
            zf.writestr("OEBPS/style.css", style_css)

            # 4. 章节 XHTML 文件
            manifest_items = [
                '<item id="style" href="style.css" media-type="text/css"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
            ]
            spine_items = []
            nav_points = []
            play_order = 1

            # 封面/信息页 (cover.xhtml)
            cover_xhtml = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
                '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">\n'
                '<head><title>' + html.escape(title) + '</title><link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
                '<body>\n'
                '  <h1 class="book-title">' + html.escape(title) + '</h1>\n'
                '  <div class="book-meta">作者：' + html.escape(author) + ' &nbsp;|&nbsp; 类型：' + html.escape(genre) + ' &nbsp;|&nbsp; 字数：' + f"{total_words:,}" + ' 字</div>\n'
            )
            if include_synopsis and description:
                cover_xhtml += '  <div class="synopsis"><h3>作品简介</h3>\n'
                for dp in description.split("\n"):
                    if dp.strip():
                        cover_xhtml += f'    <p>{html.escape(dp.strip())}</p>\n'
                cover_xhtml += '  </div>\n'
            cover_xhtml += '</body>\n</html>'

            zf.writestr("OEBPS/cover.xhtml", cover_xhtml)
            manifest_items.append('<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>')
            spine_items.append('<itemref idref="cover"/>')
            nav_points.append(
                f'<navPoint id="np-cover" playOrder="{play_order}">'
                f'<navLabel><text>封面/信息</text></navLabel>'
                f'<content src="cover.xhtml"/>'
                f'</navPoint>'
            )
            play_order += 1

            # 各章节
            for idx, ch in enumerate(chapters, 1):
                ch_id = f"chapter_{idx}"
                ch_filename = f"{ch_id}.xhtml"
                ch_title = ch.get("title", f"第{idx}章")

                ch_xhtml = (
                    '<?xml version="1.0" encoding="utf-8"?>\n'
                    '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
                    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">\n'
                    '<head><title>' + html.escape(ch_title) + '</title><link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
                    '<body>\n'
                    '  <h2 class="chapter-title">' + html.escape(ch_title) + '</h2>\n'
                )
                for p in ch.get("paragraphs", []):
                    ch_xhtml += f'  <p>{html.escape(p)}</p>\n'
                ch_xhtml += '</body>\n</html>'

                zf.writestr(f"OEBPS/{ch_filename}", ch_xhtml)
                manifest_items.append(f'<item id="{ch_id}" href="{ch_filename}" media-type="application/xhtml+xml"/>')
                spine_items.append(f'<itemref idref="{ch_id}"/>')
                nav_points.append(
                    f'<navPoint id="np-{idx}" playOrder="{play_order}">'
                    f'<navLabel><text>{html.escape(ch_title)}</text></navLabel>'
                    f'<content src="{ch_filename}"/>'
                    f'</navPoint>'
                )
                play_order += 1

            # 5. OEBPS/toc.ncx
            toc_ncx = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">\n'
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
                '  <head>\n'
                f'    <meta name="dtb:uid" content="{book_uuid}"/>\n'
                '    <meta name="dtb:depth" content="1"/>\n'
                '    <meta name="dtb:totalPageCount" content="0"/>\n'
                '    <meta name="dtb:maxPageNumber" content="0"/>\n'
                '  </head>\n'
                f'  <docTitle><text>{html.escape(title)}</text></docTitle>\n'
                f'  <docAuthor><text>{html.escape(author)}</text></docAuthor>\n'
                '  <navMap>\n'
                '    ' + "\n    ".join(nav_points) + '\n'
                '  </navMap>\n'
                '</ncx>'
            )
            zf.writestr("OEBPS/toc.ncx", toc_ncx)

            # 6. OEBPS/content.opf
            content_opf = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookID" version="2.0">\n'
                '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">\n'
                f'    <dc:title>{html.escape(title)}</dc:title>\n'
                f'    <dc:creator opf:role="aut">{html.escape(author)}</dc:creator>\n'
                '    <dc:language>zh-CN</dc:language>\n'
                f'    <dc:identifier id="BookID" opf:scheme="UUID">{book_uuid}</dc:identifier>\n'
                f'    <dc:description>{html.escape(description)}</dc:description>\n'
                f'    <dc:subject>{html.escape(genre)}</dc:subject>\n'
                '  </metadata>\n'
                '  <manifest>\n'
                '    ' + "\n    ".join(manifest_items) + '\n'
                '  </manifest>\n'
                '  <spine toc="ncx">\n'
                '    ' + "\n    ".join(spine_items) + '\n'
                '  </spine>\n'
                '</package>'
            )
            zf.writestr("OEBPS/content.opf", content_opf)

        return buffer.getvalue()


