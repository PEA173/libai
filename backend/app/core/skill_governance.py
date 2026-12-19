"""P2-2 技能治理层。

技能元数据补触发条件与 allowed-tools（SKILL.md frontmatter 新增
`triggers` / `allowed_tools`，逗号或列表写法均可）；旧技能无此字段
= 未声明，明示标注、不默认全开也不默认全关。
- 作者技能与内部模板分类分离（agent_visible/source），不再混排；
- 本地静态体检 + 触发词重叠检测，消融进 /api/ai-caps/skills/health；
- 门禁按 allowed-tools 收窄：技能声明外的工具调用拒绝并审计。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


def skills_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "skills"


def _parse_list(value: str) -> list[str]:
    value = value.strip().strip("[]")
    if not value:
        return []
    return [v.strip().strip("'\"") for v in re.split(r"[,，、]", value) if v.strip()]


def parse_frontmatter(text: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if not text.startswith("---"):
        return meta
    end = text.find("\n---", 3)
    if end < 0:
        return meta
    current_key = ""
    for line in text[3:end].splitlines():
        stripped = line.strip()
        if stripped.startswith("- ") and current_key:
            meta.setdefault(current_key, [])
            if isinstance(meta[current_key], list):
                meta[current_key].append(stripped[2:].strip().strip("'\""))
            continue
        if ":" in line and not line.startswith((" ", "\t")):
            key, _, value = line.partition(":")
            current_key = key.strip()
            value = value.strip()
            if current_key in ("triggers", "allowed_tools", "keywords"):
                meta[current_key] = _parse_list(value)
            elif value.lower() in ("true", "false"):
                meta[current_key] = value.lower() == "true"
            else:
                meta[current_key] = value
    return meta


def classify(meta: dict[str, Any]) -> str:
    """作者技能 vs 内部模板：agent_visible=False 或内部系统类为 internal。"""
    if meta.get("agent_visible") is False:
        return "internal"
    name = str(meta.get("name") or "")
    if name.endswith("_system") or name.startswith("agent_"):
        return "internal"
    return "author"


def scan_skills(base_dir: Optional[str | Path] = None) -> list[dict[str, Any]]:
    root = Path(base_dir) if base_dir else skills_dir()
    skills: list[dict[str, Any]] = []
    if not root.is_dir():
        return skills
    for skill_md in sorted(root.glob("*/SKILL.md")):
        try:
            text = skill_md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        meta = parse_frontmatter(text)
        meta.setdefault("name", skill_md.parent.name)
        meta["path"] = str(skill_md.relative_to(root))
        meta["category"] = classify(meta)
        meta.setdefault("triggers", [])
        meta.setdefault("allowed_tools", None)  # None = 未声明
        skills.append(meta)
    return skills


def health_report(
    base_dir: Optional[str | Path] = None,
    known_tools: Optional[set[str]] = None,
) -> dict[str, Any]:
    skills = scan_skills(base_dir)
    issues: list[dict[str, Any]] = []
    trigger_owners: dict[str, list[str]] = {}
    for skill in skills:
        name = str(skill.get("name") or "")
        if not str(skill.get("description") or "").strip():
            issues.append({"skill": name, "issue": "missing_description"})
        if skill.get("category") == "author" and not skill.get("triggers"):
            issues.append({"skill": name, "issue": "missing_triggers"})
        if skill.get("allowed_tools") is None:
            issues.append({"skill": name, "issue": "allowed_tools_undeclared"})
        elif known_tools is not None:
            for tool in skill["allowed_tools"]:
                if tool not in known_tools:
                    issues.append({
                        "skill": name, "issue": "allowed_tool_unknown", "tool": tool,
                    })
        for trigger in skill.get("triggers") or []:
            trigger_owners.setdefault(str(trigger), []).append(name)
    overlaps = [
        {"trigger": trigger, "skills": owners}
        for trigger, owners in sorted(trigger_owners.items())
        if len(owners) > 1
    ]
    return {
        "total": len(skills),
        "author": [s["name"] for s in skills if s["category"] == "author"],
        "internal": [s["name"] for s in skills if s["category"] == "internal"],
        "issues": issues,
        "trigger_overlaps": overlaps,
    }


def check_tool_allowed(
    skill_name: str,
    tool_name: str,
    *,
    base_dir: Optional[str | Path] = None,
) -> tuple[bool, str]:
    """门禁收窄：声明了 allowed_tools 的技能，声明外工具拒绝并审计。

    未声明 = 不收窄但审计标注（逐步补元数据，不一刀切误伤存量技能）。
    """
    for skill in scan_skills(base_dir):
        if str(skill.get("name") or "") != skill_name:
            continue
        allowed = skill.get("allowed_tools")
        if allowed is None:
            _audit("skill_tool_undeclared", skill_name, tool_name)
            return True, "allowed_tools 未声明，未收窄（已审计标注）"
        if tool_name in allowed:
            return True, ""
        _audit("skill_tool_denied", skill_name, tool_name)
        return False, f"技能 {skill_name} 未声明工具 {tool_name}，按 allowed-tools 拒绝"
    return True, ""


def _audit(event_type: str, skill_name: str, tool_name: str) -> None:
    try:
        from app.core import agent_events

        agent_events.record(
            event_type, result={"skill": skill_name, "tool": tool_name})
    except Exception:  # noqa: BLE001
        pass
