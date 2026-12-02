"""文件监听层 + 事件总线（M2.3-T1）。

实现「文件变化 → 事件捕获」链路，不接数据库写入（T1 边界）。

职责边界（SOLID 单一职责）：
- watcher.py 只负责「检测文件变化 + 发出 WorldChangeEvent」
- 不解析 Markdown（Indexer 负责，T4 对接）
- 不写数据库（versioning.py 负责，T4 对接）
- 不调 AI（M2.5 负责）

设计决策：
- 轮询模式（无 watchdog 依赖）：可移植、易测试、天然防抖
- 防抖：轮询间隔 = 防抖窗口，同一文件在间隔内的多次变化合并为 1 个事件
- 去重：content_hash 对比（mtime + hash 双重检查），避免编辑器自动保存/git checkout 产生无效事件
- 移动检测：delete + create 同 hash → moved 事件（单次扫描内的启发式）

M2.5 预留：
- EventBus 支持 EntityVersionCreatedEvent 订阅
- T4 版本生成阶段将 publish 此事件，触发 Graph update / AI cache invalidate / Context rebuild

硬约束：
- 无 vault 目录时返回空事件列表（硬约束 6）
- 文件读取异常不崩溃，跳过该文件（硬约束 6）
- EventBus handler 异常不中断其他 handler（硬约束 9）

导入约定（双上下文兼容，与 api.py/versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)


# ============================================================
# 事件模型
# ============================================================


@dataclass
class WorldChangeEvent:
    """文件系统变更事件（watcher 发出，Indexer/AI/Graph 订阅消费）。

    T1 阶段由 FileWatcher.scan_once() 产生并经 EventBus 分发。
    T4 阶段 Indexer 订阅此事件 → 解析 Markdown → 生成 entity_versions。
    M2.5 AI Context Layer 订阅此事件 → context rebuild。
    """

    novel_id: str
    path: str  # 相对于 vault root 的路径（如 "characters/张三.md"）
    event_type: Literal["created", "modified", "deleted", "moved"]
    timestamp: float  # unix timestamp
    content_hash: str | None = None  # created/modified 的文件内容 hash；deleted 为 None
    old_path: str | None = None  # moved 事件的源路径

    def __str__(self) -> str:
        base = f"[{self.event_type}] {self.path}"
        if self.event_type == "moved" and self.old_path:
            base += f" (from {self.old_path})"
        if self.content_hash:
            base += f" hash={self.content_hash[:8]}"
        return base


@dataclass
class EntityVersionCreatedEvent:
    """实体版本创建事件（M2.5 AI Context Layer 订阅，T4 阶段发布）。

    当 entity_versions 表新增版本时发布。M2.5 订阅者：
    - Graph update：更新关系图谱
    - AI cache invalidate：使与该实体相关的 AI 缓存失效
    - Context rebuild：重建对话上下文
    - Timeline update：更新时间线视图

    T1 阶段仅定义此事件类型，不发布（T4 版本生成阶段才发布）。
    """

    novel_id: str
    entity_id: str
    version_id: str
    branch_id: str
    version: int
    change_type: str | None = None
    timestamp: float = field(default_factory=time.time)


@dataclass
class RelationshipVersionCreatedEvent:
    """关系版本创建事件（M2.9 Relationship World State Integration）。

    当 relationship_versions 表新增版本时发布。订阅者：
    - WorldSnapshotInvalidator.on_relationship_version_created()：使相关快照失效
    - Graph update：更新关系图谱
    - AI cache invalidate：使与该关系相关的 AI 缓存失效

    对齐 EntityVersionCreatedEvent：
    - relationship_id ↔ entity_id（多态）
    - source_entity_id / target_entity_id（关系特有）
    """

    novel_id: str
    relationship_id: str
    version_id: str
    branch_id: str
    version: int
    change_type: str | None = None
    source_entity_id: str = ""
    target_entity_id: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class EventCreatedEvent:
    """事件创建事件（M2.6 Event Timeline Model 发布，ContextHashFreezer / WorldSnapshotInvalidator 订阅）。

    当 events 表新增事件时发布。订阅者：
    - ContextHashFreezer.invalidate()：使 AI 缓存失效（因果链变更）
    - WorldSnapshotInvalidator.on_event_created()：使相关快照失效（M2.8 Phase 4）
    - TimelineBuilder：可选的推送式时间线更新（当前为拉取式）
    - Graph update：事件可能影响关系投影

    M2.6 阶段由 event_repository.create_event() 在 commit 成功后发布。
    M2.8 Phase 4 新增 event_sequence 字段，供 WorldSnapshotInvalidator 定位 cursor。
    """

    novel_id: str
    event_id: str
    branch_id: str
    event_type: str
    event_sequence: int = 0
    timestamp: float = field(default_factory=time.time)


# ============================================================
# EventBus（M2.5 预留）
# ============================================================


class EventBus:
    """简单进程内事件总线（publish/subscribe）。

    不引入复杂 MQ，同步分发。按事件类型（Python class）订阅。

    M2.5 AI Context Layer 将订阅 EntityVersionCreatedEvent 触发：
    - Graph update
    - AI cache invalidate
    - Context rebuild
    - Timeline update

    硬约束 9：handler 异常不中断其他 handler，记录日志后继续。
    """

    def __init__(self) -> None:
        self._handlers: dict[type, list[Callable[[Any], None]]] = {}
        self._lock = threading.Lock()

    def subscribe(self, event_type: type, handler: Callable[[Any], None]) -> None:
        """订阅指定类型的事件。同一 handler 可多次订阅（去重在 unsubscribe 处理）。"""
        with self._lock:
            self._handlers.setdefault(event_type, []).append(handler)

    def unsubscribe(self, event_type: type, handler: Callable[[Any], None]) -> None:
        """取消订阅。"""
        with self._lock:
            if event_type in self._handlers:
                self._handlers[event_type] = [
                    h for h in self._handlers[event_type] if h != handler
                ]

    def publish(self, event: Any) -> None:
        """同步分发事件给所有订阅者。handler 异常不中断分发（硬约束 9）。"""
        event_type = type(event)
        with self._lock:
            handlers = list(self._handlers.get(event_type, []))
        for handler in handlers:
            try:
                handler(event)
            except Exception as e:
                logger.error(
                    f"[EventBus] handler {handler.__name__} 处理 "
                    f"{event_type.__name__} 异常: {e}",
                    exc_info=True,
                )


# ============================================================
# FileWatcher（轮询模式）
# ============================================================


@dataclass
class _FileState:
    """文件已知状态（用于变更检测）。"""

    path: str  # 相对于 vault root
    mtime: float
    content_hash: str


def _compute_hash(file_path: Path) -> str:
    """md5 of file bytes（content-based 去重，不依赖 mtime）。"""
    h = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


class FileWatcher:
    """文件系统监听器（轮询模式，天然防抖）。

    职责边界：
    - 只负责「检测文件变化 + 发出 WorldChangeEvent」
    - 不解析 Markdown（Indexer 负责，T4 对接）
    - 不写数据库（versioning.py 负责，T4 对接）
    - 不调 AI（M2.5 负责）

    防抖机制：
    - 轮询间隔 = 防抖窗口。同一文件在间隔内的多次 save 只产生 1 个 modified 事件
    - scan_once() 是同步入口（测试友好），start() 在后台线程循环调用 scan_once()

    去重机制（T3 hash 去重）：
    - mtime 快速检查：mtime 未变 → 跳过 hash 计算
    - mtime 变了但 content_hash 未变 → 不发事件（避免编辑器自动保存/git checkout 无效事件）

    移动检测（启发式）：
    - 单次扫描内，deleted 文件的 hash 与 created 文件的 hash 匹配 → moved 事件
    - 跨扫描的移动退化为 deleted + created（可接受）

    线程安全：
    - _state 由 _lock 保护（scan_once 可能从主线程或后台线程调用）
    - EventBus 自带线程安全

    硬约束 6：vault 目录不存在时 scan_once 返回空列表，不抛异常。
    硬约束 9：文件读取异常跳过该文件，不崩溃。
    """

    def __init__(
        self,
        novel_id: str,
        vault_path: Path,
        event_bus: EventBus,
        interval: float = 0.5,
        patterns: list[str] | None = None,
    ) -> None:
        """初始化监听器。

        参数：
        - novel_id: 小说 id（事件归属）
        - vault_path: vault 根目录
        - event_bus: 事件总线（事件分发）
        - interval: 轮询间隔（秒），= 防抖窗口，默认 0.5s
        - patterns: 监听的文件扩展名，默认 [".md"]
        """
        self.novel_id = novel_id
        self.vault_path = Path(vault_path)
        self.event_bus = event_bus
        self.interval = interval
        self.patterns = tuple(patterns if patterns is not None else [".md"])

        self._state: dict[str, _FileState] = {}
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._first_scan = True

    def _should_watch(self, file_path: Path) -> bool:
        """判断文件是否应被监听（默认按扩展名过滤）。"""
        return file_path.suffix in self.patterns

    def scan_once(self) -> list[WorldChangeEvent]:
        """执行一次扫描，返回检测到的全部事件并经 EventBus 分发。

        首次扫描：建立 baseline，不发 created 事件（避免启动时大量事件）。
        后续扫描：与 _state 对比，产生 created/modified/deleted/moved 事件。

        返回事件列表（同时已 publish 到 EventBus）。

        硬约束 6：vault 不存在时返回空列表。
        硬约束 9：单文件读取异常跳过，不中断扫描。
        """
        if not self.vault_path.exists():
            return []

        events: list[WorldChangeEvent] = []
        current_files: dict[str, _FileState] = {}
        now = time.time()

        # 1. 扫描当前文件
        for md_file in self._iter_files():
            try:
                rel_path = str(md_file.relative_to(self.vault_path)).replace("\\", "/")
                stat = md_file.stat()
                mtime = stat.st_mtime

                with self._lock:
                    old_state = self._state.get(rel_path)

                # 快速检查：mtime 未变 → 跳过 hash 计算（性能优化）
                if old_state and abs(old_state.mtime - mtime) < 0.001:
                    current_files[rel_path] = old_state
                    continue

                # mtime 变了（或新文件）→ 计算 hash
                content_hash = _compute_hash(md_file)

                if self._first_scan:
                    # 首次扫描：只建立 baseline，不发事件
                    current_files[rel_path] = _FileState(
                        path=rel_path, mtime=mtime, content_hash=content_hash
                    )
                    continue

                if old_state is None:
                    # 新文件 → 可能是 created 或 moved（延迟到步骤 2 判断）
                    current_files[rel_path] = _FileState(
                        path=rel_path, mtime=mtime, content_hash=content_hash
                    )
                    # 暂记为 created，步骤 2 检查是否为 moved
                    events.append(
                        WorldChangeEvent(
                            novel_id=self.novel_id,
                            path=rel_path,
                            event_type="created",
                            timestamp=now,
                            content_hash=content_hash,
                        )
                    )
                elif old_state.content_hash != content_hash:
                    # hash 变了 → modified
                    current_files[rel_path] = _FileState(
                        path=rel_path, mtime=mtime, content_hash=content_hash
                    )
                    events.append(
                        WorldChangeEvent(
                            novel_id=self.novel_id,
                            path=rel_path,
                            event_type="modified",
                            timestamp=now,
                            content_hash=content_hash,
                        )
                    )
                else:
                    # mtime 变了但 hash 未变 → 跳过（去重：编辑器自动保存/git checkout）
                    current_files[rel_path] = _FileState(
                        path=rel_path, mtime=mtime, content_hash=content_hash
                    )
            except (OSError, PermissionError) as e:
                # 硬约束 9：单文件异常不中断扫描
                logger.warning(f"[watcher] 跳过文件 {md_file}: {e}")
                continue

        # 2. 检测删除 + 移动（首次扫描跳过）
        if not self._first_scan:
            with self._lock:
                old_state_copy = dict(self._state)

            deleted_paths = {
                path: state
                for path, state in old_state_copy.items()
                if path not in current_files
            }

            # 移动检测：deleted 文件的 hash 与 created 文件的 hash 匹配
            created_by_hash: dict[str, WorldChangeEvent] = {}
            for ev in events:
                if ev.event_type == "created" and ev.content_hash:
                    created_by_hash[ev.content_hash] = ev

            moved_events: set[int] = set()  # 要从 events 中移除的 created 事件 index
            for del_path, del_state in deleted_paths.items():
                matched_create = created_by_hash.get(del_state.content_hash)
                if matched_create:
                    # 匹配到 → 转换为 moved 事件
                    matched_create.event_type = "moved"
                    matched_create.old_path = del_path
                    moved_events.add(id(matched_create))
                else:
                    # 未匹配 → deleted 事件
                    events.append(
                        WorldChangeEvent(
                            novel_id=self.novel_id,
                            path=del_path,
                            event_type="deleted",
                            timestamp=now,
                        )
                    )

        # 3. 更新状态
        with self._lock:
            self._state = current_files
            self._first_scan = False

        # 4. 发布事件到 EventBus
        for ev in events:
            self.event_bus.publish(ev)

        if events:
            logger.debug(
                f"[watcher] novel={self.novel_id} 扫描检测到 {len(events)} 个事件"
            )

        return events

    def _iter_files(self) -> list[Path]:
        """遍历 vault 下所有应监听的文件。"""
        if not self.vault_path.exists():
            return []
        result: list[Path] = []
        for f in self.vault_path.rglob("*"):
            if f.is_file() and self._should_watch(f):
                result.append(f)
        return result

    def start(self) -> None:
        """启动后台监听线程。

        首次调用 scan_once() 建立 baseline（不发事件），然后按 interval 循环扫描。
        幂等：重复调用不会启动多个线程。
        """
        if self._running:
            return
        self._running = True
        # 首次扫描建立 baseline（同步，不发事件）
        self.scan_once()
        # 启动后台轮询线程
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"watcher-{self.novel_id}")
        self._thread.start()
        logger.info(f"[watcher] 启动监听 novel={self.novel_id} vault={self.vault_path}")

    def stop(self) -> None:
        """停止监听。等待后台线程退出（最多 2 秒）。"""
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        logger.info(f"[watcher] 停止监听 novel={self.novel_id}")

    def _loop(self) -> None:
        """后台轮询循环。"""
        while self._running:
            time.sleep(self.interval)
            try:
                self.scan_once()
            except Exception as e:
                # 硬约束 9：循环异常不退出，记录日志后继续
                logger.error(f"[watcher] 轮询异常: {e}", exc_info=True)


# ============================================================
# EventBus singleton（M2.5-T4/T5 生产接线入口）
# ============================================================


_event_bus_singleton: "EventBus | None" = None


def get_event_bus() -> EventBus:
    """获取全局 EventBus 单例。

    M2.5-T4：ContextHashFreezer.subscribe_to_event_bus() 通过此单例订阅
    EntityVersionCreatedEvent，实现「实体版本创建 → Layer 2 缓存自动失效」。

    M2.5-T5：main.py startup 调用此函数初始化 EventBus，并启动 FileWatcher
    worker + change_processor pipeline。

    单例保证：整个进程共享一个 EventBus，所有订阅者注册到同一实例。
    """
    global _event_bus_singleton
    if _event_bus_singleton is None:
        _event_bus_singleton = EventBus()
    return _event_bus_singleton


__all__ = [
    "EventBus",
    "FileWatcher",
    "WorldChangeEvent",
    "EntityVersionCreatedEvent",
    "RelationshipVersionCreatedEvent",
    "EventCreatedEvent",
    "get_event_bus",
]
