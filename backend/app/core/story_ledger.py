# -*- coding: utf-8 -*-
"""Aris P2 · 长篇故事状态账（Story Ledger）。

把实体、关系、时间线、伏笔收敛成可按章节时点查询的结构化状态系统：
实体库（唯一 ID/别名/稳定属性/关系边）、时序事实表、事件账，以及
时间/知情/伏笔/资源四账查询。账本只存结构化事实与来源引用
（source_ref/scene_ref 指向章节场景），**不存正文、不把正文自动进模型**。

事实形状：主体 + 属性 + 值 + 生效章 + 失效章 + 状态
(confirmed/planned/retconned) + 来源场景 + 知情者。
冲突优先级：作者锁定 > 已确认正文 > 已确认事件 > 大纲计划 > 摘要 >
对话记忆 > 模型推断（见 resolve_conflict）。
retcon 不删历史：旧事实标 retconned，新事实入账，依赖旧事实的下游
事实标 stale（失效待复核），时点查询不再带出它们。
归属 scope_key 恒为 novel:<id>（一本作品一本账，互不串账）。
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

ENTITY_TYPES = ("character", "faction", "place", "item", "technique",
                "rule", "organization", "race")
ENTITY_TYPE_LABELS = {"character": "人物", "faction": "势力", "place": "地点",
                      "item": "物品", "technique": "功法", "rule": "规则",
                      "organization": "组织", "race": "种族"}
ALIAS_KINDS = ("alias", "title", "former_name")
FACT_STATUSES = ("confirmed", "planned", "retconned")
# 冲突优先级：数值越小越优先。author_locked 单独最高。
SOURCE_PRIORITY = {
    "author_locked": 0, "confirmed_text": 1, "confirmed_event": 2,
    "outline_plan": 3, "summary": 4, "dialogue_memory": 5,
    "model_inference": 6,
}
RESOURCE_KINDS = ("realm", "lifespan", "money", "pills", "troops",
                  "territory", "cooldown", "cost", "other")
FORESHADOW_STATUSES = ("open", "advanced", "paid", "abandoned")
# 特殊知情者：读者 / 作者保密（不进任何角色与读者视角）
READER = "reader"
AUTHOR_SECRET = "author_secret"
OBJECTIVE = "objective"


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(raw: Any, default: Any) -> Any:
    try:
        return json.loads(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default


def normalize_novel_scope(scope_key: Any) -> str:
    """账本归属只认 novel:<id>；其余原样返回由调用方校验/拒绝。"""
    text = str(scope_key or "").strip()
    return text if text.startswith("novel:") and len(text) > 6 else text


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
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS story_entities (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'character', name TEXT NOT NULL,
            stable_attrs TEXT NOT NULL DEFAULT '{}',
            created_chapter INTEGER, retired_chapter INTEGER,
            created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS story_aliases (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            entity_id TEXT NOT NULL, alias TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'alias',
            valid_from INTEGER, valid_to INTEGER);
        CREATE TABLE IF NOT EXISTS story_facts (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            entity_id TEXT NOT NULL, attribute TEXT NOT NULL,
            value_json TEXT NOT NULL DEFAULT 'null',
            valid_from INTEGER NOT NULL, valid_to INTEGER,
            status TEXT NOT NULL DEFAULT 'confirmed',
            source_kind TEXT NOT NULL DEFAULT 'confirmed_event',
            source_ref TEXT NOT NULL DEFAULT '',
            scene_ref TEXT NOT NULL DEFAULT '',
            knowers TEXT NOT NULL DEFAULT '[]',
            depends_on TEXT NOT NULL DEFAULT '[]',
            author_locked INTEGER NOT NULL DEFAULT 0,
            stale INTEGER NOT NULL DEFAULT 0,
            superseded_by TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS story_relations (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            from_entity TEXT NOT NULL, to_entity TEXT NOT NULL,
            relation TEXT NOT NULL, valid_from INTEGER, valid_to INTEGER,
            status TEXT NOT NULL DEFAULT 'confirmed',
            source_ref TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS story_events (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            chapter INTEGER NOT NULL, scene TEXT NOT NULL DEFAULT '',
            story_time TEXT NOT NULL DEFAULT '',
            story_time_seq REAL, write_seq INTEGER NOT NULL,
            location_entity_id TEXT NOT NULL DEFAULT '',
            pov_entity_id TEXT NOT NULL DEFAULT '',
            participants TEXT NOT NULL DEFAULT '[]',
            cause TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL DEFAULT '',
            state_changes TEXT NOT NULL DEFAULT '[]',
            knowledge_changes TEXT NOT NULL DEFAULT '[]',
            foreshadow_ops TEXT NOT NULL DEFAULT '[]',
            open_promises TEXT NOT NULL DEFAULT '[]',
            summary TEXT NOT NULL DEFAULT '',
            source_ref TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS story_foreshadows (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            title TEXT NOT NULL, planted_chapter INTEGER NOT NULL,
            clues TEXT NOT NULL DEFAULT '[]',
            payoff_from INTEGER, payoff_to INTEGER,
            last_touched INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            related_entities TEXT NOT NULL DEFAULT '[]',
            source_ref TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS story_knowledge (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            topic TEXT NOT NULL, truth TEXT NOT NULL DEFAULT '',
            knower TEXT NOT NULL, learned_chapter INTEGER NOT NULL,
            secrecy TEXT NOT NULL DEFAULT 'secret',
            source_ref TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS story_resources (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            entity_id TEXT NOT NULL, kind TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '', amount REAL,
            unit TEXT NOT NULL DEFAULT '', valid_from INTEGER NOT NULL,
            valid_to INTEGER, status TEXT NOT NULL DEFAULT 'confirmed',
            source_ref TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS story_pending_changes (
            id TEXT PRIMARY KEY, scope_key TEXT NOT NULL,
            chapter INTEGER NOT NULL, change_json TEXT NOT NULL,
            risk TEXT NOT NULL DEFAULT 'high', reason TEXT NOT NULL DEFAULT '',
            conflict_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at REAL NOT NULL, decided_at REAL);
        CREATE INDEX IF NOT EXISTS idx_story_ent_scope ON story_entities(scope_key, type);
        CREATE INDEX IF NOT EXISTS idx_story_alias ON story_aliases(scope_key, alias);
        CREATE INDEX IF NOT EXISTS idx_story_fact ON story_facts(scope_key, entity_id, attribute, valid_from);
        CREATE INDEX IF NOT EXISTS idx_story_event ON story_events(scope_key, chapter);
        CREATE INDEX IF NOT EXISTS idx_story_know ON story_knowledge(scope_key, knower);
        """
    )
    conn.commit()


# ---------------------------------------------------------------- 实体库
def _entity_row(row: sqlite3.Row, conn: sqlite3.Connection) -> dict[str, Any]:
    ent = dict(row)
    ent["stable_attrs"] = _loads(ent.pop("stable_attrs"), {})
    ent["aliases"] = [dict(r) for r in conn.execute(
        "SELECT * FROM story_aliases WHERE entity_id = ? ORDER BY alias", (ent["id"],))]
    return ent


def create_entity(scope_key: str, *, type: str, name: str,
                  stable_attrs: Optional[dict] = None,
                  aliases: Optional[list] = None,
                  created_chapter: Optional[int] = None,
                  db_path: Optional[str | Path] = None) -> dict[str, Any]:
    scope = normalize_novel_scope(scope_key)
    now = time.time()
    ent_id = _uid("ent")
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO story_entities VALUES (?,?,?,?,?,?,?,?,?)",
            (ent_id, scope, type if type in ENTITY_TYPES else "character",
             str(name).strip(), _dumps(stable_attrs or {}), created_chapter,
             None, now, now))
        for a in aliases or []:
            if isinstance(a, dict):
                add_alias(scope, ent_id, str(a.get("alias") or ""),
                          kind=str(a.get("kind") or "alias"),
                          valid_from=a.get("valid_from"), valid_to=a.get("valid_to"),
                          _conn=conn)
            elif str(a).strip():
                add_alias(scope, ent_id, str(a), _conn=conn)
        conn.commit()
        row = conn.execute("SELECT * FROM story_entities WHERE id = ?", (ent_id,)).fetchone()
        return _entity_row(row, conn)


def update_entity(entity_id: str, *, name: Optional[str] = None,
                  type: Optional[str] = None, stable_attrs: Optional[dict] = None,
                  retired_chapter: Optional[int] = None,
                  db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM story_entities WHERE id = ?", (entity_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE story_entities SET name=?, type=?, stable_attrs=?, "
            "retired_chapter=?, updated_at=? WHERE id=?",
            (name if name is not None else row["name"],
             type if type in ENTITY_TYPES else row["type"],
             _dumps(stable_attrs) if stable_attrs is not None else row["stable_attrs"],
             retired_chapter if retired_chapter is not None else row["retired_chapter"],
             time.time(), entity_id))
        conn.commit()
        row = conn.execute("SELECT * FROM story_entities WHERE id = ?", (entity_id,)).fetchone()
        return _entity_row(row, conn)


def list_entities(scope_key: str, *, type: str = "", query: str = "",
                  db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    scope = normalize_novel_scope(scope_key)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM story_entities WHERE scope_key = ? ORDER BY type, name",
            (scope,)).fetchall()
        out = [_entity_row(r, conn) for r in rows]
    if type:
        out = [e for e in out if e["type"] == type]
    if query.strip():
        q = query.strip()
        out = [e for e in out if q in e["name"]
               or any(q in a["alias"] for a in e["aliases"])]
    return out


def get_entity(entity_id: str, *, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM story_entities WHERE id = ?", (entity_id,)).fetchone()
        return _entity_row(row, conn) if row else None


def add_alias(scope_key: str, entity_id: str, alias: str, *, kind: str = "alias",
              valid_from: Optional[int] = None, valid_to: Optional[int] = None,
              db_path: Optional[str | Path] = None,
              _conn: Optional[sqlite3.Connection] = None) -> str:
    alias_id = _uid("alias")
    sql = "INSERT INTO story_aliases VALUES (?,?,?,?,?,?,?)"
    params = (alias_id, normalize_novel_scope(scope_key), entity_id, alias.strip(),
              kind if kind in ALIAS_KINDS else "alias", valid_from, valid_to)
    if _conn is not None:
        _conn.execute(sql, params)
    else:
        with _connect(db_path) as conn:
            conn.execute(sql, params)
            conn.commit()
    return alias_id


def resolve_alias(scope_key: str, name: str, *, chapter: Optional[int] = None,
                  db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """正式名/别名/称号/旧名 → 实体。chapter 给定时别名须在该章有效期内
    （旧名过期后不再解析，避免改名后串人）。同名多实体返回 None 并在
    resolve_alias_candidates 里列全，由作者消歧。"""
    cands = resolve_alias_candidates(scope_key, name, chapter=chapter, db_path=db_path)
    return cands[0] if len(cands) == 1 else None


def resolve_alias_candidates(scope_key: str, name: str, *,
                             chapter: Optional[int] = None,
                             db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    scope, text = normalize_novel_scope(scope_key), str(name or "").strip()
    if not text:
        return []
    with _connect(db_path) as conn:
        ids: list[str] = [r[0] for r in conn.execute(
            "SELECT id FROM story_entities WHERE scope_key = ? AND name = ?",
            (scope, text))]
        for r in conn.execute(
                "SELECT entity_id, valid_from, valid_to FROM story_aliases "
                "WHERE scope_key = ? AND alias = ?", (scope, text)):
            if chapter is not None:
                if r["valid_from"] is not None and chapter < r["valid_from"]:
                    continue
                if r["valid_to"] is not None and chapter > r["valid_to"]:
                    continue
            if r["entity_id"] not in ids:
                ids.append(r["entity_id"])
        out = []
        for ent_id in ids:
            row = conn.execute("SELECT * FROM story_entities WHERE id = ?",
                               (ent_id,)).fetchone()
            if row:
                out.append(_entity_row(row, conn))
        return out


def add_relation(scope_key: str, from_entity: str, to_entity: str, relation: str, *,
                 valid_from: Optional[int] = None, valid_to: Optional[int] = None,
                 status: str = "confirmed", source_ref: str = "",
                 db_path: Optional[str | Path] = None) -> str:
    rel_id = _uid("rel")
    with _connect(db_path) as conn:
        conn.execute("INSERT INTO story_relations VALUES (?,?,?,?,?,?,?,?,?)",
                     (rel_id, normalize_novel_scope(scope_key), from_entity,
                      to_entity, relation, valid_from, valid_to,
                      status if status in FACT_STATUSES else "confirmed", source_ref))
        conn.commit()
    return rel_id


def relations_at(scope_key: str, entity_id: str, chapter: int, *,
                 db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM story_relations WHERE scope_key = ? AND status = 'confirmed' "
            "AND (from_entity = ? OR to_entity = ?) "
            "AND (valid_from IS NULL OR valid_from <= ?) "
            "AND (valid_to IS NULL OR valid_to >= ?)",
            (normalize_novel_scope(scope_key), entity_id, entity_id,
             chapter, chapter)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 时序事实
def _fact_row(row: sqlite3.Row) -> dict[str, Any]:
    fact = dict(row)
    fact["value"] = _loads(fact.pop("value_json"), None)
    fact["knowers"] = _loads(fact["knowers"], [])
    fact["depends_on"] = _loads(fact["depends_on"], [])
    fact["author_locked"] = bool(fact["author_locked"])
    fact["stale"] = bool(fact["stale"])
    return fact


def add_fact(scope_key: str, entity_id: str, attribute: str, value: Any, *,
             valid_from: int, valid_to: Optional[int] = None,
             status: str = "confirmed", source_kind: str = "confirmed_event",
             source_ref: str = "", scene_ref: str = "",
             knowers: Optional[list] = None, depends_on: Optional[list] = None,
             author_locked: bool = False, close_previous: bool = True,
             db_path: Optional[str | Path] = None,
             _conn: Optional[sqlite3.Connection] = None) -> str:
    """入一条时序事实。confirmed 新事实默认关闭同属性上一条未失效事实
    （valid_to = 生效章-1），历史保留可查。planned 不关闭已确认事实。"""
    scope = normalize_novel_scope(scope_key)
    status = status if status in FACT_STATUSES else "confirmed"
    if author_locked:
        source_kind = "author_locked"
    fact_id = _uid("fact")

    def _do(conn: sqlite3.Connection) -> None:
        if close_previous and status == "confirmed" and valid_to is None:
            conn.execute(
                "UPDATE story_facts SET valid_to = ? WHERE scope_key = ? "
                "AND entity_id = ? AND attribute = ? AND status = 'confirmed' "
                "AND stale = 0 AND valid_to IS NULL AND valid_from < ?",
                (valid_from - 1, scope, entity_id, attribute, valid_from))
        conn.execute(
            "INSERT INTO story_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fact_id, scope, entity_id, attribute, _dumps(value), int(valid_from),
             valid_to, status,
             source_kind if source_kind in SOURCE_PRIORITY else "confirmed_event",
             source_ref, scene_ref, _dumps(knowers or []),
             _dumps(depends_on or []), 1 if author_locked else 0, 0, "",
             time.time()))

    if _conn is not None:
        _do(_conn)
    else:
        with _connect(db_path) as conn:
            _do(conn)
            conn.commit()
    return fact_id


def facts_for(scope_key: str, entity_id: str, *, attribute: str = "",
              db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    sql = ("SELECT * FROM story_facts WHERE scope_key = ? AND entity_id = ?")
    params: list[Any] = [normalize_novel_scope(scope_key), entity_id]
    if attribute:
        sql += " AND attribute = ?"
        params.append(attribute)
    sql += " ORDER BY valid_from, created_at"
    with _connect(db_path) as conn:
        return [_fact_row(r) for r in conn.execute(sql, params)]


def resolve_conflict(facts: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """冲突裁决：作者锁定 > 已确认正文 > 已确认事件 > 大纲计划 > 摘要 >
    对话记忆 > 模型推断；同级取生效章更晚、再取入账更晚。retconned/stale
    不参与裁决。"""
    live = [f for f in facts if f.get("status") != "retconned" and not f.get("stale")]
    if not live:
        return None

    def key(f: dict[str, Any]) -> tuple:
        tier = 0 if f.get("author_locked") else SOURCE_PRIORITY.get(
            str(f.get("source_kind") or ""), 6)
        return (tier, -int(f.get("valid_from") or 0), -float(f.get("created_at") or 0))

    return sorted(live, key=key)[0]


def state_at(scope_key: str, entity_id: str, chapter: int, *,
             include_planned: bool = False,
             db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """时点状态：只带该章已生效、未失效的事实，写早期章节绝不带未来状态。
    planned 默认不进（大纲计划不是已发生事实），retconned/stale 永不进。"""
    scope = normalize_novel_scope(scope_key)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM story_entities WHERE id = ? AND scope_key = ?",
                           (entity_id, scope)).fetchone()
        if row is None:
            return {"entity": None, "chapter": chapter, "attributes": {},
                    "facts": [], "relations": [], "resources": [], "aliases": []}
        entity = _entity_row(row, conn)
        statuses = ("confirmed", "planned") if include_planned else ("confirmed",)
        marks = ",".join("?" * len(statuses))
        rows = conn.execute(
            f"SELECT * FROM story_facts WHERE scope_key = ? AND entity_id = ? "
            f"AND status IN ({marks}) AND stale = 0 AND valid_from <= ? "
            f"AND (valid_to IS NULL OR valid_to >= ?) ORDER BY valid_from",
            (scope, entity_id, *statuses, chapter, chapter)).fetchall()
    facts = [_fact_row(r) for r in rows]
    by_attr: dict[str, list[dict[str, Any]]] = {}
    for f in facts:
        by_attr.setdefault(f["attribute"], []).append(f)
    attributes = {attr: resolve_conflict(fs)["value"]  # type: ignore[index]
                  for attr, fs in by_attr.items() if resolve_conflict(fs)}
    aliases = [a for a in entity["aliases"]
               if (a["valid_from"] is None or a["valid_from"] <= chapter)
               and (a["valid_to"] is None or a["valid_to"] >= chapter)]
    return {
        "entity": {k: entity[k] for k in
                   ("id", "scope_key", "type", "name", "stable_attrs",
                    "created_chapter", "retired_chapter")},
        "chapter": chapter, "attributes": attributes, "facts": facts,
        "aliases": aliases,
        "relations": relations_at(scope, entity_id, chapter, db_path=db_path),
        "resources": resource_ledger(scope, chapter, entity_id=entity_id,
                                     db_path=db_path),
    }


def retcon_fact(scope_key: str, fact_id: str, new_value: Any, *, chapter: int,
                reason: str = "", db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """吃书修正：旧事实标 retconned（不删历史），新事实按原生效章入账；
    直接/间接 depends_on 旧事实的下游事实标 stale 待复核。"""
    scope = normalize_novel_scope(scope_key)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM story_facts WHERE id = ? AND scope_key = ?",
                           (fact_id, scope)).fetchone()
        if row is None:
            return {"ok": False, "error": "fact not found"}
        old = _fact_row(row)
        new_id = add_fact(
            scope, old["entity_id"], old["attribute"], new_value,
            valid_from=old["valid_from"], valid_to=old["valid_to"],
            status="confirmed", source_kind="author_locked",
            source_ref=f"retcon@{chapter}:{reason}"[:200],
            scene_ref=old["scene_ref"], knowers=old["knowers"],
            author_locked=True, close_previous=False, _conn=conn)
        conn.execute(
            "UPDATE story_facts SET status = 'retconned', superseded_by = ? WHERE id = ?",
            (new_id, fact_id))
        # 下游失效：BFS 沿 depends_on 反向边
        all_facts = [_fact_row(r) for r in conn.execute(
            "SELECT * FROM story_facts WHERE scope_key = ?", (scope,))]
        stale_ids: list[str] = []
        frontier = {fact_id}
        while frontier:
            nxt = {f["id"] for f in all_facts
                   if f["id"] not in stale_ids and f["id"] != new_id
                   and frontier & set(f["depends_on"])}
            if not nxt:
                break
            stale_ids.extend(sorted(nxt))
            frontier = nxt
        for sid in stale_ids:
            conn.execute("UPDATE story_facts SET stale = 1 WHERE id = ?", (sid,))
        conn.commit()
    return {"ok": True, "old_fact_id": fact_id, "new_fact_id": new_id,
            "stale_fact_ids": stale_ids, "reason": reason}


# ---------------------------------------------------------------- 事件账
def record_event(scope_key: str, *, chapter: int, scene: str = "",
                 story_time: str = "", story_time_seq: Optional[float] = None,
                 location_entity_id: str = "", pov_entity_id: str = "",
                 participants: Optional[list] = None, cause: str = "",
                 outcome: str = "", state_changes: Optional[list] = None,
                 knowledge_changes: Optional[list] = None,
                 foreshadow_ops: Optional[list] = None,
                 open_promises: Optional[list] = None, summary: str = "",
                 source_ref: str = "", apply_state_changes: bool = False,
                 db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """录一场景事件。state_changes 默认只登记在事件上；apply 时才逐条入
    事实账（高风险变更应先走 story_consistency 写后审，不要直接 apply）。
    knowledge_changes/foreshadow_ops 始终落四账（知情/伏笔）。"""
    scope = normalize_novel_scope(scope_key)
    event_id = _uid("evt")
    applied: list[str] = []
    with _connect(db_path) as conn:
        write_seq = int(conn.execute(
            "SELECT COALESCE(MAX(write_seq), 0) + 1 FROM story_events "
            "WHERE scope_key = ?", (scope,)).fetchone()[0])
        conn.execute(
            "INSERT INTO story_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (event_id, scope, int(chapter), scene, story_time, story_time_seq,
             write_seq, location_entity_id, pov_entity_id,
             _dumps(participants or []), cause, outcome,
             _dumps(state_changes or []), _dumps(knowledge_changes or []),
             _dumps(foreshadow_ops or []), _dumps(open_promises or []),
             summary, source_ref, time.time()))
        for kc in knowledge_changes or []:
            _insert_knowledge(conn, scope, str(kc.get("topic") or ""),
                              str(kc.get("truth") or ""), str(kc.get("knower") or ""),
                              int(kc.get("learned_chapter") or chapter),
                              str(kc.get("secrecy") or "secret"),
                              source_ref or event_id)
        for op in foreshadow_ops or []:
            _apply_foreshadow_op(conn, scope, op, chapter, source_ref or event_id)
        if apply_state_changes:
            for ch in state_changes or []:
                applied.append(add_fact(
                    scope, str(ch["entity_id"]), str(ch["attribute"]),
                    ch.get("value"), valid_from=int(ch.get("valid_from") or chapter),
                    source_kind="confirmed_event",
                    source_ref=source_ref or event_id, scene_ref=scene,
                    knowers=ch.get("knowers"), depends_on=ch.get("depends_on"),
                    _conn=conn))
        conn.commit()
    return {"id": event_id, "write_seq": write_seq, "applied_fact_ids": applied}


def _event_row(row: sqlite3.Row) -> dict[str, Any]:
    ev = dict(row)
    for k in ("participants", "state_changes", "knowledge_changes",
              "foreshadow_ops", "open_promises"):
        ev[k] = _loads(ev[k], [])
    return ev


def list_events(scope_key: str, *, chapter_from: Optional[int] = None,
                chapter_to: Optional[int] = None, limit: int = 500,
                db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM story_events WHERE scope_key = ?"
    params: list[Any] = [normalize_novel_scope(scope_key)]
    if chapter_from is not None:
        sql += " AND chapter >= ?"
        params.append(chapter_from)
    if chapter_to is not None:
        sql += " AND chapter <= ?"
        params.append(chapter_to)
    sql += " ORDER BY chapter, write_seq LIMIT ?"
    params.append(max(1, min(int(limit), 2000)))
    with _connect(db_path) as conn:
        return [_event_row(r) for r in conn.execute(sql, params)]


def timeline(scope_key: str, *, order: str = "chapter",
             db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """时间账：故事时间序 / 章节序 / 写作序三者分开，不互相冒充。
    倒叙/插叙靠 story_time_seq 与 chapter 不一致来表达。"""
    events = list_events(scope_key, limit=2000, db_path=db_path)
    if order == "story_time":
        return sorted(events, key=lambda e: (
            e["story_time_seq"] is None, e["story_time_seq"] or 0, e["chapter"]))
    if order == "write":
        return sorted(events, key=lambda e: e["write_seq"])
    return sorted(events, key=lambda e: (e["chapter"], e["write_seq"]))


def open_promises(scope_key: str, *, up_to_chapter: Optional[int] = None,
                  db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    out = []
    for ev in list_events(scope_key, chapter_to=up_to_chapter, db_path=db_path):
        for p in ev["open_promises"]:
            out.append({"chapter": ev["chapter"], "event_id": ev["id"],
                        "promise": p})
    return out


# ---------------------------------------------------------------- 知情账
def _insert_knowledge(conn: sqlite3.Connection, scope: str, topic: str,
                      truth: str, knower: str, learned_chapter: int,
                      secrecy: str, source_ref: str) -> str:
    kid = _uid("know")
    conn.execute("INSERT INTO story_knowledge VALUES (?,?,?,?,?,?,?,?)",
                 (kid, scope, topic, truth, knower, int(learned_chapter),
                  secrecy, source_ref))
    return kid


def add_knowledge(scope_key: str, *, topic: str, truth: str = "", knower: str,
                  learned_chapter: int, secrecy: str = "secret",
                  source_ref: str = "",
                  db_path: Optional[str | Path] = None) -> str:
    """knower = 实体 id / reader / author_secret。author_secret 只作者可见，
    不进角色与读者视角；objective 真相本身用 knower='objective' 登记。"""
    with _connect(db_path) as conn:
        kid = _insert_knowledge(conn, normalize_novel_scope(scope_key), topic,
                                truth, knower, learned_chapter, secrecy, source_ref)
        conn.commit()
    return kid


def knowledge_for(scope_key: str, knower: str, chapter: int, *,
                  db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """某知情者在该章已知的信息（learned_chapter <= chapter）。
    角色查不到 author_secret，读者查不到未揭示给读者的秘密——隔离靠
    knower 分账，不靠提示词自觉。"""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM story_knowledge WHERE scope_key = ? AND knower = ? "
            "AND learned_chapter <= ? ORDER BY learned_chapter",
            (normalize_novel_scope(scope_key), knower, chapter)).fetchall()
    return [dict(r) for r in rows]


def knowledge_ledger(scope_key: str, chapter: int, *,
                     protagonist_id: str = "",
                     db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """知情账全景：客观真相 / 主角 / 各配角 / 读者 / 作者保密，五栏分开。"""
    scope = normalize_novel_scope(scope_key)
    with _connect(db_path) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM story_knowledge WHERE scope_key = ? "
            "AND learned_chapter <= ? ORDER BY learned_chapter", (scope, chapter))]
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r["knower"] not in (OBJECTIVE, READER, AUTHOR_SECRET):
            by_entity.setdefault(r["knower"], []).append(r)
    return {
        "chapter": chapter,
        "objective": [r for r in rows if r["knower"] == OBJECTIVE],
        "protagonist": by_entity.get(protagonist_id, []) if protagonist_id else [],
        "by_entity": by_entity,
        "reader": [r for r in rows if r["knower"] == READER],
        "author_secret": [r for r in rows if r["knower"] == AUTHOR_SECRET],
    }


# ---------------------------------------------------------------- 伏笔账
def _apply_foreshadow_op(conn: sqlite3.Connection, scope: str, op: dict,
                         chapter: int, source_ref: str) -> None:
    action = str(op.get("action") or "plant")
    if action == "plant":
        conn.execute(
            "INSERT INTO story_foreshadows VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (_uid("fore"), scope, str(op.get("title") or ""), chapter,
             _dumps(op.get("clues") or []), op.get("payoff_from"),
             op.get("payoff_to"), chapter, "open",
             _dumps(op.get("related_entities") or []), source_ref))
        return
    fid = str(op.get("foreshadow_id") or "")
    row = conn.execute("SELECT * FROM story_foreshadows WHERE id = ? AND scope_key = ?",
                       (fid, scope)).fetchone()
    if row is None:
        return
    clues = _loads(row["clues"], [])
    if op.get("clue"):
        clues.append({"chapter": chapter, "note": str(op["clue"])})
    status = {"advance": "advanced", "payoff": "paid",
              "abandon": "abandoned"}.get(action, row["status"])
    conn.execute(
        "UPDATE story_foreshadows SET clues = ?, last_touched = ?, status = ? "
        "WHERE id = ?", (_dumps(clues), chapter, status, fid))


def plant_foreshadow(scope_key: str, *, title: str, planted_chapter: int,
                     payoff_from: Optional[int] = None,
                     payoff_to: Optional[int] = None,
                     related_entities: Optional[list] = None,
                     source_ref: str = "",
                     db_path: Optional[str | Path] = None) -> str:
    fid = _uid("fore")
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO story_foreshadows VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (fid, normalize_novel_scope(scope_key), title, int(planted_chapter),
             "[]", payoff_from, payoff_to, int(planted_chapter), "open",
             _dumps(related_entities or []), source_ref))
        conn.commit()
    return fid


def touch_foreshadow(scope_key: str, foreshadow_id: str, *, chapter: int,
                     action: str = "advance", clue: str = "",
                     db_path: Optional[str | Path] = None) -> bool:
    with _connect(db_path) as conn:
        before = conn.execute("SELECT 1 FROM story_foreshadows WHERE id = ?",
                              (foreshadow_id,)).fetchone()
        if before is None:
            return False
        _apply_foreshadow_op(conn, normalize_novel_scope(scope_key),
                             {"action": action, "foreshadow_id": foreshadow_id,
                              "clue": clue}, chapter, "")
        conn.commit()
    return True


def foreshadow_ledger(scope_key: str, current_chapter: int, *,
                      due_within: int = 20,
                      db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """伏笔账：埋设/线索/回收窗口/最近触碰/状态；overdue=已过窗口未回收，
    due_soon=窗口临近。已回收/已弃不报到期。"""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM story_foreshadows WHERE scope_key = ? "
            "ORDER BY planted_chapter",
            (normalize_novel_scope(scope_key),)).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["clues"] = _loads(item["clues"], [])
        item["related_entities"] = _loads(item["related_entities"], [])
        live = item["status"] in ("open", "advanced")
        item["overdue"] = bool(live and item["payoff_to"] is not None
                               and current_chapter > item["payoff_to"])
        item["due_soon"] = bool(live and item["payoff_to"] is not None
                                and not item["overdue"]
                                and item["payoff_to"] - current_chapter <= due_within)
        item["untouched_chapters"] = current_chapter - int(item["last_touched"])
        out.append(item)
    return out


# ---------------------------------------------------------------- 资源账
def add_resource(scope_key: str, entity_id: str, *, kind: str, label: str = "",
                 amount: Optional[float] = None, unit: str = "",
                 valid_from: int, valid_to: Optional[int] = None,
                 status: str = "confirmed", source_ref: str = "",
                 close_previous: bool = True,
                 db_path: Optional[str | Path] = None) -> str:
    """资源账条目：境界/寿命/钱/丹药/兵力/领地/冷却/代价。同实体同类
    同 label 新条目关闭旧条目（余额变化留历史）。"""
    scope = normalize_novel_scope(scope_key)
    rid = _uid("res")
    with _connect(db_path) as conn:
        if close_previous and valid_to is None:
            conn.execute(
                "UPDATE story_resources SET valid_to = ? WHERE scope_key = ? "
                "AND entity_id = ? AND kind = ? AND label = ? "
                "AND valid_to IS NULL AND valid_from < ?",
                (valid_from - 1, scope, entity_id, kind, label, valid_from))
        conn.execute(
            "INSERT INTO story_resources VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (rid, scope, entity_id, kind if kind in RESOURCE_KINDS else "other",
             label, amount, unit, int(valid_from), valid_to,
             status if status in FACT_STATUSES else "confirmed", source_ref))
        conn.commit()
    return rid


def resource_ledger(scope_key: str, chapter: int, *,
                    entity_id: str = "",
                    db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    sql = ("SELECT * FROM story_resources WHERE scope_key = ? "
           "AND status = 'confirmed' AND valid_from <= ? "
           "AND (valid_to IS NULL OR valid_to >= ?)")
    params: list[Any] = [normalize_novel_scope(scope_key), chapter, chapter]
    if entity_id:
        sql += " AND entity_id = ?"
        params.append(entity_id)
    sql += " ORDER BY entity_id, kind, label"
    with _connect(db_path) as conn:
        return [dict(r) for r in conn.execute(sql, params)]


# ---------------------------------------------------------------- 待确认/总览
def add_pending_change(scope_key: str, chapter: int, change: dict, *,
                       risk: str = "high", reason: str = "",
                       conflict: Optional[dict] = None,
                       db_path: Optional[str | Path] = None) -> str:
    pid = _uid("pend")
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO story_pending_changes VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, normalize_novel_scope(scope_key), int(chapter), _dumps(change),
             risk, reason, _dumps(conflict or {}), "pending", time.time(), None))
        conn.commit()
    return pid


def list_pending_changes(scope_key: str, *, status: str = "pending",
                         db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM story_pending_changes WHERE scope_key = ? AND status = ? "
            "ORDER BY created_at", (normalize_novel_scope(scope_key), status)).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["change"] = _loads(item.pop("change_json"), {})
        item["conflict"] = _loads(item.pop("conflict_json"), {})
        out.append(item)
    return out


def decide_pending_change(pending_id: str, *, approve: bool,
                          db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """确认→按变更内容入事实账；拒绝→只标状态。两者都不删记录。"""
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM story_pending_changes WHERE id = ?",
                           (pending_id,)).fetchone()
        if row is None or row["status"] != "pending":
            return {"ok": False, "error": "pending change not found or decided"}
        change = _loads(row["change_json"], {})
        fact_id = ""
        if approve:
            fact_id = add_fact(
                row["scope_key"], str(change["entity_id"]),
                str(change["attribute"]), change.get("value"),
                valid_from=int(change.get("valid_from") or row["chapter"]),
                source_kind=str(change.get("source_kind") or "confirmed_event"),
                source_ref=str(change.get("source_ref") or pending_id),
                scene_ref=str(change.get("scene_ref") or ""),
                knowers=change.get("knowers"), depends_on=change.get("depends_on"),
                _conn=conn)
        conn.execute(
            "UPDATE story_pending_changes SET status = ?, decided_at = ? WHERE id = ?",
            ("confirmed" if approve else "rejected", time.time(), pending_id))
        conn.commit()
    return {"ok": True, "status": "confirmed" if approve else "rejected",
            "fact_id": fact_id}


def overview(scope_key: str, *, db_path: Optional[str | Path] = None) -> dict[str, Any]:
    scope = normalize_novel_scope(scope_key)
    with _connect(db_path) as conn:
        def count(table: str, extra: str = "") -> int:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE scope_key = ? {extra}",
                (scope,)).fetchone()[0])

        return {
            "scope_key": scope,
            "entities": count("story_entities"),
            "facts": count("story_facts"),
            "events": count("story_events"),
            "foreshadows_open": count(
                "story_foreshadows", "AND status IN ('open','advanced')"),
            "knowledge": count("story_knowledge"),
            "resources": count("story_resources"),
            "pending_changes": count("story_pending_changes",
                                     "AND status = 'pending'"),
            "stale_facts": count("story_facts", "AND stale = 1"),
        }
