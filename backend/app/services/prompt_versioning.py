# backend/app/services/prompt_versioning.py
"""
Prompt Registry — AI 能力层的 Prompt 版本控制（版本 / Diff / 发布 / 回滚 / 审计）

背景（8 层架构验收缺口）:
    既有 app/core/prompt_registry.py 只是「文件 → 文本」加载器，没有版本历史、
    Diff、发布门禁、回滚与审计；前端 Store 里的 versionHistory 数组同样不是版本控制。
    本模块提供真正的 Prompt Registry：

        prompt_entries     元数据：属于哪个功能/Skill、当前版本、已发布版本、生效通道
        prompt_versions    版本历史（永不删除）：内容、作者、原因、unified diff、评测分、状态
        prompt_audit_log   审计：谁在何时对哪个 Prompt 做了什么、从哪版到哪版

状态机: draft → evaluated → published → archived
        （回滚 = 用旧内容创建新版本并立即发布，线性历史，绝不销毁任何版本）

发布语义（关键设计）:
    publish 把该版本内容原子写入 config/prompts/{file}.md，既有同步 get_prompt()
    经 mtime 缓存自动读到新内容 —— 全站调用方零改动即刻生效（activation='prompt_file'）。
    功能硬编码、尚未接入 get_prompt 的 Prompt 标记 activation='pending_adoption'，
    注册表如实呈现「已受控但未生效」，不冒充已完成。

纪律:
    - 所有写操作落审计；所有异常带日志，无静默吞错
    - 评测分由 app/services/prompt_evaluation.py 经 record_eval_result() 回填
    - 发布可要求 require_eval=True（先评测后发布，未评分需 force 强制）
    - 发布门禁不信任 run 存的 passed：按当前默认阈值经 compute_gate 复算，
      防止跑评测时传宽松阈值（min_score=0）把低分 run 洗过门禁
"""
import asyncio
import difflib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

import app.core.database as _database
from app.core.prompt_registry import get_prompt
from app.core.paths import SKILLS_ROOT

logger = logging.getLogger(__name__)


async def _default_standalone_db(name: str = "app") -> aiosqlite.Connection:
    """默认连接源：属性在**调用时**解析到 app.core.database。

    仓库测试约定是打 `app.core.database.get_standalone_db`（见
    test_method_card_distill 夹具注释：模块顶层 import 会让补丁打不中、
    数据写进真库）。这里保持晚绑定，两种打点方式都生效：
    本模块 `get_standalone_db` 被直接 patch，或 database 模块被 patch。
    """
    return await _database.get_standalone_db(name)


# 模块级名字：保留 `prompt_versioning.get_standalone_db` 这个 patch 点
get_standalone_db = _default_standalone_db

# backend/app/services/ → parent.parent = backend/app/
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "config" / "prompts"
# 技能目录与 skill_curator 同源（项目根 .novel_assistant/skills/）
SKILLS_DIR = SKILLS_ROOT
# 内置技能包目录（Skill 迁移：config/skills/<id>/SKILL.md，提示词正文唯一事实源）
BUILTIN_SKILLS_DIR = SKILLS_ROOT

# 版本状态
STATUS_DRAFT = "draft"
STATUS_EVALUATED = "evaluated"
STATUS_PUBLISHED = "published"
STATUS_ARCHIVED = "archived"

# Proposal 生命周期状态（④ simulate → pending → confirm/reject）
PROP_PENDING = "pending"      # simulate 产生，未决
PROP_APPROVED = "approved"    # confirm 成功（已建版本并发布）
PROP_REJECTED = "rejected"    # reject 决议（effective 不变）
PROP_STALE = "stale"          # confirm 时 base_version ≠ 当前 published（禁静默覆盖）

# 生效通道
ACT_PROMPT_FILE = "prompt_file"       # 发布写 config/prompts/*.md → get_prompt 即刻生效
ACT_SKILL_FILE = "skill_file"         # 发布写 SKILL.md → 技能加载即刻生效
ACT_PENDING = "pending_adoption"      # 功能硬编码，已受控但尚未接入（需逐个功能接入）

# Prompt 来源归属
OWNER_FUNCTION = "function"
OWNER_SKILL = "skill"
OWNER_AGENT = "agent"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_entries (
    prompt_id TEXT PRIMARY KEY,
    feature TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT 'function',
    file_path TEXT NOT NULL DEFAULT '',
    activation TEXT NOT NULL DEFAULT 'pending_adoption',
    source_mode TEXT NOT NULL DEFAULT 'canonical_registry',
    current_version INTEGER NOT NULL DEFAULT 0,
    published_version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS prompt_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT 'user',
    reason TEXT NOT NULL DEFAULT '',
    diff_text TEXT NOT NULL DEFAULT '',
    eval_score REAL,
    eval_run_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE(prompt_id, version)
);
CREATE TABLE IF NOT EXISTS prompt_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    from_version INTEGER,
    to_version INTEGER,
    actor TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_pid ON prompt_versions(prompt_id);
CREATE INDEX IF NOT EXISTS idx_prompt_audit_pid ON prompt_audit_log(prompt_id);
CREATE TABLE IF NOT EXISTS prompt_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL,
    base_version INTEGER NOT NULL DEFAULT 0,
    proposed_content TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'agent',
    status TEXT NOT NULL DEFAULT 'pending',
    result_version INTEGER,
    created_at TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL DEFAULT '',
    decided_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_prompt_proposals_pid ON prompt_proposals(prompt_id);
CREATE INDEX IF NOT EXISTS idx_prompt_proposals_status ON prompt_proposals(status);
"""


# ============================================================
# 基础设施
# ============================================================

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


async def _connect() -> aiosqlite.Connection:
    """独立连接 + 自愈建表（调用方负责 close）"""
    db = await get_standalone_db("app")
    db.row_factory = aiosqlite.Row
    try:
        for stmt in _SCHEMA.strip().split(";"):
            if stmt.strip():
                await db.execute(stmt)
        # ③ schema 迁移：CREATE TABLE IF NOT EXISTS 不会给既有表补列，
        # 生产库 prompt_entries 若建于 source_mode 引入之前，INSERT 会报 no such column
        await _ensure_columns(db)
    except Exception as e:
        logger.error(f"[PromptVersioning] 建表失败: {e}")
        raise
    return db


async def _ensure_columns(db: aiosqlite.Connection) -> None:
    """按需补列（幂等）：现存表缺 source_mode 时 ALTER ADD，已有列跳过。"""
    async def _cols(table: str) -> set:
        cur = await db.execute(f"PRAGMA table_info({table})")
        rows = await cur.fetchall()
        return {r[1] for r in rows}

    entry_cols = await _cols("prompt_entries")
    if "source_mode" not in entry_cols:
        await db.execute(
            "ALTER TABLE prompt_entries ADD COLUMN source_mode"
            " TEXT NOT NULL DEFAULT 'canonical_registry'"
        )
        logger.info("[PromptVersioning] prompt_entries 已补 source_mode 列（存量行默认 canonical_registry）")


async def _audit(
    db: aiosqlite.Connection,
    prompt_id: str,
    action: str,
    from_version: Optional[int],
    to_version: Optional[int],
    actor: str,
    reason: str,
    detail: str = "",
) -> None:
    await db.execute(
        "INSERT INTO prompt_audit_log"
        " (prompt_id, action, from_version, to_version, actor, reason, detail, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (prompt_id, action, from_version, to_version, actor, reason, detail, _now()),
    )


def _row_to_dict(row: Optional[aiosqlite.Row]) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def _skill_md_path(prompt_id: str) -> Optional[Path]:
    """若该提示词已迁移为内置技能包，返回其 SKILL.md 路径；否则 None。

    2026-10-22 Skill 迁移：config/skills/<id>/SKILL.md 是提示词正文的唯一事实源
    （get_prompt 技能优先解析），发布必须落盘到这里而非 config/prompts。
    """
    safe_id = re.sub(r"[\\/]", "_", prompt_id)
    candidate = BUILTIN_SKILLS_DIR / safe_id / "SKILL.md"
    return candidate if candidate.exists() else None


def _resolve_file_path(file_path: str, prompt_id: str) -> Path:
    """解析发布落盘路径：已迁移技能包优先（SKILL.md）；绝对路径直用；空/相对路径落 config/prompts/"""
    skill_md = _skill_md_path(prompt_id)
    if skill_md is not None:
        return skill_md
    if file_path:
        p = Path(file_path)
        if p.is_absolute():
            return p
        return PROMPTS_DIR / p
    safe_id = re.sub(r"[\\/]", "_", prompt_id)
    return PROMPTS_DIR / f"{safe_id}.md"


def _unified_diff(old: str, new: str, from_label: str, to_label: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            (old or "").splitlines(),
            (new or "").splitlines(),
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
        )
    )


def _atomic_write(path: Path, content: str) -> None:
    """原子写：先 tmp 再 replace，避免半截文件被 get_prompt 读到。

    目标是 SKILL.md（含 frontmatter）时只替换 frontmatter 之后的正文，
    保留技能元数据（name/description/keywords/agent_visible 等）不动。
    """
    if path.name == "SKILL.md":
        try:
            if path.exists():
                existing = path.read_text(encoding="utf-8")
                m = re.match(r"^(---\n.*?\n---\n)(.*)$", existing, re.DOTALL)
                if m:
                    content = m.group(1) + "\n" + content.strip() + "\n"
        except Exception as exc:
            logger.warning("[PromptVersioning] SKILL.md frontmatter 保留失败（按全文写入）: %s", exc)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


async def ensure_published_file(prompt_id: str) -> Optional[str]:
    """③ effective 链补全：把台账 published 内容落盘到 config/prompts/{prompt_id}.md。

    get_prompt 只读文件——台账有版本但文件缺失时，Registry 内容从未真正生效
    （运行时一直吃代码 default）。仅在文件不存在或为空时写入；
    文件已存在则跳过（尊重历史文件 / 用户手工编辑，绝不覆盖）。

    Returns: 实际写入的文件路径字符串；跳过时返回 None。
    """
    entry = await get_prompt_entry(prompt_id)
    if not entry or not entry.get("published_version"):
        return None
    target = _resolve_file_path(entry.get("file_path", ""), prompt_id)
    try:
        if target.exists() and target.read_text(encoding="utf-8").strip():
            return None  # 文件已有内容，不动
    except Exception as exc:
        logger.warning(
            "[PromptVersioning] %s 现有文件读取失败（继续尝试落盘）: %s", target, exc
        )
    ver = await get_version(prompt_id, entry["published_version"])
    if not ver or not (ver["content"] or "").strip():
        return None
    _atomic_write(target, ver["content"])
    logger.info(
        "[PromptVersioning] %s v%s 已落盘 → %s",
        prompt_id, entry["published_version"], target.name,
    )
    return str(target)


# ============================================================
# 注册（幂等）
# ============================================================

async def register_prompt(
    prompt_id: str,
    *,
    feature: str = "",
    title: str = "",
    description: str = "",
    owner: str = OWNER_FUNCTION,
    file_path: str = "",
    activation: Optional[str] = None,
    source_mode: str = "canonical_registry",
    initial_content: Optional[str] = None,
    actor: str = "system",
) -> Dict[str, Any]:
    """注册一个 Prompt（已存在则仅更新非空元数据）。initial_content 作为 v1 已发布。

    activation：None = 新建时落 pending_adoption、已存在时不改（与历史行为一致）；
    显式传值 = 允许**激活提升**（pending_adoption → prompt_file，完成接线后由
    prompt_adoption 启动重注册提升）或降级。不显式传就绝不误改生效通道。
    """
    if not prompt_id:
        raise ValueError("prompt_id 不能为空")
    db = await _connect()
    try:
        cur = await db.execute("SELECT * FROM prompt_entries WHERE prompt_id = ?", (prompt_id,))
        entry = _row_to_dict(await cur.fetchone())
        if entry is None:
            if not file_path and owner == OWNER_SKILL:
                file_path = str(SKILLS_DIR / f"{prompt_id.replace('skill.', '', 1)}.md")
            await db.execute(
                "INSERT INTO prompt_entries"
                " (prompt_id, feature, title, description, owner, file_path, activation,"
                "  source_mode, current_version, published_version, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,0,0,?,?)",
                (
                    prompt_id, feature, title or prompt_id, description, owner,
                    file_path, activation or ACT_PENDING, source_mode, _now(), _now(),
                ),
            )
            if initial_content and initial_content.strip():
                await _insert_version(
                    db, prompt_id, initial_content, version=1, author=actor,
                    reason="注册初始版本（当前线上内容）", diff_text="",
                    status=STATUS_PUBLISHED,
                )
                await db.execute(
                    "UPDATE prompt_entries SET current_version = 1, published_version = 1,"
                    " updated_at = ? WHERE prompt_id = ?",
                    (_now(), prompt_id),
                )
            await _audit(db, prompt_id, "register", None, 1, actor, "注册 Prompt", feature)
            logger.info(f"[PromptVersioning] 注册 Prompt: {prompt_id} (owner={owner})")
        else:
            sets, args = [], []
            for col, val in (("feature", feature), ("title", title), ("description", description)):
                if val:
                    sets.append(f"{col} = ?")
                    args.append(val)
            if activation is not None:
                # 显式传 activation 才更新生效通道（完成接线后的激活提升路径）
                sets.append("activation = ?")
                args.append(activation)
            if file_path:
                sets.append("file_path = ?")
                args.append(file_path)
            if sets:
                sets.append("updated_at = ?")
                args.append(_now())
                args.append(prompt_id)
                await db.execute(
                    f"UPDATE prompt_entries SET {', '.join(sets)} WHERE prompt_id = ?", args
                )
        await db.commit()
        return await get_prompt_entry(prompt_id) or {}
    finally:
        await db.close()


async def _insert_version(
    db: aiosqlite.Connection,
    prompt_id: str,
    content: str,
    *,
    version: int,
    author: str,
    reason: str,
    diff_text: str,
    status: str,
    eval_score: Optional[float] = None,
) -> None:
    await db.execute(
        "INSERT INTO prompt_versions"
        " (prompt_id, version, content, author, reason, diff_text, eval_score, status, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(prompt_id, version) DO UPDATE SET"
        " content=excluded.content, status=excluded.status",
        (prompt_id, version, content, author, reason, diff_text, eval_score, status, _now()),
    )


# ============================================================
# 查询
# ============================================================

async def list_prompts(feature: str = "", owner: str = "") -> List[Dict[str, Any]]:
    db = await _connect()
    try:
        sql = "SELECT * FROM prompt_entries"
        conds, args = [], []
        if feature:
            conds.append("feature = ?")
            args.append(feature)
        if owner:
            conds.append("owner = ?")
            args.append(owner)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY prompt_id"
        cur = await db.execute(sql, args)
        rows = await cur.fetchall()
        result = []
        for row in rows:
            item = dict(row)
            cur_row = await db.execute(
                "SELECT eval_score FROM prompt_versions"
                " WHERE prompt_id = ? AND version = ?",
                (item["prompt_id"], item["published_version"]),
            )
            pub = await cur_row.fetchone()
            item["published_eval_score"] = pub["eval_score"] if pub else None
            item["file_exists"] = _resolve_file_path(
                item["file_path"], item["prompt_id"]
            ).exists()
            result.append(item)
        return result
    finally:
        await db.close()


async def get_prompt_entry(prompt_id: str) -> Optional[Dict[str, Any]]:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM prompt_entries WHERE prompt_id = ?", (prompt_id,)
        )
        return _row_to_dict(await cur.fetchone())
    finally:
        await db.close()


async def retire_pending_prompt(prompt_id: str, actor: str = "startup",
                                reason: str = "") -> Dict[str, Any]:
    """③ 台账退役：删除 pending_adoption 且零版本的条目（被新 key 取代的旧登记）。

    安全闸：仅 pending_adoption + current_version==0 可退役——已接入（prompt_file）
    或有版本历史的一律拒绝（版本/审计不可丢）。幂等：条目不存在返回 retired=False。
    """
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT activation, current_version FROM prompt_entries WHERE prompt_id = ?",
            (prompt_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return {"prompt_id": prompt_id, "retired": False, "reason": "not_found"}
        if row["activation"] != ACT_PENDING or row["current_version"] != 0:
            return {
                "prompt_id": prompt_id, "retired": False,
                "reason": (f"refused: activation={row['activation']}, "
                           f"current_version={row['current_version']}"),
            }
        await db.execute(
            "DELETE FROM prompt_entries WHERE prompt_id = ?", (prompt_id,)
        )
        await _audit(db, prompt_id, "retire", None, None, actor, reason,
                     "pending 零版本条目退役（被 ③ 新 key 取代/撤销登记）")
        await db.commit()
        logger.info(f"[PromptVersioning] pending 条目已退役: {prompt_id} by {actor}")
        return {"prompt_id": prompt_id, "retired": True, "reason": "ok"}
    finally:
        await db.close()


async def list_versions(prompt_id: str) -> List[Dict[str, Any]]:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT id, prompt_id, version, author, reason, eval_score, eval_run_id,"
            " status, created_at, LENGTH(content) AS content_length"
            " FROM prompt_versions WHERE prompt_id = ? ORDER BY version DESC",
            (prompt_id,),
        )
        return [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()


async def get_version(prompt_id: str, version: int) -> Optional[Dict[str, Any]]:
    db = await _connect()
    try:
        return await _get_version_in(db, prompt_id, version)
    finally:
        await db.close()


async def _get_version_in(
    db: aiosqlite.Connection, prompt_id: str, version: int
) -> Optional[Dict[str, Any]]:
    cur = await db.execute(
        "SELECT * FROM prompt_versions WHERE prompt_id = ? AND version = ?",
        (prompt_id, version),
    )
    return _row_to_dict(await cur.fetchone())


async def get_effective_content(prompt_id: str) -> Optional[str]:
    """当前已发布版本内容（线上态）。"""
    entry = await get_prompt_entry(prompt_id)
    if not entry or not entry["published_version"]:
        return None
    ver = await get_version(prompt_id, entry["published_version"])
    return ver["content"] if ver else None


# ============================================================
# 版本创建 / Diff
# ============================================================

async def create_version(
    prompt_id: str,
    content: str,
    author: str = "user",
    reason: str = "",
) -> Dict[str, Any]:
    """基于当前版本创建新 draft 版本（内容相同直接拒绝）。"""
    content = (content or "").strip()
    if not content:
        raise ValueError("content 不能为空")
    db = await _connect()
    try:
        entry = await _get_entry_in(db, prompt_id)
        prev = await _get_version_in(db, prompt_id, entry["current_version"]) if entry else None
        if prev and prev["content"].strip() == content:
            raise ValueError(
                f"内容与 v{prev['version']} 完全相同，无需新建版本"
            )
        new_version = entry["current_version"] + 1
        diff_text = _unified_diff(
            prev["content"] if prev else "",
            content,
            f"v{prev['version']}" if prev else "/dev/null",
            f"v{new_version}",
        )
        await _insert_version(
            db, prompt_id, content, version=new_version, author=author,
            reason=reason, diff_text=diff_text, status=STATUS_DRAFT,
        )
        await db.execute(
            "UPDATE prompt_entries SET current_version = ?, updated_at = ? WHERE prompt_id = ?",
            (new_version, _now(), prompt_id),
        )
        await _audit(
            db, prompt_id, "create_version",
            entry["current_version"], new_version, author, reason,
            f"创建 draft v{new_version}（+{diff_text.count(chr(10)) - 2 if diff_text else 0} 行变更）",
        )
        await db.commit()
        logger.info(f"[PromptVersioning] {prompt_id} 创建 v{new_version} (author={author})")
        return {
            "success": True,
            "prompt_id": prompt_id,
            "version": new_version,
            "status": STATUS_DRAFT,
            "diff": diff_text,
        }
    finally:
        await db.close()


async def _get_entry_in(db: aiosqlite.Connection, prompt_id: str) -> Dict[str, Any]:
    cur = await db.execute(
        "SELECT * FROM prompt_entries WHERE prompt_id = ?", (prompt_id,)
    )
    entry = _row_to_dict(await cur.fetchone())
    if entry is None:
        raise ValueError(
            f"Prompt '{prompt_id}' 未注册（先调 register_prompt / 同步入库）"
        )
    return entry


async def diff_versions(prompt_id: str, base_version: int, target_version: int) -> Dict[str, Any]:
    db = await _connect()
    try:
        base = await _get_version_in(db, prompt_id, base_version)
        target = await _get_version_in(db, prompt_id, target_version)
        if base is None:
            raise ValueError(f"v{base_version} 不存在")
        if target is None:
            raise ValueError(f"v{target_version} 不存在")
        return {
            "prompt_id": prompt_id,
            "base_version": base_version,
            "target_version": target_version,
            "diff": _unified_diff(
                base["content"], target["content"],
                f"v{base_version}", f"v{target_version}",
            ),
            "base_status": base["status"],
            "target_status": target["status"],
        }
    finally:
        await db.close()


# ============================================================
# 发布 / 回滚
# ============================================================

async def _latest_eval_gate(
    db: aiosqlite.Connection, prompt_id: str, version: int
) -> Optional[Dict[str, Any]]:
    """该版本最近一次评测的门禁结论（eval_runs 表由 prompt_evaluation 建，可能尚未存在）。

    不直接信任 run 里存的 passed：跑评测时可以传宽松阈值（如 min_score=0），
    存下来的 passed=True 会洗过发布门禁。这里按**当前默认阈值**用
    prompt_evaluation.compute_gate 复算（纯函数，不碰 LLM），两道都过才放行；
    复算所依赖的数据缺失/异常时按「未通过」处理，强制发布走 force 分支。
    """
    try:
        cur = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='eval_runs'"
        )
        if await cur.fetchone() is None:
            return None
        cur = await db.execute(
            "SELECT passed, gate_detail, score, baseline_score, case_results"
            " FROM eval_runs"
            " WHERE prompt_id = ? AND version = ? ORDER BY id DESC LIMIT 1",
            (prompt_id, version),
        )
        row = await cur.fetchone()
        if row is None:
            return None

        stored_passed = bool(row["passed"])
        if row["score"] is None:
            return {"passed": False, "gate_detail": "评测 run 无分数"}

        from app.services import prompt_evaluation  # 晚绑定：避免模块导入期循环依赖

        try:
            case_results = json.loads(row["case_results"] or "[]")
        except json.JSONDecodeError:
            case_results = []
        recomputed = prompt_evaluation.compute_gate(
            row["score"], row["baseline_score"], case_results
        )
        detail = row["gate_detail"]
        if not recomputed["passed"]:
            detail += " | 发布时按当前阈值复算: " + " | ".join(recomputed["parts"]) + " → FAIL"
        return {
            "passed": stored_passed and recomputed["passed"],
            "gate_detail": detail,
            "stored_passed": stored_passed,
            "recomputed_passed": recomputed["passed"],
        }
    except Exception as e:
        # 门禁查询失败不静默放行：按「未通过」处理，强制发布走 force 分支
        logger.error(f"[PromptVersioning] 评测门禁查询失败，按未通过处理: {e}")
        return {"passed": False, "gate_detail": f"门禁查询失败: {e}"}


async def publish_version(
    prompt_id: str,
    version: int,
    actor: str = "user",
    reason: str = "",
    require_eval: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    """发布指定版本：写文件（生效）+ 状态流转 + 审计。

    require_eval=True 时未评分版本拒绝发布（除非 force=True，审计里如实记录强制发布）。
    activation=pending_adoption 不拦截（内容预置是合法顺序），但响应与审计**如实标注
    「暂不生效」**——运行时消费点没接 get_prompt，写出去的文件没人读，别把发文件当生效。
    """
    db = await _connect()
    try:
        entry = await _get_entry_in(db, prompt_id)
        target = await _get_version_in(db, prompt_id, version)
        if target is None:
            raise ValueError(f"v{version} 不存在")
        pending_activation = bool(entry and entry.get("activation") == ACT_PENDING)
        # ---- 评测门禁（require_eval=True）----
        bypass_reasons: list[str] = []
        if require_eval:
            if target["eval_score"] is None:
                if not force:
                    raise ValueError(
                        f"v{version} 尚未通过评测（无 eval_score），不能发布；"
                        "先运行评测，或 force=True 强制发布"
                    )
                bypass_reasons.append("未评测")
            elif not force:
                # 回归门禁：该版本最近一次评测跑出 FAIL 时禁止发布
                gate = await _latest_eval_gate(db, prompt_id, version)
                if gate is not None and not gate["passed"]:
                    raise ValueError(
                        f"v{version} 最近一次回归评测未通过（{gate['gate_detail']}），"
                        "需修复后重评，或 force=True 强制发布"
                    )
            if force:
                gate = await _latest_eval_gate(db, prompt_id, version)
                if gate is not None and not gate["passed"]:
                    bypass_reasons.append("回归未通过")
        if entry["published_version"] == version:
            return {
                "success": True,
                "prompt_id": prompt_id,
                "version": version,
                "already_published": True,
                "message": "该版本已是当前发布版本",
            }

        old_version = entry["published_version"]
        if old_version:
            await db.execute(
                "UPDATE prompt_versions SET status = ? WHERE prompt_id = ? AND version = ?",
                (STATUS_ARCHIVED, prompt_id, old_version),
            )
        await db.execute(
            "UPDATE prompt_versions SET status = ? WHERE prompt_id = ? AND version = ?",
            (STATUS_PUBLISHED, prompt_id, version),
        )
        await db.execute(
            "UPDATE prompt_entries SET published_version = ?, updated_at = ? WHERE prompt_id = ?",
            (version, _now(), prompt_id),
        )

        # 发布即生效：写文件 → 既有 get_prompt() 经 mtime 缓存自动读到
        file_path = _resolve_file_path(entry["file_path"], prompt_id)
        _atomic_write(file_path, target["content"])

        detail = f"发布 v{version} → {file_path.name}"
        if pending_activation:
            detail += "（pending_adoption：运行时未接 get_prompt，本次发布暂不生效）"
        if bypass_reasons:
            detail += f"（force 强制：{'；'.join(bypass_reasons)}）"
        await _audit(db, prompt_id, "publish", old_version, version, actor, reason, detail)
        await db.commit()
        logger.info(f"[PromptVersioning] 发布 {prompt_id} v{version} by {actor}")
        return {
            "success": True,
            "prompt_id": prompt_id,
            "version": version,
            "previous_version": old_version,
            "file": str(file_path),
            "eval_score": target["eval_score"],
            "forced": bool(bypass_reasons),
            "bypass_reasons": bypass_reasons,
            "activation": entry["activation"] if entry else "",
            # False = 已写文件但运行时消费点未接线（pending_adoption），发布≠生效
            "effective": not pending_activation,
        }
    finally:
        await db.close()


async def rollback_prompt(
    prompt_id: str,
    target_version: int,
    actor: str = "user",
    reason: str = "",
) -> Dict[str, Any]:
    """回滚到历史版本 = 以旧内容创建新版本并立即发布（线性历史，不销毁任何版本）。"""
    db = await _connect()
    try:
        entry = await _get_entry_in(db, prompt_id)
        target = await _get_version_in(db, prompt_id, target_version)
        if target is None:
            raise ValueError(f"目标版本 v{target_version} 不存在")
        old_version = entry["published_version"]
        new_version = entry["current_version"] + 1
        full_reason = f"回滚至 v{target_version}" + (f"：{reason}" if reason else "")
        diff_text = _unified_diff(
            (await _get_version_in(db, prompt_id, old_version) or {}).get("content", "")
            if old_version else "",
            target["content"],
            f"v{old_version}" if old_version else "/dev/null",
            f"v{new_version}",
        )
        await _insert_version(
            db, prompt_id, target["content"], version=new_version, author=actor,
            reason=full_reason, diff_text=diff_text, status=STATUS_PUBLISHED,
            eval_score=target["eval_score"],
        )
        if old_version:
            await db.execute(
                "UPDATE prompt_versions SET status = ? WHERE prompt_id = ? AND version = ?",
                (STATUS_ARCHIVED, prompt_id, old_version),
            )
        await db.execute(
            "UPDATE prompt_entries SET current_version = ?, published_version = ?,"
            " updated_at = ? WHERE prompt_id = ?",
            (new_version, new_version, _now(), prompt_id),
        )
        file_path = _resolve_file_path(entry["file_path"], prompt_id)
        _atomic_write(file_path, target["content"])
        await _audit(
            db, prompt_id, "rollback", old_version, new_version, actor, reason,
            f"以 v{new_version} 恢复 v{target_version} 的内容并发布",
        )
        await db.commit()
        logger.warning(
            f"[PromptVersioning] 回滚 {prompt_id}: v{old_version} → v{target_version}"
            f"（落为新版本 v{new_version}）by {actor}"
        )
        return {
            "success": True,
            "prompt_id": prompt_id,
            "restored_from": target_version,
            "new_version": new_version,
            "previous_published": old_version,
            "file": str(file_path),
        }
    finally:
        await db.close()


# ============================================================
# ④ Proposal 生命周期：simulate → pending → confirm / reject
# ============================================================
"""
治理语义（④ 硬边界，测试 test_prompt_proposal_iv 逐项机器判定）：

    simulate ──► Pending Proposal ──► confirm ──► publish_version 同款生效链
                  （只预测，不生效）     │            （建版本 → 原子写盘 → 审计）
                                        └─ reject ──► effective 完全不变

- ④-A simulate 只产生预测：不建版本、不写文件、不动 effective（三个布尔回执可断言）；
- ④-B Proposal 实体：prompt_id / base_version / proposed_content / reason /
  created_at / status=pending，落 prompt_proposals 表；
- ④-C reject：只改提案行 + 审计，版本/文件/entry 零触碰；
- ④-D confirm 是 Proposal 路径唯一生效点：单事务 claim → 建版本 → 归档旧 published
  → 更新 entry → _atomic_write → 'publish' 审计（与 draft/直发路径同款）；
- ④-E stale：confirm 时 base_version ≠ 当前 published_version → 标记 stale 并返回
  {success: False, stale: True}（HTTP 层映射 409），**禁止旧提案静默覆盖新版本**；
- ④-F 幂等：重复 confirm 返回 already_applied（不重复造版本/审计）；重复 reject 同理；
- ④-G rollback 与 Proposal 交互：rollback 是线性历史 + 独立审计，会使该 prompt 的
  pending Proposal 全部转 stale（确认必被拦），不存在绕开审计改历史的路径。

confirm 不设 require_eval 门禁：评测门禁属于 draft/直发路径；Proposal 的治理前提
= 人工 diff 审阅（HTTP 端点 / Agent WRITE 确认门），二者不重复设卡。
"""


async def _get_proposal_in(
    db: aiosqlite.Connection, proposal_id: int
) -> Optional[Dict[str, Any]]:
    cur = await db.execute(
        "SELECT * FROM prompt_proposals WHERE id = ?", (proposal_id,)
    )
    return _row_to_dict(await cur.fetchone())


async def simulate_proposal(
    prompt_id: str,
    content: str,
    reason: str = "",
    actor: str = "agent",
) -> Dict[str, Any]:
    """④-A/B：产生 Pending Proposal（预测 diff），不建版本/不写文件/不动 effective。"""
    content = (content or "").strip()
    if not content:
        raise ValueError("proposed_content 不能为空")
    db = await _connect()
    try:
        entry = await _get_entry_in(db, prompt_id)
        base = entry["published_version"]
        base_content = ""
        if base:
            ver = await _get_version_in(db, prompt_id, base)
            base_content = ver["content"] if ver else ""
        if base_content.strip() == content:
            raise ValueError(f"提案内容与当前生效 v{base} 完全相同，无需 Proposal")
        diff = _unified_diff(
            base_content, content,
            f"v{base}" if base else "/dev/null", "proposed",
        )
        now = _now()
        cur = await db.execute(
            "INSERT INTO prompt_proposals"
            " (prompt_id, base_version, proposed_content, reason, actor, status, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (prompt_id, base, content, reason, actor, PROP_PENDING, now),
        )
        proposal_id = int(cur.lastrowid or 0)
        await _audit(
            db, prompt_id, "proposal_simulate", base, None, actor, reason,
            f"Proposal#{proposal_id} 模拟提案（base v{base}，仅预测不生效）",
        )
        await db.commit()
        logger.info(
            f"[PromptVersioning] simulate {prompt_id}: Proposal#{proposal_id}"
            f"（base v{base}）by {actor}"
        )
        return {
            "success": True,
            "proposal_id": proposal_id,
            "prompt_id": prompt_id,
            "base_version": base,
            "proposed_content": content,
            "reason": reason,
            "actor": actor,
            "status": PROP_PENDING,
            "created_at": now,
            "diff": diff,
            # ④-A 机器可判定回执：simulate 不碰这三样
            "effective_unchanged": True,
            "version_created": False,
            "file_written": False,
        }
    finally:
        await db.close()


async def _decorate_proposal(
    db: aiosqlite.Connection, prop: Dict[str, Any]
) -> Dict[str, Any]:
    """补 diff（相对 base 内容）与 stale 派生标记（pending 且 base 已漂移）。"""
    entry = await _get_entry_in(db, prop["prompt_id"])
    current = entry["published_version"]
    base = prop["base_version"]
    base_content = ""
    if base:
        ver = await _get_version_in(db, prop["prompt_id"], base)
        base_content = ver["content"] if ver else ""
    out = dict(prop)
    out["diff"] = _unified_diff(
        base_content, prop["proposed_content"],
        f"v{base}" if base else "/dev/null", "proposed",
    )
    # stale 派生：终态 stale 自身，或 pending 但 base 已漂移（确认时必被拦）
    out["stale"] = prop["status"] == PROP_STALE or (
        prop["status"] == PROP_PENDING and current != base
    )
    out["current_published_version"] = current
    return out


async def get_proposal(proposal_id: int) -> Optional[Dict[str, Any]]:
    """单个 Proposal 全量（含 proposed_content / diff / stale 派生）。不存在 → None。"""
    db = await _connect()
    try:
        prop = await _get_proposal_in(db, proposal_id)
        if prop is None:
            return None
        return await _decorate_proposal(db, prop)
    finally:
        await db.close()


async def list_proposals(
    prompt_id: str = "", status: str = "", limit: int = 100
) -> List[Dict[str, Any]]:
    """Proposal 列表（轻量：不含 diff；带 stale 派生标记）。"""
    db = await _connect()
    try:
        sql = (
            "SELECT p.*, e.published_version AS current_published_version"
            " FROM prompt_proposals p LEFT JOIN prompt_entries e"
            " ON e.prompt_id = p.prompt_id WHERE 1=1"
        )
        args: list = []
        if prompt_id:
            sql += " AND p.prompt_id = ?"
            args.append(prompt_id)
        if status:
            sql += " AND p.status = ?"
            args.append(status)
        sql += " ORDER BY p.id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        cur = await db.execute(sql, tuple(args))
        rows = [dict(r) for r in await cur.fetchall()]
        for r in rows:
            r["stale"] = r["status"] == PROP_STALE or (
                r["status"] == PROP_PENDING
                and (r.get("current_published_version") or 0) != r["base_version"]
            )
        return rows
    finally:
        await db.close()


async def confirm_proposal(
    proposal_id: int, actor: str = "user", reason: str = ""
) -> Dict[str, Any]:
    """④-D/E/F：批准 Proposal = 建版本 → 发布 → 原子写盘（单事务）。

    - pending 且 base 仍是当前 published → 生效（同 publish_version 落盘链）；
    - pending 但 base 已漂移 → 标 stale 返回 {success: False, stale: True}（HTTP 409）；
    - 已 approved → 幂等返回 already_applied（不重复造版本/审计）；
    - 已 rejected / stale → 拒绝（terminal 态不可翻转为生效）。
    """
    db = await _connect()
    try:
        prop = await _get_proposal_in(db, proposal_id)
        if prop is None:
            raise ValueError(f"Proposal #{proposal_id} 不存在")
        if prop["status"] == PROP_APPROVED:
            return {
                "success": True,
                "already_applied": True,
                "proposal_id": proposal_id,
                "prompt_id": prop["prompt_id"],
                "status": PROP_APPROVED,
                "result_version": prop["result_version"],
            }
        if prop["status"] == PROP_REJECTED:
            raise ValueError(
                f"Proposal #{proposal_id} 已被拒绝（by {prop['decided_by']}），不能批准"
            )
        if prop["status"] == PROP_STALE:
            raise ValueError(
                f"Proposal #{proposal_id} 已过期（stale），请重新 simulate"
            )

        prompt_id = prop["prompt_id"]
        entry = await _get_entry_in(db, prompt_id)
        now = _now()

        # ---- ④-E stale 检测：base 漂移 → 只标提案行，不碰任何版本/文件 ----
        if entry["published_version"] != prop["base_version"]:
            await db.execute(
                "UPDATE prompt_proposals SET status = ?, decided_at = ?,"
                " decided_by = ?, decided_note = ? WHERE id = ? AND status = ?",
                (
                    PROP_STALE, now, actor,
                    f"base v{prop['base_version']} → 当前 published"
                    f" v{entry['published_version']}",
                    proposal_id, PROP_PENDING,
                ),
            )
            await _audit(
                db, prompt_id, "proposal_stale",
                prop["base_version"], entry["published_version"], actor, reason,
                f"Proposal#{proposal_id} 过期拒绝：确认时 base 漂移，禁止静默覆盖",
            )
            await db.commit()
            logger.warning(
                f"[PromptVersioning] Proposal#{proposal_id} stale：base"
                f" v{prop['base_version']} ≠ published"
                f" v{entry['published_version']}，拒绝确认"
            )
            return {
                "success": False,
                "stale": True,
                "proposal_id": proposal_id,
                "prompt_id": prompt_id,
                "status": PROP_STALE,
                "base_version": prop["base_version"],
                "current_published_version": entry["published_version"],
                "error": (
                    f"Proposal 基于 v{prop['base_version']}，但当前生效已是"
                    f" v{entry['published_version']}（stale），禁止静默覆盖"
                ),
            }

        # ---- ④-F 幂等 claim：单条 UPDATE 抢占 pending，rowcount=0 → 他人已决 ----
        claim = await db.execute(
            "UPDATE prompt_proposals SET status = ?, decided_at = ?, decided_by = ?"
            " WHERE id = ? AND status = ?",
            (PROP_APPROVED, now, actor, proposal_id, PROP_PENDING),
        )
        if claim.rowcount == 0:
            fresh = await _get_proposal_in(db, proposal_id)
            if fresh and fresh["status"] == PROP_APPROVED:
                return {
                    "success": True,
                    "already_applied": True,
                    "proposal_id": proposal_id,
                    "prompt_id": prompt_id,
                    "status": PROP_APPROVED,
                    "result_version": fresh["result_version"],
                }
            raise ValueError(
                f"Proposal #{proposal_id} 状态已变更"
                f"（{(fresh or {}).get('status')}），不能批准"
            )

        # ---- ④-D 生效：建版本 → 归档旧 published → 更新 entry → 原子写盘 → 审计 ----
        base = prop["base_version"]
        new_version = entry["current_version"] + 1
        base_content = ""
        if base:
            ver = await _get_version_in(db, prompt_id, base)
            base_content = ver["content"] if ver else ""
        diff_text = _unified_diff(
            base_content, prop["proposed_content"],
            f"v{base}" if base else "/dev/null", f"v{new_version}",
        )
        full_reason = f"Proposal#{proposal_id}: {prop['reason'] or reason}".rstrip(": ")
        await _insert_version(
            db, prompt_id, prop["proposed_content"], version=new_version,
            author=actor, reason=full_reason, diff_text=diff_text,
            status=STATUS_PUBLISHED,
        )
        if base:
            await db.execute(
                "UPDATE prompt_versions SET status = ? WHERE prompt_id = ? AND version = ?",
                (STATUS_ARCHIVED, prompt_id, base),
            )
        await db.execute(
            "UPDATE prompt_entries SET current_version = ?, published_version = ?,"
            " updated_at = ? WHERE prompt_id = ?",
            (new_version, new_version, now, prompt_id),
        )
        file_path = _resolve_file_path(entry["file_path"], prompt_id)
        _atomic_write(file_path, prop["proposed_content"])
        await db.execute(
            "UPDATE prompt_proposals SET result_version = ?, decided_note = ?"
            " WHERE id = ?",
            (new_version, f"发布为 v{new_version}", proposal_id),
        )
        await _audit(
            db, prompt_id, "publish", base, new_version, actor, reason,
            f"Proposal#{proposal_id} 批准发布（base v{base} → v{new_version}）",
        )
        await db.commit()
        pending_activation = bool(entry.get("activation") == ACT_PENDING)
        logger.info(
            f"[PromptVersioning] confirm Proposal#{proposal_id}: {prompt_id}"
            f" v{base} → v{new_version}（生效）by {actor}"
        )
        return {
            "success": True,
            "already_applied": False,
            "proposal_id": proposal_id,
            "prompt_id": prompt_id,
            "status": PROP_APPROVED,
            "base_version": base,
            "result_version": new_version,
            "previous_published": base,
            "file": str(file_path),
            "activation": entry.get("activation"),
            "effective": not pending_activation,
            "note": "" if not pending_activation else "暂不生效（pending_adoption 通道）",
        }
    finally:
        await db.close()


async def reject_proposal(
    proposal_id: int, actor: str = "user", reason: str = ""
) -> Dict[str, Any]:
    """④-C：拒绝 Proposal → effective 完全不变；重复拒绝幂等。

    pending/stale 皆可拒绝（两者都从未生效，stale 允许作为清理动作）；
    approved 不可拒绝（已生效，只能走新版本或 rollback）。
    """
    db = await _connect()
    try:
        prop = await _get_proposal_in(db, proposal_id)
        if prop is None:
            raise ValueError(f"Proposal #{proposal_id} 不存在")
        if prop["status"] == PROP_APPROVED:
            raise ValueError(
                f"Proposal #{proposal_id} 已批准生效"
                f"（v{prop['result_version']}），不能拒绝"
            )
        if prop["status"] == PROP_REJECTED:
            return {
                "success": True,
                "already_applied": True,
                "proposal_id": proposal_id,
                "prompt_id": prop["prompt_id"],
                "status": PROP_REJECTED,
            }
        now = _now()
        claim = await db.execute(
            "UPDATE prompt_proposals SET status = ?, decided_at = ?,"
            " decided_by = ?, decided_note = ? WHERE id = ? AND status IN (?, ?)",
            (
                PROP_REJECTED, now, actor, reason or "拒绝",
                proposal_id, PROP_PENDING, PROP_STALE,
            ),
        )
        if claim.rowcount == 0:
            fresh = await _get_proposal_in(db, proposal_id)
            if fresh and fresh["status"] == PROP_REJECTED:
                return {
                    "success": True,
                    "already_applied": True,
                    "proposal_id": proposal_id,
                    "prompt_id": prop["prompt_id"],
                    "status": PROP_REJECTED,
                }
            raise ValueError(
                f"Proposal #{proposal_id} 状态已变更"
                f"（{(fresh or {}).get('status')}），不能拒绝"
            )
        await _audit(
            db, prop["prompt_id"], "proposal_reject",
            prop["base_version"], None, actor, reason,
            f"Proposal#{proposal_id} 拒绝（effective 不变）",
        )
        await db.commit()
        logger.info(
            f"[PromptVersioning] reject Proposal#{proposal_id}"
            f"（{prop['prompt_id']}）by {actor}"
        )
        return {
            "success": True,
            "already_applied": False,
            "proposal_id": proposal_id,
            "prompt_id": prop["prompt_id"],
            "status": PROP_REJECTED,
            "effective_unchanged": True,
        }
    finally:
        await db.close()


# ============================================================
# 评测回填（prompt_evaluation 调用）
# ============================================================

async def record_eval_result(
    prompt_id: str, version: int, score: float, run_id: int
) -> None:
    """评测完成后回填版本评分；draft → evaluated。"""
    db = await _connect()
    try:
        target = await _get_version_in(db, prompt_id, version)
        if target is None:
            logger.warning(
                f"[PromptVersioning] record_eval_result: {prompt_id} v{version} 不存在，跳过"
            )
            return
        new_status = STATUS_EVALUATED if target["status"] == STATUS_DRAFT else target["status"]
        await db.execute(
            "UPDATE prompt_versions SET eval_score = ?, eval_run_id = ?, status = ?"
            " WHERE prompt_id = ? AND version = ?",
            (score, run_id, new_status, prompt_id, version),
        )
        await _audit(
            db, prompt_id, "evaluate", version, version, "system",
            "评测完成", f"score={score:.1f} run_id={run_id}",
        )
        await db.commit()
    finally:
        await db.close()


# ============================================================
# 磁盘同步（config/prompts + skills → 注册表）
# ============================================================

def _external_change_text(owner: str) -> tuple:
    """外部改动登记文案（版本 reason, 审计 note）。

    T-330/T-335：技能资产的落盘主文件是 skills/<id>/SKILL.md，不是 config 文件，
    固定写「config 文件被外部修改」会误导（面板上看到的是技能正文被改）；
    其余提示词包（OWNER_FUNCTION）保持原文案不变。
    """
    if owner == OWNER_SKILL:
        return "技能正文被外部修改，同步登记为新发布版本", "技能正文被外部修改"
    return "config 文件被外部修改，同步登记为新发布版本", "外部文件修改"


_disk_sync_lock = asyncio.Lock()


async def sync_from_disk() -> Dict[str, Any]:
    """把 config/prompts/*.md 与 .novel_assistant/skills/*.md 同步入库。

    - 未知文件 → 注册 + v1 已发布
    - 文件内容与最新版本不同 → 视为外部编辑，登记为新已发布版本（文件即线上态）
    """
    async with _disk_sync_lock:
        registered, updated, unchanged, skipped = 0, 0, 0, 0
        db = await _connect()
        try:
            for path, prompt_id, owner, activation, reader in _iter_controlled_files():
                try:
                    content = (reader(path) if reader else path.read_text(encoding="utf-8")).strip()
                except Exception as e:
                    logger.warning(f"[PromptVersioning] 读取 {path} 失败: {e}")
                    skipped += 1
                    continue
                if not content:
                    skipped += 1
                    continue

                cur = await db.execute(
                    "SELECT * FROM prompt_entries WHERE prompt_id = ?", (prompt_id,)
                )
                entry = _row_to_dict(await cur.fetchone())
                if entry is None:
                    await db.execute(
                        "INSERT INTO prompt_entries"
                        " (prompt_id, feature, title, description, owner, file_path, activation,"
                        "  current_version, published_version, created_at, updated_at)"
                        " VALUES (?,?,?,?,?,?,?,0,0,?,?)"
                        " ON CONFLICT(prompt_id) DO NOTHING",
                        (
                            prompt_id,
                            "skill" if owner == OWNER_SKILL else "",
                            path.stem, "", owner, str(path), activation, _now(), _now(),
                        ),
                    )
                    await _insert_version(
                        db, prompt_id, content, version=1, author="disk",
                        reason="磁盘文件同步入库（当前线上内容）", diff_text="",
                        status=STATUS_PUBLISHED,
                    )
                    await db.execute(
                        "UPDATE prompt_entries SET current_version = 1, published_version = 1,"
                        " updated_at = ? WHERE prompt_id = ?",
                        (_now(), prompt_id),
                    )
                    await _audit(
                        db, prompt_id, "register", None, 1, "sync_disk",
                        "磁盘同步", str(path),
                    )
                    registered += 1
                    continue

                # T-330：用户技能资产从平铺 skills/<id>.md 迁到 <id>/SKILL.md 后，
                # 台账里的 file_path 还指着已消失的平铺文件（发布/回滚会把它重新写出来）。
                # 只对 OWNER_SKILL 校正落盘目标，其余条目的 file_path 一律不动。
                if owner == OWNER_SKILL and (entry.get("file_path") or "") != str(path):
                    await db.execute(
                        "UPDATE prompt_entries SET file_path = ?, updated_at = ? WHERE prompt_id = ?",
                        (str(path), _now(), prompt_id),
                    )
                    entry["file_path"] = str(path)

                latest = await _get_version_in(db, prompt_id, entry["current_version"])
                if latest and latest["content"].strip() == content:
                    unchanged += 1
                    continue

                new_version = entry["current_version"] + 1
                diff_text = _unified_diff(
                    latest["content"] if latest else "", content,
                    f"v{latest['version']}" if latest else "/dev/null", f"v{new_version}",
                )
                if entry["published_version"]:
                    await db.execute(
                        "UPDATE prompt_versions SET status = ? WHERE prompt_id = ? AND version = ?",
                        (STATUS_ARCHIVED, prompt_id, entry["published_version"]),
                    )
                reason_text, audit_note = _external_change_text(owner)
                await _insert_version(
                    db, prompt_id, content, version=new_version, author="disk",
                    reason=reason_text,
                    diff_text=diff_text, status=STATUS_PUBLISHED,
                )
                await db.execute(
                    "UPDATE prompt_entries SET current_version = ?, published_version = ?,"
                    " updated_at = ? WHERE prompt_id = ?",
                    (new_version, new_version, _now(), prompt_id),
                )
                await _audit(
                    db, prompt_id, "sync_disk",
                    entry["published_version"], new_version, "disk", audit_note, str(path),
                )
                updated += 1
            await db.commit()
        finally:
            await db.close()
        result = {
            "registered": registered,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": skipped,
        }
        logger.info(f"[PromptVersioning] 磁盘同步完成: {result}")
        return result


async def sync_after_skill_write(actor: str, skill_name: str) -> Dict[str, Any]:
    """技能文件写盘后立即同步入版本库（不等启动/列表同步）。

    失败只记日志、绝不抛出——版本化是旁路能力，不能反噬「技能保存」主链路。
    """
    try:
        result = await sync_from_disk()
        logger.info(
            f"[PromptVersioning] 技能 '{skill_name}' 保存后即时同步（by {actor}）: {result}"
        )
        return {"success": True, **result}
    except Exception as e:
        logger.error(
            f"[PromptVersioning] 技能 '{skill_name}' 保存后同步失败"
            f"（技能本体已保存，下次列表/启动同步会补登）: {e}"
        )
        return {"success": False, "error": str(e)}


def _read_skill_md_body(path: Path) -> str:
    """读 SKILL.md 的正文（frontmatter 之后）。frontmatter 是技能元数据，不入版本正文。"""
    text = path.read_text(encoding="utf-8").strip()
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end < 0:
        return ""
    return text[end + 4:].strip()


# 用户技能资产（T-330）：frontmatter `type` 为下列值的 SKILL.md 由技能面板维护，
# 不是函数提示词。它们不进函数提示词命名空间，台账身份沿用平铺时代的 skill.<id>。
SKILL_ASSET_TYPES = frozenset({"custom", "methodology"})


def _skill_frontmatter_type(path: Path) -> str:
    """读 SKILL.md frontmatter 的 type（只看头部 2KB；读失败按内置提示词处理）。"""
    try:
        text = path.read_text(encoding="utf-8")[:2048]
    except Exception as e:
        logger.warning(f"[PromptVersioning] 读取 {path} frontmatter 失败: {e}")
        return ""
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return ""
    t = re.search(r"^type:\s*(\S+)", m.group(1), re.MULTILINE)
    return t.group(1).strip().lower() if t else ""


def _iter_controlled_files():
    """(path, prompt_id, owner, activation) 受控 Prompt 文件源。

    2026-10-22 Skill 迁移：内置技能包（config/skills/<id>/SKILL.md）是 25 条
    function 提示词的唯一事实源，纳入磁盘同步——外部直接编辑 SKILL.md 正文
    同样视为外部编辑登记新版本；SKILL.md 读取时剥掉 frontmatter 只取正文
    （与 get_prompt/get_skill_body 同口径）。config/prompts 清空后第一层自然为空。

    T-330：用户技能资产（自定义技能 / 方法卡，frontmatter type=custom|methodology）
    与内置提示词包共用同一个 skills/ 根目录。它们**不是**函数提示词，若按目录名
    登记会（1）在台账里与旧的 skill.<id> 并列出两行、旧行文件已失效，
    （2）与函数提示词命名空间撞名。因此这里按原身份（skill.<id> / OWNER_SKILL）
    登记，读取器同口径剥 frontmatter——迁移前后台账条目数与版本数都不变。
    """
    if PROMPTS_DIR.exists():
        for path in sorted(PROMPTS_DIR.glob("*.md")):
            yield path, path.stem, OWNER_FUNCTION, ACT_PROMPT_FILE, None
    if BUILTIN_SKILLS_DIR.exists():
        for path in sorted(BUILTIN_SKILLS_DIR.glob("*/SKILL.md")):
            # T-337：点号开头是内部台账目录（.overrides 覆盖层 / .archived 停用区），
            # 里面的 SKILL.md 不是生效提示词，绝不登记成版本、更不许被发布写回激活。
            if path.parent.name.startswith("."):
                continue
            if _skill_frontmatter_type(path) in SKILL_ASSET_TYPES:
                yield (
                    path, f"skill.{path.parent.name}",
                    OWNER_SKILL, ACT_SKILL_FILE, _read_skill_md_body,
                )
                continue
            yield path, path.parent.name, OWNER_FUNCTION, ACT_PROMPT_FILE, _read_skill_md_body
    if SKILLS_DIR.exists():
        for path in sorted(SKILLS_DIR.glob("*.md")):
            yield path, f"skill.{path.stem}", OWNER_SKILL, ACT_SKILL_FILE, None


# ============================================================
# 审计
# ============================================================

async def audit_log(limit: int = 100, prompt_id: str = "") -> List[Dict[str, Any]]:
    db = await _connect()
    try:
        if prompt_id:
            cur = await db.execute(
                "SELECT * FROM prompt_audit_log WHERE prompt_id = ?"
                " ORDER BY id DESC LIMIT ?",
                (prompt_id, limit),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM prompt_audit_log ORDER BY id DESC LIMIT ?", (limit,)
            )
        return [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()


__all__ = [
    "PROMPTS_DIR", "SKILLS_DIR", "BUILTIN_SKILLS_DIR",
    "STATUS_DRAFT", "STATUS_EVALUATED", "STATUS_PUBLISHED", "STATUS_ARCHIVED",
    "ACT_PROMPT_FILE", "ACT_SKILL_FILE", "ACT_PENDING",
    "OWNER_FUNCTION", "OWNER_SKILL", "OWNER_AGENT",
    "register_prompt", "list_prompts", "get_prompt_entry", "list_versions",
    "get_version", "get_effective_content", "create_version", "diff_versions",
    "publish_version", "rollback_prompt", "record_eval_result",
    "simulate_proposal", "get_proposal", "list_proposals",
    "confirm_proposal", "reject_proposal",
    "sync_from_disk", "audit_log",
]
