# -*- coding: utf-8 -*-
"""功能漏修复批4 单测：技能断链（C-01/C-02/C-03 后端侧）。

- C-01 brainhole_framework 入 DSH 白名单 + 内置清单；全局上下文明确
  脑洞意图带 4.13 裁剪节 + 红果工具提示，无意图不带、整份不常驻。
- C-02 ai_optimize_editor 移出白名单（已别名重定向 ai_polish_editor）；
  白名单每个 id 的 SKILL.md 必须有 name（防目录同步恒失败复发）。
- C-03 dialogue_available 真源 = 白名单。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[2]


def _catalog_ids():
    data = json.loads((REPO / "skills" / ".dsh_catalog.json").read_text(encoding="utf-8"))
    return data["ids"]


def test_brainhole_in_catalog_and_builtin_manifest():
    assert "brainhole_framework" in _catalog_ids()
    manifest = json.loads(
        (REPO / "skills" / ".builtin_manifest.json").read_text(encoding="utf-8"))
    assert "brainhole_framework" in manifest["ids"]
    assert manifest["count"] == len(manifest["ids"])


def test_ai_optimize_editor_removed_from_catalog():
    # 无 frontmatter 空壳且已被别名重定向到 ai_polish_editor，留在白名单
    # 只会让目录同步恒失败；润色走 ai_polish_editor（仍在白名单）。
    assert "ai_optimize_editor" not in _catalog_ids()
    assert "ai_polish_editor" in _catalog_ids()


def test_every_catalog_skill_has_frontmatter_name():
    """守卫：白名单每个 id 必须有 name，否则 sync 恒失败（C-02 根因）。"""
    from app.core.dsh_skill_catalog import _read_skill

    missing = []
    for sid in _catalog_ids():
        skill_md = REPO / "skills" / sid / "SKILL.md"
        if not skill_md.is_file():
            missing.append(f"{sid}: SKILL.md 不存在")
            continue
        _text, frontmatter = _read_skill(skill_md)
        if not str(frontmatter.get("name") or "").strip():
            missing.append(f"{sid}: frontmatter 缺 name")
    assert missing == []


def test_catalog_sync_succeeds_with_brainhole(tmp_path):
    """真同步一遍：brainhole 生成 brainhole-framework.md 且整体成功。"""
    from app.core.dsh_skill_catalog import sync

    ok, why = sync(None, target_dir=tmp_path / "catalog")
    assert ok, why
    assert (tmp_path / "catalog" / "brainhole-framework.md").is_file()


def test_global_brainhole_intent_loads_trimmed_413():
    from app.core.contracts import load_contracts

    block, manifest = load_contracts("", user_message="帮我写个脑洞，末世题材")
    files = [m["file"] for m in manifest]
    assert any("4.13裁剪版" in f for f in files), files
    assert "4.13" in block
    assert "get_hongguo_signal" in block
    assert "brainhole-framework" in block
    # 裁剪版不是整份合同：整份约 37KB，裁剪节应远小于它
    trimmed = next(m for m in manifest if "4.13裁剪版" in m["file"])
    assert trimmed["chars"] < 6000


def test_global_no_intent_no_domain_contract():
    from app.core.contracts import load_contracts

    _block, manifest = load_contracts("", user_message="今天天气怎么样")
    files = [m["file"] for m in manifest]
    assert not any("wangwen-cognition" in f for f in files), files


def test_scene_incubate_still_loads_full_domain():
    from app.core.contracts import load_contracts

    _block, manifest = load_contracts("incubate", user_message="写个脑洞")
    files = [m["file"] for m in manifest]
    assert "domain/wangwen-cognition.md" in files
    # 已有整份时不重复带裁剪节
    assert not any("4.13裁剪版" in f for f in files)


def test_dialogue_catalog_ids_match_whitelist():
    from app.api.skill_api import _dialogue_catalog_ids

    assert _dialogue_catalog_ids() == set(_catalog_ids())


def test_brainhole_is_product_tier():
    from app.api.skill_api import _classify_skill_category, _classify_skill_tier

    assert _classify_skill_tier("brainhole_framework", is_builtin=True) == "product"
    assert _classify_skill_category("brainhole_framework", "product") == "孵化与书名"
