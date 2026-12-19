"""download_task_store.py — 下载中心任务表（后端真源）。

2026-12-19 下载管理整套整改：此前小说下载历史只活在前端 localStorage
（桌面壳与 Edge 各一份、互不可见），进度只活在 novel_downloader 进程内存
（后端一重启，面板留一行永远「下载中」的僵尸）。本模块把任务落到
novel_assistant.db 的 download_tasks 表：

- 小说下载：novel_downloader._update_progress 每次进度更新同步落表（节流）；
- 模型 / 封面 / 导出文件：由各自通道经 record_task 登记（前端登记或后端导出端点登记）；
- 对账：进程启动时刻之前更新、且本进程内已无活跃协程的进行中任务，
  在 list_tasks 时如实标为 interrupted（已中断，可重试），不假装进行中；
- 清除历史只删已结束（完成/失败/取消/中断/部分完成），进行中永不被清。

localStorage 从此只是前端缓存，刷新/换客户端以后端表为准。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from loguru import logger

# 本进程启动时刻：早于它的「进行中」行必是上一个进程遗留（协程已随进程消亡）
_PROCESS_STARTED_AT = time.time()

ACTIVE_STATUSES = ("pending", "starting", "downloading", "analyzing", "cancelling", "paused", "running")
FINISHED_STATUSES = (
    "completed", "completed_with_errors", "partial", "failed", "cancelled", "interrupted", "success",
)
# 可清除集：partial / completed_with_errors 还能「补全缺失章节」，清历史不能删掉补全入口
CLEARABLE_STATUSES = ("completed", "failed", "cancelled", "interrupted", "success")

# 平台前缀 → platform。裸 id 不猜平台（存量任务明说未知，不冒充番茄）。
PLATFORM_PREFIXES = ("fanqie", "qidian", "jjwxc", "qimao", "faloo", "yanyan")
_PLATFORM_ALIASES = {"feilu": "faloo", "jinjiang": "jjwxc", "zhihu": "yanyan", "zhihu_yanyan": "yanyan"}

_lock = threading.Lock()
_schema_ready_for: Optional[str] = None
_last_write_at: Dict[str, float] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS download_tasks (
    task_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'novel',
    ref_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    percent REAL NOT NULL DEFAULT 0,
    current INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    dest_path TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0,
    finished_at REAL NOT NULL DEFAULT 0,
    extra_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_download_tasks_updated ON download_tasks(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_download_tasks_kind ON download_tasks(kind);
"""


def normalize_platform(raw: Optional[str]) -> str:
    p = str(raw or "").strip().lower()
    p = _PLATFORM_ALIASES.get(p, p)
    return p if p in PLATFORM_PREFIXES else ""


def platform_from_book_id(book_id: str) -> str:
    """从带前缀的 book_id 解析平台；裸 id 返回 ''（未知，不猜）。"""
    s = str(book_id or "").strip()
    for p in PLATFORM_PREFIXES:
        if s.startswith(f"{p}_") and len(s) > len(p) + 1:
            return p
    return ""


def progress_key_for(book_id: str) -> str:
    """后端进度键：只剥 fanqie_（与 inspiration 拆书管线 raw_book_id 同口径），
    起点/晋江/七猫等外部平台保留前缀，否则进度查不到、详情串台番茄。"""
    s = str(book_id or "").strip()
    return s[len("fanqie_"):] if s.startswith("fanqie_") else s


def _db_path() -> str:
    custom = os.getenv("DOWNLOAD_TASKS_DB_PATH")
    if custom:
        return custom
    from app.services.novel_database import get_novel_assistant_db_path

    return get_novel_assistant_db_path()


def _connect() -> sqlite3.Connection:
    global _schema_ready_for
    path = _db_path()
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.Error:
        pass
    if _schema_ready_for != path:
        conn.executescript(_SCHEMA)
        conn.commit()
        _schema_ready_for = path
    return conn


def task_key(kind: str, ref_id: str) -> str:
    return f"{kind}:{ref_id}"


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["extra"] = json.loads(d.pop("extra_json") or "{}")
    except (ValueError, TypeError):
        d["extra"] = {}
    return d


def record_task(
    *,
    kind: str,
    ref_id: str,
    title: str = "",
    platform: str = "",
    status: str = "pending",
    percent: float = 0,
    current: int = 0,
    total: int = 0,
    message: str = "",
    dest_path: str = "",
    file_size: int = 0,
    started_at: float = 0,
    extra: Optional[Dict[str, Any]] = None,
    throttle_seconds: float = 0,
) -> Optional[Dict[str, Any]]:
    """登记/更新一条下载任务。空字段不覆盖已有值（进度回调不知道书名时不抹掉标题）。

    throttle_seconds>0 时节流写盘（逐章进度回调），但终态与状态变化永不节流。
    """
    kind = str(kind or "novel").strip() or "novel"
    ref_id = str(ref_id or "").strip()
    if not ref_id:
        return None
    key = task_key(kind, ref_id)
    now = time.time()
    status = str(status or "pending").strip() or "pending"
    platform = normalize_platform(platform) or platform_from_book_id(ref_id)
    try:
        with _lock:
            conn = _connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM download_tasks WHERE task_key = ?", (key,)
                ).fetchone()
                if (
                    throttle_seconds > 0
                    and existing is not None
                    and status in ACTIVE_STATUSES
                    and existing["status"] == status
                    and now - _last_write_at.get(key, 0) < throttle_seconds
                ):
                    return _row_to_dict(existing)
                finished_at = now if status in FINISHED_STATUSES else 0
                if existing is None:
                    conn.execute(
                        """INSERT INTO download_tasks
                           (task_key, kind, ref_id, title, platform, status, percent, current, total,
                            message, dest_path, file_size, started_at, updated_at, finished_at, extra_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            key, kind, ref_id, title or "", platform, status,
                            float(percent or 0), int(current or 0), int(total or 0),
                            message or "", dest_path or "", int(file_size or 0),
                            float(started_at or now), now, finished_at,
                            json.dumps(extra or {}, ensure_ascii=False),
                        ),
                    )
                else:
                    # 新一轮运行（终态 → 进行中）重置 started_at/finished_at；
                    # 进行中内部更新保留原 started_at。
                    restarting = existing["status"] in FINISHED_STATUSES and status in ACTIVE_STATUSES
                    conn.execute(
                        """UPDATE download_tasks SET
                             title = CASE WHEN ? != '' THEN ? ELSE title END,
                             platform = CASE WHEN ? != '' THEN ? ELSE platform END,
                             status = ?, percent = ?, current = ?, total = ?,
                             message = CASE WHEN ? != '' THEN ? ELSE message END,
                             dest_path = CASE WHEN ? != '' THEN ? ELSE dest_path END,
                             file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                             started_at = CASE WHEN ? > 0 THEN ? ELSE started_at END,
                             updated_at = ?, finished_at = ?,
                             extra_json = CASE WHEN ? != '{}' THEN ? ELSE extra_json END
                           WHERE task_key = ?""",
                        (
                            title or "", title or "",
                            platform, platform,
                            status, float(percent or 0), int(current or 0), int(total or 0),
                            message or "", message or "",
                            dest_path or "", dest_path or "",
                            int(file_size or 0), int(file_size or 0),
                            float(started_at or (now if restarting else 0)),
                            float(started_at or (now if restarting else 0)),
                            now,
                            finished_at if status in FINISHED_STATUSES else (0 if restarting else existing["finished_at"]),
                            json.dumps(extra or {}, ensure_ascii=False),
                            json.dumps(extra or {}, ensure_ascii=False),
                            key,
                        ),
                    )
                conn.commit()
                _last_write_at[key] = now
                row = conn.execute(
                    "SELECT * FROM download_tasks WHERE task_key = ?", (key,)
                ).fetchone()
                return _row_to_dict(row) if row else None
            finally:
                conn.close()
    except Exception as exc:  # 落表失败不能拖垮下载本身
        logger.warning(f"[DownloadTasks] 登记任务失败（忽略）: {key} - {exc}")
        return None


def get_task(kind: str, ref_id: str) -> Optional[Dict[str, Any]]:
    try:
        with _lock:
            conn = _connect()
            try:
                row = conn.execute(
                    "SELECT * FROM download_tasks WHERE task_key = ?",
                    (task_key(kind, str(ref_id or "").strip()),),
                ).fetchone()
                return _row_to_dict(row) if row else None
            finally:
                conn.close()
    except Exception as exc:
        logger.warning(f"[DownloadTasks] 读取任务失败（忽略）: {exc}")
        return None


def reconcile_interrupted(active_keys: Optional[set] = None) -> int:
    """把「上个进程遗留的进行中」标为 interrupted。

    active_keys：本进程确认仍在跑的 task_key 集合（小说下载的 inflight/进度键）。
    不在集合内、且 updated_at 早于本进程启动时刻的进行中行 = 协程已随旧进程消亡。
    本进程内刚登记、还没来得及跑的任务 updated_at >= 启动时刻，不会被误标。
    """
    active = active_keys or set()
    try:
        with _lock:
            conn = _connect()
            try:
                rows = conn.execute(
                    "SELECT task_key FROM download_tasks WHERE status IN (%s) AND updated_at < ?"
                    % ",".join("?" * len(ACTIVE_STATUSES)),
                    (*ACTIVE_STATUSES, _PROCESS_STARTED_AT),
                ).fetchall()
                stale = [r["task_key"] for r in rows if r["task_key"] not in active]
                # 浏览器下载进度每 2 秒登记一次；downloading 超 30 分钟无更新必是桌面进程已死
                # （paused 是用户主动暂停，不在此列；模型下载不登记进度，不做时效对账）
                stale_rows = conn.execute(
                    "SELECT task_key FROM download_tasks WHERE kind = 'browser'"
                    " AND status = 'downloading' AND updated_at < ?",
                    (time.time() - 1800,),
                ).fetchall()
                for r in stale_rows:
                    if r["task_key"] not in stale:
                        stale.append(r["task_key"])
                for key in stale:
                    conn.execute(
                        """UPDATE download_tasks
                           SET status = 'interrupted',
                               message = '任务已中断（软件或后端重启），可重试',
                               finished_at = ?, updated_at = ?
                           WHERE task_key = ?""",
                        (time.time(), time.time(), key),
                    )
                if stale:
                    conn.commit()
                    logger.info(f"[DownloadTasks] 对账：{len(stale)} 条遗留进行中任务标为已中断")
                return len(stale)
            finally:
                conn.close()
    except Exception as exc:
        logger.warning(f"[DownloadTasks] 对账失败（忽略）: {exc}")
        return 0


def list_tasks(limit: int = 100, kind: str = "") -> List[Dict[str, Any]]:
    limit = max(1, min(500, int(limit or 100)))
    try:
        with _lock:
            conn = _connect()
            try:
                if kind:
                    rows = conn.execute(
                        "SELECT * FROM download_tasks WHERE kind = ? ORDER BY updated_at DESC LIMIT ?",
                        (kind, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM download_tasks ORDER BY updated_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [_row_to_dict(r) for r in rows]
            finally:
                conn.close()
    except Exception as exc:
        logger.warning(f"[DownloadTasks] 列任务失败（忽略）: {exc}")
        return []


def clear_finished() -> int:
    """只删可清除的已结束历史；进行中与可补全的 partial 永不删。"""
    try:
        with _lock:
            conn = _connect()
            try:
                cur = conn.execute(
                    "DELETE FROM download_tasks WHERE status IN (%s)"
                    % ",".join("?" * len(CLEARABLE_STATUSES)),
                    CLEARABLE_STATUSES,
                )
                conn.commit()
                return cur.rowcount or 0
            finally:
                conn.close()
    except Exception as exc:
        logger.warning(f"[DownloadTasks] 清除已结束历史失败（忽略）: {exc}")
        return 0


def delete_task(kind: str, ref_id: str) -> bool:
    """移除单条记录；进行中的任务拒绝删除（先取消再移除），杜绝孤儿。"""
    key = task_key(kind, str(ref_id or "").strip())
    try:
        with _lock:
            conn = _connect()
            try:
                row = conn.execute(
                    "SELECT status FROM download_tasks WHERE task_key = ?", (key,)
                ).fetchone()
                if row is None:
                    return False
                if row["status"] in ACTIVE_STATUSES:
                    return False
                conn.execute("DELETE FROM download_tasks WHERE task_key = ?", (key,))
                conn.commit()
                return True
            finally:
                conn.close()
    except Exception as exc:
        logger.warning(f"[DownloadTasks] 删除任务失败（忽略）: {exc}")
        return False
