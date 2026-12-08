"""榜单数据服务"""
import aiosqlite
import hashlib
import json
import os
from typing import List, Optional, Dict
from datetime import datetime, timedelta
from app.core.config import settings
import asyncio

from app.core.database import get_standalone_db, purge_old_ranking_snapshots
from app.services.crawler_simple import UNKNOWN_STATUS
from app.models.ranking import (
    RankingBook, RankingSyncConfig, SYNC_FREQUENCY_OPTIONS,
    _parse_human_readable_number, split_sub_category_and_last_chapter,
)
import logging

logger = logging.getLogger(__name__)


async def get_db_connection() -> aiosqlite.Connection:
    """
    获取数据库连接（v9.7 使用 get_standalone_db，后台任务安全）

    返回独立连接，调用方必须手动 close()。
    """
    return await get_standalone_db("crawler")


# 入库写锁：74 个分类并发写同一 WAL 库时 -shm 映射竞争会让部分连接
# 只读回退（attempt to write a readonly database，2026-10-02 实测）——
# 爬取保持并行，入库串行化（单事务 ~0.3s，对总时长影响可忽略）
_SAVE_LOCK = asyncio.Lock()


def _col(row, name, default=None):
    """按列名安全取值。

    为什么需要：读路径都是 `row["xxx"]`，而 KeyError 会被外层 except 吞掉并
    **返回空列表**——加了新列但某个库还没迁移时，症状是"榜单一片空白"，
    看不出跟列有关。缺列就退回默认值，让榜单照常出。
    """
    try:
        val = row[name]
    except (IndexError, KeyError):
        return default
    return default if val is None else val


# ======================= T-203 数据新鲜度（唯一口径） =======================
# 三档：新鲜 / 陈旧 / 过期。这里只定义「过期」与「刷新失败」这两件后端才说得清的事，
# 「陈旧但还能先渲染」由前端按 elapsed 分档（它才知道自己拿到的缓存有多旧）。
#
# 修之前的病根（T-203 定位）：前端 useRankingStore 用
#   hasFreshCache = Date.now() - cached.timestamp < 24h
# 把"24 小时内取到过的缓存"一律当新鲜直接渲染；后台刷新失败时用户一整天看同一份
# 旧数据，界面还写着"刚刚同步"。后端这边则连"这批是不是旧快照"都不告诉前端。

FRESH_WINDOW_SECONDS = 30 * 60          # < 30 分钟：新鲜，直接用
EXPIRE_WINDOW_SECONDS = 24 * 60 * 60    # > 24 小时：过期，不得当正常数据渲染

STALE_NO_SNAPSHOT = "no_snapshot"        # 压根没有快照（库里 0 行 / 无存档）
STALE_STALE_SNAPSHOT = "stale_snapshot"  # 有快照，但已超过过期窗口
STALE_FETCH_FAILED = "fetch_failed"      # 最近一次拉取失败，手上是更早那次的数据


def as_naive_datetime(value) -> Optional[datetime]:
    """把 datetime / isoformat 字符串归一成本地 naive datetime。

    库里与存档文件里有三种写法（naive、"Z" 结尾、"+00:00" 带偏移），解析不了
    就返回 None（= 时间未知）。绝不在解析失败时 return datetime.now()，
    那等于把"时间未知"洗成"刚刚更新"。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def build_freshness(
    snapshot_at=None,
    *,
    source: str,
    fetched_at=None,
    last_sync_error: Optional[str] = None,
    last_sync_attempt_at=None,
    now: Optional[datetime] = None,
) -> Dict:
    """产出统一的新鲜度字段：fetched_at / snapshot_at / source / stale / stale_reason。

    snapshot_at = 这批数据**真正被采到**的时间（行内 updated_at 最大值、快照 cached_at、
    或刚抓回来的此刻）。判定顺序：

    1. 没有 snapshot_at            -> stale=True, no_snapshot
    2. 距今超过 24 小时            -> stale=True, stale_snapshot
    3. 最近一次拉取失败（且失败时间不早于这份数据）-> stale=True, fetch_failed
    4. 其余                        -> stale=False, stale_reason=None

    为什么 fetch_failed 排在过期之后：过期是数据本身的问题，先把最根本的那条说出来；
    「更新失败」在界面上另有独立标记（连续失败次数由前端记），不靠这个字段兜。
    """
    current = now or datetime.now()
    fetched = as_naive_datetime(fetched_at) or current
    snap = as_naive_datetime(snapshot_at)

    age_seconds = None
    if snap is not None:
        age_seconds = int(max((current - snap).total_seconds(), 0))

    stale = False
    reason = None
    if snap is None:
        stale, reason = True, STALE_NO_SNAPSHOT
    elif age_seconds > EXPIRE_WINDOW_SECONDS:
        stale, reason = True, STALE_STALE_SNAPSHOT
    else:
        attempt = as_naive_datetime(last_sync_attempt_at)
        if last_sync_error and (attempt is None or attempt >= snap):
            stale, reason = True, STALE_FETCH_FAILED

    return {
        "fetched_at": fetched.isoformat(),
        "snapshot_at": snap.isoformat() if snap is not None else None,
        "source": source,
        "stale": stale,
        "stale_reason": reason,
        "age_seconds": age_seconds,
    }


# ======================= T-202：榜单指纹探测 + 快照落库 =======================
# 为什么是"指纹"而不是"看时间字段"：番茄 /api/rank/category/list 只回每本书的
# lastChapterUpdateTime，**整张榜的刷新时间它不给**。社区同类工具所谓"每天 8 点自动更新"
# 说的是它自己的抓取时钟，不是榜单刷新时刻。既然权威时间拿不到，唯一诚实的做法是
# 事后比对内容：榜变了 = 抓到了不一样的东西，此时才算"新快照"；没变就只记"我看过了"。
#
# 探测口径（写进 docs/榜单灌池与指纹探测方案.md，改口径必须同步改文档）：
#   * 探测频率：每 30 分钟拉一次头部（limit=5）；
#   * 指纹字段：前 5 名 bookId 序列 + 各自 read_count（接口真回传的在读数）；
#   * 比较：头部指纹与上次相同 → 只更新 last_checked_at，**不落快照、不算更新**；
#   * 变化 → 立刻全量抓 30 本，落 ranking_books（覆盖当前榜）+ 快照（同一指纹只落一次）；
#   * 兜底：距上次全量抓取满 24 小时强制全量一次（防"头部没动、尾部变了"永远漏检）。
PROBE_HEAD_SIZE = 5               # 指纹取前几名
PROBE_BOARD_SIZE = 30             # 全量抓取条数（接口 Top30）
PROBE_INTERVAL_MINUTES = 30       # 探测频率
FORCE_FULL_INTERVAL_HOURS = 24    # 满 24 小时强制全量一次
FAILING_THRESHOLD = 3             # 连续失败几次算"明确失败状态"

# 4 个维度：男频/女频 × 阅读榜/新书榜。分类取各频道的主要分类（可在调用时覆盖）。
# 不做"每个分类一张榜"：T-202 只要求单榜 Top30 先跑通，分类扩展时往这个元组里加就行。
PROBE_BOARDS = (
    {"gender": "male", "rank_type": "阅读榜", "category": "玄幻脑洞"},
    {"gender": "male", "rank_type": "新书榜", "category": "玄幻脑洞"},
    {"gender": "female", "rank_type": "阅读榜", "category": "古言脑洞"},
    {"gender": "female", "rank_type": "新书榜", "category": "古言脑洞"},
)

# daily_ranking_snapshots 是 V9 时代的表，只有"每日榜"维度；快照指纹/时间是新增的批次信息。
# database.py 不在 T-202 的改动白名单里，所以这里做服务层幂等自愈
# （同 ranking_search._ensure_ranking_books_columns 的既有做法）。
_SNAPSHOT_EXTRA_COLUMNS = (
    ("snapshot_at", "TIMESTAMP"),
    ("fingerprint", "TEXT"),
    ("fetched_at", "TIMESTAMP"),
    ("source", "TEXT"),
)

_SQL_DAILY_SNAPSHOTS = """
    CREATE TABLE IF NOT EXISTS daily_ranking_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        snapshot_date DATE NOT NULL DEFAULT (date('now')),
        platform VARCHAR(50) NOT NULL,
        channel VARCHAR(20) NOT NULL CHECK (channel IN ('male', 'female', 'all', 'mixed')),
        board_name VARCHAR(50) NOT NULL,
        category_name VARCHAR(50) NOT NULL,
        book_id VARCHAR(100) NOT NULL,
        title VARCHAR(255) NOT NULL,
        author_name VARCHAR(100) NOT NULL DEFAULT '',
        synopsis TEXT DEFAULT '',
        tags TEXT DEFAULT '[]',
        current_rank INT NOT NULL,
        yesterday_rank INT,
        rank_delta INT DEFAULT 0,
        chapter_count INT DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        snapshot_at TIMESTAMP,
        fingerprint TEXT,
        fetched_at TIMESTAMP,
        source TEXT DEFAULT 'html',
        list_key VARCHAR(80) DEFAULT '',
        param_signature VARCHAR(120) DEFAULT '',
        UNIQUE(snapshot_date, platform, channel, board_name, category_name, list_key, book_id, param_signature)
    )
"""

# 快照头表：每指纹一行。daily_ranking_snapshots 的粒度是"书 × 天"，答不了
# "今天到底落过几次快照"；而且它的 UNIQUE 不含 fingerprint，同一天第二次刷新会撞唯一键。
_SQL_RANKING_SNAPSHOTS = """
    CREATE TABLE IF NOT EXISTS ranking_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT NOT NULL,
        gender TEXT NOT NULL,
        rank_type TEXT NOT NULL,
        category TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        snapshot_at TIMESTAMP NOT NULL,
        fetched_at TIMESTAMP NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        books_count INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(platform, gender, rank_type, category, fingerprint)
    )
"""

# 每榜探测状态：上次看的是哪个指纹、什么时候看的、上次全量是什么时候、错在哪。
_SQL_PROBE_STATE = """
    CREATE TABLE IF NOT EXISTS ranking_probe_state (
        platform TEXT NOT NULL,
        gender TEXT NOT NULL,
        rank_type TEXT NOT NULL,
        category TEXT NOT NULL,
        head_fingerprint TEXT,
        full_fingerprint TEXT,
        last_checked_at TIMESTAMP,
        last_change_at TIMESTAMP,
        last_full_sync_at TIMESTAMP,
        snapshot_at TIMESTAMP,
        books_count INTEGER DEFAULT 0,
        last_error TEXT,
        consecutive_failures INTEGER DEFAULT 0,
        updated_at TIMESTAMP,
        PRIMARY KEY (platform, gender, rank_type, category)
    )
"""


def read_count_of(item: dict) -> int:
    """取一条榜单原始数据里的真·在读数，取不到就是 0。

    V22.10 实测：实时接口回的 read_count 才是真·在读，同名字段 readCount 在那条通道
    **恒为 "0"**。所以优先级固定 read_count → popularity → readCount，逐个别名试到
    第一个 >0 的值就返回（不能写成 a or b or c，会被字符串 "0" 截停）。
    """
    if not isinstance(item, dict):
        return 0
    for key in ("read_count", "popularity", "readCount"):
        parsed = _parse_human_readable_number(item.get(key))
        if parsed > 0:
            return parsed
    return 0


def board_fingerprint(items, head_n: int = PROBE_HEAD_SIZE) -> str:
    """榜单内容指纹 = 前 head_n 名 bookId 序列 + 各自 read_count，取 sha256 前 16 位。

    为什么是这两个字段：
    * bookId 序列——榜的**身份**。名次换了人，序列就变，这是"榜单刷新"最硬的信号；
    * read_count——榜的**热度**。名次没动但在读数变了，说明这一期榜单的数据变了，
      只比 bookId 会漏掉"排位不变、数据更新"的刷新；
    * 为什么不用 readCount：它恒为 "0"（实测），拿它算指纹等于永不变化 ⇒ 永远探测不到更新；
    * 为什么不用 lastChapterUpdateTime：那是**单本书**的更新章节时间，跟"榜刷没刷"无关，
      且每本书都在动，拿它当指纹等于每 30 分钟都"有更新"，是另一种撒谎。
    """
    pairs = []
    for item in list(items or [])[: max(int(head_n or 0), 0)]:
        if not isinstance(item, dict):
            continue
        pairs.append([str(item.get("bookId", "")), read_count_of(item)])
    raw = json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def ensure_snapshot_schema(db) -> None:
    """幂等自愈：补齐快照表结构（可重复调用，不删数据）。"""
    await db.execute(_SQL_DAILY_SNAPSHOTS)
    async with db.execute("PRAGMA table_info(daily_ranking_snapshots)") as cursor:
        columns = {row[1] for row in await cursor.fetchall()}
    for name, decl in _SNAPSHOT_EXTRA_COLUMNS:
        if name not in columns:
            try:
                await db.execute(f"ALTER TABLE daily_ranking_snapshots ADD COLUMN {name} {decl}")
            except Exception as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
    # ranking_books.last_chapter_title：老库靠 ranking_search 的自愈才加，
    # 而灌池这条链路也要写它（接口真给 lastChapterTitle）—— 这里一并补齐，
    # 否则"模型里有值、库里恒空"，读回来永远是 None。
    async with db.execute("PRAGMA table_info(ranking_books)") as cursor:
        book_columns = {row[1] for row in await cursor.fetchall()}
    if book_columns and "last_chapter_title" not in book_columns:
        try:
            await db.execute("ALTER TABLE ranking_books ADD COLUMN last_chapter_title TEXT")
        except Exception as exc:
            if "duplicate column name" not in str(exc).lower():
                raise
    await db.execute(_SQL_RANKING_SNAPSHOTS)
    await db.execute(_SQL_PROBE_STATE)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ranking_snapshots_board "
        "ON ranking_snapshots(platform, gender, rank_type, category, snapshot_at)"
    )


async def ensure_probe_schema() -> None:
    """探测入口的幂等自愈（开一次连接跑一遍）。"""
    db = await get_db_connection()
    try:
        await ensure_snapshot_schema(db)
    finally:
        await db.close()


def _board_key(platform: str, gender: str, rank_type: str, category: str) -> str:
    return f"{platform}:{gender}:{rank_type}:{category}"


async def get_board_state(
    platform: str, gender: str, rank_type: str, category: str
) -> Dict:
    """读一个榜单维度的探测状态；没有记录就返回空壳（不编时间）。"""
    db = None
    try:
        db = await get_db_connection()
        await ensure_snapshot_schema(db)
        async with db.execute(
            "SELECT * FROM ranking_probe_state WHERE platform=? AND gender=? "
            "AND rank_type=? AND category=?",
            (platform, gender, rank_type, category),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return {}
        return {
            "head_fingerprint": row["head_fingerprint"],
            "full_fingerprint": row["full_fingerprint"],
            "last_checked_at": row["last_checked_at"],
            "last_change_at": row["last_change_at"],
            "last_full_sync_at": row["last_full_sync_at"],
            "snapshot_at": row["snapshot_at"],
            "books_count": int(row["books_count"] or 0),
            "last_error": row["last_error"],
            "consecutive_failures": int(row["consecutive_failures"] or 0),
        }
    except Exception as e:
        logger.warning(f"[探测状态] 读取失败（按空状态处理）: {e}")
        return {}
    finally:
        if db:
            await db.close()


_UNSET = object()


async def _write_board_state(
    platform: str,
    gender: str,
    rank_type: str,
    category: str,
    *,
    head_fingerprint: Optional[str] = None,
    full_fingerprint: Optional[str] = None,
    last_checked_at=None,
    last_change_at=_UNSET,
    last_full_sync_at=_UNSET,
    snapshot_at=_UNSET,
    books_count: Optional[int] = None,
    last_error=_UNSET,
    consecutive_failures: Optional[int] = None,
) -> None:
    """写探测状态（只写显式给出的字段，其余保持原值）。"""
    db = None
    try:
        db = await get_db_connection()
        await ensure_snapshot_schema(db)
        current = await get_board_state(platform, gender, rank_type, category)

        def pick(value, key, default=None):
            return current.get(key, default) if value is _UNSET else value

        now = datetime.now()
        row = {
            "head_fingerprint": head_fingerprint if head_fingerprint is not None else current.get("head_fingerprint"),
            "full_fingerprint": full_fingerprint if full_fingerprint is not None else current.get("full_fingerprint"),
            "last_checked_at": last_checked_at or current.get("last_checked_at") or now,
            "last_change_at": pick(last_change_at, "last_change_at"),
            "last_full_sync_at": pick(last_full_sync_at, "last_full_sync_at"),
            "snapshot_at": pick(snapshot_at, "snapshot_at"),
            "books_count": books_count if books_count is not None else current.get("books_count", 0),
            "last_error": pick(last_error, "last_error"),
            "consecutive_failures": (
                consecutive_failures if consecutive_failures is not None
                else current.get("consecutive_failures", 0)
            ),
        }
        await db.execute(
            """
            INSERT INTO ranking_probe_state
            (platform, gender, rank_type, category, head_fingerprint, full_fingerprint,
             last_checked_at, last_change_at, last_full_sync_at, snapshot_at, books_count,
             last_error, consecutive_failures, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, gender, rank_type, category) DO UPDATE SET
                head_fingerprint=excluded.head_fingerprint,
                full_fingerprint=excluded.full_fingerprint,
                last_checked_at=excluded.last_checked_at,
                last_change_at=excluded.last_change_at,
                last_full_sync_at=excluded.last_full_sync_at,
                snapshot_at=excluded.snapshot_at,
                books_count=excluded.books_count,
                last_error=excluded.last_error,
                consecutive_failures=excluded.consecutive_failures,
                updated_at=excluded.updated_at
            """,
            (
                platform, gender, rank_type, category,
                row["head_fingerprint"], row["full_fingerprint"],
                row["last_checked_at"], row["last_change_at"], row["last_full_sync_at"],
                row["snapshot_at"], int(row["books_count"] or 0),
                row["last_error"], int(row["consecutive_failures"] or 0), now,
            ),
        )
        await db.commit()
    except Exception as e:
        logger.warning(f"[探测状态] 写入失败: {e}")
    finally:
        if db:
            await db.close()


async def record_snapshot(
    books: List[RankingBook],
    *,
    platform: str,
    gender: str,
    rank_type: str,
    category: str,
    fingerprint: str,
    source: str,
    snapshot_at=None,
) -> Dict:
    """把一批**真实抓到的书**写成两条：快照头（ranking_snapshots）+ 每日榜行。

    幂等：同一 (platform, gender, rank_type, category, fingerprint) 已有快照 ⇒ 一行都不写。
    不许写空快照：books 为空直接抛错，让调用方按失败处理
    （空快照 = 拿"没有数据"冒充"更新了"）。
    """
    if not books:
        raise ValueError("没有书籍不写快照（空快照等于拿旧数据冒充新数据）")

    snap_at = snapshot_at or datetime.now()
    fetched_at = datetime.now()
    # daily_ranking_snapshots.channel 的 CHECK 只允许 male/female/all/mixed；
    # 短故事用 gender='short' 写 ranking_books，快照侧统一映射为 mixed（board_name='短故事' 已可区分）。
    channel = gender if gender in ("male", "female", "all", "mixed") else "mixed"
    db = None
    try:
        db = await get_db_connection()
        await ensure_snapshot_schema(db)

        async with db.execute(
            "SELECT id, snapshot_at FROM ranking_snapshots WHERE platform=? AND gender=? "
            "AND rank_type=? AND category=? AND fingerprint=?",
            (platform, gender, rank_type, category, fingerprint),
        ) as cursor:
            dup = await cursor.fetchone()
        if dup:
            logger.info(
                f"[快照] 指纹 {fingerprint} 已在库里（{dup['snapshot_at']}），不重复落快照: "
                f"{gender}/{rank_type}/{category}"
            )
            return {
                "written": False,
                "rows": 0,
                "reason": "duplicate_fingerprint",
                "fingerprint": fingerprint,
                "snapshot_at": as_naive_datetime(dup["snapshot_at"]),
                "books_count": len(books),
            }

        snapshot_date = snap_at.date().isoformat()
        rows = [
            (
                snapshot_date, platform, channel, rank_type, category,
                book.book_id, book.name, book.author,
                (book.description or "")[:500], book.tags or "[]",
                int(book.rank or 0), None, int(book.rank_pos_diff or 0), 0,
                snap_at, fingerprint, fetched_at, source,
            )
            for book in books
        ]

        await db.execute("BEGIN TRANSACTION")
        # 同一天同一榜只留这一批：首次写入是插入，当天再刷新是覆盖（每日榜的语义）
        await db.execute(
            "DELETE FROM daily_ranking_snapshots WHERE snapshot_date=? AND platform=? "
            "AND channel=? AND board_name=? AND category_name=?",
            (snapshot_date, platform, channel, rank_type, category),
        )
        await db.executemany(
            """
            INSERT INTO daily_ranking_snapshots
            (snapshot_date, platform, channel, board_name, category_name, book_id, title,
             author_name, synopsis, tags, current_rank, yesterday_rank, rank_delta,
             chapter_count, snapshot_at, fingerprint, fetched_at, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        await db.execute(
            """
            INSERT INTO ranking_snapshots
            (platform, gender, rank_type, category, fingerprint, snapshot_at, fetched_at,
             source, books_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (platform, gender, rank_type, category, fingerprint, snap_at, fetched_at,
             source, len(books)),
        )
        await db.commit()
        logger.info(
            f"[快照] 新快照已落库: {gender}/{rank_type}/{category} {len(books)} 本，"
            f"指纹 {fingerprint}，来源 {source}"
        )
        return {
            "written": True,
            "rows": len(books),
            "reason": "ok",
            "fingerprint": fingerprint,
            "snapshot_at": snap_at,
            "books_count": len(books),
        }
    except Exception:
        if db:
            try:
                await db.execute("ROLLBACK")
            except Exception as rollback_error:
                logger.warning(f"[快照] 回滚失败（事务可能已结束）: {rollback_error}")
        raise
    finally:
        if db:
            await db.close()


def books_fingerprint(books, head_n: int = PROBE_HEAD_SIZE) -> str:
    """一批已解析书的指纹 = 前 head_n 本的 book_id 序列 + 各自 heat，取 sha256 前 16 位。

    与 board_fingerprint 同一口径（身份 = 名次序列，热度 = 真·在读数），差别只在入参：
    同步主链路手上是 RankingBook 而不是接口原始条目，拿不到 read_count 字段名。
    """
    pairs = []
    for book in list(books or [])[: max(int(head_n or 0), 0)]:
        book_id = getattr(book, "book_id", "") or ""
        heat = int(getattr(book, "heat", 0) or 0)
        pairs.append(f"{book_id}:{heat}")
    return hashlib.sha256("|".join(pairs).encode("utf-8")).hexdigest()[:16]


async def record_board_snapshot(
    books: List[RankingBook],
    *,
    platform: str,
    gender: str,
    rank_type: str,
    category: str,
    source: str,
    snapshot_at=None,
) -> Dict:
    """一次同步的一批书 → 落快照。**所有同步通道的唯一写入口**（T-238）。

    修之前的病根：只有 30 分钟指纹探测（run_probe_cycle → probe_and_sync_board）
    会调 record_snapshot，而它遍历的 PROBE_BOARDS 是**写死的 4 个榜**（2 个分类）；
    真正给 ranking_books 灌数据的全量/增量/单分类同步一次快照都没落，于是
    daily_ranking_snapshots 永远只有那两个分类 ⇒ 其余 30 多个分类的风向标恒不可用。

    按 book 自己的 (gender, rank_type, category) 分组再落快照：save_books 写进
    ranking_books 的是 book.category，快照只有用同一口径才对得上（覆盖度红线）。
    """
    if not books:
        raise ValueError("没有书籍不写快照（空快照等于拿旧数据冒充新数据）")

    grouped: Dict[tuple, List[RankingBook]] = {}
    for book in books:
        key = (
            getattr(book, "gender", None) or gender,
            getattr(book, "rank_type", None) or rank_type,
            getattr(book, "category", None) or category,
        )
        grouped.setdefault(key, []).append(book)

    groups = []
    rows_total = 0
    for (g_gender, g_rank_type, g_category), group_books in grouped.items():
        fingerprint = books_fingerprint(group_books)
        snap = await record_snapshot(
            group_books,
            platform=platform,
            gender=g_gender,
            rank_type=g_rank_type,
            category=g_category,
            fingerprint=fingerprint,
            source=source,
            snapshot_at=snapshot_at,
        )
        rows = int(snap.get("rows") or 0)
        rows_total += rows
        groups.append({
            "gender": g_gender,
            "rank_type": g_rank_type,
            "category": g_category,
            "fingerprint": fingerprint,
            "written": bool(snap.get("written")),
            "rows": rows,
            "reason": snap.get("reason"),
            "snapshot_at": snap.get("snapshot_at"),
        })

    return {
        "written": any(g["written"] for g in groups),
        "rows": rows_total,
        "groups": groups,
        "reason": "ok" if any(g["written"] for g in groups) else "duplicate_fingerprint",
    }


async def snapshot_coverage(
    platform: str = "fanqie", snapshot_date: Optional[str] = None
) -> Dict:
    """榜单里出现过的每个 (channel, board_name, category) 是否都已落当天快照。

    期望集合取自 ranking_books（= 已经同步到本地的榜），覆盖集合取自
    daily_ranking_snapshots，两边都按 (channel, board_name, category_name) 对齐。
    missing 非空就是 T-238 那条红线破了：榜有书、快照没行 ⇒ 风向标永远不可用。
    """
    day = snapshot_date or datetime.now().date().isoformat()
    expected: List[tuple] = []
    covered: set = set()
    db = None
    try:
        db = await get_db_connection()
        await ensure_snapshot_schema(db)
        async with db.execute(
            "SELECT DISTINCT gender, rank_type, category FROM ranking_books WHERE platform=?",
            (platform,),
        ) as cursor:
            for row in await cursor.fetchall():
                expected.append((row[0], row[1], row[2]))
        async with db.execute(
            "SELECT DISTINCT channel, board_name, category_name FROM daily_ranking_snapshots "
            "WHERE snapshot_date=? AND platform=?",
            (day, platform),
        ) as cursor:
            for row in await cursor.fetchall():
                covered.add((row[0], row[1], row[2]))
    except Exception as e:
        logger.error(f"[快照覆盖度] 查询失败（不许当成「全覆盖」）: {e}")
        return {"snapshot_date": day, "expected": len(expected), "covered": 0,
                "missing": [], "complete": False, "error": str(e)}
    finally:
        if db:
            await db.close()

    missing = [
        {"channel": g, "board_name": r, "category": c}
        for (g, r, c) in expected
        if (g, r, c) not in covered
    ]
    return {
        "snapshot_date": day,
        "expected": len(expected),
        "covered": len(expected) - len(missing),
        "missing": missing,
        "complete": bool(expected) and not missing,
        "error": None,
    }


def _book_from_api_item(item: Dict, *, platform: str, gender: str, rank_type: str,
                        category: str, position: int, crawler) -> Optional[RankingBook]:
    """把接口返回的一条原始数据转成 RankingBook —— 只填接口真给了的字段。

    假字段（heat/rating/collection_count/weekly_clicks）由 T-107 判死：
    * weekly_clicks 恒 0：番茄排名接口没有"周点击"这个量，旧版把 read_count 塞进来
      等于把在读当周点击；
    * collection_count / rating 恒 0：接口根本没有收藏数与评分字段；
    * heat 才是真·在读（read_count）。
    """
    book_id = str(item.get("bookId", "") or "").strip()
    name = crawler._decrypt_text(item.get("bookName", "") or "").strip()
    if not book_id or not name:
        return None
    author = crawler._decrypt_text(item.get("author", "") or "")
    cover_url = item.get("thumbUri", "") or ""
    if cover_url and not cover_url.startswith("http"):
        cover_url = (
            "https://p3-sign.toutiaoimg.com/tos-cn-i-0000/"
            f"{cover_url}~tplv-tt-cs0:640:360.jpeg"
        )
    description = crawler._decrypt_text(item.get("abstract") or item.get("description") or "")
    words = _parse_human_readable_number(item.get("wordNumber", "0"))
    heat = read_count_of(item)
    status_raw = str(item.get("creationStatus") or item.get("creation_status") or "0")
    status = "连载中" if status_raw == "1" else ("已完结" if status_raw == "0" else UNKNOWN_STATUS)
    sample_category = crawler._decrypt_text(item.get("category") or "") or category
    sub_category, last_chapter_title = split_sub_category_and_last_chapter(
        item.get("sub_category"),
        item.get("lastChapterTitle") or item.get("last_chapter_title"),
    )
    try:
        rank_change = int(item.get("rankPosDiff") or item.get("rank_pos_diff") or 0)
    except (TypeError, ValueError):
        rank_change = 0
    rank = _parse_human_readable_number(item.get("currentPos", 0)) or position
    return RankingBook(
        book_id=f"fanqie_{book_id}",
        rank=rank,
        name=name,
        author=author,
        category=sample_category,
        sub_category=sub_category,
        last_chapter_title=last_chapter_title,
        words=words,
        status=status,
        platform=platform,
        heat=heat,
        heat_trend="up" if rank_change > 0 else ("down" if rank_change < 0 else "stable"),
        rank_pos_diff=rank_change,
        weekly_clicks=0,
        collection_count=0,
        rating=0.0,
        tags=json.dumps([sample_category] if sample_category else []),
        description=description[:200] if description else "",
        cover_url=cover_url,
        rank_type=rank_type,
        gender=gender,
    )


def _parse_and_decrypt_books_worker(
    items: list, platform: str, gender: str, rank_type: str, category: str
) -> list:
    """CPU 密集型字形解析/解密独立 Worker：挪入线程池执行，释放主事件循环（S-13）。"""
    from app.services.crawler_simple import FanqieCrawler
    crawler = FanqieCrawler()
    books = []
    for position, item in enumerate(items, 1):
        book = _book_from_api_item(
            item, platform=platform, gender=gender, rank_type=rank_type,
            category=category, position=position, crawler=crawler,
        )
        if book is not None:
            books.append(book)
    return books


async def fetch_board_items(
    gender: str, rank_type: str, category: str, limit: int = PROBE_BOARD_SIZE
) -> tuple:
    """抓一个榜单维度的原始条目，返回 (items, source)。抓不到就抛错（不返回空列表充当结果）。"""
    from app.services.crawler_simple import async_scrape_fanqie_ranking

    result = await async_scrape_fanqie_ranking(
        rank_type=rank_type,
        gender=gender,
        category=category,
        timeout_ms=60000,
        limit=limit,
    )
    if not result or not result.get("book_list"):
        raise RuntimeError(f"接口没有返回任何书（{gender}/{rank_type}/{category}）")
    return list(result["book_list"])[:limit], str(result.get("source") or "unknown")


def _needs_forced_full(state: Dict, now: datetime) -> bool:
    """距离上次全量抓取是否已满 24 小时（"每天至少强制全量一次"的兜底）。"""
    last_full = as_naive_datetime(state.get("last_full_sync_at"))
    if last_full is None:
        return True
    return (now - last_full) >= timedelta(hours=FORCE_FULL_INTERVAL_HOURS)


async def probe_and_sync_board(
    platform: str,
    gender: str,
    rank_type: str,
    category: str,
    *,
    force_full: bool = False,
) -> Dict:
    """探测并（必要时）同步一个榜单维度。返回真实发生的事，不美化。"""
    from app.services.crawler_simple import FanqieCrawler

    now = datetime.now()
    board = _board_key(platform, gender, rank_type, category)
    # 先自愈表结构：save_books 要写 last_chapter_title，快照要写指纹列
    try:
        await ensure_probe_schema()
    except Exception as schema_error:
        logger.warning(f"[指纹探测] 表结构自愈失败（继续尝试）: {schema_error}")
    state = await get_board_state(platform, gender, rank_type, category)

    # ---- 1) 头部探测（limit=5） ----
    try:
        head_items, _head_source = await fetch_board_items(
            gender, rank_type, category, limit=PROBE_HEAD_SIZE
        )
    except Exception as e:
        message = f"头部探测失败: {e}"
        await _write_board_state(
            platform, gender, rank_type, category,
            last_checked_at=now, last_error=message[:300],
            consecutive_failures=int(state.get("consecutive_failures") or 0) + 1,
        )
        logger.warning(f"[指纹探测] {board} {message}")
        return {"board": board, "changed": False, "wrote_snapshot": False,
                "error": message, "fingerprint": None, "snapshot_at": None,
                "books_count": int(state.get("books_count") or 0), "source": None,
                "forced_full": False}

    head_fingerprint = board_fingerprint(head_items, PROBE_HEAD_SIZE)
    changed = head_fingerprint != (state.get("head_fingerprint") or "")
    forced_full = force_full or _needs_forced_full(state, now)

    # ---- 2) 没变化且不需要强制全量：只记"我看过了"，不落快照、不算更新 ----
    if not changed and not forced_full:
        await _write_board_state(
            platform, gender, rank_type, category,
            head_fingerprint=head_fingerprint,
            last_checked_at=now, last_error=None, consecutive_failures=0,
        )
        logger.info(
            f"[指纹探测] {board} 无变化（指纹 {head_fingerprint}），未落快照，仅更新 last_checked_at"
        )
        return {"board": board, "changed": False, "wrote_snapshot": False, "error": None,
                "fingerprint": head_fingerprint,
                "snapshot_at": as_naive_datetime(state.get("snapshot_at")),
                "books_count": int(state.get("books_count") or 0), "source": None,
                "forced_full": False}

    # ---- 3) 变了（或强制全量）：抓满 30 本 → 覆盖当前榜 → 落快照 ----
    try:
        items, source = await fetch_board_items(
            gender, rank_type, category, limit=PROBE_BOARD_SIZE
        )
        books = await asyncio.to_thread(
            _parse_and_decrypt_books_worker, items, platform, gender, rank_type, category
        )
        if not books:
            raise RuntimeError("抓到的条目全部无法解析（没有任何一本书是完整的）")

        fingerprint = board_fingerprint(items, len(items))
        saved = await RankingService.save_books(books)
        if not saved:
            raise RuntimeError("ranking_books 写入失败")

        snap = await record_snapshot(
            books, platform=platform, gender=gender, rank_type=rank_type,
            category=category, fingerprint=fingerprint, source=source, snapshot_at=now,
        )
        await _write_board_state(
            platform, gender, rank_type, category,
            head_fingerprint=head_fingerprint,
            full_fingerprint=fingerprint,
            last_checked_at=now,
            last_change_at=now if changed else _UNSET,
            last_full_sync_at=now,
            snapshot_at=snap["snapshot_at"] if snap["written"] else _UNSET,
            books_count=len(books),
            last_error=None, consecutive_failures=0,
        )
        logger.info(
            f"[指纹探测] {board} {'指纹变化' if changed else '强制全量'} → "
            f"{len(books)} 本已覆盖当前榜，快照{('已落库' if snap['written'] else '同指纹已存在未重复落')}"
        )
        return {"board": board, "changed": changed, "wrote_snapshot": snap["written"],
                "error": None, "fingerprint": fingerprint,
                "snapshot_at": snap["snapshot_at"], "books_count": len(books),
                "source": source, "forced_full": forced_full,
                "snapshot_reason": snap["reason"]}
    except Exception as e:
        message = f"全量抓取/落库失败: {e}"
        await _write_board_state(
            platform, gender, rank_type, category,
            head_fingerprint=state.get("head_fingerprint"),
            last_checked_at=now, last_error=message[:300],
            consecutive_failures=int(state.get("consecutive_failures") or 0) + 1,
        )
        logger.error(f"[指纹探测] {board} {message}")
        return {"board": board, "changed": changed, "wrote_snapshot": False,
                "error": message, "fingerprint": None,
                "snapshot_at": as_naive_datetime(state.get("snapshot_at")),
                "books_count": int(state.get("books_count") or 0), "source": None,
                "forced_full": forced_full}


async def run_probe_cycle(
    platform: str = "fanqie", *, force_full: bool = False, boards=None
) -> Dict:
    """探一轮全部维度。任一维度出错只记该维度的错，不拿别的维度的数据顶。"""
    from app.services.crawler_simple import FanqieCrawler

    results = []
    for board in (boards or PROBE_BOARDS):
        gender = board["gender"]
        rank_type = board["rank_type"]
        category = board["category"]
        cat_map = FanqieCrawler.CATEGORY_MAP.get(gender) or {}
        if category not in cat_map:
            results.append({
                "board": _board_key(platform, gender, rank_type, category),
                "changed": False, "wrote_snapshot": False,
                "error": f"分类 {category} 不在 {gender} 的 cat_map 里（不猜 category_id）",
                "fingerprint": None, "snapshot_at": None, "books_count": 0,
                "source": None, "forced_full": False,
            })
            continue
        results.append(await probe_and_sync_board(
            platform, gender, rank_type, category, force_full=force_full,
        ))

    failed = [r for r in results if r.get("error")]
    written = [r for r in results if r.get("wrote_snapshot")]
    changed = [r for r in results if r.get("changed")]
    success = bool(results) and len(failed) < len(results)
    first_error = (failed[0].get("error") or "")[:200] if failed else ""
    if failed and not success:
        message = f"{len(failed)}/{len(results)} 个维度探测失败: {first_error}"
    elif failed:
        message = (f"{len(changed)} 个维度有变化，{len(written)} 个新快照；"
                   f"{len(failed)} 个维度失败: {first_error}")
    else:
        message = f"{len(changed)} 个维度有变化，{len(written)} 个新快照"
    return {
        "success": success,
        "changed_boards": len(changed),
        "snapshots_written": len(written),
        "failed_boards": len(failed),
        "message": message,
        "boards": results,
    }


async def build_sync_status(platform: str = "fanqie") -> Dict:
    """库里能回答的那部分同步状态（调度器状态由 API 层合并进来，见 api/ranking.py）。

    全部字段都来自真实查询：没有快照就是 None，没有书就是 0。
    """
    status = {
        "platform": platform,
        "snapshot_at": None,
        "fingerprint": None,
        "last_checked_at": None,
        "books_count": 0,
        "last_snapshot_source": None,
        "boards": [],
        # T-205：books_count 出自哪个库要说清楚。app.db 里有一张同名空表，
        # 盯错文件就会把 2214 行读成 0 行。
        "database": None,
        "legacy_app_db_books_count": None,
        "next_sync_at": None,
        "last_sync_persisted_books": None,
    }
    db = None
    try:
        db = await get_db_connection()
        await ensure_snapshot_schema(db)
        async with db.execute(
            "SELECT snapshot_at, fingerprint, source, books_count FROM ranking_snapshots "
            "WHERE platform=? ORDER BY snapshot_at DESC, id DESC LIMIT 1",
            (platform,),
        ) as cursor:
            row = await cursor.fetchone()
        if row:
            status["snapshot_at"] = as_naive_datetime(row["snapshot_at"])
            status["fingerprint"] = row["fingerprint"]
            status["last_snapshot_source"] = row["source"]

        async with db.execute(
            "SELECT COUNT(*) AS n FROM ranking_books WHERE platform=?", (platform,)
        ) as cursor:
            count_row = await cursor.fetchone()
        status["books_count"] = int(count_row["n"] or 0) if count_row else 0

        # T-205：把"这行数出自哪个文件"和"另一张同名空表有几行"一并报出去。
        try:
            from app.core.paths import CRAWLER_DB_PATH
            status["database"] = str(CRAWLER_DB_PATH)
        except Exception as e:  # 路径取不到不影响状态本身
            logger.debug(f"[sync-status] 取 crawler.db 路径失败: {e}")
        status["legacy_app_db_books_count"] = await RankingService.legacy_app_db_books_count()
        status["last_sync_persisted_books"] = last_sync_summary(platform).get("persisted")

        async with db.execute(
            "SELECT * FROM ranking_probe_state WHERE platform=? ORDER BY gender, rank_type, category",
            (platform,),
        ) as cursor:
            rows = await cursor.fetchall()
        checks = []
        for row in rows:
            checked = as_naive_datetime(row["last_checked_at"])
            changed = as_naive_datetime(row["last_change_at"])
            full = as_naive_datetime(row["last_full_sync_at"])
            snap_at = as_naive_datetime(row["snapshot_at"])
            if checked is not None:
                checks.append(checked)
            status["boards"].append({
                "gender": row["gender"],
                "rank_type": row["rank_type"],
                "category": row["category"],
                "head_fingerprint": row["head_fingerprint"],
                "full_fingerprint": row["full_fingerprint"],
                "last_checked_at": checked.isoformat() if checked else None,
                "last_change_at": changed.isoformat() if changed else None,
                "last_full_sync_at": full.isoformat() if full else None,
                "snapshot_at": snap_at.isoformat() if snap_at else None,
                "books_count": int(row["books_count"] or 0),
                "last_error": row["last_error"],
                "consecutive_failures": int(row["consecutive_failures"] or 0),
            })
        if checks:
            status["last_checked_at"] = max(checks)
    except Exception as e:
        logger.warning(f"[sync-status] 读取库侧状态失败（不编造字段）: {e}")
        status["error"] = str(e)
    finally:
        if db:
            await db.close()

    for key in ("snapshot_at", "last_checked_at"):
        if isinstance(status.get(key), datetime):
            status[key] = status[key].isoformat()
    return status


# ======================= T-205 同步收尾口径（唯一真源） =======================
# 修之前的三个事实（2026-10-29 在跑着的实例上取的）：
#   1) GET /api/v1/ranking/sync/status 报 nextSyncAt=2026-10-25T06:04:43，
#      比当下早 4 天多；库里 ranking_sync_config 的 last_sync_at 停在
#      2026-10-25 00:04:43（+6h 恰好就是这个值）。原因：next_sync_at 只有
#      「全量同步末尾的 update_last_sync_time」会重算，而增量跳过分支
#      （sync_all_categories 提前 return）、30 分钟指纹探测、单分类同步都不碰它
#      —— 只要有一次全量同步没跑到底，它就永远停在过去。
#   2) 0 行也算成功：record_sync_result(True) 从不看库里到底有没有行，
#      于是 last_sync_error=null 而 ranking_books 可以是 0 行。
#   3) app.db 里还有一张空的 ranking_books（2026-06 建表留下的壳，启动时被
#      core.database 重建，恒 0 行），crawler.db 才是唯一真源（实测 2214 vs 0）
#      —— 查错库就会得到"同步成功却 0 行"的错觉。状态里现在把两边都报出来。

NO_BOOKS_PERSISTED = "no_books_persisted"

# 最近一次收尾的摘要（给 /sync/status 回答"上一轮到底写了几本"）
_LAST_SYNC_SUMMARY: Dict[str, Dict] = {}


def _now() -> datetime:
    """当前时间（唯一取法：测试用假时钟覆盖这一点，不 patch 全局 datetime）。"""
    return datetime.now()


def sync_frequency_minutes(frequency: str) -> Optional[int]:
    """频率 → 分钟数；未知/手动返回 None。"""
    for opt in SYNC_FREQUENCY_OPTIONS:
        if opt.value == frequency:
            return opt.minutes
    return None


def compute_next_sync_at(
    frequency: str,
    *,
    is_auto_sync: bool = True,
    base: Optional[datetime] = None,
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """下一次同步时刻 = base + frequency，且**必须严格晚于 now**。

    「必须 > now」是契约不是保险丝：界面上出现"下次同步：4 天前"就是撒谎，
    哪怕根本原因是上一次同步没跑到底。错过几个周期就按整周期往后滚，滚到第一个
    > now 的时刻——不拿 now 直接顶替，否则频率信息就丢了（6 小时和每天会显示一样）。
    """
    minutes = sync_frequency_minutes(frequency)
    if not is_auto_sync or not minutes or minutes <= 0:
        return None
    now = now or _now()
    base = base or now
    nxt = base + timedelta(minutes=minutes)
    if nxt <= now:
        missed = int((now - nxt).total_seconds() // (minutes * 60)) + 1
        nxt = nxt + timedelta(minutes=minutes * missed)
        logger.warning(
            f"[next-sync] 库里 next_sync_at 已过期（interval={frequency}），"
            f"按频率滚到未来: {nxt.isoformat()}"
        )
    return nxt


def last_sync_summary(platform: str = "fanqie") -> Dict:
    """最近一次 finalize_sync 的摘要（没有就是空字典，不编）。"""
    return dict(_LAST_SYNC_SUMMARY.get(platform) or {})


class RankingService:
    """榜单数据服务类"""

    @staticmethod
    async def save_books(books: List[RankingBook]) -> bool:
        """入库入口（串行化）：真正的写入在 _save_books_locked。"""
        async with _SAVE_LOCK:
            return await RankingService._save_books_locked(books)

    @staticmethod
    async def _save_books_locked(books: List[RankingBook]) -> bool:
        """
        保存书籍列表到数据库（v21.3 排名去重优化）

        核心改进:
        1. 使用 executemany 替代逐条 execute，减少 160+ 次锁竞争
        2. 显式 BEGIN TRANSACTION + COMMIT 原子操作
        3. 连接级 busy_timeout=30s 已在 get_db_connection 中设置
        4. V21.3: 按排名去重，防止数据源返回重复排名导致数据重叠
        """
        if not books:
            return True

        # V21.3: 按排名去重（保留第一次出现的书籍）
        seen_ranks = set()
        unique_books = []
        for book in books:
            if book.rank not in seen_ranks:
                seen_ranks.add(book.rank)
                unique_books.append(book)
            else:
                logger.warning(f"[save_books] 发现重复排名 {book.rank}，跳过: {book.name}")
        
        if len(unique_books) < len(books):
            logger.info(f"[save_books] 排名去重: {len(books)} → {len(unique_books)} 本")
        
        books = unique_books

        db = None
        try:
            db = await get_db_connection()
            now = datetime.now()

            # ===== V22.10 零值护栏 =====
            # 一次退化的抓取（字段映射坏掉 / 被限流只回骨架页）会把整分类的
            # heat/weekly_clicks 写成 0，而入库是 DELETE+INSERT——上一次的
            # 真·在读会被彻底抹掉且不可恢复。实测本库 2222 行 heat 全 0、
            # weekly_clicks 全 0，大盘"总读者数"因此恒为 0（SUM(weekly_clicks)）。
            # 规则：本批某本 heat<=0 而库里已有 >0 → 沿用旧值并大声告警。
            scope = books[0]
            zero_books = [b for b in books if int(b.heat or 0) <= 0]
            if zero_books:
                marks = ",".join("?" * len(zero_books))
                try:
                    async with db.execute(
                        f"SELECT book_id, heat, weekly_clicks FROM ranking_books "
                        f"WHERE platform=? AND rank_type=? AND gender=? AND category=? "
                        f"AND book_id IN ({marks})",
                        (scope.platform, scope.rank_type, scope.gender, scope.category,
                         *[b.book_id for b in zero_books])
                    ) as cursor:
                        prev = {row[0]: (row[1], row[2]) for row in await cursor.fetchall()}
                except Exception as qe:
                    logger.warning(f"[save_books] 零值护栏读取旧记录失败（跳过护栏）: {qe}")
                    prev = {}
                kept = 0
                for b in zero_books:
                    old = prev.get(b.book_id)
                    if old and int(old[0] or 0) > 0:
                        b.heat = int(old[0])
                        # T-100：不再 b.weekly_clicks = old[1] or heat —— 那正是"拿在读当周点击"
                        kept += 1
                if kept:
                    logger.warning(
                        f"[save_books] {scope.category}（{scope.gender}/{scope.rank_type}）"
                        f"本次抓取 {len(zero_books)} 本 heat=0，已沿用旧在读 {kept} 本——"
                        f"说明该通道没有回传到读字段，请查字段映射而不是等数据自己变好"
                    )

            # T-202：last_chapter_title 是接口真给的字段（lastChapterTitle），
            # 但这条 INSERT 一直没写它 —— 于是 model 里有值、库里恒为空。
            # 老库可能还没这一列（ranking_search 的自愈才加），所以先探列再决定写不写。
            columns = {row[1] for row in await (await db.execute(
                "PRAGMA table_info(ranking_books)"
            )).fetchall()}
            has_last_chapter = "last_chapter_title" in columns
            extra_column = ", last_chapter_title" if has_last_chapter else ""
            extra_mark = ", ?" if has_last_chapter else ""

            sql = f"""
                INSERT OR REPLACE INTO ranking_books
                (book_id, rank, name, author, category, sub_category, words, status,
                 platform, heat, heat_trend, rank_pos_diff, weekly_clicks, collection_count, rating,
                 tags, description, cover_url, rank_type, gender, updated_at{extra_column})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?{extra_mark})
            """

            # 将 RankingBook 对象转换为元组列表
            data = [
                (
                    book.book_id, book.rank, book.name, book.author,
                    book.category, book.sub_category, book.words, book.status,
                    book.platform, book.heat, book.heat_trend, book.rank_pos_diff,
                    book.weekly_clicks, book.collection_count, book.rating,
                    book.tags, book.description, book.cover_url,
                    book.rank_type, book.gender, now,
                    *((book.last_chapter_title or None,) if has_last_chapter else ()),
                )
                for book in books
            ]

            # ===== 批量原子写入：一个事务，一次 commit =====
            await db.execute("BEGIN TRANSACTION")

            # 先删除该分类下的所有旧记录，防止榜单变化后残留数据堆积
            # 没有这步的话，掉出榜单的旧书会留在数据库中，导致 LIMIT 30 截断时漏掉新书
            first_book = books[0]
            await db.execute(
                "DELETE FROM ranking_books WHERE platform=? AND rank_type=? AND gender=? AND category=?",
                (first_book.platform, first_book.rank_type, first_book.gender, first_book.category)
            )
            logger.info(f"[save_books] 已清除旧记录: {first_book.platform}/{first_book.rank_type}/{first_book.gender}/{first_book.category}")

            await db.executemany(sql, data)
            await db.commit()

            logger.info(f"批量写入成功: {len(books)} 本书 (executemany + 原子事务)")
            return True
        except Exception as e:
            logger.error(f"批量写入失败: {e}")
            # 尝试回滚（如果事务还在）
            if db:
                try:
                    await db.execute("ROLLBACK")
                except Exception as exc:
                    logger.debug("[ranking_service] Suppressed: %s", exc)
            return False
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_books(
        platform: str,
        rank_type: str,
        gender: str,
        category: str,
        limit: int = 30,
        offset: int = 0,
    ) -> List[RankingBook]:
        """
        从数据库获取书籍列表

        使用键名读取（row["id"]）而非索引读取（row[0]），
        防止因字段顺序变动导致的类型映射崩溃。
        """
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                """
                SELECT * FROM ranking_books 
                WHERE platform=? AND rank_type=? AND gender=? AND category=?
                ORDER BY rank ASC
                LIMIT ? OFFSET ?
                """,
                (platform, rank_type, gender, category, limit, max(int(offset or 0), 0))
            ) as cursor:
                rows = await cursor.fetchall()
                books = []
                for row in rows:
                    # ===== 安全键名读取（不依赖列顺序） =====
                    book = RankingBook(
                        id=row["id"],
                        book_id=row["book_id"],
                        rank=row["rank"],
                        name=row["name"],
                        author=row["author"],
                        category=row["category"],
                        sub_category=row["sub_category"],
                        last_chapter_title=_col(row, "last_chapter_title", "") or None,
                        words=row["words"],
                        status=row["status"],
                        platform=row["platform"],
                        heat=row["heat"],
                        heat_trend=row["heat_trend"],
                        rank_pos_diff=_col(row, "rank_pos_diff", 0),
                        weekly_clicks=row["weekly_clicks"],
                        collection_count=row["collection_count"],
                        rating=row["rating"],
                        tags=row["tags"],
                        description=row["description"],
                        cover_url=row["cover_url"],
                        rank_type=row["rank_type"],
                        gender=row["gender"],
                        created_at=row["created_at"],
                        updated_at=row["updated_at"]
                    )
                    books.append(book)
                return books
        except Exception as e:
            logger.error(f"获取书籍失败: {e}")
            return []
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_books_global_count(
        platform: str,
        rank_type: str,
        gender: str,
        category: Optional[str] = None,
    ) -> int:
        """跨分类全局排行总数；传 category 时按分类精确计数（短故事分页需要真实总数）。"""
        db = None
        try:
            db = await get_db_connection()
            sql = "SELECT COUNT(*) FROM ranking_books WHERE platform=? AND rank_type=? AND gender=?"
            params: List[str] = [platform, rank_type, gender]
            if category:
                sql += " AND category=?"
                params.append(category)
            async with db.execute(sql, params) as cursor:
                row = await cursor.fetchone()
                return row[0] if row else 0
        except Exception as e:
            logger.error(f"跨分类全局排行计数失败: {e}")
            return 0
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_books_global(
        platform: str,
        rank_type: str,
        gender: str,
        limit: int = 30,
        offset: int = 0,
    ) -> List[RankingBook]:
        """
        跨分类全局排行（不按 category 筛选，按热度 DESC 排序）
        用于前端未传 category 时的大盘混合排行。支持分页。
        """
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                """
                SELECT * FROM ranking_books
                WHERE platform=? AND rank_type=? AND gender=?
                ORDER BY heat DESC, weekly_clicks DESC
                LIMIT ? OFFSET ?
                """,
                (platform, rank_type, gender, limit, offset)
            ) as cursor:
                rows = await cursor.fetchall()
                books = []
                for i, row in enumerate(rows):
                    book = RankingBook(
                        id=row["id"], book_id=row["book_id"],
                        rank=offset + i + 1,  # 全局排名：基于热度排序后的全局位置
                        name=row["name"],
                        author=row["author"], category=row["category"],
                        sub_category=row["sub_category"],
                        last_chapter_title=_col(row, "last_chapter_title", "") or None,
                        words=row["words"],
                        status=row["status"], platform=row["platform"],
                        heat=row["heat"], heat_trend=row["heat_trend"],
                        rank_pos_diff=_col(row, "rank_pos_diff", 0),
                        weekly_clicks=row["weekly_clicks"],
                        collection_count=row["collection_count"],
                        rating=row["rating"], tags=row["tags"],
                        description=row["description"], cover_url=row["cover_url"],
                        rank_type=row["rank_type"], gender=row["gender"],
                        created_at=row["created_at"], updated_at=row["updated_at"],
                    )
                    books.append(book)
                return books
        except Exception as e:
            logger.error(f"跨分类全局排行查询失败: {e}")
            return []
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_last_update_time(
        platform: str,
        rank_type: str,
        gender: str,
        category: str
    ) -> Optional[datetime]:
        """获取最后更新时间"""
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                """
                SELECT MAX(updated_at) FROM ranking_books 
                WHERE platform=? AND rank_type=? AND gender=? AND category=?
                """,
                (platform, rank_type, gender, category)
            ) as cursor:
                row = await cursor.fetchone()
                return row[0] if row and row[0] else None
        except Exception as e:
            logger.error(f"获取最后更新时间失败: {e}")
            return None
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_latest_book_updated_at(platform: str = "fanqie") -> Optional[str]:
        """
        获取该平台所有榜单书籍的最近写入时间（真实数据新鲜度）。

        与 last_sync_at 不同：last_sync_at 只在「完整全量同步」完成时更新，
        单分类/后台同步只写书不更新它 → 会出现数据已新鲜但 last_sync_at 陈旧
        的误导（前端「更新: 18天前」）。此处取 MAX(updated_at) 反映真实新鲜度。
        """
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                """
                SELECT MAX(updated_at) FROM ranking_books
                WHERE platform=?
                """,
                (platform,)
            ) as cursor:
                row = await cursor.fetchone()
                return row[0] if row and row[0] else None
        except Exception as e:
            logger.error(f"获取最近书籍写入时间失败: {e}")
            return None
        finally:
            if db:
                await db.close()

    @staticmethod
    async def get_sync_config(platform: str = "fanqie") -> RankingSyncConfig:
        """获取同步配置"""
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                "SELECT * FROM ranking_sync_config WHERE platform=?",
                (platform,)
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    return RankingSyncConfig(
                        id=row[0],
                        platform=row[1],
                        sync_frequency=row[2],
                        last_sync_at=row[3],
                        next_sync_at=row[4],
                        is_auto_sync=bool(row[5]),
                        created_at=row[6],
                        updated_at=row[7]
                    )
                # 返回默认配置
                return RankingSyncConfig(platform=platform)
        except Exception as e:
            logger.error(f"获取同步配置失败: {e}")
            return RankingSyncConfig(platform=platform)
        finally:
            if db:
                await db.close()

    @staticmethod
    async def update_sync_config(config: RankingSyncConfig) -> bool:
        """更新同步配置"""
        db = None
        try:
            db = await get_db_connection()
            # 计算下次同步时间
            next_sync = None
            if config.is_auto_sync and config.sync_frequency != "manual":
                for opt in SYNC_FREQUENCY_OPTIONS:
                    if opt.value == config.sync_frequency:
                        next_sync = datetime.now() + timedelta(minutes=opt.minutes)
                        break

            await db.execute(
                """
                INSERT INTO ranking_sync_config 
                (platform, sync_frequency, is_auto_sync, next_sync_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(platform) DO UPDATE SET
                sync_frequency=excluded.sync_frequency,
                is_auto_sync=excluded.is_auto_sync,
                next_sync_at=excluded.next_sync_at,
                updated_at=excluded.updated_at
                """,
                (
                    config.platform,
                    config.sync_frequency,
                    1 if config.is_auto_sync else 0,
                    next_sync,
                    datetime.now()
                )
            )
            await db.commit()
            logger.info(f"更新同步配置成功: {config.sync_frequency}")
            return True
        except Exception as e:
            logger.error(f"更新同步配置失败: {e}")
            return False
        finally:
            if db:
                await db.close()

    @staticmethod
    async def update_sync_config_simple(
        platform: str,
        sync_frequency: str,
        is_auto_sync: bool
    ) -> RankingSyncConfig:
        """简化版更新同步配置（供API使用）"""
        config = RankingSyncConfig(
            platform=platform,
            sync_frequency=sync_frequency,
            is_auto_sync=is_auto_sync
        )
        await RankingService.update_sync_config(config)
        return await RankingService.get_sync_config(platform)

    @staticmethod
    async def update_last_sync_time(platform: str) -> bool:
        """记录「这一轮同步真的完成了」：last_sync_at=now，next_sync_at=now+频率。

        T-205 修的是两件事：
        1. 旧实现用两次 datetime.now() 各算一次（last_sync_at 与 next_sync_at
           分别取时），且口径散落在三个地方各写一遍；
        2. 更关键：它只有「全量同步跑到底」才被调用。增量跳过分支提前 return、
           指纹探测、单分类同步都不写 → next_sync_at 于是一直停在过去
           （实测 2026-10-25 06:04:43，比当下早 4 天）。
        现在统一走 compute_next_sync_at：单一取时点 + 保证 > now。
        """
        db = None
        try:
            now = _now()
            config = await RankingService.get_sync_config(platform)
            next_sync = compute_next_sync_at(
                config.sync_frequency,
                is_auto_sync=config.is_auto_sync,
                base=now,
                now=now,
            )
            db = await get_db_connection()
            await db.execute(
                """
                UPDATE ranking_sync_config 
                SET last_sync_at=?, next_sync_at=?, updated_at=?
                WHERE platform=?
                """,
                (now, next_sync, now, platform)
            )
            await db.commit()
            logger.info(
                f"[last-sync] {platform} 完成时间={now.isoformat()} "
                f"下次同步={next_sync.isoformat() if next_sync else None} "
                f"频率={config.sync_frequency}"
            )
            return True
        except Exception as e:
            logger.error(f"更新同步时间失败: {e}")
            return False
        finally:
            if db:
                await db.close()

    @staticmethod
    async def count_books(platform: str = "fanqie") -> int:
        """ranking_books 现有行数（crawler.db 是唯一真源）。

        返回 -1 表示"查不出来"，与"确实是 0 行"严格区分：把查询异常当成 0 行
        就会制造"库是空的"的假警报，反过来当成有数据又是撒谎。
        """
        db = None
        try:
            db = await get_db_connection()
            async with db.execute(
                "SELECT COUNT(*) AS n FROM ranking_books WHERE platform=?", (platform,)
            ) as cursor:
                row = await cursor.fetchone()
            return int(row["n"] or 0) if row else 0
        except Exception as e:
            logger.error(f"[count_books] 统计 ranking_books 失败: {e}")
            return -1
        finally:
            if db:
                await db.close()

    @staticmethod
    async def legacy_app_db_books_count() -> Optional[int]:
        """app.db 里那张**历史遗留**的空 ranking_books 有几行（诊断用）。

        真数据在 crawler.db；app.db 的同名表是 2026-06 建表留下的壳，由
        core.database 在 app.db 上按 schema 重建，恒 0 行。直接查 app.db 会得到
        "同步成功却 0 行"的假象，所以状态里把两边行数都报出来。
        表不存在/文件不存在都返回 None（"不适用"，不是 0）。
        """
        from app.core.paths import DATABASE_PATH
        import aiosqlite as _aiosqlite

        db = None
        try:
            db = await _aiosqlite.connect(
                f"file:{DATABASE_PATH}?mode=ro", uri=True, timeout=5.0
            )
            async with db.execute(
                "SELECT COUNT(*) FROM ranking_books"
            ) as cursor:
                row = await cursor.fetchone()
            return int(row[0] or 0) if row else None
        except Exception as e:
            logger.debug(f"[legacy-app-db] 读取 app.db.ranking_books 跳过: {e}")
            return None
        finally:
            if db:
                await db.close()

    @staticmethod
    async def ensure_next_sync_at_future(platform: str = "fanqie") -> Optional[datetime]:
        """读状态时兜底：next_sync_at 为空或已过期就按频率重算并落盘。

        为什么读取侧也做一次：写侧已经保证"同步完成就重算"，但这份配置是历史
        遗留数据（实测停在 2026-10-25），只要没被任何一次同步覆盖，屏幕就会一直
        显示过去的时间。读取侧只修正一次并落盘，之后由写侧维护。
        """
        config = await RankingService.get_sync_config(platform)
        if not config.is_auto_sync or config.sync_frequency == "manual":
            return None
        now = _now()
        stored = config.next_sync_at
        if isinstance(stored, str):
            try:
                stored = datetime.fromisoformat(stored)
            except ValueError:
                stored = None
        if stored is not None and stored > now:
            return stored
        nxt = compute_next_sync_at(
            config.sync_frequency,
            is_auto_sync=config.is_auto_sync,
            base=config.last_sync_at if isinstance(config.last_sync_at, datetime) else now,
            now=now,
        )
        db = None
        try:
            db = await get_db_connection()
            await db.execute(
                "UPDATE ranking_sync_config SET next_sync_at=?, updated_at=? WHERE platform=?",
                (nxt, now, platform),
            )
            await db.commit()
            logger.warning(
                f"[next-sync] 读取状态时修正过期 next_sync_at: "
                f"{stored.isoformat() if stored else None} → {nxt.isoformat() if nxt else None}"
            )
        except Exception as e:
            logger.warning(f"[next-sync] 修正 next_sync_at 落盘失败（仍返回修正值）: {e}")
        finally:
            if db:
                await db.close()
        return nxt

    @staticmethod
    async def finalize_sync(platform: str = "fanqie", *, source: str = "sync", persisted: int = 0) -> Dict:
        """一轮同步的收尾（唯一入口）：校验落库行数 + 重算 next_sync_at。

        断言口径：
        * ranking_books 仍是 0 行 ⇒ error=NO_BOOKS_PERSISTED。此时调用方**必须**
          把 last_sync_error 记成这个值——"抓取成功但一点没写进去"不是成功。
        * next_sync_at 一律按 frequency 重算且 > now（见 compute_next_sync_at）。
        返回的 books_count 是收尾这一刻库里的真实行数（不是本轮抓了多少条）。
        """
        books_count = await RankingService.count_books(platform)
        advanced = await RankingService.update_last_sync_time(platform)
        config = await RankingService.get_sync_config(platform)
        if books_count < 0:
            error = "books_count_unavailable"
        elif books_count == 0:
            error = NO_BOOKS_PERSISTED
        else:
            error = None
        next_at = config.next_sync_at
        summary = {
            "platform": platform,
            "source": source,
            "persisted": int(persisted or 0),
            "books_count": books_count,
            "last_sync_at": config.last_sync_at.isoformat() if hasattr(config.last_sync_at, "isoformat") else config.last_sync_at,
            "next_sync_at": next_at.isoformat() if hasattr(next_at, "isoformat") else next_at,
            "config_updated": advanced,
            "error": error,
        }
        _LAST_SYNC_SUMMARY[platform] = dict(summary)
        logger.info(
            f"[sync-finalize] source={source} 本轮抓取={summary['persisted']} "
            f"落库行数={books_count} next_sync_at={summary['next_sync_at']} "
            f"config_updated={advanced} error={error}"
        )
        return summary

    @staticmethod
    async def record_board_snapshot(books, **kwargs) -> Dict:
        """落一批书的每日快照（T-238，委托模块级唯一实现）。"""
        return await record_board_snapshot(books, **kwargs)

    @staticmethod
    async def snapshot_coverage(
        platform: str = "fanqie", snapshot_date: Optional[str] = None
    ) -> Dict:
        """核对"榜里有书的每个分类当天都有快照"（T-238 红线）。"""
        return await snapshot_coverage(platform, snapshot_date)

    @staticmethod
    async def clear_old_data(
        platform: str, days: int = 7, snapshot_retention_days: Optional[int] = None
    ) -> Dict:
        """清理过期数据：ranking_books 按 updated_at，快照表按 snapshot_date。

        T-253：daily_ranking_snapshots 每天约 2,220 行且从来没人删（T-238 已知限制②），
        所以这里跟着同一个调度点一起清，不新开定时器。保留天数由
        RANKING_SNAPSHOT_RETENTION_DAYS 决定（默认 90，非法值落默认并记 warning）。

        返回结构（原来返回 bool；唯一调用方 ranking_scheduler 不看返回值，
        这里改成结构体是为了把 snapshots_deleted 报出去）：
            {platform, success, books_deleted, snapshots_deleted, snapshot_purge, error}
        """
        books_deleted = 0
        error = None
        db = None
        try:
            db = await get_db_connection()
            cutoff = datetime.now() - timedelta(days=days)
            cursor = await db.execute(
                "DELETE FROM ranking_books WHERE platform=? AND updated_at < ?",
                (platform, cutoff)
            )
            books_deleted = int(cursor.rowcount or 0)
            await db.commit()
            logger.info(f"清理 {platform} 的过期数据完成（ranking_books 删除 {books_deleted} 行）")
        except Exception as e:
            error = str(e)
            logger.error(f"清理过期数据失败: {e}")
        finally:
            if db:
                await db.close()

        # 快照清理独立于上面那步：ranking_books 出错不该连累快照表（反之亦然）
        purge = await purge_old_ranking_snapshots(retention_days=snapshot_retention_days)
        if not purge.get("success") and not error:
            error = purge.get("error")
        return {
            "platform": platform,
            "success": error is None,
            "books_deleted": books_deleted,
            "snapshots_deleted": int(purge.get("deleted") or 0),
            "snapshot_purge": purge,
            "error": error,
        }

    @staticmethod
    async def sync_with_playwright(
        platform: str = "fanqie",
        rank_type: str = "阅读榜",
        gender: str = "male",
        category: str = "玄幻脑洞",
    ) -> Dict:
        """
        使用 Playwright / 直连通道实时抓取并同步写入 SQLite（严禁使用离线静态兜底）。

        流程:
        1. 调用 async_scrape_fanqie_ranking 进行真实平台抓取
        2. 成功 → 转换为 RankingBook 并 UPSERT 到数据库 + 写入当日快照
        3. 失败 → 如实返回 success=False（不回退静态离线 JSON）

        返回:
            {"success": True/False, "message": "...", "total": N, "source": "api_direct"/"playwright"/"none"}
        """
        from app.services.crawler_simple import async_scrape_fanqie_ranking, FanqieCrawler

        # ===== 第一通道: Playwright 实时抓取 =====
        try:
            pw_result = await async_scrape_fanqie_ranking(
                rank_type=rank_type,
                gender=gender,
                category=category,
                timeout_ms=60000,
            )
            if pw_result and pw_result.get("book_list"):
                book_list = pw_result["book_list"]
                source = pw_result.get("source", "playwright")
                logger.info(f"[Playwright 同步] 抓取成功 ({source}), 共 {len(book_list)} 本书")

                # 转换为 RankingBook 并保存
                crawler = FanqieCrawler()
                books = []
                for _pos, item in enumerate(book_list, 1):
                    try:
                        book_id = str(item.get('bookId', ''))
                        book_name = crawler._decrypt_text(item.get('bookName', ''))
                        author = crawler._decrypt_text(item.get('author', ''))
                        cover_url = item.get('thumbUri', '')
                        if cover_url and not cover_url.startswith('http'):
                            cover_url = f"https://p3-sign.toutiaoimg.com/tos-cn-i-0000/{cover_url}~tplv-tt-cs0:640:360.jpeg"
                        # V26.8: 封面本地化——fqnovelpic 签名 URL 短时效（数小时内 403），
                        # 同步时立即下载到 data/covers/{book_id}.jpg，DB 存本地端点地址
                        if cover_url and book_id:
                            try:
                                import os as _os
                                from app.core import paths as _paths
                                covers_dir = str(_paths.DATA_DIR / 'covers')
                                _os.makedirs(covers_dir, exist_ok=True)
                                cover_path = _os.path.normpath(_os.path.join(covers_dir, f'{book_id}.jpg'))
                                if not _os.path.exists(cover_path):
                                    async with httpx.AsyncClient(timeout=8, follow_redirects=True) as _img_client:
                                        _img_resp = await _img_client.get(cover_url, headers={
                                            "Referer": "https://fanqienovel.com/",
                                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                                        })
                                    if _img_resp.status_code == 200 and len(_img_resp.content) > 1000:
                                        with open(cover_path, 'wb') as _f:
                                            _f.write(_img_resp.content)
                                if _os.path.exists(cover_path):
                                    cover_url = f"/api/v1/ranking/cover/{book_id}"
                            except Exception as _cov_err:
                                logger.debug(f"封面本地化失败（保留原 URL）: {_cov_err}")
                        description = crawler._decrypt_text(
                            item.get('abstract') or item.get('description') or ''
                        )  # V26.8: 兼容 API 直连通道（键名 description）与 Playwright XHR（键名 abstract）
                        words = _parse_human_readable_number(item.get('wordNumber', '0'))
                        # V22.10: read_count 才是接口回的真·在读（同名的 readCount 恒 "0"）；
                        # 键缺失时 int('') 会抛并让整本书被 except 静默丢掉，故走容错解析器
                        heat = RankingService._read_count_from_item(item)
                        status_raw = str(item.get('creationStatus') or item.get('creation_status') or '0')
                        status = "连载中" if status_raw == "1" else "已完结"
                        last_chapter = item.get('lastChapterTitle', '')
                        rank = _parse_human_readable_number(item.get('currentPos', 0)) or _pos
                        try:
                            rank_change = int(item.get('rankPosDiff') or item.get('rank_pos_diff') or 0)
                        except (TypeError, ValueError):
                            rank_change = 0
                        heat_trend = "up" if rank_change > 0 else ("down" if rank_change < 0 else "stable")

                        # T-100：分类优先用样本自带的 category，样本被放错桶时也算它自己的分类
                        sample_category = crawler._decrypt_text(item.get('category') or '') or category
                        sub_category, last_chapter_title = split_sub_category_and_last_chapter(
                            item.get('sub_category'), last_chapter
                        )

                        book = RankingBook(
                            book_id=f"fanqie_{book_id}",
                            rank=rank,
                            name=book_name,
                            author=author,
                            category=sample_category,
                            # T-100：sub_category 只装真·子分类，最后章节归 last_chapter_title
                            sub_category=sub_category,
                            last_chapter_title=last_chapter_title,
                            words=words,
                            status=status,
                            platform=platform,
                            heat=heat,
                            heat_trend=heat_trend,
                            rank_pos_diff=rank_change,
                            # T-100：番茄榜单接口不给周点击，原来写 heat 等于把在读当周点击
                            weekly_clicks=0,
                            # V22.10 去编造：接口没有收藏/评分字段，
                            # heat//2 与 8.0+(20-名次) 都是拿名次换出来的假数
                            collection_count=0,
                            rating=0.0,
                            # T-100：只留真实分类，不再每本硬塞「热门」
                            tags=json.dumps([sample_category] if sample_category else []),
                            description=description[:200] if description else "",
                            cover_url=cover_url if cover_url else "",
                            rank_type=rank_type,
                            gender=gender,
                        )
                        books.append(book)
                    except Exception as e:
                        logger.warning(f"[Playwright 同步] 转换单本书失败: {e}")
                        continue

                if books:
                    await RankingService.save_books(books)
                    # T-238：单分类同步（含 /sync/playwright 与首次访问的自动抓取）
                    # 同样要落当天快照，否则该分类的风向标永远 no_snapshot。
                    # 只有真抓到的数据才配叫"今天的榜"——下面的 fallback_json
                    # 通道是仓库自带的静态缓存，不写快照。
                    snapshot_note = ""
                    try:
                        snap = await RankingService.record_board_snapshot(
                            books,
                            platform=platform,
                            gender=gender,
                            rank_type=rank_type,
                            category=category,
                            source=f"playwright:{source}",
                            snapshot_at=datetime.now(),
                        )
                        snapshot_note = (
                            f"，快照 {snap.get('rows')} 行"
                            if snap.get("written")
                            else f"，快照未落（{snap.get('reason')}）"
                        )
                    except Exception as snap_e:
                        logger.error(f"[Playwright 同步] 快照写入失败（书已落库）: {snap_e}")
                        snapshot_note = f"，快照写入失败: {snap_e}"
                    return {
                        "success": True,
                        "message": (
                            f"Playwright 实时同步成功: {rank_type} ({gender}/{category}), "
                            f"共 {len(books)} 本{snapshot_note}"
                        ),
                        "total": len(books),
                        "source": source,
                    }
        except Exception as e:
            logger.warning(f"[Playwright 同步] 抓取异常: {e}")

        # ===== 严禁使用 fanqieRealData.json 离线兜底：失败直接如实返回空 =====
        return {
            "success": False,
            "message": f"实时抓取失败: {rank_type} ({gender}/{category})",
            "total": 0,
            "source": "none",
        }

    @staticmethod
    def _load_fanqie_real_data(rank_type: str, gender: str, category: str) -> Optional[list]:
        """已禁用：严禁在 AI 扫榜与排行榜加载离线静态 fanqieRealData.json 数据。"""
        return None

    @staticmethod
    def _parse_word_count(word_str: str) -> int:
        """解析字数字符串 (如 '118.7万' → 1187000)"""
        try:
            if isinstance(word_str, (int, float)):
                return int(word_str)
            word_str = str(word_str).strip()
            if '万' in word_str:
                return int(float(word_str.replace('万', '')) * 10000)
            elif '亿' in word_str:
                return int(float(word_str.replace('亿', '')) * 100000000)
            return int(float(word_str))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _parse_read_count(count_str: str) -> int:
        """解析阅读量字符串 (如 '68.2万' → 682000)"""
        return RankingService._parse_word_count(count_str)

    @staticmethod
    def _read_count_from_item(item: dict) -> int:
        """从一条榜单原始数据里取真·在读人数，取不到就是 0。

        V22.10 实测：实时接口回的 read_count 才是真·在读，同名的 readCount
        在那条通道里**恒为 "0"**；popularity 是另一条通道（简单爬虫）的键名。
        所以优先级固定为 read_count → popularity → readCount，
        逐个别名尝试到第一个 >0 的值就返回（不能像 `a or b or c` 那样被字符串
        "0" 截停）。全部取不到返回 0——0 的原意是"平台没回传"，
        前端据此显示「未取到在读」并且不发热度徽章，不是"零个人在读"。
        """
        # T-202：指纹与入库共用同一套取值口径，避免"入库按 read_count、指纹按 readCount"
        # 这种一改就分裂的两份实现。
        return read_count_of(item)
