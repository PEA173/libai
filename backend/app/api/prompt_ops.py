# backend/app/api/prompt_ops.py
"""
AI Capability Management API — Prompt Registry / 评测 / 发布回滚 / 审计

新业务域（规则 B：异质功能独立封装，成熟后再消融）：
    /api/ai-caps/*  — 「AI 自我维护」闭环的控制面

    GET    /api/ai-caps/prompts                       Prompt 列表（含磁盘同步）
    GET    /api/ai-caps/prompts/{id}                  元数据 + 版本概览
    GET    /api/ai-caps/prompts/{id}/versions         版本历史
    GET    /api/ai-caps/prompts/{id}/diff             任意两版 unified diff
    POST   /api/ai-caps/prompts/{id}/versions         创建 draft 版本
    POST   /api/ai-caps/prompts/{id}/publish          发布（可要求先过评测门禁）
    POST   /api/ai-caps/prompts/{id}/rollback         回滚到历史版本
    POST   /api/ai-caps/prompts/{id}/evaluate         跑评测（回填 eval_score）
    POST   /api/ai-caps/prompts/{id}/compare          基线 vs 候选回归对比
    GET    /api/ai-caps/eval-cases                    评测用例列表
    POST   /api/ai-caps/eval-cases                    新增评测用例
    GET    /api/ai-caps/eval-runs                     评测运行记录
    GET    /api/ai-caps/audit                         Prompt 操作审计

纪律: 本路由只做参数校验与错误映射，业务全在 services 层（可被 Agent 工具复用）。
"""
import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import prompt_evaluation, prompt_versioning
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai-caps", tags=["AI能力管理"])


# ============================================================
# 请求模型
# ============================================================

class CreateVersionRequest(BaseModel):
    content: str = Field(..., description="新版本 Prompt 全文")
    author: str = Field(default="user", description="作者（user/ai/角色名）")
    reason: str = Field(default="", description="修改原因")


class PublishRequest(BaseModel):
    version: int = Field(..., description="要发布的版本号")
    actor: str = Field(default="user")
    reason: str = Field(default="")
    require_eval: bool = Field(default=False, description="要求该版本已有评测分")
    force: bool = Field(default=False, description="强制发布（跳过评测门禁，审计留痕）")


class RollbackRequest(BaseModel):
    target_version: int = Field(..., description="要恢复的历史版本号")
    actor: str = Field(default="user")
    reason: str = Field(default="")


class EvaluateRequest(BaseModel):
    version: int = Field(..., description="候选版本号")
    baseline_version: int | None = Field(default=None, description="基线版本号（回归对比）")
    actor: str = Field(default="user")
    model: str = Field(default="", description="生成模型（空=默认）")
    judge_model: str = Field(default="", description="评审模型（空=跟随生成模型；建议用不同模型族评审）")
    judge_samples: int = Field(default=prompt_evaluation.JUDGE_SAMPLES, ge=1, le=5, description="评审采样次数（取中位数）")
    tolerance: float = Field(default=prompt_evaluation.DEFAULT_TOLERANCE, description="回归容忍分差")
    min_score: float = Field(default=prompt_evaluation.DEFAULT_MIN_SCORE, description="绝对发布阈值")
    keyword_floor: float = Field(default=prompt_evaluation.DEFAULT_KEYWORD_FLOOR, ge=0.0, le=1.0, description="关键词命中率地板（确定性否决）")


class CompareRequest(BaseModel):
    base_version: int
    target_version: int
    actor: str = Field(default="user")
    model: str = Field(default="")
    judge_model: str = Field(default="", description="评审模型（空=跟随生成模型）")
    judge_samples: int = Field(default=prompt_evaluation.JUDGE_SAMPLES, ge=1, le=5)
    tolerance: float = Field(default=prompt_evaluation.DEFAULT_TOLERANCE)
    min_score: float = Field(default=prompt_evaluation.DEFAULT_MIN_SCORE)
    keyword_floor: float = Field(default=prompt_evaluation.DEFAULT_KEYWORD_FLOOR, ge=0.0, le=1.0)


class EvalCaseRequest(BaseModel):
    prompt_id: str
    name: str
    description: str = ""
    input_vars: dict = Field(default_factory=dict, description="模板变量")
    context: str = Field(default="", description="任务上下文/素材")
    rubric: str = Field(default="", description="评分标准")
    expect_keywords: list[str] = Field(default_factory=list, description="关键词硬校验")
    weight: float = Field(default=1.0, ge=0.1, le=10.0)


def _map_error(e: Exception) -> HTTPException:
    # T-250 残留修复：已经是 HTTPException（例如域服务不可用的中性占位 503）就原样上抛，
    # 不许被下面统一改写成 500 —— 否则「功能暂时不可用」会被包装成「内部错误」。
    if isinstance(e, HTTPException):
        return e
    if isinstance(e, ValueError):
        return HTTPException(status_code=400, detail=str(e))
    logger.error(f"[AiCaps] 未预期异常: {e}", exc_info=True)
    return HTTPException(status_code=500, detail="服务暂时不可用，请稍后重试")


# ============================================================
# Prompt Registry
# ============================================================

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


def _caps_local():
    """B6：ai-caps 域唯一实现，直连 `app.services.ai_caps_local.AI_CAPS`。

    本域的 18 个调用点都走这里：旧底座（B7）之后没有内核侧 ai-caps 实现，
    历史上那条「问内核」的分支从未被走到过。

    解析失败（含 import 期异常）

    解析失败（含 import 期异常）不向调用方抛原始异常：记日志 + 返回中性占位，
    由占位对象在使用时给出 503 人话，避免整域 500（T-250 语义）。
    """
    try:
        from app.services.ai_caps_local import AI_CAPS

        return AI_CAPS()
    except Exception:
        logger.exception("[AiCaps] 本地 ai-caps 实现解析失败，已降级为中性不可用")
        return _ServiceUnavailable()


@router.get("/skills/health")
async def skills_health():
    """P2-2：技能静态体检 + 触发词重叠 + 作者/内部分类（技能页消费）。"""
    import asyncio as _asyncio

    from app.core.skill_governance import health_report

    return await _asyncio.to_thread(health_report)


@router.get("/prompts")
async def list_prompts(
    feature: str = Query(default=""),
    owner: str = Query(default=""),
    sync: int = Query(default=1, description="1=先同步磁盘文件再返回"),
):
    """Prompt 列表（默认先做磁盘同步，保证外部编辑入库）"""
    try:
        if sync:
            await _caps_local().versioning.sync_from_disk()
        items = await _caps_local().versioning.list_prompts(feature=feature, owner=owner)
        return {"success": True, "prompts": items, "count": len(items)}
    except Exception as e:
        raise _map_error(e)


@router.get("/prompts/{prompt_id}")
async def get_prompt(prompt_id: str):
    try:
        entry = await _caps_local().versioning.get_prompt_entry(prompt_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Prompt '{prompt_id}' 未注册")
        versions = await _caps_local().versioning.list_versions(prompt_id)
        entry["versions"] = versions
        entry["published_content"] = await _caps_local().versioning.get_effective_content(prompt_id)
        return {"success": True, "prompt": entry}
    except HTTPException:
        raise
    except Exception as e:
        raise _map_error(e)


@router.get("/prompts/{prompt_id}/versions")
async def get_versions(prompt_id: str):
    try:
        versions = await _caps_local().versioning.list_versions(prompt_id)
        return {"success": True, "versions": versions, "count": len(versions)}
    except Exception as e:
        raise _map_error(e)


@router.get("/prompts/{prompt_id}/diff")
async def get_diff(
    prompt_id: str,
    base: int = Query(..., description="基线版本号"),
    target: int = Query(..., description="目标版本号"),
):
    try:
        return await _caps_local().versioning.diff_versions(prompt_id, base, target)
    except Exception as e:
        raise _map_error(e)


@router.post("/prompts/{prompt_id}/versions")
async def create_version(prompt_id: str, request: CreateVersionRequest):
    try:
        return await _caps_local().versioning.create_version(
            prompt_id, request.content, author=request.author, reason=request.reason
        )
    except Exception as e:
        raise _map_error(e)


@router.post("/prompts/{prompt_id}/publish")
async def publish(prompt_id: str, request: PublishRequest):
    try:
        return await _caps_local().versioning.publish_version(
            prompt_id, request.version, actor=request.actor, reason=request.reason,
            require_eval=request.require_eval, force=request.force,
        )
    except Exception as e:
        raise _map_error(e)


@router.post("/prompts/{prompt_id}/rollback")
async def rollback(prompt_id: str, request: RollbackRequest):
    try:
        return await _caps_local().versioning.rollback_prompt(
            prompt_id, request.target_version, actor=request.actor, reason=request.reason
        )
    except Exception as e:
        raise _map_error(e)


# ============================================================
# Evaluation
# ============================================================

@router.post("/prompts/{prompt_id}/evaluate")
async def evaluate(prompt_id: str, request: EvaluateRequest):
    try:
        return await _caps_local().evaluation.run_evaluation(
            prompt_id, request.version, actor=request.actor,
            baseline_version=request.baseline_version, model=request.model,
            judge_model=request.judge_model, judge_samples=request.judge_samples,
            tolerance=request.tolerance, min_score=request.min_score,
            keyword_floor=request.keyword_floor,
        )
    except Exception as e:
        raise _map_error(e)


@router.post("/prompts/{prompt_id}/compare")
async def compare(prompt_id: str, request: CompareRequest):
    try:
        return await _caps_local().evaluation.compare_versions(
            prompt_id, request.base_version, request.target_version,
            actor=request.actor, model=request.model,
            judge_model=request.judge_model, judge_samples=request.judge_samples,
            tolerance=request.tolerance, min_score=request.min_score,
            keyword_floor=request.keyword_floor,
        )
    except Exception as e:
        raise _map_error(e)


@router.get("/eval-cases")
async def get_eval_cases(
    prompt_id: str = Query(default=""),
    enabled_only: int = Query(default=1),
):
    try:
        cases = await _caps_local().evaluation.list_cases(
            prompt_id, enabled_only=bool(enabled_only)
        )
        return {"success": True, "cases": cases, "count": len(cases)}
    except Exception as e:
        raise _map_error(e)


@router.post("/eval-cases")
async def create_eval_case(request: EvalCaseRequest):
    try:
        return await _caps_local().evaluation.add_case(
            request.prompt_id, request.name,
            description=request.description, input_vars=request.input_vars,
            context=request.context, rubric=request.rubric,
            expect_keywords=request.expect_keywords, weight=request.weight,
        )
    except Exception as e:
        raise _map_error(e)


@router.post("/eval-cases/{case_id}/enabled")
async def toggle_eval_case(case_id: int, enabled: bool = Query(...)):
    try:
        ok = await _caps_local().evaluation.set_case_enabled(case_id, enabled)
        return {"success": ok, "id": case_id, "enabled": enabled}
    except Exception as e:
        raise _map_error(e)


@router.get("/eval-runs")
async def get_eval_runs(
    prompt_id: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        runs = await _caps_local().evaluation.list_runs(prompt_id, limit=limit)
        return {"success": True, "runs": runs, "count": len(runs)}
    except Exception as e:
        raise _map_error(e)


# ============================================================
# 审计
# ============================================================

@router.get("/eval-runs/{run_id}")
async def get_eval_run(run_id: int):
    try:
        run = await _caps_local().evaluation.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"评测运行 #{run_id} 不存在")
        return {"success": True, "run": run}
    except HTTPException:
        raise
    except Exception as e:
        raise _map_error(e)


@router.get("/audit")
async def get_audit(
    limit: int = Query(default=100, ge=1, le=500),
    prompt_id: str = Query(default=""),
):
    try:
        rows = await _caps_local().versioning.audit_log(limit=limit, prompt_id=prompt_id)
        return {"success": True, "audit": rows, "count": len(rows)}
    except Exception as e:
        raise _map_error(e)


@router.get("/skills/audit")
async def get_skills_audit():
    """本地静态技能体检 + 多技能触发词重叠检测（零外部依赖）。"""
    try:
        from app.services.skill_auditor import audit_skills
        report = audit_skills()
        return {"success": True, **report}
    except Exception as e:
        raise _map_error(e)


@router.get("/contract")
async def get_assistant_contract():
    """读取当前热加载的通用与创作双栖底座合同。"""
    try:
        from app.core.workbench_contract import load_assistant_contract
        data = load_assistant_contract()
        return {"success": True, "contract": data}
    except Exception as e:
        raise _map_error(e)

