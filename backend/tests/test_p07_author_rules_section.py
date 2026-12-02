"""P1-7 联动：作者规则段必须挂在**真插件**上，并且每轮现读 env。

单测（`test_p07_author_rules.py`）只管规则块怎么拼；这里管它有没有真的进 system 段：
用最小 ctx 桩驱动真插件，**改 env 再取一次**——两次不同才算「每轮现读」，否则就是
挂载时读一次、常驻内核把第一本书的约定冻住（P-11 那类事故）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "dsh" / "lzh-plugin" / "tests" / "author-rules-harness.mjs"
NODE = os.environ.get("LZH_NODE") or shutil.which("node") or "node"

pytestmark = pytest.mark.skipif(
    not Path(NODE).exists() and shutil.which(str(NODE)) is None,
    reason="需要 node 才能驱动插件",
)


def _run() -> dict:
    proc = subprocess.run(
        [NODE, str(HARNESS)],
        cwd=str(REPO), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("{")]
    assert lines, f"探针没有输出 JSON：stdout={proc.stdout[-500:]} stderr={proc.stderr[-500:]}"
    return json.loads(lines[-1])


def test_作者规则段注册进system且每轮现读():
    data = _run()
    assert data["ok"] is True, data
    assert data["registered"] == ["lzh-author-rules"], "段名是唯一真源，改名要同步这里"
    assert data["first"] != data["second"], "改 env 后内容没变 ⇒ 只在挂载时读了一次"
    assert data["empty"] == "", "没有作品时必须贡献空串，不能留旧规则"
    assert data["interpolate"] is False, "规则块里的 {{ }} 属于作者原文，不许被变量插值吃掉"
    assert data["order"] == 40
