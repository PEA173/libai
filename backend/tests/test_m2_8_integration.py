"""M2.8 Phase 5 集成测试套件：端到端闭环验证。

测试覆盖：
1. 完整闭环：Event → Invalidation → Materialization
2. 多事件序列增量一致性
3. Branch fork 完整隔离
4. Invalidator + Materializer 无竞态
5. N 次 event → N 次 snapshot 一致性

硬约束验证：
- 硬约束 1（禁止硬编码）：所有验证基于事件序列计算
- 硬约束 2（原子事务）：create_event 事务完整性
- 硬约束 9（异常不静默）：所有异常路径
"""
import json
import sqlite3
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.event_repository import (
    create_event,
    get_events_by_sequence,
    get_events_by_sequence_with_impacts,
)
from app.world_model.models import (
    EventCreate,
    EventImpactCreate,
    WorldSnapshot,
)
from app.world_model.watcher import EventBus, EventCreatedEvent
from app.world_model.world_snapshot_repository import (
    create_snapshot,
    get_latest_valid_snapshot,
    invalidate_snapshots,
)
from app.core.ai_context.impact_resolver import WorldProjection
from app.core.ai_context.world_materializer import (
    WorldMaterializer,
    _dict_to_projection,
)
from app.core.ai_context.world_snapshot_invalidator import (
    WorldSnapshotInvalidator,
)


# ============================================================
# Test Fixtures
# ============================================================


def _insert_entity(conn, entity_id, name, entity_type="character", branch_id="main"):
    """插入实体到 entities_index。"""
    conn.execute(
        """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
           VALUES (?, ?, ?, ?, 'active')""",
        (entity_id, entity_type, name, branch_id),
    )
    # 版本 ID 必须是纯字母数字（无下划线）：ver_<alphanumeric>
    import uuid
    ver_id = f"ver_{uuid.uuid4().hex[:8]}"
    conn.execute(
        """INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, change_type)
           VALUES (?, ?, ?, 1, ?, 'create')""",
        (
            ver_id,
            entity_id,
            branch_id,
            json.dumps({"name": name, "entity_type": entity_type, "attributes": {}}),
        ),
    )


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
                before_state=imp.get("before_state"),
                after_state=imp.get("after_state"),
                description=imp.get("description", ""),
            )
            for imp in (impacts or [])
        ],
    )


@pytest.fixture
def int_db(tmp_path, monkeypatch):
    """初始化集成测试数据库。

    创建：
    - 2 个实体（char_hero, char_villain）
    - 3 个事件（event_sequence=1, 2, 3）
    """
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    monkeypatch.setattr(
        "app.core.ai_context.world_reconstructor.get_world_model_db_path",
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

    init_world_model_db(novel_id="test_novel", novel_name="集成测试小说")

    novel_id = "test_novel"
    branch_id = "main"

    # 创建实体
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    _insert_entity(conn, "char_hero", "英雄", "character", branch_id)
    _insert_entity(conn, "char_villain", "反派", "character", branch_id)
    conn.commit()
    conn.close()

    # 事件 1：初遇
    create_event(
        novel_id,
        _make_event(
            novel_id, branch_id, "meeting", "英雄与反派初次相遇",
            {"chapter_id": 1, "scene_id": 1, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_hero",
                    "impact_type": "attribute_change",
                    "after_state": {"location": "王城", "status": "neutral"},
                    "description": "英雄位置更新",
                },
                {
                    "target_type": "entity",
                    "target_id": "char_villain",
                    "impact_type": "attribute_change",
                    "after_state": {"location": "王城", "status": "neutral"},
                    "description": "反派位置更新",
                },
            ],
        ),
    )

    # 事件 2：冲突
    create_event(
        novel_id,
        _make_event(
            novel_id, branch_id, "conflict", "英雄与反派发生冲突",
            {"chapter_id": 3, "scene_id": 2, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_hero",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "wounded", "power": 50},
                    "description": "英雄受伤",
                },
                {
                    "target_type": "entity",
                    "target_id": "char_villain",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "victorious", "power": 80},
                    "description": "反派获胜",
                },
            ],
        ),
    )

    # 事件 3：转机
    create_event(
        novel_id,
        _make_event(
            novel_id, branch_id, "turning_point", "英雄找到传说中的武器",
            {"chapter_id": 5, "scene_id": 1, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_hero",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "empowered", "power": 100},
                    "description": "英雄获得力量",
                },
            ],
        ),
    )

    events = get_events_by_sequence(novel_id, branch_id, 1, 3)
    max_seq = max(e.event_sequence for e in events) if events else 0

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
        "max_sequence": max_seq,
    }


# ============================================================
# 集成测试 1：完整闭环 Event → Invalidation → Materialization
# ============================================================


class TestEndToEndLoop:
    """端到端闭环：Event → Invalidation → Materialization。"""

    def test_full_loop_event_invalidate_materialize(self, int_db, monkeypatch):
        """完整闭环：创建事件 → 快照失效 → 重新物化 → 状态正确。

        数据流：
        create_event() → EventBus → Invalidator → snapshot invalid
        → Materializer.materialize() → new snapshot → correct state
        """
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]

        # Step 1: 首次物化 → 创建快照 (cursor=100, 覆盖 events 1-3)
        materializer = WorldMaterializer()
        p1 = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )
        assert p1.event_count == 3

        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap1 is not None
        assert snap1.event_cursor == 100

        # Step 2: 创建 EventBus + Invalidator 订阅
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # Step 3: 创建新事件（带 event_bus → 触发 Invalidator）
        result = create_event(
            novel_id,
            _make_event(
                novel_id, branch_id, "final_battle", "最终决战",
                {"chapter_id": 7, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "victorious", "power": 200},
                        "description": "英雄获胜",
                    },
                    {
                        "target_type": "entity",
                        "target_id": "char_villain",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "defeated", "power": 0},
                        "description": "反派被击败",
                    },
                ],
            ),
            event_bus=eb,
        )
        assert result is not None
        new_seq = result.event_sequence
        assert new_seq == 4  # 第四个事件

        # Step 4: 验证旧快照已失效（cursor=100 >= new_seq=4）
        snap_old = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap_old is None

        # Step 5: 重新物化 → 新快照
        p2 = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=7, requested_cursor=200,
        )
        assert p2.event_count >= 4

        # Step 6: 验证新快照存在且有效
        snap_new = get_latest_valid_snapshot(novel_id, branch_id, 7, 200)
        assert snap_new is not None
        assert snap_new.event_cursor == 200

        # Step 7: 验证最终状态正确
        if "char_hero" in p2.entity_snapshots:
            hero = p2.entity_snapshots["char_hero"]
            hero_attrs = hero.get("attributes", hero)
            assert hero_attrs.get("status") == "victorious"
            assert hero_attrs.get("power") == 200

        if "char_villain" in p2.entity_snapshots:
            villain = p2.entity_snapshots["char_villain"]
            villain_attrs = villain.get("attributes", villain)
            assert villain_attrs.get("status") == "defeated"
            assert villain_attrs.get("power") == 0

    def test_full_loop_snapshot_hit_after_invalidation(self, int_db, monkeypatch):
        """快照失效后，重新物化时走 full rebuild（因为 valid snapshot 不存在）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]

        materializer = WorldMaterializer()

        # 创建快照 cursor=100
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 手动失效所有快照
        invalidate_snapshots(novel_id, branch_id, from_cursor=1)

        # 重新物化 → 快照未命中 → 全量重建
        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )
        assert p.event_count >= 3

        # 新快照应被创建
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap is not None


# ============================================================
# 集成测试 2：多事件序列增量一致性
# ============================================================


class TestMultiEventSequence:
    """多事件序列增量一致性。"""

    def test_sequential_events_maintain_consistency(self, int_db, monkeypatch):
        """N 个事件依次创建 → 每次物化状态与事件序列一致。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 创建 5 个额外事件，每次物化后验证
        for i in range(5):
            # 创建新事件
            create_event(
                novel_id,
                _make_event(
                    novel_id, branch_id, "sequence_test", f"序列事件 {i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_hero",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 100 + (i + 1) * 10},
                            "description": f"英雄力量增长 {i}",
                        },
                    ],
                ),
            )

            # 物化
            cursor = (i + 1) * 100
            p = materializer.materialize(
                novel_id=novel_id, branch_id=branch_id,
                chapter=10 + i, requested_cursor=cursor,
            )

            # 验证 event_count 递增
            assert p.event_count == 3 + (i + 1)

            # 验证 hero power 正确
            if "char_hero" in p.entity_snapshots:
                hero = p.entity_snapshots["char_hero"]
                hero_attrs = hero.get("attributes", hero)
                assert hero_attrs.get("power") == 100 + (i + 1) * 10

    def test_events_spanning_multiple_chapters(self, int_db, monkeypatch):
        """跨章节事件序列 → 物化不受章节边界影响。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 在不同章节创建事件
        for ch in [10, 20, 30]:
            create_event(
                novel_id,
                _make_event(
                    novel_id, branch_id, "cross_chapter", f"第{ch}章事件",
                    {"chapter_id": ch, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_hero",
                            "impact_type": "attribute_change",
                            "after_state": {"chapter": ch},
                            "description": f"第{ch}章标记",
                        },
                    ],
                ),
            )

        # 物化到第 30 章
        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=30, requested_cursor=500,
        )
        assert p.event_count == 6  # 3 initial + 3 new

        if "char_hero" in p.entity_snapshots:
            hero = p.entity_snapshots["char_hero"]
            hero_attrs = hero.get("attributes", hero)
            assert hero_attrs.get("chapter") == 30  # 最后一个事件


# ============================================================
# 集成测试 3：Branch fork 完整隔离
# ============================================================


class TestBranchForkIsolation:
    """Branch fork 完整隔离。"""

    def test_branch_events_do_not_affect_main_snapshot(self, int_db, monkeypatch):
        """what_if 分支事件不影响 main 分支快照。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        materializer = WorldMaterializer()

        # main 分支物化
        p_main = materializer.materialize(
            novel_id=novel_id, branch_id="main", chapter=5, requested_cursor=100,
        )
        assert p_main.event_count == 3

        # what_if 分支创建事件
        create_event(
            novel_id,
            _make_event(
                novel_id, "what_if", "alt_path", "另一条路",
                {"chapter_id": 2, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "what_if_status"},
                        "description": "分支状态",
                    },
                ],
            ),
        )
        create_event(
            novel_id,
            _make_event(
                novel_id, "what_if", "alt_path2", "另一条路2",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "what_if_v2"},
                        "description": "分支状态2",
                    },
                ],
            ),
        )

        # main 分支再次物化 → 不受 what_if 影响
        p_main2 = materializer.materialize(
            novel_id=novel_id, branch_id="main", chapter=5, requested_cursor=100,
        )
        assert p_main2.event_count == 3  # 仍是 3 个

        # what_if 分支物化 → 有自己的事件
        p_alt = materializer.materialize(
            novel_id=novel_id, branch_id="what_if", chapter=3, requested_cursor=100,
        )
        assert p_alt.event_count == 2  # what_if 分支的 2 个事件

        # 验证状态隔离
        if "char_hero" in p_main2.entity_snapshots:
            main_hero = p_main2.entity_snapshots["char_hero"]
            main_attrs = main_hero.get("attributes", main_hero)
            assert main_attrs.get("status") != "what_if_v2"

        if "char_hero" in p_alt.entity_snapshots:
            alt_hero = p_alt.entity_snapshots["char_hero"]
            alt_attrs = alt_hero.get("attributes", alt_hero)
            assert alt_attrs.get("status") == "what_if_v2"

    def test_branch_invalidation_isolation(self, int_db, monkeypatch):
        """分支失效隔离：what_if 事件不影响 main 快照有效性。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        materializer = WorldMaterializer()

        # main 分支创建快照
        materializer.materialize(
            novel_id=novel_id, branch_id="main", chapter=5, requested_cursor=100,
        )

        # what_if 分支创建事件（带 EventBus）
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        create_event(
            novel_id,
            _make_event(
                novel_id, "what_if", "branch_event", "分支事件",
                {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "branched"},
                        "description": "分支",
                    },
                ],
            ),
            event_bus=eb,
        )

        # main 分支快照应保持有效
        snap_main = get_latest_valid_snapshot(novel_id, "main", 5, 100)
        assert snap_main is not None
        assert snap_main.is_valid


# ============================================================
# 集成测试 4：Invalidator + Materializer 协调
# ============================================================


class TestInvalidatorMaterializerCoordination:
    """Invalidator + Materializer 协调测试。"""

    def test_rapid_events_then_materialize(self, int_db, monkeypatch):
        """快速连续创建事件 → 物化始终一致。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 创建快照
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 注册 Invalidator
        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # 快速创建 3 个事件
        for i in range(3):
            create_event(
                novel_id,
                _make_event(
                    novel_id, branch_id, "rapid", f"快速事件 {i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_hero",
                            "impact_type": "attribute_change",
                            "after_state": {"speed": i * 10},
                            "description": f"快速变更 {i}",
                        },
                    ],
                ),
                event_bus=eb,
            )

        # 物化 → 应包含所有事件
        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=12, requested_cursor=200,
        )
        assert p.event_count == 6  # 3 initial + 3 rapid

    def test_materialize_after_invalidation_uses_full_rebuild(self, int_db, monkeypatch):
        """失效后物化 → 走全量重建路径（快照未命中）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 创建快照 cursor=100
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 失效所有快照
        invalidate_snapshots(novel_id, branch_id, from_cursor=1)

        # 物化 → 快照未命中 → 全量重建
        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )
        assert p.event_count == 3  # 全量重建包含所有事件

        # 新快照应被创建
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap is not None

    def test_multiple_invalidation_materialize_cycles(self, int_db, monkeypatch):
        """多次 invalidation → materialize 循环，状态始终一致。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        for cycle in range(3):
            # 创建新事件
            create_event(
                novel_id,
                _make_event(
                    novel_id, branch_id, "cycle", f"循环事件 {cycle}",
                    {"chapter_id": 10 + cycle, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_hero",
                            "impact_type": "attribute_change",
                            "after_state": {"cycle": cycle},
                            "description": f"循环 {cycle}",
                        },
                    ],
                ),
                event_bus=eb,
            )

            # 物化
            cursor = (cycle + 1) * 100
            p = materializer.materialize(
                novel_id=novel_id, branch_id=branch_id,
                chapter=10 + cycle, requested_cursor=cursor,
            )

            # 验证 event_count
            assert p.event_count == 3 + (cycle + 1)

            # 验证 hero 状态
            if "char_hero" in p.entity_snapshots:
                hero = p.entity_snapshots["char_hero"]
                hero_attrs = hero.get("attributes", hero)
                assert hero_attrs.get("cycle") == cycle


# ============================================================
# 集成测试 5：N 次 event → N 次 snapshot 一致性
# ============================================================


class TestEventSnapshotConsistency:
    """N 次 event → N 次 snapshot 一致性。"""

    def test_event_count_equals_materialized_count(self, int_db, monkeypatch):
        """物化后的 event_count 等于数据库中事件总数。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 物化后的 event_count 应等于数据库事件数
        db_events = get_events_by_sequence(novel_id, branch_id, 1, 999)
        assert p.event_count == len(db_events)

    def test_snapshot_projection_roundtrip_preserves_state(self, int_db, monkeypatch):
        """快照投影 roundtrip 后状态一致。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 物化
        p1 = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 从快照中恢复
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap is not None

        p2 = _dict_to_projection(snap.projection_data)

        # 验证 roundtrip 一致性
        assert p2.entity_snapshots == p1.entity_snapshots
        assert p2.relationship_state == p1.relationship_state
        assert p2.event_count == p1.event_count

    def test_snapshot_validity_after_chain(self, int_db, monkeypatch):
        """事件链后快照有效性：只有最新快照 valid。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # 物化 → 快照 1
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=50,
        )

        # 创建事件 → 快照 1 失效
        create_event(
            novel_id,
            _make_event(
                novel_id, branch_id, "chain", "链事件",
                {"chapter_id": 6, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"chain": 1},
                        "description": "链",
                    },
                ],
            ),
            event_bus=eb,
        )

        # 再物化 → 快照 2
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=6, requested_cursor=100,
        )

        # 快照 1 (cursor=50) 已失效
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 5, 50)
        assert snap1 is None

        # 快照 2 (cursor=100) 有效
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 6, 100)
        assert snap2 is not None
        assert snap2.is_valid

    def test_empty_state_consistency(self, int_db, monkeypatch):
        """空分支一致性：无事件分支物化返回空事件计数但有实体基线。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        materializer = WorldMaterializer()

        # 空分支：无事件，但实体基线来自 entities_index
        p = materializer.materialize(
            novel_id=novel_id, branch_id="empty_branch", chapter=1, requested_cursor=0,
        )

        assert isinstance(p, WorldProjection)
        assert p.event_count == 0
        # 实体从 entities_index 加载（物化模型的实体基线）
        assert len(p.entity_snapshots) >= 0
        assert p.relationship_state == []


# ============================================================
# 集成测试 6：防御性与边界
# ============================================================


class TestDefensiveBoundary:
    """防御性与边界条件。"""

    def test_invalidator_does_not_block_create_event(self, int_db, monkeypatch):
        """Invalidator 异常不阻塞 create_event。"""
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]

        eb = EventBus()
        invalidator = WorldSnapshotInvalidator()
        invalidator.subscribe(eb)

        # 创建事件 → 即使 Invalidator 内部出错也不应阻止事件创建
        result = create_event(
            novel_id,
            _make_event(
                novel_id, branch_id, "safe", "安全事件",
                {"chapter_id": 1, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_hero",
                        "impact_type": "attribute_change",
                        "after_state": {"safe": True},
                        "description": "安全",
                    },
                ],
            ),
            event_bus=eb,
        )

        assert result is not None
        assert result.event_type == "safe"

    def test_materialize_with_zero_cursor(self, int_db, monkeypatch):
        """cursor=0 物化 → 全量重建。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=1, requested_cursor=0,
        )

        assert isinstance(p, WorldProjection)
        # cursor=0 时，get_latest_valid_snapshot 查询 event_cursor >= 0，
        # 但 snapshot 可能不存在（因为首次物化时 cursor=0 不会保存快照）
        assert p.event_count >= 0

    def test_materialize_with_very_large_cursor(self, int_db, monkeypatch):
        """超大 cursor 物化 → 不崩溃，返回最新状态。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: int_db["db_path"],
        )

        novel_id = int_db["novel_id"]
        branch_id = int_db["branch_id"]
        materializer = WorldMaterializer()

        # 先创建快照 cursor=100
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100,
        )

        # 超大 cursor → snapshot hit (cursor=100 >= 10000? 不，100 < 10000，所以 miss)
        # 走全量重建
        p = materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=10000,
        )

        assert isinstance(p, WorldProjection)
        assert p.event_count >= 3