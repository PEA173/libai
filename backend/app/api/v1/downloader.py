"""
小说下载系统 API 路由

提供：
- Cookie 管理（保存/状态/验证/清除）
- 下载管理（启动/进度/取消/列表）
- 小说书库（浏览/搜索/全文/删除）
- 字形哈希引擎统计
"""

import asyncio
import json
import os
import re
import time
import httpx
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks

from app.middleware.auth import require_destructive_auth
from loguru import logger
from pydantic import BaseModel, Field

from app.services.cookie_manager import cookie_manager
from app.services.glyph_hash_engine import get_glyph_hash_engine
from app.services.novel_database import get_novel_database
from app.services.novel_downloader import (
    novel_downloader,
    NOVELS_EXPORT_DIR,
    safe_book_dirname,
)
from app.services.proactive_conversation import notify_intention
from app.middleware.auth import require_auth
from app.core.crypto import mask_api_key, has_api_key, encrypt_api_key, decrypt_api_key
from app.core.url_validator import validate_url

router = APIRouter(prefix="/downloader", tags=["小说下载系统"])


def _remove_book_txt_files(title: str) -> list[str]:
    """删除该书的本地 TXT（合并版 + 站点分包），返回被删文件名。

    V26.9：文件按书归档到 novels/<书名>/ 后，删除范围就是本书目录——
    原实现在 novels/ 根目录用 startswith(书名) 猜分包归属，实测删《我不是戏神》
    会连带删掉 我不是戏神续写(1-300章).txt（跨书误删）。
    目录内分包名可能来自站点原文（带书名号/繁体），沿用 title_match_ratio 识别，
    但作用域已被目录锁死，不再可能命中别的书。根目录仅处理精确同名的历史残留。
    """
    from app.services.txt_site_source import find_book_packages

    safe = safe_book_dirname(title)
    removed: list[str] = []
    # 下载落点已随设置 download_dir 走；历史文件可能还在默认目录，两处都清
    from app.services.novel_downloader import configured_download_dir

    roots = []
    for _r in (configured_download_dir(), NOVELS_EXPORT_DIR):
        _rn = os.path.normpath(_r)
        if _rn not in roots:
            roots.append(_rn)
    for root in roots:
        book_dir = os.path.join(root, safe)
        if os.path.isdir(book_dir):
            pkg_names = {fn for fn, _lo, _hi in find_book_packages(book_dir, title)}
            if f"{safe}.txt" in os.listdir(book_dir):
                pkg_names.add(f"{safe}.txt")
            for fn in sorted(pkg_names):
                try:
                    os.remove(os.path.join(book_dir, fn))
                    removed.append(f"{safe}/{fn}")
                except OSError as e:
                    logger.warning(f"[Downloader] 删除本书 TXT 失败（忽略）: {fn} - {e}")
            try:
                if not os.listdir(book_dir):
                    os.rmdir(book_dir)
            except OSError as exc:
                logger.debug("[downloader] Suppressed: %s", exc)
        legacy = os.path.join(root, f"{safe}.txt")
        if os.path.isfile(legacy):
            try:
                os.remove(legacy)
                removed.append(f"{safe}.txt")
            except OSError as e:
                logger.warning(f"[Downloader] 清理历史平铺 TXT 失败（忽略）: {e}")

    if removed:
        logger.info(f"[Downloader] 同步清理本地 TXT: {removed}")
    return removed


# V26.4: 官方章节目录进程内缓存（source_book_id → (时间戳, 目录列表)），10 分钟
_catalog_cache: dict = {}


# ============================================================
# Pydantic 模型
# ============================================================


def _record_export_task(title: str, file_path: str, file_size: int, chapter_count: int = 0) -> None:
    """导出文件登记进下载中心（kind=export），落点/大小如实记录。"""
    try:
        from app.services.download_task_store import record_task as _record_dl_task

        _record_dl_task(
            kind="export",
            ref_id=file_path,
            title=title or os.path.basename(file_path),
            status="completed",
            percent=100,
            current=int(chapter_count or 0),
            total=int(chapter_count or 0),
            message=f"导出完成 · {os.path.basename(file_path)}",
            dest_path=file_path,
            file_size=int(file_size or 0),
        )
    except Exception as exc:
        logger.debug(f"[Downloader API] 导出任务登记跳过: {exc}")


class CookieSaveRequest(BaseModel):
    """保存 Cookie 请求体"""
    cookie_string: str = Field(..., description="浏览器 copy(document.cookie) 得到的原始字符串")


class CookieSaveResponse(BaseModel):
    """保存 Cookie 响应"""
    success: bool
    message: str


class CookieHealthResponse(BaseModel):
    """Cookie 健康度快照"""
    level: str = "healthy"               # healthy | degraded | blocked
    consecutive_failures: int = 0
    recent_fail_rate: float = 0.0
    recommended_delay: float = 0.0


class CookieStatusResponse(BaseModel):
    """Cookie 状态响应"""
    has_cookies: bool
    is_valid: bool
    last_check_time: Optional[str] = None
    cookie_count: int
    key_cookies_found: list[str]
    key_cookies_missing: list[str]
    keep_alive_running: bool
    health: Optional[CookieHealthResponse] = None


class CookieValidateResponse(BaseModel):
    """Cookie 验证响应"""
    valid: bool


class DownloadStartRequest(BaseModel):
    """启动下载请求体"""
    book_id: str = Field(..., description="番茄小说 book_id")
    max_chapters: Optional[int] = Field(None, description="最大下载章节数，null 表示全部")
    book_name: Optional[str] = Field(None, description="调用方已知的干净书名，优先用于文件命名，避免 SEO 污染标题")
    author: Optional[str] = Field(None, description="调用方已知的干净作者名，优先用于导出头部")
    description: Optional[str] = Field(None, description="调用方已知的内容简介，优先用于导出头部")
    platform: Optional[str] = Field(None, description="来源平台 fanqie/qidian/jjwxc/qimao/faloo/yanyan，留空按 book_id 前缀解析，裸 id 不猜")


class DownloadStartResponse(BaseModel):
    """启动下载响应"""
    success: bool = True
    task_id: str
    status: str


class DownloadProgressResponse(BaseModel):
    """下载进度响应"""
    status: str
    current_chapter: int
    total_chapters: int
    percent: float
    message: str
    started_at: Optional[str] = None
    elapsed_seconds: float = 0.0  # V10.2: 已用时间（秒），供前端展示 ETA
    platform: str = ""  # 来源平台，''=未知（存量裸 id 不猜番茄）
    book_name: str = ""
    dest_path: str = ""  # 落点（书目录/文件），供下载中心打开文件/文件夹


class DownloadCancelResponse(BaseModel):
    """取消下载响应"""
    success: bool
    message: str


class BookSourceDownloadRequest(BaseModel):
    """书源下载请求体"""
    toc_url: str = Field(..., description="书源目录页 URL（如 https://www.730xs.com/books/47123.html）")
    max_chapters: Optional[int] = Field(None, description="最大下载章节数，null 表示全部")


class BookSourceDetectResponse(BaseModel):
    """书源探测响应"""
    supported: bool
    adapter_name: str = ""
    message: str = ""


class ChapterListResponse(BaseModel):
    """章节列表响应（分页）"""
    novel_id: str
    page: int
    page_size: int
    total: int
    chapters: list[dict]


class FullTextResponse(BaseModel):
    """全文响应"""
    novel_id: str
    title: str
    author: str = ""
    description: str = ""
    content: str
    chapter_count: int = 0
    word_count: int


class SearchResponse(BaseModel):
    """搜索响应"""
    query: str
    total: int
    results: list[dict]


class StatsResponse(BaseModel):
    """数据库统计响应"""
    novel_count: int
    chapter_count: int
    total_words: int


class GlyphStatsResponse(BaseModel):
    """字形引擎统计响应"""
    dict_size: int
    fonts_processed: int
    total_decryptions: int
    ocr_fallback_count: int
    font_cache_size: int
    mapping_cache_size: int
    hash_dict_path: str
    dependencies: dict


class ChapterQuality(BaseModel):
    """章节质量信息"""
    chapter_number: int
    title: str
    word_count: int
    is_missing: bool
    quality_score: float = 1.0


class QualityReportResponse(BaseModel):
    """下载质量报告"""
    novel_id: str
    title: str
    total_chapters: int
    downloaded_chapters: int
    missing_chapters: List[int] = []
    failed_chapters: List[int] = []
    completeness: float  # 0.0-1.0
    quality_score: float  # 平均质量评分
    chapter_details: List[ChapterQuality] = []


class RetryMissingRequest(BaseModel):
    """精准重试请求"""
    chapter_numbers: Optional[List[int]] = None  # None = 重试所有缺失章节
    override_source_id: Optional[str] = None     # 指定书源 ID（可选）


class RetryMissingResponse(BaseModel):
    """精准重试响应"""
    success: bool = True
    task_id: str
    retry_count: int
    message: str


# ============================================================
# Cookie 管理
# ============================================================

@router.post("/cookie/save", response_model=CookieSaveResponse)
async def save_cookie(payload: CookieSaveRequest, auth: None = Depends(require_auth)):
    """
    保存 Cookie 字符串

    接收浏览器 copy(document.cookie) 的原始字符串，解析并持久化。
    """
    if not payload.cookie_string or not payload.cookie_string.strip():
        raise HTTPException(status_code=400, detail="Cookie 字符串不能为空")

    try:
        cookie_manager.save_cookies(payload.cookie_string)
        status = cookie_manager.get_status()
        return CookieSaveResponse(
            success=True,
            message=f"Cookie 已保存，共 {status['cookie_count']} 个字段",
        )
    except Exception as e:
        logger.error(f"[Downloader API] 保存 Cookie 失败: {e}")
        raise HTTPException(status_code=500, detail=f"保存 Cookie 失败: {str(e)}")


@router.get("/cookie/status", response_model=CookieStatusResponse)
async def get_cookie_status():
    """获取当前 Cookie 状态"""
    try:
        status = cookie_manager.get_status()
        return CookieStatusResponse(**status)
    except Exception as e:
        logger.error(f"[Downloader API] 获取 Cookie 状态失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取 Cookie 状态失败: {str(e)}")


@router.post("/cookie/validate")
async def validate_cookies():
    """
    深度验证当前 Cookie 是否有效（双重因果校验管线）

    阶段1: Cookie 特权探活（请求真实章节 API，检测风控拦截）
    阶段2: 字形哈希零误差校验（解析字体，碰撞本地字典）

    返回完整校验报告。
    """
    try:
        result = await cookie_manager.deep_validate()
        return result
    except Exception as e:
        logger.error(f"[Downloader API] 深度验证 Cookie 失败: {e}")
        raise HTTPException(status_code=500, detail=f"验证 Cookie 失败: {str(e)}")


@router.delete("/cookie")
async def clear_cookies(auth: None = Depends(require_auth)):
    """清除已存储的 Cookie"""
    try:
        cookie_manager._cookies = {}
        cookie_manager._is_valid = False
        cookie_manager._write_cookie_file({})
        logger.info("[Downloader API] Cookie 已清除")
        return {"success": True, "message": "Cookie 已清除"}
    except Exception as e:
        logger.error(f"[Downloader API] 清除 Cookie 失败: {e}")
        raise HTTPException(status_code=500, detail=f"清除 Cookie 失败: {str(e)}")


# ============================================================
# 下载管理
# ============================================================

@router.post("/download/start", response_model=DownloadStartResponse)
async def start_download(payload: DownloadStartRequest, auth: None = Depends(require_auth)):
    """
    启动小说下载任务

    异步启动下载，立即返回 task_id。通过 /download/progress/{book_id} 轮询进度。
    默认 force=True：清除旧进度记录，允许重新下载。
    """
    if not payload.book_id or not payload.book_id.strip():
        raise HTTPException(status_code=400, detail="book_id 不能为空")

    book_id = payload.book_id.strip()

    # 下载中心登记：标题/平台/落点落后端任务表（进度由 _update_progress 同步）
    try:
        from app.services.download_task_store import record_task as _record_dl_task
        from app.services.novel_downloader import configured_download_dir as _dl_dir

        _record_dl_task(
            kind="novel",
            ref_id=book_id[len("fanqie_"):] if book_id.startswith("fanqie_") else book_id,
            title=payload.book_name or "",
            platform=payload.platform or "",
            status="starting",
            message="正在启动下载...",
            dest_path=os.path.join(_dl_dir(), safe_book_dirname(payload.book_name)) if payload.book_name else _dl_dir(),
        )
    except Exception as _rec_exc:
        logger.debug(f"[Downloader API] 下载任务登记跳过: {_rec_exc}")

    # V31 通道：番茄官方免登/Cookie 通道 + TXT 全本站优先，不再强制要求配置旧版规则书源
    from app.services.rule_importer import RuleStore
    _store = RuleStore()
    _enabled_rules = [r for r in _store.list_all() if r.enabled]
    if not _enabled_rules:
        logger.info(f"[Downloader API] 未配置旧规则书源，将通过 TXT 全本站 / 番茄官方通道下载: {book_id}")

    # 同步预留下载权（事件循环内原子操作，杜绝并发重复建任务）
    if not novel_downloader.try_reserve(book_id):
        # 已有同 book_id 任务在跑
        if not getattr(payload, 'force', True):
            raise HTTPException(
                status_code=409,
                detail="该书籍已有进行中的下载任务",
            )
        # 强制模式：取消旧任务，等它释放预留后再重新预留
        novel_downloader.cancel_download(book_id)
        import asyncio as _aio
        for _ in range(20):  # 最多等 ~2 秒
            await _aio.sleep(0.1)
            if novel_downloader.try_reserve(book_id):
                break
        else:
            # 旧任务卡死未释放，强制清理后重新预留
            novel_downloader.release(book_id)
            novel_downloader.try_reserve(book_id)
        novel_downloader._progress.pop(book_id, None)

    try:
        from app.services.multi_platform_reader import is_external_platform, download_platform_book
        from app.services.download_settings_store import get_download_settings as _get_dl_cfg

        dl_cfg = _get_dl_cfg()
        max_retries = max(0, min(10, int(dl_cfg.retry_count or 0)))
        retry_interval = max(5, min(3600, int(dl_cfg.retry_interval_seconds or 30)))

        async def _wait_before_retry(attempt: int) -> bool:
            """重试前等待（分段睡，取消可及时生效）；返回 False 表示不再重试。"""
            if book_id in getattr(novel_downloader, "_cancelled", set()):
                return False
            logger.info(
                f"[Downloader API] 下载失败，{retry_interval}s 后自动进行第 {attempt}/{max_retries} 次断点重试: {book_id}"
            )
            if book_id in novel_downloader._progress:
                novel_downloader._progress[book_id]["status"] = "downloading"
                novel_downloader._progress[book_id]["message"] = (
                    f"下载出错，{retry_interval} 秒后进行第 {attempt}/{max_retries} 次断点重试..."
                )
            waited = 0.0
            while waited < retry_interval:
                if book_id in getattr(novel_downloader, "_cancelled", set()):
                    return False
                step = min(1.0, retry_interval - waited)
                await asyncio.sleep(step)
                waited += step
            if book_id in getattr(novel_downloader, "_cancelled", set()):
                return False
            return novel_downloader.try_reserve(book_id)

        # 非番茄平台（起点/飞卢/晋江/盐言）走多平台下载管线（开放 TXT 书源优先 → 官方免费章兜底）
        if is_external_platform(book_id):
            async def _run_external_download():
                attempt = 0
                while True:
                    attempt += 1
                    try:
                        await download_platform_book(
                            book_id=book_id,
                            book_name=payload.book_name or "",
                            author=payload.author or "",
                            description=payload.description or "",
                            max_chapters=payload.max_chapters,
                            progress_cb=lambda updates: novel_downloader._update_progress(book_id, updates),
                        )
                    except Exception as ext_err:
                        logger.error(f"[Downloader API] 多平台下载异常 ({book_id}): {ext_err}")
                        novel_downloader._update_progress(book_id, {
                            "status": "failed",
                            "message": f"下载失败：{ext_err}",
                        })
                    finally:
                        novel_downloader.release(book_id)
                    prog = await novel_downloader.get_download_progress(book_id)
                    if (prog or {}).get("status", "") != "failed" or attempt > max_retries:
                        break
                    if not await _wait_before_retry(attempt):
                        break

            asyncio.create_task(_run_external_download())
            await notify_intention(f"正在为「{payload.book_name or book_id}」开启下载…")
            return DownloadStartResponse(task_id=book_id, status="started")

        # 检查 Cookie 有效性（使用缓存状态，不阻塞响应）
        cookie_status = cookie_manager.get_status()
        cookies_valid = bool(
            cookie_status.get("is_valid", False)
            and cookie_status.get("has_cookies", False)
        )

        async def _run_download_with_retry():
            attempt = 0
            while True:
                attempt += 1
                await novel_downloader.download_novel_segmented(
                    book_id=book_id,
                    book_name=payload.book_name or "",
                    author=payload.author or "",
                    description=payload.description or "",
                    max_chapters=payload.max_chapters,
                    cookie_valid=cookies_valid,
                    channel="book_source",
                )
                prog = await novel_downloader.get_download_progress(book_id)
                status_now = (prog or {}).get("status", "")
                if status_now != "failed" or attempt > max_retries:
                    break
                if not await _wait_before_retry(attempt):
                    break

        asyncio.create_task(_run_download_with_retry())
        logger.info(
            f"[Downloader API] 下载任务已启动(书源通道): book_id={book_id}, "
            f"max_chapters={payload.max_chapters}, cookie_valid={cookies_valid}"
        )
        # 进行中通知：下载开始即推送，让 J.A.R.V.I.S 状态栏显示"下载中"
        await notify_intention(
            f"正在为「{payload.book_name or book_id}」开启书库下载…"
        )
        return DownloadStartResponse(task_id=book_id, status="started")
    except Exception as e:
        # 启动失败要释放预留，否则该 book_id 会被永久锁死
        novel_downloader.release(book_id)
        logger.error(f"[Downloader API] 启动下载失败: {e}")
        raise HTTPException(status_code=500, detail=f"启动下载失败: {str(e)}")


@router.get("/download/progress/{book_id}", response_model=DownloadProgressResponse)
async def get_download_progress(book_id: str):
    """获取指定书籍的下载进度（内存进度 + 任务表对账：后端重启遗留的进行中如实报 interrupted）"""
    try:
        progress = await novel_downloader.get_download_progress(book_id)
        try:
            from app.services.download_task_store import (
                get_task as _get_dl_task,
                reconcile_interrupted as _reconcile_dl,
                task_key as _dl_task_key,
            )

            if progress.get("status") == "idle":
                _active = {
                    _dl_task_key("novel", k)
                    for k in list(getattr(novel_downloader, "_inflight", set()))
                }
                _reconcile_dl(_active)
            _row = _get_dl_task("novel", book_id)
            if _row:
                progress.setdefault("platform", _row.get("platform") or "")
                if not progress.get("platform"):
                    progress["platform"] = _row.get("platform") or ""
                progress["book_name"] = _row.get("title") or ""
                progress["dest_path"] = _row.get("dest_path") or ""
                if progress.get("status") == "idle" and _row.get("status") not in (None, "", "idle"):
                    # 内存已无此任务（重启/已结束）：以任务表为准，不报 idle 假装没下载过
                    progress.update({
                        "status": _row["status"],
                        "current_chapter": int(_row.get("current") or 0),
                        "total_chapters": int(_row.get("total") or 0),
                        "percent": float(_row.get("percent") or 0),
                        "message": _row.get("message") or progress.get("message") or "",
                    })
        except Exception as _merge_exc:
            logger.debug(f"[Downloader API] 进度对账合并跳过: {_merge_exc}")
        progress = {k: v for k, v in progress.items() if k in DownloadProgressResponse.model_fields}
        return DownloadProgressResponse(**progress)
    except Exception as e:
        logger.error(f"[Downloader API] 获取下载进度失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取下载进度失败: {str(e)}")


@router.post("/download/cancel/{book_id}", response_model=DownloadCancelResponse)
async def cancel_download(book_id: str):
    """取消正在进行的下载"""
    try:
        # 标记取消；若无正在运行的协程占用该锁则直接释放，若协程在跑则由其 finally 安全释放，杜绝双协程并发写库冲突
        novel_downloader.cancel_download(book_id)
        if not novel_downloader.is_downloading(book_id):
            novel_downloader.release(book_id)
            # 无协程在跑时 cancelling 不会有人收尾，直接落 cancelled，
            # 否则任务表/面板永远停在「正在取消」
            novel_downloader._update_progress(book_id, {
                "status": "cancelled",
                "message": "已取消",
            })
        logger.info(f"[Downloader API] 下载取消请求已发送: book_id={book_id}")
        return DownloadCancelResponse(success=True, message="取消请求已发送")
    except Exception as e:
        logger.error(f"[Downloader API] 取消下载失败: {e}")
        raise HTTPException(status_code=500, detail=f"取消下载失败: {str(e)}")


# ============================================================
# 书源下载（绕过付费墙）
# ============================================================

@router.post("/download/book-source/detect", response_model=BookSourceDetectResponse)
async def detect_book_source(payload: BookSourceDownloadRequest):
    """探测书源 URL 是否被支持（该通道已停用，请使用 TXT 站点）"""
    return BookSourceDetectResponse(
        supported=False,
        message="规则书源通道已下线，请使用 TXT 站点下载",
    )


@router.post("/download/book-source/start", response_model=DownloadStartResponse)
async def start_book_source_download(payload: BookSourceDownloadRequest, auth: None = Depends(require_auth)):
    """从书源 URL 启动小说下载任务（该通道已删除，请使用 TXT 站点下载）"""
    raise HTTPException(status_code=410, detail="规则书源下载通道已删除，请使用 TXT 站点下载")


@router.get("/download/list")
async def list_downloads():
    """列出数据库中所有小说及其下载状态"""
    try:
        db = get_novel_database()
        novels = await db.list_novels()
        return {"total": len(novels), "novels": novels}
    except Exception as e:
        logger.error(f"[Downloader API] 获取下载列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取下载列表失败: {str(e)}")


# ============================================================
# 下载中心（统一任务表：小说/模型/封面/导出，后端为准）
# ============================================================

class DownloadTaskRecordRequest(BaseModel):
    """前端通道（模型/封面/小说注册）登记任务到下载中心。"""
    kind: str = Field(..., description="novel/model/cover/export/other")
    ref_id: str
    title: str = ""
    platform: str = ""
    status: str = "pending"
    percent: float = 0
    current: int = 0
    total: int = 0
    message: str = ""
    dest_path: str = ""
    file_size: int = 0


class DownloadTaskOpenRequest(BaseModel):
    task_key: str
    mode: str = "folder"  # file=打开文件本身，folder=打开所在文件夹


_summary_cache: dict = {"at": 0.0, "value": None}


def _download_center_summary() -> dict:
    """小说下载目录路径与占用（空态展示用；遍历设上限防大目录卡死，结果缓存 30 秒，
    面板 4 秒轮询不重复 walk 全目录）。"""
    import time as _time

    if _summary_cache["value"] is not None and _time.time() - _summary_cache["at"] < 30:
        return _summary_cache["value"]
    from app.services.novel_downloader import configured_download_dir

    root = os.path.normpath(configured_download_dir())
    total_bytes = 0
    file_count = 0
    try:
        os.makedirs(root, exist_ok=True)
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                file_count += 1
                try:
                    total_bytes += os.path.getsize(os.path.join(dirpath, fn))
                except OSError:
                    pass
                if file_count >= 20000:
                    break
            if file_count >= 20000:
                break
    except OSError as exc:
        logger.debug(f"[Downloader API] 下载目录占用统计跳过: {exc}")
    value = {"download_dir": root, "total_bytes": total_bytes, "file_count": file_count}
    _summary_cache["at"] = _time.time()
    _summary_cache["value"] = value
    return value


@router.get("/tasks")
async def list_download_tasks(limit: int = Query(100), kind: str = Query("")):
    """下载中心任务列表（后端真源）。先对账：旧进程遗留的进行中标 interrupted。"""
    from app.services.download_task_store import list_tasks, reconcile_interrupted, task_key

    active = {
        task_key("novel", k)
        for k in list(getattr(novel_downloader, "_inflight", set()))
    }
    # 模型下载进行中由 health 通道内存维护，登记行在本进程内更新过则不会被误标；
    # 跨重启遗留的模型行 updated_at 早于进程启动且无协程，如实标中断。
    reconcile_interrupted(active)
    return {"tasks": list_tasks(limit=limit, kind=kind), "summary": _download_center_summary()}


@router.post("/tasks/record")
async def record_download_task(payload: DownloadTaskRecordRequest, auth: None = Depends(require_auth)):
    from app.services.download_task_store import record_task

    kind = (payload.kind or "").strip().lower()
    if kind not in ("novel", "model", "cover", "export", "plugin", "update", "browser", "engine", "other"):
        raise HTTPException(status_code=400, detail=f"未知下载类型: {payload.kind}")
    status = (payload.status or "").strip().lower()
    _valid_statuses = (
        "pending", "starting", "downloading", "analyzing", "cancelling", "paused", "running",
        "completed", "completed_with_errors", "partial", "failed", "cancelled", "interrupted", "success",
    )
    if status not in _valid_statuses:
        raise HTTPException(status_code=400, detail=f"未知下载状态: {payload.status}")
    if len(payload.ref_id or "") > 512 or len(payload.dest_path or "") > 2048:
        raise HTTPException(status_code=400, detail="任务标识或落点路径过长")
    row = record_task(
        kind=kind,
        ref_id=payload.ref_id,
        title=(payload.title or "")[:300],
        platform=payload.platform,
        status=status,
        percent=max(0.0, min(100.0, float(payload.percent or 0))),
        current=max(0, int(payload.current or 0)),
        total=max(0, int(payload.total or 0)),
        message=(payload.message or "")[:1000],
        dest_path=payload.dest_path,
        file_size=max(0, int(payload.file_size or 0)),
    )
    if row is None:
        raise HTTPException(status_code=400, detail="任务登记失败：ref_id 不能为空")
    return {"success": True, "task": row}


@router.post("/tasks/clear-finished")
async def clear_finished_download_tasks(auth: None = Depends(require_auth)):
    """清除历史：只删已结束（完成/失败/取消/中断），进行中永不删、不停。"""
    from app.services.download_task_store import clear_finished

    return {"success": True, "removed": clear_finished()}


@router.delete("/tasks")
async def delete_download_task(kind: str = Query(...), ref_id: str = Query(...), auth: None = Depends(require_auth)):
    """移除单条记录；进行中拒绝（先取消），杜绝前端清掉后端还在跑的孤儿。"""
    from app.services.download_task_store import delete_task, get_task

    row = get_task(kind, ref_id)
    if row is None:
        return {"success": True, "removed": False, "message": "记录不存在"}
    if not delete_task(kind, ref_id):
        raise HTTPException(status_code=409, detail="任务进行中，不能移除记录；请先取消下载")
    return {"success": True, "removed": True}


@router.post("/tasks/open")
async def open_download_task_path(payload: DownloadTaskOpenRequest, auth: None = Depends(require_auth)):
    """打开任务落点（文件/所在文件夹）。只认任务表里登记的 dest_path，不接受任意路径。"""
    import subprocess
    import sys

    from app.services.download_task_store import get_task

    if payload.mode not in ("file", "folder"):
        raise HTTPException(status_code=400, detail=f"未知打开方式: {payload.mode}")
    _kind, _, _ref = (payload.task_key or "").partition(":")
    row = get_task(_kind, _ref) if _kind and _ref else None
    if row is None:
        raise HTTPException(status_code=404, detail="任务记录不存在")
    dest = (row.get("dest_path") or "").strip()
    if not dest:
        raise HTTPException(status_code=400, detail="该任务没有登记落点路径（浏览器下载落点由浏览器决定）")
    if not os.path.exists(dest):
        raise HTTPException(status_code=404, detail=f"落点已不存在: {dest}")
    # 登记的落点不可信：可执行文件绝不直接打开（防登记任意路径后借打开执行），只开所在文件夹
    _exec_exts = {".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".ps1", ".vbs", ".js", ".jse",
                  ".wsf", ".wsh", ".jar", ".lnk", ".url", ".reg", ".hta", ".cpl", ".inf"}
    if payload.mode == "file" and os.path.isfile(dest) and os.path.splitext(dest)[1].lower() in _exec_exts:
        raise HTTPException(
            status_code=400,
            detail="该落点是可执行文件，已拒绝直接打开；请用「打开文件夹」在资源管理器里确认后再处理",
        )
    target = dest
    if payload.mode == "folder" and os.path.isfile(dest):
        target = os.path.dirname(dest)
    try:
        if sys.platform == "win32":
            if payload.mode == "file" and os.path.isfile(dest):
                os.startfile(dest)  # noqa: S606 - 打开用户自己的下载文件
            elif os.path.isfile(dest):
                subprocess.Popen(["explorer", f"/select,{dest}"])
            else:
                os.startfile(target)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", dest] if payload.mode == "folder" and os.path.isfile(dest) else ["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"打开失败: {exc}")
    return {"success": True, "path": target}


# ============================================================
# 小说书库
# ============================================================

@router.get("/library/novels")
async def list_library_novels(
    status: Optional[str] = Query(None, description="按状态过滤: draft/downloading/completed/partial"),
):
    """列出所有已下载的小说（可选状态过滤）"""
    try:
        db = get_novel_database()
        novels = await db.list_novels(status=status)
        return {"total": len(novels), "novels": novels}
    except Exception as e:
        logger.error(f"[Downloader API] 获取书库列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取书库列表失败: {str(e)}")


@router.get("/library/novel/{novel_id}")
async def get_novel_detail(novel_id: str):
    """获取小说详情"""
    try:
        db = get_novel_database()
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")
        return novel
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取小说详情失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取小说详情失败: {str(e)}")


class PreviewResponse(BaseModel):
    """试读响应：novel 元数据 + 已下载章节号（供前端立即阅读）"""
    novel: dict
    chapters: list[dict]
    previewed: bool = True


@router.post("/preview", response_model=PreviewResponse)
async def preview_novel(payload: DownloadStartRequest):
    """
    应用内试读（V22.24）：下载前 10 章免费内容并返回，供扫榜/排行榜「阅读」按钮直接阅读。

    - 已下载过（含全本）→ 直接返回已有章节，不重复下载；
    - 未下载过 → Cookie 有效走 Cookie 通道（前10章免费）；Cookie 无效则回退规则书源通道（限10章）；
    - 两者都不可用 → 400 明确提示配置。
    """
    if not payload.book_id or not payload.book_id.strip():
        raise HTTPException(status_code=400, detail="book_id 不能为空")
    book_id = payload.book_id.strip()
    db = get_novel_database()

    # 1. 已有下载记录（含全本/部分）→ 直接返回，避免重复下载
    novel = await db.get_novel_by_source_book_id(book_id)
    existed_before = novel is not None
    if novel is not None:
        numbers = await db.get_downloaded_chapter_numbers(novel["id"])
        if numbers:
            chapters = await db.get_chapters_range(novel["id"], min(numbers), max(numbers))
            return PreviewResponse(novel=novel, chapters=chapters[:10], previewed=False)

    # 2. 并发保护：与全本下载互斥
    if not novel_downloader.try_reserve(book_id):
        raise HTTPException(status_code=409, detail="该书籍正在下载中，请稍后再试")
    try:
        cookie_status = cookie_manager.get_status()
        cookies_valid = bool(cookie_status.get("is_valid", False) and cookie_status.get("has_cookies", False))

        if cookies_valid:
            # Cookie 通道：仅下载前 10 章免费内容（Phase1 软超时 15s）
            stats = await novel_downloader.download_novel_segmented(
                book_id=book_id,
                book_name=payload.book_name or "",
                author=payload.author or "",
                description=payload.description or "",
                free_chapter_count=10,
                channel="cookie",
                cookie_valid=True,
            )
        else:
            # Cookie 无效 → 先尝试规则书源通道（限 10 章）
            from app.services.rule_importer import RuleStore
            enabled_rules = [r for r in RuleStore().list_all() if r.enabled]
            stats = None
            if enabled_rules:
                stats = await novel_downloader.download_novel_segmented(
                    book_id=book_id,
                    book_name=payload.book_name or "",
                    author=payload.author or "",
                    description=payload.description or "",
                    max_chapters=10,
                    channel="book_source",
                    cookie_valid=False,
                )

            # 若未配置规则书源或规则书源未下载成功 → 联动内置免配置开放网络书源通道（不足 C 闭环）
            if not stats or (stats.get("downloaded") or 0) <= 0:
                try:
                    from app.services.txt_site_source import (
                        find_book_by_author, fetch_segment_links, download_segments,
                        get_site, split_txt_into_chapters
                    )
                    site = get_site("shudugu")
                    bname = payload.book_name or ""
                    bauth = payload.author or ""
                    tb = await find_book_by_author(site, bname, bauth)
                    if tb:
                        links = await fetch_segment_links(site, tb.site_book_id)
                        if links:
                            # 下载前部分章节作为高价值试读正文
                            texts = await download_segments(site, [links[0]], expect_title=bname)
                            if texts:
                                full_txt = texts[0]
                                chs = split_txt_into_chapters(full_txt)
                                if chs:
                                    novel_record = await db.create_novel(
                                        title=bname,
                                        author=bauth,
                                        description=payload.description or f"{bname} 试读正文",
                                        source_book_id=book_id,
                                        cover_url=payload.cover_url or "",
                                        total_chapters=min(len(chs), 20),
                                    )
                                    saved_count = 0
                                    for idx, c in enumerate(chs[:20], 1):
                                        await db.save_chapter(
                                            novel_id=novel_record["id"],
                                            chapter_number=idx,
                                            title=c.get("title") or f"第{idx}章",
                                            content=c.get("content") or "",
                                            word_count=len(c.get("content") or ""),
                                        )
                                        saved_count += 1
                                    await db.update_novel_progress(novel_record["id"], downloaded_chapters=saved_count, status="completed")
                                    stats = {"downloaded": saved_count, "failed": 0, "source": "open_booksource"}
                except Exception as bs_err:
                    logger.debug(f"[Preview] 内置开放书源试读跳过: {bs_err}")

            if not stats or (stats.get("downloaded") or 0) <= 0:
                raise HTTPException(
                    status_code=400,
                    detail="试读未获取到可用章节，可在「设置 → 下载设置」配置 Cookie 或导入更多书源规则",
                )

        if (stats.get("downloaded") or 0) <= 0:
            # 试读失败：若本次新建且未写入任何章节，清理空记录，避免污染下载书库
            if not existed_before:
                try:
                    empty_novel = await db.get_novel_by_source_book_id(book_id)
                    if empty_novel is not None:
                        nums = await db.get_downloaded_chapter_numbers(empty_novel["id"])
                        if not nums:
                            await db.delete_novel(empty_novel["id"])
                except Exception as e:
                    logger.warning(f"[Preview] 清理试读失败的空记录异常: {e}")
            raise HTTPException(
                status_code=502,
                detail=f"试读失败：未能获取到章节内容（{stats.get('failed', 0)} 章失败），请检查网络或稍后重试",
            )

        # 3. 下载完成后返回 novel + 前 10 章
        novel = await db.get_novel_by_source_book_id(book_id)
        if novel is None:
            raise HTTPException(status_code=500, detail="试读下载完成但未找到小说记录")
        numbers = await db.get_downloaded_chapter_numbers(novel["id"])
        chapters = await db.get_chapters_range(novel["id"], min(numbers), max(numbers)) if numbers else []
        return PreviewResponse(novel=novel, chapters=chapters[:10], previewed=True)
    finally:
        novel_downloader.release(book_id)


@router.get("/library/novel/{novel_id}/chapter-numbers")
async def get_novel_chapter_numbers(novel_id: str):
    """获取已下载章节号（升序），供阅读器上一章/下一章导航"""
    try:
        db = get_novel_database()
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
            if novel is not None:
                novel_id = novel["id"]
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")
        numbers = await db.get_downloaded_chapter_numbers(novel_id)
        return {"novel_id": novel_id, "total": len(numbers), "numbers": numbers}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取章节号失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取章节号失败: {str(e)}")


@router.get("/library/novel/{novel_id}/catalog")
async def get_novel_catalog(novel_id: str, refresh: bool = Query(False, description="强制重拉官方目录")):
    """V26.4: 完整章节目录（官方目录 × 本地下载状态对齐）

    逐章返回 {number, title, downloaded, word_count}：
    - 官方目录来自番茄 API（含未下载章节的真实标题），请求级缓存 10 分钟
    - novel_id 兼容书库 id / source_book_id（含 fanqie_ 前缀）
    - 官方目录拉取失败时降级为「已下载章节 + 缺失号占位」
    """
    try:
        db = get_novel_database()
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
        if novel is None:
            # 兼容拆书面板传来的 fanqie_ 前缀 / 纯数字两种形态
            stripped = novel_id.replace("fanqie_", "").replace("qidian_", "").replace("jjwxc_", "")
            for cand in (stripped, f"fanqie_{stripped}"):
                if cand == novel_id:
                    continue
                novel = await db.get_novel_by_source_book_id(cand)
                if novel is not None:
                    break
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")
        source_book_id = str(novel.get("source_book_id") or novel_id)
        # 已下载集合 + 章节元数据（章号/标题/字数）：get_chapters_range 才带章号
        numbers = await db.get_downloaded_chapter_numbers(novel["id"])
        downloaded_map: dict[int, dict] = {}
        if numbers:
            for ch in await db.get_chapters_range(novel["id"], min(numbers), max(numbers)):
                try:
                    downloaded_map[int(ch.get("chapter_number"))] = ch
                except (TypeError, ValueError):
                    continue

        # 官方目录（进程内缓存 10 分钟，避免反复打番茄接口）
        now = time.time()
        cached = _catalog_cache.get(source_book_id)
        official: list = []
        if cached and not refresh and now - cached[0] < 600:
            official = cached[1]
        else:
            try:
                official = await novel_downloader._fetch_chapter_list(source_book_id)
                _catalog_cache[source_book_id] = (now, official)
            except Exception as e:
                logger.warning(f"[Downloader API] 官方目录获取失败（降级本地视图）: {e}")

        catalog: list[dict] = []
        if official:
            for idx, ch in enumerate(official):
                ch_title = str(ch.get("title") or f"第{idx + 1}章")
                ch_num = ch.get("chapter_number")
                if ch_num is None:
                    from app.services.novel_downloader import extract_chapter_number_from_title
                    ch_num = extract_chapter_number_from_title(ch_title, fallback_idx=idx + 1)
                local = downloaded_map.get(ch_num)
                catalog.append({
                    "number": ch_num,
                    "title": (local and (local.get("title") or "")) or ch_title,
                    "downloaded": local is not None,
                    "word_count": (local or {}).get("word_count") or 0,
                })
        else:
            # 降级：仅本地视角（已知下载章 + 缺失号占位）
            total = int(novel.get("total_chapters") or 0)
            numbers = sorted(downloaded_map.keys())
            lower = min(numbers[0], 1) if numbers else 1
            upper = max(numbers[-1] if numbers else 0, total)
            for n in range(lower, upper + 1):
                local = downloaded_map.get(n)
                catalog.append({
                    "number": n,
                    "title": (local and (local.get("title") or "")) or f"第{n}章",
                    "downloaded": local is not None,
                    "word_count": (local or {}).get("word_count") or 0,
                })

        downloaded_count = sum(1 for c in catalog if c["downloaded"])
        return {
            "novel_id": novel["id"],
            "source_book_id": source_book_id,
            "title": novel.get("title") or "",
            "author": novel.get("author") or "",
            "official_toc": bool(official),
            "total": len(catalog),
            "downloaded": downloaded_count,
            "missing": len(catalog) - downloaded_count,
            "chapters": catalog,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取完整目录失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取完整目录失败: {str(e)}")


@router.get("/library/novel/{novel_id}/chapters", response_model=ChapterListResponse)
async def get_novel_chapters(
    novel_id: str,
    page: int = Query(1, ge=1, description="页码（从1开始）"),
    page_size: int = Query(50, ge=1, le=5000, description="每页数量"),
):
    """获取小说章节列表（分页）：支持本地下载库 -> 宿主机离线库 -> 在线官方目录三级穿透"""
    try:
        from app.services.fanqie_app_client import fanqie_app_client
        clean_id = str(novel_id).replace("fanqie_", "")
        db = get_novel_database()

        # 1. 先查本地 novel_assistant.db（先按 id，再按 source_book_id）
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(clean_id)
            if novel is not None:
                novel_id = novel["id"]

        if novel is not None:
            all_numbers = await db.get_downloaded_chapter_numbers(novel_id)
            total = len(all_numbers)
            if total > 0:
                start_idx = (page - 1) * page_size
                end_idx = start_idx + page_size
                page_numbers = all_numbers[start_idx:end_idx]
                chapters = []
                if page_numbers:
                    chapters = await db.get_chapters_range(
                        novel_id, page_numbers[0], page_numbers[-1]
                    )
                return ChapterListResponse(
                    novel_id=novel_id,
                    page=page,
                    page_size=page_size,
                    total=total,
                    chapters=chapters,
                )

        # 2. 穿透宿主机离线书库（offline-books manifest）
        manifest = fanqie_app_client.get_offline_book_manifest(clean_id)
        if manifest and manifest.get("directory", {}).get("chapters"):
            raw_chaps = manifest["directory"]["chapters"]
            total = len(raw_chaps)
            start_idx = (page - 1) * page_size
            end_idx = start_idx + page_size
            sliced = raw_chaps[start_idx:end_idx]
            chapters = [
                {
                    "id": str(ch.get("item_id") or f"{clean_id}_{ch.get('index', i)}"),
                    "novel_id": clean_id,
                    "item_id": str(ch.get("item_id") or ""),
                    "chapter_number": int(ch.get("index", start_idx + i)) + 1,
                    "title": ch.get("title") or f"第{start_idx + i + 1}章",
                    "word_count": int(ch.get("word_count") or 0),
                }
                for i, ch in enumerate(sliced)
            ]
            return ChapterListResponse(
                novel_id=clean_id,
                page=page,
                page_size=page_size,
                total=total,
                chapters=chapters,
            )

        # 3. 兜底：实时拉取官方在线目录（支持起点/飞卢/晋江/盐言 + 番茄）
        from app.services.multi_platform_reader import is_external_platform, get_platform_catalog
        if is_external_platform(novel_id):
            ext_chaps = await get_platform_catalog(novel_id)
            if ext_chaps:
                total = len(ext_chaps)
                start_idx = (page - 1) * page_size
                end_idx = start_idx + page_size
                return ChapterListResponse(
                    novel_id=novel_id,
                    page=page,
                    page_size=page_size,
                    total=total,
                    chapters=ext_chaps[start_idx:end_idx],
                )
            raise HTTPException(status_code=404, detail=f"暂未获取到该作品的在线目录: {novel_id}")

        online_chaps = await fanqie_app_client.get_online_directory(clean_id)
        if online_chaps:
            total = len(online_chaps)
            start_idx = (page - 1) * page_size
            end_idx = start_idx + page_size
            return ChapterListResponse(
                novel_id=clean_id,
                page=page,
                page_size=page_size,
                total=total,
                chapters=online_chaps[start_idx:end_idx],
            )

        raise HTTPException(status_code=404, detail=f"未找到小说目录: {novel_id}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取章节列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取章节列表失败: {str(e)}")


# 在线章节正文热缓存（最多 80 章，TTL 15 分钟），避免切章/预加载重复远程抓取与字体解密
_CHAPTER_HOT_CACHE: Dict[Tuple[str, int], Tuple[float, Dict[str, Any]]] = {}
_CHAPTER_HOT_CACHE_TTL = 900.0
_CHAPTER_HOT_CACHE_MAX = 80


def _hot_cache_get(key: Tuple[str, int]) -> Optional[Dict[str, Any]]:
    entry = _CHAPTER_HOT_CACHE.get(key)
    if not entry:
        return None
    ts, payload = entry
    if time.time() - ts > _CHAPTER_HOT_CACHE_TTL:
        _CHAPTER_HOT_CACHE.pop(key, None)
        return None
    return payload


def _hot_cache_put(key: Tuple[str, int], payload: Dict[str, Any]) -> None:
    if len(_CHAPTER_HOT_CACHE) >= _CHAPTER_HOT_CACHE_MAX:
        # 淘汰最早写入的一条
        oldest_key = min(_CHAPTER_HOT_CACHE.items(), key=lambda kv: kv[1][0])[0]
        _CHAPTER_HOT_CACHE.pop(oldest_key, None)
    _CHAPTER_HOT_CACHE[key] = (time.time(), payload)


async def _try_app_fulltext_payload(
    clean_id: str,
    item_id: str,
    chapter_number: int,
    fallback_title: str,
    expected_words: Optional[int] = None,
):
    """网页正文被截断时，尝试用本地 App 签名服务取完整正文。"""
    try:
        from app.services.fanqie_app_client import fanqie_app_client
        from app.services.chapter_integrity import build_chapter_integrity
        from app.services.fanqie_fulltext_signer import fetch_full_chapter

        full = await fetch_full_chapter(clean_id, item_id)
        if not full or not full.get("content"):
            return None
        paras = fanqie_app_client.parse_chapter_paragraphs(full.get("raw_content") or "")
        text = "\n\n".join(p["text"] for p in paras) if paras else full["content"]
        if not text:
            return None
        integrity = build_chapter_integrity(text, expected_words, source="app_full", locked=False)
        return {
            "id": item_id,
            "novel_id": clean_id,
            "item_id": item_id,
            "chapter_number": chapter_number,
            "title": full.get("title") or fallback_title,
            "content": text,
            "paragraphs": paras,
            "word_count": len(text),
            "author_say": "",
            **integrity,
        }
    except Exception as exc:
        logger.warning(f"[Downloader API] App 全文通道跳过 ({clean_id}/{item_id}): {exc}")
        return None


@router.get("/library/novel/{novel_id}/chapter/{chapter_number}")
async def get_chapter_content(novel_id: str, chapter_number: int):
    """获取单章正文（含精确段落 idx 与 item_id 供段评系统使用）：热缓存 -> 本地库 -> 宿主机离线库 -> 在线直拉"""
    try:
        from app.services.fanqie_app_client import fanqie_app_client
        clean_id = str(novel_id).replace("fanqie_", "")
        cache_key = (clean_id, int(chapter_number))
        cached_resp = _hot_cache_get(cache_key)
        if cached_resp is not None:
            return cached_resp
        db = get_novel_database()

        # 优先解析 offline manifest 以拿到准确的 item_id（用于拉取官方段评）
        manifest = fanqie_app_client.get_offline_book_manifest(clean_id)
        offline_item_id = ""
        offline_chap_meta = None
        if manifest and manifest.get("directory", {}).get("chapters"):
            raw_chaps = manifest["directory"]["chapters"]
            if 1 <= chapter_number <= len(raw_chaps):
                offline_chap_meta = raw_chaps[chapter_number - 1]
                offline_item_id = str(offline_chap_meta.get("item_id") or "")

        # 1. 优先从宿主机离线书库直读（含原始 <p idx="N"> 精准段评索引，零 PUA 乱码）
        if offline_item_id:
            offline_raw = fanqie_app_client.get_offline_chapter_content(clean_id, offline_item_id)
            if offline_raw:
                paras = fanqie_app_client.parse_chapter_paragraphs(offline_raw)
                clean_text = "\n\n".join(p["text"] for p in paras) if paras else offline_raw
                return {
                    "id": offline_item_id,
                    "novel_id": clean_id,
                    "item_id": offline_item_id,
                    "chapter_number": chapter_number,
                    "title": (offline_chap_meta or {}).get("title") or f"第{chapter_number}章",
                    "content": clean_text,
                    "paragraphs": paras,
                    "word_count": len(clean_text),
                    "author_say": "",
                    "source": "offline_cache",
                }

        # 2. 查本地 novel_assistant.db（先按 id，再按 source_book_id）
        chapter = await db.get_chapter(novel_id, chapter_number)
        resolved_source_id = clean_id
        if chapter is None:
            novel = await db.get_novel_by_source_book_id(clean_id)
            if novel is not None:
                resolved_source_id = novel.get("source_book_id") or clean_id
                chapter = await db.get_chapter(novel["id"], chapter_number)
        if chapter is not None:
            result = dict(chapter)
            if not result.get("item_id"):
                # 补齐 item_id 以支持段评
                online_item_id = offline_item_id or await fanqie_app_client.resolve_chapter_item_id(resolved_source_id, chapter_number)
                if online_item_id:
                    result["item_id"] = online_item_id
            raw_c = result.get("content") or ""
            if raw_c and any(0xE000 <= ord(c) <= 0xF8FF for c in raw_c):
                try:
                    raw_c = await novel_downloader._decrypt_chapter(raw_c, "")
                    result["content"] = raw_c
                except Exception as de:
                    logger.warning(f"[Downloader API] 本地章节 PUA 兜底解码跳过: {de}")
            result["paragraphs"] = fanqie_app_client.parse_chapter_paragraphs(raw_c)
            # 本地库若是早期网页试读版，按官方字数判定后尝试 App 全文升级
            try:
                if raw_c:
                    local_chaps = await fanqie_app_client.get_online_directory(resolved_source_id)
                    if local_chaps and 1 <= chapter_number <= len(local_chaps):
                        local_meta = local_chaps[chapter_number - 1]
                        local_expected = int(local_meta.get("word_count") or 0)
                        local_item_id = str(result.get("item_id") or local_meta.get("item_id") or "")
                        if local_expected and local_item_id and len(raw_c) < local_expected * 0.95:
                            app_payload = await _try_app_fulltext_payload(
                                resolved_source_id,
                                local_item_id,
                                chapter_number,
                                result.get("title") or local_meta.get("title") or f"第{chapter_number}章",
                                local_expected,
                            )
                            if app_payload:
                                _hot_cache_put(cache_key, app_payload)
                                return app_payload
            except Exception as upgrade_err:
                logger.warning(
                    f"[Downloader API] 本地试读升级跳过 ({resolved_source_id}#{chapter_number}): {upgrade_err}"
                )
            return result

        # 3. 兜底：在线实时抓取单章（非离线书也能直接点「阅读」，支持起点/飞卢/晋江 + 番茄）
        from app.services.multi_platform_reader import is_external_platform, get_platform_chapter_content
        if is_external_platform(novel_id):
            ext_ch = await get_platform_chapter_content(novel_id, chapter_number)
            if ext_ch:
                if not str(ext_ch.get("source") or "").endswith(("vip_locked", "protected")):
                    _hot_cache_put(cache_key, ext_ch)
                return ext_ch
            raise HTTPException(
                status_code=404,
                detail=f"未获取到该章节内容（novel_id={novel_id}, chapter={chapter_number}），可能受原平台会员权限保护",
            )

        online_chaps = await fanqie_app_client.get_online_directory(clean_id)
        if online_chaps and 1 <= chapter_number <= len(online_chaps):
            ch_meta = online_chaps[chapter_number - 1]
            item_id = ch_meta.get("item_id", "")
            ch_title = ch_meta.get("title") or f"第{chapter_number}章"
            if item_id:
                try:
                    ch_data = await novel_downloader._fetch_chapter_content(item_id)
                    if ch_data and ch_data.get("content"):
                        raw_html = ch_data["content"]
                        font_url = ch_data.get("font_url", "")
                        # 番茄在线直拉始终走 PUA 字体反混淆解码（_fetch_chapter_content 默认不返回 font_url）
                        try:
                            raw_html = await novel_downloader._decrypt_chapter(raw_html, font_url)
                        except Exception as de:
                            logger.warning(f"[Downloader API] 在线单章 PUA 解码跳过: {de}")
                        if font_url and any(0xE000 <= ord(c) <= 0xF8FF for c in raw_html):
                            try:
                                engine = get_glyph_hash_engine()
                                raw_html = await engine.decrypt_text(raw_html, font_url)
                            except Exception as de:
                                logger.warning(f"[Downloader API] 在线单章字体哈希解密跳过: {de}")
                        paras = fanqie_app_client.parse_chapter_paragraphs(raw_html)
                        clean_text = "\n\n".join(p["text"] for p in paras) if paras else raw_html
                        from app.services.chapter_integrity import build_chapter_integrity
                        integrity = build_chapter_integrity(
                            clean_text,
                            ch_data.get("word_count"),
                            source="online_live",
                            locked=bool(ch_meta.get("is_locked") or ch_meta.get("need_pay")),
                        )
                        live_payload = {
                            "id": item_id,
                            "novel_id": clean_id,
                            "item_id": item_id,
                            "chapter_number": chapter_number,
                            "title": ch_title,
                            "content": clean_text,
                            "paragraphs": paras,
                            "word_count": len(clean_text),
                            "author_say": "",
                            **integrity,
                        }
                        if integrity.get("is_truncated"):
                            app_payload = await _try_app_fulltext_payload(
                                clean_id,
                                item_id,
                                chapter_number,
                                ch_title,
                                ch_data.get("word_count"),
                            )
                            if app_payload and app_payload.get("word_count", 0) > len(clean_text):
                                live_payload = app_payload
                        _hot_cache_put(cache_key, live_payload)
                        return live_payload
                except Exception as live_err:
                    logger.warning(f"[Downloader API] 在线单章读取失败 ({clean_id}#{chapter_number}): {live_err}")
                    app_payload = await _try_app_fulltext_payload(
                        clean_id,
                        item_id,
                        chapter_number,
                        ch_title,
                        ch_meta.get("word_count"),
                    )
                    if app_payload:
                        _hot_cache_put(cache_key, app_payload)
                        return app_payload

        raise HTTPException(
            status_code=404,
            detail=f"未找到章节: novel_id={novel_id}, chapter={chapter_number}（请先点击下载或稍后重试）",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取章节内容失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取章节内容失败: {str(e)}")


@router.get("/library/novel/{novel_id}/full-text", response_model=FullTextResponse)
async def get_novel_full_text(novel_id: str):
    """
    获取小说全文（用于 L2 深度拆书）

    返回所有章节按顺序拼接的完整文本，包含书名、作者、简介等元数据。
    """
    try:
        db = get_novel_database()

        novel = await db.get_novel(novel_id)
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")

        content = await db.get_novel_full_text(novel_id)
        if not content:
            raise HTTPException(status_code=404, detail=f"该小说暂无章节内容: {novel_id}")

        # 获取章节数
        chapters = await db.get_chapters_ordered(novel_id)

        return FullTextResponse(
            novel_id=novel_id,
            title=novel.get("title", ""),
            author=novel.get("author", ""),
            description=novel.get("description", ""),
            content=content,
            chapter_count=len(chapters),
            word_count=len(content),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取全文失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取全文失败: {str(e)}")


@router.delete("/library/novel/{novel_id}")
async def delete_novel(novel_id: str, auth: None = Depends(require_auth)):
    """删除小说及其所有章节（幂等：记录已不存在时视为删除成功）"""
    try:
        db = get_novel_database()

        # 先按 id 查，再按 source_book_id 回退（与其他端点对齐）
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
        if novel is None:
            # 幂等删除：前端列表可能过期，目标状态（不存在）已达成，不报 404
            logger.info(f"[Downloader API] 删除目标已不存在（幂等成功）: {novel_id}")
            return {"success": True, "message": "该书已不在书库中（可能已被删除）"}

        await db.delete_novel(novel["id"])
        # V26.8: 同步清理本地导出文件（用户定义的书库同步语义：
        # 前端删除书籍 → 后端 DB + novels 目录 TXT 一并删除；未删除则文件保留）
        _title = (novel.get("title") or "").strip()
        _removed_files: list[str] = []
        if _title:
            _removed_files = _remove_book_txt_files(_title)
        logger.info(f"[Downloader API] 小说已删除: {novel['id']} - {_title}")
        return {"success": True, "message": f"已删除《{_title}》及其章节与本地文件"}
    except Exception as e:
        logger.error(f"[Downloader API] 删除小说失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除小说失败: {str(e)}")


@router.get("/library/search", response_model=SearchResponse)
async def search_library(
    q: str = Query(..., min_length=1, description="搜索关键词"),
    limit: int = Query(20, ge=1, le=100, description="返回结果数量上限"),
):
    """
    FTS5 全文搜索

    基于 trigram 分词器搜索所有章节标题和正文内容。
    """
    try:
        db = get_novel_database()
        results = await db.search_content(query=q, limit=limit)
        return SearchResponse(query=q, total=len(results), results=results)
    except Exception as e:
        logger.error(f"[Downloader API] 搜索失败: {e}")
        raise HTTPException(status_code=500, detail=f"搜索失败: {str(e)}")


@router.get("/library/stats", response_model=StatsResponse)
async def get_library_stats():
    """获取书库数据库统计信息"""
    try:
        db = get_novel_database()
        stats = await db.get_stats()
        return StatsResponse(**stats)
    except Exception as e:
        logger.error(f"[Downloader API] 获取统计信息失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取统计信息失败: {str(e)}")


# ============================================================
# 字形哈希引擎
# ============================================================

@router.get("/glyph/stats", response_model=GlyphStatsResponse)
async def get_glyph_stats():
    """获取字形轮廓哈希引擎统计信息"""
    try:
        engine = get_glyph_hash_engine()
        stats = engine.get_stats()
        return GlyphStatsResponse(**stats)
    except Exception as e:
        logger.error(f"[Downloader API] 获取字形引擎统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取字形引擎统计失败: {str(e)}")


# ============================================================
# 内置浏览器扫码/验证码登录
# ============================================================

@router.post("/login/start")
async def start_browser_login(auth: None = Depends(require_auth)):
    """启动内置浏览器登录（弹出可见 Chromium 窗口，用户扫码/验证码登录）"""
    try:
        from app.services.fanqie_login import fanqie_login_service
        result = await fanqie_login_service.start_login()
        if result.get("status") == "error":
            raise HTTPException(status_code=500, detail=result.get("message", "启动登录失败"))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 启动浏览器登录失败: {e}")
        raise HTTPException(status_code=500, detail=f"启动登录失败: {str(e)}")


@router.get("/login/status")
async def get_login_status():
    """查询内置登录流程状态"""
    from app.services.fanqie_login import fanqie_login_service
    return fanqie_login_service.get_status()


@router.post("/login/cancel")
async def cancel_browser_login():
    """取消内置浏览器登录（关闭弹出的浏览器窗口）"""
    from app.services.fanqie_login import fanqie_login_service
    fanqie_login_service.cancel()
    return {"status": "cancelled", "message": "登录已取消"}


# ============================================================
# 小说导出目录
# ============================================================

@router.post("/open-directory")
async def open_novels_directory(auth: None = Depends(require_auth)):
    """在文件管理器中打开小说保存目录"""
    import subprocess, sys, os
    from app.services.novel_downloader import configured_download_dir
    novels_dir = os.path.normpath(configured_download_dir())
    os.makedirs(novels_dir, exist_ok=True)

    if sys.platform == 'win32':
        os.startfile(novels_dir)
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', novels_dir])
    else:
        subprocess.Popen(['xdg-open', novels_dir])

    return {"success": True, "path": novels_dir}


@router.get("/novels-dir")
async def get_novels_directory():
    """获取小说保存目录路径"""
    import os
    from app.services.novel_downloader import configured_download_dir
    novels_dir = os.path.normpath(configured_download_dir())
    os.makedirs(novels_dir, exist_ok=True)
    # Count files
    txt_files = [f for f in os.listdir(novels_dir) if f.endswith('.txt')] if os.path.exists(novels_dir) else []
    return {"path": novels_dir, "novel_count": len(txt_files), "files": txt_files}


class ExportTxtPayload(BaseModel):
    custom_dir: Optional[str] = None
    custom_filename: Optional[str] = None
    include_comments: Optional[bool] = None


async def _do_export_txt(
    novel_id: str,
    custom_dir: Optional[str] = None,
    custom_filename: Optional[str] = None,
    include_comments: Optional[bool] = None,
) -> dict:
    """
    V11.3: 纯导出逻辑（无自愈检测），从数据库（或宿主机离线库）读取章节并写入 .txt 文件。

    供 export_novel_txt 端点的"快速路径"和后台自愈+导出任务共用。
    """
    import os
    import re
    from app.services.fanqie_app_client import fanqie_app_client

    db = get_novel_database()
    novel = await db.get_novel(novel_id)
    clean_book_id = str(novel_id).replace("fanqie_", "").strip()
    manifest = fanqie_app_client.get_offline_book_manifest(clean_book_id)

    if novel is None and not (manifest and manifest.get("directory", {}).get("chapters")):
        raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")

    book_meta = (manifest or {}).get("directory", {}).get("book", {})
    title = (novel.get("title", "") if novel else "") or book_meta.get("title", "") or f"novel_{clean_book_id}"
    author = (novel.get("author", "") if novel else "") or book_meta.get("author", "")
    description = (novel.get("description", "") if novel else "") or book_meta.get("description", "")

    # 简介自愈：三级兜底（本地 crawler.db 匹配 -> 在线番茄 API 补齐 -> 暂无简介）
    if not description or not description.strip() or description.strip() == "暂无简介":
        source_book_id = (novel.get("source_book_id", "") if novel else "") or clean_book_id
        clean_source_id = source_book_id.replace("fanqie_", "").strip() if source_book_id else ""

        # 1. 本地 crawler.db 极速反查
        try:
            from app.core.paths import CRAWLER_DB_PATH
            import aiosqlite
            async with aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=5.0) as c_db:
                c_db.row_factory = aiosqlite.Row
                cur = await c_db.execute(
                    "SELECT author, description FROM ranking_books WHERE book_id = ? OR book_id = ? OR name = ? ORDER BY id DESC LIMIT 1",
                    (source_book_id, f"fanqie_{clean_source_id}", title)
                )
                row = await cur.fetchone()
                if row and row["description"]:
                    description = row["description"]
                    if not author and row["author"]:
                        author = row["author"]
        except Exception as db_e:
            logger.warning(f"[Downloader API] crawler.db 简介自愈反查异常: {db_e}")

        # 2. 在线番茄 API 补全
        if (not description or description.strip() == "暂无简介") and clean_source_id:
            try:
                from app.services.novel_downloader import novel_downloader
                fetched_info = await novel_downloader._fetch_book_info(clean_source_id)
                if fetched_info and fetched_info.get("description"):
                    description = fetched_info["description"]
                    if not author and fetched_info.get("author"):
                        author = fetched_info["author"]
            except Exception as e:
                logger.warning(f"[Downloader API] 在线补全简介失败: {e}")

        # 3. 若成功自愈，写回 novels 表
        if novel and description and description.strip() != "暂无简介":
            try:
                conn = await db._get_connection()
                try:
                    await conn.execute(
                        "UPDATE novels SET description = ?, author = COALESCE(NULLIF(author, ''), ?), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (description, author, novel_id),
                    )
                    await conn.commit()
                finally:
                    await conn.close()
                logger.info(f"[Downloader API] 导出自愈补齐小说简介成功并持久化: novel_id={novel_id}")
            except Exception as save_e:
                logger.warning(f"[Downloader API] 自愈简介持久化失败: {save_e}")

    chapters = await db.get_chapters_ordered(novel_id) if novel else []
    if not chapters and manifest and manifest.get("directory", {}).get("chapters"):
        for ch in manifest["directory"]["chapters"]:
            c_content = fanqie_app_client.get_offline_chapter_content(clean_book_id, ch.get("item_id", "")) or ""
            if c_content:
                chapters.append({
                    "chapter_number": ch.get("index", 0) + 1,
                    "title": ch.get("title", ""),
                    "content": c_content,
                    "item_id": ch.get("item_id", ""),
                })
    if not chapters:
        raise HTTPException(status_code=404, detail=f"该小说暂无章节内容: {novel_id}")

    safe_title = re.sub(r'[\\/:*?"<>|]', '', title).strip() or f"novel_{novel_id}"
    save_dir = (custom_dir or "").strip() or _get_configured_download_dir()
    os.makedirs(save_dir, exist_ok=True)
    raw_filename = (custom_filename or "").strip()
    if raw_filename:
        safe_filename = re.sub(r'[\\/:*?"<>|]', '_', raw_filename).strip()
        if not safe_filename.lower().endswith(".txt"):
            safe_filename += ".txt"
    else:
        safe_filename = f"{safe_title}.txt"
    file_path = os.path.join(save_dir, safe_filename)

    indent = "\u3000\u3000"

    # 段评导出：开关（请求参数优先，否则设置页）开启时真抓取喂入；
    # 无数据/失败由 comment_export 明示进文件与返回 stats，不假装附带。
    from app.services.download_settings_store import get_download_settings as _get_dl_settings

    dl_settings = _get_dl_settings()
    eff_include_comments = (
        bool(include_comments) if include_comments is not None
        else bool(dl_settings.export_include_comments)
    )
    comment_stats = None
    if eff_include_comments:
        from app.services.comment_export import fetch_paragraph_comments_for_chapters

        source_book_id = (novel.get("source_book_id", "") if novel else "") or clean_book_id
        comment_stats = await fetch_paragraph_comments_for_chapters(
            chapters, source_book_id, settings=dl_settings.model_dump()
        )

    lines = []
    lines.append(f"小说名：{title}")
    lines.append(f"作者：{author if author else '未知'}")
    if description and description.strip() and description.strip() != "暂无简介":
        clean_desc = description.strip()
        if "\n" in clean_desc:
            lines.append("内容简介：")
            for d_line in clean_desc.splitlines():
                d_text = d_line.strip()
                if d_text:
                    lines.append(f"{indent}{d_text}")
        else:
            lines.append(f"内容简介：{clean_desc}")
    else:
        lines.append("内容简介：暂无简介")
    lines.append("")

    for ch in chapters:
        ch_title = (ch.get("title") or "").strip()
        if ch_title:
            lines.append("")
            lines.append(ch_title)
            lines.append("")

        raw_content = ch.get("content") or ""
        # 1. 清理 HTML 标签与富文本实体，防止富文本标签污染导出的纯文本
        clean_text = re.sub(r'<br\s*/?>', '\n', raw_content, flags=re.IGNORECASE)
        clean_text = re.sub(r'</(p|div|h[1-6]|li|tr)>', '\n', clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r'<[^>]+>', '', clean_text)
        clean_text = clean_text.replace('&nbsp;', ' ').replace('&emsp;', '\u3000')

        # 2. 规整自然段：严格段首两全角空格缩进，空行不残留裸缩进
        for raw_line in clean_text.splitlines():
            text = raw_line.strip().lstrip(' \t\u3000')
            if text:
                lines.append(f"{indent}{text}")
        lines.append("")

        # 3. 段评块（开启段评导出时）：标题/分隔线/说明/条数均按设置渲染
        if eff_include_comments:
            from app.services.comment_export import render_txt_chapter_comments

            comment_lines, _cp, _cn = render_txt_chapter_comments(
                ch, settings=dl_settings.model_dump()
            )
            lines.extend(comment_lines)
            if comment_lines and comment_lines[-1] != "":
                lines.append("")

    with open(file_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")

    # 若用户开启「导出时同时保存封面图片」，在同目录另存封面图片
    try:
        from app.services.epub_exporter import _download_bytes, _convert_image_compat

        if dl_settings.export_save_cover_image:
            cover_url = (novel.get("cover_url", "") if novel else "") or book_meta.get("cover_url", "")
            if cover_url:
                c_raw = _download_bytes(cover_url, timeout=6)
                if c_raw:
                    c_bytes, c_ext, _ = _convert_image_compat(c_raw, dl_settings.epub_image_compat_mode)
                    stem, _ = os.path.splitext(file_path)
                    with open(f"{stem}.{c_ext}", "wb") as cf:
                        cf.write(c_bytes)
                    logger.info(f"[Downloader API] 已同步另存封面图片: {stem}.{c_ext}")
    except Exception as cover_err:
        logger.warning(f"[Downloader API] TXT 导出另存封面图片跳过: {cover_err}")

    file_size = os.path.getsize(file_path)
    logger.info(f"[Downloader API] TXT 导出成功: {file_path} ({file_size} bytes, {len(chapters)} chapters)")

    result = {
        "success": True,
        "file_path": file_path,
        "file_name": safe_filename,
        "file_size": file_size,
        "chapter_count": len(chapters),
        "title": title,
        "author": author,
        "include_comments": eff_include_comments,
    }
    if comment_stats is not None:
        result["comment_stats"] = comment_stats
    _record_export_task(title, file_path, file_size, len(chapters))
    return result


@router.post("/library/novel/{novel_id}/export-txt")
async def export_novel_txt(
    novel_id: str,
    background_tasks: BackgroundTasks,
    payload: Optional[ExportTxtPayload] = None,
):
    """
    V11.3: 自愈型导出（异步版）。

    导出前自动核对缺失章：
    - 无缺失 → 立即导出，返回文件信息（快速路径）
    - 有缺失（≤50章）→ 后台启动自愈补齐+导出，立即返回进度 key，
      前端通过 /download/progress/{source_book_id} 轮询，完成后再请求一次即可获取文件。
    """
    try:
        from app.services.fanqie_app_client import fanqie_app_client
        db = get_novel_database()
        custom_dir = payload.custom_dir if payload else None
        custom_filename = payload.custom_filename if payload else None
        include_comments = payload.include_comments if payload else None

        novel = await db.get_novel(novel_id)
        clean_book_id = str(novel_id).replace("fanqie_", "").strip()
        manifest = fanqie_app_client.get_offline_book_manifest(clean_book_id)
        if novel is None and not (manifest and manifest.get("directory", {}).get("chapters")):
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")

        title = (novel.get("title", "") if novel else "") or clean_book_id
        source_book_id = (novel.get("source_book_id", "") if novel else "")
        total = (novel.get("total_chapters", 0) if novel else 0)

        # ── 自愈检测 ──
        if novel and source_book_id and total > 0:
            downloaded = await db.get_downloaded_chapter_numbers(novel_id)
            downloaded_set = set(downloaded)
            missing = [i for i in range(1, total + 1) if i not in downloaded_set]

            if missing and len(missing) <= 50:
                logger.info(
                    f"[Downloader API] 导出前检测到 {len(missing)} 章缺失，启动后台自愈+导出: 《{title}》"
                )

                if not novel_downloader.try_reserve(source_book_id):
                    progress = await novel_downloader.get_download_progress(source_book_id)
                    current_status = progress.get("status", "idle")
                    if current_status in ("cancelling", "cancelled"):
                        novel_downloader.release(source_book_id)
                        logger.info(f"[Downloader API] 检测到残留状态({current_status})，已强制释放下载通道")
                        if not novel_downloader.try_reserve(source_book_id):
                            raise HTTPException(
                                status_code=409,
                                detail="该小说下载任务正在运行中，请勿重复操作。",
                            )
                    else:
                        raise HTTPException(
                            status_code=409,
                            detail="该小说下载任务正在运行中，请勿重复操作。",
                        )

                async def _heal_then_export():
                    try:
                        logger.info(
                            f"[Downloader API] 导出场景精准补齐 {len(missing)} 章缺失: {missing[:10]}..."
                        )
                        await novel_downloader.heal_and_download_missing(
                            book_id=source_book_id,
                            max_chapters=0,
                        )
                        await _do_export_txt(novel_id, custom_dir=custom_dir, custom_filename=custom_filename, include_comments=include_comments)
                        logger.info(f"[Downloader API] 后台自愈+导出完成: 《{title}》")
                    except Exception as e:
                        logger.error(f"[Downloader API] 后台自愈+导出失败: {e}")
                    finally:
                        novel_downloader.release(source_book_id)

                background_tasks.add_task(_heal_then_export)

                return {
                    "status": "healing",
                    "message": f"检测到 {len(missing)} 章缺失，正在后台补齐并导出...",
                    "progress_key": source_book_id,
                    "missing_count": len(missing),
                    "total_chapters": total,
                    "novel_id": novel_id,
                }

        # ── 快速路径：无缺失，直接导出 ──
        return await _do_export_txt(novel_id, custom_dir=custom_dir, custom_filename=custom_filename, include_comments=include_comments)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] TXT 导出失败: {e}")
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


@router.get("/library/novel/{novel_id}/quality-report", response_model=QualityReportResponse)
async def get_quality_report(novel_id: str):
    """获取下载质量报告（缺失章节、失败章节、完整度评分）"""
    try:
        db = get_novel_database()
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
            if novel is not None:
                novel_id = novel["id"]
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")

        total = novel.get("total_chapters", 0)
        if total == 0:
            return QualityReportResponse(
                novel_id=novel_id,
                title=novel.get("title", ""),
                total_chapters=0,
                downloaded_chapters=0,
                completeness=0.0,
                quality_score=0.0,
            )

        # 获取所有已下载章节号
        downloaded_numbers = await db.get_downloaded_chapter_numbers(novel_id)
        downloaded_set = set(downloaded_numbers)

        # 找出缺失章节
        missing = [i for i in range(1, total + 1) if i not in downloaded_set]

        # 检查每个章节的内容质量
        chapter_details: List[ChapterQuality] = []
        failed_chapters: List[int] = []

        for i in range(1, total + 1):
            if i in downloaded_set:
                ch = await db.get_chapter(novel_id, i)
                word_count = ch.get("word_count", 0) if ch else 0
                quality = 1.0 if word_count >= 300 else (word_count / 300 if word_count > 0 else 0.0)
                if word_count < 300:
                    failed_chapters.append(i)
                chapter_details.append(ChapterQuality(
                    chapter_number=i,
                    title=ch.get("title", f"第{i}章") if ch else f"第{i}章",
                    word_count=word_count,
                    is_missing=False,
                    quality_score=quality,
                ))
            else:
                chapter_details.append(ChapterQuality(
                    chapter_number=i,
                    title=f"第{i}章",
                    word_count=0,
                    is_missing=True,
                    quality_score=0.0,
                ))

        all_missing = sorted(set(missing + failed_chapters))
        # 统计范围必须严格局限在 [1, total] 范围内，绝不能把超出当前任务范围的章节叠加到分子上导致分子大于分母
        downloaded_in_range = len([i for i in range(1, total + 1) if i in downloaded_set])
        downloaded = min(downloaded_in_range, total)
        completeness = min(1.0, max(0.0, downloaded / total)) if total > 0 else 0.0
        avg_quality = (
            sum(d.quality_score for d in chapter_details) / len(chapter_details)
            if chapter_details else 0.0
        )

        return QualityReportResponse(
            novel_id=novel_id,
            title=novel.get("title", ""),
            total_chapters=total,
            downloaded_chapters=downloaded,
            missing_chapters=all_missing,
            failed_chapters=failed_chapters,
            completeness=completeness,
            quality_score=avg_quality,
            chapter_details=chapter_details,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取质量报告失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取质量报告失败: {str(e)}")


@router.post("/library/novel/{novel_id}/retry-missing", response_model=RetryMissingResponse)
async def retry_missing_chapters(novel_id: str, body: RetryMissingRequest = RetryMissingRequest()):
    """精准重试缺失/失败章节，仅走书源通道，不重走官方 API"""
    try:
        db = get_novel_database()
        novel = await db.get_novel(novel_id)
        if novel is None:
            novel = await db.get_novel_by_source_book_id(novel_id)
            if novel is not None:
                novel_id = novel["id"]
        if novel is None:
            raise HTTPException(status_code=404, detail=f"未找到小说: {novel_id}")

        source_book_id = novel.get("source_book_id", "")
        if not source_book_id:
            raise HTTPException(status_code=400, detail="该小说无 source_book_id，无法重试")

        # 确定要重试的章节
        chapters_to_retry = body.chapter_numbers
        if chapters_to_retry is None:
            total = novel.get("total_chapters", 0)
            downloaded = await db.get_downloaded_chapter_numbers(novel_id)
            downloaded_set = set(downloaded)
            chapters_to_retry = [i for i in range(1, total + 1) if i not in downloaded_set]

        if not chapters_to_retry:
            return RetryMissingResponse(
                success=True, task_id="", retry_count=0,
                message="没有缺失章节需要重试",
            )

        # 启动重试（仅书源通道，进度与主任务隔离）
        task_id = source_book_id
        await novel_downloader.heal_and_download_missing(
            book_id=source_book_id,
            max_chapters=0,
        )

        return RetryMissingResponse(
            success=True, task_id=task_id,
            retry_count=len(chapters_to_retry),
            message=f"已启动精准重试 {len(chapters_to_retry)} 个缺失章节",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 重试缺失章节失败: {e}")
        raise HTTPException(status_code=500, detail=f"重试失败: {str(e)}")


class HealMissingRequest(BaseModel):
    """V11.2 自愈补齐请求体"""
    book_id: str = Field(..., description="番茄小说 book_id（source_book_id）")
    max_chapters: int = Field(0, description="最大章节数，0 表示全部")


@router.post("/download/retry-missing")
async def heal_missing_chapters(
    payload: HealMissingRequest,
    background_tasks: BackgroundTasks,
    auth: None = Depends(require_auth),
):
    """
    V11.2: 手动/自动一键补齐缺失和残缺章节（不重复下载已有章节）。

    与 /library/novel/{novel_id}/retry-missing 的区别：
    - 本端点接收 book_id（source_book_id），更贴合前端下载管理器的任务标识
    - 本端点使用 heal_and_download_missing 算法，同时检测"缺失章"和"残章"（字数不达标）
    - 补齐完成后自动升级小说状态为 completed

    异步执行：端点立即返回，补齐任务在后台运行，进度可通过
    /downloader/download/progress/{book_id} 轮询。
    """
    book_id = payload.book_id

    # 尝试占用下载通道（支持终态残留与 30s 僵死自愈）
    if not novel_downloader.try_reserve_stale_aware(book_id, stale_seconds=30.0):
        progress = await novel_downloader.get_download_progress(book_id)
        current_status = progress.get("status", "idle")
        # 仅当任务确实处于活跃运行态时才判定为冲突
        if current_status in ("downloading", "running", "starting", "analyzing", "scraping", "pending"):
            raise HTTPException(
                status_code=409,
                detail="该小说的下载任务正在进行中，请在右上角「下载」管理器中查看进度或等待其完成。",
            )
        # 其余所有非活跃状态（partial, failed, completed, cancelled, idle 等）均为残留锁，安全清理后接管
        novel_downloader.release(book_id)
        if not novel_downloader.try_reserve(book_id):
            raise HTTPException(
                status_code=409,
                detail="该小说的下载任务正在进行中，请在右上角「下载」管理器中查看进度或等待其完成。",
            )

    async def _run_heal():
        try:
            await novel_downloader.heal_and_download_missing(
                book_id=book_id,
                max_chapters=payload.max_chapters,
            )
        except Exception as e:
            logger.error(f"[Downloader API] 自愈补齐失败: {e}")
        finally:
            novel_downloader.release(book_id)

    background_tasks.add_task(_run_heal)

    return {
        "code": 0,
        "message": "success",
        "data": {
            "book_id": book_id,
            "message": "自愈补齐任务已在后台启动，请通过进度接口轮询结果。",
        },
    }


# ============================================================
# Settings 通用读写工具
# ============================================================

async def _upsert_setting(key: str, value: str, category: str = "downloader"):
    """写入或更新 settings 表"""
    import aiosqlite
    from app.core.paths import DATABASE_PATH
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, category, updated_at) "
            "VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
            (key, value, category),
        )
        await db.commit()


async def _read_setting(key: str) -> Optional[str]:
    """读取 settings 表中的单个键值"""
    import aiosqlite
    from app.core.paths import DATABASE_PATH
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None) as db:
        async with db.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else None


# ============================================================
# 书源管理 API（Legado 风格书源导入/开关/API Key 配置）
# ============================================================

class ImportBookSourceRequest(BaseModel):
    """书源导入请求：支持链接导入或原始 JSON 导入，可附带 API Key"""
    url: Optional[str] = None
    raw_json: Optional[str] = None
    api_key: Optional[str] = None


class UpdateBookSourceRequest(BaseModel):
    """书源更新请求：按需更新开关状态或 API Key"""
    is_active: Optional[bool] = None
    api_key: Optional[str] = None


async def _get_db_connection():
    """获取 app.db 的 aiosqlite 连接"""
    import aiosqlite
    from app.core.paths import DATABASE_PATH
    return aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)


@router.get("/sources")
async def get_book_sources():
    """获取所有已导入的书源列表"""
    try:
        async with await _get_db_connection() as db:
            async with db.execute(
                "SELECT id, name, url, import_url, api_key, is_active, config_json "
                "FROM download_book_sources ORDER BY created_at"
            ) as cursor:
                rows = await cursor.fetchall()

            sources = []
            for r in rows:
                try:
                    config = json.loads(r[6]) if r[6] else {}
                except (json.JSONDecodeError, TypeError):
                    config = {}

                sources.append({
                    "id": r[0],
                    "name": r[1],
                    "url": r[2],
                    "import_url": r[3],
                    "api_key": mask_api_key(r[4] or ""),
                    "has_api_key": has_api_key(r[4] or ""),
                    "api_key_preview": (r[4] or "")[:8] + "..." if r[4] else "",
                    "is_active": bool(r[5]),
                    "config_json": config,
                })

            return {"success": True, "data": sources}
    except Exception as e:
        logger.error(f"[Downloader API] 获取书源列表异常: {e}")
        raise HTTPException(status_code=500, detail=f"获取书源列表失败: {e}")


@router.post("/sources/import")
async def import_book_source(payload: ImportBookSourceRequest, auth: None = Depends(require_auth)):
    """
    导入书源（统一入口）：支持 URL 链接导入或原始 JSON 字符串导入。
    所有书源统一写入规则书源系统（novel_rules.json），不再写入 download_book_sources 表。
    兼容 Legado 标准字段（bookSourceName/bookSourceUrl）与自定义简写（name/url）。
    """
    import httpx
    from app.services.rule_importer import import_from_text, RuleStore
    from app.services.novel_rule import NovelRule

    raw_text = payload.raw_json

    # 1. 书源 URL 链接导入 → 异步下载内容
    if payload.url:
        try:
            validated_url = validate_url(payload.url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"URL 不安全: {e}")

        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=False,
                verify=True,
            ) as client:
                response = await client.get(validated_url)
                if response.status_code != 200:
                    raise HTTPException(
                        status_code=400,
                        detail=f"书源链接请求失败（HTTP {response.status_code}），请检查网络链接"
                    )
                raw_text = response.text
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"下载书源链接失败: {e}")

    if not raw_text:
        raise HTTPException(status_code=400, detail="未提供书源链接或 JSON 数据")

    # 2. 统一调用规则书源导入器（自动识别 JSON / Legado / ESO 格式）
    try:
        result = import_from_text(raw_text)
    except Exception as e:
        logger.error(f"[Downloader API] 规则书源导入异常: {e}")
        raise HTTPException(status_code=500, detail=f"导入书源失败: {e}")

    if not result.success or result.imported == 0:
        detail = result.errors[0] if result.errors else "导入失败，请检查内容格式"
        raise HTTPException(status_code=400, detail=detail)

    # 3. 如果提供了 API Key，注入到已导入规则的 headers 中
    if payload.api_key and result.rule_ids:
        try:
            store = RuleStore()
            for rule_id in result.rule_ids:
                rule = store.get(rule_id)
                if rule:
                    try:
                        headers = json.loads(rule.headers) if rule.headers else {}
                    except (json.JSONDecodeError, TypeError):
                        headers = {}
                    # 将 API Key 注入到 headers 中（常见格式：Authorization 或 apikey）
                    if "Authorization" not in headers and "apikey" not in headers:
                        headers["apikey"] = payload.api_key
                    rule.headers = json.dumps(headers, ensure_ascii=False)
                    store.update(rule_id, rule)
        except Exception as e:
            logger.warning(f"[Downloader API] API Key 注入失败: {e}")

    return {
        "success": True,
        "msg": f"成功导入 {result.imported} 个书源",
        "imported": result.imported,
        "failed": result.failed,
        "rule_ids": result.rule_ids,
    }


@router.put("/sources/{source_id}")
async def update_book_source(source_id: str, payload: UpdateBookSourceRequest, auth: None = Depends(require_auth)):
    """
    更新书源状态（开启/关闭）或修改其 API Key。
    用户仅需在此输入 API Key 即可生效，后台下载时自动替换 {{api_key}} 占位符。
    """
    try:
        async with await _get_db_connection() as db:
            updates = []
            params = []

            if payload.is_active is not None:
                updates.append("is_active = ?")
                params.append(1 if payload.is_active else 0)

            if payload.api_key is not None:
                updates.append("api_key = ?")
                params.append(encrypt_api_key(payload.api_key))

            if not updates:
                raise HTTPException(status_code=400, detail="未提供任何更新字段")

            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(source_id)

            cursor = await db.execute(
                f"UPDATE download_book_sources SET {', '.join(updates)} WHERE id = ?",
                params
            )

            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail="书源不存在")

            await db.commit()

        return {"success": True, "msg": "配置更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 更新书源异常: {e}")
        raise HTTPException(status_code=500, detail=f"更新书源失败: {e}")


@router.delete("/sources/{source_id}")
async def delete_book_source(source_id: str, auth: None = Depends(require_auth)):
    """删除指定的自定义书源"""
    try:
        async with await _get_db_connection() as db:
            cursor = await db.execute(
                "DELETE FROM download_book_sources WHERE id = ?", (source_id,)
            )

            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail="书源不存在")

            await db.commit()

        return {"success": True, "msg": "书源已删除"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 删除书源异常: {e}")
        raise HTTPException(status_code=500, detail=f"删除书源失败: {e}")


class QuickApiSourceRequest(BaseModel):
    """极简 API Key 快速绑定请求"""
    name: str
    url: str
    api_key: str


@router.post("/sources/quick-api")
async def create_quick_api_source(payload: QuickApiSourceRequest, auth: None = Depends(require_auth)):
    """
    极简 API Key 快速通道：只需名称 + URL + Key 即可创建书源。
    自动生成标准 JSON API 解析模板，无需手动配置 Legado 规则。
    """
    import hashlib

    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="渠道名称不能为空")
    if not payload.url.strip():
        raise HTTPException(status_code=400, detail="API 端点不能为空")
    if not payload.api_key.strip():
        raise HTTPException(status_code=400, detail="API Key 不能为空")

    base_url = payload.url.strip().rstrip("/")
    source_id = hashlib.md5(f"quick_{base_url}".encode()).hexdigest()

    # 自动生成通用 JSON API 解析配置
    auto_config = {
        "bookSourceName": payload.name.strip(),
        "bookSourceUrl": base_url,
        "bookSourceType": "text",
        "searchUrl": f"{base_url}/search?q={{{{key}}}}",
        "ruleSearch": {
            "bookList": "$.data.list",
            "name": "$.title",
            "author": "$.author",
            "bookUrl": "$.url",
        },
        "headers": json.dumps({
            "Authorization": f"Bearer {{{{api_key}}}}",
            "Content-Type": "application/json",
        }),
    }

    try:
        async with await _get_db_connection() as db:
            await db.execute(
                "INSERT OR REPLACE INTO download_book_sources "
                "(id, name, url, import_url, config_json, api_key, is_active, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)",
                (
                    source_id,
                    payload.name.strip(),
                    base_url,
                    None,
                    json.dumps(auto_config, ensure_ascii=False),
                    encrypt_api_key(payload.api_key.strip()),
                )
            )
            await db.commit()

        return {"success": True, "msg": f"API Key 快速通道 [{payload.name}] 已建立"}
    except Exception as e:
        logger.error(f"[Downloader API] 快速创建书源异常: {e}")
        raise HTTPException(status_code=500, detail=f"创建失败: {e}")


# ============================================================
# 规则书源引擎（通用规则解析，支持任意站点）
# ============================================================

class RuleImportRequest(BaseModel):
    """规则书源导入请求"""
    text: str = Field(..., description="导入内容（JSON / Legado JSON / ESO 压缩 / URL）")


class RuleUpdateRequest(BaseModel):
    """规则书源更新请求"""
    rule: dict = Field(..., description="更新后的规则字典")


class RuleSearchRequest(BaseModel):
    """规则书源搜索请求"""
    keyword: str = Field(..., description="搜索关键词")
    rule_id: Optional[str] = Field(None, description="指定规则 ID（空则搜索所有已启用规则）")
    page: int = Field(1, ge=1, description="页码")


class RuleDownloadRequest(BaseModel):
    """规则书源下载请求"""
    toc_url: str = Field(..., description="目录页 URL")
    rule_id: Optional[str] = Field(None, description="指定规则 ID（空则自动匹配）")
    max_chapters: Optional[int] = Field(None, description="最大下载章节数")


@router.get("/rules")
async def list_rules(
    group: Optional[str] = Query(None, description="按分组过滤"),
    enabled_only: bool = Query(False, description="仅返回已启用的规则"),
):
    """获取所有已导入的规则书源列表"""
    try:
        from app.services.rule_importer import RuleStore
        store = RuleStore()
        rules = store.list_all(group=group or "", enabled_only=enabled_only)
        return {
            "success": True,
            "total": len(rules),
            "rules": [r.model_dump() for r in rules],
            "groups": store.get_groups(),
        }
    except Exception as e:
        logger.error(f"[Downloader API] 获取规则列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取规则列表失败: {e}")


@router.post("/rules/import")
async def import_rules(payload: RuleImportRequest, auth: None = Depends(require_auth)):
    """
    导入规则书源（高性能版：预解析 → 并发检测 → 只存储可用的）。

    优化点：
    1. 只解析不存储，避免"先全部写入再删除"的重复IO
    2. 复用 httpx 连接池，HEAD 请求代替 GET
    3. 超时 4 秒（不可达域名快速失败）
    4. Semaphore 并发限制（最多 20 个同时检测）
    5. 可用书源批量存储，只写一次文件
    """
    try:
        from app.services.rule_importer import parse_rules_from_text, RuleStore, _import_api_keys
        import httpx
        from datetime import datetime

        # ── 0. V26.5: API 密钥批量导入（每行/逗号分隔一把 32+ 位十六进制）──
        # 密钥走专用通道：合并进 API 书源的 key 池（多 key 轮换），跳过网页可用性检测
        import re as _re
        _key_re = _re.compile(r"^[a-fA-F0-9]{32,}$")
        _nonempty = [ln.strip() for ln in payload.text.splitlines() if ln.strip()]
        if _nonempty and all(_key_re.match(ln) for ln in _nonempty):
            result = _import_api_keys(_nonempty)
            return {
                "success": result.success,
                "total": result.total,
                "imported": result.imported,
                "failed": result.failed,
                "errors": result.errors[:10],
                "rule_ids": result.rule_ids,
                "available": result.imported,
                "filtered": 0,
                "filtered_sources": [],
                "disabled": 0,
                "disabled_sources": [],
            }

        # ── 1. 预解析（只解析不存储，同步操作放到线程池）──
        rules, errors, total = await asyncio.to_thread(
            parse_rules_from_text, payload.text
        )

        if not rules:
            return {
                "success": False,
                "total": total,
                "imported": 0,
                "failed": len(errors),
                "errors": errors[:10],
                "rule_ids": [],
                "available": 0,
                "filtered": 0,
                "filtered_sources": [],
                "disabled": 0,
                "disabled_sources": [],
            }

        # ── 2. 并发检测可用性（复用连接池 + HEAD + 超时4秒 + 并发限制）──
        semaphore = asyncio.Semaphore(20)
        filtered_sources = []
        available_rules = []

        async def _check(rule) -> tuple:
            """检测单个书源，返回 (rule, is_available, message)"""
            if not rule.host:
                return (rule, False, "无 host 地址")
            url = rule.host.strip()
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            # SSRF 防护：验证 URL 安全性
            try:
                url = validate_url(url)
            except ValueError as e:
                return (rule, False, f"URL 不安全: {e}")
            async with semaphore:
                try:
                    # 优先 HEAD（轻量），不支持则回退 GET
                    resp = await client.head(
                        url,
                        headers={"User-Agent": "Mozilla/5.0"},
                        follow_redirects=False,
                    )
                    if resp.status_code in (405, 403, 501):
                        resp = await client.get(
                            url,
                            headers={"User-Agent": "Mozilla/5.0"},
                            follow_redirects=False,
                        )
                    is_ok = resp.status_code < 400
                    return (rule, is_ok, f"HTTP {resp.status_code}")
                except httpx.TimeoutException:
                    return (rule, False, "连接超时")
                except httpx.ConnectError:
                    return (rule, False, "连接失败")
                except Exception as e:
                    return (rule, False, str(e)[:60])

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=3.0, read=4.0, write=2.0, pool=2.0),
            verify=True,
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=10),
        ) as client:
            check_tasks = [_check(rule) for rule in rules]
            check_results = await asyncio.gather(*check_tasks, return_exceptions=True)

        # ── 3. 分类结果 ──
        now = datetime.now().isoformat()
        for cr in check_results:
            if isinstance(cr, Exception):
                continue
            rule, is_available, message = cr
            if is_available:
                rule.check_status = "ok"
                rule.last_check_time = now
                available_rules.append(rule)
            else:
                filtered_sources.append({
                    "name": rule.name,
                    "host": rule.host,
                    "reason": message,
                })

        # ── 4. 批量存储可用的书源（只写一次文件）──
        store = RuleStore()
        available_rule_ids = store.add_batch(available_rules) if available_rules else []

        return {
            "success": len(available_rule_ids) > 0,
            "total": total,
            "imported": len(available_rule_ids),
            "failed": len(errors),
            "errors": errors[:10],
            "rule_ids": available_rule_ids,
            "available": len(available_rule_ids),
            "filtered": len(filtered_sources),
            "filtered_sources": filtered_sources,
            "disabled": len(filtered_sources),
            "disabled_sources": filtered_sources,
        }
    except Exception as e:
        logger.error(f"[Downloader API] 导入规则失败: {e}")
        raise HTTPException(status_code=500, detail=f"导入规则失败: {e}")


@router.get("/rules/{rule_id}")
async def get_rule(rule_id: str):
    """获取单条规则详情"""
    try:
        from app.services.rule_importer import RuleStore
        store = RuleStore()
        rule = store.get(rule_id)
        if not rule:
            raise HTTPException(status_code=404, detail=f"未找到规则: {rule_id}")
        return {"success": True, "rule": rule.model_dump()}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 获取规则详情失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取规则详情失败: {e}")


@router.put("/rules/{rule_id}")
async def update_rule(rule_id: str, payload: RuleUpdateRequest, auth: None = Depends(require_auth)):
    """更新规则书源"""
    try:
        from app.services.rule_importer import RuleStore
        from app.services.novel_rule import NovelRule
        store = RuleStore()
        rule = NovelRule(**payload.rule)
        if store.update(rule_id, rule):
            return {"success": True, "message": "规则已更新"}
        else:
            raise HTTPException(status_code=404, detail=f"未找到规则: {rule_id}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 更新规则失败: {e}")
        raise HTTPException(status_code=500, detail=f"更新规则失败: {e}")


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, auth: None = Depends(require_auth)):
    """删除规则书源"""
    try:
        from app.services.rule_importer import RuleStore
        store = RuleStore()
        if store.delete(rule_id):
            return {"success": True, "message": "规则已删除"}
        else:
            raise HTTPException(status_code=404, detail=f"未找到规则: {rule_id}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Downloader API] 删除规则失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除规则失败: {e}")


@router.post("/rules/{rule_id}/check")
async def check_rule(rule_id: str):
    """
    检测规则书源可用性。

    向书源的 host 发送 HTTP GET 请求，根据响应状态更新 check_status。
    """
    import httpx
    from datetime import datetime
    from app.services.rule_importer import RuleStore

    store = RuleStore()
    rule = store.get(rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail=f"未找到规则: {rule_id}")

    host = (rule.host or "").strip()
    if not host:
        return {
            "success": False,
            "check_status": "failed",
            "message": "书源未配置 host 地址",
            "latency_ms": 0,
        }

    # 确保 URL 有协议前缀
    if not host.startswith(("http://", "https://")):
        host = "https://" + host

    try:
        validated_host = validate_url(host)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"书源地址不安全: {e}")

    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            follow_redirects=False,
            verify=True,
        ) as client:
            start = datetime.now()
            resp = await client.get(validated_host, headers={"User-Agent": "Mozilla/5.0"})
            elapsed = (datetime.now() - start).total_seconds() * 1000

            if resp.status_code < 400:
                check_status = "ok"
                message = f"响应正常 (HTTP {resp.status_code}, {elapsed:.0f}ms)"
            else:
                check_status = "failed"
                message = f"响应异常 (HTTP {resp.status_code}, {elapsed:.0f}ms)"
    except httpx.TimeoutException:
        check_status = "failed"
        elapsed = 8000
        message = "连接超时 (8s)"
    except httpx.ConnectError as e:
        check_status = "failed"
        elapsed = 0
        message = f"连接失败: {str(e)[:80]}"
    except Exception as e:
        check_status = "failed"
        elapsed = 0
        message = f"检测异常: {str(e)[:80]}"

    # 更新规则的 check_status 和 last_check_time
    rule.check_status = check_status
    rule.last_check_time = datetime.now().isoformat()
    store.update(rule_id, rule)

    return {
        "success": check_status == "ok",
        "check_status": check_status,
        "message": message,
        "latency_ms": round(elapsed),
    }


@router.post("/rules/check-all")
async def check_all_rules():
    """
    批量检测所有规则书源可用性。

    并发检测所有启用的书源，返回每个书源的检测结果。
    """
    import httpx
    import asyncio
    from datetime import datetime
    from app.services.rule_importer import RuleStore

    store = RuleStore()
    rules = store.list_all()
    if not rules:
        return {"success": True, "total": 0, "results": []}

    async def _check_one(rule) -> dict:
        host = (rule.host or "").strip()
        if not host:
            return {"id": rule.id, "name": rule.name, "status": "failed", "message": "未配置 host", "latency_ms": 0}
        if not host.startswith(("http://", "https://")):
            host = "https://" + host
        try:
            validated_host = validate_url(host)
        except ValueError:
            return {"id": rule.id, "name": rule.name, "status": "failed", "message": "地址不安全", "latency_ms": 0}
        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=False, verify=True) as client:
                start = datetime.now()
                resp = await client.get(validated_host, headers={"User-Agent": "Mozilla/5.0"})
                elapsed = (datetime.now() - start).total_seconds() * 1000
                status = "ok" if resp.status_code < 400 else "failed"
                msg = f"HTTP {resp.status_code}" if resp.status_code < 400 else f"HTTP {resp.status_code}"
        except httpx.TimeoutException:
            status, elapsed, msg = "failed", 6000, "超时"
        except httpx.ConnectError:
            status, elapsed, msg = "failed", 0, "连接失败"
        except Exception as e:
            status, elapsed, msg = "failed", 0, str(e)[:60]

        rule.check_status = status
        rule.last_check_time = datetime.now().isoformat()
        store.update(rule.id, rule)
        return {"id": rule.id, "name": rule.name, "status": status, "message": msg, "latency_ms": round(elapsed)}

    # 并发检测（最多 10 个并发）
    sem = asyncio.Semaphore(10)
    async def _bounded_check(rule):
        async with sem:
            return await _check_one(rule)
    results = await asyncio.gather(*[_bounded_check(r) for r in rules], return_exceptions=True)

    ok_count = sum(1 for r in results if isinstance(r, dict) and r.get("status") == "ok")
    fail_count = sum(1 for r in results if isinstance(r, dict) and r.get("status") == "failed")
    return {
        "success": True,
        "total": len(rules),
        "ok": ok_count,
        "failed": fail_count,
        "results": [r for r in results if isinstance(r, dict)],
    }


@router.post("/rules/cleanup-failed", dependencies=[Depends(require_destructive_auth)])
async def cleanup_failed_rules():
    """
    删除所有检测失败的书源。

    先检测所有书源，然后批量删除状态为 failed 的书源。
    """
    from app.services.rule_importer import RuleStore

    store = RuleStore()
    rules = store.list_all()
    if not rules:
        return {"success": True, "deleted": 0, "remaining": 0}

    # 找出已标记为 failed 的书源
    failed_ids = [r.id for r in rules if r.check_status == "failed"]
    if not failed_ids:
        return {"success": True, "deleted": 0, "remaining": len(rules), "message": "没有检测失败的书源"}

    for rule_id in failed_ids:
        store.delete(rule_id)

    return {
        "success": True,
        "deleted": len(failed_ids),
        "remaining": len(rules) - len(failed_ids),
    }


@router.post("/sources/check-url")
async def check_source_url(payload: dict):
    """
    通用书源可用性检测（不依赖规则 ID）。

    接受任意 URL，发送 HTTP GET 请求检测可达性。
    用于内置书源等无 rule_id 的场景。
    """
    import httpx
    from datetime import datetime

    url = (payload.get("url") or "").strip()
    if not url:
        return {
            "success": False,
            "check_status": "failed",
            "message": "未提供检测地址",
            "latency_ms": 0,
        }

    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    
    try:
        url = validate_url(url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"URL 不安全: {e}")

    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            follow_redirects=False,
            verify=True,
        ) as client:
            start = datetime.now()
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
            elapsed = (datetime.now() - start).total_seconds() * 1000

            if resp.status_code < 400:
                check_status = "ok"
                msg = f"响应正常 (HTTP {resp.status_code}, {elapsed:.0f}ms)"
            else:
                check_status = "failed"
                msg = f"响应异常 (HTTP {resp.status_code}, {elapsed:.0f}ms)"
    except httpx.TimeoutException:
        check_status = "failed"
        elapsed = 8000
        msg = "连接超时 (8s)"
    except httpx.ConnectError as e:
        check_status = "failed"
        elapsed = 0
        msg = f"连接失败: {str(e)[:80]}"
    except Exception as e:
        check_status = "failed"
        elapsed = 0
        msg = f"检测异常: {str(e)[:80]}"

    return {
        "success": check_status == "ok",
        "check_status": check_status,
        "message": msg,
        "latency_ms": round(elapsed),
    }


@router.get("/rules/export/json")
async def export_rules_json(
    rule_ids: Optional[str] = Query(None, description="逗号分隔的规则 ID（空则导出全部）"),
):
    """导出规则为 JSON 格式"""
    try:
        from app.services.rule_importer import export_rules_as_json
        ids = rule_ids.split(",") if rule_ids else None
        return export_rules_as_json(ids)
    except Exception as e:
        logger.error(f"[Downloader API] 导出规则失败: {e}")
        raise HTTPException(status_code=500, detail=f"导出失败: {e}")


@router.post("/rules/search")
async def search_with_rules(payload: RuleSearchRequest):
    """使用规则书源搜索小说（已停用）"""
    return {"success": False, "total": 0, "results": [], "message": "规则书源功能已停用"}


@router.post("/rules/detect")
async def detect_rule_for_url(payload: RuleDownloadRequest):
    """检测 URL 是否匹配已导入的规则书源（已停用）"""
    return {"success": True, "matched": False, "message": "规则书源功能已停用"}


@router.post("/rules/download")
async def download_with_rule(payload: RuleDownloadRequest):
    """使用规则书源下载小说（已停用）"""
    raise HTTPException(status_code=410, detail="规则书源下载通道已停用，请使用 TXT 站点下载")


# ═══════════════════════════════════════════════════════════════════════════
# 番茄小说作家平台同步 API
# ═══════════════════════════════════════════════════════════════════════════

@router.get("/author-platform/user-info")
async def get_author_user_info():
    """获取作家平台用户信息（笔名、头像、等级等）"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_user_info()
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取用户信息失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取用户信息失败: {e}")


@router.get("/author-platform/works")
async def get_author_works():
    """获取作家平台作品列表"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_works_list()
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取作品列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取作品列表失败: {e}")


@router.get("/author-platform/dashboard")
async def get_author_dashboard(work_id: Optional[str] = Query(None, description="作品ID（可选，不传则获取全部）")):
    """获取作家平台数据看板"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_dashboard(work_id)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取数据看板失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取数据看板失败: {e}")


@router.get("/author-platform/book-stats")
async def get_book_stats(book_id: str = Query(..., description="作品ID")):
    """获取单本书的数据统计"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_book_stats(book_id)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取书籍统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取书籍统计失败: {e}")


@router.get("/author-platform/income")
async def get_author_income(book_id: Optional[str] = Query(None, description="作品ID（可选）")):
    """获取收益数据"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_income(book_id)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取收益数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取收益数据失败: {e}")


@router.get("/author-platform/comments")
async def get_author_comments(
    book_id: str = Query(..., description="作品ID"),
    page: int = Query(0, description="页码"),
    page_size: int = Query(20, description="每页数量"),
):
    """获取评论列表"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_comments(book_id, page, page_size)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取评论失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取评论失败: {e}")


@router.get("/author-platform/book-comment-counts")
async def get_book_comment_counts():
    """获取所有作品的评论数量"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_book_comment_counts()
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取评论数量失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取评论数量失败: {e}")


@router.get("/author-platform/fans")
async def get_author_fans(
    book_id: str = Query(..., description="作品ID"),
    page: int = Query(0, description="页码"),
    page_size: int = Query(20, description="每页数量"),
):
    """获取粉丝列表"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_fans(book_id, page, page_size)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取粉丝列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取粉丝列表失败: {e}")


@router.get("/author-platform/praise")
async def get_author_praise(
    book_id: str = Query(..., description="作品ID"),
    page: int = Query(0, description="页码"),
    page_size: int = Query(20, description="每页数量"),
):
    """获取打赏列表"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_praise(book_id, page, page_size)
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取打赏列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取打赏列表失败: {e}")


@router.get("/author-platform/message-count")
async def get_message_count():
    """获取消息数量统计"""
    from app.services.author_platform_service import author_platform_service
    try:
        result = await author_platform_service.fetch_message_count()
        return result
    except Exception as e:
        logger.error(f"[AuthorPlatform] 获取消息数量失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取消息数量失败: {e}")


@router.post("/author-platform/clear-cache")
async def clear_author_cache():
    """清除作家平台缓存"""
    from app.services.author_platform_service import author_platform_service
    try:
        author_platform_service.clear_cache()
        return {"success": True, "message": "缓存已清除"}
    except Exception as e:
        logger.error(f"[AuthorPlatform] 清除缓存失败: {e}")
        raise HTTPException(status_code=500, detail=f"清除缓存失败: {e}")


@router.get("/download/exported-txt-list")
async def list_exported_txt_files(auth: None = Depends(require_auth)):
    """
    列出本地 TXT（书库已按书归档到 novels/<书名>/），供书库页标注「书名 TXT」。
    data.files: [{name（不含扩展名，用于与书名匹配）, file（相对 novels/ 的路径）,
                 size_kb, kind（merged=合并版 / segment=站点分包）}]
    """
    try:
        files = []

        def _add(dir_path: str, fn: str, rel: str):
            if not fn.lower().endswith(".txt"):
                return
            try:
                size_kb = int(os.path.getsize(os.path.join(dir_path, fn)) / 1024)
            except OSError:
                size_kb = 0
            files.append({
                "name": fn[:-4],
                "file": rel,
                "size_kb": size_kb,
                "kind": "segment" if re.search(r"\(\d+-\d+章\)\.txt$", fn) else "merged",
            })

        from app.services.novel_downloader import configured_download_dir

        _roots = []
        for _r in (configured_download_dir(), NOVELS_EXPORT_DIR):
            _rn = os.path.normpath(_r)
            if _rn not in _roots and os.path.isdir(_rn):
                _roots.append(_rn)
        _seen_rel = set()
        for _root in _roots:
            for d in sorted(os.listdir(_root)):
                sub = os.path.join(_root, d)
                if os.path.isdir(sub):
                    for fn in sorted(os.listdir(sub)):
                        if f"{d}/{fn}" in _seen_rel:
                            continue
                        _seen_rel.add(f"{d}/{fn}")
                        _add(sub, fn, f"{d}/{fn}")
                elif os.path.isfile(sub) and d not in _seen_rel:
                    _seen_rel.add(d)
                    _add(_root, d, d)
        files.sort(key=lambda f: (f["file"]))
        return {"code": 0, "message": "success", "data": {"files": files}}
    except Exception as e:
        logger.error(f"[Downloader] 列出导出 TXT 失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/library/cleanup-failed", dependencies=[Depends(require_destructive_auth)])
async def cleanup_failed_novels(auth: None = Depends(require_auth)):
    """
    V26.8: 一键清理全部失败下载记录（批量单请求 ≤3 秒）。
    同步删除：DB 书目+章节正文 + novels 目录残留文件。
    """
    db = get_novel_database()
    novels = await db.list_novels()
    failed = [n for n in novels if (n.get("status") or "") == "failed"]
    removed = 0
    removed_files: list = []
    for n in failed:
        try:
            await db.delete_novel(n["id"])
            removed += 1
        except Exception as _e:
            logger.warning(f"[cleanup-failed] 删除 {n.get('id')} 失败: {_e}")
        _title = (n.get("title") or "").strip()
        if _title:
            removed_files.extend(_remove_book_txt_files(_title))
    logger.info(f"[cleanup-failed] 清理失败记录 {removed} 条，本地文件 {len(removed_files)} 个")
    return {"code": 0, "message": "success", "data": {"removed": removed, "files": removed_files}}


# ── V26.8.3: TXT 站点书源管理（速读谷等，与规则书源同列表可管理）──

class TxtSiteRequest(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1, max_length=40)
    base_url: str = Field(..., min_length=8, max_length=500)
    enabled: bool = True
    mode: str = "shudugu"          # shudugu=同构站点 | direct_txt=直接 TXT 链接
    txt_url: str = ""              # direct_txt 时的 .txt 直链


class TxtSiteCheckRequest(BaseModel):
    base_url: str


@router.post("/txt-sites")
async def create_txt_site(payload: TxtSiteRequest, auth: None = Depends(require_auth)):
    """新增 TXT 站点（同构站点；失效后可替换 base_url 或新增）。"""
    from urllib.parse import urlparse
    from app.services.txt_site_source import load_sites, save_sites

    parsed = urlparse(payload.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="base_url 必须是 http(s) 地址")
    sites = load_sites()
    site_id = (payload.id or parsed.hostname.replace(".", "_")).strip()
    if any(s.get("id") == site_id for s in sites):
        raise HTTPException(status_code=409, detail=f"站点已存在: {site_id}")
    site = {
        "id": site_id,
        "name": payload.name.strip(),
        "base_url": payload.base_url.rstrip("/"),
        "enabled": bool(payload.enabled),
        "mode": payload.mode if payload.mode in ("shudugu", "direct_txt") else "shudugu",
        "txt_url": payload.txt_url.strip(),
    }
    sites.append(site)
    save_sites(sites)
    return {"code": 0, "message": "success", "data": site}


@router.put("/txt-sites/{site_id}")
async def update_txt_site(site_id: str, payload: TxtSiteRequest, auth: None = Depends(require_auth)):
    """替换 TXT 站点地址/名称（站点改域名后不用删了重建）。"""
    from urllib.parse import urlparse
    from app.services.txt_site_source import load_sites, save_sites

    parsed = urlparse(payload.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="base_url 必须是 http(s) 地址")
    sites = load_sites()
    for s in sites:
        if s.get("id") == site_id:
            s["name"] = payload.name.strip()
            s["base_url"] = payload.base_url.rstrip("/")
            s["enabled"] = bool(payload.enabled)
            s["mode"] = payload.mode if payload.mode in ("shudugu", "direct_txt") else "shudugu"
            s["txt_url"] = payload.txt_url.strip()
            save_sites(sites)
            return {"code": 0, "message": "success", "data": s}
    raise HTTPException(status_code=404, detail="站点不存在")


@router.post("/txt-sites/check")
async def check_txt_site(payload: TxtSiteCheckRequest, auth: None = Depends(require_auth)):
    """检测 TXT 站点首页是否可访问（不验证具体书是否收录）。"""
    import time
    import httpx
    from urllib.parse import urlparse

    parsed = urlparse(payload.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="base_url 必须是 http(s) 地址")
    started = time.time()
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            resp = await client.get(payload.base_url, headers={"User-Agent": "Mozilla/5.0"})
        return {
            "code": 0,
            "message": "success",
            "data": {
                "ok": resp.status_code < 400,
                "status_code": resp.status_code,
                "latency_ms": int((time.time() - started) * 1000),
            },
        }
    except Exception as exc:
        return {
            "code": 0,
            "message": "success",
            "data": {"ok": False, "status_code": 0, "latency_ms": int((time.time() - started) * 1000), "error": str(exc)[:200]},
        }


@router.get("/txt-sites")
async def list_txt_sites(auth: None = Depends(require_auth)):
    """列出全部 TXT 站点书源（拆书正文下载用）。"""
    from app.services.txt_site_source import load_sites
    return {"code": 0, "message": "success", "data": load_sites()}


@router.put("/txt-sites/{site_id}/toggle")
async def toggle_txt_site(site_id: str, payload: dict, auth: None = Depends(require_auth)):
    """启用/停用 TXT 站点书源。"""
    from app.services.txt_site_source import load_sites, save_sites
    enabled = bool(payload.get("enabled"))
    sites = load_sites()
    hit = False
    for s in sites:
        if s.get("id") == site_id:
            s["enabled"] = enabled
            hit = True
            break
    if not hit:
        raise HTTPException(status_code=404, detail="站点不存在")
    save_sites(sites)
    return {"code": 0, "message": "success"}


@router.delete("/txt-sites/{site_id}")
async def delete_txt_site(site_id: str, auth: None = Depends(require_auth)):
    """删除 TXT 站点书源。"""
    from app.services.txt_site_source import load_sites, save_sites
    sites = load_sites()
    kept = [s for s in sites if s.get("id") != site_id]
    if len(kept) == len(sites):
        raise HTTPException(status_code=404, detail="站点不存在")
    save_sites(kept)
    return {"code": 0, "message": "success"}


# ──────────────────────────────────────────────────────────────────────────────
# V27.0: 番茄官方协议扩展端点（全量元数据 / EPUB 导出 / 段评抓取 / 目录偏好）
# ──────────────────────────────────────────────────────────────────────────────

from app.services.download_settings_store import (
    DownloadExportSettingsUpdate,
    get_download_settings,
    reset_download_settings,
    update_download_settings,
)

class ExportEpubPayload(BaseModel):
    include_comments: Optional[bool] = None
    custom_dir: Optional[str] = None
    custom_filename: Optional[str] = None

class DownloadDirPayload(BaseModel):
    download_dir: str

def _get_configured_download_dir() -> str:
    return get_download_settings().download_dir

def _save_configured_download_dir(directory: str):
    update_download_settings({"download_dir": directory})


@router.get("/preferences/download-dir")
async def get_download_dir_preference():
    """获取当前配置的下载保存目录。"""
    return {"download_dir": _get_configured_download_dir()}


@router.post("/preferences/download-dir")
async def set_download_dir_preference(payload: DownloadDirPayload):
    """更新当前配置的下载保存目录。"""
    _save_configured_download_dir(payload.download_dir)
    return {"download_dir": payload.download_dir, "success": True}


@router.get("/preferences/settings")
async def get_download_export_settings():
    """获取完整的下载与导出全局设置（段评导出 / EPUB 排版 / 封面 / 重试与通知）。"""
    return get_download_settings().model_dump()


@router.put("/preferences/settings")
async def update_download_export_settings(payload: DownloadExportSettingsUpdate):
    """更新下载与导出全局设置（支持局部字段热保存）。"""
    updated = update_download_settings(payload.model_dump(exclude_none=True))
    return {"success": True, "settings": updated.model_dump()}


@router.post("/preferences/settings/reset", dependencies=[Depends(require_destructive_auth)])
async def reset_download_export_settings():
    """恢复全部下载与导出全局设置为默认值。"""
    defaults = reset_download_settings()
    return {"success": True, "settings": defaults.model_dump()}


class SaveExportTextPayload(BaseModel):
    filename: str
    content: str
    target_dir: Optional[str] = None


@router.post("/preferences/save-export-file")
async def save_export_text_file(payload: SaveExportTextPayload):
    """将对话记录等纯文本导出文件直接保存到配置的默认导出目录（默认位于软件根目录 exports）。"""
    safe_name = os.path.basename((payload.filename or "").strip())
    if not safe_name or safe_name in (".", ".."):
        raise HTTPException(status_code=400, detail="导出文件名无效")
    # 清理 Windows 不合法文件名字符
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", safe_name)
    settings = get_download_settings()
    target_dir = (payload.target_dir or "").strip() or settings.export_dir
    os.makedirs(target_dir, exist_ok=True)
    target_path = os.path.join(target_dir, safe_name)
    try:
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(payload.content or "")
    except OSError as exc:
        logger.warning(f"[Downloader] 写入导出文件失败 path={target_path}: {exc}")
        raise HTTPException(status_code=500, detail="写入导出文件失败，请检查导出目录权限")
    try:
        _record_export_task(safe_name, target_path, os.path.getsize(target_path))
    except OSError:
        pass
    return {"success": True, "file_path": target_path, "filename": safe_name}


@router.get("/library/novel/{novel_id}/detail-extended")
async def get_novel_detail_extended(novel_id: str):
    """获取小说全量详情（含原书名、备选封面、在读人数、评分与标签），支持多平台。"""
    from app.services.fanqie_app_client import fanqie_app_client
    from app.services.multi_platform_reader import is_external_platform, get_platform_book_detail

    db = get_novel_database()
    novel = await db.get_novel(novel_id)
    if novel is None:
        novel = await db.get_novel_by_source_book_id(novel_id)
    source_book_id = novel.get("source_book_id") if novel else novel_id
    if is_external_platform(source_book_id):
        detail = await get_platform_book_detail(source_book_id)
    else:
        detail = await fanqie_app_client.get_book_detail_extended(source_book_id)

    # 合并本地已下载信息
    if novel:
        detail["local_novel_id"] = novel["id"]
        detail["download_status"] = novel.get("status", "unknown")
        detail["downloaded_chapters"] = novel.get("downloaded_chapters", 0)
        detail["total_chapters"] = novel.get("total_chapters", detail.get("chapter_count", 0))

    return detail


@router.get("/library/novel/{novel_id}/chapter/{item_id}/comments/summary")
async def get_chapter_comments_summary(novel_id: str, item_id: str):
    """获取某章节各段落的段评数量映射。"""
    from app.services.fanqie_app_client import fanqie_app_client
    clean_book_id = str(novel_id).replace("fanqie_", "")
    counts = await fanqie_app_client.get_chapter_paragraph_comment_counts(item_id, book_id=clean_book_id)
    return {"item_id": item_id, "paragraph_counts": counts}


@router.get("/library/novel/{novel_id}/chapter/{item_id}/comments/paragraph/{para_idx}")
async def get_paragraph_comments_detail(novel_id: str, item_id: str, para_idx: int, offset: int = 0, count: int = 20):
    """获取指定段落的读者段评列表。"""
    from app.services.fanqie_app_client import fanqie_app_client
    clean_book_id = str(novel_id).replace("fanqie_", "")
    comments = await fanqie_app_client.get_paragraph_comments(
        item_id, para_idx, offset=offset, count=count, book_id=clean_book_id
    )
    return {"item_id": item_id, "para_index": para_idx, "comments": comments}


@router.post("/library/novel/{novel_id}/export-epub")
async def export_novel_epub_endpoint(novel_id: str, payload: Optional[ExportEpubPayload] = None):
    """生成并导出标准 EPUB 电子书（支持段评注脚）。"""
    from app.services.epub_exporter import epub_exporter
    from app.services.fanqie_app_client import fanqie_app_client

    db = get_novel_database()
    novel = await db.get_novel(novel_id)
    title = novel.get("title", "未命名小说") if novel else "未命名小说"
    author = novel.get("author", "佚名") if novel else "佚名"
    description = novel.get("description", "") if novel else ""
    cover_url = novel.get("cover_url", "") if novel else ""
    source_book_id = novel.get("source_book_id", "") if novel else novel_id

    # 获取全量已下载章节
    chapters_db = []
    if novel:
        chapters_db = await db.get_chapters_by_novel(novel_id)

    if not chapters_db:
        # 如果本地 DB 还没下载，但离线库有，尝试从离线库载入
        manifest = fanqie_app_client.get_offline_book_manifest(source_book_id)
        if manifest and manifest.get("directory", {}).get("chapters"):
            book_meta = manifest.get("directory", {}).get("book", {})
            title = book_meta.get("title") or title
            author = book_meta.get("author") or author
            description = book_meta.get("description") or description
            cover_url = book_meta.get("cover_url") or cover_url

            offline_chaps = manifest["directory"]["chapters"]
            for ch in offline_chaps:
                c_content = fanqie_app_client.get_offline_chapter_content(source_book_id, ch["item_id"]) or ""
                chapters_db.append({
                    "chapter_number": ch.get("index", 0) + 1,
                    "title": ch.get("title", ""),
                    "content": c_content,
                    "item_id": ch.get("item_id", ""),
                })

    if not chapters_db:
        raise HTTPException(status_code=400, detail="该小说尚无可用章节，无法导出 EPUB")

    # 确定保存目录与文件名
    save_dir = (payload and payload.custom_dir) or _get_configured_download_dir()
    os.makedirs(save_dir, exist_ok=True)

    safe_title = re.sub(r'[\\/:*?"<>|]', '_', title)
    safe_author = re.sub(r'[\\/:*?"<>|]', '_', author)
    filename = (payload and payload.custom_filename) or f"{safe_title} - {safe_author}.epub"
    if not filename.endswith(".epub"):
        filename += ".epub"
    output_path = os.path.join(save_dir, filename)

    dl_settings = get_download_settings()
    include_comments = (
        bool(payload.include_comments)
        if (payload is not None and payload.include_comments is not None)
        else dl_settings.export_include_comments
    )

    # 段评/书评真抓取喂入（此前端点从不抓，开关开了也不产出）；
    # 无数据/失败明示进 EPUB 与返回 stats，不假装附带。
    comment_stats = None
    if include_comments:
        from app.services.comment_export import fetch_paragraph_comments_for_chapters

        comment_stats = await fetch_paragraph_comments_for_chapters(
            chapters_db, source_book_id, settings=dl_settings.model_dump()
        )
    book_reviews = None
    book_reviews_note = ""
    if dl_settings.epub_include_book_reviews:
        from app.services.comment_export import fetch_book_reviews

        book_reviews, book_reviews_note = await fetch_book_reviews(source_book_id)

    ok = epub_exporter.export_novel_epub(
        output_path=output_path,
        title=title,
        author=author,
        chapters=chapters_db,
        description=description,
        cover_url=cover_url,
        include_comments=include_comments,
        settings=dl_settings.model_dump(),
        book_reviews=book_reviews,
        book_reviews_note=book_reviews_note,
    )

    if not ok:
        raise HTTPException(status_code=500, detail="EPUB 电子书生成失败")

    file_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
    # 完整性如实回报：残本导出不许冒充全本
    _total = int((novel or {}).get("total_chapters") or 0)
    _empty = sum(1 for c in chapters_db if not str(c.get("content") or "").strip())
    _missing = max(0, _total - len(chapters_db)) if _total else 0
    result = {
        "success": True,
        "file_path": output_path,
        "file_name": filename,
        "file_size": file_size,
        "chapter_count": len(chapters_db),
        "total_chapters": _total or None,
        "missing_chapters": _missing,
        "empty_chapters": _empty,
        "complete": _missing == 0 and _empty == 0,
        "include_comments": include_comments,
    }
    if comment_stats is not None:
        result["comment_stats"] = comment_stats
    if dl_settings.epub_include_book_reviews:
        result["book_reviews_count"] = len(book_reviews or [])
        if book_reviews_note:
            result["book_reviews_note"] = book_reviews_note
    _record_export_task(title, output_path, file_size, len(chapters_db))
    return result


class OpenFolderPayload(BaseModel):
    folder_path: Optional[str] = None


@router.post("/preferences/open-folder")
async def open_folder_endpoint(payload: Optional[OpenFolderPayload] = None, auth: None = Depends(require_auth)):
    """在操作系统资源管理器中打开指定目录（默认下载目录）"""
    target_dir = (payload and payload.folder_path) or _get_configured_download_dir()
    if os.path.isfile(target_dir):
        raise HTTPException(status_code=400, detail="目标是文件而不是文件夹，已拒绝打开")
    if not os.path.exists(target_dir):
        # 只允许自动创建下载目录本身，任意路径不存在就明示，不替调用方建目录
        if os.path.normpath(target_dir) != os.path.normpath(_get_configured_download_dir()):
            raise HTTPException(status_code=404, detail=f"目录不存在: {target_dir}")
        try:
            os.makedirs(target_dir, exist_ok=True)
        except Exception as e:
            logger.error(f"[Downloader] 创建目录失败: {e}")
            raise HTTPException(status_code=400, detail=f"目录不存在且创建失败: {e}")
    try:
        import subprocess
        if os.name == 'nt':
            os.startfile(target_dir)
        else:
            subprocess.Popen(['xdg-open', target_dir])
        return {"success": True, "folder_path": target_dir}
    except Exception as e:
        logger.error(f"[Downloader] 打开文件夹失败: {e}")
        raise HTTPException(status_code=500, detail=f"打开文件夹失败: {e}")


class ImportBookshelfPayload(BaseModel):
    title: Optional[str] = None
    author: Optional[str] = None
    description: Optional[str] = None
    cover_url: Optional[str] = None


@router.post("/library/novel/{novel_id}/import-to-bookshelf")
async def import_novel_to_bookshelf(novel_id: str, payload: Optional[ImportBookshelfPayload] = None, auth: None = Depends(require_auth)):
    """
    将下载/离线的小说完整导入至软件本地正式工作台书架中。
    自动在主库创建作品记录并批量写入所有已解析章节，可直接用于 AI 拆书、分析与写作改写。
    """
    from datetime import datetime
    from app.core.database import get_standalone_db
    from app.services.fanqie_app_client import fanqie_app_client

    clean_id = str(novel_id).replace("fanqie_", "")
    db_store = get_novel_database()

    # 1. 解析小说元数据
    novel_meta = await db_store.get_novel(novel_id)
    title = (payload and payload.title) or (novel_meta and novel_meta.get("title")) or ""
    author = (payload and payload.author) or (novel_meta and novel_meta.get("author")) or ""
    description = (payload and payload.description) or (novel_meta and novel_meta.get("description")) or ""
    cover_url = (payload and payload.cover_url) or (novel_meta and novel_meta.get("cover_url")) or ""

    # 若 DB 缺失元数据，尝试从离线 manifest 或在线获取
    if not title:
        manifest = fanqie_app_client.get_offline_book_manifest(clean_id)
        if manifest and manifest.get("directory", {}).get("book"):
            b = manifest["directory"]["book"]
            title = b.get("title") or ""
            author = b.get("author") or author
            description = b.get("description") or description
            cover_url = b.get("cover_url") or cover_url

    if not title:
        ext = await fanqie_app_client.get_book_detail_extended(clean_id)
        if ext and ext.get("title"):
            title = ext["title"]
            author = author or ext.get("author", "")
            description = description or ext.get("description", "")
            cover_url = cover_url or ext.get("cover_url", "")

    if not title:
        title = f"番茄小说_{clean_id}"

    # 2. 收集所有可用章节
    chapters_to_import: list[dict] = []
    if novel_meta:
        chapters_db = await db_store.get_chapters_by_novel(novel_id)
        if chapters_db:
            chapters_to_import = [
                {
                    "chapter_number": ch.get("chapter_number", 1),
                    "title": ch.get("title", f"第{ch.get('chapter_number', 1)}章"),
                    "content": ch.get("content", ""),
                }
                for ch in chapters_db
            ]

    if not chapters_to_import:
        manifest = fanqie_app_client.get_offline_book_manifest(clean_id)
        if manifest and manifest.get("directory", {}).get("chapters"):
            for ch in manifest["directory"]["chapters"]:
                c_content = fanqie_app_client.get_offline_chapter_content(clean_id, ch["item_id"]) or ""
                paras = fanqie_app_client.parse_chapter_paragraphs(c_content)
                text = "\n\n".join(p["text"] for p in paras) if paras else c_content
                chapters_to_import.append({
                    "chapter_number": ch.get("index", 0) + 1,
                    "title": ch.get("title", f"第{ch.get('index', 0) + 1}章"),
                    "content": text,
                })

    if not chapters_to_import:
        raise HTTPException(
            status_code=400,
            detail="该作品尚无已下载章节，无法导入书架，请先下载章节后再导入"
        )

    # 3. 写入主库
    genre_val = (novel_meta and (novel_meta.get("category") or novel_meta.get("genre"))) or "都市"
    tags_raw = (novel_meta and novel_meta.get("tags")) or "[]"
    if isinstance(tags_raw, list):
        import json as _json
        tags_val = _json.dumps(tags_raw, ensure_ascii=False)
    else:
        tags_val = str(tags_raw or "[]")

    main_db = await get_standalone_db()
    try:
        now = datetime.now().isoformat()
        target_novel_id = f"fanqie_{clean_id}"

        # 检查是否已存在同名或同 ID 作品
        async with main_db.execute("SELECT id FROM novels WHERE id = ? OR (title = ? AND author = ?)", (target_novel_id, title, author)) as cursor:
            row = await cursor.fetchone()
            if row:
                target_novel_id = row[0]
            else:
                await main_db.execute(
                    """
                    INSERT INTO novels (id, title, description, genre, tags, status, word_count, author, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?)
                    """,
                    (target_novel_id, title, description, genre_val, tags_val, author, now, now)
                )

        # 检查已有章节
        existing_numbers = set()
        async with main_db.execute("SELECT chapter_number FROM chapters WHERE novel_id = ?", (target_novel_id,)) as cursor:
            c_rows = await cursor.fetchall()
            for r in c_rows:
                existing_numbers.add(r[0])

        batch_to_insert = []
        new_chapters_count = 0
        for ch in chapters_to_import:
            c_num = ch["chapter_number"]
            c_title = ch["title"]
            c_text = ch["content"]
            w_count = len(c_text)

            if c_num not in existing_numbers:
                c_id = f"{target_novel_id}_ch_{c_num}"
                batch_to_insert.append((c_id, target_novel_id, c_title, c_text, c_num, w_count, now, now))
                existing_numbers.add(c_num)
                new_chapters_count += 1

        if batch_to_insert:
            await main_db.executemany(
                """
                INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)
                """,
                batch_to_insert
            )

        # 更新小说总字数
        await main_db.execute(
            "UPDATE novels SET word_count = (SELECT COALESCE(SUM(word_count), 0) FROM chapters WHERE novel_id = ?), updated_at = ? WHERE id = ?",
            (target_novel_id, now, target_novel_id)
        )
        await main_db.commit()

        logger.info(f"[Downloader] 成功导入小说至书架: novel_id={target_novel_id}, 导入新章节={new_chapters_count}, 累计章节={len(existing_numbers)}")

        return {
            "success": True,
            "novel_id": target_novel_id,
            "title": title,
            "author": author,
            "new_imported": new_chapters_count,
            "total_chapters": len(existing_numbers),
            "message": f"成功将《{title}》导入书架（共 {len(existing_numbers)} 章节）"
        }
    except Exception as e:
        logger.error(f"[Downloader] 导入书架失败: {e}")
        await main_db.rollback()
        raise HTTPException(status_code=500, detail=f"导入书架失败: {str(e)}")
    finally:
        await main_db.close()


@router.get("/library/offline-books")
async def list_offline_books_endpoint(auth: None = Depends(require_auth)):
    """扫描宿主机中所有由 Fanqie Downloader 离线保存的完整小说"""
    from app.services.fanqie_app_client import fanqie_app_client
    books = fanqie_app_client.list_all_offline_books()
    return {"total": len(books), "books": books}


class BatchImportOfflinePayload(BaseModel):
    book_ids: List[str] = Field(..., description="要批量导入书架的离线书籍 ID 列表")


@router.post("/library/offline-books/batch-import")
async def batch_import_offline_books(payload: BatchImportOfflinePayload, auth: None = Depends(require_auth)):
    """批量将多个离线小说导入工作台主书架中"""
    results = []
    errors = []
    for bid in payload.book_ids:
        try:
            res = await import_novel_to_bookshelf(bid)
            results.append(res)
        except Exception as e:
            logger.warning(f"[Downloader] 批量导入书籍 {bid} 失败: {e}")
            errors.append({"book_id": bid, "error": str(e)})

    return {
        "success": len(errors) == 0,
        "imported_count": len(results),
        "failed_count": len(errors),
        "results": results,
        "errors": errors,
    }



