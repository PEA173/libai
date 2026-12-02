"""
V16.0 工具调用审计日志 — 持久化所有 Agent 工具调用结果

功能:
  - 每次工具调用自动记录到 tool_audit_log 表
  - 包含: 工具名、参数、结果、耗时、成功/失败、会话ID
  - 支持查询历史调用记录
  - 用于调试、回溯、Agent 行为分析

表结构:
  tool_audit_log (
    id INTEGER PRIMARY KEY,
    session_id TEXT,
    novel_id INTEGER,
    tool_name TEXT,
    arguments TEXT (JSON),
    result TEXT (JSON, truncated),
    error TEXT,
    success INTEGER (0/1),
    duration_ms REAL,
    permission_level TEXT,
    created_at TEXT
  )
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _sanitize_data(data: Any, depth: int = 0) -> Any:
    """脱敏参数和结果中的敏感凭据（如 API Key, Token, Authorization, Password 等）"""
    if depth > 5:
        return data
    if isinstance(data, dict):
        sanitized = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if any(s in k_lower for s in ("key", "token", "secret", "password", "auth", "bearer", "credential", "cookie")):
                if isinstance(v, str) and len(v) > 8:
                    sanitized[k] = v[:3] + "..." + v[-3:]
                elif isinstance(v, str):
                    sanitized[k] = "***"
                else:
                    sanitized[k] = "[MASKED]"
            else:
                sanitized[k] = _sanitize_data(v, depth + 1)
        return sanitized
    elif isinstance(data, list):
        return [_sanitize_data(item, depth + 1) for item in data]
    return data


class ToolAuditLog:
    """工具调用审计日志管理器"""

    _initialized = False

    @classmethod
    async def ensure_table(cls):
        """确保审计日志表存在"""
        if cls._initialized:
            return
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS tool_audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT,
                        novel_id INTEGER,
                        tool_name TEXT NOT NULL,
                        arguments TEXT,
                        result TEXT,
                        error TEXT,
                        success INTEGER DEFAULT 1,
                        duration_ms REAL DEFAULT 0,
                        permission_level TEXT DEFAULT 'READ',
                        created_at TEXT NOT NULL
                    )
                """)
                await db.execute("""
                    CREATE INDEX IF NOT EXISTS idx_tool_audit_session
                    ON tool_audit_log(session_id)
                """)
                await db.execute("""
                    CREATE INDEX IF NOT EXISTS idx_tool_audit_tool
                    ON tool_audit_log(tool_name)
                """)
                await db.execute("""
                    CREATE INDEX IF NOT EXISTS idx_tool_audit_created
                    ON tool_audit_log(created_at)
                """)
                await db.commit()
                cls._initialized = True
                logger.info("[ToolAudit] 审计日志表已就绪")
            finally:
                await db.close()
        except RuntimeError:
            raise
        except Exception as e:
            logger.warning(f"[ToolAudit] 审计日志表创建失败: {e}")

    @classmethod
    async def record(
        cls,
        tool_name: str,
        arguments: Dict[str, Any],
        result: Any = None,
        error: Optional[str] = None,
        success: bool = True,
        duration_ms: float = 0,
        session_id: str = "",
        novel_id: int = 0,
        permission_level: str = "READ",
        trace_id: str = "",
        tool_call_id: str = "",
    ):
        """
        记录一次工具调用（支持自动敏感凭证脱敏与 trace_id/tool_call_id 全链路关联）。

        Args:
            tool_name: 工具名称
            arguments: 调用参数
            result: 执行结果（会被截断到 2000 字符）
            error: 错误信息
            success: 是否成功
            duration_ms: 耗时（毫秒）
            session_id: Agent 会话 ID
            novel_id: 关联小说 ID
            permission_level: 权限等级
            trace_id: 关联的 Trace ID
            tool_call_id: 关联的工具调用唯一 ID
        """
        try:
            if not cls._initialized:
                await cls.ensure_table()
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                # 检查审计日志策略配置：若用户关闭常规审计日志，日常成功只读调用不入库
                try:
                    cursor = await db.execute("SELECT value FROM settings WHERE key = 'agent_security_policy'")
                    p_row = await cursor.fetchone()
                    if p_row and p_row[0]:
                        pol = json.loads(p_row[0])
                        if not pol.get("audit_logging_enabled", True) and success and permission_level == "READ":
                            return False
                except Exception as pe:
                    logger.debug(f"[ToolAudit] 读取审计策略异常: {pe}")

                # 敏感信息脱敏与链路 ID 关联
                safe_args = _sanitize_data(arguments) if arguments else {}
                if isinstance(safe_args, dict) and (tool_call_id or trace_id):
                    safe_args = dict(safe_args)
                    if tool_call_id and "_tool_call_id" not in safe_args:
                        safe_args["_tool_call_id"] = tool_call_id
                    if trace_id and "_trace_id" not in safe_args:
                        safe_args["_trace_id"] = trace_id

                safe_result = _sanitize_data(result) if result is not None else None

                # 截断结果，防止数据库膨胀
                result_str = ""
                if safe_result is not None:
                    result_str = json.dumps(safe_result, ensure_ascii=False, default=str)
                    if len(result_str) > 2000:
                        result_str = result_str[:2000] + "...[truncated]"

                args_str = json.dumps(safe_args, ensure_ascii=False, default=str)
                if len(args_str) > 1000:
                    args_str = args_str[:1000] + "...[truncated]"

                await db.execute(
                    """INSERT INTO tool_audit_log
                       (session_id, novel_id, tool_name, arguments, result,
                        error, success, duration_ms, permission_level, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session_id, novel_id, tool_name, args_str, result_str,
                        error, 1 if success else 0, duration_ms,
                        permission_level, datetime.now().isoformat(),
                    ),
                )
                await db.commit()
                return True
            finally:
                await db.close()
        except RuntimeError:
            raise
        except Exception as e:
            # 审计日志失败不应影响主流程
            logger.debug(f"[ToolAudit] 记录失败: {e}")
            return False

    @classmethod
    async def query(
        cls,
        session_id: str = "",
        tool_name: str = "",
        limit: int = 50,
    ) -> list:
        """
        查询审计日志。

        Args:
            session_id: 按会话过滤
            tool_name: 按工具名过滤
            limit: 最大返回条数

        Returns:
            审计记录列表
        """
        try:
            if not cls._initialized:
                await cls.ensure_table()
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                conditions, params = [], []
                if session_id:
                    conditions.append("session_id=?")
                    params.append(session_id)
                if tool_name:
                    conditions.append("tool_name=?")
                    params.append(tool_name)

                where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
                params.append(limit)

                cursor = await db.execute(
                    f"""SELECT id, session_id, novel_id, tool_name, arguments,
                               result, error, success, duration_ms,
                               permission_level, created_at
                        FROM tool_audit_log
                        {where}
                        ORDER BY created_at DESC
                        LIMIT ?""",
                    params,
                )
                rows = await cursor.fetchall()

                return [
                    {
                        "id": r[0],
                        "session_id": r[1],
                        "novel_id": r[2],
                        "tool_name": r[3],
                        "arguments": r[4],
                        "result": r[5],
                        "error": r[6],
                        "success": bool(r[7]),
                        "duration_ms": r[8],
                        "permission_level": r[9],
                        "created_at": r[10],
                    }
                    for r in rows
                ]
            finally:
                await db.close()
        except RuntimeError:
            raise
        except Exception as e:
            logger.warning(f"[ToolAudit] 查询失败: {e}")
            return []

    @classmethod
    async def get_stats(cls) -> dict:
        """获取审计统计信息"""
        try:
            if not cls._initialized:
                await cls.ensure_table()
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                cursor = await db.execute("""
                    SELECT
                        COUNT(*) as total,
                        SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) as success_count,
                        SUM(CASE WHEN success=0 THEN 1 ELSE 0 END) as error_count,
                        AVG(duration_ms) as avg_duration_ms,
                        COUNT(DISTINCT tool_name) as unique_tools,
                        COUNT(DISTINCT session_id) as unique_sessions
                    FROM tool_audit_log
                """)
                row = await cursor.fetchone()
                return {
                    "total_calls": row[0] or 0,
                    "success_count": row[1] or 0,
                    "error_count": row[2] or 0,
                    "avg_duration_ms": round(row[3] or 0, 2),
                    "unique_tools": row[4] or 0,
                    "unique_sessions": row[5] or 0,
                }
            finally:
                await db.close()
        except RuntimeError:
            raise
        except Exception as e:
            return {"error": str(e)}


# 全局单例
tool_audit = ToolAuditLog()
