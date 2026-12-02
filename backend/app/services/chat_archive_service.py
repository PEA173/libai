"""
chat_archive_service.py — 单书专属文件夹持久化对话（Local-First）

设计理念:
  对话上下文不再仅依赖前端 localStorage，落盘到书籍专属工作区目录:
      .novel_assistant/novels/{novel_id}/chats/
        ├── index.json               # 会话索引（元数据、更新时间）
        ├── chat_{session_id}.json   # 单个会话的完整上下文
        └── chat_{session_id}.md     # 自动同步的人类可读 Markdown 备份
  - 无 novel_id 的全局会话归档到 novels/global/chats/
"""

import json
import re
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 归档根目录：项目根目录下的 .novel_assistant/novels/（与 skills 同级）
from app.core.paths import ROOT_DIR
ARCHIVE_ROOT = ROOT_DIR.parent / ".novel_assistant" / "novels"


def _sanitize_id(raw: str) -> str:
    """会话/小说 ID 只允许安全字符，防止路径穿越"""
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(raw))[:80] or "unknown"


def _novel_dir(novel_id: Any) -> Path:
    key = _sanitize_id(novel_id) if novel_id not in (None, "", 0, "0") else "global"
    return ARCHIVE_ROOT / key / "chats"


def _index_path(novel_id: Any) -> Path:
    return _novel_dir(novel_id) / "index.json"


def _load_index(novel_id: Any) -> dict:
    path = _index_path(novel_id)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"[ChatArchive] index.json 读取失败，重建: {e}")
    return {"sessions": {}}


def _save_index(novel_id: Any, index: dict) -> None:
    path = _index_path(novel_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _render_markdown(title: str, messages: list[dict]) -> str:
    """将会话渲染为人类可读的 Markdown 备份"""
    lines = [
        f"# {title or '对话归档'}",
        f"\n> 归档时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "\n---\n",
    ]
    role_names = {"user": "我", "assistant": "AI", "system": "系统"}
    for msg in messages:
        role = role_names.get(msg.get("role", ""), msg.get("role", "?"))
        ts = msg.get("timestamp", "")
        lines.append(f"## {role} {f'({ts})' if ts else ''}\n")
        lines.append(f"{msg.get('content', '')}\n")
        lines.append("---\n")
    return "\n".join(lines)


def flush_session(
    novel_id: Any,
    session_id: str,
    title: str,
    messages: list[dict],
    model: str = "",
) -> dict:
    """
    将会话完整上下文落盘（JSON + Markdown + index 更新）。
    幂等：同一 session_id 重复 flush 覆盖写入。
    返回归档结果元数据。
    """
    sid = _sanitize_id(session_id)
    chat_dir = _novel_dir(novel_id)
    chat_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now().isoformat()
    payload = {
        "session_id": sid,
        "novel_id": str(novel_id) if novel_id not in (None, "") else "global",
        "title": title or "未命名对话",
        "model": model,
        "message_count": len(messages),
        "archived_at": now,
        "messages": messages,
    }

    json_path = chat_dir / f"chat_{sid}.json"
    md_path = chat_dir / f"chat_{sid}.md"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(_render_markdown(title, messages), encoding="utf-8")

    # 更新索引（保留已有的记忆提取进度）
    index = _load_index(novel_id)
    prev = index["sessions"].get(sid, {})
    index["sessions"][sid] = {
        "session_id": sid,
        "title": title or "未命名对话",
        "model": model,
        "message_count": len(messages),
        "created_at": prev.get("created_at", now),
        "updated_at": now,
    }
    _save_index(novel_id, index)

    logger.info(f"[ChatArchive] 会话已落盘: novel={novel_id} session={sid} msgs={len(messages)}")
    return {"session_id": sid, "path": str(json_path), "message_count": len(messages)}


def list_archived_sessions(novel_id: Any) -> list[dict]:
    """列出某书的全部归档会话元数据（按更新时间倒序）"""
    index = _load_index(novel_id)
    sessions = list(index.get("sessions", {}).values())
    sessions.sort(key=lambda s: s.get("updated_at", ""), reverse=True)
    return sessions


def load_archived_session(novel_id: Any, session_id: str) -> Optional[dict]:
    """按需重构载入任一历史会话的完整上下文"""
    sid = _sanitize_id(session_id)
    json_path = _novel_dir(novel_id) / f"chat_{sid}.json"
    if not json_path.exists():
        return None
    try:
        return json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.error(f"[ChatArchive] 会话载入失败 {sid}: {e}")
        return None


def delete_session(novel_id: Any, session_id: str) -> dict:
    """
    删除归档会话（JSON + MD + index 条目）。
    幂等：会话不存在时静默返回成功。
    """
    sid = _sanitize_id(session_id)
    chat_dir = _novel_dir(novel_id)
    json_path = chat_dir / f"chat_{sid}.json"
    md_path = chat_dir / f"chat_{sid}.md"

    deleted_files = []
    for path in (json_path, md_path):
        if path.exists():
            try:
                path.unlink()
                deleted_files.append(path.name)
            except OSError as e:
                logger.warning(f"[ChatArchive] 删除文件失败 {path}: {e}")

    # 从 index.json 移除条目
    index = _load_index(novel_id)
    if sid in index.get("sessions", {}):
        del index["sessions"][sid]
        _save_index(novel_id, index)

    logger.info(f"[ChatArchive] 会话已删除: novel={novel_id} session={sid} files={deleted_files}")
    return {"session_id": sid, "deleted_files": deleted_files}


async def persist_chat_turn(
    session_id: Any,
    user_message: str,
    assistant_message: str,
    novel_id: Optional[str] = None,
    title: str = "",
    model: str = "",
) -> bool:
    """服务端会话收编（P1 基座）：把一轮对话（用户提问 + 助手回答）写入 SQLite。

    chat_sessions 主键是自增整数而前端会话键是 uuid——用 session_key 列映射前端键，
    消息行仍挂内部 id（外键不变）。这是「会话真相收编服务端」的第一步：
    有了服务端逐轮流水，P3 才能做服务端续聊与跨端历史。

    纪律：
      - session_id 为空 → 返回 False（前端没接入服务端会话就不落库，不编造）；
      - 持久化是旁路：任何失败只记日志返回 False，绝不抛给对话链路。
    """
    key = str(session_id or "").strip()
    if not key or not (user_message or "").strip() or not (assistant_message or "").strip():
        return False
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            now = datetime.now().isoformat()
            cursor = await db.execute(
                "SELECT id FROM chat_sessions WHERE session_key = ?", (key,)
            )
            row = await cursor.fetchone()
            if row:
                chat_pk = row[0]
            else:
                cursor = await db.execute(
                    "INSERT INTO chat_sessions (title, novel_id, model, session_key, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (title or "新对话", novel_id, model or "", key, now, now),
                )
                chat_pk = cursor.lastrowid
            for role, content in (("user", user_message), ("assistant", assistant_message)):
                await db.execute(
                    "INSERT INTO chat_messages (session_id, role, content, model, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (chat_pk, role, content, model or "", now),
                )
            await db.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, chat_pk)
            )
            await db.commit()
            return True
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[ChatPersist] 会话轮次落库失败（旁路，不影响对话）: {e}")
        return False
