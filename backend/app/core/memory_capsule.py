# -*- coding: utf-8 -*-
"""Aris P0 · 记忆胶囊（全局 / 项目 / 作品三类）。

新对话首轮带胶囊，说「继续」也能接上：当前目标、已拍板、否掉方案及
原因、未决问题、下一步。胶囊由注册表 active 条目派生（不凭空编事实：
没有来源条目的段落明写「暂无记录」，不让模型补），作者可整份编辑保存
（人工版锁定，派生不再覆盖，直到作者主动重新派生）。
预算：全局约 1000–1500 字，项目/作品约 2000 字内，注入时按预算裁剪。
转化继承时胶囊随归属改挂（fusion->project->novel），内容与版本保留。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from app.core.memory_scope import normalize_scope

logger = logging.getLogger(__name__)

GLOBAL_BUDGET = 1500
SCOPE_BUDGET = 2000
_SECTIONS = (
    ("goal", "当前目标", ("目标", "阶段", "goal", "卖点", "承诺")),
    ("decided", "已拍板", ("决定", "拍板", "决策", "decided", "定稿")),
    ("rejected", "否掉方案及原因", ("否掉", "否决", "不要", "rejected", "放弃")),
    ("open", "未决问题", ("未决", "待定", "问题", "open", "待拍板")),
    ("next", "下一步", ("下一步", "next", "待办", "计划")),
)


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    if db_path is None:
        from app.core.paths import DATABASE_PATH

        db_path = DATABASE_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    ensure_tables(conn)
    return conn


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_capsules (
            scope_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            sections_json TEXT NOT NULL DEFAULT '{}',
            source_hash TEXT NOT NULL DEFAULT '',
            locked INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.commit()


def capsule_kind(scope_key: str) -> str:
    scope = normalize_scope(scope_key)
    if scope == "global":
        return "global"
    return scope.split(":", 1)[0]


def budget_for(scope_key: str) -> int:
    return GLOBAL_BUDGET if normalize_scope(scope_key) == "global" else SCOPE_BUDGET


def _section_for(record: dict[str, Any]) -> str:
    hay = f"{record.get('topic_key') or ''} {record.get('title') or ''}"
    for key, _label, words in _SECTIONS:
        if any(w in hay for w in words):
            return key
    return "decided" if record.get("kind") == "decision" else "goal"


def derive_sections(scope_key: str, *, db_path: Optional[str | Path] = None) -> dict[str, list[str]]:
    """从注册表 active 条目派生胶囊五段。全局胶囊只看 global；
    项目/作品胶囊只看本归属（global 偏好由全局胶囊单独承担，不重复）。"""
    from app.core import memory_registry as reg

    scope = normalize_scope(scope_key)
    records = reg.list_records(scope_key=None, status="active", limit=500, db_path=db_path)
    mine = [r for r in records if normalize_scope(r.get("scope_key")) == scope]
    rank = {"decision": 0, "curated": 1, "preference": 1, "profile": 1,
            "method": 2, "episodic": 3, "capsule": 4}
    mine.sort(key=lambda r: (rank.get(str(r.get("kind")), 5),
                             0 if r.get("author_confirmed") else 1,
                             -float(r.get("updated_at") or 0)))
    sections: dict[str, list[str]] = {key: [] for key, _l, _w in _SECTIONS}
    for r in mine:
        text = str(r.get("excerpt") or "").strip()
        if not text:
            continue
        title = str(r.get("title") or "").strip()
        line = f"{title}：{text}" if title and not text.startswith(title) else text
        sections[_section_for(r)].append(line[:300])
    return sections


def render_sections(scope_key: str, sections: dict[str, list[str]]) -> str:
    scope = normalize_scope(scope_key)
    head = {"global": "作者全局胶囊", "project": "孵化项目胶囊",
            "novel": "作品胶囊", "fusion": "熔炼胶囊"}.get(capsule_kind(scope), "记忆胶囊")
    lines = [f"【{head}·{scope}】（派生自已登记记忆；与作品事实冲突时以作品数据为准）"]
    budget = budget_for(scope)
    for key, label, _words in _SECTIONS:
        items = sections.get(key) or []
        lines.append(f"## {label}")
        if items:
            lines.extend(f"- {item}" for item in items[:8])
        else:
            lines.append("- 暂无记录")
        if sum(len(x) + 1 for x in lines) > budget:
            break
    text = "\n".join(lines)
    return text[:budget]


def get_capsule(scope_key: str, *, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    scope = normalize_scope(scope_key)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM memory_capsules WHERE scope_key = ?", (scope,)
        ).fetchone()
    if row is None:
        return None
    out = dict(row)
    try:
        out["sections"] = json.loads(out.pop("sections_json") or "{}")
    except (ValueError, TypeError):
        out["sections"] = {}
    out["locked"] = bool(out.get("locked"))
    out["chars"] = len(str(out.get("content") or ""))
    out["budget"] = budget_for(scope)
    return out


def derive_capsule(
    scope_key: str, *, force: bool = False, db_path: Optional[str | Path] = None
) -> dict[str, Any]:
    """派生并落库。人工锁定版默认不覆盖（force=True 才重新派生并解锁）。"""
    scope = normalize_scope(scope_key)
    existing = get_capsule(scope, db_path=db_path)
    if existing and existing.get("locked") and not force:
        return existing
    sections = derive_sections(scope, db_path=db_path)
    content = render_sections(scope, sections)
    digest = hashlib.sha256(content.encode("utf-8", "ignore")).hexdigest()[:16]
    now = time.time()
    with _connect(db_path) as conn:
        if existing is None:
            conn.execute(
                "INSERT INTO memory_capsules (scope_key, kind, content, sections_json, "
                "source_hash, locked, version, updated_at) VALUES (?, ?, ?, ?, ?, 0, 1, ?)",
                (scope, capsule_kind(scope), content,
                 json.dumps(sections, ensure_ascii=False), digest, now),
            )
        elif existing.get("source_hash") != digest or force:
            conn.execute(
                "UPDATE memory_capsules SET content = ?, sections_json = ?, "
                "source_hash = ?, locked = 0, version = version + 1, updated_at = ? "
                "WHERE scope_key = ?",
                (content, json.dumps(sections, ensure_ascii=False), digest, now, scope),
            )
        conn.commit()
    return get_capsule(scope, db_path=db_path) or {}


def save_manual_capsule(
    scope_key: str, content: str, *, db_path: Optional[str | Path] = None
) -> dict[str, Any]:
    """作者整份编辑保存：锁定，派生不再覆盖。超预算按预算裁剪。"""
    scope = normalize_scope(scope_key)
    text = str(content or "").strip()[: budget_for(scope)]
    digest = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]
    now = time.time()
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT scope_key FROM memory_capsules WHERE scope_key = ?", (scope,)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO memory_capsules (scope_key, kind, content, sections_json, "
                "source_hash, locked, version, updated_at) VALUES (?, ?, ?, '{}', ?, 1, 1, ?)",
                (scope, capsule_kind(scope), text, digest, now),
            )
        else:
            conn.execute(
                "UPDATE memory_capsules SET content = ?, source_hash = ?, locked = 1, "
                "version = version + 1, updated_at = ? WHERE scope_key = ?",
                (text, digest, now, scope),
            )
        conn.commit()
    return get_capsule(scope, db_path=db_path) or {}


def list_capsules(*, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT scope_key FROM memory_capsules ORDER BY updated_at DESC"
        ).fetchall()
    return [c for c in (get_capsule(str(r[0]), db_path=db_path) for r in rows) if c]


def capsule_block(scope_key: str, *, db_path: Optional[str | Path] = None) -> tuple[str, dict[str, Any]]:
    """注入用胶囊块：取现成或现派生；全段暂无记录时不注入空模板。"""
    scope = normalize_scope(scope_key)
    cap = derive_capsule(scope, db_path=db_path)
    content = str(cap.get("content") or "")
    sections = cap.get("sections") or {}
    has_fact = bool(cap.get("locked")) or any(sections.get(k) for k, _l, _w in _SECTIONS)
    meta = {
        "scope_key": scope, "kind": capsule_kind(scope),
        "version": int(cap.get("version") or 1), "locked": bool(cap.get("locked")),
        "chars": len(content), "has_fact": has_fact,
    }
    return (content if has_fact else ""), meta


def reassign_scope(
    from_scope: str, to_scope: str, *, db_path: Optional[str | Path] = None
) -> int:
    """转化继承：胶囊改挂新归属；目标已有胶囊时保留目标、不覆盖。"""
    src, dst = normalize_scope(from_scope), normalize_scope(to_scope)
    if src == "global" or dst == "global" or src == dst:
        return 0
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM memory_capsules WHERE scope_key = ?", (dst,)
        ).fetchone()
        if exists:
            return 0
        cur = conn.execute(
            "UPDATE memory_capsules SET scope_key = ?, kind = ?, updated_at = ? "
            "WHERE scope_key = ?",
            (dst, capsule_kind(dst), time.time(), src),
        )
        conn.commit()
        return int(cur.rowcount or 0)
