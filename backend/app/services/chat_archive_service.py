"""
chat_archive_service.py — 会话磁盘归档（备份）+ 真源落库入口

批4 P1-3：会话单一真源是服务端 chat_sessions/chat_messages
（app.core.session_canonical）；本模块的磁盘 JSON/MD 只是人类可读备份。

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
    scope_key: str = "global",
    turn_key: str = "",
    meta: Optional[dict] = None,
    db_path: Any = None,
) -> bool:
    """一轮对话落会话单一真源（chat_sessions/chat_messages，批4 P1-3）。

    幂等：turn_key 相同重复调用不重复落行（msg_key 唯一）；
    磁盘归档（flush_session）只是人类可读备份，不是真源。
    session_id 为空返回 False；失败只记日志，绝不抛给对话链路。
    """
    import asyncio

    from app.core.session_canonical import persist_turn_sync

    return await asyncio.to_thread(
        persist_turn_sync, str(session_id or ""), user_message,
        assistant_message, novel_id=novel_id, title=title, model=model,
        scope_key=scope_key, turn_key=turn_key, meta=meta, db_path=db_path)
