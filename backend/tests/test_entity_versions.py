"""M2.1 entity_versions / entity_branches / entity_tags CRUD 验收测试。

覆盖用户指定的 4 类测试：
1. schema test       — entity_versions / entity_branches 存在（在 test_world_model_schema.py 中）
2. version insert    — create entity → insert v1 → insert v2(parent=v1) → query latest => v2
3. branch fork       — main v3 → create branch(fork_version=v3) → assert branch created
4. rollback safety   — duplicate (entity_id, branch_id, version) 必须失败

额外覆盖：
- snapshot Pydantic 强校验（硬约束 3）
- 防御性编程：无 db 时返回 None/空（硬约束 6）
- 标签 CRUD + 跨实体搜索
- 版本链 parent_version_id 串联
"""
import sqlite3

import pytest

from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.models import EntitySnapshot
from backend.app.world_model.versioning import (
    add_tag,
    create_entity_branch,
    create_version,
    get_entities_by_tag,
    get_entity_branch,
    get_entity_branches,
    get_latest_version,
    get_tags,
    get_version_history,
)


# ============================================================
# 测试夹具：初始化 db + 插入一个实体（满足 FK 约束）
# ============================================================

NOVEL_ID = "test_novel_001"
ENTITY_ID = "char_abc123"


@pytest.fixture
def db_with_entity(tmp_path, monkeypatch):
    """初始化 world_model.db 并插入一个实体（满足 entity_versions.entity_id FK）。"""
    db_path = tmp_path / "test_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="测试小说")
    # 插入实体（满足 entity_versions.entity_id → entities_index.id FK 约束）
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
# 1. version insert test（用户指定）
# ============================================================

def test_version_insert_chain(db_with_entity):
    """version insert test：create entity → v1 → v2(parent=v1) → query latest => v2。

    验证：
    - 版本号自增（v1=1, v2=2）
    - parent_version_id 串联版本链
    - get_latest_version 返回最高版本
    """
    # v1：首版
    v1 = create_version(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 25}},
        change_type="create",
    )
    assert v1.version == 1
    assert v1.parent_version_id is None
    assert v1.snapshot.name == "张三"
    assert v1.snapshot.attributes == {"age": 25}

    # v2：以 v1 为父版本
    v2 = create_version(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 26, "faction": "帝国"}},
        parent_version_id=v1.id,
        change_type="attribute_change",
    )
    assert v2.version == 2
    assert v2.parent_version_id == v1.id
    assert v2.snapshot.attributes == {"age": 26, "faction": "帝国"}

    # 查询最新 → v2
    latest = get_latest_version(NOVEL_ID, ENTITY_ID)
    assert latest is not None
    assert latest.id == v2.id
    assert latest.version == 2


def test_version_history_order(db_with_entity):
    """版本历史按版本号升序返回。"""
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"v": 2}},
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"v": 3}},
    )
    history = get_version_history(NOVEL_ID, ENTITY_ID)
    assert len(history) == 3
    assert [h.version for h in history] == [1, 2, 3]


def test_version_snapshot_pydantic_strong_validation(db_with_entity):
    """硬约束 3：snapshot 必须经 Pydantic 强校验，非法 entity_type 必须拒绝。"""
    with pytest.raises(Exception):  # ValidationError
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_ID,
            snapshot={"name": "张三", "entity_type": "INVALID_TYPE", "attributes": {}},
        )


def test_version_snapshot_rejects_markdown_body(db_with_entity):
    """设计原则：snapshot 禁止存 Markdown 全文（仅存结构化字段）。

    EntitySnapshot extra='forbid' 会拒绝 body/markdown 等多余字段。
    """
    with pytest.raises(Exception):  # ValidationError: extra forbidden
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_ID,
            snapshot={
                "name": "张三",
                "entity_type": "character",
                "attributes": {},
                "body": "# 张三\n全部 markdown 全文...",  # 应被拒绝
            },
        )


# ============================================================
# 2. branch fork test（用户指定）
# ============================================================

def test_branch_fork_from_main_v3(db_with_entity):
    """branch fork test：main v3 → create branch(fork_version=v3) → assert created。

    验证：
    - 实体分支创建成功
    - fork_version_id 正确指向分叉点
    - get_entity_branch 可回查
    """
    # 在 main 分支建到 v3
    v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 25}},
    )
    v2 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 26}},
        parent_version_id=v1.id,
    )
    v3 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"age": 27}},
        parent_version_id=v2.id,
    )
    assert v3.version == 3

    # 从 main v3 分叉出 evil-route 分支
    branch = create_entity_branch(
        novel_id=NOVEL_ID,
        entity_id=ENTITY_ID,
        name="evil-route",
        parent_branch_id="main",
        fork_version_id=v3.id,
    )
    assert branch.id.startswith("ebr_")
    assert branch.name == "evil-route"
    assert branch.parent_branch_id == "main"
    assert branch.fork_version_id == v3.id

    # 回查确认分支已创建
    fetched = get_entity_branch(NOVEL_ID, branch.id)
    assert fetched is not None
    assert fetched.id == branch.id
    assert fetched.fork_version_id == v3.id

    # 实体下分支列表包含新分支
    branches = get_entity_branches(NOVEL_ID, ENTITY_ID)
    assert any(b.id == branch.id for b in branches)


def test_branch_independent_version_sequence(db_with_entity):
    """分支版本号独立：main 有 v1, v2, v3；新分支从 v1 开始独立计数。

    验证 UNIQUE(entity_id, branch_id, version) 中 branch_id 维度隔离。
    """
    # main 分支建 v1
    main_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
    )
    assert main_v1.version == 1

    # 创建实体分支 dark_world
    branch = create_entity_branch(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        name="dark_world", parent_branch_id="main", fork_version_id=main_v1.id,
    )

    # 在 dark_world 分支建 v1（与 main v1 版本号相同但 branch_id 不同 → 不冲突）
    dark_v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID, branch_id=branch.id,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {"alignment": "evil"}},
        parent_version_id=main_v1.id,
        change_type="branch_fork",
    )
    assert dark_v1.version == 1  # 新分支独立从 1 开始
    assert dark_v1.branch_id == branch.id

    # main 分支最新仍是 main_v1
    main_latest = get_latest_version(NOVEL_ID, ENTITY_ID, branch_id="main")
    assert main_latest.id == main_v1.id

    # dark_world 分支最新是 dark_v1
    dark_latest = get_latest_version(NOVEL_ID, ENTITY_ID, branch_id=branch.id)
    assert dark_latest.id == dark_v1.id


# ============================================================
# 3. rollback safety（用户指定）
# ============================================================

def test_duplicate_version_rejected(db_with_entity):
    """rollback safety：duplicate (entity_id, branch_id, version) 必须失败。

    验证 UNIQUE(entity_id, branch_id, version) 约束生效：
    - create_version 自增不会冲突，故用直接 SQL 插入相同版本号触发 IntegrityError
    - 事务 ROLLBACK，db 不留脏数据
    """
    from backend.app.world_model.init_db import get_world_model_db_path

    # 先正常建 v1
    v1 = create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
    )
    assert v1.version == 1

    # 直接用 SQL 插入重复 (entity_id, branch_id, version=1) → UNIQUE 冲突
    conn = sqlite3.connect(str(get_world_model_db_path(NOVEL_ID)))
    conn.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot) "
            "VALUES (?, ?, ?, ?, ?)",
            ("ver_dup000001", ENTITY_ID, "main", 1, "{}"),  # version=1 已存在
        )
    conn.rollback()
    conn.close()

    # 确认 db 没有脏数据：仍只有 1 条版本（v1），脏数据 ver_dup000001 未入库
    history = get_version_history(NOVEL_ID, ENTITY_ID)
    assert len(history) == 1
    assert all(h.id != "ver_dup000001" for h in history)


def test_duplicate_version_via_versioning_wrapped(db_with_entity):
    """rollback safety（经 versioning.py 路径）：UNIQUE 冲突被包装为 ValueError。

    通过 SQL 先插入一条 v1（绕过自增），再调用 create_version 时自增逻辑查到
    max(version)=1，会生成 version=2，不会冲突。所以这里改测「id 主键冲突」
    被 versioning.py 捕获并包装为 ValueError 的路径。
    """
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
        version_id="ver_uniqueid001",
    )
    # 用相同 id 再插 → PRIMARY KEY 冲突 → versioning.py 包装为 ValueError
    with pytest.raises(ValueError):
        create_version(
            novel_id=NOVEL_ID, entity_id=ENTITY_ID,
            snapshot={"name": "张三", "entity_type": "character", "attributes": {"v": 2}},
            version_id="ver_uniqueid001",  # 重复 id
        )


def test_version_id_uniqueness(db_with_entity):
    """版本 id 主键唯一：重复 id 必须失败。"""
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_ID,
        snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
        version_id="ver_unique001",
    )
    # 用相同 id 再插一次 → 主键冲突
    with pytest.raises(ValueError):
        create_version(
            novel_id=NOVEL_ID, entity_id=ENTITY_ID,
            snapshot={"name": "张三", "entity_type": "character", "attributes": {"v": 2}},
            version_id="ver_unique001",  # 重复 id
        )


# ============================================================
# 4. 标签 CRUD + 跨实体搜索
# ============================================================

def test_tag_crud(db_with_entity):
    """标签增查：add_tag → get_tags。"""
    from backend.app.world_model.init_db import get_world_model_db_path

    # 插入第二个实体供跨实体搜索测试
    conn = sqlite3.connect(str(get_world_model_db_path(NOVEL_ID)))
    conn.execute(
        "INSERT INTO entities_index (id, entity_type, name, branch_id) "
        "VALUES ('char_def456', 'character', '李四', 'main')"
    )
    conn.commit()
    conn.close()

    # 给张三打标签
    t1 = add_tag(NOVEL_ID, ENTITY_ID, "背叛者", category="identity", created_by="user")
    t2 = add_tag(NOVEL_ID, ENTITY_ID, "北方势力", category="faction", created_by="agent")
    assert t1.id is not None
    assert t1.tag == "背叛者"
    assert t1.category == "identity"
    assert t1.created_by == "user"

    # 给李四打相同标签
    t3 = add_tag(NOVEL_ID, "char_def456", "背叛者", category="identity", created_by="user")

    # 查张三的标签
    tags = get_tags(NOVEL_ID, ENTITY_ID)
    assert len(tags) == 2
    tag_names = {t.tag for t in tags}
    assert tag_names == {"背叛者", "北方势力"}

    # 跨实体搜索：所有「背叛者」→ 张三 + 李四
    traitors = get_entities_by_tag(NOVEL_ID, "背叛者")
    assert set(traitors) == {ENTITY_ID, "char_def456"}

    # 按 category 过滤
    traitors_identity = get_entities_by_tag(NOVEL_ID, "背叛者", category="identity")
    assert set(traitors_identity) == {ENTITY_ID, "char_def456"}

    # 不存在的 category → 空
    assert get_entities_by_tag(NOVEL_ID, "背叛者", category="nonexistent") == []

    # 不存在的 tag → 空
    assert get_entities_by_tag(NOVEL_ID, "不存在的标签") == []


# ============================================================
# 5. 防御性编程（硬约束 6）
# ============================================================

def test_get_latest_version_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时 get_latest_version 返回 None（不抛异常）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert get_latest_version("no_such_novel", "char_xxx") is None


def test_get_version_history_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时 get_version_history 返回空列表。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert get_version_history("no_such_novel", "char_xxx") == []


def test_get_entity_branches_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时 get_entity_branches 返回空列表。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert get_entity_branches("no_such_novel", "char_xxx") == []


def test_get_tags_no_db(tmp_path, monkeypatch):
    """无 world_model.db 时 get_tags 返回空列表。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    assert get_tags("no_such_novel", "char_xxx") == []


def test_create_version_no_db_raises_meaningful_error(tmp_path, monkeypatch):
    """无 db 时 create_version 抛 RuntimeError 并给出有意义错误（硬约束 9）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: tmp_path / "nonexistent.db",
    )
    with pytest.raises(RuntimeError, match="world_model.db 不存在"):
        create_version(
            novel_id="no_such_novel",
            entity_id="char_xxx",
            snapshot={"name": "x", "entity_type": "character", "attributes": {}},
        )


# ============================================================
# 6. FK 约束：parent_version_id 必须指向真实存在的版本
# ============================================================

def test_parent_version_fk_enforced(db_with_entity):
    """parent_version_id 指向不存在的版本时，FK 约束必须拒绝（PRAGMA foreign_keys=ON）。"""
    with pytest.raises(ValueError, match="外键约束失败|约束失败"):
        create_version(
            novel_id=NOVEL_ID,
            entity_id=ENTITY_ID,
            snapshot={"name": "张三", "entity_type": "character", "attributes": {}},
            parent_version_id="ver_nonexist999",  # 不存在的父版本
        )
