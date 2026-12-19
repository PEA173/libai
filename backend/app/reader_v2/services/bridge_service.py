"""创作数据桥接：将创作软件的小说/章节同步到 AI-Reader 分析库。

幂等设计：
- reader 侧小说 id 固定为 ``bridge-{creative_novel_id}``，重复导入不会产生重复记录；
- 以章节正文 sha256 做增量比对，内容未变的章节跳过，内容变化的章节重置
  analysis_status='pending'（分析页重新分析时会自动覆盖旧分析结果）；
- 创作库中已删除的章节会同步从 reader 库移除。

桥接只写入 novels/chapters 基础数据，不触发 LLM 分析（分析由用户在
分析页发起的分析任务完成）。
"""

import hashlib
import logging

logger = logging.getLogger(__name__)


def reader_novel_id(creative_novel_id: str) -> str:
    """创作小说 id -> reader 库小说 id（确定性映射，支持幂等重导）。"""
    return f"bridge-{creative_novel_id}"


def _content_hash(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


async def _ensure_bridge_tables(conn) -> None:
    """桥接增量比对表（内容 hash 缓存），独立于 AI-Reader 原生 schema。"""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bridge_chapter_hashes (
            reader_novel_id TEXT NOT NULL,
            chapter_num     INTEGER NOT NULL,
            content_hash    TEXT NOT NULL,
            PRIMARY KEY (reader_novel_id, chapter_num)
        )
        """
    )


async def sync_novel_from_creative(creative_novel_id: str, purpose: str | None = None) -> dict:
    """从创作库读取小说+章节，增量同步到 reader 库。返回导入统计。

    purpose: 作品用途标签。creative=创作作品（可自动分析）；
             reference=参考作品（导入的大神书，仅作检索参考，永不自动分析、不消耗模型用量）。
             None（自动同步）= 已有记录保持原用途不覆盖（批2B：原默认 creative
             会把用户标的参考作品在每次保存自动同步时覆盖回去），新建默认 creative。
    """
    from app.reader_v2.db.sqlite_db import get_connection, init_db
    from app.core.database import get_standalone_db

    # reader 表结构自愈（启动钩子已初始化，此处兜底保证直接调用可用）
    await init_db()

    # 1. 读取创作库源数据
    src_db = await get_standalone_db()
    try:
        async with src_db.execute(
            "SELECT id, title, author, description FROM novels WHERE id=?",
            (creative_novel_id,),
        ) as cur:
            novel_row = await cur.fetchone()
        if not novel_row:
            raise ValueError(f"创作库中不存在小说: {creative_novel_id}")
        async with src_db.execute(
            "SELECT id, title, content, chapter_number, word_count FROM chapters "
            "WHERE novel_id=? ORDER BY chapter_number ASC",
            (creative_novel_id,),
        ) as cur:
            chapter_rows = await cur.fetchall()
    finally:
        await src_db.close()

    reader_id = reader_novel_id(creative_novel_id)
    title = novel_row["title"]
    author = (novel_row["author"] or None) if "author" in novel_row.keys() else None
    total_words = sum((row["word_count"] or 0) for row in chapter_rows)

    # 2. 写入 reader 库（单事务，可回滚）
    conn = await get_connection()
    try:
        await _ensure_bridge_tables(conn)

        await conn.execute(
            """
            INSERT INTO novels (id, title, author, file_hash, total_chapters, total_words, is_sample, purpose)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                author = excluded.author,
                total_chapters = excluded.total_chapters,
                total_words = excluded.total_words,
                -- purpose 传 None 时 excluded.purpose 为 NULL，保留已有用途
                purpose = COALESCE(excluded.purpose, novels.purpose),
                updated_at = datetime('now')
            """,
            (reader_id, title, author, f"bridge:{creative_novel_id}", len(chapter_rows), total_words, purpose),  # 新建时 purpose 可为 None，下方回填默认
        )

        source_nums = set()
        imported = updated = skipped = 0
        for row in chapter_rows:
            ch_num = int(row["chapter_number"])
            content = row["content"] or ""
            ch_title = row["title"] or f"第 {ch_num} 章"
            ch_hash = _content_hash(content)
            source_nums.add(ch_num)

            async with conn.execute(
                "SELECT content_hash FROM bridge_chapter_hashes WHERE reader_novel_id=? AND chapter_num=?",
                (reader_id, ch_num),
            ) as cur:
                existing = await cur.fetchone()

            if existing and existing["content_hash"] == ch_hash:
                skipped += 1
                continue

            await conn.execute(
                """
                INSERT INTO chapters (novel_id, chapter_num, volume_num, volume_title,
                                       title, content, word_count, is_excluded)
                VALUES (?, ?, NULL, NULL, ?, ?, ?, 0)
                ON CONFLICT(novel_id, chapter_num) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    word_count = excluded.word_count,
                    analysis_status = 'pending',
                    analyzed_at = NULL
                """,
                (reader_id, ch_num, ch_title, content, row["word_count"] or len(content)),
            )
            await conn.execute(
                """
                INSERT INTO bridge_chapter_hashes (reader_novel_id, chapter_num, content_hash)
                VALUES (?, ?, ?)
                ON CONFLICT(reader_novel_id, chapter_num) DO UPDATE SET
                    content_hash = excluded.content_hash
                """,
                (reader_id, ch_num, ch_hash),
            )
            if existing:
                updated += 1
            else:
                imported += 1

        # 3. 删除创作库中已不存在的章节（含其桥接 hash 记录）
        removed = 0
        async with conn.execute(
            "SELECT chapter_num FROM chapters WHERE novel_id=?", (reader_id,)
        ) as cur:
            reader_chapters = await cur.fetchall()
        for rch in reader_chapters:
            if int(rch["chapter_num"]) not in source_nums:
                await conn.execute(
                    "DELETE FROM chapters WHERE novel_id=? AND chapter_num=?",
                    (reader_id, int(rch["chapter_num"])),
                )
                await conn.execute(
                    "DELETE FROM bridge_chapter_hashes WHERE reader_novel_id=? AND chapter_num=?",
                    (reader_id, int(rch["chapter_num"])),
                )
                removed += 1

        await conn.execute(
            "UPDATE novels SET total_words=?, updated_at=datetime('now') WHERE id=?",
            (total_words, reader_id),
        )
        # 新建且未指定用途 → 默认创作作品；已有用途（参考）不覆盖
        await conn.execute(
            "UPDATE novels SET purpose='creative' WHERE id=? AND (purpose IS NULL OR purpose='')",
            (reader_id,),
        )
        async with conn.execute(
            "SELECT purpose FROM novels WHERE id=?", (reader_id,)
        ) as cur:
            prow = await cur.fetchone()
        effective_purpose = (prow["purpose"] if prow else None) or "creative"
        await conn.commit()
    except Exception:
        await conn.rollback()
        raise
    finally:
        await conn.close()

    logger.info(
        "桥接导入完成 novel=%s reader_id=%s chapters=%d (imported=%d updated=%d skipped=%d removed=%d)",
        creative_novel_id, reader_id, len(chapter_rows), imported, updated, skipped, removed,
    )
    return {
        "reader_novel_id": reader_id,
        "creative_novel_id": creative_novel_id,
        "title": title,
        "author": author,
        "purpose": effective_purpose,
        "total_chapters": len(chapter_rows),
        "total_words": total_words,
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "removed": removed,
    }


async def get_import_status(creative_novel_id: str) -> dict:
    """查询桥接状态：创作库小说是否存在 + 是否已导入 reader 库。"""
    from app.reader_v2.db.sqlite_db import get_connection, init_db
    from app.core.database import get_standalone_db

    await init_db()

    reader_id = reader_novel_id(creative_novel_id)

    # 创作库侧存在性
    src_db = await get_standalone_db()
    try:
        async with src_db.execute(
            "SELECT id, title FROM novels WHERE id=?", (creative_novel_id,)
        ) as cur:
            src = await cur.fetchone()
    finally:
        await src_db.close()
    if not src:
        raise ValueError(f"创作库中不存在小说: {creative_novel_id}")

    conn = await get_connection()
    try:
        async with conn.execute(
            "SELECT id, title, total_chapters, total_words, purpose FROM novels WHERE id=?",
            (reader_id,),
        ) as cur:
            row = await cur.fetchone()
    finally:
        await conn.close()

    if not row:
        return {
            "reader_novel_id": reader_id,
            "creative_novel_id": creative_novel_id,
            "title": src["title"],
            "imported": False,
            "purpose": None,
            "total_chapters": 0,
            "total_words": 0,
        }
    return {
        "reader_novel_id": reader_id,
        "creative_novel_id": creative_novel_id,
        "title": row["title"],
        "imported": True,
        "purpose": row["purpose"],
        "total_chapters": row["total_chapters"],
        "total_words": row["total_words"],
    }