"""熔书库（Melt Library）—— 独立域 API（2026-10-22 用户要求：与梗库同级、彻底隔离）

设计边界（用户口径）：
- 独立前缀 /api/melt，**禁止**并入 creative/incubate/inspiration 等同质域；
- 独立数据库 data/melt.db（不进 app.db / incubation.db），拆书任务与熔卡只在库内流转；
- 与「作品拆书（deconstruct_results）/ 项目素材卡（source_cards）/ 灵感箱」互不读写，
  避免使用熔书时内容与其他功能交叉混乱。

功能：
- 熔书任务：建任务（贴文本/上传 txt 由前端转文本）→ 后台分段拆书 → 逐段产出结构化熔卡；
- 熔卡：7 类型（writing_rule/character/plot/opening/setting/prop/scene）+ 稀有度
  （legendary/epic/fine/common）+ tags + 动态引用描述 + 收藏；
- appendTo 迭代：剧情/开篇卡命中同任务已有卡标题时**并入原卡**，不建碎片卡；
- 熔合：多张选中卡 + 融合提示词 → 一张同类新卡。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel, Field

from app.core.llm_helper import call_llm
from app.core.paths import DATA_DIR
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/melt", tags=["熔书库"])

MELT_DB_PATH = DATA_DIR / "melt.db"

CARD_TYPES = ["writing_rule", "character", "plot", "opening", "setting", "prop", "scene"]
CARD_TYPE_LABELS = {
    "writing_rule": "写作规则",
    "character": "人物",
    "plot": "剧情",
    "opening": "开篇",
    "setting": "设定",
    "prop": "道具",
    "scene": "场景",
}
RARITIES = ["legendary", "epic", "fine", "common"]
RARITY_LABELS = {"legendary": "传说", "epic": "稀有", "fine": "精良", "common": "普通"}

CHUNK_SIZE = 5000

# 熔书任务模型链：按顺序尝试所有已配置的 chat 模型；单模型超时/空返回就换下一个。
# 不用默认 fallback 链（它可能落到本机 ollama 的 qwen2.5:7b 并卡满 180s）。
MELT_MODEL_CHAIN = [
    ("agnes-2.5-flash", "agnes"),
    ("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia"),
    ("nemotron-3-nano:30b", "custom"),
    ("nemotron-3-super", "custom"),
    ("qwen2.5:7b", "ollama"),
]
MAX_CHUNKS = 60  # 成本护栏：一次任务最多拆 60 段（约 30 万字），超出截断并如实告知


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn() -> sqlite3.Connection:
    """熔书库独立连接（WAL）。每次操作短连接，避免后台线程与请求线程互相持锁。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(MELT_DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _init_db() -> None:
    with _conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS melt_tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_name TEXT,
                source_chars INTEGER DEFAULT 0,
                source_text TEXT,
                status TEXT DEFAULT 'pending',
                total_chunks INTEGER DEFAULT 0,
                done_chunks INTEGER DEFAULT 0,
                error TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS melt_cards (
                id TEXT PRIMARY KEY,
                task_id TEXT,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT DEFAULT '',
                category TEXT DEFAULT '',
                tags_json TEXT DEFAULT '[]',
                rarity TEXT DEFAULT 'common',
                append_to TEXT,
                description TEXT DEFAULT '',
                favorite INTEGER DEFAULT 0,
                source_title TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_melt_cards_task ON melt_cards(task_id);
            CREATE INDEX IF NOT EXISTS idx_melt_cards_type ON melt_cards(type);
            """
        )


_init_db()

# ==================== 纯函数（可单测） ====================


def chunk_text(text: str, size: int = CHUNK_SIZE, max_chunks: int = MAX_CHUNKS) -> list[str]:
    """按段落边界切段（每段不超过 size 字符），最多 max_chunks 段。

    优先在最近的双换行处断开，避免把一句话劈两半；单段超长时硬切。
    """
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    chunks: list[str] = []
    pos = 0
    n = len(text)
    while pos < n and len(chunks) < max_chunks:
        end = min(pos + size, n)
        if end < n:
            cut = text.rfind("\n\n", pos, end)
            if cut > pos + size // 3:  # 段落断点太靠前就不要，避免碎段
                end = cut + 2
        chunks.append(text[pos:end].strip())
        pos = end
    return [c for c in chunks if c]


def _extract_json(text: str) -> Any:
    """从 LLM 输出中提取第一个合法 JSON 值（容忍 ```json 围栏与前后废话）。

    2026-10-22 修复：旧实现先找 '[' 再找 '{'，会把熔合 JSON 对象里的
    tags 数组（"tags": ["a"]）当成结果返回，导致熔合永远 502。
    现在按「首个 { 或 [ 位置」用 raw_decode 直接解析，数组/对象都正确。
    """
    if not text:
        return None
    cleaned = text.replace("```json", "```").strip()
    cleaned = re.sub(r"^```[^\n]*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch not in "[{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned[idx:])
            return value
        except json.JSONDecodeError:
            continue
    return None


def _normalize_card(raw: Any, source_title: str) -> Optional[dict]:
    """校验并归一单张卡（AI 输出不可信，字段/类型/长度全部过一道）。"""
    if not isinstance(raw, dict):
        return None
    ctype = str(raw.get("type") or "").strip()
    if ctype not in CARD_TYPES:
        return None
    title = str(raw.get("title") or "").strip()[:120]
    content = str(raw.get("content") or "").strip()
    if not title or not content:
        return None
    rarity = str(raw.get("rarity") or "common").strip().lower()
    if rarity not in RARITIES:
        rarity = "common"
    tags = raw.get("tags")
    if isinstance(tags, list):
        tags = [str(t).strip()[:20] for t in tags if str(t).strip()][:3]
    else:
        tags = []
    return {
        "type": ctype,
        "title": title,
        "content": content[:8000],
        "category": str(raw.get("category") or "").strip()[:40],
        "tags": tags,
        "rarity": rarity,
        "append_to": str(raw.get("appendTo") or raw.get("append_to") or "").strip()[:120],
        "description": str(raw.get("description") or "").strip()[:200],
        "source_title": source_title,
    }


# ==================== 提示词（skill 工程：<软件根目录>/skills/<name>/SKILL.md） ====================
# 2026-10-22 用户口径：提示词一律走 skill 工程，不在代码里硬编码。
# 这里只保留「诚实降级」的内置默认（registry 三级回落的最后一级），
# 正文的唯一事实源是 SKILL.md，改提示词不动代码、不用重启。
MELT_SPLIT_FALLBACK_DEFAULT = (
"你是资深网文拆书专家，擅长把小说内容分解为结构化创作卡片，供作者直接复用与仿写。"
    "复用已有阶段标题的卡片必须填写 appendTo 指明迭代归属；最终只输出严格的 JSON 数组，不输出任何解释文字。"
    "每张卡字段：type（writing_rule/character/plot/opening/setting/prop/scene）、title、content、"
    "category、tags（≤3）、rarity（legendary/epic/fine/common，从严）、appendTo（剧情/开篇可带）。"
    "plot 标题为「阶段N：事件名」，opening 标题为「开篇：场景/事件名」；单片段最多 12 张卡。"
)

MELT_FUSE_FALLBACK_DEFAULT = (
"你是资深网文创作助手，擅长把多张创作素材卡片融合为一张结构清晰、可直接复用的新卡片。"
    "只输出严格的 JSON 对象，字段：type（沿用锁定类型）、title、content、category、tags、rarity、description。"
    "rarity 从严：普通融合保持 common/fine，最多比原卡提升一级。不虚构素材卡中不存在的事实。"
)


class MeltTaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    source_name: str = ""
    text: str = Field(..., min_length=1)
    max_chunks: int = Field(default=MAX_CHUNKS, ge=1, le=MAX_CHUNKS)


class MeltCardIn(BaseModel):
    type: str
    title: str
    content: str = ""
    category: str = ""
    tags: list[str] = []
    rarity: str = "common"
    description: str = ""
    source_title: str = ""
    task_id: Optional[str] = None


class MeltCardPatch(BaseModel):
    type: Optional[str] = None
    title: Optional[str] = None
    content: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[list[str]] = None
    rarity: Optional[str] = None
    description: Optional[str] = None


class FavoriteIn(BaseModel):
    favorite: bool = True


class BatchDeleteIn(BaseModel):
    ids: list[str]


class FuseIn(BaseModel):
    ids: list[str] = Field(..., min_length=2)
    prompt: str = Field(..., min_length=1, max_length=2000)


# ==================== 业务实现 ====================


def _row_to_card(row: sqlite3.Row) -> dict:
    tags = []
    try:
        parsed = json.loads(row["tags_json"] or "[]")
        if isinstance(parsed, list):
            tags = parsed
    except (TypeError, ValueError):
        tags = []
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "type": row["type"],
        "title": row["title"],
        "content": row["content"],
        "category": row["category"],
        "tags": tags,
        "rarity": row["rarity"],
        "append_to": row["append_to"],
        "description": row["description"],
        "favorite": bool(row["favorite"]),
        "source_title": row["source_title"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


async def _run_task(task_id: str) -> None:
    """后台执行：分段调 LLM 拆书，逐段落库。失败/取消都如实写状态。"""
    with _conn() as conn:
        row = conn.execute("SELECT * FROM melt_tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        logger.warning("[Melt] 任务不存在: %s", task_id)
        return
    text = row["source_text"] or ""
    source_title = row["title"] or ""
    chunks = chunk_text(text, max_chunks=int(row["total_chunks"] or MAX_CHUNKS))
    if not chunks:
        with _conn() as conn:
            conn.execute(
                "UPDATE melt_tasks SET status='failed', error=?, updated_at=? WHERE id=?",
                ("原文为空", _now(), task_id),
            )
        return

    written = 0
    errors: list[str] = []
    for idx, chunk in enumerate(chunks):
        with _conn() as conn:
            cur = conn.execute("SELECT status FROM melt_tasks WHERE id=?", (task_id,)).fetchone()
        if not cur or cur["status"] == "cancelled":
            logger.info("[Melt] 任务取消: %s", task_id)
            return
        try:
            messages = [
                {"role": "system", "content": get_prompt("melt_split_book", get_prompt("melt_split_fallback", MELT_SPLIT_FALLBACK_DEFAULT))},
                {"role": "user", "content": f"书名：《{source_title}》\n本片段是第 {idx + 1}/{len(chunks)} 段。\n\n【待拆内容】\n{chunk}"},
            ]
            raw = None
            last_model_error = ""
            # 当前连接/Active Model 优先；只有它失败才走已配置模型回退。
            from app.core.llm_helper import get_default_model_from_config
            active_provider, active_model_id, _active_key, _active_url = get_default_model_from_config()
            chain = []
            if active_model_id and active_provider:
                chain.append((active_model_id, active_provider))
            chain.extend(
                item for item in MELT_MODEL_CHAIN
                if item not in chain
            )
            logger.info("[Melt] 当前模型 %s/%s；回退链 %s", active_provider, active_model_id, chain)
            for model_id, provider in chain:
                try:
                    raw = await asyncio.wait_for(
                        call_llm(
                            messages=messages,
                            model=model_id,
                            provider=provider,
                            temperature=0.2,
                            max_tokens=6000,
                            no_fallback=True,
                        ),
                        timeout=45,
                    )
                    if raw and str(raw).strip():
                        logger.info("[Melt] 模型可用: %s/%s", provider, model_id)
                        break
                    last_model_error = f"{model_id}: 空返回"
                except Exception as model_exc:
                    last_model_error = f"{model_id}: {type(model_exc).__name__}: {model_exc}"
                    logger.warning("[Melt] 模型失败，换下一个: %s", last_model_error)
                    raw = None
            if not raw:
                raise RuntimeError(f"所有模型均失败: {last_model_error}")
            parsed = _extract_json(raw)
            cards = parsed if isinstance(parsed, list) else []
            saved = 0
            for item in cards[:12]:
                card = _normalize_card(item, source_title)
                if not card:
                    continue
                _save_card(card, task_id=task_id)
                saved += 1
            written += saved
            with _conn() as conn:
                conn.execute(
                    "UPDATE melt_tasks SET done_chunks=?, updated_at=? WHERE id=?",
                    (idx + 1, _now(), task_id),
                )
        except asyncio.TimeoutError:
            msg = f"第 {idx + 1} 段 LLM 超时（180s，模型/网络未返回）"
            errors.append(msg)
            logger.warning("[Melt] %s", msg)
            with _conn() as conn:
                conn.execute(
                    "UPDATE melt_tasks SET done_chunks=?, error=?, updated_at=? WHERE id=?",
                    (idx + 1, msg[:300], _now(), task_id),
                )
        except Exception as exc:  # 单段失败不拖垮整个任务
            msg = f"第 {idx + 1} 段失败: {type(exc).__name__}: {exc}"
            errors.append(msg)
            logger.warning("[Melt] %s", msg)
            with _conn() as conn:
                conn.execute(
                    "UPDATE melt_tasks SET done_chunks=?, error=?, updated_at=? WHERE id=?",
                    (idx + 1, msg[:300], _now(), task_id),
                )

    final_status = "failed" if (written == 0 and errors) else "done"
    final_error = (errors[-1][:300] if errors else None)
    with _conn() as conn:
        conn.execute(
            "UPDATE melt_tasks SET status=?, updated_at=?, error=? WHERE id=?",
            (final_status, _now(), final_error, task_id),
        )
    logger.info("[Melt] 任务结束: %s status=%s，产出 %s 张卡", task_id, final_status, written)


def _save_card(card: dict, task_id: Optional[str]) -> str:
    """写入一张卡；plot/opening 且 append_to 命中同任务已有卡 → 迭代并入原卡。"""
    now = _now()
    with _conn() as conn:
        if card["type"] in ("plot", "opening") and card.get("append_to"):
            target = conn.execute(
                "SELECT id, content FROM melt_cards WHERE task_id=? AND title=? LIMIT 1",
                (task_id, card["append_to"]),
            ).fetchone()
            if target:
                merged = (target["content"] or "").rstrip() + "\n\n" + card["content"].strip()
                conn.execute(
                    "UPDATE melt_cards SET content=?, updated_at=? WHERE id=?",
                    (merged[:16000], now, target["id"]),
                )
                return target["id"]
        card_id = f"mc_{uuid.uuid4().hex[:12]}"
        conn.execute(
            """INSERT INTO melt_cards
               (id, task_id, type, title, content, category, tags_json, rarity, append_to,
                description, favorite, source_title, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,0,?,?,?)""",
            (
                card_id, task_id, card["type"], card["title"], card["content"],
                card.get("category", ""), json.dumps(card.get("tags", []), ensure_ascii=False),
                card["rarity"], card.get("append_to") or None, card.get("description", ""),
                card.get("source_title", ""), now, now,
            ),
        )
        return card_id


@router.get("/meta")
async def melt_meta():
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM melt_cards").fetchone()["c"]
        tasks = conn.execute("SELECT COUNT(*) AS c FROM melt_tasks").fetchone()["c"]
    return {
        "code": 0,
        "data": {
            "types": [{"value": t, "label": CARD_TYPE_LABELS[t]} for t in CARD_TYPES],
            "rarities": [{"value": r, "label": RARITY_LABELS[r]} for r in RARITIES],
            "stats": {"cards": total, "tasks": tasks},
        },
    }


@router.post("/tasks")
async def create_task(payload: MeltTaskCreate):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="原文为空")
    task_id = f"mt_{uuid.uuid4().hex[:12]}"
    chunks = chunk_text(text, max_chunks=payload.max_chunks)
    now = _now()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO melt_tasks
               (id, title, source_name, source_chars, source_text, status, total_chunks, done_chunks, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,0,?,?)""",
            (
                task_id, payload.title.strip(), payload.source_name.strip(),
                len(text), text, "pending", len(chunks), now, now,
            ),
        )
    return {
        "code": 0,
        "data": {
            "id": task_id,
            "total_chunks": len(chunks),
            "truncated": len(text) > payload.max_chunks * CHUNK_SIZE,
        },
    }


@router.post("/tasks/{task_id}/run")
async def run_task(task_id: str):
    with _conn() as conn:
        row = conn.execute("SELECT * FROM melt_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="任务不存在")
        if row["status"] == "running":
            return {"code": 0, "message": "任务已在执行中"}
        conn.execute(
            "UPDATE melt_tasks SET status='running', done_chunks=0, error=NULL, updated_at=? WHERE id=?",
            (_now(), task_id),
        )
    # 必须复用主事件循环：call_llm 的全局 httpx 客户端绑定在主 loop；
    # 新线程里 asyncio.run 会让请求/连接池跨 loop，导致任务永久停在 running。
    asyncio.create_task(_run_task(task_id))
    return {"code": 0, "message": "已开始拆书"}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    with _conn() as conn:
        conn.execute(
            "UPDATE melt_tasks SET status='cancelled', updated_at=? WHERE id=? AND status='running'",
            (_now(), task_id),
        )
    return {"code": 0}


@router.get("/tasks")
async def list_tasks(limit: int = 50):
    with _conn() as conn:
        rows = conn.execute(
            """SELECT t.*, (SELECT COUNT(*) FROM melt_cards c WHERE c.task_id=t.id) AS card_count
               FROM melt_tasks t ORDER BY t.created_at DESC LIMIT ?""",
            (min(limit, 200),),
        ).fetchall()
    return {
        "code": 0,
        "data": {
            "items": [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "source_name": r["source_name"],
                    "source_chars": r["source_chars"],
                    "status": r["status"],
                    "total_chunks": r["total_chunks"],
                    "done_chunks": r["done_chunks"],
                    "card_count": r["card_count"],
                    "error": r["error"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        },
    }


@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    with _conn() as conn:
        row = conn.execute("SELECT * FROM melt_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="任务不存在")
        count = conn.execute("SELECT COUNT(*) AS c FROM melt_cards WHERE task_id=?", (task_id,)).fetchone()["c"]
    return {
        "code": 0,
        "data": {
            "id": row["id"],
            "title": row["title"],
            "source_name": row["source_name"],
            "source_chars": row["source_chars"],
            "status": row["status"],
            "total_chunks": row["total_chunks"],
            "done_chunks": row["done_chunks"],
            "error": row["error"],
            "card_count": count,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        },
    }


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str, with_cards: bool = True):
    with _conn() as conn:
        if with_cards:
            conn.execute("DELETE FROM melt_cards WHERE task_id=?", (task_id,))
        conn.execute("DELETE FROM melt_tasks WHERE id=?", (task_id,))
    return {"code": 0}


@router.get("/cards")
async def list_cards(
    task_id: str = "",
    type: str = "",
    rarity: str = "",
    favorite: bool = False,
    q: str = "",
    limit: int = 120,
    offset: int = 0,
):
    where = ["1=1"]
    params: list[Any] = []
    if task_id:
        where.append("task_id=?")
        params.append(task_id)
    if type:
        where.append("type=?")
        params.append(type)
    if rarity:
        where.append("rarity=?")
        params.append(rarity)
    if favorite:
        where.append("favorite=1")
    from app.services.pinyin_search import is_latin_query, pinyin_any_match
    latin_q = bool(q.strip()) and is_latin_query(q.strip())
    if q.strip() and not latin_q:
        where.append("(title LIKE ? OR content LIKE ? OR description LIKE ? OR tags_json LIKE ?)")
        like = f"%{q.strip()}%"
        params.extend([like, like, like, like])
    where_sql = " AND ".join(where)
    with _conn() as conn:
        if latin_q:
            # 拼音搜：标题/正文/描述/标签全拼+首字母+多音字（字面命中也算）
            rows = conn.execute(
                f"SELECT * FROM melt_cards WHERE {where_sql} ORDER BY favorite DESC, updated_at DESC",
                params,
            ).fetchall()
            rows = [r for r in rows if pinyin_any_match(
                [r["title"], r["content"], r["description"], r["tags_json"]], q.strip())]
            total = len(rows)
            rows = rows[max(offset, 0):max(offset, 0) + min(limit, 300)]
        else:
            total = conn.execute(f"SELECT COUNT(*) AS c FROM melt_cards WHERE {where_sql}", params).fetchone()["c"]
            rows = conn.execute(
                f"SELECT * FROM melt_cards WHERE {where_sql} ORDER BY favorite DESC, updated_at DESC LIMIT ? OFFSET ?",
                [*params, min(limit, 300), max(offset, 0)],
            ).fetchall()
    return {"code": 0, "data": {"items": [_row_to_card(r) for r in rows], "total": total}}


@router.post("/cards")
async def create_card(payload: MeltCardIn):
    if payload.type not in CARD_TYPES:
        raise HTTPException(status_code=400, detail="无效的卡片类型")
    card = {
        "type": payload.type,
        "title": payload.title.strip()[:120],
        "content": payload.content.strip()[:8000],
        "category": payload.category.strip()[:40],
        "tags": [t.strip()[:20] for t in payload.tags if t.strip()][:3],
        "rarity": payload.rarity if payload.rarity in RARITIES else "common",
        "append_to": "",
        "description": payload.description.strip()[:200],
        "source_title": payload.source_title.strip()[:120],
    }
    if not card["title"]:
        raise HTTPException(status_code=400, detail="标题不能为空")
    card_id = _save_card(card, task_id=payload.task_id)
    return {"code": 0, "data": {"id": card_id}}


@router.put("/cards/{card_id}")
async def update_card(card_id: str, payload: MeltCardPatch):
    sets = []
    params: list[Any] = []
    if payload.type is not None:
        if payload.type not in CARD_TYPES:
            raise HTTPException(status_code=400, detail="无效的卡片类型")
        sets.append("type=?")
        params.append(payload.type)
    if payload.title is not None:
        sets.append("title=?")
        params.append(payload.title.strip()[:120])
    if payload.content is not None:
        sets.append("content=?")
        params.append(payload.content.strip()[:16000])
    if payload.category is not None:
        sets.append("category=?")
        params.append(payload.category.strip()[:40])
    if payload.tags is not None:
        sets.append("tags_json=?")
        params.append(json.dumps([t.strip()[:20] for t in payload.tags if t.strip()][:3], ensure_ascii=False))
    if payload.rarity is not None:
        sets.append("rarity=?")
        params.append(payload.rarity if payload.rarity in RARITIES else "common")
    if payload.description is not None:
        sets.append("description=?")
        params.append(payload.description.strip()[:200])
    if not sets:
        return {"code": 0}
    sets.append("updated_at=?")
    params.append(_now())
    params.append(card_id)
    with _conn() as conn:
        conn.execute(f"UPDATE melt_cards SET {', '.join(sets)} WHERE id=?", params)
    return {"code": 0}


@router.delete("/cards/{card_id}")
async def delete_card(card_id: str):
    with _conn() as conn:
        conn.execute("DELETE FROM melt_cards WHERE id=?", (card_id,))
    return {"code": 0}


@router.post("/cards/batch-delete", dependencies=[Depends(require_destructive_auth)])
async def batch_delete_cards(payload: BatchDeleteIn):
    # 去重 + 上限护栏；已送去百书熔炼的卡删掉只删熔书库原卡，
    # 熔炼方案里已带入的资产是独立副本，不受影响（前端确认弹窗明示）。
    all_ids = list(dict.fromkeys(str(i) for i in payload.ids if str(i).strip()))
    ids = all_ids[:500]
    if not ids:
        return {"code": 0, "data": {"deleted": 0, "requested": 0}}
    marks = ",".join("?" for _ in ids)
    with _conn() as conn:
        cur = conn.execute(f"DELETE FROM melt_cards WHERE id IN ({marks})", ids)
        deleted = cur.rowcount
    # 超过 500 张被截断的部分必须明说，不许前端以为全删了
    return {"code": 0, "data": {"deleted": deleted, "requested": len(all_ids),
                                 "truncated": len(all_ids) - len(ids)}}


@router.post("/cards/{card_id}/favorite")
async def favorite_card(card_id: str, payload: FavoriteIn):
    with _conn() as conn:
        conn.execute(
            "UPDATE melt_cards SET favorite=?, updated_at=? WHERE id=?",
            (1 if payload.favorite else 0, _now(), card_id),
        )
    return {"code": 0}


@router.post("/cards/{card_id}/to-fusion")
async def card_to_fusion(card_id: str):
    """把一张熔卡投喂到百书熔炼：创建融合会话 + 一条创作资产。

    对齐竞品 MeltFusionController 的"熔卡 → 融合"闭环；不复制原文，
    只把熔卡正文作为创作资产，source_ref 固定为 melt:<card_id>。
    """
    with _conn() as conn:
        row = conn.execute("SELECT * FROM melt_cards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="熔卡不存在")
    card = _row_to_card(row)
    type_map = {
        "writing_rule": "writing_mechanism",
        "character": "protagonist_model",
        "plot": "plot_structure",
        "opening": "opening_hook",
        "setting": "world_rule",
        "prop": "other",
        "scene": "other",
    }
    from app.services import fusion_workspace_service as fusion_svc
    asset = {
        "source_type": "analysis",
        "source_work_id": f"melt:{card_id}",
        "source_work_title": "熔书库",
        "asset_type": type_map.get(card.get("type", ""), "other"),
        "title": card.get("title", "熔卡")[:120],
        "content": card.get("content", ""),
        "source_excerpt": card.get("description", "")[:300],
        "source_ref": f"melt:{card_id}",
        "selected": True,
    }
    session = await fusion_svc.create_session(
        name=f"熔书库·{card.get('title', '熔卡')[:60]}",
        initial_assets=[asset],
    )
    return {"code": 0, "data": {"session_id": session["id"], "asset_ids": session.get("asset_ids", [])}}


@router.post("/fuse")
async def fuse_cards(payload: FuseIn):
    """多张选中卡 + 融合提示词 → 一张同类新卡（类型锁定继承，对齐熔合语义）。"""
    marks = ",".join("?" for _ in payload.ids)
    with _conn() as conn:
        rows = conn.execute(f"SELECT * FROM melt_cards WHERE id IN ({marks})", payload.ids).fetchall()
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="至少选择两张卡片")
    # 类型锁定：以「用户选中的第一张卡」为准（ids 顺序即选择顺序，可预期），
    # 不再按集合/多数武断兜底——混选时用户第一张选的是什么，熔出来的就是什么类型。
    rows_by_id = {r["id"]: r for r in rows}
    ordered = [rows_by_id[i] for i in payload.ids if i in rows_by_id]
    locked_type = ordered[0]["type"] if ordered else "setting"
    material = "\n\n".join(
        f"【{CARD_TYPE_LABELS.get(r['type'], r['type'])}｜{r['title']}】\n{r['content'][:1500]}"
        for r in rows
    )
    raw = await call_llm(
        messages=[
            {"role": "system", "content": get_prompt("melt_fuse_cards", get_prompt("melt_fuse_fallback", MELT_FUSE_FALLBACK_DEFAULT))},
            {"role": "user", "content": (
                f"锁定类型：{locked_type}（不得更改）。\n"
                f"融合要求：{payload.prompt}\n\n【素材卡】\n{material}"
            )},
        ],
        temperature=0.5,
        max_tokens=4000,
    )
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=502, detail="熔合输出无法解析，请重试")
    parsed["type"] = locked_type
    card = _normalize_card(parsed, source_title="熔合卡")
    if not card:
        raise HTTPException(status_code=502, detail="熔合结果缺标题/正文，请重试")
    card["title"] = (card["title"] or "熔合卡")[:120]
    card_id = _save_card(card, task_id=None)
    return {"code": 0, "data": {"id": card_id}}
