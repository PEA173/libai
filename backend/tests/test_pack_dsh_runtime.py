"""定向单测：DSH 瘦身单包脚本 + 持久化 runtime/dsh 路径探测与兜底解压。"""

from __future__ import annotations

import importlib.util
import tarfile
from pathlib import Path

from app.core import dsh_bridge

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_packer():
    spec = importlib.util.spec_from_file_location(
        "pack_dsh_runtime",
        REPO_ROOT / "scripts" / "release" / "pack_dsh_runtime.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pack_dsh_runtime_strips_bloat_and_is_deterministic(tmp_path: Path):
    packer = _load_packer()
    src = tmp_path / "dsh-runtime"
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib").mkdir(parents=True)
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js").write_text(
        "console.log('ok');\n", encoding="utf-8"
    )
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.d.ts").write_text(
        "export {};\n", encoding="utf-8"
    )
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js.map").write_text(
        "{}", encoding="utf-8"
    )
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "README.md").write_text(
        "# readme\n", encoding="utf-8"
    )
    (src / "node_modules" / "node-pty" / "prebuilds" / "darwin-arm64").mkdir(parents=True)
    (src / "node_modules" / "node-pty" / "prebuilds" / "darwin-arm64" / "pty.node").write_bytes(b"mac")
    (src / "node_modules" / "node-pty" / "prebuilds" / "win32-x64").mkdir(parents=True)
    (src / "node_modules" / "node-pty" / "prebuilds" / "win32-x64" / "pty.node").write_bytes(b"win")
    # P0/P1 slimming: plain TS, pdb, test/example trees, non-win sharp variants
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "src").mkdir(parents=True)
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "src" / "bin.ts").write_text("export {};\n")
    (src / "node_modules" / "node-pty" / "prebuilds" / "win32-x64" / "pty.pdb").write_bytes(b"pdb")
    (src / "node_modules" / "pkg" / "tests").mkdir(parents=True)
    (src / "node_modules" / "pkg" / "tests" / "a.js").write_text("test")
    (src / "node_modules" / "@img" / "sharp-libvips-linuxmusl-x64" / "lib").mkdir(parents=True)
    (src / "node_modules" / "@img" / "sharp-libvips-linuxmusl-x64" / "lib" / "vips.so").write_bytes(b"so")
    (src / "node_modules" / "@img" / "sharp-win32-x64" / "lib").mkdir(parents=True)
    (src / "node_modules" / "@img" / "sharp-win32-x64" / "lib" / "sharp.node").write_bytes(b"node")

    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    tar1, sha1, dig1 = packer.build_dsh_bundle(src_dir=src, out_dir=out1)
    tar2, sha2, dig2 = packer.build_dsh_bundle(src_dir=src, out_dir=out2)

    assert dig1 == dig2
    assert tar1.read_bytes() == tar2.read_bytes()
    assert sha1.read_text(encoding="ascii") == dig1

    with tarfile.open(tar1, "r") as tf:
        names = set(tf.getnames())
    assert "node_modules/@deepseek-ai/dsh/lib/bin.js" in names
    assert "node_modules/node-pty/prebuilds/win32-x64/pty.node" in names
    assert "node_modules/@deepseek-ai/dsh/lib/bin.d.ts" not in names
    assert "node_modules/@deepseek-ai/dsh/lib/bin.js.map" not in names
    assert "node_modules/@deepseek-ai/dsh/README.md" not in names
    assert "node_modules/node-pty/prebuilds/darwin-arm64/pty.node" not in names
    assert "node_modules/@deepseek-ai/dsh/src/bin.ts" not in names
    assert "node_modules/node-pty/prebuilds/win32-x64/pty.pdb" not in names
    assert "node_modules/pkg/tests/a.js" not in names
    assert "node_modules/@img/sharp-libvips-linuxmusl-x64/lib/vips.so" not in names
    assert "node_modules/@img/sharp-win32-x64/lib/sharp.node" in names


def test_ensure_persistent_dsh_runtime_auto_extracts_and_cleans_tar(tmp_path: Path, monkeypatch):
    packer = _load_packer()
    src = tmp_path / "src"
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib").mkdir(parents=True)
    (src / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js").write_text(
        "console.log('dsh');\n", encoding="utf-8"
    )
    app_root = tmp_path / "inst"
    bundle_dir = app_root / "resources" / "dsh-bundle"
    tar_path, sha_path, digest = packer.build_dsh_bundle(src_dir=src, out_dir=bundle_dir)

    monkeypatch.setenv("LIBAI_APP_ROOT", str(app_root))
    monkeypatch.delenv("DSH_CLI_ENTRY", raising=False)

    resolved = dsh_bridge._cli_entry()
    expected = app_root / "runtime" / "dsh" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    assert resolved == expected
    assert expected.is_file()
    assert (app_root / "runtime" / "dsh" / ".sha256").read_text(encoding="ascii") == digest
    assert not tar_path.exists()
    assert sha_path.exists()
