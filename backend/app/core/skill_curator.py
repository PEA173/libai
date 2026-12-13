"""
V17 技能策展 (Skills Curating) — 写作经验沉淀与复用

设计理念（借鉴 Hermes Agent Skills）:
  - 成功的创作协作经验自动提炼为可复用的 Prompt 技能
  - 技能落盘为 skills/<name>/SKILL.md —— 与 prompt_registry.get_prompt 的
    读取路径同源（T-323：写平铺 skills/<name>.md 时运行时永远读不到）
  - 下次类似场景时自动作为"可选技能"出现
  - "越用越聪明"的个性化进化
"""

import hashlib
import json
import os
import re
import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# 技能目录：项目根目录下的 .novel_assistant/skills/
# paths.py 的 ROOT_DIR 是 backend/，项目根是 ROOT_DIR.parent
from app.core.paths import ROOT_DIR, SKILLS_ROOT
SKILLS_DIR = SKILLS_ROOT

# 内置技能包目录（2026-10-22 Skill 迁移）：config/prompts 的 25 个提示词已迁移为
# config/skills/<id>/SKILL.md（对标 OpenWrite），成为提示词正文的唯一事实源。
# 本目录随版本控制分发，用户不可写（用户技能仍在 .novel_assistant/skills，同名时用户覆盖内置）。
BUILTIN_SKILLS_DIR = SKILLS_ROOT

# 旧版平铺技能（skills/<name>.md）的收纳目录。运行时只认目录形态，
# 平铺文件既读不到又会被 Level1 索引误收，所以 save/delete 时把它们收进隐藏目录留档。
LEGACY_FLAT_DIRNAME = ".legacy-flat"


class Skill(BaseModel):
    """技能模型"""
    name: str = Field(description="技能名称（英文 snake_case）")
    description: str = Field(default="", description="技能描述")
    when_to_use: str = Field(default="", description="使用场景")
    prompt: str = Field(description="Prompt 内容")
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())
    source: str = Field(default="对话提炼", description="技能来源")


class SkillCurator:
    """技能策展管理器"""

    def __init__(self):
        self._skills_dir = SKILLS_DIR
        self._builtin_dir = BUILTIN_SKILLS_DIR

    def _ensure_dir(self):
        """确保技能目录存在"""
        self._skills_dir.mkdir(parents=True, exist_ok=True)

    def _sanitize_name(self, name: str) -> str:
        """清理技能名称为安全的文件名"""
        # 只保留字母、数字、下划线
        sanitized = re.sub(r'[^a-zA-Z0-9_\u4e00-\u9fff]', '_', name)
        return sanitized.strip('_') or 'unnamed_skill'

    def _skill_dir(self, name: str) -> Path:
        """技能目录 skills/<name>/"""
        return self._skills_dir / self._sanitize_name(name)

    def _skill_path(self, name: str) -> Path:
        """技能文件路径：skills/<name>/SKILL.md

        T-323：这是**保存路径与读取路径的唯一真源**——
        prompt_registry.get_prompt 读的就是 SKILLS_DIR/<name>/SKILL.md，
        save_skill 必须写同一处，否则技能只能列出来、运行时永远读不到。
        """
        return self._skill_dir(name) / "SKILL.md"

    def _legacy_flat_path(self, name: str) -> Path:
        """旧版平铺技能路径 skills/<name>.md（运行时读不到，仅用于迁移/删除兼容）"""
        return self._skills_dir / f"{self._sanitize_name(name)}.md"

    def _retire_legacy_flat(self, name: str, skill_path: Path) -> Optional[Path]:
        """把旧版平铺 skills/<name>.md 收编到目录形态（内容逐字保留，绝不丢字）。

        - 目录形态还不存在：平铺文件原子移动为 <dir>/SKILL.md（同一份字节）
        - 两种形态同时存在：目录形态是运行时真源，平铺文件移入
          skills/.legacy-flat/ 留档（隐藏目录：不进列表、不进 Level1 索引）

        Returns: 平铺文件的新落点；没有平铺文件时返回 None。
        """
        flat = self._legacy_flat_path(name)
        if not flat.exists():
            return None
        try:
            if not skill_path.exists():
                skill_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(flat, skill_path)
                logger.info(f"[SkillCurator] 平铺技能已迁移为目录形态: {flat} → {skill_path}")
                return skill_path
            archive = self._skills_dir / LEGACY_FLAT_DIRNAME
            archive.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            target = archive / f"{self._sanitize_name(name)}.{stamp}.md"
            os.replace(flat, target)
            logger.warning(
                f"[SkillCurator] 技能 '{name}' 同时存在平铺与目录形态，"
                f"以目录形态为准，平铺文件已留档: {flat} → {target}"
            )
            return target
        except Exception as e:
            logger.error(f"[SkillCurator] 平铺技能 {flat} 迁移失败: {e}")
            return None

    # P1-004 格式优先: 检测用户自定义格式, 合并而非覆盖
    def _format_guard_merge(self, existing_content: str, new_content: str) -> str:
        """
        若用户已修改过技能文件格式, 保留其自定义字段而非恢复模板
        策略: 若 existing 含非模板字段 (如额外 frontmatter 键或自定义 ## 段), 合并保留
        """
        try:
            existing_fm = re.match(r'^---\n(.*?)\n---', existing_content, re.DOTALL)
            new_fm = re.match(r'^---\n(.*?)\n---', new_content, re.DOTALL)
            if existing_fm and new_fm:
                existing_keys = set(re.findall(r'^(\w+):', existing_fm.group(1), re.MULTILINE))
                new_keys = set(re.findall(r'^(\w+):', new_fm.group(1), re.MULTILINE))
                extra_keys = existing_keys - new_keys
                if extra_keys:
                    fm_text = new_fm.group(1)
                    for k in extra_keys:
                        m = re.search(rf'^{k}:.*$', existing_fm.group(1), re.MULTILINE)
                        if m:
                            fm_text += "\n" + m.group(0)
                    new_content = new_content.replace(new_fm.group(1), fm_text, 1)
                    return new_content
        except Exception as exc:
            logger.debug("[skill_curator] Suppressed: %s", exc)
        return new_content

    def save_skill(self, skill: Skill, allow_builtin: bool = False) -> dict:
        """
        保存技能到文件（SKILL.md 标准格式：YAML frontmatter + Markdown 正文）

        对标 OpenWrite SKILL.md 格式，实现跨系统兼容。
        向后兼容：读取时自动识别 frontmatter 和旧格式。
        P1-004 格式优先: 若已存在且用户自定义过格式, 合并保留而非覆盖

        Returns:
            {"success": bool, "path": str, "name": str}
        """
        self._ensure_dir()
        if not allow_builtin and (
            _sanitize_skill_id(skill.name) in builtin_skill_ids(self._skills_dir)
            or is_archived(_sanitize_skill_id(skill.name), self._skills_dir)
        ):
            return {
                "success": False,
                "builtin": True,
                "error": f"内置技能 '{skill.name}' 受系统保护，不可直接覆盖；请在技能中心定制覆盖版",
            }
        skill_path = self._skill_path(skill.name)
        # T-323：目录形态是唯一运行时真源；旧平铺文件先收编（内容逐字保留）
        self._retire_legacy_flat(skill.name, skill_path)
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        # frontmatter 的 name 取规范化后的目录 id：列表回显的就是它，
        # 保证「列得出来」的 id 一定能被 get_prompt(name) 读到
        declared_name = self._sanitize_name(skill.name)

        # 生成 SKILL.md 标准格式（YAML frontmatter + Markdown 正文）
        frontmatter_lines = [
            "---",
            f"name: {declared_name}",
            f"description: {skill.description or '（无描述）'}",
            f"type: custom",
            f"version: 1.0.0",
            f"enabled: true",
        ]
        if skill.when_to_use:
            frontmatter_lines.append("keywords:")
            # when_to_use 拆分为关键词列表
            for kw in skill.when_to_use.split("，"):
                kw = kw.strip()
                if kw:
                    frontmatter_lines.append(f"  - {kw}")
        frontmatter_lines.append("---")
        frontmatter = "\n".join(frontmatter_lines)

        content = f"""{frontmatter}

# {skill.name}

## 描述
{skill.description or '（无描述）'}

## 使用场景
{skill.when_to_use or '（未指定）'}

## Prompt
{skill.prompt}

---
*创建时间: {skill.created_at} | 来源: {skill.source}*
"""

        # P1-004 格式优先: 若已存在, 合并用户自定义
        if skill_path.exists():
            try:
                existing = skill_path.read_text(encoding='utf-8')
                content = self._format_guard_merge(existing, content)
            except Exception as exc:
                logger.debug("[skill_curator] Suppressed: %s", exc)

        temp_path = None
        try:
            temp_path = skill_path.with_name(f"{skill_path.name}.tmp.{os.getpid()}")
            temp_path.write_text(content, encoding='utf-8')
            os.replace(temp_path, skill_path)
            logger.info(f"[SkillCurator] 技能已原子保存(skills/<name>/SKILL.md): {skill.name} → {skill_path}")
            return {
                "success": True,
                "path": str(skill_path),
                "name": skill.name,
            }
        except Exception as e:
            logger.error(f"[SkillCurator] 保存技能失败: {e}")
            if temp_path and temp_path.exists():
                try:
                    temp_path.unlink()
                except Exception as clean_err:
                    logger.debug("[SkillCurator] 清理临时技能文件失败: %s", clean_err)
            return {"success": False, "error": str(e)}

    def list_skills(self, include_builtin: bool = False) -> dict:
        """
        列出所有已保存的技能（T-323：只列目录形态 skills/<id>/SKILL.md）

        正文格式自动识别（解析层仍向后兼容，不影响布局）：
        1. SKILL.md 标准格式（YAML frontmatter + Markdown 正文）— 优先解析
        2. 旧格式（# Skill: / ## Description / ## When to Use）— 向后兼容

        2026-10-22: include_builtin=True 时合并内置技能包（config/skills/<id>/SKILL.md，
        Skill 迁移的提示词事实源）。默认 False 保持既有调用方行为不变
        （SkillContextLoader 的 Level1 索引不因迁移涌入 21 个管线技能）。
        同名时用户技能覆盖内置技能（用户定制优先）。

        Returns:
            {"success": bool, "skills": [{"name", "description", "when_to_use", "path", "source", "agent_visible", "builtin"}]}
        """
        merged: dict = {}

        if include_builtin and self._builtin_dir.exists():
            for skill_dir in sorted(self._builtin_dir.iterdir()):
                try:
                    if not skill_dir.is_dir():
                        continue
                    if skill_dir.name.startswith(".") or skill_dir.name == "_learned":
                        continue  # .legacy-flat 留档区 / GEPA 自动学习区
                    skill_md = skill_dir / "SKILL.md"
                    if not skill_md.exists():
                        continue
                    content = skill_md.read_text(encoding='utf-8')
                    parsed = self._parse_skill_content(content)
                    # T-337：内置与否由产品清单决定（144 提示词包 + 8 个迁移技能都在
                    # 清单里），不再看 frontmatter type —— 用户新建的技能同样是
                    # type: custom，用它判定会把两者混为一谈。
                    is_builtin = is_builtin_skill(skill_dir.name, self._builtin_dir)
                    merged[skill_dir.name] = {
                        "name": skill_dir.name,
                        "declared_name": parsed.get("name") or "",
                        "display_name": parsed.get("display_name", ""),
                        "description": parsed.get("description", ""),
                        "when_to_use": parsed.get("when_to_use", ""),
                        "source": parsed.get("source") or ("builtin" if is_builtin else "curator"),
                        "path": str(skill_md),
                        "file": "SKILL.md",
                        "agent_visible": parsed.get("agent_visible", True),
                        "builtin": is_builtin,
                        "is_builtin": is_builtin,
                        "modified": read_override(skill_dir.name, self._builtin_dir) is not None,
                    }
                except Exception as e:
                    logger.warning(f"[SkillCurator] 解析内置技能包失败 {skill_dir}: {e}")

        # T-323：只收目录形态 skills/<id>/SKILL.md —— 这正是 get_prompt 的读取路径。
        # 平铺 skills/*.md 运行时读不到（旧 save_skill 的产物），列出来只会误导：
        # 它们既不进 skills 列表，也不再被 Level1 索引误收，只作为 legacy_flat 名单透明上报。
        legacy_flat: list = []
        if self._skills_dir.exists():
            legacy_flat = sorted(p.name for p in self._skills_dir.glob("*.md"))
            for skill_dir in sorted(self._skills_dir.iterdir()):
                try:
                    if not skill_dir.is_dir():
                        continue
                    if skill_dir.name.startswith(".") or skill_dir.name == "_learned":
                        continue  # .legacy-flat 留档区 / GEPA 自动学习区不属本列表
                    skill_md = skill_dir / "SKILL.md"
                    if not skill_md.exists():
                        continue
                    if merged.get(skill_dir.name, {}).get("builtin"):
                        continue  # 同一目录已由内置扫描收录，保留内置标记不降级
                    content = skill_md.read_text(encoding='utf-8')
                    parsed = self._parse_skill_content(content)
                    declared = parsed.get("name") or ""
                    if declared and declared != skill_dir.name:
                        logger.warning(
                            f"[SkillCurator] 技能目录 {skill_dir.name} 的 frontmatter name "
                            f"为 '{declared}'，与目录名不一致；以目录名作为 id（get_prompt 只认目录名）"
                        )
                    merged[skill_dir.name] = {
                        # id 必须等于目录名：get_prompt 解析的就是 SKILLS_DIR/<name>/SKILL.md
                        "name": skill_dir.name,
                        "declared_name": declared,
                        "description": parsed.get("description", ""),
                        "when_to_use": parsed.get("when_to_use", ""),
                        "source": parsed.get("source", "curator"),
                        "path": str(skill_md),
                        "file": "SKILL.md",
                        "agent_visible": parsed.get("agent_visible", True),
                        # 这一趟是「默认扫描」：按既有契约不给内置旗标（Level1 索引口径不变）。
                        # 真实归属看 is_builtin —— 由产品清单判定，删不删得掉只认它。
                        "builtin": False,
                        "is_builtin": is_builtin_skill(skill_dir.name, self._skills_dir),
                        "modified": read_override(skill_dir.name, self._skills_dir) is not None,
                    }
                except Exception as e:
                    logger.warning(f"[SkillCurator] 解析技能目录失败 {skill_dir}: {e}")

        # 按名称排序
        skills = sorted(merged.values(), key=lambda s: s["name"])
        return {"success": True, "skills": skills, "count": len(skills),
                "legacy_flat": legacy_flat}

    def _parse_skill_content(self, content: str) -> dict:
        """
        解析技能文件内容，自动识别 frontmatter 和旧格式。

        Args:
            content: 文件完整文本

        Returns:
            dict: {"name", "description", "when_to_use", "source"}
        """
        result = {"name": "", "display_name": "", "description": "", "when_to_use": "",
                  "source": "curator", "agent_visible": True, "type": ""}

        # 优先尝试解析 YAML frontmatter
        if content.startswith("---"):
            fm_match = re.match(r'^---\n(.*?)\n---', content, re.DOTALL)
            if fm_match:
                fm_text = fm_match.group(1)
                # 简单解析 YAML frontmatter（不引入 yaml 依赖）
                for line in fm_text.split("\n"):
                    if line.strip().startswith("name:"):
                        result["name"] = line.split(":", 1)[1].strip()
                    elif line.strip().startswith("display_name:"):
                        result["display_name"] = line.split(":", 1)[1].strip().strip('"')
                    elif line.strip().startswith("description:"):
                        result["description"] = line.split(":", 1)[1].strip()
                    elif line.strip().startswith("type:"):
                        type_val = line.split(":", 1)[1].strip()
                        result["type"] = type_val
                        if type_val == "auto_learned":
                            result["source"] = "gepa"
                    elif line.strip().startswith("source:"):
                        result["source"] = line.split(":", 1)[1].strip()
                    elif line.strip().startswith("agent_visible:"):
                        result["agent_visible"] = line.split(":", 1)[1].strip().lower() != "false"

                # 提取 keywords 列表作为 when_to_use
                keywords = re.findall(r'^\s+- (.+)$', fm_text, re.MULTILINE)
                if keywords:
                    result["when_to_use"] = "，".join(keywords)

                # 从正文提取描述和使用场景（补充 frontmatter 信息）
                desc_match = re.search(r'^## 描述\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
                if desc_match and not result["description"]:
                    result["description"] = desc_match.group(1).strip()
                when_match = re.search(r'^## 使用场景\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
                if when_match and not result["when_to_use"]:
                    result["when_to_use"] = when_match.group(1).strip()

                return result

        # 旧格式兼容：# Skill: / ## Description / ## When to Use
        name_match = re.search(r'^# Skill:\s*(.+)$', content, re.MULTILINE)
        if name_match:
            result["name"] = name_match.group(1).strip()
        desc_match = re.search(r'^## Description\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
        if desc_match:
            result["description"] = desc_match.group(1).strip()
        when_match = re.search(r'^## When to Use\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
        if when_match:
            result["when_to_use"] = when_match.group(1).strip()

        # 也兼容新格式正文（无 frontmatter 时从正文提取）
        if not result["name"]:
            name_h1 = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
            if name_h1:
                result["name"] = name_h1.group(1).strip()
        if not result["description"]:
            desc_cn = re.search(r'^## 描述\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
            if desc_cn:
                result["description"] = desc_cn.group(1).strip()
        if not result["when_to_use"]:
            when_cn = re.search(r'^## 使用场景\s*\n(.+?)(?=\n##|\Z)', content, re.MULTILINE | re.DOTALL)
            if when_cn:
                result["when_to_use"] = when_cn.group(1).strip()

        return result

    def load_skill(self, name: str) -> dict:
        """
        加载指定技能的完整内容（用户技能优先，内置技能包兜底）

        Returns:
            {"success": bool, "content": str, "name": str}
        """
        # T-337：内置技能被用户改过时，生效正文在覆盖层里（原文件不动）
        override = read_override(name, self._skills_dir)
        if override and override.get("body"):
            return {"success": True, "content": override["body"], "name": name,
                    "override": True, "path": override["path"],
                    "meta": override.get("meta") or {}}

        skill_path = self._skill_path(name)
        if not skill_path.exists():
            # 兼容尚未迁移的旧平铺技能 skills/<name>.md（只读，不动盘）
            legacy_flat = self._legacy_flat_path(name)
            if legacy_flat.exists():
                try:
                    content = legacy_flat.read_text(encoding='utf-8')
                    return {"success": True, "content": content, "name": name,
                            "legacy_flat": True, "path": str(legacy_flat)}
                except Exception as e:
                    return {"success": False, "error": str(e)}
            # 内置技能包兜底（Skill 迁移：config/skills/<id>/SKILL.md）
            safe = self._sanitize_name(name)
            builtin_path = self._builtin_dir / safe / "SKILL.md"
            if builtin_path.exists():
                try:
                    content = builtin_path.read_text(encoding='utf-8')
                    return {"success": True, "content": content, "name": name, "builtin": True}
                except Exception as e:
                    return {"success": False, "error": str(e)}
            return {"success": False, "error": f"技能 '{name}' 不存在"}

        try:
            content = skill_path.read_text(encoding='utf-8')
            return {"success": True, "content": content, "name": name}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_skill(self, name: str) -> dict:
        """删除技能（只对「我的」技能；内置技能一律拒绝，改用停用）。

        T-337 用户口径：「内置技能不能彻底删除，其他技能可以」。这条守卫是**后端
        硬拦**，不是靠界面藏按钮——脚本、zip、直接调接口都过不去。
        """
        if is_builtin_skill(name, self._skills_dir):
            logger.warning(f"[SkillCurator] 拒绝删除内置技能 {name}（内置只能停用）")
            return {"success": False, "builtin": True,
                    "error": f"技能 '{name}' 是内置技能，不能删除；可以停用（随时能恢复）"}
        skill_path = self._skill_path(name)
        legacy_flat = self._legacy_flat_path(name)
        if not skill_path.exists() and not legacy_flat.exists():
            return {"success": False, "error": f"技能 '{name}' 不存在"}

        try:
            if skill_path.exists():
                skill_path.unlink()
                try:
                    skill_path.parent.rmdir()  # 只删空目录，技能附带的资源就地保留
                except OSError as e:
                    logger.debug(f"[SkillCurator] 技能目录非空，保留资源文件: {skill_path.parent} ({e})")
            if legacy_flat.exists():
                legacy_flat.unlink()
            logger.info(f"[SkillCurator] 技能已删除: {name}")
            return {"success": True, "name": name}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
# T-337 内置技能清单 / 覆盖层 / 停用归档
#
# 用户口径：「内置技能不能彻底删除，其他技能可以」。
#   · 内置 = 随产品分发的技能（skills/.builtin_manifest.json 里的 id，
#     含 144 个提示词包 + 8 个迁移过来的方法/续写技能）
#   · 我的 = 用户自己新建的技能（save_skill 的产物，不在清单里）
#
# 于是正文写入分两条路（同一套 API，用户无感）：
#   · 内置：写 skills/.overrides/<id>.md 覆盖层，**内置原文件一个字节都不动**
#     （升级/回滚不会丢用户的改动，也不会把出厂正文改脏）
#   · 我的：直接改自己的 skills/<id>/SKILL.md
# 「删除」只对「我的」开放；内置只给「停用」= 搬到 skills/.archived/，可恢复。
#
# 磁盘布局（全部点号开头，现有扫描器一律跳过，不会被当成技能读进来）：
#   skills/.builtin_manifest.json        产品内置技能清单
#   skills/.overrides/<id>.md            生效中的覆盖层（frontmatter 记录留痕）
#   skills/.archived/<id>/               停用的技能包（原样搬进来）
#   skills/.archived/<dir>.override.md   停用那一刻的覆盖层（恢复时搬回）
#   skills/.archived/_index.json         停用/恢复台账（谁、何时、原版 sha256）
# ============================================================

MANIFEST_NAME = ".builtin_manifest.json"
OVERRIDES_DIRNAME = ".overrides"
ARCHIVE_DIRNAME = ".archived"
ARCHIVE_INDEX_NAME = "_index.json"


def _skills_dir(skills_dir: Optional[Path] = None) -> Path:
    return Path(skills_dir) if skills_dir is not None else SKILLS_DIR


def _sanitize_skill_id(name: str) -> str:
    """技能 id 归一（与 SkillCurator._sanitize_name 同口径，供模块级函数复用）。"""
    return re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff]", "_", str(name or "")).strip("_")


def split_frontmatter(text: str) -> tuple:
    """拆成 (frontmatter 原文, 正文)；无 frontmatter 时前者为空串。"""
    raw = (text or "").strip()
    if not raw.startswith("---"):
        return "", raw
    end = raw.find("\n---", 3)
    if end < 0:
        return "", ""
    return raw[3:end], raw[end + 4:].strip()


def frontmatter_fields(text: str) -> dict:
    """扁平 frontmatter 解析（只认 key: value，覆盖层台账够用）。"""
    head, _body = split_frontmatter(text)
    fields: dict = {}
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or line.lstrip().startswith("- "):
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        fields[key.strip()] = val.strip().strip('"\'')
    return fields


def skill_body(text: str) -> str:
    """SKILL.md 正文（frontmatter 之后）。"""
    return split_frontmatter(text)[1]


def builtin_skill_ids(skills_dir: Optional[Path] = None) -> set:
    """产品内置技能 id 集合。

    清单读不到时返回空集：此时 is_builtin_skill 退回 frontmatter 判定
    （type 不是 custom 的就是内置提示词包），绝不会因为清单丢失就把内置技能
    当成用户技能放行删除。
    """
    path = _skills_dir(skills_dir) / MANIFEST_NAME
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            ids = data.get("ids") if isinstance(data, dict) else data
            return {str(x) for x in (ids or [])}
    except Exception as e:
        logger.warning(f"[SkillCurator] 读取内置技能清单失败 {path}: {e}")
    return set()


def _archive_index_path(skills_dir: Optional[Path] = None) -> Path:
    return _skills_dir(skills_dir) / ARCHIVE_DIRNAME / ARCHIVE_INDEX_NAME


def _load_archive_index(skills_dir: Optional[Path] = None) -> dict:
    path = _archive_index_path(skills_dir)
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("entries", {})
                data.setdefault("events", [])
                return data
    except Exception as e:
        logger.warning(f"[SkillCurator] 读取停用台账失败 {path}: {e}")
    return {"entries": {}, "events": []}


def _save_archive_index(index: dict, skills_dir: Optional[Path] = None) -> None:
    path = _archive_index_path(skills_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _safe_override_name(name: str) -> str:
    """覆盖层文件名用的 id：只挡路径分隔符，别改写 id 本身。

    读取侧 prompt_registry.get_prompt 拿到的就是原始 name，两边必须同名，
    否则「面板里改过、get_prompt 却读不到」。
    """
    return str(name or "").replace("/", "_").replace("\\", "_").strip()


def override_path(name: str, skills_dir: Optional[Path] = None) -> Path:
    return _skills_dir(skills_dir) / OVERRIDES_DIRNAME / f"{_safe_override_name(name)}.md"


def read_override(name: str, skills_dir: Optional[Path] = None) -> Optional[dict]:
    """读覆盖层：{'body', 'meta', 'path', 'mtime'}；没有覆盖返回 None。"""
    path = override_path(name, skills_dir)
    try:
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        return {
            "body": skill_body(text),
            "meta": frontmatter_fields(text),
            "path": str(path),
            "mtime": path.stat().st_mtime,
        }
    except Exception as e:
        logger.warning(f"[SkillCurator] 读取覆盖层失败 {path}: {e}")
        return None


def write_override(name: str, body: str, actor: str = "settings_user",
                   skills_dir: Optional[Path] = None) -> dict:
    """把用户改过的正文写进覆盖层（内置原文件不动），并留痕。

    frontmatter 记：改的是哪个内置技能、第几版、谁改的、什么时候、改之前
    出厂正文的 sha256（= 「原版是什么」的可验证凭据；原版文件本身没动，
    随时可逐字节比对）。
    """
    base = _skills_dir(skills_dir)
    sid = _sanitize_skill_id(name)
    original_path = base / sid / "SKILL.md"
    original_body = ""
    if original_path.exists():
        try:
            original_body = skill_body(original_path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[SkillCurator] 读取内置原版失败 {original_path}: {e}")
    digest = hashlib.sha256(original_body.encode("utf-8")).hexdigest()

    prev = read_override(sid, base)
    revision = int(str((prev or {}).get("meta", {}).get("revision") or 0) or 0) + 1
    now = datetime.now().isoformat()
    created_at = ((prev or {}).get("meta", {}).get("created_at") or now) if prev else now

    path = override_path(sid, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = "\n".join([
        "---",
        f"override_for: {sid}",
        f"revision: {revision}",
        f"actor: {actor}",
        f"created_at: {created_at}",
        f"updated_at: {now}",
        f"original_sha256: {digest}",
        f"original_len: {len(original_body)}",
        "---",
    ])
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(header + "\n\n" + str(body or "").strip() + "\n", encoding="utf-8")
    os.replace(tmp, path)
    logger.info(f"[SkillCurator] 内置技能 {sid} 正文已写入覆盖层 v{revision}（actor={actor}）")
    return {
        "id": sid,
        "revision": revision,
        "actor": actor,
        "created_at": created_at,
        "updated_at": now,
        "original_sha256": digest,
        "original_len": len(original_body),
        "path": str(path),
    }


def clear_override(name: str, skills_dir: Optional[Path] = None) -> bool:
    """清掉覆盖层（= 恢复出厂正文）。返回是否真的删掉了一份覆盖。"""
    path = override_path(name, skills_dir)
    try:
        if path.exists():
            path.unlink()
            try:
                path.parent.rmdir()  # 空目录顺手收掉，别在 skills/ 里留空壳
            except OSError as e:
                logger.debug(f"[SkillCurator] 覆盖层目录非空，保留: {path.parent} ({e})")
            return True
    except Exception as e:
        logger.error(f"[SkillCurator] 清除覆盖层失败 {path}: {e}")
    return False


def is_archived(name: str, skills_dir: Optional[Path] = None) -> bool:
    sid = _sanitize_skill_id(name)
    if not sid:
        return False
    return sid in (_load_archive_index(skills_dir).get("entries") or {})


def archived_skills(skills_dir: Optional[Path] = None) -> list:
    """停用中的内置技能（可恢复），新停用的在前。"""
    index = _load_archive_index(skills_dir)
    items = list((index.get("entries") or {}).values())
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return items


def is_builtin_skill(name: str, skills_dir: Optional[Path] = None) -> bool:
    """是不是产品自带的内置技能（决定「能不能改原文件」「能不能删」）。

    三道判定，任一为真即内置：
      1. 在 .builtin_manifest.json 清单里（144 提示词包 + 8 迁移技能）
      2. 停用台账里有（停用中的内置技能仍然不许删）
      3. 磁盘上存在且 frontmatter type 不是 custom（清单万一丢了也不放行删除）
    """
    sid = _sanitize_skill_id(name)
    if not sid:
        return False
    base = _skills_dir(skills_dir)
    if sid in builtin_skill_ids(base):
        return True
    if is_archived(sid, base):
        return True
    skill_md = base / sid / "SKILL.md"
    try:
        if skill_md.exists():
            fields = frontmatter_fields(skill_md.read_text(encoding="utf-8"))
            return str(fields.get("type", "")).strip().lower() != "custom"
    except Exception as e:
        logger.warning(f"[SkillCurator] 判定内置技能失败 {skill_md}: {e}")
    return False


def archive_skill(name: str, actor: str = "settings_user", reason: str = "",
                  skills_dir: Optional[Path] = None) -> dict:
    """停用一个内置技能：整包搬到 skills/.archived/，覆盖层一并搬走。

    覆盖层必须一起搬走：否则停用后 get_prompt 仍会读到覆盖正文，
    「停用」就变成了假停用。
    """
    base = _skills_dir(skills_dir)
    sid = _sanitize_skill_id(name)
    src = base / sid
    if not sid or not src.exists():
        return {"success": False, "error": f"技能 '{name}' 不存在"}
    if is_archived(sid, base):
        return {"success": False, "error": f"技能 '{sid}' 已处于停用状态"}

    archive_root = base / ARCHIVE_DIRNAME
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    target = archive_root / sid
    if target.exists():
        target = archive_root / f"{sid}.{stamp}"

    original_md = src / "SKILL.md"
    digest = ""
    try:
        if original_md.exists():
            digest = hashlib.sha256(original_md.read_bytes()).hexdigest()
    except Exception as e:
        logger.warning(f"[SkillCurator] 计算停用前快照 sha256 失败 {original_md}: {e}")

    now = datetime.now().isoformat()
    try:
        shutil.move(str(src), str(target))
    except Exception as e:
        logger.error(f"[SkillCurator] 停用技能 {sid} 搬运失败: {e}")
        return {"success": False, "error": f"停用失败: {e}"}

    override_file = override_path(sid, base)
    override_moved = ""
    if override_file.exists():
        moved = archive_root / f"{target.name}.override.md"
        try:
            os.replace(override_file, moved)
            override_moved = str(moved)
        except Exception as e:
            logger.warning(f"[SkillCurator] 停用技能 {sid} 时覆盖层搬运失败 {override_file}: {e}")

    entry = {
        "id": sid,
        "kind": "builtin",
        "dir": target.name,
        "original_path": str(src),
        "archived_path": str(target),
        "sha256": digest,
        "actor": actor,
        "reason": reason,
        "created_at": now,
        "override_path": override_moved,
    }
    index = _load_archive_index(base)
    index["entries"][sid] = entry
    index["events"].append({"action": "disable", **entry})
    _save_archive_index(index, base)
    logger.info(f"[SkillCurator] 内置技能 {sid} 已停用（actor={actor}）: {src} → {target}")
    return {"success": True, **entry}


def unarchive_skill(name: str, actor: str = "settings_user",
                    skills_dir: Optional[Path] = None) -> dict:
    """恢复停用的内置技能：整包搬回原位，覆盖层一并搬回。"""
    base = _skills_dir(skills_dir)
    sid = _sanitize_skill_id(name)
    index = _load_archive_index(base)
    entry = (index.get("entries") or {}).get(sid)
    if not entry:
        return {"success": False, "error": f"技能 '{name}' 不在停用列表里"}
    archive_root = base / ARCHIVE_DIRNAME
    src = archive_root / str(entry.get("dir") or sid)
    if not src.exists():
        return {"success": False, "error": f"停用包不见了: {src}"}
    target = base / sid
    if target.exists():
        return {"success": False, "error": f"技能目录 '{sid}' 已被占用，请先改名再恢复"}

    try:
        shutil.move(str(src), str(target))
    except Exception as e:
        logger.error(f"[SkillCurator] 恢复技能 {sid} 搬运失败: {e}")
        return {"success": False, "error": f"恢复失败: {e}"}

    override_moved = entry.get("override_path") or ""
    if override_moved:
        moved_path = Path(override_moved)
        if moved_path.exists():
            try:
                dest = override_path(sid, base)
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(moved_path, dest)
            except Exception as e:
                logger.warning(f"[SkillCurator] 恢复技能 {sid} 时覆盖层搬运失败 {moved_path}: {e}")

    now = datetime.now().isoformat()
    index["entries"].pop(sid, None)
    index["events"].append({
        "action": "enable", "id": sid, "actor": actor, "at": now,
        "restored_to": str(target),
    })
    _save_archive_index(index, base)
    logger.info(f"[SkillCurator] 内置技能 {sid} 已恢复（actor={actor}）: {src} → {target}")
    return {"success": True, "id": sid, "path": str(target), "restored_at": now}


def effective_skill_body(name: str, skills_dir: Optional[Path] = None) -> str:
    """技能当前生效正文：覆盖层优先，其次技能包本身；都没有返回空串。

    技能包正文统一交给 prompt_registry._read_skill_body 解析：frontmatter 带
    alias_of 的别名桩会返回目标技能正文，避免同一提示词在两处各存一份。
    """
    ov = read_override(name, skills_dir)
    if ov and ov.get("body"):
        return ov["body"]
    path = _skills_dir(skills_dir) / _sanitize_skill_id(name) / "SKILL.md"
    try:
        if path.exists():
            from app.core.prompt_registry import _read_skill_body
            return _read_skill_body(path)
    except Exception as e:
        logger.warning(f"[SkillCurator] 读取技能正文失败 {path}: {e}")
    return ""


# 全局单例
_skill_curator = SkillCurator()


# ============================================================
# Agent 工具函数
# ============================================================

async def skill_save(
    name: str,
    prompt: str,
    description: str = "",
    when_to_use: str = "",
    source: str = "对话提炼",
) -> dict:
    """
    保存一个创作技能（将成功的 Prompt 模式保存为可复用技能）

    参数:
        name: 技能名称（英文 snake_case，如 "custom_character_builder"）
        prompt: Prompt 内容（核心创作指令）
        description: 技能描述
        when_to_use: 使用场景描述
        source: 技能来源（默认"对话提炼"，学习转化传"learn_task_{id}"）

    返回:
        保存结果
    """
    skill = Skill(
        name=name,
        description=description,
        when_to_use=when_to_use,
        prompt=prompt,
        source=source,
    )
    result = _skill_curator.save_skill(skill)
    if result.get("success"):
        # 即时入 Prompt Registry 版本库（旁路失败不影响保存）
        try:
            from app.services.prompt_versioning import sync_after_skill_write
            await sync_after_skill_write("skill_tool", name)
        except Exception as e:
            logger.error(f"[SkillCurator] 技能 {name} 版本同步旁路异常: {e}")
    return result


async def skill_list() -> dict:
    """
    列出所有已保存的创作技能（过滤掉停用技能）

    返回:
        技能列表（名称、描述、使用场景）
    """
    res = _skill_curator.list_skills()
    if not res.get("success"):
        return res
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT value FROM settings WHERE key = 'active_skill_ids'") as cursor:
                row = await cursor.fetchone()
                if row and row[0]:
                    import json
                    active_ids = set(json.loads(row[0]))
                    res["skills"] = [s for s in res.get("skills", []) if s.get("name") in active_ids or s.get("id") in active_ids]
                    res["count"] = len(res["skills"])
        finally:
            await db.close()
    except Exception as e:
        logger.debug(f"[SkillCurator] 过滤未激活技能异常: {e}")
    return res


async def skill_load(name: str = "", skill_id: str = "", reference_file: str = "") -> dict:
    """
    加载指定技能的完整 Prompt 内容（停用技能拒绝加载）；
    支持通过 reference_file 按需读取同技能包下的 references/*.md 等配套参考文档。
    """
    target = name or skill_id
    if not target:
        return {"success": False, "error": "缺少技能名称或 skill_id 参数"}
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            async with db.execute("SELECT value FROM settings WHERE key = 'active_skill_ids'") as cursor:
                row = await cursor.fetchone()
                if row and row[0]:
                    import json
                    active_ids = set(json.loads(row[0]))
                    if target not in active_ids and not any(s in active_ids for s in [target.replace('-', '_'), target.replace('_', '-')]):
                        return {"success": False, "error": f"技能 '{target}' 当前处于停用状态，已被作者在技能管理中禁用。"}
        finally:
            await db.close()
    except Exception as e:
        logger.debug(f"[SkillCurator] 检查技能激活状态异常: {e}")

    skill_dir = _skill_curator._skills_dir / target
    if reference_file:
        rel = str(reference_file).strip().replace("\\", "/").lstrip("/")
        if ".." in rel or not skill_dir.is_dir():
            return {"success": False, "error": f"非法的参考文档路径或技能目录不存在: {reference_file}"}
        ref_path = (skill_dir / rel).resolve()
        if skill_dir.resolve() not in ref_path.parents or not ref_path.is_file():
            return {"success": False, "error": f"未找到技能 '{target}' 的参考文档: {reference_file}"}
        return {
            "success": True,
            "skill_id": target,
            "reference_file": rel,
            "content": ref_path.read_text(encoding="utf-8", errors="replace"),
        }

    result = _skill_curator.load_skill(target)
    if isinstance(result, dict) and skill_dir.is_dir():
        refs: list[str] = []
        for sub in ("references", "reference", "examples", "resources", "prompts"):
            sub_dir = skill_dir / sub
            if sub_dir.is_dir():
                for f in sorted(sub_dir.rglob("*")):
                    if f.is_file() and f.suffix.lower() in {".md", ".txt", ".json", ".yaml", ".yml"}:
                        refs.append(f.relative_to(skill_dir).as_posix())
        if refs:
            result["available_references"] = refs
    return result


async def skill_lookup(skill_id: str = "", name: str = "") -> dict:
    """
    查阅指定已学习技能的 Level 2 完整 SKILL.md 文档，与系统提示词对齐。

    参数:
        skill_id: 技能 ID
        name: 技能名称（备用参数）

    返回:
        {"success": bool, "skill_id": str, "content": str}
    """
    target = skill_id or name
    if not target:
        return {"success": False, "error": "缺少 skill_id 或 name 参数"}
    try:
        from app.core.prompt_layer_assembler import SkillContextLoader
        loader = SkillContextLoader()
        doc = loader.load_level2_full_doc(target)
        return {"success": True, "skill_id": target, "content": doc}
    except Exception as e:
        logger.warning(f"[SkillCurator] skill_lookup 失败 ({target}): {e}")
        return {"success": False, "error": str(e), "skill_id": target}


async def skill_update(skill_id: str, content: str, actor: str = "global_ai") -> dict:
    """通过全局 AI 修改内置技能正文；保存与修改记录复用 skill_api 的唯一入口。"""
    from app.api.skill_api import BuiltinSkillSaveRequest, save_builtin_skill

    result = await save_builtin_skill(
        skill_id,
        BuiltinSkillSaveRequest(content=content, actor=actor),
    )
    return {**result, "skill_id": skill_id, "actor": actor}


def initialize_skill_tools() -> None:
    """将创作技能工具集注册进入统一 Agent 工具总线"""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        for name in ("skill.list",):
            AgentToolRegistry.register_tool(
                name=name,
                description="列出所有已保存或学习的创作技能元数据（名称、描述、使用场景、来源）",
                func=skill_list,
                schema={
                    "type": "object",
                    "properties": {},
                },
                category="skill",
                permission_level="READ",
            )

        for name in ("skill.load",):
            AgentToolRegistry.register_tool(
                name=name,
                description="加载指定技能的完整 Prompt 内容与文档；也可传 reference_file 按需读取同技能包下的 references/*.md 参考公式库",
                func=skill_load,
                schema={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "技能名称"},
                        "skill_id": {"type": "string", "description": "技能名称或ID（兼容别名）"},
                        "reference_file": {"type": "string", "description": "可选：按需读取该技能包内的参考文档相对路径（如 references/gongshiku.md）"},
                    },
                },
                category="skill",
                permission_level="READ",
            )

        for name in ("skill.lookup",):
            AgentToolRegistry.register_tool(
                name=name,
                description="查阅指定已学习技能的 Level 2 完整 SKILL.md 规则文档（与提示词中的已学习技能推荐配套）",
                func=skill_lookup,
                schema={
                    "type": "object",
                    "properties": {
                        "skill_id": {"type": "string", "description": "技能 ID 或名称"},
                        "name": {"type": "string", "description": "技能名称（可选备用）"}
                    },
                    "required": ["skill_id"],
                },
                category="skill",
                permission_level="READ",
            )

        for name in ("skill.save",):
            AgentToolRegistry.register_tool(
                name=name,
                description="保存一个成功的创作技能模式为 SKILL.md 文件（将优秀创作方法固化沉淀，需作者确认）",
                func=skill_save,
                schema={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "技能名称（英文 snake_case，如 custom_character_builder）"},
                        "prompt": {"type": "string", "description": "核心创作指令 Prompt"},
                        "description": {"type": "string", "description": "技能描述"},
                        "when_to_use": {"type": "string", "description": "使用场景描述"},
                        "source": {"type": "string", "description": "技能来源，默认'对话提炼'"}
                    },
                    "required": ["name", "prompt"],
                },
                category="skill",
                permission_level="WRITE",
            )
        for name in ("skill.update",):
            AgentToolRegistry.register_tool(
                name=name,
                description="修改内置技能正文（SKILL.md）。保存后写修改记录，并让前端自动打开技能面板供作者确认。",
                func=skill_update,
                schema={
                    "type": "object",
                    "properties": {
                        "skill_id": {"type": "string", "description": "技能 id（如 trend_wind_vane / cover_prompt_json）"},
                        "content": {"type": "string", "description": "新的技能正文（不含 frontmatter）"},
                        "actor": {"type": "string", "description": "操作者，默认 global_ai"},
                    },
                    "required": ["skill_id", "content"],
                },
                category="skill",
                permission_level="WRITE",
            )

        async def skill_install_github(repo_url: str, skill_id: str = "", force: bool = False) -> dict:
            from app.services.github_skill_installer import install_skill_from_github
            return await install_skill_from_github(repo_url=repo_url, skill_id=skill_id, force=bool(force))

        for name in ("skill.install_github",):
            AgentToolRegistry.register_tool(
                name=name,
                description=(
                    "从 GitHub 开源仓库一键安装 SKILL.md 技能包（含 references 参考文档）到用户本地自定义技能库。"
                    "当用户发来 GitHub 链接或截图并说「我要这个能力/帮自己装上这个技能」时调用，需作者确认。"
                ),
                func=skill_install_github,
                schema={
                    "type": "object",
                    "properties": {
                        "repo_url": {"type": "string", "description": "GitHub 仓库 URL 或 owner/repo，例如 https://github.com/owner/repo"},
                        "skill_id": {"type": "string", "description": "可选：自定义技能标识，不填则自动从 SKILL.md 或仓库名提取"},
                        "force": {"type": "boolean", "description": "若同名自定义技能已存在是否覆盖，默认 false"},
                    },
                    "required": ["repo_url"],
                },
                category="skill",
                permission_level="WRITE",
            )

        logger.info("[SkillCurator] 创作技能工具 (skill_list/load/lookup/save/update/install_github) 已成功注册入总线")
    except Exception as e:
        logger.warning(f"[SkillCurator] 注册技能工具异常: {e}")
