"""
梗识别引擎 - 双轨运行
1. 规则轨: 正则表达式 + 排版格式
2. 语义轨: 本地 LLM (可选)
"""
import re
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import logging
import httpx

from app.core.pipeline_config import settings

logger = logging.getLogger(__name__)


class DetectionTrack(str, Enum):
    """检测轨道"""
    RULE = "rule"  # 规则轨
    SEMANTIC = "semantic"  # 语义轨


@dataclass
class DetectedTropeResult:
    """检测结果"""
    name: str
    category: str
    carrier: str
    source: str
    function: str
    confidence: float
    evidence: str
    position_start: int
    position_end: int
    detection_track: str
    matched_pattern: str
    context: str = ""


class TropeRecognizer:
    """
    梗识别引擎
    双轨运行: 规则轨(快速) + 语义轨(深度)
    """

    # ========== 规则轨: 排版格式与关键词 ==========

    # 排版修辞梗模式
    FORMAT_PATTERNS = {
        "括号吐槽": {
            "pattern": r"（([^）]+)）",
            "category": "format",
            "carrier": "format",
            "function": "light",
            "examples": ["大雾", "手动滑稽", "震声", "即答"],
        },
        "删除线吐槽": {
            "pattern": r"~~([^~]+)~~",
            "category": "format",
            "carrier": "format",
            "function": "light",
        },
        "意图显化标注": {
            "pattern": r"（(震声|即答|手动狗头|手动滑稽)）",
            "category": "format",
            "carrier": "format",
            "function": "light",
        },
        "此处应有XX": {
            "pattern": r"此处应有([^\s，,。]+)",
            "category": "format",
            "carrier": "format",
            "function": "light",
        },
    }

    # 对话梗模式
    DIALOGUE_PATTERNS = {
        "恐怖如斯": {
            "pattern": r"此子?([\u4e00-\u9fa5]{0,8})恐怖如斯",
            "category": "dialogue",
            "carrier": "dialogue",
            "function": "light",
            "source": "classic",
        },
        "三十年河东": {
            "pattern": r"三十年河东，三十年河西",
            "category": "dialogue",
            "carrier": "dialogue",
            "function": "mood",
            "source": "classic",
        },
        "道友请留步": {
            "pattern": r"道友请留步",
            "category": "dialogue",
            "carrier": "dialogue",
            "function": "mood",
            "source": "classic",
        },
        "还有谁": {
            "pattern": r"(还有谁|还有谁能|谁来都一样)",
            "category": "dialogue",
            "carrier": "dialogue",
            "function": "light",
        },
        "霸气宣言": {
            "pattern": r"我(若|要|必)(.*)天",
            "category": "dialogue",
            "carrier": "dialogue",
            "function": "mood",
        },
    }

    # 剧情梗模式
    PLOT_PATTERNS = {
        "扮猪吃虎": {
            "pattern": r"(装|扮|装成|伪装成)(.*?)(废物|废柴|普通人|普通人|普通人)",
            "category": "plot",
            "carrier": "plot",
            "function": "mood",
            "source": "classic",
        },
        "退婚": {
            "pattern": r"(退婚|休书|三年之约|莫欺(少年|当年)穷)",
            "category": "plot",
            "carrier": "plot",
            "function": "framework",
            "source": "classic",
        },
        "金手指觉醒": {
            "pattern": r"(突然觉醒|金手指|外挂|系统激活)",
            "category": "plot",
            "carrier": "plot",
            "function": "framework",
            "source": "classic",
        },
        "跳崖不死": {
            "pattern": r"(跳崖|坠崖|跌落)(.*?)(奇遇|传承|获救|不死)",
            "category": "plot",
            "carrier": "plot",
            "function": "light",
            "source": "classic",
        },
        "反派话多": {
            "pattern": r"(反派|BOSS|敌人)(.*?)(得意|正要|准备)(.*?)(结果|然而|没想到)",
            "category": "plot",
            "carrier": "plot",
            "function": "light",
            "source": "classic",
        },
    }

    # 人物梗模式
    CHARACTER_PATTERNS = {
        "傲娇": {
            "pattern": r"(口是心非|嘴硬|傲娇|说着.*却)",
            "category": "character",
            "carrier": "character",
            "function": "mood",
            "source": "classic",
        },
        "腹黑": {
            "pattern": r"(腹黑|城府|算计|笑里藏刀)",
            "category": "character",
            "carrier": "character",
            "function": "framework",
            "source": "classic",
        },
        "废柴逆袭": {
            "pattern": r"(废柴|废物)(.*?)(逆袭|崛起|翻身)",
            "category": "character",
            "carrier": "character",
            "function": "framework",
            "source": "classic",
        },
    }

    # 世界观梗模式
    WORLDVIEW_PATTERNS = {
        "灵气复苏": {
            "pattern": r"(灵气复苏|天地巨变|修炼时代)",
            "category": "worldview",
            "carrier": "worldview",
            "function": "framework",
            "source": "classic",
        },
        "系统": {
            "pattern": r"(系统提示|系统:|叮|任务完成|奖励发放)",
            "category": "trope-element",
            "carrier": "worldview",
            "function": "framework",
            "source": "classic",
        },
        "随身老爷爷": {
            "pattern": r"(戒指里|脑海中|体内)(.*?)(老者|前辈|声音)",
            "category": "trope-element",
            "carrier": "worldview",
            "function": "framework",
            "source": "classic",
        },
    }

    # 关系线梗模式
    RELATIONSHIP_PATTERNS = {
        "追妻火葬场": {
            "pattern": r"(追妻|火葬场|后悔|曾经爱答不理)",
            "category": "relationship",
            "carrier": "character",
            "function": "framework",
            "source": "classic",
        },
        "欢喜冤家": {
            "pattern": r"(互怼|斗嘴|见面就吵|嘴上不饶人)",
            "category": "relationship",
            "carrier": "character",
            "function": "mood",
            "source": "classic",
        },
        "相爱相杀": {
            "pattern": r"(宿敌|对手|立场对立)(.*?)(欣赏|欣赏|欣赏)",
            "category": "relationship",
            "carrier": "character",
            "function": "framework",
            "source": "classic",
        },
    }

    # 网络热梗模式
    TRENDING_PATTERNS = {
        "凡尔赛": {
            "pattern": r"(凡尔赛|不是.*炫耀|真的.*不是)",
            "category": "trending",
            "carrier": "dialogue",
            "function": "light",
            "source": "trending",
        },
        "破防": {
            "pattern": r"(破防|绷不住|蚌埠住)",
            "category": "trending",
            "carrier": "dialogue",
            "function": "mood",
            "source": "trending",
        },
        "绝绝子": {
            "pattern": r"(绝绝子|太绝了|绝绝)",
            "category": "trending",
            "carrier": "dialogue",
            "function": "light",
            "source": "trending",
        },
    }

    # 跨界梗模式
    CROSSOVER_PATTERNS = {
        "科学修仙": {
            "pattern": r"(热力学|量子力学|相对论|熵增)",
            "category": "crossover",
            "carrier": "worldview",
            "function": "light",
            "source": "academic",
        },
        "互联网黑话": {
            "pattern": r"(KPI|赛道|闭环|私域|拉通|对齐|打法)",
            "category": "crossover",
            "carrier": "dialogue",
            "function": "light",
            "source": "trending",
        },
    }

    # 全部模式汇总
    ALL_PATTERNS = {}
    for pattern_dict in [
        FORMAT_PATTERNS, DIALOGUE_PATTERNS, PLOT_PATTERNS,
        CHARACTER_PATTERNS, WORLDVIEW_PATTERNS, RELATIONSHIP_PATTERNS,
        TRENDING_PATTERNS, CROSSOVER_PATTERNS
    ]:
        ALL_PATTERNS.update(pattern_dict)

    def __init__(self):
        self._compile_patterns()
        self.use_semantic = False  # 默认只使用规则轨

    def _compile_patterns(self):
        """编译所有正则表达式"""
        for name, config in self.ALL_PATTERNS.items():
            if "pattern" in config:
                config["_compiled"] = re.compile(config["pattern"])

    async def detect_async(self, text: str, context: str = "") -> List[DetectedTropeResult]:
        """
        异步检测文本中的梗

        Args:
            text: 待检测文本
            context: 上下文（可选）

        Returns:
            List[DetectedTropeResult]: 检测到的梗列表
        """
        results = []

        # 1. 规则轨快速扫描
        rule_results = self._rule_track_scan(text, context)
        results.extend(rule_results)

        # 2. 语义轨深度分析（如果启用）
        if self.use_semantic:
            semantic_results = await self._semantic_track_analyze(text, context)
            # 合并去重
            results = self._merge_results(results, semantic_results)

        return results

    def detect(self, text: str, context: str = "") -> List[DetectedTropeResult]:
        """
        同步检测文本中的梗（仅规则轨）

        Args:
            text: 待检测文本
            context: 上下文（可选）

        Returns:
            List[DetectedTropeResult]: 检测到的梗列表
        """
        return self._rule_track_scan(text, context)

    def _rule_track_scan(self, text: str, context: str = "") -> List[DetectedTropeResult]:
        """
        规则轨扫描 - 快速高效
        """
        results = []

        for trope_name, config in self.ALL_PATTERNS.items():
            pattern = config.get("_compiled") or re.compile(config["pattern"])
            matches = pattern.finditer(text)

            for match in matches:
                result = DetectedTropeResult(
                    name=trope_name,
                    category=config.get("category", "unknown"),
                    carrier=config.get("carrier", "dialogue"),
                    source=config.get("source", "trending"),
                    function=config.get("function", "light"),
                    confidence=self._calculate_confidence(config, match, text),
                    evidence=match.group(0),
                    position_start=match.start(),
                    position_end=match.end(),
                    detection_track=DetectionTrack.RULE.value,
                    matched_pattern=trope_name,
                    context=self._extract_context(text, match.start(), match.end())
                )
                results.append(result)

        # 按置信度排序
        results.sort(key=lambda x: x.confidence, reverse=True)
        return results

    async def _semantic_track_analyze(
        self,
        text: str,
        context: str = ""
    ) -> List[DetectedTropeResult]:
        """
        语义轨分析 - 深度理解（需要 LLM）
        检测规则轨无法识别的复杂梗（如情绪反差、语意冲突）
        """
        if not settings.OLLAMA_BASE_URL:
            logger.warning("LLM 未配置，跳过语义轨分析")
            return []

        try:
            # PHASE 5-F：endpoint 来自统一 Runtime 配置（禁止业务层硬编码）
            from app.core.llm_helper import get_runtime_base_url
            ollama_base = get_runtime_base_url("ollama").rstrip("/")
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{ollama_base}/api/generate",
                    json={
                        "model": settings.OLLAMA_MODEL,
                        "prompt": self._build_semantic_prompt(text, context),
                        "stream": False
                    }
                )
                result = response.json()
                return self._parse_semantic_result(result.get("response", ""))
        except Exception as e:
            logger.error(f"语义轨分析失败: {e}")
            return []

    def _build_semantic_prompt(self, text: str, context: str) -> str:
        """构建语义分析提示"""
        return f"""请分析以下小说文本，识别其中的写作技巧和梗：

文本：{text[:500]}

上下文：{context[:200] if context else '无'}

请识别：
1. 情绪反差梗（如：口是心非、表面冷漠内心柔软）
2. 语意冲突（如：说一套做一套的反差）
3. 人物关系暗示
4. 伏笔线索

请用JSON格式返回结果，格式如下：
{{
    "tropes": [
        {{
            "name": "梗名称",
            "category": "分类",
            "carrier": "载体",
            "function": "功能",
            "confidence": 0.0-1.0,
            "evidence": "证据文本"
        }}
    ]
}}
"""

    def _parse_semantic_result(self, response: str) -> List[DetectedTropeResult]:
        """解析语义分析结果"""
        results = []
        try:
            import json
            data = json.loads(response)
            for trope in data.get("tropes", []):
                results.append(DetectedTropeResult(
                    name=trope.get("name", "unknown"),
                    category=trope.get("category", "unknown"),
                    carrier=trope.get("carrier", "dialogue"),
                    source="semantic_analysis",
                    function=trope.get("function", "light"),
                    confidence=trope.get("confidence", 0.5),
                    evidence=trope.get("evidence", ""),
                    position_start=0,
                    position_end=0,
                    detection_track=DetectionTrack.SEMANTIC.value,
                    matched_pattern="semantic"
                ))
        except json.JSONDecodeError:
            logger.warning("语义分析结果解析失败")

        return results

    def _calculate_confidence(
        self,
        config: dict,
        match: re.Match,
        full_text: str
    ) -> float:
        """
        计算匹配置信度
        """
        base_confidence = 0.7

        # 匹配长度加成
        match_len = len(match.group(0))
        if match_len > 10:
            base_confidence += 0.1

        # 关键词加成
        examples = config.get("examples", [])
        for ex in examples:
            if ex in match.group(0):
                base_confidence += 0.1
                break

        # 位置加成（在对话中）
        if '"' in full_text[max(0, match.start()-10):match.end()+10]:
            base_confidence += 0.05

        return min(base_confidence, 0.99)

    def _extract_context(
        self,
        text: str,
        start: int,
        end: int,
        window: int = 50
    ) -> str:
        """提取上下文"""
        ctx_start = max(0, start - window)
        ctx_end = min(len(text), end + window)
        return text[ctx_start:ctx_end]

    def _merge_results(
        self,
        rule_results: List[DetectedTropeResult],
        semantic_results: List[DetectedTropeResult]
    ) -> List[DetectedTropeResult]:
        """
        合并规则轨和语义轨结果，去重
        语义轨结果优先级更高
        """
        merged = list(rule_results)

        for sem_result in semantic_results:
            # 检查是否已存在相似的规则轨结果
            is_duplicate = False
            for rule_result in rule_results:
                if (rule_result.name == sem_result.name and
                    abs(rule_result.position_start - sem_result.position_start) < 20):
                    is_duplicate = True
                    # 如果语义轨置信度更高，替换
                    if sem_result.confidence > rule_result.confidence:
                        merged.remove(rule_result)
                        merged.append(sem_result)
                    break

            if not is_duplicate:
                merged.append(sem_result)

        return merged

    def detect_emotion_conflict(self, text: str) -> Optional[Dict]:
        """
        检测语意冲突（傲娇/反差）
        用于语义轨深度分析
        """
        # 口是心非模式
        contradiction_patterns = [
            r"(说着|嘴上|表面)(.*?)，?(却|实际上|但)(.*?)",
            r"(不要|不是|才不)(.*?)，(偏偏|结果|却)(.*?)",
        ]

        for pattern in contradiction_patterns:
            match = re.search(pattern, text)
            if match:
                return {
                    "type": "emotion_conflict",
                    "name": "情绪反差/口是心非",
                    "category": "character",
                    "evidence": match.group(0),
                    "contradiction": {
                        "surface": match.group(1) + match.group(2),
                        "actual": match.group(3) + match.group(4) if len(match.groups()) > 3 else ""
                    }
                }

        return None


# 全局识别器实例
default_recognizer = TropeRecognizer()
