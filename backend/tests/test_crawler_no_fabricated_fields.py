"""T-104：爬虫源头不许编造字段（周点击 / 「热门」标签 / 子分类错位）。

修之前（T-100 实测行号，本文件逐条钉住）：
  A. weekly_clicks 拿在读顶替
     crawler_simple.py:2365 / 2949 / 3337 / 3666 / 3930   weekly_clicks=<在读数>
  B. 纯倍数编造（连"读出真数"都不是）
     :623  tickets * 10      :748  score // 100
     :4002 readers * 1000    :4060 readers * 10000
  C. 硬塞「热门」标签
     :626 / :751 / :2368 / :2957 / :3346 / :3936 / :4063  tags=[category, "热门"]
  D. 子分类错位
     :3923 / :3333 / :2946 / :3656  sub_category=lastChapter
     ranking_scheduler.py:96        直接透传 book_data.sub_category

平台到底有没有"周点击"？没有证据（T-100 已用键名清单证明）。
所以口径与 api/ranking.py 的 weeklyClicks=None 一致：未知就是 None，
落库时由 RankingBook 的数值解析器归一成 0（列是 INTEGER DEFAULT 0）。

全部用例用假响应/假样本驱动：不联网、不碰生产库。
反向验证（f）的手法：把任一处改回去（例如 Qimao 的 readers * 10000），
本文件 test_a2 与 test_b 立刻变红——见 T-104 报告的实测输出。
"""
import json
import re
from pathlib import Path

import pytest

import app.services.crawler_simple as cs
from app.services.crawler_simple import (
    BookInfo,
    FanqieCrawler,
)
from app.services.ranking_scheduler import RankingScheduler

READERS = 12345
CHAPTER = "第425章 全员转生"
MSG = "未知就该是 None/0，不许等于在读数，也不许等于任何倍数"
TASK = {"category_name": "玄幻脑洞", "rank_type": "阅读榜", "gender": "male"}
CRAWLER_SRC = Path(cs.__file__).read_text(encoding="utf-8")


# ----------------------------------------------------------------------
# 假响应 / 假样本
# ----------------------------------------------------------------------
class _FakeResponse:
    """httpx.Response 的最小替身：status_code / text / json()。"""

    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        # _risk_feedback 要求 body 长度 > 100 才算健康
        self.text = json.dumps(payload, ensure_ascii=False) + " " * 200

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload):
        self._payload = payload
        self.calls = 0

    async def get(self, *args, **kwargs):
        self.calls += 1
        return _FakeResponse(self._payload)


def _json_api_payload(readers=READERS, chapter=CHAPTER):
    """番茄 JSON API 榜单响应的假样本（键名照实测：read_count / lastChapterTitle）。"""
    return {
        "code": 0,
        "data": {
            "book_list": [{
                "bookId": "7001",
                "bookName": "样本书",
                "author": "样本作者",
                "abstract": "样本简介",
                "thumbUri": "",
                "read_count": str(readers),
                "wordNumber": "20万",
                "creationStatus": "1",
                "lastChapterTitle": chapter,
                "currentPos": 1,
                "rankPosDiff": 2,
            }]
        },
    }


def _fast_item(readers=READERS, chapter=CHAPTER, category="玄幻脑洞"):
    """Playwright 拦截到的书单样本（快速通道吃的就是这个形状）。"""
    return {
        "bookId": "7001",
        "bookName": "样本书",
        "author": "样本作者",
        "thumbUri": "",
        "read_count": str(readers),
        "wordNumber": "20万",
        "creationStatus": "1",
        "lastChapterTitle": chapter,
        "currentPos": 1,
        "rankPosDiff": 2,
        "category": category,
    }


@pytest.fixture(scope="module")
def fanqie():
    return FanqieCrawler()


async def _fetch_json_api(crawler, monkeypatch, payload):
    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(crawler, "_risk_backoff", _noop)
    monkeypatch.setattr(crawler, "client", _FakeClient(payload), raising=False)
    return await crawler._fetch_ranking_via_json_api("male", "2", 1, "玄幻脑洞")


async def _fetch_fast(crawler, monkeypatch, item):
    async def _scrape(**kwargs):
        return {"book_list": [dict(item)], "source": "playwright"}

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", _scrape)
    monkeypatch.setattr(crawler, "ensure_mapping_fresh", _noop)
    monkeypatch.setattr(crawler, "_adjudicate_mapping_suspects", _noop)
    return await crawler.get_ranking_fast(
        rank_type="阅读榜", gender="male", category="玄幻脑洞"
    )


def _bookinfo(**kw) -> BookInfo:
    base = dict(
        id="fanqie_7001", rank=1, name="样本书", author="样本作者",
        category="玄幻脑洞", sub_category=None, words=200000, status="连载中",
        platform="fanqie", heat=READERS, heat_trend="stable",
        weekly_clicks=None, collection_count=0, rating=0.0,
        tags=["玄幻脑洞"], description=None, cover_url=None,
    )
    base.update(kw)
    return BookInfo(**base)


# ======================================================================
# a. readers=12345 ⇒ weekly_clicks 既不是在读，也不是任何倍数
# ======================================================================
async def test_a_json_api_channel_never_turns_readers_into_weekly_clicks(fanqie, monkeypatch):
    books = await _fetch_json_api(fanqie, monkeypatch, _json_api_payload())
    assert books, "假响应应能解析出一本书"

    book = books[0]
    assert book.heat == READERS, f"真·在读要如实解析 read_count，实际 {book.heat}"
    assert book.weekly_clicks is None, f"{MSG}，实际 {book.weekly_clicks}"
    for factor in (1, 10, 100, 1000, 10000):
        assert book.weekly_clicks != READERS * factor, f"weekly_clicks 竟等于 {READERS}x{factor}"


async def test_a_fast_channel_never_turns_readers_into_weekly_clicks(fanqie, monkeypatch):
    books = await _fetch_fast(fanqie, monkeypatch, _fast_item())
    assert books, "假拦截数据应能解析出一本书"

    book = books[0]
    assert book.heat == READERS
    assert book.weekly_clicks is None, f"{MSG}，实际 {book.weekly_clicks}"
    for factor in (1, 1000, 10000):
        assert book.weekly_clicks != READERS * factor


def test_a2_simulated_boards_are_gone_not_just_zeroed():
    """T-107：那四块硬编码书单不是"把派生值清零"，是整块下线。

    原来这条用例跑的是起点/晋江/飞卢/七猫的 get_ranking；那四家一次网络请求都没有，
    书单是源码里写死的常量，产品面已整块下线（用户裁定 A：只留真采集的番茄）。
    所以这条棘轮改成：那四个类与它们书单里的标志性书名都不许再出现。
    """
    for cls in ("QidianCrawler", "JJWXCCrawler", "FeiluCrawler", "QimaoCrawler"):
        assert not re.search(rf"^class\s+{cls}\b", CRAWLER_SRC, re.M), f"{cls} 又回来了"
    for title in ("宿命之环", "偷偷藏不住", "都市之最强狂兵", "天命神尊"):
        assert title not in CRAWLER_SRC, f"模拟书单里的《{title}》又回到源码里了"


# ======================================================================
# b. 源码棘轮：crawler_simple 里所有 weekly_clicks 赋值只能是 None
# ======================================================================
def test_b_every_weekly_clicks_assignment_in_crawler_source_is_none():
    offenders = []
    for lineno, line in enumerate(CRAWLER_SRC.splitlines(), 1):
        if "weekly_clicks" not in line:
            continue
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith("weekly_clicks:"):
            continue
        m = re.search(r"weekly_clicks\s*=\s*([^#]+)", line)
        if not m:
            continue
        rhs = m.group(1).strip().rstrip(",").strip()
        if rhs != "None":
            offenders.append((lineno, rhs))
    assert not offenders, f"这些地方还在编 weekly_clicks：{offenders}"


# ======================================================================
# c. tags 只含真实分类，不许硬塞「热门」
# ======================================================================
async def test_c_tags_have_no_fabricated_hot_label(fanqie, monkeypatch):
    json_api_books = await _fetch_json_api(fanqie, monkeypatch, _json_api_payload())
    fast_books = await _fetch_fast(fanqie, monkeypatch, _fast_item())

    for books in (json_api_books, fast_books):
        assert books
        for b in books:
            assert "热门" not in b.tags, f"tags 里还有编出来的「热门」: {b.tags}"
            if b.tags:
                assert set(b.tags) <= {"玄幻脑洞"}, f"tags 只该有真实分类，实际 {b.tags}"

    assert '"热门"' not in CRAWLER_SRC, "源码里还留着硬塞的「热门」"


# ======================================================================
# d. sub_category 不等于 lastChapter（章名有自己的字段）
# ======================================================================
async def test_d_sub_category_never_carries_last_chapter(fanqie, monkeypatch):
    json_api_books = await _fetch_json_api(fanqie, monkeypatch, _json_api_payload())
    fast_books = await _fetch_fast(fanqie, monkeypatch, _fast_item())

    for books in (json_api_books, fast_books):
        assert books
        book = books[0]
        assert book.sub_category != CHAPTER, f"sub_category 又装章名了：{book.sub_category}"
        assert book.sub_category in (None, ""), f"接口没给子分类，应为空，实际 {book.sub_category}"
        assert book.last_chapter_title == CHAPTER, (
            f"最后章节要有自己的字段，实际 {book.last_chapter_title}"
        )


def test_d_fallback_json_channel_splits_last_chapter(monkeypatch):
    from app.services.ranking_service import RankingService

    monkeypatch.setattr(
        RankingService, "_load_fanqie_real_data",
        staticmethod(lambda *a, **k: [{
            "id": "7002", "rank": 2, "name": "书B", "author": "作者B",
            "category": "玄幻脑洞", "wordCount": "20万", "status": "连载中",
            "readCount": str(READERS), "lastChapter": CHAPTER,
            "description": "简介", "coverUrl": "",
        }]),
    )
    books = FanqieCrawler()._get_fallback_data("阅读榜", "male", "玄幻脑洞")
    assert books, "降级快照应能转换出书"
    book = books[0]
    assert book.sub_category != CHAPTER
    assert book.last_chapter_title == CHAPTER
    assert book.weekly_clicks is None


# ======================================================================
# e. ranking_scheduler 透传不再把章名塞进 sub_category
# ======================================================================
def test_e_scheduler_never_passes_chapter_title_into_sub_category():
    misaligned = _bookinfo(sub_category=CHAPTER)
    rb = RankingScheduler._bookinfo_to_ranking_books([misaligned], TASK, "fanqie")[0]
    assert rb.sub_category != CHAPTER, f"章名又被透传进 sub_category：{rb.sub_category}"
    assert rb.sub_category in (None, ""), f"sub_category 该是空，实际 {rb.sub_category}"
    assert rb.last_chapter_title == CHAPTER

    # 真·子分类必须原样留住（别把好数据一起清了）
    real = _bookinfo(sub_category="都市高武")
    rb2 = RankingScheduler._bookinfo_to_ranking_books([real], TASK, "fanqie")[0]
    assert rb2.sub_category == "都市高武"
    assert rb2.last_chapter_title in (None, "")


# ======================================================================
# a 的落库口径：None（未知）→ 0，绝不会变成在读数或任何倍数
# ======================================================================
def test_weekly_clicks_lands_as_unknown_never_as_readers():
    rb = RankingScheduler._bookinfo_to_ranking_books(
        [_bookinfo(heat=READERS, weekly_clicks=None)], TASK, "fanqie"
    )[0]
    # RankingBook 的数值解析器把 None 归一成 0（列是 INTEGER DEFAULT 0），
    # 而 api/ranking.py 对外本来就说 weeklyClicks=None——两头都不撒谎。
    assert rb.weekly_clicks == 0, f"落库值应为 0（未知），实际 {rb.weekly_clicks}"
    assert rb.weekly_clicks != READERS
    for factor in (10, 100, 1000, 10000):
        assert rb.weekly_clicks != READERS * factor
    assert rb.heat == READERS, "真·在读仍要如实落在 heat 上"
