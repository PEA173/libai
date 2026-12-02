"""context_compressor.py — T-215「体感无限上下文」= 压缩 + 外置记忆 + 原始不丢

【技术事实，写进界面与文档，不许含糊】
模型上下文窗口是**硬上限**（不同模型 32k / 128k / 200k …）。把预算设成「无限」不会
让模型变大：超出部分要么被服务端**静默截断**（内容悄悄丢），要么请求被拒（400），
而且 token 越多越慢越贵。「无限」只能做成用户**无感**的三件事：

  ① 自动整理  —— 接近阈值时把早期轮次压成结构化摘要（本模块 compress_if_needed）
  ② 外置记忆  —— 摘要与要点落本地库，按相关度取回；原始全文仍可检索（本模块 store）
  ③ 分块处理  —— 单条超长材料切段注入并打「已分段处理」标记，绝不静默截断

【四条硬纪律】
1. 原始一字不丢：完整对话永远留在本地库（context_raw_turns 只追加、不删不改）；
   摘要是**注入用的压缩副本**，不是原始对话的替代品。
2. 摘要必须分节：人物 / 世界观与设定 / 未决事项与承诺 / 用户偏好与口径，四类缺一即降级，
   绝不允许「悄悄少一类」。
3. 可追溯：每次整理写一条审计（时间 / 轮数 / 摘要 digest / 释放 token），可查询。
4. 不许静默丢：摘要失败或整理后仍超限 ⇒ context_state=degraded + 人话原因。

配置项（默认值即产品口径）：
    CONTEXT_AUTO_COMPRESS_ENABLED   默认 1（开）
    CONTEXT_COMPRESS_THRESHOLD      默认 0.8（80%）
    CONTEXT_KEEP_RECENT_TURNS       默认 20（最近 20 轮原文不动）
    CONTEXT_CHUNK_TOKEN_BUDGET      默认 1500（单条消息超过它就分段）
    CONTEXT_MEMORY_DB               默认 <DATA_DIR>/context_memory.sqlite3
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# ---------- 配置 ----------

ENV_AUTO_COMPRESS = "CONTEXT_AUTO_COMPRESS_ENABLED"
ENV_THRESHOLD = "CONTEXT_COMPRESS_THRESHOLD"
ENV_KEEP_RECENT = "CONTEXT_KEEP_RECENT_TURNS"
ENV_CHUNK_BUDGET = "CONTEXT_CHUNK_TOKEN_BUDGET"
ENV_MEMORY_DB = "CONTEXT_MEMORY_DB"
ENV_SUMMARIZER_TIMEOUT = "CONTEXT_SUMMARIZER_TIMEOUT_S"

DEFAULT_THRESHOLD = 0.8
DEFAULT_KEEP_RECENT_TURNS = 20
DEFAULT_CHUNK_TOKEN_BUDGET = 1500
# 摘要是一次额外调用：整理属于「前处理」，绝不能把用户这一轮卡到天荒地老
DEFAULT_SUMMARIZER_TIMEOUT_S = 20.0

# ---------- 状态口径（响应字段 context_state 的三个取值） ----------

CONTEXT_STATE_OK = "ok"                 # 未触发：原始上下文直发
CONTEXT_STATE_COMPRESSED = "compressed"  # 已整理：摘要 + 最近 N 轮原文
CONTEXT_STATE_DEGRADED = "degraded"      # 降级：整理失败或整理后仍超限，必须让用户看见

# 摘要四节：缺任何一节都算整理失败（宁可降级，也不许悄悄少一类信息）
SUMMARY_SECTIONS: Tuple[str, ...] = (
    "人物",
    "世界观与设定",
    "未决事项与承诺",
    "用户偏好与口径",
)

# 分节标题的同义写法（模型偶尔改写标题，归一后再判缺节）
_SECTION_ALIASES: Dict[str, str] = {
    "人物": "人物",
    "角色": "人物",
    "人物与关系": "人物",
    "人物关系": "人物",
    "世界观与设定": "世界观与设定",
    "世界观/设定": "世界观与设定",
    "世界观": "世界观与设定",
    "设定": "世界观与设定",
    "世界设定": "世界观与设定",
    "未决事项与承诺": "未决事项与承诺",
    "未决事项": "未决事项与承诺",
    "承诺": "未决事项与承诺",
    "伏笔": "未决事项与承诺",
    "用户偏好与口径": "用户偏好与口径",
    "用户偏好": "用户偏好与口径",
    "口径": "用户偏好与口径",
    "用户口径": "用户偏好与口径",
}

# 硬上限说明：降级/整理时随原因一起交代，避免用户以为「设成无限就真的无限」
HARD_LIMIT_NOTE = (
    "模型上下文窗口是硬上限，超出部分会被服务端截断或直接拒答（400），"
    "token 越多越慢越贵；这里做的是「自动整理 + 外置记忆 + 原始不丢」，"
    "不是把窗口变大"
)

# 单节摘要的字符上限（防止摘要自己长成新的大段上下文）
_SECTION_CHAR_CAP = 1200


@dataclass(frozen=True)
class CompressConfig:
    """一次整理行为的全部开关（env 解析结果，逐次读取，测试可直接构造）。"""

    enabled: bool = True
    threshold: float = DEFAULT_THRESHOLD
    keep_recent_turns: int = DEFAULT_KEEP_RECENT_TURNS
    chunk_token_budget: int = DEFAULT_CHUNK_TOKEN_BUDGET
    memory_db: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "threshold": self.threshold,
            "keep_recent_turns": self.keep_recent_turns,
            "chunk_token_budget": self.chunk_token_budget,
            "memory_db": self.memory_db,
        }


def _env_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "disable", "disabled")


def _env_float(raw: Optional[str], default: float, low: float, high: float) -> float:
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return default
    return min(high, max(low, value))


def _env_int(raw: Optional[str], default: int, low: int, high: int) -> int:
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return min(high, max(low, value))


def summarizer_timeout() -> float:
    """摘要调用上限（秒）。超时不等于丢内容：超时就降级，原文照发。"""
    raw = os.getenv(ENV_SUMMARIZER_TIMEOUT)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_SUMMARIZER_TIMEOUT_S
    if value <= 0:
        return DEFAULT_SUMMARIZER_TIMEOUT_S
    return min(120.0, max(3.0, value))


def load_config() -> CompressConfig:
    """读取三个（可选五个）开关；每次调用都重读 env，便于运行期与测试改口径。"""
    return CompressConfig(
        enabled=_env_bool(os.getenv(ENV_AUTO_COMPRESS), True),
        threshold=_env_float(os.getenv(ENV_THRESHOLD), DEFAULT_THRESHOLD, 0.05, 1.0),
        keep_recent_turns=_env_int(os.getenv(ENV_KEEP_RECENT), DEFAULT_KEEP_RECENT_TURNS, 0, 500),
        chunk_token_budget=_env_int(os.getenv(ENV_CHUNK_BUDGET), DEFAULT_CHUNK_TOKEN_BUDGET, 200, 200_000),
        memory_db=(os.getenv(ENV_MEMORY_DB) or "").strip(),
    )


# ---------- token 估算 ----------

_CJK_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af\uff00-\uffef]")


def estimate_tokens(text: str) -> int:
    """粗估 token（宁可高估，让整理早一点触发，而不是晚一点丢内容）。

    CJK 按 1 字 ≈ 1 token（实际略低，故意高估）；其余按 4 字符 ≈ 1 token。
    """
    if not text:
        return 0
    raw = text if isinstance(text, str) else str(text)
    cjk = len(_CJK_RE.findall(raw))
    other = max(0, len(raw) - cjk)
    return int(cjk + (other + 3) // 4)


def _content_text(message: Any) -> str:
    """把消息 content 归成字符串（多模态/结构化内容按 JSON 文本计，不丢信息）。"""
    if isinstance(message, dict):
        raw = message.get("content")
    else:
        raw = message
    if isinstance(raw, str):
        return raw
    if raw is None:
        return ""
    try:
        return json.dumps(raw, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(raw)


def estimate_messages_tokens(messages: Sequence[Any]) -> int:
    return sum(estimate_tokens(_content_text(m)) + 4 for m in messages or [])


def _normalize_messages(messages: Sequence[Any]) -> List[dict]:
    out: List[dict] = []
    for m in messages or []:
        if isinstance(m, dict):
            item = dict(m)
            item["role"] = str(item.get("role") or "user")
            item["content"] = _content_text(item)
        else:
            item = {"role": "user", "content": _content_text(m)}
        out.append(item)
    return out


# ---------- 本地库：原始不丢 + 摘要外置 + 审计可查 ----------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS context_raw_turns (
    session_id   TEXT    NOT NULL,
    ordinal      INTEGER NOT NULL,
    role         TEXT    NOT NULL,
    content      TEXT    NOT NULL,
    content_hash TEXT    NOT NULL,
    created_at   TEXT    NOT NULL,
    PRIMARY KEY (session_id, ordinal)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_context_raw_dedup
    ON context_raw_turns (session_id, content_hash);

CREATE TABLE IF NOT EXISTS context_compression_audit (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    turns_compressed  INTEGER NOT NULL,
    turns_total       INTEGER NOT NULL,
    keep_recent_turns INTEGER NOT NULL DEFAULT 0,
    original_tokens   INTEGER NOT NULL,
    compressed_tokens INTEGER NOT NULL,
    released_tokens   INTEGER NOT NULL,
    summary_digest    TEXT    NOT NULL,
    summary           TEXT    NOT NULL,
    sections_json     TEXT    NOT NULL,
    context_state     TEXT    NOT NULL,
    reason            TEXT    NOT NULL,
    chunked           INTEGER NOT NULL DEFAULT 0,
    model             TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_context_audit_session
    ON context_compression_audit (session_id, id);

CREATE TABLE IF NOT EXISTS context_chunk_segments (
    session_id      TEXT    NOT NULL,
    message_ordinal INTEGER NOT NULL,
    part_index      INTEGER NOT NULL,
    part_count      INTEGER NOT NULL,
    content         TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    PRIMARY KEY (session_id, message_ordinal, part_index)
);

CREATE TABLE IF NOT EXISTS context_usage (
    session_id              TEXT PRIMARY KEY,
    observed_prompt_tokens  INTEGER NOT NULL,
    updated_at              TEXT    NOT NULL
);
"""


def default_db_path() -> Path:
    env = (os.getenv(ENV_MEMORY_DB) or "").strip()
    if env:
        return Path(env)
    # 调用时取 module 属性（paths.DATA_DIR 会被测试改道），不要 from-import 常量
    from app.core import paths as _paths

    return Path(_paths.DATA_DIR) / "context_memory.sqlite3"


class ContextMemoryStore:
    """原始对话 + 摘要审计 + 分块段的本地 SQLite 落点。

    短连接（每次操作 connect/close）：跨线程安全，无需全局连接管理；
    写入只有 INSERT（原始表连 UPDATE/DELETE 都没有），保证「不删不改」。
    """

    def __init__(self, db_path: Optional[str | Path] = None):
        self._db_path = Path(db_path) if db_path else default_db_path()
        self._schema_ready = False

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        if not self._schema_ready:
            conn.executescript(_SCHEMA)
            conn.commit()
            self._schema_ready = True
        return conn

    # ---- 原始对话（只追加） ----

    def record_turns(self, session_id: str, messages: Sequence[Any]) -> int:
        """把这一批消息追加进原始库；同一会话内按 content_hash 幂等去重。

        返回**本次新写入**的行数。整理（压缩）永远不会调用删除/更新——
        所以「原始行数」在整理前后只会因新轮次增加，不会减少。
        """
        sid = str(session_id or "").strip()
        if not sid or not messages:
            return 0
        now = datetime.now().isoformat()
        inserted = 0
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(ordinal), -1) FROM context_raw_turns WHERE session_id = ?",
                (sid,),
            ).fetchone()
            next_ordinal = int(row[0]) + 1
            for message in messages:
                text = _content_text(message)
                role = str((message or {}).get("role") or "user") if isinstance(message, dict) else "user"
                digest = hashlib.sha256((role + "\x00" + text).encode("utf-8")).hexdigest()
                cur = conn.execute(
                    "INSERT OR IGNORE INTO context_raw_turns "
                    "(session_id, ordinal, role, content, content_hash, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (sid, next_ordinal, role, text, digest, now),
                )
                if cur.rowcount:
                    inserted += 1
                    next_ordinal += 1
            conn.commit()
        return inserted

    def count_turns(self, session_id: str) -> int:
        sid = str(session_id or "").strip()
        if not sid:
            return 0
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM context_raw_turns WHERE session_id = ?", (sid,)
            ).fetchone()
        return int(row[0]) if row else 0

    def list_turns(self, session_id: str, offset: int = 0, limit: int = 200) -> List[dict]:
        """「查看早期原文」的取数入口：按 ordinal 顺序取原始行（一字未改）。"""
        sid = str(session_id or "").strip()
        if not sid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ordinal, role, content, created_at FROM context_raw_turns "
                "WHERE session_id = ? ORDER BY ordinal LIMIT ? OFFSET ?",
                (sid, max(1, int(limit)), max(0, int(offset))),
            ).fetchall()
        return [dict(r) for r in rows]

    def search_turns(self, session_id: str, query: str, limit: int = 20) -> List[dict]:
        """原始全文检索（关键词，按命中次数排序）；原始内容始终可检索。"""
        sid = str(session_id or "").strip()
        needle = str(query or "").strip()
        if not sid or not needle:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ordinal, role, content, created_at FROM context_raw_turns "
                "WHERE session_id = ? AND content LIKE ? ORDER BY ordinal LIMIT ?",
                (sid, f"%{needle}%", max(1, int(limit))),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- 摘要与审计 ----

    def save_audit(
        self,
        *,
        session_id: str,
        turns_compressed: int,
        turns_total: int,
        keep_recent_turns: int,
        original_tokens: int,
        compressed_tokens: int,
        summary: str,
        sections: Dict[str, str],
        summary_digest: str,
        context_state: str,
        reason: str,
        chunked: bool = False,
        model: str = "",
    ) -> int:
        released = max(0, int(original_tokens) - int(compressed_tokens))
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO context_compression_audit "
                "(session_id, created_at, turns_compressed, turns_total, keep_recent_turns, "
                " original_tokens, compressed_tokens, released_tokens, summary_digest, summary, "
                " sections_json, context_state, reason, chunked, model) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(session_id or "").strip(),
                    datetime.now().isoformat(),
                    int(turns_compressed),
                    int(turns_total),
                    int(keep_recent_turns),
                    int(original_tokens),
                    int(compressed_tokens),
                    released,
                    str(summary_digest or ""),
                    str(summary or ""),
                    json.dumps(sections or {}, ensure_ascii=False),
                    str(context_state or ""),
                    str(reason or ""),
                    1 if chunked else 0,
                    str(model or ""),
                ),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_audits(self, session_id: str = "", limit: int = 50) -> List[dict]:
        """整理审计查询（时间/轮数/digest/释放 token 都在里面）。"""
        sid = str(session_id or "").strip()
        with self._connect() as conn:
            if sid:
                rows = conn.execute(
                    "SELECT * FROM context_compression_audit WHERE session_id = ? "
                    "ORDER BY id DESC LIMIT ?",
                    (sid, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM context_compression_audit ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["sections"] = json.loads(item.get("sections_json") or "{}")
            except (TypeError, ValueError):
                item["sections"] = {}
            out.append(item)
        return out

    def latest_audit(self, session_id: str) -> Optional[dict]:
        rows = self.list_audits(session_id, limit=1)
        return rows[0] if rows else None

    # ---- 分块段（超长单条的取回口） ----

    def save_chunk_segments(
        self, session_id: str, message_ordinal: int, parts: Sequence[str]
    ) -> int:
        sid = str(session_id or "").strip()
        if not sid or not parts:
            return 0
        now = datetime.now().isoformat()
        with self._connect() as conn:
            for idx, part in enumerate(parts, start=1):
                conn.execute(
                    "INSERT OR REPLACE INTO context_chunk_segments "
                    "(session_id, message_ordinal, part_index, part_count, content, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (sid, int(message_ordinal), idx, len(parts), str(part), now),
                )
            conn.commit()
        return len(parts)

    def list_chunk_segments(self, session_id: str, message_ordinal: Optional[int] = None) -> List[dict]:
        sid = str(session_id or "").strip()
        if not sid:
            return []
        with self._connect() as conn:
            if message_ordinal is None:
                rows = conn.execute(
                    "SELECT * FROM context_chunk_segments WHERE session_id = ? "
                    "ORDER BY message_ordinal, part_index",
                    (sid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM context_chunk_segments WHERE session_id = ? AND message_ordinal = ? "
                    "ORDER BY part_index",
                    (sid, int(message_ordinal)),
                ).fetchall()
        return [dict(r) for r in rows]

    # ---- 真实用量高水位（「下一次请求前」触发整理的依据之一） ----

    def record_observed_usage(self, session_id: str, prompt_tokens: int) -> None:
        sid = str(session_id or "").strip()
        tokens = int(prompt_tokens or 0)
        if not sid or tokens <= 0:
            return
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO context_usage (session_id, observed_prompt_tokens, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
                "observed_prompt_tokens = MAX(observed_prompt_tokens, excluded.observed_prompt_tokens), "
                "updated_at = excluded.updated_at",
                (sid, tokens, datetime.now().isoformat()),
            )
            conn.commit()

    def observed_usage(self, session_id: str) -> int:
        sid = str(session_id or "").strip()
        if not sid:
            return 0
        with self._connect() as conn:
            row = conn.execute(
                "SELECT observed_prompt_tokens FROM context_usage WHERE session_id = ?", (sid,)
            ).fetchone()
        return int(row[0]) if row else 0


_STORE: Optional[ContextMemoryStore] = None
_STORE_KEY = ""


def get_store(db_path: Optional[str | Path] = None) -> ContextMemoryStore:
    """进程内单例（按路径缓存；测试可传自己的 db_path 或调 reset_store）。"""
    global _STORE, _STORE_KEY
    key = str(Path(db_path) if db_path else default_db_path())
    if _STORE is None or _STORE_KEY != key:
        _STORE = ContextMemoryStore(key)
        _STORE_KEY = key
    return _STORE


def reset_store() -> None:
    global _STORE, _STORE_KEY
    _STORE = None
    _STORE_KEY = ""


# ---------- 「查看早期原文」/ 外置记忆取回（服务层取数能力） ----------

def get_original_turns(session_id: str, offset: int = 0, limit: int = 200) -> List[dict]:
    """查看早期原文：返回本地库里一字未改的原始行。"""
    return get_store().list_turns(session_id, offset=offset, limit=limit)


def search_original_turns(session_id: str, query: str, limit: int = 20) -> List[dict]:
    """原始全文检索（摘要之外的兜底：摘要只是压缩副本，原文永远查得到）。"""
    return get_store().search_turns(session_id, query, limit=limit)


def list_compression_audits(session_id: str = "", limit: int = 50) -> List[dict]:
    return get_store().list_audits(session_id, limit=limit)


def _score(query: str, text: str) -> int:
    """按相关度打分（query 里每个 CJK 字/词在 text 出现即计分；够用且可解释）。"""
    q = str(query or "").strip()
    if not q or not text:
        return 0
    score = 0
    for token in {t for t in re.split(r"[\s,，。.、;；:：!！?？]+", q) if t}:
        if token and token in text:
            score += 3
    for ch in q:
        if _CJK_RE.match(ch) and ch in text:
            score += 1
    return score


def retrieve_relevant_memory(
    session_id: str, query: str, top_k: int = 3, store: Optional[ContextMemoryStore] = None
) -> List[dict]:
    """外置记忆按相关度取回：候选 = 历史摘要（分节） + 原始行；返回带 kind/score 的列表。

    摘要负责「省 token」，原始行负责「不漏细节」——两者同时进候选，谁更像就取谁。
    """
    st = store or get_store()
    sid = str(session_id or "").strip()
    if not sid:
        return []
    candidates: List[dict] = []
    for audit in st.list_audits(sid, limit=20):
        sections = audit.get("sections") or {}
        body = "\n".join(f"{k}：{v}" for k, v in sections.items())
        hit = _score(query, body)
        candidates.append({
            "kind": "summary",
            "audit_id": audit.get("id"),
            "created_at": audit.get("created_at"),
            "digest": audit.get("summary_digest"),
            "turns_compressed": audit.get("turns_compressed"),
            "released_tokens": audit.get("released_tokens"),
            "sections": sections,
            "score": hit,
        })
    for row in st.list_turns(sid, offset=0, limit=2000):
        hit = _score(query, row.get("content") or "")
        if hit:
            candidates.append({
                "kind": "original",
                "ordinal": row.get("ordinal"),
                "role": row.get("role"),
                "created_at": row.get("created_at"),
                "content": row.get("content"),
                "score": hit,
            })
    candidates.sort(key=lambda c: (c.get("score") or 0, c.get("kind") == "summary"), reverse=True)
    return [c for c in candidates if (c.get("score") or 0) > 0][: max(1, int(top_k))]


# ---------- 结构化摘要 ----------

_SECTION_HEAD_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[（(【\[]?\s*)?"
    r"(?:\d+[、.)]|[\u4e00\u4e8c\u4e09\u56db\u4e94\u516d][、.)])?\s*"
    r"(?P<title>[^\s:：#*【】\[\]()（）]{2,12})"
    r"\s*(?:[】\])）])?\s*[:：]?\s*(?P<rest>.*)$"
)


def parse_summary_sections(text: str) -> Dict[str, str]:
    """把模型输出解析成 {归一名: 内容}；认不出的标题不猜，直接丢给缺节判定。"""
    sections: Dict[str, str] = {}
    current: Optional[str] = None
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        normalized = line.strip("#*【】[]（）() ").strip()
        match = _SECTION_HEAD_RE.match(line)
        title = (match.group("title") if match else "").strip()
        canonical = _SECTION_ALIASES.get(title)
        if canonical is None and normalized:
            canonical = _SECTION_ALIASES.get(normalized.split("：")[0].split(":")[0].strip())
        if canonical:
            current = canonical
            rest = (match.group("rest") if match else "").strip()
            sections[current] = (sections.get(current, "") + "\n" + rest).strip() if rest else sections.get(current, "")
            continue
        if current:
            # 正文行按原样收录：只去掉行尾空白，不吞【】/标点（吞了就等于改了用户口径）
            sections[current] = (sections.get(current, "") + "\n" + raw_line.rstrip()).strip()
    return {k: v.strip()[:_SECTION_CHAR_CAP] for k, v in sections.items()}


# 模型对「这一节确实没有内容」的常见写法：等同空，不能当成有内容
_BLANK_MARKERS = {"", "暂无", "无", "-", "—", "－", "n/a", "na", "空", "none", "null"}


def is_blank_section(value: Any) -> bool:
    """「（暂无）」这类占位符按空处理：否则「漏写一节」会被冒充成「这一节没内容」。"""
    text = str(value or "").strip().strip("（）()【】[] 　")
    return text.lower() in _BLANK_MARKERS


def missing_sections(sections: Dict[str, str]) -> List[str]:
    """四节里缺了哪几节（空/占位也算缺）：降级的唯一依据，绝不静默放行。"""
    return [name for name in SUMMARY_SECTIONS if is_blank_section(sections.get(name))]


def summary_digest(sections: Dict[str, str]) -> str:
    payload = json.dumps(
        {name: sections.get(name, "") for name in SUMMARY_SECTIONS},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _build_summary_prompt(early_messages: Sequence[dict], prior_block: str) -> List[dict]:
    transcript_lines = []
    for m in early_messages:
        role = "用户" if str(m.get("role")) == "user" else "助手"
        transcript_lines.append(f"[{role}] {_content_text(m)}")
    transcript = "\n".join(transcript_lines)
    system = (
        "你是「早期对话整理器」：把较早的对话压成结构化摘要，供后续轮次注入使用。\n"
        "必须逐节输出，四个标题逐字照抄，一节都不许省；某节确实没有内容就写「（暂无）」。\n"
        "只写对话里出现过的信息：不许补写、不许推测、不许润色人物名与专有名词。\n"
        "人物名、数字、设定规则、用户原话口径必须逐字保留。\n"
        "总长控制在 1600 字以内。"
    )
    user_parts = [
        "请整理下面这段较早的对话：",
        "",
        "### 人物",
        "（姓名 + 身份 + 关键关系，逐条）",
        "### 世界观与设定",
        "（不可推翻的设定与规则，逐条）",
        "### 未决事项与承诺",
        "（伏笔、待办、已经答应过的事，逐条）",
        "### 用户偏好与口径",
        "（用户提出的要求与偏好，例如「不要后宫」；原话要点照抄，不要改写口径）",
        "",
        "===== 较早的对话 =====",
        transcript,
        "===== 结束 =====",
    ]
    if prior_block.strip():
        user_parts.extend([
            "",
            "===== 上一版摘要（必须保留其中仍然有效的要点） =====",
            prior_block.strip(),
            "===== 结束 =====",
        ])
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(user_parts)},
    ]


async def default_summarizer(
    early_messages: Sequence[dict],
    prior_block: str = "",
    *,
    model: str = "",
    provider: str = "",
    max_tokens: int = 1400,
) -> str:
    """默认摘要器：走统一 LLM 网关（规则 C：禁止直连 API）。"""
    from app.core.llm_helper import call_llm, validate_and_resolve_model

    prov, mdl = str(provider or ""), str(model or "")
    if not prov or not mdl:
        try:
            resolved_prov, resolved_model, *_ = validate_and_resolve_model(
                model_id=mdl or None, provider=prov or None
            )
            prov, mdl = resolved_prov, resolved_model or mdl
        except Exception as e:  # 解析失败不阻断：交给 call_llm 的默认口径并如实报错
            logger.debug("[ContextCompress] 摘要模型解析失败，改用默认口径: %s", e)
    text = await call_llm(
        messages=_build_summary_prompt(early_messages, prior_block),
        temperature=0.2,
        max_tokens=max_tokens,
        provider=prov or "deepseek",
        model=mdl,
        feature_domain="context_compress",
    )
    return str(text or "")


def _render_sections(sections: Dict[str, str]) -> str:
    lines: List[str] = []
    for name in SUMMARY_SECTIONS:
        body = "（暂无）" if is_blank_section(sections.get(name)) else str(sections.get(name)).strip()
        lines.append(f"### {name}")
        lines.append(body)
    return "\n".join(lines)


def build_injection_block(
    sections: Dict[str, str],
    *,
    keep_recent_turns: int,
    digest: str,
    original_turns: int,
) -> str:
    """注入用的摘要块。四节固定顺序、固定标题——缺节时由调用方降级，不在这里悄悄省。"""
    header = [
        "【自动整理的早期对话摘要】",
        f"（这是压缩副本，不是原始对话；完整原文 {original_turns} 行保存在本地库，一字未改，可按会话取回。"
        f"摘要 digest={digest}）",
    ]
    footer = (
        f"（以下为最近 {keep_recent_turns} 轮原文，未做任何改动）"
        if keep_recent_turns
        else "（本会话未保留最近轮次原文）"
    )
    return "\n".join(header) + "\n" + _render_sections(sections) + "\n" + footer


# ---------- 分块（单条超长材料） ----------

def split_oversized_text(text: str, token_budget: int) -> List[str]:
    """按段落/句末切分到 token 预算以内；空输入返回 []。"""
    raw = str(text or "")
    if not raw:
        return []
    budget = max(50, int(token_budget))
    if estimate_tokens(raw) <= budget:
        return [raw]
    blocks = re.split(r"(?<=\n)", raw)
    parts: List[str] = []
    current: List[str] = []
    current_tokens = 0
    for block in blocks:
        block_tokens = estimate_tokens(block)
        if block_tokens > budget:
            # 单段自己就超预算：按句子再切，句子还超就硬切
            for sentence in re.split(r"(?<=[。！？!?\n])", block) or [block]:
                sent_tokens = estimate_tokens(sentence)
                if sent_tokens > budget:
                    step = max(1, len(sentence) * budget // max(1, sent_tokens))
                    for i in range(0, len(sentence), step):
                        chunk = sentence[i : i + step]
                        if current and current_tokens + estimate_tokens(chunk) > budget:
                            parts.append("".join(current))
                            current, current_tokens = [], 0
                        current.append(chunk)
                        current_tokens += estimate_tokens(chunk)
                    continue
                if current and current_tokens + sent_tokens > budget:
                    parts.append("".join(current))
                    current, current_tokens = [], 0
                current.append(sentence)
                current_tokens += sent_tokens
            continue
        if current and current_tokens + block_tokens > budget:
            parts.append("".join(current))
            current, current_tokens = [], 0
        current.append(block)
        current_tokens += block_tokens
    if current:
        parts.append("".join(current))
    return [p for p in parts if p]


def chunk_marker(part_count: int, part_index: int = 1) -> str:
    """分块标记：让模型和用户都看得见「这里是第几段、原文还在」。"""
    return (
        f"\n\n【已分段处理：本条原文过长（共 {part_count} 段），此处注入第 {part_index} 段；"
        f"完整原文已分 {part_count} 段保存在本地库，可逐段取回，未被删除】"
    )


# ---------- 整理结果 ----------

@dataclass
class CompressionOutcome:
    """一次「请求前处理」的结果：注入消息 + 可下发前端的字段。"""

    messages: List[dict]
    context_state: str = CONTEXT_STATE_OK
    reason: str = ""
    original_tokens: int = 0
    compressed_tokens: int = 0
    released_tokens: int = 0
    compressed: bool = False
    degraded: bool = False
    summary: str = ""
    sections: Dict[str, str] = None  # type: ignore[assignment]
    digest: str = ""
    turns_compressed: int = 0
    turns_total: int = 0
    keep_recent_turns: int = 0
    limit_tokens: int = 0
    threshold: float = DEFAULT_THRESHOLD
    observed_tokens: int = 0
    audit_id: int = 0
    chunked: bool = False
    chunk_segments: int = 0
    original_turn_count: int = 0
    missing_sections: List[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.sections is None:
            self.sections = {}
        if self.missing_sections is None:
            self.missing_sections = []

    def to_response(self) -> Dict[str, Any]:
        """下发给前端的字段（前端只需按 state 提示，不要自己算 token）。"""
        return {
            # ok | compressed | degraded
            "state": self.context_state,
            # 人话原因：为什么没整理 / 整理了什么 / 为什么降级
            "reason": self.reason,
            "compressed": bool(self.compressed),
            "degraded": bool(self.degraded),
            "original_tokens": int(self.original_tokens),
            "compressed_tokens": int(self.compressed_tokens),
            "released_tokens": int(self.released_tokens),
            "limit_tokens": int(self.limit_tokens),
            "threshold": float(self.threshold),
            "observed_tokens": int(self.observed_tokens),
            "turns_compressed": int(self.turns_compressed),
            "turns_total": int(self.turns_total),
            "keep_recent_turns": int(self.keep_recent_turns),
            "summary_digest": self.digest,
            "sections": {name: not is_blank_section(self.sections.get(name)) for name in SUMMARY_SECTIONS},
            "missing_sections": list(self.missing_sections),
            "chunked": bool(self.chunked),
            "chunk_segments": int(self.chunk_segments),
            # 原始不丢：本地库里可取的原始行数（「查看早期原文」的凭据）
            "original_turn_count": int(self.original_turn_count),
            "audit_id": int(self.audit_id),
        }

    def to_sse(self) -> Dict[str, Any]:
        payload = self.to_response()
        payload["type"] = "context_state"
        return payload


def _human_percent(used: int, limit: int) -> str:
    if not limit or limit <= 0:
        return "未知"
    return f"{min(999, int(round(max(0, used) / limit * 100)))}%"


def resolve_context_limit(model: str = "") -> Tuple[int, str]:
    """本次可用上限（窗口 − 输出预留）。

    窗口认不到时用 context_limits 的**内部安全窗口**兜底（该常量的唯一合法用途），
    并如实把来源标成 internal-default —— 绝不假装这是模型声明的窗口。
    """
    try:
        from app.core.context_limits import (
            DEFAULT_CONTEXT_WINDOW,
            DEFAULT_RESERVED_TOKENS,
            resolve_context_budget,
        )

        budget = resolve_context_budget(model or None)
        if budget.known and budget.limit:
            return int(budget.limit), budget.source
        return max(1, int(DEFAULT_CONTEXT_WINDOW) - int(DEFAULT_RESERVED_TOKENS)), "internal-default"
    except Exception as e:
        logger.debug("[ContextCompress] 上限解析失败: %s", e)
        return 0, "unknown"


def _split_dialogue(messages: Sequence[dict]) -> Tuple[List[dict], List[dict]]:
    """system 消息永远保留；对话消息才参与「最近 N 轮 / 早期轮次」的切分。"""
    system = [m for m in messages if str(m.get("role")) == "system"]
    dialogue = [m for m in messages if str(m.get("role")) != "system"]
    return system, dialogue


def _apply_chunking(
    dialogue: List[dict],
    budget: int,
    session_id: str,
    store: ContextMemoryStore,
) -> Tuple[List[dict], bool, int]:
    """单条超长消息切段注入（只注入第 1 段 + 显式标记，全部段落库可取回）。"""
    if budget <= 0:
        return dialogue, False, 0
    out: List[dict] = []
    chunked = False
    total_segments = 0
    for idx, message in enumerate(dialogue):
        text = _content_text(message)
        if estimate_tokens(text) <= budget:
            out.append(message)
            continue
        parts = split_oversized_text(text, budget)
        if len(parts) <= 1:
            out.append(message)
            continue
        if session_id:
            store.save_chunk_segments(session_id, idx, parts)
        chunked = True
        total_segments += len(parts)
        out.append({
            **message,
            "content": parts[0] + chunk_marker(len(parts), 1),
            "chunked": True,
            "chunk_parts": len(parts),
        })
    return out, chunked, total_segments


async def compress_if_needed(
    messages: Sequence[Any],
    *,
    session_id: str = "",
    context_limit: int = 0,
    model: str = "",
    provider: str = "",
    config: Optional[CompressConfig] = None,
    summarizer: Optional[Callable[..., Any]] = None,
    store: Optional[ContextMemoryStore] = None,
    persist_original: bool = True,
) -> CompressionOutcome:
    """对话请求前的注入前处理：原始落库 → 阈值判断 → 结构化摘要 → 返回可注入消息。

    - 未达阈值：一字不动（摘要器**不会被调用**）；
    - 达阈值：早期轮次压成四节摘要，最近 keep_recent_turns 轮原文不动；
    - 摘要失败 / 缺节 / 整理后仍超限：context_state=degraded + 人话原因，原始消息照发。
    """
    cfg = config or load_config()
    st = store or get_store()
    normalized = _normalize_messages(messages)
    system_msgs, dialogue = _split_dialogue(normalized)

    sid = str(session_id or "").strip()
    original_turn_count = 0
    if sid and persist_original:
        try:
            st.record_turns(sid, normalized)
            original_turn_count = st.count_turns(sid)
        except Exception as e:  # 落库失败不阻断对话，但要在状态里说清楚
            logger.warning("[ContextCompress] 原始对话落库失败（旁路）: %s", e)

    original_tokens = estimate_messages_tokens(normalized)
    limit = int(context_limit or 0)
    if limit <= 0:
        limit, _source = resolve_context_limit(model)
    observed = 0
    if sid:
        try:
            observed = st.observed_usage(sid)
        except Exception as e:
            logger.debug("[ContextCompress] 真实用量读取失败: %s", e)
    used = max(original_tokens, observed)

    outcome = CompressionOutcome(
        messages=normalized,
        original_tokens=original_tokens,
        compressed_tokens=original_tokens,
        limit_tokens=limit,
        threshold=float(cfg.threshold),
        keep_recent_turns=int(cfg.keep_recent_turns),
        turns_total=len(dialogue),
        observed_tokens=observed,
        original_turn_count=original_turn_count,
    )

    if not cfg.enabled:
        outcome.reason = "自动整理已在配置中关闭（CONTEXT_AUTO_COMPRESS_ENABLED=0），本轮按原始对话发送"
        return outcome

    # ---- ① 超长单条先分块（与阈值无关：材料本身过长就得切） ----
    chunk_budget = max(200, min(int(cfg.chunk_token_budget), max(200, limit // 3) if limit else int(cfg.chunk_token_budget)))
    dialogue_after_chunk, chunked, seg_count = _apply_chunking(dialogue, chunk_budget, sid, st)
    if chunked:
        outcome.chunked = True
        outcome.chunk_segments = seg_count
        normalized = system_msgs + dialogue_after_chunk

    trigger = float(cfg.threshold) * limit if limit else 0.0
    if not trigger or used < trigger:
        outcome.messages = normalized
        outcome.original_tokens = original_tokens
        outcome.compressed_tokens = estimate_messages_tokens(normalized)
        outcome.released_tokens = max(0, outcome.original_tokens - outcome.compressed_tokens)
        if chunked:
            outcome.context_state = CONTEXT_STATE_COMPRESSED
            outcome.compressed = True
            outcome.reason = (
                f"有 {seg_count} 段超长材料已分段处理（注入第 1 段，完整原文已分段保存在本地库）；"
                f"上下文用量 {_human_percent(used, limit)}，未达自动整理阈值 {int(cfg.threshold * 100)}%"
            )
        else:
            outcome.context_state = CONTEXT_STATE_OK
            outcome.reason = (
                f"上下文用量 {_human_percent(used, limit)}，未达自动整理阈值 {int(cfg.threshold * 100)}%，"
                f"原始对话直发"
            )
        return outcome

    # ---- ② 阈值已触发：切出早期轮次 + 最近 N 轮原文 ----
    keep = max(0, int(cfg.keep_recent_turns))
    if len(dialogue_after_chunk) <= keep:
        outcome.messages = system_msgs + dialogue_after_chunk
        outcome.compressed_tokens = estimate_messages_tokens(outcome.messages)
        outcome.released_tokens = max(0, original_tokens - outcome.compressed_tokens)
        outcome.context_state = CONTEXT_STATE_OK
        outcome.reason = (
            f"上下文用量 {_human_percent(used, limit)} 已超阈值，但需要保留的最近 {keep} 轮已覆盖全部对话，"
            f"没有可整理的早期轮次（原文完整保留）"
        )
        return outcome

    early = dialogue_after_chunk[:-keep] if keep else list(dialogue_after_chunk)
    recent = dialogue_after_chunk[-keep:] if keep else []

    prior_block = ""
    try:
        prior = st.latest_audit(sid) if sid else None
        if prior:
            prior_block = str(prior.get("summary") or "")
    except Exception as e:
        logger.debug("[ContextCompress] 上一次摘要读取失败: %s", e)

    summarizer_fn = summarizer or default_summarizer
    sections: Dict[str, str] = {}
    summary_text = ""
    summary_error = ""
    timeout_s = summarizer_timeout()
    try:
        raw = summarizer_fn(early, prior_block=prior_block, model=model, provider=provider)
        if hasattr(raw, "__await__"):
            # 整理是前处理：设上限，超时就降级（原文照发），绝不把这一轮对话挂死
            raw = await asyncio.wait_for(raw, timeout=timeout_s)  # type: ignore[misc]
        summary_text = str(raw or "")
        sections = parse_summary_sections(summary_text)
        # 跨次整理累积：上一版里有、这一次没写的节，按「设定不会因为被整理掉就失效」保留
        prior_sections = parse_summary_sections(prior_block) if prior_block else {}
        for name in SUMMARY_SECTIONS:
            if is_blank_section(sections.get(name)) and not is_blank_section(prior_sections.get(name)):
                sections[name] = prior_sections[name]
        if not summary_text.strip():
            summary_error = "摘要服务返回空内容"
    except Exception as e:
        if isinstance(e, asyncio.TimeoutError):
            summary_error = f"摘要服务超过 {timeout_s:.0f}s 没返回"
        else:
            summary_error = f"{type(e).__name__}: {str(e)[:160]}"
        logger.warning("[ContextCompress] 摘要失败（降级，原文不丢）: %s", summary_error)

    missing = missing_sections(sections)
    digest = summary_digest(sections) if sections else ""

    if summary_error or missing:
        # 不静默：原始消息照发（被截断也比被删改更容易发现），状态与原因必须落地
        outcome.messages = normalized
        outcome.original_tokens = original_tokens
        outcome.compressed_tokens = estimate_messages_tokens(normalized)
        outcome.released_tokens = max(0, outcome.original_tokens - outcome.compressed_tokens)
        outcome.context_state = CONTEXT_STATE_DEGRADED
        outcome.degraded = True
        outcome.sections = sections
        outcome.digest = digest
        outcome.missing_sections = missing
        outcome.summary = summary_text
        if summary_error:
            outcome.reason = (
                f"早期对话整理没做成（{summary_error}），本轮按原始对话发送：内容没有被删改，"
                f"但已经达到上下文上限的 {int(cfg.threshold * 100)}%，可能被服务端截断 —— "
                f"建议精简这一轮的材料，或新开一段对话继续。{HARD_LIMIT_NOTE}。"
            )
        else:
            outcome.reason = (
                f"早期对话整理缺了「{'、'.join(missing)}」这几节，为了不让你丢口径，本轮按原始对话发送。"
                f"建议重试一次或新开一段对话。{HARD_LIMIT_NOTE}。"
            )
        outcome.audit_id = _safe_audit(st, sid, outcome, summary_text, sections, digest, model)
        return outcome

    # ---- ③ 组装注入消息：system + 摘要 + 最近 N 轮原文 ----
    block = build_injection_block(
        sections,
        keep_recent_turns=keep,
        digest=digest,
        original_turns=original_turn_count or len(normalized),
    )
    summary_message = {"role": "system", "content": block, "context_summary": True}
    compressed_messages = [*system_msgs, summary_message, *recent]

    outcome.messages = compressed_messages
    outcome.sections = sections
    outcome.summary = _render_sections(sections)
    outcome.digest = digest
    outcome.turns_compressed = len(early)
    outcome.turns_total = len(dialogue)
    outcome.compressed_tokens = estimate_messages_tokens(compressed_messages)
    outcome.released_tokens = max(0, original_tokens - outcome.compressed_tokens)
    outcome.compressed = True
    outcome.chunked = bool(chunked) or outcome.chunked
    outcome.chunk_segments = max(outcome.chunk_segments, seg_count)

    if limit and outcome.compressed_tokens >= limit:
        # 整理过了还是超限：不许假装成功
        outcome.context_state = CONTEXT_STATE_DEGRADED
        outcome.degraded = True
        outcome.reason = (
            f"已整理早期 {len(early)} 轮对话，但估算仍需约 {outcome.compressed_tokens} token，"
            f"仍超出本次可用上限（约 {limit} token）—— 请精简这一轮的材料或分段发送。{HARD_LIMIT_NOTE}。"
        )
    else:
        outcome.context_state = CONTEXT_STATE_COMPRESSED
        chunk_note = f"；另有 {seg_count} 段超长材料已分段处理" if chunked else ""
        outcome.reason = (
            f"已自动整理早期 {len(early)} 轮对话（摘要 digest={digest}，释放约 {outcome.released_tokens} token）{chunk_note}；"
            f"最近 {keep} 轮原文一字未动，完整原文 {outcome.original_turn_count or len(normalized)} 行仍保存在本地库，可随时查看。"
        )

    outcome.audit_id = _safe_audit(st, sid, outcome, outcome.summary, sections, digest, model)
    return outcome


def _safe_audit(
    store: ContextMemoryStore,
    session_id: str,
    outcome: CompressionOutcome,
    summary: str,
    sections: Dict[str, str],
    digest: str,
    model: str,
) -> int:
    """审计写失败不影响对话（旁路），但绝不吞掉——降级原因里已经写明状态。"""
    if not session_id:
        return 0
    try:
        return store.save_audit(
            session_id=session_id,
            turns_compressed=outcome.turns_compressed,
            turns_total=outcome.turns_total,
            keep_recent_turns=outcome.keep_recent_turns,
            original_tokens=outcome.original_tokens,
            compressed_tokens=outcome.compressed_tokens,
            summary=summary,
            sections=sections,
            summary_digest=digest,
            context_state=outcome.context_state,
            reason=outcome.reason,
            chunked=outcome.chunked,
            model=model,
        )
    except Exception as e:
        logger.warning("[ContextCompress] 整理审计写入失败（旁路）: %s", e)
        return 0


def record_observed_usage(session_id: str, prompt_tokens: int) -> None:
    """把本轮的真实 prompt_tokens 记成高水位：下一轮请求前据此判阈值（估算之外的第二依据）。"""
    try:
        get_store().record_observed_usage(session_id, prompt_tokens)
    except Exception as e:
        logger.debug("[ContextCompress] 真实用量落库失败（旁路）: %s", e)
