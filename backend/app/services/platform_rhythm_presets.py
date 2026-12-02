# -*- coding: utf-8 -*-
"""
platform_rhythm_presets.py
解决不足 2：平台特化微观节奏预设（起点/番茄/晋江/飞卢）与 Prompt 注入的“一键化封装”
- 对标并超越 WriterX 的 platform_qidian, platform_jinjiang, platform_fanqie 底层硬编码机制
- 深度封装各大平台的开篇准则、单章微观爽点配额、情节蓄势比率与留钩率约束
- 一键生成精准 System Prompt 注入指令，赋能细纲生成、续写润色与质检流水线
"""
import logging
from typing import List, Dict, Any, Optional
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class MicroPacingRule(BaseModel):
    rule_name: str
    target_metric: str
    description: str
    threshold: str


class PlatformRhythmPreset(BaseModel):
    preset_id: str
    name: str
    badge: str
    target_platform: str
    core_philosophy: str  # 核心商业与阅读逻辑
    opening_golden_rule: str  # 黄金开篇准则（前 3000 字）
    chapter_pacing_quota: str  # 单章微观爽点与情绪配额
    structure_blueprint: List[str]  # 建议的前 3~5 章节奏蓝图
    micro_rules: List[MicroPacingRule]
    system_prompt_fragment: str  # 注入 AI 的强力提示词片段


PRESET_POLICIES: Dict[str, PlatformRhythmPreset] = {
    "qidian_master": PlatformRhythmPreset(
        preset_id="qidian_master",
        name="起点付费稳健流",
        badge="慢热蓄势·严谨智斗",
        target_platform="qidian",
        core_philosophy="付费订阅模式，依靠深厚世界观、严谨战力法则与慢热代入感留住长线老白读者。",
        opening_golden_rule="开篇 5000 字重点锚定世界观物理法则、社会阶层秩序与主角切肤之痛；严禁无脑升级与机械降神；主角性格沉稳克制、谋定而后动，注重真实细节与动机推导。",
        chapter_pacing_quota="单章 3000~4000 字维持『70% 蓄势铺垫 + 30% 局部爆发』；压抑与期待感延后释放；严禁无代价平推；力量体系自洽度权重大于无脑杀戮。",
        structure_blueprint=[
            "第 1 章 · 世界锚定与底层困局：确立主角真实处境与生存阻力，埋设首个不可逆悬念。",
            "第 2 章 · 细微契机与暗流涌动：金手指初露隐蔽端倪，展现严谨代价机制，反派智商在线。",
            "第 3 章 · 谋定而后动：依靠主角智慧而非运气化解首次危机，初步立住主角人设魅力。",
            "第 4~5 章 · 局部破局与更大阶层冲突：完成首轮爽点闭环，引出世界观深层主线。"
        ],
        micro_rules=[
            MicroPacingRule(
                rule_name="严禁机械降神",
                target_metric="危机化解依靠度",
                description="金手指必须具备严密规则代价，破局核心必须依靠主角的谋略与博弈。",
                threshold="自主决策占比 ≥ 80%"
            ),
            MicroPacingRule(
                rule_name="高潮延后释放",
                target_metric="铺垫蓄势比率",
                description="核心冲突爆发前必须有至少 2 轮铺垫与期待感层层叠加，严禁草率结束。",
                threshold="铺垫字数占比 ≥ 65%"
            )
        ],
        system_prompt_fragment="""【平台策略·起点付费稳健流】
1. 文风沉稳内敛，杜绝口水话与无脑浮夸，环境与心理描写需具备沉浸代入感；
2. 主角性格克制清醒，任何行动必须有充分自洽的动机，力量体系与世界观法则严密闭环；
3. 遵循『70% 铺垫蓄势 + 30% 局部释放』，冲突化解依靠主角智斗与机制破解，高潮延迟释放，绝不机械降神。"""
    ),

    "fanqie_burst": PlatformRhythmPreset(
        preset_id="fanqie_burst",
        name="番茄黄金高爆流",
        badge="3秒黄金钩·极限高潮",
        target_platform="fanqie",
        core_philosophy="免费流量池与信息流分发模式，以极速破局、强留存钩子与高密度即时正反馈驱动读者滑屏。",
        opening_golden_rule="3 秒黄金法则！前 300 字内必须抛出生死危机、奇观或剧烈社会身份反差；前 1000 字内必须完成金手指觉醒，并反击打脸反派拿到第一笔实质收益！",
        chapter_pacing_quota="单章 2000 字必须包含至少 2 处情绪高潮点；严禁任何压抑憋屈剧情超过 300 字；章末最后 100 字必须留有强悬念钩子（留存率导向），严禁大段空泛说明文。",
        structure_blueprint=[
            "第 1 章 · 危机降临+金手指神级觉醒：前 300 字绝境，1000 字外挂到账，章末直接反转惊艳全场。",
            "第 2 章 · 即时打脸+利益收割：彻底碾压反派嚣张气焰，实质好处立刻到账，围观群众震撼。",
            "第 3 章 · 利益裂变+更大危机钩子：能力进一步升级，抛出下一个限时夺宝或强敌挑战钩子。"
        ],
        micro_rules=[
            MicroPacingRule(
                rule_name="黄金开篇时效",
                target_metric="首轮正反馈字数",
                description="主角遭遇困境后，金手指激活与首轮反转打脸必须在前 1000 字内落地。",
                threshold="首轮正向反馈 ≤ 1000 字"
            ),
            MicroPacingRule(
                rule_name="章末生死钩子",
                target_metric="单章留钩率",
                description="每一章结尾必须保留未解悬念、突发危机或即将兑现的重大奖励，吸引读者翻页。",
                threshold="章末钩子率 = 100%"
            )
        ],
        system_prompt_fragment="""【平台策略·番茄黄金高爆流】
1. 节奏极速推进，杜绝冗长世界观说明，一切设定通过主角与外部冲突的即时碰撞展现；
2. 严格执行『黄金 3 秒开篇』，前 1000 字必须完成外挂到账与首次逆袭爽点兑现；
3. 严禁憋屈压抑，单章 2000 字内至少两处高潮情绪点，章末必须留有强吸引力钩子保证翻页留存！"""
    ),

    "jinjiang_emotion": PlatformRhythmPreset(
        preset_id="jinjiang_emotion",
        name="晋江细腻拉扯流",
        badge="情感张力·极致推拉",
        target_platform="jinjiang",
        core_philosophy="重人设、重主观叙事视角与细腻情感张力，读者消费的是角色之间的宿命纠缠与心理微动作。",
        opening_golden_rule="前 1500 字迅速建立主角鲜明的人设反差萌与主观心理视角；拒绝千篇一律的脸谱化；注重生活化微细节、眼神动作互动与独特文风美感。",
        chapter_pacing_quota="单章注重心理与情感的高潮（欲近还迎、极度克制与微小破防）；人设独特魅力远高于单纯战力升级；男女主/双主角之间有张有弛、你来我往。",
        structure_blueprint=[
            "第 1 章 · 宿命相遇与第一印象：主角人设立体丰满，双方微小细节初次交错，留下深层心理印记。",
            "第 2 章 · 试探与界限拉扯：在日常或特定危机中展现人设反差，言语机锋，微动作推拉。",
            "第 3 章 · 情感破防点与暗流：一方展露脆弱面或护短执念，建立不可替代的羁绊雏形。"
        ],
        micro_rules=[
            MicroPacingRule(
                rule_name="微表情细节丰富度",
                target_metric="心理与神态描写",
                description="人物互动必须包含眼神、语气停顿、肢体距离等微动作，拒绝粗暴直白表白。",
                threshold="微动作密度 ≥ 3次/千字"
            ),
            MicroPacingRule(
                rule_name="人设反差魅力",
                target_metric="非脸谱化指数",
                description="主角必须具备鲜明的反差特质（如：清冷外表下的护短执拗、人间清醒的温柔）。",
                threshold="反差特质明确存在"
            )
        ],
        system_prompt_fragment="""【平台策略·晋江细腻拉扯流】
1. 语言清丽典雅、富有感染力与留白美，重主观叙事视角与心理流动，严禁粗鄙口水化；
2. 核心爽点在于人设魅力与情感推拉（欲拒还迎、克制隐忍与双向试探），突出眼神微动作；
3. 角色关系发展遵循宿命感与层层剥茧的心境变化，拒绝工业糖精与脸谱化反派。"""
    ),

    "feilu_crush": PlatformRhythmPreset(
        preset_id="feilu_crush",
        name="飞卢极限脑洞流",
        badge="概念先声·绝对主导",
        target_platform="feilu",
        core_philosophy="概念脑洞暴爽，主角拥有全知全能或降维打击神级外挂，拒绝任何形式的拖沓与憋屈。",
        opening_golden_rule="开篇第一句即切入概念核心！主角杀伐果断、无敌碾压，反派当场受到天道审判或物理降维。",
        chapter_pacing_quota="全场持续震惊，爽感无上限，节奏快如闪电，极速破局换地图。",
        structure_blueprint=[
            "第 1 章 · 神级概念绑定：全场震惊，开局直接打爆最强刺头。",
            "第 2 章 · 概念裂变升级：各方大佬争相膜拜，主角绝对主导。",
            "第 3 章 · 降维打击破局：横扫一切规则，直奔下一个高潮。"
        ],
        micro_rules=[
            MicroPacingRule(
                rule_name="绝对零憋屈",
                target_metric="压抑字数",
                description="任何挑衅反派必须当场击溃，绝不延后超过半章。",
                threshold="压抑字数 = 0"
            )
        ],
        system_prompt_fragment="""【平台策略·飞卢极限脑洞流】
1. 概念先声夺人，主角性格霸道果决、绝对无敌，拒绝任何形式的委屈隐忍；
2. 爽点直接兑现，反派挑衅当场打爆，震惊感与排面拉满；
3. 节奏高频暴走，无需冗长铺垫，直奔核心利益与爽感兑现。"""
    ),

    "salve_freedom": PlatformRhythmPreset(
        preset_id="salve_freedom",
        name="通用经典自由流",
        badge="起承转合·均衡叙事",
        target_platform="general",
        core_philosophy="经典三幕式与五幕式剧情弧线，兼顾情节跌宕与人物成长。",
        opening_golden_rule="正常建立故事日常与主干危机，遵从作者个性化创意发挥。",
        chapter_pacing_quota="起承转合，按部就班推进，兼顾伏笔与高潮。",
        structure_blueprint=[
            "第 1 阶段 · 现状与打破：平静被突发事件打破。",
            "第 2 阶段 · 探索与抗争：面对困难寻找出路。",
            "第 3 阶段 · 危机与转机：遭遇阻碍并迎来转折点。"
        ],
        micro_rules=[],
        system_prompt_fragment="""【平台策略·通用经典自由流】
遵循经典起承转合结构，兼顾情节起伏、世界观塑造与人物心理成长，遵从作者个性化风格。"""
    )
}


def get_all_rhythm_presets() -> List[PlatformRhythmPreset]:
    """获取所有可用平台微观节奏预设策略"""
    return list(PRESET_POLICIES.values())


def get_preset_by_id(preset_id: str) -> PlatformRhythmPreset:
    """根据 ID 获取平台预设策略，默认回退至自由流"""
    return PRESET_POLICIES.get(preset_id, PRESET_POLICIES["salve_freedom"])


def build_platform_prompt_injection(preset_id: str) -> str:
    """生成注入 AI 创作管线的平台策略 Prompt 片段"""
    preset = get_preset_by_id(preset_id)
    return preset.system_prompt_fragment
