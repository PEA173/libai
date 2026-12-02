"""Detail review agent — checks specific details, world-building, and consistency."""
from typing import Any, Dict, Optional
from .base_agent import BaseReviewAgent
from app.core.llm_helper import call_llm


class DetailAgent(BaseReviewAgent):
    name = "detail"
    description = "检查细节、世界观、一致性"

    SYSTEM_PROMPT = """你是一位专业的长篇小说细节审读编辑。请检查以下章节内容的细节问题，关注：
1. 细节描写是否具体
2. 世界观设定是否一致
3. 时间线是否准确
4. 地理位置是否合理
5. 物品描述是否详细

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
        user_msg = f"章节号: {chapter_no}\n"
        if context.get("world_state"):
            user_msg += f"世界状态: {context.get('world_state', {})}\n"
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