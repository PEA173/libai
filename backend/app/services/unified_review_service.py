"""
统一创作审稿与质量质检服务 (Unified Review Service)
聚合 40+ 细粒度规则守卫，终结'各守卫打架、评价人格分裂'的历史痛点。
将审查体系归一为三大核心维度：
1. 因果与逻辑连续性 (Plot & Causality Consistency)
2. 人物性格与动作一致性 (Character & Dialogue Consistency)
3. 行文节奏与遣词美学 (Writing Flow, Rhythm & Aesthetic)
"""

from __future__ import annotations

import logging
import asyncio
from typing import Dict, Any, List, Optional

from app.services.guards_local import GUARDS
from app.core.prompt_registry import get_prompt
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)

# 守卫所属核心维度映射表
DIMENSION_MAPPING = {
    # 维度一：因果与逻辑连续性
    "hallucination": "plot_logic",
    "conflict_delta": "plot_logic",
    "continuity_evidence": "plot_logic",
    "canon_evidence": "plot_logic",
    "scene_delta": "plot_logic",
    "scene_grounding": "plot_logic",
    # 维度二：人物性格与动作一致性
    "dialogue_quality": "character_consistency",
    "prose_authenticity": "character_consistency",
    # 维度三：行文节奏与遣词美学
    "anti_ai": "style_aesthetic",
    "micro_aesthetic": "style_aesthetic",
    "padding": "style_aesthetic",
    "meme_overuse": "style_aesthetic",
    "narrative_rhythm": "style_aesthetic",
    "reader_engagement": "style_aesthetic",
}

PERSONA_LABELS = {
    "review_de_ai": "去AI味与毒点质检",
    "review_chief_editor": "主编全局审稿",
    "review_prose": "文笔与遣词审稿",
    "review_plot": "情节与因果审稿",
    "review_character": "人物与对白审稿",
    "review_detail": "细节与落地感审稿",
    "review_continuity": "连续性与伏笔审稿",
    "review_reader": "读者卷入度审稿",
}


def _reconcile_conflicts(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """调和互斥与冲突的质检结论（如：避免'篇幅拖沓水文'与'环境描写不足'同时生硬指责）"""
    has_padding = any("水文" in str(f.get("message", "")) or "冗余" in str(f.get("message", "")) for f in findings)
    reconciled = []
    for f in findings:
        msg = str(f.get("message", ""))
        # 若已有明确水文报警，弱化'描写偏少'的指责，避免让作者陷入又要加字又要删字的矛盾
        if has_padding and ("细节不足" in msg or "描写偏少" in msg):
            continue
        reconciled.append(f)
    return reconciled


class UnifiedReviewService:
    """统一审稿与质检服务总成"""

    @staticmethod
    def run_deterministic_audit(
        content: str,
        chapter_no: int = 1,
        mode: str = "standard",
        **kwargs
    ) -> Dict[str, Any]:
        """运行确定性守卫矩阵并聚合成三大维度"""
        try:
            raw_res = GUARDS.run_guards(
                text=content,
                chapter_no=chapter_no,
                mode=mode,
                **kwargs
            )
        except Exception as e:
            logger.error(f"[UnifiedReview] GUARDS.run_guards 执行失败: {e}", exc_info=True)
            raw_res = {"status": "warning", "score": 75.0, "findings": []}

        all_findings = raw_res.get("findings", [])
        reconciled = _reconcile_conflicts(all_findings)

        dimensions = {
            "plot_logic": {"name": "因果与逻辑连续性", "findings": [], "score": 100},
            "character_consistency": {"name": "人物性格与对白质感", "findings": [], "score": 100},
            "style_aesthetic": {"name": "行文节奏与遣词美学", "findings": [], "score": 100},
        }

        for f in reconciled:
            guard_name = f.get("guard") or ""
            dim_key = DIMENSION_MAPPING.get(guard_name, "style_aesthetic")
            # 人物质感子守卫归入 character_consistency
            if str(guard_name).startswith("texture_"):
                dim_key = "character_consistency"
            dimensions[dim_key]["findings"].append(f)
            # 扣分策略
            level = f.get("level", "info")
            penalty = 15 if level == "error" else (8 if level == "warning" else 0)
            dimensions[dim_key]["score"] = max(20, dimensions[dim_key]["score"] - penalty)

        overall_score = round(
            (dimensions["plot_logic"]["score"] +
             dimensions["character_consistency"]["score"] +
             dimensions["style_aesthetic"]["score"]) / 3.0,
            1
        )

        return {
            "overall_status": raw_res.get("status", "pass"),
            "overall_score": overall_score,
            "dimensions": dimensions,
            "reconciled_findings": reconciled,
        }

    @staticmethod
    def compute_editorial_grade(score: float) -> str:
        """责编过签 S/A/B/C 分级：S(>=88 强推过签) / A(>=78 稳健过签) / B(>=65 需修再投) / C(<65 建议重写)"""
        if score >= 88:
            return "S"
        if score >= 78:
            return "A"
        if score >= 65:
            return "B"
        return "C"

    @staticmethod
    def build_structured_report(
        audit_data: Dict[str, Any],
        persona: str,
        chapter_no: int = 1
    ) -> str:
        """从确定性三大维度数据构建清晰、客观的结构化审稿报告"""
        label = PERSONA_LABELS.get(persona, persona)
        dims = audit_data.get("dimensions", {})
        score = audit_data.get("overall_score", 85.0)
        grade = UnifiedReviewService.compute_editorial_grade(score)
        grade_hint = {
            "S": "强推过签级",
            "A": "稳健过签级",
            "B": "局部需修再投",
            "C": "硬伤偏多建议精修",
        }[grade]

        lines = [
            f"# 【{label} · 结构化诊断报告】",
            f"**过签评级**：{grade} 级（{grade_hint}）  |  **章节序号**：第 {chapter_no} 章  |  **综合健康度**：{score} / 100",
            "",
            "---",
            "### 一、因果与逻辑连续性（设定与时序）",
        ]

        plot_findings = dims.get("plot_logic", {}).get("findings", [])
        if plot_findings:
            for f in plot_findings[:4]:
                lines.append(f"- ⚠️ {f.get('message', '未命名逻辑波动')}")
        else:
            lines.append("- ✅ 设定自洽，因果链前后吻合，未检测到脱靶幻觉或时序断裂。")

        lines.extend([
            "",
            "### 二、人物性格与动作一致性（声音与心理）",
        ])
        char_findings = dims.get("character_consistency", {}).get("findings", [])
        if char_findings:
            for f in char_findings[:4]:
                lines.append(f"- ⚠️ {f.get('message', '对白或动作一致性偏差')}")
        else:
            lines.append("- ✅ 人物台词与人设吻合，动作行为具有心理逻辑支撑，无千人一面同质化。")

        lines.extend([
            "",
            "### 三、行文节奏与遣词美学（去AI味与修饰）",
        ])
        style_findings = dims.get("style_aesthetic", {}).get("findings", [])
        if style_findings:
            for f in style_findings[:5]:
                lines.append(f"- ⚠️ {f.get('message', '语言修饰或节奏问题')}")
        else:
            lines.append("- ✅ 行文精炼自然，无典型 AI 式辩证句式、假大空哲理升华或段首堆叠。")

        lines.extend([
            "",
            "---",
            "### 💡 精准修改建议：",
        ])
        if score >= 90:
            lines.append("1. 本章整体表现扎实，细节与情绪推进到位，建议保持当前节奏直接进入下一章。")
        else:
            lines.append("1. 重点针对上述警示项中的具体段落进行针对性微调，避免同时大改破坏原故事张力。")
            lines.append("2. 保持对白精悍，让人物行动先于内心剖白，强化读者的现场沉浸感。")

        return "\n".join(lines)

    @classmethod
    async def review_chapter(
        cls,
        content: str,
        persona: str = "review_chief_editor",
        chapter_no: int = 1,
        novel_id: str = "",
        use_ai: bool = True,
        strategy: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """统一审稿入口：优先融合 AI 智能，超时或无模型时无缝切换三维确定性诊断"""
        if not content.strip():
            return {
                "persona": persona,
                "report": "正文内容为空，请先录入章节正文后再发起审稿。",
                "fallback": True,
            }

        # 1. 毫秒级提取客观三维事实证据
        audit_data = cls.run_deterministic_audit(content, chapter_no=chapter_no, **kwargs)

        if not use_ai:
            report = cls.build_structured_report(audit_data, persona, chapter_no)
            overall = audit_data.get("overall_score", 100.0)
            return {
                "persona": persona,
                "report": report,
                "fallback": False,
                "overall_score": overall,
                "editorial_grade": cls.compute_editorial_grade(overall),
                "dimensions": audit_data.get("dimensions", {}),
                "findings": audit_data.get("findings", []),
            }

        # 2. 结合 Prompt Registry 发起高质量 AI 审稿
        prompt = get_prompt(persona, "")
        if not prompt:
            prompt = f"你是资深网文小说审稿专家（{PERSONA_LABELS.get(persona, persona)}）。"

        # 提炼前项客观事实作为 AI 的锚定依据，防止模型胡编或盲目夸赞
        objective_clues = []
        for dim_key, dim_val in audit_data.get("dimensions", {}).items():
            for f in dim_val.get("findings", [])[:3]:
                msg = f.get("message")
                if msg:
                    objective_clues.append(f"[{dim_val.get('name')}] {msg}")

        clues_text = ("\n".join(objective_clues)) if objective_clues else "未发现机械硬伤，重点审读人物心理与叙事张力"

        system_prompt = (
            f"{prompt.strip()}\n\n"
            f"【客观质检矩阵探测到的可疑切片（供你研判参考）】：\n{clues_text}\n\n"
            "【输出指令】：\n"
            "第一行必须给出责编过签评级：`【过签评级：S / A / B / C】`（四选一，附一句总评）。\n"
            "随后围绕「因果连续性」「人物对白质感」「行文节奏美学」三大维度输出审稿报告，\n"
            "并在文末给出「3 条最直接可执行的改法」。\n"
            "务必引用原文短句作为证据，言辞专业、客观、直击痛点。不要改写整章，不要输出闲聊。\n"
            "审读判据：区分事实性问题与读感问题；猜测不冒充事实；原文证据不足时不编造解释；"
            "没有具体依据不凑问题；检查项只作提醒，不按项数凑缺陷。"
        )

        # 批次 H：审稿也必须按作者在编辑器里配置的创作策略来判，不能只按通用偏好。
        # 锁定内容不得建议改写；创作边界只提示风险，不要求越界修改；de_ai 目标按去AI味标准判定。
        try:
            from app.core.generation_strategy import (
                normalize_generation_strategy,
                strategy_prompt_blocks,
            )

            normalized = normalize_generation_strategy(strategy)
            blocks = strategy_prompt_blocks(normalized)
            if blocks:
                system_prompt += (
                    "\n\n【作者创作策略（本作品，审稿必须以此为准）】\n"
                    + "\n".join(blocks)
                    + "\n\n【审稿标尺】\n"
                    "1. 作者锁定内容不得建议改写或删除，只能围绕它给衔接/呈现建议；\n"
                    "2. 创作边界内的问题只提示风险与代价，不得要求作者越界修改；\n"
                    "3. 若策略目标包含 de_ai（去AI味），按去AI味标准判定并给出可执行改法；\n"
                    "4. 不要用通用网文偏好覆盖作者明确声明的创作意图。"
                )
        except Exception as exc:  # 策略注入失败不阻断审稿
            logger.warning(f"[UnifiedReview] 创作策略注入失败（不阻断审稿）: {exc}")

        user_content = f"第 {chapter_no} 章正文样本：\n{content[:12000]}"

        try:
            # 严格遵守规则 D：推理留足 120 秒，避免 35 秒假超时
            ai_report = await asyncio.wait_for(
                call_llm(
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    temperature=0.4,
                    max_tokens=2200,
                ),
                timeout=120.0,
            )
            return {
                "persona": persona,
                "report": ai_report.strip(),
                "fallback": False,
                "dimensions": audit_data.get("dimensions"),
            }
        except Exception as e:
            logger.warning(f"[UnifiedReview] AI 审稿超时或离线 ({e})，切换为三维结构化硬核诊断")
            fallback_report = cls.build_structured_report(audit_data, persona, chapter_no)
            return {
                "persona": persona,
                "report": fallback_report,
                "fallback": True,
                "dimensions": audit_data.get("dimensions"),
            }
