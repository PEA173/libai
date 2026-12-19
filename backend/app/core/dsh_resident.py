"""T-430 · 常驻内核（一个挂载好的 headless 进程服务多轮对话）。

事实依据（T-392 实测 + P-10）：
- 每轮 spawn 的冷启动 ≈ node 0.93s + profile/插件挂载 6.2s + 模型首字；
  实测 t_boot 8.13~13.09s，且 --session-id 只复用历史、省不掉它。
- 用户要求「从打开软件那一刻内核就应该启动」⇒ 本模块让内核**起一次**：
  P-10 给 headless 加了 --resident：
    挂载完成 ⇒ stdout 吐 {"type":"resident_ready","pid":N}
    之后 stdin 一行一请求 {"task":"…","sessionId":"session-…"}（{"op":"exit"} 退出）
    每轮以 {"type":"turn_end","ok":true|false,"reason":"…"} 收尾
  事件契约与一次性模式逐字节相同（同一个 projectJsonRun 投影），只是进程不退出。

本模块只干三件事，**不**碰事件语义（那在 dsh_bridge）：
  1. 进程生命周期：启动、就绪等待、空闲退出、关闭信号收尾；
  2. 每轮一问一答：写一行、把 stdout 上的 NDJSON 原样交给调用方、turn_end 收尾；
  3. 崩了要自己回来：进程死了下一轮自动重启（并留中性日志），绝不静默挂掉。

并发口径（T-456 修订）：一个内核进程**可以服务多个会话**，但同一时刻只跑一轮
（内核内部就是单 Agent 驱动、stdout 是一份 NDJSON 投影，两轮交错会串帧），
用 asyncio.Lock 串起来：两轮并发时后来者等前者收尾，**不**换进程、**不**重付挂载。

进程身份（T-456 修订）：key 只含真正搬不动的进程属性（profile / 工作区）。
**权限档不再是身份的一部分** —— 它是会话属性，每轮随请求下发（P-13：
{"permission": {"sandbox": …, "approval": …}}，由内核写进该会话自己的
sandbox/mode / approval/policy 事件）。于是：
  · 两个窗口用不同权限档 ⇒ 同一个 pid，不再互相踢（旧实现在换签名时停掉所有别的 key）；
  · 换档 ⇒ 不再重建进程，换档后的首问不含挂载时间；
  · 会话 → 权限档的映射有界：LRU 上限 + 过期清理（见 SessionPermissions），
    跑再多会话也不会把内存吃穿；
  · 想回到旧的「按档重建进程」行为：LZH_TIER_PER_PROCESS=1（降级开关，见
    dsh_bridge.tier_per_process_enabled），那条路上本模块恢复「一个进程一份配置」。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import AsyncIterator, Awaitable, Callable, Iterable

logger = logging.getLogger(__name__)

# ---- 开关与超时（都可用环境变量覆盖，默认按"能用就别关"取值） ----
RESIDENT_ENV = "ASSISTANT_RESIDENT"
IDLE_ENV = "ASSISTANT_RESIDENT_IDLE_S"
READY_ENV = "ASSISTANT_RESIDENT_READY_S"
# T-456 降级开关：回到「权限档 = 进程身份」（换档重建进程、两档不能同时活）。
# 默认关；只在排障 / 对照验收时打开，理由与代价见 dsh_bridge.tier_per_process_enabled。
TIER_PER_PROCESS_ENV = "LZH_TIER_PER_PROCESS"
# T-456 有界：会话 → 权限档 的映射上限与过期秒数（20 个会话与 2000 个会话一样稳）
SESSION_CAP_ENV = "LZH_RESIDENT_SESSION_CAP"
SESSION_TTL_ENV = "LZH_RESIDENT_SESSION_TTL_S"
DEFAULT_SESSION_CAP = 256
DEFAULT_SESSION_TTL_S = 1800.0
# 进程上限：不同 profile / 工作区仍各要一个进程，但绝不许无限涨（LRU 回收最久没用的）
KERNEL_CAP_ENV = "LZH_RESIDENT_KERNEL_CAP"
DEFAULT_KERNEL_CAP = 4

# 空闲多长时间没有任何一轮 ⇒ 自行退出（60 分钟内保持常驻热态，避免写作间歇频繁冷启动）。
# 排障/验收可用 ASSISTANT_RESIDENT_IDLE_S 缩短（见 tests/test_t433_resident_reuse.py）。
DEFAULT_IDLE_S = 3600.0
DEFAULT_READY_S = 180.0         # 挂载等待上限（冷缓存实测 13s，留足余量）
# 单轮绝对上限（2026-12-08）：超时的第一语义是「空闲」——只要内核还在持续吐事件
# （工具循环 / 长命令 / 多步写文件），这一轮就不该被总时长掐断；老实现按总时长 240s
# 一刀切，用户实测长任务必断。这个值只兜住「永远不收尾」的病态回合。
TURN_HARD_CAP_ENV = "LZH_DSH_TURN_HARD_CAP_S"
DEFAULT_TURN_HARD_CAP_S = 1800.0
# 常驻内核对新轮的「等锁」上限（2026-12-17 现场：上一轮停在 ask_user_question 等回答，
# 用户早已离开该页面 → 该轮永远不结束并占着轮次锁，后续每轮都卡在锁上零事件）。
LOCK_WAIT_ENV = "LZH_DSH_LOCK_WAIT_S"
DEFAULT_LOCK_WAIT_S = 90.0


def lock_wait_s() -> float:
    """新轮等待上一轮释放内核轮次锁的上限（秒）；非法值回默认。"""
    raw = (os.environ.get(LOCK_WAIT_ENV) or "").strip()
    if raw:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    return DEFAULT_LOCK_WAIT_S


def turn_hard_cap_s() -> float:
    """单轮绝对上限（秒）：只防「永远不收尾」，不限制长工具循环。非法值回默认。"""
    raw = (os.environ.get(TURN_HARD_CAP_ENV) or "").strip()
    if raw:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    return DEFAULT_TURN_HARD_CAP_S
READY_EVENT = "resident_ready"
TURN_END_EVENT = "turn_end"
_STDERR_KEEP = 50               # 保留最后 50 行 stderr 供排障（任务一硬性要求）
_RESIDENT_DEGRADED = False
_RESIDENT_DEGRADED_REASON = ""
_CURRENT_ENGINE_MODE = "dsh"
_LAST_ENGINE_SWITCH: dict | None = None


def record_engine_switch(
    from_layer: str, to_layer: str, reason: str, *, waited_s: float = 0.0,
) -> dict:
    """附录 A/C：记录每次引擎层级切换（切到哪层、为什么切、已等时长），供日志与健康诊断读取。"""
    global _CURRENT_ENGINE_MODE, _LAST_ENGINE_SWITCH
    _CURRENT_ENGINE_MODE = str(to_layer or "dsh")
    rec = {
        "from_layer": str(from_layer or ""),
        "to_layer": _CURRENT_ENGINE_MODE,
        "reason": str(reason or ""),
        "waited_s": round(float(waited_s or 0.0), 2),
        "ts": time.time(),
    }
    _LAST_ENGINE_SWITCH = rec
    logger.warning(
        "[dsh-switch] 引擎层级切换：%s -> %s（原因=%s，前层已等=%.2fs）",
        rec["from_layer"], rec["to_layer"], rec["reason"], rec["waited_s"],
    )
    return rec


def current_engine_status() -> dict:
    return {
        "engine": _CURRENT_ENGINE_MODE,
        "degraded": _RESIDENT_DEGRADED,
        "degraded_reason": _RESIDENT_DEGRADED_REASON,
        "last_switch": _LAST_ENGINE_SWITCH,
    }


def mark_degraded(reason: str) -> None:
    """标记常驻内核已降级为每轮 spawn，供健康诊断与界面读取。"""
    global _RESIDENT_DEGRADED, _RESIDENT_DEGRADED_REASON
    _RESIDENT_DEGRADED = True
    _RESIDENT_DEGRADED_REASON = str(reason or "")


def clear_degraded() -> None:
    global _RESIDENT_DEGRADED, _RESIDENT_DEGRADED_REASON
    _RESIDENT_DEGRADED = False
    _RESIDENT_DEGRADED_REASON = ""


def resident_degraded_state() -> dict:
    return {
        "degraded": _RESIDENT_DEGRADED,
        "reason": _RESIDENT_DEGRADED_REASON,
    }


def _classify_boot_failure(code: int | None, stderr_lines: list[str], timed_out: bool) -> str:
    """将常驻内核启动失败归类：port_in_use / missing_dependency / gate_rejected / ready_timeout / early_exit。"""
    if timed_out:
        return "ready_timeout"
    joined = "\n".join(stderr_lines).lower()
    if any(k in joined for k in ("eaddrinuse", "address already in use", "port", "占用")):
        return "port_in_use"
    if any(k in joined for k in ("err_module_not_found", "cannot find module", "cannot find package", "enoent", "not found")):
        return "missing_dependency"
    if any(k in joined for k in ("gate_unreachable", "authorize", "401", "403", "winerror 10061")):
        return "gate_rejected"
    return "early_exit"

# ---- P1-2：profile 内容变更（MCP 段 / 路由段）后的「下一轮重建」标记 ----
# 常驻内核只在启动时读一次 profile。设置页保存/删除 MCP 后，新段必须等进程重建
# 才会生效；这里用一个进程级代际号把这个「必须重建」的事实传下去：
#   · 写配置的一方 bump_profile_generation()；
#   · 每个 ResidentKernel 在 start() 时记下当代号；
#   · ask() 在**开跑前**（已持锁、尚未写请求）发现代际不一致就 reload 一次。
# 这样既不会打断正在跑的那一轮，也不会让用户为了「刚挂上的 MCP 工具」去重启软件。
_PROFILE_GENERATION = 0


def profile_generation() -> int:
    """当前 profile 代际号（0 = 启动后从未变更过）。"""
    return _PROFILE_GENERATION


def bump_profile_generation() -> int:
    """标记「profile 内容已变更」：所有常驻内核下一轮开跑前自我重建。"""
    global _PROFILE_GENERATION
    _PROFILE_GENERATION += 1
    logger.info("[dsh] profile 代际号 → %d：常驻内核将在下一轮开跑前重建", _PROFILE_GENERATION)
    return _PROFILE_GENERATION


def residency_enabled() -> bool:
    """常驻总开关（默认开）。`ASSISTANT_RESIDENT=0` 即退回每轮 spawn。"""
    raw = str(os.environ.get(RESIDENT_ENV) or "").strip().lower()
    return raw not in ("0", "off", "false", "no")


def tier_per_process() -> bool:
    """T-456 降级开关：权限档是否仍是「进程身份」（旧行为）。默认 False。

    True ⇒ 换档就换进程、两档不能同时活（T-430~T-434 的老路，留作对照与逃生）；
    False ⇒ 权限档是会话属性，每轮随请求下发，一个进程服务任意多个会话。
    """
    raw = str(os.environ.get(TIER_PER_PROCESS_ENV) or "").strip().lower()
    return raw in ("1", "on", "true", "yes")


class SessionPermissions:
    """会话 → 本轮权限档（T-456）。**有界**：LRU 上限 + 过期清理，绝不做无限字典。

    存的是「这个会话最后一轮被下发过的权限档」，两个用途：
      1. 诊断/验收：一个进程里同时活着几个会话、各是什么档（stats() 报得出来）；
      2. 幂等：与上一轮相同的档不必重复写进请求（内核那边也不会重复追加事件）。
    过期口径与空闲回收同向：TTL 之后这条记录只是「不记得了」，权限本身仍由内核的
    会话日志承担 —— 丢了记录不会放宽任何东西，下一轮又会重新下发。
    """

    def __init__(self, cap: int, ttl_s: float) -> None:
        self._cap = max(1, int(cap))
        # 下限 1ms：默认 30min，运维/测试可以把 TTL 缩到很小来验证"过期就清"
        self._ttl = max(0.001, float(ttl_s))
        self._items: "OrderedDict[str, tuple[dict, float]]" = OrderedDict()

    def remember(self, session_id: str, permission: dict) -> None:
        key = str(session_id or "").strip()
        if not key or not permission:
            return
        self._items[key] = (dict(permission), time.monotonic())
        self._items.move_to_end(key)
        while len(self._items) > self._cap:
            self._items.popitem(last=False)

    def get(self, session_id: str) -> dict | None:
        self.purge()
        item = self._items.get(str(session_id or "").strip())
        return dict(item[0]) if item else None

    def purge(self) -> int:
        """清掉过期条目，返回清掉几条（过期=超过 TTL 没用过）。"""
        if not self._items:
            return 0
        deadline = time.monotonic() - self._ttl
        stale = [key for key, (_val, at) in self._items.items() if at < deadline]
        for key in stale:
            self._items.pop(key, None)
        return len(stale)

    def stats(self) -> dict:
        self.purge()
        return {
            "sessions": len(self._items),
            "cap": self._cap,
            "ttl_s": round(self._ttl, 1),
        }


def session_cap() -> int:
    return _int_env(SESSION_CAP_ENV, DEFAULT_SESSION_CAP)


def session_ttl_s() -> float:
    return _float_env(SESSION_TTL_ENV, DEFAULT_SESSION_TTL_S)


def kernel_cap() -> int:
    return _int_env(KERNEL_CAP_ENV, DEFAULT_KERNEL_CAP)


def idle_timeout_s() -> float:
    return _float_env(IDLE_ENV, DEFAULT_IDLE_S)


def ready_timeout_s() -> float:
    return _float_env(READY_ENV, DEFAULT_READY_S)


def _int_env(name: str, default: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(float(raw))
    except ValueError:
        return default
    return value if value > 0 else default


def _float_env(name: str, default: float) -> float:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


# 进程级唯一一份（模块级：开关与进程登记表本来也是进程级）
SESSION_PERMISSIONS = SessionPermissions(session_cap(), session_ttl_s())


def reset_session_permissions() -> None:
    """重建台账（测试与验收用：让环境变量里的上限 / TTL 立刻生效）。"""
    global SESSION_PERMISSIONS
    SESSION_PERMISSIONS = SessionPermissions(session_cap(), session_ttl_s())




class ResidentTurnTimeout(RuntimeError):
    """这一轮在超时内没有收到 turn_end（进程可能卡死）。"""


def _resident_env(base: dict | None) -> dict:
    """常驻内核的 spawn 环境：在原有 env 上加二开开关（不依赖官方 --resident 参数）。"""
    env = dict(base or {})
    env["LZH_DSH_RESIDENT"] = "1"
    return env


class ResidentKernel:
    """一个常驻内核进程。创建后必须 `await start()`，用完 `await stop()`。"""

    def __init__(
        self,
        *,
        key: str,
        cmd: list[str],
        env: dict[str, str],
        cwd: str,
        label: str = "",
    ) -> None:
        self.key = key
        self.label = label or key
        self._cmd = list(cmd)
        self._env = dict(env)
        self._cwd = cwd
        self._proc: asyncio.subprocess.Process | None = None
        self._ready = asyncio.Event()
        self._dead_event = asyncio.Event()
        self._queue: asyncio.Queue[dict] = asyncio.Queue()
        self._lock = asyncio.Lock()
        # P0-6：轮流 write 与 cancel/steer 都写同一条 stdin，必须串行，避免两行粘在一起。
        self._stdin_lock = asyncio.Lock()
        # P0-6：客户端断开后会向内核发 cancel；下一轮必须先吞掉被取消那轮的
        # 残留事件（含 turn_end），否则下一轮会把旧 turn_end 当成自己的结果。
        self._needs_drain = False
        self._reader: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._idle_task: asyncio.Task | None = None
        self._dead = True
        self._turns = 0
        self._restarts = 0
        self._pid = 0
        self._started_at = 0.0
        self._last_used = 0.0
        self._stderr_tail: list[str] = []
        self._boot_s = 0.0
        # 本进程读的是哪一代 profile：与模块级 _PROFILE_GENERATION 不一致就要重建
        self._profile_generation = 0
        # 每次 start() 递增：旧进程的读循环被 cancel 时不许把新一代标记成"死了"
        self._generation = 0
        # 轮次归属与「停在提问上」标记：新轮来抢锁时据此判断旧轮是否已被用户放弃
        self._ask_seq = 0
        self._question_turn = 0
        # 内核最近一次吐事件的时刻（stdout 读循环更新）：等锁时区分「还在动」与「真卡死」
        self._last_activity_at = time.monotonic()

    # ---------------- 只读状态 ----------------
    @property
    def pid(self) -> int:
        return self._pid

    @property
    def alive(self) -> bool:
        if self._dead or self._proc is None:
            return False
        if self._proc.returncode is not None:
            return False
        # Windows / asyncio 盲区：子进程可能在底层已被 kill，但 returncode 尚未被唤醒更新
        transport = getattr(self._proc, "_transport", None)
        if transport is not None:
            subproc = getattr(transport, "_proc", None)
            if subproc is not None and hasattr(subproc, "poll"):
                try:
                    code = subproc.poll()
                    if code is not None:
                        self._dead = True
                        return False
                except Exception as poll_exc:
                    logger.debug("[dsh] 进程探活 poll 异常：%s", poll_exc)
        return True

    async def ping(self, timeout_s: float = 3.0) -> bool:
        """轻量心跳探活：检查进程是否健康存活。如果已僵死返回 False。"""
        if not self.alive:
            return False
        return self.ready

    @property
    def ready(self) -> bool:
        return self._ready.is_set() and self.alive

    @property
    def turns(self) -> int:
        return self._turns

    @property
    def restarts(self) -> int:
        """崩过几次又自己回来（0 = 从头到尾没死过）。"""
        return self._restarts

    @property
    def boot_s(self) -> float:
        """本次启动 spawn → 内核就绪 的实测秒数（0 表示还没量到）。"""
        return self._boot_s

    @property
    def busy(self) -> bool:
        """正有一轮在跑（回收进程时必须避开它，否则打断用户正在等的那一句）。"""
        return self._lock.locked()

    @property
    def last_used(self) -> float:
        """最后一轮收尾的 monotonic 时刻（LRU 回收按它排）。"""
        return self._last_used

    def carry_restart_count(self, count: int) -> None:
        """上一代进程死过：把重启次数带到接替它的新进程上（日志/验收才看得出自愈过）。"""
        self._restarts = max(self._restarts, int(count))

    def stats(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "pid": self._pid,
            "alive": self.alive,
            "ready": self.ready,
            "turns": self._turns,
            "restarts": self._restarts,
            "boot_s": round(self._boot_s, 3),
            "idle_s": round(time.monotonic() - self._last_used, 1) if self._last_used else 0.0,
            "idle_limit_s": round(idle_timeout_s(), 1),
        }

    def stderr_tail(self) -> list[str]:
        return list(self._stderr_tail)

    # ---------------- 生命周期 ----------------
    async def start(self) -> tuple[bool, str]:
        """spawn 并等到 resident_ready。返回 (成功?, 中文原因)。"""
        if self.alive:
            return True, "已在运行"
        t0 = time.monotonic()
        import uuid as _uuid
        boot_id = _uuid.uuid4().hex[:12]
        try:
            spawn_env = _resident_env(self._env)
            self._proc = await asyncio.create_subprocess_exec(
                *self._cmd,
                cwd=self._cwd,
                env=spawn_env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=8 * 1024 * 1024,
                **({"creationflags": 0x08000000} if sys.platform == "win32" else {}),
            )
        except (OSError, ValueError) as exc:
            self._dead = True
            logger.error(
                "[dsh] 常驻内核启动失败（结构化）boot_id=%s kind=missing_dependency cmd=%s cwd=%s error=%s",
                boot_id, self._cmd[:4], self._cwd, f"{type(exc).__name__}: {exc}",
            )
            return False, "常驻内核启动失败：" + type(exc).__name__
        self._dead = False
        self._pid = int(getattr(self._proc, "pid", 0) or 0)
        self._started_at = time.monotonic()
        self._last_used = self._started_at
        self._ready = asyncio.Event()
        self._dead_event = asyncio.Event()
        self._queue = asyncio.Queue()
        self._stderr_tail = []
        self._question_turn = 0
        self._last_activity_at = time.monotonic()
        self._generation += 1
        generation = self._generation
        self._reader = asyncio.create_task(self._read_stdout(generation))
        self._stderr_task = asyncio.create_task(self._read_stderr(generation))
        ready_wait = asyncio.create_task(self._ready.wait())
        dead_wait = asyncio.create_task(self._dead_event.wait())
        try:
            done, pending = await asyncio.wait(
                [ready_wait, dead_wait],
                timeout=ready_timeout_s(),
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            if self._ready.is_set():
                pass
            elif self._dead_event.is_set() or not done:
                # 若进程已提前退出，等极短片刻让 stderr_task 刷完最后一行报错并收回 returncode
                if self._dead_event.is_set():
                    if self._stderr_task is not None:
                        try:
                            await asyncio.wait_for(asyncio.shield(self._stderr_task), timeout=0.15)
                        except Exception as exc:
                            logger.debug("[dsh] 等待 stderr 收尾异常：%s", exc)
                    if self._proc is not None and self._proc.returncode is None:
                        try:
                            await asyncio.wait_for(self._proc.wait(), timeout=0.5)
                        except Exception as exc:
                            logger.debug("[dsh] 等待退出码异常：%s", exc)
                code = self._proc.returncode if self._proc is not None else None
                waited_s = round(time.monotonic() - t0, 2)
                timed_out = not self._dead_event.is_set()
                proc_alive = self._proc is not None and self._proc.returncode is None
                failure_kind = _classify_boot_failure(code, self._stderr_tail, timed_out)
                tail = " | ".join(self._stderr_tail[-50:])
                if timed_out:
                    reason = (
                        f"常驻内核就绪超时（boot_id={boot_id} waited={waited_s}s "
                        f"alive={proc_alive} kind={failure_kind} stderr={tail or '无'}）"
                    )
                else:
                    reason = (
                        f"常驻内核启动即退出（boot_id={boot_id} code={code} "
                        f"kind={failure_kind} waited={waited_s}s）：{tail or '无 stderr 输出'}"
                    )
                logger.error(
                    "[dsh] 常驻内核启动异常（结构化）boot_id=%s kind=%s code=%s waited_s=%s alive=%s cmd=%s cwd=%s stderr_tail=%s",
                    boot_id, failure_kind, code, waited_s, proc_alive, self._cmd[:4], self._cwd, tail or "(空)",
                )
                await self.stop(reason=reason)
                return False, reason
        except Exception:
            for t in (ready_wait, dead_wait):
                if not t.done():
                    t.cancel()
            raise
        self._boot_s = round(time.monotonic() - t0, 3)
        clear_degraded()
        self._profile_generation = _PROFILE_GENERATION
        self._idle_task = asyncio.create_task(self._watch_idle(generation))
        logger.info(
            "[dsh] 常驻内核已就绪：pid=%s label=%s 挂载 %.3fs（之后每轮不再付冷启动；"
            "空闲 %.0fs 才回收）",
            self._pid,
            self.label,
            self._boot_s,
            idle_timeout_s(),
        )
        return True, "就绪"

    async def restart(self) -> tuple[bool, str]:
        """崩溃后重来：先收干净，再起。"""
        admin = self._proc
        await self.stop(kill_proc=admin is not None, reason="崩溃自愈重启")
        self._restarts += 1
        ok, why = await self.start()
        if ok:
            logger.warning("[dsh] 常驻内核已自动重启（第 %d 次）：pid=%s", self._restarts, self._pid)
        else:
            logger.error("[dsh] 常驻内核重启失败：%s", why)
        return ok, why

    async def reload(self, *, reason: str = "") -> tuple[bool, str]:
        """profile 内容变更后的重建：停旧起新，**不计入崩溃自愈次数**。

        与 restart() 的差别只在语义：这是「配置换了，按新配置起」，不是「进程崩了」。
        重建后新进程会重新读 profile（MCP 段、模型路由段都在里面），旧轮的事件队列
        随旧进程一起作废，所以必须清掉 `_needs_drain` —— 否则下一轮会去等一个
        永远不会到来的旧 turn_end。
        """
        await self.stop(reason=reason or "profile 内容变更")
        self._needs_drain = False
        ok, why = await self.start()
        if ok:
            logger.info(
                "[dsh] 常驻内核已按最新 profile 重建：pid=%s label=%s（代际 %d）",
                self._pid, self.label, self._profile_generation,
            )
        else:
            logger.error("[dsh] 常驻内核按最新 profile 重建失败：%s", why)
        return ok, why

    async def stop(self, *, kill_proc: bool = True, reason: str = "") -> None:
        """关掉进程（先发 exit 请求，再终止）。可重复调用。

        reason 只用来留痕：T-433 要求「进程为什么没了」在日志里答得出来
        （是空闲回收、是换模型重建、还是崩溃），不许无声无息地换 pid。
        """
        proc = self._proc
        was_alive = proc is not None and proc.returncode is None and not self._dead
        if was_alive and kill_proc:
            logger.info(
                "[dsh] 常驻内核停止：pid=%s label=%s（原因：%s；已服务 %d 轮）",
                self._pid,
                self.label,
                reason or "未说明",
                self._turns,
            )
        self._dead = True
        for task in (self._reader, self._stderr_task, self._idle_task):
            if task is not None:
                task.cancel()
        self._reader = self._stderr_task = self._idle_task = None
        self._ready = asyncio.Event()
        if proc is None:
            return
        if not kill_proc:
            self._proc = None
            return
        try:
            if proc.returncode is None and proc.stdin is not None:
                try:
                    proc.stdin.write((json.dumps({"op": "exit"}) + "\n").encode("utf-8"))
                    await proc.stdin.drain()
                except (OSError, ConnectionError, ValueError) as exc:
                    # 进程可能已经自己走了：这时发 exit 失败不是错误，只是没机会体面收尾
                    logger.debug("[dsh] 常驻内核 exit 请求没发出去：%s", type(exc).__name__)
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), 5.0)
                except asyncio.TimeoutError:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), 5.0)
                    except asyncio.TimeoutError:
                        proc.kill()
        except (OSError, ProcessLookupError) as exc:
            logger.debug("[dsh] 常驻内核收尾时进程已不在：%s", type(exc).__name__)
        self._proc = None

    async def _ensure_alive(self) -> tuple[bool, str]:
        """活着就复用；死过一次的走重启（计入重启次数、留中性日志），从没起过的走首启。"""
        if self.alive:
            return True, "运行中"
        if self._pid or self._turns:
            return await self.restart()
        return await self.start()

    # ---------------- 每轮 ----------------
    async def _write_line(self, payload: dict) -> None:
        """把一行请求写进常驻内核 stdin（与 cancel/steer 串行，避免粘行）。"""
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            raise ConnectionError("stdin 处于关闭状态")
        async with self._stdin_lock:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()

    async def cancel(self, *, reason: str = "user") -> bool:
        """P0-6：打断当前轮。内核 cancel 后仍会收尾 turn_end，已产出前缀保留。

        返回 True 表示 cancel 请求已写进内核；False 表示当前没有活进程。
        真正的停止由内核 Agent.cancel 负责 —— 不在这里杀进程，避免下一轮重付冷启动。
        """
        if not self.alive:
            return False
        try:
            await self._write_line({"op": "cancel", "reason": str(reason or "user")})
            self._needs_drain = True
            logger.info("[dsh] 已请求内核打断当前轮（pid=%s，原因=%s）", self._pid, reason)
            return True
        except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
            logger.warning("[dsh] 内核 cancel 写入失败：%s", type(exc).__name__)
            return False

    async def steer(self, message: str) -> bool:
        """P0-6：把一条纠偏消息塞进仍在跑的当前轮（DSH steer，不是 stop+send）。

        内核会在下一个 step 边界消费它；当前轮不中断、已生成内容不丢。
        """
        text = str(message or "").strip()
        if not text or not self.alive:
            return False
        try:
            await self._write_line({"op": "steer", "message": text})
            logger.info("[dsh] 已向内核当前轮插入纠偏消息（pid=%s，%d 字）", self._pid, len(text))
            return True
        except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
            logger.warning("[dsh] 内核 steer 写入失败：%s", type(exc).__name__)
            return False

    async def answer_question(self, call_id: str, answers: list) -> bool:
        """P0-3：回答内核挂起的 ask_user_question / plan review。"""
        cid = str(call_id or "").strip()
        if not cid or not isinstance(answers, list):
            return False
        if not self.alive:
            return False
        try:
            await self._write_line({"op": "answer", "callId": cid, "answers": answers})
            logger.info("[dsh] 已回答内核提问（pid=%s，callId=%s，%d 项）", self._pid, cid, len(answers))
            return True
        except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
            logger.warning("[dsh] 内核 answer 写入失败：%s", type(exc).__name__)
            return False

    async def set_plan_mode(self, active: bool, *, session_id: str = "") -> bool:
        """P0-3：进入/退出内核 Plan Mode（对应本体的 /plan 命令）。

        session_id 用于「还没有活跃轮次」时先领养/创建该会话的 Agent ——
        plan-mode 是会话属性，必须先有 Agent 才能写 pending intent。
        """
        if not self.alive:
            return False
        payload: dict = {"op": "plan", "active": bool(active)}
        sid = str(session_id or "").strip()
        if sid:
            payload["sessionId"] = sid
        try:
            await self._write_line(payload)
            logger.info("[dsh] 已请求内核 Plan Mode=%s（pid=%s，session=%s）", bool(active), self._pid, sid or "-")
            return True
        except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
            logger.warning("[dsh] 内核 plan 写入失败：%s", type(exc).__name__)
            return False

    async def _drain_stale_after_cancel(self, timeout_s: float = 6.0) -> bool:
        """吞掉被取消那一轮的残留事件，直到它自己的 turn_end。

        为什么必须做：客户端断开后 `ask` 生成器被 close，但内核还在收尾；
        它的 content/turn_end 会继续堆在 `_queue`。下一轮如果直接 write，
        会先读到旧 turn_end，表现为“刚开轮就 aborted / 零输出”。
        """
        deadline = time.monotonic() + max(0.5, timeout_s)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                item = await asyncio.wait_for(self._queue.get(), remaining)
            except asyncio.TimeoutError:
                return False
            if item.get("type") == TURN_END_EVENT:
                return True

    @asynccontextmanager
    async def _turn_lock(self):
        """轮次锁：拿锁前先处理「上一轮停在提问上没人答」与「上一轮长时间无事件」两种占锁。"""
        await self._acquire_turn_lock()
        try:
            yield
        finally:
            self._last_used = time.monotonic()
            self._lock.release()

    async def _acquire_turn_lock(self) -> None:
        """拿轮次锁（有界等待）。

        2026-12-17 故障：上一轮停在 ask_user_question 等回答（无超时），用户离开后该轮永远
        占着锁；后续每轮卡在 `async with self._lock` 上零事件零日志，界面只显示「模型还在响应」。
        规则：
        - 旧轮停在「等用户回答」⇒ 新消息意味着用户已放弃旧提问：自动 cancel 旧轮，给它 8s 收尾；
        - 等满 lock_wait_s 且内核静默 ≥ min(lock_wait_s, 60s) ⇒ 视为卡死，重启内核后重来；
        - 重启后 10s 仍拿不到锁 ⇒ 抛 ResidentTurnTimeout 交给上层换候选/报错，不再无声挂着。
        """
        if not self._lock.locked():
            await self._lock.acquire()
            return
        logger.warning(
            "[dsh] 常驻内核正忙，本轮排队等上一轮结束（pid=%s，等待上限 %.0fs）",
            self._pid,
            lock_wait_s(),
        )
        preempted = False
        restarted = False
        started_wait = time.monotonic()
        hard_deadline = started_wait + max(5.0, lock_wait_s())
        while True:
            try:
                await asyncio.wait_for(self._lock.acquire(), timeout=0.25)
            except asyncio.TimeoutError:
                # 0.25s 轮询未拿到锁：正常等待路径，下面继续检查抢占与重启条件
                now = time.monotonic()
            else:
                if preempted:
                    # 旧轮已由本轮打断并自行收尾（turn_end 被它消费掉），残留队列是干净的
                    self._needs_drain = False
                return
            if self._question_turn and not preempted:
                preempted = True
                logger.warning(
                    "[dsh] 上一轮停在等待用户回答（pid=%s，已无人应答）⇒ 视为被新消息取代，自动打断旧轮",
                    self._pid,
                )
                self._question_turn = 0
                await self.cancel(reason="stale_question")
                hard_deadline = min(hard_deadline, now + 8.0)
                continue
            if restarted:
                if now >= hard_deadline:
                    raise ResidentTurnTimeout("常驻内核上一轮占用未释放（重启后仍拿不到轮次锁）")
                continue
            quiet_s = now - self._last_activity_at
            if preempted:
                should_restart = now >= hard_deadline
            else:
                should_restart = now >= hard_deadline and quiet_s >= min(lock_wait_s(), 60.0)
            if should_restart:
                restarted = True
                hard_deadline = now + 10.0
                logger.warning(
                    "[dsh] 上一轮静默 %.0fs 仍占着内核（pid=%s）⇒ 重启常驻内核后重试",
                    quiet_s,
                    self._pid,
                )
                re_ok, re_why = await self.restart()
                self._needs_drain = False
                if not re_ok:
                    raise ResidentTurnTimeout("上一轮占用常驻内核，自动重启失败：" + re_why)

    async def ask(
        self,
        task: str,
        *,
        session_id: str = "",
        timeout_s: float = 120.0,
        per_turn: dict | None = None,
    ) -> AsyncIterator[dict]:
        """跑一轮：写一行请求，逐条交回内核的 NDJSON 对象，直到 turn_end。

        进程在写之前就死了 ⇒ 自动重启一次再重试（此时还没吐出任何事件，
        调用方可以安全地退回每轮 spawn 而不会重复内容）。

        per_turn（P-11 / T-434 / T-456）：这一轮**额外**的请求字段，原样并进请求体。
        内核认其中三个（见 dsh/patches/P-11、P-13）：
          · env        —— {变量名: 字符串|null}，null 表示删掉；每轮开跑前生效；
          · model      —— {provider, model, reasoningEffort?}，只影响这一轮及其后各轮
            （写进该 Agent 的可变模型选择）；
          · permission —— {sandbox, approval}，写进**这个会话自己**的
            sandbox/mode / approval/policy 事件（T-456：权限档是会话属性）。
        三者都**不是**进程属性，因此换作品/换联网/换模型/换权限档都不需要新进程。
        """
        ok, why = await self._ensure_alive()
        if not ok:
            raise ResidentTurnTimeout(why)
        self._ask_seq += 1
        my_seq = self._ask_seq
        async with self._turn_lock():
            ok, why = await self._ensure_alive()
            if not ok:
                raise ResidentTurnTimeout(why)
            if self._profile_generation != _PROFILE_GENERATION:
                # P1-2：配置（MCP 段 / 模型路由段）在上一轮之后变过 ⇒ 本轮开跑前按新
                # profile 重建。检查点在锁内、写请求之前，因此绝不会打断正在跑的那一轮。
                logger.info(
                    "[dsh] profile 已变更（代际 %d → %d），本轮开跑前重建内核：旧 pid=%s",
                    self._profile_generation,
                    _PROFILE_GENERATION,
                    self._pid,
                )
                ok, why = await self.reload(reason="profile 内容变更（MCP/路由）")
                if not ok:
                    raise ResidentTurnTimeout(why)
            if self._needs_drain:
                # P0-6：上一轮被客户端取消后，先吞掉它残留的 content/turn_end；
                # 否则下一轮会读到旧 turn_end，表现为“刚开轮就 aborted”。
                self._needs_drain = False
                if not await self._drain_stale_after_cancel():
                    await self.restart()
                    ok, why = await self._ensure_alive()
                    if not ok:
                        raise ResidentTurnTimeout(why)
            payload = {"task": task}
            if session_id:
                payload["sessionId"] = session_id
            # T-456：把「这个会话的权限档」记进有界台账（诊断用；不重复下发相同档）
            permission = (per_turn or {}).get("permission")
            if session_id and isinstance(permission, dict) and permission:
                SESSION_PERMISSIONS.remember(session_id, permission)
            for key, value in (per_turn or {}).items():
                if value is not None:
                    payload[key] = value
            try:
                await self._write_line(payload)
            except (OSError, ConnectionError, ValueError, RuntimeError) as exc:
                logger.warning(
                    "[dsh] 常驻内核写请求失败 (%s)，触发自动就地自愈重启并重试...",
                    type(exc).__name__,
                )
                re_ok, re_why = await self.restart()
                if not re_ok:
                    self._dead = True
                    raise ResidentTurnTimeout(f"常驻内核写请求失败且自愈重启失败：{re_why}") from exc
                try:
                    await self._write_line(payload)
                except (OSError, ConnectionError, ValueError, RuntimeError) as exc2:
                    self._dead = True
                    raise ResidentTurnTimeout("常驻内核自愈后重试写请求仍失败：" + type(exc2).__name__) from exc2
            idle_s = max(1.0, timeout_s)
            idle_deadline = time.monotonic() + idle_s
            hard_deadline = time.monotonic() + max(idle_s, turn_hard_cap_s())
            self._turns += 1
            seen_first_event = False
            retried_after_eof = False
            # 等用户回答 ask_user_question 期间：没有事件是正常的，空闲/总时长都不许杀本轮
            awaiting_question = False
            try:
                while True:
                    if awaiting_question:
                        item = await self._queue.get()
                    else:
                        now_mono = time.monotonic()
                        remaining = min(idle_deadline, hard_deadline) - now_mono
                        if remaining <= 0:
                            # 卡死的内核不能留：杀掉，下一轮重启（否则后续每一轮都跟着卡）
                            capped = now_mono >= hard_deadline
                            await self.stop(
                                reason="达到单轮总时长上限" if capped else "这一轮超时未收尾"
                            )
                            raise ResidentTurnTimeout(
                                "常驻内核达到单轮总时长上限" if capped else "常驻内核超时未收尾"
                            )
                        try:
                            item = await asyncio.wait_for(self._queue.get(), remaining)
                        except asyncio.TimeoutError:
                            # 谁先到期就是谁：硬上限比空闲窗口更早 ⇒ 记成「达到单轮总时长上限」
                            capped = hard_deadline <= idle_deadline
                            await self.stop(
                                reason="达到单轮总时长上限" if capped else "这一轮超时未收尾"
                            )
                            raise ResidentTurnTimeout(
                                "常驻内核达到单轮总时长上限" if capped else "常驻内核超时未收尾"
                            )
                    if item.get("type") == "__eof__":
                        self._dead = True
                        if not seen_first_event and not retried_after_eof:
                            retried_after_eof = True
                            logger.warning("[dsh] 常驻内核在出流前异常退出，触发自动就地自愈重启...")
                            re_ok, re_why = await self.restart()
                            if re_ok and self._proc is not None and self._proc.stdin is not None:
                                proc = self._proc
                                try:
                                    proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                                    await proc.stdin.drain()
                                    idle_deadline = time.monotonic() + idle_s
                                    continue
                                except (OSError, ConnectionError, ValueError, RuntimeError) as write_err:
                                    logger.warning("[dsh] 自愈重启后重写请求失败：%s", write_err)
                        raise ResidentTurnTimeout("常驻内核进程已退出")
                    seen_first_event = True
                    # 提问挂起 ⇒ 无限等；回答送达 ⇒ 恢复空闲/总时长计时
                    if item.get("type") == "user_question":
                        awaiting_question = True
                        self._question_turn = my_seq
                        idle_deadline = float("inf")
                        hard_deadline = float("inf")
                    elif item.get("type") == "user_question_answered":
                        awaiting_question = False
                        if self._question_turn == my_seq:
                            self._question_turn = 0
                        idle_deadline = time.monotonic() + idle_s
                        hard_deadline = time.monotonic() + max(idle_s, turn_hard_cap_s())
                    # 空闲语义：只要还在吐事件（思考 / 工具 / 正文），计时就重置，
                    # 长工具循环不会被「总时长」误杀；只有真正长时间没动静才算卡死。
                    if not awaiting_question:
                        idle_deadline = time.monotonic() + idle_s
                    yield item
                    if item.get("type") == TURN_END_EVENT:
                        break
            finally:
                self._last_used = time.monotonic()
                if self._question_turn == my_seq:
                    self._question_turn = 0

    # ---------------- 内部任务 ----------------
    async def _read_stdout(self, generation: int) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        stream = proc.stdout
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    logger.debug("[dsh] 常驻内核吐了非 JSON 行：%s", line[:200])
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") == READY_EVENT:
                    self._pid = int(obj.get("pid") or self._pid or 0)
                    self._ready.set()
                    continue
                self._last_activity_at = time.monotonic()
                self._queue.put_nowait(obj)
        except (asyncio.CancelledError, OSError, ValueError) as exc:
            logger.debug("[dsh] 常驻内核 stdout 读循环结束：%s", type(exc).__name__)
        finally:
            if generation != self._generation:
                return
            self._dead = True
            self._ready.clear()
            self._dead_event.set()
            self._queue.put_nowait({"type": "__eof__"})
            code = proc.returncode
            tail = " | ".join(self._stderr_tail[-8:])
            if code is not None and code != 0:
                logger.warning("[dsh] 常驻内核退出码=%s（下一轮自动重启）；stderr=%s", code, tail or "(空)")
            elif tail:
                logger.info("[dsh] 常驻内核结束（code=%s）；stderr=%s", code, tail)

    async def _read_stderr(self, generation: int) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    return
                text = raw.decode("utf-8", "replace").rstrip()
                if not text or generation != self._generation:
                    continue
                self._stderr_tail.append(text[:400])
                del self._stderr_tail[:-_STDERR_KEEP]
                if not self._ready.is_set():
                    logger.info("[dsh] 常驻内核启动 stderr：%s", text[:300])
                else:
                    logger.debug("[dsh] 常驻内核 stderr：%s", text[:200])
        except (asyncio.CancelledError, OSError, ValueError):
            return

    async def _watch_idle(self, generation: int) -> None:
        limit = idle_timeout_s()
        try:
            while True:
                await asyncio.sleep(min(60.0, max(5.0, limit / 4)))
                if generation != self._generation:
                    return
                if not self.alive or self._lock.locked():
                    continue
                if time.monotonic() - self._last_used >= limit:
                    logger.info(
                        "[dsh] 常驻内核空闲 %.0fs 回收：pid=%s（下次提问自动重启，不算故障）",
                        limit,
                        self._pid,
                    )
                    await self.stop(reason="空闲回收")
                    return
        except asyncio.CancelledError:
            return


# ---------------- 进程管理（按签名缓存一个） ----------------

_FACTORIES: dict[str, Callable[[], Awaitable[ResidentKernel]]] = {}
_KERNELS: dict[str, ResidentKernel] = {}
_FAILED_START_UNTIL: dict[str, float] = {}
# 官方 npm CLI 没有 --resident：这是 CLI 全局能力缺失而非某个 profile 的临时故障。
# 进程内永久记住，直到重启或显式调用 reset_resident_support()。
_RESIDENT_UNSUPPORTED = False
_MANAGER_LOCK = asyncio.Lock()


def reset_resident_support() -> None:
    """清除“CLI 不支持 --resident”的进程级标记（测试/更换 CLI 后使用）。"""
    global _RESIDENT_UNSUPPORTED
    _RESIDENT_UNSUPPORTED = False
    _FAILED_START_UNTIL.clear()


def resident_supported() -> bool:
    """开关允许且尚未证实当前 CLI 缺少 --resident。"""
    return residency_enabled() and not _RESIDENT_UNSUPPORTED


def mark_resident_unsupported() -> None:
    global _RESIDENT_UNSUPPORTED
    _RESIDENT_UNSUPPORTED = True
    _FAILED_START_UNTIL.clear()
    logger.warning("[dsh] 已确认当前 CLI 不支持 --resident，后续零探测走每轮 spawn")


def _registry() -> tuple[dict[str, Callable[[], Awaitable[ResidentKernel]]], dict[str, ResidentKernel]]:
    return _FACTORIES, _KERNELS


def register_factory(key: str, factory: Callable[[], Awaitable[ResidentKernel]]) -> None:
    """登记某个签名怎么造内核（先起的一条由 prewarm / 首轮触发）。"""
    _FACTORIES[key] = factory


async def kernel_for(key: str) -> ResidentKernel | None:
    """取（必要时启动）该签名的常驻内核；签名没登记 ⇒ None。

    T-433：签名只含「轮与轮之间不变」的进程属性（profile / 权限档 / 工作区 /
    作品作用域），模型不在其中 —— 模型由调用方钉死（见 dsh_bridge 的
    _RESIDENT_PINS），所以连续几轮命中同一个 key，日志里应当看到的是
    「复用 pid=…」，而不是每次都「已就绪 pid=…」。
    """
    factory = _FACTORIES.get(key)
    if factory is None:
        return None
    if _RESIDENT_UNSUPPORTED:
        logger.info("[dsh] 当前 CLI 不支持常驻模式，本轮直接使用每轮 spawn（key=%s）", key)
        return None
    cooldown_until = _FAILED_START_UNTIL.get(key, 0.0)
    if cooldown_until > time.monotonic():
        logger.info("[dsh] 常驻内核处于启动冷却期（剩余 %.0fs），本轮直接退回每轮 spawn", cooldown_until - time.monotonic())
        return None
    async with _MANAGER_LOCK:
        kernel = _KERNELS.get(key)
        if kernel is not None and kernel.alive:
            logger.info(
                "[dsh] 常驻内核复用：复用 pid=%s label=%s（已服务 %d 轮，挂载 %.1fs 只付过一次）",
                kernel.pid,
                kernel.label,
                kernel.turns,
                kernel.boot_s,
            )
            return kernel
        # T-456：签名 = 真正的进程属性（profile / 工作区），**不含权限档**。
        # 于是「两个窗口不同权限档」命中同一个 key、同一个 pid，不再互相踢。
        # 一个进程能服务多少会话由内核决定（它会话级持有权限），我们只管进程这一层的上限。
        if tier_per_process():
            # 降级开关（LZH_TIER_PER_PROCESS=1）：老行为，一个进程一份配置，换档就换进程。
            for stale_key, stale in list(_KERNELS.items()):
                if stale_key != key:
                    logger.info(
                        "[dsh] 常驻内核换签名（降级模式）：停掉旧进程 pid=%s（新签名 %s）",
                        stale.pid,
                        key,
                    )
                    await stale.stop(reason="签名变更（降级模式：权限档仍是进程身份）")
                    _KERNELS.pop(stale_key, None)
        elif len(_KERNELS) >= kernel_cap():
            # 不同 profile / 工作区各要一个进程，但不许无限涨：回收最久没用的那个
            # （仍在轮里的绝不动 —— 那会打断用户正在等的那一句）。
            idle = [
                (k, v) for k, v in _KERNELS.items()
                if k != key and v.alive and not v.busy
            ]
            idle.sort(key=lambda item: item[1].last_used)
            while idle and len(_KERNELS) >= kernel_cap():
                stale_key, stale = idle.pop(0)
                logger.info(
                    "[dsh] 常驻内核超出上限 %d：回收最久没用的 pid=%s（key=%s）",
                    kernel_cap(),
                    stale.pid,
                    stale_key,
                )
                await stale.stop(reason="超出进程上限（LRU 回收）")
                _KERNELS.pop(stale_key, None)
        # 同一签名上次那个进程死了（崩溃 / 被外部杀掉）：这条就是"崩了要自己回来"
        dead = _KERNELS.pop(key, None)
        res = factory()
        kernel = await res if asyncio.iscoroutine(res) else res
        if kernel is None:
            logger.warning("[dsh] 常驻内核造不出来，本轮退回每轮 spawn")
            return None
        if dead is not None:
            kernel.carry_restart_count(dead.restarts + 1)
        ok, why = await kernel.start()
        if not ok:
            if "unknown option '--resident'" in why or 'unknown option "--resident"' in why:
                mark_resident_unsupported()
            else:
                _FAILED_START_UNTIL[key] = time.monotonic() + 60.0
            logger.warning("[dsh] 常驻内核起不来，本轮退回每轮 spawn：%s", why)
            return None
        _FAILED_START_UNTIL.pop(key, None)
        if dead is not None:
            logger.warning(
                "[dsh] 常驻内核已自动重启（第 %d 次）：pid=%s；上一代 pid=%s 已不在，本轮照常回答",
                kernel.restarts,
                kernel.pid,
                dead.pid,
            )
        _KERNELS[key] = kernel
        return kernel


async def stop_kernel(key: str, *, reason: str = "") -> bool:
    """停掉某个签名的常驻内核（调用方明确要求重建/作废时用）。返回是否真的停过。"""
    async with _MANAGER_LOCK:
        kernel = _KERNELS.pop(key, None)
        if kernel is None:
            return False
        await kernel.stop(reason=reason or "调用方要求重建")
        return True


def running_kernels() -> Iterable[ResidentKernel]:
    return list(_KERNELS.values())


def stats() -> list[dict]:
    """排障/验收用：当前常驻内核的 pid、轮数、重启次数、挂载耗时。

    T-456 另加一条汇总：会话台账多大（有界口径看得见），以及权限档是不是进程身份
    （降级开关状态）—— 验收要能从这一个函数读出「一个 pid 服务了几个会话」。
    """
    ledger = SESSION_PERMISSIONS.stats()
    return [
        {
            **kernel.stats(),
            "sessions": ledger["sessions"],
            "session_cap": ledger["cap"],
            "tier_per_process": tier_per_process(),
        }
        for kernel in _KERNELS.values()
    ]


async def check_and_heal_all() -> dict[str, bool]:
    """心跳巡检与自愈：遍历当前已登记的常驻内核，若发现已消亡则就地拉起。"""
    results: dict[str, bool] = {}
    async with _MANAGER_LOCK:
        for key, kernel in list(_KERNELS.items()):
            if not kernel.alive:
                logger.info(
                    "[dsh] 心跳巡检发现内核已消亡：%s (key=%s) pid=%s dead=%s proc_none=%s rc=%s ready=%s",
                    kernel.label, key, kernel.pid, kernel._dead, kernel._proc is None,
                    None if kernel._proc is None else kernel._proc.returncode,
                    kernel._ready.is_set(),
                )
                factory = _FACTORIES.get(key)
                if factory:
                    res = factory()
                    new_kernel = await res if asyncio.iscoroutine(res) else res
                    if new_kernel:
                        new_kernel.carry_restart_count(kernel.restarts + 1)
                        ok, why = await new_kernel.start()
                        if ok:
                            _KERNELS[key] = new_kernel
                            results[key] = True
                            continue
                        if "unknown option '--resident'" in why or 'unknown option "--resident"' in why:
                            mark_resident_unsupported()
                            _KERNELS.pop(key, None)
                            return results
                        logger.warning("[dsh] 心跳自愈启动新内核失败：%s", why)
                results[key] = False
            else:
                results[key] = True
    return results


async def stop_all() -> None:
    """关掉所有常驻内核（应用退出时调）。"""
    async with _MANAGER_LOCK:
        for kernel in list(_KERNELS.values()):
            await kernel.stop(reason="应用退出")
        _KERNELS.clear()
        _FACTORIES.clear()
