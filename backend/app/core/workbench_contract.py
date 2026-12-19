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
import sys
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _default_contract_candidates() -> list[Path]:
    """内置默认底座合同候选链（D-01）：_MEIPASS 优先（spec datas 落
    _internal/config/contracts），其次 exe 同级 _internal / exe 同级，
    最后源码态 backend/config/contracts。旧口径只认 parents[2]，
    且该文件此前根本没进 spec datas，打包态恒 missing。"""
    rel = ("config", "contracts", "assistant_contract.default.md")
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass).joinpath(*rel))
        candidates.append(Path(meipass).joinpath("backend", *rel))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir.joinpath("_internal", *rel))
        candidates.append(exe_dir.joinpath(*rel))
    candidates.append(_BACKEND_DIR.joinpath(*rel))
    return candidates


def default_contract_path() -> Path:
    for candidate in _default_contract_candidates():
        if candidate.is_file():
            return candidate
    return _default_contract_candidates()[0]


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
    "本轮任务经自动判定为复杂多步任务，已自动进入「指挥模式」（逐轮判定，简单任务自动退出，不锁死会话）：\n"
    "1. **统筹与切片**：先拆清目标、涉及范围（文件/章节/工具）、预期产出与可验证的验收标准，再逐步推进。\n"
    "2. **执行与验收分离**：产出结果后，切换到独立审校视角逐条核对验收标准（是否漏项、有无逻辑矛盾、是否符合约束），确认无误再交付。\n"
    "3. **克制汇报**：交付时只呈现【结论 / 做了什么 / 验收核对 / 待拍板项（如有）】，不堆砌冗长过程流水账。"
)

DELEGATE_CONTRACT_MARKER = "[LIZUI_AUTO_DELEGATE]"

# 梨白命名角色预置：官方 DSH 是框架、无命名内置角色，角色由应用层定义。
# 对齐 Claude Code 的 description 自动委派思路：主代理按 description 选角色，
# 适配小说软件场景（排查/核查/资料/修复/审查）。只读角色不写文件、不改稿。
SUBAGENT_ROLE_PRESETS: tuple[dict[str, str], ...] = (
    {
        "name": "排查员",
        "description": "功能/页面/对话/熔炼/扫榜出现异常、要定位根因时派它；只查不改。",
        "boundary": "只读：可读代码、数据、日志、榜单与章节，可跑只读查询；禁止写文件、改稿、改配置、发会改状态的请求。",
        "brief": "现象与复现条件、排查范围、已知证据、不要动什么。",
        "output": "根因结论 + 证据（文件:行号/数据出处）+ 影响范围 + 建议修法 + 未验证项；查不清就明说卡在哪，不许猜成结论。",
    },
    {
        "name": "核查员",
        "description": "要对照代码/数据/原文验证一个结论、数字或说法是否属实时派它（如榜单数字、设定一致性、修复是否真落地）。",
        "boundary": "只读：可读代码、数据、原文与外部出处；禁止写文件、改稿、改状态。",
        "brief": "待核结论逐条列清、对照真源（文件/表/原文/链接）、判定口径。",
        "output": "逐条判定【属实/不属实/无法核实】+ 出处（文件:行号或链接）+ 与原结论的差异；无法核实不许凑数。",
    },
    {
        "name": "资料员",
        "description": "要收集整理外部资料时派它（平台规则、竞品功能、市场/榜单风向、写作方法出处）。",
        "boundary": "只读收集：可联网检索、读站内资料；不写文件、不改稿，整理结果只回主会话由主会话落盘；不登录、不绕过平台限制。",
        "brief": "主题、来源范围、时效要求、要排除什么、每条要带什么字段。",
        "output": "要点清单，每条带来源链接与日期；分歧原样保留、缺口明说；二手转述标注二手，禁止编造来源与数字。",
    },
    {
        "name": "修复员",
        "description": "一片边界清晰、可独立完成的修复派它（单个页面/文件组的功能修复、单章改写润色、单主题补齐）。",
        "boundary": "可写但只限 brief 指定的文件/章节范围；禁止碰其他子代理的片、禁止顺手改范围外内容；写操作照常过门禁，改完自测。",
        "brief": "目标、指定文件/章节范围、验收标准、不要动什么、要跑的测试。",
        "output": "改了什么（文件清单）+ 自测结果（命令与通过数）+ 残留/未验证项；没跑通不许报完成。",
    },
    {
        "name": "审查员",
        "description": "已完成的工作要独立复核挑错时派它（代码改动、方案、章节/大纲、交付结论）；不得审自己刚写的东西，必须是新派的子代理。",
        "boundary": "只读：可读被审对象与对照真源；禁止直接改文件/改稿，只出问题清单。",
        "brief": "被审对象与范围、对照标准（需求/合同/验收条目）、重点看什么。",
        "output": "问题清单按 P0/P1/P2 分级，每条带证据（文件:行号/原文出处）与改法建议 + 是否放行结论；没问题也要说明查了哪些面。",
    },
)

_SUBAGENT_ROLE_SECTION = (
    "9. **命名角色预置（按 description 选角色）**：派生前先按下面 description 选最贴合的一个角色，"
    "brief 开头第一行必须标明「【角色：角色名】」（界面状态行靠这一行显示角色名），"
    "并在 brief 里写清该角色的边界；只读角色的 brief 必须明写禁止写文件/改稿。\n"
    + "\n".join(
        f"   - 【{r['name']}】{r['description']}边界：{r['boundary']}"
        f"brief 要素：{r['brief']}预期产出：{r['output']}"
        for r in SUBAGENT_ROLE_PRESETS
    )
    + "\n   选角色口径：排查与修复是顺序依赖（先排查定位、再派修复员），不要并行派同一片；"
    "审查员审的是别人已完成的工作；一片活只选一个角色，拿不准选边界更严的只读角色先查清再说。"
)

# 子代理自动委派合同：与指挥模式同一复杂度判定（前端 autoLeaderMode 分数>=5），
# 只在本轮任务够大、可并行拆分时注入。没有这份合同模型拿到 subagent 工具也不会派。
SUBAGENT_DELEGATE_CONTRACT = (
    f"{DELEGATE_CONTRACT_MARKER}\n"
    "本轮任务经自动判定可并行拆分，已开启「子代理自动委派」：\n"
    "1. **必须真派**：先把任务切成互不依赖的片（按页面/文件/平台/章节/主题切），"
    "用 subagent 工具并行派生子代理执行，不要只在正文里说「我将派子代理」却不调用工具；"
    "需要继承本会话上下文时用 subagent_fork，否则用 subagent 给自包含 brief。\n"
    "2. **派什么**：可独立完成的排查、核查、资料收集、单片修复、单主题分析；"
    "每片 brief 写清目标、范围边界、预期产出、验收标准、不要动什么。\n"
    "3. **不派什么**：强顺序依赖的链（后一步等前一步结果）、同一文件的并发写、"
    "需要用户拍板的决定、单步创作（续写/润色）——这些主会话自己做。\n"
    "4. **并行上限**：同时最多 4 个子代理；主会话自己也推进一片，不要干等。\n"
    "5. **汇总验收**：子代理结果回来后逐片核对验收标准再合并交付；"
    "没核过的子结果不许原样转述成已完成，冲突结论要裁决并说明。\n"
    "6. **失败处理**：子代理失败/超时先重试一次（缩小范围或补清 brief），"
    "仍失败就如实上报哪片没完成、卡在哪，不许静默丢弃或假装完成。\n"
    "7. **权限**：派生本身走写权限门禁；若返回待用户确认（工单），"
    "明确告诉用户已发出确认、批准后你会继续，不要改口说做不到；"
    "只读档没有 subagent 工具时如实说明本档不能派生。子代理内的写操作同样过门禁，不因派生绕过。\n"
    "8. **可见性**：派了几个、各干什么、回来几个，交付时一句话交代；界面有子代理状态行，不要静默后台跑完不提。\n"
    + _SUBAGENT_ROLE_SECTION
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
        target = default_contract_path()
        source = "default"

    if not target.is_file():
        logger.warning("[workbench_contract] 内置默认合同缺失: %s（打包漏带？）", target)
        return {
            "source": "missing",
            "missing": True,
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
    delegate_mode: bool = False,
    session_id: str = "",
    scope: str = "global",
) -> list[dict[str, Any]]:
    """幂等注入热重载底座合同（以及按需注入指挥模式/子代理委派契约），不修改原列表对象。"""
    if not isinstance(messages, list):
        return messages

    contract_info = load_assistant_contract()
    base_text = str(contract_info.get("content") or "").strip()
    if not base_text and not leader_mode and not delegate_mode:
        return messages

    parts: list[str] = []
    if base_text:
        parts.append(f"{CONTRACT_MARKER}\n{base_text}")
    if leader_mode:
        parts.append(LEADER_MODE_CONTRACT)
        try:
            append_audit_event(
                "assistant.leader_mode_active",
                actor="auto",
                scope=scope,
                detail={"session_id": str(session_id or ""), "contract_source": contract_info.get("source", "")},
            )
        except Exception as exc:
            logger.warning("[WorkbenchContract] 写入指挥模式审计日志失败: %s", exc)
    if delegate_mode:
        parts.append(SUBAGENT_DELEGATE_CONTRACT)
        try:
            append_audit_event(
                "assistant.auto_delegate_active",
                actor="auto",
                scope=scope,
                detail={"session_id": str(session_id or "")},
            )
        except Exception as exc:
            logger.warning("[WorkbenchContract] 写入子代理委派审计日志失败: %s", exc)

    injected_block = "\n\n".join(parts)
    copied = [dict(m) if isinstance(m, dict) else m for m in messages]

    for msg in copied:
        if isinstance(msg, dict) and msg.get("role") == "system":
            existing = str(msg.get("content") or "")
            if CONTRACT_MARKER in existing:
                extra: list[str] = []
                if leader_mode and LEADER_CONTRACT_MARKER not in existing:
                    extra.append(LEADER_MODE_CONTRACT)
                if delegate_mode and DELEGATE_CONTRACT_MARKER not in existing:
                    extra.append(SUBAGENT_DELEGATE_CONTRACT)
                if extra:
                    msg["content"] = existing + "\n\n" + "\n\n".join(extra)
                return copied
            msg["content"] = f"{injected_block}\n\n{existing}" if existing else injected_block
            return copied

    copied.insert(0, {"role": "system", "content": injected_block})
    return copied
