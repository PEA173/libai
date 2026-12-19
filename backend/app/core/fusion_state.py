# -*- coding: utf-8 -*-
"""百书熔炉阶段状态机 + 通读覆盖持久化（2026-12-18 熔炼验收修复）。

accept1 实测缺陷的共同根源是「状态只活在文本猜测与进程内存里」：
通读免检是进程内 set（重启即丢、扩写轮误触发补读）；阶段按文本
关键词猜（拒绝补读含「候选」就被拉回重列）；已挑候选不落库
（挑定后仍被反复提问）。本模块把状态落 app.db 的
fusion_stage_state 表（懒建表，同步 sqlite 直连）：stage /
direction_answers / picked / read_coverage / asked_keys。
阶段推进只由作者动作与校验结果驱动。
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Optional

from app.core.paths import DATABASE_PATH

STAGES = ("direction", "candidates", "expansion", "blueprint", "done")

_DDL = """
CREATE TABLE IF NOT EXISTS fusion_stage_state (
    session_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL DEFAULT 'direction',
    direction_answers TEXT NOT NULL DEFAULT '',
    picked_no INTEGER NOT NULL DEFAULT 0,
    picked_title TEXT NOT NULL DEFAULT '',
    read_coverage TEXT NOT NULL DEFAULT '{}',
    asked_keys TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


def _connect(db_path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path or DATABASE_PATH), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute(_DDL)
    return conn


def _row_to_state(row: sqlite3.Row) -> dict[str, Any]:
    try:
        coverage = json.loads(row["read_coverage"] or "{}")
    except (TypeError, ValueError):
        coverage = {}
    try:
        asked = json.loads(row["asked_keys"] or "[]")
    except (TypeError, ValueError):
        asked = []
    return {
        "session_id": row["session_id"],
        "stage": row["stage"] if row["stage"] in STAGES else "direction",
        "direction_answers": row["direction_answers"] or "",
        "picked_no": int(row["picked_no"] or 0),
        "picked_title": row["picked_title"] or "",
        "read_coverage": coverage if isinstance(coverage, dict) else {},
        "asked_keys": asked if isinstance(asked, list) else [],
    }


def load_state(session_id: str, db_path=None) -> Optional[dict[str, Any]]:
    """读状态；无记录返回 None（冷启动，不编造阶段）。"""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM fusion_stage_state WHERE session_id=?", (sid,)
            ).fetchone()
            conn.commit()
        return _row_to_state(row) if row else None
    except sqlite3.Error:
        return None


def save_state(session_id: str, *, stage: Optional[str] = None,
               direction_answers: Optional[str] = None,
               picked_no: Optional[int] = None,
               picked_title: Optional[str] = None,
               read_coverage: Optional[dict] = None,
               asked_keys: Optional[list] = None,
               db_path=None) -> Optional[dict[str, Any]]:
    """部分更新落库（None=不改）；返回落库后的完整状态。"""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    cur = load_state(sid, db_path) or {
        "session_id": sid, "stage": "direction", "direction_answers": "",
        "picked_no": 0, "picked_title": "", "read_coverage": {}, "asked_keys": [],
    }
    if stage in STAGES:
        cur["stage"] = stage
    if direction_answers is not None:
        cur["direction_answers"] = str(direction_answers)[:4000]
    if picked_no is not None:
        cur["picked_no"] = int(picked_no or 0)
    if picked_title is not None:
        cur["picked_title"] = str(picked_title)[:200]
    if read_coverage is not None:
        cur["read_coverage"] = read_coverage
    if asked_keys is not None:
        cur["asked_keys"] = list(dict.fromkeys(str(k) for k in asked_keys))[-20:]
    try:
        with _connect(db_path) as conn:
            conn.execute(
                "INSERT INTO fusion_stage_state (session_id, stage, direction_answers,"
                " picked_no, picked_title, read_coverage, asked_keys, updated_at)"
                " VALUES (?,?,?,?,?,?,?,datetime('now'))"
                " ON CONFLICT(session_id) DO UPDATE SET stage=excluded.stage,"
                " direction_answers=excluded.direction_answers,"
                " picked_no=excluded.picked_no, picked_title=excluded.picked_title,"
                " read_coverage=excluded.read_coverage, asked_keys=excluded.asked_keys,"
                " updated_at=datetime('now')",
                (sid, cur["stage"], cur["direction_answers"], cur["picked_no"],
                 cur["picked_title"],
                 json.dumps(cur["read_coverage"], ensure_ascii=False),
                 json.dumps(cur["asked_keys"], ensure_ascii=False)),
            )
            conn.commit()
    except sqlite3.Error:
        return None
    return cur


_RANGE_RE = re.compile(r"(\d+)\s*[-–~]\s*(\d+)")


def _parse_range(text: str) -> tuple[int, int]:
    m = _RANGE_RE.search(str(text or ""))
    if not m:
        return 0, 0
    lo, hi = int(m.group(1)), int(m.group(2))
    return (lo, hi) if lo <= hi else (hi, lo)


def expected_books(session_id: str, db_path=None) -> list[dict[str, Any]]:
    """选定源书与期望章节范围（source_ref 的 chapters:x-y 优先）。"""
    sid = str(session_id or "").strip()
    if not sid:
        return []
    try:
        with _connect(db_path) as conn:
            rows = conn.execute(
                "SELECT source_work_title, title, source_ref FROM fusion_assets"
                " WHERE session_id=? AND selected!=0", (sid,),
            ).fetchall()
            conn.commit()
    except sqlite3.Error:
        return []
    books = []
    for r in rows:
        title = (r["source_work_title"] or r["title"] or "").strip()
        if not title:
            continue
        lo, hi = _parse_range(r["source_ref"] or "")
        books.append({"title": title, "lo": lo, "hi": hi})
    return books


def record_read_result(session_id: str, result: Any, db_path=None) -> Optional[dict]:
    """把一次 read_fusion_source_chapter 成功结果记入覆盖账。

    result 可为 dict / JSON 字符串 / 工具网关信封
    {tool, result:{success, data:{...}}}；失败结果不记。
    只记 chapters_returned 并集，覆盖期望范围且 has_more=false 才达标。
    """
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (TypeError, ValueError):
            return None
    if not isinstance(result, dict):
        return None
    for _ in range(3):
        inner = result.get("data") if isinstance(result.get("data"), dict) else None
        if inner is None and isinstance(result.get("result"), dict):
            inner = result["result"]
        if inner is None:
            break
        result = inner
    if result.get("error") or result.get("success") is False:
        return None
    title = str(result.get("book_title") or "").strip()
    returned = result.get("chapters_returned")
    if not title or not isinstance(returned, list) or not returned:
        return None
    state = load_state(session_id, db_path) or {"read_coverage": {}}
    coverage = dict(state.get("read_coverage") or {})
    entry = dict(coverage.get(title) or {})
    remaining = {int(c) for c in (result.get("chapters_remaining") or [])
                 if str(c).isdigit()}
    complete = {int(c) for c in returned if str(c).isdigit()} - remaining
    got = sorted({int(c) for c in (entry.get("chapters") or [])} | complete)
    lo, hi = _parse_range(result.get("available_chapters") or "")
    if lo and hi:
        entry["lo"], entry["hi"] = lo, hi
    entry["chapters"] = got
    entry["has_more"] = bool(result.get("has_more"))
    coverage[title] = entry
    return save_state(session_id, read_coverage=coverage, db_path=db_path)


def coverage_missing(session_id: str, db_path=None) -> list[str]:
    """未通读完成的源书清单；空=达标。无选定源书返回空（门禁不适用）。

    期望范围未知且从未成功读过按未读计，0 读宣称通读不得放行。
    """
    books = expected_books(session_id, db_path)
    if not books:
        return []
    state = load_state(session_id, db_path) or {}
    coverage = state.get("read_coverage") or {}
    missing = []
    for book in books:
        entry = coverage.get(book["title"]) or {}
        lo = book["lo"] or int(entry.get("lo") or 0)
        hi = book["hi"] or int(entry.get("hi") or 0)
        got = {int(c) for c in (entry.get("chapters") or [])}
        if not lo or not hi:
            if not got or entry.get("has_more"):
                missing.append(f"《{book['title']}》尚未读完选定范围")
            continue
        lack = [c for c in range(lo, hi + 1) if c not in got]
        if lack:
            missing.append(
                f"《{book['title']}》缺第 {lack[0]}-{lack[-1]} 章"
                f"（已读 {len(got & set(range(lo, hi + 1)))}/{hi - lo + 1} 章）"
            )
        elif entry.get("has_more"):
            missing.append(f"《{book['title']}》仍有 has_more 未续读完")
    return missing


_PICK_RE = re.compile(r"(?:挑|选|定|就它|要)\s*(?:候选\s*)?(\d{1,2})|候选\s*(\d{1,2})")
_START_RE = re.compile(r"开始.*熔炼|重新.*熔炼|再熔炼")


def apply_user_turn(session_id: str, user_message: str,
                    db_path=None) -> Optional[dict[str, Any]]:
    """作者输入驱动阶段推进并落库。

    冷启动建 direction；已有状态不因重复短指令回退；
    candidates 挑 N → expansion 记 picked；direction 非启动输入
    视为方向答复 → candidates；expansion 确认阶段二 → blueprint。
    """
    sid = str(session_id or "").strip()
    text = str(user_message or "").strip()
    if not sid or not text:
        return load_state(sid, db_path)
    state = load_state(sid, db_path)
    if state is None:
        return save_state(sid, stage="direction", db_path=db_path)
    stage = state["stage"]
    if _START_RE.search(text):
        return state
    if stage == "candidates":
        m = _PICK_RE.search(text)
        if m:
            no = int(m.group(1) or m.group(2))
            return save_state(sid, stage="expansion", picked_no=no, db_path=db_path)
    elif stage == "direction":
        return save_state(sid, stage="candidates", direction_answers=text,
                          db_path=db_path)
    elif stage == "expansion" and any(
        k in text for k in ("进入阶段二", "阶段二", "展开蓝图", "确认方案", "就这个方案")
    ):
        return save_state(sid, stage="blueprint", db_path=db_path)
    return state


def mark_asked(session_id: str, stage: str, db_path=None) -> bool:
    """记「该阶段已提问」；已记过返回 False（同阶段不重复逼问）。"""
    state = load_state(session_id, db_path)
    if state is None:
        save_state(session_id,
                   stage=stage if stage in STAGES else "direction",
                   asked_keys=[stage], db_path=db_path)
        return True
    asked = list(state.get("asked_keys") or [])
    if stage in asked:
        return False
    asked.append(stage)
    save_state(session_id, asked_keys=asked, db_path=db_path)
    return True


def state_block(state: Optional[dict[str, Any]]) -> str:
    """注入熔炼上下文的状态摘要：走到哪一步、不许回退。"""
    if not state:
        return ""
    stage = state.get("stage") or "direction"
    lines = [f"【熔炼阶段状态（服务端落库，以此为准）】当前阶段：{stage}。"]
    if state.get("direction_answers"):
        lines.append(f"方向答复已确认：{state['direction_answers'][:500]}")
    if state.get("picked_no"):
        title = state.get("picked_title") or ""
        lines.append(
            f"作者已挑定候选 {state['picked_no']}"
            + (f"《{title}》" if title else "")
            + "：只扩写这一个，禁止重列候选、禁止再问挑哪个。"
        )
    if stage in ("expansion", "blueprint"):
        lines.append("禁止重复方向判断、禁止重列候选清单；缺交付项只补缺件。")
    return "\n".join(lines)
