"""sync_service.py — 多平台榜单统一同步与调度执行服务（P1/P2 六平台账本）。

职责：
1. 统一调度各个平台的榜单适配器（qimao, jjwxc, 等）；
2. 抓取数据并幂等落库 crawler.db（daily_ranking_snapshots + ranking_books）；
3. 记录健康门遥测证据（record_dryrun）；
4. 提供多平台一键全量采集方法 sync_all_active_sources，供定时任务调度器与 API 共同调用。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.paths import CRAWLER_DB_PATH
from app.services.ranking_sources.registry import get_source, normalize_platform_id
from app.services.ranking_sources.status import record_dryrun

logger = logging.getLogger(__name__)


class SyncError(RuntimeError):
    """同步抓取或落库异常"""


def _migrate_table_columns(
    cur: sqlite3.Cursor,
    table: str,
    columns: List[tuple],
) -> None:
    """幂等补齐表缺失列，兼容由旧版或主初始化脚本创建的 crawler.db。"""
    existing = {row[1] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    for col, col_def in columns:
        if col not in existing:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def _ensure_tables(cur: sqlite3.Cursor) -> None:
    """确保两张核心表在任何空库或历史旧库中自愈存在且字段齐全"""
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS daily_ranking_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_date DATE NOT NULL DEFAULT (date('now')),
            platform VARCHAR(50) NOT NULL,
            channel VARCHAR(20) NOT NULL CHECK (channel IN ('male', 'female', 'all', 'mixed')),
            board_name VARCHAR(50) NOT NULL,
            category_name VARCHAR(50) NOT NULL,
            book_id VARCHAR(100) NOT NULL,
            title VARCHAR(255) NOT NULL,
            author_name VARCHAR(100) NOT NULL DEFAULT '',
            synopsis TEXT DEFAULT '',
            tags TEXT DEFAULT '[]',
            current_rank INT NOT NULL,
            yesterday_rank INT,
            rank_delta INT DEFAULT 0,
            chapter_count INT DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            snapshot_at TIMESTAMP,
            fingerprint TEXT,
            fetched_at TIMESTAMP,
            source VARCHAR(40) DEFAULT 'html',
            list_key VARCHAR(80) DEFAULT '',
            param_signature VARCHAR(120) DEFAULT '',
            UNIQUE(snapshot_date, platform, channel, board_name, category_name, list_key, book_id, param_signature)
        );
        CREATE TABLE IF NOT EXISTS ranking_books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id VARCHAR(100) NOT NULL,
            rank INT,
            name VARCHAR(255) NOT NULL,
            author VARCHAR(100) DEFAULT '',
            category VARCHAR(50) DEFAULT '',
            sub_category VARCHAR(50) DEFAULT '',
            words INT DEFAULT 0,
            status VARCHAR(20) DEFAULT '',
            platform VARCHAR(50) NOT NULL DEFAULT 'fanqie',
            heat INT DEFAULT 0,
            heat_trend VARCHAR(10) DEFAULT '',
            weekly_clicks INT,
            collection_count INT DEFAULT 0,
            rating REAL DEFAULT 0.0,
            tags TEXT DEFAULT '[]',
            description TEXT DEFAULT '',
            cover_url TEXT DEFAULT '',
            rank_type VARCHAR(50) DEFAULT '',
            gender VARCHAR(10) DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            synopsis_hash TEXT,
            cover_url_hash TEXT,
            chapters_count INTEGER DEFAULT 0,
            avg_chapter_words INTEGER DEFAULT 0,
            last_chapter_title TEXT DEFAULT '',
            rank_pos_diff INTEGER DEFAULT 0,
            list_key VARCHAR(80) DEFAULT '',
            param_signature VARCHAR(120) DEFAULT '',
            source VARCHAR(40) DEFAULT 'fanqie_builtin',
            fetched_at TIMESTAMP,
            UNIQUE(platform, list_key, book_id, param_signature)
        );
    """)
    _migrate_table_columns(
        cur,
        "ranking_books",
        [
            ("list_key", "VARCHAR(80) DEFAULT ''"),
            ("param_signature", "VARCHAR(120) DEFAULT ''"),
            ("source", "VARCHAR(40) DEFAULT 'fanqie_builtin'"),
            ("fetched_at", "TIMESTAMP"),
            ("synopsis_hash", "TEXT"),
            ("cover_url_hash", "TEXT"),
            ("chapters_count", "INTEGER DEFAULT 0"),
            ("avg_chapter_words", "INTEGER DEFAULT 0"),
            ("last_chapter_title", "TEXT DEFAULT ''"),
            ("rank_pos_diff", "INTEGER DEFAULT 0"),
        ],
    )
    _migrate_table_columns(
        cur,
        "daily_ranking_snapshots",
        [
            ("snapshot_at", "TIMESTAMP"),
            ("fingerprint", "TEXT"),
            ("fetched_at", "TIMESTAMP"),
            ("source", "VARCHAR(40) DEFAULT 'html'"),
            ("list_key", "VARCHAR(80) DEFAULT ''"),
            ("param_signature", "VARCHAR(120) DEFAULT ''"),
        ],
    )


def _sync_source_list_blocking(
    platform: str,
    list_key: str,
    gender: str = "male",
) -> Dict[str, Any]:
    """在工作线程中执行同步抓取与 SQLite 落库，避免阻塞 FastAPI 主事件循环。"""
    norm_platform = normalize_platform_id(platform)
    src_def = get_source(norm_platform)
    if not src_def:
        raise SyncError(f"未登记平台: {platform}")
    platform = norm_platform

    lists = src_def.get("lists", [])
    list_def = next(
        (l for l in lists if l.get("list_key") == list_key or l.get("name") == list_key),
        None,
    )
    if not list_def:
        # 兼容常见同义榜名回退到该平台首榜或同义榜
        _NAME_FALLBACK = {
            "热销榜": ("changxiao", "hot", "totalpoints", "dianji"),
            "热门榜": ("dianji", "hot", "yuepiao"),
            "强推榜": ("tuijian", "qianzi", "koubei"),
            "新声榜": ("new", "xinshu", "xinshu_pk"),
            "反转榜": ("hot_search", "potential"),
            "甜宠榜": ("yan_value", "month"),
            "纯爱榜": ("season", "half"),
        }
        cand_keys = _NAME_FALLBACK.get(list_key, ())
        list_def = next((l for l in lists if l.get("list_key") in cand_keys), None)
    if not list_def:
        raise SyncError(f"{platform} 未登记榜单元型: {list_key}")
    list_key = list_def["list_key"]

    # 平台分派（5大核心平台 + 七猫）
    if platform == "qimao":
        from app.services.ranking_sources import qimao as adapter_mod

        books = adapter_mod.fetch_list(list_key, gender)
        channel = gender
        board_name = list_def["name"]
    elif platform == "jjwxc":
        from app.services.ranking_sources import jjwxc as adapter_mod

        books = adapter_mod.fetch_list(list_key)
        channel = "female"
        board_name = list_def["name"]
    elif platform == "qidian":
        from app.services.ranking_sources import qidian as adapter_mod

        books = adapter_mod.fetch_list(list_key, gender)
        channel = gender if gender in ("male", "female") else "male"
        board_name = list_def["name"]
    elif platform == "faloo":
        from app.services.ranking_sources import faloo as adapter_mod

        books = adapter_mod.fetch_list(list_key)
        channel = gender if gender in ("male", "female") else "male"
        board_name = list_def["name"]
    elif platform == "zhihu_yanyan":
        from app.services.ranking_sources import yanyan as adapter_mod

        books = adapter_mod.fetch_list(list_key, gender if gender in ("male", "female") else "female")
        channel = gender if gender in ("male", "female") else "female"
        board_name = list_def["name"]
    elif platform == "hongguo":
        from app.services.ranking_sources import hongguo as adapter_mod

        books = adapter_mod.fetch_list(list_key)
        channel = "all"
        board_name = list_def["name"]
    else:
        raise SyncError(f"平台 {platform} 的适配器尚未实装")

    today = datetime.now().strftime("%Y-%m-%d")
    now_iso = datetime.now().isoformat(timespec="seconds")
    inserted = 0

    con = sqlite3.connect(str(CRAWLER_DB_PATH), timeout=30.0)
    try:
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("PRAGMA busy_timeout=30000;")
        cur = con.cursor()
        _ensure_tables(cur)
        # 幂等写入：同平台、同频道、同榜单、同list_key、同日期先清理后写入
        cur.execute(
            "DELETE FROM daily_ranking_snapshots "
            "WHERE platform=? AND channel=? AND board_name=? AND list_key=? AND snapshot_date=?",
            (platform, channel, board_name, list_key, today),
        )
        cur.execute(
            "DELETE FROM ranking_books WHERE platform=? AND rank_type=? AND gender=?",
            (platform, board_name, channel),
        )

        # 去重：分页/榜单偶发重复行会让 snapshot 的唯一键冲突，整榜被判失败
        # （2026-12-09 实测：hongguo/ip_pool、dy_hot 因此每次同步都失败）。
        # 按 (book_id, category) 去重，配合 INSERT OR REPLACE 兜住跨批重复。
        seen_rows = set()
        unique_books = []
        for b in books:
            dedup_key = (str(b.get("book_id") or ""), str(b.get("category") or ""))
            if dedup_key in seen_rows:
                continue
            seen_rows.add(dedup_key)
            unique_books.append(b)
        books = unique_books

        for b in books:
            source_tag = b.get("source") or f"{platform}_html"
            tags_val = b.get("tags")
            if isinstance(tags_val, list):
                tags_json = json.dumps(tags_val, ensure_ascii=False)
            elif isinstance(tags_val, str) and tags_val.startswith("["):
                tags_json = tags_val
            else:
                tags_json = "[]"
            cover_url = str(b.get("cover_url") or "")
            cur.execute(
                """INSERT OR REPLACE INTO daily_ranking_snapshots
                   (snapshot_date, platform, channel, board_name, category_name, book_id,
                    title, author_name, synopsis, tags, current_rank, fetched_at, source, list_key, param_signature)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')""",
                (
                    today,
                    platform,
                    channel,
                    board_name,
                    b.get("category") or "未分类",
                    b["book_id"],
                    b["name"],
                    b.get("author") or "",
                    b.get("description") or "",
                    tags_json,
                    int(b["rank"]),
                    now_iso,
                    source_tag,
                    list_key,
                ),
            )

            # ranking_books 带有唯一约束 UNIQUE(platform, list_key, book_id, param_signature)
            cur.execute(
                """INSERT OR REPLACE INTO ranking_books
                   (book_id, rank, name, author, category, sub_category, words, status,
                    platform, heat, tags, description, cover_url, rank_type, gender, list_key, source, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    b["book_id"],
                    int(b["rank"]),
                    b["name"],
                    b.get("author") or "",
                    b.get("category") or "",
                    b.get("sub_category") or "",
                    b.get("words") or 0,
                    b.get("status") or "",
                    platform,
                    b.get("heat") or 0,
                    tags_json,
                    b.get("description") or "",
                    cover_url,
                    board_name,
                    channel,
                    list_key,
                    source_tag,
                    now_iso,
                ),
            )
            inserted += 1
        con.commit()
    finally:
        con.close()

    ev = record_dryrun(platform, ok=True, parse_rate=1.0, sample_count=len(books), list_key=list_key)
    logger.info(f"[{platform}] 榜单 {board_name}({list_key}) 同步完成，成功入库 {inserted} 本")

    return {
        "success": True,
        "platform": platform,
        "list_key": list_key,
        "board_name": board_name,
        "channel": channel,
        "inserted": inserted,
        "books": books,
        "snapshot_date": today,
        "ok_streak": ev.get("ok_streak"),
    }


async def sync_source_list(
    platform: str,
    list_key: str,
    gender: str = "male",
) -> Dict[str, Any]:
    """同步单个平台的单个榜单（通过 asyncio.to_thread 在后台线程执行，不阻塞主事件循环）。"""
    import asyncio

    # 番茄短故事：真实上游在 App 协议侧（fanqie_short_story），不走外部适配器线程
    if normalize_platform_id(platform) == "fanqie" and (
        str(list_key) in ("短故事|short", "短故事") or str(gender) == "short"
    ):
        from app.services.fanqie_short_story import sync_short_story_channel

        res = await sync_short_story_channel("婚姻家庭", limit=100)
        return {
            "success": bool(res.get("success")),
            "platform": "fanqie",
            "list_key": "短故事|short",
            "board_name": "短故事",
            "channel": "short",
            "inserted": int(res.get("total") or 0),
            "books": [],
            "snapshot_date": datetime.now().strftime("%Y-%m-%d"),
            "ok_streak": 0,
        }

    return await asyncio.to_thread(_sync_source_list_blocking, platform, list_key, gender)


async def sync_all_active_sources() -> Dict[str, Any]:
    """批量同步所有已支持的外部平台默认榜单（用于定时调度与手动全量同步）。

    支持平台：
    - 七猫：hot_date (male/female), new_date (male/female)
    - 晋江：totalpoints, qianzi
    """
    tasks_to_run = [
        {"platform": "qidian", "list_key": "yuepiao", "gender": "male"},
        {"platform": "qidian", "list_key": "changxiao", "gender": "male"},
        {"platform": "faloo", "list_key": "yuepiao", "gender": "male"},
        {"platform": "faloo", "list_key": "dianji", "gender": "male"},
        {"platform": "jjwxc", "list_key": "totalpoints", "gender": "female"},
        {"platform": "jjwxc", "list_key": "qianzi", "gender": "female"},
        {"platform": "zhihu_yanyan", "list_key": "hot", "gender": "female"},
        {"platform": "zhihu_yanyan", "list_key": "yan_value", "gender": "female"},
        {"platform": "qimao", "list_key": "hot_date", "gender": "male"},
        {"platform": "qimao", "list_key": "hot_date", "gender": "female"},
    ]

    results = []
    success_count = 0
    fail_count = 0

    for item in tasks_to_run:
        p = item["platform"]
        lk = item["list_key"]
        g = item.get("gender", "male")
        try:
            res = await sync_source_list(p, lk, g)
            results.append(res)
            if res.get("success"):
                success_count += 1
            else:
                fail_count += 1
        except Exception as e:
            fail_count += 1
            logger.error(f"[多平台定时采集] {p}/{lk}/{g} 同步失败: {e}")
            record_dryrun(p, ok=False, list_key=lk, notes=str(e)[:150])
            results.append({
                "success": False,
                "platform": p,
                "list_key": lk,
                "gender": g,
                "error": str(e),
            })

    return {
        "success": fail_count == 0,
        "total": len(tasks_to_run),
        "success_count": success_count,
        "fail_count": fail_count,
        "details": results,
    }


def manual_import_list(
    raw_text: str,
    *,
    platform: str = "fanqie",
    board_name: str = "外部导入榜",
    channel: str = "male",
    category_name: str = "综合",
    list_key: str = "manual",
    snapshot_date: str = "",
) -> Dict[str, Any]:
    """手动导入榜单数据兜底（方案第三节健康门）：
    用户粘贴 CSV 或纯文本，直接写入 crawler.db，标注 source='manual'。
    """
    import hashlib
    import re

    if not raw_text or not raw_text.strip():
        raise SyncError("导入文本内容不能为空")

    lines = [ln.strip() for ln in raw_text.strip().splitlines() if ln.strip()]
    today = snapshot_date.strip() or datetime.now().strftime("%Y-%m-%d")
    now_iso = datetime.now().isoformat(timespec="seconds")
    inserted = 0

    con = sqlite3.connect(str(CRAWLER_DB_PATH), timeout=15)
    try:
        cur = con.cursor()
        _ensure_tables(cur)
        # 清理同一天、同平台、同榜单的旧数据，保持幂等
        cur.execute(
            "DELETE FROM daily_ranking_snapshots "
            "WHERE platform=? AND channel=? AND board_name=? AND list_key=? AND snapshot_date=?",
            (platform, channel, board_name, list_key, today),
        )

        for idx, line in enumerate(lines, start=1):
            parts = [p.strip() for p in re.split(r"[,，\t|]", line) if p.strip()]
            rank = idx
            title = ""
            author = ""
            cat = category_name
            heat = None
            words = None

            if len(parts) >= 2 and parts[0].isdigit():
                rank = int(parts[0])
                m_sub = re.search(r"《([^》]+)》", parts[1])
                if m_sub:
                    title = m_sub.group(1).strip()
                    rem = (parts[1][:m_sub.start()] + " " + parts[1][m_sub.end():]).strip()
                    if rem and len(parts) == 2:
                        author = rem.split()[0]
                else:
                    title = parts[1].replace("《", "").replace("》", "").strip()
                if len(parts) >= 3:
                    author = parts[2]
                if len(parts) >= 4:
                    cat = parts[3]
                if len(parts) >= 5:
                    h_val = parts[4].replace(",", "")
                    if h_val.isdigit():
                        heat = int(h_val)
                if len(parts) >= 6:
                    w_val = parts[5].replace(",", "")
                    if w_val.isdigit():
                        words = int(w_val)
            else:
                m_title = re.search(r"《([^》]+)》", line)
                if m_title:
                    title = m_title.group(1).strip()
                    remainder = (line[:m_title.start()] + " " + line[m_title.end():]).strip()
                    rem_parts = remainder.split()
                    if rem_parts:
                        author = rem_parts[0]
                elif parts:
                    sub_parts = parts[0].split()
                    title = sub_parts[0].replace("《", "").replace("》", "").strip()
                    if len(sub_parts) > 1:
                        author = sub_parts[1]
                    elif len(parts) > 1:
                        author = parts[1]

            if not title:
                continue

            book_hash = hashlib.md5(f"{platform}_{title}_{author}".encode("utf-8")).hexdigest()[:10]
            book_id = f"{platform}_m_{book_hash}"

            cur.execute(
                """INSERT INTO daily_ranking_snapshots
                   (snapshot_date, platform, channel, board_name, category_name, book_id,
                    title, author_name, synopsis, tags, current_rank, fetched_at, source, list_key, param_signature)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '[]', ?, ?, 'manual', ?, '')""",
                (today, platform, channel, board_name, cat, book_id,
                 title, author, rank, now_iso, list_key),
            )
            cur.execute(
                """INSERT OR REPLACE INTO ranking_books
                   (book_id, rank, name, author, category, sub_category, words, status,
                    platform, heat, tags, description, rank_type, gender, list_key, source, updated_at)
                   VALUES (?, ?, ?, ?, ?, '', ?, '连载中', ?, ?, '[]', '', ?, ?, ?, 'manual', CURRENT_TIMESTAMP)""",
                (book_id, rank, title, author, cat, words, platform, heat, board_name, channel, list_key),
            )
            inserted += 1
        con.commit()
    finally:
        con.close()

    record_dryrun(platform, ok=True, parse_rate=1.0, sample_count=inserted, list_key=list_key, notes=f"manual import {board_name}")
    return {
        "success": True,
        "platform": platform,
        "board_name": board_name,
        "channel": channel,
        "inserted": inserted,
        "snapshot_date": today,
        "source": "manual",
    }

