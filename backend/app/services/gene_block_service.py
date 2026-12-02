"""
基因积木服务 (Gene Block Service)

职责：
1. 从已解构的书籍中萃取特定特征为"基因积木"
2. 管理积木箱（增删查）
3. 槽位式拼装棋盘的组装与冲突检测
4. SQLite 持久化（novel_analysis_cache.extracted_genes）
"""

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from app.models.inspiration import (
    DIMENSION_FEATURES,
    SLOT_LABELS,
    SLOT_TYPES,
    AssemblyBoard,
    AssemblySlot,
    ConflictCheckResult,
    GeneBlock,
    MicroNarrativeGenes,
    MicroNarrativeGenesV2,
    WorldRulesGenes,
    ConflictGenes,
)

logger = logging.getLogger(__name__)

# 持久化标识：全局积木箱在 novel_analysis_cache 中的 novel_id
_PERSIST_NOVEL_ID = "__gene_block_box__"
_PERSIST_ANALYSIS_TYPE = "genes_extraction"

# feature_key -> dimension 的反向映射
_FEATURE_TO_DIMENSION: Dict[str, str] = {}
for dim, features in DIMENSION_FEATURES.items():
    for f in features:
        _FEATURE_TO_DIMENSION[f["key"]] = dim

# feature_key -> label 的反向映射
_FEATURE_TO_LABEL: Dict[str, str] = {}
for dim, features in DIMENSION_FEATURES.items():
    for f in features:
        _FEATURE_TO_LABEL[f["key"]] = f["label"]


def _get_feature_value(genes: MicroNarrativeGenes, feature_key: str) -> str:
    """从四维基因对象中提取特定特征的值"""
    mapping = {
        # persona 维度
        "drive_fear": genes.persona.drive_and_fear,
        "behavior_contrast": genes.persona.mask_and_contradiction,
        "moral_bandwidth": genes.persona.moral_bandwidth,
        "social_gravity": genes.persona.social_gravity,
        # dialogue 维度
        "power_dynamic": genes.dialogue.power_dynamic,
        "subtext_density": genes.dialogue.subtext_density,
        "tone_token": genes.dialogue.tone_token,
        # conflict 维度 (映射自 emotion)
        "deprivation": genes.emotion.deprivation_pace,
        "climax_trigger": genes.emotion.climax_trigger,
        "info_gap": genes.emotion.empathy_hook,  # 降级映射
        # action 维度
        "action_density": genes.action.action_density,
        "physics_hardness": genes.action.physics_hardness,
        "body_reflection": genes.action.body_language_reflection,
        # world_rules 维度 (V1 没有, 返回空)
        "power_mechanics": "",
        "social_class": "",
        "aesthetic_vibe": "",
    }
    return mapping.get(feature_key, "")


def _get_feature_value_v2(genes: MicroNarrativeGenesV2, feature_key: str) -> str:
    """从五维基因对象中提取特定特征的值"""
    mapping = {
        # world_rules
        "power_mechanics": genes.world_rules.power_mechanics,
        "social_class": genes.world_rules.social_class,
        "aesthetic_vibe": genes.world_rules.aesthetic_vibe,
        # persona
        "drive_fear": genes.persona.drive_and_fear,
        "behavior_contrast": genes.persona.mask_and_contradiction,
        "moral_bandwidth": genes.persona.moral_bandwidth,
        "social_gravity": genes.persona.social_gravity,
        # conflict
        "deprivation": genes.conflict.deprivation,
        "climax_trigger": genes.conflict.climax_trigger,
        "info_gap": genes.conflict.info_gap,
        # dialogue
        "power_dynamic": genes.dialogue.power_dynamic,
        "subtext_density": genes.dialogue.subtext_density,
        "tone_token": genes.dialogue.tone_token,
        # action
        "action_density": genes.action.action_density,
        "physics_hardness": genes.action.physics_hardness,
        "body_reflection": genes.action.body_language_reflection,
    }
    return mapping.get(feature_key, "")


class GeneBlockService:
    """基因积木服务"""

    def __init__(self):
        # 内存中的积木箱 (book_id -> list of GeneBlock)
        self._block_box: Dict[str, List[GeneBlock]] = {}
        # 全局积木索引 (block_id -> GeneBlock)
        self._block_index: Dict[str, GeneBlock] = {}
        # 当前拼装棋盘
        self._board = AssemblyBoard(
            slots={st: AssemblySlot(slot_type=st) for st in SLOT_TYPES}
        )
        self._loaded = False  # 是否已从 DB 加载

    # ===== SQLite 持久化 =====

    async def save_to_db(self) -> None:
        """将积木箱序列化写入 novel_analysis_cache.extracted_genes"""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                blocks_json = json.dumps(
                    [b.model_dump() for b in self._block_index.values()],
                    ensure_ascii=False,
                )
                box_meta = json.dumps(
                    {"block_box": {bid: [b.id for b in blks] for bid, blks in self._block_box.items()}},
                    ensure_ascii=False,
                )
                # 合并存储：extracted_genes 存积木列表 JSON，result_json 存箱结构元信息
                await db.execute(
                    """INSERT INTO novel_analysis_cache (novel_id, analysis_type, result_json, extracted_genes, updated_at)
                       VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                       ON CONFLICT(novel_id, analysis_type)
                       DO UPDATE SET extracted_genes=excluded.extracted_genes,
                                     result_json=excluded.result_json,
                                     updated_at=CURRENT_TIMESTAMP""",
                    (_PERSIST_NOVEL_ID, _PERSIST_ANALYSIS_TYPE, box_meta, blocks_json),
                )
                await db.commit()
                logger.debug(f"[GeneBlock] 持久化成功: {len(self._block_index)} 个积木")
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[GeneBlock] 持久化失败（不影响内存状态）: {e}")

    async def load_from_db(self) -> None:
        """从 novel_analysis_cache.extracted_genes 恢复积木箱"""
        if self._loaded:
            return
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                cursor = await db.execute(
                    "SELECT extracted_genes FROM novel_analysis_cache WHERE novel_id=? AND analysis_type=?",
                    (_PERSIST_NOVEL_ID, _PERSIST_ANALYSIS_TYPE),
                )
                row = await cursor.fetchone()
                if row and row[0]:
                    blocks_data = json.loads(row[0])
                    for bd in blocks_data:
                        block = GeneBlock(**bd)
                        self._block_index[block.id] = block
                        if block.source_book_id not in self._block_box:
                            self._block_box[block.source_book_id] = []
                        self._block_box[block.source_book_id].append(block)
                    logger.info(f"[GeneBlock] 从 DB 恢复 {len(self._block_index)} 个积木")
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[GeneBlock] 从 DB 加载失败（使用空箱）: {e}")
        self._loaded = True

    # ===== 基因萃取 =====

    def extract_blocks(
        self,
        book_id: str,
        book_name: str,
        genes: MicroNarrativeGenes,
        feature_keys: List[str],
    ) -> List[GeneBlock]:
        """
        从已解构的书籍中萃取指定特征为基因积木

        Args:
            book_id: 书籍ID
            book_name: 书名
            genes: 已解构的四维基因
            feature_keys: 要萃取的特征 key 列表

        Returns:
            生成的基因积木列表
        """
        blocks = []
        now = datetime.now(timezone.utc).isoformat()

        for fk in feature_keys:
            dimension = _FEATURE_TO_DIMENSION.get(fk, "unknown")
            label = _FEATURE_TO_LABEL.get(fk, fk)
            value = _get_feature_value(genes, fk)

            if not value:
                logger.info(f"[GeneBlock] 特征 {fk} 在 {book_name} 中为空，跳过")
                continue

            # 从 sample_texts 获取原著 Few-Shot 证据（L2 解构时填充）
            few_shot = genes.sample_texts.get(fk, "") if hasattr(genes, 'sample_texts') else ""

            block = GeneBlock(
                id=f"gb_{uuid.uuid4().hex[:12]}",
                source_book_id=book_id,
                source_book_name=book_name,
                dimension=dimension,
                feature_key=fk,
                feature_label=label,
                core_tag=value[:50] if len(value) > 50 else value,
                description=value,
                sample_text=few_shot[:500] if few_shot else "",
                created_at=now,
            )
            blocks.append(block)

        # 存入积木箱
        if book_id not in self._block_box:
            self._block_box[book_id] = []
        self._block_box[book_id].extend(blocks)
        for b in blocks:
            self._block_index[b.id] = b

        logger.info(f"[GeneBlock] 从 {book_name} 萃取了 {len(blocks)} 个积木")
        return blocks

    def extract_blocks_v2(
        self,
        book_id: str,
        book_name: str,
        genes: MicroNarrativeGenesV2,
        feature_keys: List[str],
    ) -> List[GeneBlock]:
        """从 V2 五维基因中萃取积木"""
        blocks = []
        now = datetime.now(timezone.utc).isoformat()

        for fk in feature_keys:
            dimension = _FEATURE_TO_DIMENSION.get(fk, "unknown")
            label = _FEATURE_TO_LABEL.get(fk, fk)
            value = _get_feature_value_v2(genes, fk)

            if not value:
                continue

            # 从 sample_texts 获取原著 Few-Shot 证据（L2 解构时填充）
            few_shot = genes.sample_texts.get(fk, "") if hasattr(genes, 'sample_texts') else ""

            block = GeneBlock(
                id=f"gb_{uuid.uuid4().hex[:12]}",
                source_book_id=book_id,
                source_book_name=book_name,
                dimension=dimension,
                feature_key=fk,
                feature_label=label,
                core_tag=value[:50] if len(value) > 50 else value,
                description=value,
                sample_text=few_shot[:500] if few_shot else "",
                created_at=now,
            )
            blocks.append(block)

        if book_id not in self._block_box:
            self._block_box[book_id] = []
        self._block_box[book_id].extend(blocks)
        for b in blocks:
            self._block_index[b.id] = b

        return blocks

    # ===== 积木箱管理 =====

    def get_all_blocks(self) -> List[GeneBlock]:
        """获取积木箱中所有积木"""
        return list(self._block_index.values())

    def get_blocks_by_dimension(self, dimension: str) -> List[GeneBlock]:
        """按维度获取积木"""
        return [b for b in self._block_index.values() if b.dimension == dimension]

    def get_block(self, block_id: str) -> Optional[GeneBlock]:
        """获取单个积木"""
        return self._block_index.get(block_id)

    def remove_block(self, block_id: str) -> bool:
        """移除积木"""
        block = self._block_index.pop(block_id, None)
        if block:
            book_blocks = self._block_box.get(block.source_book_id, [])
            self._block_box[block.source_book_id] = [
                b for b in book_blocks if b.id != block_id
            ]
            # 同时从棋盘中移除
            for slot in self._board.slots.values():
                if slot.block_id == block_id:
                    slot.block_id = None
                    slot.block = None
            return True
        return False

    def clear_box(self):
        """清空积木箱"""
        self._block_box.clear()
        self._block_index.clear()
        self._board = AssemblyBoard(
            slots={st: AssemblySlot(slot_type=st) for st in SLOT_TYPES}
        )

    @property
    def block_count(self) -> int:
        return len(self._block_index)

    @property
    def max_capacity(self) -> int:
        return 12

    # ===== 拼装棋盘 =====

    def assemble(self, assignments: Dict[str, Optional[str]]) -> AssemblyBoard:
        """
        将积木放入槽位

        Args:
            assignments: slot_type -> block_id (None 表示清空)

        Returns:
            更新后的棋盘
        """
        for slot_type, block_id in assignments.items():
            if slot_type not in self._board.slots:
                continue

            slot = self._board.slots[slot_type]
            if block_id is None:
                slot.block_id = None
                slot.block = None
            else:
                block = self._block_index.get(block_id)
                if block:
                    slot.block_id = block_id
                    slot.block = block
                else:
                    logger.warning(f"[Assembly] 积木 {block_id} 不存在")

        # 冲突检测
        self._board.conflict_warnings = self._check_conflicts()
        return self._board

    def get_board(self) -> AssemblyBoard:
        """获取当前棋盘"""
        return self._board

    def _check_conflicts(self) -> List[str]:
        """检测棋盘中的冲突"""
        warnings = []
        filled_slots = {
            st: s for st, s in self._board.slots.items() if s.block is not None
        }

        # 检查世界观与动作物理的兼容性
        world_slot = filled_slots.get("world_rules")
        combat_slot = filled_slots.get("combat_physics")
        if world_slot and combat_slot:
            world_desc = world_slot.block.description.lower()
            combat_desc = combat_slot.block.description.lower()
            # 简单的关键词冲突检测
            high_magic_keywords = ["高魔", "仙", "神", "灵力", "法术"]
            sci_fi_keywords = ["科技", "机甲", "星际", "赛博", "未来"]
            is_magic = any(k in world_desc for k in high_magic_keywords)
            is_scifi = any(k in combat_desc for k in sci_fi_keywords)
            if is_magic and is_scifi:
                warnings.append(
                    "检测到世界观（高魔体系）与战斗物理（科幻体系）存在跨度，"
                    "AI 将在生成时自动加入'降维/转译'算子进行衔接。"
                )

        # 检查两个主角人设槽位是否被同一本书的积木占据（冗余检测）
        protag = filled_slots.get("protagonist_persona")
        support = filled_slots.get("supporting_persona")
        if protag and support and protag.block.source_book_id == support.block.source_book_id:
            warnings.append(
                f"主角人设和配角人设来自同一本书「{protag.block.source_book_name}」，"
                "建议混搭不同来源以增加差异化。"
            )

        # 检查对话风格与冲突槽位的情绪一致性
        dialogue_slot = filled_slots.get("dialogue_style")
        conflict_slot = filled_slots.get("core_conflict")
        if dialogue_slot and conflict_slot:
            d_desc = dialogue_slot.block.description.lower()
            c_desc = conflict_slot.block.description.lower()
            warm_keywords = ["温馨", "甜蜜", "治愈", "轻松"]
            dark_keywords = ["暗黑", "冷酷", "血腥", "残酷"]
            is_warm = any(k in d_desc for k in warm_keywords)
            is_dark = any(k in c_desc for k in dark_keywords)
            if is_warm and is_dark:
                warnings.append(
                    "对话风格（温馨）与核心冲突（暗黑）存在情绪跨度，"
                    "建议确认这是有意为之的反差设计。"
                )

        return warnings

    def check_conflicts(self) -> ConflictCheckResult:
        """公开冲突检测接口"""
        warnings = self._check_conflicts()
        suggestions = []
        if warnings:
            suggestions.append("可尝试调整槽位分配，或添加过渡设定来弥合跨度。")
        return ConflictCheckResult(
            has_conflict=len(warnings) > 0,
            warnings=warnings,
            suggestions=suggestions,
        )

    def get_assembly_prompt(self) -> str:
        """
        将棋盘状态转化为 LLM Prompt 片段

        Returns:
            格式化的拼装指令文本
        """
        lines = ["请使用以下被指定的基因积木装配故事："]
        for slot_type in SLOT_TYPES:
            slot = self._board.slots.get(slot_type)
            if slot and slot.block:
                label = SLOT_LABELS.get(slot_type, slot_type)
                block = slot.block
                lines.append(
                    f"* 【{label}】必须使用：[{block.feature_label}] {block.description}"
                )
        return "\n".join(lines)


# ===== 单例 =====
_service: Optional[GeneBlockService] = None


def get_gene_block_service() -> GeneBlockService:
    global _service
    if _service is None:
        _service = GeneBlockService()
    return _service
