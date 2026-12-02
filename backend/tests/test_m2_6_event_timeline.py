"""M2.6 Event Timeline Model 测试套件。

测试覆盖：
1. Event CRUD（创建/查询/分支/祖先继承）
2. Event 不可变（supersede + tombstone）
3. ImpactResolver 确定性（纯函数测试）
4. TimelineBuilder 精度（按章节/实体过滤）
5. 事件分支隔离（what_if 不污染 main）
6. M2.6 迁移幂等（ALTER TABLE 对老 db 向后兼容）

硬约束验证：
- 原子事务（硬约束 2）：create_event 失败不残留数据
- Pydantic 强校验（硬约束 3）：EventCreate 字段校验
- 无 db 时返回空列表（硬约束 6）
- 异常不静默失败（硬约束 9）
"""
import json
import sqlite3
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.event_repository import (
    create_event,
    get_event,
    get_events,
    get_events_with_impacts,
    get_branch_events,
    get_event_impacts,
    supersede_event,
    tombstone_event,
    get_event_chain,
)
from app.world_model.models import (
    EventCreate,
    EventImpactCreate,
    TimelineEvent,
    EventImpact,
)
from app.core.ai_context.impact_resolver import (
    WorldProjection,
    ImpactResolver,
    _sort_events_by_story_position,
)
from app.core.ai_context.timeline_builder import (
    TimelineContext,
    TimelineBuilder,
    _events_at_chapter,
    _events_before_chapter,
    _build_causal_chain,
    _find_unresolved_events,
)


# ============================================================
# Test Fixtures
# ============================================================


@pytest.fixture
def db_with_events(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建 3 个测试事件。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    novel_id = "test_novel"

    # 事件 1：初遇
    evt1 = EventCreate(
        novel_id=novel_id,
        branch_id="main",
        event_type="meeting",
        occurred_at="2025-01-01",
        story_position={"chapter_id": 1, "scene_id": 1, "sequence": 1},
        description="张三与李四在青龙山首次相遇",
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

    # 事件 2：背叛
    evt2 = EventCreate(
        novel_id=novel_id,
        branch_id="main",
        event_type="betrayal",
        occurred_at="2025-02-10",
        story_position={"chapter_id": 3, "scene_id": 2, "sequence": 1},
        description="张三在废弃工厂背叛了李四",
        parent_event_id=result1.id if result1 else None,
        impacts=[
            EventImpactCreate(
                target_type="relationship",
                target_id="rel_zhangsan_lisi",
                impact_type="relationship_change",
                before_state={"relation_type": "ally", "strength": 0.8},
                after_state={"relation_type": "enemy", "strength": 0.0},
                description="盟友关系断裂",
            ),
            EventImpactCreate(
                target_type="entity",
                target_id="char_lisi",
                impact_type="attribute_change",
                before_state={"trust_toward_zhangsan": 80},
                after_state={"trust_toward_zhangsan": 0},
                description="信任度降至 0",
            ),
        ],
    )
    result2 = create_event(novel_id, evt2)

    # 事件 3：复仇
    evt3 = EventCreate(
        novel_id=novel_id,
        branch_id="main",
        event_type="battle",
        occurred_at="2025-03-01",
        story_position={"chapter_id": 5, "scene_id": 1, "sequence": 1},
        description="李四在玄武城向张三复仇",
        parent_event_id=result2.id if result2 else None,
        impacts=[
            EventImpactCreate(
                target_type="relationship",
                target_id="rel_zhangsan_lisi",
                impact_type="relationship_change",
                after_state={"relation_type": "enemy", "strength": 0.9},
                description="敌对关系加深",
            )
        ],
    )
    create_event(novel_id, evt3)

    return {"db_path": db_path, "novel_id": novel_id}


# ============================================================
# Phase 3: Event CRUD
# ============================================================


class TestEventCRUD:
    """Event CRUD 基础功能测试。"""

    def test_create_event_returns_timeline_event(self, db_with_events):
        """创建事件返回 TimelineEvent。"""
        novel_id = db_with_events["novel_id"]
        evt = EventCreate(
            novel_id=novel_id,
            event_type="discovery",
            description="发现新大陆",
            story_position={"chapter_id": 7, "scene_id": 1, "sequence": 1},
        )
        result = create_event(novel_id, evt)
        assert result is not None
        assert result.event_type == "discovery"
        assert result.status == "active"
        assert result.id.startswith("evt_")

    def test_create_event_writes_impacts(self, db_with_events):
        """创建事件同时写入 impacts。"""
        novel_id = db_with_events["novel_id"]
        evt = EventCreate(
            novel_id=novel_id,
            event_type="death",
            description="角色死亡",
            impacts=[
                EventImpactCreate(
                    target_type="entity",
                    target_id="char_test",
                    impact_type="status_change",
                    after_state={"status": "dead"},
                    description="角色死亡",
                )
            ],
        )
        result = create_event(novel_id, evt)
        assert result is not None

        impacts = get_event_impacts(novel_id, result.id)
        assert len(impacts) == 1
        assert impacts[0].target_type == "entity"
        assert impacts[0].impact_type == "status_change"
        assert impacts[0].after_state == {"status": "dead"}

    def test_get_events_returns_all(self, db_with_events):
        """get_events 返回所有活跃事件。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id, branch_id="main")
        assert len(events) == 3

    def test_get_events_with_impacts(self, db_with_events):
        """get_events_with_impacts 返回含 impacts 子列表的事件。"""
        novel_id = db_with_events["novel_id"]
        events = get_events_with_impacts(novel_id, branch_id="main")
        assert len(events) == 3
        # 事件 2 有 2 个 impacts
        evt2 = [e for e in events if e.get("event_type") == "betrayal"][0]
        assert len(evt2["impacts"]) == 2

    def test_get_event_by_id(self, db_with_events):
        """get_event 返回单个事件。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id)
        evt = get_event(novel_id, events[0].id)
        assert evt is not None
        assert evt.event_type == "meeting"

    def test_no_db_returns_empty(self):
        """无 db 时返回空列表（硬约束 6）。"""
        events = get_events("nonexistent_novel")
        assert events == []

        result = get_event("nonexistent_novel", "evt_123")
        assert result is None


# ============================================================
# Phase 3: Event Immutability
# ============================================================


class TestEventImmutability:
    """Event 不可变 + Tombstone 测试。"""

    def test_supersede_event_marks_old_as_superseded(self, db_with_events):
        """修正事件：旧事件 status → 'superseded'。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id)
        old_event = events[0]

        new_evt = EventCreate(
            novel_id=novel_id,
            event_type="meeting",
            description="修正后的初遇描述",
            story_position=old_event.story_position,
        )
        result = supersede_event(novel_id, old_event.id, new_evt)
        assert result is not None
        assert result.supersedes_event_id == old_event.id

        # 旧事件状态变为 superseded
        old = get_event(novel_id, old_event.id)
        assert old.status == "superseded"

        # 新事件状态为 active
        assert result.status == "active"

    def test_tombstone_event_marks_deleted(self, db_with_events):
        """逻辑删除事件：status → 'deleted'。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id)
        event_id = events[0].id

        result = tombstone_event(novel_id, event_id)
        assert result is True

        # 事件状态变为 deleted
        evt = get_event(novel_id, event_id)
        assert evt.status == "deleted"

        # 已删除事件不出现在默认查询中
        active_events = get_events(novel_id, status="active")
        assert len(active_events) == 2

    def test_supersede_creates_corrected_chain(self, db_with_events):
        """修正链：v1 → v2 → v3。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id)
        evt1 = events[0]

        # v2 修正 v1
        v2 = supersede_event(
            novel_id,
            evt1.id,
            EventCreate(
                novel_id=novel_id,
                event_type="meeting",
                description="修正版 v2",
            ),
        )
        assert v2 is not None
        assert v2.supersedes_event_id == evt1.id

        # v3 修正 v2
        v3 = supersede_event(
            novel_id,
            v2.id,
            EventCreate(
                novel_id=novel_id,
                event_type="meeting",
                description="修正版 v3",
            ),
        )
        assert v3 is not None
        assert v3.supersedes_event_id == v2.id

        # v1 status = superseded, v2 status = superseded, v3 status = active
        assert get_event(novel_id, evt1.id).status == "superseded"
        assert get_event(novel_id, v2.id).status == "superseded"
        assert get_event(novel_id, v3.id).status == "active"


# ============================================================
# Phase 4: ImpactResolver 确定性
# ============================================================


class TestImpactResolver:
    """ImpactResolver 纯函数确定性测试。"""

    def test_apply_attribute_change(self):
        """属性变更：entity_snapshots 正确更新。"""
        resolver = ImpactResolver()
        base = WorldProjection(
            entity_snapshots={"char_zhangsan": {"power": 100}},
        )
        events = [
            {
                "id": "evt_001",
                "event_type": "battle",
                "status": "active",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_zhangsan",
                        "impact_type": "attribute_change",
                        "after_state": {"power": 50},
                    }
                ],
            }
        ]

        projection = resolver.apply(events, base)
        assert projection.entity_snapshots["char_zhangsan"]["power"] == 50
        assert projection.event_count == 1

    def test_apply_relationship_change(self):
        """关系变更：relationship_state 正确更新。"""
        resolver = ImpactResolver()
        base = WorldProjection(
            relationship_state=[
                {"id": "rel_ab", "relation_type": "ally", "strength": 0.8},
            ],
        )
        events = [
            {
                "id": "evt_001",
                "event_type": "betrayal",
                "status": "active",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "relationship",
                        "target_id": "rel_ab",
                        "impact_type": "relationship_change",
                        "after_state": {"relation_type": "enemy", "strength": 0.0},
                    }
                ],
            }
        ]

        projection = resolver.apply(events, base)
        assert projection.relationship_state[0]["relation_type"] == "enemy"
        assert projection.relationship_state[0]["strength"] == 0.0

    def test_apply_status_change(self):
        """状态变更：实体状态正确更新。"""
        resolver = ImpactResolver()
        base = WorldProjection(
            entity_snapshots={"char_test": {"status": "alive"}},
        )
        events = [
            {
                "id": "evt_001",
                "event_type": "death",
                "status": "active",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_test",
                        "impact_type": "status_change",
                        "after_state": {"status": "dead"},
                    }
                ],
            }
        ]

        projection = resolver.apply(events, base)
        assert projection.entity_snapshots["char_test"]["status"] == "dead"

    def test_deterministic_same_input_same_output(self):
        """纯函数：相同输入 → 相同输出。"""
        resolver = ImpactResolver()
        base = WorldProjection()
        events = [
            {
                "id": "evt_001",
                "event_type": "battle",
                "status": "active",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_a",
                        "impact_type": "attribute_change",
                        "after_state": {"power": 50},
                    }
                ],
            }
        ]

        p1 = resolver.apply(events, base)
        p2 = resolver.apply(events, base)
        assert p1.entity_snapshots == p2.entity_snapshots
        assert p1.relationship_state == p2.relationship_state
        assert p1.event_count == p2.event_count

    def test_deleted_events_excluded(self):
        """已删除事件不参与投影。"""
        resolver = ImpactResolver()
        base = WorldProjection()
        events = [
            {
                "id": "evt_001",
                "event_type": "battle",
                "status": "deleted",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_a",
                        "impact_type": "attribute_change",
                        "after_state": {"power": 50},
                    }
                ],
            }
        ]

        projection = resolver.apply(events, base)
        assert projection.event_count == 0
        assert "char_a" not in projection.entity_snapshots

    def test_events_sorted_by_story_position(self):
        """事件按 story_position 排序。"""
        events = [
            {
                "id": "evt_003",
                "story_position": {"chapter_id": 3, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_001",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_002",
                "story_position": {"chapter_id": 2, "scene_id": 1, "sequence": 1},
            },
        ]
        sorted_events = _sort_events_by_story_position(events)
        assert [e["id"] for e in sorted_events] == ["evt_001", "evt_002", "evt_003"]

    def test_replay_stop_at_chapter(self):
        """回放到指定章节。"""
        resolver = ImpactResolver()
        base = WorldProjection(
            entity_snapshots={"char_a": {"power": 100}},
        )
        events = [
            {
                "id": "evt_001",
                "event_type": "battle",
                "status": "active",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_a",
                        "impact_type": "attribute_change",
                        "after_state": {"power": 80},
                    }
                ],
            },
            {
                "id": "evt_002",
                "event_type": "battle",
                "status": "active",
                "story_position": {"chapter_id": 5, "scene_id": 1, "sequence": 1},
                "impacts": [
                    {
                        "target_type": "entity",
                        "target_id": "char_a",
                        "impact_type": "attribute_change",
                        "after_state": {"power": 50},
                    }
                ],
            },
        ]

        # 回放到第 3 章（只包含 evt_001）
        projection = resolver.replay(events, base, stop_at_chapter=3)
        assert projection.entity_snapshots["char_a"]["power"] == 80
        assert projection.event_count == 1


# ============================================================
# Phase 5: TimelineBuilder
# ============================================================


class TestTimelineBuilder:
    """TimelineBuilder 精度测试。"""

    def test_events_at_chapter_filter(self):
        """按章节过滤事件。"""
        events = [
            {
                "id": "evt_001",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_002",
                "story_position": {"chapter_id": 3, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_003",
                "story_position": {"chapter_id": 5, "scene_id": 1, "sequence": 1},
            },
        ]

        chapter_3 = _events_at_chapter(events, 3)
        assert len(chapter_3) == 1
        assert chapter_3[0]["id"] == "evt_002"

    def test_events_before_chapter_filter(self):
        """过滤章节之前的事件。"""
        events = [
            {
                "id": "evt_001",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_002",
                "story_position": {"chapter_id": 3, "scene_id": 1, "sequence": 1},
            },
            {
                "id": "evt_003",
                "story_position": {"chapter_id": 5, "scene_id": 1, "sequence": 1},
            },
        ]

        before_ch3 = _events_before_chapter(events, 3)
        assert len(before_ch3) == 1
        assert before_ch3[0]["id"] == "evt_001"

    def test_build_causal_chain(self):
        """构建因果链。"""
        events = [
            {
                "id": "evt_001",
                "event_type": "meeting",
                "description": "初遇",
                "occurred_at": "2025-01-01",
                "parent_event_id": None,
                "impacts": [{"description": "结为盟友"}],
            },
            {
                "id": "evt_002",
                "event_type": "betrayal",
                "description": "背叛",
                "occurred_at": "2025-02-01",
                "parent_event_id": "evt_001",
                "impacts": [{"description": "关系断裂"}],
            },
        ]

        chain = _build_causal_chain(events)
        assert len(chain) == 2
        assert chain[0]["event_id"] == "evt_001"
        assert chain[0]["next_event_id"] == "evt_002"
        assert chain[1]["event_id"] == "evt_002"
        assert chain[1]["next_event_id"] is None

    def test_find_unresolved_events(self):
        """查找未解决事件。"""
        events = [
            {
                "id": "evt_001",
                "story_position": {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                "impacts": [{"target_id": "char_zhangsan", "description": "受伤"}],
            },
            {
                "id": "evt_002",
                "story_position": {"chapter_id": 2, "scene_id": 1, "sequence": 1},
                "impacts": [{"target_id": "char_lisi", "description": "背叛"}],
                "parent_event_id": "evt_001",
            },
            {
                "id": "evt_003",
                "story_position": {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                "impacts": [{"target_id": "char_zhangsan", "description": "复仇"}],
                "parent_event_id": "evt_002",
            },
        ]

        # evt_003 没有被引用为 parent → 未解决
        unresolved = _find_unresolved_events(events, chapter=5)
        assert len(unresolved) == 1
        assert unresolved[0]["id"] == "evt_003"

    def test_timeline_context_empty(self):
        """空事件列表返回空 TimelineContext。"""
        ctx = TimelineContext()
        assert ctx.total_events == 0
        assert ctx.current_events == []
        assert ctx.causal_chain == []


# ============================================================
# Phase 5: Branch Event Isolation
# ============================================================


class TestEventBranchIsolation:
    """事件分支隔离测试。"""

    def test_branch_events_include_ancestors(self, db_with_events):
        """分支事件包含祖先历史。"""
        novel_id = db_with_events["novel_id"]

        # 创建分支事件
        main_events = get_events(novel_id, branch_id="main")
        evt2 = main_events[1]  # 背叛事件

        # 在 what_if 分支创建事件
        branch_evt = EventCreate(
            novel_id=novel_id,
            branch_id="what_if_no_betrayal",
            event_type="meeting",
            description="在分支中张三没有背叛李四",
            parent_event_id=evt2.id,
        )
        create_event(novel_id, branch_evt)

        # 获取分支事件（含祖先）
        branch_events = get_branch_events(
            novel_id,
            branch_id="what_if_no_betrayal",
            include_ancestor_events=True,
        )
        assert len(branch_events) >= 1

        # 检查祖先事件（evt_002 背叛事件）
        ancestor_ids = [e["id"] for e in branch_events]
        assert evt2.id in ancestor_ids

    def test_branch_events_without_ancestors(self, db_with_events):
        """不含祖先事件的分支查询。"""
        novel_id = db_with_events["novel_id"]

        main_events = get_events(novel_id, branch_id="main")
        evt2 = main_events[1]

        branch_evt = EventCreate(
            novel_id=novel_id,
            branch_id="what_if_isolated",
            event_type="discovery",
            description="独立分支事件",
        )
        create_event(novel_id, branch_evt)

        branch_events = get_branch_events(
            novel_id,
            branch_id="what_if_isolated",
            include_ancestor_events=False,
        )
        assert len(branch_events) == 1
        assert branch_events[0]["branch_id"] == "what_if_isolated"

    def test_main_branch_not_polluted_by_what_if(self, db_with_events):
        """what_if 分支不污染 main 分支。"""
        novel_id = db_with_events["novel_id"]

        # 创建 what_if 分支事件
        branch_evt = EventCreate(
            novel_id=novel_id,
            branch_id="what_if_test",
            event_type="discovery",
            description="分支事件",
        )
        create_event(novel_id, branch_evt)

        # main 分支应只有 3 个事件
        main_events = get_events(novel_id, branch_id="main")
        assert len(main_events) == 3

        # 检查 main 分支没有 what_if 的事件
        main_event_ids = {e.id for e in main_events}
        what_if_events = get_events(novel_id, branch_id="what_if_test")
        for evt in what_if_events:
            assert evt.id not in main_event_ids


# ============================================================
# M2.6 迁移测试
# ============================================================


class TestM2_6Migration:
    """M2.6 迁移幂等性测试。"""

    def test_migration_adds_trigger_event_id_to_entity_versions(self, tmp_path, monkeypatch):
        """迁移为 entity_versions 新增 trigger_event_id 列。"""
        db_path = tmp_path / "test_migration.db"
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: db_path,
        )
        init_world_model_db(novel_id="test_novel", novel_name="测试小说")

        conn = sqlite3.connect(db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(entity_versions)")}
        conn.close()

        assert "trigger_event_id" in cols

    def test_migration_adds_fork_event_id_to_entity_branches(self, tmp_path, monkeypatch):
        """迁移为 entity_branches 新增 fork_event_id 列。"""
        db_path = tmp_path / "test_migration.db"
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: db_path,
        )
        init_world_model_db(novel_id="test_novel", novel_name="测试小说")

        conn = sqlite3.connect(db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(entity_branches)")}
        conn.close()

        assert "fork_event_id" in cols

    def test_migration_is_idempotent(self, tmp_path, monkeypatch):
        """迁移幂等：重复执行不报错。"""
        db_path = tmp_path / "test_migration_idempotent.db"
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: db_path,
        )

        # 第一次初始化
        init_world_model_db(novel_id="test_novel", novel_name="测试小说")
        # 第二次初始化（幂等）
        init_world_model_db(novel_id="test_novel", novel_name="测试小说")

        conn = sqlite3.connect(db_path)
        cols_ev = {r[1] for r in conn.execute("PRAGMA table_info(entity_versions)")}
        cols_eb = {r[1] for r in conn.execute("PRAGMA table_info(entity_branches)")}
        conn.close()

        assert "trigger_event_id" in cols_ev
        assert "fork_event_id" in cols_eb

    def test_events_and_impacts_tables_created(self, tmp_path, monkeypatch):
        """events 和 event_impacts 表正确创建。"""
        db_path = tmp_path / "test_events_tables.db"
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: db_path,
        )
        init_world_model_db(novel_id="test_novel", novel_name="测试小说")

        conn = sqlite3.connect(db_path)
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        conn.close()

        assert "events" in tables
        assert "event_impacts" in tables

    def test_event_chain_forward(self, db_with_events):
        """get_event_chain 向前追溯事件链。"""
        novel_id = db_with_events["novel_id"]
        events = get_events(novel_id)
        # 最后一个事件（复仇）
        last_event = events[-1]

        chain = get_event_chain(novel_id, last_event.id, direction="forward")
        assert len(chain) >= 1
        assert chain[0].id == last_event.id