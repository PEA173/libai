# backend/app/services/skill_versioning.py
"""
技能版本层 —— effective_version / 版本历史 / 逐行 diff / 变更审计 / 内置派生副本。

为什么需要它:
    skill_api 既有的 skill_edit_log 只记「每次修改的前后全文 + diff 文本」，
    没有「当前生效版本号」的概念，无法按版本号取内容、无法两版互 diff、无法回滚。
    本模块补这一层，三张表：

        skill_version_entries   每个技能一行：effective_version（当前生效）+ 来源标记
        skill_versions          版本历史（永不删除，线性递增，带内容哈希）
        skill_version_audit     变更审计：谁在何时把 effective 从 A 改到 B、原因

语义（关键设计，不要改坏）:
    - 编辑内置技能 = **派生**新版本，不覆盖原版：内置原版作为 v1 永久留存（含内容哈希），
      条目来源从 builtin 翻成 user_copy 并记录 derived_from（内置→用户副本）。
    - 磁盘 skills/<id>/SKILL.md 始终承载 effective_version 的正文：技能唯一真源不变，
      运行时即刻生效（与 skill_defaults 的「恢复默认」并存，互不替代）。
    - 回滚 = 用目标版本内容**追加**一个新版本并置为生效（线性历史，绝不删除/覆盖任何版本，
      被回滚掉的那一版仍在历史里，可以再回滚过去）。
    - 版本号非法/不存在 → 抛 SkillVersionError，由 API 层转 HTTP 400。
    - 老技能兼容：库内没有任何版本记录时**惰性播种**——有 skill_defaults 快照时
      用快照做 v1（原版）+ 磁盘现状做 v2（历史编辑派生），没有快照时磁盘现状即 v1。
"""
import difflib
import hashlib
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiosqlite

import app.core.database as _database

logger = logging.getLogger(__name__)

# 来源标记
SOURCE_BUILTIN = "builtin"      # 仍是内置原版（未派生）
SOURCE_USER_COPY = "user_copy"  # 已派生：内置 → 用户副本

# 版本来源
ORIGIN_BUILTIN = "builtin"      # 内置原版
ORIGIN_DERIVED = "derived"      # 编辑派生
ORIGIN_RESTORE = "restore"      # 恢复默认 / 应用历史版本
ORIGIN_ROLLBACK = "rollback"    # 回滚到历史版本

ORIGIN_LABELS = {
    ORIGIN_BUILTIN: "内置原版",
    ORIGIN_DERIVED: "编辑派生",
    ORIGIN_RESTORE: "恢复默认",
    ORIGIN_ROLLBACK: "回滚",
}


class SkillVersionError(ValueError):
    """版本号非法或不存在（API 层转 400）。"""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_version_entries (
    skill_id TEXT PRIMARY KEY,
    effective_version INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'builtin',
    derived_from TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS skill_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'builtin',
    derived_from TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE(skill_id, version)
);
CREATE TABLE IF NOT EXISTS skill_version_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id TEXT NOT NULL,
    action TEXT NOT NULL,
    from_version INTEGER,
    to_version INTEGER,
    actor TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_skill_versions_sid ON skill_versions(skill_id);
CREATE INDEX IF NOT EXISTS idx_skill_version_audit_sid ON skill_version_audit(skill_id);
"""


# ============================================================
# 基础设施
# ============================================================

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def norm_body(text: str) -> str:
    """正文归一：统一换行 + 去首尾空白（版本内容与哈希都基于它）。"""
    return (text or "").replace("\r\n", "\n").strip()


def content_hash(text: str) -> str:
    """正文内容哈希（sha256，前端展示时自行截断）。"""
    return hashlib.sha256(norm_body(text).encode("utf-8")).hexdigest()


async def _default_standalone_db(name: str = "app") -> aiosqlite.Connection:
    """默认连接源：属性在**调用时**解析，测试可打 app.core.database 或本模块。"""
    return await _database.get_standalone_db(name)


# 模块级名字：保留 skill_versioning.get_standalone_db 这个 patch 点
get_standalone_db = _default_standalone_db


async def _connect() -> aiosqlite.Connection:
    """独立连接 + 自愈建表（调用方负责 close）。"""
    db = await get_standalone_db("app")
    try:
        for stmt in _SCHEMA.split(";"):
            if stmt.strip():
                await db.execute(stmt)
        await db.commit()
    except Exception as e:
        logger.error(f"[SkillVersioning] 建表失败: {e}")
        await db.close()
        raise
    return db


async def _audit(
    db: aiosqlite.Connection,
    skill_id: str,
    action: str,
    from_version: Optional[int],
    to_version: Optional[int],
    actor: str,
    reason: str,
    detail: str = "",
) -> None:
    await db.execute(
        """INSERT INTO skill_version_audit
           (skill_id, action, from_version, to_version, actor, reason, detail, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (skill_id, action, from_version, to_version, actor, reason, detail, _now()),
    )


async def _get_entry(db: aiosqlite.Connection, skill_id: str) -> Optional[Dict[str, Any]]:
    cur = await db.execute(
        """SELECT skill_id, effective_version, source, derived_from, created_at, updated_at
           FROM skill_version_entries WHERE skill_id = ?""",
        (skill_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return {
        "skill_id": row[0],
        "effective_version": int(row[1] or 0),
        "source": row[2] or SOURCE_BUILTIN,
        "derived_from": row[3] or "",
        "created_at": row[4] or "",
        "updated_at": row[5] or "",
    }


async def _max_version(db: aiosqlite.Connection, skill_id: str) -> int:
    cur = await db.execute(
        "SELECT MAX(version) FROM skill_versions WHERE skill_id = ?", (skill_id,)
    )
    row = await cur.fetchone()
    return int(row[0] or 0) if row else 0


async def _insert_version(
    db: aiosqlite.Connection,
    skill_id: str,
    version: int,
    body: str,
    author: str,
    summary: str,
    origin: str,
    derived_from: str = "",
) -> Dict[str, Any]:
    body_norm = norm_body(body)
    digest = content_hash(body_norm)
    created_at = _now()
    await db.execute(
        """INSERT INTO skill_versions
           (skill_id, version, content, content_hash, summary, author, origin, derived_from, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (skill_id, version, body_norm, digest, summary, author, origin, derived_from, created_at),
    )
    return {
        "skill_id": skill_id,
        "version": version,
        "content": body_norm,
        "content_hash": digest,
        "summary": summary,
        "author": author,
        "origin": origin,
        "derived_from": derived_from,
        "created_at": created_at,
    }


async def _get_version_row(db: aiosqlite.Connection, skill_id: str, version: int) -> Optional[Dict[str, Any]]:
    cur = await db.execute(
        """SELECT version, content, content_hash, summary, author, origin, derived_from, created_at
           FROM skill_versions WHERE skill_id = ? AND version = ?""",
        (skill_id, version),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return {
        "skill_id": skill_id,
        "version": int(row[0]),
        "content": row[1] or "",
        "content_hash": row[2] or "",
        "summary": row[3] or "",
        "author": row[4] or "",
        "origin": row[5] or ORIGIN_BUILTIN,
        "derived_from": row[6] or "",
        "created_at": row[7] or "",
    }


async def _ensure_seeded(
    db: aiosqlite.Connection,
    skill_id: str,
    current_body: str,
    legacy_original: str = "",
    actor: str = "system",
) -> Optional[Dict[str, Any]]:
    """惰性播种：库里没有该技能任何版本时，用磁盘现状（+ 默认快照）补齐历史。

    返回条目；当前正文为空且无可播种内容时返回 None（不建空版本）。
    """
    entry = await _get_entry(db, skill_id)
    if entry is not None:
        return entry

    body = norm_body(current_body)
    original = norm_body(legacy_original)
    if not body and not original:
        return None

    created_at = _now()
    effective = 0
    source = SOURCE_BUILTIN
    derived_from = ""

    if original and body and original != body:
        # 老技能：默认快照 = 内置原版（v1），迁移为派生副本（v2 = 磁盘现状）
        await _insert_version(
            db, skill_id, 1, original, "system",
            "内置原版（来自默认快照）", ORIGIN_BUILTIN,
        )
        effective = 2
        source = SOURCE_USER_COPY
        derived_from = f"builtin:{skill_id}@v1"
        await _insert_version(
            db, skill_id, 2, body, "system",
            "迁移：磁盘现状（历史编辑派生）", ORIGIN_DERIVED, derived_from,
        )
        await _audit(db, skill_id, "bootstrap", None, 1, actor, "迁移：内置原版入库", "")
        await _audit(
            db, skill_id, "migrate", 1, 2, actor,
            "迁移：既有编辑结果作为派生版本入库", f"derived_from={derived_from}",
        )
    else:
        await _insert_version(
            db, skill_id, 1, body or original, "system",
            "初始版本（磁盘现状入库）", ORIGIN_BUILTIN,
        )
        effective = 1
        await _audit(db, skill_id, "bootstrap", None, 1, actor, "初始版本入库", "")

    await db.execute(
        """INSERT INTO skill_version_entries
           (skill_id, effective_version, source, derived_from, created_at, updated_at)
           VALUES (?,?,?,?,?,?)""",
        (skill_id, effective, source, derived_from, created_at, created_at),
    )
    return await _get_entry(db, skill_id)


# ============================================================
# 对外能力
# ============================================================

async def list_versions(
    skill_id: str,
    current_body: str = "",
    legacy_original: str = "",
) -> Dict[str, Any]:
    """版本历史（新→旧）。当前正文用于老技能惰性播种。

    返回 {"skill_id", "effective_version", "source", "derived_from", "items": [...]}
    """
    db = await _connect()
    try:
        entry = await _ensure_seeded(db, skill_id, current_body, legacy_original)
        cur = await db.execute(
            """SELECT version, content, content_hash, summary, author, origin, derived_from, created_at
               FROM skill_versions WHERE skill_id = ? ORDER BY version DESC""",
            (skill_id,),
        )
        rows = await cur.fetchall()
        await db.commit()
    finally:
        await db.close()

    effective = int(entry["effective_version"]) if entry else 0
    items: List[Dict[str, Any]] = [
        {
            "version": int(r[0]),
            "content_len": len(r[1] or ""),
            "content_hash": r[2] or "",
            "summary": r[3] or "",
            "author": r[4] or "",
            "origin": r[5] or ORIGIN_BUILTIN,
            "origin_label": ORIGIN_LABELS.get(r[5] or "", r[5] or ""),
            "derived_from": r[6] or "",
            "created_at": r[7] or "",
            "is_effective": int(r[0]) == effective,
        }
        for r in rows
    ]
    return {
        "skill_id": skill_id,
        "effective_version": effective,
        "source": (entry or {}).get("source", SOURCE_BUILTIN),
        "derived_from": (entry or {}).get("derived_from", ""),
        "items": items,
    }


async def get_version(skill_id: str, version: int) -> Dict[str, Any]:
    """取单个版本（含正文）；不存在 → SkillVersionError。"""
    db = await _connect()
    try:
        row = await _get_version_row(db, skill_id, version)
    finally:
        await db.close()
    if row is None:
        raise SkillVersionError(f"版本 v{version} 不存在（技能 {skill_id}）")
    return row


def _parse_version(raw: Any, field: str = "version") -> int:
    """版本号解析：必须是正整数，否则 SkillVersionError（API 转 400）。"""
    text = str(raw or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+", text or ""):
        raise SkillVersionError(f"非法版本号: {raw!r}（{field} 必须是正整数）")
    value = int(text)
    if value <= 0:
        raise SkillVersionError(f"非法版本号: {raw!r}（{field} 必须 ≥ 1）")
    return value


def _diff_lines(diff_text: str) -> List[Dict[str, str]]:
    """把 unified diff 逐行分类，供前端着色渲染。"""
    lines: List[Dict[str, str]] = []
    for raw in diff_text.splitlines():
        if raw.startswith("+++") or raw.startswith("---"):
            kind = "header"
        elif raw.startswith("@@"):
            kind = "hunk"
        elif raw.startswith("+"):
            kind = "add"
        elif raw.startswith("-"):
            kind = "remove"
        else:
            kind = "context"
        lines.append({"type": kind, "text": raw})
    return lines


async def diff_versions(skill_id: str, version: Any, base: Any = None) -> Dict[str, Any]:
    """两版逐行 diff（统一格式）。base 缺省 = 目标版本的前一版。"""
    target_version = _parse_version(version, "version")
    db = await _connect()
    try:
        target = await _get_version_row(db, skill_id, target_version)
        if target is None:
            raise SkillVersionError(f"版本 v{target_version} 不存在（技能 {skill_id}）")
        if base is None or str(base).strip() == "":
            base_version = target_version - 1
            if base_version < 1:
                raise SkillVersionError(f"版本 v{target_version} 没有更早的版本可作 base")
        else:
            base_version = _parse_version(base, "base")
        base_row = await _get_version_row(db, skill_id, base_version)
        if base_row is None:
            raise SkillVersionError(f"base 版本 v{base_version} 不存在（技能 {skill_id}）")
    finally:
        await db.close()

    old_text = base_row["content"]
    new_text = target["content"]
    unified = "\n".join(difflib.unified_diff(
        old_text.splitlines(),
        new_text.splitlines(),
        fromfile=f"skill/{skill_id}@v{base_version}",
        tofile=f"skill/{skill_id}@v{target_version}",
        lineterm="",
    ))
    lines = _diff_lines(unified)
    return {
        "skill_id": skill_id,
        "base_version": base_version,
        "target_version": target_version,
        "base_content_hash": base_row["content_hash"],
        "target_content_hash": target["content_hash"],
        "diff": unified,
        "lines": lines,
        "added": sum(1 for x in lines if x["type"] == "add"),
        "removed": sum(1 for x in lines if x["type"] == "remove"),
    }


async def record_change(
    skill_id: str,
    before_body: str,
    after_body: str,
    actor: str = "settings_user",
    summary: str = "编辑派生",
    origin: str = ORIGIN_DERIVED,
    legacy_original: str = "",
) -> Dict[str, Any]:
    """把一次正文变更登记为新版本（内置技能 → 派生用户副本，不覆盖原版）。

    返回 {"changed", "version", "from_version", "effective_version", "source", "derived_from"}
    """
    after = norm_body(after_body)
    before = norm_body(before_body)
    db = await _connect()
    try:
        entry = await _ensure_seeded(db, skill_id, before, legacy_original)
        if entry is None:
            raise SkillVersionError(f"技能 {skill_id} 没有可登记的正文")
        current = await _get_version_row(db, skill_id, entry["effective_version"])
        if current is not None and current["content_hash"] == content_hash(after):
            await db.commit()
            return {
                "changed": False,
                "version": entry["effective_version"],
                "from_version": entry["effective_version"],
                "effective_version": entry["effective_version"],
                "source": entry["source"],
                "derived_from": entry["derived_from"],
            }

        from_version = entry["effective_version"]
        new_version = await _max_version(db, skill_id) + 1
        source = entry["source"]
        derived_from = entry["derived_from"]
        if source == SOURCE_BUILTIN:
            # 首次派生：内置 → 用户副本（原版 v1 仍在历史里，不被覆盖）
            source = SOURCE_USER_COPY
            derived_from = f"builtin:{skill_id}@v{from_version}"
        detail = ""
        if current is not None and current["content_hash"] != content_hash(before):
            detail = "磁盘正文与生效版本哈希不一致（疑似手工改动）"
            logger.warning(f"[SkillVersioning] {skill_id} v{from_version} 哈希与磁盘不一致，仍按新版本登记")

        await _insert_version(
            db, skill_id, new_version, after, actor, summary, origin, derived_from,
        )
        await db.execute(
            """UPDATE skill_version_entries
               SET effective_version = ?, source = ?, derived_from = ?, updated_at = ?
               WHERE skill_id = ?""",
            (new_version, source, derived_from, _now(), skill_id),
        )
        action = "derive" if origin == ORIGIN_DERIVED else origin
        await _audit(db, skill_id, action, from_version, new_version, actor, summary, detail)
        await db.commit()
    finally:
        await db.close()

    logger.info(f"[SkillVersioning] {skill_id} effective v{from_version} → v{new_version}（{origin}，{actor}）")
    return {
        "changed": True,
        "version": new_version,
        "from_version": from_version,
        "effective_version": new_version,
        "source": source,
        "derived_from": derived_from,
    }


async def rollback(
    skill_id: str,
    target_version: Any,
    actor: str = "settings_user",
    reason: str = "回滚到历史版本",
    current_body: str = "",
    legacy_original: str = "",
) -> Dict[str, Any]:
    """回滚到指定版本：用目标内容**追加**新版本并置为生效（不删除任何版本）。"""
    target = _parse_version(target_version, "version")
    db = await _connect()
    try:
        entry = await _ensure_seeded(db, skill_id, current_body or "", legacy_original)
        if entry is None:
            raise SkillVersionError(f"技能 {skill_id} 没有可回滚的版本")
        target_row = await _get_version_row(db, skill_id, target)
        if target_row is None:
            raise SkillVersionError(f"版本 v{target} 不存在（技能 {skill_id}）")
        from_version = entry["effective_version"]
        current = await _get_version_row(db, skill_id, from_version)
        if current is not None and current["content_hash"] == target_row["content_hash"]:
            await db.commit()
            return {
                "changed": False,
                "version": from_version,
                "effective_version": from_version,
                "from_version": from_version,
                "target_version": target,
                "content": target_row["content"],
                "source": entry["source"],
                "derived_from": entry["derived_from"],
            }

        new_version = await _max_version(db, skill_id) + 1
        source = entry["source"] if entry["source"] != SOURCE_BUILTIN else SOURCE_USER_COPY
        derived_from = entry["derived_from"] or f"builtin:{skill_id}@v{from_version}"
        await _insert_version(
            db, skill_id, new_version, target_row["content"], actor,
            f"回滚到 v{target}：{reason}", ORIGIN_ROLLBACK, derived_from,
        )
        await db.execute(
            """UPDATE skill_version_entries
               SET effective_version = ?, source = ?, derived_from = ?, updated_at = ?
               WHERE skill_id = ?""",
            (new_version, source, derived_from, _now(), skill_id),
        )
        await _audit(
            db, skill_id, "rollback", from_version, new_version, actor, reason,
            f"target_version=v{target}",
        )
        await db.commit()
    finally:
        await db.close()

    logger.info(f"[SkillVersioning] {skill_id} 回滚 v{from_version} → v{new_version}（目标 v{target}）")
    return {
        "changed": True,
        "version": new_version,
        "effective_version": new_version,
        "from_version": from_version,
        "target_version": target,
        "content": target_row["content"],
        "source": source,
        "derived_from": derived_from,
    }


async def list_audit(skill_id: str, limit: int = 50) -> Dict[str, Any]:
    """变更审计（新→旧）：谁在何时把 effective 从 A 改到 B、原因。"""
    db = await _connect()
    try:
        cur = await db.execute(
            """SELECT id, action, from_version, to_version, actor, reason, detail, created_at
               FROM skill_version_audit WHERE skill_id = ? ORDER BY id DESC LIMIT ?""",
            (skill_id, max(1, min(int(limit or 50), 200))),
        )
        rows = await cur.fetchall()
    finally:
        await db.close()
    return {"skill_id": skill_id, "items": [
        {
            "id": r[0],
            "action": r[1],
            "from_version": r[2],
            "to_version": r[3],
            "actor": r[4] or "",
            "reason": r[5] or "",
            "detail": r[6] or "",
            "created_at": r[7] or "",
        }
        for r in rows
    ]}
