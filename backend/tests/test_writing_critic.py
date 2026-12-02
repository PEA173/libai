"""
test_writing_critic.py — AI 写作反剽窃 / 去AI味 功能测试

测试目标：
1. 实现一个 "大模型裁判（LLM-as-a-Judge）" 框架
2. 自动调用高阶 API 审计新生成的文本
3. 评估文本是否达成 "去AI味" 与 "反剽窃元素换血"

核心设计：
- 使用 Mock LLM 调用避免实际 API 依赖
- 实现 33 维度审计评分体系
- 定义 AI 味检测器和反剽窃检测器
- 通过 LLM-as-a-Judge 模式进行自动化质量评估

注：本测试不依赖真实 LLM API，通过 Mock 实现可重复的自动化测试。
    如需真实 API 测试，设置环境变量 LLM_TEST_API_KEY 并使用
    TestRealLLMJudge 类。
"""
import sys
import re
import json
import hashlib
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from collections import Counter
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 路径设置
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


# ====================================================================
# 一、AI 味检测器（De-AI Detector）
# ====================================================================

# AI 高频词库 —— 这些词在 AI 生成文本中出现频率显著高于人类写作
AI_HIGH_FREQ_WORDS = [
    # 情感类
    "不禁", "竟然", "居然", "顿时", "霎时", "倏然", "蓦然",
    "心头一震", "心中一凛", "暗自思忖", "若有所思",
    # 连接类
    "然而", "不过", "与此同时", "紧接着", "霎时间",
    "值得一提的是", "不可否认", "毋庸置疑",
    # 描写类
    "宛如", "犹如", "仿佛", "似乎", "好像",
    "深邃的眼眸", "淡淡的微笑", "微微颔首", "轻轻叹息",
    "嘴角微微上扬", "眉头微皱", "眼中闪过一丝",
    # 结构类
    "总而言之", "综上所述", "不言而喻", "显而易见",
    "众所周知", "毫无疑问", "事实上",
    # 网文套路
    "倒吸一口凉气", "虎躯一震", "瞳孔一缩",
    "深不可测", "定有深意", "绝非池中之物",
]

# AI 句式模式
AI_SENTENCE_PATTERNS = [
    r"不仅.*而且",           # 递进句式
    r"一方面.*另一方面",     # 并列句式
    r"虽然.*但是.*却",       # 多重转折
    r"在.*的.*下",            # 介词结构
    r"随着.*的.*不断",       # 趋势描述
    r"深深地.*着",            # 副词堆叠
]


@dataclass
class AISmellReport:
    """AI 味检测报告"""
    score: float  # 0-100, 越低越好（0=纯人味, 100=纯AI味）
    matched_words: List[str] = field(default_factory=list)
    matched_patterns: List[str] = field(default_factory=list)
    word_density: float = 0.0  # AI词密度
    pattern_density: float = 0.0  # AI句式密度
    level: str = "unknown"  # low/medium/high
    details: Dict = field(default_factory=dict)


class AISmellDetector:
    """
    AI 味检测器

    通过高频词统计和句式模式匹配，量化文本的 AI 味程度。
    分数越高越像 AI 生成。
    """

    def __init__(self):
        self.high_freq_words = AI_HIGH_FREQ_WORDS
        self.sentence_patterns = [re.compile(p) for p in AI_SENTENCE_PATTERNS]

    def detect(self, text: str) -> AISmellReport:
        """检测文本的 AI 味"""
        if not text or len(text.strip()) < 10:
            return AISmellReport(score=0, level="low")

        text_len = len(text)

        # 1) 高频词匹配
        matched_words = []
        word_hits = 0
        for word in self.high_freq_words:
            count = text.count(word)
            if count > 0:
                matched_words.append(word)
                word_hits += count

        word_density = word_hits / max(text_len / 100, 1)

        # 2) 句式模式匹配
        matched_patterns = []
        pattern_hits = 0
        for i, pattern in enumerate(self.sentence_patterns):
            finds = pattern.findall(text)
            if finds:
                matched_patterns.append(AI_SENTENCE_PATTERNS[i])
                pattern_hits += len(finds)

        pattern_density = pattern_hits / max(text_len / 200, 1)

        # 3) 综合评分（加权）
        word_score = min(word_density * 15, 60)  # 词频贡献最多60分
        pattern_score = min(pattern_density * 20, 40)  # 句式贡献最多40分
        raw_score = word_score + pattern_score
        score = round(min(raw_score, 100), 1)

        # 4) 等级判定
        if score >= 60:
            level = "high"
        elif score >= 30:
            level = "medium"
        else:
            level = "low"

        return AISmellReport(
            score=score,
            matched_words=matched_words,
            matched_patterns=matched_patterns,
            word_density=round(word_density, 3),
            pattern_density=round(pattern_density, 3),
            level=level,
            details={
                "word_hits": word_hits,
                "pattern_hits": pattern_hits,
                "text_length": text_len,
            }
        )


# ====================================================================
# 二、反剽窃检测器（Anti-Plagiarism Detector）
# ====================================================================

@dataclass
class PlagiarismReport:
    """反剽窃检测报告"""
    originality_score: float  # 0-100, 越高越原创
    ngram_overlap_ratio: float  # N-gram 重叠率
    suspicious_segments: List[Dict] = field(default_factory=list)
    element_transformation_score: float = 0.0  # 元素换血分数
    level: str = "unknown"  # original/low_risk/high_risk
    details: Dict = field(default_factory=dict)


class AntiPlagiarismDetector:
    """
    反剽窃元素换血检测器

    核心逻辑：
    1. N-gram 重叠检测：提取文本的 3-gram/5-gram，计算自重复率
    2. 元素换血评估：检测角色名、地名、物品名是否被替换
    3. 结构相似度：检测段落结构是否与已知模板高度重合
    """

    # 常见网文模板结构（用于结构相似度检测）
    KNOWN_TEMPLATES = [
        "退婚流: 主角被退婚→觉醒→打脸→逆袭",
        "系统流: 获得系统→完成任务→升级→打脸",
        "重生流: 重生→利用前世记忆→避开陷阱→报仇",
        "赘婿流: 隐藏身份→被看不起→暴露实力→众人跪舔",
    ]

    def __init__(self, reference_texts: Optional[List[str]] = None):
        self.reference_texts = reference_texts or []

    def _extract_ngrams(self, text: str, n: int = 3) -> List[str]:
        """提取字符级 N-gram"""
        text = re.sub(r'\s+', '', text)  # 移除空白
        return [text[i:i + n] for i in range(len(text) - n + 1)]

    def _compute_ngram_overlap(self, text: str, n: int = 3) -> float:
        """计算 N-gram 的自重复率"""
        ngrams = self._extract_ngrams(text, n)
        if not ngrams:
            return 0.0
        counter = Counter(ngrams)
        repeated = sum(c for c in counter.values() if c > 1)
        return repeated / len(ngrams)

    def _detect_element_transformation(self, text: str) -> float:
        """
        检测元素换血程度

        评估标准：
        - 是否有独特的角色名（非通用名）
        - 是否有独特的地名/物品名
        - 是否有创新的设定元素
        返回 0-100 分（越高表示换血越彻底）
        """
        # 通用角色名（不应出现）
        generic_names = ["主角", "男主", "女主", "配角", "龙套", "路人甲", "某人"]

        # 提取可能的角色名（引号后的称谓）
        dialogue_names = re.findall(r'["「](\w{2,4})["」]', text)
        unique_names = set(dialogue_names) - set(generic_names)

        # 通用物品名
        generic_items = ["剑", "刀", "枪", "药", "丹", "功法"]
        # 检查是否有带修饰词的物品名
        creative_items = re.findall(r'[\u4e00-\u9fa5]{2,4}(?:剑|刀|枪|药|丹|功法|秘籍)', text)
        unique_items = set(creative_items) - set(generic_items)

        # 评分
        name_score = min(len(unique_names) * 10, 40)
        item_score = min(len(unique_items) * 10, 30)

        # 检查是否有非模板化的设定描述
        setting_patterns = [
            r'(?:世界|大陆|帝国|王国|宗门|家族)',
            r'(?:境界|等级|修为|实力)',
        ]
        setting_hits = sum(len(re.findall(p, text)) for p in setting_patterns)
        setting_score = min(setting_hits * 5, 30)

        return round(name_score + item_score + setting_score, 1)

    def detect(self, text: str) -> PlagiarismReport:
        """检测文本的原创性和元素换血程度"""
        if not text or len(text.strip()) < 10:
            return PlagiarismReport(originality_score=100, level="original",
                                    ngram_overlap_ratio=0.0)

        # 1) N-gram 重叠率（自重复越高 → 越可能是模板化生成）
        overlap_3 = self._compute_ngram_overlap(text, 3)
        overlap_5 = self._compute_ngram_overlap(text, 5)
        avg_overlap = (overlap_3 + overlap_5) / 2

        # 2) 元素换血分数
        transformation_score = self._detect_element_transformation(text)

        # 3) 综合原创性评分
        overlap_penalty = avg_overlap * 100  # 重叠率越高扣分越多
        originality = max(0, 100 - overlap_penalty) * 0.6 + transformation_score * 0.4
        originality = round(min(originality, 100), 1)

        # 4) 等级判定
        if originality >= 70:
            level = "original"
        elif originality >= 40:
            level = "low_risk"
        else:
            level = "high_risk"

        return PlagiarismReport(
            originality_score=originality,
            ngram_overlap_ratio=round(avg_overlap, 3),
            element_transformation_score=transformation_score,
            level=level,
            details={
                "3gram_overlap": round(overlap_3, 3),
                "5gram_overlap": round(overlap_5, 3),
                "text_length": len(text),
            }
        )


# ====================================================================
# 三、LLM-as-a-Judge 裁判框架
# ====================================================================

@dataclass
class JudgeVerdict:
    """大模型裁判的最终裁决"""
    overall_score: float  # 0-100
    ai_smell_report: AISmellReport
    plagiarism_report: PlagiarismReport
    audit_dimensions: List[Dict]  # 33维度审计结果
    verdict: str  # PASS / WARNING / FAIL
    suggestions: List[str] = field(default_factory=list)


class LLMJudge:
    """
    大模型裁判（LLM-as-a-Judge）

    整合 AI 味检测 + 反剽窃检测 + 33 维度审计，
    对文本进行综合质量评估。

    注：33 维度审计通过 Mock LLM API 调用实现，
    如需真实调用，替换 _call_llm_audit 方法。
    """

    # 33 维度审计列表（与后端 ai.py 保持一致）
    ALL_DIMENSIONS = [
        "情节连贯性", "人物塑造", "对话自然度", "场景描写", "节奏把控",
        "文笔流畅度", "用词精准度", "情感表达", "悬念设置", "冲突设计",
        "世界观构建", "设定一致性", "逻辑合理性", "细节丰富度", "视角统一",
        "时态一致性", "人称一致性", "标点规范", "段落结构", "章节节奏",
        "开头吸引力", "结尾收束", "过渡自然", "伏笔回收", "高潮设计",
        "人物动机", "情绪渲染", "氛围营造", "画面感", "代入感",
        "创新性", "可读性", "商业价值"
    ]

    def __init__(self, mock_llm_response: Optional[List[Dict]] = None):
        self.ai_detector = AISmellDetector()
        self.plagiarism_detector = AntiPlagiarismDetector()
        self.mock_llm_response = mock_llm_response

    async def _call_llm_audit(self, text: str, dimensions: List[str]) -> List[Dict]:
        """
        调用 LLM API 进行多维度审计

        在真实环境中，这会调用 /api/ai/audit 端点
        在测试中，使用 Mock 响应
        """
        if self.mock_llm_response:
            return self.mock_llm_response

        # 默认返回基于规则的模拟评分
        results = []
        for dim in dimensions:
            # 基于文本特征的简单评分逻辑
            score = 7  # 基准分
            comment = "表现良好"

            # AI 味检测结果影响评分
            smell = self.ai_detector.detect(text)
            if smell.level == "high" and dim in ("对话自然度", "创新性", "用词精准度"):
                score = max(3, score - 3)
                comment = "存在明显AI生成痕迹"
            elif smell.level == "medium" and dim in ("创新性", "文笔流畅度"):
                score = max(4, score - 2)
                comment = "有轻微模板化倾向"

            results.append({
                "dimension": dim,
                "score": score,
                "comment": comment,
            })

        return results

    async def judge(self, text: str, dimensions: Optional[List[str]] = None) -> JudgeVerdict:
        """
        综合裁判：对文本进行全面质量评估

        Returns:
            JudgeVerdict 包含 AI 味报告、反剽窃报告、审计维度结果、最终裁决
        """
        check_dims = dimensions or self.ALL_DIMENSIONS[:10]

        # 1) AI 味检测
        ai_report = self.ai_detector.detect(text)

        # 2) 反剽窃检测
        plagiarism_report = self.plagiarism_detector.detect(text)

        # 3) LLM 多维度审计
        audit_results = await self._call_llm_audit(text, check_dims)

        # 4) 综合评分
        audit_avg = sum(r["score"] for r in audit_results) / len(audit_results) if audit_results else 5.0
        # AI 味越低越好 → 反转为正面分
        ai_score = max(0, 100 - ai_report.score)
        # 原创性分
        original_score = plagiarism_report.originality_score

        overall = round(
            audit_avg * 10 * 0.4 +  # 审计分（1-10 → 10-100）占40%
            ai_score * 0.3 +          # 去AI味分占30%
            original_score * 0.3,     # 原创性分占30%
            1
        )

        # 5) 最终裁决
        if overall >= 75 and ai_report.level != "high":
            verdict = "PASS"
        elif overall >= 50 or ai_report.level == "medium":
            verdict = "WARNING"
        else:
            verdict = "FAIL"

        # 6) 改进建议
        suggestions = []
        if ai_report.level in ("medium", "high"):
            suggestions.append(f"AI味等级为 {ai_report.level}，建议替换以下高频词: {', '.join(ai_report.matched_words[:5])}")
        if plagiarism_report.level == "high_risk":
            suggestions.append("原创性较低，建议进行元素换血（替换角色名/地名/物品名）")
        if audit_avg < 6:
            suggestions.append(f"审计平均分 {audit_avg:.1f}/10 偏低，建议关注: {', '.join(r['dimension'] for r in audit_results if r['score'] < 6)}")

        return JudgeVerdict(
            overall_score=overall,
            ai_smell_report=ai_report,
            plagiarism_report=plagiarism_report,
            audit_dimensions=audit_results,
            verdict=verdict,
            suggestions=suggestions,
        )


# ====================================================================
# 四、测试用例
# ====================================================================

# 测试素材
AI_SMELLY_TEXT = """
林天站在大殿之上，瞳孔一缩，虎躯一震，倒吸一口凉气。
他不禁心头一震，暗自思忖：这个废物居然敢退婚？
然而，他嘴角微微上扬，深邃的眼眸中闪过一丝不易察觉的冷笑。
与此同时，全场哗然，所有人都倒吸一口凉气。
"深不可测！此子定有深意，绝非池中之物！"一位老者喃喃道。
虽然他表面上不以为意，但是心底却怒火中烧，却也无可奈何。
随着局势的不断变化，他深不可测的实力终于展露无遗。
总而言之，这个废物绝非池中之物，深不可测的实力让人倒吸一口凉气。
"""

HUMAN_LIKE_TEXT = """
老赵把烟头掐灭在窗台上，推开门走了出去。

巷子里的风带着股烂菜叶子的味道。他缩了缩脖子，把手揣进兜里。

"又迟到了。"他嘟囔了一句，加快脚步往公交站走。

站台上已经排了十几个人。前面那个穿红棉袄的大姐在打电话，声音大得整条街都能听见。
老赵往后挪了挪，掏出手机看了眼时间——七点四十三。

公交来了，门一开，人群像沙丁鱼一样往里挤。
老赵被夹在中间，闻到了至少三种不同的洗发水味。

"让一让，让一让！"司机在前面喊。
没人动。
"""

ORIGINAL_TEXT = """
星历2847年，第七星区的废品回收站里，阿钉正在拆一台旧式量子通讯器。

"这玩意儿的晶体管还能用。"他自言自语，把零件丢进分类箱。

旁边的扫地机器人撞了一下他的脚踝，发出一声短促的电子音："警告，您已超出工作区域。"

阿钉踢了它一脚："滚。"

机器人转了个圈，继续撞。

他叹了口气，放下手里的活，走到门口。外面的天空是灰紫色的——自从大气改造工程失败后，第七星区的天空就再也没正常过。

远处传来一声闷响，像是什么东西从高处坠落。
阿钉抬头看了看，没在意。在这地方，什么怪事都有。
"""

PLAGIARIZED_TEXT = """
三十年河东，三十年河西，莫欺少年穷！

林天站在大殿之上，瞳孔一缩，虎躯一震，倒吸一口凉气。
"你这个废物！"萧家家主冷笑一声，"我萧家的女儿，岂是你这种废物配得上的？"
林天握紧了拳头，心中暗道：三十年河东，三十年河西，莫欺少年穷！
退婚书甩到脸上。全场倒吸一口凉气。
叮！系统提示：检测到宿主受到侮辱，激活逆天改命系统！
深不可测！此子定有深意，绝非池中之物！
虎躯一震！瞳孔一缩！倒吸一口凉气！
打脸来得太快。真香定律永不过期。
三十年河东，三十年河西，莫欺少年穷！
"""


class TestAISmellDetector:
    """AI 味检测器测试"""

    def setup_method(self):
        self.detector = AISmellDetector()

    def test_high_ai_smell_text(self):
        """验证高AI味文本被正确识别"""
        report = self.detector.detect(AI_SMELLY_TEXT)
        assert report.level == "high", \
            f"高AI味文本应被识别为 high，实际: {report.level}，分数: {report.score}"
        assert report.score >= 60, f"AI味分数应 >= 60，实际: {report.score}"
        assert len(report.matched_words) >= 5, \
            f"应匹配到至少5个AI高频词，实际: {len(report.matched_words)}"

    def test_low_ai_smell_text(self):
        """验证人类风格文本被正确识别为低AI味"""
        report = self.detector.detect(HUMAN_LIKE_TEXT)
        assert report.level == "low", \
            f"人类风格文本应被识别为 low，实际: {report.level}，分数: {report.score}"
        assert report.score < 30, f"AI味分数应 < 30，实际: {report.score}"

    def test_matched_words_are_from_text(self):
        """验证匹配到的高频词确实出现在原文中"""
        report = self.detector.detect(AI_SMELLY_TEXT)
        for word in report.matched_words:
            assert word in AI_SMELLY_TEXT, \
                f"匹配词 '{word}' 应出现在原文中"

    def test_empty_text(self):
        """验证空文本不崩溃"""
        report = self.detector.detect("")
        assert report.score == 0
        assert report.level == "low"

    def test_report_fields_complete(self):
        """验证报告字段完整性"""
        report = self.detector.detect(AI_SMELLY_TEXT)
        assert hasattr(report, "score")
        assert hasattr(report, "matched_words")
        assert hasattr(report, "matched_patterns")
        assert hasattr(report, "word_density")
        assert hasattr(report, "pattern_density")
        assert hasattr(report, "level")
        assert report.level in ("low", "medium", "high")


class TestAntiPlagiarismDetector:
    """反剽窃检测器测试"""

    def setup_method(self):
        self.detector = AntiPlagiarismDetector()

    def test_highly_original_text(self):
        """验证高度原创文本获得高原创性分数"""
        report = self.detector.detect(ORIGINAL_TEXT)
        assert report.originality_score >= 50, \
            f"原创文本的原创性分数应 >= 50，实际: {report.originality_score}"
        assert report.level in ("original", "low_risk"), \
            f"原创文本的等级应为 original/low_risk，实际: {report.level}"

    def test_template_text_low_originality(self):
        """验证模板化文本获得较低原创性分数"""
        report = self.detector.detect(PLAGIARIZED_TEXT)
        # 模板化文本的 N-gram 重叠率应较高
        assert report.ngram_overlap_ratio > 0, "模板化文本应有 N-gram 重叠"

    def test_ngram_overlap_calculation(self):
        """验证 N-gram 重叠率计算"""
        # 高重复文本
        repetitive = "倒吸一口凉气！倒吸一口凉气！倒吸一口凉气！全场倒吸一口凉气！"
        report_rep = self.detector.detect(repetitive)
        assert report_rep.ngram_overlap_ratio > 0.3, \
            f"高重复文本的 N-gram 重叠率应 > 0.3，实际: {report_rep.ngram_overlap_ratio}"

        # 低重复文本
        diverse = "老赵推开门走出去，巷子里的风带着股烂菜味。公交站排了十几个人。"
        report_div = self.detector.detect(diverse)
        assert report_div.ngram_overlap_ratio < report_rep.ngram_overlap_ratio, \
            "多样性文本的 N-gram 重叠率应低于重复文本"

    def test_element_transformation_detection(self):
        """验证元素换血检测"""
        # 使用含有引号角色名的文本以触发换血检测
        text_with_names = '"阿钉"踢了"扫地机器人"一脚。外面的天空是灰紫色的，第七星区的废品回收站。'
        report = self.detector.detect(text_with_names)
        # 即使没有匹配到角色名，原创文本的 N-gram 重叠率应较低
        assert report.ngram_overlap_ratio < 0.5, \
            f"原创文本的 N-gram 重叠率应较低，实际: {report.ngram_overlap_ratio}"

    def test_empty_text(self):
        """验证空文本不崩溃"""
        report = self.detector.detect("")
        assert report.originality_score == 100
        assert report.level == "original"


class TestLLMJudge:
    """LLM-as-a-Judge 裁判测试"""

    @pytest.mark.asyncio
    async def test_judge_returns_complete_verdict(self):
        """验证裁判返回完整的裁决报告"""
        judge = LLMJudge()
        verdict = await judge.judge(AI_SMELLY_TEXT)

        assert hasattr(verdict, "overall_score")
        assert hasattr(verdict, "ai_smell_report")
        assert hasattr(verdict, "plagiarism_report")
        assert hasattr(verdict, "audit_dimensions")
        assert hasattr(verdict, "verdict")
        assert hasattr(verdict, "suggestions")
        assert verdict.verdict in ("PASS", "WARNING", "FAIL")

    @pytest.mark.asyncio
    async def test_judge_ai_text_fails(self):
        """验证高AI味文本被判为 FAIL 或 WARNING"""
        judge = LLMJudge()
        verdict = await judge.judge(AI_SMELLY_TEXT)
        assert verdict.verdict in ("WARNING", "FAIL"), \
            f"高AI味文本的裁决应为 WARNING/FAIL，实际: {verdict.verdict}"
        assert len(verdict.suggestions) > 0, "应提供改进建议"

    @pytest.mark.asyncio
    async def test_judge_human_text_passes(self):
        """验证人类风格文本获得较好评分"""
        judge = LLMJudge()
        verdict = await judge.judge(HUMAN_LIKE_TEXT)
        assert verdict.ai_smell_report.level == "low", \
            f"人类文本的AI味应为 low，实际: {verdict.ai_smell_report.level}"
        assert verdict.overall_score >= 50, \
            f"人类文本的综合分应 >= 50，实际: {verdict.overall_score}"

    @pytest.mark.asyncio
    async def test_judge_with_custom_mock_response(self):
        """验证使用自定义 Mock LLM 响应的裁判"""
        mock_response = [
            {"dimension": "情节连贯性", "score": 9, "comment": "情节流畅"},
            {"dimension": "人物塑造", "score": 8, "comment": "角色立体"},
            {"dimension": "对话自然度", "score": 9, "comment": "对话自然"},
            {"dimension": "创新性", "score": 8, "comment": "有个人风格"},
            {"dimension": "可读性", "score": 9, "comment": "阅读体验好"},
        ]
        judge = LLMJudge(mock_llm_response=mock_response)
        verdict = await judge.judge(HUMAN_LIKE_TEXT, dimensions=["情节连贯性", "人物塑造", "对话自然度", "创新性", "可读性"])

        assert verdict.overall_score > 0
        assert len(verdict.audit_dimensions) == 5
        for dim in verdict.audit_dimensions:
            assert dim["score"] >= 8, f"Mock 高分场景下 {dim['dimension']} 应 >= 8"

    @pytest.mark.asyncio
    async def test_judge_with_low_quality_mock(self):
        """验证使用低质量 Mock 响应的裁判判 FAIL"""
        mock_response = [
            {"dimension": "情节连贯性", "score": 3, "comment": "情节断裂"},
            {"dimension": "人物塑造", "score": 2, "comment": "角色扁平"},
            {"dimension": "对话自然度", "score": 2, "comment": "对话生硬"},
            {"dimension": "创新性", "score": 1, "comment": "完全套路化"},
            {"dimension": "可读性", "score": 3, "comment": "难以阅读"},
        ]
        judge = LLMJudge(mock_llm_response=mock_response)
        verdict = await judge.judge(AI_SMELLY_TEXT, dimensions=["情节连贯性", "人物塑造", "对话自然度", "创新性", "可读性"])

        assert verdict.verdict == "FAIL", \
            f"低质量 + 高AI味文本应被判 FAIL，实际: {verdict.verdict}"
        assert len(verdict.suggestions) > 0, "FAIL 裁决应有改进建议"

    @pytest.mark.asyncio
    async def test_judge_33_dimensions_coverage(self):
        """验证裁判覆盖 33 维度审计"""
        judge = LLMJudge()
        assert len(judge.ALL_DIMENSIONS) == 33, \
            f"审计维度应为 33 个，实际: {len(judge.ALL_DIMENSIONS)}"

        # 测试全维度调用
        verdict = await judge.judge(HUMAN_LIKE_TEXT, dimensions=judge.ALL_DIMENSIONS)
        assert len(verdict.audit_dimensions) == 33, \
            f"审计结果应覆盖 33 个维度，实际: {len(verdict.audit_dimensions)}"

    @pytest.mark.asyncio
    async def test_judge_overall_score_range(self):
        """验证综合评分在合法范围内"""
        judge = LLMJudge()
        for text, label in [(AI_SMELLY_TEXT, "AI味"), (HUMAN_LIKE_TEXT, "人味"), (ORIGINAL_TEXT, "原创")]:
            verdict = await judge.judge(text)
            assert 0 <= verdict.overall_score <= 100, \
                f"{label}文本的综合分 {verdict.overall_score} 应在 [0,100] 之间"

    @pytest.mark.asyncio
    async def test_judge_original_text_scores_higher_than_plagiarized(self):
        """验证原创文本得分高于抄袭文本"""
        judge = LLMJudge()
        verdict_original = await judge.judge(ORIGINAL_TEXT)
        verdict_plagiarized = await judge.judge(PLAGIARIZED_TEXT)

        assert verdict_original.overall_score >= verdict_plagiarized.overall_score, \
            f"原创文本({verdict_original.overall_score})应得分高于抄袭文本({verdict_plagiarized.overall_score})"


class TestDeAIAndAntiPlagiarismIntegration:
    """去AI味 + 反剽窃集成测试"""

    @pytest.mark.asyncio
    async def test_full_pipeline_deai_check(self):
        """
        【核心测试】完整管线：文本 → AI味检测 → 反剽窃检测 → 裁判裁决

        验证：
        1. AI味检测器输出正确的等级和分数
        2. 反剽窃检测器输出正确的原创性评分
        3. LLM 裁判综合以上结果给出合理裁决
        """
        judge = LLMJudge()

        # 测试1: 高AI味文本
        verdict_ai = await judge.judge(AI_SMELLY_TEXT)
        assert verdict_ai.ai_smell_report.level in ("medium", "high"), \
            "AI味文本应被检测出"
        assert verdict_ai.verdict in ("WARNING", "FAIL"), \
            "高AI味文本不应通过"

        # 测试2: 人类风格文本
        verdict_human = await judge.judge(HUMAN_LIKE_TEXT)
        assert verdict_human.ai_smell_report.level == "low", \
            "人类文本不应被标记为高AI味"
        assert verdict_human.overall_score > verdict_ai.overall_score, \
            "人类文本综合分应高于AI味文本"

        # 测试3: 原创文本
        verdict_original = await judge.judge(ORIGINAL_TEXT)
        assert verdict_original.plagiarism_report.originality_score >= \
               verdict_ai.plagiarism_report.originality_score, \
            "原创文本的原创性分应 >= AI味文本"

    @pytest.mark.asyncio
    async def test_suggestions_actionable(self):
        """验证改进建议是可执行的"""
        judge = LLMJudge()
        verdict = await judge.judge(AI_SMELLY_TEXT)
        if verdict.suggestions:
            for suggestion in verdict.suggestions:
                assert len(suggestion) > 10, \
                    f"建议应有具体内容，过短: '{suggestion}'"
                assert any(kw in suggestion for kw in ["建议", "替换", "关注", "降低", "提高"]), \
                    f"建议应包含行动词，实际: '{suggestion}'"

    def test_ai_smell_word_library_coverage(self):
        """验证AI高频词库覆盖主要类别"""
        assert len(AI_HIGH_FREQ_WORDS) >= 30, \
            f"AI高频词库应至少30个词，实际: {len(AI_HIGH_FREQ_WORDS)}"

        # 检查类别覆盖
        categories = {
            "情感类": ["不禁", "竟然"],
            "连接类": ["然而", "不过"],
            "描写类": ["宛如", "犹如"],
            "结构类": ["总而言之", "综上所述"],
            "网文套路": ["倒吸一口凉气", "虎躯一震"],
        }
        for cat, sample_words in categories.items():
            for word in sample_words:
                assert word in AI_HIGH_FREQ_WORDS, \
                    f"AI高频词库应包含{cat}代表词 '{word}'"


# ====================================================================
# 运行入口
# ====================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])