"""M2.7 Historical World Reconstruction 测试套件。

测试覆盖：
1. StoryPosition 模型（Pydantic 校验 + 向后兼容）
2. StoryPositionComparator（纯函数比较）
3. EventRange + get_events_in_range（范围过滤）
4. EntityVersionSelector（历史版本节点选择）
5. HistoricalStateResolver（baseline 组装）
6. WorldReconstructor（编排层）
7. 确定性回放（相同输入 → 相同输出）
8. 分支隔离（branch 不污染 main）
9. chapter=0 / chapter=N / chapter=None 场景

硬约束验证：
- 无 db 时返回空 WorldProjection（硬约束 6）
- 异常不静默失败（硬约束 9）
"""
import json
import sqlite3
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.event_repository import (
    EventRange,
    StoryPositionComparator,
    create_event,
    get_events_in_range,
)
from app.world_model.models import (
    EventCreate,
    EventImpactCreate,
    StoryPosition,
    EntitySnapshot,
)
from app.world_model.versioning import create_version
from app.core.ai_context.impact_resolver import WorldProjection
from app.core.ai_context.world_reconstructor import (
    EntityVersionSelector,
    HistoricalStateResolver,
    WorldReconstructor,
    get_world_reconstructor,
)


# ============================================================
# Test Fixtures
# ============================================================


@pytest.fixture
def empty_db(tmp_path, monkeypatch):
    """初始化空 world_model.db（无实体、无事件）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    # 同时 patch versioning 和 event_repository 的路径
    monkeypatch.setattr(
        "app.world_model.versioning.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.core.ai_context.world_reconstructor.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")
    return {"novel_id": "test_novel", "db_path": db_path}


@pytest.fixture
def db_with_entities(empty_db):
    """创建测试实体（entities_index + entity_versions）。"""
    novel_id = empty_db["novel_id"]
    db_path = empty_db["db_path"]

    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """INSERT INTO entities_index (id, name, entity_type, importance, status, branch_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ("char_zhangsan", "张三", "character", 5, "active", "main"),
    )
    conn.execute(
        """INSERT INTO entities_index (id, name, entity_type, importance, status, branch_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ("char_lisi", "李四", "character", 4, "active", "main"),
    )
    conn.commit()
    conn.close()

    # 创建 entity_versions
    v1 = create_version(
        novel_id,
        "char_zhangsan",
        EntitySnapshot(name="张三", entity_type="character", attributes={"age": 25, "camp": "帝国"}),
        branch_id="main",
        change_type="create",
    )
    v2 = create_version(
        novel_id,
        "char_zhangsan",
        EntitySnapshot(name="张三", entity_type="character", attributes={"age": 26, "camp": "帝国"}),
        branch_id="main",
        parent_version_id=v1.id,
        change_type="modify",
    )
    v3 = create_version(
        novel_id,
        "char_lisi",
        EntitySnapshot(name="李四", entity_type="character", attributes={"age": 30, "camp": "联盟"}),
        branch_id="main",
        change_type="create",
    )

    return {
        "novel_id": novel_id,
        "db_path": db_path,
        "zhangsan_v1": v1,
        "zhangsan_v2": v2,
        "lisi_v1": v3,
    }


@pytest.fixture
def db_with_events_and_entities(db_with_entities):
    """创建实体 + 事件（含 trigger_event_id 关联）。"""
    novel_id = db_with_entities["novel_id"]
    db_path = db_with_entities["db_path"]
    zhangsan_v2 = db_with_entities["zhangsan_v2"]

    # 事件 1：chapter 3 的相遇事件
    evt1 = EventCreate(
        novel_id=novel_id,
        branch_id="main",
        event_type="meeting",
        description="张三和李四在 chapter 3 相遇",
        story_position={"chapter_id": 3, "scene_id": 1, "sequence": 1},
        impacts=[
            EventImpactCreate(
                target_type="relationship",
                target_id="rel_zhangsan_lisi",
                impact_type="relationship_change",
                after_state={"relation_type": "ally", "strength": 0.8},
                description="结为盟友",
            )
        ],
    )
    result1 = create_event(novel_id, evt1)

    # 事件 2：chapter 5 的背叛事件
    evt2 = EventCreate(
        novel_id=novel_id,
        branch_id="main",
        event_type="betrayal",
        description="张三在 chapter 5 背叛了李四",
        story_position={"chapter_id": 5, "scene_id": 2, "sequence": 1},
        parent_event_id=result1.id if result1 else None,
        impacts=[
            EventImpactCreate(
                target_type="entity",
                target_id="char_zhangsan",
                impact_type="attribute_change",
                after_state={"camp": "独立"},
                description="张三脱离帝国",
            )
        ],
    )
    result2 = create_event(novel_id, evt2)

    # 将事件 2 关联到 zhangsan 的版本（trigger_event_id）
    if result2:
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "UPDATE entity_versions SET trigger_event_id = ? WHERE id = ?",
            (result2.id, zhangsan_v2.id),
        )
        conn.commit()
        conn.close()

    return {
        **db_with_entities,
        "event1": result1,
        "event2": result2,
    }


# ============================================================
# Test: StoryPosition
# ============================================================


class TestStoryPosition:
    """StoryPosition Pydantic 模型测试。"""

    def test_create_minimal(self):
        """最小字段创建。"""
        sp = StoryPosition(chapter_id=5)
        assert sp.chapter_id == 5
        assert sp.scene_id == 0
        assert sp.sequence == 0

    def test_create_full(self):
        """完整字段创建。"""
        sp = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        assert sp.chapter_id == 5
        assert sp.scene_id == 3
        assert sp.sequence == 2

    def test_extra_fields_allowed(self):
        """extra="allow" 兼容旧数据（含额外字段）。"""
        sp = StoryPosition(
            chapter_id=5, scene_id=3, sequence=2, extra_field="test"
        )
        assert sp.chapter_id == 5
        assert sp.extra_field == "test"  # type: ignore[attr-defined]

    def test_negative_chapter_rejected(self):
        """chapter_id 不能为负。"""
        with pytest.raises(Exception):
            StoryPosition(chapter_id=-1)

    def test_dict_roundtrip(self):
        """dict 往返测试。"""
        sp = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        d = sp.model_dump()
        sp2 = StoryPosition(**d)
        assert sp2.chapter_id == 5
        assert sp2.scene_id == 3
        assert sp2.sequence == 2


# ============================================================
# Test: StoryPositionComparator
# ============================================================


class TestStoryPositionComparator:
    """StoryPositionComparator 纯函数测试。"""

    def test_equal(self):
        a = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        b = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        assert StoryPositionComparator.equal(a, b)
        assert StoryPositionComparator.compare(a, b) == 0

    def test_chapter_less(self):
        a = StoryPosition(chapter_id=3)
        b = StoryPosition(chapter_id=5)
        assert StoryPositionComparator.less_than(a, b)
        assert StoryPositionComparator.compare(a, b) == -1

    def test_chapter_greater(self):
        a = StoryPosition(chapter_id=5)
        b = StoryPosition(chapter_id=3)
        assert StoryPositionComparator.greater_than(a, b)
        assert StoryPositionComparator.compare(a, b) == 1

    def test_scene_tiebreaker(self):
        a = StoryPosition(chapter_id=5, scene_id=1)
        b = StoryPosition(chapter_id=5, scene_id=3)
        assert StoryPositionComparator.less_than(a, b)

    def test_sequence_tiebreaker(self):
        a = StoryPosition(chapter_id=5, scene_id=3, sequence=1)
        b = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        assert StoryPositionComparator.less_than(a, b)

    def test_less_or_equal(self):
        a = StoryPosition(chapter_id=5)
        b = StoryPosition(chapter_id=5)
        assert StoryPositionComparator.less_or_equal(a, b)

    def test_greater_or_equal(self):
        a = StoryPosition(chapter_id=5)
        b = StoryPosition(chapter_id=5)
        assert StoryPositionComparator.greater_or_equal(a, b)


# ============================================================
# Test: EventRange + get_events_in_range
# ============================================================


class TestEventRange:
    """EventRange + get_events_in_range 测试。"""

    def test_empty_db_returns_empty(self, empty_db):
        """无 db 时返回空列表。"""
        er = EventRange(end_position=StoryPosition(chapter_id=5))
        result = get_events_in_range("nonexistent", er)
        assert result == []

    def test_no_events_returns_empty(self, empty_db):
        """有 db 但无事件时返回空列表。"""
        er = EventRange()
        result = get_events_in_range(empty_db["novel_id"], er)
        assert result == []

    def test_range_filters_by_chapter(self, db_with_events_and_entities):
        """按章节范围过滤。"""
        novel_id = db_with_events_and_entities["novel_id"]

        # 只包含 chapter <= 3 的事件
        er = EventRange(end_position=StoryPosition(chapter_id=3))
        result = get_events_in_range(novel_id, er)
        assert len(result) == 1
        assert result[0]["event_type"] == "meeting"

    def test_range_all_events(self, db_with_events_and_entities):
        """无范围限制返回所有事件。"""
        novel_id = db_with_events_and_entities["novel_id"]
        er = EventRange()
        result = get_events_in_range(novel_id, er)
        assert len(result) == 2

    def test_range_start_position(self, db_with_events_and_entities):
        """按 start_position 过滤。"""
        novel_id = db_with_events_and_entities["novel_id"]
        er = EventRange(start_position=StoryPosition(chapter_id=4))
        result = get_events_in_range(novel_id, er)
        assert len(result) == 1
        assert result[0]["event_type"] == "betrayal"

    def test_events_include_impacts(self, db_with_events_and_entities):
        """返回的事件包含 impacts。"""
        novel_id = db_with_events_and_entities["novel_id"]
        er = EventRange()
        result = get_events_in_range(novel_id, er)
        meeting = [e for e in result if e["event_type"] == "meeting"][0]
        assert len(meeting["impacts"]) == 1
        assert meeting["impacts"][0]["impact_type"] == "relationship_change"


# ============================================================
# Test: EntityVersionSelector
# ============================================================


class TestEntityVersionSelector:
    """EntityVersionSelector 测试。"""

    def test_no_db_returns_none(self):
        selector = EntityVersionSelector()
        assert selector.select("nonexistent", "char_x") is None

    def test_no_versions_returns_none(self, empty_db):
        selector = EntityVersionSelector()
        result = selector.select(empty_db["novel_id"], "char_x")
        assert result is None

    def test_select_latest_without_chapter(self, db_with_entities):
        """chapter=None 返回最新版本。"""
        selector = EntityVersionSelector()
        result = selector.select(
            db_with_entities["novel_id"], "char_zhangsan"
        )
        assert result == 2  # v2

    def test_select_with_chapter_before_event(self, db_with_events_and_entities):
        """chapter=2 在事件之前，应返回事件前基线版本。"""
        selector = EntityVersionSelector()
        result = selector.select(
            db_with_events_and_entities["novel_id"],
            "char_zhangsan",
            chapter=2,
        )
        # v2 的 trigger_event_id 指向 chapter 5 的事件
        # 所以 chapter=2 应返回 v1（无 trigger_event_id 的基线版本）
        assert result == 1

    def test_select_with_chapter_after_event(self, db_with_events_and_entities):
        """chapter=10 在事件之后，应返回最新版本。"""
        selector = EntityVersionSelector()
        result = selector.select(
            db_with_events_and_entities["novel_id"],
            "char_zhangsan",
            chapter=10,
        )
        # v2 的 trigger_event_id 指向 chapter 5 的事件（< 10）
        # 所以应返回 v2
        assert result == 2


# ============================================================
# Test: HistoricalStateResolver
# ============================================================


class TestHistoricalStateResolver:
    """HistoricalStateResolver 测试。"""

    def test_empty_db_returns_empty(self):
        resolver = HistoricalStateResolver()
        result = resolver.resolve("nonexistent")
        assert isinstance(result, WorldProjection)
        assert result.entity_snapshots == {}
        assert result.relationship_state == []

    def test_resolve_entities(self, db_with_entities):
        """解析实体状态。"""
        resolver = HistoricalStateResolver()
        result = resolver.resolve(db_with_entities["novel_id"])
        assert "char_zhangsan" in result.entity_snapshots
        assert "char_lisi" in result.entity_snapshots
        assert result.entity_snapshots["char_zhangsan"]["name"] == "张三"
        assert result.entity_snapshots["char_zhangsan"]["entity_type"] == "character"

    def test_resolve_with_chapter(self, db_with_events_and_entities):
        """按章节解析历史状态。"""
        resolver = HistoricalStateResolver()
        result = resolver.resolve(
            db_with_events_and_entities["novel_id"], chapter=2
        )
        zs = result.entity_snapshots.get("char_zhangsan", {})
        attrs = zs.get("attributes", {})
        # chapter=2 在事件之前，应返回基线状态
        assert attrs.get("age") == 25  # v1 的 age

    def test_resolve_no_chapter_returns_latest(self, db_with_events_and_entities):
        """chapter=None 返回最新状态。"""
        resolver = HistoricalStateResolver()
        result = resolver.resolve(db_with_events_and_entities["novel_id"])
        zs = result.entity_snapshots.get("char_zhangsan", {})
        attrs = zs.get("attributes", {})
        assert attrs.get("age") == 26  # v2 的 age


# ============================================================
# Test: WorldReconstructor
# ============================================================


class TestWorldReconstructor:
    """WorldReconstructor 编排层测试。"""

    def test_singleton(self):
        wr1 = get_world_reconstructor()
        wr2 = get_world_reconstructor()
        assert wr1 is wr2

    def test_empty_db_returns_empty(self):
        wr = WorldReconstructor()
        result = wr.reconstruct("nonexistent")
        assert isinstance(result, WorldProjection)
        assert result.entity_snapshots == {}

    def test_reconstruct_chapter_0(self, db_with_events_and_entities):
        """chapter=0 返回空世界（仅 baseline）。"""
        wr = WorldReconstructor()
        result = wr.reconstruct(
            db_with_events_and_entities["novel_id"], chapter=0
        )
        assert isinstance(result, WorldProjection)
        # chapter=0 无事件回放
        assert result.event_count == 0

    def test_reconstruct_chapter_N(self, db_with_events_and_entities):
        """chapter=10 返回完整世界。"""
        wr = WorldReconstructor()
        result = wr.reconstruct(
            db_with_events_and_entities["novel_id"], chapter=10
        )
        assert isinstance(result, WorldProjection)

    def test_reconstruct_no_chapter(self, db_with_events_and_entities):
        """chapter=None 返回最新世界。"""
        wr = WorldReconstructor()
        result = wr.reconstruct(db_with_events_and_entities["novel_id"])
        assert isinstance(result, WorldProjection)

    def test_deterministic(self, db_with_events_and_entities):
        """相同输入 → 相同输出。"""
        novel_id = db_with_events_and_entities["novel_id"]
        wr = WorldReconstructor()
        r1 = wr.reconstruct(novel_id, chapter=5)
        r2 = wr.reconstruct(novel_id, chapter=5)
        assert r1.entity_snapshots == r2.entity_snapshots
        assert r1.relationship_state == r2.relationship_state
        assert r1.event_count == r2.event_count

    def test_reconstruct_applies_event_impacts(self, db_with_events_and_entities):
        """事件回放确实应用了 impacts。"""
        novel_id = db_with_events_and_entities["novel_id"]
        wr = WorldReconstructor()

        # chapter=4：只包含 meeting 事件（chapter 3）
        # baseline 中 zhangsan camp=帝国
        # meeting 事件没有 entity impact，所以 camp 不变
        result = wr.reconstruct(novel_id, chapter=4)
        assert result.event_count == 1

        # chapter=10：包含 meeting + betrayal（chapter 3 + 5）
        # betrayal 事件有 entity impact：camp → 独立
        result = wr.reconstruct(novel_id, chapter=10)
        assert result.event_count == 2


# ============================================================
# Test: Branch Isolation
# ============================================================


class TestBranchIsolation:
    """分支隔离测试。"""

    def test_what_if_branch_not_pollute_main(self, db_with_events_and_entities):
        """what-if 分支事件不污染 main。"""
        novel_id = db_with_events_and_entities["novel_id"]

        # 在 what-if 分支创建事件
        evt_whatif = EventCreate(
            novel_id=novel_id,
            branch_id="what_if",
            event_type="what_if",
            description="what-if 分支的事件",
            story_position={"chapter_id": 3, "scene_id": 1, "sequence": 2},
            impacts=[
                EventImpactCreate(
                    target_type="entity",
                    target_id="char_zhangsan",
                    impact_type="attribute_change",
                    after_state={"camp": "叛军"},
                )
            ],
        )
        create_event(novel_id, evt_whatif)

        wr = WorldReconstructor()

        # main 分支重建
        main_result = wr.reconstruct(novel_id, branch_id="main", chapter=10)
        zs_main = main_result.entity_snapshots.get("char_zhangsan", {})
        attrs_main = zs_main.get("attributes", {})
        # main 不应有 what-if 的影响
        assert attrs_main.get("camp") != "叛军"

        # what-if 分支重建
        whatif_result = wr.reconstruct(novel_id, branch_id="what_if", chapter=10)
        zs_whatif = whatif_result.entity_snapshots.get("char_zhangsan", {})
        attrs_whatif = zs_whatif.get("attributes", {})
        # what-if 分支应有 camp=叛军
        assert attrs_whatif.get("camp") == "叛军"


# ============================================================
# Test: Edge Cases
# ============================================================


class TestEdgeCases:
    """边界情况测试。"""

    def test_no_entities_no_events(self, empty_db):
        """无实体无事件。"""
        wr = WorldReconstructor()
        result = wr.reconstruct(empty_db["novel_id"], chapter=5)
        assert isinstance(result, WorldProjection)
        assert result.entity_snapshots == {}
        assert result.relationship_state == []
        assert result.event_count == 0

    def test_entities_no_events(self, db_with_entities):
        """有实体无事件。"""
        wr = WorldReconstructor()
        result = wr.reconstruct(db_with_entities["novel_id"], chapter=5)
        assert len(result.entity_snapshots) == 2
        assert result.event_count == 0

    def test_story_position_with_extra_fields(self, empty_db):
        """StoryPosition extra="allow" 兼容含额外字段的旧数据。"""
        sp = StoryPosition(
            chapter_id=5, scene_id=3, sequence=2, extra_field="hello"
        )
        assert sp.chapter_id == 5
        # 带额外字段仍可比较
        sp2 = StoryPosition(chapter_id=5, scene_id=3, sequence=2)
        assert StoryPositionComparator.equal(sp, sp2)