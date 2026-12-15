"""创作策略（Generation Strategy）唯一真源。

正文生成、卡片生成、AI 对话与审稿共用同一份策略归一/提示块文案，
避免每条链路各写一套边界标签或锁定内容格式。

策略来自前端 localStorage（按 novel_id 存），请求体以 `strategy` 字段携带；
后端只接受最小结构，未知字段一律丢弃，并对长度做硬上限。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

STRATEGY_BOUNDARY_LABELS = {
    "plot_facts": "不改变已发生剧情事实",
    "no_new_settings": "不擅自引入未经确认的新设定或新人物",
    "character_core": "不修改角色核心性格与人设",
    "pov": "不改变叙事视角（第三人称/第一人称保持绝对一致）",
    "timeline": "不打乱时间线与因果先后",
    "preserve_foreshadow": "不破坏已有伏笔与线索",
    "keep_goal": "不偏离本章既定剧情目标",
    "preserve_author_intent": "严格尊重作者表达意图",
    "preserve_narrative_voice": "保持本书叙事文风声线",
}
STRATEGY_MAX_LOCKED = 20
STRATEGY_MAX_LOCKED_CHARS = 500
STRATEGY_MAX_CUSTOM_CHARS = 2000


def normalize_generation_strategy(raw: Any) -> Dict[str, Any]:
    """把前端创作策略规整成生成链路可用的最小结构（兼容 camel/snake 两种键）。

    只接受 dict；锁定内容最多 20 条、单条 500 字，custom_prompt 最多 2000 字，
    防止策略把提示词撑爆。未知字段一律丢弃。
    """
    if not isinstance(raw, dict):
        return {}
    spans_raw = raw.get("locked_spans")
    if not isinstance(spans_raw, list):
        spans_raw = raw.get("lockedSpans")
    locked: List[Dict[str, Any]] = []
    for item in (spans_raw if isinstance(spans_raw, list) else [])[:STRATEGY_MAX_LOCKED]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()[:STRATEGY_MAX_LOCKED_CHARS]
        if text:
            locked.append({"index": len(locked), "text": text})
    boundaries = [
        str(b) for b in (raw.get("boundaries") or []) if isinstance(b, str) and b.strip()
    ]
    goals = [str(g) for g in (raw.get("goals") or []) if isinstance(g, str) and g.strip()]
    custom = str(raw.get("custom_prompt") or raw.get("customPrompt") or "").strip()
    gf_raw = str(raw.get("goldfinger_secrecy") or raw.get("goldfingerSecrecy") or "").strip().lower()
    goldfinger_secrecy = gf_raw if gf_raw in ("strict", "confidant", "gradual") else ""
    only_scene_characters = bool(
        raw.get("only_scene_characters")
        if "only_scene_characters" in raw
        else raw.get("onlySceneCharacters", False)
    )
    return {
        "locked_spans": locked,
        "boundaries": boundaries,
        "goals": goals,
        "custom_prompt": custom[:STRATEGY_MAX_CUSTOM_CHARS],
        "goldfinger_secrecy": goldfinger_secrecy,
        "only_scene_characters": only_scene_characters,
    }


def strategy_prompt_blocks(strategy: Dict[str, Any]) -> List[str]:
    """创作策略 → 系统提示块。生成链路（直写/抽卡/抽卡对比/对话/审稿）共用这份文案。"""
    blocks: List[str] = []
    locked_texts = [s["text"] for s in (strategy.get("locked_spans") or []) if s.get("text")]
    if locked_texts:
        blocks.append(
            "# 【作者绝对锁定内容（P0 逐字保护，严禁违背或篡改）】\n"
            + "\n".join(f"- {t}" for t in locked_texts)
        )
    boundaries = strategy.get("boundaries") or []
    if boundaries:
        labels = [STRATEGY_BOUNDARY_LABELS.get(b, b) for b in boundaries]
        blocks.append("# 【创作边界硬性纪律（严禁跨越）】\n" + "\n".join(f"- {l}" for l in labels))
    if "de_ai" in (strategy.get("goals") or []):
        blocks.append(
            "# 【去AI味高阶禁令】\n"
            "- 严禁章末空洞哲理升华\n"
            "- 严禁机械三排比短句\n"
            "- 严禁滥用破折号（——）\n"
            "- 消除「不是…而是…」转折变体\n"
            "- 剔除无意义感官堆砌与虚浮内心戏"
        )
    gf_secrecy = str(strategy.get("goldfinger_secrecy") or "").strip().lower()
    if gf_secrecy == "strict":
        blocks.append(
            "# 【金手指保密纪律（严格保密 · 防开天眼）】\n"
            "- 主角金手指/系统/底牌对所有旁人绝对保密\n"
            "- 严禁任何配角、反派或路人无依据猜中、看穿或「开天眼」洞悉主角秘密"
        )
    elif gf_secrecy == "confidant":
        blocks.append(
            "# 【金手指保密纪律（仅亲信可知）】\n"
            "- 仅允许已建立核心信任的极少数亲信知晓部分底牌，其余外人严禁察觉"
        )
    elif gf_secrecy == "gradual":
        blocks.append(
            "# 【金手指保密纪律（逐步曝光）】\n"
            "- 允许按剧情推进通过可信线索逐步显露部分能力，严禁无铺垫全盘托出"
        )
    if strategy.get("only_scene_characters"):
        blocks.append(
            "# 【出场角色聚焦约束】\n"
            "- 本章仅围绕当前场景实际出场人物展开，严禁强行塞入未出场角色或无故切走视角"
        )
    custom = str(strategy.get("custom_prompt") or "").strip()
    if custom:
        blocks.append("# 【作者补充要求（与上述纪律同级）】\n" + custom)
    return blocks


def inject_strategy_into_messages(
    messages: List[Dict[str, Any]], strategy: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """把策略块写入 system 消息（没有 system 就新建），返回新列表，不原地修改。

    用于所有 AI 对话入口：前端按 novel_id 自动携带策略，后端在进入内核前统一注入，
    作者在编辑器里配置的锁定内容/边界/去AI味对全局助手、编辑器助手同样生效。
    """
    blocks = strategy_prompt_blocks(strategy)
    if not blocks:
        return messages
    text = "\n\n【作者创作策略（本作品，必须遵守）】\n" + "\n".join(blocks)
    copied = [dict(m) for m in (messages or []) if isinstance(m, dict)]
    for message in copied:
        if message.get("role") == "system":
            message["content"] = str(message.get("content") or "") + "\n\n" + text
            return copied
    return [{"role": "system", "content": text}] + copied


def check_locked_content(
    base_text: str, generated_text: str, strategy: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """锁定内容事后校验：最终文本必须逐字保留每条锁定 span。

    返回 None = 通过或没有锁定项；返回 check_locked_spans 的结果 = 失败详情。
    """
    locked = strategy.get("locked_spans") or []
    if not locked:
        return None
    try:
        from app.core.enhancement_validator import check_locked_spans
    except Exception as exc:  # 校验器不可用时不阻断生成，但必须留日志
        logger.warning("[Strategy] 锁定内容校验器不可用，跳过校验: %s", exc)
        return None
    result = check_locked_spans(base_text, f"{base_text}{generated_text}", locked)
    return None if result.get("ok") else result
