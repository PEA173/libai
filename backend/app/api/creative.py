"""
梨最好食小说创作软件 - 创作中心API路由
提供角色管理、大纲规划、世界观设定、伏笔系统、因果链追踪、
真相文件、剧情时序、情感曲线、备忘录的增删改查功能
"""

import json
import re
from datetime import datetime
import time
from typing import Optional, List, Dict, Any, Union

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from pydantic import BaseModel, model_validator, Field
from sqlalchemy import text

import aiosqlite
import logging
from app.core.prompt_registry import get_prompt
from app.services.creative_service import CreativeNotFoundError
from app.services.creative_local import CREATIVE
from app.services import chapter_versions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/creative", tags=["创作中心"])


_NEUTRAL_UNAVAILABLE = "这项功能暂时不可用，请稍后再试"


class _ServiceUnavailable(HTTPException):
    """import 期失败的止血占位：作为服务对象返回，任何使用都变成中性 503。

    覆盖 __str__ 是为了让上游 except Exception 拼出的文案里只剩人话，
    不回显状态码与失败原因（界面文案纪律）。
    """

    def __init__(self) -> None:
        super().__init__(status_code=503, detail=_NEUTRAL_UNAVAILABLE)

    def __getattr__(self, _name: str):
        raise _ServiceUnavailable()

    def __str__(self) -> str:
        return _NEUTRAL_UNAVAILABLE


# v4.1 #46: 实体 id 解析（"entity:N" 图节点 id / 纯 numeric 统一映射）
def _parse_entity_id(raw: str) -> Optional[int]:
    """把 "entity:123" 或 "123" 解析为 numeric id，非法返回 None."""
    if not raw:
        return None
    value = raw
    if raw.startswith("entity:"):
        value = raw[len("entity:"):]
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


# ---------- 数据库连接 ----------

async def get_db() -> aiosqlite.Connection:
    """获取数据库连接（v9.8 使用 paths.py 绝对路径）"""
    from app.core.database import get_standalone_db
    return await get_standalone_db()


# ============================================================
# Phase 3-CV G1: 统一 Response Mapping Layer (snake_case → camelCase)
# ============================================================

def _to_camel_case(snake_str: str) -> str:
    """将 snake_case 字符串转换为 camelCase。"""
    parts = snake_str.split('_')
    return parts[0] + ''.join(p.capitalize() for p in parts[1:])


# 需要从 INTEGER 转换为 boolean 的字段
_BOOLEAN_FIELDS = frozenset({
    'isPinned', 'isRevealed', 'isTruthFile',
})


def _convert_to_camel_case(data: dict) -> dict:
    """
    将 snake_case 键的 dict 转换为 camelCase，并处理特殊类型转换:
      - is_pinned (INTEGER 0/1) → isPinned (boolean)
      - is_revealed (INTEGER 0/1) → isRevealed (boolean)
      - is_truth_file (INTEGER 0/1) → isTruthFile (boolean)
    """
    result = {}
    for key, value in data.items():
        camel_key = _to_camel_case(key)
        if camel_key in _BOOLEAN_FIELDS:
            result[camel_key] = bool(value)
        else:
            result[camel_key] = value
    return result


def _convert_list_to_camel_case(items: list) -> list:
    """批量转换列表中的每个 dict 为 camelCase。"""
    return [_convert_to_camel_case(item) for item in items]


# ============================================================
# 1. 角色管理 /creative/characters
# ============================================================
# Phase 3-CV G1: camelCase mapping applied to all GET list endpoints

class CreateCharacterRequest(BaseModel):
    novel_id: str
    name: Optional[str] = None
    title: Optional[str] = None
    alias: Optional[str] = ""
    tags: Optional[str] = None
    description: Optional[str] = ""
    content: Optional[str] = None
    personality: Optional[str] = ""
    background: Optional[str] = ""
    cognitive_state: Optional[str] = None
    stress_state: Optional[int] = 50

    @model_validator(mode="after")
    def _normalize_fields(self):
        if not self.name and self.title:
            self.name = self.title
        if not self.alias and self.tags:
            self.alias = self.tags
        if not self.description and self.content:
            self.description = self.content
        if not self.name:
            raise ValueError("name 格式不正确")
        return self


class UpdateCharacterRequest(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    alias: Optional[str] = None
    tags: Optional[str] = None
    description: Optional[str] = None
    content: Optional[str] = None
    personality: Optional[str] = None
    background: Optional[str] = None
    cognitive_state: Optional[str] = None
    stress_state: Optional[int] = None

    @model_validator(mode="after")
    def _normalize_fields(self):
        if not self.name and self.title:
            self.name = self.title
        if not self.alias and self.tags:
            self.alias = self.tags
        if not self.description and self.content:
            self.description = self.content
        return self


# ============================================================
# Phase 3-CV C2: Items CRUD Models
# ============================================================

class CreateItemRequest(BaseModel):
    novel_id: int
    name: str
    icon: Optional[str] = ""
    category: Optional[str] = "装备"
    sub_category: Optional[str] = ""
    rarity: Optional[str] = "普通"
    effect: Optional[str] = ""
    acquisition: Optional[str] = ""
    status: Optional[str] = "未获取"
    owner_id: Optional[str] = ""
    location_id: Optional[str] = ""


class UpdateItemRequest(BaseModel):
    novel_id: Optional[Union[int, str]] = None  # 归属校验（给了才验，不符 404）
    name: Optional[str] = None
    icon: Optional[str] = None
    category: Optional[str] = None
    sub_category: Optional[str] = None
    rarity: Optional[str] = None
    effect: Optional[str] = None
    acquisition: Optional[str] = None
    status: Optional[str] = None
    owner_id: Optional[str] = None
    location_id: Optional[str] = None


# ============================================================
# 7. 写前认知推演 /creative/characters/simulate
# ============================================================

class SimulateRequest(BaseModel):
    novel_id: int
    chapter_id: Optional[str] = ""
    outline_constraint: Optional[str] = ""
    max_rounds: Optional[int] = 3
    auto_commit: Optional[bool] = True  # 是否自动写入数据库


@router.post("/characters/simulate")
async def pre_chapter_brainstorm(request: SimulateRequest):
    """
    写前多智能体推演：非流式返回推演结果。
    推演结束后，自动更新角色认知/压力状态，并生成剧情时序事件。
    """
    from app.services.brainstorm_engine import BrainstormEngine

    db = await get_db()
    try:
        engine = BrainstormEngine(
            db=db,
            novel_id=request.novel_id,
            chapter_id=request.chapter_id or "",
            outline_constraint=request.outline_constraint or "",
        )

        characters = await engine.load_characters()
        if not characters:
            raise HTTPException(status_code=400, detail="该小说暂无角色，请先创建角色")

        result = await engine.run_brainstorm(max_rounds=request.max_rounds or 3)

        if result["status"] == "error":
            return {"code": 1, "message": result["message"], "data": None}

        commit_result = {"updated_characters": [], "created_events": []}
        if request.auto_commit:
            commit_result = await engine.commit_to_database(result)

        return {
            "code": 0,
            "message": "success",
            "data": {
                "characters": characters,
                "logs": result["logs"],
                "character_updates": result["character_updates"],
                "suggested_events": result["suggested_events"],
                "commit_result": commit_result,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"写前推演失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/characters")
async def create_character(request: CreateCharacterRequest):
    """创建角色（含 world_model.db 同步）"""
    return {"code": 0, "message": "success", "data": await CREATIVE.create_character(request.model_dump())}


@router.put("/characters/{character_id}")
async def update_character(character_id: int, request: UpdateCharacterRequest):
    """更新角色（含 world_model.db 同步）"""
    result = await CREATIVE.update_character(character_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"code": 0, "message": "success", "data": result}


@router.delete("/characters/{character_id}")
async def delete_character(character_id: int):
    """删除角色（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_character(character_id)
    except Exception as e:
        logger.error(f"删除角色失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


# ============================================================
# 2. 大纲规划 /creative/outlines
# ============================================================

class CreateOutlineRequest(BaseModel):
    novel_id: Union[int, str]
    title: Optional[str] = ""
    content: Optional[str] = ""
    chapter_range: Optional[str] = ""


class UpdateOutlineRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    chapter_range: Optional[str] = None
    sort_order: Optional[int] = None


class ReorderOutlinesRequest(BaseModel):
    novel_id: Union[int, str]
    outline_ids: List[int]


@router.get("/outlines/list")
async def get_outline_list(novel_id: str = Query(...)):
    """获取大纲列表"""
    outlines = await CREATIVE.list_outlines(novel_id)
    return {"code": 0, "message": "success", "data": outlines, "total": len(outlines)}


@router.post("/outlines")
async def create_outline(request: CreateOutlineRequest):
    """创建大纲"""
    return {"code": 0, "message": "success", "data": await CREATIVE.create_outline(request.model_dump())}


@router.put("/outlines/{outline_id}")
async def update_outline(outline_id: int, request: UpdateOutlineRequest):
    """更新大纲"""
    result = await CREATIVE.update_outline(outline_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="大纲不存在")
    return {"code": 0, "message": "success", "data": result}


@router.post("/outlines/reorder")
async def reorder_outlines(request: ReorderOutlinesRequest):
    """批量更新大纲排序"""
    from datetime import datetime
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        now = datetime.now().isoformat()
        for idx, oid in enumerate(request.outline_ids):
            await db.execute(
                "UPDATE outlines SET sort_order=?, updated_at=? WHERE id=? AND novel_id=?",
                (idx, now, oid, request.novel_id),
            )
        await db.commit()
        return {"code": 0, "message": "success", "data": {"updated": len(request.outline_ids)}}
    finally:
        await db.close()


@router.delete("/outlines/{outline_id}")
async def delete_outline(outline_id: int):
    """删除大纲（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_outline(outline_id)
    except Exception as e:
        logger.error(f"删除大纲失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


class ContinueVolumesRequest(BaseModel):
    novel_id: Union[int, str]
    add_volumes: int = Field(1, ge=1, le=5, description="追加分卷数（1/2/3/5）")
    direction: str = Field("", max_length=500, description="后续剧情走向提示（可选）")


@router.post("/outlines/continue-volumes")
async def continue_outline_volumes(req: ContinueVolumesRequest):
    """无损续写后续分卷大纲：承接现有大纲/人物/伏笔，在末尾追加新分卷，绝不覆盖原大纲。"""
    import json as _json
    import re as _re
    novel_id = str(req.novel_id)
    existing = await CREATIVE.list_outlines(novel_id)
    base_vol_no = len(existing) + 1
    existing_summary = "\n".join(
        f"- {o.get('title', '')}: {str(o.get('content', ''))[:160]}" for o in existing[-5:]
    )

    new_volumes: List[Dict[str, str]] = []
    try:
        from app.core.llm_helper import call_llm
        prompt = (
            f"你是资深长篇网文总策划。请在不改动已有大纲的前提下，无损续写后续 {req.add_volumes} 卷大纲。\n"
            f"已有大纲（共 {len(existing)} 条，近期摘要）：\n{existing_summary or '（暂无，从第一卷起）'}\n"
            f"作者补充走向：{req.direction.strip() or '保持主线升级与伏笔回收节奏'}\n"
            "严格输出 JSON 数组，每项包含 title（如「第N卷 卷名」）、content（本卷核心冲突、升级节点、伏笔推进与卷末大高潮，150-300字）。"
        )
        out = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=1600,
            timeout_seconds=150,  # 到点走模板降级，不让前端先超时误报失败
        )
        if isinstance(out, str) and "[" in out:
            m = _re.search(r"\[[\s\S]*\]", out)
            if m:
                parsed = _json.loads(m.group(0))
                if isinstance(parsed, list):
                    for item in parsed[:req.add_volumes]:
                        if isinstance(item, dict) and str(item.get("title") or "").strip():
                            new_volumes.append({
                                "title": str(item["title"]).strip()[:80],
                                "content": str(item.get("content") or "").strip()[:1500],
                            })
    except Exception as e:
        logger.warning(f"[ContinueVolumes] LLM 续卷降级为结构化模板: {e}")

    while len(new_volumes) < req.add_volumes:
        idx = base_vol_no + len(new_volumes)
        hint = f"（走向：{req.direction.strip()}）" if req.direction.strip() else ""
        new_volumes.append({
            "title": f"第{idx}卷 续章新篇",
            "content": f"承接前卷主线与未解伏笔{hint}：本卷开启新地图/新阵营冲突，主角完成一次关键实力跃迁，并在卷末揭开更高层级的幕后黑手线索。",
        })

    created = []
    for offset, vol in enumerate(new_volumes):
        item = await CREATIVE.create_outline({
            "novel_id": novel_id,
            "title": vol["title"],
            "content": vol["content"],
            "sort_order": len(existing) + offset,
        })
        created.append(item)

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": novel_id,
            "added_count": len(created),
            "existing_preserved": len(existing),
            "created": created,
        },
    }


class PlanFinaleRequest(BaseModel):
    novel_id: Union[int, str]
    target_total_chapters: int = Field(..., ge=5, le=2000, description="目标完结总章数")
    ending_tone: str = Field("圆满收官", max_length=80, description="结局基调")


@router.post("/outlines/plan-finale")
async def plan_outline_finale(req: PlanFinaleRequest):
    """规划完结收官：锁定目标总章数、清理超纲未写细纲并生成终局收官细纲。"""
    import re as _re
    from app.core.database import get_standalone_db

    novel_id = str(req.novel_id)
    existing = await CREATIVE.list_outlines(novel_id)

    written_chapters = 0
    db = await get_standalone_db("app")
    try:
        cur = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id = ?", (novel_id,))
        row = await cur.fetchone()
        written_chapters = int(row[0] or 0) if row else 0
    finally:
        await db.close()

    pruned_count = 0
    for o in existing:
        cr = str(o.get("chapter_range") or o.get("title") or "")
        nums = [int(n) for n in _re.findall(r"\d+", cr)]
        if nums and min(nums) > req.target_total_chapters:
            try:
                await CREATIVE.delete_outline(int(o["id"]))
                pruned_count += 1
            except Exception as del_err:
                logger.warning(f"[PlanFinale] 清理超纲大纲 id={o.get('id')} 失败: {del_err}")

    start_ch = max(written_chapters + 1, req.target_total_chapters - 10)
    finale_content = (
        f"【终局收官规划 · 目标第 {req.target_total_chapters} 章完结 · 基调：{req.ending_tone}】\n"
        f"1. 收束期（第 {start_ch}–{max(start_ch, req.target_total_chapters - 4)} 章）：集中回收前期核心伏笔，完成主要配角命运闭环。\n"
        f"2. 终局大决战（第 {max(start_ch, req.target_total_chapters - 3)}–{max(start_ch, req.target_total_chapters - 1)} 章）：主角与最终反派/终极秘密正面碰撞，爆发全书最高情绪高潮。\n"
        f"3. 尾声落幕（第 {req.target_total_chapters} 章）：尘埃落定，呼应开篇初心，以「{req.ending_tone}」收束全书。"
    )
    try:
        from app.core.llm_helper import call_llm
        prompt = (
            f"你是资深网文完本策划。当前已写 {written_chapters} 章，作者锁定在第 {req.target_total_chapters} 章完结，"
            f"结局基调为「{req.ending_tone}」。请写出 250 字左右的《终局收官细纲》，明确伏笔回收顺序、最终决战高潮与尾声落点。"
        )
        out = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.6,
            max_tokens=600,
            timeout_seconds=150,
        )
        if isinstance(out, str) and len(out.strip()) >= 60:
            finale_content = out.strip()[:1500]
    except Exception as e:
        logger.warning(f"[PlanFinale] LLM 终局规划降级为模板: {e}")

    created_finale = await CREATIVE.create_outline({
        "novel_id": novel_id,
        "title": f"终局收官细纲（目标第{req.target_total_chapters}章完结）",
        "content": finale_content,
        "chapter_range": f"{start_ch}-{req.target_total_chapters}",
    })

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": novel_id,
            "target_total_chapters": req.target_total_chapters,
            "written_chapters": written_chapters,
            "pruned_count": pruned_count,
            "finale": created_finale,
        },
    }


# ============================================================
# G-008 情节细化 (资深网文策划 0.85) — 复用 WriterHelper PROMPT-002
# 输入：chapter_context / outline / chapter_outline / prev_ending / extraInstructions
# 输出：四段式大纲 (开场-推进-高潮-收尾)，温度 0.85，复用 llm_helper + context 轻量装配
# 无第二套 Store/Schema/Pipeline；大纲持久化复用 outlines 表 chapter_range
# ============================================================

class PlotRefineRequest(BaseModel):
    novel_id: str
    chapter_id: Optional[str] = None
    chapter_number: Optional[int] = None
    chapter_outline: str  # 本章梗概（必填，待细化）
    extra_instructions: Optional[str] = ""
    provider: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None  # 默认 0.85（WriterHelper PROMPT-002）


async def _build_plot_context(
    novel_id: str,
    chapter_number: Optional[int],
    chapter_id: Optional[str] = None,
) -> Dict[str, Any]:
    """轻量 4 源装配：chapter_context / outline / chapter_outline(由请求传入) / prev_ending"""
    ctx: Dict[str, Any] = {
        "chapter_context": "",
        "outline": "",
        "prev_ending": "",
    }
    # 1) 当前章节上下文（若 chapter_id 有则取章节正文前 1500 字）
    if chapter_id:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                cur = await db.execute(
                    "SELECT content FROM chapters WHERE id=? AND novel_id=? LIMIT 1",
                    (chapter_id, novel_id),
                )
                row = await cur.fetchone()
                if row and row[0]:
                    ctx["chapter_context"] = str(row[0])[:1500]
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[PlotRefine] chapter_context 加载失败: {e}")
    # 2) 全书大纲（outlines 第一项）
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                "SELECT content FROM outlines WHERE novel_id=? ORDER BY sort_order, created_at LIMIT 1",
                (novel_id,),
            )
            row = await cur.fetchone()
            if row and row[0]:
                ctx["outline"] = str(row[0])[:1500]
        finally:
            await db.close()
    except Exception as e:
        logger.debug(f"[PlotRefine] outline 加载失败: {e}")
    # 3) 上一章结尾
    if chapter_number and chapter_number > 1:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                cur = await db.execute(
                    "SELECT content FROM chapters WHERE novel_id=? AND chapter_number=? LIMIT 1",
                    (novel_id, chapter_number - 1),
                )
                row = await cur.fetchone()
                if row and row[0]:
                    ctx["prev_ending"] = str(row[0])[-1000:]
            finally:
                await db.close()
        except Exception as e:
            logger.debug(f"[PlotRefine] prev_ending 加载失败: {e}")
    # 4) 长记忆 RAG 预留（G-009）：实际注入在 refine_plot 中以 chapter_outline 为 query，此处仅初始化键
    ctx["long_memory_text"] = ""
    ctx["long_memory_sources"] = []
    return ctx


@router.post("/plot/refine")
async def refine_plot(request: PlotRefineRequest):
    """
    G-008 情节细化 — 资深网文策划 0.85
    把单章梗概拆解为「开场-推进-高潮-收尾」可执行大纲，四段均含关键对话/场景/情绪钩子
    复用 llm_helper 统一网关 + 轻量 4 源上下文，不新建 Store/Schema
    """
    if not request.chapter_outline or not request.chapter_outline.strip():
        raise HTTPException(status_code=400, detail="chapter_outline 不能为空（请先填写本章梗概）")
    try:
        from app.core.plot_prompts import PLOT_TEMPERATURE, compose_plot_messages
        from app.core.llm_helper import call_llm, load_model_config, DEFAULT_MODEL, PROVIDER_DEFAULT_MODELS

        # 组装上下文（4 源，缺失仅跳过）
        ctx = await _build_plot_context(
            novel_id=str(request.novel_id),
            chapter_number=request.chapter_number,
            chapter_id=request.chapter_id,
        )

        # G-009 长记忆 RAG 注入（复用 query_service，已处理 per-novel 隔离与空降级，不新建 Vector Store/Pipeline）
        # enabled 语义 via app_settings rag_enabled，false 时不执行检索
        try:
            from app.reader_v2.services.rag_config import is_rag_enabled
            if not await is_rag_enabled():
                logger.debug("[PlotRefine] RAG disabled (rag_enabled=false), skip")
            else:
                rag_query = (request.chapter_outline or "").strip()[:500]
                if rag_query:
                    try:
                        from app.reader_v2.services.bridge_service import sync_novel_from_creative
                        await sync_novel_from_creative(str(request.novel_id))
                    except Exception as _e:
                        logger.debug(f"[PlotRefine] bridge 同步跳过: {_e}")
                    from app.reader_v2.services.query_service import build_knowledge_context
                    kb = await build_knowledge_context(f"bridge-{request.novel_id}", rag_query)
                    if kb and kb.get("context"):
                        ctx["long_memory_text"] = kb["context"][:1500]
                        ctx["long_memory_sources"] = kb.get("sources", [])
        except Exception as e:
            logger.debug(f"[PlotRefine] RAG 长记忆跳过: {e}")

        messages = compose_plot_messages(
            context=ctx,
            chapter_outline=request.chapter_outline,
            extra_instructions=request.extra_instructions or "",
        )

        # 模型解析（复用 ai.py 逻辑简化版：未指定则取默认配置，温度默认 0.85）
        provider = request.provider or ""
        model = request.model or ""
        temperature = request.temperature if request.temperature is not None else PLOT_TEMPERATURE
        try:
            temperature = float(temperature)
        except Exception:
            temperature = PLOT_TEMPERATURE

        if not provider:
            cfg = load_model_config()
            default_id = cfg.get("defaultModelId", "")
            for m in cfg.get("models", []):
                if m.get("id") == default_id or (not default_id and m.get("isDefault")):
                    provider = m.get("provider", "deepseek")
                    model = m.get("modelId", model or PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL))
                    break
            if not provider:
                provider = "deepseek"
            if not model:
                model = PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL)
        else:
            # provider 指定但 model 未命中配置时，按传入 model 直通
            if not model:
                model = PROVIDER_DEFAULT_MODELS.get(provider, DEFAULT_MODEL)

        # 调用 LLM（非流式，返回完整细化结果）
        result = await call_llm(
            messages=messages,
            model=model,
            provider=provider,
            temperature=temperature,
            max_tokens=2000,
        )
        refined = (result or "").strip()
        if not refined:
            raise HTTPException(status_code=502, detail="模型未返回内容，请重试")

        # 不自动写库；前端按需调用 outlinesApi.create/update 落盘（复用 outlines 表 chapter_range）
        return {
            "code": 0,
            "message": "success",
            "data": {
                "refined_plot": refined,
                "model": model,
                "provider": provider,
                "temperature": temperature,
                "context_used": {k: bool(v) for k, v in ctx.items()},
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[PlotRefine] 失败 novel={request.novel_id}: {e}")
        raise HTTPException(status_code=500, detail=f"情节细化失败: {str(e)[:200]}")


# ---------- 世界观设定请求模型 ----------

class CreateWorldSettingRequest(BaseModel):
    novel_id: int
    category: str
    name: str
    description: Optional[str] = ""
    rules: Optional[str] = ""


class UpdateWorldSettingRequest(BaseModel):
    category: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    rules: Optional[str] = None


@router.get("/world/list")
async def get_world_setting_list(novel_id: str = Query(...)):
    """获取世界观设定列表"""
    settings_list = await CREATIVE.list_world_settings(novel_id)
    return {"code": 0, "message": "success", "data": settings_list, "total": len(settings_list)}


@router.post("/world")
async def create_world_setting(request: CreateWorldSettingRequest):
    """创建世界观设定"""
    data = await CREATIVE.create_world_setting(request.model_dump())
    return {"code": 0, "message": "success", "data": data}


@router.put("/world/{setting_id:int}")
async def update_world_setting(setting_id: int, request: UpdateWorldSettingRequest):
    """更新世界观设定"""
    result = await CREATIVE.update_world_setting(setting_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="世界观设定不存在")
    return {"code": 0, "message": "success", "data": result}


@router.delete("/world/{setting_id:int}")
async def delete_world_setting(setting_id: int):
    """删除世界观设定（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_world_setting(setting_id)
    except Exception as e:
        logger.error(f"删除世界观设定失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


# ============================================================
# 4. 伏笔系统 /creative/foreshadowings
# ============================================================

class CreateForeshadowingRequest(BaseModel):
    novel_id: int
    title: str
    description: Optional[str] = ""
    category: Optional[str] = "mainline"  # mainline/character/worldview/emotion/detail
    recovery_level: Optional[str] = "B"   # S/A/B/C
    plant_chapter: Optional[str] = ""
    resolve_chapter: Optional[str] = ""
    status: Optional[str] = "planted"
    priority: Optional[int] = 0
    is_truth_file: Optional[int] = 0
    importance: Optional[str] = "normal"
    is_revealed: Optional[int] = 0
    reveal_chapter: Optional[str] = None


class UpdateForeshadowingRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    recovery_level: Optional[str] = None
    plant_chapter: Optional[str] = None
    resolve_chapter: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[int] = None
    is_truth_file: Optional[int] = None
    importance: Optional[str] = None
    is_revealed: Optional[int] = None
    reveal_chapter: Optional[str] = None


@router.get("/foreshadowings/list")
async def get_foreshadowing_list(novel_id: Union[int, str] = Query(...), is_truth_file: Optional[int] = Query(None)):
    """获取伏笔列表"""
    foreshadowings = _convert_list_to_camel_case(
        await CREATIVE.list_foreshadowings(novel_id, is_truth_file)
    )
    return {"code": 0, "message": "success", "data": foreshadowings, "total": len(foreshadowings)}


@router.post("/foreshadowings")
async def create_foreshadowing(request: CreateForeshadowingRequest):
    """创建伏笔"""
    return {"code": 0, "message": "success", "data": await CREATIVE.create_foreshadowing(request.model_dump())}


@router.put("/foreshadowings/{foreshadowing_id}")
async def update_foreshadowing(foreshadowing_id: int, request: UpdateForeshadowingRequest):
    """更新伏笔"""
    result = await CREATIVE.update_foreshadowing(foreshadowing_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="伏笔不存在")
    return {"code": 0, "message": "success", "data": result}


@router.delete("/foreshadowings/{foreshadowing_id}")
async def delete_foreshadowing(foreshadowing_id: int):
    """删除伏笔（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_foreshadowing(foreshadowing_id)
    except Exception as e:
        logger.error(f"删除伏笔失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


# ============================================================
# 5. 剧情时序 /creative/timeline
# ============================================================

class CreateTimelineEventRequest(BaseModel):
    novel_id: int
    title: str
    description: Optional[str] = ""
    time_label: Optional[str] = ""
    chapter: Optional[str] = ""
    event_type: Optional[str] = "plot"
    caused_by: Optional[str] = None
    emotion_intensity: Optional[int] = 5
    emotion_type: Optional[str] = None
    importance: Optional[str] = "normal"


class UpdateTimelineEventRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    time_label: Optional[str] = None
    chapter: Optional[str] = None
    event_type: Optional[str] = None
    sort_order: Optional[int] = None
    caused_by: Optional[str] = None
    emotion_intensity: Optional[int] = None
    emotion_type: Optional[str] = None
    importance: Optional[str] = None


@router.get("/timeline/list")
async def get_timeline_list(
    novel_id: str = Query(...),
    importance: Optional[str] = Query(None, description="重点度过滤，逗号分隔多值（high/medium/low/normal），缺省不过滤"),
):
    """获取剧情时序事件列表（importance 过滤：NULL/旧行按 normal 处理）"""
    events = _convert_list_to_camel_case(await CREATIVE.list_timeline(novel_id, importance))
    return {"code": 0, "message": "success", "data": events, "total": len(events)}


@router.post("/timeline")
async def create_timeline_event(request: CreateTimelineEventRequest):
    """创建剧情时序事件"""
    return {"code": 0, "message": "success", "data": await CREATIVE.create_timeline(request.model_dump())}


@router.put("/timeline/{event_id}")
async def update_timeline_event(event_id: int, request: UpdateTimelineEventRequest):
    """更新剧情时序事件"""
    result = await CREATIVE.update_timeline(event_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="时序事件不存在")
    return {"code": 0, "message": "success", "data": result}


@router.delete("/timeline/{event_id}")
async def delete_timeline_event(event_id: int):
    """删除剧情时序事件（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_timeline_event(event_id)
    except Exception as e:
        logger.error(f"删除剧情时序事件失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


# ============================================================
# 6. 备忘录 /creative/memos
# ============================================================

class CreateMemoRequest(BaseModel):
    # novels.id 是 TEXT，非数字 id 此前被 int 校验挡成 422，章节备忘落不了库
    novel_id: str
    title: str
    content: Optional[str] = ""
    category: Optional[str] = "general"
    is_pinned: Optional[int] = 0
    chapter_key: Optional[str] = ""


class UpdateMemoRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    category: Optional[str] = None
    is_pinned: Optional[int] = None
    chapter_key: Optional[str] = None


@router.get("/memos/list")
async def get_memo_list(novel_id: str = Query(...)):
    """获取备忘录列表"""
    memos = _convert_list_to_camel_case(await CREATIVE.list_memos(novel_id))
    return {"code": 0, "message": "success", "data": memos, "total": len(memos)}


@router.post("/memos")
async def create_memo(request: CreateMemoRequest):
    """创建备忘录"""
    return {"code": 0, "message": "success", "data": await CREATIVE.create_memo(request.model_dump())}


@router.put("/memos/{memo_id}")
async def update_memo(memo_id: int, request: UpdateMemoRequest):
    """更新备忘录"""
    result = await CREATIVE.update_memo(memo_id, request.model_dump(exclude_none=True))
    if result is None:
        raise HTTPException(status_code=404, detail="备忘录不存在")
    return {"code": 0, "message": "success", "data": result}


@router.delete("/memos/{memo_id}")
async def delete_memo(memo_id: int):
    """删除备忘录（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_memo(memo_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除备忘录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    if isinstance(result, dict) and result.get("deleted") is False:
        raise HTTPException(status_code=404, detail="备忘录不存在，未删除任何记录")
    return {"code": 0, "message": "success", "data": result}


# ---------- 去AI腔请求模型 ----------

class HumanizeRequest(BaseModel):
    text: str
    style: Optional[str] = "natural"


@router.post("/optimize/humanize")
async def humanize_text(request: HumanizeRequest):
    """
    去AI腔：调用 LLM 将文本优化为更自然、有人味儿的表达。
    """
    from app.core.llm_helper import call_llm

    if not request.text or not request.text.strip():
        raise HTTPException(status_code=400, detail="text 不能为空")

    style_prompts = {
        "natural": "请润色以下文本，使其读起来更自然、更像真人写的，去除AI腔和机械感。保持原意不变，只调整表达方式。",
        "vivid": "请润色以下文本，使其更生动形象，增强画面感和情绪张力，去除AI腔。保持原意不变。",
        "concise": "请精简以下文本，去除冗余和套话，使其更简洁有力，去除AI腔。保持核心信息不变。",
    }
    system_content = style_prompts.get(request.style, style_prompts["natural"])

    try:
        response = await call_llm(
            messages=[
                {"role": "system", "content": system_content},
                {"role": "user", "content": request.text},
            ],
            temperature=0.7,
            max_tokens=2000,
        )
        return {
            "code": 0,
            "message": "success",
            "data": {
                "original": request.text,
                "optimized": response.strip(),
                "style": request.style,
            },
        }
    except Exception as e:
        logger.error(f"去AI腔失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _fallback_persona_review(content: str, persona: str) -> str:
    """模型超时/不可用时的规则初审：至少给出可执行的问题清单，不冒充 AI 精读。"""
    text = (content or "").strip()
    paragraphs = [p for p in text.splitlines() if p.strip()]
    dialogue = sum(text.count(x) for x in ("“", "”", "「", "」", "\""))
    long_sentences = len([x for x in __import__("re").findall(r"[^。！？!?]{45,}[。！？!?]", text)])
    issues = []
    if len(text) < 300:
        issues.append("样本偏短，人物/场景信息不足，审稿结论置信度低。")
    if len(paragraphs) <= 3 and len(text) > 600:
        issues.append("段落过长，手机阅读会形成整屏文字墙，建议按动作/视线/信息点断段。")
    if dialogue == 0:
        issues.append("全篇无对话，人物关系与冲突主要靠叙述交代，建议增加有目的的对话。")
    if long_sentences >= 3:
        issues.append(f"检测到 {long_sentences} 个 45 字以上长句，建议拆成短句提升节奏。")
    if text.count("的") > max(8, len(text) // 80):
        issues.append("“的”字密度偏高，存在定语堆叠，建议删掉可省略的修饰。")
    if persona == "review_de_ai":
        dashes = text.count("——") + text.count("—")
        if dashes >= 3:
            issues.append(f"检测到 {dashes} 处破折号，存在AI式频繁修饰或打断句式倾向。")
        turns = len(__import__("re").findall(r"(不是.*?而是|与其说是.*?不如说是|并非.*?不过是)", text))
        if turns > 0:
            issues.append(f"检测到 {turns} 处典型AI辩证转折句式（如「不是…而是…」），建议改为直接叙述。")
        last_para = paragraphs[-1] if paragraphs else ""
        if any(w in last_para for w in ("在这瞬间", "命运的", "存在的意义", "终究", "这不仅是", "或许")):
            issues.append("章末疑似存在刻意哲理升华或假大空总结，网文结尾建议保留具体行动钩子或悬念。")
    if not issues:
        issues.append("未发现明显的段落/对话/长句硬伤，可继续做人物动机与场景细节的精读。")
    label = {
        "review_de_ai": "去AI味与毒点质检", "review_chief_editor": "主编审稿", "review_prose": "文笔审稿", "review_plot": "情节审稿",
        "review_character": "人物审稿", "review_detail": "细节审稿",
        "review_continuity": "连贯性审稿", "review_reader": "读者视角审稿",
    }.get(persona, persona)
    evidence = text[:80].replace("\n", " ")
    return (
        f"【{label} · 规则初审】\n"
        f"说明：AI 审稿模型本次未在时限内返回，以下为本地规则检查，不是模型精读结论。\n\n"
        f"问题：\n- " + "\n- ".join(issues) + "\n\n"
        f"原文证据：{evidence}…\n\n"
        f"建议：先按上述硬伤修改，再重新发起一次 AI 审稿；若持续超时，检查模型配置/网络。"
    )


class PersonaReviewRequest(BaseModel):
    content: str
    persona: str
    chapter_no: int = 0
    novel_id: str = ""
    use_ai: bool = True
    # 批次 H：作者在编辑器配置的创作策略（锁定内容/边界/去AI味/补充要求），
    # 由前端按 novel_id 自动携带；审稿按同一份策略判定。
    strategy: Optional[dict] = None


@router.get("/model-queue", summary="正在占用模型的任务（AI 等待明示：前面有什么在跑、已等多久）")
async def model_queue_status():
    from app.core.model_queue import snapshot

    return {"code": 0, "message": "success", "data": {"active": snapshot()}}


@router.post("/persona-review")
async def persona_review(request: PersonaReviewRequest):
    """按统一创作审稿总成审稿，融合三大核心维度（因果连续性、人物动作质感、行文节奏美学）。"""
    if not request.content.strip():
        raise HTTPException(status_code=400, detail="content 不能为空")
    from app.services.unified_review_service import UnifiedReviewService
    result = await UnifiedReviewService.review_chapter(
        content=request.content,
        persona=request.persona,
        chapter_no=request.chapter_no,
        novel_id=request.novel_id,
        use_ai=request.use_ai,
        strategy=request.strategy,
    )
    return {
        "code": 0,
        "message": "fallback" if result.get("fallback") else "success",
        "data": result,
    }


# ============================================================
# 9. Silverfish 数据隔离接口 (Strict novel_id Isolation)
# ============================================================

@router.get("/characters/list")
async def list_characters_isolated(novel_id: Union[int, str] = Query(..., description="作品ID，严格隔离")):
    """
    获取指定作品的角色列表（严格按 novel_id 隔离）
    """
    return {"code": 0, "message": "success", "data": await CREATIVE.list_characters(novel_id)}


@router.get("/items/list")
async def list_items_isolated(novel_id: str = Query(..., description="作品ID，严格隔离")):
    """
    获取指定作品的道具物品列表（严格按 novel_id 隔离）
    """
    rows = await CREATIVE.list_items(novel_id)
    return {
        "code": 0,
        "message": "success",
        "data": [_convert_to_camel_case(row) for row in rows],
    }


# ============================================================
# Phase 3-CV C2: Items CRUD (POST / PUT / DELETE)
# ============================================================

@router.post("/items")
async def create_item(request: CreateItemRequest):
    """创建道具物品"""
    data = await CREATIVE.create_item(request.model_dump())
    return {"code": 0, "message": "success", "data": _convert_to_camel_case(data)}


@router.put("/items/{item_id}")
async def update_item(item_id: int, request: UpdateItemRequest):
    """更新道具物品"""
    fields = request.model_dump(exclude_none=True)
    expected_novel_id = fields.pop("novel_id", None)
    data = await CREATIVE.update_item(item_id, fields, expected_novel_id=expected_novel_id)
    if data is None:
        raise HTTPException(status_code=404, detail="道具不存在")
    if not data:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    return {"code": 0, "message": "success", "data": _convert_to_camel_case(data)}


@router.delete("/items/{item_id}")
async def delete_item(item_id: int):
    """删除道具物品（含 world_model.db 同步）"""
    try:
        result = await CREATIVE.delete_item(item_id)
    except Exception as e:
        logger.error(f"删除道具失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": result}


# [已清理] GET /timeline/list 和 GET /foreshadowings/list 的重复定义已移除
# 实际生效的路由在上方 Line 487 (foreshadowings/list) 和 Line 626 (timeline/list)


@router.get("/linkages/list")
async def list_linkages_isolated(
    novel_id: str = Query(..., description="作品ID，严格隔离"),
    chapter_id: Optional[int] = Query(None, description="可选：按章节过滤"),
    element_type: Optional[str] = Query(None, description="可选：按元素类型过滤(character/map/item)"),
):
    """
    获取指定作品的章节联动关系（严格按 novel_id 隔离）
    """
    rows = await CREATIVE.list_linkages(novel_id, chapter_id, element_type)
    return {"code": 0, "message": "success", "data": rows}


# ============================================================
# 10. 兼容端点（数据库迁移后旧表合并至新表，保留旧路由做兼容）
# ============================================================

def _causality_compat_aliases(events: list) -> list:
    """因果链兼容字段（4 个旧字段名）。仅 A 臂：对立分支已于 S4 删除，只剩这一条路径。"""
    for e in events:
        e["trigger_event"] = e.get("title", "")
        e["result_event"] = e.get("description", "")
        e["source_chapter_id"] = e.get("chapter", "")
        e["target_chapter_id"] = e.get("chapter", "")
    return events


def _emotion_compat_aliases(emotions: list) -> list:
    """情感曲线兼容字段（4 个旧字段名）。仅 A 臂：对立分支已于 S4 删除，只剩这一条路径。"""
    for e in emotions:
        e["curve_name"] = e.get("title", "")
        e["emotion_tags"] = e.get("emotion_type", "")
        e["intensity"] = e.get("emotion_intensity", 5)
        e["related_chapter"] = e.get("chapter", "")
    return emotions


@router.get("/causality/list")
async def get_causality_compat(novel_id: Union[int, str] = Query(...)):
    """兼容端点：因果链已合并至 timeline_events"""
    events = _causality_compat_aliases(await CREATIVE.list_timeline(str(novel_id)))
    return {"code": 0, "message": "success", "data": events, "total": len(events)}


@router.post("/causality")
async def create_causality_compat(request: CreateTimelineEventRequest):
    """兼容端点：创建因果链映射为创建时序事件"""
    return await create_timeline_event(request)


@router.put("/causality/{event_id}")
async def update_causality_compat(event_id: int, request: UpdateTimelineEventRequest):
    """兼容端点：更新因果链映射为更新时序事件"""
    return await update_timeline_event(event_id, request)


@router.delete("/causality/{event_id}")
async def delete_causality_compat(event_id: int):
    """兼容端点：删除因果链映射为删除时序事件"""
    return await delete_timeline_event(event_id)


@router.get("/truths/list")
async def get_truths_compat(novel_id: str = Query(...)):
    """兼容端点：真相文件已合并至 foreshadowings (is_truth_file=1)"""
    truths = await CREATIVE.list_foreshadowings(novel_id, 1)
    return {"code": 0, "message": "success", "data": truths, "total": len(truths)}


@router.post("/truths")
async def create_truth_compat(request: CreateForeshadowingRequest):
    """兼容端点：创建真相文件映射为创建伏笔(is_truth_file=1)"""
    # 强制设置 is_truth_file=1
    request.is_truth_file = 1
    return await create_foreshadowing(request)


@router.put("/truths/{truth_id}")
async def update_truth_compat(truth_id: int, request: UpdateForeshadowingRequest):
    """兼容端点：更新真相文件映射为更新伏笔"""
    return await update_foreshadowing(truth_id, request)


@router.delete("/truths/{truth_id}")
async def delete_truth_compat(truth_id: int):
    """兼容端点：删除真相文件映射为删除伏笔"""
    return await delete_foreshadowing(truth_id)


@router.get("/emotions/list")
async def get_emotions_compat(novel_id: str = Query(...)):
    """兼容端点：情感曲线已合并至 timeline_events (emotion_type IS NOT NULL)"""
    emotions = _emotion_compat_aliases(await CREATIVE.list_emotions(novel_id))
    return {"code": 0, "message": "success", "data": emotions, "total": len(emotions)}


@router.post("/emotions")
async def create_emotion_compat(request: CreateTimelineEventRequest):
    """兼容端点：创建情感曲线映射为创建时序事件"""
    return await create_timeline_event(request)


@router.put("/emotions/{event_id}")
async def update_emotion_compat(event_id: int, request: UpdateTimelineEventRequest):
    """兼容端点：更新情感曲线映射为更新时序事件"""
    return await update_timeline_event(event_id, request)


@router.delete("/emotions/{event_id}")
async def delete_emotion_compat(event_id: int):
    """兼容端点：删除情感曲线映射为删除时序事件"""
    return await delete_timeline_event(event_id)


# ============================================================
# ProseForge Voice Pack — /creative/voice/*
# ============================================================

class VoicePackValidateRequest(BaseModel):
    pack: Dict[str, Any]


def _voice_list_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """voice/list 的 data 组装点。仅 A 臂：对立分支已于 S5 删除，只剩这一条路径。

    服务侧 list_voice_packs() 只返回 {"pack_ids", "packs"}，端点契约里还有 count，
    放在一处组装 ⇒ 端点契约不会因为服务侧少一个字段而漂移。
    """
    ids = data["pack_ids"]
    return {"pack_ids": ids, "packs": data["packs"], "count": len(ids)}


@router.get("/voice/list")
async def list_voice_packs():
    """List all available voice packs."""
    # 服务侧是同步 @staticmethod，返回 dict——不能 await。
    return {"code": 0, "message": "success", "data": _voice_list_payload(CREATIVE.list_voice_packs())}


@router.get("/voice/packs/{pack_id}")
async def get_voice_pack(pack_id: str):
    """Get a specific voice pack by ID."""
    pack = CREATIVE.get_voice_pack(pack_id)  # 同步 @staticmethod，不能 await
    if pack:
        return {"code": 0, "message": "success", "data": pack}
    return {"code": -1, "message": f"Pack '{pack_id}' not found", "data": None}


@router.post("/voice/validate")
async def validate_voice_pack(req: VoicePackValidateRequest):
    """Validate a voice pack's structure."""
    return {"code": 0, "message": "success", "data": CREATIVE.validate_voice_pack(req.pack)}


@router.post("/voice/validate-all")
async def validate_all_voice_packs():
    """Validate all available voice packs."""
    return {"code": 0, "message": "success", "data": CREATIVE.validate_all_voice_packs()}


class VoicePackDistillRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60, description="文风卡名称")
    text: str = Field(..., min_length=1500, max_length=100000, description="用于蒸馏的长文本（1,500–100,000 字）")
    novel_id: Optional[str] = None


@router.post("/voice/distill")
async def distill_voice_pack(req: VoicePackDistillRequest):
    """长文三段抽样蒸馏永久文风卡（VoicePack），落盘 YAML 并返回可直接注入写作的提示词。"""
    import re
    import yaml
    from pathlib import Path
    from datetime import datetime

    raw = (req.text or "").strip()
    total_len = len(raw)
    if total_len < 1500:
        raise HTTPException(status_code=400, detail="样本至少需要 1,500 字才能稳定提炼文风特征")

    # 三段抽样：开头 / 中段 / 尾段各取最多 1,500 字
    seg_size = min(1500, total_len // 3)
    mid_start = max(0, (total_len - seg_size) // 2)
    sample_open = raw[:seg_size]
    sample_mid = raw[mid_start:mid_start + seg_size]
    sample_end = raw[max(0, total_len - seg_size):]

    # 客观统计特征（0 延迟保底）
    sentences = [s.strip() for s in re.split(r"[。！？!?…\n]+", raw) if len(s.strip()) >= 2]
    avg_sentence_len = round(sum(len(s) for s in sentences) / max(1, len(sentences)), 1)
    paras = [p.strip() for p in raw.splitlines() if p.strip()]
    avg_para_len = round(sum(len(p) for p in paras) / max(1, len(paras)), 1)
    dialogue_chars = sum(len(m) for m in re.findall(r"[“「\"][^”」\"\n]{1,300}[”」\"]", raw))
    dialogue_pct = round(min(100.0, (dialogue_chars / max(1, total_len)) * 100), 1)

    style_summary = (
        f"平均句长 {avg_sentence_len} 字，平均段长 {avg_para_len} 字，对话占比 {dialogue_pct}%；"
        f"{'短句疾节奏' if avg_sentence_len <= 18 else '中长句舒展叙述'}，"
        f"{'强对话驱动' if dialogue_pct >= 35 else '叙述与对话均衡'}。"
    )
    prompt_injection = (
        f"【挂载文风卡：{req.name.strip()}】\n"
        f"- 句式节奏：控制平均句长在 {int(avg_sentence_len)} 字左右，段落长度约 {int(avg_para_len)} 字。\n"
        f"- 对话密度：对话占比维持在 {int(dialogue_pct)}% 左右。\n"
        f"- 叙事质感：贴近样本的遣词与呼吸感，避免 AI 腔套话。"
    )

    # 尝试调用统一 LLM 网关提炼高阶文风指纹（失败则无损降级为客观特征版）
    try:
        from app.core.llm_helper import call_llm
        distill_prompt = (
            "你是资深文学风格分析师。请根据以下小说开篇、中段、尾段三处节选，"
            "用 180 字以内总结该作者的【叙事视角、句式节奏、对话风格、遣词习惯与禁用腔调】，"
            "直接输出可供写作模型遵守的中文风格指令，不要闲聊。\n\n"
            f"【开篇节选】\n{sample_open[:900]}\n\n"
            f"【中段节选】\n{sample_mid[:900]}\n\n"
            f"【尾段节选】\n{sample_end[:900]}"
        )
        llm_out = await call_llm(
            messages=[{"role": "user", "content": distill_prompt}],
            temperature=0.3,
            max_tokens=400,
        )
        llm_text = (llm_out or "").strip() if isinstance(llm_out, str) else ""
        if len(llm_text) >= 40:
            style_summary = llm_text[:320]
            prompt_injection = f"【挂载文风卡：{req.name.strip()}】\n{llm_text[:600]}"
    except Exception as e:
        logger.warning(f"[VoiceDistill] LLM 深度提炼降级为本地统计特征: {e}")

    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fa5_-]+", "_", req.name.strip()).strip("_")[:32] or "style"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    pack_id = f"custom_{slug}_{ts}"

    pack_dir = Path(__file__).resolve().parents[2] / "data" / "voice_packs"
    pack_dir.mkdir(parents=True, exist_ok=True)
    pack_path = pack_dir / f"{pack_id}.yaml"
    pack_payload = {
        "id": pack_id,
        "name": req.name.strip(),
        "created_at": datetime.now().isoformat(),
        "sample_chars": total_len,
        "metrics": {
            "avg_sentence_len": avg_sentence_len,
            "avg_para_len": avg_para_len,
            "dialogue_pct": dialogue_pct,
        },
        "style_summary": style_summary,
        "prompt_injection": prompt_injection,
    }
    pack_path.write_text(yaml.safe_dump(pack_payload, allow_unicode=True, sort_keys=False), encoding="utf-8")

    return {
        "code": 0,
        "message": "success",
        "data": pack_payload,
    }


# ============================================================
# ProseForge Outline Versioning — /creative/outline-versions/*
# ============================================================

class OutlineVersionAddRequest(BaseModel):
    novel_id: Union[int, str]
    content: str
    title: str = ""
    genre: str = ""
    style: str = ""
    tags: Optional[List[str]] = None


class OutlineVersionSwitchRequest(BaseModel):
    novel_id: Union[int, str]
    outline_id: str


class OutlineVersionDiffRequest(BaseModel):
    novel_id: Union[int, str]
    outline_id_1: str
    outline_id_2: str


class OutlineSimilarityRequest(BaseModel):
    title1: str = ""
    content1: str = ""
    genre1: str = ""
    style1: str = ""
    title2: str = ""
    content2: str = ""
    genre2: str = ""
    style2: str = ""


@router.post("/outline-versions/add")
async def add_outline_version(req: OutlineVersionAddRequest):
    """Add a new outline version."""
    result = await CREATIVE.add_outline_version(
        req.novel_id, req.content, req.title, req.genre, req.style, req.tags
    )
    return {"code": 0, "message": "success", "data": result}


@router.get("/outline-versions/list/{novel_id}")
async def list_outline_versions(novel_id: str):
    """List all outline versions for a novel."""
    result = await CREATIVE.list_outline_versions(novel_id)
    return {"code": 0, "message": "success", "data": result}


@router.get("/outline-versions/current/{novel_id}")
async def current_outline_version(novel_id: str):
    """Get the current active outline version."""
    result = await CREATIVE.current_outline_version(novel_id)
    return {"code": 0, "message": "success", "data": result}


@router.post("/outline-versions/switch")
async def switch_outline_version(req: OutlineVersionSwitchRequest):
    """Switch to a different outline version."""
    return {"code": 0, "message": "success", "data": await CREATIVE.switch_outline_version(req.novel_id, req.outline_id)}


@router.post("/outline-versions/diff")
async def diff_outline_versions(req: OutlineVersionDiffRequest):
    """Compare two outline versions."""
    result = await CREATIVE.diff_outline_versions(req.novel_id, req.outline_id_1, req.outline_id_2)
    return {"code": 0, "message": "success", "data": result}


@router.post("/outline-versions/rollback")
async def rollback_outline_version(req: OutlineVersionSwitchRequest):
    """Rollback an outline to its previous version."""
    return {"code": 0, "message": "success", "data": await CREATIVE.rollback_outline_version(req.novel_id, req.outline_id)}


@router.post("/outline-versions/similarity")
async def check_outline_similarity(req: OutlineSimilarityRequest):
    """Check similarity between two outlines."""
    result = CREATIVE.outline_similarity(
        req.title1, req.title2, req.content1, req.content2,
        req.genre1, req.genre2, req.style1, req.style2
    )
    return {"code": 0, "message": "success", "data": result}


# ============================================================
# ProseForge Story Contract — /creative/story/*
# ============================================================

class StoryContractRequest(BaseModel):
    novel_id: Union[int, str]
    chapter_no: int
    context_pack: Optional[Dict[str, Any]] = None


class StoryCommitRequest(BaseModel):
    novel_id: Union[int, str]
    chapter_no: int
    content: str
    title: str = ""


@router.get("/story/health/{novel_id}")
async def get_story_health(novel_id: str):
    """获取故事健康状态"""
    return {"code": 0, "message": "success", "data": await CREATIVE.story_health(novel_id)}


@router.post("/story/contract")
async def create_story_contract(req: StoryContractRequest):
    """生成章节写作合同"""
    contract = await CREATIVE.story_contract(req.novel_id, req.chapter_no, req.context_pack)
    return {"code": 0, "message": "success", "data": contract}


@router.post("/story/commit")
async def create_story_commit(req: StoryCommitRequest):
    """提交章节记录"""
    commit = await CREATIVE.story_commit(req.novel_id, req.chapter_no, req.content, req.title)
    return {"code": 0, "message": "success", "data": commit}


# ============================================================
# ProseForge Arc Checker — /creative/story/arc-check/*
# ============================================================

class ArcCheckRequest(BaseModel):
    novel_id: Union[int, str]
    min_chapter: int = 1
    max_chapter: Optional[int] = None
    check_types: Optional[List[str]] = None


@router.post("/story/arc-check")
async def run_arc_check(req: ArcCheckRequest):
    """Run cross-chapter arc consistency check."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_check(
        req.novel_id, req.min_chapter, req.max_chapter, req.check_types
    )}


@router.post("/story/arc-check/physical")
async def check_physical_continuity(req: ArcCheckRequest):
    """Check physical state continuity."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_physical(
        req.novel_id, req.min_chapter, req.max_chapter
    )}


@router.post("/story/arc-check/emotional")
async def check_emotional_continuity(req: ArcCheckRequest):
    """Check emotional state continuity."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_emotional(
        req.novel_id, req.min_chapter, req.max_chapter
    )}


@router.post("/story/arc-check/items")
async def check_item_continuity(req: ArcCheckRequest):
    """Check item arc continuity."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_items(
        req.novel_id, req.min_chapter, req.max_chapter
    )}


@router.post("/story/arc-check/promises")
async def check_promise_alignment(req: ArcCheckRequest):
    """Check promise alignment."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_promises(
        req.novel_id, req.min_chapter, req.max_chapter
    )}


@router.post("/story/arc-check/threads")
async def check_thread_dormancy(req: ArcCheckRequest):
    """Check plot thread dormancy."""
    return {"code": 0, "message": "success", "data": await CREATIVE.arc_threads(
        req.novel_id, req.min_chapter, req.max_chapter
    )}


# ============================================================
# ProseForge Pipeline — /creative/pipeline/*
# ============================================================

class ReviewRequest(BaseModel):
    content: str
    chapter_no: int = 0
    mode: str = "light"
    context: Optional[Dict[str, Any]] = None


@router.post("/pipeline/review")
async def run_pipeline_review(req: ReviewRequest):
    """运行多Agent审读"""
    result = await CREATIVE.pipeline_review(req.content, req.chapter_no, req.mode, req.context)
    return {"code": 0, "message": "success", "data": result}


class CrossReviewRequest(BaseModel):
    novel_id: str
    start_chapter: int = Field(1, ge=1)
    end_chapter: int = Field(3, ge=1)
    flagship_first3: bool = True
    every_20_transition: bool = False
    model_a: Optional[str] = None
    model_b: Optional[str] = None
    auto_fix: bool = False
    batch_chars: int = Field(9000, ge=2000, le=30000)
    max_units: int = Field(24, ge=1, le=80)
    session_id: Optional[str] = None


class CrossReviewRollbackRequest(BaseModel):
    novel_id: str
    chapter_id: str
    version: int = Field(..., ge=1)


@router.post("/pipeline/cross-review")
async def run_dual_model_cross_review(req: CrossReviewRequest):
    """双模型交叉终审（全文分批 + 真双模型 + 可选自动精修）。

    - 初审 A 与复核 B 默认取不同 provider；只有单模型时响应里 same_model=true。
    - 按 batch_chars 分段送审，不再每章只取前 1200 字。
    - auto_fix=true 时对复核确认项逐章精修：改前存快照、防劣化门禁、可回滚。
    - session_id 传入同一值时从已完成单元继续（断点续审）。
    """
    from app.services import cross_review_service

    try:
        data = await cross_review_service.run_cross_review(
            req.novel_id,
            start_chapter=req.start_chapter,
            end_chapter=req.end_chapter,
            model_a=req.model_a,
            model_b=req.model_b,
            auto_fix=req.auto_fix,
            every_20_transition=req.every_20_transition,
            flagship_first3=req.flagship_first3,
            batch_chars=req.batch_chars,
            max_units=req.max_units,
            session_id=req.session_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("[CrossReview] 终审失败: %s", exc)
        raise HTTPException(status_code=503, detail="双模型终审暂时不可用，请稍后再试")
    return {"code": 0, "message": "success", "data": data}


@router.get("/pipeline/cross-review/status/{session_id}")
async def get_cross_review_status(session_id: str):
    """终审会话进度（断点续审/前端轮询共用）。"""
    from app.services import cross_review_service

    session = await cross_review_service.load_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="终审会话不存在或已过期")
    return {"code": 0, "message": "success", "data": session}


@router.post("/pipeline/cross-review/rollback")
async def rollback_cross_review_chapter(req: CrossReviewRollbackRequest):
    """把章节正文还原到指定版本（精修后不满意一键还原）。"""
    from app.services import cross_review_service

    try:
        result = await cross_review_service.rollback_chapter(
            req.novel_id, req.chapter_id, req.version
        )
    except Exception as exc:
        logger.exception("[CrossReview] 回滚失败: %s", exc)
        raise HTTPException(status_code=503, detail="还原原稿暂时不可用，请稍后再试")
    if not result:
        raise HTTPException(status_code=404, detail="指定版本不存在")
    return {"code": 0, "message": "success", "data": result}


@router.post("/pipeline/run-unified")
async def run_unified_pipeline(request: dict):
    """Run unified pipeline: agents → guards → revision"""
    result = await CREATIVE.pipeline_run_unified(
        request.get("text", ""), request.get("chapter_no", 1),
        request.get("mode", "light"), request.get("novel_id", ""),
    )
    return {"success": True, "data": result}


# ============================================================
# ProseForge Revision — /creative/revision/*
# ============================================================

class FindingInput(BaseModel):
    source: str
    code: str
    severity: str = "warning"
    message: str
    evidence: str = ""
    suggestion: str = ""
    location: Optional[Dict[str, Any]] = None


class RevisionPlanRequest(BaseModel):
    text: str
    findings: List[FindingInput]


class RevisionExecuteRequest(BaseModel):
    text: str
    actions: List[Dict[str, Any]]
    # 章节上下文（可选）：带齐 novel_id + chapter_id 时，改写成功后顺带落一条版本快照
    # （pf_chapter_versions，source=revision）；不带则与旧行为完全一致（纯文本改写）。
    novel_id: Optional[str] = None
    chapter_id: Optional[str] = None
    revision_id: Optional[str] = None


class RevisionAdaptRequest(BaseModel):
    agent_output: Dict[str, Any]
    text: str


class RevisionFullRunRequest(BaseModel):
    text: str
    agent_output: Optional[Dict[str, Any]] = None
    findings: Optional[List[FindingInput]] = None


@router.post("/revision/adapt")
async def adapt_revision_findings(req: RevisionAdaptRequest):
    """Convert agent review output to Finding list."""
    return {"code": 0, "message": "success", "data": CREATIVE.revision_adapt(
        req.agent_output, req.text
    )}


@router.post("/revision/plan")
async def plan_revision(req: RevisionPlanRequest):
    """Convert findings to executable rewrite actions."""
    return {"code": 0, "message": "success", "data": CREATIVE.revision_plan(
        [f.model_dump() for f in req.findings], req.text
    )}


@router.post("/revision/execute")
async def execute_revision(req: RevisionExecuteRequest):
    """Apply rewrite actions to text."""
    data = CREATIVE.revision_execute(req.actions, req.text)

    # 改写成功 ⇒ 版本快照进 pf_chapter_versions（source=revision）。该调用永不抛：
    # 版本记录是附加资产，写失败只记 ERROR，绝不把已经成功的改写结果废掉。
    await chapter_versions.record_revision_snapshot(
        req.novel_id,
        req.chapter_id,
        str(data.get("revised_text") or ""),
        req.revision_id or "",
    )
    return {"code": 0, "message": "success", "data": data}


@router.post("/revision/full-run")
async def full_revision_run(req: RevisionFullRunRequest):
    """Full pipeline: adapt → plan → execute."""
    return {"code": 0, "message": "success", "data": CREATIVE.revision_full_run(
        req.text, req.agent_output,
        [f.model_dump() for f in req.findings] if req.findings else None,
    )}


# ============================================================
# ProseForge 多 Agent 审读 — /creative/proseforge-review
# ============================================================

class ProseForgeReviewRequest(BaseModel):
    novel_id: Union[int, str]
    chapter_id: str
    chapter_title: str
    chapter_content: str


@router.post("/proseforge-review")
async def start_proseforge_review(payload: ProseForgeReviewRequest):
    """
    ProseForge 增量/全量自适应审计端点。
    首次审读执行全量多 Agent 审读；后续修改自动差分比对，仅对变更部分做增量合并。
    """
    from app.services.ai_helper import AIService, DifferentialAuditor

    db = await get_db()
    try:
        # 1. 查询历史报告 + 旧正文快照
        old_report_data = None
        old_content = None
        async with db.execute(
            """SELECT summary, poisons, logic_holes, style_review, reviewed_content
               FROM review_reports WHERE chapter_id=? ORDER BY id DESC LIMIT 1""",
            (payload.chapter_id,),
        ) as cursor:
            row = await cursor.fetchone()

        if row:
            old_content = row[4] or ""
            try:
                old_report_data = {
                    "summary": row[0] or "",
                    "poisons": json.loads(row[1]) if row[1] else [],
                    "logic_holes": json.loads(row[2]) if row[2] else [],
                    "style_review": json.loads(row[3]) if row[3] else {},
                }
            except Exception:
                old_report_data = None

        # 2. 决策：增量 or 全量
        if old_report_data and old_content is not None:
            logger.info("[ProseForge] 发现历史审读记录，启动增量差分审计...")
            report_data = await DifferentialAuditor.incremental_review(
                old_content=old_content,
                new_content=payload.chapter_content,
                old_report=old_report_data,
            )
            report_data["summary"] = f"[增量] {report_data.get('summary', '')}"
        else:
            logger.info("[ProseForge] 首次审读，启动全量多 Agent 审读...")
            report_data = await AIService.proseforge_review_chapter(
                payload.chapter_title, payload.chapter_content,
            )

        # 3. 持久化：存储报告 + 当前正文快照（供下次增量使用）
        now = datetime.now().isoformat()
        cursor = await db.execute(
            """INSERT INTO review_reports
               (novel_id, chapter_id, review_type, summary, poisons, logic_holes,
                style_review, reviewed_content, created_at)
               VALUES (?, ?, 'full', ?, ?, ?, ?, ?, ?)""",
            (payload.novel_id, payload.chapter_id,
             report_data.get("summary", ""),
             json.dumps(report_data.get("poisons", []), ensure_ascii=False),
             json.dumps(report_data.get("logic_holes", []), ensure_ascii=False),
             json.dumps(report_data.get("style_review", {}), ensure_ascii=False),
             payload.chapter_content,
             now),
        )
        await db.commit()
        report_id = cursor.lastrowid

        return {
            "code": 0, "success": True,
            "data": {"id": report_id, **report_data},
        }
    except Exception as e:
        logger.error(f"ProseForge 质控审读失败: {e}")
        raise HTTPException(status_code=500, detail=f"质控审读失败: {str(e)}")
    finally:
        await db.close()


@router.get("/proseforge-review/{chapter_id}")
async def get_chapter_review_report(chapter_id: str):
    """获取章节最新审读报告"""
    report = await CREATIVE.chapter_review(chapter_id)
    if not report:
        return {"code": 0, "success": True, "data": None, "message": "该章节尚未审读"}
    return {"code": 0, "success": True, "data": report}


# ============================================================
# 18. V10 增量：异常聚合 + 预览沙盒 + 融合提炼
# ============================================================

# ========== V10 增量：异常聚合 + 预览沙盒 + 融合提炼 ==========

@router.get("/all-anomalies/{novel_id}")
async def get_all_anomalies(novel_id: str):
    """V10: 全局异常聚合查询"""
    try:
        result = await CREATIVE.all_anomalies(novel_id)
        return {"success": True, "data": result}
    except Exception as e:
        logger.error(f"[V10] 异常聚合失败: {e}")
        return {"success": False, "msg": f"异常聚合失败: {str(e)}", "data": None}


@router.post("/revision/apply-preview")
async def apply_preview_slot(novel_id: int, chapter_id: str, slot_id: str = ""):
    """V10: 应用预览沙盒槽位的内容到主表

    预览沙盒不直接写主表，必须用户点击 apply-preview 后才写入 chapters。

    slot_id 为动态会话 UUID（彻底隔离并发草稿）；为空时读兼容：
    自动选取该小说最新的预览槽位（兼容旧的固定 '-1' 槽位与新的 UUID 槽位）。
    """
    return await CREATIVE.apply_preview_slot(novel_id, chapter_id, slot_id)


@router.post("/revision/fuse")
async def fuse_drafts(payload: dict):
    """V10: 多方案融合提炼"""
    from app.services.proseforge.revision.draft_synthesizer import DraftSynthesizer
    try:
        candidates = payload.get("candidates", []) or []
        chapter_context = payload.get("chapter_context", "") or ""
        novel_id = payload.get("novel_id")

        if not candidates or len(candidates) < 2:
            return {"success": False, "msg": "至少需要2个候选方案"}

        result = await DraftSynthesizer.synthesize(
            candidates=candidates,
            chapter_context=chapter_context,
            novel_id=novel_id,
        )
        return {"success": True, "data": result}
    except Exception as e:
        logger.error(f"[V10] 多方案融合失败: {e}")
        return {"success": False, "msg": f"融合失败: {str(e)}"}


@router.post("/swarm/debate/start")
async def start_swarm_debate(payload: dict):
    """
    V1 优化：启动辩论时冻结当前 activeModel 为 snapshot，确保旧 debate 不随默认模型漂移
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from app.core.database import get_standalone_db
    from app.core.llm_helper import load_model_config
    import asyncio

    novel_id = payload.get("novel_id", 0)
    topic = payload.get("topic", "")
    chapter_content = payload.get("chapter_content", "")  # 临时引用的章节正文，供内阁讨论使用

    if not topic:
        return {"success": False, "error": "辩论议题不能为空"}

    try:
        # 解析当前 activeModel 快照（安全：仅持久化 provider/model 标识，不持久化明文凭证）
        # 正确模型：Snapshot = provider + model_id + model_name + credential reference（keyId）
        # 运行时：snapshot → resolve_model_credentials() → 当前安全凭证池 → LLM
        # 严禁：snapshot_api_key = 真实 Key 明文
        cfg = load_model_config()
        active_id = cfg.get("activeModelId") or cfg.get("defaultModelId") or ""
        snap_provider = snap_model_id = snap_base_url = snap_model_name = ""
        snap_key_id = ""
        for m in cfg.get("models", []):
            if m.get("id") == active_id:
                snap_provider = m.get("provider", "")
                snap_model_id = m.get("modelId") or m.get("id", "")
                snap_base_url = m.get("baseUrl", "")
                snap_model_name = m.get("name") or snap_model_id
                # 仅存储 keyId 作为凭证引用，不存储明文 Key
                try:
                    keys = m.get("apiKeys") or []
                    if keys:
                        # 取首个启用 key 的 keyId
                        for k in keys:
                            if k.get("enabled", True) and k.get("keyId"):
                                snap_key_id = k.get("keyId")
                                break
                        if not snap_key_id and keys[0].get("keyId"):
                            snap_key_id = keys[0].get("keyId")
                except Exception as exc:
                    logger.debug("[Creative] Suppressed: %s", exc)
                break
        # 幂等迁移：确保 snapshot 列存在（snapshot_api_key 已废弃保留兼容但不写入真实凭证）
        db = await get_standalone_db("app")
        try:
            for col, typ in [
                ("snapshot_provider", "TEXT DEFAULT ''"),
                ("snapshot_model_id", "TEXT DEFAULT ''"),
                ("snapshot_api_key", "TEXT DEFAULT ''"),  # DEPRECATED: 已废弃，不再写入明文，仅兼容旧库
                ("snapshot_base_url", "TEXT DEFAULT ''"),
                ("snapshot_model_name", "TEXT DEFAULT ''"),
                ("snapshot_key_id", "TEXT DEFAULT ''"),
                ("chapter_content", "TEXT DEFAULT ''"),  # 临时引用的章节正文，供内阁讨论使用
            ]:
                try:
                    await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ}")
                except Exception as exc:
                    logger.debug("[Creative] Suppressed: %s", exc)
        except Exception as exc:
            logger.debug("[Creative] Suppressed: %s", exc)
        await db.commit()
        # 安全加固：清理历史遗留明文凭证（若旧版本已写入 snapshot_api_key 明文）
        try:
            await db.execute("UPDATE sw_debates SET snapshot_api_key='' WHERE snapshot_api_key IS NOT NULL AND snapshot_api_key!=''")
            await db.commit()
        except Exception as exc:
            logger.debug("[Creative] Suppressed: %s", exc)
        # 安全：snapshot_api_key 恒为空字符串，不持久化真实凭证
        cursor = await db.execute(
            # 10 列 ⇄ 10 值：8 个占位符 + 两个字面量（status='debating'、snapshot_api_key=''）。
            # 曾经多写了一个 '?'（9 占位/11 值）⇒ 「11 values for 10 columns」，启动评审团必失败。
            "INSERT INTO sw_debates (novel_id, topic, status, snapshot_provider, snapshot_model_id, snapshot_api_key, snapshot_base_url, snapshot_model_name, snapshot_key_id, chapter_content) VALUES (?, ?, 'debating', ?, ?, '', ?, ?, ?, ?)",
            (novel_id, topic, snap_provider, snap_model_id, snap_base_url, snap_model_name, snap_key_id, chapter_content or '')
        )
        await db.commit()
        debate_id = cursor.lastrowid
    except Exception as e:
        # 内部错误码/表名/列数绝不回显给用户（界面文案纪律）：日志留全量，界面给中性一句话。
        logger.exception("[SwarmRoundtable] 启动评审团失败")
        return {"success": False, "error": "启动会议失败，请稍后再试"}
    finally:
        await db.close()

    # V1：不再自动异步跑完4轮，改为由前端单步/流式驱动；保留兼容：若调用方期望自动跑可手动 step
    # 为兼容旧自动流程，若 snapshot 为空则回退旧行为（不破坏）
    # 此处不自动 create_task，避免与单步 CAS 冲突
    return {"success": True, "debate_id": debate_id, "message": "圆桌辩论已启动", "snapshot": {"provider": snap_provider, "model_id": snap_model_id, "model_name": snap_model_name}}


# ============================================================
# V13.1 4D 时空分支引擎 API（SpatiotemporalEngine）
# 分支概念唯一现役实现在此（timeline_branches + 剧情沙盘推演）；
# m2_12 What-If 内核 / m2_15 剧情模拟 API 已于 2026-12-20 m2 处置批A
# 整组下线（空基线伪推演、与本域重复两套分支），不要再复活平行分支域。
# ============================================================

@router.post("/world/branches")
async def create_timeline_branch(payload: dict):
    """
    V13.1 创建一条新的平行时间线分支
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine

    try:
        novel_id = int(payload.get("novel_id", 0))
        branch_id = payload.get("branch_id", f"branch_{novel_id}_{int(__import__('time').time())}")
        branch_name = payload.get("branch_name", "未命名分支")
        parent_branch_id = payload.get("parent_branch_id")
        split_chapter_no = int(payload.get("split_chapter_no", 0))

        result = await SpatiotemporalEngine.create_timeline_branch(
            novel_id=novel_id,
            branch_id=branch_id,
            branch_name=branch_name,
            parent_branch_id=parent_branch_id,
            split_chapter_no=split_chapter_no
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/world/branches")
async def list_timeline_branches(novel_id: str = Query(...)):
    """
    V13.1 获取指定小说的所有平行时间线分支
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine

    try:
        branches = await SpatiotemporalEngine.list_timeline_branches(novel_id)
        return {"success": True, "branches": branches}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/world/facts")
async def add_spatiotemporal_fact(payload: dict):
    """
    V13.1 向指定时间线分支写入一条 4D 时空事实
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine

    try:
        result = await SpatiotemporalEngine.add_spatiotemporal_fact(
            novel_id=int(payload.get("novel_id", 0)),
            branch_id=payload.get("branch_id", ""),
            entity_type=payload.get("entity_type", "character"),
            entity_id=payload.get("entity_id", ""),
            attribute_name=payload.get("attribute_name", "status"),
            attribute_value=payload.get("attribute_value", ""),
            valid_from_chapter=int(payload.get("valid_from_chapter", 1)),
            valid_to_chapter=int(payload.get("valid_to_chapter", 9999))
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/world/detect-contradictions")
async def detect_temporal_contradictions(payload: dict):
    """
    V13.1 时空守卫质检：检测正文中是否存在与当前世界线矛盾的时空悖论
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine

    try:
        novel_id = int(payload.get("novel_id", 0))
        branch_id = payload.get("branch_id", "branch_main")
        current_chapter_no = int(payload.get("current_chapter_no", 1))
        text = payload.get("text", "")

        contradictions = await SpatiotemporalEngine.detect_temporal_contradictions(
            novel_id=novel_id,
            branch_id=branch_id,
            current_chapter_no=current_chapter_no,
            text=text
        )
        return {"success": True, "contradictions": contradictions}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/world/detect-contradictions/batch")
async def detect_contradictions_batch(payload: dict):
    """
    V23 批量一致性检查（M2 创作控制）：对指定章节范围逐章跑时空守卫质检，
    纯规则引擎（零 LLM 成本）。返回按章节分组的结果，供 M2ControlDrawer 批量扫描。

    payload:
        novel_id: 小说 id
        branch_id: 时间线分支 id（默认 branch_main）
        chapter_nos: 章节号列表（缺省=全书前 max_chapters 章）
        max_chapters: 未指定 chapter_nos 时最多扫描的章节数（默认 50，保护大书）
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine
    from app.core.database import get_standalone_db

    try:
        novel_id = int(payload.get("novel_id", 0))
        branch_id = payload.get("branch_id", "branch_main") or "branch_main"
        chapter_nos = payload.get("chapter_nos") or []
        max_chapters = int(payload.get("max_chapters", 50))

        db = await get_standalone_db("app")
        try:
            if chapter_nos:
                placeholders = ",".join(["?"] * len(chapter_nos))
                cursor = await db.execute(
                    f"SELECT id, chapter_number, title, content FROM chapters "
                    f"WHERE novel_id = ? AND chapter_number IN ({placeholders}) "
                    f"ORDER BY chapter_number ASC",
                    [str(novel_id)] + [int(n) for n in chapter_nos],
                )
            else:
                cursor = await db.execute(
                    "SELECT id, chapter_number, title, content FROM chapters "
                    "WHERE novel_id = ? ORDER BY chapter_number ASC LIMIT ?",
                    (str(novel_id), max_chapters),
                )
            rows = await cursor.fetchall()
            await cursor.close()
        finally:
            await db.close()

        results: list[dict] = []
        checked = 0
        for row in rows:
            text = (row["content"] or "").strip()
            if not text:
                continue
            checked += 1
            contradictions = await SpatiotemporalEngine.detect_temporal_contradictions(
                novel_id=novel_id,
                branch_id=branch_id,
                current_chapter_no=int(row["chapter_number"]),
                text=text[:20000],  # 单章限长，防超大章节拖慢
            )
            results.append({
                "chapter_no": row["chapter_number"],
                "chapter_title": row["title"],
                "contradictions": contradictions,
                "has_issue": len(contradictions) > 0,
            })

        return {
            "success": True,
            "branch_id": branch_id,
            "checked": checked,
            "results": results,
            "issue_count": sum(1 for r in results if r["has_issue"]),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/world/resolve-state")
async def resolve_active_world_state(payload: dict):
    """
    V13.1 解析当前章节在特定世界线上的真实事实地图
    """
    from app.services.spatiotemporal_engine import SpatiotemporalEngine

    try:
        novel_id = int(payload.get("novel_id", 0))
        branch_id = payload.get("branch_id", "branch_main")
        current_chapter_no = int(payload.get("current_chapter_no", 1))

        world_state = await SpatiotemporalEngine.resolve_active_world_state(
            novel_id=novel_id,
            branch_id=branch_id,
            current_chapter_no=current_chapter_no
        )
        return {"success": True, "world_state": world_state}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# V13.2 单步辩论 + 天神神谕 + 议员禁言 API (V1 增强)
# ============================================================

@router.post("/swarm/debate/{debate_id}/step")
async def step_swarm_debate(debate_id: int, payload: dict = None):
    """
    V13.2 单步推进圆桌辩论。可选传入 user_oracle 作为最高神谕强行干预讨论方向。
    V1：底层已加入 CAS 并发保护与 snapshot 解析，错误带 error_type
    """
    from app.services.swarm_roundtable import SwarmRoundtable

    try:
        novel_id = int(payload.get("novel_id", 0)) if payload else 0
        user_oracle = payload.get("user_oracle") if payload else None

        result = await SwarmRoundtable.step_debate(
            novel_id=novel_id,
            debate_id=debate_id,
            user_oracle=user_oracle
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e), "error_type": "UNKNOWN"}


@router.post("/swarm/debate/{debate_id}/step/stream")
async def step_swarm_debate_stream(debate_id: int, payload: dict = None):
    """
    V1 新增：流式单步推进 SSE
    事件: status | agent_started | chunk | agent_completed | error | complete
    chunk 仅展示，agent_completed 才落库
    """
    from app.services.swarm_roundtable import SwarmRoundtable
    from fastapi.responses import StreamingResponse
    import json as _json

    novel_id = int(payload.get("novel_id", 0)) if payload else 0
    user_oracle = payload.get("user_oracle") if payload else None

    async def _gen():
        async for ev in SwarmRoundtable.step_debate_stream(novel_id=novel_id, debate_id=debate_id, user_oracle=user_oracle):
            yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control":"no-cache","Connection":"keep-alive","X-Accel-Buffering":"no"})


@router.post("/swarm/debate/{debate_id}/intervene")
async def intervene_swarm_debate(debate_id: int, payload: dict):
    """
    V13.2 天神神谕注入：作者直接输入神谕 Prompt，强行扭转整场辩论的演向。
    """
    from app.services.swarm_roundtable import SwarmRoundtable

    try:
        novel_id = int(payload.get("novel_id", 0))
        oracle = payload.get("oracle", "")

        result = await SwarmRoundtable.step_debate(
            novel_id=novel_id,
            debate_id=debate_id,
            user_oracle=oracle
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e), "error_type": "UNKNOWN"}


@router.post("/swarm/debate/{debate_id}/mute")
async def mute_swarm_agent(debate_id: int, payload: dict):
    """
    V13.2 议员禁言/解除禁言：更新被禁言的议员列表。
    V1：mute 不死锁，全部 mute 正常 completed，ChiefEditor 不被意外跳过（由 _pick_next_agent 保证）
    """
    from app.services.swarm_roundtable import SwarmRoundtable

    try:
        silenced_list = payload.get("silenced_list", [])

        result = await SwarmRoundtable.update_silenced_agents(
            debate_id=debate_id,
            silenced_list=silenced_list
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e), "error_type": "UNKNOWN"}


@router.get("/swarm/debate/{debate_id}/history")
async def get_debate_history(debate_id: int):
    """
    V1 修复：返回 is_oracle + snapshot，确保前端神谕高亮与模型展示一致
    """
    from app.core.database import get_standalone_db

    try:
        db = await get_standalone_db("app")
        try:
            # 幂等确保 is_oracle 列存在
            try:
                await db.execute("ALTER TABLE sw_debate_messages ADD COLUMN is_oracle INTEGER DEFAULT 0")
                await db.commit()
            except Exception as exc:
                logger.debug("[Creative] Suppressed: %s", exc)
            for col, typ in [
                ("snapshot_provider", "TEXT DEFAULT ''"),
                ("snapshot_model_id", "TEXT DEFAULT ''"),
                ("snapshot_api_key", "TEXT DEFAULT ''"),
                ("snapshot_base_url", "TEXT DEFAULT ''"),
                ("snapshot_model_name", "TEXT DEFAULT ''"),
            ]:
                try:
                    await db.execute(f"ALTER TABLE sw_debates ADD COLUMN {col} {typ}")
                except Exception as exc:
                    logger.debug("[Creative] Suppressed: %s", exc)
            await db.commit()

            cursor = await db.execute(
                """SELECT id, agent_name, avatar_color, content, round_number, is_oracle, created_at
                   FROM sw_debate_messages
                   WHERE debate_id = ?
                   ORDER BY round_number ASC, id ASC""",
                (debate_id,)
            )
            rows = await cursor.fetchall()

            cursor2 = await db.execute(
                "SELECT topic, status, active_round, silenced_agents, snapshot_provider, snapshot_model_id, snapshot_model_name FROM sw_debates WHERE id = ?",
                (debate_id,)
            )
            debate = await cursor2.fetchone()
        finally:
            await db.close()

        messages = [
            {
                "id": row["id"],
                "agent_name": row["agent_name"],
                "color": row["avatar_color"] or "#7c5cfc",
                "content": row["content"],
                "round_number": row["round_number"],
                "is_oracle": int(row["is_oracle"]) if "is_oracle" in row.keys() and row["is_oracle"] is not None else 0,
                "created_at": row["created_at"]
            }
            for row in rows
        ]

        return {
            "success": True,
            "topic": debate["topic"] if debate else "",
            "status": debate["status"] if debate else "unknown",
            "active_round": debate["active_round"] if debate and "active_round" in debate.keys() else 0,
            "silenced_agents": json.loads(debate["silenced_agents"]) if debate and "silenced_agents" in debate.keys() and debate["silenced_agents"] else [],
            "snapshot": {
                "provider": debate["snapshot_provider"] if debate and "snapshot_provider" in debate.keys() else "",
                "model_id": debate["snapshot_model_id"] if debate and "snapshot_model_id" in debate.keys() else "",
                "model_name": debate["snapshot_model_name"] if debate and "snapshot_model_name" in debate.keys() else "",
            } if debate else None,
            "messages": messages
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# V14.0 多智能体集群协同正文共创引擎 API
# ============================================================

class CoDraftRequest(BaseModel):
    chapter_no: int
    instruction: str


class FeedbackRequest(BaseModel):
    novel_id: int
    text: str


@router.post("/swarm/co-draft")
async def execute_swarm_co_draft_endpoint(novel_id: int, payload: CoDraftRequest):
    """
    V14.0 新增：多智能体协作共创大纲与正文，写入 -1 预览沙盒。
    依次调度 Plot, Character, Prose, ChiefEditor 4 级 Agent 完成从大纲到正文的生成。
    """
    from app.services.swarm_co_draft import SwarmCoDraftEngine
    try:
        result = await SwarmCoDraftEngine.execute_co_draft(
            novel_id=novel_id,
            chapter_no=payload.chapter_no,
            instruction=payload.instruction
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.post("/feedback/analyze")
async def post_writing_state_feedback_endpoint(payload: FeedbackRequest):
    """
    V14.0 新增：实时写作状态感知与自适应内稳态反馈。
    分析输入文本，如果异常评分 < 70，自动触发 AGI 确定性跌落与 WS 警报推送。
    """
    from app.services.proactive_feedback import ProactiveFeedbackEngine
    try:
        result = await ProactiveFeedbackEngine.analyze_writing_state(
            novel_id=payload.novel_id,
            text=payload.text
        )
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# 物品轨迹 /creative/item-trajectories（事实核查引擎第5类MCP资源）
# ============================================================

class CreateItemTrajectoryRequest(BaseModel):
    novel_id: int
    item_id: Optional[int] = None  # 关联 items.id（改名不断链）
    item_name: str
    description: Optional[str] = ""
    current_holder: Optional[str] = ""
    current_location: Optional[str] = ""
    status: Optional[str] = "active"
    first_chapter: Optional[str] = ""
    last_chapter: Optional[str] = ""


class UpdateItemTrajectoryRequest(BaseModel):
    item_name: Optional[str] = None
    description: Optional[str] = None
    current_holder: Optional[str] = None
    current_location: Optional[str] = None
    status: Optional[str] = None
    first_chapter: Optional[str] = None
    last_chapter: Optional[str] = None


class AppendTrajectoryEventRequest(BaseModel):
    novel_id: Optional[Union[int, str]] = None  # 归属校验（给了才验）
    chapter: str
    holder: Optional[str] = ""
    location: Optional[str] = ""
    event: Optional[str] = ""
    status: Optional[str] = ""


@router.get("/item-trajectories/list")
async def get_item_trajectory_list(novel_id: str = Query(...)):
    """获取物品轨迹列表"""
    try:
        trajectories = await CREATIVE.list_item_trajectories(novel_id)
    except Exception as e:
        logger.error(f"获取物品轨迹列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": {"trajectories": trajectories, "total": len(trajectories)}}


@router.post("/item-trajectories")
async def create_item_trajectory(request: CreateItemTrajectoryRequest):
    """创建物品轨迹档案"""
    try:
        data = await CREATIVE.create_item_trajectory(request.model_dump())
    except Exception as e:
        logger.error(f"创建物品轨迹失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": data}


@router.put("/item-trajectories/{trajectory_id}")
async def update_item_trajectory(trajectory_id: int, request: UpdateItemTrajectoryRequest):
    """更新物品轨迹基本信息"""
    try:
        data = await CREATIVE.update_item_trajectory(trajectory_id, request.model_dump(exclude_none=True))
    except Exception as e:
        logger.error(f"更新物品轨迹失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": data}


@router.post("/item-trajectories/{trajectory_id}/events")
async def append_trajectory_event(trajectory_id: int, request: AppendTrajectoryEventRequest):
    """追加物品状态演变事件，并同步刷新当前持有者/位置/最后登场章节"""
    try:
        data = await CREATIVE.append_item_trajectory_event(trajectory_id, request.model_dump())
    except CreativeNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"追加物品轨迹事件失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": data}


@router.delete("/item-trajectories/{trajectory_id}")
async def delete_item_trajectory(trajectory_id: int):
    """删除物品轨迹档案"""
    try:
        data = await CREATIVE.delete_item_trajectory(trajectory_id)
    except Exception as e:
        logger.error(f"删除物品轨迹失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    return {"code": 0, "message": "success", "data": data}


# ============================================================
# AI 实体提取与可信落盘 /creative/extract-entities（V22.8 后台异步版）
#
# V22.7 同步版在一次 HTTP 内完成「读全书→单次 LLM→等审批→落库」，
# 百万字小说必然超时。V22.8 改造为：
#   POST 立即返回 task_id → 后台分块并发提取（增量游标）→
#   完成后经 TrustDialog 推送审批（全局抽屉任意页面可弹）→
#   ACCEPTED 才落库并推进游标 → WS 通知前端刷新。
# 红线不变：严禁静默改库，任何写入必须经 trust_dialog_manager 审批。
# ============================================================

import asyncio

EXTRACT_CHUNK_CHARS = 80000        # 单块最大字符数（LLM 上下文安全水位）
EXTRACT_MAX_CHUNKS = 20            # 单次任务最大分块数（约 160 万字兜底）
EXTRACT_LLM_CONCURRENCY = 2        # 分块 LLM 并发度
EXTRACT_APPROVAL_TIMEOUT = 600.0   # 审批等待窗口（秒），后台任务给足写作中处理时间
EXTRACT_EST_SECONDS_PER_CHUNK = 45 # 单块耗时估算（用于前端预期管理）

_EXTRACT_SYSTEM_PROMPT_DEFAULT = (
"你是小说设定档案管理员。通读正文，提取两类结构化实体，只输出 JSON：\n"
    '{"characters": [{"name": "角色名", "personality": "人设标签，逗号分隔（如：冷静, 自律）"}],\n'
    ' "items": [{"item_name": "道具名", "current_holder": "当前持有者", '
    '"current_location": "当前所在位置", "status": "active|destroyed|lost"}]}\n'
    "要求：\n"
    "- characters 只收录【有名字的出场角色】，personality 概括其言行风格\n"
    "- 角色名规则（必须严格遵守，否则会被自动过滤）：\n"
    "  · 中文名 2-4 字，首字为姓氏（如张三、萧云、林黛玉）\n"
    "  · 末字为地点后缀（城/山/谷/门/宗/阁/殿/宫/国/州/湖/河/关/塔/寺/院/林/海/镇/村/寨）的不是角色，是地名\n"
    "  · 禁止将叙事片段当角色名：只见/但见/忽见/却见/怒吼/咆哮/低吼/怎么/没人/谁知/还是/刚要/二话不\n"
    "  · 禁止将代词/虚词开头的词当角色名：我/你/他/她/它/这/那/谁/没/不/就/只/又/也/还\n"
    "  · 禁止将动作后缀结尾的词当角色名：说道/问道/笑道/怒道/点头/摇头/一愣/一惊/无语/无奈\n"
    "  · 禁止将纯虚词组合当角色名（如\"的就是\"\"了是吗\"）\n"
    "- items 只收录对剧情有影响的关键道具，status 按最后一次出现时的状态判定：\n"
    "  active=完好在场，destroyed=已被损毁/销毁/炸毁/消耗，lost=已遗失/下落不明\n"
    "- 道具名必须是正式命名（如\"诛仙剑\"\"乾坤圈\"），禁止用通用名词（如\"剑\"\"丹药\"\"灵石\"）\n"
    "- 不要输出 JSON 以外的任何文字"
)

# 任务注册表：novel_id → 任务状态（单用户本地应用，进程内存即可；重启后走增量重跑）
_extraction_tasks: Dict[str, Dict[str, Any]] = {}


class ExtractEntitiesRequest(BaseModel):
    novel_id: Union[int, str]
    force_full: bool = False  # True = 忽略增量游标，全量重扫


def _normalize_novel_id(raw: Any) -> str:
    """作品 id 既可能是纯数字（本地创建），也可能带前缀（如 fanqie_71430…，导入/下载作品）；统一按字符串处理，仅拒绝空值与危险字符。"""
    nid = str(raw if raw is not None else '').strip()
    if not nid or not re.fullmatch(r'[A-Za-z0-9_.\-]{1,64}', nid):
        raise HTTPException(status_code=400, detail="novel_id 格式不正确")
    return nid


def _build_extract_chunks(chapters: List[Dict[str, Any]]) -> List[str]:
    """按章拼接分块：单块不超过 EXTRACT_CHUNK_CHARS，超长单章独立成块"""
    chunks: List[str] = []
    current = ""
    for ch in chapters:
        ch_title = ch.get("title") or f"第{ch.get('chapter_number')}章"
        content = ch.get("content", "") or ""
        piece = f"\n\n=== {ch_title} ===\n{content}"
        if current and len(current) + len(piece) > EXTRACT_CHUNK_CHARS:
            chunks.append(current)
            current = piece
        else:
            current += piece
    if current:
        chunks.append(current)
    return chunks[:EXTRACT_MAX_CHUNKS]


async def _llm_extract_chunk(chunk_text: str, semaphore: asyncio.Semaphore) -> Dict[str, Any]:
    """单块 LLM 提取（统一网关，低温保证 JSON 稳定）；解析失败返回空结果不中断整体"""
    from app.core.llm_helper import call_llm
    from app.core.model_queue import tracked as _mq_tracked
    response = None
    async with semaphore, _mq_tracked("导入识别（全书设定抽取）"):
        # 瞬时传输层异常（如 httpcore HTTP/2 并发流竞态 KeyError(stream_id)）重试一次，
        # 重试走新连接可恢复；两次都失败才抛给上层分块容错
        for attempt in (1, 2):
            try:
                response = await call_llm(
                    messages=[
                        {"role": "system", "content": get_prompt("extract_system", _EXTRACT_SYSTEM_PROMPT_DEFAULT)},
                        {"role": "user", "content": chunk_text},
                    ],
                    temperature=0.1,
                    max_tokens=8192,
                )
                break
            except Exception as e:
                if attempt >= 2:
                    raise
                logger.warning(
                    f"[extract_entities] 分块 LLM 调用异常（{type(e).__name__}: {e}），重试第 2 次")
                await asyncio.sleep(2)
    json_str = (response or "").strip()
    code_start = json_str.find('{')
    code_end = json_str.rfind('}')
    if code_start == -1 or code_end == -1:
        logger.warning("[extract_entities] 分块未返回有效 JSON，已跳过该块")
        return {"characters": [], "items": []}
    try:
        parsed = json.loads(json_str[code_start:code_end + 1])
    except json.JSONDecodeError as e:
        logger.warning(f"[extract_entities] 分块 JSON 解析失败，已跳过该块: {e}")
        return {"characters": [], "items": []}
    return {
        "characters": parsed.get("characters", []) or [],
        "items": parsed.get("items", []) or [],
    }


async def _broadcast_extract_event(action: str, data: Dict[str, Any]) -> None:
    """任务结果 WS 通知（通道不可用时仅记日志，不影响任务状态）"""
    try:
        from app.services.proactive_conversation import proactive_system
        await proactive_system.broadcast_raw({"action": action, "data": data})
    except Exception as e:
        logger.warning(f"[extract_entities] WS 通知失败（{action}）: {e}")


async def _run_extraction(novel_id: str, chapters: List[Dict[str, Any]], new_cursor: int) -> None:
    """后台提取任务主体：分块 map → 合并 reduce → 审批 → 落库 → 推进游标"""
    task = _extraction_tasks[novel_id]
    try:
        # ---- 1. 分块并发 LLM 提取（map）----
        chunks = _build_extract_chunks(chapters)
        task["total_chunks"] = len(chunks)
        semaphore = asyncio.Semaphore(EXTRACT_LLM_CONCURRENCY)

        async def _worker(idx: int, text: str):
            try:
                result = await _llm_extract_chunk(text, semaphore)
            except Exception:
                # 单块异常不炸全局：其余分块已消耗的 Token 结果仍然有效，完整堆栈落日志便于定位
                logger.exception(f"[extract_entities] 分块 {idx + 1}/{len(chunks)} 提取异常，已跳过该块")
                result = {"characters": [], "items": []}
            task["done_chunks"] += 1
            return idx, result

        raw_results = await asyncio.gather(*(_worker(i, c) for i, c in enumerate(chunks)))
        ordered = [r for _, r in sorted(raw_results, key=lambda x: x[0])]

        # ---- 2. 纯代码合并（reduce，零额外 Token）----
        # 角色：按名去重，personality 取首个非空（早期章节定人设）
        # 道具：按名合并，后块快照覆盖前块（最新章节状态为准）
        # V24.0: 落库前用 character_name_validator 强校验角色名,过滤 LLM 误提取的叙事片段/地名
        from app.services.character_name_validator import is_valid_character_name

        # 通用名词黑名单(道具名不得为这些单字/泛指)
        _ITEM_GENERIC_BLACKLIST = frozenset((
            "剑", "刀", "枪", "棍", "棒", "鞭", "弓", "箭", "盾", "甲",
            "丹药", "灵石", "灵草", "灵药", "法宝", "兵器", "武器", "防具",
            "玉简", "玉佩", "令牌", "信物", "宝物", "宝典", "秘籍",
        ))

        def _is_valid_item_name(name: str) -> bool:
            """道具名基本校验:长度>=2,非通用名词,非纯虚词。"""
            if not name or len(name) < 2 or len(name) > 20:
                return False
            if name in _ITEM_GENERIC_BLACKLIST:
                return False
            return True

        merged_chars: Dict[str, str] = {}
        merged_items: Dict[str, Dict[str, str]] = {}
        rejected_chars = 0
        rejected_items = 0
        for result in ordered:
            for c in result["characters"]:
                if not isinstance(c, dict):
                    continue
                name = (c.get("name") or "").strip()
                if not name:
                    continue
                # V24.0 强校验:过滤叙事片段/代词/地名后缀等非法角色名
                if not is_valid_character_name(name):
                    rejected_chars += 1
                    logger.info(f"[extract_entities] 拒绝非法角色名: {name!r}")
                    continue
                personality = (c.get("personality") or "").strip()
                if name not in merged_chars or not merged_chars[name]:
                    merged_chars[name] = personality if name not in merged_chars else (merged_chars[name] or personality)
            for i in result["items"]:
                if not isinstance(i, dict):
                    continue
                name = (i.get("item_name") or "").strip()
                if not name:
                    continue
                if not _is_valid_item_name(name):
                    rejected_items += 1
                    logger.info(f"[extract_entities] 拒绝非法道具名: {name!r}")
                    continue
                merged_items[name] = {
                    "current_holder": (i.get("current_holder") or "").strip(),
                    "current_location": (i.get("current_location") or "").strip(),
                    "status": (i.get("status") or "active").strip() or "active",
                }
        if rejected_chars or rejected_items:
            logger.info(
                f"[extract_entities] 落库前过滤完成: 拒绝角色 {rejected_chars} 条, 拒绝道具 {rejected_items} 条"
            )

        if not merged_chars and not merged_items:
            task["state"] = "failed"
            task["error"] = "AI 未提取到任何实体"
            await _broadcast_extract_event("entity_extraction_failed", {
                "novel_id": novel_id, "reason": "AI 未提取到任何实体"})
            return

        # ---- 3. before/after 行式 Diff → TrustDialog 审批 → 落库 ----
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT name, personality FROM characters WHERE novel_id=?", (novel_id,)
            )
            existing_chars = {
                (dict(r).get("name") or ""): (dict(r).get("personality") or "")
                for r in await cursor.fetchall()
            }

            from app.core.database import ensure_item_trajectories_table
            await ensure_item_trajectories_table(db)
            cursor = await db.execute(
                "SELECT item_name, current_holder, current_location, status "
                "FROM item_trajectories WHERE novel_id=?", (novel_id,)
            )
            existing_items: Dict[str, Dict[str, Any]] = {}
            for r in await cursor.fetchall():
                rd = dict(r)
                existing_items[rd.get("item_name") or ""] = rd

            def char_line(name: str, personality: str) -> str:
                return f"【角色】{name} | 人设: {personality or '（空）'}"

            def item_line(name: str, holder, location, status) -> str:
                return (f"【道具】{name} | 持有: {holder or '（未知）'} | "
                        f"位置: {location or '（未知）'} | 状态: {status or 'active'}")

            before_lines = []
            for name, personality in existing_chars.items():
                before_lines.append(char_line(name, personality))
            for name, it in existing_items.items():
                before_lines.append(item_line(
                    name, it.get("current_holder"), it.get("current_location"), it.get("status")))

            # after = 现有设定 + AI 增量（同名角色仅补空人设，同名道具刷新快照）
            after_chars = dict(existing_chars)
            for name, personality in merged_chars.items():
                if name in after_chars:
                    if not after_chars[name] and personality:
                        after_chars[name] = personality
                else:
                    after_chars[name] = personality

            after_items = {k: dict(v) for k, v in existing_items.items()}
            for name, snapshot in merged_items.items():
                if name in after_items:
                    after_items[name].update(snapshot)
                else:
                    after_items[name] = dict(snapshot)

            after_lines = []
            for name, personality in after_chars.items():
                after_lines.append(char_line(name, personality))
            for name, it in after_items.items():
                after_lines.append(item_line(
                    name, it.get("current_holder"), it.get("current_location"), it.get("status")))

            from app.core.diff_generator import generate_diff
            from app.core.trust_dialog import trust_dialog_manager, DialogState
            from app.services.proactive_conversation import proactive_system

            diff = generate_diff(
                before="\n".join(before_lines) or "（暂无设定档案）",
                after="\n".join(after_lines),
                intent=f"AI 全书实体提取：{len(merged_chars)} 角色 / {len(merged_items)} 道具",
                target_type="entity_extraction",
                target_id=novel_id,
            )
            task["state"] = "awaiting_approval"
            # 提前生成 dialog_id，存入 task 供 status 端点返回（前端轮询恢复用）
            import uuid as _uuid
            extract_dialog_id = f"dialog_{_uuid.uuid4().hex[:12]}"
            task["pending_dialog_id"] = extract_dialog_id
            task["pending_diff"] = diff.model_dump()
            result_dialog = await trust_dialog_manager.request_approval(
                diff=diff,
                broadcast_fn=proactive_system.broadcast_raw,
                timeout=EXTRACT_APPROVAL_TIMEOUT,
                dialog_id=extract_dialog_id,
            )
            # 审批完成后清理 pending 信息
            task.pop("pending_dialog_id", None)
            task.pop("pending_diff", None)

            # PARTIAL 对结构化落库无意义，非 ACCEPTED 一律不落库、不推进游标
            if result_dialog.state != DialogState.ACCEPTED:
                task["state"] = "rejected"
                task["error"] = f"审批未通过（{result_dialog.state.value}）"
                await _broadcast_extract_event("entity_extraction_failed", {
                    "novel_id": novel_id,
                    "reason": "本次提取结果未采纳（已拒绝或审批超时），数据库未做任何修改",
                })
                return

            # ---- 4. 用户采纳 → 真正落库 ----
            now = datetime.now().isoformat()
            inserted_characters = 0
            updated_characters = 0
            for name, personality in merged_chars.items():
                if name in existing_chars:
                    # 已有角色仅当人设为空时补写，避免覆盖用户手写设定
                    if not existing_chars[name] and personality:
                        await db.execute(
                            "UPDATE characters SET personality=?, updated_at=? WHERE novel_id=? AND name=?",
                            (personality, now, novel_id, name)
                        )
                        updated_characters += 1
                else:
                    await db.execute(
                        """INSERT INTO characters (novel_id, name, personality, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (novel_id, name, personality, now, now)
                    )
                    inserted_characters += 1

            inserted_items = 0
            updated_items = 0
            for name, snapshot in merged_items.items():
                holder = snapshot["current_holder"]
                location = snapshot["current_location"]
                status = snapshot["status"]
                if name in existing_items:
                    await db.execute(
                        """UPDATE item_trajectories SET current_holder=?, current_location=?, status=?, updated_at=?
                           WHERE novel_id=? AND item_name=?""",
                        (holder, location, status, now, novel_id, name)
                    )
                    updated_items += 1
                else:
                    await db.execute(
                        """INSERT INTO item_trajectories (novel_id, item_name, description, current_holder,
                           current_location, status, first_chapter, last_chapter, timeline, created_at, updated_at)
                           VALUES (?, ?, '', ?, ?, ?, '', '', '[]', ?, ?)""",
                        (novel_id, name, holder, location, status, now, now)
                    )
                    inserted_items += 1

            # ACCEPTED 落库成功后才推进增量游标
            from app.core.database import ensure_entity_extraction_state_table
            await ensure_entity_extraction_state_table(db)
            await db.execute(
                """INSERT INTO entity_extraction_state (novel_id, last_chapter_number, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(novel_id) DO UPDATE SET last_chapter_number=excluded.last_chapter_number,
                   updated_at=excluded.updated_at""",
                (novel_id, new_cursor, now)
            )
            await db.commit()

            task["state"] = "done"
            stats = {
                "novel_id": novel_id,
                "inserted_characters": inserted_characters,
                "updated_characters": updated_characters,
                "inserted_items": inserted_items,
                "updated_items": updated_items,
            }
            logger.info(
                f"[extract_entities] 落库完成: novel={novel_id} "
                f"角色 +{inserted_characters}/~{updated_characters}, 道具 +{inserted_items}/~{updated_items}"
            )
            await _broadcast_extract_event("entity_extraction_done", stats)
        finally:
            await db.close()
    except Exception as e:
        # logger.exception 记录完整堆栈；面向用户的 error 带异常类型名，避免出现 "7" 这种不可读提示
        logger.exception(f"[extract_entities] 后台提取任务失败: novel={novel_id}")
        reason = f"提取任务失败（{type(e).__name__}: {e}），数据库未做任何修改"
        task["state"] = "failed"
        task["error"] = reason
        await _broadcast_extract_event("entity_extraction_failed", {
            "novel_id": novel_id, "reason": reason})


@router.post("/extract-entities", summary="AI 全书/增量实体提取（后台异步版）")
async def extract_entities(
    request: ExtractEntitiesRequest,
    background_tasks: BackgroundTasks,
):
    nid = _normalize_novel_id(request.novel_id)

    # 检查是否已有运行中的任务
    current_task = _extraction_tasks.get(nid)
    if current_task and current_task.get("state") == "running":
        return {
            "code": 0,
            "message": "提取任务正在后台运行中",
            "data": {
                "task_id": current_task.get("task_id"),
                "total_chunks": current_task.get("total_chunks", 0),
                "estimated_seconds": current_task.get("estimated_seconds", 0),
            },
        }

    from app.core.database import get_standalone_db, ensure_entity_extraction_state_table
    db = await get_standalone_db("app")
    try:
        # 1. 检查增量游标
        cursor = 0
        if not request.force_full:
            await ensure_entity_extraction_state_table(db)
            async with db.execute(
                "SELECT last_chapter_number FROM entity_extraction_state WHERE novel_id=?",
                (nid,),
            ) as cur:
                row = await cur.fetchone()
                if row and row[0]:
                    cursor = int(row[0])

        # 2. 读取章节
        async with db.execute(
            "SELECT id, chapter_number, title, content FROM chapters WHERE novel_id=? AND chapter_number > ? ORDER BY chapter_number ASC",
            (nid, cursor),
        ) as cur:
            rows = await cur.fetchall()

        if not rows:
            return {
                "code": 0,
                "message": "暂无新章节需要提取",
                "data": {
                    "no_new_chapters": True,
                    "last_chapter_number": cursor,
                },
            }

        chapters = [
            {
                "id": r[0],
                "chapter_number": r[1],
                "title": r[2],
                "content": r[3] or "",
            }
            for r in rows
        ]
        new_cursor = max(c["chapter_number"] for c in chapters)
        chunks = _build_extract_chunks(chapters)
        total_chunks = len(chunks)
        est_seconds = total_chunks * EXTRACT_EST_SECONDS_PER_CHUNK
        task_id = f"extract_{nid}_{int(time.time())}"

        _extraction_tasks[nid] = {
            "task_id": task_id,
            "state": "running",
            "total_chunks": total_chunks,
            "done_chunks": 0,
            "estimated_seconds": est_seconds,
            "error": None,
        }

        background_tasks.add_task(_run_extraction, nid, chapters, new_cursor)

        return {
            "code": 0,
            "message": "实体提取任务已在后台启动",
            "data": {
                "task_id": task_id,
                "total_chunks": total_chunks,
                "estimated_seconds": est_seconds,
                "incremental_from": cursor,
                "last_chapter_number": new_cursor,
            },
        }
    finally:
        await db.close()


@router.get("/extract-entities/status/{novel_id}", summary="查询实体提取任务状态")
async def get_extract_entities_status(novel_id: str):
    nid = _normalize_novel_id(novel_id)
    task = _extraction_tasks.get(nid)
    if not task:
        return {"code": 0, "data": {"state": "idle"}}
    return {"code": 0, "data": task}




# ============ 阶段 B：章节级 Benchmark（质量对比） ============

class BenchmarkRequest(BaseModel):
    """Benchmark 对比请求：指定多章 → 返回逐章指标 + 汇总（纯可编程硬指标，无 LLM）。"""
    novel_id: str = ""
    chapter_ids: List[str] = []


@router.post("/benchmark/chapters", summary="章节级创作质量 Benchmark")
async def chapter_benchmark(request: BenchmarkRequest):
    """
    章节级 Benchmark：对指定章节测量事件/冲突/情绪/新信息/人物动作密度、
    推进速度、结尾钩子、重复率，并输出多章横向对比汇总。
    """
    from app.services.chapter_benchmark import ChapterBenchmark
    if not request.chapter_ids:
        raise HTTPException(status_code=400, detail="chapter_ids 不能为空")
    db = await get_db()
    try:
        texts: Dict[str, Dict[str, str]] = {}
        for cid in request.chapter_ids:
            cur = await db.execute(
                "SELECT id, title, content FROM chapters WHERE id = ?", (cid,)
            )
            row = await cur.fetchone()
            if row:
                texts[str(row[0])] = {"title": row[1] or "", "text": row[2] or ""}
    finally:
        await db.close()
    chapters = [
        {"chapter_id": cid, "title": texts[cid]["title"], "text": texts[cid]["text"]}
        for cid in request.chapter_ids if cid in texts
    ]
    result = ChapterBenchmark.compare(chapters)
    result["missing_ids"] = [c for c in request.chapter_ids if c not in texts]
    return result


# ============================================================
# 双流派融合⑤：创作后回写人物库 / 世界观
# ============================================================

class ExtractEntitiesRequest(BaseModel):
    novel_id: int
    content: str
    max_chars: Optional[int] = 6000


def _norm_entity_name(name: Any) -> str:
    """归一化实体名用于「是否已入库」比对：去空白、去包裹符号、忽略大小写"""
    if name is None:
        return ''
    s = ''.join(str(name).split())
    s = re.sub(r'[《》「」“”‘’（）()、,，。！？:：;；]', '', s)
    return s.lower()


# 占位泛称：LLM 喜欢把「同学甲/路人/弟子1」也当人物报上来，回写进库就是垃圾条目。
# 只拦「明显占位」的组合；「崔婶」「父亲」这类有真实指代的称谓不拦，交给作者勾选时把关。
_GENERIC_NAME_RE = re.compile(
    r'^(?:路人|群众|围观群众|围观者?|众人|某人|某某|村民|侍卫|护卫|随从|门客|下属|手下|员工|服务员|店员)'
    r'[甲乙丙丁戊己庚辛0-9A-Za-z]{0,3}$'
    r'|^(?:同学|弟子|学生|客人|观众|读者|士兵|水手|车夫|伙计)[甲乙丙丁戊0-9A-Za-z]{1,3}$'
)


def _is_generic_name(name: str) -> bool:
    s = _norm_entity_name(name)
    if len(s) < 2:
        return True
    return bool(_GENERIC_NAME_RE.match(s))


@router.post("/entities/extract", summary="创作后回写：从正文中抽取尚未入库的人物/世界观设定")
async def extract_entities_for_writeback(request: ExtractEntitiesRequest):
    """
    双流派融合⑤：创作（手写或 AI 改动采纳）之后，自动从正文里抽取人物与世界观设定，
    与库内已有设定比对后**只返回还没有的新设定**，由作者勾选回写。

    - 复用 `AIService.extract_entities_from_chapter` 的既有抽取能力（不新造 prompt 体系）
    - 回写落库走既有 `POST /creative/characters` 与 `POST /creative/world`，
      保证 world_model.db 同步、entity_dictionary 同步等既有副作用一致
    """
    content = (request.content or '').strip()
    if len(content) < 20:
        return {
            "code": 0, "message": "success",
            "data": {"characters": [], "worldview_nodes": [], "relationships": [],
                     "stats": {"extracted": 0, "new": 0, "existing_skipped": 0}},
        }

    try:
        from app.services.ai_helper import AIService
    except Exception as e:  # pragma: no cover - 导入失败直接暴露
        logger.error(f"抽取实体失败：无法导入 AIService: {e}")
        raise HTTPException(status_code=500, detail=f"无法导入抽取服务: {e}")

    max_chars = request.max_chars if request.max_chars and request.max_chars > 200 else 6000
    # 长文截断：优先保留尾部（刚写/刚改的内容最可能含新设定）
    snippet = content if len(content) <= max_chars else content[-max_chars:]

    from app.core.model_queue import tracked as _mq_tracked
    try:
        with _mq_tracked("抽取设定"):
            raw = await asyncio.wait_for(
                AIService.extract_entities_from_chapter(snippet), timeout=150.0
            )
    except asyncio.TimeoutError:
        logger.error("抽取实体超时（150s）")
        raise HTTPException(
            status_code=504,
            detail="抽取设定超时：模型 150 秒未返回（可能正被导入识别等后台任务占用），可稍后重试",
        )
    except Exception as e:
        logger.error(f"抽取实体失败: {e}")
        raise HTTPException(status_code=502, detail=f"AI 抽取失败: {e}")

    # ---- 读取库内已有设定，用于去重 ----
    db = await get_db()
    existing_char_names: List[str] = []
    existing_world_names: List[str] = []
    try:
        async with db.execute(
            "SELECT name, alias FROM characters WHERE CAST(novel_id AS TEXT) = ?",
            (str(request.novel_id),)
        ) as cursor:
            rows = await cursor.fetchall()
        for r in rows:
            # 列是我们自己 SELECT 的（name, alias），按索引取最稳
            existing_char_names.append(_norm_entity_name(r[0]))
            if len(r) > 1 and r[1]:
                existing_char_names.append(_norm_entity_name(r[1]))
        async with db.execute(
            "SELECT name FROM world_settings WHERE CAST(novel_id AS TEXT) = ?",
            (str(request.novel_id),)
        ) as cursor:
            wrows = await cursor.fetchall()
        for r in wrows:
            existing_world_names.append(_norm_entity_name(r[0]))
    except Exception as e:
        logger.warning(f"读取已有设定失败（按「全部为新」继续）: {e}")
    finally:
        await db.close()

    known_chars = {n for n in existing_char_names if n}
    known_world = {n for n in existing_world_names if n}

    new_characters: List[Dict[str, Any]] = []
    existing_hits: List[str] = []
    seen = set()
    for c in (raw.get('characters') or []):
        if not isinstance(c, dict):
            continue
        name = str(c.get('name') or '').strip()
        if not name or len(name) > 24:
            continue
        key = _norm_entity_name(name)
        if not key or key in seen:
            continue
        seen.add(key)
        if _is_generic_name(name):
            continue  # 同学甲/路人乙这类占位泛称，回写进库就是垃圾条目
        if key in known_chars:
            existing_hits.append(name)
            continue
        new_characters.append({
            "name": name,
            "faction": str(c.get('faction') or '').strip(),
            "identity": str(c.get('identity') or '').strip(),
            "importance": str(c.get('importance') or 'supporting').strip(),
            "description": str(c.get('description') or '').strip(),
        })

    new_world: List[Dict[str, Any]] = []
    seen_w = set()
    for w in (raw.get('worldview_nodes') or []):
        if not isinstance(w, dict):
            continue
        name = str(w.get('name') or '').strip()
        if not name or len(name) > 24:
            continue
        key = _norm_entity_name(name)
        if not key or key in seen_w:
            continue
        seen_w.add(key)
        if key in known_world:
            existing_hits.append(name)
            continue
        new_world.append({
            "name": name,
            "category": str(w.get('node_type') or '地理').strip(),
            "description": str(w.get('description') or '').strip(),
            "parent_name": str(w.get('parent_name') or '').strip(),
        })

    relationships: List[Dict[str, Any]] = []
    for r in (raw.get('relationships') or []):
        if not isinstance(r, dict):
            continue
        src = str(r.get('source') or '').strip()
        tgt = str(r.get('target') or '').strip()
        if not src or not tgt:
            continue
        relationships.append({
            "source": src, "target": tgt,
            "relation_type": str(r.get('relation_type') or '').strip(),
            "description": str(r.get('description') or '').strip(),
        })

    total = len(new_characters) + len(new_world)
    logger.info(
        f"[创作后回写] novel={request.novel_id} 抽取 {len(raw.get('characters') or [])} 人物 / "
        f"{len(raw.get('worldview_nodes') or [])} 世界观 → 新 {total}（已有跳过 {len(existing_hits)}）"
    )
    return {
        "code": 0, "message": "success",
        "data": {
            "characters": new_characters,
            "worldview_nodes": new_world,
            "relationships": relationships,
            "existing_skipped": existing_hits,
            "stats": {
                "extracted": len(raw.get('characters') or []) + len(raw.get('worldview_nodes') or []),
                "new": total,
                "existing_skipped": len(existing_hits),
            },
        },
    }


class SyncAnalysisToOutlineRequest(BaseModel):
    novel_id: Union[int, str]


@router.post("/sync-analysis-to-outline", summary="自底向上同步：将 reader 推演分析成果同步回写到大纲管理各表中")
async def sync_analysis_to_outline_endpoint(request: SyncAnalysisToOutlineRequest):
    from app.services.outline_analysis_sync import sync_analysis_to_creative_outline
    res = await sync_analysis_to_creative_outline(request.novel_id)
    return {"code": 0, "message": "success", "data": res}


@router.get("/character-graph-3d/{novel_id}", summary="获取统一的 3D 力导向人物关系图谱数据")
async def get_character_graph_3d_endpoint(novel_id: str):
    from app.services.outline_analysis_sync import get_unified_3d_graph_data
    res = await get_unified_3d_graph_data(novel_id)
    return {"code": 0, "message": "success", "data": res}


# ---- 人物图谱改错/抽取（批4：真源 characters + character_relationships，薄接线） ----

class GraphCharacterRequest(BaseModel):
    novel_id: Union[int, str]
    name: str = ""
    description: Optional[str] = None
    faction: Optional[str] = None
    role: Optional[str] = None


class GraphRelationRequest(BaseModel):
    novel_id: Union[int, str]
    source: str = ""
    target: str = ""
    relation_type: Optional[str] = None
    description: Optional[str] = None


class GraphHideRequest(BaseModel):
    novel_id: Union[int, str]
    kind: str  # person | relation
    name: str = ""
    source: str = ""
    target: str = ""
    relation_type: str = ""


class GraphImportRequest(BaseModel):
    novel_id: Union[int, str]
    characters: List[Dict[str, Any]] = Field(default_factory=list)
    relationships: List[Dict[str, Any]] = Field(default_factory=list)


class GraphExtractRequest(BaseModel):
    novel_id: Union[int, str]
    chapter_no: int = 1
    chapter_title: str = ""
    chapter_content: str = ""
    known_characters: List[str] = Field(default_factory=list)


async def _graph_db_call(fn):
    from app.core.database import get_standalone_db
    from app.services.character_graph import GraphError

    db = await get_standalone_db("app")
    try:
        result = await fn(db)
        await db.commit()
        return {"code": 0, "message": "success", "data": result}
    except GraphError as e:
        await db.rollback()
        raise HTTPException(status_code=e.status, detail=str(e))
    finally:
        await db.close()


@router.post("/character-graph/characters", summary="人物图谱：加人（同名报错不重复建）")
async def graph_create_character(req: GraphCharacterRequest):
    from app.services import character_graph as cg
    return await _graph_db_call(lambda db: cg.create_character(
        db, str(req.novel_id), req.name, req.description or "", req.faction or "", req.role or ""))


@router.put("/character-graph/characters/{character_id}", summary="人物图谱：改名/改简介/改势力/改定位")
async def graph_update_character(character_id: int, req: GraphCharacterRequest):
    from app.services import character_graph as cg
    fields = {k: getattr(req, k) for k in ("name", "description", "faction", "role")
              if getattr(req, k) not in (None, "") or k != "name"}
    fields = {k: v for k, v in fields.items() if v is not None}
    return await _graph_db_call(lambda db: cg.update_character(
        db, str(req.novel_id), character_id, fields))


@router.delete("/character-graph/characters/{character_id}", summary="人物图谱：删人（只删人物库与关系，不碰正文）")
async def graph_delete_character(character_id: int, novel_id: str = Query(...)):
    from app.services import character_graph as cg
    return await _graph_db_call(lambda db: cg.delete_character(db, novel_id, character_id))


@router.post("/character-graph/relations", summary="人物图谱：加关系（两端不在库自动建并明示）")
async def graph_create_relation(req: GraphRelationRequest):
    from app.services import character_graph as cg
    return await _graph_db_call(lambda db: cg.create_relation(
        db, str(req.novel_id), req.source, req.target, req.relation_type or "关联",
        req.description or ""))


@router.put("/character-graph/relations/{relation_id}", summary="人物图谱：改关系类型")
async def graph_update_relation(relation_id: int, req: GraphRelationRequest):
    from app.services import character_graph as cg
    fields = {k: getattr(req, k) for k in ("relation_type", "description")
              if getattr(req, k) is not None}
    return await _graph_db_call(lambda db: cg.update_relation(
        db, str(req.novel_id), relation_id, fields))


@router.delete("/character-graph/relations/{relation_id}", summary="人物图谱：删关系")
async def graph_delete_relation(relation_id: int, novel_id: str = Query(...)):
    from app.services import character_graph as cg
    return await _graph_db_call(lambda db: cg.delete_relation(db, novel_id, relation_id))


@router.post("/character-graph/hide", summary="人物图谱：移除推演识别的人/关系（记抑制不复活）")
async def graph_hide(req: GraphHideRequest):
    from app.services import character_graph as cg

    async def _do(db):
        if req.kind == "person":
            await cg.hide(db, str(req.novel_id), "person", cg.person_key(req.name))
        elif req.kind == "relation":
            await cg.hide(db, str(req.novel_id), "relation",
                          cg.relation_key(req.source, req.target, req.relation_type))
        else:
            raise cg.GraphError("kind 只能是 person 或 relation")
        return {"hidden": True}

    return await _graph_db_call(_do)


@router.post("/character-graph/import", summary="人物图谱：抽取预览确认后入库（同名合并去重）")
async def graph_import(req: GraphImportRequest):
    from app.services import character_graph as cg
    return await _graph_db_call(lambda db: cg.import_extracted(
        db, str(req.novel_id), req.characters, req.relationships))


@router.post("/character-graph/extract", summary="人物图谱：单章 AI 抽人物关系（前端逐章分批，预览确认再入库）")
async def graph_extract(req: GraphExtractRequest):
    import asyncio as _asyncio

    from app.services import character_graph as cg

    text = (req.chapter_content or "").strip()
    if len(text) < 30:
        raise HTTPException(status_code=400, detail="这一章正文过短（少于 30 字），跳过抽取")
    from app.core.model_queue import tracked as _mq_tracked
    try:
        with _mq_tracked("人物图谱抽取"):
            result = await _asyncio.wait_for(
                cg.extract_from_chapter(text, req.chapter_no, req.chapter_title,
                                        req.known_characters),
                timeout=120.0,
            )
    except _asyncio.TimeoutError:
        raise HTTPException(status_code=504,
                            detail="抽取超时：模型 120 秒未返回（可能正被后台任务占用），可稍后重试")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[CharacterGraph] 抽取失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"AI 抽取失败：{str(e)[:120]}")
    return {"code": 0, "message": "success", "data": result}


# ==================== 1. 三层细纲与因果蓝图 ====================

@router.get("/three-tier-outline/{novel_id}", summary="获取三层递进细纲蓝图")
async def get_three_tier_outline_endpoint(novel_id: str):
    from app.services.three_tier_outline_service import get_three_tier_outline
    res = get_three_tier_outline(novel_id)
    return {"code": 0, "message": "success", "data": res}


@router.post("/three-tier-outline/save", summary="保存三层递进细纲蓝图")
async def save_three_tier_outline_endpoint(plan_data: Dict[str, Any]):
    from app.services.three_tier_outline_service import save_three_tier_outline, ThreeTierOutline
    parsed = ThreeTierOutline(**plan_data)
    ok = save_three_tier_outline(parsed)
    if not ok:
        raise HTTPException(status_code=500, detail="三层细纲保存失败（落库未成功），请重试")
    return {"code": 0, "message": "success", "data": {"saved": ok}}


class BreakdownChunkRequest(BaseModel):
    novel_id: str
    chunk_id: str
    chunk_causal_story: Optional[str] = ""
    start_chapter: Optional[int] = 1
    chapter_count: Optional[int] = 8


@router.get("/three-tier-outline/verify/{novel_id}", summary="刚性校验三层大纲结构完整度")
async def verify_three_tier_outline_endpoint(novel_id: str):
    try:
        from app.services.three_tier_outline_service import verify_three_tier_integrity
        report = verify_three_tier_integrity(novel_id)
        return {"code": 0, "message": "success", "data": report}
    except Exception as e:
        logger.error(f"[ThreeTierOutline] 校验大纲失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": {"issues": [str(e)]}}


@router.post("/three-tier-outline/breakdown-chunk", summary="剧情块细化生成章级结果导向因果句")
async def breakdown_three_tier_chunk_endpoint(req: BreakdownChunkRequest):
    try:
        from app.services.three_tier_outline_service import breakdown_chunk_to_chapters
        chapters = breakdown_chunk_to_chapters(
            novel_id=req.novel_id,
            chunk_id=req.chunk_id,
            chunk_causal_story=req.chunk_causal_story or "",
            start_chapter=req.start_chapter or 1,
            chapter_count=req.chapter_count or 8
        )
        return {"code": 0, "message": "success", "data": [c.model_dump() for c in chapters]}
    except Exception as e:
        logger.error(f"[ThreeTierOutline] 细化分块失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": []}


# ==================== 2. 状态增量版本机（刚性物理法则与防吃书） ====================

class StateDeltaExtractRequest(BaseModel):
    novel_id: str
    chapter_no: int
    chapter_title: Optional[str] = ""
    content: str


class StateDeltaVerifyRequest(BaseModel):
    novel_id: str
    chapter_no: int
    content: str


@router.get("/state-delta/timeline/{novel_id}", summary="获取全书章节物理状态增量时间轴")
async def get_state_delta_timeline_endpoint(novel_id: str):
    from app.services.state_delta_service import StateDeltaService
    timeline = StateDeltaService.get_patches_timeline(str(novel_id))
    return {"code": 0, "message": "success", "data": timeline}


@router.get("/state-delta/accumulated/{novel_id}", summary="获取截至某章的世界累积物理状态快照")
async def get_accumulated_state_endpoint(novel_id: str, chapter_no: Optional[int] = None):
    from app.services.state_delta_service import StateDeltaService
    acc = StateDeltaService.get_accumulated_state(str(novel_id), chapter_no)
    return {"code": 0, "message": "success", "data": acc}


@router.post("/state-delta/extract", summary="从章节内容智能提取物理状态增量")
async def extract_state_delta_endpoint(req: StateDeltaExtractRequest):
    from app.services.state_delta_service import StateDeltaService
    patch = await StateDeltaService.extract_delta_smart(
        novel_id=str(req.novel_id),
        chapter_no=req.chapter_no,
        chapter_title=req.chapter_title or "",
        content=req.content
    )
    return {"code": 0, "message": "success", "data": patch}


@router.post("/state-delta/save", summary="持久化保存某章的状态增量补丁")
async def save_state_delta_endpoint(patch_data: Dict[str, Any]):
    from app.services.state_delta_service import StateDeltaService
    res = StateDeltaService.save_patch(patch_data)
    return {"code": 0, "message": "success", "data": res}


@router.post("/state-delta/verify-physical", summary="刚性物理前置法则拦截：核验本章是否违反物理连续性")
async def verify_physical_consistency_endpoint(req: StateDeltaVerifyRequest):
    from app.services.state_delta_service import StateDeltaService
    report = StateDeltaService.verify_physical_consistency(
        novel_id=str(req.novel_id),
        current_chapter_no=req.chapter_no,
        chapter_content=req.content
    )
    return {"code": 0, "message": "success", "data": report}


@router.get("/state-delta/prompt-injection/{novel_id}", summary="获取下一章物理法则约束提示词片段")
async def get_state_prompt_injection_endpoint(novel_id: str, next_chapter_no: int):
    from app.services.state_delta_service import StateDeltaService
    injection = StateDeltaService.generate_prompt_injection(str(novel_id), next_chapter_no)
    return {"code": 0, "message": "success", "data": {"injection": injection}}


# ==================== 3. 角色人格拟真促膝对谈与心理软肋逼问沙盒 ====================

class RoleplayChatRequest(BaseModel):
    novel_id: str
    character_name: str
    message: str
    session_id: Optional[str] = None
    interrogator_role: Optional[str] = "观察者"
    probe_id: Optional[str] = None


class RoleplayExtractRequest(BaseModel):
    session_id: str


class RoleplaySaveMonologueRequest(BaseModel):
    novel_id: str
    character_name: str
    archive: Dict[str, Any]
    session_id: Optional[str] = ""


@router.get("/roleplay/probes", summary="获取4套工业级心理软肋审讯探针")
async def get_roleplay_probes_endpoint():
    from app.services.roleplay_sandbox_service import PSYCHOLOGICAL_PROBES
    return {"code": 0, "message": "success", "data": PSYCHOLOGICAL_PROBES}


@router.get("/roleplay/character-profile/{novel_id}/{character_name}", summary="获取角色全息人设与物理状态档案")
async def get_roleplay_character_profile_endpoint(novel_id: str, character_name: str):
    from app.services.roleplay_sandbox_service import get_character_full_profile
    profile = get_character_full_profile(novel_id, character_name)
    return {"code": 0, "message": "success", "data": profile}


@router.post("/roleplay/chat", summary="角色第一人称拟真促膝对谈交互")
async def roleplay_chat_endpoint(req: RoleplayChatRequest):
    try:
        from app.services.roleplay_sandbox_service import chat_with_character
        res = await chat_with_character(
            novel_id=req.novel_id,
            character_name=req.character_name,
            user_message=req.message,
            session_id=req.session_id,
            interrogator_role=req.interrogator_role or "观察者",
            probe_id=req.probe_id
        )
        return {"code": 0, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[Roleplay] 对谈失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/roleplay/extract-monologue", summary="从对谈实录中萃取深层心理档案与内心潜意识独白")
async def roleplay_extract_monologue_endpoint(req: RoleplayExtractRequest):
    try:
        from app.services.roleplay_sandbox_service import extract_monologue_archive
        res = await extract_monologue_archive(req.session_id)
        return {"code": 0, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[Roleplay] 萃取独白失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/roleplay/save-monologue", summary="将深层心理档案与内心独白固化沉淀至角色卡")
async def roleplay_save_monologue_endpoint(req: RoleplaySaveMonologueRequest):
    try:
        from app.services.roleplay_sandbox_service import save_monologue_to_character
        ok = save_monologue_to_character(
            novel_id=req.novel_id,
            character_name=req.character_name,
            archive=req.archive,
            raw_session_id=req.session_id or ""
        )
        return {"code": 0, "message": "success", "data": {"saved": ok}}
    except Exception as e:
        logger.error(f"[Roleplay] 保存独白失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 4. 多角色信息知情差沙盘与冲突反应链 ====================

class SecretCreateRequest(BaseModel):
    novel_id: str
    title: str
    secret_content: str
    origin_chapter: Optional[int] = 1
    severity: Optional[str] = "high"
    initial_knowledge: Optional[Dict[str, Dict[str, str]]] = None


class KnowledgeUpdateRequest(BaseModel):
    secret_id: str
    novel_id: str
    character_name: str
    status: str
    knowledge_detail: Optional[str] = ""


class GapVerifyRequest(BaseModel):
    novel_id: str
    content: str
    chapter_no: Optional[int] = 1


class ConflictSimulateRequest(BaseModel):
    novel_id: str
    incident_text: str
    involved_characters: List[str]


@router.get("/info-gap/matrix/{novel_id}", summary="获取全书多角色信息知情差全息矩阵")
@router.get("/information-gap/matrix/{novel_id}", summary="获取全书多角色信息知情差全息矩阵(别名)")
async def get_info_gap_matrix_endpoint(novel_id: str):
    try:
        from app.services.information_gap_service import InformationGapService
        matrix = InformationGapService.get_matrix(novel_id)
        return {"code": 200, "message": "success", "data": matrix}
    except Exception as e:
        logger.error(f"[InfoGap] 获取知情差矩阵失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/info-gap/secret/create", summary="登记/新增全书核心秘密底牌")
@router.post("/info-gap/secret", summary="登记/新增全书核心秘密底牌(前端调用兼容)")
@router.post("/information-gap/secret/create", summary="登记/新增全书核心秘密底牌(别名)")
@router.post("/information-gap/secret", summary="登记/新增全书核心秘密底牌(别名)")
async def create_info_gap_secret_endpoint(req: SecretCreateRequest):
    try:
        from app.services.information_gap_service import InformationGapService
        sec = InformationGapService.create_secret(
            novel_id=req.novel_id,
            title=req.title,
            secret_content=req.secret_content,
            origin_chapter=req.origin_chapter or 1,
            severity=req.severity or "high",
            initial_knowledge=req.initial_knowledge
        )
        return {"code": 200, "message": "success", "data": sec}
    except Exception as e:
        logger.error(f"[InfoGap] 登记秘密失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/info-gap/knowledge/update", summary="更新指定角色对某秘密的知情状态")
@router.post("/information-gap/knowledge/update", summary="更新指定角色对某秘密的知情状态(别名)")
async def update_info_gap_knowledge_endpoint(req: KnowledgeUpdateRequest):
    try:
        from app.services.information_gap_service import InformationGapService
        ok = InformationGapService.set_character_knowledge(
            secret_id=req.secret_id,
            novel_id=req.novel_id,
            character_name=req.character_name,
            status=req.status,
            knowledge_detail=req.knowledge_detail or ""
        )
        return {"code": 200, "message": "success", "data": {"updated": ok}}
    except Exception as e:
        logger.error(f"[InfoGap] 更新角色知情状态失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/info-gap/verify-leakage", summary="刚性防透视外挂核验：排查未知晓角色是否提前泄密")
@router.post("/information-gap/verify-leakage", summary="刚性防透视外挂核验(别名)")
async def verify_info_gap_leakage_endpoint(req: GapVerifyRequest):
    try:
        from app.services.information_gap_service import InformationGapService
        report = InformationGapService.verify_information_leakage(
            novel_id=req.novel_id,
            chapter_content=req.content,
            current_chapter_no=req.chapter_no or 1
        )
        return {"code": 200, "message": "success", "data": report}
    except Exception as e:
        logger.error(f"[InfoGap] 透视核验失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/info-gap/simulate-reaction", summary="突发危机多方冲突反应链骨牌推演")
@router.post("/information-gap/conflict-chain/simulate", summary="突发危机多方冲突反应链骨牌推演(别名)")
async def simulate_conflict_reaction_endpoint(req: ConflictSimulateRequest):
    try:
        from app.services.information_gap_service import InformationGapService
        res = await InformationGapService.simulate_conflict_reaction_chain(
            novel_id=req.novel_id,
            incident_text=req.incident_text,
            involved_characters=req.involved_characters
        )
        return {"code": 200, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[InfoGap] 冲突反应链推演失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/info-gap/prompt-injection/{novel_id}", summary="获取知情差刚性约束提示词片段")
@router.get("/information-gap/prompt-injection/{novel_id}", summary="获取知情差刚性约束提示词片段(别名)")
async def get_info_gap_prompt_injection_endpoint(novel_id: str):
    try:
        from app.services.information_gap_service import InformationGapService
        inj = InformationGapService.generate_prompt_injection(novel_id)
        return {"code": 200, "message": "success", "data": {"prompt_injection": inj, "injection": inj}}
    except Exception as e:
        logger.error(f"[InfoGap] 获取提示词约束失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": {"prompt_injection": "", "injection": ""}}


# ============================================================
# 23. 闭环 3：系统闲时夜间自演化与梦境推演引擎 (Dreaming Engine)
# ============================================================

class DreamSettingsUpdateRequest(BaseModel):
    auto_enabled: Optional[bool] = True
    idle_minutes_threshold: Optional[int] = 15
    focus_direction: Optional[str] = "balanced"
    nightly_schedule_time: Optional[str] = "03:00"

class DreamEvolveRequest(BaseModel):
    novel_id: str
    trigger_type: Optional[str] = "manual"
    custom_focus: Optional[str] = None

class DreamAdoptRequest(BaseModel):
    novel_id: str
    dream_id: str
    path_index: int
    target_destination: Optional[str] = "memo"


@router.get("/dreaming/settings/{novel_id}", summary="获取梦境引擎偏好设置")
async def get_dream_settings_endpoint(novel_id: str):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        settings = DreamingEngineService.get_settings(novel_id)
        return {"code": 200, "message": "success", "data": settings}
    except Exception as e:
        logger.error(f"[DreamingEngine] 获取设置失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/dreaming/settings/{novel_id}", summary="更新梦境引擎偏好设置")
async def update_dream_settings_endpoint(novel_id: str, req: DreamSettingsUpdateRequest):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        ok = DreamingEngineService.update_settings(novel_id, req.dict())
        return {"code": 200, "message": "success", "data": {"updated": ok}}
    except Exception as e:
        logger.error(f"[DreamingEngine] 更新设置失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/dreaming/evolve", summary="执行梦境自演化推演（闲时或手动）")
@router.post("/dreaming/run", summary="执行梦境自演化推演（前端调用兼容）")
async def execute_dream_evolve_endpoint(req: DreamEvolveRequest):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        res = await DreamingEngineService.execute_dreaming_evolution(
            novel_id=req.novel_id,
            trigger_type=req.trigger_type or "manual",
            custom_focus=req.custom_focus
        )
        return {"code": 200, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[DreamingEngine] 梦境推演失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/dreaming/history/{novel_id}", summary="获取历史梦境推演列表")
@router.get("/dreaming/list/{novel_id}", summary="获取历史梦境推演列表（前端调用兼容）")
async def get_dream_history_endpoint(novel_id: str, limit: int = 10):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        history = DreamingEngineService.list_dream_history(novel_id, limit=limit)
        return {"code": 200, "message": "success", "data": history}
    except Exception as e:
        logger.error(f"[DreamingEngine] 获取历史推演失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": []}


@router.post("/dreaming/adopt", summary="采纳指定梦境平行分支")
async def adopt_dream_path_endpoint(req: DreamAdoptRequest):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        res = DreamingEngineService.adopt_dream_path(
            novel_id=req.novel_id,
            dream_id=req.dream_id,
            path_index=req.path_index,
            target_destination=req.target_destination or "memo"
        )
        return {"code": 200 if res.get("success") else 400, "message": res.get("message"), "data": res}
    except Exception as e:
        logger.error(f"[DreamingEngine] 采纳梦境分支失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.delete("/dreaming/{novel_id}/{dream_id}", summary="删除梦境推演记录")
async def delete_dream_endpoint(novel_id: str, dream_id: str):
    try:
        from app.services.dreaming_engine_service import DreamingEngineService
        ok = DreamingEngineService.delete_dream(novel_id, dream_id)
        return {"code": 200, "message": "success", "data": {"deleted": ok}}
    except Exception as e:
        logger.error(f"[DreamingEngine] 删除推演记录失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ============================================================
# 24. 闭环 4：全要素工业级故事圣经一体化编译打包 (Production Bible Bundler)
# ============================================================

class ProductionBibleCompileRequest(BaseModel):
    novel_id: str
    included_modules: Optional[List[str]] = None
    author_name: Optional[str] = "梨最好食主创团队"
    format: Optional[str] = "markdown"  # "markdown" | "json"


@router.post("/production-bible/compile", summary="编译全要素工业级故事圣经")
@router.post("/bible/compile", summary="编译全要素故事圣经（别名）")
async def compile_production_bible_endpoint(req: ProductionBibleCompileRequest):
    try:
        from app.services.production_bible_service import ProductionBibleService
        data = ProductionBibleService.compile_bible(
            novel_id=req.novel_id,
            included_modules=req.included_modules,
            author_name=req.author_name or "梨最好食主创团队"
        )
        md_text = ProductionBibleService.render_markdown(data)
        return {
            "code": 200,
            "message": "success",
            "data": {
                "bible_data": data,
                "markdown": md_text,
                "compiled_at": data.get("meta", {}).get("compiled_at")
            }
        }
    except Exception as e:
        logger.error(f"[ProductionBible] 编译全要素故事圣经失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/bible/compile/{novel_id}", summary="快速编译全要素故事圣经（GET 模式）")
@router.get("/production-bible/compile/{novel_id}", summary="快速编译全要素故事圣经（GET 模式）")
async def get_compile_production_bible_endpoint(novel_id: str):
    try:
        from app.services.production_bible_service import ProductionBibleService
        data = ProductionBibleService.compile_bible(novel_id=novel_id)
        md_text = ProductionBibleService.render_markdown(data)
        return {
            "code": 200,
            "message": "success",
            "data": {
                "bible_data": data,
                "markdown": md_text,
                "compiled_at": data.get("meta", {}).get("compiled_at")
            }
        }
    except Exception as e:
        logger.error(f"[ProductionBible] 快速编译故事圣经失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/production-bible/export/{novel_id}", summary="导出全要素工业级故事圣经 Markdown")
@router.get("/bible/export/{novel_id}", summary="导出故事圣经 Markdown（别名）")
async def export_production_bible_markdown_endpoint(novel_id: str):
    try:
        from fastapi.responses import Response
        from urllib.parse import quote
        from app.services.production_bible_service import ProductionBibleService

        data = ProductionBibleService.compile_bible(novel_id=novel_id)
        md_text = ProductionBibleService.render_markdown(data)
        title = data.get("overview", {}).get("title", f"作品_{novel_id}")
        filename = f"{title}_全要素故事圣经_ProductionBible.md"

        return Response(
            content=md_text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            }
        )
    except Exception as e:
        logger.error(f"[ProductionBible] 导出故事圣经失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


class BibleExportZipRequest(BaseModel):
    novel_id: str
    included_modules: Optional[List[str]] = None


@router.post("/bible/export-zip", summary="打包导出故事圣经 ZIP 档案")
@router.post("/production-bible/export-zip", summary="打包导出故事圣经 ZIP 档案（别名）")
async def export_production_bible_zip_endpoint(req: BibleExportZipRequest):
    try:
        import io
        import zipfile
        from fastapi.responses import Response
        from urllib.parse import quote
        from app.services.production_bible_service import ProductionBibleService

        data = ProductionBibleService.compile_bible(novel_id=req.novel_id, included_modules=req.included_modules)
        md_text = ProductionBibleService.render_markdown(data)
        title = data.get("overview", {}).get("title", f"作品_{req.novel_id}")

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("00_故事圣经全览_ProductionBible.md", md_text.encode("utf-8"))
            zf.writestr("meta.json", json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
            # 模块分卷
            if "characters" in data:
                zf.writestr("01_登场人物群像档案.json", json.dumps(data["characters"], ensure_ascii=False, indent=2).encode("utf-8"))
            if "worldview" in data:
                zf.writestr("02_底层法则与世界观.json", json.dumps(data["worldview"], ensure_ascii=False, indent=2).encode("utf-8"))
            if "causality" in data:
                zf.writestr("03_长跨度因果闭环网络.json", json.dumps(data["causality"], ensure_ascii=False, indent=2).encode("utf-8"))

        zip_buffer.seek(0)
        filename = f"{title}_工业级故事圣经包.zip"

        return Response(
            content=zip_buffer.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            }
        )
    except Exception as e:
        logger.error(f"[ProductionBible] 导出 ZIP 档案失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# 25. 闭环 5：网文黄金三章节奏张力心电图与钩子留存诊断仪 (Hook Tension EKG)
# ============================================================

class ChapterTensionAnalyzeRequest(BaseModel):
    novel_id: str
    chapter_content: str
    chapter_no: Optional[int] = 1
    chapter_title: Optional[str] = ""

class OpeningTensionDiagnoseRequest(BaseModel):
    novel_id: str
    custom_advice_prompt: Optional[str] = None


@router.post("/hook-tension/analyze-chapter", summary="单章节奏张力心电图与指标扫描")
async def analyze_chapter_tension_endpoint(req: ChapterTensionAnalyzeRequest):
    try:
        from app.services.hook_tension_service import HookTensionService
        report = HookTensionService.analyze_chapter_tension(
            novel_id=req.novel_id,
            chapter_content=req.chapter_content,
            chapter_no=req.chapter_no or 1,
            chapter_title=req.chapter_title or ""
        )
        return {"code": 200, "message": "success", "data": report}
    except Exception as e:
        logger.error(f"[HookTension] 单章张力分析失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"钩子诊断失败: {e}")


@router.get("/hook-tension/diagnose-opening/{novel_id}", summary="黄金前三章联动心电图与首日留存诊断总览")
@router.get("/hook-tension/report/{novel_id}", summary="黄金前三章诊断报告(别名)")
async def diagnose_opening_three_endpoint(novel_id: str):
    try:
        from app.services.hook_tension_service import HookTensionService
        res = await HookTensionService.diagnose_opening_three_chapters(novel_id=novel_id)
        return {"code": 200, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[HookTension] 黄金三章诊断失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"钩子诊断失败: {e}")


@router.post("/hook-tension/diagnose-opening", summary="黄金前三章联动心电图与首日留存诊断总览(POST)")
@router.post("/hook-tension/diagnose", summary="黄金前三章联动心电图与首日留存诊断总览(别名)")
async def diagnose_opening_three_post_endpoint(req: OpeningTensionDiagnoseRequest):
    try:
        from app.services.hook_tension_service import HookTensionService
        res = await HookTensionService.diagnose_opening_three_chapters(
            novel_id=req.novel_id,
            custom_advice_prompt=req.custom_advice_prompt
        )
        return {"code": 200, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[HookTension] 黄金三章诊断失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"钩子诊断失败: {e}")


# ============================================================
# 26. 闭环 6：全书主线伏笔与因果暗线闭环自愈网络 (Causality Dark Line Self-Healing Network)
# ============================================================

class CausalityProposeRequest(BaseModel):
    novel_id: str
    target_node_id: str
    target_title: str
    issue_type: Optional[str] = "orphan"

class CausalityApplyRequest(BaseModel):
    novel_id: str
    proposal_id: str
    strategy_index: int


@router.get("/causality-healing/network/{novel_id}", summary="获取全书因果拓扑网络与健康度诊断")
@router.get("/causality-healing/scan/{novel_id}", summary="获取全书因果拓扑网络(别名)")
async def get_causality_healing_network_endpoint(novel_id: str):
    try:
        from app.services.causality_healing_service import CausalityHealingService
        net = CausalityHealingService.get_causality_network(novel_id)
        return {"code": 200, "message": "success", "data": net}
    except Exception as e:
        logger.error(f"[CausalityHealing] 获取因果网络失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/causality-healing/propose", summary="针对孤儿节点推演因果闭环自愈方案")
@router.post("/causality-healing/auto-heal", summary="因果闭环自愈推演(别名)")
async def propose_causality_healing_endpoint(req: CausalityProposeRequest):
    try:
        from app.services.causality_healing_service import CausalityHealingService
        res = await CausalityHealingService.generate_healing_proposals(
            novel_id=req.novel_id,
            target_node_id=req.target_node_id,
            target_title=req.target_title,
            issue_type=req.issue_type or "orphan"
        )
        return {"code": 200, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[CausalityHealing] 生成自愈方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/causality-healing/apply", summary="一键采纳因果自愈方案并回写细纲")
async def apply_causality_healing_endpoint(req: CausalityApplyRequest):
    try:
        from app.services.causality_healing_service import CausalityHealingService
        res = CausalityHealingService.apply_healing_strategy(
            novel_id=req.novel_id,
            proposal_id=req.proposal_id,
            strategy_index=req.strategy_index
        )
        return {"code": 200 if res.get("success") else 400, "message": res.get("message"), "data": res}
    except Exception as e:
        logger.error(f"[CausalityHealing] 采纳自愈方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 8. 全书多阵营势力地缘政治推演沙盘 (Faction Geopolitics Engine) ====================

class GeopoliticsSimulateRequest(BaseModel):
    novel_id: str
    shock_event: str
    target_chapter: Optional[int] = 1


class GeopoliticsAdoptRequest(BaseModel):
    novel_id: str
    simulation_id: str
    wave_index: int
    target_chapter: Optional[int] = 1


@router.get("/geopolitics/overview/{novel_id}", summary="获取势力地缘政治全貌与外交火药桶矩阵")
@router.get("/geopolitics/factions/{novel_id}", summary="获取势力地缘政治全貌（前端调用兼容）")
async def get_geopolitics_overview_endpoint(novel_id: str):
    try:
        from app.services.faction_geopolitics_service import get_geopolitical_overview
        data = await get_geopolitical_overview(novel_id)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Geopolitics] 获取地缘态势失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/geopolitics/simulate", summary="推演外部事件冲击的三波次地缘连锁反应")
async def simulate_geopolitics_endpoint(req: GeopoliticsSimulateRequest):
    try:
        from app.services.faction_geopolitics_service import simulate_geopolitical_shock
        data = await simulate_geopolitical_shock(
            novel_id=req.novel_id,
            shock_event=req.shock_event,
            target_chapter=req.target_chapter or 1
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Geopolitics] 地缘推演失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/geopolitics/adopt", summary="一键采纳地缘推演波次并回写章节细纲")
async def adopt_geopolitics_endpoint(req: GeopoliticsAdoptRequest):
    try:
        from app.services.faction_geopolitics_service import adopt_simulation_wave
        data = await adopt_simulation_wave(
            novel_id=req.novel_id,
            simulation_id=req.simulation_id,
            wave_index=req.wave_index,
            target_chapter=req.target_chapter or 1
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Geopolitics] 采纳地缘推演失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


class GeopoliticsGenerateBeatsRequest(BaseModel):
    novel_id: str
    simulation_id: Optional[str] = None
    wave_index: Optional[int] = 0
    target_chapter: Optional[int] = 1
    shock_event: Optional[str] = None


@router.post("/geopolitics/generate-beats", summary="地缘推演生成大纲细分节拍")
async def generate_geopolitics_beats_endpoint(req: GeopoliticsGenerateBeatsRequest):
    try:
        from app.services.faction_geopolitics_service import adopt_simulation_wave
        if req.simulation_id:
            data = await adopt_simulation_wave(
                novel_id=req.novel_id,
                simulation_id=req.simulation_id,
                wave_index=req.wave_index or 0,
                target_chapter=req.target_chapter or 1
            )
        else:
            data = {"success": True, "beats": []}
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Geopolitics] 生成细纲节拍失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 9. 全书主线伏笔与世界观冲突智能消解矩阵 (Worldview Contradiction Resolution Matrix) ====================

class WorldviewScanRequest(BaseModel):
    novel_id: str
    chapter_no: Optional[int] = 1
    chapter_content: Optional[str] = ""


class WorldviewProposeRequest(BaseModel):
    contradiction_id: str
    novel_id: str


class WorldviewApplyRequest(BaseModel):
    resolution_id: str
    novel_id: str


@router.post("/worldview/scan", summary="扫描世界观法则与章节正文/主线冲突")
async def scan_worldview_contradictions_endpoint(req: WorldviewScanRequest):
    try:
        from app.services.worldview_contradiction_service import scan_worldview_contradictions
        data = await scan_worldview_contradictions(
            novel_id=req.novel_id,
            chapter_no=req.chapter_no or 1,
            chapter_content=req.chapter_content or ""
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Worldview] 扫描世界观冲突失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/worldview/propose-resolutions", summary="推演世界观冲突的三向消解矩阵方案")
async def propose_worldview_resolutions_endpoint(req: WorldviewProposeRequest):
    try:
        from app.services.worldview_contradiction_service import propose_resolutions
        data = await propose_resolutions(
            contradiction_id=req.contradiction_id,
            novel_id=req.novel_id
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Worldview] 推演消解方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/worldview/apply-resolution", summary="一键采纳消解方案并自动打补丁/改写")
async def apply_worldview_resolution_endpoint(req: WorldviewApplyRequest):
    try:
        from app.services.worldview_contradiction_service import apply_resolution
        data = await apply_resolution(
            resolution_id=req.resolution_id,
            novel_id=req.novel_id
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Worldview] 采纳消解方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 10. 全书高潮大决战多线战场时序交织编排仪 (Climax Multi-Track Battle Choreographer) ====================

class BattleChoreographRequest(BaseModel):
    campaign_id: str
    novel_id: str
    custom_brief: Optional[str] = ""


class BattleApplyOutlineRequest(BaseModel):
    campaign_id: str
    novel_id: str


@router.get("/battle/campaign/{novel_id}", summary="获取或初始化大决战战役多线画卷")
async def get_battle_campaign_endpoint(novel_id: str):
    try:
        from app.services.battle_choreographer_service import get_or_create_campaign
        data = await get_or_create_campaign(novel_id)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Battle] 获取战役失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/battle/choreograph", summary="智能编排多线战场时序切片")
async def choreograph_battle_endpoint(req: BattleChoreographRequest):
    try:
        from app.services.battle_choreographer_service import auto_choreograph_climax
        data = await auto_choreograph_climax(
            campaign_id=req.campaign_id,
            novel_id=req.novel_id,
            custom_climax_brief=req.custom_brief or ""
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Battle] 智能编排失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/battle/apply-outline", summary="一键将大决战多线分镜回写至三层章节细纲")
async def apply_battle_outline_endpoint(req: BattleApplyOutlineRequest):
    try:
        from app.services.battle_choreographer_service import apply_battle_to_outline
        data = await apply_battle_to_outline(
            campaign_id=req.campaign_id,
            novel_id=req.novel_id
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Battle] 回写大纲失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 11. 百万字伏笔暗线长跨度休眠与唤醒雷达 (Dormant Plot Thread Awakening Radar) ====================

class DormantProposeRequest(BaseModel):
    foreshadow_id: str
    novel_id: str
    current_chapter_no: Optional[int] = 1


class DormantAdoptRequest(BaseModel):
    foreshadow_id: str
    novel_id: str
    chapter_no: int
    awakening_beat: str
    awakening_type: Optional[str] = "微震唤醒"


@router.get("/dormant-radar/scan/{novel_id}", summary="扫描全书伏笔休眠状态与唤醒雷达")
async def scan_dormant_threads_endpoint(novel_id: str, current_chapter_no: Optional[int] = 1):
    try:
        from app.services.dormant_awakening_service import scan_dormant_threads
        data = await scan_dormant_threads(novel_id, current_chapter_no=current_chapter_no or 1)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[DormantRadar] 扫描休眠雷达失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/dormant-radar/propose", summary="生成休眠伏笔的微震唤醒方案")
async def propose_dormant_awakening_endpoint(req: DormantProposeRequest):
    try:
        from app.services.dormant_awakening_service import generate_micro_awakening
        data = await generate_micro_awakening(
            foreshadow_id=req.foreshadow_id,
            novel_id=req.novel_id,
            current_chapter_no=req.current_chapter_no or 1
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[DormantRadar] 生成微震方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.post("/dormant-radar/adopt", summary="一键采纳微震唤醒方案并回写细纲")
@router.post("/dormant-radar/adopt-micro-quake", summary="一键采纳微震唤醒方案并回写细纲(别名)")
async def adopt_dormant_awakening_endpoint(req: DormantAdoptRequest):
    try:
        from app.services.dormant_awakening_service import adopt_awakening_beat
        data = await adopt_awakening_beat(
            foreshadow_id=req.foreshadow_id,
            novel_id=req.novel_id,
            chapter_no=req.chapter_no,
            awakening_beat=req.awakening_beat,
            awakening_type=req.awakening_type or "微震唤醒"
        )
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[DormantRadar] 采纳微震方案失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 深水区闭环 11：全书终极高光收官与商业价值评估矩阵 ====================

@router.get("/culmination/audit/{novel_id}", summary="执行全书终极收官审计与商业价值评估")
async def audit_book_culmination_endpoint(novel_id: str):
    try:
        from app.services.book_culmination_service import BookCulminationService
        data = await BookCulminationService.audit_culmination(novel_id=novel_id)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Culmination] 收官审计失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/culmination/latest/{novel_id}", summary="获取最新一次全书收官与商业评估结果")
async def get_latest_culmination_endpoint(novel_id: str):
    try:
        from app.services.book_culmination_service import BookCulminationService
        data = await BookCulminationService.get_latest_audit(novel_id=novel_id)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[Culmination] 获取最新收官审计失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 网文平台风格预设 (Platform Presets) ====================

@router.get("/platform-presets", summary="获取网文平台风格预设列表")
async def get_platform_presets_endpoint():
    try:
        from app.services.platform_preset_service import list_platform_presets
        presets = list_platform_presets()
        return {"code": 200, "message": "success", "data": {"presets": presets}}
    except Exception as e:
        logger.error(f"[PlatformPresets] 获取预设失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": {"presets": []}}


class PlatformPresetApplyRequest(BaseModel):
    preset_id: str
    novel_id: Optional[Any] = None


@router.post("/platform-presets/apply", summary="应用网文平台风格预设")
async def apply_platform_preset_endpoint(req: PlatformPresetApplyRequest):
    try:
        from app.services.platform_preset_service import apply_platform_preset
        applied = apply_platform_preset(novel_id=str(req.novel_id or ""), preset_id=req.preset_id)
        if not applied:
            return {"code": 404, "message": "预设不存在", "data": None}
        return {"code": 200, "message": "success", "data": applied}
    except ValueError as e:
        return {"code": 400, "message": str(e), "data": None}
    except Exception as e:
        logger.error(f"[PlatformPresets] 应用预设失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/platform-presets/active", summary="读取某本书当前生效的平台预设")
async def get_active_platform_preset_endpoint(novel_id: str = ""):
    try:
        from app.services.platform_preset_service import get_active_platform_preset
        active = get_active_platform_preset(novel_id)
        return {"code": 200, "message": "success", "data": active}
    except Exception as e:
        logger.error(f"[PlatformPresets] 读取生效预设失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


# ==================== 大决战兼容别名 ====================

@router.post("/battle-choreographer/plan", summary="大决战多线战场时序切片(兼容别名)")
async def battle_choreographer_plan_alias_endpoint(req: Dict[str, Any]):
    try:
        c_req = BattleChoreographRequest(
            novel_id=str(req.get("novel_id", "")),
            act_id=str(req.get("act_id", "act_final_climax")),
            pov_interleave_interval=int(req.get("pov_interleave_interval", 1)),
            tension_escalation_curve=str(req.get("tension_escalation_curve", "exponential"))
        )
        return await choreograph_battle_endpoint(c_req)
    except Exception as e:
        logger.error(f"[Battle] 编排战役切片失败: {e}", exc_info=True)
        return {"code": 500, "message": str(e), "data": None}


@router.get("/story/information-gap/{novel_id}", summary="计算作品多角色知情差推演矩阵")
async def get_story_information_gap_endpoint(novel_id: str):
    """
    计算全剧关键秘密/事实在主要角色间的知情状态分布（已知、盲区、误判），防视角穿帮与动机硬伤。
    """
    try:
        from app.services.information_asymmetry_service import InformationAsymmetryService
        result = await InformationAsymmetryService.analyze_gap(novel_id=novel_id)
        return {"code": 0, "message": "success", "data": result}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[InformationGap] 推演异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"知情差推演计算失败: {str(e)}")


class CreatePlotBranchRequest(BaseModel):
    novel_id: str = Field(..., description="所属小说ID")
    branch_name: str = Field(..., min_length=1, max_length=100, description="分支名称（如：妥协隐忍 / 拔剑死战）")
    content: str = Field(..., description="平行剧情分支正文")
    description: Optional[str] = Field(default="", description="分支推演设计说明")


@router.post("/chapters/{chapter_id}/branches", summary="创建章节平行剧情推演分支")
async def create_chapter_branch_endpoint(chapter_id: int, req: CreatePlotBranchRequest):
    """为指定章节创建一条平行推演剧情分支（不污染主干正文）。"""
    try:
        from app.services.plot_branch_service import PlotBranchService
        res = await PlotBranchService.create_branch(
            chapter_id=chapter_id,
            novel_id=req.novel_id,
            branch_name=req.branch_name,
            content=req.content,
            description=req.description or "",
        )
        return {"code": 0, "message": "success", "data": res}
    except Exception as e:
        logger.error(f"[PlotBranch] 创建分支失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"创建剧情分支失败: {str(e)}")


@router.get("/chapters/{chapter_id}/branches", summary="获取章节的所有平行剧情分支")
async def list_chapter_branches_endpoint(chapter_id: int):
    """列出章节所有的平行推演分支与字数差分。"""
    try:
        from app.services.plot_branch_service import PlotBranchService
        branches = await PlotBranchService.list_branches(chapter_id=chapter_id)
        return {"code": 0, "message": "success", "data": branches}
    except Exception as e:
        logger.error(f"[PlotBranch] 获取分支列表失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取分支列表失败: {str(e)}")


@router.post("/chapters/{chapter_id}/branches/{branch_id}/merge", summary="合流平行分支至主干正文")
async def merge_chapter_branch_endpoint(chapter_id: int, branch_id: int):
    """将平行分支内容合流至主干章节，原正文自动转存为回退快照。"""
    try:
        from app.services.plot_branch_service import PlotBranchService
        res = await PlotBranchService.merge_branch(chapter_id=chapter_id, branch_id=branch_id)
        return {"code": 0, "message": "success", "data": res}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[PlotBranch] 合流分支失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"合流分支失败: {str(e)}")


@router.delete("/chapters/{chapter_id}/branches/{branch_id}", summary="删除指定的平行剧情分支")
async def delete_chapter_branch_endpoint(chapter_id: int, branch_id: int):
    """清理不再需要的平行推演分支。"""
    try:
        from app.services.plot_branch_service import PlotBranchService
        deleted = await PlotBranchService.delete_branch(chapter_id=chapter_id, branch_id=branch_id)
        return {"code": 0, "message": "success", "data": {"deleted": deleted}}
    except Exception as e:
        logger.error(f"[PlotBranch] 删除分支失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"删除分支失败: {str(e)}")


@router.get("/foreshadowings/lifecycle-check/{novel_id}", summary="全书伏笔全生命周期自检与健康评估")
async def check_foreshadowing_lifecycle_endpoint(novel_id: str):
    """
    全面校验全书伏笔状态机流转、埋设回收时序、超长休眠未呼应与孤立断头风险。
    """
    try:
        from app.services.foreshadowing_lifecycle_service import ForeshadowingLifecycleService
        res = await ForeshadowingLifecycleService.check_lifecycle(novel_id=novel_id)
        return {"code": 0, "message": "success", "data": res}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[ForeshadowingLifecycle] 校验失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"伏笔全生命周期自检失败: {str(e)}")


# ==================== 12. 剧情沙盘实战推演（多线推演 / 角色碰撞涌现 / AI深度一致性体检） ====================

class SandboxDeduceRequest(BaseModel):
    novel_id: str
    chapter_no: Optional[int] = 1
    chapter_content: str = ""
    hypothesis: str = ""
    style_hint: Optional[str] = ""


class SandboxCharacterInput(BaseModel):
    name: str
    goal: str = ""
    secret: str = ""


class SandboxEmergeRequest(BaseModel):
    novel_id: str
    chapter_no: Optional[int] = 1
    chapter_content: str = ""
    scene: str = ""
    characters: List[SandboxCharacterInput] = Field(default_factory=list)
    rounds: int = 3


class SandboxConsistencyRequest(BaseModel):
    novel_id: str
    chapter_no: Optional[int] = 1
    chapter_content: str = ""


def _parse_sandbox_json(raw: str) -> dict:
    """从 LLM 输出中稳健提取 JSON 对象（容忍 ```json 包裹与前后解释文字）。"""
    import json as _json
    import re as _re
    s = (raw or "").strip()
    fence = _re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s, _re.I)
    if fence:
        s = fence.group(1)
    else:
        start = s.find("{")
        end = s.rfind("}")
        if start >= 0 and end > start:
            s = s[start : end + 1]
    return _json.loads(s)


@router.post("/sandbox/deduce", summary="剧情沙盘：多线 What-If 分支推演")
async def sandbox_deduce_endpoint(req: SandboxDeduceRequest):
    from app.core.llm_helper import call_llm

    excerpt = (req.chapter_content or "").strip()[-2400:]
    hypo = (req.hypothesis or "").strip() or "围绕当前场景制造一次强反转或意外升级"
    if not excerpt and not req.hypothesis.strip():
        raise HTTPException(status_code=400, detail="请先在编辑器中编写章节正文，或输入推演假设")

    system_prompt = (
        "你是顶级网文总编与剧情架构师。请严格返回合法 JSON，不要输出多余说明文字。\n"
        "JSON 结构：\n"
        "{\n"
        '  "branches": [\n'
        "    {\n"
        '      "id": "steady",\n'
        '      "title": "分支标题（10字以内）",\n'
        '      "tone": "稳健推进线 | 高燃反转线 | 暗黑意外线",\n'
        '      "hook_score": 88,\n'
        '      "summary": "一句话概括这条走向的核心爽点与冲突（40字内）",\n'
        '      "beats": ["节拍1：具体动作与局势变化", "节拍2：冲突升级", "节拍3：关键转折/断章钩子"],\n'
        '      "key_dialogue": "一句最具张力的名场面台词",\n'
        '      "ripple_effects": "对后续2-3章及伏笔的连锁影响",\n'
        '      "risk_note": "采用此分支需要注意的风险点"\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    user_prompt = (
        f"当前章节：第 {req.chapter_no or 1} 章\n"
        f"作者推演假设：{hypo}\n"
        + (f"风格偏好：{req.style_hint}\n" if req.style_hint else "")
        + f"\n【当前章节正文（末尾节选）】\n{excerpt or '（当前章节为空，请基于假设直接推演开篇）'}\n\n"
        "请推演 3 条截然不同的后续走向（1条稳健推进线、1条高燃反转线、1条暗黑意外线），严格按 JSON 返回。"
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.8,
            max_tokens=2200,
        )
        parsed = _parse_sandbox_json(raw)
        branches = parsed.get("branches")
        if not isinstance(branches, list) or not branches:
            raise ValueError("模型未返回有效分支列表")
        return {"code": 0, "message": "success", "data": {"branches": branches[:3]}}
    except Exception as e:
        logger.error(f"[Sandbox] 多线推演失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"剧情推演失败：{str(e)[:120]}")


@router.post("/sandbox/emerge", summary="剧情沙盘：多角色碰撞推演（世界涌现）")
async def sandbox_emerge_endpoint(req: SandboxEmergeRequest):
    from app.core.llm_helper import call_llm

    chars = [c for c in (req.characters or []) if (c.name or "").strip()]
    if len(chars) < 2:
        raise HTTPException(status_code=400, detail="请至少填写 2 位在场角色再开始碰撞推演")
    excerpt = (req.chapter_content or "").strip()[-1800:]
    rounds = max(2, min(5, int(req.rounds or 3)))
    char_lines = "\n".join(
        f"- {c.name.strip()}｜明面目标：{c.goal.strip() or '保命/谋利'}｜隐藏秘密或信息差：{c.secret.strip() or '暂未暴露'}"
        for c in chars[:5]
    )

    system_prompt = (
        "你是网文「世界涌现」导演。不要强行按套路编故事，而是严格按每个角色的独立欲望与信息差（谁知道什么、谁被蒙在鼓里）推演真实碰撞。\n"
        "请严格返回合法 JSON，不要输出多余说明文字：\n"
        "{\n"
        '  "scene_summary": "一句话概述本次冲突局面",\n'
        '  "turns": [\n'
        '    {"round": 1, "actor": "角色名", "action": "具体神态与动作", "dialogue": "真实台词", "inner_thought": "角色内心盘算与信息盲区"}\n'
        "  ],\n"
        '  "emerged_twist": "由角色碰撞自然涌现的意外转折事件",\n'
        '  "relation_shifts": ["角色A对角色B的信任/敌意变化"],\n'
        '  "new_hooks": ["顺势埋下的新伏笔/悬念"],\n'
        '  "draft_outline": "可直接交给 AI 扩写成正文的 150 字场景细纲"\n'
        "}"
    )
    user_prompt = (
        f"当前章节：第 {req.chapter_no or 1} 章\n"
        f"冲突场景：{req.scene.strip() or '紧接当前章节末尾场景'}\n"
        f"推演回合数：{rounds} 轮\n"
        f"【在场角色与信息差】\n{char_lines}\n"
        + (f"\n【当前章节正文节选】\n{excerpt}\n" if excerpt else "")
        + "\n请让角色按各自性格、目标与信息盲区自然博弈碰撞，严格输出 JSON。"
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.85,
            max_tokens=2400,
        )
        parsed = _parse_sandbox_json(raw)
        return {"code": 0, "message": "success", "data": parsed}
    except Exception as e:
        logger.error(f"[Sandbox] 角色碰撞推演失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"角色碰撞推演失败：{str(e)[:120]}")


@router.post("/sandbox/consistency", summary="剧情沙盘：AI 本章逻辑与一致性深度体检")
async def sandbox_consistency_endpoint(req: SandboxConsistencyRequest):
    from app.core.llm_helper import call_llm

    text = (req.chapter_content or "").strip()
    if len(text) < 40:
        raise HTTPException(status_code=400, detail="当前章节正文过短（少于 40 字），请先写入正文后再体检")

    system_prompt = (
        "你是严苛的网文逻辑审校主编。请通读章节正文，揪出所有真实的逻辑硬伤、人物 OOC、时间/空间穿帮、战力/物品前后矛盾与未闭合漏洞。\n"
        "如果没有问题就诚实返回空数组，严禁无中生有凑数。严格返回合法 JSON：\n"
        "{\n"
        '  "score": 86,\n'
        '  "summary": "一句话总评本章逻辑健康度",\n'
        '  "issues": [\n'
        "    {\n"
        '      "severity": "high | medium | low",\n'
        '      "category": "时间线 | 空间位置 | 人物OOC | 物品战力 | 逻辑漏洞",\n'
        '      "quote": "文中触发问题的原句节选（25字内）",\n'
        '      "problem": "具体矛盾点说明",\n'
        '      "suggestion": "可直接落地的修改方案"\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    user_prompt = f"请对第 {req.chapter_no or 1} 章正文做逻辑与一致性深度体检：\n\n{text[:6000]}"
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.25,
            max_tokens=1800,
        )
        parsed = _parse_sandbox_json(raw)
        issues = parsed.get("issues")
        if not isinstance(issues, list):
            issues = []
        # 模型没给分就如实回 null（前端显示「未评分」），不拿默认 85 冒充体检分数；
        # 给了非数字也按未评分处理，不让整次体检因分数格式崩掉。
        try:
            score = int(float(parsed.get("score")))
        except (TypeError, ValueError):
            score = None
        return {
            "code": 0,
            "message": "success",
            "data": {
                "score": score,
                "summary": str(parsed.get("summary") or "体检完成"),
                "issues": issues,
            },
        }
    except Exception as e:
        logger.error(f"[Sandbox] AI 一致性体检失败: {e}", exc_info=True)
        raise HTTPException(status_code=503, detail="一致性体检没跑成：模型没返回可读结果（可能超时或格式坏了），请重试；一直失败就换个快模型。")


class TimelineExtractRequest(BaseModel):
    novel_id: str
    chapter_no: int = 1
    chapter_title: str = ""
    chapter_content: str = ""
    known_characters: List[str] = Field(default_factory=list)
    known_locations: List[str] = Field(default_factory=list)


@router.post("/timeline/extract", summary="时间线：一键从当前章节正文 AI 自动提取事件并匹配角色/地点/章号")
async def extract_timeline_events_endpoint(req: TimelineExtractRequest):
    from app.core.llm_helper import call_llm

    text = (req.chapter_content or "").strip()
    if len(text) < 30:
        raise HTTPException(status_code=400, detail="当前章节正文过短（少于 30 字），请先写入正文再提取")

    known_chars = [c.strip() for c in (req.known_characters or []) if c and c.strip()][:40]
    known_locs = [loc.strip() for loc in (req.known_locations or []) if loc and loc.strip()][:40]
    chap_label = f"第{req.chapter_no}章" + (f" {req.chapter_title.strip()}" if (req.chapter_title or "").strip() else "")

    system_prompt = (
        "你是网文编年史整理编辑。请从当前章节正文中提取 1~3 条最核心的时间线事件节点（不凑数、不编造未发生的事）。\n"
        "尽量优先使用提供的【本作已有角色】与【本作已有地点】中的原名，便于双向绑定。\n"
        "严格返回合法 JSON，不要输出多余说明：\n"
        "{\n"
        '  "events": [\n'
        "    {\n"
        '      "era": "主线 | 回忆线 | 暗线 | 具体纪元名",\n'
        '      "time_label": "简洁时间刻度（如：第1章·初入鬼门关 / 天元历三年冬）",\n'
        '      "title": "事件标题（14字内）",\n'
        '      "description": "发生了什么关键推进或转折（60字内）",\n'
        '      "characters": ["出场核心角色名1", "角色名2"],\n'
        '      "locations": ["发生地点1"],\n'
        '      "chapter_no": 1\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    user_prompt = (
        f"当前章节：{chap_label}\n"
        f"本作已有角色：{'、'.join(known_chars) if known_chars else '（暂无，请直接提取文中人名）'}\n"
        f"本作已有地点：{'、'.join(known_locs) if known_locs else '（暂无，请直接提取文中地名）'}\n\n"
        f"【章节正文】\n{text[:5500]}"
    )
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=1600,
        )
        parsed = _parse_sandbox_json(raw)
        raw_events = parsed.get("events")
        if not isinstance(raw_events, list):
            raw_events = []
        cleaned = []
        for ev in raw_events[:4]:
            if not isinstance(ev, dict):
                continue
            title = str(ev.get("title") or "").strip()
            if not title:
                continue
            chars = [str(x).strip() for x in (ev.get("characters") or []) if str(x).strip()]
            locs = [str(x).strip() for x in (ev.get("locations") or []) if str(x).strip()]
            ch_no = int(ev.get("chapter_no") or req.chapter_no or 1)
            cleaned.append({
                "era": str(ev.get("era") or "主线").strip() or "主线",
                "time_label": str(ev.get("time_label") or f"第{ch_no}章").strip(),
                "title": title,
                "description": str(ev.get("description") or "").strip(),
                "characters": chars,
                "locations": locs,
                "chapter_no": ch_no,
            })
        return {"code": 0, "message": "success", "data": {"events": cleaned}}
    except Exception as e:
        logger.error(f"[TimelineExtract] 提取时间线失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"提取时间线失败：{str(e)[:120]}")


# ==================== 四维创作经验资产进化（memory / process / reflection / craft） ====================


class EvolutionAssetCreateRequest(BaseModel):
    novel_id: str
    kind: str = "reflection"
    title: str = ""
    content: str
    source: str = "assistant"
    priority: int = 1
    overwrite: bool = False


@router.get("/evolution/assets/{novel_id}")
async def get_evolution_assets(novel_id: str, kind: Optional[str] = None):
    """查询本作沉淀的四维创作经验资产及自动编译的上下文提示块。"""
    from app.services import creative_evolution_service as evo_svc
    items = evo_svc.list_assets(novel_id, kind=kind)
    prompt_block = evo_svc.build_evolution_prompt_block(novel_id)
    return {
        "code": 0,
        "message": "success",
        "data": {"items": items, "prompt_block": prompt_block},
    }


@router.post("/evolution/assets")
async def save_evolution_asset(req: EvolutionAssetCreateRequest):
    """沉淀或更新一条创作经验资产（防静默覆盖）。"""
    from app.services import creative_evolution_service as evo_svc
    try:
        saved = evo_svc.upsert_asset(
            novel_id=req.novel_id,
            kind=req.kind,
            title=req.title,
            content=req.content,
            source=req.source,
            priority=req.priority,
            overwrite=req.overwrite,
        )
        return {"code": 0, "message": "success", "data": saved}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/evolution/assets/{asset_id}")
async def remove_evolution_asset(asset_id: str):
    """删除一条创作经验资产。"""
    from app.services import creative_evolution_service as evo_svc
    deleted = evo_svc.delete_asset(asset_id)
    return {"code": 0, "message": "success", "data": {"deleted": deleted}}


# ============================================================
# 划段批注三改法 + 写后「人物和账」结算（规则 A 合入 /api/creative/*）
# ============================================================

class ThreeWayRevisionRequest(BaseModel):
    selected_text: str
    annotation: str = ""
    context_before: str = ""
    context_after: str = ""
    novel_id: Optional[str] = None


@router.post("/revision/three-ways")
async def generate_three_way_revisions(req: ThreeWayRevisionRequest):
    """根据作者对选中段落的一句话批注，并行产出 3 种不同方向的网文改法供红绿 Diff 选优。"""
    from app.core.llm_helper import call_llm

    text = (req.selected_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="选中正文不能为空")
    note = (req.annotation or "").strip() or "增强画面感与网文节奏，去掉僵硬表达"

    sys_prompt = (
        "你是资深网文精修编辑。作者选中了一段正文并写了一句修改批注。"
        "请严格围绕作者批注，提供 3 个**风格方向明显不同**的改写版本：\n"
        "1. 动作拆解版（拉慢镜头，用动作、细节与物理反馈替代空洞概括）\n"
        "2. 心理与张力版（强化情绪反差、潜台词与对手戏压迫感）\n"
        "3. 自然口语网文版（更利落、有网感、彻底去掉翻译腔与说教感）\n"
        "严格输出纯 JSON，不要任何 Markdown 代码块以外的解释，格式如下：\n"
        '{"variants":[{"style":"动作拆解版","summary":"一句话说明改动点","revised_text":"完整改写段落"},'
        '{"style":"心理与张力版","summary":"...","revised_text":"..."},'
        '{"style":"自然口语网文版","summary":"...","revised_text":"..."}]}'
    )
    user_parts = []
    if req.context_before.strip():
        user_parts.append(f"【前文参考】\n{req.context_before.strip()[-400:]}")
    user_parts.append(f"【需要改写的选中正文】\n{text}")
    if req.context_after.strip():
        user_parts.append(f"【后文参考】\n{req.context_after.strip()[:400]}")
    user_parts.append(f"【作者批注】\n{note}")

    raw = await call_llm(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "\n\n".join(user_parts)}],
        temperature=0.7,
        max_tokens=2400,
    )
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", str(raw or ""), flags=re.IGNORECASE).strip()
    m = re.search(r"\{[\s\S]*\}", cleaned)
    variants = []
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed.get("variants"), list):
                for item in parsed["variants"][:3]:
                    if isinstance(item, dict) and str(item.get("revised_text") or "").strip():
                        variants.append({
                            "style": str(item.get("style") or "改法"),
                            "summary": str(item.get("summary") or ""),
                            "revised_text": str(item.get("revised_text") or "").strip(),
                        })
        except Exception as parse_err:
            logger.warning("[ThreeWayRevision] JSON 解析回落: %s", parse_err)
    if not variants and cleaned:
        variants.append({"style": "精修版", "summary": "按批注精修", "revised_text": cleaned})
    return {"code": 0, "message": "success", "data": {"variants": variants}}


class ChapterLedgerSettleRequest(BaseModel):
    chapter_content: str
    chapter_title: str = ""
    novel_id: Optional[str] = None


@router.post("/chapter/ledger-settle")
async def settle_chapter_ledger(req: ChapterLedgerSettleRequest):
    """「人物和账」写后自动结算：提取本章人物状态、金钱道具流水、关系变动与伏笔清单。"""
    from app.core.llm_helper import call_llm

    content = (req.chapter_content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="章节正文不能为空")

    sys_prompt = (
        "你是网文长篇防穿帮记账员。请阅读本章正文，精准提炼写完本章后的客观变动账单，防止后续章节吃设定或算错账。\n"
        "只记录正文里**真实发生**的变化，绝不脑补。分类限定为以下 4 种：\n"
        "- characters（新出场人物、伤势、境界、立场或位置变化）\n"
        "- items_and_assets（金钱/积分收支、关键道具/功法获得、损毁或消耗）\n"
        "- relationships（角色间结盟、反目、好感或仇恨变动）\n"
        "- foreshadowings（本章新埋下的悬念/伏笔，或已回收的旧伏笔）\n"
        "严格输出纯 JSON：\n"
        '{"entries":[{"category":"characters|items_and_assets|relationships|foreshadowings","title":"简短条目名","detail":"具体变化事实（含数值/状态）"}]}'
    )
    user_msg = f"章节：{req.chapter_title or '当前章节'}\n\n正文：\n{content[:8000]}"
    raw = await call_llm(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_msg}],
        temperature=0.2,
        max_tokens=1600,
    )
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", str(raw or ""), flags=re.IGNORECASE).strip()
    m = re.search(r"\{[\s\S]*\}", cleaned)
    entries = []
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed.get("entries"), list):
                for item in parsed["entries"][:30]:
                    if isinstance(item, dict) and str(item.get("title") or "").strip():
                        entries.append({
                            "category": str(item.get("category") or "characters"),
                            "title": str(item.get("title") or "").strip(),
                            "detail": str(item.get("detail") or "").strip(),
                        })
        except Exception as parse_err:
            logger.warning("[ChapterLedgerSettle] JSON 解析回落: %s", parse_err)
    return {"code": 0, "message": "success", "data": {"entries": entries}}

