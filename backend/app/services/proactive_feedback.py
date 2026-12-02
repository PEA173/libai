# backend/app/services/proactive_feedback.py
# V14.0 实时写作状态感知与自适应反馈引擎

import logging
import asyncio
from app.core.database import get_standalone_db
from app.services.proactive_conversation import proactive_system
from app.services.anomalies_broker import AnomaliesBroker

logger = logging.getLogger("app")


class ProactiveFeedbackEngine:
    """
    V14.0 实时写作反馈引擎

    职责：
    1. 分析输入文本的质量评分（通过 AnomaliesBroker 诊断）
    2. 如果评分 < 70，触发 WebSocket 强警报推送，唤醒前端 DraftPreviewPanel
    """

    @staticmethod
    async def analyze_writing_state(novel_id: int, text: str) -> dict:
        """
        分析当前写作状态，如果异常评分低于阈值则触发强警报推送。

        Args:
            novel_id: 小说 ID
            text: 最近一段写作文本（通常为最后 800 字）

        Returns:
            dict: 包含 success, score, triggered_alert
        """
        try:
            if not text or len(text.strip()) < 10:
                return {"success": True, "score": 100, "triggered_alert": False}

            # 1. 调用异常聚合器诊断文本质量
            anomaly_result = await AnomaliesBroker.collect_all_anomalies(novel_id)

            # 兼容两种返回格式
            score = anomaly_result.get("score", 100)
            if not isinstance(score, (int, float)):
                score = 100

            triggered_alert = False

            # 2. 如果评分低于 70，触发警报
            if score < 70:
                # 3. 通过 WebSocket 强推警报
                anomalies = anomaly_result.get("anomalies", [])
                detail = anomalies[0].get("detail", "检测到多个写作异常") if anomalies else "写作质量评分偏低"

                payload = {
                    "action": "assist_intention",
                    "data": {
                        "active_intention": f"检测到写作质量异常，正在报警：{detail}",
                        "anomaly_score": score,
                        "novel_id": novel_id
                    }
                }
                await proactive_system.broadcast_raw(payload)
                triggered_alert = True

                # 4. V14.0 增强：WebSocket 运动下行 — 主动展开 AI 助手侧边栏
                await proactive_system.broadcast_raw({
                    "action": "ui_control",
                    "component": "GlobalAIAssistant",
                    "command": "expand"
                })

                # 5. V14.0 增强：路由随动 — 主动拉着创作者切页面去异常面板查错
                await proactive_system.broadcast_raw({
                    "action": "ui_navigate",
                    "path": "/settings/anomalies"
                })

                logger.warning(
                    f"V14.0 写作反馈触发警报: novel_id={novel_id}, score={score}"
                )

            return {
                "success": True,
                "score": score,
                "triggered_alert": triggered_alert,
                "anomaly_count": anomaly_result.get("total_anomalies",
                                    len(anomaly_result.get("anomalies", [])))
            }

        except Exception as e:
            logger.error(f"V14.0 写作反馈分析失败: {str(e)}")
            return {"success": False, "error": str(e), "score": 100, "triggered_alert": False}
