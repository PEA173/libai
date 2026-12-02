"""
M2.11 Narrative Reasoning API
暴露 NarrativeReasoner 的叙事推理能力为 REST API 端点。

端点：
- POST /api/m2_11/{novel_id}/analyze/causal-chain — 分析因果链（角色动机、事件重要性、冲突分析）
- GET  /api/m2_11/health — 健康检查
"""

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.world_model.event_causality import set_novel_id
from app.world_model.m2_11.facade import NarrativeReasoner
from app.world_model.m2_11.models import (
    NarrativeOptions,
    NarrativeTask,
)
from app.world_model.event_causality import (
    get_causal_chain,
    DomainType,
    CausalChainResult,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/m2_11", tags=["m2_11"])


# ---------- Request Models ----------

class AnalyzeCausalChainRequest(BaseModel):
    """分析因果链请求"""
    domain_type: str = Field("entity", description="entity 或 relationship")
    object_id: str = Field(..., description="entity_id 或 relationship_id")
    branch_id: str = Field("main", description="分支 ID")
    max_depth: int = Field(10, ge=1, le=50)
    task: Optional[str] = Field(None, description="推理任务: motivation, importance, causality, conflict")
    include_llm: bool = Field(False, description="是否调用 LLM 增强分析")
    focus_entity_ids: Optional[list[str]] = Field(None, description="关注实体 ID 列表")


class AnalyzeEventRequest(BaseModel):
    """分析单个事件请求"""
    event_id: str = Field(..., description="事件 ID")
    branch_id: str = Field("main", description="分支 ID")
    task: Optional[str] = Field(None, description="推理任务")
    include_llm: bool = Field(False, description="是否调用 LLM 增强分析")


# ---------- Singleton ----------

_reasoner: Optional[NarrativeReasoner] = None


def _get_reasoner() -> NarrativeReasoner:
    global _reasoner
    if _reasoner is None:
        _reasoner = NarrativeReasoner()
    return _reasoner


# ---------- Endpoints ----------

@router.get("/health")
async def health():
    """健康检查"""
    return {
        "code": 0,
        "message": "success",
        "data": {
            "module": "M2.11 Narrative Reasoning",
            "status": "available",
            "reasoner": "initialized",
        },
    }


@router.post("/{novel_id}/analyze/causal-chain")
async def analyze_causal_chain(novel_id: str, request: AnalyzeCausalChainRequest):
    """
    分析因果链——核心叙事推理入口。

    流程：
    1. 调用 M2.10 get_causal_chain 获取因果链
    2. 调用 NarrativeReasoner.analyze 进行叙事推理
    3. 返回角色动机分析、事件重要性、冲突分析等结果

    返回：
    - motivation_analysis: 角色动机分析
    - event_importance: 事件重要性评估
    - causality_explanation: 因果解释
    - conflicts: 冲突分析
    - llm_output: LLM 增强输出（可选）
    """
    set_novel_id(novel_id)
    try:
        # Step 1: 获取因果链
        dt = DomainType.ENTITY if request.domain_type == "entity" else DomainType.RELATIONSHIP
        causal_result = get_causal_chain(
            dt, request.object_id, request.branch_id, max_depth=request.max_depth
        )

        if not causal_result.event_path:
            return {
                "code": 0,
                "message": "no causal chain found",
                "data": {
                    "causal_chain": {
                        "depth": causal_result.depth,
                        "truncated": causal_result.truncated,
                        "event_path": [],
                    },
                    "narrative_result": None,
                },
            }

        # Step 2: 叙事推理
        reasoner = _get_reasoner()

        # 构建 NarrativeOptions
        task = NarrativeTask.CHARACTER_MOTIVATION
        if request.task:
            task_map = {
                "motivation": NarrativeTask.CHARACTER_MOTIVATION,
                "importance": NarrativeTask.EVENT_IMPORTANCE,
                "causality": NarrativeTask.CAUSALITY_EXPLANATION,
                "conflict": NarrativeTask.CONFLICT_ANALYSIS,
            }
            task = task_map.get(request.task, NarrativeTask.CHARACTER_MOTIVATION)

        options = NarrativeOptions(
            task=task,
            include_llm=request.include_llm,
            max_depth=request.max_depth,
            focus_entity_ids=request.focus_entity_ids or [],
        )

        narrative_result = reasoner.analyze(causal_result, options=options)

        # 序列化结果
        result_data = {
            "task": narrative_result.task.value if narrative_result.task else None,
            "event_importance": [
                {
                    "event_id": ei.event_id,
                    "importance_score": ei.importance_score,
                    "reason": ei.reason,
                }
                for ei in (narrative_result.event_importance or [])
            ],
            "motivation_analysis": [
                {
                    "entity_id": ma.entity_id,
                    "entity_name": ma.entity_name,
                    "motivations": [
                        {"type": m.type, "description": m.description, "strength": m.strength}
                        for m in (ma.motivations or [])
                    ],
                }
                for ma in (narrative_result.motivation_analysis or [])
            ],
            "causality_explanations": [
                {
                    "event_id": ce.event_id,
                    "explanation": ce.explanation,
                    "confidence": ce.confidence,
                }
                for ce in (narrative_result.causality_explanations or [])
            ],
            "conflicts": narrative_result.conflicts or [],
            "summary": narrative_result.summary,
            "llm_output": {
                "content": narrative_result.llm_output.content,
                "model": narrative_result.llm_output.model,
                "usage": {
                    "prompt_tokens": narrative_result.llm_output.usage.prompt_tokens,
                    "completion_tokens": narrative_result.llm_output.usage.completion_tokens,
                    "total_tokens": narrative_result.llm_output.usage.total_tokens,
                },
            } if narrative_result.llm_output else None,
        }

        return {
            "code": 0,
            "message": "success",
            "data": {
                "causal_chain": {
                    "depth": causal_result.depth,
                    "truncated": causal_result.truncated,
                    "event_path": causal_result.event_path,
                    "root_event_id": causal_result.root_event_id,
                },
                "narrative_result": result_data,
            },
        }
    except Exception as e:
        logger.error(f"[M2.11] analyze_causal_chain failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{novel_id}/analyze/event")
async def analyze_event(novel_id: str, request: AnalyzeEventRequest):
    """
    分析单个事件的叙事意义。

    自动获取事件在因果图中的位置（祖先+后代），
    然后进行完整的叙事推理。
    """
    set_novel_id(novel_id)
    try:
        from app.world_model.event_causality import traverse, TraversalMode

        # 获取事件的前因后果
        ancestors = traverse(request.event_id, TraversalMode.ANCESTORS, max_depth=5)
        descendants = traverse(request.event_id, TraversalMode.DESCENDANTS, max_depth=5)

        # 构建因果链
        event_path = ancestors.events + [{"event_id": request.event_id}] + descendants.events

        causal_result = CausalChainResult(
            version=None,
            trigger_event=None,
            event_path=event_path,
            depth=len(event_path),
            truncated=ancestors.truncated or descendants.truncated,
            branch_id=request.branch_id,
            root_event_id=ancestors.events[0]["event_id"] if ancestors.events else request.event_id,
        )

        reasoner = _get_reasoner()
        task = NarrativeTask.CHARACTER_MOTIVATION
        if request.task:
            task_map = {
                "motivation": NarrativeTask.CHARACTER_MOTIVATION,
                "importance": NarrativeTask.EVENT_IMPORTANCE,
                "causality": NarrativeTask.CAUSALITY_EXPLANATION,
                "conflict": NarrativeTask.CONFLICT_ANALYSIS,
            }
            task = task_map.get(request.task, NarrativeTask.CHARACTER_MOTIVATION)

        options = NarrativeOptions(
            task=task,
            include_llm=request.include_llm,
            max_depth=5,
        )

        narrative_result = reasoner.analyze(causal_result, options=options)

        return {
            "code": 0,
            "message": "success",
            "data": {
                "event_id": request.event_id,
                "context": {
                    "ancestor_count": len(ancestors.events),
                    "descendant_count": len(descendants.events),
                },
                "narrative_result": {
                    "task": narrative_result.task.value if narrative_result.task else None,
                    "event_importance": [
                        {"event_id": ei.event_id, "importance_score": ei.importance_score, "reason": ei.reason}
                        for ei in (narrative_result.event_importance or [])
                    ],
                    "motivation_analysis": [
                        {
                            "entity_id": ma.entity_id,
                            "entity_name": ma.entity_name,
                            "motivations": [
                                {"type": m.type, "description": m.description, "strength": m.strength}
                                for m in (ma.motivations or [])
                            ],
                        }
                        for ma in (narrative_result.motivation_analysis or [])
                    ],
                    "summary": narrative_result.summary,
                },
            },
        }
    except Exception as e:
        logger.error(f"[M2.11] analyze_event failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))