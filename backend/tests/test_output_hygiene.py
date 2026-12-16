# -*- coding: utf-8 -*-
"""输出卫生层（工程兜底）：模型正文里的文件名/路径/内部 ID/工具名在下发前被清洗。"""
from app.core.output_hygiene import (
    StreamHygieneFilter,
    scrub_internal_handles,
    scrub_internal_handles_obj,
)


def test_table_cell_filename_removed():
    src = "|《A书》|节奏引擎|第 3 章（holdout_cross_books.txt）|剔除|第 2 章平淡|"
    out, hits = scrub_internal_handles(src)
    assert hits == 1
    assert "holdout_" not in out and ".txt" not in out
    assert "第 3 章" in out and "《A书》" in out


def test_windows_and_unix_paths_removed():
    for src in (
        "来源：D:/tmp/neon_cdp/holdout_cross_books.txt 第 2 章",
        "见 /Users/admin/books/a.txt 的说法",
    ):
        out, hits = scrub_internal_handles(src)
        assert hits >= 1
        assert "D:/" not in out and "/Users/" not in out
        assert "holdout" not in out and "a.txt" not in out


def test_quoted_chinese_filename_removed():
    out, _ = scrub_internal_handles("请参考《我的书》.txt 与“片段.docx”的内容。")
    assert ".txt" not in out and ".docx" not in out
    assert "请参考" in out and "的内容。" in out


def test_internal_id_and_prefix_removed():
    out, _ = scrub_internal_handles("attachment_id=`att_9f8a7b6c` 里的第 3 章")
    assert "att_9f8a7b6c" not in out and "attachment_id" not in out
    assert "第 3 章" in out
    out2, _ = scrub_internal_handles("依据 holdout_cross 与 holdout_homog_books.txt 对照")
    assert "holdout" not in out2 and out2.startswith("依据")


def test_split_line_filename_removed_without_blank_garbage():
    # 2026-12-16 v3.2 GPT 实测里的真实形态：文件名被换行拆成两段
    src = "第8–10章：发现粮食转运阴谋。\nholdout_cross_\nbooks.txt\n\t过度集中的军政特权"
    out, hits = scrub_internal_handles(src)
    assert hits >= 2
    assert "holdout" not in out and "books.txt" not in out
    assert "第8–10章：发现粮食转运阴谋。" in out
    assert "过度集中的军政特权" in out
    assert "\n\n\n" not in out


def test_tool_names_removed():
    src = (
        "依据 read_fusion_source_chapter(session_id=\"fses_81a1\", book_title=\"A\", chapter_number=1) "
        "读完；search_fusion_source 仅用于定位第 3 章。"
    )
    out, hits = scrub_internal_handles(src)
    assert hits >= 2
    assert "read_fusion_source_chapter" not in out
    assert "search_fusion_source" not in out
    assert "fses_" not in out and "session_id" not in out
    assert "第 3 章" in out and "读完" in out and "仅用于定位" in out


def test_urls_preserved():
    src = "来源链接 https://example.com/a.html 与 https://x.test/data/b.json 保留，路径 /tmp/leak.txt 清洗。"
    out, hits = scrub_internal_handles(src)
    assert hits == 1
    assert "https://example.com/a.html" in out
    assert "https://x.test/data/b.json" in out
    assert "/tmp/leak.txt" not in out


def test_normal_prose_untouched():
    src = "正常中文：手握系统面板，第 3 章前 300 字抛出死局；导出为 txt 格式即可。"
    out, hits = scrub_internal_handles(src)
    assert hits == 0
    assert out == src


def test_idempotent():
    src = "第 3 章（holdout_cross_books.txt）与 /tmp/a/b.txt 均来自同一处"
    out, _ = scrub_internal_handles(src)
    again, hits2 = scrub_internal_handles(out)
    assert hits2 == 0 and again == out


def test_recursive_obj_scrub_keeps_schema_keys():
    data = {
        "source": "holdout_cross_books.txt",
        "items": ["第 2 章（/tmp/books/a.txt）", {"summary": "见“片段.docx”"}],
        "score": 88,
    }
    out, hits = scrub_internal_handles_obj(data)
    assert hits >= 2
    assert set(out.keys()) == {"source", "items", "score"}
    assert "holdout" not in out["source"] and ".txt" not in out["items"][0]
    assert "片段.docx" not in out["items"][1]["summary"]
    assert out["score"] == 88


def test_stream_filter_handles_split_filename():
    f = StreamHygieneFilter()
    parts = ["依据 holdout_cross", "_books.txt 第 3 章与", " holdout_homog", "_books.txt 一起", "。"]
    out = "".join(f.feed(p) for p in parts) + f.flush()
    assert f.hits == 2
    assert "holdout" not in out and ".txt" not in out
    assert out.startswith("依据") and out.endswith("一起。")


def test_stream_filter_handles_split_url():
    f = StreamHygieneFilter()
    parts = ["见 https://example.com/a.", "html 与 holdout_x", ".txt 结束"]
    out = "".join(f.feed(p) for p in parts) + f.flush()
    assert "https://example.com/a.html" in out
    assert "holdout" not in out and ".txt 结束" not in out  # 泄露的 .txt 已摘除
    assert "结束" in out


def test_stream_filter_flushes_plain_tail():
    f = StreamHygieneFilter()
    out = f.feed("正文结束 ABC") + f.flush()
    assert out == "正文结束 ABC"
    assert f.hits == 0
