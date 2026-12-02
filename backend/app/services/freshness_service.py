"""
freshness_service.py — Freshness 评估服务

职责：
- EvaluateFreshness(current_revision_set, dependency_manifest, build_state)
- 结果：FRESH / PENDING / STALE / UNKNOWN
- Build 状态独立：QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED / SUPERSEDED
- 禁止业务代码手工设置 freshness = FRESH

规范对应：§六 Freshness 系统 / §七 Freshness 使用规则 / I2 I3 I4
"""
from __future__ import annotations

import logging
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class Freshness(str, Enum):
    FRESH = "FRESH"
    PENDING = "PENDING"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class BuildState(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"


class FreshnessResult:
    """Freshness 评估结果"""
    def __init__(
        self,
        freshness: Freshness,
        build_state: BuildState,
        reason: str = "",
        stale_deps: Optional[list] = None,
    ):
        self.freshness = freshness
        self.build_state = build_state
        self.reason = reason
        self.stale_deps = stale_deps or []

    def is_blocking(self) -> bool:
        """是否阻断当前创作"""
        return self.freshness in (Freshness.STALE, Freshness.UNKNOWN)

    def is_current_facts_allowed(self) -> bool:
        """I3: STALE Current Data 不得作为当前事实"""
        return self.freshness == Freshness.FRESH

    def to_dict(self) -> Dict[str, Any]:
        return {
            "freshness": self.freshness.value,
            "build_state": self.build_state.value,
            "reason": self.reason,
            "stale_deps": self.stale_deps,
        }


class FreshnessService:
    """
    Freshness 计算服务。

    核心方法 EvaluateFreshness：
    - 对比 current_revision_set 与 stored revision_set
    - 检查 dependency_manifest 中各依赖的 freshness
    - 检查 build_state（Job 是否在运行中）
    """

    def evaluate(
        self,
        current_revision_set: Dict[str, Any],
        dependency_manifest: Dict[str, Any],
        build_state: BuildState = BuildState.QUEUED,
        stored_revision_hash: Optional[str] = None,
        current_revision_hash: Optional[str] = None,
    ) -> FreshnessResult:
        """
        评估 Freshness。

        参数：
        - current_revision_set: 当前 RevisionSet 的 base_revision_ids
        - dependency_manifest: 依赖清单
        - build_state: 当前 Job 构建状态
        - stored_revision_hash: 数据库中存储的基线 hash
        - current_revision_hash: 当前计算的基线 hash
        """
        stale_deps: list = []

        # 1. Build State 优先
        if build_state == BuildState.RUNNING:
            return FreshnessResult(
                freshness=Freshness.PENDING,
                build_state=build_state,
                reason="Job 正在运行中，等待完成",
            )
        if build_state == BuildState.SUPERSEDED:
            return FreshnessResult(
                freshness=Freshness.STALE,
                build_state=build_state,
                reason="任务已被新任务替代",
            )
        if build_state == BuildState.FAILED:
            return FreshnessResult(
                freshness=Freshness.UNKNOWN,
                build_state=build_state,
                reason="上次构建失败，需要重新验证",
            )

        # 2. Revision Hash 比对
        if stored_revision_hash and current_revision_hash:
            if stored_revision_hash != current_revision_hash:
                stale_deps.append("revision_hash_mismatch")
                return FreshnessResult(
                    freshness=Freshness.STALE,
                    build_state=build_state,
                    reason=f"RevisionSet 已变化: {stored_revision_hash[:8]} → {current_revision_hash[:8]}",
                    stale_deps=stale_deps,
                )

        # 3. 依赖项检查
        for dep_type, dep_info in dependency_manifest.items():
            dep_freshness = dep_info.get("freshness", "UNKNOWN") if isinstance(dep_info, dict) else "UNKNOWN"
            if dep_freshness == "STALE":
                stale_deps.append(dep_type)

        if stale_deps:
            return FreshnessResult(
                freshness=Freshness.STALE,
                build_state=build_state,
                reason=f"依赖项 stale: {stale_deps}",
                stale_deps=stale_deps,
            )

        # 4. 默认 FRESH
        return FreshnessResult(
            freshness=Freshness.FRESH,
            build_state=build_state,
            reason="所有依赖干净",
        )

    def evaluate_for_context_item(
        self,
        item_source_revision: str,
        stored_revision: str,
        is_historical: bool = False,
    ) -> Freshness:
        """
        评估单个 Context 项的 Freshness。

        I3: STALE + CURRENT → BLOCKED
        I4: STALE + HISTORICAL → 允许作为历史证据
        """
        if item_source_revision == stored_revision:
            return Freshness.FRESH
        if is_historical:
            return Freshness.STALE  # I4: 允许作为历史证据
        return Freshness.STALE  # I3: 阻断当前事实


# 全局单例
_freshness_service: Optional[FreshnessService] = None


def get_freshness_service() -> FreshnessService:
    global _freshness_service
    if _freshness_service is None:
        _freshness_service = FreshnessService()
    return _freshness_service
