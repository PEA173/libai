"""Continuity review agent — checks bridge, hooks, vacuum detection."""
from typing import Any, Dict, Optional
from .base_agent import BaseReviewAgent
from app.core.llm_helper import call_llm


class ContinuityAgent(BaseReviewAgent):
    name = "continuity"
    description = "检查章节间连贯性、伏笔衔接、上下文真空"

    SYSTEM_PROMPT = """你是一位专业的长篇小说连贯性审读编辑。请检查以下章节内容的连贯性问题，关注：
1. 与上一章的桥接是否自然
2. 伏笔是否正确衔接
3. 是否存在上下文真空（场景突变无过渡）
4. 时间线是否连贯
5. 角色位置是否一致
6. 是否存在战力等级崩坏、越级杀敌失真或违背世界观公理法则

请以JSON格式返回：
{
    "score": 0-100的整数,
    "status": "PASS/WARNING/FAIL",
    "findings": [
        {"level": "info/warning/fail", "message": "描述", "evidence": "引用原文", "suggestion": "建议"}
    ]
}"""

    async def review(self, content: str, chapter_no: int, context: dict[str, Any] | None = None) -> dict[str, Any]:
        context = context or {}
        prev_summary = context.get("previous_chapter_summary", {})
        novel_id = context.get("novel_id")
        
        user_msg = f"章节号: {chapter_no}\n"
        if novel_id:
            try:
                from app.services.world_axiom_service import format_world_axioms_for_prompt
                axioms = await format_world_axioms_for_prompt(novel_id, max_chars=1000)
                if axioms:
                    user_msg += f"\n【本书绝对战力与世界观公理】：\n{axioms}\n"
            except Exception as axiom_err:
                # 平滑降级，仅记录异常
                from app.core.logger import logger
                logger.warning(f"[ContinuityAgent] 提取世界观公理异常: {axiom_err}")

        if prev_summary:
            user_msg += f"上一章结尾: {prev_summary.get('content_preview', '无')}\n"
            user_msg += f"上一章钩子: {prev_summary.get('ending_hook', '无')}\n"
        user_msg += f"\n当前章节内容:\n{content[:8000]}"
        
        try:
            response = await call_llm(
                messages=[
                    {"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.3,
                max_tokens=2000,
            )
            import json
            result = json.loads(response)
            return {
                "agent": self.name,
                "chapter": chapter_no,
                "score": result.get("score", 80),
                "status": result.get("status", "PASS"),
                "findings": [
                    self._make_finding(f.get("level", "info"), f.get("message", ""), f.get("evidence", ""), f.get("suggestion", ""))
                    for f in result.get("findings", [])
                ],
                "error": None,
            }
        except Exception as e:
            return {
                "agent": self.name,
                "chapter": chapter_no,
                "score": 80,
                "status": "WARNING",
                "findings": [self._make_finding("warning", f"审读异常: {e}")],
                "error": str(e),
            }