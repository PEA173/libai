"""P1-7 内核状态债棘轮：源码与构建产物语义一致、状态工具不撒谎、可从 rc.3 重建。

背景：宿主 checkout 的 packages/**/src 曾被覆盖成 rc.3 上游，而 lib/（运行时真正
执行的构建产物）仍是打过补丁的最终形态。二者脱节时 rebuild 会丢掉全部 DSH 功能，
且 --status 全红 / --apply 假绿会误导下一次操作。

钉住的命题：
  a. 源码树处于全部补丁的目标形态（源码 postchecks 全过）
  b. --status 13/13 applied，无「冲突/部分」「上游指纹漂移」「需 rebuild」假警报
  c. --check 全部可应用
  d. --sync-source 在已同步树上零写入、幂等
  e. 从 rc.3 源码包出发重放补丁，得到的源码与宿主逐字节一致（可复现 → rebuild 安全）
  f. --apply 的幂等跳过必须校验源码形态：.state.json 假记录不再能骗出「全部到位」
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend" / "scripts"))
import dsh_patch as dp  # noqa: E402

PATCH_DIR = REPO / "dsh" / "patches"
ROOT = dp.DEFAULT_ROOT
ZIP = ROOT.parent.parent / "deepseek-harness-dsh-v0.2.1-rc.3.zip"

pytestmark = pytest.mark.skipif(not ROOT.exists(), reason="DSH 宿主 checkout 不在本机")


def _patches():
    return dp.load_patches(PATCH_DIR)


def _source_paths(patches):
    return sorted({fp.path for p in patches for fp in p.files
                   if not dp.is_derived_path(fp.path)})


def _derived_paths(patches):
    return sorted({i["path"] for p in patches for i in p.derived}
                  | {fp.path for p in patches for fp in p.files
                     if dp.is_derived_path(fp.path)})


def _run(*args):
    return subprocess.run([sys.executable, "backend/scripts/dsh_patch.py", *args],
                          cwd=str(REPO), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def test_a_源码树处于目标形态():
    patches = _patches()
    assert sum(len(dp._source_checks(p)) for p in patches) >= 10, \
        "源码 postchecks 太少，不足以作为「目标形态已达成」的判据"
    assert dp._source_postcheck_problems(ROOT, patches) == []
    assert dp._source_target_reached(ROOT, patches)


def test_b_status全绿且无假警报():
    patches = _patches()
    done = _run("--status")
    assert done.returncode == 0, done.stdout + done.stderr
    out = done.stdout
    applied = re.findall(r"^\s+(P-\d+) order=\d+\s+applied\b", out, re.M)
    assert len(applied) == len(patches), out
    assert "冲突/部分" not in out, out
    assert "上游指纹漂移" not in out, out
    assert "需 rebuild" not in out, out


def test_c_check全部可应用():
    done = _run("--check")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "全部可应用" in done.stdout


def test_d_sync_source幂等且零写入():
    patches = _patches()
    srcs = _source_paths(patches)
    with tempfile.TemporaryDirectory(prefix="lzh-sync-test-") as tmp:
        work = Path(tmp) / "checkout"
        for rel in srcs:
            dst = work / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dst)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dp.cmd_sync_source(work, patches, PATCH_DIR)
        out = buf.getvalue()
        assert rc == 0, out
        assert "无需重放" in out and "未写任何字节" in out
        for rel in srcs:
            assert (work / rel).read_bytes() == (ROOT / rel).read_bytes(), rel


@pytest.mark.skipif(not ZIP.exists(), reason="rc.3 源码包不在本机")
def test_e_从rc3可重建源码形态():
    patches = _patches()
    srcs = _source_paths(patches)
    with tempfile.TemporaryDirectory(prefix="lzh-rebuild-test-") as tmp:
        work = Path(tmp) / "checkout"
        with zipfile.ZipFile(ZIP) as zf:
            names = set(zf.namelist())
            prefix = next(iter(zf.namelist())).split("/")[0] + "/"
            for rel in srcs:
                key = prefix + rel
                assert key in names, f"rc.3 源码包缺 {rel}"
                dst = work / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(zf.read(key))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dp.cmd_sync_source(work, patches, PATCH_DIR)
        out = buf.getvalue()
        assert rc == 0, out
        assert "冲突 0" in out, out
        assert "派生件 sha256 前后一致：OK" in out
        for rel in srcs:
            assert (work / rel).read_bytes() == (ROOT / rel).read_bytes(), \
                f"{rel} 与宿主不一致：rebuild 会丢功能"


def test_f_apply幂等跳过必须校验源码形态():
    patch_file = PATCH_DIR / "P-05-kernel-tool-gate.patch"
    meta_file = PATCH_DIR / "P-05-kernel-tool-gate.meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="lzh-apply-guard-") as tmp:
        sandbox = Path(tmp)
        pdir = sandbox / "patches"
        pdir.mkdir()
        shutil.copy2(patch_file, pdir / patch_file.name)
        shutil.copy2(meta_file, pdir / meta_file.name)
        # 伪造「已打过」记录，但源码故意不满足 postchecks
        (pdir / ".state.json").write_text(
            json.dumps({"formatVersion": 1, "patches": {"P-05": {"appliedAt": "fake"}}}),
            encoding="utf-8")
        root = sandbox / "checkout"
        for rel in meta["files"]:
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text((ROOT / rel).read_text(encoding="utf-8")
                           .replace("lzhAuthorizeExecution", "__REMOVED__"),
                           encoding="utf-8")
        patches = dp.load_patches(pdir)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dp.cmd_apply(root, patches, pdir, False, build=False)
        out = buf.getvalue()
        assert rc == 1, out
        assert "状态不符" in out and "拒绝幂等跳过" in out
        assert "__REMOVED__" in (root / meta["files"][0]).read_text(encoding="utf-8")

        # 恢复源码形态 ⇒ 跳过合法，且不产生任何字节变化
        for rel in meta["files"]:
            (root / rel).write_text((ROOT / rel).read_text(encoding="utf-8"),
                                    encoding="utf-8")
        before = {rel: (root / rel).read_bytes() for rel in meta["files"]}
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc2 = dp.cmd_apply(root, patches, pdir, False, build=False)
        assert rc2 == 0, buf2.getvalue()
        assert "源码 postchecks 全过" in buf2.getvalue()
        assert {rel: (root / rel).read_bytes() for rel in meta["files"]} == before
