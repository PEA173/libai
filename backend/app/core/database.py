"""
梨最好食小说创作软件 - 数据库初始化模块
使用 aiosqlite 进行异步数据库操作
包含自愈机制：服务器启动时自动检测并创建缺失的表
"""

import aiosqlite
import asyncio
import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import AsyncGenerator, Any, Callable, Dict, Optional, TypeVar

from app.core.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

# 每个数据库路径只需在进程首次连接时设置一次 WAL 模式；
# 避免每次 GET 请求都执行 PRAGMA journal_mode=WAL 触发排他写锁导致接口卡死 15-30 秒。
_WAL_INITIALIZED_PATHS: set[str] = set()


async def retry_db_operation(
    func: Callable[..., Any],
    *args: Any,
    max_retries: int = 3,
    retry_delay: float = 0.5,
    **kwargs: Any,
) -> T:
    """
    数据库操作重试辅助函数。

    当遇到 OperationalError（如 database is locked）时自动重试，
    每次重试之间有指数退避延迟。

    参数:
        func: 要执行的异步函数
        *args: 位置参数
        max_retries: 最大重试次数（默认 3）
        retry_delay: 首次重试延迟秒数（默认 0.5s，后续指数退避）
        **kwargs: 关键字参数

    返回:
        func 的返回值

    异常:
        重试次数耗尽后抛出最后一次的异常

    用法:
        result = await retry_db_operation(db.execute, "SELECT * FROM novels")
        # 或
        async def my_func():
            await db.execute("INSERT ...")
            await db.commit()
        await retry_db_operation(my_func, max_retries=5)
    """
    last_exc = None
    for attempt in range(1, max_retries + 1):
        try:
            return await func(*args, **kwargs)
        except aiosqlite.OperationalError as e:
            last_exc = e
            error_msg = str(e).lower()
            # 只对 "database is locked" 或 "busy" 类错误重试
            if "locked" in error_msg or "busy" in error_msg:
                delay = retry_delay * (2 ** (attempt - 1))  # 指数退避
                logger.warning(
                    f"[数据库重试] 第 {attempt}/{max_retries} 次重试，"
                    f"延迟 {delay:.1f}s，错误: {e}"
                )
                await asyncio.sleep(delay)
            else:
                raise  # 非锁相关错误直接抛出
        except Exception as exc:
            logger.debug("[数据库重试] 非预期异常，直接抛出: %s", exc)
            raise  # 非 OperationalError 直接抛出

    logger.error(f"[数据库重试] 重试 {max_retries} 次后仍失败: {last_exc}")
    raise last_exc


async def get_db(name: str = "app") -> AsyncGenerator[aiosqlite.Connection, None]:
    """
    获取数据库连接的异步依赖
    用法: db: aiosqlite.Connection = Depends(get_db)
    name: "app" (默认，核心业务) 或 "crawler" (爬虫/榜单/热梗)
    """
    from app.core.paths import DATABASE_PATH, CRAWLER_DB_PATH, assert_not_production_db
    db_path = CRAWLER_DB_PATH if name == "crawler" else DATABASE_PATH
    assert_not_production_db(db_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)

    last_exc = None
    for attempt in range(1, 4):
        try:
            db = await aiosqlite.connect(
                str(db_path),
                timeout=30.0,
                isolation_level=None,
            )
            break
        except aiosqlite.OperationalError as e:
            last_exc = e
            delay = 0.5 * (2 ** (attempt - 1))
            logger.warning(
                f"[get_db] 连接失败，第 {attempt}/3 次重试，"
                f"延迟 {delay:.1f}s，错误: {e}"
            )
            await asyncio.sleep(delay)
    else:
        logger.error(f"[get_db] 连接重试 3 次后仍失败: {last_exc}")
        raise last_exc

    try:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA busy_timeout=30000;")
        db_key = str(db_path)
        if db_key not in _WAL_INITIALIZED_PATHS:
            await db.execute("PRAGMA journal_mode=WAL;")
            _WAL_INITIALIZED_PATHS.add(db_key)
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA cache_size=-64000;")
        yield db
    finally:
        await db.close()


async def _init_pragmas(db) -> None:
    """初始化SQLite PRAGMA 优化配置"""
    # ===== 性能优化：启用 WAL 模式 + 同步级别调整 =====
    await db.execute("PRAGMA busy_timeout=30000;")
    try:
        await db.execute("PRAGMA journal_mode=WAL;")
    except Exception as e:
        logger.warning(f"PRAGMA journal_mode=WAL 启用跳过或延迟: {e}")
    await db.execute("PRAGMA synchronous=NORMAL;")
    await db.execute("PRAGMA cache_size=-64000;")  # 64MB 页缓存
    await db.execute("PRAGMA temp_store=MEMORY;")
    await db.execute("PRAGMA mmap_size=268435456;")  # 256MB memory-mapped I/O


# ========== T-217 统一对话线程（global / incubation / editor） ==========

# 线程表 + 旧会话映射的建表/迁移 SQL 全部集中在这里：
# 同一个函数既建表又做一次性映射，启动的极速核心初始化就会跑完（190 行量级，毫秒级）。

_CHAT_SCOPES = ("global", "incubation", "editor")


def build_chat_range_key(scope: str, project_id=None, chapter_id=None, stage=None) -> str:
    """范围键：同一入口 + 同一项目/章节/阶段 = 一段可续聊的对话范围。

    空值一律写成空串（不用 NULL）——SQLite 的唯一索引把 NULL 当互不相等，
    用空串才能让"全局对话只有一条在线线程"这条约束真正生效。
    """
    return "|".join([
        (scope or "").strip(),
        (project_id or "").strip(),
        (chapter_id or "").strip(),
        (stage or "").strip(),
    ])


async def _init_chat_thread_tables(db) -> None:
    """建 chat_threads、扩展 chat_messages，并把旧 chat_sessions 一次性归到 scope=global。

    纪律：只增不删——旧 50 条会话 / 140 条消息一行都不动，只补引用列。
    """
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chat_threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_key TEXT NOT NULL,
            range_key TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'global',
            project_id TEXT NOT NULL DEFAULT '',
            chapter_id TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '新对话',
            title_locked INTEGER NOT NULL DEFAULT 0,
            legacy_session_id INTEGER DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            archived INTEGER NOT NULL DEFAULT 0
        )
    """)
    await db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_threads_key ON chat_threads(thread_key)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_threads_range "
        "ON chat_threads(range_key, archived, updated_at)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_threads_scope ON chat_threads(scope, archived)"
    )

    # 消息表补列：thread_id（线程归属）/ superseded_by（重生成的引用，物理保留原消息）
    # / msg_key（前端跨端幂等键）/ meta（模型、来源等可选载荷）
    _cursor = await db.execute("PRAGMA table_info(chat_messages)")
    _msg_cols = {row[1] for row in await _cursor.fetchall()}
    for _col, _ddl in (
        ("thread_id", "ALTER TABLE chat_messages ADD COLUMN thread_id INTEGER DEFAULT NULL"),
        ("superseded_by", "ALTER TABLE chat_messages ADD COLUMN superseded_by INTEGER DEFAULT NULL"),
        ("msg_key", "ALTER TABLE chat_messages ADD COLUMN msg_key TEXT DEFAULT NULL"),
        ("meta", "ALTER TABLE chat_messages ADD COLUMN meta TEXT DEFAULT NULL"),
    ):
        if _col not in _msg_cols:
            await db.execute(_ddl)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id, id)"
    )
    # 局部唯一索引：msg_key 为 NULL 的旧行不参与，非 NULL 才要求跨端唯一（并发写去重）
    await db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_messages_msg_key "
        "ON chat_messages(msg_key) WHERE msg_key IS NOT NULL"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_superseded "
        "ON chat_messages(superseded_by) WHERE superseded_by IS NOT NULL"
    )

    await _migrate_legacy_chat_sessions(db)

    # 归一化（幂等）：早期迁移把旧会话的 range_key 写成了 global 空范围，
    # 会与全局入口自身的线程抢"最近一条线程"。旧会话一律挪到独立 legacy 范围。
    await db.execute(
        "UPDATE chat_threads "
        "SET range_key = range_key || '#legacy' || legacy_session_id "
        "WHERE legacy_session_id IS NOT NULL AND range_key NOT LIKE '%#legacy%'"
    )


async def _migrate_legacy_chat_sessions(db) -> None:
    """旧 chat_sessions → chat_threads（scope=global）的一次性映射。

    幂等：靠 chat_threads.legacy_session_id 的唯一索引判断是否已映射过，只增不删，
    不新建 chat_sessions 行，也不改旧行的 session_id（旧接口照旧能读）。
    """
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chat_legacy_migrations (
            legacy_session_id INTEGER PRIMARY KEY,
            thread_id INTEGER NOT NULL,
            migrated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    try:
        cursor = await db.execute(
            "SELECT s.id, s.title, s.novel_id, s.chapter_id, s.created_at, s.updated_at "
            "FROM chat_sessions s "
            "LEFT JOIN chat_legacy_migrations m ON m.legacy_session_id = s.id "
            "WHERE m.legacy_session_id IS NULL"
        )
        rows = await cursor.fetchall()
    except Exception as _e:  # 旧库可能还没有 chat_sessions（极简库/首次建库）
        logger.debug(f"[chat_threads] 旧会话迁移跳过: {_e}")
        return

    for _sid, _title, _novel_id, _chapter_id, _created, _updated in rows:
        _now = datetime.now().isoformat()
        # 旧会话独占一个 legacy 范围：否则它会和"全局入口自己的在线线程"抢同一个
        # range_key，新写的全局对话就被塞进某条旧会话里去了。
        _range = f"{build_chat_range_key('global')}#legacy{_sid}"
        _key = f"{_range}"
        await db.execute(
            "INSERT OR IGNORE INTO chat_threads "
            "(thread_key, range_key, scope, project_id, chapter_id, stage, title, "
            " title_locked, legacy_session_id, created_at, updated_at, archived) "
            "VALUES (?, ?, 'global', ?, ?, '', ?, 1, ?, ?, ?, 0)",
            (
                _key, _range,
                str(_novel_id) if _novel_id else "",
                str(_chapter_id) if _chapter_id else "",
                (_title or "新对话"), _sid,
                str(_created or _now), str(_updated or _now),
            ),
        )
        _tc = await db.execute("SELECT id FROM chat_threads WHERE thread_key=?", (_key,))
        _trow = await _tc.fetchone()
        if _trow is None:
            continue
        _tid = _trow[0]
        # 旧消息补上 thread_id 引用；session_id 原样保留（旧接口仍按它读）
        await db.execute(
            "UPDATE chat_messages SET thread_id=? "
            "WHERE session_id=? AND thread_id IS NULL",
            (_tid, _sid),
        )
        await db.execute(
            "INSERT OR IGNORE INTO chat_legacy_migrations (legacy_session_id, thread_id) "
            "VALUES (?, ?)",
            (_sid, _tid),
        )
    if rows:
        logger.info(f"[chat_threads] ✅ 旧会话已映射到统一线程表: {len(rows)} 条")


async def _init_core_tables(db) -> None:
    """初始化基础表（novels, chapters, characters, settings, chat）"""
    # ========== 基础表 ==========

    # 小说表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            genre TEXT DEFAULT '',
            tags TEXT DEFAULT '[]',
            status TEXT DEFAULT 'draft',
            word_count INTEGER DEFAULT 0,
            author TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 三中心血缘迁移（V22.21）：商业定位字段 + 孵化来源追踪（幂等）
    for col, defn in [
        ("selling_point", "TEXT DEFAULT ''"),
        ("target_reader", "TEXT DEFAULT ''"),
        ("positioning", "TEXT DEFAULT ''"),
        ("source_incubation_id", "TEXT DEFAULT ''"),
        ("source_incubation_final_id", "TEXT DEFAULT ''"),
        # 封面上传/本地生成/列表自愈都读写 novels.cover_url，建表却漏了这列
        # → generate-local-cover 500「no such column: cover_url」（质量环 P0-4）
        ("cover_url", "TEXT DEFAULT ''"),
    ]:
        cursor = await db.execute("PRAGMA table_info(novels)")
        columns = {row[1] for row in await cursor.fetchall()}
        if col not in columns:
            try:
                await db.execute(f"ALTER TABLE novels ADD COLUMN {col} {defn}")
                logger.info(f"[数据库自愈] 新增列 novels.{col}")
            except Exception as exc:
                # 并发启动下另一实例可能刚巧已建该列，幂等跳过（duplicate column name）
                logger.debug("[数据库自愈] novels.%s 列已存在，跳过: %s", col, exc)
                await db.rollback()

    # 章节表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            chapter_number INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'draft',
            content_hash TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 角色表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            alias TEXT DEFAULT '',
            description TEXT DEFAULT '',
            personality TEXT DEFAULT '',
            background TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 设置表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE,
            value TEXT DEFAULT '',
            category TEXT DEFAULT 'general',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 对话会话表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT DEFAULT '新对话',
            novel_id TEXT DEFAULT NULL,
            chapter_id TEXT DEFAULT NULL,
            model TEXT DEFAULT '',
            system_prompt TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 对话消息表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            model TEXT DEFAULT '',
            tokens INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        )
    """)

    # P1 会话收编：前端会话键是 uuid 字符串，本表主键是自增整数——
    # 用 session_key 列映射前端键，消息行仍挂内部 id（外键不变）
    _cursor = await db.execute("PRAGMA table_info(chat_sessions)")
    _chat_cols = {row[1] for row in await _cursor.fetchall()}
    if "session_key" not in _chat_cols:
        await db.execute("ALTER TABLE chat_sessions ADD COLUMN session_key TEXT DEFAULT NULL")
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_sessions_key ON chat_sessions(session_key)"
    )

    # T-217 统一对话线程：全局助手 / 孵化 AI / 创作面板共用一套落库规则
    await _init_chat_thread_tables(db)

    # 小说分析缓存表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS novel_analysis_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            analysis_type TEXT NOT NULL,
            result_json TEXT NOT NULL,
            extracted_genes TEXT DEFAULT '',
            chapter_count INTEGER DEFAULT 0,
            char_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, analysis_type)
        )
    """)

    # 学习记录表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS learning_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            category TEXT DEFAULT 'general',
            mastery_level INTEGER DEFAULT 0,
            review_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 工具调用审计表（V16.0 持久化）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS tool_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            novel_id INTEGER,
            tool_name TEXT NOT NULL,
            arguments TEXT,
            result TEXT,
            error TEXT,
            success INTEGER DEFAULT 1,
            duration_ms REAL DEFAULT 0,
            permission_level TEXT DEFAULT 'READ',
            created_at TEXT NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_tool_audit_session ON tool_audit_log(session_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_tool_audit_tool ON tool_audit_log(tool_name)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_tool_audit_created ON tool_audit_log(created_at)")


async def _init_ranking_tables(db) -> None:
    """初始化AI 扫榜与排行榜核心表"""
    # ========== AI 扫榜与排行榜核心表 ==========

    # 榜单书籍表
    await db.execute("""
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
            UNIQUE(book_id, rank_type, gender, category)
        )
    """)
    logger.info("[数据库自愈] ✅ ranking_books 表已就绪")

    # 榜单同步配置表
    await db.execute("""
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
        )
    """)

    # 插入默认配置
    await db.execute("""
        INSERT OR IGNORE INTO ranking_sync_config (platform, sync_frequency, is_auto_sync)
        VALUES ('fanqie', 'daily', 1)
    """)
    logger.info("[数据库自愈] ✅ ranking_sync_config 表已就绪")

    # 每日榜单书籍快照表（v9.1 分布式 AI 扫榜引擎）
    await db.execute("""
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
    """)
    logger.info("[数据库自愈] ✅ daily_ranking_snapshots 表已就绪")

    # 品类趋势分析与预测报告表（v9.1 分布式 AI 扫榜引擎）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS category_trends (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analysis_date DATE NOT NULL DEFAULT (date('now')),
            channel VARCHAR(10) NOT NULL,
            category_name VARCHAR(50) NOT NULL,
            trend_report TEXT NOT NULL DEFAULT '',
            predicted_wind_json TEXT DEFAULT '{}',
            uniquely_inspired_json TEXT DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(analysis_date, channel, category_name)
        )
    """)
    logger.info("[数据库自愈] ✅ category_trends 表已就绪")



async def _init_creative_tables(db) -> None:
    """初始化创作中心表（outlines, world, foreshadowings, timeline, items 等）"""
    # ========== 创作中心表 ==========

    # 大纲表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS outlines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            content TEXT DEFAULT '',
            chapter_range TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 世界观设定表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            category TEXT DEFAULT 'general',
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            rules TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # ========== VVD风格世界观地图表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'concept',
            name TEXT NOT NULL,
            aliases TEXT DEFAULT '[]',
            summary TEXT DEFAULT '',
            description TEXT DEFAULT '',
            properties TEXT DEFAULT '{}',
            image_url TEXT DEFAULT '',
            map_layer_id INTEGER,
            map_x REAL,
            map_y REAL,
            importance INTEGER DEFAULT 3,
            source_chapters TEXT DEFAULT '[]',
            auto_extracted BOOLEAN DEFAULT 1,
            user_confirmed BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # ========== 实体/关系类型注册表（融合契约八：EntityTypeRegistry / RelationTypeRegistry）==========
    # 类型可扩展：新增实体/关系类型不改 world_entities/world_relationships 表结构，
    # 注册到下方注册表即可（properties JSON 承载类型特有字段）。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_entity_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            type_key TEXT NOT NULL,
            label TEXT NOT NULL,
            icon TEXT DEFAULT '',
            color TEXT DEFAULT '#8b5cf6',
            sort_order INTEGER DEFAULT 0,
            builtin BOOLEAN DEFAULT 0,
            description TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (novel_id, type_key)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_relation_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            type_key TEXT NOT NULL,
            label TEXT NOT NULL,
            category TEXT DEFAULT 'other',
            symmetric BOOLEAN DEFAULT 0,
            sort_order INTEGER DEFAULT 0,
            builtin BOOLEAN DEFAULT 0,
            description TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (novel_id, type_key)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_entity_sections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            section_key TEXT NOT NULL DEFAULT 'overview',
            title TEXT NOT NULL DEFAULT '',
            content TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            FOREIGN KEY (entity_id) REFERENCES world_entities(id) ON DELETE CASCADE
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'related',
            label TEXT DEFAULT '',
            weight REAL DEFAULT 1.0,
            description TEXT DEFAULT '',
            auto_extracted BOOLEAN DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (source_id) REFERENCES world_entities(id) ON DELETE CASCADE,
            FOREIGN KEY (target_id) REFERENCES world_entities(id) ON DELETE CASCADE
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            era TEXT DEFAULT '',
            time_label TEXT DEFAULT '',
            description TEXT DEFAULT '',
            linked_entities TEXT DEFAULT '[]',
            sort_order REAL DEFAULT 0,
            auto_extracted BOOLEAN DEFAULT 1,
            is_turning_point BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_map_layers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            style_preset TEXT DEFAULT 'default',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 伏笔表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS foreshadowings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            category TEXT DEFAULT 'mainline',
            recovery_level TEXT DEFAULT 'B',
            plant_chapter TEXT DEFAULT '',
            resolve_chapter TEXT DEFAULT '',
            status TEXT DEFAULT 'planted',
            priority INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 物品轨迹表（事实核查引擎第5类MCP资源：记录物品持有者/位置/状态演变）
    # item_id 关联 items.id（改名不断链）；旧行 item_id 为 NULL 时按 item_name 兜底匹配。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS item_trajectories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            item_id INTEGER,
            item_name TEXT NOT NULL,
            description TEXT DEFAULT '',
            current_holder TEXT DEFAULT '',
            current_location TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            first_chapter TEXT DEFAULT '',
            last_chapter TEXT DEFAULT '',
            timeline TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 因果链表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS causality_chains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            cause TEXT NOT NULL,
            effect TEXT NOT NULL,
            description TEXT DEFAULT '',
            chapter TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 矛盾结构表（创作方法论引擎 P1：主要/次要矛盾、矛盾主要方面、转化条件、五维 delta）
    # superseded_by 指向被本条升级替代的旧主要矛盾，沿链回溯即主要矛盾升级史
    await db.execute("""
        CREATE TABLE IF NOT EXISTS story_contradictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            scope TEXT NOT NULL DEFAULT 'chapter',
            scope_ref TEXT DEFAULT '',
            side_a TEXT NOT NULL DEFAULT '',
            side_b TEXT NOT NULL DEFAULT '',
            incompatible_reason TEXT DEFAULT '',
            role TEXT NOT NULL DEFAULT 'secondary',
            relation TEXT DEFAULT '',
            dominant_side TEXT DEFAULT '',
            dominant_evidence TEXT DEFAULT '',
            transform_conditions TEXT DEFAULT '[]',
            delta_json TEXT DEFAULT '{}',
            verdict TEXT DEFAULT '',
            minimal_fixes TEXT DEFAULT '[]',
            chapter_from INTEGER,
            chapter_to INTEGER,
            superseded_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_contradictions_novel "
        "ON story_contradictions(novel_id, scope, scope_ref)"
    )

    # 立场-利益-资源画像表（创作方法论引擎 P2：处境推导行为，替代标签人设）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS character_stake_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            character_name TEXT NOT NULL DEFAULT '',
            identity TEXT DEFAULT '',
            resources TEXT DEFAULT '[]',
            dependencies TEXT DEFAULT '[]',
            core_interest TEXT DEFAULT '',
            fear_losing TEXT DEFAULT '',
            desire TEXT DEFAULT '',
            info_knows TEXT DEFAULT '[]',
            info_unknown TEXT DEFAULT '[]',
            constraints TEXT DEFAULT '[]',
            stance TEXT DEFAULT '',
            derivation_chain TEXT DEFAULT '',
            flip_trigger TEXT DEFAULT '',
            conflict_with_protagonist TEXT DEFAULT '',
            anti_patterns TEXT DEFAULT '[]',
            updated_chapter INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_stake_profiles_novel "
        "ON character_stake_profiles(novel_id, character_name)"
    )

    # 认知轨迹节点表（创作方法论引擎 P2：实践-认识循环，与 emotion_curves 并列）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS character_cognition_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            character_name TEXT NOT NULL DEFAULT '',
            chapter INTEGER,
            event TEXT DEFAULT '',
            old_belief TEXT DEFAULT '',
            new_belief TEXT DEFAULT '',
            behavior_change TEXT DEFAULT '',
            level INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_cognition_nodes_novel "
        "ON character_cognition_nodes(novel_id, character_name, chapter)"
    )

    # 认知轨迹角色级快照（GPT 校准后 7.2：pseudo_growth/current_belief 持久化）
    # nodes 表只存节点行，LLM 输出的角色级字段（initial/current_belief、伪成长判定）
    # 原先随返回值丢弃——本表每角色一行，REPLACE 幂等覆盖；注入生成器时用作
    # 「当前信条」首选来源（current_belief 是 LLM 对轨迹的总结，比节点行更准），
    # 并提供 pseudo_growth 供生成侧约束「成长必须由现实结果驱动」
    await db.execute("""
        CREATE TABLE IF NOT EXISTS character_cognition_meta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            character_name TEXT NOT NULL DEFAULT '',
            initial_belief TEXT DEFAULT '',
            current_belief TEXT DEFAULT '',
            pseudo_growth TEXT DEFAULT '[]',
            input_fingerprint TEXT DEFAULT '',
            analysis_origin TEXT DEFAULT '',
            source_revision TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_cogmeta_uniq "
        "ON character_cognition_meta(novel_id, project_id, character_name)"
    )

    # 认知事件候选表（GPT 校准 P6-E：章末认知事件候选检测）
    # 核心约束：只产候选不自动写轨迹——「发生坏事」≠「认知变化」，必须四要素
    # 证据链齐备（belief_before + action + consequence + belief_change_evidence），
    # 用户确认后才写入 character_cognition_nodes，防止污染已建立的认知轨迹。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS cognition_event_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            character_name TEXT NOT NULL DEFAULT '',
            chapter INTEGER,
            belief_before TEXT DEFAULT '',
            action TEXT DEFAULT '',
            consequence TEXT DEFAULT '',
            belief_change_evidence TEXT DEFAULT '',
            suggested_new_belief TEXT DEFAULT '',
            confidence TEXT DEFAULT 'low',
            status TEXT DEFAULT 'pending',
            input_fingerprint TEXT DEFAULT '',
            analysis_origin TEXT DEFAULT '',
            source_revision TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_cogevent_novel_status "
        "ON cognition_event_candidates(novel_id, status, chapter)"
    )

    # 社会结构切片表（创作方法论引擎 P2：分层处境 + 大事件落地）
    # org_meta 冗余存组织级结论（运行逻辑/最紧摩擦/失灵条件/主角上升阻力），读时任取一行
    await db.execute("""
        CREATE TABLE IF NOT EXISTS social_strata (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL DEFAULT '',
            project_id TEXT DEFAULT '',
            org_name TEXT NOT NULL DEFAULT '',
            layer_name TEXT NOT NULL DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            resources TEXT DEFAULT '[]',
            wants TEXT DEFAULT '',
            fears TEXT DEFAULT '',
            constraints TEXT DEFAULT '',
            info TEXT DEFAULT '',
            friction TEXT DEFAULT '',
            behavior TEXT DEFAULT '',
            event_impact TEXT DEFAULT '[]',
            org_meta TEXT DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_social_strata_novel "
        "ON social_strata(novel_id, org_name, sort_order)"
    )

    # P6 成本幂等/审计列（四张方法论表统一）：老库幂等补列
    # - input_fingerprint：成本幂等指纹（type|scope|scope_ref|内容revision 的 sha1），
    #   系统自动分析命中即 SKIP，不重复调 LLM
    # - analysis_origin：user_manual（用户/Agent 手动）/ system_auto（创作事件自动触发）
    # - source_revision：分析对象的内容指纹（章节文本 sha16，改一个字即变）
    _methodology_idem_columns = [
        ("input_fingerprint", "TEXT DEFAULT ''"),
        ("analysis_origin", "TEXT DEFAULT 'user_manual'"),
        ("source_revision", "TEXT DEFAULT ''"),
    ]
    for _tbl in (
        "story_contradictions",
        "character_stake_profiles",
        "character_cognition_nodes",
        "social_strata",
    ):
        _cur = await db.execute(f"PRAGMA table_info({_tbl})")
        _existing = {row[1] for row in await _cur.fetchall()}
        for _col, _def in _methodology_idem_columns:
            if _col not in _existing:
                await db.execute(f"ALTER TABLE {_tbl} ADD COLUMN {_col} {_def}")

    # 真相文件表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS truth_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            is_revealed INTEGER DEFAULT 0,
            reveal_chapter TEXT DEFAULT '',
            importance TEXT DEFAULT 'normal',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 剧情时序表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            time_label TEXT DEFAULT '',
            chapter TEXT DEFAULT '',
            event_type TEXT DEFAULT 'plot',
            sort_order INTEGER DEFAULT 0,
            importance TEXT DEFAULT 'normal',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 情感曲线表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS emotion_curves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter TEXT NOT NULL,
            emotion_type TEXT DEFAULT '',
            intensity INTEGER DEFAULT 5,
            description TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 备忘录表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS memos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            category TEXT DEFAULT 'general',
            is_pinned INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 道具物品管理表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            icon TEXT DEFAULT '',
            category TEXT DEFAULT '装备',
            sub_category TEXT DEFAULT '',
            rarity TEXT DEFAULT '普通',
            effect TEXT DEFAULT '',
            acquisition TEXT DEFAULT '',
            status TEXT DEFAULT '未获取',
            owner_id TEXT DEFAULT '',
            location_id TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 小说增强策略表 (Enhancement Policy)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS enhancement_policies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL UNIQUE,
            chapter_title_format TEXT DEFAULT '第{number}章 {title}',
            point_of_view TEXT DEFAULT 'third',
            forbidden_phrases TEXT DEFAULT '[]',
            preferred_style TEXT DEFAULT '',
            max_ai_assist_level TEXT DEFAULT 'polish',
            genre TEXT DEFAULT '',
            tone TEXT DEFAULT 'balanced',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[数据库自愈] ✅ enhancement_policies 表已就绪")

    # 章节联动关系表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS creative_linkages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            element_type TEXT NOT NULL,
            element_id TEXT NOT NULL,
            paragraph_num INTEGER DEFAULT 0,
            snippet TEXT DEFAULT '',
            associated_event TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 为已存在的世界观设定表补充缺失字段
    cursor = await db.execute("PRAGMA table_info(world_settings)")
    world_cols = [row[1] for row in await cursor.fetchall()]
    for col, col_def in [
        ("map_type", "TEXT DEFAULT 'location'"),
        ("coords_2d", "TEXT DEFAULT ''"),
        ("coords_3d", "TEXT DEFAULT ''"),
        ("node_type", "TEXT DEFAULT ''"),
        ("parent_id", "INTEGER"),
        ("coordinate_x", "REAL DEFAULT 0"),
        ("coordinate_y", "REAL DEFAULT 0"),
    ]:
        if col not in world_cols:
            try:
                await db.execute(f"ALTER TABLE world_settings ADD COLUMN {col} {col_def}")
                logger.info(f"[数据库自愈] 为 world_settings 表添加缺失字段: {col}")
            except Exception as e:
                logger.warning(f"[数据库自愈] world_settings 添加 {col} 字段失败: {e}")



async def _init_v10_extension(db) -> None:
    """初始化 V10.7 扩展 + 数据迁移"""
    # ========== V10.7 新增表 ==========

    # V10.7 多智能体圆桌辩论：辩论会议主表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS sw_debates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # V10.7 辩论发言记录表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS sw_debate_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debate_id INTEGER NOT NULL,
            agent_name TEXT NOT NULL,
            avatar_color TEXT,
            content TEXT NOT NULL,
            round_number INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(debate_id) REFERENCES sw_debates(id)
        )
    """)

    # ========== 数据迁移：worldview_nodes → world_settings ==========
    try:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='worldview_nodes'"
        )
        if await cursor.fetchone():
            # 迁移 worldview_nodes 数据到 world_settings
            await db.execute("""
                INSERT INTO world_settings (novel_id, name, description, node_type, parent_id, coordinate_x, coordinate_y, created_at, updated_at)
                SELECT novel_id, name, description, node_type, parent_id, coordinate_x, coordinate_y, created_at, updated_at
                FROM worldview_nodes
                WHERE NOT EXISTS (
                    SELECT 1 FROM world_settings ws
                    WHERE ws.novel_id = worldview_nodes.novel_id AND ws.name = worldview_nodes.name
                )
            """)
            # 旧表处置：首次迁移重命名为备份；若备份已存在（历史迁移已完成，
            # 表是被旧版建表逻辑重建的空壳）则直接删除，避免每次启动重命名失败告警
            cursor = await db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='worldview_nodes_backup'"
            )
            if await cursor.fetchone():
                await db.execute("DROP TABLE worldview_nodes")
                await db.commit()
                logger.info("[数据库自愈] ✅ worldview_nodes 残留空表已清理（备份表已存在，数据已在 world_settings）")
            else:
                await db.execute("ALTER TABLE worldview_nodes RENAME TO worldview_nodes_backup")
                await db.commit()
                logger.info("[数据库自愈] ✅ worldview_nodes 数据已迁移到 world_settings，旧表已重命名为 worldview_nodes_backup")
    except Exception as e:
        logger.warning(f"[数据库自愈] worldview_nodes 迁移失败: {e}")



async def _init_fts_indexes(db) -> None:
    """初始化FTS5 全文搜索 + 性能索引"""
    # ========== FTS5 全文搜索索引 ==========

    try:
        await db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
                title, content,
                content='chapters',
                content_rowid='rowid',
                tokenize='trigram'
            )
        """)
        logger.info("[数据库自愈] ✅ chapters_fts FTS5 虚表已就绪")
    except Exception as e:
        logger.warning(f"[数据库自愈] FTS5 虚表创建失败（可能不支持）: {e}")

    # ========== 性能索引（在所有表创建之后） ==========

    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_chapters_novel_id ON chapters(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_chapters_novel_words ON chapters(novel_id, word_count)",
        "CREATE INDEX IF NOT EXISTS idx_characters_novel ON characters(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_outlines_novel ON outlines(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_world_settings_novel ON world_settings(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_foreshadows_novel_status ON foreshadowings(novel_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_memos_novel ON memos(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_items_novel ON items(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_enhancement_policies_novel ON enhancement_policies(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_linkages_novel_chapter ON creative_linkages(novel_id, chapter_id)",
        "CREATE INDEX IF NOT EXISTS idx_linkages_element ON creative_linkages(element_type, element_id)",
        "CREATE INDEX IF NOT EXISTS idx_ranking_books_platform ON ranking_books(platform, rank_type, gender)",
        "CREATE INDEX IF NOT EXISTS idx_snapshots_date_category ON daily_ranking_snapshots(snapshot_date, category_name, rank_delta DESC)",
        "CREATE INDEX IF NOT EXISTS idx_snapshots_book_date ON daily_ranking_snapshots(book_id, snapshot_date)",
        "CREATE INDEX IF NOT EXISTS idx_trends_date_channel ON category_trends(analysis_date, channel, category_name)",
    ]
    for idx_sql in indexes:
        try:
            await db.execute(idx_sql)
        except Exception as _idx_err:
            logger.debug("[数据库自愈] 性能索引跳过或暂缓: %s (%s)", idx_sql, _idx_err)

    # character_relationships 的三个索引不在这里建：那张表由 _init_learning_relations
    # 创建，而它在 init_db_tables 里排在本函数**之后**（1966 vs 2001）。
    # 空库首次启动时这里会抛 no such table → 整个 init_db_tables raise → 应用起不来。
    # 索引跟着自己的表走，见 _init_learning_relations。



async def _init_trending_meme(db) -> None:
    """初始化AI 趋势分析 + 热梗采集"""
    # ========== V10 AI 趋势分析报告持久化表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS trend_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL DEFAULT 'fanqie',
            category TEXT NOT NULL,
            report_content TEXT NOT NULL DEFAULT '',
            analysis_date DATE NOT NULL DEFAULT (date('now')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(platform, category, analysis_date)
        )
    """)
    await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_reports_plat_cat_date ON trend_reports(platform, category, analysis_date)")
    logger.info("[数据库自愈] ✅ trend_reports 表已就绪（V10 AI趋势报告持久化）")

    # ========== 热梗采集表 ==========

    # 热梗主表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS memes (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            heat INTEGER DEFAULT 0,
            source TEXT NOT NULL,
            rank INTEGER DEFAULT 0,
            genre_tags TEXT DEFAULT '[]',
            suitability_score REAL DEFAULT 0.5,
            usage_suggestion TEXT DEFAULT '',
            raw_sources TEXT DEFAULT '[]',
            collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'pending',
            UNIQUE(title, source)
        )
    """)
    logger.info("[数据库自愈] ✅ memes 表已就绪")

    # 热梗使用记录表
    await db.execute("""
        CREATE TABLE IF NOT EXISTS meme_usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meme_id TEXT NOT NULL,
            action TEXT NOT NULL,
            novel_id TEXT DEFAULT '',
            chapter_id TEXT DEFAULT '',
            context TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (meme_id) REFERENCES memes(id) ON DELETE CASCADE
        )
    """)
    logger.info("[数据库自愈] ✅ meme_usage_log 表已就绪")

    # 热梗表索引
    await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_status ON memes(status)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_source ON memes(source)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_collected_at ON memes(collected_at)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_meme_usage_log_meme_id ON meme_usage_log(meme_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_meme_usage_log_action ON meme_usage_log(action)")



async def _init_proseforge_graph(db) -> None:
    """初始化ProseForge + 双轨图谱 + 叙事工程学"""
    # ========== ProseForge 扩展表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_workspace_slots (
            slot_id TEXT PRIMARY KEY,
            novel_id TEXT,
            slug TEXT NOT NULL,
            title TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            active INTEGER DEFAULT 1,
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_chapter_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            version_no INTEGER DEFAULT 1,
            content TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_chapter_briefs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            brief_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_guard_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            guard_name TEXT,
            status TEXT,
            score INTEGER,
            findings_json TEXT,
            metrics_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_agent_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            review_mode TEXT,
            overall_score INTEGER,
            report_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_story_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            contract_type TEXT DEFAULT 'chapter',
            contract_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_story_commits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_no INTEGER,
            commit_json TEXT,
            event_ledger TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_writing_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            rule_text TEXT,
            source TEXT,
            active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    # T-087：本表**未启用**——全仓无 INSERT/UPDATE 写入者（大纲的唯一真相是文件：
    # OutlineManager 的 workspace/<slot>/outlines/*.json）。原先两个 AI 工具都读这张空表，
    # 导致 AI 永远答「没找到大纲」；读者已改走文件。表暂时保留（novel.py 的删作品级联
    # 清理清单里有它，留着无害），删表属于独立迁移动作，不在本任务范围。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_outline_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            version_no INTEGER,
            outline_json TEXT,
            is_current INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_volume_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            volume_no INTEGER,
            plan_json TEXT,
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS pf_chapter_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            volume_no INTEGER,
            chapter_no INTEGER,
            plan_json TEXT,
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)

    # ProseForge 索引
    await db.execute("CREATE INDEX IF NOT EXISTS idx_pf_guard_results_novel ON pf_guard_results(novel_id, chapter_no)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_pf_agent_reviews_novel ON pf_agent_reviews(novel_id, chapter_no)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_pf_story_contracts_novel ON pf_story_contracts(novel_id, chapter_no)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_pf_story_commits_novel ON pf_story_commits(novel_id, chapter_no)")

    # ========== 双轨图谱引擎表 ==========

    # 章节图谱缓存表（用于批量异步Map-Reduce）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS chapter_graphs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_no INTEGER NOT NULL,
            entities_json TEXT DEFAULT '[]',
            relationships_json TEXT DEFAULT '[]',
            status TEXT DEFAULT 'pending',
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE(novel_id, chapter_no),
            FOREIGN KEY (novel_id) REFERENCES novels(id)
        )
    """)
    logger.info("[数据库自愈] ✅ chapter_graphs 表已就绪")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_chapter_graphs_novel ON chapter_graphs(novel_id, status)")

    # ========== 叙事工程学表（Ponytail & Matt Pocock 规范） ==========

    # 叙事术语契约表（统一语言规范）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS narrative_terms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            term_name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'other',
            definition TEXT DEFAULT '',
            rules_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            UNIQUE(novel_id, term_name),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 剧情重构计划表（RFC 报告）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS story_refactor_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            target_chapter_no INTEGER NOT NULL,
            original_event TEXT NOT NULL,
            new_event TEXT NOT NULL,
            affected_chapters_json TEXT DEFAULT '[]',
            conflict_count INTEGER DEFAULT 0,
            repair_steps_json TEXT DEFAULT '[]',
            status TEXT DEFAULT 'pending',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 叙事剪枝记录表（YAGNI 执行日志）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS narrative_pruning_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_no INTEGER NOT NULL,
            pruning_type TEXT NOT NULL,
            original_length INTEGER,
            pruned_length INTEGER,
            reason TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # 章节版本/发布：pf_chapter_versions 与 chapters 的幂等加列（唯一实现在
    # app/services/chapter_versions.ensure_schema，这里只是把它挂进启动自愈链）。
    try:
        from app.services.chapter_versions import ensure_schema as _ensure_version_schema

        await _ensure_version_schema(db)
    except Exception as e:
        logger.warning(f"[版本] 章节版本表幂等迁移失败（不影响启动）: {e}")



async def _init_field_migration(db) -> None:
    """初始化字段自愈迁移"""
    # ====== 字段自愈：为已存在的表补充缺失字段 ======
    migrations = [
        ("foreshadowings", "category", "TEXT DEFAULT 'mainline'"),
        ("foreshadowings", "recovery_level", "TEXT DEFAULT 'B'"),
        ("foreshadowings", "status", "TEXT DEFAULT 'planted'"),
        ("foreshadowings", "description", "TEXT DEFAULT ''"),
        ("foreshadowings", "plant_chapter", "TEXT DEFAULT ''"),
        ("foreshadowings", "resolve_chapter", "TEXT DEFAULT ''"),
        ("foreshadowings", "priority", "INTEGER DEFAULT 0"),
        # V10 作者权重引擎表字段补充
        ("author_profiles", "platform", "TEXT NOT NULL DEFAULT 'fanqie'"),
        ("author_works_cache", "platform", "TEXT NOT NULL DEFAULT 'fanqie'"),
        # 基因积木持久化：novel_analysis_cache 增加 extracted_genes 字段
        ("novel_analysis_cache", "extracted_genes", "TEXT DEFAULT ''"),
        # V10.5 爆款策略引擎：novels 表增加 platform 字段
        ("novels", "platform", "TEXT DEFAULT ''"),
        ("novels", "source_platform", "TEXT DEFAULT ''"),
        ("novels", "source_book_id", "TEXT DEFAULT ''"),
    ]
    for table, column, col_def in migrations:
        try:
            # 检查字段是否已存在
            cursor = await db.execute(f"PRAGMA table_info({table})")
            columns = [row[1] for row in await cursor.fetchall()]
            if column not in columns:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")
                logger.info(f"[数据库自愈] ✅ 为 {table} 表添加缺失字段: {column}")
        except Exception as e:
            logger.warning(f"[数据库自愈] 为 {table} 添加 {column} 字段失败: {e}")



async def _init_triggers_logs(db) -> None:
    """初始化触发器 + Token 日志"""
    # ========== FTS5 同步触发器 ==========
    try:
        await db.execute("""
            CREATE TRIGGER IF NOT EXISTS chapters_ai AFTER INSERT ON chapters BEGIN
                INSERT INTO chapters_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END
        """)
        await db.execute("""
            CREATE TRIGGER IF NOT EXISTS chapters_ad AFTER DELETE ON chapters BEGIN
                INSERT INTO chapters_fts(chapters_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
            END
        """)
        await db.execute("""
            CREATE TRIGGER IF NOT EXISTS chapters_au AFTER UPDATE ON chapters BEGIN
                INSERT INTO chapters_fts(chapters_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
                INSERT INTO chapters_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END
        """)
        logger.info("[数据库自愈] ✅ FTS5 同步触发器已就绪")
    except Exception as e:
        logger.warning(f"[数据库自愈] FTS5 触发器创建失败: {e}")

    # ========== LLM Token 用量日志表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS llm_token_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date_utc TEXT NOT NULL,
            model_name TEXT NOT NULL,
            provider_name TEXT DEFAULT '',
            request_count INTEGER DEFAULT 0,
            input_cached INTEGER DEFAULT 0,
            input_uncached INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(date_utc, model_name)
        )
    """)

    # ========== 云端 API 用量日志（v10.0 双轨制） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS cloud_usage_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            model_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            cost_cny REAL NOT NULL DEFAULT 0.0,
            request_duration_ms INTEGER,
            success INTEGER DEFAULT 1,
            estimated INTEGER NOT NULL DEFAULT 0
        )
    """)
    # estimated 幂等迁移：1 = token 数是字符估算（非上游真实 usage），
    # 成本展示据此标注「估算」，不与真实账混记（残留第 6 项）。
    try:
        _cloud_cur = await db.execute("PRAGMA table_info(cloud_usage_logs)")
        _cloud_cols = {r[1] for r in await _cloud_cur.fetchall()}
        if "estimated" not in _cloud_cols:
            await db.execute(
                "ALTER TABLE cloud_usage_logs ADD COLUMN estimated INTEGER NOT NULL DEFAULT 0"
            )
    except Exception as _cloud_mig_err:
        logger.debug("[数据库自愈] cloud_usage_logs.estimated 迁移跳过: %s", _cloud_mig_err)

    # ========== 本地模型推理日志（v10.0 双轨制） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS local_inference_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            model_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            total_duration_ms INTEGER NOT NULL DEFAULT 0,
            ttft_ms INTEGER,
            tokens_per_second REAL NOT NULL DEFAULT 0.0,
            vram_used_gb REAL
        )
    """)



async def _init_learning_relations(db) -> None:
    """初始化学习 + 关系 + 地图"""
    # ========== AI 自动学习任务主表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS llm_learn_tasks (
            id TEXT PRIMARY KEY,
            novel_title TEXT NOT NULL,
            author TEXT,
            source_url TEXT NOT NULL,
            category TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'male',
            status TEXT NOT NULL DEFAULT 'pending',
            current_chapter_num INTEGER NOT NULL DEFAULT 0,
            total_chapters INTEGER NOT NULL DEFAULT 0,
            model_name TEXT NOT NULL,
            intermediary_state TEXT,
            final_report TEXT,
            dimensions TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ========== AI 自动学习分块日志表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS llm_learn_task_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            processed_range TEXT NOT NULL,
            summary_data TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES llm_learn_tasks(id) ON DELETE CASCADE
        )
    """)

    # ========== 角色关系表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS character_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_character_id INTEGER NOT NULL,
            target_character_id INTEGER NOT NULL,
            relation_type TEXT NOT NULL DEFAULT '',
            affinity_score INTEGER DEFAULT 0,
            description TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE,
            FOREIGN KEY (source_character_id) REFERENCES characters(id) ON DELETE CASCADE,
            FOREIGN KEY (target_character_id) REFERENCES characters(id) ON DELETE CASCADE
        )
    """)

    # 索引跟着表走：这三条原先在 _init_fts_indexes 里，而那个函数在本函数之前被调用，
    # 空库首次启动会 no such table 直接崩掉整个 init_db_tables（开发库因为有历史文件躲过了）
    await db.execute("CREATE INDEX IF NOT EXISTS idx_char_rel_novel ON character_relationships(novel_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_char_rel_source ON character_relationships(source_character_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_char_rel_target ON character_relationships(target_character_id)")

    # ========== 世界观地图节点表（已废弃）==========
    # worldview_nodes 已迁移至 world_settings（见 _init_* 中的迁移块），
    # 严禁在此重建该表，否则每次启动会重新触发迁移告警死循环



async def _init_review_cards(db) -> None:
    """初始化审读报告 + 学习卡片"""
    # ========== 审读报告表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS review_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_id TEXT DEFAULT '',
            review_type TEXT DEFAULT 'full',
            summary TEXT DEFAULT '',
            poisons TEXT DEFAULT '[]',
            logic_holes TEXT DEFAULT '[]',
            style_review TEXT DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    # ========== 学习拆书卡片表 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS learning_book_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT DEFAULT '',
            book_title TEXT NOT NULL,
            author TEXT DEFAULT '',
            chapter_title TEXT DEFAULT '',
            structure_analysis TEXT DEFAULT '',
            character_arcs TEXT DEFAULT '[]',
            writing_techniques TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    await db.execute("CREATE INDEX IF NOT EXISTS idx_review_reports_novel ON review_reports(novel_id, chapter_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_learning_cards_title ON learning_book_cards(book_title)")
    # 存量表迁移：旧表无 novel_id，学习卡按书查询恒空（批1D 修）
    _lc_cols = [r[1] for r in await (await db.execute("PRAGMA table_info(learning_book_cards)")).fetchall()]
    if "novel_id" not in _lc_cols:
        await db.execute("ALTER TABLE learning_book_cards ADD COLUMN novel_id TEXT DEFAULT ''")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_learning_cards_novel ON learning_book_cards(novel_id)")

    # ========== 学习来源库（创作思想与方法学习引擎的原文层）==========
    # 通用设计：容纳任何思想/文学/理论来源（经典著作、文学、叙事学、创作技法…），
    # 「学习内容与作品数据分开」——不挂 novel_id，方法提炼后的能力才进入具体作品。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS learning_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT DEFAULT '',
            category TEXT DEFAULT 'classic',
            source_type TEXT DEFAULT 'paste',
            content TEXT NOT NULL,
            char_count INTEGER DEFAULT 0,
            tags TEXT DEFAULT '[]',
            notes TEXT DEFAULT '',
            deleted_at TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT DEFAULT (datetime('now', 'localtime'))
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_lsources_category ON learning_sources(category, deleted_at)")

    # ========== 方法卡（学习来源的下游：原文 → 可执行的创作方法）==========
    # 字段与 .novel_assistant/skills/method_*.md 的卡片形状同源（提示词/schema/界面三方一致），
    # 每张卡必须能回查到原文：evidence_quote + chunk_index + source_id 三者一起才叫"从哪来"。
    # status 三段：pending（AI 提炼出来，等作者裁决）→ confirmed（可登记为技能）/ rejected。
    # 分析结果一律先落 pending，写入轨迹/技能必须是人工确认之后。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS method_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL DEFAULT 0,
            source_title TEXT DEFAULT '',
            title TEXT NOT NULL,
            origin_theme TEXT DEFAULT '',
            novel_translation TEXT DEFAULT '',
            apply_scope TEXT DEFAULT '',
            check_prompt TEXT DEFAULT '',
            training_question TEXT DEFAULT '',
            creation_action TEXT DEFAULT '',
            evidence_quote TEXT DEFAULT '',
            evidence_verified INTEGER DEFAULT 0,
            chunk_index INTEGER DEFAULT -1,
            chunk_chars INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            fingerprint TEXT DEFAULT '',
            skill_name TEXT DEFAULT '',
            reject_reason TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT DEFAULT (datetime('now', 'localtime')),
            resolved_at TEXT DEFAULT ''
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_mcards_source ON method_cards(source_id, status)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_mcards_fp ON method_cards(fingerprint)")

    # 反哺用的两列：确认 ≠ 被用上。usage_count 只在"真的随一次对话发出去"时 +1，
    # 所以面板能分清「作者认了但从来没人带进模型」的卡。老库幂等补列（同世界观引擎的写法）。
    _mc_cursor = await db.execute("PRAGMA table_info(method_cards)")
    _mc_cols = {row[1] for row in await _mc_cursor.fetchall()}
    for _col, _def in (("usage_count", "INTEGER DEFAULT 0"), ("last_used_at", "TEXT DEFAULT ''")):
        if _col not in _mc_cols:
            await db.execute(f"ALTER TABLE method_cards ADD COLUMN {_col} {_def}")



async def _init_sandbox_tables(db) -> None:
    """初始化演化沙箱表（独立会话隔离，不进入主线对话）"""
    # P3: 沙箱会话表 — 独立 session_id 实现数据物理隔离
    await db.execute("""
        CREATE TABLE IF NOT EXISTS sandbox_sessions (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL,
            closed_at REAL,
            promotion_diff TEXT
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_sandbox_novel ON sandbox_sessions(novel_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_sandbox_status ON sandbox_sessions(status)")

    # P3: 沙箱消息表 — 不进入主线 chat_messages，不触发 autoDream
    await db.execute("""
        CREATE TABLE IF NOT EXISTS sandbox_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tool_calls TEXT DEFAULT '',
            tool_results TEXT DEFAULT '',
            created_at REAL NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sandbox_sessions(id)
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_sandbox_msg_session ON sandbox_messages(session_id)")

    logger.info("[数据库自愈] ✅ 演化沙箱表已就绪（sandbox_sessions, sandbox_messages）")

    await db.commit()


async def _init_downloader_sources(db) -> None:
    """
    初始化书源配置数据库表（Legado 风格书源管理）。
    保持无内置书源，所有书源均由用户自行导入。
    """
    await db.execute("""
        CREATE TABLE IF NOT EXISTS download_book_sources (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            import_url TEXT,
            api_key TEXT DEFAULT '',
            config_json TEXT NOT NULL,
            is_active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_book_sources_active ON download_book_sources(is_active)"
    )
    await db.commit()
    logger.info("[数据库自愈] ✅ 书源配置表已就绪（download_book_sources，无内置书源）")


async def _init_world_engine_tables(db) -> None:
    """
    世界观引擎 schema 升级（V24.0 统一世界观引擎）。
    幂等：通过 ensure_column 检测后再 ALTER，新表用 CREATE IF NOT EXISTS。
    """

    async def ensure_column(table: str, column: str, definition: str) -> None:
        cursor = await db.execute(f"PRAGMA table_info({table})")
        columns = {row[1] for row in await cursor.fetchall()}
        if column not in columns:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            logger.info(f"[世界观引擎] 新增列 {table}.{column}")

    # ========== world_entities 新字段 ==========
    for col, defn in [
        ("canonical_name", "TEXT DEFAULT ''"),
        ("entity_status", "TEXT DEFAULT 'active'"),
        ("provenance", "TEXT DEFAULT 'manual'"),
        ("confidence", "REAL DEFAULT 1.0"),
        ("last_seen_chapter", "INTEGER"),
        ("locked_by_user", "INTEGER DEFAULT 0"),
    ]:
        await ensure_column("world_entities", col, defn)

    # ========== world_relationships 新字段 ==========
    for col, defn in [
        ("predicate", "TEXT DEFAULT 'related_to'"),
        ("polarity", "TEXT DEFAULT 'neutral'"),
        ("valid_from_chapter", "INTEGER"),
        ("valid_to_chapter", "INTEGER"),
        ("confidence", "REAL DEFAULT 1.0"),
        ("provenance", "TEXT DEFAULT 'manual'"),
        ("user_confirmed", "INTEGER DEFAULT 1"),
        ("status", "TEXT DEFAULT 'active'"),
        ("updated_at", "TIMESTAMP"),
    ]:
        await ensure_column("world_relationships", col, defn)

    # ========== world_map_layers 新字段 ==========
    for col, defn in [
        ("background_image_url", "TEXT DEFAULT ''"),
        ("width", "REAL"),
        ("height", "REAL"),
        ("map_style", "TEXT DEFAULT 'grid'"),
    ]:
        await ensure_column("world_map_layers", col, defn)

    # ========== 新表：关系证据 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_relation_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            relationship_id INTEGER NOT NULL,
            chapter_id INTEGER,
            chapter_no INTEGER,
            quote TEXT NOT NULL DEFAULT '',
            paragraph_index INTEGER,
            char_start INTEGER,
            char_end INTEGER,
            extraction_note TEXT DEFAULT '',
            confidence REAL DEFAULT 1.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (relationship_id) REFERENCES world_relationships(id) ON DELETE CASCADE
        )
    """)

    # ========== 新表：实体视图坐标 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_entity_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            view_type TEXT NOT NULL,
            x REAL,
            y REAL,
            z REAL,
            pinned INTEGER DEFAULT 0,
            updated_by TEXT DEFAULT 'layout_engine',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_id, view_type),
            FOREIGN KEY (entity_id) REFERENCES world_entities(id) ON DELETE CASCADE
        )
    """)

    # ========== 新表：AI 候选变更 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_change_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_id INTEGER,
            proposal_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            confidence REAL DEFAULT 0.0,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TIMESTAMP,
            reviewed_by TEXT DEFAULT ''
        )
    """)

    # ========== 新表：提取任务 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS world_extraction_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_id INTEGER,
            content_hash TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'incremental',
            status TEXT NOT NULL DEFAULT 'pending',
            progress REAL DEFAULT 0,
            result_summary_json TEXT DEFAULT '{}',
            error_message TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, chapter_id, content_hash)
        )
    """)

    # ========== 新表：实体预扫描词典（v4.1 #15 EntityPreScanner） ==========
    # 全书级预扫描词典: 预扫描产出候选实体 (name/type/frequency/confidence/aliases/source),
    # 供 SER 提取阶段作为 known_entities 种子, 提升召回率。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS entity_dictionary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'character',
            frequency INTEGER DEFAULT 0,
            confidence REAL DEFAULT 0.0,
            aliases TEXT DEFAULT '[]',
            source TEXT DEFAULT 'pre_scan',
            tier TEXT DEFAULT '',
            last_seen_chapter INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, name)
        )
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_entity_dictionary_novel_type
        ON entity_dictionary(novel_id, entity_type)
    """)

    # ========== P1-2: 实体合并审计日志 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS entity_merge_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_entity_ids TEXT NOT NULL,
            target_entity_id INTEGER NOT NULL,
            target_entity_name TEXT NOT NULL,
            merged_aliases TEXT DEFAULT '[]',
            reason TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_entity_merge_log_novel
        ON entity_merge_log(novel_id)
    """)

    # ========== 性能索引 ==========
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_entities_novel_name
        ON world_entities(novel_id, canonical_name)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_relationships_novel_status
        ON world_relationships(novel_id, status)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_relationships_endpoints
        ON world_relationships(novel_id, source_id, target_id, predicate)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_evidence_relation
        ON world_relation_evidence(relationship_id)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_proposals_novel_status
        ON world_change_proposals(novel_id, status)
    """)
    await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_world_extraction_jobs_novel
        ON world_extraction_jobs(novel_id, status)
    """)

    logger.info("[数据库自愈] ✅ 世界观引擎表已就绪（V24.0 统一数据模型）")


async def _init_inspiration_box_tables(db) -> None:
    """
    灵感暂存箱（文本级长期创作记忆）表结构。

    四层模型（与「灵感暂存箱冻结工程方案」一致）：
    1. inspiration_objects   — 灵感对象（主体，AI 理解 JSON 独立列，永不混入证据）
    2. inspiration_evidence  — 原始证据（附件，可多个；AI 不可改写，content_hash 防篡改）
    3. inspiration_transformations — 魔改版本（派生物，永不覆盖原灵感）
    4. inspiration_feedback  — 行为反馈（view/ignore/not_relevant/suppress/use...，记录发生时的创作上下文）

    另有 inspiration_fts 全文索引（doc_key 用于定位删除，trigram 分词适配中文）。
    """
    # ========== 灵感对象 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS inspiration_objects (
            id TEXT PRIMARY KEY,
            owner_id TEXT DEFAULT 'local',
            title TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'manual',
            user_note TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            ai_interpretation TEXT DEFAULT '',
            feedback_weight REAL DEFAULT 1.0,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            last_retrieved_at TEXT
        )
    """)

    # 统一灵感资产层迁移（V22.22）：usage（用途：incubate/fusion/outline/material）+ source_work（关联作品，幂等）
    for col, defn in [
        ("usage", "TEXT DEFAULT ''"),
        ("source_work", "TEXT DEFAULT ''"),
    ]:
        cursor = await db.execute("PRAGMA table_info(inspiration_objects)")
        columns = {row[1] for row in await cursor.fetchall()}
        if col not in columns:
            await db.execute(f"ALTER TABLE inspiration_objects ADD COLUMN {col} {defn}")
            logger.info(f"[数据库自愈] 新增列 inspiration_objects.{col}")

    # 对标分析资产迁移（V22.23）：benchmark_analysis = 15 字段市场对标分析 JSON（''=未分析）
    cursor = await db.execute("PRAGMA table_info(inspiration_objects)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "benchmark_analysis" not in columns:
        await db.execute("ALTER TABLE inspiration_objects ADD COLUMN benchmark_analysis TEXT DEFAULT ''")
        logger.info("[数据库自愈] 新增列 inspiration_objects.benchmark_analysis")
    # ========== 原始证据（一个灵感多个证据） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS inspiration_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inspiration_id TEXT NOT NULL,
            source_work_id TEXT DEFAULT '',
            chapter_id TEXT DEFAULT '',
            start_offset INTEGER DEFAULT 0,
            end_offset INTEGER DEFAULT 0,
            raw_text TEXT NOT NULL DEFAULT '',
            context_before TEXT DEFAULT '',
            context_after TEXT DEFAULT '',
            content_hash TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (inspiration_id) REFERENCES inspiration_objects(id) ON DELETE CASCADE
        )
    """)
    # ========== 魔改版本（独立变体，不覆盖原灵感） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS inspiration_transformations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inspiration_id TEXT NOT NULL,
            target_work_id TEXT DEFAULT '',
            target_node_id TEXT DEFAULT '',
            source_version INTEGER DEFAULT 1,
            transformed_content TEXT DEFAULT '',
            status TEXT DEFAULT 'draft',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (inspiration_id) REFERENCES inspiration_objects(id) ON DELETE CASCADE
        )
    """)
    # ========== 行为反馈（含发生时的创作上下文） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS inspiration_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inspiration_id TEXT NOT NULL,
            action TEXT NOT NULL,
            context TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (inspiration_id) REFERENCES inspiration_objects(id) ON DELETE CASCADE
        )
    """)
    # ========== 灵感全文索引（trigram 适配中文；doc_key 用于增量删除） ==========
    try:
        await db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS inspiration_fts USING fts5(
                doc_key UNINDEXED, object_id UNINDEXED, text,
                tokenize='trigram'
            )
        """)
    except Exception as e:
        logger.warning(f"[数据库自愈] inspiration_fts 创建失败（可能不支持 FTS5）: {e}")

    # ========== 性能索引 ==========
    await db.execute("CREATE INDEX IF NOT EXISTS idx_insp_evidence_obj ON inspiration_evidence(inspiration_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_insp_trans_obj ON inspiration_transformations(inspiration_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_insp_feedback_obj ON inspiration_feedback(inspiration_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_insp_objects_status ON inspiration_objects(status)")

    logger.info("[数据库自愈] ✅ 灵感暂存箱四层表已就绪（对象/证据/魔改/反馈 + FTS）")


async def _init_fusion_tables(db) -> None:
    """
    融合工作台 V2（Fusion Workspace）表结构。

    四层领域模型（V22.24，与「统一灵感资产层」对应）：
    1. fusion_sessions   — 融合会话（作者正在组合什么，自动保存 + 状态恢复）
    2. fusion_assets     — 可加工创作资产（InspirationObject 可拆出的资产片段，可引用快照）
    3. fusion_blueprints — 融合方案（作者最后形成的原创方案，版本化，含来源血缘 + 原创检查）
    4. fusion_versions   — 版本快照（每次重大融合生成固化，支持查看/比较/恢复/复制）
    """
    # ========== 融合会话 ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS fusion_sessions (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            current_draft TEXT DEFAULT '',
            current_version TEXT DEFAULT '',
            current_blueprint_id TEXT DEFAULT '',
            skill_id TEXT DEFAULT '',
            skill_title TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            saved_at TEXT DEFAULT (datetime('now'))
        )
    """)

    # ========== 融合资产（会话内资产片段） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS fusion_assets (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL DEFAULT '',
            source_inspiration_id TEXT DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'manual',
            source_work_id TEXT DEFAULT '',
            source_work_title TEXT DEFAULT '',
            asset_type TEXT NOT NULL DEFAULT 'other',
            title TEXT NOT NULL DEFAULT '',
            content TEXT DEFAULT '',
            source_excerpt TEXT DEFAULT '',
            source_ref TEXT DEFAULT '',
            benchmark_field TEXT DEFAULT '',
            selected INTEGER NOT NULL DEFAULT 1,
            modified_content TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_fusion_assets_session ON fusion_assets(session_id)")

    # ========== 融合方案（版本化 Blueprint） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS fusion_blueprints (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL DEFAULT '',
            version TEXT NOT NULL DEFAULT 'V1',
            status TEXT NOT NULL DEFAULT 'draft',
            positioning TEXT DEFAULT '',
            target_reader TEXT DEFAULT '',
            selling_points TEXT DEFAULT '',
            story_core TEXT DEFAULT '',
            worldview TEXT DEFAULT '',
            characters TEXT DEFAULT '',
            main_conflict TEXT DEFAULT '',
            plot_framework TEXT DEFAULT '',
            opening_hook TEXT DEFAULT '',
            pleasure_mechanism TEXT DEFAULT '',
            rhythm TEXT DEFAULT '',
            commercial_strategy TEXT DEFAULT '',
            writing_rules TEXT DEFAULT '',
            source_assets TEXT DEFAULT '[]',
            traceability TEXT DEFAULT '{}',
            originality_report TEXT DEFAULT '{}',
            legacy_seed_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_fusion_bp_session ON fusion_blueprints(session_id)")

    # ========== 版本快照（查看/比较/恢复/复制为新版本） ==========
    await db.execute("""
        CREATE TABLE IF NOT EXISTS fusion_versions (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL DEFAULT '',
            version TEXT NOT NULL DEFAULT 'V1',
            blueprint_id TEXT DEFAULT '',
            assets_snapshot TEXT DEFAULT '[]',
            blueprint_snapshot TEXT DEFAULT '{}',
            recipe TEXT DEFAULT '{}',
            originality_report TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_fusion_versions_session ON fusion_versions(session_id, version)")

    logger.info("[数据库自愈] ✅ 融合工作台 V2 表已就绪（fusion_sessions/assets/blueprints/versions）")


async def _init_cover_records_table(db) -> None:
    """封面创作记录表（V2 新增 concept_id/type/title/creation_mode 字段）"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS cover_records (
            id TEXT PRIMARY KEY,
            novel_id TEXT DEFAULT '',
            engine TEXT NOT NULL DEFAULT 'text2img',
            image_url TEXT NOT NULL,
            prompt TEXT NOT NULL DEFAULT '',
            negative_prompt TEXT DEFAULT '',
            model_id TEXT DEFAULT '',
            model_name TEXT DEFAULT '',
            quality TEXT DEFAULT 'standard',
            width INTEGER DEFAULT 768,
            height INTEGER DEFAULT 1024,
            ratio TEXT DEFAULT '3:4',
            created_at INTEGER NOT NULL,
            concept_id TEXT DEFAULT '',
            concept_type TEXT DEFAULT '',
            concept_title TEXT DEFAULT '',
            creation_mode TEXT DEFAULT '',
            seed INTEGER,
            style_preset TEXT DEFAULT '',
            title_text TEXT DEFAULT '',
            author_text TEXT DEFAULT '',
            label_text TEXT DEFAULT ''
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_cover_records_novel ON cover_records(novel_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_cover_records_created ON cover_records(created_at DESC)")

    # V2 增量迁移：为已有表添加新字段（如果不存在则静默跳过）
    for col, col_def in [
        ("concept_id", "TEXT DEFAULT ''"),
        ("concept_type", "TEXT DEFAULT ''"),
        ("concept_title", "TEXT DEFAULT ''"),
        ("creation_mode", "TEXT DEFAULT ''"),
        ("seed", "INTEGER"),
        ("style_preset", "TEXT DEFAULT ''"),
        ("title_text", "TEXT DEFAULT ''"),
        ("author_text", "TEXT DEFAULT ''"),
        ("label_text", "TEXT DEFAULT ''"),
    ]:
        try:
            await db.execute(f"ALTER TABLE cover_records ADD COLUMN {col} {col_def}")
        except Exception as exc:
            logger.debug("[数据库自愈] cover_records.%s 列已存在，跳过: %s", col, exc)  # 列已存在

    logger.info("[数据库自愈] ✅ 封面创作记录表已就绪（cover_records + V2 字段）")


async def _init_drama_tables(db) -> None:
    """漫剧工坊主干表（批 1：项目/权利/故事图谱/改编圣经/分集方案/集/剧本/镜头）

    设计依据：docs/product-analysis/AI漫剧_业务对象与数据库设计_v1.md §3
    资产/引用/连续性锁/生成台账/媒体/时间线/渲染/质检/成本 10 张表按批 3-5 增量补建。
    """
    # D1. drama_projects —— 一部漫剧项目（三种输入源统一落点）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_projects (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL DEFAULT '',
            text_store TEXT NOT NULL DEFAULT 'app',
            source_type TEXT NOT NULL DEFAULT 'novel',
            source_ref TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            author TEXT NOT NULL DEFAULT '',
            word_count INTEGER NOT NULL DEFAULT 0,
            aspect_ratio TEXT NOT NULL DEFAULT '9:16',
            target_episode_seconds INTEGER NOT NULL DEFAULT 120,
            target_total_seconds INTEGER NOT NULL DEFAULT 7200,
            style_asset_id TEXT NOT NULL DEFAULT '',
            style_candidates TEXT NOT NULL DEFAULT '[]',
            rights_status TEXT NOT NULL DEFAULT 'unknown',
            budget_cents INTEGER NOT NULL DEFAULT 0,
            spent_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL DEFAULT 0
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_projects_novel ON drama_projects(novel_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_projects_status ON drama_projects(status)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_projects_created ON drama_projects(created_at DESC)")

    # D2. drama_rights —— 权利记录（1 项目 : N 记录；仅作提示，不拦生产）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_rights (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            rights_holder TEXT NOT NULL DEFAULT '',
            authorization_type TEXT NOT NULL DEFAULT '',
            evidence_path TEXT NOT NULL DEFAULT '',
            scope TEXT NOT NULL DEFAULT '',
            territory TEXT NOT NULL DEFAULT 'CN',
            media_type TEXT NOT NULL DEFAULT 'comic_drama',
            start_at INTEGER NOT NULL DEFAULT 0,
            end_at INTEGER NOT NULL DEFAULT 0,
            verification_status TEXT NOT NULL DEFAULT 'unverified',
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_rights_project ON drama_rights(project_id)")

    # D3. drama_story_graph —— 小说结构解析产物（版本化快照，结论可回查原文）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_story_graph (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            payload TEXT NOT NULL DEFAULT '{}',
            visualizable TEXT NOT NULL DEFAULT '{}',
            source_refs TEXT NOT NULL DEFAULT '[]',
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_story_graph_project ON drama_story_graph(project_id, version DESC)")

    # D4. drama_adaptation_bibles —— 改编圣经（记「改了什么」与「禁止改什么」）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_adaptation_bibles (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            narrative_style TEXT NOT NULL DEFAULT '',
            narration_policy TEXT NOT NULL DEFAULT 'convert_to_action',
            dialogue_policy TEXT NOT NULL DEFAULT 'tighten',
            hook_policy TEXT NOT NULL DEFAULT 'front_load',
            pacing_policy TEXT NOT NULL DEFAULT 'change_every_15s',
            character_rules TEXT NOT NULL DEFAULT '{}',
            world_rules TEXT NOT NULL DEFAULT '{}',
            adaptation_changes TEXT NOT NULL DEFAULT '[]',
            forbidden_changes TEXT NOT NULL DEFAULT '[]',
            source_graph_version INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_bibles_project ON drama_adaptation_bibles(project_id, version DESC)")

    # D5. drama_episode_plans —— 分集候选方案（A/B/C 并存，人选定，不做黑盒定案）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_episode_plans (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            candidate_label TEXT NOT NULL,
            episode_seconds INTEGER NOT NULL,
            episode_count INTEGER NOT NULL,
            runtime_estimate_seconds INTEGER NOT NULL DEFAULT 0,
            metrics TEXT NOT NULL DEFAULT '{}',
            cut_points TEXT NOT NULL DEFAULT '[]',
            chosen INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_plans_project ON drama_episode_plans(project_id)")
    await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uniq_drama_plan_candidate ON drama_episode_plans(project_id, candidate_label)")

    # D6. drama_episodes —— 集（时长支持「全局默认 + 每项覆写」）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_episodes (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            source_chapter_refs TEXT NOT NULL DEFAULT '[]',
            duration_seconds INTEGER NOT NULL DEFAULT 0,
            duration_override INTEGER NOT NULL DEFAULT 0,
            opening_hook TEXT NOT NULL DEFAULT '',
            escalation TEXT NOT NULL DEFAULT '',
            payoff TEXT NOT NULL DEFAULT '',
            cliffhanger TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL DEFAULT 0
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_episodes_project ON drama_episodes(project_id, seq)")
    await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uniq_drama_episode_seq ON drama_episodes(project_id, seq)")

    # D7. drama_scripts —— 集剧本（版本化，含 TTS 语速预估，渲染时长反推依赖它）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_scripts (
            id TEXT PRIMARY KEY,
            episode_id TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            cold_open TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            dialogue_count INTEGER NOT NULL DEFAULT 0,
            narration_count INTEGER NOT NULL DEFAULT 0,
            est_speech_seconds INTEGER NOT NULL DEFAULT 0,
            source_bible_version INTEGER NOT NULL DEFAULT 0,
            basis TEXT NOT NULL DEFAULT '{}',
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_scripts_episode ON drama_scripts(episode_id, version DESC)")

    # D7b. drama_script_lines —— 逐行台词/旁白/动作（自动配音与自动剪辑唯一可消费的形态）
    # drama_scripts.body 是给人读的剧本串，不能拿它正则回捞去派 TTS 任务：
    # 说话人、情绪、每句时长都必须是一等字段，且 shots.dialogue_ids/narration_ids 要有可指之物。
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_script_lines (
            id TEXT PRIMARY KEY,
            script_id TEXT NOT NULL,
            episode_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            scene_seq INTEGER NOT NULL DEFAULT 1,
            kind TEXT NOT NULL DEFAULT 'action',
            speaker TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL DEFAULT '',
            emotion TEXT NOT NULL DEFAULT '',
            est_speech_seconds REAL NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_script_lines_script ON drama_script_lines(script_id, seq)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_script_lines_episode ON drama_script_lines(episode_id, seq)")

    # 血缘列是后加的：drama_* 表已在跑起来的 app.db 里存在，CREATE TABLE IF NOT EXISTS 不会补列，
    # 沿用本仓库 PRAGMA + ALTER 的自愈写法。
    for _tbl, _col, _def in [
        ("drama_projects", "text_store", "TEXT NOT NULL DEFAULT 'app'"),
        ("drama_adaptation_bibles", "source_graph_version", "INTEGER NOT NULL DEFAULT 0"),
        ("drama_scripts", "source_bible_version", "INTEGER NOT NULL DEFAULT 0"),
        ("drama_scripts", "basis", "TEXT NOT NULL DEFAULT '{}'"),
    ]:
        try:
            _cur = await db.execute(f"PRAGMA table_info({_tbl})")
            _cols = [row[1] for row in await _cur.fetchall()]
            if _col not in _cols:
                await db.execute(f"ALTER TABLE {_tbl} ADD COLUMN {_col} {_def}")
                logger.info("[数据库自愈] ✅ 为 %s 表添加缺失字段: %s", _tbl, _col)
        except Exception as exc:  # noqa: BLE001 - 自愈失败不阻断启动，与其它迁移同款
            logger.warning("[数据库自愈] 为 %s 添加 %s 字段失败: %s", _tbl, _col, exc)

    # D8. drama_shots —— 镜头（整条链的一等公民；六态流转，不许只有「生成中」）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS drama_shots (
            id TEXT PRIMARY KEY,
            episode_id TEXT NOT NULL,
            scene_id TEXT NOT NULL DEFAULT '',
            seq INTEGER NOT NULL,
            beats TEXT NOT NULL DEFAULT '[]',
            coverage_of TEXT NOT NULL DEFAULT '',
            duration_seconds REAL NOT NULL DEFAULT 3.0,
            size TEXT NOT NULL DEFAULT 'medium',
            camera TEXT NOT NULL DEFAULT 'static',
            camera_angle TEXT NOT NULL DEFAULT 'eye_level',
            movement_reason TEXT NOT NULL DEFAULT '',
            start_state TEXT NOT NULL DEFAULT '',
            end_state TEXT NOT NULL DEFAULT '',
            frame TEXT NOT NULL DEFAULT '{}',
            characters TEXT NOT NULL DEFAULT '[]',
            props TEXT NOT NULL DEFAULT '[]',
            dialogue_ids TEXT NOT NULL DEFAULT '[]',
            narration_ids TEXT NOT NULL DEFAULT '[]',
            sfx_ids TEXT NOT NULL DEFAULT '[]',
            bgm_state TEXT NOT NULL DEFAULT '',
            transition_in TEXT NOT NULL DEFAULT 'cut',
            transition_out TEXT NOT NULL DEFAULT 'cut',
            style_asset_id TEXT NOT NULL DEFAULT '',
            keyframe_prompt TEXT NOT NULL DEFAULT '',
            video_prompt TEXT NOT NULL DEFAULT '',
            negative_prompt TEXT NOT NULL DEFAULT '',
            feasibility TEXT NOT NULL DEFAULT 'medium',
            source_refs TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            best_image_media_id TEXT NOT NULL DEFAULT '',
            video_media_id TEXT NOT NULL DEFAULT '',
            voice_media_id TEXT NOT NULL DEFAULT '',
            qa_status TEXT NOT NULL DEFAULT 'unchecked',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL DEFAULT 0
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_shots_episode ON drama_shots(episode_id, seq)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_shots_status ON drama_shots(status)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_drama_shots_scene ON drama_shots(scene_id)")

    logger.info("[数据库自愈] ✅ 漫剧工坊主干表已就绪（drama_projects/rights/story_graph/adaptation_bibles/"
                "episode_plans/episodes/scripts/script_lines/shots）")


async def _init_generation_card_tables(db) -> None:
    """
    创作一致性闭环表（Generation Base Freeze / Context Manifest / State Transition / Atomic Commit）

    对应规格：§三 Revision Layer / §四 Editor Version Chain / §六 Freshness /
              §二十八 Generation Card System / §四十四 生成不得直接修改正式状态 /
              §四十八 Optimistic Commit / §四十九 Atomic Commit / §五十三 Context Manifest
    """
    # G1. generation_tasks — 每次抽卡任务的冻结基线（immutable）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS generation_tasks (
            task_id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            chapter_number INTEGER NOT NULL DEFAULT 0,
            base_content_hash TEXT NOT NULL DEFAULT '',
            base_character_snapshot TEXT NOT NULL DEFAULT '[]',
            base_world_snapshot TEXT NOT NULL DEFAULT '[]',
            base_event_seq INTEGER NOT NULL DEFAULT 0,
            card_count INTEGER NOT NULL DEFAULT 3,
            model TEXT NOT NULL DEFAULT '',
            temperature REAL NOT NULL DEFAULT 0.85,
            instruction TEXT DEFAULT '',
            status TEXT DEFAULT 'RUNNING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY(novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_gen_tasks_novel ON generation_tasks(novel_id, chapter_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_gen_tasks_status ON generation_tasks(status)")

    # G2. generation_cards — 每张卡完整内容（immutable，历史永久保留）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS generation_cards (
            card_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            card_letter TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '',
            word_count INTEGER NOT NULL DEFAULT 0,
            continuity_status TEXT NOT NULL DEFAULT 'PASS',
            continuity_issues TEXT DEFAULT '[]',
            risk_level TEXT NOT NULL DEFAULT 'LOW_RISK',
            preview TEXT DEFAULT '',
            status TEXT DEFAULT 'GENERATING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            selected_at TIMESTAMP,
            committed_at TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES generation_tasks(task_id) ON DELETE CASCADE
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_gen_cards_task ON generation_cards(task_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_gen_cards_status ON generation_cards(status)")

    # G3. context_manifests — 每次生成的完整上下文审计（immutable）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS context_manifests (
            manifest_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL UNIQUE,
            revision_set TEXT NOT NULL DEFAULT '{}',
            dependency_snapshot TEXT NOT NULL DEFAULT '{}',
            context_items TEXT NOT NULL DEFAULT '[]',
            retrieval_policy TEXT NOT NULL DEFAULT '{}',
            ranking_policy TEXT NOT NULL DEFAULT '{}',
            conflict_result TEXT DEFAULT 'null',
            freshness_state TEXT NOT NULL DEFAULT 'FRESH',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES generation_tasks(task_id) ON DELETE CASCADE
        )
    """)

    # G4. state_transitions — AI 生成内容的结构化状态变更（PROPOSED → CONFIRMED）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS state_transitions (
            transition_id TEXT PRIMARY KEY,
            card_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            from_state TEXT NOT NULL DEFAULT '',
            to_state TEXT NOT NULL DEFAULT '',
            trigger_event TEXT DEFAULT '',
            evidence_span TEXT DEFAULT '',
            story_time TEXT DEFAULT '',
            validity TEXT DEFAULT 'PROPOSED',
            confidence REAL DEFAULT 0.5,
            risk_level TEXT DEFAULT 'LOW_RISK',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(card_id) REFERENCES generation_cards(card_id) ON DELETE CASCADE
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_transitions_card ON state_transitions(card_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_transitions_type ON state_transitions(entity_type, entity_name)")

    # G5. commit_records — 原子提交记录（正文 + 状态变更一起落库）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS commit_records (
            commit_id TEXT PRIMARY KEY,
            card_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            base_revision_set TEXT NOT NULL DEFAULT '{}',
            dependency_snapshot TEXT NOT NULL DEFAULT '{}',
            change_event_seq INTEGER NOT NULL DEFAULT 0,
            body_revision_id TEXT NOT NULL DEFAULT '',
            character_transitions TEXT DEFAULT '[]',
            world_transitions TEXT DEFAULT '[]',
            event_state TEXT DEFAULT '{}',
            commit_status TEXT NOT NULL DEFAULT 'PENDING',
            conflict_set TEXT DEFAULT '[]',
            committed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(card_id) REFERENCES generation_cards(card_id) ON DELETE CASCADE,
            FOREIGN KEY(task_id) REFERENCES generation_tasks(task_id) ON DELETE CASCADE
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_commits_task ON commit_records(task_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_commits_status ON commit_records(commit_status)")

    # G6. draft_overlays — LIVE_EDITOR overlay 快照（不覆盖 canon，仅供 AI Context 使用）
    await db.execute("""
        CREATE TABLE IF NOT EXISTS draft_overlays (
            overlay_id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            editor_snapshot TEXT NOT NULL DEFAULT '{}',
            based_on_revision TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            FOREIGN KEY(novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_draft_overlay_chapter ON draft_overlays(chapter_id, created_at DESC)")

    logger.info("[数据库自愈] ✅ 创作一致性闭环表已就绪（generation_tasks, generation_cards, context_manifests, state_transitions, commit_records, draft_overlays）")


async def init_core_db_tables() -> None:
    """
    极速核心表自愈初始化（novels, chapters, characters, settings, chat）
    仅初始化主页与基础创作必需表，耗时 < 0.02s，消除冷启动阻塞
    """
    db_path = settings.data_path / "app.db"
    settings.data_path.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(db_path), timeout=30.0) as db:
        try:
            await _init_pragmas(db)
            await _init_core_tables(db)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS llm_token_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date_utc TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    provider_name TEXT DEFAULT '',
                    request_count INTEGER DEFAULT 0,
                    input_cached INTEGER DEFAULT 0,
                    input_uncached INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(date_utc, model_name)
                )
            """)
            try:
                _tok_cur = await db.execute("PRAGMA table_info(llm_token_logs)")
                _tok_cols = {r[1] for r in await _tok_cur.fetchall()}
                if "provider_name" not in _tok_cols:
                    await db.execute("ALTER TABLE llm_token_logs ADD COLUMN provider_name TEXT DEFAULT ''")
            except Exception as _tok_mig_err:
                logger.debug("[数据库自愈] llm_token_logs.provider_name 迁移跳过: %s", _tok_mig_err)
            await _init_inspiration_box_tables(db)
            await db.commit()
        except Exception as e:
            logger.error(f"[数据库自愈] 核心表初始化失败: {e}")
            raise
    logger.info("[数据库自愈] ✅ 核心数据表极速初始化就绪 (<0.02s)")

async def init_secondary_db_tables() -> None:
    """
    深度领域表与索引后台流式自愈初始化，不阻塞应用主端口就绪
    """
    db_path = settings.data_path / "app.db"
    logger.info(f"[数据库自愈] 后台流式检查并初始化深度数据库表: {db_path}")
    async with aiosqlite.connect(str(db_path), timeout=30.0) as db:

        # AI 扫榜与排行榜核心表
        try:
            await _init_ranking_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] ranking_tables 初始化失败: {e}")
            raise

        # 创作中心表（outlines, world, foreshadowings, timeline, items 等）
        try:
            await _init_creative_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] creative_tables 初始化失败: {e}")
            raise

        # V10.6/V10.7 扩展 + 数据迁移
        try:
            await _init_v10_extension(db)
        except Exception as e:
            logger.error(f"[数据库自愈] v10_extension 初始化失败: {e}")
            raise

        # 字段自愈迁移（必须先于索引创建，确保新索引依赖的列已存在）
        try:
            await _init_field_migration(db)
        except Exception as e:
            logger.error(f"[数据库自愈] field_migration 初始化失败: {e}")
            raise

        # FTS5 全文搜索 + 性能索引
        try:
            await _init_fts_indexes(db)
        except Exception as e:
            logger.error(f"[数据库自愈] fts_indexes 初始化失败: {e}")
            raise

        # AI 趋势分析 + 热梗采集
        try:
            await _init_trending_meme(db)
        except Exception as e:
            logger.error(f"[数据库自愈] trending_meme 初始化失败: {e}")
            raise

        # ProseForge + 双轨图谱 + 叙事工程学
        try:
            await _init_proseforge_graph(db)
        except Exception as e:
            logger.error(f"[数据库自愈] proseforge_graph 初始化失败: {e}")
            raise

        # 触发器 + Token 日志
        try:
            await _init_triggers_logs(db)
        except Exception as e:
            logger.error(f"[数据库自愈] triggers_logs 初始化失败: {e}")
            raise

        # 学习 + 关系 + 地图
        try:
            await _init_learning_relations(db)
        except Exception as e:
            logger.error(f"[数据库自愈] learning_relations 初始化失败: {e}")
            raise

        # 审读报告 + 学习卡片
        try:
            await _init_review_cards(db)
        except Exception as e:
            logger.error(f"[数据库自愈] review_cards 初始化失败: {e}")
            raise

        # 演化沙箱表
        try:
            await _init_sandbox_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] sandbox_tables 初始化失败: {e}")
            raise

        # 书源配置表（Legado 风格书源管理）
        try:
            await _init_downloader_sources(db)
        except Exception as e:
            logger.error(f"[数据库自愈] downloader_sources 初始化失败: {e}")
            raise

        # 世界观引擎表（统一实体/关系/证据/位置/候选变更）
        try:
            await _init_world_engine_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] world_engine_tables 初始化失败: {e}")
            raise

        # 灵感暂存箱四层表（对象/证据/魔改/反馈 + FTS）
        try:
            await _init_inspiration_box_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] inspiration_box_tables 初始化失败: {e}")
            raise

        # 融合工作台 V2 表（会话/资产/方案/版本）
        try:
            await _init_fusion_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] fusion_tables 初始化失败: {e}")
            raise

        # 封面创作记录表
        try:
            await _init_cover_records_table(db)
        except Exception as e:
            logger.error(f"[数据库自愈] cover_records 初始化失败: {e}")
            raise

        # 创作一致性闭环表（Generation Base Freeze / Context Manifest / State Transition / Atomic Commit）
        try:
            await _init_generation_card_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] generation_card_tables 初始化失败: {e}")
            raise

        # 漫剧工坊主干表（项目/权利/故事图谱/改编圣经/分集方案/集/剧本/镜头）
        try:
            await _init_drama_tables(db)
        except Exception as e:
            logger.error(f"[数据库自愈] drama_tables 初始化失败: {e}")
            raise

        await db.commit()

    # 执行完整的 schema 迁移（包含废弃表数据迁移）
    await run_schema_migrations()
    # FTS5 索引校验/重建后台化：508MB 库上的计数校验实测约 8.4s，
    # 同步 await 会把启动阻塞到首个 health 200 之后才完成，改为后台任务。
    _schedule_fts5_verify()

    logger.info("[数据库自愈] ✅ 所有数据库表初始化完成！")

async def init_db_tables() -> None:
    """
    完整自愈初始化函数：依次执行核心表与深度领域表初始化（兼容全量调用）
    """
    await init_core_db_tables()
    await init_secondary_db_tables()


async def init_db() -> None:
    """兼容旧代码的别名函数"""
    await init_db_tables()


async def run_schema_migrations() -> None:
    """
    执行幂等的数据库 schema 迁移。

    包含：
    1. 为新表结构添加缺失字段
    2. 将废弃表（causality_chains, truth_files, emotion_curves）的数据迁移到新表结构
    3. 删除已迁移完成的废弃表
    """
    db_path = settings.data_path / "app.db"

    logger.info("[Schema 迁移] 开始执行数据库 schema 迁移...")

    async with aiosqlite.connect(str(db_path), timeout=30.0) as db:
        await db.execute("PRAGMA busy_timeout=30000;")
        # 辅助函数：获取表的字段列表
        async def get_columns(table_name: str) -> list[str]:
            cursor = await db.execute(f"PRAGMA table_info({table_name})")
            rows = await cursor.fetchall()
            return [row[1] for row in rows]

        # ========== 1. 为新表添加缺失字段（幂等） ==========

        # timeline_events 表
        timeline_cols = await get_columns("timeline_events")
        for col, col_def in [
            ("caused_by", "TEXT DEFAULT ''"),
            ("emotion_intensity", "INTEGER DEFAULT 5"),
            ("emotion_type", "TEXT DEFAULT ''"),
            ("importance", "TEXT DEFAULT 'normal'"),
        ]:
            if col not in timeline_cols:
                try:
                    await db.execute(f"ALTER TABLE timeline_events ADD COLUMN {col} {col_def}")
                    logger.info(f"[Schema 迁移] ✅ timeline_events 表添加字段: {col}")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] timeline_events 添加 {col} 失败: {e}")

        # world_timeline_events 表：关键转折标记（时间线横轴手动标/取消）
        wte_cols = await get_columns("world_timeline_events")
        if wte_cols and "is_turning_point" not in wte_cols:
            try:
                await db.execute(
                    "ALTER TABLE world_timeline_events ADD COLUMN is_turning_point BOOLEAN DEFAULT 0"
                )
                logger.info("[Schema 迁移] ✅ world_timeline_events 表添加字段: is_turning_point")
            except Exception as e:
                logger.warning(f"[Schema 迁移] world_timeline_events 添加 is_turning_point 失败: {e}")

        # review_reports 表：添加 reviewed_content 列（增量审计快照）
        review_cols = await get_columns("review_reports")
        if "reviewed_content" not in review_cols:
            try:
                await db.execute("ALTER TABLE review_reports ADD COLUMN reviewed_content TEXT DEFAULT ''")
                logger.info("[Schema 迁移] ✅ review_reports 表添加字段: reviewed_content")
            except Exception as e:
                logger.warning(f"[Schema 迁移] review_reports 添加 reviewed_content 失败: {e}")

        # foreshadowings 表
        foreshadow_cols = await get_columns("foreshadowings")
        for col, col_def in [
            ("is_truth_file", "INTEGER DEFAULT 0"),
            ("importance", "TEXT DEFAULT 'normal'"),
            ("is_revealed", "INTEGER DEFAULT 0"),
            ("reveal_chapter", "TEXT DEFAULT ''"),
        ]:
            if col not in foreshadow_cols:
                try:
                    await db.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {col_def}")
                    logger.info(f"[Schema 迁移] ✅ foreshadowings 表添加字段: {col}")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] foreshadowings 添加 {col} 失败: {e}")

        # characters 表
        character_cols = await get_columns("characters")
        for col, col_def in [
            ("cognitive_state", "TEXT DEFAULT ''"),
            ("stress_state", "TEXT DEFAULT ''"),
            ("avatar", "TEXT DEFAULT ''"),
            ("faction", "TEXT DEFAULT ''"),
            ("identity", "TEXT DEFAULT ''"),
            ("importance", "TEXT DEFAULT 'supporting'"),
            ("avatar_url", "TEXT DEFAULT ''"),
        ]:
            if col not in character_cols:
                try:
                    await db.execute(f"ALTER TABLE characters ADD COLUMN {col} {col_def}")
                    logger.info(f"[Schema 迁移] ✅ characters 表添加字段: {col}")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] characters 添加 {col} 失败: {e}")

        # M2 修复迁移：为关键表添加 status/deleted_at 列（软删除生命周期）
        for table in ["characters", "world_settings", "foreshadowings", "timeline_events", "memos", "outlines"]:
            cols = await get_columns(table)
            if "status" not in cols:
                try:
                    await db.execute(f"ALTER TABLE {table} ADD COLUMN status TEXT DEFAULT 'active'")
                    logger.info(f"[Schema 迁移] ✅ {table} 表添加字段: status")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] {table} 添加 status 失败: {e}")
            if "deleted_at" not in cols:
                try:
                    await db.execute(f"ALTER TABLE {table} ADD COLUMN deleted_at TIMESTAMP")
                    logger.info(f"[Schema 迁移] ✅ {table} 表添加字段: deleted_at")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] {table} 添加 deleted_at 失败: {e}")

        # chapters 表：添加 summary 字段（章节摘要）
        chapters_cols = await get_columns("chapters")
        if "summary" not in chapters_cols:
            try:
                await db.execute("ALTER TABLE chapters ADD COLUMN summary TEXT DEFAULT ''")
                logger.info("[Schema 迁移] ✅ chapters 表添加字段: summary")
            except Exception as e:
                logger.warning(f"[Schema 迁移] chapters 添加 summary 失败: {e}")

        # 阶段 10-1：chapters 表添加 content_hash 字段（保存级变化检测，摄取层去重）
        if "content_hash" not in chapters_cols:
            try:
                await db.execute("ALTER TABLE chapters ADD COLUMN content_hash TEXT DEFAULT ''")
                logger.info("[Schema 迁移] ✅ chapters 表添加字段: content_hash")
            except Exception as e:
                logger.warning(f"[Schema 迁移] chapters 添加 content_hash 失败: {e}")

        # P1-1: entity_dictionary 表添加 canonical_name 字段（别名解析回写）
        entity_dict_cols = await get_columns("entity_dictionary")
        if "canonical_name" not in entity_dict_cols:
            try:
                await db.execute("ALTER TABLE entity_dictionary ADD COLUMN canonical_name TEXT DEFAULT ''")
                logger.info("[Schema 迁移] ✅ entity_dictionary 表添加字段: canonical_name")
            except Exception as e:
                logger.warning(f"[Schema 迁移] entity_dictionary 添加 canonical_name 失败: {e}")

        # recycle_bin 表（回收站：章节删除前暂存，支持恢复与彻底删除）
        await db.execute("""
            CREATE TABLE IF NOT EXISTS recycle_bin (
                id TEXT PRIMARY KEY,
                novel_id TEXT,
                chapter_id TEXT,
                item_type TEXT,
                original_data TEXT,
                original_path TEXT,
                deleted_at TEXT,
                expires_at TEXT
            )
        """)
        logger.info("[Schema 迁移] ✅ recycle_bin 表已确保创建（回收站机制）")

        # pf_workspace_slots 表（V10 预览沙盒增量字段：动态 UUID 槽位，兼容旧的 '-1' 记录）
        slots_cols = await get_columns("pf_workspace_slots")
        for col, col_def in [
            ("chapter_id", "TEXT DEFAULT ''"),
            ("content", "TEXT DEFAULT ''"),
            ("status", "TEXT DEFAULT ''"),
        ]:
            if col not in slots_cols:
                try:
                    await db.execute(f"ALTER TABLE pf_workspace_slots ADD COLUMN {col} {col_def}")
                    logger.info(f"[Schema 迁移] ✅ pf_workspace_slots 表添加字段: {col}")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] pf_workspace_slots 添加 {col} 失败: {e}")

        # ========== 2. 迁移废弃表数据 ==========

        all_tables_cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        all_tables = {row[0] for row in await all_tables_cursor.fetchall()}

        # --- causality_chains -> timeline_events ---
        if "causality_chains" in all_tables:
            try:
                cursor = await db.execute("SELECT * FROM causality_chains")
                rows = await cursor.fetchall()
                migrated_count = 0
                for row in rows:
                    # 根据 causality_chains 表结构映射字段
                    # id, novel_id, cause, effect, description, chapter, sort_order, created_at, updated_at
                    row_dict = dict(zip([c[1] for c in cursor.description], row))
                    await db.execute(
                        """
                        INSERT INTO timeline_events
                        (novel_id, title, description, chapter, event_type, caused_by, sort_order, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row_dict.get("novel_id"),
                            row_dict.get("effect", ""),
                            row_dict.get("description", ""),
                            row_dict.get("chapter", ""),
                            "causality",
                            row_dict.get("cause", ""),
                            row_dict.get("sort_order", 0),
                            row_dict.get("created_at", "CURRENT_TIMESTAMP"),
                            row_dict.get("updated_at", "CURRENT_TIMESTAMP"),
                        ),
                    )
                    migrated_count += 1
                logger.info(
                    f"[Schema 迁移] ✅ causality_chains -> timeline_events 迁移完成，"
                    f"共 {migrated_count} 条记录"
                )
            except Exception as e:
                logger.warning(f"[Schema 迁移] causality_chains 迁移失败: {e}")

        # --- truth_files -> foreshadowings ---
        if "truth_files" in all_tables:
            try:
                cursor = await db.execute("SELECT * FROM truth_files")
                rows = await cursor.fetchall()
                migrated_count = 0
                for row in rows:
                    # id, novel_id, title, content, is_revealed, reveal_chapter, importance, created_at, updated_at
                    row_dict = dict(zip([c[1] for c in cursor.description], row))
                    await db.execute(
                        """
                        INSERT INTO foreshadowings
                        (novel_id, title, description, is_revealed, reveal_chapter, importance, is_truth_file, category, status, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row_dict.get("novel_id"),
                            row_dict.get("title", ""),
                            row_dict.get("content", ""),
                            row_dict.get("is_revealed", 0),
                            row_dict.get("reveal_chapter", ""),
                            row_dict.get("importance", "normal"),
                            1,
                            "truth",
                            "planted",
                            row_dict.get("created_at", "CURRENT_TIMESTAMP"),
                            row_dict.get("updated_at", "CURRENT_TIMESTAMP"),
                        ),
                    )
                    migrated_count += 1
                logger.info(
                    f"[Schema 迁移] ✅ truth_files -> foreshadowings 迁移完成，"
                    f"共 {migrated_count} 条记录"
                )
            except Exception as e:
                logger.warning(f"[Schema 迁移] truth_files 迁移失败: {e}")

        # --- emotion_curves -> timeline_events ---
        if "emotion_curves" in all_tables:
            try:
                cursor = await db.execute("SELECT * FROM emotion_curves")
                rows = await cursor.fetchall()
                migrated_count = 0
                for row in rows:
                    # id, novel_id, chapter, emotion_type, intensity, description, sort_order, created_at, updated_at
                    row_dict = dict(zip([c[1] for c in cursor.description], row))
                    emotion_type = row_dict.get("emotion_type", "")
                    await db.execute(
                        """
                        INSERT INTO timeline_events
                        (novel_id, title, description, chapter, event_type, emotion_type, emotion_intensity, sort_order, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row_dict.get("novel_id"),
                            emotion_type,
                            row_dict.get("description", ""),
                            row_dict.get("chapter", ""),
                            "emotion",
                            emotion_type,
                            row_dict.get("intensity", 5),
                            row_dict.get("sort_order", 0),
                            row_dict.get("created_at", "CURRENT_TIMESTAMP"),
                            row_dict.get("updated_at", "CURRENT_TIMESTAMP"),
                        ),
                    )
                    migrated_count += 1
                logger.info(
                    f"[Schema 迁移] ✅ emotion_curves -> timeline_events 迁移完成，"
                    f"共 {migrated_count} 条记录"
                )
            except Exception as e:
                logger.warning(f"[Schema 迁移] emotion_curves 迁移失败: {e}")

        # ========== 3. 删除废弃表（数据迁移完成后） ==========

        for obsolete_table in ("causality_chains", "truth_files", "emotion_curves"):
            if obsolete_table in all_tables:
                try:
                    await db.execute(f"DROP TABLE {obsolete_table}")
                    logger.info(f"[Schema 迁移] ✅ 废弃表已删除: {obsolete_table}")
                except Exception as e:
                    logger.warning(f"[Schema 迁移] 删除 {obsolete_table} 失败: {e}")

        # ========== 4. 地图/时间线数据打通（批1统一真源，幂等） ==========
        # 地理类 world_settings → world_entities(location) 进地图；
        # world_timeline_events 存量 → timeline_events 真源（判重+标记）。
        # 失败只告警不阻断启动：端点懒同步还会再跑同一实现。
        try:
            from app.services.world_data_unify import unify_world_data

            _unify_stats = await unify_world_data(db)
            logger.info(f"[Schema 迁移] ✅ 地图/时间线统一真源: {_unify_stats}")
        except Exception as e:
            logger.warning(f"[Schema 迁移] 地图/时间线统一真源失败（端点懒同步兜底）: {e}")

        await db.commit()

    logger.info("[Schema 迁移] ✅ 数据库 schema 迁移完成！")


# FTS5 后台校验任务的强引用容器：asyncio 任务没有强引用会在执行前被 GC
# （项目约定：后台任务必须存模块级容器）
_fts_bg_tasks: set = set()


def _schedule_fts5_verify() -> None:
    """把 FTS5 校验/重建挂到后台执行，不阻塞启动事件。"""
    try:
        task = asyncio.create_task(_rebuild_fts5_index())
        _fts_bg_tasks.add(task)
        task.add_done_callback(_fts_bg_tasks.discard)
    except RuntimeError as e:
        # 无运行中的事件循环时兜底（正常启动流程不会走到这里）
        logger.warning(f"[FTS5] 后台调度失败，改为同步执行: {e}")
        asyncio.run(_rebuild_fts5_index())


async def _rebuild_fts5_index() -> None:
    """重建 FTS5 索引，确保已有章节数据被全文索引覆盖"""
    db_path = settings.data_path / "app.db"
    if not db_path.exists():
        return
    try:
        async with aiosqlite.connect(str(db_path)) as db:
            # V22.8: 仅当索引行数落后于章节数时才重建——索引本就完整时
            # 每次启动全量 DELETE+INSERT 约 28s，且与并起的 Celery worker
            # 同抢 app.db 写锁（WAL 互等）会把启动卡死。
            _ch = await db.execute("SELECT COUNT(*) FROM chapters")
            _fi = await db.execute("SELECT COUNT(*) FROM chapters_fts")
            chapter_count = (await _ch.fetchone())[0]
            fts_count = (await _fi.fetchone())[0]
            if fts_count >= chapter_count:
                logger.info(
                    f"[FTS5] 索引已同步（{fts_count}/{chapter_count}），跳过重建"
                )
                return
            # 清空 FTS 索引后重新导入
            await db.execute("DELETE FROM chapters_fts;")
            await db.execute("""
                INSERT INTO chapters_fts(rowid, title, content)
                SELECT rowid, title, content FROM chapters;
            """)
            await db.commit()
            logger.info("[FTS5] ✅ 全文索引重建完成")
    except Exception as e:
        logger.warning(f"[FTS5] 索引重建失败（可能 FTS5 不可用）: {e}")


async def init_crawler_tables() -> None:
    """
    初始化 crawler.db 的表结构。
    如果 crawler.db 已有表则跳过（幂等）。
    如果 app.db 中有旧的 ranking/meme 表，则迁移到 crawler.db。
    """
    from app.core.paths import DATABASE_PATH, CRAWLER_DB_PATH
    settings.data_path.mkdir(parents=True, exist_ok=True)

    logger.info("[crawler.db] 开始检查并初始化爬虫数据库...")

    # 检查是否需要从 app.db 迁移
    migrate_from_app = False
    if DATABASE_PATH.exists() and not CRAWLER_DB_PATH.exists():
        try:
            async with aiosqlite.connect(str(DATABASE_PATH)) as app_db:
                cursor = await app_db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='ranking_books'"
                )
                if await cursor.fetchone():
                    migrate_from_app = True
        except Exception as exc:
            logger.debug("[数据库自愈] 检查 ranking_books 迁移来源失败，按非迁移处理: %s", exc)

    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA cache_size=-64000;")
        await db.execute("PRAGMA temp_store=MEMORY;")
        await db.execute("PRAGMA mmap_size=268435456;")

        # ========== 排行榜表 ==========
        await db.execute("""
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
                UNIQUE(book_id, rank_type, gender, category)
            )
        """)

        # ========== V10 增量列：读者行为追踪（幂等迁移） ==========
        # SQLite 的 ALTER TABLE ADD COLUMN 不支持 IF NOT EXISTS，
        # 因此先用 PRAGMA table_info 检查列是否存在，不存在才执行 ALTER。
        try:
            _rb_cursor = await db.execute("PRAGMA table_info(ranking_books)")
            _rb_cols = [row[1] for row in await _rb_cursor.fetchall()]
            for _col, _col_def in [
                ("synopsis_hash", "TEXT"),
                ("cover_url_hash", "TEXT"),
                ("chapters_count", "INTEGER DEFAULT 0"),
                ("avg_chapter_words", "INTEGER DEFAULT 0"),
                # V22.10: 榜单涨跌**幅度**。以前只在写库前被压成 heat_trend 方向，
                # 于是界面 rankChange 恒 0、"↑3"这种信息彻底丢了（接口本来就回
                # rankPosDiff）。方向仍留在 heat_trend，这一列只补幅度。
                ("rank_pos_diff", "INTEGER DEFAULT 0"),
                ("list_key", "VARCHAR(80) DEFAULT ''"),
                ("param_signature", "VARCHAR(120) DEFAULT ''"),
                ("source", "VARCHAR(40) DEFAULT 'fanqie_builtin'"),
                ("fetched_at", "TIMESTAMP"),
            ]:
                if _col not in _rb_cols:
                    try:
                        await db.execute(f"ALTER TABLE ranking_books ADD COLUMN {_col} {_col_def}")
                        logger.info(f"[数据库自愈] ✅ 为 ranking_books 表添加增量字段: {_col}")
                    except Exception as e:
                        logger.warning(f"[数据库自愈] ranking_books 添加 {_col} 字段失败: {e}")
        except Exception as e:
            logger.warning(f"[数据库自愈] ranking_books 字段检查失败: {e}")

        await db.execute("""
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
            )
        """)

        await db.execute("""
            INSERT OR IGNORE INTO ranking_sync_config (platform, sync_frequency, is_auto_sync)
            VALUES ('fanqie', 'daily', 1)
        """)

        await db.execute("""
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
        """)

        # 幂等补齐 daily_ranking_snapshots 增量列（兼容历史老库）
        try:
            _snap_cursor = await db.execute("PRAGMA table_info(daily_ranking_snapshots)")
            _snap_cols = [row[1] for row in await _snap_cursor.fetchall()]
            for _scol, _sdef in [
                ("fetched_at", "TIMESTAMP"),
                ("source", "VARCHAR(40) DEFAULT 'html'"),
                ("list_key", "VARCHAR(80) DEFAULT ''"),
                ("param_signature", "VARCHAR(120) DEFAULT ''"),
            ]:
                if _scol not in _snap_cols:
                    try:
                        await db.execute(f"ALTER TABLE daily_ranking_snapshots ADD COLUMN {_scol} {_sdef}")
                        logger.info(f"[数据库自愈] ✅ 为 daily_ranking_snapshots 添加字段: {_scol}")
                    except Exception as e:
                        logger.warning(f"[数据库自愈] daily_ranking_snapshots 添加 {_scol} 失败: {e}")
        except Exception as e:
            logger.warning(f"[数据库自愈] daily_ranking_snapshots 字段检查失败: {e}")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS category_trends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_date DATE NOT NULL DEFAULT (date('now')),
                channel VARCHAR(10) NOT NULL,
                category_name VARCHAR(50) NOT NULL,
                trend_report TEXT NOT NULL DEFAULT '',
                predicted_wind_json TEXT DEFAULT '{}',
                uniquely_inspired_json TEXT DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(analysis_date, channel, category_name)
            )
        """)

        # ========== 热梗表 ==========
        await db.execute("""
            CREATE TABLE IF NOT EXISTS memes (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                heat INTEGER DEFAULT 0,
                source TEXT NOT NULL,
                rank INTEGER DEFAULT 0,
                genre_tags TEXT DEFAULT '[]',
                suitability_score REAL DEFAULT 0.5,
                usage_suggestion TEXT DEFAULT '',
                raw_sources TEXT DEFAULT '[]',
                collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'pending',
                UNIQUE(title, source)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS meme_usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meme_id TEXT NOT NULL,
                action TEXT NOT NULL,
                novel_id TEXT DEFAULT '',
                chapter_id TEXT DEFAULT '',
                context TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (meme_id) REFERENCES memes(id) ON DELETE CASCADE
            )
        """)

        # ========== V10 动态作者权重引擎表 ==========
        await db.execute("""
            CREATE TABLE IF NOT EXISTS author_profiles (
                author_name TEXT NOT NULL,
                platform TEXT NOT NULL,
                calculated_weight REAL DEFAULT 1.0,
                works_count INTEGER DEFAULT 0,
                total_word_count INTEGER DEFAULT 0,
                max_rank_achieved INTEGER DEFAULT 999,
                completed_works INTEGER DEFAULT 0,
                last_updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (author_name, platform)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS author_works_cache (
                id TEXT PRIMARY KEY,
                author_name TEXT NOT NULL,
                title TEXT NOT NULL,
                platform TEXT NOT NULL,
                category TEXT,
                status TEXT,
                word_count INTEGER DEFAULT 0,
                current_rank INTEGER DEFAULT 999,
                synopsis TEXT,
                cover_url TEXT,
                last_cached_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # V10.5 读者偏好追踪：书籍行为轨迹日志表 (crawler.db)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS crawler_ranking_books_history_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id TEXT NOT NULL,
                platform TEXT,
                title TEXT,
                author TEXT,
                synopsis_hash TEXT,
                cover_hash TEXT,
                synopsis_drift INTEGER DEFAULT 0,
                cover_drift INTEGER DEFAULT 0,
                word_count_delta INTEGER,
                ranking_delta INTEGER,
                captured_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # ========== 索引 ==========
        await db.execute("CREATE INDEX IF NOT EXISTS idx_ranking_books_platform ON ranking_books(platform, rank_type, gender)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_date_category ON daily_ranking_snapshots(snapshot_date, category_name, rank_delta DESC)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_book_date ON daily_ranking_snapshots(book_id, snapshot_date)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_trends_date_channel ON category_trends(analysis_date, channel, category_name)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_status ON memes(status)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_source ON memes(source)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_memes_collected_at ON memes(collected_at)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_meme_usage_log_meme_id ON meme_usage_log(meme_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_meme_usage_log_action ON meme_usage_log(action)")
        # V10 动态作者权重引擎索引
        await db.execute("CREATE INDEX IF NOT EXISTS idx_author_works_author ON author_works_cache(author_name, platform)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_author_profiles_name ON author_profiles(author_name)")

        await db.commit()

    logger.info("[crawler.db] ✅ 爬虫数据库表初始化完成")

    # 从 app.db 迁移旧数据（幂等）
    if migrate_from_app:
        await _migrate_crawler_data_from_app()


async def _migrate_crawler_data_from_app() -> None:
    """从 app.db 迁移排名/梗数据到 crawler.db（一次性迁移，幂等）"""
    from app.core.paths import DATABASE_PATH, CRAWLER_DB_PATH

    logger.info("[crawler.db] 开始从 app.db 迁移数据...")

    async with aiosqlite.connect(str(DATABASE_PATH)) as app_db:
        async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as crawler_db:
            tables_to_migrate = [
                "ranking_books",
                "ranking_sync_config",
                "daily_ranking_snapshots",
                "category_trends",
                "memes",
                "meme_usage_log",
            ]

            for table in tables_to_migrate:
                try:
                    cursor = await app_db.execute(f"SELECT * FROM {table}")
                    rows = await cursor.fetchall()
                    if not rows:
                        continue

                    columns = [desc[0] for desc in cursor.description]
                    placeholders = ",".join(["?"] * len(columns))
                    cols_str = ",".join(columns)

                    for row in rows:
                        await crawler_db.execute(
                            f"INSERT OR IGNORE INTO {table} ({cols_str}) VALUES ({placeholders})",
                            tuple(row),
                        )

                    logger.info(f"[crawler.db] ✅ 迁移 {table}: {len(rows)} 条记录")
                except Exception as e:
                    logger.warning(f"[crawler.db] 迁移 {table} 失败: {e}")

            await crawler_db.commit()

    # 从 app.db 删除已迁移的表
    try:
        async with aiosqlite.connect(str(DATABASE_PATH)) as app_db:
            for table in tables_to_migrate:
                try:
                    await app_db.execute(f"DROP TABLE IF EXISTS {table}")
                    logger.info(f"[crawler.db] ✅ 已从 app.db 删除 {table}")
                except Exception as e:
                    logger.warning(f"[crawler.db] 删除 app.db.{table} 失败: {e}")
            await app_db.commit()
    except Exception as e:
        logger.warning(f"[crawler.db] 清理 app.db 失败: {e}")

    logger.info("[crawler.db] ✅ 数据迁移完成")


async def get_standalone_db(name: str = "app") -> aiosqlite.Connection:
    """
    为后台任务创建独立数据库连接。
    name: "app" 或 "crawler"
    """
    from app.core.paths import DATABASE_PATH, CRAWLER_DB_PATH, assert_not_production_db
    db_path = CRAWLER_DB_PATH if name == "crawler" else DATABASE_PATH
    assert_not_production_db(db_path)
    settings.data_path.mkdir(parents=True, exist_ok=True)

    db = await aiosqlite.connect(
        str(db_path),
        timeout=30.0,
        isolation_level=None,
    )
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA busy_timeout=30000;")
    db_key = str(db_path)
    if db_key not in _WAL_INITIALIZED_PATHS:
        await db.execute("PRAGMA journal_mode=WAL;")
        _WAL_INITIALIZED_PATHS.add(db_key)
    await db.execute("PRAGMA synchronous=NORMAL;")
    await db.execute("PRAGMA cache_size=-64000;")
    return db


async def ensure_item_trajectories_table(db: aiosqlite.Connection) -> None:
    """
    自愈建表：确保 item_trajectories 表存在（幂等）。
    旧库文件/独立连接未经过启动初始化时，MCP 资源与轨迹 API 调用前先自愈。
    """
    await db.execute("""
        CREATE TABLE IF NOT EXISTS item_trajectories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            item_id INTEGER,
            item_name TEXT NOT NULL,
            description TEXT DEFAULT '',
            current_holder TEXT DEFAULT '',
            current_location TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            first_chapter TEXT DEFAULT '',
            last_chapter TEXT DEFAULT '',
            timeline TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    # 旧库迁移：补 item_id 列（物品改名后轨迹仍按 id 关联，不断链）
    async with db.execute("PRAGMA table_info(item_trajectories)") as _cur:
        _cols = {row[1] for row in await _cur.fetchall()}
    if "item_id" not in _cols:
        await db.execute("ALTER TABLE item_trajectories ADD COLUMN item_id INTEGER")
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_item_trajectories_item "
        "ON item_trajectories(novel_id, item_id)"
    )
    await db.commit()


async def ensure_entity_extraction_state_table(db: aiosqlite.Connection) -> None:
    """
    自愈建表：确保 entity_extraction_state 表存在（幂等）。
    记录每本书 AI 实体提取的增量游标（已提取到的最大章节号），
    仅在审批 ACCEPTED 落库后推进，避免百万字书每次全量重扫。
    """
    await db.execute("""
        CREATE TABLE IF NOT EXISTS entity_extraction_state (
            novel_id TEXT PRIMARY KEY,
            last_chapter_number INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)


async def run_v10_cognitive_migrations():
    """
    V10.5 - V10.8 级联自愈数据库 Schema 幂等迁移

    作为 init_db_tables() / init_crawler_tables() 之外的额外安全层，
    确保 trend_reports 唯一索引、sw_debates、sw_debate_messages、
    crawler_ranking_books_history_log 等表在首次启动时被全自动、幂等自愈创建。
    全程采用 CREATE TABLE IF NOT EXISTS 与 CREATE INDEX IF NOT EXISTS，
    不损坏 V9 存量数据。
    """
    import logging
    _logger = logging.getLogger("app")

    try:
        from app.core.paths import DATABASE_PATH, CRAWLER_DB_PATH

        # 1. 挂载主业务库 app.db
        app_db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
        app_db.row_factory = aiosqlite.Row
        await app_db.execute("PRAGMA journal_mode=WAL;")
        await app_db.execute("PRAGMA synchronous=NORMAL;")
        await app_db.execute("PRAGMA busy_timeout=30000;")

        try:
            # A. trend_reports 唯一约束索引（确保每日分析结果幂等，避免 Token 浪费）
            await app_db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_reports_plat_cat_date
                ON trend_reports(platform, category, analysis_date)
            """)

            # B. sw_debates 表（V10.7 多智能体圆桌辩论会议）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS sw_debates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    novel_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # C. sw_debate_messages 表（V10.7 辩论气泡发言明细）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS sw_debate_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    debate_id INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    avatar_color TEXT,
                    content TEXT NOT NULL,
                    round_number INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(debate_id) REFERENCES sw_debates(id)
                )
            """)

            await app_db.commit()
        finally:
            await app_db.close()

        # 2. 挂载爬虫隔离库 crawler.db
        crawler_db = await aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=30.0, isolation_level=None)
        crawler_db.row_factory = aiosqlite.Row
        await crawler_db.execute("PRAGMA journal_mode=WAL;")
        await crawler_db.execute("PRAGMA synchronous=NORMAL;")
        await crawler_db.execute("PRAGMA busy_timeout=30000;")

        try:
            # E. crawler_ranking_books_history_log 表（V10.5 读者行为轨迹）
            await crawler_db.execute("""
                CREATE TABLE IF NOT EXISTS crawler_ranking_books_history_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    title TEXT,
                    author TEXT,
                    synopsis_hash TEXT,
                    cover_hash TEXT,
                    synopsis_drift INTEGER DEFAULT 0,
                    cover_drift INTEGER DEFAULT 0,
                    word_count_delta INTEGER,
                    ranking_delta INTEGER,
                    captured_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # 建立书籍快速查询索引，加速哈希对比性能
            await crawler_db.execute("""
                CREATE INDEX IF NOT EXISTS idx_history_book_plat
                ON crawler_ranking_books_history_log(book_id, platform)
            """)

            await crawler_db.commit()
        finally:
            await crawler_db.close()

        _logger.info("✅ V10.5 - V10.8 级联自愈数据库 Schema 幂等迁移成功完成")
    except Exception as e:
        _logger.error(f"级联数据库自愈初始化失败: {str(e)}")


async def run_v13_cognitive_migrations():
    """
    V13.0 数据库 Schema 幂等迁移

    新增 5 张表：
    - st_timelines: 时间线分支定义
    - st_nodes: 时空节点
    - st_conflicts: 跨时间线冲突记录
    - sw_debate_interventions: 作者干预记录
    - sw_agent_status: Agent 议员状态
    """
    _logger = logging.getLogger("app")
    _logger.info("开始执行 V13.0 数据库 Schema 幂等迁移...")

    try:
        app_db = await get_standalone_db("app")
        try:
            # A. st_timelines 表（V13.1 时间线分支定义）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS st_timelines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    novel_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    branch_type TEXT DEFAULT 'original',
                    parent_timeline_id INTEGER,
                    description TEXT DEFAULT '',
                    is_active INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
                )
            """)

            # B. st_nodes 表（V13.1 时空节点）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS st_nodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    novel_id TEXT NOT NULL,
                    timeline_id INTEGER NOT NULL,
                    chapter_id INTEGER,
                    event_title TEXT NOT NULL,
                    event_description TEXT DEFAULT '',
                    time_label TEXT DEFAULT '',
                    spatial_location TEXT DEFAULT '',
                    character_ids TEXT DEFAULT '[]',
                    event_metadata TEXT DEFAULT '{}',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (timeline_id) REFERENCES st_timelines(id) ON DELETE CASCADE
                )
            """)

            # C. st_conflicts 表（V13.1 跨时间线冲突记录）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS st_conflicts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    novel_id TEXT NOT NULL,
                    conflict_type TEXT NOT NULL,
                    node_a_id INTEGER,
                    node_b_id INTEGER,
                    description TEXT DEFAULT '',
                    severity TEXT DEFAULT 'medium',
                    resolution TEXT DEFAULT '',
                    resolved INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # D. sw_debate_interventions 表（V13.2 作者干预记录）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS sw_debate_interventions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    debate_id INTEGER NOT NULL,
                    novel_id TEXT NOT NULL,
                    intervention_type TEXT NOT NULL,
                    target_agent TEXT,
                    content TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(debate_id) REFERENCES sw_debates(id) ON DELETE CASCADE
                )
            """)

            # E. sw_agent_status 表（V13.2 Agent 议员状态）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS sw_agent_status (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    debate_id INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    status TEXT DEFAULT 'active',
                    silenced_until_round INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(debate_id, agent_name),
                    FOREIGN KEY(debate_id) REFERENCES sw_debates(id) ON DELETE CASCADE
                )
            """)

            await app_db.commit()

            # ============================================================
            # V13.1 4D 时空分支引擎：3 张核心表
            # ============================================================

            # F. timeline_branches 表（时间线分支定义）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS timeline_branches (
                    id TEXT PRIMARY KEY,
                    novel_id TEXT NOT NULL,
                    branch_name TEXT NOT NULL,
                    parent_branch_id TEXT,
                    split_chapter_no INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(novel_id) REFERENCES novels(id) ON DELETE CASCADE
                )
            """)

            # G. spatiotemporal_facts 表（4D 叙事时空事实）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS spatiotemporal_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    novel_id TEXT NOT NULL,
                    branch_id TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    attribute_name TEXT NOT NULL,
                    attribute_value TEXT NOT NULL,
                    valid_from_chapter INTEGER DEFAULT 1,
                    valid_to_chapter INTEGER DEFAULT 9999,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(branch_id) REFERENCES timeline_branches(id)
                )
            """)

            # H. chapter_timeline_mappings 表（章节与时间线映射）
            await app_db.execute("""
                CREATE TABLE IF NOT EXISTS chapter_timeline_mappings (
                    chapter_id TEXT PRIMARY KEY,
                    novel_id TEXT NOT NULL,
                    branch_id TEXT NOT NULL,
                    virtual_timestamp REAL DEFAULT 0.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(branch_id) REFERENCES timeline_branches(id)
                )
            """)

            # 索引：加速按分支+章节范围查询
            await app_db.execute(
                "CREATE INDEX IF NOT EXISTS idx_st_facts_branch_chapter ON spatiotemporal_facts(branch_id, valid_from_chapter, valid_to_chapter)"
            )
            await app_db.execute(
                "CREATE INDEX IF NOT EXISTS idx_timeline_branches_novel ON timeline_branches(novel_id)"
            )

            # ============================================================
            # V13.2 sw_debates / sw_debate_messages 增量列（幂等 ALTER）
            # ============================================================

            # sw_debates 增加 active_round 和 silenced_agents
            try:
                await app_db.execute("ALTER TABLE sw_debates ADD COLUMN active_round INTEGER DEFAULT 0")
            except Exception:
                pass  # 列已存在，幂等跳过
            try:
                await app_db.execute("ALTER TABLE sw_debates ADD COLUMN silenced_agents TEXT DEFAULT '[]'")
            except Exception as exc:
                logger.debug("[数据库自愈] sw_debates.silenced_agents 列已存在，跳过: %s", exc)

            # sw_debate_messages 增加 is_oracle
            try:
                await app_db.execute("ALTER TABLE sw_debate_messages ADD COLUMN is_oracle INTEGER DEFAULT 0")
            except Exception as exc:
                logger.debug("[数据库自愈] sw_debate_messages.is_oracle 列已存在，跳过: %s", exc)

            await app_db.commit()
        finally:
            await app_db.close()

        _logger.info("✅ V13.0 数据库 Schema 幂等迁移成功完成（5+3 张表 + 增量列）")
    except Exception as e:
        _logger.error(f"V13.0 数据库迁移失败: {str(e)}")

# ============================================================
# T-253：daily_ranking_snapshots 保留策略（只加配置/清理函数，不动表结构）
# ============================================================
# 病根（T-238 已知限制②）：这张表每天约 2,220 行（74 个榜 × 30 本），而 clear_old_data
# 只清 ranking_books —— 快照表从建表起一行都没删过，跑一年约 80 万行。
# 唯一键缺 channel 的坑本步只做诊断，不改表结构（见 docs/T-253-快照表保留策略.md）。
RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT = 90
RANKING_SNAPSHOT_RETENTION_DAYS_ENV = "RANKING_SNAPSHOT_RETENTION_DAYS"
RANKING_SNAPSHOT_DELETE_BATCH = 1000


def resolve_ranking_snapshot_retention_days(raw: Any = None) -> int:
    """快照保留天数（含今天共 N 天）：读 RANKING_SNAPSHOT_RETENTION_DAYS，默认 90。

    非法值（空 / 非数字 / 小于 1）一律落回默认 90 并记 warning —— 0 天等于"只留今天"，
    手滑一次就把 90 天历史删光，所以不留这个档位。
    """
    value = os.getenv(RANKING_SNAPSHOT_RETENTION_DAYS_ENV) if raw is None else raw
    if value is None or (isinstance(value, str) and not value.strip()):
        return RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        logger.warning(
            f"[T-253] {RANKING_SNAPSHOT_RETENTION_DAYS_ENV}={value!r} 不是整数，"
            f"按默认 {RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT} 天处理"
        )
        return RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT
    if days < 1:
        logger.warning(
            f"[T-253] {RANKING_SNAPSHOT_RETENTION_DAYS_ENV}={value!r} 小于 1，"
            f"按默认 {RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT} 天处理（不提供删光档位）"
        )
        return RANKING_SNAPSHOT_RETENTION_DAYS_DEFAULT
    return days


async def purge_old_ranking_snapshots(
    *,
    retention_days: Any = None,
    batch_size: int = RANKING_SNAPSHOT_DELETE_BATCH,
    today: Optional[date] = None,
    db: Optional[aiosqlite.Connection] = None,
) -> Dict[str, Any]:
    """按 snapshot_date 删掉保留窗口外的每日排行榜快照，返回删除行数 / 耗时 / 剩余概况。

    三条硬约束：
    1. 判据是 snapshot_date，**不是** created_at —— created_at 是入库时间，回补历史数据时
       它会"很新"，按它删会把刚补进来的老数据误当新数据留下（也可能反过来误删）；
    2. 窗口 = 含今天共 N 天：cutoff 是最老还要保留的那一天，只删 snapshot_date < cutoff，
       所以今天的行无论 created_at 多老都不会被碰；
    3. 分批删（默认每批 ≤1000 行）并逐批提交 —— 一把删几十万行会长时间占着写锁，
       同进程正在跑的榜单同步会直接撞 database is locked。
    """
    days = resolve_ranking_snapshot_retention_days(retention_days)
    step = int(batch_size or RANKING_SNAPSHOT_DELETE_BATCH)
    if step < 1:
        step = RANKING_SNAPSHOT_DELETE_BATCH
    today_date = today or datetime.now().date()
    cutoff = today_date - timedelta(days=days - 1)
    cutoff_iso = cutoff.isoformat()

    own_conn = db is None
    conn = db
    started = time.perf_counter()
    deleted = 0
    batches = 0
    result: Dict[str, Any] = {
        "success": True,
        "retention_days": days,
        "cutoff_date": cutoff_iso,
        "batch_size": step,
        "deleted": 0,
        "batches": 0,
        "elapsed_ms": 0.0,
        "remaining": None,
        "earliest_snapshot_date": None,
        "latest_snapshot_date": None,
        "error": None,
    }
    try:
        if conn is None:
            conn = await get_standalone_db("crawler")
        while True:
            await conn.execute(
                "DELETE FROM daily_ranking_snapshots WHERE id IN ("
                " SELECT id FROM daily_ranking_snapshots"
                " WHERE snapshot_date < ? ORDER BY id LIMIT ?)",
                (cutoff_iso, step),
            )
            cursor = await conn.execute("SELECT changes()")
            row = await cursor.fetchone()
            removed = int(row[0] or 0)
            await conn.commit()
            if removed == 0:
                break
            batches += 1
            deleted += removed
            if removed < step:
                break

        cursor = await conn.execute(
            "SELECT COUNT(*), MIN(snapshot_date), MAX(snapshot_date)"
            " FROM daily_ranking_snapshots"
        )
        remaining, earliest, latest = await cursor.fetchone()
        result.update(
            deleted=deleted,
            batches=batches,
            remaining=int(remaining or 0),
            earliest_snapshot_date=earliest,
            latest_snapshot_date=latest,
        )
    except Exception as e:
        logger.error(f"[T-253] 快照清理失败: {e}")
        result.update(success=False, deleted=deleted, batches=batches, error=str(e))
    finally:
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        if own_conn and conn is not None:
            await conn.close()
    logger.info(
        f"[T-253] 快照清理: 删除 {result['deleted']} 行（保留 {days} 天，最老保留日 "
        f"{cutoff_iso}，{batches} 批/{step} 行），剩余 {result['remaining']} 行，"
        f"最早 {result['earliest_snapshot_date']} / 最晚 {result['latest_snapshot_date']}，"
        f"耗时 {result['elapsed_ms']}ms"
    )
    return result
