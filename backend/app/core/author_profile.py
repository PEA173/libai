# -*- coding: utf-8 -*-
"""Aris P1 · 作者档案（Author Profile）。

身份/偏好/禁忌/创作方法/工作方式，单独管理、版本化、可编辑、可回滚。
2026-12-19 用户拍板自适应：对话明确陈述/纠正/已生效偏好自动填入
对应字段并标来源；作者手动改过的字段锁定，自动学习不覆盖，清空
手动值恢复自动；敏感属性不自动填，只能作者主动填写。
导出 markdown 文本供上下文组装或连接器投影；正文不进档案。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SCALAR_FIELDS = ("display_name", "pen_name", "language", "target_readers", "notes")
LIST_FIELDS = (
    "genres", "target_platforms", "long_term_goals", "preferences", "taboos",
    "methods", "work_style", "tools",
)
# 首次引导卡只问三项（2026-12-20 用户拍板 A + 引导卡片形态）
GUIDE_FIELDS = ("genres", "target_platforms", "pen_name")
SOURCE_LABELS = {
    "manual": "作者填写", "chat": "对话明确陈述自动记入",
    "rollback": "回滚恢复", "seed": "初始",
}
# 自动填入时新值替换旧自动项的字段（单主平台语义，防新旧矛盾并存）
REPLACE_AUTO_FIELDS = ("target_platforms",)
FIELD_LABELS = {
    "display_name": "称呼", "pen_name": "笔名", "language": "语言",
    "target_readers": "目标读者", "notes": "备注",
    "genres": "写作类型",
    "target_platforms": "目标平台", "long_term_goals": "长期目标",
    "preferences": "偏好", "taboos": "禁忌", "methods": "认可的创作方法",
    "work_style": "工作方式", "tools": "常用工具",
}
_EMPTY: dict[str, Any] = {**{f: "" for f in SCALAR_FIELDS},
                          **{f: [] for f in LIST_FIELDS}}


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
        CREATE TABLE IF NOT EXISTS author_profile (
            id TEXT PRIMARY KEY,
            fields_json TEXT NOT NULL DEFAULT '{}',
            meta_json TEXT NOT NULL DEFAULT '{}',
            version INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS author_profile_versions (
            id TEXT PRIMARY KEY,
            version INTEGER NOT NULL,
            fields_json TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            note TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            UNIQUE(version)
        )
        """
    )
    # 存量表补 meta_json 列（字段来源/手动锁定）
    cols = {r[1] for r in conn.execute("PRAGMA table_info(author_profile)")}
    if "meta_json" not in cols:
        conn.execute(
            "ALTER TABLE author_profile ADD COLUMN meta_json "
            "TEXT NOT NULL DEFAULT '{}'")
    conn.commit()


def _normalize(fields: Any) -> dict[str, Any]:
    raw = fields if isinstance(fields, dict) else {}
    out: dict[str, Any] = dict(_EMPTY)
    for f in SCALAR_FIELDS:
        out[f] = str(raw.get(f) or "").strip()[:500]
    for f in LIST_FIELDS:
        v = raw.get(f)
        if isinstance(v, str):
            items = [s.strip() for s in v.replace("；", "\n").splitlines()]
        elif isinstance(v, (list, tuple)):
            items = [str(s).strip() for s in v]
        else:
            items = []
        out[f] = [s[:300] for s in items if s][:50]
    return out


def _seed(conn: sqlite3.Connection, now: float) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM author_profile WHERE id = 'author'").fetchone()
    if row is not None:
        return row
    payload = json.dumps(_EMPTY, ensure_ascii=False)
    conn.execute(
        "INSERT INTO author_profile (id, fields_json, version, updated_at) "
        "VALUES ('author', ?, 1, ?)", (payload, now),
    )
    conn.execute(
        "INSERT INTO author_profile_versions (id, version, fields_json, source, note, created_at) "
        "VALUES (?, 1, ?, 'seed', '初始空档案', ?)",
        (f"apv-{uuid.uuid4().hex[:12]}", payload, now),
    )
    conn.commit()
    return conn.execute("SELECT * FROM author_profile WHERE id = 'author'").fetchone()


def _guide_state(fields: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """引导卡状态：done/skipped 后不再弹；存量用户已填任一引导项视为 done，
    不回头打扰。跳过记别再问（防一条路走到黑：不反复问）。"""
    guide = meta.get("_guide") if isinstance(meta.get("_guide"), dict) else {}
    status = str(guide.get("status") or "")
    if status not in ("done", "skipped"):
        status = "done" if any(fields.get(f) for f in GUIDE_FIELDS) else "pending"
    return {"status": status, "fields": list(GUIDE_FIELDS),
            "skipped_fields": list(guide.get("skipped_fields") or [])}


def get_profile(*, db_path: Optional[str | Path] = None) -> dict[str, Any]:
    with _connect(db_path) as conn:
        row = _seed(conn, time.time())
    fields = _normalize(json.loads(row["fields_json"] or "{}"))
    meta = json.loads(row["meta_json"] or "{}") \
        if "meta_json" in row.keys() else {}
    return {
        "fields": fields,
        "field_meta": {k: v for k, v in meta.items() if not k.startswith("_")},
        "guide": _guide_state(fields, meta),
        "field_labels": dict(FIELD_LABELS),
        "scalar_fields": list(SCALAR_FIELDS),
        "list_fields": list(LIST_FIELDS),
        "version": int(row["version"]),
        "updated_at": row["updated_at"],
    }


def update_profile(patch: dict[str, Any], *, source: str = "manual", note: str = "",
                   now: Optional[float] = None,
                   db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """作者编辑保存：patch 只含要改的字段，生成新版本。未知字段忽略。
    手动写入非空值=手动锁定（自动学习不覆盖）；清空=解除锁定恢复自动。"""
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        row = _seed(conn, now)
        fields = _normalize(json.loads(row["fields_json"] or "{}"))
        meta = json.loads(row["meta_json"] or "{}") \
            if "meta_json" in row.keys() else {}
        for key, value in (patch or {}).items():
            if key in SCALAR_FIELDS or key in LIST_FIELDS:
                fields[key] = value
        fields = _normalize(fields)
        if source == "manual":
            for key in (patch or {}):
                if key not in SCALAR_FIELDS and key not in LIST_FIELDS:
                    continue
                if fields[key]:
                    entry = {"source": "manual", "manual_locked": True,
                             "updated_at": now}
                    if key in LIST_FIELDS:
                        entry["items"] = {it: {"source": "manual",
                                               "updated_at": now}
                                          for it in fields[key]}
                    meta[key] = entry
                else:
                    meta.pop(key, None)  # 清空手动值 → 恢复自动
        elif source == "rollback":
            # 回滚后 meta 跟随实际字段，不冒充手动锁定
            for key in (patch or {}):
                if key not in SCALAR_FIELDS and key not in LIST_FIELDS:
                    continue
                if fields[key]:
                    entry = {"source": "rollback", "manual_locked": False,
                             "updated_at": now}
                    if key in LIST_FIELDS:
                        entry["items"] = {it: {"source": "rollback",
                                               "updated_at": now}
                                          for it in fields[key]}
                    meta[key] = entry
                else:
                    meta.pop(key, None)
        version = int(row["version"]) + 1
        payload = json.dumps(fields, ensure_ascii=False)
        conn.execute(
            "UPDATE author_profile SET fields_json = ?, meta_json = ?, "
            "version = ?, updated_at = ? WHERE id = 'author'",
            (payload, json.dumps(meta, ensure_ascii=False), version, now),
        )
        conn.execute(
            "INSERT INTO author_profile_versions (id, version, fields_json, source, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"apv-{uuid.uuid4().hex[:12]}", version, payload,
             source[:40], note[:200], now),
        )
        conn.commit()
    return get_profile(db_path=db_path)


def auto_fill(patch: dict[str, Any], *, source: str = "chat",
              remove: Optional[dict[str, Any]] = None,
              now: Optional[float] = None,
              db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """自动提取填入：只填未手动锁定的字段；列表逐项记来源/时间。
    target_platforms 新值替换旧自动项（防换平台后新旧并存）；
    remove={字段:[项]} 真移除（作者说不用/不发了），手动锁定字段不动。
    返回 {profile, filled, removed}。无实际变化不生成新版本。"""
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        row = _seed(conn, now)
        fields = _normalize(json.loads(row["fields_json"] or "{}"))
        meta = json.loads(row["meta_json"] or "{}") \
            if "meta_json" in row.keys() else {}
        filled: list[str] = []
        removed: list[str] = []
        for key, value in (remove or {}).items():
            if key not in LIST_FIELDS:
                continue
            if (meta.get(key) or {}).get("manual_locked"):
                continue
            items = value if isinstance(value, (list, tuple)) else [value]
            drop = {str(i).strip() for i in items if str(i).strip()}
            kept = [it for it in fields[key] if it not in drop]
            if len(kept) != len(fields[key]):
                fields[key] = kept
                removed.append(key)
                entry = dict(meta.get(key) or {})
                entry["items"] = {k: v for k, v in
                                  (entry.get("items") or {}).items()
                                  if k not in drop}
                entry["updated_at"] = now
                if kept:
                    meta[key] = entry
                else:
                    meta.pop(key, None)
        for key, value in (patch or {}).items():
            if key not in SCALAR_FIELDS and key not in LIST_FIELDS:
                continue
            if (meta.get(key) or {}).get("manual_locked"):
                continue  # 作者手动改过，自动不覆盖
            if key in SCALAR_FIELDS:
                text = str(value or "").strip()[:500]
                if text and fields[key] != text:
                    fields[key] = text
                    filled.append(key)
                    meta[key] = {"source": source, "manual_locked": False,
                                 "updated_at": now}
            else:
                items = value if isinstance(value, (list, tuple)) else [value]
                texts = [str(i).strip()[:300] for i in items
                         if str(i).strip()]
                if not texts:
                    continue
                entry = dict(meta.get(key) or {})
                item_meta = dict(entry.get("items") or {})
                if key in REPLACE_AUTO_FIELDS:
                    # 单主平台：新自动值替换旧自动项，逐项 meta 同步清
                    new_list = list(dict.fromkeys(texts))[:50]
                    if new_list != fields[key]:
                        fields[key] = new_list
                        item_meta = {t: {"source": source,
                                         "updated_at": now}
                                     for t in new_list}
                        if key not in filled:
                            filled.append(key)
                else:
                    for text in texts:
                        if text not in fields[key]:
                            fields[key] = [*fields[key], text][:50]
                            item_meta[text] = {"source": source,
                                               "updated_at": now}
                            if key not in filled:
                                filled.append(key)
                if key in filled:
                    meta[key] = {"source": source, "manual_locked": False,
                                 "updated_at": now, "items": item_meta}
        if not filled and not removed:
            return {"profile": get_profile(db_path=db_path),
                    "filled": [], "removed": []}
        fields = _normalize(fields)
        version = int(row["version"]) + 1
        payload = json.dumps(fields, ensure_ascii=False)
        conn.execute(
            "UPDATE author_profile SET fields_json = ?, meta_json = ?, "
            "version = ?, updated_at = ? WHERE id = 'author'",
            (payload, json.dumps(meta, ensure_ascii=False), version, now),
        )
        conn.execute(
            "INSERT INTO author_profile_versions (id, version, fields_json, source, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"apv-{uuid.uuid4().hex[:12]}", version, payload,
             f"auto:{source}"[:40],
             f"自动填入 {', '.join(filled)}" +
             (f"；移除 {', '.join(removed)}" if removed else ""), now),
        )
        conn.commit()
    return {"profile": get_profile(db_path=db_path),
            "filled": filled, "removed": removed}


def _set_guide(status: str, skipped_fields: list[str], now: float,
               db_path: Optional[str | Path]) -> None:
    with _connect(db_path) as conn:
        row = _seed(conn, now)
        meta = json.loads(row["meta_json"] or "{}") \
            if "meta_json" in row.keys() else {}
        meta["_guide"] = {"status": status, "skipped_fields": skipped_fields,
                          "updated_at": now}
        conn.execute(
            "UPDATE author_profile SET meta_json = ? WHERE id = 'author'",
            (json.dumps(meta, ensure_ascii=False),))
        conn.commit()


def complete_guide(patch: dict[str, Any], *, now: Optional[float] = None,
                   db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """引导卡保存：只收三项，空项记跳过不再问；填的按手动锁定，
    之后可改可删、清空恢复自动（画像不进生成硬约束，见 export 首行）。"""
    now = float(now if now is not None else time.time())
    clean = {k: v for k, v in (patch or {}).items()
             if k in GUIDE_FIELDS and v}
    profile = update_profile(clean, source="manual", note="引导卡填写",
                             now=now, db_path=db_path) if clean \
        else get_profile(db_path=db_path)
    skipped = [f for f in GUIDE_FIELDS if not profile["fields"].get(f)]
    _set_guide("done", skipped, now, db_path)
    return get_profile(db_path=db_path)


def skip_guide(*, now: Optional[float] = None,
               db_path: Optional[str | Path] = None) -> dict[str, Any]:
    now = float(now if now is not None else time.time())
    _set_guide("skipped", list(GUIDE_FIELDS), now, db_path)
    return get_profile(db_path=db_path)


def list_versions(*, limit: int = 30,
                  db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        _seed(conn, time.time())
        rows = conn.execute(
            "SELECT * FROM author_profile_versions ORDER BY version DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    return [{
        "version": int(r["version"]), "source": r["source"], "note": r["note"],
        "created_at": r["created_at"],
        "fields": _normalize(json.loads(r["fields_json"] or "{}")),
    } for r in rows]


def rollback_profile(version: int, *, now: Optional[float] = None,
                     db_path: Optional[str | Path] = None) -> dict[str, Any]:
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        _seed(conn, now)
        target = conn.execute(
            "SELECT * FROM author_profile_versions WHERE version = ?", (int(version),)
        ).fetchone()
        if target is None:
            return {"ok": False, "error": "version_not_found"}
        fields = _normalize(json.loads(target["fields_json"] or "{}"))
    profile = update_profile(fields, source="rollback",
                             note=f"回滚到 v{int(version)}", now=now, db_path=db_path)
    return {"ok": True, "profile": profile, "rolled_back_to": int(version)}


def export_markdown(profile: Optional[dict[str, Any]] = None, *,
                    only_nonempty: bool = False,
                    db_path: Optional[str | Path] = None) -> str:
    """档案 → markdown（上下文注入/预览）。按来源分档标注，不抹平：
    作者填写≠对话自动记入≠自动学到；当前指令优先。"""
    prof = profile or get_profile(db_path=db_path)
    fields = _normalize(prof.get("fields"))
    meta = prof.get("field_meta") or {}
    lines = ["【作者档案】（每项标来源：作者填写为亲口确认，自动记入仅供参考；"
             "与当前指令冲突时以当前指令为准）"]
    for f in SCALAR_FIELDS:
        if only_nonempty and not fields[f]:
            continue
        src = SOURCE_LABELS.get(str((meta.get(f) or {}).get("source") or ""),
                                "自动学到")
        lines.append(f"- {FIELD_LABELS[f]}：{fields[f] or '暂无记录'}"
                     + (f"（{src}）" if fields[f] else ""))
    for f in LIST_FIELDS:
        if only_nonempty and not fields[f]:
            continue
        lines.append(f"## {FIELD_LABELS[f]}")
        item_meta = (meta.get(f) or {}).get("items") or {}
        field_src = str((meta.get(f) or {}).get("source") or "")
        if fields[f]:
            for item in fields[f]:
                src = SOURCE_LABELS.get(
                    str((item_meta.get(item) or {}).get("source")
                        or field_src), "自动学到")
                lines.append(f"- {item}（{src}）")
        else:
            lines.append("- 暂无记录")
    if only_nonempty and len(lines) == 1:
        return ""
    return "\n".join(lines)
