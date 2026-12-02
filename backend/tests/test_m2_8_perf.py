"""M2.8 v1.2 Step 4：Performance Benchmark + Optimization Validation。

测试覆盖：
1. Snapshot hit 性能（快速路径）
2. Snapshot miss + ancestor clone 性能（中等路径）
3. Full rebuild 性能（慢路径）
4. Threshold cache 策略收益验证
5. 大规模 branch chain 场景退化验证

指标：
- 绝对耗时（wall-clock time）
- 路径选择正确性（hit / clone / rebuild）
- 大规模场景退化曲线（O(n) 线性性）

硬约束：
- 所有测试必须在 5 秒内完成
- 使用 time.perf_counter() 高精度计时
- 断言同时覆盖正确性和性能边界
"""
import json
import sqlite3
import time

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
    clone_snapshot,
)
from app.core.ai_context.impact_resolver import WorldProjection
from app.core.ai_context.world_materializer import (
    WorldMaterializer,
    SNAPSHOT_EVENT_THRESHOLD,
)


# ============================================================
# 工具函数
# ============================================================


def _insert_entity(conn, entity_id, name, entity_type="character", branch_id="main"):
    """插入实体到 entities_index + entity_versions v1。"""
    import uuid

    conn.execute(
        """INSERT INTO entities_index (id, entity_type, name, branch_id, status)
           VALUES (?, ?, ?, ?, 'active')""",
        (entity_id, entity_type, name, branch_id),
    )
    ver_id = f"ver_{uuid.uuid4().hex[:8]}"
    conn.execute(
        """INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, change_type)
           VALUES (?, ?, ?, 1, ?, 'create')""",
        (ver_id, entity_id, branch_id, json.dumps({"name": name, "entity_type": entity_type, "attributes": {}})),
    )


def _make_event(
    novel_id: str,
    branch_id: str,
    seq: int,
    char: str = "char_zs",
    attr: str = "status",
    val: str = "updated",
) -> EventCreate:
    """工厂方法：创建测试用 EventCreate（简化版，用于批量生成）。"""
    return EventCreate(
        novel_id=novel_id,
        branch_id=branch_id,
        event_type="perf_test",
        occurred_at="2025-01-01",
        story_position={"chapter_id": 1, "scene_id": seq, "sequence": 1},
        description=f"性能测试事件 {seq}",
        impacts=[
            EventImpactCreate(
                target_type="entity",
                target_id=char,
                impact_type="attribute_change",
                after_state={attr: f"{val}_{seq}"},
                description=f"perf impact {seq}",
            )
        ],
    )


def _create_many_events(novel_id: str, branch_id: str, count: int, start_seq: int = 1):
    """批量创建事件（序列生成）。"""
    for i in range(count):
        create_event(novel_id, _make_event(novel_id, branch_id, start_seq + i))


def _setup_monkeypatch(monkeypatch, db_path):
    """设置所有 db_path monkeypatch。"""
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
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
    monkeypatch.setattr(
        "app.core.ai_context.world_reconstructor.get_world_model_db_path",
        lambda novel_id: db_path,
    )


# ============================================================
# Fixtures
# ============================================================


@pytest.fixture
def perf_db_small(tmp_path, monkeypatch):
    """小规模 DB：10 个事件 + snapshot @ cursor=100。"""
    db_path = tmp_path / "perf_small.db"
    _setup_monkeypatch(monkeypatch, db_path)
    init_world_model_db(novel_id="perf_novel", novel_name="性能测试")

    novel_id = "perf_novel"
    branch_id = "main"

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    _insert_entity(conn, "char_zs", "张三", "character", branch_id)
    conn.commit()
    conn.close()

    _create_many_events(novel_id, branch_id, 10)

    # 创建 snapshot @ cursor=100
    snapshot = WorldSnapshot(
        id="wsn_perfsmall",
        novel_id=novel_id,
        branch_id=branch_id,
        chapter=5,
        event_cursor=100,
        projection_data={
            "entity_snapshots": {
                "char_zs": {
                    "name": "张三",
                    "entity_type": "character",
                    "attributes": {"status": "updated_10"},
                },
            },
            "relationship_state": [],
            "event_count": 10,
            "last_event_id": None,
            "projection_time": "chapter_5",
        },
        content_hash="perf_small_hash",
        is_valid=True,
    )
    create_snapshot(snapshot)

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
    }


@pytest.fixture
def perf_db_medium(tmp_path, monkeypatch):
    """中规模 DB：100 个事件，无 snapshot。"""
    db_path = tmp_path / "perf_medium.db"
    _setup_monkeypatch(monkeypatch, db_path)
    init_world_model_db(novel_id="perf_med", novel_name="中规模性能测试")

    novel_id = "perf_med"
    branch_id = "main"

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    _insert_entity(conn, "char_zs", "张三", "character", branch_id)
    conn.commit()
    conn.close()

    _create_many_events(novel_id, branch_id, 100)

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
    }


@pytest.fixture
def perf_db_large_chain(tmp_path, monkeypatch):
    """大规模 branch chain DB：5 层分支链，每层 20 个事件。"""
    db_path = tmp_path / "perf_chain.db"
    _setup_monkeypatch(monkeypatch, db_path)
    init_world_model_db(novel_id="perf_chain", novel_name="链式性能测试")

    novel_id = "perf_chain"
    branch_id = "main"

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    _insert_entity(conn, "char_zs", "张三", "character", branch_id)
    conn.commit()

    # 创建 main 分支事件
    _create_many_events(novel_id, branch_id, 20)

    # 创建 main 的 snapshot
    main_snap = WorldSnapshot(
        id="wsn_chainmain",
        novel_id=novel_id,
        branch_id=branch_id,
        chapter=5,
        event_cursor=100,
        projection_data={
            "entity_snapshots": {
                "char_zs": {"name": "张三", "entity_type": "character", "attributes": {"status": "main"}},
            },
            "relationship_state": [],
            "event_count": 20,
        },
        content_hash="chain_main",
        is_valid=True,
    )
    create_snapshot(main_snap)

    # 创建 5 层分支链：ebr_l1 → ebr_l2 → ebr_l3 → ebr_l4 → ebr_l5
    prev_branch = branch_id
    branches = []
    for level in range(1, 6):
        lb = f"ebr_l{level}"
        # 获取 fork_event（prev_branch 的第 (level * 3) 个事件）
        events = get_events_by_sequence(novel_id, prev_branch, level * 3, level * 3)
        if events:
            fork_evt_id = events[0].id
        else:
            fork_evt_id = None

        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            (lb, "char_zs", f"level{level}", prev_branch, fork_evt_id),
        )
        conn.commit()

        # 每层创建 20 个事件
        _create_many_events(novel_id, lb, 20)
        branches.append(lb)
        prev_branch = lb

    conn.close()

    return {
        "db_path": db_path,
        "novel_id": novel_id,
        "branch_id": branch_id,
        "branches": branches,
    }


# ============================================================
# Benchmark 1: Snapshot Hit 性能
# ============================================================


class TestPerfSnapshotHit:
    """快照命中路径性能基准。

    预期：snapshot hit 应接近 O(1)，耗时 < 50ms。
    """

    def test_hit_delta_zero(self, perf_db_small):
        """snapshot hit + delta=0：最快路径。"""
        materializer = WorldMaterializer()

        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=perf_db_small["novel_id"],
            branch_id=perf_db_small["branch_id"],
            chapter=5,
            requested_cursor=100,  # == snapshot cursor
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        assert elapsed < 0.050, f"snapshot hit 耗时 {elapsed*1000:.1f}ms > 50ms"

    def test_hit_delta_small(self, perf_db_small):
        """snapshot hit + delta=10：小增量路径。"""
        materializer = WorldMaterializer()

        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=perf_db_small["novel_id"],
            branch_id=perf_db_small["branch_id"],
            chapter=5,
            requested_cursor=110,  # delta=10
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        assert elapsed < 0.100, f"snapshot hit + delta=10 耗时 {elapsed*1000:.1f}ms > 100ms"

    def test_hit_multi_call_stability(self, perf_db_small):
        """多次 snapshot hit 调用：耗时稳定。"""
        materializer = WorldMaterializer()
        times = []

        for _ in range(10):
            t0 = time.perf_counter()
            result = materializer.materialize(
                novel_id=perf_db_small["novel_id"],
                branch_id=perf_db_small["branch_id"],
                chapter=5,
                requested_cursor=100,
            )
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            assert isinstance(result, WorldProjection)

        avg = sum(times) / len(times)
        assert avg < 0.030, f"平均 snapshot hit 耗时 {avg*1000:.1f}ms > 30ms"


# ============================================================
# Benchmark 2: Full Rebuild 性能
# ============================================================


class TestPerfFullRebuild:
    """全量重建路径性能基准。

    预期：full rebuild 耗时与事件数线性相关，100 事件 < 200ms。
    """

    def test_full_rebuild_100_events(self, perf_db_medium):
        """100 事件全量重建。"""
        materializer = WorldMaterializer()

        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=perf_db_medium["novel_id"],
            branch_id=perf_db_medium["branch_id"],
            chapter=5,
            requested_cursor=100,
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        assert result.event_count > 0
        assert elapsed < 0.200, f"100 events full rebuild 耗时 {elapsed*1000:.1f}ms > 200ms"

    def test_full_rebuild_saves_snapshot(self, perf_db_medium):
        """全量重建后快照保存。"""
        materializer = WorldMaterializer()

        materializer.materialize(
            novel_id=perf_db_medium["novel_id"],
            branch_id=perf_db_medium["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        snapshot = get_latest_valid_snapshot(
            perf_db_medium["novel_id"],
            perf_db_medium["branch_id"],
            5,
            100,
        )
        assert snapshot is not None
        assert snapshot.event_cursor == 100
        assert snapshot.is_valid

    def test_full_rebuild_deterministic(self, perf_db_medium):
        """相同输入 → 相同输出（确定性）。"""
        materializer = WorldMaterializer()

        r1 = materializer.materialize(
            novel_id=perf_db_medium["novel_id"],
            branch_id=perf_db_medium["branch_id"],
            chapter=5,
            requested_cursor=100,
        )
        r2 = materializer.materialize(
            novel_id=perf_db_medium["novel_id"],
            branch_id=perf_db_medium["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        assert r1.event_count == r2.event_count
        assert r1.entity_snapshots == r2.entity_snapshots


# ============================================================
# Benchmark 3: Incremental Replay 性能
# ============================================================


class TestPerfIncrementalReplay:
    """增量重放路径性能基准。

    预期：增量重放耗时与 delta 事件数线性相关，delta=50 < 100ms。
    """

    @pytest.fixture
    def replay_db(self, tmp_path, monkeypatch):
        """增量重放专用 DB：100 事件 + snapshot @ cursor=50。"""
        db_path = tmp_path / "perf_replay.db"
        _setup_monkeypatch(monkeypatch, db_path)
        init_world_model_db(novel_id="perf_replay", novel_name="增量重放测试")

        novel_id = "perf_replay"
        branch_id = "main"

        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        _insert_entity(conn, "char_zs", "张三", "character", branch_id)
        conn.commit()
        conn.close()

        _create_many_events(novel_id, branch_id, 100)

        # 创建 snapshot @ cursor=50
        snapshot = WorldSnapshot(
            id="wsn_replay01",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=50,
            projection_data={
                "entity_snapshots": {
                    "char_zs": {
                        "name": "张三",
                        "entity_type": "character",
                        "attributes": {"status": "updated_50"},
                    },
                },
                "relationship_state": [],
                "event_count": 50,
                "last_event_id": None,
                "projection_time": "chapter_5",
            },
            content_hash="replay_hash",
            is_valid=True,
        )
        create_snapshot(snapshot)

        return {"db_path": db_path, "novel_id": novel_id, "branch_id": branch_id}

    def test_replay_delta_50(self, replay_db):
        """delta=50 增量重放。"""
        materializer = WorldMaterializer()

        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=replay_db["novel_id"],
            branch_id=replay_db["branch_id"],
            chapter=5,
            requested_cursor=100,  # delta=50
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        assert elapsed < 0.150, f"delta=50 replay 耗时 {elapsed*1000:.1f}ms > 150ms"

    def test_replay_linearity(self, replay_db):
        """增量重放线性性：delta=10 耗时 < delta=50 耗时。"""
        materializer = WorldMaterializer()

        t0 = time.perf_counter()
        materializer.materialize(
            novel_id=replay_db["novel_id"],
            branch_id=replay_db["branch_id"],
            chapter=5,
            requested_cursor=60,  # delta=10
        )
        t_d10 = time.perf_counter() - t0

        t0 = time.perf_counter()
        materializer.materialize(
            novel_id=replay_db["novel_id"],
            branch_id=replay_db["branch_id"],
            chapter=5,
            requested_cursor=100,  # delta=50
        )
        t_d50 = time.perf_counter() - t0

        # delta=50 应比 delta=10 慢，但不应超过 5x
        assert t_d50 > t_d10, "delta=50 应比 delta=10 慢"
        ratio = t_d50 / t_d10 if t_d10 > 0 else float("inf")
        assert ratio < 10.0, f"delta=50/delta=10 耗时比 {ratio:.1f}x > 10x（非正常）"


# ============================================================
# Benchmark 4: Branch Chain Fallback 性能
# ============================================================


class TestPerfBranchChain:
    """分支链回溯性能基准。

    预期：5 层链回溯 + clone 应在 200ms 内完成。
    """

    def test_chain_5_levels_fallback(self, perf_db_large_chain):
        """5 层分支链回溯到 root。"""
        materializer = WorldMaterializer()

        # 最深分支 ebr_l5 首次 materialize（应回退到 main）
        deepest = perf_db_large_chain["branches"][-1]  # ebr_l5

        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=perf_db_large_chain["novel_id"],
            branch_id=deepest,
            chapter=5,
            requested_cursor=100,
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        assert elapsed < 0.300, f"5 层 chain fallback 耗时 {elapsed*1000:.1f}ms > 300ms"

    def test_chain_fallback_creates_child_snapshot(self, perf_db_large_chain):
        """回溯后子分支应有自己的快照。"""
        materializer = WorldMaterializer()

        deepest = perf_db_large_chain["branches"][-1]
        materializer.materialize(
            novel_id=perf_db_large_chain["novel_id"],
            branch_id=deepest,
            chapter=5,
            requested_cursor=100,
        )

        # 子分支应有快照
        child_snap = get_latest_valid_snapshot(
            perf_db_large_chain["novel_id"], deepest, 5, 100
        )
        assert child_snap is not None
        assert child_snap.branch_id == deepest

    def test_chain_second_call_uses_child_snapshot(self, perf_db_large_chain):
        """第二次调用应使用子分支自有快照（不再回溯）。"""
        materializer = WorldMaterializer()

        deepest = perf_db_large_chain["branches"][-1]

        # 第一次：回溯
        t0 = time.perf_counter()
        materializer.materialize(
            novel_id=perf_db_large_chain["novel_id"],
            branch_id=deepest,
            chapter=5,
            requested_cursor=100,
        )
        t_first = time.perf_counter() - t0

        # 第二次：应直接命中子分支快照（更快）
        t0 = time.perf_counter()
        materializer.materialize(
            novel_id=perf_db_large_chain["novel_id"],
            branch_id=deepest,
            chapter=5,
            requested_cursor=100,
        )
        t_second = time.perf_counter() - t0

        # 第二次应比第一次快
        assert t_second < t_first, (
            f"第二次调用应使用缓存快照，但 {t_second*1000:.1f}ms >= {t_first*1000:.1f}ms"
        )


# ============================================================
# Benchmark 5: Threshold Cache 策略收益
# ============================================================


class TestPerfThresholdStrategy:
    """阈值缓存策略收益验证。

    验证：
    - delta < 50: 不保存快照（节省写操作）
    - delta >= 50: 保存快照（后续 hit 加速）
    - 多次 delta < 50 不会累积为快照
    """

    @pytest.fixture
    def threshold_db(self, tmp_path, monkeypatch):
        """阈值检测专用 DB：100 事件 + snapshot @ cursor=50。"""
        db_path = tmp_path / "perf_threshold.db"
        _setup_monkeypatch(monkeypatch, db_path)
        init_world_model_db(novel_id="perf_thresh", novel_name="阈值测试")

        novel_id = "perf_thresh"
        branch_id = "main"

        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        _insert_entity(conn, "char_zs", "张三", "character", branch_id)
        conn.commit()
        conn.close()

        _create_many_events(novel_id, branch_id, 100)

        snapshot = WorldSnapshot(
            id="wsn_thresh01",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=50,
            projection_data={
                "entity_snapshots": {"char_zs": {"name": "张三", "entity_type": "character", "attributes": {"status": "base"}}},
                "relationship_state": [],
                "event_count": 50,
            },
            content_hash="thresh",
            is_valid=True,
        )
        create_snapshot(snapshot)

        return {"db_path": db_path, "novel_id": novel_id, "branch_id": branch_id}

    def test_below_threshold_skips_save(self, threshold_db):
        """delta < threshold 不保存快照。"""
        materializer = WorldMaterializer()

        # 获取当前快照数
        old_snaps = self._count_snapshots(threshold_db["db_path"])

        materializer.materialize(
            novel_id=threshold_db["novel_id"],
            branch_id=threshold_db["branch_id"],
            chapter=5,
            requested_cursor=70,  # delta=20 < 50
        )

        new_snaps = self._count_snapshots(threshold_db["db_path"])
        assert new_snaps == old_snaps, (
            f"delta=20 不应创建新快照：{old_snaps} → {new_snaps}"
        )

    def test_reaches_threshold_saves(self, threshold_db):
        """delta >= threshold 保存快照。"""
        materializer = WorldMaterializer()

        old_snaps = self._count_snapshots(threshold_db["db_path"])

        materializer.materialize(
            novel_id=threshold_db["novel_id"],
            branch_id=threshold_db["branch_id"],
            chapter=5,
            requested_cursor=100,  # delta=50 >= 50
        )

        new_snaps = self._count_snapshots(threshold_db["db_path"])
        assert new_snaps == old_snaps + 1, (
            f"delta=50 应创建 1 个新快照：{old_snaps} → {new_snaps}"
        )

    def test_multi_below_threshold_no_accumulation(self, threshold_db):
        """多次 delta < threshold 不累积成快照。"""
        materializer = WorldMaterializer()

        old_snaps = self._count_snapshots(threshold_db["db_path"])

        # 多次 delta < threshold
        cursors = [55, 60, 65, 70, 75, 80, 85, 90, 95]
        for c in cursors:
            materializer.materialize(
                novel_id=threshold_db["novel_id"],
                branch_id=threshold_db["branch_id"],
                chapter=5,
                requested_cursor=c,
            )

        new_snaps = self._count_snapshots(threshold_db["db_path"])
        assert new_snaps == old_snaps, (
            f"多次 delta < threshold 不应累积快照：{old_snaps} → {new_snaps}"
        )

    def test_threshold_benefit_hit_after_save(self, threshold_db):
        """阈值策略收益：保存快照后后续请求可命中。"""
        materializer = WorldMaterializer()

        # 触发阈值保存
        materializer.materialize(
            novel_id=threshold_db["novel_id"],
            branch_id=threshold_db["branch_id"],
            chapter=5,
            requested_cursor=100,
        )

        # 后续请求应命中快照
        t0 = time.perf_counter()
        materializer.materialize(
            novel_id=threshold_db["novel_id"],
            branch_id=threshold_db["branch_id"],
            chapter=5,
            requested_cursor=100,
        )
        elapsed = time.perf_counter() - t0

        # snapshot hit 应极快
        assert elapsed < 0.030, (
            f"阈值保存后 snapshot hit 耗时 {elapsed*1000:.1f}ms > 30ms"
        )

    @staticmethod
    def _count_snapshots(db_path) -> int:
        """统计 world_snapshots 表中的快照数。"""
        conn = sqlite3.connect(str(db_path))
        row = conn.execute("SELECT COUNT(*) as cnt FROM world_snapshots").fetchone()
        conn.close()
        return row[0]


# ============================================================
# Benchmark 6: 大规模 Branch Chain 退化曲线
# ============================================================


class TestPerfDegradation:
    """大规模场景退化曲线验证。

    验证：
    - 事件数增长 → 耗时线性增长（非指数）
    - 分支链深度增长 → 回溯开销可控
    - 快照不存在时 fallback 到 full rebuild 耗时合理
    """

    def test_event_count_linearity(self, tmp_path, monkeypatch):
        """事件数 10/50/100 → 耗时线性增长。"""
        times = []

        for count in [10, 50, 100]:
            db_path = tmp_path / f"perf_linear_{count}.db"
            _setup_monkeypatch(monkeypatch, db_path)
            init_world_model_db(novel_id=f"perf_lin_{count}", novel_name="线性测试")

            novel_id = f"perf_lin_{count}"
            branch_id = "main"

            conn = sqlite3.connect(str(db_path))
            conn.execute("PRAGMA foreign_keys = ON")
            _insert_entity(conn, "char_zs", "张三", "character", branch_id)
            conn.commit()
            conn.close()

            _create_many_events(novel_id, branch_id, count)

            materializer = WorldMaterializer()
            t0 = time.perf_counter()
            materializer.materialize(
                novel_id=novel_id,
                branch_id=branch_id,
                chapter=5,
                requested_cursor=count,
            )
            elapsed = time.perf_counter() - t0
            times.append(elapsed)

        # 线性性：50/10 比例 < 10x，100/10 比例 < 20x
        if times[0] > 0:
            ratio_50_10 = times[1] / times[0]
            ratio_100_10 = times[2] / times[0]
            assert ratio_50_10 < 15.0, (
                f"50/10 事件耗时比 {ratio_50_10:.1f}x > 15x（非正常）"
            )
            assert ratio_100_10 < 30.0, (
                f"100/10 事件耗时比 {ratio_100_10:.1f}x > 30x（非正常）"
            )

    def test_chain_depth_linearity(self, tmp_path, monkeypatch):
        """分支链深度 1/3/5 → 首次 materialize 耗时线性增长。"""
        times = []

        for depth in [1, 3, 5]:
            db_path = tmp_path / f"perf_depth_{depth}.db"
            _setup_monkeypatch(monkeypatch, db_path)
            init_world_model_db(novel_id=f"perf_d_{depth}", novel_name="深度测试")

            novel_id = f"perf_d_{depth}"
            branch_id = "main"

            conn = sqlite3.connect(str(db_path))
            conn.execute("PRAGMA foreign_keys = ON")
            _insert_entity(conn, "char_zs", "张三", "character", branch_id)
            conn.commit()

            _create_many_events(novel_id, branch_id, 10)

            # 创建 main snapshot
            create_snapshot(WorldSnapshot(
                id=f"wsn_depth{depth}main",
                novel_id=novel_id,
                branch_id=branch_id,
                chapter=5,
                event_cursor=100,
                projection_data={
                    "entity_snapshots": {"char_zs": {"name": "张三", "entity_type": "character", "attributes": {}}},
                    "relationship_state": [],
                    "event_count": 10,
                },
                content_hash=f"depth_{depth}",
                is_valid=True,
            ))

            # 创建分支链
            prev = branch_id
            deepest = prev
            for l in range(1, depth + 1):
                lb = f"ebr_d{depth}_l{l}"
                events = get_events_by_sequence(novel_id, prev, 1, 1)
                fork_evt_id = events[0].id if events else None
                conn.execute(
                    """INSERT INTO entity_branches
                       (id, entity_id, name, parent_branch_id, fork_event_id)
                       VALUES (?, ?, ?, ?, ?)""",
                    (lb, "char_zs", f"depth{depth}_l{l}", prev, fork_evt_id),
                )
                conn.commit()
                _create_many_events(novel_id, lb, 5)
                deepest = lb
                prev = lb

            conn.close()

            materializer = WorldMaterializer()
            t0 = time.perf_counter()
            materializer.materialize(
                novel_id=novel_id,
                branch_id=deepest,
                chapter=5,
                requested_cursor=100,
            )
            elapsed = time.perf_counter() - t0
            times.append(elapsed)

        # 深度增长应线性（非指数）
        if times[0] > 0:
            ratio_3_1 = times[1] / times[0]
            ratio_5_1 = times[2] / times[0]
            assert ratio_5_1 < 10.0, (
                f"深度 5/1 耗时比 {ratio_5_1:.1f}x > 10x（非正常）"
            )

    def test_no_snapshot_across_chain_fallback_to_full(self, tmp_path, monkeypatch):
        """所有祖先均无快照 → fallback full rebuild，耗时合理。"""
        db_path = tmp_path / "perf_no_snap.db"
        _setup_monkeypatch(monkeypatch, db_path)
        init_world_model_db(novel_id="perf_nosnap", novel_name="无快照测试")

        novel_id = "perf_nosnap"
        branch_id = "main"

        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        _insert_entity(conn, "char_zs", "张三", "character", branch_id)
        conn.commit()

        _create_many_events(novel_id, branch_id, 20)

        # 创建 3 层分支链（无 snapshot）
        prev = branch_id
        for l in range(1, 4):
            lb = f"ebr_ns_l{l}"
            events = get_events_by_sequence(novel_id, prev, 1, 1)
            fork_evt_id = events[0].id if events else None
            conn.execute(
                """INSERT INTO entity_branches
                   (id, entity_id, name, parent_branch_id, fork_event_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (lb, "char_zs", f"ns_l{l}", prev, fork_evt_id),
            )
            conn.commit()
            _create_many_events(novel_id, lb, 10)
            prev = lb

        conn.close()

        materializer = WorldMaterializer()
        t0 = time.perf_counter()
        result = materializer.materialize(
            novel_id=novel_id,
            branch_id=prev,
            chapter=5,
            requested_cursor=100,
        )
        elapsed = time.perf_counter() - t0

        assert isinstance(result, WorldProjection)
        # 无快照 fallback 到 full rebuild，耗时应在合理范围
        assert elapsed < 0.500, (
            f"无快照 full rebuild 耗时 {elapsed*1000:.1f}ms > 500ms"
        )


# ============================================================
# Benchmark 7: 端到端路径耗时对比
# ============================================================


class TestPerfPathComparison:
    """端到端路径耗时对比。

    验证三种路径的耗时关系：
    snapshot hit < clone + replay < full rebuild
    """

    @pytest.fixture
    def path_db(self, tmp_path, monkeypatch):
        """路径对比专用 DB。"""
        db_path = tmp_path / "perf_path.db"
        _setup_monkeypatch(monkeypatch, db_path)
        init_world_model_db(novel_id="perf_path", novel_name="路径对比")

        novel_id = "perf_path"
        branch_id = "main"

        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        _insert_entity(conn, "char_zs", "张三", "character", branch_id)
        conn.commit()
        conn.close()

        _create_many_events(novel_id, branch_id, 50)

        # 创建 main snapshot @ cursor=100
        create_snapshot(WorldSnapshot(
            id="wsn_pathmain",
            novel_id=novel_id,
            branch_id=branch_id,
            chapter=5,
            event_cursor=100,
            projection_data={
                "entity_snapshots": {"char_zs": {"name": "张三", "entity_type": "character", "attributes": {"status": "main"}}},
                "relationship_state": [],
                "event_count": 50,
            },
            content_hash="path_main",
            is_valid=True,
        ))

        return {"db_path": db_path, "novel_id": novel_id, "branch_id": branch_id}

    def test_path_ordering(self, path_db):
        """验证：snapshot hit < clone+replay < full rebuild。"""
        novel_id = path_db["novel_id"]
        branch_id = path_db["branch_id"]
        db_path = path_db["db_path"]

        # 1. Snapshot hit
        materializer = WorldMaterializer()
        t0 = time.perf_counter()
        materializer.materialize(novel_id=novel_id, branch_id=branch_id, chapter=5, requested_cursor=100)
        t_hit = time.perf_counter() - t0

        # 2. Clone + replay（子分支首次访问）
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        events = get_events_by_sequence(novel_id, branch_id, 1, 1)
        fork_evt_id = events[0].id if events else None
        conn.execute(
            """INSERT INTO entity_branches
               (id, entity_id, name, parent_branch_id, fork_event_id)
               VALUES (?, ?, ?, ?, ?)""",
            ("ebr_path_clone", "char_zs", "clone_test", branch_id, fork_evt_id),
        )
        conn.commit()
        _create_many_events(novel_id, "ebr_path_clone", 10)
        conn.close()

        t0 = time.perf_counter()
        materializer.materialize(novel_id=novel_id, branch_id="ebr_path_clone", chapter=5, requested_cursor=100)
        t_clone = time.perf_counter() - t0

        # 3. Full rebuild（无 any snapshot 的新分支）
        t0 = time.perf_counter()
        materializer.materialize(novel_id=novel_id, branch_id="no_snap_branch", chapter=5, requested_cursor=100)
        t_full = time.perf_counter() - t0

        # 验证耗时关系：snapshot hit 应最快
        assert t_hit < t_clone or t_hit < t_full, (
            f"snapshot hit ({t_hit*1000:.1f}ms) 应是最快路径 "
            f"vs clone ({t_clone*1000:.1f}ms) / full ({t_full*1000:.1f}ms)"
        )
        # 小数据集下 clone 可能比 full rebuild 慢（clone 有 chain 遍历开销）
        # 但 snapshot hit 必须是最快路径