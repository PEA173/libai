# -*- coding: utf-8 -*-
"""Aris P0 · 记忆注册表（Memory Registry）。

把现有四套记忆（偏好 / 策展 / 情节 / 决策类策展条目）统一登记成
MemoryRecord：统一归属 scope_key、来源、证据、状态、版本。
**不搬旧库**：旧表继续是各自真源，注册表只登记引用 + 摘要摘录，
同步是幂等 upsert（按 source_type+source_ref 去重），旧记忆一条不丢。
关掉开关 LZH_ARIS_P0=0 时召回回退旧通道，注册表数据保留不删。

状态口径与方案 §4.1 一致：candidate | active | superseded | expired |
rejected | hypothesis。P0 只登记既有事实，不做自动学习（P1）。
群聊记忆明确隔离，不进注册表（与策展层同一口径）。
密钥/令牌不进注册表：摘录写入前过敏感词粗筛，命中只登记标题不登记正文。
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.core.memory_scope import normalize_scope, visible_scopes

logger = logging.getLogger(__name__)

KINDS = ("preference", "curated", "episodic", "decision", "capsule", "profile", "method")
STATUSES = ("candidate", "active", "superseded", "expired", "rejected", "hypothesis")
_EXCERPT_LIMIT = 500
_SENSITIVE_RE = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|密钥|密码|令牌)\s*[:=：]\s*\S+",
    re.IGNORECASE,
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
        CREATE TABLE IF NOT EXISTS memory_registry (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            scope_key TEXT NOT NULL DEFAULT 'global',
            topic_key TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            excerpt TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            confidence REAL NOT NULL DEFAULT 1.0,
            author_confirmed INTEGER NOT NULL DEFAULT 0,
            source_type TEXT NOT NULL,
            source_ref TEXT NOT NULL,
            content_hash TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            last_used_at REAL,
            UNIQUE(source_type, source_ref)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_evidence (
            id TEXT PRIMARY KEY,
            memory_id TEXT NOT NULL,
            signal_type TEXT NOT NULL,
            source_ref TEXT NOT NULL DEFAULT '',
            excerpt_hash TEXT NOT NULL DEFAULT '',
            weight REAL NOT NULL DEFAULT 1.0,
            created_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_registry_scope_status "
        "ON memory_registry(scope_key, status, kind)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_evidence_memory ON memory_evidence(memory_id)"
    )
    conn.commit()


def _safe_excerpt(text: Any) -> str:
    raw = str(text or "").strip()
    if _SENSITIVE_RE.search(raw):
        return "（含敏感字段，注册表不复制正文；回源表查看）"
    return raw[:_EXCERPT_LIMIT]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]


def register(
    *,
    kind: str,
    scope_key: str,
    topic_key: str,
    title: str,
    excerpt: str,
    status: str,
    source_type: str,
    source_ref: str,
    confidence: float = 1.0,
    author_confirmed: bool = False,
    evidence_signal: str = "",
    db_path: Optional[str | Path] = None,
) -> str:
    """幂等登记一条记忆引用。内容变化时 version+1；返回注册表 id。"""
    kind = kind if kind in KINDS else "curated"
    status = status if status in STATUSES else "active"
    scope = normalize_scope(scope_key)
    excerpt = _safe_excerpt(excerpt)
    digest = _hash(f"{title}\n{excerpt}\n{status}\n{scope}")
    now = time.time()
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, content_hash, version FROM memory_registry "
            "WHERE source_type = ? AND source_ref = ?",
            (source_type, source_ref),
        ).fetchone()
        if row is None:
            entry_id = f"mr-{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO memory_registry (id, kind, scope_key, topic_key, title, "
                "excerpt, status, confidence, author_confirmed, source_type, source_ref, "
                "content_hash, version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (entry_id, kind, scope, topic_key, title[:200], excerpt, status,
                 float(confidence), 1 if author_confirmed else 0,
                 source_type, source_ref, digest, now, now),
            )
        else:
            entry_id = str(row["id"])
            if row["content_hash"] != digest:
                conn.execute(
                    "UPDATE memory_registry SET kind = ?, scope_key = ?, topic_key = ?, "
                    "title = ?, excerpt = ?, status = ?, confidence = ?, "
                    "author_confirmed = ?, content_hash = ?, version = version + 1, "
                    "updated_at = ? WHERE id = ?",
                    (kind, scope, topic_key, title[:200], excerpt, status,
                     float(confidence), 1 if author_confirmed else 0,
                     digest, now, entry_id),
                )
        if evidence_signal:
            ev_hash = _hash(f"{entry_id}:{evidence_signal}:{source_ref}")
            exists = conn.execute(
                "SELECT 1 FROM memory_evidence WHERE memory_id = ? AND excerpt_hash = ?",
                (entry_id, ev_hash),
            ).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO memory_evidence (id, memory_id, signal_type, source_ref, "
                    "excerpt_hash, weight, created_at) VALUES (?, ?, ?, ?, ?, 1.0, ?)",
                    (f"ev-{uuid.uuid4().hex[:12]}", entry_id, evidence_signal,
                     source_ref, ev_hash, now),
                )
        conn.commit()
    return entry_id


def list_records(
    *,
    scope_key: Optional[str] = None,
    kind: str = "",
    status: str = "",
    query: str = "",
    limit: int = 200,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """管理面/召回面清单。scope_key 给定时只看当前归属+global；None 看全部。"""
    clauses: list[str] = []
    params: list[Any] = []
    if scope_key is not None:
        scopes = visible_scopes(scope_key)
        clauses.append(f"scope_key IN ({','.join('?' * len(scopes))})")
        params.extend(scopes)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if status:
        clauses.append("status = ?")
        params.append(status)
    from app.services.pinyin_search import is_latin_query, pinyin_any_match
    latin_q = bool(query.strip()) and is_latin_query(query.strip())
    if query.strip() and not latin_q:
        clauses.append("(title LIKE ? OR excerpt LIKE ? OR topic_key LIKE ?)")
        like = f"%{query.strip()}%"
        params.extend([like, like, like])
    where = " AND ".join(clauses) if clauses else "1=1"
    with _connect(db_path) as conn:
        if latin_q:
            # 拼音搜：标题/摘录/主题全拼+首字母+多音字（字面命中也算）
            rows = conn.execute(
                f"SELECT * FROM memory_registry WHERE {where} "
                "ORDER BY updated_at DESC LIMIT 5000",
                params,
            ).fetchall()
            out = [dict(r) for r in rows if pinyin_any_match(
                [r["title"], r["excerpt"], r["topic_key"]], query.strip())]
            return out[:max(1, min(int(limit), 500))]
        rows = conn.execute(
            f"SELECT * FROM memory_registry WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ?",
            (*params, max(1, min(int(limit), 500))),
        ).fetchall()
    return [dict(r) for r in rows]


def overview(*, db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """注册表总览：按 kind/status/scope 计数（记忆中心只读版用）。"""
    with _connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM memory_registry").fetchone()[0]
        by_kind = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT kind, COUNT(*) FROM memory_registry GROUP BY kind")
        }
        by_status = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT status, COUNT(*) FROM memory_registry GROUP BY status")
        }
        by_scope = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT scope_key, COUNT(*) FROM memory_registry GROUP BY scope_key")
        }
        evidence = conn.execute("SELECT COUNT(*) FROM memory_evidence").fetchone()[0]
    return {
        "total": int(total), "by_kind": by_kind, "by_status": by_status,
        "by_scope": by_scope, "evidence": int(evidence),
    }


def set_status(entry_id: str, status: str, *, db_path: Optional[str | Path] = None) -> bool:
    """管理面禁用/恢复：只改注册表状态，不动源表（源表删除走各自入口）。"""
    if status not in STATUSES:
        return False
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE memory_registry SET status = ?, updated_at = ? WHERE id = ?",
            (status, time.time(), entry_id),
        )
        conn.commit()
        return cur.rowcount > 0


def set_status_by_source_ref(source_ref: str, status: str, *,
                             db_path: Optional[str | Path] = None) -> int:
    """按源引用同步状态（学习撤销/过期/被取代时注册表不残留 active）。"""
    if status not in STATUSES or not source_ref:
        return 0
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE memory_registry SET status = ?, updated_at = ? "
            "WHERE source_ref = ?", (status, time.time(), source_ref))
        conn.commit()
        return int(cur.rowcount or 0)


def delete_by_source_ref(source_ref: str, *, db_path: Optional[str | Path] = None) -> int:
    """源条目被彻底删除时同步删注册表行，避免列表留幽灵条目。"""
    if not source_ref:
        return 0
    with _connect(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM memory_registry WHERE source_ref = ?", (str(source_ref),))
        conn.commit()
        return int(cur.rowcount or 0)


def reassign_scope(
    from_scope: str, to_scope: str, *, db_path: Optional[str | Path] = None
) -> int:
    """转化继承：注册表归属整批改挂（与情节/策展同口径）。"""
    src, dst = normalize_scope(from_scope), normalize_scope(to_scope)
    if src == "global" or dst == "global" or src == dst:
        return 0
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE memory_registry SET scope_key = ?, updated_at = ? WHERE scope_key = ?",
            (dst, time.time(), src),
        )
        conn.commit()
        return int(cur.rowcount or 0)


def _sync_curated(db_path: Optional[str | Path]) -> int:
    from app.core import curated_memory as cm

    n = 0
    for e in cm.list_entries(include_inactive=True, db_path=db_path, scope_key=None):
        key = str(e.get("key") or "")
        kind = "decision" if any(w in key for w in ("决定", "拍板", "决策", "decision")) else "curated"
        register(
            kind=kind, scope_key=str(e.get("scope_key") or "global"),
            topic_key=key, title=key, excerpt=str(e.get("content") or ""),
            status=str(e.get("status") or "active"),
            source_type="curated_memory", source_ref=str(e["id"]),
            author_confirmed=str(e.get("source") or "") == "explicit",
            evidence_signal="explicit" if str(e.get("source") or "") == "explicit" else "",
            db_path=db_path,
        )
        n += 1
    return n


def _sync_preferences(db_path: Optional[str | Path], pref_db: Optional[str | Path]) -> int:
    """偏好记忆是作者级习惯，归属恒 global。源库不存在则跳过（不建空库）。"""
    if pref_db is None:
        try:
            from app.services.preference_memory.store import DB_PATH as _pref_path

            pref_db = _pref_path
        except Exception:  # noqa: BLE001
            return 0
    if not Path(pref_db).exists():
        return 0
    conn = sqlite3.connect(str(pref_db), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, key, value, source, confidence, confirmed, status "
            "FROM preference_memory"
        ).fetchall()
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    n = 0
    for r in rows:
        status = {"active": "active", "candidate": "candidate",
                  "revoked": "rejected", "expired": "expired"}.get(
                      str(r["status"]), "candidate")
        register(
            kind="preference", scope_key="global", topic_key=str(r["key"]),
            title=str(r["key"]), excerpt=f"{r['key']}={r['value']}",
            status=status, source_type="preference_memory",
            source_ref=str(r["id"]), confidence=float(r["confidence"] or 0),
            author_confirmed=bool(r["confirmed"]),
            evidence_signal="explicit" if r["confirmed"] else "",
            db_path=db_path,
        )
        n += 1
    return n


def _sync_episodes(db_path: Optional[str | Path], episodic_db: Optional[str | Path],
                   limit: int = 1000) -> int:
    """情节只登记高重要性/显式条目的引用与摘录，原文留在情节库。"""
    if episodic_db is None:
        try:
            from app.core.paths import episodic_memory_db_path

            episodic_db = episodic_memory_db_path()
        except Exception:  # noqa: BLE001
            return 0
    if not Path(episodic_db).exists():
        return 0
    conn = sqlite3.connect(str(episodic_db), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(episodes)")}
        if not cols:
            return 0
        scope_expr = "scope_key" if "scope_key" in cols else "'global'"
        rows = conn.execute(
            f"SELECT id, role, content, importance, tags, {scope_expr} AS scope_key "
            "FROM episodes WHERE importance >= 0.5 OR tags LIKE '%explicit_remember%' "
            "ORDER BY timestamp DESC LIMIT ?",
            (max(1, min(int(limit), 5000)),),
        ).fetchall()
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    n = 0
    for r in rows:
        explicit = "explicit_remember" in str(r["tags"] or "")
        register(
            kind="episodic", scope_key=str(r["scope_key"] or "global"),
            topic_key=str(r["role"] or ""), title=f"情节·{r['role']}",
            excerpt=str(r["content"] or ""), status="active",
            source_type="episodic_memory", source_ref=str(r["id"]),
            confidence=float(r["importance"] or 0),
            author_confirmed=explicit,
            evidence_signal="explicit" if explicit else "",
            db_path=db_path,
        )
        n += 1
    return n


def sync_from_sources(
    *,
    db_path: Optional[str | Path] = None,
    preference_db: Optional[str | Path] = None,
    episodic_db: Optional[str | Path] = None,
) -> dict[str, Any]:
    """全量幂等同步。单源失败不拖其他源，错误如实回在结果里。"""
    result: dict[str, Any] = {"curated": 0, "preference": 0, "episodic": 0, "errors": []}
    for name, fn in (
        ("curated", lambda: _sync_curated(db_path)),
        ("preference", lambda: _sync_preferences(db_path, preference_db)),
        ("episodic", lambda: _sync_episodes(db_path, episodic_db)),
    ):
        try:
            result[name] = int(fn())
        except Exception as exc:  # noqa: BLE001 - 同步是旁路
            result["errors"].append(f"{name}: {exc}")
            logger.debug("[memory_registry] 同步 %s 跳过: %s", name, exc)
    result["overview"] = overview(db_path=db_path)
    return result


def registry_enabled() -> bool:
    """功能开关：LZH_ARIS_P0=0 关闭 Aris P0 注入（回退旧召回），数据不删。"""
    import os

    return os.environ.get("LZH_ARIS_P0", "1") != "0"
