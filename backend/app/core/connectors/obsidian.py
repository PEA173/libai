# -*- coding: utf-8 -*-
"""Aris P3/P4 · Obsidian / 本地 Markdown 连接器。

P3 只读联动 + 受管投影：
- 多 Vault/文件夹绑定归属（binding.scope_key）；普通笔记只进外部知识
  检索（带来源引用、trust=external_data、非指令），不自动变长期记忆。
- 受管目录 `梨白记忆/`（作者/孵化项目/作品/收件箱）投影胶囊、策展、
  实体、伏笔、作者档案：markdown + frontmatter（libai_id/libai_scope/
  libai_type/entity_id/status/valid_from_chapter/aliases/updated_at）。
- 写回只更新 `<!-- libai:managed:start/end -->` 受管区，标记外作者
  手写内容原样保留，绝不整文件覆盖。
- 路径规范化包含判断：realpath + commonpath，符号链接逃逸拒绝
  （替代旧 obsidian.py 的字符串前缀检查，本文件不改旧文件）。

P4 双向：
- 文件变化扫描导入：仅受管目录内或 frontmatter `libai_memory: true`
  的笔记才导入；导入先落 inbox，生成注册表 candidate（待确认），
  不直接生效；人设/作者档案外部修改只生成待确认草稿差异（diff）。
- 哈希三方比对（base=上次同步 / local=梨白当前 / external=文件当前）：
  两边同时改生成冲突记录，不静默覆盖。
- 外部删除打墓碑待确认，不直接删梨白记忆。
- 转化继承 scope 改挂：目录迁移 + frontmatter libai_scope 改写，
  libai_id 不变。

frontmatter 用手写 YAML 子集解析（标量/布尔/整数/行内与块列表），
不依赖 PyYAML 是否随包。密钥不进投影（导出前粗筛脱敏）。
"""
from __future__ import annotations

import difflib
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app.core.memory_scope import normalize_scope

from .base import (
    BaseConnector, ConnectorPermissions, MemoryDocument, MemoryRecord,
    content_hash, redact_secrets,
)

logger = logging.getLogger(__name__)

MANAGED_ROOT = "梨白记忆"
MANAGED_START = "<!-- libai:managed:start -->"
MANAGED_END = "<!-- libai:managed:end -->"
_SKIP_DIRS = {".obsidian", ".trash", ".git", "node_modules"}
_FRONTMATTER_KEYS = (
    "libai_id", "libai_scope", "libai_type", "entity_id", "status",
    "valid_from_chapter", "aliases", "updated_at", "libai_memory",
    "libai_trust",
)
# 导入时映射到 P0 注册表 kind 的类别；其余（entity/foreshadow/event/
# chapter_summary）登记为 curated 候选，原文类型保留在映射 doc_type。
_REGISTRY_KIND = {
    "capsule": "capsule", "curated": "curated", "decision": "decision",
    "profile": "profile", "persona": "profile", "method": "method",
    "preference": "preference",
}
# 人设/作者档案：外部修改只生成待确认草稿，不能改系统宪法/直接生效。
_DRAFT_ONLY_TYPES = {"profile", "persona"}


# ---------------------------------------------------------------------------
# 路径安全
# ---------------------------------------------------------------------------

def safe_resolve(root: str | Path, relative: str | Path) -> Path:
    """规范化包含判断：realpath 解符号链接后用 commonpath 验包含。

    逃逸（../、绝对路径、符号链接指向根外）一律 ValueError。
    """
    root_real = os.path.realpath(str(root))
    candidate = os.path.realpath(os.path.join(root_real, str(relative)))
    if os.path.commonpath([root_real, candidate]) != root_real:
        raise ValueError(f"路径逃逸绑定根目录: {relative}")
    return Path(candidate)


def is_within(root: str | Path, path: str | Path) -> bool:
    root_real = os.path.realpath(str(root))
    candidate = os.path.realpath(str(path))
    return os.path.commonpath([root_real, candidate]) == root_real


# ---------------------------------------------------------------------------
# frontmatter（手写 YAML 子集）
# ---------------------------------------------------------------------------

def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    low = text.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "~", ""):
        return None
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(p) for p in inner.split(",") if p.strip()]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """解析 `---` frontmatter 子集，返回 (meta, body)。无则 ({}, 全文)。"""
    raw = str(text or "")
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    meta: dict[str, Any] = {}
    current_list_key: Optional[str] = None
    end_idx: Optional[int] = None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() in ("---", "..."):
            end_idx = i
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key:
            meta.setdefault(current_list_key, []).append(
                _parse_scalar(stripped[2:]))
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+)\s*:\s*(.*)$", stripped)
        if not m:
            current_list_key = None
            continue
        key, value = m.group(1), m.group(2)
        if value.strip() == "":
            meta[key] = []
            current_list_key = key
        else:
            meta[key] = _parse_scalar(value)
            current_list_key = None
    if end_idx is None:
        return {}, raw
    for key in list(meta):
        if meta[key] == [] and key != "aliases":
            meta[key] = None
    body = "\n".join(lines[end_idx + 1:])
    return meta, body.lstrip("\n")


def _render_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_render_scalar(v) for v in value) + "]"
    text = str(value)
    if re.search(r"[:#\[\]{},&*!|>'\"%@`]", text) or text.strip() != text:
        return '"' + text.replace('"', "'") + '"'
    return text


def render_frontmatter(meta: dict[str, Any]) -> str:
    lines = ["---"]
    for key in _FRONTMATTER_KEYS:
        if key in meta and meta[key] is not None:
            lines.append(f"{key}: {_render_scalar(meta[key])}")
    for key, value in meta.items():
        if key not in _FRONTMATTER_KEYS and value is not None:
            lines.append(f"{key}: {_render_scalar(value)}")
    lines.append("---")
    return "\n".join(lines)


def split_managed(body: str) -> tuple[str, Optional[str], str]:
    """拆 (受管区前, 受管区内容|None, 受管区后)。"""
    start = body.find(MANAGED_START)
    end = body.find(MANAGED_END)
    if start < 0 or end < 0 or end < start:
        return body, None, ""
    return (
        body[:start],
        body[start + len(MANAGED_START):end].strip("\n"),
        body[end + len(MANAGED_END):],
    )


def merge_managed(existing_body: str, managed_content: str) -> str:
    """只替换受管区；无标记时在文末追加受管区，手写内容原样保留。"""
    block = f"{MANAGED_START}\n{managed_content.strip()}\n{MANAGED_END}"
    before, old, after = split_managed(existing_body)
    if old is None:
        base = existing_body.rstrip("\n")
        return f"{base}\n\n{block}\n" if base.strip() else f"{block}\n"
    return f"{before}{block}{after}"


def draft_diff(old: str, new: str, *, label: str = "外部修改") -> dict[str, Any]:
    """人设/作者档案外部修改的待确认草稿差异（不直接生效）。"""
    diff = "\n".join(difflib.unified_diff(
        str(old or "").splitlines(), str(new or "").splitlines(),
        fromfile="梨白当前", tofile=label, lineterm="",
    ))
    return {
        "diff": diff,
        "changed": str(old or "") != str(new or ""),
        "added_lines": sum(1 for l in diff.splitlines()
                           if l.startswith("+") and not l.startswith("+++")),
        "removed_lines": sum(1 for l in diff.splitlines()
                             if l.startswith("-") and not l.startswith("---")),
        "status": "pending_confirmation",
    }


def _safe_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]', " ", str(name or "")).strip()
    return (cleaned or "未命名")[:80]


def managed_subdir(scope_key: str, doc_type: str, label: str = "") -> str:
    """受管目录布局：作者/ 孵化项目/<id>-名/ 作品/<id>-名/ 收件箱/。"""
    scope = normalize_scope(scope_key)
    if doc_type in ("profile", "persona", "preference") or scope == "global":
        return f"{MANAGED_ROOT}/作者"
    kind, _, ident = scope.partition(":")
    folder = f"{_safe_name(ident)}-{_safe_name(label)}" if label else _safe_name(ident)
    if kind == "project" or kind == "fusion":
        return f"{MANAGED_ROOT}/孵化项目/{folder}"
    if kind == "novel":
        return f"{MANAGED_ROOT}/作品/{folder}"
    return f"{MANAGED_ROOT}/收件箱"


# ---------------------------------------------------------------------------
# 连接器
# ---------------------------------------------------------------------------

class ObsidianConnector(BaseConnector):
    connector_id = "obsidian"
    display_name = "Obsidian / 本地 Markdown"

    def __init__(self, binding: dict[str, Any], *, db_path: Optional[str | Path] = None):
        super().__init__(binding, db_path=db_path)
        self.root = Path(str(self.binding.get("root_path") or "")).expanduser()

    # -- 协议 -------------------------------------------------------------
    def discover(self) -> dict[str, Any]:
        exists = self.root.is_dir()
        return {
            "ok": exists,
            "root_path": str(self.root),
            "is_obsidian_vault": exists and (self.root / ".obsidian").is_dir(),
            "managed_root": str(self.root / MANAGED_ROOT) if exists else "",
        }

    def permissions(self) -> ConnectorPermissions:
        return ConnectorPermissions(
            can_discover=True, can_scan=True, can_read=True,
            can_write=self.direction in ("export_only", "bidirectional"),
            # 批4：无事件监听（watch 只是 scan 轮询且无自动触发），
            # 声明改实——can_watch=False，变更靠手动扫描增量索引。
            can_watch=False, can_delete=False,  # 外部删除只打墓碑
            scopes=(self.scope_key,),
            notes="仅本地 Markdown/Obsidian；无自动监听，手动扫描增量索引；"
                  "写入仅限受管目录受管区；外部笔记默认资料非指令；删除只打墓碑待确认",
        )

    def _iter_markdown(self) -> Iterable[Path]:
        if not self.root.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in sorted(filenames):
                if name.lower().endswith(".md"):
                    yield Path(dirpath) / name

    def _classify(self, rel_path: str, meta: dict[str, Any]) -> tuple[bool, bool, str, str]:
        """返回 (managed, importable, scope_key, trust)。

        受管目录内或 libai_memory:true / 带 libai_id 才可导入；
        普通笔记只进外部知识检索，归属为绑定 scope（防串台），
        trust=external_data（资料非指令），除非 frontmatter 明确
        libai_trust: author_rule（仍只作候选，不自动进规则层）。
        """
        in_managed = rel_path == MANAGED_ROOT or rel_path.startswith(MANAGED_ROOT + "/")
        marked = meta.get("libai_memory") is True or bool(meta.get("libai_id"))
        importable = bool(in_managed or marked)
        scope = normalize_scope(meta.get("libai_scope") or self.scope_key)
        if not importable:
            scope = self.scope_key
        trust = "managed" if importable else "external_data"
        if meta.get("libai_trust") == "author_rule":
            trust = "author_rule"
        return in_managed, importable, scope, trust

    def scan(self) -> dict[str, Any]:
        """增量索引：哈希比对只处理变化；逃逸的符号链接拒绝并报告。"""
        changed: list[dict[str, Any]] = []
        unchanged = 0
        rejected: list[dict[str, Any]] = []
        seen: set[str] = set()
        for path in self._iter_markdown():
            rel = path.relative_to(self.root).as_posix()
            if not is_within(self.root, path):
                rejected.append({"path": rel, "reason": "symlink_escape"})
                continue
            seen.add(rel)
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                rejected.append({"path": rel, "reason": f"read_error:{exc}"})
                continue
            digest = content_hash(text)
            existing = self.store.index_get(self.connector_id, self.binding_id, rel)
            if existing and existing.get("content_hash") == digest:
                unchanged += 1
                continue
            meta, body = parse_frontmatter(text)
            managed, importable, scope, trust = self._classify(rel, meta)
            title = str(meta.get("title") or Path(rel).stem)
            self.store.index_upsert(
                connector_id=self.connector_id, binding_id=self.binding_id,
                external_id=rel, path=rel, scope_key=scope, title=title,
                excerpt=body.strip()[:1000], doc_hash=digest, frontmatter=meta,
                managed=managed, importable=importable, trust=trust,
            )
            changed.append({
                "external_id": rel, "path": rel, "scope_key": scope,
                "managed": managed, "importable": importable, "trust": trust,
                "is_instruction": trust == "author_rule",
                "content_hash": digest, "title": title,
                "new": existing is None,
            })
        deleted: list[dict[str, Any]] = []
        for row in self.store.index_list(self.connector_id, self.binding_id):
            if row["external_id"] not in seen:
                self.store.index_delete(
                    self.connector_id, self.binding_id, row["external_id"])
                deleted.append({"external_id": row["external_id"],
                                "path": row.get("path") or row["external_id"],
                                "managed": bool(row.get("managed"))})
        self.store.touch_binding(self.binding_id)
        return {
            "connector_id": self.connector_id, "binding_id": self.binding_id,
            "scope_key": self.scope_key, "changed": changed,
            "unchanged": unchanged, "deleted": deleted, "rejected": rejected,
            "scanned_at": time.time(),
        }

    def read(self, external_id: str) -> Optional[MemoryRecord]:
        path = safe_resolve(self.root, external_id)  # 逃逸抛 ValueError
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8", errors="ignore")
        meta, body = parse_frontmatter(text)
        rel = Path(external_id).as_posix()
        _, _, scope, trust = self._classify(rel, meta)
        _, managed_body, _ = split_managed(body)
        return MemoryRecord(
            memory_id=str(meta.get("libai_id") or ""),
            kind=str(meta.get("libai_type") or "curated"),
            scope_key=scope,
            title=str(meta.get("title") or Path(rel).stem),
            body=(managed_body if managed_body is not None else body).strip(),
            status=str(meta.get("status") or "active"),
            entity_id=str(meta.get("entity_id") or ""),
            aliases=[str(a) for a in (meta.get("aliases") or [])]
            if isinstance(meta.get("aliases"), list) else [],
            valid_from_chapter=meta.get("valid_from_chapter")
            if isinstance(meta.get("valid_from_chapter"), int) else None,
            trust=trust,
        )

    def search(self, query: str = "", scope_key: Optional[str] = None,
               limit: int = 50) -> list[dict[str, Any]]:
        """只读检索：按 scope 返回来源引用；未绑定笔记只在此出现。"""
        return self.store.search_index(
            query=query, scope_key=scope_key or self.scope_key,
            connector_id=self.connector_id, limit=limit)

    # -- P3 受管投影 --------------------------------------------------------
    def write(self, document: MemoryDocument) -> dict[str, Any]:
        return self.project_document(document)

    def project_document(self, document: MemoryDocument,
                         label: str = "") -> dict[str, Any]:
        """投影一份文档到受管目录：frontmatter + 受管区，手写区保留。

        先写 outbox 再落文件（幂等键=文档哈希，重试不重复）；映射
        content_hash/local_hash 同步更新为三方比对的 base。
        """
        self.require_write()
        body = redact_secrets(document.body).strip()
        memory_id = document.memory_id or f"libai-{uuid.uuid4().hex[:12]}"
        subdir = document.subdir or managed_subdir(
            document.scope_key, document.doc_type, label)
        rel = f"{subdir}/{_safe_name(document.title)}.md"
        outbox = self.store.enqueue_outbox(
            connector_id=self.connector_id, binding_id=self.binding_id,
            action="project",
            payload={"external_id": rel, "memory_id": memory_id,
                     "doc_type": document.doc_type, "scope_key": document.scope_key,
                     "hash": content_hash(body)},
            idempotency_key=f"project:{self.binding_id}:{rel}:{content_hash(body)}",
        )
        try:
            path = safe_resolve(self.root, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            existing_meta: dict[str, Any] = {}
            existing_body = ""
            if path.is_file():
                existing_meta, existing_body = parse_frontmatter(
                    path.read_text(encoding="utf-8", errors="ignore"))
            meta = dict(existing_meta)  # 保留作者自己的 frontmatter 字段
            meta.update({
                "libai_id": existing_meta.get("libai_id") or memory_id,
                "libai_scope": document.scope_key,
                "libai_type": document.doc_type,
                "entity_id": document.entity_id or None,
                "status": document.status,
                "valid_from_chapter": document.valid_from_chapter,
                "aliases": list(document.aliases) or None,
                "libai_memory": True,
                "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            new_text = (render_frontmatter(meta) + "\n\n"
                        + merge_managed(existing_body, body))
            path.write_text(new_text, encoding="utf-8")
        except Exception as exc:
            self.store.mark_outbox(outbox["id"], "failed", str(exc))
            raise
        self.store.mark_outbox(outbox["id"], "done")
        mapping = self.store.upsert_mapping(
            connector_id=self.connector_id, external_id=rel,
            binding_id=self.binding_id, path=rel, scope_key=document.scope_key,
            memory_id=str(meta["libai_id"]), entity_id=document.entity_id,
            doc_type=document.doc_type, content_hash=content_hash(body),
            local_hash=content_hash(body),
            external_version=str(meta["updated_at"]),
            sync_direction=self.direction, ownership="libai", status="active",
        )
        self.store.index_upsert(
            connector_id=self.connector_id, binding_id=self.binding_id,
            external_id=rel, path=rel, scope_key=document.scope_key,
            title=document.title, excerpt=body[:1000],
            doc_hash=content_hash(new_text), frontmatter=meta,
            managed=True, importable=True, trust="managed",
        )
        return {"ok": True, "external_id": rel, "path": rel,
                "memory_id": str(meta["libai_id"]), "mapping": mapping}

    def project_documents(self, documents: Iterable[MemoryDocument],
                          label: str = "") -> list[dict[str, Any]]:
        return [self.project_document(d, label=label) for d in documents]

    def export_capsule(self, scope_key: Optional[str] = None,
                       label: str = "") -> dict[str, Any]:
        """胶囊投影（P0 memory_capsule 接口，取现成或现派生）。"""
        from app.core import memory_capsule as cap

        scope = normalize_scope(scope_key or self.scope_key)
        capsule = cap.derive_capsule(scope, db_path=self.db_path)
        return self.project_document(MemoryDocument(
            title="记忆胶囊", body=str(capsule.get("content") or "（暂无记录）"),
            scope_key=scope, doc_type="capsule",
            memory_id=f"capsule:{scope}",
        ), label=label)

    def export_curated(self, scope_key: Optional[str] = None,
                       label: str = "") -> list[dict[str, Any]]:
        """策展/决策/档案/方法投影；原始情节（episodic）不逐条同步。"""
        from app.core import memory_registry as reg

        scope = normalize_scope(scope_key or self.scope_key)
        results = []
        for entry in reg.list_records(scope_key=scope, status="active",
                                      limit=200, db_path=self.db_path):
            kind = str(entry.get("kind") or "")
            if kind == "episodic" or kind not in _REGISTRY_KIND:
                continue
            if normalize_scope(entry.get("scope_key")) != scope:
                continue  # 只导本归属，global 条目在作者目录单独导
            results.append(self.project_document(MemoryDocument(
                title=str(entry.get("title") or entry.get("id") or "记忆"),
                body=str(entry.get("excerpt") or ""),
                scope_key=scope, doc_type=kind,
                memory_id=str(entry.get("id") or ""),
            ), label=label))
        return results

    def export_entities(self, items: Iterable[dict[str, Any]],
                        scope_key: Optional[str] = None, label: str = "",
                        doc_type: str = "entity") -> list[dict[str, Any]]:
        """实体/伏笔投影：items 为 {name/title, body/summary, entity_id,
        status, aliases, valid_from_chapter}，来源由调用方（状态账）给。"""
        scope = normalize_scope(scope_key or self.scope_key)
        kind_dir = {"entity": "人物", "foreshadow": "伏笔账"}.get(doc_type, "")
        results = []
        for item in items:
            title = str(item.get("name") or item.get("title") or "未命名")
            subdir = managed_subdir(scope, doc_type, label)
            if kind_dir and scope != "global":
                subdir = f"{subdir}/{kind_dir}"
            results.append(self.project_document(MemoryDocument(
                title=title,
                body=str(item.get("body") or item.get("summary") or ""),
                scope_key=scope, doc_type=doc_type,
                memory_id=str(item.get("memory_id") or ""),
                entity_id=str(item.get("entity_id") or item.get("id") or ""),
                status=str(item.get("status") or "active"),
                aliases=[str(a) for a in (item.get("aliases") or [])],
                valid_from_chapter=item.get("valid_from_chapter")
                if isinstance(item.get("valid_from_chapter"), int) else None,
                subdir=subdir,
            ), label=label))
        return results

    def export_author_profile(self, body: str, *, title: str = "作者档案",
                              doc_type: str = "profile") -> dict[str, Any]:
        """人设/作者档案导出 md（外部修改只生成待确认草稿，见导入）。"""
        return self.project_document(MemoryDocument(
            title=title, body=body, scope_key="global", doc_type=doc_type,
            memory_id=f"{doc_type}:global",
        ))

    # -- P4 双向导入 --------------------------------------------------------
    def import_changes(
        self, local_bodies: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """扫描并导入外部变化。

        local_bodies: memory_id/external_id -> 梨白当前正文，用于三方
        比对；不给时以映射 local_hash 为梨白当前哈希。
        返回 {imported, drafts, conflicts, tombstones, skipped}。
        """
        self.require_import()
        local_bodies = local_bodies or {}
        scan = self.scan()
        result: dict[str, Any] = {
            "imported": [], "drafts": [], "conflicts": [],
            "tombstones": [], "skipped": [],
        }
        for change in scan["changed"]:
            rel = change["external_id"]
            if not change["importable"]:
                result["skipped"].append(
                    {"external_id": rel, "reason": "not_managed_or_marked"})
                continue
            record = self.read(rel)
            if record is None:
                continue
            mapping = self.store.find_mapping(self.connector_id, rel)
            external_hash = content_hash(record.body)
            base_hash = (mapping or {}).get("content_hash") or ""
            local_body = (
                local_bodies.get(record.memory_id)
                or local_bodies.get(rel)
                or (mapping or {}).get("local_body")
                or ""
            )
            local_hash = (content_hash(local_body) if local_body
                          else (mapping or {}).get("local_hash") or base_hash)
            if mapping and external_hash == base_hash:
                continue  # 只是 frontmatter/手写区变化，受管内容未变
            external_changed = external_hash != base_hash
            local_changed = bool(base_hash) and local_hash != base_hash
            if mapping and external_changed and local_changed \
                    and local_hash != external_hash:
                conflict = self.store.create_conflict(
                    connector_id=self.connector_id, binding_id=self.binding_id,
                    mapping_id=mapping["id"], external_id=rel,
                    kind="both_changed", base_hash=base_hash,
                    local_hash=local_hash, external_hash=external_hash,
                    local_body=local_body, external_body=record.body,
                )
                self.store.update_mapping_fields(mapping["id"], status="conflict")
                result["conflicts"].append(conflict)
                continue
            if not external_changed:
                continue
            inbox = self.store.enqueue_inbox(
                connector_id=self.connector_id, binding_id=self.binding_id,
                external_id=rel, action="import",
                payload={"hash": external_hash, "scope_key": record.scope_key,
                         "doc_type": record.kind},
                idempotency_key=f"import:{self.binding_id}:{rel}:{external_hash}",
            )
            if record.kind in _DRAFT_ONLY_TYPES:
                draft = draft_diff(local_body, record.body,
                                   label=f"外部{record.title}")
                draft.update({"external_id": rel, "doc_type": record.kind,
                              "scope_key": record.scope_key})
                self.store.mark_inbox(inbox["id"], "draft_pending")
                result["drafts"].append(draft)
                continue
            candidate_id = self._register_candidate(record, rel)
            self.store.upsert_mapping(
                connector_id=self.connector_id, external_id=rel,
                binding_id=self.binding_id, path=rel,
                scope_key=record.scope_key,
                memory_id=record.memory_id or candidate_id,
                entity_id=record.entity_id, doc_type=record.kind,
                content_hash=external_hash, local_hash=external_hash,
                sync_direction=self.direction,
                ownership="external" if mapping is None else mapping.get("ownership") or "libai",
                status="active",
            )
            self.store.mark_inbox(inbox["id"], "done")
            result["imported"].append({
                "external_id": rel, "candidate_id": candidate_id,
                "scope_key": record.scope_key, "doc_type": record.kind,
                "status": "candidate", "trust": record.trust,
                "is_instruction": record.is_instruction,
            })
        for deleted in scan["deleted"]:
            rel = deleted["external_id"]
            mapping = self.store.find_mapping(self.connector_id, rel)
            if mapping and mapping.get("status") == "active":
                result["tombstones"].append(
                    self.store.mark_tombstone(self.connector_id, rel))
        self.store.touch_binding(self.binding_id)
        return result

    def _register_candidate(self, record: MemoryRecord, rel: str) -> str:
        """frontmatter 导入生成候选（待确认），不直接变长期记忆。"""
        from app.core import memory_registry as reg

        return reg.register(
            kind=_REGISTRY_KIND.get(record.kind, "curated"),
            scope_key=record.scope_key,
            topic_key=f"connector:{self.connector_id}:{record.kind}",
            title=record.title, excerpt=record.body,
            status="candidate",
            source_type=f"connector:{self.connector_id}",
            source_ref=f"{self.binding_id}:{rel}",
            confidence=0.6, author_confirmed=False,
            evidence_signal="external_note_import",
            db_path=self.db_path,
        )

    def resolve_conflict(self, conflict_id: str, choice: str) -> dict[str, Any]:
        """冲突裁决：keep_external 导入外部版为候选并更新 base；
        keep_local 把梨白版写回受管区。两者都不静默丢弃另一边
        （冲突记录保留双方正文）。"""
        conflict = self.store.get_conflict(conflict_id)
        if not conflict or conflict.get("status") != "open":
            return {"ok": False, "reason": "no_open_conflict"}
        rel = str(conflict.get("external_id") or "")
        mapping = self.store.find_mapping(self.connector_id, rel)
        if choice == "keep_external":
            record = self.read(rel)
            if record is None:
                return {"ok": False, "reason": "external_missing"}
            candidate_id = self._register_candidate(record, rel)
            if mapping:
                self.store.update_mapping_fields(
                    mapping["id"], content_hash=content_hash(record.body),
                    local_hash=content_hash(record.body), status="active")
            self.store.resolve_conflict(conflict_id, "keep_external")
            return {"ok": True, "choice": choice, "candidate_id": candidate_id}
        if choice == "keep_local":
            local_body = str(conflict.get("local_body") or "")
            if not local_body:
                return {"ok": False, "reason": "no_local_body"}
            record = self.read(rel)
            self.project_document(MemoryDocument(
                title=Path(rel).stem, body=local_body,
                scope_key=(mapping or {}).get("scope_key") or self.scope_key,
                doc_type=(mapping or {}).get("doc_type") or "curated",
                memory_id=(record.memory_id if record else ""),
                subdir=str(Path(rel).parent.as_posix()),
            ))
            self.store.resolve_conflict(conflict_id, "keep_local")
            return {"ok": True, "choice": choice}
        return {"ok": False, "reason": "unknown_choice"}

    # -- 转化继承 -----------------------------------------------------------
    def reassign_scope(self, from_scope: str, to_scope: str,
                       label: str = "") -> dict[str, Any]:
        """转化继承（fusion->project->novel）：受管文件目录迁移 +
        frontmatter libai_scope 改挂，libai_id 不变；映射同步更新。"""
        src, dst = normalize_scope(from_scope), normalize_scope(to_scope)
        if src == "global" or dst == "global" or src == dst:
            return {"ok": False, "reason": "invalid_scope_pair", "moved": []}
        moved: list[dict[str, Any]] = []
        for mapping in self.store.list_mappings(
                connector_id=self.connector_id, scope_key=src):
            if mapping.get("binding_id") not in ("", self.binding_id):
                continue
            old_rel = str(mapping.get("path") or mapping["external_id"])
            old_path = safe_resolve(self.root, old_rel)
            if not old_path.is_file():
                continue
            meta, body = parse_frontmatter(
                old_path.read_text(encoding="utf-8", errors="ignore"))
            libai_id = str(meta.get("libai_id") or mapping.get("memory_id") or "")
            meta["libai_scope"] = dst
            meta["libai_id"] = libai_id  # 不变
            meta["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            new_subdir = managed_subdir(
                dst, str(mapping.get("doc_type") or "curated"), label)
            # 保留原文件在受管子目录下的相对层级（如 人物/张三.md）
            old_parent = Path(old_rel).parent.as_posix()
            tail = ""
            for marker in ("/人物", "/势力", "/地点", "/物品", "/规则",
                           "/事件账", "/伏笔账", "/章节摘要"):
                if old_parent.endswith(marker):
                    tail = marker
                    break
            new_rel = f"{new_subdir}{tail}/{Path(old_rel).name}"
            new_path = safe_resolve(self.root, new_rel)
            new_path.parent.mkdir(parents=True, exist_ok=True)
            new_path.write_text(
                render_frontmatter(meta) + "\n\n" + body.lstrip("\n"),
                encoding="utf-8")
            if new_path != old_path:
                old_path.unlink()
            # external_id 随路径变：旧映射置 detached，新路径建映射，
            # memory_id（libai_id）保持不变。
            self.store.update_mapping_fields(mapping["id"], status="detached")
            self.store.upsert_mapping(
                connector_id=self.connector_id, external_id=new_rel,
                binding_id=self.binding_id, path=new_rel, scope_key=dst,
                memory_id=libai_id,
                entity_id=str(mapping.get("entity_id") or ""),
                doc_type=str(mapping.get("doc_type") or "curated"),
                content_hash=str(mapping.get("content_hash") or ""),
                local_hash=str(mapping.get("local_hash") or ""),
                sync_direction=self.direction,
                ownership=str(mapping.get("ownership") or "libai"),
                status="active",
            )
            self.store.index_delete(self.connector_id, self.binding_id, old_rel)
            moved.append({"from": old_rel, "to": new_rel, "libai_id": libai_id})
        binding_updated = 0
        if self.scope_key == src:
            binding_updated = self.store.update_binding_scope(self.binding_id, dst)
            if binding_updated:
                self.scope_key = dst
        return {"ok": True, "from_scope": src, "to_scope": dst,
                "moved": moved, "binding_updated": binding_updated}


__all__ = [
    "ObsidianConnector", "MANAGED_ROOT", "MANAGED_START", "MANAGED_END",
    "safe_resolve", "is_within", "parse_frontmatter", "render_frontmatter",
    "split_managed", "merge_managed", "draft_diff", "managed_subdir",
]
