"""T-238：一次同步必须为**所有被同步的分类**落每日快照。

修之前的实测病根（2026-10-30 生产库）：
  * ranking_books 2210 行、72 个 (channel, board_name, category) 组合；
  * daily_ranking_snapshots 只有 240 行，且只覆盖 2 个分类
    （玄幻脑洞 / 古言脑洞，各 120 = 2 榜 × 30 本 × 2 天）；
  * 原因不在抓取：全量/增量/单分类同步都只调 save_books 写 ranking_books，
    **一次都没调 record_snapshot**；唯一写快照的是 30 分钟指纹探测，而它遍历的
    PROBE_BOARDS 是写死的 4 个榜（见 ranking_service.PROBE_BOARDS）。
  ⇒ "今日创作风向标"对其余分类永远 no_snapshot（西方奇幻 snapshot_count=0）。

本文件守的是那条红线：ranking_books 里出现过的每个 (channel, board_name, category)，
同步完成后在 daily_ranking_snapshots 里都要有当天的行。

数据不联网：字段全部取自真实接口样本 tests/fixtures/fanqie_rank_api_male_reading_257.json
（2026-10-29 08:48 抓的原始响应，30 本），只用 tmp_path 里的临时 crawler 库。
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

import app.api.ranking as ranking_api
import app.services.creation_trend_service as creation_trend_service
import app.services.crawler_simple as cs
import app.services.ranking_scheduler as scheduler_module
import app.services.ranking_service as ranking_service
from app.services.crawler_simple import BookInfo
from app.services.ranking_scheduler import ranking_scheduler
from app.services.ranking_service import record_snapshot, snapshot_coverage

FIXTURE = Path(__file__).parent / "fixtures" / "fanqie_rank_api_male_reading_257.json"
BACKEND_DIR = Path(__file__).resolve().parent.parent

# 3 个榜 = 3 个 (channel, board_name, category)。修之前只有写死的那 2 个分类会有快照。
BOARDS = {
    ("male", "阅读榜", "西方奇幻"),
    ("male", "新书榜", "东方仙侠"),
    ("female", "阅读榜", "古言脑洞"),
}


# ============================ 公共装置 ============================
@pytest.fixture
async def crawler_db(tmp_path, monkeypatch):
    """临时 crawler 库（不碰生产库）；表结构用生产自己的 init_crawler_tables()。"""
    from app.core import paths
    from app.core.database import init_crawler_tables

    db_path = tmp_path / "crawler.db"
    db_path.touch()
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db_path)
    monkeypatch.setattr(ranking_scheduler, "SYNC_STATE_FILE", tmp_path / "ranking_sync_state.json")
    ranking_scheduler.last_sync_attempt_at = None
    ranking_scheduler.last_sync_success_at = None
    ranking_scheduler.last_sync_error = None
    ranking_scheduler.last_sync_error_at = None
    ranking_scheduler.consecutive_failures = 0
    ranking_scheduler.is_running = False
    # save_books 的模块级写锁是"首次 acquire 时绑定事件循环"的；pytest 每个用例
    # 一个 loop，跨 loop 复用会报 "bound to a different event loop"。每个用例换一把新锁。
    monkeypatch.setattr(ranking_service, "_SAVE_LOCK", asyncio.Lock())
    await init_crawler_tables()
    return db_path


def _rows(db_path, sql, params=()):
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def _scalar(db_path, sql, params=()):
    rows = _rows(db_path, sql, params)
    return rows[0][0] if rows else None


def _bookinfos(category: str, token: str = "") -> list:
    """用真实接口样本造一批 BookInfo（字段口径照抄样本，只换 bookId 前缀）。"""
    crawler = cs.FanqieCrawler()
    items = json.loads(FIXTURE.read_text(encoding="utf-8"))["data"]["book_list"]
    books = []
    for position, item in enumerate(items, 1):
        raw_id = str(item.get("bookId"))
        book_id = f"fanqie_{token}{raw_id}" if token else f"fanqie_{raw_id}"
        books.append(BookInfo(
            id=book_id,
            rank=position,
            name=crawler._decrypt_text(item.get("bookName", "") or ""),
            author=crawler._decrypt_text(item.get("author", "") or ""),
            category=category,
            sub_category=None,
            words=ranking_service._parse_human_readable_number(item.get("wordNumber", "0")),
            status="连载中",
            platform="fanqie",
            heat=ranking_service.read_count_of(item),
            heat_trend="stable",
            weekly_clicks=None,
            collection_count=None,
            rating=None,
            tags=[category],
            description=crawler._decrypt_text(item.get("abstract", "") or ""),
            cover_url="",
            rank_pos_diff=0,
            last_chapter_title=None,
        ))
    return books


def _patch_boards(monkeypatch):
    """只留 3 个榜（真实调度器会遍历 74 个，测试里缩到最小的同一口径）。"""
    monkeypatch.setattr(scheduler_module, "FANQIE_CATEGORIES", {
        "male": {"阅读榜": [101], "新书榜": [102]},
        "female": {"阅读榜": [201]},
    })
    monkeypatch.setattr(
        scheduler_module, "CATEGORY_MAP",
        {101: "西方奇幻", 102: "东方仙侠", 201: "古言脑洞"},
    )


def _patch_crawler(monkeypatch, provider):
    """抓取端换成"按 (gender, rank_type, category) 供货"的假接口（不联网）。"""

    async def _fast(rank_type="阅读榜", gender="male", category="玄幻脑洞", shared_context=None):
        return provider(gender, rank_type, category)

    async def _full(rank_type="阅读榜", gender="male", category="玄幻脑洞", **kwargs):
        return provider(gender, rank_type, category)

    monkeypatch.setattr(ranking_scheduler.crawler, "get_ranking_fast", _fast)
    monkeypatch.setattr(ranking_scheduler.crawler, "get_ranking", _full)


def _patch_managed_browser(monkeypatch):
    """共享浏览器换成空壳（测试不启动 Chromium）。"""

    @asynccontextmanager
    async def _fake(**kwargs):
        yield (None, None)

    monkeypatch.setattr(cs, "_managed_browser", _fake)


def _ranking_books(category: str) -> list:
    """BookInfo → RankingBook（走生产转换器，避免测试自己拼字段）。"""
    return ranking_scheduler._bookinfo_to_ranking_books(
        _bookinfos(category),
        {"category_name": category, "rank_type": "阅读榜", "gender": "male"},
        "fanqie",
    )


async def _run_sync(fast_mode: bool = True, **kwargs):
    return await ranking_scheduler.sync_all_categories(
        platform="fanqie", fast_mode=fast_mode, incremental=False, **kwargs
    )


async def _assert_full_coverage(db_path):
    """核心红线断言：ranking_books 里每个榜，当天快照里都有行且条数一致。"""
    boards = _rows(
        db_path,
        "SELECT gender, rank_type, category FROM ranking_books WHERE platform='fanqie' "
        "GROUP BY 1,2,3 ORDER BY 1,2,3",
    )
    assert boards, "前提不成立：ranking_books 一行都没有"
    missing = []
    for gender, rank_type, category in boards:
        books_n = _scalar(
            db_path,
            "SELECT COUNT(*) FROM ranking_books WHERE platform='fanqie' AND gender=? "
            "AND rank_type=? AND category=?",
            (gender, rank_type, category),
        )
        snap_n = _scalar(
            db_path,
            "SELECT COUNT(*) FROM daily_ranking_snapshots WHERE platform='fanqie' AND "
            "channel=? AND board_name=? AND category_name=? AND snapshot_date=date('now','localtime')",
            (gender, rank_type, category),
        )
        if not snap_n or snap_n != books_n:
            missing.append((gender, rank_type, category, books_n, snap_n))
    assert missing == [], f"这些榜有书却没有当天快照: {missing}"


# ============================ a. 覆盖率 ============================
async def test_a_one_sync_writes_snapshot_for_every_synced_category(crawler_db, monkeypatch):
    """3 个分类各 30 本 ⇒ 快照表新增 90 行、分类数 = 3（修之前是 0 行）。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 0

    result = await _run_sync()
    inner = result["results"]
    assert inner["success"] == 3 and inner["failed"] == 0, inner

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 90
    groups = _rows(
        crawler_db,
        "SELECT channel, board_name, category_name, COUNT(*) FROM daily_ranking_snapshots "
        "GROUP BY 1,2,3 ORDER BY 1,2,3",
    )
    assert {tuple(g[:3]) for g in groups} == BOARDS, groups
    assert [g[3] for g in groups] == [30, 30, 30], groups
    assert _scalar(crawler_db, "SELECT COUNT(DISTINCT category_name) FROM daily_ranking_snapshots") == 3
    # 指纹/来源/快照时间都要真回填（否则幂等与"这批是什么时候采的"两件事都无从谈起）
    assert _scalar(
        crawler_db,
        "SELECT COUNT(*) FROM daily_ranking_snapshots WHERE COALESCE(fingerprint,'')='' "
        "OR COALESCE(source,'')='' OR snapshot_at IS NULL",
    ) == 0


# ============================ b. 幂等 ============================
async def test_b_same_fingerprint_twice_keeps_row_count(crawler_db, monkeypatch):
    """同一批书连跑两次同步（同 fingerprint）⇒ 行数不变。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    await _run_sync()
    first = _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots")
    header_first = _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots")
    assert first == 90 and header_first == 3

    second = await _run_sync()
    details = second["results"]["details"]
    assert all(d.get("snapshot_written") is False for d in details), details
    assert all(d.get("snapshot_reason") == "duplicate_fingerprint" for d in details), details

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == first
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == header_first


# ============================ c. 当天覆盖（不是追加） ============================
async def test_c_same_day_new_fingerprint_overwrites_without_duplicates(crawler_db, monkeypatch):
    """同一天换了榜（fingerprint 变了）⇒ 覆盖当天快照，不产生"同一天两份"。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))
    await _run_sync()
    old_titles = [row[0] for row in _rows(
        crawler_db, "SELECT title FROM daily_ranking_snapshots ORDER BY id LIMIT 5"
    )]

    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c, token="B"))
    await _run_sync()

    # 行数仍是 90/天：没有出现"同一天两条榜"的双份
    per_day = _rows(
        crawler_db,
        "SELECT snapshot_date, COUNT(*) FROM daily_ranking_snapshots GROUP BY 1",
    )
    assert len(per_day) == 1 and per_day[0][1] == 90, per_day
    new_titles = [row[0] for row in _rows(
        crawler_db, "SELECT title FROM daily_ranking_snapshots ORDER BY id LIMIT 5"
    )]
    assert new_titles == old_titles, "书名本来就一样（只换了 bookId），这里只为确认不是空写"
    # 指纹确实换了：新指纹的行都在
    fps = {row[0] for row in _rows(crawler_db, "SELECT DISTINCT fingerprint FROM daily_ranking_snapshots")}
    assert len(fps) == 1 and fps.pop(), fps
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == 6, "3 个榜 × 2 个指纹"


# ============================ d. 覆盖度红线 ============================
async def test_d_every_board_in_ranking_books_has_a_snapshot_row(crawler_db, monkeypatch):
    """同步完成后，ranking_books 里出现过的每个 (channel, board_name, category) 都有当天快照。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    result = await _run_sync()
    # 调度器自己也要把"覆盖核对"报出来（不能只靠测试发现）
    coverage = result.get("snapshot_coverage")
    assert coverage and coverage["complete"] is True, coverage
    assert coverage["expected"] == 3 and coverage["covered"] == 3, coverage
    assert coverage["missing"] == []

    await _assert_full_coverage(crawler_db)
    # 服务层同一个口径
    assert (await snapshot_coverage("fanqie"))["missing"] == []


async def test_d2_full_scan_mode_also_covers_every_board(crawler_db, monkeypatch):
    """完整模式（fast_mode=False，走 _fetch_single_category）同样要落快照。"""
    _patch_boards(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    result = await _run_sync(fast_mode=False)
    assert result["results"]["success"] == 3, result["results"]
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 90
    await _assert_full_coverage(crawler_db)


# ============================ e. 西方奇幻端到端（趋势接口） ============================
async def test_e_trend_endpoint_available_for_western_fantasy(crawler_db, monkeypatch):
    """同步后 /creation-trend 对【西方奇幻】返回 snapshot_count>0 且 available=true。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))
    await _run_sync()

    # 不联网调 LLM：AI 通道报"未配置"，走确定性兜底，响应契约不变
    monkeypatch.setattr(creation_trend_service, "_ai_channel_ready", lambda *a, **k: False)

    resp = await ranking_api.get_creation_trend(
        platform="fanqie", rank_type="阅读榜", gender="male", category="西方奇幻",
        force=True, date_str="",
    )
    assert resp["snapshot_count"] > 0, resp
    assert resp["available"] is True, resp
    assert resp["unavailable_reason"] is None, resp
    assert resp.get("success") is True, resp
    assert resp["sample_count"] >= resp["min_sample"], resp


# ============================ f. 写入失败 ============================
class _ExplodingExecutemany:
    """把 executemany 打炸的连接壳：用来证明"失败不留半张表"。"""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, item):
        return getattr(self._real, item)

    async def executemany(self, *args, **kwargs):
        raise RuntimeError("模拟快照写入失败（磁盘满）")


async def test_f_snapshot_write_failure_leaves_no_partial_rows(crawler_db, monkeypatch):
    """快照写入炸了 ⇒ 抛错 + 一行都不留（不许写半张表）。"""
    from app.core.database import get_standalone_db

    real_conn = await get_standalone_db("crawler")
    wrapper = _ExplodingExecutemany(real_conn)

    async def _patched_conn():
        return wrapper

    monkeypatch.setattr(ranking_service, "get_db_connection", _patched_conn)
    books = _ranking_books("西方奇幻")[:10]
    with pytest.raises(RuntimeError):
        await record_snapshot(
            books, platform="fanqie", gender="male", rank_type="阅读榜",
            category="西方奇幻", fingerprint="deadbeefdeadbeef", source="test",
        )
    await real_conn.close()

    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 0
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM ranking_snapshots") == 0


async def test_f2_scheduler_reports_snapshot_error_instead_of_faking_success(crawler_db, monkeypatch):
    """同步时快照写失败 ⇒ 结果里明确带 snapshot_error，且覆盖度报缺，不假装落好了。"""
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    async def _boom(*args, **kwargs):
        raise RuntimeError("模拟快照写入失败（只读库）")

    monkeypatch.setattr(ranking_service, "record_board_snapshot", _boom)

    result = await _run_sync()
    details = result["results"]["details"]
    assert details and all("模拟快照写入失败" in (d.get("snapshot_error") or "") for d in details), details
    assert result["results"]["success"] == 3, "书本身是落库成功的，两件事分开报"
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 0
    assert len(result["snapshot_errors"]) == 3
    assert result["snapshot_coverage"]["complete"] is False
    assert len(result["snapshot_coverage"]["missing"]) == 3
    assert "未落快照" in result["message"], result["message"]


# ============================ h. 导入 ============================
def test_h_import_app_main_ok():
    """import app.main 必须干净（路由装配/循环导入都会被这一条拦住）。"""
    # 只给父侧 encoding="utf-8" 不够：Windows 上子进程 stdout 走管道时默认按
    # locale（本机 cp936）编码，而 import app.main 会把中文日志打到 stdout。
    # 父侧按 utf-8 解 GBK 字节 ⇒ 'utf-8' codec can't decode byte 0xc8（实测红）。
    # 所以两边都钉成 utf-8：父侧 encoding，子侧 PYTHONIOENCODING；命令本身不动，
    # 也不依赖调用者环境（T-399 实测：环境设与不设各 3 次，均 10 passed）。
    proc = subprocess.run(
        [sys.executable, "-c", "import app.main; print('IMPORT_OK')"],
        cwd=str(BACKEND_DIR), capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert "IMPORT_OK" in proc.stdout, proc.stderr[-2000:]
    assert proc.returncode == 0, proc.stderr[-2000:]


# ============================ 反向验证 ============================
async def test_reverse_only_current_category_filter_turns_coverage_red(crawler_db, monkeypatch):
    """把"只给用户当前浏览/写死的那一个分类写快照"的过滤加回去 ⇒ d 必须红。

    修之前的真实行为就是这条过滤（PROBE_BOARDS 写死 4 个榜 / 2 个分类）。
    这里注入它，然后断言核心红线断言**确实失败**——证明 d 不是摆设。
    """
    _patch_boards(monkeypatch)
    _patch_managed_browser(monkeypatch)
    _patch_crawler(monkeypatch, lambda g, r, c: _bookinfos(c))

    real = ranking_service.record_board_snapshot

    async def only_one_board(books, *, platform, gender, rank_type, category, source, snapshot_at=None):
        if (gender, rank_type, category) != ("male", "阅读榜", "西方奇幻"):
            return {"written": False, "rows": 0, "groups": [], "reason": "only_current_category"}
        return await real(
            books, platform=platform, gender=gender, rank_type=rank_type,
            category=category, source=source, snapshot_at=snapshot_at,
        )

    monkeypatch.setattr(ranking_service, "record_board_snapshot", only_one_board)

    result = await _run_sync()
    assert result["snapshot_coverage"]["complete"] is False
    assert len(result["snapshot_coverage"]["missing"]) == 2

    with pytest.raises(AssertionError):
        await _assert_full_coverage(crawler_db)
    assert _scalar(crawler_db, "SELECT COUNT(*) FROM daily_ranking_snapshots") == 30, \
        "只写了当前分类的 30 行 —— 这正是修之前 240 行只覆盖 2 个分类的形态"
