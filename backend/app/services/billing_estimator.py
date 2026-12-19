# backend/app/services/billing_estimator.py

import logging
from datetime import datetime, timedelta
from app.core.database import get_standalone_db

logger = logging.getLogger("app")

class BillingEstimator:
    """
    V10.8 成本与效率：双轨 Token 计费与物理成本节约计算引擎
    """
    @staticmethod
    async def get_cost_and_performance_stats() -> dict:
        db = await get_standalone_db("app")
        
        try:
            # 1. 汇总云端 API 实际花费 (从 cloud_usage_logs 中累计)
            cursor = await db.execute(
                """SELECT COALESCE(SUM(input_tokens),0) as total_prompt, 
                          COALESCE(SUM(output_tokens),0) as total_completion,
                          COALESCE(SUM(cost_cny),0) as total_cost 
                   FROM cloud_usage_logs"""
            )
            cloud_stats = await cursor.fetchone()
            cloud_cost = float(cloud_stats["total_cost"] or 0.0)
            cloud_prompt = int(cloud_stats["total_prompt"] or 0)
            cloud_completion = int(cloud_stats["total_completion"] or 0)
            # estimated 行数：字符估算成本须标注，不冒充真实账（旧库无列按 0）
            cloud_estimated_requests = 0
            try:
                _est_cursor = await db.execute(
                    "SELECT COALESCE(SUM(estimated),0) as est_count FROM cloud_usage_logs"
                )
                _est_row = await _est_cursor.fetchone()
                cloud_estimated_requests = int(_est_row["est_count"] or 0)
            except Exception:
                cloud_estimated_requests = 0
            
            # 2. 汇总本地边车（Ollama）推理数据 (从 local_inference_logs 中累计)
            cursor2 = await db.execute(
                """SELECT COALESCE(SUM(input_tokens),0) as total_prompt, 
                          COALESCE(SUM(output_tokens),0) as total_completion,
                          COALESCE(AVG(ttft_ms),0) as avg_ttft,
                          COALESCE(AVG(tokens_per_second),0) as avg_tps 
                   FROM local_inference_logs"""
            )
            local_stats = await cursor2.fetchone()
            
            local_prompt = int(local_stats["total_prompt"] or 0)
            local_completion = int(local_stats["total_completion"] or 0)
            avg_ttft = float(local_stats["avg_ttft"] or 0.0)
            avg_tps = float(local_stats["avg_tps"] or 0.0)
            
            # 3. 运行等效成本节约模型 (Heuristic)
            # 参照行业标准费率（以 DeepSeek 费率作为等效基准折算）
            equivalent_prompt_rate = 0.14 / 1000000.0  # 每百万输入 Token 0.14 美元
            equivalent_comp_rate = 0.28 / 1000000.0    # 每百万输出 Token 0.28 美元
            
            usd_saved = (local_prompt * equivalent_prompt_rate) + (local_completion * equivalent_comp_rate)
            cny_saved = usd_saved * 7.27
            
            # 4. 获取 7 天的每日消耗趋势数据 (从原始日志表按日期聚合)
            days_7_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
            
            # 云端每日趋势
            cursor3 = await db.execute(
                """SELECT DATE(timestamp) as log_date, 
                          COALESCE(SUM(input_tokens + output_tokens),0) as daily_cloud 
                   FROM cloud_usage_logs 
                   WHERE timestamp >= ? 
                   GROUP BY DATE(timestamp) ORDER BY log_date ASC""",
                (days_7_ago,)
            )
            cloud_daily = {row["log_date"]: row["daily_cloud"] for row in await cursor3.fetchall()}
            
            # 本地每日趋势
            cursor4 = await db.execute(
                """SELECT DATE(timestamp) as log_date, 
                          COALESCE(SUM(input_tokens + output_tokens),0) as daily_local 
                   FROM local_inference_logs 
                   WHERE timestamp >= ? 
                   GROUP BY DATE(timestamp) ORDER BY log_date ASC""",
                (days_7_ago,)
            )
            local_daily = {row["log_date"]: row["daily_local"] for row in await cursor4.fetchall()}
            
            # 合并日期
            all_dates = sorted(set(list(cloud_daily.keys()) + list(local_daily.keys())))
            trend_data = [
                {
                    "date": d,
                    "local": local_daily.get(d, 0),
                    "cloud": cloud_daily.get(d, 0)
                }
                for d in all_dates
            ]
            
            return {
                "success": True,
                "summary": {
                    "total_cloud_cost_usd": round(cloud_cost / 7.27, 4),
                    "total_cloud_cost_cny": round(cloud_cost, 2),
                    "total_saved_usd": round(usd_saved, 4),
                    "total_saved_cny": round(cny_saved, 2),
                    "local_tokens": local_prompt + local_completion,
                    "cloud_tokens": cloud_prompt + cloud_completion,
                    "cloud_cost_estimated": bool(cloud_estimated_requests),
                    "cloud_estimated_requests": cloud_estimated_requests
                },
                "performance": {
                    "avg_ttft_ms": round(avg_ttft, 1),
                    "avg_tps": round(avg_tps, 2)
                },
                "trend_data": trend_data
            }
        except Exception as e:
            logger.error(f"计算 Token 计费统计失败: {str(e)}")
            return {"success": False, "error": str(e)}
        finally:
            await db.close()
