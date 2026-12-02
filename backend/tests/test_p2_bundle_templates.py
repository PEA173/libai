# -*- coding: utf-8 -*-
"""P2 批 B 回归：可选 bundle 的声明必须住在仓库模板里。

背景（2026-11-12 实锤）：手改运行时 ``DSH_HOME/profiles/*/package.json`` 加 bundles，
下一次 spawn 会被 ``materialize_tier_profile`` 用模板渲染值整份覆盖 —— 配置看着装上了，
其实一跑就没。所以「全装」的唯一可信落点是模板；本文件把这条钉死。

分权（用户拍板）：能力只进完全档 lzh-brain-full 与工作台 lzh-app，
只读档 lzh-brain / lzh-brain-rw 保持最小工具面不动。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from app.core import dsh_profile, fs_links

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "dsh" / "lzh-plugin"

FULL_ONLY = frozenset({
    "@deepseek-ai/dsh-experimental-terminal-bundle",
})
SHARED = frozenset({
    "@deepseek-ai/dsh-experimental-session-search",
    "@deepseek-ai/dsh-experimental-tool-worktree",
})
P2_ALL = SHARED | FULL_ONLY


def _bundles(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data["dsh"]["profile"]["bundles"])


def test_full_tier_template_declares_all_installed_p2_bundles():
    bundles = _bundles(PLUGIN / "profile-brain-full" / "package.json")
    assert P2_ALL <= set(bundles), "完全档模板漏了 P2 已安装 bundle"
    assert len(bundles) == len(set(bundles)), "bundles 不许重复声明"


def test_app_template_declares_session_and_worktree():
    bundles = _bundles(PLUGIN / "profile" / "package.json")
    assert SHARED <= set(bundles), "工作台模板漏了 session-search / worktree"


def test_read_only_templates_stay_minimal():
    for name in ("profile-brain", "profile-brain-rw"):
        bundles = _bundles(PLUGIN / name / "package.json")
        assert not (P2_ALL & set(bundles)), f"{name} 不该装 P2 扩展能力"


def test_render_profile_package_preserves_bundles():
    text = (PLUGIN / "profile-brain-full" / "package.json").read_text(encoding="utf-8")
    rendered = dsh_profile.render_profile_package(text)
    assert "__REPO__" not in rendered
    data = json.loads(rendered)
    assert P2_ALL <= set(data["dsh"]["profile"]["bundles"])


def test_materialize_writes_bundles_and_is_idempotent(tmp_path):
    """真正走一次受管落盘：模板里的 bundles 必须出现在运行时 package.json。"""
    home = tmp_path / "dsh-home"
    ok, why = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=home)
    assert ok, why
    pkg = home / "profiles" / "lzh-brain-full" / "package.json"
    assert P2_ALL <= set(_bundles(pkg))
    first = pkg.read_bytes()

    ok2, why2 = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=home)
    assert ok2, why2
    assert pkg.read_bytes() == first, "第二次落盘必须幂等（一个字节都不许变）"


def test_full_tier_registers_full_ask_permission_preset():
    """完全档 = danger-full-access + ask；内核默认预设表没有这一组合，
    derive() 会返回 custom 并抛错（spawn 报 1 entry did not activate）。
    补的预设只用于命名，不能改动任何实际沙箱/审批值。"""
    text = (PLUGIN / "profile-brain-full" / "cordis.patch.yml").read_text(encoding="utf-8")
    docs = yaml.safe_load(text)
    entry = next(
        (d for d in docs if isinstance(d, dict) and d.get("id") == "permission"),
        None,
    )
    assert entry is not None, "完全档模板缺 permission 预设声明"
    presets = entry["config"]["presets"]
    assert {"read-only", "workspace-write", "danger-full-access"} <= set(presets)
    assert presets["full-ask"]["sandbox"] == "danger-full-access"
    assert presets["full-ask"]["approval"] == "ask", "不许把完全档悄悄改成 never"
    assert presets["danger-full-access"]["approval"] == "never", "原预设语义不许动"


def test_link_failure_reports_reason_without_decode_crash(tmp_path, monkeypatch):
    """中文 Windows 的 mklink 输出不是 UTF-8：失败路径要给人话原因，不能抛解码异常。"""
    class FakeCompleted:
        returncode = 1
        stdout = ""
        stderr = "mklink 失败：目录已存在"

    monkeypatch.setattr(
        fs_links.subprocess, "run", lambda *args, **kwargs: FakeCompleted()
    )
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    ok, why = fs_links.ensure_dir_link(link, target)
    assert ok is False
    assert "mklink" in why and "失败" in why
