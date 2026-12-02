"""ask_user_question —— 让全局 AI 助手**主动提问**（对齐 DSH 的同名工具）。

背景（2026-10-21 用户反馈「全局 ai 助手还不主动提问」）：
此前系统里**根本没有**任何提问能力 —— 助手遇到信息不足时只会自行猜测或直接开做。
这里按 DeepSeek Harness 的 `ask_user_question` 语义补上：
  questions: [{ id, header?, question, options?: [{label, description?}], multi_select? }]

与 DSH 的差异（刻意为之，避免把「挂起-恢复」这种重机制塞进本轮）：
DSH 会**阻塞**在提问处、等用户答完再继续同一轮；这里改为「用提问结束本轮」——
助手提出结构化问题后停下，用户点选项或直接回复即进入下一轮。
对用户而言效果一致（先澄清、再动手），但不需要在 SSE 流里做双向挂起/恢复。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

# 上限：问题数 / 每题选项数 —— 防止模型一次抛出二十个问题把界面淹没
MAX_QUESTIONS = 4
MAX_OPTIONS = 6
MAX_LABEL_LEN = 80
MAX_QUESTION_LEN = 400


def normalize_questions(raw: Any) -> List[Dict[str, Any]]:
    """把模型给的原始参数收敛成前端可渲染的形状。

    宽松入参、严格出参：模型偶尔会传 `{"questions": [...]}` / 直接传数组 / 传单条对象，
    这里统一成 `list[dict]`，并把非法项丢掉（而不是抛错让整轮对话失败）。
    """
    items: Any = raw
    if isinstance(raw, dict):
        # 兼容 {"questions": [...]}、{"0": {...}} 这类形态
        items = raw.get("questions")
        if items is None:
            items = [raw] if raw.get("question") else []
    elif isinstance(raw, str):
        # 裸字符串当一个问题；数字/布尔之类当作脏值丢掉（不该变成「12345 是什么？」）
        items = [{"question": raw}] if raw.strip() else []

    if not isinstance(items, list):
        return []

    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if len(out) >= MAX_QUESTIONS:
            break
        if isinstance(item, str):
            item = {"question": item}
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        if not question:
            continue

        options: List[Dict[str, str]] = []
        raw_options = item.get("options")
        if isinstance(raw_options, list):
            for opt in raw_options:
                if len(options) >= MAX_OPTIONS:
                    break
                if isinstance(opt, str):
                    label, desc = opt.strip(), ""
                elif isinstance(opt, dict):
                    label = str(opt.get("label") or opt.get("value") or "").strip()
                    desc = str(opt.get("description") or "").strip()
                else:
                    continue
                if not label:
                    continue
                entry = {"label": label[:MAX_LABEL_LEN]}
                if desc:
                    entry["description"] = desc
                options.append(entry)

        out.append({
            "id": str(item.get("id") or f"q{idx + 1}"),
            "header": str(item.get("header") or "").strip()[:MAX_LABEL_LEN],
            "question": question[:MAX_QUESTION_LEN],
            "options": options,
            "multi_select": bool(item.get("multi_select") or item.get("multiSelect")),
        })
    return out


async def ask_user_question(questions: Any = None, **kwargs: Any) -> Dict[str, Any]:
    """注册到工具总线的实现。

    注意：**这个工具不产生副作用**（READ 权限）。它只把问题归一化后回传，
    由 `assistant_tool_loop` 转成 `user_question` SSE 事件，前端渲染成提问卡片。
    """
    if questions is None:
        questions = kwargs.get("questions")
    normalized = normalize_questions(questions)
    if not normalized:
        return {
            "success": False,
            "error": "questions 为空或格式不正确：需要 [{question, options?}] 形状",
        }
    return {
        "success": True,
        "data": {"questions": normalized, "count": len(normalized)},
    }


def register_ask_user_tool() -> bool:
    """把 ask_user_question 注册进 AgentToolRegistry（幂等）。"""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        AgentToolRegistry.register_tool(
            name="ask_user_question",
            description=(
                "向用户提出结构化澄清问题（信息不足时**先问再做**）。"
                "questions 为数组，每项 {question, header?, options?: [{label, description?}], multi_select?}。"
                "必须给出 2-6 个可点击选项，让用户一键回答；提出后本轮结束，等用户选择或补充。"
                "适用于：目标作品/章节不明确、范围与篇幅不清、风格取向有歧义、"
                "多个方案需要用户拍板、是否执行破坏性操作需要确认。"
                "不要用它问自己能从上下文推断出来的东西。"
            ),
            func=ask_user_question,
            schema={
                "type": "object",
                "properties": {
                    "questions": {
                        "type": "array",
                        "description": "1-4 个问题",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "header": {"type": "string", "description": "短标题，如「确认」"},
                                "question": {"type": "string", "description": "问题正文"},
                                "multi_select": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "label": {"type": "string"},
                                            "description": {"type": "string"},
                                        },
                                        "required": ["label"],
                                    },
                                },
                            },
                            "required": ["question"],
                        },
                    }
                },
                "required": ["questions"],
            },
            category="interaction",
            permission_level="READ",
        )
        logger.info("[AskUser] ask_user_question 工具已注册")
        return True
    except Exception as e:
        logger.warning("[AskUser] 注册失败: %s", e)
        return False
