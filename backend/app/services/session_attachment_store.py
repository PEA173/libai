"""全站通用会话大文本附件托管库（SQLite）

解决「大内容投喂」场景（长 TXT / 大纲 / 多章参考正文 / 超长粘贴）被硬截断或撑爆模型上下文的问题：
- 全文无上限落盘到独立 SQLite（`data/session_attachments.db`），不锁主库；
- 自动提取章节/标题目录（TOC）与首尾摘录，主对话只注入高密度骨架；
- 配合 `read_session_attachment` / `search_session_attachment` 两个只读 AI 工具按需精准翻阅任意段落。
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[str] = set()

_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s+.{1,60}|第\s*[0-9一二三四五六七八九十百千万零两]+\s*[章回节卷集幕][^\n]{0,50}|【[^】\n]{2,40}】)\s*$",
    re.MULTILINE,
)

_DEFAULT_SEGMENT_SIZE = 4000
_MAX_READ_CHARS = 12000


def _resolve_db_path(db_path: Optional[str] = None) -> str:
    if db_path:
        return db_path
    try:
        from app.core.paths import DATA_DIR
        base = str(DATA_DIR)
    except Exception:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "session_attachments.db")


def _get_conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = _resolve_db_path(db_path)
    conn = sqlite3.connect(path, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if path not in _INITIALIZED_PATHS:
        with _LOCK:
            if path not in _INITIALIZED_PATHS:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS session_attachments (
                        id TEXT PRIMARY KEY,
                        session_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        content TEXT NOT NULL,
                        total_chars INTEGER NOT NULL,
                        created_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_session_attachments_sid ON session_attachments(session_id, created_at DESC)"
                )
                conn.commit()
                _INITIALIZED_PATHS.add(path)
    return conn


def extract_toc(content: str, max_entries: int = 50) -> List[Dict[str, Any]]:
    """提取文本结构目录（优先识别章节/标题，无标题时按 4000 字切分虚拟段）。"""
    text = content or ""
    entries: List[Dict[str, Any]] = []
    for m in _HEADING_RE.finditer(text):
        title = m.group(0).strip()
        if title:
            entries.append({"title": title[:60], "char_offset": m.start()})
        if len(entries) >= max_entries:
            break
    if entries:
        return entries

    # 无明显标题：按固定步长生成虚拟分段索引，方便 AI 按偏移翻阅
    total = len(text)
    if total == 0:
        return []
    step = max(_DEFAULT_SEGMENT_SIZE, total // max(1, min(max_entries, 25)))
    idx = 0
    seg_no = 1
    while idx < total and len(entries) < max_entries:
        preview = re.sub(r"\s+", " ", text[idx:idx + 40]).strip()
        entries.append({
            "title": f"第 {seg_no} 段（{idx}~{min(total, idx + step)} 字）：{preview}",
            "char_offset": idx,
        })
        idx += step
        seg_no += 1
    return entries


def save_attachment(
    session_id: str,
    name: str,
    content: str,
    *,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """将完整大文本落盘，返回供主对话使用的轻量元数据与目录骨架。"""
    sid = str(session_id or "default").strip() or "default"
    safe_name = str(name or "大文本资料.txt").strip()[:120] or "大文本资料.txt"
    text = str(content or "")
    att_id = f"att_{uuid.uuid4().hex[:12]}"
    now_ts = time.time()

    conn = _get_conn(db_path)
    try:
        with _LOCK:
            conn.execute(
                """
                INSERT INTO session_attachments (id, session_id, name, content, total_chars, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (att_id, sid, safe_name, text, len(text), now_ts),
            )
            conn.commit()
    finally:
        conn.close()

    toc = extract_toc(text, max_entries=40)
    opening_excerpt = text[:2000].strip()
    tail_excerpt = text[-800:].strip() if len(text) > 2800 else ""
    return {
        "attachment_id": att_id,
        "session_id": sid,
        "name": safe_name,
        "total_chars": len(text),
        "segment_count": max(1, (len(text) + _DEFAULT_SEGMENT_SIZE - 1) // _DEFAULT_SEGMENT_SIZE),
        "toc": toc,
        "opening_excerpt": opening_excerpt,
        "tail_excerpt": tail_excerpt,
    }


def read_attachment_range(
    attachment_id: str,
    *,
    start_char: int = 0,
    length: int = 8000,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """按字符偏移精准读取已托管大文本片段（单次上限 12,000 字）。"""
    att_id = str(attachment_id or "").strip()
    if not att_id:
        return {"error": "请提供 attachment_id"}
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT id, session_id, name, content, total_chars FROM session_attachments WHERE id = ?",
            (att_id,),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return {"error": f"未找到已托管的大文本附件: {att_id}"}

    content = str(row["content"] or "")
    total = len(content)
    start = max(0, min(total, int(start_char or 0)))
    req_len = max(500, min(_MAX_READ_CHARS, int(length or 8000)))
    end = min(total, start + req_len)
    return {
        "attachment_id": row["id"],
        "name": row["name"],
        "total_chars": total,
        "start_char": start,
        "end_char": end,
        "has_more": end < total,
        "next_start_char": end if end < total else None,
        "content": content[start:end],
    }


def search_attachment(
    query: str,
    *,
    attachment_id: str = "",
    session_id: str = "",
    limit: int = 8,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """在指定附件或当前会话全部已托管附件中按关键词检索，返回精确偏移与上下文摘录。"""
    q = str(query or "").strip()
    if not q:
        return {"error": "请提供检索关键词 query"}
    att_id = str(attachment_id or "").strip()
    sid = str(session_id or "").strip()
    if not att_id and not sid:
        return {"error": "请至少提供 attachment_id 或 session_id"}

    conn = _get_conn(db_path)
    try:
        if att_id:
            rows = conn.execute(
                "SELECT id, name, content FROM session_attachments WHERE id = ?",
                (att_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, name, content FROM session_attachments WHERE session_id = ? ORDER BY created_at DESC LIMIT 20",
                (sid,),
            ).fetchall()
    finally:
        conn.close()

    max_hits = max(1, min(15, int(limit or 8)))
    hits: List[Dict[str, Any]] = []
    q_low = q.lower()
    for row in rows:
        text = str(row["content"] or "")
        text_low = text.lower()
        pos = 0
        while len(hits) < max_hits:
            idx = text_low.find(q_low, pos)
            if idx < 0:
                break
            left = max(0, idx - 120)
            right = min(len(text), idx + len(q) + 220)
            hits.append({
                "attachment_id": row["id"],
                "name": row["name"],
                "char_offset": idx,
                "snippet": text[left:right].strip(),
            })
            pos = idx + max(len(q), 240)
        if len(hits) >= max_hits:
            break

    return {
        "query": q,
        "hit_count": len(hits),
        "hits": hits,
    }


def format_attachment_stub(meta: Dict[str, Any]) -> str:
    """将已托管大文本的元数据格式化为简洁、可翻阅的上下文提示块。"""
    att_id = meta.get("attachment_id", "")
    name = meta.get("name", "大文本资料")
    total_chars = int(meta.get("total_chars") or 0)
    toc = meta.get("toc") or []
    opening = str(meta.get("opening_excerpt") or "").strip()
    tail = str(meta.get("tail_excerpt") or "").strip()

    lines = [
        f"【已托管大文本资料 - {name}（全文共 {total_chars:,} 字，未截断，已完整存入附件库）】",
        f"- 附件 ID：`{att_id}`",
        "- 翻阅方式：如需核对细节/中间段落/具体台词，请直接调用只读工具 "
        f"`read_session_attachment(attachment_id=\"{att_id}\", start_char=偏移, length=8000)` "
        f"或 `search_session_attachment(attachment_id=\"{att_id}\", query=\"关键词\")`。",
    ]
    if toc:
        toc_preview = "\n".join(
            f"  - [{item.get('char_offset', 0)}字] {item.get('title', '')}"
            for item in toc[:30]
        )
        lines.append(f"- 结构目录（前 {min(len(toc), 30)}/{len(toc)} 项）：\n{toc_preview}")
    if opening:
        lines.append(f"- 开头摘录（前 {len(opening)} 字）：\n{opening}")
    if tail:
        lines.append(f"- 结尾摘录（末 {len(tail)} 字）：\n{tail}")
    return "\n".join(lines)
