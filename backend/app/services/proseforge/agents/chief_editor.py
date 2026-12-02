"""Chief Editor agent — synthesizes all agent findings into final report."""
from typing import Any, Dict, List
from .base_agent import BaseReviewAgent
from app.core.llm_helper import call_llm


class ChiefEditor(BaseReviewAgent):
    name = "chief_editor"
    description = "综合所有Agent审读结果，生成最终审读报告"

    SYSTEM_PROMPT = """你是总编辑，需要综合多位审读编辑的意见，生成最终审读报告。
请分析所有Agent的审读结果，识别必须修复(must_fix)和建议修复(should_fix)的问题。
以JSON格式返回：
{
    "overall_score": 0-100,
    "status": "PASS/WARNING/FAIL",
    "must_fix": [{"agent": "来源Agent", "message": "问题描述", "suggestion": "修复建议"}],
    "should_fix": [{"agent": "来源Agent", "message": "问题描述", "suggestion": "修复建议"}],
    "summary": "总体评价"
}"""

    async def review(self, content: str, chapter_no: int, context: dict[str, Any] | None = None) -> dict[str, Any]:
        context = context or {}
        agent_results = context.get("agent_results", [])
        
        agent_summaries = []
        for ar in agent_results:
            agent_summaries.append(f"Agent: {ar.get('agent', 'unknown')}, Score: {ar.get('score', 0)}, Status: {ar.get('status', 'PASS')}")
            for f in ar.get("findings", []):
                agent_summaries.append(f"  - [{f.get('level', 'info')}] {f.get('message', '')}")
        
        user_msg = f"章节号: {chapter_no}\n\n各Agent审读结果:\n" + "\n".join(agent_summaries)
        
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
                "score": result.get("overall_score", 80),
                "status": result.get("status", "PASS"),
                "must_fix": result.get("must_fix", []),
                "should_fix": result.get("should_fix", []),
                "summary": result.get("summary", ""),
                "findings": [],
                "error": None,
            }
        except Exception as e:
            return {
                "agent": self.name,
                "chapter": chapter_no,
                "score": 80,
                "status": "WARNING",
                "must_fix": [],
                "should_fix": [],
                "summary": f"总编审读异常: {e}",
                "findings": [],
                "error": str(e),
            }