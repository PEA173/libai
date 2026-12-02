"""M2.3-T2 change_processor 验收测试。

覆盖 4 类核心场景 + 边界 + 防御性编程：
1. created   — 新文件 → v1（change_type='create'）
2. modified  — 实质变化 → v2（change_type='attribute_change'）；无实质变化（只改注释）→ 跳过版本
3. deleted   — 删除 → delete 版本（attributes={'status':'deleted'}）+ 软删除 index
4. moved     — 移动 → 更新 file_path，不创建版本

额外覆盖：
- 事务原子性（索引层 + 版本层同进同出，失败 ROLLBACK 无脏数据）
- EventBus 发布 EntityVersionCreatedEvent（M2.5 预留）
- 批量 process_events 异常隔离
- entity_id 解析（frontmatter.id 优先 / 路径生成 / 确定性）
- route_type 路由（entities 版本化 / events+documents 不版本化）
- 防御性编程（无 db / 未知目录 / moved 退化 / modified 首次当 created）
"""
import re
import sqlite3
import time

import pytest
import yaml

from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.change_processor import process_event, process_events
from backend.app.world_model.watcher import (
    EventBus,
    EntityVersionCreatedEvent,
    WorldChangeEvent,
)


# ============================================================
# 测试夹具
# ============================================================

NOVEL_ID = "test_novel_001"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """初始化 world_model.db + 创建空 vault 目录。

    monkeypatch change_processor 命名空间下的 init_db.get_world_model_db_path
    和 get_vault_dir 到 tmp_path 子路径（双上下文兼容）。
    """
    db_path = tmp_path / "test_world_model.db"
    vault_path = tmp_path / "vault"
    vault_path.mkdir()
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.get_vault_dir",
        lambda nid: vault_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="测试小说")
    return db_path, vault_path


def _write_md(vault_path, rel_path, fm_dict, body=""):
    """写一个 Markdown 文件（frontmatter + body），返回绝对路径。"""
    abs_path = vault_path / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    fm = yaml.dump(fm_dict, allow_unicode=True, sort_keys=False, default_flow_style=False)
    content = f"---\n{fm}---\n{body}"
    abs_path.write_text(content, encoding="utf-8")
    return abs_path


def _count_versions(db_path, entity_id=None):
    """查 entity_versions 行数（可按 entity_id 过滤）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        if entity_id:
            row = conn.execute(
                "SELECT COUNT(*) FROM entity_versions WHERE entity_id=?", (entity_id,)
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM entity_versions").fetchone()
        return row[0]
    finally:
        conn.close()


# ============================================================
# 1. created 流程
# ============================================================


def test_created_generates_v1(setup):
    """created → v1, change_type='create', attributes 含业务字段。"""
    db_path, vault_path = setup
    abs_path = _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三", "age": 25},
        body="## 经历\n张三的故事",
    )
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    v = process_event(ev)
    assert v is not None
    assert v.version == 1
    assert v.change_type == "create"
    assert v.snapshot.name == "张三"
    assert v.snapshot.entity_type == "character"
    assert v.snapshot.attributes["age"] == 25
    assert v.parent_version_id is None

    # entities_index 有记录
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT id, name, entity_type FROM entities_index WHERE id=?", ("char_aaa111",)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[1] == "张三"


def test_frontmatter_id_preferred(setup):
    """entity_id 来源：frontmatter.id 优先。"""
    _, vault_path = setup
    _write_md(
        vault_path, "02_人物/张三.md",
        {"id": "char_xyz789", "entity_type": "character", "name": "张三"},
    )
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/张三.md", "created", time.time())
    v = process_event(ev)
    assert v is not None
    assert v.entity_id == "char_xyz789"


def test_no_frontmatter_id_path_generated(setup):
    """entity_id 来源：无 frontmatter.id 时路径确定性生成。"""
    db_path, vault_path = setup
    abs_path = _write_md(
        vault_path, "02_人物/无名.md",
        {"entity_type": "character", "name": "无名氏"},  # 无 id
    )
    ev1 = WorldChangeEvent(NOVEL_ID, "02_人物/无名.md", "created", time.time())
    v1 = process_event(ev1)
    assert v1 is not None
    # 匹配 char_{md5[:12]} 格式
    assert re.match(r"^char_[a-f0-9]{12}$", v1.entity_id), f"非法 id: {v1.entity_id}"

    # 同文件 modified 时 entity_id 不变（确定性）
    _write_md(
        vault_path, "02_人物/无名.md",
        {"entity_type": "character", "name": "无名氏", "age": 30},
    )
    ev2 = WorldChangeEvent(NOVEL_ID, "02_人物/无名.md", "modified", time.time())
    v2 = process_event(ev2)
    assert v2 is not None
    assert v2.entity_id == v1.entity_id  # 确定性：同路径同 id


# ============================================================
# 2. modified 流程
# ============================================================


def test_modified_with_attribute_change_generates_v2(setup):
    """modified 实质变化 → v2, change_type='attribute_change', parent=v1。"""
    _, vault_path = setup
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三", "age": 25},
    )
    ev1 = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    v1 = process_event(ev1)
    assert v1.version == 1

    # 修改 age 25 → 26（attributes 实质变化）
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三", "age": 26},
    )
    ev2 = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "modified", time.time())
    v2 = process_event(ev2)
    assert v2 is not None
    assert v2.version == 2
    assert v2.change_type == "attribute_change"
    assert v2.parent_version_id == v1.id
    assert v2.snapshot.attributes["age"] == 26


def test_modified_no_substantive_change_skips_version(setup):
    """modified 无实质变化（只改 body 注释）→ 不生成版本；索引层 content_hash 更新。"""
    db_path, vault_path = setup
    abs_path = _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三", "age": 25},
        body="## 经历\n张三的故事",
    )
    ev1 = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    v1 = process_event(ev1)
    assert v1 is not None

    # 只改 body 注释，attributes 不变
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三", "age": 25},
        body="## 经历\n张三的故事 <!-- 改了注释 -->",
    )
    ev2 = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "modified", time.time())
    v2 = process_event(ev2)
    assert v2 is None  # 无实质变化，跳过版本

    # entity_versions 仍 1 条
    assert _count_versions(db_path, "char_aaa111") == 1

    # 但 file_index.content_hash 已更新（索引层更新了，用户冻结点 4）
    from backend.app.world_model.indexer import _compute_content_hash
    expected_hash = _compute_content_hash(abs_path)
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT content_hash FROM file_index WHERE file_path=?", (str(abs_path),)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == expected_hash  # 索引层 hash 反映最新文件内容


def test_modified_first_time_treated_as_created(setup):
    """modified 无前置 created（异常但容错）→ 当 created 处理。"""
    _, vault_path = setup
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
    )
    # 直接发 modified（无前置 created）
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "modified", time.time())
    v = process_event(ev)
    assert v is not None
    assert v.version == 1
    assert v.change_type == "create"  # 容错：当 created 处理


# ============================================================
# 3. deleted 流程
# ============================================================


def test_deleted_generates_delete_version(setup):
    """deleted → delete 版本（attributes={'status':'deleted'}）+ 软删除 index。"""
    db_path, vault_path = setup
    abs_path = _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
    )
    process_event(WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time()))

    # 删除文件
    abs_path.unlink()
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "deleted", time.time())
    v = process_event(ev)
    assert v is not None
    assert v.change_type == "delete"
    assert v.snapshot.attributes == {"status": "deleted"}
    assert v.snapshot.name == "张三"  # 保留原 name
    assert v.snapshot.entity_type == "character"

    # entities_index 软删除（行仍在，status='deleted'）
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT status FROM entities_index WHERE id=?", ("char_aaa111",)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "deleted"

    # file_index 该 path 已清理
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT 1 FROM file_index WHERE file_path=?", (str(abs_path),)
    ).fetchone()
    conn.close()
    assert row is None

    # entity_versions 有 2 条（create + delete），历史保留
    assert _count_versions(db_path, "char_aaa111") == 2


def test_deleted_unindexed_file_returns_none(setup):
    """删除未索引过的文件 → 无需处理，返回 None。"""
    _, vault_path = setup
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "deleted", time.time())
    v = process_event(ev)
    assert v is None


# ============================================================
# 4. moved 流程
# ============================================================


def test_moved_updates_file_path_no_version(setup):
    """moved → 更新 file_path，不创建版本（content_hash 不变）。"""
    db_path, vault_path = setup
    _write_md(
        vault_path, "02_人物/old_name.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
        body="张三的内容",
    )
    process_event(WorldChangeEvent(NOVEL_ID, "02_人物/old_name.md", "created", time.time()))
    assert _count_versions(db_path, "char_aaa111") == 1

    # 移动：删旧建新（同内容）
    old_abs = vault_path / "02_人物" / "old_name.md"
    new_abs = vault_path / "02_人物" / "new_name.md"
    new_abs.write_text(old_abs.read_text(encoding="utf-8"), encoding="utf-8")
    old_abs.unlink()

    ev = WorldChangeEvent(
        NOVEL_ID, "02_人物/new_name.md", "moved", time.time(),
        old_path="02_人物/old_name.md",
    )
    v = process_event(ev)
    assert v is None  # moved 不创建版本

    # entity_versions 仍 1 条
    assert _count_versions(db_path, "char_aaa111") == 1

    # file_index 有 new_path 无 old_path
    conn = sqlite3.connect(str(db_path))
    old_row = conn.execute(
        "SELECT 1 FROM file_index WHERE file_path=?", (str(old_abs),)
    ).fetchone()
    new_row = conn.execute(
        "SELECT 1 FROM file_index WHERE file_path=?", (str(new_abs),)
    ).fetchone()
    ent_row = conn.execute(
        "SELECT file_path FROM entities_index WHERE id=?", ("char_aaa111",)
    ).fetchone()
    conn.close()
    assert old_row is None
    assert new_row is not None
    assert ent_row[0] == str(new_abs)  # entities_index.file_path 已更新


def test_moved_unknown_old_path_degrades_to_created(setup):
    """moved old_path 未索引过 → 退化为 created 流程。"""
    db_path, vault_path = setup
    _write_md(
        vault_path, "02_人物/new_name.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
    )
    ev = WorldChangeEvent(
        NOVEL_ID, "02_人物/new_name.md", "moved", time.time(),
        old_path="02_人物/old_name.md",  # old_path 未索引过
    )
    v = process_event(ev)
    assert v is not None
    assert v.change_type == "create"  # 退化为 created
    assert v.version == 1


# ============================================================
# 5. 批量 + 事务原子性
# ============================================================


def test_process_events_batch(setup):
    """批量 process_events：3 个 created → 3 个 v1。"""
    _, vault_path = setup
    for i in range(3):
        _write_md(
            vault_path, f"02_人物/char_{i:03d}.md",
            {"id": f"char_{i:03d}", "entity_type": "character", "name": f"人物{i}"},
        )
    events = [
        WorldChangeEvent(NOVEL_ID, f"02_人物/char_{i:03d}.md", "created", time.time())
        for i in range(3)
    ]
    results = process_events(events)
    assert len(results) == 3
    for v in results:
        assert v.version == 1
        assert v.change_type == "create"


def test_process_events_isolates_single_failure(setup, monkeypatch):
    """批量异常隔离：[正常, 非法 frontmatter, 正常] → 2 个成功。"""
    _, vault_path = setup
    # 正常文件 1
    _write_md(
        vault_path, "02_人物/char_001.md",
        {"id": "char_001", "entity_type": "character", "name": "张三"},
    )
    # 非法 entity_type 文件 2
    _write_md(
        vault_path, "02_人物/char_002.md",
        {"id": "char_002", "entity_type": "INVALID_TYPE", "name": "李四"},
    )
    # 正常文件 3
    _write_md(
        vault_path, "02_人物/char_003.md",
        {"id": "char_003", "entity_type": "character", "name": "王五"},
    )
    events = [
        WorldChangeEvent(NOVEL_ID, "02_人物/char_001.md", "created", time.time()),
        WorldChangeEvent(NOVEL_ID, "02_人物/char_002.md", "created", time.time()),
        WorldChangeEvent(NOVEL_ID, "02_人物/char_003.md", "created", time.time()),
    ]
    results = process_events(events)
    # 文件 2 因 Pydantic 校验失败被隔离，文件 1 和 3 成功
    assert len(results) == 2
    success_ids = {v.entity_id for v in results}
    assert success_ids == {"char_001", "char_003"}


def test_transaction_rollback_on_version_failure(setup, monkeypatch):
    """硬约束 2：事务中 versioning 失败 → ROLLBACK，entities_index 无脏数据。"""
    db_path, vault_path = setup
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
    )

    # mock create_version_with_conn 抛异常
    def boom(*args, **kwargs):
        raise RuntimeError("模拟版本创建失败")
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.versioning.create_version_with_conn",
        boom,
    )

    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    with pytest.raises(RuntimeError, match="模拟版本创建失败"):
        process_event(ev)

    # rollback 验证：entities_index 不应有 char_aaa111（_index_entity_layer 写入但被 rollback）
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT id FROM entities_index WHERE id=?", ("char_aaa111",)
    ).fetchone()
    conn.close()
    assert row is None  # 脏数据已 rollback


# ============================================================
# 6. EventBus 发布（M2.5 预留）
# ============================================================


def test_event_bus_publishes_entity_version_created_event(setup):
    """created + EventBus + subscribe → handler 收到 EntityVersionCreatedEvent。"""
    _, vault_path = setup
    _write_md(
        vault_path, "02_人物/char_aaa111.md",
        {"id": "char_aaa111", "entity_type": "character", "name": "张三"},
    )
    bus = EventBus()
    received = []

    def handler(evt: EntityVersionCreatedEvent):
        received.append(evt)

    bus.subscribe(EntityVersionCreatedEvent, handler)

    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    v = process_event(ev, event_bus=bus)

    assert v is not None
    assert len(received) == 1
    evt = received[0]
    assert evt.entity_id == v.entity_id
    assert evt.version_id == v.id
    assert evt.change_type == v.change_type
    assert evt.branch_id == v.branch_id
    assert evt.version == v.version


# ============================================================
# 7. 路由 + 防御性编程
# ============================================================


def test_process_event_no_db_returns_none(tmp_path, monkeypatch):
    """硬约束 6：无 world_model.db 时返回 None，不抛异常。"""
    db_path = tmp_path / "nonexistent.db"
    vault_path = tmp_path / "vault"
    vault_path.mkdir()
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    monkeypatch.setattr(
        "backend.app.world_model.change_processor.get_vault_dir",
        lambda nid: vault_path,
    )
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_aaa111.md", "created", time.time())
    v = process_event(ev)
    assert v is None  # 无 db 不抛


def test_unknown_dir_skipped(setup):
    """未知目录（route_type=None）→ 跳过，返回 None。"""
    _, vault_path = setup
    _write_md(
        vault_path, "99_未知/x.md",
        {"id": "char_x", "entity_type": "character", "name": "X"},
    )
    ev = WorldChangeEvent(NOVEL_ID, "99_未知/x.md", "created", time.time())
    v = process_event(ev)
    assert v is None


def test_documents_route_type_no_version(setup):
    """06_章节（documents 路由）→ 不创建版本；documents_index 有记录。"""
    db_path, vault_path = setup
    _write_md(
        vault_path, "06_章节/chap_001.md",
        {"id": "chap_001", "doc_type": "chapter", "title": "第一章", "chapter_number": 1},
        body="第一章内容",
    )
    ev = WorldChangeEvent(NOVEL_ID, "06_章节/chap_001.md", "created", time.time())
    v = process_event(ev)
    assert v is None  # documents 不版本化

    # documents_index 有记录
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT id, title FROM documents_index WHERE id=?", ("chap_001",)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[1] == "第一章"


def test_events_route_type_no_version(setup):
    """04_事件（events 路由）→ 不创建版本；events_index 有记录。"""
    db_path, vault_path = setup
    _write_md(
        vault_path, "04_事件/evt_aaa111.md",
        {"id": "evt_aaa111", "name": "初遇", "event_type": "meeting"},
    )
    ev = WorldChangeEvent(NOVEL_ID, "04_事件/evt_aaa111.md", "created", time.time())
    v = process_event(ev)
    assert v is None  # events 不版本化

    # events_index 有记录
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT id, name FROM events_index WHERE id=?", ("evt_aaa111",)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[1] == "初遇"


def test_pydantic_validation_invalid_entity_type(setup):
    """硬约束 3：非法 entity_type → Pydantic 校验失败抛异常。"""
    _, vault_path = setup
    _write_md(
        vault_path, "02_人物/char_bad.md",
        {"id": "char_bad", "entity_type": "INVALID_TYPE", "name": "坏实体"},
    )
    ev = WorldChangeEvent(NOVEL_ID, "02_人物/char_bad.md", "created", time.time())
    with pytest.raises(Exception):  # ValidationError
        process_event(ev)
