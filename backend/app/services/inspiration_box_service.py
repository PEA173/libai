"""
灵感暂存箱服务层（文本级长期创作记忆，四层模型）

结构原则（与「灵感暂存箱冻结工程方案」一致）：
1. inspiration_objects    — 灵感对象（主体）；AI 理解只写 ai_interpretation 独立列
2. inspiration_evidence   — 原始证据（附件，可多个）；AI 永不改写，content_hash 防篡改
3. inspiration_transformations — 魔改版本（派生物）；永不覆盖原灵感
4. inspiration_feedback   — 行为反馈；记录发生时的创作上下文（区分「当前不用」与「不相关」）

召回管线（宁缺毋滥）：
    硬过滤 → FTS 全文 → Chroma 语义 → LLM Rerank + 一句解释 → 少量候补
LLM 只负责 理解/Rerank/解释/魔改，绝不负责全库盲搜。
AI 失败任何环节都降级：收藏即时成功、检索退化为纯全文。
"""

import asyncio
import hashlib
import json
import logging
import re
import uuid

import aiosqlite

from app.core.paths import DATABASE_PATH
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# 语义检索初始化状态（首次调用带超时；失败即禁用本进程后续语义通道，防模型冷启动卡死）
_SEM_INIT_STATE = "uninit"  # uninit | ok | failed
_SEM_INIT_TIMEOUT = 15.0

# 状态常量
STATUS_ACTIVE = "active"
STATUS_DORMANT = "dormant"
STATUS_CONVERTED = "converted"
STATUS_SUPPRESSED = "suppressed"

# 来源类型（统一灵感资产层：业务场景入口）
SRC_MANUAL = "manual"
SRC_IMPORTED_WORK = "imported_work"
SRC_AI_GENERATED = "ai_generated"
SRC_ANALYSIS_RESULT = "analysis_result"
SRC_MIXED = "mixed"
SRC_READING = "reading"            # 阅读页收藏
SRC_AI_READER = "ai_reader"        # AI-Reader 分析产出
SRC_RANKING = "ranking"            # AI 扫榜 / 排行榜 +对标
SRC_BOOK_ANALYSIS = "book_analysis"  # 拆书分析产出
SRC_FUSION_RESULT = "fusion_result"  # 融合工作台产物

# 用途（创作资产去向，多值记录：一条灵感可既进孵化又进融合，存 usages JSON 列；
# 旧单值 usage 列保留作兼容镜像，存量行 usages 为空时按 usage 解析，不丢数据）
USAGE_INCUBATE = "incubate"   # 已进入孵化
USAGE_FUSION = "fusion"       # 进入融合工作台
USAGE_OUTLINE = "outline"     # 已转大纲
USAGE_TRANSFORM = "transform"  # 已魔改
USAGE_PENDING = ""            # 未归类（待处理）
USAGE_VALUES = {USAGE_INCUBATE, USAGE_FUSION, USAGE_OUTLINE, USAGE_TRANSFORM}

# 素材角色（构思工作台三值，此前传进 usage 被 USAGE_VALUES 丢弃、无语义）：
# core 核心素材=生成时优先采用其机制；reference 参考=可借鉴；
# contrast 对比=只作反例对照、不得照搬。存 material_role 列，
# 生成侧按角色分档注入（见 InspirationIdeationWorkbench poolEntries）。
ROLE_CORE = "core"
ROLE_REFERENCE = "reference"
ROLE_CONTRAST = "contrast"
MATERIAL_ROLES = {ROLE_CORE, ROLE_REFERENCE, ROLE_CONTRAST}

# 「暂时不用」暂缓天数：到期前不进静默召回，列表仍可见并标到期日
SNOOZE_DAYS = 7

# 来源筛选别名（存量兼容）：阅读器旧收藏写 imported_work（带证据）、实体卡写
# analysis_result；新生产方已改写 reading/ai_reader，筛选时旧值仍可筛到。
# imported_work 无证据的是旧购物车对标书，不算阅读收藏（见 list 过滤）。
SOURCE_ALIASES = {
    SRC_READING: [SRC_READING, SRC_IMPORTED_WORK],
    SRC_AI_READER: [SRC_AI_READER, SRC_ANALYSIS_RESULT],
}

# 沉淀规则（2026-12-19 拍板）：手动沉淀 + 超 30 天未用自动沉淀，可唤醒；
# 沉淀不进静默召回（recommend），主动搜索仍可找到。
DORMANT_AFTER_DAYS = 30

_SCHEMA_READY_FOR: str | None = None


def _new_object_id() -> str:
    return "insp_" + uuid.uuid4().hex[:12]


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def _connect() -> aiosqlite.Connection:
    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await _ensure_schema(db)
    return db


async def _ensure_schema(db: aiosqlite.Connection) -> None:
    """灵感四层表自愈（与 database.py 同口径 IF NOT EXISTS）+ 整批新增列。

    新增列：usages（用途多值 JSON）/ external_id（幂等收藏键）/
    incubation_project_id（加入孵化回链）。进程内按库路径只跑一次。
    """
    global _SCHEMA_READY_FOR
    key = str(DATABASE_PATH)
    if _SCHEMA_READY_FOR == key:
        return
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
            last_retrieved_at TEXT,
            usage TEXT DEFAULT '',
            source_work TEXT DEFAULT '',
            benchmark_analysis TEXT DEFAULT ''
        )
    """)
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
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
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
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS inspiration_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inspiration_id TEXT NOT NULL,
            action TEXT NOT NULL,
            context TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    try:
        await db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS inspiration_fts USING fts5(
                doc_key UNINDEXED, object_id UNINDEXED, text,
                tokenize='trigram'
            )
        """)
    except Exception as e:
        logger.warning("[灵感箱] inspiration_fts 创建失败（可能不支持 FTS5）: %s", e)
    cur = await db.execute("PRAGMA table_info(inspiration_objects)")
    columns = {row[1] for row in await cur.fetchall()}
    for col, defn in [
        ("usage", "TEXT DEFAULT ''"),
        ("source_work", "TEXT DEFAULT ''"),
        ("benchmark_analysis", "TEXT DEFAULT ''"),
        ("usages", "TEXT DEFAULT ''"),
        ("external_id", "TEXT DEFAULT ''"),
        ("incubation_project_id", "TEXT DEFAULT ''"),
        ("snoozed_until", "TEXT DEFAULT ''"),
        ("material_role", "TEXT DEFAULT ''"),
    ]:
        if col not in columns:
            await db.execute(f"ALTER TABLE inspiration_objects ADD COLUMN {col} {defn}")
            logger.info("[灵感箱] 新增列 inspiration_objects.%s", col)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_insp_external ON inspiration_objects(source_type, external_id)"
    )
    await db.commit()
    _SCHEMA_READY_FOR = key


def _parse_usages(row: dict) -> list[str]:
    """用途多值解析：usages JSON 优先；存量行只有旧单值 usage 时回落为单元素。"""
    raw = row.get("usages") or ""
    values: list[str] = []
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                values = [str(v) for v in parsed if str(v) in USAGE_VALUES]
        except Exception:
            values = []
    legacy = (row.get("usage") or "").strip()
    if legacy in USAGE_VALUES and legacy not in values:
        values.append(legacy)
    return values


async def _add_usage(db: aiosqlite.Connection, inspiration_id: str, usage: str,
                     incubation_project_id: str = "") -> list[str]:
    """回写一个去向（多值并集，不覆盖既有去向）。调用方负责 commit。"""
    if usage not in USAGE_VALUES:
        return []
    cur = await db.execute(
        "SELECT usage, usages FROM inspiration_objects WHERE id = ?", (inspiration_id,)
    )
    row = await cur.fetchone()
    if not row:
        return []
    values = _parse_usages(dict(row))
    if usage not in values:
        values.append(usage)
    await db.execute(
        "UPDATE inspiration_objects SET usages = ?, usage = ?, updated_at = datetime('now') WHERE id = ?",
        (json.dumps(values, ensure_ascii=False), values[0] if values else "", inspiration_id),
    )
    if incubation_project_id:
        await db.execute(
            "UPDATE inspiration_objects SET incubation_project_id = ? WHERE id = ?",
            (incubation_project_id[:200], inspiration_id),
        )
    return values


async def _sweep_auto_dormant(db: aiosqlite.Connection) -> None:
    """超 30 天未用自动沉淀：active 且无任何去向、从未被使用、且
    COALESCE(last_retrieved_at, created_at) 早于 30 天前。调用方负责 commit。"""
    await db.execute(
        """
        UPDATE inspiration_objects SET status = ?, updated_at = datetime('now')
        WHERE status = ?
          AND COALESCE(usages, '') IN ('', '[]')
          AND COALESCE(usage, '') = ''
          AND id NOT IN (SELECT inspiration_id FROM inspiration_feedback WHERE action = 'use')
          AND COALESCE(last_retrieved_at, created_at) < datetime('now', ?)
        """,
        (STATUS_DORMANT, STATUS_ACTIVE, f"-{DORMANT_AFTER_DAYS} days"),
    )


# ================= FTS 增量维护 =================

async def _fts_delete(db: aiosqlite.Connection, doc_key: str) -> None:
    try:
        await db.execute("DELETE FROM inspiration_fts WHERE doc_key = ?", (doc_key,))
    except Exception as e:
        logger.warning("[灵感箱] FTS 删除失败 %s: %s", doc_key, e)


async def _fts_upsert(db: aiosqlite.Connection, doc_key: str, object_id: str, text: str) -> None:
    if not text:
        return
    try:
        await _fts_delete(db, doc_key)
        await db.execute(
            "INSERT INTO inspiration_fts(doc_key, object_id, text) VALUES (?, ?, ?)",
            (doc_key, object_id, text[:4000]),
        )
    except Exception as e:
        logger.warning("[灵感箱] FTS 索引失败 %s: %s", doc_key, e)


# ================= 对象 =================

async def create_inspiration(
    title: str,
    source_type: str = SRC_MANUAL,
    user_note: str = "",
    evidence: dict | list[dict] | None = None,
    owner_id: str = "local",
    run_interpret: bool = True,
    usage: str = USAGE_PENDING,
    source_work: str = "",
    external_id: str = "",
) -> dict:
    """创建灵感对象（收藏立即成功，AI 理解后台异步）。evidence 可传单个 dict 或多个。

    usage: 初始去向（多值记录的第一个，空=待处理）
    source_work: 关联的作品/书名（如对标书名），用于资产溯源
    external_id: 外部幂等键（如扫榜 fanqie:{book_id}）；同 (source_type, external_id)
        已存在时不重复建，返回 {id, exists: True}——查重真源在后端，不靠前端 localStorage。
    返回另带 duplicate_title（同名已存在提示）/ title_truncated（标题超 200 字被截断）。
    """
    title = (title or "").strip()
    if not title:
        raise ValueError("灵感标题不能为空")
    title_truncated = len(title) > 200
    object_id = _new_object_id()
    db = await _connect()
    try:
        if external_id:
            cur = await db.execute(
                "SELECT id FROM inspiration_objects WHERE source_type = ? AND external_id = ? LIMIT 1",
                (source_type, external_id[:200]),
            )
            existing = await cur.fetchone()
            if existing:
                return {"id": existing["id"], "status": "exists", "exists": True, "evidence_id": None}
        cur = await db.execute(
            "SELECT COUNT(*) FROM inspiration_objects WHERE title = ?", (title[:200],)
        )
        duplicate_title = (await cur.fetchone())[0] > 0
        usages = [usage] if usage in USAGE_VALUES else []
        # 构思工作台三值是素材角色不是去向：落 material_role，不再被丢弃
        material_role = usage if usage in MATERIAL_ROLES else ""
        await db.execute(
            """
            INSERT INTO inspiration_objects(id, owner_id, title, source_type, user_note, status, usage, usages, source_work, external_id, material_role)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (object_id, owner_id, title[:200], source_type, user_note or "", STATUS_ACTIVE,
             usages[0] if usages else "", json.dumps(usages, ensure_ascii=False),
             (source_work or "")[:200], (external_id or "")[:200], material_role),
        )
        await _fts_upsert(db, f"{object_id}:title", object_id, title)

        evidence_id = None
        if evidence:
            ev_list = evidence if isinstance(evidence, list) else [evidence]
            last_id = None
            for ev in ev_list:
                if ev:
                    last_id = await _insert_evidence(db, object_id, ev)
            evidence_id = last_id

        await db.commit()
    finally:
        await db.close()

    if run_interpret:
        _schedule_interpretation(object_id)
    _schedule_semantic_index(object_id)

    return {"id": object_id, "status": "processing", "evidence_id": evidence_id,
            "exists": False, "duplicate_title": duplicate_title,
            "title_truncated": title_truncated}


async def _insert_evidence(db: aiosqlite.Connection, inspiration_id: str, ev: dict) -> int:
    """插入一条证据 + 维护 FTS。调用方负责 commit。"""
    raw_text = (ev.get("raw_text") or "").strip()
    if not raw_text:
        raise ValueError("证据原文不能为空")
    cursor = await db.execute(
        """
        INSERT INTO inspiration_evidence(
            inspiration_id, source_work_id, chapter_id, start_offset, end_offset,
            raw_text, context_before, context_after, content_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            inspiration_id,
            (ev.get("source_work_id") or "")[:200],
            (ev.get("chapter_id") or "")[:200],
            int(ev.get("start_offset") or 0),
            int(ev.get("end_offset") or 0),
            raw_text,
            (ev.get("context_before") or "")[:2000],
            (ev.get("context_after") or "")[:2000],
            _content_hash(raw_text),
        ),
    )
    evidence_id = int(cursor.lastrowid)
    await _fts_upsert(db, f"{inspiration_id}:ev{evidence_id}", inspiration_id, raw_text)
    await db.execute(
        "UPDATE inspiration_objects SET updated_at = datetime('now') WHERE id = ?",
        (inspiration_id,),
    )
    return evidence_id


async def append_evidence(inspiration_id: str, evidence: dict) -> dict:
    """作者手动追加第二个证据（跨章节收藏同一个东西）。"""
    db = await _connect()
    try:
        row = await db.execute("SELECT id FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        if not await row.fetchone():
            raise KeyError(f"灵感对象不存在: {inspiration_id}")
        evidence_id = await _insert_evidence(db, inspiration_id, evidence)
        await db.commit()
        _schedule_semantic_index(inspiration_id)
        return {"id": inspiration_id, "evidence_id": evidence_id}
    finally:
        await db.close()


async def get_inspiration(inspiration_id: str) -> dict | None:
    """详情：对象 + 证据列表 + AI 理解 + 魔改版本 + 反馈概览。"""
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM inspiration_objects WHERE id = ?", (inspiration_id,)
        )
        obj = await cur.fetchone()
        if not obj:
            return None

        # 触碰检索时间（供「找得到」行为学习）
        await db.execute(
            "UPDATE inspiration_objects SET last_retrieved_at = datetime('now') WHERE id = ?",
            (inspiration_id,),
        )
        await db.commit()

        ev_cur = await db.execute(
            "SELECT * FROM inspiration_evidence WHERE inspiration_id = ? ORDER BY id",
            (inspiration_id,),
        )
        evidence = [dict(r) for r in await ev_cur.fetchall()]

        tr_cur = await db.execute(
            "SELECT * FROM inspiration_transformations WHERE inspiration_id = ? ORDER BY id",
            (inspiration_id,),
        )
        transformations = [dict(r) for r in await tr_cur.fetchall()]

        fb_cur = await db.execute(
            "SELECT action, context, created_at FROM inspiration_feedback WHERE inspiration_id = ? ORDER BY id DESC LIMIT 50",
            (inspiration_id,),
        )
        feedback = [dict(r) for r in await fb_cur.fetchall()]

        data = dict(obj)
        data["usages"] = _parse_usages(data)
        data["evidence"] = evidence
        data["transformations"] = transformations
        data["feedback"] = feedback
        data["ai_interpretation"] = _parse_json(obj["ai_interpretation"])
        data["benchmark_analysis"] = _parse_json(obj["benchmark_analysis"]) if obj["benchmark_analysis"] else None
        return data
    finally:
        await db.close()


async def list_inspirations(
    status: str | None = None,
    source_type: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
    usage: str | None = None,
    used: bool | None = None,
    order: str | None = None,
) -> dict:
    """列表（结构化过滤全下推后端 + 可选关键词 + 分页）。

    - 默认排除 suppressed（「全部」口径，页头另注已抑制数）；
    - usage: incubate/fusion/outline/transform 按多值去向筛，pending=无去向；
    - used=True: 已使用（任一去向或 feedback use 计数>0，含已抑制也可见）；
    - source_type 走 SOURCE_ALIASES 兼容存量旧值；
    - 返回 counts（页签计数）/ source_counts（左栏分类计数），不受分页截断影响；
    - 每条带 usages 多值 + 首条证据摘要（卡片不再显「无备注」）。
    """
    db = await _connect()
    try:
        await _sweep_auto_dormant(db)
        await db.commit()

        where = ["1=1"]
        args: list = []
        if status:
            where.append("o.status = ?")
            args.append(status)
        elif not used:
            # 未指定状态时默认隐藏「不再推荐」；已使用页签要能看到用过后被抑制的条目
            where.append("o.status != ?")
            args.append(STATUS_SUPPRESSED)
        if source_type:
            aliases = SOURCE_ALIASES.get(source_type, [source_type])
            placeholders = ",".join("?" for _ in aliases)
            if source_type == SRC_READING:
                # 存量 imported_work 只算带证据的阅读收藏，旧购物车对标书不混入
                where.append(
                    f"(o.source_type = ? OR (o.source_type = ? AND EXISTS "
                    f"(SELECT 1 FROM inspiration_evidence e WHERE e.inspiration_id = o.id)))"
                )
                args.extend([SRC_READING, SRC_IMPORTED_WORK])
            else:
                where.append(f"o.source_type IN ({placeholders})")
                args.extend(aliases)
        if usage:
            if usage == "pending":
                where.append("COALESCE(o.usages, '') IN ('', '[]') AND COALESCE(o.usage, '') = ''")
            elif usage in USAGE_VALUES:
                where.append("(o.usages LIKE ? OR o.usage = ?)")
                args.extend([f'%"{usage}"%', usage])
        if used:
            where.append(
                "((COALESCE(o.usages, '') NOT IN ('', '[]')) OR COALESCE(o.usage, '') != '' "
                "OR EXISTS (SELECT 1 FROM inspiration_feedback f "
                "WHERE f.inspiration_id = o.id AND f.action = 'use'))"
            )

        object_ids: set[str] | None = None
        if keyword and keyword.strip():
            object_ids = await _fts_keyword_ids(db, keyword.strip(), limit=500)
            # 双搜索合并（批2C）：列表这一个搜索框同时按意思找相近的。
            # 语义模型已就绪才并入结果；未就绪时后台预热，不阻塞本次列表，
            # 下一次搜索即可命中语义相近条目（不再另开「主动搜索」弹窗）。
            if _SEM_INIT_STATE == "ok":
                sem_ids = await _safe_semantic_search(keyword.strip())
                object_ids |= set(sem_ids.keys())
            elif _SEM_INIT_STATE == "uninit":
                asyncio.get_running_loop().create_task(
                    _safe_semantic_search(keyword.strip()))

        counts = await _tab_counts(db)
        source_counts = await _source_counts(db)
        if object_ids is not None and not object_ids:
            return {"items": [], "total": 0, "counts": counts, "source_counts": source_counts}

        if object_ids is not None:
            placeholders = ",".join("?" for _ in object_ids)
            where.append(f"o.id IN ({placeholders})")
            args.extend(object_ids)

        where_sql = " AND ".join(where)
        # 最近收藏按收藏时间（created_at），其余按更新时间
        order_sql = "o.created_at DESC" if order == "created" else "o.updated_at DESC"
        total_cur = await db.execute(
            f"SELECT COUNT(*) FROM inspiration_objects o WHERE {where_sql}", args
        )
        total = (await total_cur.fetchone())[0]

        cur = await db.execute(
            f"""
            SELECT o.id, o.title, o.source_type, o.user_note, o.status, o.feedback_weight,
                   o.ai_interpretation, o.created_at, o.updated_at, o.last_retrieved_at,
                   o.usage, o.usages, o.source_work, o.benchmark_analysis,
                   o.external_id, o.incubation_project_id,
                   o.snoozed_until, o.material_role,
                   (SELECT COUNT(*) FROM inspiration_feedback f
                     WHERE f.inspiration_id = o.id AND f.action = 'use') AS used_count,
                   (SELECT substr(e.raw_text, 1, 160) FROM inspiration_evidence e
                     WHERE e.inspiration_id = o.id ORDER BY e.id LIMIT 1) AS evidence_excerpt,
                   (SELECT e.source_work_id FROM inspiration_evidence e
                     WHERE e.inspiration_id = o.id ORDER BY e.id LIMIT 1) AS evidence_source,
                   (SELECT e.chapter_id FROM inspiration_evidence e
                     WHERE e.inspiration_id = o.id ORDER BY e.id LIMIT 1) AS evidence_chapter
            FROM inspiration_objects o WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*args, limit, offset],
        )
        rows = await cur.fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["usages"] = _parse_usages(d)
            d["evidence_excerpt"] = d.get("evidence_excerpt") or ""
            d["ai_interpretation"] = _parse_json(d.get("ai_interpretation"))
            d["benchmark_analysis"] = _parse_json(d.get("benchmark_analysis")) if d.get("benchmark_analysis") else None
            items.append(d)
        return {"items": items, "total": total, "counts": counts, "source_counts": source_counts}
    finally:
        await db.close()


async def _tab_counts(db: aiosqlite.Connection) -> dict:
    """页签计数（全库口径，不受当前筛选/分页影响）。"""
    cur = await db.execute(
        """
        SELECT
          SUM(CASE WHEN status != 'suppressed' THEN 1 ELSE 0 END) AS all_count,
          SUM(CASE WHEN status = 'dormant' THEN 1 ELSE 0 END) AS dormant,
          SUM(CASE WHEN status = 'suppressed' THEN 1 ELSE 0 END) AS suppressed,
          SUM(CASE WHEN status = 'converted' THEN 1 ELSE 0 END) AS converted,
          SUM(CASE WHEN (COALESCE(usages, '') NOT IN ('', '[]')) OR COALESCE(usage, '') != ''
                    OR EXISTS (SELECT 1 FROM inspiration_feedback f
                               WHERE f.inspiration_id = inspiration_objects.id AND f.action = 'use')
                   THEN 1 ELSE 0 END) AS used,
          COUNT(*) AS total_all
        FROM inspiration_objects
        """
    )
    row = await cur.fetchone()
    return {
        "all": int(row["all_count"] or 0),
        "dormant": int(row["dormant"] or 0),
        "suppressed": int(row["suppressed"] or 0),
        "converted": int(row["converted"] or 0),
        "used": int(row["used"] or 0),
        "total_all": int(row["total_all"] or 0),
    }


async def _source_counts(db: aiosqlite.Connection) -> dict:
    """来源分类计数（左栏用）：别名合并口径，全部=非抑制总数。"""
    cur = await db.execute(
        "SELECT source_type, COUNT(*) AS n FROM inspiration_objects "
        "WHERE status != ? GROUP BY source_type",
        (STATUS_SUPPRESSED,),
    )
    raw_counts = {r["source_type"]: int(r["n"]) for r in await cur.fetchall()}
    # reading 别名只含带证据的存量 imported_work，单独数
    cur = await db.execute(
        "SELECT COUNT(*) FROM inspiration_objects o WHERE o.status != ? "
        "AND o.source_type = ? AND EXISTS "
        "(SELECT 1 FROM inspiration_evidence e WHERE e.inspiration_id = o.id)",
        (STATUS_SUPPRESSED, SRC_IMPORTED_WORK),
    )
    legacy_reading = int((await cur.fetchone())[0] or 0)
    counts = dict(raw_counts)
    counts[SRC_READING] = raw_counts.get(SRC_READING, 0) + legacy_reading
    counts[SRC_AI_READER] = raw_counts.get(SRC_AI_READER, 0) + raw_counts.get(SRC_ANALYSIS_RESULT, 0)
    counts[""] = sum(raw_counts.values())
    return counts


async def _fts_keyword_ids(db: aiosqlite.Connection, keyword: str, limit: int = 200) -> set[str]:
    """关键词命中：优先 FTS（trigram 中文子串），FTS 无命中或关键词过短时 LIKE 兜底。

    trigram 分词器无法匹配 <3 字符的子串（如「古剑」），中文短词必须走 LIKE。
    """
    ids: set[str] = set()
    try:
        quoted = '"' + keyword.replace('"', '""') + '"'
        cur = await db.execute(
            "SELECT object_id FROM inspiration_fts WHERE inspiration_fts MATCH ? LIMIT ?",
            (quoted, limit),
        )
        ids = {row["object_id"] for row in await cur.fetchall()}
    except Exception as e:
        logger.warning("[灵感箱] FTS 检索失败（走 LIKE 兜底）: %s", e)

    from app.services.pinyin_search import is_latin_query
    latin_kw = is_latin_query(keyword)
    if ids and not latin_kw:
        return ids
    # LIKE 兜底：FTS 无命中时（含 trigram 盲区短词）按整词子串匹配；
    # 多词（空格分隔）每词都须命中（AND），不再 2 字窗口 OR 扩大误召回。
    try:
        tokens = [t for t in keyword.split() if t] or [keyword]
        conds = []
        args: list = []
        for tok in tokens:
            like = f"%{tok}%"
            conds.append(
                "(title LIKE ? OR user_note LIKE ? OR id IN "
                "(SELECT inspiration_id FROM inspiration_evidence WHERE raw_text LIKE ?))"
            )
            args.extend([like, like, like])
        cur = await db.execute(
            f"SELECT id FROM inspiration_objects WHERE {' AND '.join(conds)} LIMIT ?",
            [*args, limit],
        )
        ids |= {row["id"] for row in await cur.fetchall()}
    except Exception as e:
        logger.warning("[灵感箱] LIKE 兜底失败: %s", e)
    if latin_kw:
        # 拼音搜：标题/备注/证据正文全拼+首字母+多音字，与字面命中取并集
        try:
            from app.services.pinyin_search import pinyin_any_match
            cur = await db.execute(
                "SELECT o.id, o.title, o.user_note, "
                "(SELECT group_concat(e.raw_text, ' ') FROM inspiration_evidence e "
                " WHERE e.inspiration_id = o.id) AS evidence_text "
                "FROM inspiration_objects o"
            )
            rows = [dict(r) for r in await cur.fetchall()]
            def _scan(rows=rows):
                return {r["id"] for r in rows if pinyin_any_match(
                    [r.get("title"), r.get("user_note"), r.get("evidence_text")], keyword)}
            ids |= await asyncio.to_thread(_scan)
        except Exception as e:
            logger.warning("[灵感箱] 拼音检索失败: %s", e)
    return ids


async def set_status(inspiration_id: str, status: str) -> dict:
    db = await _connect()
    try:
        await db.execute(
            "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (status, inspiration_id),
        )
        await db.commit()
        return {"id": inspiration_id, "status": status}
    finally:
        await db.close()


# ================= 反馈 =================

async def add_feedback(inspiration_id: str, action: str, context: dict | None = None) -> dict:
    """记录作者行为并落状态/去向。

    - suppress 不再推荐（任何状态可抑制）；restore 恢复推荐/唤醒沉淀 → active；
    - dormant 手动沉淀；undo_not_relevant 撤销不相关降权；
    - use 记一次使用，context.usage ∈ incubate/fusion/outline/transform 时
      回写多值去向（已使用口径统一）；outline 去向同时标 converted，
      其余去向不改状态（沉淀中被使用则唤醒）。
    """
    context = context or {}
    db = await _connect()
    try:
        row = await db.execute("SELECT status, feedback_weight FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        obj = await row.fetchone()
        if not obj:
            raise KeyError(f"灵感对象不存在: {inspiration_id}")

        await db.execute(
            "INSERT INTO inspiration_feedback(inspiration_id, action, context) VALUES (?, ?, ?)",
            (inspiration_id, action, json.dumps(context, ensure_ascii=False)),
        )

        if action == "suppress":
            await db.execute(
                "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (STATUS_SUPPRESSED, inspiration_id),
            )
        elif action == "ignore":
            # 「暂时不用」真分支（此前无分支、只记一条反馈就报成功）：
            # 暂缓 SNOOZE_DAYS 天——到期前不进静默召回，权重不动，
            # 列表仍可见并标到期日；restore 提前唤回。
            await db.execute(
                "UPDATE inspiration_objects SET snoozed_until = datetime('now', ?), "
                "updated_at = datetime('now') WHERE id = ?",
                (f"+{SNOOZE_DAYS} days", inspiration_id),
            )
        elif action == "restore":
            await db.execute(
                "UPDATE inspiration_objects SET status = ?, snoozed_until = '', "
                "last_retrieved_at = datetime('now'), "
                "updated_at = datetime('now') WHERE id = ?",
                (STATUS_ACTIVE, inspiration_id),
            )
        elif action == "dormant":
            if obj["status"] != STATUS_SUPPRESSED:
                await db.execute(
                    "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                    (STATUS_DORMANT, inspiration_id),
                )
        elif action == "not_relevant":
            new_weight = max(0.05, float(obj["feedback_weight"]) - 0.5)
            await db.execute(
                "UPDATE inspiration_objects SET feedback_weight = ?, updated_at = datetime('now') WHERE id = ?",
                (new_weight, inspiration_id),
            )
        elif action == "undo_not_relevant":
            new_weight = min(1.0, float(obj["feedback_weight"]) + 0.5)
            await db.execute(
                "UPDATE inspiration_objects SET feedback_weight = ?, updated_at = datetime('now') WHERE id = ?",
                (new_weight, inspiration_id),
            )
        elif action in ("view", "retrieve"):
            await db.execute(
                "UPDATE inspiration_objects SET last_retrieved_at = datetime('now') WHERE id = ?",
                (inspiration_id,),
            )
        elif action == "use":
            usage = str(context.get("usage") or "")
            if usage in USAGE_VALUES:
                await _add_usage(db, inspiration_id, usage,
                                 str(context.get("incubation_project_id") or ""))
                if usage == USAGE_OUTLINE:
                    await db.execute(
                        "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                        (STATUS_CONVERTED, inspiration_id),
                    )
                elif obj["status"] == STATUS_DORMANT:
                    await db.execute(
                        "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                        (STATUS_ACTIVE, inspiration_id),
                    )
            else:
                # 旧口径 use（无去向）：保持标 converted 的历史行为
                await db.execute(
                    "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                    (STATUS_CONVERTED, inspiration_id),
                )

        await db.commit()
        cur = await db.execute(
            "SELECT status, feedback_weight, usage, usages, snoozed_until, material_role "
            "FROM inspiration_objects WHERE id = ?",
            (inspiration_id,),
        )
        now = await cur.fetchone()
        return {"id": inspiration_id, "action": action, "status": now["status"],
                "feedback_weight": now["feedback_weight"],
                "snoozed_until": now["snoozed_until"] or "",
                "material_role": now["material_role"] or "",
                "usages": _parse_usages(dict(now))}
    finally:
        await db.close()


async def batch_feedback(object_ids: list[str], action: str) -> dict:
    """批量反馈（抑制/恢复/沉淀），逐个走 add_feedback，返回 {updated, not_found}。"""
    updated = 0
    not_found: list[str] = []
    for oid in object_ids:
        try:
            await add_feedback(oid, action, {"batch": True})
            updated += 1
        except KeyError:
            not_found.append(oid)
    return {"updated": updated, "not_found": not_found}


async def update_inspiration(inspiration_id: str, title: str | None = None,
                             user_note: str | None = None) -> dict:
    """编辑标题/备注（收藏写错不用删了重收，证据不动）。"""
    db = await _connect()
    try:
        cur = await db.execute("SELECT id FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        if not await cur.fetchone():
            raise KeyError(f"灵感对象不存在: {inspiration_id}")
        sets, args = [], []
        if title is not None:
            title = title.strip()
            if not title:
                raise ValueError("灵感标题不能为空")
            sets.append("title = ?")
            args.append(title[:200])
        if user_note is not None:
            sets.append("user_note = ?")
            args.append(user_note)
        if sets:
            sets.append("updated_at = datetime('now')")
            await db.execute(
                f"UPDATE inspiration_objects SET {', '.join(sets)} WHERE id = ?",
                [*args, inspiration_id],
            )
            await db.commit()
            _schedule_semantic_index(inspiration_id)
        return {"id": inspiration_id, "updated": bool(sets)}
    finally:
        await db.close()


async def create_from_fusion(session_id: str, title: str, content: str,
                             user_note: str = "") -> dict:
    """融合工作台产物手动回流灵感箱（fusion_result 真生产方）。

    幂等键 fusion:{session_id}:{标题哈希}，同一产物重复回流不建第二条。
    """
    digest = hashlib.sha256((title or "").encode("utf-8")).hexdigest()[:12]
    evidence = [{"raw_text": content, "source_work_id": f"融合会话 {session_id}"}] if (content or "").strip() else None
    return await create_inspiration(
        title=title,
        source_type=SRC_FUSION_RESULT,
        user_note=user_note or "融合工作台产物回流",
        evidence=evidence,
        external_id=f"fusion:{session_id}:{digest}",
    )


# ================= 检索：硬过滤 → FTS → 语义 → Rerank =================

async def _collect_candidates(query: str, source_work_id: str | None = None,
                              include_dormant: bool = False) -> list[dict]:
    """FTS + 语义双通道召回候选（合并打分），硬过滤在 SQL 层完成。

    静默召回（recommend）排除 suppressed + dormant（沉淀不进主动召回）；
    主动搜索 include_dormant=True，沉淀条目仍可被作者主动找到。
    """
    db = await _connect()
    try:
        await _sweep_auto_dormant(db)
        await db.commit()
        # 1. 硬过滤（SQL）：非 suppressed（静默召回再排 dormant）；可选按来源作品过滤
        sql = ("SELECT id, title, user_note, feedback_weight, status, source_type "
               "FROM inspiration_objects WHERE status != ?")
        args: list = [STATUS_SUPPRESSED]
        if not include_dormant:
            sql += " AND status != ?"
            args.append(STATUS_DORMANT)
            # 暂时不用未到期：不进静默召回（主动搜索 include_dormant 仍可找到）
            sql += " AND (COALESCE(snoozed_until, '') = '' OR snoozed_until <= datetime('now'))"
        if source_work_id:
            sql += (
                " AND id IN (SELECT DISTINCT inspiration_id FROM inspiration_evidence"
                " WHERE source_work_id = ?)"
            )
            args.append(source_work_id)
        cur = await db.execute(sql, args)
        objects = {r["id"]: dict(r) for r in await cur.fetchall()}

        # 2. 全文通道
        fts_ids = await _fts_keyword_ids(db, query, limit=60)
        # 3. 语义通道（一次性初始化超时；失败即禁用，全文检索不受影响）
        sem_ids = await _safe_semantic_search(query)

        # 4. 合并打分：任一通道命中即候选；分取较高者 × 反馈权重
        candidates: list[dict] = []
        all_ids = set(fts_ids) | set(sem_ids.keys())
        for oid in all_ids:
            obj = objects.get(oid)
            if not obj:
                continue
            kw_score = 1.0 if oid in fts_ids else 0.0
            sem_score = sem_ids.get(oid, 0.0)
            score = max(kw_score, sem_score) * max(0.05, float(obj["feedback_weight"] or 1.0))
            candidates.append({
                "id": oid,
                "title": obj["title"],
                "user_note": obj.get("user_note") or "",
                "status": obj.get("status") or STATUS_ACTIVE,
                "source_type": obj.get("source_type") or SRC_MANUAL,
                "score": round(score, 4),
                "kw_hit": oid in fts_ids,
                "sem_hit": oid in sem_ids,
            })
        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates[:30]
    finally:
        await db.close()


async def _safe_semantic_search(query: str) -> dict[str, float]:
    """语义召回（带一次性初始化超时）。模型冷启动/下载卡住时 15s 后禁用本进程语义通道。

    返回 {object_id: 相似度(0~1)}。
    """
    global _SEM_INIT_STATE
    if _SEM_INIT_STATE == "failed":
        return {}
    try:
        if _SEM_INIT_STATE == "uninit":
            # 首次：带超时跑在独立线程，防止 import/模型加载阻塞事件循环
            await asyncio.wait_for(
                asyncio.to_thread(_init_semantic),
                timeout=_SEM_INIT_TIMEOUT,
            )
            _SEM_INIT_STATE = "ok"
        from app.reader_v2.services import embedding_service
        matches = embedding_service.search_inspirations(query, n_results=20)
        return {m["object_id"]: 1.0 - m["distance"] for m in matches}
    except asyncio.TimeoutError:
        _SEM_INIT_STATE = "failed"
        logger.warning("[灵感箱] 语义模型初始化超时，本次进程禁用语义召回（全文仍可用）")
        return {}
    except Exception as e:
        _SEM_INIT_STATE = "failed"
        logger.warning("[灵感箱] 语义召回失败，禁用语义通道: %s", e)
        return {}


def _schedule_semantic_index(object_id: str) -> None:
    if _SEM_INIT_STATE != "ok":
        return
    try:
        asyncio.get_running_loop().create_task(_semantic_index_async(object_id))
    except RuntimeError:
        pass


async def _semantic_index_async(object_id: str) -> None:
    try:
        db = await _connect()
        try:
            cur = await db.execute(
                "SELECT title, user_note, source_type FROM inspiration_objects WHERE id = ?",
                (object_id,),
            )
            obj = await cur.fetchone()
            if not obj:
                return
            ev_cur = await db.execute(
                "SELECT raw_text FROM inspiration_evidence WHERE inspiration_id = ? ORDER BY id LIMIT 3",
                (object_id,),
            )
            evidence = [r["raw_text"] for r in await ev_cur.fetchall()]
        finally:
            await db.close()
        text = "\n".join([obj["title"], obj["user_note"] or "", *evidence])
        from app.reader_v2.services import embedding_service
        await asyncio.to_thread(
            embedding_service.index_inspiration, object_id, text, obj["source_type"]
        )
    except Exception as e:
        logger.warning("[灵感箱] 语义索引维护失败（全文仍可用）: %s", e)


def _schedule_semantic_remove(object_id: str) -> None:
    if _SEM_INIT_STATE != "ok":
        return
    try:
        from app.reader_v2.services import embedding_service
        remove = getattr(embedding_service, "remove_inspiration", None)
        if remove:
            asyncio.get_running_loop().create_task(asyncio.to_thread(remove, object_id))
    except Exception as e:
        logger.warning("[灵感箱] 语义索引移除失败: %s", e)


def _init_semantic() -> None:
    """冷启动语义模型（在独立线程中执行，配合超时保护）。"""
    from app.reader_v2.services import embedding_service
    embedding_service._get_embed_fn()


def _extract_first_evidence(text: str, max_len: int = 160) -> str:
    """从原文截取证据摘录（供 Rerank 展示）。"""
    text = (text or "").strip().replace("\n", " ")
    return text[:max_len]


async def _rerank_with_llm(query: str, candidates: list[dict], limit: int) -> list[dict]:
    """LLM 只负责排序 + 一句解释（绝不盲搜）。失败降级为原顺序。"""
    if not candidates:
        return []
    from app.core.llm_helper import call_llm

    pool = candidates[:10]
    cand_lines = "\n".join(
        f"{i + 1}. id={c['id']} 标题：{c['title'][:40]}"
        for i, c in enumerate(pool)
    )
    prompt = (
        "你是灵感召回排序器。根据当前创作语境，从候选中选出最值得作者现在参考的 "
        f"{min(limit, len(pool))} 条，按价值从高到低排序。\n"
        "创作语境：" + (query[:300] if query else "（无）") + "\n\n候选：\n" + cand_lines + "\n\n"
        '只输出 JSON：{"results":[{"id":"...", "score":0.0-1.0, "reason":"不超过30字，说明为什么适合当前创作"}]}'
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("inspiration_recall_ranker", "你是网文创作灵感召回排序器，只依据给定候选输出 JSON。")},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=800,
            feature_domain="inspiration_box",
        )
        parsed = _parse_json(raw)
        results = parsed.get("results") if isinstance(parsed, dict) else None
        if not isinstance(results, list):
            return candidates[:limit]
        by_id = {c["id"]: c for c in candidates}
        ordered: list[dict] = []
        for r in results:
            c = by_id.get(str(r.get("id", "")))
            if not c:
                continue
            c["reason"] = str(r.get("reason", ""))[:60]
            c["ai_score"] = float(r.get("score", 0.5))
            ordered.append(c)
        return ordered[:limit] if ordered else candidates[:limit]
    except Exception as e:
        logger.warning("[灵感箱] Rerank 失败（按原顺序返回）: %s", e)
        return candidates[:limit]


async def search_inspirations(
    query: str,
    source_work_id: str | None = None,
    limit: int = 8,
) -> dict:
    """主动搜索：硬过滤 → FTS/语义 → Rerank → 少量高价值候补。"""
    query = (query or "").strip()
    if not query:
        return {"items": [], "message": "请输入搜索内容"}
    candidates = await _collect_candidates(query, source_work_id, include_dormant=True)
    if not candidates:
        return {"items": [], "message": "没有找到匹配的灵感"}

    limit = max(1, min(int(limit or 8), 20))
    if any(c["kw_hit"] for c in candidates):
        # 精确关键词命中直接出结果，不等模型；语义-only 候选才走 LLM Rerank
        ordered = sorted(candidates, key=lambda c: (not c["kw_hit"], -c["score"]))[:limit]
        for c in ordered:
            c.setdefault("reason", "关键词命中" if c["kw_hit"] else "语义相近")
    else:
        ordered = await _rerank_with_llm(query, candidates, limit)
    items = []
    db = await _connect()
    try:
        for c in ordered:
            cur = await db.execute(
                "SELECT raw_text, chapter_id, source_work_id FROM inspiration_evidence "
                "WHERE inspiration_id = ? ORDER BY id LIMIT 1",
                (c["id"],),
            )
            ev = await cur.fetchone()
            items.append({
                "id": c["id"],
                "title": c["title"],
                "user_note": c["user_note"],
                "status": c.get("status", STATUS_ACTIVE),
                "source_type": c.get("source_type", SRC_MANUAL),
                "reason": c.get("reason", ""),
                "evidence_excerpt": _extract_first_evidence(ev["raw_text"]) if ev else "",
                "source_work_id": ev["source_work_id"] if ev else "",
                "chapter_id": ev["chapter_id"] if ev else "",
            })
    finally:
        await db.close()
    return {"items": items}


async def recommend_inspirations(
    work_id: str | None = None,
    chapter_id: str | None = None,
    context_text: str | None = None,
    limit: int = 3,
) -> dict:
    """编辑器右侧静默候补。宁缺毋滥：无高质量匹配就返回空。"""
    query = (context_text or "").strip()
    if not query:
        return {"items": [], "message": "暂无特别匹配的灵感"}
    query = query[:400]
    candidates = await _collect_candidates(query, work_id)
    if not candidates:
        return {"items": [], "message": "暂无特别匹配的灵感"}

    ordered = await _rerank_with_llm(query, candidates, min(limit, 3))
    items = []
    db = await _connect()
    try:
        for c in ordered:
            cur = await db.execute(
                "SELECT raw_text, chapter_id, source_work_id FROM inspiration_evidence "
                "WHERE inspiration_id = ? ORDER BY id LIMIT 1",
                (c["id"],),
            )
            ev = await cur.fetchone()
            items.append({
                "id": c["id"],
                "title": c["title"],
                "reason": c.get("reason", ""),
                "evidence_excerpt": _extract_first_evidence(ev["raw_text"]) if ev else "",
                "source_work_id": ev["source_work_id"] if ev else "",
                "chapter_id": ev["chapter_id"] if ev else "",
            })
    finally:
        await db.close()
    if not items:
        return {"items": [], "message": "暂无特别匹配的灵感"}
    return {"items": items}


# ================= 魔改（独立变体，不覆盖原灵感） =================

async def create_transformation(
    inspiration_id: str,
    target_work_id: str = "",
    instruction: str = "",
) -> dict:
    """魔改：读 原灵感+证据+当前作品上下文 → 生成独立 Transformation。"""
    data = await get_inspiration(inspiration_id)
    if not data:
        raise KeyError(f"灵感对象不存在: {inspiration_id}")

    evidence_text = "\n\n".join(
        f"证据{i + 1}（{e['source_work_id'] or '未知来源'}/第{e['chapter_id'] or '?'}章）：{e['raw_text'][:500]}"
        for i, e in enumerate(data["evidence"][:5])
    )
    target_ctx = ""
    if target_work_id:
        target_ctx = await _lookup_work_context(target_work_id)

    from app.core.llm_helper import call_llm

    prompt = (
        get_prompt(
            "inspiration_translate_header",
            "你是网文灵感转译引擎。任务：把参考灵感转译成适合目标小说（作者自己作品）的创作方案。\n"
            "原则：先提取核心创作机制，再转译为目标世界观下的版本；不得覆盖原始灵感。\n\n",
        )
        + f"【原始灵感】标题：{data['title']}\n{data['user_note'] or ''}\n\n"
        f"【原始证据】\n{evidence_text or '（无）'}\n\n"
        f"【目标作品上下文】\n{target_ctx or '（未指定，通用转译）'}\n\n"
        f"【作者附加要求】{instruction or '（无）'}\n\n"
        "输出 JSON：{\"mechanism\":\"提取出的核心创作机制，40字内\","
        "\"plans\":[{\"title\":\"方案名\",\"content\":\"具体转译内容 120-200 字，贴合目标作品\"}]}，"
        "plans 生成 2-3 个差异化方向。只输出 JSON。"
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("inspiration_translator", "你是网文灵感转译引擎，输出 JSON，绝不让 AI 理解冒充事实。")},
                {"role": "user", "content": prompt},
            ],
            temperature=0.7,
            max_tokens=1800,
            feature_domain="inspiration_box",
        )
        parsed = _parse_json(raw)
        mechanism = str(parsed.get("mechanism", "")) if isinstance(parsed, dict) else ""
        plans = parsed.get("plans") if isinstance(parsed, dict) else []
        content = json.dumps({"mechanism": mechanism, "plans": plans}, ensure_ascii=False)
        if not plans:
            content = raw or ""
    except Exception as e:
        logger.error("[灵感箱] 魔改失败: %s", e)
        raise RuntimeError("魔改生成失败，请检查模型配置后重试") from e

    db = await _connect()
    try:
        cur = await db.execute(
            """
            INSERT INTO inspiration_transformations(
                inspiration_id, target_work_id, source_version, transformed_content, status
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (inspiration_id, target_work_id, 1, content, "draft"),
        )
        tr_id = int(cur.lastrowid)
        await _add_usage(db, inspiration_id, USAGE_TRANSFORM)
        await db.execute(
            "INSERT INTO inspiration_feedback(inspiration_id, action, context) VALUES (?, 'use', ?)",
            (inspiration_id, json.dumps({"usage": USAGE_TRANSFORM, "transformation_id": tr_id}, ensure_ascii=False)),
        )
        await db.execute(
            "UPDATE inspiration_objects SET updated_at = datetime('now') WHERE id = ?",
            (inspiration_id,),
        )
        await db.commit()
        return {"id": tr_id, "inspiration_id": inspiration_id, "transformed_content": content}
    finally:
        await db.close()


async def _lookup_work_context(work_id: str) -> str:
    """取目标作品上下文：优先 app.db novels；再尝试 reader.db。"""
    parts = []
    try:
        db = await aiosqlite.connect(str(DATABASE_PATH), timeout=10.0)
        db.row_factory = aiosqlite.Row
        try:
            cur = await db.execute(
                "SELECT title, genre, description FROM novels WHERE id = ?",
                (work_id,),
            )
            n = await cur.fetchone()
            if n:
                parts.append(f"书名：{n['title']}")
                if n["genre"]:
                    parts.append(f"题材：{n['genre']}")
                if n["description"]:
                    parts.append(f"简介：{str(n['description'])[:300]}")
        finally:
            await db.close()
    except Exception as e:
        logger.warning("[灵感箱] 目标作品查询失败（忽略）: %s", e)

    if not parts:
        try:
            from app.reader_v2.infra.config import DB_PATH as READER_DB_PATH
            db = await aiosqlite.connect(str(READER_DB_PATH), timeout=10.0)
            db.row_factory = aiosqlite.Row
            try:
                cur = await db.execute(
                    "SELECT title FROM novels WHERE id = ?", (work_id,)
                )
                n = await cur.fetchone()
                if n:
                    parts.append(f"书名：{n['title']}")
            finally:
                await db.close()
        except Exception as exc:
            logger.debug("[inspiration_box_service] Suppressed: %s", exc)
    return "\n".join(parts)


async def convert_to_outline(
    inspiration_id: str,
    target_work_id: str,
    transformation_id: int | None = None,
    use_transformation: bool = True,
) -> dict:
    """魔改结果加入大纲（T7 溯源：原始作品 → 灵感 → 魔改 → 我的小说大纲）。

    目标作品必须是真实存在的作品（novels 表），写错不再生成孤儿大纲行；
    transformation_id 未指定时默认带最新魔改版本，use_transformation=False 可跳过。
    """
    data = await get_inspiration(inspiration_id)
    if not data:
        raise KeyError(f"灵感对象不存在: {inspiration_id}")

    db = await _connect()
    try:
        cur = await db.execute("SELECT id FROM novels WHERE id = ?", (target_work_id,))
        if not await cur.fetchone():
            raise ValueError("目标作品不存在，请从作品列表中选择")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"目标作品校验失败：{e}") from e
    finally:
        await db.close()

    tr_content = ""
    tr_status = ""
    if use_transformation:
        db = await _connect()
        try:
            if transformation_id:
                cur = await db.execute(
                    "SELECT id, transformed_content, status FROM inspiration_transformations "
                    "WHERE id = ? AND inspiration_id = ?",
                    (transformation_id, inspiration_id),
                )
            else:
                cur = await db.execute(
                    "SELECT id, transformed_content, status FROM inspiration_transformations "
                    "WHERE inspiration_id = ? ORDER BY id DESC LIMIT 1",
                    (inspiration_id,),
                )
            tr = await cur.fetchone()
            if tr:
                transformation_id = int(tr["id"])
                tr_content = tr["transformed_content"]
                tr_status = tr["status"]
        finally:
            await db.close()

    # 组装大纲条目：机制摘要 + 转译内容
    mechanism = ""
    plans_text = ""
    if tr_content:
        parsed = _parse_json(tr_content)
        if isinstance(parsed, dict) and parsed.get("plans"):
            mechanism = str(parsed.get("mechanism", ""))
            plans_text = "\n\n".join(
                f"方案{i + 1}《{p.get('title', '')}》：{p.get('content', '')}"
                for i, p in enumerate(parsed["plans"])
            )
    if not plans_text:
        plans_text = data["user_note"] or data["title"]

    mechanism_line = f"核心机制：{mechanism}\n" if mechanism else ""
    outline_content = (
        f"【灵感转化】源自「{data['title']}」（灵感 {inspiration_id}）\n"
        f"{mechanism_line}"
        f"{plans_text}"
    )

    db = await _connect()
    try:
        cur = await db.execute(
            """
            INSERT INTO outlines(novel_id, title, content, chapter_range)
            VALUES (?, ?, ?, ?)
            """,
            (target_work_id, f"[灵感] {data['title'][:50]}", outline_content, ""),
        )
        outline_id = int(cur.lastrowid)

        if transformation_id and tr_status == "draft":
            await db.execute(
                "UPDATE inspiration_transformations SET status = 'used', target_node_id = ?, updated_at = datetime('now') WHERE id = ?",
                (str(outline_id), transformation_id),
            )
        await _add_usage(db, inspiration_id, USAGE_OUTLINE)
        await db.execute(
            "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (STATUS_CONVERTED, inspiration_id),
        )
        await db.execute(
            "INSERT INTO inspiration_feedback(inspiration_id, action, context) VALUES (?, 'use', ?)",
            (inspiration_id, json.dumps({"usage": USAGE_OUTLINE, "target_work_id": target_work_id, "outline_id": outline_id}, ensure_ascii=False)),
        )
        await db.commit()
        return {"outline_id": outline_id, "inspiration_id": inspiration_id,
                "transformation_id": transformation_id if tr_content else None}
    finally:
        await db.close()


# ================= AI 异步理解 =================

def _schedule_interpretation(inspiration_id: str) -> None:
    """收藏后立即异步启动 AI 理解（AI 挂了收藏仍成功）。"""
    try:
        asyncio.get_running_loop().create_task(_interpret_async(inspiration_id))
    except RuntimeError:
        # 无事件循环上下文（测试等）时同步执行不阻塞
        logger.warning("[灵感箱] 无事件循环，跳过后台理解: %s", inspiration_id)


async def _interpret_async(inspiration_id: str) -> None:
    try:
        await _run_interpretation(inspiration_id)
    except Exception as e:
        logger.error("[灵感箱] AI 理解失败（保持未分析状态）: %s", e)


async def _run_interpretation(inspiration_id: str) -> dict | None:
    """AI 后台理解：实体/机制/剧情作用/关系模式 → 独立 ai_interpretation 列。"""
    from app.core.llm_helper import call_llm

    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT title, user_note FROM inspiration_objects WHERE id = ?", (inspiration_id,)
        )
        obj = await cur.fetchone()
        if not obj:
            return None
        ev_cur = await db.execute(
            "SELECT raw_text FROM inspiration_evidence WHERE inspiration_id = ? ORDER BY id LIMIT 3",
            (inspiration_id,),
        )
        evidence = [r["raw_text"] for r in await ev_cur.fetchall()]
    finally:
        await db.close()

    evidence_text = "\n\n".join(f"证据{i + 1}：{t[:600]}" for i, t in enumerate(evidence))
    prompt = (
        f"【灵感标题】{obj['title']}\n"
        f"【作者备注】{obj['user_note'] or '（无）'}\n"
        f"【原文证据】\n{evidence_text or '（无）'}\n\n"
        "请分析这条灵感的创作价值。注意：输出内容全部是「AI 推断」，不得声称是原文事实。\n"
        '只输出 JSON：{"entities":["人物/物品/地点"],"scene":"场景描述","mechanisms":["创作机制，如 身份反转/假背叛真保护"],'
        '"narrative_functions":["剧情作用，如 铺垫/高潮"],"relationship_patterns":["关系模式"],'
        '"development_pattern":"跨章节发展轨迹（如 出现→埋伏→揭示）",'
        '"possible_value":["可能的创作价值，2-3条，每条30字内"],"confidence":0.0-1.0}'
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("inspiration_understanding", "你是灵感理解引擎。输出必须标记为 AI 推断，只输出 JSON。")},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=1200,
            feature_domain="inspiration_box",
        )
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            parsed = {}
        parsed["_inferred"] = True

        db = await _connect()
        try:
            await db.execute(
                "UPDATE inspiration_objects SET ai_interpretation = ?, updated_at = datetime('now') WHERE id = ?",
                (json.dumps(parsed, ensure_ascii=False), inspiration_id),
            )
            await db.commit()
        finally:
            await db.close()
        return parsed
    except Exception as e:
        logger.error("[灵感箱] AI 理解调用失败（保持未分析）: %s", e)
        return None


# ================= 对标分析（市场参考样本 → 15 字段商业资产） =================

BENCHMARK_ANALYSIS_PROMPT_DEFAULT = (
"""你是网文市场对标分析引擎。下面是一本「对标作品」的公开信息（书名/简介/分类/榜单数据），它只是市场参考样本，不是作者本人的灵感。
请从市场/商业视角输出结构化对标分析（全部基于公开信息推断，禁止编造正文情节，禁止复制原文内容）。

【输出要求】
- 只输出 JSON，不要任何解释文字。
- 全部字段必填；数组字段至少 2 项；每条 15-40 字，直接可用。
- 标注纪律：所有内容都是「市场参考」，强调可借鉴机制而非复刻。

【JSON 结构】
{
  "business_positioning": "一句话商业定位（赛道/差异化）",
  "trope_tags": ["题材标签", "2-5个"],
  "target_reader": "目标读者画像（性别/年龄/阅读偏好）",
  "ranking_performance": "榜单表现解读（热度数据说明什么）",
  "core_selling_points": ["核心卖点", "2-4个"],
  "opening_hook": "开篇钩子分析（前3章抓人机制）",
  "protagonist_model": "主角模型（身份/目标/性格标签/金手指）",
  "worldview_mechanics": "世界观机制（核心设定/升级体系/运转逻辑）",
  "satisfaction_mechanics": ["爽点机制", "2-4个"],
  "plot_structure": "剧情结构（主线走向/单元结构/卷节奏）",
  "rhythm_model": "节奏模型（张弛交替/章节推进节奏）",
  "payment_nodes": ["付费节点", "2-3个，说明埋点位置与钩子"],
  "long_term_drivers": ["长线驱动力", "2-3个"],
  "borrowable_mechanisms": ["可借鉴机制（只写机制，不写复刻内容）", "2-4个"],
  "high_risk_zones": ["高风险雷区（该题材常见翻车点）", "2-3个"]
}"""
)


async def analyze_benchmark(inspiration_id: str) -> dict | None:
    """对标分析：把「对标作品」资产加工成 15 字段市场对标分析（商业资产层）。

    分析成功写入 benchmark_analysis 列（''→JSON）；失败返回 None，不破坏原资产。
    """
    from app.core.llm_helper import call_llm

    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT title, source_type, source_work, user_note, ai_interpretation "
            "FROM inspiration_objects WHERE id = ?",
            (inspiration_id,),
        )
        obj = await cur.fetchone()
    finally:
        await db.close()
    if not obj:
        raise ValueError(f"灵感对象不存在: {inspiration_id}")

    work_name = obj["source_work"] or obj["title"].replace("对标：《", "").replace("》", "").strip()
    interp = _parse_json(obj["ai_interpretation"]) if obj["ai_interpretation"] else None
    mech_line = ""
    if isinstance(interp, dict):
        mechs = interp.get("mechanisms")
        if isinstance(mechs, list):
            mech_line = "候选机制线索：" + "、".join(str(m) for m in mechs[:5])

    prompt = (
        f"【作品名】{work_name}\n"
        f"【来源类型】{obj['source_type']}（ranking=AI扫榜对标 / book_analysis=拆书分析 / 其他）\n"
        f"【作者/平台备注】{obj['user_note'] or '（无）'}\n"
        f"{mech_line}\n\n"
        "以上是市场参考样本的公开信息，请输出对标分析 JSON。"
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("benchmark_analysis", BENCHMARK_ANALYSIS_PROMPT_DEFAULT)},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=2500,
            feature_domain="inspiration_box",
        )
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            raise ValueError("对标分析输出不是 JSON 对象")
        # 关键字段兜底，防止空结构入库
        if not parsed.get("business_positioning") and not parsed.get("core_selling_points"):
            raise ValueError("对标分析缺少关键字段（business_positioning/core_selling_points）")
        parsed["_analyzed_at"] = _now_iso()

        db = await _connect()
        try:
            await db.execute(
                "UPDATE inspiration_objects SET benchmark_analysis = ?, updated_at = datetime('now') WHERE id = ?",
                (json.dumps(parsed, ensure_ascii=False), inspiration_id),
            )
            await db.commit()
        finally:
            await db.close()
        return parsed
    except Exception as e:
        logger.error("[灵感箱] 对标分析失败（保持未分析）: %s", e)
        raise ValueError(f"对标分析失败：{e}") from e


# ================= 删除（灵感暂存箱管理） =================

async def delete_inspiration(inspiration_id: str) -> bool:
    """删除单个灵感对象，级联清理其证据 / 魔改版本 / 行为反馈 / FTS 索引。

    返回 False 表示对象不存在；返回 True 表示已删除。
    注意：删除是物理删除（作者主动清理暂存箱），与 feedback 'suppress'（软抑制）不同。
    """
    db = await _connect()
    try:
        cur = await db.execute("SELECT id FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        row = await cur.fetchone()
        if not row:
            return False
        # 先清 FTS（doc_key 前缀：{id} 与 {id}:ev{evid}）
        await _fts_delete(db, inspiration_id)
        ev_cur = await db.execute(
            "SELECT id FROM inspiration_evidence WHERE inspiration_id = ?", (inspiration_id,)
        )
        ev_ids = [r["id"] for r in await ev_cur.fetchall()]
        for eid in ev_ids:
            await _fts_delete(db, f"{inspiration_id}:ev{eid}")
        # 级联删除四层数据
        await db.execute("DELETE FROM inspiration_evidence WHERE inspiration_id = ?", (inspiration_id,))
        await db.execute("DELETE FROM inspiration_transformations WHERE inspiration_id = ?", (inspiration_id,))
        await db.execute("DELETE FROM inspiration_feedback WHERE inspiration_id = ?", (inspiration_id,))
        await db.execute("DELETE FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        await db.commit()
        _schedule_semantic_remove(inspiration_id)
        return True
    finally:
        await db.close()


async def delete_inspirations_batch(object_ids: list[str]) -> dict:
    """批量删除灵感对象（逐个走 delete_inspiration），返回 {deleted: n, not_found: [...]}。"""
    deleted = 0
    not_found: list[str] = []
    for oid in object_ids:
        ok = await delete_inspiration(oid)
        if ok:
            deleted += 1
        else:
            not_found.append(oid)
    return {"deleted": deleted, "not_found": not_found}


# ================= 工具 =================

def _now_iso() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_json(raw: str) -> dict | list | None:
    if not raw:
        return None
    text = raw.strip()
    # 去掉 markdown 代码围栏
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        # 截取第一个 { 到最后一个 }
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except Exception:
                return None
        return None
