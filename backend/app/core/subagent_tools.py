"""
Sub-Agent 动态派生与多智能体分工工具 (P2-3: Runtime Sub-Agent Dispatch)

对标顶级 Agent 多智能体架构 (Claude Code / Antigravity invoke_subagent / Swarm):
允许主智能体在对话与复杂创作任务中，动态派生具备专项技能与独立上下文的子智能体 (Sub-Agent)，
执行深度审校、世界观推演、去AI味质检或角色心理建模，并汇总交付结构化结论。
"""

import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 项目根目录下的 skills 路径
SKILLS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "skills"

# 内置专家子智能体核心人设速查
BUILTIN_SUBAGENT_PROMPTS = {
    "review_de_ai": (
        "你是一位深谙中文网络小说创作规律、对AI味极度敏感的资深网文毒舌质检主编。"
        "请对给出的文本进行深度【去AI味与毒点质检】，排查章末刻意升华、机械排比、论文腔比喻、"
        "不是而是变体句式、虚浮内心戏与水文重复，并给出尖锐、专业且可落地的修改意见。"
    ),
    "character_advisor": (
        "你是一位资深网络小说角色人设与心理深度顾问。"
        "请对给出的角色或人物戏份进行多维审视，重点分析人物动机的合理性、性格立体度、"
        "说话语气是否有个人辨识度（Voice Consistency），以及与主角/配角的矛盾冲突张力。"
    ),
    "world_architect": (
        "你是一位严谨的世界观架构师与战力体系规划专家。"
        "请对给出的设定、法则或战斗场面进行逻辑自洽性审查，严防战力崩塌、设定前后矛盾与超自然法则漏洞。"
    ),
    "plot_analyst": (
        "你是一位网文商业化剧情高潮节奏分析师。"
        "请对给出的章节大纲或情节草案进行节奏审计，分析黄金三章爽点分布、期待感留白、"
        "伏笔因果闭环以及阅读情绪曲线的起伏起承转合。"
    ),
    "polishing_expert": (
        "你是一位金牌网文修辞与行文质感润色专家。"
        "请对给出的段落进行文风雕琢，保留核心情节与人物对话口吻，增强现场沉浸感、五感细节与画面张力，"
        "去除机械平铺直叙，使文字灵动有温度。"
    ),
}


def _load_skill_prompt(role: str) -> str:
    """尝试从 skills 目录读取 SKILL.md，缺失时退化为内置预设人设"""
    skill_file = SKILLS_DIR / role / "SKILL.md"
    if skill_file.is_file():
        try:
            content = skill_file.read_text(encoding="utf-8")
            # 剥离 YAML frontmatter
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:
                    body = parts[2].strip()
                    if body:
                        return body
            return content.strip()
        except Exception as e:
            logger.warning(f"[SubAgent] 读取技能 {role} 失败: {e}")

    return BUILTIN_SUBAGENT_PROMPTS.get(
        role,
        f"你是一位专注【{role}】垂直领域的专业小说创作子智能体助手。请高效、严密、客观地完成用户指派的分析与创作任务。"
    )


async def _invoke_subagent(
    role: str,
    task: str,
    context: Optional[str] = None,
    model: Optional[str] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    child_session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    派生垂直领域的专家子智能体 (Sub-Agent) 协同执行子任务，支持多轮交互与调用链存证。
    
    参数:
        role: 子智能体角色，支持 'review_de_ai' / 'character_advisor' / 'world_architect' / 'plot_analyst' / 'polishing_expert' / 自定义角色
        task: 需要子智能体专注执行的具体任务指令
        context: 可选的前文、设定或正文样本上下文
        model: 可选指定特定模型
        history: 可选的前序多轮对话记录 [{"role": "user"|"assistant", "content": ...}]
        child_session_id: 可选的子代理会话 ID
    """
    if not task or not task.strip():
        return {
            "success": False,
            "error": "任务指令 (task) 不能为空",
            "status": "failed",
        }

    subagent_role = role.strip().lower()
    system_prompt = _load_skill_prompt(subagent_role)
    sub_id = child_session_id or f"subagent-{subagent_role}-{uuid.uuid4().hex[:8]}"
    start_t = time.time()

    # 组装子任务隔离提示词
    user_prompt = f"【指派任务】：\n{task.strip()}\n"
    if context and context.strip():
        user_prompt += f"\n【参考背景与上下文数据】：\n{context.strip()[:4000]}\n"

    user_prompt += (
        "\n请使用100%简体中文作答。结构严谨、切中要害，直接输出分析与建议结论，"
        "无需任何多余客套问候。"
    )

    messages = [{"role": "system", "content": system_prompt}]
    if history and isinstance(history, list):
        for h in history:
            if isinstance(h, dict) and "role" in h and "content" in h:
                messages.append({"role": h["role"], "content": str(h["content"])})
    messages.append({"role": "user", "content": user_prompt})

    try:
        from app.core.llm_helper import call_llm

        logger.info(f"[SubAgent] 启动派生子智能体 【{subagent_role}】 (id={sub_id}) 执行任务...")
        response = await call_llm(
            messages=messages,
            model=model,
            temperature=0.4,
            max_tokens=3000,
        )

        reply_content = response.get("content", "").strip() if isinstance(response, dict) else str(response)
        elapsed_ms = (time.time() - start_t) * 1000

        updated_chain = list(history or [])
        updated_chain.append({"role": "user", "content": user_prompt})
        updated_chain.append({"role": "assistant", "content": reply_content})
        turns_count = len(updated_chain) // 2

        # 记录到操作审计服务中，形成可追溯的证据链
        try:
            from app.core.agent_audit import AgentAuditService
            AgentAuditService().record_subagent_interaction(
                subagent_role=subagent_role,
                task=task,
                child_session_id=sub_id,
                turns=turns_count,
                success=True,
                result_summary=reply_content[:200],
                call_chain=updated_chain,
                elapsed_ms=elapsed_ms,
            )
        except Exception as audit_err:
            logger.warning(f"[SubAgent] 记录审计证据失败: {audit_err}")

        return {
            "success": True,
            "subagent": subagent_role,
            "child_session_id": sub_id,
            "task": task,
            "result": reply_content,
            "turns": turns_count,
            "call_chain": updated_chain,
            "elapsed_ms": round(elapsed_ms, 1),
            "status": "completed",
        }
    except Exception as e:
        elapsed_ms = (time.time() - start_t) * 1000
        logger.error(f"[SubAgent] 子智能体 【{subagent_role}】 执行异常: {e}")
        try:
            from app.core.agent_audit import AgentAuditService
            AgentAuditService().record_subagent_interaction(
                subagent_role=subagent_role,
                task=task,
                child_session_id=sub_id,
                turns=1,
                success=False,
                error=str(e),
                elapsed_ms=elapsed_ms,
            )
        except Exception as audit_exc:
            logger.warning(f"[SubAgent] 记录异常审计失败: {audit_exc}")
        return {
            "success": False,
            "subagent": subagent_role,
            "child_session_id": sub_id,
            "task": task,
            "error": f"子智能体协作失败: {str(e)}",
            "elapsed_ms": round(elapsed_ms, 1),
            "status": "failed",
        }


def get_subagent_evidence_chain(child_session_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取子智能体多轮通信证据链 (P1-1)"""
    from app.core.agent_audit import AgentAuditService
    records = AgentAuditService().get_recent(limit=100, event_type="subagent_collaboration")
    if child_session_id:
        return [r for r in records if r.get("command_id") == child_session_id]
    return records


def initialize_subagent_tools() -> None:
    """注册子智能体协作工具到 AgentToolRegistry"""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry
    except ImportError:
        logger.warning("[SubAgent] AgentToolRegistry 不可用，跳过注册")
        return

    AgentToolRegistry.register_tool(
        name="invoke_subagent",
        description=(
            "派生专注垂直领域的专家子智能体 (Sub-Agent) 协同处理复杂分析或审校任务。"
            "支持的角色 role 示例: "
            "review_de_ai(去AI味与毒点质检), "
            "character_advisor(角色动机与立体人设顾问), "
            "world_architect(世界观自洽与战力平衡架构师), "
            "plot_analyst(剧情爽点节奏与高潮编排分析师), "
            "polishing_expert(金牌行文画面感与修辞润色师)。"
        ),
        func=_invoke_subagent,
        schema={
            "type": "object",
            "properties": {
                "role": {
                    "type": "string",
                    "description": "子智能体角色类型，如 'review_de_ai' / 'character_advisor' / 'world_architect' / 'plot_analyst' / 'polishing_expert'",
                },
                "task": {
                    "type": "string",
                    "description": "交给子智能体具体执行的目标任务或问题",
                },
                "context": {
                    "type": "string",
                    "description": "可选的参考文本、章节正文片段或设定上下文",
                    "default": "",
                },
                "model": {
                    "type": "string",
                    "description": "可选指定特定大模型",
                    "default": "",
                },
            },
            "required": ["role", "task"],
        },
        category="agent_collaboration",
        permission_level="READ",
    )
    logger.info("[SubAgent] invoke_subagent 工具已成功注册到工具总线")
