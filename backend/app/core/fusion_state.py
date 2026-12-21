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
    # 质检阻断列懒迁移：旧库无此列时补上（降级未完成不得推进阶段）
    cols = {r[1] for r in conn.execute("PRAGMA table_info(fusion_stage_state)")}
    if "quality_issues" not in cols:
        conn.execute(
            "ALTER TABLE fusion_stage_state"
            " ADD COLUMN quality_issues TEXT NOT NULL DEFAULT ''")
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
        "quality_issues": (row["quality_issues"] or "")
        if "quality_issues" in row.keys() else "",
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
               quality_issues=None,
               db_path=None) -> Optional[dict[str, Any]]:
    """部分更新落库（None=不改）；返回落库后的完整状态。

    quality_issues：质检重试耗尽的缺项（list 或 str），非空=本阶段
    未完成、禁止推进；传空串/空 list 清除（质检通过或作者强制推进）。
    """
    sid = str(session_id or "").strip()
    if not sid:
        return None
    cur = load_state(sid, db_path) or {
        "session_id": sid, "stage": "direction", "direction_answers": "",
        "picked_no": 0, "picked_title": "", "read_coverage": {}, "asked_keys": [],
        "quality_issues": "",
    }
    cur.setdefault("quality_issues", "")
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
    if quality_issues is not None:
        if isinstance(quality_issues, (list, tuple)):
            cur["quality_issues"] = "；".join(
                str(i) for i in quality_issues if str(i).strip())[:4000]
        else:
            cur["quality_issues"] = str(quality_issues or "")[:4000]
    try:
        with _connect(db_path) as conn:
            conn.execute(
                "INSERT INTO fusion_stage_state (session_id, stage, direction_answers,"
                " picked_no, picked_title, read_coverage, asked_keys, quality_issues,"
                " updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,datetime('now'))"
                " ON CONFLICT(session_id) DO UPDATE SET stage=excluded.stage,"
                " direction_answers=excluded.direction_answers,"
                " picked_no=excluded.picked_no, picked_title=excluded.picked_title,"
                " read_coverage=excluded.read_coverage, asked_keys=excluded.asked_keys,"
                " quality_issues=excluded.quality_issues,"
                " updated_at=datetime('now')",
                (sid, cur["stage"], cur["direction_answers"], cur["picked_no"],
                 cur["picked_title"],
                 json.dumps(cur["read_coverage"], ensure_ascii=False),
                 json.dumps(cur["asked_keys"], ensure_ascii=False),
                 cur["quality_issues"]),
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


_CHAPTER_HEADING_RE = re.compile(r"(?m)^第\s*\d+\s*章")


def has_real_chapters(content: str) -> bool:
    """落库内容是否含真实正文章节（「第N章」标题）。

    简介样本/骨架/素材片段没有章节标题：不算正文、不记通读
    （线A：简介被切成「片段1」记 lo=hi=1 冒充通读第1章）。"""
    return bool(_CHAPTER_HEADING_RE.search(str(content or "")))


def _has_skeleton(modified_content: str) -> bool:
    text = str(modified_content or "").strip()
    if not text.startswith("{"):
        return bool(text)
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return False
    return bool(isinstance(d, dict) and str(d.get("digest") or "").strip())


def expected_books(session_id: str, db_path=None) -> list[dict[str, Any]]:
    """选定源书与期望章节范围（source_ref 的 chapters:x-y 优先）。

    附带 has_body（落库内容含真实正文章节）/ has_skeleton /
    content_chars；旧库无 content 列时 has_body 按未知=True
    （不误伤既有通读账）。"""
    sid = str(session_id or "").strip()
    if not sid:
        return []
    try:
        with _connect(db_path) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(fusion_assets)")}
            extra = [c for c in ("content", "modified_content") if c in cols]
            select = "source_work_title, title, source_ref" + (
                ", " + ", ".join(extra) if extra else "")
            rows = conn.execute(
                f"SELECT {select} FROM fusion_assets"
                " WHERE session_id=? AND selected!=0", (sid,),
            ).fetchall()
            conn.commit()
    except sqlite3.Error:
        return []
    books = []
    for r in rows:
        title = (r["source_work_title"] or r["title"] or "").strip()
        try:
            from app.services.pua_mapping import clean_ranking_text as _clean_title
            title = _clean_title(title)
        except Exception:
            pass
        if not title:
            continue
        lo, hi = _parse_range(r["source_ref"] or "")
        content = r["content"] if "content" in r.keys() else None
        modified = r["modified_content"] if "modified_content" in r.keys() else ""
        books.append({
            "title": title, "lo": lo, "hi": hi,
            "has_body": True if content is None else has_real_chapters(content),
            "has_skeleton": _has_skeleton(modified or ""),
            "content_chars": len(content or ""),
        })
    return books


def _purge_fake_coverage(session_id: str, books: list[dict],
                         coverage: dict, db_path=None) -> dict:
    """无正文源书的旧通读记录作废并落库（假通读账不留）。"""
    fake = [b["title"] for b in books
            if not b.get("has_body", True) and b["title"] in coverage]
    if not fake:
        return coverage
    cleaned = {k: v for k, v in coverage.items() if k not in fake}
    save_state(session_id, read_coverage=cleaned, db_path=db_path)
    return cleaned


def coverage_degraded(session_id: str, db_path=None) -> list[dict[str, Any]]:
    """无正文章节的源书降级清单：未通读，只许样本级/骨架级判断。

    返回 [{title, level: sample|skeleton|empty, note}]；同时作废
    这些书的旧假通读覆盖记录。"""
    books = expected_books(session_id, db_path)
    degraded = [b for b in books if not b.get("has_body", True)]
    if not degraded:
        return []
    state = load_state(session_id, db_path) or {}
    _purge_fake_coverage(session_id, books,
                         dict(state.get("read_coverage") or {}), db_path)
    out = []
    for b in degraded:
        if b.get("has_skeleton"):
            level, label = "skeleton", "只有拆书骨架"
        elif b.get("content_chars"):
            level, label = "sample", "只有简介/素材样本"
        else:
            level, label = "empty", "无落库内容"
        out.append({
            "title": b["title"], "level": level,
            "note": f"《{b['title']}》{label}，无正文章节，未通读"
                    f"（降级为{'骨架级' if level == 'skeleton' else '样本级'}判断，"
                    "禁止宣称已通读、禁止编造章节情节）",
        })
    return out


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
    # 降级结果（无正文/只有样本骨架）不记通读，覆盖只计真实读章
    if result.get("degraded") or str(result.get("read_level") or "") in (
            "sample", "skeleton", "empty", "none"):
        return None
    title = str(result.get("book_title") or "").strip()
    returned = result.get("chapters_returned")
    if not title or not isinstance(returned, list) or not returned:
        return None
    # chapter_index 里标题是「片段 N」的不是章节，其编号不计覆盖
    index = result.get("chapter_index")
    if isinstance(index, list) and index:
        real_nos = {
            int(it["chapter_number"]) for it in index
            if isinstance(it, dict)
            and str(it.get("chapter_number") or "").isdigit()
            and not str(it.get("title") or "").strip().startswith("片段")
        }
        returned = [c for c in returned
                    if str(c).isdigit() and int(c) in real_nos]
        if not returned:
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
    coverage = _purge_fake_coverage(
        session_id, books, dict(state.get("read_coverage") or {}), db_path)
    missing = []
    for book in books:
        if not book.get("has_body", True):
            # 无正文章节：不进通读门禁（读不到原文逼读只会空转），
            # 走 coverage_degraded 降级明示，不记通读也不假报达标
            continue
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
    # 质检未通过（降级未完成）：阶段不推进，挑候选/确认进阶段二/
    # 方向答复都先停在本阶段补齐；作者明说强制推进才放行并清账。
    blocked = str(state.get("quality_issues") or "").strip()
    override = any(k in text for k in (
        "不管缺项", "就这样继续", "强制推进", "忽略质检", "仍进入", "仍要进"))
    if blocked and not override:
        if stage == "direction" and not any(
                k in text for k in ("补齐", "重试", "续写")):
            # 方向答复先记下不丢，但不推进到候选
            return save_state(sid, direction_answers=text, db_path=db_path)
        return state
    clear = {"quality_issues": ""} if blocked and override else {}
    if stage == "candidates":
        m = _PICK_RE.search(text)
        if m:
            no = int(m.group(1) or m.group(2))
            return save_state(sid, stage="expansion", picked_no=no,
                              db_path=db_path, **clear)
    elif stage == "direction":
        return save_state(sid, stage="candidates", direction_answers=text,
                          db_path=db_path, **clear)
    elif stage == "expansion" and not any(
        k in text for k in ("不进阶段二", "不要进阶段二", "先不进", "不进入阶段二",
                            "不要进入阶段二", "暂不进", "是否进阶段二", "是否进入阶段二")
    ) and any(
        k in text for k in ("进入阶段二", "进阶段二", "展开蓝图", "确认方案", "就这个方案")
    ):
        return save_state(sid, stage="blueprint", db_path=db_path, **clear)
    if clear:
        # 作者按降级明示回复强制推进：方向/扩写直接进下一阶段；
        # 候选阶段还须挑定编号，只清阻断等作者挑
        nxt = {"direction": "candidates", "expansion": "blueprint"}.get(stage)
        if nxt:
            return save_state(sid, stage=nxt, db_path=db_path, **clear)
        return save_state(sid, db_path=db_path, **clear)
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
    if str(state.get("quality_issues") or "").strip():
        lines.append(
            "【质检未通过·本阶段未完成】上一轮交付经系统质检仍缺项："
            + str(state["quality_issues"])[:800]
            + "。作者要求补齐时只补缺项、不重写已写部分；补齐前禁止宣称"
              "已完成/已全项交付、禁止发拍板卡、禁止推进下一阶段。")
    return "\n".join(lines)
