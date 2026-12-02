"""T-202：番茄榜单灌池 + 指纹探测（不靠"猜更新时间"）。

背景（2026-10-29 实测）：
  * 榜单接口 https://fanqienovel.com/api/rank/category/list 返回的字段里**没有**
    "榜单自身的更新时间"，只有每本书的 lastChapterUpdateTime ⇒ 无法用字段判断榜刷没刷；
  * 社区同类工具（FanqieAllRankTracker）所谓"每天 8 点自动更新"讲的是它自己的抓取时钟；
  * 所以这里用**指纹探测**：定时拉头部（limit=5），比对"前 5 名 bookId 序列 + 各自
    read_count"，变了才算新快照，没变只更新 last_checked_at。

真样本：tests/fixtures/fanqie_rank_api_male_reading_257.json
  抓取时间 2026-10-29 08:48（男频 / 阅读榜 / 玄幻脑洞 category_id=257，带真实 Cookie），
  原样保存的接口响应（30 本，20 个字段/本），**不现场联网**。
  样本里 read_count="1935584" 而 readCount="0" —— 后者恒为 0，拿它算热度或指纹都会永远不动。

全部用例用 tmp_path 里的临时 sqlite，不碰生产库（conftest 也有生产库熔断）。
"""
from __future__ import annotations

import copy
import json
import sqlite3
import time
from pathlib import Path

import pytest

import app.services.crawler_simple as cs
import app.services.ranking_service as ranking_service
from app.api.ranking import get_ranking_sync_status
from app.services.ranking_scheduler import ranking_scheduler
from app.services.ranking_service import (
    PROBE_BOARDS,
    RankingService,
    board_fingerprint,
    build_sync_status,
    get_board_state,
    probe_and_sync_board,
    record_snapshot,
    run_probe_cycle,
)

FIXTURE = Path(__file__).parent / "fixtures" / "fanqie_rank_api_male_reading_257.json"
BOARD = {"platform": "fanqie", "gender": "male", "rank_type": "阅读榜", "category": "玄幻脑洞"}


# ============================ 公共装置 ============================
@pytest.fixture
def raw_items():
    """真实响应里的 30 条原始条目（逐字未改）。"""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data["data"]["book_list"]


@pytest.fixture
async def crawler_db(tmp_path, monkeypatch):
    """把 ranking 用到的 crawler 库与同步状态文件指到 tmp（不碰生产库）。

    表结构用生产自己的 init_crawler_tables() 建，测的才是真 schema；
    指纹/时间那几个列由 ranking_service.ensure_snapshot_schema() 自己补（幂等自愈）。
    """
    from app.core import paths
    from app.core.database import init_crawler_tables

    db_path = tmp_path / "crawler.db"
    db_path.touch()  # 先占位，避免 init_crawler_tables 走"从 app.db 迁移"分支
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db_path)
    monkeypatch.setattr(ranking_scheduler, "SYNC_STATE_FILE", tmp_path / "ranking_sync_state.json")
    ranking_scheduler.last_sync_attempt_at = None
    ranking_scheduler.last_sync_success_at = None
    ranking_scheduler.last_sync_error = None
    ranking_scheduler.last_sync_error_at = None
    ranking_scheduler.consecutive_failures = 0
    await init_crawler_tables()
    return db_path


def _patch_scrape(monkeypatch, provider):
    """把抓取端换成"按 limit 供货"的假接口（不联网）。provider(limit) -> list。"""

    async def _fake_scrape(**kwargs):
        limit = int(kwargs.get("limit") or 30)
        items = provider(limit)
        if isinstance(items, Exception):
            raise items
        return {"book_list": items, "source": "api_direct"}

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", _fake_scrape)


def _rows(db_path, sql, params=()):
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def _scalar(db_path, sql, params=()):
    rows = _rows(db_path, sql, params)
    return rows[0][0] if rows else None


def _rekey(items, token):
    """给一批真实条目换一组 bookId（测试内构造"另一份榜单"，不动真实字段含义）。"""
    out = []
    for position, item in enumerate(items, 1):
        clone = copy.deepcopy(item)
        clone["bookId"] = f"{token}{position:04d}"
        out.append(clone)
    return out


# ============================ a. 抓取解析 ============================
async def test_a_parse_real_sample_yields_full_fields_and_correct_chinese(
    crawler_db, raw_items, monkeypatch
):
    """真实样本 → 30 本入库，字段齐全，中文是解密后的正确汉字（不是乱码/占位符）。"""
    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])

    result = await probe_and_sync_board(**BOARD)
    assert result["error"] is None, result
    assert result["source"] == "api_direct"
    assert result["books_count"] == 30

    books = await RankingService.get_books("fanqie", "阅读榜", "male", "玄幻脑洞", limit=30)
    assert len(books) == 30, f"应落 30 本，实际 {len(books)}"

    top = books[0]
    # 中文正确：静态字体表解密出的真汉字（接口原始字节里是 PUA 区私用字符）
    assert top.name == "这个游戏不对劲，我挖矿成神！", top.name
    assert top.author == "道不易", top.author
    assert not any(0xE000 <= ord(ch) <= 0xF8FF for ch in top.name), "书名里还残留 PUA 字符"
    # 字段齐全（都是接口原样给的）
    assert top.book_id == "fanqie_7590221243043826712"
    assert top.words == 2210470
    assert top.last_chapter_title == "第1017章 我不去"
    assert top.rank == 1
    assert top.rank_pos_diff == 0
    assert top.status == "连载中"
    assert "修仙" not in top.name  # 防"串行"：不是别本的字段


# ============================ b. read_count 取对 ============================
async def test_b_uses_real_read_count_not_readCount(crawler_db, raw_items, monkeypatch):
    """样本里 readCount="0"、read_count="1935584" ⇒ 落库必须是后者。"""
    first = raw_items[0]
    assert first["readCount"] == "0", "样本前提变了：readCount 不再是 0"
    assert first["read_count"] == "1935584", "样本前提变了：read_count 不再是 1935584"

    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])
    await probe_and_sync_board(**BOARD)

    heat = _scalar(
        crawler_db,
        "SELECT heat FROM ranking_books WHERE platform=? AND rank_type=? AND gender=? AND book_id=?",
        ("fanqie", "阅读榜", "male", "fanqie_7590221243043826712"),
    )
    assert heat == 1935584, f"在读数应为接口 read_count=1935584，实际 {heat}"


# ============================ c. 幂等 ============================
async def test_c_same_fingerprint_twice_writes_one_snapshot(crawler_db, raw_items, monkeypatch):
    """同一指纹连跑两次（第二次强制全量）⇒ 快照只 1 条，last_checked_at 更新。

    反向验证：把 record_snapshot 里的指纹去重去掉 ⇒ 这里会查出 2 条快照，本用例红。
    """
    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])

    first = await probe_and_sync_board(**BOARD, force_full=True)
    assert first["wrote_snapshot"] is True
    state_1 = await get_board_state("fanqie", "male", "阅读榜", "玄幻脑洞")

    time.sleep(0.05)
    second = await probe_and_sync_board(**BOARD, force_full=True)
    assert second["wrote_snapshot"] is False
    assert second["snapshot_reason"] == "duplicate_fingerprint"
    assert second["fingerprint"] == first["fingerprint"]

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == 1
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 30

    state_2 = await get_board_state("fanqie", "male", "阅读榜", "玄幻脑洞")
    assert str(state_2["last_checked_at"]) > str(state_1["last_checked_at"]), "第二次探测也要更新时间"


# ============================ d. 指纹变化 ============================
async def test_d_fingerprint_change_writes_new_snapshot_and_overwrites_board(
    crawler_db, raw_items, monkeypatch
):
    """头部指纹变了 ⇒ 新增快照 + ranking_books 覆盖为最新（旧书不留）。"""
    v1 = _rekey(raw_items, "A")
    v2 = _rekey(raw_items, "B")

    _patch_scrape(monkeypatch, lambda limit: v1[:limit])
    first = await probe_and_sync_board(**BOARD)
    assert first["wrote_snapshot"] is True

    # v2：头部换人 + 在读数也变了（两道信号都动）
    v2[0]["read_count"] = str(int(v2[0]["read_count"]) + 100)
    _patch_scrape(monkeypatch, lambda limit: v2[:limit])
    second = await probe_and_sync_board(**BOARD)

    assert second["changed"] is True
    assert second["wrote_snapshot"] is True
    assert second["fingerprint"] != first["fingerprint"]
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == 2

    # 当前榜被覆盖成 v2：v1 的第一名不能还留在库里
    ids = {r[0] for r in _rows(crawler_db, "SELECT book_id FROM ranking_books")}
    assert "fanqie_B0001" in ids
    assert "fanqie_A0001" not in ids
    assert len(ids) == 30


# ============================ e. 抓取失败 ============================
async def test_e_fetch_failure_records_error_and_writes_nothing(
    crawler_db, raw_items, monkeypatch
):
    """抓取失败 ⇒ 不写快照、last_sync_error 有值、books_count 不变。"""
    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])
    ok = await probe_and_sync_board(**BOARD)
    assert ok["wrote_snapshot"] is True
    books_before = _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_books")
    snaps_before = _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots")

    # 头部探测就失败
    _patch_scrape(monkeypatch, lambda limit: RuntimeError("connection reset by peer"))
    failed = await probe_and_sync_board(**BOARD)

    assert failed["error"] and "connection reset" in failed["error"]
    assert failed["wrote_snapshot"] is False
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_books") == books_before
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == snaps_before

    state = await get_board_state("fanqie", "male", "阅读榜", "玄幻脑洞")
    assert state["last_error"], "失败必须留下 last_sync_error"
    assert state["consecutive_failures"] == 1

    status = await build_sync_status("fanqie")
    assert status["books_count"] == books_before, "失败时 books_count 不许变"


# ============================ f. sync-status 字段真实 ============================
async def test_f_sync_status_reports_real_fields_on_success_and_failure(
    crawler_db, raw_items, monkeypatch
):
    """成功一次 → last_sync_at/snapshot_at/fingerprint 都有值；失败 → last_sync_error 有值。"""
    monkeypatch.setattr(ranking_service, "PROBE_BOARDS", (BOARD,))
    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])

    ok = await ranking_scheduler.probe_and_sync()
    assert ok["success"] is True

    status = await get_ranking_sync_status(platform="fanqie")
    assert status.last_sync_at, "成功一次后必须有 last_sync_at"
    assert status.snapshot_at and status.fingerprint
    assert status.books_count == 30
    assert status.failure_state == "ok"
    assert status.last_sync_error is None
    assert len(status.boards) == 1 and status.boards[0]["last_checked_at"]

    # 连挂一次：last_sync_error 必须有值，且状态降级
    _patch_scrape(monkeypatch, lambda limit: RuntimeError("HTTP 503"))
    failed = await ranking_scheduler.probe_and_sync()
    assert failed["success"] is False
    status2 = await get_ranking_sync_status(platform="fanqie")
    assert status2.last_sync_error and "503" in status2.last_sync_error
    assert status2.failure_state == "degraded"

    # 连挂 3 次：显式成 failing（要求 4 的"连续失败 3 次要显式状态"）
    await ranking_scheduler.probe_and_sync()
    await ranking_scheduler.probe_and_sync()
    status3 = await get_ranking_sync_status(platform="fanqie")
    assert status3.consecutive_failures >= 3
    assert status3.failure_state == "failing"


# ============================ g. 假字段不落库 ============================
async def test_g_fabricated_fields_never_written(crawler_db, raw_items, monkeypatch):
    """heat 是真在读；rating/collection_count/weekly_clicks 一律是 0（接口没给）。"""
    _patch_scrape(monkeypatch, lambda limit: raw_items[:limit])
    await probe_and_sync_board(**BOARD)

    rows = _rows(
        crawler_db,
        "SELECT heat, weekly_clicks, collection_count, rating, tags FROM ranking_books",
    )
    assert len(rows) == 30
    assert all(r[0] > 0 for r in rows), "heat 必须是接口 read_count（真在读）"
    for heat, weekly, collection, rating, tags in rows:
        assert weekly == 0, "番茄排名接口没有周点击，不许拿在读冒充"
        assert collection == 0, "接口没有收藏数"
        assert rating == 0, "接口没有评分"
        assert json.loads(tags) and "热门" not in json.loads(tags)

    # 写入路径的静态断言：转换器里不许出现"用名次/在读换出来的假数"
    import inspect

    src = inspect.getsource(ranking_service._book_from_api_item)
    assert "weekly_clicks=0" in src and "collection_count=0" in src and "rating=0.0" in src
    for banned in ("heat // 2", "heat//2", "8.0 +", '"热门"'):
        assert banned not in src, f"转换器里又出现假字段算法: {banned}"
    assert "read_count" in src, "热度必须取 read_count"


# ============================ h. 四个维度分别落库 ============================
async def test_h_four_dimensions_landed_and_queryable(crawler_db, raw_items, monkeypatch):
    """男频/女频 × 阅读榜/新书榜 四个维度分别落库，且能按维度查回来。"""
    dims = [
        {"gender": "male", "rank_type": "阅读榜", "category": "玄幻脑洞"},
        {"gender": "male", "rank_type": "新书榜", "category": "玄幻脑洞"},
        {"gender": "female", "rank_type": "阅读榜", "category": "古言脑洞"},
        {"gender": "female", "rank_type": "新书榜", "category": "古言脑洞"},
    ]
    monkeypatch.setattr(ranking_service, "PROBE_BOARDS", tuple(dims))

    tag_by_dim = {
        ("male", "阅读榜"): "M1",
        ("male", "新书榜"): "M2",
        ("female", "阅读榜"): "F1",
        ("female", "新书榜"): "F2",
    }
    current = {"gender": "male", "rank_type": "阅读榜"}

    async def _fake_scrape(**kwargs):
        gender = kwargs["gender"]
        rank_type = kwargs["rank_type"]
        current["gender"], current["rank_type"] = gender, rank_type
        limit = int(kwargs.get("limit") or 30)
        return {"book_list": _rekey(raw_items, tag_by_dim[(gender, rank_type)])[:limit],
                "source": "api_direct"}

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", _fake_scrape)

    summary = await run_probe_cycle("fanqie")
    assert summary["success"] is True
    assert summary["snapshots_written"] == 4

    for dim in dims:
        books = await RankingService.get_books(
            "fanqie", dim["rank_type"], dim["gender"], dim["category"], limit=30
        )
        assert len(books) == 30, f"{dim} 应有 30 本，实际 {len(books)}"
        prefix = tag_by_dim[(dim["gender"], dim["rank_type"])]
        assert all(b.book_id.startswith(f"fanqie_{prefix}") for b in books)
        assert all(b.gender == dim["gender"] and b.rank_type == dim["rank_type"] for b in books)

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == 4
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 4 * 30


# ============================ 反向验证：指纹口径 ============================
def test_fingerprint_ignores_readCount_and_lastChapterUpdateTime(raw_items):
    """指纹只认 bookId 序列 + read_count；换 readCount 或换章节更新时间都不该变。"""
    base = board_fingerprint(raw_items[:5])
    assert base == board_fingerprint(raw_items[:5])

    tampered = copy.deepcopy(raw_items[:5])
    for item in tampered:
        item["readCount"] = "999999999"            # 假字段：恒 0 的那个
        item["lastChapterUpdateTime"] = "1"        # 单本书的更新时间，跟榜单无关
    assert board_fingerprint(tampered) == base, "指纹不许被 readCount / 章节更新时间带偏"

    real_change = copy.deepcopy(raw_items[:5])
    real_change[2]["read_count"] = str(int(real_change[2]["read_count"]) + 1)
    assert board_fingerprint(real_change) != base, "read_count 变了就算榜变了"
