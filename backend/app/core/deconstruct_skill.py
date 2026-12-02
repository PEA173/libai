"""deconstruct_skill.py — 拆书「一个技能 + 两个阶段」的配置读取层（T-227）。

背景：拆书原来有三份并列配置（旧统一入口 deconstruct_prompt、l1_system、l2_system）。
两阶段的输入差几十倍（简介几百字 vs 正文几万字）、输出结构也不同，所以**不能合成一段
prompt**（塞一起会截断/变贵，只给简介时阶段二没正文可拆）；该收敛的是「配置与呈现」：
一个技能 skills/deconstruct/，内部两个阶段 stage1.md / stage2.md，公共规则 shared.md。

组装顺序（compose）：SKILL.md 入口 → shared.md 公共规则 → stageN.md 阶段规则。
一段生成 = 三段拼接，所以改 shared.md 两个阶段同时生效。

解析优先级（stage 优先，旧键只做兼容，旧文件保留不删）：
  1. skills/deconstruct/stageN.md（新结构，生效中）
  2. 旧键 skills/<l1_system|l2_system|deconstruct_prompt>/SKILL.md（沿用 get_prompt 的旧解析链）
  3. 调用方传入的代码内置默认（诚实降级，不静默空跑）

纪律：本模块只负责「取文本 + 拼接」，不做模板变量替换（调用方自行 .format）。
"""
import json
import logging
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

SKILL_ID = "deconstruct"
STAGES: Tuple[str, ...] = ("stage1", "stage2")

# 阶段 → 旧键回退顺序（兼容期，2027-06-30 前保留）
STAGE_LEGACY_KEYS: Dict[str, Tuple[str, ...]] = {
    "stage1": ("l1_system", "deconstruct_prompt"),
    "stage2": ("l2_system", "deconstruct_prompt"),
}

STAGE_NAMES: Dict[str, str] = {
    "stage1": "判断商业结构",
    "stage2": "拆到章节",
}


class DeconstructSkillError(RuntimeError):
    """拆书技能配置不可用（新结构缺失 + 旧键缺失 + 内置默认为空）。"""


def skills_root(skills_root_override=None) -> Path:
    """技能根目录：调用时取 paths.SKILLS_ROOT（LIZUI_SKILLS_DIR 才能改道）。"""
    if skills_root_override is not None:
        return Path(skills_root_override)
    from app.core import paths

    return Path(paths.SKILLS_ROOT)


def skill_dir(skills_root_override=None) -> Path:
    return skills_root(skills_root_override) / SKILL_ID


def _read_body(path: Path) -> str:
    """读文件正文（.md 剥 frontmatter；不存在/读坏返回空串，不抛）。"""
    from app.core.prompt_registry import _read_skill_body

    try:
        if not path.exists():
            return ""
        return (_read_skill_body(path) or "").strip()
    except Exception as e:
        logger.warning(f"[DeconstructSkill] 读取 {path} 失败: {e}")
        return ""


def load_meta(skills_root_override=None) -> dict:
    """读 meta.json（名称/阶段名/何时触发/输入说明）。缺失或损坏返回 {}。"""
    path = skill_dir(skills_root_override) / "meta.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[DeconstructSkill] meta.json 解析失败: {e}")
        return {}
    return data if isinstance(data, dict) else {}


def stage_meta(stage: str, skills_root_override=None) -> dict:
    """取某阶段的元信息（meta.json 里 stages 的一项）；没有返回 {}。"""
    for item in load_meta(skills_root_override).get("stages") or []:
        if isinstance(item, dict) and item.get("id") == stage:
            return item
    return {}


def _legacy_body(key: str, skills_root_override=None) -> str:
    """旧键正文：新根未指定时走 get_prompt 旧解析链（含 config/prompts 兼容层）。"""
    if skills_root_override is None:
        try:
            from app.core.prompt_registry import get_prompt

            return (get_prompt(key, "") or "").strip()
        except Exception as e:
            logger.warning(f"[DeconstructSkill] 旧键 {key} 读取失败: {e}")
            return ""
    return _read_body(skills_root(skills_root_override) / key / "SKILL.md")


def compose_stage_prompt(stage: str, default: str = "", skills_root_override=None) -> Tuple[str, str]:
    """组装某阶段生效的 system prompt。

    Returns:
        (text, source) —— source 为 "stage:stageN" / "legacy:<旧键>" / "builtin"

    Raises:
        DeconstructSkillError: stage 非法，或三层全空（不静默空跑）。
    """
    if stage not in STAGES:
        raise DeconstructSkillError(f"未知拆书阶段: {stage}（只支持 {STAGES}）")

    base = skill_dir(skills_root_override)
    stage_path = base / f"{stage}.md"
    stage_body = _read_body(stage_path)
    if stage_body:
        parts = [_read_body(base / "SKILL.md"), _read_body(base / "shared.md"), stage_body]
        return ("\n\n".join(p for p in parts if p), f"stage:{stage}")
    if base.exists() or stage_path.exists():
        logger.warning(
            f"[DeconstructSkill] 缺少 {stage}.md（或正文为空）：{stage_path} → 降级旧键/内置默认"
        )

    for key in STAGE_LEGACY_KEYS[stage]:
        legacy = _legacy_body(key, skills_root_override)
        if legacy:
            logger.info(f"[DeconstructSkill] {stage} 使用旧键 {key}（兼容期至 2027-06-30）")
            return (legacy, f"legacy:{key}")

    text = (default or "").strip()
    if not text:
        raise DeconstructSkillError(
            f"拆书 {stage} 无可用配置：skills/{SKILL_ID}/{stage}.md 缺失、"
            f"旧键 {STAGE_LEGACY_KEYS[stage]} 缺失、内置默认为空"
        )
    logger.warning(f"[DeconstructSkill] {stage} 降级到代码内置默认提示词")
    return (text, "builtin")


def resolve_stage_prompt(stage: str, default: str = "", skills_root_override=None) -> str:
    """取某阶段生效的 system prompt 文本（组装完成，可直接发给模型）。"""
    return compose_stage_prompt(stage, default, skills_root_override)[0]


def describe(skills_root_override=None) -> dict:
    """当前生效结构快照（诊断用）：每个阶段最终取自哪里（新结构/旧键/内置/缺失）。"""
    base = skill_dir(skills_root_override)
    meta = load_meta(skills_root_override)
    stages = {}
    for stage in STAGES:
        try:
            _text, source = compose_stage_prompt(stage, "", skills_root_override)
        except DeconstructSkillError:
            source = "missing"
        stages[stage] = {"name": STAGE_NAMES[stage], "file": f"{stage}.md", "source": source}
    return {
        "skill_id": SKILL_ID,
        "dir": str(base),
        "exists": base.exists(),
        "display_name": meta.get("display_name", ""),
        "stages": stages,
    }
