"""
V17 写作军团 (Writing Swarm) — 基于 SubAgentManager 的创作预设角色

设计理念（借鉴 Hermes Agent 多智能体协作）:
  - 主 Agent (贾维斯) 负责任务分解 (Planner) 和最终质检 (Validator)
  - 具体的重活交给临时派生的"虚拟子编辑"
  - 三种预设角色: 考据子 Agent / 文笔润色子 Agent / 毒点审查子 Agent
  - 每个角色有专属系统提示词和工具白名单
  - Max Iterations 按角色配置（Researcher/Polisher=3, Reviewer=2，遵守项目约束: creative tasks max 3-5 iterations）
"""

import logging
from enum import Enum
from typing import Optional
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


class WritingSwarmRole(str, Enum):
    """写作军团预设角色"""
    RESEARCHER = "researcher"    # 考据子 Agent: 查询设定、确保一致性
    POLISHER = "polisher"        # 文笔润色子 Agent: 修饰动词、优化节奏
    REVIEWER = "reviewer"        # 毒点审查子 Agent: 检查毒点、质检守卫


# 技能键映射（2026-10-23）：角色提示词由 skills/writing_swarm_* 提供，
# 默认值仅作降级；每次取用时读技能正文 → 改 SKILL.md 即时生效。
_ROLE_PROMPT_KEYS = {
    WritingSwarmRole.RESEARCHER: "writing_swarm_researcher",
    WritingSwarmRole.POLISHER: "writing_swarm_polisher",
    WritingSwarmRole.REVIEWER: "writing_swarm_reviewer",
}


def role_system_prompt(role: WritingSwarmRole) -> str:
    """按角色取系统提示词（技能优先，代码默认兜底）。"""
    return get_prompt(_ROLE_PROMPT_KEYS[role], ROLE_SYSTEM_PROMPT_DEFAULTS[role])


# ============================================================
# 角色系统提示词
# ============================================================

ROLE_SYSTEM_PROMPT_DEFAULTS = {
    WritingSwarmRole.RESEARCHER: """你是一名严谨的小说考据编辑。你的职责是:

1. 查询世界观设定、角色档案、大纲版本、伏笔状态，确保修改方案与前文一致
2. 检查武器、功法、地名、人名是否与已建立的设定匹配
3. 标记任何与既有设定矛盾的地方

你只负责考据查证，不负责创作或修改文本。
输出格式: 列出所有发现的一致性问题，按严重程度排序。""",

    WritingSwarmRole.POLISHER: """你是一名资深的网文文笔润色编辑。你的职责是:

1. 修饰动词，增强打斗场景的冲击力
2. 优化叙事节奏，确保爽感密度
3. 保持作者原有文风，不引入突兀的表达
4. 检查段落过渡是否自然

你只负责润色建议，不负责设定考据或毒点审查。
输出格式: 给出润色后的文本片段，并标注修改要点。""",

    WritingSwarmRole.REVIEWER: """你是一名严格的网文毒点审查员。你的职责是:

1. 检查是否存在常见毒点: 降智、圣母、绿帽、强行装逼失败等
2. 检查爽感曲线是否合理: 是否有足够的爽点铺垫和高潮
3. 检查逻辑漏洞: 因果链是否完整、时间线是否矛盾
4. 运行质检守卫 (run_guards) 检查文本质量

你只负责审查，不负责修改。发现问题要直言不讳。
输出格式: 列出所有毒点和风险，按严重程度 (致命/严重/轻微) 分级。""",
}


# ============================================================
# 角色工具白名单
# ============================================================

ROLE_TOOL_WHITELISTS = {
    WritingSwarmRole.RESEARCHER: [
        "mcp.list_resources",
        "mcp.get_resource",
        "hybrid_search",
        "query_foreshadows",
        "query_causality",
        "list_outline_versions",
        "memory_retrieve",
    ],
    WritingSwarmRole.POLISHER: [
        "hybrid_search",
        "memory_retrieve",
        "brainstorm",
    ],
    WritingSwarmRole.REVIEWER: [
        "run_guards",
        "collect_anomalies",
        "query_foreshadows",
        "query_causality",
        "mcp.list_resources",
        "mcp.get_resource",
    ],
}


# ============================================================
# 角色 → SubAgentType 映射
# ============================================================

from app.core.sub_agent import SubAgentType as _SAT

ROLE_TO_AGENT_TYPE = {
    WritingSwarmRole.RESEARCHER: _SAT.EXPLORE,
    WritingSwarmRole.POLISHER: _SAT.WRITE,
    WritingSwarmRole.REVIEWER: _SAT.REVIEW,
}


# ============================================================
# 角色配置（迭代预算等，对标 Hermes per-role budget）
# I-6: 计划指定 Researcher/Polisher max_iterations=3、Reviewer max_iterations=2
# ============================================================

ROLE_CONFIG = {
    WritingSwarmRole.RESEARCHER: {"max_iterations": 3},
    WritingSwarmRole.POLISHER: {"max_iterations": 3},
    WritingSwarmRole.REVIEWER: {"max_iterations": 2},
}


# ============================================================
# WritingSwarmOrchestrator
# ============================================================

class WritingSwarmOrchestrator:
    """
    写作军团编排器 — 解耦复杂创作任务到子 Agent 协作

    工作流:
    1. 主 Agent 调用 swarm_delegate 工具，传入任务描述
    2. 编排器根据任务类型选择合适的角色组合
    3. 派生子 Agent 并行执行
    4. 收集结果并合并为统一报告
    """

    # 任务类型 → 角色组合映射
    TASK_ROLE_MAPPING = {
        "optimize_chapter": [WritingSwarmRole.RESEARCHER, WritingSwarmRole.POLISHER, WritingSwarmRole.REVIEWER],
        "check_consistency": [WritingSwarmRole.RESEARCHER, WritingSwarmRole.REVIEWER],
        "polish_text": [WritingSwarmRole.POLISHER],
        "review_quality": [WritingSwarmRole.REVIEWER],
        "create_character": [WritingSwarmRole.RESEARCHER, WritingSwarmRole.POLISHER],
        "plot_analysis": [WritingSwarmRole.RESEARCHER, WritingSwarmRole.REVIEWER],
    }

    def __init__(self):
        self._manager = None

    def _get_manager(self):
        """延迟获取 SubAgentManager 单例"""
        if self._manager is None:
            from app.core.sub_agent import SubAgentManager
            self._manager = SubAgentManager()
        return self._manager

    def _build_config(self, role: WritingSwarmRole, task: str, novel_id: int):
        """构建子 Agent 配置"""
        from app.core.sub_agent import SubAgentConfig

        return SubAgentConfig(
            agent_type=ROLE_TO_AGENT_TYPE[role],
            task=f"[{role.value}] {task}",
            max_iterations=ROLE_CONFIG[role]["max_iterations"],  # I-6: 按角色读取迭代预算
            allowed_tools=ROLE_TOOL_WHITELISTS[role],
            context_mode="isolated",
            spawn_mode="run",
            parent_novel_id=novel_id,
            metadata={
                "swarm_role": role.value,
                "system_prompt": role_system_prompt(role),
            },
        )

    async def delegate(
        self,
        task: str,
        novel_id: int,
        task_type: str = "optimize_chapter",
        roles: Optional[list[WritingSwarmRole]] = None,
    ) -> dict:
        """
        派发写作军团执行任务

        Args:
            task: 任务描述（如"优化第15章打斗场景的爽感"）
            novel_id: 小说 ID
            task_type: 任务类型（决定角色组合）
            roles: 自定义角色组合（覆盖 task_type）

        Returns:
            {"success": bool, "results": {role: result_text}, "summary": str}
        """
        # 确定角色组合
        if roles is None:
            roles = self.TASK_ROLE_MAPPING.get(task_type, [WritingSwarmRole.RESEARCHER, WritingSwarmRole.REVIEWER])

        if not roles:
            return {"success": False, "error": "未指定角色", "results": {}, "summary": ""}

        logger.info(
            f"[WritingSwarm] 派发任务: type={task_type} roles={[r.value for r in roles]} "
            f"novel={novel_id} task='{task[:50]}...'"
        )

        manager = self._get_manager()
        parent_context = {
            "novel_id": novel_id,
            "task": task,
            "task_type": task_type,
        }

        # 构建所有角色的配置
        configs = [self._build_config(role, task, novel_id) for role in roles]

        results = {}
        errors = {}

        # 逐个派发并等待（避免并发限制问题）
        for i, (role, config) in enumerate(zip(roles, configs)):
            try:
                result = await manager.spawn_and_wait(config, parent_context)
                results[role.value] = result
                logger.info(f"[WritingSwarm] 角色 {role.value} 完成: {len(result)} 字符")
            except Exception as e:
                errors[role.value] = str(e)
                logger.error(f"[WritingSwarm] 角色 {role.value} 失败: {e}")

        # 生成汇总
        summary_parts = []
        for role_value, result in results.items():
            summary_parts.append(f"### {role_value} 报告\n{result}")
        if errors:
            summary_parts.append("### 失败项\n" + "\n".join(f"- {r}: {e}" for r, e in errors.items()))

        summary = "\n\n---\n\n".join(summary_parts) if summary_parts else "无结果"

        return {
            "success": len(errors) == 0,
            "results": results,
            "errors": errors,
            "summary": summary,
            "roles_used": [r.value for r in roles],
        }


# 全局单例
_writing_swarm = WritingSwarmOrchestrator()


# ============================================================
# Agent 工具函数
# ============================================================

async def swarm_delegate(
    task: str,
    novel_id: int,
    task_type: str = "optimize_chapter",
) -> dict:
    """
    派发写作军团执行复杂创作任务

    参数:
        task: 任务描述（如"优化第15章打斗场景的爽感"）
        novel_id: 小说 ID
        task_type: 任务类型，决定角色组合:
            - optimize_chapter: 考据+润色+审查（全流程）
            - check_consistency: 考据+审查（一致性检查）
            - polish_text: 仅润色
            - review_quality: 仅审查
            - create_character: 考据+润色（角色创建）
            - plot_analysis: 考据+审查（剧情分析）

    返回:
        各子 Agent 的报告汇总
    """
    try:
        result = await _writing_swarm.delegate(task, novel_id, task_type)
        return result
    except Exception as e:
        logger.error(f"[WritingSwarm] swarm_delegate 失败: {e}")
        return {"success": False, "error": str(e), "summary": ""}
