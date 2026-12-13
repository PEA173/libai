"""
prompt_registry.py — P4 助手提示词配置化：出代码进文件，改提示词不再动代码

- 目录：backend/app/config/prompts/*.md（PROMPTS_DIR = Path(__file__).parent.parent / "config" / "prompts"）
- 语义：get_prompt(name, default) —— 文件存在且非空则用文件（mtime 缓存，
  改完即生效无需重启），否则回落代码内置 default（诚实降级，绝不因
  提示词配置炸掉对话链路）
- 纪律：注册表只管「取文本」，不做任何模板变量替换——调用方自行 .format，
  占位符缺失由调用方守卫

2026-10-22 Skill 迁移（对标 OpenWrite）：解析顺序为「旧 prompts 文件 →
  config/skills/<name>/SKILL.md 正文 → 代码内置 default」。config/prompts 在
  迁移完成后清空，SKILL.md 成为提示词正文的唯一事实源（frontmatter 携带
  display_name/description/keywords/agent_visible，由 skill_curator /
  SkillContextLoader 消费；本模块只负责「取正文」）。
"""
import logging
import re
from pathlib import Path
from typing import Dict, FrozenSet, Optional, Tuple

logger = logging.getLogger(__name__)

# backend/app/core/prompt_registry.py → parent=app/core → parent.parent=backend/app/
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "config" / "prompts"
from app.core.paths import SKILLS_ROOT
SKILLS_DIR = SKILLS_ROOT

# T-337：内置技能的「我的覆盖版」层（原版 SKILL.md 一个字节都不动）
OVERRIDES_DIRNAME = ".overrides"

# name -> (cache signature, text)；signature 为 mtime，别名桩为 (桩 mtime, 目标 mtime)
_cache: Dict[str, Tuple[object, str]] = {}

_ALIAS_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_ALIAS_FIELD_RE = re.compile(r"^alias_of\s*:\s*([^\s#]+)", re.MULTILINE)


def _split_frontmatter(text: str) -> Tuple[str, str]:
    """返回 (frontmatter 原文, 正文)；无 frontmatter 时 frontmatter 为空、正文为全文。"""
    if not text.startswith("---"):
        return "", text
    end = text.find("\n---", 3)
    if end < 0:
        return "", ""
    return text[3:end], text[end + 4:].strip()


def _alias_target(path: Path, frontmatter: str) -> Tuple[bool, Optional[Path]]:
    """解析 alias_of：返回 (是否别名技能, 目标路径)。

    只允许安全 id 字符，禁止 ../ 与绝对路径；目标路径可能尚不存在，由调用方判空。
    """
    match = _ALIAS_FIELD_RE.search(frontmatter)
    if not match:
        return False, None
    alias = match.group(1).strip().strip("\"'")
    if not _ALIAS_ID_RE.fullmatch(alias):
        logger.warning(f"[PromptRegistry] 技能 {path.parent.name} 的 alias_of 不是安全 id: {alias}")
        return True, None
    return True, path.parent.parent / alias / "SKILL.md"


def _read_skill_body(path: Path, _seen: Optional[FrozenSet[Path]] = None) -> str:
    """解析 SKILL.md：frontmatter 之后的正文即为提示词文本。

    无 frontmatter 的文件按全文处理（容错）；带 ``alias_of`` 的桩返回目标技能正文，
    环引用/断链返回空串交由调用方回落。生产读取与漂移测试共用这个函数做单一口径。
    """
    seen = frozenset() if _seen is None else _seen
    try:
        key = path.resolve()
    except OSError:
        key = path
    if key in seen:
        logger.warning(f"[PromptRegistry] 检测到技能别名环: {path}")
        return ""
    seen = seen | {key}
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as e:
        logger.warning(f"[PromptRegistry] 读取技能文件失败 {path}: {e}")
        return ""
    if not text.startswith("---"):
        return text
    frontmatter, body = _split_frontmatter(text)
    is_alias, target = _alias_target(path, frontmatter)
    if is_alias:
        if target is None or not target.exists():
            logger.warning(f"[PromptRegistry] 技能 {path.parent.name} 的 alias_of 目标无效: {target}")
            return ""
        return _read_skill_body(target, seen)
    return body


def _skill_body_signature(path: Path) -> object:
    """缓存签名：普通技能用 mtime；别名桩把目标 mtime 一起纳入，主正文改了立即失效。"""
    mtime = path.stat().st_mtime
    try:
        frontmatter, _ = _split_frontmatter(path.read_text(encoding="utf-8").strip())
    except OSError:
        return mtime
    is_alias, target = _alias_target(path, frontmatter)
    if is_alias and target is not None and target.exists():
        return (mtime, target.stat().st_mtime)
    return mtime


def get_override_body(name: str, skills_dir: Optional[Path] = None) -> Optional[str]:
    """覆盖层正文（用户改过内置技能时生效）。没有覆盖/正文为空返回 None。

    覆盖层是内置技能的「我的版本」：原版 SKILL.md 一个字节都不动，升级与回滚
    不会丢用户的改动；「恢复默认」= 删掉这一层，读取顺序立刻回到原版。
    """
    base = skills_dir or SKILLS_DIR
    path = base / OVERRIDES_DIRNAME / f"{name}.md"
    try:
        if not path.exists():
            return None
        body = _read_skill_body(path)
        return body or None
    except Exception as e:
        logger.warning(f"[PromptRegistry] 读取技能 {name} 的覆盖层失败: {e}")
        return None


def get_skill_body(name: str, skills_dir: Optional[Path] = None) -> Optional[str]:
    """读取技能包正文（不回落）。不存在/为空返回 None。

    覆盖层优先：用户改过内置技能时，这里返回用户的版本（与 get_prompt 同口径）。
    供 prompt_versioning（发布落盘校验）与 skill_curator（builtin 源合并）复用。
    """
    override = get_override_body(name, skills_dir)
    if override:
        return override
    base = skills_dir or SKILLS_DIR
    skill_path = base / name / "SKILL.md"
    try:
        if not skill_path.exists():
            return None
        body = _read_skill_body(skill_path)
        return body or None
    except Exception as e:
        logger.warning(f"[PromptRegistry] 读取技能 {name}/SKILL.md 失败: {e}")
        return None


def get_prompt(name: str, default: str, prompts_dir: Optional[Path] = None) -> str:
    """按名取提示词文本（旧文件优先 → 技能包 → 内置默认）。

    解析顺序：
      0. 覆盖层 <软件根目录>/skills/.overrides/{name}.md（T-337：用户改过的内置技能；
         「恢复默认」= 删掉这一层）
      1. 旧提示词文件 config/prompts/{name}.md（迁移期兼容 + 测试 monkeypatch 点；
         Skill 彻底替换后此目录清空，此层自然失效）
      2. 技能包正文 <软件根目录>/skills/{name}/SKILL.md（frontmatter 之后的部分，mtime 缓存，
         改 SKILL.md 即生效无需重启）——迁移完成后的唯一事实源
      3. 代码内置 default（诚实降级）

    参数:
        name: 提示词名（对应 config/prompts/{name}.md / 技能目录名）
        default: 内置默认（前两层都缺失/为空/读坏时回落）
        prompts_dir: 覆盖目录（测试用）

    返回: 提示词文本（strip 过首尾空白）
    """
    # 0) 覆盖层（T-337：用户对内置技能的显式改动是最终事实，优先于出厂正文与
    #    发布历史文件——否则面板里改完正文却「看起来没生效」）
    if prompts_dir is None:
        try:
            ov_path = SKILLS_DIR / OVERRIDES_DIRNAME / f"{name}.md"
            if ov_path.exists():
                mtime = ov_path.stat().st_mtime
                cached = _cache.get(f"ovr::{name}")
                if cached and cached[0] == mtime:
                    return cached[1]
                body = _read_skill_body(ov_path)
                if body:
                    _cache[f"ovr::{name}"] = (mtime, body)
                    return body
                logger.debug(f"[PromptRegistry] 技能 {name} 的覆盖层正文为空，继续回落")
        except Exception as e:
            logger.warning(f"[PromptRegistry] 读取技能 {name} 的覆盖层失败，回落原版: {e}")

    # 1) 旧提示词文件（存在即最高优先：发布历史运行时覆盖 / 测试注入）
    base = prompts_dir or PROMPTS_DIR
    path = base / f"{name}.md"
    try:
        if path.exists():
            mtime = path.stat().st_mtime
            cached = _cache.get(name)
            if cached and cached[0] == mtime and prompts_dir is None:
                return cached[1]
            text = path.read_text(encoding="utf-8").strip()
            if text:
                if prompts_dir is None:
                    _cache[name] = (mtime, text)
                return text
            # 空文件视为「未配置」，继续回落
            logger.debug(f"[PromptRegistry] {name}.md 为空，继续回落")
    except Exception as e:
        logger.warning(f"[PromptRegistry] 读取 {name}.md 失败，回落技能/内置默认: {e}")

    # 2) 技能包正文（mtime 缓存：改 SKILL.md 即生效，无需重启）
    if prompts_dir is None:
        try:
            skill_path = SKILLS_DIR / name / "SKILL.md"
            if skill_path.exists():
                signature = _skill_body_signature(skill_path)
                cached = _cache.get(f"skill::{name}")
                if cached and cached[0] == signature:
                    return cached[1]
                body = _read_skill_body(skill_path)
                if body:
                    _cache[f"skill::{name}"] = (signature, body)
                    return body
                logger.debug(f"[PromptRegistry] 技能 {name}/SKILL.md 正文为空，继续回落")
        except Exception as e:
            logger.warning(f"[PromptRegistry] 读取技能 {name}/SKILL.md 失败，回落内置默认: {e}")

    return default.strip()
