"""P2-1 合同热重载：改完即生效、identity 关不掉、领域按场景。"""
import os
import time

from app.core import contracts


def _seed(tmp_path):
    (tmp_path / "identity.md").write_text("底层规则 v1", encoding="utf-8")
    (tmp_path / "author-work.md").write_text("作者作品", encoding="utf-8")
    (tmp_path / "memory-index.md").write_text("记忆索引", encoding="utf-8")
    domain = tmp_path / "domain"
    domain.mkdir()
    (domain / "wangwen-cognition.md").write_text("网文认知", encoding="utf-8")
    persona = tmp_path / "persona"
    persona.mkdir()
    (persona / "identity-core.md").write_text(
        "# 人格底色\n梨白的同路人\n\n## 硬边界（任何场景恒适用）\n"
        "作者拍板\n", encoding="utf-8")
    (persona / "mao-method.md").write_text(
        "# 方法\n\n## 硬边界（任何场景恒适用）\n方法不注入作品内容\n\n"
        "## 五种思想方法\n调查研究先行\n\n## 表达文风\n大白话\n", encoding="utf-8")
    return tmp_path


def test_hot_reload_without_restart(tmp_path):
    root = _seed(tmp_path)
    block, manifest = contracts.load_contracts("novel", base_dir=root)
    assert "底层规则 v1" in block
    assert [m["file"] for m in manifest][0] == "identity.md"
    time.sleep(0.02)
    (root / "identity.md").write_text("底层规则 v2", encoding="utf-8")
    os.utime(root / "identity.md", (time.time() + 2, time.time() + 2))
    block, _ = contracts.load_contracts("novel", base_dir=root)
    assert "底层规则 v2" in block and "v1" not in block


def test_identity_cannot_be_disabled(tmp_path, monkeypatch):
    root = _seed(tmp_path)
    monkeypatch.setenv("LZH_CONTRACTS", "0")
    block, manifest = contracts.load_contracts("novel", base_dir=root)
    assert "底层规则" in block
    # identity 与人格底色身份层同为系统底层，关不掉
    assert [m["file"] for m in manifest] == [
        "identity.md", "persona/identity-core.md·硬边界"]
    assert all(m["removable"] is False for m in manifest)
    assert "作者拍板" in block and "梨白的同路人" not in block


def test_domain_only_by_scene(tmp_path):
    root = _seed(tmp_path)
    block, manifest = contracts.load_contracts("chat", base_dir=root)
    assert "网文认知" not in block
    block, manifest = contracts.load_contracts("ranking", base_dir=root)
    assert "网文认知" in block
    assert any(m["file"] == "domain/wangwen-cognition.md" for m in manifest)


def test_include_domain_false_keeps_base_contracts(tmp_path):
    """熔炼轮：领域合同由裁剪版承担，通用注入只带基础合同不重复整份。"""
    root = _seed(tmp_path)
    block, manifest = contracts.load_contracts(
        "incubate", base_dir=root, include_domain=False)
    assert "网文认知" not in block
    assert [m["file"] for m in manifest] == [
        "identity.md", "persona/identity-core.md",
        "author-work.md", "memory-index.md", "persona/mao-method.md·硬边界+文风（方法按需）"]
    # 非熔炼同场景仍整份注入
    block, manifest = contracts.load_contracts("incubate", base_dir=root)
    assert "网文认知" in block


def test_persona_method_full_for_judgment_boundary_only_for_prose(tmp_path):
    """人设方法：判断/规划场景全量，正文场景只带硬边界（不串味）。"""
    root = _seed(tmp_path)
    for scene in ("ranking", "incubate", "general", ""):
        # 无判断意图：只带硬边界+文风，方法按需（上下文瘦身）
        block, manifest = contracts.load_contracts(scene, base_dir=root)
        assert "调查研究先行" not in block and "方法不注入作品内容" in block
        assert "大白话" in block
        # 判断意图：方法全量
        block, manifest = contracts.load_contracts(
            scene, base_dir=root, user_message="这个方案怎么办")
        assert "调查研究先行" in block
        assert any(m["file"] == "persona/mao-method.md" for m in manifest)
    for scene in ("novel", "prose", "chapter"):
        block, manifest = contracts.load_contracts(scene, base_dir=root)
        assert "方法不注入作品内容" in block
        assert "调查研究先行" not in block
        assert any(m["file"] == "persona/mao-method.md·硬边界"
                   for m in manifest)


def test_identity_core_locked_all_scenes(tmp_path, monkeypatch):
    """人格底色：全场景恒加载不可关；正文只带硬边界，判断场景全量。"""
    root = _seed(tmp_path)
    for scene in ("ranking", "incubate", "general", ""):
        block, manifest = contracts.load_contracts(scene, base_dir=root)
        assert "梨白的同路人" in block
        entry = next(m for m in manifest
                     if m["file"] == "persona/identity-core.md")
        assert entry["removable"] is False
        # 底色排在方法层之前（根在枝前）
        files = [m["file"] for m in manifest]
        assert files.index("persona/identity-core.md") < next(
            i for i, f in enumerate(files) if f.startswith("persona/mao-method.md"))
    for scene in ("novel", "prose", "chapter"):
        block, manifest = contracts.load_contracts(scene, base_dir=root)
        assert "作者拍板" in block and "梨白的同路人" not in block
        entry = next(m for m in manifest
                     if m["file"] == "persona/identity-core.md·硬边界")
        assert entry["removable"] is False
    monkeypatch.setenv("LZH_CONTRACTS", "0")
    block, manifest = contracts.load_contracts("general", base_dir=root)
    assert "梨白的同路人" in block
    assert "调查研究先行" not in block  # 方法层可关，底色不可关
