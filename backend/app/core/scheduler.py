"""APScheduler 定时任务管理"""
import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from datetime import datetime
import logging

from app.services.ranking_scheduler import ranking_scheduler
from app.services.ranking_service import RankingService
from app.models.ranking import SYNC_FREQUENCY_OPTIONS

logger = logging.getLogger(__name__)

# 批1B：自动同步按平台各建一个 job，各读各的配置、各同步各的平台。
AUTO_SYNC_PLATFORMS = ("fanqie", "qidian", "faloo", "jjwxc", "zhihu_yanyan", "qimao")


def _sync_job_id(platform: str) -> str:
    return f"ranking_sync_job_{platform}"

# 全局调度器实例
scheduler = AsyncIOScheduler()

# PUA 自愈节流与文件变更指纹（防止高频重复触发上游请求）
_LAST_COLLISION_HEAL_TS: float = 0.0
_COLLISION_HEAL_COOLDOWN_SEC: float = 3600.0
_LAST_MAPPING_FILES_SIG: str = ""
_LAST_MAPPING_RESYNC_TS: float = 0.0
_MAPPING_RESYNC_COOLDOWN_SEC: float = 1800.0


def _pua_mapping_files_signature() -> str:
    """映射文件指纹（唯一真源 pua_mapping 的全部副本+锁定表）。"""
    from app.services.pua_mapping import _files_signature

    return _files_signature()


def _real_pua_collisions(collisions: dict) -> dict:
    """过滤掉十进制/十六进制别名键（如 '58565'/'0xe4c5' 与 '\\ue4c5' 指向同一码位），仅保留真·多码位冲突。"""
    real = {}
    for ch, codes in (collisions or {}).items():
        if not isinstance(codes, (list, tuple, set)):
            continue
        pua_chars = {c for c in codes if isinstance(c, str) and len(c) == 1 and 0xE000 <= ord(c) <= 0xF8FF}
        if len(pua_chars) >= 2:
            real[ch] = sorted(pua_chars)
    return real


def _reload_crawler_pua_mapping(crawler) -> None:
    """热重载静态 + 动态 + 锁定（最高优先）PUA 映射表到共享 crawler 内存。"""
    base = crawler._load_pua_mapping()
    dm = crawler._load_dynamic_mapping()
    if dm:
        base.update(dm)
    locked = crawler._load_locked_mapping() if hasattr(crawler, "_load_locked_mapping") else {}
    if locked:
        base.update(locked)
    crawler._pua_mapping = base


async def _post_sync_pua_fix_safe():
    """
    V22.0 同步完成后自动重建字形映射 + 修正存量 ranking_books 的残余 PUA 字符。

    - 引入原因：定时同步 / 手动立即同步路径此前不调 _post_sync_pua_fix，
      导致番茄字体轮换后即便新映射进了 JSON，存量数据仍带残留 PUA 不被回扫修正。
    - 与 ranking.py _background_sync_task 末端的后置修正保持一致，
      使「立即同步」按钮、定时同步、HTTP /sync/trigger 三路径统一自愈。
    - 注意：CrawlerManager 内部属性为 self.crawlers（无下划线），
      此前 ranking.py:477 误用 _cm._crawlers 已永久 AttributeError 静默吞掉，
      本 helper 使用正确属性名。
    """
    try:
        from app.services.crawler_simple import crawler_manager as _cm
        _crawler = _cm.crawlers.get("fanqie")
        if _crawler is None:
            logger.warning("[定时任务] 未找到 fanqie crawler，跳过同步后 PUA 修正")
            return
        await _crawler._post_sync_pua_fix()
        logger.info("[定时任务] 同步后 PUA 修正完成（映射重建 + 存量 ranking_books 刷新）")
    except Exception as e:
        logger.warning(f"[定时任务] 同步后 PUA 修正跳过（非致命）: {e}")


async def _sync_external_platform_job(platform: str) -> None:
    """非番茄平台定时同步：逐榜走该平台适配器（与手动 /sync/now 同口径）。"""
    from app.services.ranking_sources import sync_source_list
    from app.services.ranking_sources.registry import get_source, normalize_platform_id

    norm = normalize_platform_id(platform)
    src = get_source(norm) or {}
    lists = src.get("lists", [])
    if norm == "qimao":
        jobs = [(ldef, g) for g in ("male", "female") for ldef in lists]
    else:
        default_gender = "female" if norm in ("jjwxc", "zhihu_yanyan") else "male"
        jobs = [(ldef, default_gender) for ldef in lists]
    succ = fail = persisted = 0
    for ldef, gender in jobs:
        try:
            res = await sync_source_list(norm, ldef.get("list_key") or "", gender)
            succ += 1
            persisted += int(res.get("inserted") or 0)
        except Exception as exc:
            fail += 1
            logger.warning(f"[定时任务] {norm}/{ldef.get('list_key')}/{gender} 同步失败: {exc}")
    await RankingService.finalize_sync(norm, source="scheduled_external_sync", persisted=persisted)
    ranking_scheduler.record_sync_result(
        succ > 0, f"{norm} 定时同步完成: {succ}/{len(jobs)} 榜，共 {persisted} 本"
    )
    logger.info(f"[定时任务] {norm} 定时同步: 成功 {succ}/{len(jobs)} 榜，失败 {fail}，入库 {persisted} 本")


async def sync_ranking_job(platform: str = "fanqie"):
    """定时同步榜单任务（V21.0: 快速模式 + 增量跳过；V22.0: 同步后置 PUA 修正）

    批1B：platform 决定同步哪个平台。番茄走原全量链（含外部平台顺带采集）；
    其余平台只同步自己，不再出现「给七猫设了自动同步、实际跑的是番茄」。
    """
    if platform != "fanqie":
        try:
            await _sync_external_platform_job(platform)
        except Exception as e:
            logger.error(f"[定时任务] {platform} 榜单同步异常: {e}")
        return
    try:
        logger.info("[定时任务] 开始执行榜单同步（快速模式）...")
        # 【核心保障】定时同步开始前清空旧字体映射缓存并拉取最新字体做全量对账，确保一个字符都不能错
        try:
            from app.services.font_sync_reconciler import reconcile_fresh_font_mapping
            await reconcile_fresh_font_mapping(force_purge=True)
            logger.info("[定时任务] 前置最新字形全量对账完成")
        except Exception as _reconcile_err:
            logger.warning(f"[定时任务] 前置字形对账跳过(非致命): {_reconcile_err}")

        result = await ranking_scheduler.sync_all_categories(
            "fanqie", fast_mode=True, incremental=True
        )
        if result["success"]:
            logger.info(f"[定时任务] 榜单同步完成: {result['message']}")
            # V22.0: 同步成功后自动重建字形映射 + 修正存量 PUA
            await _post_sync_pua_fix_safe()
            # V22.5: 定期明文锚点采集（内置 30 分钟节流）——用前十章免费
            # 章节明文校验/补充映射，无需等待字体轮换即可发现错误映射。
            try:
                from app.services.crawler_simple import crawler_manager as _cm2
                _crawler = _cm2.crawlers.get("fanqie")
                if _crawler is not None:
                    _harvest = await _crawler._harvest_plaintext_anchors_via_playwright(
                        max_books=2, max_chapters=10
                    )
                    if _harvest.get("books", 0) > 0:
                        logger.info(
                            f"[定时任务] 明文锚点采集: {_harvest['books']} 本 "
                            f"{_harvest['chapters']} 章, 写库 {_harvest['new_mappings']}, "
                            f"不一致 {_harvest['mismatch']} 处"
                        )
            except Exception as _harvest_e:
                logger.warning(f"[定时任务] 明文锚点采集跳过: {_harvest_e}")
        else:
            logger.warning(f"[定时任务] 榜单同步失败: {result['message']}")

        # 多平台自动采集：七猫、晋江等已实装适配器的外部榜单纳入每日调度
        try:
            from app.services.ranking_sources import sync_all_active_sources
            ext_res = await sync_all_active_sources()
            logger.info(
                f"[定时任务] 外部多平台采集完成: 成功 {ext_res.get('success_count', 0)}/{ext_res.get('total', 0)}"
            )
        except Exception as _ext_err:
            logger.warning(f"[定时任务] 外部多平台采集异常（非致命）: {_ext_err}")
    except Exception as e:
        logger.error(f"[定时任务] 榜单同步异常: {e}")


async def font_health_check_job():
    """定时检查PUA字体映射健康度（每5分钟，北京时区）"""
    try:
        logger.info("[定时任务] 开始检查PUA字体映射健康度...")
        from app.services.font_detector import font_detector, health_checker, mapping_rebuilder
        from app.services.crawler_simple import crawler_manager

        # V22.6: Cookie 健康度门控——degraded/blocked 时跳过本次检查（自动降频，
        # 让风控窗口自行消散），避免 5 分钟固定频率在风控期继续加压。
        try:
            from app.services.cookie_manager import cookie_manager as _cm
            _ch = _cm.get_health()
            if _ch.get("level") in ("degraded", "blocked"):
                logger.warning(
                    f"[字体检查] Cookie 健康度 {_ch.get('level')}，跳过本次检查 "
                    f"(连续失败 {_ch.get('consecutive_failures')} 次)"
                )
                return
        except Exception as exc:
            logger.debug("[scheduler] Suppressed: %s", exc)

        # 共享 crawler 实例（V22.3: 原实现新建 FanqieCrawler()，重建结果
        # 只落在新实例上，运行中 crawler_manager 的内存映射永不更新，
        # 即使映射文件已变，同步仍用旧内存映射 → 轮换修复实际不生效）
        _crawler = crawler_manager.crawlers.get("fanqie")
        if _crawler is None:
            logger.warning("[字体检查] 未找到 fanqie crawler，跳过")
            return

        # 0. 检查本地动态/锁定映射文件是否更新：有变更立即热重载内存并按冷却触发存量刷新
        global _LAST_MAPPING_FILES_SIG, _LAST_MAPPING_RESYNC_TS, _LAST_COLLISION_HEAL_TS
        import time as _time
        _cur_sig = _pua_mapping_files_signature()
        if _LAST_MAPPING_FILES_SIG and _cur_sig != _LAST_MAPPING_FILES_SIG:
            logger.info("[字体检查] 检测到 PUA 映射文件变更，立即热重载内存映射并刷新存量榜单")
            try:
                _reload_crawler_pua_mapping(_crawler)
                await _crawler._refresh_ranking_books_pua(_crawler._pua_mapping)
                _now_ts = _time.time()
                if _now_ts - _LAST_MAPPING_RESYNC_TS >= _MAPPING_RESYNC_COOLDOWN_SEC:
                    _LAST_MAPPING_RESYNC_TS = _now_ts
                    asyncio.create_task(ranking_scheduler.sync_all_rankings(force=False, fast_mode=True))
            except Exception as _reload_err:
                logger.warning(f"[字体检查] 映射文件变更热重载跳过: {_reload_err}")
        _LAST_MAPPING_FILES_SIG = _cur_sig

        # 1. 检测字体是否变更
        font_check = await font_detector.check_font_change()

        # V22.6: 把字体检测结果反馈给 Cookie 健康度（成功/HTTP 错误）
        try:
            from app.services.cookie_manager import cookie_manager as _cm2
            if font_check.get("error") and "HTTP" in str(font_check.get("error")):
                _cm2.record_failure()
            elif not font_check.get("error"):
                _cm2.record_success()
        except Exception as exc:
            logger.debug("[scheduler] Suppressed: %s", exc)

        if font_check.get("changed"):
            logger.warning(f"[字体检查] ⚠️ PUA字体已变更! 触发映射重建...")

            # 2. 通过OCR重建映射（V22.3: force_override=True 允许覆盖旧汉字映射）
            font_urls = font_check.get("font_urls", [])
            if font_urls:
                result = await mapping_rebuilder.rebuild_via_font_ocr(font_urls, force_override=True)
            else:
                result = await mapping_rebuilder.rebuild_via_comparison(force_override=True)

            if result.get("success") and result.get("new_mappings", 0) > 0:
                logger.info(f"[字体检查] ✅ 映射重建完成，新增 {result['new_mappings']} 个映射")
                # V18.9: 重建后立即修正 ranking_books 存量数据
                # V22.3: 更新共享 crawler 的内存映射（而非新建实例）
                try:
                    _crawler._pua_mapping = _crawler._load_pua_mapping()
                    _dm = _crawler._load_dynamic_mapping()
                    _crawler._pua_mapping.update(_dm)
                    _crawler._font_change_detected = True
                    await _crawler._refresh_ranking_books_pua(_crawler._pua_mapping)
                    logger.info("[V18.9] 存量数据PUA修正完成（共享crawler内存已刷新）")
                except Exception as _fix_e:
                    logger.warning(f"[V18.9] 存量修正跳过: {_fix_e}")

                # V22.5: 字体轮换后立即用 Playwright 明文锚点精确补充映射——
                # 渲染解析可能对形近字误判（电/申、太/大），明文对比（前十章
                # 免费章节 chapterData 的 bookName/author）是精确证据，可纠偏。
                try:
                    _harvest = await _crawler._harvest_plaintext_anchors_via_playwright(
                        max_books=2, max_chapters=10
                    )
                    logger.info(
                        f"[字体检查] Playwright 明文锚点采集完成: "
                        f"{_harvest.get('books')} 本 {_harvest.get('chapters')} 章, "
                        f"写库 {_harvest.get('new_mappings')} 个, "
                        f"不一致 {_harvest.get('mismatch')} 处, "
                        f"冲突 {len(_harvest.get('conflicts', []))} 个"
                    )
                except Exception as _harvest_e:
                    logger.warning(f"[字体检查] 明文锚点采集跳过: {_harvest_e}")
            else:
                logger.warning(f"[字体检查] 映射重建未产生新映射")
        else:
            # 3. 字体未变更，检查映射健康度
            # V22.6: 复用 font_detector 已拉取的 html_sample（带登录 Cookie），
            # 不再重复发起一次无 Cookie 裸请求（原实现每 5 分钟裸请求 rank 页，
            # 是最大风控源且拿不到完整 SSR）。
            html_sample = font_check.get("html_sample", "")
            if html_sample:
                # T-478: check_health 是同步纯函数（样本正则 + 映射结构审计），
                # 挪线程池执行，避免 5 分钟一跑的体检阻塞事件循环
                health = await asyncio.to_thread(
                    health_checker.check_health, _crawler._pua_mapping, html_sample
                )
                _st = health.get("structure") or {}
                _sample_note = "（样本无混淆字，仅结构体检）" if health.get("sample_empty") else ""
                logger.info(
                    f"[字体检查] 映射健康度: {health['health_rate']*100:.1f}% "
                    f"({health['mapped']}/{health['total_pua']}){_sample_note}"
                )
                # 结构体检独立播报：错映射（0→o）不会体现在未映射率上
                if _st.get("missing_digits"):
                    logger.error(
                        f"[字体检查] ⚠️ 映射值域缺数字 {''.join(_st['missing_digits'])}"
                        "（形近误判会静默污染正文，需抓原始 PUA 序列按数字语境人工裁决）"
                    )
                if _st.get("collisions"):
                    _real_col = _real_pua_collisions(_st["collisions"])
                    if _real_col:
                        logger.warning(
                            f"[字体检查] 映射同字符多码冲突（准备自动明文纠偏）: {_real_col}"
                        )
                        _now_heal = _time.time()
                        if _now_heal - _LAST_COLLISION_HEAL_TS >= _COLLISION_HEAL_COOLDOWN_SEC:
                            _LAST_COLLISION_HEAL_TS = _now_heal
                            try:
                                _heal_res = await mapping_rebuilder.rebuild_via_comparison(
                                    max_books=15, force_override=True
                                )
                                _reload_crawler_pua_mapping(_crawler)
                                await _crawler._refresh_ranking_books_pua(_crawler._pua_mapping)
                                logger.info(
                                    f"[字体检查] ✅ 冲突码位自动明文纠偏完成: "
                                    f"new_mappings={_heal_res.get('new_mappings', 0)}"
                                )
                            except Exception as _heal_err:
                                logger.warning(f"[字体检查] 冲突码位自动纠偏跳过: {_heal_err}")
                    else:
                        logger.debug(f"[字体检查] 仅别名键重叠，无真实多码位冲突: {_st['collisions']}")
                if not health["is_healthy"]:
                    logger.warning(
                        f"[字体检查] ⚠️ 健康度不合格，未映射字符: {health['unmapped_chars'][:10]}"
                    )
            else:
                logger.info("[字体检查] 无健康度样本（检查被跳过或异常），本次不做健康度统计")
    except Exception as e:
        logger.error(f"[定时任务] 字体健康检查异常: {e}")


def get_trigger_by_frequency(frequency: str):
    """根据频率获取触发器（使用北京时间 Asia/Shanghai）"""
    if frequency == "realtime":
        # 每15分钟
        return IntervalTrigger(minutes=15)
    elif frequency == "hourly":
        # 每小时
        return CronTrigger(minute=0, timezone="Asia/Shanghai")
    elif frequency == "6hours":
        # 每6小时（0, 6, 12, 18点北京时间）
        return CronTrigger(hour="0,6,12,18", minute=0, timezone="Asia/Shanghai")
    elif frequency == "daily":
        # 每天北京时间中午12点（自动抓取所有分类）
        return CronTrigger(hour=12, minute=0, timezone="Asia/Shanghai")
    elif frequency == "weekly":
        # 每周一北京时间中午12点
        return CronTrigger(day_of_week="mon", hour=12, minute=0, timezone="Asia/Shanghai")
    else:
        # 手动模式，不创建触发器
        return None


# ---------- 批4 Aris 巩固/成长报告调度（幂等）----------

def _aris_daily_consolidation_sync(db_path=None) -> dict:
    """每日巩固：同一本地日已有 scheduled 报告则跳过（幂等，
    调度重复触发/重启补跑不产生重复报告）。"""
    from datetime import datetime as _dt

    from app.core import memory_consolidation as _cons

    today = _dt.now().date()
    for report in _cons.list_reports(limit=50, db_path=db_path):
        if report.get("trigger") != "scheduled":
            continue
        try:
            if _dt.fromtimestamp(float(report.get("run_at") or 0)).date() == today:
                return {"skipped": True, "reason": "already_ran_today",
                        "report_id": report.get("id")}
        except (TypeError, ValueError, OSError):
            continue
    result = _cons.run_scheduled_consolidation(db_path=db_path)
    return {"skipped": False, "report_id": result.get("id"),
            "counts": result.get("counts")}


def _aris_weekly_growth_sync(db_path=None) -> dict:
    """每周成长报告：period_label=ISO 年-周，同周已有报告则跳过。"""
    from datetime import datetime as _dt

    from app.core import growth_evaluation as _growth

    iso = _dt.now().isocalendar()
    period = f"{iso[0]}-W{iso[1]:02d}"
    for report in _growth.list_growth_reports(limit=50, db_path=db_path):
        if str(report.get("period_label") or "") == period:
            return {"skipped": True, "reason": "already_generated",
                    "period_label": period, "report_id": report.get("id")}
    result = _growth.generate_weekly_growth_report(
        period_label=period, db_path=db_path)
    return {"skipped": False, "period_label": period,
            "report_id": result.get("id")}


async def aris_daily_consolidation_job():
    """每日低峰巩固（入口已有 run_scheduled_consolidation）。"""
    try:
        result = await asyncio.to_thread(_aris_daily_consolidation_sync)
        logger.info("[调度器] Aris 每日巩固: %s", result)
    except Exception as e:  # noqa: BLE001 - 调度失败只记日志
        logger.warning("[调度器] Aris 每日巩固失败（非致命）: %s", e)


async def aris_weekly_growth_job():
    """每周成长报告（入口已有 generate_weekly_growth_report）。"""
    try:
        result = await asyncio.to_thread(_aris_weekly_growth_sync)
        logger.info("[调度器] Aris 每周成长报告: %s", result)
    except Exception as e:  # noqa: BLE001
        logger.warning("[调度器] Aris 每周成长报告失败（非致命）: %s", e)


def _add_aris_jobs() -> None:
    """注册 Aris 两个 job（replace_existing 幂等，失败不阻断启动）。"""
    import os as _os

    if _os.environ.get("LZH_ARIS_SCHEDULE", "1") == "0":
        logger.info("[调度器] Aris 巩固/周报调度已由 LZH_ARIS_SCHEDULE=0 关闭")
        return
    scheduler.add_job(
        aris_daily_consolidation_job,
        trigger=CronTrigger(hour=4, minute=30, timezone="Asia/Shanghai"),
        id="aris_daily_consolidation_job", name="Aris 每日记忆巩固",
        replace_existing=True, misfire_grace_time=3600, coalesce=True)
    scheduler.add_job(
        aris_weekly_growth_job,
        trigger=CronTrigger(day_of_week="mon", hour=5, minute=0,
                            timezone="Asia/Shanghai"),
        id="aris_weekly_growth_job", name="Aris 每周成长报告",
        replace_existing=True, misfire_grace_time=3600, coalesce=True)
    logger.info("[调度器] 已添加 Aris 每日巩固(04:30) + 每周成长报告(周一05:00)")


async def start_scheduler():
    """启动调度器"""
    try:
        # 批1B：逐平台读各自配置建 job（原只读番茄，其余平台的自动同步设置是假开关）
        for platform in AUTO_SYNC_PLATFORMS:
            config = await RankingService.get_sync_config(platform)
            if config.is_auto_sync and config.sync_frequency != "manual":
                trigger = get_trigger_by_frequency(config.sync_frequency)
                if trigger:
                    scheduler.add_job(
                        sync_ranking_job,
                        trigger=trigger,
                        args=[platform],
                        id=_sync_job_id(platform),
                        name=f"榜单数据同步({platform})",
                        replace_existing=True,
                    )
                    logger.info(f"[调度器] 已添加 {platform} 定时同步，频率: {config.sync_frequency}")

        scheduler.start()
        logger.info("[调度器] APScheduler 已启动")
        try:
            _add_aris_jobs()
        except Exception as e:
            logger.error(f"[调度器] 添加 Aris 巩固/周报任务失败: {e}")

        # V18.9: 字体映射每5分钟检测一次（番茄字体频繁轮换，日检不够）
        try:
            scheduler.add_job(
                font_health_check_job,
                trigger=IntervalTrigger(minutes=5),
                id="font_health_check_job",
                name="PUA字体映射健康检查(5min)",
                replace_existing=True
            )
            logger.info("[调度器] 已添加字体健康检查任务，每 5 分钟执行一次")
        except Exception as e:
            logger.error(f"[调度器] 添加字体健康检查任务失败: {e}")
    except Exception as e:
        logger.error(f"[调度器] 启动失败: {e}")


async def stop_scheduler():
    """停止调度器"""
    try:
        scheduler.shutdown()
        logger.info("[调度器] APScheduler 已停止")
    except Exception as e:
        logger.error(f"[调度器] 停止失败: {e}")


async def update_sync_job(frequency: str, platform: str = "fanqie"):
    """更新某平台同步任务（批1B：与 reschedule_sync_job 同一按平台口径）。"""
    try:
        job = scheduler.get_job(_sync_job_id(platform))
        if job:
            scheduler.remove_job(_sync_job_id(platform))
        if frequency != "manual":
            trigger = get_trigger_by_frequency(frequency)
            if trigger:
                scheduler.add_job(
                    sync_ranking_job,
                    trigger=trigger,
                    args=[platform],
                    id=_sync_job_id(platform),
                    name=f"榜单数据同步({platform})",
                    replace_existing=True,
                )
                logger.info(f"[调度器] 已更新 {platform} 任务，新频率: {frequency}")
        else:
            logger.info(f"[调度器] {platform} 手动模式，不创建定时任务")
        return True
    except Exception as e:
        logger.error(f"[调度器] 更新任务失败: {e}")
        return False


async def run_sync_now():
    """立即执行同步（V21.0: 快速模式；V22.0: 同步后置 PUA 修正）"""
    try:
        logger.info("[手动触发] 开始执行榜单同步（快速模式）...")
        result = await ranking_scheduler.sync_all_categories(
            "fanqie", fast_mode=True, incremental=True
        )
        # V22.0：与定时任务保持一致，同步成功后触发字体重建 + 存量 PUA 修正
        if isinstance(result, dict) and result.get("success"):
            await _post_sync_pua_fix_safe()
        return result
    except Exception as e:
        logger.error(f"[手动触发] 同步异常: {e}")
        return {"success": False, "message": f"同步异常: {str(e)}"}


async def reschedule_sync_job(platform: str = "fanqie"):
    """
    根据配置重新调度同步任务

    当用户修改同步配置后调用此函数重新配置定时任务
    """
    try:
        # 获取最新配置
        config = await RankingService.get_sync_config(platform)

        # 批1B：只移除/重建该平台自己的 job，不再动其它平台的；
        # 旧版单 job（ranking_sync_job）一并清掉防双跑。
        for job_id in (_sync_job_id(platform), "ranking_sync_job"):
            job = scheduler.get_job(job_id)
            if job:
                scheduler.remove_job(job_id)
                logger.info(f"[调度器] 已移除旧任务 {job_id} (平台: {platform})")

        if config.is_auto_sync and config.sync_frequency != "manual":
            trigger = get_trigger_by_frequency(config.sync_frequency)
            if trigger:
                scheduler.add_job(
                    sync_ranking_job,
                    trigger=trigger,
                    args=[platform],
                    id=_sync_job_id(platform),
                    name=f"榜单数据同步({platform})",
                    replace_existing=True,
                )
                logger.info(f"[调度器] 已重新调度任务，平台: {platform}, 频率: {config.sync_frequency}")
        else:
            logger.info(f"[调度器] 手动模式或自动同步已关闭，不创建定时任务 (平台: {platform})")

        return True
    except Exception as e:
        logger.error(f"[调度器] 重新调度任务失败: {e}")
        return False
