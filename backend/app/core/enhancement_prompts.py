# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：PromptComposer（V2：统一六分区 + 段落节奏策略档）。

把 ResolvedStrategy + 上下文 + 目标文本组装为 system/user messages。
所有增强动作（增强选中文本 / 重写这一段 / 优化整章）共用本 Composer，
不再每个按钮各写一套 Prompt（消融旧 /ai/polish /ai/optimize 等硬编码端点）。

V2 §7 六分区（system 内）：
  SYSTEM RULES（角色/任务）→ STRATEGY（目标+强度+自定义指令）→ CONSTRAINTS（边界+锁定）
  → PARAGRAPH POLICY（段落节奏档）→ OUTPUT REQUIREMENTS（格式+泄漏禁令）；
user 消息 = CONTEXT（按需块：作品/上章结尾/人物/关系/状态/世界观/地点/势力/物品/规则/
时间线/冲突/大纲/文风样本）+ USER INTENT（目标文本即为委托意图的载体）。

V2 §8 P0：段落智能由 strategy.paragraph_policy 驱动（smart/conservative/compact/relaxed），
随画像软约束一起注入，禁止机械按字数切段。
"""
from typing import Any, Dict, List, Optional

from app.core.enhancement_strategy import ResolvedStrategy
from app.core.paragraph_engine import MIN_LONG_THRESHOLD
from app.core.prompt_registry import get_prompt

# 编辑器「AI 增强策略 → 去 AI 味」14 大核心禁令（单一真源，编辑器与孵化选题共用）
DE_AI_WRITING_DISCIPLINE = (
    "【去AI味严正纪律（重点防范）】：\n"
    "- 严禁章末刻意升华：正文结尾必须利落自然，严禁总结人生哲理、发表虚浮宿命感慨或强行上价值；\n"
    "- 严禁诡异机械排比：严禁为了工整形式强行造出对称的三连、四连排比句；\n"
    "- 严禁生僻冷词与翻译腔：使用通俗顺畅的纯正中文网文小说表达，禁止生搬硬造罕见辞藻；\n"
    "- 严禁多此一举的比喻：严禁滥用'宛如'、'仿佛'、'像...一样'等俗套比喻，直接白描动作与事实；\n"
    "- 严格限制破折号（——）：严禁滥用破折号插入语与尾部拖长音；\n"
    "- 严禁无意义细节与反复描写：严禁在无关道具、衣饰或微观环境上流水账车轱辘反复描写，剔除莫名其妙的过度描写；\n"
    "- 严禁公式化声音/气味堆砌：严禁模板化硬塞'空气中弥漫着清香'、'微弱的虫鸣'等套路感官；\n"
    "- 严禁AI常用转折变体：严禁使用'不是...而是...'、'与其说是...倒不如说是...'、'并非...仅仅是...'等议论文对立句式；\n"
    "- 严禁虚浮内心戏：删去'无数念头闪过'、'一股莫名的情绪涌上心头'等无实质动作的空洞心理拉扯；\n"
    "- 严禁水文车轱辘话：每句话必须包含新动作或新信息，严禁同义反复；\n"
    "- 严禁万能开头与机械断句：严禁频繁以'下一刻，'、'与此同时，'、'不知过了多久，'、'就在这时，'切段；\n"
    "- 严禁过度严谨与说明文腔：严禁'显而易见'、'客观而言'、'从某种意义上'等论文式推导词；\n"
    "- 改写套路化台词：对话必须生活化、接地气，严禁模板化反派嘲讽与复读机质问；\n"
    "- 严禁逻辑细节漏洞：动作姿态、道具位置必须严格连贯，上下文细节严禁前后矛盾；严禁AI滥俗宗门与人物起名。"
)


def _para_rhythm_block(profile: Optional[Dict[str, Any]], policy: str = "smart") -> str:
    """段落结构指令 + 段落节奏策略档（V2 §8 P0）+ 本书段落画像软约束（无画像时给出通用规则）。"""
    from app.core.enhancement_strategy import PARAGRAPH_POLICY_DIRECTIVES
    lines = [
        f"- {PARAGRAPH_POLICY_DIRECTIVES.get(policy, PARAGRAPH_POLICY_DIRECTIVES['smart'])}",
        "- 段落结构（Paragraph Intelligence）：一个动作、一段对话、一段心理活动、一段环境描写各自独立成段；",
        "- 情绪转折处、信息揭示处自然换段，形成阅读停顿；",
        "- 按网文移动端阅读节奏控制段长，不要写成一大坨连续文本；",
        "- 禁止机械地按固定字数切段，也禁止切出大量「单句碎段」；",
        "- 段落长度软约束：接近本书历史风格的段落分布。",
    ]
    if profile and profile.get("available"):
        lines.append(
            f"- 本书段落风格画像（历史样本 {profile.get('sample_paras', 0)} 段）："
            f"中位段长 {profile.get('p50', '-')} 字，P90 {profile.get('p90', '-')} 字，"
            f"超长阈值 {profile.get('long_threshold', MIN_LONG_THRESHOLD)} 字；"
            f"单句段占比 {profile.get('single_sent_ratio', 0):.0%}，对话独立段占比 {profile.get('dialogue_ratio', 0):.0%}。"
            f"输出段落长度应贴合该分布，避免出现超过超长阈值的连续长段。"
        )
    return "\n".join(lines)


def compose_enhancement_messages(
    resolved: ResolvedStrategy,
    context: Dict[str, Any],
    target_text: str,
    mode: str = "selection",
    novel_title: str = "",
) -> List[Dict[str, str]]:
    """
    组装 [system, user] messages。

    context: build_enhancement_context 的输出（novel_title/chars_text/……/locked_text/para_profile）
    mode: selection | paragraph | chapter
    """
    # ---------- system（六分区：RULES / STRATEGY / CONSTRAINTS / PARAGRAPH POLICY / OUTPUT） ----------
    sys_parts: List[str] = []

    # 1) SYSTEM RULES：角色 + 任务边界
    sys_parts.append(get_prompt(
        "enhancement_editor_persona",
        "你是一位资深网文编辑，负责对作者正文做定向增强。你只修改作者明确委托的文本，"
        "绝不越权改写其它内容。你的每一次修改都必须可以被作者逐段审阅。",
    ))

    # 2) USER INTENT：本次委托（模式语义 + 目标指令 + 自定义指令）
    mode_desc = {
        "selection": "增强指定的选中文本。",
        "paragraph": "重写当前这一段落，保持段落主题与剧情事实不变。",
        "chapter": "优化整章：在保证剧情事实、人物行为、时间线完全不变的前提下做全章语言与节奏增强。",
    }.get(mode, "增强指定的选中文本。")
    sys_parts.append(f"用户委托：{mode_desc}")

    # 3) STRATEGY：目标指令（含 custom_prompt）
    if resolved.goals:
        goals_text = "；".join(resolved.goal_directives) if hasattr(resolved, "goal_directives") and resolved.goal_directives else ""
        if not goals_text:
            from app.core.enhancement_strategy import GOAL_DIRECTIVES
            goals_text = "；".join(GOAL_DIRECTIVES[g] for g in resolved.goals if g in GOAL_DIRECTIVES)
        if resolved.custom_directive:
            goals_text = (goals_text + "；" if goals_text else "") + f"自定义指令：{resolved.custom_directive}"
        sys_parts.append(f"增强目标：{goals_text}")

    # 4) STRATEGY：强度指令
    sys_parts.append(f"增强幅度：{resolved.intensity_directive}")

    # 5) CONSTRAINTS：边界禁令
    if resolved.boundary_rules:
        sys_parts.append("创作边界（必须全部遵守）：\n- " + "\n- ".join(resolved.boundary_rules))
    if resolved.locked_spans:
        locked_texts = [str(s.get("text") or "").strip() for s in resolved.locked_spans if str(s.get("text") or "").strip()]
        if locked_texts:
            sys_parts.append(
                "作者锁定内容（P0 最高优先级）：以下内容逐字抄录在输出中，"
                "不得以任何形式修改、删除、重排——包括标点与换行：\n"
                + "\n".join(f"[锁定{i + 1}] {t}" for i, t in enumerate(locked_texts))
            )

    # 6) PARAGRAPH POLICY：段落节奏策略档（V2 §8 P0）
    sys_parts.append(_para_rhythm_block(context.get("para_profile"), resolved.paragraph_policy))

    # 7) OUTPUT REQUIREMENTS：格式 + 泄漏禁令（V2 §10 前置防线）
    sys_parts.append(
        "输出要求：只输出增强后的正文本身，禁止任何解释、前后缀、Markdown 标记；"
        "必须完整覆盖目标文本的全部内容（不得省略任何剧情信息）。\n"
        "禁止以「当然可以」「好的」「以下是优化后的内容」「以下是为您改写」等寒暄/元话语开头；"
        "禁止在正文中出现任何系统提示、角色设定、指令说明性质的文字——正文只能是小说内容本身。"
    )

    # 8) 去 AI 味专项规约（全面覆盖 14 大核心禁令，单一真源常量 DE_AI_WRITING_DISCIPLINE）
    if "de_ai" in resolved.goals:
        sys_parts.append(DE_AI_WRITING_DISCIPLINE)

    system_prompt = "\n".join(sys_parts)

    # ---------- user（CONTEXT 块 + USER INTENT 载体 = 目标文本） ----------
    user_parts: List[str] = []

    novel_title = novel_title or context.get("novel_title") or ""
    if novel_title:
        user_parts.append(f"作品：{novel_title}")

    if context.get("prev_tail"):
        user_parts.append(f"【上一章结尾（衔接点）】\n{context['prev_tail']}")

    if context.get("chars_text"):
        user_parts.append(f"【人物状态】\n{context['chars_text']}")
    if context.get("rels_text"):
        user_parts.append(f"【人物关系】\n{context['rels_text']}")
    if context.get("state_text"):
        user_parts.append(f"【人物当前状态】\n{context['state_text']}")
    if context.get("world_text"):
        user_parts.append(f"【世界观】\n{context['world_text']}")
    if context.get("locations_text"):
        user_parts.append(f"【地点】\n{context['locations_text']}")
    if context.get("factions_text"):
        user_parts.append(f"【势力】\n{context['factions_text']}")
    if context.get("items_text"):
        user_parts.append(f"【物品】\n{context['items_text']}")
    if context.get("rules_text"):
        user_parts.append(f"【规则/设定】\n{context['rules_text']}")
    if context.get("timeline_text"):
        user_parts.append(f"【时间线】\n{context['timeline_text']}")
    if context.get("conflict_text"):
        user_parts.append(f"【冲突】\n{context['conflict_text']}")
    if context.get("outline_text"):
        user_parts.append(f"【本章大纲/创作目标】\n{context['outline_text']}")
    if context.get("style_sample"):
        user_parts.append(f"【本书文风样本（保持与此一致的叙事声线）】\n{context['style_sample']}")

    user_parts.append(f"【目标文本】\n{target_text}")

    user_prompt = "\n\n".join(user_parts)

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]