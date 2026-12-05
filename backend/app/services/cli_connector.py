"""本机外部 CLI 工具发现与技能同步服务（消融进 /api/plugins/cli/*）。

让梨白在不新增孤立域的前提下，自动发现本机已安装的外部 CLI（如 douyin-open-cli），
并将 ~/.agents/skills/<id> 配套技能一键同步到仓库 skills/ 与 DSH 精选技能目录。
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import dsh_skill_catalog

logger = logging.getLogger(__name__)


def _creationflags() -> int:
    return subprocess.CREATE_NO_WINDOW if platform.system().lower() == "windows" else 0


def _local_appdata() -> Path:
    raw = os.environ.get("LOCALAPPDATA", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Local"


def _known_cli_specs() -> List[Dict[str, Any]]:
    return [
        {
            "id": "douyin-open-cli",
            "name": "抖音开放 CLI",
            "description": "连接抖音账号，支持作品分析、投稿、评论互动与 AI 分身管理",
            "executable": "douyin-open-cli",
            "fallback_paths": [
                _local_appdata() / "douyin-open-cli" / "bin" / "douyin-open-cli.exe",
                Path.home() / ".local" / "bin" / "douyin-open-cli",
            ],
            "version_args": ["--version"],
            "skill_id": "douyin-open-cli",
        },
        {
            "id": "gh",
            "name": "GitHub CLI",
            "description": "GitHub 仓库、Issue 与 Releases 命令行工具",
            "executable": "gh",
            "fallback_paths": [
                Path(r"C:\Program Files\GitHub CLI\gh.exe"),
            ],
            "version_args": ["--version"],
            "skill_id": "",
        },
    ]


def _resolve_binary(spec: Dict[str, Any]) -> Optional[Path]:
    found = shutil.which(spec["executable"])
    if found:
        return Path(found)
    for p in spec.get("fallback_paths") or []:
        try:
            if Path(p).is_file():
                return Path(p)
        except OSError:
            continue
    return None


def _probe_version(bin_path: Path, args: List[str]) -> str:
    try:
        res = subprocess.run(
            [str(bin_path), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=3,
            creationflags=_creationflags(),
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return out[0][:120] if out else ""
    except Exception as exc:
        logger.debug("[CLIConnector] 版本探测失败 %s: %s", bin_path, exc)
        return ""


def _agent_skill_source(skill_id: str) -> Optional[Path]:
    if not skill_id:
        return None
    candidates = [
        Path.home() / ".agents" / "skills" / skill_id,
        Path.home() / ".gemini" / "config" / "skills" / skill_id,
    ]
    for c in candidates:
        try:
            if (c / "SKILL.md").is_file():
                return c
        except OSError:
            continue
    return None


def discover_local_clis() -> List[Dict[str, Any]]:
    """发现本机已安装的外部 CLI 工具与技能同步状态（仅返回真实存在的工具）。"""
    skills_dir = dsh_skill_catalog.skills_root()
    results: List[Dict[str, Any]] = []
    for spec in _known_cli_specs():
        bin_path = _resolve_binary(spec)
        if not bin_path:
            continue
        skill_id = spec.get("skill_id") or ""
        skill_synced = bool(skill_id and (skills_dir / skill_id / "SKILL.md").is_file())
        skill_source = _agent_skill_source(skill_id)
        results.append({
            "id": spec["id"],
            "name": spec["name"],
            "description": spec["description"],
            "binary_path": str(bin_path),
            "version": _probe_version(bin_path, spec.get("version_args") or ["--version"]),
            "skill_id": skill_id,
            "skill_synced": skill_synced,
            "skill_source_available": skill_source is not None,
        })
    return results


def sync_cli_skill(cli_id: str) -> Dict[str, Any]:
    """将本机外部 CLI 的配套 Skill 同步到仓库 skills/ 与 DSH 精选目录。"""
    clean_id = (cli_id or "").strip()
    spec = next((s for s in _known_cli_specs() if s["id"] == clean_id), None)
    if not spec:
        raise ValueError(f"未知的 CLI 标识：{cli_id}")
    skill_id = spec.get("skill_id") or ""
    if not skill_id:
        raise ValueError(f"{spec['name']} 没有可同步的配套 Skill")

    src_dir = _agent_skill_source(skill_id)
    if not src_dir:
        raise FileNotFoundError(f"未在本机 ~/.agents/skills/{skill_id} 找到 SKILL.md")

    dst_dir = dsh_skill_catalog.skills_root() / skill_id
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(src_dir, dst_dir, symlinks=False)

    catalog_path = dsh_skill_catalog.catalog_file()
    if catalog_path.is_file():
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
        ids = data.get("ids") if isinstance(data, dict) else None
        if isinstance(ids, list) and skill_id not in ids:
            ids.append(skill_id)
            catalog_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ok, detail = dsh_skill_catalog.sync_from_settings(force=True)
    return {
        "cli_id": clean_id,
        "skill_id": skill_id,
        "synced_path": str(dst_dir),
        "dsh_catalog_synced": ok,
        "detail": detail,
    }
