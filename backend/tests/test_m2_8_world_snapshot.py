"""M2.8 WorldSnapshotRepository 测试套件。

测试覆盖：
1. Snapshot CRUD（创建/查询/projection_data roundtrip）
2. cursor 命中规则（event_cursor >= requested_cursor）
3. invalidate 失效（from_cursor 边界语义）
4. branch fork 继承（get_parent_snapshot）
5. 防御性（无 db 时返回 None/0）

硬约束验证：
- Pydantic 强校验（硬约束 3）：WorldSnapshot 字段校验
- 无 db 时返回空值（硬约束 6）
- 异常不静默失败（硬约束 9）
"""
import json
import pytest

from app.world_model.init_db import init_world_model_db
from app.world_model.world_snapshot_repository import (
    create_snapshot,
    get_latest_valid_snapshot,
    invalidate_snapshots,
    get_parent_snapshot,
)
from app.world_model.models import WorldSnapshot


# ============================================================
# Test Fixtures
# ============================================================


def _make_snapshot(
    novel_id: str = "test_novel",
    branch_id: str = "main",
    chapter: int = 1,
    event_cursor: int = 100,
    **kwargs,
) -> WorldSnapshot:
    """工厂方法：创建测试用 WorldSnapshot。"""
    defaults = {
        "id": "wsn_test000000",
        "novel_id": novel_id,
        "branch_id": branch_id,
        "chapter": chapter,
        "event_cursor": event_cursor,
        "projection_data": {
            "characters": {"char_1": {"name": "张三", "type": "character"}},
            "relations": {},
        },
        "content_hash": "abc123",
        "is_valid": True,
    }
    defaults.update(kwargs)
    return WorldSnapshot(**defaults)


@pytest.fixture
def ws_db(tmp_path, monkeypatch):
    """初始化 world_model.db 并创建测试快照。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")
    return {"db_path": db_path, "novel_id": "test_novel"}


@pytest.fixture
def ws_db_with_snapshots(ws_db, monkeypatch):
    """初始化 db 并创建 3 个快照（cursor=100, 200, 300）。"""
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: ws_db["db_path"],
    )
    novel_id = ws_db["novel_id"]

    s1 = create_snapshot(
        _make_snapshot(novel_id=novel_id, event_cursor=100, content_hash="h1", id="wsn_test001")
    )
    s2 = create_snapshot(
        _make_snapshot(novel_id=novel_id, event_cursor=200, content_hash="h2", id="wsn_test002")
    )
    s3 = create_snapshot(
        _make_snapshot(novel_id=novel_id, event_cursor=300, content_hash="h3", id="wsn_test003")
    )

    return {
        "db_path": ws_db["db_path"],
        "novel_id": novel_id,
        "snapshots": [s1, s2, s3],
    }


# ============================================================
# Phase 1: Snapshot CRUD
# ============================================================


class TestSnapshotCRUD:
    """Snapshot 创建 / 查询 / projection_data roundtrip。"""

    def test_create_snapshot_returns_world_snapshot(self, ws_db, monkeypatch):
        """创建快照应返回 WorldSnapshot 含生成 id。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db["db_path"],
        )
        snap = _make_snapshot(novel_id=ws_db["novel_id"], id="wsn_crud001")
        result = create_snapshot(snap)

        assert result is not None
        assert result.id.startswith("wsn_")
        assert result.novel_id == "test_novel"
        assert result.branch_id == "main"
        assert result.event_cursor == 100
        assert result.projection_data == snap.projection_data
        assert result.content_hash == "abc123"
        assert result.is_valid is True
        assert result.created_at is not None

    def test_create_snapshot_preserves_projection_data(self, ws_db, monkeypatch):
        """projection_data roundtrip：复杂嵌套结构写入后读回一致。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db["db_path"],
        )
        complex_projection = {
            "characters": {
                "char_1": {"name": "张三", "attrs": {"hp": 100, "mp": 50}},
                "char_2": {"name": "李四", "attrs": {"hp": 80}},
            },
            "relations": {
                "rel_1": {"source": "char_1", "target": "char_2", "type": "enemy"}
            },
            "meta": {"total_events": 5, "branch": "main"},
        }
        snap = _make_snapshot(
            novel_id=ws_db["novel_id"],
            projection_data=complex_projection,
            content_hash="complex_hash",
            id="wsn_crud002",
        )
        result = create_snapshot(snap)

        assert result is not None
        assert result.projection_data == complex_projection
        # 验证读回
        loaded = get_latest_valid_snapshot(
            ws_db["novel_id"], "main", chapter=1, requested_cursor=100
        )
        assert loaded is not None
        assert loaded.projection_data == complex_projection

    def test_no_db_returns_none(self):
        """无 db 时 create_snapshot 返回 None。"""
        snap = _make_snapshot(novel_id="nonexistent", id="wsn_nodb001")
        result = create_snapshot(snap)
        assert result is None

    def test_no_db_returns_none_for_query(self):
        """无 db 时 get_latest_valid_snapshot 返回 None。"""
        result = get_latest_valid_snapshot("nonexistent", "main", 1, 100)
        assert result is None


# ============================================================
# Phase 2: Cursor 命中规则
# ============================================================


class TestCursorHit:
    """cursor 命中（基线语义）：event_cursor <= requested_cursor。

    M2.8 v1.2 Step 2「基线语义修正」：快照是增量重放的**起点**而不是终点，
    因此只能取不晚于请求 cursor 的基线，返回其中 event_cursor 最大的一个。
    详见 world_snapshot_repository.get_latest_valid_snapshot 的 docstring。
    """

    def test_miss_when_no_baseline_at_or_before_request(self, ws_db_with_snapshots, monkeypatch):
        """最小基线 cursor=100，请求 90 → 无可用基线 → miss。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        result = get_latest_valid_snapshot(
            ws_db_with_snapshots["novel_id"], "main", chapter=1, requested_cursor=90
        )
        assert result is None

    def test_hit_at_exact_boundary(self, ws_db_with_snapshots, monkeypatch):
        """请求 cursor=100 → 边界含等号，命中基线 100。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        result = get_latest_valid_snapshot(
            ws_db_with_snapshots["novel_id"], "main", chapter=1, requested_cursor=100
        )
        assert result is not None
        # ORDER BY event_cursor DESC LIMIT 1，且必须 <= 100
        assert result.event_cursor == 100

    def test_hit_when_request_beyond_latest(self, ws_db_with_snapshots, monkeypatch):
        """请求 cursor=350（超过最大 300）→ 命中最新基线 300。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        result = get_latest_valid_snapshot(
            ws_db_with_snapshots["novel_id"], "main", chapter=1, requested_cursor=350
        )
        assert result is not None
        assert result.event_cursor == 300

    def test_returns_latest_baseline_at_or_before_request(self, ws_db_with_snapshots, monkeypatch):
        """多个基线命中时返回不超过请求值的最大 cursor：请求 250 → 200。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        result = get_latest_valid_snapshot(
            ws_db_with_snapshots["novel_id"], "main", chapter=1, requested_cursor=250
        )
        assert result is not None
        assert result.event_cursor == 200


# ============================================================
# Phase 3: Invalidate 失效
# ============================================================


class TestInvalidate:
    """invalidate 失效：from_cursor 边界语义。"""

    def test_invalidate_from_cursor(self, ws_db_with_snapshots, monkeypatch):
        """invalidate from=150 → cursor=100 有效，cursor=200/300 失效。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        affected = invalidate_snapshots(novel_id, "main", from_cursor=150)
        assert affected == 2  # cursor=200, 300

        # cursor=100 仍有效
        s100 = get_latest_valid_snapshot(novel_id, "main", chapter=1, requested_cursor=100)
        assert s100 is not None
        assert s100.event_cursor == 100

        # cursor=200/300 已失效 → 请求 200 时只能回退到基线 100
        s200 = get_latest_valid_snapshot(novel_id, "main", chapter=1, requested_cursor=200)
        assert s200 is not None
        assert s200.event_cursor == 100

    def test_invalidate_at_exact_boundary(self, ws_db_with_snapshots, monkeypatch):
        """invalidate from=200 → cursor=100 有效，cursor=200/300 失效。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        affected = invalidate_snapshots(novel_id, "main", from_cursor=200)
        assert affected == 2

        # cursor=100 仍有效
        s100 = get_latest_valid_snapshot(novel_id, "main", chapter=1, requested_cursor=100)
        assert s100 is not None

        # cursor=200 在边界上（from_cursor 含等号）已失效 → 回退到基线 100
        s200 = get_latest_valid_snapshot(novel_id, "main", chapter=1, requested_cursor=200)
        assert s200 is not None
        assert s200.event_cursor == 100

    def test_invalidate_no_matching(self, ws_db_with_snapshots, monkeypatch):
        """invalidate from=400 → 无快照需失效。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        affected = invalidate_snapshots(novel_id, "main", from_cursor=400)
        assert affected == 0

    def test_invalidate_already_invalid(self, ws_db_with_snapshots, monkeypatch):
        """重复 invalidate 不重复计数。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        # 第一次
        affected1 = invalidate_snapshots(novel_id, "main", from_cursor=150)
        assert affected1 == 2

        # 第二次：已失效的不再计入
        affected2 = invalidate_snapshots(novel_id, "main", from_cursor=150)
        assert affected2 == 0

    def test_no_db_returns_zero(self):
        """无 db 时 invalidate_snapshots 返回 0。"""
        result = invalidate_snapshots("nonexistent", "main", 100)
        assert result == 0


# ============================================================
# Phase 4: Branch Fork 继承
# ============================================================


class TestBranchFork:
    """what-if 分支继承主分支快照。"""

    def test_get_parent_snapshot_within_range(self, ws_db_with_snapshots, monkeypatch):
        """fork=250 → 返回 cursor<=250 的最大快照（cursor=200）。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        result = get_parent_snapshot(
            branch_id="sim_abc",
            fork_event_cursor=250,
            novel_id=novel_id,
            parent_branch_id="main",
        )
        assert result is not None
        assert result.event_cursor == 200
        assert result.event_cursor <= 250

    def test_get_parent_snapshot_exact_boundary(self, ws_db_with_snapshots, monkeypatch):
        """fork=200 → 返回 cursor=200。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        result = get_parent_snapshot(
            branch_id="sim_abc",
            fork_event_cursor=200,
            novel_id=novel_id,
            parent_branch_id="main",
        )
        assert result is not None
        assert result.event_cursor == 200

    def test_get_parent_snapshot_no_match(self, ws_db_with_snapshots, monkeypatch):
        """fork=50 → 无 cursor<=50 的快照，返回 None。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        result = get_parent_snapshot(
            branch_id="sim_abc",
            fork_event_cursor=50,
            novel_id=novel_id,
            parent_branch_id="main",
        )
        assert result is None

    def test_get_parent_snapshot_respects_validity(self, ws_db_with_snapshots, monkeypatch):
        """失效快照不被继承。"""
        monkeypatch.setattr(
            "app.world_model.init_db.get_world_model_db_path",
            lambda novel_id: ws_db_with_snapshots["db_path"],
        )
        novel_id = ws_db_with_snapshots["novel_id"]

        # 先失效 cursor=200
        invalidate_snapshots(novel_id, "main", from_cursor=200)

        # fork=250 → 现在只有 cursor=100 有效
        result = get_parent_snapshot(
            branch_id="sim_abc",
            fork_event_cursor=250,
            novel_id=novel_id,
            parent_branch_id="main",
        )
        assert result is not None
        assert result.event_cursor == 100  # 不是 200

    def test_no_db_returns_none_for_parent(self):
        """无 db 时 get_parent_snapshot 返回 None。"""
        result = get_parent_snapshot("sim_abc", 200, "nonexistent", "main")
        assert result is None


# ============================================================
# Phase 5: WorldSnapshot Pydantic 强校验
# ============================================================


class TestWorldSnapshotValidation:
    """WorldSnapshot Pydantic 模型强校验（硬约束 3）。"""

    def test_minimal_snapshot(self):
        """最小合法 WorldSnapshot。"""
        snap = WorldSnapshot(
            id="wsn_test001",
            novel_id="test_novel",
            event_cursor=0,
            projection_data={},
            content_hash="hash",
        )
        assert snap.id == "wsn_test001"
        assert snap.event_cursor == 0
        assert snap.is_valid is True

    def test_negative_cursor_rejected(self):
        """event_cursor 不能为负数。"""
        with pytest.raises(Exception):
            WorldSnapshot(
                id="wsn_test",
                novel_id="test_novel",
                event_cursor=-1,
                projection_data={},
                content_hash="hash",
            )

    def test_invalid_id_prefix_rejected(self):
        """id 必须以 wsn_ 开头。"""
        with pytest.raises(Exception):
            WorldSnapshot(
                id="invalid_id",
                novel_id="test_novel",
                event_cursor=0,
                projection_data={},
                content_hash="hash",
            )

    def test_extra_fields_rejected(self):
        """extra='forbid' 拒绝多余字段。"""
        with pytest.raises(Exception):
            WorldSnapshot(
                id="wsn_test",
                novel_id="test_novel",
                event_cursor=0,
                projection_data={},
                content_hash="hash",
                garbage_field=123,
            )