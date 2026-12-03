"""
skill_auditor.py — 本地静态技能体检与触发词重叠检测（消融进 /api/ai-caps/*）

特性：
- 纯本地确定性检查，零 Docker / 云端模型依赖，毫秒级执行；
- 扫描项目 skills/ 与 backend/config/skills/ 下所有 SKILL.md；
- 检查项：
  1. Frontmatter 元数据完整性（name / description 是否缺失或过长）；
  2. 正文质量（是否过短/空白、相对引用文件是否缺失）；
  3. 安全红线（是否含疑似密钥/私钥）；
  4. 多技能触发词重叠提示（避免装多技能后互相抢触发）。
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = _BACKEND_DIR.parent

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("github_pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("github_classic", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("api_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{32,}\b")),
]

_STOP_WORDS = {
    "the", "and", "for", "with", "when", "user", "asks", "use", "this", "skill",
    "that", "from", "into", "help", "task", "tool", "mode", "using", "about",
    "用于", "使用", "技能", "进行", "或者", "以及", "一个", "需要", "帮助", "支持", "提供",
}

_REF_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    text = raw.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end_idx = -1
    for i in range(1, min(len(lines), 80)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return {}, text
    meta: dict[str, str] = {}
    for ln in lines[1:end_idx]:
        if ":" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split(":", 1)
            k = k.strip().lower()
            v = v.strip().strip("\"'")
            if k and k not in meta:
                meta[k] = v
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def _extract_trigger_tokens(description: str) -> set[str]:
    if not description:
        return set()
    en_tokens = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", description)}
    zh_tokens: set[str] = set()
    try:
        import jieba  # type: ignore
        for seg in jieba.cut(description):
            s = seg.strip()
            if len(s) >= 2 and re.fullmatch(r"[\u4e00-\u9fff]+", s):
                zh_tokens.add(s)
    except Exception:
        zh_tokens = set(re.findall(r"[\u4e00-\u9fff]{2,6}", description))
    # 顺手保留中文 4 字组合（如「竞品分析」被切为「竞品」「分析」时也能保留复合词）
    for chunk in re.findall(r"[\u4e00-\u9fff]{4,}", description):
        if len(chunk) <= 6:
            zh_tokens.add(chunk)
    tokens = (en_tokens | zh_tokens) - _STOP_WORDS
    return {t for t in tokens if len(t) >= 2}


def audit_skills(skill_dirs: list[Path] | None = None) -> dict[str, Any]:
    roots = skill_dirs if skill_dirs is not None else [
        _REPO_ROOT / "skills",
        _BACKEND_DIR / "config" / "skills",
    ]
    skill_files: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("SKILL.md")):
            # 跳过内部派生目录
            if ".dsh_catalog" in p.parts or "node_modules" in p.parts:
                continue
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                skill_files.append(p)

    results: list[dict[str, Any]] = []
    token_owners: dict[str, list[str]] = defaultdict(list)

    for sf in skill_files:
        rel = sf.relative_to(_REPO_ROOT).as_posix() if sf.is_relative_to(_REPO_ROOT) else str(sf)
        issues: list[dict[str, str]] = []
        try:
            raw = sf.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            results.append({
                "id": sf.parent.name,
                "path": rel,
                "status": "error",
                "issues": [{"severity": "error", "code": "read_failed", "message": str(exc)}],
            })
            continue

        meta, body = _parse_frontmatter(raw)
        skill_id = meta.get("name") or sf.parent.name
        desc = meta.get("description", "")

        if not meta:
            issues.append({"severity": "warning", "code": "missing_frontmatter", "message": "缺少 YAML frontmatter 元数据头"})
        if not meta.get("name"):
            issues.append({"severity": "warning", "code": "missing_name", "message": "frontmatter 缺少 name 字段"})
        if not desc:
            issues.append({"severity": "error", "code": "missing_description", "message": "frontmatter 缺少 description（影响触发路由）"})
        elif len(desc) > 500:
            issues.append({"severity": "warning", "code": "description_too_long", "message": f"description 过长（{len(desc)} 字符，建议 <=500）"})

        if len(body) < 20:
            issues.append({"severity": "error", "code": "empty_body", "message": "SKILL.md 正文内容为空或过短"})

        # 检查本地相对文件引用是否缺失
        for m in _REF_LINK_RE.finditer(body):
            href = m.group(1).strip().split("#")[0]
            if not href or href.startswith(("http://", "https://", "mailto:", "/")):
                continue
            ref_path = (sf.parent / href).resolve()
            if not ref_path.exists():
                issues.append({
                    "severity": "warning",
                    "code": "broken_reference",
                    "message": f"引用文件不存在: {href}",
                })

        # 密钥安全扫描
        for label, pat in _SECRET_PATTERNS:
            if pat.search(raw):
                issues.append({
                    "severity": "error",
                    "code": f"secret_{label}",
                    "message": f"检测到疑似敏感密钥模式 ({label})",
                })

        for tok in _extract_trigger_tokens(desc):
            token_owners[tok].append(skill_id)

        has_error = any(i["severity"] == "error" for i in issues)
        has_warn = any(i["severity"] == "warning" for i in issues)
        results.append({
            "id": skill_id,
            "path": rel,
            "description_len": len(desc),
            "body_len": len(body),
            "status": "error" if has_error else ("warning" if has_warn else "ok"),
            "issues": issues,
        })

    # 触发词重叠报告（仅报告被 2~6 个技能共享的具体触发词，过滤过于泛化的词）
    overlaps = [
        {"keyword": kw, "skills": sorted(set(owners)), "count": len(set(owners))}
        for kw, owners in token_owners.items()
        if 2 <= len(set(owners)) <= 6
    ]
    overlaps.sort(key=lambda x: (-x["count"], x["keyword"]))

    summary = {
        "total": len(results),
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "warning": sum(1 for r in results if r["status"] == "warning"),
        "error": sum(1 for r in results if r["status"] == "error"),
        "overlap_keywords": len(overlaps),
    }
    return {
        "summary": summary,
        "skills": results,
        "overlaps": overlaps[:50],
    }
