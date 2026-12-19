#!/usr/bin/env python3
"""将 backend/dsh-runtime 瘦身并打包为确定性单文件 dsh-runtime.tar + dsh-runtime.sha256。

目的：
1. 剔除运行时完全不读取的 TypeScript 声明（.d.ts/.d.cts/.d.mts）、SourceMap（*.map）、
   文档（.md/.markdown）与非 win32-x64 原生预编译目录，将 ~68,000 个碎文件大幅瘦身；
2. 打包为确定性单文件 .tar（mtime=0、排序路径、统一 uid/gid），使安装包文件总数从
   ~70,500 骤降至 ~2,450，同时保证 DSH 未改动时 blockmap 差分下载零冗余；
3. 生成 dsh-runtime.sha256 供安装器比对：常规更新若哈希未变则 0 文件解压、0 文件删除，
   实现 10-15 秒极速更新。
"""

from __future__ import annotations

import hashlib
import os
import sys
import tarfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "backend" / "dsh-runtime"
OUT_DIR = REPO_ROOT / "backend" / "dist_dsh_bundle"
TAR_PATH = OUT_DIR / "dsh-runtime.tar"
SHA_PATH = OUT_DIR / "dsh-runtime.sha256"

REQUIRED_ENTRY = "node_modules/@deepseek-ai/dsh/lib/bin.js"

# 可选引擎（2026-12-19 用户拍板瘦身）：LibreOffice WASM 文档预览引擎（约 145 MB）
# 不再随 DSH 运行时内置，改首次安装勾选 / 设置页一键下载到 <data>/engines/libreoffice，
# 再由后端挂载回 node_modules。打包时整包排除，禁止悄悄塞回安装包。
OPTIONAL_ENGINE_DIR_SUFFIXES = (
    "node_modules/@deepseek-ai/libreoffice-kit-wasm",
)

# 仅剥离 100% 确定运行时不读的纯声明/映射/文档后缀
STRIP_SUFFIXES = (
    ".d.ts",
    ".d.cts",
    ".d.mts",
    # P1: plain TS sources duplicate compiled lib/*.js (runtime entry is bin.js);
    # verified 2026-12-19 sandbox: stripped tree boots dsh --help/--version, sharp loads.
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    # P0: debug symbols never read at runtime
    ".pdb",
    ".js.map",
    ".cjs.map",
    ".mjs.map",
    ".css.map",
    ".ts.map",
    ".md",
    ".markdown",
)

# 仅剥离非 win32-x64 平台的原生预编译子目录（保留 win32-x64 / win10-x64）
STRIP_DIR_PREFIXES = (
    "darwin-",
    "linux-",
    "freebsd-",
    "openbsd-",
    "android-",
    "sunos-",
    "aix-",
)
STRIP_DIR_EXACT = frozenset({
    "win32-ia32",
    "win32-arm64",
    "win10-arm64",
})


# P0: test/example trees never read at runtime
STRIP_DIR_NAMES = frozenset({"test", "tests", "__tests__", "examples", "example"})

# Non-win32 native variants embedded in package dir names
# (e.g. @img/sharp-libvips-linuxmusl-x64, sharp-wasm32, sherpa-onnx-linux-x64).
# Keep win32-x64 variants only.
NON_WIN_MARKERS = ("-linux", "-darwin", "-freebsd", "-openbsd", "-android", "-musl", "-wasm32")


def should_skip_dir(dir_name: str) -> bool:
    low = dir_name.lower()
    if low in STRIP_DIR_EXACT or low in STRIP_DIR_NAMES:
        return True
    if any(low.startswith(p) for p in STRIP_DIR_PREFIXES):
        return True
    if "win32" not in low and any(m in low for m in NON_WIN_MARKERS):
        return True
    return False


def should_skip_file(file_name: str) -> bool:
    low = file_name.lower()
    return any(low.endswith(s) for s in STRIP_SUFFIXES)


def collect_runtime_files(src_dir: Path) -> tuple[list[tuple[Path, str]], int]:
    """收集需要打入 tar 的 (绝对路径, 归一化相对 posix 路径)，返回 (列表, 跳过的碎文件数)。"""
    kept: list[tuple[Path, str]] = []
    skipped = 0
    for root, dirs, files in os.walk(src_dir):
        # 原地剪枝，跳过非 win32-x64 平台预编译目录并保持遍历顺序确定
        kept_dirs = []
        for d in sorted(dirs):
            rel_dir = (Path(root) / d).relative_to(src_dir).as_posix()
            if should_skip_dir(d) or rel_dir in OPTIONAL_ENGINE_DIR_SUFFIXES:
                skipped += 1
            else:
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        root_path = Path(root)
        for fname in sorted(files):
            if should_skip_file(fname):
                skipped += 1
                continue
            fpath = root_path / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel = fpath.relative_to(src_dir).as_posix()
            kept.append((fpath, rel))
    kept.sort(key=lambda item: item[1])
    return kept, skipped


def build_dsh_bundle(src_dir: Path = SRC_DIR, out_dir: Path = OUT_DIR) -> tuple[Path, Path, str]:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"找不到 DSH 运行时源码目录: {src_dir}")
    entry_path = src_dir / REQUIRED_ENTRY
    if not entry_path.is_file():
        raise FileNotFoundError(f"DSH 运行时入口缺失: {entry_path}")

    t0 = time.monotonic()
    kept, skipped = collect_runtime_files(src_dir)
    if not any(rel == REQUIRED_ENTRY for _, rel in kept):
        raise RuntimeError(f"瘦身规则误伤了入口文件: {REQUIRED_ENTRY}")
    leaked = [rel for _, rel in kept if any(
        rel == suffix or rel.startswith(suffix + "/")
        for suffix in OPTIONAL_ENGINE_DIR_SUFFIXES
    )]
    if leaked:
        raise RuntimeError(f"可选引擎未排除干净（{len(leaked)} 个文件漏入 DSH 单包）: {leaked[:3]}")

    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / "dsh-runtime.tar"
    sha_path = out_dir / "dsh-runtime.sha256"
    tmp_tar = out_dir / "dsh-runtime.tar.tmp"

    total_bytes = 0
    with tarfile.open(tmp_tar, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for fpath, rel in kept:
            st = fpath.stat()
            info = tarfile.TarInfo(name=rel)
            info.size = st.st_size
            info.mtime = 0
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            with fpath.open("rb") as fh:
                tf.addfile(info, fh)
            total_bytes += st.st_size

    hasher = hashlib.sha256()
    with tmp_tar.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    digest = hasher.hexdigest()

    os.replace(tmp_tar, tar_path)
    sha_path.write_text(digest, encoding="ascii")

    elapsed = time.monotonic() - t0
    print(
        f"[pack_dsh_runtime] OK: {len(kept)} files kept ({skipped} stripped), "
        f"tar={tar_path.stat().st_size / (1024 * 1024):.1f} MB, "
        f"sha256={digest[:12]}..., elapsed={elapsed:.1f}s"
    )
    return tar_path, sha_path, digest


if __name__ == "__main__":
    try:
        build_dsh_bundle()
    except Exception as exc:
        print(f"[pack_dsh_runtime] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
