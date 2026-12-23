"""
榜单数据 API - 提供各小说平台的实时榜单数据
"""

from typing import List, Optional, Dict
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks

from app.middleware.auth import require_destructive_auth
from fastapi.responses import Response
import httpx
import json
import os
import asyncio
import sqlite3
import time
import aiosqlite
import logging
from pathlib import Path
from pydantic import BaseModel, Field

from app.services.crawler_simple import crawler_manager, FanqieCrawler
from app.services.ranking_service import (
    RankingService,
    PROBE_INTERVAL_MINUTES,
    build_freshness,
    build_sync_status,
    last_sync_summary,
    FRESH_WINDOW_SECONDS,
    EXPIRE_WINDOW_SECONDS,
    STALE_NO_SNAPSHOT,
    STALE_STALE_SNAPSHOT,
    STALE_FETCH_FAILED,
)
from app.services.ranking_scheduler import ranking_scheduler, get_platform_total_categories
from app.services.ranking_sources.heat_labels import heat_label_of
from app.models.ranking import (
    RankingSyncStatus, SyncConfigResponse, SyncFrequencyOption, SYNC_FREQUENCY_OPTIONS,
    split_sub_category_and_last_chapter,
)
from app.core.paths import DATABASE_PATH, is_test_environment

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ranking", tags=["榜单数据"])
_CREATION_TREND_SYNC_AT: dict = {}  # 风向标过期自动同步冷却（key->epoch）

# 全平台榜单汇总会经过多个平台数据通道。短 TTL 缓存防止页面切换/多组件同时挂载时
# 重复串行抓取；测试环境不缓存，避免测试互相污染。
_all_rankings_cache: dict | None = None
_all_rankings_cache_time: float = 0.0
_ALL_RANKINGS_CACHE_TTL = 20.0


# ============ PUA 输出层解密（防御性解密，确保输出无乱码） ============

_pua_mapping_cache: Optional[Dict[str, str]] = None
_pua_mapping_cache_time: float = 0  # 上次加载时间
_PUA_CACHE_TTL = 60  # 缓存有效期（秒），每60秒检查文件是否有更新


def _get_pua_mapping() -> Dict[str, str]:
    """PUA 映射唯一真源（app.services.pua_mapping）：合并全部副本+锁定表。

    旧实现只读仓库根动态表、不叠加锁定表，且与爬虫/字形引擎/下载器
    各读各的副本——backend 旧副本 U+E4C5=夫 错解入库后，输出层无从纠正。
    """
    from app.services.pua_mapping import get_pua_mapping_cached

    return get_pua_mapping_cached()


# 已验证的硬编码映射锚定（详情页明文逐本比对确认，2026-08-17）
# 即使 JSON 映射表被误改/缺失，输出层也优先采用这些经过验证的值
_VERIFIED_PUA_MAP = {
    '\ue40d': 'F',  # 双F级废柴
    '\ue492': 'x',  # 配对分隔符
    '\ue493': 'A',  # 超A输出狂魔
    '\ue497': 'X',  # 配对分隔符
    '\ue540': 'B',  # 大佬B竟派
    '\ue543': 'e',  # 上辈子幸运e
}

_PUA_START, _PUA_END = 0xE000, 0xF8FF

def _has_pua_char(s: str) -> bool:
    """检测字符串是否包含 PUA 字符"""
    return any(_PUA_START <= ord(c) <= _PUA_END for c in (s or ''))


def _decrypt_pua_text(text: str) -> str:
    """输出层防御性解密+纠偏，统一转调共享真源 clean_ranking_text。

    即使存量已是正常汉字（如「让我夫考试」），clean_ranking_text 内的
    reconcile 语境规则也会纠正；正常词（夫妇/大夫/功夫）不误伤。
    """
    if not text:
        return text
    from app.services.pua_mapping import clean_ranking_text

    return clean_ranking_text(text)


def _clear_pua_cache():
    """清除 PUA 映射缓存（映射表更新后调用，立即触发重新加载）"""
    global _pua_mapping_cache, _pua_mapping_cache_time
    _pua_mapping_cache = None
    _pua_mapping_cache_time = 0
    try:
        from app.services.pua_mapping import _clear_cache

        _clear_cache()
    except Exception as exc:
        logger.debug("[Ranking] 清除共享映射缓存忽略: %s", exc)


class BookResponse(BaseModel):
    """书籍响应模型"""
    id: str
    bookId: Optional[str] = None  # 平台真实书籍ID（番茄19位），前端下载/跳转用
    rank: int
    name: str
    author: str
    category: str
    subCategory: Optional[str] = None
    # T-100：最后章节原本被塞进 subCategory（字段名叫"子分类"，内容是章名）
    lastChapter: Optional[str] = None
    words: int
    status: str
    platform: str
    heat: int
    # heat 的单位（在读 / 月票 / 积分 / 热度…）。六个平台口径不同，取不到就是空串，
    # 前端据此显示，不许自己按平台名猜一个（T-100 起就禁止把积分当在读）。
    heatLabel: Optional[str] = None
    heatTrend: str
    # V22.10: 榜单涨跌**幅度**（接口 rankPosDiff）。heatTrend 只有方向。
    rankPosDiff: int = 0
    # T-100：平台排名接口没有"周点击"这个数。这里恒为 None（未知），
    # 不再把库里的 weekly_clicks 列当周点击对外声称
    weeklyClicks: Optional[int] = None
    collectionCount: int
    rating: float
    tags: List[str]
    description: Optional[str] = None
    coverUrl: Optional[str] = None
    historyRanks: Optional[List[int]] = None
    momentumScore: Optional[int] = 0
    momentumLabel: Optional[str] = None


class RankingResponse(BaseModel):
    """榜单响应模型"""
    platform: str
    rankType: str
    books: List[BookResponse]
    total: int
    # 数据新鲜度必须由后端说。前端 fetchRankingData 过去把 lastSyncTime 写成
    # "发请求的那一刻"，于是三天前的过期库存在界面上显示"刚刚同步完成"
    # （2026-10-02 端到端审计）。dataAsOf=None 表示后端也说不清，前端就不许
    # 显示"多久之前同步"，而不是拿当前时间凑一个。
    isFresh: bool = False
    dataAsOf: Optional[str] = None
    # ===== T-203 新鲜度契约（每个榜单响应都必须带） =====
    # snapshot_at = 这批数据真正被采到的时间；stale/stale_reason 由后端判定。
    # 前端不许自己按"缓存多久"猜新鲜——它只负责把 stale=true 的数据拦下来。
    fetched_at: Optional[str] = None
    snapshot_at: Optional[str] = None
    source: str = "unknown"
    stale: bool = True
    stale_reason: Optional[str] = None
    age_seconds: Optional[int] = None
    # T-225：调度器同步状态读不到时带出原因；为 None 表示这次确实读到了
    state_error: Optional[str] = None
    # 面向用户的可读提示（例如需要登录红果短剧创作者中心）
    errorHint: Optional[str] = None


class PlatformInfo(BaseModel):
    """平台信息"""
    id: str
    name: str
    rankTypes: List[str]


class CategoryInfo(BaseModel):
    """分类信息"""
    name: str
    catId: int


class FanqieCategoriesResponse(BaseModel):
    """番茄小说分类响应"""
    gender: str
    categories: List[CategoryInfo]
    total: int


class SyncResponse(BaseModel):
    """同步响应"""
    success: bool
    message: str
    total: int


# T-107：只有番茄是真采集（真请求 + 真解析）。起点/晋江/飞卢/七猫原来那份"榜单"
# 是源码里写死的书单，已整块下线——平台清单里不再出现它们，/rankings/{platform}
# 也走不进那条通道（404 而不是编一份书单）。
PLATFORMS = {
    "fanqie": {"name": "番茄小说", "rankTypes": ["阅读榜", "新书榜", "完本榜", "短故事"]},
    "qidian": {"name": "起点中文网", "rankTypes": ["月票榜", "畅销榜", "阅读指数榜", "推荐榜", "书友榜", "新书榜", "签约新作榜", "新人榜"]},
    "faloo": {"name": "飞卢小说", "rankTypes": ["月票榜", "新书PK榜", "点击榜", "打赏榜", "鲜花榜", "收藏榜", "催更榜", "完本榜"]},
    "feilu": {"name": "飞卢小说", "rankTypes": ["月票榜", "新书PK榜", "点击榜", "打赏榜", "鲜花榜", "收藏榜", "催更榜", "完本榜"]},
    "jjwxc": {"name": "晋江文学城", "rankTypes": ["总分榜", "月榜", "季榜", "半年榜", "千字金榜", "完结全订榜", "VIP新文榜"]},
    "zhihu_yanyan": {"name": "盐言故事", "rankTypes": ["热度榜", "热搜榜", "盐气榜", "新书榜", "潜力榜", "口碑榜", "互动榜", "长篇榜"]},
    "yanyue": {"name": "盐言故事", "rankTypes": ["热度榜", "热搜榜", "盐气榜", "新书榜", "潜力榜", "口碑榜", "互动榜", "长篇榜"]},
    "qimao": {"name": "七猫中文网", "rankTypes": ["大热榜·日", "大热榜·月", "新书榜", "收藏榜", "更新榜", "完结榜"]},
    "hongguo": {"name": "红果短剧", "rankTypes": ["题材综合榜", "题材供需榜", "题材飙升榜", "红果热播榜", "红果好评榜", "红果预约榜", "抖音热播榜", "番茄短剧IP池"]},
}

# 红果短剧已恢复上架（2026-12-19 信号源后端落地）；前端同步开关在
# ui-frontend/src/lib/platformAvailability.ts。无创作者 Cookie 时榜单/同步
# 返回诚实的 auth_required，不编造数据。
HONGGUO_PLATFORM_ENABLED = True


def _is_platform_visible(platform_id: str) -> bool:
    """对外平台列表是否可见（当前仅用于暂时下架红果）。"""
    return HONGGUO_PLATFORM_ENABLED or platform_id != "hongguo"



def book_info_to_response(book) -> Optional[BookResponse]:
    """
    转换 BookInfo 为响应模型（v9.7 Pydantic 验证防护）

    核心防护：单行数据解析失败时记录 Error 日志并返回 None，
    调用方过滤掉 None，防止 1 条坏数据导致 100 条好数据也无法返回。
    """
    try:
        # ===== 类型安全转换：id 字段 =====
        # 优先使用 book_id（番茄平台 ID，如 "fanqie_7590221243043826712"）
        # 降级使用数据库 id（整数）
        book_id = ""
        if hasattr(book, 'book_id') and book.book_id:
            book_id = str(book.book_id)
        elif book.id is not None:
            book_id = str(book.id)

        # ===== 类型安全转换：tags 字段 =====
        tags = book.tags
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
                if not isinstance(tags, list):
                    tags = [str(tags)] if tags else []
            except (json.JSONDecodeError, TypeError):
                tags = [tags] if tags else []
        elif not isinstance(tags, list):
            tags = []

        # 确保列表中所有元素都是字符串 + PUA 解密
        tags = [_decrypt_pua_text(str(t)) for t in tags if t]

        # 番茄两个主榜的解析通道没写 tags（库里 1080/1110 行为空），但 category 是平台
        # 真实分类（古风世情/科幻末世…）。标签空时用分类补一位：这是已有事实的搬运，
        # 不是编标签；题材胶囊、题材分布都靠它，缺了就只能看一堆"未分类"。
        category_text = _decrypt_pua_text(book.category or "")
        if not tags and category_text:
            tags = [category_text]

        # 热度口径：同一列 heat 在六个平台是六种东西（番茄=在读，晋江=总积分，
        # 起点/飞卢按榜单是月票或点击）。必须随书返回，前端不许替它猜。
        heat_label = heat_label_of(book.platform or "", getattr(book, "rank_type", None))

        # ===== 历史排位时序与动量解析 =====
        # 用户裁定（2026-11-11）：严格禁止模拟/测试假数据 —— 种子库与确定性推算已删，
        # 没有真实物理快照（<7 天）就不展示历史时序，宁缺毋假；冷启动问题另想办法。
        history_ranks = getattr(book, "history_ranks", None)
        momentum_score = getattr(book, "momentum_score", 0)
        momentum_label = getattr(book, "momentum_label", None)

        # ===== 字段默认值填充：防止 None 值触发 Pydantic 校验失败 =====
        return BookResponse(
            id=book_id,
            bookId=book_id if len(book_id) >= 15 else None,  # 仅输出有效的平台ID（≥15位）
            rank=book.rank or 0,
            name=_decrypt_pua_text(book.name or ""),
            author=_decrypt_pua_text(book.author or ""),
            category=category_text,
            subCategory=_decrypt_pua_text(book.sub_category or ""),
            lastChapter=_decrypt_pua_text(getattr(book, "last_chapter_title", "") or ""),
            words=book.words or 0,
            status=_decrypt_pua_text(book.status or "连载中"),
            platform=book.platform or "",
            heat=book.heat or 0,
            heatLabel=heat_label,
            heatTrend=book.heat_trend or "stable",
            rankPosDiff=getattr(book, "rank_pos_diff", 0) or 0,
            weeklyClicks=None,
            collectionCount=book.collection_count or 0,
            rating=book.rating or 0.0,
            tags=tags,
            description=_decrypt_pua_text(book.description or ""),
            coverUrl=book.cover_url,
            historyRanks=history_ranks,
            momentumScore=momentum_score,
            momentumLabel=momentum_label,
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(
            f"[Pydantic防护] 单行数据解析失败，跳过: book_id={getattr(book, 'id', '?')} error={e}"
        )
        return None


def _enrich_jjwxc_missing_meta(items: list, platform: str) -> list:
    """晋江榜单表格页没有简介；老库里还留着被误当简介的 rel 短值。

    读榜时对缺失/明显过短的行做一次进程级缓存的补齐（封面 + 文案），
    只填空值或短值，不覆盖真实长文案；失败不影响榜单返回。
    """
    if str(platform or "").lower() != "jjwxc" or not items:
        return items
    try:
        from app.services.ranking_sources import jjwxc as _jjwxc

        payload = [
            {
                "book_id": getattr(b, "book_id", "") or "",
                "description": getattr(b, "description", "") or "",
                "cover_url": getattr(b, "cover_url", "") or "",
                "author": getattr(b, "author", "") or "",
                "tags": [],
            }
            for b in items
        ]
        _jjwxc._hydrate_jjwxc_meta(payload)
        for book, fixed in zip(items, payload):
            if fixed.get("description") and _jjwxc._looks_like_junk_desc(book.description or ""):
                book.description = fixed["description"]
            if fixed.get("cover_url") and not str(book.cover_url or "").strip():
                book.cover_url = fixed["cover_url"]
            if fixed.get("author") and not str(book.author or "").strip():
                book.author = fixed["author"]
    except Exception as exc:
        logger.debug(f"[ranking] 晋江简介补齐跳过: {exc}")
    return items


def _safe_convert_books(books) -> list:
    """
    v9.7 安全批量转换：过滤掉解析失败的 None 值。
    防止 1 条坏数据导致整个列表返回 500。
    """
    results = []
    for b in books:
        r = book_info_to_response(b)
        if r is not None:
            results.append(r)
    return results


# T-225：读不到同步状态时的原因值（中性、可被前端识别，不含内部原文）
SYNC_STATE_UNREADABLE = "sync_state_unreadable"


def _sync_state() -> dict:
    """调度器上报的真实同步状态。

    T-225：读失败不许返回 {} —— 空字典会被 _freshness 当成"没有同步记录 / 没有失败"，
    也就是把"读不到"说成了"没同步过"。现在读不到就显式带 error 字段，
    让调用方能说"状态读不到"，而不是替用户下一个"一切正常"的结论。
    """
    try:
        state = ranking_scheduler.sync_state()
    except Exception as e:  # 状态缺失不该让榜单接口挂掉，但必须留下"读不到"的痕迹
        logger.warning(f"[freshness] 读取同步状态失败: {e}")
        return {"error": SYNC_STATE_UNREADABLE}
    if not isinstance(state, dict):
        logger.warning(f"[freshness] 同步状态类型异常: {type(state).__name__}")
        return {"error": SYNC_STATE_UNREADABLE}
    return state


def _freshness(snapshot_at, *, source: str, fetched_at=None) -> dict:
    """榜单/趋势响应统一的新鲜度字段（口径见 ranking_service.build_freshness）。"""
    state = _sync_state()
    out = build_freshness(
        snapshot_at,
        source=source,
        fetched_at=fetched_at,
        last_sync_error=state.get("last_sync_error"),
        last_sync_attempt_at=state.get("last_sync_attempt_at"),
    )
    if state.get("error"):
        # 同步状态读不到：既不算成"同步正常"，也不编一次失败出来。
        # 这里是"未知"，所以既不改 stale 判定，也要让响应能看出读不到。
        out["state_error"] = str(state.get("error") or SYNC_STATE_UNREADABLE)
    return out


def _freshness_of(books) -> tuple:
    """返回 (is_fresh, data_as_of)：这批书的真实数据时间 = 行内 updated_at 的最大值。

    为什么单独算：库里"有没有这行"和"这行多旧"是两件事。
    读接口的降级链（新鲜库 → 过期库 + 后台静默同步 → json 兜底 → 现抓）
    每一级都能返回 30 本，但只有第一级是"新数据"；
    不把时间带出去，前端就只能自己编一个"刚刚同步"。
    """
    stamps = []
    for b in books:
        val = getattr(b, "updated_at", None) or (b.get("updated_at") if isinstance(b, dict) else None)
        if val:
            stamps.append(str(val))
    if not stamps:
        return (False, None)
    newest = max(stamps)
    try:
        parsed = datetime.fromisoformat(newest)
        fresh = (datetime.now() - parsed) < timedelta(hours=24)
    except Exception:
        fresh = False
    return (fresh, newest)


# ============ 同步配置管理端点（必须放在 /{platform} 之前）============

@router.get("/sync/frequency-options", response_model=List[SyncFrequencyOption])
async def get_frequency_options():
    """获取支持的同步频率选项"""
    return SYNC_FREQUENCY_OPTIONS


@router.get("/sync/config", response_model=SyncConfigResponse)
async def get_sync_config(platform: str = Query("fanqie", description="平台ID")):
    """
    获取指定平台的同步配置

    - platform: 平台ID (默认 fanqie)
    """
    try:
        config = await RankingService.get_sync_config(platform)
        return SyncConfigResponse.from_config(config)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取配置失败: {str(e)}")


class UpdateSyncConfigRequest(BaseModel):
    """更新同步配置请求"""
    syncFrequency: str
    isAutoSync: bool


@router.post("/sync/config", response_model=SyncConfigResponse)
async def update_sync_config(
    request: UpdateSyncConfigRequest,
    platform: str = Query("fanqie", description="平台ID"),
):
    """
    更新指定平台的同步配置

    - platform: 平台ID (默认 fanqie)
    - syncFrequency: 同步频率 (realtime, hourly, 6hours, daily, weekly, manual)
    - isAutoSync: 是否启用自动同步
    """
    try:
        # 验证频率选项
        valid_frequencies = [opt.value for opt in SYNC_FREQUENCY_OPTIONS]
        if request.syncFrequency not in valid_frequencies:
            raise HTTPException(
                status_code=400,
                detail=f"无效的同步频率，支持的选项: {valid_frequencies}"
            )

        # 更新配置
        config = await RankingService.update_sync_config_simple(
            platform=platform,
            sync_frequency=request.syncFrequency,
            is_auto_sync=request.isAutoSync,
        )

        # 重新调度任务
        from app.core.scheduler import reschedule_sync_job
        await reschedule_sync_job(platform)

        return SyncConfigResponse.from_config(config)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新配置失败: {str(e)}")


class SyncStatusResponse(BaseModel):
    """同步状态响应"""
    platform: str
    isRunning: bool
    lastSyncAt: Optional[str]
    nextSyncAt: Optional[str]
    syncFrequency: str
    isAutoSync: bool
    # V21.0: 分类级进度
    progress: Optional[Dict] = None
    # V26.8: 上次全量同步用时（秒）
    lastSyncDurationSeconds: Optional[float] = None
    # ===== T-203 同步状态真实字段（snake_case，与内部口径一致） =====
    # last_sync_at  = 数据真正被写入的最新时刻（不是"请求发出去的时刻"）
    # last_sync_error = 最近一次同步尝试的错误；成功即清空
    # consecutive_failures >= 1 说明调度器在连着失败，界面上要一眼看得出
    last_sync_at: Optional[str] = None
    last_sync_error: Optional[str] = None
    last_sync_attempt_at: Optional[str] = None
    last_sync_success_at: Optional[str] = None
    consecutive_failures: int = 0
    # ===== T-205 落库事实（不再只有"调度器说成功"） =====
    # books_count = ranking_books 真实行数（crawler.db，唯一真源）；0 行必然伴随
    # last_sync_error="no_books_persisted"，两者不会再各说各话。
    books_count: int = 0
    database: Optional[str] = None
    legacy_app_db_books_count: Optional[int] = None
    last_sync_persisted_books: Optional[int] = None


@router.get("/sync/status", response_model=SyncStatusResponse)
async def get_sync_status(platform: str = Query("fanqie", description="平台ID")):
    """
    获取同步状态（含 V21.0 分类级进度）
    """
    try:
        config = await RankingService.get_sync_config(platform)
        is_running = ranking_scheduler.is_running if hasattr(ranking_scheduler, 'is_running') else False

        def format_datetime(dt):
            if dt is None:
                return None
            if isinstance(dt, str):
                return dt
            return dt.isoformat() if hasattr(dt, 'isoformat') else str(dt)

        # V21.0: 附加分类级进度
        progress = None
        if is_running:
            progress = ranking_scheduler.get_sync_progress()

        # V24.1 时间戳口径修复：lastSyncAt 反映「真实数据新鲜度」而非「上次完整同步时间」
        # last_sync_at 只在全量同步完成时更新；单分类/后台同步只写书不更新它，
        # 会出现数据已新鲜但显示「18天前」的误导。取 max(完整同步时间, 最近书籍写入时间)。
        last_sync_at = config.last_sync_at
        try:
            latest_book_at = await RankingService.get_latest_book_updated_at(platform)
            if latest_book_at and (not last_sync_at or str(latest_book_at) > str(last_sync_at)):
                last_sync_at = latest_book_at
        except Exception as e:
            logger.warning(f"[sync/status] 计算数据新鲜度失败，回退 last_sync_at: {e}")

        # T-203：调度器自己上报的真实状态（上次尝试/成功/错误/连续失败）
        sync_state = ranking_scheduler.sync_state()

        # T-205：nextSyncAt 必须是"未来"。库里这份值曾经停在 2026-10-25 06:04:43
        # （比当时早 4 天），因为只有全量同步跑到底才会重算它。读取侧兜底修正一次。
        try:
            next_sync_at = await RankingService.ensure_next_sync_at_future(platform)
        except Exception as e:
            logger.warning(f"[sync/status] 兜底重算 nextSyncAt 失败，回退库值: {e}")
            next_sync_at = config.next_sync_at

        # T-205：落库事实（app.db 里那张同名空表单独报，避免"查错库=0 行"的误判）
        books_count = await RankingService.count_books(platform)
        legacy_count = await RankingService.legacy_app_db_books_count()
        try:
            from app.core.paths import CRAWLER_DB_PATH
            database_path = str(CRAWLER_DB_PATH)
        except Exception:
            database_path = None

        return SyncStatusResponse(
            platform=platform,
            isRunning=is_running,
            lastSyncAt=format_datetime(last_sync_at),
            nextSyncAt=format_datetime(next_sync_at),
            syncFrequency=config.sync_frequency,
            isAutoSync=config.is_auto_sync,
            progress=progress,
            lastSyncDurationSeconds=getattr(ranking_scheduler, "last_sync_duration_seconds", None),
            last_sync_at=format_datetime(last_sync_at),
            last_sync_error=sync_state.get("last_sync_error"),
            last_sync_attempt_at=sync_state.get("last_sync_attempt_at"),
            last_sync_success_at=sync_state.get("last_sync_success_at"),
            consecutive_failures=int(sync_state.get("consecutive_failures") or 0),
            books_count=int(books_count),  # -1 = 查不出来（不许冒充 0 行）
            database=database_path,
            legacy_app_db_books_count=legacy_count,
            last_sync_persisted_books=last_sync_summary(platform).get("persisted"),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取状态失败: {str(e)}")


@router.get("/sync-status", response_model=RankingSyncStatus)
async def get_ranking_sync_status(platform: str = Query("fanqie", description="平台ID")):
    """T-202：榜单灌池的真实状态（供 T-203 界面显示"有没有数据、什么时候采的"）。

    字段一律来自真实记录，取不到就是 null：
    * last_sync_at / last_sync_error / consecutive_failures / failure_state —— 调度器上报；
    * last_checked_at —— 最近一次**指纹探测**的时刻（探测不等于更新）；
    * snapshot_at / fingerprint —— 库里最新一条真实快照的时间与内容指纹；
    * books_count —— ranking_books 现有行数（没灌池就是 0）。
    顺手把 30 分钟一轮的探测挂上（幂等），避免"没人开页面就永远不探测"。
    """
    if is_test_environment():
        probe_job = {"started": False, "reason": "test_env"}
    else:
        probe_job = ranking_scheduler.start_probe_scheduler()
    db_status = await build_sync_status(platform)
    state = ranking_scheduler.sync_state()
    # T-205：与 /sync/status 同一口径——nextSyncAt 不许是过去时
    next_sync_at = await RankingService.ensure_next_sync_at_future(platform)
    return RankingSyncStatus(
        platform=platform,
        last_sync_at=state.get("last_sync_success_at"),
        last_sync_error=state.get("last_sync_error"),
        last_checked_at=db_status.get("last_checked_at"),
        snapshot_at=db_status.get("snapshot_at"),
        fingerprint=db_status.get("fingerprint"),
        books_count=int(db_status.get("books_count") or 0),
        consecutive_failures=int(state.get("consecutive_failures") or 0),
        failure_state=state.get("failure_state") or "ok",
        probe_interval_minutes=PROBE_INTERVAL_MINUTES,
        boards=db_status.get("boards") or [],
        next_sync_at=next_sync_at.isoformat() if hasattr(next_sync_at, "isoformat") else next_sync_at,
        database=db_status.get("database"),
        legacy_app_db_books_count=db_status.get("legacy_app_db_books_count"),
        last_sync_persisted_books=db_status.get("last_sync_persisted_books"),
    )


@router.post("/sync/probe")
async def trigger_ranking_probe(
    platform: str = Query("fanqie", description="平台ID"),
    force_full: bool = Query(False, description="true=跳过指纹判断直接全量抓（仍按指纹去重快照）"),
):
    """T-202：手动跑一轮探测或外部平台同步。"""
    from app.services.ranking_sources.registry import get_source, normalize_platform_id
    from app.services.ranking_sources import sync_source_list

    norm = normalize_platform_id(platform)
    if norm != "fanqie":
        src = get_source(norm)
        if src and src.get("lists"):
            first_key = src["lists"][0]["list_key"]
            default_gender = "female" if norm in ("jjwxc", "zhihu_yanyan") else "male"
            res = await sync_source_list(norm, first_key, default_gender)
            return {"platform": platform, "synced": True, "result": res, "sync_state": ranking_scheduler.sync_state()}
    summary = await ranking_scheduler.probe_and_sync(platform, force_full=force_full)
    summary["sync_state"] = ranking_scheduler.sync_state()
    return summary


@router.get("/sync/progress")
async def get_sync_progress():
    """V21.0: 获取分类级同步进度（轻量端点，前端轮询用）"""
    progress = ranking_scheduler.get_sync_progress()
    return {
        "isRunning": ranking_scheduler.is_running,
        **progress,
    }


class TriggerSyncResponse(BaseModel):
    """触发同步响应"""
    success: bool
    message: str
    totalCategories: int
    successCount: int
    failCount: int
    duration: float


async def _background_sync_task(
    platform: str,
    task_id: str = None,
    priority_category: str = None,
    incremental: bool = True,
):
    """
    V21.0 后台同步任务（由 BackgroundTasks 派发，不阻塞 HTTP 请求）

    参数:
        incremental: True=跳过近期已同步分类（定时任务用）;
                     False=强制全量刷新（用户手动触发用，确保拿到最新数据）
    """
    import logging
    logger = logging.getLogger(__name__)
    try:
        from app.services.ranking_sources.registry import get_source, normalize_platform_id
        from app.services.ranking_sources import sync_source_list

        norm_platform = normalize_platform_id(platform)
        if norm_platform != "fanqie":
            src = get_source(norm_platform) or {}
            lists = src.get("lists", [])
            # 七猫男女频各自有独立榜，其余平台按默认频道同步
            if norm_platform == "qimao":
                sync_jobs = [(ldef, g) for g in ("male", "female") for ldef in lists]
            else:
                default_gender = "female" if norm_platform in ("jjwxc", "zhihu_yanyan") else "male"
                sync_jobs = [(ldef, default_gender) for ldef in lists]
            total_lists = max(len(sync_jobs), 1)
            if isinstance(ranking_scheduler.sync_progress, dict):
                ranking_scheduler.sync_progress["total"] = total_lists
            t0 = time.time()
            succ_count = 0
            fail_count = 0
            persisted_total = 0
            for idx, (ldef, job_gender) in enumerate(sync_jobs):
                lkey = ldef.get("list_key") or ""
                lname = ldef.get("name") or lkey
                gender_tag = "女频" if job_gender == "female" else "男频"
                if isinstance(ranking_scheduler.sync_progress, dict):
                    ranking_scheduler.sync_progress["current_category"] = f"{src.get('name', norm_platform)} · {gender_tag}{lname}"
                try:
                    res = await sync_source_list(norm_platform, lkey, job_gender)
                    succ_count += 1
                    persisted_total += int(res.get("inserted") or 0)
                except Exception as lerr:
                    fail_count += 1
                    logger.warning(f"[后台同步] {norm_platform}/{lkey}/{job_gender} 失败: {lerr}")
                if isinstance(ranking_scheduler.sync_progress, dict):
                    ranking_scheduler.sync_progress["completed"] = idx + 1
                    ranking_scheduler.sync_progress["success"] = succ_count
                    ranking_scheduler.sync_progress["failed"] = fail_count
            await RankingService.finalize_sync(
                norm_platform, source="external_background_sync", persisted=persisted_total
            )
            ranking_scheduler.last_sync_duration_seconds = round(time.time() - t0, 2)
            ranking_scheduler.record_sync_result(
                succ_count > 0,
                f"{norm_platform} 同步完成: {succ_count}/{total_lists} 榜，共 {persisted_total} 本",
            )
            if task_id:
                from app.api.tasks import update_task
                update_task(
                    task_id,
                    "completed",
                    result={"total": total_lists, "success": succ_count, "failed": fail_count},
                )
            return

        mode = "增量" if incremental else "全量"
        # T-205 分段取证：同步前后各数一次库里的真实行数。
        # 「说成功却 0 行」这类问题必须能一眼看出断在哪一段：
        #   抓取(before) → 落库(after) → 状态(books_count / last_sync_error)。
        books_before = await RankingService.count_books(platform)
        logger.info(
            f"[V21.0 后台同步] 开始: {platform} [{mode}], 优先分类: {priority_category or '无'}, "
            f"同步前 ranking_books={books_before} 行"
        )

        # 立即开始并发抓取，不再在抓取前全量清空字体缓存阻塞 1~3 分钟（同步后做增量字体对账即可）

        result = await asyncio.wait_for(
            ranking_scheduler.sync_all_categories(
                platform=platform,
                fast_mode=True,
                priority_category=priority_category,
                incremental=incremental,
                from_background_task=True,
            ),
            timeout=600  # V22.2: 共享浏览器并发 8，74 分类实测约 5 分钟，留足余量避免贴线超时
        )
        # T-205：收尾（重算 next_sync_at + 校验落库行数）统一在 finalize_sync 里。
        # 这里再跑一次不是为了"再记一次成功"，而是拿到本次运行自己的行数快照：
        # 即使 sync_all_categories 内部已收尾，这里也不会让状态与库再次分叉。
        _details = ((result.get("results") or {}).get("details") or []) if isinstance(result, dict) else []
        _persisted = sum(
            int(d.get("count") or 0) for d in _details if isinstance(d, dict) and d.get("status") == "success"
        )
        summary = await RankingService.finalize_sync(
            platform, source="background_sync", persisted=_persisted
        )
        books_after = summary.get("books_count")
        inner = result.get("results", {}) if isinstance(result, dict) else {}
        elapsed = result.get("elapsed_seconds", 0) if isinstance(result, dict) else 0
        logger.info(
            f"[V21.0 后台同步] 完成: 成功 {inner.get('success', 0)}/{inner.get('total', 0)}, "
            f"跳过 {inner.get('skipped', 0)}, 耗时 {elapsed:.1f}s, "
            f"ranking_books {books_before} → {books_after} 行, "
            f"next_sync_at={summary.get('next_sync_at')}, 落库校验={summary.get('error') or 'ok'}"
        )
        if summary.get("error"):
            ranking_scheduler.record_sync_result(False, summary["error"])
            logger.error(
                f"[V21.0 后台同步] 落库校验失败: {summary['error']} —— "
                f"本轮抓取成功但库里仍是 {books_after} 行，状态已按失败记录"
            )
        # 同步后增量对账字体并自动修复存量错字（不清空已验证缓存，避免每次全量重扫 OCR 拖慢收尾）
        try:
            from app.services.font_sync_reconciler import reconcile_fresh_font_mapping
            await asyncio.wait_for(reconcile_fresh_font_mapping(force_purge=False), timeout=45)
            logger.info("[FontReconcile] 同步后增量字体对账+存量错字修复完成")
        except Exception as _post_e:
            logger.warning(f"[FontReconcile] 同步后全量字体重建跳过: {_post_e}")
            try:
                from app.services.crawler_simple import crawler_manager as _cm_post
                _fanqie_crawler = _cm_post.crawlers.get("fanqie")
                if _fanqie_crawler:
                    await _fanqie_crawler._post_sync_pua_fix()
            except Exception as _fallback_e:
                logger.warning(f"[FontReconcile] 兜底 PUA 修正跳过: {_fallback_e}")
        if task_id:
            from app.api.tasks import update_task
            update_task(task_id, "completed", result=inner)
    except asyncio.TimeoutError:
        logger.error("[V21.0 后台同步] 超时(300s)")
        if task_id:
            from app.api.tasks import update_task
            update_task(task_id, "failed", error="同步超时(300s)")
    except Exception as e:
        logger.error(f"[V21.0 后台同步] 异常: {e}")
        if task_id:
            from app.api.tasks import update_task
            update_task(task_id, "failed", error=str(e))
    finally:
        ranking_scheduler.is_running = False
        if isinstance(ranking_scheduler.sync_progress, dict):
            if ranking_scheduler.sync_progress.get('phase') == 'syncing':
                ranking_scheduler.sync_progress['phase'] = 'done'


async def _background_single_sync(rank_type: str, gender: str, category: str):
    """后台单分类同步（当数据库无数据时自动触发）"""
    import logging
    logger = logging.getLogger(__name__)
    try:
        logger.info(f"[后台单分类同步] 开始: {rank_type}/{gender}/{category}")
        from app.services.crawler_simple import crawler_manager
        # 硬超时保护: 单分类爬取最多 45 秒，防止 Playwright 阻塞事件循环
        books = await asyncio.wait_for(
            crawler_manager.get_ranking("fanqie", rank_type, gender=gender, category=category),
            timeout=45
        )
        if books:
            from app.models.ranking import RankingBook
            import json
            ranking_books = []
            for book in books:
                # T-100：上游把 lastChapter 塞在 sub_category 里，这里拆开再落库
                sub_category, last_chapter_title = split_sub_category_and_last_chapter(
                    book.sub_category, getattr(book, "last_chapter_title", None)
                )
                rb = RankingBook(
                    book_id=book.id, rank=book.rank, name=book.name,
                    author=book.author, category=book.category,
                    sub_category=sub_category,
                    last_chapter_title=last_chapter_title,
                    words=book.words,
                    status=book.status, platform=book.platform,
                    heat=book.heat, heat_trend=book.heat_trend,
                    rank_pos_diff=getattr(book, "rank_pos_diff", 0),
                    weekly_clicks=book.weekly_clicks,
                    collection_count=book.collection_count,
                    rating=book.rating, tags=json.dumps(_clean_book_tags(book.tags)),
                    description=book.description, cover_url=book.cover_url,
                    rank_type=rank_type, gender=gender,
                )
                ranking_books.append(rb)
            await RankingService.save_books(ranking_books)
            logger.info(f"[后台单分类同步] 完成: 保存 {len(ranking_books)} 本书")
            # T-238：这条通道也要落每日快照（它直接调 crawler，绕过了 scheduler）
            try:
                from app.services import ranking_service as _ranking_service
                _snap = await _ranking_service.record_board_snapshot(
                    ranking_books,
                    platform="fanqie",
                    gender=gender,
                    rank_type=rank_type,
                    category=category,
                    source="background_single_sync",
                )
                logger.info(
                    f"[后台单分类同步] 快照已落: {_snap.get('rows')} 行, "
                    f"written={_snap.get('written')}, reason={_snap.get('reason')}"
                )
            except Exception as _snap_e:
                logger.error(f"[后台单分类同步] 快照写入失败（书已落库）: {_snap_e}")
            # V24.0: 同步完成后主动保存 JSON 快照，供 AI 分析使用
            try:
                snapshot_data = [_snapshot_entry(rb) for rb in ranking_books]
                _save_to_history("fanqie", rank_type, gender, category, snapshot_data)
                logger.info(f"[后台单分类同步] JSON 快照已保存: {category}, {len(snapshot_data)} 本")
            except Exception as snap_e:
                logger.warning(f"[后台单分类同步] JSON 快照保存失败（不影响主流程）: {snap_e}")
    except asyncio.TimeoutError:
        logger.error(f"[后台单分类同步] 超时(45s): {rank_type}/{gender}/{category}，Playwright 爬取可能卡死，已强制中止以保护事件循环")
    except Exception as e:
        logger.error(f"[后台单分类同步] 失败: {e}")


@router.post("/sync/now", response_model=TriggerSyncResponse)
async def trigger_sync_now(
    platform: str = Query("fanqie", description="平台ID"),
    priority_category: Optional[str] = Query(None, description="优先同步的分类名（用户当前浏览的分类）"),
    background_tasks: BackgroundTasks = None,
):
    """
    V21.0 立即触发同步任务（非阻塞，后台执行）
    用户手动触发 = 强制全量刷新（incremental=False），确保拿到最新数据。
    """
    from app.services.ranking_sources.registry import get_source, normalize_platform_id
    norm_plat = normalize_platform_id(platform)
    if norm_plat == "fanqie":
        total_categories = get_platform_total_categories(platform)
    else:
        src_info = get_source(norm_plat) or {}
        list_cnt = len(src_info.get("lists", []))
        total_categories = max(list_cnt * (2 if norm_plat == "qimao" else 1), 1)
    if hasattr(ranking_scheduler, 'is_running') and ranking_scheduler.is_running:
        return TriggerSyncResponse(
            success=False,
            message="已有同步任务正在运行，请等待完成",
            totalCategories=total_categories,
            successCount=0,
            failCount=0,
            duration=0.0,
        )

    ranking_scheduler.is_running = True
    ranking_scheduler.sync_progress = {
        "total": total_categories,
        "completed": 0,
        "success": 0,
        "failed": 0,
        "skipped": 0,
        "current_category": "准备同步...",
        "phase": "syncing",
        "started_at": datetime.now().isoformat(),
        "details": [],
    }

    from app.api.tasks import create_task
    task_id = create_task(description=f"V21.0 全量分类同步 ({platform})")

    if background_tasks:
        background_tasks.add_task(
            _background_sync_task, platform, task_id, priority_category, False
        )

    return TriggerSyncResponse(
        success=True,
        message=f"已在后台启动快速同步 (任务ID: {task_id[:8]}...)",
        totalCategories=total_categories,
        successCount=0,
        failCount=0,
        duration=0.0,
    )


@router.post("/sync/reconcile-fonts")
async def reconcile_fonts_on_demand(
    background_tasks: BackgroundTasks = None,
):
    """
    手动一键触发：清空旧字体映射缓存，线上拉取最新 WOFF2 字体做全量字形对账，
    并自动纠偏 crawler.db 中的存量错别字。
    """
    from app.services.font_sync_reconciler import reconcile_fresh_font_mapping

    async def _do_reconcile():
        await reconcile_fresh_font_mapping(force_purge=True)

    if background_tasks:
        background_tasks.add_task(_do_reconcile)
        return {"success": True, "message": "已在后台启动最新字体全量对账与错字纠偏"}
    else:
        mapping = await reconcile_fresh_font_mapping(force_purge=True)
        return {"success": True, "message": "最新字体全量对账与错字纠偏完成", "mappedCount": len(mapping)}


class PlaywrightSyncResponse(BaseModel):
    """Playwright 同步响应"""
    success: bool
    message: str
    total: int
    source: str
    duration: float


@router.post("/sync/playwright", response_model=PlaywrightSyncResponse)
async def sync_with_playwright(
    rank_type: str = Query("阅读榜", description="榜单类型: 阅读榜, 新书榜"),
    gender: str = Query("male", description="性别频道: male=男频, female=女频"),
    category: str = Query("玄幻脑洞", description="分类名称"),
    platform: str = Query("fanqie", description="平台ID"),
):
    """
    使用 Playwright 真实浏览器拦截技术进行实时同步

    三级降级管道:
    1. Playwright XHR 拦截 → 实时数据
    2. Playwright SSR 解析 → 实时数据
    3. fanqieRealData.json → 高保真历史缓存

    永远返回 200，不会抛出 500 错误。
    """
    from datetime import datetime

    start_time = datetime.now()

    try:
        result = await RankingService.sync_with_playwright(
            platform=platform,
            rank_type=rank_type,
            gender=gender,
            category=category,
        )

        duration = (datetime.now() - start_time).total_seconds()

        # 更新最后同步时间
        if result.get("success"):
            await RankingService.update_last_sync_time(platform)

        return PlaywrightSyncResponse(
            success=result.get("success", False),
            message=result.get("message", ""),
            total=result.get("total", 0),
            source=result.get("source", "none"),
            duration=round(duration, 2),
        )
    except Exception as e:
        duration = (datetime.now() - start_time).total_seconds()
        # 捕获所有异常，永远不抛 500
        return PlaywrightSyncResponse(
            success=False,
            message=f"同步异常（已安全捕获）: {str(e)}",
            total=0,
            source="error",
            duration=round(duration, 2),
        )


# ============ PUA字体映射健康检查端点 ============

class FontHealthResponse(BaseModel):
    """字体健康检查响应"""
    fontChanged: bool
    fontHash: Optional[str]
    lastCheckTime: Optional[str]
    mappingHealth: Optional[float]
    totalPua: int
    mappedPua: int
    unmappedPua: int
    isHealthy: bool
    unmappedChars: List[str]
    sampleEmpty: bool = False
    structure: Optional[dict] = None


@router.get("/font-health", response_model=FontHealthResponse)
async def check_font_health():
    """
    检查PUA字体映射健康度

    返回字体是否变更、映射覆盖率等信息。
    前端可据此提示用户或自动触发映射重建。
    """
    try:
        from app.services.font_detector import font_detector, health_checker
        from app.services.crawler_simple import FanqieCrawler

        # 检测字体变更
        font_check = await font_detector.check_font_change()

        # 检查映射健康度
        crawler = FanqieCrawler()
        import httpx
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                "https://fanqienovel.com/rank/1_2_257?limit=30",
                headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
            )
            if resp.status_code == 200:
                health = health_checker.check_health(crawler._pua_mapping, resp.text[:5000])
            else:
                health = {
                    "total_pua": 0, "mapped": 0, "unmapped": 0,
                    "health_rate": None, "unmapped_chars": [],
                    "is_healthy": True, "sample_empty": True, "structure": None,
                }

        return FontHealthResponse(
            fontChanged=font_check.get("changed", False),
            fontHash=font_check.get("new_hash"),
            lastCheckTime=font_check.get("check_time"),
            # 无样本时不要报 0.0（会被前端当成“覆盖率 0%”）；null = 暂不可评估。
            mappingHealth=None if health.get("sample_empty") else health["health_rate"],
            totalPua=health["total_pua"],
            mappedPua=health["mapped"],
            unmappedPua=health["unmapped"],
            isHealthy=health["is_healthy"],
            unmappedChars=health["unmapped_chars"],
            sampleEmpty=bool(health.get("sample_empty")),
            structure=health.get("structure"),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"字体健康检查失败: {str(e)}")


class RebuildMappingResponse(BaseModel):
    """重建映射响应"""
    success: bool
    message: str
    newMappings: int
    method: Optional[str] = None


# 功能漏修复批2：映射重建为写操作（联网抓取+OCR+清缓存），只认设备密钥；font-health 只读展示不加
@router.post("/font-health/rebuild", response_model=RebuildMappingResponse, dependencies=[Depends(require_destructive_auth)])
async def rebuild_mapping():
    """
    手动触发PUA映射重建

    当检测到字体变更或映射健康度低时，可手动调用此接口重建映射。
    V19.0: OCR 失败时自动降级到对比法（100% 准确）。
    """
    try:
        from app.services.font_detector import font_detector, mapping_rebuilder

        # 先检测字体
        font_check = await font_detector.check_font_change()
        font_urls = font_check.get("font_urls", [])

        result = {"success": False, "new_mappings": 0, "method": "none"}

        # 优先尝试 OCR 法（速度快）
        if font_urls:
            try:
                result = await mapping_rebuilder.rebuild_via_font_ocr(font_urls)
            except Exception as ocr_err:
                logger.warning(f"[映射重建] OCR 法失败: {ocr_err}")

        # OCR 失败或无字体URL → 降级到对比法（100% 准确）
        if not result.get("success") or result.get("new_mappings", 0) == 0:
            logger.info("[映射重建] 使用对比法重建...")
            result = await mapping_rebuilder.rebuild_via_comparison()

        # 重建后立即清除输出层缓存，确保后续请求使用新映射
        _clear_pua_cache()

        return RebuildMappingResponse(
            success=result.get("success", False),
            message=f"映射重建完成，新增 {result.get('new_mappings', 0)} 个映射",
            newMappings=result.get("new_mappings", 0),
            method=result.get("method", "comparison"),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"映射重建失败: {str(e)}")


# ============ 书籍详情页跳转 ============

@router.get("/goto")
async def goto_book_page(book_id: str = "", name: str = ""):
    """
    解析书籍详情页 URL 并重定向。
    前端「阅读」按钮链接到此端点，后端负责解析正确的番茄详情页地址。
    """
    from fastapi.responses import RedirectResponse

    # 清理 book_id
    raw_id = book_id.replace("fanqie_", "").strip()

    # 如果已经是有效的长 ID，直接跳转
    if raw_id.isdigit() and len(raw_id) >= 15:
        return RedirectResponse(url=f"https://fanqienovel.com/page/{raw_id}", status_code=302)

    # 短 ID 或无效 ID：尝试从番茄排行榜页面按书名查找正确的 bookId
    if name:
        try:
            import re as _re
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            async with httpx.AsyncClient(timeout=10) as client:
                # 搜索多个榜单（含全分类、热门、新书等）
                urls_to_try = [
                    "https://fanqienovel.com/rank/1_2_0?limit=50",   # 男频全分类
                    "https://fanqienovel.com/rank/0_2_0?limit=50",   # 女频全分类
                    "https://fanqienovel.com/rank/1_2_257?limit=50", # 都市高武
                    "https://fanqienovel.com/rank/1_2_258?limit=50", # 历史古代
                    "https://fanqienovel.com/rank/1_2_261?limit=50", # 传统玄幻
                    "https://fanqienovel.com/rank/1_2_262?limit=50", # 悬疑脑洞
                    "https://fanqienovel.com/rank/0_2_246?limit=50", # 女频现代
                    "https://fanqienovel.com/rank/1_1_257?limit=50", # 男频新书
                    "https://fanqienovel.com/",                      # 首页巅峰榜
                ]
                for url in urls_to_try:
                    resp = await client.get(url, headers=headers)
                    if resp.status_code != 200:
                        continue

                    book_ids = _re.findall(r'"bookId":"(\d+)"', resp.text)
                    book_names_raw = _re.findall(r'"bookName":"([^"]+)"', resp.text)

                    if not book_ids or not book_names_raw:
                        continue

                    # 解密 PUA 字符后匹配书名
                    for i, bn_raw in enumerate(book_names_raw):
                        bn = _decrypt_pua_text(bn_raw)
                        # 严格匹配：完整包含或至少3个连续字符匹配
                        if (name == bn
                                or name in bn
                                or bn in name
                                or (len(name) >= 3 and len(bn) >= 3 and name[:3] == bn[:3])):
                            if i < len(book_ids):
                                return RedirectResponse(
                                    url=f"https://fanqienovel.com/page/{book_ids[i]}",
                                    status_code=302,
                                )
        except Exception as exc:
            logger.debug("[Ranking] Suppressed: %s", exc)

    # 兜底：跳转番茄首页
    return RedirectResponse(url="https://fanqienovel.com/", status_code=302)


# ============ 平台列表端点 ============

@router.get("/platforms", response_model=List[PlatformInfo])
async def get_platforms():
    """获取支持的平台列表"""
    return [
        PlatformInfo(id=k, name=v["name"], rankTypes=v["rankTypes"])
        for k, v in PLATFORMS.items()
        if _is_platform_visible(k)
    ]


# ============ 番茄小说专用端点 ============

@router.get("/fanqie/reader-stats")
async def get_fanqie_reader_stats():
    """
    获取番茄小说各榜单阅读量统计（实时从 ranking_books 表聚合）

    返回:
    - total: 去重后的总阅读量（同一本书跨榜单只计一次，取最大值）
    - channels: 按 (gender, rank_type) 分组的阅读量（各榜单独立聚合，不去重）
    """
    db = None
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("crawler")

        # channels: 各榜单独立聚合（不去重，保留榜单维度）
        cursor = await db.execute(
            # T-100：在读人数看 heat 列。weekly_clicks 是"平台不给的周点击"，
            # 不再拿它当在读数聚合（新旧写入口径已经分开）
            """SELECT gender, rank_type, SUM(heat) as total_readers, COUNT(*) as book_count
               FROM ranking_books
               WHERE platform = 'fanqie'
               GROUP BY gender, rank_type"""
        )
        rows = await cursor.fetchall()

        channels = []
        for row in rows:
            readers = row[2] or 0
            channels.append({
                "gender": row[0],
                "rank_type": row[1],
                "total_readers": readers,
                "book_count": row[3] or 0,
            })

        # total: 按 book_id 去重，同一本书跨榜单只取最大 heat（真·在读）
        cursor2 = await db.execute(
            """SELECT SUM(max_clicks) as total_readers
               FROM (
                   SELECT book_id, MAX(heat) as max_clicks
                   FROM ranking_books
                   WHERE platform = 'fanqie'
                   GROUP BY book_id
               )"""
        )
        total_row = await cursor2.fetchone()
        total = total_row[0] if total_row and total_row[0] else 0

        return {
            "total": total,
            "channels": channels,
        }
    except Exception as e:
        logger.error(f"[reader-stats] 查询失败: {e}")
        return {"total": 0, "channels": []}
    finally:
        if db:
            await db.close()


@router.get("/fanqie/categories", response_model=FanqieCategoriesResponse)
async def get_fanqie_categories(
    gender: str = Query("male", description="性别频道: male=男频, female=女频, short=短故事"),
):
    """
    获取番茄小说分类列表

    - gender: male=男频, female=女频, short=短故事
    """
    if gender == "short":
        from app.services.fanqie_short_story import SHORT_STORY_CATEGORY_IDS

        # 别名去重：同一 catId 只保留第一个规范名，避免前端出现重复标签
        seen_ids: set[int] = set()
        categories = []
        for name, cat_id in SHORT_STORY_CATEGORY_IDS.items():
            if cat_id in seen_ids:
                continue
            seen_ids.add(cat_id)
            categories.append(CategoryInfo(name=name, catId=cat_id))
        return FanqieCategoriesResponse(
            gender=gender,
            categories=categories,
            total=len(categories),
        )

    categories = FanqieCrawler.get_categories(gender)
    return FanqieCategoriesResponse(
        gender=gender,
        categories=[
            CategoryInfo(name=name, catId=cat_id)
            for name, cat_id in categories.items()
        ],
        total=len(categories),
    )


@router.get("/fanqie/sync", response_model=SyncResponse)
async def sync_fanqie_ranking(
    rank_type: str = Query("阅读榜", description="榜单类型: 阅读榜, 新书榜"),
    gender: str = Query("male", description="性别频道: male=男频, female=女频"),
    category: str = Query("玄幻脑洞", description="分类名称"),
):
    """
    手动触发番茄小说榜单同步（抓取 + 持久化到数据库）
    V18.1 修复：抓取后自动保存到 ranking_books 表
    """
    import logging
    logger = logging.getLogger(__name__)
    try:
        if rank_type == "短故事" or gender == "short":
            from app.services.fanqie_short_story import sync_short_story_channel

            res = await sync_short_story_channel(category, limit=100)
            return SyncResponse(
                success=bool(res.get("success")),
                message=str(res.get("message") or ""),
                total=int(res.get("total") or 0),
            )

        books_data = await crawler_manager.get_ranking(
            "fanqie", rank_type, gender=gender, category=category
        )

        if not books_data:
            return SyncResponse(
                success=False,
                message=f"抓取成功但无数据: {rank_type} ({gender}/{category})",
                total=0,
            )

        # V18.1: 转换为 RankingBook 并保存到数据库
        from app.models.ranking import RankingBook
        ranking_books = []
        for bd in books_data:
            sub_category, last_chapter_title = split_sub_category_and_last_chapter(
                bd.sub_category, getattr(bd, "last_chapter_title", None)
            )
            ranking_books.append(RankingBook(
                book_id=bd.id, rank=bd.rank, name=bd.name, author=bd.author,
                # T-100：category 优先用样本自带的 bd.category（样本放错桶时按它自己的分类落库），
                # 只有样本没给分类时才回落到请求参数 category
                category=bd.category or category,
                sub_category=sub_category,
                last_chapter_title=last_chapter_title,
                words=bd.words, status=bd.status, platform="fanqie",
                heat=bd.heat, heat_trend=bd.heat_trend,
                rank_pos_diff=getattr(bd, "rank_pos_diff", 0),
                weekly_clicks=bd.weekly_clicks,
                collection_count=bd.collection_count, rating=bd.rating,
                tags=json.dumps(_clean_book_tags(bd.tags)),
                description=bd.description or "",
                cover_url=bd.cover_url or "",
                rank_type=rank_type, gender=gender,
            ))

        save_ok = await RankingService.save_books(ranking_books)
        msg = f"同步成功: {len(ranking_books)} 本" if save_ok else "保存失败"
        # T-205：单分类同步也是一轮"同步完成"——重算 next_sync_at 并校验落库行数。
        # 旧代码这里既不推进下次同步时间，也不看库里到底有没有行。
        fin = await RankingService.finalize_sync(
            "fanqie", source="fanqie_sync_endpoint", persisted=len(ranking_books) if save_ok else 0
        )
        if fin.get("error"):
            ranking_scheduler.record_sync_result(False, fin["error"])
        else:
            ranking_scheduler.record_sync_result(
                True, f"单分类同步 {len(ranking_books)} 本；库内 {fin.get('books_count')} 本"
            )
        logger.info(
            f"[单分类同步] {msg} {gender}/{category}/{rank_type}; "
            f"库内 {fin.get('books_count')} 行, next_sync_at={fin.get('next_sync_at')}, "
            f"落库校验={fin.get('error') or 'ok'}"
        )

        # V24.0: 同步完成后主动保存 JSON 快照
        if save_ok:
            try:
                snapshot_data = [_snapshot_entry(rb) for rb in ranking_books]
                _save_to_history("fanqie", rank_type, gender, category, snapshot_data)
                logger.info(f"[单分类同步] JSON 快照已保存: {category}, {len(snapshot_data)} 本")
            except Exception as snap_e:
                logger.warning(f"[单分类同步] JSON 快照保存失败（不影响主流程）: {snap_e}")

        return SyncResponse(
            # T-205：抓取/保存"跑了"不等于"库里有行"，0 行落库按失败回
            success=bool(save_ok) and not fin.get("error"),
            message=msg if not fin.get("error") else f"{msg}（但库内仍 {fin.get('books_count')} 行: {fin['error']}）",
            total=len(ranking_books),
        )
    except Exception as e:
        logger.error(f"[单分类同步] 失败: {e}")
        return SyncResponse(
            success=False,
            message=f"同步失败: {str(e)}",
            total=0,
        )


async def _import_fallback_to_db(rank_type: str, gender: str, category: str) -> int:
    """从 fanqieRealData.json 导入高保真数据到数据库，返回导入数量。

    关键：导入时使用 FanqieCrawler._decrypt_text() 解密 PUA 字符，
    确保存入数据库的是干净文本，而非乱码。
    """
    import logging
    logger = logging.getLogger(__name__)
    try:
        fallback_data = RankingService._load_fanqie_real_data(rank_type, gender, category)
        if not fallback_data:
            return 0

        # 初始化解密器（使用已有的 PUA 映射表解密 PUA 字符）
        decryptor = FanqieCrawler()

        from app.models.ranking import RankingBook
        books = []
        for item in fallback_data:
            try:
                # ===== PUA 解密：确保所有文本字段干净无乱码 =====
                raw_name = item.get("name", "")
                raw_author = item.get("author", "")
                raw_desc = item.get("description", "")
                raw_last_chapter = item.get("lastChapter", "")

                clean_name = decryptor._decrypt_text(raw_name)
                clean_author = decryptor._decrypt_text(raw_author)
                clean_desc = decryptor._decrypt_text(raw_desc)
                clean_last_chapter = decryptor._decrypt_text(raw_last_chapter)

                # T-096 去编造：这条路径以前拿 readCount 一式三份充当
                # 热度/周点击/收藏（还 heat//2、8.0+(20-名次) 现算评分、硬塞"热门"标签）。
                # 快照里只有"在读数"是真数据，其余没取到就写 0，前端按"未取到"展示。
                read_count = RankingService._read_count_from_item(item)
                book = RankingBook(
                    book_id=f"fanqie_{item.get('id', '')}",
                    rank=item.get("rank", 0),
                    name=clean_name,
                    author=clean_author,
                    category=category,
                    sub_category=clean_last_chapter,
                    words=RankingService._parse_word_count(item.get("wordCount", "0")),
                    status=item.get("status", "连载中"),
                    platform="fanqie",
                    # 真·在读：read_count → popularity → readCount（与 ranking_service 同一优先级）
                    heat=read_count,
                    heat_trend="up" if item.get("rankChange", 0) > 0 else ("down" if item.get("rankChange", 0) < 0 else "stable"),
                    # 快照里没有周点击字段：0 = 没取到，不许再拿在读顶替
                    weekly_clicks=0,
                    # 快照里没有收藏数：0，就是被删掉的 heat//2
                    collection_count=0,
                    # 快照里没有评分：0.0 表示"暂无评分"，不再是 8.0+(20-名次)*0.05
                    rating=0.0,
                    # 只留真实分类标签，不硬塞"热门"
                    tags=json.dumps([category] if category else []),
                    description=clean_desc[:200],
                    cover_url=item.get("coverUrl", ""),
                    rank_type=rank_type,
                    gender=gender,
                )
                books.append(book)
            except Exception as e:
                logger.warning(f"[离线导入] 转换数据失败: {e}")
                continue

        if books:
            await RankingService.save_books(books)
            logger.info(f"[离线导入] 成功导入 {len(books)} 本书到数据库 ({rank_type}/{gender}/{category})，PUA 已解密")
            return len(books)
        return 0
    except Exception as e:
        logger.error(f"[离线导入] 导入失败: {e}")
        return 0


async def _get_fanqie_short_story_ranking(
    category: Optional[str], limit: int, offset: int
) -> RankingResponse:
    """番茄 App 短故事频道（真实上游 new_category/book_list，gender=1、genre=8）。"""
    from app.services.fanqie_short_story import (
        DEFAULT_SHORT_STORY_CATEGORY,
        SHORT_STORY_CATEGORY_IDS,
        SHORT_STORY_GENDER,
        SHORT_STORY_RANK_TYPE,
        sync_short_story_channel,
    )

    cat = str(category or "").strip()
    if cat in ("", "全部分类", "全部"):
        cat = DEFAULT_SHORT_STORY_CATEGORY
    if cat not in SHORT_STORY_CATEGORY_IDS:
        return RankingResponse(
            platform="fanqie",
            rankType=SHORT_STORY_RANK_TYPE,
            books=[],
            total=0,
            errorHint="该短故事分类暂时没有数据，请切换其他分类",
            **_freshness(None, source="empty"),
        )

    # 首访（offset=0）实时拉上游；分页只读库，避免每次翻页都打上游
    if offset == 0:
        try:
            await sync_short_story_channel(cat, limit=100)
        except Exception as exc:
            logger.warning(f"[短故事] 实时同步失败: {exc}")

    try:
        books = await RankingService.get_books(
            platform="fanqie",
            rank_type=SHORT_STORY_RANK_TYPE,
            gender=SHORT_STORY_GENDER,
            category=cat,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:
        logger.warning(f"[短故事] 查询失败: {exc}")
        books = []

    if books:
        book_responses = _safe_convert_books(books)
        fresh_flag, fresh_as_of = _freshness_of(books)
        # 分页需要真实总数：若只回传本页长度，前端「加载更多」永远判定没有下一页
        try:
            total_count = await RankingService.get_books_global_count(
                "fanqie", SHORT_STORY_RANK_TYPE, SHORT_STORY_GENDER, cat
            )
        except Exception as exc:
            logger.warning(f"[短故事] 统计分类总数失败: {exc}")
            total_count = 0
        return RankingResponse(
            platform="fanqie",
            rankType=SHORT_STORY_RANK_TYPE,
            books=book_responses,
            total=total_count or len(book_responses),
            isFresh=fresh_flag,
            dataAsOf=fresh_as_of,
            **build_freshness(fresh_as_of, source="fanqie_app_short"),
        )

    return RankingResponse(
        platform="fanqie",
        rankType=SHORT_STORY_RANK_TYPE,
        books=[],
        total=0,
        errorHint="短故事频道暂时没有数据，请稍后再试",
        **_freshness(None, source="empty"),
    )


@router.get("/fanqie", response_model=RankingResponse)
async def get_fanqie_ranking(
    rank_type: str = Query("阅读榜", description="榜单类型: 阅读榜, 新书榜, 短故事"),
    gender: str = Query("male", description="性别频道: male=男频, female=女频, short=短故事"),
    category: Optional[str] = Query(None, description="分类名称，为空时返回跨分类全局混合排行"),
    limit: int = Query(30, ge=1, le=600, description="每页数量"),
    offset: int = Query(0, ge=0, description="偏移量"),
    background_tasks: BackgroundTasks = None,
):
    """
    获取番茄小说榜单数据（只读真实落库快照，严禁离线静态兜底/编造）

    category 为空时 → 跨分类全局混合排行（按热度 DESC 排序）
    category 有值时 → 按分类精确查询

    短故事频道（rank_type=短故事 / gender=short）走 App 端
    new_category/book_list 真实接口，category 为空时默认「婚姻家庭」。

    读管线：
    1. SQLite 有这一榜 → 毫秒级返回；过期明示 stale/stale_snapshot + 真实
       snapshot_at，不藏成空榜（刷新走调度探测/页面自动同步/手动同步）
    2. 库里真没有这一榜 → 首页实时抓取一次并入库返回
    3. 仍抓不到 → 如实返回空列表 + no_snapshot（绝不用离线 JSON 冒充）
    """
    import logging
    logger = logging.getLogger(__name__)

    if rank_type == "短故事" or gender == "short":
        return await _get_fanqie_short_story_ranking(category, limit, offset)

    # ===== 参数规范化 =====
    if rank_type not in ("阅读榜", "新书榜", "完本榜"):
        rank_type = "阅读榜"

    # 性别自动推导（Gender Auto-Inference）
    # 仅当前端未显式传递 gender 时才自动推导
    # 科幻末世/游戏体育/悬疑脑洞 同时存在于男频和女频，不能仅凭分类名推导
    FEMALE_ONLY_CATEGORIES = {
        '古风世情', '女频衍生', '玄幻言情',
        '种田', '年代', '现言脑洞', '宫斗宅斗',
        '古言脑洞', '快穿', '青春甜宠', '星光璀璨', '女频悬疑',
        '职场婚恋', '豪门总裁', '民国言情',
    }
    # 频道缺省推导：前端未传/传了非法值时，按分类白名单推导（女频白名单→female，
    # 其余→male）。schema CHECK 目前只收 male/female，all/mixed 待 P1 账本迁移后扩展。
    if not gender or gender not in ('male', 'female'):
        if category and category in FEMALE_ONLY_CATEGORIES:
            gender = "female"
        else:
            gender = "male"

    # ===== 跨分类 vs 按分类查询分支 =====
    is_global = not category  # category 为空时走全局排行
    offset_val = offset if isinstance(offset, int) else 0
    limit_val = limit if isinstance(limit, int) else 30

    async def _query_fanqie_db_books():
        if is_global:
            rows = await RankingService.get_books_global(
                platform="fanqie", rank_type=rank_type,
                gender=gender, limit=limit_val, offset=offset_val,
            )
            total_cnt = await RankingService.get_books_global_count(
                platform="fanqie", rank_type=rank_type, gender=gender,
            )
            return rows, total_cnt
        rows = await RankingService.get_books(
            platform="fanqie", rank_type=rank_type,
            gender=gender, category=category, limit=limit_val, offset=offset_val,
        )
        total_cnt = await RankingService.get_books_global_count(
            platform="fanqie", rank_type=rank_type, gender=gender, category=category,
        )
        return rows, total_cnt or (len(rows) if rows else 0)

    def _db_response(db_books, total_count, *, source="sqlite"):
        book_responses = _safe_convert_books(db_books)
        fresh_flag, fresh_as_of = _freshness_of(db_books)
        return RankingResponse(
            platform="fanqie", rankType=rank_type,
            books=book_responses,
            total=total_count if total_count else len(book_responses),
            isFresh=fresh_flag, dataAsOf=fresh_as_of,
            **_freshness(fresh_as_of, source=source),
        )

    # ===== 先读库（与 market-cognition 同库同口径）：库里有书就返回，
    # 过期只明示 stale/stale_snapshot，不许把已有快照说成 no_snapshot 空榜。
    # 刷新走同步通道（调度探测 / 页面自动同步 / 手动同步），读接口不再
    # 每次首页都现抓、抓失败就把 1903 本已有数据藏成空榜（质量环 P0-3）。
    try:
        db_books, total_count = await _query_fanqie_db_books()
    except Exception as e:
        logger.warning(f"[榜单读取] 查询失败: {e}")
        db_books, total_count = [], 0
    if db_books:
        return _db_response(db_books, total_count)
    if total_count:
        # 榜在库里、只是 offset 翻过了尾：如实回空页+真实 total，
        # 不许谎报「本地还没有这一榜的快照，实时抓取也未成功」。
        return RankingResponse(
            platform="fanqie", rankType=rank_type, books=[], total=total_count,
            isFresh=False, dataAsOf=None, **_freshness(None, source="sqlite"),
        )

    # ===== 库里真没有这一榜：首页现抓一次，抓到落库再读；仍空才报空 =====
    if offset_val == 0:
        crawl_category = category if not is_global else ("古言脑洞" if gender == "female" else "玄幻脑洞")
        logger.info(f"[实时抓取] 本地无此榜，实时抓取番茄榜单: {rank_type}/{gender}/{crawl_category}")
        try:
            sync_result = await RankingService.sync_with_playwright(
                platform="fanqie", rank_type=rank_type,
                gender=gender, category=crawl_category,
            )
            if sync_result.get("success"):
                db_books, total_count = await _query_fanqie_db_books()
                if db_books:
                    return _db_response(db_books, total_count, source="live_crawl")
            else:
                logger.warning(f"[实时抓取] 失败: {sync_result.get('message', '未知错误')}")
        except Exception as e:
            logger.warning(f"[实时抓取] 异常: {e}")

    return RankingResponse(
        platform="fanqie", rankType=rank_type,
        books=[], total=0,
        errorHint="本地还没有这一榜的快照，实时抓取也未成功；请稍后点同步重试",
        **_freshness(None, source="empty"),
    )


_PROXY_IMAGE_CLIENT: Optional[httpx.AsyncClient] = None


def _get_proxy_image_client() -> httpx.AsyncClient:
    global _PROXY_IMAGE_CLIENT
    if _PROXY_IMAGE_CLIENT is None or _PROXY_IMAGE_CLIENT.is_closed:
        _PROXY_IMAGE_CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=8.0),
            follow_redirects=True,
            trust_env=True,
            http2=False,
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
        )
    return _PROXY_IMAGE_CLIENT


def _covers_cache_root() -> Path:
    from app.core import paths as _paths
    d = _paths.DATA_DIR / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


@router.get("/cover/{book_id}")
async def get_book_cover(book_id: str):
    """V26.8: 返回本地缓存的封面图（统一落盘在 LIZUI_DATA_DIR/covers，升级不丢失）"""
    from fastapi.responses import Response
    cover_path = _covers_cache_root() / f"{book_id}.jpg"
    if not cover_path.exists():
        legacy_path = Path(__file__).resolve().parent.parent.parent / "data" / "covers" / f"{book_id}.jpg"
        if legacy_path.exists():
            cover_path = legacy_path
        else:
            raise HTTPException(status_code=404, detail="封面未缓存")
    return Response(
        content=cover_path.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=604800"},
    )


@router.get("/proxy-image")
async def proxy_image(url: str = Query(..., description="要代理的图片URL")):
    """代理六大平台封面与头像图片请求：自动补全协议、匹配 Referer、连接池复用 + 本地持久化磁盘缓存。"""
    import hashlib
    import re
    from urllib.parse import urlparse

    clean_url = (url or "").strip()
    if clean_url.startswith("//"):
        clean_url = "https:" + clean_url
    # 旧榜单/旧缓存里的 p6-tt.bytecdn.cn 封面实测 403，统一换成可直连的 byteimg。
    if "bytecdn.cn" in clean_url:
        clean_url = re.sub(r"^https?://[^/]*bytecdn\.cn", "https://p6-novel.byteimg.com", clean_url)
        if "~tplv-" in clean_url:
            clean_url = clean_url.split("~tplv-")[0] + "~tplv-noop.image"

    if not re.match(
        r'^https?://[a-z0-9.-]*(?:'
        r'fanqienovel\.com|fqnovelpic\.com|toutiaoimg\.com|byteimg\.com|'
        r'qimao\.com|wtzw\.com|'
        r'yuewen\.com|qidian\.com|qpic\.cn|'
        r'faloo\.com|'
        r'jjwxc\.net|jjwxc\.com|'
        r'zhimg\.com|zhihu\.com'
        r')(?::\d+)?/',
        clean_url,
        re.IGNORECASE,
    ):
        raise HTTPException(status_code=403, detail="不允许代理此域名")

    # 1. 优先命中本地持久化磁盘缓存（毫秒级返回，且防番茄等签名 URL 过期变 403）
    cache_dir = _covers_cache_root() / "proxy"
    cache_dir.mkdir(parents=True, exist_ok=True)
    # 番茄签名链接去 query 后作为稳定键，其余平台按完整 URL 哈希
    parsed_u = urlparse(clean_url)
    host = (parsed_u.hostname or "").lower()
    stable_key = (
        f"{parsed_u.scheme}://{host}{parsed_u.path}"
        if host.endswith(("fanqienovel.com", "fqnovelpic.com", "toutiaoimg.com", "byteimg.com"))
        else clean_url
    )
    digest = hashlib.sha1(stable_key.encode("utf-8")).hexdigest()
    bin_path = cache_dir / f"{digest}.bin"
    ct_path = cache_dir / f"{digest}.ct"
    if bin_path.is_file() and bin_path.stat().st_size > 200:
        try:
            cached_ct = ct_path.read_text(encoding="utf-8").strip() if ct_path.is_file() else "image/jpeg"
            return Response(
                content=bin_path.read_bytes(),
                media_type=cached_ct or "image/jpeg",
                headers={"Cache-Control": "public, max-age=604800"},
            )
        except OSError as read_err:
            logger.debug(f"[proxy-image] 读取封面磁盘缓存失败，回源重取: {read_err}")

    if host.endswith(("qimao.com", "wtzw.com")):
        referer = "https://www.qimao.com/"
    elif host.endswith(("yuewen.com", "qidian.com", "qpic.cn")):
        referer = "https://www.qidian.com/"
    elif host.endswith("faloo.com"):
        referer = "https://b.faloo.com/"
    elif host.endswith(("jjwxc.net", "jjwxc.com")):
        referer = "https://www.jjwxc.net/"
    elif host.endswith(("zhimg.com", "zhihu.com")):
        referer = "https://www.zhihu.com/"
    else:
        referer = "https://fanqienovel.com/"

    base_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    is_fanqie_private = host.endswith("fanqienovel.com") and "private" in host
    fq_cookies: Optional[dict] = None
    if host.endswith("fanqienovel.com"):
        try:
            from app.services.cookie_manager import cookie_manager
            raw_ck = cookie_manager.load_cookies() or {}
            fq_cookies = {k: str(v) for k, v in raw_ck.items() if v} or None
        except Exception as ck_err:
            logger.debug(f"[proxy-image] 读取番茄 Cookie 跳过: {ck_err}")

    if is_fanqie_private:
        header_attempts = [
            {"Referer": "https://fanqienovel.com/main/writer/", "User-Agent": base_ua, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
            {"Referer": "https://fanqienovel.com/", "User-Agent": base_ua, "Accept": "image/*,*/*;q=0.8"},
        ]
    else:
        header_attempts = [
            {"Referer": referer, "User-Agent": base_ua, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
            {"User-Agent": base_ua, "Accept": "image/*,*/*;q=0.8"},
        ]

    last_status = 502
    last_exc: Optional[Exception] = None
    client = _get_proxy_image_client()
    for hdrs in header_attempts:
        try:
            resp = await client.get(clean_url, headers=hdrs, cookies=fq_cookies if is_fanqie_private else None)
            if resp.status_code == 403 and fq_cookies and not is_fanqie_private:
                resp = await client.get(
                    clean_url,
                    headers={**hdrs, "Referer": "https://fanqienovel.com/main/writer/"},
                    cookies=fq_cookies,
                )
            if resp.status_code == 200 and len(resp.content) > 200:
                media_type = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
                if not media_type.startswith("image/"):
                    media_type = "image/jpeg"
                try:
                    tmp_bin = cache_dir / f"{digest}.tmp"
                    tmp_bin.write_bytes(resp.content)
                    os.replace(tmp_bin, bin_path)
                    ct_path.write_text(media_type, encoding="utf-8")
                except OSError as cache_err:
                    logger.debug(f"[proxy-image] 写入封面磁盘缓存失败: {cache_err}")
                return Response(
                    content=resp.content,
                    media_type=media_type,
                    headers={"Cache-Control": "public, max-age=604800"},
                )
            last_status = resp.status_code
        except Exception as e:
            last_exc = e

    if isinstance(last_exc, httpx.TimeoutException):
        raise HTTPException(status_code=504, detail="图片请求超时")
    if last_exc is not None and last_status == 502:
        raise HTTPException(status_code=500, detail=f"代理失败: {str(last_exc)}")
    raise HTTPException(status_code=last_status, detail="图片获取失败")


# ============ 历史榜单存档机制 ============

HISTORY_DIR = Path(__file__).resolve().parent.parent.parent / "cache" / "ranking_history"
PREDICTIONS_DIR = Path(__file__).resolve().parent.parent.parent / "cache" / "predictions"


def _get_history_path(platform: str, rank_type: str, gender: str, category: str, date_str: str) -> Path:
    """根据参数和日期生成历史存档路径: history/2026-05/fanqie_阅读榜_male_玄幻脑洞_2026-05-20.json"""
    dt = datetime.fromisoformat(date_str) if isinstance(date_str, str) else date_str
    month_dir = HISTORY_DIR / dt.strftime("%Y-%m")
    key = f"{platform}_{rank_type}_{gender}_{category}_{dt.strftime('%Y-%m-%d')}"
    return month_dir / f"{key}.json"


FABRICATED_HOT_TAG = "热门"


def _clean_book_tags(raw_tags) -> list:
    """只保留真实分类标签：去掉硬塞的「热门」。

    T-100：「热门」不是平台给的分类，是多条通道（crawler_simple 与本模块）
    给每本书统一塞进去的空话。前端的热度徽章是按在读分布现算的
    （MarketRadar，前 5% 爆款 / 前 20% 热门），不依赖标签里有没有这三个字。
    """
    cleaned: list = []
    for tag in (raw_tags or []):
        text = str(tag).strip()
        if text and text != FABRICATED_HOT_TAG and text not in cleaned:
            cleaned.append(text)
    return cleaned


def _format_readers(book: dict) -> str:
    """把真·在读人数拼成提示词片段；取不到就说"未取到"，不塞 0 让模型自己编。

    T-100：平台榜单接口不给周点击，只有读在（heat）。提示词里既不许写
    "周点击"，也不许把缺失当成 0——0 会被模型读成"这本书本期没人看"。
    """
    readers = book.get("heat")
    if isinstance(readers, (int, float)) and readers > 0:
        return f"在读: {int(readers)}"
    return "在读: 未取到"


def _snapshot_entry(book, extra: Optional[dict] = None) -> dict:
    """构造一条历史快照记录。趋势图与 AI 提示词都只认这一份口径。

    T-100：weeklyClicks 恒为 None —— 平台排名接口不提供"周点击"这个数，
    旧版把 heat（在读数）写进 weeklyClicks，趋势曲线和 AI 判断全被带偏。
    None = 未知；0 会被读成"本期零点击"，所以不用 0 冒充。
    """
    tags = book.tags or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except (json.JSONDecodeError, TypeError, ValueError):
            tags = []
    entry = {
        "name": _decrypt_pua_text(book.name or ""),
        "author": _decrypt_pua_text(book.author or ""),
        "weeklyClicks": None,
        "heat": book.heat or 0,
        "collectionCount": book.collection_count or 0,
        "tags": [_decrypt_pua_text(str(t)) for t in tags if t],
        "rank": book.rank or 0,
    }
    if extra:
        entry.update(extra)
    return entry


def _save_to_history(platform: str, rank_type: str, gender: str, category: str, books_data: list):
    """将榜单数据保存到历史存档。

    T-100 快照口径（很重要，下游趋势图与 AI 提示词都读这份）：
    * weeklyClicks 恒为 None —— 平台排名接口不提供"周点击"这个数，
      旧版写 rb.heat 是把在读人数当周点击，趋势图与 AI 都被它误导过。
      None 表示"未知"，不是 0 次点击。
    * heat 才是真·在读人数（接口 read_count / popularity）。
    """
    today = datetime.now()
    history_path = _get_history_path(platform, rank_type, gender, category, today.isoformat())
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_data = {
        "date": today.strftime("%Y-%m-%d"),
        "cached_at": today.isoformat(),
        "platform": platform,
        "rankType": rank_type,
        "gender": gender,
        "category": category,
        "books": books_data,
        "total": len(books_data),
    }
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(history_data, f, ensure_ascii=False, indent=2)
    return history_path


def _normalize_snapshot_category(category: Optional[str]) -> str:
    """将全站口径（空串 / 全部分类 / 全部）统一归一为空串，用于快照查询。"""
    raw = str(category or "").strip()
    return "" if raw in ("全部分类", "全部") else raw


def _normalize_snapshot_gender(platform: str, gender: Optional[str]) -> str:
    """与 sync_service 落表口径对齐：晋江固定 female，短故事映射 mixed，未知频道按平台默认值回落。"""
    from app.services.ranking_sources.registry import normalize_platform_id

    norm_plat = normalize_platform_id(platform)
    g = str(gender or "").strip().lower()
    # 短故事：ranking_books 用 gender='short'，但 daily_ranking_snapshots 的
    # channel CHECK 只允许 male/female/all/mixed，落库时统一写 mixed。
    if g == "short":
        return "mixed"
    if g in ("mixed", "all"):
        return g
    if norm_plat == "jjwxc":
        return "female"
    if g in ("male", "female"):
        return g
    return "female" if norm_plat in ("zhihu_yanyan",) else "male"


_SNAPSHOT_DB_BOOKS_SQL = """
    SELECT s.title, s.author_name, s.synopsis, s.tags, s.current_rank,
           rb.heat, rb.words, rb.collection_count, s.category_name
    FROM daily_ranking_snapshots s
    LEFT JOIN ranking_books rb
      ON rb.book_id = s.book_id AND rb.platform = s.platform
     AND rb.gender = CASE WHEN s.board_name = '短故事' THEN 'short' ELSE s.channel END AND rb.rank_type = s.board_name
     AND rb.category = s.category_name
    WHERE s.snapshot_date = ? AND s.platform = ? AND s.channel = ?
      AND s.board_name = ? AND s.category_name = ?
    ORDER BY s.current_rank ASC
    LIMIT 60
"""

_SNAPSHOT_DB_BOOKS_GLOBAL_SQL = """
    SELECT s.title, s.author_name, s.synopsis, s.tags, s.current_rank,
           rb.heat, rb.words, rb.collection_count, s.category_name
    FROM daily_ranking_snapshots s
    LEFT JOIN ranking_books rb
      ON rb.book_id = s.book_id AND rb.platform = s.platform
     AND rb.gender = CASE WHEN s.board_name = '短故事' THEN 'short' ELSE s.channel END AND rb.rank_type = s.board_name
     AND (rb.category = s.category_name OR (s.category_name = '未分类' AND rb.category = ''))
    WHERE s.snapshot_date = ? AND s.platform = ? AND s.channel = ?
      AND s.board_name = ?
    ORDER BY s.current_rank ASC
    LIMIT 60
"""


def _connect_snapshot_db():
    """只读打开 crawler.db（与 commercial_benchmark 同一个既有做法）。

    历史存档 helper 是同步函数、被 12 个 await 点调用，改成 async 会牵动
    整个趋势链路；这里只做一条只读查询，用同步连接最省事且不引入写竞争。
    """
    from app.core.paths import CRAWLER_DB_PATH
    path = str(CRAWLER_DB_PATH).replace("\\", "/")
    return sqlite3.connect("file:%s?mode=ro" % path, uri=True)


def _snapshot_row_to_book(row) -> dict:
    """daily_ranking_snapshots 一行 → 与历史存档同形的一条书。

    字段口径与 _snapshot_entry 对齐：weeklyClicks 恒 None（平台不给周点击，
    0 会被读成"本期零点击"）；heat 取 ranking_books 的真·在读数，取不到才算 0。
    """
    title, author, synopsis, tags_raw, rank, heat, words, collections, *rest = row
    category_name = rest[0] if rest else None
    try:
        tags = json.loads(tags_raw) if tags_raw else []
    except (json.JSONDecodeError, TypeError, ValueError):
        tags = []
    return {
        "name": _decrypt_pua_text(title or ""),
        "author": _decrypt_pua_text(author or ""),
        "weeklyClicks": None,
        "heat": int(heat or 0),
        "collectionCount": int(collections or 0),
        "words": int(words or 0),
        "tags": [_decrypt_pua_text(str(t)) for t in tags if t],
        "rank": int(rank or 0),
        "description": _decrypt_pua_text(synopsis or ""),
        # 增量字段：AI 解读书籍行与题材归因需要题材；旧存档无此键不受影响
        "category": _decrypt_pua_text(category_name or ""),
    }


def _read_snapshot_from_db(
    platform: str, rank_type: str, gender: str, category: str, date_str: str
) -> Optional[dict]:
    """从 daily_ranking_snapshots 读某天某榜（同步落表的快照）。读不到 → None。

    T-238：趋势接口原来只认 cache/ranking_history/*.json 文件，而同步
    落的快照在 daily_ranking_snapshots 表里 ⇒ 有快照也报"没有快照"。
    """
    from app.services.ranking_sources.registry import normalize_platform_id

    norm_platform = normalize_platform_id(platform)
    norm_category = _normalize_snapshot_category(category)
    norm_gender = _normalize_snapshot_gender(norm_platform, gender)
    try:
        con = _connect_snapshot_db()
    except Exception as exc:
        logger.warning(f"[历史存档] 打开快照库失败（按无快照处理）: {exc}")
        return None
    try:
        if norm_category:
            rows = con.execute(
                _SNAPSHOT_DB_BOOKS_SQL,
                (date_str, norm_platform, norm_gender, rank_type, norm_category),
            ).fetchall()
            meta = con.execute(
                "SELECT MAX(COALESCE(fetched_at, snapshot_at)) FROM daily_ranking_snapshots "
                "WHERE snapshot_date=? AND platform=? AND channel=? AND board_name=? AND category_name=?",
                (date_str, norm_platform, norm_gender, rank_type, norm_category),
            ).fetchone()
        else:
            rows = con.execute(
                _SNAPSHOT_DB_BOOKS_GLOBAL_SQL,
                (date_str, norm_platform, norm_gender, rank_type),
            ).fetchall()
            meta = con.execute(
                "SELECT MAX(COALESCE(fetched_at, snapshot_at)) FROM daily_ranking_snapshots "
                "WHERE snapshot_date=? AND platform=? AND channel=? AND board_name=?",
                (date_str, norm_platform, norm_gender, rank_type),
            ).fetchone()
    except sqlite3.Error as exc:
        logger.warning(f"[历史存档] 读快照表失败（按无快照处理）: {exc}")
        return None
    finally:
        con.close()
    if not rows:
        return None
    cached_at = (meta[0] if meta else None) or f"{date_str}T00:00:00"
    return {
        "date": date_str,
        "cached_at": cached_at,
        "platform": norm_platform,
        "rankType": rank_type,
        "gender": norm_gender,
        "category": norm_category,
        "books": [_snapshot_row_to_book(row) for row in rows],
        "total": len(rows),
        "source": "daily_snapshot_db",
    }


def _list_snapshot_db_dates(
    platform: str, rank_type: str, gender: str, category: str, days: int = 30
) -> list:
    """快照表里最近 days 天有行的日期（升/降序由调用方决定）。"""
    from app.services.ranking_sources.registry import normalize_platform_id

    norm_platform = normalize_platform_id(platform)
    norm_category = _normalize_snapshot_category(category)
    norm_gender = _normalize_snapshot_gender(norm_platform, gender)
    since = (datetime.now() - timedelta(days=max(int(days), 1))).strftime("%Y-%m-%d")
    try:
        con = _connect_snapshot_db()
    except Exception as exc:
        logger.warning(f"[历史存档] 打开快照库失败（按无快照处理）: {exc}")
        return []
    try:
        # category 为空（含「全部分类」/「全部」）= 跨分类全局口径，不加分类过滤
        if norm_category:
            rows = con.execute(
                "SELECT DISTINCT snapshot_date FROM daily_ranking_snapshots "
                "WHERE platform=? AND channel=? AND board_name=? AND category_name=? "
                "AND snapshot_date >= ?",
                (norm_platform, norm_gender, rank_type, norm_category, since),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT DISTINCT snapshot_date FROM daily_ranking_snapshots "
                "WHERE platform=? AND channel=? AND board_name=? AND snapshot_date >= ?",
                (norm_platform, norm_gender, rank_type, since),
            ).fetchall()
    except sqlite3.Error as exc:
        logger.warning(f"[历史存档] 读快照日期失败（按无快照处理）: {exc}")
        return []
    finally:
        con.close()
    return [str(r[0])[:10] for r in rows if r and r[0]]


def _read_history(platform: str, rank_type: str, gender: str, category: str, date_str: str) -> Optional[dict]:
    """读取指定日期的历史榜单数据（JSON 存档优先，没有就用同步落表的快照）。"""
    history_path = _get_history_path(platform, rank_type, gender, category, date_str)
    if history_path.exists():
        try:
            with open(history_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, ValueError, KeyError):
            return None
    return _read_snapshot_from_db(platform, rank_type, gender, category, date_str)


def _list_history_dates(platform: str, rank_type: str, gender: str, category: str, days: int = 30) -> list:
    """列出最近N天内有存档的日期列表（JSON 存档 ∪ 同步落表的快照）"""
    dates = []
    today = datetime.now()
    for i in range(days):
        dt = today - timedelta(days=i)
        date_str = dt.strftime("%Y-%m-%d")
        history_path = _get_history_path(platform, rank_type, gender, category, date_str)
        if history_path.exists():
            dates.append(date_str)
    for date_str in _list_snapshot_db_dates(platform, rank_type, gender, category, days):
        if date_str not in dates:
            dates.append(date_str)
    return sorted(dates, reverse=True)


# ============ 历史榜单查询 + 趋势分析 API ============

@router.get("/history/dates")
async def get_history_dates(
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
    days: int = Query(30, description="查询最近多少天的历史"),
):
    """获取有历史存档的日期列表"""
    gender = _normalize_snapshot_gender(platform, gender)
    category = _normalize_snapshot_category(category)
    dates = _list_history_dates(platform, rank_type, gender, category, days)
    return {"dates": dates, "total": len(dates)}


@router.get("/history/{date_str}")
async def get_history_ranking(
    date_str: str,
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
):
    """获取指定日期的历史榜单数据"""
    gender = _normalize_snapshot_gender(platform, gender)
    category = _normalize_snapshot_category(category)
    data = _read_history(platform, rank_type, gender, category, date_str)
    if data is None:
        raise HTTPException(status_code=404, detail=f"未找到 {date_str} 的历史数据")
    return {
        "date": data["date"],
        "platform": data["platform"],
        "rankType": data["rankType"],
        "gender": data["gender"],
        "category": data["category"],
        "books": data["books"],
        "total": data["total"],
    }


@router.get("/trend-analysis")
async def get_trend_analysis(
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
    period: int = Query(7, description="分析周期天数: 7 或 30"),
):
    """
    获取趋势分析数据

    - 分析最近 period 天的历史榜单数据
    - 统计题材标签变化、新上榜/落榜书籍、热度变化趋势
    - 基于历史数据生成简单的趋势预测
    """
    import logging
    logger = logging.getLogger(__name__)

    gender = _normalize_snapshot_gender(platform, gender)
    category = _normalize_snapshot_category(category)
    dates = _list_history_dates(platform, rank_type, gender, category, period)
    _newest_snapshot = None
    if dates:
        _newest_snapshot = (_read_history(platform, rank_type, gender, category, sorted(dates, reverse=True)[0]) or {}).get("cached_at")
    if len(dates) < 2:
        return {
            "period": period,
            "available_dates": dates,
            "message": f"历史数据不足（仅有{len(dates)}天），至少需要2天数据才能进行趋势分析",
            "daily_stats": [],
            "trend_summary": None,
            "prediction": None,
            **_freshness(_newest_snapshot, source="daily_snapshot"),
        }

    # 收集每日统计数据
    daily_stats = []
    all_tags: Dict[str, int] = {}
    all_book_names: set = set()

    for date_str in sorted(dates, reverse=True):
        data = _read_history(platform, rank_type, gender, category, date_str)
        if data is None:
            continue
        books = data.get("books", [])
        tags: Dict[str, int] = {}
        # T-100：平台排名接口不给周点击。旧快照里的 weeklyClicks 是"在读人数"冒充的，
        # 所以这里不再累加它——没有数据就如实报 None，不拿 0 冒充"零点击"。
        total_clicks = None
        total_collections = 0
        total_words = 0
        book_names = set()

        for b in books:
            book_names.add(b.get("name", ""))
            all_book_names.add(b.get("name", ""))
            total_collections += b.get("collectionCount", 0) or 0
            total_words += b.get("words", 0) or 0
            for t in (b.get("tags") or []):
                tags[t] = tags.get(t, 0) + 1
                all_tags[t] = all_tags.get(t, 0) + 1

        daily_stats.append({
            "date": date_str,
            "book_count": len(books),
            "total_clicks": total_clicks,
            "total_collections": total_collections,
            "avg_words": round(total_words / max(len(books), 1)),
            "top_tags": sorted(tags.items(), key=lambda x: x[1], reverse=True)[:5],
            "book_names": list(book_names),
        })

    # 趋势总结
    if len(daily_stats) >= 2:
        latest = daily_stats[0]
        earliest = daily_stats[-1]
        # T-100：没有周点击数据就没有"点击变化"，None 让前端整块不画
        clicks_change = None
        collections_change = latest["total_collections"] - earliest["total_collections"]

        # 找出变化最大的标签
        latest_tags = dict(latest["top_tags"])
        earliest_tags = dict(earliest["top_tags"])
        trending_up = []
        trending_down = []
        for tag in set(list(latest_tags.keys()) + list(earliest_tags.keys())):
            diff = latest_tags.get(tag, 0) - earliest_tags.get(tag, 0)
            if diff > 0:
                trending_up.append({"tag": tag, "change": diff})
            elif diff < 0:
                trending_down.append({"tag": tag, "change": diff})
        trending_up.sort(key=lambda x: x["change"], reverse=True)
        trending_down.sort(key=lambda x: x["change"])

        trend_summary = {
            "period_days": len(daily_stats),
            "clicks_change": clicks_change,
            "collections_change": collections_change,
            "trending_up_tags": trending_up[:5],
            "trending_down_tags": trending_down[:5],
            "top_tags_overall": sorted(all_tags.items(), key=lambda x: x[1], reverse=True)[:10],
        }

        # 简单预测：基于趋势方向外推
        avg_daily_collections_change = collections_change / max(len(daily_stats) - 1, 1)
        prediction = {
            "next_period_days": period,
            # T-100：无周点击历史 → 不外推点击数（None 而 0）
            "predicted_clicks_change": None,
            "predicted_collections_change": round(avg_daily_collections_change * period),
            "trending_tags": [t["tag"] for t in trending_up[:3]],
            "declining_tags": [t["tag"] for t in trending_down[:3]],
            "confidence": "low" if len(daily_stats) < 5 else "medium",
            "note": "预测基于历史数据线性外推，实际市场受多种因素影响，仅供参考",
        }

        # 自动保存预测记录
        try:
            _save_prediction(platform, rank_type, gender, category, {
                "period": period,
                "prediction": prediction,
            })
        except Exception as pred_err:
            logger.warning(f"预测记录保存失败（不影响主流程）: {str(pred_err)}")
    else:
        trend_summary = None
        prediction = None

    return {
        "period": period,
        "available_dates": dates,
        "daily_stats": daily_stats,
        "trend_summary": trend_summary,
        "prediction": prediction,
        **_freshness(_newest_snapshot, source="daily_snapshot"),
    }


@router.get("/trend-analysis-ai")
async def get_ai_trend_analysis(
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
):
    """
    AI 大模型真机趋势分析
    从本地快照中提取榜单数据，拼装 Prompt 后调用当前连接的活动模型，
    输出深度 Markdown 行业诊断报告。
    """
    import logging
    logger = logging.getLogger(__name__)

    dates = _list_history_dates(platform, rank_type, gender, category, 7)
    if not dates:
        return {
            "success": True,
            "analysis": f"暂无【{category}】品类的本地榜单快照数据，请先在「AI 扫榜」主页点击【同步每日榜单】同步数据。",
        }

    latest_date = sorted(dates, reverse=True)[0]
    data = _read_history(platform, rank_type, gender, category, latest_date)
    if not data or not data.get("books"):
        return {
            "success": True,
            "analysis": f"最新日期 {latest_date} 无【{category}】品类数据，请重新同步。",
        }

    books = data["books"][:15]
    books_str = "\n".join(
        [f"第{i+1}名: 《{b.get('name', '未知')}》 | 作者: {b.get('author', '未知')} | {_format_readers(b)} | 收藏: {b.get('collectionCount', 0)}"
         for i, b in enumerate(books)]
    )

    tags_counter: Dict[str, int] = {}
    for b in books:
        for t in (b.get("tags") or []):
            tags_counter[t] = tags_counter.get(t, 0) + 1
    top_tags = sorted(tags_counter.items(), key=lambda x: x[1], reverse=True)[:10]
    tags_str = ", ".join([f"{t}({c})" for t, c in top_tags]) if top_tags else "暂无标签数据"

    # 从配置加载自定义扫榜提示词
    from app.core.llm_helper import load_model_config, call_llm
    config = load_model_config()
    custom_system_prompt = config.get("marketAnalysisPrompt", "")

    user_content = f"""请根据以下最新的【{category}】品类榜单数据，进行深度的行业趋势剖析与未来题材预测。

【最新榜单快照 ({latest_date})】
{books_str}

【热门标签分布】
{tags_str}

【分析任务】
1. 热门题材提炼：当前最火爆的情节、金手指或人设是什么？提炼 3-5 个核心趋势。
2. 趋势预测：预测接下来的 1 个月内，该品类哪些细分方向会迎来爆发期？
3. 创作避雷指南：哪些设定或套路已经过度饱和，建议写作者规避？
4. 新人切入建议：如果你是新入行的作者，最推荐的切入点是什么？

请输出一篇结构清晰、可直接用于创作决策参考的 Markdown 行业诊断报告。"""

    try:
        if custom_system_prompt and custom_system_prompt.strip():
            messages = [
                {"role": "system", "content": custom_system_prompt},
                {"role": "user", "content": user_content},
            ]
        else:
            messages = [{"role": "user", "content": user_content}]

        analysis_md = await call_llm(
            messages=messages,
            temperature=0.7,
            max_tokens=2000,
            novel_id="system_market_radar",
            use_cache=True,
        )
        return {"success": True, "analysis": analysis_md}
    except Exception as e:
        logger.warning(f"[趋势分析] LLM 调用失败: {e}")
        return {"success": False, "analysis": f"大模型调用失败: {str(e)[:200]}"}


class CoverPromptRequest(BaseModel):
    name: str = ""
    author: str = ""
    description: str = ""
    tags: List[str] = []
    category: str = ""
    platform: str = "fanqie"


class ImitationRequest(BaseModel):
    name: str = ""
    author: str = ""
    description: str = ""
    tags: List[str] = []
    category: str = ""
    platform: str = "fanqie"
    imitate_type: str = "title"  # title / intro / brainstorm


@router.post("/cover-prompt")
async def create_cover_prompt(req: CoverPromptRequest):
    """把书籍元数据压成可直接投喂图像模型的封面 prompt（不调用图像模型）。"""
    from app.services.cover_prompt_service import generate_cover_prompt_async
    return await generate_cover_prompt_async(req.model_dump())


@router.post("/imitation")
async def create_book_imitation(req: ImitationRequest):
    """
    书籍原生 AI 仿写端点（全量闭环支持）：
    - title: AI 标题仿写（生成 5 个爆款长书名）
    - intro: AI 简介仿写（黄金三章与核心看点结构化简介）
    - brainstorm: AI 脑洞仿写（外挂与反转设定创意）
    """
    from app.core.llm_helper import call_llm
    book_title = req.name.strip()
    category = req.category or "网络小说"
    tags_str = "、".join(req.tags) if req.tags else "热门网文"
    desc = req.description or "暂无详细简介"

    prompt_map = {
        "title": f"""你是资深网文金牌编辑。请针对对标作品《{book_title}》（品类：{category}，标签：{tags_str}）进行【AI 标题仿写】。
简介参考：{desc}
要求：
1. 提炼原书核心爽点与机制，仿写出 5 个极具吸引力、符合网文主流审美的爆款长书名；
2. 书名结构完整（如“开局+机制+暴爽反馈”或“主谓宾完整冲突”），严禁缩写或截断；
3. 输出格式清晰排版，附带一句话核心卖点解析。""",
        "intro": f"""你是资深网文金牌主编。请针对对标作品《{book_title}》（品类：{category}，标签：{tags_str}）进行【AI 简介仿写】。
原书简介：{desc}
要求：
1. 按照网文黄金简介结构仿写：【核心设定/穿越身份】+【觉醒金手指机制】+【首波危机与打脸反击】+【全书核心爽点承诺】；
2. 语言精炼抓人，段落节奏明快，极具点击欲望；
3. 输出 1 份标准格式作品简介。""",
        "brainstorm": f"""你是顶尖网文策划。请针对对标作品《{book_title}》（品类：{category}，标签：{tags_str}）进行【AI 脑洞仿写与裂变】。
原书简介：{desc}
要求：
1. 找出原书的核心外挂机制，进行“反向设想”或“跨界融合”，裂变出 3 个更具新奇感与爽点的脑洞创意；
2. 每个脑洞包含：【书名暂定】、【主角身份】、【核心反常识机制】、【开篇首个暴爽剧情】；
3. 排版规整清晰。""",
    }

    user_prompt = prompt_map.get(req.imitate_type, prompt_map["title"])
    try:
        # 批1B：原调用传 system_prompt/user_prompt，call_llm 根本不收这两个参数，
        # 每次都抛 TypeError 落进模板兜底——仿写从来没真调过模型。改 messages 口径。
        content = await call_llm(
            messages=[
                {"role": "system", "content": "你是一位熟悉番茄、起点、飞卢、晋江、知乎盐言等各大平台调性的网文金牌创意策划。"},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.8,
            max_tokens=1500,
            novel_id="system_market_radar",
        )
        if content and content.strip():
            return {"success": True, "type": req.imitate_type, "content": content.strip()}
    except Exception as exc:
        logger.warning(f"[imitation] LLM 调用失败: {exc}")

    # 批1B：模型失败就明示失败。原实现返回与原书无关的写死模板（物价贬值十亿倍等）
    # 并报 success=True，是假成功；删除整块模板兜底。
    return {
        "success": False,
        "type": req.imitate_type,
        "content": "",
        "error": "AI 仿写失败：模型未返回内容，请检查模型配置后重试（未生成任何仿写结果）",
    }


# ============ 5 大平台题材横向交叉矩阵 (Cross-Platform Matrix) ============

def _get_platforms_latest_timestamps() -> Dict[str, str]:
    """从数据库查询各大平台的最新更新时间戳"""
    platforms = ["fanqie", "qidian", "jinjiang", "feilu", "zongheng"]
    # 展示键 → ranking_books.platform 真值（晋江落库是 jjwxc，飞卢是 faloo）
    platform_aliases = {
        "fanqie": ("fanqie",), "qidian": ("qidian",),
        "jinjiang": ("jjwxc", "jinjiang"), "feilu": ("faloo", "feilu"),
        "zongheng": ("zongheng",),
    }
    result = {}
    # 批1B：查不到更新时间就报 None（未知），原实现填当前时间冒充刚更新。
    now_str = None
    try:
        from app.core.paths import CRAWLER_DB_PATH
        import sqlite3
        # 榜单真源在 crawler.db；旧实现读 novel_assistant.db/app.db，
        # 库里 1903 本也全报 null（质量环 P0-3 同根）。
        db_file = CRAWLER_DB_PATH
        if db_file.exists():
            with sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5.0) as conn:
                cursor = conn.cursor()
                for p in platforms:
                    try:
                        aliases = platform_aliases[p]
                        marks = ",".join("?" for _ in aliases)
                        cursor.execute(
                            f"SELECT MAX(updated_at) FROM ranking_books WHERE platform IN ({marks})",
                            aliases,
                        )
                        row = cursor.fetchone()
                        result[p] = str(row[0]) if row and row[0] else now_str
                    except Exception:
                        result[p] = now_str
        else:
            for p in platforms:
                result[p] = now_str
    except Exception:
        for p in platforms:
            result[p] = now_str
    return result


@router.get("/platform-timestamps")
async def get_ranking_platform_timestamps():
    """获取 5 大平台的最新更新物理时间戳看板（不足 D 闭环）"""
    timestamps = _get_platforms_latest_timestamps()
    return {
        "success": True,
        "timestamps": timestamps,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/cross-platform-ip-entities")
async def get_ranking_cross_platform_ip_entities(
    search: Optional[str] = Query(None, description="可选搜索关键词"),
    match_type: str = Query("all", description="筛选类型: all | exact_book | same_author | concept_ip | multi_board"),
    force: bool = Query(False, description="是否跳过缓存强制重算"),
):
    """
    全网跨平台同 IP 对齐 API：基于本地已同步的真实多平台榜单库实时聚合。
    """
    from app.services.entity_resolution_service import (
        get_cross_platform_ip_entities,
        get_dataset_meta,
        get_entities_diagnostics,
        serialize_entity_camel,
    )
    entities, hot_keywords = get_cross_platform_ip_entities(
        search=search,
        match_type=match_type,
        force=force,
    )
    meta = get_dataset_meta(force=force)
    return {
        "success": True,
        "total": len(entities),
        "entities": [serialize_entity_camel(e) for e in entities],
        "hotKeywords": hot_keywords,
        "diagnostics": get_entities_diagnostics(search, match_type, len(entities)),
        "meta": meta,
        "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/macro-trend")
async def get_ranking_macro_trend(
    period: str = Query("30d", description="时序周期: 7d / 30d / 90d"),
    force: bool = Query(False, description="是否跳过缓存强制重算"),
):
    """
    7~90天 宏观题材大盘走势 API：基于真实榜单与历史快照聚合各题材占比、平台分布与代表作。
    """
    from app.services.entity_resolution_service import (
        get_dataset_meta,
        get_macro_diagnostics,
        get_macro_genre_trends,
        serialize_macro_camel,
    )
    trends = get_macro_genre_trends(period, force=force)
    meta = get_dataset_meta(force=force)
    return {
        "success": True,
        "period": period,
        "trends": [serialize_macro_camel(t) for t in trends],
        "diagnostics": get_macro_diagnostics(len(trends)),
        "meta": meta,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/cross-platform-migration")
async def get_ranking_cross_platform_migration(
    source_platform: str = Query("", description="可选来源平台，如 zhihu_yanyan / qidian / faloo / jjwxc"),
    target_platform: str = Query("", description="可选目标平台，如 fanqie / qimao / qidian"),
    limit: int = Query(24, ge=4, le=60),
):
    """跨平台热梗/题材迁移机会 API：找出来源平台高热而目标平台蓝海空白/早期萌芽的套利机会。"""
    from app.services.entity_resolution_service import (
        get_cross_platform_migration_with_diagnostics,
        get_dataset_meta,
    )

    items, diagnostics = get_cross_platform_migration_with_diagnostics(
        source_platform=source_platform,
        target_platform=target_platform,
        limit=limit,
    )
    meta = get_dataset_meta()
    return {
        "success": True,
        "total": len(items),
        "opportunities": items,
        "diagnostics": diagnostics,
        "meta": meta,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/anti-ban-status")
async def get_anti_ban_status():
    """
    本地无头抓取反爬装甲与公网 IP 防护状态 API (不足 3 闭环)
    监控当前是否有代理隧道配置、各大平台是否处于安全防刷熔断保护期。
    """
    from app.services.browser_sandbox_pool import browser_sandbox_pool
    proxy_url = os.environ.get("LZH_CRAWLER_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    breakers = {}
    default_platforms = ["fanqie", "qidian", "feilu", "jjwxc", "yanyue"]
    for p in default_platforms:
        broken, remaining, reason = browser_sandbox_pool.is_platform_circuit_broken(p)
        if broken:
            breakers[p] = {"remainingSeconds": remaining, "reason": reason}

    return {
        "success": True,
        "proxyTunnelActive": bool(proxy_url),
        "proxyTunnelMasked": (proxy_url[:12] + "...") if proxy_url else "未配置（直连防护）",
        "circuitBreakers": breakers,
        "activeBreakersCount": len(breakers),
        "protectionMode": "代理隧道模式" if proxy_url else "本地动态抖动 + 主动防刷熔断保护",
        "homeIpProtected": True,
        "checkedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }



# ============ 多平台实时无头/抓取同步端点 ============

@router.post("/sync-live-all")
async def trigger_live_sync_all_platforms(
    category: Optional[str] = Query(None, description="分类"),
):
    """
    【不足 D 核心端点：一键全平台协同并发同步】
    协同调度 5 大平台（番茄、起点、飞卢、晋江、盐言）的实时与快照同步，
    返回各平台的同步成果、记录数及最新的物理时间戳。
    """
    results = {}
    sync_platforms = [
        p for p in ["fanqie", "qimao", "qidian", "faloo", "jjwxc", "zhihu_yanyan", "hongguo"]
        if _is_platform_visible(p)
    ]

    async def _sync_single(plat: str):
        try:
            return await trigger_live_sync_endpoint(platform=plat, category=category)
        except Exception as e:
            return {"success": False, "platform": plat, "message": f"同步失败: {e}", "total": 0}

    tasks = [_sync_single(p) for p in sync_platforms]
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)

    succ_platforms = 0
    for plat, outcome in zip(sync_platforms, outcomes):
        if isinstance(outcome, dict):
            results[plat] = outcome
            if outcome.get("success"):
                succ_platforms += 1
        else:
            results[plat] = {"success": False, "platform": plat, "message": str(outcome), "total": 0}

    timestamps = _get_platforms_latest_timestamps()
    now_full = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return {
        "success": succ_platforms > 0,
        "message": f"{succ_platforms}/{len(sync_platforms)} 个平台数据同步完成",
        "timestamp": now_full,
        "results": results,
        "platformTimestamps": timestamps,
        "syncSummary": f"{succ_platforms}/{len(sync_platforms)} 平台数据已成功同步并对齐时间基线",
    }


@router.post("/sync-live/{platform}")
async def trigger_live_sync_endpoint(
    platform: str,
    rank_type: str = Query("热销榜", description="榜单类型"),
    category: Optional[str] = Query(None, description="分类"),
    gender: Optional[str] = Query(None, description="频道: male/female"),
):
    """
    触发指定平台的实时抓取与本地 SQLite / 快照同步。
    番茄走 RankingService.sync_with_playwright，其余五大平台统一走 ranking_sources.sync_source_list。
    """
    from app.services.ranking_sources.registry import get_source, normalize_platform_id
    from app.services.ranking_sources import sync_source_list

    norm_platform = normalize_platform_id(platform)
    if platform not in PLATFORMS and not get_source(norm_platform):
        raise HTTPException(status_code=404, detail=f"不支持的平台: {platform}")

    rank_type_str = rank_type if isinstance(rank_type, str) else "热销榜"
    cat_str = category if isinstance(category, str) else ""

    try:
        if norm_platform == "fanqie":
            from app.services.ranking_service import RankingService
            if rank_type_str == "短故事" or str(gender or "").strip().lower() == "short":
                from app.services.fanqie_short_story import sync_short_story_channel

                res = await sync_short_story_channel(cat_str or "婚姻家庭", limit=100)
                return {
                    "success": bool(res.get("success")),
                    "platform": platform,
                    "message": res.get("message", "短故事频道已完成同步"),
                    "total": int(res.get("total") or 0),
                    "source": "fanqie_app_short",
                }
            result = await RankingService.sync_with_playwright(
                platform="fanqie",
                rank_type="阅读榜" if "阅读" in rank_type_str else "新书榜",
                gender=gender if gender in ("male", "female") else "male",
                category=cat_str or "玄幻脑洞",
            )
            return {
                "success": bool(result.get("success")),
                "platform": platform,
                "message": result.get("message", "番茄小说已完成同步"),
                "total": result.get("total", 30),
                "source": result.get("source", "playwright_or_db"),
            }
        else:
            # 起点、七猫、飞卢、晋江、知乎盐言：走真实六平台适配器入库 crawler.db
            src_def = get_source(norm_platform) or {}
            lists = src_def.get("lists", [])
            eff_gender = gender if gender in ("male", "female") else (
                "female" if norm_platform in ("jjwxc", "zhihu_yanyan") else "male"
            )
            # 先按请求榜名尝试匹配，否则同步该平台首榜（并在需要时顺手同步前 2 个核心榜）
            first_key = lists[0]["list_key"] if lists else rank_type_str
            try:
                res = await sync_source_list(norm_platform, rank_type_str, eff_gender)
            except Exception:
                res = await sync_source_list(norm_platform, first_key, eff_gender)
            inserted = int(res.get("inserted") or 0)
            plat_name = (PLATFORMS.get(platform) or {}).get("name") or src_def.get("name") or norm_platform
            return {
                "success": inserted > 0,
                "platform": platform,
                "message": f"{plat_name} 已完成实时同步更新（{inserted} 本）",
                "total": inserted,
                "source": "ranking_sources_live",
            }
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"[LiveSync] {platform} 同步遇阻，查询本地缓存: {e}")
        from app.services.ranking_service import RankingService
        cached_count = await RankingService.count_books(platform)
        safe_count = max(0, cached_count)
        return {
            "success": False,
            "platform": platform,
            "message": (
                f"{PLATFORMS[platform]['name']} 实时同步异常，已启用本地缓存（{safe_count} 本）"
                if safe_count > 0
                else f"{PLATFORMS[platform]['name']} 实时同步失败且本地暂无缓存: {e}"
            ),
            "total": safe_count,
            "source": "fallback_cache" if safe_count > 0 else "sync_failed",
        }



async def _ensure_board_snapshot_synced(
    platform: str, rank_type: str, gender: str, category: str
) -> None:
    """首访或快照为空时按需自动同步一次（覆盖番茄 + 五大外部平台，不依赖人工先点同步）。"""
    plat = (platform or "fanqie").strip().lower()
    try:
        if plat == "fanqie":
            if rank_type == "短故事":
                from app.services.fanqie_short_story import sync_short_story_channel

                await sync_short_story_channel(category or "婚姻家庭", limit=100)
                return
            target_cat = category or "传统玄幻"
            await RankingService.sync_with_playwright(
                platform="fanqie", rank_type=rank_type, gender=gender, category=target_cat,
            )
            return
        from app.services.ranking_sources.registry import PLATFORM_SOURCES
        from app.services.ranking_sources import sync_source_list

        source = next((s for s in PLATFORM_SOURCES if s.get("id") == plat), None)
        if not source:
            return
        lists = source.get("lists") or []
        list_key = ""
        for item in lists:
            if item.get("name") == rank_type or item.get("list_key") == rank_type:
                list_key = str(item.get("list_key") or "")
                break
        if not list_key and lists:
            list_key = str(lists[0].get("list_key") or "")
        if list_key:
            eff_gender = gender or ("female" if plat in ("jjwxc", "zhihu_yanyan") else "male")
            await sync_source_list(plat, list_key, eff_gender)
    except Exception as _sync_err:
        logger.warning("[RankingAutoSync] 按需自动同步失败 %s/%s/%s: %s", plat, rank_type, category, _sync_err)


@router.get("/creation-trend")
async def get_creation_trend(
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
    force: bool = Query(False),
    date_str: str = Query("", description="可选：指定历史日期（YYYY-MM-DD）；空=最新"),
    model: str = Query("", description="可选：指定模型ID"),
    provider: str = Query("", description="可选：指定模型Provider"),
):
    """今日创作风向标：榜单快照 → 结构化市场简报（LLM + 确定性兜底 + 文件缓存）。

    与 /trend-analysis-ai 的区别：本接口返回固定 JSON 契约，前端直接渲染卡片，
    不解析 Markdown；LLM 只做归纳，不允许编造榜单外的书。

    T-222：响应必须显式带 available / sample_count / min_sample / unavailable_reason——
    否则前端只能把"加载中 / 没生成"也渲染成"样本不足"（状态撒谎）。
    """
    from app.services.creation_trend_service import build_availability, generate_creation_trend

    category = _normalize_snapshot_category(category)
    gender = _normalize_snapshot_gender(platform, gender)

    # 优先最近 7 天；没有就回退到一年内最新快照；仍为空时按需自动同步一次（覆盖全部 6 平台）
    dates = _list_history_dates(platform, rank_type, gender, category, 7)
    if not dates:
        dates = _list_history_dates(platform, rank_type, gender, category, 365)
    if not dates:
        await _ensure_board_snapshot_synced(platform, rank_type, gender, category)
        dates = _list_history_dates(platform, rank_type, gender, category, 7)
    # 过期快照也要真同步：此前只有完全无快照才同步，有 2 天前旧快照时
    # 重试/重新生成永远拿旧数据，用户看到「数据已过期（无法更新）」。
    # force（手动重试）必同步；自动加载过期时同步一次并冷却 10 分钟防打源。
    _sync_attempted = False
    _sync_error = ""
    if not (date_str and date_str in dates):
        _latest = sorted(dates, reverse=True)[0] if dates else ""
        _stale = True
        if _latest:
            try:
                from datetime import datetime as _dt2
                _stale = (_dt2.now().date() - _dt2.strptime(_latest, "%Y-%m-%d").date()).days >= 1
            except Exception:
                _stale = True
        if _stale:
            import time as _time
            _key = (platform, rank_type, gender, category)
            _now = _time.time()
            _last = _CREATION_TREND_SYNC_AT.get(_key, 0)
            if force or _now - _last >= 600:
                _CREATION_TREND_SYNC_AT[_key] = _now
                _sync_attempted = True
                try:
                    await _ensure_board_snapshot_synced(platform, rank_type, gender, category)
                except Exception as _e:
                    _sync_error = str(_e)
                dates = _list_history_dates(platform, rank_type, gender, category, 365)
    _fallback_data = None
    if not dates:
        # 快照表没有、ranking_books 有当前行（只写书没写快照的批次）→ 用落库行，
        # 不把已有数据说成空语料（质量环 P0-3）。
        _fb_books, _fb_cached = _board_books_from_ranking_books(
            platform, rank_type, gender, category)
        if _fb_books:
            _fallback_data = {"books": _fb_books, "cached_at": _fb_cached}
            dates = [_fb_cached[:10]] if _fb_cached else []
    if not dates and not _fallback_data:
        # 榜上有书却没快照 = 上游取数没拉到；连书都没有 = 这个分类根本没语料。两件事分开说。
        _probe = build_availability(0, category, platform)
        _reason = "upstream_failed" if _probe["sample_count"] > 0 else "empty_corpus"
        return {
            "success": False,
            "message": _board_availability_hint(platform, rank_type, gender, category),
            "source": "empty",
            **build_availability(0, category, platform, reason=_reason),
            **_freshness(None, source="empty"),
        }
    if date_str and date_str in dates:
        latest_date = date_str
    else:
        latest_date = sorted(dates, reverse=True)[0] if dates else ""
    data = _fallback_data or _read_history(platform, rank_type, gender, category, latest_date)
    if data is not None and not isinstance(data, dict):
        return {
            "success": False,
            "message": f"{latest_date} 的【{category or rank_type or '当前榜单'}】榜单存档格式无法识别，请重新同步。",
            "source": "empty",
            **build_availability(0, category, platform, reason="structure_changed"),
            **_freshness(None, source="empty"),
        }
    raw_books = (data or {}).get("books")
    if raw_books is not None and not isinstance(raw_books, list):
        return {
            "success": False,
            "message": f"{latest_date} 的【{category}】榜单存档格式无法识别，请重新同步。",
            "source": "empty",
            **build_availability(0, category, platform, reason="structure_changed"),
            **_freshness(None, source="empty"),
        }
    books = raw_books or []
    if not books:
        # 存档在、书为 0：上游这一期没拉到内容（可重试），不是"样本不足"。
        return {
            "success": False,
            "message": f"最新日期 {latest_date} 无【{category}】品类数据，请重新同步。",
            "source": "empty",
            **build_availability(0, category, platform, reason="upstream_failed"),
            **_freshness(None, source="empty"),
        }
    # 历史快照（<=当前期、最近 14 天内最多 8 期）供硬指标算真趋势；
    # 没有历史时服务层明说样本不足只做截面，不编升降。
    history_snapshots = []
    try:
        from datetime import datetime as _dt, timedelta as _td

        latest_dt = _dt.strptime(latest_date, "%Y-%m-%d")
        hist_dates = [
            d for d in dates
            if d <= latest_date
            and (latest_dt - _dt.strptime(d, "%Y-%m-%d")).days <= 14
        ]
        for hist_date in sorted(hist_dates)[-8:]:
            hist_data = _read_history(platform, rank_type, gender, category, hist_date)
            hist_books = (hist_data or {}).get("books")
            if isinstance(hist_books, list) and hist_books:
                history_snapshots.append({"date": hist_date, "books": hist_books})
    except Exception as _hist_e:
        logger.debug("[CreationTrend] 历史快照收集忽略: %s", _hist_e)
        history_snapshots = []
    result = await generate_creation_trend(
        books,
        platform=platform,
        rank_type=rank_type,
        gender=gender,
        category=category,
        data_as_of=latest_date,
        force=force,
        model=model or None,
        provider=provider or None,
        history_snapshots=history_snapshots,
        snapshot_at=str((data or {}).get("cached_at") or latest_date),
        historical=bool(date_str and date_str in dates),
    )
    # T-203：灵感推荐必须带上"这份榜单是什么时候采的"。snapshot 时间优先取存档里的
    # cached_at（真实抓取时刻），拿不到才退回日期本身（当天 00:00，只会更旧不会更新）。
    freshness = _freshness(
        (data or {}).get("cached_at") or f"{latest_date}T00:00:00",
        source="daily_snapshot",
    )
    if isinstance(result, dict):
        if "available" not in result:
            # 老缓存/兜底路径也要把可用性补齐，前端才有据可依
            result = {**result, **build_availability(len(books), category, platform)}
        # T-225：AI 那一环到底为什么没用上，响应里必须有位置（None = 用上了）
        result.setdefault("ai_unavailable_reason", None)
        result["sync_attempted"] = _sync_attempted
        if _sync_error:
            result["sync_error"] = _sync_error
        # 注意：这份报告自己也有 source（llm/heuristic），新鲜度的 source 是"数据来源"，
        # 不能同名覆盖——否则前端会把"AI 生成"读成"样本不足"。
        freshness = {**freshness, "snapshot_source": freshness["source"]}
        freshness.pop("source", None)
        result = {**result, **freshness}
        if freshness["stale"]:
            # 过期快照生成的推荐不许被读成"今天的最新趋势"：这里给一句可显示的说明，
            # 界面据此标注"基于 X 前的榜单"，措辞由前端按真实时差渲染。
            result["stale_notice"] = f"基于 {latest_date} 的榜单快照"
            result.setdefault("success", True)
    return result


# ============ 预测训练相关函数 ============

def _get_prediction_path(platform: str, rank_type: str, gender: str, category: str, date_str: str) -> Path:
    """获取预测记录文件路径"""
    month_dir = PREDICTIONS_DIR / date_str[:7]
    month_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{platform}_{rank_type}_{gender}_{category}_{date_str}.json"
    return month_dir / filename


def _save_prediction(platform: str, rank_type: str, gender: str, category: str, prediction_data: dict):
    """保存预测记录到文件"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    filepath = _get_prediction_path(platform, rank_type, gender, category, date_str)
    prediction = prediction_data.get("prediction", {})
    record = {
        "created_at": datetime.now().isoformat(),
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "prediction_date": date_str,
        "period": prediction_data.get("period", 7),
        "predicted_clicks_change": prediction.get("predicted_clicks_change", 0),
        "predicted_collections_change": prediction.get("predicted_collections_change", 0),
        "predicted_trending_up": prediction.get("trending_tags", []),
        "predicted_trending_down": prediction.get("declining_tags", []),
        "confidence": prediction.get("confidence", "low"),
        "actual_clicks_change": None,
        "actual_collections_change": None,
        "accuracy_score": None,
    }
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return record


def _list_prediction_files(platform: str, rank_type: str, gender: str, category: str) -> list:
    """列出所有匹配的预测记录文件"""
    predictions = []
    if not PREDICTIONS_DIR.exists():
        return predictions
    for month_dir in sorted(PREDICTIONS_DIR.iterdir(), reverse=True):
        if not month_dir.is_dir():
            continue
        prefix = f"{platform}_{rank_type}_{gender}_{category}_"
        for filepath in month_dir.glob(f"{prefix}*.json"):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    predictions.append(json.load(f))
            except Exception as exc:
                logger.debug("[Ranking] Suppressed: %s", exc)
    return predictions


def _read_prediction(platform: str, rank_type: str, gender: str, category: str, date_str: str) -> Optional[dict]:
    """读取单个预测记录"""
    filepath = _get_prediction_path(platform, rank_type, gender, category, date_str)
    if not filepath.exists():
        return None
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


@router.get("/prediction-comparison")
async def get_prediction_comparison(
    platform: str = "fanqie",
    rank_type: str = "阅读榜",
    gender: str = "male",
    category: str = "",
    period: int = 7,
):
    """获取预测与实际数据的对比结果"""
    predictions = _list_prediction_files(platform, rank_type, gender, category)
    comparisons = []

    for pred in predictions:
        pred_date = pred.get("prediction_date", "")
        pred_period = pred.get("period", period)

        # 计算预测期结束日期
        try:
            pred_dt = datetime.strptime(pred_date, "%Y-%m-%d")
            end_dt = pred_dt + timedelta(days=pred_period)
            end_date_str = end_dt.strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            continue

        # 跳过还没有到期的预测
        if datetime.now() < end_dt:
            continue

        # 读取预测日的实际数据
        pred_day_data = _read_history(platform, rank_type, gender, category, pred_date)
        end_day_data = _read_history(platform, rank_type, gender, category, end_date_str)

        if not pred_day_data or not end_day_data:
            continue

        # 计算实际变化
        pred_books = pred_day_data.get("books", [])
        end_books = end_day_data.get("books", [])

        pred_total_clicks = sum(b.get("clicks", 0) for b in pred_books)
        end_total_clicks = sum(b.get("clicks", 0) for b in end_books)
        pred_total_collections = sum(b.get("collections", 0) for b in pred_books)
        end_total_collections = sum(b.get("collections", 0) for b in end_books)

        actual_clicks_change = end_total_clicks - pred_total_clicks
        actual_collections_change = end_total_collections - pred_total_collections

        # 计算准确率（偏差百分比）
        predicted_clicks = pred.get("predicted_clicks_change", 0)
        predicted_collections = pred.get("predicted_collections_change", 0)

        clicks_accuracy = None
        collections_accuracy = None

        # T-100：新预测的 predicted_clicks_change 是 None（没有周点击数据），
        # 先判类型再算，避免 None 参与减法
        if isinstance(predicted_clicks, (int, float)) and predicted_clicks != 0:
            clicks_error = abs(actual_clicks_change - predicted_clicks) / abs(predicted_clicks) * 100
            clicks_accuracy = max(0, 100 - clicks_error)

        if isinstance(predicted_collections, (int, float)) and predicted_collections != 0:
            collections_error = abs(actual_collections_change - predicted_collections) / abs(predicted_collections) * 100
            collections_accuracy = max(0, 100 - collections_error)

        overall_accuracy = None
        if clicks_accuracy is not None and collections_accuracy is not None:
            overall_accuracy = round((clicks_accuracy + collections_accuracy) / 2, 1)

        comparison = {
            "prediction_date": pred_date,
            "period": pred_period,
            "end_date": end_date_str,
            "predicted_clicks_change": predicted_clicks,
            "actual_clicks_change": actual_clicks_change,
            "predicted_collections_change": predicted_collections,
            "actual_collections_change": actual_collections_change,
            "clicks_accuracy": round(clicks_accuracy, 1) if clicks_accuracy is not None else None,
            "collections_accuracy": round(collections_accuracy, 1) if collections_accuracy is not None else None,
            "overall_accuracy": overall_accuracy,
            "confidence": pred.get("confidence", "low"),
        }
        comparisons.append(comparison)

        # 回写实际值到预测记录
        pred["actual_clicks_change"] = actual_clicks_change
        pred["actual_collections_change"] = actual_collections_change
        pred["accuracy_score"] = overall_accuracy
        try:
            filepath = _get_prediction_path(platform, rank_type, gender, category, pred_date)
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(pred, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.debug("[Ranking] Suppressed: %s", exc)

    # 计算整体统计
    valid_comparisons = [c for c in comparisons if c.get("overall_accuracy") is not None]
    stats = {
        "total_predictions": len(predictions),
        "compared_count": len(comparisons),
        "avg_accuracy": round(sum(c["overall_accuracy"] for c in valid_comparisons) / len(valid_comparisons), 1) if valid_comparisons else None,
        "best_accuracy": max((c["overall_accuracy"] for c in valid_comparisons), default=None),
        "worst_accuracy": min((c["overall_accuracy"] for c in valid_comparisons), default=None),
    }

    return {
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "comparisons": comparisons,
        "stats": stats,
    }


@router.post("/prediction-train")
async def train_prediction_model(
    platform: str = "fanqie",
    rank_type: str = "阅读榜",
    gender: str = "male",
    category: str = "",
):
    """基于历史对比数据训练预测模型（计算校正系数）"""
    # 获取对比数据
    predictions = _list_prediction_files(platform, rank_type, gender, category)
    comparisons = []

    for pred in predictions:
        if pred.get("accuracy_score") is None or pred.get("actual_clicks_change") is None:
            continue
        comparisons.append(pred)

    if len(comparisons) < 2:
        return {
            "status": "insufficient_data",
            "message": f"至少需要2条对比数据才能训练，当前仅有 {len(comparisons)} 条",
            "available_comparisons": len(comparisons),
        }

    # 计算偏差统计
    clicks_errors = []
    collections_errors = []

    for c in comparisons:
        predicted = c.get("predicted_clicks_change", 0)
        actual = c.get("actual_clicks_change", 0)
        if isinstance(predicted, (int, float)) and predicted != 0:
            clicks_errors.append((actual - predicted) / abs(predicted))

        predicted_c = c.get("predicted_collections_change", 0)
        actual_c = c.get("actual_collections_change", 0)
        if isinstance(predicted_c, (int, float)) and predicted_c != 0:
            collections_errors.append((actual_c - predicted_c) / abs(predicted_c))

    import statistics

    model = {
        "trained_at": datetime.now().isoformat(),
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "sample_count": len(comparisons),
        "clicks": {
            "mean_error": round(statistics.mean(clicks_errors), 4) if clicks_errors else 0,
            "std_error": round(statistics.stdev(clicks_errors), 4) if len(clicks_errors) >= 2 else 0,
            "correction_factor": round(statistics.mean(clicks_errors), 4) if clicks_errors else 0,
        },
        "collections": {
            "mean_error": round(statistics.mean(collections_errors), 4) if collections_errors else 0,
            "std_error": round(statistics.stdev(collections_errors), 4) if len(collections_errors) >= 2 else 0,
            "correction_factor": round(statistics.mean(collections_errors), 4) if collections_errors else 0,
        },
        "avg_accuracy": round(statistics.mean([c["accuracy_score"] for c in comparisons if c.get("accuracy_score")]), 1),
    }

    # 保存模型
    model_dir = PREDICTIONS_DIR / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / f"{platform}_{rank_type}_{gender}_{category}_model.json"
    with open(model_path, 'w', encoding='utf-8') as f:
        json.dump(model, f, ensure_ascii=False, indent=2)

    return {
        "status": "success",
        "message": f"训练完成，基于 {len(comparisons)} 条对比数据",
        "model": model,
    }


@router.get("/prediction-model")
async def get_prediction_model(
    platform: str = "fanqie",
    rank_type: str = "阅读榜",
    gender: str = "male",
    category: str = "",
):
    """获取当前预测模型状态"""
    model_dir = PREDICTIONS_DIR / "models"
    model_path = model_dir / f"{platform}_{rank_type}_{gender}_{category}_model.json"

    if not model_path.exists():
        return {
            "status": "not_trained",
            "message": "模型尚未训练，需要至少积累2个预测周期的对比数据",
            "platform": platform,
            "rank_type": rank_type,
            "gender": gender,
            "category": category,
        }

    try:
        with open(model_path, 'r', encoding='utf-8') as f:
            model = json.load(f)
        return {
            "status": "trained",
            "model": model,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": f"读取模型失败: {str(e)}",
        }


# ---- 平台来源注册表（六平台账本；唯一事实源在 services/ranking_sources/registry.py）----
# status 阶梯（健康门）：planned（无 dry-run 证据，界面不渲染）→ dryrun_ok（仅诊断可见）
#   → active（连续 3 天、至少 3 次成功，主界面可见）。必须注册在 /{platform} 通配路由之前。

@router.get("/sources")
async def get_ranking_sources():
    """平台来源注册表：前端平台选择器由这里驱动，只渲染 status=active 的来源。"""
    from app.services.ranking_sources import PLATFORM_SOURCES, load_status, ui_status_of

    status = load_status()
    sources = []
    for s in PLATFORM_SOURCES:
        if not _is_platform_visible(s["id"]):
            continue
        ev = status.get(s["id"]) or {}
        sources.append({
            "id": s["id"],
            "name": s["name"],
            "status": ui_status_of(s["id"], s["declared_status"]),
            "heat_label": s.get("heat_label", ""),
            "lists": s.get("lists", []),
            "adapter": s.get("adapter", ""),
            "last_dryrun_at": ev.get("last_dryrun_at"),
            "ok_streak": ev.get("ok_streak", 0),
        })
    return {
        "success": True,
        "sources": sources,
        "active_ids": [s["id"] for s in sources if s["status"] == "active"],
    }


@router.post("/sources/sync")
async def sync_ranking_source(
    platform: str = Query("qimao"),
    list_key: str = Query("hot_date"),
    gender: str = Query("male"),
):
    """手动触发单个平台榜单同步 → 抓取数据、落库 crawler.db 并更新健康门记录"""
    from app.services.ranking_sources import sync_source_list
    try:
        res = await sync_source_list(platform, list_key, gender)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/sources/sync-all")
async def sync_all_sources_endpoint():
    """手动一键触发多平台（七猫、晋江等）全量预设榜单采集"""
    from app.services.ranking_sources import sync_all_active_sources
    res = await sync_all_active_sources()
    return res


class ManualImportRequest(BaseModel):
    platform: str = "fanqie"
    board_name: str = "手动导入榜"
    channel: str = "male"
    category_name: str = "综合"
    list_key: str = "manual"
    snapshot_date: str = ""
    raw_text: str  # 支持 CSV 逗号/制表符分隔，或多行纯文本


@router.post("/sources/manual-import")
async def manual_import_endpoint(req: ManualImportRequest):
    """手动导入榜单数据兜底（方案第三节健康门）：
    用户粘贴榜单 CSV 或纯文本，直接写入 crawler.db，标注 source='manual'。
    """
    from app.services.ranking_sources.sync_service import manual_import_list, SyncError
    try:
        return manual_import_list(
            req.raw_text,
            platform=req.platform,
            board_name=req.board_name,
            channel=req.channel,
            category_name=req.category_name,
            list_key=req.list_key,
            snapshot_date=req.snapshot_date,
        )
    except SyncError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ============ 榜单确定性统计 + AI 解读（analysis / insight 共用数据层） ============

def _load_board_pair_global(platform: str, rank_type: str, gender: str, date_str: str):
    """跨分类全局口径（category 为空时）：直接查快照表，不分存档目录。

    与 GET /{platform} 的「category 为空 → 跨分类全局排行」同一口径；
    各分类的 current_rank 混排不可比，这里取每分类前 20 再合并，
    避免把 34 个分类各自的第 1 名都当成"全榜前 20"。
    """
    try:
        con = _connect_snapshot_db()
    except Exception as exc:
        logger.warning(f"[board-stats] 打开快照库失败（按无快照处理）: {exc}")
        return [], [], date_str, ""
    try:
        rows = con.execute(
            "SELECT s.title, s.author_name, s.synopsis, s.tags, s.current_rank, "
            "rb.heat, rb.words, rb.collection_count, s.category_name "
            "FROM daily_ranking_snapshots s "
            "LEFT JOIN ranking_books rb ON rb.book_id = s.book_id AND rb.platform = s.platform "
            "AND rb.gender = CASE WHEN s.board_name = '短故事' THEN 'short' ELSE s.channel END "
            "AND rb.rank_type = s.board_name AND rb.category = s.category_name "
            "WHERE s.snapshot_date = ? AND s.platform = ? AND s.channel = ? AND s.board_name = ? "
            # 每分类截断 20 是为番茄 34 分类设计的；晋江等"一书一分类"的榜会误杀
            # 高名次书 → 放宽到 100（快照单分类本就 ≤60 行，总行数可控）
            "AND s.current_rank <= 100 "
            "ORDER BY s.category_name, s.current_rank",
            (date_str, platform, gender, rank_type),
        ).fetchall()
        dates = [
            str(r[0])[:10]
            for r in con.execute(
                "SELECT DISTINCT snapshot_date FROM daily_ranking_snapshots "
                "WHERE platform=? AND channel=? AND board_name=? AND snapshot_date >= ? "
                "ORDER BY snapshot_date DESC LIMIT 8",
                (platform, gender, rank_type,
                 (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")),
            ).fetchall()
        ]
        meta = con.execute(
            "SELECT MAX(COALESCE(fetched_at, snapshot_at)) FROM daily_ranking_snapshots "
            "WHERE snapshot_date=? AND platform=? AND channel=? AND board_name=?",
            (date_str, platform, gender, rank_type),
        ).fetchone()
    except sqlite3.Error as exc:
        logger.warning(f"[board-stats] 读全局快照失败（按无快照处理）: {exc}")
        return [], [], date_str, ""
    finally:
        con.close()
    cached_at = (meta[0] if meta else None) or f"{date_str}T00:00:00"
    return [_snapshot_row_to_book(row) for row in rows], dates, date_str, cached_at


def _board_books_from_ranking_books(platform: str, rank_type: str, gender: str, category: str):
    """daily 快照缺失时回退读 ranking_books 当前行（同步只写书没写快照的批次）。

    返回 (books, cached_at)；真没有这一榜返回 ([], "")。不编造：只读落库行。
    """
    if rank_type == "短故事":
        gender = "short"  # ranking_books 短故事行 gender='short'，快照表才写 mixed
    try:
        con = _connect_snapshot_db()
    except Exception as exc:
        logger.warning(f"[board-stats] 打开榜单库失败（按无数据处理）: {exc}")
        return [], ""
    try:
        if category:
            rows = con.execute(
                "SELECT name, author, description, tags, rank, heat, words, "
                "collection_count, category FROM ranking_books "
                "WHERE platform=? AND rank_type=? AND gender=? AND category=? "
                "ORDER BY rank ASC LIMIT 60",
                (platform, rank_type, gender, category),
            ).fetchall()
            meta = con.execute(
                "SELECT MAX(updated_at) FROM ranking_books "
                "WHERE platform=? AND rank_type=? AND gender=? AND category=?",
                (platform, rank_type, gender, category),
            ).fetchone()
        else:
            rows = con.execute(
                "SELECT name, author, description, tags, rank, heat, words, "
                "collection_count, category FROM ranking_books "
                "WHERE platform=? AND rank_type=? AND gender=? "
                "ORDER BY heat DESC LIMIT 60",
                (platform, rank_type, gender),
            ).fetchall()
            meta = con.execute(
                "SELECT MAX(updated_at) FROM ranking_books "
                "WHERE platform=? AND rank_type=? AND gender=?",
                (platform, rank_type, gender),
            ).fetchone()
    except sqlite3.Error as exc:
        logger.warning(f"[board-stats] 读 ranking_books 失败（按无数据处理）: {exc}")
        return [], ""
    finally:
        con.close()
    if not rows:
        return [], ""
    return [_snapshot_row_to_book(row) for row in rows], str((meta[0] if meta else "") or "")


def _board_availability_hint(platform: str, rank_type: str, gender: str, category: str) -> str:
    """空榜时明示本地到底采了什么，避免把「这一榜没采」说成「全库没数据」。"""
    from app.services.ranking_sources.registry import normalize_platform_id

    norm_platform = normalize_platform_id(platform)
    norm_gender = _normalize_snapshot_gender(norm_platform, gender)
    label = f"{category or '全部分类'}·{rank_type}"
    try:
        con = _connect_snapshot_db()
        try:
            rows = con.execute(
                "SELECT rank_type, category, COUNT(*) FROM ranking_books "
                "WHERE platform=? AND gender=? GROUP BY rank_type, category "
                "ORDER BY COUNT(*) DESC LIMIT 6",
                (norm_platform, norm_gender),
            ).fetchall()
            total = con.execute(
                "SELECT COUNT(*) FROM ranking_books WHERE platform=?",
                (norm_platform,),
            ).fetchone()[0]
        finally:
            con.close()
    except Exception:
        return f"暂无【{label}】的本地榜单快照，请稍后重试或点击同步。"
    if not total:
        return f"本地还没有该平台任何榜单数据（【{label}】无快照），请先同步榜单。"
    if category:
        same_cat = [r for r in rows if r[1] == category]
        if same_cat:
            have = "、".join(f"{r[0]} {r[2]}本" for r in same_cat)
            return f"【{label}】本地未采集；同分类已有：{have}。请切换榜单或点同步采集这一榜。"
    have = "、".join(f"{r[1]}·{r[0]} {r[2]}本" for r in rows[:3])
    return f"【{label}】本地未采集（该平台本地共 {total} 本，如 {have}）。请切换分类/榜单或点同步。"


def _load_board_pair(platform: str, rank_type: str, gender: str, category: str, date_str: str):
    """取当前期榜单 + 上一期榜单（用于差分）。复用既有历史存档/快照读取链路。

    category 为空（或「全部分类」/「全部」）= 跨分类全局口径（与 GET /{platform} 一致）。
    返回 (books, prev_books, latest_date, prev_date, cached_at)；没有任何快照时 books 为空。
    """
    from app.services.ranking_sources.registry import normalize_platform_id

    norm_platform = normalize_platform_id(platform)
    category = _normalize_snapshot_category(category)
    gender = _normalize_snapshot_gender(norm_platform, gender)
    if not category:
        dates = sorted(set(_list_snapshot_db_dates(norm_platform, rank_type, gender, "", 365)), reverse=True)
        if not dates:
            books, cached_at = _board_books_from_ranking_books(norm_platform, rank_type, gender, "")
            if books:
                return books, [], (cached_at[:10] if cached_at else ""), "", cached_at
            return [], [], "", "", ""
        latest_date = date_str if (date_str and date_str in dates) else dates[0]
        books, _d, _l, cached_at = _load_board_pair_global(norm_platform, rank_type, gender, latest_date)
        prev_date = ""
        prev_books: List[dict] = []
        older = [d for d in dates if d < latest_date]
        if older:
            prev_date = older[0]  # dates 已按 DESC 排
            prev_books, _d2, _l2, _c2 = _load_board_pair_global(norm_platform, rank_type, gender, prev_date)
        return books, prev_books, latest_date, prev_date, cached_at
    dates = _list_history_dates(norm_platform, rank_type, gender, category, 7)
    if not dates:
        dates = _list_history_dates(norm_platform, rank_type, gender, category, 365)
    if not dates:
        books, cached_at = _board_books_from_ranking_books(norm_platform, rank_type, gender, category)
        if books:
            return books, [], (cached_at[:10] if cached_at else ""), "", cached_at
        return [], [], "", "", ""
    latest_date = date_str if (date_str and date_str in dates) else sorted(dates, reverse=True)[0]
    cur = _read_history(norm_platform, rank_type, gender, category, latest_date) or {}
    books = cur.get("books") if isinstance(cur.get("books"), list) else []
    prev_date = ""
    prev_books: List[dict] = []
    older = [d for d in dates if d < latest_date]
    if older:
        prev_date = sorted(older, reverse=True)[0]
        prev = _read_history(norm_platform, rank_type, gender, category, prev_date) or {}
        if isinstance(prev.get("books"), list):
            prev_books = prev["books"]
    cached_at = cur.get("cached_at") or f"{latest_date}T00:00:00"
    return books, prev_books, latest_date, prev_date, cached_at


@router.get("/board-stats")
async def get_board_stats(
    platform: str = Query("fanqie"),
    rank_type: str = Query("阅读榜"),
    gender: str = Query("male"),
    category: str = Query("传统玄幻"),
    date_str: str = Query("", description="可选：指定历史日期（YYYY-MM-DD）；空=最新"),
):
    """单榜确定性统计（零 LLM）：在榜/连载完结/字数中位+分桶/热度+前三占比/新进榜/升降/与上期对比。

    所有数字都能由快照逐条复算；样本不足显式给 unavailable_reason，不编数。
    """
    from app.services.ranking_stats_service import compute_board_stats

    gender = _normalize_snapshot_gender(platform, gender)
    category = _normalize_snapshot_category(category)
    books, prev_books, latest_date, prev_date, cached_at = _load_board_pair(
        platform, rank_type, gender, category, date_str
    )
    if not books and not date_str:
        await _ensure_board_snapshot_synced(platform, rank_type, gender, category)
        books, prev_books, latest_date, prev_date, cached_at = _load_board_pair(
            platform, rank_type, gender, category, date_str
        )
    if not books:
        payload = compute_board_stats(
            [], None,
            platform=platform, rank_type=rank_type, gender=gender,
            category=category, snapshot_date=latest_date,
        )
        payload["success"] = False
        payload["message"] = _board_availability_hint(platform, rank_type, gender, category)
        payload.update(_freshness(None, source="empty"))
        return payload
    payload = compute_board_stats(
        books, prev_books,
        platform=platform, rank_type=rank_type, gender=gender,
        category=category, snapshot_date=latest_date, prev_snapshot_date=prev_date,
    )
    freshness = _freshness(cached_at, source="daily_snapshot")
    freshness["snapshot_source"] = freshness.pop("source", None)
    payload.update(freshness)
    return payload


class BoardInsightRequest(BaseModel):
    platform: str = "fanqie"
    rank_type: str = "阅读榜"
    gender: str = "male"
    category: str = "传统玄幻"
    date_str: str = ""
    model: str = ""
    provider: str = ""
    force: bool = False


@router.post("/board-insight")
async def create_board_insight(req: BoardInsightRequest):
    """单榜 AI 解读：统计（程序算）→ 提示词（registry）→ call_llm（规则 C）→ 引用校验。

    AI 失败时 stats 仍可从 /board-stats 拿到；本接口只负责解读层，
    失败原因落在 ai_unavailable_reason，不用假报告填满。
    """
    from app.services.ranking_insight_service import generate_board_insight
    from app.services.ranking_stats_service import compute_board_stats

    req.gender = _normalize_snapshot_gender(req.platform, req.gender)
    req.category = _normalize_snapshot_category(req.category)
    books, prev_books, latest_date, prev_date, cached_at = _load_board_pair(
        req.platform, req.rank_type, req.gender, req.category, req.date_str
    )
    if not books and not req.date_str:
        await _ensure_board_snapshot_synced(req.platform, req.rank_type, req.gender, req.category)
        books, prev_books, latest_date, prev_date, cached_at = _load_board_pair(
            req.platform, req.rank_type, req.gender, req.category, req.date_str
        )
    if not books:
        return {
            "success": False,
            "insight": None,
            "ai_unavailable_reason": "empty_corpus",
            "message": _board_availability_hint(req.platform, req.rank_type, req.gender, req.category),
        }
    stats_payload = compute_board_stats(
        books, prev_books,
        platform=req.platform, rank_type=req.rank_type, gender=req.gender,
        category=req.category, snapshot_date=latest_date, prev_snapshot_date=prev_date,
    )
    result = await generate_board_insight(
        books, stats_payload,
        platform=req.platform, rank_type=req.rank_type, gender=req.gender,
        category=req.category, snapshot_date=latest_date,
        model=req.model or None, provider=req.provider or None, force=req.force,
    )
    # 历史落库：与既有 /trend-analysis 同表同键（platform, category, analysis_date），
    # 「今日已生成」与历史洞察都读这份；category 为空的全局榜以空串为键，不与品类键冲突
    if isinstance(result, dict) and (result.get("insight") or {}).get("sections"):
        try:
            markdown = "\n\n".join(
                f"## {s['title']}\n\n{s['markdown']}" for s in result["insight"]["sections"]
            )
            async with aiosqlite.connect(str(DATABASE_PATH)) as db:
                await db.execute(
                    """INSERT OR REPLACE INTO trend_reports
                       (platform, category, report_content, analysis_date)
                       VALUES (?, ?, ?, ?)""",
                    (req.platform, req.category, markdown, datetime.now().strftime("%Y-%m-%d")),
                )
                await db.commit()
        except Exception as exc:
            logger.warning(f"[board-insight] 解读历史落库失败（不影响返回）: {exc}")
    freshness = _freshness(cached_at, source="daily_snapshot")
    freshness["snapshot_source"] = freshness.pop("source", None)
    result.update(freshness)
    return result


@router.get("/trope-evolution-tree")
async def get_trope_evolution_tree():
    """
    V10.5 新增：3D 拓扑套路演化树接口
    返回格式化节点及连线数据，包含速度 v 和加速度 a 物理指标
    （必须注册在 /{platform} 通配路由之前，防止被通配吞掉返回 404）
    """
    from app.services.trope_evolution_calculator import TropeEvolutionCalculator
    from app.core.database import get_standalone_db

    try:
        # 从 crawler.db 查询最近的梗频次数据
        db = await get_standalone_db("crawler")
        try:
            # 查询最近7天的 daily_ranking_snapshots 中各梗/标签的出现频次
            try:
                cursor = await db.execute(
                    """SELECT tag_name, snapshot_date, COUNT(*) as count
                       FROM (
                           SELECT json_extract(snap.snapshot_data, '$.tags') as tags_json,
                                  snap.snapshot_date as snapshot_date,
                                  json_each.value as tag_name
                           FROM daily_ranking_snapshots snap,
                                json_each(json_extract(snap.snapshot_data, '$.tags'))
                           WHERE snap.snapshot_date >= date('now', '-7 days')
                       )
                       GROUP BY tag_name, snapshot_date
                       ORDER BY tag_name, snapshot_date"""
                )
                rows = await cursor.fetchall()
            except Exception:
                # 降级：如果 snapshot_data 列不存在，直接从 memes 表读取
                cursor = await db.execute(
                    "SELECT id, title, heat FROM memes LIMIT 50"
                )
                meme_rows = await cursor.fetchall()
                rows = []
                for mr in meme_rows:
                    title = mr["title"] if "title" in mr.keys() else str(mr["id"])
                    heat = mr["heat"] if "heat" in mr.keys() else 0
                    rows.append({"tag_name": title, "snapshot_date": "2026-07-13", "count": int(heat) if heat else 0})
        finally:
            await db.close()

        trope_groups = {}
        for row in rows:
            name = row["tag_name"] if row["tag_name"] else "未知"
            date = row["snapshot_date"] if row["snapshot_date"] else ""
            count = row["count"] if row["count"] else 0
            if name not in trope_groups:
                trope_groups[name] = []
            trope_groups[name].append((date, count))

        nodes = []
        for name, frequencies in trope_groups.items():
            velocity, acceleration = TropeEvolutionCalculator.calculate_kinematics(frequencies)
            count = frequencies[-1][1] if frequencies else 0

            if acceleration > 0 and velocity > 0:
                lifecycle = "红利爆发期"
                color = "#00d4aa"
            elif velocity > 0:
                lifecycle = "红海饱和期"
                color = "#f1c40f"
            else:
                lifecycle = "夕阳衰退期"
                color = "#8b8f9a"

            nodes.append({
                "id": name,
                "name": name,
                "velocity": velocity,
                "acceleration": acceleration,
                "count": count,
                "lifecycle": lifecycle,
                "color": color
            })

        links = []
        for i, node in enumerate(nodes):
            for j, other in enumerate(nodes):
                if i >= j:
                    continue
                common = set(node["name"]) & set(other["name"])
                if len(common) >= 2:
                    links.append({
                        "source": node["id"],
                        "target": other["id"],
                        "color": "#2a2d3a"
                    })

        return {"success": True, "nodes": nodes, "links": links}

    except Exception as e:
        import logging
        logging.getLogger("app").error(f"获取套路演化树失败: {str(e)}")
        return {"success": False, "nodes": [], "links": [], "error": str(e)}


# ============================================================
# 红果信号源（选题灵感信号：5 个热播信号榜 + 每日快照 diff + 灵感篮）
# 必须定义在通用 /{platform} 之前，避免被单段路径吞掉。
# 未登录短剧创作者中心时 sync 返回 auth_required，不编造数据。
# ============================================================

class HongguoSignalSyncRequest(BaseModel):
    board_key: Optional[str] = None


class HongguoSignalBasketRequest(BaseModel):
    items: List[dict] = Field(default_factory=list)
    board_key: Optional[str] = None
    book_ids: List[str] = Field(default_factory=list)
    manga_pacing: bool = False
    rhythm_preset: bool = False


@router.get("/hongguo-signal/boards")
async def hongguo_signal_boards():
    """5 个信号榜清单 + 登录态 + 各榜最新快照日。"""
    from app.services.ranking_sources import hongguo, hongguo_signal

    boards = await asyncio.to_thread(hongguo_signal.list_boards)
    auth = hongguo.get_auth_status()
    has_snapshot = any(b.get("latest_date") for b in boards)
    return {
        "success": True,
        "boards": boards,
        "auth": auth,
        "has_snapshot": has_snapshot,
        "snapshot_days_total": sum(int(b.get("snapshot_days") or 0) for b in boards),
        # 0 快照就明说无数据，不编造（质量环 P0-3）
        "note": "" if has_snapshot else (
            "红果暂无任何快照数据：需先登录短剧创作者中心并同步，未登录前不显示榜单条目"
            if not auth.get("logged_in")
            else "红果暂无任何快照数据：已登录但还没同步成功，点同步拉取"
        ),
    }


@router.get("/hongguo-signal/basket-cards")
async def hongguo_basket_cards():
    """已存灵感篮选题卡（熔炼/对话会采用近 14 天的，可删除撤销）。"""
    from app.services.ranking_sources import hongguo_signal

    cards = await asyncio.to_thread(hongguo_signal.list_basket_cards, 20)
    return {"success": True, "cards": cards}



@router.get("/hongguo-signal/{board_key}")
async def hongguo_signal_board(
    board_key: str,
    gender: str = Query("all", description="male/female/all"),
    min_heat: int = Query(0, ge=0),
    q: str = Query("", description="搜剧名/原著/标签"),
    tag: str = Query(""),
    only_new: bool = Query(False, description="只看今日新上榜（需有上一快照日）"),
    sort: str = Query("rank", description="heat/growth/rank"),
    date: Optional[str] = Query(None, description="快照日 YYYY-MM-DD，默认最新"),
):
    from app.services.ranking_sources import hongguo_signal

    try:
        result = await asyncio.to_thread(
            hongguo_signal.get_board, board_key,
            gender=gender, min_heat=min_heat, q=q, tag=tag,
            only_new=only_new, sort=sort, snapshot_date=date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": True, **result}


@router.post("/hongguo-signal/sync")
async def hongguo_signal_sync(req: HongguoSignalSyncRequest):
    """抓取信号榜并落当日快照。未登录返回 auth_required（不编数据）。"""
    from app.services.ranking_sources import hongguo_signal

    try:
        if req.board_key:
            result = await asyncio.to_thread(hongguo_signal.sync_board, req.board_key)
        else:
            result = await asyncio.to_thread(hongguo_signal.sync_all)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": result.get("status") == "ok", **result}


@router.post("/hongguo-signal/basket")
async def hongguo_signal_basket(req: HongguoSignalBasketRequest):
    """多选 2-3 条信号生成融合选题卡（灵感参考，含差异化清单与相似度自检）。

    items 直接传条目，或传 board_key + book_ids 从最新快照取。
    """
    from app.services.ranking_sources import hongguo_signal

    items = list(req.items or [])
    if not items and req.board_key and req.book_ids:
        board = await asyncio.to_thread(hongguo_signal.get_board, req.board_key)
        by_id = {it.get("book_id"): it for it in board.get("items", [])}
        items = [by_id[bid] for bid in req.book_ids if bid in by_id]
    try:
        # 来源校验：条目必须在快照中且以快照为准，防手填伪造信号落库注入熔炼/对话
        items = await asyncio.to_thread(hongguo_signal.resolve_basket_items, items)
        result = hongguo_signal.build_basket(items, manga_pacing=req.manga_pacing or req.rhythm_preset)
        # 选题卡落库：熔炼市场证据与对话脑洞工具可显式采用同一张卡
        try:
            result["card_id"] = await asyncio.to_thread(hongguo_signal.save_basket_card, result)
        except Exception:  # noqa: BLE001 - 落库失败不挡出卡
            result["card_id"] = None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, **result}


@router.delete("/hongguo-signal/basket-cards/{card_id}")
async def hongguo_basket_card_delete(card_id: int):
    from app.services.ranking_sources import hongguo_signal

    ok = await asyncio.to_thread(hongguo_signal.delete_basket_card, card_id)
    if not ok:
        raise HTTPException(status_code=404, detail="选题卡不存在")
    return {"success": True, "deleted": card_id}


# ============ 通用端点（必须放在最后）============

@router.get("/{platform}", response_model=RankingResponse)
async def get_ranking(
    platform: str,
    rank_type: str = Query("月票榜", description="榜单类型"),
    gender: Optional[str] = Query(None, description="性别频道: male/female，为空时根据分类自动推导"),
    category: Optional[str] = Query(None, description="分类筛选，为空时返回跨分类全局排行"),
    limit: int = Query(30, ge=1, le=600, description="每页数量"),
    offset: int = Query(0, ge=0, description="偏移量"),
    force_refresh: bool = Query(False, description="是否跳过本地新鲜缓存强制实时抓取"),
    background_tasks: BackgroundTasks = None,
):
    """
    获取指定平台的榜单数据

    - platform: 平台ID（只有 fanqie 是真采集；其余平台不提供）
    - rank_type: 榜单类型
    - gender: 性别频道（male/female），为空时根据 category 自动推导
    - category: 可选的分类筛选，为空时返回跨分类全局混合排行

    当 platform=fanqie 时，自动路由到 SQLite 统一数据源，
    并根据分类自动推导性别频道，确保与 AI 扫榜 100% 同步、零乱码。
    """
    if platform not in PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的平台: {platform}")

    # ===== 番茄拦截：统一路由到 SQLite 数据源 =====
    if platform == "fanqie":
        # 性别推导：优先使用前端显式传入的 gender，否则根据 category 自动推导
        if gender not in ("male", "female"):
            FEMALE_CATEGORIES = {
                '古风世情', '科幻末世', '游戏体育', '女频衍生', '玄幻言情',
                '种田', '年代', '现言脑洞', '宫斗宅斗', '悬疑脑洞',
                '古言脑洞', '快穿', '青春甜宠', '星光璀璨', '女频悬疑',
                '职场婚恋', '豪门总裁', '民国言情',
            }
            gender = "female" if category in FEMALE_CATEGORIES else "male"

        # 榜单类型规范化（前端可能传非番茄类型如"月票榜"）
        if rank_type not in ("阅读榜", "新书榜", "完本榜"):
            rank_type = "阅读榜"

        # category 为 None 时 → 跨分类全局排行
        return await get_fanqie_ranking(
            rank_type=rank_type,
            gender=gender,
            category=category,
            limit=limit,
            offset=offset,
            background_tasks=background_tasks,
        )

    # ===== 其他四大平台（起点 / 飞卢 / 晋江 / 盐言）及七猫：优先读 crawler.db，空榜/旧榜自动实时拉取落库 =====
    from app.services.ranking_sources.registry import get_source, normalize_platform_id
    from app.services.ranking_sources import sync_source_list
    norm_platform = normalize_platform_id(platform)

    try:
        from app.services.ranking_service import RankingService, get_db_connection, RankingBook
        cat_str = category if isinstance(category, str) else ""
        if cat_str in ("全部分类", "全部"):
            cat_str = ""
        eff_gender = (
            "all"
            if norm_platform == "hongguo"
            else (gender if gender in ("male", "female") else ("female" if norm_platform in ("jjwxc", "zhihu_yanyan") else "male"))
        )

        src_def = get_source(norm_platform) or {}
        src_lists = src_def.get("lists", [])
        list_def = next(
            (l for l in src_lists if l.get("list_key") == rank_type or l.get("name") == rank_type),
            None,
        )
        if not list_def:
            _SYNONYM_FALLBACK = {
                "热销榜": ("changxiao", "hot", "totalpoints", "dianji", "hot_date"),
                "热门榜": ("dianji", "hot", "yuepiao", "hot_date"),
                "强推榜": ("tuijian", "qianzi", "koubei"),
                "新声榜": ("new", "xinshu", "xinshu_pk", "new_date"),
                "反转榜": ("hot_search", "potential"),
                "甜宠榜": ("yan_value", "month"),
                "纯爱榜": ("season", "half"),
                "大热榜": ("hot_date", "hot_month"),
            }
            cand_keys = _SYNONYM_FALLBACK.get(rank_type, ())
            list_def = next((l for l in src_lists if l.get("list_key") in cand_keys), None)
        if not list_def:
            # 未登记的榜名不许静默回空榜冒充「没数据」：明说不支持，
            # 也不拿同义词猜测以外的榜顶替（猜错榜比空榜更误导）。
            return RankingResponse(
                platform=platform, rankType=rank_type, books=[], total=0,
                errorHint=f"{platform} 没有「{rank_type}」这个榜单，请从平台榜单列表里选",
                **_freshness(None, source="empty"),
            )
        board_name = list_def["name"]
        resolved_list_key = list_def["list_key"]

        limit_val = limit if isinstance(limit, int) else 30
        offset_val = offset if isinstance(offset, int) else 0

        _external_total = [0]

        async def _query_external_books() -> List[RankingBook]:
            db_conn = await get_db_connection()
            try:
                if cat_str:
                    sql = """
                        SELECT * FROM ranking_books
                        WHERE platform IN (?, ?) AND rank_type IN (?, ?) AND gender = ? AND category = ?
                        ORDER BY rank ASC LIMIT ? OFFSET ?
                    """
                    params = (norm_platform, platform, board_name, rank_type, eff_gender, cat_str, limit_val, offset_val)
                else:
                    sql = """
                        SELECT * FROM ranking_books
                        WHERE platform IN (?, ?) AND rank_type IN (?, ?) AND gender = ?
                        ORDER BY rank ASC LIMIT ? OFFSET ?
                    """
                    params = (norm_platform, platform, board_name, rank_type, eff_gender, limit_val, offset_val)
                # total 必须是全榜条数，不是本页条数（原 total=len(本页)，
                # 前端据此判断还有没有下一页，永远只加载第一页）。
                count_sql = sql.split("ORDER BY")[0].replace("SELECT *", "SELECT COUNT(*)", 1)
                async with db_conn.execute(count_sql, params[:-2]) as cur:
                    _external_total[0] = int((await cur.fetchone())[0] or 0)
                async with db_conn.execute(sql, params) as cur:
                    rb_rows = await cur.fetchall()
                result: List[RankingBook] = []
                for row in rb_rows:
                    result.append(
                        RankingBook(
                            id=row["id"],
                            book_id=row["book_id"],
                            rank=row["rank"],
                            name=row["name"],
                            author=row["author"],
                            category=row["category"],
                            sub_category=row["sub_category"],
                            words=row["words"],
                            status=row["status"],
                            platform=row["platform"],
                            heat=row["heat"],
                            heat_trend=row["heat_trend"],
                            weekly_clicks=row["weekly_clicks"],
                            collection_count=row["collection_count"],
                            rating=row["rating"],
                            tags=row["tags"],
                            description=row["description"],
                            cover_url=row["cover_url"],
                            rank_type=row["rank_type"],
                            gender=row["gender"],
                            updated_at=row["updated_at"],
                        )
                    )
                return result
            finally:
                await db_conn.close()

        # 七猫选择了具体分类时：直接从七猫书库分类页抓取完整品类热榜（含封面/状态/字数/简介）
        if norm_platform == "qimao" and cat_str:
            try:
                from app.services.ranking_sources import qimao as qimao_adapter
                cat_raw_books = await asyncio.to_thread(
                    qimao_adapter.fetch_category_books, cat_str, eff_gender, board_name
                )
                if cat_raw_books:
                    now_str = datetime.now().isoformat(timespec="seconds")
                    cat_books = [
                        RankingBook(
                            id=idx,
                            book_id=b["book_id"],
                            rank=int(b.get("rank") or idx),
                            name=b["name"],
                            author=b.get("author") or "",
                            category=b.get("category") or cat_str,
                            sub_category=b.get("sub_category") or "",
                            words=b.get("words") or 0,
                            status=b.get("status") or "连载中",
                            platform="qimao",
                            heat=b.get("heat") or 0,
                            heat_trend="stable",
                            weekly_clicks=0,
                            collection_count=0,
                            rating=0.0,
                            tags=json.dumps(b.get("tags") or [], ensure_ascii=False),
                            description=b.get("description") or "",
                            cover_url=b.get("cover_url") or "",
                            rank_type=board_name,
                            gender=eff_gender,
                            updated_at=now_str,
                        )
                        for idx, b in enumerate(cat_raw_books, start=1)
                    ]
                    sliced = cat_books[offset_val : offset_val + limit_val]
                    freshness = build_freshness(now_str, source="live_crawl")
                    return RankingResponse(
                        platform=platform,
                        rankType=rank_type,
                        books=_safe_convert_books(sliced),
                        total=len(cat_books),
                        isFresh=True,
                        dataAsOf=now_str,
                        **freshness,
                    )
            except Exception as cat_err:
                logger.warning(f"[实时采集] 七猫分类 {cat_str} 书库抓取失败，回退总榜过滤: {cat_err}")

        # 起点 / 飞卢 / 盐言 选择了具体分类时：按分类独立 URL 抓取并做 10 分钟内存缓存
        if norm_platform in ("qidian", "faloo", "zhihu_yanyan") and cat_str:
            try:
                import time as _time_mod
                _cat_cache = getattr(get_ranking, "_ext_cat_cache", None)
                if _cat_cache is None:
                    _cat_cache = {}
                    setattr(get_ranking, "_ext_cat_cache", _cat_cache)
                cache_key = (norm_platform, resolved_list_key, eff_gender, cat_str)
                cached_entry = _cat_cache.get(cache_key)
                cat_raw_books = None
                if not force_refresh and cached_entry and (_time_mod.time() - cached_entry[0]) < 600:
                    cat_raw_books = cached_entry[1]
                else:
                    if norm_platform == "qidian":
                        from app.services.ranking_sources import qidian as ext_adapter
                        cat_raw_books = await asyncio.to_thread(
                            ext_adapter.fetch_list, resolved_list_key, eff_gender, category=cat_str
                        )
                    elif norm_platform == "faloo":
                        from app.services.ranking_sources import faloo as ext_adapter
                        cat_raw_books = await asyncio.to_thread(
                            ext_adapter.fetch_list, resolved_list_key, category=cat_str
                        )
                    else:
                        from app.services.ranking_sources import yanyan as ext_adapter
                        cat_raw_books = await asyncio.to_thread(
                            ext_adapter.fetch_list, resolved_list_key, eff_gender, category=cat_str
                        )
                    if cat_raw_books:
                        _cat_cache[cache_key] = (_time_mod.time(), cat_raw_books)

                if cat_raw_books:
                    now_str = datetime.now().isoformat(timespec="seconds")
                    cat_books = [
                        RankingBook(
                            id=idx,
                            book_id=b["book_id"],
                            rank=int(b.get("rank") or idx),
                            name=b["name"],
                            author=b.get("author") or "",
                            category=b.get("category") or cat_str,
                            sub_category=b.get("sub_category") or "",
                            words=b.get("words") or 0,
                            status=b.get("status") or "连载中",
                            platform=norm_platform,
                            heat=b.get("heat") or 0,
                            heat_trend="stable",
                            weekly_clicks=0,
                            collection_count=0,
                            rating=0.0,
                            tags=json.dumps(b.get("tags") or [], ensure_ascii=False),
                            description=b.get("description") or "",
                            cover_url=b.get("cover_url") or "",
                            rank_type=board_name,
                            gender=eff_gender,
                            updated_at=now_str,
                        )
                        for idx, b in enumerate(cat_raw_books, start=1)
                    ]
                    sliced = cat_books[offset_val : offset_val + limit_val]
                    freshness = build_freshness(now_str, source="live_crawl")
                    return RankingResponse(
                        platform=platform,
                        rankType=rank_type,
                        books=_safe_convert_books(sliced),
                        total=len(cat_books),
                        isFresh=True,
                        dataAsOf=now_str,
                        **freshness,
                    )
            except Exception as ext_cat_err:
                logger.warning(f"[实时采集] {norm_platform} 分类 {cat_str} 抓取失败，回退总榜过滤: {ext_cat_err}")

        # 优先读 SQLite 新鲜缓存（毫秒级秒切）：切平台来回切不再重复实时抓取；
        # 仅当无本地数据、快照已过期、盐言缓存仍含旧版单 ID（无法直达阅读页），或显式 force_refresh=true 时才触发实时抓取。
        history_books = _enrich_jjwxc_missing_meta(await _query_external_books(), norm_platform)
        fresh_flag, fresh_as_of = _freshness_of(history_books)
        legacy_yanyan_cache = norm_platform == "zhihu_yanyan" and any(
            (lambda s: any(s.startswith(p) and s[len(p):].isdigit() for p in ("yanyan_", "zhihu_yanyan_")))(
                str(b.book_id or "").strip().lower()
            )
            for b in history_books
        )
        need_live_fetch = (
            force_refresh
            or legacy_yanyan_cache
            or (offset_val == 0 and (not history_books or not fresh_flag))
        )
        sync_failed = False
        sync_err_msg = ""
        if need_live_fetch:
            try:
                await sync_source_list(norm_platform, resolved_list_key, eff_gender)
                history_books = _enrich_jjwxc_missing_meta(await _query_external_books(), norm_platform)
                fresh_flag, fresh_as_of = _freshness_of(history_books)
            except Exception as sync_err:
                sync_failed = True
                sync_err_msg = str(sync_err)
                logger.warning(f"[实时采集] {norm_platform}/{resolved_list_key} 实时拉取失败，回退本地缓存: {sync_err}")

        if not history_books and _external_total[0] > 0 and offset_val > 0:
            return RankingResponse(
                platform=platform, rankType=rank_type, books=[],
                total=_external_total[0], isFresh=fresh_flag,
                dataAsOf=fresh_as_of, **_freshness(fresh_as_of, source="sqlite"),
            )
        if sync_failed and not history_books:
            error_hint = None
            if "Cookie" in sync_err_msg or "登录" in sync_err_msg:
                if norm_platform == "hongguo":
                    error_hint = "需要先登录红果短剧创作者中心，请先完成登录后再刷新重试"
                else:
                    error_hint = "该榜单需要先登录对应平台账号后再刷新重试"
            return RankingResponse(
                platform=platform,
                rankType=rank_type,
                books=[],
                total=0,
                errorHint=error_hint,
                **_freshness(None, source="empty"),
            )
        if history_books:
            # 有落库快照就返回：过期/刷新失败只明示 stale，不藏成空榜
            # （与番茄读路径同一口径，质量环 P0-3）。
            if sync_failed:
                freshness = build_freshness(
                    fresh_as_of, source="sqlite",
                    last_sync_error=sync_err_msg or "sync_failed",
                    last_sync_attempt_at=datetime.now(),
                )
            else:
                freshness = _freshness(
                    fresh_as_of,
                    source="live_crawl" if need_live_fetch else "sqlite",
                )
            return RankingResponse(
                platform=platform,
                rankType=rank_type,
                books=_safe_convert_books(history_books),
                total=_external_total[0] or len(history_books),
                isFresh=fresh_flag,
                dataAsOf=fresh_as_of,
                **freshness,
            )
    except Exception as hist_err:
        logger.warning(f"[实时采集] {norm_platform}/{rank_type} 处理失败: {hist_err}")

    return RankingResponse(
        platform=platform,
        rankType=rank_type,
        books=[],
        total=0,
        **_freshness(None, source="empty"),
    )


@router.get("/", response_model=dict)
async def get_all_rankings():
    """获取所有平台的榜单汇总；短 TTL 缓存避免页面重挂载时重复执行慢速抓取。"""
    global _all_rankings_cache, _all_rankings_cache_time
    if not is_test_environment() and _all_rankings_cache is not None:
        if time.monotonic() - _all_rankings_cache_time < _ALL_RANKINGS_CACHE_TTL:
            return _all_rankings_cache

    try:
        results = await crawler_manager.get_all_platforms()
        response = {
            platform: {
                "platform": platform,
                "books": [b.dict() for b in _safe_convert_books(books)],
                "total": len(books),
            }
            for platform, books in results.items()
        }
        if not is_test_environment():
            _all_rankings_cache = response
            _all_rankings_cache_time = time.monotonic()
        return response
    except Exception as e:
        logger.warning(f"[降级] 全平台抓取失败: {e}，返回空数据")
        # 失败时保留最后一次有效缓存，避免上游临时故障把已有榜单清空。
        if _all_rankings_cache is not None:
            return _all_rankings_cache
        return {}


# ============ V10 AI 趋势分析报告持久化 ============

@router.get("/trends/history")
async def get_ranking_trends_history(
    platform: str = Query("fanqie", description="平台"),
    category: str = Query("传统玄幻", description="分类"),
):
    """
    V10 新增：获取特定平台和分类的历史 AI 趋势分析报告。
    按分析日期倒序返回所有历史记录。
    """
    try:
        async with aiosqlite.connect(str(DATABASE_PATH)) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT id, platform, category, report_content, analysis_date, created_at
                   FROM trend_reports
                   WHERE platform = ? AND category = ?
                   ORDER BY analysis_date DESC""",
                (platform, category),
            )
            rows = await cursor.fetchall()
            reports = [
                {
                    "id": r["id"],
                    "platform": r["platform"],
                    "category": r["category"],
                    "report_content": r["report_content"],
                    "analysis_date": r["analysis_date"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
            return {"success": True, "reports": reports}
    except Exception as e:
        logger.error(f"[趋势历史] 获取失败: {e}")
        return {"success": False, "error": str(e), "reports": []}


@router.post("/trends/analyze")
async def generate_and_save_trend_analysis(
    platform: str = Query("fanqie", description="平台"),
    rank_type: str = Query("阅读榜", description="榜单类型"),
    gender: str = Query("male", description="频道"),
    category: str = Query("传统玄幻", description="分类"),
    analyze_count: int = Query(30, ge=0, le=100, description="纳入分析的书籍数量，0=全量，默认30本"),
    force_refresh: bool = Query(True, description="是否强制重新分析，默认 True=每次点击按钮重新生成"),
):
    """
    V24.0 重构：执行 AI 趋势分析，支持强制重新生成。
    - force_refresh=True（默认）：用户每次点击「AI品类分析」按钮强制重新生成，不读今日缓存
    - 幂等逻辑：force_refresh=False 时才会复用今日缓存（用于历史查看）
    """
    # V24.1: 兼容前端传入的英文缩写格式，统一转为中文（数据库存的是中文）
    _RANK_TYPE_MAP = {"read": "阅读榜", "new": "新书榜", "hot": "热销榜", "finish": "完结榜"}
    rank_type = _RANK_TYPE_MAP.get(rank_type, rank_type)

    analysis_date = datetime.now().strftime("%Y-%m-%d")
    existing = None  # type: ignore

    try:
        # 1. 幂等检测：只有 force_refresh=False 才读取今日缓存
        if not force_refresh:
            async with aiosqlite.connect(str(DATABASE_PATH)) as db:
                db.row_factory = aiosqlite.Row
                cursor = await db.execute(
                    """SELECT * FROM trend_reports
                       WHERE platform = ? AND category = ? AND analysis_date = ?""",
                    (platform, category, analysis_date),
                )
                existing = await cursor.fetchone()

            if existing:
                logger.info(f"[趋势分析] 今日已存在缓存(force_refresh=False 复用): platform={platform}, category={category}")
                return {
                    "success": True,
                    "analysis": existing["report_content"],
                    "analysis_date": existing["analysis_date"],
                    "is_cached": True,
                }
        else:
            logger.info(f"[趋势分析] force_refresh=True，强制重新生成: platform={platform}, category={category}")

        # 2. V24.1: 优先从 ranking_books 表读取（有完整 description/status/words 字段，供 AI 逐本分析使用）
        # JSON 快照作为降级（旧快照可能缺少 description，导致 user_content 数据量不足）
        data_source = None
        latest_date = datetime.now().strftime("%Y-%m-%d")

        try:
            db_books = await RankingService.get_books(
                platform=platform, rank_type=rank_type,
                gender=gender, category=category, limit=max(analyze_count, 30) if analyze_count > 0 else 100
            )
            if db_books:
                books_data = []
                books_data = [
                    _snapshot_entry(b, {
                        "description": _decrypt_pua_text(b.description or ""),
                        "status": b.status or "",
                        "words": b.words or 0,
                    })
                    for b in db_books
                ]
                data_source = {
                    "books": books_data,
                    "total": len(books_data),
                }
                _save_to_history(platform, rank_type, gender, category, books_data)
                logger.info(f"[趋势分析] 从 ranking_books 表读取成功: {len(books_data)} 本书")
        except Exception as e:
            logger.warning(f"[趋势分析] 从 ranking_books 表读取失败: {e}")

        # 降级：ranking_books 表没有数据时，从 JSON 快照读取
        if not data_source or not data_source.get("books"):
            logger.info(f"[趋势分析] ranking_books 表不可用，降级从 JSON 快照读取: {platform}/{rank_type}/{gender}/{category}")
            dates = _list_history_dates(platform, rank_type, gender, category, 90)
            if dates:
                latest_date = sorted(dates, reverse=True)[0]
                data_source = _read_history(platform, rank_type, gender, category, latest_date)

        if not data_source or not data_source.get("books"):
            return {
                "success": False,
                "analysis": f"暂无【{category}】品类的榜单数据，请先在「AI 扫榜」主页点击【立即同步】同步数据。",
                "is_cached": False,
            }

        # V24.0: 分析全量书籍（原 [:15] 硬截断导致30本只分析15本）
        all_books = data_source["books"]
        books = all_books[:analyze_count] if analyze_count > 0 else all_books

        # V24.0: 逐本输出书名+作者+热度+收藏+标签+简介，供 rankingScanPrompt 逐本分析使用
        # V24.1: 为了保证四阶段都能完整输出，分两层：
        #   - TOP10 详细书（每本包含完整简介 300字）供详细拆解
        #   - 11~30 名摘要（每本 50字简介）
        # 这样避免逐本拆解吃掉所有 token，导致第3/4阶段被截断
        top_n = min(10, len(books))
        summary_start = top_n
        books_str_lines = []
        # TOP10 详细
        books_str_lines.append(f"===== 第一部分：TOP{top_n} 详细数据（逐本深度拆解使用）=====")
        for i, b in enumerate(books[:top_n]):
            tags_list = b.get("tags") or []
            tags_str = "、".join([str(t) for t in tags_list]) if tags_list else "无"
            desc = (b.get("description") or "").strip()
            if len(desc) > 300:
                desc = desc[:300] + "..."
            status = b.get("status") or "未知"
            words = b.get("words") or 0
            books_str_lines.append(
                f"【TOP{i+1} 第{b.get('rank',i+1)}名】《{b.get('name','未知')}》\n"
                f"作者: {b.get('author','未知')} | {_format_readers(b)} | 收藏: {b.get('collectionCount',0)} | 字数: {words} | 状态: {status}\n"
                f"标签: {tags_str}\n"
                f"简介: {desc if desc else '（暂无简介）'}"
            )
        # 11~30 摘要
        if len(books) > summary_start:
            books_str_lines.append(f"\n===== 第二部分：{summary_start+1}~{len(books)} 名摘要（市场趋势参考）=====")
            for i, b in enumerate(books[summary_start:]):
                idx = summary_start + i + 1
                tags_list = b.get("tags") or []
                tags_str = "、".join([str(t) for t in tags_list[:5]]) if tags_list else "无"
                desc = (b.get("description") or "").strip()
                if len(desc) > 80:
                    desc = desc[:80] + "..."
                books_str_lines.append(
                    f"TOP{idx} 《{b.get('name','未知')}》| 作者:{b.get('author','未知')} | {_format_readers(b)} | 收藏:{b.get('collectionCount',0)} | 标签:{tags_str} | 简介:{desc if desc else '无'}"
                )
        books_str = "\n\n".join(books_str_lines)

        tags_counter: Dict[str, int] = {}
        for b in books:
            for t in (b.get("tags") or []):
                tags_counter[t] = tags_counter.get(t, 0) + 1
        top_tags = sorted(tags_counter.items(), key=lambda x: x[1], reverse=True)[:10]
        tags_str = ", ".join([f"{t}({c})" for t, c in top_tags]) if top_tags else "暂无标签数据"

        # 从配置加载自定义扫榜提示词
        # V24.0: 优先使用 rankingScanPrompt（与前端"扫榜"Tab一致），降级到 marketAnalysisPrompt
        from app.core.llm_helper import load_model_config, call_llm
        config = load_model_config()
        # 2026-10-23 提示词统一 skill：<根>/skills/ranking_scan_prompt/SKILL.md 优先，
        # 其次旧配置（向后兼容），最后 marketAnalysisPrompt 兜底。
        from app.core.prompt_registry import get_prompt as _get_prompt
        custom_system_prompt = _get_prompt(
            "ranking_scan_prompt",
            config.get("rankingScanPrompt", "") or config.get("marketAnalysisPrompt", ""),
        )

        # V24.0: 日志打印 custom_system_prompt 前100字符 + 长度，便于排查提示词是否加载
        logger.info(f"[趋势分析] 加载 system prompt: length={len(custom_system_prompt)}, "
                     f"prefix={(custom_system_prompt[:60]+'...') if len(custom_system_prompt)>60 else custom_system_prompt}")

        # 构建用户消息：提供 rankingScanPrompt 能识别的结构化字段
        user_content = f"""当前分析对象：
分类名称：
{category}

榜单小说数量：
{len(books)}本（已全量纳入分析，分两部分提供）

每本小说数据：
* 小说名称
* 作者
* 简介
* 标签
* 排名
* 在读人数（每本写成"在读: N"；平台榜单口径的在读，不是周点击。写成"在读: 未取到"的就是没有数据，不要据此推断周点击、也不要折算成任何点击量）
* 收藏数（collectionCount）
* 状态、字数（无免费章节正文，请你根据简介+热度+标签合理推断"前十章"的常见钩子结构）

【数据组织方式（重要！）】
* 第一部分 TOP{top_n}：详细数据，供第二阶段逐本深度拆解使用（每本拆解需写完整）
* 第二部分 {summary_start+1}~{len(books)} 名：摘要数据，供第一阶段市场趋势提炼使用，第二阶段不用逐本拆解，只概括即可（避免输出过长）

【详细书籍列表】
{books_str}

【热门标签分布】
{tags_str}

【快照日期】{latest_date}

【输出长度约束（严格遵守，否则会截断）】
为了保证四阶段完整输出，请按以下长度控制：
- 第一阶段（市场趋势分析）：控制在 1500 字以内
- 第二阶段（逐本拆解）：
  - TOP1~{top_n}：每本控制在 200~250 字（按四小项：剧情结构、核心爽点、爆款原因、可借鉴规律）
  - TOP{top_n+1}~{len(books)}：不用逐本拆解，只做整体归纳 500 字以内
- 第三阶段（爆款公式）：控制在 500 字以内
- 第四阶段（原创创意 3 个方案）：每个方案 300~500 字

请严格按照 system prompt 中定义的四阶段流程输出：
第一阶段：分析该分类市场趋势（核心爽点TOP10表格 + 市场元素地图）
第二阶段：逐本拆解（TOP1~{top_n} 每本完整输出，TOP{top_n+1}~{len(books)} 整体概括）
第三阶段：总结该分类爆款公式
第四阶段：生成3个原创创意方案（包含书名、一句话卖点、简介、核心爽点、市场切入口、与当前爆款的区别）"""

        # 构建消息：有自定义提示词时用 system+user，否则降级为纯 user
        if custom_system_prompt and custom_system_prompt.strip():
            messages = [
                {"role": "system", "content": custom_system_prompt},
                {"role": "user", "content": user_content},
            ]
        else:
            messages = [{"role": "user", "content": user_content}]

        logger.info(f"[趋势分析] messages: system_len={len(messages[0]['content']) if len(messages)>1 and messages[0]['role']=='system' else 0}, "
                     f"user_len={len(messages[-1]['content'])}, "
                     f"messages_count={len(messages)}")

        # V24.0: max_tokens 升级到 12000（原2000/8000不足以装4阶段完整输出）；use_cache=False（每次强制重新生成）
        report_markdown = await call_llm(
            messages=messages,
            temperature=0.7,
            max_tokens=12000,
            use_cache=False,
        )

        # 3. 持久化写入数据库：force_refresh=True 时用 INSERT OR REPLACE 覆盖今日旧报告
        async with aiosqlite.connect(str(DATABASE_PATH)) as db:
            await db.execute(
                """INSERT OR REPLACE INTO trend_reports
                   (platform, category, report_content, analysis_date)
                   VALUES (?, ?, ?, ?)""",
                (platform, category, report_markdown, analysis_date),
            )
            await db.commit()

        logger.info(f"[趋势分析] 报告已生成并持久化: platform={platform}, category={category}, date={analysis_date}, "
                     f"report_len={len(report_markdown)} chars")
        return {
            "success": True,
            "analysis": report_markdown,
            "analysis_date": analysis_date,
            "is_cached": False,
        }

    except Exception as e:
        logger.error(f"[趋势分析] 生成并保存失败: {e}")
        return {"success": False, "error": str(e), "analysis": f"大模型调用失败: {str(e)[:200]}"}


# 用户裁定（2026-11-11）：种子库自愈已随「严格禁止模拟假数据」裁定移除


# ============================================================
# 跨平台多榜 AI 解读工作台（支持多平台多分类组合 + SSE 四阶段流式 + 持久化解读记录）
# ============================================================


class MultiBoardSelection(BaseModel):
    platform: str = "fanqie"
    rank_type: str = "阅读榜"
    gender: str = "male"
    category: str = ""
    label: str = ""


class MultiBoardInsightRequest(BaseModel):
    boards: List[MultiBoardSelection] = Field(default_factory=list)
    focus: str = ""
    model: str = ""
    models: List[str] = Field(default_factory=list)
    provider: str = ""
    depth: str = "standard"


@router.post("/multi-insight/stream")
async def multi_board_insight_stream(req: MultiBoardInsightRequest):
    """跨平台多榜联合 AI 解读（SSE 四阶段实时流：取榜 → 读榜与统计 → 思考/多模型联合研判 → 写报告）。"""
    from fastapi.responses import StreamingResponse
    from app.services.multi_board_insight_service import stream_multi_board_insight

    boards_payload = [b.model_dump() for b in req.boards]
    return StreamingResponse(
        stream_multi_board_insight(
            boards_payload,
            focus=req.focus,
            model=req.model,
            models=req.models,
            provider=req.provider,
            depth=req.depth,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/multi-insight/records")
async def list_multi_board_insight_records(limit: int = Query(50, ge=1, le=200)):
    """获取跨平台多榜 AI 解读历史记录列表（按时间倒序）。"""
    from app.services.multi_board_insight_service import list_insight_records

    return {"success": True, "records": list_insight_records(limit=limit)}


@router.get("/multi-insight/records/{record_id}")
async def get_multi_board_insight_record(record_id: str):
    """获取单条跨平台多榜 AI 解读完整记录。"""
    from app.services.multi_board_insight_service import get_insight_record

    rec = get_insight_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该解读记录")
    return {"success": True, "record": rec}


@router.post("/multi-insight/board-stats")
async def get_multi_board_insight_stats(req: MultiBoardInsightRequest):
    """批量获取候选榜单的本地书籍数量与最近更新时间。"""
    from app.services.multi_board_insight_service import get_candidate_board_stats

    boards_payload = [b.model_dump() for b in req.boards]
    stats = await asyncio.to_thread(get_candidate_board_stats, boards_payload)
    return {"success": True, "stats": stats}


@router.delete("/multi-insight/records/{record_id}")
async def delete_multi_board_insight_record(record_id: str):
    """删除一条跨平台多榜 AI 解读记录。"""
    from app.services.multi_board_insight_service import delete_insight_record

    ok = delete_insight_record(record_id)
    return {"success": ok}


# ============================================================
# 红果短剧（短剧创作者中心 shortdramas.com）官方登录与会话管理
# 会话 Fernet 加密存储；状态接口只回元数据，不回显会话内容/长度。
# 桌面壳内嵌登录与非桌面壳 Playwright 可见窗口登录共用同一套存储/状态。
# ============================================================

class HongguoCookieRequest(BaseModel):
    cookie: str


@router.get("/hongguo-auth/status")
async def get_hongguo_auth_status():
    """查询短剧创作者中心登录状态（logged_in/saved_at/last_verified_at/needs_relogin/login_url）。"""
    from app.services.ranking_sources import hongguo

    return {"success": True, **hongguo.get_auth_status()}


@router.post("/hongguo-auth/login/start")
async def start_hongguo_login():
    """非桌面壳兜底：Playwright 打开官方页可见窗口，用户以手机号验证码/密码登录。

    轮询会话并 verify 通过才加密保存；凭据不进日志、不回显。
    """
    from app.services.hongguo_login import hongguo_login_service

    status = await hongguo_login_service.start_login()
    return {"success": True, **status}


@router.get("/hongguo-auth/login/status")
async def get_hongguo_login_status():
    """查询官方登录流程状态（idle/waiting/success/error/timeout/cancelled）。"""
    from app.services.hongguo_login import hongguo_login_service
    from app.services.ranking_sources import hongguo

    return {
        "success": True,
        **hongguo_login_service.get_status(),
        "auth": hongguo.get_auth_status(),
    }


@router.post("/hongguo-auth/login/cancel")
async def cancel_hongguo_login():
    """取消进行中的官方登录流程并关闭登录窗口。"""
    from app.services.hongguo_login import hongguo_login_service

    status = await hongguo_login_service.cancel()
    return {"success": True, **status}


@router.post("/hongguo-auth/cookie")
async def save_hongguo_cookie(req: HongguoCookieRequest):
    """桌面壳内嵌登录回传会话：实测校验通过才加密保存（兼容既有调用）。"""
    from app.services.ranking_sources import hongguo

    cookie_str = (req.cookie or "").strip()
    if not cookie_str:
        raise HTTPException(status_code=400, detail="请登录短剧创作者中心")
    ok, msg, sample_count = await asyncio.to_thread(hongguo.verify_cookie, cookie_str)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    hongguo.save_cookie(cookie_str, verified=True)
    return {
        "success": True,
        "message": msg,
        "sampleCount": sample_count,
        "loggedIn": True,
        **hongguo.get_auth_status(),
    }


@router.delete("/hongguo-auth/cookie")
async def clear_hongguo_cookie():
    """退出登录：清空已保存的短剧创作者中心会话（加密文件与旧明文一并删）。"""
    from app.services.ranking_sources import hongguo

    hongguo.clear_cookie()
    return {"success": True, "loggedIn": False, **hongguo.get_auth_status()}


