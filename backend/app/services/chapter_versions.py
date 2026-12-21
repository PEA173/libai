"""章节版本（pf_chapter_versions）的唯一读写入口。

为什么只写这一张表（两张版本表的取舍，证据见 docs/章节版本与发布端点.md）：
- novel_revisions 是**整本小说级**的不可变修订链：字段是 novel_id + revision_number，
  且 migration_creation_pipeline.py:1023-1030 建了 BEFORE UPDATE / BEFORE DELETE 触发器，
  任何改删都会被 ABORT —— 它物理上承载不了「已发布」这种可变状态；
- pf_chapter_versions 才是**章节级**版本表（core/database.py:1255），可更新，适合放发布标记。
  此前它全仓没有任何写入方、也没有 HTTP 端点，本模块补上唯一入口。

对外契约（纯函数式，不约束 HTTP 层）：
    ensure_schema(db)                          幂等加列：旧库自愈，可反复调用
    append_version(db, ...)                    追加一版；正文与最新一版逐字节相同则跳过
    list_versions(db, novel_id, chapter_id)    按 version 倒序，**不含正文**
    get_version(db, novel_id, chapter_id, v)   单版详情，含正文
    publish_version(db, ...)                   标记某版已发布（其余版取消标记）
    record_revision_snapshot(...)              改写链路入口：自开连接，**永不抛**
"""
from __future__ import annotations

import html
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.services.knowledge_engine import calculate_notepad_length

logger = logging.getLogger(__name__)

VERSION_TABLE = "pf_chapter_versions"

# 旧库自愈：ALTER TABLE ADD COLUMN 不支持 IF NOT EXISTS，统一先 PRAGMA 再决定是否 ALTER。
_NEW_COLUMNS: Dict[str, tuple] = {
    VERSION_TABLE: (
        ("chapter_id", "TEXT DEFAULT ''"),
        ("source", "TEXT DEFAULT ''"),
        ("revision_id", "TEXT DEFAULT ''"),
        ("word_count", "INTEGER DEFAULT 0"),
        ("published", "INTEGER DEFAULT 0"),
        ("published_at", "TEXT"),
    ),
    # 发布状态落在章节上：published_version 指向被发布的版本号，published_at 是发布时刻。
    "chapters": (
        ("published_at", "TEXT"),
        ("published_version", "INTEGER DEFAULT 0"),
    ),
}

class EmptyChapterVersionError(ValueError):
    """定稿目标版本正文为空（P0-1 空章定稿拦截，API 层翻译成 422）。"""


SOURCE_MANUAL = "manual_save"
SOURCE_REVISION = "revision"


async def ensure_schema(db) -> None:
    """幂等迁移：缺列才 ALTER，已有列不动；表不存在时跳过（不建表，建表归 core/database.py）。"""
    for table, columns in _NEW_COLUMNS.items():
        try:
            cursor = await db.execute(f"PRAGMA table_info({table})")
            existing = {row[1] for row in await cursor.fetchall()}
        except Exception as exc:
            logger.warning(f"[版本] 读取 {table} 列信息失败，跳过迁移: {exc}")
            continue
        if not existing:
            logger.warning(f"[版本] {table} 不存在，跳过迁移")
            continue
        for column, definition in columns:
            if column in existing:
                continue
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                logger.info(f"[版本] 幂等迁移已加列 {table}.{column}")
            except Exception as exc:
                logger.warning(f"[版本] 加列 {table}.{column} 失败: {exc}")
    try:
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_pf_chapter_versions_chapter "
            "ON pf_chapter_versions(novel_id, chapter_id, version_no)"
        )
    except Exception as exc:
        logger.warning(f"[版本] 版本索引创建失败: {exc}")


async def _chapter_no(db, novel_id: str, chapter_id: str) -> int:
    try:
        async with db.execute(
            "SELECT chapter_number FROM chapters WHERE id=? AND novel_id=?", (chapter_id, novel_id)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0] or 0) if row else 0
    except Exception as exc:
        logger.warning(f"[版本] 读取章节号失败 novel={novel_id} ch={chapter_id}: {exc}")
        return 0


async def append_version(
    db,
    *,
    novel_id: str,
    chapter_id: str,
    content: str,
    source: str = SOURCE_MANUAL,
    revision_id: str = "",
    skip_if_same: bool = True,
) -> Optional[int]:
    """追加一版，返回新版本号；正文与最新一版完全相同则跳过并返回 None。"""
    await ensure_schema(db)
    text = content or ""
    word_count = calculate_notepad_length(text) if text else 0

    async with db.execute(
        f"""SELECT version_no, content FROM {VERSION_TABLE}
            WHERE novel_id=? AND chapter_id=? ORDER BY version_no DESC LIMIT 1""",
        (novel_id, chapter_id),
    ) as cursor:
        last = await cursor.fetchone()

    if last is not None and skip_if_same and (last[1] or "") == text:
        logger.info(f"[版本] 正文与 v{last[0]} 相同，不新增版本 novel={novel_id} ch={chapter_id}")
        return None

    version_no = (int(last[0] or 0) + 1) if last is not None else 1
    await db.execute(
        f"""INSERT INTO {VERSION_TABLE}
            (novel_id, chapter_no, chapter_id, version_no, content, source, revision_id,
             word_count, published, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
        (
            novel_id,
            await _chapter_no(db, novel_id, chapter_id),
            chapter_id,
            version_no,
            text,
            source,
            revision_id,
            word_count,
            datetime.now().isoformat(),
        ),
    )
    return version_no


async def annotate_latest_version(
    db, *, novel_id: str, chapter_id: str, note: str
) -> Optional[int]:
    """正文未变时把手动备注写到最新版本上，返回其版本号（无版本返回 None）。

    自动保存留的版本 source 是 manual_save；作者手动标记的备注更有信息量，
    覆盖之。备注为空/默认「手动快照」时不覆盖已有来源说明。
    """
    await ensure_schema(db)
    async with db.execute(
        f"""SELECT version_no, source FROM {VERSION_TABLE}
            WHERE novel_id=? AND chapter_id=? ORDER BY version_no DESC LIMIT 1""",
        (novel_id, chapter_id),
    ) as cursor:
        last = await cursor.fetchone()
    if last is None:
        return None
    if note and note != "手动快照" and (last[1] or "") != note:
        await db.execute(
            f"UPDATE {VERSION_TABLE} SET source=? WHERE novel_id=? AND chapter_id=? AND version_no=?",
            (note, novel_id, chapter_id, int(last[0])),
        )
    return int(last[0])


async def list_versions(db, novel_id: str, chapter_id: str) -> List[Dict[str, Any]]:
    """版本摘要列表（按 version 倒序），**不返回正文**：避免正文全文把响应撑大。"""
    await ensure_schema(db)
    async with db.execute(
        f"""SELECT version_no, created_at, word_count, source, published FROM {VERSION_TABLE}
            WHERE novel_id=? AND chapter_id=? ORDER BY version_no DESC""",
        (novel_id, chapter_id),
    ) as cursor:
        rows = await cursor.fetchall()
    return [
        {
            "version": int(row[0] or 0),
            "created_at": row[1] or "",
            "word_count": int(row[2] or 0),
            "source": row[3] or "",
            "published": bool(row[4]),
        }
        for row in rows
    ]


async def get_version(db, novel_id: str, chapter_id: str, version: int) -> Optional[Dict[str, Any]]:
    """单版详情（含正文）；不存在返回 None。"""
    await ensure_schema(db)
    async with db.execute(
        f"""SELECT version_no, content, created_at, word_count, source, published,
                   published_at, revision_id FROM {VERSION_TABLE}
            WHERE novel_id=? AND chapter_id=? AND version_no=?""",
        (novel_id, chapter_id, version),
    ) as cursor:
        row = await cursor.fetchone()
        names = [desc[0] for desc in cursor.description]
    if row is None:
        return None
    data = dict(zip(names, row))
    data["version"] = int(data.pop("version_no") or 0)
    data["word_count"] = int(data.get("word_count") or 0)
    data["published"] = bool(data.get("published"))
    data["content"] = data.get("content") or ""
    data["source"] = data.get("source") or ""
    data["revision_id"] = data.get("revision_id") or ""
    data["created_at"] = data.get("created_at") or ""
    return data


async def latest_version_no(db, novel_id: str, chapter_id: str) -> Optional[int]:
    await ensure_schema(db)
    async with db.execute(
        f"SELECT MAX(version_no) FROM {VERSION_TABLE} WHERE novel_id=? AND chapter_id=?",
        (novel_id, chapter_id),
    ) as cursor:
        row = await cursor.fetchone()
    value = row[0] if row else None
    return int(value) if value else None


async def publish_version(db, novel_id: str, chapter_id: str, version: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """发布某版：该版 published=1 + published_at，同章其余版取消标记，章节记 published_version。

    版本不存在返回 None（由 API 层翻译成 404）。
    目标版本正文为空抛 EmptyChapterVersionError（P0-1：空章不许定稿，
    前端拦截之外后端再挡一道，防绕过界面直接调端点）。
    """
    await ensure_schema(db)
    if version is None and await latest_version_no(db, novel_id, chapter_id) is None:
        # 建章/导入直接落正文、从未 PUT 编辑过的章没有任何版本行，旧实现
        # 直接 404「版本不存在」，界面只说请稍后再试、重试永远好不了
        # （编辑器严查 106 章副本第1章实测）。无版本时先把当前正文补记
        # 一版再定；已有版本时维持「定最新版」旧语义，空章仍拦。
        async with db.execute(
            "SELECT content FROM chapters WHERE id=? AND novel_id=?",
            (chapter_id, novel_id),
        ) as cursor:
            crow = await cursor.fetchone()
        current = (crow[0] or "") if crow else ""
        if calculate_notepad_length(html.unescape(current)) <= 0:
            raise EmptyChapterVersionError("正文为空，不能标记定稿")
        await append_version(
            db, novel_id=novel_id, chapter_id=chapter_id,
            content=current, source="定稿",
        )
    target = version if version is not None else await latest_version_no(db, novel_id, chapter_id)
    if target is None:
        return None

    async with db.execute(
        f"""SELECT version_no, published_at, content FROM {VERSION_TABLE}
            WHERE novel_id=? AND chapter_id=? AND version_no=?""",
        (novel_id, chapter_id, target),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    if calculate_notepad_length(html.unescape(row[2] or "")) <= 0:
        raise EmptyChapterVersionError("正文为空，不能标记定稿")

    now = datetime.now().isoformat()
    # 一章只能有一个「已发布」版本：先全撤，再标目标版。
    await db.execute(
        f"UPDATE {VERSION_TABLE} SET published=0 WHERE novel_id=? AND chapter_id=?",
        (novel_id, chapter_id),
    )
    await db.execute(
        f"UPDATE {VERSION_TABLE} SET published=1, published_at=? "
        f"WHERE novel_id=? AND chapter_id=? AND version_no=?",
        (now, novel_id, chapter_id, target),
    )
    try:
        await db.execute(
            "UPDATE chapters SET published_at=?, published_version=? WHERE id=? AND novel_id=?",
            (now, target, chapter_id, novel_id),
        )
    except Exception as exc:
        # 章节表缺列时整条发布仍然成立（版本行已落标记），只记日志。
        logger.error(f"[版本] 章节发布指针写入失败 novel={novel_id} ch={chapter_id}: {exc}")
    return {"version": int(target), "published_version": int(target), "published_at": now}


async def _open_db():
    from app.core.database import get_standalone_db

    return await get_standalone_db()


async def record_revision_snapshot(
    novel_id: Optional[str],
    chapter_id: Optional[str],
    content: Optional[str],
    revision_id: str = "",
    db=None,
) -> Optional[int]:
    """改写链路写入版本快照。

    **永不抛**：改写本身已经成功，版本记录是附带资产，丢一行不能把改写结果废掉。
    """
    if not novel_id or not chapter_id or not content:
        return None
    own_connection = db is None
    connection = db
    try:
        if own_connection:
            connection = await _open_db()
        return await append_version(
            connection,
            novel_id=str(novel_id),
            chapter_id=str(chapter_id),
            content=content,
            source=SOURCE_REVISION,
            revision_id=revision_id or "",
        )
    except Exception as exc:
        logger.error(f"[版本] 改写快照写入失败（不影响改写结果）novel={novel_id} ch={chapter_id}: {exc}")
        return None
    finally:
        if own_connection and connection is not None:
            try:
                await connection.close()
            except Exception as exc:
                logger.warning(f"[版本] 版本库连接关闭失败: {exc}")
