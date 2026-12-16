"""DSH 权限档位、工具面白名单与能力闸门。

从 dsh_bridge 巨石中剥离的能力闸门核心模块，包含：
- NATIVE_TOOL_PROVIDERS / ACCESS_MODE_ALLOWS: 原生提供方清单与档位映射
- resolve_access_mode / _load_policy_for_tier: 权限档解析与工作区围栏
- _tool_face_path / _load_tool_face: 工具面契约加载
- _check_tool_whitelist: ① 工具面白名单核验
- _check_permission_gate: ② 权限档位与确认门核验
- _check_domain_endpoints: ③ 领域工具端点核验
- _check_credentials_routes: ④ 凭据注入与路由生成核验
- assess_assistant_capabilities: 四项能力全量评估
- assistant_capability_gap: 未接通能力裁决
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from app.core import paths as lzh_paths
from app.core.dsh.protocols import (
    DEFAULT_PROFILE,
    KERNEL_SANDBOX_FOR_ACCESS_MODE,
    DshCapability,
)

logger = logging.getLogger(__name__)

_UNQUOTE = "'" + '"'

NATIVE_TOOL_PROVIDERS: tuple[str, ...] = (
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-fs",
    "tool-fs-search",
    "tool-skill",
    "tool-todo",
    "tool-goal",
    "tool-web",
    "tool-subagent-control",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-agent-team",
    "tool-workflow",
    "plan-mode",
    "mcp-resources",
    "tool-ask-user",
    "tool-schedule",
    "tool-present",
)

NATIVE_ALLOWED_READ_ONLY = frozenset({
    "tool-fs-search",
    "tool-skill",
    "tool-todo",
    "tool-web",
    "tool-ask-user",
})

NATIVE_ALLOWED_WORKSPACE = NATIVE_ALLOWED_READ_ONLY | frozenset({
    "tool-fs",
    "tool-jobs",
    "tool-goal",
    "plan-mode",
    "tool-subagent-control",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-agent-team",
    "tool-workflow",
    "tool-bash",
    "tool-pwsh",
    "tool-schedule",
    "tool-present",
})

NATIVE_ALLOWED_FULL = frozenset(NATIVE_TOOL_PROVIDERS)

ACCESS_MODE_ALLOWS: dict[str, frozenset[str]] = {
    "read_only": NATIVE_ALLOWED_READ_ONLY,
    "workspace_write": NATIVE_ALLOWED_WORKSPACE,
    "auto": NATIVE_ALLOWED_WORKSPACE,
    "full": NATIVE_ALLOWED_FULL,
}

SHELL_TOOL_PROVIDERS = frozenset({"tool-bash", "tool-pwsh"})
WRITE_FACE_ALLOWED_ACCESS_MODES = frozenset({"workspace_write", "auto", "full"})
READ_ONLY_TIERS = frozenset({"incubation"})

TOOL_FACE_PLUGIN = "@lzh/lzh-plugin"
TOOL_FACE_FILE_ENV = "LZH_TOOL_FACE_FILE"
TOOL_FACE_RELATIVE = ("dsh", "lzh-plugin", "tool-face.json")

ACCESS_MODE_LABELS: dict[str, str] = {
    "read_only": "仅可查看",
    "workspace_write": "工作区内修改",
    "auto": "自动执行",
    "full": "完全权限",
}

_FALLBACK_ACCESS_MODE_BY_TIER: dict[str, str] = {
    "global": "full",
    "incubation": "workspace_write",
    "creative": "workspace_write",
}

RESIDENT_SANDBOX_FOR_ACCESS_MODE: dict[str, str] = {
    "read_only": "read-only",
    "workspace_write": "workspace-write",
    "auto": "danger-full-access",
    "full": "danger-full-access",
}
_SANDBOX_STRICTNESS: dict[str, int] = {
    "read-only": 0,
    "workspace-write": 1,
    "danger-full-access": 2,
}
RESIDENT_PROFILE = DEFAULT_PROFILE

RUNTIME_WRITE_FACE_PROBE: object | None = None

KERNEL_SANDBOX_ENV = "LZH_DSH_KERNEL_SANDBOX"
KERNEL_SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")
ASSISTANT_PERMISSION_MODE = "workspace-write"


def resident_sandbox_mode(access_mode: str | None = None) -> str:
    """本会话的内核沙箱档（P-13 的 permission.sandbox）。"""
    mode = (access_mode or "").strip().lower()
    wanted = RESIDENT_SANDBOX_FOR_ACCESS_MODE.get(mode, ASSISTANT_PERMISSION_MODE)
    explicit = (os.environ.get(KERNEL_SANDBOX_ENV) or "").strip().lower()
    if explicit in KERNEL_SANDBOX_MODES:
        if _SANDBOX_STRICTNESS[explicit] < _SANDBOX_STRICTNESS[wanted]:
            return explicit
    return wanted


def default_dsh_home() -> Path:
    return lzh_paths.dsh_home_dir()


def _dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME") or default_dsh_home())


def _profile_dir(profile_name: str) -> Path:
    return _dsh_home() / "profiles" / profile_name


def _profile_name(profile: str | None = None, access_mode: str | None = None) -> str:
    explicit = profile or os.environ.get("DSH_PROFILE")
    if explicit:
        return explicit
    mode = (access_mode or "").strip().lower()
    if mode:
        try:
            from app.core import dsh_profile

            picked = dsh_profile.profile_for_access_mode(mode)
            if picked:
                return picked
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[dsh] 档位 %s → profile 解析失败（%s），回落 %s",
                mode,
                type(exc).__name__,
                DEFAULT_PROFILE,
            )
    return DEFAULT_PROFILE


def access_mode_label(mode: str) -> str:
    return ACCESS_MODE_LABELS.get(mode, mode or "未知档位")


def _fallback_access_mode(tier_name: str) -> str:
    return _FALLBACK_ACCESS_MODE_BY_TIER.get(
        (tier_name or "global").strip().lower() or "global", "full"
    )


def _load_policy_for_tier(tier_name: str) -> tuple[dict, bool, str]:
    mod = sys.modules.get("app.core.dsh_bridge")
    hook = getattr(mod, "_load_policy_for_tier", None) if mod else None
    if hook and hook is not _load_policy_for_tier:
        return hook(tier_name)

    from app.core.agent_runtime import _load_runtime_policy, agent_policy_storage_key
    from app.core.agent_tier import AgentTier

    tier = AgentTier.parse(tier_name)
    policy, loaded = _load_runtime_policy(tier)
    return policy, loaded, f"settings 表 {agent_policy_storage_key(tier)}"


def resolve_access_mode(tier: str | None = None) -> tuple[str, str]:
    name = (tier or "global").strip().lower() or "global"
    try:
        from app.core import agent_access_mode as _am
    except Exception as exc:  # noqa: BLE001
        fallback = _fallback_access_mode(name)
        return fallback, (
            f"读不到权限档模块（{type(exc).__name__}）⇒ 按本档内置默认 {fallback}"
        )
    try:
        mod = sys.modules.get("app.core.dsh_bridge")
        loader = getattr(mod, "_load_policy_for_tier", _load_policy_for_tier) if mod else _load_policy_for_tier
        policy, loaded, source = loader(name)
    except Exception as exc:  # noqa: BLE001
        fallback = _am.default_access_mode_for_tier(name)
        return fallback, (
            f"读不到 {name} 档策略（{type(exc).__name__}）⇒ 按本档内置默认 {fallback}"
        )
    raw = (policy or {}).get(_am.POLICY_ACCESS_MODE)
    mode = _am.access_mode_from_policy(policy, name)
    if _am.is_valid_access_mode(raw):
        where = f"{source}（{'DB 行' if loaded else '无 DB 行 ⇒ 内置默认'}：{mode}）"
    else:
        where = (
            f"{source}（没有合法的 access_mode={raw!r} ⇒ 按本档内置默认 "
            f"{_am.default_access_mode_for_tier(name)}，不是 full）"
        )
    return mode, where


def _access_mode_for_gate(tier: str | None, access_mode: str | None) -> tuple[str, str]:
    if access_mode:
        return (str(access_mode).strip().lower(), "服务端显式给定（不是请求体）")
    return resolve_access_mode(tier)


def _workspace_root_for_tier(tier: str | None) -> tuple[str, str]:
    name = (tier or "global").strip().lower() or "global"
    try:
        from app.core import agent_access_mode as _am

        mod = sys.modules.get("app.core.dsh_bridge")
        loader = getattr(mod, "_load_policy_for_tier", _load_policy_for_tier) if mod else _load_policy_for_tier
        policy, _loaded, _source = loader(name)
    except Exception as exc:  # noqa: BLE001
        return "", f"读不到 {name} 档工作区目录（{type(exc).__name__}）"
    root = _am.resolve_workspace_root((policy or {}).get(_am.POLICY_WORKSPACE_ROOT)) or ""
    return root, "" if root else "workspace_root 为空（未设置工作区目录）"


def _registered_write_tool_names() -> tuple[frozenset[str], str]:
    try:
        from app.core.assistant_tool_loop import ASSISTANT_WRITE_TOOL_NAMES

        return frozenset(ASSISTANT_WRITE_TOOL_NAMES), ""
    except Exception as exc:  # noqa: BLE001
        return frozenset(), f"读不到梨侧在册写工具表（{type(exc).__name__}）"


def _probe_runtime_write_face(
    names: frozenset[str], *, access_mode: str, workspace_root: str | None = None,
) -> tuple[frozenset[str], str]:
    try:
        from app.core import agent_access_mode as _am
    except Exception as exc:  # noqa: BLE001
        return frozenset(names), f"读不到权限档模块（{type(exc).__name__}）"
    reachable: set[str] = set()
    for name in sorted(names):
        try:
            allowed, _why = _am.access_mode_allows(access_mode, "WRITE", name, workspace_root)
        except Exception as exc:  # noqa: BLE001
            return frozenset(names), f"权限裁决调用失败（{type(exc).__name__}）"
        if allowed:
            reachable.add(name)
    return frozenset(reachable), ""


def _runtime_write_face(
    declared_write, *, access_mode: str, workspace_root: str | None = None,
) -> tuple[frozenset[str], str]:
    names = frozenset(str(n).strip() for n in (declared_write or []) if str(n).strip())
    if not names:
        return frozenset(), ""
    mod = sys.modules.get("app.core.dsh_bridge")
    bridge_probe = getattr(mod, "RUNTIME_WRITE_FACE_PROBE", None) if mod else None
    probe = bridge_probe or RUNTIME_WRITE_FACE_PROBE or _probe_runtime_write_face
    return probe(names, access_mode=access_mode, workspace_root=workspace_root)


def _write_face_text(declared: list[str], runtime: frozenset[str], mode: str) -> str:
    if runtime:
        return (
            f"本档运行时写面 {len(runtime)} 个（{', '.join(sorted(runtime))}）："
            "本档允许，执行前仍逐条回梨侧门禁"
        )
    if declared:
        return (
            f"写面为空（运行时实测：契约声明 {len(declared)} 个写工具"
            f"（{', '.join(declared)}），本档「{access_mode_label(mode)}」逐条被权限层拒 ⇒ 一个都调不动）"
        )
    return "写面为空"


def _read_profile_patch(profile_name: str) -> tuple[str, str]:
    path = _profile_dir(profile_name) / "cordis.patch.yml"
    if not path.is_file():
        return "", f"profile 配置不存在：{path}"
    try:
        return path.read_bytes().decode("utf-8", errors="replace"), ""
    except OSError as exc:
        return "", f"读取 profile 配置失败（{type(exc).__name__}）：{path}"


def _parse_patch_entries(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            current = {}
            entries.append(current)
            key, _, value = stripped[2:].partition(":")
            current[key.strip()] = value.strip()
            continue
        if current is not None and ":" in stripped:
            key, _, value = stripped.partition(":")
            current.setdefault(key.strip(), value.strip())
    return entries


def _tool_face_path() -> Path:
    override = os.environ.get(TOOL_FACE_FILE_ENV)
    if override:
        return Path(override)
    primary = lzh_paths.REPO_ROOT.joinpath(*TOOL_FACE_RELATIVE)
    if primary.is_file():
        return primary
    # PyInstaller 打包运行态兜底：依次查找 _MEIPASS 与可执行文件同级 _internal
    import sys as _sys
    meipass = getattr(_sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass).joinpath(*TOOL_FACE_RELATIVE)
        if cand.is_file():
            return cand
    if getattr(_sys, "frozen", False):
        exe_cand = Path(_sys.executable).resolve().parent.joinpath("_internal", *TOOL_FACE_RELATIVE)
        if exe_cand.is_file():
            return exe_cand
    return primary


def _load_tool_face() -> tuple[dict | None, str]:
    path = _tool_face_path()
    try:
        face = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"工具面契约不可读（{type(exc).__name__}）：{path}"
    if not isinstance(face, dict):
        return None, f"工具面契约结构异常（顶层不是对象）：{path}"
    tools = face.get("tools")
    if not isinstance(tools, list) or not tools:
        return None, f"工具面契约没有声明任何工具：{path}"
    for item in tools:
        if not isinstance(item, dict) or not str(item.get("domain") or "").strip():
            return None, f"工具面条目缺 domain 字段：{path}"
    return face, ""


def _face_domain_tools(face: dict) -> list[str]:
    return [str(item.get("domain") or "").strip() for item in face.get("tools") or []]


def _profile_attaches_our_face(profile_name: str) -> tuple[bool, str]:
    pkg_path = _profile_dir(profile_name) / "package.json"
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        data = None
        pkg_why = f"读不到 {pkg_path}（{type(exc).__name__}）"
    else:
        pkg_why = ""
    if isinstance(data, dict):
        profile_block = (data.get("dsh") or {}).get("profile") or {}
        bundles = profile_block.get("bundles") or []
        if TOOL_FACE_PLUGIN in [str(item).strip() for item in bundles]:
            return True, f"由 profile 的 bundles 挂载（{pkg_path}）"

    text, why = _read_profile_patch(profile_name)
    if not text:
        return False, pkg_why or why or "profile 未声明工具面提供方"
    for entry in _parse_patch_entries(text):
        if str(entry.get("name") or "").strip().strip("'\"") != TOOL_FACE_PLUGIN:
            continue
        if str(entry.get("disabled") or "").strip().lower() in ("true", "yes", "1"):
            return False, f"patch 里我们的工具面提供方被 disabled（{TOOL_FACE_PLUGIN}）"
        return True, "由 cordis.patch.yml 插入"
    return False, pkg_why or f"profile 未挂 {TOOL_FACE_PLUGIN}"


def _gate_profile_for_tier(tier: str | None) -> str:
    name = (tier or "global").strip().lower()
    try:
        from app.api.agent import PROFILE_TIERS
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[dsh] 读不到 profile→档位映射（%s），内核门禁身份用插件默认值",
            type(exc).__name__,
        )
        return ""
    for profile, tier_name in PROFILE_TIERS.items():
        if str(tier_name or "").strip().lower() == name:
            return str(profile)
    return ""


def _profile_tool_surface(profile_name: str) -> tuple[frozenset[str], frozenset[str], str]:
    text, why = _read_profile_patch(profile_name)
    if not text:
        return frozenset(), frozenset(), why
    enabled: set[str] = set()
    disabled: set[str] = set()
    for entry in _parse_patch_entries(text):
        pid = str(entry.get("id") or "").strip()
        if not pid or not (pid.startswith("tool-") or pid in ("plan-mode", "mcp-resources")):
            continue
        if str(entry.get("disabled") or "").strip().lower() in ("true", "yes", "1"):
            disabled.add(pid)
        else:
            enabled.add(pid)
    return frozenset(enabled), frozenset(disabled), ""


def _profile_default_model(profile_name: str) -> tuple[str, str, str]:
    mod = sys.modules.get("app.core.dsh_bridge")
    hook = getattr(mod, "_profile_default_model", None) if mod else None
    if hook and hook is not _profile_default_model:
        return hook(profile_name)

    text, why = _read_profile_patch(profile_name)
    if not text:
        return "", "", why
    for entry in _parse_patch_entries(text):
        if str(entry.get("id") or "").strip() == "agent-default-model":
            return (
                str(entry.get("provider") or "").strip().strip(_UNQUOTE),
                str(entry.get("model") or "").strip().strip(_UNQUOTE),
                "",
            )
    return "", "", "profile 未声明 agent-default-model"


def _assistant_tool_face(tier: str | None) -> tuple[list[str], list[str], str]:
    name = (tier or "global").strip().lower()
    try:
        from app.core.assistant_tool_loop import (
            ASSISTANT_TOOL_NAMES,
            ASSISTANT_WRITE_TOOL_NAMES,
        )
    except Exception as exc:  # noqa: BLE001
        return [], [], f"无法导入对话白名单（{type(exc).__name__}）"
    if name in READ_ONLY_TIERS:
        try:
            from app.core.incubate_tool_subset import INCUBATE_READONLY_TOOL_NAMES

            return (
                list(INCUBATE_READONLY_TOOL_NAMES),
                [],
                "只读档：孵化只读白名单，写面空集",
            )
        except Exception as exc:  # noqa: BLE001
            return [], [], f"无法导入孵化只读白名单（{type(exc).__name__}）"
    return (
        list(ASSISTANT_TOOL_NAMES),
        list(ASSISTANT_WRITE_TOOL_NAMES),
        "全局档：对话白名单（读 + 写/需确认）",
    )


def _check_tool_whitelist(
    profile_name: str,
    tier: str | None,
    *,
    access_mode: str | None = None,
    resident: bool = False,
) -> DshCapability:
    label = "① 工具面白名单"
    mode, mode_why = _access_mode_for_gate(tier, access_mode)
    allowed = ACCESS_MODE_ALLOWS.get(mode)
    if allowed is None:
        return DshCapability(
            "tool_whitelist", label, False,
            f"未知权限档 {mode!r}（档位来自：{mode_why}）⇒ 拒绝猜，按未接通处理",
        )
    read_names, write_names, _face_why = _assistant_tool_face(tier)
    enabled, disabled, why = _profile_tool_surface(profile_name)
    if why:
        return DshCapability("tool_whitelist", label, False, f"读不到 profile 工具面：{why}")
    out_of_scope = sorted(enabled - allowed)
    resident_note = ""
    if out_of_scope and not resident:
        return DshCapability(
            "tool_whitelist",
            label,
            False,
            f"权限档「{access_mode_label(mode)}」（{mode}，来自：{mode_why}）不放行这些 DSH 原生"
            f"工具提供方：{', '.join(out_of_scope)}；本档允许 {len(allowed)} 个"
            f"（{', '.join(sorted(allowed))}）⇒ 越出本档权限",
        )
    if out_of_scope:
        want = RESIDENT_SANDBOX_FOR_ACCESS_MODE.get(mode)
        if want is None:
            return DshCapability(
                "tool_whitelist", label, False,
                f"未知权限档 {mode!r}（档位来自：{mode_why}）⇒ 拒绝猜，按未接通处理",
            )
        got = resident_sandbox_mode(mode)
        if _SANDBOX_STRICTNESS[got] > _SANDBOX_STRICTNESS[want]:
            return DshCapability(
                "tool_whitelist", label, False,
                f"本档会话级沙箱被放宽到 {got}（应为 {want} 或更严）⇒ 窄档的窄没有兜底，按未接通处理",
            )
        resident_note = (
            f"工具面是进程级（常驻内核一份 profile 服务所有会话）：挂 {len(enabled)} 个原生提供方，"
            f"其中 {len(out_of_scope)} 个越出本档静态允许集（{', '.join(out_of_scope)}）；"
            f"本档的窄由内核**会话级**沙箱兜住 —— 每轮随请求下发 sandbox={got}，"
            "read-only 下内核 fs-sandbox 对每次写直接 FS_SANDBOX_DENIED，"
            "且每次调用仍先回梨侧门禁（P-05/T-443：门禁拿得到真实参数）"
        )
    shell = sorted(enabled & SHELL_TOOL_PROVIDERS)
    if shell and mode != "full":
        root, root_why = _workspace_root_for_tier(tier)
        if not root:
            return DshCapability(
                "tool_whitelist",
                label,
                False,
                f"权限档「{access_mode_label(mode)}」启用了 {', '.join(shell)}，但{root_why}"
                "⇒ 裸终端可跑工作区之外，本档不放行（先设置工作区目录，或把权限档调到完全权限）",
            )

    face, face_err = _load_tool_face()
    if face is None:
        return DshCapability(
            "tool_whitelist",
            label,
            False,
            f"工具面没挂上：原生工具提供方 {len(enabled)} 个已开（本档允许），"
            f"而我们的工具面契约拿不到（{face_err}）⇒ 内核侧领域工具全丢",
        )
    attached, attach_why = _profile_attaches_our_face(profile_name)
    if not attached:
        return DshCapability(
            "tool_whitelist",
            label,
            False,
            f"工具面没挂上：原生工具提供方 {len(enabled)} 个已开（本档允许），"
            f"而我们的工具面提供方没挂上（{attach_why}）⇒ 模型零工具",
        )
    exposed = _face_domain_tools(face)
    face_items = [item for item in (face.get("tools") or []) if isinstance(item, dict)]
    read_face = [
        str(item.get("domain") or "").strip()
        for item in face_items
        if str(item.get("mode") or "read").strip() != "write"
    ]
    declared_write = [
        str(item.get("domain") or "").strip()
        for item in face_items
        if str(item.get("mode") or "").strip() == "write"
    ]
    write_face = [str(item).strip() for item in (face.get("write_tools") or []) if str(item).strip()]
    try:
        from app.api.agent import DOMAIN_READ_TOOLS, DOMAIN_WRITE_TOOLS

        registered_read = set(DOMAIN_READ_TOOLS)
        registered_write = set(DOMAIN_WRITE_TOOLS)
    except Exception as exc:  # noqa: BLE001
        return DshCapability(
            "tool_whitelist",
            label,
            False,
            f"读不到梨侧在册领域工具表（{type(exc).__name__}）：无法核对工具面，按未接通处理",
        )
    unknown = [name for name in read_face if name not in registered_read]
    if unknown:
        return DshCapability(
            "tool_whitelist", label, False,
            f"工具面只读区里有不在册的领域工具 {', '.join(unknown)} ⇒ 越界",
        )
    two_faced = [name for name in read_face if name in registered_write]
    if two_faced:
        return DshCapability(
            "tool_whitelist", label, False,
            f"工具面把梨侧在册写工具当只读工具暴露 {', '.join(two_faced)} ⇒ 读/写两套判定打架",
        )
    unknown_write = [name for name in declared_write if name not in registered_write]
    if unknown_write:
        return DshCapability(
            "tool_whitelist", label, False,
            f"工具面写区里有不在册的写工具 {', '.join(unknown_write)} ⇒ 越界",
        )
    if set(write_face) != set(declared_write):
        only_contract = sorted(set(write_face) - set(declared_write))
        only_face = sorted(set(declared_write) - set(write_face))
        return DshCapability(
            "tool_whitelist", label, False,
            "工具面契约 write_tools 与工具面里 mode=write 的条目不一致"
            f"（只在 write_tools：{only_contract or '无'}；只在工具面：{only_face or '无'}）⇒ 写面两套",
        )
    runtime_write, probe_why = _runtime_write_face(write_face, access_mode=mode)
    if probe_why:
        return DshCapability(
            "tool_whitelist", label, False,
            f"无法按运行时核对本档写面（{probe_why}）⇒ 不假装写面为空，按未通过处理",
        )
    if runtime_write and mode not in WRITE_FACE_ALLOWED_ACCESS_MODES:
        return DshCapability(
            "tool_whitelist",
            label,
            False,
            f"权限档「{access_mode_label(mode)}」只允许查看：本档写面非空 —— "
            f"{', '.join(sorted(runtime_write))} 在权限层是放行的（这一档不许写；"
            "把权限档调到「工作区内修改」或「完全权限」才允许写）",
        )
    if write_face:
        known_write, write_why = _registered_write_tool_names()
        if write_why:
            return DshCapability("tool_whitelist", label, False, write_why + " ⇒ 无法核对写面")
        unregistered = [name for name in write_face if name not in known_write]
        if unregistered:
            return DshCapability(
                "tool_whitelist", label, False,
                f"工具面写面里有不在册的写工具 {', '.join(unregistered)} ⇒ 越界",
            )

    native_note = (
        f"profile 里启用 {len(enabled)} 个原生提供方（{', '.join(sorted(enabled))}），"
        "逐个都在本档允许集内"
        if enabled and not out_of_scope
        else resident_note
        if enabled
        else f"profile 里启用的原生提供方 0 个（{len(disabled)} 个关闭）"
    )
    write_note = _write_face_text(write_face, runtime_write, mode)
    return DshCapability(
        "tool_whitelist",
        label,
        True,
        f"按档位放行：权限档「{access_mode_label(mode)}」（{mode}，来自：{mode_why}）；"
        f"{native_note}；工具面来自我们的桥插件：{len(exposed)} 条（"
        f"{len(read_face)} 只读 + {len(write_face)} 写）—— 只读部分（{'、'.join(read_face)}）"
        f"逐条都在梨侧在册只读表里；{write_note}。"
        f"本档白名单 {len(read_names)} 读 / {len(write_names)} 写（差额按档判定，不再一律禁止）",
    )


def _check_permission_gate(
    profile_name: str, tier: str | None, *, access_mode: str | None = None
) -> DshCapability:
    label = "② 权限档位与确认门"
    mode, mode_why = _access_mode_for_gate(tier, access_mode)
    _, write_names, _ = _assistant_tool_face(tier)
    face, face_err = _load_tool_face()
    attached, _attach_why = _profile_attaches_our_face(profile_name) if face is not None else (False, "")
    if face is not None and attached:
        gate = face.get("gate") or {}
        endpoint = str(gate.get("endpoint") or "").strip()
        write_face = [str(item).strip() for item in (face.get("write_tools") or []) if str(item).strip()]
        if not endpoint or gate.get("fail_closed") is not True:
            return DshCapability(
                "permission_gate",
                label,
                False,
                f"工具面契约没有声明门禁端点或不是 fail-closed（endpoint={endpoint!r}，"
                f"fail_closed={gate.get('fail_closed')!r}）⇒ 无法证明调用前会回门禁",
            )
        runtime_write, probe_why = _runtime_write_face(write_face, access_mode=mode)
        if probe_why:
            return DshCapability(
                "permission_gate", label, False,
                f"无法按运行时核对本档写面（{probe_why}）⇒ 不假装写面为空，按未通过处理",
            )
        if runtime_write and mode not in WRITE_FACE_ALLOWED_ACCESS_MODES:
            return DshCapability(
                "permission_gate",
                label,
                False,
                f"权限档「{access_mode_label(mode)}」只允许查看：本档写面非空 —— "
                f"{', '.join(sorted(runtime_write))} 在权限层是放行的（这一档不许写；"
                "要写请把权限档调到「工作区内修改」或「完全权限」）",
            )
        tier_name = (tier or "global").strip().lower()
        if write_face:
            write_note = (
                f"本档写面 {len(write_face)} 个（{', '.join(write_face)}）已允许进内核：每条 execute 仍先回"
                f"POST {endpoint}（fail-closed），内核侧确认回调由 T-142 落地"
            )
        elif write_names:
            write_note = f"本档写面为空（运行时实测）：契约未声明写工具，白名单里的 {len(write_names)} 个写工具一个都没进内核"
        else:
            write_note = "本档写面为空（运行时实测）：白名单里也没有写工具"
        return DshCapability(
            "permission_gate",
            label,
            True,
            f"工具面 {len(face['tools'])} 条只读领域工具，每条的 execute 第一步是 "
            f"POST {endpoint}（fail-closed：门禁不可达/不可解析一律当拒绝，拒绝即零副作用）；"
            f"门禁在梨侧按 profile→档位（本次档位 {tier_name}）+ 用户权限档「{access_mode_label(mode)}」"
            f"（{mode}，来自：{mode_why}）+ 工作区围栏裁决，审计同事务落库。{write_note}",
        )
    if not write_names:
        return DshCapability(
            "permission_gate",
            label,
            True,
            "本档写面 = 空集（只读档），没有需要确认的工具 ⇒ 不存在「无确认执行危险工具」",
        )
    return DshCapability(
        "permission_gate",
        label,
        False,
        f"本档写面 {len(write_names)} 个工具（含 terminal / save_chapter_content / file_write）"
        "全部走梨侧确认门（api/ai.py 的 tool_confirm 一次性凭据 + agent_permission.authorize_tool，"
        "执行前还要过工作区围栏）；该 profile 没有挂上我们的工具面"
        f"（{face_err or '未挂 @lzh/lzh-plugin'}）⇒ 内核执行前不回调梨侧任何门禁，"
        "切过去这些工具要么整块消失、要么无门禁执行，两种都不是「确认门仍然生效」",
    )


def _check_domain_endpoints(
    profile_name: str,
    tier: str | None,
    *,
    access_mode: str | None = None,
    resident: bool = False,
) -> DshCapability:
    label = "③ 领域工具端点"
    mode, mode_why = _access_mode_for_gate(tier, access_mode)
    allowed = ACCESS_MODE_ALLOWS.get(mode)
    if allowed is None:
        return DshCapability(
            "domain_endpoints", label, False,
            f"未知权限档 {mode!r}（档位来自：{mode_why}）⇒ 拒绝猜，按未接通处理",
        )
    read_names, write_names, _ = _assistant_tool_face(tier)
    enabled, _, why = _profile_tool_surface(profile_name)
    if why:
        return DshCapability("domain_endpoints", label, False, f"读不到 profile 工具面：{why}")
    reachable = sorted(enabled & {"tool-web", "mcp-resources"})
    out_of_scope = [pid for pid in reachable if pid not in allowed]
    if out_of_scope and not resident:
        return DshCapability(
            "domain_endpoints",
            label,
            False,
            f"权限档「{access_mode_label(mode)}」不放行 {', '.join(out_of_scope)}："
            "tool-web 是只读联网（三档都允许），mcp-resources 含 mcp_call_tool 这类系统级调用，"
            "要放开请把权限档调到「完全权限」",
        )
    if out_of_scope:
        resident_scope_note = (
            f"；{', '.join(out_of_scope)} 这一档静态允许集不含，但常驻内核的工具面是进程级的，"
            "它们挂着而每条调用都先回梨侧门禁（P-05/T-443 拿得到真实参数），"
            f"本档门禁按「{access_mode_label(mode)}」逐条拒绝 ⇒ 挂着也调不动"
        )
    else:
        resident_scope_note = ""
    face, face_err = _load_tool_face()
    attached, attach_why = _profile_attaches_our_face(profile_name) if face is not None else (False, "")
    if face is not None and attached:
        endpoint = str(face.get("tools_endpoint") or "").strip()
        native_note = (
            (f"；本档另允许内核自带提供方 {', '.join(reachable)}（按档位放行，不是旁路）"
             if reachable
             else "；本档没有启用内核自带联网/MCP 提供方（按档位判定，不是被禁止）")
            + resident_scope_note
        )
        return DshCapability(
            "domain_endpoints",
            label,
            True,
            f"工具面 {len(face['tools'])} 条逐条转发到梨侧 {endpoint}/{{domain}}（本机回环，"
            f"经 {attach_why} 注册进内核）；执行顺序 = 门禁 → 工作区围栏 → 入参校验 → 真库查询 → 审计，"
            f"权限档「{access_mode_label(mode)}」（{mode}，来自：{mode_why}）{native_note}",
        )
    return DshCapability(
        "domain_endpoints",
        label,
        False,
        f"本档白名单 {len(read_names)} 读 / {len(write_names)} 写全部由梨侧注册表的领域端点提供；"
        f"该 profile 既没启用可发起这些调用的提供方（tool-web / mcp-resources 均关闭），"
        f"也没挂上我们的工具面（{face_err or attach_why}）⇒ 内核子进程够不到这些端点",
    )


def _check_credentials_routes(
    profile_name: str, tier: str | None = None, *, access_mode: str | None = None
) -> DshCapability:
    mod = sys.modules.get("app.core.dsh_bridge")
    if mod:
        bridge = mod
    else:
        try:
            from app.core import dsh_bridge as bridge
        except Exception:
            bridge = sys.modules.get("app.core.dsh")

    label = "④ 凭据注入与路由生成"
    mode, mode_why = _access_mode_for_gate(tier, access_mode)
    try:
        model_cfg_fn = getattr(bridge, "_model_config_path", lzh_paths.model_config_path)
        cfg = json.loads(model_cfg_fn().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return DshCapability(
            "credentials_routes", label, False, f"模型配置不可读（{type(exc).__name__}）"
        )
    picker = getattr(bridge, "_pick_model", None)
    picked = picker(cfg) if picker else {}
    picked_provider = str(picked.get("provider") or "").strip().lower()
    picked_model = str(picked.get("modelId") or picked.get("id") or "").strip()

    probe_env: dict[str, str] = dict(os.environ)
    # 先对齐路由段，再注入凭据（与 _build_env 同一顺序）。
    # 反过来会出现死锁：profile 里旧受管路由指向一个已经没有密钥的 provider，
    # 凭据注入先失败并提前 return，路由同步永远没机会把受管段改回当前选中模型，
    # 于是明明模型配置正确也一直报「④ 凭据注入与路由生成 未接通」。
    syncer = getattr(bridge, "_sync_profile_routes", None)
    routes_ok, routes_why = syncer(profile_name) if syncer else (True, "")
    if not routes_ok:
        return DshCapability("credentials_routes", label, False, f"路由同步失败：{routes_why}")
    injector = getattr(bridge, "_inject_provider_key", None)
    inject_ok, inject_why = injector(probe_env, profile=profile_name) if injector else (True, "")
    if not inject_ok:
        return DshCapability("credentials_routes", label, False, f"凭据注入失败：{inject_why}")

    default_provider, default_model, model_why = _profile_default_model(profile_name)
    if model_why:
        return DshCapability("credentials_routes", label, False, f"读不到默认模型：{model_why}")
    if (picked_provider, picked_model) != (default_provider.strip().lower(), default_model.strip()):
        return DshCapability(
            "credentials_routes",
            label,
            False,
            f"模型管理里选的是 {picked_provider}/{picked_model}，该 profile 的受管路由是 "
            f"{default_provider}/{default_model}（路由同步结果：{routes_why}）"
            f"⇒ 切过去内核用的是**另一个**模型（凭据注入本身是成功的：{inject_why}）",
        )
    tier_note = ""
    try:
        from app.core import dsh_profile as _prof

        tier_profile = _prof.profile_for_access_mode(mode)
        if tier_profile:
            tier_note = (
                f"；权限档「{access_mode_label(mode)}」（{mode}，来自：{mode_why}）"
                f"→ 本档 profile {tier_profile}（本次检查的 profile 是 {profile_name}）"
            )
    except Exception as exc:  # noqa: BLE001
        tier_note = f"；档位→profile 说明不可得（{type(exc).__name__}）"
    return DshCapability(
        "credentials_routes", label, True, f"{inject_why}；{routes_why}{tier_note}"
    )


def _ensure_profile_ready(profile_name: str) -> None:
    """能力闸门前置自愈：按档 profile 缺失/路径失效时按仓库模板幂等落盘。

    只处理 TIER_TEMPLATES 里的三份（人工维护的 profile 一个字节都不动）。
    失败不拦闸门本身，由后续检查如实给出原因；成功且已是最新时零写入。
    """
    try:
        from app.core import dsh_profile

        if not dsh_profile.is_tier_profile(profile_name):
            return
        ok, why = dsh_profile.materialize_tier_profile(profile_name, dsh_home=_dsh_home())
        if not ok:
            logger.warning("[dsh] 能力闸门前置落盘 %s 未完成：%s", profile_name, why)
    except Exception as exc:  # noqa: BLE001 - 自愈是旁路，不能反噬闸门判定
        logger.warning("[dsh] 能力闸门前置落盘异常（%s）：%s", type(exc).__name__, exc)


def assess_assistant_capabilities(
    *,
    tier: str | None = "global",
    profile: str | None = None,
    access_mode: str | None = None,
    resident: bool = False,
) -> tuple[DshCapability, ...]:
    mode, _mode_why = _access_mode_for_gate(tier, access_mode)
    name = (
        str(profile or os.environ.get("DSH_PROFILE") or RESIDENT_PROFILE).strip()
        if resident
        else _profile_name(profile, mode)
    )
    mod = sys.modules.get("app.core.dsh_bridge")
    bridge = mod if mod else sys.modules.get("app.core.dsh")
    # 能力闸门前置自愈：按档 profile 缺失或仍指向旧机器路径时，先按仓库模板幂等落盘。
    # 原先是「闸门先判 → 通过后才 materialize」，导致 profile 文件缺失 / 迁移后路径失效时
    # 永远卡在①工具面白名单「profile 配置不存在」，自动落盘逻辑根本没机会执行。
    _ensure_profile_ready(name)
    check_wl = getattr(bridge, "_check_tool_whitelist", _check_tool_whitelist)
    check_pg = getattr(bridge, "_check_permission_gate", _check_permission_gate)
    check_de = getattr(bridge, "_check_domain_endpoints", _check_domain_endpoints)
    check_cr = getattr(bridge, "_check_credentials_routes", _check_credentials_routes)

    checks = (
        ("tool_whitelist", "① 工具面白名单",
         lambda: check_wl(name, tier, access_mode=mode, resident=resident)),
        ("permission_gate", "② 权限档位与确认门", lambda: check_pg(name, tier, access_mode=mode)),
        ("domain_endpoints", "③ 领域工具端点",
         lambda: check_de(name, tier, access_mode=mode, resident=resident)),
        ("credentials_routes", "④ 凭据注入与路由生成", lambda: check_cr(name, tier, access_mode=mode)),
    )
    results: list[DshCapability] = []
    for key, label, fn in checks:
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001
            results.append(
                DshCapability(key, label, False, f"检查异常（{type(exc).__name__}）")
            )
    return tuple(results)


def assistant_capability_gap(
    capabilities: tuple[DshCapability, ...],
) -> DshCapability | None:
    for cap in capabilities:
        if not cap.ok:
            return cap
    return None
