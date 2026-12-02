"""T-059：创作流水线默认关闭（不注册 99 条路由、不跑启动建表迁移）。

只做两件事，且都不启动真实服务：
1. 开关函数本身的行为（默认关，设 1 才开）；
2. 静态护栏：两处启用点必须被 if 包住（防止有人日后把 gate 拆了又恢复成常开）。
"""
from __future__ import annotations

import io
import re

from app import main as app_main


def _guard_lines() -> list:
    src = io.open(app_main.__file__.replace("__pycache__/", ""), encoding="utf-8").read()
    lines = src.splitlines()
    hits = []
    for i, line in enumerate(lines):
        if "creation_pipeline_router" in line and "import" not in line:
            hits.append((i, line))
        if "_apply_creation_pipeline_migration," in line:
            hits.append((i, line))
    return lines, hits


def test_默认关闭(monkeypatch):
    monkeypatch.delenv("CREATION_PIPELINE", raising=False)
    assert app_main._creation_pipeline_enabled() is False


def test_打开后为真(monkeypatch):
    for value in ("1", "true", "YES", "on"):
        monkeypatch.setenv("CREATION_PIPELINE", value)
        assert app_main._creation_pipeline_enabled() is True


def test_零值不算开(monkeypatch):
    for value in ("0", "false", "", "no"):
        monkeypatch.setenv("CREATION_PIPELINE", value)
        assert app_main._creation_pipeline_enabled() is False


def test_两处启用点都在开关之下():
    lines, hits = _guard_lines()
    assert hits, "没找到 creation pipeline 的启用点，测试需要更新"
    for idx, line in hits:
        window = lines[max(0, idx - 3): idx]
        assert any("_creation_pipeline_enabled()" in w for w in window), (
            f"第 {idx + 1} 行的 creation pipeline 启用点没有被开关包住：{line.strip()[:80]}"
        )
