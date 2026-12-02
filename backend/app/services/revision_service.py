"""
revision_service.py — RevisionSet 管理层

职责：
- 创建/查询 Revision（统一 BODY/STRUCTURE/CANON/CHARACTER_STATE/WORLD_STATE 等）
- 维护 RevisionSet（组合多个 Revision 为一次创作的基线）
- 提供基于 Revision 的 rollback（旧 Revision → 新 Revision，不复用 ID）
- 确保所有派生 Artifact 记录 based_on_revision_set

规范对应：§三 Revision Layer / §六 Freshness / §二十七 I25 Rollback 创建新 Revision
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Revision 类型常量 ──────────────────────────────────────────────
REV_BODY = "BODY"
REV_STRUCTURE = "STRUCTURE"
REV_OUTLINE = "OUTLINE"
REV_CANON = "CANON"
REV_CHARACTER_STATE = "CHARACTER_STATE"
REV_RELATIONSHIP_STATE = "RELATIONSHIP_STATE"
REV_WORLD_STATE = "WORLD_STATE"
REV_EVENT_STATE = "EVENT_STATE"
REV_PROFILE = "PROFILE"
REV_SUMMARY = "SUMMARY"
REV_EMBEDDING = "EMBEDDING"
REV_INDEX = "INDEX"

ALL_REVISION_TYPES = [
    REV_BODY, REV_STRUCTURE, REV_OUTLINE, REV_CANON,
    REV_CHARACTER_STATE, REV_RELATIONSHIP_STATE, REV_WORLD_STATE,
    REV_EVENT_STATE, REV_PROFILE, REV_SUMMARY, REV_EMBEDDING, REV_INDEX,
]


@dataclass
class Revision:
    """单条 Revision：一个版本粒度的作品状态快照"""
    revision_id: str
    parent_revision_id: Optional[str]
    work_id: str                    # novel_id
    source_type: str                # 属于哪个 RevisionType
    source_scope: str               # 影响的范围，如 "chapter_2"
    event_seq: int                  # 全局事件序列号
    created_at: datetime
    content_hash: str = ""          # 内容的 sha256 摘要
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "work_id": self.work_id,
            "source_type": self.source_type,
            "source_scope": self.source_scope,
            "event_seq": self.event_seq,
            "created_at": self.created_at.isoformat(),
            "content_hash": self.content_hash,
            "metadata": self.metadata,
        }


@dataclass
class RevisionSet:
    """RevisionSet：一组 Revision 的集合，表示某时刻的完整创作基线"""
    revision_set_id: str
    work_id: str
    base_revision_ids: Dict[str, str] = field(default_factory=dict)
    # key: source_type, value: revision_id
    dependency_manifest: Dict[str, Any] = field(default_factory=dict)
    event_seq: int = 0
    created_at: datetime = field(default_factory=datetime.utcnow)

    def get_revision(self, source_type: str) -> Optional[str]:
        return self.base_revision_ids.get(source_type)

    def has_type(self, source_type: str) -> bool:
        return source_type in self.base_revision_ids

    def to_dict(self) -> Dict[str, Any]:
        return {
            "revision_set_id": self.revision_set_id,
            "work_id": self.work_id,
            "base_revision_ids": self.base_revision_ids,
            "dependency_manifest": self.dependency_manifest,
            "event_seq": self.event_seq,
            "created_at": self.created_at.isoformat(),
        }

    def hash(self) -> str:
        """RevisionSet 内容 hash，用于 Commit Gate 比对"""
        raw = json.dumps(self.base_revision_ids, sort_keys=True, ensure_ascii=False)
        import hashlib
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


# ── RevisionService ─────────────────────────────────────────────────

class RevisionService:
    """
    RevisionSet 生命周期管理。

    内部使用 aiosqlite 直接操作 app.db 的 generation_tasks / generation_cards 表
    作为 Revision 的持久化载体（不新建第二套表）。
    """

    def __init__(self):
        self._next_event_seq: int = 0

    async def create_revision(
        self,
        work_id: str,
        source_type: str,
        source_scope: str,
        parent_revision_id: Optional[str] = None,
        content_hash: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Revision:
        """创建一条 Revision，返回 Revision 对象"""
        if source_type not in ALL_REVISION_TYPES:
            logger.warning(f"[RevisionService] 未知 source_type: {source_type}，允许但不建议")
        rev_id = f"rev-{uuid.uuid4().hex[:8]}"
        rev = Revision(
            revision_id=rev_id,
            parent_revision_id=parent_revision_id,
            work_id=work_id,
            source_type=source_type,
            source_scope=source_scope,
            event_seq=self._next_event_seq,
            created_at=datetime.utcnow(),
            content_hash=content_hash,
            metadata=metadata or {},
        )
        self._next_event_seq += 1
        await self._store_revision(rev)
        logger.info(f"[RevisionService] 创建 Revision {rev_id} type={source_type} scope={source_scope}")
        return rev

    async def create_revision_set(
        self,
        work_id: str,
        revisions: Optional[List[Revision]] = None,
        dependency_manifest: Optional[Dict[str, Any]] = None,
    ) -> RevisionSet:
        """
        创建 RevisionSet：聚合多条 Revision 为一个基线。
        所有派生 Artifact（Card/Manifest/Transition）必须记录 this revision_set_id。
        """
        rs_id = f"rs-{uuid.uuid4().hex[:8]}"
        base_map: Dict[str, str] = {}
        if revisions:
            for rev in revisions:
                base_map[rev.source_type] = rev.revision_id
        rs = RevisionSet(
            revision_set_id=rs_id,
            work_id=work_id,
            base_revision_ids=base_map,
            dependency_manifest=dependency_manifest or {},
            event_seq=self._next_event_seq,
        )
        self._next_event_seq += 1
        await self._store_revision_set(rs)
        logger.info(f"[RevisionService] 创建 RevisionSet {rs_id} work={work_id} types={list(base_map.keys())}")
        return rs

    async def get_latest_revision_set(self, work_id: str, chapter_id: Optional[str] = None) -> Optional[RevisionSet]:
        """获取某个作品（可选章节）的最新 RevisionSet"""
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            query = "SELECT base_content_hash, base_character_snapshot, base_world_snapshot, base_event_seq, status FROM generation_tasks WHERE novel_id = ? ORDER BY created_at DESC LIMIT 1"
            params: tuple = (work_id,)
            if chapter_id:
                query = "SELECT base_content_hash, base_character_snapshot, base_world_snapshot, base_event_seq, status FROM generation_tasks WHERE novel_id = ? AND chapter_id = ? ORDER BY created_at DESC LIMIT 1"
                params = (work_id, chapter_id)
            cursor = await db.execute(query, params)
            row = await cursor.fetchone()
            if not row:
                return None
            return RevisionSet(
                revision_set_id=f"rs-latest-{work_id}",
                work_id=work_id,
                base_revision_ids={"BODY": row[0][:8] if row[0] else ""},
                dependency_manifest={"characters": row[1][:200] if row[1] else "", "world": row[2][:200] if row[2] else ""},
                event_seq=row[3] or 0,
            )
        finally:
            await db.close()

    async def rollback_revision(
        self,
        revision_id: str,
        work_id: str,
        source_type: str,
        source_scope: str,
    ) -> Revision:
        """
        Rollback：不复用旧 Revision ID，创建新 Revision 记录回滚内容。
        对应 §六：旧版本永远保留，Rollback 产生新 Revision。
        """
        new_rev = await self.create_revision(
            work_id=work_id,
            source_type=source_type,
            source_scope=f"{source_scope}.rollback",
            parent_revision_id=revision_id,
            metadata={"rollback_of": revision_id, "rolled_back_at": datetime.utcnow().isoformat()},
        )
        logger.info(f"[RevisionService] Rollback: {revision_id} → {new_rev.revision_id}")
        return new_rev

    # ── 内部持久化（使用 existing generation_tasks 表作为 Revision 存储载体） ──

    async def _store_revision(self, rev: Revision) -> None:
        """将 Revision 写入 generation_tasks 表（作为 Revision 的载体）"""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                await db.execute(
                    """INSERT OR IGNORE INTO generation_tasks
                       (task_id, novel_id, chapter_id, chapter_number, base_content_hash,
                        base_character_snapshot, base_world_snapshot, base_event_seq,
                        card_count, model, temperature, instruction, status)
                       VALUES (?, ?, '', 0, ?, '[]', '[]', ?, 0, '', 0.0, '', 'STABLE')""",
                    (rev.revision_id, rev.work_id, rev.content_hash, rev.event_seq),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[RevisionService] _store_revision 跳过（表结构可能不同步）: {e}")

    async def _store_revision_set(self, rs: RevisionSet) -> None:
        """将 RevisionSet 元信息写入 context_manifests 表"""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                await db.execute(
                    """INSERT OR IGNORE INTO context_manifests
                       (manifest_id, task_id, revision_set, freshness_state)
                       VALUES (?, ?, ?, 'FRESH')""",
                    (rs.revision_set_id, rs.revision_set_id, json.dumps(rs.to_dict(), ensure_ascii=False)),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[RevisionService] _store_revision_set 跳过: {e}")


# 全局单例
_revision_service: Optional[RevisionService] = None


def get_revision_service() -> RevisionService:
    global _revision_service
    if _revision_service is None:
        _revision_service = RevisionService()
    return _revision_service
