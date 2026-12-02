# backend/app/services/daily_strategy_planner.py

import json
import math
import logging
import time
from datetime import datetime
from app.core.database import get_standalone_db
from app.services.anomalies_broker import AnomaliesBroker
from app.services.author_profile_service import AuthorProfileService
from app.core.llm_helper import call_llm

logger = logging.getLogger("app")

class DailyStrategyPlanner:
    """
    V10.5 决策层：爆款策略日报规划引擎
    """
    @staticmethod
    async def generate_daily_strategy(novel_id: int) -> dict:
        try:
            # 1. 第一轨：获取当前小说作者与平台信息
            db = await get_standalone_db("app")
            try:
                cursor = await db.execute("SELECT author, platform, source_platform, genre FROM novels WHERE id = ?", (novel_id,))
                novel_info = await cursor.fetchone()
            finally:
                await db.close()
                
            if not novel_info:
                return {"success": False, "error": "小说不存在"}
                
            # sqlite3.Row 不支持 .get()，转为 dict
            novel_info = dict(novel_info)
            author_name = novel_info["author"] if novel_info["author"] else ""
            # 优先使用 platform，回退使用 source_platform，再回退按 genre 推断
            platform = (novel_info.get("platform") or novel_info.get("source_platform") or "")
            if not platform:
                genre = novel_info.get("genre", "")
                platform = "fanqie"  # 默认平台
            
            # 2. 第二轨：拉取作者信用权重 Wa (V10.3 物理基线)
            profile = await AuthorProfileService.fetch_and_cache_author_profile(author_name, platform)
            w_author = profile.get("calculated_weight", 1.0)
            
            # 3. 第三轨：拉取所有异常聚合评分 (Story Health, 伏笔回收)
            anomalies_report = await AnomaliesBroker.collect_all_anomalies(novel_id)
            anomalies = anomalies_report.get("anomalies", [])
            
            # 4. 第四轨：唤醒强度已随情绪系统移除，固定为中性值
            arousal = 0.0
            
            # 5. 运行启发式算法计算优先级得分：P = S_base * Wa_modifier * (1.0 + gamma * Arousal)
            best_task = None
            max_priority_score = -1.0
            
            # A. 遍历所有异常，重计优先级分值
            for anomaly in anomalies:
                severity_weights = {"critical": 90, "warning": 60, "info": 30, "error": 90}
                base_score = severity_weights.get(anomaly.get("severity", "info"), 30)
                
                # 新人需要更严格地面对异常，所以对 w_author 取反比处理
                author_modifier = (11.0 - w_author) / 10.0
                
                # 最终优先级
                priority = base_score * author_modifier * (1.0 + 1.2 * arousal)
                if priority > max_priority_score:
                    max_priority_score = priority
                    best_task = {
                        "type": "anomaly_refactor",
                        "title": f"修补章节: {anomaly.get('title', '逻辑冲突')[:10]}",
                        "detail": anomaly.get("detail", ""),
                        "suggestion": anomaly.get("suggestion", ""),
                        "severity": anomaly.get("severity", "info"),
                        "basis": f"ProseForge {anomaly.get('source', '安全')}守卫规则",
                        "direct_tool": "run_guards",
                        "direct_args": {"chapter_no": 1}
                    }
            
            # B. 如果系统无任何异常（完美状态），自动退化降级推荐大纲续写/头脑风暴
            if not best_task:
                best_task = {
                    "type": "pacing_boost",
                    "title": "推进核心情节大纲",
                    "detail": "当前故事结构完好，未监测到任何冲突矛盾、伏笔断裂或角色一致性问题。",
                    "suggestion": "建议使用 AI 创意推演对后续剧情进行 What-If 沙盒脑洞规划。",
                    "severity": "info",
                    "basis": "黄金三章叙事张力曲线",
                    "direct_tool": "brainstorm",
                    "direct_args": {"novel_id": novel_id}
                }
            
            # 6. 调用统一网关让大模型对最终决策进行高纯度明牌提炼
            strategy_prompt = f"""
            你当前作为网络文学作家的'总编决策助理'。
            请基于以下系统挑选出的最高优先级任务，提炼一份极其精炼的决策。
            任务类型: {best_task['type']}
            任务详情: {best_task['detail']}
            修改建议: {best_task['suggestion']}
            依据规则: {best_task['basis']}
            
            你必须严格按照以下 JSON 格式输出，绝不允许有任何多余文字或 Markdown 包裹：
            {{
                "task_type": "{best_task['type']}",
                "title": "{best_task['title']}",
                "description": "简要说明为什么要最优先修补/执行这个问题，以及数据/规则依据是什么。",
                "suggested_action": "一键执行的具体动作方案步骤。",
                "benefits": "修改后可预期的具体成绩收益或读者吸引力。",
                "risks": "如果不改，可能导致的新人毒点或弃书风险。",
                "direct_tool_name": "{best_task['direct_tool']}",
                "direct_args": {json.dumps(best_task['direct_args'])}
            }}
            """
            
            response_text = await call_llm(
                messages=[{"role": "user", "content": strategy_prompt}],
                feature_domain="daily_strategy"
            )
            
            # 物理清洗可能存在的 Markdown 包裹
            response_text = response_text.replace("```json", "").replace("```", "").strip()
            strategy_json = json.loads(response_text)
            
            return {
                "success": True,
                "strategy": strategy_json
            }
            
        except Exception as e:
            logger.error(f"生成爆款策略日报失败: {str(e)}")
            return {"success": False, "error": str(e)}
