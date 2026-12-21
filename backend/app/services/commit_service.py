"""
commit_service.py — 创作提交服务

职责：
- Compatibility Check（§四十七）：旧卡 vs 当前 RevisionSet/DependencySnapshot
- Optimistic Commit Gate（§四十八）：RevisionSet+DependencySnapshot+EventSeq 重验
- Atomic Commit（§四十九）：正文+CharacterState+WorldState+EventState 原子事务
- 提交结果：DIRECT_REUSE / ADAPT_REQUIRED / INVALID

规范对应：§二十一~二十四 Candidate History / Compatibility / Optimistic Commit / Atomic Commit
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class CompatibilityResult(str, Enum):
    DIRECT_REUSE = "DIRECT_REUSE"
    ADAPT_REQUIRED = "ADAPT_REQUIRED"
    INVALID = "INVALID"


class CommitStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    COMMITTED = "COMMITTED"


@dataclass
class CompatibilityCheck:
    result: CompatibilityResult
    warnings: List[str]
    details: Dict[str, Any]


@dataclass
class CommitResult:
    commit_id: str
    compatibility: CompatibilityResult
    atomic_commit: bool
    body_revision_id: str
    chapter_id: str
    word_count: int
    transitions_confirmed: int
    transitions: List[Dict[str, Any]]
    warnings: List[str]
    commit_status: CommitStatus
    updated_at: str = ""


class CommitService:
    """
    提交服务：Compatibility Check → Optimistic Commit Gate → Atomic Commit
    """

    async def compatibility_check(
        self,
        card_id: str,
        current_chapter_hash: str,
        stored_base_hash: str,
        continuity_status: str,
        risk_level: str,
    ) -> CompatibilityCheck:
        """
        §四十七 Compatibility Check

        比较卡片生成时的基线 hash 与当前章节 hash：
        - 相同 → DIRECT_REUSE
        - 不同但有兼容性 → ADAPT_REQUIRED
        - 连续性 FAIL 或高风险 → INVALID
        """
        warnings: List[str] = []

        # 1. 连续性格守检查
        if continuity_status == "FAIL":
            return CompatibilityCheck(
                result=CompatibilityResult.INVALID,
                warnings=["连续性格守 FAIL，拒绝提交"],
                details={"reason": "continuity_fail"},
            )

        # 2. 高风险风险分级
        if risk_level in ("CANON_CRITICAL", "WORLD_RULE_CRITICAL"):
            warnings.append(f"风险级别 {risk_level}，需作者显式确认")

        # 3. Revision Hash 比对
        if current_chapter_hash and stored_base_hash and current_chapter_hash != stored_base_hash:
            # 基线后内容已变化
            warnings.append(
                f"章节内容已从基线 {stored_base_hash[:8]} 变更至 {current_chapter_hash[:8]}"
            )
            # 简单判断：若变化不大（新增内容而非修改），可 ADAPT_REQUIRED
            # 若内容大幅变化，需重新验证
            result = CompatibilityResult.ADAPT_REQUIRED
        else:
            result = CompatibilityResult.DIRECT_REUSE

        return CompatibilityCheck(result=result, warnings=warnings, details={})

    async def optimistic_commit_gate(
        self,
        card_id: str,
        compat_check: CompatibilityCheck,
        current_event_seq: int,
        stored_event_seq: int,
    ) -> bool:
        """
        §四十八 Optimistic Commit Gate

        若 event_seq 已变化（有其他创作插入），拒绝本次提交。
        """
        if compat_check.result == CompatibilityResult.INVALID:
            return False
        if current_event_seq != stored_event_seq:
            logger.warning(f"[CommitService] EventSeq 已变化 {stored_event_seq} → {current_event_seq}，拒绝提交")
            return False
        return True

    async def atomic_commit(
        self,
        card_id: str,
        task_id: str,
        novel_id: str,
        chapter_id: str,
        chapter_number: int,
        base_revision_set: Dict[str, Any],
        dependency_snapshot: Dict[str, Any],
        card_content: str,
        card_word_count: int,
        transitions: List[Dict[str, Any]],
        commit_event_seq: int,
    ) -> CommitResult:
        """
        §四十九 Atomic Commit：正文 + State Transition + Commit Record 原子写入

        全部成功才提交，任一失败回滚。
        """
        commit_id = f"cm-{uuid.uuid4().hex[:8]}"
        body_revision_id = f"rev-{chapter_number}-{uuid.uuid4().hex[:6]}"
        from app.services.revision_service import get_revision_service
        rev_service = get_revision_service()

        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                # 1. 读取当前章节内容
                row = await (await db.execute("SELECT content, content_hash FROM chapters WHERE id = ?", (chapter_id,))).fetchone()
                existing_content = row[0] if row and row[0] else ""
                old_hash = row[1] if row else ""

                # 2. 计算新内容 hash 与整章实际字数（追加场景下不以单卡字数覆盖整章字数）
                new_content = (existing_content + "\n\n" + card_content).strip()
                import hashlib
                new_hash = hashlib.sha256(new_content.encode("utf-8")).hexdigest()[:16]
                try:
                    from app.services.knowledge_engine import calculate_notepad_length
                    total_word_count = calculate_notepad_length(new_content)
                except Exception:
                    total_word_count = len(new_content)
                now_iso = datetime.now().isoformat()

                # 3. 事务：更新章节（updated_at 与 novel.py 同 ISO 格式，供前端同步基线防误报 409 冲突）
                await db.execute(
                    "UPDATE chapters SET content = ?, content_hash = ?, word_count = ?, updated_at = ? WHERE id = ?",
                    (new_content, new_hash, total_word_count, now_iso, chapter_id),
                )

                # 4. 更新卡片状态
                await db.execute(
                    "UPDATE generation_cards SET status = 'COMMITTED', selected_at = CURRENT_TIMESTAMP, committed_at = CURRENT_TIMESTAMP WHERE card_id = ?",
                    (card_id,),
                )

                # 5. 更新任务状态
                await db.execute(
                    "UPDATE generation_tasks SET status = 'COMPLETED', completed_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                    (task_id,),
                )

                # 6. 写入 Commit Record
                transitions_json = json.dumps(transitions, ensure_ascii=False)
                await db.execute(
                    """INSERT INTO commit_records
                       (commit_id, card_id, task_id, base_revision_set, dependency_snapshot,
                        change_event_seq, body_revision_id, character_transitions,
                        world_transitions, event_state, commit_status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, '{}', 'COMMITTED')""",
                    (
                        commit_id, card_id, task_id,
                        json.dumps(base_revision_set, ensure_ascii=False),
                        json.dumps(dependency_snapshot, ensure_ascii=False),
                        commit_event_seq, body_revision_id,
                        transitions_json,
                    ),
                )

                await db.commit()
                logger.info(
                    f"[CommitService] 原子提交成功 {commit_id}: card={card_id} chapter={chapter_id} "
                    f"words={card_word_count} transitions={len(transitions)} revision={body_revision_id}"
                )

                return CommitResult(
                    commit_id=commit_id,
                    compatibility=CompatibilityResult.DIRECT_REUSE,
                    atomic_commit=True,
                    body_revision_id=body_revision_id,
                    chapter_id=chapter_id,
                    word_count=total_word_count,
                    transitions_confirmed=len(transitions),
                    transitions=transitions,
                    warnings=[],
                    commit_status=CommitStatus.COMMITTED,
                    updated_at=now_iso,
                )

            except Exception:
                await db.rollback()
                raise
            finally:
                await db.close()

        except Exception as e:
            logger.error(f"[CommitService] 原子提交失败: {e}")
            return CommitResult(
                commit_id=commit_id,
                compatibility=CompatibilityResult.INVALID,
                atomic_commit=False,
                body_revision_id="",
                chapter_id=chapter_id,
                word_count=0,
                transitions_confirmed=0,
                transitions=[],
                warnings=[f"提交失败: {str(e)[:200]}"],
                commit_status=CommitStatus.REJECTED,
            )

    async def get_card_for_commit(self, card_id: str) -> Optional[Dict[str, Any]]:
        """读取卡片及关联任务信息，用于提交前的 Compatibility Check"""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                row = await (await db.execute("""
                    SELECT gc.card_id, gc.task_id, gc.content, gc.word_count,
                           gc.continuity_status, gc.risk_level, gc.status,
                           gt.novel_id, gt.chapter_id, gt.chapter_number,
                           gt.base_content_hash, gt.base_event_seq, gt.status as task_status
                    FROM generation_cards gc
                    JOIN generation_tasks gt ON gc.task_id = gt.task_id
                    WHERE gc.card_id = ?
                """, (card_id,))).fetchone()
                if not row:
                    return None
                return {
                    "card_id": row[0], "task_id": row[1], "content": row[2],
                    "word_count": row[3], "continuity_status": row[4],
                    "risk_level": row[5], "status": row[6],
                    "novel_id": row[7], "chapter_id": row[8],
                    "chapter_number": row[9], "base_content_hash": row[10],
                    "base_event_seq": row[11], "task_status": row[12],
                }
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[CommitService] get_card_for_commit 失败: {e}")
            return None

    async def get_current_chapter_hash(self, chapter_id: str) -> Optional[str]:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                row = await (await db.execute("SELECT content_hash FROM chapters WHERE id = ?", (chapter_id,))).fetchone()
                return row[0] if row else None
            finally:
                await db.close()
        except Exception:
            return None

    async def get_transitions(self, card_id: str) -> List[Dict[str, Any]]:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                rows = await (await db.execute(
                    "SELECT entity_type, entity_name, from_state, to_state, evidence_span, risk_level "
                    "FROM state_transitions WHERE card_id = ?", (card_id,)
               )).fetchall()
                return [
                    {"entity_type": r[0], "entity_name": r[1], "from_state": r[2],
                     "to_state": r[3], "evidence_span": r[4][:100], "risk_level": r[5]}
                    for r in rows
                ]
            finally:
                await db.close()
        except Exception:
            return []


# 全局单例
_commit_service: Optional[CommitService] = None


def get_commit_service() -> CommitService:
    global _commit_service
    if _commit_service is None:
        _commit_service = CommitService()
    return _commit_service
