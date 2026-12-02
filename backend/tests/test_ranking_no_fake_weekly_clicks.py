"""T-100：不许再拿「在读人数」冒充「周点击」，也不许硬塞「热门」标签。

修之前（T-096 实测，本文件逐条钉住）：
  * ranking.py:602 / 1075 / 2273   "weeklyClicks": rb.heat or 0
      → 趋势聚合（total_clicks += weeklyClicks）与三处 AI 提示词把它当周点击，
        而 heat 是**在读人数**；
  * ranking_service.py:628         weekly_clicks=heat                  （Playwright 通道）
  * ranking_service.py:675         weekly_clicks=readCount             （降级缓存通道）
  * ranking_service.py:633 / 679   tags=json.dumps([category, "热门"])  → 每本书都被塞「热门」
  * sub_category 装的是 lastChapter（最后一章标题），字段名却是"子分类"；
  * category 用的是请求参数，而不是样本自带的 item["category"]。

平台到底有没有"周点击"？没有证据：番茄榜单响应的键是 read_count/popularity/readCount
（见 ranking_service._read_count_from_item 的 V22.10 实测注释），离线快照
ui-frontend/src/data/fanqieRealData.json 的键也没有任何周点击字段。
所以选 (a)：快照写 None（未知），下游不许当周点击用。
"""
import json

import pytest

from app.models.ranking import RankingBook, split_sub_category_and_last_chapter
from app.services.ranking_service import RankingService
import app.api.ranking as rank_api
from app.api.ranking import _snapshot_entry, _format_readers


def _book(**kw) -> RankingBook:
    base = dict(
        book_id="fanqie_1", rank=1, name="书名", author="作者",
        category="玄幻脑洞", platform="fanqie",
        rank_type="阅读榜", gender="male",
        heat=341000, tags=json.dumps(["玄幻脑洞"]),
    )
    base.update(kw)
    return RankingBook(**base)


# ===== a. 历史快照里不再出现 "weeklyClicks = 在读" =====
def test_snapshot_does_not_write_read_count_as_weekly_clicks():
    entry = _snapshot_entry(_book(heat=341000))
    assert entry["weeklyClicks"] is None, f"weeklyClicks 应为 None（未知），实际 {entry['weeklyClicks']}"
    assert entry["weeklyClicks"] != 341000, "weeklyClicks 不许等于在读数"
    assert entry["heat"] == 341000, "真·在读仍要如实记在 heat 上"
    # 标签只留真实分类
    assert entry["tags"] == ["玄幻脑洞"]


# ===== b. 趋势聚合不再把在读当周点击 =====
async def test_trend_aggregation_ignores_fabricated_weekly_clicks(monkeypatch):
    """喂两份"旧口径"快照（weeklyClicks 里塞着 341000 的在读），聚合也不许把它算成点击。"""
    legacy = {
        "books": [{
            "name": "甲书", "author": "作者甲", "rank": 1,
            "weeklyClicks": 341000,   # 旧版本写进去的"在读冒充周点击"
            "heat": 341000,
            "collectionCount": 8000,
            "tags": ["玄幻脑洞"],
        }],
    }
    snaps = {"2026-10-24": legacy, "2026-10-25": legacy}

    monkeypatch.setattr(rank_api, "_list_history_dates", lambda *a, **k: list(snaps))
    monkeypatch.setattr(rank_api, "_read_history", lambda p, rt, g, c, d: snaps[d])
    monkeypatch.setattr(rank_api, "_save_prediction", lambda *a, **k: None)

    result = await rank_api.get_trend_analysis(
        platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻脑洞", period=7,
    )

    for day in result["daily_stats"]:
        assert day["total_clicks"] is None, f"没有周点击数据就该是 None，实际 {day['total_clicks']}"
        assert day["total_clicks"] != 341000, "在读人数不许被聚合成点击数"
    assert result["trend_summary"]["clicks_change"] is None
    assert result["prediction"]["predicted_clicks_change"] is None
    # 收藏是真实字段，照样聚合
    assert result["trend_summary"]["collections_change"] == 0


# ===== c/d/e. 两条同步通道 =====
@pytest.fixture
def channels(monkeypatch):
    """把爬虫与写库两端换掉，只验转换出来条目的字段口径。"""
    import app.services.crawler_simple as cs

    saved = {}

    async def fake_save(books):
        saved["books"] = list(books)
        return True

    class _Crawler:
        @staticmethod
        def _decrypt_text(text):
            return text or ""

    monkeypatch.setattr(RankingService, "save_books", staticmethod(fake_save))
    monkeypatch.setattr(cs, "FanqieCrawler", _Crawler)
    return cs, saved


PLAYWRIGHT_ITEM = {
    "bookId": "7629654284161780760",
    "bookName": "书A",
    "author": "作者A",
    "category": "样本自带桶",          # 与请求参数不同，用来验 e
    "read_count": "34.1万",            # 真·在读 = 341000
    "readCount": "0",                  # 该通道恒为 "0"
    "lastChapterTitle": "第425章 全员转生",
    "wordNumber": "118.7万",
    "creationStatus": "1",
}


async def test_playwright_channel_drops_hot_tag_and_fixes_fields(channels, monkeypatch):
    cs, saved = channels

    async def fake_scrape(**kw):
        return {"book_list": [dict(PLAYWRIGHT_ITEM)], "source": "playwright"}

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", fake_scrape)

    res = await RankingService.sync_with_playwright(
        rank_type="阅读榜", gender="male", category="请求参数桶",
    )
    assert res["success"] is True and res["source"] == "playwright"

    book = saved["books"][0]
    tags = json.loads(book.tags)

    # c. 不许再硬塞「热门」
    assert "热门" not in tags, f"tags 里还有编出来的「热门」: {tags}"
    # d. sub_category 不再装 lastChapter
    assert book.sub_category != book.last_chapter_title
    assert book.sub_category in (None, ""), f"sub_category 应为空（接口没给子分类），实际 {book.sub_category}"
    assert book.last_chapter_title == "第425章 全员转生", "最后章节要有自己的字段"
    # e. category 取样本自带值
    assert book.category == "样本自带桶", f"category 应取样本自带值，实际 {book.category}"
    # a. 周点击不再等于在读
    assert book.weekly_clicks == 0
    assert book.weekly_clicks != book.heat
    assert book.heat == 341000, f"在读数要如实解析 read_count，实际 {book.heat}"


async def test_fallback_channel_drops_hot_tag_and_fixes_fields(channels, monkeypatch):
    cs, saved = channels

    async def broken_scrape(**kw):
        raise RuntimeError("playwright 不可用")

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", broken_scrape)
    monkeypatch.setattr(RankingService, "_load_fanqie_real_data", staticmethod(lambda *a, **k: [{
        "id": "7629654284161780761",
        "rank": 2,
        "name": "书B",
        "author": "作者B",
        "category": "样本自带桶",
        "wordCount": "20万",
        "status": "连载中",
        "readCount": "34.1万",
        "read_count": "34.1万",
        "lastChapter": "第9章 变天",
        "description": "简介",
        "coverUrl": "",
    }]))

    res = await RankingService.sync_with_playwright(
        rank_type="阅读榜", gender="male", category="请求参数桶",
    )
    assert res["source"] == "fallback_json"

    book = saved["books"][0]
    tags = json.loads(book.tags)

    assert "热门" not in tags, f"降级通道 tags 里还有「热门」: {tags}"
    assert book.sub_category != book.last_chapter_title
    assert book.sub_category in (None, ""), f"sub_category 应为空，实际 {book.sub_category}"
    assert book.last_chapter_title == "第9章 变天"
    assert book.category == "样本自带桶"
    assert book.weekly_clicks == 0
    assert book.weekly_clicks != book.heat
    assert book.heat == 341000


# ===== 子分类/最后章节拆分本身 =====
@pytest.mark.parametrize(
    "raw_sub,raw_last,exp_sub,exp_last",
    [
        ("第425章 全员转生", None, None, "第425章 全员转生"),
        ("第二卷 收束", None, None, "第二卷 收束"),  # 卷名同样是章名形态
        ("都市高武", None, "都市高武", None),
        (None, "第9章 变天", None, "第9章 变天"),
        ("第3章 开端", "第9章 变天", None, "第9章 变天"),
        ("", "", None, None),
        (None, None, None, None),
    ],
)
def test_sub_category_never_carries_last_chapter(raw_sub, raw_last, exp_sub, exp_last):
    assert split_sub_category_and_last_chapter(raw_sub, raw_last) == (exp_sub, exp_last)


# ===== 提示词里没有数据就说没有，不塞 0 =====
@pytest.mark.parametrize("book,expected", [
    ({"heat": 341000}, "在读: 341000"),
    ({"heat": 0}, "在读: 未取到"),
    ({}, "在读: 未取到"),
    ({"heat": None}, "在读: 未取到"),
])
def test_prompt_marker_says_missing_instead_of_zero(book, expected):
    assert _format_readers(book) == expected
