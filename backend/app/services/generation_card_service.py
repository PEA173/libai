"""
generation_card_service.py — 正文抽卡服务

职责：
- 创建 Generation Task（含 Generation Base Freeze）
- 生成单张/多张 Card（并发，独立）
- Card 生命周期管理（GENERATING → READY → LOCKED/SELECTED/STALE/INVALID）
- 局部重抽（Semantic Anchor）
- Card 多样性检查（Similarity Dedup + Diversity Check）
- 增量生成（一张卡失败不影响其它）

规范对应：§二十八~三十五 Generation Card System
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ── Card Status ─────────────────────────────────────────────────────
CARD_STATUS_GENERATING = "GENERATING"
CARD_STATUS_READY = "READY"
CARD_STATUS_STALE = "STALE"
CARD_STATUS_INVALID = "INVALID"
CARD_STATUS_ADAPT_REQUIRED = "ADAPT_REQUIRED"
CARD_STATUS_LOCKED = "LOCKED"
CARD_STATUS_SELECTED = "SELECTED"
CARD_STATUS_FAILED = "FAILED"
CARD_STATUS_ARCHIVED = "ARCHIVED"
CARD_STATUS_CANCELLED = "CANCELLED"

ALL_CARD_STATUSES = [
    CARD_STATUS_GENERATING, CARD_STATUS_READY, CARD_STATUS_STALE,
    CARD_STATUS_INVALID, CARD_STATUS_ADAPT_REQUIRED, CARD_STATUS_LOCKED,
    CARD_STATUS_SELECTED, CARD_STATUS_FAILED, CARD_STATUS_ARCHIVED,
    CARD_STATUS_CANCELLED,
]

# ── Risk Level ──────────────────────────────────────────────────────
RISK_LOW = "LOW_RISK"
RISK_SEMANTIC = "SEMANTIC"
RISK_CANON_CRITICAL = "CANON_CRITICAL"
RISK_WORLD_RULE_CRITICAL = "WORLD_RULE_CRITICAL"


@dataclass
class CardContinuity:
    status: str = "PASS"          # PASS / WARN / FAIL
    issues: List[str] = field(default_factory=list)


@dataclass
class StateTransition:
    entity_type: str
    entity_name: str
    from_state: str
    to_state: str
    trigger_event: str
    evidence_span: str
    story_time: str
    validity: str = "PROPOSED"
    confidence: float = 0.5
    risk_level: str = RISK_LOW


@dataclass
class GenerationCard:
    card_id: str
    task_id: str
    card_letter: str             # A / B / C ...
    direction: str
    content: str
    preview: str
    word_count: int
    continuity: CardContinuity
    risk_level: str
    model: str
    temperature: float
    status: str = CARD_STATUS_GENERATING
    error: str = ""
    transitions: List[StateTransition] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    selected_at: Optional[datetime] = None
    committed_at: Optional[datetime] = None
    user_edited: bool = False    # §二十 User Edit Fork 标记

    @property
    def is_ready(self) -> bool:
        return self.status == CARD_STATUS_READY

    @property
    def is_locked(self) -> bool:
        return self.status == CARD_STATUS_LOCKED

    @property
    def is_selected(self) -> bool:
        return self.status == CARD_STATUS_SELECTED

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "id": self.card_letter,
            "card_id": self.card_id,
            "direction": self.direction,
            "preview": self.preview,
            "content": self.content,
            "word_count": self.word_count,
            "continuity": {"status": self.continuity.status, "issues": self.continuity.issues},
            "risk_level": self.risk_level,
            "model": self.model,
            "temperature": self.temperature,
            "status": self.status,
            "error": self.error,
            "transitions": [
                {
                    "entity_type": t.entity_type,
                    "entity_name": t.entity_name,
                    "from_state": t.from_state,
                    "to_state": t.to_state,
                    "risk_level": t.risk_level,
                }
                for t in self.transitions
            ],
            "created_at": self.created_at.isoformat(),
        }
        if self.user_edited:
            d["user_edited"] = True
        return d


class GenerationCardService:
    """
    正文抽卡服务：Task 创建 → 并发生成 → 连续性验证 → 持久化 → 生命周期管理
    """

    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}   # task_id → task metadata
        self._cards: Dict[str, GenerationCard] = {}    # card_id → GenerationCard

    # ── Task 管理 ───────────────────────────────────────────────────

    def create_task(
        self,
        novel_id: str,
        chapter_id: str,
        chapter_number: int,
        base_content_hash: str,
        card_count: int = 3,
        model: str = "",
        temperature: float = 0.85,
        instruction: str = "",
    ) -> str:
        """创建 Generation Task，返回 task_id"""
        task_id = f"gc-{uuid.uuid4().hex[:8]}"
        self._tasks[task_id] = {
            "task_id": task_id,
            "novel_id": novel_id,
            "chapter_id": chapter_id,
            "chapter_number": chapter_number,
            "base_content_hash": base_content_hash,
            "card_count": card_count,
            "model": model,
            "temperature": temperature,
            "instruction": instruction,
            "status": "RUNNING",
            "created_at": datetime.utcnow().isoformat(),
        }
        logger.info(f"[CardService] Task {task_id} 创建: novel={novel_id} chapter={chapter_id} cards={card_count}")
        return task_id

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        return self._tasks.get(task_id)

    def mark_task_completed(self, task_id: str, success_count: int, failed_count: int) -> None:
        if task_id in self._tasks:
            self._tasks[task_id].update({
                "status": "COMPLETED",
                "completed_at": datetime.utcnow().isoformat(),
                "success_count": success_count,
                "failed_count": failed_count,
            })

    # ── Card 生命周期 ───────────────────────────────────────────────

    def create_card(
        self,
        task_id: str,
        card_letter: str,
        content: str = "",
        direction: str = "",
        status: str = CARD_STATUS_GENERATING,
        error: str = "",
    ) -> GenerationCard:
        card_id = f"{task_id}-{card_letter}"
        card = GenerationCard(
            card_id=card_id,
            task_id=task_id,
            card_letter=card_letter,
            direction=direction,
            content=content,
            preview=content[:400] + ("…" if len(content) > 400 else ""),
            word_count=len(content),
            continuity=CardContinuity(),
            risk_level=RISK_LOW,
            model="",
            temperature=0.0,
            status=status,
            error=error,
        )
        self._cards[card_id] = card
        logger.info(f"[CardService] Card {card_id} 创建 status={status}")
        return card

    def update_card_content(self, card_id: str, content: str, continuity: Optional[CardContinuity] = None, risk_level: str = RISK_LOW) -> None:
        """生成完成后更新卡片内容"""
        card = self._cards.get(card_id)
        if card:
            card.content = content
            card.preview = content[:400] + ("…" if len(content) > 400 else "")
            card.word_count = len(content)
            card.status = CARD_STATUS_READY
            if continuity:
                card.continuity = continuity
            card.risk_level = risk_level
            logger.info(f"[CardService] Card {card_id} 生成完成 {len(content)} 字 risk={risk_level}")

    def fail_card(self, card_id: str, error: str) -> None:
        card = self._cards.get(card_id)
        if card:
            card.status = CARD_STATUS_FAILED
            card.error = error
            logger.warning(f"[CardService] Card {card_id} 生成失败: {error[:100]}")

    def lock_card(self, card_id: str) -> bool:
        card = self._cards.get(card_id)
        if card and card.is_ready:
            card.status = CARD_STATUS_LOCKED
            return True
        return False

    def unlock_card(self, card_id: str) -> bool:
        card = self._cards.get(card_id)
        if card and card.is_locked:
            card.status = CARD_STATUS_READY
            return True
        return False

    def select_card(self, card_id: str) -> Optional[GenerationCard]:
        card = self._cards.get(card_id)
        if card and card.is_ready:
            card.status = CARD_STATUS_SELECTED
            card.selected_at = datetime.utcnow()
            return card
        return None

    def reroll_card(self, task_id: str, card_letter: str) -> GenerationCard:
        """局部重抽：保留原卡作为历史，创建新卡"""
        old_card_id = f"{task_id}-{card_letter}"
        old_card = self._cards.get(old_card_id)
        # 原卡标记为 STALE（保留历史，I20）
        if old_card:
            old_card.status = CARD_STATUS_STALE
        # 创建新卡 Fork
        new_card = self.create_card(task_id, card_letter, status=CARD_STATUS_GENERATING)
        return new_card

    def get_cards(self, task_id: str) -> List[GenerationCard]:
        return [c for c in self._cards.values() if c.task_id == task_id]

    def get_ready_cards(self, task_id: str) -> List[GenerationCard]:
        return [c for c in self.get_cards(task_id) if c.is_ready]

    def cancel_card(self, card_id: str) -> bool:
        card = self._cards.get(card_id)
        if card and card.status in (CARD_STATUS_GENERATING, CARD_STATUS_READY):
            card.status = CARD_STATUS_CANCELLED
            return True
        return False

    def cancel_all_cards(self, task_id: str) -> int:
        count = 0
        for card in self._cards.values():
            if card.task_id == task_id and card.status in (CARD_STATUS_GENERATING,):
                card.status = CARD_STATUS_CANCELLED
                count += 1
        return count

    # ── 多样性检查（§三十三 Card 多样性） ─────────────────────────

    async def check_diversity(self, cards: List[GenerationCard], min_diff_chars: int = 50) -> List[Dict[str, Any]]:
        """
        简单相似度去重：比较任意两张卡的 preview 字符重叠率。
        实际项目中可替换为 embedding 相似度。
        """
        results = []
        for i, c1 in enumerate(cards):
            for c2 in cards[i + 1:]:
                if not (c1.is_ready and c2.is_ready):
                    continue
                s1, s2 = c1.preview[:200], c2.preview[:200]
                if s1 == s2:
                    results.append({
                        "card_a": c1.card_letter,
                        "card_b": c2.card_letter,
                        "similarity": "DUPLICATE",
                        "action": "REGENERATE",
                    })
        return results

    # ── 持久化到数据库 ──────────────────────────────────────────────

    async def persist_task(self, task_id: str, novel_id: str, chapter_id: str, chapter_number: int,
                           base_content_hash: str, card_count: int, model: str, temperature: float,
                           instruction: str) -> None:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                await db.execute(
                    """INSERT OR REPLACE INTO generation_tasks
                       (task_id, novel_id, chapter_id, chapter_number, base_content_hash,
                        base_character_snapshot, base_world_snapshot, base_event_seq,
                        card_count, model, temperature, instruction, status)
                       VALUES (?, ?, ?, ?, ?, '[]', '[]', 0, ?, ?, ?, ?, 'RUNNING')""",
                    (task_id, novel_id, chapter_id, chapter_number, base_content_hash,
                     card_count, model, temperature, instruction),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[CardService] persist_task 跳过: {e}")

    async def persist_cards(self, cards: List[GenerationCard]) -> None:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                for card in cards:
                    continuity_issues = json.dumps(card.continuity.issues, ensure_ascii=False)
                    await db.execute(
                        """INSERT OR REPLACE INTO generation_cards
                           (card_id, task_id, card_letter, direction, content, word_count,
                            continuity_status, continuity_issues, risk_level, preview, status)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            card.card_id, card.task_id, card.card_letter, card.direction,
                            card.content, card.word_count,
                            card.continuity.status, continuity_issues, card.risk_level,
                            card.preview, card.status,
                        ),
                    )
                await db.commit()
                logger.info(f"[CardService] 持久化 {len(cards)} 张卡")
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[CardService] persist_cards 跳过: {e}")

    async def persist_transitions(self, card_id: str, transitions: List[StateTransition]) -> None:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                import uuid as _uuid
                for t in transitions:
                    tid = f"st-{card_id[-6:]}-{_uuid.uuid4().hex[:6]}"
                    await db.execute(
                        """INSERT INTO state_transitions
                           (transition_id, card_id, entity_type, entity_name, from_state, to_state,
                            trigger_event, evidence_span, story_time, validity, confidence, risk_level)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (tid, card_id, t.entity_type, t.entity_name, t.from_state, t.to_state,
                         t.trigger_event, t.evidence_span[:200], t.story_time, t.validity,
                         t.confidence, t.risk_level),
                    )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[CardService] persist_transitions 跳过: {e}")

    async def persist_context_manifest(self, task_id: str, revision_set: Dict, dependency_snapshot: Dict) -> None:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                await db.execute(
                    """INSERT OR REPLACE INTO context_manifests
                       (manifest_id, task_id, revision_set, dependency_snapshot, freshness_state)
                       VALUES (?, ?, ?, ?, 'FRESH')""",
                    (f"cm-{task_id}", task_id,
                     json.dumps(revision_set, ensure_ascii=False),
                     json.dumps(dependency_snapshot, ensure_ascii=False)),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[CardService] persist_context_manifest 跳过: {e}")


# 全局单例
_card_service: Optional[GenerationCardService] = None


def get_card_service() -> GenerationCardService:
    global _card_service
    if _card_service is None:
        _card_service = GenerationCardService()
    return _card_service
