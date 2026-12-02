# -*- coding: utf-8 -*-
"""
G-008 情节细化模板 — 复用 WriterHelper F-014 PROMPT-002 资深网文策划

WriterHelper 原始：
  systemPrompt: "你是一位资深网文策划，擅长把章节梗概细化为结构紧凑、可执行性强的剧情大纲。..."
  temperature: 0.85
  variables: chapter_context / outline / chapter_outline / prev_ending / extraInstructions
  output: Plot outline JSON/text with open-push-peak-close structure

本模块仅提供 PromptComposer，不新增 Store/State/Schema/Pipeline；
复用现有 llm_helper + context 组装逻辑（与 ai.py:_build_write_context 同源，轻量 5 源）
"""
from typing import List, Dict, Any, Optional
from app.core.prompt_registry import get_prompt


PLOT_SYSTEM_PROMPT_DEFAULT = (
"你是一位资深网文策划，擅长把章节梗概细化为结构紧凑、可执行性强的剧情大纲。"
    "你的核心能力：\n"
    "1. 将简短的章节梗概拆解为「开场-推进-高潮-收尾」的完整节奏\n"
    "2. 精准设计爽点/虐点与情绪起伏，把控读者爽感\n"
    "3. 规划关键对话与场景转换，确保画面感与代入感\n"
    "4. 章末必留钩子，制造「不翻下一页就睡不着」的悬念"
)

PLOT_TEMPERATURE = 0.85


def compose_plot_messages(
    context: Dict[str, Any],
    chapter_outline: str,
    extra_instructions: str = "",
) -> List[Dict[str, str]]:
    """
    组装 plot 细化 messages，顺序与 WriterHelper build_plot_prompt 一致：
      chapter_context > outline > chapter_outline > prev_ending > extraInstructions
    context: 来自 _build_plot_context 的字典
    chapter_outline: 本章梗概（用户输入，必填）
    extra_instructions: 额外指令（可选）
    """
    sys_parts: List[str] = [get_prompt("plot_detail_planner", get_prompt("plot_system", PLOT_SYSTEM_PROMPT_DEFAULT))]

    # 上下文块（仅当有值时注入，避免空块污染；G-009 长记忆 RAG 按 per-novel Top-K 注入 other_settings 等价块）
    if context.get("chapter_context"):
        sys_parts.append(f"# 当前章节上下文\n{context['chapter_context']}")
    if context.get("outline"):
        sys_parts.append(f"# 全书大纲\n{context['outline']}")
    if context.get("prev_ending"):
        sys_parts.append(f"# 上一章结尾（衔接点）\n{context['prev_ending']}")
    if context.get("long_memory_text"):
        sys_parts.append(f"# 长记忆检索（向量 RAG Top-K，其他章节相关片段）\n{context['long_memory_text']}")
    # 章节梗概为本次细化的核心输入，单独作为用户意图载体
    # 但同时也在 system 侧提供一次上下文镜像，确保与 WriterHelper 的 build_plot_prompt 一致
    # extraInstructions 仅追加到 user 侧（WriterHelper 的 build_plot_prompt extraInstructions 变量）

    system_prompt = "\n\n".join(sys_parts)

    user_parts: List[str] = []
    user_parts.append(f"请将以下章节梗概细化为可执行大纲（开场-推进-高潮-收尾 四段，每段含关键对话/场景/情绪钩子）：\n\n{chapter_outline.strip()}")
    if extra_instructions and extra_instructions.strip():
        user_parts.append(f"额外要求：{extra_instructions.strip()}")
    user_parts.append("要求：严格保持四段节奏，爽点/虐点交替，章末必留钩子；只输出细化后的大纲，不要额外解释。")

    user_prompt = "\n\n".join(user_parts)

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
