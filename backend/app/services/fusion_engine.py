"""
多轨融合引擎 (Fusion Engine)

职责：接收来自多本书的微观基因 + 融合算子，通过 LLM 执行跨界重组，
生成增强版灵感种子（EnhancedSeedData）。

四种融合算子：
  - skin_swap（骨肉替换）：保留叙事骨架，替换世界观/皮肤
  - collision（冲突对撞）：两个对立人设/世界观碰撞产生新火花
  - inversion（合成反转）：将核心套路反转180度
  - cross_grafting（交叉嫁接）：从不同书提取不同维度基因拼接
"""

import json
import logging
import re
import uuid
from typing import Optional, List, Dict, Any

from app.core.llm_helper import call_llm
from app.models.inspiration import (
    FusionOperator,
    TropeTag,
    MicroNarrativeGenes,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# ===== 融合算子 System Prompt =====

FUSION_SYSTEM_PROMPT_DEFAULT = (
"""你是一位顶级的网文创意架构师，擅长将多部成功作品的叙事基因进行跨界重组，创造出既有市场验证基础又具备颠覆性创新的故事种子。

## 你的工作方式
1. 深入理解每本书的微观叙事基因（人设、对话、情绪、动作四个维度）
2. 根据指定的融合算子，执行精确的基因重组
3. 输出两个互补的"反套路灵感种子"方案
4. 每个方案必须包含：标题、核心概念、金手指设定

## 输出格式（严格 JSON）

```json
{
  "original_trope": "对来源作品核心套路的精准概括（50字内）",
  "subversion_seed_A": {
    "title": "方案A标题（8字以内，有冲击力）",
    "concept": "核心概念描述（100字内，说明如何反套路 + 融合逻辑）",
    "gold_finger": "金手指设定（80字内，具体、独特、有戏剧张力）"
  },
  "subversion_seed_B": {
    "title": "方案B标题（8字以内，与A形成互补/对立）",
    "concept": "核心概念描述（100字内，从另一个角度反套路）",
    "gold_finger": "金手指设定（80字内，与A差异化）"
  },
  "traceability": [
    {
      "book_name": "来源书名",
      "contribution": "具体贡献了哪个基因/元素"
    }
  ]
}
```

## 创作原则
1. 反套路不是简单否定，而是在读者期待的基础上制造"意料之外、情理之中"的惊喜
2. 融合必须有机——不能简单拼贴，要产生化学反应
3. 金手指必须具体可操作，不能是"强大的力量"这种空泛描述
4. 两个方案要有差异化——A偏保守创新，B偏激进颠覆"""
)
# ===== 四种算子的专用 User Prompt 模板 =====

OPERATOR_PROMPTS = {
    FusionOperator.SKIN_SWAP: """## 融合算子：骨肉替换 (Skin Swap)

**核心逻辑**：保留来源作品的叙事骨架和情绪节奏，但将世界观/时代/身份体系完全替换。

**操作步骤**：
1. 提取来源作品的核心叙事骨架（驱动-恐惧轴、情绪节奏、权力结构）
2. 将这些骨架移植到全新的世界观中
3. 确保新皮肤（设定）与旧骨架产生有趣的化学反应

**示例**：将《斗破苍穹》的"废柴逆袭+炼药升级"骨架，移植到赛博朋克世界——废柴少年在义体改造黑市中，用古老的"肉身炼药术"对抗全身义体化的精英。

**来源书籍基因**：
{source_genes}

**用户选中的微观标签**：
{selected_tags}

**反套路强度**：{intensity_desc}

请执行骨肉替换融合，输出 JSON。""",

    FusionOperator.COLLISION: """## 融合算子：冲突对撞 (Collision)

**核心逻辑**：将两个对立的人设/世界观/叙事模式强行碰撞，在冲突的裂缝中诞生全新故事。

**操作步骤**：
1. 识别来源书籍之间的核心对立点（如：孤狼 vs 团队流、理性 vs 感性）
2. 设计一个让这两种对立力量不得不同处一个舞台的情境
3. 对撞产生的张力就是故事的核心卖点

**示例**：将"冷血杀手"人设与"暖心奶爸"人设对撞——退役杀手被迫照顾邻居的孩子，用杀手技能解决育儿难题。

**来源书籍基因**：
{source_genes}

**用户选中的微观标签**：
{selected_tags}

**反套路强度**：{intensity_desc}

请执行冲突对撞融合，输出 JSON。""",

    FusionOperator.INVERSION: """## 融合算子：合成反转 (Inversion)

**核心逻辑**：将来源作品的核心套路进行180度反转——读者以为的"爽点"变成"痛点"，"金手指"变成"诅咒"。

**操作步骤**：
1. 识别来源作品最核心的套路模式（读者最期待什么？）
2. 将这个模式完全反转（期待变恐惧，爽点变痛点）
3. 在反转中找到新的戏剧张力和情感共鸣点

**示例**：传统"重生复仇"→反转为"重生后发现前世的'仇人'其实一直在保护自己"。传统"系统流"→反转为"系统是敌人安装的监控器，每次升级都在暴露位置"。

**来源书籍基因**：
{source_genes}

**用户选中的微观标签**：
{selected_tags}

**反套路强度**：{intensity_desc}

请执行合成反转融合，输出 JSON。""",

    FusionOperator.CROSS_GRAFTING: """## 融合算子：交叉嫁接 (Cross Grafting)

**核心逻辑**：从每本来源书中精确提取指定维度的基因，像基因工程一样拼接成一个全新物种。

**操作步骤**：
1. 从书A提取人设基因（如：驱动+恐惧）
2. 从书B提取情绪基因（如：剥夺感节奏+共情抓手）
3. 从书C提取动作/对话基因（如：高密度战斗+冷幽默台词）
4. 将这些不同来源的基因有机融合，确保内部自洽

**关键**：嫁接不是拼贴——需要找到基因之间的连接点，让新物种有统一的灵魂。

**来源书籍基因**：
{source_genes}

**用户选中的微观标签**：
{selected_tags}

**反套路强度**：{intensity_desc}

请执行交叉嫁接融合，输出 JSON。"""
}

# ===== 温控参数路由器（Trope Temperature Resolver） =====

def resolve_trope_temperature(t_val: float) -> dict:
    """
    温控参数路由器：1% 级的连续参数转换。

    将前端反套路强度 T (0.0~1.0) 平滑映射为 LLM 物理采样参数 + 语义说明书：
      - temperature:       0.25 + 0.70*T  (范围 0.25 ~ 0.95)
      - top_p:             0.70 + 0.30*T  (范围 0.70 ~ 1.00)
      - frequency_penalty: 0.00 + 0.30*T  (范围 0.00 ~ 0.30)

    语义说明书注入 Prompt 的 {intensity_desc} 槽位，让模型从底层逻辑
    理解 1% 微调的物理含义。

    Returns:
        {"llm_params": {temperature, top_p, frequency_penalty},
         "prompt_variable": str}
    """
    t_val = max(0.0, min(1.0, t_val))

    # 1. 物理参数计算（平滑换算公式）
    llm_temp = round(0.25 + (0.70 * t_val), 2)
    llm_top_p = round(0.70 + (0.30 * t_val), 2)
    freq_penalty = round(0.0 + (0.30 * t_val), 2)

    # 防止与 llm_helper 默认值哨兵（0.7/0.9）碰撞触发自动调参，
    # 否则用户显式传入的参数会被静默覆盖，破坏 1% 微调的连续性
    if llm_temp == 0.7:
        llm_temp = 0.71
    if llm_top_p == 0.9:
        llm_top_p = 0.91

    # 2. 语义说明书注入（对齐 Prompt 中的 {intensity_desc} 变量）
    semantic_explanation = (
        f"当前创作混沌度 (Trope Deviation Temperature) = {t_val:.2f}。 "
        f"当该值偏低时（≤0.3），你必须保持因果链硬度极高、剧情逻辑极稳； "
        f"当该值适中时（0.3 < 值 ≤ 0.7），在保持大众可读性的大盘下执行微小的反套路反转； "
        f"当该值偏高时（>0.7），强制执行硬因果颠覆，砸碎一切传统网文套路，并必须在第三模块配置规则自愈解药。"
    )

    return {
        "llm_params": {
            "temperature": llm_temp,
            "top_p": llm_top_p,
            "frequency_penalty": freq_penalty,
        },
        "prompt_variable": semantic_explanation,
    }


def _get_fusion_system_prompt() -> str:
    """加载融合系统提示词（优先使用自定义配置）"""
    try:
        from app.core.llm_helper import load_model_config
        config = load_model_config()
        custom = config.get("fusionPrompt", "")
        if custom and custom.strip():
            return custom
    except Exception as exc:
        logger.debug("[fusion_engine] Suppressed: %s", exc)
    return get_prompt("fusion_system", FUSION_SYSTEM_PROMPT_DEFAULT)


class FusionEngine:
    """多轨融合引擎"""

    async def fuse(
        self,
        source_books: List[Dict[str, Any]],
        source_genes: Dict[str, MicroNarrativeGenes],
        selected_tags: List[TropeTag],
        operator: FusionOperator,
        anti_trope_intensity: float,
        category: str = "",
    ) -> Dict[str, Any]:
        """
        执行融合

        Args:
            source_books: 来源书籍信息列表
            source_genes: 每本书的解构基因 {book_id: genes}
            selected_tags: 用户选中的微观标签
            operator: 融合算子
            anti_trope_intensity: 反套路强度 0.0~1.0
            category: 分类（用于可追溯性）

        Returns:
            dict: EnhancedSeedData 格式的字典
        """
        # 1. 构建来源基因摘要
        source_genes_text = self._build_source_genes_text(source_books, source_genes)

        # 2. 构建选中标签摘要
        selected_tags_text = self._build_selected_tags_text(selected_tags)

        # 3. 温控参数路由：T (0.0~1.0) → 物理采样参数 + 语义说明书
        trope_temp = resolve_trope_temperature(anti_trope_intensity)
        llm_params = trope_temp["llm_params"]

        # 4. 获取算子专用 Prompt（语义说明书注入 {intensity_desc} 槽位）
        operator_template = OPERATOR_PROMPTS.get(operator, OPERATOR_PROMPTS[FusionOperator.SKIN_SWAP])
        user_prompt = operator_template.format(
            source_genes=source_genes_text,
            selected_tags=selected_tags_text,
            intensity_desc=trope_temp["prompt_variable"],
        )

        # 5. 调用 LLM（物理参数由温控路由器动态驱动）
        logger.info(
            f"[FusionEngine] 开始融合: operator={operator.value}, "
            f"books={len(source_books)}, T={anti_trope_intensity}, "
            f"llm_params={llm_params}"
        )

        try:
            raw_response = await call_llm(
                messages=[
                    {"role": "system", "content": _get_fusion_system_prompt()},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=llm_params["temperature"],
                top_p=llm_params["top_p"],
                frequency_penalty=llm_params["frequency_penalty"],
                max_tokens=4096,
                feature_domain="market_radar",
            )

            # 6. 解析响应
            seed_data = self._parse_response(raw_response, source_books, operator, selected_tags, anti_trope_intensity)
            logger.info(f"[FusionEngine] 融合完成: operator={operator.value}")
            return seed_data

        except Exception as e:
            logger.error(f"[FusionEngine] 融合失败: {e}")
            return self._fallback_seed(source_books, operator, selected_tags, anti_trope_intensity)

    def _build_source_genes_text(
        self, source_books: List[Dict[str, Any]], source_genes: Dict[str, MicroNarrativeGenes]
    ) -> str:
        """构建来源书籍基因摘要文本"""
        lines = []
        for book in source_books:
            book_id = book.get("book_id", "")
            name = book.get("name", "未知")
            author = book.get("author", "未知")
            category = book.get("category", "未知")

            lines.append(f"### 《{name}》 by {author} [{category}]")

            genes = source_genes.get(book_id)
            if genes:
                lines.append(f"- 人设驱动: {genes.persona.drive_and_fear}")
                lines.append(f"- 人设面具: {genes.persona.mask_and_contradiction}")
                lines.append(f"- 道德带宽: {genes.persona.moral_bandwidth}")
                lines.append(f"- 对话权力: {genes.dialogue.power_dynamic}")
                lines.append(f"- 潜台词: {genes.dialogue.subtext_density}")
                lines.append(f"- 语调: {genes.dialogue.tone_token}")
                lines.append(f"- 剥夺节奏: {genes.emotion.deprivation_pace}")
                lines.append(f"- 情绪触发: {genes.emotion.climax_trigger}")
                lines.append(f"- 共情抓手: {genes.emotion.empathy_hook}")
                lines.append(f"- 动作密度: {genes.action.action_density}")
                lines.append(f"- 物理硬度: {genes.action.physics_hardness}")

                if genes.trope_tags:
                    tag_strs = [f"{t.label}({t.dimension})" for t in genes.trope_tags[:5]]
                    lines.append(f"- 核心标签: {', '.join(tag_strs)}")
            else:
                lines.append("- （未解构，仅使用书籍元信息）")

            lines.append("")

        return "\n".join(lines)

    def _build_selected_tags_text(self, selected_tags: List[TropeTag]) -> str:
        """构建选中标签摘要"""
        if not selected_tags:
            return "（用户未选择特定标签，请自由提取）"

        lines = []
        # 按维度分组
        by_dimension: Dict[str, List[TropeTag]] = {}
        for tag in selected_tags:
            dim = tag.dimension
            if dim not in by_dimension:
                by_dimension[dim] = []
            by_dimension[dim].append(tag)

        dim_names = {
            "persona": "人设维度",
            "dialogue": "对话维度",
            "emotion": "情绪维度",
            "action": "动作维度",
        }

        for dim, tags in by_dimension.items():
            lines.append(f"**{dim_names.get(dim, dim)}**:")
            for tag in tags:
                weight_bar = "●" * int(tag.weight * 5) + "○" * (5 - int(tag.weight * 5))
                lines.append(f"  - [{weight_bar}] {tag.label}: {tag.description}")
            lines.append("")

        return "\n".join(lines)

    def _parse_response(
        self,
        raw: str,
        source_books: List[Dict[str, Any]],
        operator: FusionOperator,
        selected_tags: List[TropeTag],
        anti_trope_intensity: float,
    ) -> Dict[str, Any]:
        """解析 LLM 响应为 EnhancedSeedData"""
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            json_match = re.search(r"\{[\s\S]*\}", cleaned)
            if json_match:
                try:
                    data = json.loads(json_match.group())
                except json.JSONDecodeError:
                    logger.warning("[FusionEngine] JSON 解析失败，使用降级结果")
                    return self._fallback_seed(source_books, operator, selected_tags, anti_trope_intensity)
            else:
                return self._fallback_seed(source_books, operator, selected_tags, anti_trope_intensity)

        # 构建可追溯性
        traceability = []
        for item in data.get("traceability", []):
            book_name = item.get("book_name", "")
            # 尝试匹配 book_id
            book_id = ""
            for book in source_books:
                if book.get("name") == book_name or book_name in book.get("name", ""):
                    book_id = book.get("book_id", "")
                    break
            traceability.append({
                "book_name": book_name,
                "book_id": book_id,
                "contribution": item.get("contribution", ""),
            })

        # 如果 LLM 没有返回 traceability，自动填充
        if not traceability:
            for book in source_books:
                traceability.append({
                    "book_name": book.get("name", ""),
                    "book_id": book.get("book_id", ""),
                    "contribution": "融合素材来源",
                })

        return {
            "original_trope": data.get("original_trope", "经典网文套路融合"),
            "subversion_seed_A": data.get("subversion_seed_A", {
                "title": "融合方案A",
                "concept": "生成失败，请重试",
                "gold_finger": "—",
            }),
            "subversion_seed_B": data.get("subversion_seed_B", {
                "title": "融合方案B",
                "concept": "生成失败，请重试",
                "gold_finger": "—",
            }),
            "fusion_recipe": {
                "source_books": [
                    {"name": b.get("name", ""), "author": b.get("author", ""), "category": b.get("category", "")}
                    for b in source_books
                ],
                "operator": operator.value,
                "selected_genes": [t.model_dump() for t in selected_tags],
                "anti_trope_intensity": anti_trope_intensity,
            },
            "traceability": traceability,
        }

    def _fallback_seed(
        self,
        source_books: List[Dict[str, Any]],
        operator: FusionOperator,
        selected_tags: List[TropeTag],
        anti_trope_intensity: float,
    ) -> Dict[str, Any]:
        """LLM 调用失败时的降级种子"""
        operator_names = {
            FusionOperator.SKIN_SWAP: "骨肉替换",
            FusionOperator.COLLISION: "冲突对撞",
            FusionOperator.INVERSION: "合成反转",
            FusionOperator.CROSS_GRAFTING: "交叉嫁接",
        }
        op_name = operator_names.get(operator, "未知")

        book_names = "、".join([f"《{b.get('name', '')}》" for b in source_books[:3]])
        tag_labels = "、".join([t.label for t in selected_tags[:5]])

        return {
            "original_trope": f"基于{book_names}的{op_name}融合",
            "subversion_seed_A": {
                "title": f"{op_name}·破局者",
                "concept": f"将{tag_labels or '经典元素'}进行{op_name}处理，在保留核心爽感的同时颠覆读者预期。",
                "gold_finger": "融合引擎降级模式——请检查 LLM 连接后重试获取完整方案",
            },
            "subversion_seed_B": {
                "title": f"{op_name}·逆流者",
                "concept": f"从反方向切入，将{op_name}的颠覆性推向极致，创造全新的叙事可能性。",
                "gold_finger": "融合引擎降级模式——请检查 LLM 连接后重试获取完整方案",
            },
            "fusion_recipe": {
                "source_books": [
                    {"name": b.get("name", ""), "author": b.get("author", ""), "category": b.get("category", "")}
                    for b in source_books
                ],
                "operator": operator.value,
                "selected_genes": [t.model_dump() for t in selected_tags],
                "anti_trope_intensity": anti_trope_intensity,
            },
            "traceability": [
                {
                    "book_name": b.get("name", ""),
                    "book_id": b.get("book_id", ""),
                    "contribution": "融合素材来源",
                }
                for b in source_books
            ],
        }


# ===== Phase 5: LLM 深度压力测试 =====

STRESS_TEST_SYSTEM_PROMPT_DEFAULT = (
"""你是一位严苛的网文逻辑审计师。你的任务是对灵感种子方案进行深度压力测试，找出所有逻辑漏洞和市场风险。

## 五维分析框架

1. **逻辑自洽性** — 世界观设定是否内部矛盾？人物动机与行为是否一致？因果链是否成立？
2. **金手指可行性** — 金手指是否具体可操作？是否有明确的限制和代价？是否会产生"无敌流"无聊感？
3. **反套路可信度** — 反转是否在"意料之外、情理之中"？读者能否接受这个反转？还是纯粹为反而反？
4. **市场差异化** — 与现有同类作品相比，差异化是否足够？能否在榜单中脱颖而出？
5. **叙事可持续性** — 这个设定能否支撑100章以上的连载？后续剧情展开空间是否充足？

## 输出格式（严格 JSON）

```json
{
  "dimension_scores": {
    "logic_consistency": { "score": 0-100, "analysis": "一句话分析" },
    "gold_finger_viability": { "score": 0-100, "analysis": "一句话分析" },
    "anti_trope_credibility": { "score": 0-100, "analysis": "一句话分析" },
    "market_differentiation": { "score": 0-100, "analysis": "一句话分析" },
    "narrative_sustainability": { "score": 0-100, "analysis": "一句话分析" }
  },
  "risk_points": [
    "具体风险点描述（指出哪个方案、什么维度的什么问题）"
  ],
  "patching_suggestions": [
    "针对每个风险点的具体修复建议（可操作的，不是空泛的）"
  ],
  "overall_verdict": "一句话总结评价"
}
```

## 审计原则
1. 严格但公正——不是找茬，而是帮助创作者完善方案
2. 每个风险点必须对应至少一个修复建议
3. 修复建议必须具体可操作（如"将金手指的冷却时间设为7天"而非"完善金手指设定"）
4. 评分标准：80+ 优秀，60-79 合格，40-59 需改进，<40 严重缺陷"""
)
STRESS_TEST_USER_TEMPLATE = """请对以下灵感种子方案执行五维深度压力测试：

## 原始套路
{original_trope}

## 方案A：{seed_a_title}
- 核心概念：{seed_a_concept}
- 金手指：{seed_a_gold_finger}

## 方案B：{seed_b_title}
- 核心概念：{seed_b_concept}
- 金手指：{seed_b_gold_finger}

## 融合信息
- 融合算子：{operator}
- 反套路强度：{intensity}
- 来源书籍：{source_books}

请输出五维分析 JSON。"""

# 算子中文名映射
_OPERATOR_NAMESS = {
    "skin_swap": "骨肉替换",
    "collision": "冲突对撞",
    "inversion": "合成反转",
    "cross_grafting": "交叉嫁接",
}


async def run_stress_test(seed_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    对生成的灵感种子执行深度压力测试（Phase 5）

    流程：
    1. 规则快检（过滤明显的空值/格式问题）
    2. LLM 五维深度分析（逻辑自洽/金手指/反套路/差异化/可持续性）
    3. 合并结果返回
    """
    seed_a = seed_data.get("subversion_seed_A", {})
    seed_b = seed_data.get("subversion_seed_B", {})

    # ===== Step 1: 规则快检 =====
    risk_points = []
    suggestions = []
    has_degradation = False  # 是否触发了降级标记

    # 检查：金手指不能为空
    for label, seed in [("A", seed_a), ("B", seed_b)]:
        gf = seed.get("gold_finger", "")
        if not gf or gf == "—" or len(gf) < 10:
            risk_points.append(f"方案{label}的金手指设定过于空泛（可能是融合引擎降级模式）")
            suggestions.append(f"请重新执行融合，或手动为方案{label}设计具体金手指")
            has_degradation = True

    # 检查：核心概念不能太短
    for label, seed in [("A", seed_a), ("B", seed_b)]:
        concept = seed.get("concept", "")
        if len(concept) < 20:
            risk_points.append(f"方案{label}的核心概念描述不足")
            suggestions.append(f"请丰富方案{label}的核心概念")
            has_degradation = True

    # 如果降级模式，跳过 LLM 调用（无意义）
    if has_degradation:
        return {
            "passed": False,
            "risk_points": risk_points,
            "patching_suggestions": suggestions,
            "dimension_scores": {},
            "overall_verdict": "融合引擎降级模式，压力测试跳过。请检查 LLM 连接后重新融合。",
            "skipped": True,
        }

    # ===== Step 2: LLM 五维深度分析 =====
    fusion_recipe = seed_data.get("fusion_recipe", {})
    operator_val = fusion_recipe.get("operator", "unknown")
    intensity = fusion_recipe.get("anti_trope_intensity", 0.5)
    source_books_list = fusion_recipe.get("source_books", [])
    source_names = "、".join([f"《{b.get('name', '')}》" for b in source_books_list[:3]])

    user_prompt = STRESS_TEST_USER_TEMPLATE.format(
        original_trope=seed_data.get("original_trope", "未知套路"),
        seed_a_title=seed_a.get("title", "方案A"),
        seed_a_concept=seed_a.get("concept", ""),
        seed_a_gold_finger=seed_a.get("gold_finger", ""),
        seed_b_title=seed_b.get("title", "方案B"),
        seed_b_concept=seed_b.get("concept", ""),
        seed_b_gold_finger=seed_b.get("gold_finger", ""),
        operator=_OPERATOR_NAMESS.get(operator_val, operator_val),
        intensity=f"{intensity:.0%}",
        source_books=source_names or "无",
    )

    try:
        raw_response = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("stress_test_system", STRESS_TEST_SYSTEM_PROMPT_DEFAULT)},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,  # 低温度，精确分析
            max_tokens=2048,
            feature_domain="market_radar",
        )

        llm_result = _parse_stress_test_response(raw_response)

        # 合并规则检查和 LLM 分析的风险点
        all_risks = risk_points + llm_result.get("risk_points", [])
        all_suggestions = suggestions + llm_result.get("patching_suggestions", [])

        # 综合判定：平均分 >= 60 且无严重缺陷（< 40）视为通过
        dim_scores = llm_result.get("dimension_scores", {})
        scores = [v.get("score", 50) for v in dim_scores.values() if isinstance(v, dict)]
        avg_score = sum(scores) / len(scores) if scores else 50
        has_critical = any(s < 40 for s in scores)
        passed = avg_score >= 60 and not has_critical

        return {
            "passed": passed,
            "risk_points": all_risks,
            "patching_suggestions": all_suggestions,
            "dimension_scores": dim_scores,
            "overall_verdict": llm_result.get("overall_verdict", f"平均分 {avg_score:.0f}，{'通过' if passed else '未通过'}"),
            "average_score": round(avg_score, 1),
            "skipped": False,
        }

    except Exception as e:
        logger.error(f"[StressTest] LLM 压力测试失败: {e}")
        # LLM 失败时降级为规则检查结果
        return {
            "passed": len(risk_points) == 0,
            "risk_points": risk_points,
            "patching_suggestions": suggestions,
            "dimension_scores": {},
            "overall_verdict": f"LLM 压力测试调用失败（{str(e)[:50]}），已降级为规则检查",
            "skipped": True,
        }


def _parse_stress_test_response(raw: str) -> Dict[str, Any]:
    """解析 LLM 压力测试响应"""
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        data = json.loads(cleaned)
        return data
    except json.JSONDecodeError:
        json_match = re.search(r"\{[\s\S]*\}", cleaned)
        if json_match:
            try:
                return json.loads(json_match.group())
            except json.JSONDecodeError as exc:
                logger.debug("[fusion_engine] Suppressed: %s", exc)

    logger.warning("[StressTest] JSON 解析失败，返回空结果")
    return {
        "dimension_scores": {},
        "risk_points": ["压力测试结果解析失败"],
        "patching_suggestions": ["请重新执行融合以获取完整压力测试"],
        "overall_verdict": "解析失败",
    }


async def adaptive_fuse(
    fusion_engine: "FusionEngine",
    source_books: List[Dict[str, Any]],
    source_genes: Dict[str, MicroNarrativeGenes],
    selected_tags: List[TropeTag],
    operator: FusionOperator,
    anti_trope_intensity: float,
    category: str = "",
    max_retries: int = 2,
) -> Dict[str, Any]:
    """
    自适应融合：融合 → 压力测试 → 不通过则自动调整重试

    自适应策略：
    - 第1次重试：降低反套路强度 20%
    - 第2次重试：切换为更保守的算子（如有）

    Returns:
        dict 包含 seed_data + stress_test_result + 自适应元信息
    """
    current_intensity = anti_trope_intensity
    current_operator = operator
    attempt = 0
    history = []

    # 算子保守化降级路径
    operator_fallback = {
        FusionOperator.INVERSION: FusionOperator.COLLISION,
        FusionOperator.COLLISION: FusionOperator.SKIN_SWAP,
        FusionOperator.CROSS_GRAFTING: FusionOperator.SKIN_SWAP,
        FusionOperator.SKIN_SWAP: FusionOperator.SKIN_SWAP,  # 已最保守
    }

    while attempt <= max_retries:
        attempt += 1

        # 执行融合
        seed_data = await fusion_engine.fuse(
            source_books=source_books,
            source_genes=source_genes,
            selected_tags=selected_tags,
            operator=current_operator,
            anti_trope_intensity=current_intensity,
            category=category,
        )

        # 执行压力测试
        stress_result = await run_stress_test(seed_data)

        history.append({
            "attempt": attempt,
            "operator": current_operator.value,
            "intensity": round(current_intensity, 2),
            "passed": stress_result.get("passed", False),
            "average_score": stress_result.get("average_score", 0),
        })

        if stress_result.get("passed", False):
            # 通过测试
            seed_data["stress_test_result"] = stress_result
            seed_data["adaptive_meta"] = {
                "total_attempts": attempt,
                "history": history,
                "final_operator": current_operator.value,
                "final_intensity": round(current_intensity, 2),
            }
            return seed_data

        if attempt > max_retries:
            # 达到最大重试次数，返回最后一次结果
            seed_data["stress_test_result"] = stress_result
            seed_data["adaptive_meta"] = {
                "total_attempts": attempt,
                "history": history,
                "final_operator": current_operator.value,
                "final_intensity": round(current_intensity, 2),
                "exhausted": True,
            }
            return seed_data

        # 自适应调整
        if attempt == 1:
            # 第1次重试：降低强度 20%
            current_intensity = max(0.1, current_intensity - 0.2)
            logger.info(f"[AdaptiveFuse] 压力测试未通过，降低强度至 {current_intensity:.2f} 重试")
        elif attempt == 2:
            # 第2次重试：切换更保守算子 + 再降强度
            current_operator = operator_fallback.get(current_operator, FusionOperator.SKIN_SWAP)
            current_intensity = max(0.1, current_intensity - 0.15)
            logger.info(f"[AdaptiveFuse] 再次未通过，切换算子为 {current_operator.value}，强度 {current_intensity:.2f}")


# ===== 单例 =====

_engine: Optional[FusionEngine] = None


def get_fusion_engine() -> FusionEngine:
    """获取融合引擎单例"""
    global _engine
    if _engine is None:
        _engine = FusionEngine()
    return _engine
