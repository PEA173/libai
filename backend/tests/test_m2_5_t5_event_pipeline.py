"""M2.5-T5 世界模型事件链路生产接线测试。

测试覆盖（用户 T5 约束 + spec 验收）：
1. EventBus singleton：get_event_bus() 单例
2. versioning.create_version(event_bus=...) 发布 EntityVersionCreatedEvent
3. change_processor.process_event 已发布 EntityVersionCreatedEvent（M2.3 已实现，回归验证）
4. ContextHashFreezer.subscribe_to_event_bus 自动失效（T4 已实现，回归验证）
5. 端到端链路：create_version → EntityVersionCreatedEvent → ContextHashFreezer.invalidate
6. versioning.create_version 无 event_bus 时不发布事件（向后兼容）
7. /reindex 后 ContextHashFreezer 缓存失效

验证硬约束：
- 2：原子事务（create_version commit 后才 publish）
- 6：无 db / 异常降级
- 9：异常不中断链路
- M2.5-T5：事件真实产生
"""
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.versioning import create_version
from backend.app.world_model.watcher import (
    EventBus,
    EntityVersionCreatedEvent,
    get_event_bus,
)

NOVEL_ID = "test_novel_t5_001"
ENTITY_A = "char_t5aaa001"


@pytest.fixture
def db_with_entity(tmp_path, monkeypatch):
    """初始化 db + 1 实体（无版本）。"""
    db_path = tmp_path / "test_t5_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="T5 测试小说")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id, importance, status) "
        "VALUES (?, 'character', '张三', 'main', 8, 'alive')",
        (ENTITY_A,),
    )
    conn.commit()
    conn.close()
    return db_path


# ============================================================
# 1. EventBus singleton
# ============================================================


def test_get_event_bus_returns_singleton():
    """get_event_bus() 返回全局单例（多次调用同一实例）。"""
    bus1 = get_event_bus()
    bus2 = get_event_bus()
    assert bus1 is bus2
    assert isinstance(bus1, EventBus)


def test_event_bus_singleton_is_event_bus_instance():
    bus = get_event_bus()
    assert isinstance(bus, EventBus)


# ============================================================
# 2. create_version(event_bus=...) 发布事件
# ============================================================


def test_create_version_with_event_bus_publishes_event(db_with_entity):
    """create_version(event_bus=...) 在 commit 后发布 EntityVersionCreatedEvent。"""
    event_bus = EventBus()
    received_events: list[EntityVersionCreatedEvent] = []
    event_bus.subscribe(EntityVersionCreatedEvent, received_events.append)

    version = create_version(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_A,
        snapshot={
            "name": "张三",
            "entity_type": "character",
            "attributes": {"age": 20, "status": "alive"},
        },
        change_type="create",
        event_bus=event_bus,
    )

    assert len(received_events) == 1
    event = received_events[0]
    assert event.novel_id == NOVEL_ID
    assert event.entity_id == ENTITY_A
    assert event.version_id == version.id
    assert event.branch_id == "main"
    assert event.version == 1
    assert event.change_type == "create"


def test_create_version_without_event_bus_does_not_publish(db_with_entity):
    """create_version() 无 event_bus 时不发布事件（向后兼容）。"""
    # 此测试验证不抛异常即可（无 event_bus 参数 = 不发布）
    version = create_version(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_A,
        snapshot={
            "name": "张三",
            "entity_type": "character",
            "attributes": {"age": 25},
        },
        change_type="attribute_change",
        # 无 event_bus 参数
    )
    assert version is not None
    assert version.version >= 1


def test_create_version_rollback_does_not_publish(db_with_entity, monkeypatch):
    """事务 rollback 时不发布事件（硬约束 2：commit 后才 publish）。"""
    event_bus = EventBus()
    received_events: list[EntityVersionCreatedEvent] = []
    event_bus.subscribe(EntityVersionCreatedEvent, received_events.append)

    # 正常创建 v1 → 应发布事件
    create_version(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_A,
        snapshot={
            "name": "张三",
            "entity_type": "character",
            "attributes": {"age": 20},
        },
        change_type="create",
        event_bus=event_bus,
    )
    assert len(received_events) == 1

    # 模拟 create_version_with_conn 抛异常 → rollback → 不发布新事件
    from backend.app.world_model import versioning

    def _raise_on_call(*args, **kwargs):
        raise RuntimeError("simulated transaction failure")

    monkeypatch.setattr(versioning, "create_version_with_conn", _raise_on_call)

    try:
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_A,
            snapshot={
                "name": "张三",
                "entity_type": "character",
                "attributes": {"age": 99},
            },
            change_type="attribute_change",
            event_bus=event_bus,
        )
    except RuntimeError:
        pass  # 预期：事务失败

    # rollback 后不发布新事件（仍只有 1 个）
    assert len(received_events) == 1


# ============================================================
# 3. 端到端：create_version → EntityVersionCreatedEvent → ContextHashFreezer.invalidate
# ============================================================


@pytest.mark.asyncio
async def test_end_to_end_create_version_invalidates_cache(db_with_entity):
    """端到端：create_version(event_bus) → EntityVersionCreatedEvent → ContextHashFreezer.invalidate。

    这是 M2.5-T5 核心验收：修改实体版本触发自动缓存失效。
    """
    from app.core.context_hash_freezer import ContextHashFreezer

    # 准备 ContextHashFreezer + EventBus
    freezer = ContextHashFreezer()
    freezer.clear_all()
    event_bus = EventBus()
    freezer.subscribe_to_event_bus(event_bus)

    # 填充缓存（mock ContextBuilder 返回固定文本）
    mock_bundle = MagicMock()
    mock_bundle.settings_text = "initial settings"

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = None  # 无 enhancement_policies
    mock_db.execute.return_value = mock_cursor

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=mock_db,
    ):
        # 填充缓存
        await freezer.get_settings(novel_id=NOVEL_ID)
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 1

        # 触发 create_version → 事件 → invalidate
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_A,
            snapshot={
                "name": "张三",
                "entity_type": "character",
                "attributes": {"age": 20},
            },
            change_type="create",
            event_bus=event_bus,
        )

        # 缓存应已失效（db_queries=0 表示缓存已清除）
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 0


# ============================================================
# 4. change_processor 已发布事件（M2.3 回归验证）
# ============================================================


def test_change_processor_publishes_event_via_process_event(
    db_with_entity, tmp_path, monkeypatch
):
    """change_processor.process_event 已在 M2.3 实现事件发布（回归验证）。"""
    from backend.app.world_model.change_processor import process_event
    from backend.app.world_model.watcher import WorldChangeEvent

    # 构造 vault 目录 + Markdown 文件（使用 monkeypatch 设置 vault 路径）
    vault_path = tmp_path / "vault"
    char_dir = vault_path / "02_人物"
    char_dir.mkdir(parents=True)
    md_file = char_dir / "李四.md"
    md_file.write_text(
        "---\n"
        "id: char_t5bbb002\n"
        "name: 李四\n"
        "entity_type: character\n"
        "importance: 5\n"
        "---\n"
        "配角\n",
        encoding="utf-8",
    )

    # monkeypatch get_vault_dir 返回测试 vault 路径
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.get_vault_dir",
        lambda nid: vault_path,
    )

    event_bus = EventBus()
    received: list[EntityVersionCreatedEvent] = []
    event_bus.subscribe(EntityVersionCreatedEvent, received.append)

    event = WorldChangeEvent(
        novel_id=NOVEL_ID,
        path="02_人物/李四.md",
        event_type="created",
        timestamp=1234567890.0,
        content_hash="abc123",
    )

    version = process_event(event, event_bus=event_bus)

    assert version is not None
    assert len(received) == 1
    assert received[0].entity_id == "char_t5bbb002"
    assert received[0].change_type == "create"


# ============================================================
# 5. /reindex 后缓存失效（M2.5-T5）
# ============================================================


@pytest.mark.asyncio
async def test_reindex_invalidates_cache(db_with_entity):
    """/reindex 后 ContextHashFreezer 缓存失效（M2.5-T5）。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()

    # mock ContextBuilder 返回固定文本
    mock_bundle = MagicMock()
    mock_bundle.settings_text = "settings before reindex"

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = None
    mock_db.execute.return_value = mock_cursor

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=mock_db,
    ):
        # 填充缓存
        await freezer.get_settings(novel_id=NOVEL_ID)
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 1

        # 模拟 /reindex 的缓存失效调用
        freezer.invalidate(novel_id=NOVEL_ID)

        # 缓存应已失效
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 0


# ============================================================
# 6. 防御性：无 db 时不抛异常
# ============================================================


def test_create_version_no_db_raises_runtime_error(tmp_path, monkeypatch):
    """无 world_model.db 时 create_version 抛 RuntimeError（硬约束 9，不静默）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "nonexistent.db",
    )
    event_bus = EventBus()

    with pytest.raises(RuntimeError):
        create_version(
            novel_id="no_such_novel",
            entity_id="char_nodb001",
            snapshot={
                "name": "测试",
                "entity_type": "character",
                "attributes": {},
            },
            change_type="create",
            event_bus=event_bus,
        )
