"""M2.9 Relationship World State — 关系版本 CRUD 测试。

测试覆盖：
1. 创建关系版本（独立事务 + 共享事务）
2. 版本号自增
3. 版本链（parent_version_id）
4. 查询最新版本 / 版本历史 / 版本链
5. 分支隔离
6. Migration Backfill
7. Pydantic 强校验

硬约束验证：
- 多表写操作原子事务，失败 ROLLBACK（硬约束 2）
- JSON 字段 Pydantic 强校验后落库（硬约束 3）
- 无 db 时返回 None/空列表，不抛异常（硬约束 6）
- 异常向调用方抛出有意义错误，不静默失败（硬约束 9）
"""
import json
import sqlite3

import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.models import (
    RelationshipSnapshot,
    RelationshipVersion,
)
from app.world_model.relationship_versioning import (
    create_relationship_version,
    create_relationship_version_with_conn,
    get_latest_relationship_version,
    get_relationship_version,
    get_relationship_version_chain,
    get_relationship_version_history,
)


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def rel_ver_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建实体 + 关系（不运行 backfill）。"""
    db_path = tmp_path / "test_rel_versions.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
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
    conn.execute(
        """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
           VALUES ('char_ww', 'character', '王五', 'main', 'active')"""
    )

    # 创建关系（backfill 留到各自测试中运行）
    conn.execute(
        """INSERT INTO relationships
           (id, source_id, target_id, relation_type, relation_group, strength,
            status, start_chapter, end_chapter, branch_id, created_at, updated_at)
           VALUES ('rel_zs_ls', 'char_zs', 'char_ls', 'friend', 'ally', 8.0,
                   'active', 1, NULL, 'main', datetime('now'), datetime('now'))"""
    )
    conn.execute(
        """INSERT INTO relationships
           (id, source_id, target_id, relation_type, relation_group, strength,
            status, start_chapter, end_chapter, branch_id, created_at, updated_at)
           VALUES ('rel_zs_ww', 'char_zs', 'char_ww', 'colleague', 'work', 5.0,
                   'active', 1, NULL, 'main', datetime('now'), datetime('now'))"""
    )
    conn.commit()
    conn.close()

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
    }


@pytest.fixture
def rel_ver_db_backfilled(rel_ver_db):
    """已 backfill 的数据库（为 backfill 测试用）。"""
    from app.world_model.init_db import _backfill_relationship_versions
    conn = sqlite3.connect(str(rel_ver_db["db_path"]))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _backfill_relationship_versions(conn)
    conn.commit()
    conn.close()
    return rel_ver_db


# ============================================================
# 创建版本测试
# ============================================================


class TestCreateRelationshipVersion:
    """创建关系版本测试。"""

    def test_create_v1_with_dict_snapshot(self, rel_ver_db):
        """使用 dict 创建 v1 版本（Pydantic 内部强校验）。"""
        version = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
                "strength": 8.0,
            },
            change_type="create",
        )
        assert version.id.startswith("rv_")
        assert version.version == 1
        assert version.change_type == "create"
        assert version.parent_version_id is None
        assert version.snapshot.relation_type == "friend"
        assert version.snapshot.strength == 8.0

    def test_create_v1_with_pydantic_snapshot(self, rel_ver_db):
        """使用 RelationshipSnapshot 创建 v1 版本。"""
        snap = RelationshipSnapshot(
            source_entity_id="char_zs",
            target_entity_id="char_ls",
            relation_type="friend",
            strength=8.0,
        )
        version = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot=snap,
            change_type="create",
        )
        assert version.version == 1
        assert version.snapshot.source_entity_id == "char_zs"

    def test_version_auto_increment(self, rel_ver_db):
        """版本号自增：同 (relationship_id, branch_id) 下 max+1。"""
        v1 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
                "strength": 8.0,
            },
            change_type="create",
        )
        v2 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 3.0,
            },
            change_type="modify",
            parent_version_id=v1.id,
        )
        assert v1.version == 1
        assert v2.version == 2
        assert v2.parent_version_id == v1.id

    def test_create_with_trigger_event_id(self, rel_ver_db):
        """创建版本时记录 trigger_event_id。"""
        # 先创建事件（满足 FK 约束，只插入必要字段）
        conn = sqlite3.connect(str(rel_ver_db["db_path"]))
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """INSERT INTO events (id, novel_id, branch_id, event_type, occurred_at, story_position, description, status, event_sequence)
               VALUES ('evt_betrayal', ?, 'main', 'betrayal', '2025-01-01', '{"chapter_id": 30, "scene_id": 1, "sequence": 1}', '张三背叛李四', 'active', 1)""",
            (rel_ver_db["novel_id"],)
        )
        conn.commit()
        conn.close()

        version = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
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
        assert version.change_type == "event_triggered"

    def test_create_with_deterministic_id(self, rel_ver_db):
        """测试用确定性 id。"""
        version = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
            },
            version_id="rv_testdet001",
        )
        assert version.id == "rv_testdet001"


# ============================================================
# 共享事务测试
# ============================================================


class TestCreateWithConn:
    """共享事务版创建测试。"""

    def test_create_with_conn(self, rel_ver_db):
        """使用共享事务创建版本。"""
        conn = sqlite3.connect(str(rel_ver_db["db_path"]))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("BEGIN")
            version = create_relationship_version_with_conn(
                conn,
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "friend",
                },
                change_type="create",
            )
            conn.commit()
            assert version.version == 1
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def test_create_with_conn_rollback(self, rel_ver_db):
        """共享事务 ROLLBACK 后版本不保存。"""
        conn = sqlite3.connect(str(rel_ver_db["db_path"]))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("BEGIN")
            create_relationship_version_with_conn(
                conn,
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "friend",
                },
            )
            conn.rollback()
        finally:
            conn.close()

        # 验证版本未保存
        result = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_zs_ls"
        )
        assert result is None


# ============================================================
# 查询测试
# ============================================================


class TestQueryRelationshipVersion:
    """查询关系版本测试。"""

    def test_get_latest_version(self, rel_ver_db):
        """获取最新版本。"""
        # 创建 3 个版本
        for i in range(3):
            create_relationship_version(
                novel_id=rel_ver_db["novel_id"],
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "relation_type": "friend",
                    "strength": float(8 + i),
                },
            )

        latest = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_zs_ls"
        )
        assert latest is not None
        assert latest.version == 3
        assert latest.snapshot.strength == 10.0

    def test_get_version_history(self, rel_ver_db):
        """获取版本历史（按 version 升序）。"""
        for i in range(3):
            create_relationship_version(
                novel_id=rel_ver_db["novel_id"],
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "strength": float(8 + i),
                },
            )

        history = get_relationship_version_history(
            rel_ver_db["novel_id"], "rel_zs_ls"
        )
        assert len(history) == 3
        assert [v.version for v in history] == [1, 2, 3]

    def test_get_version_by_id(self, rel_ver_db):
        """按版本 id 精确查询。"""
        v1 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
            },
        )
        result = get_relationship_version(
            rel_ver_db["novel_id"], v1.id
        )
        assert result is not None
        assert result.id == v1.id
        assert result.version == 1

    def test_get_version_chain(self, rel_ver_db):
        """获取版本链（从叶子到根再反转）。"""
        v1 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
            },
            change_type="create",
        )
        v2 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
            },
            change_type="modify",
            parent_version_id=v1.id,
        )
        v3 = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
                "strength": 2.0,
            },
            change_type="strength_change",
            parent_version_id=v2.id,
        )

        chain = get_relationship_version_chain(
            rel_ver_db["novel_id"], v3.id
        )
        assert len(chain) == 3
        assert [v.version for v in chain] == [1, 2, 3]
        assert chain[0].parent_version_id is None
        assert chain[1].parent_version_id == v1.id
        assert chain[2].parent_version_id == v2.id


# ============================================================
# 分支隔离测试
# ============================================================


class TestBranchIsolation:
    """分支隔离测试。"""

    def test_branch_isolation(self, rel_ver_db):
        """不同分支的版本互相隔离。"""
        # main 分支创建版本
        create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
            },
            branch_id="main",
        )

        # what_if 分支创建版本
        create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "enemy",
            },
            branch_id="what_if",
        )

        # 查询 main 分支
        main_latest = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_zs_ls", branch_id="main"
        )
        # 查询 what_if 分支
        what_if_latest = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_zs_ls", branch_id="what_if"
        )

        assert main_latest is not None
        assert what_if_latest is not None
        assert main_latest.snapshot.relation_type == "friend"
        assert what_if_latest.snapshot.relation_type == "enemy"


# ============================================================
# 防御性编程测试
# ============================================================


class TestDefensiveProgramming:
    """防御性编程测试（硬约束 6）。"""

    def test_no_db_returns_none(self, tmp_path):
        """db 不存在时返回 None。"""
        result = get_latest_relationship_version("nonexistent", "rel_zs_ls")
        assert result is None

    def test_no_db_returns_empty_list(self, tmp_path):
        """db 不存在时返回空列表。"""
        result = get_relationship_version_history("nonexistent", "rel_zs_ls")
        assert result == []

    def test_no_version_returns_none(self, rel_ver_db):
        """无版本时返回 None。"""
        result = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_nonexistent"
        )
        assert result is None

    def test_no_version_returns_empty_list(self, rel_ver_db):
        """无版本时返回空列表。"""
        result = get_relationship_version_history(
            rel_ver_db["novel_id"], "rel_nonexistent"
        )
        assert result == []


# ============================================================
# Pydantic 强校验测试
# ============================================================


class TestPydanticValidation:
    """Pydantic 强校验测试（硬约束 3）。"""

    def test_invalid_source_entity_id_raises(self, rel_ver_db):
        """无效 source_entity_id 触发 Pydantic 校验错误。"""
        with pytest.raises(Exception):  # ValidationError
            create_relationship_version(
                novel_id=rel_ver_db["novel_id"],
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "invalid_id",
                    "target_entity_id": "char_ls",
                },
            )

    def test_invalid_target_entity_id_raises(self, rel_ver_db):
        """无效 target_entity_id 触发 Pydantic 校验错误。"""
        with pytest.raises(Exception):  # ValidationError
            create_relationship_version(
                novel_id=rel_ver_db["novel_id"],
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "invalid_id",
                },
            )

    def test_extra_fields_forbidden(self, rel_ver_db):
        """多余字段触发 Pydantic 校验错误。"""
        with pytest.raises(Exception):  # ValidationError
            create_relationship_version(
                novel_id=rel_ver_db["novel_id"],
                relationship_id="rel_zs_ls",
                snapshot={
                    "source_entity_id": "char_zs",
                    "target_entity_id": "char_ls",
                    "unknown_field": "should_fail",
                },
            )


# ============================================================
# Migration Backfill 测试
# ============================================================


class TestMigrationBackfill:
    """Migration Backfill 测试。"""

    def test_backfill_creates_v1_for_existing_relationships(self, rel_ver_db_backfilled):
        """Backfill 为现有 relationships 创建 v1 版本。"""
        conn = sqlite3.connect(str(rel_ver_db_backfilled["db_path"]))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM relationship_versions WHERE version = 1"
        ).fetchall()
        conn.close()

        # 应该有 2 个 v1 版本（rel_zs_ls 和 rel_zs_ww）
        assert len(rows) == 2
        rel_ids = {row["relationship_id"] for row in rows}
        assert "rel_zs_ls" in rel_ids
        assert "rel_zs_ww" in rel_ids

    def test_backfill_idempotent(self, rel_ver_db_backfilled):
        """Backfill 幂等：多次运行不重复创建。"""
        from app.world_model.init_db import _backfill_relationship_versions

        conn = sqlite3.connect(str(rel_ver_db_backfilled["db_path"]))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")

        # 第二次 Backfill
        count = _backfill_relationship_versions(conn)
        conn.commit()
        conn.close()

        # 应该跳过所有已存在的版本
        assert count == 0

    def test_backfill_preserves_existing_versions(self, rel_ver_db):
        """Backfill 不覆盖手动创建的版本。"""
        # 手动创建 v1（在 backfill 之前）
        manual_version = create_relationship_version(
            novel_id=rel_ver_db["novel_id"],
            relationship_id="rel_zs_ls",
            snapshot={
                "source_entity_id": "char_zs",
                "target_entity_id": "char_ls",
                "relation_type": "friend",
                "strength": 8.0,
            },
            change_type="create",
        )
        assert manual_version.version == 1

        # 运行 Backfill
        from app.world_model.init_db import _backfill_relationship_versions

        conn = sqlite3.connect(str(rel_ver_db["db_path"]))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        count = _backfill_relationship_versions(conn)
        conn.commit()
        conn.close()

        # rel_zs_ls 已有手动创建的 v1，应该跳过；只有 rel_zs_ww 被 backfill
        assert count == 1

        # 验证手动创建的版本未被覆盖
        latest = get_latest_relationship_version(
            rel_ver_db["novel_id"], "rel_zs_ls"
        )
        assert latest is not None
        assert latest.snapshot.strength == 8.0
        assert latest.id == manual_version.id
