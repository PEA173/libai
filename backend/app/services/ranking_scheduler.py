"""
榜单定时任务调度器 V22.1 — 无感知全量同步

核心优化:
1. Playwright 浏览器内抓取 — 拦截 XHR + 提取 SSR + 滚动加载，100% Web 端数据
2. 共享浏览器上下文 — 批量同步时复用浏览器，避免重复创建
3. 增量跳过: 已同步且未过期的分类直接跳过
4. 优先级队列: 用户当前浏览分类优先同步
5. 分类级进度回调: 每完成一个分类立即通知前端

数据通道:
- Playwright 浏览器内抓取：100% 与 fanqienovel.com 页面数据一致（唯一通道）
- snssdk API 已废弃：返回移动端数据，与 Web 端不一致
- JSON API 已废弃：需要 msToken + a_bogus 反爬参数，后端无法获取

V22.1: 废弃 snssdk，统一使用 Playwright 浏览器内抓取，确保 100% 匹配。
"""
import asyncio
import json
import os
from pathlib import Path
from typing import List, Dict, Optional, Callable, Awaitable
from datetime import datetime, timedelta
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from app.services.crawler_simple import FanqieCrawler, UNKNOWN_STATUS
from app.services import ranking_service as _ranking_service
from app.services.ranking_service import (
    RankingService,
    FAILING_THRESHOLD,
    PROBE_INTERVAL_MINUTES,
    build_sync_status,
    run_probe_cycle,
)
from app.models.ranking import (
    RankingBook,
    SYNC_FREQUENCY_OPTIONS,
    split_sub_category_and_last_chapter,
)
import logging

logger = logging.getLogger(__name__)


# ============================================================
# V18.1 修复：直接使用 FanqieCrawler.CATEGORY_MAP 作为唯一分类源
# ============================================================

def _build_fanqie_categories() -> Dict:
    """从 FanqieCrawler.CATEGORY_MAP 动态构建调度用分类配置"""
    cat_map = FanqieCrawler.CATEGORY_MAP
    result = {}
    for gender, name_to_id in cat_map.items():
        result[gender] = {
            "阅读榜": list(name_to_id.values()),
            "新书榜": list(name_to_id.values()),
        }
    return result

def _build_category_name_map() -> Dict[int, str]:
    """构建 category_id → category_name 的反向映射（仅用于日志）"""
    name_map = {}
    for gender, cat_map in FanqieCrawler.CATEGORY_MAP.items():
        for name, cid in cat_map.items():
            name_map[cid] = name
    return name_map

FANQIE_CATEGORIES = _build_fanqie_categories()
CATEGORY_MAP = _build_category_name_map()


def get_platform_total_categories(platform: str = "fanqie") -> int:
    """计算指定平台的全量分类任务总数（S-24：用于在触发同步时如实汇报总分类数，防止返回硬编码 0）"""
    if platform == "fanqie":
        return sum(
            len(cids)
            for rank_types in FANQIE_CATEGORIES.values()
            for cids in rank_types.values()
        )
    return 0


class RankingScheduler:
    """榜单定时任务调度器 V21.0"""

    # T-203：同步状态落盘（正式版走 LIZUI_DATA_DIR 避免升级清空）。
    SYNC_STATE_FILE = Path(
        os.environ.get("LIZUI_DATA_DIR", "").strip()
        or str(Path(__file__).resolve().parent.parent.parent / "data")
    ) / "ranking_sync_state.json"

    def __init__(self):
        self.crawler = FanqieCrawler()
        self.last_sync_duration_seconds: float | None = None
        self.is_running = False
        self.current_task = None
        # T-203：真实同步状态（不是"最近有数据写入"这种推测）
        self.last_sync_attempt_at: Optional[str] = None
        self.last_sync_success_at: Optional[str] = None
        self.last_sync_error: Optional[str] = None
        self.last_sync_error_at: Optional[str] = None
        self.consecutive_failures = 0
        # T-202：指纹探测（30 分钟一轮；变化才全量抓 + 落快照）
        self.last_probe_at: Optional[str] = None
        self._probe_running = False
        self._probe_job_handle = None
        self._probe_task: Optional[asyncio.Task] = None
        self._load_sync_state()
        # V21.0: 分类级进度追踪
        self.sync_progress: Dict = {
            "total": 0,
            "completed": 0,
            "success": 0,
            "failed": 0,
            "skipped": 0,
            "current_category": "",
            "phase": "idle",  # idle / syncing / done
            "started_at": None,
            "details": [],
        }

    # ------------------------------------------------------------------
    # T-238: 同步落快照（所有同步通道共用）
    # ------------------------------------------------------------------
    @staticmethod
    async def _write_board_snapshot(
        books: List[RankingBook], task: Dict, platform: str, source: str
    ) -> Dict:
        """ranking_books 落库后立刻按同一批书落快照。

        为什么放在"每个分类的同步里"而不是收尾阶段一次性扫库：一本书的
        (channel, board_name, category) 只有这一刻是确定的，收尾再猜等于二次解释。
        失败不吞也不假成功：返回 snapshot_error，由调用方原样上报。
        """
        try:
            result = await _ranking_service.record_board_snapshot(
                books,
                platform=platform,
                gender=task["gender"],
                rank_type=task["rank_type"],
                category=task["category_name"],
                source=source,
                snapshot_at=datetime.now(),
            )
            return {
                "snapshot_written": bool(result.get("written")),
                "snapshot_rows": int(result.get("rows") or 0),
                "snapshot_reason": result.get("reason"),
                "snapshot_error": None,
            }
        except Exception as e:
            logger.error(
                f"[T-238] 【{task['category_name']}】{task['gender']}/{task['rank_type']} "
                f"快照写入失败（ranking_books 已落库，快照未落）: {e}"
            )
            return {
                "snapshot_written": False,
                "snapshot_rows": 0,
                "snapshot_reason": None,
                "snapshot_error": f"{e}",
            }

    # ------------------------------------------------------------------
    # V21.0: BookInfo → RankingBook 转换（复用逻辑提取）
    # ------------------------------------------------------------------
    @staticmethod
    def _bookinfo_to_ranking_books(
        books_data, task: Dict, platform: str
    ) -> List[RankingBook]:
        """将 BookInfo 列表转换为 RankingBook 列表"""
        books = []
        for book_data in books_data:
            # T-104：这里原来的 `sub_category=book_data.sub_category` 是纯透传——
            # 上游任何一条通道把章名塞进 sub_category，错位值就会一路走到库里。
            # 现在统一过拆分器：真·子分类留在 sub_category，章名转进 last_chapter_title。
            sub_category, last_chapter_title = split_sub_category_and_last_chapter(
                getattr(book_data, "sub_category", None),
                getattr(book_data, "last_chapter_title", None),
            )
            book = RankingBook(
                book_id=book_data.id,
                rank=book_data.rank,
                name=book_data.name,
                author=book_data.author,
                category=task["category_name"],
                sub_category=sub_category,
                last_chapter_title=last_chapter_title,
                words=book_data.words,
                # T-106：BookInfo 用 None/UNKNOWN_STATUS 表示"平台没给"。
                # RankingBook 的 status 是非空 str（见 app/models/ranking.py），
                # 空值在这里归一成"未知"，绝不默认成"连载中"/"已完结"。
                status=book_data.status or UNKNOWN_STATUS,
                platform=platform,
                # heat 的 None 由 RankingBook 的数值解析器归一成 0（列是 INTEGER）。
                heat=book_data.heat,
                # T-106：涨跌方向的 None（没有数据源）落成 schema 的"无信号"取值 stable。
                # 它表示"没有涨跌信号"，不等于"这书没动"——库里只有这三个取值可选。
                heat_trend=book_data.heat_trend or "stable",
                # V22.10: 涨跌幅度必须在这条**共用转换器**里带上。
                # 只改各采集通道而不改这里，结果就是 heat_trend 有 up/down、
                # rank_pos_diff 整列恒 0（实测 2026-10-02 全量同步后 0/2222）。
                rank_pos_diff=getattr(book_data, "rank_pos_diff", 0) or 0,
                weekly_clicks=book_data.weekly_clicks,
                collection_count=book_data.collection_count,
                # T-106：rating 列是非空 float 且没有解析器，None 会在这一层直接
                # 抛 ValidationError（整批入库全灭）。所以未知在这里落成 0.0：
                # 界面按 0 显示"平台未提供"，不是"0 分"。
                rating=book_data.rating if book_data.rating is not None else 0.0,
                tags=json.dumps(book_data.tags) if book_data.tags else "[]",
                description=book_data.description or "",
                cover_url=book_data.cover_url or "",
                rank_type=task["rank_type"],
                gender=task["gender"],
            )
            books.append(book)
        return books

    # ------------------------------------------------------------------
    # V22.1: 快速单分类抓取（Playwright 浏览器内抓取，100% Web 端数据）
    # ------------------------------------------------------------------
    async def _fetch_single_category_fast(self, task: Dict, platform: str, shared_context=None) -> Dict:
        """
        V22.1 快速抓取单个分类:
        1. Playwright 浏览器内抓取（拦截 XHR + SSR + 滚动加载，100% Web 端数据）
        2. 保存数据后立即返回
        3. 失败则降级到完整 Playwright 模式（get_ranking）
        
        V22.2: 支持 shared_context，批量同步时复用同一个浏览器，避免每分类启动独立 Chromium。
        """
        cat_name = task["category_name"]
        try:
            # 第一通道: Playwright 浏览器内抓取（100% Web 端数据）
            books_data = await self.crawler.get_ranking_fast(
                rank_type=task["rank_type"],
                gender=task["gender"],
                category=cat_name,
                shared_context=shared_context,
            )

            if books_data and len(books_data) > 0:
                books = self._bookinfo_to_ranking_books(books_data, task, platform)
                if await RankingService.save_books(books):
                    snap = await self._write_board_snapshot(books, task, platform, "playwright")
                    return {
                        "category": cat_name,
                        "gender": task["gender"],
                        "rank_type": task["rank_type"],
                        "status": "success",
                        "count": len(books),
                        "source": "playwright",
                        **snap,
                    }
                else:
                    return {"category": cat_name, "status": "save_failed", "count": 0}

            # 第二通道: get_ranking_fast 失败 → 降级完整 Playwright
            logger.info(f"[降级] 【{cat_name}】Playwright 快速通道失败，降级完整模式")
            books_data = await self.crawler.get_ranking(
                rank_type=task["rank_type"],
                gender=task["gender"],
                category=cat_name,
            )

            if books_data and len(books_data) > 0:
                books = self._bookinfo_to_ranking_books(books_data, task, platform)
                if await RankingService.save_books(books):
                    snap = await self._write_board_snapshot(books, task, platform, "playwright_full")
                    return {
                        "category": cat_name,
                        "gender": task["gender"],
                        "rank_type": task["rank_type"],
                        "status": "success",
                        "count": len(books),
                        "source": "playwright_full",
                        **snap,
                    }
                else:
                    return {"category": cat_name, "status": "save_failed", "count": 0}
            else:
                return {"category": cat_name, "status": "no_data", "count": 0}

        except Exception as e:
            logger.error(f"抓取 {cat_name} 失败: {e}")
            return {"category": cat_name, "status": "error", "error": str(e)}

    # ------------------------------------------------------------------
    # 原有 Playwright 模式（保留作为完整模式）
    # ------------------------------------------------------------------
    async def _fetch_single_category(self, task: Dict, platform: str) -> Dict:
        """抓取单个分类（Playwright 完整版）"""
        try:
            logger.info(f"正在抓取: {task['gender']} - {task['rank_type']} - {task['category_name']}")
            books_data = await self.crawler.get_ranking(
                rank_type=task["rank_type"],
                gender=task["gender"],
                category=task["category_name"],
            )
            if books_data and len(books_data) > 0:
                books = self._bookinfo_to_ranking_books(books_data, task, platform)
                if await RankingService.save_books(books):
                    snap = await self._write_board_snapshot(books, task, platform, "playwright_full")
                    return {
                        "category": task["category_name"],
                        "gender": task["gender"],
                        "rank_type": task["rank_type"],
                        "status": "success",
                        "count": len(books),
                        **snap,
                    }
                else:
                    return {"category": task["category_name"], "status": "save_failed", "count": 0}
            else:
                return {"category": task["category_name"], "status": "no_data", "count": 0}
        except Exception as e:
            logger.error(f"抓取 {task['category_name']} 失败: {e}")
            return {"category": task["category_name"], "status": "error", "error": str(e)}

    # ------------------------------------------------------------------
    # V21.0: 增量检查 — 判断分类是否需要重新同步
    # ------------------------------------------------------------------
    async def _needs_sync(self, task: Dict, max_age_minutes: int = 30) -> bool:
        """
        检查分类是否需要重新同步。
        如果上次同步时间在 max_age_minutes 以内，跳过。
        """
        try:
            last_update = await RankingService.get_last_update_time(
                platform="fanqie",
                rank_type=task["rank_type"],
                gender=task["gender"],
                category=task["category_name"],
            )
            if last_update is None:
                return True  # 从未同步过
            cutoff = datetime.now() - timedelta(minutes=max_age_minutes)
            return last_update < cutoff
        except Exception:
            return True  # 查询失败时保守地重新同步

    # ------------------------------------------------------------------
    # V21.0: 核心 — 无感知全量同步
    # ------------------------------------------------------------------
    async def sync_all_categories(
        self,
        platform: str = "fanqie",
        fast_mode: bool = True,
        priority_category: Optional[str] = None,
        incremental: bool = True,
        progress_callback: Optional[Callable[[Dict], Awaitable[None]]] = None,
        from_background_task: bool = False,
    ) -> Dict:
        """
        V22.1 无感知全量同步（Playwright 浏览器内抓取，100% Web 端数据）。

        参数:
            platform: 平台 ID
            fast_mode: True=Playwright 快速模式(并发3), False=完整 Playwright(并发1)
            priority_category: 优先同步的分类名（用户当前浏览的分类）
            incremental: True=跳过近期已同步的分类, False=强制全量
            progress_callback: 每完成一个分类时的回调 (async)
            from_background_task: True=由后台任务持有运行锁，不在此重复拦截或重置运行状态
        """
        if self.is_running and not from_background_task:
            logger.warning("同步任务正在运行中，跳过本次请求")
            return {"success": False, "message": "同步任务正在运行中"}

        self.is_running = True
        start_time = datetime.now()

        # 初始化进度
        self.sync_progress = {
            "total": 0,
            "completed": 0,
            "success": 0,
            "failed": 0,
            "skipped": 0,
            "current_category": "",
            "phase": "syncing",
            "started_at": start_time.isoformat(),
            "details": [],
        }

        results = {"total": 0, "success": 0, "failed": 0, "skipped": 0, "details": []}

        try:
            mode_label = "快速(HTTP)" if fast_mode else "完整(Playwright)"
            logger.info(f"[V21.0] 开始同步 {platform} 所有分类 [{mode_label}]")

            # ---- 构建任务列表 ----
            all_tasks = []
            for gender, rank_types in FANQIE_CATEGORIES.items():
                for rank_type, category_ids in rank_types.items():
                    for category_id in category_ids:
                        category_name = CATEGORY_MAP.get(category_id, f"分类{category_id}")
                        all_tasks.append({
                            "gender": gender,
                            "rank_type": rank_type,
                            "category_id": category_id,
                            "category_name": category_name,
                        })

            # ---- V21.0: 增量跳过 ----
            tasks_to_sync = []
            skipped_count = 0
            if incremental:
                max_age = 30  # 30 分钟内同步过的分类跳过
                for t in all_tasks:
                    if await self._needs_sync(t, max_age_minutes=max_age):
                        tasks_to_sync.append(t)
                    else:
                        skipped_count += 1
                logger.info(f"[增量] 跳过 {skipped_count} 个近期已同步分类，需同步 {len(tasks_to_sync)} 个")
            else:
                tasks_to_sync = all_tasks

            # ---- V21.0: 优先级排序（用户当前浏览分类排最前） ----
            if priority_category and tasks_to_sync:
                def _priority_key(t):
                    return 0 if t["category_name"] == priority_category else 1
                tasks_to_sync.sort(key=_priority_key)
                logger.info(f"[优先级] 用户当前分类 【{priority_category}】 将最先同步")

            results["total"] = len(tasks_to_sync)
            results["skipped"] = skipped_count
            self.sync_progress["total"] = len(tasks_to_sync)
            self.sync_progress["skipped"] = skipped_count

            if not tasks_to_sync:
                logger.info("[V21.0] 所有分类均为最新数据，无需同步")
                self.sync_progress["phase"] = "done"
                # T-205：这条提前 return 就是 next_sync_at 冻结在过去的元凶——
                # 旧代码在这里既不重算下次同步时间，也直接记"成功"而不看库里有没有行。
                summary = await RankingService.finalize_sync(
                    platform, source="incremental_skip", persisted=0
                )
                self._record_finalized(
                    summary, fallback_message=f"所有分类均为最新（跳过 {skipped_count} 个）"
                )
                return {
                    "success": not summary.get("error"),
                    "message": f"所有分类均为最新（跳过 {skipped_count} 个）",
                    "elapsed_seconds": 0,
                    "results": results,
                    "books_count": summary.get("books_count"),
                    "next_sync_at": summary.get("next_sync_at"),
                    "error": summary.get("error"),
                }

            # ---- 并发控制 ----
            # V22.2: 共享浏览器后单分类开销大幅下降，并发 8 在速度与 CPU 占用间取平衡，
            # 避免同步期间挤占资源导致模型探活超时（信号灯瞬时“离线”误报）
            # V22.7: domcontentloaded 提速后单页开销进一步下降，并发提升至 10
            # 并发实测（2026-10-02）：10 → 67s、20 → 95s（站点限流，越高越慢）
            # 保持 10。想再快只能减少请求数（如只同步单一榜单，74 个请求 ≈ 33s）。
            concurrency = 10 if fast_mode else 5
            semaphore = asyncio.Semaphore(concurrency)

            async def _do_fetch(task, shared_context=None):
                async with semaphore:
                    self.sync_progress["current_category"] = task["category_name"]
                    if fast_mode:
                        result = await self._fetch_single_category_fast(task, platform, shared_context)
                    else:
                        result = await self._fetch_single_category(task, platform)

                    # 更新进度
                    self.sync_progress["completed"] += 1
                    if result.get("status") == "success":
                        self.sync_progress["success"] += 1
                        results["success"] += 1
                    else:
                        self.sync_progress["failed"] += 1
                        results["failed"] += 1
                    results["details"].append(result)
                    self.sync_progress["details"].append(result)

                    # 分类级进度回调
                    if progress_callback:
                        try:
                            await progress_callback({
                                "completed": self.sync_progress["completed"],
                                "total": self.sync_progress["total"],
                                "success": self.sync_progress["success"],
                                "failed": self.sync_progress["failed"],
                                "skipped": self.sync_progress["skipped"],
                                "current_category": task["category_name"],
                                "category_result": result,
                            })
                        except Exception as cb_err:
                            logger.debug(f"进度回调异常(忽略): {cb_err}")

                    return result

            # 并发执行
            # V22.2: 快速模式下共享同一个 Chromium（仅新建标签页），避免每分类启动独立浏览器
            if fast_mode:
                from app.services.crawler_simple import _managed_browser
                try:
                    async with _managed_browser() as (_browser, shared_ctx):
                        fetch_tasks_list = [_do_fetch(task, shared_ctx) for task in tasks_to_sync]
                        await asyncio.gather(*fetch_tasks_list, return_exceptions=True)
                except Exception as browser_err:
                    # 共享浏览器启动失败 → 降级为独立浏览器模式（仅处理尚未完成的分类）
                    logger.warning(f"[V22.2] 共享浏览器异常，降级独立浏览器模式: {browser_err}")
                    done_categories = {d.get("category") for d in results["details"]}
                    remaining = [t for t in tasks_to_sync if t["category_name"] not in done_categories]
                    if remaining:
                        fetch_tasks_list = [_do_fetch(task) for task in remaining]
                        await asyncio.gather(*fetch_tasks_list, return_exceptions=True)
            else:
                fetch_tasks_list = [_do_fetch(task) for task in tasks_to_sync]
                await asyncio.gather(*fetch_tasks_list, return_exceptions=True)

            # T-205：收尾统一走 finalize_sync —— 重算 next_sync_at（> now）
            # 并校验落库行数（0 行 ⇒ no_books_persisted，不再记成功）。
            persisted = sum(
                int(d.get("count") or 0) for d in results["details"]
                if d.get("status") == "success"
            )
            summary = await RankingService.finalize_sync(
                platform, source="full_sync", persisted=persisted
            )
            # 清理过期数据（T-253：ranking_books + 快照表一起清，不新增定时器）
            cleanup = await RankingService.clear_old_data(platform)
            logger.info(
                f"[T-253] 同步收尾清理: ranking_books 删除 {cleanup.get('books_deleted')} 行 / "
                f"快照删除 {cleanup.get('snapshots_deleted')} 行"
            )

            # T-238：收尾必须核对"榜里有书的每个分类，今天是否都有快照"。
            # 只报"抓了几个分类"是不够的：抓取成功 ≠ 快照落了（修之前就是这样，
            # 240 行快照只有 2 个分类，而 ranking_books 有 72 个榜）。
            coverage = await RankingService.snapshot_coverage(platform)
            snapshot_errors = [
                d for d in results["details"]
                if isinstance(d, dict) and d.get("snapshot_error")
            ]
            if coverage.get("missing"):
                logger.error(
                    f"[T-238] 快照覆盖不足: 期望 {coverage.get('expected')} 个榜，"
                    f"覆盖 {coverage.get('covered')} 个，缺 {len(coverage.get('missing'))} 个: "
                    f"{coverage.get('missing')[:3]}{'...' if len(coverage.get('missing')) > 3 else ''}"
                )
            else:
                logger.info(
                    f"[T-238] 快照覆盖核对通过: {coverage.get('covered')}/{coverage.get('expected')} 个榜"
                )

            elapsed = (datetime.now() - start_time).total_seconds()
            self.last_sync_duration_seconds = elapsed
            self.sync_progress["phase"] = "done"
            logger.info(
                f"[V21.0] 落库校验: 本轮抓取 {persisted} 条 / 库内 {summary.get('books_count')} 行 / "
                f"next_sync_at={summary.get('next_sync_at')} error={summary.get('error')}"
            )
            # T-203：整轮一个分类都没成功 = 失败；T-205：0 行落库也 = 失败
            if results["total"] > 0 and results["success"] == 0:
                self.record_sync_result(
                    False,
                    f"{results['total']} 个分类全部同步失败（失败 {results['failed']}）",
                )
            else:
                self._record_finalized(
                    summary,
                    fallback_message=(
                        f"成功 {results['success']}/{results['total']}，"
                        f"失败 {results['failed']}"
                    ),
                )
            logger.info(
                f"[V21.0] 同步完成，耗时 {elapsed:.1f}s，"
                f"成功 {results['success']}/{results['total']}，"
                f"跳过 {results['skipped']}，失败 {results['failed']}"
            )

            missing = coverage.get("missing") or []
            return {
                "success": not summary.get("error"),
                "message": (
                    f"同步完成，成功 {results['success']}/{results['total']} 个分类（{elapsed:.1f}s）"
                    + (f"；{len(missing)} 个分类未落快照" if missing else "")
                ),
                "elapsed_seconds": elapsed,
                "results": results,
                "books_count": summary.get("books_count"),
                "next_sync_at": summary.get("next_sync_at"),
                "snapshot_coverage": coverage,
                "snapshots_deleted": cleanup.get("snapshots_deleted"),
                "cleanup": cleanup,
                "snapshot_errors": [d.get("category") for d in snapshot_errors],
                "error": summary.get("error"),
            }

        except Exception as e:
            logger.error(f"同步任务异常: {e}")
            self.record_sync_result(False, f"同步任务异常: {str(e)}")
            return {"success": False, "message": f"同步任务异常: {str(e)}"}
        finally:
            if not from_background_task:
                self.is_running = False

    # ------------------------------------------------------------------
    # T-205：按「库里到底有几行」记这一轮的真实结果
    # ------------------------------------------------------------------
    def _record_finalized(self, summary: Dict, *, fallback_message: str = "") -> None:
        """收尾口径：落库 0 行就不是成功，错误字面量必须是 no_books_persisted。

        修之前的病根：sync_all_categories 只要抓取没抛异常就 record_sync_result(True)，
        于是 /ranking/sync/status 报 last_sync_error=null 而 ranking_books 可以是 0 行
        （状态与事实相反）。现在成功与否由 finalize_sync 的 books_count 说话。
        """
        error = summary.get("error")
        if error:
            self.record_sync_result(False, error)
            logger.error(
                f"[sync-finalize] 落库校验失败: {error} "
                f"（books_count={summary.get('books_count')} 本轮抓取={summary.get('persisted')}）"
            )
            return
        self.record_sync_result(
            True,
            f"{fallback_message}；库内 {summary.get('books_count')} 本，"
            f"下次同步 {summary.get('next_sync_at')}",
        )

    # ------------------------------------------------------------------
    # 获取实时进度
    # ------------------------------------------------------------------
    def get_sync_progress(self) -> Dict:
        """返回当前同步的实时进度"""
        return dict(self.sync_progress)

    # ------------------------------------------------------------------
    # T-203：同步状态上报（真实字段：上次尝试 / 上次成功 / 上次错误 / 连续失败）
    # ------------------------------------------------------------------
    def _load_sync_state(self) -> None:
        """从磁盘恢复上次同步状态。文件缺失/损坏按"从未同步过"处理，不编造时间。"""
        try:
            raw = self.SYNC_STATE_FILE.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning(f"[sync-state] 读取同步状态失败，按初始状态处理: {exc}")
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning(f"[sync-state] 同步状态文件无法解析，按初始状态处理: {exc}")
            return
        if not isinstance(data, dict):
            return
        self.last_sync_attempt_at = data.get("last_sync_attempt_at")
        self.last_sync_success_at = data.get("last_sync_success_at")
        self.last_sync_error = data.get("last_sync_error")
        self.last_sync_error_at = data.get("last_sync_error_at")
        try:
            self.consecutive_failures = int(data.get("consecutive_failures") or 0)
        except (TypeError, ValueError):
            self.consecutive_failures = 0

    def _persist_sync_state(self) -> None:
        try:
            self.SYNC_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.SYNC_STATE_FILE.write_text(
                json.dumps(self.sync_state(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.warning(f"[sync-state] 写入同步状态失败: {exc}")

    def record_sync_result(self, success: bool, message: str = "") -> None:
        """记一次同步尝试的结果。成功清零错误与连续失败计数，失败累加。"""
        now = datetime.now().isoformat()
        self.last_sync_attempt_at = now
        if success:
            self.last_sync_success_at = now
            self.last_sync_error = None
            self.last_sync_error_at = None
            self.consecutive_failures = 0
        else:
            self.last_sync_error = (message or "同步未成功")[:300]
            self.last_sync_error_at = now
            self.consecutive_failures += 1
        self._persist_sync_state()

    def failure_state(self) -> str:
        """连续失败状态：ok（0 次）/ degraded（1~2 次）/ failing（>=3 次，说明真的抓不到）。

        T-202：连挂 3 次必须有个显式状态，否则界面只能说"最近同步失败"，
        用户不知道这是偶发抖动还是通道已经坏了。
        """
        if self.consecutive_failures >= FAILING_THRESHOLD:
            return "failing"
        if self.consecutive_failures > 0:
            return "degraded"
        return "ok"

    def sync_state(self) -> Dict:
        """对外暴露的同步状态（/ranking/sync/status 与新鲜度判定共用同一份）。"""
        return {
            "last_sync_attempt_at": self.last_sync_attempt_at,
            "last_sync_success_at": self.last_sync_success_at,
            "last_sync_error": self.last_sync_error,
            "last_sync_error_at": self.last_sync_error_at,
            "consecutive_failures": self.consecutive_failures,
            "failure_state": self.failure_state(),
            "last_probe_at": self.last_probe_at,
            "scheduler_running": self.is_running,
        }

    # ------------------------------------------------------------------
    # T-202：指纹探测（30 分钟一轮，变化才全量抓 + 落快照）
    # ------------------------------------------------------------------
    async def probe_and_sync(self, platform: str = "fanqie", *, force_full: bool = False) -> Dict:
        """跑一轮指纹探测，并把结果记进同步状态（真实成败，不预支"更新时间"）。

        调用方拿到的 boards 里每个维度都会说清楚这一轮到底发生了什么：
        没变化（只更新 last_checked_at）/ 有变化（落快照）/ 失败（记错误，不写快照）。
        """
        if self._probe_running:
            logger.info("[指纹探测] 上一轮还在跑，跳过本次")
            return {"success": False, "skipped": True, "message": "上一轮探测仍在进行", "boards": []}
        # 批1B：探针是自动同步的一部分，用户关掉自动同步（或手动模式）后
        # 不许再每 30 分钟自行探测+同步；force_full（手动触发）不受此限。
        if not force_full:
            try:
                cfg = await RankingService.get_sync_config(platform)
                if not cfg.is_auto_sync or cfg.sync_frequency == "manual":
                    return {"success": False, "skipped": True,
                            "message": "自动同步已关闭，指纹探测跳过", "boards": []}
            except Exception as cfg_err:
                logger.warning(f"[指纹探测] 读取同步配置失败，按开启处理: {cfg_err}")
        self._probe_running = True
        try:
            summary = await run_probe_cycle(platform, force_full=force_full)
            self.last_probe_at = datetime.now().isoformat()
            # T-205：探测也是一轮"同步完成"，同样要重算 next_sync_at；并且
            # 「探测成功」不能凭空变成「库里有数据」——行数由 finalize 说了算。
            fin = await RankingService.finalize_sync(
                platform,
                source="probe",
                persisted=int(summary.get("snapshots_written") or 0),
            )
            summary["books_count"] = fin.get("books_count")
            summary["next_sync_at"] = fin.get("next_sync_at")
            if fin.get("error"):
                summary["success"] = False
                summary["error"] = fin.get("error")
                self._record_finalized(fin)
            else:
                self.record_sync_result(bool(summary.get("success")), summary.get("message", ""))
            return summary
        except Exception as e:
            message = f"指纹探测异常: {e}"
            logger.error(f"[指纹探测] {message}")
            self.record_sync_result(False, message)
            return {"success": False, "message": message, "boards": []}
        finally:
            self._probe_running = False

    async def probe_status(self, platform: str = "fanqie") -> Dict:
        """库侧真实状态 + 调度器侧真实状态，合成一份（供 /ranking/sync-status）。"""
        return await build_sync_status(platform)

    def start_probe_scheduler(self) -> Dict:
        """把 30 分钟一轮的指纹探测挂上，幂等（重复调用不会挂第二份）。

        挂哪儿：本进程已经在跑的 APScheduler（app.core.scheduler.scheduler，由 main.py
        的 lifespan 启动）。core/scheduler.py 不在 T-202 的改动白名单里，所以这里不写死
        注册语句，而是在运行时往那个 scheduler 上 add_job —— 效果一样，且不用改它。
        没有跑着的 APScheduler（单测 / 独立脚本）就退化为本进程 asyncio 循环。
        """
        if self._probe_job_handle is not None:
            return {"started": False, "reason": "already_started", "backend": "apscheduler",
                    "interval_minutes": PROBE_INTERVAL_MINUTES}
        if self._probe_task is not None and not self._probe_task.done():
            return {"started": False, "reason": "already_started", "backend": "asyncio",
                    "interval_minutes": PROBE_INTERVAL_MINUTES}

        aps = None
        try:
            from app.core.scheduler import scheduler as aps  # 延迟导入，避开循环依赖
        except Exception as exc:
            logger.warning(f"[指纹探测] 取 APScheduler 失败，退化为本进程循环: {exc}")
            aps = None

        if aps is not None and getattr(aps, "running", False):
            self._probe_job_handle = aps.add_job(
                self.probe_and_sync,
                "interval",
                minutes=PROBE_INTERVAL_MINUTES,
                id="ranking_probe_job",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            logger.info(f"[指纹探测] 已挂到 APScheduler，每 {PROBE_INTERVAL_MINUTES} 分钟一轮")
            return {"started": True, "backend": "apscheduler",
                    "interval_minutes": PROBE_INTERVAL_MINUTES}

        try:
            loop = asyncio.get_event_loop()
            self._probe_task = loop.create_task(self._probe_loop())
            logger.info(f"[指纹探测] 已启动本进程循环，每 {PROBE_INTERVAL_MINUTES} 分钟一轮")
            return {"started": True, "backend": "asyncio",
                    "interval_minutes": PROBE_INTERVAL_MINUTES}
        except Exception as exc:
            logger.error(f"[指纹探测] 启动探测循环失败: {exc}")
            return {"started": False, "reason": f"启动失败: {exc}",
                    "interval_minutes": PROBE_INTERVAL_MINUTES}

    async def _probe_loop(self) -> None:
        """没有 APScheduler 时的兜底循环：一轮结束后睡满间隔再探。"""
        while True:
            try:
                await self.probe_and_sync()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[指纹探测] 循环异常（下一轮继续）: {e}")
            await asyncio.sleep(PROBE_INTERVAL_MINUTES * 60)

    # ------------------------------------------------------------------
    # 原有单分类同步（保留）
    # ------------------------------------------------------------------
    async def sync_single_category(
        self,
        platform: str,
        rank_type: str,
        gender: str,
        category: str
    ) -> Dict:
        """同步单个分类数据"""
        try:
            logger.info(f"开始同步单个分类: {platform} - {rank_type} - {gender} - {category}")
            books_data = await self.crawler.get_ranking(
                rank_type=rank_type, gender=gender, category=category
            )
            if books_data and len(books_data) > 0:
                books = self._bookinfo_to_ranking_books(
                    books_data,
                    {"category_name": category, "rank_type": rank_type, "gender": gender},
                    platform,
                )
                if await RankingService.save_books(books):
                    # T-238：单分类同步同样要落快照（否则该分类的风向标永远没有快照）
                    snap = await self._write_board_snapshot(
                        books,
                        {"category_name": category, "gender": gender, "rank_type": rank_type},
                        platform,
                        "single_category",
                    )
                    # T-205：单分类同步也走统一收尾（否则它同样不会推进 next_sync_at）
                    fin = await RankingService.finalize_sync(
                        platform,
                        source="single_category",
                        persisted=len(books),
                    )
                    self._record_finalized(
                        fin, fallback_message=f"成功同步 {len(books)} 本书"
                    )
                    return {
                        "success": not fin.get("error") and not snap.get("snapshot_error"),
                        "message": (
                            f"成功同步 {len(books)} 本书"
                            + ("" if snap.get("snapshot_written") or snap.get("snapshot_error") is None
                               else "（快照未落：同指纹已存在）")
                            + (f"；快照写入失败: {snap['snapshot_error']}" if snap.get("snapshot_error") else "")
                        ),
                        "count": len(books),
                        "books_count": fin.get("books_count"),
                        "next_sync_at": fin.get("next_sync_at"),
                        "snapshot_written": snap.get("snapshot_written"),
                        "snapshot_error": snap.get("snapshot_error"),
                        "error": fin.get("error") or snap.get("snapshot_error"),
                    }
                else:
                    return {"success": False, "message": "保存数据失败"}
            else:
                return {"success": False, "message": "未获取到数据"}
        except Exception as e:
            logger.error(f"同步单个分类失败: {e}")
            return {"success": False, "message": f"同步失败: {str(e)}"}


# 全局调度器实例
ranking_scheduler = RankingScheduler()
