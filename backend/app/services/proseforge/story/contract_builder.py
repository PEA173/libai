"""Chapter contract builder — generates writing contracts from context."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

import aiosqlite

from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt


CONTRACT_PROMPT_DEFAULT = (
"""你是一位长篇小说的编辑助手。根据以下信息，为第{chapter_no}章生成一份写作合同。

{context}

请以JSON格式返回合同：
{{
    "chapter_no": {chapter_no},
    "chapter_title": "建议章节标题",
    "chapter_type": "normal",
    "required_scene_goal": "本章必须达成的场景目标",
    "active_characters": ["活跃角色列表"],
    "open_promises_to_keep": ["需要兑现的伏笔"],
    "forbidden_changes": ["禁止变更的设定"],
    "target_scenes": ["目标场景描述"],
    "emotional_arc": "情感弧线描述",
    "tension_target": 0-100
}}"""
)


async def build_chapter_contract(
    db: aiosqlite.Connection,
    novel_id: int,
    chapter_no: int,
    context_pack: dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Build a writing contract for a chapter."""
    context_pack = context_pack or {}
    
    context_str = ""
    if context_pack.get("prev_chapter_summary"):
        context_str += f"上一章摘要: {json.dumps(context_pack['prev_chapter_summary'], ensure_ascii=False)}\n"
    if context_pack.get("characters"):
        context_str += f"活跃角色: {json.dumps(context_pack['characters'], ensure_ascii=False)}\n"
    if context_pack.get("foreshadowings"):
        context_str += f"开放伏笔: {json.dumps(context_pack['foreshadowings'], ensure_ascii=False)}\n"
    if context_pack.get("world_state"):
        context_str += f"世界状态: {json.dumps(context_pack['world_state'], ensure_ascii=False)}\n"
    
    prompt = get_prompt("contract", CONTRACT_PROMPT_DEFAULT).format(chapter_no=chapter_no, context=context_str or "无上下文")
    
    try:
        response = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4,
            max_tokens=2000,
        )
        contract = json.loads(response)
    except Exception:
        contract = {
            "chapter_no": chapter_no,
            "chapter_title": f"第{chapter_no}章",
            "chapter_type": "normal",
            "required_scene_goal": "",
            "active_characters": [],
            "open_promises_to_keep": [],
            "forbidden_changes": [],
            "target_scenes": [],
            "emotional_arc": "",
            "tension_target": 50,
        }
    
    # Save to database
    await db.execute(
        "INSERT OR REPLACE INTO pf_story_contracts (novel_id, chapter_no, contract_type, contract_json) VALUES (?, ?, 'chapter', ?)",
        (novel_id, chapter_no, json.dumps(contract, ensure_ascii=False)),
    )
    await db.commit()
    
    return contract
