"""
Humanizer-zh: 中文 AI 痕迹审计与双阶段去痕重写引擎
基于 Wikipedia "Signs of AI writing" 综合指南，固化 24 类中文 AI 写作套路模式。

核心能力：
1. 双阶段审计重写（Stage1: 识别 24 类 AI 模式 -> Stage2: 注入灵魂重写）
2. 50 分制（5 维度）写作质量评分
3. 结构化 Audit Log 输出（原始词句 -> 修改后 -> 修改原因）
4. JSON 安全解析兜底
"""

import json
import re
import logging
from typing import List, Dict, Optional

from app.core.json_repair import safe_parse_json
from app.core.llm_helper import call_llm
from app.services.proseforge.guards.anti_ai_guard import check_anti_ai
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


def detect_24_ai_patterns(text: str) -> list:
    """
    检测文本中的 AI 写作痕迹模式。
    返回 list[dict]，每个 dict 包含：
      - pattern_class: 模式类别/代码
      - slop_text: 匹配到的 AI 痕迹原文
      - reason: 为什么被认为是 AI 痕迹
    """
    score, findings = check_anti_ai(text)
    results = []
    for f in findings:
        results.append({
            "pattern_class": f.get("code", "UNKNOWN"),
            "slop_text": f.get("message", ""),
            "reason": f.get("sentence", ""),
        })
    return results


# ============================================================
# 24 类 AI 写作痕迹模式库（固化到 System Prompt）
# ============================================================

HUMANIZER_SYSTEM_PROMPT_DEFAULT = (
"""你是一位资深中文小说编辑，专门识别和去除 AI 生成文本的痕迹。
你的任务分为两个阶段：

## 阶段一：AI 痕迹审计
扫描输入文本，识别以下 24 类中文 AI 写作痕迹模式：

### 内容模式（1-6）
1. 过度强调意义/遗产/趋势 — 标志性词汇：标志着、见证了、是……的体现、极其重要的、关键性的作用、不断演变的格局
2. 过度强调知名度/媒体报道 — 标志性词汇：独立报道、由知名专家撰写、活跃的社交媒体账号
3. 以-ing结尾的肤浅分析 — 标志性词汇：突出……、彰显……、反映……、为……做出贡献
4. 宣传广告式语言 — 标志性词汇：拥有（夸张）、充满活力的、丰富的、深刻的、令人叹为观止的、必游之地
5. 模糊归因和含糊措辞 — 标志性词汇：行业报告显示、观察者指出、专家认为、多个来源
6. 提纲式"挑战与未来展望" — 标志性词汇：尽管其……面临若干挑战、未来展望

### 语言模式（7-12）
7. 过度使用的"AI词汇" — 高频词：此外、然而、至关重要、深入探讨、强调、增强、培养、复杂、格局、关键性的、展示、宝贵的、充满活力的
8. 避免使用"是"（系动词回避）— 标志性结构：作为/代表/标志着[一个]、拥有/设有[一个]
9. 否定式排比 — 标志性结构：不仅……而且……、这不仅仅是……而是……
10. 三段式法则过度使用 — 强行将想法分成三组以显得全面
11. 刻意换词（同义词循环）— 同一概念用不同词反复替换
12. 虚假范围 — "从X到Y"但X和Y不在有意义的尺度上

### 风格模式（13-18）
13. 破折号过度使用 — 用破折号模仿"有力"的销售文案
14. 粗体过度使用 — 机械地用粗体强调短语
15. 内联标题垂直列表 — 项目以粗体标题开头后跟冒号
16. 表情符号装饰 — 用表情符号装饰标题或项目符号
17. 弯引号 — 使用英文弯引号而非中文引号
18. 标题大写 — 标题中所有主要单词大写（中文不适用）

### 交流模式（19-21）
19. 协作交流痕迹 — 标志性词汇：希望这对您有帮助、当然、您说得完全正确、请告诉我
20. 知识截止日期免责声明 — 标志性词汇：截至[日期]、根据我最后的训练更新、基于可用信息
21. 谄媚/卑躬屈膝的语气 — 过于积极、讨好的语言

### 填充与回避（22-24）
22. 填充短语 — 为了实现这一目标、由于……的事实、在这个时间点、值得注意的是
23. 过度限定 — 可以潜在地可能被认为、可能会对结果产生一些影响
24. 通用积极结论 — 模糊的乐观结尾：未来看起来光明、激动人心的时代即将到来

## 阶段二：注入灵魂重写
在去除 AI 痕迹后，进一步注入真实的人性：
- 变化句子长度和结构（短促有力 + 绵长展开）
- 加入具体感官细节（触觉、温差、气味、特定痛觉）
- 承认复杂感受（"这令人印象深刻但也有点不安"）
- 适当使用第一人称视角
- 允许一些混乱、跑题、半成型的想法
- 对感受要具体（不是"这令人担忧"，而是"凌晨三点没人看着的时候，智能体还在不停地运转，这让人不安"）

## 输出格式（严格 JSON）
必须输出以下结构的 JSON，不要任何其他文字：
{
  "score": {
    "conciseness": 0-10,
    "flow": 0-10,
    "directness": 0-10,
    "rhythm": 0-10,
    "trust": 0-10
  },
  "total_score": 0-50,
  "audit_log": [
    {"pattern": "模式编号和名称", "raw": "原文中的AI痕迹词句", "fixed": "修改后的地道中文", "reason": "修改原因简述"}
  ],
  "humanized_text": "去除AI痕迹并注入灵魂后的完整文本"
}

评分标准（每维度 0-10）：
- conciseness（简洁性）：是否还有可删减的废话？10=无冗余，1=大量废话
- flow（地道语流）：读起来像母语者写的吗？10=自然流畅，1=机械生硬
- directness（直截了当）：直接陈述事实还是绕圈宣告？10=直截了当，1=充满铺垫
- rhythm（节奏感）：句子长短是否变化？10=长短交错，1=机械重复
- trust（事实可信度）：是否尊重读者智慧？10=简洁明了，1=过度解释

总分标准：
- 45-50：优秀，已去除 AI 痕迹
- 35-44：良好，仍有改进空间
- 低于 35：需要重新修订
"""
)


# ============================================================
# 核心引擎类
# ============================================================

class HumanizerEngine:
    """Humanizer-zh 核心引擎：AI 痕迹审计 + 双阶段重写 + 50分制评分"""

    def __init__(self):
        self.system_prompt = get_prompt("humanizer_de_ai_audit", get_prompt("humanizer_system", HUMANIZER_SYSTEM_PROMPT_DEFAULT))

    async def humanize(self, text: str, style_preset: Optional[str] = None) -> Dict:
        """
        执行完整的去 AI 痕迹流程：
        1. 调用 LLM 进行双阶段审计重写
        2. 安全解析 JSON 输出
        3. 返回结构化结果（含评分、审计日志、重写文本）
        """
        logger.info(f"[Humanizer] 开始处理文本，长度={len(text)}字")

        # 构建用户 Prompt
        user_prompt = self._build_user_prompt(text, style_preset)

        # P2 JSON 输出壳解耦：确保后台结构化管线始终要求严格 JSON（即使技能正文兼顾日常对话）
        pipeline_system = (
            self.system_prompt
            + "\n\n【后台结构化调用要求】本次为结构化审计流水线调用，请严格只输出约定的 JSON 对象（含 score / total_score / audit_log / humanized_text），不要输出任何额外解释文字。"
        )
        try:
            # 调用 LLM
            llm_response = await call_llm(
                messages=[
                    {"role": "system", "content": pipeline_system},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.7,
                max_tokens=4000,
            )

            # 安全解析 JSON
            result = self._safe_parse_json(llm_response)

            # 校验并补全字段
            result = self._validate_and_fill(result, text)

            logger.info(f"[Humanizer] 处理完成，总分={result.get('total_score', 0)}")
            return result

        except Exception as e:
            logger.error(f"[Humanizer] LLM 调用或解析失败: {e}")
            # 返回降级结果，绝不抛 500
            return self._fallback_result(text, str(e))

    def _build_user_prompt(self, text: str, style_preset: Optional[str] = None) -> str:
        """构建用户 Prompt"""
        style_hint = ""
        if style_preset:
            style_map = {
                "novel": "这是一段小说正文，请保持叙事感和画面感，去除AI腔调。",
                "dialogue": "这是一段对话，请让对话更自然、更有潜台词和微表情。",
                "description": "这是一段场景描写，请用低维感官（触觉、温差、气味）替代空泛描述。",
                "outline": "这是一段大纲/设定，请去除过度工整的排比和空洞的抒情。",
            }
            style_hint = style_map.get(style_preset, "")

        prompt_parts = [
            "请对以下文本进行 AI 痕迹审计和人性化重写。",
            style_hint,
            "\n--- 待处理文本 ---\n",
            text,
            "\n---\n",
            "请严格按照系统指令中的 JSON 格式输出结果。",
        ]
        return "\n".join(filter(None, prompt_parts))

    def _safe_parse_json(self, text: str) -> Dict:
        """
        安全解析 LLM 返回的 JSON（v4.1 #32 统一六阶段管线）。
        委托 app.core.json_repair.safe_parse_json，保持方法名向后兼容。
        """
        result = safe_parse_json(text)
        if result is None:
            raise ValueError(f"无法解析 LLM 返回的 JSON，原始内容前200字: {text[:200]}")
        return result

    def _validate_and_fill(self, result: Dict, original_text: str) -> Dict:
        """校验结果结构，补全缺失字段"""
        # 确保 score 结构完整
        if "score" not in result or not isinstance(result["score"], dict):
            result["score"] = {}
        for key in ["conciseness", "flow", "directness", "rhythm", "trust"]:
            if key not in result["score"]:
                result["score"][key] = 5
            else:
                # 确保是 0-10 的整数
                try:
                    val = int(result["score"][key])
                    result["score"][key] = max(0, min(10, val))
                except (ValueError, TypeError):
                    result["score"][key] = 5

        # 计算总分
        result["total_score"] = sum(result["score"].values())

        # 确保 audit_log 是列表
        if "audit_log" not in result or not isinstance(result["audit_log"], list):
            result["audit_log"] = []

        # 确保 humanized_text 存在
        if "humanized_text" not in result or not result["humanized_text"]:
            result["humanized_text"] = original_text

        return result

    def _fallback_result(self, text: str, error_msg: str) -> Dict:
        """
        降级结果：当 LLM 调用或 JSON 解析完全失败时返回。
        保证前端永远能收到合法 JSON，不会 500。
        """
        logger.warning(f"[Humanizer] 使用降级结果，错误: {error_msg}")
        return {
            "score": {
                "conciseness": 5,
                "flow": 5,
                "directness": 5,
                "rhythm": 5,
                "trust": 5,
            },
            "total_score": 25,
            "audit_log": [
                {
                    "pattern": "系统降级",
                    "raw": "（处理过程中出现技术问题）",
                    "fixed": "（请稍后重试）",
                    "reason": f"后端处理异常: {error_msg[:100]}",
                }
            ],
            "humanized_text": text,
            "_fallback": True,
            "_error": error_msg,
        }


# ============================================================
# 便捷函数（模块级 API）
# ============================================================

_engine: Optional[HumanizerEngine] = None


def get_humanizer_engine() -> HumanizerEngine:
    """获取单例引擎实例"""
    global _engine
    if _engine is None:
        _engine = HumanizerEngine()
    return _engine


async def humanize_text(text: str, style_preset: Optional[str] = None) -> Dict:
    """
    便捷函数：对文本进行去 AI 痕迹处理
    """
    engine = get_humanizer_engine()
    return await engine.humanize(text, style_preset)


# ============================================================
# 风格锚点提取器
# ============================================================

_XIANXIA_KEYWORDS = {"拂袖", "苍穹", "造化", "凛然", "仙途", "道心", "丹田", "剑意", "灵气", "飞升"}
_SCIFI_KEYWORDS = {"量子", "阶级", "脑机", "赛博", "数据流", "算法", "义体", "矩阵", "网络空间", "基因编辑"}


class StyleDrivenHumanizer:
    """风格锚点提取器：从周围文本中提取风格特征，用于约束重写后的风格一致性。"""

    def __init__(self, llm_helper, narrative_terms_service):
        self.llm_helper = llm_helper
        self.narrative_terms_service = narrative_terms_service

    def extract_style_anchors(self, surrounding_text: str, novel_id: str) -> dict:
        """
        从上下文文本中提取风格锚点：
        - 平均句长
        - 逗句比
        - 文笔色彩（仙侠/科幻/白话）
        - 受保护术语
        """
        anchors: dict = {}

        # 空文本安全默认值
        if not surrounding_text:
            anchors["avg_sentence_len"] = 0
            anchors["comma_period_ratio"] = 0
            anchors["detected_style"] = "白话纪实"
            anchors["protected_terms"] = self._get_protected_terms(novel_id)
            return anchors

        # 1. 按句号分割计算平均句长
        sentences = [s.strip() for s in re.split(r'[。！？]', surrounding_text) if s.strip()]
        if sentences:
            anchors["avg_sentence_len"] = sum(len(s) for s in sentences) / len(sentences)
        else:
            anchors["avg_sentence_len"] = 0

        # 2. 逗句比：逗号数/句号数
        comma_count = surrounding_text.count("，") + surrounding_text.count(",")
        period_count = surrounding_text.count("。") + surrounding_text.count("！") + surrounding_text.count("？")
        anchors["comma_period_ratio"] = comma_count / period_count if period_count > 0 else 0

        # 3. 文笔色彩检测（关键词规则匹配）
        anchors["detected_style"] = self._detect_writing_style(surrounding_text)

        # 4. 受保护术语
        anchors["protected_terms"] = self._get_protected_terms(novel_id)

        return anchors

    def _detect_writing_style(self, text: str) -> str:
        """关键词规则匹配检测文笔色彩"""
        xianxia_hits = sum(1 for kw in _XIANXIA_KEYWORDS if kw in text)
        scifi_hits = sum(1 for kw in _SCIFI_KEYWORDS if kw in text)

        if xianxia_hits > 0 and xianxia_hits >= scifi_hits:
            return "仙侠/东方玄幻"
        if scifi_hits > 0:
            return "硬核科幻/社会派克苏鲁"
        return "白话纪实"

    def _get_protected_terms(self, novel_id: str) -> list:
        """从 narrative_terms_service 查询受保护术语"""
        try:
            terms = self.narrative_terms_service.get_terms_by_novel(novel_id)
            return [t.name for t in terms]
        except Exception as e:
            logger.warning(f"[StyleDrivenHumanizer] 获取术语列表失败: {e}")
            return []

    async def humanize_with_style_retention(
        self, raw_text: str, novel_id: str, surrounding_text: str = ""
    ) -> dict:
        """
        风格锚点约束的去 AI 痕迹重写。

        流程：
        1. 检测 24 类 AI 痕迹模式
        2. 若无 AI 痕迹，返回原文
        3. 提取风格锚点
        4. 构建包含四个锚点约束的 Prompt
        5. 调用 LLM 重写（temperature=0.45）
        6. 返回重写结果

        Returns:
            {
                "humanized_text": str,
                "patterns_found": list,
                "style_anchors": dict,
                "changed": bool
            }
        """
        patterns = detect_24_ai_patterns(raw_text)

        if not patterns:
            return {
                "humanized_text": raw_text,
                "patterns_found": [],
                "style_anchors": {},
                "changed": False,
            }

        anchors = self.extract_style_anchors(surrounding_text or raw_text, novel_id)

        prompt = self._build_style_retention_prompt(raw_text, patterns, anchors)

        try:
            llm_response = await self.llm_helper.call_llm(
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": raw_text},
                ],
                temperature=0.45,
                novel_id=novel_id,
            )
        except Exception as e:
            logger.error(f"[StyleDrivenHumanizer] LLM 调用失败: {e}")
            return {
                "humanized_text": raw_text,
                "patterns_found": patterns,
                "style_anchors": anchors,
                "changed": False,
            }

        humanized = llm_response.strip() if llm_response else raw_text

        return {
            "humanized_text": humanized,
            "patterns_found": patterns,
            "style_anchors": anchors,
            "changed": humanized != raw_text,
        }

    def _build_style_retention_prompt(
        self, raw_text: str, patterns: list, anchors: dict
    ) -> str:
        """构建包含四个锚点约束的重写 Prompt"""
        pattern_summary = "\n".join(
            f"- [{p['pattern_class']}] {p['slop_text']}" for p in patterns
        )

        style_color = anchors.get("detected_style", "白话纪实")
        avg_len = anchors.get("avg_sentence_len", 0)
        comma_ratio = anchors.get("comma_period_ratio", 0)
        protected = anchors.get("protected_terms", [])
        protected_str = "、".join(protected) if protected else "无"

        return f"""你是一位资深中文小说编辑。请对以下文本进行精准去 AI 痕迹重写。

## AI 痕迹审计结果
检测到 {len(patterns)} 处 AI 痕迹：
{pattern_summary}

## 风格锚点约束（硬性要求，必须遵守）
1. **题材文笔色彩**：{style_color} — 必须使用该题材特有语汇
2. **平均句长**：约 {avg_len:.0f} 字/句 — 长短句节奏需符合原作者习惯
3. **逗句比**：{comma_ratio:.2f} — 句式结构倾向需保持一致
4. **受保护术语**：{protected_str} — 严禁修改、简化或替换

## 重写规则
- 仅针对被标记为 AI 痕迹的句子进行精准重构
- 不修改无问题的上下文
- 保持原文的整体叙事节奏和情感基调
- 输出纯文本，不要 JSON 格式，不要任何解释
"""
