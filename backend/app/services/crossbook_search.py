"""
书架主页 · 跨书 AI 智能检索（FINAL 冻结链路，范围：只做检索）。

    User Query
        ↓
    Query Understanding（规则式，不经过 LLM，不阻塞）
        ↓
    Query Expansion（本地同义扩展，只改变"怎么搜"，不制造"搜到了什么"）
        ↓
    ┌───────────────┬───────────────┬───────────────┬────────────────┐
    │ FTS / BM25    │ Vector Recall │ Entity Recall │ Relation/Event │
    └───────────────┴───────────────┴───────────────┴────────────────┘
        ↓
    Merge + Dedup（统一 Candidate，同一原文只保留一份）
        ↓
    Rerank（冻结权重：语义35/实体20/关系事件15/关键词10/上下文10/完整度10）
        ↓
    Context Expansion（命中段 ± 相邻段落，有界）
        ↓
    Evidence Ranking（Top20 candidates → Top12 evidence）
        ↓
    Search Results（Book → Chapter → Evidence，可定位原文）

禁止编造：所有结果必须来自真实索引数据；无结果时明确返回 NO_RESULT，
绝不让 LLM 猜答案（本链路无任何 LLM 调用）。

增量同步（无独立知识库，直接复用现有数据）：
- 章节 FTS：chapters_ai/ad/au 触发器实时同步 + 检索前 ensure_index 增量补齐
- 实体/关系/事件：查询时直读业务表（天然新鲜，无二级索引可过期）
- 向量：沿用分析管线既有索引/删除钩子（analysis_service / delete_novel_collections）
"""

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Tuple

import aiosqlite

from app.core.config import settings
from app.services.fts5_search import fts_engine

logger = logging.getLogger(__name__)

# ==================== Query 理解：类型与意图 ====================

Q_ENTITY = "ENTITY"
Q_RELATIONSHIP = "RELATIONSHIP"
Q_EVENT = "EVENT"
Q_TEXT = "TEXT"
Q_CONCEPT = "CONCEPT"
Q_MIXED = "MIXED"

Q_TYPE_LABEL = {
    Q_ENTITY: "找人物/地点/物品",
    Q_RELATIONSHIP: "找人物关系",
    Q_EVENT: "找事件剧情",
    Q_TEXT: "找具体原文",
    Q_CONCEPT: "找语义概念",
    Q_MIXED: "综合检索",
}

Q_INTENT = {
    Q_ENTITY: "cross_book_entity_search",
    Q_RELATIONSHIP: "cross_book_relation_search",
    Q_EVENT: "cross_book_event_search",
    Q_TEXT: "cross_book_text_search",
    Q_CONCEPT: "cross_book_concept_search",
    Q_MIXED: "cross_book_mixed_search",
}

# ==================== 同义扩展（防漂移：每词 ≤3，总 ≤10） ====================

PER_TOKEN_EXPANSION_CAP = 3
TOTAL_EXPANSION_CAP = 10

SYNONYMS: Dict[str, List[str]] = {
    "背叛": ["出卖", "倒戈", "叛变"],
    "出卖": ["背叛", "倒戈", "投敌"],
    "倒戈": ["背叛", "叛变", "投敌"],
    "叛变": ["背叛", "倒戈", "决裂"],
    "反叛": ["背叛", "倒戈", "叛变"],
    "反目": ["决裂", "敌对", "翻脸"],
    "决裂": ["反目", "翻脸", "敌对"],
    "敌对": ["敌视", "仇视", "为敌"],
    "师徒": ["师父", "徒弟", "师门"],
    "师父": ["师尊", "师门"],
    "徒弟": ["弟子", "徒儿"],
    "杀": ["击杀", "杀死", "斩杀"],
    "击杀": ["杀死", "斩杀", "灭口"],
    "死": ["死亡", "陨落", "身亡"],
    "死亡": ["陨落", "身亡", "丧命"],
    "爱": ["相爱", "倾心", "爱慕"],
    "喜欢": ["倾心", "爱慕", "钟情"],
    "获得": ["得到", "获取", "夺得"],
    "得到": ["获得", "获取"],
    "进入": ["踏入", "闯入", "来到"],
    "离开": ["离去", "出走", "逃离"],
    "加入": ["投靠", "投奔", "入伙"],
    "投靠": ["投奔", "加入"],
    "冲突": ["争斗", "交锋", "大战"],
    "大战": ["决战", "交锋", "围攻"],
    "秘密": ["隐秘", "机密"],
    "宝物": ["法宝", "神器", "至宝"],
    "修炼": ["修行", "闭关", "打坐"],
    "突破": ["晋级", "进阶", "破境"],
    "朋友": ["好友", "挚友"],
    "仇人": ["仇敌", "死敌", "宿敌"],
    "追杀": ["追击", "围杀", "猎杀"],
    "逃跑": ["逃离", "逃窜", "出逃"],
    "结婚": ["成亲", "完婚", "大婚"],
}

RELATION_KWS = [
    "师徒", "背叛", "敌对", "反目", "决裂", "相爱", "联手", "结盟",
    "主仆", "父子", "母子", "兄弟", "姐妹", "夫妻", "道侣", "仇人",
    "朋友", "追随", "效忠", "出卖", "倒戈", "投靠", "结拜", "收徒",
    "弑师", "杀徒", "谁杀了谁",
]
EVENT_KWS = [
    "决裂", "大战", "进入", "获得", "死亡", "背叛", "击杀", "突破",
    "觉醒", "穿越", "重生", "逃离", "追杀", "围攻", "比试", "拍卖",
    "探险", "寻宝", "闭关", "出关", "灭门", "屠城", "登基", "渡劫",
    "第一次",
]
POSITION_KWS = ["开头", "开篇", "前期", "早期", "前半",
                "结尾", "结局", "后期", "晚期", "后半", "最新", "最近"]
CHAPTER_REF_RE = re.compile(r"第\s*(\d+)\s*章")

_SPLIT_RE = re.compile(r"[\s\n\r\t，。！？、；：\"'（）《》·—…?!,.]+")

# tier 越小证据越直接（仅用于匹配标签排序与强证据判定）
TIER_EXACT = 0
TIER_ENTITY = 1
TIER_RELATION = 2
TIER_EVENT = 2
TIER_SEMANTIC = 3
TIER_LEXICAL = 4

SOURCE_LABEL = {
    "exact": "精确命中",
    "entity": "实体",
    "relation": "人物关系",
    "event": "事件",
    "semantic": "语义",
    "lexical": "全文",
}

# Rerank 冻结权重：语义35 / 实体20 / 关系事件15 / 关键词10 / 上下文10 / 完整度10
W_SEMANTIC = 0.35
W_ENTITY = 0.20
W_RELATION = 0.15
W_KEYWORD = 0.10
W_CONTEXT = 0.10
W_COMPLETENESS = 0.10

TOP_CANDIDATES = 20
TOP_EVIDENCE = 12

# 分路超时（秒）：超时只丢弃该路候选，安全返回已有结果，永不卡死
TIMEOUT_LEXICAL = 10.0
TIMEOUT_ENTITY = 6.0
TIMEOUT_RELATION = 6.0
TIMEOUT_SEMANTIC = 8.0

STATUS_RESULT = "RESULT"
STATUS_LOW_CONFIDENCE = "LOW_CONFIDENCE"
STATUS_NO_RESULT = "NO_RESULT"


# ==================== DB 辅助 ====================

async def _get_db() -> aiosqlite.Connection:
    db = await aiosqlite.connect(
        str(settings.data_path / "app.db"), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA busy_timeout=30000;")
    return db


async def _novel_titles(novel_ids: List[str]) -> Dict[str, str]:
    if not novel_ids:
        return {}
    db = await _get_db()
    try:
        qmarks = ",".join("?" for _ in novel_ids)
        async with db.execute(
            f"SELECT id, title FROM novels WHERE id IN ({qmarks})", novel_ids
        ) as cur:
            rows = await cur.fetchall()
        return {str(r["id"]): r["title"] or str(r["id"]) for r in rows}
    except Exception as e:
        logger.warning("[跨书检索] 读取作品标题失败: %s", e)
        return {}
    finally:
        await db.close()


async def _load_entities(novel_ids: List[str]) -> List[Dict[str, Any]]:
    """加载选中作品的实体（人物/地点设定/物品），供 QU 消歧与 Entity 召回。"""
    if not novel_ids:
        return []
    db = await _get_db()
    entities: List[Dict[str, Any]] = []
    try:
        qmarks = ",".join("?" for _ in novel_ids)
        async with db.execute(
            f"""SELECT id, novel_id, name, alias, substr(description,1,200) AS description
                FROM characters WHERE novel_id IN ({qmarks})
                AND (deleted_at IS NULL)""",
            novel_ids,
        ) as cur:
            for r in await cur.fetchall():
                entities.append({
                    "entity_id": r["id"], "novel_id": str(r["novel_id"]),
                    "name": r["name"] or "", "alias": r["alias"] or "",
                    "description": r["description"] or "", "entity_type": "character",
                })
        async with db.execute(
            f"""SELECT id, novel_id, name, category, substr(description,1,200) AS description
                FROM world_settings WHERE novel_id IN ({qmarks})
                AND (deleted_at IS NULL)""",
            novel_ids,
        ) as cur:
            for r in await cur.fetchall():
                entities.append({
                    "entity_id": r["id"], "novel_id": str(r["novel_id"]),
                    "name": r["name"] or "", "alias": "",
                    "description": r["description"] or "", "entity_type": "location",
                })
        async with db.execute(
            f"""SELECT id, novel_id, name, category, effect
                FROM items WHERE novel_id IN ({qmarks})""",
            novel_ids,
        ) as cur:
            for r in await cur.fetchall():
                entities.append({
                    "entity_id": r["id"], "novel_id": str(r["novel_id"]),
                    "name": r["name"] or "", "alias": "",
                    "description": r["effect"] or "", "entity_type": "item",
                })
    except Exception as e:
        logger.warning("[跨书检索] 加载实体失败: %s", e)
    finally:
        await db.close()
    return [e for e in entities if e["name"]]


# ==================== Query Understanding ====================

def analyze_query(query: str, entities: List[Dict[str, Any]]) -> Dict[str, Any]:
    """规则式查询理解（不经过 LLM，永不阻塞检索）。

    返回 intent / entities / keywords / semantic_terms / relations /
    events / time_constraints / book_scope / original_query / expanded_terms。
    同名人物天然按 (novel_id, entity_id) 隔离。
    """
    q = (query or "").strip()
    original_query = q
    tokens = [t for t in _SPLIT_RE.split(q) if t]
    keywords = [t for t in tokens if len(t) >= 2][:12]

    # 实体抽取：按名字最长匹配（同一名字多书出现 → 保留多条，按书隔离）
    matched: List[Dict[str, Any]] = []
    seen = set()
    for ent in sorted(entities, key=lambda e: -len(e["name"])):
        name = ent["name"]
        if len(name) < 2:
            continue
        key = (ent["novel_id"], name)
        if key in seen:
            continue
        if name in q:
            seen.add(key)
            matched.append(ent)
        elif ent["alias"] and len(ent["alias"]) >= 2 and ent["alias"] in q:
            seen.add(key)
            matched.append(ent)

    relations = [k for k in RELATION_KWS if k in q]
    events = [k for k in EVENT_KWS if k in q]

    # 时间约束：明确章节引用 + 位置词（只做排序加成，不做硬过滤）
    chapter_refs = [int(n) for n in CHAPTER_REF_RE.findall(q)][:5]
    positions = [w for w in POSITION_KWS if w in q][:3]
    time_constraints: Dict[str, Any] = {}
    if chapter_refs:
        time_constraints["chapter_refs"] = chapter_refs
    if positions:
        time_constraints["positions"] = positions

    # 同义扩展（防漂移：每词 ≤3，总 ≤10；只辅助召回，不覆盖原始语义）
    expansions: List[str] = []
    for tok in tokens:
        for syn in SYNONYMS.get(tok, [])[:PER_TOKEN_EXPANSION_CAP]:
            if syn not in q and syn not in expansions and len(expansions) < TOTAL_EXPANSION_CAP:
                expansions.append(syn)
    for rel in relations:
        for syn in SYNONYMS.get(rel, [])[:PER_TOKEN_EXPANSION_CAP]:
            if syn not in q and syn not in expansions and len(expansions) < TOTAL_EXPANSION_CAP:
                expansions.append(syn)
    semantic_terms = list(expansions)

    person_hits = [e for e in matched if e["entity_type"] == "character"]
    quoted = (q.startswith('"') and q.endswith('"') and len(q) >= 4) or \
             (q.startswith("“") and q.endswith("”") and len(q) >= 4)
    if quoted or (len(q) >= 10 and not matched and not relations and not events):
        qtype = Q_TEXT
    elif len(person_hits) >= 2 and relations:
        qtype = Q_RELATIONSHIP
    elif relations and matched:
        qtype = Q_RELATIONSHIP
    elif relations and not matched:
        qtype = Q_RELATIONSHIP if any(len(r) >= 2 for r in relations) else Q_MIXED
    elif events:
        qtype = Q_EVENT
    elif matched:
        qtype = Q_ENTITY
    elif expansions or len(tokens) <= 2:
        qtype = Q_CONCEPT
    else:
        qtype = Q_MIXED

    return {
        "type": qtype,
        "type_label": Q_TYPE_LABEL[qtype],
        "intent": Q_INTENT[qtype],
        "original_query": original_query,
        "expanded_terms": expansions,
        "entities": [
            {"name": e["name"], "novel_id": e["novel_id"],
             "entity_type": e["entity_type"], "entity_id": e["entity_id"]}
            for e in matched[:12]
        ],
        "keywords": keywords,
        "semantic_terms": semantic_terms,
        "relations": relations[:8],
        "events": events[:8],
        "time_constraints": time_constraints,
        "tokens": tokens[:12],
        "book_scope": "ALL",
    }


# ==================== 四路召回 ====================

async def _novel_term_search(
    nid: str, jobs: List[Tuple[str, int, Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """同一作品的多词条搜索复用一个连接（减少建连开销，结果与逐个搜索一致）。

    jobs: [(term, limit, flags)]，flags 如 {"entity": True} / {"rel": True}。
    """
    if not jobs:
        return []
    db = await fts_engine._get_db()
    out: List[Dict[str, Any]] = []
    try:
        for term, lim, flags in jobs:
            try:
                r = await fts_engine.search(
                    query=term, novel_id=nid, limit=lim, offset=0, db=db)
            except Exception as e:
                logger.warning("[跨书检索] 批量搜索失败 %s/%s: %s", nid, term, e)
                continue
            for it in r.get("results", []):
                it = dict(it)
                it["_term"] = term
                it["_novel_id"] = nid
                if flags.get("entity"):
                    it["_entity_hit"] = True
                if flags.get("rel"):
                    it["_rel_hit"] = True
                out.append(it)
    finally:
        try:
            await db.close()
        except Exception as exc:
            logger.debug("[crossbook_search] Suppressed: %s", exc)
    return out


async def _recall_lexical(
    novel_ids: List[str], qu: Dict[str, Any], query: str,
) -> List[Dict[str, Any]]:
    """Lexical Recall：原始整句（权重最高）+ 切词 + 扩展词，逐书 FTS。"""
    terms: List[str] = []
    q = query.strip().strip('"“”')
    if q:
        terms.append(q)
    for tok in qu["tokens"]:
        if len(tok) >= 2 and tok not in terms:
            terms.append(tok)
    for ent in qu["entities"]:
        if ent["name"] not in terms:
            terms.append(ent["name"])
    for exp in qu["expanded_terms"]:
        if exp not in terms:
            terms.append(exp)
    terms = terms[:8]
    if not terms:
        return []

    jobs = [(terms[0], 20, {})] + [(t, 8, {}) for t in terms[1:]]
    nested = await asyncio.gather(
        *[_novel_term_search(nid, jobs) for nid in novel_ids])
    return [it for sub in nested for it in sub]


async def _recall_entities(
    novel_ids: List[str], qu: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Entity Recall：实体名在正文中出现过的章节（回到正文找证据）。"""
    names = [e["name"] for e in qu["entities"]]
    if not names:
        return []
    jobs = [(name, 6, {"entity": True}) for name in names[:8]]
    nested = await asyncio.gather(
        *[_novel_term_search(nid, jobs) for nid in novel_ids])
    return [it for sub in nested for it in sub]


async def _recall_relations(
    novel_ids: List[str], qu: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Relationship/Event Recall：关系表 + 伏笔表，再回正文找证据。"""
    kws = list(dict.fromkeys(qu["relations"] + qu["events"] + qu["expanded_terms"]))[:8]
    entity_names = [e["name"] for e in qu["entities"]][:8]
    if not kws and not entity_names:
        return []
    db = await _get_db()
    hits: List[Dict[str, Any]] = []
    try:
        qmarks = ",".join("?" for _ in novel_ids)
        for kw in kws:
            pat = f"%{kw}%"
            try:
                async with db.execute(
                    f"""SELECT id, novel_id, source_character_id, target_character_id,
                               relation_type, substr(description,1,200) AS description
                        FROM character_relationships
                        WHERE novel_id IN ({qmarks})
                        AND (relation_type LIKE ? OR description LIKE ?)
                        LIMIT 20""",
                    [*novel_ids, pat, pat],
                ) as cur:
                    for r in await cur.fetchall():
                        hits.append({
                            "kind": "relation", "novel_id": str(r["novel_id"]),
                            "relation_type": r["relation_type"] or "",
                            "description": r["description"] or "",
                            "src": r["source_character_id"], "dst": r["target_character_id"],
                            "kw": kw,
                        })
            except Exception as e:
                logger.warning("[跨书检索] 关系召回失败 %s: %s", kw, e)
            try:
                async with db.execute(
                    f"""SELECT id, novel_id, title, substr(description,1,200) AS description,
                               plant_chapter, resolve_chapter
                        FROM foreshadowings
                        WHERE novel_id IN ({qmarks}) AND (deleted_at IS NULL)
                        AND (title LIKE ? OR description LIKE ?)
                        LIMIT 20""",
                    [*novel_ids, pat, pat],
                ) as cur:
                    for r in await cur.fetchall():
                        hits.append({
                            "kind": "event", "novel_id": str(r["novel_id"]),
                            "title": r["title"] or "", "description": r["description"] or "",
                            "plant_chapter": r["plant_chapter"] or "",
                            "resolve_chapter": r["resolve_chapter"] or "",
                            "kw": kw,
                        })
            except Exception as e:
                logger.warning("[跨书检索] 事件召回失败 %s: %s", kw, e)
    finally:
        await db.close()

    back_terms = list(dict.fromkeys(kws + entity_names))[:8]
    jobs = [(t, 6, {"rel": True}) for t in back_terms]
    nested = await asyncio.gather(
        *[_novel_term_search(nid, jobs) for nid in novel_ids])
    chapters = [it for sub in nested for it in sub]
    return [{"chapters": chapters, "rel_events": hits}]


# 有向量数据的作品集合缓存（TTL），避免每次加载 embedding 模型做无用功
_SEM_CACHE: Dict[str, tuple] = {}
_SEM_TTL = 120.0


def _semantic_available(novel_ids: List[str]) -> List[str]:
    """快检：只返回 Chroma 里真正有数据的作品。

    不传 embedding_function、不建集合（get_collection 不存在即抛异常跳过），
    因此空数据时只有几次本地 sqlite 读，毫秒级。
    """
    try:
        from app.reader_v2.services import embedding_service as es
        client = es._get_client()
    except Exception as e:
        logger.debug("[跨书检索] 无向量服务，跳过语义召回: %s", e)
        return []
    now = time.monotonic()
    avail: List[str] = []
    for nid in novel_ids:
        hit = _SEM_CACHE.get(nid)
        if hit is not None and now - hit[1] < _SEM_TTL:
            if hit[0]:
                avail.append(nid)
            continue
        has_data = False
        try:
            for suffix in ("_chapters", "_entities"):
                try:
                    col = client.get_collection(f"bridge-{nid}{suffix}")
                except Exception:
                    continue
                try:
                    if col.count() > 0:
                        has_data = True
                        break
                except Exception:
                    continue
        except Exception as e:
            logger.debug("[跨书检索] 语义快检失败 %s: %s", nid, e)
        _SEM_CACHE[nid] = (has_data, now)
        if has_data:
            avail.append(nid)
    return avail


async def _recall_semantic(
    novel_ids: List[str], query: str,
) -> List[Dict[str, Any]]:
    """Semantic Recall：Chroma（有数据才参与，无数据/超时静默跳过）。

    注意：chromadb 相关 import 必须在工作线程内执行，禁止阻塞事件循环。
    Vector 只负责候选召回，不独立决定最终结果。
    """
    loop = asyncio.get_running_loop()
    try:
        avail = await asyncio.wait_for(
            loop.run_in_executor(None, _semantic_available, novel_ids),
            timeout=5)
    except Exception as e:
        logger.debug("[跨书检索] 语义快检超时跳过: %s", e)
        return []
    if not avail:
        return []

    async def _one(nid: str):
        try:
            def _q():
                from app.reader_v2.services import embedding_service as es
                out = []
                for m in es.search_chapters(f"bridge-{nid}", query, n_results=5):
                    m = dict(m)
                    m["_novel_id"] = nid
                    out.append(m)
                return out

            return await asyncio.wait_for(
                loop.run_in_executor(None, _q), timeout=10)
        except Exception as e:
            logger.debug("[跨书检索] 语义召回跳过 %s: %s", nid, e)
            return []

    nested = await asyncio.gather(*[_one(nid) for nid in avail])
    return [m for sub in nested for m in sub]


def warmup_semantic() -> None:
    """预热向量栈（import chromadb + client + embedding_fn），供启动后台线程调用。

    首次加载约 10s，预热后检索请求不再支付冷启动成本。失败只记录日志。
    """
    try:
        from app.reader_v2.services import embedding_service as es
        es._get_client()
        es._get_embed_fn()
        logger.info("[跨书检索] 语义栈预热完成")
    except Exception as e:
        logger.warning("[跨书检索] 语义栈预热失败（语义召回将按需加载）: %s", e)


# ==================== 证据构建 ====================

async def _chapter_index(novel_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """每部作品的有序章节表（id/title/chapter_number），供证据定位与上下文扩展。"""
    db = await _get_db()
    index: Dict[str, List[Dict[str, Any]]] = {}
    try:
        for nid in novel_ids:
            try:
                async with db.execute(
                    """SELECT id, title, chapter_number FROM chapters
                       WHERE novel_id = ? ORDER BY chapter_number ASC""",
                    (nid,),
                ) as cur:
                    index[nid] = [
                        {"id": r["id"], "title": r["title"] or "",
                         "chapter_number": r["chapter_number"]}
                        for r in await cur.fetchall()
                    ]
            except Exception as e:
                logger.warning("[跨书检索] 章节表读取失败 %s: %s", nid, e)
                index[nid] = []
    finally:
        await db.close()
    return index


async def _chapter_contents(pairs: List[tuple]) -> Dict[tuple, str]:
    """批量取章节正文。pairs: [(novel_id, chapter_id)]。"""
    if not pairs:
        return {}
    db = await _get_db()
    contents: Dict[tuple, str] = {}
    try:
        by_novel: Dict[str, List[str]] = {}
        for nid, cid in pairs:
            by_novel.setdefault(nid, []).append(cid)
        for nid, cids in by_novel.items():
            qmarks = ",".join("?" for _ in cids)
            try:
                async with db.execute(
                    f"SELECT id, content FROM chapters WHERE novel_id = ? AND id IN ({qmarks})",
                    [nid, *cids],
                ) as cur:
                    for r in await cur.fetchall():
                        contents[(nid, r["id"])] = r["content"] or ""
            except Exception as e:
                logger.warning("[跨书检索] 正文读取失败 %s: %s", nid, e)
    finally:
        await db.close()
    return contents


def _paragraphs(content: str) -> List[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", content or "") if p.strip()]
    if len(paras) <= 1:
        paras = [p.strip() for p in (content or "").split("\n") if p.strip()]
    return paras or [""]


def _build_evidence(
    content: str, terms: List[str],
) -> Dict[str, Any]:
    """在正文中定位首个命中词 → 片段 = 命中段 ± 相邻段（有界，不扩张到整章）。

    返回 {snippet, paragraph_index, hit_term, hit_offset}。
    """
    lower = content.lower()
    hit_term = ""
    idx = -1
    for t in terms:
        if not t:
            continue
        i = lower.find(t.lower())
        if i >= 0 and (idx < 0 or i < idx):
            idx, hit_term = i, t
    if idx < 0:
        snippet = content[:180]
        return {"snippet": snippet, "paragraph_index": 0,
                "hit_term": "", "hit_offset": 0}

    # 段落级上下文扩展：命中段 + 前后各一段
    paras = _paragraphs(content)
    acc = 0
    p_idx = 0
    for i, p in enumerate(paras):
        acc += len(p) + 2
        if idx < acc:
            p_idx = i
            break
    lo = max(0, p_idx - 1)
    hi = min(len(paras), p_idx + 2)
    window = "\n".join(paras[lo:hi])
    if len(window) > 420:
        # 窗口过大时回退到命中点 ±150 字
        start = max(0, idx - 150)
        end = min(len(content), idx + len(hit_term) + 150)
        snippet = content[start:end]
        if start > 0:
            snippet = "…" + snippet
        if end < len(content):
            snippet = snippet + "…"
    else:
        snippet = window
        if lo > 0:
            snippet = "…" + snippet
        if hi < len(paras):
            snippet = snippet + "…"
    return {"snippet": snippet, "paragraph_index": p_idx,
            "hit_term": hit_term, "hit_offset": idx}


# ==================== Rerank（冻结权重） ====================

def _time_match_bonus(qu: Dict[str, Any], chapter_number: Any,
                      total_chapters: int) -> float:
    """时间约束加成：明确章节引用命中 / 位置词与章节位置吻合。"""
    tc = qu.get("time_constraints") or {}
    bonus = 0.0
    try:
        ch_num = int(chapter_number or 0)
    except (TypeError, ValueError):
        return 0.0
    if ch_num in (tc.get("chapter_refs") or []):
        bonus += 0.5
    positions = tc.get("positions") or []
    if positions and total_chapters > 0 and ch_num > 0:
        ratio = ch_num / total_chapters
        early = any(w in ("开头", "开篇", "前期", "早期", "前半") for w in positions)
        late = any(w in ("结尾", "结局", "后期", "晚期", "后半", "最新", "最近") for w in positions)
        if (early and ratio <= 0.34) or (late and ratio >= 0.67):
            bonus += 0.3
    return min(0.5, bonus)


def weighted_score(cand: Dict[str, Any], qu: Dict[str, Any],
                   title: str, total_chapters: int) -> Tuple[float, int]:
    """冻结加权 Rerank：语义35 / 实体20 / 关系事件15 / 关键词10 / 上下文10 / 完整度10。

    返回 (rank_score, tier)。分数只用于排序，不向用户伪装成事实置信度。
    """
    sources = cand["sources"]
    terms = cand["terms"]
    q = qu["original_query"]

    sem = sources.get("semantic", 0.0)  # 已是 0.5+0.3*sim 或 0
    sem_norm = min(1.0, sem) if "semantic" in sources else (
        0.4 if any(t in qu["expanded_terms"] for t in terms) else 0.2)
    ent = 1.0 if "entity" in sources else 0.0
    rel = 1.0 if ("relation" in sources or "event" in sources) else 0.0
    if "exact" in sources:
        kw = 1.0
    elif any(t and (q in t or t in q) for t in terms if t):
        kw = 0.8
    elif len(terms) >= 2:
        kw = 0.6
    else:
        kw = 0.3
    if any(t and t in (title or "") for t in terms if t):
        ctx = 1.0
    else:
        ctx = 0.4 + _time_match_bonus(
            qu, cand["hit"].get("chapter_number"), total_chapters)
        ctx = min(1.0, ctx)
    comp = min(1.0, len([s for s in sources if s in
                         ("exact", "lexical", "semantic", "entity",
                          "relation", "event")]) / 4.0)

    rank = (W_SEMANTIC * sem_norm + W_ENTITY * ent + W_RELATION * rel
            + W_KEYWORD * kw + W_CONTEXT * ctx + W_COMPLETENESS * comp)
    tier = min(
        {"exact": TIER_EXACT, "entity": TIER_ENTITY,
         "relation": TIER_RELATION, "event": TIER_EVENT,
         "semantic": TIER_SEMANTIC, "lexical": TIER_LEXICAL}[s]
        for s in sources)
    return round(rank, 4), tier


# ==================== 主流程 ====================

async def _with_timeout(coro, seconds: float, name: str):
    """分路超时保护：超时只丢弃该路候选，安全返回已有结果。"""
    try:
        return await asyncio.wait_for(coro, timeout=seconds)
    except asyncio.TimeoutError:
        logger.warning("[跨书检索] %s召回超时（已丢弃该路）", name)
    except Exception as e:
        logger.warning("[跨书检索] %s召回失败（已丢弃该路）: %s", name, e)
    return [] if name != "关系事件" else [{"chapters": [], "rel_events": []}]


async def cross_book_search(
    query: str, novel_ids: List[str], limit: int = 20,
    scope_all: bool = True,
) -> Dict[str, Any]:
    q = (query or "").strip()
    novel_ids = [str(n) for n in (novel_ids or [])]
    evidence_limit = max(1, min(limit, TOP_EVIDENCE))

    for nid in novel_ids:
        try:
            await fts_engine.ensure_index(nid)
        except Exception as e:
            logger.warning("[跨书检索] 索引保鲜失败 %s: %s", nid, e)

    entities = await _load_entities(novel_ids)
    qu = analyze_query(q, entities)
    qu["book_scope"] = "ALL" if scope_all else novel_ids

    # 四路并行召回（各带独立超时，任一路超时/失败都不卡死整体）
    lex_hits, ent_hits, rel_pack, sem_hits = await asyncio.gather(
        _with_timeout(_recall_lexical(novel_ids, qu, q), TIMEOUT_LEXICAL, "全文"),
        _with_timeout(_recall_entities(novel_ids, qu), TIMEOUT_ENTITY, "实体"),
        _with_timeout(_recall_relations(novel_ids, qu), TIMEOUT_RELATION, "关系事件"),
        _with_timeout(_recall_semantic(novel_ids, q), TIMEOUT_SEMANTIC, "语义"),
    )
    rel_chapters = rel_pack[0]["chapters"] if rel_pack else []
    rel_events = rel_pack[0]["rel_events"] if rel_pack else []
    titles = await _novel_titles(novel_ids)

    # ---- Candidate Merge：统一候选，按 (novel_id, chapter_id) 去重 ----
    # Candidate = {book_id, chapter_id, chunk_id, source_type, matched_terms,
    #              entity_ids, bm25/vector/entity/relation scores}
    cands: Dict[tuple, Dict[str, Any]] = {}

    def _put(hit: Dict[str, Any], source: str, base: float):
        key = (str(hit.get("_novel_id") or hit.get("novel_id")),
               str(hit.get("id")))
        c = cands.get(key)
        if c is None:
            c = {"hit": hit, "sources": {}, "terms": set(),
                 "entity": False, "rel": False,
                 "bm25_score": 0.0, "vector_score": 0.0,
                 "entity_score": 0.0, "relation_score": 0.0,
                 "entity_ids": set()}
            cands[key] = c
        c["sources"][source] = max(c["sources"].get(source, 0.0), base)
        if hit.get("_term"):
            c["terms"].add(hit["_term"])
        if hit.get("_entity_hit"):
            c["entity"] = True
        if hit.get("_rel_hit"):
            c["rel"] = True

    for h in lex_hits:
        term = h.get("_term", "")
        exact = bool(term) and term == q.strip().strip('"“”')
        _put(h, "exact" if exact else "lexical", 0.95 if exact else 0.6)
    for h in ent_hits:
        _put(h, "entity", 0.9)
    for h in rel_chapters:
        _put(h, "relation", 0.85)

    sem_mapped = 0
    if sem_hits:
        ch_index = await _chapter_index(novel_ids)
        num_map = {nid: {c["chapter_number"]: c for c in lst}
                   for nid, lst in ch_index.items()}
        for m in sem_hits:
            nid = str(m.get("_novel_id"))
            chap = (num_map.get(nid) or {}).get(m.get("chapter_num"))
            if not chap:
                continue
            dist = m.get("distance", 1.0) or 0.0
            sim = max(0.0, 1.0 - float(dist))
            _put({"id": chap["id"], "novel_id": nid,
                  "title": chap.get("title", ""),
                  "chapter_number": chap.get("chapter_number", 0),
                  "word_count": 0, "status": "",
                  "_term": q, "_novel_id": nid},
                 "semantic", 0.5 + 0.3 * sim)
            sem_mapped += 1

    # 实体 id 回填（同名按书隔离展示）
    ent_by_novel_name: Dict[tuple, list] = {}
    for e in entities:
        ent_by_novel_name.setdefault((e["novel_id"], e["name"]), []).append(e["entity_id"])
    for c in cands.values():
        for t in c["terms"]:
            for eid in ent_by_novel_name.get(
                    (str(c["hit"].get("_novel_id") or c["hit"].get("novel_id")), t), []):
                c["entity_ids"].add(eid)

    routes = {
        "lexical": sum(1 for c in cands.values()
                       if "lexical" in c["sources"] or "exact" in c["sources"]),
        "semantic": sem_mapped,
        "entity": sum(1 for c in cands.values() if c["entity"]),
        "relation": sum(1 for c in cands.values() if c["rel"]) + len(rel_events),
    }

    if not cands:
        return {
            "query": q, "total": 0, "novels_searched": len(novel_ids),
            "status": STATUS_NO_RESULT, "qu": qu, "routes": routes,
            "low_confidence": False, "results": [], "groups": [],
            "titles": titles,
        }

    # ---- 证据构建：Top20 候选取正文 ----
    ch_index = await _chapter_index(novel_ids)
    totals = {nid: len(lst) for nid, lst in ch_index.items()}

    # 初排（无正文）：tier + source 分，保证取 Top20 候选时不丢强证据
    prelim = []
    for key, c in cands.items():
        tier = min(
            {"exact": TIER_EXACT, "entity": TIER_ENTITY,
             "relation": TIER_RELATION, "event": TIER_EVENT,
             "semantic": TIER_SEMANTIC, "lexical": TIER_LEXICAL}[s]
            for s in c["sources"])
        prelim.append((tier, -max(c["sources"].values()), key))
    prelim.sort()
    top_keys = [k for _, _, k in prelim[:TOP_CANDIDATES]]

    contents = await _chapter_contents(top_keys)
    entity_names = [e["name"] for e in qu["entities"]]

    results: List[Dict[str, Any]] = []
    seen_snippets = set()
    for nid, cid in top_keys:
        c = cands[(nid, cid)]
        h = c["hit"]
        content = contents.get((nid, cid), "")
        terms = [q.strip().strip('"“”')] + sorted(
            c["terms"], key=len, reverse=True)[:6]
        terms = [t for t in terms if t]
        ev = _build_evidence(content, terms) if content \
            else {"snippet": h.get("snippet", "") or "", "paragraph_index": 0,
                  "hit_term": "", "hit_offset": 0}
        norm = re.sub(r"\s+", "", ev["snippet"])[:120]
        if norm and norm in seen_snippets:
            continue
        if norm:
            seen_snippets.add(norm)

        title_text = str(h.get("title") or "")
        rank, tier = weighted_score(c, qu, title_text, totals.get(nid, 0))
        if c["entity"] and tier > TIER_ENTITY:
            c["sources"].setdefault("entity", 0.9)
            rank, tier = weighted_score(c, qu, title_text, totals.get(nid, 0))
        if c["rel"] and tier > TIER_RELATION:
            c["sources"].setdefault("relation", 0.85)
            rank, tier = weighted_score(c, qu, title_text, totals.get(nid, 0))

        # chunk_id = 章节 + 命中段落（Book → Chapter → Evidence 定位）
        chunk_id = f"{cid}#p{ev['paragraph_index']}"

        lst = ch_index.get(nid, [])
        pos = next((i for i, ch in enumerate(lst)
                    if str(ch["id"]) == str(cid)), -1)
        prev_ch = lst[pos - 1] if pos > 0 else None
        next_ch = lst[pos + 1] if 0 <= pos < len(lst) - 1 else None

        match_labels = [SOURCE_LABEL[s] for s in
                        ["exact", "entity", "relation", "event",
                         "semantic", "lexical"] if s in c["sources"]]
        # bm25/vector/entity/relation 原始分（排序依据，不展示为置信度）
        bm25 = abs(h.get("score", 0)) if isinstance(h.get("score"), (int, float)) else 0.0
        results.append({
            "id": h.get("id"), "novel_id": nid,
            "novel_title": titles.get(nid, nid),
            "title": title_text,
            "chapter_number": h.get("chapter_number", 0) or 0,
            "word_count": h.get("word_count", 0) or 0,
            "status": h.get("status", "") or "",
            "chunk_id": chunk_id,
            "document_id": h.get("id"),
            "snippet": ev["snippet"], "score": rank, "tier": tier,
            "bm25_score": round(bm25, 3),
            "vector_score": round(c["sources"].get("semantic", 0.0), 3),
            "entity_score": round(c["sources"].get("entity", 0.0), 3),
            "relation_score": round(c["sources"].get("relation", 0.0), 3),
            "matched_terms": sorted(c["terms"])[:8],
            "entity_ids": sorted(c["entity_ids"])[:8],
            "source_types": sorted(c["sources"].keys()),
            "match_labels": match_labels,
            "paragraph_index": ev["paragraph_index"],
            "hit_term": ev["hit_term"],
            "prev_chapter": prev_ch, "next_chapter": next_ch,
            "fallback": bool(h.get("fallback", False)),
        })

    # ---- Evidence Ranking：tier 优先（精确>实体>关系事件>语义>全文），
    # 同 tier 内按冻结加权分排序；分数只用于排序，不伪装成事实置信度 ----
    results.sort(key=lambda r: (r["tier"], -r["score"],
                                r["novel_id"], r["chapter_number"]))
    results = results[:evidence_limit]
    for r in results:
        r.pop("tier", None)

    # ---- 跨书结果组织：Book → Chapter → Evidence ----
    groups: Dict[str, Dict[str, Any]] = {}
    for r in results:
        g = groups.get(r["novel_id"])
        if g is None:
            g = {"novel_id": r["novel_id"], "novel_title": r["novel_title"],
                 "count": 0, "top_score": 0.0, "results": []}
            groups[r["novel_id"]] = g
        g["results"].append(r)
        g["count"] += 1
        g["top_score"] = max(g["top_score"], r["score"])
    group_list = sorted(groups.values(), key=lambda g: -g["top_score"])
    for g in group_list:
        g.pop("top_score", None)

    strong = any("exact" in c["sources"] or "entity" in c["sources"]
                 or "relation" in c["sources"] for c in cands.values())
    status = STATUS_RESULT if strong else STATUS_LOW_CONFIDENCE
    return {
        "query": q, "total": len(results), "novels_searched": len(novel_ids),
        "status": status, "qu": qu, "routes": routes,
        "low_confidence": status == STATUS_LOW_CONFIDENCE,
        "results": results, "groups": group_list, "titles": titles,
    }
