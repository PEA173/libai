# backend/app/services/ai_capability_tools.py
"""
AI Capability Tools — 把 Prompt Registry / 评测 / 发布回滚 挂上 Agent 工具总线

这是「AI 自我维护闭环」的执行侧：AI 助手发现某功能效果差时，可以走

    list_ai_prompts → get_prompt_version_diff → create_prompt_draft
        → run_prompt_evaluation → publish_prompt_version（写权限，触发确认）
        → rollback_prompt_version（写权限）

④ 提案流（改 Prompt 的推荐路径——先预测后生效，stale/幂等保护）：

    simulate_prompt_proposal（READ，只产生 Pending Proposal，不改 effective）
        → list_prompt_proposals（审阅 diff / stale）
        → confirm_prompt_proposal（写权限，触发确认；stale → 409 拦截）
        或 reject_prompt_proposal（写权限；effective 不变）

权限与审计复用既有基座：
    - permission_level 写入 AgentToolRegistry（READ 静默执行 / WRITE 走确认门）
    - 每次发布/回滚/评测由 services 层写 prompt_audit_log

纪律: 工具函数只做参数透传与错误收敛（ValueError → {"success": False}），
      业务逻辑全在 prompt_versioning / prompt_evaluation。
"""
import logging
from typing import List, Optional, Union

logger = logging.getLogger(__name__)


async def _list_ai_prompts(feature: str = "", owner: str = "") -> dict:
    from app.services import prompt_versioning

    items = await prompt_versioning.list_prompts(feature=feature, owner=owner)
    return {"success": True, "count": len(items), "prompts": items}


async def _get_prompt_version_diff(prompt_id: str, base_version: int, target_version: int) -> dict:
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.diff_versions(prompt_id, base_version, target_version)
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _create_prompt_draft(prompt_id: str, content: str, reason: str = "", author: str = "ai") -> dict:
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.create_version(
            prompt_id, content, author=author, reason=reason
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _run_prompt_evaluation(
    prompt_id: str,
    version: int,
    baseline_version: Optional[int] = None,
    model: str = "",
    judge_model: str = "",
    judge_samples: int = 0,
) -> dict:
    from app.services import prompt_evaluation

    try:
        kwargs: dict = {}
        if judge_samples:
            kwargs["judge_samples"] = judge_samples
        return await prompt_evaluation.run_evaluation(
            prompt_id, version, actor="ai",
            baseline_version=baseline_version, model=model,
            judge_model=judge_model, **kwargs,
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _publish_prompt_version(
    prompt_id: str,
    version: int,
    reason: str = "",
    actor: str = "ai",
    require_eval: bool = True,
    force: bool = False,
) -> dict:
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.publish_version(
            prompt_id, version, actor=actor, reason=reason,
            require_eval=require_eval, force=force,
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _rollback_prompt_version(
    prompt_id: str, target_version: int, reason: str = "", actor: str = "ai"
) -> dict:
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.rollback_prompt(
            prompt_id, target_version, actor=actor, reason=reason
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _list_prompt_audit(prompt_id: str = "", limit: int = 50) -> dict:
    from app.services import prompt_versioning

    rows = await prompt_versioning.audit_log(limit=limit, prompt_id=prompt_id)
    return {"success": True, "count": len(rows), "audit": rows}


async def _list_prompt_eval_cases(prompt_id: str = "") -> dict:
    from app.services import prompt_evaluation

    cases = await prompt_evaluation.list_cases(prompt_id, enabled_only=False)
    return {"success": True, "count": len(cases), "cases": cases}


async def _add_prompt_eval_case(
    prompt_id: str,
    name: str,
    rubric: str = "",
    expect_keywords: Union[str, List[str]] = "",
    context: str = "",
    input_vars: Optional[dict] = None,
    weight: float = 1.0,
) -> dict:
    """为某 Prompt 登记评测用例（自举评测闭环：没有用例就先建用例再评测）"""
    from app.services import prompt_evaluation, prompt_versioning

    try:
        if await prompt_versioning.get_prompt_entry(prompt_id) is None:
            raise ValueError(f"Prompt '{prompt_id}' 未注册，先注册 Prompt 再登记用例")
        # LLM 有时会传逗号串，统一成列表
        if isinstance(expect_keywords, str):
            keywords = [k.strip() for k in expect_keywords.split(",") if k.strip()]
        else:
            keywords = [str(k).strip() for k in (expect_keywords or []) if str(k).strip()]
        result = await prompt_evaluation.add_case(
            prompt_id, name,
            rubric=rubric, expect_keywords=keywords, context=context,
            input_vars=input_vars or {}, weight=weight,
        )
        return {"success": True, **result}
    except ValueError as e:
        return {"success": False, "error": str(e)}


# ============================================================
# ④ Proposal 工具（simulate → 审阅 → confirm / reject）
# ============================================================

async def _simulate_prompt_proposal(
    prompt_id: str, content: str, reason: str = "", actor: str = "ai"
) -> dict:
    """④-A/B：只产生 Pending Proposal（预测 diff），不建版本/不写文件/不改 effective。"""
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.simulate_proposal(
            prompt_id, content, reason=reason, actor=actor
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _list_prompt_proposals(
    prompt_id: str = "", status: str = "", proposal_id: int = 0, limit: int = 50
) -> dict:
    """查 Proposal：带 proposal_id 返回单条全量（diff + stale），否则列表。"""
    from app.services import prompt_versioning

    if proposal_id:
        prop = await prompt_versioning.get_proposal(proposal_id)
        if prop is None:
            return {"success": False, "error": f"Proposal #{proposal_id} 不存在"}
        return {"success": True, "proposal": prop}
    rows = await prompt_versioning.list_proposals(
        prompt_id=prompt_id, status=status, limit=limit
    )
    return {"success": True, "count": len(rows), "proposals": rows}


async def _confirm_prompt_proposal(
    proposal_id: int, reason: str = "", actor: str = "ai"
) -> dict:
    """④-D/E/F：批准 → 建版本+发布+原子写盘；stale → {success: False, stale: True}；幂等。"""
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.confirm_proposal(
            proposal_id, actor=actor, reason=reason
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


async def _reject_prompt_proposal(
    proposal_id: int, reason: str = "", actor: str = "ai"
) -> dict:
    """④-C：拒绝 → effective 完全不变；重复拒绝幂等。"""
    from app.services import prompt_versioning

    try:
        return await prompt_versioning.reject_proposal(
            proposal_id, actor=actor, reason=reason
        )
    except ValueError as e:
        return {"success": False, "error": str(e)}


def initialize_ai_capability_tools():
    """幂等注册 AI 能力管理层工具（在 main 启动时随 initialize_v10_tools 之后调用）"""
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[ToolRegistry] 注册 AI 能力管理工具...")

    AgentToolRegistry.register_tool(
        name="list_ai_prompts",
        description=(
            "列出受版本控制的 AI Prompt（功能提示词/Skill 提示词），含当前版本、"
            "已发布版本、评测分、生效通道。诊断某 AI 功能前先用它定位对应 Prompt。"
        ),
        func=_list_ai_prompts,
        schema={
            "type": "object",
            "properties": {
                "feature": {"type": "string", "description": "按功能域过滤"},
                "owner": {"type": "string", "description": "function/skill/agent"},
            },
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="get_prompt_version_diff",
        description="查看某 Prompt 任意两个版本的 unified diff（改了什么、为什么改）",
        func=_get_prompt_version_diff,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "base_version": {"type": "integer", "description": "基线版本号"},
                "target_version": {"type": "integer", "description": "目标版本号"},
            },
            "required": ["prompt_id", "base_version", "target_version"],
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="create_prompt_draft",
        description="为某 Prompt 创建新的 draft 版本（不发布，仅入版本历史，可 diff/评测/回滚）",
        func=_create_prompt_draft,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "content": {"type": "string", "description": "新版 Prompt 全文"},
                "reason": {"type": "string", "description": "修改原因（审计留痕）"},
                "author": {"type": "string", "description": "作者，默认 ai"},
            },
            "required": ["prompt_id", "content"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="run_prompt_evaluation",
        description=(
            "在评测用例集上评测某 Prompt 版本，返回 0-100 分、逐例结果、case_deltas"
            "（哪条用例相对基线变差）与三道门禁结论（绝对阈值/回归容忍/关键词地板）；"
            "传 baseline_version 可做基线 vs 候选对比；judge_model 建议与生成模型不同族评审。"
        ),
        func=_run_prompt_evaluation,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "version": {"type": "integer", "description": "候选版本号"},
                "baseline_version": {"type": "integer", "description": "基线版本号（可选）"},
                "model": {"type": "string", "description": "生成模型（空=默认）"},
                "judge_model": {
                    "type": "string",
                    "description": "评审模型（空=跟随生成模型；诊断自我强化时建议换不同模型族）",
                },
                "judge_samples": {
                    "type": "integer",
                    "description": "评审采样次数，取中位数（0=默认 3 次）",
                },
            },
            "required": ["prompt_id", "version"],
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="publish_prompt_version",
        description=(
            "发布某 Prompt 版本（写盘生效 + 状态流转 + 审计）。默认 require_eval=True，"
            "未过评测的版本需 force=True 才能强制发布。"
        ),
        func=_publish_prompt_version,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "version": {"type": "integer", "description": "要发布的版本号"},
                "reason": {"type": "string", "description": "发布原因（审计留痕）"},
                "actor": {"type": "string", "description": "操作者，默认 ai"},
                "require_eval": {"type": "boolean", "default": True, "description": "要求已有评测分"},
                "force": {"type": "boolean", "default": False, "description": "强制发布（跳过门禁）"},
            },
            "required": ["prompt_id", "version"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="rollback_prompt_version",
        description="把某 Prompt 回滚到历史版本（以旧内容生成新版本并立即发布，线性历史可再回滚）",
        func=_rollback_prompt_version,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "target_version": {"type": "integer", "description": "要恢复的版本号"},
                "reason": {"type": "string", "description": "回滚原因（审计留痕）"},
                "actor": {"type": "string", "description": "操作者，默认 ai"},
            },
            "required": ["prompt_id", "target_version"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="list_prompt_audit",
        description="查询 Prompt 变更审计日志（谁在何时创建/发布/回滚/评测了什么）",
        func=_list_prompt_audit,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "按 Prompt 过滤（可选）"},
                "limit": {"type": "integer", "default": 50},
            },
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="list_prompt_eval_cases",
        description="列出某 Prompt（或全部）的评测用例：输入变量、rubric、关键词、权重",
        func=_list_prompt_eval_cases,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "按 Prompt 过滤（可选）"},
            },
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="add_prompt_eval_case",
        description=(
            "为某 Prompt 登记评测用例（run_prompt_evaluation 的前置条件）。"
            "expect_keywords 是可确定性验证的关键词硬校验，rubric 是给评审模型的评分标准。"
        ),
        func=_add_prompt_eval_case,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "name": {"type": "string", "description": "用例名"},
                "rubric": {"type": "string", "description": "评分标准（评审模型依据）"},
                "expect_keywords": {
                    "type": "string",
                    "description": "关键词硬校验，逗号分隔（如 '悬念,开头'）",
                },
                "context": {"type": "string", "description": "任务上下文/素材（可选）"},
                "input_vars": {
                    "type": "object",
                    "description": "模板变量，Prompt 里的 {占位符} 会被它替换（可选）",
                },
                "weight": {"type": "number", "default": 1.0, "description": "用例权重"},
            },
            "required": ["prompt_id", "name"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="simulate_prompt_proposal",
        description=(
            "④ 模拟提案：基于当前生效版本产生一个 Pending Proposal（含预测 diff），"
            "**不建版本、不写文件、不改 effective**。改 Prompt 的推荐入口：先 simulate "
            "形成提案供审阅，再 confirm_prompt_proposal 批准生效（stale 过期自动拦截）。"
        ),
        func=_simulate_prompt_proposal,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "Prompt ID"},
                "content": {"type": "string", "description": "提案的 Prompt 全文"},
                "reason": {"type": "string", "description": "提案理由（审计留痕）"},
                "actor": {"type": "string", "description": "提案发起方，默认 ai"},
            },
            "required": ["prompt_id", "content"],
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="list_prompt_proposals",
        description=(
            "查询 Prompt Proposal：不传 proposal_id 返回列表（pending/approved/"
            "rejected/stale，含 stale 派生标记）；传 proposal_id 返回单条全量"
            "（proposed_content + unified diff + stale）。"
        ),
        func=_list_prompt_proposals,
        schema={
            "type": "object",
            "properties": {
                "prompt_id": {"type": "string", "description": "按 Prompt 过滤（可选）"},
                "status": {
                    "type": "string",
                    "description": "按状态过滤 pending/approved/rejected/stale",
                },
                "proposal_id": {"type": "integer", "description": "查单条 Proposal（可选）"},
                "limit": {"type": "integer", "default": 50},
            },
        },
        category="ai_capability",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="confirm_prompt_proposal",
        description=(
            "④ 批准 Proposal：建版本 → 发布 → 原子写盘 → effective 更新（单事务）。"
            "base_version 已漂移时返回 {success: False, stale: True} 并标记 stale"
            "（409，禁止静默覆盖）；重复批准返回 already_applied（幂等，不重复造版本）。"
        ),
        func=_confirm_prompt_proposal,
        schema={
            "type": "object",
            "properties": {
                "proposal_id": {"type": "integer", "description": "Proposal ID"},
                "reason": {"type": "string", "description": "批准理由（审计留痕）"},
                "actor": {"type": "string", "description": "决议人，默认 ai"},
            },
            "required": ["proposal_id"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="reject_prompt_proposal",
        description="④ 拒绝 Proposal：effective 完全不变；重复拒绝幂等；已批准的不可拒绝",
        func=_reject_prompt_proposal,
        schema={
            "type": "object",
            "properties": {
                "proposal_id": {"type": "integer", "description": "Proposal ID"},
                "reason": {"type": "string", "description": "拒绝理由（审计留痕）"},
                "actor": {"type": "string", "description": "决议人，默认 ai"},
            },
            "required": ["proposal_id"],
        },
        category="ai_capability",
        permission_level="WRITE",
    )

    logger.info("[ToolRegistry] AI 能力管理工具注册完成（13 个：原 9 + ④ proposal 4）")
