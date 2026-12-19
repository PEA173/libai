# -*- coding: utf-8 -*-
"""Aris 学习信号提取与接线（批4）。

对话侧三类确定性信号自动喂 learning_candidates：
- explicit：明确记住（记住/记下/以后都…）→ 立即生效；
- correction：纠正句式（不对/改成/不要再/以后别…）→ supersede 同 topic；
- repeated_choice：选项卡重复选择（同题同选跨会话累积，
  3 次独立会话进待确认，不自动生效）。

纪律：
- 只提取作者原话摘录（截断），不复制整段对话、不进章节正文；
- 敏感类别拒绝自动学习（learning_candidates.is_sensitive 把关，
  explicit/correction 也先过敏感检查——作者明确记住敏感信息走
  情节记忆显式通道，不进候选/六边形自动学习）；
- 信号标注模型来源（source_model 进证据链与六边形版本记录），
  某模型造成的偏差不直接学成人格；
- 六边形只喂强信号（explicit/correction 的风格类指令）小步演变，
  受 persona_hexagon 单次/单日上限与锁定约束；
- 全部旁路：任何失败只记日志，绝不打断对话。
"""
from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_EXPLICIT_RE = re.compile(
    r"(记住|记下|记牢|记着|别忘了|别忘掉|以后都|请记|帮我记|remember)",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"(不对|不是这样|错了|改成|改为|换成|不要再|别再|以后别|以后不要|"
    r"不要这样|别这样|纠正一下|更正)",
)
# 风格维度关键词 → 六边形维度与方向（小步 ±0.6，受单次上限裁剪）
_STYLE_RULES: tuple[tuple[re.Pattern, str, float], ...] = (
    (re.compile(r"(直接一点|直说|别绕|少废话|简洁|短一点|精简|太啰嗦|啰嗦|废话太多|太长了)"), "direct", 0.6),
    (re.compile(r"(委婉|客气一点|别太直接|温和一点)"), "direct", -0.6),
    (re.compile(r"(主动一点|多提建议|自己推进|别等我)"), "proactive", 0.6),
    (re.compile(r"(别自作主张|先问我|等我确认|不要主动)"), "proactive", -0.6),
    (re.compile(r"(细致一点|详细一点|展开说|多给细节)"), "detail", 0.6),
    (re.compile(r"(粗略一点|不用太细|大方向就行)"), "detail", -0.6),
    (re.compile(r"(温暖一点|亲切一点|多鼓励)"), "warmth", 0.6),
    (re.compile(r"(严厉一点|别夸我|不用鼓励)"), "warmth", -0.6),
    (re.compile(r"(幽默一点|轻松一点|多开玩笑)"), "humor", 0.6),
    (re.compile(r"(严肃一点|别开玩笑|正经一点)"), "humor", -0.6),
    (re.compile(r"(多探索|大胆一点|多给新想法|发散一点)"), "explore", 0.6),
    (re.compile(r"(保守一点|稳妥一点|别太发散)"), "explore", -0.6),
)
# topic 归一：风格类按维度归 topic，其余按摘录指纹（同句重复才累积，
# 不同表述不误合并——宁可 observing 过期，不乱学）。
_DIM_TOPIC = {
    "direct": "表达直接度", "proactive": "主动程度", "detail": "细致程度",
    "warmth": "温暖程度", "humor": "幽默程度", "explore": "探索程度",
}
_SCENE_BY_SCOPE_PREFIX = (
    ("novel:", "novel"), ("fusion:", "incubation"),
    ("project:", "incubation"),
)


def _scene_for_scope(scope_key: str, page_path: str = "") -> str:
    # 与对话注入同一真源：persona_hexagon.resolve_scene
    from app.core.persona_hexagon import resolve_scene

    return resolve_scene(scope_key, page_path)


def _excerpt(text: str, limit: int = 200) -> str:
    flat = " ".join(str(text or "").split())
    return flat[:limit]


def _topic_for(text: str, deltas: dict[str, float]) -> str:
    if deltas:
        return _DIM_TOPIC.get(next(iter(deltas)), "表达偏好")
    digest = hashlib.sha256(
        re.sub(r"\s+", "", text).lower().encode("utf-8")).hexdigest()[:10]
    return f"作者偏好·{digest}"


def style_deltas(text: str) -> dict[str, float]:
    """风格指令 → 六边形维度小步 delta（无命中返回空）。"""
    out: dict[str, float] = {}
    for pattern, dim, delta in _STYLE_RULES:
        if pattern.search(text or ""):
            out[dim] = out.get(dim, 0.0) + delta
    return out


_PROFILE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?:我的笔名是|笔名叫|笔名[:：])\s*([^，。；、\s]{1,20})"), "pen_name"),
    (re.compile(r"(?:叫我|称呼我)\s*([^，。；、\s]{1,12})"), "display_name"),
    (re.compile(r"(?:目标读者是|写给)\s*([^，。；]{2,30})"), "target_readers"),
    (re.compile(r"(?:目标平台是|主要发|发在|投稿到|改发|换到|转到|改到)\s*(番茄小说|番茄|起点中文网|起点|七猫|晋江|17K|纵横|飞卢)"), "target_platforms"),
    (re.compile(r"(?:长期目标是|我的目标是)\s*([^，。；]{2,60})"), "long_term_goals"),
    (re.compile(r"(?:我用|常用工具是|在用)\s*(Trae|VS ?Code|Cursor|Obsidian|Word|WPS|Scrivener)", re.IGNORECASE), "tools"),
)


_HYPOTHETICAL_RE = re.compile(r"(如果|假如|假设|要是|万一|会不会|会怎样|怎么样)")
_PLATFORMS = "番茄小说|番茄|起点中文网|起点|七猫|晋江|17K|纵横|飞卢"
_TOOLS = "Trae|VS ?Code|Cursor|Obsidian|Word|WPS|Scrivener"
_REMOVE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(rf"(?:不发|不再发|不在|不用|放弃|换掉)\s*({_PLATFORMS})"),
     "target_platforms"),
    (re.compile(rf"(?:不用|不再用|弃用|换掉|卸载)\s*({_TOOLS})",
                re.IGNORECASE), "tools"),
)


def profile_removals(text: str) -> dict[str, Any]:
    """作者明确说不用/不发了 → 档案移除项（防列表只进不出）。"""
    out: dict[str, Any] = {}
    for pattern, field in _REMOVE_PATTERNS:
        m = pattern.search(text or "")
        if m:
            out[field] = m.group(1).strip()
    return out


def profile_facts(text: str) -> dict[str, Any]:
    """对话明确陈述 → 作者档案字段（确定性提取，没证据不填）。
    假设句不填；被否定移除的项不回填；敏感不自动填（调用方把关）。"""
    if _HYPOTHETICAL_RE.search(text or ""):
        return {}
    removals = profile_removals(text)
    out: dict[str, Any] = {}
    for pattern, field in _PROFILE_PATTERNS:
        # 取最后一次命中：「不发番茄，改发起点」以新平台为准
        hits = list(pattern.finditer(text or ""))
        if hits:
            value = hits[-1].group(1).strip()
            if removals.get(field) and value == removals[field]:
                continue
            out[field] = value
    return out


def extract_turn_signals(user_message: str) -> list[dict[str, Any]]:
    """从一轮作者原话提取信号（纯函数）。返回 [{signal_type, statement,
    topic_key, deltas}]；无信号返回空。纠正优先于记住（同句两者都含时
    按纠正处理，避免旧条目不 supersede）。"""
    text = _excerpt(user_message, 500)
    if not text:
        return []
    deltas = style_deltas(text)
    if _CORRECTION_RE.search(text):
        signal = "correction"
    elif _EXPLICIT_RE.search(text):
        signal = "explicit"
    elif deltas:
        # 纯风格指令本身就是明确指令（「以后直接一点」「太啰嗦了」），
        # 不要求作者额外说「记住/不对」才学——否则正常反馈永远进不了
        # 六边形，数值纹丝不动（2026-12-19 用户实测反馈）。
        signal = "explicit"
    else:
        return []
    return [{
        "signal_type": signal,
        "statement": text,
        "topic_key": _topic_for(text, deltas),
        "deltas": deltas,
    }]


def feed_turn_signals(
    user_message: str,
    *,
    session_id: str = "",
    scope_key: str = "global",
    source_model: str = "",
    page_path: str = "",
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """提取并喂入候选表 + 六边形（强信号）。返回每条信号的处理结果
    [{signal_type, action, hexagon_applied}]；敏感拒绝时 action=
    rejected_sensitive 且不喂六边形。旁路失败不抛。"""
    results: list[dict[str, Any]] = []
    # 作者档案自适应：明确陈述自动填入（手动锁定字段不覆盖，敏感不填）
    try:
        from app.core import learning_candidates as _lc0

        facts = profile_facts(user_message)
        removals = profile_removals(user_message)
        if (facts or removals) and not _lc0.is_sensitive(
                "preference", user_message):
            from app.core import author_profile as _ap

            _ap.auto_fill(facts, source="chat", remove=removals,
                          db_path=db_path)
    except Exception as exc:  # noqa: BLE001 - 旁路
        logger.debug("[learning_signals] 作者档案自动填入跳过: %s", exc)
    try:
        from app.core import learning_candidates as lc
    except Exception as exc:  # noqa: BLE001
        logger.debug("[learning_signals] 候选模块不可用: %s", exc)
        return results
    for sig in extract_turn_signals(user_message):
        entry: dict[str, Any] = {"signal_type": sig["signal_type"],
                                 "action": "", "hexagon_applied": {}}
        # 敏感先拒：explicit/correction 在候选层是作者驱动不拒，
        # 但自动学习通道统一拒绝敏感原文进候选/六边形（显式记住
        # 仍走情节记忆通道，不在此丢弃作者指令本身）。
        if lc.is_sensitive("preference", sig["statement"]):
            try:
                rejected = lc.observe_signal(
                    topic_key=sig["topic_key"], statement=sig["statement"],
                    signal_type="inference", scope_key=scope_key,
                    category="sensitive", session_id=session_id,
                    evidence="（敏感类别，拒绝自动学习，原文不存）",
                    source=f"chat:{sig['signal_type']}:{source_model}",
                    db_path=db_path,
                )
                entry["action"] = rejected.get("action", "rejected_sensitive")
            except Exception as exc:  # noqa: BLE001
                logger.debug("[learning_signals] 敏感拒绝落账失败: %s", exc)
                entry["action"] = "rejected_sensitive"
            results.append(entry)
            continue
        try:
            fed = lc.observe_signal(
                topic_key=sig["topic_key"], statement=sig["statement"],
                signal_type=sig["signal_type"], scope_key=scope_key,
                session_id=session_id, evidence=sig["statement"],
                source=f"chat:{sig['signal_type']}:{source_model}",
                db_path=db_path,
            )
            entry["action"] = fed.get("action", "")
        except Exception as exc:  # noqa: BLE001 - 学习是旁路
            logger.warning("[learning_signals] 信号喂入失败（旁路）: %s", exc)
            entry["action"] = "error"
            results.append(entry)
            continue
        if sig["deltas"]:
            try:
                from app.core import persona_hexagon as hx

                applied = hx.apply_signal(
                    _scene_for_scope(scope_key, page_path), sig["deltas"],
                    evidence=sig["statement"][:200],
                    source=sig["signal_type"],
                    source_model=str(source_model or "")[:120],
                    db_path=db_path,
                )
                entry["hexagon_applied"] = applied.get("applied") or {}
            except Exception as exc:  # noqa: BLE001
                logger.debug("[learning_signals] 六边形信号跳过: %s", exc)
        results.append(entry)
    if results:
        logger.info("[learning_signals] 本轮信号 %s (model=%s)",
                    [(r["signal_type"], r["action"]) for r in results],
                    source_model or "-")
    return results


def feed_choice_signals(
    questions: Any,
    answers: Any,
    *,
    session_id: str = "",
    scope_key: str = "global",
    source_model: str = "",
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """选项卡选择 → repeated_choice 弱信号。

    questions: 提问卡题面 [{id/question, options:[{label}|str]}]；
    answers: 作者选择 [{question_id/id, selected/label/value}] 或字符串列表。
    同题（topic=题面指纹）同选跨 3 个独立会话 → 候选进待确认；
    单次只 observing。题面/选项缺失则不提取（不编造 topic）。
    """
    results: list[dict[str, Any]] = []
    if not isinstance(questions, list) or not isinstance(answers, list):
        return results
    try:
        from app.core import learning_candidates as lc
    except Exception:  # noqa: BLE001
        return results
    by_id: dict[str, dict] = {}
    for q in questions:
        if isinstance(q, dict):
            qid = str(q.get("id") or q.get("question_id") or "")
            if qid:
                by_id[qid] = q
    for idx, ans in enumerate(answers):
        if isinstance(ans, dict):
            qid = str(ans.get("question_id") or ans.get("id") or "")
            raw_sel = ans.get("selected")
            if isinstance(raw_sel, list):
                # 前端契约 {id, selected: string[], custom?}
                choice = "、".join(str(x).strip() for x in raw_sel
                                   if str(x).strip())
            elif raw_sel is not None and str(raw_sel).strip():
                choice = str(raw_sel).strip()
            else:
                choice = str(ans.get("label") or ans.get("value")
                             or ans.get("answer") or ans.get("custom")
                             or "").strip()
        else:
            qid, choice = "", str(ans or "").strip()
        question = by_id.get(qid) or (
            questions[idx] if idx < len(questions)
            and isinstance(questions[idx], dict) else None)
        if not question or not choice:
            continue
        qtext = _excerpt(str(question.get("question")
                             or question.get("title") or ""), 120)
        if not qtext:
            continue
        # 选项下标 → 标签（answers 给下标时还原作者实际选的文案）
        options = question.get("options") or []
        if choice.isdigit() and options:
            pos = int(choice)
            if 0 <= pos < len(options):
                opt = options[pos]
                choice = str(opt.get("label") if isinstance(opt, dict)
                             else opt).strip() or choice
        topic = "选项偏好·" + hashlib.sha256(
            re.sub(r"\s+", "", qtext).lower().encode("utf-8")
        ).hexdigest()[:10]
        statement = f"「{qtext}」选：{choice[:120]}"
        try:
            fed = lc.observe_signal(
                topic_key=topic, statement=statement,
                signal_type="repeated_choice", scope_key=scope_key,
                session_id=session_id, evidence=statement,
                source=f"choice_card:{source_model}",
                confidence=0.4, db_path=db_path,
            )
            results.append({"signal_type": "repeated_choice",
                            "action": fed.get("action", ""),
                            "topic_key": topic})
        except Exception as exc:  # noqa: BLE001
            logger.debug("[learning_signals] 选择信号跳过: %s", exc)
    return results
