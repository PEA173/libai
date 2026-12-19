"""
assistant_hub.py — 「历史对话」与「助手模式」的本地存储 + 内核会话只读导入。

数据落点（用户 D-25：一律在软件目录内）
  · backend/data/app.db 的 3 张自有表：
      assistant_chat_sessions   会话头（标题 / 模型 / 模式 / 时间 / 来源）
      assistant_chat_messages   逐条消息（seq 严格递增，顺序回填就按它）
      assistant_settings        助手模式的当前值
    DATABASE_PATH 由 app.core.paths 锚定成绝对路径（LIZUI_DATA_DIR 可整体改道），
    绝不落到应用数据目录 / 临时目录 / 用户主目录。

内核侧会话文件（<DSH_HOME>/sessions/**/session.v4.jsonl.zstd）
  只读扫描：解压到内存解析，不写回、不迁移、不改名、不删除。
  列表里以 source="kernel" + read_only=true 标出，界面据此不给改名/删除入口。

写入面（新建 / 追加消息 / 继续对话 / 改名 / 删除 / 清空）一律只落在自有表，
内核文件永远不被本模块写。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.core.paths import DATABASE_PATH, DATA_DIR

# ---------------------------------------------------------------- 表与常量

SESSIONS_TABLE = "assistant_chat_sessions"
MESSAGES_TABLE = "assistant_chat_messages"
SETTINGS_TABLE = "assistant_settings"

SOURCE_LOCAL = "local"
SOURCE_KERNEL = "kernel"
KERNEL_ID_PREFIX = "kernel:"

# 内核会话文件只有这一种命名（版本号进文件名，读到别的版本就当没有）
KERNEL_SESSION_GLOB = "session*.jsonl.zstd"

_MAX_TITLE = 120
_MAX_CONTENT = 20000
#: 分叉时最多接受多少条种子消息（防止调用方把整份超长历史塞进来）
_MAX_FORK_MESSAGES = 200


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _clean(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def session_fingerprint(first_user_text: Any) -> str:
    """三路会话去重指纹（批2D）：同一段对话会同时出现在本软件会话库、内核只读文件、
    前端 localStorage 三处，三处 id 互不相同，只能靠首条用户消息认亲。
    归一化口径与前端 HistoryConsole.sessionFingerprint 逐字一致，改一处必须改两处。"""
    return re.sub(r"\s+", " ", str(first_user_text or "")).strip()[:120]


# ---------------------------------------------------------------- 存储落点

def storage_info() -> Dict[str, Any]:
    """会话数据的真实落点（界面与验收要能把它打出来）。"""
    root = kernel_sessions_root()
    return {
        "db_path": str(DATABASE_PATH),
        "data_dir": str(DATA_DIR),
        "sessions_table": SESSIONS_TABLE,
        "kernel_root": str(root),
        "kernel_root_exists": root.is_dir(),
    }


def kernel_sessions_root() -> Path:
    """内核会话根：与 DSH_HOME 同源，未设环境变量时用内核侧默认值。"""
    raw = os.environ.get("DSH_HOME")
    if raw:
        return Path(raw) / "sessions"
    try:  # 与内核默认值同源，避免两处各写一份路径
        from app.core.dsh_bridge import DEFAULT_DSH_HOME

        return Path(DEFAULT_DSH_HOME) / "sessions"
    except Exception:  # pragma: no cover - 内核模块缺失时退到软件目录
        return DATA_DIR / "dsh-home" / "sessions"


# ---------------------------------------------------------------- 建表

async def ensure_tables(db: Any) -> None:
    await db.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SESSIONS_TABLE} (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            mode TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'local',
            parent_id TEXT NOT NULL DEFAULT '',
            fork_turn INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    # P0-10：老库没有分叉字段时幂等补列（不重建表、不丢数据）
    await _ensure_column(db, SESSIONS_TABLE, "parent_id", "TEXT NOT NULL DEFAULT ''")
    await _ensure_column(db, SESSIONS_TABLE, "fork_turn", "INTEGER NOT NULL DEFAULT 0")
    await db.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MESSAGES_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            content TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    await db.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{MESSAGES_TABLE}_session ON {MESSAGES_TABLE}(session_id, seq)"
    )
    await db.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SETTINGS_TABLE} (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT ''
        )
        """
    )
    await db.commit()


async def _table_columns(db: Any, table: str) -> set[str]:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    rows = await cursor.fetchall()
    # sqlite PRAGMA 的列顺序：cid, name, type, notnull, dflt_value, pk
    return {str(row[1]) for row in rows}


async def _ensure_column(db: Any, table: str, name: str, ddl: str) -> None:
    if name in await _table_columns(db, table):
        return
    await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


# ---------------------------------------------------------------- 会话读写

async def _session_row(db: Any, session_id: str) -> Optional[Dict[str, Any]]:
    cursor = await db.execute(
        f"SELECT id, title, model, mode, source, parent_id, fork_turn, created_at, updated_at"
        f" FROM {SESSIONS_TABLE} WHERE id=?",
        (session_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return None
    return {
        "id": row[0], "title": row[1], "model": row[2], "mode": row[3],
        "source": row[4], "parent_id": row[5] or "", "fork_turn": int(row[6] or 0),
        "created_at": row[7], "updated_at": row[8],
        "read_only": False,
    }


async def _message_count(db: Any, session_id: str) -> int:
    cursor = await db.execute(
        f"SELECT COUNT(*) FROM {MESSAGES_TABLE} WHERE session_id=?", (session_id,)
    )
    row = await cursor.fetchone()
    return int(row[0]) if row else 0


async def list_local_sessions(db: Any, query: str = "", limit: int = 200) -> List[Dict[str, Any]]:
    """自有库会话列表；query 命中标题或任意一条消息正文。"""
    sql = (
        f"SELECT s.id, s.title, s.model, s.mode, s.created_at, s.updated_at,"
        f" s.parent_id, s.fork_turn,"
        f" (SELECT COUNT(*) FROM {MESSAGES_TABLE} m WHERE m.session_id=s.id) AS cnt,"
        f" (SELECT m3.content FROM {MESSAGES_TABLE} m3 WHERE m3.session_id=s.id"
        f" AND m3.role='user' ORDER BY m3.seq ASC LIMIT 1) AS first_user"
        f" FROM {SESSIONS_TABLE} s"
    )
    params: Iterable[Any] = ()
    needle = _clean(query, 200)
    if needle:
        sql += (
            f" WHERE s.title LIKE ? OR EXISTS ("
            f"SELECT 1 FROM {MESSAGES_TABLE} m2 WHERE m2.session_id=s.id AND m2.content LIKE ?)"
        )
        like = f"%{needle}%"
        params = (like, like)
    sql += " ORDER BY s.updated_at DESC LIMIT ?"
    params = tuple(params) + (int(limit),)

    cursor = await db.execute(sql, params)
    rows = await cursor.fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        out.append({
            "id": row[0], "title": row[1], "model": row[2], "mode": row[3],
            "created_at": row[4], "updated_at": row[5],
            "parent_id": row[6] or "", "fork_turn": int(row[7] or 0),
            "message_count": int(row[8]),
            "fingerprint": session_fingerprint(row[9] if len(row) > 9 else ""),
            "source": SOURCE_LOCAL, "read_only": False,
        })
    return out


async def get_local_session(db: Any, session_id: str) -> Optional[Dict[str, Any]]:
    session = await _session_row(db, session_id)
    if session is None:
        return None
    cursor = await db.execute(
        f"SELECT id, seq, role, content, created_at FROM {MESSAGES_TABLE}"
        f" WHERE session_id=? ORDER BY seq ASC",
        (session_id,),
    )
    rows = await cursor.fetchall()
    session["messages"] = [
        {"id": r[0], "seq": r[1], "role": r[2], "content": r[3], "created_at": r[4]}
        for r in rows
    ]
    session["message_count"] = len(session["messages"])
    return session


async def create_session(
    db: Any,
    *,
    title: str = "",
    model: str = "",
    mode: str = "",
    messages: Optional[List[Dict[str, Any]]] = None,
    session_id: str = "",
    parent_id: str = "",
    fork_turn: int = 0,
) -> Dict[str, Any]:
    """新建自有会话。messages 非空时按给定顺序写入（继续对话的回填走这里）。"""
    sid = session_id or f"as_{int(_stamp() * 1000)}_{os.urandom(3).hex()}"
    now = _now_iso()
    await db.execute(
        f"INSERT INTO {SESSIONS_TABLE}"
        f" (id, title, model, mode, source, parent_id, fork_turn, created_at, updated_at)"
        f" VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, _clean(title, _MAX_TITLE) or "新对话", _clean(model, 120), _clean(mode, 40),
         SOURCE_LOCAL, _clean(parent_id, 120), max(0, int(fork_turn or 0)), now, now),
    )
    for idx, msg in enumerate(messages or []):
        await _insert_message(db, sid, idx + 1, msg.get("role"), msg.get("content"), msg.get("created_at") or now)
    await db.commit()
    return await get_local_session(db, sid)  # type: ignore[return-value]


def _stamp() -> float:
    import time

    return time.time()


async def _insert_message(
    db: Any, session_id: str, seq: int, role: Any, content: Any, created_at: str = ""
) -> None:
    role_value = str(role or "user")
    if role_value not in ("user", "assistant", "system"):
        role_value = "user"
    await db.execute(
        f"INSERT INTO {MESSAGES_TABLE} (session_id, seq, role, content, created_at) VALUES (?,?,?,?,?)",
        (session_id, int(seq), role_value, str(content or "")[:_MAX_CONTENT], created_at or _now_iso()),
    )


async def append_message(db: Any, session_id: str, role: Any, content: Any) -> Optional[Dict[str, Any]]:
    """追加一条消息；会话不存在返回 None（不凭空造会话）。"""
    session = await _session_row(db, session_id)
    if session is None:
        return None
    cursor = await db.execute(
        f"SELECT COALESCE(MAX(seq), 0) FROM {MESSAGES_TABLE} WHERE session_id=?", (session_id,)
    )
    row = await cursor.fetchone()
    seq = int(row[0] if row else 0) + 1
    await _insert_message(db, session_id, seq, role, content)
    await db.execute(
        f"UPDATE {SESSIONS_TABLE} SET updated_at=? WHERE id=?", (_now_iso(), session_id)
    )
    await db.commit()
    return await get_local_session(db, session_id)


async def continue_session(
    db: Any, session_id: str, mode: str = ""
) -> Optional[Dict[str, Any]]:
    """继续对话：把旧会话的消息按顺序回填进**一条新会话**，旧会话原样不动。

    这样「接着上次说」不会污染历史记录（历史是账本，不是草稿纸）。
    新模式优先用当前选中的模式（「切换后新建对话用该模式」包含续聊这条新建路径）。
    """
    origin = await get_local_session(db, session_id)
    if origin is None:
        return None
    return await create_session(
        db,
        title=_continue_title(origin.get("title") or ""),
        model=origin.get("model") or "",
        mode=mode or origin.get("mode") or "",
        messages=[
            {"role": m["role"], "content": m["content"], "created_at": m.get("created_at") or ""}
            for m in origin.get("messages") or []
        ],
    )


def _continue_title(title: str) -> str:
    base_title = (title or "对话").strip() or "对话"
    return _clean(f"{base_title}（续）", _MAX_TITLE)


def _fork_title(title: str) -> str:
    base_title = (title or "对话").strip() or "对话"
    return _clean(f"{base_title} · 分支", _MAX_TITLE)


async def fork_session(
    db: Any,
    session_id: str,
    turn_seq: int = 0,
    *,
    title: str = "",
    new_session_id: str = "",
    seed_messages: Optional[List[Dict[str, Any]]] = None,
    model: str = "",
    mode: str = "",
) -> Optional[Dict[str, Any]]:
    """从一个会话的第 turn_seq 条消息处分叉出一条新会话（产品级分支）。

    - 父会话存在：以库里的消息为准，只复制 seq <= turn_seq 的部分（turn_seq<=0 表示到最新）；
    - 父会话不在本软件库里（例如全局助手只存在前端）：用调用方给的 seed_messages 校验后落库；
    - 父会话原样不动；新会话带 parent_id / fork_turn，刷新后仍能看出分支关系；
    - 不复制内核会话日志：内核没有 headless session/fork，这里只继承**对话内容**，
      下一轮以新 session id 开一条新的内核会话（前端会把这段前缀作为种子）。
    """
    origin = await get_local_session(db, session_id)
    parent_found = origin is not None
    parent_title = str((origin or {}).get("title") or "")

    if origin is not None:
        all_messages = list(origin.get("messages") or [])
        turn = int(turn_seq or 0)
        if turn <= 0:
            turn = len(all_messages)
        turn = min(max(1, turn), len(all_messages))
        seed = [m for m in all_messages if int(m.get("seq") or 0) <= turn]
    else:
        cleaned_seed = []
        for msg in (seed_messages or [])[:_MAX_FORK_MESSAGES]:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "user")
            if role not in ("user", "assistant", "system"):
                continue
            content = str(msg.get("content") or "")
            if not content.strip():
                continue
            cleaned_seed.append({
                "role": role,
                "content": content[:_MAX_CONTENT],
                "created_at": str(msg.get("created_at") or ""),
            })
        if not cleaned_seed:
            return None
        turn = int(turn_seq or 0) or len(cleaned_seed)
        turn = min(max(1, turn), len(cleaned_seed))
        seed = cleaned_seed[:turn]

    if not seed:
        return None

    created = await create_session(
        db,
        title=title or _fork_title(parent_title),
        model=model or str((origin or {}).get("model") or ""),
        mode=mode or str((origin or {}).get("mode") or ""),
        messages=[
            {"role": m.get("role"), "content": m.get("content"),
             "created_at": str(m.get("created_at") or "")}
            for m in seed
        ],
        session_id=new_session_id,
        parent_id=session_id,
        fork_turn=turn,
    )
    return {
        "session": created,
        "session_id": created["id"],
        "parent_session_id": session_id,
        "parent_title": parent_title,
        "parent_found": parent_found,
        "fork_turn": turn,
        "kernel_fork": False,
        "mode": "product",
    }


async def rename_session(db: Any, session_id: str, title: str) -> Optional[Dict[str, Any]]:
    session = await _session_row(db, session_id)
    if session is None:
        return None
    await db.execute(
        f"UPDATE {SESSIONS_TABLE} SET title=?, updated_at=? WHERE id=?",
        (_clean(title, _MAX_TITLE) or "未命名对话", _now_iso(), session_id),
    )
    await db.commit()
    return await get_local_session(db, session_id)


async def delete_session(db: Any, session_id: str) -> bool:
    session = await _session_row(db, session_id)
    if session is None:
        return False
    await db.execute(f"DELETE FROM {MESSAGES_TABLE} WHERE session_id=?", (session_id,))
    await db.execute(f"DELETE FROM {SESSIONS_TABLE} WHERE id=?", (session_id,))
    await db.commit()
    return True


async def clear_sessions(db: Any) -> Dict[str, int]:
    """清空本软件全部会话记录：hub 表 + canonical chat_sessions/chat_messages。

    只清 hub 表的话，助手启动对账会从 canonical 真源把历史复活（批1D）。
    内核侧会话文件只读、不删，数量如实回报供界面明示残留。
    """
    cursor = await db.execute(f"SELECT COUNT(*) FROM {SESSIONS_TABLE}")
    row = await cursor.fetchone()
    removed = int(row[0]) if row else 0
    await db.execute(f"DELETE FROM {MESSAGES_TABLE}")
    await db.execute(f"DELETE FROM {SESSIONS_TABLE}")
    canonical_removed = 0
    tables = {r[0] for r in await (
        await db.execute("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
    if "chat_sessions" in tables:
        cursor = await db.execute("SELECT COUNT(*) FROM chat_sessions")
        row = await cursor.fetchone()
        canonical_removed = int(row[0]) if row else 0
        if "chat_messages" in tables:
            await db.execute("DELETE FROM chat_messages")
        await db.execute("DELETE FROM chat_sessions")
    await db.commit()
    return {
        "removed": removed,
        "canonical_removed": canonical_removed,
        "kernel_remaining": len(scan_kernel_sessions(limit=500)),
    }


# ---------------------------------------------------------------- 内核会话只读导入

def _decompress(raw: bytes) -> bytes:
    """解压内核会话文件；没有解压能力时抛错（调用方跳过，绝不编造内容）。"""
    import zstandard

    return zstandard.ZstdDecompressor().stream_reader(__import__("io").BytesIO(raw)).read()


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return ""


def _parse_kernel_session(path: Path) -> Optional[Dict[str, Any]]:
    try:
        lines = _decompress(path.read_bytes()).decode("utf-8", "replace").splitlines()
    except Exception:
        return None

    title = ""
    model = ""
    created_at = ""
    updated_at = ""
    messages: List[Dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if kind == "session":
            created_at = str(data.get("createdAt") or "")
        elif kind == "session/title":
            title = str(data.get("title") or "").strip() or title
        elif kind == "request/header":
            header = data.get("header") if isinstance(data.get("header"), dict) else {}
            config = header.get("config") if isinstance(header.get("config"), dict) else {}
            model = str(config.get("model") or "") or model
        elif kind in ("user/message", "assistant/message"):
            body = data.get("message") if isinstance(data.get("message"), dict) else data
            role = body.get("role") or ("user" if kind == "user/message" else "assistant")
            text = _text_from_content(body.get("content"))
            if not text:
                continue
            source = body.get("source") if isinstance(body.get("source"), dict) else {}
            model = str(source.get("model") or "") or model
            stamp = event.get("time")
            messages.append({
                "seq": len(messages) + 1,
                "role": role,
                "content": text[:_MAX_CONTENT],
                "created_at": str(stamp or ""),
            })
            updated_at = str(stamp or "") or updated_at

    if not messages:
        return None
    session_id = path.parent.name
    return {
        "id": f"{KERNEL_ID_PREFIX}{session_id}",
        "title": _clean(title, _MAX_TITLE) or _clean(messages[0]["content"], 40),
        "model": model,
        "mode": "",
        "created_at": created_at,
        "updated_at": updated_at,
        "message_count": len(messages),
        "fingerprint": session_fingerprint(
            next((m["content"] for m in messages if m["role"] == "user"), "")),
        "source": SOURCE_KERNEL,
        "read_only": True,
        "messages": messages,
    }


def scan_kernel_sessions(limit: int = 200) -> List[Dict[str, Any]]:
    """只读扫描内核会话文件（不改、不搬、不删）。解压不出来的文件直接跳过。"""
    root = kernel_sessions_root()
    if not root.is_dir():
        return []
    files = sorted(root.rglob(KERNEL_SESSION_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    out: List[Dict[str, Any]] = []
    for path in files:
        if len(out) >= int(limit):
            break
        parsed = _parse_kernel_session(path)
        if parsed is not None:
            out.append(parsed)
    return out


def find_kernel_session(session_id: str) -> Optional[Dict[str, Any]]:
    raw_id = str(session_id)
    if raw_id.startswith(KERNEL_ID_PREFIX):
        raw_id = raw_id[len(KERNEL_ID_PREFIX):]
    raw_id = re.sub(r"[^A-Za-z0-9_\-]", "", raw_id)
    if not raw_id:
        return None
    root = kernel_sessions_root()
    if not root.is_dir():
        return None
    for path in root.rglob(f"{raw_id}/{KERNEL_SESSION_GLOB}"):
        return _parse_kernel_session(path)
    return None


# ---------------------------------------------------------------- 助手模式

# 用户可选模式只有「智能自适应」一档（2026-12-19 用户拍板删手动锁定）；
# minimal/standard/custom 仅是自适应内部按意图装配的档位名，不再对外可选，
# 旧存量值（手动锁定的三档）读时迁移回 auto（见 get_current_mode）。
MODE_AUTO = "auto"
MODE_STANDARD = "standard"
MODE_CUSTOM = "custom"
MODE_MINIMAL = "minimal"
MODE_SETTING_KEY = "assistant_mode"

# 工具数量取自内核按档判定的允许清单（唯一真源），不在这里另抄一份数字。
_TOOL_SCOPE_BY_MODE = {
    MODE_AUTO: "full",
    MODE_MINIMAL: "read_only",
    MODE_STANDARD: "workspace_write",
    MODE_CUSTOM: "full",
}

_SCOPE_RANK = {
    "read_only": 0,
    "workspace_write": 1,
    "auto": 2,
    "full": 3,
}

# 智能自适应意图判定关键词（轻量零延迟、确定性匹配）
_FULL_INTENT_KEYWORDS = (
    "终端", "命令行", "脚本", "powershell", "bash", "cmd", "shell",
    "跨目录", "批量改", "批量重命名", "整理文件夹", "整理目录", "导出全部",
    "打开软件", "启动软件", "启动应用", "打开电脑", "控制电脑", "截屏", "截图",
    "点击窗口", "切换窗口", "操作软件", "控制浏览器", "打开网页", "打开浏览器",
    "安装插件", "卸载插件", "mcp", "系统命令", "本地文件", "电脑里",
)
_WRITE_INTENT_KEYWORDS = (
    "写一章", "写一段", "写个", "续写", "扩写", "重写", "改写", "仿写", "生成", "创作", "撰写", "起草",
    "新建", "创建", "添加", "增加", "删除", "移除", "修改", "改动", "更新", "保存", "入库", "写入",
    "帮我改", "帮我写", "帮我做", "帮我存", "帮我建", "帮我加", "帮我删",
    "联网", "上网查", "搜索最新", "查一下最新", "全网搜索", "同步", "记录下来", "记下来", "定时提醒",
    "做个封面", "画个封面", "生成封面", "开始孵化", "拆书", "扫榜",
)
_READ_ONLY_INTENT_KEYWORDS = (
    "查一下", "查询", "看看", "列出", "有哪些", "是什么", "为什么", "怎么理解",
    "解释", "总结", "概括", "分析一下", "点评", "评价", "润色", "校对", "找错别字",
    "起个名", "取名", "翻译", "对比", "核对", "回顾", "建议", "思路",
)


def classify_adaptive_mode(user_message: str) -> Dict[str, Any]:
    """根据本轮用户输入意图，在只读（minimal）/ 创作（standard）/ 全工具（custom）间动态装配。"""
    text = (user_message or "").strip().lower()
    if not text:
        return {
            "resolved_mode": MODE_STANDARD,
            "tool_scope": "workspace_write",
            "web_search": None,
            "reasoning_effort": None,
            "reason": "默认日常创作装配",
        }
    if any(kw in text for kw in _FULL_INTENT_KEYWORDS):
        return {
            "resolved_mode": MODE_CUSTOM,
            "tool_scope": "full",
            "web_search": None,
            "reasoning_effort": None,
            "reason": "识别到跨目录/系统/外部操控意图，装配完全工具面",
        }
    if any(kw in text for kw in _WRITE_INTENT_KEYWORDS):
        return {
            "resolved_mode": MODE_STANDARD,
            "tool_scope": "workspace_write",
            "web_search": None,
            "reasoning_effort": None,
            "reason": "识别到创作/编辑/检索意图，装配标准创作工具面",
        }
    if any(kw in text for kw in _READ_ONLY_INTENT_KEYWORDS) or len(text) <= 24:
        return {
            "resolved_mode": MODE_MINIMAL,
            "tool_scope": "read_only",
            "web_search": False,
            "reasoning_effort": None,
            "reason": "识别为轻咨询/查阅/润色意图，装配轻量只读工具面",
        }
    return {
        "resolved_mode": MODE_STANDARD,
        "tool_scope": "workspace_write",
        "web_search": None,
        "reasoning_effort": None,
        "reason": "常规多意图对话，装配标准创作工具面",
    }


def resolve_adaptive_mode(
    user_message: str,
    configured_mode: str = MODE_AUTO,
    ceiling_access_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """计算本轮真实装配方案：恒为智能自适应（按意图动态选择），且永不越过权限档上限。

    configured_mode 仅为兼容旧调用方保留，传入任何旧手动档位都按 auto 处理。
    """
    cfg = MODE_AUTO
    resolved = classify_adaptive_mode(user_message)
    scope = resolved["tool_scope"]
    if ceiling_access_mode:
        ceil_norm = str(ceiling_access_mode).strip().lower()
        if ceil_norm in _SCOPE_RANK and scope in _SCOPE_RANK:
            if _SCOPE_RANK[scope] > _SCOPE_RANK[ceil_norm]:
                scope = ceil_norm
    return {
        "configured_mode": cfg,
        **resolved,
        "effective_access_mode": scope,
    }


def tool_counts() -> Dict[str, int]:
    from app.core.dsh_bridge import (
        NATIVE_ALLOWED_FULL,
        NATIVE_ALLOWED_READ_ONLY,
        NATIVE_ALLOWED_WORKSPACE,
    )

    return {
        "read_only": len(NATIVE_ALLOWED_READ_ONLY),
        "workspace_write": len(NATIVE_ALLOWED_WORKSPACE),
        "full": len(NATIVE_ALLOWED_FULL),
    }


MODE_CATALOG: List[Dict[str, Any]] = [
    {
        "id": MODE_AUTO,
        "name": "智能自适应",
        "description": "按每句话的意图自动匹配可用能力，无需手动切换。",
        "chat_defaults": {"web_search": None, "reasoning_effort": None},
        "available": True,
        "recommended": True,
    },
]


def list_modes(current: str = MODE_AUTO) -> Dict[str, Any]:
    """模式清单：只有智能自适应一档，current 恒为 auto（旧手动值在此收敛）。"""
    counts = tool_counts()
    modes = []
    for item in MODE_CATALOG:
        mode = dict(item)
        mode["tool_scope"] = _TOOL_SCOPE_BY_MODE[mode["id"]]
        mode["tool_count"] = counts.get(mode["tool_scope"], 0)
        mode["selected"] = True
        modes.append(mode)
    return {"modes": modes, "current": MODE_AUTO}


def is_valid_mode(mode_id: Any) -> bool:
    return any(m["id"] == str(mode_id) for m in MODE_CATALOG)


def is_selectable(mode_id: Any) -> bool:
    return any(m["id"] == str(mode_id) and m["available"] for m in MODE_CATALOG)


async def get_setting(db: Any, key: str, default: str = "") -> str:
    cursor = await db.execute(f"SELECT value FROM {SETTINGS_TABLE} WHERE key=?", (key,))
    row = await cursor.fetchone()
    return str(row[0]) if row else default


async def set_setting(db: Any, key: str, value: str) -> None:
    await db.execute(
        f"INSERT INTO {SETTINGS_TABLE} (key, value) VALUES (?,?)"
        f" ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    await db.commit()


async def get_current_mode(db: Any) -> str:
    """恒为智能自适应；旧存量手动档位读时迁移回 auto 并写回，不留死状态。"""
    stored = await get_setting(db, MODE_SETTING_KEY, MODE_AUTO)
    if stored != MODE_AUTO:
        await set_setting(db, MODE_SETTING_KEY, MODE_AUTO)
    return MODE_AUTO


async def set_current_mode(db: Any, mode_id: str) -> str:
    """只接受智能自适应（API 层已校验）；任何旧手动值一律收敛为 auto 落库。"""
    await set_setting(db, MODE_SETTING_KEY, MODE_AUTO)
    return MODE_AUTO
