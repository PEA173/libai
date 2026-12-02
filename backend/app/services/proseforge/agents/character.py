"""Character review agent — checks character consistency, psychology, and arc."""
from typing import Any, Dict, Optional
from .base_agent import BaseReviewAgent
from app.core.llm_helper import call_llm


class CharacterAgent(BaseReviewAgent):
    name = "character"
    description = "检查角色一致性、心理状态、弧线发展"

    SYSTEM_PROMPT = """你是一位专业的长篇小说角色审读编辑。请检查以下章节内容的角色问题，关注：
1. 角色行为是否符合其性格设定
2. 角色心理状态是否合理
3. 角色弧线是否有推进
4. 角色对话是否符合其身份
5. 角色关系是否一致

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
        if context.get("characters"):
            user_msg += f"角色设定: {context.get('characters', [])}\n"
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