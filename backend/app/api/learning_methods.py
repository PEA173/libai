"""
方法卡 API — 「学习来源（原文）→ 方法卡 → 技能」这一段管线（GPT 方案 §十四/§十八）。

业务域与学习来源同源，所以挂在 /api/learning/methods 下，不再新开一个前缀；
存储：app.db method_cards（见 database.py 自愈建表）。

红线：
- 提炼出来的卡一律先落 status='pending'，**只有人工确认过的卡才允许登记为技能**；
- distill / estimate 都是 LLM 推理入口（最长可达 aiClient 300s），前端必须走 aiClient；
  estimate 与 list/resolve/promote/summary 不烧 token，可以随手刷。
"""
import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.methodology.card_distill_service import (
    DEFAULT_MAX_CHUNKS,
    HARD_MAX_CHUNKS,
    card_summary,
    distill_method_cards,
    estimate_distill,
    list_method_cards,
    promote_card_to_skill,
    resolve_method_card,
)
from app.services.methodology.context_provider import (
    _METHOD_CARD_BUDGET,
    _METHOD_CARD_LIMIT,
    mark_cards_used,
    method_card_block_info,
)

logger = logging.getLogger("app")

router = APIRouter(prefix="/api/learning/methods", tags=["learning-method-cards"])


class DistillBody(BaseModel):
    source_id: int = Field(ge=1)
    focus: str = Field(default="", max_length=300, description="作者关注点，优先回应")
    max_chunks: int = Field(default=DEFAULT_MAX_CHUNKS, ge=1, le=HARD_MAX_CHUNKS)
    persist: bool = Field(default=True, description="false 时只看结果不落库（试跑）")


class ResolveBody(BaseModel):
    card_id: int = Field(ge=1)
    decision: str = Field(description="confirmed | rejected")
    reason: str = Field(default="", max_length=300, description="驳回理由（会写进卡里，防失忆）")


class PromoteBody(BaseModel):
    card_id: int = Field(ge=1)


class UsedBody(BaseModel):
    """助手真的发出对话时上报：这批卡各记一次"被用上"。非数字 id 服务端会丢掉。"""
    card_ids: List[int] = Field(default_factory=list, max_length=50)


@router.get("/estimate")
async def estimate(source_id: int, max_chunks: int = DEFAULT_MAX_CHUNKS):
    """预演（0 token）：这次要烧几块、进模型多少字、砍掉多少字、已经烧过几块"""
    try:
        data = await estimate_distill(source_id, max_chunks)
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[MethodCard] 提炼预演失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"提炼预演失败: {e}")


@router.post("/distill")
async def distill(body: DistillBody):
    """原文 → 方法卡（真烧 token；单块失败只点名跳过，不装作整篇跑完）"""
    try:
        result = await distill_method_cards(
            source_id=body.source_id,
            focus=body.focus,
            max_chunks=body.max_chunks,
            persist=body.persist,
        )
        return {"code": 0, "message": "success", "data": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[MethodCard] 方法卡提炼失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"方法卡提炼失败: {e}")


@router.get("/list")
async def list_cards(source_id: Optional[int] = None, status: str = "", limit: int = 100):
    """卡片列表（默认全部状态；pending/confirmed/rejected 可过滤）"""
    try:
        items = await list_method_cards(source_id=source_id, status=status, limit=limit)
        return {"code": 0, "message": "success",
                "data": {"items": items, "total": len(items)}}
    except Exception as e:
        logger.error(f"[MethodCard] 方法卡列表查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"方法卡列表查询失败: {e}")


@router.get("/prompt-block")
async def prompt_block():
    """
    给「编辑器创作 AI 助手」用的现成注入块（前端不再自己拼一份，避免两处口径漂移）。

    /api/ai/chat 是透传接口（messages 由前端原样传），所以方法卡只能由前端带进去；
    带什么、丢几张怎么说，全部由这里定，前端只负责贴。
    card_ids 一并给出：助手**真的发出对话时**要拿它回 /used 记一次用量
    （取到块但没发不算用过，否则"打开过"会被数成"用上过"）。
    """
    try:
        block, card_ids, dropped = await method_card_block_info()
        return {"code": 0, "message": "success", "data": {
            "block": block or "", "card_ids": card_ids,
            "cards_used": len(card_ids), "cards_dropped": dropped,
            "budget_chars": _METHOD_CARD_BUDGET, "limit": _METHOD_CARD_LIMIT,
        }}
    except Exception as e:
        logger.error(f"[MethodCard] 注入块构建失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"注入块构建失败: {e}")


@router.post("/used")
async def mark_used(body: UsedBody):
    """助手真的把方法卡发进模型了，记一次。计数失败不阻断对话，但要说清没记上。"""
    try:
        marked = await mark_cards_used(body.card_ids)
        return {"code": 0, "message": "success", "data": {
            "requested": len(body.card_ids), "marked": marked,
        }}
    except Exception as e:
        logger.error(f"[MethodCard] 用量回流写入失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"用量回流写入失败: {e}")


@router.get("/summary")
async def summary(source_id: Optional[int] = None):
    """按状态盘点：pending 几个、确认几个、证据查不到的几个、真登记成技能的几个"""
    try:
        data = await card_summary(source_id)
        return {"code": 0, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[MethodCard] 方法卡盘点失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"方法卡盘点失败: {e}")


@router.post("/resolve")
async def resolve(body: ResolveBody):
    """人工裁决（confirmed / rejected）。这道门不存在的话，AI 的摘抄就会变成作者的方法"""
    try:
        card = await resolve_method_card(body.card_id, body.decision, body.reason)
        return {"code": 0, "message": "success", "data": card}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[MethodCard] 方法卡裁决失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"方法卡裁决失败: {e}")


@router.post("/promote")
async def promote(body: PromoteBody):
    """已确认的卡 → .novel_assistant/skills/ 技能文件（复用 SkillCurator）"""
    try:
        data = await promote_card_to_skill(body.card_id)
        return {"code": 0, "message": "success", "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[MethodCard] 方法卡登记为技能失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"方法卡登记为技能失败: {e}")
