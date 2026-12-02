"""T-073：SandboxConfine.available() 不许撒谎。

判据只有一条：node 能不能真的 import ACL 模块（runner 就是这样加载它的）。
只看"node 在 + 脚本文件在"会撒谎——本机 DSH 桌面版把该包打进 resources/app.asar，
路径拼得出来却 import 不了，实际执行必然 returncode=126（ERR_MODULE_NOT_FOUND）。

三个用例都用 monkeypatch 把 DSH_ROOT 指到临时目录：
- 模块不存在          → available() False + 可读原因；capabilities() 不许宣称受限世界可用
- 文件在但 import 不了 → 仍然 False（证明判定不是"看文件存不存在"）
- 模块可 import        → 走 True 分支（只验证解析/判定逻辑，不声称 ACL 真能起受限进程）
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.core import capability_seams
from app.core.capability_seams import SandboxConfine

ACL_TAIL = ("node_modules", "@deepseek-ai", "dsh-sandbox-windows-acl", "lib", "index.js")
_FAKE_MODULE = "export const AclSandbox = class {};\nexport const workspaceWriteSid = () => '';\n"


@pytest.fixture(autouse=True)
def isolated_acl_resolution(monkeypatch, tmp_path):
    """解析只看临时目录：不依赖本机 DSH 安装现状，也不复用上次的探针缓存。"""
    monkeypatch.delenv("DSH_CLI_ENTRY", raising=False)
    monkeypatch.setenv("DSH_ROOT", str(tmp_path / "no-such-dsh-root"))
    capability_seams.reset_acl_probe_cache()
    yield
    capability_seams.reset_acl_probe_cache()


def _plant_module(root: Path, body: str = _FAKE_MODULE) -> Path:
    module = root.joinpath(*ACL_TAIL)
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(body, encoding="utf-8")
    return module


def test_missing_module_reports_unavailable_with_readable_reason():
    """模块不存在 → False，且原因是人话（含"未安装"/"不可用"），不是 ERR_MODULE_NOT_FOUND 噪音。"""
    provider = SandboxConfine()
    assert provider.available() is False
    reason = provider.unavailable_reason()
    assert reason, "不可用时必须给出可读原因"
    assert ("未安装" in reason) or ("不可用" in reason), reason
    assert "ERR_MODULE_NOT_FOUND" not in reason, reason


def test_capabilities_do_not_claim_confined_world_when_module_missing():
    """对外能力面必须与真实一致：没有受限执行世界就不许说 confined。"""
    caps = SandboxConfine().capabilities()
    assert caps["available"] is False, "没有 ACL 模块就不许宣称可用"
    assert caps["reason"], "capabilities() 必须带 reason"
    assert ("未安装" in caps["reason"]) or ("不可用" in caps["reason"]), caps["reason"]


@pytest.mark.skipif(
    not shutil.which("node"),
    reason="node 不可用：ACL 模块判定靠 node 真 import 一次，没有 node 无法验证",
)
def test_existing_but_unimportable_module_stays_unavailable(tmp_path, monkeypatch):
    """文件存在但 import 不了 → 仍然 False（可用性不是"路径拼得出来"）。"""
    root = tmp_path / "dsh-broken"
    _plant_module(root, body="export const = ;\n")
    monkeypatch.setenv("DSH_ROOT", str(root))

    provider = SandboxConfine()
    assert provider.available() is False
    assert ("未安装" in provider.unavailable_reason()) or (
        "不可用" in provider.unavailable_reason()
    ), provider.unavailable_reason()


@pytest.mark.skipif(
    not shutil.which("node"),
    reason="node 不可用：ACL 模块判定靠 node 真 import 一次，没有 node 无法验证",
)
def test_importable_module_makes_available_true(tmp_path, monkeypatch):
    """模块可 import → True 分支：只证明"解析 + 判定"这条路走得通，不证明 ACL 能起受限进程。"""
    root = tmp_path / "dsh-ok"
    module = _plant_module(root)
    monkeypatch.setenv("DSH_ROOT", str(root))

    provider = SandboxConfine()
    assert provider.available() is True, provider.unavailable_reason()
    assert provider.unavailable_reason() == ""
    caps = provider.capabilities()
    assert caps["available"] is True and caps["reason"] == ""
    assert module.is_file()
