# -*- coding: utf-8 -*-
"""Aris P5 · 每日巩固（Memory Consolidation）。

目标（方案 §9.1/§P5）：让系统越用越准，而不是越记越多。每日（可手动
触发，也可被调度器调用）对 P0 记忆注册表做四件事：

1. 合并重复：同 scope 同 topic、文本近似的 active 条目保留一条
   （作者确认 > 置信度 > 更新时间 > 信息量），其余标 superseded；
2. 冲突处理：同 scope 同 topic 但语义对立（否定不对称 / 反义词对）
   只生成「新条目取代旧条目」建议并标记，不自动改状态，等作者裁决；
3. 过期失效：TTL 到期标 expired。TTL 来源按优先级：注入的
   expiry_lookup 回调 > 策展源表 curated_memory.expires_at（注册表本身
   无 expires_at 列）> candidate/hypothesis 的陈旧 TTL（默认 30 天，
   可配；active 事实绝不因「老」被自动过期）；
4. 碎片整理：同 scope 同 topic 的 active 碎片 >=3 条时聚合生成一条
   主题记忆（source_type=consolidation_topic），正文只拼接已有碎片
   原文并附来源列表，不凭空补事实；碎片本身保留作证据不删除。

纪律：只整理已有证据；hypothesis/candidate 不参与合并与主题聚合
（未确认不作事实）；敏感摘录（注册表占位文本）跳过；幂等——重复跑
不重复合并/不重复建主题/不重复报新冲突，报告落表可查。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

MERGE_SIMILARITY = 0.85
TOPIC_MIN_FRAGMENTS = 3
STALE_CANDIDATE_TTL_DAYS = 30.0
_SENSITIVE_PLACEHOLDER = "含敏感字段"
_NEGATIONS = ("不要", "禁止", "不得", "不能", "不许", "拒绝", "never", "not ", "no ")
_ANTONYM_PAIRS = (
    ("开启", "关闭"), ("允许", "禁止"), ("启用", "禁用"),
    ("要", "不要"), ("喜欢", "讨厌"), ("保留", "删除"),
)
_PUNCT_RE = re.compile(
    r"[\s，。！？、；：·…—\-_=+*/\\|()（）【】\[\]{}<>《》\"'“”‘’`~!?,.;:]+")

# expiry_lookup(record) -> Optional[float]（epoch 秒）；None 表示无显式 TTL。
ExpiryLookup = Callable[[dict[str, Any]], Optional[float]]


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
        CREATE TABLE IF NOT EXISTS memory_consolidation_reports (
            id TEXT PRIMARY KEY,
            run_at REAL NOT NULL,
            trigger TEXT NOT NULL DEFAULT 'manual',
            counts_json TEXT NOT NULL DEFAULT '{}',
            details_json TEXT NOT NULL DEFAULT '{}'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_consolidation_links (
            id TEXT PRIMARY KEY,
            action TEXT NOT NULL,
            keeper_id TEXT NOT NULL DEFAULT '',
            member_id TEXT NOT NULL DEFAULT '',
            scope_key TEXT NOT NULL DEFAULT '',
            topic_key TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            UNIQUE(action, keeper_id, member_id)
        )
        """
    )
    conn.commit()


def _normalize(text: Any) -> str:
    return _PUNCT_RE.sub("", str(text or "").lower())


def _tokens(text: str) -> set[str]:
    """CJK 用字 bigram、拉丁用词，混合文本都能算 Jaccard。"""
    norm = _normalize(text)
    toks = set(re.findall(r"[a-z0-9]+", norm))
    cjk = re.sub(r"[a-z0-9]+", "", norm)
    toks.update(cjk[i:i + 2] for i in range(len(cjk) - 1))
    if len(cjk) == 1:
        toks.add(cjk)
    return toks


def text_similarity(a: str, b: str) -> float:
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return min(len(na), len(nb)) / max(len(na), len(nb))
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _load_records(db_path: Optional[str | Path]) -> list[dict[str, Any]]:
    """全量读注册表（list_records 上限 500，巩固需全量；表不存在回退空）。"""
    with _connect(db_path) as conn:
        try:
            rows = conn.execute("SELECT * FROM memory_registry").fetchall()
        except sqlite3.Error:
            return []
    return [dict(r) for r in rows]


def _curated_expiry_map(db_path: Optional[str | Path]) -> dict[str, float]:
    """策展源表的 expires_at（注册表未复制该列，巩固时回源表查）。"""
    with _connect(db_path) as conn:
        try:
            rows = conn.execute(
                "SELECT id, expires_at FROM curated_memory "
                "WHERE expires_at IS NOT NULL"
            ).fetchall()
        except sqlite3.Error:
            return {}
    return {str(r[0]): float(r[1]) for r in rows}


def _record_link(conn: sqlite3.Connection, action: str, keeper_id: str,
                 member_id: str, scope: str, topic: str, detail: str,
                 now: float) -> bool:
    """幂等记一条巩固动作；返回是否首次记录。"""
    cur = conn.execute(
        "INSERT OR IGNORE INTO memory_consolidation_links "
        "(id, action, keeper_id, member_id, scope_key, topic_key, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (f"cl-{uuid.uuid4().hex[:12]}", action, keeper_id, member_id,
         scope, topic, detail[:500], now),
    )
    return cur.rowcount > 0


def _keeper_rank(r: dict[str, Any]) -> tuple:
    return (
        1 if r.get("author_confirmed") else 0,
        float(r.get("confidence") or 0),
        float(r.get("updated_at") or 0),
        len(str(r.get("excerpt") or "")),
    )


def _is_sensitive(r: dict[str, Any]) -> bool:
    return _SENSITIVE_PLACEHOLDER in str(r.get("excerpt") or "")


def _conflict_reason(a: str, b: str) -> str:
    la, lb = a.lower(), b.lower()
    neg_a = any(w in la for w in _NEGATIONS)
    neg_b = any(w in lb for w in _NEGATIONS)
    if neg_a != neg_b and text_similarity(a, b) >= 0.3:
        return "否定不对称：一条肯定、一条否定同一主题"
    for x, y in _ANTONYM_PAIRS:
        if (x in a and y in b) or (y in a and x in b):
            if text_similarity(a, b) >= 0.2:
                return f"反义对立：{x} / {y}"
    return ""


def run_daily_consolidation(
    *,
    trigger: str = "manual",
    now: Optional[float] = None,
    db_path: Optional[str | Path] = None,
    expiry_lookup: Optional[ExpiryLookup] = None,
    stale_ttl_days: float = STALE_CANDIDATE_TTL_DAYS,
    merge_similarity: float = MERGE_SIMILARITY,
    topic_min_fragments: int = TOPIC_MIN_FRAGMENTS,
) -> dict[str, Any]:
    """跑一轮巩固并落报告。手动触发与调度调用共用此入口，幂等。

    返回报告 dict：{id, run_at, trigger, counts, details}。
    counts: scanned/merged/conflicts/conflicts_new/expired/topics_created/
    topics_refreshed/skipped_sensitive。
    """
    from app.core import memory_registry as reg

    ts = float(now if now is not None else time.time())
    records = _load_records(db_path)
    curated_expiry = _curated_expiry_map(db_path)
    details: dict[str, Any] = {
        "merged": [], "conflicts": [], "expired": [], "topics": [],
    }
    counts = {
        "scanned": len(records), "merged": 0, "conflicts": 0,
        "conflicts_new": 0, "expired": 0, "topics_created": 0,
        "topics_refreshed": 0, "skipped_sensitive": 0,
    }

    # ---- 1. 过期失效（先过期，后合并，避免拿将死条目当 keeper）----
    alive: list[dict[str, Any]] = []
    for r in records:
        status = str(r.get("status") or "")
        if status not in ("active", "candidate", "hypothesis"):
            continue
        expires_at: Optional[float] = None
        reason = ""
        if expiry_lookup is not None:
            try:
                expires_at = expiry_lookup(r)
            except Exception:  # noqa: BLE001 - 回调失败不拖巩固
                expires_at = None
            if expires_at is not None:
                reason = "注入 TTL 到期"
        if expires_at is None and str(r.get("source_type")) == "curated_memory":
            expires_at = curated_expiry.get(str(r.get("source_ref") or ""))
            if expires_at is not None:
                reason = "策展源表 expires_at 到期"
        if expires_at is None and status in ("candidate", "hypothesis"):
            base = float(r.get("updated_at") or r.get("created_at") or ts)
            expires_at = base + float(stale_ttl_days) * 86400.0
            reason = f"{status} 陈旧超过 {stale_ttl_days:g} 天未确认"
        if expires_at is not None and expires_at <= ts:
            if reg.set_status(str(r["id"]), "expired", db_path=db_path):
                counts["expired"] += 1
                details["expired"].append({
                    "id": r["id"], "scope_key": r.get("scope_key"),
                    "topic_key": r.get("topic_key"), "reason": reason,
                    "expires_at": expires_at,
                })
                with _connect(db_path) as conn:
                    _record_link(conn, "expire", "", str(r["id"]),
                                 str(r.get("scope_key") or ""),
                                 str(r.get("topic_key") or ""), reason, ts)
                    conn.commit()
            continue
        alive.append(r)

    # ---- 2. 合并重复 + 冲突标记（只看 active 事实）----
    active = [r for r in alive if str(r.get("status")) == "active"
              and str(r.get("source_type")) != "consolidation_topic"]
    facts: list[dict[str, Any]] = []
    for r in active:
        if _is_sensitive(r):
            counts["skipped_sensitive"] += 1
        else:
            facts.append(r)

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in facts:
        key = (str(r.get("scope_key") or "global"),
               _normalize(r.get("topic_key") or r.get("title") or ""))
        if key[1]:
            groups.setdefault(key, []).append(r)

    superseded_ids: set[str] = set()
    for (scope, _topic_norm), group in groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=_keeper_rank, reverse=True)
        keepers: list[dict[str, Any]] = []
        for r in ordered:
            merged_into = None
            for keeper in keepers:
                sim = text_similarity(str(r.get("excerpt") or ""),
                                      str(keeper.get("excerpt") or ""))
                if sim >= merge_similarity:
                    merged_into = (keeper, sim)
                    break
            if merged_into is None:
                keepers.append(r)
                continue
            keeper, sim = merged_into
            if reg.set_status(str(r["id"]), "superseded", db_path=db_path):
                superseded_ids.add(str(r["id"]))
                counts["merged"] += 1
                details["merged"].append({
                    "keeper_id": keeper["id"], "merged_id": r["id"],
                    "scope_key": scope, "topic_key": r.get("topic_key"),
                    "similarity": round(sim, 3),
                })
                with _connect(db_path) as conn:
                    _record_link(conn, "merge", str(keeper["id"]), str(r["id"]),
                                 scope, str(r.get("topic_key") or ""),
                                 f"近似文本合并 similarity={sim:.3f}", ts)
                    conn.commit()
        # 冲突：在保留下来的 keeper 之间查对立，只建议不自动取代
        for i in range(len(keepers)):
            for j in range(i + 1, len(keepers)):
                a, b = keepers[i], keepers[j]
                reason = _conflict_reason(str(a.get("excerpt") or ""),
                                          str(b.get("excerpt") or ""))
                if not reason:
                    continue
                newer, older = (a, b) if float(a.get("updated_at") or 0) >= \
                    float(b.get("updated_at") or 0) else (b, a)
                with _connect(db_path) as conn:
                    is_new = _record_link(
                        conn, "conflict_suggestion", str(newer["id"]),
                        str(older["id"]), scope,
                        str(newer.get("topic_key") or ""),
                        f"{reason}；建议新条目 {newer['id']} 取代旧条目 "
                        f"{older['id']}（待作者裁决，未自动改状态）", ts)
                    conn.commit()
                counts["conflicts"] += 1
                if is_new:
                    counts["conflicts_new"] += 1
                details["conflicts"].append({
                    "scope_key": scope, "topic_key": newer.get("topic_key"),
                    "newer_id": newer["id"], "older_id": older["id"],
                    "reason": reason, "suggestion": "newer_supersedes_older",
                    "is_new": is_new,
                })

    # ---- 3. 碎片整理成主题记忆（只拼已有原文 + 来源列表）----
    remaining = [r for r in facts if str(r["id"]) not in superseded_ids]
    topic_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in remaining:
        topic = str(r.get("topic_key") or "").strip()
        if topic:
            topic_groups.setdefault(
                (str(r.get("scope_key") or "global"), topic), []).append(r)
    for (scope, topic), frags in sorted(topic_groups.items()):
        if len(frags) < max(2, int(topic_min_fragments)):
            continue
        frags = sorted(frags, key=lambda r: float(r.get("updated_at") or 0))
        member_ids = [str(r["id"]) for r in frags]
        digest = hashlib.sha256(
            "|".join(sorted(member_ids)).encode("utf-8")).hexdigest()[:12]
        source_ref = f"{scope}:{topic}:{digest}"
        excerpt = "；".join(
            str(r.get("excerpt") or "").strip() for r in frags
            if str(r.get("excerpt") or "").strip())
        before = {str(r["id"]) for r in records
                  if str(r.get("source_type")) == "consolidation_topic"
                  and str(r.get("source_ref")) == source_ref}
        topic_id = reg.register(
            kind="curated", scope_key=scope, topic_key=topic,
            title=f"主题·{topic}", excerpt=excerpt, status="active",
            source_type="consolidation_topic", source_ref=source_ref,
            confidence=min(float(r.get("confidence") or 0) for r in frags),
            author_confirmed=all(bool(r.get("author_confirmed")) for r in frags),
            evidence_signal="consolidation", db_path=db_path,
        )
        created = topic_id not in before
        if created:
            counts["topics_created"] += 1
        else:
            counts["topics_refreshed"] += 1
        # 同 scope+topic 的旧主题条目（成员集已变）标 superseded，避免双份主题
        for r in records:
            if (str(r.get("source_type")) == "consolidation_topic"
                    and str(r.get("scope_key")) == scope
                    and str(r.get("topic_key")) == topic
                    and str(r["id"]) != topic_id
                    and str(r.get("status")) == "active"):
                reg.set_status(str(r["id"]), "superseded", db_path=db_path)
        with _connect(db_path) as conn:
            for mid in member_ids:
                _record_link(conn, "topic_member", topic_id, mid, scope, topic,
                             "主题记忆来源碎片", ts)
            conn.commit()
        details["topics"].append({
            "topic_id": topic_id, "scope_key": scope, "topic_key": topic,
            "source_ids": member_ids, "created": created,
        })

    report = {
        "id": f"cr-{uuid.uuid4().hex[:12]}", "run_at": ts,
        "trigger": trigger or "manual", "counts": counts, "details": details,
    }
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO memory_consolidation_reports "
            "(id, run_at, trigger, counts_json, details_json) VALUES (?, ?, ?, ?, ?)",
            (report["id"], ts, report["trigger"],
             json.dumps(counts, ensure_ascii=False),
             json.dumps(details, ensure_ascii=False)),
        )
        conn.commit()
    logger.info("[memory_consolidation] %s counts=%s", report["id"], counts)
    return report


def run_scheduled_consolidation(
    *, db_path: Optional[str | Path] = None, **kwargs: Any
) -> dict[str, Any]:
    """调度器入口（每日巩固）：与手动触发同一实现，trigger 标 scheduled。"""
    return run_daily_consolidation(trigger="scheduled", db_path=db_path, **kwargs)


def list_reports(*, limit: int = 20,
                 db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM memory_consolidation_reports "
            "ORDER BY run_at DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    return [_report_row(r) for r in rows]


def get_report(report_id: str,
               *, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM memory_consolidation_reports WHERE id = ?",
            (report_id,),
        ).fetchone()
    return _report_row(row) if row else None


def _report_row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    for src, dst in (("counts_json", "counts"), ("details_json", "details")):
        try:
            out[dst] = json.loads(out.pop(src) or "{}")
        except (ValueError, TypeError):
            out[dst] = {}
    return out


def unresolved_conflicts(
    *, db_path: Optional[str | Path] = None
) -> list[dict[str, Any]]:
    """仍未裁决的冲突建议（两条都还 active 才算未决）。"""
    records = {str(r["id"]): r for r in _load_records(db_path)}
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM memory_consolidation_links "
            "WHERE action = 'conflict_suggestion' ORDER BY created_at DESC"
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        newer = records.get(str(d["keeper_id"])) or {}
        older = records.get(str(d["member_id"])) or {}
        if newer.get("status") == "active" and older.get("status") == "active":
            out.append(d)
    return out
