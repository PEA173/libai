"""
workbench_contract.py — 外部热重载底座合同 + Append-only JSONL 轮转审计日志

职责：
1. 按 mtime + size 热加载外部 Markdown 底座合同（用户覆盖优先于内置默认合同），
   修改后下一轮自动生效，无需重启应用；
2. 提供线程安全的 Append-only JSONL 审计日志（超过 5MB 自动轮转保留 3 份），
   用于记录关键工具/编排/合同变更事件。
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CONTRACT_PATH = _BACKEND_DIR / "config" / "contracts" / "assistant_contract.default.md"

_CACHE_LOCK = threading.Lock()
_CACHED_KEY: tuple[str, int, int] | None = None
_CACHED_TEXT: str = ""

_AUDIT_LOCK = threading.Lock()
AUDIT_MAX_BYTES = 5 * 1024 * 1024
AUDIT_BACKUP_COUNT = 3

CONTRACT_MARKER = "[LIZUI_WORKBENCH_CONTRACT]"
LEADER_CONTRACT_MARKER = "[LIZUI_LEADER_MODE]"

LEADER_MODE_CONTRACT = (
    f"{LEADER_CONTRACT_MARKER}\n"
    "当前会话已由用户显式开启「指挥模式」（仅对本会话生效）：\n"
    "1. **统筹与切片**：先拆清目标、涉及范围（文件/章节/工具）、预期产出与可验证的验收标准，再逐步推进。\n"
    "2. **执行与验收分离**：产出结果后，切换到独立审校视角逐条核对验收标准（是否漏项、有无逻辑矛盾、是否符合约束），确认无误再交付。\n"
    "3. **克制汇报**：交付时只呈现【结论 / 做了什么 / 验收核对 / 待拍板项（如有）】，不堆砌冗长过程流水账。"
)


def _resolve_data_dir() -> Path:
    env_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return _BACKEND_DIR / "data"


def get_override_contract_path() -> Path:
    return _resolve_data_dir() / "contracts" / "assistant_contract.md"


def get_audit_log_path() -> Path:
    return _resolve_data_dir() / "logs" / "workbench_audit.jsonl"


def load_assistant_contract() -> dict[str, Any]:
    """热加载底座合同：用户覆盖路径存在且非空时优先，否则回退内置默认合同。"""
    global _CACHED_KEY, _CACHED_TEXT

    override_path = get_override_contract_path()
    use_override = False
    if override_path.is_file():
        try:
            if override_path.stat().st_size > 0 and override_path.read_text(encoding="utf-8", errors="replace").strip():
                use_override = True
        except OSError:
            use_override = False

    if use_override:
        target = override_path
        source = "override"
    else:
        target = DEFAULT_CONTRACT_PATH
        source = "default"

    if not target.is_file():
        return {
            "source": "missing",
            "path": str(target),
            "content": "",
            "chars": 0,
        }

    st = target.stat()
    key = (str(target), st.st_mtime_ns, st.st_size)

    with _CACHE_LOCK:
        if _CACHED_KEY == key:
            text = _CACHED_TEXT
        else:
            text = target.read_text(encoding="utf-8", errors="replace").strip()
            _CACHED_KEY = key
            _CACHED_TEXT = text

    return {
        "source": source,
        "path": str(target),
        "content": text,
        "chars": len(text),
        "mtime": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).isoformat(),
    }


def _rotate_if_needed(log_path: Path, max_bytes: int = AUDIT_MAX_BYTES, backups: int = AUDIT_BACKUP_COUNT) -> None:
    if not log_path.is_file():
        return
    try:
        if log_path.stat().st_size < max_bytes:
            return
    except OSError:
        return

    for idx in range(backups, 0, -1):
        older = log_path.with_name(f"{log_path.name}.{idx}")
        if idx == backups and older.exists():
            older.unlink(missing_ok=True)
        prev = log_path if idx == 1 else log_path.with_name(f"{log_path.name}.{idx - 1}")
        if prev.exists():
            prev.replace(older)


_SECRET_PATTERNS = (
    re.compile(r"\b(?:sk|ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{10,}\b"),
    re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)+[^\\/:*?\"<>|\r\n]*"),
    re.compile(r"[A-Za-z]:/(?:[^\\/:*?\"<>|\r\n]+/)+[^\\/:*?\"<>|\r\n]*"),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\[^\s\"'<>|]+"),
    re.compile(r"(?:^|(?<=[\s\"'(]))/(?:Users|home)/[^\s\"'<>|]+"),
)
_SENSITIVE_KEY_RE = re.compile(r"(?i)(?:password|passwd|api[_-]?key|secret|token|authorization)")


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        text = value
        for pat in _SECRET_PATTERNS:
            text = pat.sub("[REDACTED]", text)
        return text
    if isinstance(value, dict):
        return {
            str(k): ("[REDACTED]" if _SENSITIVE_KEY_RE.search(str(k)) and v else _redact_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(v) for v in value]
    return value


def append_audit_event(
    event_type: str,
    *,
    actor: str = "assistant",
    scope: str = "global",
    detail: dict[str, Any] | None = None,
    log_path: Path | None = None,
    max_bytes: int = AUDIT_MAX_BYTES,
) -> dict[str, Any]:
    """追加一条结构化 JSONL 审计记录，并在超限时自动轮转。"""
    target = log_path or get_audit_log_path()
    record = {
        "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "event": str(event_type or "unknown"),
        "actor": str(actor or "assistant"),
        "scope": str(scope or "global"),
        "detail": _redact_value(detail or {}),
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"

    with _AUDIT_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_needed(target, max_bytes=max_bytes)
        with target.open("a", encoding="utf-8") as f:
            f.write(line)

    return record


def inject_workbench_contract(
    messages: list[dict[str, Any]],
    *,
    leader_mode: bool = False,
    session_id: str = "",
    scope: str = "global",
) -> list[dict[str, Any]]:
    """幂等注入热重载底座合同（以及按需注入会话级指挥模式契约），不修改原列表对象。"""
    if not isinstance(messages, list):
        return messages

    contract_info = load_assistant_contract()
    base_text = str(contract_info.get("content") or "").strip()
    if not base_text and not leader_mode:
        return messages

    parts: list[str] = []
    if base_text:
        parts.append(f"{CONTRACT_MARKER}\n{base_text}")
    if leader_mode:
        parts.append(LEADER_MODE_CONTRACT)
        try:
            append_audit_event(
                "assistant.leader_mode_active",
                actor="user",
                scope=scope,
                detail={"session_id": str(session_id or ""), "contract_source": contract_info.get("source", "")},
            )
        except Exception as exc:
            logger.warning("[WorkbenchContract] 写入指挥模式审计日志失败: %s", exc)

    injected_block = "\n\n".join(parts)
    copied = [dict(m) if isinstance(m, dict) else m for m in messages]

    for msg in copied:
        if isinstance(msg, dict) and msg.get("role") == "system":
            existing = str(msg.get("content") or "")
            if CONTRACT_MARKER in existing:
                if leader_mode and LEADER_CONTRACT_MARKER not in existing:
                    msg["content"] = f"{existing}\n\n{LEADER_MODE_CONTRACT}"
                return copied
            msg["content"] = f"{injected_block}\n\n{existing}" if existing else injected_block
            return copied

    copied.insert(0, {"role": "system", "content": injected_block})
    return copied
