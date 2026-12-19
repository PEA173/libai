# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：策略模型 + StrategyResolver。

作者在编辑器点选的「AI 增强策略」（目标/强度/边界/上下文源/锁定内容）在这里被
解析为「可执行指令集」——这是整条增强链路（resolver → context → prompts → LLM
→ validator → segment diff → accept）的第一环，替换原先散落在各端点的硬编码 Prompt。

验收优先级（P0-4-A 最高安全门，降级链）：
  原文保护 > 剧情一致性 > 人物一致性 > 段落质量 > 改动幅度（仅 WARN）
"""
from typing import Any, Dict, List, Optional

# ---------------- 增强目标（V2：11，含 custom；旧名兼容别名） ----------------

ENHANCEMENT_GOALS = [
    "polish",                # 文笔润色
    "de_ai",                 # 去除AI味（消除刻意升华/诡异排比/多余比喻/破折号/套话/过度严谨）
    "description",           # 描写增强
    "emotion",               # 情绪增强
    "pacing",                # 节奏增强（V2 主名；rhythm 为兼容别名）
    "conflict",              # 冲突增强
    "foreshadowing",         # 伏笔/信息补强（V2 主名；foreshadow 为兼容别名）
    "character",             # 人物行为与性格一致性
    "immersion",             # 场景沉浸感
    "web_novel_readability", # 网文可读性（V2 主名；readable 为兼容别名）
    "dialogue",              # 对话优化
    "custom",                # 自定义目标（配合 custom_prompt）
]

# 旧名 → V2 主名（向后兼容：旧 UI/已存策略仍可解析）
GOAL_ALIASES: Dict[str, str] = {
    "rhythm": "pacing",
    "foreshadow": "foreshadowing",
    "readable": "web_novel_readability",
    "humanize": "de_ai",
    "remove_ai": "de_ai",
}

GOAL_LABELS: Dict[str, str] = {
    "polish": "文笔润色",
    "de_ai": "去除AI味",
    "description": "描写增强",
    "emotion": "情绪增强",
    "pacing": "节奏增强",
    "conflict": "冲突增强",
    "foreshadowing": "伏笔/信息补强",
    "character": "人物一致性",
    "immersion": "场景沉浸",
    "web_novel_readability": "网文可读性",
    "dialogue": "对话优化",
    "custom": "自定义目标",
}

# 目标 → Prompt 指令（Composer 按所选目标拼接；custom 由 custom_prompt 提供）
GOAL_DIRECTIVES: Dict[str, str] = {
    "polish": "文笔润色：消除语病与生硬表达，精炼用词，保持原文信息与气质不变。",
    "de_ai": (
        "去除AI味（最高纪律）：坚决剔除一切机械生成痕迹与AI恶习！"
        "① 严禁章末刻意升华：正文结尾严禁总结人生哲理、发表虚浮宿命感慨或强行上价值，情节发展到哪就利落收束；"
        "② 严禁诡异机械排比：严禁为了工整形式强行造出对称的三连、四连排比句；"
        "③ 严禁生僻晦涩冷词与翻译腔，使用自然顺畅的纯正中文网文小说表达；"
        "④ 严禁多此一举的比喻：删去'宛如/仿佛/像...一样'等无信息增量的俗套比喻，用直接白描动作与实际状态替代；"
        "⑤ 严格限制破折号（——）：严禁滥用双破折号插入语与尾部拖长音；"
        "⑥ 严禁无意义细节与反复描写：严禁揪着无关紧要的道具、衣饰或环境显微镜式流水账反复车轱辘描写，剔除莫名其妙的过度描写；"
        "⑦ 严禁公式化声音与气味堆砌：严禁硬塞'空气中弥漫着清香'、'微弱的虫鸣'等模板化感官三件套；"
        "⑧ 严禁AI转折句式变体：严禁'不是...而是...'、'与其说是...倒不如说是...'、'并非...仅仅是...'等议论文对立句式；"
        "⑨ 严禁虚浮内心戏：删去'无数念头闪过'、'一股莫名的情绪涌上心头'等与即时动作脱节的空洞心理拉扯；"
        "⑩ 严禁水文车轱辘话：每一句话必须提供新信息或推进动作，严禁同义反复与无效水字数；"
        "⑪ 严禁AI万能开头与流水线断句：严禁频繁以'下一刻，'、'与此同时，'、'不知过了多久，'、'就在这时，'机械切段；"
        "⑫ 严禁过度严谨与说明文腔：严禁'显而易见'、'客观而言'、'从某种意义上'等学术论文式推导词；"
        "⑬ 严禁套路化台词：对话必须生活化、接地气，严禁模板化反派嘲讽（'你究竟是谁/呵有点意思/找死'）；"
        "⑭ 严禁逻辑细节漏洞：严禁前言不搭后语、上下文动作姿态、道具持有与角色状态前后对不上；严禁AI滥俗起名（天澜/傲天/青云宗等）。"
    ),
    "description": "描写增强：补强动作/神态/环境的具体描写，让场景可感知；禁止无信息量的辞藻堆砌。",
    "emotion": "情绪增强：强化人物情绪传达到位，情绪需有因果铺垫，禁止强行加戏。",
    "pacing": "节奏增强：压缩拖沓重复的句子，让长句/短句错落有致，匹配本书段落节奏。",
    "conflict": "冲突增强：放大对峙张力与博弈细节，让冲突动作与话语交锋更锋利；不得新增剧情事实。",
    "foreshadowing": "伏笔补强：在不改变剧情事实的前提下，让关键信息以更自然的方式埋设/呼应。",
    "character": "人物一致性：人物言行必须贴合其既有性格、身份与动机；禁止 OOC。",
    "immersion": "场景沉浸：增强五感细节与空间层次，让读者代入当下场景。",
    "web_novel_readability": "网文可读性：句子短促有力，信息密度均匀，避免大段说明性文字阻塞阅读。",
    "dialogue": "对话优化：台词贴合人物身份与情绪，删去口号化/书面化表达，保留口头语节奏。",
}

# 目标 → 自动提升的上下文源（V2 §6：按目标自动扩源，与用户勾选取并集）
GOAL_CONTEXT_EXPANSION: Dict[str, List[str]] = {
    "character": ["characters", "relationships", "current_character_state"],
    "emotion": ["characters", "current_character_state"],
    "dialogue": ["characters", "relationships"],
    "immersion": ["world", "locations", "factions", "items", "rules"],
    "description": ["world", "locations"],
    "pacing": ["current_chapter", "prev_chapters", "outline_goal"],
    "web_novel_readability": ["current_chapter", "prev_chapters", "outline_goal"],
    "foreshadowing": ["storyline"],
    "conflict": ["storyline", "characters"],
    "de_ai": ["current_chapter", "author_style"],
}

HARDEN_MODE_GOALS = ("conflict", "foreshadowing", "character", "web_novel_readability", "de_ai")

# ---------------- 增强强度（V2：adaptive 为主名；professional 兼容别名） ----------------

ENHANCEMENT_INTENSITIES = ["light", "standard", "deep", "adaptive"]

INTENSITY_ALIASES: Dict[str, str] = {"professional": "adaptive"}

INTENSITY_LABELS: Dict[str, str] = {
    "light": "轻度：尽量保持原文",
    "standard": "标准：允许重组句子和段落",
    "deep": "深度：允许较大幅度重写",
    "adaptive": "自适应：根据当前章节目标与文本问题动态决定",
}

INTENSITY_DIRECTIVES: Dict[str, str] = {
    "light": "轻度增强：以保持原文为最高优先，仅做最小必要修改，禁止改变句子结构。",
    "standard": "标准增强：允许适度重组句子与段落顺序，但要保持段落骨架与信息顺序清晰。",
    "deep": "深度增强：允许较大幅度重写，但仍然必须严格保留全部剧情事实、人物行为与时间线。",
    "adaptive": "自适应模式：请根据目标文本的具体问题动态选择改写幅度——问题少则轻改，问题多则需要重写；始终以保留剧情事实为前提。",
}

# 强度 → 改动幅度建议上限（仅 Validator WARN，永不 FAIL — P0-4 v2 修正#1）
INTENSITY_CHANGE_LIMITS: Dict[str, float] = {
    "light": 0.15,
    "standard": 0.35,
    "deep": 0.70,
    "adaptive": 0.50,
}

# ---------------- 段落节奏（V2 §8 P0：Paragraph Intelligence 策略档） ----------------

PARAGRAPH_POLICIES = ["smart", "conservative", "compact", "relaxed"]

PARAGRAPH_POLICY_LABELS: Dict[str, str] = {
    "smart": "智能：按本书段落画像自动调节",
    "conservative": "保守：少切段，尊重原文段落骨架",
    "compact": "紧凑：积极断段，短段为主，移动端节奏优先",
    "relaxed": "舒展：允许更长段落完整叙述，节奏舒缓",
}

PARAGRAPH_POLICY_DIRECTIVES: Dict[str, str] = {
    "smart": "段落节奏采用智能档：以本书历史段落画像为基线，段落长度贴合本书分布，避免出现超长连续段落，也避免碎段。",
    "conservative": "段落节奏采用保守档：尽量尊重原文的段落结构，仅在确有必要处断段；不要主动把原文长段切短，不要制造大量短段。",
    "compact": "段落节奏采用紧凑档：积极按动作、对话、心理、环境的节点断段，段落以短促为主，优先移动端阅读节奏；单句短段是合法节奏手段，但不要一整段话拆成碎片。",
    "relaxed": "段落节奏采用舒展档：允许较长的完整段落承载连续叙述，段落更少更舒缓；不要频繁制造短段打断叙述流。",
}

# ---------------- 创作边界（V2：9） ----------------

ENHANCEMENT_BOUNDARIES = [
    "plot_facts",              # 不改变剧情事实
    "no_new_settings",         # 不新增未经授权的人物/设定
    "character_core",          # 不修改人物核心性格
    "pov",                     # 不改变叙事视角
    "timeline",                # 不改变时间线
    "preserve_foreshadow",     # 不破坏已有伏笔
    "keep_goal",               # 不擅自改变章节目标
    "preserve_author_intent",  # 不改变作者表达意图（V2 新增）
    "preserve_narrative_voice",  # 保持叙事文风声线（V2 新增）
]

BOUNDARY_LABELS: Dict[str, str] = {
    "plot_facts": "不改变剧情事实",
    "no_new_settings": "不新增未经授权的人物/设定",
    "character_core": "不修改人物核心性格",
    "pov": "不改变叙事视角",
    "timeline": "不改变时间线",
    "preserve_foreshadow": "不破坏已有伏笔",
    "keep_goal": "不擅自改变章节目标",
    "preserve_author_intent": "不改变作者表达意图",
    "preserve_narrative_voice": "保持叙事文风声线",
}

BOUNDARY_RULES: Dict[str, str] = {
    "plot_facts": "严禁改变任何剧情事实：人物做过的事、说过的话、事件的先后结果都必须保持原样。",
    "no_new_settings": "严禁凭空新增小说中不存在的人物、势力、地点、功法等设定。",
    "character_core": "严禁改变人物核心性格、身份与长期动机；性格可以因剧情发展而表现，但不可违背既有设定。",
    "pov": "严禁改变叙事视角（第一人称/第三人称），整段必须保持原文视角。",
    "timeline": "严禁改变时间线：不颠倒事件顺序，不改变发生时间。",
    "preserve_foreshadow": "严禁破坏已有伏笔：不得删改、剧透、提前揭开尚未到揭晓时机的伏笔。",
    "keep_goal": "严禁擅自改变章节目标：不得偏离原文正在执行的情节任务。",
    "preserve_author_intent": "严禁改变作者的表达意图：不得添加作者未表达的态度、结论、立场，不得把原文的含蓄表达改得直白，也不得把直白表达改得含糊。",
    "preserve_narrative_voice": "严禁改变叙事文风声线：句式气质、用词习惯、叙事口吻必须与本书既有章节保持一致，不得引入与本书迥异的文风。",
}

# ---------------- 上下文源（V2：15 项按需加载） ----------------

ENHANCEMENT_CONTEXT_SOURCES = [
    "current_chapter",          # 当前章节
    "prev_chapters",            # 前后章节
    "characters",               # 人物信息
    "relationships",            # 人物关系（V2 独立源）
    "current_character_state",  # 人物当前状态（V2）
    "world",                    # 世界观
    "locations",                # 地点（V2）
    "factions",                 # 势力（V2）
    "items",                    # 物品（V2）
    "rules",                    # 规则/设定条目（V2）
    "storyline",                # 故事线
    "outline_goal",             # 当前阶段创作目标
    "author_style",             # 本书文风样本（V2）
    "locked_text",              # 作者已锁定内容
    "chapter_goal",             # 本章目标（V2 预留：与 outline_goal 同源，粒度区分）
]

CONTEXT_SOURCE_LABELS: Dict[str, str] = {
    "current_chapter": "当前章节",
    "prev_chapters": "前后章节",
    "characters": "人物状态",
    "relationships": "人物关系",
    "current_character_state": "人物当前状态",
    "world": "世界观",
    "locations": "地点",
    "factions": "势力",
    "items": "物品",
    "rules": "规则设定",
    "storyline": "故事线",
    "outline_goal": "创作目标",
    "author_style": "本书文风样本",
    "locked_text": "作者锁定内容",
    "chapter_goal": "本章目标",
}

# ---------------- 策略模型 ----------------

def normalize_goals(goals: Optional[List[str]]) -> List[str]:
    """目标列表归一化：旧名别名 → V2 主名；去重保序。"""
    out: List[str] = []
    for g in goals or []:
        g = GOAL_ALIASES.get(g, g)
        if g and g not in out:
            out.append(g)
    return out


def normalize_intensity(intensity: Optional[str]) -> str:
    """强度归一化：professional（旧名）→ adaptive（V2 主名）。"""
    if not intensity:
        return "standard"
    return INTENSITY_ALIASES.get(intensity, intensity)


class EnhancementStrategy:
    """编辑器点选的增强策略（纯数据，可 JSON 序列化）。"""

    def __init__(
        self,
        goals: Optional[List[str]] = None,
        intensity: str = "standard",
        boundaries: Optional[List[str]] = None,
        context_sources: Optional[List[str]] = None,
        locked_spans: Optional[List[Dict[str, Any]]] = None,
        paragraph_policy: str = "smart",
        custom_prompt: str = "",
        goldfinger_secrecy: str = "",
        only_scene_characters: bool = False,
    ) -> None:
        # 空选就是空选：用户在界面取消全部目标/边界/来源，后端不得偷偷恢复默认
        # （只有字段缺失=None 才用默认，与界面所见一致）。
        self.goals: List[str] = (
            ["polish", "emotion", "pacing"] if goals is None else normalize_goals(goals))
        self.intensity: str = normalize_intensity(intensity)
        self.boundaries: List[str] = (
            list(ENHANCEMENT_BOUNDARIES) if boundaries is None else list(boundaries))
        self.context_sources: List[str] = (
            ["characters", "world", "storyline", "outline_goal"]
            if context_sources is None else list(context_sources))
        gf = str(goldfinger_secrecy or "").strip().lower()
        self.goldfinger_secrecy: str = gf if gf in ("strict", "confidant", "gradual") else ""
        self.only_scene_characters: bool = bool(only_scene_characters)
        # locked_spans: [{"index": int, "text": str}] —— 作者锁定内容（P0 原文保护）
        self.locked_spans: List[Dict[str, Any]] = locked_spans or []
        # 段落节奏策略（V2 §8 P0）：smart | conservative | compact | relaxed
        self.paragraph_policy: str = paragraph_policy or "smart"
        # 自定义目标指令（V2）：goals 含 "custom" 时注入 Prompt
        self.custom_prompt: str = (custom_prompt or "").strip()

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "EnhancementStrategy":
        data = data or {}
        return cls(
            goals=data.get("goals"),
            intensity=data.get("intensity"),
            boundaries=data.get("boundaries"),
            context_sources=data.get("context_sources"),
            locked_spans=data.get("locked_spans"),
            paragraph_policy=data.get("paragraph_policy"),
            custom_prompt=data.get("custom_prompt"),
            goldfinger_secrecy=data.get("goldfinger_secrecy") or data.get("goldfingerSecrecy") or "",
            only_scene_characters=bool(
                data.get("only_scene_characters")
                if "only_scene_characters" in data
                else data.get("onlySceneCharacters", False)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goals": self.goals,
            "intensity": self.intensity,
            "boundaries": self.boundaries,
            "context_sources": self.context_sources,
            "locked_spans": self.locked_spans,
            "paragraph_policy": self.paragraph_policy,
            "custom_prompt": self.custom_prompt,
            "goldfinger_secrecy": self.goldfinger_secrecy,
            "only_scene_characters": self.only_scene_characters,
        }

    def validate(self) -> Optional[str]:
        """返回错误信息；None 表示合法。非法值直接拒绝（不静默忽略）。"""
        for g in self.goals:
            if g not in ENHANCEMENT_GOALS:
                return f"未知增强目标: {g}"
        if self.intensity not in ENHANCEMENT_INTENSITIES:
            return f"未知增强强度: {self.intensity}"
        for b in self.boundaries:
            if b not in ENHANCEMENT_BOUNDARIES:
                return f"未知创作边界: {b}"
        for s in self.context_sources:
            if s not in ENHANCEMENT_CONTEXT_SOURCES:
                return f"未知上下文源: {s}"
        if self.paragraph_policy not in PARAGRAPH_POLICIES:
            return f"未知段落节奏策略: {self.paragraph_policy}"
        if "custom" in self.goals and not self.custom_prompt:
            return "自定义目标必须提供 custom_prompt（自定义指令）"
        return None


class ResolvedStrategy:
    """Resolver 输出：可直接消费的策略解析结果。"""

    def __init__(
        self,
        goals: List[str],
        effective_intensity: str,
        intensity_directive: str,
        boundaries: List[str],
        boundary_rules: List[str],
        context_sources: List[str],
        locked_spans: List[Dict[str, Any]],
        notes: Optional[List[str]] = None,
        goal_directives: Optional[List[str]] = None,
        change_limit: float = 0.35,
        paragraph_policy: str = "smart",
        paragraph_policy_directive: str = "",
        custom_directive: str = "",
    ) -> None:
        self.goals = goals
        self.effective_intensity = effective_intensity
        self.intensity_directive = intensity_directive
        self.boundaries = boundaries
        self.boundary_rules = boundary_rules
        self.context_sources = context_sources
        self.locked_spans = locked_spans
        self.notes = notes or []
        self.goal_directives = goal_directives or []
        self.change_limit = change_limit  # 改动幅度建议上限（仅 WARN，永不 FAIL）
        self.paragraph_policy = paragraph_policy
        self.paragraph_policy_directive = paragraph_policy_directive
        self.custom_directive = custom_directive  # V2：custom 目标的用户指令（空表示未启用）

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goals": self.goals,
            "effective_intensity": self.effective_intensity,
            "intensity_directive": self.intensity_directive,
            "boundaries": self.boundaries,
            "boundary_rules": self.boundary_rules,
            "context_sources": self.context_sources,
            "locked_spans": self.locked_spans,
            "notes": self.notes,
            "goal_directives": self.goal_directives,
            "change_limit": self.change_limit,
            "paragraph_policy": self.paragraph_policy,
            "paragraph_policy_directive": self.paragraph_policy_directive,
            "custom_directive": self.custom_directive,
        }


class StrategyResolver:
    """把 EnhancementStrategy 解析为 ResolvedStrategy（含自适应动态定档 + 目标扩源）。"""

    @staticmethod
    def resolve(
        strategy: EnhancementStrategy,
        issue_count: Optional[int] = None,
        chapter_type: Optional[str] = None,
    ) -> ResolvedStrategy:
        err = strategy.validate()
        if err:
            raise ValueError(err)

        # 1) 自适应（adaptive，旧名 professional）动态定档：按检测到的文本问题数量 + 章节类型
        effective = strategy.intensity
        notes: List[str] = []
        if strategy.intensity == "adaptive":
            if issue_count is not None:
                if issue_count >= 3:
                    effective = "deep"
                elif issue_count >= 1:
                    effective = "standard"
                else:
                    effective = "light"
                notes.append(f"自适应模式按 {issue_count} 个文本问题动态定档为「{INTENSITY_LABELS[effective]}」")
            else:
                effective = "standard"
                notes.append("自适应模式在无检测信息时默认取「标准增强」")
            # 章末类型（冲突/高潮章）倾向更大幅度
            if chapter_type and chapter_type in ("conflict", "climax"):
                if effective == "light":
                    effective = "standard"
                    notes.append("本章为冲突/高潮章，强度自动提升一档至「标准」")

        intensity_directive = INTENSITY_DIRECTIVES.get(effective, INTENSITY_DIRECTIVES["standard"])
        if strategy.intensity == "adaptive" and effective != strategy.intensity:
            intensity_directive = (
                f"自适应模式已按文本诊断动态定档为「{INTENSITY_LABELS[effective]}」。"
                + intensity_directive
            )

        # 2) 边界规则（按勾选）
        boundary_rules = [BOUNDARY_RULES[b] for b in strategy.boundaries if b in BOUNDARY_RULES]
        # 金手指保密 / 仅出场角色：与生成链路同一文案，进增强提示词
        from app.core.generation_strategy import strategy_prompt_blocks
        boundary_rules += strategy_prompt_blocks({
            "goldfinger_secrecy": getattr(strategy, "goldfinger_secrecy", ""),
            "only_scene_characters": getattr(strategy, "only_scene_characters", False),
        })

        # 3) 上下文源：用户勾选 ∪ 目标自动提升 ∪ 模式提升；锁定内容恒在
        expanded = set(strategy.context_sources)
        for g in strategy.goals:
            expanded.update(GOAL_CONTEXT_EXPANSION.get(g, []))
        context_sources = list(expanded)
        if "locked_text" not in context_sources:
            context_sources.append("locked_text")

        if expanded - set(strategy.context_sources):
            notes.append(
                "已按目标自动提升上下文源：" + "、".join(sorted(expanded - set(strategy.context_sources)))
            )

        # 4) 目标指令（按勾选顺序；custom 用 custom_prompt）
        goal_directives = [GOAL_DIRECTIVES[g] for g in strategy.goals if g in GOAL_DIRECTIVES]
        custom_directive = ""
        if "custom" in strategy.goals:
            custom_directive = strategy.custom_prompt
            goal_directives = [d for d in goal_directives if d != GOAL_DIRECTIVES.get("custom")]

        # 5) 改动幅度建议上限（仅 WARN，随实际生效强度）
        change_limit = INTENSITY_CHANGE_LIMITS.get(effective, 0.35)

        # 6) 段落节奏策略（V2 §8 P0）
        paragraph_policy = strategy.paragraph_policy or "smart"
        paragraph_directive = PARAGRAPH_POLICY_DIRECTIVES.get(paragraph_policy, PARAGRAPH_POLICY_DIRECTIVES["smart"])

        return ResolvedStrategy(
            goals=strategy.goals,
            effective_intensity=effective,
            intensity_directive=intensity_directive,
            boundaries=strategy.boundaries,
            boundary_rules=boundary_rules,
            context_sources=context_sources,
            locked_spans=strategy.locked_spans,
            notes=notes,
            goal_directives=goal_directives,
            change_limit=change_limit,
            paragraph_policy=paragraph_policy,
            paragraph_policy_directive=paragraph_directive,
            custom_directive=custom_directive,
        )