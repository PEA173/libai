"""P0-2：DSH 技能目录治理。

事实（DSH 0.2.1-rc.3，勿凭印象改）：
- ``skill-filesystem`` 的 ``customSkillDirs`` 是**根目录列表**；根目录下每个子目录
  带 ``SKILL.md``（或单个 ``.md``）才算一个技能
  （packages/skill/skill-filesystem/src/index.ts:730-758）。
- 技能名必须满足 ``^[a-z0-9]+(?:-[a-z0-9]+)*$``
  （packages/skill/skill/src/index.ts:21-37）。产品技能大量用下划线（review_de_ai），
  内核会直接判 ``invalid skill name`` 并忽略。
- 产品技能在仓库 ``skills/<id>/SKILL.md``，共 150+ 个，其中大半是内部提示词模板
  （拆书阶段 / 封面生图 / 实体抽取 …），不能整块暴露给模型。

因此精选目录 ``skills/.dsh_catalog`` 里有两种条目：
  ① **junction**：技能名本来就合法（adapt / deconstruct）⇒ 直接指向源目录，
     相对资源（如 deconstruct 的 shared.md）仍可解析；
  ② **生成的单文件 .md**：技能名含下划线 ⇒ 从源 SKILL.md 生成一份只改 ``name:``
     的单文件（正文逐字节保留），文件名用连字符形式。每次同步都会比对内容，
     源文件改了下次启动就跟着变 —— 不是手抄副本。

自定义技能：不在内置清单（.builtin_manifest.json）里的用户技能目录自动入目录，
与内置精选同口径（启停、按需加载、触发词都在 frontmatter description/keywords）。
内部提示词模板都在内置清单里，不会因此被暴露。

启用态：读 settings 表的 ``active_skill_ids``（与技能页同一个真源）。
  · 未配置（None）⇒ 清单内全启用；
  · 已配置（含空列表）⇒ 只挂清单 ∩ 启用集合 —— 空列表就是「一个都不挂」。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Iterable, Optional

import yaml

from app.core.fs_links import ensure_dir_link, remove_dir_link, same_target

logger = logging.getLogger(__name__)

CATALOG_FILE_NAME = ".dsh_catalog.json"
CATALOG_DIR_NAME = ".dsh_catalog"
GENERATED_KEY = "lzh_source"

# 与 DSH 的 isSkillName 逐字一致（packages/skill/skill/src/index.ts:21）
DSH_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_GENERATED_MARKER = GENERATED_KEY + ":"


def repo_root() -> Path:
    """仓库根目录（兼容源码开发态与 PyInstaller 6 打包态 _internal 目录）。"""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal")
        candidates.append(exe_dir)
    candidates.append(here.parents[2])
    candidates.append(here.parents[3])
    for candidate in candidates:
        if (candidate / "skills").is_dir():
            return candidate
    return here.parents[3]


def skills_root() -> Path:
    return repo_root() / "skills"


def catalog_file() -> Path:
    return skills_root() / CATALOG_FILE_NAME


def catalog_dir() -> Path:
    return skills_root() / CATALOG_DIR_NAME


def load_catalog(path: str | Path | None = None) -> tuple[dict, str]:
    """读清单；缺失 / JSON 坏 / ids 不是数组 ⇒ ({}, 人话原因)。"""
    target = Path(path) if path else catalog_file()
    if not target.is_file():
        return {}, f"技能目录清单不存在：{target}"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {}, f"技能目录清单不可读（{type(exc).__name__}）：{target}"
    if not isinstance(data, dict) or not isinstance(data.get("ids"), list):
        return {}, f"技能目录清单格式不对（需要 ids 数组）：{target}"
    return data, ""


def read_active_ids(database_path: str | Path | None = None) -> Optional[list[str]]:
    """读 settings.active_skill_ids：未配置 / 读不到 ⇒ None（清单内全启用）。

    只读打开，不建表、不写库：这里不是技能页的写入路径，任何 DB 异常都不该把
    内核启动拖死；读不到就按「未配置」处理（全启用），并留一条 debug 日志。
    """
    try:
        if database_path:
            db_path = str(database_path)
        else:
            from app.core.paths import DATABASE_PATH

            db_path = str(DATABASE_PATH)
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'active_skill_ids'"
            ).fetchone()
        finally:
            conn.close()
        if not row or row[0] is None:
            return None
        value = json.loads(row[0])
        if not isinstance(value, list):
            return None
        return [str(item) for item in value if str(item).strip()]
    except Exception as exc:  # noqa: BLE001 - 读配置失败只降级，不阻断内核
        logger.debug("[SkillCatalog] 读取 active_skill_ids 失败，按全启用处理：%s", exc)
        return None


def dsh_slug(value: str) -> str:
    """技能名 → DSH 合法名（下划线/空格等一律转连字符）；转不出来返回空串。"""
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return slug if DSH_SKILL_NAME.match(slug) else ""


def _read_skill(skill_file: Path) -> tuple[str, dict]:
    """返回 (原文, frontmatter dict)。frontmatter 坏 ⇒ dict 为空（调用方按失败处理）。"""
    text = skill_file.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return text, {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text, {}
    try:
        data = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return text, {}
    return text, data if isinstance(data, dict) else {}


def _wrapper_text(text: str, *, slug: str, skill_id: str) -> Optional[str]:
    """生成单文件技能：只改 ``name:`` 行，正文与其它 frontmatter 字节保留。

    自定义技能容错：缺 frontmatter / 缺 name / 缺 description 时补齐最小
    frontmatter（正文逐字保留），否则内核会因元数据不全静默忽略该技能。
    """
    if not text.startswith("---") or len(text.split("---", 2)) < 3:
        head = (
            f"\nname: {slug}\n"
            f"description: 用户自定义技能 {skill_id}，按正文说明在匹配场景时使用\n"
            f"{GENERATED_KEY}: {skill_id}\n"
        )
        return f"---{head}---\n{text}"
    parts = text.split("---", 2)
    head, body = parts[1], parts[2]
    nl = "\r\n" if "\r\n" in head else "\n"
    if re.search(r"(?m)^name\s*:", head):
        head = re.sub(r"(?m)^name\s*:.*$", f"name: {slug}", head, count=1)
    else:
        head = head.rstrip("\r\n") + nl + f"name: {slug}" + nl
    if not re.search(r"(?m)^description\s*:\s*\S", head):
        head = head.rstrip("\r\n") + nl + f"description: 用户自定义技能 {skill_id}，按正文说明在匹配场景时使用" + nl
    if _GENERATED_MARKER not in head:
        head = head.rstrip("\r\n") + nl + f"{GENERATED_KEY}: {skill_id}" + nl
    return f"---{head}---{body}"


def _looks_generated(path: Path) -> bool:
    """是不是本模块生成的单文件技能（只认 frontmatter 里的标记，不认文件名）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    parts = text.split("---", 2)
    return len(parts) >= 3 and _GENERATED_MARKER in parts[1]


def _builtin_manifest_ids(skills: Path) -> Optional[set[str]]:
    """内置清单 id 集合；清单缺失/坏 ⇒ None（调用方改用 type: custom 判定）。"""
    path = skills / ".builtin_manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = data.get("ids") if isinstance(data, dict) else data
        return {str(x) for x in (ids or [])}
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def discover_custom_skill_ids(skills_dir: str | Path | None = None) -> list[str]:
    """用户自写/导入的技能 id：目录形态、有 SKILL.md、不在内置清单里。

    内置清单缺失时只认 frontmatter ``type: custom``，绝不把内部提示词
    模板整块暴露给模型。隐藏目录、_learned、停用台账不算。
    """
    skills = Path(skills_dir) if skills_dir else skills_root()
    if not skills.is_dir():
        return []
    builtin = _builtin_manifest_ids(skills)
    found: list[str] = []
    for child in sorted(skills.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name == "_learned":
            continue
        skill_file = child / "SKILL.md"
        if not skill_file.is_file():
            continue
        if builtin is not None:
            if child.name in builtin:
                continue
        else:
            try:
                _text, fm = _read_skill(skill_file)
            except (OSError, UnicodeDecodeError):
                continue
            if str(fm.get("type") or "").strip().lower() != "custom":
                continue
        found.append(child.name)
    return found


def sync(
    active_ids: Optional[Iterable[str]] = None,
    *,
    skills_dir: str | Path | None = None,
    target_dir: str | Path | None = None,
    catalog_path: str | Path | None = None,
) -> tuple[bool, str]:
    """把清单里的技能同步到精选目录（幂等）。

    active_ids=None ⇒ 清单内全启用；给了集合 ⇒ 只同步集合内的（空集合 = 全停用）。
    只删**链接与带生成标记的单文件**；同名真实目录/未知文件一律保留。
    """
    skills = Path(skills_dir) if skills_dir else skills_root()
    target = Path(target_dir) if target_dir else catalog_dir()
    data, why = load_catalog(catalog_path)
    if why:
        return False, why

    declared: list[str] = []
    for item in data.get("ids") or []:
        name = str(item or "").strip()
        if name:
            declared.append(name)

    valid: list[str] = []
    for name in declared:
        if (skills / name / "SKILL.md").is_file():
            valid.append(name)
        else:
            logger.warning("[SkillCatalog] 清单里的技能不存在或缺 SKILL.md：%s", name)

    custom_ids = [n for n in discover_custom_skill_ids(skills) if n not in valid]
    valid.extend(custom_ids)

    allowed = set(valid) if active_ids is None else {
        str(item) for item in active_ids if str(item).strip()
    }
    effective = [name for name in valid if name in allowed]

    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"创建精选技能目录失败（{type(exc).__name__}）：{target}"

    linked = wrapped = kept = removed = 0
    failures: list[str] = []
    desired_links: set[str] = set()
    desired_files: set[str] = set()
    used_slugs: set[str] = set()

    for name in effective:
        source = skills / name
        text, frontmatter = _read_skill(source / "SKILL.md")
        raw_name = str(frontmatter.get("name") or "").strip() or name

        # ① 名字本来就合法：junction 指向源目录（相对资源仍可解析）
        if DSH_SKILL_NAME.match(raw_name):
            slug = raw_name
            if slug in used_slugs:
                failures.append(f"{name}: 技能名冲突（{slug}）")
                continue
            used_slugs.add(slug)
            link = target / slug
            desired_links.add(slug)
            existed = same_target(link, source)
            ok, reason = ensure_dir_link(link, source)
            if not ok:
                failures.append(f"{name}: {reason}")
                continue
            if existed:
                kept += 1
            else:
                linked += 1
            continue

        # ② 名字含下划线等：生成单文件（正文不变，只改 name:）
        slug = dsh_slug(raw_name) or dsh_slug(name)
        if not slug:
            # 纯中文技能名：确定性生成合法名，触发靠 description/keywords，不丢技能
            slug = "custom-skill-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        if slug in used_slugs:
            failures.append(f"{name}: 技能名冲突（{slug}）")
            continue
        used_slugs.add(slug)

        # 同名旧链接（例如技能名从合法改成非法）要先清掉，否则目录与文件会打架
        conflict = target / slug
        if conflict.exists() or conflict.is_symlink():
            remove_dir_link(conflict)

        wrapper = _wrapper_text(text, slug=slug, skill_id=name)
        if wrapper is None:
            failures.append(f"{name}: 缺 frontmatter，无法生成梨白内核技能文件")
            continue
        path = target / f"{slug}.md"
        desired_files.add(path.name)
        previous = path.read_text(encoding="utf-8") if path.is_file() else None
        if previous == wrapper:
            kept += 1
        else:
            try:
                path.write_text(wrapper, encoding="utf-8")
            except OSError as exc:
                failures.append(f"{name}: 写 {path.name} 失败（{type(exc).__name__}）")
                continue
            wrapped += 1

    try:
        entries = list(target.iterdir())
    except OSError as exc:
        return False, f"读取精选技能目录失败（{type(exc).__name__}）：{target}"

    for entry in entries:
        if entry.name in desired_links or entry.name in desired_files:
            continue
        if entry.suffix.lower() == ".md":
            if _looks_generated(entry):
                try:
                    entry.unlink()
                    removed += 1
                except OSError as exc:
                    failures.append(f"{entry.name}: 移除失败（{type(exc).__name__}）")
            continue
        if entry.is_dir():
            # 真实目录不是我们的产物：保留，不替用户删
            ok, _reason = remove_dir_link(entry)
            if ok:
                removed += 1

    summary = (
        f"技能目录已同步：可用 {len(effective)} 个（含自定义 {sum(1 for n in effective if n in set(custom_ids))} 个）"
        f"（新挂 {linked} / 新生成 {wrapped} / 保留 {kept} / 移除 {removed}）→ {target}"
    )
    if failures:
        logger.warning("[SkillCatalog] %s；失败：%s", summary, "；".join(failures))
        return False, summary + "；失败：" + "；".join(failures)
    return True, summary


_SYNC_CACHE_TTL_S = 30.0
_SYNC_CACHE: dict[str, tuple[float, tuple[bool, str]]] = {}


def invalidate_sync_cache() -> None:
    """技能页启停变更后主动失效缓存，确保下一轮立刻重同步。"""
    _SYNC_CACHE.clear()


def sync_from_settings(*, database_path: str | Path | None = None, force: bool = False) -> tuple[bool, str]:
    """按技能页的启用态同步（30 秒内复用成功结果，避免每轮对话重复扫 39 个磁盘目录）。"""
    import time as _time

    cache_key = str(database_path or "")
    now = _time.monotonic()
    if not force:
        cached = _SYNC_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < _SYNC_CACHE_TTL_S and cached[1][0]:
            return cached[1]
    res = sync(active_ids=read_active_ids(database_path))
    if res[0]:
        _SYNC_CACHE[cache_key] = (now, res)
    return res
