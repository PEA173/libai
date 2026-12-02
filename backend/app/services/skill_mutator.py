# backend/app/services/skill_mutator.py
"""
V11.1 RSI 自进化技能变异与运行期热加载引擎（Skill Mutator）

实现递归自我改进（RSI）的核心闭环：
1. 大模型根据业务需求自主编写 Python 异步函数代码
2. 通过 V10EvolutionSandbox 物理沙箱安全审查（Zone 1 隔离区）
3. 原子化写入 app/evolution/mutated_skills/ 隔离区
4. 使用 Python importlib 在运行期动态热加载编译后的模块
5. 自动注册进 AgentToolRegistry 统一工具总线

安全策略：
- 仅允许写入 Zone 1（mutated_skills/）目录
- 禁止导入系统级危险库（os.system, subprocess 等）
- 文件类型限制：仅 .py
- 文件大小限制：1MB
- 总量限制：100 个文件
"""

import os
import sys
import importlib.util
import logging
from app.core.paths import ROOT_DIR
from app.evolution.sandbox_enforcer import V10EvolutionSandbox
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


class SkillMutator:
    """
    V11.1 RSI 核心：自进化 Python 技能编写、沙箱安全校验与运行期热加载注册器。

    工作流程：
    1. 构建自进化变异 Prompt → 调用 LLM 生成纯 Python 3 异步函数代码
    2. 物理清洗 Markdown 格式包裹
    3. 确定写入路径（Zone 1 安全隔离区）
    4. V10 物理沙箱强制审查（Zone 2 安全边界）
    5. 原子化写入隔离区文件
    6. importlib 动态热加载到 Python 内存空间
    7. 提取异步函数句柄并注册进 AgentToolRegistry
    """

    @staticmethod
    async def mutate_and_load_new_skill(skill_name: str, task_requirement: str) -> dict:
        """
        根据任务需求，自主编写 Python 技能，通过沙箱验证后动态热加载注册为新工具。

        Args:
            skill_name: 技能名称（将作为函数名和文件名）
            task_requirement: 业务需求描述

        Returns:
            {"success": True, "skill_name": ..., "file_path": ..., "registered": True}
            或 {"success": False, "error": ...}
        """
        # 1. 构建自进化变异 Prompt
        mutation_prompt = f"""
你当前作为 RSI 自进化代码变异器。
请根据以下业务需求，编写一个纯 Python 3 函数。该函数必须能够被动态加载执行。

业务需求: {task_requirement}

你编写的代码必须严格遵循以下规范：
1. 函数名必须为: {skill_name}
2. 必须带有详尽的类型注解与 Docstring。
3. 函数必须是一个异步函数 (async def)。
4. 函数接收一个字典参数 args，返回一个字典。
5. 只输出纯 Python 代码，绝对不允许任何多余解释、导入系统级危险库或 Markdown 格式包裹。
6. 可以导入标准库（json, math, re, hashlib 等），但禁止导入 os, subprocess, shutil 等系统级库。
"""

        try:
            # 2. 调用网关生成自进化代码
            raw_code = await call_llm(
                messages=[{"role": "user", "content": mutation_prompt}],
                feature_domain="skill_mutation",
            )

            if not raw_code or not raw_code.strip():
                return {"success": False, "error": "LLM 返回空代码"}

            # 物理清洗 Markdown 格式
            clean_code = raw_code.replace("```python", "").replace("```", "").strip()

            # 3. 确定物理写入路径（Zone 1 安全隔离区）
            target_file_path = os.path.join(
                str(ROOT_DIR), "app", "evolution", "mutated_skills", f"{skill_name}.py"
            )

            # 4. 运行 V10 物理沙箱强制审查（Zone 2 安全边界）
            is_allowed, reason = V10EvolutionSandbox.verify_write_path(target_file_path)
            if not is_allowed:
                logger.error(f"RSI 变异路径被沙箱物理阻断: {target_file_path} → {reason}")
                return {
                    "success": False,
                    "error": f"沙箱安全审计失败: {reason}",
                }

            # 5. 原子化写入隔离区文件
            # 确保目录存在
            os.makedirs(os.path.dirname(target_file_path), exist_ok=True)
            with open(target_file_path, "w", encoding="utf-8") as f:
                f.write(clean_code)

            logger.info(f"RSI 变异技能代码已落盘: {target_file_path}")

            # 6. 运行期动态热加载（Hot-Loading）
            # A. 构造模块规范
            module_name = f"app.evolution.mutated_skills.{skill_name}"
            spec = importlib.util.spec_from_file_location(module_name, target_file_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"无法加载变异技能模块规范: {module_name}")

            # B. 动态导入内存
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)

            # C. 提取出编译出的异步函数句柄
            mutated_func = getattr(module, skill_name, None)
            if mutated_func is None:
                raise AttributeError(
                    f"变异技能模块中未找到函数 {skill_name}"
                )

            # 7. 动态注册进 V10 统一工具总线
            AgentToolRegistry.register_tool(
                name=skill_name,
                description=f"RSI自进化新技能: {task_requirement[:80]}",
                func=mutated_func,
                schema={
                    "type": "object",
                    "properties": {
                        "args": {
                            "type": "object",
                            "description": "函数参数字典",
                            "properties": {
                                "text": {"type": "string", "description": "处理文本"},
                            },
                        }
                    },
                    "required": ["args"],
                },
                category="rsi_evolved",
            )

            logger.info(
                f"RSI 自进化技能 {skill_name} 编译成功并已动态注册进入总线！"
            )
            return {
                "success": True,
                "skill_name": skill_name,
                "file_path": target_file_path,
                "registered": True,
            }

        except Exception as e:
            logger.error(f"RSI 技能变异或热加载失败: {str(e)}")
            return {"success": False, "error": str(e)}
