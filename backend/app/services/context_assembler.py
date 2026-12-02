"""
上下文装配器 (Context Assembler)

将 ContextRetriever 检索到的语义上下文按 token 预算组装为结构化输出，
为 LLM 创作提供精炼的上下文提示。

优先级：角色 > 伏笔 > 世界观设定
"""

import logging
from typing import Any, Dict, List

from app.services.context_retriever import get_retriever

logger = logging.getLogger(__name__)

_MAX_ITEM_CHARS = 200


def _truncate(text: str, max_chars: int = _MAX_ITEM_CHARS) -> str:
    """截断文本到指定长度，超长则截断并加省略号。"""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."


def _build_summary(
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    world_settings: List[Dict[str, Any]],
) -> str:
    """拼装人类可读的上下文摘要字符串。"""
    parts: List[str] = []
    if characters:
        names = [c.get("name", "?") for c in characters]
        parts.append(f"角色({len(characters)}): {', '.join(names)}")
    if foreshadows:
        names = [f.get("name", f.get("description", "?")[:20]) for f in foreshadows]
        parts.append(f"伏笔({len(foreshadows)}): {', '.join(names)}")
    if world_settings:
        names = [w.get("name", w.get("category", "?")) for w in world_settings]
        parts.append(f"世界观({len(world_settings)}): {', '.join(names)}")
    return " | ".join(parts) if parts else "(无上下文)"


def assemble_context(
    chapter_content: str,
    chapter_no: int,
    novel_id: int,
    token_budget: int = 4000,
) -> Dict[str, Any]:
    """
    根据章节内容语义检索相关上下文，并按 token 预算裁剪装配。

    Args:
        chapter_content: 当前章节正文（用于语义检索 query）
        chapter_no: 章节编号
        novel_id: 小说 ID
        token_budget: token 预算上限（粗略按 1 token ≈ 2 中文字符估算）

    Returns:
        {
            "chapter_no": int,
            "novel_id": int,
            "characters": [str, ...],
            "foreshadows": [str, ...],
            "world_settings": [str, ...],
            "summary": str,
        }
    """
    retriever = get_retriever()
    char_budget = token_budget * 2  # 粗略中文字数预算

    # 按优先级检索（角色 > 伏笔 > 世界观）
    raw_chars = retriever.retrieve(chapter_content, novel_id, n_results=8, type_filter="character")
    raw_foreshadows = retriever.retrieve(chapter_content, novel_id, n_results=6, type_filter="foreshadow")
    raw_worlds = retriever.retrieve(chapter_content, novel_id, n_results=5, type_filter="world_setting")

    # 截断 + 分配预算：角色优先
    characters: List[str] = []
    used = 0
    for item in raw_chars:
        t = _truncate(item.get("document", ""))
        if used + len(t) > char_budget:
            break
        characters.append(t)
        used += len(t)

    foreshadows: List[str] = []
    for item in raw_foreshadows:
        t = _truncate(item.get("document", ""))
        if used + len(t) > char_budget:
            break
        foreshadows.append(t)
        used += len(t)

    world_settings: List[str] = []
    for item in raw_worlds:
        t = _truncate(item.get("document", ""))
        if used + len(t) > char_budget:
            break
        world_settings.append(t)
        used += len(t)

    summary = _build_summary(
        [{"name": "?"} for _ in characters],
        [{"name": "?"} for _ in foreshadows],
        [{"name": "?"} for _ in world_settings],
    )
    # 用截断后的列表重建 summary，更准确
    summary = f"角色×{len(characters)}, 伏笔×{len(foreshadows)}, 世界观×{len(world_settings)}"

    result = {
        "chapter_no": chapter_no,
        "novel_id": novel_id,
        "characters": characters,
        "foreshadows": foreshadows,
        "world_settings": world_settings,
        "summary": summary,
    }

    logger.info(
        f"[ContextAssembler] chapter={chapter_no}, novel={novel_id}, "
        f"budget={token_budget}, used_chars={used}/{char_budget}, "
        f"chars={len(characters)}, fs={len(foreshadows)}, ws={len(world_settings)}"
    )
    return result
