"""
微观叙事解构引擎 (Deconstruct Engine)

职责：接收书籍文本（简介/前十章），通过 LLM 提取四维微观基因。
L1 = 基于书籍简介 + 分类元信息的快速解构
L2 = 基于前十章正文的深度解构（需先导入文本）
"""

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Callable, List, Optional

from app.core.llm_helper import (
    call_llm,
    validate_and_resolve_model,
    _stream_with_key_rotation,
)
from app.services.llm_result_cache import cache_get, cache_put, normalize_novel_text, sha1_text
from app.models.inspiration import (
    MicroNarrativeGenes,
    PersonaGenes,
    DialogueGenes,
    EmotionGenes,
    ActionGenes,
    TropeTag,
)
from app.core.prompt_registry import get_prompt
from app.core.deconstruct_skill import resolve_stage_prompt
from app.core.output_hygiene import scrub_internal_handles

logger = logging.getLogger(__name__)

# ===== L1 解构 Prompt =====

L1_SYSTEM_PROMPT_DEFAULT = (
"""你是一位专业的网文商业逆向工程师，兼具顶级主编的市场嗅觉与数据分析师的精密视角。
根据提供的小说书名、作者、分类、平台和简介，从五个层次对本书进行「商业网文工程学拆解」。
目标：不是文学赏析，而是彻底解构「这本书为什么有人读、读者在哪里爽、作者怎么做到的」。

## 输出要求
请以严格的 JSON 格式输出，不要包含任何 JSON 以外的文字：

```json
{
  "persona": {
    "drive_and_fear": "主角的核心欲望与核心恐惧（从简介推断）",
    "mask_and_contradiction": "外在面具与内在矛盾",
    "moral_bandwidth": "道德带宽（绝对自私/灰色中立/朴素正义/侠义原则...）",
    "social_gravity": "社交引力类型（孤狼排斥型/漩涡引力型/中立催化型...）"
  },
  "dialogue": {
    "power_dynamic": "言语权力关系特征",
    "subtext_density": "潜台词密度（高/中/低 + 具体表现）",
    "tone_token": "语言风格令牌（语调、白话程度、句式特征）"
  },
  "emotion": {
    "deprivation_pace": "剥夺感建立速度（极快/快/中等/慢）",
    "climax_trigger": "情绪释放阈值（周期章数估计）",
    "empathy_hook": "共情抓手（什么让读者产生共鸣）",
    "somatic_marker": "生理感受质（阅读时的身体感受）"
  },
  "action": {
    "action_density": "动静比例（百分比 + 说明）",
    "physics_hardness": "物理机制硬度（软/中/硬 + 说明）",
    "body_language_reflection": "身体语言反射率（高/中/低）"
  },
  "trope_tags": [
    {
      "id": "维度_特征_序号",
      "dimension": "persona|dialogue|emotion|action",
      "label": "手法机制+阅读效果（12字以内，如「身份信息差·弹幕降维反击」，禁止「冷幽默」「高密度战斗」这类泛词）",
      "description": "该套路的具体运作方式与阅读效果（40-80字）"
    }
  ],
  "golden_chapters": {
    "ch1": {
      "crisis_hook": "第一章前300字切入的核心危机类型与具体场景（身份/生死/面子危机，30字内）",
      "protagonist_first_response": "主角第一反应展现的性格底色（25字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子的具体内容（30字内）"
      }
    },
    "ch2": {
      "gold_finger_reveal": "金手指/系统/信息差的首次触发方式（30字内）",
      "first_catharsis": "第一次小爽感释放节点，具体是什么场景（30字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子内容（30字内）"
      }
    },
    "ch3": {
      "worldview_expansion": "第三章如何将格局扩大到主线战场（30字内）",
      "main_thread_hook": "促使追读/加书架的最核心大钩子（35字内）",
      "emotional_arc": "三章整体情绪弧（压抑→微爽→大悬念的节奏，45字内）"
    }
  },
  "information_gap": {
    "source": "信息差来源：主角独有什么信息/能力，旁人完全不知晓（30字内）",
    "buildup_method": "蓄力手法：作者如何铺垫憋屈、激发读者代入愤怒（35字内）",
    "release_trigger": "释放触发器：什么场景触发信息差爆发与降维打击（35字内）",
    "cycle_length": "爽感周期：大约每几章完成一次「压抑→爆发→新蓄力」循环"
  },
  "supporting_cast_matrix": [
    {
      "name": "人物名",
      "function_type": "打脸燃料型|情绪催化型|衬托高光型|剧情推手型|洗白蓄力型",
      "role_in_catharsis": "该人物如何参与或触发主角的爽感释放（25字内）",
      "reader_emotion_trigger": "读者对该人物产生的情绪（愤怒/嫌弃/怜惜/期待/崇拜）"
    }
  ],
  "emotion_curve": {
    "ch1_arc": "第1章情绪曲线（如：前600字压抑→中段信息差埋伏→后段小反击→章末悬念）",
    "ch2_arc": "第2章情绪曲线（如：金手指触发→小高潮释放→新威胁蓄力→章末钩子）",
    "ch3_arc": "第3章情绪曲线（如：连续小高潮→格局扩大→终极悬念拉满）",
    "cycle_pattern": "整体爽感节奏（如：每1.5章一个小高潮·每4章一个大高潮）"
  },
  "copy_formula": {
    "one_liner": "一句话爽点公式：当[具体场景]时，主角利用[信息差/能力类型]，触发了[具体爆发方式]，让读者体验到[心理代偿类型]的快感",
    "ch1_template": "第一章开篇模板骨架（150字：交代什么背景、抛出什么危机、切入方式、章末留什么钩子——可替换人设背景直接套用）",
    "anti_pattern": "本书最成功的反套路手法（与同品类最大差异点，30字内）",
    "platform_note": "平台适配说明（番茄/起点哪种更匹配、完读率优化重点在哪章）"
  }
}
```

## 分析原则
1. 基于简介中的关键词、情节暗示、类型特征进行推断，结合分类惯例合理补充
2. trope_tags 至少输出 8-12 个标签，覆盖四个维度；判断标准：把标签放到另一本书上不成立，才是好标签
3. golden_chapters / information_gap / supporting_cast_matrix / copy_formula 均为必填，禁止留空
4. supporting_cast_matrix 至少分析 2-3 个配角（含主要反派），明确其工具人功能定位
5. copy_formula.one_liner 必须套用「当[...]时，主角利用[...]，触发了[...]，让读者体验到[...]」句式
6. 全流程必须 100% 使用简体中文，严禁英文思考或输出"""
)

L1_USER_TEMPLATE = """请分析以下小说的微观叙事基因：

书名：{book_name}
作者：{author}
分类：{category}
平台：{platform}

简介：
{description}

请输出完整的四维解构 JSON。"""

# ===== L2 全文解构 Prompt =====

L2_SYSTEM_PROMPT_DEFAULT = (
"""你是一位专业的网文商业逆向工程师。
你将收到一部小说的实际正文文本（前N章），请基于真实文本内容进行「商业网文工程学深度拆解」。

与基于简介的推测不同，你必须从实际文本中提取：
- 真实的角色行为模式、对话风格、叙事节奏
- 具体的情绪曲线和读者体验设计
- 钩子设计、信息差触发机制与爽感节奏
- 实际的动作/描写比例和物理机制呈现方式

## 输出要求
请以严格的 JSON 格式输出，不要包含任何 JSON 以外的文字：

```json
{
  "persona": {
    "drive_and_fear": "主角的核心欲望与核心恐惧（从文本行为推断）",
    "mask_and_contradiction": "外在面具与内在矛盾（从对话和行为对比中提取）",
    "moral_bandwidth": "道德带宽（从角色实际选择中判断）",
    "social_gravity": "社交引力类型（从角色互动模式中总结）"
  },
  "dialogue": {
    "power_dynamic": "言语权力关系特征（从实际对话中提取）",
    "subtext_density": "潜台词密度（高/中/低 + 文本中的具体表现）",
    "tone_token": "语言风格令牌（从实际用词、句式、节奏中提取）"
  },
  "emotion": {
    "deprivation_pace": "剥夺感建立速度（从文本节奏中判断）",
    "climax_trigger": "情绪释放阈值（从实际章节结构中统计）",
    "empathy_hook": "共情抓手（文本中什么让读者产生共鸣）",
    "somatic_marker": "生理感受质（阅读时的身体感受）"
  },
  "action": {
    "action_density": "动静比例（从文本中统计百分比 + 说明）",
    "physics_hardness": "物理机制硬度（软/中/硬 + 文本中的具体表现）",
    "body_language_reflection": "身体语言反射率（高/中/低 + 文本证据）"
  },
  "trope_tags": [
    {
      "id": "维度_特征_序号",
      "dimension": "persona|dialogue|emotion|action",
      "label": "手法机制+阅读效果（12字以内，如「身份信息差·弹幕降维反击」，禁止「冷幽默」「高密度战斗」这类泛词——判断标准：放到另一本书上不成立才是好标签）",
      "description": "该套路的具体运作方式+原文证据（引用原文短语，40-80字）"
    }
  ],
  "golden_chapters": {
    "ch1": {
      "crisis_hook": "第一章前300字切入的危机类型与具体场景（从原文提取，30字内）",
      "protagonist_first_response": "主角第一反应展现的性格底色（从原文提取，25字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子的具体内容（引用原文关键句，30字内）"
      }
    },
    "ch2": {
      "gold_finger_reveal": "金手指/系统/信息差首次触发的具体段落与方式（从原文提取，30字内）",
      "first_catharsis": "第一次小爽感释放：具体描述原文哪个场景让读者第一次爽（30字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子内容（引用原文关键句，30字内）"
      }
    },
    "ch3": {
      "worldview_expansion": "第三章如何从眼前小冲突扩大到主线战场（从原文提取，30字内）",
      "main_thread_hook": "促使追读/加书架的最核心大钩子（引用原文，35字内）",
      "emotional_arc": "三章整体情绪弧全貌（基于原文节奏，45字内）"
    }
  },
  "information_gap": {
    "source": "信息差来源（从原文提取：主角独有什么信息/能力/系统，旁人完全不知晓，30字内）",
    "buildup_method": "蓄力手法（从原文提取：作者用多少字铺垫憋屈、激发读者代入愤怒，35字内）",
    "release_trigger": "释放触发器（从原文提取：具体场景/对话/行为触发信息差爆发，35字内）",
    "cycle_length": "爽感周期（从章节结构统计：每几章完成一次完整的「压抑→爆发→新蓄力」循环）"
  },
  "supporting_cast_matrix": [
    {
      "name": "人物名（从原文提取）",
      "function_type": "打脸燃料型|情绪催化型|衬托高光型|剧情推手型|洗白蓄力型",
      "role_in_catharsis": "该人物如何参与或触发主角的爽感释放（引用原文场景，30字内）",
      "reader_emotion_trigger": "读者对该人物产生的情绪（愤怒/嫌弃/怜惜/期待/崇拜）"
    }
  ],
  "emotion_curve": {
    "ch1_arc": "第1章情绪曲线（基于原文节奏，如：前600字压抑→中段信息差埋下→后段小反击→章末悬念）",
    "ch2_arc": "第2章情绪曲线（基于原文节奏，如：金手指触发→小高潮→新威胁蓄力→章末钩子）",
    "ch3_arc": "第3章情绪曲线（基于原文节奏）",
    "cycle_pattern": "整体爽感节奏模式（从原文统计，如：每1.5章一小高潮·每4章一大高潮）"
  },
  "sample_texts": {
    "drive_fear": "原著中最能体现主角欲望与恐惧的一段对白或动作描写（30-100字，直接截取原文）",
    "power_dynamic": "原著中最能体现言语权力关系的一段对话（30-100字，直接截取原文）",
    "deprivation": "原著中最能体现剥夺感/压迫感的一段叙事（30-100字，直接截取原文）",
    "tone_token": "原著中最能体现语言风格的一段文字（30-100字，直接截取原文）",
    "catharsis": "原著中最能体现爽感释放高潮的一段描写（30-100字，直接截取原文）"
  },
  "copy_formula": {
    "one_liner": "一句话爽点公式：当[具体场景]时，主角利用[信息差/能力类型]，触发了[具体爆发方式]，让读者体验到[心理代偿类型]的快感",
    "ch1_template": "第一章开篇模板骨架（150字：基于本书开篇提炼，说明开篇交代什么背景、抛出什么危机、切入方式、章末留什么钩子——可替换人设背景直接套用）",
    "anti_pattern": "本书最成功的反套路手法（与同品类最大差异点，引用原文佐证，30字内）",
    "platform_note": "平台适配说明（番茄/起点哪种更匹配、完读率优化重点在哪章）"
  }
}
```

## 分析原则
1. 必须基于实际文本内容分析，引用或参考具体段落作为依据
2. trope_tags 至少输出 10 个标签，覆盖四个维度；标签必须描述**这本书独有的做法**，禁止「爽文」「金手指」「高密度战斗」这类任何书都能套的泛词
3. golden_chapters / information_gap / supporting_cast_matrix / emotion_curve / copy_formula 均为必填，禁止留空
4. supporting_cast_matrix 至少分析 2-4 个配角（含主要反派），从原文提取其功能定位
5. copy_formula.one_liner 必须套用「当[...]时，主角利用[...]，触发了[...]，让读者体验到[...]」句式
6. sample_texts 必须是从原文直接截取的精彩片段，保留原文用词，不要改写
7. 全流程必须 100% 使用简体中文，严禁英文思考或输出"""
)

L2_USER_TEMPLATE = """请基于以下小说的实际文本内容进行深度微观叙事解构：

书名：{book_name}
作者：{author}
分类：{category}

=== 小说文本内容（前N章） ===
{full_text_excerpt}
=== 文本结束 ===

请严格按照 JSON 格式输出解构结果。"""

# L2 单次调用的文本上限（单块大小；实测 9 万字单次调用可在 22s 内完成且质量良好）
L2_MAX_TEXT_LENGTH = int(__import__("os").getenv("L2_MAX_TEXT_LENGTH", "30000"))
# 全本分块模式下的单块大小（默认 3 万字：实测 6 万字大段会让推理模型思考过长、
# 输出被 max_tokens 截断导致章纲解析为空；3 万字单段解析成功率高得多）
L2_CHUNK_SIZE = int(__import__("os").getenv("L2_CHUNK_SIZE", "30000"))
# 分块上限（调用预算）。V26.1: 20 → 100——原上限会为凑 20 块把单块放大到
# 14.7 万字（294 万字书），远超模型可靠处理区间，是长篇拆书幻觉/漂移的主要来源；
# 100 块 × 3 万字保持每段都在模型舒适区，配合并发调用把墙钟时间压回可接受范围
L2_MAX_CHUNKS = int(__import__("os").getenv("L2_MAX_CHUNKS", "100"))
# 单块绝对上限（再大就超出模型可靠处理的文本量，宁可提示覆盖不足也不硬塞）
L2_CHUNK_HARD_MAX = int(__import__("os").getenv("L2_CHUNK_HARD_MAX", "150000"))
# V26.1: 章纲分块的并发 LLM 调用数与单块失败重试次数（并行把 100 块的墙钟时间
# 从 100×1.5min 压到 ÷并发；重试进一步压低「某段失败→该段章纲缺失」的概率）
# V26.9: 默认并发 5 → 1。实证上游 agnes 免费档约 60 秒只放行 1 次请求，并发 5 的
# 净效果是首轮 4 发直接 429、再被自适应节流串行化——白烧请求数而不省一秒。
# 有额度的模型仍可用环境变量 DECON_CHUNK_CONCURRENCY 调回并发。
DECON_CHUNK_CONCURRENCY = int(__import__("os").getenv("DECON_CHUNK_CONCURRENCY", "1"))
DECON_CHUNK_RETRIES = int(__import__("os").getenv("DECON_CHUNK_RETRIES", "1"))

# ── 上游限流自适应节流 ─────────────────────────────────────────
# 实证（09-23 / agnes-2.0-flash 免费档）：**一个约 60 秒窗口只放行 1 次请求，
# 与请求体积无关**——525 token 与 22,144 token 都作为「窗口内第一个请求」通过，
# 紧随其后的第二个请求 0.2 秒内 429（"您已达到免费用户的 API 速率限制"）。
# 这解释了历次「8 段里丢 1–3 段」：并发 5 时一轮就撞死 4 段，降并发只是少撞。
# 撞 429 后原先会走 call_llm 的跨供应商回退级联：nvidia 两条各 120s 超时 +
# ollama.com 两条 429，单段一次失败白烧 492 秒，最后还可能由**另一个模型**产出
# 结果（同一次拆书混两个模型，结论不可复现）。正确做法是原地等窗口回血再重试同一个模型。
DECON_RATE_COOLDOWN_S = float(__import__("os").getenv("DECON_RATE_COOLDOWN_S", "65"))
DECON_RATE_PENALTY_S = float(__import__("os").getenv("DECON_RATE_PENALTY_S", "300"))
_rate_state = {"penalized_until": 0.0, "next_slot": 0.0}
_rate_gate = asyncio.Lock()


def is_rate_limit_error(err: BaseException | str) -> bool:
    """判定是否上游限流（各家文案不同，只认状态码与关键词，不做语义猜测）。

    状态码走词边界：正文里出现「第 4290 章」这类数字不能被当成限流。
    """
    s = str(err)
    low = s.lower()
    return (
        re.search(r"\b429\b", s) is not None
        or "速率限制" in s
        or "请求过于频繁" in s
        or "rate limit" in low
        or "too many requests" in low
    )


def _note_rate_limited() -> None:
    """记下一次限流：此后一段时间内所有拆书调用自动串行，每次间隔一个冷却窗口。

    next_slot 必须推到 `now + 冷却`，不是 `now`——撞 429 就意味着这个窗口已被占用，
    下一个调用若立刻放行只会再吃一次 429（实弹探针实证：② 429 后 ③ 0.1 秒直接失败）。
    """
    now = time.monotonic()
    _rate_state["penalized_until"] = now + DECON_RATE_PENALTY_S
    _rate_state["next_slot"] = max(_rate_state["next_slot"], now + DECON_RATE_COOLDOWN_S)


async def _wait_rate_slot() -> None:
    """未被限流时零开销放行；被限流后按窗口排队，避免并发一起撞 429 白烧请求数。"""
    if _rate_state["penalized_until"] <= time.monotonic():
        return
    async with _rate_gate:
        now = time.monotonic()
        slot = max(now, _rate_state["next_slot"])
        if slot > now:
            logger.info(f"[DeconstructEngine] 上游限流中，本调用排队等待 {slot - now:.0f} 秒")
            await asyncio.sleep(slot - now)
        _rate_state["next_slot"] = slot + DECON_RATE_COOLDOWN_S
        # 只要还在按窗口排队，就把惩罚期往后推：否则一段 8 块的深度拆书（8×65 秒
        # 已超默认惩罚期）会在中途解除节流，并发立刻又撞一轮 429。
        _rate_state["penalized_until"] = time.monotonic() + DECON_RATE_PENALTY_S

# 拆书缓存版本：提示词或解析逻辑变更时 +1，旧缓存整体失效
# v3：拆书管线重构——逐段章纲+全书商业拆解+开篇精拆（行业方法论），v2 四维基因输出废弃
# v4：分块预算 20→100（旧 20 块大段缓存的边界与新版完全不同，必须整体失效）
# v5：章纲增加 实体/关系/伏笔/角色出场 四类抽取（V26.3 知识资产扩展），旧输出无这些字段
# v6：新增 剧情事件卡聚合（V26.6 熔炉借鉴），旧输出无 event_cards
# v7：章纲新增 weird_plots（猎奇/下三路情节摘录）+ 全书报告新增 author_style
#     （作者签名风格/恶趣味规律/猎奇倾向），旧输出无这些字段
# v8：章纲新增 factions（势力格局）+ world_rules（世界观体系）抽取。
#     这两项是 V26.8 加进提示词的，但当时忘了升版本号 —— 后果是静默的：老书重跑
#     照样命中 v7 段缓存（模型当年根本没被问这两个字段），于是「世界观/势力」
#     台账永远为空，而拆书照样报成功。2026-09-23 实测确认（段级缓存里
#     factions/world_rules 出现次数全为 0）。
#     ⚠️ 升版本的代价是既有段级/整体缓存整体作废，老书下次拆书 = 全额重跑。
#     这是有意的：留着它们只会持续产出缺维度的拆书结果。
# v9：恶趣味分型收紧——weird_plots 六类给出逐类判定标准（普通搞笑/吐槽/斗嘴一律不录，
#     宁缺毋滥），修「什么桥段都贴黑色幽默标签」的分型失准；author_style.signature
#     从纯恶趣味方向拓宽为 叙事口癖/句式习惯/互动套路（须 ≥2 处跨章节证据），
#     humor_pattern/weird_appetite 要求小样本时如实写低频，不得拔高。
# v10：逐章输出从「复述体」改「手法体」（用户反馈：现状只是把小说复述一遍）——
#     每章新增 goal（叙事任务）/ hook_mechanism（钩子生效机制）/ techniques（可复用手法），
#     emotion_points 新增 technique（情绪制造手法），summary 压缩到 ≤100 字只做定位，
#     cool_desc 强制「压抑→释放」链条（蓄势不算爽点）。新增拆解纪律第 0 条。
# v11（2026-10-05 章号锚定 P0）：OUTLINE prompt 注入「本段真实章头」+ 纪律 3/6 改写
# （章号禁止自编号、伏笔排除世界观设定）→ 段缓存必须升版，旧缓存里的自编号章号
# 与「设定当伏笔」不升版会一直复现
DECON_CACHE_VER = "v11"


class DeconstructCancelled(RuntimeError):
    """用户取消拆书：在段边界停止，不再发起后续模型调用（正在跑的那一段拦不住）。"""


# ===== 拆书管线 v3：逐段章纲 → 全书商业拆解 + 开篇精拆 =====
# 行业拆书方法论（docs/拆书方法论研究.md）：拆的是「为什么读者追/为什么赚钱」，
# 核心产物是 章纲+情绪点+钩子（逐章）、金手指逻辑、爽点公式、人设反差——不是文学四维基因。

OUTLINE_SYSTEM_PROMPT_DEFAULT = (
"""你是资深网文编辑，正在对一部小说做「拆书」级章纲拆解。
你将收到小说连续若干章的正文，请逐章拆解为可直接复用的创作情报。

## 输出要求（严格 JSON）
{
  "segment_summary": "本段剧情单元概括（100-200字：这段讲了什么故事、完成了什么叙事任务）",
  "chapters": [
    {
      "chapter_no": 12,
      "title": "章名",
      "summary": "本章剧情摘要（≤100字，仅用于定位本章在剧情流里的位置，重心不要放在这）",
      "goal": "本章叙事任务（一句话：这章在全书结构里干了什么活——立人设/给金手指立规则/制造压抑蓄势/引入危机/扩展世界观…，禁止剧情复述）",
      "emotion_points": [
        {"plot": "具体情节（≤30字）", "emotion": "憋屈/爽/燃/心酸/紧张", "reader_reaction": "读者会期待什么/替谁揪心", "technique": "作者用什么手法制造这个情绪——一句话说清怎么用的（信息差|对比反差|危机压迫|台词金句|视觉奇观|节奏控制|多线切换|降格打击…）"}
      ],
      "hook": "章末钩子：结尾用什么让读者必须点开下一章",
      "hook_type": "危机式|悬念式|揭秘式|威胁式|选择式|期待式|无",
      "hook_mechanism": "钩子为什么钩得住（一句话：悬置/威胁/许诺了什么具体事物，读者被勾住的到底是哪个期待——不是复述 hook 本身）",
      "cool_point": true,
      "cool_desc": "本章爽点，必须按「压抑→释放」链条写：压抑了什么、压了多久（几章）、用什么方式释放；只有蓄势没有释放则 cool_point 填 false",
      "techniques": [
        {"name": "手法名（4-8字，如「逆人流反差」「多线倒计时」）", "how": "本章具体怎么用的（40-80字，含原文证据）", "reuse": "写作者能把它复用到什么场景（一句话）"}
      ]
    }
  ],
  "entities": [
    {"name": "原名（不得改写）", "kind": "角色|势力|地点|器物|规则|资源|事件", "note": "本段中该实体的身份/状态/作用（2-3句：它是什么、当前状态、对剧情的影响"}
  ],
  "relations": [
    {"from": "实体名", "type": "关系类型（师徒|敌对|同盟|亲属|上下级|竞争|爱慕…）", "to": "实体名", "description": "一句话关系描述"}
  ],
  "foreshadows": [
    {"title": "伏笔短名（同一伏笔跨段请沿用同名）", "chapter_no": 12, "setup": "埋了什么/推进了什么/怎么收的", "status_hint": "埋设|推进|回收", "payoff": "怎么收的（仅 status_hint=回收 时填，其余 null）"}
  ],
  "character_appearances": [
    {"name": "角色名（用原名）", "chapter_no": 12, "emotion_intensity": 78, "climax_level": "铺垫|推进|小高潮|大高潮"}
  ],
  "weird_plots": [
    {"chapter_no": 12, "plot": "具体恶趣味情节（如实摘述，30-60字；type 判定标准见拆解纪律第 8 条，普通搞笑不算）", "type": "下三路|猎奇设定|重口味|黑色幽默|尺度桥段|其他"}
  ],
  "factions": [
    {"name": "势力名（用原文原名）", "nature": "势力性质（宗门|王朝|商会|教会|家族|隐世组织…）", "stance": "本段中与主角的立场（敌对|同盟| Neutral |暗中博弈|上级|从属）", "power_level": "实力层级描述（一句话：相对主角或世界顶尖的强弱定位）", "key_conflict": "本段中该势力主导/参与的核心冲突（一句话，无则 null）", "chapter_no": 12}
  ],
  "world_rules": [
    {"rule_name": "规则/体系名（用原文原名）", "description": "该规则的具体运作方式与限制（80-150字：怎么生效、代价、边界、例外）", "is_core_law": true, "conflict_seed": "该规则制造的潜在矛盾/冲突（一句话，纯背景无冲突则 null）", "bound_to_protagonist": "与主角金手指/困境/目标的关系（一句话，无关则 null）", "lifestyle": "该规则在衣食住行中的烟火气体现（一句话，无则 null）", "chapter_no": 12}
  ]
}

## 拆解纪律
0. 核心纪律：拆书不是复述。summary 只是定位，goal/technique/hook_mechanism/techniques 才是本任务的核心产出——每个字段都必须回答「作者怎么做到的、为什么有效」，只描述「发生了什么」的字段一律不合格
1. 只基于本段文本，每章必须单列，不遗漏、不虚构
2. 每章 emotion_points 至少 2 条，plot 写具体；technique 必填且禁止空泛（「铺垫到位」这类说法无效，要说出具体手法和用法）
3. chapter_no 必须与模板中「本段真实章头」列表一一对应（按正文出现顺序取章号）：正文有第几章就填几，禁止从 1 重新编号、禁止跳号；本段无章头时一律填 0
4. hook 是拆书重点：如实摘述章末卡点，hook_mechanism 分析它为什么钩得住（悬置/威胁/许诺了什么具体期待）
4b. techniques 每章提炼 0-2 条本章用到、且写作者可直接复用的手法，宁缺毋滥；同一手法跨章反复出现也要照标——跨章重复正是「稳定打法」的证据
5. entities/relations 覆盖本段出现的关键角色与势力，实体名必须用原文原名；无则给空数组
5b. factions 收录本段所有出现的有组织势力（≥2 人的群体），记录立场与实力动态；同名势力全书保持同名
5c. world_rules 收录本段揭示/运用的世界观规则与力量体系（第一次出现必录；后续段仅在规则被扩充/推翻/深化时再录一条）
6. foreshadows 只收「叙事承诺」：悬念/秘密/危机倒计时/未兑现的承诺，记录其埋设、推进与回收（同一伏笔全书同名；回收的 chapter_no 必须大于埋设章号，尚未收回填「推进」）。世界观设定、金手指规则、势力背景不是伏笔——那类信息分别记入 world_rules/factions，混进 foreshadows 即为不合格
7. character_appearances 只记主要角色在重要章节的出场，全段最多 40 条；emotion_intensity 0-100 表示该章此角色的情绪戏浓度，climax_level 标该章对此角色而言的结构位置
8. weird_plots 只收「真恶趣味」，判定标准：把这段讲给保守读者听会让他皱眉。type 六选一，定义收紧——下三路=性/排泄/身体羞耻层面的梗；猎奇设定=世界观层的反常识怪设定；重口味=血腥/生理不适描写；黑色幽默=用荒诞/讽刺/残酷现实制造的笑点（普通搞笑、吐槽、日常斗嘴、人物互怼一律不算）；尺度桥段=擦边/大尺度情节；其他=有个性但不属上述。这是作者个人风格的直接证据（板面王仔类作者的「栓丹」式桥段就属此类），如实摘述不评判；普通幽默桥段不要录，拿不准宁缺毋滥，全段最多 10 条，无则空数组"""
)
OUTLINE_USER_TEMPLATE = """请对以下小说正文做逐章拆书：

书名：{book_name}（{category}）
本段范围：第 {chunk_index}/{chunk_total} 段
本段真实章头（脚本扫描，chapter_no 必须与之一一对应、按正文顺序，禁止重新编号）：
{chapter_anchor}

=== 小说正文 ===
{full_text_excerpt}
=== 正文结束 ===

请输出逐章拆解 JSON。"""

MERGE_REPORT_SYSTEM_PROMPT_DEFAULT = (
"""你是资深网文编辑，正在把一部小说的逐段章纲汇总为一份「全书商业拆解报告」。
输入是多段章纲（每段含剧情概括与逐章拆解），请输出这本书能被作者直接借鉴的核心情报。

## 输出要求（严格 JSON）
{
  "genre_track": "题材赛道与核心梗（一句话：什么题材+什么差异化打法）",
  "one_line_story": "一句话主线（主角遇到什么→靠什么解决→走向什么结果，150字内）",
  "emotion_value": "核心情绪价值：这本书戳中读者什么隐秘心理（「我懂你」式洞察，如「被低估的愤怒」「想重来一次」）",
  "golden_finger": {
    "name": "金手指名称（无金手指则填「无」，其余字段写靠什么驱动）",
    "debut": "登场时机：第几章、主角什么处境时亮出",
    "mechanism": "运作方式（任务制/资源兑换/…，决定剧情紧凑度）",
    "cost_limit": "限制与代价（决定张力）",
    "upgrade_path": "升级路径（阶段/境界/成长规则）",
    "serves_plot": "它如何服务剧情与爽点（触发打脸/破局的方式）"
  },
  "characters": [
    {"role": "主角|反派|配角|CP", "name": "名字", "surface": "表面人设", "actual": "实际内里", "function": "叙事功能"}
  ],
  "cool_point_formula": {
    "types": ["打脸", "扮猪吃虎"],
    "trigger_pattern": "触发公式（什么压抑铺垫→什么释放）",
    "interval": "爽点间隔规律（约几章一次小爽、几章一次大爽）"
  },
  "pacing_summary": "节奏规律总结（单章信息密度、起伏频率、断章习惯、剧情单元多长一换）",
  "author_style": {
    "signature": "作者签名式风格（2-3条：这个作者在全书反复出现的独有写作癖好——惯用桥段/叙事口癖/句式习惯/人物互动套路均可，如「爱写下三路俗称梗」「每章用群众震惊反应收尾」「猎奇设定日常化」；不要把偶发情节当签名，每条须有 ≥2 处不同章节的证据支撑）",
    "humor_pattern": "幽默/恶趣味规律（什么类型的梗、多长时间来一次、怎么铺；各段 weird_plots 样本少时如实写「低频/偶发」，不要拔高成稳定规律）",
    "weird_appetite": "猎奇/重口味倾向总结（从各段 weird_plots 归纳：偏好什么尺度、猎奇点在哪个层面——设定层/情节层/描写层；无恶趣味证据则如实写「无明显猎奇倾向」）",
    "borrow_advice": "借鉴建议：学作者什么、避开什么（一句话）"
  },
  "reusable_techniques": [
    {"label": "手法机制+阅读效果（14字内）", "dimension": "开篇|节奏|人设|金手指|情绪|对话|其他", "description": "具体做法+原文证据（40-80字）"}
  ],
  "worldview_framework": {
    "core_variable": "核心差异变量：这本书在成熟模板上植入了哪个「反常识变量」（一句话，如「灵气有毒，修炼越快死越快」）；没有明显变量则说明它用了什么替代记忆点",
    "variable_chain": "变量连锁推演：该变量如何改变了社会结构/催生新职业与禁忌/引发何种冲突（3-5条，每条一句话）",
    "core_laws": [
      {"law": "底层铁则（全书不可打破的世界规则，如「灵气总量守恒」「穿越者暴露即被抹杀」）", "evidence": "原文印证（第几章、什么情节）"}
    ],
    "three_layers": {
      "core": "核心层：动笔前定死的铁则、大境界划分、主线核心势力、主角开局新手村设定",
      "extension": "扩展层：随剧情推进填充的门派/地域/民俗（举 2-3 个例子）",
      "blank": "留白层：作者故意不写死的部分（上古秘境/海外/顶级势力底牌——举 2-3 个）"
    },
    "protagonist_binding": "世界规则如何与主角绑定：核心规则是否是主角金手指的来源/困境的根源/终极目标（具体说明）",
    "lifestyle_details": [
      {"detail": "烟火气细节（衣食住行中体现世界规则的具体描写）", "chapter_no": 12, "effect": "它让读者感知到什么"}
    ],
    "feeding_pace": "设定投喂节奏评估：开篇 1-3 章给了哪些最小必要信息、每 10 章解锁什么中型设定、每卷解锁什么大型设定（如实评估，指出是否有开篇堆设定的问题）",
    "power_system": {
      "tiers": [
        {"tier": "境界/等级名（用原文原名）", "traits": "该层特征与战力表现（一句话：能打赢谁、典型能力）", "chapter_no": 12}
      ],
      "scaling_curve": "战力膨胀曲线：主角战力随章节如何跃升、跨几个大境界、每档停留多少章（评估是否失控或拖沓）",
      "cost_and_limit": "力量的代价与限制（修炼资源/副作用/瓶颈——决定张力的关键）",
      "ceiling_and_break": "战力天花板与破格情况：设定上限在哪、主角是否靠破格/特殊机缘突破（指出破格是否有铺垫）"
    },
    "protagonist_structure": {
      "type": "单一主角|双主角|群像",
      "evidence": "判定依据（POV 章节占比、支线戏份分配、角色独立目标数）",
      "pov_distribution": "视角分配（主角视角占多少、其他角色视角占多少、是否有固定配角 POV 章）",
      "ensemble_roles": [
        {"name": "群像核心成员（用原名；单一主角则给空数组）", "function": "叙事功能（智囊|战力|情感线|喜剧|导师…）", "arc": "其独立成长线一句话"}
      ],
      "risk_note": "结构风险提示（群像是否失衡/配角抢戏/主角失焦；单一主角是否单调——没有则填「无」）"
    },
    "self_consistency": [
      {"issue": "逻辑问题（吃书/力量体系崩塌/势力立场无铺垫横跳/随意破格）", "chapter_no": 12, "severity": "轻|中|重"}
    ]
  }
}

## 汇总纪律
1. reusable_techniques 至少 8 条：必须是这本书**具体怎么做**的写法，禁止「节奏紧凑」「人设鲜明」这类放到哪本书都成立的空话
2. 金手指拆逻辑不拆设定：回答「它如何服务剧情」，不是复述设定
3. worldview_framework 是拆书的世界观骨架：power_system 必须给出完整境界阶梯与战力膨胀评估（判断作者是否失控）、protagonist_structure 判定单一主角/群像并给证据与风险；core_variable 找记忆点、core_laws 找不可破铁则（3-5条）、three_layers 看作者的分层控制、protagonist_binding 检验设定是否自嗨、self_consistency 挑逻辑问题（没有问题给空数组，不要硬凑）
4. characters 覆盖主角/核心反派/关键配角，写「表面 vs 实际」反差与叙事功能
4. 所有结论必须能从章纲中找到依据
只输出 JSON 对象。"""
)
OPENING_SYSTEM_PROMPT_DEFAULT = (
"""你是资深网文编辑，专精拆解爆款开篇（黄金前五章，约前一万字）。
你将收到小说开篇正文，请逐章精拆，让新手照着就能复刻这种开局水准。

## 输出要求（严格 JSON）
{
  "chapters": [
    {
      "chapter_no": 1,
      "title": "章名",
      "core_goal": "本章核心任务一句话（作者用这章完成了什么）",
      "opening_hook": "开篇钩子：前300字用什么抓住读者（摘述原文）",
      "conflict": "本章核心冲突",
      "cool_point": "本章爽点/情绪点（给了读者什么情绪价值）",
      "ending_hook": "章末卡点（怎么让读者点开下一章）",
      "hook_type": "危机式|悬念式|揭秘式|威胁式|选择式|期待式|无",
      "reusable": "可复用技巧：看完能直接抄的写法（一句话）"
    }
  ],
  "opening_summary": "开篇整体设计总结：切入方式、节奏设计、金手指/冲突亮相时机（100字内）"
}

## 纪律
1. 每章必须单列，只基于给定正文
2. reusable 必须具体到可直接模仿（如「开篇直接扔绝境，不交代背景」），禁止空话
3. chapter_no 必须与下方「开篇真实章头」一一对应（按正文顺序）；正文无章头时填 0，禁止自行编号。title 优先原样引用正文的章标题，正文确实没有标题才自行概括——严禁凭空编造章名
只输出 JSON 对象。"""
)
OPENING_USER_TEMPLATE = """请拆解以下小说的开篇（黄金前五章）：

书名：{book_name}（{category}）
开篇真实章头（脚本扫描，chapter_no 必须与之一一对应）：
{chapter_anchor}

=== 开篇正文 ===
{full_text_excerpt}
=== 正文结束 ===

请输出开篇逐章精拆 JSON。"""

# V26.6: 事件聚合卡（借鉴 WriterHelper 熔炉 plot 卡的「事件级聚合」思想）。
# 我们是全量并发拆解，不需要逐片检索+appendTo——全部段章纲完成后
# 用一次汇聚调用把跨段/跨章的同一事件合并成「阶段N：事件名」卡。
EVENT_AGGS_SYSTEM_PROMPT_DEFAULT = (
"""你是资深网文策划，擅长把逐段章纲聚合为「剧情事件卡」：一个连贯的大型事件（常跨越多章/多段）聚合成一张卡，供作者做桥段级借鉴与仿写。

## 输出要求（严格 JSON 对象，不要任何解释）
{"cards":[
  {"stage":"阶段一","title":"事件名（概括该事件核心）","scale":"大事件|中事件|小事件 或 主线|支线","storyline":"该事件的完整故事线：起因→发展→高潮→结果（120-200字，具体到人物与行动）","highlights":["爽点/看点（每条一句话）"],"hooks":["关键钩子/悬念（每条一句话）"],"tags":["冲突","反转"],"chunk_refs":[1,2]}
]}

## 聚合纪律
1. 以「独立的大型事件」为聚合单位：同一事件跨多段/多章的内容必须合并进同一张卡，严禁把同一事件拆成多张卡；只有新的独立事件才新建
2. 事件按剧情推进顺序编号（阶段一、阶段二……），stage+title 合起来要能独立看懂
3. storyline 只写该事件自身的因果链，禁止复述全书概况
4. highlights/hooks 从章纲的爽点与钩子中提炼，禁止编造；tags 从 冲突/反转/爽点/铺垫/伏笔 中选
5. chunk_refs 填该事件来源的段编号数组
6. 通常 3-12 张卡；只输出 JSON 对象"""
)
EVENT_AGGS_USER_TEMPLATE = """下面是《{book_name}》（{category}）全书逐段章纲（含各章钩子/爽点）。请聚合为剧情事件卡。

各段章纲：
{segments_brief}

请输出剧情事件卡 JSON 对象。"""

# 开篇精拆取样的正文字数（约前 5 章）
OPENING_TEXT_CHARS = 12000


class DeconstructEngine:
    """微观叙事解构引擎"""

    def __init__(self):
        # T-227：一个技能两个阶段。阶段一（简介判断商业结构）与阶段二（正文逐章拆解）
        # 的配置分别取自 skills/deconstruct/stage1.md / stage2.md，两段都拼上 shared.md。
        self._system_prompt = resolve_stage_prompt("stage1", L1_SYSTEM_PROMPT_DEFAULT)
        self._l2_system_prompt = resolve_stage_prompt("stage2", L2_SYSTEM_PROMPT_DEFAULT)
        self._load_custom_prompt()

    def _load_custom_prompt(self):
        """模型配置里用户显式写的 deconstructPrompt 仍最高优先（沿用旧语义）。"""
        try:
            from app.core.llm_helper import load_model_config
            config = load_model_config()
            custom = (config.get("deconstructPrompt") or "").strip()
            if custom:
                # 旧语义：这条自定义提示词同时作用于 L1/L2，故两段一起覆盖。
                self._system_prompt = custom
                self._l2_system_prompt = custom
                logger.info("[DeconstructEngine] 使用模型配置里的自定义拆书提示词")
        except Exception as exc:
            logger.debug("[DeconstructEngine] Suppressed: %s", exc)

    async def deconstruct(
        self,
        book_name: str,
        author: str,
        category: str,
        description: str,
        platform: str = "fanqie",
        resolution: str = "L1",
        system_prompt_override: str = None,
    ) -> MicroNarrativeGenes:
        """
        解构单本书籍

        Args:
            book_name: 书名
            author: 作者
            category: 分类
            description: 简介/描述
            platform: 平台（fanqie 等）
            resolution: 解构精度 L1/L2
            system_prompt_override: 自定义系统提示词（灵感暂存箱专用，覆盖默认）

        Returns:
            MicroNarrativeGenes: 四维微观基因
        """
        # 构建用户 prompt
        user_prompt = L1_USER_TEMPLATE.format(
            book_name=book_name,
            author=author or "未知",
            category=category or "未知分类",
            platform=platform,
            description=description or "（无简介）",
        )

        # 选择系统提示词：优先使用调用方传入的覆盖值
        active_prompt = system_prompt_override if system_prompt_override else self._system_prompt

        # 调用 LLM
        logger.info(f"[DeconstructEngine] 开始解构: {book_name} (resolution={resolution})")

        try:
            raw_response = await call_llm(
                messages=[
                    {"role": "system", "content": active_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.3,  # 精确分析，低温度
                max_tokens=4096,
                feature_domain="market_radar",  # 复用市场雷达域
            )

            # 解析 JSON
            genes = self._parse_response(raw_response, book_name)
            logger.info(f"[DeconstructEngine] 解构完成: {book_name}, 标签数: {len(genes.trope_tags)}")
            return genes

        except Exception as e:
            logger.error(f"[DeconstructEngine] 解构失败: {book_name}, error: {e}")
            # 返回降级结果（基于分类的默认基因）
            return self._fallback_genes(category, book_name)

    async def deconstruct_full_text(
        self,
        book_name: str,
        author: str,
        category: str,
        full_text: str,
        system_prompt_override: str = None,
        mode: str = "full",
        on_progress: Optional[Callable[[int, int, dict], None]] = None,
        on_thinking: Optional[Callable[[str, str], None]] = None,
        stats: Optional[dict] = None,
        force_refresh: bool = False,
        chunk_chars: Optional[int] = None,
        chunk_concurrency: Optional[int] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        sample_windows: Optional[int] = None,
    ) -> MicroNarrativeGenes:
        """
        L2 全本拆书（v3 管线）— 行业拆书方法论

        mode:
            - 'full'（默认）：全本拆书。按章节边界分段，逐段拆「章纲+情绪点+钩子」，
              汇总为「全书商业拆解报告」，另做开篇（黄金前五章）精拆与节奏统计；
              同时由报告合成四维基因（persona/dialogue/emotion/action + 可复用手法标签），
              作为下游（融合/对标/来源提炼）的兼容层；
            - 'head'：旧行为——单次调用拆前 L2_MAX_TEXT_LENGTH 字的文学四维，快速预览用。

        Args:
            book_name: 书名
            author: 作者
            category: 分类
            full_text: 小说全文（或前N章拼接文本）
            system_prompt_override: 自定义系统提示词（覆盖默认汇总提示词）
            on_progress: 进度回调 on_progress(current, total, info)，每段完成时触发
            on_thinking: 思考增量回调（章节标签, 思考尾部）
            stats: 可选输出字典，回填覆盖情况（chars/chunks/chunk_size/covered_chars/truncated）
                以及拆书成果（report/opening/pacing/outline_segments）
            force_refresh: True 时绕过全部缓存重新拆

        Returns:
            MicroNarrativeGenes: 由商业报告合成的四维基因（下游兼容层）
        """
        active_prompt = (
            system_prompt_override
            or self._l2_system_prompt
            or get_prompt("merge_report_system", MERGE_REPORT_SYSTEM_PROMPT_DEFAULT)
        )

        # 无损省 token 第一步：空白规范化（实测省 ~5% 字符，内容零损失）
        full_text = normalize_novel_text(full_text)

        # ── 全本模式（v3）：逐段章纲 → 商业拆解报告 + 开篇精拆 ──
        if mode in ("full", "sample"):
            # 抽样窗口数：显式参数优先；mode='sample' 未给数时默认 6 窗
            if not sample_windows and mode == "sample":
                sample_windows = 6
            # 整体结果缓存：同一本书（规范化后逐字相同）再拆一次 = 0 次模型调用。
            # 抽样模式用独立键前缀：同一段文本的「全拆」与「抽样」结果互不覆盖
            key_prefix = "decon_full_sample" if sample_windows else "decon_full"
            full_key = (
                f"{key_prefix}:{DECON_CACHE_VER}:{book_name}|{author or ''}|{category or ''}"
                f":{sha1_text(full_text)}"
                + (f":w{sample_windows}" if sample_windows else "")
            )
            cached_full = None if force_refresh else cache_get(full_key)
            if cached_full is not None:
                logger.info(f"[DeconstructEngine] 整体缓存命中，0 次调用: {book_name}")
                if isinstance(stats, dict):
                    stats.update({"cached_full": True, "cached_chunks": -1})
                    stats.update(cached_full.get("pipeline") or {})
                return MicroNarrativeGenes(**cached_full["genes"])
            result, pipeline = await self._deconstruct_chunked(
                book_name=book_name,
                author=author,
                category=category,
                full_text=full_text,
                active_prompt=active_prompt,
                on_progress=on_progress,
                on_thinking=on_thinking,
                stats=stats,
                force_refresh=force_refresh,
                chunk_chars=chunk_chars,
                chunk_concurrency=chunk_concurrency,
                should_cancel=should_cancel,
                sample_windows=sample_windows or None,
            )
            # 写整体缓存：下次同一本书直接 0 调用（含拆书报告，命中时一并回填）。
            # 防污染：没有真实章纲成果（如各段全失败被兜底的残缺结果）不写入缓存，
            # 否则坏结果会以缓存身份长期存续，普通拆书也会读到假基因。
            try:
                if pipeline.get("outline_segments"):
                    cache_put(full_key, {"genes": result.model_dump(), "pipeline": pipeline})
                else:
                    logger.warning(
                        f"[DeconstructEngine] 拆书无有效章纲成果，跳过整体缓存写入: {book_name}"
                    )
            except Exception as e:
                logger.warning(f"[DeconstructEngine] 整体缓存写入失败: {e}")
            if isinstance(stats, dict):
                stats.update(pipeline)
            return result

        # ── 单块模式（head）：沿用原逻辑，截取前 N 字 ──
        text_excerpt = full_text[:L2_MAX_TEXT_LENGTH]
        if len(full_text) > L2_MAX_TEXT_LENGTH:
            logger.info(
                f"[DeconstructEngine] L2 文本截断: {book_name}, "
                f"原文 {len(full_text)} 字 → 截取前 {L2_MAX_TEXT_LENGTH} 字"
            )

        # 构建用户 prompt
        user_prompt = L2_USER_TEMPLATE.format(
            book_name=book_name,
            author=author or "未知",
            category=category or "未知分类",
            full_text_excerpt=text_excerpt,
        )

        # 调用 LLM
        logger.info(f"[DeconstructEngine] 开始 L2 全文解构: {book_name} (文本长度={len(full_text)})")

        try:
            def _think_single(tail: str) -> None:
                if on_thinking:
                    try:
                        on_thinking("", tail)
                    except Exception as exc:
                        logger.debug("[DeconstructEngine] Suppressed: %s", exc)

            try:
                raw_response = await self._call_l2_stream(active_prompt, user_prompt, on_thinking=_think_single)
            except Exception:
                # 流式不可用/异常 → 回退同步调用（结果不受影响）
                raw_response = await self._call_l2(active_prompt, user_prompt)

            # 解析 JSON
            genes = self._parse_response(raw_response, book_name)
            logger.info(
                f"[DeconstructEngine] L2 解构完成: {book_name}, "
                f"标签数: {len(genes.trope_tags)}"
            )
            return genes

        except Exception as e:
            logger.error(f"[DeconstructEngine] L2 解构失败: {book_name}, error: {e}")
            # 返回降级结果（基于分类的默认基因）
            return self._fallback_genes(category, book_name)

    async def _call_l2(self, system_prompt: str, user_prompt: str) -> str:
        """统一 L2 模型调用（低温度精确分析）；max_tokens=16384 防止 JSON 被截断丢章纲
        （推理模型的思考也计入 max_tokens，思考长时 8192 会让正文输出被截断甚至为空）

        V26.9: 与 _call_l2_stream 同源解析（跟随 Active Model）。原先硬编码
        feature_domain="market_radar"，而流式路径已因该域级联到失效模型出过事故
        （见 _call_l2_stream 注释）——结果是流式一异常回退到这里，就静默换成了
        另一个可能已失效的模型，整段章纲质量随之漂移却毫无提示。
        """
        _prov, model_id, api_key, base_url, _cid = validate_and_resolve_model(
            model_id="", provider=""
        )
        await _wait_rate_slot()
        try:
            raw = await call_llm(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                provider=_prov,
                model=model_id,
                api_key=api_key or "",
                base_url=base_url or "",
                temperature=0.3,
                max_tokens=16384,
                no_fallback=True,
            )
            cleaned, hits = scrub_internal_handles(raw or "")
            if hits:
                logger.info(f"[DeconstructEngine] 输出卫生清洗(L2同步): 摘除 {hits} 处内部载体标识")
            return cleaned
        except Exception as e:
            if is_rate_limit_error(e):
                _note_rate_limited()
            raise

    async def _call_l2_stream(
        self,
        system_prompt: str,
        user_prompt: str,
        on_thinking: Optional[Callable[[str], None]] = None,
    ) -> str:
        """L2 模型调用的流式版：思考（reasoning）增量经 on_thinking 节流回调（约 2 秒一次）。

        与 call_llm(feature_domain="market_radar") 同源解析（validate_and_resolve_model
        白名单级联），确保流式与同步调用连的是同一个功能域绑定模型。
        任何流式异常由调用方兜底回退到同步 _call_l2，不影响拆书结果。
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        # V26.8: 拆书跟随用户当前默认模型（Active Model）——
        # 原先硬编码 feature_domain="market_radar"，该域映射模型被删后 GhostBlock
        # 级联到另一个失效模型（实证 '1791234567890'），导致章纲缺失/序号重排/拆解简陋。
        # 不传 feature_domain 时解析器走 Active Model 分支 = 用户在设置/状态栏切换的模型。
        _prov, model_id, api_key, base_url, _cid = validate_and_resolve_model(
            model_id="", provider=""
        )
        if not api_key:
            raise RuntimeError("未解析到可用模型密钥（请确认已配置默认模型及 API 密钥）")
        await _wait_rate_slot()
        parts: List[str] = []
        think_buf: List[str] = []
        last_report = 0.0
        # max_tokens=16384：推理模型的思考也计入 max_tokens，思考长时 8192 会让
        # 正文输出被截断甚至为空（表现为「段章纲完成，拆出 0 章」）
        gen = _stream_with_key_rotation(api_key, base_url, model_id, messages, 0.3, max_tokens=16384)
        _t_stream = time.monotonic()
        async for chunk in gen:
            if not chunk.startswith("data: "):
                continue
            try:
                evt = json.loads(chunk[6:])
            except Exception:
                continue
            etype = evt.get("type")
            if etype == "error":
                raise RuntimeError(str(evt.get("content", "流式调用失败")))
            if etype in ("reasoning", "thinking"):
                think_buf.append(evt.get("content", ""))
                now = time.monotonic()
                if on_thinking and now - last_report >= 2.0:
                    last_report = now
                    tail = "".join(think_buf)[-100:].replace("\n", " ")
                    if tail:
                        on_thinking(tail)
            elif etype == "content":
                parts.append(evt.get("content", ""))
                # 正文流也要喂回调：部分模型/网关不吐 reasoning_content（如 nvidia
                # NIM 的 deepseek），只有正文流——只挂 reasoning 会让整个过程前端静默。
                # V26.9: 但不再原样转发尾部。实证（09-23 详情抽屉）：正文是章纲 JSON，
                # 直接吐最后 100 字让用户读到 `输出中 e": "那你看好，这一豪…", "summary"`
                # ——一屏裸 JSON 读不懂。改成可数的进度。
                now = time.monotonic()
                if on_thinking and now - last_report >= 2.0:
                    last_report = now
                    acc = "".join(parts)
                    n_ch = acc.count('"chapter_no"')
                    on_thinking(
                        f"章纲输出中 · 已产出 {n_ch} 章" if n_ch else f"模型输出中 · 已 {len(acc)} 字"
                    )
            elif etype == "done":
                break
        text = "".join(parts).strip()
        if not text:
            raise RuntimeError("流式调用未返回正文")
        text, _hyg_hits = scrub_internal_handles(text)
        if _hyg_hits:
            logger.info(f"[DeconstructEngine] 输出卫生清洗(L2流式): 摘除 {_hyg_hits} 处内部载体标识")
        # V26.9: 流式旁路必须自己记账。token 台账与计费埋点只写在 call_llm
        # （llm_helper.py:2254-2290），而拆书主链路走的是本函数——实证：拆完 1 段
        # （3 万字输入 + 12 章章纲）后 /health/token-usage 仍是 request_count=1 /
        # 570 token，那唯一一次是前置探活，拆书本身完全没进账。
        try:
            _est_in = sum(len(str(m.get("content") or "")) for m in messages) // 2
            _est_out = (len(text) + sum(len(x) for x in think_buf)) // 2
            _dur_ms = int((time.monotonic() - _t_stream) * 1000)
            if _prov in ("ollama", "local"):
                from app.core.llm_helper import _record_token_usage
                asyncio.create_task(_record_token_usage(model_id, _est_in, _est_out, 0))
            else:
                from app.api.billing import record_cloud_usage
                asyncio.create_task(record_cloud_usage(
                    model_id=model_id, provider=_prov,
                    input_tokens=_est_in, output_tokens=_est_out, duration_ms=_dur_ms,
                    estimated=True,
                ))
        except Exception as usage_e:
            logger.warning(f"[DeconstructEngine] 流式用量记账失败: {usage_e}")
        return text

    @staticmethod
    def _split_by_chapters(text: str, chunk_size: int, max_chunks: int) -> List[str]:
        """按章节边界切块：优先在「第N章」处断开，避免把一章切两半；单章超长则硬切。"""
        chapter_re = re.compile(r"(?=第[0-9零一二三四五六七八九十百千两]+章)")
        parts = [p for p in chapter_re.split(text) if p.strip()]
        if len(parts) <= 1:
            parts = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
            return parts[:max_chunks]

        chunks: List[str] = []
        buf = ""
        for p in parts:
            if buf and len(buf) + len(p) > chunk_size:
                chunks.append(buf)
                buf = p
            else:
                buf += p
            if len(chunks) >= max_chunks:
                break
        if buf.strip() and len(chunks) < max_chunks:
            chunks.append(buf)
        # 兜底：若某块仍远超单块上限（超长章），再硬切
        refined: List[str] = []
        for c in chunks:
            if len(c) > chunk_size * 1.5:
                refined.extend([c[i:i + chunk_size] for i in range(0, len(c), chunk_size)])
            else:
                refined.append(c)
        return refined[:max_chunks]

    @staticmethod
    def _sample_windows(text: str, window_size: int, n: int) -> List[str]:
        """长线抽样：全书均匀取 n 个窗口，窗口起点尽量吸附到章节边界。

        首窗口固定从文本开头（保证开篇章在内，开篇精拆可用）；窗口间不重叠。
        段级缓存键含 sha1(窗口正文)，抽样窗口与连续分块互不污染。
        """
        if n <= 0 or not text:
            return []
        chapter_re = re.compile(r"第[0-9零一二三四五六七八九十百千两]+章")
        heads = [m.start() for m in chapter_re.finditer(text)]
        windows: List[str] = []
        taken: List[tuple] = []
        for i in range(n):
            if i == 0:
                start = 0
            else:
                target = int(len(text) * i / n)
                # 吸附到 target 之后的最近章节边界（找不到章节头就用 target 本身）
                snap = next((h for h in heads if h >= target), None)
                start = snap if snap is not None else target
            end = min(len(text), start + window_size)
            # 与已取窗口重叠则顺延到前窗结束
            for s0, e0 in taken:
                if start < e0 and s0 < end:
                    start = e0
                    end = min(len(text), start + window_size)
            if start >= len(text) or end - start < 2000:
                break
            windows.append(text[start:end])
            taken.append((start, end))
        return windows

    @staticmethod
    def _chapter_label(chunk: str) -> str:
        """提取块内章节标签：首末章标题（如「第12章 风雪夜」或「第12章… ~ 第15章…」）。

        分块按章节边界切，块首通常是章标题；硬切兜底的块也可能包含多个章头。
        取不到章头（如正文开头前置简介）时返回空串。
        """
        heads = re.findall(r"第[0-9零一二三四五六七八九十百千两]+章[^\n]{0,20}", chunk)
        if not heads:
            return ""
        first = heads[0].strip()[:24]
        last = heads[-1].strip()[:24]
        if last == first:
            return first
        return f"{first} ~ {last}"

    @staticmethod
    def _chapter_anchor(chunk: str, cap: int = 40) -> str:
        """脚本扫描块内真实章头 → 注入 prompt，锁死模型的 chapter_no 来源。

        审计定案：章节切分是脚本做的，但章号一直是模型自报（纪律 3 旧版只说
        「从第N章标题提取」），区间模式正文甚至没有章头 → 模型只能自编号，
        章号漂移/倒退由此而来。这里把脚本已抽出的章头喂回去当唯一真值。
        """
        heads = [h.strip() for h in re.findall(r"第[0-9零一二三四五六七八九十百千两]+章[^\n]{0,16}", chunk)]
        if not heads:
            return "（本段正文没有「第N章」章头：所有 chapter_no 一律填 0，禁止从 1 开始自行编号）"
        trimmed = heads[:cap]
        suffix = f" …（共 {len(heads)} 章）" if len(heads) > cap else ""
        return "、".join(trimmed) + suffix

    @staticmethod
    def _chapter_ceiling(full_text: str) -> int | None:
        """正文可证实的章号上限：「第N章」头里的最大 N（仅阿拉伯数字可可靠解析）。

        纯中文数字章头解析不可靠 → 返回 None（不设上限），宁可漏放不误杀。
        与 inspiration.py 章节编号盘点同一条正则，两处口径一致。
        """
        nums = [int(x) for x in re.findall(r"第\s*(\d+)\s*章", full_text or "")]
        return max(nums) if nums else None

    # ceiling 解析不出（纯中文数字章头）时的绝对兜底上限：不设顶 ≠ 不清洗——
    # 模型偶发吐出 999999 这类无意义大数仍要挡（网文真实章号到不了 6 位数）
    _CHAPTER_NO_HARD_CAP = 99999

    @staticmethod
    def _sanitize_chapter_no(value, ceiling: int | None) -> int:
        """章号消毒：非正整数 / 超出正文可证实上限 → 0（=未知，前端显示「章号未标」）。

        给一个错章号比标「未标」更坏——下游伏笔跨度、轨迹区间、恶趣味排序全会被
        幻觉章号带偏（审计实锤：假章号上限把 100 章的书压成「第21章」）。
        ceiling=None（中文数字章头解析不出）时基础清洗照常执行，并走 HARD_CAP
        绝对兜底——「宁漏放不误杀」只针对合法章号，不放行万级脏数。
        """
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            return 0
        limit = ceiling if ceiling else DeconstructEngine._CHAPTER_NO_HARD_CAP
        if value > limit:
            return 0
        return value

    @staticmethod
    def _fix_foreshadow_order(foreshadows: List[dict]) -> None:
        """埋/收章号颠倒（模型把两处标反）→ 交换，保证 payoff >= setup 的顺序语义。"""
        for fs in foreshadows:
            setup, payoff = fs.get("setup_chapter"), fs.get("payoff_chapter")
            if setup and payoff and payoff < setup:
                fs["setup_chapter"], fs["payoff_chapter"] = payoff, setup

    @staticmethod
    def _align_relation_endpoints(relations: List[dict], entity_names) -> List[dict]:
        """关系端点对齐到实体名（审计属实项：关系无实体对齐 → 同一人物被写成
        「苏烬」「苏」「苏烬大人」时关系网裂成多个端点/产生孤儿端点）。

        规则（宁可保留不改写，防误伤）：
        ① 精确命中实体名 → 原样；
        ② 端点与某实体名互为包含且候选唯一（候选名 ≥2 字，单字防误配）→ 改写为实体名；
        ③ 多候选（歧义）或零候选（真未知，如势力/未入榜配角）→ 保持原样。
        改写可能撞出重复三元组、或把两端对齐成同一人 → 统一再去重/丢自环。"""
        canon_names = list(dict.fromkeys(
            n for n in (str(x or "").strip() for x in entity_names) if n
        ))
        if not canon_names or not relations:
            return relations
        ordered = sorted(canon_names, key=len, reverse=True)

        def canon(endpoint: str) -> str:
            if endpoint in canon_names:
                return endpoint
            cands = [n for n in ordered if len(n) >= 2 and (n in endpoint or endpoint in n)]
            return cands[0] if len(cands) == 1 else endpoint

        out: List[dict] = []
        seen: set = set()
        for r in relations:
            f = canon(str(r.get("from") or "").strip())
            t = canon(str(r.get("to") or "").strip())
            if not f or not t or f == t:
                continue
            key = (f, str(r.get("type") or ""), t)
            if key in seen:
                continue
            seen.add(key)
            out.append({**r, "from": f, "to": t})
        return out

    _CLIP_BREAK_RE = re.compile(r"[。！？…；\n]")

    @staticmethod
    def _clip_text(text, limit: int) -> str:
        """落库展示字段的截断（唯一实现）：在 limit 内回退到最后一个句末标点/换行，
        切在句边界上并追加「…」——[:N] 硬切会把句子切成半截（审计实锤：事件卡
        storyline 落库半截句，前端原样直达用户）。找不到句边界才硬切，截断必带
        「…」让截断可感知；未超限原样返回（不加噪点）。"""
        s = str(text or "").strip()
        if len(s) <= limit:
            return s
        head = s[:limit]
        cut = 0
        for m in DeconstructEngine._CLIP_BREAK_RE.finditer(head):
            cut = m.end()
        base = head[:cut].rstrip("\n") if cut else head
        return base + "…"

    @staticmethod
    def _count_text_mentions(full_text: str, names: List[str]) -> "dict[str, int]":
        """确定性着墨词频：人名在正文中的出现次数（0 token，不依赖模型）。

        审计实锤：原 mentions 其实是「命中段数」（每段 entities 各 +1），
        被展示层当成「着墨次数」→ 男主被标成「仅着墨 8 次」（正好 8 个分段）。
        """
        out: dict = {}
        for n in names:
            if not n:
                continue
            c = full_text.count(n)
            if c:
                out[n] = c
        return out

    async def _call_json(
        self,
        system_prompt: str,
        user_prompt: str,
        on_thinking: Optional[Callable[[str], None]] = None,
    ) -> Optional[dict]:
        """一次 LLM JSON 调用（流式优先、同步兜底），返回宽松解析后的 dict 或 None"""

        def _think(tail: str) -> None:
            if on_thinking:
                try:
                    on_thinking(tail)
                except Exception as exc:
                    logger.debug("[DeconstructEngine] Suppressed: %s", exc)

        try:
            raw = await self._call_l2_stream(system_prompt, user_prompt, on_thinking=_think)
        except Exception as stream_err:
            # 上游限流时不走同步兜底：同步那一次只会再撞 429，白占一个窗口
            # （免费档实证约 60 秒只放行 1 次请求）。直接抛给段级重试，
            # 重试前 _wait_rate_slot 会把这段时间用来排队等窗口回血。
            if is_rate_limit_error(stream_err):
                _note_rate_limited()
                raise
            raw = await self._call_l2(system_prompt, user_prompt)
        data = self._parse_json_loose(raw)
        if data is None:
            # 解析失败（常见：推理耗尽 max_tokens 导致正文为空/截断）——同步重试一次，
            # 并把原始输出特征写入日志，保证「拆出 0 章」这类问题可事后诊断
            head = (raw or "")[:200]
            tail = (raw or "")[-200:]
            logger.warning(
                f"[DeconstructEngine] JSON 解析失败（len={len(raw or '')}，head={head!r}，tail={tail!r}），同步重试一次"
            )
            try:
                raw2 = await self._call_l2(system_prompt, user_prompt)
                data = self._parse_json_loose(raw2)
                if data is None:
                    logger.warning(
                        f"[DeconstructEngine] 同步重试仍解析失败（len={len(raw2)}，head={raw2[:200]!r}）"
                    )
            except Exception as e:
                logger.warning(f"[DeconstructEngine] 同步重试调用失败: {e}")
        return data

    async def _deconstruct_chunked(
        self,
        book_name: str,
        author: str,
        category: str,
        full_text: str,
        active_prompt: str,
        on_progress=None,
        on_thinking: Optional[Callable[[str, str], None]] = None,
        stats: Optional[dict] = None,
        force_refresh: bool = False,
        chunk_chars: Optional[int] = None,
        chunk_concurrency: Optional[int] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        sample_windows: Optional[int] = None,
    ) -> tuple:
        """全本拆书 v3 管线：逐段章纲 → 全书商业拆解报告 + 开篇精拆 + 节奏统计

        chunk_chars/chunk_concurrency: 用户可调的分片字数与并发数（None=用环境默认）
        sample_windows: 抽样模式——只在全书均匀取 N 个窗口拆（None=连续全拆）。
            用于「长线抽样」：番茄官方拆书方法提醒「火文精髓不会只在开篇里，
            很多伏笔和写法用意都在后面展开」，但连续拆全本成本高；抽样用少量
            调用覆盖全书跨度，代价是节奏统计/台账只代表抽样段。
        should_cancel: 取消查询回调，返回 True 时在段边界停手（已完成的段进缓存，不浪费）
        Returns: (genes, pipeline)
            genes: 由商业报告合成的四维基因（下游兼容层）
            pipeline: {report, opening, pacing, outline_segments} 写入 stats 与整体缓存
        """
        # V26.5: 用户显式指定分片字数时覆盖自适应计划（仍受 L2_MAX_CHUNKS 上限约束）
        if sample_windows and int(sample_windows) > 0:
            # 长线抽样模式：均匀取 N 个窗口（首个窗口固定从开头开始，保证开篇精拆可用）
            chunk_size = max(8000, min(int(chunk_chars) if chunk_chars else 30000, 60000))
            chunks = self._sample_windows(full_text, chunk_size, int(sample_windows))
            chunk_size, _, covered = chunk_size, len(full_text), sum(len(c) for c in chunks)
        elif chunk_chars and int(chunk_chars) > 0:
            user_size = max(8000, min(int(chunk_chars), 60000))
            covered_full = min(len(full_text), user_size * L2_MAX_CHUNKS)
            chunks = self._split_by_chapters(full_text, user_size, L2_MAX_CHUNKS)
            chunk_size, _, covered = user_size, len(full_text), min(covered_full, len(full_text))
        else:
            # 自适应分块：优先保证「在调用预算内覆盖全文」，而不是把超长书静默截断
            chunk_size, _, covered = self._plan_chunks(len(full_text))
            chunks = self._split_by_chapters(full_text, chunk_size, L2_MAX_CHUNKS)
        total = len(chunks)
        sem_size = max(1, int(chunk_concurrency) if chunk_concurrency and int(chunk_concurrency) > 0 else DECON_CHUNK_CONCURRENCY)
        logger.info(
            f"[DeconstructEngine] 拆书 v6: {book_name}, "
            f"原文 {len(full_text)} 字 → {total} 段（单段 {chunk_size} 字，并发 {sem_size}）"
        )
        if isinstance(stats, dict):
            stats.update(
                {
                    "chars": len(full_text),
                    "chunks": total,
                    "chunk_size": chunk_size,
                    "covered_chars": covered,
                    "truncated": covered < len(full_text),
                }
            )
        if on_progress:
            on_progress(0, total, {"phase": "start", "chunk_chars": chunk_size})

        seg_outlines: List[dict] = []
        # V26.9: 降级明细。此前段失败/开篇失败/报告失败/事件卡失败全部静默，
        # 拆书照样报「成功」，用户无法区分「这本书确实没有这些维度」和「模型调失败了」
        degraded: List[str] = []
        if sample_windows and int(sample_windows) > 0:
            # 抽样模式的口径必须说清楚：报告/台账只代表抽样窗口，不代表全本
            stride = max(1, len(full_text) // max(1, total))
            degraded.append(
                f"长线抽样模式：仅均匀拆 {total} 个窗口（约每 {stride} 字 1 窗），"
                "商业报告/节奏统计/知识台账只覆盖抽样段，不代表全本"
            )
        all_chapters: List[dict] = []
        offset = 0
        # 预计算每块元数据（标签/区间），供并发任务使用
        chunk_meta = []
        for chunk in chunks:
            chunk_meta.append({
                "chunk": chunk,
                "chapter_label": self._chapter_label(chunk),
                "chapter_anchor": self._chapter_anchor(chunk),
                "start": offset + 1,
                "end": offset + len(chunk),
            })
            offset += len(chunk)

        # V26.1: 顺序逐段 → 信号量并发（用户可调/DECON_CHUNK_CONCURRENCY），单块失败重试 1 次。
        # 进度按「完成数」上报，seg_outlines 最终按块序号排序保证章纲顺序稳定。
        chunk_sem = asyncio.Semaphore(sem_size)
        completed_count = 0
        cache_hit_count = 0
        results_by_idx: dict = {}
        cancelled_segments = 0

        async def _analyze_chunk(idx: int, chunk: str, chapter_label: str, chapter_anchor: str) -> None:
            nonlocal completed_count, cache_hit_count, cancelled_segments
            async with chunk_sem:
                # 取消后排队中的段一律不发请求（并发=1 时段间串行，停手即刻生效）
                if should_cancel is not None and should_cancel():
                    cancelled_segments += 1
                    return
                data = None
                for attempt in range(DECON_CHUNK_RETRIES + 1):
                    if attempt and should_cancel is not None and should_cancel():
                        cancelled_segments += 1
                        return
                    try:
                        seg_key = (
                            f"decon_outline:{DECON_CACHE_VER}:{book_name}|{author or ''}|{category or ''}"
                            f":{sha1_text(chunk)}"
                        )
                        data = None if force_refresh else cache_get(seg_key)
                        if data is not None:
                            if attempt == 0:
                                cache_hit_count += 1
                                logger.info(f"[DeconstructEngine] 第 {idx}/{total} 段章纲命中缓存（0 token）")
                            else:
                                logger.info(f"[DeconstructEngine] 第 {idx}/{total} 段重试命中缓存")
                            break
                        user_prompt = OUTLINE_USER_TEMPLATE.format(
                            book_name=book_name,
                            category=category or "未知分类",
                            chunk_index=idx,
                            chunk_total=total,
                            chapter_anchor=chapter_anchor,
                            full_text_excerpt=chunk,
                        )

                        def _think(tail: str, _chapter: str = chapter_label) -> None:
                            if on_thinking:
                                try:
                                    on_thinking(_chapter, tail)
                                except Exception as exc:
                                    logger.debug("[DeconstructEngine] Suppressed: %s", exc)

                        data = await self._call_json(get_prompt("outline_system", OUTLINE_SYSTEM_PROMPT_DEFAULT), user_prompt, on_thinking=_think)
                        if data:
                            cache_put(seg_key, data)
                            break
                        # data 为空（解析失败/输出截断）：还有重试机会就再来一次
                        if attempt < DECON_CHUNK_RETRIES:
                            logger.warning(f"[DeconstructEngine] 第 {idx}/{total} 段解析为空，重试 {attempt + 1}/{DECON_CHUNK_RETRIES}")
                            await asyncio.sleep(1.0)
                    except Exception as e:
                        if attempt < DECON_CHUNK_RETRIES:
                            logger.warning(f"[DeconstructEngine] 第 {idx}/{total} 段章纲异常（将重试）: {e}")
                            await asyncio.sleep(1.0)
                        else:
                            logger.warning(f"[DeconstructEngine] 第 {idx}/{total} 段章纲失败（跳过）: {e}")
                results_by_idx[idx] = data
                completed_count += 1
                if on_progress:
                    on_progress(completed_count, total, {
                        "phase": "segment_done",
                        "chapter": chapter_label,
                        "range": "略",
                        "chars": len(chunk),
                        "chapters": len((data or {}).get("chapters", []) or []),
                        "tags_total": sum(
                            len((c or {}).get("chapters", []) or []) for c in results_by_idx.values()
                        ),
                    })

        await asyncio.gather(
            *[_analyze_chunk(i + 1, m["chunk"], m["chapter_label"], m["chapter_anchor"]) for i, m in enumerate(chunk_meta)]
        )
        if cancelled_segments:
            # 已完成的段已逐段落缓存，重拆时 0 token 续上
            raise DeconstructCancelled(
                f"拆书已取消（{total - cancelled_segments}/{total} 段已完成并缓存）"
            )

        # 重组段级结果（严格按块序）：保持与顺序版一致的数据形态
        for i, m in enumerate(chunk_meta, 1):
            data = results_by_idx.get(i)
            if data:
                seg_outlines.append(
                    {
                        "index": i,
                        "chapter": m["chapter_label"],
                        "range": f"约第 {m['start']}-{m['end']} 字",
                        "segment_summary": str(data.get("segment_summary") or ""),
                        "chapters": list(data.get("chapters") or []),
                        "weird_plots": list(data.get("weird_plots") or []),
                    }
                )
        cached_hits = cache_hit_count
        _seg_failed = [i for i in range(1, total + 1) if not results_by_idx.get(i)]
        if _seg_failed:
            # 用章节区间标注、不用裸序号：segment_log 的 index 是「完成顺序」
            #（并发下 ≠ 块序号），两处都用数字会被读成互相矛盾的段号
            _labels = [
                str(chunk_meta[i - 1].get("chapter_label") or f"第{i}块")
                for i in _seg_failed[:6]
            ]
            degraded.append(
                f"章纲缺失 {len(_seg_failed)}/{total} 段（{'；'.join(_labels)}"
                f"{'…' if len(_seg_failed) > 6 else ''} 模型无有效输出）"
            )

        # all_chapters 严格按块序拼接：_compute_pacing 的爽点间隔依赖章节顺序，
        # 并发完成顺序不能渗进来
        # 章号消毒真值上限：正文「第N章」头的最大 N（脚本可证实，非模型自报）
        ch_ceiling = self._chapter_ceiling(full_text)
        for s in seg_outlines:
            for c in s["chapters"]:
                if isinstance(c, dict):
                    c["chapter_no"] = self._sanitize_chapter_no(c.get("chapter_no"), ch_ceiling)
            all_chapters.extend(s["chapters"])

        # ── 章纲缺口检测（审计备选A：「正文 9/10/11 章在整本章纲中蒸发」）──
        # 切片按整章贪心装箱、连续无中缝（_split_by_chapters），预算截断已由
        # truncated/covered_chars 如实上报；真正的静默风险是模型在段边界漏抽
        # 整章——正文有、章纲无，拆书却报「成功」（老数据实测：第 1/8 段止于
        # 第 8 章、第 2/8 段直接从第 12 章起，9/10/11 全书无题名）。
        # 对账真值复用注入 prompt 的同一份真实章头（chapter_anchor：只含章头、
        # 无正文内文噪声）；仅阿拉伯数字章头可解析时报警——与 _chapter_ceiling
        # 同口径，中文数字头宁漏报不误报；抽样模式本就只覆盖窗口（已有专属
        # degraded 说明），不重复报警；失败段不在 seg_outlines（已有专属警告）。
        if not (sample_windows and int(sample_windows) > 0):
            _gap_msgs: list = []
            for s in seg_outlines:
                _mi = s.get("index") or 0
                _meta = chunk_meta[_mi - 1] if 1 <= _mi <= len(chunk_meta) else None
                _real = sorted({
                    int(x)
                    for x in re.findall(r"第\s*(\d+)\s*章", str((_meta or {}).get("chapter_anchor") or ""))
                })
                if not _real:
                    continue  # 本段无阿拉伯数字章头 → 真值不可证实，宁漏报不误报
                _got = {c.get("chapter_no") for c in s["chapters"] if isinstance(c, dict)}
                _miss = [n for n in _real if n not in _got]
                if _miss:
                    _shown = "、".join(str(n) for n in _miss[:8]) + ("等" if len(_miss) > 8 else "")
                    _gap_msgs.append(f"第{_mi}段缺 {_shown}")
            if _gap_msgs:
                degraded.append(
                    "章纲缺口：" + "；".join(_gap_msgs[:4])
                    + (f"（另 {len(_gap_msgs) - 4} 段略）" if len(_gap_msgs) > 4 else "")
                    + "——正文有、章纲无（模型分段边界漏整章），点「重新拆书」绕过缓存可补齐"
                )

        # ── V26.8 v8 知识资产聚合：实体 / 关系 / 伏笔 / 角色轨迹 / 势力格局 / 世界观体系 ──
        # 纯机械聚合（去重/合并/排序），零模型调用。原料来自各段章纲的
        # entities/relations/foreshadows/character_appearances/factions/world_rules 字段。
        entities_map: dict = {}
        relations: list = []
        seen_rel: set = set()
        foreshadow_map: dict = {}
        character_timeline: dict = {}
        factions_map: dict = {}
        world_rules_map: dict = {}

        for i, m in enumerate(chunk_meta, 1):
            data = results_by_idx.get(i)
            if not data:
                continue
            # 势力：按原名合并，记录立场演变轨迹 / 实力层级 / 冲突参与
            for f in data.get("factions") or []:
                if not isinstance(f, dict):
                    continue
                fname = str(f.get("name") or "").strip()
                if not fname:
                    continue
                fac = factions_map.setdefault(
                    fname,
                    {
                        "name": fname,
                        "nature": str(f.get("nature") or ""),
                        "stances": [],
                        "power_level": "",
                        "conflicts": [],
                        "first_chapter": self._sanitize_chapter_no(f.get("chapter_no"), ch_ceiling) or None,
                        "mentions": 0,
                    },
                )
                stance = str(f.get("stance") or "").strip()
                ch = self._sanitize_chapter_no(f.get("chapter_no"), ch_ceiling)
                if stance:
                    fac["stances"].append({"chapter_no": ch, "stance": stance})
                if f.get("power_level"):
                    fac["power_level"] = str(f["power_level"])  # 保留最新定位
                if f.get("key_conflict"):
                    # 输出卫生：用户可见的冲突描述走 _clip_text，句边界 + 「…」，不切半截句
                    fac["conflicts"].append({"chapter_no": ch, "conflict": self._clip_text(f.get("key_conflict"), 100)})
                fac["mentions"] += 1
            # 世界观规则：按规则名合并，记录各次揭示/深化
            for w in data.get("world_rules") or []:
                if not isinstance(w, dict):
                    continue
                wname = str(w.get("rule_name") or "").strip()
                if not wname:
                    continue
                wr = world_rules_map.setdefault(
                    wname,
                    {
                        "rule_name": wname,
                        "descriptions": [],
                        "first_chapter": self._sanitize_chapter_no(w.get("chapter_no"), ch_ceiling) or None,
                        "is_core_law": False,
                        "conflict_seed": "",
                        "bound_to_protagonist": "",
                        "lifestyle": "",
                    },
                )
                desc = str(w.get("description") or "").strip()
                if desc:
                    wr["descriptions"].append({
                        "chapter_no": self._sanitize_chapter_no(w.get("chapter_no"), ch_ceiling),
                        # 输出卫生：台账逐条描述同样走 _clip_text（句边界 + 「…」）
                        "description": self._clip_text(desc, 160),
                    })
                # V26.9: 段级已抽这四个字段，此前聚合时全丢了 → 前端「世界观」只剩一句话。
                # 机械聚合（零模型调用），旧缓存重拆即可补齐
                if w.get("is_core_law") is True:
                    wr["is_core_law"] = True
                for _k in ("conflict_seed", "bound_to_protagonist", "lifestyle"):
                    _v = str(w.get(_k) or "").strip()
                    # 模型对「没有」的写法有 null / 无 / 无。 / 暂无 数种，一律当空处理
                    if _v and _v.lower() not in ("null", "none") and _v.strip("。.！ ") not in ("无", "暂无", "没有", "N/A", "n/a") and not wr[_k]:
                        # 输出卫生：台账展示字段走 _clip_text（句边界 + 「…」），不切半截句
                        wr[_k] = self._clip_text(_v, 160)
            # 实体：按原名合并，记录首现段、提及次数、最新状态注记
            for e in data.get("entities") or []:
                if not isinstance(e, dict):
                    continue
                name = str(e.get("name") or "").strip()
                if not name:
                    continue
                ent = entities_map.setdefault(
                    name, {"name": name, "kinds": [], "note": "", "first_segment": i, "mentions": 0}
                )
                kind = str(e.get("kind") or "").strip()
                if kind and kind not in ent["kinds"]:
                    ent["kinds"].append(kind)
                note = str(e.get("note") or "").strip()
                if note:
                    ent["note"] = note  # 保留最新状态
                ent["mentions"] += 1
            # 关系：三元组去重
            for r in data.get("relations") or []:
                if not isinstance(r, dict):
                    continue
                f = str(r.get("from") or "").strip()
                t = str(r.get("to") or "").strip()
                typ = str(r.get("type") or "").strip()
                if not f or not t or f == t:
                    continue
                key = (f, typ, t)
                if key in seen_rel:
                    continue
                seen_rel.add(key)
                relations.append({
                    "from": f, "type": typ, "to": t,
                    "description": str(r.get("description") or "").strip(),
                })
            # 伏笔：同名合并；「回收」覆盖状态并记录回收章节
            for fs in data.get("foreshadows") or []:
                if not isinstance(fs, dict):
                    continue
                title = str(fs.get("title") or "").strip()
                if not title:
                    continue
                ch_no = self._sanitize_chapter_no(fs.get("chapter_no"), ch_ceiling)
                status_hint = str(fs.get("status_hint") or "埋设")
                ent = foreshadow_map.setdefault(title, {
                    "title": title,
                    "setup": str(fs.get("setup") or ""),
                    "setup_chapter": ch_no or None,
                    "status": "埋设",
                    "payoff": None,
                    "payoff_chapter": None,
                })
                if status_hint == "回收":
                    ent["status"] = "已回收"
                    ent["payoff"] = str(fs.get("payoff") or "") or ent["payoff"]
                    if ch_no:
                        ent["payoff_chapter"] = ch_no
                elif status_hint == "推进" and ent["status"] == "埋设":
                    ent["status"] = "推进中"
                    if ch_no and not ent["payoff_chapter"]:
                        ent["payoff_chapter"] = None
            # 角色出场轨迹：按角色聚合、按章号排序
            for ca in data.get("character_appearances") or []:
                if not isinstance(ca, dict):
                    continue
                name = str(ca.get("name") or "").strip()
                ch_no = self._sanitize_chapter_no(ca.get("chapter_no"), ch_ceiling)
                if not name or ch_no <= 0:
                    continue
                intensity = ca.get("emotion_intensity")
                _point = {
                    "chapter": ch_no,
                    "emotion_intensity": intensity if isinstance(intensity, (int, float)) else None,
                    "climax_level": str(ca.get("climax_level") or "推进"),
                }
                # 同章重复（跨段模型各报一次同章）合并为一条、保留情绪更强者——
                # 审计实锤「21 章区间里苏烬出场 39 章」即重复章号未合并所致
                _bucket = character_timeline.setdefault(name, {})
                _prev = _bucket.get(ch_no)
                if _prev is None or (_point["emotion_intensity"] or 0) > (_prev["emotion_intensity"] or 0):
                    _bucket[ch_no] = _point

        entities = sorted(entities_map.values(), key=lambda e: -e["mentions"])[:60]
        for ent in entities:
            ent["kind"] = ent.pop("kinds")[0] if ent.get("kinds") else "其他"
        # 确定性着墨词频：mentions 实为「命中段数」（每段 entities 各 +1，8 段的书
        # 男主恒为 8），不能当着墨次数。正文 str.count 是 0 token 真值，展示层优先
        # text_mentions，缺失时（旧记录）退回 mentions 并按「段」标注。
        for ent in entities:
            ent["text_mentions"] = full_text.count(ent["name"])
        # 关系端点对齐实体名（审计属实项：无实体对齐 → 别名端点裂开同一人物）。
        # 对齐后会撞出重复三元组/自环，helper 内统一再去重；须在 [:80] 截断前做，
        # 否则去重前截断可能把重复对挤进榜单
        relations = self._align_relation_endpoints(relations, entities_map.keys())
        relations = relations[:80]
        foreshadows = list(foreshadow_map.values())[:40]
        self._fix_foreshadow_order(foreshadows)

        # v7：猎奇/下三路情节台账（各段 weird_plots 机械聚合，按章号排序）
        weird_plots: list = []
        seen_weird: set = set()
        for i, m in enumerate(chunk_meta, 1):
            data = results_by_idx.get(i)
            if not data:
                continue
            for wp in data.get("weird_plots") or []:
                if not isinstance(wp, dict):
                    continue
                plot = str(wp.get("plot") or "").strip()
                if not plot:
                    continue
                ch_no = self._sanitize_chapter_no(wp.get("chapter_no"), ch_ceiling)
                key = (ch_no, plot[:24])
                if key in seen_weird:
                    continue
                seen_weird.add(key)
                weird_plots.append({
                    "chapter_no": ch_no,
                    "plot": plot,
                    "type": str(wp.get("type") or "其他"),
                })
        weird_plots.sort(key=lambda x: (x["chapter_no"] or 0))
        weird_plots = weird_plots[:60]
        # 角色轨迹：按出场次数取前 20 个角色，轨迹按章号排序并截断
        character_timelines = {
            name: sorted(points.values(), key=lambda x: x["chapter"])[:200]
            for name, points in sorted(
                character_timeline.items(), key=lambda kv: -len(kv[1])
            )[:20]
        }

        if isinstance(stats, dict):
            stats["cached_chunks"] = cached_hits

        if not seg_outlines:
            # 全部段章纲失败 ≠ 拆书完成：严禁静默返回兜底假基因（用户会看到
            # 「旧版拆书结果」却以为刚拆的）。必须抛错让接口进 failed、前端如实报失败。
            logger.error(f"[DeconstructEngine] 章纲拆解全部失败: {book_name}")
            raise RuntimeError(
                f"《{book_name}》章纲拆解全部失败（LLM 调用均无有效输出），本次未生成拆书结果。"
                f"请检查模型配置/网络后重新拆书。"
            )

        # ── 开篇精拆（黄金前五章） ──
        opening: dict = {}
        if on_progress:
            on_progress(total, total, {"phase": "opening", "chapter": ""})
        opening_text = full_text[:OPENING_TEXT_CHARS]
        try:
            opening_key = (
                f"decon_opening:{DECON_CACHE_VER}:{book_name}|{author or ''}|{category or ''}"
                f":{sha1_text(opening_text)}"
            )
            opening = None if force_refresh else (cache_get(opening_key) or {})
            if not opening:
                opening = (
                    await self._call_json(
                        get_prompt("opening_system", OPENING_SYSTEM_PROMPT_DEFAULT),
                        OPENING_USER_TEMPLATE.format(
                            book_name=book_name,
                            category=category or "未知分类",
                            chapter_anchor=self._chapter_anchor(opening_text),
                            full_text_excerpt=opening_text,
                        ),
                        on_thinking=(lambda t: on_thinking("开篇精拆", t) if on_thinking else None),
                    )
                    or {}
                )
                if opening:
                    cache_put(opening_key, opening)
        except Exception as e:
            logger.warning(f"[DeconstructEngine] 开篇精拆失败（跳过）: {e}")
            degraded.append(f"开篇精拆失败：{str(e)[:80]}")
        if not opening:
            degraded.append("开篇精拆无有效产出（黄金前五章未拆）")

        # ── 机械化节奏统计（不依赖模型，客观可复算） ──
        pacing = self._compute_pacing(all_chapters)

        # ── 汇总：全书商业拆解报告 ──
        if on_progress:
            on_progress(total, total, {"phase": "merge", "chapter": ""})
        slim = []
        for s in seg_outlines:
            slim.append(
                {
                    "segment_summary": s["segment_summary"],
                    "chapters": [
                        {
                            "chapter_no": c.get("chapter_no"),
                            "title": c.get("title"),
                            "summary": c.get("summary"),
                            "hook": c.get("hook"),
                            "hook_type": c.get("hook_type"),
                            "cool_desc": c.get("cool_desc"),
                        }
                        for c in s["chapters"][:20]
                    ],
                }
            )
        report: dict = {}
        region_summaries: List[dict] = []
        try:
            def _slim_json(segs: list) -> str:
                return json.dumps(segs, ensure_ascii=False)

            # V26.1: 分层汇总。长篇书（100 段章纲）的 slim JSON 远超单次调用可承载量，
            # 原实现直接截断 28000 字符 → 报告只「看见」开头几段 = 系统性漂移。
            # >14 段时先按 12 段一组出分区摘要，再对分区摘要出全书报告，
            # 保证每一章的内容都进入过某次 LLM 汇总的输入窗口。
            # V26.9: 截断必须留痕。这一分支原先静默丢弃超出部分，正是 :1193
            # 注释所批判的「报告只看见开头几段 = 系统性漂移」，只是 14 段以内没人报
            MERGE_INPUT_CAP = 28000
            if len(slim) <= 14:
                _slim_all = _slim_json(slim)
                if len(_slim_all) > MERGE_INPUT_CAP:
                    degraded.append(
                        f"商业报告输入被截断（章纲 {len(_slim_all)} 字 > 上限 "
                        f"{MERGE_INPUT_CAP} 字）→ 报告未覆盖全部段落"
                    )
                merge_user = (
                    "下面是《%s》（%s）的逐段章纲，请汇总为全书商业拆解报告。\n\n各段章纲：\n%s"
                    % (book_name, category or "未知分类", _slim_all[:MERGE_INPUT_CAP])
                )
                report = await self._call_json(active_prompt, merge_user) or {}
            else:
                region_size = 12
                for rs in range(0, len(slim), region_size):
                    group = slim[rs:rs + region_size]
                    _g_json = _slim_json(group)
                    if len(_g_json) > MERGE_INPUT_CAP:
                        degraded.append(
                            f"分区摘要第 {rs + 1}-{rs + len(group)} 段输入被截断"
                            f"（{len(_g_json)} 字 > {MERGE_INPUT_CAP}）"
                        )
                    g_user = (
                        "下面是《%s》（%s）全书 %d 段章纲中的第 %d-%d 段，"
                        "请输出该区段的剧情主线摘要（segment_summary）与该区段出现的可复用创作手法，严格 JSON。\n\n各段章纲：\n%s"
                        % (book_name, category or "未知分类", len(slim), rs + 1, rs + len(group),
                           _g_json[:MERGE_INPUT_CAP])
                    )
                    g = await self._call_json(active_prompt, g_user) or {}
                    region_summaries.append({
                        "region": f"第 {rs + 1}-{rs + len(group)} 段",
                        "summary": str(
                            g.get("segment_summary")
                            or g.get("summary")
                            or json.dumps(g, ensure_ascii=False)[:800]
                        ),
                    })
                merge_user = (
                    "下面是《%s》（%s）全书 %d 段章纲的 %d 份分区摘要（按顺序衔接，覆盖全书），"
                    "请汇总为全书商业拆解报告。\n\n分区摘要：\n%s"
                    % (book_name, category or "未知分类", len(slim), len(region_summaries),
                       _slim_json(region_summaries)[:28000])
                )
                report = await self._call_json(active_prompt, merge_user) or {}
        except Exception as e:
            logger.warning(f"[DeconstructEngine] 商业拆解汇总失败: {e}")
            degraded.append(f"全书商业拆解报告失败：{str(e)[:80]}")
        if not report:
            degraded.append("全书商业拆解报告无有效产出")

        genes_degraded = False
        genes = self._genes_from_report(report, pacing, book_name)
        if not genes.trope_tags:
            # 报告失败/为空：退化为分类兜底基因，但章纲等成果仍随 pipeline 返回
            # V26.9: 这是「模板假基因」，必须显式标记——否则前端显示「拆书完成、
            # 套路基因已更新」，用户以为拆到了真手法，实际拿到的是分类模板
            genes = self._fallback_genes(category, book_name)
            genes_degraded = True
            degraded.append("可复用手法退化为分类模板（本次未拆出真实手法，下游参考需谨慎）")

        # ── V26.6: 剧情事件卡聚合（借鉴熔炉 plot 卡）──
        # 输入=各段 summary+章钩子/爽点的紧凑清单（每段 ~700 字封顶，总量 ~12KB），
        # 输出=阶段N事件卡数组。失败静默降级为空数组，不影响主流程。
        event_cards: List[dict] = []
        try:
            seg_briefs: List[str] = []
            for s in seg_outlines:
                ch_bits: List[str] = []
                for c in s["chapters"][:14]:
                    hook = str(c.get("hook") or "").strip()
                    cool = str(c.get("cool_desc") or "").strip()
                    bit = f"{c.get('chapter_no') or '?'}章"
                    if hook:
                        bit += f"〔钩子:{hook[:60]}〕"
                    if cool:
                        bit += f"〔爽点:{cool[:60]}〕"
                    if len(bit) > 4:
                        ch_bits.append(bit)
                brief = f"段{s['index']}（{s['chapter']}）：{str(s['segment_summary'])[:220]}"
                if ch_bits:
                    brief += "\n钩子/爽点：" + "；".join(ch_bits)[:620]
                seg_briefs.append(brief[:840])
            ev_user = EVENT_AGGS_USER_TEMPLATE.format(
                book_name=book_name,
                category=category or "未知分类",
                segments_brief="\n".join(seg_briefs)[:14000],
            )
            ev_data = await self._call_json(get_prompt("event_aggs_system", EVENT_AGGS_SYSTEM_PROMPT_DEFAULT), ev_user)
            raw_cards = (ev_data or {}).get("cards")
            if isinstance(raw_cards, list):
                for ec in raw_cards:
                    if not isinstance(ec, dict):
                        continue
                    title = str(ec.get("title") or "").strip()
                    if not title:
                        continue
                    event_cards.append({
                        "stage": str(ec.get("stage") or "").strip(),
                        "title": title[:40],
                        "scale": str(ec.get("scale") or "").strip()[:12],
                        "storyline": self._clip_text(ec.get("storyline"), 400),
                        "highlights": [str(x) for x in (ec.get("highlights") or []) if str(x).strip()][:5],
                        "hooks": [str(x) for x in (ec.get("hooks") or []) if str(x).strip()][:5],
                        "tags": [str(x) for x in (ec.get("tags") or []) if str(x).strip()][:6],
                        "chunk_refs": [n for n in (ec.get("chunk_refs") or []) if isinstance(n, int)][:8],
                    })
            logger.info(f"[DeconstructEngine] 事件聚合卡: {book_name}, {len(event_cards)} 张")
        except Exception as e:
            logger.warning(f"[DeconstructEngine] 事件卡聚合失败（降级为空）: {e}")
            degraded.append(f"剧情事件卡聚合失败：{str(e)[:80]}")

        # ── V26.8 v8 势力格局 / 世界观体系（机械聚合最终列表）──
        factions_analysis = sorted(
            factions_map.values(), key=lambda f: -f["mentions"]
        )[:40]
        for fac in factions_analysis:
            # 势力同款确定性词频（与实体口径一致）
            fac["text_mentions"] = full_text.count(fac["name"])
            # 立场/冲突轨迹按章号取前 6 条：段数一多这两列能涨到上百项，
            # coverage 整体要落库并随素材卡持久化，不能让台账把卡片撑爆
            fac["stances"] = sorted(
                fac["stances"], key=lambda s: s.get("chapter_no") or 0
            )[:6]
            fac["conflicts"] = fac["conflicts"][:6]
        world_building = sorted(
            world_rules_map.values(),
            key=lambda w: (w["first_chapter"] if isinstance(w.get("first_chapter"), (int, float)) else 0),
        )
        # 段级缓存早于「势力/世界观」抽取上线时的静默陷阱：提示词加了字段但 DECON_CACHE_VER
        # 仍是 v7 → 老书重跑照样命中旧段缓存，模型当年根本没被问这两个字段，
        # 于是台账永远为空，而拆书照样报「成功」。必须说出来，让用户知道
        # 只有「重新拆书」（绕过缓存）才会产出，而不是这本书真的没有势力设定。
        if not _seg_failed and not factions_analysis and not world_building:
            degraded.append(
                f"世界观/势力台账为空：{total} 段章纲均无 factions/world_rules 字段"
                "（该书段级缓存早于这两项抽取上线，点「重新拆书」绕过缓存才会产出）"
            )

        pipeline = {
            "report": report,
            "opening": opening,
            "pacing": pacing,
            "outline_segments": seg_outlines,
            "entities": entities,
            "relations": relations,
            "foreshadows": foreshadows,
            "character_timelines": character_timelines,
            "event_cards": event_cards,
            "weird_plots": weird_plots,
            "factions_analysis": factions_analysis,
            "world_building": world_building,
            # V26.9: 降级明细随 coverage 返回并写入素材卡，前端如实提示
            "degraded": degraded,
            "genes_degraded": genes_degraded,
        }
        if region_summaries:
            pipeline["region_summaries"] = region_summaries
        logger.info(
            f"[DeconstructEngine] 拆书 v3 完成: {book_name}, "
            f"{len(all_chapters)} 章章纲 / {len(report.get('reusable_techniques', []) or [])} 条可复用手法"
            + (f" · 降级 {len(degraded)} 项: {'; '.join(degraded)}" if degraded else "")
        )
        return genes, pipeline

    @staticmethod
    def _compute_pacing(all_chapters: List[dict]) -> dict:
        """从逐章章纲机械化统计节奏（客观可复算）：爽点间隔/钩子类型分布/高频情绪"""
        cool_nos: List[int] = []
        hook_types: dict = {}
        emotion_counter: dict = {}
        for c in all_chapters:
            if not isinstance(c, dict):
                continue
            if c.get("cool_point"):
                no = c.get("chapter_no")
                if isinstance(no, int) and no > 0:
                    cool_nos.append(no)
            ht = str(c.get("hook_type") or "").strip()
            if ht and ht != "无":
                hook_types[ht] = hook_types.get(ht, 0) + 1
            for ep in c.get("emotion_points") or []:
                em = str((ep or {}).get("emotion") or "").strip()
                if em:
                    emotion_counter[em] = emotion_counter.get(em, 0) + 1
        gaps = [b - a for a, b in zip(cool_nos, cool_nos[1:]) if b > a]
        return {
            "chapters_found": len(all_chapters),
            "cool_point_chapters": cool_nos,
            "avg_cool_interval": round(sum(gaps) / len(gaps), 1) if gaps else None,
            "hook_types": hook_types,
            "top_emotions": sorted(emotion_counter.items(), key=lambda x: -x[1])[:8],
        }

    def _genes_from_report(self, report: dict, pacing: dict, book_name: str) -> MicroNarrativeGenes:
        """商业拆解报告 → 四维基因（下游融合/对标/来源提炼的兼容层，尽力回填）"""
        if not isinstance(report, dict) or not report:
            return MicroNarrativeGenes()
        techniques = [t for t in (report.get("reusable_techniques") or []) if isinstance(t, dict)]
        trope_tags: List[TropeTag] = []
        for t in techniques[:16]:
            label = str(t.get("label") or "").strip()
            if not label:
                continue
            trope_tags.append(
                TropeTag(
                    id=f"tag_{uuid.uuid4().hex[:8]}",
                    dimension=str(t.get("dimension") or "其他"),
                    label=label,
                    description=self._clip_text(t.get("description"), 200),
                    selected=True,
                    weight=0.7,
                    source_book_id="",
                )
            )
        chars = [c for c in (report.get("characters") or []) if isinstance(c, dict)]
        hero = next((c for c in chars if c.get("role") == "主角"), None)
        villain = next((c for c in chars if c.get("role") == "反派"), None)
        gf = report.get("golden_finger") or {}
        cpf = report.get("cool_point_formula") or {}
        dialogue_bits = [t["label"] for t in techniques if t.get("dimension") == "对话"][:3]
        interval_txt = (
            f"爽点约每 {pacing.get('avg_cool_interval')} 章一次（机械统计）"
            if pacing.get("avg_cool_interval")
            else self._clip_text(cpf.get("interval"), 100)
        )
        genes = MicroNarrativeGenes(
            persona=PersonaGenes(
                drive_and_fear=self._clip_text(report.get("one_line_story"), 200),
                mask_and_contradiction=(
                    f"表面：{hero.get('surface')}；实际：{hero.get('actual')}" if hero else ""
                ),
                moral_bandwidth=(
                    f"反派对立：{villain.get('surface')}（功能：{villain.get('function')}）"
                    if villain
                    else ""
                ),
                social_gravity="；".join(
                    f"{c.get('role')}·{c.get('name')}：{c.get('function')}" for c in chars[:5]
                ),
            ),
            dialogue=DialogueGenes(
                power_dynamic="；".join(dialogue_bits),
                subtext_density="；".join(dialogue_bits),
                tone_token=self._clip_text(gf.get("mechanism"), 100),
            ),
            emotion=EmotionGenes(
                deprivation_pace=interval_txt,
                climax_trigger=self._clip_text(cpf.get("trigger_pattern"), 200),
                empathy_hook=self._clip_text(report.get("emotion_value"), 200),
                somatic_marker="；".join(
                    f"{em}×{n}" for em, n in (pacing.get("top_emotions") or [])[:5]
                ),
            ),
            action=ActionGenes(
                action_density=interval_txt,
                physics_hardness=self._clip_text(cpf.get("interval"), 100),
                body_language_reflection=str(pacing.get("avg_cool_interval") or ""),
            ),
            trope_tags=trope_tags,
            sample_texts={},
        )
        return genes

    @staticmethod
    def _plan_chunks(text_len: int) -> tuple:
        """规划分块：目标是在 L2_MAX_CHUNKS 次调用内覆盖全文。

        - 常规长度：按 L2_CHUNK_SIZE 切（保证每段都在模型舒适区，质量最好）
        - 超长：放大单块 size 到 ceil(len / L2_MAX_CHUNKS)，优先保「覆盖全文」
        - 放大后仍超过 L2_CHUNK_HARD_MAX：不再硬塞，如实报告覆盖字数由上层告知用户

        Returns: (chunk_size, estimated_chunks, covered_chars)
        """
        size = max(1, L2_CHUNK_SIZE)
        estimated = max(1, -(-text_len // size))  # ceil 除法
        if estimated <= L2_MAX_CHUNKS:
            return size, estimated, text_len

        grown = -(-text_len // L2_MAX_CHUNKS)  # ceil(len / max_chunks)
        if grown <= L2_CHUNK_HARD_MAX:
            logger.warning(
                f"[DeconstructEngine] 文本 {text_len} 字需 {estimated} 块 > 预算 {L2_MAX_CHUNKS}，"
                f"单块放大到 {grown} 字以保证覆盖全文"
            )
            return grown, L2_MAX_CHUNKS, text_len

        covered = L2_CHUNK_HARD_MAX * L2_MAX_CHUNKS
        logger.error(
            f"[DeconstructEngine] 文本 {text_len} 字超出可处理上限 "
            f"（{L2_MAX_CHUNKS} 块 × {L2_CHUNK_HARD_MAX} 字 = {covered}），将只覆盖前 {covered} 字"
        )
        return L2_CHUNK_HARD_MAX, L2_MAX_CHUNKS, covered

    @staticmethod
    def _parse_json_loose(raw: str) -> Optional[dict]:
        """宽松解析模型输出为 dict（解析失败返回 None）"""
        if not raw:
            return None
        raw, _hyg_hits = scrub_internal_handles(raw)
        if _hyg_hits:
            logger.info(f"[DeconstructEngine] 输出卫生清洗(JSON): 摘除 {_hyg_hits} 处内部载体标识")
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            data = json.loads(cleaned)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError as exc:
            logger.debug("[DeconstructEngine] Suppressed: %s", exc)
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            try:
                data = json.loads(m.group())
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError as exc:
                logger.debug("[DeconstructEngine] Suppressed: %s", exc)
        # 两种常规解析都失败时，绝大多数原因是输出被 max_tokens 截断
        # （实证：13,013 字的段章纲 JSON 尾部缺失）→ 抢救已完整生成的条目
        return DeconstructEngine._repair_truncated_json(cleaned)

    @staticmethod
    def _repair_truncated_json(s: str) -> Optional[dict]:
        """截断输出抢救：回退到最后一个完整对象边界，补齐未闭合括号后再解析。

        实证：某段流式返回 13,013 字后被 max_tokens 截断，原先 json.loads 与
        贪婪正则双双失败 → 整段判「无有效输出」→ 该段 0 章章纲。但被截断前
        已经生成的那些章条目本身是完整可用的，丢掉等于白烧这一次调用。
        """
        last_close = -1
        for i in range(len(s) - 1, -1, -1):
            if s[i] in "}]":
                last_close = i
                break
        if last_close < 0:
            return None
        body = s[: last_close + 1]
        stack: list[str] = []
        in_str = esc = False
        for ch in body:
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append(ch)
            elif ch in "}]":
                if stack:
                    stack.pop()
        if in_str:
            return None
        repaired = body + "".join("}" if c == "{" else "]" for c in reversed(stack))
        try:
            data = json.loads(repaired)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        # 打点：抢救成功必须留痕——它意味着模型输出被 max_tokens 截断，
        # 不记下来就只能看到「这一章怎么少了两章」这种无源之谜
        logger.warning(
            f"[DeconstructEngine] 截断JSON抢救成功: 原始 {len(s)} 字 → 保留顶层键 "
            f"{list(data.keys())} · 条目数 "
            f"{max((len(v) for v in data.values() if isinstance(v, list)), default=0)}"
            f"（输出疑似被 max_tokens 截断，建议下调分片字数或提高模型输出上限）"
        )
        return data

    def _parse_response(self, raw: str, book_name: str) -> MicroNarrativeGenes:
        """解析 LLM 响应为 MicroNarrativeGenes"""
        # 清理 markdown 代码块；输出卫生层先摘掉内部载体标识再解析
        raw, _hyg_hits = scrub_internal_handles(raw or "")
        if _hyg_hits:
            logger.info(f"[DeconstructEngine] 输出卫生清洗(响应): 摘除 {_hyg_hits} 处内部载体标识")
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            # 尝试提取 JSON 块
            json_match = re.search(r"\{[\s\S]*\}", cleaned)
            if json_match:
                try:
                    data = json.loads(json_match.group())
                except json.JSONDecodeError:
                    logger.warning(f"[DeconstructEngine] JSON 解析失败，使用降级结果: {book_name}")
                    return self._fallback_genes("", book_name)
            else:
                logger.warning(f"[DeconstructEngine] 未找到 JSON，使用降级结果: {book_name}")
                return self._fallback_genes("", book_name)

        # 构建基因对象（增加结构与历史别名兼容）
        persona_dict = data.get("persona", {})
        persona = PersonaGenes(**persona_dict) if isinstance(persona_dict, dict) else PersonaGenes()
        dialogue_dict = data.get("dialogue", {})
        dialogue = DialogueGenes(**dialogue_dict) if isinstance(dialogue_dict, dict) else DialogueGenes()

        # 兼容 emotion 与历史 conflict 别名
        emotion_raw = data.get("emotion") or data.get("conflict") or {}
        if not isinstance(emotion_raw, dict):
            emotion_raw = {}
        else:
            emotion_raw = dict(emotion_raw)
        if "deprivation" in emotion_raw and "deprivation_pace" not in emotion_raw:
            emotion_raw["deprivation_pace"] = emotion_raw["deprivation"]
        emotion = EmotionGenes(**emotion_raw)

        # 兼容 action 与 body_reflection 别名
        action_raw = data.get("action") or {}
        if not isinstance(action_raw, dict):
            action_raw = {}
        else:
            action_raw = dict(action_raw)
        if "body_reflection" in action_raw and "body_language_reflection" not in action_raw:
            action_raw["body_language_reflection"] = action_raw["body_reflection"]
        action = ActionGenes(**action_raw)

        # 构建标签列表
        trope_tags = []
        for tag_data in data.get("trope_tags", []):
            tag = TropeTag(
                id=tag_data.get("id", f"tag_{uuid.uuid4().hex[:8]}"),
                dimension=tag_data.get("dimension", "persona"),
                label=tag_data.get("label", ""),
                description=tag_data.get("description", ""),
                selected=True,
                weight=0.7,
                source_book_id="",  # 由调用方填充
            )
            trope_tags.append(tag)

        # 提取原著文本切片（L2 解构时由 LLM 提供 Few-Shot 证据）
        sample_texts = data.get("sample_texts", {})
        if not isinstance(sample_texts, dict):
            sample_texts = {}

        return MicroNarrativeGenes(
            persona=persona,
            dialogue=dialogue,
            emotion=emotion,
            action=action,
            trope_tags=trope_tags,
            sample_texts=sample_texts,
        )

    def _fallback_genes(self, category: str, book_name: str) -> MicroNarrativeGenes:
        """基于分类的降级基因（LLM 调用失败时使用）"""
        # 分类 → 默认特征映射
        category_defaults = {
            "悬疑": {
                "drive": "真相追寻驱动，恐惧被谎言吞噬",
                "mask": "表面冷静理性，内心偏执狂热",
                "moral": "灰色中立——为真相可以游走在法律边缘",
                "social": "孤狼排斥型——独来独往但关键时刻有可靠盟友",
                "dialogue_power": "试探型——每句话都是信息收集",
                "subtext": "高密度——言外之意比字面意思更重要",
                "tone": "冷峻克制，短句为主，偶尔内心独白",
                "deprivation": "快——开篇即建立悬念和不安感",
                "climax": "每5-8章一个小反转，每20章一个大反转",
                "empathy": "智力博弈的紧张感 + 真相揭露的震撼",
                "somatic": "后背发凉、屏息凝神",
                "action_density": "3:7（动作:静止）——大量推理和心理描写",
                "physics": "软——侧重逻辑推理而非物理细节",
                "body_lang": "中——微表情和眼神描写",
            },
            "仙侠": {
                "drive": "变强驱动，恐惧无力保护所爱之人",
                "mask": "表面低调隐忍，实则杀伐果断",
                "moral": "朴素正义——善恶分明但手段灵活",
                "social": "漩涡引力型——不断结识伙伴和敌人",
                "dialogue_power": "以退为进——表面恭敬实则暗藏锋芒",
                "subtext": "中密度——修仙界的话术博弈",
                "tone": "半文半白，修仙术语穿插，气势磅礴",
                "deprivation": "中等——前期受辱积累，后期爆发",
                "climax": "每3-5章打脸一次，每卷一大战",
                "empathy": "逆袭爽感 + 守护之情",
                "somatic": "热血沸腾、拳头紧握",
                "action_density": "6:4（动作:静止）——战斗密集",
                "physics": "中——功法体系有内在逻辑",
                "body_lang": "高频——气势、灵力波动等",
            },
        }

        # 匹配分类
        defaults = None
        for key, val in category_defaults.items():
            if key in (category or ""):
                defaults = val
                break

        if not defaults:
            defaults = {
                "drive": "成长驱动，恐惧失败",
                "mask": "表面平凡，内心不凡",
                "moral": "朴素正义",
                "social": "漩涡引力型",
                "dialogue_power": "平等对话型",
                "subtext": "中密度",
                "tone": "通俗易懂，节奏明快",
                "deprivation": "中等——逐步建立代入感",
                "climax": "每5章一个小高潮",
                "empathy": "代入感 + 逆袭期待",
                "somatic": "轻松愉悦",
                "action_density": "5:5（均衡）",
                "physics": "中——设定自洽即可",
                "body_lang": "中",
            }

        persona = PersonaGenes(
            drive_and_fear=defaults["drive"],
            mask_and_contradiction=defaults["mask"],
            moral_bandwidth=defaults["moral"],
            social_gravity=defaults["social"],
        )
        dialogue = DialogueGenes(
            power_dynamic=defaults["dialogue_power"],
            subtext_density=defaults["subtext"],
            tone_token=defaults["tone"],
        )
        emotion = EmotionGenes(
            deprivation_pace=defaults["deprivation"],
            climax_trigger=defaults["climax"],
            empathy_hook=defaults["empathy"],
            somatic_marker=defaults["somatic"],
        )
        action = ActionGenes(
            action_density=defaults["action_density"],
            physics_hardness=defaults["physics"],
            body_language_reflection=defaults["body_lang"],
        )

        # 生成基础标签
        trope_tags = [
            TropeTag(
                id=f"fallback_persona_001",
                dimension="persona",
                label=defaults["drive"][:10],
                description=defaults["drive"],
                selected=True,
                weight=0.5,
                source_book_id="",
            ),
            TropeTag(
                id=f"fallback_emotion_001",
                dimension="emotion",
                label=defaults["empathy"][:10],
                description=defaults["empathy"],
                selected=True,
                weight=0.5,
                source_book_id="",
            ),
        ]

        return MicroNarrativeGenes(
            persona=persona,
            dialogue=dialogue,
            emotion=emotion,
            action=action,
            trope_tags=trope_tags,
        )


# 单例
_engine: Optional[DeconstructEngine] = None


def get_deconstruct_engine() -> DeconstructEngine:
    """获取解构引擎单例"""
    global _engine
    if _engine is None:
        _engine = DeconstructEngine()
    return _engine
