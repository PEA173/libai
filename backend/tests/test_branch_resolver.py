"""M2.2 branch_resolver 验收测试。

覆盖用户指定的 4 类测试：
1. 基础继承    — main v1 → dark fork(main v1) → dark v1 修改 age → resolve dark
2. 多级继承    — main → dark → dark_future，验证 ancestry 链与字段合并
3. 循环保护    — A parent B, B parent A → BranchCycleError
4. 不存在版本  — resolve 返回 None（硬约束 6）

额外覆盖：
- 版本链跨分支遍历（parent_version_id 跨 branch）
- snapshot 字段级深合并（attributes 不整对象替换）
- branch chain 正确性（多态引用 entity_branches → world_branches）
- 防御性编程（无 db 返回 None/空）
- version ancestry 循环保护
"""
import sqlite3

import pytest

from backend.app.world_model.branch_resolver import (
    BranchCycleError,
    _merge_snapshots,
    get_branch_chain,
    get_version_chain,
    resolve_entity_version,
)
from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.models import EntitySnapshot
from backend.app.world_model.versioning import (
    create_entity_branch,
    create_version,
)

NOVEL_ID = "test_novel_001"
ENTITY_ID = "char_abc123"


# ============================================================
# 测试夹具
# ============================================================

@pytest.fixture
def db_with_entity(tmp_path, monkeypatch):
    """初始化 world_model.db 并插入一个实体（满足 FK 约束）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id) "
        "VALUES (?, 'character', '张三', 'main')",
        (ENTITY_ID,),
    )
    conn.commit()
    conn.close()
    return db_path


# ============================================================
# 1. 基础继承（用户指定）
# ============================================================

def test_basic_inheritance(db_with_entity):
    """基础继承：main v1 → dark fork(main v1) → dark v1 修改 age。

    expect: age=35（dark override），camp="帝国"（main 继承），name="张三"（继承）
    """
    # main v1: 设 age=20, camp="帝国"
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 20, "camp": "帝国"}},
        change_type="create",
    )
    # dark_world 分支 fork from main v1
    dark_branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark_world", parent_branch_id="main", fork_version_id=main_v1.id,
    )
    # dark_world v1: 修改 age，不指定 camp（应继承 main 的 camp）
    dark_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=dark_branch.id,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 35}},
        parent_version_id=main_v1.id,
        change_type="branch_fork",
    )

    # resolve dark_world → 合并 main v1 + dark v1
    resolved = resolve_entity_version(NOVEL_ID, ENTITY_ID, dark_branch.id)
    assert resolved is not None
    assert resolved.name == "张三"           # 继承
    assert resolved.entity_type == "character"
    assert resolved.attributes["age"] == 35  # dark override
    assert resolved.attributes["camp"] == "帝国"  # main 继承

    # resolve main → 只有 main v1
    main_resolved = resolve_entity_version(NOVEL_ID, ENTITY_ID, "main")
    assert main_resolved is not None
    assert main_resolved.attributes["age"] == 20
    assert main_resolved.attributes["camp"] == "帝国"


# ============================================================
# 2. 多级继承（用户指定）
# ============================================================

def test_multi_level_inheritance(db_with_entity):
    """多级继承：main → dark → dark_future。

    main v1:    {age:20}
    dark v1:    {camp:"帝国"}        fork from main v1
    dark_future v1: {age:35}        fork from dark v1

    resolve dark_future → {age:35, camp:"帝国"}
    验证三层 ancestry 链与字段合并。
    """
    # main v1
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 20}},
    )
    # dark 分支 fork from main v1
    dark_branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark", parent_branch_id="main", fork_version_id=main_v1.id,
    )
    # dark v1: 添加 camp
    dark_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=dark_branch.id,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"camp": "帝国"}},
        parent_version_id=main_v1.id,
        change_type="branch_fork",
    )
    # dark_future 分支 fork from dark v1
    dark_future_branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark_future", parent_branch_id=dark_branch.id,
        fork_version_id=dark_v1.id,
    )
    # dark_future v1: 修改 age
    dark_future_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=dark_future_branch.id,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 35}},
        parent_version_id=dark_v1.id,
        change_type="branch_fork",
    )

    # resolve dark_future → 合并 main v1 + dark v1 + dark_future v1
    resolved = resolve_entity_version(NOVEL_ID, ENTITY_ID, dark_future_branch.id)
    assert resolved is not None
    assert resolved.attributes["age"] == 35       # dark_future override
    assert resolved.attributes["camp"] == "帝国"   # dark override（main 无此字段）

    # 验证 branch chain: [dark_future, dark, main]
    chain = get_branch_chain(NOVEL_ID, dark_future_branch.id)
    assert chain == [dark_future_branch.id, dark_branch.id, "main"]

    # 验证 version chain 跨分支: [dark_future v1, dark v1, main v1]
    vchain = get_version_chain(NOVEL_ID, ENTITY_ID, dark_future_branch.id)
    assert len(vchain) == 3
    assert vchain[0].id == dark_future_v1.id
    assert vchain[1].id == dark_v1.id
    assert vchain[2].id == main_v1.id


# ============================================================
# 3. 循环保护（用户指定）
# ============================================================

def test_branch_cycle_detection(db_with_entity):
    """循环保护：A parent B, B parent A → BranchCycleError，不死循环。"""
    from backend.app.world_model.init_db import get_world_model_db_path

    # 直接 SQL 构造循环（绕过 create_entity_branch 的正常流程）
    conn = sqlite3.connect(str(get_world_model_db_path(NOVEL_ID)))
    conn.execute(
        "INSERT INTO entity_branches (id, entity_id, name, parent_branch_id) "
        "VALUES ('ebr_a001', ?, 'A', 'ebr_b001')",
        (ENTITY_ID,),
    )
    conn.execute(
        "INSERT INTO entity_branches (id, entity_id, name, parent_branch_id) "
        "VALUES ('ebr_b001', ?, 'B', 'ebr_a001')",
        (ENTITY_ID,),
    )
    conn.commit()
    conn.close()

    # 从 A 开始遍历 → 应检测到环并抛 BranchCycleError
    with pytest.raises(BranchCycleError, match="循环"):
        get_branch_chain(NOVEL_ID, "ebr_a001")

    # 从 B 开始也同样
    with pytest.raises(BranchCycleError, match="循环"):
        get_branch_chain(NOVEL_ID, "ebr_b001")


def test_version_cycle_detection(db_with_entity):
    """版本 ancestry 循环保护：v1 parent v2, v2 parent v1 → BranchCycleError。"""
    from backend.app.world_model.init_db import get_world_model_db_path

    # 直接 SQL 构造版本循环（绕过 create_version 的自增逻辑）
    conn = sqlite3.connect(str(get_world_model_db_path(NOVEL_ID)))
    conn.execute(
        "INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, parent_version_id) "
        "VALUES ('ver_cyc001', ?, 'main', 1, ?, 'ver_cyc002')",
        (ENTITY_ID, '{"name":"x","entity_type":"character","attributes":{}}'),
    )
    conn.execute(
        "INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, parent_version_id) "
        "VALUES ('ver_cyc002', ?, 'main', 2, ?, 'ver_cyc001')",
        (ENTITY_ID, '{"name":"x","entity_type":"character","attributes":{}}'),
    )
    conn.commit()
    conn.close()

    # get_version_chain 应检测到环
    with pytest.raises(BranchCycleError, match="循环"):
        get_version_chain(NOVEL_ID, ENTITY_ID, "main")

    # resolve 也应抛 BranchCycleError（不返回 None，因为这是数据污染而非缺失）
    with pytest.raises(BranchCycleError):
        resolve_entity_version(NOVEL_ID, ENTITY_ID, "main")


# ============================================================
# 4. 不存在版本（用户指定）
# ============================================================

def test_resolve_nonexistent_returns_none(db_with_entity):
    """不存在版本时 resolve 返回 None（硬约束 6）。"""
    # 实体存在但无版本
    assert resolve_entity_version(NOVEL_ID, ENTITY_ID, "main") is None

    # 不存在的实体
    assert resolve_entity_version(NOVEL_ID, "char_nonexist", "main") is None

    # 不存在的分支
    assert resolve_entity_version(NOVEL_ID, ENTITY_ID, "ebr_nonexist") is None

    # 指定不存在的版本号
    assert resolve_entity_version(NOVEL_ID, ENTITY_ID, "main", version=99) is None


def test_get_version_chain_nonexistent_returns_empty(db_with_entity):
    """不存在版本时 get_version_chain 返回空列表。"""
    assert get_version_chain(NOVEL_ID, ENTITY_ID, "main") == []
    assert get_version_chain(NOVEL_ID, "char_nonexist", "main") == []
    assert get_version_chain(NOVEL_ID, ENTITY_ID, "main", version=99) == []


# ============================================================
# 5. 版本链跨分支遍历
# ============================================================

def test_version_chain_cross_branch(db_with_entity):
    """版本链跨分支：dark v1 → main v2 → main v1（via parent_version_id）。"""
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 20}},
    )
    main_v2 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 25}},
        parent_version_id=main_v1.id,
    )
    dark_branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark", parent_branch_id="main", fork_version_id=main_v2.id,
    )
    dark_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=dark_branch.id,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 35}},
        parent_version_id=main_v2.id,
        change_type="branch_fork",
    )

    # dark 的版本链：[dark v1, main v2, main v1]（跨分支）
    chain = get_version_chain(NOVEL_ID, ENTITY_ID, dark_branch.id)
    assert len(chain) == 3
    assert chain[0].id == dark_v1.id
    assert chain[1].id == main_v2.id
    assert chain[2].id == main_v1.id

    # main 的版本链：[main v2, main v1]（同分支）
    main_chain = get_version_chain(NOVEL_ID, ENTITY_ID, "main")
    assert len(main_chain) == 2
    assert main_chain[0].id == main_v2.id
    assert main_chain[1].id == main_v1.id

    # 指定版本号：main v1
    v1_chain = get_version_chain(NOVEL_ID, ENTITY_ID, "main", version=1)
    assert len(v1_chain) == 1
    assert v1_chain[0].id == main_v1.id


def test_resolve_with_version_chain_merge(db_with_entity):
    """resolve 跨分支版本链合并：base + override 字段级叠加。"""
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 20, "camp": "帝国"}},
    )
    main_v2 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 25}},  # override age，camp 继承
        parent_version_id=main_v1.id,
    )
    dark_branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark", parent_branch_id="main", fork_version_id=main_v2.id,
    )
    dark_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=dark_branch.id,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 35, "alignment": "evil"}},  # override age，新增 alignment
        parent_version_id=main_v2.id,
        change_type="branch_fork",
    )

    # resolve dark → 合并 main v1 (base) + main v2 + dark v1
    resolved = resolve_entity_version(NOVEL_ID, ENTITY_ID, dark_branch.id)
    assert resolved is not None
    assert resolved.attributes["age"] == 35        # dark v1 override
    assert resolved.attributes["camp"] == "帝国"    # main v1 base（main v2/dark v1 未覆盖）
    assert resolved.attributes["alignment"] == "evil"  # dark v1 新增

    # resolve main → 合并 main v1 (base) + main v2
    main_resolved = resolve_entity_version(NOVEL_ID, ENTITY_ID, "main")
    assert main_resolved is not None
    assert main_resolved.attributes["age"] == 25   # main v2 override
    assert main_resolved.attributes["camp"] == "帝国"  # main v1 base


# ============================================================
# 6. snapshot 字段级深合并
# ============================================================

def test_snapshot_merge_deep_attributes():
    """snapshot 合并：attributes 深合并，非整对象替换。"""
    base = EntitySnapshot(
        name="张三", entity_type="character",
        attributes={"age": 20, "camp": "帝国"},
    )
    override = EntitySnapshot(
        name="张三", entity_type="character",
        attributes={"age": 35},  # 只覆盖 age，camp 应保留
    )
    merged = _merge_snapshots(base, override)
    assert merged.attributes["age"] == 35       # override 茂
    assert merged.attributes["camp"] == "帝国"   # base 保留
    assert merged.name == "张三"


def test_snapshot_merge_name_override():
    """snapshot 合并：name override 优先（分支可改名）。"""
    base = EntitySnapshot(
        name="张三", entity_type="character", attributes={"age": 20},
    )
    override = EntitySnapshot(
        name="张三(暗黑)", entity_type="character", attributes={"age": 35},
    )
    merged = _merge_snapshots(base, override)
    assert merged.name == "张三(暗黑)"  # override 茂
    assert merged.attributes["age"] == 35


def test_snapshot_merge_empty_override_attributes():
    """snapshot 合并：override attributes 为空时，保留 base 全部。"""
    base = EntitySnapshot(
        name="张三", entity_type="character",
        attributes={"age": 20, "camp": "帝国"},
    )
    override = EntitySnapshot(
        name="张三", entity_type="character", attributes={},
    )
    merged = _merge_snapshots(base, override)
    assert merged.attributes == {"age": 20, "camp": "帝国"}


# ============================================================
# 7. branch chain 正确性
# ============================================================

def test_branch_chain_main_only(db_with_entity):
    """main 分支的 ancestry chain 只有 ['main']（root 无 parent）。"""
    chain = get_branch_chain(NOVEL_ID, "main")
    assert chain == ["main"]


def test_branch_chain_with_entity_branch(db_with_entity):
    """entity_branch 的 ancestry chain 包含 world_branch root。"""
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
    )
    dark = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark", parent_branch_id="main", fork_version_id=main_v1.id,
    )
    chain = get_branch_chain(NOVEL_ID, dark.id)
    assert chain == [dark.id, "main"]


# ============================================================
# 8. 防御性编程（硬约束 6）
# ============================================================

def test_get_branch_chain_no_db(tmp_path, monkeypatch):
    """无 db 时 get_branch_chain 返回 [branch_id]（不抛异常）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    chain = get_branch_chain("no_such_novel", "main")
    assert chain == ["main"]  # 防御性：单元素链


def test_get_version_chain_no_db(tmp_path, monkeypatch):
    """无 db 时 get_version_chain 返回空列表。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert get_version_chain("no_such_novel", "char_x", "main") == []


def test_resolve_no_db_returns_none(tmp_path, monkeypatch):
    """无 db 时 resolve 返回 None。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert resolve_entity_version("no_such_novel", "char_x", "main") is None
