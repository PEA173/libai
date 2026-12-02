"""V10 Draft Synthesizer — 多方案融合提炼引擎

核心流程：
1. 接收 2-3 个候选文本片段
2. 用语义分析检测逻辑冲突
3. 调用 call_llm() 统一网关融合生成新草稿
4. 生成标准 Action 供 Executor 执行

严格增量：不修改已有 revision 模块，仅复用 Action / TextSpan / schema。
"""
import json
import logging
from typing import Optional

from app.core.llm_helper import call_llm
from app.services.proseforge.revision.action import Action, OP_REPLACE
from app.services.proseforge.revision.schema import TextSpan, Finding
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

FUSION_SYSTEM_PROMPT_DEFAULT = (
"""你是一个专业的小说文本融合编辑器。
给定多个候选文本片段，你需要：
1. 提取每个片段中最优秀的部分
2. 检测片段间的逻辑冲突（人物位置、时间线、情节连贯性）
3. 将选定片段融合为一段连贯、风格统一的新文本
4. 严格保持角色性格、叙事视角和语气风格一致
输出格式：JSON
{
    "fused_text": "融合后的完整文本",
    "conflicts_detected": [{"description": "冲突描述", "resolution": "解决方式"}],
    "source_fragments_used": ["片段A第X段", "片段B第Y段"]
}"""
)


class DraftSynthesizer:
    @staticmethod
    async def synthesize(
        candidates: list[dict],  # [{text, source_label, selected_spans}]
        chapter_context: str = "",
        novel_id: str | None = None,
        model: str = "meituan-longcat",
        provider: str = "meituan",
    ) -> dict:
        """
        多方案融合提炼
        :param candidates: 候选方案列表，每个含 text(全文) 和 selected_spans(用户高亮选中的片段)
        :param chapter_context: 当前章节上下文
        :return: {fused_text, conflicts, action}
        """
        # 防御性编程：candidates 可能为 None 或空
        if not candidates:
            return {"fused_text": "", "conflicts": [], "action": None}
        if len(candidates) < 2:
            first_text = candidates[0].get("text", "") if isinstance(candidates[0], dict) else ""
            return {"fused_text": first_text, "conflicts": [], "action": None}

        # 1. 构建融合 Prompt
        user_parts = [f"章节上下文:\n{chapter_context[:2000]}\n"]
        for i, cand in enumerate(candidates):
            user_parts.append(f"\n--- 候选方案 {chr(65+i)} ({cand.get('source_label', '')}) ---")
            # 如果有用户选中的片段，优先使用
            spans = cand.get("selected_spans", [])
            if spans:
                user_parts.append("用户高亮选中的优秀片段:")
                for s in spans:
                    user_parts.append(f"  「{s}」")
            else:
                user_parts.append(f"全文:\n{cand.get('text', '')[:2000]}")

        user_parts.append("\n请融合以上方案的最佳部分，生成一段连贯的新文本。")
        user_msg = "\n".join(user_parts)

        # 2. 调用统一 LLM 网关
        try:
            response = await call_llm(
                messages=[
                    {"role": "system", "content": get_prompt("draft_fusion_system", FUSION_SYSTEM_PROMPT_DEFAULT)},
                    {"role": "user", "content": user_msg},
                ],
                model=model,
                provider=provider,
                novel_id=novel_id,
                temperature=0.5,
                max_tokens=3000,
            )

            # 3. 解析响应
            fused_text = ""
            conflicts = []
            try:
                # 查找 JSON 块
                start = response.find("{")
                end = response.rfind("}") + 1
                if start >= 0 and end > start:
                    data = json.loads(response[start:end])
                    fused_text = data.get("fused_text", response)
                    conflicts = data.get("conflicts_detected", [])
                else:
                    fused_text = response
            except (json.JSONDecodeError, TypeError):
                fused_text = response

            # 4. 生成 Action（替换第一个候选方案的位置）
            first_span = candidates[0].get("location")
            action = None
            if first_span and isinstance(first_span, dict):
                action = Action(
                    op=OP_REPLACE,
                    location=TextSpan(
                        paragraph_idx=first_span.get("paragraph_idx"),
                        sentence_idx=first_span.get("sentence_idx"),
                        char_start=first_span.get("char_start"),
                        char_end=first_span.get("char_end"),
                    ),
                    args={"replacement": fused_text},
                    source_findings=[f"fusion_{i}" for i in range(len(candidates))],
                    reason=f"多方案融合提炼：合并了{len(candidates)}个候选方案的优秀片段",
                )

            return {
                "fused_text": fused_text,
                "conflicts": conflicts,
                "action": action.to_dict() if action else None,
            }

        except Exception as e:
            logger.error(f"[DraftSynthesizer] 融合失败: {e}")
            return {
                "fused_text": candidates[0].get("text", "") if isinstance(candidates[0], dict) else "",
                "conflicts": [{"description": f"融合失败: {str(e)}", "resolution": "降级使用第一个候选方案"}],
                "action": None,
            }
