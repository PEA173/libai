"""
LLM 结果缓存 —— 在「功能完整（覆盖全文）」前提下省 token 的核心设施。

核心事实：拆书/提炼对同一段文本的输出是内容决定论的——同一段文字再分析一遍，
得到的是等价信息，却是全额 token。把结果按**块哈希**存下来：

- 重复场景：同一本书拆两次 / 素材不变再提炼一次 → 全部命中，0 次调用
- 增量场景：1~100 升级到 1~200。缓存粒度是「块」而不是「整本书」，
  两版前 24 万字逐字相同 → 前面的块全部命中，只为新增章节付费

缓存键必须包含：提示词版本号（改提示词后旧缓存自然失效）+ 影响输出的全部入参。
值统一存 JSON 字符串，由调用方负责序列化/反序列化。
不做 TTL：文本内容不变，结果就不会过时；提示词升级靠版本号失效。
"""

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

_DB_PATH = DATA_DIR / "llm_result_cache.db"
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS results(
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL,
                created_at REAL NOT NULL
            )"""
        )
        conn.commit()
        _conn = conn
    return _conn


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def cache_get(key: str):
    """命中返回反序列化后的值；未命中返回 None。"""
    try:
        with _lock:
            row = _get_conn().execute(
                "SELECT v FROM results WHERE k = ?", (key,)
            ).fetchone()
        return json.loads(row[0]) if row else None
    except Exception as e:
        logger.warning("[llm_cache] 读取失败（按未命中处理）: %s", e)
        return None


def cache_put(key: str, value) -> None:
    try:
        payload = json.dumps(value, ensure_ascii=False)
        with _lock:
            conn = _get_conn()
            conn.execute(
                "INSERT OR REPLACE INTO results(k, v, created_at) VALUES(?,?,?)",
                (key, payload, time.time()),
            )
            conn.commit()
    except Exception as e:
        logger.warning("[llm_cache] 写入失败（不影响主流程）: %s", e)


def cache_get_latest_by_prefix(prefix: str):
    """返回 key 以 prefix 开头的最新一条缓存值（无则 None）。

    供拆书 latest 查询用：整体缓存 key 含全文 sha1，前端只有 book_id，
    按「书名前缀」匹配最近一次拆书结果，实现免重跑载入。
    """
    try:
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with _lock:
            row = _get_conn().execute(
                "SELECT v FROM results WHERE k LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT 1",
                (escaped + "%",),
            ).fetchone()
        return json.loads(row[0]) if row else None
    except Exception as e:
        logger.warning("[llm_cache] 前缀查询失败（按未命中处理）: %s", e)
        return None


def normalize_novel_text(text: str) -> str:
    """无损文本规范化：压缩空白与不可见字符，减少送进模型的字符数。

    实测两本番茄小说稳定省 ~5%（主要来自连续空行/行尾空白/零宽字符），
    对内容零损失——空行数量本来就不携带叙事信息。
    """
    if not text:
        return text
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 零宽字符与 BOM：网页复制的小说常见，纯噪音
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    # 连续空白压成单个空格（中文正文不依赖多空格排版）
    text = re.sub(r"[ \t\u3000]+", " ", text)
    # 3 个以上连续换行压成 1 个空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
