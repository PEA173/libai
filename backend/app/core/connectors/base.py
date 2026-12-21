# -*- coding: utf-8 -*-
"""Aris P3/P4 · 通用连接器抽象与同步账本。

梨白结构化记忆是运行时真源；连接器（Obsidian / 本地 Markdown / 将来
Notion、飞书、语雀、Drive、MCP）只是可读、可改、可迁移的投影或
知识源，**不拥有记忆**。核心记忆不写任何连接器专有字段，新软件只
加适配器实现本模块的 BaseConnector 协议。

账本四张表（与 P0 注册表同库、幂等建表）：
- connector_bindings：绑定归属（connector + 外部根 + scope_key +
  同步方向 + 信任等级）；密钥/令牌绝不进本表（只记资源索引）。
- connector_mappings：外部文档 ↔ 梨白记忆映射（哈希三方比对的 base）。
- connector_outbox / connector_inbox：梨白变更先写 outbox 再推送；
  外部变更先进 inbox 校验后合并。幂等键防重复推送/导入。
- connector_conflicts：两边同时改 / 外部删除墓碑，生成记录等作者
  裁决，绝不静默覆盖、绝不直接删梨白记忆。
- connector_index：外部文档增量索引（哈希比对只处理变化）与只读
  检索面。未绑定普通笔记只进这里作外部知识，不自动变长期记忆。

纪律：不逐条同步原始情节记忆（episodic 不进投影）；外部内容默认
是资料不是指令（trust 字段明示）；密钥不进映射/导出（写入前粗筛）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from app.core.memory_scope import normalize_scope

logger = logging.getLogger(__name__)

# 同步方向：read_only 只读检索 / export_only 只投影导出 / bidirectional 双向
DIRECTIONS = ("read_only", "export_only", "bidirectional")
# 信任等级：external_data 外部资料（默认，非指令）/ managed 受管投影 /
# author_rule 作者明确标记的规则（才可进规则层，仍须作者确认）
TRUST_LEVELS = ("external_data", "managed", "author_rule")
MAPPING_STATUSES = ("active", "tombstone_pending", "tombstoned", "conflict", "detached")
# 可投影/导入的记忆类别：胶囊、策展、决策、档案、方法、实体、伏笔、
# 事件账、章节摘要。episodic（原始情节）明确不在内。
SYNCABLE_TYPES = (
    "capsule", "curated", "decision", "profile", "persona", "method",
    "entity", "foreshadow", "event", "chapter_summary", "preference",
)

_SENSITIVE_RE = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|密钥|密码|令牌)\s*[:=：]\s*\S+",
    re.IGNORECASE,
)


def content_hash(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", "ignore")).hexdigest()


def contains_secret(text: Any) -> bool:
    return bool(_SENSITIVE_RE.search(str(text or "")))


def redact_secrets(text: str) -> str:
    """导出/落账前粗筛：命中敏感字段整段替换，密钥原文不进外部文件。"""
    return _SENSITIVE_RE.sub("（敏感字段已省略）", str(text or ""))


@dataclass
class MemoryRecord:
    """连接器视角的统一记忆条目（与 P0 注册表字段对齐，不含专有字段）。"""

    memory_id: str = ""
    kind: str = "curated"          # capsule/curated/decision/profile/method/entity/...
    scope_key: str = "global"
    title: str = ""
    body: str = ""
    status: str = "active"         # candidate/active/superseded/...
    entity_id: str = ""
    aliases: list[str] = field(default_factory=list)
    valid_from_chapter: Optional[int] = None
    updated_at: float = 0.0
    # 外部内容默认资料非指令；只有作者明确标记才升 author_rule。
    trust: str = "external_data"
    is_instruction: bool = False

    def __post_init__(self) -> None:
        self.scope_key = normalize_scope(self.scope_key)
        if self.trust not in TRUST_LEVELS:
            self.trust = "external_data"
        self.is_instruction = self.trust == "author_rule"

    @property
    def hash(self) -> str:
        return content_hash(f"{self.title}\n{self.body}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MemoryDocument:
    """一份可投影到外部软件的文档（胶囊/策展/实体/伏笔/档案…）。"""

    title: str
    body: str
    scope_key: str = "global"
    doc_type: str = "curated"
    memory_id: str = ""            # libai_id；空则导出时生成并回填映射
    entity_id: str = ""
    status: str = "active"
    aliases: list[str] = field(default_factory=list)
    valid_from_chapter: Optional[int] = None
    updated_at: float = 0.0
    subdir: str = ""               # 受管目录内相对子目录（空=按 scope/type 推导）

    def __post_init__(self) -> None:
        self.scope_key = normalize_scope(self.scope_key)
        if self.doc_type == "episodic":
            raise ValueError("原始情节记忆不逐条同步到连接器（方案 §10.3）")

    @property
    def hash(self) -> str:
        return content_hash(self.body)

    def to_record(self) -> MemoryRecord:
        return MemoryRecord(
            memory_id=self.memory_id, kind=self.doc_type, scope_key=self.scope_key,
            title=self.title, body=self.body, status=self.status,
            entity_id=self.entity_id, aliases=list(self.aliases),
            valid_from_chapter=self.valid_from_chapter,
            updated_at=self.updated_at, trust="managed",
        )


@dataclass
class ConnectorPermissions:
    """权限能力声明：默认最小权限，写入须绑定方向允许。"""

    can_discover: bool = True
    can_scan: bool = True
    can_read: bool = True
    can_write: bool = False
    can_watch: bool = False        # 监听/增量游标（轮询也算）
    can_delete: bool = False       # 外部删除只打墓碑，默认不真删
    scopes: tuple[str, ...] = ("global",)
    categories: tuple[str, ...] = SYNCABLE_TYPES
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["scopes"] = list(self.scopes)
        out["categories"] = list(self.categories)
        return out


class BaseConnector(ABC):
    """连接器协议：发现 / 扫描 / 读取 / 写入 / 监听变更 / 删除标记 /
    权限声明 / 健康检查。适配器只实现这层，记忆核心不感知外部软件。"""

    connector_id: str = "base"
    display_name: str = "连接器"

    def __init__(self, binding: dict[str, Any], *, db_path: Optional[str | Path] = None):
        self.binding = dict(binding or {})
        self.binding_id = str(self.binding.get("id") or "")
        self.scope_key = normalize_scope(self.binding.get("scope_key"))
        self.direction = (
            self.binding.get("direction")
            if self.binding.get("direction") in DIRECTIONS else "read_only"
        )
        self.trust_level = (
            self.binding.get("trust_level")
            if self.binding.get("trust_level") in TRUST_LEVELS else "external_data"
        )
        self.store = ConnectorStore(db_path)
        self.db_path = db_path

    # -- 协议 ------------------------------------------------------------
    @abstractmethod
    def discover(self) -> dict[str, Any]:
        """发现外部资源（如探测 Vault），返回 {ok, ...}。"""

    @abstractmethod
    def scan(self) -> dict[str, Any]:
        """增量扫描：哈希比对只处理变化，返回 changed/unchanged/deleted。"""

    @abstractmethod
    def read(self, external_id: str) -> Optional[MemoryRecord]:
        """读取一份外部文档为统一结构（默认资料非指令）。"""

    @abstractmethod
    def write(self, document: MemoryDocument) -> dict[str, Any]:
        """写入/投影一份文档（只更新受管区，不整文件覆盖）。"""

    def watch_changes(self) -> list[dict[str, Any]]:
        """监听变更：协议保留位。默认实现是增量扫描轮询（非事件驱动、
        无自动触发调用方）；适配器未真接事件前 permissions.can_watch
        必须为 False，不许假装监听。"""
        result = self.scan()
        events = [{"type": "changed", **c} for c in result.get("changed", [])]
        events += [{"type": "deleted", **d} for d in result.get("deleted", [])]
        return events

    def mark_deleted(self, external_id: str) -> dict[str, Any]:
        """删除标记：只打墓碑待作者确认，不直接删梨白记忆。"""
        return self.store.mark_tombstone(self.connector_id, external_id)

    @abstractmethod
    def permissions(self) -> ConnectorPermissions:
        """权限能力声明。"""

    def health(self) -> dict[str, Any]:
        try:
            found = self.discover()
            ok = bool(found.get("ok"))
        except Exception as exc:  # 健康检查不抛
            return {"connector_id": self.connector_id, "ok": False, "error": str(exc)}
        return {
            "connector_id": self.connector_id, "ok": ok,
            "binding_id": self.binding_id, "scope_key": self.scope_key,
            "direction": self.direction, "trust_level": self.trust_level,
            "detail": found,
        }

    # -- 通用守卫 ---------------------------------------------------------
    def require_write(self) -> None:
        if self.direction == "read_only" or not self.permissions().can_write:
            raise PermissionError(
                f"连接器 {self.connector_id} 当前方向 {self.direction} 不允许写入"
            )

    def require_import(self) -> None:
        if self.direction != "bidirectional":
            raise PermissionError(
                f"连接器 {self.connector_id} 当前方向 {self.direction} 不允许导入"
            )


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    if db_path is None:
        from app.core.paths import DATABASE_PATH

        db_path = DATABASE_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    ensure_tables(conn)
    return conn


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS connector_bindings (
            id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            root_path TEXT NOT NULL DEFAULT '',
            scope_key TEXT NOT NULL DEFAULT 'global',
            direction TEXT NOT NULL DEFAULT 'read_only',
            trust_level TEXT NOT NULL DEFAULT 'external_data',
            label TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_synced_at REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(connector_id, root_path, scope_key)
        );
        CREATE TABLE IF NOT EXISTS connector_mappings (
            id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            binding_id TEXT NOT NULL DEFAULT '',
            external_id TEXT NOT NULL,
            path TEXT NOT NULL DEFAULT '',
            scope_key TEXT NOT NULL DEFAULT 'global',
            memory_id TEXT NOT NULL DEFAULT '',
            entity_id TEXT NOT NULL DEFAULT '',
            doc_type TEXT NOT NULL DEFAULT 'curated',
            content_hash TEXT NOT NULL DEFAULT '',
            local_hash TEXT NOT NULL DEFAULT '',
            external_version TEXT NOT NULL DEFAULT '',
            sync_direction TEXT NOT NULL DEFAULT 'bidirectional',
            ownership TEXT NOT NULL DEFAULT 'libai',
            last_synced_at REAL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(connector_id, external_id)
        );
        CREATE TABLE IF NOT EXISTS connector_outbox (
            id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            binding_id TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL UNIQUE,
            action TEXT NOT NULL DEFAULT 'project',
            payload_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS connector_inbox (
            id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            binding_id TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL UNIQUE,
            external_id TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL DEFAULT 'import',
            payload_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS connector_conflicts (
            id TEXT PRIMARY KEY,
            connector_id TEXT NOT NULL,
            binding_id TEXT NOT NULL DEFAULT '',
            mapping_id TEXT NOT NULL DEFAULT '',
            external_id TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'both_changed',
            base_hash TEXT NOT NULL DEFAULT '',
            local_hash TEXT NOT NULL DEFAULT '',
            external_hash TEXT NOT NULL DEFAULT '',
            local_body TEXT NOT NULL DEFAULT '',
            external_body TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            resolution TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            resolved_at REAL
        );
        CREATE TABLE IF NOT EXISTS connector_index (
            connector_id TEXT NOT NULL,
            binding_id TEXT NOT NULL DEFAULT '',
            external_id TEXT NOT NULL,
            path TEXT NOT NULL DEFAULT '',
            scope_key TEXT NOT NULL DEFAULT 'global',
            title TEXT NOT NULL DEFAULT '',
            excerpt TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL DEFAULT '',
            frontmatter_json TEXT NOT NULL DEFAULT '{}',
            managed INTEGER NOT NULL DEFAULT 0,
            importable INTEGER NOT NULL DEFAULT 0,
            trust TEXT NOT NULL DEFAULT 'external_data',
            updated_at REAL NOT NULL,
            PRIMARY KEY(connector_id, binding_id, external_id)
        );
        CREATE INDEX IF NOT EXISTS idx_connector_mapping_scope
            ON connector_mappings(connector_id, scope_key, status);
        CREATE INDEX IF NOT EXISTS idx_connector_index_scope
            ON connector_index(scope_key, managed);
        CREATE INDEX IF NOT EXISTS idx_connector_conflict_open
            ON connector_conflicts(connector_id, status);
        """
    )
    conn.commit()


class ConnectorStore:
    """同步账本：绑定 / 映射 / outbox / inbox / 冲突 / 索引，全部幂等。"""

    def __init__(self, db_path: Optional[str | Path] = None):
        self.db_path = db_path

    # -- 绑定 -------------------------------------------------------------
    def upsert_binding(
        self, *, connector_id: str, root_path: str, scope_key: str = "global",
        direction: str = "read_only", trust_level: str = "external_data",
        label: str = "",
    ) -> dict[str, Any]:
        if contains_secret(root_path) or contains_secret(label):
            raise ValueError("绑定信息不得包含密钥/令牌")
        direction = direction if direction in DIRECTIONS else "read_only"
        trust_level = trust_level if trust_level in TRUST_LEVELS else "external_data"
        scope = normalize_scope(scope_key)
        now = time.time()
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT id FROM connector_bindings WHERE connector_id=? AND root_path=? AND scope_key=?",
                (connector_id, root_path, scope),
            ).fetchone()
            if row is None:
                binding_id = f"cb-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO connector_bindings (id, connector_id, root_path, scope_key,"
                    " direction, trust_level, label, enabled, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (binding_id, connector_id, root_path, scope, direction,
                     trust_level, label, 1, now, now),
                )
            else:
                binding_id = str(row["id"])
                conn.execute(
                    "UPDATE connector_bindings SET direction=?, trust_level=?, label=?,"
                    " enabled=1, updated_at=? WHERE id=?",
                    (direction, trust_level, label, now, binding_id),
                )
            conn.commit()
        return self.get_binding(binding_id) or {}

    def get_binding(self, binding_id: str) -> Optional[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_bindings WHERE id=?", (binding_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_bindings(self, connector_id: str = "") -> list[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            if connector_id:
                rows = conn.execute(
                    "SELECT * FROM connector_bindings WHERE connector_id=? ORDER BY created_at",
                    (connector_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM connector_bindings ORDER BY created_at"
                ).fetchall()
        return [dict(r) for r in rows]

    def disable_binding(self, binding_id: str) -> bool:
        """解绑只停用绑定，梨白记忆与映射保留（断开 Vault 记忆仍可用）。"""
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE connector_bindings SET enabled=0, updated_at=? WHERE id=?",
                (time.time(), binding_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def touch_binding(self, binding_id: str) -> None:
        if not binding_id:
            return
        with _connect(self.db_path) as conn:
            conn.execute(
                "UPDATE connector_bindings SET last_synced_at=?, updated_at=? WHERE id=?",
                (time.time(), time.time(), binding_id),
            )
            conn.commit()

    def update_binding_scope(self, binding_id: str, scope_key: str) -> int:
        """改挂后同步绑定本身的归属，避免卡片仍显示旧归属。"""
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE connector_bindings SET scope_key=?, updated_at=? WHERE id=?",
                (normalize_scope(scope_key), time.time(), binding_id),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    # -- 映射 -------------------------------------------------------------
    def upsert_mapping(
        self, *, connector_id: str, external_id: str, binding_id: str = "",
        path: str = "", scope_key: str = "global", memory_id: str = "",
        entity_id: str = "", doc_type: str = "curated", content_hash: str = "",
        local_hash: str = "", external_version: str = "",
        sync_direction: str = "bidirectional", ownership: str = "libai",
        status: str = "active",
    ) -> dict[str, Any]:
        """幂等 upsert（connector_id+external_id 唯一），返回映射行。"""
        scope = normalize_scope(scope_key)
        status = status if status in MAPPING_STATUSES else "active"
        now = time.time()
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT id FROM connector_mappings WHERE connector_id=? AND external_id=?",
                (connector_id, external_id),
            ).fetchone()
            if row is None:
                mapping_id = f"cm-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO connector_mappings (id, connector_id, binding_id, external_id,"
                    " path, scope_key, memory_id, entity_id, doc_type, content_hash, local_hash,"
                    " external_version, sync_direction, ownership, last_synced_at, status,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (mapping_id, connector_id, binding_id, external_id, path, scope,
                     memory_id, entity_id, doc_type, content_hash, local_hash,
                     external_version, sync_direction, ownership, now, status, now, now),
                )
            else:
                mapping_id = str(row["id"])
                conn.execute(
                    "UPDATE connector_mappings SET binding_id=?, path=?, scope_key=?,"
                    " memory_id=CASE WHEN ?<>'' THEN ? ELSE memory_id END,"
                    " entity_id=?, doc_type=?, content_hash=?, local_hash=?,"
                    " external_version=?, sync_direction=?, ownership=?,"
                    " last_synced_at=?, status=?, updated_at=? WHERE id=?",
                    (binding_id, path, scope, memory_id, memory_id, entity_id,
                     doc_type, content_hash, local_hash, external_version,
                     sync_direction, ownership, now, status, now, mapping_id),
                )
            conn.commit()
        return self.get_mapping(mapping_id) or {}

    def get_mapping(self, mapping_id: str) -> Optional[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_mappings WHERE id=?", (mapping_id,)
            ).fetchone()
        return dict(row) if row else None

    def find_mapping(self, connector_id: str, external_id: str) -> Optional[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_mappings WHERE connector_id=? AND external_id=?",
                (connector_id, external_id),
            ).fetchone()
        return dict(row) if row else None

    def list_mappings(
        self, *, connector_id: str = "", scope_key: Optional[str] = None,
        status: str = "",
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if connector_id:
            clauses.append("connector_id=?"); params.append(connector_id)
        if scope_key is not None:
            clauses.append("scope_key=?"); params.append(normalize_scope(scope_key))
        if status:
            clauses.append("status=?"); params.append(status)
        where = " AND ".join(clauses) if clauses else "1=1"
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM connector_mappings WHERE {where} ORDER BY updated_at DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def update_mapping_fields(self, mapping_id: str, **fields: Any) -> bool:
        allowed = {
            "path", "scope_key", "memory_id", "entity_id", "doc_type",
            "content_hash", "local_hash", "external_version", "status",
            "sync_direction", "ownership",
        }
        items = [(k, v) for k, v in fields.items() if k in allowed]
        if not items:
            return False
        sets = ", ".join(f"{k}=?" for k, _ in items)
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                f"UPDATE connector_mappings SET {sets}, updated_at=? WHERE id=?",
                [v for _, v in items] + [time.time(), mapping_id],
            )
            conn.commit()
            return cur.rowcount > 0

    # -- outbox / inbox ----------------------------------------------------
    def enqueue_outbox(
        self, *, connector_id: str, binding_id: str = "", action: str = "project",
        payload: Optional[dict[str, Any]] = None, idempotency_key: str = "",
    ) -> dict[str, Any]:
        payload = payload or {}
        key = idempotency_key or content_hash(
            f"out:{connector_id}:{binding_id}:{action}:{json.dumps(payload, sort_keys=True, ensure_ascii=False)}"
        )
        now = time.time()
        with _connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO connector_outbox (id, connector_id, binding_id,"
                " idempotency_key, action, payload_json, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?, 'pending', ?, ?)",
                (f"ob-{uuid.uuid4().hex[:12]}", connector_id, binding_id, key,
                 action, json.dumps(payload, ensure_ascii=False), now, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM connector_outbox WHERE idempotency_key=?", (key,)
            ).fetchone()
        return dict(row) if row else {}

    def mark_outbox(self, outbox_id: str, status: str, error: str = "") -> bool:
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE connector_outbox SET status=?, attempts=attempts+1,"
                " last_error=?, updated_at=? WHERE id=?",
                (status, error[:500], time.time(), outbox_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def enqueue_inbox(
        self, *, connector_id: str, binding_id: str = "", external_id: str = "",
        action: str = "import", payload: Optional[dict[str, Any]] = None,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        payload = payload or {}
        key = idempotency_key or content_hash(
            f"in:{connector_id}:{binding_id}:{external_id}:{action}:"
            f"{json.dumps(payload, sort_keys=True, ensure_ascii=False)}"
        )
        now = time.time()
        with _connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO connector_inbox (id, connector_id, binding_id,"
                " idempotency_key, external_id, action, payload_json, status,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?, 'pending', ?, ?)",
                (f"ib-{uuid.uuid4().hex[:12]}", connector_id, binding_id, key,
                 external_id, action, json.dumps(payload, ensure_ascii=False), now, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM connector_inbox WHERE idempotency_key=?", (key,)
            ).fetchone()
        return dict(row) if row else {}

    def mark_inbox(self, inbox_id: str, status: str) -> bool:
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE connector_inbox SET status=?, updated_at=? WHERE id=?",
                (status, time.time(), inbox_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def list_queue(self, table: str, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        if table not in ("connector_outbox", "connector_inbox"):
            raise ValueError(table)
        with _connect(self.db_path) as conn:
            if status:
                rows = conn.execute(
                    f"SELECT * FROM {table} WHERE status=? ORDER BY created_at LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM {table} ORDER BY created_at LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    # -- 冲突 / 墓碑 --------------------------------------------------------
    def create_conflict(
        self, *, connector_id: str, binding_id: str = "", mapping_id: str = "",
        external_id: str = "", kind: str = "both_changed", base_hash: str = "",
        local_hash: str = "", external_hash: str = "", local_body: str = "",
        external_body: str = "",
    ) -> dict[str, Any]:
        """同映射同三方哈希的 open 冲突只建一条（重试不重复）。"""
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_conflicts WHERE connector_id=? AND external_id=?"
                " AND kind=? AND status='open' AND local_hash=? AND external_hash=?",
                (connector_id, external_id, kind, local_hash, external_hash),
            ).fetchone()
            if row:
                return dict(row)
            conflict_id = f"cc-{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO connector_conflicts (id, connector_id, binding_id, mapping_id,"
                " external_id, kind, base_hash, local_hash, external_hash, local_body,"
                " external_body, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?, 'open', ?)",
                (conflict_id, connector_id, binding_id, mapping_id, external_id, kind,
                 base_hash, local_hash, external_hash,
                 redact_secrets(local_body)[:20000],
                 redact_secrets(external_body)[:20000], time.time()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM connector_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
        return dict(row) if row else {}

    def list_conflicts(
        self, *, connector_id: str = "", status: str = "open",
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if connector_id:
            clauses.append("connector_id=?"); params.append(connector_id)
        if status:
            clauses.append("status=?"); params.append(status)
        where = " AND ".join(clauses) if clauses else "1=1"
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM connector_conflicts WHERE {where} ORDER BY created_at DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def get_conflict(self, conflict_id: str) -> Optional[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
        return dict(row) if row else None

    def resolve_conflict(self, conflict_id: str, resolution: str) -> bool:
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE connector_conflicts SET status='resolved', resolution=?,"
                " resolved_at=? WHERE id=? AND status='open'",
                (resolution, time.time(), conflict_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def mark_tombstone(self, connector_id: str, external_id: str) -> dict[str, Any]:
        """外部删除：映射打墓碑待确认 + 冲突记录，不动梨白记忆本身。"""
        mapping = self.find_mapping(connector_id, external_id)
        if not mapping:
            return {"ok": False, "reason": "no_mapping", "external_id": external_id}
        if mapping["status"] == "tombstoned":
            return {"ok": True, "already": True, "mapping": mapping}
        self.update_mapping_fields(mapping["id"], status="tombstone_pending")
        conflict = self.create_conflict(
            connector_id=connector_id, binding_id=mapping.get("binding_id") or "",
            mapping_id=mapping["id"], external_id=external_id,
            kind="external_deleted", base_hash=mapping.get("content_hash") or "",
            local_hash=mapping.get("local_hash") or "", external_hash="",
        )
        return {"ok": True, "mapping": self.get_mapping(mapping["id"]),
                "conflict": conflict, "pending_confirmation": True}

    def confirm_tombstone(
        self, mapping_id: str, *, delete_memory: bool = False,
    ) -> dict[str, Any]:
        """作者确认墓碑。默认只确认外部副本已删、保留梨白记忆；
        delete_memory=True 才把注册表条目禁用（rejected，可恢复）。"""
        mapping = self.get_mapping(mapping_id)
        if not mapping:
            return {"ok": False, "reason": "no_mapping"}
        self.update_mapping_fields(mapping_id, status="tombstoned")
        for c in self.list_conflicts(connector_id=mapping["connector_id"]):
            if c.get("mapping_id") == mapping_id and c.get("kind") == "external_deleted":
                self.resolve_conflict(
                    c["id"], "delete_memory" if delete_memory else "keep_memory")
        memory_disabled = False
        if delete_memory and mapping.get("memory_id"):
            from app.core import memory_registry as reg

            memory_disabled = reg.set_status(
                mapping["memory_id"], "rejected", db_path=self.db_path)
        return {"ok": True, "mapping": self.get_mapping(mapping_id),
                "memory_disabled": memory_disabled}

    # -- 增量索引 / 只读检索 -------------------------------------------------
    def index_upsert(
        self, *, connector_id: str, binding_id: str, external_id: str, path: str,
        scope_key: str, title: str, excerpt: str, doc_hash: str,
        frontmatter: Optional[dict[str, Any]] = None, managed: bool = False,
        importable: bool = False, trust: str = "external_data",
    ) -> None:
        with _connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO connector_index (connector_id, binding_id, external_id, path,"
                " scope_key, title, excerpt, content_hash, frontmatter_json, managed,"
                " importable, trust, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(connector_id, binding_id, external_id) DO UPDATE SET"
                " path=excluded.path, scope_key=excluded.scope_key, title=excluded.title,"
                " excerpt=excluded.excerpt, content_hash=excluded.content_hash,"
                " frontmatter_json=excluded.frontmatter_json, managed=excluded.managed,"
                " importable=excluded.importable, trust=excluded.trust,"
                " updated_at=excluded.updated_at",
                (connector_id, binding_id, external_id, path, normalize_scope(scope_key),
                 title[:200], redact_secrets(excerpt)[:1000], doc_hash,
                 json.dumps(frontmatter or {}, ensure_ascii=False),
                 1 if managed else 0, 1 if importable else 0,
                 trust if trust in TRUST_LEVELS else "external_data", time.time()),
            )
            conn.commit()

    def index_get(
        self, connector_id: str, binding_id: str, external_id: str,
    ) -> Optional[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connector_index WHERE connector_id=? AND binding_id=?"
                " AND external_id=?",
                (connector_id, binding_id, external_id),
            ).fetchone()
        return dict(row) if row else None

    def index_list(self, connector_id: str, binding_id: str) -> list[dict[str, Any]]:
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM connector_index WHERE connector_id=? AND binding_id=?",
                (connector_id, binding_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def index_delete(self, connector_id: str, binding_id: str, external_id: str) -> None:
        with _connect(self.db_path) as conn:
            conn.execute(
                "DELETE FROM connector_index WHERE connector_id=? AND binding_id=?"
                " AND external_id=?",
                (connector_id, binding_id, external_id),
            )
            conn.commit()

    def search_index(
        self, *, query: str = "", scope_key: str = "global",
        connector_id: str = "", limit: int = 50,
    ) -> list[dict[str, Any]]:
        """只读检索：当前归属 + global 可见，绑定作品目录只召回该作品；
        每条带来源引用与 trust（资料非指令），不进长期记忆。"""
        from app.core.memory_scope import visible_scopes

        scopes = visible_scopes(scope_key)
        clauses = [f"scope_key IN ({','.join('?' * len(scopes))})"]
        params: list[Any] = list(scopes)
        if connector_id:
            clauses.append("connector_id=?"); params.append(connector_id)
        if query.strip():
            clauses.append("(title LIKE ? OR excerpt LIKE ? OR path LIKE ?)")
            like = f"%{query.strip()}%"
            params += [like, like, like]
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM connector_index WHERE {' AND '.join(clauses)}"
                " ORDER BY managed DESC, updated_at DESC LIMIT ?",
                params + [max(1, min(int(limit), 200))],
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["frontmatter"] = json.loads(d.pop("frontmatter_json") or "{}")
            except (ValueError, TypeError):
                d["frontmatter"] = {}
            d["managed"] = bool(d.get("managed"))
            d["importable"] = bool(d.get("importable"))
            d["is_instruction"] = d.get("trust") == "author_rule"
            d["source_ref"] = f"{d['connector_id']}:{d['external_id']}"
            out.append(d)
        return out


__all__ = [
    "BaseConnector", "ConnectorPermissions", "ConnectorStore", "MemoryDocument",
    "MemoryRecord", "DIRECTIONS", "TRUST_LEVELS", "MAPPING_STATUSES",
    "SYNCABLE_TYPES", "content_hash", "contains_secret", "redact_secrets",
    "ensure_tables",
]
