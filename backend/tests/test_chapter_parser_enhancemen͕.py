import pytest
from app.services.chapter_parser import parse_chapters, parse_file_to_chapters


def test_chapter_parser_special_lead_chapter_detection():
    """验证引子/楔子/序章被精准识别为独立章节，不被当作简介误吞"""
    text = (
        "这是一本玄幻巨作。\n"
        "作者：梨最好食\n\n"
        "引子 命运之轮\n"
        "在很久很久以前，天地初开，万物混沌，命运的指针开始悄然转动。\n"
        "无数神魔在此陨落，只留下一片古老而苍凉的大地。\n\n"
        "第一章 少年出山\n"
        "少年林风背着铁剑，缓缓走下了青云峰。\n"
        "山风凛冽，吹动他的青衫。\n\n"
        "第二章 初入江湖\n"
        "山脚下的小镇热闹非凡，林风走入一家客栈。\n"
    )

    chapters, synopsis = parse_chapters(text)
    assert len(chapters) == 3
    # 第 1 章必须是引子
    assert chapters[0]["title"] == "引子 命运之轮"
    assert "万物混沌" in chapters[0]["content"]
    # 第 2 章和第 3 章
    assert "第一章" in chapters[1]["title"]
    assert "第二章" in chapters[2]["title"]
    # 简介提取的是引子前的信息
    assert "玄幻巨作" in synopsis
    assert "命运之轮" not in synopsis


def test_chapter_parser_oversized_chapter_safety_chunking():
    """验证超过 20000 字的超大单章自动按自然段安全切分为子节，杜绝前端崩溃"""
    paragraph = "这是一段非常冗长的正文内容，用来模拟巨无霸章节的段落。" * 20 + "\n"
    # 累积生成约 27000 字的单章
    huge_content = paragraph * 50
    assert len(huge_content) > 20000

    text = f"第一章 惊天大战\n{huge_content}\n第二章 尘埃落定\n战斗终于结束了。"

    chapters, _ = parse_chapters(text)
    # 第一章应该被安全切分为多个子节 (1), (2)...
    assert len(chapters) >= 3
    first_sub = chapters[0]
    second_sub = chapters[1]
    assert "第一章 惊天大战 (1)" in first_sub["title"]
    assert "第一章 惊天大战 (2)" in second_sub["title"]
    # 最后一章依然是第二章
    assert "第二章 尘埃落定" in chapters[-1]["title"]


def test_chapter_parser_english_chapters():
    """验证英文 Chapter 格式识别"""
    text = (
        "Chapter 1: The Beginning\n"
        "Call me Ishmael. Some years ago...\n\n"
        "Chapter 2: The Carpet-Bag\n"
        "I stuffed a shirt or two into my old carpet-bag...\n"
    )

    chapters, _ = parse_chapters(text)
    assert len(chapters) == 2
    assert "Chapter 1" in chapters[0]["title"]
    assert "Chapter 2" in chapters[1]["title"]
