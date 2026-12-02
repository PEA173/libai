"""creative_evolution_service.py — 四维创作经验资产沉淀服务（借鉴 EvoFlow assets 架构）。

将作者在写作与改稿过程中沉淀的经验分为 4 类结构化资产：
- memory（设定记忆）：人物暗线、已确认世界规则、不可违背的事实约束
- process（写作流程）：本章/本卷偏好的推进步骤、钩子节奏模板
- reflection（改稿反思）：作者否决/退稿的教训、必须避开的雷点与毒点
- craft（文风工艺）：遣词习惯、对白风格、感官描写与去 AI 味偏好

特性：
- 独立轻量化 SQLite（`data/creative_evolution.db`），零侵入既有业务表；
- 防静默覆盖：同名同类型资产默认追加版本/提示冲突，仅在 `overwrite=True` 时覆盖；
- 提供 `build_evolution_prompt_block(novel_id)`，供统一 AI 助手与成文引擎自动挂载，实现「越写越懂作者」。
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

VALID_KINDS = ("memory", "process", "reflection", "craft")
KIND_LABELS = {
    "memory": "设定记忆",
    "process": "写作流程",
    "reflection": "改稿反思",
    "craft": "文风工艺",
}

EVOLUTION_DB_PATH: Path = DATA_DIR / "creative_evolution.db"


def _connect() -> sqlite3.Connection:
    EVOLUTION_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(EVOLUTION_DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS creative_evolution_assets (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT DEFAULT 'manual',
            priority INTEGER DEFAULT 1,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_evo_novel_kind ON creative_evolution_assets(novel_id, kind)"
    )
    return conn


def list_assets(novel_id: str, kind: str | None = None) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        if kind and kind in VALID_KINDS:
            rows = conn.execute(
                "SELECT * FROM creative_evolution_assets WHERE novel_id=? AND kind=? ORDER BY priority DESC, updated_at DESC",
                (str(novel_id), kind),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM creative_evolution_assets WHERE novel_id=? ORDER BY priority DESC, updated_at DESC",
                (str(novel_id),),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "novel_id": r["novel_id"],
                "kind": r["kind"],
                "kind_label": KIND_LABELS.get(r["kind"], r["kind"]),
                "title": r["title"],
                "content": r["content"],
                "source": r["source"],
                "priority": r["priority"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def upsert_asset(
    *,
    novel_id: str,
    kind: str,
    title: str,
    content: str,
    source: str = "manual",
    priority: int = 1,
    overwrite: bool = False,
) -> dict[str, Any]:
    norm_kind = kind if kind in VALID_KINDS else "reflection"
    clean_title = (title or "").strip()[:80] or f"{KIND_LABELS[norm_kind]}记录"
    clean_content = (content or "").strip()[:2000]
    if not clean_content:
        raise ValueError("经验内容不能为空")

    now = time.time()
    conn = _connect()
    try:
        existing = conn.execute(
            "SELECT * FROM creative_evolution_assets WHERE novel_id=? AND kind=? AND title=? LIMIT 1",
            (str(novel_id), norm_kind, clean_title),
        ).fetchone()
        if existing:
            if overwrite:
                conn.execute(
                    "UPDATE creative_evolution_assets SET content=?, source=?, priority=?, updated_at=? WHERE id=?",
                    (clean_content, source, int(priority), now, existing["id"]),
                )
                asset_id = existing["id"]
            else:
                # 防静默覆盖：保留原文并追加新条目
                merged = f"{existing['content']}\n- {clean_content}"[:2000]
                conn.execute(
                    "UPDATE creative_evolution_assets SET content=?, updated_at=? WHERE id=?",
                    (merged, now, existing["id"]),
                )
                asset_id = existing["id"]
                clean_content = merged
        else:
            asset_id = f"evo-{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO creative_evolution_assets
                    (id, novel_id, kind, title, content, source, priority, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (asset_id, str(novel_id), norm_kind, clean_title, clean_content, source, int(priority), now, now),
            )
        conn.commit()
        return {
            "id": asset_id,
            "novel_id": str(novel_id),
            "kind": norm_kind,
            "kind_label": KIND_LABELS[norm_kind],
            "title": clean_title,
            "content": clean_content,
            "source": source,
            "priority": int(priority),
            "updated_at": now,
        }
    finally:
        conn.close()


def delete_asset(asset_id: str) -> bool:
    conn = _connect()
    try:
        cur = conn.execute("DELETE FROM creative_evolution_assets WHERE id=?", (asset_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def build_evolution_prompt_block(novel_id: str, limit: int = 8) -> str:
    """将本作高频经验资产编译为紧凑提示块，供 AI 助手自动挂载。"""
    items = list_assets(novel_id)[:limit]
    if not items:
        return ""
    lines = ["【本作已沉淀的作者创作经验（请严格遵守，避免重复犯错）】"]
    for it in items:
        lines.append(f"- [{it['kind_label']}] {it['title']}：{it['content'][:220]}")
    return "\n".join(lines)


_WORKSPACE_PREFIX_RE = __import__("re").compile(
    r"^【(?:系统感知环境|工作区环境参考|当前工作区感知)[\s\S]*?(?:【用户指令】|根据上述上下文，请回答用户的指令：)\s*"
)
_WORKSPACE_LINE_RE = __import__("re").compile(
    r"^【(?:系统感知环境|工作区环境参考|当前工作区感知)[^\n]*\n+"
)
_EXPERIENCE_TRIGGER_RE = __import__("re").compile(
    r"(?:以后|今后|记住|切记|务必|千万别|千万不要|不要用|不要写|别用|别写|禁止|避免|少用|多用|保持|文风|节奏|对白|人设|设定不能|不要OOC|去AI味|不要出现)"
)


def auto_distill_from_turn(
    *,
    novel_id: str | int | None,
    user_message: str,
    assistant_reply: str = "",
) -> list[dict[str, Any]]:
    """AI 后台自动沉淀创作经验：从作者在对话中给出的纠偏、忌讳、文风与设定指令自动提炼入库，
    无需用户手动点击按钮；内置去重与噪声过滤。
    """
    nid = str(novel_id or "").strip()
    if not nid or nid in ("0", "None", "null"):
        return []
    raw = (user_message or "").strip()
    clean = _WORKSPACE_PREFIX_RE.sub("", raw).strip()
    if clean == raw and _WORKSPACE_LINE_RE.match(clean):
        clean = _WORKSPACE_LINE_RE.sub("", clean).strip()
    if len(clean) < 8 or len(clean) > 600:
        return []
    if not _EXPERIENCE_TRIGGER_RE.search(clean):
        return []

    # 分类：反思/忌讳 > 设定记忆 > 写作流程 > 文风工艺
    if any(k in clean for k in ("不要", "别用", "别写", "禁止", "避免", "少用", "千万别", "不要OOC", "去AI味", "不要出现")):
        kind = "reflection"
    elif any(k in clean for k in ("人设", "性格", "设定", "世界观", "伏笔", "关系", "背景")):
        kind = "memory"
    elif any(k in clean for k in ("钩子", "节奏", "章末", "流程", "结构", "推进", "开篇")):
        kind = "process"
    else:
        kind = "craft"

    # 去重：若该作品同维度资产已包含此条内容则跳过
    existing = list_assets(nid, kind=kind)
    snippet = clean[:240].strip()
    for item in existing:
        if snippet in (item.get("content") or ""):
            return []

    title = snippet.splitlines()[0][:24].strip() or f"自动沉淀·{KIND_LABELS[kind]}"
    try:
        saved = upsert_asset(
            novel_id=nid,
            kind=kind,
            title=title,
            content=snippet,
            source="auto_ai",
            priority=2,
            overwrite=False,
        )
        logger.info("[CreativeEvolution] AI 自动沉淀经验 (%s/%s): %s", nid, kind, title)
        return [saved]
    except Exception as exc:
        logger.debug("[CreativeEvolution] 自动沉淀跳过: %s", exc)
        return []
