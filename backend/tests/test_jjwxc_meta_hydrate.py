# -*- coding: utf-8 -*-
"""晋江榜单简介/封面补齐：榜单页本身没有文案，必须从 novelbasicinfo 还原。"""

from __future__ import annotations

from app.services.ranking_sources import jjwxc


def test_plain_intro_unescapes_br_and_strips_tags():
    raw = "第一段&lt;br/&gt;第二段&lt;br&gt;&lt;br/&gt;&lt;p&gt;第三段&lt;/p&gt;"
    assert jjwxc._plain_intro(raw) == "第一段\n第二段\n第三段"


def test_hydrate_fills_missing_intro_and_cover(monkeypatch):
    monkeypatch.setattr(jjwxc, "_META_CACHE", {})
    monkeypatch.setattr(
        jjwxc,
        "_fetch_jjwxc_meta_one",
        lambda nid: {
            "cover": f"https://s5-static.jjwxc.net/{nid}.jpg",
            "intro": "真实文案" * 20,
            "author": "作者A",
            "tags": "重生,甜文",
        },
    )
    books = [{
        "book_id": "jjwxc_1",
        "name": "书",
        "author": "",
        "description": "",
        "cover_url": "",
        "tags": [],
    }]
    jjwxc._hydrate_jjwxc_meta(books)
    assert books[0]["description"].startswith("真实文案")
    assert books[0]["cover_url"].endswith("/1.jpg")
    assert books[0]["author"] == "作者A"
    assert "重生" in books[0]["tags"]


def test_junk_desc_detection():
    assert jjwxc._looks_like_junk_desc("") is True
    assert jjwxc._looks_like_junk_desc("nofollow") is True
    assert jjwxc._looks_like_junk_desc("连载") is True
    assert jjwxc._looks_like_junk_desc("这是一段真实简介，有完整句子。") is False


def test_hydrate_overwrites_short_junk_but_keeps_real_intro(monkeypatch):
    monkeypatch.setattr(jjwxc, "_META_CACHE", {})
    monkeypatch.setattr(
        jjwxc,
        "_fetch_jjwxc_meta_one",
        lambda nid: {"cover": "https://s5-static.jjwxc.net/c.jpg", "intro": "真正的长文案" * 10},
    )
    junk = [{"book_id": "jjwxc_2", "name": "书", "description": "nofollow"}]
    keep = [{"book_id": "jjwxc_3", "name": "书", "description": "这是一段已经足够长的真实简介，不应该被覆盖掉。"}]
    jjwxc._hydrate_jjwxc_meta(junk)
    jjwxc._hydrate_jjwxc_meta(keep)
    assert junk[0]["description"].startswith("真正的长文案")
    assert keep[0]["description"].startswith("这是一段已经足够长的真实简介")
