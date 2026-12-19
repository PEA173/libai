# -*- coding: utf-8 -*-
"""Aris P1 · 待确认学习（Learning Candidates）。

生效门槛（方案 §9.2）：
- 作者明确说记住 → 立即生效（写策展层 + 登记注册表，接口不可用时
  落候选表标 accepted 待集成，不静默丢）；
- 作者纠正旧记忆 → 立即 supersede 同 topic 旧条目；
- 同一偏好 3 个独立会话重复 → 自动生效（2026-12-19 用户拍板自适应，
  取消点头确认门；生效记录在「最近学会的」可撤销）；
- 项目偏好跨项目重复 → 自动晋升 global 生效，同样可撤销；
- 单次推断只观察（observing）并过期清理，不长期化；
- 敏感类别（健康/财务/身份属性）拒绝自动学习，只能作者主动填写/确认。
每条候选带证据链：来源/原话或差异摘录/scope/置信度/独立次数/最近验证。
证据只存必要摘录（截断），不复制整段对话；正文不进候选。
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
from typing import Any, Optional

logger = logging.getLogger(__name__)

STATUSES = ("observing", "pending", "accepted", "rejected", "expired", "superseded")
SIGNAL_TYPES = ("explicit", "correction", "repeated_choice", "outcome",
                "edit_diff", "inference")
PENDING_THRESHOLD = 3
INFERENCE_TTL_DAYS = 30.0
OBSERVING_TTL_DAYS = 90.0
AUTO_ACCEPT_TTL_DAYS = 180.0  # 自动生效（非亲口）到期转观察，不永久
REVIEW_AFTER_DAYS = 180.0  # 亲口生效久未验证只标复核，不自动删

SENSITIVE_CATEGORIES = {
    "health", "medical", "financial", "finance", "identity",
    "健康", "医疗", "财务", "金融", "身份", "身份属性",
}
_SENSITIVE_RE = re.compile(
    r"(疾病|诊断|用药|病史|抑郁|焦虑症|残疾|收入|工资|存款|债务|贷款|银行卡|"
    r"身份证|护照号|民族|宗教信仰|政治立场|性取向|婚姻状况|家庭住址|手机号)",
)


def is_sensitive(category: str, statement: str) -> bool:
    return (str(category or "").strip().lower() in SENSITIVE_CATEGORIES
            or bool(_SENSITIVE_RE.search(str(statement or ""))))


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
        CREATE TABLE IF NOT EXISTS learning_candidates (
            id TEXT PRIMARY KEY,
            topic_key TEXT NOT NULL,
            statement TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'preference',
            scope_key TEXT NOT NULL DEFAULT 'global',
            status TEXT NOT NULL DEFAULT 'observing',
            confidence REAL NOT NULL DEFAULT 0.3,
            occurrences INTEGER NOT NULL DEFAULT 1,
            sessions_json TEXT NOT NULL DEFAULT '[]',
            projects_json TEXT NOT NULL DEFAULT '[]',
            evidence_json TEXT NOT NULL DEFAULT '[]',
            supersedes_id TEXT NOT NULL DEFAULT '',
            promoted_from TEXT NOT NULL DEFAULT '',
            accepted_ref TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            last_verified_at REAL,
            expires_at REAL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_candidates_status "
        "ON learning_candidates(status, scope_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_candidates_topic "
        "ON learning_candidates(topic_key, scope_key)"
    )
    conn.commit()


def _norm_statement(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _row_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["sessions"] = json.loads(d.pop("sessions_json") or "[]")
    d["projects"] = json.loads(d.pop("projects_json") or "[]")
    d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
    return d


def _signal_of(candidate: dict[str, Any]) -> str:
    ev = candidate.get("evidence") or []
    return str((ev[-1] or {}).get("signal_type") or "") if ev else ""


def _sync_registry(candidate_id: str, status: str,
                   db_path: Optional[str | Path]) -> None:
    try:
        from app.core import memory_registry as reg
        reg.set_status_by_source_ref(candidate_id, status, db_path=db_path)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[learning_candidates] 注册表同步跳过: %s", exc)


def _apply_accepted(candidate: dict[str, Any],
                    db_path: Optional[str | Path],
                    signal: str = "") -> str:
    """生效落点：策展层+注册表，来源不抹平——亲口/纠正/手动接受才标
    explicit/author_confirmed；自动学到的标 learned 且策展带到期。"""
    sig = signal or _signal_of(candidate)
    author_driven = sig in ("explicit", "correction", "manual")
    ref = ""
    try:
        from app.core import curated_memory as cm
        ref = cm.remember(
            str(candidate["topic_key"]), str(candidate["statement"]),
            source="explicit" if author_driven else "learned",
            expires_at=None if author_driven else
            time.time() + AUTO_ACCEPT_TTL_DAYS * 86400,
            db_path=db_path, scope_key=str(candidate["scope_key"]),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[learning_candidates] 策展写入跳过: %s", exc)
    try:
        from app.core import memory_registry as reg
        reg.register(
            kind="preference", scope_key=str(candidate["scope_key"]),
            topic_key=str(candidate["topic_key"]),
            title=str(candidate["topic_key"]),
            excerpt=str(candidate["statement"]), status="active",
            source_type="learning_candidate", source_ref=str(candidate["id"]),
            confidence=float(candidate.get("confidence") or 0.5),
            author_confirmed=author_driven,
            evidence_signal=sig or "learned", db_path=db_path,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[learning_candidates] 注册表登记跳过: %s", exc)
    return ref


def _apply_and_store(candidate: dict[str, Any],
                     db_path: Optional[str | Path],
                     signal: str = "") -> dict[str, Any]:
    ref = _apply_accepted(candidate, db_path, signal=signal)
    if ref:
        with _connect(db_path) as conn:
            conn.execute(
                "UPDATE learning_candidates SET accepted_ref = ? WHERE id = ?",
                (ref, candidate["id"]))
            conn.commit()
        candidate["accepted_ref"] = ref
    return candidate


def observe_signal(
    *,
    topic_key: str,
    statement: str,
    signal_type: str = "inference",
    scope_key: str = "global",
    category: str = "preference",
    session_id: str = "",
    project_key: str = "",
    evidence: str = "",
    source: str = "",
    confidence: Optional[float] = None,
    supersedes_id: str = "",
    now: Optional[float] = None,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """喂一条学习信号，返回 {candidate, action}。
    action: accepted | superseded_and_accepted | pending | observing |
            promotion_pending | rejected_sensitive。"""
    now = float(now if now is not None else time.time())
    signal = signal_type if signal_type in SIGNAL_TYPES else "inference"
    topic = str(topic_key or "").strip()[:120] or "未命名偏好"
    text = str(statement or "").strip()[:500]
    try:
        from app.core.memory_scope import normalize_scope

        scope = normalize_scope(scope_key)
    except Exception:  # noqa: BLE001
        scope = str(scope_key or "global")
    project = str(project_key or (scope if scope != "global" else "")).strip()
    author_driven = signal in ("explicit", "correction")
    if is_sensitive(category, text) and not author_driven:
        # 敏感类别拒绝自动学习：只留脱敏审计行，不存原文
        cand_id = f"lc-{uuid.uuid4().hex[:12]}"
        with _connect(db_path) as conn:
            conn.execute(
                "INSERT INTO learning_candidates (id, topic_key, statement, category, "
                "scope_key, status, confidence, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'rejected', 0, ?, ?)",
                (cand_id, topic, "（敏感类别，拒绝自动学习，原文不存）",
                 str(category)[:40], scope, now, now),
            )
            conn.commit()
        return {"action": "rejected_sensitive",
                "candidate": get_candidate(cand_id, db_path=db_path)}

    ev = {
        "signal_type": signal, "source": str(source or "")[:120],
        "excerpt": str(evidence or text)[:200], "scope_key": scope,
        "session_id": str(session_id or "")[:80], "at": now,
    }
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM learning_candidates WHERE topic_key = ? AND scope_key = ? "
            "AND status IN ('observing', 'pending', 'accepted') ORDER BY updated_at DESC",
            (topic, scope),
        ).fetchall()
        same = next((r for r in rows
                     if _norm_statement(r["statement"]) == _norm_statement(text)), None)
        if author_driven:
            # 纠正/明确记住：同 topic 旧条目 supersede，新条目立即生效
            superseded_ids = []
            for r in rows:
                if same is None or r["id"] != same["id"]:
                    conn.execute(
                        "UPDATE learning_candidates SET status = 'superseded', "
                        "updated_at = ? WHERE id = ?", (now, r["id"]),
                    )
                    superseded_ids.append(str(r["id"]))
            if supersedes_id:
                conn.execute(
                    "UPDATE learning_candidates SET status = 'superseded', updated_at = ? "
                    "WHERE id = ?", (now, supersedes_id),
                )
            if same is not None:
                cand_id = str(same["id"])
                evidence_list = json.loads(same["evidence_json"] or "[]") + [ev]
                conn.execute(
                    "UPDATE learning_candidates SET status = 'accepted', confidence = 1.0, "
                    "evidence_json = ?, supersedes_id = ?, updated_at = ?, "
                    "last_verified_at = ?, expires_at = NULL WHERE id = ?",
                    (json.dumps(evidence_list[-20:], ensure_ascii=False),
                     supersedes_id, now, now, cand_id),
                )
            else:
                cand_id = f"lc-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO learning_candidates (id, topic_key, statement, category, "
                    "scope_key, status, confidence, occurrences, sessions_json, "
                    "projects_json, evidence_json, supersedes_id, created_at, updated_at, "
                    "last_verified_at) VALUES (?, ?, ?, ?, ?, 'accepted', 1.0, 1, ?, ?, ?, ?, ?, ?, ?)",
                    (cand_id, topic, text, str(category)[:40], scope,
                     json.dumps([session_id] if session_id else []),
                     json.dumps([project] if project else []),
                     json.dumps([ev], ensure_ascii=False), supersedes_id,
                     now, now, now),
                )
            conn.commit()
            for sid in superseded_ids:
                _sync_registry(sid, "superseded", db_path)
            candidate = _apply_and_store(
                get_candidate(cand_id, db_path=db_path), db_path,
                signal=signal)
            return {"action": "superseded_and_accepted" if signal == "correction"
                    else "accepted", "candidate": candidate}

        # 弱信号：证据累积，3 次独立会话才进待确认
        if same is not None:
            cand_id = str(same["id"])
            sessions = json.loads(same["sessions_json"] or "[]")
            projects = json.loads(same["projects_json"] or "[]")
            if session_id and session_id not in sessions:
                sessions.append(session_id)
            if project and project not in projects:
                projects.append(project)
            occurrences = max(len(sessions), int(same["occurrences"]))
            if session_id and len(sessions) > int(same["occurrences"]):
                occurrences = len(sessions)
            elif not session_id:
                occurrences = int(same["occurrences"]) + 1
            status = str(same["status"])
            just_accepted = False
            if status in ("observing", "pending") and occurrences >= PENDING_THRESHOLD:
                # 证据够了自动生效，不再等作者点头（可撤销、180天到期复核）
                status = "accepted"
                just_accepted = True
            if status == "accepted" and not just_accepted:
                conf = float(same["confidence"])  # 已生效不降置信
                expires = same["expires_at"]
            else:
                conf = confidence if confidence is not None else min(
                    0.9, 0.3 + 0.2 * (occurrences - 1))
                expires = (now + AUTO_ACCEPT_TTL_DAYS * 86400
                           if just_accepted else same["expires_at"])
            evidence_list = json.loads(same["evidence_json"] or "[]") + [ev]
            conn.execute(
                "UPDATE learning_candidates SET status = ?, confidence = ?, "
                "occurrences = ?, sessions_json = ?, projects_json = ?, "
                "evidence_json = ?, updated_at = ?, last_verified_at = ?, "
                "expires_at = ? WHERE id = ?",
                (status, float(conf), occurrences, json.dumps(sessions),
                 json.dumps(projects),
                 json.dumps(evidence_list[-20:], ensure_ascii=False),
                 now, now, expires, cand_id),
            )
            conn.commit()
        else:
            cand_id = f"lc-{uuid.uuid4().hex[:12]}"
            ttl = INFERENCE_TTL_DAYS if signal == "inference" else OBSERVING_TTL_DAYS
            conn.execute(
                "INSERT INTO learning_candidates (id, topic_key, statement, category, "
                "scope_key, status, confidence, occurrences, sessions_json, "
                "projects_json, evidence_json, created_at, updated_at, "
                "last_verified_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, 'observing', ?, 1, ?, ?, ?, ?, ?, ?, ?)",
                (cand_id, topic, text, str(category)[:40], scope,
                 float(confidence if confidence is not None else 0.3),
                 json.dumps([session_id] if session_id else []),
                 json.dumps([project] if project else []),
                 json.dumps([ev], ensure_ascii=False),
                 now, now, now, now + ttl * 86400),
            )
            conn.commit()
            status = "observing"
            just_accepted = False
        candidate = get_candidate(cand_id, db_path=db_path)
        if status == "accepted" and just_accepted:
            candidate = _apply_and_store(candidate, db_path, signal=signal)
        # 跨项目重复 → 自动晋升 global 生效（可撤销）
        promotion = _maybe_promotion(candidate, now=now, db_path=db_path)
        if promotion:
            return {"action": "promotion_accepted", "candidate": candidate,
                    "promotion": promotion}
        return {"action": "accepted_auto" if status == "accepted" else status,
                "candidate": candidate}


def _maybe_promotion(candidate: dict[str, Any], *, now: float,
                     db_path: Optional[str | Path]) -> Optional[dict[str, Any]]:
    """项目偏好在 ≥2 个不同项目重复成立 → 生成 global 待确认候选。"""
    if candidate["scope_key"] == "global":
        return None
    # 同 topic+statement 在其他 scope 的项目集合
    projects = set(candidate.get("projects") or [])
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT scope_key, projects_json, statement FROM learning_candidates "
            "WHERE topic_key = ? AND status IN ('observing', 'pending', 'accepted')",
            (candidate["topic_key"],),
        ).fetchall()
    for r in rows:
        if _norm_statement(r["statement"]) != _norm_statement(candidate["statement"]):
            continue
        projects.update(json.loads(r["projects_json"] or "[]"))
        if r["scope_key"] != "global":
            projects.add(str(r["scope_key"]))
    if len([p for p in projects if p]) < 2:
        return None
    existing = None
    with _connect(db_path) as conn:
        for r in conn.execute(
            "SELECT * FROM learning_candidates WHERE topic_key = ? AND scope_key = 'global' "
            "AND status IN ('pending', 'accepted')", (candidate["topic_key"],),
        ).fetchall():
            if _norm_statement(r["statement"]) == _norm_statement(candidate["statement"]):
                existing = _row_dict(r)
                break
        if existing:
            return existing
        cand_id = f"lc-{uuid.uuid4().hex[:12]}"
        conn.execute(
            "INSERT INTO learning_candidates (id, topic_key, statement, category, "
            "scope_key, status, confidence, occurrences, projects_json, evidence_json, "
            "promoted_from, created_at, updated_at, last_verified_at) "
            "VALUES (?, ?, ?, ?, 'global', 'accepted', ?, ?, ?, ?, ?, ?, ?, ?)",
            (cand_id, candidate["topic_key"], candidate["statement"],
             candidate["category"], float(candidate["confidence"]),
             int(candidate["occurrences"]), json.dumps(sorted(projects)),
             json.dumps(candidate.get("evidence") or [], ensure_ascii=False),
             str(candidate["id"]), now, now, now),
        )
        conn.commit()
    # 晋升 global 真生效：落策展+注册表，不只候选表标 accepted
    return _apply_and_store(get_candidate(cand_id, db_path=db_path), db_path)


def request_promotion(candidate_id: str, *, author_confirmed: bool = False,
                      now: Optional[float] = None,
                      db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """申请晋升 global：跨项目重复或作者确认才生成待确认候选。"""
    now = float(now if now is not None else time.time())
    candidate = get_candidate(candidate_id, db_path=db_path)
    if candidate is None:
        return {"ok": False, "error": "not_found"}
    if candidate["scope_key"] == "global":
        return {"ok": False, "error": "already_global", "candidate": candidate}
    promotion = _maybe_promotion(candidate, now=now, db_path=db_path)
    if promotion:
        return {"ok": True, "promotion": promotion}
    if not author_confirmed:
        return {"ok": False, "error": "needs_cross_project_or_confirmation",
                "candidate": candidate}
    cand_id = f"lc-{uuid.uuid4().hex[:12]}"
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO learning_candidates (id, topic_key, statement, category, "
            "scope_key, status, confidence, occurrences, projects_json, evidence_json, "
            "promoted_from, created_at, updated_at, last_verified_at) "
            "VALUES (?, ?, ?, ?, 'global', 'accepted', ?, ?, ?, ?, ?, ?, ?, ?)",
            (cand_id, candidate["topic_key"], candidate["statement"],
             candidate["category"], float(candidate["confidence"]),
             int(candidate["occurrences"]),
             json.dumps(candidate.get("projects") or []),
             json.dumps(candidate.get("evidence") or [], ensure_ascii=False),
             candidate_id, now, now, now),
        )
        conn.commit()
    return {"ok": True, "promotion": _apply_and_store(
        get_candidate(cand_id, db_path=db_path), db_path, signal="manual")}


def get_candidate(candidate_id: str, *,
                  db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM learning_candidates WHERE id = ?", (candidate_id,)
        ).fetchone()
    return _row_dict(row) if row else None


def auto_accept_pending(*, db_path: Optional[str | Path] = None) -> int:
    """旧待确认存量按新规自动处理：证据够（≥阈值或晋升候选）自动
    生效，不足的退回 observing 继续累积，不丢。返回自动生效条数。"""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, occurrences, promoted_from FROM learning_candidates "
            "WHERE status = 'pending'").fetchall()
    done = 0
    for r in rows:
        if int(r["occurrences"]) >= PENDING_THRESHOLD or r["promoted_from"]:
            if accept_candidate(str(r["id"]), db_path=db_path).get("ok"):
                done += 1
        else:
            with _connect(db_path) as conn:
                conn.execute(
                    "UPDATE learning_candidates SET status = 'observing' "
                    "WHERE id = ?", (r["id"],))
                conn.commit()
    return done


def list_candidates(*, status: str = "", scope_key: str = "", limit: int = 100,
                    db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    auto_accept_pending(db_path=db_path)
    clauses, params = [], []
    if status in STATUSES:
        clauses.append("status = ?")
        params.append(status)
    if scope_key:
        clauses.append("scope_key = ?")
        params.append(scope_key)
    where = " AND ".join(clauses) if clauses else "1=1"
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM learning_candidates WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ?",
            (*params, max(1, min(int(limit), 500))),
        ).fetchall()
    now = time.time()
    out = []
    for r in rows:
        d = _row_dict(r)
        lv = d.get("last_verified_at") or d.get("updated_at") or now
        d["needs_review"] = bool(
            d["status"] == "accepted"
            and now - float(lv) > REVIEW_AFTER_DAYS * 86400)
        out.append(d)
    out.sort(key=lambda d: (not d["needs_review"],))
    return out


def accept_candidate(candidate_id: str, *, now: Optional[float] = None,
                     db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """作者确认接受：标 accepted 并写策展/注册表（失败则待集成，不丢）。"""
    now = float(now if now is not None else time.time())
    candidate = get_candidate(candidate_id, db_path=db_path)
    if candidate is None:
        return {"ok": False, "error": "not_found"}
    if candidate["status"] in ("rejected", "expired", "superseded"):
        return {"ok": False, "error": f"status_{candidate['status']}",
                "candidate": candidate}
    with _connect(db_path) as conn:
        old_ids = [str(r["id"]) for r in conn.execute(
            "SELECT id FROM learning_candidates WHERE topic_key = ? "
            "AND scope_key = ? AND id != ? AND status IN ('pending','accepted')",
            (candidate["topic_key"], candidate["scope_key"], candidate_id))]
        # 同 topic 同 scope 其他生效/待确认条目 supersede
        conn.execute(
            "UPDATE learning_candidates SET status = 'superseded', updated_at = ? "
            "WHERE topic_key = ? AND scope_key = ? AND id != ? "
            "AND status IN ('pending', 'accepted')",
            (now, candidate["topic_key"], candidate["scope_key"], candidate_id),
        )
        conn.execute(
            "UPDATE learning_candidates SET status = 'accepted', confidence = 1.0, "
            "updated_at = ?, last_verified_at = ?, expires_at = NULL WHERE id = ?",
            (now, now, candidate_id),
        )
        conn.commit()
    for oid in old_ids:
        _sync_registry(oid, "superseded", db_path)
    candidate = _apply_and_store(
        get_candidate(candidate_id, db_path=db_path), db_path, signal="manual")
    return {"ok": True, "candidate": candidate}


def reject_candidate(candidate_id: str, *, now: Optional[float] = None,
                     db_path: Optional[str | Path] = None) -> dict[str, Any]:
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE learning_candidates SET status = 'rejected', updated_at = ? "
            "WHERE id = ? AND status IN ('observing', 'pending', 'accepted')",
            (now, candidate_id),
        )
        conn.commit()
        ok = cur.rowcount > 0
    candidate = get_candidate(candidate_id, db_path=db_path)
    if ok:
        _sync_registry(candidate_id, "rejected", db_path)
    if ok and candidate and candidate.get("accepted_ref"):
        # 撤销已生效学习：策展层对应条目一并删除，不再注入
        try:
            from app.core import curated_memory as cm

            cm.delete_entry(str(candidate["accepted_ref"]), db_path=db_path)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[learning_candidates] 撤销策展条目跳过: %s", exc)
    return {"ok": ok, "candidate": candidate}


def expire_candidates(*, now: Optional[float] = None,
                      db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """过期清理：observing 到期标 expired；自动生效到期转回 observing
    并撤策展/注册表（可再累积证据重新生效，不静默删记录）。"""
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        stale_accepted = conn.execute(
            "SELECT id, accepted_ref FROM learning_candidates "
            "WHERE status = 'accepted' AND expires_at IS NOT NULL "
            "AND expires_at < ?", (now,)).fetchall()
        cur = conn.execute(
            "UPDATE learning_candidates SET status = 'expired', updated_at = ? "
            "WHERE status = 'observing' AND expires_at IS NOT NULL AND expires_at < ?",
            (now, now),
        )
        expired = int(cur.rowcount or 0)
        for r in stale_accepted:
            conn.execute(
                "UPDATE learning_candidates SET status = 'observing', "
                "accepted_ref = '', updated_at = ?, expires_at = ? WHERE id = ?",
                (now, now + OBSERVING_TTL_DAYS * 86400, r["id"]))
        conn.commit()
    for r in stale_accepted:
        if r["accepted_ref"]:
            try:
                from app.core import curated_memory as cm
                cm.delete_entry(str(r["accepted_ref"]), db_path=db_path)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[learning_candidates] 过期撤策展跳过: %s", exc)
        _sync_registry(str(r["id"]), "candidate", db_path)
    return {"expired": expired, "accepted_expired": len(stale_accepted)}


def statement_hash(statement: str) -> str:
    return hashlib.sha256(_norm_statement(statement).encode("utf-8")).hexdigest()[:16]
