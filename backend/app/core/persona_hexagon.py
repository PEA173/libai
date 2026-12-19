# -*- coding: utf-8 -*-
"""Aris P1 · 六边形人设（Persona Hexagon）无跳帧演变。

六维（直接/主动/细致/温暖/幽默/探索）0–100，按场景（global/novel/
incubation/ranking/cover/code/general 等 scene key）分别存一份形状，
互不污染。演变纪律（方案 §9.3「无跳帧」）：
- 单次信号每维最多移动 1.2 点；同一维度单日自动累计最多 3 点；
- 锁定维度完全不动；核心层（系统宪法口径）不可自动改，本模块只读暴露；
- 连续反向信号先抵消候选动量，再移动图形，避免来回摆动；
- 明确指令形成目标值分步靠近（每步仍受单次/单日上限）；
- 作者在管理页手动设定才允许直接生效，并同步更新基准；
- 长期无信号缓慢回作者设定基准；
- 每次移动保存证据/旧值/新值/场景/来源模型与版本，可回滚到任一版本
  （回滚本身生成新版本，历史不抹除）。
数值与版本存梨白本地 sqlite（与 P0 注册表同库同风格），换模型不换人格；
信号标注来源模型，某模型造成的偏差不直接学成人格（由调用方只喂强信号）。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

DIMENSIONS = ("direct", "proactive", "detail", "warmth", "humor", "explore")
DIMENSION_LABELS = {
    "direct": "直接", "proactive": "主动", "detail": "细致",
    "warmth": "温暖", "humor": "幽默", "explore": "探索",
}
SCENES = ("global", "novel", "incubation", "ranking", "cover", "code", "general")
SCENE_LABELS = {
    "global": "全局", "novel": "写作", "incubation": "孵化",
    "ranking": "扫榜", "cover": "封面", "code": "代码", "general": "通用",
}
# 各场景作者基准（首次访问时种子；手动设定会更新基准，已有用户值不覆盖）。
# global 初值 2026-12-19 按毛泽东思想方法人设稿作者批准：
# 直接80/主动70/细致75/温暖60/幽默45/探索75。
DEFAULT_BASELINE: dict[str, dict[str, float]] = {
    "global":     {"direct": 80, "proactive": 70, "detail": 75, "warmth": 60, "humor": 45, "explore": 75},
    "novel":      {"direct": 68, "proactive": 58, "detail": 74, "warmth": 60, "humor": 42, "explore": 70},
    "incubation": {"direct": 70, "proactive": 66, "detail": 64, "warmth": 55, "humor": 40, "explore": 76},
    "ranking":    {"direct": 78, "proactive": 60, "detail": 72, "warmth": 45, "humor": 30, "explore": 52},
    "cover":      {"direct": 64, "proactive": 58, "detail": 62, "warmth": 58, "humor": 48, "explore": 72},
    "code":       {"direct": 80, "proactive": 64, "detail": 82, "warmth": 42, "humor": 28, "explore": 50},
    "general":    {"direct": 70, "proactive": 62, "detail": 66, "warmth": 58, "humor": 42, "explore": 60},
}
# 核心层：系统宪法口径，只读、不可自动改（方案 §8.1/§9.3）。
CORE_LAYER = {
    "identity_base": "人格底色锁定：梨白的同路人——懂创作、靠得住、有主见、不抢戏；学习与六边形演变不得改写底色（见 contracts/persona/identity-core.md）",
    "honesty": "事实优先于人设一致性，未验证明说未验证",
    "no_flattery": "不学习讨好、操纵、隐瞒失败",
    "report": "长任务主动汇报进度与结果，失败如实上报",
    "consent": "高消耗/不可逆改动先报体量等作者点头",
    "body_privacy": "章节正文不自动进模型，只有显式引用才进",
}
# 历史种子（已被新基准取代）。存量档案若仍是 untouched 旧种子
# （values==baseline==旧种子、无任何变更记录；锁/解锁不算调整），说明作者
# 从未手动调过、学习也从未移动过，读取时自动对齐新种子；
# 只要作者手动改过（baseline 变）或学习移动过（values 变/有变更），
# 一律不动，不覆盖作者的值。
LEGACY_SEEDS: dict[str, dict[str, float]] = {
    "global": {"direct": 72, "proactive": 62, "detail": 68,
               "warmth": 55, "humor": 38, "explore": 58},
}
SINGLE_SIGNAL_CAP = 1.2
DAILY_CAP = 3.0
DECAY_IDLE_DAYS = 14.0
DECAY_PER_DAY = 0.05
DECAY_MAX_PER_CALL = 0.5
_SCENE_RE = re.compile(r"[^a-z0-9_-]+")


def resolve_scene(scope_key: str = "", page_path: str = "") -> str:
    """场景自动判定单一真源（2026-12-19 用户拍板：不手动设置、自适应）。

    归属优先（作品内对话=写作、孵化/熔炼=孵化），其次当前页面
    （扫榜/封面/插件开发/编辑器），其余落全局基准。设置页手动选择器
    已下线；对话注入与学习信号都走本函数，保证同轮同场景。
    """
    scope = str(scope_key or "")
    if scope.startswith("novel:"):
        return "novel"
    if scope.startswith(("project:", "fusion:")):
        return "incubation"
    page = str(page_path or "").lower()
    if page.startswith("/ranking"):
        return "ranking"
    if page.startswith(("/cover", "/cover-studio")):
        return "cover"
    if page.startswith("/incubate"):
        return "incubation"
    if page.startswith(("/editor", "/novel", "/read", "/outline",
                        "/narrative", "/bookshelf")):
        return "novel"
    if page.startswith(("/plugins", "/mcp", "/browser")):
        return "code"
    return "global"


def normalize_scene(scene: Any) -> str:
    s = _SCENE_RE.sub("-", str(scene or "global").strip().lower()).strip("-")
    return s[:40] or "global"


def _clamp(v: float) -> float:
    return round(max(0.0, min(100.0, float(v))), 2)


def _day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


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
        CREATE TABLE IF NOT EXISTS persona_hexagon_state (
            scene TEXT PRIMARY KEY,
            values_json TEXT NOT NULL,
            baseline_json TEXT NOT NULL,
            locked_json TEXT NOT NULL DEFAULT '[]',
            targets_json TEXT NOT NULL DEFAULT '{}',
            momentum_json TEXT NOT NULL DEFAULT '{}',
            paused INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            last_signal_at REAL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS persona_hexagon_versions (
            id TEXT PRIMARY KEY,
            scene TEXT NOT NULL,
            version INTEGER NOT NULL,
            values_json TEXT NOT NULL,
            baseline_json TEXT NOT NULL,
            locked_json TEXT NOT NULL DEFAULT '[]',
            reason TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            source_model TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            UNIQUE(scene, version)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS persona_hexagon_changes (
            id TEXT PRIMARY KEY,
            scene TEXT NOT NULL,
            dimension TEXT NOT NULL,
            old_value REAL NOT NULL,
            new_value REAL NOT NULL,
            delta REAL NOT NULL,
            evidence TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            source_model TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL,
            day TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hex_changes_scene_day "
        "ON persona_hexagon_changes(scene, dimension, day)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hex_versions_scene "
        "ON persona_hexagon_versions(scene, version)"
    )
    conn.commit()


def _baseline_for(scene: str) -> dict[str, float]:
    base = DEFAULT_BASELINE.get(scene) or DEFAULT_BASELINE["global"]
    return {d: float(base[d]) for d in DIMENSIONS}


def _migrate_legacy_seed(conn: sqlite3.Connection, scene: str,
                         row: sqlite3.Row, now: float) -> sqlite3.Row:
    """untouched 旧种子存量对齐新基准（见 LEGACY_SEEDS 注释）。

    判定从严：version=1 且 values 与 baseline 都逐维等于旧种子，
    且变更表无该场景记录。任一不符原样返回，绝不覆盖作者调过的值。
    迁移生成新版本（source=seed-upgrade），旧值留在版本历史可回滚。
    """
    legacy = LEGACY_SEEDS.get(scene)
    if not legacy:
        return row
    try:
        values = json.loads(row["values_json"])
        baseline = json.loads(row["baseline_json"])
    except (TypeError, ValueError):
        return row
    for dim in DIMENSIONS:
        if float(values.get(dim, -1)) != float(legacy[dim]):
            return row
        if float(baseline.get(dim, -1)) != float(legacy[dim]):
            return row
    changed = conn.execute(
        "SELECT COUNT(*) FROM persona_hexagon_changes WHERE scene = ?",
        (scene,),
    ).fetchone()[0]
    if changed:
        return row
    # 锁/解锁只增版本不动数值，仍算 untouched（变更表为空已把关）。
    # 原子更新防并行请求（hexagon/versions/changes 同时读）竞态重复迁移。
    base = _baseline_for(scene)
    locked = [d for d in json.loads(row["locked_json"] or "[]")
              if d in DIMENSIONS]
    new_version = int(row["version"]) + 1
    cur = conn.execute(
        "UPDATE persona_hexagon_state SET values_json = ?, baseline_json = ?, "
        "version = ?, updated_at = ? WHERE scene = ? AND version = ? "
        "AND values_json = ?",
        (json.dumps(base), json.dumps(base), new_version, now, scene,
         int(row["version"]), row["values_json"]),
    )
    if cur.rowcount == 0:
        conn.commit()
        return conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
    conn.execute(
        "INSERT OR IGNORE INTO persona_hexagon_versions (id, scene, version, "
        "values_json, baseline_json, locked_json, reason, source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'seed-upgrade', ?)",
        (f"phv-{uuid.uuid4().hex[:12]}", scene, new_version, json.dumps(base),
         json.dumps(base), json.dumps(locked),
         "种子升级：未手动调整的旧初值对齐新基准", now),
    )
    conn.commit()
    logger.info("[persona_hexagon] %s 旧种子存量已对齐新基准", scene)
    return conn.execute(
        "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
    ).fetchone()


def _seed(conn: sqlite3.Connection, scene: str, now: float) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
    ).fetchone()
    if row is not None:
        return _migrate_legacy_seed(conn, scene, row, now)
    base = _baseline_for(scene)
    conn.execute(
        "INSERT INTO persona_hexagon_state (scene, values_json, baseline_json, "
        "version, updated_at) VALUES (?, ?, ?, 1, ?)",
        (scene, json.dumps(base), json.dumps(base), now),
    )
    conn.execute(
        "INSERT INTO persona_hexagon_versions (id, scene, version, values_json, "
        "baseline_json, reason, source, created_at) VALUES (?, ?, 1, ?, ?, ?, 'seed', ?)",
        (f"phv-{uuid.uuid4().hex[:12]}", scene, json.dumps(base),
         json.dumps(base), "初始基准", now),
    )
    conn.commit()
    return conn.execute(
        "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
    ).fetchone()


def _state_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    scene = str(row["scene"])
    values = {d: _clamp(json.loads(row["values_json"]).get(d, 50)) for d in DIMENSIONS}
    baseline = {d: _clamp(json.loads(row["baseline_json"]).get(d, 50)) for d in DIMENSIONS}
    prev = conn.execute(
        "SELECT values_json FROM persona_hexagon_versions WHERE scene = ? "
        "AND version < ? ORDER BY version DESC LIMIT 1",
        (scene, int(row["version"])),
    ).fetchone()
    previous = (
        {d: _clamp(json.loads(prev["values_json"]).get(d, baseline[d])) for d in DIMENSIONS}
        if prev else dict(baseline)
    )
    return {
        "scene": scene,
        "scene_label": SCENE_LABELS.get(scene, scene),
        "dimensions": [
            {"key": d, "label": DIMENSION_LABELS[d]} for d in DIMENSIONS
        ],
        "values": values,
        "baseline": baseline,
        "previous": previous,
        "locked": [d for d in json.loads(row["locked_json"] or "[]") if d in DIMENSIONS],
        "targets": {k: _clamp(v) for k, v in json.loads(row["targets_json"] or "{}").items()
                    if k in DIMENSIONS},
        "momentum": {k: round(float(v), 2)
                     for k, v in json.loads(row["momentum_json"] or "{}").items()
                     if k in DIMENSIONS},
        "paused": bool(row["paused"]),
        "version": int(row["version"]),
        "last_signal_at": row["last_signal_at"],
        "updated_at": row["updated_at"],
        "scenes": [{"key": s, "label": SCENE_LABELS[s]} for s in SCENES],
        "core_layer": dict(CORE_LAYER),
        "caps": {"single_signal": SINGLE_SIGNAL_CAP, "daily": DAILY_CAP},
    }


def get_hexagon(scene: str = "global", *, db_path: Optional[str | Path] = None) -> dict[str, Any]:
    scene = normalize_scene(scene)
    with _connect(db_path) as conn:
        return _state_dict(conn, _seed(conn, scene, time.time()))


def _snapshot(conn: sqlite3.Connection, scene: str, *, values: dict[str, float],
              baseline: dict[str, float], locked: list[str], reason: str,
              source: str, source_model: str, evidence: str, now: float) -> int:
    row = conn.execute(
        "SELECT version FROM persona_hexagon_state WHERE scene = ?", (scene,)
    ).fetchone()
    version = int(row["version"]) + 1
    conn.execute(
        "UPDATE persona_hexagon_state SET values_json = ?, baseline_json = ?, "
        "locked_json = ?, version = ?, updated_at = ? WHERE scene = ?",
        (json.dumps(values), json.dumps(baseline), json.dumps(locked),
         version, now, scene),
    )
    conn.execute(
        "INSERT INTO persona_hexagon_versions (id, scene, version, values_json, "
        "baseline_json, locked_json, reason, source, source_model, evidence, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"phv-{uuid.uuid4().hex[:12]}", scene, version, json.dumps(values),
         json.dumps(baseline), json.dumps(locked), reason[:200], source,
         source_model[:120], evidence[:500], now),
    )
    return version


def _log_changes(conn: sqlite3.Connection, scene: str, applied: dict[str, tuple[float, float]],
                 *, evidence: str, source: str, source_model: str,
                 version: int, now: float) -> None:
    for dim, (old, new) in applied.items():
        conn.execute(
            "INSERT INTO persona_hexagon_changes (id, scene, dimension, old_value, "
            "new_value, delta, evidence, source, source_model, version, day, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"phc-{uuid.uuid4().hex[:12]}", scene, dim, old, new,
             round(new - old, 2), evidence[:500], source, source_model[:120],
             version, _day_of(now), now),
        )


def _daily_used(conn: sqlite3.Connection, scene: str, dim: str, now: float) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(ABS(delta)), 0) FROM persona_hexagon_changes "
        "WHERE scene = ? AND dimension = ? AND day = ? "
        "AND source NOT IN ('manual', 'rollback', 'decay', 'seed')",
        (scene, dim, _day_of(now)),
    ).fetchone()
    return float(row[0] or 0)


def apply_signal(
    scene: str = "global",
    deltas: Optional[dict[str, float]] = None,
    *,
    targets: Optional[dict[str, float]] = None,
    evidence: str = "",
    source: str = "correction",
    source_model: str = "",
    now: Optional[float] = None,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """喂一条强信号（作者纠正/重复选择/明确指令/结果反馈）。

    deltas: 每维期望移动点数，实际受单次 1.2 / 单日 3 / 锁定 / 动量抵消约束。
    targets: 明确指令目标值——存为目标并分步靠近一步（同样受上限约束）。
    返回 {state, applied: {dim: 实际delta}, skipped: {dim: 原因}}。
    """
    scene = normalize_scene(scene)
    now = float(now if now is not None else time.time())
    deltas = dict(deltas or {})
    with _connect(db_path) as conn:
        state = _state_dict(conn, _seed(conn, scene, now))
        values, baseline, locked = state["values"], state["baseline"], state["locked"]
        momentum = dict(state["momentum"])
        stored_targets = dict(state["targets"])
        if targets:
            for dim, tgt in targets.items():
                if dim in DIMENSIONS:
                    stored_targets[dim] = _clamp(tgt)
                    gap = stored_targets[dim] - values[dim]
                    if abs(gap) > 0.01:
                        deltas[dim] = gap  # 分步靠近：下面统一按上限裁剪
        applied: dict[str, tuple[float, float]] = {}
        skipped: dict[str, str] = {}
        if state["paused"] and source != "manual":  # 关自动学习=全挡，手动设定走 set_manual
            return {"state": state, "applied": {},
                    "skipped": {d: "paused" for d in deltas}}
        for dim, raw in deltas.items():
            if dim not in DIMENSIONS:
                skipped[dim] = "unknown_dimension"
                continue
            if dim in locked:
                skipped[dim] = "locked"
                continue
            want = max(-SINGLE_SIGNAL_CAP, min(SINGLE_SIGNAL_CAP, float(raw)))
            mom = float(momentum.get(dim, 0.0))
            effective = want
            if mom and want and (mom > 0) != (want > 0):
                # 反向信号先抵消候选动量，剩余部分才移动图形
                cancel = min(abs(mom), abs(want))
                effective = (abs(want) - cancel) * (1 if want > 0 else -1)
            remaining = max(0.0, DAILY_CAP - _daily_used(conn, scene, dim, now))
            if abs(effective) > remaining:
                effective = remaining * (1 if effective > 0 else -1)
            momentum[dim] = round(max(-DAILY_CAP, min(DAILY_CAP, mom + want)), 2)
            new = _clamp(values[dim] + effective)
            if abs(new - values[dim]) < 0.005:
                skipped[dim] = "daily_cap" if remaining <= 0 else "momentum_cancelled"
                continue
            applied[dim] = (values[dim], new)
            values[dim] = new
        # 到达目标的维度清目标
        stored_targets = {d: t for d, t in stored_targets.items()
                          if abs(values[d] - t) > 0.01}
        conn.execute(
            "UPDATE persona_hexagon_state SET momentum_json = ?, targets_json = ?, "
            "last_signal_at = ? WHERE scene = ?",
            (json.dumps(momentum), json.dumps(stored_targets), now, scene),
        )
        if applied:
            version = _snapshot(
                conn, scene, values=values, baseline=baseline, locked=locked,
                reason=f"信号移动 {', '.join(applied)}", source=source,
                source_model=source_model, evidence=evidence, now=now,
            )
            _log_changes(conn, scene, applied, evidence=evidence, source=source,
                         source_model=source_model, version=version, now=now)
        conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {
            "state": _state_dict(conn, row),
            "applied": {d: round(new - old, 2) for d, (old, new) in applied.items()},
            "skipped": skipped,
        }


def advance_targets(scene: str = "global", *, now: Optional[float] = None,
                    db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """向已存目标再靠近一步（每轮/每日由集成方调用；受同一套上限）。"""
    state = get_hexagon(scene, db_path=db_path)
    if not state["targets"]:
        return {"state": state, "applied": {}, "skipped": {}}
    return apply_signal(scene, targets=dict(state["targets"]), source="explicit",
                        evidence="向明确指令目标分步靠近", now=now, db_path=db_path)


def set_manual(scene: str, values: dict[str, float], *, evidence: str = "作者手动设定",
               now: Optional[float] = None,
               db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """管理页手动设定：直接生效并同步基准（作者设定即新基准），生成新版本。
    锁定维度手动设定同样生效（锁定只挡自动学习）。"""
    scene = normalize_scene(scene)
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        state = _state_dict(conn, _seed(conn, scene, now))
        new_values, baseline = dict(state["values"]), dict(state["baseline"])
        applied: dict[str, tuple[float, float]] = {}
        for dim, raw in (values or {}).items():
            if dim not in DIMENSIONS:
                continue
            new = _clamp(raw)
            baseline[dim] = new
            if abs(new - new_values[dim]) >= 0.005:
                applied[dim] = (new_values[dim], new)
            new_values[dim] = new
        version = _snapshot(
            conn, scene, values=new_values, baseline=baseline,
            locked=state["locked"], reason="作者手动设定", source="manual",
            source_model="", evidence=evidence, now=now,
        )
        _log_changes(conn, scene, applied, evidence=evidence, source="manual",
                     source_model="", version=version, now=now)
        conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {"state": _state_dict(conn, row),
                "applied": {d: round(n - o, 2) for d, (o, n) in applied.items()}}


def set_locked(scene: str, dimension: str, locked: bool, *,
               now: Optional[float] = None,
               db_path: Optional[str | Path] = None) -> dict[str, Any]:
    scene = normalize_scene(scene)
    now = float(now if now is not None else time.time())
    if dimension not in DIMENSIONS:
        return {"ok": False, "error": "unknown_dimension"}
    with _connect(db_path) as conn:
        state = _state_dict(conn, _seed(conn, scene, now))
        locks = list(state["locked"])
        if locked and dimension not in locks:
            locks.append(dimension)
        if not locked and dimension in locks:
            locks.remove(dimension)
        _snapshot(conn, scene, values=state["values"], baseline=state["baseline"],
                  locked=locks, reason=f"{'锁定' if locked else '解锁'} {dimension}",
                  source="manual", source_model="", evidence="", now=now)
        conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {"ok": True, "state": _state_dict(conn, row)}


def set_paused(scene: str, paused: bool, *,
               db_path: Optional[str | Path] = None) -> dict[str, Any]:
    scene = normalize_scene(scene)
    with _connect(db_path) as conn:
        _seed(conn, scene, time.time())
        conn.execute(
            "UPDATE persona_hexagon_state SET paused = ? WHERE scene = ?",
            (1 if paused else 0, scene),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {"ok": True, "state": _state_dict(conn, row)}


def decay_toward_baseline(scene: str = "global", *, now: Optional[float] = None,
                          db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """长期无信号缓慢回基准：闲置超 DECAY_IDLE_DAYS 后按天小步回，
    单次调用每维最多 DECAY_MAX_PER_CALL，锁定维度不动。"""
    scene = normalize_scene(scene)
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        state = _state_dict(conn, _seed(conn, scene, now))
        last = state["last_signal_at"] or state["updated_at"]
        idle_days = max(0.0, (now - float(last)) / 86400.0)
        if idle_days <= DECAY_IDLE_DAYS:
            return {"state": state, "applied": {}, "idle_days": round(idle_days, 2)}
        step = min(DECAY_MAX_PER_CALL, (idle_days - DECAY_IDLE_DAYS) * DECAY_PER_DAY)
        values, applied = dict(state["values"]), {}
        for dim in DIMENSIONS:
            if dim in state["locked"]:
                continue
            gap = state["baseline"][dim] - values[dim]
            if abs(gap) < 0.01:
                continue
            move = max(-step, min(step, gap))
            new = _clamp(values[dim] + move)
            applied[dim] = (values[dim], new)
            values[dim] = new
        if applied:
            version = _snapshot(
                conn, scene, values=values, baseline=state["baseline"],
                locked=state["locked"], reason="长期无信号回基准", source="decay",
                source_model="", evidence=f"闲置 {idle_days:.1f} 天", now=now,
            )
            _log_changes(conn, scene, applied, evidence=f"闲置 {idle_days:.1f} 天",
                         source="decay", source_model="", version=version, now=now)
            conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {"state": _state_dict(conn, row),
                "applied": {d: round(n - o, 2) for d, (o, n) in applied.items()},
                "idle_days": round(idle_days, 2)}


def list_versions(scene: str = "global", *, limit: int = 50,
                  db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    scene = normalize_scene(scene)
    with _connect(db_path) as conn:
        _seed(conn, scene, time.time())
        rows = conn.execute(
            "SELECT * FROM persona_hexagon_versions WHERE scene = ? "
            "ORDER BY version DESC LIMIT ?",
            (scene, max(1, min(int(limit), 200))),
        ).fetchall()
    return [{
        "version": int(r["version"]), "scene": scene,
        "values": {d: _clamp(json.loads(r["values_json"]).get(d, 50)) for d in DIMENSIONS},
        "baseline": {d: _clamp(json.loads(r["baseline_json"]).get(d, 50)) for d in DIMENSIONS},
        "locked": json.loads(r["locked_json"] or "[]"),
        "reason": r["reason"], "source": r["source"],
        "source_model": r["source_model"], "evidence": r["evidence"],
        "created_at": r["created_at"],
    } for r in rows]


def list_changes(scene: str = "global", *, dimension: str = "", limit: int = 50,
                 db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """变更日志（顶点点击看证据用）。dimension 空=全部维度。"""
    scene = normalize_scene(scene)
    with _connect(db_path) as conn:
        _seed(conn, scene, time.time())
        if dimension in DIMENSIONS:
            rows = conn.execute(
                "SELECT * FROM persona_hexagon_changes WHERE scene = ? AND dimension = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (scene, dimension, max(1, min(int(limit), 200))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM persona_hexagon_changes WHERE scene = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (scene, max(1, min(int(limit), 200))),
            ).fetchall()
    return [dict(r) for r in rows]


def rollback(scene: str, version: int, *, now: Optional[float] = None,
             db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """回滚到任一历史版本：恢复其数值/基准/锁定，本身生成新版本。"""
    scene = normalize_scene(scene)
    now = float(now if now is not None else time.time())
    with _connect(db_path) as conn:
        state = _state_dict(conn, _seed(conn, scene, now))
        target = conn.execute(
            "SELECT * FROM persona_hexagon_versions WHERE scene = ? AND version = ?",
            (scene, int(version)),
        ).fetchone()
        if target is None:
            return {"ok": False, "error": "version_not_found", "state": state}
        values = {d: _clamp(json.loads(target["values_json"]).get(d, 50)) for d in DIMENSIONS}
        baseline = {d: _clamp(json.loads(target["baseline_json"]).get(d, 50)) for d in DIMENSIONS}
        locked = [d for d in json.loads(target["locked_json"] or "[]") if d in DIMENSIONS]
        applied = {d: (state["values"][d], values[d]) for d in DIMENSIONS
                   if abs(values[d] - state["values"][d]) >= 0.005}
        new_version = _snapshot(
            conn, scene, values=values, baseline=baseline, locked=locked,
            reason=f"回滚到 v{int(version)}", source="rollback",
            source_model="", evidence=f"回滚到 v{int(version)}", now=now,
        )
        _log_changes(conn, scene, applied, evidence=f"回滚到 v{int(version)}",
                     source="rollback", source_model="", version=new_version, now=now)
        conn.execute(
            "UPDATE persona_hexagon_state SET targets_json = '{}', momentum_json = '{}' "
            "WHERE scene = ?", (scene,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM persona_hexagon_state WHERE scene = ?", (scene,)
        ).fetchone()
        return {"ok": True, "state": _state_dict(conn, row),
                "rolled_back_to": int(version)}
