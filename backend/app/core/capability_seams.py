"""
能力接缝（对齐 Harness 的 Capability seams）

架构文档原文：
> A seam is a swappable capability with three roles: a Service Definition declaring
> the interface, a Service Provider implementing it, and a Consumer using it,
> commonly a model-facing tool. One role alone is not a seam; adding a capability
> means designing all three.
>
> Filesystem and subprocess providers share one execution world, so pointing them
> at a remote sandbox moves Bash, PTY, and LSP with them, with no provider forks.

因此本模块的三件事：
1. **三个角色**：ServiceDefinition（接口契约）/ ServiceProvider（实现）/ Consumer（调用方，
   通常是模型可见工具）。三者齐备才算一个 seam，缺角色会在 register 时拒绝。
2. **共享执行世界**：fs 与 subprocess 共用同一个 execution world；切换 world 会把
   fs / shell / sandbox 一次性整体迁移，而不是给每个 provider 各留一份 fork。
3. **显式失败**：取不到 provider 抛 MissingProviderError，不允许静默降级到本地实现。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

SANDBOX_ROOT = DATA_DIR / "sandbox"


class MissingProviderError(RuntimeError):
    """接缝缺少可用 provider。harness 要求显式失败。"""


class IncompleteSeamError(RuntimeError):
    """seam 三角色不齐。"""


@dataclass(frozen=True)
class ServiceDefinition:
    """Service Definition：声明接口契约，不含实现。"""

    name: str
    methods: Tuple[str, ...]
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "definition": self.name,
            "methods": list(self.methods),
            "description": self.description,
        }


@dataclass
class ServiceProvider:
    """Service Provider：某个执行世界下的具体实现。"""

    name: str
    definition: str
    world: str
    impl: Any
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.name,
            "definition": self.definition,
            "world": self.world,
            "description": self.description,
        }


@dataclass
class Consumer:
    """Consumer：使用接缝能力的调用方，通常是模型可见工具。"""

    name: str
    definition: str
    note: str = ""


class SeamRegistry:
    """接缝注册表：role 齐备才成 seam，provider 可按 world 整体切换。"""

    def __init__(self) -> None:
        self._definitions: Dict[str, ServiceDefinition] = {}
        self._providers: Dict[Tuple[str, str], ServiceProvider] = {}  # (world, definition) -> provider
        self._consumers: Dict[str, List[Consumer]] = {}
        self._world: str = "local"

    # ------------------------------------------------------------ 角色注册

    def define(self, definition: ServiceDefinition) -> ServiceDefinition:
        self._definitions[definition.name] = definition
        return definition

    def provide(self, provider: ServiceProvider) -> ServiceProvider:
        if provider.definition not in self._definitions:
            raise IncompleteSeamError(
                f"provider '{provider.name}' 指向未定义的接口 '{provider.definition}'，请先 define"
            )
        self._providers[(provider.world, provider.definition)] = provider
        return provider

    def consume(self, consumer: Consumer) -> Consumer:
        if consumer.definition not in self._definitions:
            raise IncompleteSeamError(
                f"consumer '{consumer.name}' 指向未定义的接口 '{consumer.definition}'，请先 define"
            )
        self._consumers.setdefault(consumer.definition, []).append(consumer)
        return consumer

    # ------------------------------------------------------------ 解析与切换

    @property
    def world(self) -> str:
        return self._world

    def set_world(self, world: str) -> str:
        """切换执行世界：所有接缝的 provider 随之整体迁移（fs + shell 一次性换掉）。"""
        available = {w for w, _ in self._providers}
        if world not in available:
            raise MissingProviderError(
                f"执行世界 '{world}' 不存在，可用: {sorted(available)}"
            )
        old = self._world
        self._world = world
        logger.info(f"[seams] execution world: {old} -> {world}")
        return world

    def get(self, definition: str) -> Any:
        """取当前世界的 provider 实现；缺失显式失败。"""
        provider = self._providers.get((self._world, definition))
        if provider is None:
            raise MissingProviderError(
                f"接缝 '{definition}' 在当前执行世界 '{self._world}' 下无 provider"
            )
        return provider.impl

    def provider_of(self, definition: str) -> ServiceProvider:
        provider = self._providers.get((self._world, definition))
        if provider is None:
            raise MissingProviderError(
                f"接缝 '{definition}' 在当前执行世界 '{self._world}' 下无 provider"
            )
        return provider

    def has_provider(self, definition: str) -> bool:
        """当前执行世界是否为该接缝提供了实现（消费者侧判定用，不做异常控制流）。"""
        return (self._world, definition) in self._providers

    def provider_for_world(self, definition: str, world: str) -> Any:
        """按显式 world 取 provider（P1-8：local 世界可显式借 sandbox 执行世界做隔离）。"""
        provider = self._providers.get((world, definition))
        if provider is None:
            raise MissingProviderError(
                f"接缝 '{definition}' 在执行世界 '{world}' 下无 provider"
            )
        return provider.impl

    def denial_for(self, definition: str, tool_name: str = "") -> str:
        """消费者侧统一判定：这个能力在当前世界能不能用？返回拒绝原因（空串=放行）。

        provider 缺失 → 显式失败；provider 声明了 deny_reason → 由它决定。
        """
        provider = self._providers.get((self._world, definition))
        if provider is None:
            return f"接缝 '{definition}' 在执行世界 '{self._world}' 下没有 provider"
        fn = getattr(provider.impl, "deny_reason", None)
        if fn is None:
            return ""
        try:
            return str(fn(tool_name) or "")
        except Exception as exc:  # provider 自省失败必须可见
            logger.error(f"[seams] provider '{provider.name}' 判定异常: {exc}")
            return f"接缝 '{definition}' 的 provider 判定异常: {exc}"

    def complete_seams(self) -> List[str]:
        """三角色齐备的接缝（definition + provider + consumer）才算完整。"""
        return sorted(
            name
            for name in self._definitions
            if any(w == self._world and d == name for w, d in self._providers)
            and self._consumers.get(name)
        )

    def incomplete(self) -> List[str]:
        return sorted(set(self._definitions) - set(self.complete_seams()))

    def report(self) -> Dict[str, Any]:
        return {
            "world": self._world,
            "available_worlds": sorted({w for w, _ in self._providers}),
            "definitions": {k: v.to_dict() for k, v in self._definitions.items()},
            "providers": [p.to_dict() for p in self._providers.values()],
            "consumers": {
                k: [c.name for c in v] for k, v in self._consumers.items()
            },
            "complete_seams": self.complete_seams(),
            "incomplete": self.incomplete(),
        }


# ---------------------------------------------------------------------------
# 内置 provider：local world 直接走本机；sandbox world 收敛到隔离根目录且禁用进程
# ---------------------------------------------------------------------------


class LocalFS:
    """本机文件系统 provider。"""

    def read_text(self, path: str, encoding: str = "utf-8") -> str:
        return Path(path).read_text(encoding=encoding)

    def write_text(self, path: str, content: str, encoding: str = "utf-8") -> str:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding=encoding)
        return str(target)

    def list_dir(self, path: str) -> List[str]:
        return sorted(p.name for p in Path(path).iterdir())

    def exists(self, path: str) -> bool:
        return Path(path).exists()


class SandboxFS:
    """隔离文件系统 provider：一切路径被收敛到 SANDBOX_ROOT 内，越界即拒绝。"""

    def _resolve(self, path: str) -> Path:
        root = SANDBOX_ROOT.resolve()
        target = (Path(path) if os.path.isabs(path) else root / path).resolve()
        if not str(target).startswith(str(root)):
            raise PermissionError(f"沙箱拒绝越界访问: {path}")
        return target

    def read_text(self, path: str, encoding: str = "utf-8") -> str:
        return self._resolve(path).read_text(encoding=encoding)

    def write_text(self, path: str, content: str, encoding: str = "utf-8") -> str:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding=encoding)
        return str(target)

    def list_dir(self, path: str) -> List[str]:
        target = self._resolve(path)
        return sorted(p.name for p in target.iterdir()) if target.is_dir() else []

    def exists(self, path: str) -> bool:
        try:
            return self._resolve(path).exists()
        except PermissionError:
            return False

    def deny_reason(self, tool_name: str = "") -> str:
        """原生 fs 工具自己读写磁盘、绕开隔离根目录，因此 sandbox 下一律拒绝。"""
        return (
            f"sandbox 世界不允许原生文件工具直连宿主机（工具 {tool_name or '-'}）；"
            "需要文件能力请让工具改走 fs 接缝 provider"
        )


# ---------------------------------------------------------------------------
# P1-8 confine 接缝：terminal 的统一执行世界
#
# 接口契约：confine(request) -> ConfineResult
#   request 携带 argv / cwd / env / timeout / policy / shell / on_chunk，
#   result 携带 returncode / stdout / stderr / 分块序列 / 是否受限 / 拒绝原因。
#
# 与旧的 terminal_execute 相比，执行细节（起进程、读流、超时回收、截断）被收敛到
# provider 里；terminal 只负责权限门、cwd 边界与结果形状。provider 可整体替换：
#   local  → 本机子进程（保持旧 terminal 行为，不做进程级隔离）
#   sandbox→ DSH Windows ACL sandbox（read-only / workspace-write）或可选远端 HTTP
# ---------------------------------------------------------------------------

CONFINE_POLICIES: Tuple[str, ...] = ("read-only", "workspace-write", "danger-full-access")
CONFINE_DEFAULT_POLICY = "workspace-write"
# ACL sandbox 只支持两种进程级模式；danger-full-access 没有对应的受限模式。
CONFINE_POLICY_TO_ACL_MODE: Dict[str, str] = {
    "read-only": "read-only",
    "workspace-write": "workspace-write",
}


def normalize_confine_policy(policy: Optional[str]) -> str:
    """规范化权限 preset；非法/空值返回空串（调用方按 fail-closed 处理）。"""
    value = (policy or "").strip().lower()
    return value if value in CONFINE_POLICIES else ""


def _elapsed_ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000, 1)


def _decode_console_bytes(raw: bytes) -> str:
    """终端字节解码：UTF-8 优先，回退 GBK，最后替换非法字节（与旧 terminal 一致）。"""
    if not raw:
        return ""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _classify_terminal_command(command: str) -> Tuple[str, str]:
    """复用 terminal_security 的风险分级；分级失败返回 UNKNOWN（read-only 会拒绝）。"""
    try:
        from app.core.terminal_security import classify_command

        level, reason = classify_command(command)
        return str(getattr(level, "value", level)), str(reason or "")
    except Exception as exc:  # 分级引擎异常必须可见，且不能当作“安全”
        logger.warning(f"[confine] 命令风险分级失败，按 UNKNOWN 处理: {exc}")
        return "UNKNOWN", f"命令风险分级失败: {exc}"


def _kill_process_tree(proc: Any) -> None:
    """超时必须回收整棵进程树，避免孤儿进程。"""
    if proc is None:
        return
    if os.name == "nt":
        try:
            subprocess.run(  # noqa: S603 - 仅终止本 provider 自己启动的进程树
                ["taskkill", "/F", "/T", "/PID", str(getattr(proc, "pid", ""))],
                capture_output=True,
                timeout=5,
                shell=False,
            )
        except Exception as exc:
            logger.warning(f"[confine] taskkill 失败，改用 proc.kill(): {exc}")
    try:
        proc.kill()
    except Exception as exc:
        logger.warning(f"[confine] 终止子进程失败: {exc}")


@dataclass(frozen=True)
class ConfineRequest:
    """一次受限命令执行请求。

    - argv：参数向量；shell=True 时 argv[0] 为完整命令行字符串。
    - on_chunk：可选同步回调 (stream_name, text)，stdout/stderr 分块到达时调用。
      只在 provider 所在线程内同步调用，不要在里面做阻塞 IO。
    """

    argv: Tuple[str, ...]
    cwd: Optional[str] = None
    env: Optional[Dict[str, str]] = None
    timeout: float = 30.0
    policy: str = CONFINE_DEFAULT_POLICY
    shell: bool = False
    label: str = ""
    on_chunk: Optional[Callable[[str, str], Any]] = field(
        default=None, compare=False, repr=False
    )

    def command_text(self) -> str:
        if not self.argv:
            return ""
        if self.shell:
            return self.argv[0] if len(self.argv) == 1 else " ".join(self.argv)
        return " ".join(self.argv)


@dataclass
class ConfineResult:
    """一次执行的世界归属与观测结果。"""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    chunks: List[Tuple[str, str]] = field(default_factory=list)
    duration_ms: float = 0.0
    provider: str = ""
    world: str = ""
    policy: str = ""
    confined: bool = False          # 是否真的在受限世界（ACL）里跑
    streaming: bool = False         # 是否投递过分块回调
    timed_out: bool = False
    truncated: bool = False
    denied: str = ""                # 非空 = 执行前被策略拒绝
    limitations: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.denied

    def to_dict(self) -> Dict[str, Any]:
        return {
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "chunks": [{"stream": s, "text": t} for s, t in self.chunks],
            "duration_ms": self.duration_ms,
            "provider": self.provider,
            "world": self.world,
            "policy": self.policy,
            "confined": self.confined,
            "streaming": self.streaming,
            "timed_out": self.timed_out,
            "truncated": self.truncated,
            "denied": self.denied,
            "limitations": list(self.limitations),
        }


class LocalConfine:
    """本机子进程 provider：保持旧 terminal 行为（无进程级隔离）。"""

    name = "local-confine"
    world = "local"
    confined = False
    supports_streaming = True

    def available(self) -> bool:
        return True

    def deny_reason(self, tool_name: str = "") -> str:
        return ""

    def capabilities(self) -> Dict[str, Any]:
        return {
            "provider": self.name,
            "world": self.world,
            "confined": self.confined,
            "supports_streaming": self.supports_streaming,
            "policies": list(CONFINE_POLICIES),
        }

    def confine(self, request: ConfineRequest) -> ConfineResult:
        started = time.monotonic()
        policy = normalize_confine_policy(request.policy)
        limitations: List[str] = []
        if not policy:
            policy = "read-only"
            limitations.append("policy 非法/缺失，按 read-only 失败关闭")

        if not request.argv:
            return ConfineResult(
                returncode=126, stderr="empty argv", denied="empty argv",
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, limitations=limitations,
            )

        if policy == "read-only":
            risk, reason = _classify_terminal_command(request.command_text())
            if risk != "SAFE_READ":
                message = f"read-only 策略拒绝执行（风险等级 {risk}）：{reason}"
                return ConfineResult(
                    returncode=126, stderr=message, denied=message,
                    duration_ms=_elapsed_ms(started), provider=self.name,
                    world=self.world, policy=policy, limitations=limitations,
                )

        cwd = request.cwd or None
        if cwd and not Path(cwd).is_dir():
            message = f"工作目录不存在或不是目录: {cwd}"
            return ConfineResult(
                returncode=126, stderr=message, denied=message,
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, limitations=limitations,
            )

        env: Optional[Dict[str, str]] = None
        if request.env:
            env = os.environ.copy()
            env.update({str(k): str(v) for k, v in request.env.items()})
            limitations.append("env 为叠加语义（继承宿主环境后覆盖指定键）")

        timeout = max(0.1, float(request.timeout or 30))
        popen_kwargs: Dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": cwd,
            "env": env,
        }
        if request.shell:
            popen_kwargs["shell"] = True
        if os.name != "nt":
            # POSIX：独立进程组，超时可整组回收
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(  # noqa: S603 - 本机受控调用，策略在上方校验
                request.command_text() if request.shell else list(request.argv),
                **popen_kwargs,
            )
        except Exception as exc:
            message = f"启动子进程失败: {exc}"
            return ConfineResult(
                returncode=127, stderr=message, denied=message,
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, limitations=limitations,
            )

        lock = threading.Lock()
        chunks: List[Tuple[str, str]] = []
        kept: Dict[str, List[str]] = {"stdout": [], "stderr": []}
        kept_len: Dict[str, int] = {"stdout": 0, "stderr": 0}
        truncation = {"hit": False}

        def _pump(stream: Any, stream_name: str) -> None:
            # read1 只返回当前可读字节，不会像 read(n) 那样等满 n 字节/EOF，
            # 这是分块回调能“实时”看到输出的前提。
            read_chunk = getattr(stream, "read1", None) or stream.read
            while True:
                try:
                    raw = read_chunk(1024)
                except Exception as exc:  # 读管道失败必须留痕，不能静默中断
                    logger.warning(f"[confine] 读取 {stream_name} 失败: {exc}")
                    break
                if not raw:
                    break
                text = _decode_console_bytes(raw)
                if not text:
                    continue
                with lock:
                    chunks.append((stream_name, text))
                    if kept_len[stream_name] < 10000:
                        kept[stream_name].append(text)
                        kept_len[stream_name] += len(text)
                    else:
                        truncation["hit"] = True
                if request.on_chunk is not None:
                    try:
                        request.on_chunk(stream_name, text)
                    except Exception as exc:  # 回调异常不能中断进程读取
                        logger.warning(f"[confine] on_chunk 回调异常: {exc}")

        readers = [
            threading.Thread(target=_pump, args=(proc.stdout, "stdout"), daemon=True),
            threading.Thread(target=_pump, args=(proc.stderr, "stderr"), daemon=True),
        ]
        for reader in readers:
            reader.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_tree(proc)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                limitations.append("子进程 kill 后 3s 内仍未退出")
            except Exception as exc:
                logger.warning(f"[confine] 回收超时子进程异常: {exc}")
        except Exception as exc:
            logger.warning(f"[confine] 等待子进程异常: {exc}")

        for reader in readers:
            reader.join(timeout=3)

        stdout_text = "".join(kept["stdout"])
        stderr_text = "".join(kept["stderr"])
        truncated = bool(truncation["hit"])
        if len(stdout_text) > 10000:
            stdout_text = stdout_text[:5000] + "\n\n...(输出已截断)...\n\n" + stdout_text[-5000:]
            truncated = True
        if timed_out:
            timeout_note = f"命令执行超时（{int(timeout)}s），已被系统强行终止并回收资源。"
            stderr_text = f"{stderr_text}\n{timeout_note}" if stderr_text else timeout_note

        return ConfineResult(
            returncode=124 if timed_out else int(proc.returncode if proc.returncode is not None else -1),
            stdout=stdout_text,
            stderr=stderr_text,
            chunks=chunks,
            duration_ms=_elapsed_ms(started),
            provider=self.name,
            world=self.world,
            policy=policy,
            confined=False,
            streaming=request.on_chunk is not None,
            timed_out=timed_out,
            truncated=truncated,
            limitations=limitations,
        )


# ---------------------------------------------------------------------------
# ACL sandbox 可用性：能真的 import 才算可用（文件存在不等于能加载）
#
# runner（dsh_acl_sandbox.mjs）加载模块的方式是 <DSH_ROOT>/node_modules/
# @deepseek-ai/dsh-sandbox-windows-acl/lib/index.js 后 await import(...)。
# 因此这里的判定必须**走同一条路**：解析到路径，再让 node 真 import 一次。
# 只看文件存在会撒谎——本机 DSH 桌面版把该包打进 resources/app.asar，
# 路径拼得出来却 import 不了（ERR_MODULE_NOT_FOUND），受限执行世界其实不存在。
# ---------------------------------------------------------------------------

ACL_MODULE_PACKAGE = "@deepseek-ai/dsh-sandbox-windows-acl"
ACL_MODULE_TAIL: Tuple[str, ...] = (
    "node_modules",
    *ACL_MODULE_PACKAGE.split("/"),
    "lib",
    "index.js",
)
# 统一口径：任何一环缺失都用同一句话说明“受限执行世界不可用”，底层噪音只作补充。
ACL_UNAVAILABLE_TEXT = "ACL sandbox 模块未安装/未解包，受限执行世界不可用"

# (node, module) -> (available, reason)。同一进程内安装状态不会变，探针结果可复用；
# key 里带模块路径，所以换路径（含测试 monkeypatch）会重新探针。
_ACL_PROBE_CACHE: Dict[Tuple[str, str], Tuple[bool, str]] = {}


def reset_acl_probe_cache() -> None:
    """清空 import 探针缓存（测试替换 DSH_ROOT 后需要重新判定）。"""
    _ACL_PROBE_CACHE.clear()


def dsh_root_from_env() -> Optional[Path]:
    """DSH 安装根：只认显式配置的 DSH_ROOT。

    不猜固定路径——猜错的路径会让“模块路径拼得出来”伪装成“模块可用”。
    仓库里没有可靠的 DSH 安装根来源（DSH_CLI_ENTRY 指向的是探测用的源码目录，
    不是安装目录），所以宁可报“未安装”，也不推导一个可能错的根。
    """
    raw = (os.environ.get("DSH_ROOT") or "").strip()
    return Path(raw) if raw else None


def resolve_acl_module_path() -> Tuple[Optional[Path], str]:
    """按 runner 相同规则定位 ACL 模块；返回 (路径, 不可用原因)。"""
    root = dsh_root_from_env()
    if root is None:
        return None, (
            f"{ACL_UNAVAILABLE_TEXT}：DSH 安装根未知（环境变量 DSH_ROOT 未设置）；"
            "DSH 桌面版把该包打进 resources/app.asar，plain node 无法从 asar 导入，"
            "需要受限执行世界时请把 DSH_ROOT 指向已解包的 DSH 安装目录"
        )
    module = root.joinpath(*ACL_MODULE_TAIL)
    if not module.is_file():
        return None, (
            f"{ACL_UNAVAILABLE_TEXT}：{module} 不存在"
            "（DSH 桌面版把该包打进 resources/app.asar，plain node 无法从 asar 导入）"
        )
    return module, ""


def _node_binary() -> str:
    return shutil.which(os.environ.get("NODE_BINARY") or "node") or ""


def probe_acl_import(node: str, module: Path, timeout: float = 15.0) -> Tuple[bool, str]:
    """让 node 真的 import 一次模块；失败即“不可用”，绝不吞异常返回 True。"""
    key = (node, str(module))
    cached = _ACL_PROBE_CACHE.get(key)
    if cached is not None:
        return cached

    script = (
        "const { pathToFileURL } = await import('node:url');"
        "await import(pathToFileURL(process.env.DSH_ACL_PROBE_MODULE).href);"
    )
    env = os.environ.copy()
    env["DSH_ACL_PROBE_MODULE"] = str(module)
    try:
        proc = subprocess.run(  # noqa: S603 - 只 import 一个已定位的本地模块，用于可用性判定
            [node, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            shell=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        result = (False, f"{ACL_UNAVAILABLE_TEXT}：import {module} 超时（{int(timeout)}s）")
        _ACL_PROBE_CACHE[key] = result
        return result
    except Exception as exc:
        result = (False, f"{ACL_UNAVAILABLE_TEXT}：import {module} 启动失败: {exc}")
        _ACL_PROBE_CACHE[key] = result
        return result

    if proc.returncode == 0:
        result = (True, "")
    else:
        lines = (proc.stderr or proc.stdout or "").splitlines()
        detail = [line.strip() for line in lines if line.strip()]
        tail = detail[-1][:300] if detail else ""
        result = (
            False,
            f"{ACL_UNAVAILABLE_TEXT}：import {module} 失败（exit={proc.returncode}）{tail}",
        )
    _ACL_PROBE_CACHE[key] = result
    return result


class SandboxConfine:
    """DSH Windows ACL sandbox provider（可选远端 HTTP）。

    复用 `dsh_acl_sandbox.mjs`：受限 token + Low integrity 下执行只读/工作区写进程。
    - read-only       → ACL read-only（进程级无写能力）
    - workspace-write → ACL workspace-write（仅 cwd 可写）
    - danger-full-access → 不支持，执行前显式拒绝（绝不静默降级到本机）

    `runner` 仅用于测试/替换执行后端：接收 ACL payload（command/args/cwd/mode/env），
    返回 {returncode, stdout, stderr}。生产默认走 node + dsh_acl_sandbox.mjs。
    """

    name = "sandbox-confine"
    world = "sandbox"
    confined = True
    supports_streaming = False
    acl_script = Path(__file__).resolve().parents[1] / "services" / "dsh_acl_sandbox.mjs"

    def __init__(self, runner: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None) -> None:
        self._runner = runner

    def _availability(self) -> Tuple[bool, str]:
        """可用性判定：node 能真的 import ACL 模块才算可用，否则连原因一起给出。

        三道门都过不去就一律 False（绝不吞异常返回 True）：
        1. node 存在；
        2. runner 脚本存在；
        3. 模块路径按 runner 相同规则解析得到，且 node 真能 import 它。
        """
        problems: List[str] = []
        node = _node_binary()
        if not node:
            problems.append(
                f"node 不可用（NODE_BINARY / PATH 里找不到 node），{ACL_UNAVAILABLE_TEXT}"
            )
        if not self.acl_script.is_file():
            problems.append(f"ACL runner 脚本缺失：{self.acl_script}")

        module, reason = resolve_acl_module_path()
        if reason:
            problems.append(reason)
        if problems or module is None:
            return False, "；".join(problems)

        ok, probe_reason = probe_acl_import(node, module)
        return (True, "") if ok else (False, probe_reason)

    def available(self) -> bool:
        """本机能否真正起受限进程：node + runner + 模块可 import（远端形态已于 T-030 D-0 下线）。"""
        return self._availability()[0]

    def unavailable_reason(self) -> str:
        """不可用的可读原因；可用时返回空串。"""
        return self._availability()[1]

    def deny_reason(self, tool_name: str = "") -> str:
        # confine provider 自身不按工具拒绝；策略在 confine() 内按 policy 显式拒绝。
        return ""

    def capabilities(self) -> Dict[str, Any]:
        """对外能力面：confined 是 provider 的声明能力，能不能用只看 available + reason。

        两者必须一起读：available=False 时 reason 说明“受限执行世界不可用”，
        调用方不许只看 confined 就宣称自己跑在受限世界里。
        """
        available, reason = self._availability()
        return {
            "provider": self.name,
            "world": self.world,
            "confined": self.confined,
            "supports_streaming": self.supports_streaming,
            "available": available,
            "reason": reason,
            "policies": list(CONFINE_POLICY_TO_ACL_MODE),
            "acl_modes": sorted(set(CONFINE_POLICY_TO_ACL_MODE.values())),
        }

    @staticmethod
    def _shell_argv(request: ConfineRequest) -> List[str]:
        """shell 命令行 → 受限世界可直接 spawn 的 argv。"""
        text = request.command_text()
        if not text:
            return []
        if request.shell:
            if os.name == "nt":
                shell = os.environ.get("COMSPEC") or shutil.which("cmd") or "cmd.exe"
                return [shell, "/c", text]
            return ["/bin/sh", "-c", text]
        return [str(part) for part in request.argv]

    def confine(self, request: ConfineRequest) -> ConfineResult:
        started = time.monotonic()
        policy = normalize_confine_policy(request.policy)
        limitations: List[str] = []
        if not policy:
            policy = "read-only"
            limitations.append("policy 非法/缺失，按 read-only 失败关闭")

        mode = CONFINE_POLICY_TO_ACL_MODE.get(policy)
        if mode is None:
            denied = (
                "sandbox/ACL provider 不支持 policy=danger-full-access："
                "ACL sandbox 只有 read-only / workspace-write 两种进程模式"
            )
            return ConfineResult(
                returncode=126, stderr=denied, denied=denied,
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, confined=True,
                limitations=limitations,
            )

        if self._runner is None:
            available, reason = self._availability()
            if not available:
                denied = f"受限执行世界不可用，已拒绝执行（不降级到本机）：{reason}"
                return ConfineResult(
                    returncode=126, stderr=denied, denied=denied,
                    duration_ms=_elapsed_ms(started), provider=self.name,
                    world=self.world, policy=policy, confined=False,
                    limitations=limitations,
                )

        argv = self._shell_argv(request)
        if not argv:
            return ConfineResult(
                returncode=126, stderr="empty argv", denied="empty argv",
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, confined=True,
                limitations=limitations,
            )

        cwd = request.cwd or os.getcwd()
        if not Path(cwd).is_dir():
            denied = f"工作目录不存在或不是目录: {cwd}"
            return ConfineResult(
                returncode=126, stderr=denied, denied=denied,
                duration_ms=_elapsed_ms(started), provider=self.name,
                world=self.world, policy=policy, confined=True,
                limitations=limitations,
            )

        if request.shell:
            limitations.append("shell 命令行经 cmd /c（或 /bin/sh -c）包一层后进入 ACL 世界")
        if request.env:
            limitations.append(
                "ACL runner 不接收显式 env 块：由 wrapper 进程环境继承（TMP/TEMP 由 runner 接管）"
            )

        timeout = max(1.0, float(request.timeout or 30))
        root = dsh_root_from_env()
        payload = {
            "command": argv[0],
            "args": argv[1:],
            "cwd": cwd,
            "mode": mode,
            "env": request.env or None,
            # 解析结果显式交给 runner：Python 与 mjs 只有一份解析逻辑，runner 不再自己猜路径。
            "dsh_root": str(root) if root is not None else None,
        }
        if self._runner is not None:
            try:
                data = self._runner(payload)
            except Exception as exc:
                data = {"returncode": 126, "stdout": "", "stderr": f"sandbox runner failed: {exc}"}
        else:
            data = self._run_acl(payload, timeout)

        return self._to_result(
            data, request, policy, limitations, _elapsed_ms(started)
        )

    # ------------------------------------------------------------ 执行后端

    def _run_acl(self, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        node = _node_binary()
        if not node or not self.acl_script.is_file():
            return {
                "returncode": 127,
                "stdout": "",
                "stderr": f"{ACL_UNAVAILABLE_TEXT}：runner 前置条件缺失（node 或 dsh_acl_sandbox.mjs）",
            }
        try:
            proc = subprocess.run(  # noqa: S603 - 子进程本身由 ACL sandbox 限制
                [node, str(self.acl_script)],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "returncode": 124, "stdout": "",
                "stderr": f"sandbox timeout {int(timeout)}s", "timed_out": True,
            }
        except Exception as exc:
            return {"returncode": 126, "stdout": "", "stderr": f"sandbox runner failed: {exc}"}
        if proc.returncode != 0:
            return {
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr or "sandbox runner failed",
            }
        try:
            return json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return {
                "returncode": 126,
                "stdout": proc.stdout,
                "stderr": proc.stderr or "sandbox runner returned invalid JSON",
            }

    def _to_result(
        self,
        data: Dict[str, Any],
        request: ConfineRequest,
        policy: str,
        limitations: List[str],
        duration_ms: float,
    ) -> ConfineResult:
        if not isinstance(data, dict):
            data = {"returncode": 126, "stdout": "", "stderr": "sandbox runner returned non-object"}
        stdout_text = str(data.get("stdout") or "")
        stderr_text = str(data.get("stderr") or "")
        timed_out = bool(data.get("timed_out"))
        chunks: List[Tuple[str, str]] = []
        for stream_name, text in (("stdout", stdout_text), ("stderr", stderr_text)):
            if not text:
                continue
            chunks.append((stream_name, text))
            if request.on_chunk is not None:
                try:
                    request.on_chunk(stream_name, text)
                except Exception as exc:  # 回调异常不能污染执行结果
                    logger.warning(f"[confine] on_chunk 回调异常: {exc}")
        if not timed_out and not data.get("streaming"):
            limitations.append("ACL/远端后端为一次性捕获，不提供逐块 stdout/stderr 事件")
        return ConfineResult(
            returncode=int(data.get("returncode", 1)),
            stdout=stdout_text,
            stderr=stderr_text,
            chunks=chunks,
            duration_ms=duration_ms,
            provider=self.name,
            world=self.world,
            policy=policy,
            confined=True,
            streaming=bool(request.on_chunk is not None),
            timed_out=timed_out,
            truncated=bool(data.get("truncated")),
            limitations=limitations,
        )


class LocalShell:
    """本机子进程 provider。"""

    def run(self, argv: List[str], timeout: int = 30) -> Dict[str, Any]:
        proc = subprocess.run(  # noqa: S603 - 本机受控调用
            argv, capture_output=True, text=True, timeout=timeout, shell=False,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }


class SandboxShell:
    """DSH Windows ACL sandbox：受限 token + Low integrity 下执行只读进程。

    兼容旧 `run(argv, timeout)` 形状；真正的执行收敛在 `SandboxConfine`（confine 接缝），
    避免同一套 ACL 启动逻辑出现两份。
    """

    def run(self, argv: List[str], timeout: int = 30) -> Dict[str, Any]:
        backend_root = str(Path(__file__).resolve().parents[2])
        result = SandboxConfine().confine(
            ConfineRequest(
                argv=tuple(str(part) for part in argv),
                cwd=backend_root,
                timeout=float(timeout),
                policy="read-only",
            )
        )
        return {
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }

    def deny_reason(self, tool_name: str = "") -> str:
        """能力级拒绝：原生工具会自己起子进程，不经过 run()，必须在执行前拦下。"""
        return (
            f"sandbox 世界只允许经 ACL sandbox 的受限只读进程（工具 {tool_name or '-'}）；"
            "原生 shell 工具仍被拒绝"
        )


class LLMSeamProvider:
    """llm 接缝 provider：把推理统一收敛到 llm_helper 的网关实现。

    注意：这里只做“转发”，不反向调用 SeamRegistry，避免 call_llm -> seam ->
    call_llm 的递归。插件替换 `llm/gateway` 服务后，llm_helper 自己会改道。
    """

    async def call(self, messages: List[Dict[str, Any]], **kwargs: Any) -> Any:
        from app.core.llm_helper import call_llm

        return await call_llm(messages, **kwargs)

    async def call_structured(self, messages: List[Dict[str, Any]], **kwargs: Any) -> Any:
        from app.core.llm_helper import call_llm_structured

        return await call_llm_structured(messages, **kwargs)


class ToolsSeamProvider:
    """tools 接缝 provider：工具执行落在注册表上。

    旧底座删除后（B7）本仓没有可改道的 tools 服务，Step 5 删掉这段探测：
    provider 的职责只剩「把 seam 调用交给注册表」，可替换性由注册表自身承担。
    """

    async def execute(self, name: str, arguments: Dict[str, Any], preview: bool = False) -> Any:
        from app.core.agent_tool_registry import AgentToolRegistry

        return await AgentToolRegistry.execute_tool(name, arguments, preview)

    def schemas(self) -> List[Dict[str, Any]]:
        from app.core.agent_tool_registry import AgentToolRegistry

        return AgentToolRegistry.get_all_tools_metadata()


def build_default_registry() -> SeamRegistry:
    """注册内置接缝的 definition + provider + consumer（三角色齐备）。"""
    reg = SeamRegistry()

    reg.define(ServiceDefinition("fs", ("read_text", "write_text", "list_dir", "exists"), "文件读写"))
    reg.define(ServiceDefinition("subprocess", ("run",), "子进程执行"))
    reg.define(
        ServiceDefinition(
            "confine",
            ("confine", "available", "capabilities"),
            "受限命令执行世界：argv/cwd/env/timeout/policy + 分块回调",
        )
    )
    reg.define(ServiceDefinition("tools", ("execute", "schemas"), "模型可见工具执行"))
    reg.define(ServiceDefinition("llm", ("call", "call_structured"), "模型推理"))

    reg.provide(ServiceProvider("local-fs", "fs", "local", LocalFS(), "本机文件系统"))
    reg.provide(ServiceProvider("local-shell", "subprocess", "local", LocalShell(), "本机子进程"))
    reg.provide(ServiceProvider("sandbox-fs", "fs", "sandbox", SandboxFS(), "根目录隔离的文件系统"))
    reg.provide(ServiceProvider("sandbox-shell", "subprocess", "sandbox", SandboxShell(), "拒绝子进程"))
    # P1-8：terminal 的执行世界。local 保持旧行为；sandbox 走 DSH ACL（或远端 HTTP）
    reg.provide(ServiceProvider("local-confine", "confine", "local", LocalConfine(), "本机子进程（不隔离）"))
    reg.provide(ServiceProvider("sandbox-confine", "confine", "sandbox", SandboxConfine(), "DSH Windows ACL / 远端 HTTP"))
    # tools 不绑定执行世界：local 与 sandbox 共用同一份“服务→注册表”解析
    reg.provide(ServiceProvider("registry-tools-local", "tools", "local", ToolsSeamProvider(), "工具服务/注册表"))
    reg.provide(ServiceProvider("registry-tools-sandbox", "tools", "sandbox", ToolsSeamProvider(), "工具服务/注册表"))
    reg.provide(ServiceProvider("gateway-llm-local", "llm", "local", LLMSeamProvider(), "llm_helper 网关"))
    reg.provide(ServiceProvider("gateway-llm-sandbox", "llm", "sandbox", LLMSeamProvider(), "llm_helper 网关"))

    reg.consume(Consumer("fs_read", "fs", "Agent 工具：读文件"))
    reg.consume(Consumer("fs_write", "fs", "Agent 工具：写文件"))
    reg.consume(Consumer("terminal_exec", "subprocess", "Agent 工具：执行命令（旧 subprocess 口径）"))
    reg.consume(Consumer("terminal_confine", "confine", "Agent 工具：terminal 经执行世界执行"))
    reg.consume(Consumer("assistant_loop", "tools", "STREAM 助手工具循环"))
    reg.consume(Consumer("creative_loop", "tools", "BLOCKING 创作工具循环"))
    reg.consume(Consumer("assistant_planner", "llm", "STREAM 规划/ReAct 推理"))
    reg.consume(Consumer("creative_engine", "llm", "BLOCKING 创作推理"))

    return reg
