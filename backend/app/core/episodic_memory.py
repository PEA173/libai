"""
V18.0 FTS5 情节记忆系统 — 对标 Hermes Agent state.db + FTS5

核心能力:
  1. 全量会话历史持久化到 SQLite
  2. FTS5 全文检索（支持中英文）
  3. 跨会话记忆召回（如"上个月聊过的那个大模型优化思路"）
  4. 记忆重要性评分 + 衰减
  5. 与 HierarchicalMemory 互补（HierarchicalMemory 是声明式/程序式，本模块是情节式）

对标:
  - Hermes Agent state.db (SQLite + FTS5)
  - 情节记忆 (Episodic Memory) 召回机制
"""

import json
import logging
import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from app.core.memory_scope import normalize_scope as _normalize_scope
from app.core.memory_scope import scope_sql as _scope_sql


# ============================================================
# T-467：注入口径与「明确要求记住」的判定
# ============================================================

#: 注入口径的最低重要性 —— 与 get_injection_prompt 原本写死的 0.2 同一水源。
#: 实测（T-467）：用户句基础分 0.05+0.15 = 0.2（恰好在线上），「记住 XXX」
#: 再加 0.15 ⇒ 0.35；纯闲聊的用户句也是 0.2。调高会把作者的普通诉求挡掉，
#: 调低等于把所有闲聊都塞进上下文，故保持 0.2，另用「词面 / 显式」两道闸分流量。
INJECT_MIN_IMPORTANCE = 0.2

#: 「明确要求记住」的措辞。写入侧的兜底标签与召回侧「不看措辞」的通道共用这一份，
#: 避免两处各记一份而漂移。
EXPLICIT_MEMORY_MARKERS = (
    "记住", "记下", "记牢", "记着", "别忘了", "别忘掉",
    "以后都", "请记", "帮我记", "remember",
)


# ============================================================
# T-477：ngram 兜底的「最小信息量」门槛
# ------------------------------------------------------------
# 由来（T-467 报告 §5 限制②）：search_fts 在 FTS5/LIKE 都落空后会按 2/3/4-gram
# 拆提问再逐词 LIKE，逐词命中就当成「相关」。实测两条误召：
#   D 轮「记住，第三章的节奏再慢一点」—— 只与「记住 MEM-RECALL-777」共用「记住」，
#       一条与提问毫无关系的旧记忆被注入（lexical=1）；
#   E 轮「帮我把 12 加 30 算一下」—— 2-gram 片段跨过空格后拆成交集（「把」且「1」），
#       把上一轮的答复整段拖了进来（lexical=1, chars=261）。
# 结论：**命中一个词不等于命中一件事**，词面通道需要一个信息量门槛。口径见
# term_information()：连续片段 + 带内容字 + 不是记忆操作词 + 不是处处都有的词。
# ============================================================

#: 候选词的 IDF 下限（ln((N+1)/(df+1))）。取值依据（N=片段总数，df=含该词的片段数）：
#:   df/N = 1/20 ⇒ 3.04 ；1/4 ⇒ 1.50 ；1/2 ⇒ 0.69 ；3/4 ⇒ 0.33 ；N/N ⇒ 0.0
#: 取 0.30 只拦「四分之三以上的记忆里都出现」的词（这类词区分不出任何东西），
#: 常规内容词（哪怕四分之一的记忆都提到）一律放行 —— 宁可少拦，也不许把该召回的拦掉。
NGRAM_MIN_IDF = 0.30

#: 候选词的内容字下限：中文字/字母至少这么多个才算一个词。
#: 依据：跨空格的片段（「把 1」「，第」）与标点片段只剩 0~1 个内容字，正是 E 轮误召的形状。
NGRAM_MIN_CONTENT_CHARS = 2

#: ngram 兜底最多评估多少个候选词（每词一次 df 计数）。长提问的候选可达上百个，
#: 而原实现本来就在凑满 limit 后停止，故设一个上限，防止一次对话打上百次 LIKE 计数。
NGRAM_MAX_CANDIDATES = 40

#: 功能性/指令性词：它们出现在任何一段中文里，拿来「证明相关」等于没证明。
#: 与 EXPLICIT_MEMORY_MARKERS 分开列，因为这两类的**理由**不同：markers 是
#: 「我们在谈记忆这件事」的信号（已由显式通道专管），这里是「这句话没有内容」的信号。
LOW_INFORMATION_TERMS = frozenset({
    "一下", "一点", "一个", "一起", "一直", "一些", "一次", "可以", "需要", "应该",
    "帮我", "我把", "你帮", "我们", "你们", "他们", "这个", "那个", "这样", "那样",
    "什么", "怎么", "怎样", "如何", "为什么", "哪些", "多少", "是不", "不是", "就是",
    "还是", "但是", "因为", "所以", "如果", "然后", "而且", "或者", "以及",
    "现在", "刚才", "时候", "只要", "不用", "不要", "没有", "已经", "比较",
    "请问", "请教", "知道", "限制", "要求", "问题", "情况", "东西", "地方", "事情",
})


def term_information(term: str, df: int = 0, total: int = 0) -> float:
    """一个候选词的信息量（0 = 不许据此召回；越大越具体）。纯函数，便于钉住口径。

    · 连续片段：调用方必须按**整段**字面匹配，不许拆词求交集（拆分会产生
      「把 1」这种几乎必然成立的假交集，见 E 轮实测）。
    · 内容字 < NGRAM_MIN_CONTENT_CHARS 判 0（纯标点 / 纯数字 / 单字）。
    · 属于 LOW_INFORMATION_TERMS，或是 EXPLICIT_MEMORY_MARKERS 的一部分 ⇒ 0：
      记忆操作词只能证明「这句话在谈记忆」，不能证明「这条记忆与本次提问相关」；
      后者由 list_explicit_memories 那条不看措辞的通道负责。
    · 其余按 idf = ln((N+1)/(df+1))：处处都有的词不算信息。
    """
    t = (term or "").strip().lower()
    if not t:
        return 0.0
    content_chars = len([c for c in t if ("\u4e00" <= c <= "\u9fff") or c.isalpha()])
    if content_chars < NGRAM_MIN_CONTENT_CHARS:
        return 0.0
    if t in LOW_INFORMATION_TERMS:
        return 0.0
    if any(t in m for m in EXPLICIT_MEMORY_MARKERS):
        return 0.0
    if total <= 0:
        return 1.0
    idf = math.log((total + 1) / (df + 1))
    return idf if idf >= NGRAM_MIN_IDF else 0.0


# ============================================================
# 数据类
# ============================================================

@dataclass
class Episode:
    """一集情节记忆"""
    id: str
    session_id: str          # 所属会话ID
    timestamp: float         # 时间戳
    role: str                # "user" | "assistant" | "system" | "tool"
    content: str             # 内容文本
    tool_calls: str          # 工具调用JSON（可选）
    importance: float        # 重要性评分 (0-1)
    tags: str                # 逗号分隔的标签
    token_count: int         # 估算token数
    metadata_json: str       # 额外元数据JSON
    scope_key: str = "global"  # 记忆归属 global/project:<id>/novel:<id>/fusion:<id>


@dataclass
class MemorySearchResult:
    """记忆搜索结果"""
    episode: Episode
    score: float             # FTS5 排名分数
    snippet: str             # 高亮摘要


# ============================================================
# ImportanceScorer — 重要性评分器
# ============================================================

class ImportanceScorer:
    """
    评估每条消息的重要性，决定是否需要持久化为情节记忆。
    
    评分规则:
      - 用户明确指令: +0.3
      - 包含数字/日期/名称等具体信息: +0.2
      - 工具调用结果: +0.1
      - 助手的关键决策: +0.2
      - 包含错误/修复: +0.2
      - 普通闲聊: +0.05
    """
    
    # 重要性关键词
    HIGH_IMPORTANCE_KEYWORDS = [
        "记住", "重要", "必须", "关键", "核心", "决定", "结论",
        "记住这个", "以后都", "不要再", "总是", "永远",
    ]
    
    ERROR_KEYWORDS = [
        "错误", "报错", "bug", "修复", "异常", "失败", "崩溃",
        "error", "fix", "broken", "issue",
    ]
    
    SPECIFIC_PATTERN = re.compile(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d+%|¥\d+|\$\d+|v\d+\.\d+')
    
    def score(self, role: str, content: str, has_tool_calls: bool = False) -> float:
        """计算消息重要性 (0-1)"""
        base = 0.05  # 基础分
        
        content_lower = content.lower()
        
        # 用户明确指令
        if role == "user":
            base += 0.15
            for kw in self.HIGH_IMPORTANCE_KEYWORDS:
                if kw in content:
                    base += 0.15
                    break
        
        # 具体信息（数字、日期、金额）
        if self.SPECIFIC_PATTERN.search(content):
            base += 0.2
        
        # 工具调用结果
        if has_tool_calls:
            base += 0.1
        
        # 助手关键决策
        if role == "assistant":
            base += 0.1
            if any(kw in content_lower for kw in ["决定", "建议", "方案", "推荐"]):
                base += 0.1
        
        # 错误/修复
        if any(kw in content_lower for kw in self.ERROR_KEYWORDS):
            base += 0.2
        
        # 长内容（通常更重要）
        if len(content) > 500:
            base += 0.05
        if len(content) > 2000:
            base += 0.05
        
        return min(base, 1.0)
    
    def should_persist(self, score: float, threshold: float = 0.15) -> bool:
        """判断是否需要持久化"""
        return score >= threshold


# ============================================================
# T-184 = T-171 阶段 1：库落点在软件目录内（审计 A1 / D-25）
# ============================================================

# 旧版落点，**只用于一次性导入的源**；任何写入路径都不再引用它。
LEGACY_BASE_DIR = os.path.normpath(os.path.expanduser("~/.novel_assistant"))

# FTS5 的影子表（内容由虚拟表自行维护，不能按行数对账）
_FTS_SHADOW_SUFFIXES = (
    "_data", "_idx", "_content", "_docsize", "_config",
    "_segments", "_segdir", "_stat",
)


def default_base_dir() -> str:
    """情节记忆库的默认目录 = 软件目录内的 DATA_DIR。

    调用时取 app.core.paths 的 module 属性（不 from-import 常量），
    因此 LIZUI_DATA_DIR 改道与 monkeypatch.setattr(paths, "DATA_DIR", ...) 都生效。
    """
    from app.core import paths as _paths

    return os.path.dirname(str(_paths.episodic_memory_db_path()))


def open_sqlite_snapshot(db_path: str) -> Tuple[sqlite3.Connection, str]:
    """以**副本**方式只读打开 sqlite，原库目录一个文件都不新增。

    实测：mode=ro 打开 WAL 库仍会在原目录生成 -shm（等于污染用户数据），
    所以先把主文件与 -wal 快照到临时目录，再在临时目录里打开。
    返回 (连接, 临时目录)；调用方负责 conn.close() 与删除临时目录。
    """
    tmpdir = tempfile.mkdtemp(prefix="lzh_sqlite_snapshot_")
    snapshot = os.path.join(tmpdir, "snapshot.db")
    try:
        shutil.copy2(db_path, snapshot)
        wal = db_path + "-wal"
        if os.path.isfile(wal):
            shutil.copy2(wal, snapshot + "-wal")
    except OSError:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    return sqlite3.connect(snapshot), tmpdir


def sqlite_table_counts(db_path: str) -> Dict[str, int]:
    """逐表 count(*)。跳过 sqlite 内部表、FTS5 虚拟表与其影子表。

    只读**副本**：绝不在原库目录留下 -wal/-shm（对用户数据零接触）。
    """
    counts: Dict[str, int] = {}
    if not os.path.isfile(db_path):
        return counts
    conn, tmpdir = open_sqlite_snapshot(db_path)
    try:
        rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
        for name, sql in rows:
            if name.startswith("sqlite_"):
                continue
            if sql and "VIRTUAL TABLE" in sql.upper():
                continue
            if name.endswith(_FTS_SHADOW_SUFFIXES):
                continue
            counts[name] = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)
    return counts


def checkpoint_sqlite(db_path: str) -> None:
    """铁律 2：动 sqlite 之前先 wal_checkpoint(TRUNCATE)，把 -wal/-shm 归并进主文件。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.commit()
    finally:
        conn.close()


def copy_sqlite(src: str, dst: str) -> None:
    """用 SQLite 自己的 backup API 复制（WAL 下也一致；只读源，不移动）。"""
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    src_conn = sqlite3.connect(src)
    try:
        dst_conn = sqlite3.connect(dst)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def import_legacy_episodic_db(
    target_dir: Optional[str] = None,
    legacy_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """把旧 home 目录里的情节记忆库**复制**进软件目录（一次性、幂等）。

    只读旧库、不移动、不删除。返回 status：
      no-legacy | already-migrated | imported | reconcile-failed | same-path
    """
    legacy = legacy_dir or LEGACY_BASE_DIR
    src = os.path.join(legacy, EpisodicMemoryDB.DB_FILE)
    if not os.path.isfile(src):
        return {"status": "no-legacy", "source": src}

    tgt_dir = target_dir or default_base_dir()
    dst = os.path.join(tgt_dir, EpisodicMemoryDB.DB_FILE)
    if os.path.abspath(src) == os.path.abspath(dst):
        return {"status": "same-path", "target": dst}

    if os.path.isfile(dst):
        existing = sqlite_table_counts(dst).get("episodes", 0)
        if existing > 0:
            # 铁律 3 的幂等面：目标已有数据，绝不覆盖
            return {"status": "already-migrated", "target": dst, "episodes": existing}
        # 目标是 0 行的空壳：改名留一版再写，不删
        os.replace(dst, dst + f".pre-import-{time.strftime('%Y%m%d')}")

    checkpoint_sqlite(src)
    copy_sqlite(src, dst)

    src_counts = sqlite_table_counts(src)
    dst_counts = sqlite_table_counts(dst)
    if src_counts != dst_counts:
        # 铁律 3：对账不等即回滚刚写出的新库，旧库原封不动
        try:
            os.remove(dst)
        except OSError:
            logger.error("[EpisodicMemory] 回滚失败，需手工删除 %s", dst)
        return {
            "status": "reconcile-failed",
            "source": src,
            "target": dst,
            "src_counts": src_counts,
            "dst_counts": dst_counts,
        }

    logger.info("[EpisodicMemory] 旧库已复制进软件目录：%s → %s", src, dst)
    return {"status": "imported", "source": src, "target": dst, "counts": dst_counts}


# ============================================================
# EpisodicMemoryDB — SQLite + FTS5 数据库
# ============================================================

class EpisodicMemoryDB:
    """
    基于 SQLite + FTS5 的情节记忆数据库。
    
    表结构:
      - episodes: 主表，存储所有情节记忆
      - episodes_fts: FTS5 虚拟表，提供全文检索能力
      - sessions: 会话元数据表
    """
    
    DB_FILE = "episodic_memory.db"
    
    def __init__(self, base_dir: str = None):
        # base_dir 为空时落到软件目录（DATA_DIR），不再有 ~ 兜底（T-184 / 审计 A1）
        self._base_dir = base_dir or default_base_dir()
        os.makedirs(self._base_dir, exist_ok=True)
        self._db_path = os.path.join(self._base_dir, self.DB_FILE)
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()
    
    def _init_db(self):
        """初始化数据库和 FTS5 索引"""
        # check_same_thread=False：P3 起对话链路经 asyncio.to_thread 访问单例，
        # 连接可能在不同工作线程上使用。CPython sqlite3 threadsafety=3（serialized）
        # 已在 SQLite 层串行化同连接并发访问，官方支持该用法。
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        
        # 主表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS episodes (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                tool_calls TEXT DEFAULT '',
                importance REAL DEFAULT 0.0,
                tags TEXT DEFAULT '',
                token_count INTEGER DEFAULT 0,
                metadata_json TEXT DEFAULT '{}',
                scope_key TEXT NOT NULL DEFAULT 'global'
            )
        """)
        self._migrate_scope_key()
        
        # FTS5 虚拟表（中文优先使用 trigram tokenizer，次选 unicode61）
        try:
            self._conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                    content,
                    tags,
                    content='episodes',
                    content_rowid='rowid',
                    tokenize='trigram'
                )
            """)
        except Exception:
            try:
                self._conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                        content,
                        tags,
                        content='episodes',
                        content_rowid='rowid',
                        tokenize='unicode61'
                    )
                """)
            except Exception as e:
                logger.warning(f"[EpisodicMemory] FTS5 创建失败，降级为 LIKE 搜索: {e}")
        
        # 会话元数据表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                started_at REAL NOT NULL,
                ended_at REAL,
                title TEXT DEFAULT '',
                episode_count INTEGER DEFAULT 0,
                model_used TEXT DEFAULT '',
                metadata_json TEXT DEFAULT '{}'
            )
        """)
        
        # 索引
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_session ON episodes(session_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_timestamp ON episodes(timestamp)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_importance ON episodes(importance)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_scope ON episodes(scope_key)")

        self._conn.commit()
        logger.info(f"[EpisodicMemory] 数据库初始化完成: {self._db_path}")
    
    def _migrate_scope_key(self) -> None:
        """幂等迁移：旧库加 scope_key 列，按 tags/metadata 的 novel 回填。

        无归属存量一律 global（只在通用对话召回，不丢弃）；重复执行无副作用。
        FTS 虚拟表结构不动，scope 过滤走主表列。
        """
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(episodes)")}
        if "scope_key" not in cols:
            self._conn.execute(
                "ALTER TABLE episodes ADD COLUMN scope_key TEXT NOT NULL DEFAULT 'global'"
            )
        # 回填：tags 含 novel:<id> 或 metadata_json 含 novel_id 的旧行归作品；
        # 只动仍为 global 的行，迁移后新写入的归属不被覆盖。
        rows = self._conn.execute(
            "SELECT id, tags, metadata_json FROM episodes WHERE scope_key = 'global'"
        ).fetchall()
        for row in rows:
            novel_id = ""
            m = re.search(r"(?:^|,)novel:([^,\s]+)", row["tags"] or "")
            if m:
                novel_id = m.group(1).strip()
            if not novel_id:
                try:
                    meta = json.loads(row["metadata_json"] or "{}")
                    novel_id = str(meta.get("novel_id") or "").strip()
                except Exception:
                    novel_id = ""
            if novel_id:
                if novel_id.startswith("bridge-"):
                    novel_id = novel_id[len("bridge-"):]
                self._conn.execute(
                    "UPDATE episodes SET scope_key = ? WHERE id = ?",
                    (f"novel:{novel_id}", row["id"]),
                )
        self._conn.commit()

    def reassign_scope(self, from_scope: str, to_scope: str) -> int:
        """转化继承：整批改挂归属（project->novel / fusion->project）。"""
        from app.core.memory_scope import reassign_scope as _reassign

        n = _reassign(self._conn, "episodes", from_scope, to_scope)
        self._conn.commit()
        return n

    def insert_episode(self, episode: Episode) -> bool:
        """插入一条情节记忆"""
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO episodes
                   (id, session_id, timestamp, role, content, tool_calls,
                    importance, tags, token_count, metadata_json, scope_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (episode.id, episode.session_id, episode.timestamp, episode.role,
                 episode.content, episode.tool_calls, episode.importance,
                 episode.tags, episode.token_count, episode.metadata_json,
                 _normalize_scope(getattr(episode, "scope_key", "global")))
            )
            
            # 同步到 FTS5
            try:
                self._conn.execute(
                    "INSERT INTO episodes_fts(rowid, content, tags) VALUES (last_insert_rowid(), ?, ?)",
                    (episode.content, episode.tags)
                )
            except Exception as exc:
                logger.debug("[episodic_memory] Suppressed: %s", exc)
            
            self._conn.commit()
            return True
        except Exception as e:
            logger.error(f"[EpisodicMemory] 插入失败: {e}")
            return False
    
    def search_fts(self, query: str, limit: int = 20, min_importance: float = 0.0, novel_id: Optional[str] = None, scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """FTS5 全文检索（中文自动降级为 LIKE）。

        scope_key=None 表示作者管理面全量检索（记忆管理 UI）；模型召回
        必须传当前归属，只看当前归属+global。novel_id 为旧口径兼容：
        未显式传 scope 时等价 novel:<id>。
        """
        if novel_id and scope_key == "global":
            scope_key = f"novel:{novel_id}"
        results = []
        cleaned_query = re.sub(r'["\'\*\?]', ' ', query).strip()
        if not cleaned_query:
            return []
        
        # FTS5 的运算符不能当字面量：`-` 是 NOT、`:` 是列过滤、`^` 是行首。
        # T-477 实测：提问「记住 MEM-NONSTREAM-9」在 FTS5 里解析成
        # 「记住 AND MEM NOT NONSTREAM NOT 9」，于是只共用「记住」的旧记忆被命中。
        # 只清洗喂给 MATCH 的这一份，cleaned_query 仍是各层 LIKE 的原口径。
        fts_query = re.sub(r"[-()\"*?:^]", " ", cleaned_query).strip()

        # 先尝试 FTS5
        try:
            if not fts_query:
                raise ValueError("FTS5 查询为空（原文全是运算符）")
            _scope_clause, _scope_params = (
                ("1=1", []) if scope_key is None else _scope_sql(scope_key, "e.scope_key")
            )
            cursor = self._conn.execute(
                f"""SELECT e.*, fts.rank
                   FROM episodes_fts fts
                   JOIN episodes e ON e.rowid = fts.rowid
                   WHERE episodes_fts MATCH ?
                   AND e.importance >= ? AND {_scope_clause}
                   ORDER BY fts.rank
                   LIMIT ?""",
                (fts_query, min_importance, *_scope_params, limit)
            )
            for row in cursor:
                ep = self._row_to_episode(row)
                snippet = self._extract_snippet(ep.content, cleaned_query)
                results.append(MemorySearchResult(episode=ep, score=abs(row["rank"]), snippet=snippet))
        except Exception:
            # FTS5 不可用，降级为 LIKE 搜索
            results = self._search_like(cleaned_query, limit, min_importance, scope_key)
        
        # FTS5 无结果时降级为多词 LIKE 搜索
        if not results:
            results = self._search_like(cleaned_query, limit, min_importance, scope_key)

        # 自然语言句子兜底提炼（如"请问突破元丹境有什么限制？"提炼"突破元丹境"或核心词）
        if not results and len(cleaned_query) > 3:
            kw = re.sub(r'^(请问|请教|问一下|请分析|请|帮我|想知道|查找|搜索)', '', cleaned_query)
            kw = re.sub(r'(有什么|是什么|怎么|如何|限制|要求|影响|有哪些|吗|呢|吧|？|\?)+$', '', kw).strip()
            if kw and kw != cleaned_query and self._term_weight(kw) > 0:
                results = self._search_like(kw, limit, min_importance, scope_key)
            if not results:
                # T-477：ngram 兜底改为「带信息量的连续片段」——不再是逐词命中即相关
                results = self._search_ngram_fallback(kw or cleaned_query, limit, min_importance, scope_key)

        return results
    
    def _episode_total(self) -> int:
        """库里有多少片段（IDF 的分母）。数不出来时按 0（信息量退化为 1.0）。"""
        try:
            return int(self._conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])
        except Exception as e:  # noqa: BLE001 - 计数失败只影响打分，不影响检索
            logger.debug(f"[EpisodicMemory] 片段总数读取失败: {e}")
            return 0

    def _term_df(self, term: str) -> int:
        """含该词的片段数（IDF 的分子），口径与召回一致：字面 LIKE、只数达标片段。"""
        try:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM episodes WHERE content LIKE ? AND importance >= ?",
                (f"%{term}%", INJECT_MIN_IMPORTANCE),
            ).fetchone()
            return int(row[0])
        except Exception as e:  # noqa: BLE001 - 计数失败只影响打分，不影响检索
            logger.debug(f"[EpisodicMemory] 词频读取失败({term!r}): {e}")
            return 0

    def _term_weight(self, term: str, total: Optional[int] = None) -> float:
        """候选词的信息量（0 = 不许据此召回）。口径全在 term_information() 里。"""
        _total = self._episode_total() if total is None else total
        return term_information(term, self._term_df(term) if _total else 0, _total)

    def _search_literal(self, term: str, limit: int, min_importance: float, scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """单个**连续片段**的字面匹配（不拆词）。

        为什么不复用 _search_like 的按空格拆交集：ngram 是提问的**连续**子串，拆开之后
        「把 1」=「把」且「1」，几乎任何一段正文都满足 —— 那是 T-477 实测的第二条误召
        来源（T-467 第 E 轮把上一轮的答复整段拉了进来）。这里要的是「这段字真的出现过」。
        """
        results: List[MemorySearchResult] = []
        try:
            _clause, _params = ("1=1", []) if scope_key is None else _scope_sql(scope_key)
            cursor = self._conn.execute(
                f"""SELECT * FROM episodes
                   WHERE content LIKE ? AND importance >= ? AND {_clause}
                   ORDER BY importance DESC, timestamp DESC
                   LIMIT ?""",
                (f"%{term}%", min_importance, *_params, limit),
            )
            for row in cursor:
                ep = self._row_to_episode(row)
                results.append(MemorySearchResult(
                    episode=ep, score=ep.importance, snippet=self._extract_snippet(ep.content, term)
                ))
        except Exception as e:  # noqa: BLE001 - 检索失败按 0 命中处理
            logger.error(f"[EpisodicMemory] 片段检索失败({term!r}): {e}")
        return results

    @staticmethod
    def _ngram_candidates(target_str: str) -> List[str]:
        """提问 -> 候选片段：中文连续段取 3/2/4-gram，拉丁/数字取**整词**（T-477）。

        为什么不给拉丁词切子串：`MEM-NONSTREAM-9` 的 3-gram「MEM」在
        `记住 MEM-RECALL-777` 里也有，于是两条毫不相干的记录被判成「相关」——
        实测就是这条把旧的标记记忆塞进了写入轮的上下文。中文没有分词器，
        子串是唯一可行的近似；拉丁技术串本身是完整词，切碎只剩巧合。
        """
        latin: List[str] = []
        chinese: List[str] = []
        run: List[str] = []
        run_is_cjk = False

        def _flush() -> None:
            if not run:
                return
            text = "".join(run)
            if run_is_cjk:
                for n in (3, 2, 4):
                    if len(text) < n:
                        continue
                    for i in range(len(text) - n + 1):
                        gram = text[i:i + n]
                        if gram not in chinese:
                            chinese.append(gram)
            elif text not in latin:
                latin.append(text)

        for ch in target_str:
            is_cjk = "\u4e00" <= ch <= "\u9fff"
            is_alnum = ch.isalnum() and not is_cjk
            # 连字符/下划线/点是技术词的**内部**字符（MEM-NONSTREAM-9 是一个词），
            # 拆开之后「MEM」就成了另一个词的碎片 —— 正是要避免的那种巧合。
            joins_latin = ch in "-_." and run and not run_is_cjk
            if not (is_cjk or is_alnum or joins_latin):
                _flush()
                run, run_is_cjk = [], False
                continue
            if run and is_cjk != run_is_cjk:
                _flush()
                run = []
            run_is_cjk = is_cjk
            run.append(ch)
        _flush()
        # 上限只用来控制 df 计数次数，但**不许把拉丁整词挤掉**：长中文提问的 3/2/4-gram
        # 轻易超过 40 个，若按「先中文后拉丁」截断，MEM-X 这类唯一的高精度候选会静默
        # 消失 —— 那等于又回到「切碎只剩巧合」的老路。故先给拉丁整词留位。
        budget = max(0, NGRAM_MAX_CANDIDATES - len(latin))
        return (chinese[:budget] + latin)[:NGRAM_MAX_CANDIDATES]

    def _search_ngram_fallback(self, target_str: str, limit: int, min_importance: float, scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """按 3/2/4-gram 兜底检索：只让**带信息量的连续片段**把一条记忆拉进来（T-477）。

        与原实现的差别只有两处，都是为了「命中一个词 ≠ 命中一件事」：
          1) 候选词先过 term_information() 门槛（操作词/功能词/处处都有的词直接淘汰），
             并按信息量从高到低试 —— 具体片段优先于 2-gram 片段；
          2) 命中必须是**整段字面**出现（_search_literal），不再拆词求交集。
        条数上限仍由 limit 决定，与原实现一致。
        """
        if not target_str:
            return []
        total = self._episode_total()
        ranked = []
        for gram in self._ngram_candidates(target_str):
            weight = term_information(gram, self._term_df(gram) if total else 0, total)
            if weight > 0:
                ranked.append((weight, gram))
        ranked.sort(key=lambda it: it[0], reverse=True)
        results: List[MemorySearchResult] = []
        existing_ids = set()
        for weight, gram in ranked:
            for r in self._search_literal(gram, limit, min_importance, scope_key):
                if r.episode.id in existing_ids:
                    continue
                r.score = weight
                results.append(r)
                existing_ids.add(r.episode.id)
            if len(results) >= limit:
                break
        return results

    def _search_like(self, query: str, limit: int, min_importance: float, scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """LIKE 降级搜索（支持多词拆分交集检索）"""
        results = []
        try:
            # 防止超长上下文（如 10 万字熔书正文）拆出上千词导致 SQLite 报
            # "Expression tree is too large (maximum depth 1000)"
            safe_query = (query or "").strip()[:2000]
            raw_terms = [t.strip() for t in safe_query.split() if t.strip()]
            seen: set[str] = set()
            terms: List[str] = []
            for t in raw_terms:
                if t not in seen:
                    seen.add(t)
                    terms.append(t)
                if len(terms) >= 12:
                    break
            if not terms and safe_query:
                terms = [safe_query]
            if not terms:
                return []
            where_clauses = " AND ".join(["content LIKE ?"] * len(terms))
            _clause, _sparams = ("1=1", []) if scope_key is None else _scope_sql(scope_key)
            params = [f"%{t}%" for t in terms] + [min_importance, *_sparams, limit]
            cursor = self._conn.execute(
                f"""SELECT * FROM episodes
                   WHERE ({where_clauses}) AND importance >= ? AND {_clause}
                   ORDER BY importance DESC, timestamp DESC
                   LIMIT ?""",
                params
            )
            for row in cursor:
                ep = self._row_to_episode(row)
                snippet = self._extract_snippet(ep.content, query)
                results.append(MemorySearchResult(episode=ep, score=ep.importance, snippet=snippet))
        except Exception as e:
            logger.error(f"[EpisodicMemory] LIKE搜索失败: {e}")
        return results
    
    def _extract_snippet(self, content: str, query: str, context_chars: int = 80) -> str:
        """提取搜索摘要（高亮关键词周围的上下文）"""
        idx = content.lower().find(query.lower())
        if idx == -1:
            return content[:150] + "..." if len(content) > 150 else content
        
        start = max(0, idx - context_chars)
        end = min(len(content), idx + len(query) + context_chars)
        snippet = content[start:end]
        if start > 0:
            snippet = "..." + snippet
        if end < len(content):
            snippet = snippet + "..."
        return snippet
    
    def get_session_episodes(self, session_id: str, limit: int = 100) -> List[Episode]:
        """获取指定会话的所有情节"""
        cursor = self._conn.execute(
            "SELECT * FROM episodes WHERE session_id = ? ORDER BY timestamp LIMIT ?",
            (session_id, limit)
        )
        return [self._row_to_episode(row) for row in cursor]
    
    def get_recent_episodes(self, hours: int = 24, limit: int = 100) -> List[Episode]:
        """获取最近 N 小时的情节"""
        cutoff = time.time() - hours * 3600
        cursor = self._conn.execute(
            "SELECT * FROM episodes WHERE timestamp >= ? ORDER BY timestamp DESC LIMIT ?",
            (cutoff, limit)
        )
        return [self._row_to_episode(row) for row in cursor]
    
    def get_high_importance_episodes(self, min_score: float = 0.5, limit: int = 50) -> List[Episode]:
        """获取高重要性情节"""
        cursor = self._conn.execute(
            "SELECT * FROM episodes WHERE importance >= ? ORDER BY importance DESC, timestamp DESC LIMIT ?",
            (min_score, limit)
        )
        return [self._row_to_episode(row) for row in cursor]
    
    def list_explicit_memories(
        self,
        limit: int = 3,
        min_importance: float = INJECT_MIN_IMPORTANCE,
        scope_key: Optional[str] = "global",
    ) -> List[Episode]:
        """跨会话列出「作者明确要求记住」的条目（**不看**当前措辞是否词面命中）。

        T-467 实测的断点：库里存的是「记住 MEM-RECALL-777」，而新会话问的是
        「我让你记的标记是什么」—— 两句没有一个共同 n-gram，FTS5 与 LIKE 双双落空
        （实测 0 命中，包括「自然语言兜底提炼」那一层）。所以这类条目单独走一条
        **只看它是不是作者要求记的**的通道：role='user' 且含明确记忆措辞。
        跨会话天然成立：session_id 不参与过滤（本方法的整个意义就在这里）。
        但归属必须过滤：只看当前归属+global，显式记忆不许串台。
        """
        markers = [m for m in EXPLICIT_MEMORY_MARKERS if m]
        if not markers:
            return []
        clause = " OR ".join(["content LIKE ?"] * len(markers))
        _sclause, _sparams = ("1=1", []) if scope_key is None else _scope_sql(scope_key)
        params: List[Any] = [f"%{m}%" for m in markers]
        params.extend([float(min_importance), *_sparams, max(1, int(limit))])
        try:
            cursor = self._conn.execute(
                f"""SELECT * FROM episodes
                    WHERE role = 'user' AND ({clause}) AND importance >= ? AND {_sclause}
                    ORDER BY importance DESC, timestamp DESC
                    LIMIT ?""",
                params,
            )
            return [self._row_to_episode(row) for row in cursor]
        except Exception as e:
            logger.error(f"[EpisodicMemory] 显式记忆查询失败: {e}")
            return []

    def recall_by_timeframe(self, start_ts: float, end_ts: float, query: str = "", scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """按时间范围召回记忆（如"上个月的对话"），归属过滤同召回口径。"""
        results = []
        _clause, _params = ("1=1", []) if scope_key is None else _scope_sql(scope_key)
        if query:
            cursor = self._conn.execute(
                f"""SELECT * FROM episodes
                   WHERE timestamp BETWEEN ? AND ? AND content LIKE ? AND {_clause}
                   ORDER BY importance DESC LIMIT 50""",
                (start_ts, end_ts, f"%{query}%", *_params)
            )
        else:
            cursor = self._conn.execute(
                f"SELECT * FROM episodes WHERE timestamp BETWEEN ? AND ? AND {_clause} ORDER BY importance DESC LIMIT 50",
                (start_ts, end_ts, *_params)
            )
        
        for row in cursor:
            ep = self._row_to_episode(row)
            snippet = self._extract_snippet(ep.content, query) if query else ep.content[:150]
            results.append(MemorySearchResult(episode=ep, score=ep.importance, snippet=snippet))
        
        return results
    
    def insert_session(self, session_id: str, title: str = "", model: str = ""):
        """记录会话元数据"""
        self._conn.execute(
            "INSERT OR REPLACE INTO sessions (id, started_at, title, model_used) VALUES (?, ?, ?, ?)",
            (session_id, time.time(), title, model)
        )
        self._conn.commit()
    
    def update_session_end(self, session_id: str, episode_count: int):
        """更新会话结束信息"""
        self._conn.execute(
            "UPDATE sessions SET ended_at = ?, episode_count = ? WHERE id = ?",
            (time.time(), episode_count, session_id)
        )
        self._conn.commit()
    
    def get_stats(self) -> Dict:
        """获取统计"""
        total = self._conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
        sessions = self._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        avg_importance = self._conn.execute("SELECT AVG(importance) FROM episodes").fetchone()[0] or 0
        date_range = self._conn.execute("SELECT MIN(timestamp), MAX(timestamp) FROM episodes").fetchone()
        return {
            "total_episodes": total,
            "total_sessions": sessions,
            "avg_importance": round(avg_importance, 3),
            "earliest": date_range[0],
            "latest": date_range[1],
        }
    
    def list_recent(self, limit: int = 20) -> List[Dict]:
        """最近记忆（时间倒序）——供记忆管理 UI 展示作者被记住了什么"""
        try:
            cursor = self._conn.execute(
                "SELECT id, session_id, timestamp, role, content, importance, tags, scope_key "
                "FROM episodes ORDER BY timestamp DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            )
            return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            logger.error(f"[EpisodicMemory] 记忆列表失败: {e}")
            return []

    def delete_episode(self, episode_id: str) -> bool:
        """删除单条情节记忆（同步清理 FTS 行；rowid 先取后删，顺序不能反）"""
        try:
            cur = self._conn.execute("SELECT rowid FROM episodes WHERE id = ?", (episode_id,))
            row = cur.fetchone()
            if not row:
                return False
            rowid = row[0]
            try:
                self._conn.execute("DELETE FROM episodes_fts WHERE rowid = ?", (rowid,))
            except Exception as exc:
                logger.debug("[episodic_memory] Suppressed: %s", exc)
            self._conn.execute("DELETE FROM episodes WHERE id = ?", (episode_id,))
            self._conn.commit()
            return True
        except Exception as e:
            logger.error(f"[EpisodicMemory] 删除失败: {e}")
            return False

    def clear_all(self) -> int:
        """清空全部情节记忆与会话元数据，返回删除条数（作者控制权兜底）"""
        try:
            cur = self._conn.execute("SELECT COUNT(*) FROM episodes")
            n = int(cur.fetchone()[0])
            try:
                self._conn.execute("DELETE FROM episodes_fts")
            except Exception as exc:
                logger.debug("[episodic_memory] Suppressed: %s", exc)
            self._conn.execute("DELETE FROM episodes")
            self._conn.execute("DELETE FROM sessions")
            self._conn.commit()
            logger.info(f"[EpisodicMemory] 已清空 {n} 条情节记忆")
            return n
        except Exception as e:
            logger.error(f"[EpisodicMemory] 清空失败: {e}")
            return 0

    def prune_old_episodes(self, keep_days: int = 90, min_importance: float = 0.3):
        """清理旧的低重要性情节"""
        cutoff = time.time() - keep_days * 86400
        cursor = self._conn.execute(
            "DELETE FROM episodes WHERE timestamp < ? AND importance < ?",
            (cutoff, min_importance)
        )
        deleted = cursor.rowcount
        self._conn.commit()
        # 重建 FTS
        try:
            self._conn.execute("INSERT INTO episodes_fts(episodes_fts) VALUES('rebuild')")
            self._conn.commit()
        except Exception as exc:
            logger.debug("[episodic_memory] Suppressed: %s", exc)
        return deleted
    
    def _row_to_episode(self, row) -> Episode:
        return Episode(
            id=row["id"], session_id=row["session_id"],
            timestamp=row["timestamp"], role=row["role"],
            content=row["content"], tool_calls=row["tool_calls"],
            importance=row["importance"], tags=row["tags"],
            token_count=row["token_count"], metadata_json=row["metadata_json"],
            scope_key=(row["scope_key"] if "scope_key" in row.keys() else "global") or "global",
        )
    
    def close(self):
        if self._conn:
            self._conn.close()


# ============================================================
# EpisodicMemory — 高层接口
# ============================================================

class EpisodicMemory:
    """
    情节记忆高层接口 — 对标 Hermes state.db 情节记忆召回。
    
    使用方式:
      1. 对话开始时调用 start_session()
      2. 每条消息调用 record_message()
      3. 需要回忆时调用 recall()
      4. 对话结束时调用 end_session()
    """
    
    def __init__(self, base_dir: str = None):
        self.db = EpisodicMemoryDB(base_dir)
        self.scorer = ImportanceScorer()
        self._current_session_id: Optional[str] = None
        self._episode_count = 0
        logger.info("[EpisodicMemory] 情节记忆系统初始化完成")
    
    def start_session(self, title: str = "", model: str = "") -> str:
        """开始新会话"""
        self._current_session_id = f"sess_{uuid.uuid4().hex[:12]}"
        self._episode_count = 0
        self.db.insert_session(self._current_session_id, title, model)
        logger.info(f"[EpisodicMemory] 新会话: {self._current_session_id}")
        return self._current_session_id
    
    def record_message(self, role: str, content: str, tool_calls: List[Dict] = None,
                       tags: List[str] = None, metadata: Dict = None,
                       scope_key: str = "global") -> Optional[str]:
        """记录一条消息为情节记忆"""
        if not self._current_session_id:
            self.start_session()
        
        has_tools = tool_calls is not None and len(tool_calls) > 0
        importance = self.scorer.score(role, content, has_tools)
        
        if not self.scorer.should_persist(importance):
            return None  # 不重要的消息不持久化
        
        episode_id = f"ep_{uuid.uuid4().hex[:12]}"
        episode = Episode(
            id=episode_id,
            session_id=self._current_session_id,
            timestamp=time.time(),
            role=role,
            content=content[:10000],  # 限制单条长度
            tool_calls=json.dumps(tool_calls, ensure_ascii=False) if tool_calls else "",
            importance=importance,
            tags=",".join(tags) if tags else "",
            token_count=len(content) // 3,  # 粗略估算
            metadata_json=json.dumps(metadata, ensure_ascii=False) if metadata else "{}",
            scope_key=_normalize_scope(scope_key),
        )
        
        self.db.insert_episode(episode)
        self._episode_count += 1
        return episode_id
    
    def recall(self, query: str, limit: int = 10, min_importance: float = 0.1, novel_id: Optional[str] = None, scope_key: Optional[str] = "global") -> List[Dict]:
        """召回相关记忆（归属过滤：当前归属+global；scope_key=None 仅管理面）。"""
        results = self.db.search_fts(query, limit, min_importance, novel_id=novel_id, scope_key=scope_key)
        return [
            {
                "id": r.episode.id,
                "role": r.episode.role,
                "content": r.episode.content[:500],
                "snippet": r.snippet,
                "importance": r.episode.importance,
                "timestamp": r.episode.timestamp,
                "tags": r.episode.tags,
                "score": r.score,
                "session_id": r.episode.session_id,
                "scope_key": r.episode.scope_key,
            }
            for r in results
        ]
    
    def search_fts(self, query: str, limit: int = 20, min_importance: float = 0.0, novel_id: Optional[str] = None, scope_key: Optional[str] = "global") -> List[MemorySearchResult]:
        """FTS5 全文检索（直接委托给底层数据库，返回 MemorySearchResult 实体列表）"""
        return self.db.search_fts(query, limit, min_importance, novel_id=novel_id, scope_key=scope_key)

    def reassign_scope(self, from_scope: str, to_scope: str) -> int:
        return self.db.reassign_scope(from_scope, to_scope)

    def recall_timeframe(self, description: str, query: str = "", scope_key: Optional[str] = "global") -> List[Dict]:
        """
        按时间描述召回（如"上个月的对话"、"昨天的讨论"）。
        解析时间描述 -> 计算时间范围 -> 召回。
        """
        now = time.time()
        desc_lower = description.lower()
        
        # 简单时间解析
        if "今天" in desc_lower or "today" in desc_lower:
            start = now - 86400
        elif "昨天" in desc_lower or "yesterday" in desc_lower:
            start = now - 2 * 86400
        elif "上周" in desc_lower or "last week" in desc_lower:
            start = now - 14 * 86400
        elif "上个月" in desc_lower or "last month" in desc_lower:
            start = now - 60 * 86400
        elif "最近" in desc_lower or "recent" in desc_lower:
            start = now - 7 * 86400
        else:
            start = now - 30 * 86400  # 默认30天
        
        results = self.db.recall_by_timeframe(start, now, query, scope_key=scope_key)
        return [
            {
                "id": r.episode.id,
                "content": r.episode.content[:500],
                "snippet": r.snippet,
                "importance": r.episode.importance,
                "timestamp": r.episode.timestamp,
                "session_id": r.episode.session_id,
            }
            for r in results[:20]
        ]
    
    def end_session(self):
        """结束当前会话"""
        if self._current_session_id:
            self.db.update_session_end(self._current_session_id, self._episode_count)
            logger.info(f"[EpisodicMemory] 会话结束: {self._current_session_id} ({self._episode_count} 条情节)")
            self._current_session_id = None
            self._episode_count = 0
    
    def get_injection_hits(self, query: str, top_k: int = 5, scope_key: str = "global") -> List[Dict]:
        """注入用的**词面**命中列表（带 id，便于账本记账）。

        检索逻辑就是 recall()，不另起一套；只把注入口径的最低重要性固定成
        INJECT_MIN_IMPORTANCE（原 get_injection_prompt 内联写死 0.2 的那一处）。
        """
        if not (query or "").strip():
            return []
        return self.recall(query, top_k, min_importance=INJECT_MIN_IMPORTANCE, scope_key=scope_key)

    def recall_explicit(self, limit: int = 3, scope_key: str = "global") -> List[Dict]:
        """跨会话「明确要求记住」的条目（与 recall() 同一输出形状）。"""
        return [
            {
                "id": ep.id,
                "role": ep.role,
                "content": ep.content[:500],
                "snippet": ep.content[:150] + ("..." if len(ep.content) > 150 else ""),
                "importance": ep.importance,
                "timestamp": ep.timestamp,
                "tags": ep.tags,
                "score": ep.importance,
                "session_id": ep.session_id,
                "scope_key": ep.scope_key,
            }
            for ep in self.db.list_explicit_memories(limit, scope_key=scope_key)
        ]

    def get_injection_prompt(self, query: str = "", top_k: int = 5, scope_key: str = "global") -> str:
        """获取记忆注入提示（用于 System Prompt 注入）"""
        results = self.get_injection_hits(query, top_k, scope_key=scope_key) if query else []
        if not results:
            return ""
        
        lines = ["<episodic-memory>"]
        for r in results:
            lines.append(f"  [{r['role']}] (重要性:{r['importance']:.1f}) {r['snippet']}")
        lines.append("</episodic-memory>")
        return "\n".join(lines)
    
    def list_recent(self, limit: int = 20) -> List[Dict]:
        """最近记忆（时间倒序）——供记忆管理 UI 展示作者被记住了什么"""
        return self.db.list_recent(limit)

    def delete_episode(self, episode_id: str) -> bool:
        """删除单条情节记忆"""
        return self.db.delete_episode(episode_id)

    def clear_all(self) -> int:
        """清空全部情节记忆与会话元数据，返回删除条数"""
        return self.db.clear_all()

    def get_stats(self) -> Dict:
        """获取统计"""
        db_stats = self.db.get_stats()
        db_stats["current_session"] = self._current_session_id
        db_stats["current_episode_count"] = self._episode_count
        return db_stats


# ============================================================
# 全局单例 + 工具注册
# ============================================================

_episodic_memory: Optional[EpisodicMemory] = None

def get_episodic_memory() -> EpisodicMemory:
    global _episodic_memory
    if _episodic_memory is None:
        # 显式传落点（调用时解析），不再靠 ~ 兜底
        _episodic_memory = EpisodicMemory(base_dir=default_base_dir())
    return _episodic_memory


def initialize_episodic_memory_tools():
    """注册情节记忆工具到 Agent 工具总线"""
    from app.core.agent_tool_registry import AgentToolRegistry
    
    registry = AgentToolRegistry()
    
    # 批2记忆真隔离：工具带本轮 scope（服务端 ContextVar 注入，schema 不给
    # 模型 scope 参数）。无上下文 fail-closed：召回只读 global，record 拒绝，
    # 不再把作品内容写进 global 全归属可见。
    def _tool_scope() -> Optional[str]:
        from app.core.memory_scope import current_scope

        return current_scope()

    async def episodic_recall(query: str, limit: int = 10):
        """搜索情节记忆（本归属+global）"""
        mem = get_episodic_memory()
        return mem.recall(query, limit, scope_key=_tool_scope() or "global")

    async def episodic_recall_timeframe(description: str, query: str = ""):
        """按时间范围召回记忆（本归属+global）"""
        mem = get_episodic_memory()
        return mem.recall_timeframe(description, query,
                                    scope_key=_tool_scope() or "global")

    async def episodic_record(role: str, content: str, tags: str = ""):
        """手动记录一条情节记忆（写本轮归属，无归属拒绝）"""
        scope = _tool_scope()
        if scope is None:
            return {"success": False, "episode_id": None,
                    "error": "当前对话没有记忆归属，未记录（避免写进全局串台）"}
        mem = get_episodic_memory()
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
        ep_id = mem.record_message(role, content, tags=tag_list, scope_key=scope)
        return {"success": ep_id is not None, "episode_id": ep_id, "scope_key": scope}

    async def episodic_stats():
        """获取情节记忆统计"""
        mem = get_episodic_memory()
        stats = mem.get_stats()
        stats["scope_key"] = _tool_scope() or "global"
        return stats

    async def episodic_get_injection(query: str = ""):
        """获取情节记忆注入上下文（本归属+global）"""
        mem = get_episodic_memory()
        context = mem.get_injection_prompt(query, scope_key=_tool_scope() or "global")
        return {"injection_context": context, "has_memory": len(context) > 0}
    
    registry.register_tool(
        "episodic_recall", "搜索情节记忆（全文检索）",
        episodic_recall,
        {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "limit": {"type": "integer", "description": "返回数量", "default": 10},
        }, "required": ["query"]},
        "episodic_memory"
    )
    registry.register_tool(
        "episodic_recall_timeframe", "按时间范围召回记忆（如'上个月的对话'）",
        episodic_recall_timeframe,
        {"type": "object", "properties": {
            "description": {"type": "string", "description": "时间描述（如'上个月'、'昨天'）"},
            "query": {"type": "string", "description": "额外关键词"},
        }, "required": ["description"]},
        "episodic_memory"
    )
    registry.register_tool(
        "episodic_record", "手动记录一条情节记忆",
        episodic_record,
        {"type": "object", "properties": {
            "role": {"type": "string", "description": "角色(user/assistant/system)"},
            "content": {"type": "string", "description": "内容"},
            "tags": {"type": "string", "description": "标签(逗号分隔)"},
        }, "required": ["role", "content"]},
        "episodic_memory"
    )
    registry.register_tool(
        "episodic_stats", "获取情节记忆统计信息",
        episodic_stats, {"type": "object", "properties": {}},
        "episodic_memory"
    )
    registry.register_tool(
        "episodic_get_injection", "获取情节记忆注入上下文",
        episodic_get_injection,
        {"type": "object", "properties": {
            "query": {"type": "string", "description": "当前查询"},
        }},
        "episodic_memory"
    )
    
    logger.info("[EpisodicMemory] 注册 5 个工具完成")
