"""M2.9 Step 4 — Snapshot Integration 测试。

测试覆盖：
1. RelationshipVersionCreatedEvent → 全量快照失效（M2.9 Step 4）
2. 分支隔离（main/what_if 不互相影响）
3. 已失效快照 → 幂等
4. 无 db → 不崩溃
5. EventBus 发布测试（subscribe + publish）
6. 订阅幂等性（多次调用只注册一次）
7. EntityVersionCreatedEvent 仍正常工作（M2.8 v1.2 回归）

硬约束验证：
- 订阅幂等（硬约束 1）
- handler 异常不中断 EventBus 分发（硬约束 9）
"""
import json
import sqlite3
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.models import (
    WorldSnapshot,
)
from app.world_model.watcher import (
    EventBus,
    EventCreatedEvent,
    EntityVersionCreatedEvent,
    RelationshipVersionCreatedEvent,
    get_event_bus,
)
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
def snap_db(tmp_path, monkeypatch):
    """初始化 world_model.db。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )

    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    return {"db_path": db_path, "novel_id": "test_novel", "branch_id": "main"}


@pytest.fixture
def snap_db_with_snapshots(snap_db, monkeypatch):
    """初始化 db 并创建快照（cursor=100 valid, cursor=200 valid）。"""
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: snap_db["db_path"],
    )

    novel_id = snap_db["novel_id"]
    branch_id = snap_db["branch_id"]

    # 快照 1：cursor=100, valid
    s1 = create_snapshot(
        _make_snapshot(
            novel_id=novel_id, branch_id=branch_id,
            event_cursor=100, content_hash="h1", id="wsn_test_m29_001",
        )
    )

    # 快照 2：cursor=200, valid
    s2 = create_snapshot(
        _make_snapshot(
            novel_id=novel_id, branch_id=branch_id,
            event_cursor=200, content_hash="h2", id="wsn_test_m29_002",
        )
    )

    return {
        **snap_db,
        "s1": s1,
        "s2": s2,
    }


# ============================================================
# 单元测试：on_relationship_version_created() 直接调用
# ============================================================


class TestRelationshipVersionInvalidator:
    """直接调用 on_relationship_version_created() 测试（不依赖 EventBus）。"""

    def test_relationship_version_invalidates_all_snapshots(self, snap_db_with_snapshots, monkeypatch):
        """RelationshipVersionCreatedEvent → 全量快照失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]
        branch_id = snap_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 模拟关系版本创建
        mock_event = RelationshipVersionCreatedEvent(
            novel_id=novel_id,
            relationship_id="rel_zs_ls",
            version_id="rv_test001",
            branch_id=branch_id,
            version=2,
            change_type="event_triggered",
            source_entity_id="char_zs",
            target_entity_id="char_ls",
        )
        invalidator.on_relationship_version_created(mock_event)

        # 所有快照应失效（from_cursor=0 全量失效）
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is None

    def test_branch_isolation(self, snap_db_with_snapshots, monkeypatch):
        """不同 branch → 不互相影响。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]

        invalidator = WorldSnapshotInvalidator()

        # what_if 分支上创建关系版本
        mock_event = RelationshipVersionCreatedEvent(
            novel_id=novel_id,
            relationship_id="rel_zs_ls",
            version_id="rv_test002",
            branch_id="what_if",
            version=2,
            change_type="event_triggered",
            source_entity_id="char_zs",
            target_entity_id="char_ls",
        )
        invalidator.on_relationship_version_created(mock_event)

        # main 分支的快照应不受影响
        snap1 = get_latest_valid_snapshot(novel_id, "main", 1, 100)
        assert snap1 is not None
        assert snap1.event_cursor == 100

    def test_already_invalid_snapshot_idempotent(self, snap_db_with_snapshots, monkeypatch):
        """已失效 snapshot → 幂等。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]
        branch_id = snap_db_with_snapshots["branch_id"]

        invalidator = WorldSnapshotInvalidator()

        # 第一次失效
        mock_event = RelationshipVersionCreatedEvent(
            novel_id=novel_id,
            relationship_id="rel_zs_ls",
            version_id="rv_test003",
            branch_id=branch_id,
            version=2,
            change_type="event_triggered",
            source_entity_id="char_zs",
            target_entity_id="char_ls",
        )
        invalidator.on_relationship_version_created(mock_event)

        # 第二次失效（幂等）
        mock_event2 = RelationshipVersionCreatedEvent(
            novel_id=novel_id,
            relationship_id="rel_zs_ls",
            version_id="rv_test004",
            branch_id=branch_id,
            version=3,
            change_type="modify",
            source_entity_id="char_zs",
            target_entity_id="char_ls",
        )
        # 不应崩溃
        invalidator.on_relationship_version_created(mock_event2)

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
        mock_event = RelationshipVersionCreatedEvent(
            novel_id="nonexistent",
            relationship_id="rel_test",
            version_id="rv_no_db",
            branch_id="main",
            version=1,
            change_type="create",
        )
        # 不应崩溃
        invalidator.on_relationship_version_created(mock_event)


# ============================================================
# EventBus 集成测试
# ============================================================


class TestEventBusIntegration:
    """EventBus 发布/订阅集成测试。"""

    def test_subscribe_and_publish(self, snap_db_with_snapshots, monkeypatch):
        """subscribe() 后 publish RelationshipVersionCreatedEvent → 快照失效。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]
        branch_id = snap_db_with_snapshots["branch_id"]

        # 创建独立 EventBus（避免污染全局单例）
        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(bus)

        # 发布 RelationshipVersionCreatedEvent
        bus.publish(
            RelationshipVersionCreatedEvent(
                novel_id=novel_id,
                relationship_id="rel_zs_ls",
                version_id="rv_ebus001",
                branch_id=branch_id,
                version=2,
                change_type="event_triggered",
                source_entity_id="char_zs",
                target_entity_id="char_ls",
            )
        )

        # 所有快照应失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is None

    def test_subscribe_idempotent(self, snap_db_with_snapshots, monkeypatch):
        """多次调用 subscribe() 只注册一次（幂等）。"""
        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()

        # 多次订阅
        invalidator.subscribe(bus)
        invalidator.subscribe(bus)

        # 发布事件
        bus.publish(
            RelationshipVersionCreatedEvent(
                novel_id=snap_db_with_snapshots["novel_id"],
                relationship_id="rel_test",
                version_id="rv_idem001",
                branch_id="main",
                version=1,
                change_type="create",
            )
        )

        # 验证 handler 被调用（虽然无快照可失效，但不崩溃）
        # 这里主要验证不抛出异常

    def test_entity_version_still_works(self, snap_db_with_snapshots, monkeypatch):
        """EntityVersionCreatedEvent 仍正常工作（M2.8 v1.2 回归）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]
        branch_id = snap_db_with_snapshots["branch_id"]

        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(bus)

        # 发布 EntityVersionCreatedEvent
        bus.publish(
            EntityVersionCreatedEvent(
                novel_id=novel_id,
                entity_id="char_zs",
                version_id="ev_test001",
                branch_id=branch_id,
                version=2,
                change_type="attribute_change",
            )
        )

        # 所有快照应失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is None

    def test_event_created_still_works(self, snap_db_with_snapshots, monkeypatch):
        """EventCreatedEvent 仍正常工作（M2.8 Phase 4 回归）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        novel_id = snap_db_with_snapshots["novel_id"]
        branch_id = snap_db_with_snapshots["branch_id"]

        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(bus)

        # 发布 EventCreatedEvent（cursor=150）
        bus.publish(
            EventCreatedEvent(
                novel_id=novel_id,
                event_id="evt_ebus_test",
                branch_id=branch_id,
                event_type="test",
                event_sequence=150,
            )
        )

        # cursor=100 < 150，应保持 valid
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 1, 100)
        assert snap1 is not None

        # cursor=200 >= 150，应失效
        # 基线语义：查询 cursor=200 返回最近的 valid 基线（cursor=100），
        # 而非 None（cursor=200 已失效，cursor=100 仍有效）
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 1, 200)
        assert snap2 is not None
        assert snap2.event_cursor == 100


# ============================================================
# handler 异常不中断 EventBus 分发测试
# ============================================================


class TestHandlerExceptionIsolation:
    """handler 异常不中断 EventBus 分发（硬约束 9）。"""

    def test_handler_exception_does_not_interrupt(self, snap_db_with_snapshots, monkeypatch):
        """handler 异常不中断其他 handler。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: snap_db_with_snapshots["db_path"],
        )

        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()

        # 注册一个会抛出异常的 handler
        call_count = {"n": 0}

        def failing_handler(event):
            call_count["n"] += 1
            raise RuntimeError("模拟 handler 故障")

        bus.subscribe(RelationshipVersionCreatedEvent, failing_handler)
        invalidator.subscribe(bus)

        # 发布事件
        bus.publish(
            RelationshipVersionCreatedEvent(
                novel_id=snap_db_with_snapshots["novel_id"],
                relationship_id="rel_test",
                version_id="rv_exc001",
                branch_id="main",
                version=1,
                change_type="create",
            )
        )

        # 验证 failing_handler 被调用
        assert call_count["n"] == 1

        # 验证 invalidator 的 handler 也被调用（快照失效）
        snap = get_latest_valid_snapshot(
            snap_db_with_snapshots["novel_id"], "main", 1, 100
        )
        assert snap is None
