"""
梨最好食小说创作软件 - 跨会话记忆服务
实现群聊讨论的长期记忆：提取共识、争议点、待解决问题，在新会话中注入。
"""

import json
import logging
import re
import time
from typing import Dict, List, Optional

from app.core.database import get_db
from app.core.llm_helper import (
    call_llm, load_model_config, get_model_credentials, get_active_model_id,
)

logger = logging.getLogger(__name__)


import aiosqlite
from app.core.paths import DATABASE_PATH


async def _get_db_conn() -> aiosqlite.Connection:
    """直接获取数据库连接（非 FastPI 上下文使用）"""
    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await db.execute("PRAGMA busy_timeout=30000;")
    return db


# 期望列 → DDL（用于老库补齐；CREATE TABLE IF NOT EXISTS 不会给已存在的表加列）
# 注意：SQLite 的 ALTER TABLE ADD COLUMN 不接受非常量默认值，故时间戳列不加 DEFAULT。
_MEMORY_COLUMNS_DDL: Dict[str, str] = {
    "key_facts": "TEXT",
    "consensus": "TEXT",
    "controversies": "TEXT",
    "unsolved_questions": "TEXT",
    "summary": "TEXT",
    "participant_stances": "TEXT",
    "message_count": "INTEGER DEFAULT 0",
    "created_at": "TIMESTAMP",
    "updated_at": "TIMESTAMP",
}


async def _ensure_memory_columns(db: "aiosqlite.Connection") -> List[str]:
    """补齐 cross_session_memory 缺失的列（幂等）。

    背景：CREATE TABLE IF NOT EXISTS 只保证表存在，**不会**给已存在的老表补列。
    历史库因此缺 summary 等列，导致 /api/ai/group/memory/list 报 no such column: summary。
    此处按 PRAGMA table_info 逐列比对，缺什么补什么。
    """
    cursor = await db.execute("PRAGMA table_info(cross_session_memory)")
    rows = await cursor.fetchall()
    existing = {row[1] for row in rows}
    added: List[str] = []
    for name, ddl in _MEMORY_COLUMNS_DDL.items():
        if name in existing:
            continue
        await db.execute(f"ALTER TABLE cross_session_memory ADD COLUMN {name} {ddl}")
        added.append(name)
    return added


async def init_memory_table():
    """初始化跨会话记忆表（含老库补列）"""
    db = await _get_db_conn()
    try:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS cross_session_memory (
                id TEXT PRIMARY KEY,
                topic_group TEXT NOT NULL,
                key_facts TEXT,
                consensus TEXT,
                controversies TEXT,
                unsolved_questions TEXT,
                summary TEXT,
                participant_stances TEXT,
                message_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_memory_topic ON cross_session_memory(topic_group)
        """)
        added = await _ensure_memory_columns(db)
        await db.commit()
        if added:
            logger.warning(
                "[跨会话记忆] 老库 schema 漂移已修复，补齐列: %s", ", ".join(added)
            )
    finally:
        await db.close()


async def extract_session_memory(conversation_history: List[Dict]) -> Dict:
    """
    从群聊历史中提取关键记忆（共识、争议、待解决问题）。
    优先调用 LLM 提取，失败时降级为简单文本截取。
    """
    if not conversation_history or len(conversation_history) < 2:
        return {"consensus": [], "controversies": [], "todos": [], "summary": ""}

    # 准备发言内容（跳过错误和空消息）
    messages_text = []
    for entry in conversation_history:
        if entry.get("role") == "user":
            messages_text.append(f"用户: {entry['content'][:200]}")
        elif entry.get("status") == "success" and entry.get("content"):
            speaker = entry.get("model_name", "模型")
            messages_text.append(f"{speaker}: {entry['content'][:200]}")

    if not messages_text:
        return {"consensus": [], "controversies": [], "todos": [], "summary": ""}

    full_text = "\n".join(messages_text)

    # 尝试调用 LLM 提取记忆
    prompt = f"""请从以下讨论记录中提取关键信息，以 JSON 格式返回：
{{
    "consensus": ["已达成共识的观点1", "观点2"],
    "controversies": ["存在争议的问题1", "问题2"],
    "todos": ["待解决的未完成问题1"],
    "summary": "整体讨论的50字摘要"
}}

讨论记录：
{full_text[:3000]}

请只返回 JSON，不要其他内容。"""

    try:
        config = load_model_config()
        # P1：账本迁移后模型行不再带 apiKey，旧逻辑永远找不到模型、静默降级。
        # 改为优先 Active Model 的云端模型，密钥交给统一网关解析。
        local_providers = {"ollama", "local", "local-engine"}
        enabled_models = [m for m in config.get("models", []) if m.get("enabled", True)]
        active_id = get_active_model_id()
        candidate = next(
            (m for m in enabled_models
             if m.get("id") == active_id and m.get("provider") not in local_providers),
            None,
        )
        if candidate is None:
            candidate = next(
                (m for m in enabled_models if m.get("provider") not in local_providers),
                None,
            )
        if candidate is None:
            return _simple_extract(conversation_history)

        provider = str(candidate.get("provider") or "")
        model_id = candidate.get("modelId") or candidate.get("id") or ""
        if not model_id:
            return _simple_extract(conversation_history)
        api_key, base_url, actual_model = get_model_credentials(provider, model_id)

        content = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            model=actual_model or model_id,
            provider=provider,
            temperature=0.3,
            max_tokens=600,
            api_key=api_key,
            base_url=base_url,
            skip_auto_injection=True,
        )

        # 解析 JSON（兼容推理模型 <think>...</think> 与代码块包裹）
        if content:
            cleaned = re.sub(r"<think>[\s\S]*?</think>", "", content, flags=re.IGNORECASE).strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()
            if not cleaned.startswith("{"):
                m_json = re.search(r"\{[\s\S]*\}", cleaned)
                if m_json:
                    cleaned = m_json.group(0)

            result = json.loads(cleaned)
            return {
                "consensus": result.get("consensus", [])[:3],
                "controversies": result.get("controversies", [])[:3],
                "todos": result.get("todos", [])[:3],
                "summary": result.get("summary", "")[:100],
            }
    except Exception as e:
        logger.warning(f"[跨会话记忆] LLM 提取失败，降级为简单截取: {e}")

    return _simple_extract(conversation_history)


def _simple_extract(history: List[Dict]) -> Dict:
    """降级策略：简单截取每条发言的第一句作为摘要"""
    summaries = []
    for entry in history[1:]:
        if entry.get("status") != "success" or not entry.get("content"):
            continue
        speaker = entry.get("model_name", "模型")
        first_sentence = entry["content"].split("。")[0][:60]
        summaries.append(f"{speaker}: {first_sentence}")

    return {
        "consensus": [],
        "controversies": [],
        "todos": [],
        "summary": " | ".join(summaries)[:200] if summaries else "",
    }


async def save_memory(topic_group: str, memory: Dict, message_count: int = 0):
    """保存记忆到数据库"""
    await init_memory_table()
    db = await _get_db_conn()
    try:
        # 检查是否已有同主题的记忆
        cursor = await db.execute(
            "SELECT id, message_count FROM cross_session_memory WHERE topic_group = ? ORDER BY updated_at DESC LIMIT 1",
            (topic_group,)
        )
        existing = await cursor.fetchone()

        if existing:
            # 更新现有记忆
            memory_id = existing[0]
            await db.execute("""
                UPDATE cross_session_memory
                SET consensus = ?, controversies = ?, unsolved_questions = ?, summary = ?,
                    message_count = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                json.dumps(memory.get("consensus", []), ensure_ascii=False),
                json.dumps(memory.get("controversies", []), ensure_ascii=False),
                json.dumps(memory.get("todos", []), ensure_ascii=False),
                memory.get("summary", ""),
                message_count,
                memory_id,
            ))
        else:
            # 新建记忆
            import uuid
            memory_id = str(uuid.uuid4())
            await db.execute("""
                INSERT INTO cross_session_memory
                (id, topic_group, consensus, controversies, unsolved_questions, summary, message_count)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                memory_id, topic_group,
                json.dumps(memory.get("consensus", []), ensure_ascii=False),
                json.dumps(memory.get("controversies", []), ensure_ascii=False),
                json.dumps(memory.get("todos", []), ensure_ascii=False),
                memory.get("summary", ""),
                message_count,
            ))

        await db.commit()
        logger.info(f"[跨会话记忆] 已保存记忆: topic={topic_group}, id={memory_id}")
        return memory_id
    finally:
        await db.close()


async def load_memory(topic_group: str) -> Optional[Dict]:
    """加载指定主题的跨会话记忆"""
    await init_memory_table()
    db = await _get_db_conn()
    try:
        cursor = await db.execute(
            "SELECT consensus, controversies, unsolved_questions, summary, message_count, updated_at FROM cross_session_memory WHERE topic_group = ? ORDER BY updated_at DESC LIMIT 1",
            (topic_group,)
        )
        row = await cursor.fetchone()
        if not row:
            return None

        return {
            "consensus": json.loads(row[0]) if row[0] else [],
            "controversies": json.loads(row[1]) if row[1] else [],
            "todos": json.loads(row[2]) if row[2] else [],
            "summary": row[3] if row[3] else "",
            "message_count": row[4],
            "updated_at": row[5],
        }
    finally:
        await db.close()


def build_memory_prompt(memory: Dict) -> str:
    """将记忆注入为系统提示"""
    parts = ["【跨会话记忆】（来自之前的讨论）"]

    if memory.get("consensus"):
        parts.append(f"已达成共识：{', '.join(memory['consensus'])}")
    if memory.get("controversies"):
        parts.append(f"存在争议：{', '.join(memory['controversies'])}")
    if memory.get("todos"):
        parts.append(f"待解决问题：{', '.join(memory['todos'])}")

    parts.append("请基于以上背景继续讨论，可以引用之前的共识，也可以针对争议点提出新见解。")
    return "\n".join(parts)


async def list_all_memories(limit: int = 20) -> List[Dict]:
    """列出所有跨会话记忆（用于记忆胶囊 UI）"""
    await init_memory_table()
    db = await _get_db_conn()
    try:
        cursor = await db.execute(
            "SELECT topic_group, consensus, controversies, unsolved_questions, summary, message_count, updated_at FROM cross_session_memory ORDER BY updated_at DESC LIMIT ?",
            (limit,)
        )
        rows = await cursor.fetchall()

        result = []
        for row in rows:
            result.append({
                "topic_group": row[0],
                "consensus": json.loads(row[1]) if row[1] else [],
                "controversies": json.loads(row[2]) if row[2] else [],
                "todos": json.loads(row[3]) if row[3] else [],
                "summary": row[4] if row[4] else "",
                "message_count": row[5],
                "updated_at": row[6],
            })
        return result
    finally:
        await db.close()
