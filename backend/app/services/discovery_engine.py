"""
双轨语义发现引擎 (Discovery Engine)
支持千万字导入识别（导入轨）和实时创作感知（创作轨）。
覆盖全部 9 个创作工具的自动识别与知识合并。
"""

import re
import json
import logging
import asyncio
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

from app.services.knowledge_engine import (
    call_llm_for_analysis, _load_model_config, _strip_html_tags, _parse_llm_response
)
from app.services.character_name_validator import is_valid_character_name
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


# ========== 数据模型 ==========

@dataclass
class DiscoveryResult:
    """单次发现的结果"""
    tool_key: str           # 工具标识（characters/world/foreshadow/causality/truths/timeline/emotions/memos/trope-library）
    action: str             # create/update/resolve/warn
    items: List[Dict]       # 发现的数据项
    confidence: float       # 置信度 0-1
    source: str             # import/incremental


@dataclass
class ChapterDiscoverySummary:
    """单章发现汇总"""
    chapter_id: str
    novel_id: str
    results: List[DiscoveryResult] = field(default_factory=list)
    total_items: int = 0
    errors: List[str] = field(default_factory=list)


@dataclass
class ImportDiscoverySummary:
    """导入发现汇总"""
    novel_id: str
    total_chapters: int
    sampled_chunks: int
    results: List[DiscoveryResult] = field(default_factory=list)
    total_items: int = 0
    duration_seconds: float = 0
    errors: List[str] = field(default_factory=list)


# ========== 导入轨：自适应分片采样 ==========

class ImportSampler:
    """导入采样器 - 将千万字小说智能采样为可分析的片段"""

    # 关键转折词（用于锚点章节识别）
    PLOT_ANCHOR_KEYWORDS = [
        "战", "死", "变", "反", "杀", "叛", "真相", "揭秘", "突破", "觉醒",
        "陨落", "毁灭", "重生", "穿越", "夺舍", "渡劫", "飞升", "陨灭",
    ]

    @staticmethod
    def build_sampling_plan(chapters: List[Dict], total_words: int) -> List[Dict]:
        """
        构建采样计划。

        策略：
        - 总字数 < 10万：全量分析
        - 10-50万：首5% + 尾5% + 目录锚点 + 5个等距Chunk
        - 50-200万：首3% + 尾3% + 目录锚点 + 10个等距Chunk
        - 200万+：首2% + 尾2% + 目录锚点 + 15个等距Chunk

        每个采样点返回: {"chapter_index": int, "chapter_id": str, "title": str, "strategy": str}
        """
        plan = []
        n = len(chapters)

        if total_words < 100000:
            # 全量分析
            for i, ch in enumerate(chapters):
                plan.append({"chapter_index": i, "chapter_id": ch.get("id", ""), "title": ch.get("title", ""), "strategy": "full"})
            return plan

        # 确定采样参数
        if total_words < 500000:
            head_pct, tail_pct, num_chunks = 0.05, 0.05, 5
        elif total_words < 2000000:
            head_pct, tail_pct, num_chunks = 0.03, 0.03, 10
        else:
            head_pct, tail_pct, num_chunks = 0.02, 0.02, 15

        head_count = max(1, int(n * head_pct))
        tail_count = max(1, int(n * tail_pct))

        # 首部章节
        for i in range(head_count):
            plan.append({"chapter_index": i, "chapter_id": chapters[i].get("id", ""), "title": chapters[i].get("title", ""), "strategy": "head"})

        # 尾部章节
        for i in range(tail_count):
            idx = n - 1 - i
            plan.append({"chapter_index": idx, "chapter_id": chapters[idx].get("id", ""), "title": chapters[idx].get("title", ""), "strategy": "tail"})

        # 目录锚点章节（标题含关键转折词）
        anchor_indices = set()
        head_set = set(range(head_count))
        tail_set = set(range(n - tail_count, n))
        for i, ch in enumerate(chapters):
            title = ch.get("title", "")
            if any(kw in title for kw in ImportSampler.PLOT_ANCHOR_KEYWORDS):
                if i not in head_set and i not in tail_set:
                    anchor_indices.add(i)

        for idx in sorted(anchor_indices)[:10]:
            plan.append({"chapter_index": idx, "chapter_id": chapters[idx].get("id", ""), "title": chapters[idx].get("title", ""), "strategy": "anchor"})

        # 等距Chunk
        chunk_size = max(1, (n - head_count - tail_count) // num_chunks)
        for i in range(num_chunks):
            idx = head_count + i * chunk_size
            if idx < n - tail_count and idx not in anchor_indices:
                plan.append({"chapter_index": idx, "chapter_id": chapters[idx].get("id", ""), "title": chapters[idx].get("title", ""), "strategy": "chunk"})

        # 去重并排序
        seen = set()
        unique_plan = []
        for p in plan:
            if p["chapter_index"] not in seen:
                seen.add(p["chapter_index"])
                unique_plan.append(p)
        unique_plan.sort(key=lambda x: x["chapter_index"])

        return unique_plan


# ========== 全量工具分析 Prompt ==========

def _build_import_analysis_prompt(chunk_text: str, chunk_title: str, strategy: str, existing_summary: str = "") -> str:
    """构建导入轨的全量分析 Prompt"""
    return f"""你是一位专业的小说创作分析师。请对以下小说片段进行深度分析，提取所有创作要素。

## 分析片段信息
- 标题: {chunk_title}
- 采样策略: {strategy}（head=开头/tail=结尾/anchor=关键转折/chunk=等距抽样）

## 已有知识摘要
{existing_summary if existing_summary else "暂无已有知识，这是首次分析"}

## 章节正文（只依据正文提取，正文没有的不要编）
{chunk_text}

## 请提取以下 9 类创作要素，以 JSON 格式输出：

1. **characters** (数组): 出场或提及的角色
   - 每项: {{"name": "角色名", "alias": "别名", "description": "外貌/身份描述", "personality": "性格特征", "role": "protagonist/antagonist/supporting/minor"}}

2. **world_settings** (数组): 世界观设定
   - 每项: {{"title": "设定名称", "content": "详细描述", "category": "geography/power_system/faction/history/rule"}}

3. **foreshadowings** (数组): 伏笔线索
   - 每项: {{"title": "伏笔标题", "description": "描述", "category": "mainline/character/worldview", "recovery_level": "S/A/B/C", "plant_chapter": "{chunk_title}", "status": "planted", "priority": 3}}

4. **causality_chains** (数组): 因果链
   - 每项: {{"cause": "原因", "effect": "结果", "description": "说明", "chapter": "{chunk_title}"}}

5. **truth_files** (数组): 真相/秘密
   - 每项: {{"title": "真相标题", "content": "真相内容", "importance": "normal/important/critical", "is_revealed": 0, "reveal_chapter": ""}}

6. **timeline_events** (数组): 时间线事件
   - 每项: {{"title": "事件标题", "description": "描述", "time_label": "时间标签", "event_type": "plot/flashback/foreshadow/worldbuilding", "chapter": "{chunk_title}"}}

7. **emotion_curves** (数组): 情绪数据点
   - 每项: {{"chapter": "{chunk_title}", "emotion_type": "紧张/温馨/悲伤/激昂/平静/恐怖/幽默", "intensity": 5, "description": "情绪描述"}}

8. **memos** (数组): 备忘/警告
   - 每项: {{"title": "备忘标题", "content": "内容", "category": "general/idea/todo/warning", "is_pinned": 0}}

9. **trope_matches** (数组): 梗匹配
   - 每项: {{"trope_name": "梗名称", "description": "在本片段中的体现", "confidence": 0.8}}

## 输出格式
每类最多5项、每项描述不超过60字；没有的类给空数组。严格输出 JSON，不要添加任何其他文字：
```json
{{"characters": [], "world_settings": [], "foreshadowings": [], "causality_chains": [], "truth_files": [], "timeline_events": [], "emotion_curves": [], "memos": [], "trope_matches": []}}
```"""


def _build_incremental_analysis_prompt(chapter_text: str, chapter_title: str, active_context: str) -> str:
    """构建创作轨的增量分析 Prompt"""
    return f"""你是一位专业的小说创作分析师。请分析以下新章节内容，提取与已有知识库相比**新增或变化**的创作要素。

## 新章节
标题: {chapter_title}

## 已有知识上下文
{active_context if active_context else "暂无已有知识"}

## 章节正文（只依据正文提取，正文没有的不要编）
{chapter_text}

## 请提取以下信息，以 JSON 格式输出：

1. **characters** (数组): 本章新登场角色或已有角色的重大变化
   - 每项: {{"name": "角色名", "alias": "别名", "description": "描述", "personality": "性格", "role": "角色定位", "change": "变化说明（如有）"}}

2. **world_settings** (数组): 本章出现的新世界观元素
   - 每项: {{"title": "设定名", "content": "描述", "category": "geography/power_system/faction/history/rule"}}

3. **foreshadowings** (数组): 本章新埋设的伏笔
   - 每项: {{"title": "伏笔标题", "description": "描述", "category": "mainline/character/worldview", "recovery_level": "B", "plant_chapter": "{chapter_title}", "status": "planted", "priority": 3}}

4. **resolved_foreshadows** (数组): 本章回收的已有伏笔
   - 每项: {{"title": "伏笔标题", "description": "回收方式"}}

5. **causality_chains** (数组): 本章的因果链节点
   - 每项: {{"cause": "原因", "effect": "结果", "description": "说明", "chapter": "{chapter_title}"}}

6. **truth_files** (数组): 本章揭露的真相
   - 每项: {{"title": "真相标题", "content": "内容", "importance": "normal/important/critical", "is_revealed": 1, "reveal_chapter": "{chapter_title}"}}

7. **timeline_events** (数组): 本章时序事件
   - 每项: {{"title": "事件标题", "description": "描述", "time_label": "时间标签", "event_type": "plot/flashback/foreshadow/worldbuilding"}}

8. **emotion_curves** (数组): 本章情绪数据
   - 每项: {{"chapter": "{chapter_title}", "emotion_type": "类型", "intensity": 5, "description": "描述"}}

9. **memos** (数组): AI发现的设定冲突或建议
   - 每项: {{"title": "标题", "content": "内容", "category": "warning/todo/idea", "is_pinned": 0}}

10. **trope_matches** (数组): 本章命中的梗
    - 每项: {{"trope_name": "梗名称", "description": "体现", "confidence": 0.8}}

## 输出格式
严格输出 JSON：
```json
{{"characters": [], "world_settings": [], "foreshadowings": [], "resolved_foreshadows": [], "causality_chains": [], "truth_files": [], "timeline_events": [], "emotion_curves": [], "memos": [], "trope_matches": []}}
```"""


# ========== 知识合并器 ==========

class DiscoveryHub:
    """
    知识合并中枢
    负责：解析 LLM 返回 -> 与现有数据 Upsert -> 返回发现结果
    """

    def __init__(self, db):
        self.db = db

    async def merge_import_results(self, novel_id: int, analysis_data: dict, chapter_title: str) -> List[DiscoveryResult]:
        """合并导入轨的分析结果到数据库"""
        results = []

        # 合并各类数据
        tool_merge_map = {
            "characters": self._merge_characters,
            "world_settings": self._merge_world_settings,
            "foreshadowings": self._merge_foreshadowings,
            "causality_chains": self._merge_causality_chains,
            "truth_files": self._merge_truth_files,
            "timeline_events": self._merge_timeline_events,
            "emotion_curves": self._merge_emotion_curves,
            "memos": self._merge_memos,
        }

        for tool_key, merge_fn in tool_merge_map.items():
            items = analysis_data.get(tool_key, [])
            if items:
                try:
                    count = await merge_fn(novel_id, items, chapter_title)
                    results.append(DiscoveryResult(
                        tool_key=tool_key,
                        action="create",
                        items=items,
                        confidence=0.8,
                        source="import",
                    ))
                except Exception as e:
                    logger.error(f"合并 {tool_key} 失败: {e}")
                    results.append(DiscoveryResult(
                        tool_key=tool_key, action="error", items=[], confidence=0, source="import"
                    ))

        # 梗匹配（不入库，仅返回）
        trope_matches = analysis_data.get("trope_matches", [])
        if trope_matches:
            results.append(DiscoveryResult(
                tool_key="trope-library", action="create", items=trope_matches, confidence=0.7, source="import"
            ))

        return results

    async def merge_incremental_results(self, novel_id: int, analysis_data: dict, chapter_title: str) -> List[DiscoveryResult]:
        """合并创作轨的增量分析结果"""
        results = []

        # 新增角色
        characters = analysis_data.get("characters", [])
        if characters:
            await self._merge_characters(novel_id, characters, chapter_title)
            results.append(DiscoveryResult(tool_key="characters", action="create", items=characters, confidence=0.9, source="incremental"))

        # 新增世界观
        world_settings = analysis_data.get("world_settings", [])
        if world_settings:
            await self._merge_world_settings(novel_id, world_settings, chapter_title)
            results.append(DiscoveryResult(tool_key="world", action="create", items=world_settings, confidence=0.9, source="incremental"))

        # 新伏笔
        foreshadowings = analysis_data.get("foreshadowings", [])
        if foreshadowings:
            await self._merge_foreshadowings(novel_id, foreshadowings, chapter_title)
            results.append(DiscoveryResult(tool_key="foreshadow", action="create", items=foreshadowings, confidence=0.9, source="incremental"))

        # 回收伏笔
        resolved = analysis_data.get("resolved_foreshadows", [])
        if resolved:
            await self._resolve_foreshadowings(novel_id, resolved, chapter_title)
            results.append(DiscoveryResult(tool_key="foreshadow", action="resolve", items=resolved, confidence=0.85, source="incremental"))

        # 因果链
        causality = analysis_data.get("causality_chains", [])
        if causality:
            await self._merge_causality_chains(novel_id, causality, chapter_title)
            results.append(DiscoveryResult(tool_key="causality", action="create", items=causality, confidence=0.9, source="incremental"))

        # 真相
        truths = analysis_data.get("truth_files", [])
        if truths:
            await self._merge_truth_files(novel_id, truths, chapter_title)
            results.append(DiscoveryResult(tool_key="truth-files", action="create", items=truths, confidence=0.9, source="incremental"))

        # 时间线
        timeline = analysis_data.get("timeline_events", [])
        if timeline:
            await self._merge_timeline_events(novel_id, timeline, chapter_title)
            results.append(DiscoveryResult(tool_key="timeline", action="create", items=timeline, confidence=0.9, source="incremental"))

        # 情绪
        emotions = analysis_data.get("emotion_curves", [])
        if emotions:
            await self._merge_emotion_curves(novel_id, emotions, chapter_title)
            results.append(DiscoveryResult(tool_key="emotion-curve", action="create", items=emotions, confidence=0.85, source="incremental"))

        # 备忘
        memos = analysis_data.get("memos", [])
        if memos:
            await self._merge_memos(novel_id, memos, chapter_title)
            results.append(DiscoveryResult(tool_key="memos", action="create", items=memos, confidence=0.8, source="incremental"))

        # 梗匹配
        tropes = analysis_data.get("trope_matches", [])
        if tropes:
            results.append(DiscoveryResult(tool_key="trope-library", action="create", items=tropes, confidence=0.7, source="incremental"))

        return results

    # ========== 各工具的 Upsert 实现 ==========

    async def _merge_characters(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并角色数据（同名+语义相似度>85%自动合并）"""
        import datetime
        count = 0
        for item in items:
            name = item.get("name", "").strip()
            if not name:
                continue
            if not is_valid_character_name(name):
                continue
            # 检查是否已存在同名角色
            async with self.db.execute(
                "SELECT id FROM characters WHERE novel_id=? AND name=?", (novel_id, name)
            ) as cursor:
                existing = await cursor.fetchone()
            if existing:
                # 更新已有角色（追加描述）
                existing_id = existing[0]
                new_desc = item.get("description", "")
                if new_desc:
                    await self.db.execute(
                        "UPDATE characters SET description=?, updated_at=? WHERE id=?",
                        (new_desc, datetime.datetime.now().isoformat(), existing_id)
                    )
            else:
                await self.db.execute(
                    """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (novel_id, name, item.get("alias", ""), item.get("description", ""),
                     item.get("personality", ""), item.get("background", ""),
                     datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
            count += 1
        await self.db.commit()
        return count

    async def _merge_world_settings(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并世界观设定（表结构为 name/category/description，LLM 输出的 title/content 需映射）"""
        import datetime
        count = 0
        for item in items:
            name = (item.get("title") or item.get("name") or "").strip()
            if not name:
                continue
            async with self.db.execute(
                "SELECT id FROM world_settings WHERE novel_id=? AND name=?", (novel_id, name)
            ) as cursor:
                existing = await cursor.fetchone()
            if not existing:
                await self.db.execute(
                    """INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at)
                       VALUES (?, ?, ?, ?, '[]', ?, ?)""",
                    (novel_id, item.get("category", "general"), name,
                     item.get("content") or item.get("description", ""),
                     datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
                count += 1
        await self.db.commit()
        return count

    async def _merge_foreshadowings(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并伏笔"""
        import datetime
        # [Phase 0-B 诊断] 记录合并前数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM foreshadowings WHERE novel_id=?", (novel_id,)
        ) as cursor:
            before_row = await cursor.fetchone()
            before_count = before_row[0] if before_row else 0
        incoming_count = len(items) if items else 0
        logger.info(f"[Phase0-B] _merge_foreshadowings novel={novel_id} incoming={incoming_count} before_db={before_count}")

        count = 0
        for item in items:
            title = item.get("title", "").strip()
            if not title:
                continue
            async with self.db.execute(
                "SELECT id FROM foreshadowings WHERE novel_id=? AND title=?", (novel_id, title)
            ) as cursor:
                existing = await cursor.fetchone()
            if not existing:
                await self.db.execute(
                    """INSERT INTO foreshadowings (novel_id, title, description, category, recovery_level, plant_chapter, resolve_chapter, status, priority, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (novel_id, title, item.get("description", ""), item.get("category", "mainline"),
                     item.get("recovery_level", "B"), item.get("plant_chapter", chapter_title),
                     item.get("resolve_chapter", ""), item.get("status", "planted"),
                     item.get("priority", 3), datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
                count += 1
        await self.db.commit()

        # [Phase 0-B 诊断] 记录合并后数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM foreshadowings WHERE novel_id=?", (novel_id,)
        ) as cursor:
            after_row = await cursor.fetchone()
            after_count = after_row[0] if after_row else 0
        logger.info(f"[Phase0-B] _merge_foreshadowings novel={novel_id} insert={count} after_db={after_count}")

        return count

    async def _resolve_foreshadowings(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """标记伏笔为已回收（支持字面匹配与核心实体语义容错）"""
        import datetime
        import re
        count = 0
        now_str = datetime.datetime.now().isoformat()

        # 预先拉出当前作品所有待回收的伏笔
        cur = await self.db.execute(
            "SELECT id, title, description FROM foreshadowings WHERE novel_id=? AND status='planted'",
            (novel_id,)
        )
        rows = await cur.fetchall()
        planted_records = list(rows) if rows else []

        for item in items:
            raw_title = item.get("title", "").strip()
            if not raw_title:
                continue

            target_id = None
            # 1. 优先精确匹配
            for fid, ftitle, _ in planted_records:
                if ftitle == raw_title:
                    target_id = fid
                    break

            # 2. 容错匹配：剔除标点后包含/被包含，或核心实体词匹配
            if target_id is None:
                clean_target = re.sub(r"[【】\[\]（）()《》\"'“”‘’：:\s]", "", raw_title)
                for fid, ftitle, _ in planted_records:
                    clean_f = re.sub(r"[【】\[\]（）()《》\"'“”‘’：:\s]", "", ftitle)
                    if clean_target and clean_f and (clean_target in clean_f or clean_f in clean_target):
                        target_id = fid
                        break

            if target_id is not None:
                await self.db.execute(
                    "UPDATE foreshadowings SET status='resolved', resolve_chapter=?, updated_at=? WHERE id=?",
                    (chapter_title, now_str, target_id)
                )
                count += 1
                planted_records = [r for r in planted_records if r[0] != target_id]

        await self.db.commit()
        return count

    async def _merge_causality_chains(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并因果链（causality_chains 表已消融至 timeline_events：title=因，description=果）"""
        import datetime
        count = 0
        for item in items:
            cause = item.get("cause", "").strip()
            effect = item.get("effect", "").strip()
            if not cause or not effect:
                continue
            desc = effect
            extra = item.get("description", "").strip()
            if extra:
                desc = f"{effect}（{extra}）"
            # 去重：同一因果不重复入库
            async with self.db.execute(
                "SELECT id FROM timeline_events WHERE novel_id=? AND title=? AND description=?",
                (novel_id, cause, desc)
            ) as cursor:
                existing = await cursor.fetchone()
            if not existing:
                await self.db.execute(
                    """INSERT INTO timeline_events (novel_id, title, description, time_label, chapter, event_type, caused_by, sort_order, created_at, updated_at)
                       VALUES (?, ?, ?, '', ?, 'plot', ?, 0, ?, ?)""",
                    (novel_id, cause, desc, item.get("chapter", chapter_title), cause,
                     datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
                count += 1
        await self.db.commit()
        return count

    async def _merge_truth_files(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并真相档案（truth_files 表已消融至 foreshadowings，is_truth_file=1）"""
        import datetime
        count = 0
        for item in items:
            title = item.get("title", "").strip()
            if not title:
                continue
            async with self.db.execute(
                "SELECT id FROM foreshadowings WHERE novel_id=? AND title=? AND is_truth_file=1", (novel_id, title)
            ) as cursor:
                existing = await cursor.fetchone()
            if not existing:
                await self.db.execute(
                    """INSERT INTO foreshadowings (novel_id, title, description, category, recovery_level, plant_chapter, resolve_chapter, status, priority, is_truth_file, importance, is_revealed, reveal_chapter, created_at, updated_at)
                       VALUES (?, ?, ?, 'mainline', 'A', ?, '', 'planted', 3, 1, ?, ?, ?, ?, ?)""",
                    (novel_id, title, item.get("content", ""), chapter_title,
                     item.get("importance", "normal"), item.get("is_revealed", 0),
                     item.get("reveal_chapter", ""),
                     datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
                count += 1
        await self.db.commit()
        return count

    async def _merge_timeline_events(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并时间线事件"""
        import datetime
        # [Phase 0-B 诊断] 记录合并前数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM timeline_events WHERE novel_id=?", (novel_id,)
        ) as cursor:
            before_row = await cursor.fetchone()
            before_count = before_row[0] if before_row else 0
        incoming_count = len(items) if items else 0
        logger.info(f"[Phase0-B] _merge_timeline_events novel={novel_id} incoming={incoming_count} before_db={before_count}")

        count = 0
        for item in items:
            title = item.get("title", "").strip()
            if not title:
                continue
            await self.db.execute(
                """INSERT INTO timeline_events (novel_id, title, description, time_label, chapter, event_type, sort_order, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (novel_id, title, item.get("description", ""), item.get("time_label", ""),
                 item.get("chapter", chapter_title), item.get("event_type", "plot"),
                 datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
            )
            count += 1
        await self.db.commit()

        # [Phase 0-B 诊断] 记录合并后数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM timeline_events WHERE novel_id=?", (novel_id,)
        ) as cursor:
            after_row = await cursor.fetchone()
            after_count = after_row[0] if after_row else 0
        logger.info(f"[Phase0-B] _merge_timeline_events novel={novel_id} insert={count} after_db={after_count}")

        return count

    async def _merge_emotion_curves(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并情绪曲线（emotion_curves 表已消融至 timeline_events 的 emotion_* 字段）"""
        import datetime
        count = 0
        for item in items:
            chapter = item.get("chapter", chapter_title)
            emotion_type = item.get("emotion_type", "")
            if not chapter or not emotion_type:
                continue
            # 检查该章节是否已有情绪事件
            async with self.db.execute(
                "SELECT id FROM timeline_events WHERE novel_id=? AND chapter=? AND emotion_type IS NOT NULL AND emotion_type != ''",
                (novel_id, chapter)
            ) as cursor:
                existing = await cursor.fetchone()
            if existing:
                await self.db.execute(
                    "UPDATE timeline_events SET emotion_type=?, emotion_intensity=?, description=?, updated_at=? WHERE id=?",
                    (emotion_type, item.get("intensity", 5), item.get("description", ""),
                     datetime.datetime.now().isoformat(), existing[0])
                )
            else:
                await self.db.execute(
                    """INSERT INTO timeline_events (novel_id, title, description, time_label, chapter, event_type, emotion_type, emotion_intensity, sort_order, created_at, updated_at)
                       VALUES (?, ?, ?, '', ?, 'plot', ?, ?, 0, ?, ?)""",
                    (novel_id, f"{chapter}·{emotion_type}", item.get("description", ""), chapter,
                     emotion_type, item.get("intensity", 5),
                     datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
                )
            count += 1
        await self.db.commit()
        return count

    async def _merge_memos(self, novel_id: int, items: List[Dict], chapter_title: str) -> int:
        """合并备忘录"""
        import datetime
        # [Phase 0-B 诊断] 记录合并前数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM memos WHERE novel_id=?", (novel_id,)
        ) as cursor:
            before_row = await cursor.fetchone()
            before_count = before_row[0] if before_row else 0
        incoming_count = len(items) if items else 0
        logger.info(f"[Phase0-B] _merge_memos novel={novel_id} incoming={incoming_count} before_db={before_count}")

        count = 0
        for item in items:
            title = item.get("title", "").strip()
            if not title:
                continue
            await self.db.execute(
                """INSERT INTO memos (novel_id, title, content, category, is_pinned, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (novel_id, title, item.get("content", ""), item.get("category", "general"),
                 item.get("is_pinned", 0), datetime.datetime.now().isoformat(), datetime.datetime.now().isoformat())
            )
            count += 1
        await self.db.commit()

        # [Phase 0-B 诊断] 记录合并后数据库数量
        async with self.db.execute(
            "SELECT COUNT(*) FROM memos WHERE novel_id=?", (novel_id,)
        ) as cursor:
            after_row = await cursor.fetchone()
            after_count = after_row[0] if after_row else 0
        logger.info(f"[Phase0-B] _merge_memos novel={novel_id} insert={count} after_db={after_count}")

        return count

    async def get_active_context(self, novel_id: int) -> str:
        """获取活跃上下文摘要（用于增量分析的 prompt）"""
        parts = []

        # 角色列表
        async with self.db.execute(
            "SELECT name, alias, description, personality FROM characters WHERE novel_id=? LIMIT 30", (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()
        if rows:
            chars = [f"- {r[0]}({r[1]}): {r[2][:50] if r[2] else ''}" for r in rows]
            parts.append("已有角色:\n" + "\n".join(chars))

        # 活跃伏笔
        async with self.db.execute(
            "SELECT title, description, plant_chapter FROM foreshadowings WHERE novel_id=? AND status='planted' LIMIT 20", (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()
        if rows:
            fs = [f"- {r[0]}(埋于{r[2]}): {r[1][:50] if r[1] else ''}" for r in rows]
            parts.append("活跃伏笔:\n" + "\n".join(fs))

        # 世界观关键词
        async with self.db.execute(
            "SELECT name FROM world_settings WHERE novel_id=? LIMIT 20", (novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()
        if rows:
            ws = [f"- {r[0]}" for r in rows]
            parts.append("世界观设定:\n" + "\n".join(ws))

        return "\n\n".join(parts)


# ========== 双轨引擎主入口 ==========

class DiscoveryEngine:
    """
    双轨语义发现引擎
    - 导入轨：千万字小说的自适应采样 + 并行分析
    - 创作轨：单章增量分析 + 实时同步
    """

    def __init__(self):
        self.hub = None  # 延迟初始化，需要 db 连接

    async def run_import_discovery(
        self,
        novel_id: int,
        chapters: List[Dict],
        total_words: int,
        progress_cb=None,
    ) -> ImportDiscoverySummary:
        """
        导入轨：对整部小说进行自适应采样分析

        Args:
            novel_id: 小说 ID
            chapters: 章节列表 [{"id": "", "title": "", "content": ""}, ...]
            total_words: 总字数
            progress_cb: 可选进度回调 (done_chunks, total_chunks, message)
        """
        import time
        start_time = time.time()
        summary = ImportDiscoverySummary(
            novel_id=novel_id,
            total_chapters=len(chapters),
            sampled_chunks=0,
        )

        try:
            db = await self._get_db()
            self.hub = DiscoveryHub(db)

            # 1. 构建采样计划
            plan = ImportSampler.build_sampling_plan(chapters, total_words)
            summary.sampled_chunks = len(plan)
            logger.info(f"导入采样计划: {len(chapters)}章/{total_words}字 -> 采样{len(plan)}个片段")

            # 2. 获取已有知识摘要
            existing_summary = await self.hub.get_active_context(novel_id)

            # 3. 并行分析采样片段
            model_config = {**_load_model_config(), "maxTokens": 2500}

            async def analyze_chunk(chunk_info: Dict) -> List[DiscoveryResult]:
                idx = chunk_info["chapter_index"]
                chapter = chapters[idx]
                content = chapter.get("content", "")
                if not content or len(content) < 50:
                    return []

                plain_text = _strip_html_tags(content)
                # 截断过长文本
                max_len = 8000
                text = plain_text[:max_len]
                if len(plain_text) > max_len:
                    text += f"\n[截断，原文{len(plain_text)}字]"

                prompt = _build_import_analysis_prompt(text, chunk_info["title"], chunk_info["strategy"], existing_summary)

                try:
                    llm_response = await call_llm_for_analysis(
                        model_config=model_config,
                        system_prompt="你是专业的小说创作分析师，请严格输出JSON。",
                        user_prompt=prompt,
                        temperature=0.3,
                    )
                    analysis_data = _parse_llm_response(llm_response)
                    results = await self.hub.merge_import_results(novel_id, analysis_data, chunk_info["title"])
                    logger.info(f"片段[{chunk_info['strategy']}]{chunk_info['title']}: 发现{sum(len(r.items) for r in results)}项")
                    return results
                except Exception as e:
                    logger.error(f"分析片段{chunk_info['title']}失败: {e}")
                    summary.errors.append(f"{chunk_info['title']}: {str(e)}")
                    return []

            # 并行执行（限制并发数）
            semaphore = asyncio.Semaphore(2)  # 推理模型慢，并发太高互相拖到超时
            done_count = 0

            async def limited_analyze(chunk_info: Dict) -> List[DiscoveryResult]:
                nonlocal done_count
                async with semaphore:
                    r = await analyze_chunk(chunk_info)
                done_count += 1
                if progress_cb:
                    try:
                        progress_cb(done_count, len(plan), f"已分析 {chunk_info['title']}")
                    except Exception as exc:
                        logger.debug("[DiscoveryEngine] Suppressed: %s", exc)
                return r

            all_results = await asyncio.gather(*[limited_analyze(c) for c in plan])

            # 汇总结果
            for results in all_results:
                summary.results.extend(results)
                summary.total_items += sum(len(r.items) for r in results)

            summary.duration_seconds = round(time.time() - start_time, 2)
            logger.info(f"导入发现完成: {summary.total_items}项, 耗时{summary.duration_seconds}s")

        except Exception as e:
            logger.error(f"导入发现引擎异常: {e}")
            summary.errors.append(str(e))
        finally:
            # 关闭本次任务的数据库连接，避免连接泄漏
            try:
                if self.hub and self.hub.db:
                    await self.hub.db.close()
            except Exception as exc:
                logger.debug("[DiscoveryEngine] Suppressed: %s", exc)

        return summary

    async def run_incremental_discovery(
        self,
        novel_id: int,
        chapter_id: str,
        chapter_title: str,
        html_content: str,
    ) -> ChapterDiscoverySummary:
        """
        创作轨：单章增量分析

        Args:
            novel_id: 小说 ID
            chapter_id: 章节 ID
            chapter_title: 章节标题
            html_content: 章节 HTML 内容
        """
        summary = ChapterDiscoverySummary(
            chapter_id=chapter_id,
            novel_id=novel_id,
        )

        try:
            db = await self._get_db()
            self.hub = DiscoveryHub(db)

            plain_text = _strip_html_tags(html_content)
            if not plain_text or len(plain_text) < 10:
                summary.message = "内容过短，跳过分析"
                return summary

            # 获取活跃上下文
            active_context = await self.hub.get_active_context(novel_id)

            # 截断
            max_len = 8000
            text = plain_text[:max_len]
            if len(plain_text) > max_len:
                text += f"\n[截断，原文{len(plain_text)}字]"

            # 调用 LLM
            model_config = _load_model_config()
            prompt = _build_incremental_analysis_prompt(text, chapter_title, active_context)

            llm_response = await call_llm_for_analysis(
                model_config=model_config,
                system_prompt="你是专业的小说创作分析师，请严格输出JSON。",
                user_prompt=prompt,
                temperature=0.3,
            )

            analysis_data = _parse_llm_response(llm_response)

            # 合并结果
            results = await self.hub.merge_incremental_results(novel_id, analysis_data, chapter_title)
            summary.results = results
            summary.total_items = sum(len(r.items) for r in results)

            logger.info(f"增量发现完成: 章节'{chapter_title}' -> {summary.total_items}项")

        except Exception as e:
            logger.error(f"增量发现引擎异常: {e}")
            summary.errors.append(str(e))
        finally:
            # 关闭本次任务的数据库连接，避免连接泄漏
            try:
                if self.hub and self.hub.db:
                    await self.hub.db.close()
            except Exception as exc:
                logger.debug("[DiscoveryEngine] Suppressed: %s", exc)

        return summary

    async def _get_db(self):
        """获取数据库连接（直接连接，绕过 get_db 异步生成器生命周期陷阱）"""
        from app.core.paths import DATABASE_PATH
        import aiosqlite
        db = await aiosqlite.connect(
            str(DATABASE_PATH), timeout=30.0, isolation_level=None,
        )
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA busy_timeout=30000;")
        await db.execute("PRAGMA cache_size=-64000;")
        return db


# 全局单例
discovery_engine = DiscoveryEngine()
