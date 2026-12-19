"""
段评导出整组 + download_dir 落点 + 设置保存竞态 回归测试。

背景：段评 9 项此前 TXT 无代码、EPUB 端点不抓数据，开关开了不产出；
download_dir 与下载管线落点不一致；设置并发保存互相覆盖丢改动。
"""

import json
import os
import threading
import zipfile

import pytest

from app.services import download_settings_store as store
from app.services.comment_export import (
    fetch_book_reviews,
    fetch_paragraph_comments_for_chapters,
    render_txt_chapter_comments,
)
from app.services.epub_exporter import epub_exporter


class FakeFanqieClient:
    """段评/书评抓取的假客户端：章1两段有评，章2无评。"""

    def get_offline_book_manifest(self, book_id):
        return {
            "directory": {
                "book": {"title": "测试书", "author": "作者"},
                "chapters": [
                    {"item_id": "item-1", "index": 0, "title": "第1章"},
                    {"item_id": "item-2", "index": 1, "title": "第2章"},
                ],
            }
        }

    async def get_online_directory(self, book_id):
        return []

    async def get_chapter_paragraph_comment_counts_result(self, item_id, book_id=""):
        if item_id == "item-1":
            return {0: 12, 1: 3}, True
        return {}, True

    async def get_paragraph_comments_result(self, item_id, para_index, offset=0, count=20, book_id=""):
        data = {
            0: [
                {"user_name": "甲", "content": "低赞段评", "digg_count": 2},
                {"user_name": "乙", "content": "高赞段评来了", "digg_count": 99},
            ],
            1: [{"user_name": "丙", "content": "第二段段评", "digg_count": 50}],
        }
        return data.get(para_index, []), True

    async def get_book_reviews_result(self, book_id, offset=0, count=50):
        return [
            {"user_name": "书友A", "content": "这本好看", "digg_count": 10},
            {"user_name": "书友B", "content": "神作预定", "digg_count": 88},
        ], True


def _chapters():
    return [
        {"chapter_number": 1, "title": "第1章", "content": '<p idx="0">正文一</p><p idx="1">正文二</p>'},
        {"chapter_number": 2, "title": "第2章", "content": '<p idx="0">正文三</p>'},
    ]


@pytest.fixture
def prefs_file(tmp_path, monkeypatch):
    path = tmp_path / "download_preferences.json"
    monkeypatch.setattr(store, "PREFERENCES_FILE", str(path))
    return path


async def test_fetch_comments_enriches_chapters():
    chapters = _chapters()
    stats = await fetch_paragraph_comments_for_chapters(
        chapters, "123456", client=FakeFanqieClient()
    )
    assert stats["supported"] is True
    assert stats["chapters_with_comments"] == 1
    assert stats["paragraphs"] == 2
    assert stats["comments"] == 3
    assert chapters[0]["comments"][0][1]["content"] == "高赞段评来了"
    assert chapters[0]["comment_counts"] == {0: 12, 1: 3}
    assert "comments" not in chapters[1]


async def test_fetch_comments_non_fanqie_explicit():
    chapters = _chapters()
    stats = await fetch_paragraph_comments_for_chapters(chapters, "qidian_999", client=FakeFanqieClient())
    assert stats["supported"] is False
    assert "不是番茄来源" in stats["reason"]
    assert all("不是番茄来源" in ch["comment_fetch_note"] for ch in chapters)


async def test_fetch_comments_failure_explicit():
    class FailingClient(FakeFanqieClient):
        async def get_chapter_paragraph_comment_counts_result(self, item_id, book_id=""):
            return {}, False

    chapters = _chapters()
    stats = await fetch_paragraph_comments_for_chapters(chapters, "123456", client=FailingClient())
    assert stats["failed_chapters"] == 2
    assert stats["chapters_with_comments"] == 0
    assert all("抓取失败" in ch["comment_fetch_note"] for ch in chapters)


async def test_fetch_book_reviews_and_note():
    reviews, note = await fetch_book_reviews("123456", client=FakeFanqieClient())
    assert note == ""
    assert len(reviews) == 2
    reviews2, note2 = await fetch_book_reviews("faloo_1", client=FakeFanqieClient())
    assert reviews2 == []
    assert "不是番茄来源" in note2


def test_render_txt_comments_all_settings():
    chapter = {
        "comments": {
            0: [
                {"user_name": "甲", "content": "低赞段评", "digg_count": 2},
                {"user_name": "乙", "content": "高赞段评来了", "digg_count": 99},
            ]
        }
    }
    lines, paras, num = render_txt_chapter_comments(
        chapter,
        settings={
            "comment_min_likes": 10,
            "comment_max_per_paragraph": 5,
            "comment_divider": "dashed",
            "comment_heading_style": "index_with_orig",
            "comment_write_chapter_note": True,
            "comment_show_exported_count": True,
        },
    )
    text = "\n".join(lines)
    assert (paras, num) == (1, 1)
    assert "【段评1（原始段索引：0）】" in text
    assert "高赞段评来了" in text and "低赞段评" not in text
    assert "段评导出说明：本章按正文顺序收录 1 个有评段落" in text
    assert "本章实际收录 1 个段落，共 1 条段评" in text

    lines2, _, _ = render_txt_chapter_comments(
        chapter,
        settings={
            "comment_divider": "blank_line",
            "comment_heading_style": "none",
            "comment_write_chapter_note": False,
            "comment_show_exported_count": False,
        },
    )
    text2 = "\n".join(lines2)
    assert "[段评1]" in text2
    assert "段评导出说明" not in text2
    assert "实际收录" not in text2


def test_render_txt_no_comments_and_failure_note():
    lines, paras, num = render_txt_chapter_comments(
        {}, settings={"comment_write_chapter_note": True}
    )
    assert (paras, num) == (0, 0)
    assert any("未取到可收录的段评" in ln for ln in lines)
    lines2, _, _ = render_txt_chapter_comments(
        {"comment_fetch_note": "本章段评抓取失败（接口无响应），本次未附带段评。"},
        settings={"comment_write_chapter_note": False},
    )
    assert any("抓取失败" in ln for ln in lines2)


def _epub_text(path):
    with zipfile.ZipFile(path) as z:
        return "\n".join(
            z.read(name).decode("utf-8", "ignore") for name in z.namelist()
        )


async def test_epub_export_contains_comments_and_reviews(tmp_path):
    chapters = _chapters()
    await fetch_paragraph_comments_for_chapters(chapters, "123456", client=FakeFanqieClient())
    reviews, _ = await fetch_book_reviews("123456", client=FakeFanqieClient())
    out = str(tmp_path / "book.epub")
    ok = epub_exporter.export_novel_epub(
        output_path=out,
        title="测试书",
        author="作者",
        chapters=chapters,
        description="简介",
        include_comments=True,
        settings={
            "export_include_comments": True,
            "comment_min_likes": 10,
            "comment_max_per_paragraph": 5,
            "comment_marker_style": "bubble_count",
            "comment_divider": "dashed",
            "comment_heading_style": "index_with_orig",
            "comment_write_chapter_note": True,
            "comment_show_exported_count": True,
            "epub_include_book_reviews": True,
        },
        book_reviews=reviews,
    )
    assert ok is True
    text = _epub_text(out)
    assert "高赞段评来了" in text and "低赞段评" not in text
    assert "第二段段评" in text
    assert "comment-badge-bubble" in text and ">12</a>" in text
    assert "段评导出说明：本章按正文顺序收录 2 个有评段落" in text
    assert "本章实际收录 2 个段落" in text
    assert "本章未取到可收录的段评" in text
    assert "神作预定" in text and "热门书评" in text


def test_epub_reviews_failure_note(tmp_path):
    out = str(tmp_path / "book2.epub")
    ok = epub_exporter.export_novel_epub(
        output_path=out,
        title="测试书",
        author="作者",
        chapters=_chapters(),
        description="简介",
        settings={"epub_include_book_reviews": True},
        book_reviews=[],
        book_reviews_note="书评抓取失败（接口无响应），本次未附带书评。",
    )
    assert ok is True
    assert "书评抓取失败" in _epub_text(out)


class _FakeDb:
    async def get_novel(self, novel_id):
        return {
            "id": novel_id, "title": "测试书", "author": "作者",
            "description": "简介", "cover_url": "", "source_book_id": "123456",
            "total_chapters": 2,
        }

    async def get_chapters_ordered(self, novel_id):
        return _chapters()

    async def get_chapters_by_novel(self, novel_id):
        return _chapters()


async def test_export_txt_endpoint_includes_comments(tmp_path, prefs_file, monkeypatch):
    import app.api.v1.downloader as api
    import app.services.fanqie_app_client as fanqie_mod

    store.update_download_settings({
        "download_dir": str(tmp_path / "dl"),
        "export_include_comments": True,
        "comment_min_likes": 10,
    })
    monkeypatch.setattr(api, "get_novel_database", lambda: _FakeDb())
    monkeypatch.setattr(fanqie_mod, "fanqie_app_client", FakeFanqieClient())

    result = await api._do_export_txt("123456")
    assert result["include_comments"] is True
    assert result["comment_stats"]["chapters_with_comments"] == 1
    content = open(result["file_path"], encoding="utf-8").read()
    assert "高赞段评来了" in content and "低赞段评" not in content
    assert "段评导出说明" in content
    assert result["file_path"].startswith(str(tmp_path / "dl"))


async def test_export_epub_endpoint_includes_comments_and_reviews(tmp_path, prefs_file, monkeypatch):
    import app.api.v1.downloader as api
    import app.services.fanqie_app_client as fanqie_mod

    store.update_download_settings({
        "download_dir": str(tmp_path / "dl"),
        "export_include_comments": True,
        "epub_include_book_reviews": True,
    })
    monkeypatch.setattr(api, "get_novel_database", lambda: _FakeDb())
    monkeypatch.setattr(fanqie_mod, "fanqie_app_client", FakeFanqieClient())

    result = await api.export_novel_epub_endpoint("123456", payload=None)
    assert result["include_comments"] is True
    assert result["comment_stats"]["comments"] == 3
    assert result["book_reviews_count"] == 2
    text = _epub_text(result["file_path"])
    assert "高赞段评来了" in text and "神作预定" in text
    assert result["file_path"].startswith(str(tmp_path / "dl"))


def test_book_export_dir_follows_download_dir(tmp_path, prefs_file):
    from app.services.novel_downloader import book_export_dir, configured_download_dir
    from app.services.multi_platform_reader import _export_novel_txt_file

    custom = tmp_path / "my-downloads"
    store.update_download_settings({"download_dir": str(custom)})
    assert configured_download_dir() == str(custom)
    book_dir = book_export_dir("测试书")
    assert book_dir == str(custom / "测试书")
    assert os.path.isdir(book_dir)

    out = _export_novel_txt_file("多平台书", "作者", "简介", _chapters())
    assert out.startswith(str(custom / "多平台书"))
    assert os.path.isfile(out)


def test_export_dir_setting_roundtrip(tmp_path, prefs_file):
    custom = tmp_path / "exports-here"
    store.update_download_settings({"export_dir": str(custom)})
    assert store.get_configured_export_dir() == str(custom)


def test_concurrent_settings_updates_not_lost(prefs_file):
    store.update_download_settings({"retry_count": 0})
    patches = [
        {"retry_count": 3},
        {"comment_min_likes": 42},
        {"export_include_comments": True},
        {"notify_on_download_failure": True},
        {"epub_line_height": "1.8"},
        {"comment_max_per_paragraph": 9},
        {"retry_interval_seconds": 60},
        {"epub_include_book_reviews": True},
    ]
    threads = [
        threading.Thread(target=store.update_download_settings, args=(p,))
        for p in patches
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    settings = store.get_download_settings()
    assert settings.retry_count == 3
    assert settings.comment_min_likes == 42
    assert settings.export_include_comments is True
    assert settings.notify_on_download_failure is True
    assert settings.epub_line_height == "1.8"
    assert settings.comment_max_per_paragraph == 9
    assert settings.retry_interval_seconds == 60
    assert settings.epub_include_book_reviews is True
    raw = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert raw["retry_count"] == 3 and raw["comment_min_likes"] == 42
