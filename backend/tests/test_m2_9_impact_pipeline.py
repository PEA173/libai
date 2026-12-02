"""M2.9 Relationship World State — Impact Pipeline 测试。

测试覆盖：
1. relationship_change impact 创建 Relationship Version（M2.9）
2. version_writer 回调正确调用（含 trigger_event_id / branch_id）
3. projection.relationship_state 仍更新（M2.8 向后兼容）
4. Entity Impact 流程不变
5. 无 version_writer 时行为与 M2.8 一致

硬约束验证：
- 多表写操作原子事务（硬约束 2）
- JSON 字段 Pydantic 强校验（硬约束 3）
- 异常不中断 impact 管道（硬约束 9）
"""
import json
import sqlite3

import pytest

from app.core.ai_context.impact_resolver import (
    ImpactResolver,
    WorldProjection,
)
from app.world_model.init_db import init_world_model_db
from app.world_model.relationship_versioning import (
    get_latest_relationship_version,
    get_relationship_version_history,
)


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def impact_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建实体 + 关系。"""
    db_path = tmp_path / "test_impact.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    novel_id = "test_novel"

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")

    # 创建实体
    conn.execute(
        """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
           VALUES ('char_zs', 'character', '张三', 'main', 'active')"""
    )
    conn.execute(
        """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
           VALUES ('char_ls', 'character', '李四', 'main', 'active')"""
    )

    # 创建关系
    conn.execute(
        """INSERT INTO relationships
           (id, source_id, target_id, relation_type, relation_group, strength,
            status, start_chapter, end_chapter, branch_id, created_at, updated_at)
           VALUES ('rel_zs_ls', 'char_zs', 'char_ls', 'friend', 'ally', 8.0,
                   'active', 1, NULL, 'main', datetime('now'), datetime('now'))"""
    )

    # 创建事件
    conn.execute(
        """INSERT INTO events (id, novel_id, branch_id, event_type, occurred_at, story_position, description, status, event_sequence)
           VALUES ('evt_betrayal', ?, 'main', 'betrayal', '2025-01-01', '{"chapter_id": 30, "scene_id": 1, "sequence": 1}', '张三背叛李四', 'active', 1)""",
            (novel_id,)
    )
    conn.commit()
    conn.close()

    # Backfill（需 row_factory = sqlite3.Row 以支持列名访问）
    from app.world_model.init_db import _backfill_relationship_versions
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    _backfill_relationship_versions(conn)
    conn.commit()
    conn.close()

    return {
        "db_path": db_path,
        "novel_id": novel_id,
    }


def _make_event(event_id, branch_id, impacts):
    """工厂方法：创建测试用事件。"""
    return {
        "id": event_id,
        "branch_id": branch_id,
        "status": "active",
        "story_position": json.dumps({"chapter_id": 30, "scene_id": 1, "sequence": 1}),
        "impacts": impacts,
    }


def _make_relationship_impact(target_id, after_state):
    """工厂方法：创建 relationship_change impact。"""
    return {
        "target_type": "relationship",
        "target_id": target_id,
        "impact_type": "relationship_change",
        "after_state": after_state,
    }


def _make_entity_impact(target_id, after_state):
    """工厂方法：创建 attribute_change impact。"""
    return {
        "target_type": "entity",
        "target_id": target_id,
        "impact_type": "attribute_change",
        "after_state": after_state,
    }


# ============================================================
# Step 3 核心测试：relationship_change → RelationshipVersion
# ============================================================


class TestRelationshipImpactCreatesVersion:
    """relationship_change impact 创建 Relationship Version（M2.9）。"""

    def test_relationship_change_creates_version(self, impact_db):
        """relationship_change impact 触发 version_writer 创建版本。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "enemy",
                    "strength": 3.0,
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
                "strength": 8.0,
            }],
        )

        # 创建 version_writer 回调
        created_versions = []

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            """模拟 version_writer：创建 Relationship Version。"""
            from app.world_model.relationship_versioning import create_relationship_version
            version = create_relationship_version(
                novel_id=impact_db["novel_id"],
                relationship_id=relationship_id,
                snapshot=snapshot,
                branch_id=branch_id,
                trigger_event_id=trigger_event_id,
                change_type="event_triggered",
            )
            created_versions.append(version)
            return version

        resolver = ImpactResolver()
        projection = resolver.apply(events, base, version_writer=version_writer)

        # 验证：创建了 1 个版本
        assert len(created_versions) == 1
        version = created_versions[0]
        assert version.relationship_id == "rel_zs_ls"
        assert version.snapshot.relation_type == "enemy"
        assert version.snapshot.strength == 3.0
        assert version.trigger_event_id == "evt_betrayal"
        assert version.change_type == "event_triggered"
        assert version.version >= 2  # v1 是 backfill，v2 是事件触发

    def test_relationship_change_updates_projection(self, impact_db):
        """relationship_change impact 同时更新 projection.relationship_state。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "enemy",
                    "strength": 3.0,
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
                "strength": 8.0,
            }],
        )

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            from app.world_model.relationship_versioning import create_relationship_version
            return create_relationship_version(
                novel_id=impact_db["novel_id"],
                relationship_id=relationship_id,
                snapshot=snapshot,
                branch_id=branch_id,
                trigger_event_id=trigger_event_id,
            )

        resolver = ImpactResolver()
        projection = resolver.apply(events, base, version_writer=version_writer)

        # 验证：projection.relationship_state 已更新
        assert len(projection.relationship_state) >= 1
        rel = projection.relationship_state[0]
        assert rel.get("relationship_id") == "rel_zs_ls"
        assert rel.get("relation_type") == "enemy"
        assert rel.get("strength") == 3.0
        assert rel.get("last_event_id") == "evt_betrayal"

    def test_version_writer_failure_does_not_interrupt(self, impact_db):
        """version_writer 失败不中断 impact 管道。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "relation_type": "enemy",
                    "strength": 3.0,
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "relation_type": "friend",
                "strength": 8.0,
            }],
        )

        def failing_version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            raise RuntimeError("模拟 DB 故障")

        resolver = ImpactResolver()
        projection = resolver.apply(events, base, version_writer=failing_version_writer)

        # 验证：projection 仍然更新（失败不中断）
        assert len(projection.relationship_state) >= 1
        assert projection.relationship_state[0].get("relation_type") == "enemy"


# ============================================================
# 向后兼容测试
# ============================================================


class TestBackwardCompatibility:
    """M2.8 向后兼容测试。"""

    def test_no_version_writer_pure_function(self, impact_db):
        """无 version_writer 时行为与 M2.8 完全一致（纯函数）。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "relation_type": "enemy",
                    "strength": 3.0,
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "id": "rel_zs_ls",
                "relation_type": "friend",
                "strength": 8.0,
            }],
        )

        resolver = ImpactResolver()
        projection = resolver.apply(events, base)

        # 验证：projection.relationship_state 已更新
        assert len(projection.relationship_state) >= 1
        assert projection.relationship_state[0].get("relation_type") == "enemy"

        # 验证：无新版本创建
        history = get_relationship_version_history(
            impact_db["novel_id"], "rel_zs_ls"
        )
        assert len(history) == 1  # 只有 backfill 的 v1

    def test_entity_impact_unchanged(self, impact_db):
        """Entity Impact 流程完全不变。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_entity_impact("char_zs", {"trust": 50})],
            )
        ]

        base = WorldProjection(
            entity_snapshots={
                "char_zs": {
                    "name": "张三",
                    "attributes": {"trust": 100},
                }
            },
            relationship_state=[],
        )

        resolver = ImpactResolver()
        projection = resolver.apply(events, base)

        # 验证：entity 属性已更新（update 是覆盖，不是增量）
        assert projection.entity_snapshots["char_zs"]["attributes"]["trust"] == 50


# ============================================================
# version_writer 签名测试
# ============================================================


class TestVersionWriterSignature:
    """version_writer 回调签名测试。"""

    def test_version_writer_receives_correct_arguments(self, impact_db):
        """version_writer 接收正确的参数。"""
        events = [
            _make_event(
                "evt_betrayal",
                "what_if",
                [_make_relationship_impact("rel_zs_ls", {
                    "relation_type": "enemy",
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "relation_type": "friend",
            }],
        )

        received_args = []

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            received_args.append({
                "relationship_id": relationship_id,
                "snapshot": snapshot,
                "branch_id": branch_id,
                "trigger_event_id": trigger_event_id,
            })
            from app.world_model.relationship_versioning import create_relationship_version
            return create_relationship_version(
                novel_id=impact_db["novel_id"],
                relationship_id=relationship_id,
                snapshot=snapshot,
                branch_id=branch_id,
                trigger_event_id=trigger_event_id,
            )

        resolver = ImpactResolver()
        resolver.apply(events, base, version_writer=version_writer)

        assert len(received_args) == 1
        args = received_args[0]
        assert args["relationship_id"] == "rel_zs_ls"
        assert args["snapshot"]["relation_type"] == "enemy"
        assert args["branch_id"] == "what_if"
        assert args["trigger_event_id"] == "evt_betrayal"

    def test_multiple_relationship_changes_create_multiple_versions(self, impact_db):
        """多个 relationship_change impact 创建多个版本。"""
        # 插入第二个事件（外键约束：trigger_event_id 引用 events.id）
        import sqlite3
        conn = sqlite3.connect(str(impact_db["db_path"]))
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """INSERT INTO events (id, novel_id, branch_id, event_type, occurred_at, story_position, description, status, event_sequence)
               VALUES ('evt_reconciliation', ?, 'main', 'reconciliation', '2025-01-02', '{"chapter_id": 35, "scene_id": 1, "sequence": 1}', '张三李四和解', 'active', 2)""",
            (impact_db["novel_id"],)
        )
        conn.commit()
        conn.close()

        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "enemy",
                })],
            ),
            _make_event(
                "evt_reconciliation",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "neutral",
                })],
            ),
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "relation_type": "friend",
            }],
        )

        created_versions = []

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            from app.world_model.relationship_versioning import create_relationship_version
            version = create_relationship_version(
                novel_id=impact_db["novel_id"],
                relationship_id=relationship_id,
                snapshot=snapshot,
                branch_id=branch_id,
                trigger_event_id=trigger_event_id,
            )
            created_versions.append(version)
            return version

        resolver = ImpactResolver()
        resolver.apply(events, base, version_writer=version_writer)

        # 验证：创建了 2 个版本
        assert len(created_versions) == 2
        assert created_versions[0].trigger_event_id == "evt_betrayal"
        assert created_versions[1].trigger_event_id == "evt_reconciliation"


# ============================================================
# 防御性编程测试
# ============================================================


class TestDefensiveProgramming:
    """防御性编程测试（硬约束 6）。"""

    def test_no_version_no_db(self, tmp_path):
        """db 不存在时 version_writer 失败不中断。"""
        events = [
            _make_event(
                "evt_betrayal",
                "main",
                [_make_relationship_impact("rel_zs_ls", {
                    "relation_type": "enemy",
                })],
            )
        ]

        base = WorldProjection(
            entity_snapshots={},
            relationship_state=[{
                "relationship_id": "rel_zs_ls",
                "relation_type": "friend",
            }],
        )

        def version_writer(relationship_id, snapshot, *, branch_id, trigger_event_id):
            from app.world_model.relationship_versioning import create_relationship_version
            return create_relationship_version(
                novel_id="nonexistent",
                relationship_id=relationship_id,
                snapshot=snapshot,
            )

        resolver = ImpactResolver()
        # 不应抛异常
        projection = resolver.apply(events, base, version_writer=version_writer)
        assert projection is not None
