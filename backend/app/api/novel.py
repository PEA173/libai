"""
梨最好食小说创作软件 - 小说API路由
提供小说和章节的增删改查功能
"""

import asyncio
import json
import os
import re
import shutil
import logging
from datetime import datetime
from fastapi import APIRouter, HTTPException, UploadFile, File, BackgroundTasks, Query, Depends
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from app.services.knowledge_engine import calculate_notepad_length
from app.services import chapter_versions
from app.services.pinyin_search import is_latin_query, pinyin_match
from app.core.prompt_registry import get_prompt
from app.middleware.auth import require_destructive_auth

logger = logging.getLogger(__name__)


def safe_json_loads(value: str, default=None):
    """安全的 JSON 解析，失败时返回默认值"""
    if not value:
        return default
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning(f"[JSON回退] 解析失败，使用默认值: {e}, 原始值: {value[:100] if isinstance(value, str) else value}")
        return default


class BatchDeleteRequest(BaseModel):
    """批量删除请求体；空集合直接拒绝，避免无意义事务与误导文案。"""
    novel_ids: List[str] = Field(..., min_length=1)

from app.core.config import settings
import aiosqlite

UPLOAD_DIR = settings.data_path / "uploads"

router = APIRouter(prefix="/novel", tags=["小说管理"])


# ---------- 数据库连接 ----------

async def get_db() -> aiosqlite.Connection:
    """
    获取数据库连接（v9.8 统一使用 database.get_standalone_db）
    确保 WAL 模式 + busy_timeout + 正确的事务控制
    """
    from app.core.database import get_standalone_db
    return await get_standalone_db()


async def _retry_on_db_locked(operation, retries=15, base_delay=0.05):
    """SQLite WAL 提交窗口存在瞬时 SQLITE_BUSY（并发写库时不调用 busy handler），重试规避。"""
    last_exc = None
    for attempt in range(retries):
        try:
            return await operation()
        except aiosqlite.OperationalError as e:
            last_exc = e
            if "locked" not in str(e).lower() or attempt == retries - 1:
                raise
            await asyncio.sleep(base_delay * (attempt + 1))
    raise last_exc


# ---------- 请求/响应模型 ----------

class CreateNovelRequest(BaseModel):
    id: Optional[str] = None
    title: str
    description: Optional[str] = ""
    genre: Optional[str] = ""
    tags: Optional[List[str]] = []
    author: Optional[str] = ""


class UpdateNovelRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    genre: Optional[str] = None
    tags: Optional[List[str]] = None
    status: Optional[str] = None
    word_count: Optional[int] = None
    author: Optional[str] = None


class FromIncubationRequest(BaseModel):
    """孵化项目落地为正式作品：基础信息 + 孵化成果（各阶段字段 → 角色/世界观/大纲/创作规范）"""
    title: str
    description: Optional[str] = ""
    author: Optional[str] = ""
    cover_url: Optional[str] = ""
    genre: Optional[str] = ""
    tags: Optional[List[str]] = []
    # 来源追踪：孵化项目 id（前端 IndexedDB project_id），落 novels.source_incubation_id
    source_incubation_id: Optional[str] = ""
    # 孵化 Final ID（不可变 final 记录），落 novels.source_incubation_final_id
    source_incubation_final_id: Optional[str] = ""
    # 作品定位（孵化蓝图）
    one_liner: Optional[str] = ""
    selling_point: Optional[str] = ""
    story_core: Optional[str] = ""
    target_reader: Optional[str] = ""
    # 商业诊断核心结论（TitlePanel/IntroPanel 采纳后的 rating/advice，供定位沉淀）
    diagnosis_summary: Optional[str] = ""
    # 各阶段孵化成果（fields 型）
    world_fields: Optional[Dict[str, str]] = {}
    gold_finger_fields: Optional[Dict[str, str]] = {}
    characters_fields: Optional[Dict[str, str]] = {}
    outline_fields: Optional[Dict[str, str]] = {}
    # 创作来源资料（沉淀到素材库）
    source_texts: Optional[List[str]] = []
    # 幂等键（防止重复创建）
    idempotency_key: Optional[str] = ""
    # 短篇成稿送编辑器：导语/分节正文逐节落为章节（空=长篇口径，只建空白第一章）。
    # 此前短篇转正式作品只剩空第一章，成稿正文不进编辑器，用户只能手动搬。
    draft_chapters: Optional[List[Dict[str, str]]] = []


class CreateChapterRequest(BaseModel):
    id: Optional[str] = None
    title: str
    content: Optional[str] = ""
    chapter_number: Optional[int] = None


class UpdateChapterRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    status: Optional[str] = None
    chapter_number: Optional[int] = None
    # 乐观并发：编辑器打开/上次保存成功时服务端 updated_at。带了且与库里
    # 不一致、正文又不同 ⇒ 409，不静默覆盖另一个窗口的改动。不带=旧行为。
    base_updated_at: Optional[str] = None


class ReorderChaptersRequest(BaseModel):
    """批量重排：按给定 id 顺序把 chapter_number 写成 1..N（单事务）。"""
    chapter_ids: List[str] = Field(..., min_length=1)


# ---------- 路由 ----------

@router.get("/global-search")
async def global_search_workspace(
    q: str = Query(..., min_length=1, max_length=100, description="全站搜索关键词"),
    limit: int = Query(8, ge=1, le=30, description="每类最大返回数"),
):
    """全站综合搜索：跨作品检索作品、章节全文(FTS5/LIKE)、角色、伏笔与世界观设定。"""
    kw = (q or "").strip()
    if not kw:
        return {"code": 0, "data": {"novels": [], "chapters": [], "characters": [], "foreshadowings": [], "world_settings": []}}
    like_kw = f"%{kw}%"
    db = await get_db()
    novels_out: list[dict] = []
    chapters_out: list[dict] = []
    characters_out: list[dict] = []
    foreshadowings_out: list[dict] = []
    world_out: list[dict] = []

    # 1. 作品
    try:
        async with db.execute(
            """
            SELECT id, title, genre, description, status
            FROM novels
            WHERE title LIKE ? OR genre LIKE ? OR description LIKE ?
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (like_kw, like_kw, like_kw, limit),
        ) as cur:
            for row in await cur.fetchall():
                novels_out.append({
                    "id": str(row[0]),
                    "title": row[1] or "",
                    "genre": row[2] or "",
                    "description": (row[3] or "")[:120],
                    "status": row[4] or "",
                })
    except Exception as exc:
        logger.debug("[GlobalSearch] novels query skipped: %s", exc)

    # 2. 章节全文（优先 FTS5，回退 LIKE）
    try:
        fts_ok = False
        if len(kw) >= 2:
            try:
                async with db.execute(
                    """
                    SELECT c.id, c.novel_id, COALESCE(n.title, '') as novel_title,
                           c.title, c.chapter_number,
                           snippet(chapters_fts, 1, '', '', '…', 36) as snippet
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    LEFT JOIN novels n ON n.id = c.novel_id
                    WHERE chapters_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (kw, limit),
                ) as cur:
                    rows = await cur.fetchall()
                for row in rows:
                    chapters_out.append({
                        "id": str(row[0]),
                        "novel_id": str(row[1]),
                        "novel_title": row[2] or "",
                        "title": row[3] or f"第{row[4]}章",
                        "chapter_number": row[4],
                        "snippet": (row[5] or "")[:120],
                    })
                fts_ok = len(chapters_out) > 0
            except Exception as exc:
                logger.debug("[GlobalSearch] FTS5 chapter search fallback to LIKE: %s", exc)
        if not fts_ok:
            async with db.execute(
                """
                SELECT c.id, c.novel_id, COALESCE(n.title, '') as novel_title,
                       c.title, c.chapter_number, substr(COALESCE(c.content, ''), 1, 120)
                FROM chapters c
                LEFT JOIN novels n ON n.id = c.novel_id
                WHERE c.title LIKE ? OR c.content LIKE ?
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (like_kw, like_kw, limit),
            ) as cur:
                for row in await cur.fetchall():
                    chapters_out.append({
                        "id": str(row[0]),
                        "novel_id": str(row[1]),
                        "novel_title": row[2] or "",
                        "title": row[3] or f"第{row[4]}章",
                        "chapter_number": row[4],
                        "snippet": (row[5] or "").replace("\n", " ")[:120],
                    })
    except Exception as exc:
        logger.debug("[GlobalSearch] chapters query skipped: %s", exc)

    # 3. 角色设定
    try:
        async with db.execute(
            """
            SELECT ch.id, ch.novel_id, COALESCE(n.title, '') as novel_title,
                   ch.name, COALESCE(ch.role, ''), COALESCE(ch.personality, '')
            FROM characters ch
            LEFT JOIN novels n ON n.id = ch.novel_id
            WHERE ch.name LIKE ? OR ch.personality LIKE ? OR ch.background LIKE ?
            LIMIT ?
            """,
            (like_kw, like_kw, like_kw, limit),
        ) as cur:
            for row in await cur.fetchall():
                characters_out.append({
                    "id": str(row[0]),
                    "novel_id": str(row[1]),
                    "novel_title": row[2] or "",
                    "name": row[3] or "",
                    "role": row[4] or "",
                    "snippet": (row[5] or "")[:100],
                })
    except Exception as exc:
        logger.debug("[GlobalSearch] characters query skipped: %s", exc)

    # 4. 伏笔
    try:
        async with db.execute(
            """
            SELECT f.id, f.novel_id, COALESCE(n.title, '') as novel_title,
                   f.title, COALESCE(f.content, ''), COALESCE(f.status, '')
            FROM foreshadowings f
            LEFT JOIN novels n ON n.id = f.novel_id
            WHERE f.title LIKE ? OR f.content LIKE ?
            LIMIT ?
            """,
            (like_kw, like_kw, limit),
        ) as cur:
            for row in await cur.fetchall():
                foreshadowings_out.append({
                    "id": str(row[0]),
                    "novel_id": str(row[1]),
                    "novel_title": row[2] or "",
                    "title": row[3] or "",
                    "snippet": (row[4] or "")[:100],
                    "status": row[5] or "",
                })
    except Exception as exc:
        logger.debug("[GlobalSearch] foreshadowings query skipped: %s", exc)

    # 5. 世界观设定
    try:
        async with db.execute(
            """
            SELECT w.id, w.novel_id, COALESCE(n.title, '') as novel_title,
                   w.title, COALESCE(w.category, ''), COALESCE(w.content, '')
            FROM world_settings w
            LEFT JOIN novels n ON n.id = w.novel_id
            WHERE w.title LIKE ? OR w.content LIKE ? OR w.category LIKE ?
            LIMIT ?
            """,
            (like_kw, like_kw, like_kw, limit),
        ) as cur:
            for row in await cur.fetchall():
                world_out.append({
                    "id": str(row[0]),
                    "novel_id": str(row[1]),
                    "novel_title": row[2] or "",
                    "title": row[3] or "",
                    "category": row[4] or "",
                    "snippet": (row[5] or "")[:100],
                })
    except Exception as exc:
        logger.debug("[GlobalSearch] world_settings query skipped: %s", exc)

    # 6. 拼音补充（2026-12-22）：拉丁字母查询时按标题拼音再扫一遍合并
    #    （书名/章名/人物名/伏笔标题/世界观标题；正文不跑拼音防卡）
    if is_latin_query(kw):
        scans = [
            ("SELECT id, title, genre, description, status FROM novels ORDER BY updated_at DESC LIMIT 2000",
             novels_out, lambda r: {"id": str(r[0]), "title": r[1] or "", "genre": r[2] or "",
                                    "description": (r[3] or "")[:120], "status": r[4] or ""}, 1),
            ("SELECT c.id, c.novel_id, COALESCE(n.title,''), c.title, c.chapter_number FROM chapters c "
             "LEFT JOIN novels n ON n.id=c.novel_id ORDER BY c.updated_at DESC LIMIT 5000",
             chapters_out, lambda r: {"id": str(r[0]), "novel_id": str(r[1]), "novel_title": r[2] or "",
                                      "title": r[3] or f"第{r[4]}章", "chapter_number": r[4], "snippet": ""}, 3),
            ("SELECT ch.id, ch.novel_id, COALESCE(n.title,''), ch.name, COALESCE(ch.role,'') FROM characters ch "
             "LEFT JOIN novels n ON n.id=ch.novel_id LIMIT 5000",
             characters_out, lambda r: {"id": str(r[0]), "novel_id": str(r[1]), "novel_title": r[2] or "",
                                        "name": r[3] or "", "role": r[4] or "", "snippet": ""}, 3),
            ("SELECT f.id, f.novel_id, COALESCE(n.title,''), f.title, COALESCE(f.status,'') FROM foreshadowings f "
             "LEFT JOIN novels n ON n.id=f.novel_id LIMIT 5000",
             foreshadowings_out, lambda r: {"id": str(r[0]), "novel_id": str(r[1]), "novel_title": r[2] or "",
                                            "title": r[3] or "", "snippet": "", "status": r[4] or ""}, 3),
            ("SELECT w.id, w.novel_id, COALESCE(n.title,''), w.title, COALESCE(w.category,'') FROM world_settings w "
             "LEFT JOIN novels n ON n.id=w.novel_id LIMIT 5000",
             world_out, lambda r: {"id": str(r[0]), "novel_id": str(r[1]), "novel_title": r[2] or "",
                                   "title": r[3] or "", "category": r[4] or "", "snippet": ""}, 3),
        ]
        for sql, out_list, make, title_idx in scans:
            if len(out_list) >= limit:
                continue
            try:
                seen = {x["id"] for x in out_list}
                async with db.execute(sql) as cur:
                    for row in await cur.fetchall():
                        if len(out_list) >= limit:
                            break
                        if str(row[0]) in seen:
                            continue
                        if pinyin_match(row[title_idx] or "", kw):
                            out_list.append(make(row))
                            seen.add(str(row[0]))
            except Exception as exc:
                logger.debug("[GlobalSearch] pinyin scan skipped: %s", exc)

    return {
        "code": 0,
        "message": "success",
        "data": {
            "query": kw,
            "novels": novels_out,
            "chapters": chapters_out,
            "characters": characters_out,
            "foreshadowings": foreshadowings_out,
            "world_settings": world_out,
        },
    }


@router.get("/list")
async def get_novel_list(status: Optional[str] = None):
    """获取小说列表"""
    db = await get_db()
    try:
        # 使用 LEFT JOIN 一次性获取章节数与聚合字数，避免 N+1 查询与字数脱节
        if status:
            query = """
                SELECT n.*, COALESCE(c.cnt, 0) as chapter_count, COALESCE(c.total_words, 0) as total_words
                FROM novels n
                LEFT JOIN (SELECT novel_id, COUNT(*) as cnt, SUM(COALESCE(word_count, 0)) as total_words FROM chapters GROUP BY novel_id) c
                ON n.id = c.novel_id
                WHERE n.status=?
                ORDER BY n.updated_at DESC
            """
            async with db.execute(query, (status,)) as cursor:
                rows = await cursor.fetchall()
        else:
            query = """
                SELECT n.*, COALESCE(c.cnt, 0) as chapter_count, COALESCE(c.total_words, 0) as total_words
                FROM novels n
                LEFT JOIN (SELECT novel_id, COUNT(*) as cnt, SUM(COALESCE(word_count, 0)) as total_words FROM chapters GROUP BY novel_id) c
                ON n.id = c.novel_id
                ORDER BY n.updated_at DESC
            """
            async with db.execute(query) as cursor:
                rows = await cursor.fetchall()

        novels = []
        errors = []
        for idx, row in enumerate(rows):
            try:
                aggregated_words = row["total_words"] if "total_words" in row.keys() else 0
                novel_id = row[0]

                # 封面自愈逻辑：优先检查磁盘实际存在文件，其次兜底使用 DB 中的 cover_url
                cover_url = None
                if UPLOAD_DIR.exists():
                    for ext in ('jpg', 'jpeg', 'png', 'webp'):
                        cover_path = UPLOAD_DIR / f"cover_{novel_id}.{ext}"
                        if cover_path.exists():
                            cover_url = f"/api/uploads/cover_{novel_id}.{ext}"
                            break
                if not cover_url and "cover_url" in row.keys() and row["cover_url"]:
                    cover_url = row["cover_url"]
                    if cover_url and not cover_url.startswith(("/api/", "http://", "https://", "data:")):
                        cover_url = f"/api{cover_url}"

                novel = {
                    "id": row[0],
                    "title": row[1],
                    "description": row[2],
                    "genre": row[3],
                    "tags": safe_json_loads(row[4], []),
                    "status": row[5],
                    "word_count": aggregated_words if aggregated_words > 0 else (row[6] or 0),
                    "chapter_count": row["chapter_count"] if "chapter_count" in row.keys() else 0,
                    "author": row[7] or "",
                    "created_at": row[8],
                    "updated_at": row[9],
                    "platform": row[10] if len(row) > 10 else "",
                    "source_platform": row[11] if len(row) > 11 else "",
                    "source_book_id": row[12] if len(row) > 12 else "",
                    "cover_url": cover_url,
                }
                novels.append(novel)
            except Exception as e:
                logger.error(f"[防崩解析] 第 {idx} 条记录(ID={row[0] if len(row) > 0 else 'unknown'})转换失败: {e}")
                errors.append({"index": idx, "error": str(e)})

        if errors:
            logger.warning(f"[防崩解析] 共跳过 {len(errors)} 条异常记录，返回 {len(novels)} 条正常记录")

        return {"code": 0, "message": "success", "data": {"novels": novels, "total": len(novels), "errors": errors}}
    finally:
        await db.close()


@router.post("/create")
async def create_novel(request: CreateNovelRequest, mode: str = Query("full", description="创建模式: full=完整(3角色5世界) minimal=极简(1角色1世界)")):
    """创建小说（含项目模板自动初始化） P1-002 支持极简模式"""
    db = await get_db()
    try:
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        now = datetime.now().isoformat()
        tags_json = json.dumps(request.tags, ensure_ascii=False)
        novel_id = request.id or str(int(datetime.now().timestamp() * 1000))
        cursor = await _retry_on_db_locked(
            lambda: db.execute(
                """INSERT INTO novels (id, title, description, genre, tags, status, word_count, created_at, updated_at, author)
                   VALUES (?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?)""",
                (novel_id, request.title, request.description, request.genre, tags_json, now, now, request.author or "")
            )
        )

        # 项目模板初始化：根据题材自动创建角色/世界观/第一章 P1-002 极简模式
        is_minimal = (mode == "minimal")
        template_result = await _init_project_templates(db, novel_id, request.title, request.genre or "", minimal=is_minimal)

        await _retry_on_db_locked(lambda: db.execute("COMMIT"))

        # per-novel world_model.db 初始化（断点2 修复：小说创建即建库建表，
        # 避免后续被 sqlite3.connect 空建导致 no such table）
        # 放在事务提交后以独立线程执行，避免独占 novels.db 写锁阻塞并发
        try:
            from app.world_model.init_db import init_world_model_db

            await asyncio.to_thread(init_world_model_db, novel_id, request.title)
        except Exception as e:
            logger.warning(f"[world_model] 初始化失败（不影响小说创建）: {e}")

        return {
            "code": 0, "message": "success",
            "data": {
                "id": novel_id,
                "title": request.title,
                "description": request.description,
                "genre": request.genre,
                "tags": request.tags,
                "status": "draft",
                "word_count": 0,
                "author": request.author or "",
                "created_at": now,
                "updated_at": now,
                "templates": template_result,
            }
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"创建小说失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


def _inherit_incubation_memory(request: "FromIncubationRequest", novel_id: str) -> dict:
    """孵化/熔炼记忆改挂正式作品。source 可能是 project id 或熔炼 session id，
    两种归属都试（命不中的为 0）。失败只记日志，不影响建书结果。"""
    from app.core.memory_scope import inherit_memory_scope

    total = {"episodes": 0, "curated": 0, "errors": []}
    src = (request.source_incubation_id or "").strip()
    if not src or not novel_id:
        return total
    for prefix in ("project", "fusion"):
        try:
            got = inherit_memory_scope(f"{prefix}:{src}", f"novel:{novel_id}")
            total["episodes"] += got.get("episodes", 0)
            total["curated"] += got.get("curated", 0)
            total["errors"].extend(got.get("errors", []))
        except Exception as exc:  # noqa: BLE001
            total["errors"].append(str(exc))
    if total["episodes"] or total["curated"] or total["errors"]:
        logger.info("[NovelAPI] 记忆转化继承 %s -> novel:%s %s", src, novel_id, total)
    return total


_from_incubation_lock = asyncio.Lock()


@router.post("/from-incubation")
async def create_novel_from_incubation(request: FromIncubationRequest):
    # 幂等竞态：并发连点/跨入口同时创建时，事务外查重会双双落库。
    # 单进程锁串行化 + 唯一索引兜底 + 事务内复查，三层一起才算修好。
    async with _from_incubation_lock:
        return await _create_novel_from_incubation_locked(request)


async def _create_novel_from_incubation_locked(request: FromIncubationRequest):
    """
    孵化项目落地为正式作品（V22.20：孵化完成 → 创建小说闭环）。

    一个事务内完成：
    1. novels 基础行（书名/简介/分类/标签 + 卖点/目标读者/作品定位/来源孵化项目）
    2. 世界观九项 + 金手指 → world_settings（创作中心世界观面板可见）
    3. 主角/成长弧 → characters（创作中心人物面板可见）；配角/反派/行为逻辑结构化写入
    4. 主线大纲 → outlines（创作中心大纲面板可见）
    5. 作品定位（卖点/故事核心/一句话/目标读者 + 商业诊断结论）→ novels.positioning + world_settings「作品定位」
    6. 第一章空白章节（写作入口）
    7. 孵化成果 → world_model.db 实体化（角色/金手指/世界观/大纲），进入章节生成 AI 上下文（三中心血缘）
    """
    db = await get_db()
    try:
        # 唯一索引兜底（已有重复行时建索引会失败，记日志不阻断，靠锁+复查）
        try:
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_novels_source_incubation "
                "ON novels(source_incubation_id) WHERE source_incubation_id <> ''"
            )
            await db.commit()
        except Exception as _idx_err:
            logger.warning("[NovelAPI] source_incubation 唯一索引未建成（可能已有重复行）: %s", _idx_err)
        # 门禁后备：书名/简介为空不落正式作品（前端门禁之外再拦一道）
        if not (request.title or "").strip() or not (request.description or "").strip():
            from fastapi import HTTPException as _HE
            raise _HE(status_code=422, detail="书名与简介未填写完整，不能创建正式作品：请先在孵化第 1 步补齐并过质量门。")
        # 幂等检查：若提供了 source_incubation_final_id 或 source_incubation_id（批次 S 放宽），
        # 且数据库中已存在对应作品，直接返回已有作品，防止重试/连点创建重复小说
        existing_row = None
        if (request.source_incubation_final_id or "").strip():
            async with db.execute(
                "SELECT id, title, description, genre, tags, status, word_count, created_at, updated_at FROM novels WHERE source_incubation_final_id = ? LIMIT 1",
                (request.source_incubation_final_id.strip(),),
            ) as cur:
                existing_row = await cur.fetchone()
        elif (request.source_incubation_id or "").strip():
            # 批次 S / P0-3：一个孵化项目只对应一本正式作品。
            # 旧版前端不传 idempotency_key，仅凭 source_incubation_id 也要复用已有作品，
            # 否则连点/重试/跨入口（工作区与蓝图 Dock）会各自落一本空壳。
            async with db.execute(
                "SELECT id, title, description, genre, tags, status, word_count, created_at, updated_at FROM novels WHERE source_incubation_id = ? LIMIT 1",
                (request.source_incubation_id.strip(),),
            ) as cur:
                existing_row = await cur.fetchone()
        if existing_row is not None:
            # 幂等重试也补记忆继承：上次建书成功但改挂失败时，这里补上
            _inherit_incubation_memory(request, str(existing_row[0]))
            return {
                "code": 0,
                "message": "success",
                "data": {
                    "id": existing_row[0],
                    "title": existing_row[1],
                    "description": existing_row[2] or "",
                    "genre": existing_row[3] or "",
                    "tags": safe_json_loads(existing_row[4], []),
                    "status": existing_row[5] or "draft",
                    "word_count": existing_row[6] or 0,
                    "created_at": existing_row[7],
                    "updated_at": existing_row[8],
                    "idempotent_reused": True,
                },
            }

        # 批次 S / P0-3：空白孵化项目不得落成正式作品。
        # 现场：两个 project 的 blueprint.title/intro 全空、stages 空、status=completed_linked，
        # 转成书后是两本 0 字、无简介、各 1 空章的《新建孵化项目》空壳。
        # 只在「默认名 + 没有任何孵化成果 + 没有任何创作资料」时拦截；
        # 用户填了其中任一项（哪怕只写了简介）就正常创建，不阻断先建后写的习惯。
        def _has_text(value: object) -> bool:
            return isinstance(value, str) and bool(value.strip())

        stage_buckets = (
            request.world_fields, request.gold_finger_fields,
            request.characters_fields, request.outline_fields,
        )
        any_stage_content = any(
            _has_text(v)
            for bucket in stage_buckets
            for v in (bucket or {}).values()
        )
        any_positioning = any(
            _has_text(v)
            for v in (
                request.description, request.one_liner, request.selling_point,
                request.story_core, request.target_reader, request.diagnosis_summary,
            )
        )
        any_source = any(_has_text(v) for v in (request.source_texts or []))
        draft_chapters = [
            {"title": str(c.get("title") or "").strip()[:80],
             "content": str(c.get("content") or "").strip()}
            for c in (request.draft_chapters or [])
            if isinstance(c, dict) and str(c.get("content") or "").strip()
        ][:60]
        any_source = any_source or bool(draft_chapters)
        is_default_title = (request.title or "").strip() in ("", "新建孵化项目", "未命名作品")
        if is_default_title and not any_stage_content and not any_positioning and not any_source:
            # 不在此局部 import HTTPException：会让它变成函数局部变量，
            # 外层 except HTTPException 在未走到这里时 UnboundLocalError
            raise HTTPException(
                status_code=422,
                detail="孵化项目还没有可落地的内容：请先完成书名、简介或任一阶段（世界观/金手指/人设/大纲），再转为正式作品。",
            )

        await db.execute("BEGIN")
        now = datetime.now().isoformat()
        tags_json = json.dumps(request.tags or [], ensure_ascii=False)
        novel_id = str(int(datetime.now().timestamp() * 1000))
        # 作品定位（卖点/故事核心/一句话/目标读者/商业诊断结论）
        positioning_lines = []
        if request.selling_point:
            positioning_lines.append(f"核心卖点：{request.selling_point}")
        if request.story_core:
            positioning_lines.append(f"故事核心：{request.story_core}")
        if request.one_liner:
            positioning_lines.append(f"一句话概念：{request.one_liner}")
        if request.target_reader:
            positioning_lines.append(f"目标读者：{request.target_reader}")
        if request.diagnosis_summary:
            positioning_lines.append(f"商业诊断：{request.diagnosis_summary}")
        positioning = "\n".join(positioning_lines)
        await db.execute(
            """INSERT INTO novels (id, title, description, genre, tags, status, word_count, created_at, updated_at,
                                  author, selling_point, target_reader, positioning, source_incubation_id, source_incubation_final_id)
                 VALUES (?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, request.title, request.description or "", request.genre or "", tags_json, now, now,
             (request.author or "").strip(), request.selling_point or "", request.target_reader or "", positioning, request.source_incubation_id or "", request.source_incubation_final_id or "")
        )
        if (request.cover_url or "").strip():
            try:
                await db.execute(
                    "UPDATE novels SET cover_url = ? WHERE id = ?",
                    (request.cover_url.strip(), novel_id),
                )
            except Exception as _cov_err:
                logger.debug("[NovelAPI] cover_url update skipped: %s", _cov_err)

        summary = {"world_settings": 0, "characters": 0, "outlines": 0, "first_chapter": False}

        world_rows: List[tuple] = []

        def _collect_world(category: str, name: str, description: str) -> None:
            if description and description.strip():
                world_rows.append((category, name, description.strip()))

        # 世界观逐项 → 一项一条（保留 key 语义，创作中心可展开查看）
        world_label = {
            "cognition": "世界认知核心", "core_variable": "核心差异变量", "iron_rules": "世界观铁则",
            "three_layers": "三层世界设定", "rule_story_binding": "规则与剧情绑定",
            "protagonist_binding": "世界与主角绑定", "society_life": "社会运行与生活落地",
            "evolution_blank": "演化与留白", "self_check": "世界观自检",
            "power_ladder": "力量层级与升级刻度",
        }
        for key, value in (request.world_fields or {}).items():
            _collect_world("世界观", world_label.get(key, key), value)
        # 金手指 → 独立分类
        gf = request.gold_finger_fields or {}
        if gf:
            gf_text = "；".join(f"{k}：{v}" for k, v in gf.items() if v)
            # 原来整块压成一条「金手指设计」，后续按项检索/展示全丢（T-061 断点⑤）
            gf_label = {
                "mechanism": "金手指机制", "external_form": "外在形态",
                "inner_core": "内核与限制", "growth_link": "与成长线的关系",
                "protagonist_fit": "与主角适配",
            }
            for key, value in gf.items():
                if value:
                    _collect_world("金手指", gf_label.get(key, key), value)
        # 作品定位（核心卖点/故事核心/一句话/目标读者）→ 创作规范分类
        # 注意：positioning 已在 INSERT 前拼接为字符串（含商业诊断），此处用独立变量避免覆盖
        positioning_ws = []
        if request.selling_point:
            positioning_ws.append(f"核心卖点：{request.selling_point}")
        if request.story_core:
            positioning_ws.append(f"故事核心：{request.story_core}")
        if request.one_liner:
            positioning_ws.append(f"一句话概念：{request.one_liner}")
        if request.target_reader:
            positioning_ws.append(f"目标读者：{request.target_reader}")
        if positioning_ws:
            _collect_world("作品定位", "创作规范", "\n".join(positioning_ws))

        # 人设里的其余结构化字段 → 单独分类收好。
        # 原来只落 protagonist / growth_path / behavior_logic / supporting / rival，
        # 关系网 / 代入锚点 / 感情线 / 人物生态 / 人设证据链在转正式作品时整段消失（T-061 断点⑤）。
        ch_pre = request.characters_fields or {}
        char_extra_label = {
            "relationship_dynamics": "人物关系网",
            "immersion_anchor": "代入感锚点",
            "romance_lines": "感情线",
            "ecosystem": "人物生态",
            "evidence_chain": "人设证据链",
        }
        for key, label in char_extra_label.items():
            val = str(ch_pre.get(key) or "").strip()
            if val:
                _collect_world("人物设定", label, val)

        # 第一阶段（创作来源）沉淀的参考素材 → 参考资料分类（避免转正式作品时丢失来源材料）
        src_texts = [str(t or "").strip() for t in (request.source_texts or []) if str(t or "").strip()]
        if src_texts:
            _collect_world("参考资料", "孵化创作来源", "\n\n".join(src_texts))

        for category, name, description in world_rows:
            await db.execute(
                """INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '[]', ?, ?)""",
                (novel_id, category, name, description, now, now)
            )
            summary["world_settings"] += 1

        # 人物 → characters：主角 + 核心配角 + 核心对手/反派，行为逻辑入 personality（结构化，非纯文本）
        ch = request.characters_fields or {}
        char_rows: list[dict] = []  # 供 world_model 同步器复用（name/identity/summary/importance/role）
        # 主角 / 成长弧 → characters（尝试从文本提取「」内人名，失败用「主角」）
        protagonist = (ch.get("protagonist") or "").strip()
        growth = (ch.get("growth_path") or "").strip()
        behavior_logic = (ch.get("behavior_logic") or "").strip()
        if protagonist:
            name = "主角"
            m = re.search(r"[「“]([^」”]{1,8})[」”]", protagonist)
            if m:
                name = m.group(1)
            desc = protagonist
            if growth:
                desc = f"{protagonist}\n成长弧：{growth}"
            personality = behavior_logic  # 人设行为逻辑 → personality（原为空串，断链修复）
            await db.execute(
                """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                   VALUES (?, ?, '主角', ?, ?, ?, ?, ?)""",
                (novel_id, name, desc, personality, growth, now, now)
            )
            summary["characters"] += 1
            char_rows.append({"name": name, "identity": "主角", "summary": desc, "importance": 10, "role": "protagonist"})

        # 核心配角 / 核心对手·反派 → 独立角色行（此前只写主角，断链修复）
        for key, role, imp, identity in [
            ("supporting", "supporting", 6, "核心配角"),
            ("rival", "rival", 7, "核心对手/反派"),
        ]:
            text = (ch.get(key) or "").strip()
            if not text:
                continue
            cname = f"{identity}-{key}"
            cm = re.search(r"[「“]([^」”]{1,8})[」”]", text)
            if cm:
                cname = cm.group(1)
            await db.execute(
                """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', '', ?, ?)""",
                (novel_id, cname, identity, text, now, now)
            )
            summary["characters"] += 1
            char_rows.append({"name": cname, "identity": identity, "summary": text, "importance": imp, "role": role})

        # 兜底：若 characters_fields 为全自动孵化回退的中文键或 text 键（未命中 protagonist/supporting/rival），
        # 仍创建一个主角设定行，杜绝全自动孵化转正式作品时人物表为空
        if not char_rows and ch:
            handled_char_keys = {"protagonist", "growth_path", "behavior_logic", "supporting", "rival", *char_extra_label.keys()}
            fallback_char_lines = [
                f"{k}：{str(v).strip()}" if k != "text" else str(v).strip()
                for k, v in ch.items()
                if k not in handled_char_keys and str(v or "").strip()
            ]
            if fallback_char_lines:
                fb_desc = "\n".join(fallback_char_lines)
                fb_name = "主角"
                m = re.search(r"[「“]([^」”]{1,8})[」”]", fb_desc)
                if m:
                    fb_name = m.group(1)
                await db.execute(
                    """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                       VALUES (?, ?, '主角', ?, '', '', ?, ?)""",
                    (novel_id, fb_name, fb_desc, now, now),
                )
                summary["characters"] += 1
                char_rows.append({"name": fb_name, "identity": "主角", "summary": fb_desc, "importance": 10, "role": "protagonist"})

        # 主线大纲 → outlines（单条全书大纲，含关键剧情节点/驱动力/因果链，保留结构化 key 语义）
        ol = request.outline_fields or {}
        ol_known_keys = {
            "starting_point", "core_conflict", "main_goal", "driving_force",
            "key_nodes", "causal_chain", "development_stages", "final_direction",
            "payoff_rhythm", "toxicity_list", "foreshadow_ledger",
        }
        ol_parts = [
            ("开篇起点", ol.get("starting_point")), ("核心冲突", ol.get("core_conflict")),
            ("主要目标", ol.get("main_goal")), ("主线驱动力", ol.get("driving_force")),
            ("关键剧情节点", ol.get("key_nodes")), ("因果链", ol.get("causal_chain")),
            ("发展阶段", ol.get("development_stages")), ("最终方向", ol.get("final_direction")),
            # 这三项此前整段丢弃（T-061 断点⑤）：写好的伏笔台账/毒性清单/爽点节奏进作品后凭空消失
            ("爽点节奏", ol.get("payoff_rhythm")),
            ("毒性清单", ol.get("toxicity_list")),
            ("伏笔台账", ol.get("foreshadow_ledger")),
        ]
        # 兜底：把全自动孵化回退产生的 text 或中文分区键一并纳入大纲
        for k, v in ol.items():
            if k not in ol_known_keys and str(v or "").strip():
                ol_parts.append(("主线大纲" if k == "text" else k, str(v).strip()))
        ol_text = "\n".join(f"{label}：{v}" for label, v in ol_parts if v)
        parsed_volume_sections: List[tuple] = []
        if ol_text:
            await db.execute(
                """INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at)
                   VALUES (?, '全书总纲', ?, '全书', 0, ?, ?)""",
                (novel_id, ol_text, now, now)
            )
            summary["outlines"] += 1

            # 从「发展阶段 / 关键剧情节点 / 主线大纲全文」拆出分卷或阶段大纲条目，供大纲管理面板按卷/阶段查看与编辑
            stage_source = str(ol.get("development_stages") or ol.get("key_nodes") or ol.get("text") or "").strip()
            if stage_source:
                stage_matches = list(
                    re.finditer(
                        r"(?:^|\n)\s*(?:#{1,3}\s*)?(?:第[一二三四五六七八九十百0-9]+[卷阶段幕篇]|阶段[一二三四五六七八九十0-9]+|卷[一二三四五六七八九十0-9]+)[^\n]{0,40}",
                        stage_source,
                    )
                )
                for idx_m, m in enumerate(stage_matches[:8]):
                    sec_title = m.group(0).strip().lstrip("#").strip()
                    start_pos = m.end()
                    end_pos = stage_matches[idx_m + 1].start() if idx_m + 1 < len(stage_matches) else len(stage_source)
                    sec_body = stage_source[start_pos:end_pos].strip()
                    if sec_title and sec_body:
                        parsed_volume_sections.append((sec_title[:48], sec_body))
                        await db.execute(
                            """INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            (novel_id, sec_title[:48], sec_body, f"阶段 {idx_m + 1}", idx_m + 1, now, now),
                        )
                        summary["outlines"] += 1

        # 章节：带成稿（短篇导语/分节）逐节落章进编辑器；否则空白第一章（写作入口）
        if draft_chapters:
            total_words = 0
            for idx, dc in enumerate(draft_chapters, start=1):
                wc = len("".join(dc["content"].split()))
                total_words += wc
                await db.execute(
                    """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                    (f"{novel_id}_ch{idx}", novel_id, dc["title"] or f"第{idx}节",
                     dc["content"], idx, wc, now, now)
                )
            await db.execute("UPDATE novels SET word_count = ? WHERE id = ?", (total_words, novel_id))
            summary["first_chapter"] = True
            summary["draft_chapters"] = len(draft_chapters)
            summary["word_count"] = total_words
        else:
            first_chapter_id = f"{novel_id}_ch1"
            await db.execute(
                """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                   VALUES (?, ?, '第一章', '', 1, 0, 'draft', ?, ?)""",
                (first_chapter_id, novel_id, now, now)
            )
            summary["first_chapter"] = True

        # 创作方法论四表血缘过户：孵化期间按 project_id 写入的矛盾结构/立场画像/认知轨迹/社会切片，
        # 在转正式作品时自动绑定 novel_id，供创作中心继续读取
        inc_pid = (request.source_incubation_id or "").strip()
        if inc_pid:
            for m_table in (
                "story_contradictions",
                "character_stake_profiles",
                "character_cognition_nodes",
                "social_strata",
            ):
                try:
                    await db.execute(
                        f"UPDATE {m_table} SET novel_id = ? WHERE project_id = ? AND (novel_id IS NULL OR novel_id = '')",
                        (novel_id, inc_pid),
                    )
                except Exception as _m_err:
                    logger.debug("[NovelAPI] methodology table %s bind skipped: %s", m_table, _m_err)

        await db.execute("COMMIT")

        # 记忆转化继承：孵化期 project 归属（熔炼直达时 fusion 归属）改挂作品。
        # best-effort：失败只警告，绝不回滚已建成的书。
        summary["memory_inherited"] = _inherit_incubation_memory(request, novel_id)

        # 事务提交后同步写入大纲版本库（OutlineManager）与三层大纲（ThreeTierOutline），
        # 打通编辑器 @引用大纲、大纲分支管理、AI 工具链与三层细纲抽屉的联动
        if ol_text:
            try:
                from app.services.domain_services import CREATIVE
                await CREATIVE.add_outline_version(
                    novel_id=novel_id,
                    content=ol_text,
                    title=f"{request.title} · 孵化总纲",
                    genre=request.genre or "",
                    style="",
                    tags=request.tags or [],
                )
            except Exception as _ov_err:
                logger.warning("[NovelAPI] 同步 OutlineManager 版本库失败（不阻塞创建）: %s", _ov_err)

            try:
                from app.services.three_tier_outline_service import (
                    ThreeTierOutline,
                    VolumePlan,
                    save_three_tier_outline,
                )
                volumes_seed = []
                if parsed_volume_sections:
                    for v_idx, (v_title, v_body) in enumerate(parsed_volume_sections, start=1):
                        volumes_seed.append(
                            VolumePlan(
                                volume_index=v_idx,
                                volume_title=v_title,
                                volume_theme=v_body[:120],
                                volume_goal=v_body[:240],
                                chunks=[],
                            )
                        )
                else:
                    volumes_seed.append(
                        VolumePlan(
                            volume_index=1,
                            volume_title="第一卷 · 开篇启程",
                            volume_theme=str(ol.get("starting_point") or request.story_core or ol_text[:120]).strip()[:120],
                            volume_goal=str(ol.get("main_goal") or ol.get("core_conflict") or ol_text[:240]).strip()[:240],
                            chunks=[],
                        )
                    )
                three_tier_seed = ThreeTierOutline(
                    novel_id=novel_id,
                    book_title=request.title,
                    core_conflict=str(ol.get("core_conflict") or request.story_core or "").strip(),
                    narrative_arc=str(ol.get("development_stages") or ol.get("driving_force") or ol_text[:500]).strip(),
                    master_causal_statement=str(ol.get("causal_chain") or ol.get("main_goal") or ol_text[:400]).strip(),
                    volumes=volumes_seed,
                )
                await asyncio.to_thread(save_three_tier_outline, three_tier_seed)
            except Exception as _tt_err:
                logger.warning("[NovelAPI] 同步三层大纲初始蓝图失败（不阻塞创建）: %s", _tt_err)

        # 事务提交后在独立线程初始化并写入 per-novel world_model.db（不阻塞事件循环，回滚不留孤儿库）
        try:
            from app.core.paths import get_world_model_db_path
            from app.world_model.init_db import init_world_model_db
            from app.world_model.incubation_seed import seed_incubation_world_model

            def _init_and_seed_wm() -> None:
                init_world_model_db(novel_id, request.title)
                seed_incubation_world_model(
                    get_world_model_db_path(novel_id),
                    novel_id=novel_id,
                    world_settings=[
                        {"name": name, "description": description}
                        for cat, name, description in world_rows
                        if cat not in ("作品定位", "金手指")
                    ],
                    characters=char_rows,
                    outline=[{"name": label, "content": value} for label, value in ol_parts if value],
                    positioning=positioning,
                    gold_finger=gf_text if gf else "",
                )

            await asyncio.to_thread(_init_and_seed_wm)
        except Exception as e:
            logger.warning(f"[world_model] 孵化成果同步失败（不影响主流程）: {e}")

        return {
            "code": 0, "message": "success",
            "data": {
                "id": novel_id,
                "title": request.title,
                "description": request.description or "",
                "genre": request.genre or "",
                "tags": request.tags or [],
                "status": "draft",
                "word_count": int(summary.get("word_count") or 0),
                "created_at": now,
                "updated_at": now,
                "incubation_summary": summary,
            },
        }
    except HTTPException:
        # 批次 S / P0-3：空白项目的 422 是明确业务拒绝，不能被外层兜底吞成 500。
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"孵化项目创建小说失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


async def _init_project_templates(db: aiosqlite.Connection, novel_id: str, title: str, genre: str, minimal: bool = False) -> dict:
    """
    创建小说时自动初始化项目模板数据。
    P1-002 极简模式: minimal=True 时仅创建 1角色1世界观1章, 对标 OpenWrite 3文件

    根据题材预设自动创建：
    1. 3 个初始角色（主角/反派/配角）— 基于题材角色原型 (极简: 1个)
    2. 5 个世界观框架条目 — 通用分类空条目 (极简: 1个)
    3. 第一章空白章节

    返回初始化结果摘要。
    """
    result = {"characters": 0, "world_settings": 0, "first_chapter": False}
    now = datetime.now().isoformat()

    try:
        # 加载题材预设
        from app.data.genre_presets import get_genre_preset, GENRE_PRESETS
        preset = {}

        # 尝试匹配题材（支持 key 和 name 两种格式）
        if genre:
            genre_str = genre.strip()
            # 直接按 key 匹配
            if genre_str in GENRE_PRESETS:
                preset = GENRE_PRESETS[genre_str]
            else:
                # 按 name 匹配
                for key, val in GENRE_PRESETS.items():
                    if val.get("name") == genre_str:
                        preset = val
                        break

        # 1. 创建初始角色（基于题材角色原型，最多取 3 个, 极简1个）
        archetypes = preset.get("character_archetypes", ["主角", "对手", "配角"])
        character_templates = [
            {"name": "（待命名主角）", "role": "主角", "archetype": archetypes[0] if len(archetypes) > 0 else ""},
            {"name": "（待命名对手）", "role": "对手", "archetype": archetypes[1] if len(archetypes) > 1 else ""},
            {"name": "（待命名配角）", "role": "配角", "archetype": archetypes[2] if len(archetypes) > 2 else ""},
        ]
        if minimal:
            character_templates = character_templates[:1]
            # 极简主角使用 OpenWrite 模板字段
            character_templates[0]["name"] = "主角"
            character_templates[0]["archetype"] = ""

        for tmpl in character_templates:
            desc = f"角色类型：{tmpl['archetype']}" if tmpl["archetype"] else "等待完善"
            if minimal and tmpl["role"] == "主角":
                desc = "性别: 待填\n年龄: 待填\n身份: 待填\n境界: 待填\n性格: 待填"
            await db.execute(
                """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (novel_id, tmpl["name"], tmpl["role"], desc, "", "", now, now)
            )
            result["characters"] += 1

        # 2. 创建世界观框架（5 个通用分类, 极简1个）
        world_categories = [
            ("时代背景", "故事发生的时代与历史背景"),
            ("地理环境", "主要地理环境与重要地点"),
            ("力量体系", "力量/修炼/科技等体系设定"),
            ("社会结构", "社会组织、阶级与制度"),
            ("重要势力", "主要势力与组织关系"),
        ]
        if minimal:
            world_categories = [("世界观", "世界背景: 待填\n金手指: 待填\n力量体系: 待填\n势力分布: 待填")]

        for category, desc in world_categories:
            await db.execute(
                """INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '[]', ?, ?)""",
                (novel_id, category, category, desc, now, now)
            )
            result["world_settings"] += 1

        # 3. 创建第一章空白章节
        first_chapter_id = str(int(datetime.now().timestamp() * 1000)) + "_ch1"
        await db.execute(
            """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, summary, created_at, updated_at)
               VALUES (?, ?, ?, '', 1, 0, 'draft', '', ?, ?)""",
            (first_chapter_id, novel_id, "第一章", now, now)
        )
        result["first_chapter"] = True
        result["first_chapter_id"] = first_chapter_id

        logger.info(f"[模板初始化] 小说 {novel_id} 已创建 {result['characters']} 个角色, {result['world_settings']} 个世界观, 1 个首章")
    except Exception as e:
        logger.warning(f"[模板初始化] 失败（不影响小说创建）: {e}")
        result["error"] = str(e)

    return result


# ---------- 战略抽样分析流水线 ----------

class LearnPipelineRequest(BaseModel):
    """战略拆书流水线请求体"""
    paywall_chapter: int = 100
    trace_keywords: List[str] = []
    max_sample_chapters: int = 50


@router.post("/{novel_id}/learn-pipeline")
async def run_learn_pipeline(novel_id: str, req: LearnPipelineRequest):
    """
    战略层级抽样的智能分析流水线。

    对已下载的小说执行百万字战略拆书：
    1. 战略重采样（黄金前10章 + 付费转化 + 分卷高潮 + 结尾）
    2. FTS5 逆向伏笔追索
    3. 精准 LLM 榨取（仅对抽样章节调用）
    4. 叙事工程学入库（foreshadowings / character_relationships）
    """
    try:
        from app.services.learning_pipeline import LearningPipelineService

        service = LearningPipelineService()
        result = await service.run_learn_pipeline(
            novel_id=novel_id,
            paywall_chapter=req.paywall_chapter,
            trace_keywords=req.trace_keywords if req.trace_keywords else None,
            max_sample_chapters=req.max_sample_chapters,
        )

        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("msg", "分析失败"))

        return {"code": 0, "message": "success", "data": result}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"学习流水线执行失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"学习流水线执行失败: {e}")


@router.get("/{novel_id}/learning-results")
async def get_learning_results(novel_id: str):
    """
    获取小说的学习引擎分析结果。

    返回学习流水线产出的结构化数据：
    - foreshadowings: 伏笔列表
    - character_relations: 人物关系
    - learning_cards: 学习卡片（结构分析摘要）
    - gepa_skills: GEPA 自动学习的技能列表
    """
    import aiosqlite
    from app.core.paths import DATABASE_PATH

    data: dict = {
        "foreshadowings": [],
        "character_relations": [],
        "learning_cards": [],
        "gepa_skills": [],
        # 读不到的部分明示，前端不许把「没读到」显示成 0 条
        "warnings": [],
    }

    try:
        async with aiosqlite.connect(str(DATABASE_PATH)) as db:
            db.row_factory = aiosqlite.Row

            # 伏笔
            try:
                async with db.execute(
                    "SELECT * FROM foreshadowings WHERE novel_id = ? ORDER BY plant_chapter",
                    (novel_id,)
                ) as cursor:
                    rows = await cursor.fetchall()
                    data["foreshadowings"] = [dict(r) for r in rows]
            except Exception as _suppressed_err:
                logger.warning('[NovelAPI] 伏笔读取失败: %s', _suppressed_err)
                data["warnings"].append(f"伏笔没读到：{_suppressed_err}")

            # 人物关系（JOIN 出角色名，前端标题不再恒为 ? ↔ ?）
            async with db.execute(
                """SELECT cr.*, sc.name AS source_character, tc.name AS target_character
                   FROM character_relationships cr
                   LEFT JOIN characters sc ON sc.id = cr.source_character_id
                   LEFT JOIN characters tc ON tc.id = cr.target_character_id
                   WHERE cr.novel_id = ?""",
                (novel_id,)
            ) as cursor:
                rows = await cursor.fetchall()
                data["character_relations"] = [dict(r) for r in rows]

            # 学习卡片：novel_id 为准；存量旧卡无 novel_id，按本书书名回退匹配
            _lc_cols = [r[1] for r in await (
                await db.execute("PRAGMA table_info(learning_book_cards)")).fetchall()]
            if "novel_id" in _lc_cols:
                _card_sql = (
                    "SELECT * FROM learning_book_cards WHERE novel_id = ? "
                    "OR (COALESCE(novel_id,'') = '' AND book_title = "
                    "(SELECT title FROM novels WHERE id = ?)) ORDER BY created_at DESC")
                _card_params = (novel_id, novel_id)
            else:
                _card_sql = (
                    "SELECT * FROM learning_book_cards WHERE book_title = "
                    "(SELECT title FROM novels WHERE id = ?) ORDER BY created_at DESC")
                _card_params = (novel_id,)
            async with db.execute(_card_sql, _card_params) as cursor:
                rows = await cursor.fetchall()
                data["learning_cards"] = [dict(r) for r in rows]

    except Exception as e:
        logger.error(f"获取学习结果失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取学习结果失败: {e}")

    # GEPA 技能
    try:
        from app.core.gepa_learner import SkillRepository
        repo = SkillRepository()
        learned = repo.load_all_skills()
        # GEPA 技能是全局的、不是本书成果，标注 scope 供前端如实展示
        data["gepa_skills_scope"] = "global"
        data["gepa_skills"] = [
            {
                "scope": "global",
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "confidence": round(s.confidence, 2),
                "success_rate": round(s.success_rate, 2),
                "usage_count": s.usage_count,
            }
            for s in learned
        ]
    except Exception as _suppressed_err:
        logger.warning('[NovelAPI] GEPA 技能读取失败: %s', _suppressed_err)
        data["warnings"].append(f"全局技能没读到：{_suppressed_err}")

    return {"code": 0, "data": data}


# ---------- 全文获取（核心工具自动检测用） ----------

@router.get("/{novel_id}/full-content")
async def get_novel_full_content(novel_id: str, max_chars: int = 50000):
    """
    获取小说全部章节的完整正文内容（核心工具自动检测用）。
    按章节顺序拼接，返回结构化数据。
    
    参数：
    - max_chars: 最大返回字符数（默认50000，约15万字），防止超大小说撑爆内存
    
    返回：
    - full_text: 拼接后的全文（带章节标题分隔）
    - chapters: 各章节的标题+内容（便于前端按章节展示）
    - total_chars: 总字符数
    - truncated: 是否被截断
    """
    db = await get_db()
    try:
        # 获取小说元数据
        async with db.execute("SELECT id, title FROM novels WHERE id=?", (novel_id,)) as cursor:
            novel_row = await cursor.fetchone()
        if not novel_row:
            raise HTTPException(status_code=404, detail="小说不存在")

        # 获取全部章节（含正文），按章节号排序
        async with db.execute(
            "SELECT id, title, content, chapter_number, word_count FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC",
            (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()

        chapters = []
        parts = []
        total_chars = 0
        truncated = False

        for row in rows:
            ch_id, title, content, ch_num, word_count = row[0], row[1], row[2] or '', row[3], row[4] or 0
            chapters.append({
                "id": ch_id,
                "title": title,
                "chapter_number": ch_num,
                "word_count": word_count,
                "content": content,
            })
            # 拼接全文：章节标题 + 正文
            part = f"【{title}】\n{content}\n\n"
            parts.append(part)
            total_chars += len(part)

        full_text = "".join(parts)

        # 超出限制时截断
        if total_chars > max_chars:
            full_text = full_text[:max_chars] + f"\n\n...(内容已截断，仅展示前{max_chars}字)"
            truncated = True

        return {
            "code": 0,
            "message": "success",
            "data": {
                "novel_id": novel_id,
                "novel_title": novel_row[1],
                "full_text": full_text,
                "chapters": chapters,
                "total_chars": total_chars,
                "chapter_count": len(chapters),
                "truncated": truncated,
                "max_chars": max_chars,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取小说全文失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 作品 30 天回收站（Phase 2.5） ----------

async def _ensure_novel_trash_table(db) -> None:
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS novel_trash (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            genre TEXT DEFAULT '',
            word_count INTEGER DEFAULT 0,
            chapter_count INTEGER DEFAULT 0,
            novel_json TEXT NOT NULL,
            chapters_json TEXT NOT NULL,
            deleted_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    await db.commit()


@router.get("/trash/list")
async def list_trashed_novels():
    """列出 30 天回收站内的作品（自动清理过期项）。"""
    from datetime import datetime
    db = await get_db()
    try:
        await _ensure_novel_trash_table(db)
        now_iso = datetime.now().isoformat()
        await db.execute("DELETE FROM novel_trash WHERE expires_at < ?", (now_iso,))
        await db.commit()
        async with db.execute(
            "SELECT id, novel_id, title, genre, word_count, chapter_count, deleted_at, expires_at "
            "FROM novel_trash ORDER BY deleted_at DESC"
        ) as cur:
            rows = await cur.fetchall()
        now_dt = datetime.now()
        items = []
        for r in rows:
            try:
                exp_dt = datetime.fromisoformat(r[7])
                days_left = max(0, (exp_dt - now_dt).days + 1)
            except Exception:
                days_left = 30
            items.append({
                "id": r[0],
                "novel_id": r[1],
                "title": r[2],
                "genre": r[3] or "",
                "word_count": int(r[4] or 0),
                "chapter_count": int(r[5] or 0),
                "deleted_at": r[6],
                "expires_at": r[7],
                "days_left": days_left,
            })
        return {"code": 0, "message": "success", "data": items}
    finally:
        await db.close()


@router.post("/{novel_id}/trash")
async def trash_novel(novel_id: str):
    """将作品移入 30 天回收站（无损保留全部章节，支持一键恢复）。"""
    import json as _json
    import uuid as _uuid
    from datetime import datetime, timedelta
    db = await get_db()
    try:
        await _ensure_novel_trash_table(db)
        async with db.execute("SELECT * FROM novels WHERE id = ? LIMIT 1", (str(novel_id),)) as cur:
            n_row = await cur.fetchone()
            if not n_row:
                raise HTTPException(status_code=404, detail="作品不存在")
            n_cols = [d[0] for d in cur.description]
            novel_dict = dict(zip(n_cols, n_row))

        async with db.execute("SELECT * FROM chapters WHERE novel_id = ?", (str(novel_id),)) as cur:
            c_rows = await cur.fetchall()
            c_cols = [d[0] for d in cur.description] if cur.description else []
            chapters_list = [dict(zip(c_cols, r)) for r in c_rows]

        total_words = sum(
            int(c.get("word_count") or len(str(c.get("content") or ""))) for c in chapters_list
        )
        now = datetime.now()
        trash_id = f"trash_{_uuid.uuid4().hex[:12]}"
        await db.execute(
            """
            INSERT INTO novel_trash (
                id, novel_id, title, genre, word_count, chapter_count,
                novel_json, chapters_json, deleted_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trash_id,
                str(novel_id),
                str(novel_dict.get("title") or "未命名作品"),
                str(novel_dict.get("genre") or ""),
                total_words,
                len(chapters_list),
                _json.dumps(novel_dict, ensure_ascii=False, default=str),
                _json.dumps(chapters_list, ensure_ascii=False, default=str),
                now.isoformat(),
                (now + timedelta(days=30)).isoformat(),
            ),
        )
        await db.execute("DELETE FROM chapters WHERE novel_id = ?", (str(novel_id),))
        await db.execute("DELETE FROM novels WHERE id = ?", (str(novel_id),))
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {"trash_id": trash_id, "novel_id": str(novel_id), "days_left": 30},
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[NovelTrash] 移入回收站失败 novel={novel_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="移入回收站失败，请稍后再试")
    finally:
        await db.close()


@router.post("/trash/{trash_id}/restore")
async def restore_trashed_novel(trash_id: str):
    """从 30 天回收站无损恢复作品及其全部章节。"""
    import json as _json
    db = await get_db()
    try:
        await _ensure_novel_trash_table(db)
        async with db.execute(
            "SELECT novel_id, novel_json, chapters_json FROM novel_trash WHERE id = ? LIMIT 1",
            (trash_id,),
        ) as cur:
            row = await cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="回收站中未找到该作品")
        novel_id, novel_json, chapters_json = row
        async with db.execute("SELECT id FROM novels WHERE id = ? LIMIT 1", (novel_id,)) as cur2:
            if await cur2.fetchone():
                raise HTTPException(status_code=409, detail="书架上已有同编号作品，恢复会覆盖它，已取消恢复")
        novel_dict = _json.loads(novel_json)
        chapters_list = _json.loads(chapters_json)

        n_info = await db.execute("PRAGMA table_info(novels)")
        valid_n_cols = {r[1] for r in await n_info.fetchall()}
        n_keys = [k for k in novel_dict.keys() if k in valid_n_cols]
        placeholders = ",".join("?" for _ in n_keys)
        await db.execute(
            f"INSERT OR REPLACE INTO novels ({','.join(n_keys)}) VALUES ({placeholders})",
            tuple(novel_dict[k] for k in n_keys),
        )

        if chapters_list:
            c_info = await db.execute("PRAGMA table_info(chapters)")
            valid_c_cols = {r[1] for r in await c_info.fetchall()}
            for ch in chapters_list:
                c_keys = [k for k in ch.keys() if k in valid_c_cols]
                if not c_keys:
                    continue
                c_ph = ",".join("?" for _ in c_keys)
                await db.execute(
                    f"INSERT OR REPLACE INTO chapters ({','.join(c_keys)}) VALUES ({c_ph})",
                    tuple(ch[k] for k in c_keys),
                )

        await db.execute("DELETE FROM novel_trash WHERE id = ?", (trash_id,))
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {"novel_id": novel_id, "restored_chapters": len(chapters_list)},
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[NovelTrash] 恢复作品失败 trash_id={trash_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="恢复作品失败，请稍后再试")
    finally:
        await db.close()


@router.delete("/trash/{trash_id}")
async def purge_trashed_novel(trash_id: str):
    """彻底清除回收站中的作品。"""
    db = await get_db()
    try:
        await _ensure_novel_trash_table(db)
        cur = await db.execute("DELETE FROM novel_trash WHERE id = ?", (trash_id,))
        await db.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="回收站中未找到该作品，可能已清除")
        return {"code": 0, "message": "success", "data": {"purged_id": trash_id}}
    finally:
        await db.close()


class BookReplaceAllRequest(BaseModel):
    find_text: str = Field(..., min_length=1, max_length=200)
    replace_text: str = Field("", max_length=200)
    dry_run: bool = False


_HTML_TAG_SPLIT_RE = re.compile(r"(<[^>]*>)")


def _count_and_replace_in_text_nodes(content: str, find_text: str, replace_text: str):
    """只在正文文字里数和换，不碰排版标记。

    正文存的是带 <p>/<strong> 等标记的内容。旧实现直接在整串上
    count/replace：搜「p」会把段落标记算成命中，全书替换还会把
    标记打坏。拆出标记段后只处理文字段，计数口径与编辑器本章
    查找（只扫文本节点）一致；跨标记的词（如 <strong>诡</strong>语）
    两边都数不到，不假报。
    """
    if not find_text:
        return content, 0
    parts = _HTML_TAG_SPLIT_RE.split(content or "")
    total = 0
    for i, part in enumerate(parts):
        if i % 2 == 1:  # 标记段，原样保留
            continue
        cnt = part.count(find_text)
        if cnt:
            total += cnt
            parts[i] = part.replace(find_text, replace_text)
    return "".join(parts), total


@router.post("/{novel_id}/replace-all")
async def replace_all_in_novel(novel_id: str, req: BookReplaceAllRequest):
    """全书搜词与批量替换：dry_run=True 仅返回命中统计；dry_run=False 改前为每个受影响章节自动存快照。

    只替换正文文字、不碰排版标记；快照存不上就整批不改（不假报已存快照）；
    章节字数按记事本口径重算并同步全书总字数。
    """
    find_text = req.find_text
    replace_text = req.replace_text
    db = await get_db()
    try:
        async with db.execute(
            "SELECT id FROM novels WHERE id = ?", (str(novel_id),)
        ) as cur:
            if not await cur.fetchone():
                raise HTTPException(status_code=404, detail="作品不存在")
        async with db.execute(
            "SELECT id, title, content FROM chapters WHERE novel_id = ? "
            "ORDER BY chapter_number ASC, id ASC",
            (str(novel_id),),
        ) as cur:
            rows = await cur.fetchall()

        matched_chapters = []
        total_matches = 0
        planned = []  # (cid, old_text, new_text, cnt)
        for cid, title, content in rows:
            text = content or ""
            new_text, cnt = _count_and_replace_in_text_nodes(text, find_text, replace_text)
            if cnt > 0:
                matched_chapters.append({"id": str(cid), "title": title or "", "count": cnt})
                total_matches += cnt
                planned.append((cid, text, new_text, cnt))

        if req.dry_run or total_matches == 0:
            return {
                "code": 0,
                "message": "success",
                "data": {
                    "dry_run": req.dry_run,
                    "matched_chapters": matched_chapters,
                    "total_matches": total_matches,
                    "replaced_chapters": 0,
                    "snapshot_count": 0,
                },
            }

        # 快照走章节版本服务（pf_chapter_versions）。旧实现写不存在的
        # chapter_versions 表，快照从来没存上还报已存——假成功。
        await chapter_versions.ensure_schema(db)
        snapshot_count = 0
        now_iso = datetime.now().isoformat()
        try:
            from app.services.world_incremental_extractor import compute_content_hash
        except Exception:
            compute_content_hash = None

        try:
            await db.execute("BEGIN IMMEDIATE")
            for cid, text, new_text, _cnt in planned:
                await chapter_versions.append_version(
                    db, novel_id=str(novel_id), chapter_id=str(cid),
                    content=text, source="book_replace_snapshot",
                    skip_if_same=False,
                )
                snapshot_count += 1
                new_hash = compute_content_hash(new_text) if compute_content_hash else ""
                await db.execute(
                    "UPDATE chapters SET content = ?, word_count = ?, content_hash = ?, updated_at = ? WHERE id = ? AND novel_id = ?",
                    (new_text, calculate_notepad_length(new_text) if new_text else 0,
                     new_hash, now_iso, cid, str(novel_id)),
                )
            # 同步全书总字数（与章节字数同一口径）
            async with db.execute(
                "SELECT COALESCE(SUM(word_count), 0) FROM chapters WHERE novel_id = ?",
                (str(novel_id),),
            ) as cur:
                total_words = (await cur.fetchone())[0]
            await db.execute(
                "UPDATE novels SET word_count = ?, updated_at = ? WHERE id = ?",
                (total_words, now_iso, str(novel_id)),
            )
            await db.commit()
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            logger.error(f"[BookReplace] 全书替换失败已回滚: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail="全书替换失败，未改动任何章节，请稍后再试")

        return {
            "code": 0,
            "message": "success",
            "data": {
                "dry_run": False,
                "matched_chapters": matched_chapters,
                "total_matches": total_matches,
                "replaced_chapters": len(matched_chapters),
                "snapshot_count": snapshot_count,
            },
        }
    finally:
        await db.close()


# ---------- 连写多章自动驾驶 + 多书并行（Phase 4.1 & 4.3） ----------

class BatchWriteRequest(BaseModel):
    chapter_count: int = Field(3, ge=1, le=50)
    target_words: int = Field(2200, ge=500, le=8000)
    flagship_first3: bool = True
    flagship_model: Optional[str] = None
    fast_model: Optional[str] = None
    skip_written_over_500: bool = False
    instruction: str = Field("", max_length=1000)
    strategy: Optional[dict] = None


class MultiBookBatchItem(BaseModel):
    novel_id: str
    novel_title: str = ""
    chapter_count: int = Field(3, ge=1, le=30)
    target_words: int = Field(2200, ge=500, le=8000)
    flagship_first3: bool = True
    skip_written_over_500: bool = True
    instruction: str = ""


class MultiBookBatchRequest(BaseModel):
    books: List[MultiBookBatchItem] = Field(..., min_length=1, max_length=4)


@router.get("/batch-write/tasks")
async def list_batch_write_tasks(novel_id: Optional[str] = Query(None)):
    """查询连写多章 / 多书并行任务进度列表（来自落库任务，重启后仍可见）。"""
    from app.services.batch_writer_service import batch_writer_service
    return {
        "code": 0,
        "message": "success",
        "data": await batch_writer_service.list_tasks(novel_id=novel_id),
    }


@router.get("/batch-write/memory")
async def list_batch_write_memory(
    novel_id: str = Query(...),
    limit: int = Query(50, ge=1, le=200),
):
    """连写总控台：按章返回 AI 摘要 / 人物状态 / 设定 / 伏笔追踪。"""
    from app.services.batch_writer_service import batch_writer_service
    return {
        "code": 0,
        "message": "success",
        "data": await batch_writer_service.list_memory(novel_id, limit=limit),
    }


@router.post("/batch-write/multi")
async def start_multi_book_batch_write(req: MultiBookBatchRequest):
    """启动最多 4 本作品的隔离并行写作。"""
    from app.services.batch_writer_service import batch_writer_service
    try:
        tasks = await batch_writer_service.start_multi_book_batch_write_async(
            [b.model_dump() for b in req.books]
        )
        return {"code": 0, "message": "success", "data": tasks}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/batch-write/{task_id}/pause")
async def pause_batch_write_task(task_id: str):
    """安全暂停指定连写任务（停在当前章不丢稿）。"""
    from app.services.batch_writer_service import batch_writer_service
    task = await batch_writer_service.pause_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="未找到该连写任务")
    return {"code": 0, "message": "success", "data": task}


@router.post("/batch-write/{task_id}/cancel")
async def cancel_batch_write_task(task_id: str):
    """取消指定连写任务（当前章写完后停，已写章节保留，不可恢复）。"""
    from app.services.batch_writer_service import batch_writer_service
    task = await batch_writer_service.cancel_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="未找到该连写任务")
    return {"code": 0, "message": "success", "data": task}


@router.post("/batch-write/{task_id}/resume")
async def resume_batch_write_task(task_id: str):
    """从断点继续连写（进程重启/暂停/失败后均可）。"""
    from app.services.batch_writer_service import batch_writer_service
    task = await batch_writer_service.resume_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="未找到该连写任务")
    return {"code": 0, "message": "success", "data": task}


@router.post("/{novel_id}/batch-write")
async def start_single_novel_batch_write(novel_id: str, req: BatchWriteRequest):
    """启动单本作品连写多章自动驾驶任务。"""
    from app.services.batch_writer_service import batch_writer_service
    task = await batch_writer_service.start_batch_write_async(
        novel_id=str(novel_id),
        chapter_count=req.chapter_count,
        target_words=req.target_words,
        flagship_first3=req.flagship_first3,
        flagship_model=req.flagship_model,
        fast_model=req.fast_model,
        skip_written_over_500=req.skip_written_over_500,
        instruction=req.instruction,
        strategy=req.strategy,
    )
    return {"code": 0, "message": "success", "data": task}


@router.get("/{novel_id}")
async def get_novel_detail(novel_id: str):
    """
    获取小说详情（聚合接口：小说元数据 + 章节列表 + 封面URL）
    一次请求减少前端往返，提升详情页加载速度
    """
    db = await get_db()
    try:
        # 1. 小说元数据（按列名取值，不依赖物理列序）
        async with db.execute(
            """SELECT * FROM novels WHERE id=?""",
            (novel_id,),
        ) as cursor:
            row = await cursor.fetchone()
            col_names = [desc[0] for desc in cursor.description]
            if not row:
                raise HTTPException(status_code=404, detail="小说不存在")

        try:
            novel_row = dict(zip(col_names, row))
            novel = {
                "id": novel_row["id"],
                "title": novel_row["title"],
                "description": novel_row.get("description") or "",
                "genre": novel_row.get("genre"),
                "tags": safe_json_loads(novel_row.get("tags"), []),
                "status": novel_row.get("status"),
                "word_count": novel_row.get("word_count") or 0,
                "author": novel_row.get("author") or "",
                "created_at": novel_row.get("created_at"),
                "updated_at": novel_row.get("updated_at"),
            }
        except Exception as e:
            logger.error(f"[防崩解析] 小说详情转换失败(ID={novel_id}): {e}")
            raise HTTPException(status_code=500, detail=f"数据格式异常: {e}")

        # 2. 章节列表（轻量：仅元数据，不含正文 content）
        async with db.execute(
            "SELECT id, title, chapter_number, word_count, status, created_at, updated_at "
            "FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC",
            (novel_id,)
        ) as cursor:
            chapter_rows = await cursor.fetchall()

        chapters = [{
            "id": r[0],
            "title": r[1],
            "chapter_number": r[2],
            "word_count": r[3] or 0,
            "status": r[4],
            "created_at": r[5],
            "updated_at": r[6],
        } for r in chapter_rows]

        # 实时聚合章节字数，修复脏数据与脱节
        total_chapter_words = sum(c["word_count"] for c in chapters)
        if total_chapter_words > 0:
            novel["word_count"] = total_chapter_words

        # 3. 封面 URL（查找存在的封面文件或从数据库回填）
        cover_url = None
        if UPLOAD_DIR.exists():
            for ext in ('jpg', 'jpeg', 'png', 'webp'):
                cover_path = UPLOAD_DIR / f"cover_{novel_id}.{ext}"
                if cover_path.exists():
                    cover_url = f"/api/uploads/cover_{novel_id}.{ext}"
                    break
        if not cover_url and novel_row.get("cover_url"):
            cover_url = novel_row["cover_url"]
            if cover_url and not cover_url.startswith(("/api/", "http://", "https://", "data:")):
                cover_url = f"/api{cover_url}"

        return {
            "code": 0, "message": "success",
            "data": {
                **novel,
                "chapter_count": len(chapters),
                "chapters": chapters,
                "cover_url": cover_url,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取小说详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.put("/{novel_id}")
async def update_novel(novel_id: str, request: UpdateNovelRequest):
    """更新小说"""
    db = await get_db()
    try:
        await db.execute("BEGIN")
        # 检查小说是否存在
        async with db.execute("SELECT id FROM novels WHERE id=?", (novel_id,)) as cursor:
            if not await cursor.fetchone():
                raise HTTPException(status_code=404, detail="小说不存在")

        # 构建更新字段
        updates = []
        values = []
        for field, value in request.model_dump(exclude_none=True).items():
            if field == "tags":
                value = json.dumps(value, ensure_ascii=False)
            updates.append(f"{field}=?")
            values.append(value)

        if not updates:
            return {"code": 0, "message": "success", "data": {"id": novel_id}}

        updates.append("updated_at=?")
        values.append(datetime.now().isoformat())
        values.append(novel_id)

        await db.execute(f"UPDATE novels SET {', '.join(updates)} WHERE id=?", values)
        await db.execute("COMMIT")

        return {"code": 0, "message": "success", "data": {"id": novel_id, "updated_fields": request.model_dump(exclude_none=True)}}
    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"更新小说失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


_NOVEL_CASCADE_TABLES = (
    "chapters", "characters", "outlines", "world_settings",
    "foreshadowings", "timeline_events", "memos", "items",
    "enhancement_policies", "narrative_terms", "story_refactor_plans",
    "narrative_pruning_log", "novel_analysis_cache", "creative_linkages",
    "chapter_graphs", "meme_usage_log", "chat_sessions",
    "pf_workspace_slots", "pf_chapter_versions", "pf_chapter_briefs",
    "pf_guard_results", "pf_agent_reviews", "pf_story_contracts",
    "pf_story_commits", "pf_writing_rules", "pf_outline_versions",
    "pf_volume_plans", "pf_chapter_plans",
)


async def _cascade_delete_novels(novel_ids: List[str]) -> dict:
    """共享的物理级联删除实现；调用方必须先完成用户/Agent 授权。

    多表删除在同一个事务中执行，任何失败都 ROLLBACK；成功后才安排文件清理。
    """
    if not novel_ids:
        return {"deleted_count": 0, "deleted_ids": [], "cleaned_tables": []}
    db = await get_db()
    try:
        # 获取实际存在的表名
        existing_tables = set()
        async with db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ) as cursor:
            async for row in cursor:
                existing_tables.add(row[0])

        existing_cascade = [t for t in _NOVEL_CASCADE_TABLES if t in existing_tables]

        # 安全修复：使用参数化查询防止 SQL 注入（替代原 f-string 拼接）
        id_params = ",".join("?" for _ in novel_ids)
        id_values = [str(nid) for nid in novel_ids]

        sql_stmts = []
        for table in existing_cascade:
            sql_stmts.append(f"DELETE FROM [{table}] WHERE novel_id IN ({id_params})")
        if "chapters_fts" in existing_tables:
            sql_stmts.append(
                f"DELETE FROM chapters_fts WHERE rowid IN "
                f"(SELECT rowid FROM chapters WHERE novel_id IN ({id_params}))"
            )
        sql_stmts.append(f"DELETE FROM novels WHERE id IN ({id_params})")

        # 显式事务（isolation_level=None 下需手动 BEGIN/COMMIT）
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        try:
            for sql in sql_stmts:
                await _retry_on_db_locked(lambda s=sql: db.execute(s, id_values))
            await _retry_on_db_locked(lambda: db.execute("COMMIT"))
        except Exception:
            try:
                await db.execute("ROLLBACK")
            except aiosqlite.Error as rollback_err:
                logger.warning("级联删除失败后的 ROLLBACK 失败: %s", type(rollback_err).__name__)
            raise

        # 文件清理放入后台
        for nid in novel_ids:
            asyncio.get_event_loop().run_in_executor(
                None, _cleanup_novel_files, str(nid)
            )

        logger.info("批量级联删除成功: %d 部作品", len(novel_ids))
        return {
            "deleted_count": len(novel_ids),
            "deleted_ids": list(novel_ids),
            "cleaned_tables": existing_cascade,
        }
    except Exception as e:
        logger.error(f"批量删除失败: {e}")
        raise
    finally:
        await db.close()


@router.post("/batch-delete", dependencies=[Depends(require_destructive_auth)])
async def batch_delete_novels(request: BatchDeleteRequest):
    """用户在书架/设置页明确确认后的批量删除入口（必须持设备密钥）。"""
    try:
        novel_ids = list(dict.fromkeys(str(nid).strip() for nid in request.novel_ids if str(nid).strip()))
        if not novel_ids:
            raise HTTPException(status_code=422, detail="请至少选择一部要删除的作品")
        data = await _cascade_delete_novels(novel_ids)
        return {"code": 0, "message": "success", "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"批量删除失败: {e}")
        raise HTTPException(status_code=500, detail=f"批量删除失败: {type(e).__name__}")


@router.delete("/{novel_id}", dependencies=[Depends(require_destructive_auth)])
async def delete_novel(novel_id: str):
    """单本物理删除；与批量入口共用同一套原子级联实现。"""
    clean_id = str(novel_id or "").strip()
    if not clean_id:
        raise HTTPException(status_code=422, detail="作品 ID 不能为空")
    try:
        data = await _cascade_delete_novels([clean_id])
        return {
            "code": 0,
            "message": "success",
            "data": {
                "deleted_id": clean_id,
                "cleaned_tables": data.get("cleaned_tables") or [],
            },
        }
    except Exception as e:
        logger.error(f"删除小说失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除小说失败: {type(e).__name__}")


# ---------- 全文搜索（FTS5） ----------

@router.get("/{novel_id}/search")
async def search_novel_chapters(
    novel_id: str,
    q: str = Query(..., min_length=1, description="搜索关键词"),
    limit: int = Query(20, ge=1, le=100, description="返回结果数"),
):
    """
    全文搜索章节内容，返回匹配的章节列表 + 匹配片段（高亮）。

    chapters_fts 用 trigram 分词：至少 3 个字才切得出词，搜 1-2 字
    （如「谎」「说谎」）FTS 不报错、直接回 0 条，看着像书里没有。
    所以短词直接走 LIKE 子串匹配；长词 FTS 无命中时也用 LIKE 复核
    （索引没跟上时不把「搜不到」说成「没有」）。106 章量级 LIKE
    全扫约 1ms 级，不用担心慢。total 是真命中章数，不随 limit 缩水。
    """
    kw = (q or "").strip()
    if not kw:
        return {"code": 0, "message": "success",
                "data": {"query": q, "total": 0, "results": []}}
    db = await get_db()
    try:
        from app.services.pinyin_search import is_latin_query, pinyin_find_spans
        if is_latin_query(kw):
            # 拼音全书搜：标题/正文全拼+首字母+多音字，片段按命中位置高亮。
            # 正文去排版标记后匹配（标记字母不参与），字面英文命中也算。
            async with db.execute(
                "SELECT id, novel_id, title, chapter_number, word_count, status, "
                "created_at, updated_at, content FROM chapters WHERE novel_id = ? "
                "ORDER BY chapter_number ASC",
                (novel_id,),
            ) as cursor:
                all_rows = await cursor.fetchall()

            def _scan(rows=all_rows):
                out = []
                for row in rows:
                    title = row[2] or ""
                    plain = _HTML_TAG_SPLIT_RE.sub("", row[8] or "")
                    spans = pinyin_find_spans(plain, kw, max_spans=1)
                    lit = plain.lower().find(kw.lower())
                    if spans:
                        a, b = spans[0]
                    elif lit >= 0:
                        a, b = lit, lit + len(kw)
                    elif pinyin_find_spans(title, kw, max_spans=1) or kw.lower() in title.lower():
                        out.append((row, title))
                        continue
                    else:
                        continue
                    start = max(0, a - 30)
                    end = min(len(plain), b + 30)
                    snippet = plain[start:end]
                    rel = a - start
                    snippet = (snippet[:rel] + "<mark>" + snippet[rel:rel + (b - a)]
                               + "</mark>" + snippet[rel + (b - a):])
                    if start > 0:
                        snippet = "..." + snippet
                    if end < len(plain):
                        snippet += "..."
                    out.append((row, snippet))
                return out

            import asyncio as _asyncio
            matched = await _asyncio.to_thread(_scan)
            results = [{
                "id": row[0], "novel_id": row[1], "title": row[2],
                "chapter_number": row[3], "word_count": row[4], "status": row[5],
                "created_at": row[6], "updated_at": row[7],
                "snippet": snippet, "score": 0,
            } for row, snippet in matched[:limit]]
            return {"code": 0, "message": "success",
                    "data": {"query": q, "total": len(matched), "results": results}}
        if len(kw) >= 3:
            try:
                # 引号包成短语：用户输入里的 FTS 语法字符（引号/AND 等）
                # 按字面搜，不当查询语法解析报错。
                fts_query = '"' + kw.replace('"', '""') + '"'
                query = """
                    SELECT
                        c.id, c.novel_id, c.title, c.chapter_number,
                        c.word_count, c.status, c.created_at, c.updated_at,
                        snippet(chapters_fts, 1, '<mark>', '</mark>', '...', 64) as snippet,
                        rank
                    FROM chapters_fts fts
                    JOIN chapters c ON c.rowid = fts.rowid
                    WHERE chapters_fts MATCH ? AND c.novel_id = ?
                    ORDER BY rank
                    LIMIT ?
                """
                async with db.execute(query, (fts_query, novel_id, limit)) as cursor:
                    rows = await cursor.fetchall()
                if rows:
                    async with db.execute(
                        """
                        SELECT COUNT(*) FROM chapters_fts fts
                        JOIN chapters c ON c.rowid = fts.rowid
                        WHERE chapters_fts MATCH ? AND c.novel_id = ?
                        """,
                        (fts_query, novel_id),
                    ) as cursor:
                        total_row = await cursor.fetchone()
                    results = [{
                        "id": row[0],
                        "novel_id": row[1],
                        "title": row[2],
                        "chapter_number": row[3],
                        "word_count": row[4],
                        "status": row[5],
                        "created_at": row[6],
                        "updated_at": row[7],
                        "snippet": row[8] or "",
                        "score": abs(row[9]) if row[9] else 0,
                    } for row in rows]
                    return {
                        "code": 0,
                        "message": "success",
                        "data": {
                            "query": q,
                            "total": int(total_row[0]) if total_row else len(results),
                            "results": results,
                        },
                    }
                # FTS 0 命中：落到下面 LIKE 复核，不直接报「没有」
            except Exception as exc:
                logger.debug("[NovelSearch] FTS 搜索失败，降级 LIKE: %s", exc)

        # LIKE 子串匹配：% _ \ 是通配符，用户搜字面时要转义，
        # 不然搜「%」会把全书都命中。
        escaped = kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pattern = f"%{escaped}%"
        async with db.execute(
            """
            SELECT COUNT(*) FROM chapters
            WHERE novel_id = ? AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')
            """,
            (novel_id, like_pattern, like_pattern),
        ) as cursor:
            total_row = await cursor.fetchone()
        total = int(total_row[0]) if total_row else 0

        query = """
            SELECT id, novel_id, title, chapter_number, word_count, status,
                   created_at, updated_at, content
            FROM chapters
            WHERE novel_id = ? AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')
            ORDER BY chapter_number ASC
            LIMIT ?
        """
        async with db.execute(query, (novel_id, like_pattern, like_pattern, limit)) as cursor:
            rows = await cursor.fetchall()

        results = []
        for row in rows:
            content = row[8] or ""
            idx = content.lower().find(kw.lower())
            if idx >= 0:
                start = max(0, idx - 30)
                end = min(len(content), idx + len(kw) + 30)
                snippet = content[start:end]
                if start > 0:
                    snippet = "..." + snippet
                if end < len(content):
                    snippet = snippet + "..."
                # 按实际命中位置高亮（大小写不同也标得上）
                rel = idx - start + (3 if start > 0 else 0)
                snippet = snippet[:rel] + "<mark>" + snippet[rel:rel + len(kw)] + "</mark>" + snippet[rel + len(kw):]
            else:
                # 只命中标题：片段给标题本身，别拿正文开头冒充命中处
                snippet = (row[2] or "").replace(kw, f"<mark>{kw}</mark>", 1)
            results.append({
                "id": row[0],
                "novel_id": row[1],
                "title": row[2],
                "chapter_number": row[3],
                "word_count": row[4],
                "status": row[5],
                "created_at": row[6],
                "updated_at": row[7],
                "snippet": snippet,
                "score": 0,
            })

        return {
            "code": 0,
            "message": "success",
            "data": {
                "query": q,
                "total": total,
                "results": results,
            },
        }
    except Exception as e:
        logger.error(f"全文搜索失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 章节路由 ----------

@router.get("/{novel_id}/chapters")
async def get_chapter_list(novel_id: str):
    """获取章节列表（不含正文内容，仅元数据，含摘要）"""
    db = await get_db()
    try:
        async with db.execute(
            "SELECT id, novel_id, title, chapter_number, word_count, status, created_at, updated_at, summary FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC", (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()

        chapters = [{
            "id": row[0],
            "novel_id": row[1],
            "title": row[2],
            "chapter_number": row[3],
            "word_count": row[4],
            "status": row[5],
            "created_at": row[6],
            "updated_at": row[7] if len(row) > 7 else row[6],
            "summary": row[8] if len(row) > 8 and row[8] else "",
        } for row in rows]

        return {"code": 0, "message": "success", "data": {"novel_id": novel_id, "chapters": chapters, "total": len(chapters)}}
    except Exception as e:
        logger.error(f"获取章节列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/{novel_id}/chapters/{chapter_id}")
async def get_single_chapter(novel_id: str, chapter_id: str):
    """获取单个章节（含完整正文内容）"""
    db = await get_db()
    try:
        # 发布状态列由版本服务幂等补齐（旧库可能还没有），读之前先自愈，避免整章读不出来。
        await chapter_versions.ensure_schema(db)
        # 显式列名 + 按列名取值：chapters 的物理列序含 ALTER 历史（content_hash 在 created_at 之前、
        # summary 在末尾），一旦按位取列就会静默串位，因此这里不依赖任何物理顺序。
        async with db.execute(
            """SELECT id, novel_id, title, content, chapter_number, word_count,
                      status, summary, created_at, updated_at, published_at, published_version
               FROM chapters WHERE id=? AND novel_id=?""",
            (chapter_id, novel_id),
        ) as cursor:
            row = await cursor.fetchone()
            col_names = [desc[0] for desc in cursor.description]
        if not row:
            raise HTTPException(status_code=404, detail="章节不存在")
        chapter = dict(zip(col_names, row))
        return {"code": 0, "message": "success", "data": {
            "id": chapter["id"],
            "novel_id": chapter["novel_id"],
            "title": chapter["title"],
            "content": chapter["content"],
            "chapter_number": chapter["chapter_number"],
            "word_count": chapter["word_count"],
            "status": chapter["status"],
            "created_at": chapter["created_at"],
            "updated_at": chapter.get("updated_at") or chapter["created_at"],
            "summary": chapter.get("summary") or "",
            # 发布状态：published_version 为 0 表示从未发布（编辑页据此显示「已发布」）
            "published_at": chapter.get("published_at") or "",
            "published_version": chapter.get("published_version") or 0,
        }}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/{novel_id}/chapters")
async def create_chapter(novel_id: str, request: CreateChapterRequest):
    """创建章节"""
    db = await get_db()
    try:
        # BEGIN IMMEDIATE：前置获取写锁，避免与后台摄取任务并发写时升级锁冲突
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        # 书不存在不许建章：旧实现不校验 novel_id，往不存在的书里建章也报
        # success、章节成孤儿（编辑器严查实测 106 章孤儿）。与 GET 小说/
        # publish 等端点同口径 404。
        async with db.execute("SELECT 1 FROM novels WHERE id=?", (novel_id,)) as _nc:
            if await _nc.fetchone() is None:
                await db.execute("ROLLBACK")
                raise HTTPException(status_code=404, detail="小说不存在")
        now = datetime.now().isoformat()
        word_count = calculate_notepad_length(request.content) if request.content else 0
        chapter_id = request.id or str(int(datetime.now().timestamp() * 1000))

        # 章节号分配（长篇残留线C）：建书自带空模板章 chapter_number=1，
        # 旧实现自建第1章与之重号、自动编号把真第1章挤成第2章、导出带空章。
        # 规则：①显式号命中空占位章 → 复用该行落正文；②全书仅一章且为空
        # 占位 → 复用为第1章（前端「新建章节」order=2 同样落回占位）；
        # ③显式号与非空章碰撞（中间插入）→ 后续章号整体 +1 让位，绝不重号。
        async with db.execute(
            "SELECT id, chapter_number, COALESCE(content, ''), COALESCE(title, '') "
            "FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC, id ASC",
            (novel_id,),
        ) as cursor:
            existing_rows = await cursor.fetchall()

        def _is_empty_placeholder(content: str) -> bool:
            return not re.sub(r"<[^>]*>|&nbsp;|\s", "", content or "")

        placeholders = [r for r in existing_rows if _is_empty_placeholder(r[2])]
        reused_placeholder_id = None
        if request.chapter_number is not None:
            chapter_number = int(request.chapter_number)
            hit = next((r for r in placeholders if int(r[1] or 0) == chapter_number), None)
            if hit is not None:
                reused_placeholder_id = str(hit[0])
            elif len(existing_rows) == 1 and placeholders and chapter_number <= 2:
                reused_placeholder_id = str(placeholders[0][0])
                chapter_number = int(placeholders[0][1] or 1)
        elif len(existing_rows) == 1 and placeholders:
            reused_placeholder_id = str(placeholders[0][0])
            chapter_number = int(placeholders[0][1] or 1)
        else:
            chapter_number = max((int(r[1] or 0) for r in existing_rows), default=0) + 1

        # 阶段 10-1：首次保存即写入内容哈希（变化检测基准）
        content_hash = ""
        if request.content:
            from app.services.world_incremental_extractor import compute_content_hash
            content_hash = compute_content_hash(request.content)

        if reused_placeholder_id is not None:
            chapter_id = reused_placeholder_id
            await _retry_on_db_locked(
                lambda: db.execute(
                    """UPDATE chapters SET title=?, content=?, chapter_number=?, word_count=?,
                       content_hash=?, updated_at=? WHERE id=? AND novel_id=?""",
                    (request.title or "第一章", request.content, chapter_number,
                     word_count, content_hash, now, chapter_id, novel_id)
                )
            )
        else:
            if request.chapter_number is not None and any(
                int(r[1] or 0) == chapter_number for r in existing_rows
            ):
                # 中间插入让位：碰撞点及之后整体后移一位
                await _retry_on_db_locked(
                    lambda: db.execute(
                        "UPDATE chapters SET chapter_number=chapter_number+1 "
                        "WHERE novel_id=? AND chapter_number>=?",
                        (novel_id, chapter_number),
                    )
                )
            await _retry_on_db_locked(
                lambda: db.execute(
                    """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, content_hash, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                    (chapter_id, novel_id, request.title, request.content, chapter_number, word_count, content_hash, now, now)
                )
            )
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))

        # 更新小说字数
        await _update_novel_word_count(db, novel_id)

        # 阶段 10-1 摄取门控：新章节首次保存即语义级（旧内容为空），触发增量提取（后台异步执行，绝不阻塞创建响应）
        is_test_env = bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("TESTING") == "1")
        if request.content and not is_test_env:
            try:
                from app.services.world_incremental_extractor import classify_content_change, extract_chapter_incremental
                if classify_content_change("", request.content) == "semantic":
                    async def _bg_create_extract():
                        try:
                            await extract_chapter_incremental(
                                str(novel_id), _safe_int(chapter_id), int(chapter_number), request.content
                            )
                        except Exception as e:
                            logger.warning(f"[摄取] 创建章节触发增量提取失败 novel={novel_id} ch={chapter_id}: {e}")
                    asyncio.create_task(_bg_create_extract())
            except Exception as e:
                logger.warning(f"[摄取] 创建章节触发增量提取失败 novel={novel_id} ch={chapter_id}: {e}")

        # 更新 FTS5 索引（触发器可能已处理，但显式确保索引最新）
        try:
            from app.services.fts5_search import fts_engine
            await fts_engine.ensure_index(novel_id)
        except Exception as e:
            logger.warning(f"[FTS5] 创建章节后索引更新失败: {e}")

        return {
            "code": 0, "message": "success",
            "data": {
                "id": chapter_id, "novel_id": novel_id,
                "title": request.title or ("第一章" if reused_placeholder_id else request.title),
                "content": request.content,
                "chapter_number": chapter_number, "word_count": word_count,
                "status": "draft", "created_at": now,
                "reused_placeholder": reused_placeholder_id is not None,
            }
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if isinstance(e, HTTPException):
            raise
        logger.error(f"创建章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.put("/{novel_id}/chapters/{chapter_id}")
async def update_chapter(
    novel_id: str,
    chapter_id: str,
    request: UpdateChapterRequest,
    background_tasks: BackgroundTasks,
):
    """更新章节
    
    阶段 10-1 摄取门控：
    - 保存时写入 content_hash（变化检测基准）
    - 内容实际变化才触发 Silverfish 后台扫描
    - 语义级变化触发增量世界观提取（错别字/标点级不触发）
    - 章节原文永不被 AI 修改
    """
    db = await get_db()
    try:
        # BEGIN IMMEDIATE：前置获取写锁（busy_timeout 内等待后台摄取任务释放），
        # 避免 WAL 下「读事务升级写锁」在提交窗口直接 SQLITE_BUSY，并保证预读-写入原子。
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        # 章不存在不许报保存成功：旧实现 UPDATE 影响 0 行也返回 success，
        # 还给幽灵章写一条版本快照（编辑器严查实测）。save-beacon 同走
        # 本实现，一并真 404，前端保存失败明示而非假已保存。
        async with db.execute(
            "SELECT 1 FROM chapters WHERE id=? AND novel_id=?", (chapter_id, novel_id)
        ) as _cc:
            if await _cc.fetchone() is None:
                await db.execute("ROLLBACK")
                raise HTTPException(status_code=404, detail="章节不存在")
        if request.base_updated_at and request.content is not None:
            async with db.execute(
                "SELECT content, updated_at FROM chapters WHERE id=? AND novel_id=?",
                (chapter_id, novel_id),
            ) as _bc:
                _brow = await _bc.fetchone()
            if _brow and str(_brow[1] or "") != str(request.base_updated_at) \
                    and (_brow[0] or "") != request.content:
                await db.execute("ROLLBACK")
                raise HTTPException(
                    status_code=409,
                    detail="这一章已被其他窗口或设备修改，为避免覆盖对方改动，本次保存已暂停",
                )
        updates = []
        values = []
        chapter_content = ""
        for field, value in request.model_dump(exclude_none=True).items():
            if field == "base_updated_at":
                continue
            if field == "content":
                # 更新字数（使用记事本标准，剥离 HTML 标签）
                updates.append("word_count=?")
                values.append(calculate_notepad_length(value) if value else 0)
                chapter_content = value or ""
            updates.append(f"{field}=?")
            values.append(value)

        if not updates:
            return {"code": 0, "message": "success", "data": {"id": chapter_id}}

        # 阶段 10-1 摄取门控：读取旧内容/旧哈希/章节号，分级判定变化类型
        change_kind = "unchanged"
        chapter_number = 1
        if request.content is not None:
            from app.services.world_incremental_extractor import classify_content_change, compute_content_hash

            async with db.execute(
                "SELECT content, content_hash, chapter_number FROM chapters WHERE id=? AND novel_id=?",
                (chapter_id, novel_id),
            ) as cursor:
                row = await cursor.fetchone()
            old_content = (row[0] or "") if row else ""
            chapter_number = (row[2] or 1) if row else 1
            new_hash = compute_content_hash(chapter_content)
            updates.append("content_hash=?")
            values.append(new_hash)
            change_kind = classify_content_change(old_content, chapter_content)

        _saved_at = datetime.now().isoformat()
        updates.append("updated_at=?")
        values.append(_saved_at)
        values.append(chapter_id)

        await _retry_on_db_locked(
            lambda: db.execute(
                f"UPDATE chapters SET {', '.join(updates)} WHERE id=? AND novel_id=?", values + [novel_id]
            )
        )
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))

        # 更新小说字数
        await _update_novel_word_count(db, novel_id)

        # 版本快照（best-effort）：正文已经落库，版本记录是附加资产 —— 写失败只记 ERROR，
        # 绝不让正文保存失败（正文保存是用户唯一在等的事）。
        if request.content is not None:
            try:
                await chapter_versions.append_version(
                    db,
                    novel_id=novel_id,
                    chapter_id=chapter_id,
                    content=chapter_content,
                    source=chapter_versions.SOURCE_MANUAL,
                )
            except Exception as e:
                logger.error(f"[版本] 正文已保存，但版本快照写入失败 novel={novel_id} ch={chapter_id}: {e}")

        # 阶段 10-1：内容实际变化才触发后台扫描与语义提取；
        # 错别字/标点级（textual）不触发，仅更新哈希；测试环境绕过大模型与重型扫描，避免测试阻塞。
        is_test_env = bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("TESTING") == "1")
        if request.content is not None and change_kind != "unchanged" and chapter_content and not is_test_env:
            # Silverfish: 触发后台静默扫描（仅当内容有变化时）
            background_tasks.add_task(
                _run_silverfish_scan,
                _safe_int(novel_id),
                _safe_int(chapter_id),
                chapter_content,
            )
            # 语义级变化 → 增量摄取（0-token 规则层先行，内部后台异步执行，绝不阻塞正文保存）
            if change_kind == "semantic":
                async def _bg_extract():
                    try:
                        from app.services.world_incremental_extractor import extract_chapter_incremental
                        await extract_chapter_incremental(
                            str(novel_id), _safe_int(chapter_id), int(chapter_number), chapter_content
                        )
                    except Exception as e:
                        logger.warning(f"[摄取] 章节保存触发增量提取失败 novel={novel_id} ch={chapter_id}: {e}")
                asyncio.create_task(_bg_extract())

            # P6 创作方法论自动触发：内容有实际变化时，后台 0-token 跑 conflict_delta
            # 信号，按维度路由四方法（矛盾≥2维 / 认知 / 立场 / 切片），每次保存最多
            # 1 次 LLM（origin=system_auto，成本幂等指纹去重）。全程异常隔离——
            # 分析失败绝不影响章节保存；分析只落库，绝不修改正文。
            try:
                from app.services.methodology.methodology_trigger import (
                    schedule_auto_methodology_analysis,
                )
                schedule_auto_methodology_analysis(
                    background_tasks, str(novel_id), "", chapter_content, int(chapter_number or 1)
                )
            except Exception as e:
                logger.warning(f"[方法论] 自动触发调度失败（不影响保存）: {e}")

        # 更新 FTS5 索引（触发器可能已处理，但显式确保索引最新）
        try:
            from app.services.fts5_search import fts_engine
            await fts_engine.ensure_index(novel_id)
        except Exception as e:
            logger.warning(f"[FTS5] 更新章节后索引更新失败: {e}")

        return {
            "code": 0,
            "message": "success",
            "data": {"id": chapter_id, "novel_id": novel_id, "updated_at": _saved_at},
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if isinstance(e, HTTPException):
            raise
        logger.error(f"更新章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/{chapter_id}/save-beacon")
async def save_chapter_beacon(
    novel_id: str,
    chapter_id: str,
    request: UpdateChapterRequest,
    background_tasks: BackgroundTasks,
):
    """P0-1 离开兜底：sendBeacon 只能 POST，大章正文离开页面时走这里，
    语义与 PUT 更新章节完全一致（同一实现，不另写一份保存逻辑）。"""
    return await update_chapter(novel_id, chapter_id, request, background_tasks)


async def _run_silverfish_scan(novel_id: int, chapter_id: int, chapter_content: str):
    """Silverfish 后台静默扫描任务包装器"""
    from app.core.database import get_standalone_db
    from app.services.text_scanner import trigger_global_scan_task

    db = await get_standalone_db()
    try:
        await trigger_global_scan_task(novel_id, chapter_id, chapter_content, db)
    except Exception as e:
        logger.error(f"[Silverfish] 后台扫描任务异常: {e}")
    finally:
        await db.close()


# ============================================================
# 章节版本与发布：/novel/{novel_id}/chapters/{chapter_id}/versions | publish
#
# 版本表（pf_chapter_versions）是「附加资产」：这里任何失败都不影响正文保存链路。
# 版本号 version 由服务层按 (novel_id, chapter_id) 递增，删除章节不会回收版本。
# ============================================================

class PublishChapterRequest(BaseModel):
    """发布请求：version 省略时发布最新一版。"""
    version: Optional[int] = None


class CreateSnapshotRequest(BaseModel):
    note: Optional[str] = "手动快照"
    content: Optional[str] = None


class RollbackChapterVersionRequest(BaseModel):
    version: int


async def _require_chapter(db, novel_id: str, chapter_id: str) -> None:
    async with db.execute(
        "SELECT 1 FROM chapters WHERE id=? AND novel_id=?", (chapter_id, novel_id)
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="章节不存在")


@router.get("/{novel_id}/chapters/{chapter_id}/versions")
async def list_chapter_versions(novel_id: str, chapter_id: str):
    """章节版本列表：按 version **倒序**，每项只有 version/created_at/word_count/source/published。

    刻意不返回正文：一版正文可能上万字，列表接口带全文会把响应撑爆。
    读单版正文用 GET .../versions/{version}。
    """
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        versions = await chapter_versions.list_versions(db, novel_id, chapter_id)
        return {"code": 0, "message": "success", "data": versions}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[版本] 获取版本列表失败 novel={novel_id} ch={chapter_id}: {e}")
        raise HTTPException(status_code=500, detail="版本记录暂时无法获取，请稍后再试")
    finally:
        await db.close()


@router.get("/{novel_id}/chapters/{chapter_id}/versions/{version}")
async def get_chapter_version(novel_id: str, chapter_id: str, version: int):
    """单版详情（含正文全文）。版本不存在 ⇒ 404。"""
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        data = await chapter_versions.get_version(db, novel_id, chapter_id, version)
        if data is None:
            raise HTTPException(status_code=404, detail="版本不存在")
        return {"code": 0, "message": "success", "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[版本] 获取版本 {version} 失败 novel={novel_id} ch={chapter_id}: {e}")
        raise HTTPException(status_code=500, detail="版本记录暂时无法获取，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/{chapter_id}/publish")
async def publish_chapter_version(
    novel_id: str,
    chapter_id: str,
    request: Optional[PublishChapterRequest] = None,
):
    """发布某版（body 可带 version；省略则发布最新一版）⇒ 写 published_at + published_version。"""
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        wanted = request.version if request is not None else None
        try:
            result = await chapter_versions.publish_version(db, novel_id, chapter_id, wanted)
        except chapter_versions.EmptyChapterVersionError:
            raise HTTPException(status_code=422, detail="正文为空，不能标记定稿")
        if result is None:
            raise HTTPException(status_code=404, detail="版本不存在")
        return {"code": 0, "message": "success", "data": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[版本] 发布失败 novel={novel_id} ch={chapter_id}: {e}")
        raise HTTPException(status_code=500, detail="发布暂时未成功，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/{chapter_id}/snapshots")
async def create_chapter_snapshot(
    novel_id: str,
    chapter_id: str,
    request: Optional[CreateSnapshotRequest] = None,
):
    """手动标记章节版本：保存时已自动留版本，这里只给当前正文加备注标记。

    批4B 类别1/4：正文与最新版本相同不再重复建一版（原 skip_if_same=False
    每次点都堆一版相同内容）；改为把备注写到最新版本上并返回 deduped。
    """
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        note = request.note if request and request.note else "手动快照"
        content = request.content if request and request.content is not None else None
        if content is None:
            async with db.execute(
                "SELECT content FROM chapters WHERE id=? AND novel_id=?",
                (chapter_id, novel_id),
            ) as cursor:
                row = await cursor.fetchone()
                content = row[0] if row else ""
        version_no = await chapter_versions.append_version(
            db,
            novel_id=novel_id,
            chapter_id=chapter_id,
            content=content,
            source=note,
            skip_if_same=True,
        )
        deduped = version_no is None
        if deduped:
            version_no = await chapter_versions.annotate_latest_version(
                db, novel_id=novel_id, chapter_id=chapter_id, note=note,
            )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"version": version_no, "deduped": deduped}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[快照] 创建快照失败 novel={novel_id} ch={chapter_id}: {e}")
        raise HTTPException(status_code=500, detail="快照创建暂时未成功，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/{chapter_id}/rollback")
async def rollback_chapter_version(
    novel_id: str,
    chapter_id: str,
    request: RollbackChapterVersionRequest,
):
    """回滚至指定历史版本：恢复 chapters 表正文与字数，并生成一条回滚标记快照。"""
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        ver_data = await chapter_versions.get_version(db, novel_id, chapter_id, request.version)
        if ver_data is None:
            raise HTTPException(status_code=404, detail="版本不存在")
        target_content = ver_data.get("content") or ""
        word_count = calculate_notepad_length(target_content)
        now = datetime.now().isoformat()
        await db.execute(
            "UPDATE chapters SET content=?, word_count=?, updated_at=? WHERE id=? AND novel_id=?",
            (target_content, word_count, now, chapter_id, novel_id),
        )
        # 生成一条 rollback 标记快照，记录回滚溯源
        await chapter_versions.append_version(
            db,
            novel_id=novel_id,
            chapter_id=chapter_id,
            content=target_content,
            source=f"rollback_v{request.version}",
            skip_if_same=False,
        )
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {
                "version": request.version,
                "content": target_content,
                "word_count": word_count,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[回滚] 章节回滚失败 novel={novel_id} ch={chapter_id} v={request.version}: {e}")
        raise HTTPException(status_code=500, detail="版本回滚暂时未成功，请稍后再试")
    finally:
        await db.close()



# ============================================================
# 番茄小说平台作品绑定与发布助手：/novel/{novel_id}/binding/fanqie & chapters/{chapter_id}/fanqie/*
# ============================================================

class BindFanqieRequest(BaseModel):
    book_id: str
    book_name: Optional[str] = ""
    author_name: Optional[str] = ""


@router.get("/{novel_id}/binding/fanqie")
async def get_fanqie_binding(novel_id: str):
    """获取当前作品与番茄小说的绑定状态"""
    from app.services.author_platform_service import author_platform_service
    binding = author_platform_service.get_novel_binding(novel_id)
    return {
        "code": 0,
        "message": "success",
        "data": binding or {"bound": False, "novel_id": novel_id}
    }


@router.post("/{novel_id}/binding/fanqie")
async def bind_fanqie_book(novel_id: str, payload: BindFanqieRequest):
    """绑定番茄小说作品"""
    from app.services.author_platform_service import author_platform_service
    if not payload.book_id:
        raise HTTPException(status_code=400, detail="番茄作品ID不能为空")
    try:
        record = author_platform_service.save_novel_binding(novel_id, {
            "book_id": payload.book_id,
            "book_name": payload.book_name,
            "author_name": payload.author_name,
        })
        return {"code": 0, "message": "success", "data": record}
    except Exception as e:
        logger.error(f"[番茄绑定] 绑定失败 novel={novel_id}: {e}")
        raise HTTPException(status_code=500, detail="绑定作品失败，请稍后再试")


@router.delete("/{novel_id}/binding/fanqie")
async def unbind_fanqie_book(novel_id: str):
    """解除番茄小说作品绑定"""
    from app.services.author_platform_service import author_platform_service
    ok = author_platform_service.remove_novel_binding(novel_id)
    return {"code": 0, "message": "success", "data": {"unbound": ok}}


@router.get("/{novel_id}/chapters/{chapter_id}/fanqie/preview")
async def preview_chapter_for_fanqie(novel_id: str, chapter_id: str):
    """发布助手：获取章节规范化清洗后的排版预览及合规校验"""
    from app.services.author_platform_service import author_platform_service
    db = await get_db()
    try:
        await _require_chapter(db, novel_id, chapter_id)
        async with db.execute(
            "SELECT title, content FROM chapters WHERE id=? AND novel_id=?",
            (chapter_id, novel_id)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="章节不存在")
            title = row[0] or ""
            content = row[1] or ""
        
        binding = author_platform_service.get_novel_binding(novel_id)
        preview_data = author_platform_service.format_chapter_for_fanqie(title, content)
        preview_data["binding"] = binding
        return {"code": 0, "message": "success", "data": preview_data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[发布助手] 预览排版失败 novel={novel_id} ch={chapter_id}: {e}")
        raise HTTPException(status_code=500, detail="章节排版解析失败，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/reorder")
async def reorder_chapters(novel_id: str, request: ReorderChaptersRequest):
    """批量重排章节序号（拖拽/删章/恢复后连续编号）。

    旧前端逐章 PUT 改序号：删/恢复一章后面上百章都要改，上百个请求
    串行/并发打后端（每个还更新全书字数），目录长时间重号且卡。
    这里单事务一次写完：要么全成、要么全不成；BEGIN IMMEDIATE 先拿
    写锁，锁冲突重试后明示 503。
    """
    ids = [str(i) for i in request.chapter_ids]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="章节顺序里有重复章节")
    db = await get_db()
    try:
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        cursor = await db.execute(
            "SELECT id FROM chapters WHERE novel_id=?", (novel_id,))
        existing = {str(r[0]) for r in await cursor.fetchall()}
        missing = [i for i in ids if i not in existing]
        if missing:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="有章节不存在，顺序未保存，请刷新目录重试")
        for idx, cid in enumerate(ids):
            await db.execute(
                "UPDATE chapters SET chapter_number=? WHERE id=? AND novel_id=?",
                (idx + 1, cid, novel_id),
            )
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))
        return {"code": 0, "message": "success", "data": {"reordered": len(ids)}}
    except HTTPException:
        raise
    except aiosqlite.OperationalError as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            raise HTTPException(status_code=503, detail="正有其他操作在写这本书，顺序未保存，请稍后重试")
        logger.error(f"批量重排章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"批量重排章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.delete("/{novel_id}/chapters/{chapter_id}")
async def delete_chapter(novel_id: str, chapter_id: str):
    """删除章节（删除前先存入回收站，支持恢复）。

    并发纪律（批3修偶发500）：必须 BEGIN IMMEDIATE 先拿写锁再读。
    旧实现是普通 BEGIN（延迟事务）：先 SELECT 章节、再 INSERT 回收站时
    才升级写锁；若 AI 识别等并发写在中间提交过 chapters，SQLite 直接报
    database is locked（BUSY_SNAPSHOT，busy_timeout 不重试）→ 500。
    回收站写入与删章同一事务：要么都成、要么都不成，不许删了却没回收站
    副本（旧实现吞掉回收站失败继续删，等于删一半）。锁冲突重试后仍失败
    明示 503 请重试，不报 500、不假装删成功。
    """
    import uuid
    db = await get_db()
    recycle_id = str(uuid.uuid4())
    try:
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        cursor = await db.execute(
            "SELECT * FROM chapters WHERE id=? AND novel_id=?",
            (chapter_id, novel_id),
        )
        chapter_row = await cursor.fetchone()
        if not chapter_row:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="章节不存在或已删除")
        col_names = [desc[0] for desc in cursor.description]
        chapter_data = dict(zip(col_names, chapter_row))
        # 确保 recycle_bin 表存在（幂等，兼容未迁移环境）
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
        await db.execute(
            """INSERT INTO recycle_bin
               (id, novel_id, chapter_id, item_type, original_data, original_path, deleted_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                recycle_id,
                novel_id,
                chapter_id,
                "chapter",
                json.dumps(chapter_data, ensure_ascii=False, default=str),
                f"/novel/{novel_id}/chapters/{chapter_id}",
                datetime.now().isoformat(),
                None,
            ),
        )
        await db.execute("DELETE FROM chapters WHERE id=? AND novel_id=?", (chapter_id, novel_id))
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))

        # 更新小说字数（内部已吞错，不影响删除结果）
        await _update_novel_word_count(db, novel_id)

        # 更新 FTS5 索引（触发器可能已处理，但显式确保索引最新）
        try:
            from app.services.fts5_search import fts_engine
            await fts_engine.ensure_index(novel_id)
        except Exception as e:
            logger.warning(f"[FTS5] 删除章节后索引更新失败: {e}")

        return {"code": 0, "message": "success",
                "data": {"deleted_id": chapter_id, "recycle_id": recycle_id}}
    except HTTPException:
        raise
    except aiosqlite.OperationalError as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            logger.warning(f"删除章节遇数据库锁（已重试）novel={novel_id} ch={chapter_id}: {e}")
            raise HTTPException(status_code=503, detail="正有其他操作在写这本书，章节未删除，请稍后重试")
        logger.error(f"删除章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"删除章节失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 工具函数 ----------

async def _generate_chapter_summary(chapter_title: str, chapter_content: str) -> str:
    """
    调用 LLM 生成单个章节的内容摘要。

    摘要要求：
    - 200-300 字概括章节核心内容
    - 包含主要事件、角色行动、关键转折
    - 不包含评价或建议，仅客观概述
    """
    from app.core.llm_helper import call_llm

    # 剥离 HTML 标签
    import re as _re
    plain_text = _re.sub(r'<[^>]+>', '', chapter_content or "")
    if not plain_text.strip():
        return "（章节内容为空，无法生成摘要）"

    # 限制输入长度，避免超出 Token 上限
    max_input = 8000
    if len(plain_text) > max_input:
        plain_text = plain_text[:max_input] + "...(内容截断)"

    system_prompt = get_prompt("chapter_summary_editor", """你是专业的小说编辑助手。请为给定的章节生成简洁的内容摘要。

要求：
1. 200-300字，客观概述章节核心内容
2. 包含：主要事件、角色行动、关键转折
3. 不包含评价、建议或分析，仅客观叙述
4. 使用第三人称
5. 直接输出摘要正文，不要加标题或格式标记""")

    user_prompt = f"章节标题：{chapter_title}\n\n章节内容：\n{plain_text}"

    try:
        result = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=500,
        )
        return result.strip() if result else "（AI 未返回有效摘要）"
    except Exception as e:
        logger.error(f"[章节摘要] LLM 调用失败: {e}")
        return f"（摘要生成失败: {str(e)[:100]}）"


# ---------- 章节摘要生成 ----------

class GenerateSummaryRequest(BaseModel):
    """单章摘要生成请求"""
    chapter_id: Optional[str] = None  # 指定章节ID，为空则生成当前章节


@router.post("/{novel_id}/chapters/{chapter_id}/generate-summary")
async def generate_chapter_summary(novel_id: str, chapter_id: str):
    """
    AI 生成单个章节的内容摘要。

    调用 LLM 分析章节正文，生成 200-300 字的客观内容概述，
    存储到 chapters.summary 字段。
    """
    db = await get_db()
    try:
        # 获取章节内容
        async with db.execute(
            "SELECT title, content FROM chapters WHERE id=? AND novel_id=?",
            (chapter_id, novel_id)
        ) as cursor:
            row = await cursor.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="章节不存在")

        title, content = row[0], row[1] or ""

        # 调用 AI 生成摘要
        summary = await _generate_chapter_summary(title, content)

        # 存储摘要
        await db.execute("BEGIN")
        _cur = await db.execute(
            "UPDATE chapters SET summary=?, updated_at=? WHERE id=? AND novel_id=?",
            (summary, datetime.now().isoformat(), chapter_id, novel_id)
        )
        if _cur.rowcount == 0:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="章节不存在")
        await db.execute("COMMIT")

        return {
            "code": 0,
            "message": "success",
            "data": {
                "chapter_id": chapter_id,
                "title": title,
                "summary": summary,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"[章节摘要] 单章生成失败: {e}")
        raise HTTPException(status_code=500, detail=f"摘要生成失败: {e}")
    finally:
        await db.close()


@router.post("/{novel_id}/chapters/batch-summary")
async def batch_generate_summaries(novel_id: str):
    """
    批量 AI 生成所有章节的内容摘要。

    遍历小说的全部章节，逐章调用 LLM 生成摘要。
    跳过已有摘要且内容未变更的章节（除非 force=true）。
    """
    db = await get_db()
    try:
        # 获取所有章节
        async with db.execute(
            "SELECT id, title, content, summary FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC",
            (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()

        if not rows:
            raise HTTPException(status_code=404, detail="该小说暂无章节")

        results = []
        total = len(rows)

        for idx, row in enumerate(rows):
            ch_id, title, content, existing_summary = row[0], row[1], row[2] or "", row[3] or ""

            # 跳过空内容章节
            import re as _re
            plain_text = _re.sub(r'<[^>]+>', '', content).strip()
            if not plain_text:
                results.append({
                    "chapter_id": ch_id,
                    "title": title,
                    "summary": "（章节内容为空）",
                    "status": "skipped",
                    "progress": f"{idx + 1}/{total}",
                })
                continue

            # 生成摘要
            try:
                summary = await _generate_chapter_summary(title, content)
            except Exception as e:
                logger.error(f"[章节摘要] 第 {idx + 1} 章 '{title}' 生成失败: {e}")
                summary = f"（摘要生成失败: {str(e)[:80]}）"

            # 存储摘要
            await db.execute(
                "UPDATE chapters SET summary=? WHERE id=? AND novel_id=?",
                (summary, ch_id, novel_id)
            )
            await db.commit()

            results.append({
                "chapter_id": ch_id,
                "title": title,
                "summary": summary,
                "status": "generated",
                "progress": f"{idx + 1}/{total}",
            })

        return {
            "code": 0,
            "message": "success",
            "data": {
                "novel_id": novel_id,
                "total": total,
                "generated": len([r for r in results if r["status"] == "generated"]),
                "skipped": len([r for r in results if r["status"] == "skipped"]),
                "summaries": results,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[章节摘要] 批量生成失败: {e}")
        raise HTTPException(status_code=500, detail=f"批量摘要生成失败: {e}")
    finally:
        await db.close()


@router.put("/{novel_id}/chapters/{chapter_id}/summary")
async def update_chapter_summary(novel_id: str, chapter_id: str, summary: str = ""):
    """手动更新章节摘要（用户编辑后保存）"""
    db = await get_db()
    try:
        await db.execute("BEGIN")
        _cur = await db.execute(
            "UPDATE chapters SET summary=?, updated_at=? WHERE id=? AND novel_id=?",
            (summary, datetime.now().isoformat(), chapter_id, novel_id)
        )
        if _cur.rowcount == 0:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="章节不存在")
        await db.execute("COMMIT")

        return {
            "code": 0,
            "message": "success",
            "data": {"chapter_id": chapter_id, "summary": summary},
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if isinstance(e, HTTPException):
            raise
        logger.error(f"[章节摘要] 更新失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 批量章节摘要异步管线（Summary Pipeline） ----------

class SummaryPipelineRequest(BaseModel):
    """摘要管线请求"""
    chapter_ids: Optional[List[str]] = None  # 指定章节 ID，为空则全部
    force_regenerate: Optional[bool] = False  # 强制重新生成已有摘要
    model: Optional[str] = ""  # LLM 模型
    provider: Optional[str] = "deepseek"
    api_key: Optional[str] = ""
    base_url: Optional[str] = ""


@router.post("/{novel_id}/summary-pipeline")
async def trigger_summary_pipeline(novel_id: str, request: SummaryPipelineRequest):
    """
    触发批量章节摘要异步生成管线（Celery 异步任务）。

    - 通过 Celery 异步执行，立即返回 task_id
    - 使用 GET /novel/summary-status/{task_id} 查询进度
    - 如果 Celery 不可用，回退到同步执行模式
    """
    # 检查小说是否存在
    db = await get_db()
    try:
        async with db.execute("SELECT id, title FROM novels WHERE id=?", (novel_id,)) as cursor:
            novel_row = await cursor.fetchone()
        if not novel_row:
            raise HTTPException(status_code=404, detail="作品不存在")
    finally:
        await db.close()

    options = {
        "force_regenerate": request.force_regenerate or False,
        "model": request.model or "",
        "provider": request.provider or "deepseek",
        "api_key": request.api_key or "",
        "base_url": request.base_url or "",
    }

    # 尝试通过 Celery 异步执行
    try:
        from app.tasks.summary_pipeline import generate_chapter_summaries
        task = generate_chapter_summaries.delay(
            novel_id=novel_id,
            chapter_ids=request.chapter_ids,
            options=options,
        )
        return {
            "code": 0,
            "message": "摘要管线已启动（异步执行中）",
            "data": {
                "task_id": task.id,
                "novel_id": novel_id,
                "mode": "async",
                "status_query_url": f"/api/novel/summary-status/{task.id}",
            }
        }
    except Exception as e:
        logger.warning(f"[摘要管线] Celery 不可用，回退到同步模式: {e}")
        # Celery 不可用 — 回退到已有的同步批量端点
        return await batch_generate_summaries(novel_id)


@router.get("/summary-status/{task_id}")
async def get_summary_pipeline_status(task_id: str):
    """
    查询摘要管线任务状态。

    返回 Celery 任务的当前进度信息。
    """
    try:
        from app.tasks.summary_pipeline import generate_chapter_summaries
        from celery.result import AsyncResult

        task = AsyncResult(task_id, app=generate_chapter_summaries.app)

        if task.state == "PENDING":
            return {
                "code": 0,
                "data": {
                    "task_id": task_id,
                    "status": "pending",
                    "message": "任务等待中...",
                }
            }
        elif task.state == "PROCESSING":
            info = task.info if isinstance(task.info, dict) else {}
            return {
                "code": 0,
                "data": {
                    "task_id": task_id,
                    "status": "processing",
                    "current": info.get("current", 0),
                    "total": info.get("total", 0),
                    "current_chapter_title": info.get("current_chapter_title", ""),
                    "completed_chapters": info.get("completed_chapters", []),
                    "errors": info.get("errors", []),
                    "elapsed_seconds": info.get("elapsed_seconds", 0),
                }
            }
        elif task.state == "SUCCESS":
            info = task.info if isinstance(task.info, dict) else {}
            return {
                "code": 0,
                "data": {
                    "task_id": task_id,
                    "status": "completed",
                    **info,
                }
            }
        elif task.state == "FAILURE":
            info = task.info if isinstance(task.info, dict) else {"error": str(task.info)}
            return {
                "code": 1,
                "data": {
                    "task_id": task_id,
                    "status": "failed",
                    "error": info.get("error", "任务执行失败"),
                }
            }
        else:
            return {
                "code": 0,
                "data": {
                    "task_id": task_id,
                    "status": task.state.lower(),
                    "message": f"任务状态: {task.state}",
                }
            }
    except ImportError:
        return {"code": 1, "message": "Celery 模块不可用"}
    except Exception as e:
        logger.error(f"[摘要管线] 查询状态失败: {e}")
        return {"code": 1, "message": f"查询状态失败: {e}"}


# ---------- 回收站 ----------

@router.get("/{novel_id}/recycle/list")
async def list_recycle_items(novel_id: str):
    """列出指定小说的回收站项目"""
    db = await get_db()
    try:
        # 确保 recycle_bin 表存在（幂等）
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
        cursor = await db.execute(
            "SELECT id, novel_id, chapter_id, item_type, original_path, deleted_at, expires_at, "
            "original_data FROM recycle_bin WHERE novel_id=? ORDER BY deleted_at DESC",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        col_names = [desc[0] for desc in cursor.description]
        items = []
        for row in rows:
            item = dict(zip(col_names, row))
            # 前端列表要能认出是哪一章：只带标题/章号/字数摘要，
            # original_data 含正文全文，不整份回给前端。
            raw = item.pop("original_data", None)
            title, chapter_number, word_count = "", None, None
            try:
                data = json.loads(raw or "{}")
                if isinstance(data, dict):
                    title = str(data.get("title") or "")
                    chapter_number = data.get("chapter_number")
                    wc = data.get("word_count")
                    if wc is None and isinstance(data.get("content"), str):
                        wc = len(data["content"])
                    word_count = wc
            except (json.JSONDecodeError, TypeError):
                pass
            item["title"] = title
            item["chapter_number"] = chapter_number
            item["word_count"] = word_count
            items.append(item)
        return {"code": 0, "message": "success", "data": {"items": items, "total": len(items)}}
    except Exception as e:
        logger.error(f"[回收站] 列出回收站失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/{novel_id}/recycle/restore/{item_id}")
async def restore_recycle_item(novel_id: str, item_id: str):
    """恢复回收站项目（将原始数据写回原表，并从回收站移除）"""
    db = await get_db()
    try:
        # BEGIN IMMEDIATE 先拿写锁：并发恢复同一条时串行执行，
        # 第二个进来时回收站那份已被删掉 → 404 明示，不会恢复出重复章；
        # 也避免延迟事务升级写锁撞 BUSY_SNAPSHOT 报 500（同删章）。
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        cursor = await db.execute(
            "SELECT * FROM recycle_bin WHERE id=? AND novel_id=?",
            (item_id, novel_id),
        )
        row = await cursor.fetchone()
        if not row:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="回收站里没有这一章（可能已恢复或已彻底删除）")
        col_names = [desc[0] for desc in cursor.description]
        item = dict(zip(col_names, row))
        original_data_raw = item.get("original_data") or "{}"
        try:
            original_data = json.loads(original_data_raw)
        except (json.JSONDecodeError, TypeError) as e:
            await db.execute("ROLLBACK")
            raise HTTPException(status_code=500, detail=f"原始数据解析失败: {e}")

        item_type = item.get("item_type", "chapter")
        if item_type == "chapter" and original_data:
            # 动态重建 INSERT 语句，使用原始数据的键作为列名
            columns = list(original_data.keys())
            if columns:
                col_str = ", ".join(columns)
                placeholders = ", ".join(["?"] * len(columns))
                values = [original_data[c] for c in columns]
                # INSERT OR REPLACE 避免主键冲突（若章节已存在则覆盖）
                await db.execute(
                    f"INSERT OR REPLACE INTO chapters ({col_str}) VALUES ({placeholders})",
                    values,
                )

        # 从回收站移除（与写回章节同一事务：恢复成功回收站那份必消失）
        await db.execute("DELETE FROM recycle_bin WHERE id=?", (item_id,))
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))

        # 恢复后更新字数与 FTS5 索引
        try:
            await _update_novel_word_count(db, novel_id)
        except Exception as e:
            logger.warning(f"[回收站] 恢复后更新字数失败: {e}")
        try:
            from app.services.fts5_search import fts_engine
            await fts_engine.ensure_index(novel_id)
        except Exception as e:
            logger.warning(f"[FTS5] 恢复章节后索引更新失败: {e}")

        return {"code": 0, "message": "success", "data": {"restored_id": item_id, "item_type": item_type}}
    except HTTPException:
        raise
    except aiosqlite.OperationalError as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            logger.warning(f"[回收站] 恢复遇数据库锁（已重试）novel={novel_id} item={item_id}: {e}")
            raise HTTPException(status_code=503, detail="正有其他操作在写这本书，未恢复，请稍后重试")
        logger.error(f"[回收站] 恢复项目失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"[回收站] 恢复项目失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.delete("/{novel_id}/recycle/empty")
async def empty_recycle_bin(novel_id: str):
    """清空指定小说的回收站"""
    db = await get_db()
    try:
        cursor = await db.execute("DELETE FROM recycle_bin WHERE novel_id=?", (novel_id,))
        await db.commit()
        return {"code": 0, "message": "success", "data": {"deleted_count": cursor.rowcount}}
    except Exception as e:
        logger.error(f"[回收站] 清空回收站失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.delete("/{novel_id}/recycle/{item_id}")
async def delete_recycle_item(novel_id: str, item_id: str):
    """彻底删除回收站中的单个项目"""
    db = await get_db()
    try:
        cursor = await db.execute(
            "DELETE FROM recycle_bin WHERE id=? AND novel_id=?",
            (item_id, novel_id),
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="回收站项目不存在")
        return {"code": 0, "message": "success", "data": {"deleted_id": item_id}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[回收站] 彻底删除项目失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 工具函数：字数统计 ----------

def _safe_int(value):
    """ID 兼容数字字符串与模板/端到端后缀（如 *_ch1、e2e_*）：可转 int 则转，否则原样。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return value



async def _update_novel_word_count(db: aiosqlite.Connection, novel_id: str):
    """更新小说的总字数"""
    try:
        await _retry_on_db_locked(lambda: db.execute("BEGIN IMMEDIATE"))
        async with db.execute(
            "SELECT COALESCE(SUM(word_count), 0) FROM chapters WHERE novel_id=?", (novel_id,)
        ) as cursor:
            row = await cursor.fetchone()
            total_words = row[0] if row else 0

        await _retry_on_db_locked(
            lambda: db.execute(
                "UPDATE novels SET word_count=?, updated_at=? WHERE id=?",
                (total_words, datetime.now().isoformat(), novel_id)
            )
        )
        await _retry_on_db_locked(lambda: db.execute("COMMIT"))
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"更新小说字数失败: {e}")


# ---------- 批量重新计算字数 ----------

@router.post("/{novel_id}/recalculate-word-count")
async def recalculate_word_count(novel_id: str):
    """批量重新计算所有章节的字数（记事本标准，剥离 HTML 标签）"""
    db = await get_db()
    try:
        await db.execute("BEGIN")
        
        # 获取所有章节
        async with db.execute(
            "SELECT id, content FROM chapters WHERE novel_id=?", (novel_id,)
        ) as cursor:
            chapters = await cursor.fetchall()
        
        updated_count = 0
        for chapter_id, content in chapters:
            if content:
                word_count = calculate_notepad_length(content)
                await db.execute(
                    "UPDATE chapters SET word_count=? WHERE id=? AND novel_id=?",
                    (word_count, chapter_id, novel_id)
                )
                updated_count += 1
        
        await db.execute("COMMIT")
        
        # 更新小说总字数
        await _update_novel_word_count(db, novel_id)
        
        # 获取更新后的总字数
        async with db.execute(
            "SELECT COALESCE(SUM(word_count), 0) FROM chapters WHERE novel_id=?", (novel_id,)
        ) as cursor:
            row = await cursor.fetchone()
            total_words = row[0] if row else 0
        
        return {
            "code": 0,
            "message": "success",
            "data": {
                "updated_chapters": updated_count,
                "total_word_count": total_words
            }
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"批量重新计算字数失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 批量重算所有小说字数 ----------

@router.post("/recalculate-all-word-counts")
async def recalculate_all_word_counts():
    """批量重新计算所有小说的总字数（从章节字数额外聚合）"""
    db = await get_db()
    try:
        await db.execute("BEGIN")
        # 获取所有小说 ID
        async with db.execute("SELECT id, title FROM novels") as cursor:
            novels = await cursor.fetchall()

        updated = []
        for row in novels:
            novel_id = row["id"]
            novel_title = row["title"]
            async with db.execute(
                "SELECT COALESCE(SUM(word_count), 0) FROM chapters WHERE novel_id=?",
                (novel_id,)
            ) as cursor:
                total = await cursor.fetchone()
                total_words = total[0] if total else 0

            await db.execute(
                "UPDATE novels SET word_count=? WHERE id=?",
                (total_words, novel_id)
            )
            updated.append({"id": novel_id, "title": novel_title, "word_count": total_words})

        await db.execute("COMMIT")
        return {
            "code": 0,
            "message": "success",
            "data": {
                "updated_count": len(updated),
                "novels": updated,
            }
        }
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"批量重算所有小说字数失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 封面上传 ----------

UPLOAD_DIR = settings.data_path / "uploads"


def _cleanup_novel_files(novel_id: str) -> int:
    """
    三层级联 - 第二层：文件系统级彻底粉碎
    清理指定小说的所有磁盘数据：封面文件 + 小说专属目录 + Vault 目录
    返回删除的文件/目录数量
    """
    deleted = 0

    # 清理封面文件（uploads 目录下的 cover_{novel_id}.*）
    if UPLOAD_DIR.exists():
        for ext in ('jpg', 'jpeg', 'png', 'webp'):
            cover_path = UPLOAD_DIR / f"cover_{novel_id}.{ext}"
            if cover_path.exists():
                try:
                    cover_path.unlink()
                    deleted += 1
                    logger.info(f"[文件清理] 已删除封面: {cover_path}")
                except Exception as e:
                    logger.warning(f"[文件清理] 删除封面失败 {cover_path}: {e}")

    # 清理小说专属数据目录（如果存在）
    novel_dir = settings.data_path / f"novel_{novel_id}"
    if novel_dir.exists() and novel_dir.is_dir():
        try:
            shutil.rmtree(novel_dir)
            deleted += 1
            logger.info(f"[文件清理] 已删除小说目录: {novel_dir}")
        except Exception as e:
            logger.warning(f"[文件清理] 删除小说目录失败 {novel_dir}: {e}")

    # 清理 Vault 目录（含 world_model.db 等 per-novel 数据）
    from app.core.paths import VAULTS_DIR
    vault_dir = VAULTS_DIR / novel_id
    if vault_dir.exists() and vault_dir.is_dir():
        try:
            shutil.rmtree(vault_dir)
            deleted += 1
            logger.info(f"[文件清理] 已删除 Vault 目录: {vault_dir}")
        except Exception as e:
            logger.warning(f"[文件清理] 删除 Vault 目录失败 {vault_dir}: {e}")

    return deleted


# ---------- 编辑器氛围背景图（作品级：上传/采用生成图/删除） ----------

_ATMOSPHERE_MAX_BYTES = 8 * 1024 * 1024
_ATMOSPHERE_MAGICS = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"RIFF", "webp"),  # 另校验 bytes[8:12] == WEBP
)


def _atmosphere_image_kind(content: bytes) -> Optional[str]:
    for magic, kind in _ATMOSPHERE_MAGICS:
        if content.startswith(magic):
            if kind == "webp" and content[8:12] != b"WEBP":
                return None
            return kind
    return None


async def _ensure_atmosphere_column(db) -> None:
    """自愈补列：旧库无 atmosphere_image_url 时补上（与 cover_records 补列同口径）。"""
    cursor = await db.execute("PRAGMA table_info(novels)")
    cols = {row[1] for row in await cursor.fetchall()}
    if "atmosphere_image_url" not in cols:
        await db.execute("ALTER TABLE novels ADD COLUMN atmosphere_image_url TEXT DEFAULT ''")


async def _ensure_cover_url_column(db) -> None:
    """自愈补列：旧库 novels 无 cover_url 时补上。

    建表漏列导致封面上传/本地生成 UPDATE 直接 500
    「no such column: cover_url」（质量环 P0-4）；database.py 迁移已补，
    这里再兜一层防旧库未跑迁移就先打封面接口。
    """
    cursor = await db.execute("PRAGMA table_info(novels)")
    cols = {row[1] for row in await cursor.fetchall()}
    if "cover_url" not in cols:
        await db.execute("ALTER TABLE novels ADD COLUMN cover_url TEXT DEFAULT ''")


def _process_atmosphere_image(content: bytes) -> bytes:
    """真校验 + 归一化：PIL 解码验图、限尺寸、转 JPEG（氛围底图不需要原图体积）。"""
    from io import BytesIO
    from PIL import Image

    try:
        with Image.open(BytesIO(content)) as img:
            img.verify()
        with Image.open(BytesIO(content)) as img:
            if img.width > 8000 or img.height > 8000:
                raise HTTPException(status_code=400, detail="图片尺寸过大（单边不能超过 8000px）")
            img = img.convert("RGB")
            img.thumbnail((1920, 1920))
            out = BytesIO()
            img.save(out, format="JPEG", quality=85)
            return out.getvalue()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="图片文件已损坏或不是有效图片")


async def _save_atmosphere_image(novel_id: str, content: bytes) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", novel_id or ""):
        raise HTTPException(status_code=400, detail="作品 id 不合法")
    if len(content) > _ATMOSPHERE_MAX_BYTES:
        raise HTTPException(status_code=400, detail="图片大小不能超过 8MB")
    if _atmosphere_image_kind(content) is None:
        raise HTTPException(status_code=400, detail="不支持的图片类型，仅支持 JPG/PNG/WEBP")
    jpeg = _process_atmosphere_image(content)
    db = await get_db()
    try:
        await _ensure_atmosphere_column(db)
        async with db.execute("SELECT id FROM novels WHERE id=?", (novel_id,)) as cursor:
            if not await cursor.fetchone():
                raise HTTPException(status_code=404, detail="作品不存在")
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"atmosphere_{novel_id}.jpg"
        (UPLOAD_DIR / filename).write_bytes(jpeg)
        url = f"/api/uploads/{filename}?v={int(datetime.now().timestamp())}"
        await db.execute(
            "UPDATE novels SET atmosphere_image_url=?, updated_at=? WHERE id=?",
            (url, datetime.now().isoformat(), novel_id),
        )
        await db.commit()
        return url
    finally:
        await db.close()


@router.get("/{novel_id}/atmosphere")
async def get_novel_atmosphere(novel_id: str):
    """作品级氛围配置：自定义图 + 封面（前端据此决定有效来源）。"""
    db = await get_db()
    try:
        await _ensure_atmosphere_column(db)
        async with db.execute(
            "SELECT atmosphere_image_url FROM novels WHERE id=?", (novel_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="作品不存在")
        return {"code": 0, "message": "success",
                "data": {"imageUrl": row[0] or ""}}
    finally:
        await db.close()


@router.post("/{novel_id}/atmosphere-image")
async def upload_novel_atmosphere_image(novel_id: str, file: UploadFile = File(...)):
    """上传自定义氛围背景图（本地选择/拖拽/粘贴共用此链路）。"""
    if file.content_type not in ("image/jpeg", "image/png", "image/webp"):
        raise HTTPException(status_code=400, detail="不支持的图片类型，仅支持 JPG/PNG/WEBP")
    content = await file.read()
    url = await _save_atmosphere_image(novel_id, content)
    return {"code": 0, "message": "success", "data": {"imageUrl": url}}


class AtmosphereAdoptRequest(BaseModel):
    image_url: str


@router.post("/{novel_id}/atmosphere-image/adopt")
async def adopt_novel_atmosphere_image(novel_id: str, req: AtmosphereAdoptRequest):
    """采用站内已生成图（如 AI 封面生图产物）为氛围图；只认 /api/uploads/ 内文件，防 SSRF。"""
    raw = (req.image_url or "").split("?")[0]
    if not raw.startswith("/api/uploads/"):
        raise HTTPException(status_code=400, detail="只能采用站内已生成的图片")
    rel = raw[len("/api/uploads/"):]
    target = (UPLOAD_DIR / rel).resolve()
    if UPLOAD_DIR.resolve() not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="图片文件不存在")
    url = await _save_atmosphere_image(novel_id, target.read_bytes())
    return {"code": 0, "message": "success", "data": {"imageUrl": url}}


# 删除走 POST：全局中间件对 DELETE 要求设备密钥，氛围图删除是普通设置操作
@router.post("/{novel_id}/atmosphere-image/delete")
async def delete_novel_atmosphere_image(novel_id: str):
    """删除自定义氛围图，恢复默认（封面/内置渐变）。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", novel_id or ""):
        raise HTTPException(status_code=400, detail="作品 id 不合法")
    db = await get_db()
    try:
        await _ensure_atmosphere_column(db)
        async with db.execute("SELECT id FROM novels WHERE id=?", (novel_id,)) as cursor:
            if not await cursor.fetchone():
                raise HTTPException(status_code=404, detail="作品不存在")
        await db.execute(
            "UPDATE novels SET atmosphere_image_url='', updated_at=? WHERE id=?",
            (datetime.now().isoformat(), novel_id),
        )
        await db.commit()
    finally:
        await db.close()
    path = UPLOAD_DIR / f"atmosphere_{novel_id}.jpg"
    if path.exists():
        path.unlink()
    return {"code": 0, "message": "success", "data": {"imageUrl": ""}}


@router.post("/{novel_id}/upload-cover")
async def upload_novel_cover(novel_id: str, file: UploadFile = File(...)):
    """上传小说封面"""
    db = await get_db()
    try:
        await _ensure_cover_url_column(db)
        await db.execute("BEGIN")
        # 检查小说是否存在
        async with db.execute("SELECT id FROM novels WHERE id=?", (novel_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="作品不存在")
        
        # 确保上传目录存在
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        
        # 验证文件类型
        allowed_types = ['image/jpeg', 'image/png', 'image/webp']
        if file.content_type not in allowed_types:
            raise HTTPException(status_code=400, detail=f"不支持的文件类型，仅支持 JPG/PNG/WEBP")
        
        # 验证文件大小 (2MB)
        file_size = 0
        content = await file.read()
        file_size = len(content)
        if file_size > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="图片大小不能超过 2MB")
        
        # 安全生成文件名
        file_extension = os.path.splitext(file.filename)[1].lower()
        if file_extension not in ['.jpg', '.jpeg', '.png', '.webp']:
            file_extension = '.jpg'
        filename = f"cover_{novel_id}{file_extension}"
        file_path = UPLOAD_DIR / filename

        # 清理同 novel_id 下其它后缀的旧封面文件，防止 list_novels 按固定后缀顺序误命中旧图
        for old_ext in ('.jpg', '.jpeg', '.png', '.webp'):
            if old_ext != file_extension:
                old_path = UPLOAD_DIR / f"cover_{novel_id}{old_ext}"
                if old_path.exists():
                    try:
                        old_path.unlink()
                    except Exception as _unlink_err:
                        logger.debug("[NovelAPI] 清理旧封面后缀文件跳过: %s", _unlink_err)

        # 写入文件系统
        try:
            with open(file_path, "wb") as buffer:
                buffer.write(content)
        except Exception as e:
            logger.error(f"保存封面文件失败: {e}")
            raise HTTPException(status_code=500, detail=f"保存文件失败: {str(e)}")
        
        # 更新数据库 cover_url 字段（带时间戳参数破除浏览器同 URL 缓存）
        cover_url = f"/api/uploads/{filename}?v={int(datetime.now().timestamp())}"
        await db.execute(
            "UPDATE novels SET cover_url=?, updated_at=? WHERE id=?",
            (cover_url, datetime.now().isoformat(), novel_id)
        )
        await db.execute("COMMIT")
        
        return {
            "code": 0,
            "message": "success",
            "data": {"coverUrl": cover_url, "filename": filename}
        }
    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"上传封面失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/{novel_id}/generate-local-cover")
async def generate_local_novel_cover(novel_id: str):
    """一键生成本地极简离线封面并持久化绑定至作品（零网络、零第三方依赖）"""
    db = await get_db()
    try:
        await _ensure_cover_url_column(db)
        await db.execute("BEGIN")
        async with db.execute("SELECT id, title, author, genre FROM novels WHERE id=?", (novel_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="作品不存在")
            title = row[1] or "未命名作品"
            author = row[2] or "佚名"
            genre = row[3] or "小说"

        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"cover_{novel_id}.png"
        file_path = UPLOAD_DIR / filename

        from app.services.local_cover_generator import LocalCoverGenerator
        png_bytes = LocalCoverGenerator.generate(title=title, author=author, genre=genre)
        with open(file_path, "wb") as f:
            f.write(png_bytes)

        cover_url = f"/api/uploads/{filename}"
        await db.execute(
            "UPDATE novels SET cover_url=?, updated_at=? WHERE id=?",
            (cover_url, datetime.now().isoformat(), novel_id)
        )
        await db.execute("COMMIT")

        return {
            "code": 0,
            "message": "success",
            "data": {"coverUrl": cover_url, "filename": filename}
        }
    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"本地封面生成失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 从文件创建新小说（一步到位） ----------

@router.post("/create-from-file")
async def create_novel_from_file(
    file: UploadFile = File(...),
    encoding: Optional[str] = Query(None, description="显式指定文本编码（utf-8/gbk/gb18030/big5），缺省自动检测"),
    auto_chapter: bool = Query(True, description="是否按章节标题自动分章"),
):
    """
    从文件直接创建新小说 + 自动分章（一步到位）。

    支持格式：.txt / .md / .docx / .epub
    自动提取文件名作为小说标题，第一章前的文本作为简介。
    分章策略与 import_file_to_novel 相同（6 级 fallback）。
    """
    from app.services.chapter_parser import parse_file_to_chapters

    db = await get_db()
    try:
        # 验证文件类型
        file_ext = os.path.splitext(file.filename)[1].lower() if file.filename else ''
        if file_ext not in ('.txt', '.md', '.docx', '.epub'):
            raise HTTPException(status_code=400, detail="仅支持 .txt / .md / .docx / .epub 格式")

        raw_bytes = await file.read()

        # 使用高兼容性分章解析器
        try:
            parsed_chapters, synopsis, file_title = parse_file_to_chapters(
                raw_bytes, file.filename or 'imported.txt', encoding=encoding, auto_chapter=auto_chapter
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"[文件创建] 解析失败: {e}")
            raise HTTPException(status_code=500, detail=f"文件解析失败: {e}")

        if not parsed_chapters:
            raise HTTPException(status_code=400, detail="未能从文件中解析出内容")

        # 创建新小说
        novel_id = str(int(datetime.now().timestamp() * 1000))
        now = datetime.now().isoformat()

        await db.execute("BEGIN")
        await db.execute(
            """INSERT INTO novels (id, title, description, genre, tags, status, word_count, created_at, updated_at)
               VALUES (?, ?, ?, '', '[]', 'writing', 0, ?, ?)""",
            (novel_id, file_title, synopsis, now, now)
        )

        # 批量插入章节（高性能 executemany，单批 200 条）
        total_words = 0
        created_chapters = []
        rows = []
        base_ts = int(datetime.now().timestamp() * 1000)

        for idx, ch in enumerate(parsed_chapters):
            chapter_id = str(base_ts + idx)
            content = ch.get('content') or ''
            word_count = calculate_notepad_length(content) if content else 0
            total_words += word_count
            rows.append((
                chapter_id, novel_id, ch.get('title') or f"第{idx+1}章", content, idx + 1, word_count, 'draft', now, now
            ))
            created_chapters.append({
                'id': chapter_id,
                'title': ch.get('title') or f"第{idx+1}章",
                'word_count': word_count
            })

        BATCH_SIZE = 200
        for batch_start in range(0, len(rows), BATCH_SIZE):
            batch = rows[batch_start:batch_start + BATCH_SIZE]
            await db.executemany(
                """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch
            )
            if batch_start + BATCH_SIZE < len(rows):
                await asyncio.sleep(0)

        # 更新小说字数并在单一外层事务中原子提交（消除嵌套 BEGIN OperationalError）
        await db.execute(
            "UPDATE novels SET word_count=?, updated_at=? WHERE id=?",
            (total_words, now, novel_id)
        )
        await db.execute("COMMIT")

        return {
            "code": 0,
            "message": "success",
            "data": {
                "novel_id": novel_id,
                "title": file_title,
                "description": synopsis,
                "chapter_count": len(parsed_chapters),
                "total_words": total_words,
                "chapters": created_chapters,
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"从文件创建小说失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ---------- 文件导入到已有作品（高兼容性分章解析） ----------

@router.post("/{novel_id}/import-file", dependencies=[Depends(require_destructive_auth)])
async def import_file_to_novel(
    novel_id: str,
    file: UploadFile = File(...),
    encoding: Optional[str] = Query(None, description="显式指定文本编码（utf-8/gbk/gb18030/big5），缺省自动检测"),
    auto_chapter: bool = Query(True, description="是否按章节标题自动分章"),
):
    """
    导入文件到指定作品，自动解析章节（高兼容性版）。

    支持格式：
      - .txt / .md（多编码自动检测：UTF-8 / GBK / GB2312 / GB18030 / Big5 / Latin-1）
      - .docx（通过 python-docx 或 zipfile XML 解析提取纯文本）

    分章策略（6 级 fallback）：
      1. 中文标准格式：第X章/节/回/卷/折/幕/篇/集（含繁体大写数字）
      2. 英文标准格式：Chapter X / Ch.X
      3. 卷+章节复合格式：卷X 第X章
      4. 括号包裹格式：【第X章】[第X章]
      5. 阿拉伯数字格式：001 标题 / 1.标题
      6. 无标题时按 3000 字自动分章

    智能特性：
      - 繁简兼容（壹贰叁 / 拾佰仟）
      - 智能去重（合并空章节、重复章节号）
      - 简介自动提取
    """
    from app.services.chapter_parser import parse_file_to_chapters

    db = await get_db()
    try:
        await db.execute("BEGIN")
        # 检查作品是否存在
        async with db.execute("SELECT id, title FROM novels WHERE id=?", (novel_id,)) as cursor:
            novel_row = await cursor.fetchone()
            if not novel_row:
                raise HTTPException(status_code=404, detail="作品不存在")

        # 验证文件类型
        file_ext = os.path.splitext(file.filename)[1].lower() if file.filename else ''
        if file_ext not in ('.txt', '.md', '.docx', '.epub'):
            raise HTTPException(status_code=400, detail="仅支持 .txt / .md / .docx / .epub 格式")

        # 读取文件原始字节
        raw_bytes = await file.read()

        # 使用高兼容性分章解析器
        try:
            parsed_chapters, synopsis, file_title = parse_file_to_chapters(
                raw_bytes, file.filename or 'imported.txt', encoding=encoding, auto_chapter=auto_chapter
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"[文件导入] 解析失败: {e}")
            raise HTTPException(status_code=500, detail=f"文件解析失败: {e}")

        if not parsed_chapters:
            raise HTTPException(status_code=400, detail="未能从文件中解析出内容")

        # 防静默覆盖（书架严查1）：作品已有正文时导入会整本替换，必须明说拒绝，
        # 不能靠前端只对空书摆入口兜底（字数统计滞后时空书判定会误判）
        async with db.execute(
            "SELECT COUNT(*) FROM chapters WHERE novel_id=? AND COALESCE(word_count,0) > 0",
            (novel_id,),
        ) as cur3:
            existing = (await cur3.fetchone())[0]
        if existing:
            raise HTTPException(
                status_code=409,
                detail=f"该作品已有 {existing} 章正文，导入文件会整本替换，已取消。如需导入请新建作品后导入",
            )
        # 删除原有章节（此时只剩空章节）
        await db.execute("DELETE FROM chapters WHERE novel_id=?", (novel_id,))
        await db.execute("COMMIT")

        # 批量插入新章节（高性能 executemany，单批 200 条，规避刷盘风暴）
        now = datetime.now().isoformat()
        total_words = 0
        created_chapters = []
        rows = []
        base_ts = int(datetime.now().timestamp() * 1000)

        for idx, ch in enumerate(parsed_chapters):
            chapter_id = str(base_ts + idx)
            content = ch.get('content') or ''
            word_count = calculate_notepad_length(content) if content else 0
            total_words += word_count
            rows.append((
                chapter_id, novel_id, ch.get('title') or f"第{idx+1}章", content, idx + 1, word_count, 'draft', now, now
            ))
            created_chapters.append({
                'id': chapter_id,
                'title': ch.get('title') or f"第{idx+1}章",
                'word_count': word_count
            })

        BATCH_SIZE = 200
        for batch_start in range(0, len(rows), BATCH_SIZE):
            batch = rows[batch_start:batch_start + BATCH_SIZE]
            await db.execute("BEGIN")
            await db.executemany(
                """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch
            )
            await db.execute("COMMIT")
            if batch_start + BATCH_SIZE < len(rows):
                await asyncio.sleep(0)

        # 更新小说标题、字数、简介（重新开启事务，因为上一轮 COMMIT 已关闭）
        new_title = file_title or (os.path.splitext(file.filename)[0] if file.filename else novel_row[1])
        await db.execute("BEGIN")
        await db.execute(
            "UPDATE novels SET title=?, description=?, word_count=?, updated_at=? WHERE id=?",
            (new_title, synopsis, total_words, now, novel_id)
        )

        await db.execute("COMMIT")

        return {
            "code": 0,
            "message": "success",
            "data": {
                "novel_id": novel_id,
                "title": new_title,
                "chapter_count": len(parsed_chapters),
                "total_words": total_words,
                "chapters": created_chapters,
                "analysis_triggered": False  # AI 识别由前端导入后显式触发（带进度/取消），后端不再静默双跑
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        try:
            await db.execute("ROLLBACK")
        except Exception as _suppressed_err:
            logger.debug('[NovelAPI] Suppressed Exception: %s', _suppressed_err)
        logger.error(f"导入文件失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


class NovelManuscriptExportRequest(BaseModel):
    format: str = "docx"
    include_toc: bool = True
    include_synopsis: bool = True
    page_break: bool = True
    chapter_ids: Optional[List[int]] = None


@router.post("/{novel_id}/export-manuscript")
async def export_novel_manuscript(novel_id: str, req: NovelManuscriptExportRequest):
    """正文稿件标准化排版导出端点（Word docx / 纯文本 txt / Markdown md）"""
    try:
        from app.services.manuscript_export_service import ManuscriptExportService
        result = await ManuscriptExportService.export(
            novel_id=novel_id,
            export_format=req.format,
            include_toc=req.include_toc,
            include_synopsis=req.include_synopsis,
            page_break=req.page_break,
            chapter_ids=req.chapter_ids,
        )
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except ImportError as e:
        # 依赖缺失（如 python-docx）时不得把包名透给用户
        logger.error(f"[ManuscriptExport] 导出依赖缺失: {e}")
        raise HTTPException(status_code=503, detail="该导出格式暂不可用，请稍后再试")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[ManuscriptExport] 导出失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_WS_RE = re.compile(r"\s+")


def _strip_html_for_backlink(raw: str) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", raw)
    return _MULTI_WS_RE.sub(" ", text).strip()


def _extract_entity_snippets(text: str, keyword: str, max_snippets: int = 2, radius: int = 28) -> tuple[int, List[str]]:
    """统计实体关键词在章节正文中的出现次数，并提取带前后语境的摘录。"""
    if not text or not keyword:
        return 0, []
    count = 0
    snippets: List[str] = []
    kw_len = len(keyword)
    pos = 0
    while True:
        idx = text.find(keyword, pos)
        if idx == -1:
            break
        count += 1
        if len(snippets) < max_snippets:
            start = max(0, idx - radius)
            end = min(len(text), idx + kw_len + radius)
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(text) else ""
            snippets.append(f"{prefix}{text[start:end]}{suffix}")
        pos = idx + kw_len
    return count, snippets


@router.get("/{novel_id}/entity-backlinks")
async def get_entity_backlinks(
    novel_id: str,
    keyword: str = Query(..., min_length=1, max_length=60, description="实体名称关键词"),
    limit: int = Query(30, ge=1, le=100, description="最多返回的章节条目数"),
):
    """查询某实体在整部作品各章节中的反向出场索引（出场章节、次数与语境摘录）。"""
    kw = (keyword or "").strip()
    if len(kw) < 2:
        return {
            "code": 0,
            "message": "success",
            "data": {
                "keyword": kw,
                "total_chapters": 0,
                "total_mentions": 0,
                "items": [],
            },
        }

    db = await get_db()
    try:
        async with db.execute(
            """
            SELECT id, chapter_number, title, content
            FROM chapters
            WHERE novel_id = ?
            ORDER BY COALESCE(chapter_number, 0) ASC, id ASC
            """,
            (novel_id,),
        ) as cursor:
            rows = await cursor.fetchall()

        items = []
        total_chapters = 0
        total_mentions = 0
        for row_idx, row in enumerate(rows):
            ch_id = row["id"]
            ch_num = row["chapter_number"] if row["chapter_number"] is not None else (row_idx + 1)
            ch_title = row["title"] or f"第{ch_num}章"
            plain = _strip_html_for_backlink(row["content"] or "")
            cnt, snippets = _extract_entity_snippets(plain, kw, max_snippets=2, radius=28)
            if cnt > 0:
                total_chapters += 1
                total_mentions += cnt
                if len(items) < limit:
                    items.append({
                        "chapter_id": str(ch_id),
                        "chapter_number": int(ch_num),
                        "title": ch_title,
                        "count": cnt,
                        "snippets": snippets,
                    })

        return {
            "code": 0,
            "message": "success",
            "data": {
                "keyword": kw,
                "total_chapters": total_chapters,
                "total_mentions": total_mentions,
                "items": items,
            },
        }
    except Exception as e:
        logger.error(f"[EntityBacklinks] 查询反向出场索引失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="查询出场记录失败，请稍后再试")
    finally:
        await db.close()


@router.get("/{novel_id}/export-wiki")
async def export_novel_wiki_html(novel_id: str):
    """一键导出单文件离线交互式设定集 Wiki（.html）。"""
    from fastapi.responses import Response
    from urllib.parse import quote
    from app.services.wiki_export_service import collect_novel_wiki_data, render_wiki_html

    db = await get_db()
    try:
        data = await collect_novel_wiki_data(db, novel_id)
        html_content = render_wiki_html(data)
        raw_title = (data.get("novel") or {}).get("title") or f"novel-{novel_id}"
        safe_name = re.sub(r'[\\/:*?"<>|]+', "_", str(raw_title)).strip() or f"novel-{novel_id}"
        filename = f"{safe_name}-设定集Wiki.html"
        encoded = quote(filename)
        return Response(
            content=html_content.encode("utf-8"),
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename=\"wiki.html\"; filename*=UTF-8''{encoded}",
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[WikiExport] 导出离线设定集失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="导出离线设定集失败，请稍后再试")
    finally:
        await db.close()


@router.get("/{novel_id}/setting-completeness")
async def get_setting_completeness(novel_id: str):
    """设定完整度检查（批5）：六方面完成度 + 逐项问题清单 + 去修落点。

    口径见 app/services/setting_completeness.py：空方面记 0 分不虚高。
    读前先同步地理真源，地理空间建的地点也算进地点检查。
    """
    from app.services.setting_completeness import compute_setting_completeness

    db = await get_db()
    try:
        await _unify_for_novel(db, novel_id)
        data = await compute_setting_completeness(db, novel_id)
        await db.commit()
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        # 失败 ≠ 完整度 0：不许空成功掩盖，前端须能区分「真空」与「查不到」。
        logger.error(f"[SettingCompleteness] 完整度检查失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="设定完整度检查失败，请稍后再试")
    finally:
        await db.close()


class AutoCompleteCoarseScanRequest(BaseModel):
    target_input_tokens: int = Field(default=40000, ge=6000, le=60000)


class AutoCompleteDeepExtractRequest(BaseModel):
    confirm_send_text: bool = Field(
        default=False,
        description="显式授权将抽样章节节选发送给模型；未勾选一律拒绝（正文默认不自动进模型）",
    )
    target_input_tokens: int = Field(default=40000, ge=6000, le=60000)
    model: Optional[str] = None
    provider: Optional[str] = None
    max_concurrency: int = Field(default=2, ge=1, le=3)


class AutoCompleteApplyRequest(BaseModel):
    preview_id: Optional[str] = None
    selections: Optional[Dict[str, List[int]]] = None
    payload: Optional[Dict[str, List[Dict[str, Any]]]] = None


@router.post("/{novel_id}/auto-complete/coarse-scan")
async def auto_complete_coarse_scan(
    novel_id: str,
    req: Optional[AutoCompleteCoarseScanRequest] = None,
):
    """三视图数据层·分档 1：本地零 token 粗扫候选人名/地名 + 给出深度精抽 token 预算（不调模型）。"""
    from app.services.import_auto_complete import coarse_scan_novel

    body = req or AutoCompleteCoarseScanRequest()
    db = await get_db()
    try:
        data = await coarse_scan_novel(db, novel_id, target_input_tokens=body.target_input_tokens)
        data.pop("_internal_plan", None)
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[AutoComplete] 零 token 粗扫失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="本地粗扫失败，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/auto-complete/deep-extract")
async def auto_complete_deep_extract(
    novel_id: str,
    req: AutoCompleteDeepExtractRequest,
):
    """三视图数据层·分档 2：模型分段精抽预览（需 confirm_send_text=True 显式授权，106 章控在 3~5 万 token）。"""
    from app.services.import_auto_complete import deep_extract_novel

    if not req.confirm_send_text:
        raise HTTPException(
            status_code=400,
            detail="正文默认不会自动送入模型，请明确勾选授权后再启动模型深度补全",
        )

    db = await get_db()
    try:
        data = await deep_extract_novel(
            db,
            novel_id,
            confirm_send_text=req.confirm_send_text,
            target_input_tokens=req.target_input_tokens,
            model=req.model,
            provider=req.provider,
            max_concurrency=req.max_concurrency,
        )
        if not data.get("success"):
            return {"code": 500, "success": False, "message": data.get("error") or "深度精抽失败", "data": data}
        return {"code": 0, "success": True, "message": "success", "data": data}
    except PermissionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[AutoComplete] 模型深度精抽失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="模型深度精抽失败，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/auto-complete/apply")
async def auto_complete_apply(
    novel_id: str,
    req: AutoCompleteApplyRequest,
):
    """三视图数据层·分档 3：用户预览确认后单事务原子入库，返回入库前后设定完整度对比。"""
    from app.services.import_auto_complete import apply_auto_complete

    db = await get_db()
    try:
        data = await apply_auto_complete(
            db,
            novel_id,
            preview_id=req.preview_id,
            selections=req.selections,
            payload=req.payload,
        )
        return {"code": 0, "success": True, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[AutoComplete] 预览确认入库失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="写入设定库失败，请稍后再试")
    finally:
        await db.close()


class TimelineEventPayload(BaseModel):
    title: str
    era: Optional[str] = ""
    time_label: Optional[str] = ""
    description: Optional[str] = ""
    linked_entities: Optional[List[str]] = []
    sort_order: Optional[float] = None
    is_turning_point: Optional[bool] = False
    # 批2：挂轴上/轴下（up/down，空=自动交错）与故事年份（年单位刻度）
    side: Optional[str] = ""
    story_year: Optional[float] = None
    # 前因事件（标题或事件 id）：因果链视图据此挂边，手动事件也能建因果
    caused_by: Optional[str] = ""


class TimelineEventUpdatePayload(BaseModel):
    title: Optional[str] = None
    era: Optional[str] = None
    time_label: Optional[str] = None
    description: Optional[str] = None
    linked_entities: Optional[List[str]] = None
    sort_order: Optional[float] = None
    is_turning_point: Optional[bool] = None
    side: Optional[str] = None
    story_year: Optional[float] = None
    caused_by: Optional[str] = None


class TimelineBranchPayload(BaseModel):
    name: str


# ── 时间线/地图统一真源（批1）────────────────────────────────────────
# 事件真源 = timeline_events（导入分析/AI 助手/因果条目本来就写这张）；
# 弹窗此前读写孤立的 world_timeline_events，手动记的 AI 看不见。
# 现在弹窗端点全部改道真源，旧表存量由 world_data_unify 幂等迁入。
# 地点真源 = world_entities(location)；地理类 world_settings 同步进图。


async def _unify_for_novel(db, novel_id: str) -> None:
    from app.services.world_data_unify import unify_world_data

    await unify_world_data(db, str(novel_id))


def _timeline_row_to_item(r) -> Dict:
    raw_linked = safe_json_loads(r["linked_entities"], []) if "linked_entities" in r.keys() else []
    linked = raw_linked if isinstance(raw_linked, list) else []
    chapter = str(r["chapter"] or "") if "chapter" in r.keys() else ""
    time_label = str(r["time_label"] or "")
    return {
        "id": int(r["id"]),
        "novel_id": str(r["novel_id"]),
        "title": str(r["title"] or ""),
        "era": str(r["era"] or "") if "era" in r.keys() else "",
        # 导入/AI 事件可能只有 chapter 没 time_label：弹窗刻度回退章节，不丢信息
        "time_label": time_label or chapter,
        "description": str(r["description"] or ""),
        "linked_entities": [str(x) for x in linked],
        "sort_order": float(r["sort_order"] or 0),
        "auto_extracted": bool(r["auto_extracted"]) if "auto_extracted" in r.keys() else False,
        "is_turning_point": bool(r["is_turning_point"]) if "is_turning_point" in r.keys() else False,
        "created_at": str(r["created_at"] or ""),
        "chapter": chapter,
        "event_type": str(r["event_type"] or "") if "event_type" in r.keys() else "",
        "caused_by": str(r["caused_by"] or "") if "caused_by" in r.keys() else "",
        "source": str(r["source"] or "") if "source" in r.keys() else "",
        "side": str(r["side"] or "") if "side" in r.keys() else "",
        "story_year": (float(r["story_year"]) if "story_year" in r.keys() and r["story_year"] is not None else None),
    }


@router.get("/{novel_id}/timeline-events")
async def list_timeline_events(novel_id: str):
    """故事时间线事件列表（真源 timeline_events，含导入/AI/因果事件）。"""
    db = await get_db()
    try:
        await _unify_for_novel(db, novel_id)
        async with db.execute(
            """
            SELECT * FROM timeline_events
            WHERE CAST(novel_id AS TEXT) = ?
              AND COALESCE(status, 'active') != 'deleted'
            ORDER BY COALESCE(sort_order, 0) ASC, id ASC
            """,
            (str(novel_id),),
        ) as cursor:
            rows = await cursor.fetchall()
        items = [_timeline_row_to_item(r) for r in rows]
        # 批2 章节轴：章节序优先（补提取旧章自动排到正确位置），同章内按
        # sort_order（拖拽微调的小数位）排；无章节的排最后按 sort_order。
        from app.services.world_data_unify import chapter_no_from as _ch_no

        def _key(it):
            ch = _ch_no(it.get("chapter"), it.get("linked_entities"), it.get("time_label"))
            return (ch is None, ch or 0, it.get("sort_order") or 0, it.get("id") or 0)

        items.sort(key=_key)
        return {"code": 0, "message": "success", "data": items}
    except Exception as e:
        logger.error(f"[TimelineEvents] 查询时间线失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="查询时间线失败，请稍后再试")
    finally:
        await db.close()


@router.post("/{novel_id}/timeline-events")
async def create_timeline_event(novel_id: str, payload: TimelineEventPayload):
    """手动记一条时间线事件（写真源，AI 助手 query_timeline 立刻能读到）。"""
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="事件标题不能为空")

    db = await get_db()
    try:
        from app.services.world_data_unify import chapter_no_from, ensure_unify_columns

        await ensure_unify_columns(db)
        linked = payload.linked_entities or []
        ch_no = chapter_no_from(linked, payload.time_label)
        sort_val = payload.sort_order
        if sort_val is None:
            # 批2：默认排位落在所属章节段内（章号*1000 + 本章已有条数*10），
            # 补提取旧章事件自动进正确章节位置，不再排到全书最后。
            async with db.execute(
                "SELECT chapter, time_label, linked_entities, sort_order FROM timeline_events "
                "WHERE CAST(novel_id AS TEXT) = ? AND COALESCE(status, 'active') != 'deleted'",
                (str(novel_id),),
            ) as cur:
                existing = await cur.fetchall()
            if ch_no:
                same = [
                    r for r in existing
                    if chapter_no_from(r["chapter"], safe_json_loads(r["linked_entities"], []), r["time_label"]) == ch_no
                ]
                base = max([float(r["sort_order"] or 0) for r in same], default=float(ch_no * 1000))
                sort_val = base + 10 if same else float(ch_no * 1000 + 10)
            else:
                sort_val = float(max([float(r["sort_order"] or 0) for r in existing], default=0) + 10)
        cursor = await db.execute(
            """
            INSERT INTO timeline_events
              (novel_id, title, description, time_label, chapter, event_type,
               sort_order, importance, era, linked_entities, is_turning_point,
               auto_extracted, source, side, story_year, caused_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'plot', ?, 'normal', ?, ?, ?, 0, 'manual', ?, ?, ?,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (
                str(novel_id),
                title,
                (payload.description or "").strip(),
                (payload.time_label or "").strip(),
                f"第{ch_no}章" if ch_no else "",
                float(sort_val),
                (payload.era or "").strip(),
                json.dumps(linked, ensure_ascii=False),
                1 if payload.is_turning_point else 0,
                (payload.side or "").strip() if (payload.side or "").strip() in ("up", "down") else "",
                payload.story_year,
                "" if (payload.caused_by or "").strip() == title else (payload.caused_by or "").strip(),
            ),
        )
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {
                "id": int(cursor.lastrowid),
                "novel_id": str(novel_id),
                "title": title,
                "era": (payload.era or "").strip(),
                "time_label": (payload.time_label or "").strip(),
                "description": (payload.description or "").strip(),
                "linked_entities": linked,
                "sort_order": float(sort_val),
                "auto_extracted": False,
                "is_turning_point": bool(payload.is_turning_point),
                "side": (payload.side or "").strip(),
                "story_year": payload.story_year,
                "caused_by": "" if (payload.caused_by or "").strip() == title else (payload.caused_by or "").strip(),
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[TimelineEvents] 创建时间线事件失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="创建时间线事件失败，请稍后再试")
    finally:
        await db.close()


@router.put("/{novel_id}/timeline-events/{event_id}")
async def update_timeline_event(novel_id: str, event_id: int, payload: TimelineEventUpdatePayload):
    """更新指定时间线事件（真源行，导入/AI 事件同样可改）。"""
    db = await get_db()
    try:
        from app.services.world_data_unify import chapter_no_from, ensure_unify_columns

        await ensure_unify_columns(db)
        async with db.execute(
            "SELECT * FROM timeline_events WHERE id = ? AND CAST(novel_id AS TEXT) = ?",
            (event_id, str(novel_id)),
        ) as cur:
            existing = await cur.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="未找到该时间线事件")

        def _cur(col, default=""):
            return existing[col] if col in existing.keys() and existing[col] is not None else default

        next_title = _cur("title") if payload.title is None else payload.title.strip()
        if not next_title:
            raise HTTPException(status_code=400, detail="事件标题不能为空")
        next_era = _cur("era") if payload.era is None else payload.era.strip()
        next_time = _cur("time_label") if payload.time_label is None else payload.time_label.strip()
        next_desc = _cur("description") if payload.description is None else payload.description.strip()
        next_linked = (
            _cur("linked_entities", "[]")
            if payload.linked_entities is None
            else json.dumps(payload.linked_entities, ensure_ascii=False)
        )
        next_sort = _cur("sort_order", 0) if payload.sort_order is None else payload.sort_order
        next_turning = (
            bool(_cur("is_turning_point", 0))
            if payload.is_turning_point is None
            else bool(payload.is_turning_point)
        )
        linked_list = safe_json_loads(next_linked, [])
        ch_no = chapter_no_from(linked_list if isinstance(linked_list, list) else [], next_time)
        next_chapter = f"第{ch_no}章" if ch_no else str(_cur("chapter") or "")
        next_side = str(_cur("side") or "") if payload.side is None else (
            payload.side.strip() if payload.side.strip() in ("up", "down") else ""
        )
        next_year = _cur("story_year", None) if payload.story_year is None else payload.story_year
        next_caused = str(_cur("caused_by") or "") if payload.caused_by is None else payload.caused_by.strip()
        if next_caused in (next_title, str(event_id)):
            next_caused = ""
        # 批2：改了所属章节又没给拖拽排位时，自动落到新章节段末尾，
        # 不留在旧章节的 sort_order 段里混排。
        old_ch = chapter_no_from(
            safe_json_loads(_cur("linked_entities", "[]"), []),
            str(_cur("chapter") or ""), str(_cur("time_label") or ""),
        )
        if payload.sort_order is None and ch_no and ch_no != old_ch:
            async with db.execute(
                "SELECT chapter, time_label, linked_entities, sort_order FROM timeline_events "
                "WHERE CAST(novel_id AS TEXT) = ? AND id != ? AND COALESCE(status, 'active') != 'deleted'",
                (str(novel_id), event_id),
            ) as cur:
                others = await cur.fetchall()
            same = [
                r for r in others
                if chapter_no_from(r["chapter"], safe_json_loads(r["linked_entities"], []), r["time_label"]) == ch_no
            ]
            next_sort = (
                max(float(r["sort_order"] or 0) for r in same) + 10
                if same else float(ch_no * 1000 + 10)
            )

        await db.execute(
            """
            UPDATE timeline_events
            SET title = ?, era = ?, time_label = ?, description = ?,
                linked_entities = ?, sort_order = ?, is_turning_point = ?,
                chapter = ?, side = ?, story_year = ?, caused_by = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND CAST(novel_id AS TEXT) = ?
            """,
            (next_title, next_era, next_time, next_desc, next_linked,
             float(next_sort or 0), 1 if next_turning else 0, next_chapter,
             next_side, next_year, next_caused, event_id, str(novel_id)),
        )
        await db.commit()
        return {
            "code": 0,
            "message": "success",
            "data": {
                "id": event_id,
                "novel_id": str(novel_id),
                "title": next_title,
                "era": next_era,
                "time_label": next_time,
                "description": next_desc,
                "linked_entities": safe_json_loads(next_linked, []),
                "sort_order": float(next_sort or 0),
                "is_turning_point": next_turning,
                "side": next_side,
                "story_year": next_year,
                "caused_by": next_caused,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[TimelineEvents] 更新时间线事件失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="更新时间线事件失败，请稍后再试")
    finally:
        await db.close()


@router.get("/{novel_id}/timeline-branches")
async def list_timeline_branches(novel_id: str):
    """分支列表（批2）：已建分支 + 事件里实际出现的分支，空分支也留住。"""
    db = await get_db()
    try:
        from app.services.world_data_unify import ensure_unify_columns

        await ensure_unify_columns(db)
        await db.commit()
        async with db.execute(
            "SELECT name FROM timeline_event_branches WHERE CAST(novel_id AS TEXT) = ? ORDER BY sort_order, name",
            (str(novel_id),),
        ) as cur:
            saved = [str(r[0]) for r in await cur.fetchall()]
        async with db.execute(
            "SELECT DISTINCT era FROM timeline_events WHERE CAST(novel_id AS TEXT) = ? "
            "AND COALESCE(status, 'active') != 'deleted'",
            (str(novel_id),),
        ) as cur:
            used = [str(r[0] or "").strip() for r in await cur.fetchall()]
        names = []
        for n in ["主线", *saved, *used]:
            n = (n or "").strip() or "主线"
            if n not in names:
                names.append(n)
        return {"code": 0, "message": "success", "data": {"branches": names}}
    finally:
        await db.close()


@router.post("/{novel_id}/timeline-branches")
async def create_timeline_branch(novel_id: str, payload: TimelineBranchPayload):
    """新建分支（整理事件用；同名不重复建）。"""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="分支名不能为空")
    if len(name) > 30:
        raise HTTPException(status_code=400, detail="分支名最多 30 字")
    db = await get_db()
    try:
        from app.services.world_data_unify import ensure_unify_columns

        await ensure_unify_columns(db)
        await db.execute(
            "INSERT OR IGNORE INTO timeline_event_branches (novel_id, name, sort_order) "
            "VALUES (?, ?, (SELECT COALESCE(MAX(sort_order), 0) + 10 FROM timeline_event_branches "
            "WHERE CAST(novel_id AS TEXT) = ?))",
            (str(novel_id), name, str(novel_id)),
        )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"name": name}}
    finally:
        await db.close()


@router.delete("/{novel_id}/timeline-branches/{name}")
async def delete_timeline_branch(novel_id: str, name: str):
    """删空分支：分支里还有事件时拒绝，先把事件挪走再删，不静默丢整理结果。"""
    name = (name or "").strip()
    if name == "主线":
        raise HTTPException(status_code=400, detail="主线不能删除")
    db = await get_db()
    try:
        from app.services.world_data_unify import ensure_unify_columns

        await ensure_unify_columns(db)
        async with db.execute(
            "SELECT COUNT(*) FROM timeline_events WHERE CAST(novel_id AS TEXT) = ? AND era = ? "
            "AND COALESCE(status, 'active') != 'deleted'",
            (str(novel_id), name),
        ) as cur:
            count = int((await cur.fetchone())[0])
        if count > 0:
            raise HTTPException(status_code=400, detail=f"「{name}」里还有 {count} 个事件，先把事件挪到别的分支再删")
        await db.execute(
            "DELETE FROM timeline_event_branches WHERE CAST(novel_id AS TEXT) = ? AND name = ?",
            (str(novel_id), name),
        )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"name": name}}
    finally:
        await db.close()


@router.get("/{novel_id}/timeline-foreshadows")
async def list_timeline_foreshadows(novel_id: str):
    """伏笔埋收（批2）：伏笔表 + 故事账伏笔合并去重，未收的明示。"""
    db = await get_db()
    try:
        items = []
        seen = set()

        def _num(v):
            m = re.search(r"(\d+)", str(v or ""))
            return int(m.group(1)) if m else None

        async def _has_table(name):
            async with db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ) as cur:
                return await cur.fetchone() is not None

        if await _has_table("foreshadowings"):
            async with db.execute(
                "SELECT id, title, description, plant_chapter, resolve_chapter, status "
                "FROM foreshadowings WHERE CAST(novel_id AS TEXT) = ? ORDER BY id",
                (str(novel_id),),
            ) as cur:
                for r in await cur.fetchall():
                    plant, resolve = _num(r["plant_chapter"]), _num(r["resolve_chapter"])
                    key = (str(r["title"] or "").strip(), plant)
                    if not key[0] or key in seen:
                        continue
                    seen.add(key)
                    items.append({
                        "id": f"fs-{r['id']}", "title": key[0],
                        "description": str(r["description"] or ""),
                        "plant_chapter": plant, "resolve_chapter": resolve,
                        "status": str(r["status"] or ""),
                        "resolved": bool(resolve) or str(r["status"] or "") in ("resolved", "回收", "已回收"),
                        "source": "foreshadowings",
                    })
        if await _has_table("story_foreshadows"):
            async with db.execute(
                "SELECT id, title, planted_chapter, payoff_from, payoff_to, status "
                "FROM story_foreshadows WHERE scope_key = ? ORDER BY planted_chapter, id",
                (f"novel:{novel_id}",),
            ) as cur:
                for r in await cur.fetchall():
                    plant = int(r["planted_chapter"]) if r["planted_chapter"] else None
                    resolve = r["payoff_to"] or r["payoff_from"]
                    key = (str(r["title"] or "").strip(), plant)
                    if not key[0] or key in seen:
                        continue
                    seen.add(key)
                    items.append({
                        "id": f"ledger-{r['id']}", "title": key[0], "description": "",
                        "plant_chapter": plant,
                        "resolve_chapter": int(resolve) if resolve else None,
                        "status": str(r["status"] or ""),
                        "resolved": str(r["status"] or "") in ("resolved", "closed", "paid_off"),
                        "source": "story_ledger",
                    })
        items.sort(key=lambda x: (x["plant_chapter"] is None, x["plant_chapter"] or 0, x["title"]))
        return {"code": 0, "message": "success", "data": {"items": items}}
    finally:
        await db.close()


@router.delete("/{novel_id}/timeline-events/{event_id}")
async def delete_timeline_event(novel_id: str, event_id: int):
    """删除指定时间线事件（真源行）。"""
    db = await get_db()
    try:
        cursor = await db.execute(
            "DELETE FROM timeline_events WHERE id = ? AND CAST(novel_id AS TEXT) = ?",
            (event_id, str(novel_id)),
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="未找到该时间线事件")
        return {"code": 0, "message": "success", "data": {"id": event_id}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[TimelineEvents] 删除时间线事件失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="删除时间线事件失败，请稍后再试")
    finally:
        await db.close()


@router.get("/{novel_id}/world-map-overview")
async def get_novel_world_map_overview(novel_id: str):
    """创作侧世界观地图概览（地点真源 world_entities(location)）。

    读前先把地理类 world_settings（地理空间建的/抽取回写的/同步推演的/
    孵化落地的）同步进真源，任何写入路径的地点打开地图即显示。
    """
    try:
        from app.services.world_engine import get_world_map, detect_spatial_gaps, get_proposals
        from app.services import world_map_locations as _wml

        db = await get_db()
        try:
            await _unify_for_novel(db, novel_id)
            # 批3 点钉详情关联（类型/父级/人物/事件/章节）+ 变更记录
            extras = await _wml.location_extras(db, str(novel_id))
            change_log = await _wml.list_changes(db, str(novel_id))
            await db.commit()
        finally:
            await db.close()
        map_data = await get_world_map(novel_id)
        gaps = await detect_spatial_gaps(novel_id)
        proposals = await get_proposals(novel_id, status="pending")
        nodes = map_data.get("nodes", []) if isinstance(map_data, dict) else []
        for node in nodes:
            extra = extras.get(int(node.get("entity_id") or 0))
            if extra:
                node.update({
                    "location_type": extra["location_type"],
                    "parent_id": extra["parent_id"],
                    "description": extra["description"] or node.get("description", ""),
                    "chapters": extra["chapters"],
                    "characters": extra["characters"],
                    "events": extra["events"],
                })
        return {
            "code": 0,
            "message": "success",
            "data": {
                "nodes": nodes,
                "change_log": change_log,
                # get_world_map 的关系字段叫 links，此前只读 edges 导致空间关系全丢
                "edges": (map_data.get("edges") or map_data.get("links", [])) if isinstance(map_data, dict) else [],
                "links": map_data.get("links", []) if isinstance(map_data, dict) else [],
                "layers": map_data.get("layers", []) if isinstance(map_data, dict) else [],
                "spatial_gaps": gaps if isinstance(gaps, list) else [],
                # 待确认提案（此前无确认入口堆成死信）：地图页直接给确认/拒绝
                "pending_proposals": proposals if isinstance(proposals, list) else [],
                "pending_proposal_count": len(proposals) if isinstance(proposals, list) else 0,
            },
        }
    except Exception as e:
        # 失败 ≠ 空地图：不许空成功掩盖，前端须能区分「真空」与「查不到」。
        logger.error(f"[WorldMapOverview] 获取地图概览失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="世界观地图概览获取失败，请稍后再试")


class WorldProposalBatchPayload(BaseModel):
    ids: List[int] = Field(..., min_length=1)
    action: str  # apply | reject


@router.get("/{novel_id}/world-proposals")
async def list_world_proposals(novel_id: str, status: str = Query("pending")):
    """待确认的世界观提案（抽取的低置信实体/关系/空间缺口）。"""
    try:
        from app.services.world_engine import get_proposals

        proposals = await get_proposals(str(novel_id), status=status)
        return {"code": 0, "message": "success", "data": proposals}
    except Exception as e:
        logger.error(f"[WorldProposals] 查询提案失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="查询待确认提案失败，请稍后再试")


@router.post("/{novel_id}/world-proposals/{proposal_id}/apply")
async def apply_world_proposal(novel_id: str, proposal_id: int):
    """确认一条提案：实体/关系真进图（地点进地图）。"""
    from app.services.world_engine import apply_proposal

    result = await apply_proposal(proposal_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail="提案不存在或已处理")
    return {"code": 0, "message": "success", "data": result}


@router.post("/{novel_id}/world-proposals/{proposal_id}/reject")
async def reject_world_proposal(novel_id: str, proposal_id: int):
    """拒绝一条提案：不再堆积，地图页消失。"""
    db = await get_db()
    try:
        cursor = await db.execute(
            "UPDATE world_change_proposals SET status = 'rejected', "
            "reviewed_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND CAST(novel_id AS TEXT) = ? AND status = 'pending'",
            (proposal_id, str(novel_id)),
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="提案不存在或已处理")
        return {"code": 0, "message": "success", "data": {"id": proposal_id, "status": "rejected"}}
    finally:
        await db.close()


@router.post("/{novel_id}/world-proposals/batch")
async def batch_world_proposals(novel_id: str, payload: WorldProposalBatchPayload):
    """批量确认/拒绝提案（逐条真处理，回报成功/失败数，不假报）。"""
    if payload.action not in ("apply", "reject"):
        raise HTTPException(status_code=400, detail="action 只能是 apply 或 reject")
    from app.services.world_engine import apply_proposal

    done, failed = 0, []
    for pid in payload.ids:
        try:
            if payload.action == "apply":
                result = await apply_proposal(int(pid))
                if result.get("success"):
                    done += 1
                else:
                    failed.append(int(pid))
            else:
                db = await get_db()
                try:
                    cursor = await db.execute(
                        "UPDATE world_change_proposals SET status = 'rejected', "
                        "reviewed_at = CURRENT_TIMESTAMP "
                        "WHERE id = ? AND CAST(novel_id AS TEXT) = ? AND status = 'pending'",
                        (int(pid), str(novel_id)),
                    )
                    await db.commit()
                    if cursor.rowcount:
                        done += 1
                    else:
                        failed.append(int(pid))
                finally:
                    await db.close()
        except Exception as e:
            logger.warning(f"[WorldProposals] 批量处理 {pid} 失败: {e}")
            failed.append(int(pid))
    return {
        "code": 0,
        "message": "success",
        "data": {"action": payload.action, "done": done, "failed": failed},
    }


# ── 世界观地图地点清单（批3：清单先行，增删改/存位/AI 补全预览）────
# 真源与双向同步口径见 app/services/world_map_locations.py 模块头。

class WorldLocationPayload(BaseModel):
    name: str
    location_type: str = ""
    parent_id: Optional[int] = None
    # AI 预览确认时父级按名称引用（可引用本批新建地点）
    parent_name: str = ""
    description: str = ""


class WorldLocationUpdatePayload(BaseModel):
    name: Optional[str] = None
    location_type: Optional[str] = None
    # parent_id 缺省=没改；显式 null=改成顶级（用 model_fields_set 区分）
    parent_id: Optional[int] = None
    description: Optional[str] = None


class WorldLocationPositionsPayload(BaseModel):
    positions: List[Dict] = Field(..., min_length=1)


class WorldLocationBatchPayload(BaseModel):
    items: List[WorldLocationPayload] = Field(..., min_length=1)
    source: str = "manual"


@router.post("/{novel_id}/world-locations")
async def create_world_location(novel_id: str, payload: WorldLocationPayload):
    """地图清单新增地点（真源 + 地理空间设定卡同步建，父级写空间关系）。"""
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        await _unify_for_novel(db, novel_id)
        result = await wml.create_location(
            db, str(novel_id), name=payload.name,
            location_type=payload.location_type, parent_id=payload.parent_id,
            description=payload.description,
        )
        return {"code": 0, "message": "success", "data": result}
    except wml.LocationError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    finally:
        await db.close()


@router.post("/{novel_id}/world-locations/batch")
async def create_world_locations_batch(novel_id: str, payload: WorldLocationBatchPayload):
    """批量确认入库（AI 补地点预览确认后走这里；父级可按名称引用本批新地点）。

    逐条真处理并回报成功/失败，不假报整批成功。
    """
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        await _unify_for_novel(db, novel_id)
        # 已有地点名 -> id（父级按名解析，含本批刚建的）
        async with db.execute(
            "SELECT id, name FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
            "AND entity_type = 'location' AND COALESCE(entity_status, 'active') = 'active'",
            (str(novel_id),),
        ) as cur:
            name_to_id = {str(r[1]): int(r[0]) for r in await cur.fetchall()}
        created, failed = [], []
        # 父级在本批后面才出现的，排到第二轮再建
        pending = list(payload.items)
        for _round in range(3):
            if not pending:
                break
            rest = []
            for item in pending:
                parent_id = item.parent_id
                parent_name = (item.parent_name or "").strip()
                if parent_id is None and parent_name:
                    parent_id = name_to_id.get(parent_name)
                    if parent_id is None and any(
                        p.name == parent_name for p in pending if p is not item
                    ):
                        rest.append(item)
                        continue
                try:
                    result = await wml.create_location(
                        db, str(novel_id), name=item.name,
                        location_type=item.location_type, parent_id=parent_id,
                        description=item.description,
                        source="ai" if payload.source == "ai" else "manual",
                    )
                    name_to_id[result["name"]] = result["entity_id"]
                    created.append(result)
                except wml.LocationError as e:
                    failed.append({"name": item.name, "error": str(e)})
            pending = rest
        for item in pending:
            failed.append({"name": item.name, "error": "父级地点不存在，未入库"})
        return {"code": 0, "message": "success",
                "data": {"created": created, "failed": failed}}
    finally:
        await db.close()


@router.put("/{novel_id}/world-locations/{entity_id}")
async def update_world_location(novel_id: str, entity_id: int,
                                payload: WorldLocationUpdatePayload):
    """编辑地点：改名/类型/父级/描述，图与地理空间卡同步。"""
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        parent_arg = payload.parent_id if "parent_id" in payload.model_fields_set else ...
        result = await wml.update_location(
            db, str(novel_id), entity_id, name=payload.name,
            location_type=payload.location_type, parent_id=parent_arg,
            description=payload.description,
        )
        return {"code": 0, "message": "success", "data": result}
    except wml.LocationError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    finally:
        await db.close()


@router.delete("/{novel_id}/world-locations/{entity_id}")
async def delete_world_location(novel_id: str, entity_id: int):
    """删除地点：下级上移一层，地理空间设定卡同步删。"""
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        result = await wml.delete_location(db, str(novel_id), entity_id)
        return {"code": 0, "message": "success", "data": result}
    except wml.LocationError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    finally:
        await db.close()


@router.put("/{novel_id}/world-map-positions")
async def save_world_location_positions(novel_id: str,
                                        payload: WorldLocationPositionsPayload):
    """保存图钉位置（拖动单个/重新布局批量，刷新还在）。"""
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        result = await wml.save_positions(db, str(novel_id), payload.positions)
        if result["saved"] == 0:
            raise HTTPException(status_code=400, detail="没有可保存的图钉位置")
        return {"code": 0, "message": "success", "data": result}
    finally:
        await db.close()


@router.post("/{novel_id}/world-locations/ai-suggest")
async def ai_suggest_world_locations(novel_id: str):
    """AI 补地点建议（耗模型一次）：只用地点清单+世界观设定，不读正文。

    结果只是建议、不入库；前端预览确认后走 batch 入库。
    没配模型/模型失败就明说，不编造建议充数。
    """
    from app.services import world_map_locations as wml

    db = await get_db()
    try:
        await _unify_for_novel(db, novel_id)
        extras = await wml.location_extras(db, str(novel_id))
        async with db.execute(
            "SELECT id, name FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
            "AND entity_type = 'location' AND COALESCE(entity_status, 'active') = 'active' "
            "ORDER BY importance DESC, id ASC",
            (str(novel_id),),
        ) as cur:
            loc_rows = [(int(r[0]), str(r[1])) for r in await cur.fetchall()]
        id_to_name = dict(loc_rows)
        existing = [
            {
                "name": name,
                "location_type": extras.get(eid, {}).get("location_type", ""),
                "parent_name": id_to_name.get(extras.get(eid, {}).get("parent_id") or 0, ""),
                "description": extras.get(eid, {}).get("description", ""),
            }
            for eid, name in loc_rows
        ]
        title, genre = "", ""
        async with db.execute(
            "SELECT title, genre FROM novels WHERE CAST(id AS TEXT) = ?",
            (str(novel_id),),
        ) as cur:
            row = await cur.fetchone()
            if row:
                title, genre = str(row[0] or ""), str(row[1] or "")
        world_notes: List[str] = []
        async with db.execute(
            "SELECT category, name, description FROM world_settings "
            "WHERE CAST(novel_id AS TEXT) = ? ORDER BY id ASC LIMIT 40",
            (str(novel_id),),
        ) as cur:
            for r in await cur.fetchall():
                note = f"{r[1]}（{r[0]}）：{str(r[2] or '')[:80]}".strip()
                if note and str(r[1]) not in id_to_name.values():
                    world_notes.append(note)
    finally:
        await db.close()

    from app.core.llm_helper import call_llm

    messages = wml.build_ai_suggest_prompt(title, genre, existing, world_notes)
    try:
        text = await call_llm(messages=messages, temperature=0.6, max_tokens=4000)
    except Exception as e:
        logger.error(f"[WorldMapAI] AI 补地点失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=502,
            detail="AI 补地点没跑通：模型调用失败，请检查模型配置后重试（没有生成任何地点）",
        )
    suggestions = wml.parse_ai_suggestions(text or "", set(id_to_name.values()))
    if not suggestions:
        logger.warning(
            "[WorldMapAI] 建议解析为空，模型返回前 300 字: %r", (text or "")[:300]
        )
        raise HTTPException(
            status_code=502,
            detail="AI 没给出可用的地点建议（返回内容无法解析），没有生成任何地点，可重试",
        )
    return {"code": 0, "message": "success", "data": {"suggestions": suggestions}}
