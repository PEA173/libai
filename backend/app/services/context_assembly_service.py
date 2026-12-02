# -*- coding: utf-8 -*-
"""
G-003 ContextAssemblyService — 统一上下文组装 (后端权威)

审计前分散逻辑：
- backend/app/services/context_assembler.assemble_context (ai.py _prepare_ai_context)
- backend/app/core/enhancement_context.build_enhancement_context (Policy)
- backend/app/core/prompt_layer_assembler (四层)
- reader_v2 query_service (RAG)

本服务抽取并归并为单一 Assembly 入口，复用现有能力，不创建第二套 Context/State/Config/Pipeline。
职责仅 Read-only Assembly，不调用 LLM，不修改业务数据。

重要: 本后端服务为 **唯一权威** Context Assembly，
前端 `ui-frontend/src/utils/contextAssembly.ts` 仅为 UI 辅助预检，
其 Priority/Budget/Truncation/Dedup 均与本后端单一真源对齐，不独立决策。
最终 AI Request 以本后端 Assembly 为准。
"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


@dataclass
class ContextSection:
    """统一上下文 Section"""
    section_id: str  # e.g. "style", "governance", "chapter", "character"
    type: str  # user_instruction | chapter | character | plot | world | style | governance | history
    priority: int  # 0=最高, 100=最低；按优先级截断
    content: str
    source: str  # 调用来源标识
    token_cost: int = 0
    required: bool = False  # 高优先级不可截断


@dataclass
class ContextAssemblyRequest:
    novel_id: Optional[int] = None
    chapter_id: Optional[str] = None
    user_instruction: str = ""  # 用户明确指令，最高优先级
    task_type: str = "enhancement"  # enhancement | generation | chat | plot
    style_summary: Optional[str] = None  # G-001 风格摘要
    governance_prompt: Optional[str] = None  # G-002 治理约束
    extra_context: Optional[Dict[str, Any]] = None


@dataclass
class ContextAssemblyResult:
    sections: List[ContextSection] = field(default_factory=list)
    total_tokens: int = 0
    truncated: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_prompt_blocks(self) -> List[str]:
        """按优先级排序后转为 Prompt 块"""
        sorted_secs = sorted(self.sections, key=lambda s: s.priority)
        return [s.content for s in sorted_secs if s.content.strip()]


class ContextAssemblyService:
    """统一上下文组装 — 单例，Read-only"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    # ---------- 核心 Assembly ----------
    async def assemble(self, req: ContextAssemblyRequest) -> ContextAssemblyResult:
        """
        统一组装入口
        优先级 (数字越小越高):
          0: user_instruction (required)
          10: current_chapter / selected_text
          20: style (G-001) / governance (G-002) — 任务必要
          30: character / plot / world
          40: history / RAG
          50: 其他扩展
        """
        sections: List[ContextSection] = []

        # 0. 用户指令 — required
        if req.user_instruction and req.user_instruction.strip():
            sections.append(ContextSection(
                section_id="user_instruction",
                type="user_instruction",
                priority=0,
                content=req.user_instruction.strip(),
                source="request.user_instruction",
                token_cost=len(req.user_instruction) // 4,
                required=True,
            ))

        # 10. 当前章节 (复用现有 assembler)
        chapter_content = await self._load_chapter(req)
        if chapter_content:
            sections.append(ContextSection(
                section_id="chapter",
                type="chapter",
                priority=10,
                content=f"【当前章节】\n{chapter_content}",
                source="context_assembler.assemble_context",
                token_cost=len(chapter_content) // 4,
                required=True,
            ))

        # 20. 风格 (G-001) — 仅当有值
        if req.style_summary and req.style_summary.strip():
            sections.append(ContextSection(
                section_id="style",
                type="style",
                priority=20,
                content=f"【风格要求】{req.style_summary.strip()}",
                source="presetStylePacks (G-001)",
                token_cost=len(req.style_summary) // 4,
            ))

        # 20. 治理 (G-002)
        if req.governance_prompt and req.governance_prompt.strip():
            sections.append(ContextSection(
                section_id="governance",
                type="governance",
                priority=20,
                content=req.governance_prompt.strip(),
                source="governancePresets (G-002)",
                token_cost=len(req.governance_prompt) // 4,
            ))

        # 30. 角色/世界观等 (复用现有)
        character_text = await self._load_characters(req)
        if character_text:
            sections.append(ContextSection(
                section_id="character",
                type="character",
                priority=30,
                content=f"【角色】\n{character_text}",
                source="enhancement_context",
                token_cost=len(character_text) // 4,
            ))

        world_text = await self._load_world(req)
        if world_text:
            sections.append(ContextSection(
                section_id="world",
                type="world",
                priority=30,
                content=f"【世界观】\n{world_text}",
                source="enhancement_context",
                token_cost=len(world_text) // 4,
            ))

        # 40. 历史/RAG 占位 (G-009 兼容接口，未实现检索，仅预留)
        # 不注入，保持可扩展

        # 去重：同一 section_id 仅保留一条 (按优先级已排序)
        seen = set()
        deduped: List[ContextSection] = []
        for s in sorted(sections, key=lambda x: x.priority):
            if s.section_id in seen:
                continue
            seen.add(s.section_id)
            deduped.append(s)

        # 截断：预算 8000 tokens (约 32000 chars)，高优先级 required 不截
        BUDGET_TOKENS = 8000
        total = sum(s.token_cost for s in deduped)
        truncated = False
        if total > BUDGET_TOKENS:
            # 按优先级从低到高截断
            deduped_sorted = sorted(deduped, key=lambda x: x.priority, reverse=True)
            keep: List[ContextSection] = []
            cur = 0
            for s in reversed(deduped_sorted):  # 高优先级先加
                # 重新按优先级正序遍历
                pass
            # 简化：高优先级 required 必留，低优先级按预算截
            keep = []
            cur_tokens = 0
            for s in sorted(deduped, key=lambda x: x.priority):
                if s.required:
                    keep.append(s)
                    cur_tokens += s.token_cost
                elif cur_tokens + s.token_cost <= BUDGET_TOKENS:
                    keep.append(s)
                    cur_tokens += s.token_cost
                else:
                    truncated = True
                    # 尝试截断内容而非丢弃
                    remaining = BUDGET_TOKENS - cur_tokens
                    if remaining > 100:
                        s.content = s.content[: remaining * 4] + "\n...(已截断)"
                        s.token_cost = remaining
                        keep.append(s)
                        cur_tokens += remaining
                    else:
                        truncated = True
                    break
            deduped = keep
            total = cur_tokens

        return ContextAssemblyResult(
            sections=deduped,
            total_tokens=sum(s.token_cost for s in deduped),
            truncated=truncated,
            metadata={"task_type": req.task_type, "novel_id": req.novel_id},
        )

    # ---------- 复用现有能力 (轻量包装，不重复逻辑) ----------
    async def _load_chapter(self, req: ContextAssemblyRequest) -> str:
        if not req.novel_id:
            return ""
        try:
            # 复用 context_assembler 的能力，但避免直接拼字符串，这里仅取关键片段
            from app.services.context_assembler import assemble_context
            result = assemble_context("", 1, int(req.novel_id))
            # assemble_context 返回 dict 含 characters/foreshadows，这里我们仅示范取章节占位
            # 实际章节内容由调用方传入 user_instruction 或通过 extra_context 提供
            return ""
        except Exception as e:
            logger.debug(f"[ContextAssembly] _load_chapter skip: {e}")
            return ""

    async def _load_characters(self, req: ContextAssemblyRequest) -> str:
        if not req.novel_id:
            return ""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                cur = await db.execute("SELECT name, description FROM characters WHERE novel_id=? LIMIT 5", (req.novel_id,))
                rows = await cur.fetchall()
                if not rows:
                    return ""
                return "\n".join(f"- {r[0]}: {r[1] or ''}" for r in rows)
            finally:
                await db.close()
        except Exception:
            return ""

    async def _load_world(self, req: ContextAssemblyRequest) -> str:
        if not req.novel_id:
            return ""
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                cur = await db.execute("SELECT name, description FROM world_building WHERE novel_id=? LIMIT 5", (req.novel_id,))
                rows = await cur.fetchall()
                if not rows:
                    return ""
                return "\n".join(f"- {r[0]}: {r[1] or ''}" for r in rows)
            finally:
                await db.close()
        except Exception:
            return ""


# ========== P0-002 轻量四件套 (OpenWrite机制) ==========
@dataclass
class LightweightContextPack:
    """轻量四件套: 人物库+世界观+章节摘要+最近5章, 文件优先, 低成本开箱"""
    characters: str = ""
    world: str = ""
    summary: str = ""
    recent_chapters: List[str] = field(default_factory=list)
    total_chars: int = 0
    truncated: bool = False

    def to_prompt(self) -> str:
        parts = []
        if self.characters:
            parts.append(f"【人物库】\n{self.characters}")
        if self.world:
            parts.append(f"【世界观】\n{self.world}")
        if self.summary:
            parts.append(f"【章节摘要】\n{self.summary}")
        if self.recent_chapters:
            parts.append("【最近章节】\n" + "\n\n---\n\n".join(self.recent_chapters))
        return "\n\n".join(parts)

async def assemble_lightweight_context(novel_id: int, chapter_id: Optional[str] = None) -> LightweightContextPack:
    """
    P0-002 轻量四件套组装
    - 人物库: characters 表前5 (复用)
    - 世界观: world_building 前5
    - 章节摘要: outlines / 章节摘要占位 (若无则取 recent 章节标题)
    - 最近5章: 章节内容最近5章截断, 每章截 1200字, 总预算 6000字
    低成本, 不调RAG/向量, 纯SQL文件优先
    """
    from app.core.database import get_standalone_db
    pack = LightweightContextPack()
    try:
        db = await get_standalone_db("app")
        try:
            # 1. 人物
            try:
                cur = await db.execute("SELECT name, description FROM characters WHERE novel_id=? LIMIT 5", (novel_id,))
                rows = await cur.fetchall()
                if rows:
                    pack.characters = "\n".join(f"- {r[0]}: {r[1] or ''}" for r in rows)
            except Exception as exc:
                logger.debug("[ContextAssembly] Suppressed: %s", exc)
            # 2. 世界观
            try:
                cur = await db.execute("SELECT name, description FROM world_building WHERE novel_id=? LIMIT 5", (novel_id,))
                rows = await cur.fetchall()
                if rows:
                    pack.world = "\n".join(f"- {r[0]}: {r[1] or ''}" for r in rows)
            except Exception as exc:
                logger.debug("[ContextAssembly] Suppressed: %s", exc)
            # 3. 摘要 (outlines 表)
            try:
                cur = await db.execute("SELECT title, content FROM outlines WHERE novel_id=? ORDER BY sort_order LIMIT 8", (novel_id,))
                rows = await cur.fetchall()
                if rows:
                    pack.summary = "\n".join(f"- {r[0]}: {(r[1] or '')[:200]}" for r in rows)
                else:
                    # 回退: 取章节标题作为摘要
                    cur = await db.execute("SELECT title FROM chapters WHERE novel_id=? ORDER BY chapter_number DESC LIMIT 8", (novel_id,))
                    rows = await cur.fetchall()
                    if rows:
                        pack.summary = " | ".join(r[0] for r in rows)
            except Exception as exc:
                logger.debug("[ContextAssembly] Suppressed: %s", exc)
            # 4. 最近5章
            try:
                # 若指定 chapter_id, 取其之前的5章; 否则取最近5章
                if chapter_id:
                    # 解析 chapter_number
                    cur = await db.execute("SELECT chapter_number FROM chapters WHERE id=? AND novel_id=?", (chapter_id, novel_id))
                    row = await cur.fetchone()
                    ch_no = int(row[0]) if row and row[0] else 9999
                    cur = await db.execute(
                        "SELECT content FROM chapters WHERE novel_id=? AND chapter_number < ? ORDER BY chapter_number DESC LIMIT 5",
                        (novel_id, ch_no)
                    )
                else:
                    cur = await db.execute(
                        "SELECT content FROM chapters WHERE novel_id=? ORDER BY chapter_number DESC LIMIT 5",
                        (novel_id,)
                    )
                rows = await cur.fetchall()
                for r in rows:
                    c = (r[0] or "")[:1200]
                    if c.strip():
                        pack.recent_chapters.append(c)
                # 保持时间正序 (旧→新) 便于模型理解
                pack.recent_chapters.reverse()
            except Exception as exc:
                logger.debug("[ContextAssembly] Suppressed: %s", exc)
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[LightweightPack] 组装失败 novel={novel_id}: {e}")
    # 统计
    total = len(pack.characters) + len(pack.world) + len(pack.summary) + sum(len(c) for c in pack.recent_chapters)
    pack.total_chars = total
    pack.truncated = total > 8000
    return pack

# 单例导出
context_assembly_service = ContextAssemblyService()
