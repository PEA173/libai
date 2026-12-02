"""T-253：daily_ranking_snapshots 保留策略（可配置 / 分批 / 按 snapshot_date）。

修之前的病根（T-238 已知限制②，2026-10-31 实测）：
  * 快照表 74 个榜 × 30 本 ≈ 2,220 行/天，而 clear_old_data 只清 ranking_books；
  * 这张表从建表起**一行都没删过** ⇒ 一年约 80 万行。

本文件守四条红线：
  1. 判据是 snapshot_date，不是 created_at（回补历史数据时 created_at 会"很新"）；
  2. 今天的行一条都不许删（哪怕 created_at 是 1999 年）；
  3. 分批删（每批 ≤1000 行），不长时间占写锁；
  4. 保留天数可配（RANKING_SNAPSHOT_RETENTION_DAYS），非法值落默认 90 并记 warning。

窗口口径：N 天 = **含今天共 N 天**，即 cutoff（最老保留日）= today - (N-1)，
只删 snapshot_date < cutoff。这一口径同时满足任务书 a（100 天数据留 90 天）、
b（从今天往回数第 90 天保留 / 第 91 天删除）与 e（N=7 只剩 7 天）；
任务书 item 1 的字面写法 "snapshot_date < today - N" 会留 N+1 天，与 a/e 互斥，
取 a/b/e 自洽的口径（见 docs/T-253-快照表保留策略.md §2）。

不联网、不碰生产库：全部用 tmp_path 里的临时 crawler 库。
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import app.services.crawler_simple as cs
import app.services.ranking_scheduler as scheduler_module
from app.core.database import (
    RANKING_SNAPSHOT_DELETE_BATCH,
    RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT,
    init_crawler_tables,
    purge_old_ranking_snapshots,
    resolve_ranking_snapshot_retention_days,
)
from app.services.ranking_service import RankingService, record_snapshot


# ============================ 公共装置 ============================
@pytest.fixture
async def crawler_db(tmp_path, monkeypatch):
    """临时 crawler 库：表结构照抄生产自己的 init_crawler_tables()。"""
    from app.core import paths

    db_path = tmp_path / "crawler.db"
    db_path.touch()
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db_path)
    await init_crawler_tables()
    return db_path


def _conn(db_path):
    return sqlite3.connect(str(db_path))


def _seed(db_path, snap_date, count=30, *, created_at=None, channel="male",
          board="阅读榜", category="西方奇幻", platform="fanqie", book_prefix="",
          rank_offset=0):
    """给某一天塞 count 行快照（book_id 按天/频道/榜前缀唯一，不撞现有 UNIQUE）。"""
    if created_at is None:
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    prefix = book_prefix or f"{snap_date}|{channel}|{board}|{category}"
    rows = [
        (
            snap_date, platform, channel, board, category,
            f"{prefix}-{i}", f"书{i}", i + rank_offset, created_at,
        )
        for i in range(1, count + 1)
    ]
    con = _conn(db_path)
    try:
        con.executemany(
            "INSERT INTO daily_ranking_snapshots"
            " (snapshot_date, platform, channel, board_name, category_name, book_id,"
            "  title, current_rank, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        con.commit()
    finally:
        con.close()


def _count(db_path):
    con = _conn(db_path)
    try:
        return con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0]
    finally:
        con.close()


def _dates(db_path):
    con = _conn(db_path)
    try:
        return sorted(r[0] for r in con.execute(
            "SELECT DISTINCT snapshot_date FROM daily_ranking_snapshots").fetchall())
    finally:
        con.close()


def _iso(today, age):
    return (today - timedelta(days=age)).isoformat()


# ============================ a. 100 天 → 留 90 天 ============================
async def test_a_100_days_keeps_last_90_days_and_deletes_the_oldest(crawler_db):
    """100 天 × 30 行，保留 90 天 ⇒ 剩 90×30 行，被删的正是最老的 10 天。"""
    today = datetime.now().date()
    for age in range(100):                      # age=0 是今天，99 是最老
        _seed(crawler_db, _iso(today, age), 30)
    assert _count(crawler_db) == 100 * 30

    result = await purge_old_ranking_snapshots(retention_days=90, today=today)

    assert result["success"] is True, result
    assert result["deleted"] == 10 * 30, result
    assert result["remaining"] == 90 * 30, result
    assert _count(crawler_db) == 90 * 30
    assert _dates(crawler_db) == [_iso(today, age) for age in range(89, -1, -1)]
    # 被删的 10 天 = age 90..99，即 cutoff 之前的全部
    assert result["cutoff_date"] == _iso(today, 89), result
    assert result["earliest_snapshot_date"] == _iso(today, 89), result
    assert result["latest_snapshot_date"] == _iso(today, 0), result
    assert result["elapsed_ms"] >= 0, result


# ============================ b. 边界 + 判据不是 created_at ============================
async def test_b_boundary_day90_kept_day91_deleted_by_snapshot_date(crawler_db):
    """从今天往回数第 90 天（含）保留、第 91 天删除；且判据是 snapshot_date 而非 created_at。

    反向验证点：这两行的 created_at 故意错开——
      * 第 91 天那行 created_at=今天（很新）⇒ 按 created_at 删不掉它；
      * 第 90 天那行 created_at=1999 年（很老）⇒ 按 created_at 会被误删。
    把删除条件改成 created_at，本用例必红。
    """
    today = datetime.now().date()
    fresh = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ancient = "1999-01-01 00:00:00"

    # 今天算第 1 天 ⇒ 往回数第 90 天 = age 89（留）、第 91 天 = age 90（删）
    _seed(crawler_db, _iso(today, 89), 30, created_at=ancient)   # 第 90 天：留
    _seed(crawler_db, _iso(today, 90), 30, created_at=fresh)     # 第 91 天：删
    _seed(crawler_db, _iso(today, 0), 30, created_at=ancient)    # 今天：留

    result = await purge_old_ranking_snapshots(retention_days=90, today=today)

    assert result["deleted"] == 30, result
    assert _dates(crawler_db) == sorted([_iso(today, 0), _iso(today, 89)])
    assert result["remaining"] == 60, result


# ============================ c. 今天的行一条都不许删 ============================
async def test_c_today_never_deleted_even_with_ancient_created_at(crawler_db):
    """今天的 60 行 created_at 全是 1999 年 ⇒ 任何合法保留天数都不许删掉它们。"""
    today = datetime.now().date()
    ancient = "1999-01-01 00:00:00"
    _seed(crawler_db, _iso(today, 0), 30, created_at=ancient, book_prefix="today-male")
    _seed(crawler_db, _iso(today, 0), 30, created_at=ancient, channel="female",
          category="古言脑洞", book_prefix="today-female")
    _seed(crawler_db, _iso(today, 400), 5, created_at=ancient, book_prefix="very-old")

    def kept_today():
        con = _conn(crawler_db)
        try:
            return con.execute(
                "SELECT COUNT(*) FROM daily_ranking_snapshots WHERE snapshot_date=?",
                (_iso(today, 0),),
            ).fetchone()[0]
        finally:
            con.close()

    for retention in (1, 7, 90, 365):
        result = await purge_old_ranking_snapshots(retention_days=retention, today=today)
        assert result["success"] is True, result
        assert kept_today() == 60, f"保留 {retention} 天时删到了今天的行"

    assert _count(crawler_db) == 60, "400 天前的 5 行必须清掉，今天的 60 行必须全在"


# ============================ d. 分批 ≤1000 ============================
async def test_d_deletes_in_batches_of_at_most_1000(crawler_db):
    """5,000 行待删 ⇒ 5 批，总额 5,000；换 batch_size=333 ⇒ 16 批，总额不变。"""
    today = datetime.now().date()
    old_date = _iso(today, 200)
    assert RANKING_SNAPSHOT_DELETE_BATCH == 1000

    def seed_5000(prefix):
        rows = [
            (old_date, "fanqie", "male", "阅读榜", "西方奇幻", f"{prefix}-{i}", f"书{i}", i,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            for i in range(1, 5001)
        ]
        con = _conn(crawler_db)
        try:
            con.executemany(
                "INSERT INTO daily_ranking_snapshots (snapshot_date, platform, channel,"
                " board_name, category_name, book_id, title, current_rank, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            con.commit()
        finally:
            con.close()

    seed_5000("batch-default")
    _seed(crawler_db, _iso(today, 0), 1, book_prefix="keep-today")
    result = await purge_old_ranking_snapshots(retention_days=90, today=today)
    assert result["success"] is True, result
    assert result["deleted"] == 5000, result
    assert result["batches"] == 5, result          # 5000 / 1000
    assert result["batch_size"] == 1000, result
    assert _count(crawler_db) == 1

    seed_5000("batch-333")
    result = await purge_old_ranking_snapshots(retention_days=90, batch_size=333, today=today)
    assert result["deleted"] == 5000, result
    assert result["batches"] == 16, result         # ceil(5000/333)
    assert result["batch_size"] == 333, result


# ============================ e. 保留天数可配置 / 非法值落默认 ============================
async def test_e_retention_days_are_configurable(crawler_db, monkeypatch):
    """环境变量 RANKING_SNAPSHOT_RETENTION_DAYS=7 ⇒ 只剩 7 天（含今天）。"""
    today = datetime.now().date()
    for age in range(20):
        _seed(crawler_db, _iso(today, age), 30)

    monkeypatch.setenv("RANKING_SNAPSHOT_RETENTION_DAYS", "7")
    result = await purge_old_ranking_snapshots(today=today)

    assert result["retention_days"] == 7, result
    assert result["deleted"] == 13 * 30, result
    assert _count(crawler_db) == 7 * 30
    assert _dates(crawler_db) == [_iso(today, age) for age in range(6, -1, -1)]


async def test_e2_invalid_retention_falls_back_to_90_with_warning(crawler_db, monkeypatch, caplog):
    """0 / 负数 / 非数字 ⇒ 用默认 90 且记 warning（不提供"删光"档位）。"""
    assert RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT == 90
    today = datetime.now().date()
    _seed(crawler_db, _iso(today, 0), 1, book_prefix="today")
    _seed(crawler_db, _iso(today, 89), 1, book_prefix="day89")
    _seed(crawler_db, _iso(today, 90), 1, book_prefix="day90")

    with caplog.at_level(logging.WARNING):
        for bad in ("0", "-5", "abc", "  ", None):
            caplog.clear()
            assert resolve_ranking_snapshot_retention_days(bad) == 90, bad
            if bad == "  " or bad is None:
                continue          # 空值 = 没配过，静默用默认，不需要 warning
            assert "T-253" in caplog.text, (bad, caplog.text)

    # 走一遍真实清理：非法值 0 不许把老数据删光
    monkeypatch.setenv("RANKING_SNAPSHOT_RETENTION_DAYS", "0")
    result = await purge_old_ranking_snapshots(today=today)
    assert result["retention_days"] == 90, result
    assert result["deleted"] == 1, "非法值 0 被当成默认 90：只该删掉 age=90 那一行"
    assert _count(crawler_db) == 2
    assert _dates(crawler_db) == sorted([_iso(today, 0), _iso(today, 89)])

    # 未配置时 = 默认 90
    monkeypatch.delenv("RANKING_SNAPSHOT_RETENTION_DAYS", raising=False)
    assert resolve_ranking_snapshot_retention_days() == 90


# ============================ f. 接入 clear_old_data（返回结构带 snapshots_deleted） ============================
async def test_f_clear_old_data_reports_snapshots_deleted(crawler_db):
    """调度点调的就是 clear_old_data：它必须把快照删除数报出来。"""
    today = datetime.now().date()
    _seed(crawler_db, _iso(today, 0), 30)
    _seed(crawler_db, _iso(today, 120), 45, book_prefix="ancient")

    con = _conn(crawler_db)
    try:
        con.execute(
            "INSERT INTO ranking_books (platform, book_id, rank, name, author, category,"
            " gender, rank_type, heat, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("fanqie", "stale-book", 3, "旧书", "作者", "西方奇幻", "male", "阅读榜", 0,
             (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")),
        )
        con.commit()
    finally:
        con.close()

    report = await RankingService.clear_old_data("fanqie")

    assert report["success"] is True, report
    assert report["snapshots_deleted"] == 45, report
    assert report["snapshot_purge"]["remaining"] == 30, report
    assert report["books_deleted"] == 1, report
    assert _count(crawler_db) == 30


# ============================ g. 唯一键缺 channel：诊断 ============================
async def test_g_unique_key_without_channel_is_a_landmine(crawler_db):
    """唯一键不含 channel ⇒ 同一天、同名榜、同名分类、同一本书跨频道必撞。

    证据 1：建表 DDL 的 UNIQUE 里确实没有 channel（读真实库 sqlite_master）；
    证据 2：构造一次真冲突 —— 男频写同一批 book_id 后，女频同名分类再写就是
            IntegrityError，而 record_snapshot 用的是裸 INSERT ⇒ 整批快照回滚
            （不是静默丢一行，是整榜当天没快照）。
    """
    con = _conn(crawler_db)
    try:
        ddl = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='daily_ranking_snapshots'"
        ).fetchone()[0]
    finally:
        con.close()
    unique_clause = ddl[ddl.index("UNIQUE("):].split(")")[0] + ")"
    assert "channel" not in unique_clause, unique_clause
    assert unique_clause.strip() == "UNIQUE(snapshot_date, platform, board_name, category_name, book_id)"

    class _Book:
        def __init__(self, bid, rank):
            self.book_id = bid
            self.name = f"书{rank}"
            self.author = "作者"
            self.description = ""
            self.tags = "[]"
            self.rank = rank
            self.rank_pos_diff = 0

    books = [_Book(f"shared-{i}", i) for i in range(1, 4)]
    await record_snapshot(
        books, platform="fanqie", gender="male", rank_type="阅读榜",
        category="悬疑脑洞", fingerprint="aaaa1111aaaa1111", source="test",
    )
    with pytest.raises(sqlite3.IntegrityError):
        await record_snapshot(
            books, platform="fanqie", gender="female", rank_type="阅读榜",
            category="悬疑脑洞", fingerprint="bbbb2222bbbb2222", source="test",
        )
    # 男频那一批还完整，女频整批没落下来
    con = _conn(crawler_db)
    try:
        keep = con.execute(
            "SELECT channel, COUNT(*) FROM daily_ranking_snapshots GROUP BY channel"
        ).fetchall()
    finally:
        con.close()
    assert keep == [("male", 3)], keep


def test_g2_only_3_category_names_are_shared_between_channels():
    """量化"理论上会撞"的盘子：番茄 19 个男频 / 18 个女频分类里只有 3 个同名同 id。

    这 3 个分类 × 2 种榜 × 2 个频道 = 最多 12 个榜处于"跨频道撞键"风险面上
    （总榜数约 74）。2026-10-31 实测生产库同日两侧各 60 行、book_id 零重叠，
    所以现在撞不上 —— 属潜在坑，不是现网事故。
    """
    cat = cs.FanqieCrawler.CATEGORY_MAP
    shared = set(cat["male"]) & set(cat["female"])
    assert shared == {"悬疑脑洞", "游戏体育", "科幻末世"}, shared
    # 同名同 id：说明两侧抓的是同一个分类入口，书本重合只是数据巧合不在
    for name in shared:
        assert cat["male"][name] == cat["female"][name], name
    assert len(shared) * 2 * 2 == 12
