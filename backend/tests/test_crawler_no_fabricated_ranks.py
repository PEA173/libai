"""T-106：收藏数/评分/热度/连载状态，一律不许用名次、倍数、上限算出来。

修之前（T-104 实测行号，改后行号；本文件逐条钉住）：
  A. 收藏数倍数编造
     :634 tickets*5    :760 score//200    :4031 readers*500    :4090 readers*5000
  B. 评分按名次算
     :635 8.5+(20-idx)*0.05  :761 8.8+…*0.03  :4032 8.0+…*0.1  :4091 8.3+…*0.07
     :2349 8.0+max(0,(20-rank))*0.05（缺分时按名次补一个）
  C. 热度是除出来的，还被 100 上限削值
     :630 min(tickets//1000,100)  :756 min(score//100000,100)
     :4027 min(readers//50,100)   :4086 min(readers//100,100)
  D. 连载状态按名次编 / 缺值臆断
     :628 "完本" if idx>10 else "连载中"（:754 idx>8、:4084 idx>15）
     :2962/:3682 "连载中" if raw=="1" else "已完结"（缺值 → "已完结"）
  E. 整本书消失
     :2344 read_count=int(...) 遇 "34.1万" 抛 ValueError，被单本 except 吞掉

判定规则（本文件就是它的执行体）：
  · 原始响应里找不到同名/同义字段 ⇒ 不许凑一个"看起来合理"的数，写 None；
  · 真实值（如番茄的 read_count=在读）⇒ 原样保留；
  · 落库边界（RankingBook）没有 nullable 列，None 在那里归一成 0/0.0/"未知"。

全部用例用假响应/假样本驱动：不联网、不碰生产库。
反向验证（g）：把 collection_count=tickets*5 与 rating=8.5+(20-idx)*0.05 改回去，
本文件 test_a / test_b 立刻变红——见 T-106 报告里的实测输出。
"""
import json
import re
from pathlib import Path

import pytest

import app.services.crawler_simple as cs
from app.services.crawler_simple import (
    UNKNOWN_STATUS,
    BookInfo,
    FanqieCrawler,
)
from app.services.ranking_scheduler import RankingScheduler

SRC = Path(cs.__file__).read_text(encoding="utf-8")
TASK = {"category_name": "玄幻脑洞", "rank_type": "阅读榜", "gender": "male"}
# T-107：那四块硬编码样例书单（起点/晋江/飞卢/七猫）已整块下线，
# 本文件只保留源码级棘轮 + 番茄真链路的断言。


# ----------------------------------------------------------------------
# 假响应 / 假样本
# ----------------------------------------------------------------------
class _FakeResponse:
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

    async def get(self, *args, **kwargs):
        return _FakeResponse(self._payload)


def _json_api_payload(items):
    return {"code": 0, "data": {"book_list": items}}


def _json_api_item(**kw):
    base = {
        "bookId": "7001",
        "bookName": "样本书",
        "author": "样本作者",
        "abstract": "样本简介",
        "thumbUri": "",
        "read_count": "341000",
        "wordNumber": "20万",
        "currentPos": 1,
    }
    base.update(kw)
    return base


def _snssdk_payload(items):
    return {"code": 0, "data": {"data": items, "has_more": "0"}}


def _snssdk_item(**kw):
    base = {
        "book_id": "7001",
        "book_name": "样本书",
        "abstract": "样本简介",
        "thumb_url": "",
        "read_count": "341000",
        "word_count": "200000",
    }
    base.update(kw)
    return base


@pytest.fixture(scope="module")
def fanqie():
    return FanqieCrawler()


async def _fetch_json_api(crawler, monkeypatch, payload):
    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(crawler, "_risk_backoff", _noop)
    monkeypatch.setattr(crawler, "client", _FakeClient(payload), raising=False)
    return await crawler._fetch_ranking_via_json_api("male", "2", 1, "请求参数桶")


async def _fetch_snssdk(crawler, monkeypatch, payload):
    async def _authors(ids, names):
        return {}

    monkeypatch.setattr(crawler, "_batch_fetch_authors_snssdk", _authors)
    monkeypatch.setattr(crawler, "client", _FakeClient(payload), raising=False)
    return await crawler._fetch_ranking_via_snssdk_api(
        "male", "2", 1, "请求参数桶", rank_list_type="阅读榜"
    )


def _bookinfo(**kw) -> BookInfo:
    base = dict(
        id="fanqie_7001", rank=1, name="样本书", author="样本作者",
        category="玄幻脑洞", sub_category=None, words=200000, status="连载中",
        platform="fanqie", heat=341000, heat_trend="stable",
        weekly_clicks=None, collection_count=None, rating=None,
        tags=["玄幻脑洞"], description=None, cover_url=None,
    )
    base.update(kw)
    return BookInfo(**base)


# ======================================================================
# a. （T-107 已下线）四块硬编码书单的派生值断言
#     书单本体已删，相关断言由 tests/test_t107_simulated_boards_revoked.py 的
#     源码棘轮接管（断言那四个类与标志性书名都不许回来）。
# ======================================================================


# ======================================================================
# b. 源码棘轮：四个字段的赋值里不许出现派生运算
# ======================================================================
RATCHET_FIELDS = ("heat", "collection_count", "rating", "status")
RATCHET_FORBIDDEN = ("*", "//", "min(", "max(")
# 允许的例外：没有。这四行是唯一允许它们的形状——
#   heat=None / heat=<原始字段> / collection_count=0 / rating=<解析器> / status=<映射器>
_ASSIGN_RE = re.compile(r"^\s*(heat|collection_count|rating|status)\s*=\s*(.+?)\s*,?\s*$")


def _derivation_offenders(src: str):
    """返回 [(行号, 行内容)]：这四个字段的赋值右侧出现了派生运算。"""
    offenders = []
    for lineno, raw in enumerate(src.splitlines(), 1):
        line = raw.split("#", 1)[0]  # 注释不算
        m = _ASSIGN_RE.match(line)
        if not m:
            continue
        rhs = m.group(2)
        if any(token in rhs for token in RATCHET_FORBIDDEN):
            offenders.append((lineno, raw.strip()))
    return offenders


def test_b_no_derivation_in_four_field_assignments():
    offenders = _derivation_offenders(SRC)
    assert not offenders, (
        "这四个字段的赋值里又出现派生运算（*、//、min(、max(）——"
        f"没有平台数据就写 None，别凑一个看起来合理的数：{offenders}"
    )


def test_b2_old_formulas_are_gone():
    # 注释里写"历史公式"是文档，不算代码；先剔除注释再查
    code = "\n".join(line.split("#", 1)[0] for line in SRC.splitlines())
    for bad in (
        "tickets * 5", "score // 200", "readers * 500", "readers * 5000",
        "min(tickets // 1000, 100)", "min(score // 100000, 100)",
        "min(readers // 50, 100)", "min(readers // 100, 100)",
        "8.5 + (20 - idx) * 0.05", "8.8 + (20 - idx) * 0.03",
        "8.0 + (20 - idx) * 0.1", "8.3 + (20 - idx) * 0.07",
        "max(0, (20 - rank)) * 0.05",
        '"完本" if idx > ',   # 按名次编连载状态
        '"爽文"',              # 硬塞标签（性质同 T-104 清掉的「热门」）
    ):
        assert bad not in code, f"源码里还有编造式：{bad}"


def test_b3_ratchet_actually_bites():
    """(b) 不是空转：喂一段旧公式进去，必须被抓出来。"""
    fake = (
        "                collection_count=tickets * 5,\n"
        "                rating=8.5 + (20 - idx) * 0.05,\n"
        "                heat=min(tickets // 1000, 100),\n"
        "                status=_status_from_raw(raw),\n"
        "                # collection_count=tickets * 5  ← 注释不算\n"
    )
    found = _derivation_offenders(fake)
    assert [lineno for lineno, _ in found] == [1, 2, 3], found


# ======================================================================
# c. status：平台不给就是"未知"，不是"已完结"；名次不影响状态
# ======================================================================
async def test_c_status_is_unknown_when_platform_omits_it(fanqie, monkeypatch):
    books = await _fetch_json_api(
        fanqie, monkeypatch,
        _json_api_payload([
            _json_api_item(bookId="7001", currentPos=1),          # 名次很靠前
            _json_api_item(bookId="7002", currentPos=20),         # 名次很靠后
        ]),
    )
    assert len(books) == 2
    for b in books:
        assert b.status == UNKNOWN_STATUS, f"缺 creationStatus 时应为「未知」，实际 {b.status}"
        assert b.status != "已完结", "缺值不许判成已完结"
        assert b.status != "连载中", "缺值不许判成连载中"
    assert len({b.status for b in books}) == 1, "名次不该影响状态"


@pytest.mark.parametrize("raw,expected", [("1", "连载中"), ("0", "已完结")])
async def test_c_status_maps_platform_value(fanqie, monkeypatch, raw, expected):
    books = await _fetch_json_api(
        fanqie, monkeypatch,
        _json_api_payload([_json_api_item(creationStatus=raw)]),
    )
    assert books and books[0].status == expected


# ======================================================================
# d. read_count="34.1万" ⇒ 书仍然存在，且解析成 341000
# ======================================================================
async def test_d_human_readable_read_count_does_not_lose_the_book(fanqie, monkeypatch):
    books = await _fetch_snssdk(
        fanqie, monkeypatch,
        _snssdk_payload([
            _snssdk_item(book_id="7001", book_name="甲书", read_count="34.1万"),
            _snssdk_item(book_id="7002", book_name="乙书", read_count="读不出来"),  # 脏值
            _snssdk_item(book_id="7003", book_name="丙书", read_count=None),  # 缺字段
        ]),
    )
    assert books is not None, "一整个分类都不许因为字段解析失败而消失"
    assert [b.name for b in books] == ["甲书", "乙书", "丙书"], (
        f"有书被单本 except 吞掉了：{[b.name for b in books]}"
    )
    by_name = {b.name: b for b in books}
    assert by_name["甲书"].heat == 341000, f'"34.1万" 应解析成 341000，实际 {by_name["甲书"].heat}'
    # 读不出来就是未知（0 = 平台没给），不是编出来的数
    assert by_name["乙书"].heat == 0
    assert by_name["丙书"].heat == 0


# ======================================================================
# e. tags 不含「爽文」；category 优先样本自带值
# ======================================================================
async def test_e_tags_and_category(fanqie, monkeypatch):
    books = await _fetch_snssdk(
        fanqie, monkeypatch,
        _snssdk_payload([_snssdk_item(category="样本自带桶")]),
    )
    book = books[0]
    assert book.category == "样本自带桶", f"category 应优先样本自带值，实际 {book.category}"
    assert book.tags == ["样本自带桶"], f"tags 应跟着真实分类，实际 {book.tags}"
    assert "爽文" not in book.tags




# ======================================================================
# f. （T-107 已下线）合成 book_id
#     _synthetic_book_id 只服务于那四个没有平台 id 的模拟爬虫，已随它们一起删除。
# ======================================================================


# ======================================================================
# 落库边界：None（未知）落到非空列时归一成 0 / "未知"，不会变成编造值
# ======================================================================
def test_unknown_values_normalize_at_db_boundary():
    book = _bookinfo(heat=None, collection_count=None, rating=None, status=None, heat_trend=None)
    rb = RankingScheduler._bookinfo_to_ranking_books([book], TASK, "fanqie")[0]
    assert rb.heat == 0, "未知热度落库为 0（界面显示「平台未提供」），不是编出来的数"
    assert rb.collection_count == 0
    assert rb.rating == 0.0, "未知评分落库为 0.0，界面不显示成 0 分"
    assert rb.status == UNKNOWN_STATUS, f"未知状态落库为「未知」，实际 {rb.status}"
    assert rb.heat_trend == "stable", "无涨跌信号落成 schema 的 stable（不是编出来的 up）"


def test_real_values_survive_at_db_boundary():
    book = _bookinfo(heat=341000, status="连载中", rating=8.9, collection_count=1234)
    rb = RankingScheduler._bookinfo_to_ranking_books([book], TASK, "fanqie")[0]
    assert rb.heat == 341000, "真·在读必须原样保留"
    assert rb.status == "连载中"
    assert rb.rating == 8.9, "平台真给了评分就保留，不许清零"
    assert rb.collection_count == 1234
