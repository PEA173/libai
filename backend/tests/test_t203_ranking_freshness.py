"""T-203：榜单/趋势响应的新鲜度契约（stale + stale_reason）与同步状态真实字段。

修之前的事实（T-203 定位）：
* 前端把"24 小时内取到过的缓存"一律当新鲜直接渲染（useRankingStore:404），
  后台刷新失败时用户一整天看同一份旧数据，界面上还写着"刚刚同步"；
* 后端连"这批数据到底多旧"都不告诉前端（只有 isFresh/dataAsOf 两个模糊字段）；
* 灵感推荐（/ranking/creation-trend）会把一年前的快照当成"今日风向标"生成推荐；
* /ranking/sync/status 没有 last_sync_error —— 调度器连着失败，界面上看不出来。

下面每条断言都对着一个具体说谎方式，且都不打网络/不碰真实库。
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.api import ranking as ranking_api
from app.api.ranking import (
    get_creation_trend,
    get_fanqie_ranking,
    get_sync_status,
)
from app.services.ranking_scheduler import RankingScheduler
from app.services.ranking_service import (
    EXPIRE_WINDOW_SECONDS,
    FRESH_WINDOW_SECONDS,
    STALE_FETCH_FAILED,
    STALE_NO_SNAPSHOT,
    STALE_STALE_SNAPSHOT,
    build_freshness,
)


# ============================== 纯口径：build_freshness ==============================

def test_a_no_snapshot_reports_stale_no_snapshot():
    """a) 一条数据都没有（库 0 行 / 无存档）⇒ stale=True + no_snapshot。"""
    info = build_freshness(None, source="empty")
    assert info["stale"] is True
    assert info["stale_reason"] == STALE_NO_SNAPSHOT
    assert info["snapshot_at"] is None
    assert info["age_seconds"] is None
    assert info["source"] == "empty"
    assert info["fetched_at"]  # 服务端此刻，前端拿它算"多久之前"


def test_b_fresh_snapshot_is_not_stale():
    """b) 五分钟前采到的快照 ⇒ stale=False，且 age 在新鲜窗口内。"""
    now = datetime(2026, 10, 30, 12, 0, 0)
    info = build_freshness(now - timedelta(minutes=5), source="sqlite", now=now)
    assert info["stale"] is False
    assert info["stale_reason"] is None
    assert info["age_seconds"] == 300
    assert info["age_seconds"] < FRESH_WINDOW_SECONDS


def test_b2_expired_snapshot_is_stale():
    """b) 26 小时前的快照 ⇒ stale=True + stale_snapshot（过期不是"陈旧"）。"""
    now = datetime(2026, 10, 30, 12, 0, 0)
    info = build_freshness(now - timedelta(hours=26), source="sqlite", now=now)
    assert info["stale"] is True
    assert info["stale_reason"] == STALE_STALE_SNAPSHOT
    assert info["age_seconds"] > EXPIRE_WINDOW_SECONDS


def test_b3_fetch_failed_after_snapshot():
    """刷新失败（失败时间晚于这批数据）⇒ stale=True + fetch_failed。"""
    now = datetime(2026, 10, 30, 12, 0, 0)
    info = build_freshness(
        now - timedelta(minutes=20),
        source="sqlite",
        now=now,
        last_sync_error="browser launch failed",
        last_sync_attempt_at=(now - timedelta(minutes=1)).isoformat(),
    )
    assert info["stale"] is True
    assert info["stale_reason"] == STALE_FETCH_FAILED


def test_b4_stale_error_before_snapshot_does_not_poison():
    """失败发生在成功写入之前 ⇒ 不该把新数据判成 stale（否则一次失败永远洗不掉）。"""
    now = datetime(2026, 10, 30, 12, 0, 0)
    info = build_freshness(
        now - timedelta(minutes=5),
        source="sqlite",
        now=now,
        last_sync_error="旧的失败",
        last_sync_attempt_at=(now - timedelta(hours=3)).isoformat(),
    )
    assert info["stale"] is False
    assert info["stale_reason"] is None


def test_b5_unparseable_snapshot_is_not_dressed_as_fresh():
    """时间字符串解析不了 ⇒ 当"时间未知"（no_snapshot），不许默认成新鲜。"""
    info = build_freshness("不是时间", source="sqlite")
    assert info["stale"] is True
    assert info["stale_reason"] == STALE_NO_SNAPSHOT


# ============================== 接口层：/ranking/fanqie ==============================

class _FakeBook:
    """够 book_info_to_response / _freshness_of 跑通的假行（不是编数据，是替身）。"""

    def __init__(self, updated_at, **over):
        self.book_id = "fanqie_1"
        self.id = 1
        self.rank = 1
        self.name = "测试书"
        self.author = "测试作者"
        self.category = "玄幻脑洞"
        self.sub_category = None
        self.last_chapter_title = None
        self.words = 1000
        self.status = "连载中"
        self.platform = "fanqie"
        self.heat = 123
        self.heat_trend = "up"
        self.rank_pos_diff = 0
        self.collection_count = 0
        self.rating = 0.0
        self.tags = "[]"
        self.description = ""
        self.cover_url = ""
        self.updated_at = updated_at
        for k, v in over.items():
            setattr(self, k, v)


@pytest.fixture
def quiet_sync_state(monkeypatch):
    """把调度器状态固定住，避免读到本机 data/ranking_sync_state.json。"""
    monkeypatch.setattr(
        ranking_api,
        "_sync_state",
        lambda: {"last_sync_error": None, "last_sync_attempt_at": None},
    )


@pytest.mark.asyncio
async def test_c_fanqie_empty_db_reports_stale_no_snapshot(monkeypatch, quiet_sync_state):
    """a) 库 0 行 ⇒ 响应 stale=True + no_snapshot + source=empty（前端据此不许当正常数据）。"""
    async def _no_books(**kwargs):
        return []

    async def _no_books_at_all(**kwargs):
        return []

    monkeypatch.setattr(ranking_api.RankingService, "get_books_global", _no_books_at_all)
    monkeypatch.setattr(ranking_api.RankingService, "get_books", _no_books)

    resp = await get_fanqie_ranking(rank_type="阅读榜", gender="male", category=None, limit=30, offset=0, background_tasks=None)
    assert resp.books == []
    assert resp.stale is True
    assert resp.stale_reason == STALE_NO_SNAPSHOT
    assert resp.source == "empty"
    assert resp.snapshot_at is None


@pytest.mark.asyncio
async def test_c2_fanqie_stale_snapshot_from_db(monkeypatch, quiet_sync_state):
    """b) 库里是 30 小时前的行 ⇒ stale=True + stale_snapshot，且 snapshot_at 就是那行的 updated_at。"""
    old = (datetime.now() - timedelta(hours=30)).isoformat()
    book = _FakeBook(old)

    async def _books(**kwargs):
        return [book]

    async def _count(**kwargs):
        return 1

    async def _last_update(*args, **kwargs):
        return old

    monkeypatch.setattr(ranking_api.RankingService, "get_books_global", _books)
    monkeypatch.setattr(ranking_api.RankingService, "get_books_global_count", _count)
    monkeypatch.setattr(ranking_api.RankingService, "get_last_update_time", _last_update)

    resp = await get_fanqie_ranking(rank_type="阅读榜", gender="male", category=None, limit=30, offset=0, background_tasks=None)
    assert len(resp.books) == 1
    assert resp.stale is True
    assert resp.stale_reason == STALE_STALE_SNAPSHOT
    assert resp.snapshot_at == old
    assert resp.source == "sqlite"
    assert resp.age_seconds > EXPIRE_WINDOW_SECONDS


@pytest.mark.asyncio
async def test_c3_fanqie_fresh_snapshot_is_not_stale(monkeypatch, quiet_sync_state):
    """b) 库里是 10 分钟前的行 ⇒ stale=False。"""
    recent = (datetime.now() - timedelta(minutes=10)).isoformat()
    book = _FakeBook(recent)

    async def _books(**kwargs):
        return [book]

    async def _count(**kwargs):
        return 1

    async def _last_update(*args, **kwargs):
        return recent

    monkeypatch.setattr(ranking_api.RankingService, "get_books_global", _books)
    monkeypatch.setattr(ranking_api.RankingService, "get_books_global_count", _count)
    monkeypatch.setattr(ranking_api.RankingService, "get_last_update_time", _last_update)

    resp = await get_fanqie_ranking(rank_type="阅读榜", gender="male", category=None, limit=30, offset=0, background_tasks=None)
    assert resp.stale is False
    assert resp.stale_reason is None
    assert 0 <= resp.age_seconds < FRESH_WINDOW_SECONDS


@pytest.mark.asyncio
async def test_c4_fanqie_reports_fetch_failed(monkeypatch):
    """刷新失败（error 晚于快照）⇒ 响应 stale=True + fetch_failed，旧数据仍可见但不许当新鲜。"""
    recent = (datetime.now() - timedelta(minutes=10)).isoformat()
    book = _FakeBook(recent)

    async def _books(**kwargs):
        return [book]

    async def _count(**kwargs):
        return 1

    async def _last_update(*args, **kwargs):
        return recent

    monkeypatch.setattr(ranking_api.RankingService, "get_books_global", _books)
    monkeypatch.setattr(ranking_api.RankingService, "get_books_global_count", _count)
    monkeypatch.setattr(ranking_api.RankingService, "get_last_update_time", _last_update)
    monkeypatch.setattr(
        ranking_api,
        "_sync_state",
        lambda: {
            "last_sync_error": "playwright 启动失败",
            "last_sync_attempt_at": datetime.now().isoformat(),
        },
    )

    resp = await get_fanqie_ranking(rank_type="阅读榜", gender="male", category=None, limit=30, offset=0, background_tasks=None)
    assert len(resp.books) == 1  # 旧数据不丢
    assert resp.stale is True
    assert resp.stale_reason == STALE_FETCH_FAILED


# ============================== 灵感推荐：/ranking/creation-trend ==============================

def _history_file(cached_at):
    return {
        "date": "2026-01-01",
        "cached_at": cached_at,
        "books": [{"name": "测试书", "heat": 1, "tags": ["x"]}],
    }


@pytest.mark.asyncio
async def test_h_creation_trend_marks_stale_snapshot(monkeypatch, quiet_sync_state):
    """h) 一年前的快照 ⇒ stale=True + stale_snapshot + stale_notice（前端据此标注"基于 X 前"）。"""
    old = (datetime.now() - timedelta(days=360)).isoformat()

    def _dates(platform, rank_type, gender, category, days=30):
        return ["2025-01-01"]

    monkeypatch.setattr(ranking_api, "_list_history_dates", _dates)
    monkeypatch.setattr(ranking_api, "_read_history", lambda *a, **k: _history_file(old))

    async def _fake_trend(*args, **kwargs):
        return {"success": True, "source": "heuristic", "data_as_of": "2025-01-01", "inspirations": []}

    monkeypatch.setattr("app.services.creation_trend_service.generate_creation_trend", _fake_trend)

    res = await get_creation_trend(platform="fanqie", rank_type="阅读榜", gender="male", category="传统玄幻", force=False, date_str="")
    assert res["stale"] is True
    assert res["stale_reason"] == STALE_STALE_SNAPSHOT
    assert res["snapshot_at"] == old
    assert "stale_notice" in res
    assert res["age_seconds"] > EXPIRE_WINDOW_SECONDS


@pytest.mark.asyncio
async def test_h2_creation_trend_no_snapshot(monkeypatch, quiet_sync_state):
    """h) 没有任何存档 ⇒ 直接说 source=empty 且 stale/no_snapshot，不生成"看起来最新"的推荐。"""
    monkeypatch.setattr(ranking_api, "_list_history_dates", lambda *a, **k: [])

    res = await get_creation_trend(platform="fanqie", rank_type="阅读榜", gender="male", category="传统玄幻", force=False, date_str="")
    assert res["success"] is False
    assert res["stale"] is True
    assert res["stale_reason"] == STALE_NO_SNAPSHOT
    assert "inspirations" not in res


# ============================== 同步状态：真实字段 ==============================

@pytest.fixture
def tmp_sync_state(monkeypatch, tmp_path):
    """把同步状态文件指到临时目录，别污染真实 data/。"""
    target = tmp_path / "ranking_sync_state.json"
    monkeypatch.setattr(RankingScheduler, "SYNC_STATE_FILE", target)
    return target


def test_i_consecutive_failures_accumulate_then_reset(tmp_sync_state):
    """g/i) 连续 3 次失败 ⇒ consecutive_failures=3 且 last_sync_error 有内容；成功一次全部清零。"""
    sched = RankingScheduler()
    for i in range(3):
        sched.record_sync_result(False, f"第{i + 1}次失败：抓取超时")
    state = sched.sync_state()
    assert state["consecutive_failures"] == 3
    assert "抓取超时" in state["last_sync_error"]
    assert state["last_sync_attempt_at"]
    assert state["last_sync_success_at"] is None

    sched.record_sync_result(True, "成功 12/12")
    state = sched.sync_state()
    assert state["consecutive_failures"] == 0
    assert state["last_sync_error"] is None
    assert state["last_sync_success_at"]


def test_i2_sync_state_survives_restart(tmp_sync_state):
    """i) 状态落盘：进程重启后仍答得出"上次同步成没成"，不靠内存推测。"""
    RankingScheduler().record_sync_result(False, "浏览器起不来")
    reborn = RankingScheduler()
    state = reborn.sync_state()
    assert state["last_sync_error"] == "浏览器起不来"
    assert state["consecutive_failures"] == 1


@pytest.mark.asyncio
async def test_i3_sync_status_exposes_real_fields(monkeypatch, tmp_sync_state):
    """i) /ranking/sync/status 必须暴露 last_sync_at / last_sync_error / consecutive_failures。"""
    sched = RankingScheduler()
    sched.record_sync_result(False, "第三次失败：站点限流")

    async def _config(platform):
        return SimpleNamespace(
            last_sync_at=None,
            next_sync_at=None,
            sync_frequency="daily",
            is_auto_sync=True,
        )

    async def _latest(platform):
        return (datetime.now() - timedelta(hours=5)).isoformat()

    monkeypatch.setattr(ranking_api.RankingService, "get_sync_config", _config)
    monkeypatch.setattr(ranking_api.RankingService, "get_latest_book_updated_at", _latest)
    monkeypatch.setattr(ranking_api, "ranking_scheduler", sched)

    res = await get_sync_status(platform="fanqie")
    assert res.consecutive_failures == 1
    assert res.last_sync_error and "站点限流" in res.last_sync_error
    assert res.last_sync_at  # 数据真正写入的最新时刻（行内 updated_at）
    assert res.last_sync_attempt_at


def test_j_persisted_state_is_plain_json(tmp_sync_state):
    """i) 落盘内容可读、字段名与接口一致（人工排障不用猜）。"""
    import json

    RankingScheduler().record_sync_result(True, "ok")
    data = json.loads(tmp_sync_state.read_text(encoding="utf-8"))
    for key in ("last_sync_attempt_at", "last_sync_success_at", "last_sync_error", "consecutive_failures"):
        assert key in data
    assert data["consecutive_failures"] == 0
