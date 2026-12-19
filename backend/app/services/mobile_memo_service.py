"""
移动端随身灵感闪记与局域网 P2P 漫游服务 (Mobile Memo & P2P Sync Service)
解决作者通勤、床头、随身灵感闪现时无法快速无缝同步至桌面端作品灵感库的痛点。
支持：
- 局域网端对端（P2P）零公网中转同步
- 闪记卡片本地 SQLite 持久化
- 一键合并至小说主工程灵感暂存箱与世界观库
"""

import sqlite3
import json
import os
import time
import logging
from typing import Dict, Any, List, Optional
from app.core import paths as _paths

logger = logging.getLogger(__name__)


def _get_db():
    db_path = str(_paths.DATABASE_PATH)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.row_factory = sqlite3.Row
    return conn


def init_mobile_memo_db():
    """初始化移动端闪记灵感表"""
    conn = _get_db()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mobile_inspiration_memos (
        memo_id TEXT PRIMARY KEY,
        novel_id TEXT,
        chapter_id TEXT,
        title TEXT NOT NULL,
        category TEXT DEFAULT 'plot',
        content TEXT NOT NULL,
        tags TEXT,
        created_at TEXT,
        synced_at TEXT,
        merged_to_novel INTEGER DEFAULT 0
    )
    """)
    # 平滑迁移已存在表缺少 chapter_id 字段的情况
    try:
        cursor.execute("ALTER TABLE mobile_inspiration_memos ADD COLUMN chapter_id TEXT")
    except Exception as e_col:
        logger.debug(f"[MobileMemo] chapter_id 字段已存在或无需迁移: {e_col}")
    conn.commit()
    conn.close()


try:
    init_mobile_memo_db()
except Exception as e:
    logger.debug(f"[MobileMemo] 模块加载期跳过即时建表: {e}")


class MobileMemoService:
    """移动端闪记与漫游同步服务"""

    @classmethod
    def save_memo(cls, memo: Dict[str, Any]) -> Dict[str, Any]:
        """保存单条闪记"""
        conn = _get_db()
        cursor = conn.cursor()
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        memo_id = memo.get("memo_id") or f"memo_{int(time.time()*1000)}"
        tags_str = json.dumps(memo.get("tags") or [], ensure_ascii=False)

        cursor.execute("""
        INSERT OR REPLACE INTO mobile_inspiration_memos 
        (memo_id, novel_id, title, category, content, tags, created_at, synced_at, merged_to_novel)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            memo_id,
            memo.get("novel_id") or "",
            memo.get("title") or "未命名灵感闪记",
            memo.get("category") or "plot",
            memo.get("content") or "",
            tags_str,
            memo.get("created_at") or now,
            now,
            1 if memo.get("merged_to_novel") else 0
        ))
        conn.commit()
        conn.close()
        memo["memo_id"] = memo_id
        return memo

    @classmethod
    def list_memos(cls, novel_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """获取闪记灵感列表"""
        conn = _get_db()
        cursor = conn.cursor()
        if novel_id:
            cursor.execute("""
            SELECT * FROM mobile_inspiration_memos 
            WHERE novel_id = ? OR novel_id = '' OR novel_id IS NULL
            ORDER BY created_at DESC LIMIT ?
            """, (novel_id, limit))
        else:
            cursor.execute("""
            SELECT * FROM mobile_inspiration_memos 
            ORDER BY created_at DESC LIMIT ?
            """, (limit,))
        rows = cursor.fetchall()
        conn.close()

        res = []
        for r in rows:
            tags = []
            try:
                tags = json.loads(r["tags"]) if r["tags"] else []
            except Exception as e_tag:
                logger.debug(f"[MobileMemo] 解析标签失败: {e_tag}")
            res.append({
                "memo_id": r["memo_id"],
                "novel_id": r["novel_id"],
                "title": r["title"],
                "category": r["category"],
                "content": r["content"],
                "tags": tags,
                "created_at": r["created_at"],
                "synced_at": r["synced_at"],
                "merged_to_novel": bool(r["merged_to_novel"])
            })
        return res

    @classmethod
    def batch_sync_from_mobile(cls, memos: List[Dict[str, Any]]) -> Dict[str, Any]:
        """手机端批量同步灵感至电脑端"""
        added_count = 0
        updated_count = 0
        for m in memos:
            if not m.get("content") and not m.get("title"):
                continue
            cls.save_memo(m)
            added_count += 1

        return {
            "success": True,
            "synced_count": added_count,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
        }

    @classmethod
    async def merge_to_novel_inspiration(
        cls,
        memo_id: str,
        target_novel_id: str,
        chapter_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """将移动端闪记真并入灵感箱（inspiration_objects），成功后才标记已合并。

        旧实现先标记 merged 再尝试写一个不存在的函数、失败吞掉照样报成功（批1D 修）。
        external_id=memo_id 幂等：重复并入不重复建。
        """
        conn = _get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM mobile_inspiration_memos WHERE memo_id = ?", (memo_id,))
        row = cursor.fetchone()
        conn.close()
        if not row:
            return {"success": False, "message": "未找到该灵感闪记"}

        from app.services.inspiration_box_service import create_inspiration

        note_parts = [f"手机闪记并入（作品 {target_novel_id}）"]
        if chapter_id:
            note_parts.append(f"挂接章节 {chapter_id}")
        if row["category"]:
            note_parts.append(f"分类 {row['category']}")
        created = await create_inspiration(
            title=row["title"] or "未命名灵感闪记",
            source_type="mobile_memo",
            user_note="；".join(note_parts),
            evidence=[{"raw_text": row["content"] or row["title"] or "（空）"}],
            run_interpret=False,
            source_work=str(target_novel_id or ""),
            external_id=f"mobile_memo:{memo_id}",
        )
        if not created.get("id"):
            return {"success": False, "message": "灵感箱写入未返回 id，未标记合并"}

        conn = _get_db()
        cursor = conn.cursor()
        cursor.execute("""
        UPDATE mobile_inspiration_memos
        SET merged_to_novel = 1, novel_id = ?, chapter_id = ?
        WHERE memo_id = ?
        """, (target_novel_id, chapter_id, memo_id))
        conn.commit()
        conn.close()
        return {
            "success": True,
            "memo_id": memo_id,
            "novel_id": target_novel_id,
            "inspiration_id": created["id"],
            "already_existed": bool(created.get("exists")),
            "message": "已并入灵感箱",
        }
