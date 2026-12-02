"""G-009 RAG enable 配置 — 最小字段，复用现有 app_settings 持久化

WriterHelper F-032 契约：vector_config.enabled true/false 可开关 RAG，默认 false（enabled=false, embedding_model=null）
现有复用：reader_v2 app_settings 表（同 llm_mode/cloud_provider 复用路径），key="rag_enabled"
默认：false（缺失/失败回退 false，与 WriterHelper 默认关闭一致；仅显式 PUT true 后进入 content/plot RAG）
不新增 Vector Store / RAG Pipeline / Config Store，仅新增单字段
"""
import logging

logger = logging.getLogger(__name__)

_RAG_KEY = "rag_enabled"
_DEFAULT_ENABLED = False


async def is_rag_enabled() -> bool:
    """读取 RAG 开关，缺失/失败回退 false（WriterHelper 默认关闭）"""
    try:
        from app.reader_v2.db.sqlite_db import get_connection
        conn = await get_connection()
        try:
            cur = await conn.execute("SELECT value FROM app_settings WHERE key=?", (_RAG_KEY,))
            row = await cur.fetchone()
            if row is None:
                return _DEFAULT_ENABLED
            val = str(row[0]).strip().lower() if row[0] is not None else ""
            if val in ("1", "true", "enabled", "yes", "on"):
                return True
            if val in ("0", "false", "disabled", "no", "off"):
                return False
            return _DEFAULT_ENABLED
        finally:
            await conn.close()
    except Exception as e:
        logger.debug(f"[RAG] is_rag_enabled 读取失败，默认 {_DEFAULT_ENABLED}: {e}")
        return _DEFAULT_ENABLED


async def set_rag_enabled(enabled: bool) -> None:
    """写入 RAG 开关"""
    try:
        from app.reader_v2.db.sqlite_db import get_connection
        conn = await get_connection()
        try:
            val = "1" if enabled else "0"
            await conn.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, datetime('now')) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (_RAG_KEY, val),
            )
            await conn.commit()
        finally:
            await conn.close()
    except Exception as e:
        logger.warning(f"[RAG] set_rag_enabled 失败: {e}")
        raise
