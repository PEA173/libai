"""
T-478 回归：午夜调度重活不得阻塞事件循环。

背景：00:00 榜单同步 + 字体全量对账曾把同步 sqlite3 扫描/文件清理直接跑在
事件循环线程上，/api/health 连续数分钟超时（详见 docs/evidence/T-478）。

看门狗机制：并发心跳协程每 10ms 记录一次 loop.time() 间隔；被测协程里的
同步重活若仍跑在事件循环线程上（未挪 asyncio.to_thread），心跳间隔会出现
≥ 模拟耗时（0.5s）的缺口，max_gap < 0.25s 的断言即失败。同时断言每个重活
替身执行时的 threading.get_ident() != 事件循环线程。

替身原则：只 fake 叶子（文件清理 / DB 扫描 / HTTP 检测），被测函数
（reconcile_fresh_font_mapping / reconcile_downloaded_novels /
font_health_check_job / sync_ranking_job）全部跑真实实现；
测试绝不触真实 backend/data 与 pua_mapping_dynamic.json。
"""

import asyncio
import threading
import time

import pytest

import app.core.scheduler as scheduler_mod
import app.services.crawler_simple as crawler_simple_mod
import app.services.cookie_manager as cookie_manager_mod
import app.services.font_detector as font_detector_mod
import app.services.font_sync_reconciler as fsr

SLOW_SLEEP = 0.5  # 模拟同步重活耗时（若跑在循环线程上，心跳缺口必然 ≥ 此值）
MAX_GAP_LIMIT = 0.25  # 看门狗阈值：对模拟耗时留 2 倍判别余量


class LoopBlockWatchdog:
    """测量事件循环被同步代码阻塞的最大时长。"""

    def __init__(self, interval: float = 0.01):
        self._interval = interval
        self._gaps: list = []
        self._stop = asyncio.Event()
        self._task: asyncio.Task = None  # type: ignore[assignment]

    async def _beat(self) -> None:
        loop = asyncio.get_running_loop()
        last = loop.time()
        while not self._stop.is_set():
            await asyncio.sleep(self._interval)
            now = loop.time()
            self._gaps.append(now - last)
            last = now

    async def __aenter__(self) -> "LoopBlockWatchdog":
        self._task = asyncio.create_task(self._beat())
        # 预热心跳：create_task 不会立刻执行，不预热的话「首次心跳前」的阻塞是盲区
        await asyncio.sleep(self._interval * 5)
        return self

    async def __aexit__(self, *exc) -> None:
        self._stop.set()
        await self._task
        await asyncio.sleep(0)  # 让 to_thread 的收尾回调落地

    @property
    def max_gap(self) -> float:
        return max(self._gaps) if self._gaps else 0.0


class _SlowSyncCall:
    """同步重活替身：睡 SLOW_SLEEP 秒并记录执行线程。"""

    def __init__(self, recorder: dict, result=None):
        self._recorder = recorder
        self._result = result
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        self._recorder["threads"].append(threading.get_ident())
        time.sleep(SLOW_SLEEP)
        return self._result


class _FakeCrawler:
    """fanqie crawler 替身：内存映射广播与 Playwright 采集全部变成空操作。"""

    def __init__(self):
        self._pua_mapping: dict = {}

    def _load_pua_mapping(self) -> dict:
        return {}

    async def _post_sync_pua_fix(self):
        return None

    async def _refresh_ranking_books_pua(self, mapping):
        return None

    async def _harvest_plaintext_anchors_via_playwright(self, *args, **kwargs):
        return {"books": 0, "chapters": 0, "new_mappings": 0, "mismatch": 0}


def _patch_reconcile_leaves(monkeypatch, recorder: dict) -> list:
    """把 reconcile_fresh_font_mapping 的同步重活换成慢速替身。

    返回持久化替身的收件箱（断言用）；持久化替身为纯记录、绝不写真实文件。
    """
    persist_inbox: list = []

    monkeypatch.setattr(fsr, "purge_font_caches", _SlowSyncCall(recorder, result=0))
    monkeypatch.setattr(
        fsr, "reconcile_stored_ranking_books", _SlowSyncCall(recorder, result=0)
    )
    monkeypatch.setattr(
        fsr,
        "_reconcile_download_dbs_sync",
        _SlowSyncCall(recorder, result=(0, set(), {})),
    )
    monkeypatch.setattr(
        fsr,
        "_persist_dynamic_mapping",
        lambda candidates: persist_inbox.append(dict(candidates)),
    )

    # 异步叶子：字体检测（无字体 URL ⇒ 跳过字形解析）与明文对账
    async def fake_check_font_change():
        return {"changed": False, "font_urls": [], "error": None}

    async def fake_rebuild_via_comparison(*args, **kwargs):
        return {"mapping": {}}

    monkeypatch.setattr(
        font_detector_mod.font_detector, "check_font_change", fake_check_font_change
    )
    monkeypatch.setattr(
        font_detector_mod.mapping_rebuilder,
        "rebuild_via_comparison",
        fake_rebuild_via_comparison,
    )

    # 爬虫内存广播：换成替身 crawler，避免读真实映射文件
    monkeypatch.setattr(
        crawler_simple_mod.crawler_manager, "crawlers", {"fanqie": _FakeCrawler()}
    )
    return persist_inbox


async def test_watchdog_detects_deliberate_loop_blocking():
    """看门狗自检：同步 sleep 直接跑在循环线程上时必须被抓到（防假绿）。"""
    async with LoopBlockWatchdog() as watchdog:
        time.sleep(SLOW_SLEEP)  # 故意阻塞事件循环（=修复前的旧行为）

    assert watchdog.max_gap >= SLOW_SLEEP * 0.8, (
        f"看门狗失效：故意阻塞 {SLOW_SLEEP}s 只测到 {watchdog.max_gap:.3f}s"
    )


async def test_reconcile_fresh_font_mapping_offloads_sync_work(monkeypatch):
    """全量对账管道的同步重活（purge/存量修复/下载库修复）必须在循环线程之外。"""
    recorder = {"threads": []}
    persist_inbox = _patch_reconcile_leaves(monkeypatch, recorder)
    loop_thread = threading.get_ident()  # 异步测试体本身跑在事件循环线程上

    async with LoopBlockWatchdog() as watchdog:
        mapping = await fsr.reconcile_fresh_font_mapping(force_purge=True)

    assert isinstance(mapping, dict)
    # 三类同步重活都被真实触发（防止替身没接上、测试空转假绿）
    assert recorder["threads"], "同步重活替身未被调用，测试没有覆盖到目标路径"
    assert all(t != loop_thread for t in recorder["threads"]), (
        "同步重活跑在事件循环线程上"
    )
    # 持久化走了替身且未写真实映射文件
    assert isinstance(persist_inbox, list)
    assert watchdog.max_gap < MAX_GAP_LIMIT, (
        f"事件循环被阻塞 {watchdog.max_gap:.3f}s（阈值 {MAX_GAP_LIMIT}s）"
    )


async def test_font_health_check_job_offloads_check_health(monkeypatch):
    """5 分钟体检 job：check_health（同步纯函数）必须在循环线程之外。"""

    class _FakeCookieManager:
        def __init__(self):
            self.successes = 0
            self.failures = 0

        def get_health(self):
            return {"level": "ok"}

        def record_success(self):
            self.successes += 1

        def record_failure(self):
            self.failures += 1

    class _FakeHealthChecker:
        def check_health(self, mapping, sample_text):
            recorder["threads"].append(threading.get_ident())
            time.sleep(SLOW_SLEEP)
            return {
                "total_pua": 2,
                "mapped": 2,
                "unmapped": 0,
                "health_rate": 1.0,
                "unmapped_chars": [],
                "is_healthy": True,
                "sample_empty": False,
                "structure": {},
            }

    recorder = {"threads": []}
    loop_thread = threading.get_ident()
    fake_cookies = _FakeCookieManager()

    async def fake_check_font_change():
        return {"changed": False, "html_sample": "\ue52e\ue530 测试样本", "error": None}

    monkeypatch.setattr(
        font_detector_mod.font_detector, "check_font_change", fake_check_font_change
    )
    monkeypatch.setattr(font_detector_mod, "health_checker", _FakeHealthChecker())
    monkeypatch.setattr(
        crawler_simple_mod.crawler_manager, "crawlers", {"fanqie": _FakeCrawler()}
    )
    monkeypatch.setattr(cookie_manager_mod, "cookie_manager", fake_cookies)

    async with LoopBlockWatchdog() as watchdog:
        await scheduler_mod.font_health_check_job()

    assert recorder["threads"], "check_health 替身未被调用，测试没有覆盖到目标路径"
    assert fake_cookies.successes == 1, "字体检测成功后应反馈 cookie 健康度"
    assert all(t != loop_thread for t in recorder["threads"]), (
        "check_health 跑在事件循环线程上"
    )
    assert watchdog.max_gap < MAX_GAP_LIMIT, (
        f"事件循环被阻塞 {watchdog.max_gap:.3f}s（阈值 {MAX_GAP_LIMIT}s）"
    )


async def test_sync_ranking_job_does_not_block_loop(monkeypatch):
    """00:00 榜单同步 job 端到端：对账管道重活全部在循环线程之外。"""
    recorder = {"threads": []}
    _patch_reconcile_leaves(monkeypatch, recorder)
    loop_thread = threading.get_ident()

    class _FakeRankingScheduler:
        def __init__(self):
            self.calls = 0

        async def sync_all_categories(self, *args, **kwargs):
            self.calls += 1
            return {"success": True, "message": "替身同步完成"}

    fake_sched = _FakeRankingScheduler()
    monkeypatch.setattr(scheduler_mod, "ranking_scheduler", fake_sched)

    async with LoopBlockWatchdog() as watchdog:
        await scheduler_mod.sync_ranking_job()

    assert fake_sched.calls == 1, "榜单同步未被触发"
    assert recorder["threads"], "同步重活替身未被调用，测试没有覆盖到目标路径"
    assert all(t != loop_thread for t in recorder["threads"]), (
        "同步重活跑在事件循环线程上"
    )
    assert watchdog.max_gap < MAX_GAP_LIMIT, (
        f"事件循环被阻塞 {watchdog.max_gap:.3f}s（阈值 {MAX_GAP_LIMIT}s）"
    )
