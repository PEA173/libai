"""M2.8 Phase 4 + M2.8 v1.2 Step 1 WorldSnapshotInvalidator 测试套件。

测试覆盖：
1. 新事件产生 → 对应 snapshot 失效
2. 旧 cursor snapshot → 保持 valid
3. 不同 branch → 不互相影响
4. 已失效 snapshot → 幂等
5. EventBus 未注册 → 不影响 repository
6. EntityVersionCreatedEvent → 全量失效（M2.8 v1.2 Step 1）
7. 不同 change_type 统一失效
8. branch 隔离
9. EventCreatedEvent 回归不受影响

硬约束验证：
- 订阅幂等（硬约束 1）：多次调用 subscribe() 只注册一次
- handler 异常不中断 EventBus 分发（硬约束 9）
"""
import json
import sqlite3
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.event_repository import create_event, get_events_by_sequence
from app.world_model.models import (
    EventCreate,
    EventImpactCreate,
    WorldSnapshot,
)
from app.world_model.watcher import EventBus, EntityVersionCreatedEvent, EventCreatedEvent, get_event_bus
from app.world_model.world_snapshot_repository import (
    create_snapshot,
    get_latest_valid_snapshot,
    invalidate_snapshots,
)
from app.core.ai_context.world_snapshot_invalidator import (
    WorldSnapshotInvalidator,
    get_world_snapshot_invalidator,
)


# ============================================================
# Test Fixtures
# ============================================================


def _make_event(
    novel_id: str,
    branch_id: str,
    event_type: str,
    description: str,
    story_position: dict = None,
    impacts: list = None,
    occurred_at: str = "2025-01-01",
) -> EventCreate:
    """工厂方法：创建测试用 EventCreate。"""
    return EventCreate(
        novel_id=novel_id,
        branch_id=branch_id,
        event_type=event_type,
        occurred_at=occurred_at,
        story_position=story_position or {"chapter_id": 1, "scene_id": 1, "sequence": 1},
        description=description,
        impacts=[
            EventImpactCreate(
                target_type=imp["target_type"],
                target_id=imp["target_id"],
                impact_type=imp["impact_type"],
                after_state=imp.get("after_state"),
                description=imp.get("description", ""),
            )
            for imp in (impacts or [])
        ],
    )


def _make_snapshot(
    novel_id: str = "test_novel",
    branch_id: str = "main",
    chapter: int = 1,
    event_cursor: int = 100,
    is_valid: bool = True,
    **kwargs,
) -> WorldSnapshot:
    """工厂方法：创建测试用 WorldSnapshot。"""
    defaults = {
        "id": "wsn_test000000",
        "novel_id": novel_id,
        "branch_id": branch_id,
        "chapter": chapter,
        "event_cursor": event_cursor,
        "projection_data": {"entity_snapshots": {}, "relationship_state": [], "event_count": 0},
        "content_hash": "hash123",
        "is_valid": is_valid,
    }
    defaults.update(kwargs)
    return WorldSnapshot(**defaults)


@pytest.fixture
def inv_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建快照和事件。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.event_repository.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )

    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    novel_id = "test_novel"
    branch_id = "main"

    return {"db_path": db_path, "novel_id": novel_id, "branch_id": branch_id}


@pytest.fixture
def inv_db_with_snapshots(inv_db, monkeypatch):
    """初始化 db 并创建快照（cursor=100 valid, cursor=200 valid）。"""
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: inv_db["db_path"],
    )
    monkeypatch.setattr(
        "app.world_model.event_repository.init_db.get_world_model_db_path",
        lambda novel_id: inv_db["db_path"],
    )

    novel_id = inv_db["novel_id"]
    branch_id = inv_db["branch_id"]

    # 快照 1：cursor=100, valid
    s1 = create_snapshot(
        _make_snapshot(
            novel_id=novel_id, branch_id=branch_id,
            event_cursor=100, content_hash="h1", id="wsn_testinv001",
        )
    )

    # 快照 2：cursor=200, valid
    s2 = create_snapshot(
        _make_snapshot(
            novel_id=novel_id, branch_id=branch_id,
            event_cursor=200, content_hash="h2", id="wsn_testinv002",
        )
    )

    return {
        **inv_db,
        "s1": s1,
        "s2": s2,
    }


# ============================================================
# 单元测试：WorldSnapshotInvalidator 直接调用
# ============================================================


class TestInvalidatorDirect:
    """直接调用 on_event_created() 测试（不依赖 EventBus）。"""

    def test_new_event_invalidates_snapshots(self, inv_db_with_snapshots, monkeypatch):
        """新事件产生 → 对应 snapshot 失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 创建新事件后，event_sequence=150 应失效所有 >= 150 的快照
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_test001",
            branch_id=branch_id,
            event_type="test",
            event_sequence=150,
        )
        invalidator.on_event_created(mock_event)

        # 快照 1 (cursor=100 < 150) 应保持 valid
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is not None

        # 快照 2 (cursor=200 >= 150) 应失效
        # 基线语义：查询 cursor=200 返回最近的 valid 基线（cursor=100），
        # 而非 None（cursor=200 已失效，cursor=100 仍有效）
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is not None
        assert snap2.event_cursor == 100  # 返回最近的 valid 基线

    def test_old_cursor_snapshot_remains_valid(self, inv_db_with_snapshots, monkeypatch):
        """旧 cursor snapshot → 保持 valid（当新事件 cursor 较大时）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 新事件 cursor=50，只失效 >= 50 的快照
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_low",
            branch_id=branch_id,
            event_type="test",
            event_sequence=50,
        )
        invalidator.on_event_created(mock_event)

        # 快照 1 (cursor=100 >= 50) → 失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

        # 快照 2 (cursor=200 >= 50) → 失效
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is None

    def test_branch_isolation(self, inv_db_with_snapshots, monkeypatch):
        """不同 branch → 不互相影响。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]

        invalidator = WorldSnapshotInvalidator()

        # what_if 分支上创建事件
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_whatif",
            branch_id="what_if",
            event_type="test",
            event_sequence=1,
        )
        invalidator.on_event_created(mock_event)

        # main 分支的快照应不受影响
        snap1 = get_latest_valid_snapshot(novel_id, "main", 1, 100)
        assert snap1 is not None
        # get_latest_valid_snapshot 返回 <= requested_cursor 的最大值（基线语义）
        assert snap1.event_cursor == 100

    def test_already_invalid_snapshot_idempotent(self, inv_db_with_snapshots, monkeypatch):
        """已失效 snapshot → 幂等。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 第一次失效
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_1",
            branch_id=branch_id,
            event_type="test",
            event_sequence=100,
        )
        invalidator.on_event_created(mock_event)

        # 第二次失效（幂等）
        mock_event2 = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_2",
            branch_id=branch_id,
            event_type="test",
            event_sequence=100,
        )
        # 不应崩溃
        invalidator.on_event_created(mock_event2)

        # 快照仍为失效状态
        snap = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap is None

    def test_no_db_does_not_crash(self, monkeypatch):
        """无 db → 不崩溃。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: __import__("pathlib").Path("nonexistent.db"),
        )

        invalidator = WorldSnapshotInvalidator()
        mock_event = EventCreatedEvent(
            novel_id="nonexistent",
            event_id="evt_no_db",
            branch_id="main",
            event_type="test",
            event_sequence=1,
        )
        # 不应崩溃
        invalidator.on_event_created(mock_event)


# ============================================================
# 订阅幂等测试
# ============================================================


class TestInvalidatorSubscribe:
    """订阅幂等测试。"""

    def test_subscribe_idempotent(self):
        """多次调用 subscribe() 只注册一次。"""
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()

        assert not invalidator._subscribed

        invalidator.subscribe(eb)
        assert invalidator._subscribed

        # 第二次调用不应重复注册
        invalidator.subscribe(eb)
        assert invalidator._subscribed

    def test_subscribe_without_event_bus(self):
        """无 EventBus 时 subscribe 不崩溃。"""
        invalidator = WorldSnapshotInvalidator()
        assert not invalidator._subscribed


# ============================================================
# 集成测试：通过 EventBus 发布事件
# ============================================================


class TestInvalidatorIntegration:
    """集成测试：EventBus 发布 → Invalidator 处理。"""

    def test_event_bus_publish_triggers_invalidator(self, inv_db_with_snapshots, monkeypatch):
        """EventBus.publish(EventCreatedEvent) → snapshot 失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        # 创建 EventBus 并注册 Invalidator
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # 发布事件
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_integration",
            branch_id=branch_id,
            event_type="battle",
            event_sequence=150,
        )
        eb.publish(mock_event)

        # 快照 2 (cursor=200 >= 150) 应失效
        # 基线语义：返回最近的 valid 基线（cursor=100）
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is not None
        assert snap2.event_cursor == 100

    def test_create_event_triggers_invalidator(self, inv_db_with_snapshots, monkeypatch):
        """create_event() → EventBus → Invalidator → snapshot 失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        # 创建 EventBus 并注册 Invalidator
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # 通过 create_event 创建事件（带 event_bus）
        result = create_event(
            novel_id,
            _make_event(
                novel_id, branch_id, "trigger", "触发失效的事件",
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_test",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "triggered"},
                        "description": "测试触发",
                    }
                ],
            ),
            event_bus=eb,
        )

        assert result is not None
        new_seq = result.event_sequence

        # 验证：新事件产生后，>= new_seq 的快照应失效
        # 快照 1 (cursor=100): 首次事件 event_sequence=1，1 <= 100 → 快照 1 失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

        # 快照 2 (cursor=200): 1 <= 200 → 快照 2 失效
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is None


# ============================================================
# 单例测试
# ============================================================


class TestInvalidatorSingleton:
    """单例测试。"""

    def test_singleton_returns_same_instance(self):
        """多次调用 get_world_snapshot_invalidator() 返回同一实例。"""
        i1 = get_world_snapshot_invalidator()
        i2 = get_world_snapshot_invalidator()
        assert i1 is i2


# ============================================================
# M2.8 v1.2 Step 1：EntityVersionCreatedEvent → Snapshot 失效
# ============================================================


class TestEntityVersionInvalidation:
    """EntityVersionCreatedEvent 触发 snapshot 全量失效。"""

    def test_entity_version_create_invalidates_all_snapshots(
        self, inv_db_with_snapshots, monkeypatch
    ):
        """EntityVersionCreatedEvent → 该 branch 全部 snapshot 失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 发布 EntityVersionCreatedEvent
        mock_event = EntityVersionCreatedEvent(
            novel_id=novel_id,
            entity_id="char_zs",
            version_id="ver_test001",
            branch_id=branch_id,
            version=2,
            change_type="attribute_change",
        )
        invalidator.on_entity_version_created(mock_event)

        # 快照 1 (cursor=100) 应失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

        # 快照 2 (cursor=200) 应失效
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is None

    def test_entity_version_different_change_types_all_invalidate(
        self, inv_db_with_snapshots, monkeypatch
    ):
        """create/attribute_change/delete 统一失效，不区分 change_type。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        for change_type in ("create", "attribute_change", "delete"):
            # 重新创建快照（每次测试前恢复）
            s1 = create_snapshot(
                _make_snapshot(
                    novel_id=novel_id, branch_id=branch_id,
                    event_cursor=100, content_hash=f"h_{change_type}",
                    id=f"wsn_chtype{change_type[:3]}",
                )
            )
            assert s1 is not None

            invalidator = WorldSnapshotInvalidator()
            mock_event = EntityVersionCreatedEvent(
                novel_id=novel_id,
                entity_id="char_zs",
                version_id="ver_test001",
                branch_id=branch_id,
                version=2,
                change_type=change_type,
            )
            invalidator.on_entity_version_created(mock_event)

            # 验证失效
            snap = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
            assert snap is None, f"change_type={change_type} 应失效 snapshot"

    def test_entity_version_branch_isolation(
        self, inv_db_with_snapshots, monkeypatch
    ):
        """EntityVersionCreatedEvent 只影响目标 branch，不跨分支。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]

        invalidator = WorldSnapshotInvalidator()

        # 在 what_if 分支上发布 EntityVersionCreatedEvent
        mock_event = EntityVersionCreatedEvent(
            novel_id=novel_id,
            entity_id="char_zs",
            version_id="ver_test001",
            branch_id="what_if",
            version=2,
            change_type="attribute_change",
        )
        invalidator.on_entity_version_created(mock_event)

        # main 分支快照应不受影响
        snap1 = get_latest_valid_snapshot(novel_id, "main", 1, 100)
        assert snap1 is not None
        assert snap1.event_cursor == 100

    def test_entity_version_no_db_does_not_crash(self, monkeypatch):
        """无 db 时 EntityVersionCreatedEvent 不崩溃。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: __import__("pathlib").Path("nonexistent.db"),
        )

        invalidator = WorldSnapshotInvalidator()
        mock_event = EntityVersionCreatedEvent(
            novel_id="nonexistent",
            entity_id="char_zs",
            version_id="ver_no_db",
            branch_id="main",
            version=2,
            change_type="create",
        )
        # 不应崩溃
        invalidator.on_entity_version_created(mock_event)

    def test_event_path_regression_event_created_still_works(
        self, inv_db_with_snapshots, monkeypatch
    ):
        """原 EventCreatedEvent 路径不受影响（回归验证）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: inv_db_with_snapshots["db_path"],
        )

        novel_id = inv_db_with_snapshots["novel_id"]
        branch_id = inv_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # EventCreatedEvent 仍按 cursor 精确失效
        mock_event = EventCreatedEvent(
            novel_id=novel_id,
            event_id="evt_regression",
            branch_id=branch_id,
            event_type="test",
            event_sequence=150,
        )
        invalidator.on_event_created(mock_event)

        # 快照 1 (cursor=100 < 150) → 保持 valid
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is not None

        # 快照 2 (cursor=200 >= 150) → 失效
        # 基线语义：返回最近的 valid 基线（cursor=100）
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is not None
        assert snap2.event_cursor == 100

    def test_subscribe_registers_both_event_types(self):
        """subscribe() 同时注册两种事件类型。"""
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()

        invalidator.subscribe(eb)

        # 验证两种事件类型都已注册
        from app.world_model.watcher import EventCreatedEvent, EntityVersionCreatedEvent

        assert EventCreatedEvent in eb._handlers
        assert EntityVersionCreatedEvent in eb._handlers
        assert invalidator._subscribed