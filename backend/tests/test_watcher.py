"""M2.3-T1 watcher 验收测试。

覆盖用户指定的 4 类测试 + 额外校验：
1. 修改检测    — create md → modify → 生成 modified 事件
2. 无变化跳过  — same content → no event（hash 去重）
3. 删除检测    — delete file → deleted 事件
4. 防抖        — save save save → 1 event（轮询模式天然防抖）

额外覆盖：
- EventBus subscribe/publish/unsubscribe/异常隔离
- 移动检测（delete + create 同 hash → moved 事件）
- 防御性编程（vault 不存在返回空）
- 首次扫描建立 baseline（不发 created 事件）
- start/stop 后台线程
"""
import os
import time
from pathlib import Path

import pytest

from backend.app.world_model.watcher import (
    EventBus,
    EntityVersionCreatedEvent,
    FileWatcher,
    WorldChangeEvent,
)


# ============================================================
# 测试夹具
# ============================================================


@pytest.fixture
def vault(tmp_path):
    """创建空 vault 目录。"""
    vault_path = tmp_path / "vault"
    vault_path.mkdir()
    return vault_path


@pytest.fixture
def watcher(vault):
    """创建 FileWatcher + EventBus，首次扫描建立 baseline。"""
    bus = EventBus()
    w = FileWatcher(
        novel_id="test_novel_001",
        vault_path=vault,
        event_bus=bus,
        interval=0.1,
    )
    w.scan_once()  # baseline
    return w, bus


def _write_file(path: Path, content: str) -> None:
    """写文件（确保 mtime 更新）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    # 确保 mtime 变化（Windows 精度问题）
    future = time.time() + 1
    os.utime(path, (future, future))


def _touch_file(path: Path) -> None:
    """只更新 mtime，不改内容（测试 hash 去重）。"""
    future = time.time() + 2
    os.utime(path, (future, future))


# ============================================================
# 1. 修改检测（用户指定）
# ============================================================


def test_create_then_modify(watcher):
    """create md → modify → 生成 modified 事件。"""
    w, bus = watcher
    events_received: list[WorldChangeEvent] = []
    bus.subscribe(WorldChangeEvent, events_received.append)

    # 创建文件
    f = w.vault_path / "characters" / "张三.md"
    _write_file(f, "name: 张三")
    events = w.scan_once()
    assert len(events) == 1
    assert events[0].event_type == "created"
    assert events[0].path == "characters/张三.md"
    assert events[0].content_hash is not None
    assert len(events_received) == 1  # EventBus 也收到

    # 修改文件
    _write_file(f, "name: 张三\nage: 25")
    events = w.scan_once()
    assert len(events) == 1
    assert events[0].event_type == "modified"
    assert events[0].content_hash is not None
    assert len(events_received) == 2  # 累计 2 个事件


def test_multiple_files(watcher):
    """多文件并行检测：3 个新文件 → 3 个 created 事件。"""
    w, bus = watcher
    _write_file(w.vault_path / "a.md", "content a")
    _write_file(w.vault_path / "b.md", "content b")
    _write_file(w.vault_path / "sub" / "c.md", "content c")

    events = w.scan_once()
    assert len(events) == 3
    paths = {e.path for e in events}
    assert paths == {"a.md", "b.md", "sub/c.md"}
    for e in events:
        assert e.event_type == "created"


# ============================================================
# 2. 无变化跳过（用户指定 + T3 hash 去重）
# ============================================================


def test_no_change_no_event(watcher):
    """无变化 → 0 事件。"""
    w, _ = watcher
    events = w.scan_once()
    assert events == []


def test_hash_dedup_touch_only(watcher):
    """hash 去重：touch 只改 mtime 不改内容 → 0 事件。

    避免编辑器自动保存 / git checkout 产生无效版本。
    """
    w, _ = watcher
    f = w.vault_path / "test.md"
    _write_file(f, "hello")
    w.scan_once()  # created

    # touch：只改 mtime，不改内容
    _touch_file(f)
    events = w.scan_once()
    assert events == [], f"hash 未变不应产生事件，实际: {events}"


def test_hash_dedup_git_checkout(watcher):
    """git checkout 场景：内容被覆盖回旧版本 → hash 不变 → 0 事件。

    模拟：写 A → scan → 写 B → scan → 写回 A → scan → 0 事件（hash 回到 A）。
    """
    w, _ = watcher
    f = w.vault_path / "test.md"
    _write_file(f, "version A")
    w.scan_once()  # created (hash=A)

    _write_file(f, "version B")
    events = w.scan_once()
    assert len(events) == 1  # modified (hash=B)

    # 写回 A（git checkout 场景）
    _write_file(f, "version A")
    events = w.scan_once()
    # hash 回到 A，但 _state 中是 B → hash 变了（B→A）→ modified
    # 这是对的：git checkout 确实改变了内容（从 B 回到 A）
    assert len(events) == 1
    assert events[0].event_type == "modified"


# ============================================================
# 3. 删除检测（用户指定）
# ============================================================


def test_delete_emits_event(watcher):
    """delete file → deleted 事件。"""
    w, _ = watcher
    f = w.vault_path / "to_delete.md"
    _write_file(f, "content")
    w.scan_once()  # created

    f.unlink()
    events = w.scan_once()
    assert len(events) == 1
    assert events[0].event_type == "deleted"
    assert events[0].path == "to_delete.md"
    assert events[0].content_hash is None  # deleted 无 hash


def test_delete_all_then_empty(watcher):
    """删除全部文件后再次扫描 → 0 事件。"""
    w, _ = watcher
    f1 = w.vault_path / "a.md"
    f2 = w.vault_path / "b.md"
    _write_file(f1, "a")
    _write_file(f2, "b")
    w.scan_once()  # 2 created

    f1.unlink()
    f2.unlink()
    events = w.scan_once()
    assert len(events) == 2  # 2 deleted
    assert all(e.event_type == "deleted" for e in events)

    # 再扫一次 → 无变化
    events = w.scan_once()
    assert events == []


# ============================================================
# 4. 防抖（用户指定）
# ============================================================


def test_debounce_rapid_saves(watcher):
    """防抖：save save save → 1 modified 事件（轮询模式天然防抖）。

    3 次快速 save 发生在两次 scan_once 之间，只产生 1 个 modified 事件。
    """
    w, _ = watcher
    f = w.vault_path / "debounce.md"
    _write_file(f, "v0")
    w.scan_once()  # created

    # 连续 3 次保存（中间无 scan）
    _write_file(f, "v1")
    _write_file(f, "v2")
    _write_file(f, "v3")

    # 单次扫描 → 只看到最终状态 v3 → 1 个 modified 事件
    events = w.scan_once()
    assert len(events) == 1, f"防抖应合并为 1 个事件，实际: {len(events)}"
    assert events[0].event_type == "modified"
    assert events[0].content_hash is not None


def test_debounce_create_modify_same_scan(watcher):
    """防抖：同一 scan 窗口内 create + modify → 只 1 个 created 事件。

    文件在 baseline 后创建并多次修改，但都在同一 scan 窗口内 → 只看到 created。
    """
    w, _ = watcher
    f = w.vault_path / "fast_create.md"

    # 快速创建并修改（都在同一 scan 窗口）
    _write_file(f, "initial")
    _write_file(f, "modified")
    _write_file(f, "final")

    events = w.scan_once()
    # 文件不在 _state 中 → created（非 modified），只 1 个事件
    assert len(events) == 1
    assert events[0].event_type == "created"


# ============================================================
# 5. 移动检测
# ============================================================


def test_move_detection(watcher):
    """移动检测：delete A + create B（同 hash）→ moved 事件。"""
    w, _ = watcher
    old_file = w.vault_path / "old_name.md"
    _write_file(old_file, "same content")
    w.scan_once()  # created

    # 删除旧文件 + 创建新文件（同内容）
    old_file.unlink()
    new_file = w.vault_path / "new_name.md"
    _write_file(new_file, "same content")

    events = w.scan_once()
    assert len(events) == 1, f"应检测为 moved，实际: {events}"
    assert events[0].event_type == "moved"
    assert events[0].path == "new_name.md"
    assert events[0].old_path == "old_name.md"


def test_move_different_content_is_delete_plus_create(watcher):
    """不同内容的 delete + create → deleted + created（非 moved）。"""
    w, _ = watcher
    old_file = w.vault_path / "a.md"
    _write_file(old_file, "content A")
    w.scan_once()  # created

    old_file.unlink()
    new_file = w.vault_path / "b.md"
    _write_file(new_file, "content B")  # 不同内容

    events = w.scan_once()
    assert len(events) == 2
    types = {e.event_type for e in events}
    assert types == {"created", "deleted"}


# ============================================================
# 6. EventBus（M2.5 预留）
# ============================================================


def test_event_bus_subscribe_publish():
    """EventBus subscribe + publish → handler 收到事件。"""
    bus = EventBus()
    received: list[WorldChangeEvent] = []
    bus.subscribe(WorldChangeEvent, received.append)

    event = WorldChangeEvent(
        novel_id="n1", path="a.md", event_type="created", timestamp=time.time()
    )
    bus.publish(event)

    assert len(received) == 1
    assert received[0] is event


def test_event_bus_unsubscribe():
    """EventBus unsubscribe → handler 不再收到事件。"""
    bus = EventBus()
    received: list = []
    handler = received.append
    bus.subscribe(WorldChangeEvent, handler)

    bus.publish(
        WorldChangeEvent(novel_id="n", path="a", event_type="created", timestamp=0)
    )
    assert len(received) == 1

    bus.unsubscribe(WorldChangeEvent, handler)
    bus.publish(
        WorldChangeEvent(novel_id="n", path="b", event_type="modified", timestamp=0)
    )
    assert len(received) == 1  # 仍是 1，第二个事件未收到


def test_event_bus_multiple_handlers():
    """EventBus 多 handler → 全部收到。"""
    bus = EventBus()
    received_a: list = []
    received_b: list = []
    bus.subscribe(WorldChangeEvent, received_a.append)
    bus.subscribe(WorldChangeEvent, received_b.append)

    bus.publish(
        WorldChangeEvent(novel_id="n", path="a", event_type="created", timestamp=0)
    )
    assert len(received_a) == 1
    assert len(received_b) == 1


def test_event_bus_handler_exception_isolation():
    """硬约束 9：handler 异常不中断其他 handler。"""
    bus = EventBus()
    received: list = []

    def bad_handler(_):
        raise RuntimeError("故意崩溃")

    bus.subscribe(WorldChangeEvent, bad_handler)
    bus.subscribe(WorldChangeEvent, received.append)

    # bad_handler 崩溃，但 received.append 仍应执行
    bus.publish(
        WorldChangeEvent(novel_id="n", path="a", event_type="created", timestamp=0)
    )
    assert len(received) == 1  # 第二个 handler 仍收到


def test_event_bus_entity_version_created_event():
    """M2.5 预留：EntityVersionCreatedEvent 可订阅。"""
    bus = EventBus()
    received: list[EntityVersionCreatedEvent] = []
    bus.subscribe(EntityVersionCreatedEvent, received.append)

    event = EntityVersionCreatedEvent(
        novel_id="n1",
        entity_id="char_abc",
        version_id="ver_xyz",
        branch_id="main",
        version=5,
        change_type="modify",
    )
    bus.publish(event)

    assert len(received) == 1
    assert received[0].entity_id == "char_abc"
    assert received[0].version == 5


# ============================================================
# 7. 防御性编程（硬约束 6）
# ============================================================


def test_nonexistent_vault_returns_empty(tmp_path):
    """vault 不存在时 scan_once 返回空列表（不抛异常）。"""
    bus = EventBus()
    w = FileWatcher(
        novel_id="n",
        vault_path=tmp_path / "nonexistent",
        event_bus=bus,
    )
    assert w.scan_once() == []


def test_first_scan_no_events(vault):
    """首次扫描建立 baseline，不发 created 事件（避免启动时大量事件）。"""
    bus = EventBus()
    received: list[WorldChangeEvent] = []
    bus.subscribe(WorldChangeEvent, received.append)

    # vault 中已有文件
    _write_file(vault / "a.md", "content")
    _write_file(vault / "b.md", "content")

    w = FileWatcher(novel_id="n", vault_path=vault, event_bus=bus)
    events = w.scan_once()  # 首次扫描

    assert events == [], "首次扫描应只建 baseline，不发事件"
    assert received == []

    # 第二次扫描 → 无变化 → 0 事件
    events = w.scan_once()
    assert events == []


def test_file_pattern_filter(vault):
    """只监听 .md 文件，忽略 .txt 等。"""
    bus = EventBus()
    w = FileWatcher(
        novel_id="n", vault_path=vault, event_bus=bus,
        patterns=[".md"],
    )
    w.scan_once()  # baseline

    _write_file(vault / "note.md", "md content")
    _write_file(vault / "readme.txt", "txt content")

    events = w.scan_once()
    assert len(events) == 1
    assert events[0].path == "note.md"


# ============================================================
# 8. start/stop 后台线程
# ============================================================


def test_start_stop_background_monitoring(vault):
    """start/stop 后台线程：启动后自动检测文件变化。"""
    bus = EventBus()
    received: list[WorldChangeEvent] = []
    bus.subscribe(WorldChangeEvent, received.append)

    w = FileWatcher(
        novel_id="n", vault_path=vault, event_bus=bus, interval=0.05
    )
    w.start()
    try:
        # 创建文件
        _write_file(vault / "bg_test.md", "content")
        # 等待后台扫描检测（interval=0.05s，等 0.3s 足够）
        time.sleep(0.3)
        assert len(received) >= 1
        assert received[0].event_type == "created"
    finally:
        w.stop()

    # stop 后不再检测
    count_before = len(received)
    _write_file(vault / "after_stop.md", "content")
    time.sleep(0.2)
    assert len(received) == count_before  # 无新事件
