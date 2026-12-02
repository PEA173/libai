"""T-475：工作区 / 作品目录的文件变更推送（域C D1-6）。

为什么需要：外部改动（AI 在别的会话里写文件、用户在资源管理器里改名/删除、
git checkout 换一批文件）以前界面上完全看不到，只能手点刷新或 F5。
本模块把磁盘变更折成轻量事件，沿**现有**实时通道 /ws/notifications
（ProactiveConversationSystem.broadcast_raw）推给前端，不新开第二套通道。

三层克制（事件风暴不能卡界面）：
  1. 去抖 500ms：静默 500ms 后才成批，风暴自动并成一批；
  2. 限流 5 次/秒：成批之间至少相隔 200ms，攒下的合并进下一批；
  3. 合并：同目录同类型只算一条（带 count），明细另给最多 40 条样本。

选型（watchdog vs 轮询）：
  · watchdog **不可用**：requirements.txt 没有它，环境里也没装；更关键的是
    backend/watchdog.py 这个同名文件会在 cwd=backend 时把真包遮掉
    （实测 import watchdog 命中的就是它，import watchdog.observers 直接
    ModuleNotFoundError）。改那个文件超出本任务边界，也不该为了看门狗去动别人的模块。
  · **watchfiles**：uvicorn[standard]==0.27.0（已在 requirements.txt 里声明）的
    传递依赖，环境里实测 1.2.0 可用。目录监听用它。
  · **单文件（app.db）用 1s 轮询**：SQLite 的 -wal/-shm 抖动会让基于 ReadDirectory
    ChangesW 的监听反复触发；而"别的进程写了新章"最需要被感知的恰恰就是 app.db，
    一次 stat 每秒一次的成本可忽略，还不会被 WAL 抖动放大。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# ============================================================
# 调参（与 docs/T-475-目录自动刷新.md 必须一致）
# ============================================================

DEBOUNCE_S = 0.5              # 静默去抖窗口
MAX_FLUSHES_PER_SEC = 5       # 推送限流：每秒最多几批
MAX_EVENTS_PER_BATCH = 200    # 单批事件上限（超出置 truncated，仍推一批）
MAX_FILE_SAMPLES = 40         # 明细样本上限（超出只给目录汇总）
MAX_FILE_BYTES = 2 * 1024 * 1024   # 超过 2MB 的文件不推（大日志/大素材）
POLL_INTERVAL_S = 1.0         # 单文件轮询间隔
WATCHFILES_DEBOUNCE_MS = 200  # watchfiles 自己的预批（真正的 500ms 去抖在本模块的 batcher）
WATCHFILES_MAX_DIRS = 4000    # 目录数超过这个数就不挂 watchfiles（挂上去自己先卡）
FLUSH_TICK_S = 0.1            # 派发循环节拍

ROOTS_ENV = "LIZUI_FS_WATCH_ROOTS"   # 形如 exports=D:/x;workspace=D:/y

KIND_CREATED = "created"
KIND_MODIFIED = "modified"
KIND_DELETED = "deleted"
KINDS = (KIND_CREATED, KIND_MODIFIED, KIND_DELETED)

# ---- 不推送清单 -------------------------------------------------
# 目录名（任一层命中即整棵跳过）
IGNORED_DIR_NAMES = frozenset(
    {
        ".git", ".svn", ".hg",
        "node_modules", ".venv", "venv", "env", "virtualenv",
        "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache",
        "dist", "build", ".next", ".nuxt", ".turbo", ".parcel-cache",
        ".idea", ".vscode", ".vs",
        "chromadb", "fonts", "engines", "bin", "backups", "browser-profile",
        "dsh-home", "logs", "log", "coverage", ".trae", ".dsh-probe",
    }
)
# 扩展名
IGNORED_SUFFIXES = frozenset(
    {
        ".pyc", ".pyo", ".pyd", ".so", ".dll", ".exe", ".node",
        ".tmp", ".temp", ".swp", ".swx", ".swo", ".bak", ".orig", ".rej",
        ".log", ".lock", ".part", ".crdownload", ".sample", ".map",
        ".pack", ".idx", ".zip", ".7z", ".rar",
    }
)
# 文件名后缀（SQLite 侧车文件）/ 前缀（Office 锁文件、临时写盘）
IGNORED_NAME_SUFFIXES = ("-shm", "-wal", "-journal")
IGNORED_NAME_PREFIXES = ("~$", ".~", ".goutputstream")


# ============================================================
# 过滤 / 归一
# ============================================================

def normalize_rel(path: str) -> str:
    """绝对或相对路径 -> 相对路径（正斜杠，去掉前导 ./ 与分隔符）。"""
    raw = str(path or "").replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/")


def rel_from(root: Path, abs_path: str) -> Optional[str]:
    """把绝对路径折成相对 root 的正斜杠路径；不在 root 里返回 None。"""
    try:
        rel = os.path.relpath(os.path.realpath(abs_path), os.path.realpath(str(root)))
    except (OSError, ValueError):
        return None
    if rel.startswith(".."):
        return None
    return normalize_rel(rel)


def should_ignore(rel_path: str, size: Optional[int] = None) -> bool:
    """这条变更该不该推。rel_path 用正斜杠；size 未知传 None（只看名字）。"""
    rel = normalize_rel(rel_path)
    if not rel or rel == ".":
        return True
    parts = rel.split("/")
    for seg in parts[:-1]:
        if seg.lower() in IGNORED_DIR_NAMES:
            return True
    name = parts[-1]
    lowered = name.lower()
    if lowered in IGNORED_DIR_NAMES:
        return True
    if any(lowered.endswith(sfx) for sfx in IGNORED_NAME_SUFFIXES):
        return True
    if any(lowered.startswith(pre) for pre in IGNORED_NAME_PREFIXES):
        return True
    suffix = PurePosixPath(lowered).suffix
    if suffix and suffix in IGNORED_SUFFIXES:
        return True
    if size is not None and size > MAX_FILE_BYTES:
        return True
    return False


def parse_roots_env(raw: Optional[str]) -> List[Tuple[str, Path]]:
    """label=path;label=path -> [(label, Path)]。坏条目跳过并记日志。"""
    out: List[Tuple[str, Path]] = []
    for chunk in str(raw or "").split(";"):
        item = chunk.strip()
        if not item:
            continue
        if "=" not in item:
            logger.warning("[FsWatch] 忽略无法解析的根条目（缺 =）: %s", item)
            continue
        label, _, path = item.partition("=")
        label = label.strip()
        path = path.strip().strip('"')
        if not label or not path:
            logger.warning("[FsWatch] 忽略无法解析的根条目（空 label/path）: %s", item)
            continue
        out.append((label, Path(os.path.realpath(path))))
    return out


def watch_roots() -> List[Tuple[str, Path]]:
    """要监听的目录根（带标签）。

    显式环境变量优先（测试/隔离实例靠它指定落点）；
    否则给两个真实会被外部改动的落点：
      · exports —— 导出作品文件夹，用户最常在资源管理器里改名/删除的地方；
      · uploads —— 导入原稿落点。
    """
    override = os.getenv(ROOTS_ENV)
    if override:
        return parse_roots_env(override)

    roots: List[Tuple[str, Path]] = []
    try:
        from app.core import paths as _paths

        roots.append(("exports", Path(os.path.realpath(str(Path(_paths.DATA_DIR) / "exports")))))
        roots.append(("uploads", Path(os.path.realpath(str(Path(_paths.ROOT_DIR) / "uploads")))))
    except Exception as exc:  # noqa: BLE001 - 拿不到路径就不监听目录，但仍要监听 db
        logger.warning("[FsWatch] 解析默认根失败: %s", exc)
    return roots


def _watched_files() -> List[Tuple[str, Path]]:
    """单文件轮询清单：跨进程写库（例如 AI 在别处新建章节）只有它能感知到。"""
    if os.getenv(ROOTS_ENV):  # 隔离/测试时不去碰用户真实库
        return []
    try:
        from app.core import paths as _paths

        return [("db", Path(str(Path(_paths.DATA_DIR) / "app.db")))]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FsWatch] 解析单文件监听清单失败: %s", exc)
        return []


def _count_dirs(root: Path, limit: int) -> int:
    """有界统计 root 下（过滤后）的目录数；超过 limit 立刻返回。"""
    count = 0
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name.lower() in IGNORED_DIR_NAMES:
                        continue
                    count += 1
                    if count > limit:
                        return count
                    stack.append(Path(entry.path))
        except OSError:
            continue
    return count


# ============================================================
# 去抖 + 合并（纯逻辑，不碰磁盘，便于单测）
# ============================================================

@dataclass
class ChangeBatcher:
    """把零散变更攒成一批：静默 debounce_s 后才 ready()。

    同一 (root, 相对路径, 类型) 在窗口内重复到达只算一次（去抖 + 去重）；
    另外按 (root, 所在目录) 汇总 count/kinds，供前端"只刷那一个目录"。
    """

    debounce_s: float = DEBOUNCE_S
    max_events: int = MAX_EVENTS_PER_BATCH
    max_samples: int = MAX_FILE_SAMPLES

    _total: int = field(default=0, init=False)
    _last_add: float = field(default=0.0, init=False)
    _truncated: bool = field(default=False, init=False)
    _seen: set = field(default_factory=set, init=False)
    _samples: List[Dict[str, str]] = field(default_factory=list, init=False)
    _dirs: Dict[Tuple[str, str], Dict[str, Any]] = field(default_factory=dict, init=False)

    def add(self, root: str, rel: str, kind: str, now: Optional[float] = None) -> bool:
        """记一条变更；返回是否真的计入（重复/超上限计入总数但不再展开）。"""
        stamp = time.monotonic() if now is None else now
        key = (root, rel, kind)
        if key in self._seen:
            self._last_add = stamp
            return False
        self._seen.add(key)
        self._last_add = stamp
        self._total += 1
        if self._total > self.max_events:
            self._truncated = True
            return True

        parent = str(PurePosixPath(rel).parent)
        if parent == "":
            parent = "."
        slot = self._dirs.setdefault(
            (root, parent), {"root": root, "dir": parent, "count": 0, "kinds": []}
        )
        slot["count"] += 1
        if kind not in slot["kinds"]:
            slot["kinds"].append(kind)

        if len(self._samples) < self.max_samples:
            self._samples.append({"root": root, "path": rel, "kind": kind})
        else:
            self._truncated = True
        return True

    @property
    def total(self) -> int:
        return self._total

    def ready(self, now: Optional[float] = None) -> bool:
        if self._total <= 0:
            return False
        current = time.monotonic() if now is None else now
        return (current - self._last_add) >= self.debounce_s

    def drain(self) -> Optional[Dict[str, Any]]:
        """取走当前这一批；没有待发内容返回 None（同时清空窗口）。"""
        if self._total <= 0:
            return None
        batch = {
            "total": self._total,
            "truncated": self._truncated,
            "roots": sorted({d["root"] for d in self._dirs.values()} | {s["root"] for s in self._samples}),
            "dirs": sorted(self._dirs.values(), key=lambda d: (d["root"], d["dir"])),
            "files": list(self._samples),
        }
        self._total = 0
        self._truncated = False
        self._seen.clear()
        self._samples.clear()
        self._dirs.clear()
        return batch


# ============================================================
# 监听服务
# ============================================================

class FsWatchService:
    """一个进程一份；start() 幂等，stop() 可重入。"""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._batcher = ChangeBatcher()
        self._engine = "stopped"
        self._fallback_reason: Optional[str] = None
        self._last_flush = 0.0
        self._defer_marked = False
        self._roots: List[Dict[str, Any]] = []
        self._files: List[Dict[str, Any]] = []
        self._root_paths: List[Tuple[str, Path]] = []
        self._counters: Dict[str, int] = {
            "changes_seen": 0,
            "changes_ignored": 0,
            "events_batched": 0,
            "batches_pushed": 0,
            "batches_rate_limited": 0,
        }
        self._last_push_ms: Optional[int] = None
        self._published: List[Dict[str, Any]] = []

    # ---- 只读状态（给测试与排障） ----
    def status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._task and not self._task.done()),
            "engine": self._engine,
            "engine_fallback_reason": self._fallback_reason,
            "debounce_ms": int(DEBOUNCE_S * 1000),
            "max_flushes_per_sec": MAX_FLUSHES_PER_SEC,
            "max_events_per_batch": MAX_EVENTS_PER_BATCH,
            "max_file_samples": MAX_FILE_SAMPLES,
            "max_file_bytes": MAX_FILE_BYTES,
            "roots": self._roots,
            "files": self._files,
            "counters": dict(self._counters),
            "pending_events": self._batcher.total,
            "last_push_ms": self._last_push_ms,
        }

    @property
    def published(self) -> List[Dict[str, Any]]:
        """最近推送的批次（排查/验收用，最多留 50 条）。"""
        return list(self._published)

    # ---- 变更入口：两个引擎都走这里，忽略规则只在一处 ----
    def apply_change(self, root: str, rel: str, kind: str, size: Optional[int] = None) -> bool:
        if kind not in KINDS:
            return False
        self._counters["changes_seen"] += 1
        if should_ignore(rel, size=size):
            self._counters["changes_ignored"] += 1
            return False
        if self._batcher.add(root, rel, kind):
            self._counters["events_batched"] += 1
            self._defer_marked = False
            return True
        return False

    # ---- 起停 ----
    async def start(self) -> Dict[str, Any]:
        if self._task and not self._task.done():
            return self.status()

        self._roots = []
        self._root_paths = []
        for label, path in watch_roots():
            exists = path.is_dir()
            entry: Dict[str, Any] = {
                "label": label, "path": str(path), "exists": exists, "watching": False,
            }
            if exists:
                dirs = _count_dirs(path, WATCHFILES_MAX_DIRS)
                entry["dir_count"] = min(dirs, WATCHFILES_MAX_DIRS)
                if dirs > WATCHFILES_MAX_DIRS:
                    entry["skip_reason"] = "目录数超过 %d，不挂监听" % WATCHFILES_MAX_DIRS
                else:
                    entry["watching"] = True
                    self._root_paths.append((label, path))
            else:
                entry["skip_reason"] = "目录不存在"
            self._roots.append(entry)

        self._files = []
        for label, path in _watched_files():
            self._files.append({"label": label, "path": str(path), "exists": path.is_file()})

        if not self._root_paths and not self._files:
            self._engine = "idle"
            self._fallback_reason = "没有可监听的目标目录/文件"
            logger.info("[FsWatch] 未启动：%s", self._fallback_reason)
            return self.status()

        self._engine = self._pick_engine()
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="t475-fs-watch")
        logger.info(
            "[FsWatch] 已启动：engine=%s roots=%s files=%s",
            self._engine,
            [r["label"] for r in self._roots if r.get("watching")],
            [f["label"] for f in self._files],
        )
        return self.status()

    def _pick_engine(self) -> str:
        self._fallback_reason = None
        if not self._root_paths:
            return "polling"
        try:
            import watchfiles  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            self._fallback_reason = "watchfiles 不可用: %s" % exc
            return "polling"
        return "watchfiles"

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=3.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[FsWatch] 停止时异常: %s", exc)
        self._task = None
        self._stop_event = None
        self._engine = "stopped"

    # ---- 主循环：派发 + 限流 ----
    async def _run(self) -> None:
        assert self._stop_event is not None
        stop = self._stop_event
        children: List[asyncio.Task] = []
        if self._root_paths:
            children.append(asyncio.create_task(self._watch_dirs(stop), name="t475-fs-watch-dirs"))
        if self._files:
            children.append(asyncio.create_task(self._poll_files(stop), name="t475-fs-watch-files"))
        try:
            while not stop.is_set():
                await asyncio.sleep(FLUSH_TICK_S)
                now = time.monotonic()
                if not self._batcher.ready(now):
                    continue
                if now - self._last_flush < (1.0 / MAX_FLUSHES_PER_SEC):
                    if not self._defer_marked:
                        self._defer_marked = True
                        self._counters["batches_rate_limited"] += 1
                    continue
                batch = self._batcher.drain()
                if batch is None:
                    continue
                self._last_flush = now
                self._defer_marked = False
                await self._publish(batch)
        finally:
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)

    # ---- 目录监听（watchfiles；不可用/失败则退化成轮询快照） ----
    async def _watch_dirs(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if self._engine == "watchfiles":
                try:
                    await self._watch_dirs_watchfiles(stop)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - 监听失败一律退化成轮询
                    self._fallback_reason = "watchfiles 运行失败，退化为轮询: %s" % exc
                    logger.warning("[FsWatch] %s", self._fallback_reason)
                    self._engine = "polling"
            try:
                await self._watch_dirs_polling(stop)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("[FsWatch] 轮询监听异常，2s 后重试: %s", exc)
                await asyncio.sleep(2.0)

    async def _watch_dirs_watchfiles(self, stop: asyncio.Event) -> None:
        import watchfiles

        paths = [str(p) for _label, p in self._root_paths]
        async for raw_changes in watchfiles.awatch(
            *paths,
            debounce=WATCHFILES_DEBOUNCE_MS,
            step=50,
            stop_event=stop,
            rust_timeout=1000,
            yield_on_timeout=False,
        ):
            if stop.is_set():
                return
            self._dispatch_raw(raw_changes)

    def _dispatch_raw(self, raw_changes: Sequence[Tuple[Any, str]]) -> None:
        from watchfiles import Change

        for change, abs_path in raw_changes:
            for label, root in self._root_paths:
                rel = rel_from(root, abs_path)
                if rel is None:
                    continue
                if change == Change.deleted:
                    kind = KIND_DELETED
                elif change == Change.added:
                    kind = KIND_CREATED
                else:
                    kind = KIND_MODIFIED
                size = None
                if kind != KIND_DELETED:
                    try:
                        size = os.stat(abs_path).st_size
                    except OSError:
                        size = None
                self.apply_change(label, rel, kind, size=size)
                break

    async def _watch_dirs_polling(self, stop: asyncio.Event) -> None:
        baseline: Dict[Tuple[str, str], Tuple[int, int]] = {}
        while not stop.is_set():
            current: Dict[Tuple[str, str], Tuple[int, int]] = {}
            for label, root in self._root_paths:
                for rel, stamp in _scan(root):
                    current[(label, rel)] = stamp
            if baseline:
                for key, stamp in current.items():
                    if key not in baseline:
                        self.apply_change(key[0], key[1], KIND_CREATED, size=stamp[1])
                    elif baseline[key] != stamp:
                        self.apply_change(key[0], key[1], KIND_MODIFIED, size=stamp[1])
                for key in baseline:
                    if key not in current:
                        self.apply_change(key[0], key[1], KIND_DELETED)
            baseline = current
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_S)
                return
            except asyncio.TimeoutError:
                continue

    # ---- 单文件轮询（SQLite 主库） ----
    async def _poll_files(self, stop: asyncio.Event) -> None:
        baseline: Dict[str, Tuple[int, int]] = {}
        while not stop.is_set():
            for entry in self._files:
                label = str(entry["label"])
                path = Path(str(entry["path"]))
                try:
                    st = path.stat()
                except OSError:
                    continue
                stamp = (st.st_mtime_ns, st.st_size)
                prev = baseline.get(label)
                baseline[label] = stamp
                if prev is None or prev == stamp:
                    continue
                self.apply_change(label, path.name, KIND_MODIFIED, size=st.st_size)
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_S)
                return
            except asyncio.TimeoutError:
                continue

    # ---- 推送：沿用现有 /ws/notifications 通道 ----
    async def _publish(self, batch: Dict[str, Any]) -> None:
        payload = {
            "type": "fs_change",
            "v": 1,
            "ts": int(time.time() * 1000),
            "engine": self._engine,
            "batch": batch,
        }
        self._counters["batches_pushed"] += 1
        self._last_push_ms = payload["ts"]
        self._published.append(payload)
        if len(self._published) > 50:
            self._published = self._published[-50:]
        try:
            from app.services.proactive_conversation import proactive_system

            await proactive_system.broadcast_raw(payload)
        except Exception as exc:  # noqa: BLE001 - 推送失败不能拖垮监听
            logger.warning("[FsWatch] 推送失败: %s", exc)


def _scan(root: Path) -> List[Tuple[str, Tuple[int, int]]]:
    """轮询用：root 下（过滤后）每个文件的 (mtime_ns, size)。"""
    out: List[Tuple[str, Tuple[int, int]]] = []
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() in IGNORED_DIR_NAMES:
                            continue
                        stack.append(Path(entry.path))
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    rel = rel_from(root, entry.path)
                    if rel is None or should_ignore(rel, size=st.st_size):
                        continue
                    out.append((rel, (st.st_mtime_ns, st.st_size)))
        except OSError:
            continue
    return out


fs_watch_service = FsWatchService()


async def ensure_started() -> Dict[str, Any]:
    """幂等启动（实时连接建立时调用；失败只记日志，不影响连接本身）。"""
    try:
        return await fs_watch_service.start()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FsWatch] 启动失败: %s", exc)
        return fs_watch_service.status()


async def stop() -> None:
    await fs_watch_service.stop()


def status() -> Dict[str, Any]:
    return fs_watch_service.status()
