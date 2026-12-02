"""M2.9 Step 5：Performance Benchmark — Relationship World State Integration。

测试覆盖：
1. Relationship Version 创建性能（CRUD）
2. Relationship Resolver 性能（版本选择 + 快照解析）
3. Snapshot Invalidation 性能（EventBus publish + 失效）
4. End-to-End Impact Pipeline 性能（Event → Version → Snapshot）

指标：
- 绝对耗时（wall-clock time）
- 操作正确性
- 性能边界

注意：性能阈值根据 CI/开发环境调整，不要求生产级延迟。
硬约束：
- 使用 time.perf_counter() 高精度计时
- 断言同时覆盖正确性和性能边界
"""
import json
import sqlite3
import time
import uuid

import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.models import RelationshipSnapshot, WorldSnapshot
from app.world_model.relationship_versioning import (
    create_relationship_version,
    get_latest_relationship_version,
    get_relationship_version_history,
)
from app.world_model.relationship_resolver import RelationshipStateResolver
from app.world_model.watcher import (
    EventBus,
    RelationshipVersionCreatedEvent,
)
from app.world_model.world_snapshot_repository import (
    create_snapshot,
    get_latest_valid_snapshot,
    invalidate_snapshots,
)
from app.core.ai_context.world_snapshot_invalidator import WorldSnapshotInvalidator


# ============================================================
# 工具函数
# ============================================================


def _insert_entities(conn, count=5):
    """批量插入实体。"""
    entities = []
    for i in range(count):
        eid = f"char_perf_{i}"
        conn.execute(
            """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
               VALUES (?, 'character', ?, 'main', 'active')""",
            (eid, f"角色{i}"),
        )
        entities.append(eid)
    return entities


def _insert_relationships(conn, entities, count=10):
    """批量插入关系。"""
    rels = []
    for i in range(count):
        src = entities[i % len(entities)]
        tgt = entities[(i + 1) % len(entities)]
        rid = f"rel_perf_{i}"
        conn.execute(
            """INSERT INTO relationships
               (id, source_id, target_id, relation_type, relation_group, strength,
                status, start_chapter, end_chapter, branch_id, created_at, updated_at)
               VALUES (?, ?, ?, 'friend', 'ally', 5.0, 'active', 1, NULL, 'main',
                       datetime('now'), datetime('now'))""",
            (rid, src, tgt),
        )
        rels.append(rid)
    return rels


def _make_snapshot(novel_id, branch_id, chapter, event_cursor, sid):
    """工厂方法：创建测试快照。"""
    return WorldSnapshot(
        id=sid,
        novel_id=novel_id,
        branch_id=branch_id,
        chapter=chapter,
        event_cursor=event_cursor,
        projection_data={"entity_snapshots": {}, "relationship_state": [], "event_count": 0},
        content_hash=f"hash_{event_cursor}",
        is_valid=True,
    )


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def perf_rel_db(tmp_path, monkeypatch):
    """Relationship Version 性能测试 DB。"""
    db_path = tmp_path / "perf_rel.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.relationship_versioning.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.relationship_resolver.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )

    init_world_model_db(novel_id="perf_rel_novel", novel_name="性能测试")

    novel_id = "perf_rel_novel"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    entities = _insert_entities(conn, 5)
    rels = _insert_relationships(conn, entities, 10)
    conn.commit()
    conn.close()

    return {"db_path": db_path, "novel_id": novel_id, "entities": entities, "rels": rels}


@pytest.fixture
def perf_snap_db(tmp_path, monkeypatch):
    """Snapshot Invalidation 性能测试 DB。"""
    db_path = tmp_path / "perf_snap.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.relationship_versioning.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )

    init_world_model_db(novel_id="perf_snap_novel", novel_name="快照性能测试")

    novel_id = "perf_snap_novel"

    # 创建多个快照
    for cursor in [100, 200, 300, 400, 500]:
        snap = _make_snapshot(novel_id, "main", 5, cursor, f"wsn_perf_{cursor}")
        create_snapshot(snap)

    return {"db_path": db_path, "novel_id": novel_id}


# ============================================================
# Benchmark 1: Relationship Version CRUD 性能
# ============================================================


class TestPerfRelationshipVersionCRUD:
    """Relationship Version 创建 / 查询性能基准。"""

    def test_create_version_latency(self, perf_rel_db):
        """单版本创建 < 200ms。"""
        snap = RelationshipSnapshot(
            source_entity_id=perf_rel_db["entities"][0],
            target_entity_id=perf_rel_db["entities"][1],
            relation_type="enemy",
            strength=3.0,
        )

        t0 = time.perf_counter()
        version = create_relationship_version(
            novel_id=perf_rel_db["novel_id"],
            relationship_id=perf_rel_db["rels"][0],
            snapshot=snap,
            change_type="event_triggered",
        )
        elapsed = time.perf_counter() - t0

        assert version is not None
        assert version.version >= 1
        assert elapsed < 0.200, f"版本创建耗时 {elapsed*1000:.1f}ms > 200ms"

    def test_create_10_versions_serial(self, perf_rel_db):
        """10 个版本串行创建 < 2s。"""
        t0 = time.perf_counter()
        for i in range(10):
            snap = RelationshipSnapshot(
                source_entity_id=perf_rel_db["entities"][0],
                target_entity_id=perf_rel_db["entities"][1],
                relation_type=f"type_{i}",
                strength=float(i),
            )
            create_relationship_version(
                novel_id=perf_rel_db["novel_id"],
                relationship_id=perf_rel_db["rels"][0],
                snapshot=snap,
                change_type="modify",
            )
        elapsed = time.perf_counter() - t0

        assert elapsed < 2.0, f"10 版本串行创建耗时 {elapsed*1000:.1f}ms > 2s"

    def test_get_latest_version_latency(self, perf_rel_db):
        """查询最新版本 < 1s（100 次）。"""
        # 先创建版本
        snap = RelationshipSnapshot(
            source_entity_id=perf_rel_db["entities"][0],
            target_entity_id=perf_rel_db["entities"][1],
            relation_type="friend",
            strength=5.0,
        )
        create_relationship_version(
            novel_id=perf_rel_db["novel_id"],
            relationship_id=perf_rel_db["rels"][1],
            snapshot=snap,
        )

        # 测试查询性能
        t0 = time.perf_counter()
        for _ in range(100):
            latest = get_latest_relationship_version(
                perf_rel_db["novel_id"], perf_rel_db["rels"][1]
            )
        elapsed = time.perf_counter() - t0

        assert latest is not None
        assert elapsed < 1.0, f"100 次查询耗时 {elapsed*1000:.1f}ms > 1s"

    def test_get_version_history_latency(self, perf_rel_db):
        """查询版本历史 < 100ms。"""
        # 创建 5 个版本
        for i in range(5):
            snap = RelationshipSnapshot(
                source_entity_id=perf_rel_db["entities"][0],
                target_entity_id=perf_rel_db["entities"][1],
                relation_type=f"type_{i}",
            )
            create_relationship_version(
                novel_id=perf_rel_db["novel_id"],
                relationship_id=perf_rel_db["rels"][2],
                snapshot=snap,
            )

        t0 = time.perf_counter()
        history = get_relationship_version_history(
            perf_rel_db["novel_id"], perf_rel_db["rels"][2]
        )
        elapsed = time.perf_counter() - t0

        assert len(history) >= 5
        assert elapsed < 0.100, f"版本历史查询耗时 {elapsed*1000:.1f}ms > 100ms"


# ============================================================
# Benchmark 2: Relationship Resolver 性能
# ============================================================


class TestPerfRelationshipResolver:
    """Relationship Resolver 性能基准。"""

    def test_resolve_state_latency(self, perf_rel_db):
        """解析关系状态 < 200ms。"""
        # 创建多个关系版本
        for i, rid in enumerate(perf_rel_db["rels"][:5]):
            snap = RelationshipSnapshot(
                source_entity_id=perf_rel_db["entities"][i % len(perf_rel_db["entities"])],
                target_entity_id=perf_rel_db["entities"][(i + 1) % len(perf_rel_db["entities"])],
                relation_type="friend",
                strength=float(i),
            )
            create_relationship_version(
                novel_id=perf_rel_db["novel_id"],
                relationship_id=rid,
                snapshot=snap,
            )

        resolver = RelationshipStateResolver()

        t0 = time.perf_counter()
        state = resolver.resolve(
            novel_id=perf_rel_db["novel_id"],
            branch_id="main",
            chapter=10,
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(state, list)
        assert elapsed < 0.200, f"关系状态解析耗时 {elapsed*1000:.1f}ms > 200ms"

    def test_resolve_state_100_rels(self, perf_rel_db):
        """100 个关系解析 < 2s。"""
        # 创建 100 个关系和版本
        conn = sqlite3.connect(str(perf_rel_db["db_path"]))
        conn.execute("PRAGMA foreign_keys = ON")
        entities = perf_rel_db["entities"]
        for i in range(100):
            rid = f"rel_stress_{i}"
            conn.execute(
                """INSERT INTO relationships
                   (id, source_id, target_id, relation_type, relation_group, strength,
                    status, start_chapter, end_chapter, branch_id, created_at, updated_at)
                   VALUES (?, ?, ?, 'friend', 'ally', 5.0, 'active', 1, NULL, 'main',
                           datetime('now'), datetime('now'))""",
                (rid, entities[i % len(entities)], entities[(i + 1) % len(entities)]),
            )
        conn.commit()
        conn.close()

        for i in range(100):
            snap = RelationshipSnapshot(
                source_entity_id=entities[i % len(entities)],
                target_entity_id=entities[(i + 1) % len(entities)],
                relation_type="friend",
            )
            create_relationship_version(
                novel_id=perf_rel_db["novel_id"],
                relationship_id=f"rel_stress_{i}",
                snapshot=snap,
            )

        resolver = RelationshipStateResolver()

        t0 = time.perf_counter()
        state = resolver.resolve(
            novel_id=perf_rel_db["novel_id"],
            branch_id="main",
            chapter=10,
        )
        elapsed = time.perf_counter() - t0

        assert len(state) >= 100
        assert elapsed < 2.0, f"100 关系解析耗时 {elapsed*1000:.1f}ms > 2s"


# ============================================================
# Benchmark 3: Snapshot Invalidation 性能
# ============================================================


class TestPerfSnapshotInvalidation:
    """Snapshot Invalidation 性能基准。"""

    def test_invalidate_5_snapshots(self, perf_snap_db):
        """5 个快照失效 < 200ms。"""
        t0 = time.perf_counter()
        affected = invalidate_snapshots(
            perf_snap_db["novel_id"], "main", from_cursor=0
        )
        elapsed = time.perf_counter() - t0

        assert affected == 5
        assert elapsed < 0.200, f"5 快照失效耗时 {elapsed*1000:.1f}ms > 200ms"

    def test_eventbus_publish_and_handle(self, perf_snap_db):
        """EventBus publish + invalidation < 200ms。"""
        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(bus)

        t0 = time.perf_counter()
        bus.publish(
            RelationshipVersionCreatedEvent(
                novel_id=perf_snap_db["novel_id"],
                relationship_id="rel_test",
                version_id="rv_test",
                branch_id="main",
                version=2,
                change_type="event_triggered",
                source_entity_id="char_a",
                target_entity_id="char_b",
            )
        )
        elapsed = time.perf_counter() - t0

        assert elapsed < 0.200, f"EventBus publish + handle 耗时 {elapsed*1000:.1f}ms > 200ms"

        # 验证快照已失效
        snap = get_latest_valid_snapshot(
            perf_snap_db["novel_id"], "main", 5, 100
        )
        assert snap is None


# ============================================================
# Benchmark 4: End-to-End Impact Pipeline 性能
# ============================================================


class TestPerfEndToEnd:
    """End-to-End Impact Pipeline 性能基准。"""

    def test_e2e_impact_to_version(self, perf_rel_db):
        """Impact → Version → EventBus → Snapshot 全链路 < 1s。"""
        bus = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(bus)

        # 先创建快照
        snap = _make_snapshot(perf_rel_db["novel_id"], "main", 5, 100, "wsn_e2e_001")
        create_snapshot(snap)

        from app.core.ai_context.impact_resolver import ImpactResolver, WorldProjection

        events = [
            {
                "id": "evt_e2e_test",
                "branch_id": "main",
                "status": "active",
                "story_position": json.dumps({"chapter_id": 30, "scene_id": 1, "sequence": 1}),
                "impacts": [
                    {
                        "target_type": "relationship",
                        "target_id": perf_rel_db["rels"][0],
                        "impact_type": "relationship_change",
                        "after_state": {
                            "source_entity_id": perf_rel_db["entities"][0],
                            "target_entity_id": perf_rel_db["entities"][1],
                            "relation_type": "enemy",
                            "strength": 3.0,
                        },
                    }
                ],
            }
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": perf_rel_db["rels"][0],
                "relation_type": "friend",
                "strength": 8.0,
            }],
        )

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            return create_relationship_version(
                novel_id=perf_rel_db["novel_id"],
                relationship_id=relationship_id,
                snapshot=snapshot,
                branch_id=branch_id,
                trigger_event_id=None,  # 测试用，不关联具体事件
                change_type="event_triggered",
                event_bus=bus,
            )

        resolver = ImpactResolver()

        t0 = time.perf_counter()
        projection = resolver.apply(events, base, version_writer=version_writer)
        elapsed = time.perf_counter() - t0

        assert elapsed < 1.0, f"全链路耗时 {elapsed*1000:.1f}ms > 1s"

        # 验证快照已失效（EventBus 已触发 invalidation）
        snap = get_latest_valid_snapshot(perf_rel_db["novel_id"], "main", 5, 100)
        assert snap is None
