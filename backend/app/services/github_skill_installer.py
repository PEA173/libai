"""
github_skill_installer.py — Agent 一句话从 GitHub 自装开源 Skill（SKILL.md + references/*.md）

安全边界：
1. 仅允许 github.com 仓库地址（防 SSRF），不依赖本机 git 命令，走 codeload ZIP 下载；
2. 限制单包 <= 10MB，严格拦截路径穿透（..）、绝对路径与符号链接；
3. 复用 skill_api._validate_script_compliance 做脚本合规扫描；
4. 仅落盘为本地自定义技能（skills/<skill_id>/SKILL.md + references/*.md），严禁覆盖系统内置技能；
5. 安装后刷新缓存并写入脱敏审计日志，Agent 下一轮即可直接调用 skill_load 使用。
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

MAX_GITHUB_SKILL_ZIP_BYTES = 10 * 1024 * 1024
MAX_EXTRACTED_FILES = 24
MAX_EXTRACTED_TEXT_BYTES = 2 * 1024 * 1024
ALLOWED_AUX_EXTS = {".md", ".txt", ".json", ".yaml", ".yml"}
ALLOWED_AUX_DIRS = {"references", "reference", "examples", "resources", "prompts"}

_GITHUB_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/"
    r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)"
    r"(?:\.git)?(?:/tree/(?P<branch>[A-Za-z0-9_.-]+)(?:/(?P<subpath>[^\s?#]+))?)?/?$"
)
_OWNER_REPO_RE = re.compile(r"^(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)$")


def parse_github_skill_url(repo_url: str) -> Optional[Tuple[str, str, str, str]]:
    """解析 GitHub 仓库链接，返回 (owner, repo, branch, subpath) 或 None。"""
    raw = str(repo_url or "").strip().strip("`'\"<>()[]（）")
    if not raw:
        return None
    m = _GITHUB_URL_RE.match(raw)
    if m:
        return (
            m.group("owner"),
            m.group("repo"),
            m.group("branch") or "HEAD",
            (m.group("subpath") or "").strip("/"),
        )
    m2 = _OWNER_REPO_RE.match(raw)
    if m2:
        return (m2.group("owner"), m2.group("repo"), "HEAD", "")
    return None


def _sanitize_skill_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(raw or "").strip()).strip("_-")
    if not cleaned:
        cleaned = "github_skill"
    return cleaned[:64]


def _ensure_custom_frontmatter(content: str, skill_id: str, repo_slug: str) -> str:
    """确保落盘的 SKILL.md 带有 type: custom 与来源标记，便于技能中心识别与管理。"""
    stripped = content.lstrip("\ufeff")
    if stripped.startswith("---"):
        parts = stripped.split("---", 2)
        if len(parts) == 3:
            fm = parts[1]
            body = parts[2]
            if not re.search(r"(?m)^type\s*:", fm):
                fm = fm.rstrip() + "\ntype: custom\n"
            if not re.search(r"(?m)^source\s*:", fm):
                fm = fm.rstrip() + f"\nsource: github:{repo_slug}\n"
            return f"---{fm}---{body}"
    return (
        f"---\n"
        f"name: {skill_id}\n"
        f"type: custom\n"
        f"source: github:{repo_slug}\n"
        f"---\n\n"
        f"{stripped}"
    )


def _extract_skill_from_zip_bytes(
    raw_zip: bytes,
    repo_slug: str,
    *,
    skill_id_override: str = "",
    subpath: str = "",
    force: bool = False,
    skills_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """从 ZIP 字节流校验并安装 SKILL.md 与配套 references 文档。"""
    if len(raw_zip) > MAX_GITHUB_SKILL_ZIP_BYTES:
        return {
            "success": False,
            "message": f"技能仓库压缩包超过 10MB 上限（当前 {len(raw_zip) / 1024 / 1024:.1f}MB）",
        }

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile:
        return {"success": False, "message": "下载的仓库压缩包无效，请检查仓库是否公开可访问"}

    # 1. 安全遍历：拦截路径穿透与符号链接，寻找 SKILL.md
    skill_md_candidates: List[str] = []
    entries: List[zipfile.ZipInfo] = []
    for info in zf.infolist():
        name = info.filename
        if ".." in name or name.startswith("/") or "\\" in name:
            return {"success": False, "message": f"压缩包包含非法路径：{name}"}
        if (info.external_attr & 0xA0000000) == 0xA0000000:
            return {"success": False, "message": f"压缩包包含不安全的符号链接：{name}"}
        if info.is_dir():
            continue
        entries.append(info)
        parts = name.split("/")
        # GitHub codeload zip 顶层固定带一层 <repo>-<ref>/ 前缀
        rel = "/".join(parts[1:]) if len(parts) > 1 else name
        if subpath and not rel.lower().startswith(subpath.lower().rstrip("/") + "/") and rel.lower() != subpath.lower():
            continue
        if parts[-1].lower() == "skill.md":
            skill_md_candidates.append(name)

    if not skill_md_candidates:
        return {
            "success": False,
            "message": f"仓库 {repo_slug} 中未找到 SKILL.md，无法作为技能安装",
        }

    # 选路径最浅的 SKILL.md 作为主入口
    skill_md_candidates.sort(key=lambda p: (p.count("/"), len(p)))
    skill_md_zip_path = skill_md_candidates[0]
    skill_root_prefix = skill_md_zip_path.rsplit("/", 1)[0] + "/" if "/" in skill_md_zip_path else ""

    try:
        skill_content = zf.read(skill_md_zip_path).decode("utf-8", errors="replace")
    except Exception as exc:
        return {"success": False, "message": f"读取 SKILL.md 失败：{exc}"}

    # 2. 复用 skill_api 脚本合规扫描
    from app.api.skill_api import _validate_script_compliance, _skills_root
    is_safe, unsafe_reason = _validate_script_compliance(skill_content)
    if not is_safe:
        return {
            "success": False,
            "message": f"SKILL.md 未通过安全合规审查：{unsafe_reason}",
        }

    # 3. 确定技能 ID（优先显式指定 → frontmatter name → 仓库名）
    fm_name = re.search(r"(?m)^name\s*:\s*([^\r\n#]+)", skill_content)
    default_id = repo_slug.split("/")[-1]
    raw_id = (
        skill_id_override.strip()
        if skill_id_override and skill_id_override.strip()
        else (fm_name.group(1).strip().strip("'\"") if fm_name else default_id)
    )
    skill_id = _sanitize_skill_id(raw_id)

    target_root = skills_dir or _skills_root()
    from app.core.skill_curator import is_builtin_skill
    if is_builtin_skill(skill_id, target_root):
        skill_id = _sanitize_skill_id(f"gh_{repo_slug.split('/')[-1]}")
        if is_builtin_skill(skill_id, target_root):
            return {
                "success": False,
                "message": f"技能标识 '{skill_id}' 与系统内置技能冲突，请指定其他名称",
            }

    dest_dir = target_root / skill_id
    if (dest_dir / "SKILL.md").is_file() and not force:
        return {
            "success": False,
            "already_exists": True,
            "skill_id": skill_id,
            "message": f"自定义技能 '{skill_id}' 已存在；如需覆盖更新请指定 force=true",
        }

    # 4. 收集同级 references / examples / resources 下的文本参考文件
    aux_files: List[Tuple[str, bytes]] = []
    total_text_bytes = len(skill_content.encode("utf-8"))
    for info in entries:
        if info.filename == skill_md_zip_path:
            continue
        if skill_root_prefix and not info.filename.startswith(skill_root_prefix):
            continue
        rel = info.filename[len(skill_root_prefix):]
        rel_parts = rel.split("/")
        if len(rel_parts) < 2 or rel_parts[0].lower() not in ALLOWED_AUX_DIRS:
            continue
        ext = Path(rel).suffix.lower()
        if ext not in ALLOWED_AUX_EXTS:
            continue
        if len(aux_files) >= MAX_EXTRACTED_FILES:
            break
        data = zf.read(info.filename)
        if total_text_bytes + len(data) > MAX_EXTRACTED_TEXT_BYTES:
            break
        aux_text = data.decode("utf-8", errors="replace")
        aux_safe, aux_reason = _validate_script_compliance(aux_text)
        if not aux_safe:
            logger.warning("[GitHubSkillInstaller] 跳过不安全参考文件 %s: %s", rel, aux_reason)
            continue
        total_text_bytes += len(data)
        aux_files.append((rel, aux_text.encode("utf-8")))

    # 5. 落盘写入
    dest_dir.mkdir(parents=True, exist_ok=True)
    final_skill_md = _ensure_custom_frontmatter(skill_content, skill_id, repo_slug)
    (dest_dir / "SKILL.md").write_text(final_skill_md, encoding="utf-8")
    files_written = ["SKILL.md"]

    for rel, content_bytes in aux_files:
        out_path = (dest_dir / rel).resolve()
        if dest_dir.resolve() not in out_path.parents:
            continue
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(content_bytes)
        files_written.append(rel)

    # 6. 刷新缓存并记录审计
    try:
        from app.core.prompt_loader import invalidate_prompt_cache
        invalidate_prompt_cache()
    except Exception as exc:
        logger.debug("[GitHubSkillInstaller] 刷新提示词缓存跳过: %s", exc)

    try:
        from app.core.workbench_contract import append_audit_event
        append_audit_event(
            "skill.install_github",
            actor="agent",
            scope="skills",
            detail={"skill_id": skill_id, "repo": repo_slug, "files": len(files_written)},
        )
    except Exception as exc:
        logger.debug("[GitHubSkillInstaller] 写入审计跳过: %s", exc)

    return {
        "success": True,
        "skill_id": skill_id,
        "repo": repo_slug,
        "files_written": files_written,
        "message": f"已成功安装开源技能「{skill_id}」（共写入 {len(files_written)} 个文件），现已生效并可在对话中直接调用。",
    }


async def install_skill_from_github(
    repo_url: str,
    *,
    skill_id: str = "",
    force: bool = False,
    skills_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """从 GitHub 仓库下载并安装 SKILL.md 技能包到用户自定义技能目录。"""
    parsed = parse_github_skill_url(repo_url)
    if not parsed:
        return {
            "success": False,
            "message": "无效的 GitHub 仓库链接，请提供类似 https://github.com/owner/repo 的地址",
        }

    owner, repo, branch, subpath = parsed
    repo_slug = f"{owner}/{repo}"
    candidate_refs = [branch] if branch != "HEAD" else ["HEAD", "main", "master"]
    last_err = ""
    raw_zip: Optional[bytes] = None

    async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as client:
        for ref in candidate_refs:
            url = f"https://codeload.github.com/{owner}/{repo}/zip/{ref}"
            try:
                resp = await client.get(url, headers={"User-Agent": "libai-skill-installer"})
                if resp.status_code == 200 and resp.content:
                    raw_zip = resp.content
                    break
                last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)

    if not raw_zip:
        return {
            "success": False,
            "message": f"拉取 GitHub 仓库 {repo_slug} 失败（{last_err or '网络不可达'}），请检查网络连接或仓库是否公开",
        }

    return _extract_skill_from_zip_bytes(
        raw_zip,
        repo_slug,
        skill_id_override=skill_id,
        subpath=subpath,
        force=force,
        skills_dir=skills_dir,
    )
