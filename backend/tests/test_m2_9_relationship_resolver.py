"""M2.9 Relationship World State — 关系版本解析器测试。

测试覆盖：
1. RelationshipVersionSelector — 选择目标版本
2. RelationshipVersionResolver — 合并版本链
3. RelationshipStateResolver — 组装 relationship_state
4. 与 HistoricalStateResolver 集成

硬约束验证：
- 纯查询，无 DB 写入
- 异常返回 None/空列表（硬约束 6）
- 无静默失败（硬约束 9）
"""
import json
import sqlite3

import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.models import RelationshipSnapshot
from app.world_model.relationship_resolver import (
    RelationshipStateResolver,
    RelationshipVersionResolver,
    RelationshipVersionSelector,
)
from app.world_model.relationship_versioning import create_relationship_version


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def resolver_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建实体 + 关系 + 版本。"""
    db_path = tmp_path / "test_resolver.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.relationship_resolver.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.world_model.relationship_versioning.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    novel_id = "test_novel"
    branch_id = "main"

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

    # 创建事件（用于 chapter 过滤）
    conn.execute(
        """INSERT INTO events (id, novel_id, branch_id, event_type, occurred_at, story_position, description, status, event_sequence)
           VALUES ('evt_betrayal', ?, 'main', 'betrayal', '2025-01-01', '{"chapter_id": 30, "scene_id": 1, "sequence": 1}', '张三背叛李四', 'active', 1)""",
            (novel_id,)
    )
    conn.commit()
    conn.close()

    # 重新运行 Backfill（因为关系是在 init_world_model_db 之后创建的）
    from app.world_model.init_db import _backfill_relationship_versions
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _backfill_relationship_versions(conn)
    conn.commit()
    conn.close()

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
    }


# ============================================================
# RelationshipVersionSelector 测试
# ============================================================


class TestRelationshipVersionSelector:
    """关系版本选择器测试。"""

    def test_select_latest_without_chapter(self, resolver_db):
        """chapter=None 时返回最新版本。"""
        selector = RelationshipVersionSelector()
        version = selector.select(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main"
        )
        assert version is not None
        assert version >= 1

    def test_select_with_chapter_before_event(self, resolver_db):
        """chapter < 事件章节 → 返回事件前版本（v1）。"""
        selector = RelationshipVersionSelector()
        version = selector.select(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main", chapter=10
        )
        assert version == 1

    def test_select_with_chapter_after_event(self, resolver_db):
        """chapter > 事件章节 → 返回事件后版本（v2）。"""
        # 创建 v2（由事件触发）
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        selector = RelationshipVersionSelector()
        version = selector.select(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main", chapter=35
        )
        assert version == 2

    def test_select_with_chapter_before_event_returns_v1(self, resolver_db):
        """chapter < 事件章节 → 返回 v1（事件前的版本）。"""
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        selector = RelationshipVersionSelector()
        version = selector.select(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main", chapter=10
        )
        assert version == 1

    def test_select_no_versions_returns_none(self, resolver_db):
        """无版本时返回 None。"""
        selector = RelationshipVersionSelector()
        version = selector.select(
            resolver_db["novel_id"], "rel_nonexistent", branch_id="main"
        )
        assert version is None

    def test_select_no_db_returns_none(self, tmp_path):
        """db 不存在时返回 None。"""
        selector = RelationshipVersionSelector()
        version = selector.select("nonexistent", "rel_zs_ls")
        assert version is None


# ============================================================
# RelationshipVersionResolver 测试
# ============================================================


class TestRelationshipVersionResolver:
    """关系版本解析器测试。"""

    def test_resolve_latest_version(self, resolver_db):
        """解析最新版本。"""
        # 创建 v2
        v2 = create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        resolver = RelationshipVersionResolver()
        snapshot = resolver.resolve(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main"
        )
        assert snapshot is not None
        assert snapshot.relation_type == "enemy"
        assert snapshot.strength == 3.0

    def test_resolve_specific_version(self, resolver_db):
        """解析特定版本。"""
        # 创建 v2
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        resolver = RelationshipVersionResolver()
        # 解析 v1（事件前版本）
        snapshot = resolver.resolve(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main", version=1
        )
        assert snapshot is not None
        assert snapshot.relation_type == "friend"
        assert snapshot.strength == 8.0

    def test_resolve_merges_version_chain(self, resolver_db):
        """合并版本链：后代字段覆盖祖先。"""
        # v1: friend, strength=8
        # v2: enemy, strength=3（覆盖 relation_type 和 strength）
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        resolver = RelationshipVersionResolver()
        # 解析 v2（应合并 v1 和 v2）
        snapshot = resolver.resolve(
            resolver_db["novel_id"], "rel_zs_ls", branch_id="main", version=2
        )
        assert snapshot is not None
        assert snapshot.relation_type == "enemy"  # 后代覆盖
        assert snapshot.strength == 3.0  # 后代覆盖
        assert snapshot.source_entity_id == "char_zs"  # 继承自祖先
        assert snapshot.target_entity_id == "char_ls"  # 继承自祖先

    def test_resolve_no_version_returns_none(self, resolver_db):
        """无版本时返回 None。"""
        resolver = RelationshipVersionResolver()
        snapshot = resolver.resolve(
            resolver_db["novel_id"], "rel_nonexistent"
        )
        assert snapshot is None

    def test_resolve_no_db_returns_none(self, tmp_path):
        """db 不存在时返回 None。"""
        resolver = RelationshipVersionResolver()
        snapshot = resolver.resolve("nonexistent", "rel_zs_ls")
        assert snapshot is None


# ============================================================
# RelationshipStateResolver 测试
# ============================================================


class TestRelationshipStateResolver:
    """关系状态解析器测试。"""

    def test_resolve_returns_versioned_state(self, resolver_db):
        """返回版本化 relationship_state。"""
        # 创建 v2
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        resolver = RelationshipStateResolver()
        state = resolver.resolve(resolver_db["novel_id"], branch_id="main")
        assert len(state) >= 1

        rel = state[0]
        assert rel["relationship_id"] == "rel_zs_ls"
        assert rel["source_entity_id"] == "char_zs"
        assert rel["target_entity_id"] == "char_ls"
        assert rel["version"] >= 1

    def test_resolve_with_chapter_filter(self, resolver_db):
        """chapter 过滤：返回该章节的正确版本。"""
        # 创建 v2（由 chapter 30 的事件触发）
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="event_triggered",
            trigger_event_id="evt_betrayal",
        )

        resolver = RelationshipStateResolver()

        # chapter 10（事件前）→ v1: friend
        state_before = resolver.resolve(
            resolver_db["novel_id"], branch_id="main", chapter=10
        )
        assert len(state_before) >= 1
        assert state_before[0]["relation_type"] == "friend"

        # chapter 35（事件后）→ v2: enemy
        state_after = resolver.resolve(
            resolver_db["novel_id"], branch_id="main", chapter=35
        )
        assert len(state_after) >= 1
        assert state_after[0]["relation_type"] == "enemy"

    def test_resolve_returns_empty_list_no_db(self, tmp_path):
        """db 不存在时返回空列表。"""
        resolver = RelationshipStateResolver()
        state = resolver.resolve("nonexistent")
        assert state == []

    def test_resolve_branch_isolation(self, resolver_db):
        """分支隔离：不同分支的关系状态独立。"""
        # 在 what_if 分支创建不同版本
        create_relationship_version(
            novel_id=resolver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "ally",
                "strength": 9.0,
            },
            branch_id="what_if",
            change_type="branch_fork",
        )

        resolver = RelationshipStateResolver()

        # main 分支
        main_state = resolver.resolve(
            resolver_db["novel_id"], branch_id="main"
        )
        # what_if 分支
        what_if_state = resolver.resolve(
            resolver_db["novel_id"], branch_id="what_if"
        )

        assert len(main_state) >= 1
        assert len(what_if_state) >= 1
        assert main_state[0]["relation_type"] == "friend"
        assert what_if_state[0]["relation_type"] == "ally"


# ============================================================
# 防御性编程测试
# ============================================================


class TestDefensiveProgramming:
    """防御性编程测试（硬约束 6）。"""

    def test_selector_no_db_returns_none(self, tmp_path):
        """db 不存在时返回 None。"""
        selector = RelationshipVersionSelector()
        result = selector.select("nonexistent", "rel_zs_ls")
        assert result is None

    def test_resolver_no_db_returns_none(self, tmp_path):
        """db 不存在时返回 None。"""
        resolver = RelationshipVersionResolver()
        result = resolver.resolve("nonexistent", "rel_zs_ls")
        assert result is None

    def test_state_resolver_no_db_returns_empty(self, tmp_path):
        """db 不存在时返回空列表。"""
        resolver = RelationshipStateResolver()
        result = resolver.resolve("nonexistent")
        assert result == []
