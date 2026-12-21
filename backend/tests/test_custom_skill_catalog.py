"""自定义技能入对话目录：用户自写技能与内置精选同口径进 .dsh_catalog。"""
from __future__ import annotations

import json
from pathlib import Path

from app.core import dsh_skill_catalog


def _skill(root: Path, sid: str, name: str, typ: str = "custom", extra: str = "") -> None:
    d = root / sid
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: 触发词甲乙丙时使用\ntype: {typ}\n"
        f"keywords:\n  - 甲乙丙\n{extra}---\n正文-{sid}\n",
        encoding="utf-8",
    )


def _setup(tmp_path: Path):
    root = tmp_path / "skills"
    root.mkdir()
    (root / ".builtin_manifest.json").write_text(
        json.dumps({"ids": ["builtin_one", "internal_template"]}), encoding="utf-8"
    )
    _skill(root, "builtin_one", "builtin_one", "builtin")
    _skill(root, "internal_template", "internal_template", "builtin")
    _skill(root, "my_custom_skill", "my_custom_skill")
    _skill(root, "我的技能", "我的技能")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"ids": ["builtin_one"]}), encoding="utf-8")
    return root, catalog, tmp_path / "out"


def test_自定义技能自动入对话目录(tmp_path):
    root, catalog, out = _setup(tmp_path)
    ok, why = dsh_skill_catalog.sync(None, skills_dir=root, target_dir=out, catalog_path=catalog)
    assert ok, why
    names = {p.name for p in out.iterdir()}
    assert "builtin-one.md" in names
    assert "my-custom-skill.md" in names, "自定义技能没进对话目录"
    # 纯中文名生成确定性合法名，不丢技能
    assert any(n.startswith("custom-skill-") for n in names)
    # 内部模板不在清单也不因自定义发现被暴露
    assert "internal-template.md" not in names
    text = (out / "my-custom-skill.md").read_text(encoding="utf-8")
    assert "甲乙丙" in text and "正文-my_custom_skill" in text


def test_自定义技能启停与内置同口径(tmp_path):
    root, catalog, out = _setup(tmp_path)
    ok, why = dsh_skill_catalog.sync(
        ["builtin_one"], skills_dir=root, target_dir=out, catalog_path=catalog
    )
    assert ok, why
    assert not (out / "my-custom-skill.md").exists(), "未启用自定义技能不应挂载"
    ok, why = dsh_skill_catalog.sync(
        ["my_custom_skill"], skills_dir=root, target_dir=out, catalog_path=catalog
    )
    assert ok, why
    assert (out / "my-custom-skill.md").is_file()
    assert not (out / "builtin-one.md").exists()


def test_清单缺失时只认type_custom(tmp_path):
    root, catalog, out = _setup(tmp_path)
    (root / ".builtin_manifest.json").unlink()
    found = dsh_skill_catalog.discover_custom_skill_ids(root)
    assert "my_custom_skill" in found and "我的技能" in found
    assert "builtin_one" not in found and "internal_template" not in found


def test_缺frontmatter自定义技能补齐不丢(tmp_path):
    root, catalog, out = _setup(tmp_path)
    d = root / "bare_skill"
    d.mkdir()
    (d / "SKILL.md").write_text("# 裸技能\n触发词甲乙丙时按此做。\n", encoding="utf-8")
    ok, why = dsh_skill_catalog.sync(None, skills_dir=root, target_dir=out, catalog_path=catalog)
    assert ok, why
    text = (out / "bare-skill.md").read_text(encoding="utf-8")
    assert "name: bare-skill" in text and "description:" in text
    assert "触发词甲乙丙时按此做" in text
