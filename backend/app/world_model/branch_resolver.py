"""分支解析器（M2.2 + M2.8 v1.2 Step 3）。

实现 Git-like ancestor resolution：给定 entity + branch，解析该实体在该分支下的最终状态。

M2.8 v1.2 Step 3 新增：
- get_fork_cursor()：查询分支的 fork_event cursor（fork 元数据解析）

职责边界（SOLID 单一职责）：
- 本模块只做「分支继承链解析 + snapshot 字段级合并 + fork 元数据查询」
- 不做 CRUD（versioning.py 负责）
- 不做 merge（M3 负责，需 conflict detection / field ownership / AI 修改来源）

算法（与用户设计一致）：
```
Vault Markdown → Parser → Entity → EntitySnapshot → Version Graph
                                                        ↓
                                                 branch_resolver
                                                        ↓
                                              resolved EntitySnapshot
```

resolve_entity_version 流程：
1. get_version_chain 沿 parent_version_id 跨分支遍历，收集祖先版本
2. 按「祖先优先」合并 snapshots：最旧版本=base，逐层叠加新版本 override
3. 字段级合并：attributes 深合并（非整对象替换），name/entity_type override 优先

防循环：
- get_branch_chain 沿 parent_branch_id 遍历，visited set 检测分支环
- get_version_chain 沿 parent_version_id 遍历，visited set 检测版本环
- 检测到循环抛 BranchCycleError（数据库污染防御，避免无限递归）

硬约束：
- 无 db / 无版本时返回 None/空列表（硬约束 6）
- snapshot 合并结果经 Pydantic 强校验（硬约束 3）
- 异常记录日志并抛出有意义错误（硬约束 9）

导入约定（双上下文兼容，与 api.py/versioning.py 一致）：
- 测试：python -m pytest → 包名 backend.app.world_model
- 运行：uvicorn app.main:app → 包名 app.world_model
"""
import logging
import sqlite3

from . import init_db
from .models import EntitySnapshot, EntityVersion
from .versioning import _get_conn, _row_to_version

logger = logging.getLogger(__name__)


class BranchCycleError(Exception):
    """分支或版本 ancestry 出现循环（A→B→A）。

    通常由数据库污染（手动 SQL 构造环）导致，resolver 必须检测并拒绝，
    否则会导致无限递归。
    """


# ============================================================
# T1: Branch ancestry resolver
# ============================================================


def _get_branch_parent(novel_id: str, branch_id: str) -> str | None:
    """获取分支的父分支 id（多态查询 entity_branches → world_branches）。

    entity_branches.parent_branch_id 可指向 world_branches.id（如 'main'）或
    entity_branches.id（'ebr_xxx'）；world_branches.parent_branch_id 指向另一
    world_branches.id。先查 entity_branches，未命中再查 world_branches。

    返回 None 表示：分支不存在，或已到达 root（parent_branch_id 为 NULL）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        # 先查 entity_branches（实体级分支）
        row = conn.execute(
            "SELECT parent_branch_id FROM entity_branches WHERE id=?",
            (branch_id,),
        ).fetchone()
        if row is not None:
            return row["parent_branch_id"]
        # 再查 world_branches（世界级分支）
        row = conn.execute(
            "SELECT parent_branch_id FROM world_branches WHERE id=?",
            (branch_id,),
        ).fetchone()
        if row is not None:
            return row["parent_branch_id"]
        return None  # 分支不存在于任何表
    finally:
        conn.close()


def get_branch_chain(novel_id: str, branch_id: str) -> list[str]:
    """获取分支继承链（从当前分支到 root）。

    例如 dark_future → dark_world → main，返回
    ["ebr_darkfuture", "ebr_darkworld", "main"]。

    多态遍历 entity_branches.parent_branch_id 与 world_branches.parent_branch_id。
    root（如 'main'）的 parent_branch_id 为 NULL，遍历终止。

    防循环：visited set 检测环，遇循环抛 BranchCycleError。

    无 db 或分支不存在时返回 [branch_id]（防御性，硬约束 6）。
    """
    chain: list[str] = []
    visited: set[str] = set()
    current: str | None = branch_id
    while current is not None:
        if current in visited:
            raise BranchCycleError(
                f"分支 ancestry 循环: {' -> '.join(chain)} -> {current}"
            )
        visited.add(current)
        chain.append(current)
        current = _get_branch_parent(novel_id, current)
    return chain


# ============================================================
# T1.5: Fork cursor resolver（M2.8 v1.2 Step 3）
# ============================================================


def get_fork_cursor(novel_id: str, branch_id: str) -> int | None:
    """查询分支的 fork event cursor（M2.8 v1.2 Step 3）。

    查询 entity_branches / world_branches 的 fork_event_id，
    然后查找对应 event 的 event_sequence 作为 fork cursor。

    职责边界：
    - 仅查询 fork 元数据
    - 不负责 snapshot 查询、fallback、replay

    参数：
    - novel_id: 小说 id
    - branch_id: 分支 id

    返回：
    - int: fork_event 的 event_sequence
    - None: 分支不存在、无 fork_event_id、或对应 event 无 event_sequence
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return None
    try:
        # 先查 entity_branches
        row = conn.execute(
            "SELECT fork_event_id FROM entity_branches WHERE id = ?",
            (branch_id,),
        ).fetchone()
        if row is None:
            # 再查 world_branches
            row = conn.execute(
                "SELECT fork_event_id FROM world_branches WHERE id = ?",
                (branch_id,),
            ).fetchone()

        if row is None or row["fork_event_id"] is None:
            logger.debug(
                f"[branch_resolver] 无 fork_event_id novel={novel_id} "
                f"branch={branch_id}"
            )
            return None

        fork_event_id = row["fork_event_id"]

        # 查找 event 的 event_sequence
        evt_row = conn.execute(
            "SELECT event_sequence FROM events WHERE id = ?",
            (fork_event_id,),
        ).fetchone()

        if evt_row is None or evt_row["event_sequence"] is None:
            logger.warning(
                f"[branch_resolver] fork_event 无 event_sequence "
                f"novel={novel_id} branch={branch_id} "
                f"fork_event_id={fork_event_id}"
            )
            return None

        fork_cursor = evt_row["event_sequence"]
        logger.debug(
            f"[branch_resolver] get_fork_cursor novel={novel_id} "
            f"branch={branch_id} fork_cursor={fork_cursor}"
        )
        return fork_cursor

    finally:
        conn.close()


# ============================================================
# T2: Version chain resolver
# ============================================================


def get_version_chain(
    novel_id: str,
    entity_id: str,
    branch_id: str,
    version: int | None = None,
) -> list[EntityVersion]:
    """获取版本继承链（沿 parent_version_id 向上遍历，跨分支）。

    如果 version=None，从 branch_id 的最新版本开始。
    返回 [v_n, v_{n-1}, ..., v1]（从最新到最旧）。

    跨分支：parent_version_id 可指向另一分支的版本（fork 点），遍历自然跨越分支。
    例如 dark_world v1 的 parent_version_id = main v3，链为
    [dark_world:v1, main:v3, main:v2, main:v1]。

    防循环：visited set 检测环，遇循环抛 BranchCycleError。

    无 db / 无版本时返回空列表（硬约束 6）。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        return []
    try:
        # 确定起始版本
        if version is None:
            row = conn.execute(
                "SELECT * FROM entity_versions "
                "WHERE entity_id=? AND branch_id=? "
                "ORDER BY version DESC LIMIT 1",
                (entity_id, branch_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM entity_versions "
                "WHERE entity_id=? AND branch_id=? AND version=?",
                (entity_id, branch_id, version),
            ).fetchone()
        if row is None:
            return []

        chain: list[EntityVersion] = []
        visited: set[str] = set()
        current_id: str | None = row["id"]
        while current_id is not None:
            if current_id in visited:
                raise BranchCycleError(
                    f"版本 ancestry 循环: {current_id} (chain={[v.id for v in chain]})"
                )
            visited.add(current_id)
            v_row = conn.execute(
                "SELECT * FROM entity_versions WHERE id=?", (current_id,)
            ).fetchone()
            if v_row is None:
                break  # parent_version_id 指向不存在的版本（脏数据），防御性终止
            chain.append(_row_to_version(v_row))
            current_id = v_row["parent_version_id"]
        return chain
    except BranchCycleError:
        raise  # 循环错误必须向上抛
    except Exception as e:
        logger.error(f"[branch_resolver] get_version_chain 失败: {e}")
        return []  # 其他错误防御性返回空（硬约束 6）
    finally:
        conn.close()


# ============================================================
# T3: Snapshot merge + resolve
# ============================================================


def _merge_snapshots(
    base: EntitySnapshot, override: EntitySnapshot
) -> EntitySnapshot:
    """字段级合并 snapshot（attributes 深合并，非整对象替换）。

    规则：
    - name: override 优先（EntitySnapshot 必填，始终有值）
    - entity_type: override 优先
    - attributes: 深合并（override 的 key 茂 base 的 key，仅一层 dict 合并）

    示例：
      base:     {name:"张三", entity_type:"character", attributes:{age:20, camp:"帝国"}}
      override: {name:"张三", entity_type:"character", attributes:{age:35}}
      result:   {name:"张三", entity_type:"character", attributes:{age:35, camp:"帝国"}}

    注意：不递归合并嵌套 dict（attributes 的值可能是 list/str/number，非 dict）。
    嵌套 dict 合并留待 M3 merge 阶段实现（需 conflict detection）。
    """
    merged_attrs = {**base.attributes, **override.attributes}
    return EntitySnapshot(
        name=override.name,
        entity_type=override.entity_type,
        attributes=merged_attrs,
    )


def resolve_entity_version(
    novel_id: str,
    entity_id: str,
    branch_id: str = "main",
    version: int | None = None,
) -> EntitySnapshot | None:
    """解析实体在指定分支下的最终状态（Git-like ancestor resolution）。

    算法：
    1. get_version_chain 沿 parent_version_id 跨分支收集祖先版本
    2. 按「祖先优先」合并 snapshots：最旧版本=base，逐层叠加新版本 override
    3. 字段级合并：attributes 深合并，name/entity_type override 优先

    参数：
    - entity_id: 实体 id（如 'char_abc123'）
    - branch_id: 分支 id（如 'main' 或 'ebr_xxx'）
    - version: 指定版本号（int），None=取 branch_id 下最新版本

    返回合并后的 EntitySnapshot；无版本返回 None（硬约束 6）。

    示例：
      main v1: {age:20, camp:"帝国"}
      main v2: {age:25}             # override age
      dark v1: {age:35}             # fork from main v2, override age
      resolve(entity, dark) → {age:35, camp:"帝国"}  # dark v1 + main v2 + main v1 合并
    """
    chain = get_version_chain(novel_id, entity_id, branch_id, version)
    if not chain:
        return None
    # chain 是 [newest, ..., oldest]，合并时 oldest=base，向 newest 方向叠加
    resolved = chain[-1].snapshot  # base = 最旧版本
    for v in reversed(chain[:-1]):  # 从次旧到最新逐层 override
        resolved = _merge_snapshots(resolved, v.snapshot)
    return resolved


__all__ = [
    "BranchCycleError",
    "get_branch_chain",
    "get_fork_cursor",
    "get_version_chain",
    "resolve_entity_version",
]
