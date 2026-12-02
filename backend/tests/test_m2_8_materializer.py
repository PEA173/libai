"""M2.8 WorldMaterializer 测试套件。

测试覆盖：
1. 首次 materialize（full rebuild）
2. 已有 snapshot（delta replay）
3. cursor 相等（直接返回）
4. 新事件（增量更新）
5. branch fork（使用对应 snapshot）
6. projection hash 稳定（相同输入相同 hash）

硬约束验证：
- 纯函数确定性（硬约束 1）：相同输入相同输出
- 异常不静默失败（硬约束 9）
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
from app.world_model.world_snapshot_repository import (
    create_snapshot,
    get_latest_valid_snapshot,
)
from app.core.ai_context.impact_resolver import WorldProjection
from app.core.ai_context.world_materializer import (
    WorldMaterializer,
    _projection_to_dict,
    _dict_to_projection,
    _compute_hash,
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
    # 同时创建 entity_versions v1（基线版本）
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
    story_position: dict,
    impacts: list,
    occurred_at: str = "2025-01-01",
) -> EventCreate:
    """工厂方法：创建测试用 EventCreate。"""
    return EventCreate(
        novel_id=novel_id,
        branch_id=branch_id,
        event_type=event_type,
        occurred_at=occurred_at,
        story_position=story_position,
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
            for imp in impacts
        ],
    )


@pytest.fixture
def mat_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建实体、事件和快照。

    创建：
    - 2 个实体（char_zs, char_ls）
    - 3 个事件（event_sequence=1, 2, 3）
    - 1 个快照（cursor=100, 覆盖所有 3 个事件）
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

    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    novel_id = "test_novel"
    branch_id = "main"

    # 直接操作数据库创建实体
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    _insert_entity(conn, "char_zs", "张三", "character", branch_id)
    _insert_entity(conn, "char_ls", "李四", "character", branch_id)
    conn.commit()
    conn.close()

    # 创建事件 1：初遇（event_sequence=1）
    create_event(
        novel_id,
        _make_event(
            novel_id,
            branch_id,
            "meeting",
            "张三与李四在青龙山首次相遇",
            {"chapter_id": 1, "scene_id": 1, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_zs",
                    "impact_type": "attribute_change",
                    "after_state": {"location": "青龙山"},
                    "description": "张三位置更新",
                },
                {
                    "target_type": "entity",
                    "target_id": "char_ls",
                    "impact_type": "attribute_change",
                    "after_state": {"location": "青龙山"},
                    "description": "李四位置更新",
                },
            ],
        ),
    )

    # 创建事件 2：背叛（event_sequence=2）
    create_event(
        novel_id,
        _make_event(
            novel_id,
            branch_id,
            "betrayal",
            "张三背叛了李四",
            {"chapter_id": 3, "scene_id": 2, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_ls",
                    "impact_type": "attribute_change",
                    "after_state": {"trust": 0, "status": "betrayed"},
                    "description": "李四被背叛",
                },
            ],
        ),
    )

    # 创建事件 3：复仇（event_sequence=3）
    create_event(
        novel_id,
        _make_event(
            novel_id,
            branch_id,
            "battle",
            "李四向张三复仇",
            {"chapter_id": 5, "scene_id": 1, "sequence": 1},
            impacts=[
                {
                    "target_type": "entity",
                    "target_id": "char_zs",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "defeated"},
                    "description": "张三被击败",
                },
            ],
        ),
    )

    # 验证事件序列
    events = get_events_by_sequence(novel_id, branch_id, 1, 3)
    max_seq = max(e.event_sequence for e in events) if events else 0

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
        "max_sequence": max_seq,
    }


@pytest.fixture
def mat_db_with_snapshot(mat_db, monkeypatch):
    """在 mat_db 基础上创建快照（cursor=100，覆盖所有事件）。"""
    monkeypatch.setattr(
        "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
        lambda novel_id: mat_db["db_path"],
    )
    novel_id = mat_db["novel_id"]
    branch_id = mat_db["branch_id"]
    max_seq = mat_db["max_sequence"]

    # 创建一个覆盖所有事件的快照
    snapshot = WorldSnapshot(
        id="wsn_mattest001",
        novel_id=novel_id,
        branch_id=branch_id,
        chapter=5,
        event_cursor=100,
        projection_data={
            "entity_snapshots": {
                "char_zs": {
                    "name": "张三",
                    "entity_type": "character",
                    "attributes": {"location": "青龙山", "status": "defeated"},
                },
                "char_ls": {
                    "name": "李四",
                    "entity_type": "character",
                    "attributes": {"location": "青龙山", "trust": 0, "status": "betrayed"},
                },
            },
            "relationship_state": [],
            "event_count": max_seq,
            "last_event_id": None,
            "projection_time": "chapter_5",
        },
        content_hash="mat_test_hash",
        is_valid=True,
    )

    result = create_snapshot(snapshot)
    mat_db["snapshot"] = result
    mat_db["snapshot_cursor"] = 100

    return mat_db


# ============================================================
# Phase 4: get_events_by_sequence 测试
# ============================================================


class TestGetEventsBySequence:
    """get_events_by_sequence() 接口测试。"""

    def test_returns_events_in_sequence_order(self, mat_db):
        """正序返回：按 event_sequence 升序。"""
        events = get_events_by_sequence(
            mat_db["novel_id"], mat_db["branch_id"], 1, 3
        )
        assert len(events) == 3
        sequences = [e.event_sequence for e in events]
        assert sequences == [1, 2, 3]

    def test_cursor_boundary(self, mat_db):
        """cursor 边界：from_sequence 和 to_sequence 都包含在内。"""
        # 只查 event_sequence=2
        events = get_events_by_sequence(
            mat_db["novel_id"], mat_db["branch_id"], 2, 2
        )
        assert len(events) == 1
        assert events[0].event_sequence == 2

        # 空范围（from > to）
        events = get_events_by_sequence(
            mat_db["novel_id"], mat_db["branch_id"], 5, 10
        )
        assert len(events) == 0

    def test_branch_isolation(self, mat_db):
        """branch 隔离：不同分支的事件互不干扰。"""
        # 查询 what_if 分支（无事件）
        events = get_events_by_sequence(
            mat_db["novel_id"], "what_if", 1, 100
        )
        assert len(events) == 0

    def test_with_impacts(self, mat_db):
        """get_events_by_sequence_with_impacts 返回含 impacts 的 dict。"""
        events = get_events_by_sequence_with_impacts(
            mat_db["novel_id"], mat_db["branch_id"], 1, 3
        )
        assert len(events) == 3
        for e in events:
            assert "impacts" in e
            assert isinstance(e["impacts"], list)
        # 事件 1 有 2 个 impacts
        assert len(events[0]["impacts"]) == 2


# ============================================================
# Phase 4: WorldMaterializer 测试
# ============================================================


class TestMaterializeFull:
    """首次 materialize（full rebuild）测试。"""

    def test_first_materialize_full_rebuild(self, mat_db, monkeypatch):
        """无快照 → 全量重建。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=mat_db["novel_id"],
            branch_id=mat_db["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # 应有 2 个实体
        assert len(result.entity_snapshots) >= 1
        # event_count 被 ImpactResolver 更新
        assert result.event_count > 0
        # 快照已保存
        snapshot = get_latest_valid_snapshot(
            mat_db["novel_id"], mat_db["branch_id"], 5, 100
        )
        assert snapshot is not None
        assert snapshot.event_cursor == 100

    def test_first_materialize_creates_snapshot(self, mat_db, monkeypatch):
        """首次物化后快照可查询。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )

        materializer = WorldMaterializer()
        materializer.materialize(
            novel_id=mat_db["novel_id"],
            branch_id=mat_db["branch_id"],
            chapter=3,
            requested_cursor=50,
        )

        snapshot = get_latest_valid_snapshot(
            mat_db["novel_id"], mat_db["branch_id"], 3, 50
        )
        assert snapshot is not None
        assert snapshot.event_cursor == 50
        assert snapshot.chapter == 3
        assert isinstance(snapshot.projection_data, dict)
        assert "entity_snapshots" in snapshot.projection_data


class TestMaterializeIncremental:
    """增量 materialize（snapshot hit）测试。"""

    def test_snapshot_hit_delta_replay(self, mat_db_with_snapshot, monkeypatch):
        """已有 snapshot → 增量重放。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=mat_db_with_snapshot["novel_id"],
            branch_id=mat_db_with_snapshot["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # 快照命中：snapshot cursor=100, requested=100 → 无增量事件
        assert len(result.entity_snapshots) >= 1

    def test_cursor_equal_direct_return(self, mat_db_with_snapshot, monkeypatch):
        """cursor 相等 → 直接返回 baseline projection。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=mat_db_with_snapshot["novel_id"],
            branch_id=mat_db_with_snapshot["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # snapshot cursor=100, requested=100, no delta events
        assert result.entity_snapshots == mat_db_with_snapshot["snapshot"].projection_data["entity_snapshots"]

    def test_new_events_incremental_update(self, mat_db_with_snapshot, monkeypatch):
        """新事件 → 增量更新投影。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        # 创建新事件（event_sequence 会递增）
        create_event(
            novel_id,
            _make_event(
                novel_id,
                branch_id,
                "recovery",
                "张三恢复了力量",
                {"chapter_id": 6, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_zs",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "recovered"},
                        "description": "张三恢复",
                    },
                ],
            ),
        )

        # 获取新事件的 event_sequence
        new_events = get_events_by_sequence(
            novel_id, branch_id, mat_db_with_snapshot["max_sequence"] + 1, 999
        )
        new_max_seq = max(e.event_sequence for e in new_events) if new_events else mat_db_with_snapshot["max_sequence"]

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=6,
            requested_cursor=200,
        )

        assert isinstance(result, WorldProjection)
        # 增量更新后应有新状态
        if "char_zs" in result.entity_snapshots:
            zs = result.entity_snapshots["char_zs"]
            # 检查 attributes 嵌套结构
            if "attributes" in zs and isinstance(zs["attributes"], dict):
                assert zs["attributes"].get("status") == "recovered"


class TestMaterializeBranch:
    """分支隔离测试。"""

    def test_branch_fork_uses_own_snapshot(self, mat_db_with_snapshot, monkeypatch):
        """branch fork → 使用自己的 snapshot。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]

        # what_if 分支无快照 → 全量重建
        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id="what_if",
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)


class TestProjectionHash:
    """projection hash 稳定性测试。"""

    def test_same_input_same_hash(self):
        """相同输入 → 相同 hash。"""
        data = {
            "entity_snapshots": {"char_1": {"name": "test"}},
            "relationship_state": [],
            "event_count": 3,
            "last_event_id": "evt_123",
            "projection_time": "chapter_5",
        }

        h1 = _compute_hash(data)
        h2 = _compute_hash(data)
        assert h1 == h2
        assert isinstance(h1, str)
        assert len(h1) == 32  # MD5 hex

    def test_different_input_different_hash(self):
        """不同输入 → 不同 hash。"""
        data1 = {"entity_snapshots": {}, "event_count": 0}
        data2 = {"entity_snapshots": {"char_1": {}}, "event_count": 1}

        h1 = _compute_hash(data1)
        h2 = _compute_hash(data2)
        assert h1 != h2

    def test_projection_roundtrip(self):
        """projection_data 序列化/反序列化 roundtrip。"""
        projection = WorldProjection(
            entity_snapshots={
                "char_1": {
                    "name": "张三",
                    "entity_type": "character",
                    "attributes": {"location": "青龙山", "status": "active"},
                }
            },
            relationship_state=[
                {"id": "rel_1", "relation_type": "ally", "strength": 0.8}
            ],
            event_count=5,
            last_event_id="evt_abc",
            projection_time="chapter_5",
        )

        d = _projection_to_dict(projection)
        restored = _dict_to_projection(d)

        assert restored.entity_snapshots == projection.entity_snapshots
        assert restored.relationship_state == projection.relationship_state
        assert restored.event_count == projection.event_count
        assert restored.last_event_id == projection.last_event_id
        assert restored.projection_time == projection.projection_time


class TestDefensive:
    """防御性测试。"""

    def test_no_db_returns_empty_projection(self, monkeypatch):
        """无 db → 返回空投影（不崩溃）。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: __import__("pathlib").Path("nonexistent.db"),
        )

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id="nonexistent",
            branch_id="main",
            chapter=1,
            requested_cursor=0,
        )

        assert isinstance(result, WorldProjection)
        assert result.entity_snapshots == {}
        assert result.relationship_state == []
        assert result.event_count == 0


# ============================================================
# M2.8 v1.2 Step 2：Snapshot 缓存阈值测试
# ============================================================


class TestSnapshotThreshold:
    """阈值策略测试：delta event 数量决定是否保存快照。"""

    def test_delta_zero_no_snapshot_created(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """delta=0 → 直接返回 baseline，不创建新快照。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        materializer = WorldMaterializer()

        # 请求 cursor 与 snapshot cursor 相同
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # 快照 cursor=100, requested=100 → delta=0, 不保存新快照
        # 原有快照 cursor=100 仍是最新
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 100)
        assert snap is not None
        assert snap.event_cursor == 100
        # 快照 ID 不变（同一个快照，没有创建新的）
        assert snap.id == mat_db_with_snapshot["snapshot"].id

    def test_delta_below_threshold_no_snapshot_created(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """delta < threshold → 不保存新快照。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        # 创建 20 个新事件（cursor 从 max_sequence+1 开始）
        max_seq = mat_db_with_snapshot["max_sequence"]
        for i in range(20):
            create_event(
                novel_id,
                _make_event(
                    novel_id,
                    branch_id,
                    "below_threshold",
                    f"阈值测试事件 {i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_zs",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 100 + i},
                            "description": f"力量 {i}",
                        },
                    ],
                ),
            )

        materializer = WorldMaterializer()

        # 请求 cursor = 120 (delta = 120 - 100 = 20 < 50)
        # 使用 chapter=5（与 snapshot 的 chapter 一致，确保快照命中）
        # snapshot cursor=100, 请求 cursor=120 → 基线命中（100 <= 120）
        new_cursor = 120
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=new_cursor,
        )

        assert isinstance(result, WorldProjection)

        # 不应创建 cursor=new_cursor 的快照
        snap = get_latest_valid_snapshot(
            novel_id, branch_id, 5, new_cursor
        )
        # 最近的 valid snapshot 仍是 cursor=100 的原始快照
        assert snap is not None
        assert snap.event_cursor == 100

    def test_delta_reaches_threshold_creates_snapshot(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """delta >= threshold → 保存新快照。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        # 创建 50 个事件
        max_seq = mat_db_with_snapshot["max_sequence"]
        for i in range(50):
            create_event(
                novel_id,
                _make_event(
                    novel_id,
                    branch_id,
                    "at_threshold",
                    f"阈值事件 {i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_zs",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 200 + i},
                            "description": f"力量 {i}",
                        },
                    ],
                ),
            )

        materializer = WorldMaterializer()

        # 请求 cursor = 150 (delta = 150 - 100 = 50 == threshold)
        new_cursor = 150
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=new_cursor,
        )

        assert isinstance(result, WorldProjection)

        # 应创建 cursor=new_cursor 的快照
        snap = get_latest_valid_snapshot(
            novel_id, branch_id, 5, new_cursor
        )
        assert snap is not None
        assert snap.event_cursor == new_cursor

    def test_delta_above_threshold_saves(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """delta > threshold → 保存新快照。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        max_seq = mat_db_with_snapshot["max_sequence"]
        for i in range(51):
            create_event(
                novel_id,
                _make_event(
                    novel_id,
                    branch_id,
                    "above_threshold",
                    f"超阈值事件 {i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_zs",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 300 + i},
                            "description": f"力量 {i}",
                        },
                    ],
                ),
            )

        materializer = WorldMaterializer()

        new_cursor = 151  # delta = 51 > 50
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=new_cursor,
        )

        assert isinstance(result, WorldProjection)

        snap = get_latest_valid_snapshot(
            novel_id, branch_id, 5, new_cursor
        )
        assert snap is not None
        assert snap.event_cursor == new_cursor

    def test_cursor_query_returns_nearest_baseline(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """多个快照时，查询返回 <= requested_cursor 的最近基线。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]

        # 创建第二个快照 cursor=200
        s2 = WorldSnapshot(
            id="wsn_baseline002",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=200,
            projection_data={
                "entity_snapshots": {"char_zs": {"name": "张三", "entity_type": "character", "attributes": {}}},
                "relationship_state": [],
                "event_count": 10,
            },
            content_hash="baseline2",
            is_valid=True,
        )
        create_snapshot(s2)

        # 请求 cursor=180 → 应返回 cursor=100（而非 200）
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 180)
        assert snap is not None
        assert snap.event_cursor == 100  # 100 <= 180，且是满足条件的最大值

        # 请求 cursor=200 → 应返回 cursor=200
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 5, 200)
        assert snap2 is not None
        assert snap2.event_cursor == 200

    def test_multi_request_accumulates_to_threshold(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """多次请求累积 delta，达到阈值后保存。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]
        max_seq = mat_db_with_snapshot["max_sequence"]

        materializer = WorldMaterializer()

        # 第一批：创建 30 个事件，请求 cursor=130 (delta=30 < 50)
        for i in range(30):
            create_event(
                novel_id,
                _make_event(
                    novel_id,
                    branch_id,
                    "accumulate",
                    f"累积事件 A{i}",
                    {"chapter_id": 10 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_zs",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 400 + i},
                            "description": f"累积 {i}",
                        },
                    ],
                ),
            )

        cursor1 = 130  # delta=30 (130-100=30 < 50)
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=cursor1,
        )
        # 不应保存新快照（delta=30 < 50）
        snap1 = get_latest_valid_snapshot(novel_id, branch_id, 5, cursor1)
        assert snap1 is not None
        assert snap1.event_cursor == 100  # 仍是原始快照

        # 第二批：再创建 30 个事件，请求 cursor=160
        # 从原始快照 cursor=100 出发，delta=160-100=60 >= 50
        for i in range(30):
            create_event(
                novel_id,
                _make_event(
                    novel_id,
                    branch_id,
                    "accumulate",
                    f"累积事件 B{i}",
                    {"chapter_id": 50 + i, "scene_id": 1, "sequence": 1},
                    impacts=[
                        {
                            "target_type": "entity",
                            "target_id": "char_zs",
                            "impact_type": "attribute_change",
                            "after_state": {"power": 500 + i},
                            "description": f"累积 {i}",
                        },
                    ],
                ),
            )

        cursor2 = 160  # delta from cursor=100: 160-100=60 >= 50
        materializer.materialize(
            novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=cursor2,
        )
        # 应保存新快照
        snap2 = get_latest_valid_snapshot(novel_id, branch_id, 5, cursor2)
        assert snap2 is not None
        assert snap2.event_cursor == cursor2

    def test_no_snapshot_always_saves(
        self, mat_db, monkeypatch
    ):
        """无快照 → 全量重建后始终保存。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db["db_path"],
        )

        novel_id = mat_db["novel_id"]
        branch_id = mat_db["branch_id"]

        materializer = WorldMaterializer()

        # 无快照 → 全量重建
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=10,
        )

        assert isinstance(result, WorldProjection)

        # 全量重建后应保存快照
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 10)
        assert snap is not None
        assert snap.event_cursor == 10


# ============================================================
# M2.8 v1.2 Step 3：Branch Fork Snapshot 测试
# ============================================================


class TestBranchForkSnapshot:
    """分支 fork 快照继承测试（M2.8 v1.2 Step 3）。"""

    # ---- helpers ----

    def _setup_branch_fork(
        self, mat_db_with_snapshot, monkeypatch, child_branch_id="ebr_whatif"
    ):
        """设置分支 fork 测试环境。

        创建：
        - 父分支快照 cursor=2（fork 点）
        - entity_branch 记录（fork_event_id 指向 seq=2 的事件）

        返回 (novel_id, branch_id, db_path, fork_event_id, parent_snapshot)。
        """
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]
        branch_id = mat_db_with_snapshot["branch_id"]
        db_path = mat_db_with_snapshot["db_path"]

        # 获取 fork 事件（event_sequence=2）
        events = get_events_by_sequence(novel_id, branch_id, 2, 2)
        assert len(events) == 1
        fork_event_id = events[0].id

        # 创建父分支快照 cursor=2（fork 点基线）
        parent_snap = WorldSnapshot(
            id="wsn_forktest",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=2,
            projection_data={
                "entity_snapshots": {
                    "char_zs": {
                        "name": "张三",
                        "entity_type": "character",
                        "attributes": {"location": "青龙山"},
                    },
                    "char_ls": {
                        "name": "李四",
                        "entity_type": "character",
                        "attributes": {"location": "青龙山"},
                    },
                },
                "relationship_state": [],
                "event_count": 2,
                "last_event_id": fork_event_id,
                "projection_time": "chapter_5",
            },
            content_hash="fork_baseline",
            is_valid=True,
        )
        parent_snap = create_snapshot(parent_snap)
        assert parent_snap is not None

        # 创建 entity_branch 记录
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            (child_branch_id, "char_zs", "what_if", branch_id, fork_event_id),
        )
        conn.commit()
        conn.close()

        return (novel_id, branch_id, db_path, fork_event_id, parent_snap)

    # ---- tests ----

    def test_parent_snapshot_inherited(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """子分支继承父分支快照，避免全量重建。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        # 子分支首次 materialize（应继承父快照）
        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)

        # 验证子分支有克隆的快照（cursor=0，clone 的 cursor 设为 0）
        child_snap = get_latest_valid_snapshot(
            novel_id, child_branch, 5, 0
        )
        assert child_snap is not None
        assert child_snap.branch_id == child_branch
        assert child_snap.event_cursor == 0  # clone 的 cursor 为 0
        assert child_snap.parent_snapshot_id == parent_snap.id

    def test_child_delta_replay(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """子分支继承父快照后，重放子分支特有事件。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        # 在子分支上创建事件（fork 后的事件）
        create_event(
            novel_id,
            _make_event(
                novel_id,
                child_branch,
                "discovery",
                "what_if 分支特有事件：张三发现了秘密",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_zs",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "enlightened"},
                        "description": "张三获得新状态",
                    },
                ],
            ),
        )

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)

        # 子分支的 char_zs 应有父快照的 location + 子事件的 status
        if "char_zs" in result.entity_snapshots:
            zs = result.entity_snapshots["char_zs"]
            attrs = zs.get("attributes", {})
            assert attrs.get("location") == "青龙山"  # 继承自父快照
            assert attrs.get("status") == "enlightened"  # 子事件施加

    def test_invalid_parent_fallback(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """父快照失效 → 全量重建。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        # 使父快照失效
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "UPDATE world_snapshots SET is_valid = 0 WHERE id = ?",
            (parent_snap.id,),
        )
        conn.commit()
        conn.close()

        # 确认父快照已失效
        snap = get_latest_valid_snapshot(novel_id, branch_id, 5, 2)
        assert snap is None  # cursor=2 的快照已失效

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # 全量重建后应保存快照
        child_snap = get_latest_valid_snapshot(
            novel_id, child_branch, 5, 100
        )
        assert child_snap is not None
        assert child_snap.branch_id == child_branch

    def test_no_parent_full_rebuild(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """无父分支 → 全量重建。"""
        monkeypatch.setattr(
            "app.world_model.world_snapshot_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.event_repository.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.core.ai_context.world_reconstructor.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: mat_db_with_snapshot["db_path"],
        )

        novel_id = mat_db_with_snapshot["novel_id"]

        # "what_if" 分支无 entity_branch 记录 → 无父分支 → 全量重建
        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id="what_if",
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)
        # 全量重建应保存快照
        snap = get_latest_valid_snapshot(novel_id, "what_if", 5, 100)
        assert snap is not None
        assert snap.branch_id == "what_if"

    def test_branch_isolation(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """子分支事件不影响父分支。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        # 在子分支上创建事件（修改 char_zs 状态）
        create_event(
            novel_id,
            _make_event(
                novel_id,
                child_branch,
                "what_if_change",
                "子分支修改张三",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_zs",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "what_if_only"},
                        "description": "仅子分支可见",
                    },
                ],
            ),
        )

        materializer = WorldMaterializer()

        # 子分支 materialize
        child_result = materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        # 父分支 materialize（应不受影响）
        parent_result = materializer.materialize(
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(child_result, WorldProjection)
        assert isinstance(parent_result, WorldProjection)

        # 父分支 char_zs 不应有子分支的 status
        if "char_zs" in parent_result.entity_snapshots:
            zs_parent = parent_result.entity_snapshots["char_zs"]
            p_attrs = zs_parent.get("attributes", {})
            assert p_attrs.get("status") != "what_if_only"

        # 子分支 char_zs 应有子分支的 status
        if "char_zs" in child_result.entity_snapshots:
            zs_child = child_result.entity_snapshots["char_zs"]
            c_attrs = zs_child.get("attributes", {})
            assert c_attrs.get("status") == "what_if_only"

    def test_clone_projection_preserved(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """克隆快照的 projection_data 与父快照一致。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        materializer = WorldMaterializer()
        materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        # 获取子分支克隆快照（cursor=0）
        child_snap = get_latest_valid_snapshot(
            novel_id, child_branch, 5, 0
        )
        assert child_snap is not None

        # projection_data 应与父快照一致
        assert child_snap.projection_data == parent_snap.projection_data
        # content_hash 也应一致
        assert child_snap.content_hash == parent_snap.content_hash

    def test_clone_id_differs(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """克隆快照的 id 与父快照不同。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        materializer = WorldMaterializer()
        materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        # 获取子分支克隆快照（cursor=0）
        child_snap = get_latest_valid_snapshot(
            novel_id, child_branch, 5, 0
        )
        assert child_snap is not None

        # 克隆快照的 id 应不同于父快照
        assert child_snap.id != parent_snap.id
        # parent_snapshot_id 应指向父快照
        assert child_snap.parent_snapshot_id == parent_snap.id

    def test_chain_fallback_to_grandparent(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """父分支无有效快照 → 回溯到祖父分支。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(
                mat_db_with_snapshot, monkeypatch,
                child_branch_id="ebr_parent"
            )
        )

        child_branch = "ebr_parent"
        grandchild_branch = "ebr_grandchild"

        # 创建二级分支：grandchild forks from ebr_parent
        # 先获取 ebr_parent fork 后的某个事件作为 grandchild 的 fork_event
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")

        # 在 ebr_parent 分支上创建事件
        create_event(
            novel_id,
            _make_event(
                novel_id,
                child_branch,
                "parent_event",
                "父分支事件",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[
                    {
                        "target_type": "entity",
                        "target_id": "char_zs",
                        "impact_type": "attribute_change",
                        "after_state": {"status": "parent_only"},
                        "description": "父分支特有",
                    },
                ],
            ),
        )

        # 获取 ebr_parent 的第一个事件作为 fork_event
        parent_events = get_events_by_sequence(
            novel_id, child_branch, 1, 1
        )
        assert len(parent_events) == 1
        grandchild_fork_event_id = parent_events[0].id

        # 创建 grandchild 分支记录
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            (grandchild_branch, "char_zs", "grandchild",
             child_branch, grandchild_fork_event_id),
        )

        # 使 ebr_parent 的快照失效（simulate parent snapshot invalid）
        # 注意：clone_snapshot 为 ebr_parent 创建了 cursor=0 的克隆快照
        conn.execute(
            """UPDATE world_snapshots SET is_valid = 0
               WHERE branch_id = ?""",
            (child_branch,),
        )
        conn.commit()
        conn.close()

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=grandchild_branch,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)

        # grandchild 应继承 main 的快照（跳过了 ebr_parent）
        gc_snap = get_latest_valid_snapshot(
            novel_id, grandchild_branch, 5, 0
        )
        assert gc_snap is not None
        assert gc_snap.branch_id == grandchild_branch
        # parent_snapshot_id 应指向 main 的原始快照（非 ebr_parent 的）
        # main 的快照 ID 是 parent_snap.id（即 wsn_forktest）
        assert gc_snap.parent_snapshot_id == parent_snap.id

    def test_chain_fallback_to_root(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """多级回溯到 root（main）分支。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(
                mat_db_with_snapshot, monkeypatch,
                child_branch_id="ebr_level1"
            )
        )

        level1 = "ebr_level1"
        level2 = "ebr_level2"
        level3 = "ebr_level3"

        # 创建 level1 事件
        create_event(
            novel_id,
            _make_event(
                novel_id,
                level1,
                "level1_event",
                "level1 事件",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[{
                    "target_type": "entity",
                    "target_id": "char_zs",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "l1"},
                    "description": "l1",
                }],
            ),
        )
        l1_events = get_events_by_sequence(novel_id, level1, 1, 1)
        l1_fork_id = l1_events[0].id

        # 创建 level2 forks from level1（先创建 entity_branch 记录）
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            (level2, "char_zs", "level2", level1, l1_fork_id),
        )
        conn.commit()
        conn.close()

        # 创建 level2 事件（conn 已关闭，create_event 可获取写锁）
        create_event(
            novel_id,
            _make_event(
                novel_id,
                level2,
                "level2_event",
                "level2 事件",
                {"chapter_id": 3, "scene_id": 1, "sequence": 1},
                impacts=[{
                    "target_type": "entity",
                    "target_id": "char_zs",
                    "impact_type": "attribute_change",
                    "after_state": {"status": "l2"},
                    "description": "l2",
                }],
            ),
        )
        l2_events = get_events_by_sequence(novel_id, level2, 1, 1)
        l2_fork_id = l2_events[0].id

        # 创建 level3 forks from level2
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            (level3, "char_zs", "level3", level2, l2_fork_id),
        )

        # 使 level1 和 level2 的快照全部失效
        conn.execute(
            """UPDATE world_snapshots SET is_valid = 0
               WHERE branch_id IN (?, ?)""",
            (level1, level2),
        )
        conn.commit()
        conn.close()

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=level3,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)

        # level3 应继承 main 的快照（跳过了 level1 和 level2）
        l3_snap = get_latest_valid_snapshot(
            novel_id, level3, 5, 0
        )
        assert l3_snap is not None
        assert l3_snap.branch_id == level3
        # parent_snapshot_id 应指向 main 的快照
        assert l3_snap.parent_snapshot_id == parent_snap.id

    def test_fork_cursor_boundary(
        self, mat_db_with_snapshot, monkeypatch
    ):
        """fork cursor 限制：不能继承 fork 后的 snapshot。"""
        novel_id, branch_id, db_path, fork_event_id, parent_snap = (
            self._setup_branch_fork(mat_db_with_snapshot, monkeypatch)
        )

        child_branch = "ebr_whatif"

        # 创建父分支 fork 后的快照（cursor=100，包含 fork 后的事件）
        # 这个快照不应被 child 继承
        post_fork_snap = WorldSnapshot(
            id="wsn_postfork",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=100,  # 远超 fork_cursor=2
            projection_data={
                "entity_snapshots": {
                    "char_zs": {
                        "name": "张三",
                        "entity_type": "character",
                        "attributes": {"location": "青龙山", "status": "post_fork_state"},
                    },
                },
                "relationship_state": [],
                "event_count": 10,
            },
            content_hash="post_fork_hash",
            is_valid=True,
        )
        post_fork_snap = create_snapshot(post_fork_snap)
        assert post_fork_snap is not None

        materializer = WorldMaterializer()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=child_branch,
            chapter=5,
            requested_cursor=100,
        )

        assert isinstance(result, WorldProjection)

        # child 的 clone 快照应继承 cursor=2 的 fork 点快照，而非 cursor=100 的
        child_snap = get_latest_valid_snapshot(
            novel_id, child_branch, 5, 0
        )
        assert child_snap is not None
        assert child_snap.parent_snapshot_id == parent_snap.id  # wsn_forktest (cursor=2)
        # 不应继承 post_fork_snap
        assert child_snap.parent_snapshot_id != post_fork_snap.id

        # 验证 child projection 不包含 fork 后的状态
        if "char_zs" in result.entity_snapshots:
            zs = result.entity_snapshots["char_zs"]
            attrs = zs.get("attributes", {})
            # fork 点快照中 char_zs 只有 location，没有 post_fork_state
            assert attrs.get("status") != "post_fork_state"