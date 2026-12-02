"""T-475：目录/文件变更推送（域C D1-6）—— 去抖、限流、合并、忽略清单、真实监听。

隔离自证：本文件所有用例都在 tmp_path 下工作，且通过 LIZUI_FS_WATCH_ROOTS 把
监听根指向临时目录，绝不触碰用户真实 data/ 与工作区。
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

from app.services import fs_watch_service as w


@pytest.fixture(autouse=True)
def _isolate_roots(monkeypatch, tmp_path):
    """每个用例都把监听根钉在 tmp_path，环境变量收尾自动还原。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("LIZUI_DATA_DIR", str(data_dir))
    monkeypatch.delenv(w.ROOTS_ENV, raising=False)
    return tmp_path


def _root_env(tmp_path: Path, root: Path) -> str:
    return "workspace=" + str(root)


# ============================================================
# 1. 纯逻辑：path / 忽略清单
# ============================================================

def test_normalize_rel_and_rel_from(tmp_path):
    assert w.normalize_rel("./a/b.md") == "a/b.md"
    assert w.normalize_rel("a\\b.md") == "a/b.md"
    root = tmp_path / "ws"
    (root / "子目录").mkdir(parents=True)
    target = root / "子目录" / "第1章.md"
    target.write_text("x", encoding="utf-8")
    assert w.rel_from(root, str(target)) == "子目录/第1章.md"
    assert w.rel_from(root, str(tmp_path / "外面.md")) is None


@pytest.mark.parametrize(
    "rel",
    [
        ".git/config",
        "a/node_modules/left-pad/index.js",
        "深/层/__pycache__/m.cpython-312.pyc",
        "dist/app.js",
        ".venv/lib/site-packages/x.py",
        "backend/data/chromadb/x.bin",
        "logs/run.log",
        "app.db-wal",
        "app.db-shm",
        "~$草稿.docx",
        "章节.md.bak",
        "封面.zip",
    ],
)
def test_should_ignore_hits(rel):
    assert w.should_ignore(rel) is True


@pytest.mark.parametrize("rel", ["书/第1章.md", "书/第2章.txt", "封面/封面.png"])
def test_should_ignore_content_is_pushed(rel):
    assert w.should_ignore(rel) is False


def test_should_ignore_oversize_file():
    assert w.should_ignore("素材/大图.png", size=w.MAX_FILE_BYTES + 1) is True
    assert w.should_ignore("素材/小图.png", size=1024) is False


def test_parse_roots_env():
    raw = "workspace=D:/ws;exports=D:/data/exports;坏的条目"
    roots = w.parse_roots_env(raw)
    labels = [x[0] for x in roots]
    assert labels == ["workspace", "exports"]
    assert all(isinstance(x[1], Path) for x in roots)
    assert w.parse_roots_env("") == []
    assert w.parse_roots_env("=D:/x") == []


def test_watch_roots_honours_env(monkeypatch, tmp_path):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, ws_dir))
    roots = w.watch_roots()
    assert [x[0] for x in roots] == ["workspace"]
    # 隔离实例不轮询用户真实 app.db
    assert w._watched_files() == []


# ============================================================
# 2. 去抖 / 合并 / 上限
# ============================================================

def test_batcher_debounce_gate():
    b = w.ChangeBatcher(debounce_s=0.5)
    assert b.ready(0.0) is False              # 空窗口永不 ready
    b.add("exports", "书/第1章.md", w.KIND_CREATED, now=10.0)
    assert b.ready(10.3) is False             # 未静默满 500ms
    assert b.ready(10.5) is True              # 静默满 500ms


def test_batcher_dedupes_same_change():
    b = w.ChangeBatcher()
    b.add("exports", "书/第1章.md", w.KIND_CREATED, now=1.0)
    b.add("exports", "书/第1章.md", w.KIND_CREATED, now=1.2)
    b.add("exports", "书/第1章.md", w.KIND_MODIFIED, now=1.3)
    assert b.total == 2                       # created 去重，modified 另算
    batch = b.drain()
    assert batch is not None
    assert b.total == 0


def test_batcher_coalesces_same_dir():
    b = w.ChangeBatcher()
    for i in range(7):
        b.add("exports", "书/第%d章.md" % i, w.KIND_CREATED, now=1.0)
    b.add("exports", "书A/第1章.md", w.KIND_MODIFIED, now=1.0)
    batch = b.drain()
    dirs = {(d["root"], d["dir"]): d for d in batch["dirs"]}
    assert dirs[("exports", "书")]["count"] == 7
    assert dirs[("exports", "书")]["kinds"] == [w.KIND_CREATED]
    assert dirs[("exports", "书A")]["count"] == 1
    assert batch["total"] == 8


def test_batcher_root_level_dir_label():
    b = w.ChangeBatcher()
    b.add("workspace", "第1章.md", w.KIND_CREATED, now=1.0)
    batch = b.drain()
    assert batch["dirs"][0]["dir"] == "."


def test_batcher_truncates_beyond_max_events():
    b = w.ChangeBatcher(max_events=5, max_samples=3)
    for i in range(9):
        b.add("exports", "书/第%d章.md" % i, w.KIND_CREATED, now=1.0)
    batch = b.drain()
    assert batch["total"] == 9
    assert batch["truncated"] is True
    assert len(batch["files"]) == 3           # 明细样本封顶，界面不会被 9 条明细撑爆


def test_batcher_drain_empty_returns_none():
    assert w.ChangeBatcher().drain() is None


# ============================================================
# 3. apply_change：忽略与计数
# ============================================================

def test_apply_change_counts_ignored():
    svc = w.FsWatchService()
    assert svc.apply_change("exports", "书/第1章.md", w.KIND_CREATED) is True
    assert svc.apply_change("exports", ".git/index", w.KIND_MODIFIED) is False
    assert svc.apply_change("exports", "书/第1章.md", "不存在的类型") is False
    st = svc.status()
    assert st["counters"]["changes_seen"] == 2
    assert st["counters"]["changes_ignored"] == 1
    assert st["counters"]["events_batched"] == 1


# ============================================================
# 4. 真实监听：新增 / 改名 / 删除
# ============================================================

async def _wait_until(predicate, timeout=3.0):
    """异步等待：必须 await，否则会把事件循环钉住，派发循环永远跑不到（实测踩过）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


def _collect_kinds(svc):
    kinds = set()
    paths = {}
    for payload in svc.published:
        for item in payload["batch"]["files"]:
            paths[item["path"]] = item["kind"]
            kinds.add(item["kind"])
    return kinds, paths


def test_watch_real_dir_created_renamed_deleted(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    svc = w.FsWatchService()

    async def scenario():
        status = await svc.start()
        assert status["running"] is True
        assert status["roots"][0]["watching"] is True
        await asyncio.sleep(1.0)                       # 让监听器真正挂上
        (root / "第1章.md").write_text("初稿", encoding="utf-8")
        assert await _wait_until(lambda: any(
            f["path"] == "第1章.md" and f["kind"] == w.KIND_CREATED
            for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        (root / "第1章.md").rename(root / "第1章-改名.md")   # 改名 = 删 + 增
        assert await _wait_until(lambda: any(
            f["path"] == "第1章-改名.md"
            for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        (root / "第1章-改名.md").unlink()
        assert await _wait_until(lambda: any(
            f["kind"] == w.KIND_DELETED for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        await svc.stop()

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(svc.stop())
    kinds, _paths = _collect_kinds(svc)
    assert w.KIND_CREATED in kinds and w.KIND_DELETED in kinds


def test_watch_ignores_git_and_node_modules(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    (root / ".git").mkdir(parents=True)
    (root / "node_modules" / "pkg").mkdir(parents=True)
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    svc = w.FsWatchService()

    async def scenario():
        await svc.start()
        await asyncio.sleep(1.0)
        (root / ".git" / "index").write_text("x", encoding="utf-8")
        (root / "node_modules" / "pkg" / "i.js").write_text("x", encoding="utf-8")
        (root / "真的第1章.md").write_text("x", encoding="utf-8")
        assert await _wait_until(lambda: any(
            f["path"] == "真的第1章.md"
            for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        await svc.stop()

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(svc.stop())
    pushed = {f["path"] for p in svc.published for f in p["batch"]["files"]}
    assert "真的第1章.md" in pushed, pushed
    # 两层过滤：watchfiles 自己的 DefaultFilter 先把 .git/node_modules 丢掉（所以本模块
    # 的 changes_ignored 计数为 0 也正常），本模块的 should_ignore 再兜一层（单测
    # test_should_ignore_hits 与 test_apply_change_counts_ignored 覆盖那一层）。
    assert not any(".git" in p or "node_modules" in p for p in pushed), pushed


def test_polling_engine_detects_changes(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "旧章.md").write_text("x", encoding="utf-8")
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    monkeypatch.setattr(w, "POLL_INTERVAL_S", 0.2)
    svc = w.FsWatchService()

    async def scenario():
        await svc.start()
        svc._engine = "polling"
        await asyncio.sleep(0.6)                        # 建立基线快照
        (root / "新章.md").write_text("x", encoding="utf-8")
        (root / "旧章.md").write_text("改过", encoding="utf-8")
        assert await _wait_until(lambda: any(
            f["kind"] == w.KIND_CREATED for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        (root / "新章.md").unlink()
        assert await _wait_until(lambda: any(
            f["kind"] == w.KIND_DELETED for p in svc.published for f in p["batch"]["files"]
        )), svc.published
        await svc.stop()

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(svc.stop())


# ============================================================
# 5. 事件风暴：去抖 + 限流（200 文件模拟 git checkout）
# ============================================================

def test_storm_is_debounced_and_rate_limited(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    (root / "书").mkdir(parents=True)
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    monkeypatch.setattr(w, "MAX_EVENTS_PER_BATCH", 10000)
    monkeypatch.setattr(w, "MAX_FILE_SAMPLES", 10000)
    svc = w.FsWatchService()

    async def scenario():
        await svc.start()
        await asyncio.sleep(1.0)
        started = time.time()
        for i in range(200):
            (root / "书" / ("第%03d章.md" % i)).write_text("x" * 10, encoding="utf-8")
        assert await _wait_until(
            lambda: sum(p["batch"]["total"] for p in svc.published) >= 200, timeout=5.0
        ), [p["batch"]["total"] for p in svc.published]
        elapsed = time.time() - started
        await svc.stop()
        return elapsed

    try:
        elapsed = asyncio.run(scenario())
    finally:
        asyncio.run(svc.stop())

    batches = len(svc.published)
    covered = sum(p["batch"]["total"] for p in svc.published)
    # 200 个文件不能变成 200 次推送：去抖 + 限流把它压成极少数批次
    assert covered >= 200
    assert batches <= 5 * elapsed + 2, (batches, elapsed)
    assert batches < 200


# ============================================================
# 6. 起停与状态
# ============================================================

def test_start_is_idempotent(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    svc = w.FsWatchService()

    async def scenario():
        first = await svc.start()
        second = await svc.start()
        assert first["running"] is True and second["running"] is True
        assert first["debounce_ms"] == 500
        assert first["max_flushes_per_sec"] == 5
        await svc.stop()
        assert svc.status()["running"] is False

    asyncio.run(scenario())


def test_start_without_targets_is_idle(monkeypatch, tmp_path):
    empty = tmp_path / "不存在"
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, empty))
    svc = w.FsWatchService()

    async def scenario():
        status = await svc.start()
        assert status["running"] is False
        assert status["engine"] == "idle"
        assert status["roots"][0]["skip_reason"] == "目录不存在"

    asyncio.run(scenario())


def test_engine_selection_reports_reason(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(w.ROOTS_ENV, _root_env(tmp_path, root))
    svc = w.FsWatchService()
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "watchfiles":
            raise ImportError("模拟未安装")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    async def scenario():
        status = await svc.start()
        assert status["engine"] == "polling"
        assert "watchfiles 不可用" in status["engine_fallback_reason"]
        await svc.stop()

    asyncio.run(scenario())
    assert "watchfiles 不可用" in svc.status()["engine_fallback_reason"]
