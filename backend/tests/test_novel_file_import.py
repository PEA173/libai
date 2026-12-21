import pytest
import aiosqlite
from app.services.knowledge_engine import calculate_notepad_length
from app.services.chapter_parser import parse_file_to_chapters, detect_encoding


def test_calculate_notepad_length_plain_and_html():
    # 纯文本
    text_plain = "第一章 测试标题\n这是正文内容，共计十五个字。"
    assert calculate_notepad_length(text_plain) == len("第一章测试标题这是正文内容，共计十五个字。")

    # 带 HTML
    text_html = "<p>第一段</p><p>第二段<br/>第三行</p>"
    assert calculate_notepad_length(text_html) == len("第一段第二段第三行")

    # 空文本
    assert calculate_notepad_length("") == 0
    assert calculate_notepad_length(None) == 0


def test_parse_file_to_chapters_txt():
    sample_txt = """
    这是小说简介部分，讲述了一个神秘的故事。
    
    第1章 初入江湖
    少年走出小镇，踏上了漫漫征途。
    
    第2章 风起云涌
    风云变幻，群雄逐鹿。
    """.strip().encode("utf-8")

    chapters, synopsis, file_title = parse_file_to_chapters(sample_txt, "江湖奇缘.txt", encoding="utf-8")
    assert file_title == "江湖奇缘"
    assert len(chapters) == 2
    assert chapters[0]["title"] == "第1章 初入江湖"
    assert "少年走出小镇" in chapters[0]["content"]
    assert chapters[1]["title"] == "第2章 风起云涌"
    assert "风云变幻" in chapters[1]["content"]


def test_parse_file_to_chapters_without_auto_chapter():
    sample_txt = "第一段\n第二段\n第三段".encode("utf-8")
    chapters, synopsis, file_title = parse_file_to_chapters(sample_txt, "短文.txt", auto_chapter=False)
    assert len(chapters) == 1
    assert chapters[0]["title"] == "短文"
    assert "第一段" in chapters[0]["content"]


@pytest.mark.asyncio
async def test_fast_import_executemany():
    from datetime import datetime

    async with aiosqlite.connect(":memory:") as db:
        await db.execute("""
            CREATE TABLE chapters (
                id TEXT PRIMARY KEY,
                novel_id TEXT,
                title TEXT,
                content TEXT,
                chapter_number INTEGER,
                word_count INTEGER,
                status TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.commit()

        test_novel_id = "test_fast_import_novel"
        now = datetime.now().isoformat()

        # 生成 50 个章节批量插入
        rows = [
            (f"fast_ch_{i}", test_novel_id, f"第{i}章", f"正文内容 {i}", i, 20, "draft", now, now)
            for i in range(1, 51)
        ]

        await db.execute("BEGIN")
        await db.executemany(
            """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows
        )
        await db.execute("COMMIT")

        async with db.execute("SELECT count(*) FROM chapters WHERE novel_id=?", (test_novel_id,)) as cursor:
            count = (await cursor.fetchone())[0]
            assert count == 50


def test_parse_file_to_chapters_epub():
    """书架严查1：EPUB 按 spine 顺序导入，书名取 dc:title，坏文件明说不静默。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>雾桥夜话</dc:title></metadata>'
            '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="c2.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>',
        )
        for i in (1, 2):
            z.writestr(
                f"OEBPS/c{i}.xhtml",
                f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
                f"<head><title>第{i}章</title></head><body><h1>第{i}章 雾桥{i}</h1>"
                f"<p>沈砚站在雾桥上，听见河底钟声第{i}次响起，他攥紧了报警回执。</p></body></html>",
            )
    chapters, _synopsis, file_title = parse_file_to_chapters(buf.getvalue(), "随便什么名.epub")
    assert file_title == "雾桥夜话"
    assert [c["title"] for c in chapters] == ["第1章 雾桥1", "第2章 雾桥2"]
    assert "报警回执" in chapters[0]["content"]

    with pytest.raises(ValueError):
        parse_file_to_chapters(b"not a zip", "坏.epub")
