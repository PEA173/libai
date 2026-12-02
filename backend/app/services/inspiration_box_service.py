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

# 用途（创作资产去向：每灵感必须有用途，无用途则视为待处理）
USAGE_INCUBATE = "incubate"   # 已进入孵化
USAGE_FUSION = "fusion"       # 进入融合工作台
USAGE_OUTLINE = "outline"     # 已转大纲
USAGE_PENDING = ""            # 未归类（待处理）


def _new_object_id() -> str:
    return "insp_" + uuid.uuid4().hex[:12]


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def _connect() -> aiosqlite.Connection:
    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    return db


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
) -> dict:
    """创建灵感对象（收藏立即成功，AI 理解后台异步）。evidence 可传单个 dict 或多个。

    usage: 创作资产用途（USAGE_INCUBATE/FUSION/OUTLINE/MATERIAL，空=待处理）
    source_work: 关联的作品/书名（如对标书名），用于资产溯源
    """
    title = (title or "").strip()
    if not title:
        raise ValueError("灵感标题不能为空")
    object_id = _new_object_id()
    db = await _connect()
    try:
        await db.execute(
            """
            INSERT INTO inspiration_objects(id, owner_id, title, source_type, user_note, status, usage, source_work)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (object_id, owner_id, title[:200], source_type, user_note or "", STATUS_ACTIVE, usage, (source_work or "")[:200]),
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

    return {"id": object_id, "status": "processing", "evidence_id": evidence_id}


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
) -> dict:
    """列表（结构化过滤 + 可选关键词）。默认排除 suppressed（作者明确不再推荐）。"""
    db = await _connect()
    try:
        where = ["1=1"]
        args: list = []
        if status:
            where.append("status = ?")
            args.append(status)
        elif status is None:
            # 未指定状态时默认隐藏「不再推荐」的条目（与硬过滤原则一致）
            where.append("status != ?")
            args.append(STATUS_SUPPRESSED)
        if source_type:
            where.append("source_type = ?")
            args.append(source_type)

        object_ids: set[str] | None = None
        if keyword and keyword.strip():
            object_ids = await _fts_keyword_ids(db, keyword.strip(), limit=200)

        if object_ids is not None and not object_ids:
            return {"items": [], "total": 0}

        if object_ids is not None:
            placeholders = ",".join("?" for _ in object_ids)
            where.append(f"id IN ({placeholders})")
            args.extend(object_ids)

        where_sql = " AND ".join(where)
        total_cur = await db.execute(f"SELECT COUNT(*) FROM inspiration_objects WHERE {where_sql}", args)
        total = (await total_cur.fetchone())[0]

        cur = await db.execute(
            f"""
            SELECT o.id, o.title, o.source_type, o.user_note, o.status, o.feedback_weight,
                   o.ai_interpretation, o.created_at, o.updated_at, o.last_retrieved_at,
                   o.usage, o.source_work, o.benchmark_analysis,
                   (SELECT COUNT(*) FROM inspiration_feedback f
                     WHERE f.inspiration_id = o.id AND f.action = 'use') AS used_count
            FROM inspiration_objects o WHERE {where_sql}
            ORDER BY o.updated_at DESC
            LIMIT ? OFFSET ?
            """,
            [*args, limit, offset],
        )
        rows = await cur.fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["ai_interpretation"] = _parse_json(d.get("ai_interpretation"))
            d["benchmark_analysis"] = _parse_json(d.get("benchmark_analysis")) if d.get("benchmark_analysis") else None
            items.append(d)
        return {"items": items, "total": total}
    finally:
        await db.close()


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

    if ids:
        return ids
    # LIKE 兜底：FTS 无命中时（含 trigram 盲区短词、含空格多词查询），
    # 按连续 2 字窗口 OR 匹配标题/备注/证据原文
    try:
        windows = [keyword[i:i + 2] for i in range(len(keyword) - 1)]
        if not windows:
            windows = [keyword]
        likes = [f"%{w}%" for w in windows]
        title_cond = " OR ".join("title LIKE ?" for _ in likes)
        note_cond = " OR ".join("user_note LIKE ?" for _ in likes)
        ev_cond = " OR ".join("raw_text LIKE ?" for _ in likes)
        cur = await db.execute(
            f"""
            SELECT id FROM inspiration_objects
            WHERE ({title_cond}) OR ({note_cond})
               OR id IN (SELECT inspiration_id FROM inspiration_evidence WHERE {ev_cond})
            LIMIT ?
            """,
            [*likes, *likes, *likes, limit],
        )
        ids |= {row["id"] for row in await cur.fetchall()}
    except Exception as e:
        logger.warning("[灵感箱] LIKE 兜底失败: %s", e)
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
    """记录作者行为。not_relevant 强负反馈降权；suppress 永久抑制；ignore 仅记录（当前场景不用≠不喜欢）。"""
    db = await _connect()
    try:
        row = await db.execute("SELECT status, feedback_weight FROM inspiration_objects WHERE id = ?", (inspiration_id,))
        obj = await row.fetchone()
        if not obj:
            raise KeyError(f"灵感对象不存在: {inspiration_id}")

        await db.execute(
            "INSERT INTO inspiration_feedback(inspiration_id, action, context) VALUES (?, ?, ?)",
            (inspiration_id, action, json.dumps(context or {}, ensure_ascii=False)),
        )

        if action == "suppress":
            await db.execute(
                "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (STATUS_SUPPRESSED, inspiration_id),
            )
        elif action == "not_relevant":
            # 强负反馈：显著降权但保留（区别于 suppress 的永久移除）
            new_weight = max(0.05, float(obj["feedback_weight"]) - 0.5)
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
            await db.execute(
                "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (STATUS_CONVERTED, inspiration_id),
            )

        await db.commit()
        return {"id": inspiration_id, "action": action}
    finally:
        await db.close()


# ================= 检索：硬过滤 → FTS → 语义 → Rerank =================

async def _collect_candidates(query: str, source_work_id: str | None = None) -> list[dict]:
    """FTS + 语义双通道召回候选（合并打分），硬过滤在 SQL 层完成。"""
    db = await _connect()
    try:
        # 1. 硬过滤（SQL）：非 suppressed；可选按来源作品过滤
        sql = "SELECT id, title, user_note, feedback_weight FROM inspiration_objects WHERE status != ?"
        args: list = [STATUS_SUPPRESSED]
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
    candidates = await _collect_candidates(query, source_work_id)
    if not candidates:
        return {"items": [], "message": "没有找到匹配的灵感"}

    ordered = await _rerank_with_llm(query, candidates, min(limit, 6))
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
) -> dict:
    """魔改结果加入大纲（T7 溯源：原始作品 → 灵感 → 魔改 → 我的小说大纲）。"""
    data = await get_inspiration(inspiration_id)
    if not data:
        raise KeyError(f"灵感对象不存在: {inspiration_id}")

    tr_content = ""
    tr_status = ""
    if transformation_id:
        db = await _connect()
        try:
            cur = await db.execute(
                "SELECT transformed_content, status FROM inspiration_transformations WHERE id = ?",
                (transformation_id,),
            )
            tr = await cur.fetchone()
            if tr:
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
        await db.execute(
            "UPDATE inspiration_objects SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (STATUS_CONVERTED, inspiration_id),
        )
        await db.execute(
            "INSERT INTO inspiration_feedback(inspiration_id, action, context) VALUES (?, 'use', ?)",
            (inspiration_id, json.dumps({"target_work_id": target_work_id, "outline_id": outline_id}, ensure_ascii=False)),
        )
        await db.commit()
        return {"outline_id": outline_id, "inspiration_id": inspiration_id}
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
