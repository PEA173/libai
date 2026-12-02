"""M2.19 Plot Engine RESTful 路由层

提供情节生成、计划列表、计划激活等 API 端点。
遵循 RESTful 设计原则，使用 Pydantic v2 强校验。
"""
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.m2_19.models.plot_candidate import PlotCandidate, CharacterImpact
from app.m2_19.models.plot_plan import PlotPlan, PlotArc, PlotPlanStatus
from app.m2_19.models.plot_score import PlotScore

router = APIRouter(prefix="/api/v1/m2-19", tags=["m2_19"])


# ============================================================
# 请求模型 (Request Schemas)
# ============================================================

class GenerateRequest(BaseModel):
    """情节候选生成请求"""
    model_config = {"extra": "forbid"}

    request_id: str = Field(..., description="M2.18 IntelligenceResult request_id")
    num_candidates: int = Field(default=5, ge=1, le=10, description="生成候选数量 (1-10)")


class ActivateRequest(BaseModel):
    """计划激活请求"""
    model_config = {"extra": "forbid"}

    approved_by: str = Field(default="author", description="激活者标识")


# ============================================================
# 响应模型 (Response Schemas)
# ============================================================

class PlotScoreResponse(BaseModel):
    """评分结果响应"""
    model_config = {"extra": "forbid"}

    narrative_coherence: float = Field(ge=0.0, le=1.0)
    character_alignment: float = Field(ge=0.0, le=1.0)
    conflict_potential: float = Field(ge=0.0, le=1.0)
    emotion_impact: float = Field(ge=0.0, le=1.0)
    overall: float = Field(ge=0.0, le=1.0)

    @classmethod
    def from_model(cls, score: PlotScore) -> "PlotScoreResponse":
        """从领域模型创建响应模型"""
        return cls(
            narrative_coherence=score.narrative_coherence,
            character_alignment=score.character_alignment,
            conflict_potential=score.conflict_potential,
            emotion_impact=score.emotion_impact,
            overall=score.overall,
        )


class CharacterImpactResponse(BaseModel):
    """角色影响响应"""
    model_config = {"extra": "forbid"}

    character_id: str
    trust_change: float = Field(ge=-100, le=100)
    anger_change: float = Field(ge=-100, le=100)
    motivation_alignment: float = Field(ge=0.0, le=1.0)

    @classmethod
    def from_model(cls, impact: CharacterImpact) -> "CharacterImpactResponse":
        """从领域模型创建响应模型"""
        return cls(
            character_id=impact.character_id,
            trust_change=impact.trust_change,
            anger_change=impact.anger_change,
            motivation_alignment=impact.motivation_alignment,
        )


class PlotCandidateResponse(BaseModel):
    """候选情节响应"""
    model_config = {"extra": "forbid"}

    id: str
    title: str
    description: str
    character_impacts: list[CharacterImpactResponse] = Field(default_factory=list)
    expected_conflict_growth: float = Field(ge=0.0, le=1.0)
    source_intelligence_id: str
    score: PlotScoreResponse | None = None

    @classmethod
    def from_model(cls, candidate: PlotCandidate) -> "PlotCandidateResponse":
        """从领域模型创建响应模型"""
        return cls(
            id=candidate.id,
            title=candidate.title,
            description=candidate.description,
            character_impacts=[
                CharacterResponse.from_model(i) if False else CharacterImpactResponse.from_model(i)
                for i in candidate.character_impacts
            ],
            expected_conflict_growth=candidate.expected_conflict_growth,
            source_intelligence_id=candidate.source_intelligence_id,
            score=PlotScoreResponse.from_model(candidate.score) if candidate.score else None,
        )


class GenerateResponse(BaseModel):
    """生成端点响应"""
    model_config = {"extra": "forbid"}

    request_id: str
    num_candidates: int
    candidates: list[PlotCandidateResponse]
    status: str


class PlotPlanResponse(BaseModel):
    """情节计划响应"""
    model_config = {"extra": "forbid"}

    id: str
    title: str
    status: str
    arc: dict
    candidate_ids: list[str]
    created_by: str
    approved_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_model(cls, plan: PlotPlan) -> "PlotPlanResponse":
        """从领域模型创建响应模型"""
        return cls(
            id=plan.id,
            title=plan.title,
            status=plan.status.value,
            arc=plan.arc.model_dump(),
            candidate_ids=plan.candidate_ids,
            created_by=plan.created_by,
            approved_by=plan.approved_by,
            created_at=plan.created_at.isoformat() if plan.created_at else None,
            updated_at=plan.updated_at.isoformat() if plan.updated_at else None,
        )


class PlotPlanListResponse(BaseModel):
    """计划列表响应"""
    model_config = {"extra": "forbid"}

    plot_plans: list[PlotPlanResponse]
    total: int
    status: str


class ActivateResponse(BaseModel):
    """激活端点响应"""
    model_config = {"extra": "forbid"}

    status: str
    plan_id: str
    approved_by: str
    activated_at: str


class ErrorResponse(BaseModel):
    """错误响应"""
    model_config = {"extra": "forbid"}

    success: bool = False
    msg: str
    data: list = Field(default_factory=list)


# ============================================================
# API 端点 (Endpoints)
# ============================================================

@router.post(
    "/generate",
    response_model=GenerateResponse,
    status_code=status.HTTP_200_OK,
    summary="生成情节候选",
    description="基于 M2.18 智能分析结果生成多个情节发展方向候选",
)
async def generate_candidates(request: GenerateRequest):
    """生成情节候选（基于 M2.18 智能分析结果）

    为小说章节生成多个情节发展方向候选。
    当前为占位实现，将在 Task 11 中接入 PlotEngine。

    Args:
        request: 生成请求参数

    Returns:
        GenerateResponse: 包含候选列表的响应
    """
    # Placeholder - 将在 Task 11 中接入 PlotEngine
    return GenerateResponse(
        request_id=request.request_id,
        num_candidates=request.num_candidates,
        candidates=[],
        status="not_implemented",
    )


@router.get(
    "/plot-plans",
    response_model=PlotPlanListResponse,
    status_code=status.HTTP_200_OK,
    summary="列出所有情节计划",
    description="获取所有已创建的情节计划列表",
)
async def list_plot_plans():
    """列出所有情节计划

    返回所有已创建的情节计划列表。
    当前为占位实现，将在 Task 11 中接入 Repository。

    Returns:
        PlotPlanListResponse: 包含计划列表的响应
    """
    # Placeholder - 将在 Task 11 中接入 Repository
    return PlotPlanListResponse(
        plot_plans=[],
        total=0,
        status="not_implemented",
    )


@router.put(
    "/plot-plans/{plan_id}/activate",
    response_model=ActivateResponse,
    status_code=status.HTTP_200_OK,
    summary="激活情节计划",
    description="激活一个情节计划（需要作者审批确认）",
    responses={
        404: {"model": ErrorResponse, "description": "计划不存在"},
    },
)
async def activate_plan(plan_id: str, request: ActivateRequest | None = None):
    """激活一个情节计划（需要作者审批确认）

    Args:
        plan_id: 计划唯一标识
        request: 激活请求参数（可选）

    Returns:
        ActivateResponse: 激活结果响应

    Raises:
        HTTPException: 计划不存在时返回 404
    """
    # Placeholder - 将在 Task 11 中接入激活服务
    # 验证 plan_id 格式（简单校验非空）
    if not plan_id or not plan_id.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="plan_id 不能为空",
        )

    approved_by = request.approved_by if request else "author"
    from datetime import datetime
    return ActivateResponse(
        status="not_implemented",
        plan_id=plan_id,
        approved_by=approved_by,
        activated_at=datetime.now().isoformat(),
    )
