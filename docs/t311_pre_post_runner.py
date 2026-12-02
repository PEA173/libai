"""PRE/POST 双跑（T-311）：swap→PRE probe+pytest→restore→POST probe+pytest。
全部写在 try/finally 里，最后逐文件 sha256 复核。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path("..").resolve()
BACKEND = ROOT / "backend"
BAK = ROOT / "_pre_post_bak"

FILES = [
    "backend/app/api/creative.py",
    "backend/app/services/creative_local.py",
    "backend/tests/test_t283_creative_three_families_ab.py",
    "backend/tests/test_t287_creative_two_families_ab.py",
    "backend/tests/test_t288_creative_three_families_ab.py",
    "backend/tests/test_t289_creative_two_families_ab.py",
    "backend/tests/test_t291_voice_story_ab.py",
    "backend/tests/test_t294_arc_pipeline_ab.py",
    "backend/tests/test_t295_revision_proseforge_ab.py",
    "backend/tests/test_base_cleanup_ratchet.py",
    "backend/tests/test_creative_plugin_boundary.py",
    "backend/tests/test_t250_domain_import_guard.py",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def head_bytes(rel: str) -> bytes:
    return subprocess.run(["git", "show", "HEAD:" + rel], cwd=ROOT,
                          capture_output=True, check=True).stdout


def run(cmd, tag, outfile):
    p = subprocess.run(cmd, cwd=BACKEND, capture_output=True, text=True)
    if outfile:
        (ROOT / outfile).write_text(p.stdout + p.stderr, encoding="utf-8")
    print(tag, "rc", p.returncode, flush=True)
    return p


def main() -> int:
    BAK.mkdir(exist_ok=True)
    manifest = {}
    for rel in FILES:
        manifest[rel] = sha(ROOT / rel)
        shutil.copy2(ROOT / rel, BAK / rel.replace("/", "__"))
    (BAK / "manifest.txt").write_text(
        "\n".join(f"{v}  {k}" for k, v in manifest.items()), encoding="utf-8")
    print("backup ok", flush=True)

    try:
        for rel in FILES:
            (ROOT / rel).write_bytes(head_bytes(rel))
        print("swapped to HEAD (pre-S8)", flush=True)
        run([sys.executable, "../docs/t311_endpoint_probe.py", "../_ep_pre.json"], "PRE probe", None)
        run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-k", "creative"],
            "PRE pytest", "_pytest_pre.txt")
    finally:
        for rel in FILES:
            shutil.copy2(BAK / rel.replace("/", "__"), ROOT / rel)
        bad = [rel for rel in FILES if sha(ROOT / rel) != manifest[rel]]
        print("RESTORE ok" if not bad else "RESTORE FAILED " + str(bad), flush=True)

    run([sys.executable, "../docs/t311_endpoint_probe.py", "../_ep_post.json"], "POST probe", None)
    run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-k", "creative"],
        "POST pytest", "_pytest_post.txt")
    bad = [rel for rel in FILES if sha(ROOT / rel) != manifest[rel]]
    print("FINAL RESTORE ok" if not bad else "FINAL RESTORE FAILED " + str(bad), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
