"""
创作引擎 (Creative Engine)
Phase 2: 张力曲线 + 主动埋线规划 + 跨章节唤醒
Phase 3: 反套路控制器 + 梗融合
"""
import re
import logging
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field, asdict
from enum import Enum

from app.services.thread_tracker import (
    ThreadTracker, ThreadStatus, ThreadType, PlotThread
)

logger = logging.getLogger(__name__)


# ========== 张力评估 ==========

class TensionLevel(str, Enum):
    """张力等级"""
    LOW = "low"            # 日常/过渡 (0-33)
    MEDIUM = "medium"      # 发展/铺垫 (34-66)
    HIGH = "high"          # 冲突/高潮 (67-100)
    CLIMAX = "climax"      # 终极对决/大揭秘 (90+)


@dataclass
class TensionPoint:
    """张力数据点"""
    chapter: int
    tension: float  # 0-100
    dominant_function: str  # light/mood/framework
    trope_count: int
    key_events: List[str] = field(default_factory=list)
    pacing_score: float = 50.0       # 节奏指标 (0-100)
    dialogue_ratio: float = 0.0      # 对话占比 (0.0-1.0)
    conflict_density: float = 0.0    # 动作与冲突密度 (每千字频次)
    hook_strength: float = 50.0      # 章尾悬念强度 (0-100)


class TensionAnalyzer:
    """
    张力分析器
    基于章节中的梗数据生成张力曲线
    """

    # 高张力关键词
    HIGH_TENSION_KEYWORDS = [
        "战斗", "危机", "死亡", "决战", "冲突", "阴谋", "背叛", "追杀",
        "杀意", "怒吼", "鲜血", "重伤", "绝境", "毁灭", "爆炸", "陨落",
        "真相", "揭露", "震惊", "不可思议", "不可能", "竟然", "居然",
        "突破", "觉醒", "蜕变", "涅槃", "渡劫", "天劫", "大劫",
    ]

    # 低张力关键词
    LOW_TENSION_KEYWORDS = [
        "日常", "轻松", "休息", "散步", "吃饭", "聊天", "修炼", "打坐",
        "闭关", "采药", "炼丹", "逛街", "钓鱼", "品茶", "赏月", "闲聊",
        "微笑", "哈哈", "有趣", "好玩", "悠闲", "宁静", "平静",
    ]

    # 动作与冲突动词
    ACTION_KEYWORDS = [
        "杀", "斩", "刺", "轰", "冲", "劈", "爆", "碎", "逃", "逼", "撞", "拔剑",
        "撕裂", "崩溃", "暴起", "狂暴", "交锋", "激战", "闪避", "迎面", "飞射",
    ]

    # 情绪波动核心词
    EMOTION_KEYWORDS = [
        "震惊", "愤怒", "恐惧", "绝望", "疯狂", "暴怒", "杀意",
        "悲伤", "心碎", "痛苦", "惊恐", "骇然", "失色", "心悸", "冷汗",
    ]

    # 章尾悬念钩子模式（最后 15% 区域）
    HOOK_PATTERNS = [
        r"(?:然而就在此时|突变骤起|下一刻|异变突生|谁能想到|万万没想到|就在这时|一道阴冷|门外传来|究竟是|难道说|杀意骤起|\?\?\?|！\?|怎么可能|死局|天劫降临)",
    ]

    def analyze_chapter_tension(
        self,
        chapter_content: str,
        detected_tropes: List[Dict] = None,
    ) -> TensionPoint:
        """
        分析单章张力（基于多维客观指标驱动：冲突动词/句式节奏/情绪密度/章尾悬念）

        Args:
            chapter_content: 章节内容
            detected_tropes: 本章检测到的梗

        Returns:
            TensionPoint: 张力数据点（含各量化子指标）
        """
        detected_tropes = detected_tropes or []
        char_len = max(len(chapter_content), 1)

        # 1. 关键词出现与频次
        high_matches = sum(chapter_content.count(kw) for kw in self.HIGH_TENSION_KEYWORDS)
        low_matches = sum(chapter_content.count(kw) for kw in self.LOW_TENSION_KEYWORDS)
        action_matches = sum(chapter_content.count(kw) for kw in self.ACTION_KEYWORDS)
        emotion_matches = sum(chapter_content.count(kw) for kw in self.EMOTION_KEYWORDS)

        # 2. 标点符号节奏与对话密度
        urgency_marks = len(re.findall(r"[！？!?]", chapter_content))
        dialogue_chars = sum(len(m) for m in re.findall(r'[「『""“][^」』""”]+[」』""”]', chapter_content))
        dialogue_ratio = round(dialogue_chars / char_len, 2) if char_len > 0 else 0.0

        # 3. 章尾悬念强度（最后 15% 文本）
        tail_start = int(char_len * 0.85) if char_len > 100 else 0
        tail_text = chapter_content[tail_start:]
        hook_hits = sum(len(re.findall(p, tail_text)) for p in self.HOOK_PATTERNS)
        has_tail_question = bool(re.search(r"[？！\?!]", tail_text[-50:] if len(tail_text) >= 50 else tail_text))
        hook_strength = 50.0
        if hook_hits > 0:
            hook_strength += 25.0
        if has_tail_question:
            hook_strength += 15.0
        hook_strength = min(100.0, max(20.0, hook_strength))

        # 4. 节奏指标 (短句与断句密度)
        sentences = [s.strip() for s in re.split(r"[。！？!?\n]", chapter_content) if s.strip()]
        avg_sentence_len = char_len / max(1, len(sentences))
        pacing_score = 50.0
        if avg_sentence_len < 22:
            pacing_score += 18.0
        elif avg_sentence_len > 45:
            pacing_score -= 15.0
        pacing_score = min(100.0, max(20.0, pacing_score))

        conflict_density = round((action_matches / char_len) * 1000, 1)

        # 5. 综合计算张力 (以多因子归一化驱动)
        if char_len >= 100:
            scale = 1000.0 / char_len
            density_delta = (high_matches - low_matches * 0.8) * scale * 1.5
            action_boost = min(action_matches * scale * 0.6, 20.0)
            urgency_boost = min(urgency_marks * scale * 0.5, 12.0)
            emotion_boost = min(emotion_matches * scale * 1.0, 20.0)
            dialogue_boost = min(dialogue_ratio * 15.0, 10.0)
            hook_boost = (hook_strength - 50.0) * 0.2
        else:
            density_delta = (high_matches * 5.0 - low_matches * 3.0)
            action_boost = min(action_matches * 2.0, 15.0)
            urgency_boost = min(urgency_marks * 2.0, 10.0)
            emotion_boost = min(emotion_matches * 4.0, 20.0)
            dialogue_boost = 0.0
            hook_boost = 0.0

        # 6. 梗功能评分
        trope_boost = 0.0
        function_counts = {"light": 0, "mood": 0, "framework": 0}
        for trope in detected_tropes:
            func = trope.get("function", "light")
            if func in function_counts:
                function_counts[func] += 1
        trope_boost += function_counts["framework"] * 8
        trope_boost += function_counts["mood"] * 4
        trope_boost += function_counts["light"] * 1

        tension = 50.0 + density_delta + action_boost + urgency_boost + emotion_boost + dialogue_boost + hook_boost + trope_boost
        tension = max(0.0, min(100.0, tension))

        # 确定主导功能
        dominant = max(function_counts, key=function_counts.get) if any(function_counts.values()) else "light"

        # 提取关键事件
        key_events = [t.get("name", "") for t in detected_tropes[:5] if t.get("confidence", 0) > 0.7]

        return TensionPoint(
            chapter=0,
            tension=round(tension, 1),
            dominant_function=dominant,
            trope_count=len(detected_tropes),
            key_events=key_events,
            pacing_score=round(pacing_score, 1),
            dialogue_ratio=dialogue_ratio,
            conflict_density=conflict_density,
            hook_strength=round(hook_strength, 1),
        )

    def generate_tension_curve(
        self,
        chapter_data: List[Dict],
    ) -> List[Dict]:
        """
        生成完整张力曲线

        Args:
            chapter_data: [{"chapter": int, "content": str, "tropes": [...]}, ...]

        Returns:
            List[Dict]: 张力曲线数据
        """
        curve = []
        prev_tension = 50.0

        for ch in chapter_data:
            point = self.analyze_chapter_tension(
                ch.get("content", ""),
                ch.get("tropes", []),
            )
            point.chapter = ch.get("chapter", 0)

            # 平滑处理：与前一章节的张力做加权平均
            smoothed = prev_tension * 0.3 + point.tension * 0.7
            point.tension = round(smoothed, 1)
            prev_tension = smoothed

            curve.append({
                "chapter": point.chapter,
                "tension": point.tension,
                "level": self._tension_to_level(point.tension).value,
                "dominant_function": point.dominant_function,
                "trope_count": point.trope_count,
                "key_events": point.key_events,
                "pacing_score": point.pacing_score,
                "dialogue_ratio": point.dialogue_ratio,
                "conflict_density": point.conflict_density,
                "hook_strength": point.hook_strength,
            })

        return curve

    def _tension_to_level(self, tension: float) -> TensionLevel:
        """张力值转等级"""
        if tension >= 90:
            return TensionLevel.CLIMAX
        elif tension >= 67:
            return TensionLevel.HIGH
        elif tension >= 34:
            return TensionLevel.MEDIUM
        else:
            return TensionLevel.LOW


# ========== 主动埋线规划 ==========

@dataclass
class ForeshadowPlan:
    """埋线计划"""
    thread_name: str
    thread_type: str
    suggest_plant_chapter: int  # 建议埋线章节
    suggest_reveal_chapter: int  # 建议回收章节
    reason: str
    hint: str  # 具体建议
    priority: float  # 0-1


class ForeshadowPlanner:
    """
    主动埋线规划器

    基于全局大纲和当前进度，智能推荐伏笔的埋设时机和方式。
    """

    def plan_foreshadowing(
        self,
        current_chapter: int,
        total_chapters: int,
        existing_threads: List[Dict],
        tension_curve: List[Dict] = None,
    ) -> List[ForeshadowPlan]:
        """
        生成埋线规划

        Args:
            current_chapter: 当前章节
            total_chapters: 总章节数
            existing_threads: 已有的线索列表
            tension_curve: 张力曲线

        Returns:
            List[ForeshadowPlan]: 埋线计划
        """
        plans = []
        progress = current_chapter / total_chapters if total_chapters > 0 else 0

        # 1. 检查是否需要新埋线
        active_threads = [t for t in existing_threads if t.get("status") in
                          ["introduced", "building", "activated"]]

        # 理想活跃线索数量（根据进度阶段）
        if progress < 0.3:
            ideal_active = 2  # 前期：少量伏笔
        elif progress < 0.6:
            ideal_active = 5  # 中期：大量伏笔交织
        elif progress < 0.8:
            ideal_active = 3  # 后期：开始回收
        else:
            ideal_active = 1  # 结尾：几乎全部回收

        if len(active_threads) < ideal_active:
            # 需要埋设新线索
            new_plans = self._suggest_new_threads(
                current_chapter, total_chapters, ideal_active - len(active_threads)
            )
            plans.extend(new_plans)

        # 2. 检查是否需要推进已有线索
        for thread in active_threads:
            plan = self._suggest_thread_progression(
                thread, current_chapter, total_chapters, tension_curve
            )
            if plan:
                plans.append(plan)

        # 3. 检查是否需要回收长线伏笔
        if progress > 0.5:
            recovery_plans = self._suggest_recoveries(
                active_threads, current_chapter, total_chapters
            )
            plans.extend(recovery_plans)

        # 按优先级排序
        plans.sort(key=lambda p: p.priority, reverse=True)
        return plans

    def _suggest_new_threads(
        self,
        current_chapter: int,
        total_chapters: int,
        count: int,
    ) -> List[ForeshadowPlan]:
        """建议埋设新线索"""
        plans = []

        thread_templates = [
            {
                "name": "神秘道具",
                "type": ThreadType.ITEM.value,
                "reason": "在日常场景中引入一个不起眼的小道具",
                "hint": "让主角在路边摊/地摊/废品堆中偶然获得一件看似无用的物品，用一两句话带过，不要引起读者注意",
            },
            {
                "name": "神秘人物",
                "type": ThreadType.CHARACTER.value,
                "reason": "安排一个看似无关紧要的路人角色",
                "hint": "在主角路过时，让一个不起眼的老人/乞丐/小贩说了一句意味深长的话，主角当时并未在意",
            },
            {
                "name": "隐藏冲突",
                "type": ThreadType.CONFLICT.value,
                "reason": "暗示一个尚未爆发的矛盾",
                "hint": "通过配角的对话或旁白，暗示某个势力/人物对主角抱有敌意，但不要直接点明",
            },
            {
                "name": "世界观谜题",
                "type": ThreadType.WORLDVIEW.value,
                "reason": "在世界观设定中留一个未解之谜",
                "hint": "描述一个与现有设定矛盾的现象，让读者产生疑问，但暂时不给答案",
            },
        ]

        for i in range(min(count, len(thread_templates))):
            template = thread_templates[i]
            # 建议在当前章埋线，在 60%-80% 处回收
            reveal_chapter = int(total_chapters * (0.6 + i * 0.1))

            plans.append(ForeshadowPlan(
                thread_name=template["name"],
                thread_type=template["type"],
                suggest_plant_chapter=current_chapter,
                suggest_reveal_chapter=reveal_chapter,
                reason=template["reason"],
                hint=template["hint"],
                priority=0.7 - i * 0.1,
            ))

        return plans

    def _suggest_thread_progression(
        self,
        thread: Dict,
        current_chapter: int,
        total_chapters: int,
        tension_curve: List[Dict] = None,
    ) -> Optional[ForeshadowPlan]:
        """建议推进已有线索"""
        first_ch = thread.get("first_appearance_chapter", current_chapter)
        status = thread.get("status", "introduced")
        span = current_chapter - first_ch

        # 如果线索已经很久没有推进
        if status == "introduced" and span >= 10:
            return ForeshadowPlan(
                thread_name=thread.get("name", ""),
                thread_type=thread.get("thread_type", ""),
                suggest_plant_chapter=current_chapter,
                suggest_reveal_chapter=0,
                reason=f"线索「{thread.get('name')}」已{span}章未推进，建议进行铺垫",
                hint=f"让这个线索以某种微妙的方式再次出现，比如相关物品发生微小变化，或相关人物再次出现但行为略有不同",
                priority=0.6,
            )

        return None

    def _suggest_recoveries(
        self,
        active_threads: List[Dict],
        current_chapter: int,
        total_chapters: int,
    ) -> List[ForeshadowPlan]:
        """建议回收长线伏笔"""
        plans = []
        remaining = total_chapters - current_chapter

        for thread in active_threads:
            first_ch = thread.get("first_appearance_chapter", current_chapter)
            span = current_chapter - first_ch

            # 跨越超过20章且剩余不足30%的线索应优先回收
            if span >= 20 and remaining < total_chapters * 0.3:
                plans.append(ForeshadowPlan(
                    thread_name=thread.get("name", ""),
                    thread_type=thread.get("thread_type", ""),
                    suggest_plant_chapter=current_chapter,
                    suggest_reveal_chapter=current_chapter + min(5, remaining // 2),
                    reason=f"长线伏笔「{thread.get('name')}」(跨越{span}章)应尽快回收",
                    hint=f"在接下来的高潮场景中，让这个线索发挥关键作用。注意用'留白'手法，不要直接说破，而是通过配角的反应或情境的巧合让读者自己领悟",
                    priority=0.9,
                ))

        return plans


# ========== 跨章节唤醒 ==========

class CrossChapterAwakener:
    """
    跨章节唤醒器

    当作者写到某个场景时，自动检索可回收的伏笔，
    生成"人类化"的回收建议（留白暗示，而非直接说破）。
    """

    def check_recyclable_threads(
        self,
        current_chapter: int,
        current_text: str,
        tracker: ThreadTracker,
    ) -> List[Dict]:
        """
        检查当前场景可回收的伏笔

        Args:
            current_chapter: 当前章节
            current_text: 当前正在写的文本
            tracker: 线索追踪器

        Returns:
            List[Dict]: 可回收的伏笔建议
        """
        suggestions = []

        # 1. 获取可回收线索
        recoverable = tracker.get_recoverable_threads(current_chapter, min_span=5)

        if not recoverable:
            return suggestions

        # 2. 分析当前场景的张力
        tension = self._quick_tension_eval(current_text)

        # 3. 根据场景匹配适合回收的线索
        for thread in recoverable:
            match_score = self._calculate_relevance(thread, current_text, tension)

            if match_score > 0.3:
                suggestion = self._generate_human_like_suggestion(
                    thread, current_chapter, tension, match_score
                )
                suggestions.append(suggestion)

        # 按匹配度排序
        suggestions.sort(key=lambda s: s["match_score"], reverse=True)
        return suggestions[:5]  # 最多返回5条建议

    def _quick_tension_eval(self, text: str) -> str:
        """快速评估文本张力"""
        high_words = ["战斗", "危机", "绝境", "敌人", "攻击", "杀"]
        low_words = ["日常", "休息", "聊天", "吃饭", "散步"]

        high_score = sum(1 for w in high_words if w in text)
        low_score = sum(1 for w in low_words if w in text)

        if high_score > low_score + 1:
            return "high"
        elif low_score > high_score + 1:
            return "low"
        return "medium"

    def _calculate_relevance(
        self,
        thread: PlotThread,
        current_text: str,
        tension: str,
    ) -> float:
        """计算线索与当前场景的相关度"""
        score = 0.3  # 基础分

        # 关键词匹配
        for kw in thread.keywords:
            if kw in current_text:
                score += 0.2

        # 张力匹配
        if tension == "high" and thread.thread_type in [ThreadType.ITEM.value, ThreadType.CONFLICT.value]:
            score += 0.15  # 高张力场景适合回收道具/冲突线索
        elif tension == "low" and thread.thread_type == ThreadType.RELATIONSHIP.value:
            score += 0.15  # 低张力场景适合推进关系线索

        # 线索跨度越大，回收的"惊喜感"越强
        if thread.chapter_span >= 30:
            score += 0.1
        elif thread.chapter_span >= 15:
            score += 0.05

        return min(score, 1.0)

    def _generate_human_like_suggestion(
        self,
        thread: PlotThread,
        current_chapter: int,
        tension: str,
        match_score: float,
    ) -> Dict:
        """
        生成人类化的回收建议

        核心原则: "留白暗示"而非"直接说破"
        """
        name = thread.name
        span = thread.chapter_span
        first_ch = thread.first_appearance_chapter

        # 根据线索类型生成不同的建议风格
        if thread.thread_type == ThreadType.ITEM.value:
            suggestion = (
                f"还记得第{first_ch}章中出现的「{name}」吗？"
                f"（跨越了{span}章）\n\n"
                f"建议：不要直接写'他想起了{name}'，而是通过以下方式暗示：\n"
                f"• 让配角的目光不经意落在{span}章前描述过的某个细节上\n"
                f"• 描写一个与{first_ch}章相似的场景氛围，唤起读者的记忆\n"
                f"• 让{first_ch}章的某个配角再次出现，说一句意味深长的话"
            )
        elif thread.thread_type == ThreadType.CHARACTER.value:
            suggestion = (
                f"第{first_ch}章出现的「{name}」（跨越{span}章）可能到了揭示身份的时候。\n\n"
                f"建议：用'侧面描写'代替'正面揭露'：\n"
                f"• 通过其他角色的回忆或对话，拼凑出此人的真实身份\n"
                f"• 让读者自己先于主角猜到真相，产生'原来如此'的快感\n"
                f"• 安排一个只有读者和此人知道的细节被重新提起"
            )
        else:
            suggestion = (
                f"「{name}」这条线索已经铺设了{span}章，可以考虑推进。\n\n"
                f"建议：在当前场景中自然地触及这个话题：\n"
                f"• 通过环境描写暗示（如天气变化、场景呼应）\n"
                f"• 让角色在对话中无意间提到相关关键词\n"
                f"• 安排一个看似巧合的事件，实则是伏笔的铺垫"
            )

        return {
            "thread_id": thread.id,
            "thread_name": name,
            "thread_type": thread.thread_type,
            "chapter_span": span,
            "first_chapter": first_ch,
            "match_score": round(match_score, 2),
            "tension_context": tension,
            "suggestion": suggestion,
            "priority": "high" if match_score > 0.6 else "medium",
        }


# ========== 反套路控制器 (Phase 3) ==========

class SubversionController:
    """
    反套路控制器

    三种策略:
    A. 经典重现 - 严格执行技法公式
    B. 反套路颠覆 - 篡改最后一环
    C. 梗融合 (Mashup) - 混合两个梗的特性
    """

    def apply_strategy(
        self,
        trope_name: str,
        strategy: str,
        context: str = "",
        second_trope: str = None,
    ) -> Dict:
        """
        应用反套路策略

        Args:
            trope_name: 基础梗名称
            strategy: 策略 (classic/subversion/mashup)
            context: 当前上下文
            second_trope: 第二个梗（仅 mashup 需要）

        Returns:
            Dict: 策略应用结果
        """
        if strategy == "classic":
            return self._classic_reproduction(trope_name, context)
        elif strategy == "subversion":
            return self._subversion(trope_name, context)
        elif strategy == "mashup":
            return self._mashup(trope_name, second_trope or "日常吐槽", context)
        else:
            return {"error": f"未知策略: {strategy}"}

    def _classic_reproduction(self, trope_name: str, context: str) -> Dict:
        """策略A: 经典重现"""
        formulas = {
            "扮猪吃虎": {
                "formula": "起(隐藏实力) → 承(被轻视/挑衅) → 转(展露实力) → 合(众人震惊)",
                "beat_sheet": [
                    "1. 主角刻意隐藏真实实力，表现为普通人",
                    "2. 反派/对手出现，对主角百般轻视",
                    "3. 冲突升级到临界点，主角被迫出手",
                    "4. 一招制敌，全场震惊，身份或实力曝光",
                ],
                "key_points": "节奏要快，'隐藏→揭露'的反差越大越好",
            },
            "退婚流": {
                "formula": "起(受辱) → 承(立誓) → 转(崛起) → 合(打脸)",
                "beat_sheet": [
                    "1. 主角处于低谷，遭受退婚/羞辱",
                    "2. 立下誓言/获得金手指",
                    "3. 修炼升级，实力暴涨",
                    "4. 在重要场合与退婚者重逢，实力碾压",
                ],
                "key_points": "退婚时的屈辱感要写足，打脸时的爽感要拉满",
            },
        }

        formula = formulas.get(trope_name, {
            "formula": "起(铺垫) → 承(发展) → 转(高潮) → 合(收尾)",
            "beat_sheet": [
                "1. 建立情境和角色动机",
                "2. 逐步推进，制造期待",
                "3. 达到高潮，满足读者期待",
                "4. 收尾并过渡到下一个情节",
            ],
            "key_points": "按照经典公式严格执行，确保读者获得预期的阅读满足感",
        })

        return {
            "strategy": "经典重现",
            "trope": trope_name,
            "formula": formula["formula"],
            "beat_sheet": formula["beat_sheet"],
            "key_points": formula["key_points"],
        }

    def _subversion(self, trope_name: str, context: str) -> Dict:
        """策略B: 反套路颠覆"""
        subversions = {
            "扮猪吃虎": {
                "twist": "主角展露实力时，发现对手比想象中更强，不得不真正拼命",
                "effect": "从'轻松碾压'变为'苦战险胜'，紧张感倍增",
                "reader_reaction": "读者以为要爽了，结果更紧张了",
            },
            "退婚流": {
                "twist": "主角实力碾压后，退婚者并非反派而是有苦衷，主角选择帮助而非报复",
                "effect": "从'复仇爽文'变为'成长救赎'，格局提升",
                "reader_reaction": "读者以为要打脸，结果被感动了",
            },
            "金手指觉醒": {
                "twist": "金手指觉醒后带来副作用，每次使用都要付出代价",
                "effect": "从'无敌爽文'变为'代价博弈'，增加深度",
                "reader_reaction": "读者以为要开挂了，结果发现挂有代价",
            },
        }

        default_twist = {
            "twist": f"在「{trope_name}」最关键的一步，打破读者的预期，给出一个完全不同的结果",
            "effect": "制造惊喜感，让读者觉得'意料之外，情理之中'",
            "reader_reaction": "读者会感到意外但认同这个发展",
        }

        twist = subversions.get(trope_name, default_twist)

        return {
            "strategy": "反套路颠覆",
            "trope": trope_name,
            "twist": twist["twist"],
            "effect": twist["effect"],
            "reader_reaction": twist["reader_reaction"],
            "implementation_hint": "在前80%的篇幅中按经典套路写，让读者产生预期，然后在最后20%突然转向",
        }

    def _mashup(self, trope_a: str, trope_b: str, context: str) -> Dict:
        """策略C: 梗融合"""
        return {
            "strategy": "梗融合 (Mashup)",
            "trope_a": trope_a,
            "trope_b": trope_b,
            "fusion_concept": f"将「{trope_a}」的核心机制与「{trope_b}」的表现形式结合",
            "example_scenes": [
                f"场景1: 在「{trope_a}」的经典情境中，角色用「{trope_b}」的方式应对",
                f"场景2: 「{trope_b}」的台词风格出现在「{trope_a}」的严肃场景中，形成反差",
                f"场景3: 「{trope_a}」的世界观规则被「{trope_b}」的逻辑解构",
            ],
            "key_principle": "两个梗的碰撞要产生化学反应，而非简单叠加。找到它们在逻辑上的交叉点",
        }


# 全局实例
tension_analyzer = TensionAnalyzer()
foreshadow_planner = ForeshadowPlanner()
cross_chapter_awakener = CrossChapterAwakener()
subversion_controller = SubversionController()
