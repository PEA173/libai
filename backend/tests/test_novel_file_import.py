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
