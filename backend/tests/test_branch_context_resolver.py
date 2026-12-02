"""M2.5-T2 branch_context_resolver + precision_metadata 测试。

覆盖用例（用户 T2 约束 + spec 验收）：
1. resolveWorldBranchContext: main→exact / sim_xxx→fallback（显式，不静默）
2. version=N 语义：mixed precision + relationship_history_partial limitation
3. chapter 视图：chapter precision
4. branch fallback：entity_branch_fallback limitation
5. PrecisionMetadata.to_preamble() 稳定输出（hash 稳定性）
6. 组合：version + fallback → 双 limitation
7. 防御性：非法 view/version 处理

验证硬约束：
- 3：Pydantic 强校验（PrecisionMetadata extra='forbid'）
- 用户 Q2：显式 fallback，不静默
- M2.5 冻结 5：version=N = Entity Snapshot + Current Relationship Projection
"""
import hashlib

import pytest
from pydantic import ValidationError

from backend.app.core.ai_context.branch_context_resolver import (
    BranchResolution,
    build_precision_metadata,
    resolveWorldBranchContext,
)
from backend.app.core.ai_context.precision_metadata import (
    LIMITATION_ENTITY_BRANCH_FALLBACK,
    LIMITATION_RELATIONSHIP_HISTORY_PARTIAL,
    PrecisionMetadata,
)


# ============================================================
# 1. resolveWorldBranchContext：显式分支解析
# ============================================================


def test_main_branch_resolves_exact():
    r = resolveWorldBranchContext("novel_1", "main")
    assert r.resolved_branch_id == "main"
    assert r.resolution == "exact"
    assert r.original_branch_id == "main"


def test_sim_branch_resolves_fallback_explicit():
    """非 main 分支显式 fallback（不静默）。"""
    r = resolveWorldBranchContext("novel_1", "sim_whatif")
    assert r.resolved_branch_id == "main"  # 实体降级 main
    assert r.resolution == "fallback"  # 显式声明
    assert r.original_branch_id == "sim_whatif"  # 保留原值


def test_default_branch_is_main():
    r = resolveWorldBranchContext("novel_1")
    assert r.resolution == "exact"
    assert r.resolved_branch_id == "main"


def test_branch_resolution_is_frozen_hashable():
    """frozen dataclass 可哈希（便于缓存/测试）。"""
    r = resolveWorldBranchContext("novel_1", "main")
    assert hash(r) == hash(BranchResolution("main", "exact", "main"))


# ============================================================
# 2. version=N 语义：mixed + relationship_history_partial
# ============================================================


def test_version_view_mixed_precision():
    """version=N = Entity Snapshot + Current Relationship Projection（mixed）。"""
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("version", r, version=5)
    assert pm.history_precision == "mixed"
    assert pm.relationship_versioning is False
    assert LIMITATION_RELATIONSHIP_HISTORY_PARTIAL in pm.limitations


def test_version_view_without_version_number_is_exact():
    """view='version' 但 version=None 退化为 exact（防御性，version 未指定）。"""
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("version", r, version=None)
    # version=None 时不触发 mixed（无版本号无法精确取实体快照）
    assert pm.history_precision == "exact"
    assert LIMITATION_RELATIONSHIP_HISTORY_PARTIAL not in pm.limitations


# ============================================================
# 3. chapter 视图：chapter precision
# ============================================================


def test_chapter_view_chapter_precision():
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("chapter", r)
    assert pm.history_precision == "chapter"
    assert pm.limitations == []


# ============================================================
# 4. branch fallback：entity_branch_fallback limitation
# ============================================================


def test_branch_view_exact_no_limitation():
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("branch", r)
    assert pm.history_precision == "exact"
    assert LIMITATION_ENTITY_BRANCH_FALLBACK not in pm.limitations


def test_branch_view_fallback_adds_limitation():
    r = resolveWorldBranchContext("novel_1", "sim_whatif")
    pm = build_precision_metadata("branch", r)
    assert pm.history_precision == "exact"
    assert LIMITATION_ENTITY_BRANCH_FALLBACK in pm.limitations


# ============================================================
# 5. 组合：version + fallback → 双 limitation
# ============================================================


def test_version_plus_fallback_double_limitation():
    r = resolveWorldBranchContext("novel_1", "sim_whatif")
    pm = build_precision_metadata("version", r, version=3)
    assert pm.history_precision == "mixed"
    assert LIMITATION_RELATIONSHIP_HISTORY_PARTIAL in pm.limitations
    assert LIMITATION_ENTITY_BRANCH_FALLBACK in pm.limitations
    assert len(pm.limitations) == 2


def test_current_view_exact_no_limitation():
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("current", r)
    assert pm.history_precision == "exact"
    assert pm.limitations == []


def test_current_view_with_fallback_still_exact_but_flagged():
    """current 视图理论上 branch=main，但若传入 fallback resolution 仍标记。"""
    r = resolveWorldBranchContext("novel_1", "sim_x")
    pm = build_precision_metadata("current", r)
    assert pm.history_precision == "exact"
    assert LIMITATION_ENTITY_BRANCH_FALLBACK in pm.limitations


# ============================================================
# 6. to_preamble() 稳定输出（hash 稳定性）
# ============================================================


def test_preamble_stable_for_same_metadata():
    pm1 = PrecisionMetadata(
        history_precision="mixed",
        relationship_versioning=False,
        limitations=[LIMITATION_RELATIONSHIP_HISTORY_PARTIAL],
    )
    pm2 = PrecisionMetadata(
        history_precision="mixed",
        relationship_versioning=False,
        limitations=[LIMITATION_RELATIONSHIP_HISTORY_PARTIAL],
    )
    assert pm1.to_preamble() == pm2.to_preamble()
    assert hashlib.sha256(pm1.to_preamble().encode()).hexdigest() == hashlib.sha256(pm2.to_preamble().encode()).hexdigest()


def test_preamble_limitations_sorted_for_stability():
    """limitations 按字母序输出，避免列表顺序影响 hash。"""
    pm_unsorted = PrecisionMetadata(
        history_precision="mixed",
        limitations=[LIMITATION_ENTITY_BRANCH_FALLBACK, LIMITATION_RELATIONSHIP_HISTORY_PARTIAL],
    )
    pm_sorted = PrecisionMetadata(
        history_precision="mixed",
        limitations=[LIMITATION_RELATIONSHIP_HISTORY_PARTIAL, LIMITATION_ENTITY_BRANCH_FALLBACK],
    )
    # 不同顺序的 limitations 产生相同 preamble（排序后稳定）
    assert pm_unsorted.to_preamble() == pm_sorted.to_preamble()


def test_preamble_contains_history_precision_declaration():
    pm = PrecisionMetadata(history_precision="mixed", limitations=[LIMITATION_RELATIONSHIP_HISTORY_PARTIAL])
    preamble = pm.to_preamble()
    assert "history_precision: mixed" in preamble
    assert "非完整世界快照" in preamble
    assert f"limitations: {LIMITATION_RELATIONSHIP_HISTORY_PARTIAL}" in preamble


def test_preamble_chapter_includes_explanation():
    pm = PrecisionMetadata(history_precision="chapter")
    assert "关系按章节范围过滤" in pm.to_preamble()


def test_preamble_exact_no_mixed_explanation():
    pm = PrecisionMetadata(history_precision="exact")
    preamble = pm.to_preamble()
    assert "非完整世界快照" not in preamble
    assert "关系按章节范围过滤" not in preamble


# ============================================================
# 7. Pydantic 强校验（硬约束 3）
# ============================================================


def test_precision_metadata_rejects_extra_fields():
    with pytest.raises(ValidationError):
        PrecisionMetadata(
            history_precision="mixed",
            extra_sneaky_field="should_fail",  # type: ignore[call-arg]
        )


def test_precision_metadata_rejects_invalid_history_precision():
    with pytest.raises(ValidationError):
        PrecisionMetadata(history_precision="invalid")  # type: ignore[arg-type]


def test_precision_metadata_default_limitations_empty():
    pm = PrecisionMetadata(history_precision="exact")
    assert pm.limitations == []
    assert pm.relationship_versioning is False


# ============================================================
# 8. 端到端：resolver → precision_metadata 链路
# ============================================================


def test_end_to_end_main_version_view():
    """main 分支 + version=10 → mixed + relationship_history_partial。"""
    r = resolveWorldBranchContext("novel_1", "main")
    pm = build_precision_metadata("version", r, version=10)
    preamble = pm.to_preamble()
    assert "history_precision: mixed" in preamble
    assert "relationship_history_partial" in preamble
    assert "非完整世界快照" in preamble


def test_end_to_end_sim_branch_current_view():
    """sim 分支 + current → exact + entity_branch_fallback。"""
    r = resolveWorldBranchContext("novel_1", "sim_darkworld")
    pm = build_precision_metadata("current", r)
    preamble = pm.to_preamble()
    assert "history_precision: exact" in preamble
    assert "entity_branch_fallback" in preamble
