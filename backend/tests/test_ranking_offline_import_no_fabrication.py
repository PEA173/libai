"""T-096：「离线导入」这条路径不许再编造数字与标签。

修之前 backend/app/api/ranking.py 的 _import_fallback_to_db 拿同一个 readCount 一式三份：

    heat              = readCount
    weekly_clicks     = readCount          # 周点击 ≠ 在读
    collection_count  = readCount // 2     # 就是被删掉的 heat//2
    rating            = 8.0 + (20-名次)*0.05
    tags              = [category, "热门"]

而 readCount 在实时接口通道里**恒为 "0"**（真·在读是 read_count，见
ranking_service.py V22.10 注释），于是卡片上是「0 收藏 / 8.x 分 / 每本书都热门」，
三个数全是编的。下面每条断言都对着一个具体编造方式。
"""
import json

import pytest

from app.api.ranking import _import_fallback_to_db
from app.services.ranking_service import RankingService

CATEGORY = "玄幻脑洞"

# 一条真实的离线快照样本（字段与 ui-frontend/src/data/fanqieRealData.json 一致），
# 唯一改动：readCount 写成 "0"（实时通道里它就恒为 "0"），真·在读放在 read_count。
OFFLINE_SAMPLE = [
    {
        "id": "7629654284161780760",
        "rank": 3,
        "name": "带着农场回大明",
        "author": "作者甲",
        "wordCount": "118.7万",
        "status": "连载中",
        "readCount": "0",
        "read_count": "68.2万",
        "rankChange": 2,
        "lastChapter": "第425章 全员",
        "description": "简介",
        "coverUrl": "",
    },
    {
        "id": "7629654284161780761",
        "rank": 9,
        "name": "第二本",
        "author": "作者乙",
        "wordCount": "20万",
        "status": "连载中",
        "readCount": "3.5万",
        "rankChange": 0,
        "lastChapter": "第1章",
        "description": "简介2",
        "coverUrl": "",
    },
]


@pytest.fixture
def harness(monkeypatch):
    """把「读快照」和「写库」两端的 IO 换掉，只验转换出来的字段。"""
    state = {"raw": [], "saved": []}

    async def fake_save_books(books):
        state["saved"] = list(books)
        return True

    def fake_load(rank_type, gender, category):
        return state["raw"]

    monkeypatch.setattr(RankingService, "save_books", staticmethod(fake_save_books))
    monkeypatch.setattr(RankingService, "_load_fanqie_real_data", staticmethod(fake_load))
    return state


async def _import(harness, items):
    harness["raw"] = items
    total = await _import_fallback_to_db("阅读榜", "male", CATEGORY)
    return total, harness["saved"]


async def test_offline_import_does_not_fabricate_numbers(harness):
    total, books = await _import(harness, OFFLINE_SAMPLE)
    assert total == 2 and len(books) == 2
    book = books[0]

    # heat 取真·在读数（read_count 优先），不是 readCount 的 "0"
    assert book.heat == 682000, f"heat 应取 read_count=68.2万，实际 {book.heat}"
    # weekly_clicks 不许再用在读顶替
    assert book.weekly_clicks == 0
    assert book.weekly_clicks != book.heat
    # collection_count 不许再是 heat//2
    assert book.collection_count == 0
    assert book.collection_count != book.heat // 2
    # rating 不许再由名次算出来（rank=3 → 老公式 8.85）
    assert book.rating in (0, 0.0, None), f"rating 应为 0/None，实际 {book.rating}"
    assert book.rating != 8.0 + max(0, (20 - 3)) * 0.05
    # tags 只留真实分类，不硬塞「热门」
    tags = json.loads(book.tags)
    assert "热门" not in tags
    assert tags == [CATEGORY]


async def test_no_book_in_batch_is_labelled_hot(harness):
    """整批都不许出现「热门」标签（老实现是每本都塞）。"""
    _, books = await _import(harness, OFFLINE_SAMPLE)
    for book in books:
        assert "热门" not in json.loads(book.tags), f"{book.name} 被硬塞了热门标签"


@pytest.mark.parametrize(
    "item,expected",
    [
        ({"read_count": "68.2万", "popularity": "1万", "readCount": "9万"}, 682000),
        ({"popularity": "12.5万", "readCount": "9万"}, 125000),
        ({"readCount": "3.5万"}, 35000),
        ({"readCount": "0", "read_count": "0"}, 0),
        ({}, 0),
        ({"readCount": ""}, 0),
    ],
)
def test_read_count_priority_matches_ranking_service(item, expected):
    """与 ranking_service.py 同一优先级：read_count → popularity → readCount，取不到就是 0。"""
    assert RankingService._read_count_from_item(item) == expected


async def test_missing_read_count_stays_zero_not_invented(harness):
    """一点在读数都没有时 heat=0（前端据此显示「未取到在读」并不发徽章），不许编。"""
    _, books = await _import(harness, [{
        "id": "1", "rank": 1, "name": "无在读", "author": "作者丙",
        "wordCount": "1万", "status": "连载中", "readCount": "0",
    }])
    book = books[0]
    assert book.heat == 0
    assert book.weekly_clicks == 0
    assert book.collection_count == 0
    assert book.rating in (0, 0.0, None)
