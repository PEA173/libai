"""
V10.3 生命周期管理器（Life Cycle Manager）

实现 AI 助手的"死亡、重生与时间断层感知"系统：

1. 优雅长眠（Clean Shutdown）：
   在 shutdown_event 中记录 clean_shutdown=true 和 last_active_heartbeat。

2. 猝死感知（Crash Detection）：
   如果启动时发现 clean_shutdown=false，说明上次是非正常退出（断电/崩溃）。

3. 时间断层感知（Temporal Gap Sensation）：
   启动时比对当前设备时间与上次心跳时间，计算 Δt。
   - Δt > 8 小时：触发苏醒对话
"""
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# 苏醒对话触发阈值（小时）
WAKEUP_THRESHOLD_HOURS = 8.0


class LifecycleManager:
    """
    生命周期管理器：记录死亡状态、感知时间断层、重算生理指标。
    """

    _instance: Optional["LifecycleManager"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._last_gap_hours: float = 0.0
        self._was_clean_shutdown: bool = True
        self._wakeup_triggered: bool = False

    # ============================================================
    # 优雅长眠记录（shutdown_event 调用）
    # ============================================================

    async def record_clean_shutdown(self):
        """记录优雅关闭状态（在 shutdown_event 中调用）"""
        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                now_iso = datetime.now().isoformat()
                await db.execute(
                    "INSERT OR REPLACE INTO settings (key, value, category, updated_at) "
                    "VALUES ('clean_shutdown', 'true', 'lifecycle', ?)",
                    (now_iso,),
                )
                await db.execute(
                    "INSERT OR REPLACE INTO settings (key, value, category, updated_at) "
                    "VALUES ('last_active_heartbeat', ?, 'lifecycle', ?)",
                    (now_iso, now_iso),
                )
                await db.commit()
                logger.info("[Lifecycle] 优雅长眠状态已存档")
            finally:
                await db.close()
        except Exception as e:
            logger.error(f"[Lifecycle] 记录优雅关闭失败: {e}")

    # ============================================================
    # 时间断层感知（startup_event 调用）
    # ============================================================

    async def perceive_temporal_gap(self) -> dict:
        """
        感知时间断层：计算死亡时间、判断是否需要苏醒对话。

        在 startup_event 中调用，返回感知结果供后续处理。
        """
        result = {
            "first_boot": False,
            "was_clean": True,
            "gap_hours": 0.0,
            "wakeup_triggered": False,
        }

        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                # 1. 读取上次心跳和关闭状态
                cursor = await db.execute(
                    "SELECT value FROM settings WHERE key = 'last_active_heartbeat'"
                )
                row = await cursor.fetchone()
                last_heartbeat_str = row[0] if row else None

                cursor = await db.execute(
                    "SELECT value FROM settings WHERE key = 'clean_shutdown'"
                )
                row = await cursor.fetchone()
                clean_shutdown_val = row[0] if row else None

                # 重置为 false（如果下次突发断电，将能感知到"猝死"）
                now_iso = datetime.now().isoformat()
                await db.execute(
                    "INSERT OR REPLACE INTO settings (key, value, category, updated_at) "
                    "VALUES ('clean_shutdown', 'false', 'lifecycle', ?)",
                    (now_iso,),
                )

                if not last_heartbeat_str:
                    result["first_boot"] = True
                    logger.info("[Lifecycle] 首次启动，跳过时间断层感知")
                    await db.commit()
                    return result

                # 2. 计算时间断层
                try:
                    last_heartbeat = datetime.fromisoformat(last_heartbeat_str)
                except (ValueError, TypeError):
                    logger.warning(f"[Lifecycle] 心跳时间格式异常: {last_heartbeat_str}")
                    return result

                now = datetime.now()
                delta_seconds = (now - last_heartbeat).total_seconds()
                delta_hours = round(delta_seconds / 3600.0, 2)

                # 防止时钟回拨导致的负值
                if delta_hours < 0:
                    delta_hours = 0.0

                result["gap_hours"] = delta_hours
                result["was_clean"] = clean_shutdown_val == "true"
                self._last_gap_hours = delta_hours
                self._was_clean_shutdown = result["was_clean"]

                # 记录时间断层
                await db.execute(
                    "INSERT OR REPLACE INTO settings (key, value, category, updated_at) "
                    "VALUES ('last_temporal_gap_hours', ?, 'lifecycle', ?)",
                    (str(delta_hours), now_iso),
                )
                await db.commit()

                death_type = "优雅长眠" if result["was_clean"] else "突发猝死（断电/崩溃）"
                logger.info(
                    f"[Lifecycle] 时间断层感知: {death_type}，"
                    f"流逝 {delta_hours} 小时"
                )

                # 3. 苏醒对话触发
                if delta_hours >= WAKEUP_THRESHOLD_HOURS:
                    result["wakeup_triggered"] = True
                    self._wakeup_triggered = True

            finally:
                await db.close()
        except Exception as e:
            logger.error(f"[Lifecycle] 时间断层感知失败: {e}")

        return result

    # ============================================================
    # 状态查询
    # ============================================================

    def get_status(self) -> dict:
        return {
            "last_gap_hours": self._last_gap_hours,
            "was_clean_shutdown": self._was_clean_shutdown,
            "wakeup_triggered": self._wakeup_triggered,
        }


# 全局单例
lifecycle_manager = LifecycleManager()
