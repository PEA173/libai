# backend/app/api/skill_api.py
"""
技能管理 API — 统一技能激活态持久化、导入导出、列表查询。

对接前端 SkillManager / SkillPlaza，补齐后端缺失的技能管理能力。
采用 OpenWrite 的设计思路（settings 表存激活列表 + zip 导入导出 + 安全校验）。
"""
import io
import re
import json
import hashlib
import asyncio
import zipfile
import logging
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Query
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skills", tags=["skills"])


def _clear_reader_prompt_cache() -> None:
    """作废 reader_v2 注册表的 lru_cache（T-277/A3）。

    core 注册表按文件 mtime 自失效，reader_v2 那条是 @lru_cache 永不自失效：
    保存/回滚/恢复默认后不一并清掉，技能页改完就得重启后端才生效。
    """
    try:
        from app.reader_v2.extraction import prompt_registry as reader_prompt_registry
        reader_prompt_registry.clear_cache()
    except Exception as e:  # 缓存作废失败不该让保存失败，但必须留痕
        logger.warning(f"[SkillApi] reader_v2 提示词缓存作废失败: {e}")


# ============================================================
# 激活态持久化（对标 OpenWrite active_skill_ids）
# ============================================================

class ActiveSkillsRequest(BaseModel):
    """更新激活技能列表请求"""
    skill_ids: List[str] = Field(description="激活的技能 ID 列表")


@router.get("/active")
async def get_active_skills():
    """获取当前激活的技能 ID 列表（严格区分 UNCONFIGURED, CONFIGURED_EMPTY, CONFIGURED_ACTIVE, CONFIG_READ_ERROR）"""
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT, "
                "category TEXT DEFAULT 'skills', "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ) as cursor:
                row = await cursor.fetchone()
                if row is None or row[0] is None:
                    return {"code": 0, "data": {"active_skill_ids": None, "is_configured": False, "status": "UNCONFIGURED"}}
                try:
                    ids = json.loads(row[0])
                except Exception as json_err:
                    logger.error(f"[SkillApi] active_skill_ids JSON 解析失败: {json_err}")
                    return {"code": 500, "message": f"技能配置损坏: {json_err}", "data": {"active_skill_ids": [], "is_configured": None, "status": "CONFIG_READ_ERROR", "error": str(json_err)}}
                status = "CONFIGURED_EMPTY" if len(ids) == 0 else "CONFIGURED_ACTIVE"
                return {"code": 0, "data": {"active_skill_ids": ids, "is_configured": True, "status": status}}
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"获取激活技能列表失败: {e}")
        return {"code": 500, "message": f"获取激活技能列表失败: {e}", "data": {"active_skill_ids": [], "is_configured": None, "status": "CONFIG_READ_ERROR", "error": str(e)}}


@router.put("/active")
async def set_active_skills(request: ActiveSkillsRequest):
    """设置激活的技能 ID 列表（P1-1 纵深保护：强制保留所有 system 底层规则，不允许通过批量接口关闭）。"""
    effective_ids = list(dict.fromkeys(request.skill_ids or []))
    try:
        root = _skills_root()
        if root.is_dir():
            existing = set(effective_ids)
            for p in sorted(root.iterdir()):
                if not p.is_dir() or p.name.startswith(".") or p.name == "_learned":
                    continue
                if not (p / "SKILL.md").is_file():
                    continue
                sid = p.name
                if _classify_skill_tier(sid, is_builtin=_is_builtin_skill(sid)) == "system" and sid not in existing:
                    effective_ids.append(sid)
                    existing.add(sid)
    except Exception as _sys_err:
        logger.debug("[SkillApi] 保留 system 底层规则列表跳过: %s", _sys_err)
    value = json.dumps(effective_ids, ensure_ascii=False)
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "INSERT INTO settings (key, value, category) VALUES ('active_skill_ids', ?, 'skill') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (value,)
            )
            await db.commit()
        finally:
            await db.close()
        # P0-2：启用态同时决定 DSH 技能目录里挂哪些技能（下一轮内核快照即生效）
        from app.core import dsh_skill_catalog

        sync_ok, sync_why = await asyncio.to_thread(dsh_skill_catalog.sync, effective_ids)
        if not sync_ok:
            # 保存已落库，但对话侧目录没同步上：code=2 明示部分成功，
            # 不再用 code:0「已更新」把失败吞掉（前端读 dsh_catalog 显示）。
            logger.warning("[SkillApi] DSH 技能目录同步未完成：%s", sync_why)
            return {"code": 2,
                    "message": "激活列表已保存，但对话侧技能目录同步失败，启停暂未在对话里生效",
                    "data": {"active_skill_ids": effective_ids, "is_configured": True,
                             "dsh_catalog_ok": False, "dsh_catalog": sync_why}}
        return {"code": 0, "message": "激活技能列表已更新",
                "data": {"active_skill_ids": effective_ids, "is_configured": True,
                         "dsh_catalog_ok": True, "dsh_catalog": sync_why}}
    except Exception as e:
        logger.error(f"设置激活技能列表失败: {e}")
        return {"code": 1, "message": f"保存失败: {e}"}


@router.put("/active/{skill_id}")
async def toggle_skill_active(skill_id: str, active: bool = Query(...)):
    """切换单个技能的激活状态（未配置时默认全启用，禁用单个不意外禁用其他）"""
    # P1-1：系统底层规则（tier == system）只读保护，禁止关闭
    if not active and _classify_skill_tier(skill_id, is_builtin=_is_builtin_skill(skill_id)) == "system":
        return {"code": 403, "message": "该项属于系统底层规则，为保障软件稳定运行不支持关闭。"}
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT, "
                "category TEXT DEFAULT 'skills', "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ) as cursor:
                row = await cursor.fetchone()

            if row and row[0] is not None:
                current_ids = set(json.loads(row[0]))
            else:
                # 未配置过：基准为当前系统所有可用技能的集合，避免单独切换一个技能导致其他技能全部意外禁用
                from app.core.skill_curator import SkillCurator
                curator_skills = SkillCurator().list_skills().get("skills", [])
                current_ids = {s.get("name") for s in curator_skills if s.get("name")}
                try:
                    from app.core.gepa_learner import SkillRepository
                    gepa_skills = SkillRepository().load_all_skills()
                    for gs in gepa_skills:
                        current_ids.add(gs.id)
                except Exception as e:
                    logger.debug(f"加载 GEPA 备选技能失败: {e}")

            if active:
                current_ids.add(skill_id)
            else:
                current_ids.discard(skill_id)

            value = json.dumps(list(current_ids), ensure_ascii=False)
            await db.execute(
                "INSERT INTO settings (key, value, category) VALUES ('active_skill_ids', ?, 'skill') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (value,)
            )
            await db.commit()
        finally:
            await db.close()
        # P0-2：单个技能启停也要同步 DSH 精选目录；失败只降级，不反噬技能页保存
        from app.core import dsh_skill_catalog

        sync_ok, sync_why = await asyncio.to_thread(dsh_skill_catalog.sync, current_ids)
        if not sync_ok:
            logger.warning("[SkillApi] DSH 技能目录同步未完成：%s", sync_why)
            return {"code": 2,
                    "message": f"技能 {skill_id} 的启停已保存，但对话侧技能目录同步失败，暂未在对话里生效",
                    "data": {"active_skill_ids": list(current_ids), "is_configured": True,
                             "dsh_catalog_ok": False, "dsh_catalog": sync_why}}
        return {"code": 0, "message": f"技能 {skill_id} 已{'激活' if active else '停用'}",
                "data": {"active_skill_ids": list(current_ids), "is_configured": True,
                         "dsh_catalog_ok": True, "dsh_catalog": sync_why}}
    except Exception as e:
        logger.error(f"切换技能激活状态失败: {e}")
        return {"code": 1, "message": f"操作失败: {e}"}



# ============================================================
# 技能存储目录 / frontmatter / 权限门（2026-10-23 技能页改造）
# ============================================================

EDIT_LOG_DDL = """
CREATE TABLE IF NOT EXISTS skill_edit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id TEXT NOT NULL,
    action TEXT NOT NULL,
    before_content TEXT,
    after_content TEXT,
    diff_text TEXT,
    actor TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS skill_defaults (
    skill_id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    created_at TEXT
);
"""


def _parse_skill_frontmatter(text: str) -> dict:
    """轻量 frontmatter 解析（只认技能页需要的字段，容错优先）。"""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta: dict = {}
    current_list = None
    for raw in text[3:end].splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("- ") and current_list is not None:
            meta.setdefault(current_list, []).append(line.lstrip()[2:].strip().strip('"\''))
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip(), val.strip()
        if not val:
            current_list = key
            meta[key] = []
        else:
            current_list = None
            low = val.lower()
            if low in ("true", "false"):
                meta[key] = (low == "true")
            elif val.startswith("[") and val.endswith("]"):
                meta[key] = [x.strip().strip('"\'') for x in val[1:-1].split(",") if x.strip()]
            else:
                meta[key] = val.strip('"\'')
    return meta


def _skills_root() -> Path:
    from app.core.paths import SKILLS_ROOT
    return SKILLS_ROOT


def _safe_skill_id(skill_id: str) -> str:
    """技能 id 归一：只挡路径分隔符与 ..，不改写 id 本身（get_prompt 认原始 id）。"""
    safe = re.sub(r"[\\/]", "_", str(skill_id or "")).strip()
    return "" if not safe or safe in (".", "..") else safe


def _is_builtin_skill(skill_id: str) -> bool:
    """是不是产品自带的内置技能（144 提示词包 + 8 迁移技能）。见 skill_curator 同名片。"""
    from app.core.skill_curator import is_builtin_skill
    return is_builtin_skill(skill_id, _skills_root())


def _skill_dir_path(skill_id: str) -> Optional[Path]:
    """已落盘的技能目录（skills/<id>/SKILL.md 存在才算）。"""
    safe = _safe_skill_id(skill_id)
    if not safe:
        return None
    candidate = _skills_root() / safe / "SKILL.md"
    return candidate if candidate.exists() else None


def _override_meta(skill_id: str) -> dict:
    """覆盖层台账（谁改的/什么时候/改之前的原版 sha256）；没有覆盖返回 {}。"""
    from app.core.skill_curator import read_override
    try:
        info = read_override(skill_id, _skills_root())
    except Exception as e:
        logger.warning(f"[SkillApi] 读取技能 {skill_id} 覆盖层失败: {e}")
        return {}
    return (info or {}).get("meta") or {}


def _has_override(skill_id: str) -> bool:
    return bool(_override_meta(skill_id))


def _effective_skill_body(skill_id: str) -> str:
    """技能当前生效正文：覆盖层优先，其次技能包本身（内置原文件）。"""
    from app.core.skill_curator import effective_skill_body
    return effective_skill_body(skill_id, _skills_root())


def _archived_skill_rows() -> list:
    """停用中的内置技能（「已停用」区可恢复），带正文供面板预览。"""
    from app.core.skill_curator import archived_skills
    rows = []
    for entry in archived_skills(_skills_root()):
        sid = str(entry.get("id") or "")
        skill_md = Path(str(entry.get("archived_path") or "")) / "SKILL.md"
        meta: dict = {}
        body = ""
        try:
            if skill_md.exists():
                text = skill_md.read_text(encoding="utf-8")
                meta = _parse_skill_frontmatter(text)
                body = _split_skill_body(text)
        except Exception as e:
            logger.warning(f"[SkillApi] 读取停用技能 {sid} 正文失败: {e}")
        rows.append({
            "id": sid,
            "name": _zh_display_name(meta, sid),
            "display_name": _zh_display_name(meta, sid),
            "description": meta.get("description", ""),
            "when_to_use": "、".join(meta.get("keywords") or []) if isinstance(meta.get("keywords"), list) else "",
            "type": "builtin",
            "origin": "builtin",
            "source": "内置",
            "active": False,
            "archived": True,
            "modified": bool(entry.get("override_path")),
            "restorable": True,
            "deletable": False,
            "archived_at": entry.get("created_at", ""),
            "actor": entry.get("actor", ""),
            "reason": entry.get("reason", ""),
            "sha256": entry.get("sha256", ""),
            "path": str(skill_md) if skill_md.exists() else str(entry.get("archived_path") or ""),
            "content": body,
        })
    return rows


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def _zh_display_name(meta: dict, fallback: str = "") -> str:
    """技能显示名强制中文。

    用户口径：技能管理页所有技能必须中文命名。历史技能 id 是英文 snake_case，
    但 description 基本都是中文；这里从描述首个短句提炼中文名，不改磁盘
    frontmatter、不破坏 id/path，保证列表与提示词面板都显示中文。
    """
    raw = str(meta.get("display_name") or meta.get("name") or fallback or "").strip()
    if raw and _has_cjk(raw):
        return raw
    desc = str(meta.get("description") or "").strip()
    if desc:
        candidate = re.split(r"[。；;，,：:（(]", desc)[0].strip()
        candidate = re.sub(r"^(用于|负责|一个|该技能|提供|帮助)", "", candidate).strip()
        if candidate and _has_cjk(candidate):
            return candidate[:16]
    keywords = meta.get("keywords") if isinstance(meta.get("keywords"), list) else []
    for kw in keywords:
        if _has_cjk(str(kw)):
            return str(kw)[:12]
    return "未命名技能"


def _write_skill_body(path: Path, body: str) -> None:
    """只替换 frontmatter 之后的正文，保留技能元数据不动。"""
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^(---\n.*?\n---\n)(.*)$", text, re.DOTALL)
    front = m.group(1) if m else ""
    path.write_text(front + "\n" + body.strip() + "\n", encoding="utf-8")


async def _skill_db():
    from app.core.database import get_standalone_db
    db = await get_standalone_db("app")
    await db.executescript(EDIT_LOG_DDL)
    await db.commit()
    return db


async def _default_snapshot(skill_id: str) -> str:
    """读取默认快照正文（版本层老技能兼容：首次播种时用它当内置原版 v1）。"""
    db = await _skill_db()
    try:
        async with db.execute(
            "SELECT content FROM skill_defaults WHERE skill_id = ?", (skill_id,)
        ) as cur:
            row = await cur.fetchone()
    finally:
        await db.close()
    return (row[0] if row else "") or ""


async def _record_version_change(
    skill_id: str,
    before_body: str,
    after_body: str,
    actor: str,
    summary: str,
    origin: str = "derived",
) -> Optional[dict]:
    """登记技能版本（旁路：任何异常只告警，绝不回滚正文保存）。"""
    try:
        from app.services import skill_versioning
        return await skill_versioning.record_change(
            skill_id, before_body, after_body,
            actor=actor, summary=summary, origin=origin,
            legacy_original=await _default_snapshot(skill_id),
        )
    except Exception as e:
        logger.warning(f"[SkillApi] 技能 {skill_id} 版本留痕失败（不影响正文保存）: {e}")
        return None


async def _full_permission_enabled() -> bool:
    """完全权限判定：与 AgentPermissionPicker 一致（allow_terminal=True 即完全权限）。"""
    try:
        db = await get_standalone_db_safe()
        try:
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'agent_security_policy'"
            ) as cur:
                row = await cur.fetchone()
            if row and row[0]:
                return bool(json.loads(row[0]).get("allow_terminal", False))
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[SkillApi] 读取权限策略失败（按无权限处理）: {e}")
    return False


async def get_standalone_db_safe():
    from app.core.database import get_standalone_db
    return await get_standalone_db("app")


def _legacy_flat_names(root: Path) -> list:
    """根目录下的历史平铺技能文件名（运行时读不到，待迁移为 <id>/SKILL.md）。"""
    try:
        return sorted(p.name for p in root.glob("*.md")) if root.exists() else []
    except Exception as e:
        logger.debug(f"[SkillApi] 扫描平铺技能失败: {e}")
        return []


def _dir_stats(root: Path) -> dict:
    """统计技能存储布局。

    builtin：产品内置技能包 <id>/SKILL.md（id 在 skills/.builtin_manifest.json 里：
             144 个提示词包 + 8 个迁移技能，**不能删除，只能停用**）
    custom：用户自己新建的技能 <id>/SKILL.md（不在清单里：可以直接改、可以真删）
            加历史平铺 <name>.md（旧 save 产物，运行时读不到，等迁移）
    learned：_learned/<id>.md（GEPA）

    T-337：内置/自定义不再按 frontmatter type 分——用户技能与迁移技能都是
    type: custom，只有产品清单分得出来。
    """
    builtin = custom = learned = 0
    total_bytes = 0
    product_bytes = system_bytes = 0
    if root.exists():
        for child in root.iterdir():
            if child.name == "_learned":
                files = list(child.glob("*.md"))
                learned += len(files)
                for f in files:
                    size = f.stat().st_size
                    total_bytes += size
                    product_bytes += size
                continue
            if child.is_dir():
                md = child / "SKILL.md"
                if md.exists():
                    is_builtin = _is_builtin_skill(child.name)
                    if is_builtin:
                        builtin += 1
                    else:
                        custom += 1
                    size = md.stat().st_size
                    total_bytes += size
                    # 与前端分区同口径：product = 作者能改能关的技能；system = 只读规则
                    if _classify_skill_tier(child.name, is_builtin=is_builtin) == "product":
                        product_bytes += size
                    else:
                        system_bytes += size
            elif child.suffix == ".md":
                custom += 1
                size = child.stat().st_size
                total_bytes += size
                product_bytes += size
    return {
        "builtin": builtin,
        "custom": custom,
        "learned": learned,
        "total_bytes": total_bytes,
        "product_bytes": product_bytes,
        "system_bytes": system_bytes,
    }


def _is_custom_skill(skill_md: Path) -> bool:
    """自定义技能判定：save_skill 写的 frontmatter 带 type: custom。"""
    try:
        meta = _parse_skill_frontmatter(skill_md.read_text(encoding="utf-8"))
    except Exception as e:
        logger.debug(f"[SkillApi] 判定自定义技能失败 {skill_md}: {e}")
        return False
    return str(meta.get("type", "")).strip().lower() == "custom"


# ============================================================
# 统一技能列表（合并 skill_curator + GEPA）
# ============================================================

# 数据源优先级（仅作信息完整度打分的末位比较：目录扫描 > curator 转发 > GEPA 台账）
_SKILL_SOURCE_RANK = {"builtin": 3, "curator": 2, "gepa": 1}
_SKILL_EMPTY_VALUES = ("", None, [], {})


def _skill_row_richness(row: dict) -> tuple:
    """一行的信息完整度：frontmatter 元数据 > 目录路径 > 已填字段数 > 数据源优先级。"""
    path = str(row.get("path") or "")
    has_meta = bool(row.get("keywords") or row.get("slug") or "agent_visible" in row)
    filled = sum(1 for v in row.values() if v not in _SKILL_EMPTY_VALUES)
    return (
        1 if has_meta else 0,
        1 if path.endswith("SKILL.md") else 0,
        filled,
        _SKILL_SOURCE_RANK.get(str(row.get("type") or ""), 0),
    )


def _merge_skill_rows(rows: list) -> list:
    """同一 id 归并成一行（T-335）。

    数据源 1（skill_curator 目录扫描）与数据源 3（skills/<id>/SKILL.md 扫描）读的是
    同一个目录，于是每个技能被追加两次（154 个技能 → 306 行，面板出现重复行）。
    这里按 id 归并：
      - 保留信息最全的一条当主行（有 frontmatter 元数据 / 有目录路径 / 有 agent_visible）；
      - 其余数据源只用于补主行的空字段，不再追加重复行；
      - sources 字段记录看到过该 id 的全部数据源；只在单一源出现即为孤儿
        （迁移完成后「只在根目录扫描里出现」应为 0）。
    """
    merged: dict = {}
    rank: dict = {}
    order: list = []
    for row in rows:
        sid = str(row.get("id") or "")
        if not sid:
            continue
        src = str(row.get("_source") or row.get("type") or "")
        if sid not in merged:
            primary = dict(row)
            primary.pop("_source", None)
            primary["sources"] = [src] if src else []
            merged[sid] = primary
            rank[sid] = _skill_row_richness(row)
            order.append(sid)
            continue
        prev = merged[sid]
        new_rank = _skill_row_richness(row)
        if new_rank > rank[sid]:
            primary, secondary = dict(row), prev
            rank[sid] = new_rank
        else:
            primary, secondary = prev, dict(row)
        primary.pop("_source", None)
        primary.setdefault("sources", [])
        for key, val in secondary.items():
            if key in ("_source", "id", "type", "source", "sources"):
                continue
            if primary.get(key) in _SKILL_EMPTY_VALUES:
                primary[key] = val
        for seen in [src] + list(secondary.get("sources") or []):
            if seen and seen not in primary["sources"]:
                primary["sources"].append(seen)
        merged[sid] = primary
    return [merged[sid] for sid in order]


# 方案 A：全仓实查 0 代码引用的闲置内置技能（从列表隐藏，避免作者改了却永不触发）
_HIDDEN_UNUSED_BUILTIN_IDS: frozenset[str] = frozenset({
    "continuation_master",
    "dialogue_generator",
    "rhythm_pacing",
    "method_card_1",
    "method_social_stratigraphy",
    "method_stakeholder_profiling",
})

# P0-1 + 方案 A 精简版：只把作者真正会关心和调口味的核心创作技能展示在主列表（15 条）；
# 后台 JSON 管道提示词、无关外挂（douyin-open-cli）与已合并的 6 个细分审稿全部归入内部/别名，不打扰作者。
_PRODUCT_SKILL_IDS: frozenset[str] = frozenset({
    # 扫榜与选题（2：含脑洞拆解，对话/熔炼共用）
    "ranking_scan_prompt",
    "brainhole_framework",
    "plot_library",
    # 拆书与熔书（3）
    "deconstruct",
    "melt_split_book",
    "melt_fuse_cards",
    # 开书孵化核心（5）
    "incubate_stage_title",
    "incubate_stage_intro",
    "incubate_stage_outline",
    "incubate_stage_characters",
    "incubate_stage_gold_finger",
    # 审稿与润色（3：全方位审稿 + 去AI味 + 正文润色）
    "review_chief_editor",
    "humanizer_de_ai_audit",
    "ai_polish_editor",
    # 封面与漫剧（2）
    "cover_prompt_designer",
    "adapt",
})

_CONTRACT_DOT_FIELD_RE = re.compile(r"^\s*[-*]\s*([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*)\s*[:：]", re.MULTILINE)
_CONTRACT_JSON_KEY_RE = re.compile(r'"([a-zA-Z_][a-zA-Z0-9_]{2,})"\s*:')
_TEMPLATE_PLACEHOLDER_RE = re.compile(r"(?<!\{)\{([a-zA-Z_][a-zA-Z0-9_]*)\}(?!\})")


def _classify_skill_tier(skill_id: str, *, is_builtin: bool, is_gepa: bool = False) -> str:
    """P0-1 分层：自定义/学习技能与 39+ 个创作技能归 product；其余内置底层模板归 system（只读保护）。"""
    if is_gepa or not is_builtin:
        return "product"
    sid = str(skill_id or "").strip()
    return "product" if sid in _PRODUCT_SKILL_IDS else "system"


def _classify_skill_category(skill_id: str, tier: str) -> str:
    """按业务领域归类，便于前端分组展示。"""
    if tier == "system":
        return "系统规则"
    s = str(skill_id or "").lower()
    if s.startswith("cover"):
        return "封面创作"
    if s.startswith(("ranking", "trend", "default_ranking", "default_market", "market", "benchmark")):
        return "扫榜与市场"
    if s.startswith(("decon", "melt", "originality")):
        return "拆书与熔书"
    if s.startswith(("incubate", "contract", "brainhole")):
        return "孵化与书名"
    if s.startswith(("character", "world", "method_", "cognition", "contradiction", "card_")):
        return "角色与方法论"
    if s.startswith(("plot", "continuation", "chapter_summary", "adapt")):
        return "剧情与改编"
    if s.startswith(("ai_polish", "polishing", "dialogue", "humanizer", "ai_audit", "review_")):
        return "润色与审校"
    return "扩展与自定义"


def _dialogue_catalog_ids() -> set:
    """对话可用技能 id 集（DSH 目录白名单 + 自定义技能自动入目录）。

    启停开关的真消费方只有目录同步（白名单 ∩ 启用集）；不在白名单的
    是内部流水线技能，后端按名直读、不看 active_skill_ids。技能页据
    此分区明示，不给内部技能假开关。清单读不到 ⇒ 空集（全按内部明示，
    不谎报对话可用）。"""
    try:
        from app.core.dsh_skill_catalog import discover_custom_skill_ids, load_catalog
        data, why = load_catalog()
        if why:
            logger.warning("[SkillApi] 技能目录白名单读取失败：%s", why)
            return set(discover_custom_skill_ids(_skills_root()))
        ids = {str(x).strip() for x in (data.get("ids") or []) if str(x).strip()}
        ids.update(discover_custom_skill_ids(_skills_root()))
        return ids
    except Exception as e:
        logger.warning("[SkillApi] 技能目录白名单读取失败：%s", e)
        return set()


def _extract_json_contract_fields(body: str) -> list[str]:
    """P0-3/P1-2：从含中英文严格 JSON 输出协议的技能正文中提取必需字段名，防止作者误删导致静默降级。"""
    text = str(body or "")
    if not re.search(
        r"(?:严格\s*JSON|纯\s*JSON|JSON\s*格式|输出\s*JSON|strict\s*JSON|valid\s*JSON|JSON\s*object|return\s*(?:only\s*)?JSON|output\s*(?:only\s*)?JSON)",
        text,
        re.IGNORECASE,
    ):
        return []
    fields: list[str] = []
    seen: set[str] = set()
    for m in _CONTRACT_DOT_FIELD_RE.finditer(text):
        key = m.group(1).strip()
        if key and key not in seen:
            seen.add(key)
            fields.append(key)
    if not fields:
        for m in _CONTRACT_JSON_KEY_RE.finditer(text):
            key = m.group(1).strip()
            if key and key not in seen:
                seen.add(key)
                fields.append(key)
    return fields[:24]


def _validate_json_contract_preserved(original_body: str, new_body: str) -> list[str]:
    """返回在 new_body 中缺失的必填契约字段列表（空列表表示通过）。"""
    required = _extract_json_contract_fields(original_body)
    if not required:
        return []
    return [f for f in required if f not in new_body]


def _extract_template_placeholders(body: str) -> set[str]:
    """P1-2：提取正文中的单花括号模板占位符（跳过代码块内 JSON 示例）。"""
    no_code = re.sub(r"```[\s\S]*?```", "", str(body or ""))
    return set(_TEMPLATE_PLACEHOLDER_RE.findall(no_code))


def _validate_placeholders_preserved(original_body: str, new_body: str) -> tuple[list[str], list[str]]:
    """返回 (缺失的占位符, 新增的未知占位符)；两者均为空表示通过。"""
    orig_phs = _extract_template_placeholders(original_body)
    if not orig_phs:
        return [], []
    new_phs = _extract_template_placeholders(new_body)
    missing = sorted(orig_phs - new_phs)
    added = sorted(new_phs - orig_phs)
    return missing, added


def _check_body_contracts(original_body: str, new_body: str) -> Optional[dict]:
    """统一执行 JSON 契约字段校验 + 模板占位符集合比对；通过返回 None，不通过返回错误响应字典。"""
    missing_fields = _validate_json_contract_preserved(original_body, new_body)
    if missing_fields:
        return {
            "code": 400,
            "message": f"保存被拦截：正文缺少必需的输出字段（{', '.join(missing_fields[:8])}），修改后会导致功能解析降级，请保留这些字段名。",
            "data": {"missing_fields": missing_fields},
        }
    missing_phs, added_phs = _validate_placeholders_preserved(original_body, new_body)
    if missing_phs or added_phs:
        parts = []
        if missing_phs:
            parts.append("缺少变量 " + "、".join(f"{{{p}}}" for p in missing_phs))
        if added_phs:
            parts.append("存在未知变量 " + "、".join(f"{{{p}}}" for p in added_phs))
        return {
            "code": 400,
            "message": f"保存被拦截：模板占位符已变动（{'；'.join(parts)}），请保持原有占位符不变。",
            "data": {"missing_placeholders": missing_phs, "added_placeholders": added_phs},
        }
    return None


@router.get("/list")
async def list_all_skills():
    """列出所有可用技能（合并 skill_curator 和 GEPA 两个数据源，准确标注激活态）"""
    skills = []

    # 数据源 1: skill_curator
    try:
        from app.core.skill_curator import SkillCurator
        curator = SkillCurator()
        result = curator.list_skills()
        if result.get("success"):
            for s in result.get("skills", []):
                skills.append({
                    "_source": "curator",
                    "id": s.get("name", ""),
                    "name": _zh_display_name(s, s.get("name", "")),
                    "display_name": _zh_display_name(s, s.get("name", "")),
                    "description": s.get("description", ""),
                    "when_to_use": s.get("when_to_use", ""),
                    "type": "curator",
                    "source": "人工沉淀",
                    "path": s.get("path", ""),
                })
    except Exception as e:
        logger.debug(f"加载 skill_curator 技能列表失败: {e}")

    # 数据源 2: GEPA
    try:
        from app.core.gepa_learner import SkillRepository
        repo = SkillRepository()
        learned = repo.load_all_skills()
        for s in learned:
            skills.append({
                "_source": "gepa",
                "id": s.id,
                "name": _zh_display_name({"name": s.name, "description": s.description}, s.name),
                "display_name": _zh_display_name({"name": s.name, "description": s.description}, s.name),
                "description": s.description,
                "when_to_use": s.trigger_pattern,
                "type": "gepa",
                "source": "自动学习",
                "confidence": round(s.confidence, 2),
                "success_rate": round(s.success_rate, 2),
                "usage_count": s.usage_count,
            })
    except Exception as e:
        logger.debug(f"加载 GEPA 技能列表失败: {e}")

    # 数据源 3: 根目录 skills/<id>/SKILL.md 内置技能包（2026-10-23 单一真源）
    try:
        root = _skills_root()
        for skill_dir in sorted(root.iterdir()):
            if not skill_dir.is_dir() or skill_dir.name == "_learned" or skill_dir.name.startswith("."):
                continue
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.exists():
                continue
            text = skill_md.read_text(encoding="utf-8")
            meta = _parse_skill_frontmatter(text)
            keywords = meta.get("keywords") if isinstance(meta.get("keywords"), list) else []
            zh_name = _zh_display_name(meta, skill_dir.name)
            # frontmatter type: custom 是「用户技能资产」（_dir_stats 同口径统计）；
            # 面板按 type 分区（builtin 内置 / curator 自定义 / gepa 自动学习），
            # 这里如实标注，避免去重后 8 个自定义技能全被当成内置、自定义分区变空。
            is_builtin = _is_builtin_skill(skill_dir.name)
            skills.append({
                "_source": "builtin",
                "id": meta.get("name") or skill_dir.name,
                "name": zh_name,
                "slug": skill_dir.name,
                "display_name": zh_name,
                "description": meta.get("description", ""),
                "when_to_use": "、".join(keywords),
                "keywords": keywords,
                "type": "builtin" if is_builtin else "curator",
                "origin": "builtin" if is_builtin else "mine",
                "source": "内置" if is_builtin else "我的",
                "modified": _has_override(skill_dir.name),
                "contract_fields": _extract_json_contract_fields(_split_skill_body(text)),
                "agent_visible": bool(meta.get("agent_visible", True)),
                "path": str(skill_md),
            })
    except Exception as e:
        logger.warning(f"加载内置技能列表失败: {e}")

    # T-335：三个数据源看的是同一批文件，同一 id 只留一行（此前每技能被追加两次）
    skills = _merge_skill_rows(skills)

    # 方案 A：隐藏已被合并到主技能的旧别名以及全仓 0 引用的闲置内置技能（旧调用仍由 SKILL_ALIASES 兜底）
    from app.core.prompt_registry import SKILL_ALIASES
    skills = [
        s for s in skills
        if str(s.get("id") or "") not in SKILL_ALIASES
        and str(s.get("slug") or "") not in SKILL_ALIASES
        and str(s.get("id") or "") not in _HIDDEN_UNUSED_BUILTIN_IDS
        and str(s.get("slug") or "") not in _HIDDEN_UNUSED_BUILTIN_IDS
    ]

    # T-337：来源/类型一律按「产品清单 + 磁盘」归一，不让数据源合并顺序决定标签。
    # 标签错了用户就会以为内置技能能删（实际上后端会拒绝），所以这里必须确定。
    for s in skills:
        sid = str(s.get("id") or "")
        slug = str(s.get("slug") or sid)
        on_disk = _skill_dir_path(slug) is not None or _skill_dir_path(sid) is not None
        if not on_disk and s.get("type") == "gepa":
            s["origin"] = "learned"
            s["source"] = "自动学习"
            s["tier"] = "product"
            s["category"] = "自动学习"
            s["modified"] = False
            s["deletable"] = True
            s["editable"] = False
            s["restorable"] = False
            continue
        s["slug"] = slug
        is_builtin = _is_builtin_skill(slug) or _is_builtin_skill(sid)
        tier = _classify_skill_tier(slug or sid, is_builtin=is_builtin)
        s["type"] = "builtin" if is_builtin else "curator"
        s["origin"] = "builtin" if is_builtin else "mine"
        s["source"] = "内置" if is_builtin else "我的"
        s["tier"] = tier
        s["category"] = _classify_skill_category(slug or sid, tier)
        s["modified"] = _has_override(sid) or _has_override(slug)
        # P0-2 选项 A：创作技能（product）可改正文；系统底层规则（system）只读保护
        s["editable"] = (tier != "system")
        s["deletable"] = not is_builtin
        s["restorable"] = is_builtin and s["modified"]
        s["archived"] = False
        if s["modified"]:
            meta = _override_meta(sid) or _override_meta(slug)
            s["modified_at"] = meta.get("updated_at", "")
            s["modified_by"] = meta.get("actor", "")
            s["original_sha256"] = meta.get("original_sha256", "")
            s["override_revision"] = meta.get("revision", "")

    # 获取激活列表与配置状态（严格区分 UNCONFIGURED, CONFIGURED_EMPTY, CONFIGURED_ACTIVE, CONFIG_READ_ERROR）
    config_status = "UNCONFIGURED"
    active_ids = set()
    db_read_error: Optional[str] = None

    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT, "
                "category TEXT DEFAULT 'skills', "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ) as cursor:
                row = await cursor.fetchone()
            if row is not None and row[0] is not None:
                try:
                    loaded_ids = json.loads(row[0])
                    config_status = "CONFIGURED_EMPTY" if len(loaded_ids) == 0 else "CONFIGURED_ACTIVE"
                    active_ids = set(loaded_ids)
                except Exception as je:
                    config_status = "CONFIG_READ_ERROR"
                    db_read_error = f"JSON 解析失败: {je}"
            else:
                config_status = "UNCONFIGURED"
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"[SkillApi] 获取 active_skill_ids 数据库异常: {e}")
        config_status = "CONFIG_READ_ERROR"
        db_read_error = str(e)

    # 安全防御：数据库故障时必须 fail-closed，严禁默认启用所有技能！
    if config_status == "CONFIG_READ_ERROR":
        for s in skills:
            s["active"] = False
        return {
            "code": 500,
            "message": f"技能配置存储异常: {db_read_error}。为保障系统安全，已暂停全部技能 (fail-closed)。",
            "data": {
                "skills": skills,
                "total": len(skills),
                "is_configured": None,
                "status": "CONFIG_READ_ERROR",
                "error": db_read_error,
            }
        }

    is_configured = (config_status != "UNCONFIGURED")
    for s in skills:
        if config_status == "UNCONFIGURED":
            # 未配置时默认全部激活
            s["active"] = True
        else:
            # 已配置时严格按照用户已保存的集合判定，停用技能保留在列表中且 active 为 False
            s["active"] = (s["id"] in active_ids or s["name"] in active_ids)

    # 对话可用分区真源：白名单内的启停才改变对话里模型能加载的技能集
    dialogue_ids = _dialogue_catalog_ids()
    for s in skills:
        s["dialogue_available"] = (
            str(s.get("id") or "") in dialogue_ids
            or str(s.get("slug") or "") in dialogue_ids
        )

    root = _skills_root()
    stats = _dir_stats(root)
    # 停用中的内置技能不进启用列表（不进 get_prompt 的可选集），单独一栏等恢复
    archived = _archived_skill_rows()
    archived_ids = {row["id"] for row in archived}
    skills = [s for s in skills if s.get("id") not in archived_ids and s.get("slug") not in archived_ids]
    stats.update({
        "total": len(skills),
        "active": sum(1 for x in skills if x.get("active")),
        "product_total": sum(1 for x in skills if x.get("tier") == "product"),
        "system_total": sum(1 for x in skills if x.get("tier") == "system"),
        "custom_total": sum(1 for x in skills if x.get("type") == "curator"),
        "builtin_total": sum(1 for x in skills if x.get("type") == "builtin"),
        "learned_total": sum(1 for x in skills if x.get("type") == "gepa"),
        "archived_total": len(archived),
        "modified_total": sum(1 for x in skills if x.get("modified")),
        "dialogue_total": sum(1 for x in skills if x.get("dialogue_available")),
    })
    return {"code": 0, "data": {
        "skills": skills,
        "archived": archived,
        "total": len(skills),
        "is_configured": is_configured,
        "status": config_status,
        "stats": stats,
        "skills_root": str(root),
        # T-323：旧版平铺 skills/*.md 运行时读不到，已从 skills 列表剔除；
        # 这里只透明上报文件清单，供「待迁移」提示与迁移脚本使用。
        "legacy_flat": _legacy_flat_names(root),
        "full_permission": await _full_permission_enabled(),
    }}


# ============================================================
# zip 导入/导出（对标 OpenWrite 安全校验）
# ============================================================

MAX_SKILL_ZIP_SIZE = 10 * 1024 * 1024  # 10MB


@router.get("/export/{skill_name}")
async def export_skill(skill_name: str):
    """导出指定技能为 zip 文件"""
    from app.core.skill_curator import SkillCurator
    curator = SkillCurator()
    result = curator.load_skill(skill_name)
    if not result.get("success"):
        return {"code": 1, "message": f"技能 '{skill_name}' 不存在"}

    content = result.get("content", "")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SKILL.md", content)
    buf.seek(0)

    from fastapi.responses import StreamingResponse
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={skill_name}.zip"}
    )


class ImportResult(BaseModel):
    success: bool
    skill_name: str = ""
    message: str = ""


# ===== 5 重安全校验常量 =====

# 第 3 重：脚本合规审查 — 禁止的危险模式
_DANGEROUS_PATTERNS = [
    # HTML/JS 注入
    (re.compile(r'<script\b', re.IGNORECASE), "包含 <script> 标签"),
    (re.compile(r'javascript:', re.IGNORECASE), "包含 javascript: 协议"),
    (re.compile(r'on\w+\s*=\s*["\']', re.IGNORECASE), "包含内联事件处理器（onXXX=）"),
    # Python 代码执行
    (re.compile(r'\beval\s*\('), "包含 eval() 调用"),
    (re.compile(r'\bexec\s*\('), "包含 exec() 调用"),
    (re.compile(r'\b__import__\s*\('), "包含 __import__() 调用"),
    (re.compile(r'\bcompile\s*\(\s*["\']'), "包含 compile() 动态编译"),
    # 系统命令执行
    (re.compile(r'\bos\.system\s*\('), "包含 os.system() 调用"),
    (re.compile(r'\bsubprocess\.'), "包含 subprocess 模块引用"),
    (re.compile(r'\bos\.popen\s*\('), "包含 os.popen() 调用"),
    # 文件系统操作
    (re.compile(r'\bopen\s*\(\s*["\']\s*/'), "包含绝对路径文件操作"),
    (re.compile(r'\bshutil\.'), "包含 shutil 模块引用"),
    (re.compile(r'\bpathlib\s*\.'), "包含 pathlib 模块引用"),
    # 网络请求
    (re.compile(r'\brequests\.(get|post|put|delete|patch)\s*\('), "包含网络请求调用"),
    (re.compile(r'\burllib'), "包含 urllib 模块引用"),
    (re.compile(r'\bsocket\s*\('), "包含 socket 调用"),
    # Base64 编码内容（可能隐藏恶意代码）
    (re.compile(r'[A-Za-z0-9+/]{100,}={0,2}'), "包含可疑的 Base64 编码内容"),
    # 环境变量窃取
    (re.compile(r'\bos\.environ'), "包含环境变量访问"),
    (re.compile(r'\bgetenv\s*\('), "包含 getenv() 调用"),
]


def _validate_script_compliance(content: str) -> tuple[bool, str]:
    """
    第 3 重校验：脚本合规审查。

    扫描 SKILL.md 内容，检测是否包含危险的脚本模式：
    - HTML/JS 注入（<script>, javascript:, onXXX=）
    - Python 代码执行（eval, exec, __import__, compile）
    - 系统命令执行（os.system, subprocess, os.popen）
    - 文件系统操作（绝对路径 open, shutil, pathlib）
    - 网络请求（requests, urllib, socket）
    - Base64 可疑编码
    - 环境变量窃取

    Returns:
        (is_safe, reason): 安全校验通过返回 (True, "")，否则返回 (False, 具体原因)
    """
    for pattern, description in _DANGEROUS_PATTERNS:
        match = pattern.search(content)
        if match:
            # 提取上下文供调试
            start = max(0, match.start() - 20)
            end = min(len(content), match.end() + 20)
            context = content[start:end].replace('\n', '\\n')
            return False, f"{description}，匹配位置: ...{context}..."
    return True, ""


@router.post("/import")
async def import_skill(file: UploadFile = File(...), force: bool = Query(False)):
    """
    从 zip 文件导入技能 — 5 重安全校验。

    校验流程（对标 OpenWrite 安全规范）:
      1. 文件大小限制 10MB
      2. 路径穿透检测（Path Traversal）：禁止 .. / 绝对路径
      3. 符号链接检测（Symbolic Link）：禁止 zip 内 symlink
      4. 脚本合规审查：扫描 SKILL.md 内容，禁止危险代码模式
      5. 重复覆盖校验：检测同名技能，需 force=true 确认覆盖

    Args:
        file: zip 文件
        force: 是否强制覆盖同名技能（默认 False，存在同名时返回警告）
    """
    # ===== 第 1 重：文件大小限制 =====
    raw = await file.read()
    if len(raw) > MAX_SKILL_ZIP_SIZE:
        return {"code": 1, "message": f"[校验1-文件大小] 技能压缩包过大（{len(raw) / 1024 / 1024:.1f}MB），上限 10MB"}

    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return {"code": 1, "message": "无效的 zip 文件"}

    # ===== 第 2 & 3 重：路径穿透 + 符号链接检测 =====
    paths_seen = set()
    has_skill_md = False
    for info in archive.infolist():
        name = info.filename
        # 第 2 重：路径穿透检测
        if ".." in name or name.startswith("/"):
            return {"code": 1, "message": f"[校验2-路径穿透] 压缩包包含非法路径: {name}"}
        # 第 3 重：符号链接检测
        if info.external_attr & 0xA0000000 == 0xA0000000:
            return {"code": 1, "message": f"[校验3-符号链接] 压缩包不能包含符号链接: {name}"}
        # 重复路径检测（辅助校验）
        if name in paths_seen:
            return {"code": 1, "message": f"压缩包包含重复路径: {name}"}
        paths_seen.add(name)
        if name == "SKILL.md" or name.endswith("/SKILL.md"):
            has_skill_md = True

    if not has_skill_md:
        return {"code": 1, "message": "压缩包中未找到有效的技能（需包含 SKILL.md）"}

    # 读取 SKILL.md 内容
    try:
        skill_md_name = "SKILL.md"
        if skill_md_name not in archive.namelist():
            for n in archive.namelist():
                if n.endswith("/SKILL.md"):
                    skill_md_name = n
                    break
        skill_content = archive.read(skill_md_name).decode("utf-8")
    except Exception as e:
        return {"code": 1, "message": f"读取 SKILL.md 失败: {e}"}

    # ===== 第 4 重：脚本合规审查 =====
    is_safe, unsafe_reason = _validate_script_compliance(skill_content)
    if not is_safe:
        return {"code": 1, "message": f"[校验4-脚本合规] SKILL.md 内容未通过安全审查: {unsafe_reason}"}

    # 从内容中提取技能名称（第一行 # 标题 或 frontmatter name 字段）
    name_match = re.search(r'^#\s*(.+)$', skill_content, re.MULTILINE)
    fm_name_match = re.search(r'^name:\s*(.+)$', skill_content, re.MULTILINE)
    skill_name = (fm_name_match.group(1).strip() if fm_name_match
                  else (name_match.group(1).strip() if name_match else "imported_skill"))

    # ===== 第 5 重：重复覆盖校验与内置技能保护 =====
    from app.core.skill_curator import SkillCurator, Skill, is_builtin_skill
    curator = SkillCurator()

    # 1. 严格保护内置技能：内置技能绝不允许通过外部 ZIP 导入静默覆盖
    if is_builtin_skill(skill_name, curator._skills_dir):
        return {
            "code": 3,
            "message": f"[内置技能保护] '{skill_name}' 是系统内置技能，不可通过压缩包导入覆盖。如需定制，请在技能中心编辑定制版。",
            "data": {"skill_name": skill_name, "is_builtin": True}
        }

    existing = curator.load_skill(skill_name)
    if existing.get("success") and not force:
        return {
            "code": 2,
            "message": f"[校验5-重复覆盖] 技能 '{skill_name}' 已存在。如需覆盖，请添加 force=true 参数重新导入。",
            "data": {"skill_name": skill_name, "existing": True}
        }

    # force=true 或新技能：执行写入（直接调用原子保存，禁止先删后存以防保存失败丢数据）
    skill = Skill(
        name=skill_name,
        description="导入的技能",
        when_to_use="",
        prompt=skill_content,
        source="zip 导入",
    )
    result = curator.save_skill(skill)

    if result.get("success"):
        # 即时入 Prompt Registry 版本库（旁路失败不影响导入）
        from app.services.prompt_versioning import sync_after_skill_write
        await sync_after_skill_write("skill_import", skill_name)
        catalog = await _activate_and_sync_catalog(curator._sanitize_name(skill_name))
        return {"code": 0, "message": f"技能 '{skill_name}' 已成功导入（5 重安全校验全部通过）",
                "data": {"skill_name": skill_name, **catalog}}
    else:
        return {"code": 1, "message": f"导入失败: {result.get('error', '未知错误')}"}


class InstallGitHubSkillRequest(BaseModel):
    """从 GitHub 仓库安装开源技能请求"""
    repo_url: str = Field(description="GitHub 仓库地址或 owner/repo")
    skill_id: str = Field(default="", description="可选：自定义技能标识")
    force: bool = Field(default=False, description="是否覆盖已存在的同名自定义技能")


@router.post("/install-from-github")
async def install_skill_from_github_endpoint(request: InstallGitHubSkillRequest):
    """从 GitHub 公开仓库拉取 SKILL.md 及 references 参考文档并安装到自定义技能目录"""
    from app.services.github_skill_installer import install_skill_from_github
    res = await install_skill_from_github(
        repo_url=request.repo_url,
        skill_id=request.skill_id,
        force=request.force,
    )
    if res.get("success"):
        sid = str(res.get("skill_id") or request.skill_id or "").strip()
        if sid:
            res = {**res, **await _activate_and_sync_catalog(sid)}
    return {
        "code": 0 if res.get("success") else 1,
        "success": bool(res.get("success")),
        "message": res.get("message", ""),
        "data": res,
    }


# ============================================================
# 创建/更新技能
# ============================================================

class SaveSkillRequest(BaseModel):
    """创建或更新技能请求"""
    name: str = Field(description="技能名称")
    description: str = Field(default="", description="技能描述")
    when_to_use: str = Field(default="", description="使用场景")
    prompt: str = Field(description="Prompt 内容")
    source: str = Field(default="手动创建", description="技能来源")


async def _activate_and_sync_catalog(skill_id: str) -> dict:
    """自定义技能保存/导入后：加入启用名单（已配置时）并同步对话技能目录。

    未配置启用态 = 全启用，只需同步。失败不反噬保存，但如实回报状态。
    """
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT, "
                "category TEXT DEFAULT 'skills', "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
            )
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ) as cursor:
                row = await cursor.fetchone()
            active_ids = None
            if row and row[0] is not None:
                active_ids = [str(x) for x in json.loads(row[0])]
                if skill_id not in active_ids:
                    active_ids.append(skill_id)
                    await db.execute(
                        "UPDATE settings SET value = ? WHERE key = 'active_skill_ids'",
                        (json.dumps(active_ids, ensure_ascii=False),),
                    )
                    await db.commit()
        finally:
            await db.close()
        from app.core import dsh_skill_catalog
        dsh_skill_catalog.invalidate_sync_cache()
        ok, why = await asyncio.to_thread(dsh_skill_catalog.sync, active_ids)
        return {"dsh_catalog_ok": ok, "dsh_catalog": why}
    except Exception as e:
        logger.warning(f"[SkillApi] 自定义技能 {skill_id} 同步对话目录失败: {e}")
        return {"dsh_catalog_ok": False, "dsh_catalog": str(e)}


async def _sync_catalog_after_change() -> dict:
    """删除/停用后同步对话目录（按当前启用态）。"""
    try:
        from app.core import dsh_skill_catalog
        dsh_skill_catalog.invalidate_sync_cache()
        ok, why = await asyncio.to_thread(dsh_skill_catalog.sync_from_settings, force=True)
        return {"dsh_catalog_ok": ok, "dsh_catalog": why}
    except Exception as e:
        logger.warning(f"[SkillApi] 同步对话目录失败: {e}")
        return {"dsh_catalog_ok": False, "dsh_catalog": str(e)}

@router.post("/save")
async def save_skill(request: SaveSkillRequest):
    """创建或更新技能（通过 skill_curator 保存为 SKILL.md 标准格式）"""
    from app.core.skill_curator import SkillCurator, Skill, is_builtin_skill
    curator = SkillCurator()
    if is_builtin_skill(request.name, curator._skills_dir):
        return {
            "code": 1,
            "message": f"内置技能 '{request.name}' 受系统保护，请在技能详情中通过正文编辑保存定制覆盖版",
        }
    skill = Skill(
        name=request.name,
        description=request.description,
        when_to_use=request.when_to_use,
        prompt=request.prompt,
        source=request.source,
    )
    result = curator.save_skill(skill)
    if result.get("success"):
        # 即时入 Prompt Registry 版本库（旁路失败不影响保存）
        from app.services.prompt_versioning import sync_after_skill_write
        await sync_after_skill_write("skill_api", request.name)
        result = {**result, **await _activate_and_sync_catalog(curator._sanitize_name(request.name))}
        return {"code": 0, "message": f"技能 '{request.name}' 已保存", "data": result}
    return {"code": 1, "message": f"保存失败: {result.get('error', '未知错误')}"}


# ============================================================
# 删除技能
# ============================================================

async def _drop_from_active_list(*skill_ids: str) -> None:
    """把技能从「已启用」名单里摘掉（删除 / 停用共用）。失败只告警，不挡主流程。"""
    wanted = {str(x) for x in skill_ids if x}
    if not wanted:
        return
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "key TEXT PRIMARY KEY, value TEXT, "
                "category TEXT DEFAULT 'skills', "
                "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
                ")"
            )
            async with db.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ) as cursor:
                row = await cursor.fetchone()
            if row and row[0]:
                ids = [x for x in json.loads(row[0]) if x not in wanted]
                await db.execute(
                    "UPDATE settings SET value = ? WHERE key = 'active_skill_ids'",
                    (json.dumps(ids, ensure_ascii=False),)
                )
                await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.debug(f"[SkillApi] 从 active_skill_ids 摘掉技能失败: {e}")


@router.delete("/{skill_name}")
async def delete_skill(skill_name: str):
    """删除技能——**只对「我的」技能**。

    T-337 用户口径：「内置技能不能彻底删除，其他技能可以」。
    这条守卫是后端硬拦：即使绕过界面直接 DELETE，也删不掉内置技能原文件，
    只给出「可以停用」的出路。想临时关掉一个内置技能请用 /disable（可恢复）。
    """
    if _is_builtin_skill(skill_name):
        logger.warning(f"[SkillApi] 拒绝删除内置技能 {skill_name}（内置只能停用）")
        raise HTTPException(
            status_code=400,
            detail=f"「{skill_name}」是内置技能，不能删除；可以停用，随时能恢复",
        )
    from app.core.skill_curator import SkillCurator
    curator = SkillCurator()
    result = curator.delete_skill(skill_name)
    if result.get("success"):
        await _drop_from_active_list(skill_name)
        # 用户技能若自己改出过覆盖层（历史数据），一并清掉，避免删了还“留一版”
        try:
            from app.core.skill_curator import clear_override
            clear_override(skill_name, _skills_root())
        except Exception as e:
            logger.debug(f"[SkillApi] 清理已删除技能的覆盖层失败: {e}")
        catalog = await _sync_catalog_after_change()
        return {"code": 0, "message": f"技能 '{skill_name}' 已删除", "data": catalog}
    return {"code": 1, "message": result.get("error", "删除失败")}


# ============================================================
# 内置技能停用 / 恢复（T-337：删不掉，但可以停用）
# ============================================================

class SkillActionRequest(BaseModel):
    """停用 / 恢复请求：谁、为什么（都进停用台账）。"""
    actor: str = Field(default="settings_user", description="操作者")
    reason: str = Field(default="", description="停用原因")


@router.post("/builtin/{skill_id}/disable")
async def disable_builtin_skill(skill_id: str, request: Optional[SkillActionRequest] = None):
    """停用一个内置技能：搬进 skills/.archived/，不进列表、不进 get_prompt 的选集。"""
    # P1-1：系统底层规则（tier == system）只读保护，禁止停用
    if _classify_skill_tier(skill_id, is_builtin=True) == "system":
        return {"code": 403, "message": "该项属于系统底层规则，为保障软件稳定运行不支持停用。"}
    from app.core.skill_curator import archive_skill
    actor = (request.actor if request else "") or "settings_user"
    reason = (request.reason if request else "") or ""
    result = archive_skill(skill_id, actor=actor, reason=reason, skills_dir=_skills_root())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error") or "停用失败")
    await _drop_from_active_list(skill_id)
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    _clear_reader_prompt_cache()
    logger.info(f"[SkillApi] 内置技能 {skill_id} 已停用（actor={actor}）")
    return {"code": 0, "message": f"技能 '{skill_id}' 已停用，随时可以恢复", "data": result}


@router.post("/builtin/{skill_id}/enable")
async def enable_builtin_skill(skill_id: str, request: Optional[SkillActionRequest] = None):
    """恢复一个停用的内置技能（搬回原位，覆盖层一并搬回）。"""
    from app.core.skill_curator import unarchive_skill
    actor = (request.actor if request else "") or "settings_user"
    result = unarchive_skill(skill_id, actor=actor, skills_dir=_skills_root())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error") or "恢复失败")
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    _clear_reader_prompt_cache()
    logger.info(f"[SkillApi] 内置技能 {skill_id} 已恢复（actor={actor}）")
    return {"code": 0, "message": f"技能 '{skill_id}' 已恢复", "data": result}


@router.get("/archived")
async def list_archived_skills():
    """停用中的内置技能（「已停用」区），带正文与台账，供恢复。"""
    rows = _archived_skill_rows()
    return {"code": 0, "data": {"items": rows, "total": len(rows)}}


# ============================================================
# 技能数据目录管理（2026-10-23 用户口径：必须落在软件根目录 skills/）
# ============================================================

@router.get("/storage")
async def skill_storage_info():
    """返回技能存储目录、布局与体积统计（只读；目录不可自定义到根目录之外）。"""
    import os
    root = _skills_root()
    stats = _dir_stats(root)
    return {"code": 0, "data": {
        "root": str(root),
        "exists": root.exists(),
        "writable": os.access(str(root), os.W_OK) if root.exists() else False,
        "env_override": bool(os.getenv("LIZUI_SKILLS_DIR")),
        "stats": stats,
        "layout": [
            {"pattern": "<id>/SKILL.md", "desc": "内置/提示词技能包（frontmatter + 正文）", "count": stats["builtin"]},
            {"pattern": "<id>/SKILL.md · <name>.md", "desc": "自定义技能（frontmatter type: custom；历史平铺 .md 待迁移）", "count": stats["custom"]},
            {"pattern": "_learned/<id>.md", "desc": "自动学习技能（GEPA）", "count": stats["learned"]},
        ],
        "legacy_flat": _legacy_flat_names(root),
    }}


@router.post("/storage/open")
async def open_skill_storage():
    """在系统文件管理器中打开技能目录。"""
    import os
    import subprocess
    import sys
    root = _skills_root()
    root.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(root))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(root)])
        else:
            subprocess.Popen(["xdg-open", str(root)])
        return {"code": 0, "data": {"root": str(root)}}
    except Exception as e:
        logger.warning(f"[SkillApi] 打开技能目录失败: {e}")
        return {"code": 1, "message": f"打开目录失败: {e}"}


@router.post("/storage/rescan")
async def rescan_skill_storage():
    """清空提示词缓存并重新统计（手工改过 SKILL.md 后用）。"""
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    root = _skills_root()
    return {"code": 0, "data": {"root": str(root), "stats": _dir_stats(root)}}


# ============================================================
# 技能正文：详情 / 修改（内置存覆盖层，我的改自己的文件）/ 修改记录 / 恢复默认
# ============================================================

class BuiltinSkillSaveRequest(BaseModel):
    content: str = Field(description="新的技能正文（不含 frontmatter）")
    actor: str = Field(default="settings_user", description="操作者")


def _builtin_path(skill_id: str) -> Optional[Path]:
    """技能包路径 skills/<id>/SKILL.md；不存在返回 None（内置与我的同一套布局）。"""
    return _skill_dir_path(skill_id)


def _gepa_skill_path(skill_id: str) -> Optional[Path]:
    """GEPA 自动学习技能 skills/_learned/<id>.md（只读，不参与覆盖/停用）。"""
    safe = _safe_skill_id(skill_id)
    if not safe:
        return None
    candidate = _skills_root() / "_learned" / f"{safe}.md"
    return candidate if candidate.exists() else None


@router.get("/builtin/{skill_id}")
@router.get("/{skill_id}/content")
async def get_skill_detail(skill_id: str):
    """技能详情：正文取**当前生效**那一份（内置=覆盖层优先，原文件一个字节不动）。

    两条路由指向同一个实现：老路径 /builtin/{id} 留给已有调用方，
    新路径 /{id}/content 是「任何技能都能看正文」的正式入口。
    """
    from app.core.skill_curator import read_override
    safe = _safe_skill_id(skill_id)
    if not safe:
        return {"code": 1, "message": "技能不存在"}
    path = _builtin_path(safe)
    override = read_override(safe, _skills_root())
    if path is None and not override:
        gepa_path = _gepa_skill_path(safe)
        if gepa_path is not None:
            text = gepa_path.read_text(encoding="utf-8")
            return {"code": 0, "data": {
                "id": safe,
                "kind": "learned",
                "meta": _parse_skill_frontmatter(text),
                "content": _split_skill_body(text),
                "path": str(gepa_path),
                "editable": False,
                "edits": 0,
                "has_default": False,
                "modified": False,
                "override": {},
                "original_path": str(gepa_path),
                "original_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "archived": False,
            }}
        return {"code": 1, "message": "技能不存在"}

    from app.core.prompt_registry import _read_skill_body

    text = path.read_text(encoding="utf-8") if path is not None else ""
    meta = _parse_skill_frontmatter(text) if text else {}
    # 别名桩（alias_of）的「原版正文」取目标技能正文，详情面板不会看到桩引用说明。
    original_body = _read_skill_body(path) if path is not None else ""
    is_builtin = _is_builtin_skill(safe)
    tier = _classify_skill_tier(safe, is_builtin=is_builtin)
    contract_fields = _extract_json_contract_fields(original_body)
    override_meta = (override or {}).get("meta") or {}
    content = (override or {}).get("body") or original_body
    db = await _skill_db()
    try:
        async with db.execute(
            "SELECT COUNT(*) FROM skill_edit_log WHERE skill_id = ?", (safe,)
        ) as cur:
            edits = (await cur.fetchone())[0]
        async with db.execute(
            "SELECT 1 FROM skill_defaults WHERE skill_id = ?", (safe,)
        ) as cur:
            has_default = (await cur.fetchone()) is not None
    finally:
        await db.close()
    return {"code": 0, "data": {
        "id": safe,
        "kind": "builtin" if is_builtin else "mine",
        "tier": tier,
        "category": _classify_skill_category(safe, tier),
        "contract_fields": contract_fields,
        "meta": meta,
        "alias_of": str(meta.get("alias_of") or ""),
        "content": content,
        "original_content": original_body,
        "path": str(path) if path is not None else "",
        "editable": tier != "system",
        "edits": edits,
        "has_default": has_default,
        "modified": bool(override),
        "override": override_meta,
        "original_path": str(path) if path is not None else "",
        "original_sha256": hashlib.sha256(original_body.encode("utf-8")).hexdigest() if text else "",
        "archived": False,
        "can_delete": not is_builtin,
        "can_disable": is_builtin and tier != "system",
        "can_restore": is_builtin and bool(override),
    }}


@router.get("/builtin/{skill_id}/history")
async def get_builtin_skill_history(skill_id: str, limit: int = 30):
    db = await _skill_db()
    try:
        async with db.execute(
            """SELECT id, action, actor, created_at, diff_text,
                      length(before_content) AS before_len,
                      length(after_content) AS after_len
               FROM skill_edit_log WHERE skill_id = ? ORDER BY id DESC LIMIT ?""",
            (skill_id, max(1, min(limit, 200))),
        ) as cur:
            rows = await cur.fetchall()
    finally:
        await db.close()
    return {"code": 0, "data": {"items": [
        {"id": r[0], "action": r[1], "actor": r[2], "created_at": r[3],
         "diff": r[4] or "", "before_len": r[5], "after_len": r[6]}
        for r in rows
    ]}}


@router.put("/builtin/{skill_id}")
@router.put("/{skill_id}/content")
async def save_skill_body(skill_id: str, request: BuiltinSkillSaveRequest):
    """改技能正文——内置写覆盖层（原文件一个字节不动），「我的」改自己的 SKILL.md。

    T-337 用户口径：「所有技能都能改正文」。内置技能改出来的成品存在
    skills/.overrides/<id>.md（= 我的覆盖版），出厂文件逐字节保留，
    升级/回滚都不会丢用户的改动；「恢复默认」= 删掉这一层。
    留痕三处：修改记录（skill_edit_log）、版本层（skill_versioning）、
    覆盖层 frontmatter（谁改的 / 何时 / 改之前原版正文的 sha256）。
    """
    from app.core.skill_curator import is_builtin_skill, read_override, write_override
    safe = _safe_skill_id(skill_id)
    path = _builtin_path(safe)
    override = read_override(safe, _skills_root())
    if path is None and not override:
        return {"code": 1, "message": "技能不存在"}
    new_body = (request.content or "").strip()
    if not new_body:
        return {"code": 1, "message": "正文不能为空"}
    old_body = _effective_skill_body(safe)
    if old_body == new_body:
        return {"code": 0, "message": "内容未变化", "data": {"changed": False}}

    import difflib
    from datetime import datetime
    now = datetime.now().isoformat()
    diff = "\n".join(difflib.unified_diff(
        old_body.splitlines(), new_body.splitlines(),
        fromfile=f"{safe}:before", tofile=f"{safe}:after", lineterm="",
    ))[:8000]

    builtin = is_builtin_skill(safe, _skills_root())
    # P0-2 选项 A：底层系统规则（tier == system）只读保护，禁止通过界面误改
    if _classify_skill_tier(safe, is_builtin=builtin) == "system":
        return {"code": 403, "message": "该项属于系统底层规则，为保障软件稳定运行已设为只读保护，不支持修改。"}
    # P0-3/P1-2：JSON 结构化契约字段保护 + 模板占位符集合保护
    if path is not None:
        orig_text = path.read_text(encoding="utf-8")
        orig_body = _split_skill_body(orig_text)
        contract_err = _check_body_contracts(orig_body, new_body)
        if contract_err is not None:
            return contract_err

    override_meta: dict = {}
    if builtin:
        if path is None:
            return {"code": 1, "message": "技能包不见了，无法建立覆盖版"}
        override_meta = write_override(safe, new_body, actor=request.actor, skills_dir=_skills_root())
        action = "override_edit"
        message = "已保存为你的覆盖版（内置原版保留，随时可以恢复默认）"
    else:
        if path is None:
            return {"code": 1, "message": "技能不存在"}
        _write_skill_body(path, new_body)
        action = "edit"
        message = "已保存"

    db = await _skill_db()
    try:
        # 首次编辑前留存出厂默认（老数据的恢复依据；新机制靠覆盖层本身）
        async with db.execute("SELECT 1 FROM skill_defaults WHERE skill_id = ?", (safe,)) as cur:
            if (await cur.fetchone()) is None:
                await db.execute(
                    "INSERT INTO skill_defaults (skill_id, content, created_at) VALUES (?,?,?)",
                    (safe, old_body, now),
                )
        await db.execute(
            """INSERT INTO skill_edit_log
               (skill_id, action, before_content, after_content, diff_text, actor, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (safe, action, old_body, new_body, diff, request.actor, now),
        )
        await db.commit()
    finally:
        await db.close()

    from app.core import prompt_registry
    prompt_registry._cache.clear()
    _clear_reader_prompt_cache()
    version = await _record_version_change(
        safe, old_body, new_body, request.actor,
        "技能面板编辑正文（内置→覆盖版）" if builtin else "技能面板编辑正文",
    )
    return {"code": 0, "message": message, "data": {
        "changed": True,
        "diff": diff,
        "kind": "builtin" if builtin else "mine",
        "override": override_meta,
        "original_sha256": override_meta.get("original_sha256", ""),
        "version": (version or {}).get("version"),
    }}


# 历史名字：技能面板、Agent 工具（skill_curator.skill_update）与既有测试都在用，
# 行为已经扩到「任何技能」——名字保留，避免为改名动一批调用方。
save_builtin_skill = save_skill_body
get_builtin_skill = get_skill_detail


@router.post("/builtin/{skill_id}/restore")
@router.post("/{skill_id}/restore-default")
async def restore_builtin_skill(skill_id: str):
    """恢复默认：丢掉覆盖层，回到内置原版。

    原版从来没被改过（改的都在覆盖层里），所以这一步一定成功、一定回到出厂正文。
    T-337 之前是「原地改写内置文件 + skill_defaults 快照」，老数据没有覆盖层；
    为这批数据保留一条兼容路径：快照与当前正文不同时写回快照。
    """
    from app.core.skill_curator import clear_override, is_builtin_skill, read_override
    safe = _safe_skill_id(skill_id)
    path = _builtin_path(safe)
    override = read_override(safe, _skills_root())
    if path is None and not override:
        return {"code": 1, "message": "技能不存在"}
    if not is_builtin_skill(safe, _skills_root()):
        return {"code": 1, "message": "「我的」技能没有出厂默认可恢复（可以直接再改一版）"}

    from datetime import datetime
    now = datetime.now().isoformat()
    current_body = _effective_skill_body(safe)

    if override is not None:
        clear_override(safe, _skills_root())
        target_body = _split_skill_body(path.read_text(encoding="utf-8")) if path is not None else ""
        message = "已恢复默认（回到内置原版）"
    else:
        db = await _skill_db()
        try:
            async with db.execute(
                "SELECT content FROM skill_defaults WHERE skill_id = ?", (safe,)
            ) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        if not row or not (row[0] or "").strip() or (row[0] or "").strip() == current_body:
            return {"code": 1, "message": "该技能当前就是内置原版，无需恢复"}
        if path is None:
            return {"code": 1, "message": "技能包不见了，无法恢复"}
        target_body = (row[0] or "").strip()
        _write_skill_body(path, target_body)
        message = "已恢复默认"

    db = await _skill_db()
    try:
        await db.execute(
            """INSERT INTO skill_edit_log
               (skill_id, action, before_content, after_content, diff_text, actor, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (safe, "restore", current_body, target_body, "", "settings_user", now),
        )
        await db.commit()
    finally:
        await db.close()
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    _clear_reader_prompt_cache()
    version = await _record_version_change(
        safe, current_body, target_body, "settings_user", "恢复内置默认正文", "restore",
    )
    return {"code": 0, "message": message,
            "data": {"version": (version or {}).get("version"), "content": target_body}}


# ============================================================
# AI 扫榜/排行榜「提示词面板」（2026-10-23：三提示词统一由 skill 承载）
# ============================================================

PROMPT_PANEL_ITEMS = [
    {
        "key": "rankingScan",
        "skill_id": "ranking_scan_prompt",
        "title": "扫榜提示词",
        "desc": "定义 AI 如何分析榜单数据、预测风向、生成去同质化灵感包",
        "legacy_key": "rankingScanPrompt",
    },
    {
        "key": "rankingAnalysis",
        "skill_id": "ranking_analysis_prompt",
        "title": "排行榜分析提示词",
        "desc": "定义 AI 如何分析当前排行榜数据、分类格局、头部作品，给出创作建议",
        "legacy_key": "rankingAnalysisPrompt",
    },
    {
        # T-227：拆书收敛为一个技能（两个阶段），面板改的是技能的入口正文
        # （skills/deconstruct/SKILL.md，参与两段 system prompt 组装）。
        "key": "deconstruct",
        "skill_id": "deconstruct",
        "title": "拆书解构提示词",
        "desc": "定义 AI 如何判断商业结构（阶段一）与逐章拆解（阶段二）",
        "legacy_key": "deconstructPrompt",
    },
]


def _split_skill_body(text: str) -> str:
    return text.split("---", 2)[-1].strip() if text.startswith("---") else text.strip()


@router.get("/prompt-panel")
async def get_prompt_panel():
    """返回三个提示词的技能正文、默认快照、修改状态与可编辑性。"""
    full = await _full_permission_enabled()
    db = await _skill_db()
    items = []
    try:
        for spec in PROMPT_PANEL_ITEMS:
            path = _builtin_path(spec["skill_id"])
            # T-337：正文取「当前生效」那一份（覆盖层优先），恢复默认 = 回到 path 里的原版
            body = _effective_skill_body(spec["skill_id"])
            default_body = _split_skill_body(path.read_text(encoding="utf-8")) if path else ""
            async with db.execute(
                "SELECT COUNT(*) FROM skill_edit_log WHERE skill_id = ?", (spec["skill_id"],)
            ) as cur:
                edits = (await cur.fetchone())[0]
            meta = _parse_skill_frontmatter(path.read_text(encoding="utf-8")) if path else {}
            async with db.execute(
                "SELECT created_at FROM skill_edit_log WHERE skill_id = ? ORDER BY id DESC LIMIT 1",
                (spec["skill_id"],),
            ) as cur:
                last = await cur.fetchone()
            items.append({
                "key": spec["key"],
                "skill_id": spec["skill_id"],
                "title": spec["title"],
                "desc": spec["desc"],
                "content": body,
                "default_content": default_body,
                "modified": _has_override(spec["skill_id"]),
                "overridden": _has_override(spec["skill_id"]),
                "edits": edits,
                "path": str(path) if path else "",
                "exists": path is not None,
                "display_name": _zh_display_name(meta, spec["title"]),
                "source": meta.get("source", "builtin"),
                "agent_visible": bool(meta.get("agent_visible", True)),
                "size": len(body),
                "last_edit_at": last[0] if last else "",
            })
    finally:
        await db.close()
    return {"code": 0, "data": {
        "items": items,
        "full_permission": full,
        "skills_root": str(_skills_root()),
    }}


# ============================================================
# 默认快照 / 历史版本应用
#
# T-337 之后「恢复默认」的语义固定为「回到内置原版」（原版从不被改写），
# 所以「把当前正文设为默认」不再是用户操作：按钮已从面板撤掉。这个端点保留下来
# 只为两类调用方：老数据的快照恢复（skill_defaults）与版本层的兼容播种。
# ============================================================

async def _upsert_default(db, skill_id: str, content: str, now: str) -> None:
    await db.execute(
        """INSERT INTO skill_defaults (skill_id, content, created_at) VALUES (?,?,?)
           ON CONFLICT(skill_id) DO UPDATE SET content = excluded.content,
                                                created_at = excluded.created_at""",
        (skill_id, content, now),
    )


@router.post("/builtin/{skill_id}/set-default")
async def set_builtin_default(skill_id: str):
    """登记一份默认快照（**只写库，不动任何文件**）。

    T-337：用户侧的「设为默认」按钮已撤（恢复默认 = 回到内置原版）；
    这里保留为老数据恢复与版本层播种的兼容入口。
    """
    path = _builtin_path(skill_id)
    if path is None:
        return {"code": 1, "message": "技能不存在"}
    body = _effective_skill_body(skill_id)
    from datetime import datetime
    now = datetime.now().isoformat()
    db = await _skill_db()
    try:
        # 首次设为默认判定（在写入前查，避免把自己算进去）：用于前端一次性提醒
        async with db.execute(
            "SELECT COUNT(*) FROM skill_edit_log WHERE skill_id = ? AND action = 'set_default'",
            (skill_id,),
        ) as cur:
            prev_count = (await cur.fetchone())[0]
        await _upsert_default(db, skill_id, body, now)
        await db.execute(
            """INSERT INTO skill_edit_log
               (skill_id, action, before_content, after_content, diff_text, actor, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (skill_id, "set_default", body, body, "", "settings_user", now),
        )
        await db.commit()
    finally:
        await db.close()
    return {"code": 0, "message": "当前正文已设为默认",
            "data": {"first_time": prev_count == 0}}


@router.post("/builtin/{skill_id}/history/{edit_id}/set-default")
async def set_history_default(skill_id: str, edit_id: int):
    """把某条修改记录的版本应用为当前正文（内置走覆盖层，原文件不动）。"""
    from app.core.skill_curator import is_builtin_skill, read_override, write_override
    safe = _safe_skill_id(skill_id)
    path = _builtin_path(safe)
    if path is None and not read_override(safe, _skills_root()):
        return {"code": 1, "message": "技能不存在"}
    if _classify_skill_tier(safe, is_builtin=is_builtin_skill(safe, _skills_root())) == "system":
        return {"code": 403, "message": "该项属于系统底层规则，为保障软件稳定运行已设为只读保护，不支持修改。"}
    skill_id = safe
    db = await _skill_db()
    try:
        async with db.execute(
            "SELECT after_content FROM skill_edit_log WHERE skill_id = ? AND id = ?",
            (skill_id, edit_id),
        ) as cur:
            row = await cur.fetchone()
        if not row or not (row[0] or "").strip():
            return {"code": 1, "message": "修改记录不存在或无可用版本"}
        target_body = row[0].strip()
        if path is not None:
            contract_err = _check_body_contracts(_split_skill_body(path.read_text(encoding="utf-8")), target_body)
            if contract_err is not None:
                return contract_err
        current_body = _effective_skill_body(skill_id)
        from datetime import datetime
        now = datetime.now().isoformat()
        if current_body != target_body:
            if is_builtin_skill(skill_id, _skills_root()):
                write_override(skill_id, target_body, actor="settings_user", skills_dir=_skills_root())
            else:
                _write_skill_body(path, target_body)
        await _upsert_default(db, skill_id, target_body, now)
        await db.execute(
            """INSERT INTO skill_edit_log
               (skill_id, action, before_content, after_content, diff_text, actor, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (skill_id, "set_default", current_body, target_body, "", "settings_user", now),
        )
        await db.commit()
    finally:
        await db.close()
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    _clear_reader_prompt_cache()
    version = await _record_version_change(
        skill_id, current_body, target_body, "settings_user",
        f"应用历史记录 #{edit_id}", "restore",
    )
    return {"code": 0, "message": "已应用该版本",
            "data": {"version": (version or {}).get("version")}}


# ============================================================
# 技能版本层（2026-10-25：effective_version / 版本历史 / 逐行 diff / 回滚 / 变更审计）
# ============================================================

class SkillRollbackRequest(BaseModel):
    """回滚请求：谁、为什么（都进审计表）。"""
    actor: str = Field(default="settings_panel", description="操作者")
    reason: str = Field(default="回滚到历史版本", description="变更原因")


def _current_skill_body(skill_id: str) -> str:
    """当前生效正文（覆盖层优先；= 版本层的生效版本）；技能不存在时返回空串。"""
    return _effective_skill_body(skill_id)


@router.get("/{skill_id}/versions")
async def list_skill_versions(skill_id: str):
    """技能版本历史（新→旧）+ 当前生效版本；老技能首次访问惰性播种 v1。"""
    try:
        from app.services import skill_versioning
        data = await skill_versioning.list_versions(
            skill_id,
            current_body=_current_skill_body(skill_id),
            legacy_original=await _default_snapshot(skill_id),
        )
    except Exception as e:
        logger.error(f"[SkillApi] 读取技能 {skill_id} 版本历史失败: {e}")
        return {"code": 1, "message": f"读取版本历史失败: {e}"}
    return {"code": 0, "data": data}


@router.get("/{skill_id}/versions/{version}/diff")
async def diff_skill_versions(skill_id: str, version: str, base: Optional[str] = None):
    """两版逐行 diff（统一格式 + 逐行分类）。base 缺省 = 目标版本的前一版；非法版本号 → 400。"""
    from app.services import skill_versioning
    try:
        data = await skill_versioning.diff_versions(skill_id, version, base)
    except skill_versioning.SkillVersionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[SkillApi] 技能 {skill_id} v{version} diff 计算失败: {e}")
        return {"code": 1, "message": f"计算 diff 失败: {e}"}
    return {"code": 0, "data": data}


@router.post("/{skill_id}/versions/{version}/rollback")
async def rollback_skill_version(skill_id: str, version: str, request: SkillRollbackRequest):
    """回滚到指定版本：目标内容写回生效位（追加新版本，历史一版不删）。"""
    from app.core.skill_curator import is_builtin_skill, write_override
    from app.services import skill_versioning
    path = _builtin_path(skill_id)
    if path is None:
        return {"code": 1, "message": "技能不存在"}
    if _classify_skill_tier(skill_id, is_builtin=is_builtin_skill(skill_id, _skills_root())) == "system":
        return {"code": 403, "message": "该项属于系统底层规则，为保障软件稳定运行已设为只读保护，不支持回滚修改。"}
    current_body = _current_skill_body(skill_id)
    try:
        result = await skill_versioning.rollback(
            skill_id, version,
            actor=request.actor,
            reason=request.reason,
            current_body=current_body,
            legacy_original=await _default_snapshot(skill_id),
        )
    except skill_versioning.SkillVersionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[SkillApi] 技能 {skill_id} 回滚到 v{version} 失败: {e}")
        return {"code": 1, "message": f"回滚失败: {e}"}

    from_version = result["from_version"]
    to_version = result["version"]
    target_version = result["target_version"]
    effective_version = result["effective_version"]
    if result.get("changed"):
        target_body = result["content"]
        if target_body != current_body:
            # T-337：内置技能的正文改动一律落覆盖层，出厂文件保持逐字节不变
            if is_builtin_skill(skill_id, _skills_root()):
                write_override(skill_id, target_body, actor=request.actor, skills_dir=_skills_root())
            else:
                _write_skill_body(path, target_body)
        # 既有「修改记录」同步留痕：与版本历史互为镜像，互不替代
        try:
            import difflib
            from datetime import datetime
            diff = "\n".join(difflib.unified_diff(
                current_body.splitlines(), target_body.splitlines(),
                fromfile=f"{skill_id}:v{from_version}",
                tofile=f"{skill_id}:v{to_version}",
                lineterm="",
            ))[:8000]
            db = await _skill_db()
            try:
                await db.execute(
                    """INSERT INTO skill_edit_log
                       (skill_id, action, before_content, after_content, diff_text, actor, created_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (skill_id, "rollback", current_body, target_body, diff,
                     request.actor, datetime.now().isoformat()),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[SkillApi] 技能 {skill_id} 回滚的修改记录写入失败: {e}")
        from app.core import prompt_registry
        prompt_registry._cache.clear()
        _clear_reader_prompt_cache()

    rollback_msg = (
        f"已回滚到 v{target_version}（生效 v{effective_version}）"
        if result.get("changed") else "当前已是该版本内容，无需回滚"
    )
    return {"code": 0, "message": rollback_msg, "data": {
        "changed": result["changed"],
        "target_version": target_version,
        "from_version": from_version,
        "effective_version": effective_version,
        "version": to_version,
        "content_len": len(result["content"]),
    }}


@router.get("/{skill_id}/versions/audit")
async def list_skill_version_audit(skill_id: str, limit: int = 50):
    """变更审计：谁在何时把 effective 从 A 改到 B、原因是什么。"""
    try:
        from app.services import skill_versioning
        data = await skill_versioning.list_audit(skill_id, limit=limit)
    except Exception as e:
        logger.error(f"[SkillApi] 读取技能 {skill_id} 变更审计失败: {e}")
        return {"code": 1, "message": f"读取变更审计失败: {e}"}
    return {"code": 0, "data": data}


# ============================================================
# 技能使用地图（2026-10-23：所有能调用技能的功能都提供技能设置入口）
# 功能 → 该功能实际消费的技能。前端据此渲染「被使用于」与功能页内的设置入口。
# 新功能接入技能时在此登记一行即可。
# ============================================================

SKILL_USAGE_MAP = [
    {
        "key": "ranking",
        "page": "AI 排行榜（扫榜 · 趋势）",
        "path": "/ranking",
        "skills": ["ranking_scan_prompt"],
    },
    {
        "key": "market",
        "page": "市场雷达（扫榜风向标 · 拆书解构 · 封面生图）",
        "path": "/market",
        "skills": [
            "ranking_scan_prompt",
            "deconstruct",
            "cover_prompt_designer",
        ],
        "skill_stages": {
            "deconstruct": [
                {"id": "stage1", "file": "stage1.md", "name": "判断商业结构",
                 "when": "只有书名/分类/简介时", "input": "简介（几百字）"},
                {"id": "stage2", "file": "stage2.md", "name": "拆到章节",
                 "when": "拿到正文样本时", "input": "正文样本（几万字）"},
            ],
        },
    },
    {
        "key": "melt",
        "page": "熔书库（拆书熔卡 · 熔合）",
        "path": "/melt",
        "skills": ["melt_split_book", "melt_fuse_cards"],
    },
    {
        "key": "incubate",
        "page": "孵化工作台（书名 · 简介 · 大纲 · 人物 · 金手指）",
        "path": "/incubate",
        "skills": [
            "incubate_stage_title",
            "incubate_stage_intro",
            "incubate_stage_outline",
            "incubate_stage_characters",
            "incubate_stage_gold_finger",
        ],
    },
    {
        "key": "review",
        "page": "章节全方位审稿",
        "path": "/chapters",
        "skills": ["review_chief_editor"],
    },
    {
        "key": "prose_polish",
        "page": "正文润色与去 AI 味",
        "path": "/chapters",
        "skills": ["humanizer_de_ai_audit", "ai_polish_editor"],
    },
    {
        "key": "cover",
        "page": "封面工作室（封面生图提示词）",
        "path": "/cover",
        "skills": ["cover_prompt_designer"],
    },
    {
        "key": "drama",
        "page": "漫剧工坊（竖屏漫剧改编）",
        "path": "/creative/drama",
        "skills": ["adapt"],
    },
]


@router.get("/usage")
async def skill_usage_map():
    """技能使用地图：功能 → 技能（附显示名）。前端用于「被使用于」与功能页设置入口。"""
    name_by_id = {}
    root = _skills_root()
    if root.exists():
        for d in root.iterdir():
            if d.name == "_learned" or not d.is_dir():
                continue
            f = d / "SKILL.md"
            if f.exists():
                meta = _parse_skill_frontmatter(f.read_text(encoding="utf-8"))
                name_by_id[meta.get("name") or d.name] = _zh_display_name(meta, d.name)
    usage = []
    for item in SKILL_USAGE_MAP:
        usage.append({
            **item,
            "skills": [
                {"id": sid, "display_name": name_by_id.get(sid, sid)}
                for sid in item["skills"]
            ],
        })
    return {"code": 0, "data": {"usage": usage}}
