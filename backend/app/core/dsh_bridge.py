"""DSH headless 桥接：从 Python 侧调用 DSH CLI 的唯一入口。

已由 T-033 实测打通的事实（改动前请先读）：
- CLI 入口是 ``apps/cli/lib/bin.js``，用 ``node`` 执行，cwd 必须是包根目录，
  否则 ``bin.js`` 解析不到资源。
- headless 用法：``node <cli> --profile <name> "<task>"``，成功时 stdout 为模型回复、退出码 0。
- 凭证走环境变量，但**变量名由 provider 决定**（见下方 PROVIDER_KEY_ENV 的源码证据）：
  目录型 provider 用 DSH 自带名（deepseek→DEEPSEEK_API_KEY 等）；非目录型
  （agnes / custom）用 profile 自己声明的 ``apiKeyEnv``（我们的 profile 是 LZH_LLM_KEY）。
  写错名字不会报错，只会让子进程没有可用模型——所以注入前必须按 provider 查表。
- ``DSH_HOME`` 与 ``DSH_CLIENT_COMMIT_HASH`` 是构建产物要求，必须设置。

安全约束：API key 只经子进程 env 传递，绝不进入日志 / 异常信息 / DshResult。
所有对外文本（stdout、stderr）在进入结果前已脱敏。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from app.core import paths as lzh_paths

logger = logging.getLogger(__name__)

# ---------- 默认配置（均可用环境变量覆盖） ----------
DEFAULT_CLI_ENTRY = ""
# T-194（T-171 阶段 2，审计 A14 / D-25）：DSH home 默认落在**软件目录内**。
# 历史开发机的外部 DSH_HOME 路径已移除，避免换机器后仍依赖他人目录。
# 解析顺序：DSH_HOME 环境变量 > paths.dsh_home_dir()（= DATA_DIR/dsh-home）。
# 读写一律用 _dsh_home() / default_dsh_home()：它们在**调用时**取 paths 的 module 属性，
# 于是 LIZUI_DATA_DIR 改道与 monkeypatch.setattr(paths, "DATA_DIR", ...) 都跟着变。
# DEFAULT_DSH_HOME 这个名字保留（dsh_profile / assistant_hub / conftest 都在用），
# 但它由模块级 __getattr__ 在取属性时现算，不再是 import 时刻的快照。

# T-326（用户裁定 D-22：「二开 ≠ 阉割」）：助手默认 profile = **原生工具面全开**。
#
# 旧值 lzh-brain 是「17 个工具提供方全部 disabled」的零工具面通道，理由是「用户聊天不能
# 对本机执行命令」。那是把安全做成了删功能：模型读不了文件、列不了目录、跑不了只读命令、
# 用不了技能，用户看到的是一个残废助手。用户原话：「我让你把 dsh 二开迁移到梨最好食中
# 就是要全局能用所有的功能啊」。
#
# 现在默认跑 lzh-brain-full（受管 profile，17 个原生工具提供方逐条 disabled: false）：
#   · 模型路由仍由 dsh_profile.ensure_profile_routes 按「模型管理里选中的模型」重建，
#     所以「用户选的模型」照旧生效 —— 换 profile 不是换个方式坏掉；
#   · 安全不再靠关工具，改由 DSH 自己的机制承担（见 _kernel_cwd 与 _build_env 的
#     DSH_PERMISSION_MODE）：工作区根 = 软件根目录，sandbox-policy 按 workspace-write
#     裁决，写只限软件目录内，越界由 DSH 的 sandbox 拒绝（D-26）；
#   · 只读档（read_only）仍落到 lzh-brain —— 那是**按档收窄**，不是无条件阉割。
# lzh-assistant 一个字节都不动，仍是人工维护的无工具通道（留作对照/回归用）。
DEFAULT_PROFILE = "lzh-brain-full"
DEFAULT_NODE = "node"
# 与默认 profile 的 agent-default-model（agnes/agnes-2.5-flash）对齐，用于挑密钥
DEFAULT_MODEL_ID = "agnes-2.5-flash"

# ---------- T-326：护栏不靠"关工具"，靠 DSH 自己的沙箱 ----------
# WORKSPACE_ROOT_ENV：内核工作区根（= spawn cwd = DSH 的 workspaceRoot）的部署改道口。
WORKSPACE_ROOT_ENV = "LZH_DSH_WORKSPACE"
# PERMISSION_MODE_ENV：DSH base bundle 直接读它决定 sandbox 档位与审批策略
#   packages/bundle/base/cordis.patch.yml:246-252  sandbox-policy.mode: $DSH_PERMISSION_MODE ?? 'workspace-write'
#   packages/bundle/base/cordis.patch.yml:259-262  approval.policy: ...=== 'danger-full-access' ? 'never' : 'ask'
# 三档取值与内核的 permission-presets 一一对应（read-only / workspace-write / danger-full-access）。
PERMISSION_MODE_ENV = "DSH_PERMISSION_MODE"
# 助手路径的保守默认档：可读全盘、可写工作区、越界要求审批（headless 无 UI ⇒ 越界即拒绝）。
ASSISTANT_PERMISSION_MODE = "workspace-write"

# ---------- T-432：内核沙箱档位按梨侧权限档选（不再一刀切 workspace-write） ----------
# 病（实测，2026-11-04）：workspace-write 沙箱下**每一条命令都跑不起来**。内核的
# sandbox-local / sandbox-windows-acl 在执行 shell 前要给工作区materialize 一个临时授权，
# 这一步在本机直接失败，模型拿到的原文是：
#     [sandbox-local windows-acl temp grant materialization failed and its cleanup also failed]
# 换一个当前用户自己拥有的工作区（C:\Users\<用户>\AppData\Local\Temp\...）同样失败 ⇒
# 不是目录归属问题，是这条授权材料化路径在本部署上不可用。
# 后果：bash / pwsh 双双阵亡，模型只看见「这一步没有通过检查，未执行」，于是改成给用户
# 讲课 —— 用户看到的「AI 像个聊天机器人」有一半是这条沙箱缺陷造成的。
# 治：梨侧「自动执行 / 完全权限」两档本来就承诺「不用问我、你直接做」，内核沙箱也按同一
# 口径放开（danger-full-access ⇒ 不再材料化临时授权，命令能跑且审批策略为 never）。
# 只读档 / 需确认档**保持** workspace-write：那两档要的就是窄。
# 代价（写进文档，不许含糊）：danger-full-access 下内核不再自己把写框在工作区里；
# 越界判定改由梨侧门禁（/api/agent/authorize → decide_write）承担。
# T-443（D1-4）之后门禁**拿得到真实参数**（内核 P-05 带 file_path / command，见
# docs/T-443-越界确认与真实参数.md），所以「区内放行、区外问/拒、危险命令要确认」
# 这三条现在真的能判 —— 改动前门禁只收到 args_digest，那一格是假承诺。
# 部署想把这层围栏要回来，设 LZH_DSH_KERNEL_SANDBOX=workspace-write 即可（显式优先）。
KERNEL_SANDBOX_ENV = "LZH_DSH_KERNEL_SANDBOX"
KERNEL_SANDBOX_MODES = frozenset({"read-only", "workspace-write", "danger-full-access"})
KERNEL_SANDBOX_FOR_ACCESS_MODE: dict[str, str] = {
    "read_only": "workspace-write",
    "workspace_write": "workspace-write",
    "auto": "danger-full-access",
    "full": "danger-full-access",
}


def kernel_sandbox_mode(access_mode: str | None = None) -> str:
    """本轮内核沙箱档位：部署显式改道 > 梨侧权限档映射 > 保守默认。

    显式改道优先，是因为「围栏要不要」是部署事实，不是权限档能推断的；写错的值按
    保守默认处理（不认识的档位一律 workspace-write），绝不因为拼错而放开。
    """
    explicit = (os.environ.get(KERNEL_SANDBOX_ENV) or "").strip().lower()
    if explicit in KERNEL_SANDBOX_MODES:
        return explicit
    mode = (access_mode or "").strip().lower()
    return KERNEL_SANDBOX_FOR_ACCESS_MODE.get(mode, ASSISTANT_PERMISSION_MODE)


# ---------- T-443（D1-3）：审批策略与沙箱档解耦，四档一律 ask ----------
# 病（审计 docs/audit/parity-domainB-kernel.md 的 D1-3）：上游把「沙箱档」和「审批策略」
# 绑在同一个环境变量上（base bundle: DSH_PERMISSION_MODE === 'danger-full-access'
# ? 'never' : 'ask'）⇒ 我们把自动执行 / 完全权限的内核沙箱放开之后，
# 越界写与危险命令在内核侧**一次确认都没有**。本体不是这样：同名 auto 档是
# (danger-full-access, ask)（packages/interaction/permission-presets/src/index.ts:81-92），
# 沙箱放开不等于不再问。
# 治：显式下发 LZH_APPROVAL_POLICY=ask（内核 base bundle 的 P-12 分支读它，见
# dsh/patches/P-12-approval-policy-decouple.patch），**四档一律 ask**：
#   · 工作区内写仍免确认 —— 那是 auto 的定义（梨侧门禁判区内即放行，不问）；
#   · 越界写 / 危险命令的「问」由梨侧审批卡承担（/api/agent/authorize 的工单），
#     内核这一侧只保证它自己不把 ask 压成 never。
# 显式下发而不是「没有就不设」：父进程或上游缺省一旦变回 never，用户会在毫不知情的
# 情况下失去全部确认 —— 这里宁可覆盖，也不许静默退化。
APPROVAL_POLICY_ENV = "LZH_APPROVAL_POLICY"
# 部署改道口（确实要无人值守、一律不问时才设 never；显式优先，方向故意写窄）。
APPROVAL_OVERRIDE_ENV = "LZH_DSH_KERNEL_APPROVAL"
KERNEL_APPROVAL_POLICIES = frozenset({"ask", "never"})


def kernel_approval_policy() -> str:
    """本轮内核审批策略：部署显式改道 > 缺省 ask。

    缺省恒为 ask：沙箱放开（danger-full-access）**不再**顺带把审批压成 never ——
    这是 D1-3 的唯一修法，也是本体 auto 档的口径。
    """
    explicit = (os.environ.get(APPROVAL_OVERRIDE_ENV) or "").strip().lower()
    return explicit if explicit in KERNEL_APPROVAL_POLICIES else "ask"

# ---------- provider → DSH 真正读取的环境变量（T-092） ----------
# 证据全部来自 dsh 0.2.1-rc.3 源码，勿凭印象增改：
#   1) pi-ai 目录型 provider 的默认密钥变量名
#      packages/llm/llm-pi-ai/src/provider-data.generated.ts:9-51
#      （deepseek→DEEPSEEK_API_KEY 见 :18，openai→OPENAI_API_KEY 见 :33，
#        anthropic→ANTHROPIC_API_KEY 见 :12，nvidia→NVIDIA_API_KEY 见 :32）
#   2) 路由显式 apiKeyEnv 优先，且一旦命名、取不到就必须失败（不许静默回落）
#      packages/llm/llm-pi-ai/src/index.ts:188-198
#   3) 名字最终从启动环境取，process env 是「最可信层」
#      packages/llm/llm-pi-ai/src/auth.ts:203-215
#      packages/util/launch-environment/src/index.ts:16-19
#   4) llm-deepseek 插件另读端点变量 $DEEPSEEK_BASE_URL
#      packages/llm/llm-deepseek/src/config.ts:115-119
#   5) 模型 id 不走环境变量：由 profile 的 agent-default-model 决定
#      dsh-home/profiles/lzh-assistant/cordis.patch.yml:13-16
#   6) DEEPSEEK_PROVIDER_ID 不是环境变量，是 web 搜索的 provider 常量
#      packages/web/web-search-deepseek/src/provider.ts:27
# --- 协议、凭证与结果类型定义（已提炼至 app.core.dsh.protocols）---
from app.core.dsh.protocols import (
    KEY_ENV_NAME,
    NO_KEY_PROVIDERS,
    NON_RETRYABLE_KINDS,
    PLACEHOLDER_KEY_ENV,
    PLACEHOLDER_KEY_VALUE,
    PROFILE_KEY_ENV,
    PROVIDER_BASE_URL_ENV,
    PROVIDER_KEY_ENV,
    RETRYABLE_KINDS,
    ROUTE_DECLARED_KEY_ENV,
    STATUS_ALL_MODELS_FAILED,
    STATUS_CAPABILITY_GAP,
    STATUS_EMPTY_REPLY,
    STATUS_GATE_UNREACHABLE,
    STATUS_NONZERO_EXIT,
    STATUS_NOT_CONFIGURED,
    STATUS_OK,
    STATUS_PROVIDER_ERROR,
    STATUS_SPAWN_ERROR,
    STATUS_TIMEOUT,
    FAILURE_KIND_INVALID_KEY,
    FAILURE_KIND_OTHER,
    FAILURE_KIND_QUOTA,
    FAILURE_KIND_TOOL_DENIED,
    DshAttempt,
    DshCapability,
    DshFallbackPolicy,
    DshResult,
    GateProbe,
    _ALL_KEY_ENV_NAMES,
    _FERNET_PREFIX_HINT,
    _REDACTED,
    _SK_PATTERN,
    _STDERR_TAIL_LIMIT,
    _mask,
    _redact,
    _redact_env,
)


def _packaged_app_root() -> Optional[Path]:
    """打包态定位应用安装根目录（$INSTDIR，即 resources/backend/libai-backend.exe 向上 3 级）。"""
    env_root = (os.environ.get("LIBAI_APP_ROOT") or "").strip()
    if env_root:
        return Path(env_root)
    if getattr(sys, "frozen", False) or getattr(sys, "_MEIPASS", None):
        try:
            exe = Path(sys.executable).resolve()
            # <INSTDIR>/resources/backend/libai-backend.exe -> parents[2] == <INSTDIR>
            if len(exe.parents) >= 3 and exe.parents[1].name.lower() == "resources":
                return exe.parents[2]
        except OSError as exc:
            logger.debug("[DSH] 解析打包应用根目录失败: %s", exc)
    return None


def _ensure_persistent_dsh_runtime(app_root: Path) -> Optional[Path]:
    """优先命中 $INSTDIR/runtime/dsh；若安装器阶段未解压（或存在待升级 tar）则原子兜底解压。"""
    runtime_parent = app_root / "runtime"
    runtime_dir = runtime_parent / "dsh"
    entry = runtime_dir / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    bundle_dir = app_root / "resources" / "dsh-bundle"
    tar_path = bundle_dir / "dsh-runtime.tar"
    sha_path = bundle_dir / "dsh-runtime.sha256"
    sha_marker = runtime_dir / ".sha256"

    need_extract = not entry.is_file()
    if not need_extract and tar_path.is_file() and sha_path.is_file():
        try:
            expected_sha = sha_path.read_text(encoding="ascii").strip()
            installed_sha = sha_marker.read_text(encoding="ascii").strip() if sha_marker.is_file() else ""
            if expected_sha and expected_sha != installed_sha:
                need_extract = True
        except OSError as exc:
            logger.debug("[DSH] 读取 dsh sha256 校验标记失败: %s", exc)

    if not need_extract:
        return entry

    if tar_path.is_file():
        import shutil
        import tarfile
        import uuid

        runtime_parent.mkdir(parents=True, exist_ok=True)
        lock_path = runtime_parent / ".dsh_extract.lock"
        lock_fd = None
        try:
            # 进程间排他锁：防止双后端并发兜底解压互相写坏 runtime/dsh
            try:
                lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                # 另一个进程正在解压，等待最多 30s 后复查结果
                deadline = time.monotonic() + 30.0
                while lock_path.exists() and time.monotonic() < deadline:
                    time.sleep(0.25)
                if entry.is_file():
                    return entry
                return None

            # 拿锁后二次确认（可能刚被前一进程解完）
            if entry.is_file() and not tar_path.is_file():
                return entry

            staging_dir = runtime_parent / f"_dsh_staging_{os.getpid()}_{uuid.uuid4().hex[:8]}"
            backup_dir = runtime_parent / f"_dsh_backup_{os.getpid()}_{uuid.uuid4().hex[:8]}"
            try:
                staging_dir.mkdir(parents=True, exist_ok=True)
                with tarfile.open(tar_path, "r") as tf:
                    tf.extractall(staging_dir, filter="data")
                staging_entry = staging_dir / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
                if not staging_entry.is_file():
                    raise RuntimeError("解压后的 staging 目录缺少 bin.js")
                if sha_path.is_file():
                    (staging_dir / ".sha256").write_text(
                        sha_path.read_text(encoding="ascii").strip(),
                        encoding="ascii",
                    )
                # 原子切换：先挪走旧 runtime/dsh，再把完整 staging 改名到位；失败即回滚
                moved_old = False
                if runtime_dir.exists():
                    os.replace(runtime_dir, backup_dir)
                    moved_old = True
                try:
                    os.replace(staging_dir, runtime_dir)
                except Exception:
                    if moved_old and backup_dir.exists() and not runtime_dir.exists():
                        os.replace(backup_dir, runtime_dir)
                    raise
                if moved_old and backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
                try:
                    tar_path.unlink()
                except OSError as exc:
                    logger.debug("[DSH] 清理临时 dsh-runtime.tar 失败: %s", exc)
                return entry
            except Exception as exc:
                logger.warning("[DSH] 自动兜底解压 dsh-runtime.tar 失败: %s", exc)
                shutil.rmtree(staging_dir, ignore_errors=True)
        finally:
            if lock_fd is not None:
                try:
                    os.close(lock_fd)
                except OSError as exc:
                    logger.debug("[DSH] 关闭解压锁句柄失败: %s", exc)
                try:
                    lock_path.unlink()
                except OSError as exc:
                    logger.debug("[DSH] 移除解压锁文件失败: %s", exc)
    return entry if entry.is_file() else None


def _cli_entry() -> Path:
    env_cli = (os.environ.get("DSH_CLI_ENTRY") or "").strip()
    if env_cli:
        return Path(env_cli)
    app_root = _packaged_app_root()
    if app_root is not None:
        persistent_entry = _ensure_persistent_dsh_runtime(app_root)
        if persistent_entry is not None:
            return persistent_entry
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "dsh-runtime" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js",
        here.parents[2] / "dsh-runtime" / "lib" / "bin.js",
        here.parents[3] / "dsh" / "cli" / "lib" / "bin.js",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "dsh" / "cli" / "lib" / "bin.js")
        candidates.insert(0, Path(meipass) / "dsh" / "cli" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js")
    for p in candidates:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    if app_root is not None:
        return app_root / "runtime" / "dsh" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    return (
        Path(meipass) / "dsh" / "cli" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        if meipass
        else (here.parents[2] / "dsh-runtime" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js")
    )


def default_dsh_home() -> Path:
    """DSH home 的默认落点（调用时取 paths 的 module 属性，禁止 from-import 常量）。"""
    return lzh_paths.dsh_home_dir()


def _dsh_home() -> Path:
    """DSH_HOME 环境变量优先（排除宿主机全局 ~/.dsh 污染），未设时落到软件目录内的 DATA_DIR/dsh-home。"""
    raw = (os.environ.get("DSH_HOME") or "").strip()
    if raw:
        try:
            candidate_path = Path(raw)
            if candidate_path.resolve() != (Path.home() / ".dsh").resolve():
                return candidate_path
        except Exception:
            return Path(raw)
    return default_dsh_home()


def __getattr__(name: str):
    """PEP 562：DEFAULT_DSH_HOME 在**取属性时**现算（原因见文件头常量处的注释）。"""
    if name == "DEFAULT_DSH_HOME":
        return str(default_dsh_home())
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _node_bin() -> str:
    env_node = (os.environ.get("DSH_NODE") or "").strip()
    if env_node:
        return env_node
    import shutil
    found = shutil.which(DEFAULT_NODE)
    if found:
        return found
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "playwright" / "driver" / ("node.exe" if sys.platform == "win32" else "node")
        if bundled.is_file():
            return str(bundled)
    return DEFAULT_NODE


#: 只读档 profile（与 dsh_profile.TIER_PROFILES["read_only"] 同值；不 import 以免环）
READ_ONLY_PROFILE = "lzh-brain"
#: 三份助手 profile：都要挂同一层「关掉用户级全局 MCP」的覆盖层
ASSISTANT_PROFILES = frozenset({"lzh-brain", "lzh-brain-rw", "lzh-brain-full"})
#: 覆盖层（CLI `--patch` 是最后生效的一层，能关掉用户级全局 MCP）
ASSISTANT_OVERLAY_PATH = (
    Path(__file__).resolve().parents[3] / "dsh" / "lzh-plugin" / "profile-brain" / "assistant-overlay.yml"
)
#: 显式放行用户级全局 MCP（默认不带：实测 rea-mcp 会让请求头多 908KB ≈ 227k tokens）
GLOBAL_MCP_ENV = "LZH_DSH_GLOBAL_MCP"


def _global_mcp_kept() -> bool:
    raw = str(os.environ.get(GLOBAL_MCP_ENV) or "").strip().lower()
    return raw in ("1", "on", "true", "yes")


def _assistant_overlay_args(profile_name: str) -> list[str]:
    """助手内核在用户层之后追加一个覆盖层：关掉用户级全局 MCP（如 rea-mcp）。

    为什么不在 profile 的 cordis.patch.yml 里写 `- id: rea-mcp / disabled: true`：
    用户层是**在 profile 层之后**才插入这一条的，profile 层改写时它还不存在，
    内核实测报 `patch: entry "rea-mcp" not found`，disable 不生效。

    为什么三档都加（2026-11-08）：只给只读档加时，auto/full 档的请求头里工具
    schema 达 908KB（278 个工具）≈ 227k tokens，直接把 256k 上下文模型顶成
    CONTEXT_WINDOW_EXCEEDED。产品自己的外部 MCP 走受管段注入，不受这层影响。
    """
    name = (profile_name or "").strip()
    if name not in ASSISTANT_PROFILES or _global_mcp_kept():
        return []
    try:
        if ASSISTANT_OVERLAY_PATH.is_file():
            return ["--patch", str(ASSISTANT_OVERLAY_PATH)]
        logger.warning("[dsh] 助手覆盖层缺失（全局 MCP 会被带进来）: %s", ASSISTANT_OVERLAY_PATH)
    except OSError as exc:
        logger.warning("[dsh] 助手覆盖层不可用（%s）", type(exc).__name__)
    return []


def _profile_name(profile: str | None = None, access_mode: str | None = None) -> str:
    """内核真正要跑的 profile 名。

    调用方点名（参数或 DSH_PROFILE）⇒ 逐位用它，既有语义不变。
    没点名 ⇒ 默认入口 lzh-brain 按**档位**落到三档 profile 的那一份（T-165）：
    read_only→lzh-brain（保守的只读基线）、workspace_write→lzh-brain-rw、
    full→lzh-brain-full。哪一份允许什么由 ACCESS_MODE_ALLOWS 判定，闸门按档放行。
    """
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
        except Exception as exc:  # noqa: BLE001 - 解析失败就落默认 profile（安全侧）
            logger.warning(
                "[dsh] 档位 %s → profile 解析失败（%s），回落 %s",
                mode,
                type(exc).__name__,
                DEFAULT_PROFILE,
            )
    return DEFAULT_PROFILE


def _tier_for_gate_profile(gate_profile: str | None) -> str:
    """门禁身份 → 入口档位（反向查 api/agent.py 的 PROFILE_TIERS；查不到按 global）。"""
    identity = (gate_profile or "").strip() or GATE_DEFAULT_PROFILE
    try:
        from app.api.agent import PROFILE_TIERS

        return str(PROFILE_TIERS.get(identity) or "global")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[dsh] 读不到 profile→档位映射（%s），按 global 现读策略", type(exc).__name__)
        return "global"


def _prepare_tier_profile(profile_name: str) -> tuple[bool, str]:
    """按仓库模板把「按档拆出来的 profile」幂等落盘（T-165）。

    只处理 dsh_profile 的三档 profile（lzh-brain-rw / lzh-brain-full）；其它名字一律
    原样放过（人工维护的 profile 一个字节都不动）。连续两次调用不写文件。
    """
    try:
        from app.core import dsh_profile
    except Exception as exc:  # noqa: BLE001
        return False, f"无法导入 app.core.dsh_profile（{type(exc).__name__}）"
    if not dsh_profile.is_tier_profile(profile_name):
        return True, f"{profile_name} 不是按档拆出来的 profile，跳过落盘"
    return dsh_profile.materialize_tier_profile(profile_name, dsh_home=_dsh_home())


def _profile_dir(profile_name: str) -> Path:
    return _dsh_home() / "profiles" / profile_name


def _cli_workdir(entry: Path) -> Path:
    """CLI 包根：<root>/apps/cli/lib/bin.js -> <root>（入口自检与兜底用，不再是 spawn cwd）。"""
    parent = entry.parent
    if parent.name == "lib" and parent.parent.name == "cli" and len(entry.parents) >= 4:
        return entry.parents[3]
    return parent if parent.is_dir() else Path.cwd()


def _workspace_root() -> Path:
    """内核的**工作区根** = 梨最好食软件根目录（T-326 / D-26）。

    为什么必须显式给：DSH 的 sandbox-policy / fs-sandbox 都用 process.cwd() 当
    workspaceRoot，而 spawn cwd 原先是 **DSH 源码包根**（apps/cli/lib/bin.js 的上一级）。
    于是内核眼里的"工作区"是 DSH 自己的源码目录：
      · 模型读 backend/app/main.py 会被判**越界**（实测 stderr：read 报 cannot read，
        模型于是反复重试到 110s 超时）；
      · 写文件被框在 DSH 源码里，而真正该保护的东西（用户的作品、本仓源码）反而不受管。
    把 cwd 钉成软件根，工作区围栏才围住该围的东西：写只限软件目录内，越界由 DSH 的
    sandbox 自己拒绝 —— 这是"用 DSH 的机制做护栏"，不是"关掉全部工具"。

    部署改道（安装版/搬到别处）：LZH_DSH_WORKSPACE 显式点名；不设就按本仓根目录
    （dsh_bridge.py -> core -> app -> backend -> 仓库根）。
    """
    explicit = (os.environ.get(WORKSPACE_ROOT_ENV) or "").strip()
    if explicit:
        candidate = Path(explicit)
        if candidate.is_dir():
            return candidate
        logger.warning(
            "[dsh] %s=%s 不是目录，按本仓根目录处理", WORKSPACE_ROOT_ENV, explicit
        )
    root = Path(__file__).resolve().parents[3]
    return root if root.is_dir() else Path.cwd()


def _kernel_cwd(entry: Path) -> Path:
    """内核子进程的 cwd = 软件根目录（= DSH 的 workspaceRoot）。

    实测（2026-11-01）：bin.js 的资源解析不依赖 cwd —— 在软件根目录下跑
    `node <cli> --profile lzh-brain-full --dump-config` 退出码 0 且完整打印
    profile 组合树，所以不必再把 cwd 钉在 DSH 包根。
    """
    root = _workspace_root()
    if not root.is_dir():
        fallback = _cli_workdir(entry)
        logger.warning("[dsh] 软件根目录不可用（%s），cwd 回落 CLI 包根 %s", root, fallback)
        return fallback
    return root


def dsh_available(profile: str | None = None) -> tuple[bool, str]:
    """静态检查：node 可执行、CLI 入口存在、profile 目录存在。"""
    node = _node_bin()
    node_path = shutil.which(node)
    if not node_path:
        return False, f"node 不可执行：PATH 中找不到 {node!r}"
    entry = _cli_entry()
    if not entry.is_file():
        return False, f"DSH CLI 入口不存在：{entry}"
    name = _profile_name(profile)
    profile_dir = _profile_dir(name)
    if not profile_dir.is_dir():
        return False, f"DSH profile 目录不存在：{profile_dir}"
    return True, f"cli={entry} profile={name} node={node_path}"


def _pick_model(
    cfg: dict, model_id: str | None = None, provider: str | None = None
) -> dict | None:
    """挑出「当前选中模型」。

    优先级（T-111R 修正过顺序，别再改回去）：
    DSH_MODEL_ID（人工钉死）> activeModelId / defaultModelId / default_model（用户在
    模型管理里选的）> DEFAULT_MODEL_ID（内置常量）> 列表第一个。

    为什么要改：DEFAULT_MODEL_ID 原先排在配置选择之前，于是「配置里只要有 agnes 就
    永远选 agnes」——用户选 nvidia 也会被静默改回 agnes，模型管理等于失效。

    P1-4：``provider`` 给定时按 (provider, modelId) 精确选 —— 配置里
    `google/gemini-3.8-flash` 与 `custom/gemini-3.8-flash` 同 id，只按 modelId
    会选到另一个供应商的条目。
    """
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    if not models:
        return None
    want = (model_id or os.environ.get("DSH_MODEL_ID") or "").strip()
    want_provider = str(provider or "").strip().lower()
    if want:
        for key in ("modelId", "id", "name"):
            for model in models:
                if model.get(key) != want:
                    continue
                if want_provider and str(model.get("provider") or "").strip().lower() != want_provider:
                    continue
                return model
        # 点名了供应商却查无此条：不拿另一个供应商的同名模型顶替（那会静默串台）
        if want_provider:
            return None
    if want_provider:
        # 只点名 provider 没点名 model（孵化 payload provider）：选该家启用
        # 模型（active/default 优先），查无此家返回 None，不拿别家顶替——
        # 否则 payload key 绑定这家、候选却是别家，临时 key 永远落不了地。
        same_provider = [
            m for m in models
            if str(m.get("provider") or "").strip().lower() == want_provider
            and m.get("enabled", True) is not False
        ]
        if not same_provider:
            return None
        for field in ("activeModelId", "defaultModelId"):
            target = cfg.get(field)
            for model in same_provider:
                if target in (model.get("id"), model.get("modelId")):
                    return model
        return same_provider[0]
    for field in ("activeModelId", "defaultModelId"):
        target = cfg.get(field)
        if target:
            for model in models:
                if target in (model.get("id"), model.get("modelId")):
                    return model
    default_model = cfg.get("default_model")
    if default_model:
        for model in models:
            if default_model in (model.get("modelId"), model.get("name")):
                return model
    for key in ("modelId", "id", "name"):
        for model in models:
            if model.get(key) == DEFAULT_MODEL_ID:
                return model
    return models[0]


def _decrypt_with_backend_cwd(ciphertext: str) -> tuple[str, str]:
    """在 backend 目录下解密（pydantic 按 CWD 找 .env，必须先 chdir 再 import）。"""
    backend_dir = Path(__file__).resolve().parents[2]
    prev_cwd = os.getcwd()
    try:
        os.chdir(backend_dir)
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        from app.core.pipeline_config import settings

        if not str(getattr(settings, "SECRET_KEY", "") or "").strip():
            return "", "SECRET_KEY 未配置（backend/.env 未加载），无法解密 API key"
        # 延迟导入：避免模块级拉起配置，也避免 crypto 导入期的自动生成临时密钥掩盖缺配置
        from app.core.crypto import decrypt_api_key

        plain = decrypt_api_key(ciphertext) or ""
        if not plain:
            return "", "API key 解密失败（SECRET_KEY 不匹配或密文损坏）"
        return plain, ""
    except ImportError as exc:
        return "", f"无法导入 app.core.crypto（{type(exc).__name__}）"
    except Exception as exc:  # noqa: BLE001 - 规范要求此处不抛，只回报原因
        logger.warning("[dsh] 解密 API key 异常：%s", type(exc).__name__)
        return "", f"解密 API key 异常（{type(exc).__name__}）"
    finally:
        os.chdir(prev_cwd)


def _model_config_path() -> Path:
    """模型配置路径：与设置页/运行时同源（paths.model_config_path，可被
    LZH_MODEL_CONFIG_PATH 改道），不在这里自己拼路径。"""
    from app.core.paths import model_config_path

    return model_config_path()


def _key_env_for(provider: str) -> str | None:
    """provider → DSH 侧真读的密钥变量名；未知返回 None。

    T-486：本地家族（NO_KEY_PROVIDERS）也返回一个**占位变量名** —— 内核按 apiKeyEnv
    判断路由可用性，声明缺失就直接 `No API key for provider`，与是否真的需要鉴权无关。
    """
    name = (provider or "").strip().lower()
    return (
        PROVIDER_KEY_ENV.get(name)
        or ROUTE_DECLARED_KEY_ENV.get(name)
        or PLACEHOLDER_KEY_ENV.get(name)
    )


def _project_provider_keys(cfg: dict) -> None:
    """T-384：密钥真源已上移到 providers[].apiKeys，这里投影回模型行（只读视图）。

    本模块直接读原始 JSON（不经 load_model_config），所以兼容层必须就地做一次：
    没有这一步，「用户在模型管理里配的 key」在账本形态下就注入不进子进程了。
    providers 段不存在时什么都不做（旧配置形态照旧）。
    """
    providers = {
        str(p.get("id") or ""): p for p in (cfg.get("providers") or []) if isinstance(p, dict)
    }
    if not providers:
        return
    for model in (cfg.get("models") or []):
        if not isinstance(model, dict) or model.get("apiKeys"):
            continue
        provider = providers.get(str(model.get("providerId") or ""))
        if provider is not None and isinstance(provider.get("apiKeys"), list):
            model["apiKeys"] = provider["apiKeys"]


def _read_model_key(model: dict) -> tuple[str, str]:
    """取出 model 的可用明文 key；失败返回 ("", 原因)，原因不含 key 本身。

    P1：不再死取 apiKeys[0]。账本里可能第一条被用户禁用、或空值，
    必须按顺序找第一条「启用且能解密」的 key。
    """
    model_id = model.get("modelId") or model.get("id") or "?"
    api_keys = model.get("apiKeys") or []
    if not api_keys:
        return "", f"模型 {model_id} 没有 apiKeys"
    last_decrypt_error = ""
    for index, entry in enumerate(api_keys):
        if isinstance(entry, dict):
            if entry.get("enabled", True) is False:
                continue
            blob = str(entry.get("key") or "")
            encrypted = bool(entry.get("encrypted")) or blob.startswith(_FERNET_PREFIX_HINT)
        else:
            blob = str(entry or "")
            encrypted = blob.startswith(_FERNET_PREFIX_HINT)
        if not blob:
            continue
        if not encrypted:
            return blob, ""
        plain, why = _decrypt_with_backend_cwd(blob)
        if plain:
            return plain, ""
        last_decrypt_error = str(why or "")
        logger.warning("[dsh] 模型 %s 的 apiKeys[%d] 解密失败（%s），继续尝试下一把", model_id, index, why)
    suffix = f"；最后一次解密失败：{last_decrypt_error}" if last_decrypt_error else ""
    return "", f"模型 {model_id} 没有启用且可用的 apiKeys（key 为空或已禁用）{suffix}"


def _mask(key: str) -> str:
    """复用 crypto.mask_api_key；延迟导入，避免模块级拉起配置。"""
    try:
        from app.core.crypto import mask_api_key
    except Exception as exc:  # noqa: BLE001 - 打码失败也不能让注入中断
        logger.warning("[dsh] 无法导入 mask_api_key（%s），按全掩码处理", type(exc).__name__)
        return "****"
    return mask_api_key(key)


# ---------- T-114：按 profile 声明的路由注入（凭据 ↔ 路由对齐） ----------
# 内核只认 profile 里声明的 provider 路由，每条路由要的变量名由它自己的 apiKeyEnv 决定。
# T-092 只按「选中模型的 provider」注入（nvidia ⇒ NVIDIA_API_KEY）；当 profile 声明的是
# agnes→LZH_LLM_KEY 时，注入的那个名字根本没人读，内核起来就报 MISSING_CREDENTIAL
# （实测 stderr：no credential for provider route "agnes"; LZH_LLM_KEY is not set）。
# 现在的规则：注入名 = profile 声明的路由 apiKeyEnv ∪ 选中模型 provider 的变量名。
# 多一个也不注（绝不把全仓 key 倒进子进程），少一个也不许静默（缺的逐项点名）。


# YAML 标量两头的引号：路由名／apiKeyEnv 偶尔带引号，解析时统一剥掉
_UNQUOTE = "'" + '"'


def _profile_route_declarations(profile_name: str) -> tuple[list[tuple[str, str | None]], str]:
    """profile 的 llm-pi-ai 段声明了哪些路由：[(route, apiKeyEnv 或 None)]。

    行式解析（本仓不许加 yaml 依赖）：顶格「- id: llm-pi-ai」起一条，其下 providers
    那一层的键就是路由名，路由内的 apiKeyEnv 就是 DSH 真正读取的变量名。
    看不懂的行一律忽略，绝不猜。
    """
    text, why = _read_profile_patch(profile_name)
    if not text:
        return [], why
    order: dict[str, str | None] = {}
    in_entry = False
    providers_indent: int | None = None
    route_indent: int | None = None
    current = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if stripped.startswith("- ") and indent == 0:
            key, _, value = stripped[2:].partition(":")
            in_entry = key.strip() == "id" and value.strip().strip(_UNQUOTE) == "llm-pi-ai"
            providers_indent = route_indent = None
            current = ""
            continue
        if not in_entry:
            continue
        key, sep, value = stripped.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip().strip(_UNQUOTE)
        if key == "providers" and not value:
            providers_indent = indent
            route_indent = None
            continue
        if providers_indent is None:
            continue
        if indent <= providers_indent:
            providers_indent = route_indent = None
            continue
        if not value and (route_indent is None or indent == route_indent):
            route_indent = indent
            current = key
            order.setdefault(key, None)
            continue
        if route_indent is not None and indent > route_indent and key == "apiKeyEnv" and value:
            if current and not order.get(current):
                order[current] = value
    return list(order.items()), ""


def _deployment_key(name: str) -> str:
    """backend 部署配置里同名的凭据（backend/.env 经 pydantic 加载）；没有返回空串。

    为什么需要这一层：本仓没有 load_dotenv，.env 不进 os.environ，于是「部署方给出的
    那张 key」在旧实现里永远进不了子进程环境——明明配了、内核却报没有凭据。
    """
    if not name:
        return ""
    try:
        from app.core.pipeline_config import settings
    except Exception as exc:  # noqa: BLE001 - 读不到部署配置就只按模型管理算
        logger.warning("[dsh] 无法读取 backend 配置（%s），本次跳过部署凭据层", type(exc).__name__)
        return ""
    return str(getattr(settings, name, "") or "").strip()


def _resolve_key(
    env: dict[str, str], env_name: str, provider: str, models: list[dict]
) -> tuple[str, str]:
    """给某个变量名找一把 key：返回 (key, 来源说明)；取不到返回 ("", 缺什么)。

    优先级沿用 T-092，只是把「环境」这一层补全：子进程 env 已有 > backend/.env
    > 模型管理里该 provider 的 apiKeys（解密）。
    """
    existing = (env.get(env_name) or "").strip()
    if existing:
        return existing, f"沿用已存在的 {env_name}（长度 {len(existing)}）"
    deployed = _deployment_key(env_name)
    if deployed:
        return deployed, f"取自 backend 配置 {env_name}（长度 {len(deployed)}）"
    wanted = (provider or "").strip().lower()
    matched = [
        m for m in models if wanted and str(m.get("provider") or "").strip().lower() == wanted
    ]
    if not matched:
        return "", f"provider={wanted or '?'} 在模型管理里没有条目，取不到它的 key"
    # 优先尝试 enabled!=False 的条目，避免已禁用的旧 custom 端点密钥串台到启用端点
    matched.sort(key=lambda m: (0 if m.get("enabled", True) else 1))
    why = f"provider={wanted} 的密钥不可用"
    for model in matched:
        plain, read_why = _read_model_key(model)
        if plain:
            return plain, f"取自模型管理 provider={wanted}（长度 {len(plain)}）"
        why = read_why
    return "", why


def _inject_provider_key(
    env: dict[str, str], *, profile: str | None = None, candidate: dict | None = None,
    override_key: str = "", override_provider: str = "",
) -> tuple[bool, str]:
    """把密钥注入到 DSH **真正读取**的变量名（profile 声明的路由 + 选中的模型）。

    candidate（T-129）：这一次尝试的候选模型（provider / modelId / baseUrl）。回退链
    换候选时，要注入的是**候选**那条路由的 key，否则「路由指向候选、密钥还是原模型的」
    —— 又是 T-114 那个「注入了但没人读」的坑。不传 = 用户选中的模型。

    返回 (ok, 说明)；说明里只出现变量名与长度，绝不出现密钥值，绝不抛。
    失败 = **内核会用到的那条路由**拿不到 key —— 即「选中的模型」或 profile 的
    agent-default-model 二者之一；此时一个变量也不写（不写半成品 env）。
    其余声明了但我们没有 key 的路由：不瞎填、在说明里逐项点名，不拦启动。
    """
    cfg_path = _model_config_path()
    if not cfg_path.is_file():
        return False, f"模型配置不存在：{cfg_path}"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"模型配置读取失败（{type(exc).__name__}）"

    _project_provider_keys(cfg)
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    model = candidate if isinstance(candidate, dict) and candidate else _pick_model(cfg)
    if not model:
        return False, "模型配置里没有任何 model 条目"
    model_id = model.get("modelId") or model.get("id") or "?"
    provider = str(model.get("provider") or "").strip().lower()
    name = _profile_name(profile)

    declarations, decl_why = _profile_route_declarations(name)

    # 目标变量名 → 需要它的 route/provider（声明在前、选中模型在后：顺序确定可测）
    targets: dict[str, str] = {}
    for route, key_env in declarations:
        if key_env:
            targets.setdefault(key_env, route)
    if provider in NO_KEY_PROVIDERS:
        # T-486：本地端点不需要真密钥，但**必须**声明并注入占位值（见 PLACEHOLDER_KEY_ENV）。
        selected_env: str | None = None
        placeholder_env = _key_env_for(provider)
        if placeholder_env:
            targets.setdefault(placeholder_env, provider)
    else:
        selected_env = _key_env_for(provider)
        if selected_env is None:
            known = ", ".join(sorted(set(PROVIDER_KEY_ENV) | set(ROUTE_DECLARED_KEY_ENV)))
            return False, (
                f"provider={provider!r}（model={model_id}）在 DSH 侧没有对应环境变量；"
                f"已知映射：{known}。需要在 profile 里为该 provider 声明路由与 apiKeyEnv"
            )
        targets.setdefault(selected_env, provider)

    # 内核**真正会用的**是 profile 的 agent-default-model：它不是选中的那个模型时，
    # 那条 route 也必须拿得到 key，否则「注入成功」只是幻觉 —— 内核一启动就在那条
    # route 上报 MISSING_CREDENTIAL（就是 T-114 的现场）。所以它和选中模型一样是硬要求。
    default_provider, default_model, _default_why = _profile_default_model(name)
    default_provider = default_provider.strip().lower()
    required: set[str] = set()
    if selected_env:
        required.add(selected_env)
    if default_provider:
        # 本地家族的默认路由同样要有占位变量（否则内核在它上面报 No API key）
        default_env = _key_env_for(default_provider)
        if default_env:
            targets.setdefault(default_env, default_provider)
            if default_provider not in NO_KEY_PROVIDERS:
                required.add(default_env)

    # payload 临时 key 按 provider 绑定，不按 env 名匹配：回退链换到同 env 名的
    # 另一家（如 agnes→custom 同为 LZH_LLM_KEY）时，临时 key 不许串过去，
    # 该候选改用自己的配置 key。override_provider 为空 = 旧调用方未声明绑定，
    # 沿用「只覆盖选中候选」的既有口径。
    _bound_provider = str(override_provider or "").strip().lower()
    _override_applies = bool(override_key) and (
        not _bound_provider or _bound_provider == provider
    )

    staged: dict[str, str] = {}
    injected: list[str] = []
    missing: list[str] = []
    for env_name, owner in targets.items():
        if owner in NO_KEY_PROVIDERS:
            staged[env_name] = (env.get(env_name) or "").strip() or PLACEHOLDER_KEY_VALUE
            injected.append(f"{env_name}←{owner}（本地端点不需要真密钥，填占位值）")
            continue
        if _override_applies and selected_env and env_name == selected_env:
            # payload 临时覆盖（前端 model.apiKey）：只进本轮子进程 env，
            # 不落盘；说明里只出现掩码，绝不出现明文。
            key, how = override_key, f"payload 临时覆盖 {_mask(override_key)}（不落盘）"
        else:
            # 选中候选的 env 即使与 profile 声明路由同名，key 也按候选自己的
            # provider 取，不按声明路由的 owner 取（同 env 名跨 provider 串 key）。
            _owner_for_key = (
                provider if (selected_env and env_name == selected_env) else owner
            )
            key, how = _resolve_key(env, env_name, _owner_for_key, models)
        if not key:
            missing.append(f"{env_name}（route/provider={owner}：{how}）")
            continue
        staged[env_name] = key
        injected.append(f"{env_name}←{owner}（{how}）")
        logger.info(
            "[dsh] 凭据注入 %s=%s（provider=%s model=%s profile=%s）",
            env_name,
            _mask(key),
            owner,
            model_id,
            name,
        )

    unmet = sorted(name_ for name_ in required if name_ not in staged)
    if unmet:
        detail = "，".join(missing) or "、".join(unmet)
        return False, (
            f"内核要用的路由拿不到密钥（选中的是 {provider}/{model_id}"
            f"{'，profile 默认 ' + default_provider + '/' + default_model if default_provider and default_provider != provider else ''}"
            f"）：{detail}；未注入任何变量，拒绝启动内核"
        )

    if selected_env:
        base_env = PROVIDER_BASE_URL_ENV.get(provider)
        base_url = str(model.get("baseUrl") or "").strip()
        if (
            base_env
            and base_url.startswith(("http://", "https://"))
            and not (env.get(base_env) or "").strip()
        ):
            staged[base_env] = base_url

    env.update(staged)

    notes = list(injected)
    if provider in NO_KEY_PROVIDERS:
        notes.insert(
            0,
            f"选中模型 provider={provider} 是本地端点（model={model_id}）："
            f"不需要真密钥，但按内核要求填了占位值 {PLACEHOLDER_KEY_ENV.get(provider, '')}",
        )
    if override_key and not _override_applies:
        notes.append(
            f"payload 临时 key 绑定 provider={_bound_provider}，与本候选 "
            f"{provider} 不一致，未注入（本候选改用其配置 key）"
        )
    if not declarations and selected_env:
        notes.append(f"profile={name} 未声明任何密钥路由，只按选中的模型注入")
    if default_provider and default_provider != provider:
        notes.append(
            f"profile={name} 的内核默认模型是 {default_provider}/{default_model}，"
            f"与模型管理里选中的 {provider}/{model_id} 不一致（两边都要有自己的 key）"
        )
    if decl_why:
        notes.append(f"读不到 profile 声明（{decl_why}）")
    if missing:
        notes.append("缺 key、未注入（不瞎填）：" + "，".join(missing))
    return True, "；".join(notes)


def _redact_env(text: str, env: dict[str, str]) -> str:
    """把所有可能是密钥的注入变量值从文本里抹掉（不依赖具体变量名）。"""
    for name in _ALL_KEY_ENV_NAMES:
        value = (env.get(name) or "").strip()
        if value:
            text = _redact(text, value)
    return _redact(text)


# ============================================================
# T-453 · D2：内核路由写入前的「桩地址」闸门
# ------------------------------------------------------------
# 由来（事故第 ② 步）：内核受管路由被写进 http://192.168.5.3:8871/v1 —— 一台早已
# 不在的 LAN 测试桩。于是本该出字的那条路由指向死地址，用户看到的是「模型坏了」，
# 而配置文件里看不出任何异常。
# 规则（写字**之前**判定，不是写完再回滚）：
#   · 目标 provider 的 baseURL 命中 回环/私网/保留网段（127.*、10.*、192.168.*、
#     172.16-31.*、198.18-19.*、169.254.*、localhost、::1、0.0.0.0）而 provider
#     **不属于已知本地家族**（local-engine/ollama/local/llama_server/strata）
#     ⇒ 拒绝写入；
#   · 模型 id 明显是桩命名（含 stub/loop/fake）而 provider 是云端 provider ⇒ 拒绝。
# 拒绝 = **不写文件**（旧路由原样保留）+ 一条中性 WARNING
# 「拒绝把疑似测试桩地址写入内核路由」，并让本次 spawn 失败并说明原因 ——
# 「继续跑在一条旧路由上」等于把一个错路由换成另一个错路由，那才叫带病运行。
# 误伤出口（用户真的把 provider 指到内网网关）：{env} 显式白名单，
# 逗号分隔，可写 host / host:port / provider 名，见 docs/T-453-数据污染防线.md。
# ============================================================
ROUTE_HOST_ALLOWLIST_ENV = "LZH_ROUTE_ALLOW_HOSTS"
STUB_MODEL_TOKENS = ("stub", "loop", "fake")

#: 已知本地家族：服务端永远在「这台机器 / 这台机器的内网」上，指私网是**正常配置**。
#: 直接引用 model_provider_store.LOCAL_PROVIDER_FAMILY（同一份事实，不另抄一份）。
from app.core.model_provider_store import LOCAL_PROVIDER_FAMILY  # noqa: E402 - 就近放置，跟随本段语义


def route_host_allowlist() -> set[str]:
    """显式白名单（LZH_ROUTE_ALLOW_HOSTS，逗号分隔，大小写不敏感）。"""
    raw = (os.getenv(ROUTE_HOST_ALLOWLIST_ENV) or "").strip()
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def host_bucket(host: str) -> str:
    """host → "" / "loopback" / "private" / "reserved"（只判字面量，不做 DNS 解析）。"""
    h = (host or "").strip().lower().strip("[]")
    if not h:
        return ""
    if h in {"localhost", "::1", "0.0.0.0"} or h.endswith(".localhost"):
        return "loopback"
    if h.startswith("127."):
        return "loopback"
    if h.startswith("10.") or h.startswith("192.168."):
        return "private"
    if h.startswith("172."):
        parts = h.split(".")
        try:
            second = int(parts[1])
        except (IndexError, ValueError):
            second = -1
        if 16 <= second <= 31:
            return "private"
    if h.startswith("198.18.") or h.startswith("198.19."):
        return "reserved"
    if h.startswith("169.254."):
        return "reserved"
    return ""


def route_write_refusal(provider: str, model_id: str, base_url: str) -> str:
    """判定「这条路由可疑到不该写进内核」：返回拒绝理由（"" = 放行）。

    纯函数：只读环境变量里的白名单，不碰任何文件，便于参数化测试。
    """
    provider = str(provider or "").strip().lower()
    model_id = str(model_id or "").strip()
    base_url = str(base_url or "").strip()
    if not provider:
        return ""
    allow = route_host_allowlist()
    if provider in allow:
        return ""
    host, port = "", ""
    if base_url:
        try:
            parts = urlsplit(base_url if "//" in base_url else "//" + base_url)
            host = (parts.hostname or "").lower()
            port = str(parts.port or "")
        except ValueError:
            host, port = "", ""
        for probe in (f"{host}:{port}" if port else host, host, base_url.lower()):
            if probe and probe in allow:
                return ""
    if provider in LOCAL_PROVIDER_FAMILY:
        return ""
    bucket = host_bucket(host)
    if bucket:
        return (
            f"provider={provider} 的 baseUrl={base_url or '(空)'} 指向{bucket}地址 {host}，"
            f"而 {provider} 不在已知本地家族 {'/'.join(sorted(LOCAL_PROVIDER_FAMILY))} 内"
        )
    tokens = [t for t in STUB_MODEL_TOKENS if t in model_id.lower()]
    if tokens:
        return (
            f"modelId={model_id or '(空)'} 含测试桩命名（{'/'.join(tokens)}），"
            f"而 provider={provider} 是云端 provider"
        )
    return ""


def _route_target_for_gate(candidate: dict | None) -> dict | None:
    """本次要写进内核路由的那条模型（口径与 dsh_profile.ensure_profile_routes 一致）。

    candidate 非空 = 回退链这一次要试的候选；否则 = 模型管理里选中的那条。
    读不到配置就返回 None（让下游自己去报「模型配置不存在」）。
    """
    if isinstance(candidate, dict) and candidate:
        return dict(candidate)
    cfg_path = _model_config_path()
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    return _pick_model(cfg)


def _gate_route_write(profile_name: str, candidate: dict | None) -> tuple[bool, str]:
    """D2 闸门：可疑路由 ⇒ (False, 拒绝理由)；通过 ⇒ (True, "")。"""
    picked = _route_target_for_gate(candidate)
    if not isinstance(picked, dict) or not picked:
        return True, ""
    provider = str(picked.get("provider") or "").strip().lower()
    model_id = str(picked.get("modelId") or picked.get("id") or "").strip()
    base_url = str(picked.get("baseUrl") or "").strip()
    if not base_url and provider:
        try:
            from app.core.llm_helper import PROVIDER_BASE_URLS as _provider_base_urls

            base_url = str(_provider_base_urls.get(provider) or "")
        except Exception as exc:  # noqa: BLE001 - 兜底端点取不到就只按模型行判
            logger.debug("[dsh] D2 闸门取 provider 默认端点失败（%s）", type(exc).__name__)
            base_url = ""
    refusal = route_write_refusal(provider, model_id, base_url)
    if not refusal:
        return True, ""
    logger.warning(
        "[dsh] 拒绝把疑似测试桩地址写入内核路由（profile=%s）：%s；旧路由保留原样。"
        "如确属内网网关，请设 %s 显式放行。",
        profile_name,
        refusal,
        ROUTE_HOST_ALLOWLIST_ENV,
    )
    return False, (
        f"拒绝把疑似测试桩地址写入内核路由：{refusal}；"
        f"旧路由未被改动（确属内网网关时用 {ROUTE_HOST_ALLOWLIST_ENV} 显式放行）"
    )


def _sync_profile_routes(
    profile_name: str, candidate: dict | None = None
) -> tuple[bool, str]:
    """spawn 前把「选中的模型」翻译成该 profile 的路由（T-111R）。

    为什么不放在保存模型配置的 API 里：保存与启动内核之间不该有先后耦合，
    只要每次 spawn 前对齐一次，谁先谁后都不会不一致（配置变了，下一次 spawn 就重建）。

    只写受管 profile（dsh_profile.MANAGED_PROFILES）；lzh-assistant 这类人工维护的
    profile 原样跳过并说明，绝不动它的字节。
    """
    try:
        from app.core import dsh_profile
    except Exception as exc:  # noqa: BLE001 - 导入失败也要给出可读原因，不许静默
        return False, f"无法导入 app.core.dsh_profile（{type(exc).__name__}）"
    if not dsh_profile.is_managed_profile(profile_name):
        return True, f"profile={profile_name} 不在受管列表，跳过路由同步（profile 由人工维护）"
    # T-453/D2：先过闸门再落盘 —— 可疑路由一个字节都不写
    gate_ok, gate_why = _gate_route_write(profile_name, candidate)
    if not gate_ok:
        return False, gate_why
    if isinstance(candidate, dict) and candidate:
        # T-129：按**候选**渲染同一条受管路由段（回退链每次切换都走这里）
        return dsh_profile.ensure_profile_routes(profile_name, model_override=candidate)
    return dsh_profile.ensure_profile_routes(profile_name)


def _inject_system_proxy_env(env: dict[str, str]) -> None:
    """将 Windows/系统代理同步给 Node.js DSH 子进程，并启用 NODE_USE_ENV_PROXY=1。

    背景：Python httpx(trust_env=True) 会自动读取 Windows 注册表代理（如 127.0.0.1:7890），
    因此模型连通性测试能直通 Google 等海外端点；但 Node v24 的原生 fetch(undici)
    既不读注册表代理，也默认忽略 HTTP_PROXY/HTTPS_PROXY，必须显式设置
    HTTP_PROXY/HTTPS_PROXY + NODE_USE_ENV_PROXY=1，同时将 127.0.0.1/localhost 加入
    NO_PROXY，避免本机门禁（8000）与本地 Ollama（11434）误走代理。
    """
    has_http = bool(env.get("HTTP_PROXY") or env.get("http_proxy"))
    has_https = bool(env.get("HTTPS_PROXY") or env.get("https_proxy"))
    if not has_http and not has_https:
        try:
            import urllib.request
            proxies = urllib.request.getproxies() or {}
            http_p = str(proxies.get("http") or "").strip()
            https_p = str(proxies.get("https") or http_p).strip()
            if http_p:
                env["HTTP_PROXY"] = http_p
                has_http = True
            if https_p:
                env["HTTPS_PROXY"] = https_p
                has_https = True
        except Exception as _px_err:
            logger.debug("[dsh] 读取系统代理失败（跳过）: %s", _px_err)
    if has_http or has_https:
        env.setdefault("NODE_USE_ENV_PROXY", "1")
        existing_no = str(env.get("NO_PROXY") or env.get("no_proxy") or "").strip()
        parts = [p.strip() for p in existing_no.split(",") if p.strip()]
        for local_host in ("127.0.0.1", "localhost", "::1"):
            if local_host not in parts:
                parts.append(local_host)
        merged_no = ",".join(parts)
        env["NO_PROXY"] = merged_no
        env["no_proxy"] = merged_no


def _build_env(
    profile: str | None = None,
    gate_profile: str | None = None,
    candidate: dict | None = None,
    access_mode: str | None = None,
    novel_id: str | int | None = None,
    web_search: bool | None = None,
    author_rules: bool = True,
    reasoning_effort: str | None = None,
    session_id: str | None = None,
    turn_context: str = "",
    override_key: str = "",
    override_provider: str = "",
) -> tuple[dict[str, str] | None, str]:
    """构造子进程 env；失败返回 (None, 原因)，原因里不含 key 本身。

    先对齐 profile 路由、再注入凭据：路由和密钥必须描述**同一个** provider，
    否则就是「注入了但没人读」。受管 profile 路由生成失败 ⇒ 拒绝启动（有可读原因），
    因为那样启动出来的内核只会有一条旧路由，等于拿用户的模型选择开玩笑。

    T-115：门禁身份（LZH_PROFILE）也在这里注入 —— 档位由**我们**决定并传下去，
    内核（模型）改不了它：请求体里没有 tier，profile→档位的映射写死在 api/agent.py。

    T-132：`novel_id` 是"本次会话服务的作品"（会话事实：由后端入口给定，不是模型自报），
    经 LZH_NOVEL_ID 交给插件，插件再以**控制字段** scope_novel_id 发门禁与领域工具。
    低档（孵化/创作）靠它才拿得到"当前项目"，否则一律 workspace_scope_required。
    没给就**不注入这个键**（既不写 0 也不写空串 —— 假的 0 会被围栏当成"作品 0"）。
    """
    env = dict(os.environ)
    env["DSH_HOME"] = str(_dsh_home())
    env["DSH_CLIENT_COMMIT_HASH"] = os.environ.get("DSH_CLIENT_COMMIT_HASH") or "0000000"
    env["PYTHONIOENCODING"] = "utf-8"
    # 任务三：运行时读取工作区 AGENTS.md 并记录日志
    try:
        from app.core.agent_guardrails import load_workspace_agents_md
        _agents_text, _agents_path = load_workspace_agents_md()
        if _agents_text:
            env["LZH_WORKSPACE_AGENTS_MD"] = _agents_text
    except Exception as _ag_exc:
        logger.debug("[dsh] 读取工作区 AGENTS.md 跳过：%s", _ag_exc)
    _inject_system_proxy_env(env)
    # T-326：护栏由 DSH 自己的沙箱承担（沙箱档位 + 审批策略都在 base bundle 里读这个变量）。
    # 显式覆盖而不是"没有就不设"：父进程 env 里的旧值（例如 danger-full-access）不能
    # 悄悄把内核的档位定下来。工作区根见 _kernel_cwd（spawn cwd = 软件根目录）。
    # T-432：档位不再一刀切 —— 按本轮梨侧权限档选（理由见 kernel_sandbox_mode 上方）。
    sandbox_mode = kernel_sandbox_mode(access_mode)
    env[PERMISSION_MODE_ENV] = sandbox_mode
    # T-443（D1-3）：审批策略与沙箱档解耦，四档一律 ask（理由见 kernel_approval_policy）。
    approval_policy = kernel_approval_policy()
    env[APPROVAL_POLICY_ENV] = approval_policy
    if sandbox_mode == "danger-full-access":
        logger.info(
            "[dsh] 内核沙箱档位=%s（梨侧权限档=%s）：命令可执行；"
            "工作区围栏改由梨侧门禁按真实参数判定，审批策略=%s（越界/危险动作仍会问）",
            sandbox_mode,
            (access_mode or "未指定"),
            approval_policy,
        )
    # 显式覆盖而不是"没有就不设"：父进程 env 里万一有旧值，不能让它替内核选档位。
    env[GATE_PROFILE_ENV] = (gate_profile or "").strip() or GATE_DEFAULT_PROFILE
    # T-130：门禁地址与档位身份是同一件事的两半 —— 内核知道"我是哪一档"还不够，
    # 还得知道"回哪个后端过门。地址按后端实际监听地址现算（来源链见 resolve_gate_url），
    # 并覆盖父进程 env 里的旧值（旧值往往就是一个已经搬走的端口）。
    gate_url, gate_source = resolve_gate_url(env)
    if gate_url:
        env[GATE_URL_ENV] = gate_url
        logger.info("[dsh] 门禁地址注入子进程：%s（来源 %s）", gate_url, gate_source)
    else:
        # 取不到就删干净：让插件 fail-closed 并在 stderr 写明确原因，
        # 好过留一个别处的旧地址把问题伪装成「无权限」。
        env.pop(GATE_URL_ENV, None)
        logger.error(
            "[dsh] 门禁地址未能确定（来源 %s）：内核启动后所有工具调用都会被判拒绝",
            gate_source,
        )
    # T-114 说明（别再把这两个概念混起来）：
    #   · LZH_PROFILE = **门禁身份／档位代号**，由 LZH_PROFILE ↔ api/agent.py 的
    #     PROFILE_TIERS 反向查表得出（lzh-assistant → global），GATE_DEFAULT_PROFILE 只是
    #     查不到时的兜底身份；
    #   · 内核**实际启动**的 profile 是下面的 name（默认 DEFAULT_PROFILE="lzh-brain"）。
    # 两者刻意不同：把 lzh-brain 塞进 PROFILE_TIERS 会让反向查表出现多个 key 指向同一档位。
    # T-132：当前作品（可选）。**显式覆盖或删除**，不留父进程残留值 ——
    # 父进程 env 里旧的 LZH_NOVEL_ID 会把「这次没绑定作品」伪装成「绑定的是上一本」。
    scope_novel = str(novel_id if novel_id is not None else "").strip()
    if scope_novel:
        env[NOVEL_ID_ENV] = scope_novel
        logger.info("[dsh] 当前作品注入子进程：%s=%s", NOVEL_ID_ENV, scope_novel)
    else:
        env.pop(NOVEL_ID_ENV, None)
    # 写前检索门禁按会话记录“已读过什么”。spawn 每轮都是新进程，不能继承父进程
    # 上一轮残留的 LZH_SESSION_ID；没有可信会话时显式删除，授权端会 fail-closed。
    gate_session = str(session_id or "").strip()
    if gate_session:
        env["LZH_SESSION_ID"] = gate_session
    else:
        env.pop("LZH_SESSION_ID", None)
    # P1-7：作者规则块（作品定位 + 声纹约束）随本轮 env 交给内核，插件把它挂成 system 段。
    # author_rules=False（本轮显式关闭）⇒ 只清残留不注入，纪律见 _apply_author_rules_env。
    _apply_author_rules_env(env, scope_novel, author_rules)
    # P1-5：本轮上下文段随 env 交插件挂 system 段；显式覆盖或删除防串轮。
    env.pop(TURN_CONTEXT_ENV, None)
    _tc = str(turn_context or "").strip()
    if _tc and len(_tc) <= TURN_CONTEXT_ENV_MAX_CHARS:
        env[TURN_CONTEXT_ENV] = _tc
        logger.info("[dsh] 本轮上下文段注入子进程：%s（%d 字）", TURN_CONTEXT_ENV, len(_tc))
    elif _tc:
        logger.warning("[dsh] 本轮上下文段 %d 字超 env 上限，本轮不注入 system 段", len(_tc))
    # T-404：本轮禁网（三态里的「关」）。**显式覆盖或删除**，不留父进程残留值 ——
    # 父进程里一个旧的 LZH_WEB_OFF=1 会把「这轮允许联网」悄悄变成「这轮禁网」，
    # 那种静默改写比不生效更坏。None（自判）/True（强制）⇒ 删掉这个键，行为与改动前一致。
    env.pop(WEB_OFF_ENV, None)
    if web_search is False:
        env[WEB_OFF_ENV] = "1"
        logger.info("[dsh] 本轮联网已关闭：%s=1（内核侧 web 工具在工具面被拒）", WEB_OFF_ENV)
    env.pop("LZH_REASONING_EFFORT", None)
    if reasoning_effort and str(reasoning_effort).strip().lower() not in ("", "off", "none"):
        env["LZH_REASONING_EFFORT"] = str(reasoning_effort).strip().lower()
        logger.info("[dsh] 思考强度注入内核环境变量：%s", env["LZH_REASONING_EFFORT"])
    name = _profile_name(profile, access_mode)
    # T-129：candidate 非空 ⇒ 路由与密钥都按这一次要试的候选对齐（回退链）
    routes_ok, routes_why = _sync_profile_routes(name, candidate=candidate)
    if not routes_ok:
        return None, f"profile 路由同步失败：{routes_why}"
    logger.info("[dsh] 路由同步（%s）：%s", name, routes_why)
    ok, why = _inject_provider_key(
        env, profile=name, candidate=candidate,
        override_key=override_key, override_provider=override_provider,
    )
    if not ok:
        return None, why
    return env, f"{why}；{routes_why}"


async def _drain_stderr(proc: asyncio.subprocess.Process, buf: "deque[str]") -> None:
    """把内核的 stderr 持续读进有界缓冲（T-486）。

    存在的理由不是"顺便收集日志"：流式路径给子进程接了 ``stderr=PIPE``，**不读就会把管道写满**，
    内核在写 stderr 时阻塞，表现为「跑到一半不动」。顺带把非零退出的真实报错留下来 ——
    否则调用方只能看到「子进程退出码 1」，P1-1 / P1-6 的真模型排障就卡在这一句上。
    """
    stream = getattr(proc, "stderr", None)
    if stream is None:
        return
    try:
        while True:
            raw = await stream.readline()
            if not raw:
                return
            text = raw.decode("utf-8", errors="replace").rstrip()
            if text:
                buf.append(text)
    except (asyncio.CancelledError, OSError, ValueError) as exc:
        # 进程被 kill / 管道先关：都不是故障，留一行 debug 即可
        logger.debug("[dsh] stderr 读取结束：%s", type(exc).__name__)
        return


def classify_provider_error(stderr_text: str) -> tuple[str, str] | None:
    """从内核 stderr 里认出「上游模型报错」，返回 (kind, 中性人话)；认不出返回 None。

    为什么需要：内核把这类错误打成 ``dsh: PI_AI_ERROR: 402: {...}`` 然后退出码 1，
    调用方原来看见的只有「子进程退出码 1」+ 建议「稍后再试」。而额度不足要充值、
    密钥无效要重填、限流要等、模型不存在要换 —— 四种处置完全不同，压在一条里等于没信息。

    判据全部锚在**强特征**上（HTTP 状态码 / 供应商错误码 / 明确文案），避免把日志里
    偶然出现的数字当成错误（例如超时详情里的毫秒数）。
    """
    text = str(stderr_text or "")
    if not text.strip():
        return None
    low = text.lower()
    # ① 额度 / 余额：各家的说法都收进来（中文网关常见「积分不足」「余额不足」）
    if re.search(r"pi_ai_error:\s*402", low) or re.search(r"[\"']code[\"']\s*:\s*402", low) \
            or "积分不足" in text or "余额不足" in text or "insufficient_quota" in low \
            or "insufficient quota" in low or "exceeded your current quota" in low:
        return FAILURE_KIND_QUOTA, "当前模型的额度不足，请更换模型或稍后再试"
    # ② 密钥（kind 用 invalid_key：它和「配置写错」的处置不一样 —— 重填密钥 vs 改地址）
    if re.search(r"pi_ai_error:\s*(401|403)", low) or "invalid api key" in low \
            or "incorrect api key" in low or "invalid_api_key" in low \
            or ("unauthorized" in low and "401" in low):
        return FAILURE_KIND_INVALID_KEY, "当前模型的密钥无效或已过期，请到模型设置里重新填写"
    # ③ 限流（复用既有 rate_limited：建议文案「等一分钟再试」已经写好了）
    # 内核实际写法既有 PI_AI_ERROR: 429，也有 dsh: RATE_LIMIT: 429: {"code":"group_daily_usage_limit_reached"}；
    # 只认前者会让后者落进 other，回退链直接放弃换模型。
    if (
        re.search(r"pi_ai_error:\s*429", low)
        or "rate limit" in low
        or "rate_limit" in low
        or "too many requests" in low
        or "daily usage limit" in low
        or "group_daily_usage_limit" in low
    ):
        return "rate_limited", "模型请求太频繁，请稍后再试"
    # ④ 模型不存在 / 无权限访问该模型（复用既有 invalid_model）
    if ("model" in low and ("not found" in low or "does not exist" in low)) \
            or "model_not_found" in low or "no such model" in low:
        return "invalid_model", "这个模型在服务端不存在，请换一个模型"
    return None


_FINAL_GRACE_S = 3.0


async def _terminate(proc: asyncio.subprocess.Process, *, grace_s: float = 10.0) -> None:
    """超时后终止子进程；Windows 用 taskkill /T 连进程树一起杀。"""
    if proc.returncode is not None:
        return
    if sys.platform == "win32":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=0x08000000,
            )
            await asyncio.wait_for(killer.wait(), grace_s)
        except (OSError, asyncio.TimeoutError) as exc:
            logger.debug("[dsh] taskkill 失败（%s），降级 proc.kill()", type(exc).__name__)
    try:
        proc.kill()
    except ProcessLookupError:
        return
    except OSError as exc:
        logger.warning("[dsh] kill 子进程 %s 失败：%s", proc.pid, type(exc).__name__)
    try:
        await asyncio.wait_for(proc.wait(), grace_s)
    except asyncio.TimeoutError:
        logger.warning("[dsh] 子进程 %s 终止后仍未退出", proc.pid)


def _schedule_terminate(proc: asyncio.subprocess.Process) -> None:
    """在后台调度终止未正常退出的子进程，不阻塞当前上下文。"""
    if proc.returncode is not None:
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_terminate(proc))
    except RuntimeError as exc:
        logger.debug("[dsh] 无运行中事件循环，跳过子进程终止调度: %s", exc)


def _decode(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", errors="replace").strip()


async def run_dsh_task(
    prompt: str,
    *,
    timeout_s: float = 180.0,
    profile: str | None = None,
    gate_profile: str | None = None,
    candidate: dict | None = None,
    access_mode: str | None = None,
    novel_id: str | int | None = None,
    web_search: bool | None = None,
    author_rules: bool = True,
    reasoning_effort: str | None = None,
    chat_session_id: str = "",
    api_key: str = "",
    override_provider: str = "",
) -> DshResult:
    """跑一次 DSH headless。配置缺失 / 起不来都返回 DshResult，不抛异常。

    api_key（payload 临时 key）：只进子进程 env、不落盘；override_provider
    是它的绑定 provider，回退到别家候选时不串 key（见 _inject_provider_key）。

    candidate（T-129）：这一次 spawn 要用哪条模型（provider / modelId / baseUrl）。
    不传 = 模型管理里选中的那条，既有行为逐位不变。
    access_mode（T-165）：本轮的权限档（服务端策略算出来的）。不传 ⇒ 按门禁身份
    反查入口档后现读策略。档位决定「跑哪一份 profile」：只读档跑零原生提供方的那份，
    完全档跑原生提供方全开的那份 —— 否则「最高档 = 原版能力」不成立。
    novel_id（T-132）：本次会话服务的作品；只经 env 注入（见 _build_env），不进 prompt。
    web_search（T-404）：本轮联网三态。**只有 False** 会把 LZH_WEB_OFF=1 注入子进程，
    于是插件在工具面上关掉联网（浏览器工具不注册 + web_search/web_fetch 调用被拒）；
    None / True ⇒ 不注入，行为与改动前逐位一致。
    """
    started = time.monotonic()

    def _fail(status: str, reason: str) -> DshResult:
        return DshResult(
            ok=False,
            status=status,
            text="",
            exit_code=None,
            elapsed_s=round(time.monotonic() - started, 3),
            stderr_tail="",
            reason=reason,
        )

    if not isinstance(prompt, str) or not prompt.strip():
        return _fail(STATUS_SPAWN_ERROR, "prompt 为空，拒绝调用")

    mode = (access_mode or "").strip().lower() or _access_mode_for_gate(
        _tier_for_gate_profile(gate_profile), None
    )[0]
    name = _profile_name(profile, mode)
    prepared, prepare_why = _prepare_tier_profile(name)
    if not prepared:
        return _fail(STATUS_NOT_CONFIGURED, f"按档 profile 落盘失败：{prepare_why}")
    available, why = dsh_available(name)
    if not available:
        return _fail(STATUS_NOT_CONFIGURED, why)
    entry = _cli_entry()
    env, env_why = _build_env(
        name,
        gate_profile,
        candidate=candidate,
        access_mode=mode,
        novel_id=novel_id,
        web_search=web_search,
        author_rules=author_rules,
        reasoning_effort=reasoning_effort,
        session_id=chat_session_id,
        override_key=str(api_key or "").strip(),
        override_provider=override_provider,
    )
    if env is None:
        return _fail(STATUS_NOT_CONFIGURED, env_why)
    cmd = [
        _node_bin(), str(entry), "--profile", name,
        *_assistant_overlay_args(name),
        prompt,
    ]
    logger.info("[dsh] 启动 headless：profile=%s timeout=%ss（%s）", name, timeout_s, env_why)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(_kernel_cwd(entry)),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **({"creationflags": 0x08000000} if sys.platform == "win32" else {}),
        )
    except (OSError, ValueError) as exc:
        return _fail(STATUS_SPAWN_ERROR, f"子进程启动失败（{type(exc).__name__}）")

    timed_out = False
    comm = asyncio.ensure_future(proc.communicate())
    try:
        stdout_b, stderr_b = await asyncio.wait_for(asyncio.shield(comm), timeout_s)
    except asyncio.TimeoutError:
        timed_out = True
        await _terminate(proc)
        try:
            stdout_b, stderr_b = await asyncio.wait_for(comm, 5.0)
        except asyncio.TimeoutError:
            stdout_b, stderr_b = b"", b""
    except OSError as exc:
        # 管道异常（Windows 上 kill 与读管道竞态）也不许抛给调用方
        await _terminate(proc)
        return _fail(STATUS_SPAWN_ERROR, f"读取子进程输出失败（{type(exc).__name__}）")

    text = _redact_env(_decode(stdout_b), env)
    stderr_tail = _redact_env(_decode(stderr_b), env)[-_STDERR_TAIL_LIMIT:]
    elapsed = round(time.monotonic() - started, 3)
    code = proc.returncode

    if timed_out:
        reason = f"超时 {timeout_s}s，已终止子进程"
        return DshResult(False, STATUS_TIMEOUT, text, code, elapsed, stderr_tail, reason)
    if code == 0:
        return DshResult(True, STATUS_OK, text, code, elapsed, stderr_tail, "")
    # T-486：非流式这条路径同样把上游错误翻成结论（否则只剩「退出码 N」）
    provider_error = classify_provider_error(stderr_tail)
    if provider_error is not None:
        return DshResult(False, STATUS_PROVIDER_ERROR, text, code, elapsed, stderr_tail,
                         provider_error[1])
    return DshResult(False, STATUS_NONZERO_EXIT, text, code, elapsed, stderr_tail, f"子进程退出码 {code}")

# ============================================================
# T-020a / T-297 / T-304：助手引擎开关（当前只剩 "dsh"）
#   assistant_engine()  纯函数，env 可注入 → 可单测
# 只作开关解析，不含任何调用逻辑。T-297 删掉了旧引擎那个枚举值：它依赖的旧底座
# 已在 B7 下线，那个取值**跑不起来**，留着就是一个会撒谎的开关。今天读到任何非
# dsh 的取值（含历史的 legacy、拼错的值）一律按 dsh 运行 + 一条中性日志。
# T-304：解析不再抛任何配置异常 —— 那条异常类型与它的四个 except 守卫一并删除
# （守卫不可达），这里不留「历史类型」的空壳。
# ============================================================

ASSISTANT_ENGINE_ENV = "ASSISTANT_ENGINE"
ASSISTANT_ENGINE_DSH = "dsh"
_ASSISTANT_ENGINES = (ASSISTANT_ENGINE_DSH,)


def _dotenv_value(key: str) -> str | None:
    """backend/.env 兜底读取。

    本仓没有 load_dotenv（backend/app 内零引用），写进 .env 的开关不会进
    os.environ —— 只读 os.environ 会让"写进 .env 的开关"静默失效。
    这里直接复用 agent_tier 里已有的同名实现，避免造第二套互不一致的解析。
    """
    try:
        from app.core.agent_tier import _dotenv_lookup

        return _dotenv_lookup(key)
    except Exception as exc:  # noqa: BLE001 - 兜底读取失败按未设置处理，不该影响开关
        logger.warning("[dsh] 读取 backend/.env 失败，按未设置处理: %s", exc)
        return None


def assistant_engine(
    env: dict[str, str] | None = None, *, default: str = ASSISTANT_ENGINE_DSH
) -> str:
    """ASSISTANT_ENGINE 开关解析（纯函数；env 参数仅为单测注入，缺省读进程环境）。

    只认 "dsh"：未设置 / 空串 → default（= dsh，与三条入口同一口径）；
    任何别的值（历史的 legacy、拼错的值）→ **按 dsh 运行**，并记恰好一条中性日志
    （日志只说事实：这个取值不再支持、本轮按 dsh 走；不带配置指令、不催用户改）。
    读取优先级：注入的 env > os.environ > backend/.env。
    """
    source = os.environ if env is None else env
    raw = source.get(ASSISTANT_ENGINE_ENV)
    if raw is None and env is None:
        raw = _dotenv_value(ASSISTANT_ENGINE_ENV)
    value = str(raw or "").strip().lower()
    if not value:
        return default
    if value in _ASSISTANT_ENGINES:
        return value
    logger.info(
        "[dsh] %s=%s 已不再支持，按 dsh 运行", ASSISTANT_ENGINE_ENV, value
    )
    return ASSISTANT_ENGINE_DSH


def assistant_engine_for_entry(entry: str = "") -> str:
    """**三个助手入口**（全局 / 孵化 / 创作）的引擎取值 —— 它们唯一的分流依据。

    引擎只剩 dsh 一条：未设 / 空串 / 任何历史取值（含 legacy）都按 dsh 运行。
    T-297 删掉旧引擎枚举后，这里不再有"回滚到旧引擎"这个动作——旧底座已在 B7
    下线，那个取值本来就跑不起来；读到它只记一条中性日志（见 assistant_engine）。
    """
    engine = assistant_engine(default=ASSISTANT_ENGINE_DSH)
    logger.info("[dsh] 引擎策略：入口=%s → %s", entry or "?", engine)
    return engine


# ============================================================
# T-113：全局助手的引擎选择点 + 内核能力闸门
# ------------------------------------------------------------
# 这是「全局 AI 助手到底由谁思考」的**唯一分流处**（api/ai.py 的 chat 与
# chat/stream 两个入口都只调这里，不再各自写一套）。三条语义，逐条有测试：
#   dsh    ⇒ 只走内核，且**先过能力闸门**：① 工具面白名单 ② 权限档位与确认门
#            ③ 领域工具端点 ④ 凭据注入与路由生成。缺任何一样 ⇒ 结构化失败
#            （status=capability_gap + 缺在哪），绝不 spawn、绝不静默降到别的引擎；
#   其它值 ⇒ T-297 起一律按 dsh 运行（+ 一条中性日志），不再抛配置错误；
#   运行期失败（启动失败/超时/非零退出）⇒ DshResult 里的 status/reason 原样上抛，
#            同样不回落、不自动降级。T-297 之后也没有"换回旧引擎"这个动作可做。
#
# 为什么闸门会不通过：梨侧的工具总线（66 读 / 23 写）、档位、确认门全在 FastAPI
# 进程内，而内核是独立子进程，两者之间唯一的通道是 MCP/SDK 桥（T-021，未落地）。
# 于是 dsh 路径上工具要么整块消失（lzh-assistant 的 17 个工具提供方全 disabled），
# 要么换成 DSH 自己的 shell/文件工具（lzh-headless 实测真执行了 pwsh）。两种都
# 不是「等价切换」，所以闸门在这里必须失败——失败是结论，不是没写完。
# ============================================================

# --- 权限档位与工具面白名单（已提炼至 app.core.dsh.capabilities）---
from app.core.dsh.capabilities import (
    ACCESS_MODE_ALLOWS,
    ACCESS_MODE_LABELS,
    NATIVE_ALLOWED_FULL,
    NATIVE_ALLOWED_READ_ONLY,
    NATIVE_ALLOWED_WORKSPACE,
    NATIVE_TOOL_PROVIDERS,
    READ_ONLY_TIERS,
    SHELL_TOOL_PROVIDERS,
    TOOL_FACE_FILE_ENV,
    TOOL_FACE_PLUGIN,
    TOOL_FACE_RELATIVE,
    WRITE_FACE_ALLOWED_ACCESS_MODES,
    access_mode_label,
    _access_mode_for_gate,
    _assistant_tool_face,
    _fallback_access_mode,
    _gate_profile_for_tier,
    _load_policy_for_tier,
    _registered_write_tool_names,
    _workspace_root_for_tier,
    _FALLBACK_ACCESS_MODE_BY_TIER,
)

GATE_PROFILE_ENV = "LZH_PROFILE"
GATE_DEFAULT_PROFILE = "lzh-assistant"
# T-132/T-137：「当前作品」进内核的**唯一**通道。给了才注入 —— 没给就一个字都不写，
# 绝不写 "0" / ""：插件读到非空值就会把它当"本次会话服务的项目"发进门禁请求，
# 而一个假的 0 会让低档（孵化/创作）的围栏把「没有项目」当成「项目是 0」。
NOVEL_ID_ENV = "LZH_NOVEL_ID"
#: P1-7：作者规则块（作品定位 + 声纹约束）。插件把它注册成 system 段，**不进用户消息**。
AUTHOR_RULES_ENV = "LZH_AUTHOR_RULES"
#: P1-5：本轮上下文块（记忆/证据/提醒/前端系统提示）。插件挂成 system 段，
#: 任务文本只含用户本轮输入——不再把 system 摊平成文本段靠标签分权威。
TURN_CONTEXT_ENV = "LZH_TURN_CONTEXT"
#: Windows 单个环境变量上限约 32K 字符；超限回退摊平（调用方判定），不截断丢内容。
TURN_CONTEXT_ENV_MAX_CHARS = 24000


def _apply_author_rules_env(
    env: dict[str, str], scope_novel: str, enabled: bool = True
) -> None:
    """把作者规则块写进本轮 env（或清掉父进程残留值）。

    四条纪律：
      · **显式覆盖或删除**：父进程里一个旧的 `LZH_AUTHOR_RULES` 会把「这本」的约定
        带进「另一本」，那种静默串台比不注入更坏；
      · 生成失败 ⇒ 只记 debug、本轮不注入，绝不拦 spawn（作者规则是增强项）；
      · 用 `scope_novel` 而不是 env 里的值 —— 本轮事实只认调用方给的那个 id；
      · `enabled=False`（前端本轮显式关闭）⇒ 同样先清残留再返回：关掉的那一轮
        绝不能带上别的规则，这与「跨作品串台」是同一条纪律。
    """
    env.pop(AUTHOR_RULES_ENV, None)
    if not enabled:
        logger.info("[dsh] 作者规则块本轮被显式关闭，不注入")
        return
    novel = str(scope_novel or "").strip()
    if not novel:
        return
    try:
        from app.core import author_rules as _author_rules

        block = _author_rules.for_novel(novel)
    except Exception as exc:  # noqa: BLE001 - 增强项失败不许反噬主链路
        logger.debug("[dsh] 作者规则块生成失败（%s），本轮不注入", type(exc).__name__)
        return
    if not block:
        logger.debug("[dsh] 作品 %s 没有可用的作者规则块，本轮不注入", novel)
        return
    env[AUTHOR_RULES_ENV] = block
    logger.info("[dsh] 作者规则块注入子进程：%s（%d 字）", AUTHOR_RULES_ENV, len(block))

# ---------- T-404：本轮级联网开关（工具面级，不是提示词级） ----------
# 病：三态控件的「关」在 T-364 里只是往 system 里塞一条「禁用 web_search/web_fetch/reach_*」
# 的指令 —— 工具面照旧，模型不听话就真的联网了。
# 治：本轮 web_search=False ⇒ 这条 env 进内核子进程，插件（dsh/lzh-plugin）据此
#   ① 不注册自己那 4 个浏览器动作工具；② 用 tools.guard 拒绝 web_search / web_fetch。
# 缺省**不注入**（None / True 都等于「保持现行为」）：联网三态里的「自判」不许被这个开关改写。
WEB_OFF_ENV = "LZH_WEB_OFF"

# ---------- T-130：门禁地址必须来自「后端实际监听地址」（不许硬编码 8000） ----------
# 病（实测）：插件里写死 http://127.0.0.1:8000/api/agent/authorize。后端不在 8000 时，
# 内核工具面照样注册（tool face = 5 tools）、模型也照样调工具，但每条调用都被门禁判成
# 「不可达 ⇒ 拒绝」，模型于是回一句「我现在无法拉取您作品列表」——用户看到的是 AI 残废，
# 而不是「读取服务连不上」。
# 治：地址只有一条来源链（下面的 resolve_gate_url），由**本模块**在构建 spawn env 时
# 注入 LZH_GATE_URL；插件只读注入值、不再自带端口兜底；并且 spawn 前先探一次
# （probe_gate_url），探不通就**不启动内核**，如实返回 gate_unreachable。
GATE_URL_ENV = "LZH_GATE_URL"  # 内核侧插件读的那个变量（本模块是唯一写它的人）
GATE_BASE_URL_ENV = "LZH_BACKEND_URL"  # 部署显式给完整基地址（安装版 / 反代 / 非回环）
GATE_PORT_ENV = "LZH_BACKEND_PORT"  # 部署只改端口时给这个
GATE_PATH = "/api/agent/authorize"  # 与 tool-face.json 的 gate.endpoint 同一个值
GATE_HEALTH_PATH = "/api/health"  # 探测用的轻量只读端点
GATE_PROBE_TIMEOUT_S = 3.0

# 给「探测不可达」时用的中性人话（面向用户；地址与原因只进日志 / engine 字段）
GATE_UNAVAILABLE_TEXT = "读取服务暂时不可用，请稍后再试"


@dataclass(frozen=True)
class GateProbe:
    """门禁自检结果：地址 + 地址来源 + 是否可达 + 内部原因。

    reached=False 时调用方必须**不 spawn**；detail 是给日志与 engine 字段看的内部细节
    （url / HTTP 码 / 异常名），**不得**进入任何用户可见文案。
    """

    url: str
    base_url: str
    source: str
    reached: bool
    detail: str


def _config_value(name: str):
    """读 app.core.config.settings 的某个字段；读不到返回 None（不抛、不猜）。"""
    try:
        from app.core.config import settings
    except Exception as exc:  # noqa: BLE001 - 配置模块不可读不该让内核桥连崩
        logger.debug("[dsh] 读取 settings.%s 失败：%s", name, type(exc).__name__)
        return None
    return getattr(settings, name, None)


def _as_port(value) -> int:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return port if 0 < port < 65536 else 0


def _as_host(value) -> str:
    """把监听地址折成可连接的地址：0.0.0.0 / :: 是「监听全部」，客户端连不上它。"""
    host = str(value or "").strip()
    if not host or host in ("0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    return host


def listen_port_from_argv(argv: list[str] | None = None) -> int:
    """从 uvicorn 启动参数读**实际监听端口**（start-all.ps1 与各 verify 脚本都是 --port N）。"""
    args = [str(item) for item in (sys.argv if argv is None else argv)]
    for index, item in enumerate(args):
        if item in ("--port", "-p"):
            return _as_port(args[index + 1]) if index + 1 < len(args) else 0
        if item.startswith("--port="):
            return _as_port(item.split("=", 1)[1])
    return 0


def resolve_gate_url(
    env: dict[str, str] | None = None, argv: list[str] | None = None
) -> tuple[str, str]:
    """求「内核要回的门禁地址」及其来源说明，(url, source)；取不到返回 ("", "unresolved")。

    优先级（第一个有值者胜，越靠前越"显式"）：
      1. LZH_GATE_URL       —— 显式点名整条地址（既有 verify 脚本走这条）
      2. LZH_BACKEND_URL    —— 部署给完整基地址（安装版 / 反代 / 非回环）
      3. settings.GATE_BASE_URL —— 同上，写在 backend/.env 里
      4. LZH_BACKEND_PORT   —— 部署只改端口
      5. settings.GATE_PORT —— 同上，写在 .env
      6. uvicorn --port     —— 后端进程**实际**监听端口（start-all.ps1 就是这条）
      7. settings.API_PORT  —— 后端自己的配置端口
    8 起没有兜底：字面量 8000 一律不猜。猜错端口就是本 Bug 的来源 —— 宁可探测失败、
    如实说「读取服务暂时不可用」，也不让内核打到一个想当然的端口上。
    """
    source = os.environ if env is None else env

    def _text(name: str) -> str:
        return str(source.get(name) or "").strip()

    explicit_gate = _text(GATE_URL_ENV)
    if explicit_gate:
        return explicit_gate, GATE_URL_ENV
    host = _as_host(_text("LZH_BACKEND_HOST") or _config_value("API_HOST"))
    for name, value in (
        (GATE_BASE_URL_ENV, _text(GATE_BASE_URL_ENV)),
        ("settings.GATE_BASE_URL", str(_config_value("GATE_BASE_URL") or "").strip()),
    ):
        if value:
            return value.rstrip("/") + GATE_PATH, name
    for name, value in (
        (GATE_PORT_ENV, _text(GATE_PORT_ENV)),
        ("settings.GATE_PORT", _config_value("GATE_PORT")),
    ):
        port = _as_port(value)
        if port:
            return f"http://{host}:{port}{GATE_PATH}", name
    port = listen_port_from_argv(argv)
    if port:
        return f"http://{host}:{port}{GATE_PATH}", "uvicorn --port"
    port = _as_port(_config_value("API_PORT"))
    if port:
        return f"http://{host}:{port}{GATE_PATH}", "settings.API_PORT"
    return "", "unresolved"


def _http_get(url: str, timeout_s: float) -> tuple[bool, str]:
    """轻量 GET，返回 (是否可达, 内部原因)。

    4xx/5xx 也算「服务在」：探测要回答的是「后端进程活着吗」，不是「这条路径通不通」。
    """
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:  # noqa: S310 - 只探本机后端
            return True, f"HTTP {getattr(resp, 'status', 200)}"
    except urllib.error.HTTPError as exc:
        return True, f"HTTP {exc.code}（服务在，仅路径/方法不匹配）"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


_GATE_PROBE_CACHE: dict[str, tuple[float, GateProbe]] = {}
_GATE_PROBE_CACHE_TTL_S = 30.0


async def probe_gate_url(
    url: str = "",
    *,
    timeout_s: float = GATE_PROBE_TIMEOUT_S,
    env: dict[str, str] | None = None,
) -> GateProbe:
    """spawn 前自检门禁：GET {后端基地址}/api/health。

    探测是阻塞 IO，放线程里跑，免得占住事件循环（助手路径本身就在 async 上下文里）。
    url 不传就按 resolve_gate_url 现算 —— 调用方与 _build_env 读的是**同一条**来源链。
    成功结果按 probe_url 缓存 30 秒，避免热常驻每轮重复做一次本机 HTTP 探测。
    """
    if url:
        resolved, source = url, "explicit"
    else:
        resolved, source = resolve_gate_url(env)
    if not resolved:
        return GateProbe(
            url="",
            base_url="",
            source=source,
            reached=False,
            detail="门禁地址未能确定：没有任何来源给出后端地址（LZH_GATE_URL / LZH_BACKEND_URL / LZH_BACKEND_PORT / settings 全空）",
        )
    # 探测只关心「那台后端活着吗」，所以取 scheme://netloc（自定义门禁路径也能探）
    parts = urlsplit(resolved)
    base_url = (
        f"{parts.scheme}://{parts.netloc}"
        if parts.scheme and parts.netloc
        else resolved.rstrip("/")
    )
    probe_url = base_url + GATE_HEALTH_PATH
    now_mono = time.monotonic()
    cached = _GATE_PROBE_CACHE.get(probe_url)
    if cached is not None and (now_mono - cached[0]) < _GATE_PROBE_CACHE_TTL_S and cached[1].reached:
        return cached[1]
    reached, why = await asyncio.to_thread(_http_get, probe_url, timeout_s)
    result = GateProbe(
        url=resolved,
        base_url=base_url,
        source=source,
        reached=reached,
        detail=f"{probe_url} → {why}",
    )
    if reached:
        _GATE_PROBE_CACHE[probe_url] = (now_mono, result)
    return result


@dataclass(frozen=True)
class DshCapability:
    """一项「切内核之前必须先接通」的能力。ok=False 时 evidence 必须点明缺在哪。"""

    key: str
    label: str
    ok: bool
    evidence: str


# --- 工具面契约、四项能力闸门评估（已提炼至 app.core.dsh.capabilities）---
from app.core.dsh.capabilities import (
    RUNTIME_WRITE_FACE_PROBE,
    assess_assistant_capabilities,
    assistant_capability_gap,
    resolve_access_mode,
    _check_credentials_routes,
    _check_domain_endpoints,
    _check_permission_gate,
    _check_tool_whitelist,
    _face_domain_tools,
    _load_tool_face,
    _parse_patch_entries,
    _probe_runtime_write_face,
    _profile_attaches_our_face,
    _profile_default_model,
    _profile_tool_surface,
    _read_profile_patch,
    _runtime_write_face,
    _tool_face_path,
    _write_face_text,
)

# --- 回退链、失败分类与候选冷却（已提炼至 app.core.dsh.fallback）---
from app.core.dsh.fallback import (
    ASSISTANT_TOOL_LOOP_TIMEOUT_S,
    COOLDOWN_ENABLED_ENV,
    COOLDOWN_TTL_S,
    DEFAULT_FALLBACK_BUDGET_S,
    DEFAULT_MAX_CANDIDATES,
    FALLBACK_BUDGET_ENV,
    FALLBACK_ENABLED_ENV,
    FALLBACK_MAX_CANDIDATES_ENV,
    GATE_DENIAL_MARK,
    classify_dsh_failure,
    cooldown_class,
    cooldown_remaining,
    cooldown_snapshot,
    fallback_candidates,
    fallback_policy,
    failure_frame,
    failure_reason_kind,
    failure_suggestion,
    order_candidates_for_attempt,
    record_candidate_failure,
    reset_cooldowns,
    _attempt_reason,
    _attempts_summary,
    _candidate,
    _candidate_key,
    _cooldown_enabled,
    _env_flag,
    _env_number,
    _one_line,
    _read_model_config,
    _restore_selected_routes,
    _salient_line,
    _ASSISTANT_TIMEOUT_FLOOR_TRIGGER_S,
    _ATTEMPT_REASON_LIMIT,
    _AUTH_EVIDENCE_PATTERN,
    _COOLDOWN_CLASS_BY_KIND,
    _COOLDOWN_UNTIL,
    _FAILURE_SUGGESTIONS,
    _MIN_ATTEMPT_BUDGET_S,
    _SALIENT_LINE_PATTERN,
)


def _assistant_timeout(timeout_s: float) -> float:
    """把生产口径的助手预算抬到工具循环够用的长度（短预算原样尊重）。"""
    try:
        value = float(timeout_s)
    except (TypeError, ValueError):
        return ASSISTANT_TOOL_LOOP_TIMEOUT_S
    if value < _ASSISTANT_TIMEOUT_FLOOR_TRIGGER_S:
        return value
    return max(value, ASSISTANT_TOOL_LOOP_TIMEOUT_S)


def _turn_hard_cap_s() -> float:
    """单轮绝对上限（秒）：与常驻内核同一口径（LZH_DSH_TURN_HARD_CAP_S）。

    超时的第一语义是「空闲」：只要内核还在吐事件（工具循环 / 长命令），本轮就重置
    空闲计时、不掐断；这个硬上限只兜住「永远不收尾」的病态回合。
    """
    from app.core.dsh_resident import turn_hard_cap_s

    return turn_hard_cap_s()


def _payload_override_binding(
    override_provider: str | None,
    requested_provider: str | None,
    candidates: list,
) -> str:
    """payload 临时 key/baseUrl 绑定哪家 provider。

    显式绑定 > 请求点名的 provider > 首候选 provider。回退到别家时
    临时 key/baseUrl 不跟过去（见 _inject_provider_key 的绑定判定）。
    """
    for value in (override_provider, requested_provider):
        bound = str(value or "").strip().lower()
        if bound:
            return bound
    for cand in candidates or []:
        if isinstance(cand, dict):
            bound = str(cand.get("provider") or "").strip().lower()
            if bound:
                return bound
    return ""


def _apply_payload_base_url(candidates: list, *, binding: str, base_url: str) -> list:
    """把 payload baseUrl 只盖到绑定 provider 的候选副本上（不改配置对象）。"""
    override = str(base_url or "").strip()
    if not override or not binding:
        return candidates
    out = []
    for cand in candidates or []:
        if (
            isinstance(cand, dict)
            and str(cand.get("provider") or "").strip().lower() == binding
        ):
            out.append({**cand, "baseUrl": override})
        else:
            out.append(cand)
    return out


def normalize_step_usage(usage: dict | None) -> dict:
    """DSH step_end usage → {prompt_tokens, completion_tokens, cached_tokens, total_tokens}。

    与 ai.py 流式落账同一口径：pi-ai 的 inputTokens 是未命中输入，
    totalTokens 大于 input+output 且带 cache 时，总输入补 cacheRead/Write。
    """
    if not isinstance(usage, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    def _int(*keys: str) -> int:
        for key in keys:
            try:
                value = int(usage.get(key) or 0)
            except (TypeError, ValueError):
                value = 0
            if value:
                return value
        return 0
    raw_in = _int("inputTokens", "prompt_tokens")
    raw_out = _int("outputTokens", "completion_tokens")
    cache_r = _int("cacheReadTokens", "cacheRead", "cached_tokens")
    cache_w = _int("cacheWriteTokens", "cacheWrite")
    raw_total = _int("totalTokens", "total_tokens")
    if raw_total > (raw_in + raw_out) and (cache_r > 0 or cache_w > 0):
        total_in = raw_in + cache_r + cache_w
    else:
        total_in = max(raw_in, cache_r)
    total = raw_total or (total_in + raw_out)
    return {
        "prompt_tokens": total_in,
        "completion_tokens": raw_out,
        "cached_tokens": cache_r,
        "total_tokens": total,
    }


def record_dsh_step_usage(usage: dict | None, *, model_id: str = "", provider: str = "") -> bool:
    """DSH step usage 落 llm_token_logs（非流式收集器与孵化流式共用）。

    无真实 in/out 时不记（不编造）；记账异步旁路，失败只记日志。
    返回是否已安排落账。
    """
    norm = normalize_step_usage(usage)
    if norm["prompt_tokens"] <= 0 and norm["completion_tokens"] <= 0:
        return False
    try:
        from app.core.llm_helper import _record_token_usage

        asyncio.create_task(
            _record_token_usage(
                str(model_id or "").strip() or "dsh",
                norm["prompt_tokens"],
                norm["completion_tokens"],
                norm["cached_tokens"],
                provider_name=str(provider or "").strip(),
            )
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 记账旁路不许反噬主链路
        logger.debug("[dsh] step usage 落账跳过: %s", exc)
        return False


async def _collect_stream_as_task(
    prompt: str,
    *,
    tier: str | None,
    timeout_s: float,
    profile: str | None,
    novel_id: str | int | None,
    web_search: bool | None,
    author_rules: bool,
    reasoning_effort: str | None,
    model_id: str | None,
    provider: str | None,
    chat_session_id: str,
    started: float,
    api_key: str = "",
    override_provider: str = "",
    base_url: str = "",
) -> DshResult:
    """P1-1 非流式收集器：把 run_assistant_stream 的事件收成 DshResult。

    session 续接与流式完全一致：load_dsh_session 取已落盘的内核 session，
    新 session 事件 remember 回去——先流式后非流式（及反序）接续同一上下文。
    tool_calls 数 tool_call 事件；tokens_used 累 step_end usage（拿不到为 None）。
    """
    text_parts: list[str] = []
    tool_calls = 0
    tokens_used: int | None = None
    usage_totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "total_tokens": 0,
    }
    dsh_sid = load_dsh_session(chat_session_id) or ""
    error_status = ""
    error_reason = ""
    async for evt in run_assistant_stream(
        prompt,
        tier=tier,
        timeout_s=timeout_s,
        profile=profile,
        novel_id=novel_id,
        session_id=dsh_sid,
        web_search=web_search,
        author_rules=author_rules,
        reasoning_effort=reasoning_effort,
        model_id=model_id,
        model_provider=provider,
        chat_session_id=chat_session_id,
        api_key=api_key,
        override_provider=override_provider,
        base_url=base_url,
    ):
        etype = str(evt.get("type") or "")
        if etype == "content":
            text_parts.append(str(evt.get("content") or ""))
        elif etype == "tool_call":
            tool_calls += 1
        elif etype == "session":
            new_sid = str(evt.get("session_id") or "")
            if new_sid and new_sid != dsh_sid:
                remember_dsh_session(chat_session_id, new_sid)
                dsh_sid = new_sid
        elif etype == "status" and str(evt.get("phase") or "") == "step_end":
            usage = evt.get("usage")
            if isinstance(usage, dict):
                norm = normalize_step_usage(usage)
                if norm["total_tokens"] > 0:
                    tokens_used = (tokens_used or 0) + norm["total_tokens"]
                    for _k in usage_totals:
                        usage_totals[_k] += norm[_k]
        elif etype == "error":
            error_status = str(evt.get("status") or STATUS_NONZERO_EXIT)
            error_reason = str(evt.get("reason") or evt.get("message") or "")
        elif etype == "done":
            done_sid = str(evt.get("session_id") or "")
            if done_sid and done_sid != dsh_sid:
                remember_dsh_session(chat_session_id, done_sid)
                dsh_sid = done_sid
    elapsed = round(time.monotonic() - started, 3)
    text = "".join(text_parts)
    # DSH 非流式落账（残留第 6 项）：此前只回 tokens_used 不写 llm_token_logs。
    # 聚合本轮全部 step 一次落账；无真实 in/out 不记。
    usage_detail = dict(usage_totals) if tokens_used else None
    if usage_detail:
        record_dsh_step_usage(
            {
                "prompt_tokens": usage_detail["prompt_tokens"],
                "completion_tokens": usage_detail["completion_tokens"],
                "cached_tokens": usage_detail["cached_tokens"],
                "total_tokens": usage_detail["total_tokens"],
            },
            model_id=str(model_id or ""),
            provider=str(provider or ""),
        )
    if error_status and not text.strip():
        return DshResult(
            ok=False, status=error_status, text=text, exit_code=None,
            elapsed_s=elapsed, stderr_tail="", reason=error_reason,
            tool_calls=tool_calls, tokens_used=tokens_used, session_id=dsh_sid,
            usage=usage_detail,
        )
    return DshResult(
        ok=True, status=STATUS_OK, text=text, exit_code=0,
        elapsed_s=elapsed, stderr_tail="", reason="",
        tool_calls=tool_calls, tokens_used=tokens_used, session_id=dsh_sid,
        usage=usage_detail,
    )


async def run_assistant_task(
    prompt: str,
    *,
    tier: str | None = "global",
    timeout_s: float = 110.0,
    profile: str | None = None,
    model_fallback: bool = True,
    model_id: str | None = None,
    provider: str | None = None,
    novel_id: str | int | None = None,
    web_search: bool | None = None,
    author_rules: bool = True,
    reasoning_effort: str | None = None,
    chat_session_id: str = "",
    api_key: str = "",
    override_provider: str = "",
    base_url: str = "",
) -> DshResult:
    """全局助手走内核的唯一入口：先过能力闸门，再按回退链 spawn。

    api_key/base_url 是 payload 临时覆盖（不落盘）：带 key 时有会话也绕
    常驻走 spawn（收集器→流式同一口径）；只盖绑定 provider 的候选，
    回退别家改用其配置 key/baseUrl。

    闸门不过 ⇒ 返回 ok=False / status=capability_gap（带四项明细），**不 spawn**，
    调用方也不得回落 legacy —— 回落会把「切不过去」伪装成成功。

    闸门通过后（T-129）：候选序列 = 选中模型 + fallbackChain（去重、默认最多 3 条、
    总时长有上限）。每一条都「重建受管路由段 → 重新 spawn 一次」，返回结果带
    attempts；只有模型级故障才换下一条。model_fallback=False 仅供单点调试用。

    novel_id（T-132/T-137）：**三个助手入口**（全局 / 孵化 / 创作）都从这里把"当前作品"
    交给内核 —— 由入口按会话上下文传入，绝不从模型自报的工具参数里取。

    web_search（T-404）：本轮的联网三态（None 自判 / True 强制 / False 关闭），原样交给
    run_dsh_task 落成 spawn env：**只有 False** 才注入 LZH_WEB_OFF=1（工具面级禁网）。
    回退链每一条候选都带同一个值 —— 换模型不许把「关」换成「开」。
    """
    started = time.monotonic()
    # P1-1：带会话 id 的非流式入口不再裸 spawn——复用流式的常驻内核与
    # session 续接（load/remember 与流式同一份落盘），tool_calls/usage 回真实值。
    # 无会话 id 的一次性调用保持旧 spawn，计数为 None（unknown，不填 0）。
    if str(chat_session_id or "").strip():
        return await _collect_stream_as_task(
            prompt,
            tier=tier,
            timeout_s=timeout_s,
            profile=profile,
            novel_id=novel_id,
            web_search=web_search,
            author_rules=author_rules,
            reasoning_effort=reasoning_effort,
            model_id=model_id,
            provider=provider,
            chat_session_id=str(chat_session_id).strip(),
            started=started,
            api_key=api_key,
            override_provider=override_provider,
            base_url=base_url,
        )
    # T-326：工具循环比"单轮问答"慢数倍（实测：一次 read 约 100s、一次 grep 约 120s）。
    # 110s 是**零工具时代**的口径（旧默认 profile 一个工具都没有，一次模型往返就完事）；
    # 工具面全开之后沿用 110s 就会把"做得对但慢"判成超时 —— 那不是模型不行，是预算不对。
    # 只抬 ≥100s 的调用（生产口径）：1~60s 的短预算都是单测/调试显式要的"卡超时"，
    # 一律原样尊重。上限取 240s：仍在 aiClient 的 300s 之内。
    timeout_s = _assistant_timeout(timeout_s)
    # T-165：档位只算一次，闸门判定 / profile 选择 / spawn 传参都用同一个值。
    # 来源只有一条：服务端策略（resolve_access_mode → settings 表）；请求体读不到这里。
    access_mode, access_mode_why = _access_mode_for_gate(tier, None)
    logger.info("[dsh] 本轮权限档：%s（%s）", access_mode, access_mode_why)
    capabilities = assess_assistant_capabilities(
        tier=tier, profile=profile, access_mode=access_mode
    )
    gap = assistant_capability_gap(capabilities)
    if gap is not None:
        failed = [c.key for c in capabilities if not c.ok]
        logger.error(
            "[dsh] 助手切内核被拒：%s 未接通（%s）；未通过项=%s",
            gap.label,
            gap.evidence,
            ",".join(failed),
        )
        return DshResult(
            ok=False,
            status=STATUS_CAPABILITY_GAP,
            text="",
            exit_code=None,
            elapsed_s=round(time.monotonic() - started, 3),
            stderr_tail="",
            reason=f"{gap.label} 未接通：{gap.evidence}",
            capabilities=capabilities,
        )
    # T-326：闸门通过之后、改路由段之前，把按档 profile 幂等落盘。
    # 换默认 profile（lzh-brain → lzh-brain-full）之后，"部署里还没有那一份"的环境
    # （新装机 / tmp DSH_HOME 的单测）会让 ensure_profile_routes 报"profile 目录不存在"，
    # 助手于是在路由同步阶段就 not_configured —— 那是缺个目录，不是缺能力。
    # 落盘幂等（与仓库模板逐字节一致时一个字节都不写），非按档 profile 直接跳过。
    name = _profile_name(profile, access_mode)
    prepared, prepare_why = _prepare_tier_profile(name)
    if not prepared:
        logger.error("[dsh] 按档 profile %s 落盘失败：%s", name, prepare_why)
        return DshResult(
            ok=False,
            status=STATUS_NOT_CONFIGURED,
            text="",
            exit_code=None,
            elapsed_s=round(time.monotonic() - started, 3),
            stderr_tail="",
            reason=f"按档 profile 落盘失败：{prepare_why}",
            capabilities=capabilities,
        )
    # T-130：spawn 前自检门禁（**在回退链循环之外，只探一次** —— 后端连不上与
    # 换哪条候选模型无关）。探不通 ⇒ 一条候选都不 spawn：内核起得来、工具面也在，
    # 但每次工具调用都会被门禁判成拒绝，模型只能对用户说「我做不到」——那是把
    # 「服务连不上」伪装成「AI 不会」。
    gate_probe = await probe_gate_url()
    if not gate_probe.reached:
        logger.error(
            "[dsh] 门禁不可达，拒绝启动内核（未 spawn）：url=%s 来源=%s 探测=%s",
            gate_probe.url or "（未确定）",
            gate_probe.source,
            gate_probe.detail,
        )
        return DshResult(
            ok=False,
            status=STATUS_GATE_UNREACHABLE,
            text="",
            exit_code=None,
            elapsed_s=round(time.monotonic() - started, 3),
            stderr_tail="",
            # reason 是内部细节（只进日志 / engine 字段）；用户可见文案由 api/ai.py
            # 按 status 给中性人话，别把地址与异常名漏到界面上。
            reason=(
                f"门禁不可达（{gate_probe.url or '地址未确定'}，来源 {gate_probe.source}）："
                f"{gate_probe.detail}"
            ),
            capabilities=capabilities,
            gate_url=gate_probe.url,
            gate_reached=False,
            gate_detail=gate_probe.detail,
        )
    logger.info(
        "[dsh] 门禁自检通过：url=%s 来源=%s（%s）",
        gate_probe.url,
        gate_probe.source,
        gate_probe.detail,
    )

    def _with_gate(res: DshResult) -> DshResult:
        """把门禁地址与自检结果挂到结果上（只给日志 / engine 字段读）。"""
        return replace(
            res,
            gate_url=gate_probe.url,
            gate_reached=gate_probe.reached,
            gate_detail=gate_probe.detail,
        )

    # profile 名已在闸门之前解析并落盘（见上面那段 T-326 注释），这里不再重复解析。
    gate_profile = _gate_profile_for_tier(tier)

    cfg = _read_model_config()
    policy = fallback_policy(cfg)
    # P1-4：非流式入口同样要按请求选择模型；此前只认全局 activeModel，
    # 与流式/模型选择器分叉。显式 provider 查无此条时由 _pick_model 返回 None，
    # 后续只能尝试明确配置的 fallbackChain，并在结果里标记，绝不跨商冒名顶替。
    requested_candidate = _pick_model(cfg, model_id=model_id, provider=provider)
    if (model_id or provider) and requested_candidate is None:
        logger.warning(
            "[dsh] 请求的模型未在 provider=%s 下解析到，首选不冒充已选模型：model=%s",
            provider or "(未指定)", model_id or "(未指定)",
        )
    if not model_fallback:
        policy = DshFallbackPolicy(
            enabled=False, max_candidates=1, total_budget_s=policy.total_budget_s
        )
    # T-396：最近明确失败过的候选沉到最后（一条都不删）。同一问题连发两次时，
    # 第二次就不会再拿已经 429 / 410 / 超时的那几条打头白等。
    candidates = order_candidates_for_attempt(
        fallback_candidates(cfg, policy, model_id=model_id, provider=provider)
    )
    # payload 临时覆盖绑定：显式 > 请求 provider > 首候选；baseUrl 只盖绑定家。
    _override_binding = _payload_override_binding(override_provider, provider, candidates)
    candidates = _apply_payload_base_url(
        candidates, binding=_override_binding, base_url=base_url
    )

    # 一条候选都算不出来（模型配置读不到 / 一条 model 都没有）：不许假装试过，
    # 按既有单次 spawn 语义把「配置缺失」如实交给 run_dsh_task 去报。
    if not candidates:
        result = await run_dsh_task(
            prompt,
            timeout_s=timeout_s,
            profile=name,
            gate_profile=gate_profile,
            access_mode=access_mode,
            novel_id=novel_id,
            web_search=web_search,
            author_rules=author_rules,
            reasoning_effort=reasoning_effort,
            chat_session_id=chat_session_id,
            api_key=api_key,
            override_provider=_override_binding,
        )
        return _with_gate(replace(result, capabilities=capabilities))

    attempts: list[DshAttempt] = []
    last: DshResult | None = None
    deadline = started + policy.total_budget_s

    for index, cand in enumerate(candidates, start=1):
        remaining = deadline - time.monotonic()
        # 第一条**永远**要试（T-130 修）：预算恰等于 _MIN_ATTEMPT_BUDGET_S 时，
        # Windows 的 monotonic 只有 ~15.6ms 粒度，只要第一条之前有过一次 await
        # （例如门禁自检），remaining 就会变成 5.0-ε < 5.0 ⇒ 一条都不试就报
        # all_models_failed。预算紧到只够一次，也必须是「试一次」而不是「零次」。
        if attempts and remaining < _MIN_ATTEMPT_BUDGET_S:
            logger.warning(
                "[dsh] 回退链预算用尽（已试 %d 条，总上限 %.0fs），不再开下一条",
                len(attempts),
                policy.total_budget_s,
            )
            break
        # 每条候选都重建一次受管路由段：内核只认 profile 里那条 agent-default-model，
        # 「换候选」在实现上就是「换这一段」。
        routes_ok, routes_why = _sync_profile_routes(name, cand)
        if not routes_ok:
            attempts.append(
                DshAttempt(
                    index=index,
                    provider=cand["provider"],
                    model_id=cand["modelId"],
                    base_url=cand["baseUrl"],
                    source=cand["source"],
                    status=STATUS_NOT_CONFIGURED,
                    kind="config_error",
                    reason=_one_line(routes_why),
                    elapsed_s=0.0,
                    retryable=False,
                )
            )
            logger.error(
                "[dsh] 候选 #%d %s/%s 的路由段写不出来：%s",
                index,
                cand["provider"],
                cand["modelId"],
                routes_why,
            )
            break

        attempt_timeout = max(_MIN_ATTEMPT_BUDGET_S, min(timeout_s, remaining))
        attempt_started = time.monotonic()
        try:
            result = await run_dsh_task(
                prompt,
                timeout_s=attempt_timeout,
                profile=name,
                gate_profile=gate_profile,
                candidate=cand,
                access_mode=access_mode,
                novel_id=novel_id,
                web_search=web_search,
                author_rules=author_rules,
                reasoning_effort=reasoning_effort,
                chat_session_id=chat_session_id,
                api_key=api_key,
                override_provider=_override_binding,
            )
        except asyncio.CancelledError:
            # 用户主动 abort：路由段必须还原，而且**绝不**换下一条
            _restore_selected_routes(name)
            raise
        elapsed = round(time.monotonic() - attempt_started, 3)
        last = result

        succeeded = bool(result.ok and result.status == STATUS_OK and result.text.strip())
        if succeeded:
            retryable, kind = False, "success"
        else:
            retryable, kind = classify_dsh_failure(
                result.status,
                reason=result.reason,
                stderr_tail=result.stderr_tail,
                text=result.text,
            )
        attempts.append(
            DshAttempt(
                index=index,
                provider=cand["provider"],
                model_id=cand["modelId"],
                base_url=cand["baseUrl"],
                source=cand["source"],
                status=result.status,
                kind=kind,
                reason="成功" if succeeded else _attempt_reason(result),
                elapsed_s=elapsed,
                retryable=retryable,
            )
        )

        if not succeeded:
            # T-396：按分类记冷却（429/凭据 / 410·404 / 超时 / 5xx）。success 不记，
            # 认不出的失败也不记 —— 冷却只该落给「已经明确失败过」的候选。
            record_candidate_failure(cand, kind=kind, reason=attempts[-1].reason)

        if succeeded:
            # 成功：保留**生效的那条**路由（下一次请求会重新从选中模型开始，
            # 因为闸门与 spawn 前都会再同步一次路由，不会把用户选择改掉）。
            logger.info(
                "[dsh] 回退链第 %d/%d 条成功：%s/%s（%.1fs，候选来源=%s）",
                index,
                len(candidates),
                cand["provider"],
                cand["modelId"],
                elapsed,
                cand["source"],
            )
            # elapsed_s 报**总时长**（用户等的那段时间），每一条自己的耗时在 attempts 里
            _fallback_info = None
            _requested_key = (
                (
                    str((requested_candidate or {}).get("provider") or ""),
                    str((requested_candidate or {}).get("modelId") or ""),
                )
                if requested_candidate
                else None
            )
            _success_key = (str(cand.get("provider") or ""), str(cand.get("modelId") or ""))
            _requested_missing = bool(model_id or provider) and requested_candidate is None
            _switched = (
                index > 1
                or _requested_missing
                or (_requested_key is not None and _requested_key != _success_key)
            )
            if _switched:
                _first = candidates[0] if candidates else {}
                _requested_label = (
                    _resident_cand_label(requested_candidate)
                    if requested_candidate
                    else "/".join(
                        part for part in (str(provider or ""), str(model_id or "")) if part
                    )
                    or _resident_cand_label(_first)
                )
                _fallback_info = {
                    "from": _requested_label,
                    "to": _resident_cand_label(cand),
                    "attempt_index": index,
                    "attempts_total": len(candidates),
                    # 首选无法解析 / 首条就不是请求的模型：这属于“你要的模型不可用”，
                    # 不能记成“它自己失败了”；index>1 则是真实失败后切换，保留 kind。
                    "reason_kind": (
                        "selected_model_unavailable"
                        if (_requested_missing or index == 1)
                        else kind
                    ),
                    # 只放路由标签，不含 key/baseUrl；供响应如实回填实际模型。
                    "from_provider": str((requested_candidate or {}).get("provider") or provider or ""),
                    "from_model": str((requested_candidate or {}).get("modelId") or model_id or ""),
                    "to_provider": str(cand.get("provider") or ""),
                    "to_model": str(cand.get("modelId") or ""),
                }
            return _with_gate(
                replace(
                    result,
                    elapsed_s=round(time.monotonic() - started, 3),
                    capabilities=capabilities,
                    attempts=tuple(attempts),
                    model_fallback=_fallback_info,
                )
            )

        logger.warning(
            "[dsh] 回退链第 %d/%d 条失败：%s/%s status=%s kind=%s retryable=%s 耗时=%.1fs 原因=%s",
            index,
            len(candidates),
            cand["provider"],
            cand["modelId"],
            result.status,
            kind,
            retryable,
            elapsed,
            attempts[-1].reason,
        )
        if not retryable:
            break

    # 走到这里 = 没有任何一条成功。先把用户选中的那条还原回去，再把「试过哪几条、
    # 各自为什么失败」原样带回（不静默降级、不谎报成功）。
    restore_ok, restore_why = _restore_selected_routes(name)
    summary = _attempts_summary(tuple(attempts))
    status = (
        STATUS_ALL_MODELS_FAILED
        if len(attempts) > 1
        else (last.status if last is not None else STATUS_NOT_CONFIGURED)
    )
    reason = f"回退链未成功（试过 {len(attempts)} 条候选）：{summary}"
    if not restore_ok:
        reason += f"；路由还原失败：{_one_line(restore_why)}"
    logger.error("[dsh] %s", reason)
    return _with_gate(
        DshResult(
            ok=False,
            status=status,
            text="",
            exit_code=last.exit_code if last is not None else None,
            elapsed_s=round(time.monotonic() - started, 3),
            stderr_tail=(last.stderr_tail if last is not None else "")[-_STDERR_TAIL_LIMIT:],
            reason=reason,
            capabilities=capabilities,
            attempts=tuple(attempts),
        )
    )




# ============================================================
# T-342：真流式（'--json' 事件流）+ 会话续接（'--session-id'）
# ------------------------------------------------------------
# 事实（2026-11 实测，node <cli> --profile lzh-brain-full --json "<任务>"）：
#   stdout 是 **newline-delimited run events**（每行一个 JSON 对象），不是 SSE。
#   观测到的 type 全集：session / status / thinking / text / tool_call / tool_result
#   / final / error，**外加**（内核 P-09 之后）text_delta / thinking_delta /
#   text_retract（逐分片的正文与思考、以及同步内重试的作废信号）。
#   P-09 之前 text 是「一整步的消息、一步一条」，模型整段生成期间（实测 20~72s）
#   零字可见；P-09 之后正文与思考在**首 token 到达时就开始逐分片下发**，
#   step 提交时的整段 text 仍照发（带 streamed=true），由 DshDeltaAssembler
#   判定是否重复 —— 没打补丁的内核（换机器/未 apply）不发 delta 事件，
#   因此回落成「整段一次」，两条路径都由同一份代码服务。
#   同理**没有**独立的「代码执行」事件类型：代码执行就是一次 tool_call
#   （win_bash / run_code 之类），这里按工具名归类成 kind=code，不伪造类型。
# 会话续接：'--session-id' 只能**领养已存在的 Session**（未知 id 会得到
#   {"type":"error","message":"session ... does not exist"}，退出码 1）。
#   所以 id 由内核在 session 事件里给出，我们落盘复用（见 load/remember）。
# ============================================================

# --- 事件解析、增量流拼装与状态追踪（已提炼至 app.core.dsh.events）---
from app.core.dsh.events import (
    CODE_TOOL_NAMES,
    DSH_JSON_FLAG,
    DSH_SESSION_STORE_ENV,
    DSH_SESSION_STORE_NAME,
    DshDeltaAssembler,
    DshStateTracker,
    detect_unverified_claims,
    is_code_tool,
    load_dsh_session,
    map_dsh_ndjson,
    parse_dsh_event,
    remember_dsh_session,
    _assemble_stream_event,
    _normalize_schedule,
    _normalize_todos,
    _one_line_preview,
    _session_store_path,
    _state_json,
    _todo_counts,
    _tool_param_summary,
    _unwrap_gateway_result,
    _DSH_SESSION_STORE_LIMIT,
    _PRESENTED_DESC_LIMIT,
    _PRESENTED_MAX_FILES,
    _TOOL_RESULT_PREVIEW_LIMIT,
    _TOOL_SUMMARY_KEYS,
    _TOOL_SUMMARY_LIMIT,
    _UNVERIFIED_CLAIM_RE,
    _UNVERIFIED_MIN_CHARS,
)

# ---- T-430 · 常驻内核（P-10）：进程起一次，多轮复用 -------------------------
# 依据：每轮 spawn 的冷启动 = node 0.93s + profile 挂载 ~6.2s（本机实测 --help 7.34s），
# 用户要求「从打开软件那一刻内核就应该启动」。P-10 给 headless 加了 --resident：
# 挂载完成吐 resident_ready，之后 stdin 一行一请求、每轮 turn_end 收尾。
# 这里只做「把常驻进程的一轮接成与 spawn 路径一致的归一化事件流」；进程生死在
# app/core/dsh_resident.py（它负责崩了自动重启、空闲退出）。


# ---- T-456 · 权限档从「进程身份」改成「会话属性」 -------------------------
# 审计（docs/audit/parity-domainB-kernel.md 第 29-31 行、D1-5、D2-5）：
# 本体把分权拆成三条轴 —— profile（进程级 / bundle 组合）、agent preset（会话级 /
# 工具面）、permission preset（会话级 / 沙箱 + 审批粒度，落 sandbox/mode 与
# approval/policy 两个会话事件，每次受限调用现读）。我们把后两条**合并成了一条
# 进程级 profile 轴**（lzh-brain / -rw / -full），于是：
#   ① 换档 = 换进程 ⇒ 换档后首问要重付 8~13 秒挂载；
#   ② 两窗口用不同档 ⇒ 常驻内核全局只留一个签名 ⇒ 互相踢（本模块的签名机制）；
#   ③ 同签名并发两对话只能排队（内核单 Agent 驱动，见 dsh_resident 的 _lock）。
# T-456 只动**权限**这一条轴（工具面仍是进程级，第二阶段再做）：
#   · 签名去掉权限档 ⇒ 两档命中同一个 key、同一个 pid；
#   · 每轮请求体带 permission（P-13）⇒ 内核把它写进**该会话**的 sandbox/mode /
#     approval/policy，于是同一进程内不同会话各自生效；
#   · 旧行为整条留成降级开关 LZH_TIER_PER_PROCESS=1（换档照样换进程）。
# 代价（写进 docs/T-456-会话级权限.md，不许含糊）：工具面是进程级的，所以所有会话
# 共用同一份 profile 的工具面；「这一档不许写」由内核的会话级沙箱兜住（read-only 档
# 下 fs-sandbox 对每次写直接 FS_SANDBOX_DENIED），而不是靠"没挂这个工具"。
TIER_PER_PROCESS_ENV = "LZH_TIER_PER_PROCESS"
# 常驻内核跑的 profile：**与权限档无关**（进程级工具面）。取默认入口 lzh-brain-full，
# 因为它一个原生提供方都不缺 —— 窄档的窄由会话级沙箱与梨侧门禁兜，而不是靠少挂工具。
RESIDENT_PROFILE = DEFAULT_PROFILE
# 梨侧四档 → 内核会话级沙箱档（P-13 的 permission.sandbox）。
# 与 KERNEL_SANDBOX_FOR_ACCESS_MODE 的区别要说清：那张表是**进程挂载**口径（只读档也
# 给 workspace-write，因为只读档的 profile 里工具本来就全关，沙箱只是兜底）；
# 这张是**会话**口径 —— 只读会话必须真的只读，所以它给 read-only。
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


def tier_per_process_enabled() -> bool:
    """T-456 降级开关：权限档是否仍按「进程身份」处理（旧行为）。默认关。

    为 True ⇒ 换档重建进程、两档不能同时活；为 False ⇒ 权限档随请求下发到会话。
    实现上两处都读它（本模块的签名 + dsh_resident 的换签名回收），所以只改这一个
    环境变量就能整条退回旧行为，不用改代码。
    """
    raw = str(os.environ.get(TIER_PER_PROCESS_ENV) or "").strip().lower()
    return raw in ("1", "on", "true", "yes")


def resident_mode_enabled() -> bool:
    """这一轮走不走「会话级权限」这条路（常驻开着且没打开降级开关）。"""
    from app.core import dsh_resident

    return dsh_resident.resident_supported() and not tier_per_process_enabled()


def kernel_run_profile(profile: str | None, access_mode: str | None) -> str:
    """本轮内核真正要挂的 profile。

    · 调用方点名（参数或 DSH_PROFILE）⇒ 逐位用它（既有语义不变）；
    · 会话级权限模式（默认）⇒ RESIDENT_PROFILE，**与权限档无关**：
      同一份工具面服务所有会话，窄档的窄由会话级沙箱 + 梨侧门禁兜；
    · 降级模式（LZH_TIER_PER_PROCESS=1）⇒ 按档取 profile（T-165 的老行为）。
    """
    explicit = profile or os.environ.get("DSH_PROFILE")
    if explicit:
        return str(explicit).strip()
    if resident_mode_enabled():
        return RESIDENT_PROFILE
    return _profile_name(None, access_mode)


def resident_sandbox_mode(access_mode: str | None = None) -> str:
    """本会话的内核沙箱档（P-13 的 permission.sandbox）。

    梨侧档位映射见 RESIDENT_SANDBOX_FOR_ACCESS_MODE；部署显式改道
    （LZH_DSH_KERNEL_SANDBOX）只在**更严**时生效 —— 环境变量可以把围栏拉回来，
    但不许把只读会话放开（那等于让一个部署开关悄悄毁掉"仅可查看"这个承诺）。
    """
    mode = (access_mode or "").strip().lower()
    wanted = RESIDENT_SANDBOX_FOR_ACCESS_MODE.get(mode, ASSISTANT_PERMISSION_MODE)
    explicit = (os.environ.get(KERNEL_SANDBOX_ENV) or "").strip().lower()
    if explicit in KERNEL_SANDBOX_MODES:
        if _SANDBOX_STRICTNESS[explicit] < _SANDBOX_STRICTNESS[wanted]:
            return explicit
    return wanted


def resident_session_permission(access_mode: str | None = None) -> dict:
    """本会话要下发给内核的权限（P-13 请求体的 permission 字段）。

    两个旋钮分开给，是因为上游的 preset 表把「沙箱」与「审批」绑在一起
    （danger-full-access ⇒ never），而 T-443 已经裁定四档一律 ask：沙箱放开不等于
    不再问。给成 {sandbox, approval} 就让这两件事各归各位。
    """
    return {
        "sandbox": resident_sandbox_mode(access_mode),
        "approval": kernel_approval_policy(),
    }


def resident_signature(name: str, access_mode: str) -> str:
    """常驻内核的进程身份：只含**真正搬不动**的进程属性。

    · profile（进程级组合；会话级权限模式下它与权限档无关，见 kernel_run_profile）；
    · 工作区根（spawn cwd = DSH 的 workspaceRoot，挂载后搬不动）。

    T-434 先把「作品作用域 / 联网 / 模型」移出去（前两项走 P-11 的 env 覆盖、
    模型走 P-11 的 model 覆盖）；T-456 再把**权限档**移出去 —— 它是会话属性，
    每轮随请求下发（P-13 的 permission）。理由都是源码事实：
    本体从不因为会话换档而重启进程，沙箱档与审批策略就是会话日志里的两个事件。

    降级开关（LZH_TIER_PER_PROCESS=1）保留旧口径：此时权限档重新算进签名，
    于是换档 = 换进程，两档不能同时活 —— 与改造前逐位一致。
    """
    parts = [str(name or "")]
    if tier_per_process_enabled():
        parts.append(str(access_mode or ""))
    parts.append(str(_workspace_root()))
    return "|".join(parts)


# ---- T-433 / T-434 · 模型记在进程上，但不再"换模型就重建" ----------------
# 病史（2026-11-04 04:32~04:40 实测）：签名里带 provider/modelId/baseUrl，而
# dsh_resident.kernel_for 遇到"别的签名"会先把旧进程停掉 ⇒ 只要这一轮先试的候选
# 换了（agnes 没答出来 → 退到 nvidia），上一轮那个已经挂好的进程就被停掉，下一轮
# 再从 0 挂 7.5~8s：日志于是长成「每轮都是第 1 轮、pid 每次都变、每轮都付挂载」。
#
# T-433 把模型移出签名、改成"钉在进程上"，换模型仍然重建一次；T-434 把 P-11 的
# **每轮 model 覆盖**接上以后，同供应商换模型变成进程内热切换（pid 不变）。
# 下面这条记录的用途因此收窄成两件事：
#   · 记住活进程**现在**服务哪条模型（日志/验收看得见，attempts 与实跑一致）；
#   · 记住**用户当初选中的**是哪条（_resident_plan 用它区分"用户真换了"与
#     "我们自己把冷却候选沉底" —— T-433 的病根）。
_RESIDENT_PINS: dict[str, dict] = {}

# P0-6：正在跑的轮次台账（产品 chat session id -> 常驻内核）。
# 只用于「停止 / 插话」找到正确的内核；轮次结束即删，不做长期缓存。
_ACTIVE_TURNS: dict[str, dict] = {}


def active_turn_info(chat_session_id: str) -> dict | None:
    """诊断用：当前这个产品会话有没有在跑的常驻内核轮次。"""
    entry = _ACTIVE_TURNS.get(str(chat_session_id or "").strip())
    if not entry:
        return None
    return {"pid": entry["kernel"].pid, "signature": entry["signature"]}


async def steer_active_turn(chat_session_id: str, message: str) -> bool:
    """P0-6：把一条纠偏消息塞进该会话仍在跑的那一轮。"""
    entry = _ACTIVE_TURNS.get(str(chat_session_id or "").strip())
    if not entry:
        return False
    return await entry["kernel"].steer(message)


async def cancel_active_turn(chat_session_id: str) -> bool:
    """P0-6：打断该会话仍在跑的那一轮（前端停止按钮的兜底入口）。"""
    entry = _ACTIVE_TURNS.get(str(chat_session_id or "").strip())
    if not entry:
        return False
    return await entry["kernel"].cancel(reason="user")


async def answer_active_question(chat_session_id: str, call_id: str, answers: list) -> bool:
    """P0-3：回答该会话内核挂起的提问/计划审批。"""
    sid = str(chat_session_id or "").strip()
    entry = _ACTIVE_TURNS.get(sid) if sid else None
    if entry:
        return await entry["kernel"].answer_question(call_id, answers)
    # 新会话首轮：前端可能还没有后端生成的 chat id。只有一个活跃轮次时直接用它，
    # 否则宁可返回 False 让前端回退成新消息，也不把答案写进错误的会话。
    if len(_ACTIVE_TURNS) == 1:
        only = next(iter(_ACTIVE_TURNS.values()))
        return await only["kernel"].answer_question(call_id, answers)
    return False


async def set_active_plan_mode(chat_session_id: str, active: bool) -> bool:
    """P0-3：切换该会话内核的 Plan Mode。

    有活跃轮次就直接用那个内核；没有（/plan 在发送前）就取当前运行中的内核，
    并带上该产品会话映射到的 DSH session id —— 内核会先领养/创建 Agent，
    再把 plan intent 挂到它的下一个 pre-step。
    """
    sid = str(chat_session_id or "").strip()
    if not sid:
        return False
    entry = _ACTIVE_TURNS.get(sid)
    if entry:
        return await entry["kernel"].set_plan_mode(active)
    from app.core import dsh_resident

    kernels = list(dsh_resident.running_kernels())
    if not kernels:
        # /plan 可能发生在软件刚启动、还没有第一轮对话时：先按全局入口的档位预热一个内核
        # （档位不许写死字面量，取全局会话入口 ai_chat 的映射）。
        from app.core.agent_tier import tier_for_entry

        warmed = await prewarm_resident_kernel(tier=tier_for_entry("ai_chat"), timeout_s=80.0)
        if not warmed.get("ok"):
            return False
        kernels = list(dsh_resident.running_kernels())
        if not kernels:
            return False
    kernel = kernels[0]
    dsh_sid = load_dsh_session(sid) or ""
    if not dsh_sid:
        # 新会话：先生成一个内核认识的 session id 并落映射，plan 与随后的
        # 第一条普通消息必须落在同一个 Agent 上。
        from uuid import uuid4

        dsh_sid = f"session-{uuid4()}"
        remember_dsh_session(sid, dsh_sid)
    return await kernel.set_plan_mode(active, session_id=dsh_sid)


def _remember_active_turn(chat_session_id: str, kernel, signature: str) -> None:
    sid = str(chat_session_id or "").strip()
    if not sid:
        return
    _ACTIVE_TURNS[sid] = {"kernel": kernel, "signature": str(signature or "")}


def _forget_active_turn(chat_session_id: str, kernel) -> None:
    sid = str(chat_session_id or "").strip()
    entry = _ACTIVE_TURNS.get(sid)
    if entry and entry.get("kernel") is kernel:
        _ACTIVE_TURNS.pop(sid, None)


def _resident_cand_key(cand: dict | None) -> tuple[str, str]:
    cand = cand or {}
    return (str(cand.get("provider") or ""), str(cand.get("modelId") or ""))


def _resident_cand_label(cand: dict | None) -> str:
    provider, model = _resident_cand_key(cand)
    return f"{provider or '?'}/{model or '?'}"


def resident_pin(signature: str) -> dict | None:
    """该签名当前的模型钉死记录（诊断/验收用；None = 没有进程模型记录）。

    key_fp 必须一并返回：流式入口靠它与当前配置指纹比对发现「界面换了
    key」，此前漏带导致比对恒为 None、换 key 检测是死代码（残留第 5 项）。
    """
    pin = _RESIDENT_PINS.get(signature)
    if not pin:
        return None
    return {
        "cand": dict(pin["cand"]),
        "selected": tuple(pin["selected"]),
        "key_fp": str(pin.get("key_fp") or ""),
    }


def _config_key_fingerprint(provider: str) -> str:
    """配置里该 provider 当前 key 的指纹（sha256 前 12 位；无 key 返回空）。

    常驻内核的凭据来自启动时 launch env 不可变快照，界面改 key 后旧进程
    仍用旧 key；靠指纹比对发现变更并重建。指纹不含明文，可进日志。"""
    import hashlib

    wanted = str(provider or "").strip().lower()
    if not wanted or wanted in NO_KEY_PROVIDERS:
        return ""
    try:
        # 与 _inject_provider_key 同源读配置，避免两条路径口径不一致
        cfg = json.loads(_model_config_path().read_text(encoding="utf-8"))
        _project_provider_keys(cfg)
        models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
        matched = [m for m in models if str(m.get("provider") or "").strip().lower() == wanted]
        matched.sort(key=lambda m: (0 if m.get("enabled", True) else 1))
        for model in matched:
            plain, _why = _read_model_key(model)
            if plain:
                return hashlib.sha256(plain.encode("utf-8")).hexdigest()[:12]
    except Exception:  # noqa: BLE001 - 指纹失败不许反噬主链路
        return ""
    return ""


def _pin_resident(signature: str, cand: dict, *, selected: dict | None) -> None:
    """记住「这个签名对应的进程现在服务哪条模型」（与用户当初选的是哪条分开记）。"""
    _RESIDENT_PINS[signature] = {
        "cand": dict(cand or {}),
        "selected": _resident_cand_key(selected if selected is not None else cand),
        "key_fp": _config_key_fingerprint(str((cand or {}).get("provider") or "")),
    }


async def _forget_resident(signature: str, *, reason: str) -> bool:
    """记录作废：停掉那个进程并清记录（跨供应商换模型 / 配置删掉时用）。"""
    from app.core import dsh_resident

    pin = _RESIDENT_PINS.pop(signature, None)
    if pin is not None:
        logger.info(
            "[dsh] 常驻内核模型钉死作废（%s）：之前服务 %s",
            reason,
            _resident_cand_label(pin.get("cand")),
        )
    return await dsh_resident.stop_kernel(signature, reason=reason)


async def _forget_resident_if_key_changed(signature: str, provider: str) -> bool:
    """配置 key 指纹与钉死时不一致 ⇒ 作废常驻内核并返回 True。

    常驻凭据是启动时 launch env 快照，界面换 key 后旧进程仍握旧 key；
    指纹任一侧为空（无 key / 本地端点 / 读不到配置）都不作废——拿不到
    证据时不许把好进程踢掉。
    """
    pin = resident_pin(signature)
    if not pin:
        return False
    current_fp = _config_key_fingerprint(provider)
    pinned_fp = str(pin.get("key_fp") or "")
    if current_fp and pinned_fp and current_fp != pinned_fp:
        logger.info(
            "[dsh] 配置 key 已变更（指纹 %s→%s），常驻内核作废重建",
            pinned_fp,
            current_fp,
        )
        await _forget_resident(signature, reason="config_key_changed")
        return True
    return False


def _resident_provider(cand: dict | None) -> str:
    return str((cand or {}).get("provider") or "").strip().lower()


# ---- T-454 · 选中的模型坏了要能自己逃（常驻内核下） -------------------------
# 病史（2026-11-04 真机）：activeModelId 指到 agnes-2.5-flash，一次问答
# status=nonzero_exit reason="error"、0 个 content 帧，界面只剩「AI 服务暂时不可用」；
# 把选中模型改成 nvidia/nemotron 立刻正常。根因有两层，两层都在本段治：
#   1. 内核把病灶写成一句 "error"（429/实名认证的证据只在 stderr 里），
#      classify_dsh_failure 认不出来 ⇒ 落到 other（不重试）⇒ 一条都不往下试；
#   2. 即便往下试，进程是**钉死**在坏模型上的（T-433）：光 continue 会把下一条候选
#      继续喂给同一个进程，而受管路由段里只登记着坏模型那家供应商。
# 因此：认不出来也要换（resident_error），换的时候跨供应商必须重建进程。
RESIDENT_ERROR_KIND = "resident_error"
ALL_MODELS_FAILED_KIND = "all_models_failed"
MODEL_SWITCH_PHASE = "model_switching"
MODEL_SWITCHED_PHASE = "model_switched"
# 自动逃到别的模型之后，坏模型在本会话内不再排第一（进程重启即清零，不落盘）
ESCAPE_COOLDOWN_S = 1800.0


def resident_failure_kind(
    status: str, *, reason: str = "", stderr_tail: str = "", text: str = ""
) -> tuple[bool, str]:
    """常驻内核这一轮的失败值不值得换下一条（返回 (retryable, kind)）。

    与 classify_dsh_failure 同一张表，只补一条**常驻专属**的归口：内核这一轮零输出、
    却只把原因写成 "error"（或什么都不写）时，spawn 路径还能靠 stderr 认成 429 / 410，
    常驻路径拿到的是 turn_end.ok=false + reason="error" —— 认不出来就落到 other，
    而 other 按纪律"不重试"，用户于是每次都撞同一条坏模型、永远出不来。

    业务拒绝 / 用户取消 / 配置错 / 空 prompt 仍然一律不换：换模型救不了它们，
    换过去只会把一次可读的失败变成几条候选的白等（T-451 的教训）。
    """
    retryable, kind = classify_dsh_failure(
        status, reason=reason, stderr_tail=stderr_tail, text=text
    )
    if retryable:
        return True, kind
    if status == STATUS_NONZERO_EXIT and kind not in (
        "business_refusal",
        "aborted",
        "empty_prompt",
        "config_error",
        "capability_gap",
        "empty_reply",
        "success",
    ):
        return True, RESIDENT_ERROR_KIND
    return False, kind


def model_switch_frame(
    *,
    from_cand: dict | None,
    to_cand: dict | None,
    attempt_index: int,
    attempts_total: int,
    reason_kind: str = "",
    rebuild: bool = False,
    elapsed_s: float = 0.0,
) -> dict:
    """T-454 · 「正在切换模型…」那一帧（中性文案；明细只进账本/日志）。

    为什么是 status 而不是 error：error 在下游是终局（前端收到就断流），
    这只是换一条再试的进度。model 名只进花括号之外的元数据，界面读的是 message。
    """
    return {
        "type": "status",
        "phase": MODEL_SWITCH_PHASE,
        "message": "正在切换模型…",
        "reason_kind": str(reason_kind or RESIDENT_ERROR_KIND),
        "attempt_index": attempt_index,
        "attempts_total": attempts_total,
        "rebuild": bool(rebuild),
        "from_model": _resident_cand_label(from_cand),
        "to_model": _resident_cand_label(to_cand),
        "elapsed_s": elapsed_s,
    }


async def _resident_prepare_switch(signature: str, target: dict) -> tuple[bool, str]:
    """换到下一条候选之前，把进程摆到能服务它的状态。返回 (是否重建了进程, 说明)。

    同供应商：受管路由段（baseURL / apiKeyEnv / models）里已经登着这一家，P-11 的每轮
    model 覆盖就够用 ⇒ **不重建**（否则每换一次模型又付 8s 挂载，正是 T-433 的病）。
    跨供应商：路由段只登记一家、挂载后再加一家没有官方入口 ⇒ **必须重建一次**，
    并在日志里写明原因（不许无声无息地换 pid）。
    """
    from app.core import dsh_resident

    pin = _RESIDENT_PINS.get(signature) or {}
    mounted = pin.get("cand") or {}
    if _resident_provider(mounted) == _resident_provider(target):
        return False, "同一供应商：进程内换模型（不重建）"
    logger.warning(
        "[dsh] 常驻内核为换模型重建：%s → %s（刚失败的那条不能再服务这一轮；"
        "受管路由段只登记一家供应商，必须重建一次）",
        _resident_cand_label(mounted),
        _resident_cand_label(target),
    )
    stopped = await _forget_resident(
        signature, reason="自动换模型：刚失败的模型换到可用候选（跨供应商，重建一次）"
    )
    if not stopped:
        logger.info("[dsh] 换模型时没有活进程可停（下一轮直接按新候选起）")
    return True, "跨供应商：重建进程"


async def _resident_plan(signature: str, candidates: list) -> tuple[list[dict], bool]:
    """这一轮按什么顺序试候选。trials[0] 是活进程这一轮该跑的模型。

    返回 (trials, reuse_first)。reuse_first=True 表示这一轮**不重建进程**。

    T-434：进程不再因"换模型"而重建。P-11 让每轮请求带 model 覆盖，内核把它写进
    该 Agent 的可变模型选择（下一次 prompt 组装时读取）——与本体 session-controller
    每轮 currentSelection() 同一套事实。于是同一进程可以连着跑不同模型。

    唯一还必须重建的情况是**换供应商**：profile 的受管路由段
    （dsh_profile.render_managed_block）只登记**一家** provider 的
    baseURL / apiKeyEnv / models，挂载后再往里加一家没有官方入口。
    这是路由段的形态限制，不是我们的实现债；重建一次并在日志里写明原因。
    """
    items = [c for c in (candidates or []) if isinstance(c, dict)]
    pin = _RESIDENT_PINS.get(signature)
    if not pin:
        return items, False
    mounted = pin.get("cand") or {}
    if _resident_cand_key(mounted) not in {_resident_cand_key(c) for c in items}:
        await _forget_resident(signature, reason="钉死的模型已不在模型配置里")
        return items, False
    head = items[0] if items else None
    if head is None:
        return [mounted], True
    if _resident_provider(head) == _resident_provider(mounted):
        # 同一供应商：进程内热切换。我们自己把冷却候选沉底也走这条路 —— 反正不换
        # 进程，T-433 修的"把沉底误当用户换模型 ⇒ 每轮重建"在这里根本不会发生。
        if _resident_cand_key(head) != _resident_cand_key(mounted):
            logger.info(
                "[dsh] 常驻内核进程内换模型：%s → %s（同一供应商，不重建进程）",
                _resident_cand_label(mounted),
                _resident_cand_label(head),
            )
        return [head] + items[1:], True

    # 供应商不同 ⇒ 只有重建进程这一条路（路由段只登记一家）。
    # 走到这里的两种情形都是**产品意图**，不是我们自己的排序结果：
    #   · 用户换了选中模型（打头的就是 selected）；
    #   · 钉死的模型被删 / 自己刚失败冷却，而首选已经是另一家。
    # 如果是我们自己把冷却中的选中模型沉底，打头的一定还是钉死的那条（同供应商），
    # 上面那条分支已经接住了。
    await _forget_resident(
        signature,
        reason="跨供应商换模型（受管路由段只登记一家供应商，必须重建一次）",
    )
    return items, False


def _resident_argv(name: str) -> tuple[list[str], str]:
    """常驻内核的启动命令行与工作目录。

    LZH 二开：不再给 CLI 传 --resident（官方参数解析不认，会把整条常驻链判死），
    改由 dsh_resident 注入 LZH_DSH_RESIDENT=1，headless 入口据此切常驻循环。
    """
    entry = _cli_entry()
    return [
        _node_bin(), str(entry), "--profile", name,
        *_assistant_overlay_args(name),
        DSH_JSON_FLAG,
    ], str(_kernel_cwd(entry))


async def _resident_kernel(
    name: str,
    env: dict[str, str],
    signature: str,
    label: str,
):
    """按签名造一个 ResidentKernel（交给 dsh_resident 缓存/重启）。"""
    from app.core import dsh_resident

    cmd, cwd = _resident_argv(name)
    return dsh_resident.ResidentKernel(key=signature, cmd=cmd, env=env, cwd=cwd, label=label)


async def prewarm_resident_kernel(
    *,
    tier: str | None = "global",
    model_id: str | None = None,
    timeout_s: float = 110.0,
) -> dict:
    """软件启动时预热常驻内核（main.py 的 startup 钩子调）。

    与首轮走同一套准备（profile 落盘 / 门禁探测 / env），成功就返回内核统计；
    失败只记中性日志（下一轮提问会自动再试，绝不影响对话本身）。
    """
    from app.core import dsh_resident

    if not dsh_resident.resident_supported():
        return {"ok": False, "reason": "常驻未启用或当前 CLI 不支持"}
    access_mode, _access_why = _access_mode_for_gate(tier, None)
    name = kernel_run_profile(None, access_mode)
    prepared, prepare_why = _prepare_tier_profile(name)
    if not prepared:
        return {"ok": False, "reason": "profile 落盘失败：" + str(prepare_why)}
    gate_profile = _gate_profile_for_tier(tier)
    gate_probe = await probe_gate_url()
    if not gate_probe.reached:
        # 启动阶段后端自己可能还没开始监听：这不算错误，交给下一轮首字时再试
        return {"ok": False, "reason": "门禁暂不可达：" + str(gate_probe.detail)}
    cfg = _read_model_config()
    candidates = order_candidates_for_attempt(
        fallback_candidates(cfg, fallback_policy(cfg), model_id=model_id)
    ) or [None]
    cand = candidates[0]
    signature = resident_signature(name, access_mode)
    routes_ok, routes_why = _sync_profile_routes(name, cand)
    if not routes_ok:
        return {"ok": False, "reason": "路由段写不出来：" + str(routes_why)}
    # T-456：会话级权限模式下挂载档取最窄（每个会话的真实档位随请求下发）
    mount_access_mode = None if resident_mode_enabled() else access_mode
    env, env_why = _build_env(
        name, gate_profile, candidate=cand, access_mode=mount_access_mode
    )
    if env is None:
        return {"ok": False, "reason": "env 构造失败：" + str(env_why)}

    async def _factory():
        # 崩了重启时按同一套准备重建（路由 + env 都对齐这条候选）：
        # 不许"重启回来换了个模型"，也不许拿父进程残留的路由凑合
        routes_ok2, routes_why2 = _sync_profile_routes(name, cand)
        if not routes_ok2:
            logger.error("[dsh] 常驻内核重建时路由段写不出来：%s", routes_why2)
            return None
        env2, env_why2 = _build_env(
            name, gate_profile, candidate=cand, access_mode=mount_access_mode
        )
        if env2 is None:
            logger.warning("[dsh] 常驻内核重建时 env 构造失败：%s", env_why2)
            return None
        return await _resident_kernel(
            name, env2, signature, label=str((cand or {}).get("modelId") or name)
        )

    dsh_resident.register_factory(signature, _factory)
    kernel = await dsh_resident.kernel_for(signature)
    if kernel is None:
        return {"ok": False, "reason": "常驻内核起不来"}
    # 模型钉死在刚挂好的这个进程上：后续轮沿用，不再每轮重新解析模型（T-433）
    _pin_resident(signature, cand or {}, selected=cand)
    logger.info(
        "[dsh] 常驻内核预热完成：pid=%s 模型钉死为 %s（后续轮沿用）",
        kernel.pid,
        _resident_cand_label(cand),
    )
    return {"ok": True, "stats": kernel.stats()}


def _resident_turn_context(
    *,
    novel_id,
    web_search,
    cand: dict | None,
    permission: dict | None = None,
    author_rules: bool = True,
    reasoning_effort: str | None = None,
    chat_session_id: str = "",
    turn_context: str = "",
) -> dict:
    """P-11 的每轮请求附加项：环境覆盖（作品 / 联网 / 作者规则）+ 这一轮的模型。

    T-434：这两件事原来是 spawn 环境变量，所以只要变了就得重建进程。现在每轮随
    请求下发，插件在每个调用点现读 process.env，pid 不动：

    · env   —— 作品作用域与联网开关，**显式覆盖或删除**（与 _build_env 同一条纪律：
      父进程/上一次的残留值不许把"这轮没绑作品"伪装成"绑的是上一本"，也不许把
      "这轮允许联网"悄悄变成"禁网"）。JSON null 在内核侧表示 delete。
    · model —— 这一轮该跑的模型。内核把它写进该 Agent 的可变模型选择，
      于是同一进程可连续跑不同模型（同供应商）。
    · permission（T-456 / P-13）—— 这一轮所属会话的沙箱档与审批策略。内核把它写成
      该 Session 自己的 sandbox/mode / approval/policy 事件，于是同一进程内不同会话
      各自生效：一个窗口 auto、另一个 read_only 同时提问都能答，谁也不会把对方踢掉。
    """
    scope = str(novel_id if novel_id is not None else "").strip()
    # P1-7：作者规则块走同一条每轮覆盖（此前只进 spawn env，常驻路径漏注入——本轮补齐）。
    # 规则与 _build_env 同源（author_rules.for_novel）；关闭 ⇒ None（内核侧 delete），
    # 「关掉的那一轮绝不带上上一轮的规则」与跨作品串台是同一条纪律。
    rules_block: str | None = None
    if author_rules and scope:
        try:
            from app.core import author_rules as _author_rules

            rules_block = _author_rules.for_novel(scope) or None
        except Exception as exc:  # noqa: BLE001 - 增强项失败不许反噬主链路
            logger.debug("[dsh] 常驻每轮作者规则生成失败（%s），本轮不注入", type(exc).__name__)
            rules_block = None
    payload: dict = {
        "env": {
            NOVEL_ID_ENV: scope or None,
            WEB_OFF_ENV: "1" if web_search is False else None,
            AUTHOR_RULES_ENV: rules_block,
            # P1-5：本轮上下文段每轮覆盖；空/超限 ⇒ None（内核侧 delete 防串轮）
            TURN_CONTEXT_ENV: (
                str(turn_context).strip()
                if str(turn_context or "").strip()
                and len(str(turn_context).strip()) <= TURN_CONTEXT_ENV_MAX_CHARS
                else None
            ),
            # 常驻进程服务多个会话：只能走每轮 env 覆盖，不能在建厂时冻结首个 sid。
            "LZH_SESSION_ID": str(chat_session_id or "").strip() or None,
        },
    }
    provider, model_id = _resident_cand_key(cand)
    if provider and model_id:
        model_payload: dict = {"provider": provider, "model": model_id}
        effort = (
            reasoning_effort
            or (cand or {}).get("reasoningEffort")
            or (cand or {}).get("reasoning_effort")
            or (cand or {}).get("defaultReasoningEffort")
            or (cand or {}).get("default_reasoning_effort")
            or os.environ.get("LZH_REASONING_EFFORT")
            or ""
        )
        norm_effort = str(effort).strip().lower()
        if norm_effort in ("off", "none"):
            # 显式下发 "off"：避免 llm-pi-ai 回落到模型默认思考档，让简单对话秒出正文
            model_payload["reasoningEffort"] = "off"
        elif norm_effort and norm_effort != "auto":
            model_payload["reasoningEffort"] = norm_effort
        payload["model"] = model_payload
    if permission:
        payload["permission"] = dict(permission)
    return payload


async def _resident_stream(
    prompt: str,
    *,
    name: str,
    gate_profile: str,
    access_mode: str,
    candidates: list,
    session_id: str,
    timeout_s: float,
    started: float,
    timings: dict,
    attempts: list,
    capabilities,
    gate_probe,
    novel_id,
    web_search,
    chat_session_id: str = "",
    author_rules: bool = True,
    reasoning_effort: str | None = None,
    turn_context: str = "",
):
    """常驻内核的一轮（normalized 事件流）。起不来就什么都不 yield ⇒ 调用方落回 spawn。

    事件契约与 spawn 路径逐字节一致（同一个 parse_dsh_event + 同一个增量拼装器）：
    thinking / content / tool_call / tool_result / status / session / final，最后 done。

    T-433/T-434：attempts 里报的模型与这一轮真正跑的永远是同一条 —— 每轮请求体
    都带着这一轮的 model（P-11），绝不出现"报 nvidia、实际跑 agnes"。
    换作品 / 换联网 / 同供应商换模型都**不重建进程**（本轮 env / model 覆盖即可）；
    只有跨供应商换模型才重建一次，原因见 _resident_plan。
    """
    from app.core import dsh_resident

    if not dsh_resident.resident_supported():
        return
    signature = resident_signature(name, access_mode)
    # T-456：会话级权限模式下，进程挂载时的沙箱只当"没下发过档的兜底"，取最窄的
    # workspace-write；每个会话的真实档位由每轮请求体里的 permission 决定。
    # 降级模式（LZH_TIER_PER_PROCESS=1）仍旧按档挂载，行为与改造前逐位一致。
    session_permission = (
        resident_session_permission(access_mode) if resident_mode_enabled() else None
    )
    mount_access_mode = None if session_permission is not None else access_mode
    selected = (candidates or [None])[0]
    trials, reuse_first = await _resident_plan(signature, candidates)
    if not trials:
        return
    if reuse_first:
        logger.info(
            "[dsh] 常驻内核复用（pid 不动）：本轮模型 %s，作品=%s，联网=%s",
            _resident_cand_label(trials[0]),
            str(novel_id if novel_id is not None else "").strip() or "-",
            "off" if web_search is False else "on",
        )

    for index, cand in enumerate(trials, start=1):
        cand_provider = (cand or {}).get("provider", "?")
        cand_model = (cand or {}).get("modelId", "?")

        # T-434：这里**不再**因为"活进程服务的模型与这一条不同"就停进程 ——
        # 每轮请求体已经带 model（见下面 per_turn），同供应商换模型是热切换。

        async def _factory(_name=name, _cand=cand, _sig=signature):
            """重建/崩溃重启时按钉死的候选重新对齐路由与 env：不许"换个模型回来"。"""
            routes_ok2, routes_why2 = _sync_profile_routes(_name, _cand)
            if not routes_ok2:
                logger.error("[dsh] 常驻内核重建时路由段写不出来：%s", routes_why2)
                return None
            env2, env_why2 = _build_env(
                _name,
                gate_profile,
                candidate=_cand,
                access_mode=mount_access_mode,
                novel_id=novel_id,
                web_search=web_search,
                session_id=chat_session_id,
            )
            if env2 is None:
                logger.warning("[dsh] 常驻内核重建时 env 构造失败：%s", env_why2)
                return None
            return await _resident_kernel(
                _name, env2, _sig, label=str((_cand or {}).get("modelId") or _name)
            )

        dsh_resident.register_factory(signature, _factory)
        kernel = await dsh_resident.kernel_for(signature)
        if kernel is None:
            # 起不来不是"这一轮失败"，而是"这条路暂时不行"：交给每轮 spawn，别打扰用户
            return
        # 记录这个进程这一轮服务哪条模型（热切换后就地更新）。"用户当初选中的"
        # 另记一栏，_resident_plan 用它区分"用户真换了模型"与"我们自己把冷却候选沉底"。
        _pin_resident(signature, cand or {}, selected=selected)
        per_turn = _resident_turn_context(
            novel_id=novel_id,
            web_search=web_search,
            cand=cand,
            permission=session_permission,
            author_rules=author_rules,
            reasoning_effort=reasoning_effort,
            chat_session_id=chat_session_id,
            turn_context=turn_context,
        )

        turns_before = kernel.turns
        pid_before = kernel.pid
        assembler = DshDeltaAssembler()
        # headless 无提问应答器时的兜底：按 call_id 记住 ask_user_question 的参数
        ask_call_args: dict[str, tuple[str, dict]] = {}
        ask_suppress_resident = False
        # P0-7：todo / goal / schedule 的状态投影（与 tool_call/result 同一轮流过）
        state_tracker = DshStateTracker()
        visible = 0
        first_visible_at = None
        last_visible_at = None
        seen_final = False
        turn_error: dict | None = None
        turn_failed = False
        failure_text = ""
        # T-459：这一轮被门禁拒掉的工具（判失败原因用，详见 GATE_DENIAL_MARK）
        denied_tools: list[str] = []
        turn_t0 = time.monotonic()
        _remember_active_turn(chat_session_id, kernel, signature)
        turn_settled = False
        _ask_gen = kernel.ask(
            prompt,
            session_id=session_id,
            timeout_s=timeout_s,
            per_turn=per_turn,
        )
        try:
            async for raw in _ask_gen:
                if not isinstance(raw, dict):
                    continue
                if raw.get("type") == dsh_resident.TURN_END_EVENT:
                    if raw.get("ok") is False:
                        turn_failed = True
                        failure_text = str(raw.get("reason") or "") or failure_text
                    continue
                for evt in parse_dsh_event(raw):
                    assembled = _assemble_stream_event(evt, assembler)
                    if assembled is None:
                        continue
                    if assembled.get("type") == "final":
                        seen_final = True
                        continue
                    if assembled.get("type") == "session":
                        new_sid = str(assembled.get("session_id") or "")
                        if new_sid:
                            session_id = new_sid
                            # T-456：会话台账按**内核给的** session id 记账 —— 新窗口
                            # 第一句不带 id（内核自己新建），不在这里补记的话，
                            # 「一个进程服务了几个会话」就永远只记得续接过的那些。
                            if session_permission:
                                dsh_resident.SESSION_PERMISSIONS.remember(
                                    new_sid, session_permission
                                )
                    if assembled.get("type") == "error":
                        # T-454：内核自报的 error 事件**不下发**。它在下游是终局
                        # （前端收到 error 就断流），可这一轮常常还能换下一条模型继续；
                        # 先记成这一轮的证据，等 turn_end 由下面那段决定是"换"还是"收尾"。
                        turn_error = assembled
                        failure_text = str(assembled.get("reason") or "") or failure_text
                        continue
                    if assembled.get("type") == "tool_call":
                        _raw_args = assembled.get("arguments")
                        ask_call_args[str(assembled.get("tool_call_id") or "")] = (
                            str(assembled.get("tool") or ""),
                            _raw_args if isinstance(_raw_args, dict) else {},
                        )
                    if assembled.get("type") == "tool_result":
                        _ask_info = ask_call_args.pop(
                            str(assembled.get("tool_call_id") or ""), None
                        )
                        if _ask_info is not None:
                            _ask_evt, _ask_result = _ask_user_fallback(
                                _ask_info[0],
                                _ask_info[1],
                                assembled.get("result"),
                                assembled.get("tool_call_id"),
                            )
                            if _ask_evt is not None:
                                yield _ask_evt
                                ask_suppress_resident = True
                            if _ask_result is not None:
                                assembled["result"] = _ask_result
                                assembled["status"] = "done"
                    if assembled.get("type") == "tool_result":
                        # T-459：门禁拒绝只出现在 tool_result 里。记下次数与工具名，
                        # 这一轮若以"零输出/非零退出"收尾，失败原因就说这个 ——
                        # 否则界面只能拿到一句 "error"，落到最没信息的那一格。
                        _res_text = str(assembled.get("result") or "")
                        if GATE_DENIAL_MARK in _res_text:
                            denied_tools.append(str(assembled.get("tool") or "?"))
                    if assembled.get("type") in ("thinking", "content", "tool_call"):
                        now = time.monotonic()
                        if first_visible_at is None:
                            first_visible_at = now
                            timings["t_first_token_s"] = round(now - turn_t0, 3)
                            # 只有"这一轮才挂好的进程"才把挂载耗时记进来：复用同一进程的
                            # 轮次 t_boot_s = 0（首字里没有挂载时间，验收口径）
                            fresh = turns_before == 0 or kernel.pid != pid_before
                            timings["t_boot_s"] = round(kernel.boot_s, 3) if fresh else 0.0
                        last_visible_at = now
                        visible += 1
                    if ask_suppress_resident and assembled.get("type") in ("content", "thinking"):
                        continue
                    if assembled.get("type") == "user_question":
                        # 新会话首轮前端还没有后端生成的 chat id：随事件下发，回答时原样带回
                        assembled["chat_session_id"] = chat_session_id
                    for _state_evt in state_tracker.feed(assembled):
                        yield _state_evt
                    yield assembled
            turn_settled = True
        except dsh_resident.ResidentTurnTimeout as exc:
            # 超时路径里 dsh_resident.ask 已经 stop() 了内核，不需要再 cancel。
            turn_settled = True
            failure_text = str(exc)
            logger.warning("[dsh] 常驻内核这一轮没跑完：%s", exc)
            _, refined = classify_dsh_failure(STATUS_TIMEOUT, reason=str(exc))
            _can_switch = visible == 0 and index < len(trials)
            # T-454：换得走的那条也给本会话地板（别下一轮又拿它打头）
            record_candidate_failure(
                cand,
                kind=refined,
                reason=str(exc),
                floor_s=ESCAPE_COOLDOWN_S if _can_switch else 0.0,
            )
            if visible == 0:
                # 还没吐任何可见事件 ⇒ 这一条候选当作不可用，换下一条（用户看不到重复内容）
                if _can_switch:
                    # T-451：这一条超时了、还会换下一条 ⇒ 立刻出一帧（别静默到全部试完）
                    yield failure_frame(
                        STATUS_TIMEOUT,
                        "常驻内核这一轮没有收尾（" + str(exc) + "）",
                        kind=refined,
                        interim=True,
                        attempt_index=index,
                        attempts_total=len(trials),
                        elapsed_s=round(time.monotonic() - started, 3),
                    )
                    # T-454：光 continue 会把下一条候选继续喂给同一个（钉死着坏模型的）进程
                    _next = trials[index]
                    _rebuilt, _why = await _resident_prepare_switch(signature, _next)
                    logger.warning(
                        "[dsh] 正在切换模型（这一轮超时）：%s → %s（%s；第 %d/%d 条）",
                        _resident_cand_label(cand),
                        _resident_cand_label(_next),
                        _why,
                        index + 1,
                        len(trials),
                    )
                    yield model_switch_frame(
                        from_cand=cand,
                        to_cand=_next,
                        attempt_index=index,
                        attempts_total=len(trials),
                        reason_kind=refined,
                        rebuild=_rebuilt,
                        elapsed_s=round(time.monotonic() - started, 3),
                    )
                continue
            yield failure_frame(
                STATUS_TIMEOUT,
                "常驻内核这一轮没有收尾（" + str(exc) + "）",
                kind=refined,
                capabilities=capabilities,
                gate_url=gate_probe.url,
                gate_reached=gate_probe.reached,
                elapsed_s=round(time.monotonic() - started, 3),
            )
            return
        finally:
            # P0-6：客户端断开/停止时，生成器会在 async for 里被 close；
            # 这一轮还没 settled ⇒ 向内核发 cancel，真停止 token 消耗。
            _forget_active_turn(chat_session_id, kernel)
            if not turn_settled:
                try:
                    await kernel.cancel(reason="client_abort")
                except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
                    logger.warning("[dsh] 客户端断开后 cancel 写入失败：%s", type(exc).__name__)
            # 显式关闭内层 ask 生成器：async for 提前退出不会自动 aclose（PEP 525），
            # 若留到 GC 才收，它会一直握着常驻内核轮次锁 → 后面每一轮都卡在锁上零事件。
            _ask_aclose = getattr(_ask_gen, "aclose", None)
            if _ask_aclose is not None:
                try:
                    await _ask_aclose()
                except (RuntimeError, GeneratorExit) as _close_err:
                    logger.debug("[dsh] 关闭本轮 ask 生成器：%s", type(_close_err).__name__)
                except Exception as _close_err:
                    logger.debug("[dsh] 关闭本轮 ask 生成器异常：%s", type(_close_err).__name__)

        elapsed = round(time.monotonic() - turn_t0, 3)
        timings["t_total_s"] = round(time.monotonic() - started, 3)
        timings["t_attempt_s"] = elapsed
        if first_visible_at is not None and last_visible_at is not None:
            timings["t_gen_s"] = round(last_visible_at - first_visible_at, 3)
            timings["t_tail_s"] = round(time.monotonic() - last_visible_at, 3)
        ok = (not turn_failed) and turn_error is None and (visible > 0 or seen_final)
        reason_text = ""
        if not ok:
            reason_text = (
                failure_text
                or str((turn_error or {}).get("reason") or "")
                or "常驻内核这一轮没有任何可见输出"
            )
        # T-459：内核自报的 reason 常常只有一句 "error"（现场证据：app.log 里
        # "常驻内核这一轮零输出：kind=other error" 连续 6 次）。这时门禁拒绝就是唯一
        # 可信的线索 —— 工具没执行，模型当然也交不出东西。把它写成原因与归口，
        # 界面才可能说出「这一步没能执行：没有通过检查」而不是「未产生回复」。
        if not ok and denied_tools:
            reason_text = "有 %d 次工具调用没有通过检查（%s）" % (
                len(denied_tools),
                "、".join(sorted(set(denied_tools))[:3]),
            )
        # T-454：429 / 实名认证 / 410 这些真凭据通常只在**内核 stderr** 里，
        # 这一轮的 reason 往往只有一句 "error"（现场证据：agnes 就是这种）。
        # 不给分类表看 stderr，就永远认不出「这条模型不行」，也就永远换不走。
        _stderr_evidence = " ".join(kernel.stderr_tail()[-4:])
        if ok:
            _retryable, _refined = False, "resident"
        else:
            _retryable, _refined = resident_failure_kind(
                STATUS_NONZERO_EXIT, reason=reason_text, stderr_tail=_stderr_evidence
            )
            if denied_tools:
                # T-459：门禁拒绝换模型救不了 —— 别让回退链把剩下的候选白跑一遍，
                # 也别让它被归成"模型不行"（那会把用户引到模型设置这个错地方）。
                _retryable, _refined = False, FAILURE_KIND_TOOL_DENIED
        # 已经吐过字 ⇒ 一律当终局（半截回答来自 A、后半段来自 B 是谎言），retryable 记 False
        _can_switch = bool(_retryable) and visible == 0 and index < len(trials)
        attempts.append(
            DshAttempt(
                index=index,
                provider=cand_provider,
                model_id=cand_model,
                base_url=(cand or {}).get("baseUrl", ""),
                source=(cand or {}).get("source", ""),
                status=STATUS_OK if ok else STATUS_NONZERO_EXIT,
                kind=_refined,
                reason=_one_line("常驻内核成功" if ok else reason_text),
                elapsed_s=elapsed,
                retryable=_can_switch,
            )
        )
        if not ok:
            if visible > 0:
                # 已经吐过字：不换候选（半截回答来自 A、后半段来自 B 是谎言）
                yield failure_frame(
                    STATUS_NONZERO_EXIT,
                    reason_text or "常驻内核这一轮失败",
                    kind=_refined,
                    capabilities=capabilities,
                    gate_url=gate_probe.url,
                    gate_reached=gate_probe.reached,
                    elapsed_s=round(time.monotonic() - started, 3),
                )
                return
            # 一个可见事件都没有：这条模型这次不行 ⇒ 记失败冷却（下一轮别再拿它打头），
            # 同轮换下一条候选；钉死会在下一轮被 _resident_plan 按冷却结果作废。
            # T-454：能换走的那条给本会话地板（ESCAPE_COOLDOWN_S）—— 否则 429 冷却只有
            # 两分钟，下一轮又拿它打头，用户看到的是「每两分钟卡一次」。
            _ttl = record_candidate_failure(
                cand,
                kind=_refined,
                reason=reason_text,
                floor_s=ESCAPE_COOLDOWN_S if _can_switch else 0.0,
            )
            _stderr_log = _one_line(_redact_env(_stderr_evidence, os.environ), 240) if _stderr_evidence else ""
            logger.warning(
                "[dsh] 常驻内核这一轮零输出（%s/%s）：kind=%s 冷却=%.0fs %s%s",
                cand_provider,
                cand_model,
                _refined,
                _ttl,
                _one_line(reason_text, 160),
                f" | stderr={_stderr_log}" if _stderr_log else "",
            )
            # T-451：换模型救不回来的失败（配置错 / 被拒 / 取消 / 空回复）立刻收尾，
            # 不再把剩下候选一条条跑过去 —— 那正是「首帧后 30~70 秒零字节」的来源。
            if not _retryable:
                yield failure_frame(
                    STATUS_NONZERO_EXIT,
                    reason_text or "常驻内核这一轮失败",
                    kind=_refined,
                    capabilities=capabilities,
                    gate_url=gate_probe.url,
                    gate_reached=gate_probe.reached,
                    elapsed_s=round(time.monotonic() - started, 3),
                )
                return
            if _can_switch:
                # 还会换下一条 ⇒ 先把这次失败立刻告诉界面（中性原因 + 下一步），别让用户干等
                yield failure_frame(
                    STATUS_NONZERO_EXIT,
                    reason_text or "常驻内核这一轮失败",
                    kind=_refined,
                    interim=True,
                    attempt_index=index,
                    attempts_total=len(trials),
                    elapsed_s=round(time.monotonic() - started, 3),
                )
                # T-454：**这一步才是逃生**。光 continue 会把下一条候选继续喂给同一个
                # 钉死着坏模型的进程（受管路由段里只登着坏模型那家供应商），于是第二条
                # 也必然失败 —— 用户看到的就是「每次都失败，直到他自己去改模型」。
                _next = trials[index]
                _rebuilt, _why = await _resident_prepare_switch(signature, _next)
                logger.warning(
                    "[dsh] 正在切换模型：%s → %s（%s；第 %d/%d 条）",
                    _resident_cand_label(cand),
                    _resident_cand_label(_next),
                    _why,
                    index + 1,
                    len(trials),
                )
                yield model_switch_frame(
                    from_cand=cand,
                    to_cand=_next,
                    attempt_index=index,
                    attempts_total=len(trials),
                    reason_kind=_refined,
                    rebuild=_rebuilt,
                    elapsed_s=round(time.monotonic() - started, 3),
                )
            continue

        reused_process = turns_before > 0 and kernel.pid == pid_before
        if index > 1:
            # T-454：换过模型这件事必须可见（不许悄悄换了模型）—— 成功也得留一条，
            # 且要说明"这一轮不是用户选的那条答的"，免得他以为选中的那条其实是好的。
            yield {
                "type": "status",
                "phase": MODEL_SWITCHED_PHASE,
                "message": "已换用可用的模型继续回答",
                "reason_kind": RESIDENT_ERROR_KIND,
                "attempt_index": index,
                "attempts_total": len(trials),
                "from_model": _resident_cand_label(trials[0] if trials else None),
                "to_model": _resident_cand_label(cand),
                "elapsed_s": round(time.monotonic() - started, 3),
            }
        logger.info(
            "[dsh] 常驻内核第 %d 轮成功：%s/%s 本轮 %.1fs（%s pid=%s，累计 %d 轮，挂载 %.1fs 只付过一次）",
            kernel.turns,
            cand_provider,
            cand_model,
            elapsed,
            "复用" if reused_process else "新进程",
            kernel.pid,
            kernel.turns,
            kernel.boot_s,
        )
        _pin_resident(signature, cand or {}, selected=selected)
        yield {
            "type": "done",
            "engine": ASSISTANT_ENGINE_DSH,
            "session_id": session_id,
            "elapsed_s": round(time.monotonic() - started, 3),
            "timings": timings,
            "attempts": tuple(attempts),
            "capabilities": capabilities,
            "gate_url": gate_probe.url,
            "gate_reached": gate_probe.reached,
            "resident": {**kernel.stats(), "reused": reused_process},
        }
        return

    # 走到这里 = 每一条候选都没成（含自动逃生走到底的那几条）。**必须自己出一帧终局**：
    # 什么都不 yield 会让调用方拿不到 error，界面只剩「AI 服务暂时不可用」那句没有信息
    # 的话，用户分不清是"都试过了"还是"根本没配模型"（T-454 验收 d 要的就是这句话）。
    if attempts:
        _summary = _attempts_summary(tuple(attempts))
        logger.error("[dsh] 常驻内核所有候选都未成功（%d 条）：%s", len(attempts), _summary)
        yield failure_frame(
            STATUS_ALL_MODELS_FAILED,
            f"所有可用模型都试过了，都不通（试过 {len(attempts)} 条）：{_summary}",
            kind=ALL_MODELS_FAILED_KIND,
            capabilities=capabilities,
            gate_url=gate_probe.url,
            gate_reached=gate_probe.reached,
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return
    # 一条都没真正跑起来（路由段 / 环境构造失败 / 内核起不来）：**一条都不 yield**，
    # 原样落回每轮 spawn（T-430 的回退契约：常驻只是快路，不是唯一路）。

async def run_assistant_stream(
    prompt: str,
    *,
    tier: str | None = "global",
    access_mode: str | None = None,
    timeout_s: float = 110.0,
    profile: str | None = None,
    novel_id: str | int | None = None,
    session_id: str = "",
    debug_events: bool = False,
    web_search: bool | None = None,
    author_rules: bool = True,
    model_id: str | None = None,
    model_provider: str | None = None,
    chat_session_id: str = "",
    reasoning_effort: str | None = None,
    turn_context: str = "",
    override_provider: str = "",
    base_url: str = "",
    api_key: str = "",
):
    """全局助手的真流式入口：async generator，逐条 yield 归一化事件。

    事件顺序 = 内核事件顺序（思考 / 工具 / 正文穿插），首条「可见」事件（thinking /
    tool_call / content）到达即下发，**不等整轮结束**。收尾事件：
      done  （带 engine=dsh、session_id、elapsed_s、各段计数）
      error （带中性文案锚点 status/reason，不含堆栈）
    debug_events=True 时每条原始 NDJSON 额外以 dsh_raw 下发（排障通道）。

    闸门与回退链语义与非流式入口一致；差别只有一条：**已经吐出可见事件之后不再换
    候选**（换模型会让前半段来自 A、后半段来自 B，对作者是谎言），此时把失败如实
    报成 error 事件。

    access_mode（T-456）：**这一个会话**的权限档，由服务端按会话给（None ⇒ 按入口档
    现读服务端策略，即改造前的行为）。给了就一路用它：能力闸门、profile 选择、
    每轮下发内核的 permission 全部来自这一个值 —— 于是两个窗口各带各的档，
    命中同一个常驻进程，谁也不用把对方踢掉。
    """
    started = time.monotonic()
    timeout_s = _assistant_timeout(timeout_s)
    access_mode, access_mode_why = _access_mode_for_gate(tier, access_mode)
    logger.info("[dsh] 本轮权限档：%s（%s）", access_mode, access_mode_why)
    capabilities = assess_assistant_capabilities(
        tier=tier,
        profile=profile,
        access_mode=access_mode,
        resident=resident_mode_enabled(),
    )
    gap = assistant_capability_gap(capabilities)
    if gap is not None:
        failed = [c.key for c in capabilities if not c.ok]
        logger.error(
            "[dsh] 助手切内核被拒（流式）：%s 未接通（%s）；未通过项=%s",
            gap.label,
            gap.evidence,
            ",".join(failed),
        )
        yield failure_frame(
            STATUS_CAPABILITY_GAP,
            gap.label + " 未接通：" + gap.evidence,
            kind="capability_gap",
            capabilities=capabilities,
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return

    # T-456：会话级权限模式下 profile 与档位无关（工具面是进程级的）；降级模式按档取。
    name = kernel_run_profile(profile, access_mode)
    prepared, prepare_why = await asyncio.to_thread(_prepare_tier_profile, name)
    if not prepared:
        logger.error("[dsh] 按档 profile %s 落盘失败：%s", name, prepare_why)
        yield failure_frame(
            STATUS_NOT_CONFIGURED,
            "按档 profile 落盘失败：" + str(prepare_why),
            kind="config_error",
            capabilities=capabilities,
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return

    gate_probe = await probe_gate_url()
    if not gate_probe.reached:
        logger.error(
            "[dsh] 门禁不可达，拒绝启动内核（流式未 spawn）：url=%s 来源=%s 探测=%s",
            gate_probe.url or "（未确定）",
            gate_probe.source,
            gate_probe.detail,
        )
        yield failure_frame(
            STATUS_GATE_UNREACHABLE,
            (
                "门禁不可达（" + (gate_probe.url or "地址未确定") + "，来源 "
                + str(gate_probe.source) + "）：" + str(gate_probe.detail)
            ),
            kind="gate_unreachable",
            capabilities=capabilities,
            gate_url=gate_probe.url,
            gate_reached=False,
            gate_detail=gate_probe.detail,
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return

    gate_profile = _gate_profile_for_tier(tier)
    cfg = _read_model_config()
    # T-396：冷却中的候选沉底（与 run_assistant_task 同一条规则、同一份内存状态）
    # P1-4：会话级模型 —— 请求里带 model/provider 时按它选候选（不再一律用全局选中模型）。
    candidates = order_candidates_for_attempt(
        fallback_candidates(
            cfg, fallback_policy(cfg), model_id=model_id, provider=model_provider
        )
    ) or [None]
    _override_binding = _payload_override_binding(
        override_provider, model_provider, candidates
    )
    candidates = _apply_payload_base_url(
        candidates, binding=_override_binding, base_url=base_url
    )
    session_id = str(session_id or "").strip()
    if session_id and not session_id.lower().startswith("session-"):
        # 内核只认 session-* 的 id：形态不对就不传，免得必然报 does not exist
        logger.info("[dsh] 会话 id 形态不认识（%s），本轮按新会话跑", session_id[:40])
        session_id = ""

    attempts: list[DshAttempt] = []
    timings: dict[str, float] = {}
    visible_emitted = 0
    last_error: dict | None = None

    # T-430：常驻内核优先 —— 进程在软件启动时就挂好了，这一轮不再付冷启动。
    # 一条都 yield 不出来（没登记/起不来/还没就绪）⇒ 原样落回下面的每轮 spawn，
    # 行为与改造前一致（这条回退路径必须永远在，常驻只是快路，不是唯一路）。
    # P1-4：常驻内核在启动时钉死了一条模型路由；会话选的模型与它不同时，
    # 不能拿常驻进程假装跑的是另一个模型 —— 本轮改走每轮 spawn（P1-5 多内核后再优化）。
    _resident_selected = _pick_model(cfg) or {}
    _req_picked = (
        _pick_model(cfg, model_id=model_id, provider=model_provider)
        if (model_id or model_provider)
        else _resident_selected
    ) or {}
    # 兼容前端传入条目 id / modelId / name；同供应商模型可直接在常驻内核内热切，避免每轮冷启动 spawn
    _resident_same_model = (
        not model_id
        or str(_resident_selected.get("modelId") or "") == str(model_id)
        or str(_resident_selected.get("id") or "") == str(model_id)
        or (
            bool(_req_picked)
            and str(_req_picked.get("provider") or "").lower()
            == str(_resident_selected.get("provider") or "").lower()
        )
    ) and (
        not model_provider
        or str(_resident_selected.get("provider") or "").lower() == str(model_provider).lower()
    )
    # 首选未解析或已因冷却沉底时，不能等用户发现回答风格变了才知道换了模型。
    _requested_cand = _req_picked if (model_id or model_provider) else _resident_selected
    if not _req_picked and (model_id or model_provider):
        # 请求点名了 provider/model 但配置里没有：用请求值做展示标签（不带 key/baseUrl），
        # 让切换帧如实说明“你要的那条没有解析到”，而不是显示 "?/?"。
        _requested_cand = {
            "provider": str(model_provider or "").strip(),
            "modelId": str(model_id or "").strip(),
        }
    _first_cand = candidates[0] if candidates else None
    _requested_key = _candidate_key(_requested_cand) if _requested_cand else None
    _first_key = _candidate_key(_first_cand) if _first_cand else None
    if _first_cand and (
        (_requested_key is None and bool(model_id or model_provider))
        or (_requested_key is not None and _requested_key != _first_key)
    ):
        yield model_switch_frame(
            from_cand=_requested_cand,
            to_cand=_first_cand,
            attempt_index=1,
            attempts_total=len(candidates),
            reason_kind="selected_model_unavailable",
            elapsed_s=round(time.monotonic() - started, 3),
        )
    _override_key = str(api_key or "").strip()
    if _override_key or str(base_url or "").strip():
        # payload 临时 key/baseUrl：常驻内核凭据与路由是启动时快照，每轮 env
        # 覆盖改不了它 —— 本轮绕开常驻走 spawn，覆盖只进子进程 env/路由段。
        if _override_key:
            logger.info("[dsh] 本轮带 payload 临时 key %s，绕开常驻内核走 spawn", _mask(_override_key))
        _resident_same_model = False
    elif _resident_same_model:
        # 界面改了配置 key：常驻进程仍握旧 key（launch env 快照不可变），
        # 指纹不一致就作废重建，免得用户换了 key 还在被旧 key 限流。
        _sig = resident_signature(name, access_mode)
        await _forget_resident_if_key_changed(
            _sig, str((_first_cand or {}).get("provider") or "")
        )
    if _resident_same_model:
        resident_stream = _resident_stream(
            prompt,
            name=name,
            gate_profile=gate_profile,
            access_mode=access_mode,
            candidates=candidates,
            session_id=session_id,
            timeout_s=timeout_s,
            started=started,
            timings=timings,
            attempts=attempts,
            capabilities=capabilities,
            gate_probe=gate_probe,
            novel_id=novel_id,
            web_search=web_search,
            chat_session_id=chat_session_id,
            author_rules=author_rules,
            reasoning_effort=reasoning_effort,
            turn_context=turn_context,
        )
        try:
            _resident_first = await resident_stream.__anext__()
        except StopAsyncIteration:
            _resident_first = None
        except Exception as exc:  # noqa: BLE001 - 常驻是快路，任何意外都不许挡住对话
            logger.warning("[dsh] 常驻内核异常，本轮退回每轮 spawn：%s: %s", type(exc).__name__, exc)
            _resident_first = None
        if _resident_first is not None:
            yield _resident_first
            async for _resident_evt in resident_stream:
                yield _resident_evt
            return
        logger.info(
            "[dsh] 常驻内核不可用，本轮已切换至每轮 spawn（候选数=%d，首候选=%s/%s）",
            len(candidates),
            (candidates[0] or {}).get("provider", "?"),
            (candidates[0] or {}).get("modelId", "?"),
        )

    for index, cand in enumerate(candidates, start=1):
        attempt_started = time.monotonic()
        cand_provider = (cand or {}).get("provider", "?")
        cand_model = (cand or {}).get("modelId", "?")
        routes_ok, routes_why = _sync_profile_routes(name, cand)
        if not routes_ok:
            logger.error("[dsh] 候选 #%d 的路由段写不出来：%s", index, routes_why)
            attempts.append(
                DshAttempt(
                    index=index,
                    provider=cand_provider,
                    model_id=cand_model,
                    base_url=(cand or {}).get("baseUrl", ""),
                    source=(cand or {}).get("source", ""),
                    status=STATUS_NOT_CONFIGURED,
                    kind="config_error",
                    reason=_one_line(routes_why),
                    elapsed_s=0.0,
                    retryable=False,
                )
            )
            last_error = {
                "type": "error",
                "status": STATUS_NOT_CONFIGURED,
                "reason": _one_line(routes_why),
                "capabilities": capabilities,
            }
            if index < len(candidates):
                continue
            break

        env, env_why = _build_env(
            name,
            gate_profile,
            candidate=cand,
            access_mode=access_mode,
            novel_id=novel_id,
            web_search=web_search,
            author_rules=author_rules,
            reasoning_effort=reasoning_effort,
            session_id=chat_session_id,
            override_key=_override_key,
            override_provider=_override_binding,
        )
        if env is None:
            last_error = {
                "type": "error",
                "status": STATUS_NOT_CONFIGURED,
                "reason": env_why,
                "capabilities": capabilities,
            }
            break

        entry = _cli_entry()
        if not entry.is_file():
            reason = f"DSH CLI 入口不存在：{entry}"
            logger.error("[dsh] %s", reason)
            last_error = {
                "type": "error",
                "status": STATUS_SPAWN_ERROR,
                "reason": reason,
                "capabilities": capabilities,
            }
            break
        base_cmd = [
            _node_bin(), str(entry), "--profile", name,
            *_assistant_overlay_args(name),
            DSH_JSON_FLAG,
        ]
        logger.info(
            "[dsh] 启动流式 headless：profile=%s timeout=%ss session=%s（%s）",
            name,
            timeout_s,
            "续接" if session_id else "新建",
            env_why,
        )

        # 每条候选最多 spawn 两次：先带 --session-id（续接）；内核说这个 session
        # 不存在就去掉旗标重来一次（新会话，id 由内核在 session 事件里给）。
        sid_attempts = [session_id, ""] if session_id else [""]
        exit_code: int | None = None
        timed_out = False
        timed_out_capped = False
        provider_error: tuple[str, str] | None = None
        saw_visible = 0
        error_event: dict | None = None
        # T-451：spawn 失败必须自己占一个状态。原来它只写了 last_error 就 break，
        # 后面「没有任何可见事件」那条判定会把状态覆盖成 empty_reply ——
        # 界面于是说「模型没返回内容」，而真实原因是进程根本没起来。
        spawn_failed = False

        for sid in sid_attempts:
            cmd = list(base_cmd)
            if sid:
                cmd += ["--session-id", sid]
            spawn_prompt = prompt
            if os.name == "nt" and len(spawn_prompt) > 24000:
                spawn_prompt = (
                    spawn_prompt[:8000]
                    + "\n\n...[历史上下文过长已自动折叠，避免超出 Windows 32KB 命令行限制]...\n\n"
                    + spawn_prompt[-15800:]
                )
            cmd.append(spawn_prompt)
            # T-392：首字时延拆解（只打点，不改行为）。口径全部相对 spawn 那一刻：
            #   t_boot_s        spawn → 内核 session 事件（node + profile 挂载，实测约 11s）
            #   t_first_token_s spawn → 第一条可见事件（thinking/content/tool_call）
            #   t_gen_s         首条可见 → 最后一条可见（内核是 step 提交粒度，通常 0）
            #   t_tail_s        最后一条可见 → 子进程退出（收尾）
            # 进程内准备（闸门 / profile 落盘 / 门禁探测 / env 注入）另记在 t_prep_s。
            timings = {}
            spawn_at = time.monotonic()
            timings["t_prep_s"] = round(spawn_at - started, 3)
            first_visible_at: float | None = None
            last_visible_at: float | None = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(_kernel_cwd(entry)),
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    # 单条事件可能很长（工具结果）：默认 64KB 会把流直接读断
                    limit=8 * 1024 * 1024,
                    **({"creationflags": 0x08000000} if sys.platform == "win32" else {}),
                )
            except (OSError, ValueError) as exc:
                spawn_failed = True
                last_error = {
                    "type": "error",
                    "status": STATUS_SPAWN_ERROR,
                    "reason": "子进程启动失败（" + type(exc).__name__ + "）",
                    "capabilities": capabilities,
                }
                break

            call_started: dict[str, tuple[str, float, dict]] = {}
            # T-486：stderr 必须有人读。原来只接了 PIPE 却从不读，两宗病：
            #   ① 内核往 stderr 写满 64KB 管道缓冲后**阻塞在写**，表现为「跑一半不动了」；
            #   ② 非零退出时真正的报错（node 栈）随管道一起丢掉，只剩一句「退出码 1」——
            #      P1-1 / P1-6 的真模型项都因此查不动。
            stderr_tail: deque[str] = deque(maxlen=120)
            stderr_task = asyncio.ensure_future(_drain_stderr(proc, stderr_tail))
            # P0-7：每轮 spawn 也要投影 todo / goal / schedule 状态
            state_tracker = DshStateTracker()
            answer_parts: list[str] = []
            step_answer_start = 0
            last_text = ""
            saw_final = False
            # 已合成提问卡：屏蔽模型在「无应答器报错」之后继续吐的解释性正文，
            # 否则用户会同时看到卡片和一句「问题单没有送出去」，自相矛盾。
            ask_suppress = False
            # T-394：本 attempt 的增量账本（每次 spawn 重新开始，重试不串账）
            delta_asm = DshDeltaAssembler()
            # 2026-12-08：超时按「空闲」判，不按「总时长」判 —— 长工具循环只要还在
            # 出事件就不掐断；硬上限只兜「永远不收尾」（默认 30 分钟，可经
            # LZH_DSH_TURN_HARD_CAP_S 覆盖）。
            idle_s = max(1.0, timeout_s)
            cap_s = _turn_hard_cap_s()
            idle_deadline = time.monotonic() + idle_s
            hard_deadline = time.monotonic() + max(idle_s, cap_s)
            try:
                while True:
                    now_mono = time.monotonic()
                    remaining = min(idle_deadline, hard_deadline) - now_mono
                    if remaining <= 0:
                        timed_out = True
                        timed_out_capped = now_mono >= hard_deadline
                        break
                    # 收到 final 之后只再等 FINAL_GRACE_S：内核收尾（MCP 子进程退出）
                    # 实测要几十秒，干等会把 done 拖到用户以为卡死。
                    budget = min(remaining, _FINAL_GRACE_S) if saw_final else remaining
                    try:
                        raw = await asyncio.wait_for(proc.stdout.readline(), budget)
                    except asyncio.TimeoutError:
                        if not saw_final:
                            timed_out = True
                            timed_out_capped = min(idle_deadline, hard_deadline) >= hard_deadline
                        break
                    except (OSError, ValueError) as exc:
                        logger.warning("[dsh] 读事件流出错：%s", type(exc).__name__)
                        break
                    if not raw:
                        break
                    # 有事件到达 ⇒ 空闲计时重置（工具执行 / 思考期间的长静默只受硬上限约束）
                    idle_deadline = time.monotonic() + idle_s
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        if debug_events:
                            yield {"type": "dsh_raw", "event": {"raw": line[:_TOOL_RESULT_PREVIEW_LIMIT]}}
                        continue
                    # P1-8：会话账本 —— 每条内核 NDJSON **原样**投影（payload 存原文，kind 只归类），
                    # 与 DSH session log 对得上是结构性的。账本失败绝不反噬对话；chat_session_id
                    # 为空时 append 内部拒绝（无主账本查不到，等于没记）。
                    try:
                        from app.core import session_ledger as _ledger

                        _ledger.append(chat_session_id, session_id, obj)
                    except Exception as exc:  # noqa: BLE001 - 增强项失败不许反噬主链路
                        logger.debug("[dsh] 会话账本写入失败（%s），不影响对话", type(exc).__name__)
                    if debug_events:
                        yield {"type": "dsh_raw", "event": obj}
                    for parsed in parse_dsh_event(obj):
                        evt = dict(parsed)
                        et = evt.get("type")
                        if et == "session":
                            new_sid = evt.get("session_id") or ""
                            evt["restarted"] = bool(sid) and new_sid != sid
                            if new_sid:
                                session_id = new_sid
                        elif et == "tool_call":
                            _raw_args = evt.get("arguments")
                            call_started[evt.get("tool_call_id") or ""] = (
                                str(evt.get("tool") or ""),
                                time.monotonic(),
                                _raw_args if isinstance(_raw_args, dict) else {},
                            )
                        elif et == "tool_result":
                            info = call_started.pop(evt.get("tool_call_id") or "", None)
                            if info is not None:
                                evt["tool"] = info[0]
                                evt["duration_ms"] = round((time.monotonic() - info[1]) * 1000, 1)
                                # headless 无提问应答器：合成 user_question 卡片并让模型收口
                                _ask_evt, _ask_result = _ask_user_fallback(
                                    info[0], info[2], evt.get("result"), evt.get("tool_call_id")
                                )
                                if _ask_evt is not None:
                                    yield _ask_evt
                                    ask_suppress = True
                                if _ask_result is not None:
                                    evt["result"] = _ask_result
                                    evt["status"] = "done"
                        elif et == "status":
                            if evt.get("phase") == "step_start":
                                step_answer_start = len(answer_parts)
                                last_text = ""
                        elif et == "content":
                            # T-394：增量分片原样转 content；整段事件按账本判重（可能整条丢掉）
                            evt = _assemble_stream_event(evt, delta_asm)
                            if evt is not None and ask_suppress:
                                evt = None
                            elif evt is not None:
                                answer_parts.append(evt.get("content") or "")
                                last_text = evt.get("content") or ""
                        elif et == "thinking":
                            evt = _assemble_stream_event(evt, delta_asm)
                            if ask_suppress:
                                evt = None
                        elif et == "text_retract":
                            # 同一步内重试撤回：复位增量账本、回滚本步未提交正文，并透传给上层/前端回撤已渲染分片
                            _assemble_stream_event(evt, delta_asm)
                            del answer_parts[step_answer_start:]
                            last_text = answer_parts[-1] if answer_parts else ""
                            evt = {"type": "text_retract", "step": evt.get("step")}
                        elif et == "final":
                            saw_final = True
                            # final 是「最终回答」整段；只与当前步骤已流式输出比对，避免
                            # 前面工具旁白把前缀比没、整篇 final 被重复追加
                            final_text = evt.get("content") or ""
                            if ask_suppress:
                                evt = None
                            else:
                                delta = _final_delta_for_step(
                                    answer_parts, step_answer_start, final_text, last_text
                                )
                                if delta:
                                    evt = {"type": "content", "content": delta}
                                    answer_parts.append(delta)
                                    last_text = delta
                                else:
                                    evt = None
                        elif et == "error":
                            evt = {
                                "type": "error",
                                "status": "cli_error",
                                "reason": _redact_env(evt.get("reason") or "", env),
                            }
                        if not evt:
                            continue
                        if evt.get("type") == "user_question":
                            # 新会话首轮前端还没有后端生成的 chat id：随事件下发，回答时原样带回
                            evt["chat_session_id"] = chat_session_id
                        if evt.get("type") == "session" and "t_boot_s" not in timings:
                            timings["t_boot_s"] = round(time.monotonic() - spawn_at, 3)
                        if evt.get("type") in ("thinking", "content", "tool_call"):
                            saw_visible += 1
                            visible_emitted += 1
                            now_visible = time.monotonic()
                            if first_visible_at is None:
                                first_visible_at = now_visible
                                timings["t_first_token_s"] = round(now_visible - spawn_at, 3)
                            last_visible_at = now_visible
                        if evt.get("type") == "error":
                            error_event = evt
                        for _state_evt in state_tracker.feed(evt):
                            yield _state_evt
                        yield evt
            finally:
                if timed_out:
                    await _terminate(proc)
                elif proc.returncode is None:
                    _schedule_terminate(proc)
            try:
                await asyncio.wait_for(proc.wait(), 5.0)
            except (asyncio.TimeoutError, OSError) as exc:
                # 收尾等待失败不影响本轮结果（事件已经下发完），只留一条排障日志
                logger.debug("[dsh] 子进程退出等待失败：%s", type(exc).__name__)
            exit_code = proc.returncode
            try:
                await asyncio.wait_for(stderr_task, 2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
                logger.debug("[dsh] stderr 收尾等待结束：%s", type(exc).__name__)
            if exit_code not in (0, None) and stderr_tail:
                tail = " | ".join(
                    _redact_env(line, env) for line in list(stderr_tail)[-10:]
                )
                logger.warning("[dsh] 内核 stderr 尾部（退出码 %s）：%s", exit_code, tail[:2000])
                # 认出是哪一类上游错误：402/401/429/模型不存在各自的处置方式完全不同，
                # 一律压成「退出码 1 + 稍后再试」等于把可修的问题变成玄学。
                provider_error = classify_provider_error("\n".join(stderr_tail))
            elif stderr_tail:
                logger.debug("[dsh] 内核 stderr 尾部（正常退出）：%s",
                             " | ".join(list(stderr_tail)[-3:])[:600])
            timings["t_total_s"] = round(time.monotonic() - started, 3)
            timings["t_attempt_s"] = round(time.monotonic() - attempt_started, 3)
            if first_visible_at is not None and last_visible_at is not None:
                timings["t_gen_s"] = round(last_visible_at - first_visible_at, 3)
                timings["t_tail_s"] = round(time.monotonic() - last_visible_at, 3)
            if timings:
                logger.info(
                    "[dsh] 首字时延拆解：prep=%.3fs boot=%.3fs first_token=%.3fs "
                    "gen=%.3fs tail=%.3fs total=%.3fs",
                    timings.get("t_prep_s", -1.0),
                    timings.get("t_boot_s", -1.0),
                    timings.get("t_first_token_s", -1.0),
                    timings.get("t_gen_s", -1.0),
                    timings.get("t_tail_s", -1.0),
                    timings.get("t_total_s", -1.0),
                )

            # 续接失败（内核不认识这个 id）：去掉旗标重来；已经吐过可见事件就不重来
            session_missing = bool(sid) and (
                (error_event or {}).get("status") == "cli_error"
                and "does not exist" in str((error_event or {}).get("reason") or "")
            )
            if session_missing and saw_visible == 0:
                logger.warning("[dsh] 会话 %s 内核不认识，去掉 --session-id 重开新会话", str(sid)[:48])
                session_id = ""
                error_event = None
                continue
            break

        elapsed = round(time.monotonic() - attempt_started, 3)
        if timed_out:
            status, kind = STATUS_TIMEOUT, "timeout"
            if timed_out_capped:
                reason = f"达到单轮总时长上限 {int(max(idle_s, cap_s))}s，已终止子进程"
            else:
                reason = f"连续 {int(idle_s)}s 没有新事件，已终止子进程"
        elif exit_code not in (0, None) and provider_error is not None:
            # 上游模型自己报的错（额度/密钥/限流/模型不存在）：内核只是把它转成退出码 1，
            # 真正的处置办法在 stderr 里 —— 这里把它翻成人话再上抛。
            status, kind = STATUS_PROVIDER_ERROR, provider_error[0]
            reason = provider_error[1]
        elif exit_code not in (0, None):
            status, kind = STATUS_NONZERO_EXIT, "nonzero_exit"
            reason = "子进程退出码 " + str(exit_code)
        elif spawn_failed:
            status, kind = STATUS_SPAWN_ERROR, "spawn_error"
            reason = str((last_error or {}).get("reason") or "子进程启动失败")
        elif error_event is not None:
            status, kind = STATUS_NONZERO_EXIT, "cli_error"
            reason = str(error_event.get("reason") or "")
        elif saw_visible == 0:
            status, kind = STATUS_EMPTY_REPLY, "empty"
            reason = "内核没有产出任何事件"
        else:
            status, kind = STATUS_OK, "success"
            reason = "成功"
        attempts.append(
            DshAttempt(
                index=index,
                provider=cand_provider,
                model_id=cand_model,
                base_url=(cand or {}).get("baseUrl", ""),
                source=(cand or {}).get("source", ""),
                status=status,
                kind=kind,
                reason=_one_line(reason),
                elapsed_s=elapsed,
                # T-486：限流是"等一会再来"，可以换下一条候选；额度/密钥/模型不存在
                # 换候选也白搭（同一把 key / 同一份配置），直接把结论交给用户更省时间。
                retryable=kind in ("timeout", "nonzero_exit", "empty", "cli_error",
                                   "rate_limited"),
            )
        )

        if status == STATUS_OK:
            logger.info(
                "[dsh] 流式第 %d/%d 条成功：%s/%s（%.1fs）",
                index,
                len(candidates),
                cand_provider,
                cand_model,
                elapsed,
            )
            yield {
                "type": "done",
                "engine": ASSISTANT_ENGINE_DSH,
                "session_id": session_id,
                "elapsed_s": round(time.monotonic() - started, 3),
                # T-392：分段耗时（口径见 spawn 前的注释），诊断「静默期」用
                "timings": timings,
                "attempts": tuple(attempts),
                "capabilities": capabilities,
                "gate_url": gate_probe.url,
                "gate_reached": gate_probe.reached,
            }
            return

        # T-396：流式这条路径的 kind 是粗分类（timeout / nonzero_exit / cli_error），
        # 而 410 / 429 / 401 这些证据藏在 reason 里 —— 用同一张分类表再判一次再记冷却。
        # T-451：同一次判定顺带给出「换模型还有没有救」，循环据此决定要不要继续跑候选。
        _retryable, _refined_kind = failure_reason_kind(status, reason=reason)
        record_candidate_failure(cand, kind=_refined_kind, reason=reason)

        logger.warning(
            "[dsh] 流式第 %d/%d 条失败：%s/%s status=%s kind=%s 耗时=%.1fs 原因=%s",
            index,
            len(candidates),
            cand_provider,
            cand_model,
            status,
            _refined_kind,
            elapsed,
            reason,
        )
        last_error = failure_frame(
            status,
            reason,
            kind=_refined_kind,
            capabilities=capabilities,
            gate_url=gate_probe.url,
            gate_reached=gate_probe.reached,
            gate_detail=gate_probe.detail,
        )
        # 已经吐过可见事件 -> 不换候选（半截回答来自 A、后半段来自 B 是谎言）
        if visible_emitted:
            break
        # T-451：换模型救不回来的失败（配置错 / 被拒 / 取消 / 空回复）立刻收尾，
        # 不再把剩下候选一条条跑过去 —— 那正是「首帧后 30~70 秒零字节」的来源。
        if not _retryable:
            logger.info(
                "[dsh] 失败 kind=%s 换模型也救不了，本轮立刻收尾（省下 %d 条候选）",
                _refined_kind,
                max(0, len(candidates) - index),
            )
            break
        if index < len(candidates):
            # 还会换下一条 ⇒ 先把这次失败立刻告诉界面（中性原因 + 下一步），别让用户干等
            yield failure_frame(
                status,
                reason,
                kind=_refined_kind,
                interim=True,
                attempt_index=index,
                attempts_total=len(candidates),
                elapsed_s=round(time.monotonic() - started, 3),
            )
            yield model_switch_frame(
                from_cand=cand,
                to_cand=candidates[index] if index < len(candidates) else None,
                attempt_index=index,
                attempts_total=len(candidates),
                reason_kind=_refined_kind,
                elapsed_s=round(time.monotonic() - started, 3),
            )

    restore_ok, restore_why = _restore_selected_routes(name)
    if not restore_ok:
        logger.error("[dsh] 回退链收尾：还原选中模型的路由失败：%s", restore_why)
    payload = dict(last_error or {})
    payload["type"] = "error"
    payload.setdefault("status", STATUS_NOT_CONFIGURED)
    # T-451：终局帧同样带机器可判的 reason_kind 与一句可执行建议（早退分支没有就现算）
    _final_kind = str(payload.get("reason_kind") or "")
    if not _final_kind:
        _final_kind = failure_reason_kind(
            str(payload.get("status") or ""), str(payload.get("reason") or "")
        )[1]
        payload["reason_kind"] = _final_kind
    payload.setdefault("suggestion", failure_suggestion(_final_kind))
    payload["attempts"] = tuple(attempts)
    payload["timings"] = timings
    payload["elapsed_s"] = round(time.monotonic() - started, 3)
    payload["session_id"] = session_id
    yield payload


def _compute_final_delta(joined: str, final_text: str, last_text: str = "") -> str:
    """计算 final 整段事件相对于已流式下发内容 joined 的增量，杜绝长文从头重拼。"""
    if not final_text:
        return ""
    if final_text == last_text or (joined and joined.endswith(final_text)):
        return ""
    if not joined:
        return final_text
    if final_text.startswith(joined):
        return final_text[len(joined):]
    if joined.startswith(final_text):
        return ""
    limit = min(len(joined), len(final_text))
    lcp = 0
    while lcp < limit and joined[lcp] == final_text[lcp]:
        lcp += 1
    if lcp >= 20 or (lcp >= 12 and lcp * 2 >= limit):
        return final_text[lcp:]
    return final_text


def _final_delta_for_step(
    answer_parts: list[str],
    step_start: int,
    final_text: str,
    last_text: str = "",
) -> str:
    """final 只与「当前步骤」已下发的正文比对。

    多步 Agent 轮次里 answer_parts 还包含前面每次工具调用后的旁白（“已读完第一本…”
    等），拿整轮比对会让最终回答因前缀对不上而整篇重发 —— 2026-12-17 熔炉对话
    实测同一段落重复 3 次。这里只截取最后一步的正文作为比对基线。
    """
    start = step_start if 0 <= step_start <= len(answer_parts) else 0
    return _compute_final_delta("".join(answer_parts[start:]), final_text, last_text)


_ASK_USER_TOOL = "ask_user_question"
_ASK_USER_MISSING_ANSWERER_MARKS = (
    "no user-questions answerer",
    "user-questions answerer accepted",
)


def _ask_user_fallback(
    tool: str,
    arguments: dict | None,
    result_text: object,
    call_id: object,
) -> tuple[dict | None, str | None]:
    """headless 内核没有提问应答器时，把失败转成可展示的提问卡。

    当前部署的 DSH 运行时是官方一版一进程（无 P-10/P-15 常驻补丁），
    ``ask_user_question`` 会以 "no user-questions answerer accepted the request"
    立即失败，用户什么也看不到。这里做协议层兜底：

      · 用 tool_call 里的 questions 合成一条 ``user_question`` 事件（前端已有卡片）；
      · 把工具结果改成「已展示、本轮结束等用户回答」，避免模型继续长篇输出。

    返回 (合成事件或 None, 改写后的结果或 None)；非该工具/非该错误原样返回 (None, None)。
    """
    if str(tool or "") != _ASK_USER_TOOL:
        return None, None
    text = str(result_text or "")
    if not any(mark in text for mark in _ASK_USER_MISSING_ANSWERER_MARKS):
        return None, None

    questions: list[dict] = []
    if isinstance(arguments, dict):
        raw = arguments.get("questions")
        if isinstance(raw, list):
            questions = [
                q for q in raw if isinstance(q, dict) and str(q.get("question") or "").strip()
            ]
    event = (
        {
            "type": "user_question",
            "call_id": str(call_id or ""),
            "questions": questions,
        }
        if questions
        else None
    )
    fallback_result = (
        "问题已展示给用户，本轮必须立即结束并等待用户回答；"
        "不要继续输出正文、不要重复提问、不要调用其他工具。"
    )
    return event, fallback_result
