# -*- coding: utf-8 -*-
"""连写滚动记忆：真 AI 摘要 + 人物状态 / 设定 / 伏笔追踪（单一职责）。

为什么独立：连写主循环只负责“生成与落库”，摘要与追踪是另一件可独立降级的事。
本服务永远不抛异常——摘要失败时返回“前 120 字 + 结尾 100 字”的字符串兜底，
并标记 ``degraded=True``，保证连写不断档。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_S = 90.0
SUMMARY_MAX_TOKENS = 3000
MEMORY_PROMPT_ITEMS = 6

_GENRE_HINTS = (
    (r"玄幻|仙侠|修真|高武|系统", "重点盯：境界、法宝、功法、资产、势力归属的变化。"),
    (r"都市|言情|甜宠|婚恋", "重点盯：合同、信物、秘密、债务、亲密关系的变化。"),
    (r"古言|宫斗|宅斗|宫廷", "重点盯：位分、势力站队、礼制约束、家族关系的变化。"),
    (r"悬疑|灵异|规则怪谈|刑侦", "重点盯：线索、证物、时间线、谁知道了什么的变化。"),
)


def _genre_hint(genre: str) -> str:
    text = str(genre or "")
    for pattern, hint in _GENRE_HINTS:
        if re.search(pattern, text):
            return hint
    return "重点盯：本章新出现且后文必须记住的人、物、地、规则与未解悬念。"


def resolve_model_spec(model_id: Optional[str]) -> Optional[Dict[str, str]]:
    """按配置 id/modelId 找摘要模型；找不到返回 None（走网关默认模型）。"""
    sel = str(model_id or "").strip()
    if not sel:
        return None
    try:
        from app.core.llm_helper import load_model_config

        for m in load_model_config().get("models") or []:
            if not isinstance(m, dict) or m.get("enabled", True) is False:
                continue
            if str(m.get("id") or "") == sel or str(m.get("modelId") or "") == sel:
                return {
                    "model_id": str(m.get("modelId") or m.get("id") or ""),
                    "provider": str(m.get("provider") or "deepseek"),
                    "base_url": str(m.get("baseUrl") or ""),
                    "api_key": str(m.get("apiKey") or ""),
                }
    except Exception as exc:
        logger.warning("[BatchSummary] 解析摘要模型失败: %s", exc)
    return None


def _parse_obj(raw: str) -> Optional[Dict[str, Any]]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        from app.core.json_repair import strip_thinking

        text = strip_thinking(text)
    except Exception:
        text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I)
        text = re.sub(r"<think>[\s\S]*$", "", text, flags=re.I)
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()

    start = text.find("{")
    end = text.rfind("}")
    candidate = text[start:end + 1] if start >= 0 and end > start else text
    for c in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            # strict=False：允许字符串里出现模型偶发的裸换行（否则整条记忆降级）
            obj = json.loads(c, strict=False)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    try:
        from app.core.json_repair import regex_fix_json

        obj = json.loads(regex_fix_json(candidate))
        if isinstance(obj, dict):
            return obj
    except Exception as exc:
        logger.debug("[BatchSummary] regex_fix_json 解析未命中: %s", exc)
    try:
        # 截断补全：模型把 JSON 写到一半就被 max_tokens 截断时，尽量救回已写字段
        from app.core.json_repair import safe_parse_json

        obj = safe_parse_json(candidate)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _as_list(value: Any, limit: int = 12) -> List[str]:
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value[:limit]:
        text = str(item or "").strip()
        if text:
            out.append(text[:120])
    return out


def _fallback(text: str) -> Dict[str, Any]:
    body = str(text or "").strip()
    summary = (body[:120] + "…结尾：" + body[-100:]) if len(body) > 240 else body[:220]
    return {
        "summary": summary.strip(),
        "characters": [],
        "settings": [],
        "foreshadows_new": [],
        "foreshadows_paid": [],
        "facts": [],
        "degraded": True,
    }


async def summarize_chapter(
    text: str,
    *,
    chapter_no: int,
    genre: str = "",
    model_id: Optional[str] = None,
) -> Dict[str, Any]:
    """生成结构化滚动记忆；任何失败都降级为字符串摘要，绝不抛。"""
    body = str(text or "").strip()
    if not body:
        return _fallback("")

    prompt = (
        f"你是长篇连载的责任编辑。读完第{chapter_no}章，只输出 JSON 对象，不要解释、不要围栏。\n"
        f"题材：{genre or '未指定'}。{_genre_hint(genre)}\n"
        "格式：\n"
        '{"summary":"120字内本章事实摘要（不评价、不剧透后文）",'
        '"characters":[{"name":"人名","change":"身份/关系/状态变化，20字内"}],'
        '"settings":["本章新增或明确的设定/物品/地点/规则，15字内"],'
        '"foreshadows_new":["新埋下的伏笔，20字内"],'
        '"foreshadows_paid":["本章回收的旧伏笔，20字内"],'
        '"facts":["下一章必须记住的硬事实（数字/地点/伤势/约定），20字内"]}\n'
        "硬性要求：summary 100 字内；每个数组最多 4 项；找不到的字段给空数组；"
        "禁止编造原文没有的内容；只输出 JSON 对象，第一个字符必须是 {，最后一个字符必须是 }。\n\n"
        f"【本章正文】\n{body[:12000]}"
    )
    spec = resolve_model_spec(model_id)
    kwargs: Dict[str, Any] = {
        "messages": [
            {"role": "system", "content": "你是严谨的长篇网文责编，只依据给定正文做结构化记录。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": SUMMARY_MAX_TOKENS,
        "timeout_seconds": SUMMARY_TIMEOUT_S,
        "feature_domain": "auditing",
    }
    if spec:
        kwargs.update({
            "model": spec["model_id"],
            "provider": spec["provider"],
            "base_url": spec["base_url"],
            "api_key": spec["api_key"],
        })
    from app.core.llm_helper import call_llm

    last_raw = ""
    for attempt in range(2):
        try:
            raw = await call_llm(**kwargs)
            last_raw = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
            obj = _parse_obj(last_raw)
            if not obj or not str(obj.get("summary") or "").strip():
                logger.warning(
                    "[BatchSummary] 第%s章摘要解析失败（第%s次），raw=%s",
                    chapter_no, attempt + 1, last_raw[:240],
                )
                if attempt == 0:
                    kwargs["messages"] = list(kwargs["messages"]) + [{
                        "role": "system",
                        "content": (
                            "上一次输出不是合法 JSON（被截断或写成了解释）。"
                            "这次只输出一个 JSON 对象，第一个字符必须是 {，最后一个字符必须是 }；"
                            "每个数组最多 4 项，summary 100 字内。"
                        ),
                    }]
                continue
            characters: List[Dict[str, str]] = []
            for item in (obj.get("characters") or [])[:12]:
                if isinstance(item, dict) and str(item.get("name") or "").strip():
                    characters.append({
                        "name": str(item.get("name"))[:20],
                        "change": str(item.get("change") or "")[:60],
                    })
            return {
                "summary": str(obj.get("summary")).strip()[:220],
                "characters": characters,
                "settings": _as_list(obj.get("settings")),
                "foreshadows_new": _as_list(obj.get("foreshadows_new")),
                "foreshadows_paid": _as_list(obj.get("foreshadows_paid")),
                "facts": _as_list(obj.get("facts")),
                "degraded": False,
            }
        except Exception as exc:
            logger.warning(
                "[BatchSummary] 第%s章摘要调用失败（第%s次），降级重试: %s",
                chapter_no, attempt + 1, exc,
            )
    logger.warning("[BatchSummary] 第%s章摘要两次均失败，使用字符串兜底", chapter_no)
    return _fallback(body)


def format_memory_block(memories: List[Dict[str, Any]]) -> str:
    """把最近 N 章记忆压成提示词块：摘要 + 人物状态 + 未回收伏笔 + 硬事实。"""
    if not memories:
        return ""
    recent = memories[-MEMORY_PROMPT_ITEMS:]
    lines: List[str] = ["【前情 AI 摘要（按时间顺序）】"]
    for mem in recent:
        cno = mem.get("chapter_no")
        prefix = f"第{cno}章：" if cno else "- "
        lines.append(prefix + str(mem.get("summary") or "").strip())

    char_latest: Dict[str, str] = {}
    for mem in memories:
        for item in mem.get("characters") or []:
            name = str(item.get("name") or "").strip()
            change = str(item.get("change") or "").strip()
            if name and change:
                char_latest[name] = change
    if char_latest:
        lines.append("\n【人物当前状态（取最近一次变化）】")
        for name, change in list(char_latest.items())[-12:]:
            lines.append(f"- {name}：{change}")

    paid = {
        str(x).strip()
        for mem in memories
        for x in (mem.get("foreshadows_paid") or [])
        if str(x).strip()
    }
    open_items: List[str] = []
    for mem in memories:
        for item in mem.get("foreshadows_new") or []:
            text = str(item).strip()
            if text and text not in paid and text not in open_items:
                open_items.append(text)
    if open_items:
        lines.append("\n【未回收伏笔（本章可推进或回收）】")
        lines.extend(f"- {x}" for x in open_items[-10:])

    facts: List[str] = []
    for mem in recent:
        for item in mem.get("facts") or []:
            text = str(item).strip()
            if text and text not in facts:
                facts.append(text)
    if facts:
        lines.append("\n【必须记住的硬事实】")
        lines.extend(f"- {x}" for x in facts[-10:])

    return "\n".join(lines)
