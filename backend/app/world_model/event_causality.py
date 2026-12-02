# backend/app/world_model/event_causality.py
import contextvars
import time
from dataclasses import dataclass, field
from enum import Enum

# 当前请求的小说 ID（断点2 修复：因果 API 的 novel_id 路径参数不再被忽略）。
# 使用 contextvar 而非模块级变量，避免并发请求互相污染；未设置时回退根库
# （向后兼容既有测试与旧调用方）。
_current_novel_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "m2_10_novel_id", default=None
)


def set_novel_id(novel_id: str | None) -> None:
    """设置当前上下文的小说 ID（API 端点入口调用）。"""
    _current_novel_id.set(novel_id)


def _current_db_path() -> str:
    """当前上下文对应的 world_model.db 路径；未设置 novel_id 时回退根库。

    幂等自愈：库缺失或空建（无表）时完整初始化，杜绝 no such table 500。
    """
    from app.world_model.init_db import ensure_world_model_db

    return str(ensure_world_model_db(_current_novel_id.get() or ""))


class GraphIntegrityError(Enum):
    PARENT_NOT_FOUND = "parent_not_found"
    CYCLE_DETECTED = "cycle_detected"
    SELF_REFERENCE = "self_reference"
    BRANCH_MISMATCH = "branch_mismatch"
    CROSS_BRANCH = "cross_branch"
    ORPHAN_DETECTED = "orphan_detected"
    ROOT_DETECTED = "root_detected"


@dataclass
class GraphIntegrityResult:
    is_valid: bool
    error_code: GraphIntegrityError | None = None
    path: list[str] | None = None
    message: str | None = None


class TraversalMode(Enum):
    PARENT = "parent"
    CHILDREN = "children"
    ROOT = "root"
    PATH = "path"
    ANCESTORS = "ancestors"
    DESCENDANTS = "descendants"


@dataclass
class TraversalResult:
    event_id: str
    mode: TraversalMode
    events: list[dict]
    depth_reached: int
    truncated: bool


def _detect_cycle(event_id: str, parent_event_id: str, db_path: str) -> tuple[bool, list[str] | None]:
    """Check if adding parent edge creates cycle. Returns (is_cycle, cycle_path)."""
    import sqlite3
    current = parent_event_id
    visited = {event_id}
    path = [event_id]

    while current:
        if current in visited:
            path.append(current)
            return True, path
        visited.add(current)
        path.append(current)

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT parent_event_id FROM events WHERE id = ?", (current,)
        ).fetchone()
        conn.close()

        if not row:
            break
        current = row["parent_event_id"]

    return False, None


def validate_graph_integrity(event_id: str, parent_event_id: str | None) -> GraphIntegrityResult:
    """Unique entry point for Event Graph validation."""
    import sqlite3
    db_path = _current_db_path()

    # Self reference check
    if parent_event_id and event_id == parent_event_id:
        return GraphIntegrityResult(
            is_valid=False,
            error_code=GraphIntegrityError.SELF_REFERENCE,
            message=f"Event '{event_id}' cannot reference itself",
        )

    # Parent existence check
    if parent_event_id:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id FROM events WHERE id = ?", (parent_event_id,)
        ).fetchone()
        conn.close()
        if not row:
            return GraphIntegrityResult(
                is_valid=False,
                error_code=GraphIntegrityError.PARENT_NOT_FOUND,
                message=f"Parent event '{parent_event_id}' not found",
            )

        # Cycle detection
        is_cycle, cycle_path = _detect_cycle(event_id, parent_event_id, db_path)
        if is_cycle:
            return GraphIntegrityResult(
                is_valid=False,
                error_code=GraphIntegrityError.CYCLE_DETECTED,
                path=cycle_path,
                message=f"Cycle detected: {' → '.join(cycle_path)}",
            )

    return GraphIntegrityResult(is_valid=True)


def traverse(event_id: str, mode: TraversalMode, max_depth: int = 10) -> TraversalResult:
    """Unique entry point for Event Graph traversal."""
    events = []
    depth_reached = 0
    truncated = False

    if mode == TraversalMode.PARENT:
        events, depth_reached = _trace_parent(event_id)
    elif mode == TraversalMode.CHILDREN:
        events, depth_reached = _trace_children(event_id)
    elif mode == TraversalMode.ROOT:
        events, depth_reached = _trace_root(event_id)
    elif mode == TraversalMode.PATH:
        events, depth_reached, truncated = _trace_path(event_id, max_depth)
    elif mode == TraversalMode.ANCESTORS:
        events, depth_reached, truncated = _trace_ancestors(event_id, max_depth)
    elif mode == TraversalMode.DESCENDANTS:
        events, depth_reached, truncated = _trace_descendants(event_id, max_depth)

    return TraversalResult(
        event_id=event_id,
        mode=mode,
        events=events,
        depth_reached=depth_reached,
        truncated=truncated,
    )


def _get_event(event_id: str) -> dict | None:
    import sqlite3
    conn = sqlite3.connect(_current_db_path())
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def _trace_parent(event_id: str) -> tuple[list[dict], int]:
    event = _get_event(event_id)
    if not event or not event.get("parent_event_id"):
        return [], 0
    parent = _get_event(event["parent_event_id"])
    return ([parent], 1) if parent else ([], 0)


def _trace_children(event_id: str) -> tuple[list[dict], int]:
    import sqlite3
    conn = sqlite3.connect(_current_db_path())
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM events WHERE parent_event_id = ?", (event_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows], 1


def _trace_root(event_id: str) -> tuple[list[dict], int]:
    current = event_id
    depth = 0
    while True:
        event = _get_event(current)
        if not event or not event.get("parent_event_id"):
            return ([event], depth) if event else ([], depth)
        current = event["parent_event_id"]
        depth += 1


def _trace_path(event_id: str, max_depth: int) -> tuple[list[dict], int, bool]:
    path = []
    current = event_id
    visited = set()
    depth = 0

    while current and depth < max_depth:
        if current in visited:
            break
        visited.add(current)
        event = _get_event(current)
        if not event:
            break
        path.append(event)
        current = event.get("parent_event_id")
        depth += 1

    path.reverse()
    truncated = current is not None  # Still has parent but hit max_depth
    return path, len(path), truncated


def _trace_ancestors(event_id: str, max_depth: int) -> tuple[list[dict], int, bool]:
    ancestors = []
    current = event_id
    visited = set()
    depth = 0

    while current and depth < max_depth:
        if current in visited:
            break
        visited.add(current)
        event = _get_event(current)
        if not event or not event.get("parent_event_id"):
            break
        parent = _get_event(event["parent_event_id"])
        if not parent:
            break
        ancestors.append(parent)
        current = parent["id"]
        depth += 1

    truncated = current is not None
    return ancestors, len(ancestors), truncated


def _trace_descendants(event_id: str, max_depth: int) -> tuple[list[dict], int, bool]:
    results = []
    queue = [(event_id, 0)]
    visited = set()

    while queue:
        current, depth = queue.pop(0)
        if current in visited or depth >= max_depth:
            continue
        visited.add(current)
        children, _ = _trace_children(current)
        for child in children:
            results.append(child)
            queue.append((child["id"], depth + 1))

    truncated = any(depth >= max_depth for _, depth in queue)
    return results, len(results), truncated


def _resolve_version_trigger(version_id: str) -> dict | None:
    """Version -> Trigger Event (private)."""
    import sqlite3
    conn = sqlite3.connect(_current_db_path())
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT trigger_event_id FROM entity_versions WHERE id = ? UNION SELECT trigger_event_id FROM relationship_versions WHERE id = ?",
        (version_id, version_id),
    ).fetchone()
    conn.close()
    if not row or not row["trigger_event_id"]:
        return None
    return _get_event(row["trigger_event_id"])


def resolve_entity_trigger_event(entity_id: str, branch_id: str, cursor: int | None = None) -> dict | None:
    """Entity -> Latest Version -> Trigger Event."""
    import sqlite3
    conn = sqlite3.connect(_current_db_path())
    conn.row_factory = sqlite3.Row

    if cursor is not None:
        row = conn.execute(
            """SELECT trigger_event_id FROM entity_versions
               WHERE entity_id = ? AND branch_id = ? AND json_extract(snapshot, '$.chapter') <= ?
               ORDER BY version DESC LIMIT 1""",
            (entity_id, branch_id, cursor),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT trigger_event_id FROM entity_versions
               WHERE entity_id = ? AND branch_id = ?
               ORDER BY version DESC LIMIT 1""",
            (entity_id, branch_id),
        ).fetchone()
    conn.close()

    if not row or not row["trigger_event_id"]:
        return None
    return _get_event(row["trigger_event_id"])


def resolve_relationship_trigger_event(relationship_id: str, branch_id: str, cursor: int | None = None) -> dict | None:
    """Relationship -> Latest Version -> Trigger Event."""
    import sqlite3
    conn = sqlite3.connect(_current_db_path())
    conn.row_factory = sqlite3.Row

    if cursor is not None:
        row = conn.execute(
            """SELECT trigger_event_id FROM relationship_versions
               WHERE relationship_id = ? AND branch_id = ? AND json_extract(snapshot, '$.chapter') <= ?
               ORDER BY version DESC LIMIT 1""",
            (relationship_id, branch_id, cursor),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT trigger_event_id FROM relationship_versions
               WHERE relationship_id = ? AND branch_id = ?
               ORDER BY version DESC LIMIT 1""",
            (relationship_id, branch_id),
        ).fetchone()
    conn.close()

    if not row or not row["trigger_event_id"]:
        return None
    return _get_event(row["trigger_event_id"])


class DomainType(Enum):
    ENTITY = "entity"
    RELATIONSHIP = "relationship"


@dataclass
class CausalChainResult:
    version: dict | None
    trigger_event: dict | None
    event_path: list[dict]
    depth: int
    truncated: bool
    # M2.11 integration fields (optional for backward compatibility)
    branch_id: str | None = None
    root_event_id: str | None = None


def get_causal_chain(
    domain_type: DomainType,
    object_id: str,
    branch_id: str,
    cursor: int | None = None,
    max_depth: int = 10,
) -> CausalChainResult:
    """Unique entry point for Domain Causal Chain query."""
    trigger_event = None
    version = None

    if domain_type == DomainType.ENTITY:
        trigger_event = resolve_entity_trigger_event(object_id, branch_id, cursor)
    elif domain_type == DomainType.RELATIONSHIP:
        trigger_event = resolve_relationship_trigger_event(object_id, branch_id, cursor)

    if not trigger_event:
        return CausalChainResult(
            version=None,
            trigger_event=None,
            event_path=[],
            depth=0,
            truncated=False,
            branch_id=branch_id,
            root_event_id=None,
        )

    # Traverse from trigger event to root
    path_result = traverse(trigger_event["id"], TraversalMode.PATH, max_depth)

    # Get the version for reference
    version = None
    if domain_type == DomainType.ENTITY:
        import sqlite3
        conn = sqlite3.connect(_current_db_path())
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM entity_versions WHERE entity_id = ? AND branch_id = ? ORDER BY version DESC LIMIT 1",
            (object_id, branch_id),
        ).fetchone()
        conn.close()
        version = dict(row) if row else None

    # Determine root event ID (first in path = root)
    root_event_id = path_result.events[0]["id"] if path_result.events else None

    return CausalChainResult(
        version=version,
        trigger_event=trigger_event,
        event_path=path_result.events,
        depth=len(path_result.events),
        truncated=path_result.truncated,
        branch_id=branch_id,
        root_event_id=root_event_id,
    )


@dataclass
class DescendantsResult:
    event_id: str
    descendant_ids: list[str]
    depth_reached: int
    truncated: bool


def get_descendants(
    event_id: str,
    branch_id: str,
    max_depth: int = 10,
) -> DescendantsResult:
    """Get all descendant events (forward traversal).

    BFS traversal from event_id following parent_event_id links.
    Respects branch_id isolation.
    """
    import sqlite3
    db_path = _current_db_path()
    descendant_ids: list[str] = []
    visited: set[str] = set()
    queue: list[tuple[str, int]] = [(event_id, 0)]
    depth_reached = 0
    truncated = False

    while queue:
        current, depth = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)

        # Query children with branch_id isolation
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id FROM events WHERE parent_event_id = ? AND branch_id = ?",
            (current, branch_id),
        ).fetchall()
        conn.close()

        for row in rows:
            child_id = row["id"]
            if child_id in visited:
                continue
            descendant_ids.append(child_id)
            depth_reached = max(depth_reached, depth + 1)
            if depth + 1 < max_depth:
                queue.append((child_id, depth + 1))
            else:
                truncated = True

    return DescendantsResult(
        event_id=event_id,
        descendant_ids=descendant_ids,
        depth_reached=depth_reached,
        truncated=truncated,
    )


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    evictions: int = 0


@dataclass
class _CacheEntry:
    result: TraversalResult
    hit_count: int = 0
    last_accessed: float = field(default_factory=time.time)


_cache: dict[str, _CacheEntry] = {}
_cache_stats = CacheStats()
MAX_CACHE_SIZE = 1000
CACHE_TTL = 300  # 5 minutes


def get_cached_traversal(event_id: str, mode: TraversalMode, branch_id: str, max_depth: int) -> TraversalResult:
    """Returns cached TraversalResult or computes and caches."""
    cache_key = f"{event_id}:{branch_id}:{mode.value}:{max_depth}"

    if cache_key in _cache:
        entry = _cache[cache_key]
        if time.time() - entry.last_accessed < CACHE_TTL:
            entry.hit_count += 1
            entry.last_accessed = time.time()
            _cache_stats.hits += 1
            return entry.result
        else:
            del _cache[cache_key]
            _cache_stats.evictions += 1

    _cache_stats.misses += 1
    result = traverse(event_id, mode, max_depth)
    _cache[cache_key] = _CacheEntry(result=result)

    # LRU eviction if over limit
    if len(_cache) > MAX_CACHE_SIZE:
        oldest_key = min(_cache, key=lambda k: _cache[k].last_accessed)
        del _cache[oldest_key]
        _cache_stats.evictions += 1

    return result


def invalidate_traversal_cache(event_id: str) -> None:
    """Invalidate cache for event_id and all descendants."""
    keys_to_remove = [k for k in _cache if k.startswith(f"{event_id}:")]
    for key in keys_to_remove:
        del _cache[key]


def get_cache_stats() -> CacheStats:
    """Returns cache statistics."""
    return _cache_stats
