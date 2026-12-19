# -*- coding: utf-8 -*-
"""Aris P5 · 缺口检测与补全假设（Memory Completion）。

方案 §9.5：系统维护缺口清单（作者档案缺项、胶囊五段暂无记录、实体
缺别名/状态、伏笔无回收窗口、记忆无来源）；先查已有数据，查不到才
生成假设；假设标 hypothesis 并带依据与置信度，**作者确认前不作事实
召回**；只在合适时机问少量高价值问题。

纪律：
- 数据经可注入的 provider 回调进来（协议见下方类型别名），不硬依赖
  P1 人设/作者档案、P2 长篇账本等未落地模块；provider 缺失的缺口
  类型明示 skipped，不猜数据。胶囊与注册表两类有 P0 默认 provider。
- 假设只在缺口自带依据（hint/evidence）时生成，没有依据只提问、
  不编造补全内容。敏感字段（健康/政治/宗教等）不自动学：不生成
  假设、不进高价值问题，只能作者主动填写。
- 接受假设才转正式条目（写 P0 注册表，author_confirmed=True）；
  接受前假设只存在本模块的 memory_hypotheses 表，召回面不可见。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# provider 协议（全部可选，返回普通 dict/list，不绑定具体模块）：
#   author_profile_provider() -> dict 字段名 -> 值（空/None/'' 视为缺口；
#       值也可以是 {"value":..., "hint":..., "basis":...}）
#   capsules_provider() -> list[{"scope_key", "sections": {段key: [行...]}}]
#   entities_provider() -> list[{"id"/"name", "aliases": [...], "status"/"state",
#       "scope_key"?, "suggested_aliases"?, "basis"?}]
#   foreshadows_provider() -> list[{"id"/"title", "payoff_window"/"recycle_window",
#       "scope_key"?, "suggested_window"?, "basis"?}]
#   memories_provider() -> list[注册表式 dict]（source_type/source_ref 可空）
Provider = Callable[[], Any]

AUTHOR_PROFILE_FIELDS = (
    "称呼", "写作目标", "主力平台", "题材偏好", "禁忌", "工作方式",
    "汇报方式", "更新节奏",
)
CAPSULE_SECTIONS = (
    ("goal", "当前目标"), ("decided", "已拍板"), ("rejected", "否掉方案及原因"),
    ("open", "未决问题"), ("next", "下一步"),
)
SENSITIVE_FIELDS = (
    "健康", "疾病", "政治", "宗教", "信仰", "民族", "收入", "财务",
    "身份证", "住址", "电话", "性取向", "health", "politics", "religion",
)
# 缺口价值分：越影响后续创作/召回越高；提问按此排序限量。
_GAP_VALUE = {
    "author_profile_empty": 80,
    "capsule_section_empty": 70,
    "foreshadow_no_window": 75,
    "entity_no_status": 65,
    "entity_no_alias": 55,
    "memory_no_source": 45,
}
_QUESTION_TEMPLATES = {
    "author_profile_empty": "作者档案「{subject}」还空着，你希望我按什么口径记？",
    "capsule_section_empty": "{scope} 胶囊「{subject}」暂无记录，这一段现在是什么？",
    "foreshadow_no_window": "伏笔「{subject}」还没有回收窗口，计划在哪个章节区间回收？",
    "entity_no_status": "实体「{subject}」当前状态是什么（存活/位置/阵营等）？",
    "entity_no_alias": "实体「{subject}」还有常用别名或称呼吗？有的话我登记上，免得认错人。",
    "memory_no_source": "记忆「{subject}」没有来源登记，这条还作数吗？来源是什么？",
}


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
        CREATE TABLE IF NOT EXISTS memory_hypotheses (
            id TEXT PRIMARY KEY,
            gap_id TEXT NOT NULL DEFAULT '',
            gap_type TEXT NOT NULL DEFAULT '',
            scope_key TEXT NOT NULL DEFAULT 'global',
            topic_key TEXT NOT NULL DEFAULT '',
            statement TEXT NOT NULL,
            basis_json TEXT NOT NULL DEFAULT '[]',
            confidence REAL NOT NULL DEFAULT 0.5,
            status TEXT NOT NULL DEFAULT 'pending',
            accepted_ref TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(gap_id, statement)
        )
        """
    )
    conn.commit()


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, dict):
        return _is_empty(value.get("value"))
    if isinstance(value, (list, tuple, set)):
        return len(value) == 0 or all(_is_empty(v) for v in value)
    return str(value).strip() in ("", "暂无记录", "未知", "待定")


def _is_sensitive(subject: str) -> bool:
    low = subject.lower()
    return any(w in low for w in SENSITIVE_FIELDS)


def _gap(gap_type: str, scope: str, subject: str, detail: str,
         hint: str = "", basis: Optional[list] = None) -> dict[str, Any]:
    digest = hashlib.sha256(
        f"{gap_type}|{scope}|{subject}".encode("utf-8")).hexdigest()[:12]
    sensitive = _is_sensitive(subject)
    return {
        "id": f"gap-{digest}",
        "type": gap_type,
        "scope_key": scope or "global",
        "subject": subject,
        "detail": detail,
        "value": 0 if sensitive else _GAP_VALUE.get(gap_type, 40),
        "sensitive": sensitive,
        "hint": "" if sensitive else str(hint or "").strip(),
        "basis": [] if sensitive else list(basis or []),
    }


def _default_capsules(db_path: Optional[str | Path]) -> list[dict[str, Any]]:
    from app.core import memory_capsule as cap

    return cap.list_capsules(db_path=db_path)


def _default_memories(db_path: Optional[str | Path]) -> list[dict[str, Any]]:
    from app.core import memory_registry as reg

    return reg.list_records(limit=500, db_path=db_path)


def detect_gaps(
    *,
    author_profile_provider: Optional[Provider] = None,
    capsules_provider: Optional[Provider] = None,
    entities_provider: Optional[Provider] = None,
    foreshadows_provider: Optional[Provider] = None,
    memories_provider: Optional[Provider] = None,
    profile_fields: tuple[str, ...] = AUTHOR_PROFILE_FIELDS,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """检测缺口。provider 缺失的类型进 skipped 明示，不猜。

    胶囊/记忆两类 provider 为 None 时用 P0 默认实现；作者档案/实体/
    伏笔属 P1/P2，未注入即 skipped（等协调者接线）。
    返回 {gaps（按价值降序）, counts, skipped}。
    """
    gaps: list[dict[str, Any]] = []
    skipped: list[str] = []

    if author_profile_provider is None:
        skipped.append("author_profile（未注入 provider，P1 接线后启用）")
    else:
        profile = author_profile_provider() or {}
        for field in profile_fields:
            raw = profile.get(field)
            if _is_empty(raw):
                hint, basis = "", []
                if isinstance(raw, dict):
                    hint = str(raw.get("hint") or "")
                    basis = list(raw.get("basis") or [])
                gaps.append(_gap(
                    "author_profile_empty", "global", field,
                    f"作者档案字段「{field}」为空", hint=hint, basis=basis))

    caps_fn = capsules_provider or (lambda: _default_capsules(db_path))
    try:
        capsules = caps_fn() or []
    except Exception as exc:  # noqa: BLE001
        capsules = []
        skipped.append(f"capsules（provider 失败: {exc}）")
    for capsule in capsules:
        scope = str(capsule.get("scope_key") or "global")
        sections = capsule.get("sections") or {}
        for key, label in CAPSULE_SECTIONS:
            if _is_empty(sections.get(key)):
                gaps.append(_gap(
                    "capsule_section_empty", scope, label,
                    f"{scope} 胶囊「{label}」段暂无记录"))

    if entities_provider is None:
        skipped.append("entities（未注入 provider，P2 接线后启用）")
    else:
        for ent in entities_provider() or []:
            name = str(ent.get("name") or ent.get("id") or "").strip()
            if not name:
                continue
            scope = str(ent.get("scope_key") or "global")
            basis = list(ent.get("basis") or [])
            if _is_empty(ent.get("aliases")):
                suggested = ent.get("suggested_aliases") or []
                hint = ("、".join(str(s) for s in suggested)
                        if suggested else "")
                gaps.append(_gap(
                    "entity_no_alias", scope, name,
                    f"实体「{name}」缺别名", hint=hint, basis=basis))
            if _is_empty(ent.get("status") or ent.get("state")):
                gaps.append(_gap(
                    "entity_no_status", scope, name,
                    f"实体「{name}」缺当前状态",
                    hint=str(ent.get("suggested_status") or ""), basis=basis))

    if foreshadows_provider is None:
        skipped.append("foreshadows（未注入 provider，P2 接线后启用）")
    else:
        for fs in foreshadows_provider() or []:
            title = str(fs.get("title") or fs.get("id") or "").strip()
            if not title:
                continue
            window = fs.get("payoff_window") or fs.get("recycle_window")
            if _is_empty(window):
                gaps.append(_gap(
                    "foreshadow_no_window",
                    str(fs.get("scope_key") or "global"), title,
                    f"伏笔「{title}」无回收窗口",
                    hint=str(fs.get("suggested_window") or ""),
                    basis=list(fs.get("basis") or [])))

    mem_fn = memories_provider or (lambda: _default_memories(db_path))
    try:
        memories = mem_fn() or []
    except Exception as exc:  # noqa: BLE001
        memories = []
        skipped.append(f"memories（provider 失败: {exc}）")
    for mem in memories:
        if str(mem.get("status") or "active") not in ("active", "candidate"):
            continue
        if _is_empty(mem.get("source_type")) or _is_empty(mem.get("source_ref")):
            subject = str(mem.get("title") or mem.get("topic_key")
                          or mem.get("id") or "未命名记忆")
            gaps.append(_gap(
                "memory_no_source", str(mem.get("scope_key") or "global"),
                subject, f"记忆「{subject}」无来源登记（source_type/source_ref 空）"))

    gaps.sort(key=lambda g: (-int(g["value"]), g["type"], g["subject"]))
    counts: dict[str, int] = {}
    for g in gaps:
        counts[g["type"]] = counts.get(g["type"], 0) + 1
    return {"gaps": gaps, "counts": counts, "skipped": skipped}


def generate_questions(gaps: list[dict[str, Any]], *, limit: int = 3) -> list[dict[str, Any]]:
    """高价值问题：限量、按价值排序；敏感缺口永不提问。"""
    ranked = sorted(
        (g for g in gaps if not g.get("sensitive")),
        key=lambda g: -int(g.get("value") or 0))
    out = []
    for g in ranked[:max(0, int(limit))]:
        template = _QUESTION_TEMPLATES.get(str(g["type"]),
                                           "「{subject}」还缺记录，能补一下吗？")
        out.append({
            "gap_id": g["id"], "type": g["type"], "scope_key": g["scope_key"],
            "value": g["value"],
            "question": template.format(subject=g["subject"],
                                        scope=g["scope_key"]),
        })
    return out


def generate_hypotheses(
    gaps: list[dict[str, Any]],
    *,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """为自带依据（hint+basis）的缺口生成补全假设并落表（pending）。

    没有依据的缺口不生成假设——只提问不编造。敏感缺口永不生成。
    幂等：同 gap 同 statement 不重复建。返回本次涉及的假设列表。
    """
    now = time.time()
    out: list[dict[str, Any]] = []
    with _connect(db_path) as conn:
        for g in gaps:
            hint = str(g.get("hint") or "").strip()
            basis = [str(b) for b in (g.get("basis") or []) if str(b).strip()]
            if g.get("sensitive") or not hint or not basis:
                continue
            statement = _statement_for(g, hint)
            confidence = min(0.85, 0.4 + 0.15 * len(basis))
            hid = f"hyp-{uuid.uuid4().hex[:12]}"
            cur = conn.execute(
                "INSERT OR IGNORE INTO memory_hypotheses "
                "(id, gap_id, gap_type, scope_key, topic_key, statement, "
                "basis_json, confidence, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (hid, g["id"], g["type"], g["scope_key"], g["subject"],
                 statement, json.dumps(basis, ensure_ascii=False),
                 confidence, now, now),
            )
            row = conn.execute(
                "SELECT * FROM memory_hypotheses WHERE gap_id = ? AND statement = ?",
                (g["id"], statement),
            ).fetchone()
            if row is not None:
                out.append(_hyp_row(row))
        conn.commit()
    return out


def _statement_for(gap: dict[str, Any], hint: str) -> str:
    subject = gap["subject"]
    return {
        "author_profile_empty": f"作者档案「{subject}」可能是：{hint}",
        "entity_no_alias": f"实体「{subject}」的别名可能包括：{hint}",
        "entity_no_status": f"实体「{subject}」当前状态可能是：{hint}",
        "foreshadow_no_window": f"伏笔「{subject}」的回收窗口可能是：{hint}",
    }.get(str(gap["type"]), f"「{subject}」可能是：{hint}")


def list_hypotheses(*, status: str = "",
                    db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    clause = "WHERE status = ?" if status else ""
    params = (status,) if status else ()
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM memory_hypotheses {clause} "
            "ORDER BY confidence DESC, created_at DESC", params,
        ).fetchall()
    return [_hyp_row(r) for r in rows]


def _hyp_row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    try:
        out["basis"] = json.loads(out.pop("basis_json") or "[]")
    except (ValueError, TypeError):
        out["basis"] = []
    # 明确标注：确认前不是事实、不可作事实召回
    out["is_fact"] = out.get("status") == "accepted"
    out["recallable_as_fact"] = out["is_fact"]
    return out


def is_recallable_as_fact(hypothesis: dict[str, Any]) -> bool:
    """召回面守卫：只有作者接受过的假设才可作事实；pending/rejected 一律否。"""
    return str(hypothesis.get("status") or "") == "accepted"


def accept_hypothesis(
    hypothesis_id: str,
    *,
    edited_statement: str = "",
    register_fn: Optional[Callable[..., str]] = None,
    db_path: Optional[str | Path] = None,
) -> Optional[dict[str, Any]]:
    """作者接受假设 → 转正式条目写注册表（author_confirmed=True）。

    register_fn 可注入（默认 P0 memory_registry.register）；幂等：
    已接受的重复调用直接返回，不重复写注册表。
    """
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM memory_hypotheses WHERE id = ?", (hypothesis_id,)
        ).fetchone()
    if row is None:
        return None
    hyp = _hyp_row(row)
    if hyp["status"] == "accepted":
        return hyp
    if hyp["status"] == "rejected":
        return hyp
    statement = str(edited_statement or hyp["statement"]).strip()
    if register_fn is None:
        from app.core import memory_registry as reg

        register_fn = reg.register
    kind = "profile" if hyp["gap_type"] == "author_profile_empty" else "curated"
    ref = register_fn(
        kind=kind, scope_key=hyp["scope_key"], topic_key=hyp["topic_key"],
        title=hyp["topic_key"], excerpt=statement, status="active",
        source_type="hypothesis_accepted", source_ref=hypothesis_id,
        confidence=float(hyp["confidence"]), author_confirmed=True,
        evidence_signal="author_confirmed", db_path=db_path,
    )
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE memory_hypotheses SET status = 'accepted', statement = ?, "
            "accepted_ref = ?, updated_at = ? WHERE id = ?",
            (statement, str(ref), time.time(), hypothesis_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM memory_hypotheses WHERE id = ?", (hypothesis_id,)
        ).fetchone()
    return _hyp_row(row)


def reject_hypothesis(hypothesis_id: str,
                      *, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE memory_hypotheses SET status = 'rejected', updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (time.time(), hypothesis_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT * FROM memory_hypotheses WHERE id = ?", (hypothesis_id,)
            ).fetchone()
            return _hyp_row(row) if row else None
        row = conn.execute(
            "SELECT * FROM memory_hypotheses WHERE id = ?", (hypothesis_id,)
        ).fetchone()
    return _hyp_row(row)
