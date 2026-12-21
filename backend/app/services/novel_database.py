"""
novel_database.py - SQLite storage service for downloaded novels.

Stores decrypted novel chapters locally with FTS5 full-text search (trigram tokenizer).
Database location: backend/data/novel_assistant.db (WAL mode, aiosqlite async).
"""

import os
import uuid
from datetime import datetime
from typing import Optional

import aiosqlite
from loguru import logger

# Database path relative to this file: backend/app/services/ -> backend/data/
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA_DIR = os.path.join(_BASE_DIR, "data")

def get_novel_assistant_db_path() -> str:
    """获取 novel_assistant.db 路径，优先读取环境变量 NOVEL_ASSISTANT_DB_PATH 或 LIZUI_DATA_DIR"""
    custom = os.getenv("NOVEL_ASSISTANT_DB_PATH")
    if custom:
        return custom
    try:
        from app.core.paths import get_novel_assistant_db_path as _gnp
        return str(_gnp())
    except Exception as e:
        logger.debug(f"Fallback to default novel assistant path: {e}")
    data_dir = os.getenv("LIZUI_DATA_DIR") or _DATA_DIR
    return os.path.join(data_dir, "novel_assistant.db")

_DB_PATH = get_novel_assistant_db_path()

# 书库元数据清洗字段：与榜单同口径过 pua_mapping.clean_ranking_text。
# 存量行可能已被旧 PUA 错表解成正常汉字（如 U+E4C5 误解「夫」，
# 「让我去考试」入库成「让我夫考试」），输出层不清洗就会原样透传到
# /library/novels、/download/list 与熔炼选书；入库侧同样清洗，
# 新数据不再把错字固化进库。正常词（大夫/夫妇/功夫）由纠偏语境规则保护。
_CLEAN_FIELDS = ("title", "author", "description")


def _clean_novel_text(value):
    if not isinstance(value, str) or not value:
        return value
    try:
        from app.services.pua_mapping import clean_ranking_text

        return clean_ranking_text(value)
    except Exception as e:  # 清洗失败不能阻断书库读写
        logger.debug(f"novel text clean skipped: {e}")
        return value


def _clean_novel_row(row: dict) -> dict:
    cleaned = dict(row)
    for field in _CLEAN_FIELDS:
        if field in cleaned:
            cleaned[field] = _clean_novel_text(cleaned[field])
    return cleaned


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS novels (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT DEFAULT '',
    description TEXT DEFAULT '',
    cover_url TEXT,
    genre TEXT DEFAULT '',
    status TEXT DEFAULT 'draft',
    downloaded_chapters INTEGER DEFAULT 0,
    total_chapters INTEGER DEFAULT 0,
    source_platform TEXT DEFAULT 'fanqie',
    source_book_id TEXT DEFAULT '',
    error_message TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT DEFAULT '',
    chapter_number INTEGER NOT NULL,
    word_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_chapters_novel_number ON chapters(novel_id, chapter_number);

CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
    title, content,
    content='chapters',
    content_rowid='rowid',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS chapters_ai AFTER INSERT ON chapters BEGIN
    INSERT INTO chapters_fts(rowid, title, content) VALUES (new.rowid, new.title, new.content);
END;
CREATE TRIGGER IF NOT EXISTS chapters_ad AFTER DELETE ON chapters BEGIN
    INSERT INTO chapters_fts(chapters_fts, rowid, title, content) VALUES ('delete', old.rowid, old.title, old.content);
END;
CREATE TRIGGER IF NOT EXISTS chapters_au AFTER UPDATE ON chapters BEGIN
    INSERT INTO chapters_fts(chapters_fts, rowid, title, content) VALUES ('delete', old.rowid, old.title, old.content);
    INSERT INTO chapters_fts(rowid, title, content) VALUES (new.rowid, new.title, new.content);
END;
"""


class NovelDatabase:
    """Async SQLite storage service for downloaded novels with FTS5 search."""

    _instance: Optional["NovelDatabase"] = None
    _initialized: bool = False
    _schema_ready: bool = False

    @classmethod
    def reset_instance(cls) -> None:
        """重置单例状态与实例缓存（供测试会话隔离清理）"""
        cls._instance = None
        cls._initialized = False
        cls._schema_ready = False

    def __new__(cls) -> "NovelDatabase":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, db_path: Optional[str] = None):
        if db_path:
            self.db_path = db_path
            self._initialized = True
            return
        current_path = get_novel_assistant_db_path()
        if self._initialized:
            if self.db_path != current_path:
                self.db_path = current_path
            return
        self._initialized = True
        self.db_path = current_path
        logger.info(f"NovelDatabase singleton created, db_path={self.db_path}")

    async def initialize(self) -> None:
        """Create data directory, tables, triggers, and enable WAL mode."""
        try:
            from app.core.paths import assert_not_production_db
            assert_not_production_db(self.db_path)
        except ImportError as e:
            logger.debug(f"assert_not_production_db not imported: {e}")
        try:
            target_dir = os.path.dirname(os.path.abspath(self.db_path))
            os.makedirs(target_dir, exist_ok=True)
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA journal_mode=WAL")
                await db.execute("PRAGMA foreign_keys=ON")
                await db.executescript(_SCHEMA_SQL)
                await db.commit()

                # ── 章节去重迁移：清理历史重复章节 + 建唯一约束防新增重复 ──
                # 早期断点续传竞态会导致同一 (novel_id, chapter_number) 插入多份。
                # V26.9: 唯一索引存在即证明本迁移已跑过（且此后不可能再产生重复），
                # 直接跳过——原先每次 initialize 都全表窗口扫描 + DELETE，
                # 实测让每轮拆书在真正开工前白等 2 分 48 秒（19:42:21 → 19:45:09）。
                _idx_cur = await db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_chapters_novel_number_unique'"
                )
                _dedup_done = await _idx_cur.fetchone()
                await _idx_cur.close()
                if _dedup_done:
                    logger.debug("NovelDatabase: 章节唯一索引已存在，跳过去重迁移")
                else:
                    try:
                        # 每组重复章节只保留正文最长的一条（删除其余，触发 FTS 同步删除）
                        await db.execute(
                            """
                            DELETE FROM chapters
                            WHERE rowid NOT IN (
                                SELECT rowid FROM (
                                    SELECT rowid,
                                           ROW_NUMBER() OVER (
                                               PARTITION BY novel_id, chapter_number
                                               ORDER BY LENGTH(content) DESC, rowid ASC
                                           ) AS rn
                                    FROM chapters
                                ) WHERE rn = 1
                            )
                            """
                        )
                        # 唯一索引：从根本上杜绝同一章节错误插入多份
                        await db.execute(
                            """
                            CREATE UNIQUE INDEX IF NOT EXISTS idx_chapters_novel_number_unique
                            ON chapters(novel_id, chapter_number)
                            """
                        )
                        await db.commit()
                        logger.info("NovelDatabase: 章节去重迁移完成（唯一约束已建立）")
                    except Exception as dedup_err:
                        logger.warning(f"NovelDatabase: 章节去重迁移跳过/失败: {dedup_err}")

                # V9.1: add error_message column for completed_with_errors export
                try:
                    await db.execute(
                        "ALTER TABLE novels ADD COLUMN error_message TEXT DEFAULT ''"
                    )
                    await db.commit()
                    logger.info("NovelDatabase: V9.1 migration done (error_message column added)")
                except Exception:
                    pass  # column already exists

            self._schema_ready = True
            logger.info("NovelDatabase initialized: schema and WAL mode ready")
        except Exception as e:
            logger.error(f"Failed to initialize NovelDatabase: {e}")
            raise

    async def _get_connection(self) -> aiosqlite.Connection:
        """Open a connection with row factory and foreign keys enabled."""
        try:
            from app.core.paths import assert_not_production_db
            assert_not_production_db(self.db_path)
        except ImportError as e:
            logger.debug(f"assert_not_production_db not imported: {e}")
        if not getattr(self, "_schema_ready", False) or not os.path.exists(self.db_path):
            await self.initialize()
        db = await aiosqlite.connect(self.db_path)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON")
        return db

    # ─── Novel CRUD ───────────────────────────────────────────────────────

    async def add_novel(self, novel_data: dict) -> str:
        """Insert a novel record and return its id."""
        novel_id = novel_data.get("id") or str(uuid.uuid4())
        clean_title = _clean_novel_text(novel_data.get("title", ""))
        clean_author = _clean_novel_text(novel_data.get("author", ""))
        clean_description = _clean_novel_text(novel_data.get("description", ""))
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA foreign_keys=ON")
                await db.execute(
                    """
                    INSERT OR REPLACE INTO novels (id, title, author, description, cover_url, genre,
                                        status, downloaded_chapters, total_chapters,
                                        source_platform, source_book_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        novel_id,
                        clean_title,
                        clean_author,
                        clean_description,
                        novel_data.get("cover_url"),
                        novel_data.get("genre", ""),
                        novel_data.get("status", "draft"),
                        novel_data.get("downloaded_chapters", 0),
                        novel_data.get("total_chapters", 0),
                        novel_data.get("source_platform", "fanqie"),
                        novel_data.get("source_book_id", ""),
                    ),
                )
                await db.commit()
            logger.info(f"Novel added: {novel_id} - {clean_title}")
            return novel_id
        except Exception as e:
            logger.error(f"Failed to add novel '{novel_data.get('title', '')}': {e}")
            raise

    async def get_novel(self, novel_id: str) -> Optional[dict]:
        """Get a single novel by id. Returns None if not found."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    "SELECT * FROM novels WHERE id = ?", (novel_id,)
                )
                row = await cursor.fetchone()
                if row is None:
                    return None
                return _clean_novel_row(dict(row))
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get novel {novel_id}: {e}")
            return None

    async def get_novel_by_source_book_id(self, source_book_id: str) -> Optional[dict]:
        """Get a novel by source_book_id (e.g. 番茄 book_id). Returns None if not found."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    "SELECT * FROM novels WHERE source_book_id = ?", (source_book_id,)
                )
                row = await cursor.fetchone()
                if row is None:
                    return None
                return _clean_novel_row(dict(row))
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get novel by source_book_id {source_book_id}: {e}")
            return None

    async def list_novels(self, status: Optional[str] = None) -> list:
        """List novels, optionally filtered by status."""
        try:
            db = await self._get_connection()
            try:
                if status:
                    cursor = await db.execute(
                        "SELECT * FROM novels WHERE status = ? ORDER BY updated_at DESC",
                        (status,),
                    )
                else:
                    cursor = await db.execute(
                        "SELECT * FROM novels ORDER BY updated_at DESC"
                    )
                rows = await cursor.fetchall()
                return [_clean_novel_row(dict(row)) for row in rows]
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to list novels (status={status}): {e}")
            return []

    async def update_novel_status(
        self, novel_id: str, status: str, downloaded: Optional[int] = None,
        total_chapters: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Update a novel's download status and optionally the downloaded/total chapter count."""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                if downloaded is not None and total_chapters is not None:
                    if error_message is not None:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, downloaded_chapters = ?, total_chapters = ?,
                                error_message = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, downloaded, total_chapters, error_message, novel_id),
                        )
                    else:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, downloaded_chapters = ?, total_chapters = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, downloaded, total_chapters, novel_id),
                        )
                elif downloaded is not None:
                    if error_message is not None:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, downloaded_chapters = ?, error_message = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, downloaded, error_message, novel_id),
                        )
                    else:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, downloaded_chapters = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, downloaded, novel_id),
                        )
                else:
                    if error_message is not None:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, error_message = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, error_message, novel_id),
                        )
                    else:
                        await db.execute(
                            """
                            UPDATE novels
                            SET status = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (status, novel_id),
                        )
                await db.commit()
            logger.debug(f"Novel {novel_id} status -> {status} (downloaded={downloaded}, total={total_chapters})")
        except Exception as e:
            logger.error(f"Failed to update novel status {novel_id}: {e}")
            raise

    async def delete_novel(self, novel_id: str) -> None:
        """Delete a novel and all its chapters (CASCADE)."""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA foreign_keys=ON")
                await db.execute("DELETE FROM novels WHERE id = ?", (novel_id,))
                await db.commit()
            logger.info(f"Novel deleted: {novel_id}")
        except Exception as e:
            logger.error(f"Failed to delete novel {novel_id}: {e}")
            raise

    # ─── Chapter CRUD ─────────────────────────────────────────────────────

    @staticmethod
    def _sanitize_content(text: str) -> str:
        """入库前兜底：解码残留的番茄 PUA 混淆字符并消除字符映射错字（保证一个字符都不能错）。"""
        if not text:
            return text
        if any(0xE000 <= ord(ch) <= 0xF8FF for ch in text):
            from app.services.novel_downloader import decode_pua_text
            text = decode_pua_text(text)
        try:
            from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
            text = reconcile_text_encoding_artifacts(text)
        except Exception as e:
            logger.debug(f"[NovelDatabase] 字符映射消毒轻微跳过: {e}")
        return text

    async def add_chapter(
        self, novel_id: str, chapter_number: int, title: str, content: str
    ) -> str:
        """Insert a single chapter and return its id."""
        chapter_id = str(uuid.uuid4())
        content = self._sanitize_content(content)
        title = self._sanitize_content(title or "")
        word_count = len(content)
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA foreign_keys=ON")
                await db.execute(
                    """
                    INSERT OR REPLACE INTO chapters (id, novel_id, title, content, chapter_number, word_count)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (chapter_id, novel_id, title, content, chapter_number, word_count),
                )
                await db.commit()
            return chapter_id
        except Exception as e:
            logger.error(
                f"Failed to add chapter {chapter_number} for novel {novel_id}: {e}"
            )
            raise

    async def delete_chapters_by_numbers(self, novel_id: str, chapter_numbers: list) -> int:
        """
        删除指定章号的全部章节行（V12 TXT 全本站通道专用）。

        chapters 表主键是 uuid，INSERT OR REPLACE 不会去重 (novel_id, chapter_number)——
        直接批量插入会与历史行（删减版/错书污染行）并存，导致拆书读到脏数据。
        覆盖写入前必须先按章号清理旧行。

        Returns:
            删除的行数
        """
        if not chapter_numbers:
            return 0
        try:
            # timeout=30：与 add_chapters_batch 同理，防并行 heal 写锁竞争
            async with aiosqlite.connect(self.db_path, timeout=30) as db:
                placeholders = ",".join("?" for _ in chapter_numbers)
                cur = await db.execute(
                    f"DELETE FROM chapters WHERE novel_id = ? AND chapter_number IN ({placeholders})",
                    [novel_id, *chapter_numbers],
                )
                await db.execute(
                    """
                    UPDATE novels
                    SET downloaded_chapters = (
                        SELECT COUNT(*) FROM chapters WHERE novel_id = ?
                    ),
                    updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (novel_id, novel_id),
                )
                await db.commit()
                deleted = cur.rowcount if cur else 0
                if deleted:
                    logger.info(
                        f"Deleted {deleted} old chapter rows for novel {novel_id}"
                    )
                return deleted
        except Exception as e:
            logger.error(f"Failed to delete chapters by numbers: {e}")
            return 0

    async def add_chapters_batch(self, novel_id: str, chapters: list) -> None:
        """
        Batch insert chapters for performance.

        Each item in `chapters` should be a dict with keys:
            chapter_number (int), title (str), content (str)
        """
        if not chapters:
            return
        try:
            # timeout=30：多本书并行 heal 时大事务写锁竞争（1250 章/批），
            # 默认 5s 会锁超时静默丢批（实证：皇家并发 heal 时整批丢失）
            async with aiosqlite.connect(self.db_path, timeout=30) as db:
                await db.execute("PRAGMA foreign_keys=ON")
                rows = []
                for ch in chapters:
                    content = self._sanitize_content(ch.get("content", ""))
                    ch_title = self._sanitize_content(ch.get("title", ""))
                    rows.append((
                        str(uuid.uuid4()),
                        novel_id,
                        ch_title,
                        content,
                        ch.get("chapter_number", 0),
                        len(content),
                    ))
                await db.executemany(
                    """
                    INSERT OR REPLACE INTO chapters (id, novel_id, title, content, chapter_number, word_count)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                # Update downloaded_chapters count on the novel
                await db.execute(
                    """
                    UPDATE novels
                    SET downloaded_chapters = (
                        SELECT COUNT(*) FROM chapters WHERE novel_id = ?
                    ),
                    updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (novel_id, novel_id),
                )
                await db.commit()
            logger.info(
                f"Batch inserted {len(chapters)} chapters for novel {novel_id}"
            )
        except Exception as e:
            logger.error(
                f"Failed to batch insert chapters for novel {novel_id}: {e}"
            )
            raise

    async def replace_chapters(self, novel_id: str, chapters: list, sanitize: bool = True) -> int:
        """单事务原子覆盖写入：按章号清理旧行 + 批量插入新行 + 刷新计数，一次 commit。

        V26.9: TXT 整包通道原先分两次独立事务（delete_chapters_by_numbers →
        分批 add_chapters_batch），中间抛错（写锁超时 / 进程被杀，均实证发生过）
        就是「旧章已删、新章未落」——该书正文直接缺一块。合并为单事务后
        要么全部生效，要么全部回滚，不会留下半删状态。

        Returns:
            实际写入的章节数
        """
        if not chapters:
            return 0
        numbers = sorted({int(ch.get("chapter_number", 0)) for ch in chapters})
        rows = []
        for ch in chapters:
            # TXT 全本站正文本身是明文；不要再对 1000 章逐字跑 PUA 字形 OCR，
            # 否则 replace_chapters 会卡在字形验证（2026-10-24 千章实测）。
            content = self._sanitize_content(ch.get("content", "")) if sanitize else ch.get("content", "")
            rows.append((
                str(uuid.uuid4()),
                novel_id,
                ch.get("title", ""),
                content,
                ch.get("chapter_number", 0),
                len(content),
            ))
        # timeout=30：与 add_chapters_batch 同理，防并行 heal 写锁竞争
        async with aiosqlite.connect(self.db_path, timeout=30) as db:
            await db.execute("PRAGMA foreign_keys=ON")
            placeholders = ",".join("?" for _ in numbers)
            await db.execute(
                f"DELETE FROM chapters WHERE novel_id = ? AND chapter_number IN ({placeholders})",
                [novel_id, *numbers],
            )
            await db.executemany(
                """
                INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            await db.execute(
                """
                UPDATE novels
                SET downloaded_chapters = (
                    SELECT COUNT(*) FROM chapters WHERE novel_id = ?
                ),
                updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (novel_id, novel_id),
            )
            await db.commit()
        logger.info(
            f"Atomically replaced {len(rows)} chapters for novel {novel_id}"
        )
        return len(rows)

    async def get_chapter(
        self, novel_id: str, chapter_number: int
    ) -> Optional[dict]:
        """Get a single chapter by novel_id and chapter_number."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    "SELECT * FROM chapters WHERE novel_id = ? AND chapter_number = ?",
                    (novel_id, chapter_number),
                )
                row = await cursor.fetchone()
                if row is None:
                    return None
                return dict(row)
            finally:
                await db.close()
        except Exception as e:
            logger.error(
                f"Failed to get chapter {chapter_number} of novel {novel_id}: {e}"
            )
            return None

    async def get_chapters_range(
        self, novel_id: str, start: int, end: int
    ) -> list:
        """Get chapters within a number range [start, end] inclusive, ordered by chapter_number."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    """
                    SELECT * FROM chapters
                    WHERE novel_id = ? AND chapter_number >= ? AND chapter_number <= ?
                    ORDER BY chapter_number ASC
                    """,
                    (novel_id, start, end),
                )
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]
            finally:
                await db.close()
        except Exception as e:
            logger.error(
                f"Failed to get chapters range [{start}, {end}] for novel {novel_id}: {e}"
            )
            return []

    async def get_novel_full_text(self, novel_id: str) -> str:
        """Get all chapters concatenated in order, separated by newlines."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    """
                    SELECT title, content FROM chapters
                    WHERE novel_id = ?
                    ORDER BY chapter_number ASC
                    """,
                    (novel_id,),
                )
                rows = await cursor.fetchall()
                parts = []
                for row in rows:
                    parts.append(f"{row['title']}\n\n{row['content']}")
                return "\n\n".join(parts)
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get full text for novel {novel_id}: {e}")
            return ""

    async def get_chapters_ordered(self, novel_id: str) -> list:
        """Get all chapters as an ordered list of {title, content} dicts."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    """
                    SELECT chapter_number, title, content FROM chapters
                    WHERE novel_id = ?
                    ORDER BY chapter_number ASC
                    """,
                    (novel_id,),
                )
                rows = await cursor.fetchall()
                return [
                    {
                        "chapter_number": row["chapter_number"],
                        "title": row["title"],
                        "content": row["content"],
                    }
                    for row in rows
                ]
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get ordered chapters for novel {novel_id}: {e}")
            return []

    async def get_chapters_by_novel(self, novel_id: str) -> list:
        """EPUB 导出/导入端点按此名取章（曾缺失致库内小说导出 500）；与 ordered 同口径。"""
        return await self.get_chapters_ordered(novel_id)

    async def get_downloaded_chapter_numbers(
        self, novel_id: str, min_chars: int = 0
    ) -> list:
        """
        获取小说已下载章节编号列表。
        若 min_chars > 0，则仅返回正文长度 >= min_chars 的完整章节编号，
        过滤残章（如防盗试读、截断残章），防止它们阻碍后续自愈补全。
        """
        try:
            db = await self._get_connection()
            try:
                if min_chars > 0:
                    cursor = await db.execute(
                        """
                        SELECT chapter_number FROM chapters
                        WHERE novel_id = ? AND length(content) >= ?
                        ORDER BY chapter_number ASC
                        """,
                        (novel_id, min_chars),
                    )
                else:
                    cursor = await db.execute(
                        """
                        SELECT chapter_number FROM chapters
                        WHERE novel_id = ?
                        ORDER BY chapter_number ASC
                        """,
                        (novel_id,),
                    )
                rows = await cursor.fetchall()
                return [row["chapter_number"] for row in rows]
            finally:
                await db.close()
        except Exception as e:
            logger.error(
                f"Failed to get downloaded chapter numbers for novel {novel_id}: {e}"
            )
            return []

    async def get_chapters_list(self, novel_id: str) -> list:
        """
        轻量级章节目录查询：仅返回 chapter_number, title, word_count，不拉取正文。
        用于战略抽样分析流水线的快速扫描阶段。
        """
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute(
                    """
                    SELECT chapter_number, title, word_count
                    FROM chapters
                    WHERE novel_id = ?
                    ORDER BY chapter_number ASC
                    """,
                    (novel_id,),
                )
                rows = await cursor.fetchall()
                return [
                    {
                        "chapter_number": row["chapter_number"],
                        "title": row["title"] or "",
                        "word_count": row["word_count"] or 0,
                    }
                    for row in rows
                ]
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get chapters list for novel {novel_id}: {e}")
            return []

    async def search_fts_chapters(
        self, novel_id: str, keyword: str, limit: int = 10
    ) -> list:
        """
        按小说 ID 过滤的 FTS5 trigram 全文检索。
        返回 [{chapter_number, title, snippet, rank}]，仅包含指定小说的章节。
        用于战略抽样流水线的伏笔逆向追索阶段。
        """
        if not keyword or not keyword.strip():
            return []
        try:
            db = await self._get_connection()
            try:
                safe_query = keyword.replace('"', '""')
                cursor = await db.execute(
                    """
                    SELECT
                        c.chapter_number,
                        c.title,
                        snippet(chapters_fts, 1, '<b>', '</b>', '...', 32) AS snippet,
                        fts.rank
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ? AND c.novel_id = ?
                    ORDER BY fts.rank
                    LIMIT ?
                    """,
                    (f'"{safe_query}"', novel_id, limit),
                )
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]
            finally:
                await db.close()
        except Exception as e:
            logger.error(
                f"FTS search failed for novel {novel_id}, query '{keyword}': {e}"
            )
            return []

    # ─── Search ───────────────────────────────────────────────────────────

    async def search_content(self, query: str, limit: int = 20) -> list:
        """
        FTS5 trigram search across all chapter titles and content.

        Returns list of dicts with: novel_id, chapter_number, title, snippet, rank.
        """
        if not query or not query.strip():
            return []
        try:
            db = await self._get_connection()
            try:
                # Escape double quotes in query for FTS5 safety
                safe_query = query.replace('"', '""')
                cursor = await db.execute(
                    """
                    SELECT
                        c.novel_id,
                        c.chapter_number,
                        c.title,
                        snippet(chapters_fts, 1, '<b>', '</b>', '...', 32) AS snippet,
                        rank
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (f'"{safe_query}"', limit),
                )
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"FTS search failed for query '{query}': {e}")
            return []

    # ─── Stats ────────────────────────────────────────────────────────────

    async def get_stats(self) -> dict:
        """Return database statistics: novel count, chapter count, total words."""
        try:
            db = await self._get_connection()
            try:
                cursor = await db.execute("SELECT COUNT(*) as cnt FROM novels")
                row = await cursor.fetchone()
                novel_count = row["cnt"] if row else 0

                cursor = await db.execute("SELECT COUNT(*) as cnt FROM chapters")
                row = await cursor.fetchone()
                chapter_count = row["cnt"] if row else 0

                cursor = await db.execute(
                    "SELECT COALESCE(SUM(word_count), 0) as total FROM chapters"
                )
                row = await cursor.fetchone()
                total_words = row["total"] if row else 0

                return {
                    "novel_count": novel_count,
                    "chapter_count": chapter_count,
                    "total_words": total_words,
                }
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"Failed to get stats: {e}")
            return {"novel_count": 0, "chapter_count": 0, "total_words": 0}


# ─── Singleton accessor ───────────────────────────────────────────────────

def get_novel_database() -> NovelDatabase:
    """Get the NovelDatabase singleton instance."""
    return NovelDatabase()
