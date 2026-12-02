"""T-205：榜单同步「说成功却 0 行」+ nextSyncAt 在过去 —— 落库口径与调度时间口径。

修之前的三条实测事实（2026-10-29，跑着的实例上取的）：
* GET /api/v1/ranking/sync/status 报 nextSyncAt=2026-10-25T06:04:43（比当时早 4 天），
  而 crawler.db 的 ranking_sync_config 里 last_sync_at=2026-10-25 00:04:43 ——
  next_sync_at 只在「全量同步跑到底」时被 update_last_sync_time 重算，
  增量跳过分支提前 return、30 分钟指纹探测、单分类同步都不碰它；
* last_sync_error=null 与「库里 0 行」可以同时成立：record_sync_result(True) 从不数行；
* 看的那个库是 app.db —— 它的 ranking_books 恒 0 行（2026-06 的空壳），
  真数据在 crawler.db（实测 2214 行）。查错库 = 把"有数据"读成"0 行"。

每条断言都对着一个具体的说谎方式；不联网、不碰真实库（DB 指到 tmp_path）。
"""
import asyncio
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import app.core.paths as paths
import app.services.ranking_service as ranking_service
import app.services.ranking_scheduler as scheduler_module
from app.api.ranking import get_sync_status
from app.models.ranking import RankingBook
from app.services.ranking_service import (
    NO_BOOKS_PERSISTED,
    RankingService,
    build_sync_status,
    compute_next_sync_at,
)
from app.services.ranking_scheduler import ranking_scheduler

FIXTURE = Path(__file__).parent / "fixtures" / "ranking_fanqie_live_20261029.json"

# 与 crawler.db 里真实建表语句同构（只去掉本用例用不到的派生列）
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ranking_books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    name TEXT NOT NULL,
    author TEXT NOT NULL,
    category TEXT NOT NULL,
    sub_category TEXT,
    words INTEGER DEFAULT 0,
    status TEXT DEFAULT '连载中',
    platform TEXT NOT NULL,
    heat INTEGER DEFAULT 0,
    heat_trend TEXT DEFAULT 'stable',
    weekly_clicks INTEGER DEFAULT 0,
    collection_count INTEGER DEFAULT 0,
    rating REAL DEFAULT 0,
    tags TEXT DEFAULT '[]',
    description TEXT,
    cover_url TEXT,
    rank_type TEXT NOT NULL,
    gender TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_chapter_title TEXT DEFAULT '',
    rank_pos_diff INTEGER DEFAULT 0,
    UNIQUE(book_id, rank_type, gender, category)
);
CREATE TABLE IF NOT EXISTS ranking_sync_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL DEFAULT 'fanqie',
    sync_frequency TEXT DEFAULT 'daily',
    last_sync_at TIMESTAMP,
    next_sync_at TIMESTAMP,
    is_auto_sync INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform)
);
"""

# 生产库里那份"过期"配置的原值（照抄，不改小）
STALE_LAST_SYNC = "2026-10-25 00:04:43.888970"
STALE_NEXT_SYNC = "2026-10-25 06:04:43.888970"


def _create_schema(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def _seed_config(db_path: Path, *, frequency="6hours", last_sync_at=STALE_LAST_SYNC, next_sync_at=STALE_NEXT_SYNC):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT OR REPLACE INTO ranking_sync_config "
            "(id, platform, sync_frequency, last_sync_at, next_sync_at, is_auto_sync) "
            "VALUES (1, 'fanqie', ?, ?, ?, 1)",
            (frequency, last_sync_at, next_sync_at),
        )
        conn.commit()
    finally:
        conn.close()


def _rows(db_path: Path, sql: str, args=()):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


@pytest.fixture()
def ranking_db(tmp_path, monkeypatch):
    """把 crawler.db / app.db 都指到 tmp_path：真实代码路径，独立数据。"""
    crawler_db = tmp_path / "crawler.db"
    app_db = tmp_path / "app.db"
    _create_schema(crawler_db)
    # app.db 里复刻那张同名空表（生产库里它就长这样：存在，但恒 0 行）
    _create_schema(app_db)
    _seed_config(crawler_db)

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", crawler_db, raising=False)
    monkeypatch.setattr(paths, "DATABASE_PATH", app_db, raising=False)

    # 入库串行锁是模块级的：跨测试复用会绑定到别的 loop，这里每个用例换一把新的
    monkeypatch.setattr(ranking_service, "_SAVE_LOCK", asyncio.Lock(), raising=False)

    # 调度器状态是进程级单例，用例之间必须清干净
    for attr, value in (
        ("last_sync_error", None),
        ("last_sync_error_at", None),
        ("last_sync_attempt_at", None),
        ("last_sync_success_at", None),
        ("consecutive_failures", 0),
        ("is_running", False),
    ):
        monkeypatch.setattr(ranking_scheduler, attr, value, raising=False)
    monkeypatch.setattr(scheduler_module, "FANQIE_CATEGORIES", {"male": {"阅读榜": [257]}}, raising=False)
    monkeypatch.setattr(scheduler_module, "CATEGORY_MAP", {257: "玄幻脑洞"}, raising=False)
    monkeypatch.setattr(ranking_service, "_LAST_SYNC_SUMMARY", {}, raising=False)
    return {"crawler": crawler_db, "app": app_db}


def _book_from_api_entry(entry: dict, sample: dict, *, rank_offset: int = 0) -> RankingBook:
    """把真实响应里的 books[i] 转成落库对象（字段一一对应，不造数）。"""
    return RankingBook(
        book_id=entry["bookId"],
        rank=int(entry["rank"]) + rank_offset,
        name=entry["name"],
        author=entry["author"],
        category=sample["category"],
        sub_category=entry.get("subCategory") or "",
        last_chapter_title=entry.get("lastChapter") or "",
        words=int(entry.get("words") or 0),
        status=entry.get("status") or "未知",
        platform=sample["platform"],
        heat=int(entry.get("heat") or 0),
        heat_trend=entry.get("heatTrend") or "stable",
        rank_pos_diff=int(entry.get("rankPosDiff") or 0),
        weekly_clicks=None,
        collection_count=int(entry.get("collectionCount") or 0),
        rating=float(entry.get("rating") or 0.0),
        tags=json.dumps(entry.get("tags") or [], ensure_ascii=False),
        description=entry.get("description") or "",
        cover_url=entry.get("coverUrl") or "",
        rank_type=sample["rankType"],
        gender=sample["gender"],
    )


def _mk_book(rank: int, name: str, book_id: str, **kw) -> RankingBook:
    data = dict(
        book_id=book_id, rank=rank, name=name, author="作者", category="玄幻脑洞",
        sub_category="", last_chapter_title="", words=100000, status="连载中",
        platform="fanqie", heat=1000 + rank, heat_trend="up", rank_pos_diff=0,
        weekly_clicks=None, collection_count=10, rating=8.5, tags="[]",
        description="", cover_url="", rank_type="阅读榜", gender="male",
    )
    data.update(kw)
    return RankingBook(**data)


def _count(db_path: Path, platform="fanqie") -> int:
    return _rows(db_path, "SELECT COUNT(*) AS n FROM ranking_books WHERE platform=?", (platform,))[0]["n"]


def _config(db_path: Path) -> dict:
    return _rows(db_path, "SELECT * FROM ranking_sync_config WHERE platform='fanqie'")[0]


# ============================ a) 真实样本落库 ============================

async def test_a_real_fixture_persists_exactly_sample_rows(ranking_db):
    """真实响应样本落库 ⇒ ranking_books 行数 == 样本条数（3 条，一本不多一本不少）。"""
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    books = [_book_from_api_entry(e, sample) for e in sample["books"]]
    assert len(books) == 3

    ok = await RankingService.save_books(books)
    assert ok is True

    rows = _rows(ranking_db["crawler"], "SELECT book_id, rank, name FROM ranking_books ORDER BY rank")
    assert len(rows) == len(sample["books"]) == _count(ranking_db["crawler"])
    assert [r["book_id"] for r in rows] == [e["bookId"] for e in sample["books"]]
    assert [r["name"] for r in rows] == [e["name"] for e in sample["books"]]


# ============================ b) 重复同步幂等 ============================

async def test_b_repeated_sync_is_idempotent_upsert(ranking_db):
    """同一批书同步两次 ⇒ 行数不变（platform+book_id+rank_type+gender+category upsert），
    且第二次是更新而不是新增（updated_at 变新）。"""
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    books = [_book_from_api_entry(e, sample) for e in sample["books"]]

    assert await RankingService.save_books(books) is True
    first = _rows(ranking_db["crawler"], "SELECT book_id, updated_at FROM ranking_books ORDER BY id")
    assert len(first) == 3

    second_batch = [_book_from_api_entry(e, sample) for e in sample["books"]]
    second_batch[0].heat = 9999999  # 真实榜单会变热，但书是同一本
    assert await RankingService.save_books(second_batch) is True

    after = _rows(ranking_db["crawler"], "SELECT book_id, rank, heat, updated_at FROM ranking_books ORDER BY id")
    assert len(after) == 3, "重复同步不许把行数变多"
    assert {r["book_id"] for r in after} == {e["bookId"] for e in sample["books"]}
    assert after[0]["heat"] == 9999999, "同 book_id 走 UPSERT 更新，而不是留旧值"
    assert after[0]["updated_at"] >= first[0]["updated_at"]


# ============================ c) 抓取失败 ============================

async def test_c_fetch_failure_writes_nothing_and_records_error(ranking_db, monkeypatch):
    """抓取失败 ⇒ 不写库 + last_sync_error 有值 + books_count 不变。"""
    await RankingService.save_books([_mk_book(1, "旧数据甲", "fanqie_1"), _mk_book(2, "旧数据乙", "fanqie_2")])
    before = _count(ranking_db["crawler"])
    assert before == 2

    async def _boom(task, platform):
        return {"category": task["category_name"], "status": "error", "error": "模拟抓取失败: 502"}

    monkeypatch.setattr(ranking_scheduler, "_fetch_single_category", _boom, raising=False)

    result = await ranking_scheduler.sync_all_categories(platform="fanqie", fast_mode=False, incremental=False)

    assert result["results"]["success"] == 0
    assert _count(ranking_db["crawler"]) == before, "抓取失败不许动库"
    state = ranking_scheduler.sync_state()
    assert state["last_sync_error"], "抓取失败必须留下 error，不许 null"
    assert state["consecutive_failures"] >= 1
    assert await RankingService.count_books("fanqie") == before


# ============================ d) 落库 0 行 ============================

async def test_d_zero_rows_persisted_records_no_books_persisted(ranking_db, monkeypatch):
    """「抓取说成功、库里 0 行」⇒ last_sync_error == "no_books_persisted"（不许 null）。"""
    assert _count(ranking_db["crawler"]) == 0

    async def _claims_success_but_writes_nothing(task, platform):
        return {"category": task["category_name"], "status": "success", "count": 30}

    monkeypatch.setattr(ranking_scheduler, "_fetch_single_category", _claims_success_but_writes_nothing, raising=False)

    result = await ranking_scheduler.sync_all_categories(platform="fanqie", fast_mode=False, incremental=False)

    assert _count(ranking_db["crawler"]) == 0
    assert result["success"] is False
    assert result["error"] == NO_BOOKS_PERSISTED
    assert result["books_count"] == 0
    state = ranking_scheduler.sync_state()
    assert state["last_sync_error"] == NO_BOOKS_PERSISTED
    assert state["consecutive_failures"] == 1
    assert state["failure_state"] == "degraded"


# ============================ e) nextSyncAt 必须 > now ============================

@pytest.mark.parametrize(
    "frequency,delta",
    [("6hours", timedelta(hours=6)), ("daily", timedelta(days=1))],
)
async def test_e_next_sync_at_after_completion_is_in_the_future(ranking_db, monkeypatch, frequency, delta):
    """同步完成后按 frequency 重算 ⇒ next_sync_at 严格 > now（假时钟：6 小时 / 每天）。"""
    fixed = datetime(2026, 10, 29, 12, 0, 0)
    monkeypatch.setattr(ranking_service, "_now", lambda: fixed)
    _seed_config(ranking_db["crawler"], frequency=frequency)
    await RankingService.save_books([_mk_book(1, "甲", "fanqie_1")])

    summary = await RankingService.finalize_sync("fanqie", source="test", persisted=1)
    assert summary["error"] is None

    stored = _config(ranking_db["crawler"])
    next_at = datetime.fromisoformat(str(stored["next_sync_at"]))
    assert next_at > fixed, "同步完成后 next_sync_at 不许在过去"
    assert next_at == fixed + delta
    assert datetime.fromisoformat(summary["next_sync_at"]) == next_at
    assert datetime.fromisoformat(str(stored["last_sync_at"])) == fixed


def test_e2_stale_next_sync_at_is_rolled_into_the_future():
    """旧算法（base + frequency）算出来是过去时 ⇒ 新口径按整周期滚到未来。

    用生产库的原值：last_sync_at=2026-10-25 00:04:43，frequency=6hours
    ⇒ 旧算法给 2026-10-25 06:04:43（比 now 早 4 天），新算法必须 > now。
    """
    now = datetime(2026, 10, 29, 12, 0, 0)
    base = datetime(2026, 10, 25, 0, 4, 43, 888970)

    old_way = base + timedelta(hours=6)
    assert old_way < now, "这就是修之前外露的那个值"

    nxt = compute_next_sync_at("6hours", base=base, now=now)
    assert nxt > now
    # 滚动保持 6 小时对齐（不是拿 now 直接顶替）
    assert (nxt - base).total_seconds() % (6 * 3600) == 0


async def test_e3_read_path_repairs_stale_next_sync_at(ranking_db, monkeypatch):
    """读取侧兜底：库里那份过期 next_sync_at 会被修正并落盘，接口不再外露过去时。"""
    fixed = datetime(2026, 10, 29, 12, 0, 0)
    monkeypatch.setattr(ranking_service, "_now", lambda: fixed)
    assert datetime.fromisoformat(_config(ranking_db["crawler"])["next_sync_at"]) < fixed

    resp = await get_sync_status(platform="fanqie")
    shown = datetime.fromisoformat(resp.nextSyncAt)
    assert shown > fixed
    stored = datetime.fromisoformat(_config(ranking_db["crawler"])["next_sync_at"])
    assert stored == shown, "修正要落盘，否则下次读还是过去时"


# ============================ f) sync-status 的 books_count 与库一致 ============================

async def test_f_sync_status_books_count_matches_db(ranking_db):
    """sync-status 的 books_count == ranking_books 真实行数；并且能看出数的是哪个库。"""
    await RankingService.save_books([_mk_book(i, f"书{i}", f"fanqie_{i}") for i in range(1, 4)])
    assert _count(ranking_db["crawler"]) == 3

    db_status = await build_sync_status("fanqie")
    assert db_status["books_count"] == 3 == _count(ranking_db["crawler"])
    assert db_status["database"].endswith("crawler.db")
    assert db_status["legacy_app_db_books_count"] == 0, "app.db 那张空壳表要单独报出来"

    resp = await get_sync_status(platform="fanqie")
    assert resp.books_count == 3
    assert resp.database.endswith("crawler.db")
    assert resp.legacy_app_db_books_count == 0


# ============================ h) 端到端（真跑，默认跳过） ============================

@pytest.mark.skipif(
    not __import__("os").environ.get("T205_E2E"),
    reason="端到端要真抓番茄接口，默认跳过（T205_E2E=1 且 BASE_URL 指向改了代码的实例时跑）",
)
async def test_h_end_to_end_sync_now_persists_books():
    """真跑一次 POST /ranking/sync/now ⇒ 完成后 ranking_books > 0 且能列书名。"""
    import os

    import httpx

    base = os.environ.get("BASE_URL", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base, timeout=60.0) as client:
        before = (await client.get("/api/v1/ranking/sync-status")).json()
        resp = await client.post("/api/v1/ranking/sync/now")
        assert resp.status_code == 200
        deadline = datetime.now() + timedelta(minutes=15)
        status = None
        while datetime.now() < deadline:
            status = (await client.get("/api/v1/ranking/sync/status")).json()
            if not status.get("isRunning"):
                break
            await asyncio.sleep(5)
        assert status and status.get("isRunning") is False, "同步没在 15 分钟内结束"

        after = (await client.get("/api/v1/ranking/sync-status")).json()
        assert after["books_count"] > 0, f"同步后仍 0 行: {after}"
        assert after["last_sync_error"] is None

        ranking = (
            await client.get(
                "/api/v1/ranking/fanqie",
                params={"gender": "male", "rank_type": "阅读榜", "category": "玄幻脑洞", "limit": 3},
            )
        ).json()
        assert len(ranking["books"]) == 3
        print("E2E books_count:", before.get("books_count"), "->", after["books_count"])
        print("E2E top3:", [(b["rank"], b["name"], b["author"]) for b in ranking["books"]])
        print("E2E nextSyncAt:", status.get("nextSyncAt"))
