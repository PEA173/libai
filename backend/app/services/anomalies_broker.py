"""V10 Anomalies Broker — 全局异常聚合服务

聚合 V9 已有的 story_health、foreshadowing、guard_results、arc_checker 等诊断结果。
不重写任何底层逻辑，仅做内存聚合。

设计原则：
- 每个诊断源独立 try-catch，单个源失败不影响其他源
- 仅复用 V9 已有服务/表，不引入新诊断逻辑
- 所有数据库连接在 finally 中关闭，防止泄漏
"""
import asyncio
import logging
from typing import Any

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class AnomaliesBroker:
    @staticmethod
    async def collect_all_anomalies(novel_id: int) -> dict:
        """
        聚合所有诊断模块的结果
        :param novel_id: 小说ID
        :return: {status, score, anomalies: [{source, severity, title, detail, suggestion}]}
        """
        anomalies: list[dict] = []

        # 0. 批次 S / P2-7：空书不得得满分。
        # 没有正文时 story_health / foreshadowing 都查不出东西，原逻辑会算出 score=100/status=OK，
        # 把「一本书都没写」误报成「健康度为满分」。这里先查正文，为空就阻断评分并给明确提示。
        try:
            db = await get_standalone_db("app")
            try:
                async with db.execute(
                    "SELECT COALESCE(SUM(word_count), 0) AS wc, COUNT(*) AS cnt "
                    "FROM chapters WHERE novel_id = ?",
                    (novel_id,),
                ) as cursor:
                    row = await cursor.fetchone()
            finally:
                await db.close()
            # 真库返回 aiosqlite.Row（可 dict）；测试 mock 可能返回未配置的 AsyncMock，
            # 那种情况视为「无法判断」，继续走原有诊断，不误判成空书。
            try:
                row_dict = dict(row) if row else {}
                total_words = int(row_dict.get("wc") or 0)
                chapter_count = int(row_dict.get("cnt") or 0)
            except (TypeError, ValueError):
                total_words, chapter_count = -1, 0
        except Exception as e:
            # 查询失败同样视为「无法判断」，不擅自阻断既有诊断链路。
            logger.warning(f"[AnomaliesBroker] 正文为空检测跳过: {e}")
            total_words, chapter_count = -1, 0

        if total_words == 0:
            no_content = {
                "source": "content_preflight",
                "severity": "error",
                "title": "无内容可诊断",
                "detail": (
                    "这本书还没有正文（章节数 %d，累计 0 字），当前没有可供诊断的内容。"
                    % chapter_count
                ),
                "suggestion": "请先完成至少一章正文，再运行故事健康诊断。",
            }
            return {
                "status": "BLOCKED",
                "score": 0,
                "total_anomalies": 1,
                "error_count": 1,
                "warning_count": 0,
                "anomalies": [no_content],
                "diagnosable": False,
            }

        # 1. Story Health（复用 V9）
        try:
            from app.services.proseforge.story.story_health import check_story_health
            db = await get_standalone_db("app")
            try:
                health = await check_story_health(db, novel_id)
            finally:
                await db.close()

            if health.get("status") != "OK":
                health_status = health.get("status", "")
                severity = "error" if health_status == "FAIL" else "warning"
                for issue in health.get("issues", []) or []:
                    anomalies.append({
                        "source": "story_health",
                        "severity": severity,
                        "title": "故事健康度异常",
                        "detail": issue,
                        "suggestion": "请检查章节合同与提交记录",
                    })
        except Exception as e:
            logger.warning(f"[AnomaliesBroker] story_health 聚合失败: {e}")

        # 2. Guard Results（复用 V9 守卫系统）
        # 仅注册引用，实际调用由前端触发时传入 text（守卫需要章节文本）。
        # 此处不执行，避免高负载与无 text 的误调用。
        try:
            from app.services.guards.guard_registry import run_guards  # noqa: F401
        except Exception as e:
            logger.warning(f"[AnomaliesBroker] guard 模块加载失败: {e}")

        # 3. Foreshadowing（复用 V9 伏笔表，聚合未回收伏笔）
        try:
            db = await get_standalone_db("app")
            try:
                async with db.execute(
                    "SELECT title, plant_chapter FROM foreshadowings "
                    "WHERE novel_id = ? AND is_revealed = 0",
                    (novel_id,),
                ) as cursor:
                    rows = await cursor.fetchall()
                for row in rows:
                    row_dict = dict(row) if row else {}
                    anomalies.append({
                        "source": "foreshadowing",
                        "severity": "warning",
                        "title": f"伏笔未回收: {row_dict.get('title', '未知')}",
                        "detail": f"在第{row_dict.get('plant_chapter', '?')}章埋设的伏笔尚未回收",
                        "suggestion": "建议在后续章节中回收此伏笔",
                    })
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[AnomaliesBroker] foreshadowing 聚合失败: {e}")

        # 4. 计算综合评分
        error_count = sum(1 for a in anomalies if a.get("severity") == "error")
        warn_count = sum(1 for a in anomalies if a.get("severity") == "warning")

        score = max(0, 100 - error_count * 15 - warn_count * 5)
        status = "FAIL" if error_count > 0 else ("WARN" if warn_count > 0 else "OK")

        result = {
            "status": status,
            "score": score,
            "total_anomalies": len(anomalies),
            "error_count": error_count,
            "warning_count": warn_count,
            "anomalies": anomalies,
            "diagnosable": True,
        }

        # 5. V10 异常主动推送：当检测到 error 级别异常时，联动 ProactiveConversation 触发 WebSocket 通知
        if error_count > 0 or (warn_count >= 3 and score < 70):
            try:
                from app.services.proactive_conversation import proactive_system, NotificationType
                severity = "error" if error_count > 0 else "warning"
                # 拼接异常摘要供主动对话使用
                top_anomaly = anomalies[0] if anomalies else {}
                detail = top_anomaly.get("detail", "")
                asyncio.create_task(proactive_system.trigger_anomaly_alert(
                    novel_id=novel_id,
                    anomaly_count=len(anomalies),
                    severity=severity,
                    detail=detail,
                ))
                logger.info(
                    f"[AnomaliesBroker] 异常主动推送已触发: "
                    f"novel={novel_id}, severity={severity}, count={len(anomalies)}"
                )
            except Exception as e:
                logger.warning(f"[AnomaliesBroker] 主动推送联动失败: {e}")

        return result
