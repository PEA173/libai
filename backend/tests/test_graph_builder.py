"""M2.4 graph_builder 版本感知图谱投影测试。

覆盖 7 类场景：
1. current 视图：过滤已删实体 + 孤儿边
2. chapter 视图：关系按 start/end_chapter 过滤
3. branch 视图：relationship_overrides 三操作（delete/modify/add）合并
4. version 视图：实体精确版本（age），关系当前 main（history_precision=mixed）
5. 删除实体过滤：current 过滤，version=1 历史可见 + rival 关系
6. 无 db 防御性：返回空 GraphProjection（含 meta）
7. override 脏 JSON 防御性：跳过脏 override，关系保持原样

验证硬约束：
- 3：Pydantic 强校验（GraphNode/GraphLink/RelationshipPatch/Relationship）
- 6：无 db 返回空（不抛异常）
- 9：异常不静默（单点异常隔离，整体抛 RuntimeError）
"""
import json
import sqlite3

import pytest

from backend.app.world_model.graph_builder import build_graph
from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.versioning import create_version

NOVEL_ID = "test_novel_001"
ENTITY_A = "char_aaa111"  # 张三
ENTITY_B = "char_bbb222"  # 李四
ENTITY_C = "char_ccc333"  # 王五（将被删除）


# ============================================================
# 测试夹具：init db + 3 实体 + 2 关系 + what_if 分支 + 多版本
# ============================================================


@pytest.fixture
def db_with_graph(tmp_path, monkeypatch):
    """初始化 db + 3 实体 + 2 关系（含 chapter 范围）+ sim_whatif 分支 + 多版本（含 delete）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    # 3 实体（entities_index，id 符合 char_ pattern）
    for eid, name in [(ENTITY_A, "张三"), (ENTITY_B, "李四"), (ENTITY_C, "王五")]:
        conn.execute(
            "INSERT INTO entities_index (id, entity_type, name, branch_id, importance, status) "
            "VALUES (?, 'character', ?, 'main', 8, 'alive')",
            (eid, name),
        )
    # 2 关系（id 符合 rel_ pattern）
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, strength, "
        "branch_id, start_chapter, end_chapter) VALUES "
        "('rel_001', ?, ?, 'friend', 8.0, 'main', 1, NULL)",
        (ENTITY_A, ENTITY_B),
    )
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, strength, "
        "branch_id, start_chapter, end_chapter) VALUES "
        "('rel_002', ?, ?, 'rival', 5.0, 'main', 5, 10)",
        (ENTITY_A, ENTITY_C),
    )
    # what_if 分支（world_branches，branch_type=simulation）
    conn.execute(
        "INSERT INTO world_branches (id, name, parent_branch_id, branch_type, status) "
        "VALUES ('sim_whatif', '假设线', 'main', 'simulation', 'active')"
    )
    conn.commit()
    conn.close()

    # 用 versioning.create_version 创建版本（经 Pydantic 强校验）
    # 张三 v1 create (age=20), v2 attribute_change (age=25)
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_A,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 20, "status": "alive"}},
        change_type="create",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_A,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 25}},
        change_type="attribute_change",
    )
    # 李四 v1 create
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_B,
        snapshot={"name": "李四", "entity_type": "character", "attributes": {"status": "alive"}},
        change_type="create",
    )
    # 王五 v1 create (alive), v2 delete (status=deleted)
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_C,
        snapshot={"name": "王五", "entity_type": "character", "attributes": {"status": "alive"}},
        change_type="create",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_C,
        snapshot={"name": "王五", "entity_type": "character", "attributes": {"status": "deleted"}},
        change_type="delete",
    )
    return db_path


# ============================================================
# 1. current 视图
# ============================================================


def test_current_view_returns_all_non_deleted(db_with_graph):
    """current 视图：返回所有非删除实体，过滤孤儿边。"""
    g = build_graph(NOVEL_ID)
    assert g.meta.view == "current"
    assert g.meta.history_precision == "exact"
    assert g.meta.relationship_versioning is False
    ids = {n.id for n in g.nodes}
    # 王五最新版本是 delete（status=deleted）→ 过滤
    assert ids == {ENTITY_A, ENTITY_B}
    # rel_001（张三-李四）端点都在 → 可见
    # rel_002（张三-王五）王五已删 → 端点过滤
    assert len(g.links) == 1
    assert g.links[0].source == ENTITY_A
    assert g.links[0].target == ENTITY_B
    assert g.links[0].relation_type == "friend"


# ============================================================
# 2. chapter 视图
# ============================================================


def test_chapter_view_filters_relations_by_chapter(db_with_graph):
    """chapter 视图：关系按 start/end_chapter 过滤。"""
    # at_chapter=3：rel_001(start=1)包含；rel_002(start=5)排除
    g = build_graph(NOVEL_ID, at_chapter=3)
    assert g.meta.view == "chapter"
    assert g.meta.history_precision == "chapter"
    assert len(g.links) == 1
    assert g.links[0].relation_type == "friend"

    # at_chapter=7：rel_001(1<=7)包含；rel_002(5<=7<=10)包含
    # 但 rel_002 端点王五当前已删 → 仍被端点过滤
    g2 = build_graph(NOVEL_ID, at_chapter=7)
    assert len(g2.links) == 1
    assert g2.links[0].relation_type == "friend"


# ============================================================
# 3. branch 视图 + relationship_overrides 三操作
# ============================================================


def test_branch_view_merges_overrides(db_with_graph):
    """branch 视图：relationship_overrides 三操作（delete/modify/add）合并。"""
    conn = sqlite3.connect(str(db_with_graph))
    conn.execute("PRAGMA foreign_keys = ON")
    # delete rel_001
    conn.execute(
        "INSERT INTO relationship_overrides (branch_id, relationship_id, operation) "
        "VALUES ('sim_whatif', 'rel_001', 'delete')"
    )
    # modify rel_002 strength=9.0（但 rel_002 端点王五已删 → 最终仍被端点过滤）
    conn.execute(
        "INSERT INTO relationship_overrides (branch_id, relationship_id, operation, override_value) "
        "VALUES ('sim_whatif', 'rel_002', 'modify', ?)",
        (json.dumps({"strength": 9.0}),),
    )
    # add 新关系 张三-李四 mentor
    conn.execute(
        "INSERT INTO relationship_overrides (branch_id, operation, new_relation_data) "
        "VALUES ('sim_whatif', 'add', ?)",
        (json.dumps({"id": "rel_new1", "source_id": ENTITY_A, "target_id": ENTITY_B,
                     "relation_type": "mentor", "strength": 7.0, "branch_id": "sim_whatif"}),),
    )
    conn.commit()
    conn.close()

    g = build_graph(NOVEL_ID, branch_id="sim_whatif")
    assert g.meta.view == "branch"
    assert g.meta.history_precision == "exact"
    rel_types = {l.relation_type for l in g.links}
    # rel_001 被 delete override → 不在
    # rel_002 被 modify 但端点王五（branch 降级 main latest=deleted）不在 → 端点过滤
    # rel_new1 add → 在
    assert "mentor" in rel_types
    assert "friend" not in rel_types  # 被 delete override


# ============================================================
# 4. version 视图（实体精确 + 关系当前 main）
# ============================================================


def test_version_view_entity_precise_relation_current(db_with_graph):
    """version 视图：实体精确版本，关系当前 main，history_precision=mixed。"""
    # version=1：张三 age=20，王五 v1 alive 可见
    g = build_graph(NOVEL_ID, version=1)
    assert g.meta.view == "version"
    assert g.meta.history_precision == "mixed"
    node_a = next(n for n in g.nodes if n.id == ENTITY_A)
    assert node_a.attributes.get("age") == 20
    assert ENTITY_C in {n.id for n in g.nodes}  # 王五 v1 alive
    # 关系用当前 main：rel_001 + rel_002（version 不按 chapter 过滤）
    rel_types = {l.relation_type for l in g.links}
    assert "friend" in rel_types
    assert "rival" in rel_types

    # version=2：张三 age=25，王五 v2 deleted → 过滤
    g2 = build_graph(NOVEL_ID, version=2)
    node_a2 = next(n for n in g2.nodes if n.id == ENTITY_A)
    assert node_a2.attributes.get("age") == 25
    assert ENTITY_C not in {n.id for n in g2.nodes}
    # rel_002 端点王五不在 → 过滤
    rel_types2 = {l.relation_type for l in g2.links}
    assert "friend" in rel_types2
    assert "rival" not in rel_types2


# ============================================================
# 5. 删除实体过滤（版本感知：current 过滤，历史可见）
# ============================================================


def test_deleted_entity_filtered_in_current_but_visible_in_history(db_with_graph):
    """删除实体版本感知过滤：current 过滤，version=1 历史可见 + rival 关系。"""
    # current：王五最新 delete → 过滤
    g_current = build_graph(NOVEL_ID)
    assert ENTITY_C not in {n.id for n in g_current.nodes}

    # version=1：王五 v1 status=alive → 可见
    g_v1 = build_graph(NOVEL_ID, version=1)
    assert ENTITY_C in {n.id for n in g_v1.nodes}
    node_c = next(n for n in g_v1.nodes if n.id == ENTITY_C)
    assert node_c.status != "deleted"
    # rel_002（张三-王五）端点都在 → 可见
    rel_types = {l.relation_type for l in g_v1.links}
    assert "rival" in rel_types


# ============================================================
# 6. 无 db 防御性（硬约束 6）
# ============================================================


def test_build_graph_no_db_returns_empty(tmp_path, monkeypatch):
    """无 world_model.db 时返回空 GraphProjection（含 meta，不抛异常）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "nonexistent.db",
    )
    g = build_graph("no_such_novel")
    assert g.nodes == []
    assert g.links == []
    assert g.meta.view == "current"
    assert g.meta.history_precision == "exact"
    assert g.meta.branch_id == "main"


# ============================================================
# 7. override 脏 JSON 防御性
# ============================================================


def test_override_invalid_json_skipped(db_with_graph):
    """脏 JSON override 跳过，关系保持原样（单点异常隔离）。"""
    conn = sqlite3.connect(str(db_with_graph))
    conn.execute("PRAGMA foreign_keys = ON")
    # 脏 JSON modify rel_001（应被跳过）
    conn.execute(
        "INSERT INTO relationship_overrides (branch_id, relationship_id, operation, override_value) "
        "VALUES ('sim_whatif', 'rel_001', 'modify', ?)",
        ("{invalid json",),
    )
    conn.commit()
    conn.close()

    g = build_graph(NOVEL_ID, branch_id="sim_whatif")
    # 脏 override 跳过 → rel_001 保持原样（未被 modify）
    # 但 branch 视图实体降级 main latest：王五 deleted → 过滤
    # rel_001（张三-李四）端点都在 → 可见
    rel_types = {l.relation_type for l in g.links}
    assert "friend" in rel_types  # rel_001 未被脏 modify 影响
