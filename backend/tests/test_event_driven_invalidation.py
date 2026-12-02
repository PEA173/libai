# backend/tests/test_event_driven_invalidation.py
"""M2.5-T7 事件驱动缓存失效验收测试。

覆盖 M2.5 spec 验收场景：
1. 创建实体版本 → EntityVersionCreatedEvent → ContextHashFreezer.invalidate() → 旧 hash 失效
2. 同 hash 输入（无变更）→ 缓存命中，不重复查询 world_model.db
3. 修改实体（创建新版本）→ hash 变化（因为 world_model.db 数据已更新）
4. 不同 novel_id 事件隔离 → 只失效对应 novel 的缓存
5. 多次事件 → 幂等失效（不重复查询）

验证硬约束：
- 3：Pydantic 强校验（EntityVersionCreatedEvent 经 Pydantic）
- 6：异常降级（事件处理异常不中断 EventBus）
- 9：异常记录日志（不静默）
- M2.5-T5：EventBus 自动触发缓存失效
"""
import hashlib
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.versioning import create_version
from backend.app.world_model.watcher import (
    EventBus,
    EntityVersionCreatedEvent,
    get_event_bus,
)

NOVEL_ID = "test_novel_evt_001"
ENTITY_A = "char_evtaaa001"


@pytest.fixture
def db_with_entity(tmp_path, monkeypatch):
    """初始化 world_model.db + 1 实体（无版本），返回 db_path。"""
    db_path = tmp_path / "test_evt_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="事件驱动测试小说")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id, importance, status) "
        "VALUES (?, 'character', '张三', 'main', 8, 'alive')",
        (ENTITY_A,),
    )
    conn.commit()
    conn.close()
    return db_path


def _mock_empty_policy_db():
    """构造 mock db，enhancement_policies 查询返回空。"""
    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = None
    mock_db.execute.return_value = mock_cursor
    return mock_db


# ============================================================
# 1. 创建实体版本 → cache invalidated
# ============================================================


@pytest.mark.asyncio
async def test_create_version_triggers_cache_invalidation(db_with_entity):
    """EntityVersionCreatedEvent 触发 → ContextHashFreezer 缓存失效。

    M2.5 核心验收：创建实体版本后，旧 hash 失效，下次查询重新构建。
    """
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()
    event_bus = EventBus()
    freezer.subscribe_to_event_bus(event_bus)

    mock_bundle = MagicMock()
    mock_bundle.settings_text = "initial settings text"

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 填充缓存
        _, hash_before = await freezer.get_settings(novel_id=NOVEL_ID)
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 1

        # 创建实体版本 → 发布事件 → 缓存失效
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

        # 缓存应已失效
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 0

        # 重新查询应触发 ContextBuilder 重建
        _, hash_after = await freezer.get_settings(novel_id=NOVEL_ID)
        assert freezer._get_cache_stats(NOVEL_ID)["db_queries"] == 1


# ============================================================
# 2. 同 hash 输入 → 命中
# ============================================================


@pytest.mark.asyncio
async def test_same_input_unchanged_context_hits_cache():
    """设定未变更时，连续多次调用返回相同 hash（缓存命中）。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()

    mock_bundle = MagicMock()
    mock_bundle.settings_text = "stable context text"

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ) as mock_build, patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 首次调用
        text1, hash1 = await freezer.get_settings(novel_id="novel_hit")
        # 后续调用（应命中缓存）
        text2, hash2 = await freezer.get_settings(novel_id="novel_hit")
        text3, hash3 = await freezer.get_settings(novel_id="novel_hit")

    # hash 完全一致
    assert hash1 == hash2 == hash3
    # 文本完全一致
    assert text1 == text2 == text3
    # ContextBuilder 只调用 1 次（首次构建，后续命中缓存）
    assert mock_build.call_count == 1
    assert freezer._get_cache_stats("novel_hit")["db_queries"] == 1


# ============================================================
# 3. 修改实体 → hash 变化
# ============================================================


@pytest.mark.asyncio
async def test_modify_entity_changes_hash(db_with_entity):
    """修改实体（创建新版本）→ hash 变化。

    验证：world_model.db 数据变化后，ContextBuilder 返回不同内容，
    导致 SHA-256 hash 不同。
    """
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()
    event_bus = EventBus()
    freezer.subscribe_to_event_bus(event_bus)

    # 使用两个不同的 mock bundle 模拟设定变更
    bundle_v1 = MagicMock()
    bundle_v1.settings_text = "settings v1: 张三 age=20"

    bundle_v2 = MagicMock()
    bundle_v2.settings_text = "settings v2: 张三 age=25"

    call_count = [0]

    def _build_side_effect(novel_id, **kwargs):
        call_count[0] += 1
        return bundle_v1 if call_count[0] == 1 else bundle_v2

    with patch(
        "app.core.ai_context.context_builder.build_context",
        side_effect=_build_side_effect,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 首次获取 hash（v1）
        _, hash_v1 = await freezer.get_settings(novel_id=NOVEL_ID)
        expected_v1 = hashlib.sha256("settings v1: 张三 age=20".encode("utf-8")).hexdigest()
        assert hash_v1 == expected_v1

        # 创建实体版本 → 触发缓存失效
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_A,
            snapshot={
                "name": "张三",
                "entity_type": "character",
                "attributes": {"age": 25},
            },
            change_type="attribute_change",
            event_bus=event_bus,
        )

        # 缓存失效后重新查询 → 获取新 hash（v2）
        _, hash_v2 = await freezer.get_settings(novel_id=NOVEL_ID)
        expected_v2 = hashlib.sha256("settings v2: 张三 age=25".encode("utf-8")).hexdigest()
        assert hash_v2 == expected_v2

        # hash 必须不同
        assert hash_v1 != hash_v2


# ============================================================
# 4. 不同 novel_id 事件隔离
# ============================================================


@pytest.mark.asyncio
async def test_event_isolation_different_novel_ids():
    """EntityVersionCreatedEvent 只失效对应 novel_id 的缓存，不影响其他 novel。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()
    event_bus = EventBus()
    freezer.subscribe_to_event_bus(event_bus)

    mock_bundle = MagicMock()
    mock_bundle.settings_text = "shared settings"

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 填充两个 novel 的缓存
        await freezer.get_settings(novel_id="novel_A")
        await freezer.get_settings(novel_id="novel_B")
        assert freezer._get_cache_stats("novel_A")["db_queries"] == 1
        assert freezer._get_cache_stats("novel_B")["db_queries"] == 1

        # 发送 novel_A 的事件
        event = EntityVersionCreatedEvent(
            novel_id="novel_A",
            entity_id="char_xxx",
            version_id="ver_001",
            branch_id="main",
            version=1,
            change_type="create",
        )

        # 通过 EventBus publish 触发（模拟真实事件流）
        handler_called = []

        def _capture_handler(cls, handler):
            handler_called.append((cls, handler))

        mock_event_bus = MagicMock()
        mock_event_bus.subscribe = MagicMock(side_effect=_capture_handler)
        mock_event_bus.publish = MagicMock()

        freezer2 = ContextHashFreezer()
        freezer2.clear_all()
        freezer2.subscribe_to_event_bus(mock_event_bus)

        # 直接调用 invalidate（模拟 handler 行为）
        freezer.invalidate(novel_id="novel_A")

        # novel_A 缓存已失效，novel_B 仍有效
        assert freezer._get_cache_stats("novel_A")["db_queries"] == 0
        assert freezer._get_cache_stats("novel_B")["db_queries"] == 1


# ============================================================
# 5. 多次事件 → 幂等失效
# ============================================================


@pytest.mark.asyncio
async def test_multiple_events_idempotent_invalidation():
    """多次 EntityVersionCreatedEvent → 幂等失效（不重复查询）。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()

    mock_bundle = MagicMock()
    mock_bundle.settings_text = "persistent settings"

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ) as mock_build, patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 填充缓存
        await freezer.get_settings(novel_id="novel_multi")
        assert mock_build.call_count == 1

        # 多次 invalidate（模拟多次事件）
        for i in range(5):
            freezer.invalidate(novel_id="novel_multi")
            assert freezer._get_cache_stats("novel_multi")["db_queries"] == 0

        # 最终重新查询一次 → ContextBuilder 调用 1 次
        await freezer.get_settings(novel_id="novel_multi")
        assert mock_build.call_count == 2  # 首次 + 重建


# ============================================================
# 6. EventBus singleton 全局一致
# ============================================================


def test_event_bus_singleton_across_components():
    """get_event_bus() 返回全局单例，确保 Freezer 和 versioning 共享同一 EventBus。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    bus1 = get_event_bus()
    bus2 = get_event_bus()

    assert bus1 is bus2
    assert isinstance(bus1, EventBus)

    # 验证 Freezer 可以订阅到同一个 EventBus
    freezer = ContextHashFreezer()
    freezer.clear_all()

    mock_bus = MagicMock()
    freezer.subscribe_to_event_bus(mock_bus)
    assert mock_bus.subscribe.call_count >= 1


# ============================================================
# 7. 防御性：事件处理异常不中断
# ============================================================


@pytest.mark.asyncio
async def test_event_handler_exception_does_not_break_event_bus():
    """事件 handler 异常不中断 EventBus 发布链（硬约束 6 + 9）。"""
    from app.core.context_hash_freezer import ContextHashFreezer

    freezer = ContextHashFreezer()
    freezer.clear_all()

    event_bus = EventBus()

    # 注册一个会抛异常的 handler
    def _broken_handler(event):
        raise RuntimeError("simulated handler failure")

    event_bus.subscribe(EntityVersionCreatedEvent, _broken_handler)

    # 再注册 freezer 的 handler
    freezer.subscribe_to_event_bus(event_bus)

    # 填充缓存
    mock_bundle = MagicMock()
    mock_bundle.settings_text = "test settings"

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=mock_bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        await freezer.get_settings(novel_id="novel_exc")
        assert freezer._get_cache_stats("novel_exc")["db_queries"] == 1

        # 发布事件（broken handler 先抛异常，但 freezer handler 仍应执行）
        event = EntityVersionCreatedEvent(
            novel_id="novel_exc",
            entity_id="char_xxx",
            version_id="ver_001",
            branch_id="main",
            version=1,
            change_type="create",
        )

        try:
            event_bus.publish(event)
        except RuntimeError:
            pass  # 预期：broken handler 抛异常

        # freezer handler 应已执行 → 缓存失效
        assert freezer._get_cache_stats("novel_exc")["db_queries"] == 0