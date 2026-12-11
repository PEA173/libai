"""番茄 App 短故事频道解析与同步契约测试（不访问真实上游）。"""
import asyncio
import json

import pytest

from app.models.ranking import RankingBook
from app.services import fanqie_short_story as short_mod
from app.services.ranking_service import RankingService


SAMPLE_ITEM = {
    "book_id": "7523081995325276734",
    "book_name": "当众说我丑后，竹马后悔疯了",
    "author": "赤浪思",
    "genre": "8",
    "category": "青春虐恋",
    "abstract": "当众说我丑后，竹马后悔疯了",
    "creation_status": "0",
    "word_number": "15006",
    "score": "9.8",
    "thumb_url": "https://p6-tt.bytecdn.cn/novel-pic/demo~tplv-shrink:640:0.image",
    "first_chapter_title": "当众说我丑后，竹马后悔疯了",
    "category_v2": json.dumps(
        [
            {"ObjectId": 1382, "Dim": 10, "Name": "青春虐恋"},
            {"ObjectId": 1389, "Dim": 10, "Name": "打脸逆袭"},
        ],
        ensure_ascii=False,
    ),
}


def test_parse_short_story_item_maps_genre8_fields():
    book = short_mod.parse_short_story_item(SAMPLE_ITEM, "打脸逆袭", rank=3)
    assert isinstance(book, RankingBook)
    assert book.book_id == "7523081995325276734"
    assert book.rank == 3
    assert book.name == "当众说我丑后，竹马后悔疯了"
    assert book.category == "打脸逆袭"          # 频道口径 = 用户选中的标签
    assert book.sub_category == "青春虐恋"      # 书的真实主分类
    assert book.rank_type == "短故事"
    assert book.gender == "short"
    assert book.words == 15006
    assert book.rating == 9.8
    assert book.cover_url.startswith("https://p6-novel.byteimg.com/")
    assert "bytecdn.cn" not in book.cover_url
    assert "~tplv-noop.image" in book.cover_url
    assert book.status == "已完结"
    assert book.heat == 0                       # 平台未下发在读，不伪造
    tags = json.loads(book.tags)
    assert "青春虐恋" in tags and "打脸逆袭" in tags


def test_parse_short_story_item_rejects_long_form():
    item = dict(SAMPLE_ITEM, genre="0")
    assert short_mod.parse_short_story_item(item, "青春虐恋", rank=1) is None


def test_short_story_books_from_page_dedupes():
    items = [SAMPLE_ITEM, dict(SAMPLE_ITEM), dict(SAMPLE_ITEM, book_id="7000000000000000001")]
    books = short_mod.short_story_books_from_page(items, "青春虐恋")
    assert [b.book_id for b in books] == ["7523081995325276734", "7000000000000000001"]


def test_category_map_contains_real_short_story_ids():
    assert short_mod.SHORT_STORY_CATEGORY_IDS["婚姻家庭"] == 1379
    assert short_mod.SHORT_STORY_CATEGORY_IDS["男生生活"] == 1381
    assert short_mod.SHORT_STORY_CATEGORY_IDS["悬疑惊悚"] == 1385


def test_sync_short_story_channel_persists_with_short_gender(monkeypatch):
    short_mod._SHORT_SYNC_LAST.clear()
    calls = {}

    async def fake_fetch(category_id, offset=0, limit=30):
        calls["fetch"] = {"category_id": category_id, "offset": offset, "limit": limit}
        return {
            "items": [SAMPLE_ITEM],
            "has_more": False,
            "category_desc": "测试分类",
            "raw_count": 1,
        }

    async def fake_save(books):
        calls["save"] = books
        return True

    async def fake_snapshot(books, **kwargs):
        calls["snapshot"] = kwargs
        return {"written": True}

    monkeypatch.setattr(short_mod.fanqie_app_client, "fetch_short_story_page", fake_fetch)
    monkeypatch.setattr(RankingService, "save_books", staticmethod(fake_save))
    monkeypatch.setattr(RankingService, "record_board_snapshot", staticmethod(fake_snapshot))

    result = asyncio.run(short_mod.sync_short_story_channel("青春虐恋", limit=1))

    assert result["success"] is True
    assert result["total"] == 1
    assert calls["fetch"]["category_id"] == 1382
    assert calls["save"][0].gender == "short"
    assert calls["save"][0].rank_type == "短故事"
    assert calls["snapshot"]["gender"] == "short"
    assert calls["snapshot"]["rank_type"] == "短故事"
    assert calls["snapshot"]["category"] == "青春虐恋"


def test_sync_short_story_channel_rejects_unknown_category():
    result = asyncio.run(short_mod.sync_short_story_channel("不存在的分类", limit=1))
    assert result["success"] is False
    assert result["total"] == 0
