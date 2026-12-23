"""统一插件管理器：安装 / 启停 / 卸载 + 多形态能力适配。

设计目标（用户 2026-10-19 需求）：
- 插件页对标 DeepSeek Harness：npm 包 / GitHub 仓库 / 本地目录三种安装源；
- 「适配市面上所有 agent 软件的插件」在工程上落地为四个事实标准适配器：
  1) MCP（Model Context Protocol）—— Claude Desktop / Cursor / DSH / Continue 等通用协议，
     复用既有 app.core.mcp_manager，不另起平行体系；
  2) Agent Skill（SKILL.md）—— Claude Code / DSH 的 agent skills 约定，
     复用既有 app.core.skill_curator（技能落在 .novel_assistant/skills/*.md）；
  3) 工具清单（tools[]）—— 插件自带 JSON-Schema 工具定义，注册进 AgentToolRegistry；
  4) OpenAPI 文档 —— openapi.json/yaml 自动展开为 HTTP 工具后走同一条 tools 通道。
  清单文件优先级：dsh-plugin.json / plugin.json / manifest.json / package.json。

纪律：
- 不直连 LLM（本模块不调模型）；
- 所有外部命令（npm/git）都不 shell=True，超时可中断；
- 失败不抛给对话链路：安装/启用失败写入 record.last_error 并返回结构化结果。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.paths import get_data_path

logger = logging.getLogger(__name__)

PLUGIN_DIR: Path = get_data_path("plugins")
_INSTALL_TIMEOUT_S = 240
_ID_SANITIZE = re.compile(r"[^a-zA-Z0-9_.-]+")

# 能力形态
KIND_MCP = "mcp"
KIND_SKILL = "skill"
KIND_TOOLS = "tools"
KIND_OPENAPI = "openapi"
KIND_PACKAGE = "package"
VALID_KINDS = {KIND_MCP, KIND_SKILL, KIND_TOOLS, KIND_OPENAPI, KIND_PACKAGE}

# 安装源
SOURCE_NPM = "npm"
SOURCE_GITHUB = "github"
SOURCE_LOCAL = "local"
SOURCE_REMOTE = "remote"
VALID_SOURCES = {SOURCE_NPM, SOURCE_GITHUB, SOURCE_LOCAL, SOURCE_REMOTE}

# 清单文件名（按优先级）。带路径的是别的 agent 生态的约定位置：
#   .claude-plugin/plugin.json —— Claude Code / Codex 生态的插件清单
#   .mcp.json / mcp.json       —— Claude Code / Cursor 的 MCP 声明（{"mcpServers": {...}}）
# 顺序即优先级：越靠前越权威（dsh 专用清单 > 通用清单 > 生态约定）。
MANIFEST_FILENAMES = (
    "dsh-plugin.json",
    ".dsh-plugin/plugin.json",
    "plugin.json",
    ".claude-plugin/plugin.json",
    "mcp.json",
    ".mcp.json",
    "manifest.json",
)

# 技能文件发现时跳过的目录（第三方依赖/版本库里的 SKILL.md 不是本插件的技能）
_SKILL_SCAN_SKIP = {".git", "node_modules", ".venv", "venv_win", "__pycache__", "dist", "build"}


def discover_skill_files(base_dir: Path) -> List[Path]:
    """找出插件里**所有**可注册的技能文件（这是「支持 Codex/Claude 生态插件」的关键）。

    覆盖三种真实约定：
      - `SKILL.md`：Agent Skill 标准（Claude Code / DSH / 本软件）
      - `skills/<name>/SKILL.md`：Claude Code 插件的技能目录（可多个）
      - `commands/*.md`：Claude Code 把斜杠命令也写成可复用提示词资产，等价于技能
    """
    found: List[Path] = []
    try:
        for p in sorted(base_dir.rglob("SKILL.md")):
            if any(part in _SKILL_SCAN_SKIP for part in p.parts):
                continue
            found.append(p)
        for p in sorted(base_dir.glob("commands/*.md")):
            found.append(p)
    except OSError as e:
        logger.debug("[PluginManager] 技能扫描失败 %s: %s", base_dir, e)
    # 去重并保持稳定顺序（根目录 SKILL.md 优先）
    seen: set = set()
    out: List[Path] = []
    for p in found:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def slugify(value: str) -> str:
    """插件 id 归一化：只保留 [a-zA-Z0-9_.-]，其余折叠为 '-'。"""
    raw = (value or "").strip().lower()
    raw = raw.replace("@", "").replace("/", "-")
    slug = _ID_SANITIZE.sub("-", raw).strip("-.")
    return slug or f"plugin-{int(time.time())}"


def _force_rmtree(path: Path) -> bool:
    """强删目录并返回是否真的删掉了。

    Windows 上 git clone 出来的 `.git/objects/**` 是**只读**文件，`shutil.rmtree`
    （即使 ignore_errors=True）会直接失败且不留痕迹 —— 表现为「卸载成功但文件还在」、
    「重新安装时 git 报目标目录非空（退出码 128）」。这里先递归清掉只读属性再删。
    """
    if not path.exists():
        return True
    try:
        for p in sorted(path.rglob("*"), key=lambda x: len(x.parts), reverse=True):
            try:
                if p.is_file():
                    os.chmod(p, stat.S_IWRITE)
            except OSError:
                continue
        shutil.rmtree(path, ignore_errors=True)
    except OSError as e:
        logger.warning("[PluginManager] 删除目录失败 %s: %s", path, e)
    if path.exists():
        logger.warning("[PluginManager] 目录未能完全删除（可能被进程占用）: %s", path)
        return False
    return True


@dataclass
class PluginManifest:
    """归一化后的插件清单。不同来源的清单都收敛到这一个形状。"""

    id: str
    name: str
    display_name: str = ""
    version: str = ""
    description: str = ""
    author: str = ""
    homepage: str = ""
    kind: str = KIND_PACKAGE
    experimental: bool = False
    tags: List[str] = field(default_factory=list)
    mcp: Dict[str, Any] = field(default_factory=dict)
    skill: Dict[str, Any] = field(default_factory=dict)
    tools: List[Dict[str, Any]] = field(default_factory=list)
    # 「这个插件会在本机执行哪条命令」：界面在安装/启用前必须能看到（空数组=不起进程）
    spawn_commands: List[Dict[str, Any]] = field(default_factory=list)
    # 「宿主原生插件」：依赖别的 agent 宿主（DSH / Claude / Cursor…）私有运行时的插件包。
    # 本软件**无法执行**它们，只能登记；这里记录具体原因，供界面与助手如实说明。
    host_native: bool = False
    host_native_reasons: List[str] = field(default_factory=list)
    # 内核原生插件（package.json 带 dsh 清单或 cordis.patch.yml）：统一入口自动分流安装
    dsh_native: bool = False
    # 微插件工作台字段：丢了它们，装完的微插件在任何槽位都查不到、也启用不了
    micro_workbench_slug: str = ""
    slots: List[str] = field(default_factory=list)
    entry: str = ""
    permissions: List[str] = field(default_factory=list)
    nav_order: int = 100
    icon: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "display_name": self.display_name or self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "homepage": self.homepage,
            "kind": self.kind if self.kind in VALID_KINDS else KIND_PACKAGE,
            "experimental": bool(self.experimental),
            "tags": list(self.tags or []),
            "mcp": dict(self.mcp or {}),
            "skill": dict(self.skill or {}),
            "tools": list(self.tools or []),
            "spawn_commands": [dict(c) for c in (self.spawn_commands or [])],
            "host_native": bool(self.host_native),
            "host_native_reasons": list(self.host_native_reasons or []),
            "dsh_native": bool(self.dsh_native),
            "micro_workbench_slug": self.micro_workbench_slug,
            "slots": list(self.slots or []),
            "entry": self.entry,
            "permissions": list(self.permissions or []),
            "nav_order": self.nav_order,
            "icon": self.icon,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PluginManifest":
        data = data or {}
        kind = str(data.get("kind") or KIND_PACKAGE)
        return cls(
            id=slugify(str(data.get("id") or data.get("name") or "plugin")),
            name=str(data.get("name") or data.get("id") or "plugin"),
            display_name=str(data.get("display_name") or data.get("displayName") or ""),
            version=str(data.get("version") or ""),
            description=str(data.get("description") or ""),
            author=str(data.get("author") or ""),
            homepage=str(data.get("homepage") or ""),
            kind=kind if kind in VALID_KINDS else KIND_PACKAGE,
            experimental=bool(data.get("experimental")),
            tags=[str(t) for t in (data.get("tags") or [])],
            mcp=dict(data.get("mcp") or {}),
            skill=dict(data.get("skill") or {}),
            tools=[t for t in (data.get("tools") or []) if isinstance(t, dict)],
            spawn_commands=[c for c in (data.get("spawn_commands") or []) if isinstance(c, dict)],
            host_native=bool(data.get("host_native") or data.get("hostNative")),
            host_native_reasons=[str(r) for r in (data.get("host_native_reasons") or data.get("hostNativeReasons") or [])],
            dsh_native=bool(data.get("dsh_native")),
            micro_workbench_slug=str(data.get("micro_workbench_slug") or ""),
            slots=[str(x) for x in (data.get("slots") or []) if isinstance(x, str)],
            entry=str(data.get("entry") or ""),
            permissions=[str(x) for x in (data.get("permissions") or []) if isinstance(x, str)],
            nav_order=int(data.get("nav_order") or 100) if str(data.get("nav_order") or "").isdigit() else 100,
            icon=str(data.get("icon") or ""),
        )


def spawn_policy_snapshot() -> Dict[str, Any]:
    """当前权限档是否允许在本机起进程（与 MCP 起进程门同一真源，这里只读不设门）。"""
    from app.core.mcp_manager import resolve_spawn_policy

    policy = resolve_spawn_policy()
    return {"policy": policy, "allowed": policy == "danger-full-access"}


def spawn_allowed() -> bool:
    return bool(spawn_policy_snapshot()["allowed"])


def _effective_status(status: str, kind: str, capabilities: List[str]) -> str:
    """兼容历史数据：无任何可激活能力的「普通包」不应被当成故障。

    早期版本把这类插件写成 status='error'；语义上它是「仅登记」（原生宿主插件
    无法在本软件内执行），用户不该在界面上看到一个假的红色故障标记。
    """
    if status == "error" and kind == KIND_PACKAGE and not capabilities:
        return "registered"
    return status


@dataclass
class PluginRecord:
    """已安装插件的一条记录。"""
    id: str
    name: str
    display_name: str
    version: str
    description: str
    kind: str
    source_type: str
    source_ref: str
    install_path: str
    manifest: Dict[str, Any]
    enabled: bool = False
    experimental: bool = False
    status: str = "installed"  # installed | active | error | disabled
    last_error: str = ""
    capabilities: List[str] = field(default_factory=list)
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "id": self.id,
            "name": self.name,
            "display_name": self.display_name,
            "version": self.version,
            "description": self.description,
            "kind": self.kind,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "install_path": self.install_path,
            "manifest": self.manifest,
            "enabled": self.enabled,
            "experimental": self.experimental,
            "status": self.status,
            "last_error": self.last_error,
            "capabilities": self.capabilities,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        # 授权可见性：这个插件会执行哪条命令；受限权限档下标记为「需求未满足」，
        # 界面据此如实说「需要本地命令，当前不允许」，而不是显示「已启用」却静默起不来。
        d["spawn_commands"] = spawn_commands_from_manifest(self.manifest or {})
        d["spawn_blocked"] = bool(d["spawn_commands"]) and not spawn_allowed()
        # 动态字段：dsh Web 插件的挂件可用性由「已启用 + 有 lib/index.js」决定，
        # 不依赖启用当时写入的 capabilities（旧记录可能早于 Web sidecar 能力出现）。
        d["has_web_widget"] = bool(
            self.enabled
            and self.install_path
            and (Path(self.install_path) / "lib" / "index.js").is_file()
        )
        return d

    @classmethod
    def from_row(cls, row: Any) -> "PluginRecord":
        def _get(key: str, default: Any = None) -> Any:
            try:
                return row[key]
            except (KeyError, IndexError, TypeError):
                return default

        def _loads(value: Any, default: Any) -> Any:
            if not value:
                return default
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return default

        return cls(
            id=_get("id", ""),
            name=_get("name", ""),
            display_name=_get("display_name", ""),
            version=_get("version", "") or "",
            description=_get("description", "") or "",
            kind=_get("kind", KIND_PACKAGE) or KIND_PACKAGE,
            source_type=_get("source_type", SOURCE_LOCAL) or SOURCE_LOCAL,
            source_ref=_get("source_ref", "") or "",
            install_path=_get("install_path", "") or "",
            manifest=_loads(_get("manifest_json"), {}),
            enabled=bool(_get("enabled", 0)),
            experimental=bool(_get("experimental", 0)),
            status=_effective_status(
                _get("status", "installed") or "installed",
                _get("kind", KIND_PACKAGE) or KIND_PACKAGE,
                _loads(_get("capabilities_json"), []),
            ),
            last_error=_get("last_error", "") or "",
            capabilities=_loads(_get("capabilities_json"), []),
            created_at=float(_get("created_at", 0) or 0),
            updated_at=float(_get("updated_at", 0) or 0),
        )


# --------------------------------------------------------------------------
# 清单识别
# --------------------------------------------------------------------------

def _read_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        logger.warning("[PluginManager] 读取清单失败 %s: %s", path, e)
        return {}


def _extract_mcp(raw: Dict[str, Any]) -> Dict[str, Any]:
    """从清单里抽取 MCP server 配置（兼容 mcpServers / mcp.server / mcp）。"""
    candidate = raw.get("mcp")
    if isinstance(candidate, dict):
        # 形如 {"server": {...}} 或直接 {"command": ...}
        if "command" in candidate or "url" in candidate:
            return dict(candidate)
        servers = candidate.get("servers")
        if isinstance(servers, dict) and servers:
            first = next(iter(servers.values()))
            return dict(first) if isinstance(first, dict) else {}
        server = candidate.get("server")
        if isinstance(server, dict):
            return dict(server)
    servers = raw.get("mcpServers")
    if isinstance(servers, dict) and servers:
        first = next(iter(servers.values()))
        if isinstance(first, dict):
            return dict(first)
    return {}


def _iter_mcp_entries(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """列出清单里声明的**全部** MCP server 配置（保留多服务，不折叠成第一个）。

    _extract_mcp 只取第一个 server 供激活使用；但「会起几条命令」必须按全部声明算，
    否则多服务插件只暴露一条命令，用户看到的授权信息就是不完整的。
    """
    entries: List[Dict[str, Any]] = []

    def _push(value: Any) -> None:
        if isinstance(value, dict) and value:
            entries.append(value)

    mcp = raw.get("mcp")
    if isinstance(mcp, dict):
        if "command" in mcp or "url" in mcp:
            _push(mcp)
        else:
            servers = mcp.get("servers")
            if isinstance(servers, dict):
                for value in servers.values():
                    _push(value)
            _push(mcp.get("server"))
    for key in ("mcpServers", "mcp_servers"):
        servers = raw.get(key)
        if isinstance(servers, dict):
            for value in servers.values():
                _push(value)
    return entries


def _normalize_spawn_entry(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把一条 MCP server 配置归一成「会执行的真实命令行」；不需要起进程的返回 None。"""
    command = str(entry.get("command") or "").strip()
    if not command:
        # 只声明 url 的服务器走网络连接，不在本机起进程 —— 不构成授权项
        return None
    raw_args = entry.get("args")
    args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    return {"command": _redact(command), "args": [_redact(a) for a in args]}


def _spawn_commands_from_raw(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for entry in _iter_mcp_entries(raw):
        item = _normalize_spawn_entry(entry)
        if item and item not in out:
            out.append(item)
    return out


def spawn_commands_from_manifest(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """插件 manifest 里「将会在本机执行的命令」清单（界面授权说明的唯一来源）。

    - 识别时算好的结果存在清单的 spawn_commands 键里（保留多服务），优先用它；
    - 老记录没有该键：退回清单的 mcp 单条声明，与激活逻辑同源；
    - 没有 command（纯 UI 插件 / 仅 url 的远程服务器）一律空数组，不编造。
    """
    if not isinstance(manifest, dict):
        return []
    stored = manifest.get("spawn_commands")
    if isinstance(stored, list):
        out: List[Dict[str, Any]] = []
        for entry in stored:
            item = _normalize_spawn_entry(entry if isinstance(entry, dict) else {})
            if item and item not in out:
                out.append(item)
        return out
    return _spawn_commands_from_raw(manifest)


def format_spawn_command(item: Dict[str, Any]) -> str:
    """拼成一整行可读命令行（界面直接展示，不做二次解释）。"""
    args = [str(a) for a in (item.get("args") or [])]
    return " ".join([str(item.get("command") or "")] + args).strip()


def _detect_host_native(base_dir: Path, merged: Dict[str, Any]) -> List[str]:
    """识别「宿主原生插件」并给出具体原因。

    这类包（如 dsh-reasoning-effort）是给**别的 agent 宿主**写的 UI/运行时插件：
    依赖宿主的私有运行时包、带宿主的补丁清单文件，且不声明任何可移植能力。
    本软件既没有那套运行时，也无法模拟它的 UI 插槽 —— 只能登记，不能执行。
    把原因逐条记下来，界面与助手才能说清楚「为什么用不了」，而不是笼统的「未声明能力」。
    """
    reasons: List[str] = []
    if merged.get("dsh"):
        reasons.append("package.json 里带 dsh 宿主插件清单字段")
    if (base_dir / "cordis.patch.yml").is_file():
        reasons.append("包含 cordis.patch.yml（宿主运行时补丁）")

    host_scopes = ("@deepseek-ai/", "@anthropic-ai/", "@cursor/", "@cline/")
    for field_name in ("peerDependencies", "dependencies"):
        deps = merged.get(field_name)
        if not isinstance(deps, dict):
            continue
        hit = sorted(k for k in deps if any(k.startswith(s) for s in host_scopes))
        if hit:
            shown = "、".join(hit[:3]) + ("…" if len(hit) > 3 else "")
            reasons.append(f"{field_name} 依赖宿主私有运行时（{shown}）")
    return reasons


def detect_manifest(base_dir: Path, source_ref: str = "") -> PluginManifest:
    """扫描目录，识别插件形态并归一化为 PluginManifest。"""
    raw: Dict[str, Any] = {}
    for filename in MANIFEST_FILENAMES:
        raw = _read_json(base_dir / filename)
        if raw:
            break
    pkg = _read_json(base_dir / "package.json")

    merged: Dict[str, Any] = {}
    merged.update(pkg)
    merged.update(raw)  # 专用清单覆盖 package.json

    name = str(merged.get("name") or base_dir.name or "plugin")
    raw_id = str(merged.get("id") or "").strip()
    manifest = PluginManifest(
        id=slugify(raw_id) if raw_id else slugify(name),
        name=name,
        display_name=str(merged.get("displayName") or merged.get("display_name") or merged.get("title") or name),
        version=str(merged.get("version") or ""),
        description=str(merged.get("description") or ""),
        author=str(merged.get("author") or ""),
        homepage=str(merged.get("homepage") or ""),
        experimental=bool(merged.get("experimental")),
        tags=[str(t) for t in (merged.get("tags") or merged.get("keywords") or []) if isinstance(t, (str, int))],
        micro_workbench_slug=str(merged.get("micro_workbench_slug") or ""),
        slots=[
            str(x) for x in (merged.get("slots") or [])
            if x in ("nav_page", "editor_panel", "incubation_widget", "command")
        ],
        entry=str(merged.get("entry") or ""),
        permissions=[str(x) for x in (merged.get("permissions") or []) if isinstance(x, str)],
        nav_order=int(merged.get("nav_order")) if str(merged.get("nav_order") or "").isdigit() else 100,
        icon=str(merged.get("icon") or ""),
    )

    mcp_cfg = _extract_mcp(merged)
    # 会起进程的命令：按清单里**全部** server 声明算（激活只用第一个，授权说明要全量）
    manifest.spawn_commands = _spawn_commands_from_raw(merged)
    # 只要清单里出现 mcp / mcpServers 键，就认定它是 MCP 插件——哪怕结构不可解析。
    # 否则会被降级成「普通包」，用户看到的是「仅登记」而不是「你的 mcp 声明写错了」。
    mcp_declared = bool(mcp_cfg) or bool(merged.get("mcp") or merged.get("mcpServers"))
    tools = merged.get("tools")
    tools_list = [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []

    # 技能发现：根 SKILL.md + skills/<name>/SKILL.md + commands/*.md（Claude/Codex 生态约定）
    skill_files = discover_skill_files(base_dir)
    skill_md = skill_files[0] if skill_files else None
    openapi_file = next(
        (p for p in (base_dir / "openapi.json", base_dir / "openapi.yaml", base_dir / "openapi.yml") if p.is_file()),
        None,
    )

    if mcp_declared:
        manifest.kind = KIND_MCP
        manifest.mcp = mcp_cfg
    elif skill_md is not None:
        manifest.kind = KIND_SKILL
        # files 列出**全部**技能文件：一个插件包里可以带多个技能（Claude 插件常见）
        manifest.skill = {"path": str(skill_md), "files": [str(p) for p in skill_files]}
    elif openapi_file is not None:
        manifest.kind = KIND_OPENAPI
        manifest.skill = {"path": str(openapi_file)}
    elif tools_list:
        manifest.kind = KIND_TOOLS
        manifest.tools = tools_list
    else:
        declared = str(merged.get("kind") or "").strip().lower()
        manifest.kind = declared if declared in VALID_KINDS else KIND_PACKAGE

    if not manifest.experimental:
        manifest.experimental = bool(merged.get("experimental") or merged.get("beta"))
    if source_ref and not manifest.homepage:
        manifest.homepage = source_ref

    # 宿主原生判定：只在**没有任何可移植能力**时才算（有 MCP/Skill/tools 就有救）
    manifest.dsh_native = bool(merged.get("dsh")) or (base_dir / "cordis.patch.yml").is_file()
    if manifest.kind == KIND_PACKAGE and not manifest.micro_workbench_slug:
        reasons = _detect_host_native(base_dir, merged)
        if reasons:
            manifest.host_native = True
            manifest.host_native_reasons = reasons
    return manifest


# --------------------------------------------------------------------------
# 安装源解析
# --------------------------------------------------------------------------

def _run_command(cmd: List[str], cwd: Optional[Path] = None, env_extra: Optional[Dict[str, str]] = None) -> tuple[bool, str]:
    """同步执行外部命令（由 asyncio.to_thread 包裹），永不 shell=True。

    ⚠️ 必须显式指定 encoding='utf-8' + errors='replace'：git/npm 输出是 UTF-8，
    而 Windows 中文环境的 locale 是 GBK。用 text=True 走默认编码时，subprocess 的
    读取线程会抛 UnicodeDecodeError 而**死掉**，表现为 proc.stderr 为空字符串——
    调用方只能拿到「命令退出码 128: 」这种没有原因的报错（实测踩坑）。
    """
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_INSTALL_TIMEOUT_S,
            env={**os.environ, **env_extra} if env_extra else None,
        )
    except FileNotFoundError as e:
        return False, f"命令不存在: {cmd[0]} ({e})"
    except subprocess.TimeoutExpired:
        return False, f"命令超时（>{_INSTALL_TIMEOUT_S}s）: {' '.join(cmd)}"
    except OSError as e:
        return False, f"命令执行失败: {e}"
    if proc.returncode != 0:
        combined = f"{proc.stderr or ''}\n{proc.stdout or ''}".strip()
        lines = [ln for ln in combined.splitlines() if ln.strip()]
        detail = " | ".join(lines[-4:]) if lines else "命令没有任何输出（可能是网络不可达、仓库不存在/私有，或目标目录非空）"
        return False, f"命令退出码 {proc.returncode}: {detail}"
    return True, (proc.stdout or "").strip()


def _github_dir_name(owner: str, repo: str) -> str:
    """GitHub 安装目录名：`github-<owner>-<repo>`，但与来源前缀重复的部分不叠。

    真实案例 github/github-mcp-server：原实现拼出 `github-github-github-mcp-server`
    （来源前缀 + owner + 仓库名各带一个 github），目录名、登记 id、界面标题全是三段重复。
    规则：仓库名已经以 owner 开头时不再重复 owner；结果仍以 `github-` 开头（保持来源命名空间，
    不与同名 npm 包落到同一个目录）。
    """
    # slugify("") 会生成 plugin-<时间戳> 这种兜底名，空 owner 必须保持为空
    o = slugify(owner) if (owner or "").strip() else ""
    r = slugify(repo or "")
    if not r:
        return o or "github-plugin"
    name = r if (o and (r == o or r.startswith(o + "-"))) else (f"{o}-{r}" if o else r)
    return name if name.startswith("github") else f"github-{name}"


def classify_source(source: str, source_type: str = "") -> str:
    """把用户输入归一化为安装源类型。"""
    s = (source or "").strip()
    st = (source_type or "").strip().lower()
    if st in VALID_SOURCES:
        return st
    if not s:
        return SOURCE_NPM
    low = s.lower()
    if low.startswith("github:") or low.startswith("git+") or "github.com/" in low or low.endswith(".git"):
        return SOURCE_GITHUB
    if low.startswith("http://") or low.startswith("https://"):
        return SOURCE_REMOTE
    if low.startswith("npm:"):
        return SOURCE_NPM
    # 已存在的本地路径优先：避免把同名的本地目录误当 npm 包
    if Path(s).exists():
        return SOURCE_LOCAL
    if low.startswith("@"):
        return SOURCE_NPM
    # owner/repo 简写即 GitHub 仓库
    if re.match(r"^[\w.-]+/[\w.-]+$", low):
        return SOURCE_GITHUB
    # 裸包名（含点/下划线/连字符）即 npm
    if re.match(r"^[a-z0-9][a-z0-9._-]*$", low):
        return SOURCE_NPM
    return SOURCE_LOCAL


_CREDENTIAL_RE = re.compile(r"//[^/@\s]*:[^/@\s]*@")


def _redact(text: str) -> str:
    """抹掉可能出现在命令/日志里的凭据（https://user:token@host 这种）。"""
    return _CREDENTIAL_RE.sub("//«已隐藏凭据»@", text or "")


def _record_step(
    steps: Optional[List[Dict[str, Any]]],
    step: str,
    label: str,
    *,
    command: str = "",
    ok: bool = True,
    output: str = "",
    target: str = "",
) -> None:
    """记录一条安装步骤，供界面展示「安装详情」（DSH 的安装对话框同款信息量）。

    只记命令与输出尾部，且统一过 _redact —— 安装日志绝不能把令牌带到界面上。
    """
    if steps is None:
        return
    steps.append({
        "step": step,
        "label": label,
        "command": _redact(command)[:400],
        "ok": bool(ok),
        "output": _redact(str(output or ""))[-600:],
        "target": str(target or ""),
    })


async def _materialize(
    source: str,
    source_type: str,
    install_source: str = "",
    steps: Optional[List[Dict[str, Any]]] = None,
) -> tuple[Optional[Path], str]:
    """把安装源落地到本地目录，返回 (路径, 错误信息)。local 源原地引用不复制。"""
    PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
    s = (source or "").strip()

    if source_type == SOURCE_LOCAL:
        p = Path(s).expanduser()
        if not p.exists():
            _record_step(steps, "local", "引用本地目录", ok=False, output=f"路径不存在: {s}")
            return None, f"本地路径不存在: {s}"
        if not p.is_dir():
            _record_step(steps, "local", "引用本地目录", ok=False, output=f"不是目录: {s}")
            return None, f"本地路径不是目录: {s}"
        _record_step(steps, "local", "引用本地目录（原地引用，不复制）", target=str(p))
        return p, ""

    if source_type == SOURCE_GITHUB:
        repo = s
        if repo.lower().startswith("github:"):
            repo = repo.split(":", 1)[1]
        if repo.lower().startswith("git+"):
            repo = repo[4:]
        if not repo.lower().startswith("http") and "/" in repo:
            repo = f"https://github.com/{repo}"
        # 目录按「来源 + 仓库」命名空间化：否则同名 npm 包与 GitHub 仓库会落到同一个
        # data/plugins/<name>/，安装其中一个会把另一个的目录 rmtree 掉（实测数据丢失）。
        parts = repo.rstrip("/").split("/")
        tail = parts[-1].replace(".git", "")
        owner = parts[-2] if len(parts) >= 2 else ""
        target = PLUGIN_DIR / slugify(_github_dir_name(owner, tail))
        if target.exists() and not _force_rmtree(target):
            # 删不掉（被占用）就换一个唯一目录；git 拒绝向非空目录克隆（退出码 128）
            target = PLUGIN_DIR / f"{target.name}-{int(time.time())}"
        ok, msg = await asyncio.to_thread(
            _run_command,
            ["git", "clone", "--depth", "1", repo, str(target)],
            None,
            # 禁止交互式凭据弹窗：私有仓库要令牌，进程内弹不出窗口只会挂住
            {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        )
        if not ok:
            _record_step(
                steps, "git-clone", "Git 克隆仓库",
                command=f"git clone --depth 1 {repo} {target}", ok=False, output=msg, target=str(target),
            )
            return None, f"git clone 失败: {msg}"
        _record_step(
            steps, "git-clone", "Git 克隆仓库",
            command=f"git clone --depth 1 {repo} {target}", output=msg, target=str(target),
        )
        return target, ""

    if source_type == SOURCE_REMOTE:
        # 远程清单：只登记 URL，能力由清单声明（不下载可执行物）
        target = PLUGIN_DIR / slugify(Path(s.split("?")[0]).stem or "remote-plugin")
        target.mkdir(parents=True, exist_ok=True)
        _record_step(steps, "remote", "登记远程清单（不下载可执行物）", target=str(target))
        return target, ""

    # npm
    pkg = s[4:] if s.lower().startswith("npm:") else s
    target = PLUGIN_DIR / slugify(pkg)
    target.mkdir(parents=True, exist_ok=True)
    cmd = ["npm", "install", "--prefix", str(target), "--no-save", "--no-audit", "--no-fund"]
    if install_source:
        cmd += ["--registry", install_source]
    cmd.append(pkg)
    npm_bin = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm_bin:
        _record_step(steps, "npm-install", "npm 安装依赖", ok=False, output="未找到 npm（请先安装 Node.js）")
        return None, "未找到 npm（请先安装 Node.js）"
    cmd[0] = npm_bin
    ok, msg = await asyncio.to_thread(_run_command, cmd)
    cmd_display = " ".join(cmd)
    if not ok:
        _record_step(steps, "npm-install", "npm 安装依赖", command=cmd_display, ok=False, output=msg, target=str(target))
        return None, f"npm 安装失败: {msg}"
    _record_step(steps, "npm-install", "npm 安装依赖", command=cmd_display, output=msg, target=str(target))
    # 解析真实包目录（含 scope）
    pkg_dir = target / "node_modules" / pkg
    if not pkg_dir.exists():
        # scope 包名 @scope/name 在文件系统上就是两级目录，直接拼即可
        candidates = list((target / "node_modules").glob(f"**/{pkg.split('/')[-1]}"))
        pkg_dir = candidates[0] if candidates else target
    return pkg_dir, ""


# --------------------------------------------------------------------------
# 存储
# --------------------------------------------------------------------------

_TABLE_READY = False


async def _ensure_table(db) -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS plugins (
            id                TEXT PRIMARY KEY,
            name              TEXT NOT NULL,
            display_name      TEXT DEFAULT '',
            version           TEXT DEFAULT '',
            description       TEXT DEFAULT '',
            kind              TEXT DEFAULT 'package',
            source_type       TEXT DEFAULT 'local',
            source_ref        TEXT DEFAULT '',
            install_path      TEXT DEFAULT '',
            manifest_json     TEXT DEFAULT '{}',
            enabled           INTEGER DEFAULT 0,
            experimental      INTEGER DEFAULT 0,
            status            TEXT DEFAULT 'installed',
            last_error        TEXT DEFAULT '',
            capabilities_json TEXT DEFAULT '[]',
            created_at        REAL DEFAULT 0,
            updated_at        REAL DEFAULT 0
        )
        """
    )
    await db.commit()
    _TABLE_READY = True


async def list_plugins() -> List[PluginRecord]:
    from app.core.database import get_standalone_db
    db = await get_standalone_db()
    try:
        await _ensure_table(db)
        async with db.execute("SELECT * FROM plugins ORDER BY updated_at DESC") as cur:
            rows = await cur.fetchall()
        return [PluginRecord.from_row(r) for r in rows]
    finally:
        await db.close()


async def get_plugin(plugin_id: str) -> Optional[PluginRecord]:
    from app.core.database import get_standalone_db
    db = await get_standalone_db()
    try:
        await _ensure_table(db)
        async with db.execute("SELECT * FROM plugins WHERE id = ?", (plugin_id,)) as cur:
            row = await cur.fetchone()
        return PluginRecord.from_row(row) if row else None
    finally:
        await db.close()


async def _upsert(rec: PluginRecord) -> None:
    from app.core.database import get_standalone_db
    db = await get_standalone_db()
    try:
        await _ensure_table(db)
        await db.execute(
            """
            INSERT INTO plugins (
                id, name, display_name, version, description, kind, source_type,
                source_ref, install_path, manifest_json, enabled, experimental,
                status, last_error, capabilities_json, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                display_name=excluded.display_name,
                version=excluded.version,
                description=excluded.description,
                kind=excluded.kind,
                source_type=excluded.source_type,
                source_ref=excluded.source_ref,
                install_path=excluded.install_path,
                manifest_json=excluded.manifest_json,
                enabled=excluded.enabled,
                experimental=excluded.experimental,
                status=excluded.status,
                last_error=excluded.last_error,
                capabilities_json=excluded.capabilities_json,
                updated_at=excluded.updated_at
            """,
            (
                rec.id, rec.name, rec.display_name, rec.version, rec.description,
                rec.kind, rec.source_type, rec.source_ref, rec.install_path,
                json.dumps(rec.manifest, ensure_ascii=False),
                1 if rec.enabled else 0, 1 if rec.experimental else 0,
                rec.status, rec.last_error,
                json.dumps(rec.capabilities, ensure_ascii=False),
                rec.created_at or time.time(), time.time(),
            ),
        )
        await db.commit()
    finally:
        await db.close()


async def _delete_row(plugin_id: str) -> None:
    from app.core.database import get_standalone_db
    db = await get_standalone_db()
    try:
        await _ensure_table(db)
        await db.execute("DELETE FROM plugins WHERE id = ?", (plugin_id,))
        await db.commit()
    finally:
        await db.close()


# --------------------------------------------------------------------------
# 能力适配器（四形态统一收敛）
# --------------------------------------------------------------------------

class PluginSpawnDenied(RuntimeError):
    """插件声明的本地命令在当前权限档下不允许启动：不启用，也不半途落盘。"""

    def __init__(self, spawn_commands: List[Dict[str, Any]], policy: str):
        self.spawn_commands = [dict(c) for c in (spawn_commands or [])]
        self.policy = policy
        shown = format_spawn_command(self.spawn_commands[0]) if self.spawn_commands else ""
        super().__init__(
            "这个插件需要在本机运行命令，当前权限档不允许，因此没有启用"
            + (f"：{shown}" if shown else "")
        )


def _mcp_server_name(plugin_id: str) -> str:
    return f"plugin:{plugin_id}"


async def _activate_mcp(rec: PluginRecord) -> List[str]:
    cfg = rec.manifest.get("mcp") or {}
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError("插件声明了 mcp，但没有可解析的配置：需要 command（stdio）或 url（sse/http）")
    from app.core.mcp_manager import get_mcp_manager, MCPServerConfig, TransportType
    from app.core.mcp_storage import save_single_server_config

    url = str(cfg.get("url") or "")
    command = str(cfg.get("command") or "")
    if url:
        raw = str(cfg.get("transport_type") or cfg.get("type") or "sse").lower()
        mapping = {
            "http": "streamable_http", "streamable_http": "streamable_http",
            "sse": "sse", "websocket": "websocket", "ws": "websocket",
        }
        transport = TransportType(mapping.get(raw, "sse"))
    elif command:
        transport = TransportType.STDIO
    else:
        raise ValueError("mcp 配置缺少 command 或 url")

    # 授权门（复用 T-076 的同一真源，但在这里就拦下来）：受限权限档下不启用、
    # 不注册 MCP server、不写 mcp_servers.json —— 绝不留下「配置存在、进程永远起不来」的假启用。
    spawn = spawn_commands_from_manifest(rec.manifest or {})
    if spawn:
        from app.core.mcp_manager import MCPSpawnDenied, assert_spawn_allowed

        try:
            assert_spawn_allowed(str(spawn[0].get("command") or command))
        except MCPSpawnDenied as denied:
            logger.warning("[PluginManager] 插件本地命令被权限档拒绝 %s: %s", rec.id, denied)
            raise PluginSpawnDenied(spawn, spawn_policy_snapshot()["policy"]) from denied

    name = _mcp_server_name(rec.id)
    server = MCPServerConfig(
        name=name,
        transport_type=transport,
        command=command,
        args=[str(a) for a in (cfg.get("args") or [])],
        url=url,
        headers={str(k): str(v) for k, v in (cfg.get("headers") or {}).items()},
        env={str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
    )
    manager = get_mcp_manager()
    if not await manager.add_server(server):
        raise RuntimeError("MCP 服务器注册失败")
    save_single_server_config(server)
    try:
        await manager.connect(name)
    except Exception as e:
        # 配置已持久化，连接失败不阻断启用（可在 MCP 面板手动重连）
        logger.warning("[PluginManager] MCP 连接失败 %s: %s", name, e)

    # 把该服务器的远端工具代理进统一工具总线（复用既有 MCPToolProxy，不另造 Registry/Executor）
    registered = 0
    try:
        from app.core.mcp_tools import _get_proxy
        from app.core.agent_tool_registry import AgentToolRegistry

        registered = await _get_proxy().register_server_tools(name)
        # 安全边界：动态 MCP 代理工具默认注册为 READ（对话通道会静默执行）。
        # 插件引入的是**第三方**服务器，必须走确认门，因此只把本服务器的工具提升为 WRITE。
        for meta in AgentToolRegistry.get_all_tools_metadata():
            if meta.get("server_name") == name:
                AgentToolRegistry.set_permission_level(meta["name"], "WRITE")
    except Exception as e:
        logger.warning("[PluginManager] MCP 工具注册失败 %s: %s", name, e)

    return [f"mcp:{name}", f"mcp_tools:{registered}"]


def _activate_skill(rec: PluginRecord) -> List[str]:
    """把插件的技能文件注册进技能目录。

    一个插件包可以带**多个**技能（Claude Code 生态的 `skills/<name>/SKILL.md`
    与 `commands/*.md` 都是这个形态），因此注册全部而不是只取第一个。
    命名规则：首个用 `<插件id>.md`（保持既有约定），其余加序号后缀避免互相覆盖。
    """
    skill_meta = rec.manifest.get("skill") or {}
    raw_files = skill_meta.get("files")
    candidates: List[Path] = []
    if isinstance(raw_files, list) and raw_files:
        candidates = [Path(str(f)) for f in raw_files]
    else:
        single = str(skill_meta.get("path") or "")
        candidates = [Path(single)] if single else [Path(rec.install_path) / "SKILL.md"]

    existing = [p for p in candidates if p.is_file()]
    if not existing:
        raise ValueError("未找到 SKILL.md（Agent Skill 插件必须提供）")

    from app.core.skill_curator import SKILLS_DIR

    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    base = slugify(rec.id)
    caps: List[str] = []
    for idx, src in enumerate(existing):
        target = SKILLS_DIR / (f"{base}.md" if idx == 0 else f"{base}-{idx + 1}.md")
        shutil.copyfile(src, target)
        caps.append(f"skill:{rec.id}" if idx == 0 else f"skill:{rec.id}#{idx + 1}")
    return caps


def _expand_openapi(rec: PluginRecord) -> List[Dict[str, Any]]:
    path = str((rec.manifest.get("skill") or {}).get("path") or "")
    doc = Path(path) if path else Path(rec.install_path) / "openapi.json"
    if not doc.is_file():
        raise ValueError("未找到 openapi 文档（openapi.json/yaml）")
    try:
        text = doc.read_text(encoding="utf-8")
        if doc.suffix in (".yaml", ".yml"):
            import yaml  # 局部导入：仅 OpenAPI 插件需要
            spec = yaml.safe_load(text)
        else:
            spec = json.loads(text)
    except Exception as e:
        raise ValueError(f"解析 OpenAPI 失败: {e}")
    if not isinstance(spec, dict):
        raise ValueError("OpenAPI 文档格式无效")

    servers = spec.get("servers") or []
    base = ""
    if isinstance(servers, list) and servers and isinstance(servers[0], dict):
        base = str(servers[0].get("url") or "").rstrip("/")

    tools: List[Dict[str, Any]] = []
    for route, ops in (spec.get("paths") or {}).items():
        if not isinstance(ops, dict):
            continue
        for method, op in ops.items():
            if method.lower() not in ("get", "post", "put", "patch", "delete"):
                continue
            if not isinstance(op, dict):
                continue
            op_id = str(op.get("operationId") or f"{method}_{route}").strip("/").replace("/", "_")
            schema: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}
            for prm in (op.get("parameters") or []):
                if not isinstance(prm, dict) or prm.get("in") != "query":
                    continue
                pname = str(prm.get("name") or "")
                if not pname:
                    continue
                schema["properties"][pname] = prm.get("schema") or {"type": "string"}
                if prm.get("required"):
                    schema["required"].append(pname)
            content = (op.get("requestBody") or {}).get("content") or {}
            body = (content.get("application/json") or {}).get("schema")
            if isinstance(body, dict) and isinstance(body.get("properties"), dict):
                schema["properties"].update(body["properties"])
                schema["required"] = sorted(set(schema["required"]) | set(body.get("required") or []))
            tools.append({
                "name": op_id,
                "description": str(op.get("summary") or op.get("description") or f"{method.upper()} {route}"),
                "parameters": schema,
                "method": method.lower(),
                "url": f"{base}{route}",
            })
    if not tools:
        raise ValueError("OpenAPI 文档没有可用的 HTTP 操作")
    return tools


def _http_tool_executor(plugin_id: str, tool_def: Dict[str, Any]):
    """为一个 HTTP 工具生成 async 执行函数（注册进 AgentToolRegistry）。"""

    async def _execute(**kwargs: Any) -> Dict[str, Any]:
        import httpx
        url = str(tool_def.get("url") or "")
        if not url:
            return {"success": False, "error": "工具未配置 url"}
        method = str(tool_def.get("method") or "post").upper()
        headers = {str(k): str(v) for k, v in (tool_def.get("headers") or {}).items()}
        try:
            async with httpx.AsyncClient(timeout=60.0) as http:
                if method == "GET":
                    resp = await http.get(url, params=kwargs or {}, headers=headers)
                else:
                    resp = await http.request(method, url, json=kwargs or {}, headers=headers)
            return {
                "success": resp.status_code < 400,
                "status_code": resp.status_code,
                "content": resp.text[:8000],
            }
        except Exception as e:
            logger.warning("[PluginManager] 插件工具调用失败 %s: %s", plugin_id, e)
            return {"success": False, "error": str(e)}

    _execute.__name__ = f"plugin_{slugify(plugin_id)}"
    return _execute


def _activate_tools(rec: PluginRecord) -> List[str]:
    from app.core.agent_tool_registry import AgentToolRegistry

    tools = [t for t in (rec.manifest.get("tools") or []) if isinstance(t, dict)]
    if rec.kind == KIND_OPENAPI and not tools:
        tools = _expand_openapi(rec)
    if not tools:
        raise ValueError("插件未声明任何工具（tools[] 或 openapi 文档）")

    caps: List[str] = []
    for tool_def in tools:
        raw_name = str(tool_def.get("name") or "").strip()
        if not raw_name:
            continue
        tool_name = f"plugin__{slugify(rec.id)}__{slugify(raw_name)}"
        AgentToolRegistry.register_tool(
            name=tool_name,
            description=str(tool_def.get("description") or f"{rec.display_name} 提供的外部工具"),
            func=_http_tool_executor(rec.id, tool_def),
            schema=tool_def.get("parameters") or {"type": "object", "properties": {}},
            category="plugin",
            # 第三方插件的写入/外呼能力默认需要用户确认，不静默执行
            permission_level="WRITE",
        )
        caps.append(f"tool:{tool_name}")
    if not caps:
        raise ValueError("工具定义缺少 name 字段")
    return caps


async def _deactivate(rec: PluginRecord) -> None:
    """撤销插件已激活的能力（幂等）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    for cap in list(rec.capabilities or []):
        try:
            if cap.startswith("tool:"):
                AgentToolRegistry.unregister_tool(cap.split(":", 1)[1])
            elif cap.startswith("mcp:"):
                from app.core.mcp_manager import get_mcp_manager
                from app.core.mcp_storage import delete_single_server_config
                name = cap.split(":", 1)[1]
                # 先注销代理进总线的远端工具，再断开并删除配置
                try:
                    from app.core.mcp_tools import _get_proxy
                    await _get_proxy().unregister_server_tools(name)
                except Exception as inner:
                    logger.warning("[PluginManager] 注销 MCP 工具失败 %s: %s", name, inner)
                await get_mcp_manager().remove_server(name)
                delete_single_server_config(name)
            elif cap.startswith("skill:"):
                from app.core.skill_curator import SKILLS_DIR
                # 能力串形如 skill:<插件id> 或 skill:<插件id>#2（多技能包的第 N 个）。
                # 文件名必须与 _activate_skill 的命名规则**严格对应**，否则停用会留下孤儿文件。
                ref = cap.split(":", 1)[1]
                pid, _, seq_txt = ref.partition("#")
                try:
                    seq = int(seq_txt) if seq_txt else 1
                except ValueError:
                    seq = 1
                fname = f"{slugify(pid)}.md" if seq <= 1 else f"{slugify(pid)}-{seq}.md"
                target = SKILLS_DIR / fname
                if target.is_file():
                    target.unlink()
        except Exception as e:
            logger.warning("[PluginManager] 撤销能力失败 %s: %s", cap, e)


# --------------------------------------------------------------------------
# 对外编排
# --------------------------------------------------------------------------


def _native_package_spec(source_ref: str, install_path: str) -> str:
    """统一入口分流到内核原生安装时，把用户输入归一成包规格。"""
    s = (source_ref or "").strip()
    if not s:
        return install_path
    if s.lower().startswith("npm:"):
        return s[4:]
    m = re.search(r"github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?(?:[/#?].*)?$", s)
    if m:
        return f"github:{m.group(1)}"
    return s


async def install_plugin(
    source: str,
    source_type: str = "",
    install_source: str = "",
    enable: bool = True,
) -> Dict[str, Any]:
    """安装插件：落地 → 识别清单 → 落库 →（可选）激活。"""
    st = classify_source(source, source_type)
    # 安装详情（供界面展示逐步进度与日志，DSH 的安装对话框同款信息量）
    steps: List[Dict[str, Any]] = []
    path, err = await _materialize(source, st, install_source, steps)
    if path is None:
        return {"success": False, "error": err, "source": source, "source_type": st, "steps": steps}

    manifest = detect_manifest(path, source_ref=source)
    _record_step(
        steps, "detect", "识别插件清单",
        ok=True, target=str(path),
        output=(
            f"形态={manifest.kind}，版本={manifest.version or '未声明'}"
            + (f"，宿主原生插件：{'；'.join(manifest.host_native_reasons)}" if manifest.host_native else "")
        ),
    )
    spawn_cmds = list(manifest.spawn_commands or [])
    if spawn_cmds:
        # 安装详情里就把授权摊开：启用后会在本机按这些命令行起进程
        _record_step(
            steps, "spawn", "插件声明的本地命令",
            ok=True, target=str(path),
            command=" ; ".join(format_spawn_command(c) for c in spawn_cmds),
            output="启用时会在本机按上面的命令行启动进程。",
        )
    existing = await get_plugin(manifest.id)
    now = time.time()
    rec = PluginRecord(
        id=manifest.id,
        name=manifest.name,
        display_name=manifest.display_name or manifest.name,
        version=manifest.version,
        description=manifest.description,
        kind=manifest.kind,
        source_type=st,
        source_ref=source,
        install_path=str(path),
        manifest=manifest.to_dict(),
        enabled=False,
        experimental=manifest.experimental,
        status="installed",
        last_error="",
        capabilities=[],
        created_at=existing.created_at if existing else now,
        updated_at=now,
    )
    await _upsert(rec)

    result: Dict[str, Any] = {
        "success": True,
        "plugin": rec.to_dict(),
        "manifest": manifest.to_dict(),
        "source_type": st,
        "install_path": str(path),
        "reactivated": bool(existing),
        # 授权可见性：安装结果里就带上「它会跑哪条命令」+ 当前权限档是否允许
        "spawn_commands": spawn_cmds,
        "spawn_policy": spawn_policy_snapshot(),
        # 安装详情：界面据此展示「装到哪、跑了什么命令、输出是什么」
        "steps": steps,
    }
    _record_step(
        steps, "register", "写入插件登记表",
        ok=True, target=str(path),
        output=f"插件 id={rec.id}，形态={rec.kind}，{'已存在则覆盖' if existing else '新建记录'}",
    )
    if enable:
        result["activation"] = await enable_plugin(manifest.id)
        act = result["activation"] or {}
        _record_step(
            steps, "activate",
            "启用插件" if act.get("success") else "启用插件（未成功）",
            ok=bool(act.get("success")),
            output=str(act.get("error") or act.get("reason") or ("已启用：" + "、".join(act.get("capabilities") or []))),
        )

    # 给助手用的结论：这个插件到底能不能用、不能用该怎么办。
    # 之前 install 只回「安装成功」，模型就会跟用户说「装好了」，而实际上它永远启用不了。
    activation = result.get("activation") or {}
    if activation.get("reason") == "spawn_denied":
        result["usable"] = False
        result["advice"] = (
            "插件已安装但没有启用：它需要在本机运行一条命令，当前权限档不允许。"
            "必须如实告诉用户这一点（不要报「已装好可用」），并说明只有在允许本机执行的权限档下才能启用。"
        )
    elif manifest.host_native and not activation.get("success"):
        result["usable"] = False
        result["advice"] = (
            "该插件是内核原生插件（"
            + "；".join(manifest.host_native_reasons)
            + "），已自动分流到内核安装链路但未成功，原因见 activation.error。"
            "不要把它当作已完成的方案告诉用户；可重试安装，或改用 plugin_create 生成等效的 "
            "MCP / SKILL.md / tools 插件。"
        )
    elif activation.get("success"):
        result["usable"] = True
        if manifest.host_native:
            result["advice"] = (
                "已通过 dsh 兼容层接入：cordis 挂载行已解析、可执行脚本已注册为 agent 工具"
                "（dsh_* 前缀，调用需经确认门）、内核适配插件已挂载。"
                "注意：dsh 宿主的 UI 挂件形态（网页小部件）无法在本软件界面复刻，"
                "可用的是它的数据与脚本能力。"
            )
        else:
            result["advice"] = ""
    return result


async def enable_plugin(plugin_id: str) -> Dict[str, Any]:
    rec = await get_plugin(plugin_id)
    if not rec:
        return {"success": False, "error": f"插件不存在: {plugin_id}"}
    if rec.capabilities:
        await _deactivate(rec)

    caps: List[str] = []
    err = ""
    no_capability = False
    denied_spawn: List[Dict[str, Any]] = []
    try:
        if rec.kind == KIND_MCP:
            caps = await _activate_mcp(rec)
        elif rec.kind == KIND_SKILL:
            caps = _activate_skill(rec)
        elif rec.kind in (KIND_TOOLS, KIND_OPENAPI):
            caps = _activate_tools(rec)
        elif rec.kind == KIND_PACKAGE and (rec.manifest or {}).get("micro_workbench_slug"):
            slug = str((rec.manifest or {}).get("micro_workbench_slug") or rec.id)
            entry = str((rec.manifest or {}).get("entry") or "index.html")
            entry_file = Path(rec.install_path) / entry
            if not entry_file.is_file():
                raise FileNotFoundError(f"微应用入口文件缺失: {entry}")
            caps = [f"micro_app:{slug}"]
        else:
            reasons = list((rec.manifest or {}).get("host_native_reasons") or [])
            manifest = rec.manifest or {}
            is_dsh = bool(manifest.get("dsh_native") or manifest.get("dsh")) or (Path(rec.install_path) / "cordis.patch.yml").is_file()
            if is_dsh:
                # 统一入口自动分流：内核原生插件直接装进梨白内核 profile，
                # 与普通插件同一「添加插件」入口，无高级/普通区别、无开关。
                from app.services import dsh_native_plugins as _np
                _spec = _native_package_spec(rec.source_ref, rec.install_path)
                _res = await asyncio.to_thread(_np.install, _np.default_profile(), _spec)
                if _res.get("ok"):
                    caps = [f"native:{rec.id}"]
                else:
                    err = f"内核原生插件安装失败：{_res.get('error') or '未知原因'}"
                logger.info("[PluginManager] 内核原生插件自动分流安装 %s ok=%s", plugin_id, bool(_res.get("ok")))
            if not is_dsh:
                # 认出「Claude 生态语义插件」（hooks / agents / output-styles 目录形态）。
                # B7 之前这类插件由内核世界接入执行；底座已删，识别保留只为把拒绝说得准确。
                claude_root = Path(rec.install_path)
                is_claude = bool(
                    manifest.get("hooks")
                    or manifest.get("agents")
                    or (claude_root / "hooks" / "hooks.json").is_file()
                    or (claude_root / "agents").is_dir()
                    or (claude_root / "output-styles").is_dir()
                )
                if is_claude:
                    # B7：Claude 生态执行语义层随旧底座一起下线 —— hooks / agents /
                    # output-styles 只能挂在 harness_boot 的插件世界上（内核事件拦截、
                    # 子代理注册、系统提示装配），底座归零后没有可接的执行世界。
                    # 因此这里如实拒接，绝不静默假装成功。
                    # claude_compat 本体本轮保留，下一轮单独收尾。
                    err = (
                        "该插件声明的是其它 agent 宿主的 hooks / agents / output-styles "
                        "执行语义，本软件已不再提供这类执行世界，因此跳过启用。"
                        "请改用 MCP、SKILL.md 或 tools[] 形态的插件。"
                    )
                    no_capability = True
                    logger.warning(
                        "[PluginManager] Claude 生态兼容层已移除，跳过启用 %s"
                        "（hooks/agents/output-styles 无执行世界）",
                        plugin_id,
                    )
                else:
                    # 非 dsh / 非 Claude（Cursor 等私有运行时）如实拒接，说明具体原因。
                    no_capability = True
                    if reasons:
                        err = (
                            "这是给其它 agent 宿主写的原生插件，本软件无法执行 —— 判断依据："
                            + "；".join(reasons)
                            + "。它没有声明 MCP 服务器、SKILL.md 技能、tools[] 工具或 OpenAPI 文档，"
                            "因此只能登记。想要同等能力，请用「新建插件骨架」或让 Agent 生成一个 "
                            "MCP/SKILL 插件来复刻它的功能。"
                        )
                    else:
                        err = (
                            "已登记，但该插件未声明可接入的能力。本软件可启用插件提供的："
                            "MCP 服务器、SKILL.md 技能、tools[] 工具清单、OpenAPI 文档。"
                            "原生插件请在其目录添加 plugin.json（声明 mcp 或 tools）后再启用。"
                        )
    except PluginSpawnDenied as e:
        # 受限权限档：明确失败（enabled 保持 False），并把「它要跑哪条命令」一起带回去
        err = str(e)
        denied_spawn = list(e.spawn_commands)
        logger.warning("[PluginManager] 启用被权限档拒绝 %s: %s", plugin_id, e)
    except Exception as e:
        err = str(e)
        logger.warning("[PluginManager] 启用插件失败 %s: %s", plugin_id, e)

    rec.enabled = False if err else True
    if no_capability:
        rec.status = "registered"
        rec.last_error = ""
    else:
        rec.status = "active" if not err else "error"
        rec.last_error = err
    rec.capabilities = caps
    await _upsert(rec)
    if no_capability:
        reason = "no_capability"
    elif denied_spawn:
        reason = "spawn_denied"
    else:
        reason = "" if not err else "activation_error"
    return {
        "success": not err,
        "reason": reason,
        "error": err,
        "plugin": rec.to_dict(),
        # 授权信息：即使没启用成功，也要告诉界面/助手「它想跑哪条命令、当前为什么不行」
        "spawn_commands": denied_spawn or spawn_commands_from_manifest(rec.manifest or {}),
        "spawn_policy": spawn_policy_snapshot(),
    }


async def disable_plugin(plugin_id: str) -> Dict[str, Any]:
    rec = await get_plugin(plugin_id)
    if not rec:
        return {"success": False, "error": f"插件不存在: {plugin_id}"}
    await _deactivate(rec)
    rec.enabled = False
    rec.status = "disabled"
    rec.capabilities = []
    rec.last_error = ""
    await _upsert(rec)
    return {"success": True, "plugin": rec.to_dict()}


def _micro_installed_copy_dir(rec: PluginRecord) -> Optional[Path]:
    """微插件「已安装副本」目录（DATA_DIR/plugins/<slug>），认不出就返回 None 不删。

    本地源有三种，卸载时只有第一种能删：
    1. 工作台微插件安装时复制出的已安装副本 `DATA_DIR/plugins/<slug>` —— 删，
       否则卸载后磁盘上还留着可运行副本；
    2. 工作台源码目录 `DATA_DIR/micro_plugins/<slug>` —— 用户自建/官方模板
       源码，卸载绝不删（重装靠它）；
    3. 用户自己的本地目录（含脚手架造在 plugins/ 下的插件）—— 原地引用，不删。

    判定要三重对上才算已安装副本：登记 manifest 带 micro_workbench_slug、
    install_path 正好是 plugins 根目录的直接子目录且目录名等于 slug、
    副本内 plugin.json 也自称同一 slug。任一对不上（老数据缺字段、清单
    损坏、目录被换过）一律保守不删，宁可留残留也不误删用户源码。
    """
    if rec.source_type != SOURCE_LOCAL or not rec.install_path:
        return None
    manifest = rec.manifest if isinstance(rec.manifest, dict) else {}
    slug = str(
        manifest.get("micro_workbench_slug") or manifest.get("microWorkbenchSlug") or ""
    ).strip()
    if not slug:
        return None
    try:
        target = Path(rec.install_path).resolve()
        # PLUGIN_DIR 是 import 时锚定的 DATA_DIR/plugins；DATA_DIR 被改道
        # （测试 monkeypatch / LIZUI_DATA_DIR）时再补一个调用时取的根
        roots = {Path(PLUGIN_DIR).resolve(), Path(get_data_path("plugins")).resolve()}
    except OSError:
        return None
    if target.parent not in roots or target.name != slug:
        return None
    raw = _read_json(target / "plugin.json")
    if str(raw.get("micro_workbench_slug") or raw.get("microWorkbenchSlug") or "") != slug:
        return None
    return target


async def uninstall_plugin(plugin_id: str, remove_files: bool = True) -> Dict[str, Any]:
    rec = await get_plugin(plugin_id)
    if not rec:
        return {"success": False, "error": f"插件不存在: {plugin_id}"}
    await _deactivate(rec)
    removed_installed_copy = False
    if remove_files and rec.install_path:
        if rec.source_type != SOURCE_LOCAL:
            # npm/github 的托管目录才回收；本地目录是「原地引用」，不删用户的目录
            target = Path(rec.install_path)
            root = target if target.parent == PLUGIN_DIR else target.parent
            if root.exists() and PLUGIN_DIR in root.parents:
                _force_rmtree(root)
        else:
            # 例外：工作台微插件的已安装副本是安装时复制出来的，卸载要清掉；
            # 工作台源码（micro_plugins/<slug>）与用户本地目录不在此列
            copy_dir = _micro_installed_copy_dir(rec)
            if copy_dir is not None and copy_dir.exists():
                removed_installed_copy = _force_rmtree(copy_dir)
    await _delete_row(plugin_id)
    return {
        "success": True,
        "id": plugin_id,
        "removed_installed_copy": removed_installed_copy,
    }


async def plugin_stats() -> Dict[str, Any]:
    items = await list_plugins()
    return {
        "total": len(items),
        "enabled": sum(1 for i in items if i.enabled),
        "error": sum(1 for i in items if i.status == "error"),
        "by_kind": {k: sum(1 for i in items if i.kind == k) for k in VALID_KINDS},
    }


# 内置插件配置目录（对标 DSH「内置插件配置」：这些是软件自带子系统，不是第三方安装物；
# 这里只做「状态 + 配置入口」的诚实映射，不假装可以卸载）
BUILTIN_PLUGINS: List[Dict[str, Any]] = [
    {
        "id": "builtin.github", "name": "GitHub", "icon": "github",
        "description": "连接 GitHub 账号后，助手以你的账号访问 GitHub：搜仓库/代码/Issues/PR，读文件与状态。",
        "route": "/plugins", "experimental": False, "configurable": True,
    },
    {
        "id": "builtin.web_search", "name": "网页搜索", "icon": "globe",
        "description": "设置联网搜索提供方、结果条数与触发策略。",
        "route": "/settings?tab=general", "experimental": False, "configurable": True,
    },
    {
        "id": "builtin.mcp", "name": "MCP 协议", "icon": "layers",
        "description": "连接外部 MCP 服务器，扩展模型可用的工具与资源。",
        "route": "/settings?tab=mcp", "experimental": False, "configurable": True,
    },
    {
        "id": "builtin.agent_loop", "name": "Agent 循环", "icon": "wrench",
        "description": "控制 Agent 派发工具调用的方式、轮次与权限门禁。",
        "route": "/settings?tab=agent_security", "experimental": False, "configurable": True,
    },
    {
        "id": "builtin.skills", "name": "技能库", "icon": "sparkles",
        "description": "管理 SKILL.md 技能，供助手按写作场景调用。",
        "route": "/ai/skills", "experimental": False, "configurable": True,
    },
    {
        "id": "builtin.context_budget", "name": "上下文预算", "icon": "circle-dot",
        "description": "上下文窗口占用、压缩阈值与 Token 用量大盘。",
        "route": "/settings?tab=general", "experimental": False, "configurable": False,
    },
    {
        "id": "builtin.memory", "name": "记忆胶囊", "icon": "brain",
        "description": "跨会话情节记忆与作品长记忆召回。",
        "route": "", "experimental": False, "configurable": False,
        "hint": "在 AI 助手顶部「记忆胶囊」入口中直接使用",
    },
    {
        "id": "builtin.group_chat", "name": "群聊协作", "icon": "messages",
        "description": "多模型群聊、共识投票与裁判汇总。",
        "route": "", "experimental": False, "configurable": False,
        "hint": "在 AI 助手输入栏「群聊」中直接使用",
    },
    {
        "id": "builtin.artifact_canvas", "name": "成果画布", "icon": "package",
        "description": "Agent 成果物的独立画布、预览与导出。",
        "route": "", "experimental": False, "configurable": False,
        "hint": "在 AI 助手顶部「成果画布」按钮中直接使用",
    },
]


def builtin_plugins() -> List[Dict[str, Any]]:
    return [dict(item) for item in BUILTIN_PLUGINS]


# --------------------------------------------------------------------------
# 插件脚手架：「让 Agent 创建插件」的落地实现
# --------------------------------------------------------------------------

SCAFFOLD_KINDS = (KIND_SKILL, KIND_MCP, KIND_TOOLS, KIND_OPENAPI)


def _skill_markdown(name: str, display: str, description: str, when_to_use: str) -> str:
    """生成与 SkillCurator 同构的 SKILL.md（YAML frontmatter + Markdown 正文）。"""
    keywords = "\n".join(f"  - {kw.strip()}" for kw in (when_to_use or "").split("，") if kw.strip())
    return f"""---
name: {name}
description: {description or '（无描述）'}
type: custom
version: 0.1.0
enabled: true
{('keywords:' + chr(10) + keywords) if keywords else ''}
---

# {display}

## 描述
{description or '（无描述）'}

## 使用场景
{when_to_use or '（未指定）'}

## Prompt
你是「{display}」技能。请按以下步骤协助作者：

1. 明确本次任务的输入与目标产物。
2. 逐步执行，每步给出可核对的结果。
3. 输出结论，并注明依据来源（章节 / 设定 / 用户输入）。

## 约束
- 只使用当前作品与用户提供的信息，不要编造事实。
- 需要跨作品参考时，明确标注来自哪部作品。

---
*由插件脚手架生成 | 来源: 插件页*
"""


def _plugin_manifest_json(name: str, display: str, description: str, kind: str) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "name": name,
        "displayName": display,
        "version": "0.1.0",
        "description": description or "（无描述）",
        "kind": kind,
    }
    if kind == KIND_MCP:
        base["mcp"] = {
            "transport_type": "stdio",
            "command": "npx",
            "args": ["-y", "<你的 MCP 包名>"],
            "env": {},
        }
    elif kind == KIND_TOOLS:
        base["tools"] = [{
            "name": "example_tool",
            "description": "示例工具：把请求体 POST 到 url，返回响应文本。",
            "parameters": {
                "type": "object",
                "properties": {"input": {"type": "string", "description": "工具输入"}},
                "required": ["input"],
            },
            "method": "post",
            "url": "https://example.com/api",
        }]
    return base


_OPENAPI_SKELETON: Dict[str, Any] = {
    "openapi": "3.0.0",
    "info": {"title": "我的插件 API", "version": "0.1.0"},
    "servers": [{"url": "https://example.com"}],
    "paths": {
        "/items": {
            "get": {
                "operationId": "listItems",
                "summary": "列出条目",
                "parameters": [
                    {"name": "q", "in": "query", "required": False, "schema": {"type": "string"}},
                ],
                "responses": {"200": {"description": "OK"}},
            }
        }
    },
}


def _readme(name: str, display: str, kind: str) -> str:
    how = {
        KIND_SKILL: "本插件是 **Agent 技能**：`SKILL.md` 会被注册进技能库，助手在合适场景下自动调用。改 `SKILL.md` 的「Prompt」段即可调整行为。",
        KIND_MCP: "本插件是 **MCP 服务器**：把 `plugin.json` 里 `mcp.command/args` 改成你真实的 MCP 启动命令，保存后在插件页停用再启用即可生效。",
        KIND_TOOLS: "本插件是 **工具清单**：在 `plugin.json` 的 `tools[]` 里按 JSON-Schema 声明工具（name/description/parameters/method/url），启用后注册进工具总线。",
        KIND_OPENAPI: "本插件是 **OpenAPI 工具**：编辑 `openapi.json`（paths/parameters/requestBody），启用时会自动展开为 HTTP 工具。",
    }.get(kind, "")
    return f"""# {display}

> 插件 id：`{name}` · 形态：`{kind}` · 由梨最好食插件脚手架生成

{how}

## 目录结构
- `plugin.json` —— 插件清单（启用时读取）
- {"`SKILL.md` —— 技能正文" if kind == KIND_SKILL else "`openapi.json` —— OpenAPI 文档" if kind == KIND_OPENAPI else "`plugin.json` 内的能力声明"}

## 安装/更新方式
本插件位于本机 `data/plugins/{name}/`，属于「本地目录」安装源（原地引用，卸载不会删除本目录）。
修改文件后，回到插件页对该插件执行 **停用 → 启用** 即可重新加载。
"""


def scaffold_plugin(
    name: str,
    kind: str = KIND_SKILL,
    description: str = "",
    when_to_use: str = "",
    overwrite: bool = False,
) -> Dict[str, Any]:
    """在 data/plugins/<slug>/ 生成一个可用的插件骨架（不落库、不激活）。

    返回 (success, path, files, error)；调用方通常接着 install_plugin(path, 'local')。
    """
    raw_name = (name or "").strip()
    if not raw_name:
        return {"success": False, "error": "插件名不能为空"}
    if kind not in SCAFFOLD_KINDS:
        return {"success": False, "error": f"不支持的插件形态: {kind}（可选 {'/'.join(SCAFFOLD_KINDS)}）"}

    slug = slugify(raw_name)
    display = raw_name
    target = PLUGIN_DIR / slug
    if target.exists() and not overwrite:
        return {"success": False, "error": f"插件目录已存在: {target}（如需覆盖请传 overwrite=true）"}

    files: List[str] = []
    try:
        target.mkdir(parents=True, exist_ok=True)
        manifest_json = _plugin_manifest_json(slug, display, description, kind)
        (target / "plugin.json").write_text(
            json.dumps(manifest_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        files.append("plugin.json")

        if kind == KIND_SKILL:
            (target / "SKILL.md").write_text(
                _skill_markdown(slug, display, description, when_to_use), encoding="utf-8",
            )
            files.append("SKILL.md")
        elif kind == KIND_OPENAPI:
            (target / "openapi.json").write_text(
                json.dumps(_OPENAPI_SKELETON, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
            )
            files.append("openapi.json")

        (target / "README.md").write_text(_readme(slug, display, kind), encoding="utf-8")
        files.append("README.md")
    except OSError as e:
        logger.error("[PluginManager] 生成插件骨架失败 %s: %s", target, e)
        return {"success": False, "error": f"写入插件目录失败: {e}"}

    manifest = detect_manifest(target, source_ref=str(target))
    return {
        "success": True,
        "id": manifest.id,
        "path": str(target),
        "files": files,
        "kind": manifest.kind,
        "manifest": manifest.to_dict(),
    }


async def create_and_install_plugin(
    name: str,
    kind: str = KIND_SKILL,
    description: str = "",
    when_to_use: str = "",
    enable: bool = True,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """生成骨架并立刻按「本地目录」安装入库 —— 「造插件」一步到位。"""
    scaffold = scaffold_plugin(
        name=name, kind=kind, description=description,
        when_to_use=when_to_use, overwrite=overwrite,
    )
    if not scaffold.get("success"):
        return scaffold
    install = await install_plugin(scaffold["path"], source_type=SOURCE_LOCAL, enable=enable)
    return {**scaffold, "installation": install, "success": bool(install.get("success"))}


