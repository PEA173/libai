"""别名技能（frontmatter alias_of）：一份正文、多个 ID，读取口径统一。

- 生产读取：prompt_registry._read_skill_body（get_prompt / get_skill_body 共用）
- 详情面板：skill_curator.effective_skill_body → skill_api._effective_skill_body
- 漂移测试：test_prompt_skill_drift 直接 import 同一个 _read_skill_body

别名桩只保留 frontmatter 与一行引用说明，不再重复保存主正文；环/断链/非法 id
一律返回空串交由调用方回落到代码内置默认。
"""
from __future__ import annotations

import os
from pathlib import Path

from app.core import prompt_registry, skill_curator


def _write_skill(root: Path, skill_id: str, body: str, extra: str = "") -> Path:
    folder = root / skill_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(
        f"---\nname: {skill_id}\n{extra}---\n{body}\n",
        encoding="utf-8",
    )
    return path


def test_alias_resolves_to_target_body(tmp_path):
    root = tmp_path / "skills"
    _write_skill(root, "main", "主正文内容")
    alias = _write_skill(root, "alias", "桩文本", "alias_of: main\n")
    assert prompt_registry._read_skill_body(alias) == "主正文内容"
    assert skill_curator.effective_skill_body("alias", root) == "主正文内容"


def test_alias_cycle_and_broken_and_unsafe_are_empty(tmp_path):
    root = tmp_path / "skills"
    _write_skill(root, "a", "正文A", "alias_of: b\n")
    _write_skill(root, "b", "正文B", "alias_of: a\n")
    assert prompt_registry._read_skill_body(root / "a" / "SKILL.md") == ""

    broken = _write_skill(root, "broken", "桩", "alias_of: not_exist\n")
    assert prompt_registry._read_skill_body(broken) == ""

    unsafe = _write_skill(root, "unsafe", "桩", "alias_of: ../outside\n")
    assert prompt_registry._read_skill_body(unsafe) == ""


def test_get_prompt_cache_invalidates_when_target_changes(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    target = _write_skill(root, "main", "第一版正文")
    _write_skill(root, "alias", "桩", "alias_of: main\n")
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", root)
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", tmp_path / "prompts")
    prompt_registry._cache.clear()
    try:
        assert prompt_registry.get_prompt("alias", "FALLBACK") == "第一版正文"
        target.write_text("---\nname: main\n---\n第二版正文\n", encoding="utf-8")
        os.utime(target, (target.stat().st_atime, target.stat().st_mtime + 10))
        assert prompt_registry.get_prompt("alias", "FALLBACK") == "第二版正文"
    finally:
        prompt_registry._cache.clear()


def test_override_still_wins_over_alias(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    _write_skill(root, "main", "主正文")
    _write_skill(root, "alias", "桩", "alias_of: main\n")
    overrides = root / ".overrides"
    overrides.mkdir()
    (overrides / "alias.md").write_text(
        "---\nname: alias\n---\n我的覆盖版", encoding="utf-8"
    )
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", root)
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", tmp_path / "prompts")
    prompt_registry._cache.clear()
    try:
        assert prompt_registry.get_prompt("alias", "FALLBACK") == "我的覆盖版"
        assert skill_curator.effective_skill_body("alias", root) == "我的覆盖版"
    finally:
        prompt_registry._cache.clear()


def test_real_repo_alias_pairs_have_identical_body():
    """仓库内两组真实别名：桩与目标的生效正文必须逐字相同。"""
    repo_skills = Path(__file__).resolve().parents[2] / "skills"
    for alias_id, target_id in (
        ("humanizer_system", "humanizer_de_ai_audit"),
        ("plot_system", "plot_detail_planner"),
    ):
        alias_md = repo_skills / alias_id / "SKILL.md"
        target_md = repo_skills / target_id / "SKILL.md"
        if not alias_md.exists() or not target_md.exists():
            continue  # 非仓库环境（例如打包安装）不强制
        alias_body = prompt_registry._read_skill_body(alias_md)
        target_body = prompt_registry._read_skill_body(target_md)
        assert alias_body == target_body, f"{alias_id} 与主正文不一致"
        assert "引用" not in target_body, f"{target_id} 不应是别名桩"
