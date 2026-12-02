"""M2.9 Relationship World State — 关系版本解析器。

职责（SOLID 单一职责）：
- RelationshipVersionSelector：给定 chapter/branch，选择目标版本号
- RelationshipVersionResolver：合并版本链，产出 RelationshipSnapshot
- RelationshipStateResolver：遍历所有关系，组装 relationship_state

对齐 Entity 管线（M2.2 branch_resolver + M2.7 world_reconstructor）：
- EntityVersionSelector ↔ RelationshipVersionSelector
- resolve_entity_version() ↔ RelationshipVersionResolver.resolve()
- HistoricalStateResolver ↔ RelationshipStateResolver

硬约束：
- 纯查询，无 DB 写入
- 异常返回 None/空列表（硬约束 6）
- 无静默失败（硬约束 9）

导入约定（双上下文兼容）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import json
import logging
import sqlite3
from typing import Optional

from . import init_db
from .models import RelationshipSnapshot, StoryPosition
from .event_repository import StoryPositionComparator

logger = logging.getLogger(__name__)


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接。db 不存在返回 None（防御性，硬约束 6）。"""
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ============================================================
# RelationshipVersionSelector（M2.9 — 找历史版本节点）
# ============================================================


class RelationshipVersionSelector:
    """关系版本选择器（M2.9 — 纯查询，无写入）。

    职责：给定 chapter=N，找到关系在 N 之前的最新版本节点。
    不合并版本链——合并交给 RelationshipVersionResolver.resolve()。

    算法（对齐 EntityVersionSelector.select）：
    1. 查询 relationship_versions WHERE relationship_id=? AND branch_id=?
    2. 过滤：
       a. trigger_event_id IS NULL → 无条件纳入（事件前基线版本）
       b. trigger_event_id 非空 → 查 events.story_position，仅保留 < chapter 的
    3. 返回最大 version 号（按 version 数字，不是按 story_position）

    chapter=None → 返回最新版本（不做 chapter 过滤）
    返回 None → 无符合条件的版本
    """

    def select(
        self,
        novel_id: str,
        relationship_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
    ) -> Optional[int]:
        """选择目标版本号。

        返回 int 版本号（如 1, 2, 3...），交由 RelationshipVersionResolver.resolve(version=N) 消费。
        chapter=None 时不做章节过滤，返回最新版本。
        """
        conn = _get_conn(novel_id)
        if conn is None:
            return None

        try:
            versions = conn.execute(
                """SELECT version, trigger_event_id FROM relationship_versions
                   WHERE relationship_id = ? AND branch_id = ?
                   ORDER BY version DESC""",
                (relationship_id, branch_id),
            ).fetchall()

            if not versions:
                return None

            if chapter is None:
                return versions[0]["version"]

            target_chapter_sp = StoryPosition(chapter_id=chapter)

            for v in versions:
                trigger_event_id = v["trigger_event_id"]
                if trigger_event_id is None:
                    return v["version"]

                event_row = conn.execute(
                    "SELECT story_position FROM events WHERE id = ?",
                    (trigger_event_id,),
                ).fetchone()

                if event_row is None:
                    return v["version"]

                sp_raw = event_row["story_position"]
                if sp_raw is None:
                    return v["version"]

                try:
                    sp_dict = json.loads(sp_raw)
                    event_sp = StoryPosition(**sp_dict)
                except (json.JSONDecodeError, TypeError, ValueError):
                    return v["version"]

                if StoryPositionComparator.less_than(event_sp, target_chapter_sp):
                    return v["version"]

            return versions[-1]["version"] if versions else None

        except Exception as e:
            logger.error(
                f"[relationship_resolver] RelationshipVersionSelector.select 失败 "
                f"relationship={relationship_id} chapter={chapter}: {e}",
                exc_info=True,
            )
            return None
        finally:
            conn.close()


# ============================================================
# RelationshipVersionResolver（M2.9 — 合并版本链）
# ============================================================


class RelationshipVersionResolver:
    """关系版本解析器（M2.9 — 合并版本链，产出 RelationshipSnapshot）。

    对齐 resolve_entity_version（M2.2 branch_resolver）。
    从 relationship_versions 表读取特定版本，合并版本链上的快照字段。
    """

    def resolve(
        self,
        novel_id: str,
        relationship_id: str,
        *,
        branch_id: str = "main",
        version: Optional[int] = None,
    ) -> Optional[RelationshipSnapshot]:
        """解析特定版本的关系快照。

        算法：
        1. 若 version=None，调用 RelationshipVersionSelector.select(chapter=None) 取最新版
        2. 读取该版本的 relationship_versions 行
        3. 沿 parent_version_id 回溯到根，收集版本链
        4. 按「祖先优先」合并 snapshots（后代的字段覆盖祖先）

        返回 None 表示无版本。
        """
        conn = _get_conn(novel_id)
        if conn is None:
            return None

        try:
            # 1. 确定目标版本号
            if version is None:
                row = conn.execute(
                    "SELECT version FROM relationship_versions "
                    "WHERE relationship_id=? AND branch_id=? "
                    "ORDER BY version DESC LIMIT 1",
                    (relationship_id, branch_id),
                ).fetchone()
                if row is None:
                    return None
                version = row["version"]

            # 2. 读取目标版本
            target_row = conn.execute(
                "SELECT * FROM relationship_versions "
                "WHERE relationship_id=? AND branch_id=? AND version=?",
                (relationship_id, branch_id, version),
            ).fetchone()
            if target_row is None:
                return None

            # 3. 沿 parent_version_id 回溯
            chain_rows = [target_row]
            current = target_row
            visited = {current["id"]}

            while current["parent_version_id"] is not None:
                parent_id = current["parent_version_id"]
                if parent_id in visited:
                    break
                visited.add(parent_id)
                parent_row = conn.execute(
                    "SELECT * FROM relationship_versions WHERE id=?",
                    (parent_id,),
                ).fetchone()
                if parent_row is None:
                    break
                chain_rows.append(parent_row)
                current = parent_row

            # 4. 合并：祖先优先，后代覆盖
            chain_rows.reverse()
            merged = {}
            for row in chain_rows:
                for field in [
                    "source_entity_id", "target_entity_id",
                    "relation_type", "relation_group",
                    "strength", "status",
                    "start_chapter", "end_chapter",
                ]:
                    val = row[field]
                    if val is not None:
                        merged[field] = val

            if not merged:
                return None

            return RelationshipSnapshot(**merged)

        except Exception as e:
            logger.error(
                f"[relationship_resolver] RelationshipVersionResolver.resolve 失败 "
                f"relationship={relationship_id} version={version}: {e}",
                exc_info=True,
            )
            return None
        finally:
            conn.close()


# ============================================================
# RelationshipStateResolver（M2.9 — 组装 relationship_state）
# ============================================================


class RelationshipStateResolver:
    """关系状态解析器（M2.9 — 遍历所有关系，组装 relationship_state）。

    对齐 HistoricalStateResolver.resolve() 中的实体遍历逻辑。
    替代原有的静态 chapter 过滤（start_chapter <= N < end_chapter）。
    """

    def __init__(self) -> None:
        self._version_selector = RelationshipVersionSelector()
        self._version_resolver = RelationshipVersionResolver()

    def resolve(
        self,
        novel_id: str,
        *,
        branch_id: str = "main",
        chapter: Optional[int] = None,
    ) -> list[dict]:
        """产出 WorldProjection.relationship_state（版本化）。

        算法：
        1. 遍历 relationships 中所有关系
        2. 对每个关系调用 RelationshipVersionSelector.select(chapter)
        3. 得到 target_version 后，调用 RelationshipVersionResolver.resolve(version=target_version)
        4. chapter=None 时取最新版本

        返回 list[dict]，每个 dict 包含：
        - relationship_id: str
        - source_entity_id: str
        - target_entity_id: str
        - relation_type: Optional[str]
        - relation_group: Optional[str]
        - strength: Optional[float]
        - status: Optional[str]
        - start_chapter: Optional[int]
        - end_chapter: Optional[int]
        """
        conn = _get_conn(novel_id)
        if conn is None:
            return []

        try:
            rel_rows = conn.execute(
                "SELECT id FROM relationships WHERE branch_id IN ('main', ?)",
                (branch_id,),
            ).fetchall()

            relationship_state: list[dict] = []
            for rr in rel_rows:
                relationship_id = rr["id"]
                try:
                    target_version = self._version_selector.select(
                        novel_id,
                        relationship_id,
                        branch_id=branch_id,
                        chapter=chapter,
                    )

                    snapshot = self._version_resolver.resolve(
                        novel_id,
                        relationship_id,
                        branch_id=branch_id,
                        version=target_version,
                    )

                    if snapshot is None:
                        # 降级：返回 relationships 表当前状态
                        fallback = conn.execute(
                            "SELECT * FROM relationships WHERE id=?",
                            (relationship_id,),
                        ).fetchone()
                        if fallback and fallback["status"] != "deleted":
                            relationship_state.append({
                                "relationship_id": fallback["id"],
                                "source_entity_id": fallback["source_id"],
                                "target_entity_id": fallback["target_id"],
                                "relation_type": fallback["relation_type"],
                                "relation_group": fallback["relation_group"],
                                "strength": fallback["strength"],
                                "status": fallback["status"],
                                "start_chapter": fallback["start_chapter"],
                                "end_chapter": fallback["end_chapter"],
                                "version": 0,
                            })
                        continue

                    # 过滤已删除关系
                    if snapshot.status == "deleted":
                        continue

                    relationship_state.append({
                        "relationship_id": relationship_id,
                        "source_entity_id": snapshot.source_entity_id,
                        "target_entity_id": snapshot.target_entity_id,
                        "relation_type": snapshot.relation_type,
                        "relation_group": snapshot.relation_group,
                        "strength": snapshot.strength,
                        "status": snapshot.status,
                        "start_chapter": snapshot.start_chapter,
                        "end_chapter": snapshot.end_chapter,
                        "version": target_version or 0,
                    })
                except Exception as e:
                    logger.error(
                        f"[relationship_resolver] 关系解析失败 relationship={relationship_id}: {e}",
                        exc_info=True,
                    )
                    continue

            return relationship_state

        except Exception as e:
            logger.error(
                f"[relationship_resolver] RelationshipStateResolver.resolve 失败: {e}",
                exc_info=True,
            )
            return []
        finally:
            conn.close()


# 全局单例
_relationship_state_resolver_singleton: Optional[RelationshipStateResolver] = None


def get_relationship_state_resolver() -> RelationshipStateResolver:
    """获取 RelationshipStateResolver 单例。"""
    global _relationship_state_resolver_singleton
    if _relationship_state_resolver_singleton is None:
        _relationship_state_resolver_singleton = RelationshipStateResolver()
    return _relationship_state_resolver_singleton


__all__ = [
    "RelationshipVersionSelector",
    "RelationshipVersionResolver",
    "RelationshipStateResolver",
    "get_relationship_state_resolver",
]
