"""
V10.2 搜索系统 API 路由

提供：
1. GET /ranking/search              - 混合检索书籍（本地DB保底 + 爬虫辅助）+ 作者权重元数据
2. GET /ranking/search-author       - 按作者搜索：通过Playwright无头浏览器实时调用番茄API（不读本地DB缓存）
3. POST /ranking/{book_id}/upload-fulltext  - 触发全文深度拆书（异步）
"""
import asyncio
import logging
import time
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
import aiosqlite
import httpx
from urllib.parse import quote

from app.services.pinyin_search import is_latin_query, pinyin_match_tokens, pinyin_tokens
from app.services.crawler_simple import crawler_manager
from app.services.author_profile_service import AuthorProfileService, weight_to_tier
from app.services.fanqie_browser_proxy import fanqie_browser_proxy
from app.services.nyxz188_client import nyxz188_client
from app.core.paths import CRAWLER_DB_PATH

logger = logging.getLogger(__name__)


def _clean_book_dict(book: dict) -> dict:
    """榜单书文本共享清洗（PUA 解密+形近纠偏，唯一真源 pua_mapping）。

    本地库直读/App 明文/外部补充三轨此前都不清洗，存量「让我夫考试」
    在全局搜索里原样透传；现三轨合并后统一过这一份。
    """
    try:
        from app.services.pua_mapping import clean_ranking_text

        for key in ("title", "author", "category", "sub_category",
                    "synopsis", "last_chapter_title", "status"):
            if isinstance(book.get(key), str) and book[key]:
                book[key] = clean_ranking_text(book[key])
    except Exception as exc:  # noqa: BLE001
        logger.debug("[RankingSearch] 文本清洗忽略: %s", exc)
    return book
router = APIRouter(prefix="/ranking", tags=["双轨搜索"])


# ============================================================
# Pydantic 模型：前端缓存请求（强校验，禁止原始 Dict 写入）
# ============================================================

class CacheBookItem(BaseModel):
    """番茄API单本书籍数据"""
    book_id: str
    book_name: str = ""
    author: str = ""
    word_count: int = 0
    read_count: int = 0
    creation_status: int = 1  # 0=完本, 1=连载中
    category: str = ""
    book_abstract: str = ""
    last_chapter_title: str = ""
    last_chapter_time: int = 0  # Unix timestamp (seconds)
    thumb_url: str = ""


class CacheAuthorInfo(BaseModel):
    """番茄API作者信息"""
    user_id: str = ""
    name: str = ""
    avatar_uri: str = ""
    book_count: int = 0
    fans_count: int = 0
    word_count: int = 0
    creation_days: int = 0
    introduction: str = ""


class CacheAuthorSearchRequest(BaseModel):
    """前端缓存请求体"""
    author_info: CacheAuthorInfo
    books: list[CacheBookItem] = Field(default_factory=list)
    platform: str = "fanqie"
    search_alias: str = ""  # 用户输入的原始搜索词


# ============================================================
# 辅助函数
# ============================================================

async def _ensure_author_cache_table(db: aiosqlite.Connection):
    """确保 author_search_cache 表存在"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS author_search_cache (
            user_id TEXT PRIMARY KEY,
            name TEXT,
            avatar_url TEXT,
            book_count INTEGER DEFAULT 0,
            fans_count INTEGER DEFAULT 0,
            total_word_count INTEGER DEFAULT 0,
            creation_days INTEGER DEFAULT 0,
            introduction TEXT,
            platform TEXT DEFAULT 'fanqie',
            search_alias TEXT,
            updated_at TEXT
        )
    """)
    await db.commit()


async def _ensure_ranking_books_columns(db: aiosqlite.Connection):
    """确保 ranking_books 表有 last_chapter_title 列（V10 增量）"""
    try:
        await db.execute("ALTER TABLE ranking_books ADD COLUMN last_chapter_title TEXT DEFAULT ''")
        await db.commit()
    except Exception as exc:
        logger.debug("[ranking_search] Suppressed: %s", exc)


async def _fetch_author_cache(db: aiosqlite.Connection, author_name: str, platform: str) -> dict | None:
    """从 author_search_cache 表获取缓存的作者信息（严格精确匹配 name = ?）"""
    try:
        await _ensure_author_cache_table(db)
        cursor = await db.execute(
            """SELECT user_id, name, avatar_url, book_count, fans_count,
                      total_word_count, creation_days, introduction, platform
               FROM author_search_cache
               WHERE name = ? AND platform = ?
               ORDER BY fans_count DESC LIMIT 1""",
            (author_name, platform)
        )
        row = await cursor.fetchone()
        if row:
            return {
                "user_id": row[0],
                "name": row[1] or "",
                "avatar_url": row[2] or "",
                "book_count": row[3] or 0,
                "fans_count": row[4] or 0,
                "total_word_count": row[5] or 0,
                "creation_days": row[6] or 0,
                "introduction": row[7] or "",
                "platform": row[8] or "fanqie",
            }
    except Exception as e:
        logger.warning(f"读取作者缓存失败: {e}")
    return None


# 榜单拼音索引缓存：按 crawler.db 文件指纹+平台缓存预计算 token，
# 榜单同步改库后指纹变化自动重建；几千行量级扫描毫秒级。
_PINYIN_INDEX: dict = {}

_RANKING_COLS = """book_id, name, author, category, sub_category, words, status,
                   platform, heat, cover_url, description, rank, rank_type, gender,
                   weekly_clicks, collection_count, updated_at, last_chapter_title"""


async def _pinyin_index(db: aiosqlite.Connection, platform: str) -> list:
    try:
        st = CRAWLER_DB_PATH.stat()
        fingerprint = (st.st_mtime_ns, st.st_size, platform)
    except OSError:
        fingerprint = (0, 0, platform)
    cached = _PINYIN_INDEX.get("entry")
    if cached and cached[0] == fingerprint:
        return cached[1]
    entries = []
    rows = await db.execute(
        f"SELECT {_RANKING_COLS} FROM ranking_books WHERE platform = ? ORDER BY heat DESC",
        (platform,),
    )
    async for row in rows:
        entries.append((
            dict(row),
            pinyin_tokens(row["name"] or ""),
            pinyin_tokens(row["author"] or ""),
        ))
    _PINYIN_INDEX["entry"] = (fingerprint, entries)
    return entries


async def _search_local_db(query: str, platform: str, limit: int = 30) -> list[dict]:
    """
    第一轨：本地 crawler.db 模糊检索（抗反爬，<5ms）

    支持模糊匹配：书名或作者名包含搜索词即可匹配；拉丁输入（拼音）
    另走拼音索引补充：书名/作者全拼、首字母、多音字均可搜。
    """
    results = []
    seen_ids = set()
    try:
        async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
            db.row_factory = aiosqlite.Row

            # 模糊匹配书名或作者名（%/_/\ 是 LIKE 通配符，用户搜「%」
            # 不许变成全表匹配；转义后按字面搜）
            _esc = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_query = f"%{_esc}%"
            rows = await db.execute(
                f"""SELECT {_RANKING_COLS}
                   FROM ranking_books
                   WHERE (name LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\') AND platform = ?
                   ORDER BY heat DESC
                   LIMIT ?""",
                (like_query, like_query, platform, limit)
            )
            async for row in rows:
                bid = row["book_id"]
                if bid in seen_ids:
                    continue
                seen_ids.add(bid)
                results.append(_row_to_book_dict(row, "local_database"))

            if is_latin_query(query) and len(results) < limit:
                for row_dict, name_tokens, author_tokens in await _pinyin_index(db, platform):
                    if len(results) >= limit:
                        break
                    bid = row_dict["book_id"]
                    if bid in seen_ids:
                        continue
                    if pinyin_match_tokens(name_tokens, query) or pinyin_match_tokens(author_tokens, query):
                        seen_ids.add(bid)
                        results.append(_row_to_book_dict(row_dict, "local_database_pinyin"))
    except Exception as e:
        logger.error(f"本地数据库搜索失败，自动降级到纯爬虫模式: {e}")
    return results


async def _resolve_pinyin_author(query: str, platform: str) -> str | None:
    """拼音作者名 → 本地榜单真实作者名（按热度取最靠前命中作者）。"""
    if not is_latin_query(query):
        return None
    try:
        async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
            db.row_factory = aiosqlite.Row
            for row_dict, _name_tokens, author_tokens in await _pinyin_index(db, platform):
                author = (row_dict.get("author") or "").strip()
                if author and pinyin_match_tokens(author_tokens, query):
                    return author
    except Exception as e:
        logger.warning(f"拼音作者解析失败 [{query}]: {e}")
    return None


# ============================================================
# 搜索性能优化：结果缓存（5分钟TTL，LRU 100条）
# ============================================================

_SEARCH_CACHE: dict[str, tuple[float, dict]] = {}
_SEARCH_CACHE_MAX = 100
_SEARCH_CACHE_TTL = 300  # 5分钟


def _cache_get(key: str) -> dict | None:
    entry = _SEARCH_CACHE.get(key)
    if entry and (time.time() - entry[0]) < _SEARCH_CACHE_TTL:
        return entry[1]
    if entry:
        del _SEARCH_CACHE[key]
    return None


def _cache_put(key: str, data: dict):
    if len(_SEARCH_CACHE) >= _SEARCH_CACHE_MAX:
        oldest = min(_SEARCH_CACHE, key=lambda k: _SEARCH_CACHE[k][0])
        del _SEARCH_CACHE[oldest]
    _SEARCH_CACHE[key] = (time.time(), data)


# ============================================================
# API 端点
# ============================================================


# ── 搜索结果数据补齐 ──────────────────────────────────────────────
# 番茄 App 搜索接口只给书名/作者/封面/简介/状态，字数与在读不下发
# （2026-12-22 用户截图：19 条只有本地榜单那本有热度/字数，其余全 0）。
# 对缺数据的远程书并发拉详情接口补齐，30 分钟缓存，整体限时；
# 补不到保持 0，前端明示「源站未提供」，不写假数据。
_DETAIL_CACHE: dict[str, tuple[float, dict]] = {}
_DETAIL_TTL = 1800.0


def _parse_read_count_text(text: str) -> int:
    t = (text or "").strip()
    try:
        if "万" in t:
            return int(float(t.split("万")[0]) * 10000)
        digits = "".join(ch for ch in t if ch.isdigit())
        return int(digits) if digits else 0
    except (ValueError, TypeError):
        return 0


async def _enrich_missing_book_data(books: list[dict], limit: int = 20) -> None:
    """给缺字数/热度的番茄书补详情数据（原地修改，失败静默保持原样）。"""
    targets = [
        b for b in books
        if b.get("platform_book_id") and (not b.get("word_count") or not b.get("heat"))
    ][:limit]
    if not targets:
        return
    try:
        from app.services.fanqie_app_client import fanqie_app_client
    except Exception:
        return
    sem = asyncio.Semaphore(5)

    async def _one(book: dict) -> None:
        bid = str(book["platform_book_id"]).replace("fanqie_", "")
        now = time.time()
        cached = _DETAIL_CACHE.get(bid)
        if cached and now - cached[0] < _DETAIL_TTL:
            detail = cached[1]
        else:
            async with sem:
                try:
                    detail = await asyncio.wait_for(
                        fanqie_app_client.get_book_detail_extended(bid), timeout=6.0
                    )
                except Exception:
                    return
            if detail and (detail.get("word_count") or detail.get("read_count_text")):
                _DETAIL_CACHE[bid] = (now, detail)
        if not detail:
            return
        if not book.get("word_count") and detail.get("word_count"):
            book["word_count"] = int(detail["word_count"])
        heat = _parse_read_count_text(detail.get("read_count_text") or "")
        if not book.get("heat") and heat:
            book["heat"] = heat
            book["read_count"] = heat
        if detail.get("status"):
            book["status"] = detail["status"]
        if (not book.get("category") or book.get("category") == "未知") and detail.get("category"):
            book["category"] = detail["category"]
        if not book.get("last_chapter_title") and detail.get("last_chapter_title"):
            book["last_chapter_title"] = detail["last_chapter_title"]
        if not book.get("chapter_count") and detail.get("chapter_count"):
            book["chapter_count"] = int(detail["chapter_count"])
        book["data_enriched"] = bool(book.get("word_count") or book.get("heat"))

    try:
        await asyncio.wait_for(
            asyncio.gather(*[_one(b) for b in targets], return_exceptions=True),
            timeout=10.0,
        )
    except asyncio.TimeoutError:
        logger.warning("[RankingSearch] 详情补齐超时，已补到的先用")

@router.get("/search")
async def search_ranking_books_and_authors(
    query: str = Query(..., description="搜索关键词（书名或作者名）"),
    platform: str = Query("fanqie", description="目标平台：fanqie / qidian / jjwxc ..."),
):
    """
    V10.3 高性能混合搜索：
    - 第一轨：本地DB（<5ms）
    - 第二轨+第三轨：爬虫 + nyxz188 并行（总超时2s）
    - 作者画像：并行获取（总超时3s）
    - 搜索结果缓存5分钟
    """
    query = (query or "").strip()
    if not query:
        return {"success": True, "results": [], "author_metadata": {}}
    cache_key = f"{platform}:{query}"
    cached = _cache_get(cache_key)
    if cached:
        return cached

    try:
        results = []
        local_book_ids = set()

        # 1. 第一轨：本地数据库精确检索保底（<5ms，永远执行）
        def _canon(bid: str) -> str:
            s = str(bid or "").strip()
            for _pfx in ("fanqie_", "qidian_", "jjwxc_", "qimao_", "faloo_", "yanyan_", "zhihu_yanyan_"):
                if s.startswith(_pfx):
                    return s[len(_pfx):]
            return s

        local_books = await _search_local_db(query, platform)
        for book in local_books:
            local_book_ids.add(_canon(book["platform_book_id"]))
            results.append(book)

        # 拼音输入远程通道搜不到：本地拼音命中后拿最热命中书名去远程补全；
        # 本地无命中才原样远程（英文书名等）。
        remote_query = query
        if is_latin_query(query) and local_books:
            remote_query = _clean_book_dict(dict(local_books[0])).get("title") or query

        # 2. 主实时通道：番茄 App 端搜索协议（明文、零 PUA、无需浏览器）
        app_search_books: list[dict] = []
        if platform == "fanqie":
            try:
                from app.services.fanqie_app_client import fanqie_app_client
                raw_app_books = await asyncio.wait_for(
                    fanqie_app_client.search_books(remote_query, offset=0, limit=20),
                    timeout=8.0,
                )
                for b in raw_app_books:
                    app_search_books.append({
                        "title": b["title"],
                        "author": b["author"],
                        "platform_book_id": b["book_id"],
                        "status": b["status"],
                        "word_count": b.get("word_count", 0),
                        "heat": b.get("read_count", 0),
                        "read_count": b.get("read_count", 0),
                        "chapter_count": b.get("chapter_count", 0),
                        "score": b.get("score", ""),
                        "category": b["category"] or "未知",
                        "cover_url": b["cover_url"],
                        "synopsis": b["abstract"],
                        "platform": platform,
                        "source": "fanqie_app",
                        "offline_available": b.get("offline_available", False),
                    })
            except Exception as app_err:
                logger.warning(f"番茄 App 端搜索降级 [{query}]: {app_err}")

        # 合并番茄 App 端实时结果（优先放在结果中，去重）
        for book in app_search_books:
            bid = _canon(book.get("platform_book_id", ""))
            if bid and bid not in local_book_ids:
                results.append(book)
                local_book_ids.add(bid)

        # 3. 外部补充：仅在非番茄或 App 通道无结果时尝试 nyxz188（1秒超时）
        skip_external = len(results) >= 10 or len(app_search_books) > 0

        async def _nyxz_search() -> list[dict]:
            if skip_external:
                return []
            try:
                return await nyxz188_client.search_novels(remote_query, novel_only=True)
            except Exception as e:
                logger.warning(f"nyxz188 搜索降级: {e}")
                return []

        try:
            nyxz_books = await asyncio.wait_for(_nyxz_search(), timeout=1.0)
        except asyncio.TimeoutError:
            logger.warning(f"nyxz188 搜索超时(1s)，使用本地结果 [{query}]")
            nyxz_books = []

        # 合并nyxz188结果
        for book in (nyxz_books or []):
            bid = _canon(book.get("platform_book_id", ""))
            if bid and bid not in local_book_ids:
                book_title = (book.get("title") or "").strip()
                book_author = (book.get("author") or "").strip()
                if remote_query in book_title or remote_query in book_author:
                    results.append(book)
                    local_book_ids.add(bid)

        # 3. 作者画像：并行获取，总超时1秒（结果>15条时跳过，速度优先）
        unique_authors = list({b.get("author", "") for b in results if b.get("author")})[:5]
        author_metadata = {}

        async def _fetch_profile(auth: str) -> tuple[str, dict]:
            try:
                profile = await AuthorProfileService.fetch_and_cache_author_profile(auth, platform)
                return auth, profile
            except Exception:
                return auth, {"calculated_weight": 1.0}

        if unique_authors and len(results) <= 15:
            try:
                profiles = await asyncio.wait_for(
                    asyncio.gather(*[_fetch_profile(a) for a in unique_authors]),
                    timeout=1.0
                )
                author_metadata = dict(profiles)
            except asyncio.TimeoutError:
                author_metadata = {a: {"calculated_weight": 1.0} for a in unique_authors}
        elif unique_authors:
            author_metadata = {a: {"calculated_weight": 1.0} for a in unique_authors}

        if platform == "fanqie":
            await _enrich_missing_book_data(results)
        response = {
            "success": True,
            "results": [_clean_book_dict(b) for b in results],
            "author_metadata": author_metadata,
        }
        _cache_put(cache_key, response)
        return response
    except Exception as e:
        logger.error(f"混合搜索失败 [{platform}/{query}]: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"混合搜索失败: {e}")


@router.get("/search-author")
async def search_by_author(
    author: str = Query(..., description="作者名（精确搜索词）"),
    platform: str = Query("fanqie", description="目标平台"),
):
    """
    V10.2 作者搜索：通过Playwright无头浏览器实时调用番茄API。

    不读本地DB缓存，所有数据实时抓取，确保时效性准确性。
    严格精确搜索：只返回作者名与搜索词完全匹配的结果。

    返回:
        - author_info: {name, avatar_url, works_count, total_words, fans_count, ...}
        - books: [{title, author, platform_book_id, status, word_count, ...}]
    """
    try:
        # 拼音作者名先解析成本地榜单真实作者名再走精确搜索；
        # 解析不到直接明示未找到，不拿拼音去远程精确匹配白等。
        if is_latin_query(author):
            resolved = await _resolve_pinyin_author(author.strip(), platform)
            if not resolved:
                return {
                    "success": True,
                    "author_info": None,
                    "books": [],
                    "is_exact_match": False,
                    "message": f"未找到作者「{author}」的精确匹配结果",
                }
            author = resolved
        # ===== 主通道：番茄 App 端协议（明文、无需浏览器；与 Fanqie Downloader 同源）=====
        app_channel_ok = False
        app_books: list[dict] = []
        if platform == "fanqie":
            try:
                from app.services.fanqie_app_client import fanqie_app_client
                app_books = await fanqie_app_client.search_by_author(author)
                app_channel_ok = True
            except Exception as app_err:
                logger.warning(f"App 端作者搜索失败，回退网页通道 [{author}]: {app_err}")

        if app_channel_ok:
            if not app_books:
                # App 通道正常返回但无精确匹配作者（例如用户搜的是书名「十日终焉」），
                # 立即返回空结果，绝不回退到会卡死 30s 的 Playwright 浏览器。
                return {
                    "success": True,
                    "author_info": None,
                    "books": [],
                    "is_exact_match": False,
                    "message": f"未找到作者「{author}」的精确匹配结果",
                }
            books = [{
                "title": b["title"],
                "author": b["author"],
                "platform_book_id": b["book_id"],
                "status": b["status"],
                "word_count": b.get("word_count", 0),
                "heat": b.get("read_count", 0),
                "category": b["category"] or "未知",
                "cover_url": b["cover_url"],
                "synopsis": b["abstract"],
                "last_chapter_title": "",
                "updated_at": "",
                "platform": platform,
                "source": "fanqie_app",
            } for b in app_books]
            await _enrich_missing_book_data(books)
            total_words = sum(b.get("word_count", 0) for b in books)
            completed_count = sum(1 for b in books if "完" in b["status"])
            author_info = {
                "name": author.strip(),
                "avatar_url": "",
                "works_count": len(books),
                "total_words": total_words,
                "completed_count": completed_count,
                "fans_count": 0,
                "creation_days": 0,
                "introduction": "",
                "platform": platform,
            }
            try:
                _best_heat = max((int(b.get("heat", 0) or 0) for b in books), default=0)
                _w = AuthorProfileService.compute_weight_from_stats(
                    total_words, 999, len(books), completed_count, fans_count=0, max_heat=_best_heat,
                )
                author_info["calculated_weight"] = round(_w, 2)
                author_info["tier"] = weight_to_tier(_w)
            except Exception as _we:
                logger.warning(f"作者实力评级计算失败 [{author}]: {_we}")
                author_info["calculated_weight"] = 1.0
                author_info["tier"] = weight_to_tier(1.0)
            return {
                "success": True,
                "author_info": author_info,
                "books": [_clean_book_dict(b) for b in books],
                "is_exact_match": True,
            }

        if platform != "fanqie":
            # 非番茄平台：从本地 ranking_books / daily_ranking_snapshots 精确检索对应平台的作者作品，
            # 严禁调用番茄 API 并篡改 platform 标签造成跨平台污染
            db_conn = await get_standalone_db("crawler")
            try:
                exact_author = author.strip()
                async with db_conn.execute(
                    """
                    SELECT book_id, name, author, status, words, heat, category, cover_url, description,
                           last_chapter_title, updated_at
                    FROM ranking_books
                    WHERE platform = ? AND author = ?
                    ORDER BY heat DESC, rank ASC
                    """,
                    (platform, exact_author),
                ) as cur:
                    rows = await cur.fetchall()
                seen_ids = set()
                local_books = []
                for r in rows:
                    bid = r["book_id"]
                    if bid in seen_ids:
                        continue
                    seen_ids.add(bid)
                    local_books.append({
                        "title": r["name"],
                        "author": r["author"],
                        "platform_book_id": bid,
                        "status": r["status"] or "连载中",
                        "word_count": r["words"] or 0,
                        "heat": r["heat"] or 0,
                        "category": r["category"] or "未知",
                        "cover_url": r["cover_url"] or "",
                        "synopsis": r["description"] or "",
                        "last_chapter_title": r["last_chapter_title"] or "",
                        "updated_at": str(r["updated_at"] or ""),
                        "platform": platform,
                        "source": "local_db",
                    })
                if not local_books:
                    async with db_conn.execute(
                        """
                        SELECT book_id, title, author_name, category_name, synopsis, fetched_at
                        FROM daily_ranking_snapshots
                        WHERE platform = ? AND author_name = ?
                        ORDER BY snapshot_date DESC, current_rank ASC
                        """,
                        (platform, exact_author),
                    ) as snap_cur:
                        srows = await snap_cur.fetchall()
                    for sr in srows:
                        bid = sr["book_id"]
                        if bid in seen_ids:
                            continue
                        seen_ids.add(bid)
                        local_books.append({
                            "title": sr["title"],
                            "author": sr["author_name"],
                            "platform_book_id": bid,
                            "status": "连载中",
                            "word_count": 0,
                            "heat": 0,
                            "category": sr["category_name"] or "未知",
                            "cover_url": "",
                            "synopsis": sr["synopsis"] or "",
                            "last_chapter_title": "",
                            "updated_at": str(sr["fetched_at"] or ""),
                            "platform": platform,
                            "source": "local_snapshot",
                        })
            finally:
                await db_conn.close()

            if not local_books:
                return {
                    "success": True,
                    "author_info": None,
                    "books": [],
                    "is_exact_match": False,
                    "message": f"未在当前平台找到作者「{author}」的精确匹配结果",
                }
            total_words = sum(b.get("word_count", 0) for b in local_books)
            completed_count = sum(1 for b in local_books if "完" in str(b.get("status", "")))
            author_info = {
                "name": author.strip(),
                "avatar_url": "",
                "works_count": len(local_books),
                "total_words": total_words,
                "completed_count": completed_count,
                "fans_count": 0,
                "creation_days": 0,
                "introduction": "",
                "platform": platform,
                "calculated_weight": 1.0,
                "tier": weight_to_tier(1.0),
            }
            return {
                "success": True,
                "author_info": author_info,
                "books": [_clean_book_dict(b) for b in local_books],
                "is_exact_match": True,
            }

        # ===== 兜底通道：无头浏览器实时调用番茄网页 API =====
        api_response = await fanqie_browser_proxy.search_author(author)

        if not api_response:
            return {
                "success": False,
                "author_info": None,
                "books": [],
                "message": "番茄API未返回数据，请稍后重试",
            }

        # 解析 API 响应结构：{code, message, data: {search_author_data_list, search_book_data_list}}
        inner_data = api_response.get("data", {}) if isinstance(api_response, dict) else {}
        if not isinstance(inner_data, dict):
            inner_data = {}
        author_list = inner_data.get("search_author_data_list", [])
        book_list = inner_data.get("search_book_data_list", [])
        if not isinstance(author_list, list):
            author_list = []
        if not isinstance(book_list, list):
            book_list = []

        # 从 book_list 提取作者名（JSON API 仍含 PUA 字符，需解密）
        # 遍历找到第一个有 author 字段的书籍
        resolved_author_name = ""
        for b in book_list:
            if not isinstance(b, dict):
                continue
            raw_author = (b.get("author") or "").strip()
            if raw_author:
                resolved_author_name = crawler_manager.decrypt_text("fanqie", raw_author)
                break

        # 严格精确匹配检查
        is_exact = resolved_author_name == author.strip()

        # 如果既没有精确匹配的书籍，也没有作者列表数据，返回未找到
        if not is_exact and not author_list:
            return {
                "success": True,
                "author_info": None,
                "books": [],
                "is_exact_match": False,
                "message": f"未找到作者「{author}」的精确匹配结果",
            }

        # 从 author_list 提取作者元数据（即使 author 字段为空，user_id/fans_count 等仍可用）
        author_data = author_list[0] if author_list and isinstance(author_list[0], dict) else {}

        # 构建作者信息
        avatar_uri = author_data.get("avatar_uri") or ""
        raw_avatar_url = ""
        if avatar_uri:
            raw_avatar_url = avatar_uri if avatar_uri.startswith("http") else f"https://fanqienovel.com{avatar_uri}"
        avatar_url = f"/api/v1/ranking/cover-proxy?url={quote(raw_avatar_url, safe='')}" if raw_avatar_url else ""

        # 解析书籍列表 — 严格精确搜索：只保留作者名精确匹配的书籍
        books = []
        for b in book_list:
            if not isinstance(b, dict):
                continue
            raw_book_author = (b.get("author") or "").strip()
            book_author = crawler_manager.decrypt_text("fanqie", raw_book_author) if raw_book_author else ""
            # 严格过滤：作者名必须精确匹配
            if book_author != author.strip():
                continue
            # 解析时间戳
            updated_at = ""
            if b.get("last_chapter_time"):
                try:
                    updated_at = datetime.fromtimestamp(b["last_chapter_time"]).isoformat()
                except Exception as exc:
                    logger.debug("[ranking_search] Suppressed: %s", exc)
            # 先尝试从 HTML 提取简介（无 PUA 字符），失败则留空
            # 不使用 PUA 解密降级：映射表可能已过期，会产生乱码导致 AI 分析错误
            try:
                html_abstract = await fanqie_browser_proxy.fetch_book_abstract(str(b.get("book_id") or ""))
            except Exception:
                html_abstract = ""
            synopsis = html_abstract if html_abstract else ""
            books.append({
                "title": crawler_manager.decrypt_text("fanqie", b.get("book_name") or ""),
                "author": book_author,
                "platform_book_id": str(b.get("book_id") or ""),
                "status": "完本" if b.get("creation_status") == 0 else "连载中",
                "word_count": b.get("word_count") or 0,
                "heat": b.get("read_count") or 0,
                "category": b.get("category") or "未知",
                "cover_url": b.get("thumb_url") or "",
                "synopsis": synopsis,
                "last_chapter_title": crawler_manager.decrypt_text("fanqie", b.get("last_chapter_title") or ""),
                "updated_at": updated_at,
                "platform": platform,
                "source": "fanqie_api_live",
            })

        # 构建作者信息汇总
        total_words = sum(b.get("word_count", 0) for b in books)
        completed_count = sum(1 for b in books if "完" in b.get("status", ""))

        # 先尝试从作者主页 HTML 提取简介（无 PUA 字符）
        author_user_id = str(author_data.get("user_id") or "")
        try:
            html_intro = await fanqie_browser_proxy.fetch_author_introduction(author_user_id) if author_user_id else ""
        except Exception:
            html_intro = ""
        # 不使用 PUA 解密降级：映射表可能已过期，会产生乱码导致 AI 分析错误
        introduction = html_intro if html_intro else ""
        author_info = {
            "name": resolved_author_name or author,
            "avatar_url": avatar_url,
            "works_count": len(books),
            "total_words": total_words,
            "completed_count": completed_count,
            "fans_count": author_data.get("fans_count", 0),
            "creation_days": author_data.get("creation_days", 0),
            "introduction": introduction,
            "platform": platform,
        }

        # V11 多维实力评级：基于字数/产出/粉丝/在读热度计算作者权重与段位
        # （作者搜索不含榜单名次，排名传 999 代表“未上榜”，不惩罚）
        try:
            _best_heat = max((int(b.get("heat", 0) or 0) for b in books), default=0)
            _weight = AuthorProfileService.compute_weight_from_stats(
                total_words, 999, len(books), completed_count,
                fans_count=int(author_info["fans_count"] or 0), max_heat=_best_heat,
            )
            author_info["calculated_weight"] = round(_weight, 2)
            author_info["tier"] = weight_to_tier(_weight)
        except Exception as _we:
            logger.warning(f"作者实力评级计算失败 [{author}]: {_we}")
            author_info["calculated_weight"] = 1.0
            author_info["tier"] = weight_to_tier(1.0)

        return {
            "success": True,
            "author_info": author_info if books else None,
            "books": books,
            "is_exact_match": is_exact,
        }
    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        logger.error(f"作者搜索失败 [{platform}/{author}]: {e}\n{error_detail}")
        raise HTTPException(status_code=500, detail=f"作者搜索失败：{str(e) or type(e).__name__}")


def _row_to_book_dict(row: aiosqlite.Row, source: str) -> dict:
    """将数据库行转换为书籍字典"""
    return {
        "title": row["name"],
        "author": row["author"],
        "platform_book_id": row["book_id"],
        "status": row["status"] or "连载中",
        "word_count": row["words"] or 0,
        "current_rank": row["rank"] or 0,
        "category": row["category"] or "未知",
        "sub_category": row["sub_category"] or "",
        "cover_url": row["cover_url"] or "",
        "synopsis": row["description"] or "暂无简介",
        "platform": row["platform"],
        "heat": row["heat"] or 0,
        "weekly_clicks": row["weekly_clicks"] or 0,
        "collection_count": row["collection_count"] or 0,
        "updated_at": row["updated_at"] or "",
        "last_chapter_title": row["last_chapter_title"] or "",
        "source": source,
    }


def _validate_cover_proxy_url(raw_url: str) -> None:
    """校验封面代理 URL：仅允许公网 http/https，拦截环回、私网及云元数据 SSRF。"""
    import ipaddress
    from urllib.parse import urlparse

    parsed = urlparse((raw_url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail="仅支持 http/https 协议的封面地址")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "0.0.0.0", "broadcasthost") or host.endswith(".local") or host.endswith(".internal"):
        raise HTTPException(status_code=403, detail="禁止代理内网或本地地址")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise HTTPException(status_code=403, detail="禁止代理私网或保留 IP 地址")
    except ValueError as _domain_err:
        logger.debug("[CoverProxy] host 为普通域名，非 IP 字面量: %s", _domain_err)


@router.get("/cover-proxy")
async def proxy_cover_image(
    url: str = Query(..., description="原始封面图片URL"),
):
    """
    封面图片代理：绕过浏览器 ORB（Opaque Response Blocking）策略与 bytecdn 防盗链。
    后端代为请求番茄 CDN 图片并返回给前端，支持缓存。
    """
    _validate_cover_proxy_url(url)
    from app.services.fanqie_app_client import normalize_cover_url
    target_url = normalize_cover_url(url)
    _validate_cover_proxy_url(target_url)
    try:
        from urllib.parse import urlparse as _urlparse
        _host = (_urlparse(target_url).hostname or "").lower()
        _is_fanqie_private = _host.endswith("fanqienovel.com") and "private" in _host
        _base_headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
            'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8',
        }
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, trust_env=True, http2=False) as client:
            if _is_fanqie_private:
                from app.services.cookie_manager import cookie_manager
                _fq_cookies = {k: str(v) for k, v in (cookie_manager.load_cookies() or {}).items() if v}
                resp = await client.get(
                    url,
                    headers={**_base_headers, 'Referer': 'https://fanqienovel.com/main/writer/'},
                    cookies=_fq_cookies,
                )
            else:
                # 优先不带 Referer（fqnovelpic / byteimg 签名图带 fanqienovel.com Referer 可能被拒）
                resp = await client.get(target_url, headers=_base_headers)
                if resp.status_code != 200 and target_url != url:
                    resp = await client.get(url, headers={**_base_headers, 'Referer': 'https://fanqienovel.com/'})
                if resp.status_code == 403 and _host.endswith("fanqienovel.com"):
                    from app.services.cookie_manager import cookie_manager
                    _fq_cookies = {k: str(v) for k, v in (cookie_manager.load_cookies() or {}).items() if v}
                    if _fq_cookies:
                        resp = await client.get(
                            url,
                            headers={**_base_headers, 'Referer': 'https://fanqienovel.com/main/writer/'},
                            cookies=_fq_cookies,
                        )
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"封面CDN返回 {resp.status_code}")

            content_type = resp.headers.get('content-type', 'image/jpeg')
            return Response(
                content=resp.content,
                media_type=content_type,
                headers={
                    'Cache-Control': 'public, max-age=86400',
                    'Access-Control-Allow-Origin': '*',
                },
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"封面代理失败 [{target_url[:80]}]: {e}")
        raise HTTPException(status_code=502, detail=f"封面代理失败: {e}")


@router.post("/{book_id}/upload-fulltext")
async def upload_fulltext_for_analysis(book_id: str):
    """已下线：此前为空端点假成功，现明确 410，不再假装提交拆书任务。"""
    raise HTTPException(
        status_code=410,
        detail="全文拆书入口已下线，请使用拆书功能重新发起",
    )


# ============================================================
# nyxz188 聚合书源专用端点（多平台搜索 + 目录）
# ============================================================

@router.get("/nyxz188/search")
async def nyxz188_search(
    query: str = Query(..., description="搜索关键词（书名或作者）"),
    all_types: bool = Query(False, description="是否搜索全部类型（含漫画/听书），默认仅小说"),
):
    """
    nyxz188 多平台聚合搜索。

    支持平台：番茄、七猫、得间、QQ阅读、熊猫、起点（69来源）、喜马拉雅。
    无需 API Key，仅做搜索+目录查询，不读取正文。

    返回:
        - results: 多平台书籍卡片列表（含 media 来源标识）
    """
    try:
        results = await nyxz188_client.search_novels(query, novel_only=not all_types)
        return {
            "success": True,
            "query": query,
            "count": len(results),
            "results": results,
        }
    except Exception as e:
        logger.error(f"[nyxz188] 聚合搜索失败: {e}")
        raise HTTPException(status_code=500, detail=f"nyxz188 搜索失败: {e}")


@router.get("/nyxz188/chapters")
async def nyxz188_chapters(
    book_id: str = Query(..., description="书籍ID（格式如 7132355050277440548_fanqie）"),
):
    """
    nyxz188 章节目录查询。

    返回指定书籍的完整章节列表（含卷名、章节标题、item_id、更新时间）。
    可用于章节数统计、更新频率分析、对标书结构比较等。

    返回:
        - book_id: 书籍ID
        - chapter_count: 总章节数
        - volume_count: 卷数
        - chapters: 章节列表
    """
    try:
        chapters = await nyxz188_client.get_chapter_list(book_id)
        if not chapters:
            return {
                "success": False,
                "message": f"未找到书籍 {book_id} 的目录信息",
                "book_id": book_id,
                "chapter_count": 0,
                "chapters": [],
            }

        volumes = list({ch["volume_name"] for ch in chapters if ch.get("volume_name")})
        return {
            "success": True,
            "book_id": book_id,
            "chapter_count": len(chapters),
            "volume_count": len(volumes),
            "volumes": volumes,
            "first_chapter": chapters[0]["title"] if chapters else "",
            "last_chapter": chapters[-1]["title"] if chapters else "",
            "chapters": chapters,
        }
    except Exception as e:
        logger.error(f"[nyxz188] 目录查询失败: {e}")
        raise HTTPException(status_code=500, detail=f"nyxz188 目录查询失败: {e}")


@router.get("/nyxz188/book-info")
async def nyxz188_book_info(
    book_id: str = Query(..., description="书籍ID"),
):
    """
    nyxz188 书籍结构概览（章节数、卷数、首末章、更新跨度）。

    轻量接口，适合做对标书快速结构分析。
    """
    try:
        info = await nyxz188_client.get_book_info(book_id)
        if not info:
            return {"success": False, "message": f"未找到 {book_id}"}
        return {"success": True, **info}
    except Exception as e:
        logger.error(f"[nyxz188] 书籍概览失败: {e}")
        raise HTTPException(status_code=500, detail=f"nyxz188 书籍概览失败: {e}")
