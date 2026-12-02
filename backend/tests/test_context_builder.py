"""M2.5-T3 ContextBuilder 测试。

覆盖用例（用户 T3 约束 + spec 验收）：
1. 集成三件套：branch_context_resolver + graph_builder + narrative_fact_compiler
2. 输出 Layer 2 可消费 ContextBundle（settings_text + precision_metadata + projection）
3. 不缓存 / 不失效（无 IO 副作用）
4. 防御性：novel_id 为空 / build_graph 异常 / 空 db → 降级空 bundle
5. 稳定性：相同输入 → 相同 settings_text（context_hash 稳定）
6. version=N 语义：preamble 含 mixed + relationship_history_partial
7. branch fallback：preamble 含 entity_branch_fallback
8. 三级粒度：world / entity / scene
9. novel_id 统一 str（无 int 转换）

验证硬约束：
- 3：Pydantic 强校验（GraphProjection / PrecisionMetadata）
- 6：空 db / 异常降级（不抛中断 Layer 2）
- 9：异常记录日志（不静默）
- M2.5 冻结 1：不新增 AI 层，输出只服务 Layer 2
- M2.5 冻结 5：version=N = Entity Snapshot + Current Relationship Projection
"""
import hashlib
import sqlite3

import pytest

from backend.app.core.ai_context.context_builder import (
    ContextBundle,
    build_context,
)
from backend.app.core.ai_context.precision_metadata import (
    LIMITATION_ENTITY_BRANCH_FALLBACK,
    LIMITATION_RELATIONSHIP_HISTORY_PARTIAL,
)
from backend.app.world_model.init_db import init_world_model_db
from backend.app.world_model.versioning import create_version

NOVEL_ID = "test_novel_cb_001"
ENTITY_A = "char_aaa111"  # 张三
ENTITY_B = "char_bbb222"  # 李四
ENTITY_C = "char_ccc333"  # 王五（将被删除）


# ============================================================
# 测试夹具：init db + 3 实体 + 2 关系 + 多版本（含 delete）
# ============================================================


@pytest.fixture
def db_with_graph(tmp_path, monkeypatch):
    """初始化 db + 3 实体 + 2 关系 + 多版本（含 delete）。

    复用 test_graph_builder.py 的夹具设计，保证 T3 测试与 M2.4 数据契约一致。
    """
    db_path = tmp_path / "test_cb_world_model.db"
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: db_path,
    )
    init_world_model_db(novel_id=NOVEL_ID, novel_name="测试小说")
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    for eid, name in [(ENTITY_A, "张三"), (ENTITY_B, "李四"), (ENTITY_C, "王五")]:
        conn.execute(
            "INSERT INTO entities_index (id, entity_type, name, branch_id, importance, status) "
            "VALUES (?, 'character', ?, 'main', 8, 'alive')",
            (eid, name),
        )
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, strength, "
        "branch_id, start_chapter, end_chapter) VALUES "
        "('rel_001', ?, ?, 'friend', 8.0, 'main', 1, NULL)",
        (ENTITY_A, ENTITY_B),
    )
    conn.execute(
        "INSERT INTO relationships (id, source_id, target_id, relation_type, strength, "
        "branch_id, start_chapter, end_chapter) VALUES "
        "('rel_002', ?, ?, 'rival', 5.0, 'main', 5, 10)",
        (ENTITY_A, ENTITY_C),
    )
    conn.commit()
    conn.close()

    # 多版本
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_A,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 20, "summary": "主角", "status": "alive"}},
        change_type="create",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_A,
        snapshot={"name": "张三", "entity_type": "character",
                  "attributes": {"age": 25, "summary": "主角", "status": "alive"}},
        change_type="attribute_change",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_B,
        snapshot={"name": "李四", "entity_type": "character",
                  "attributes": {"summary": "配角", "status": "alive"}},
        change_type="create",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_C,
        snapshot={"name": "王五", "entity_type": "character",
                  "attributes": {"summary": "反派", "status": "alive"}},
        change_type="create",
    )
    create_version(
        novel_id=NOVEL_ID, entity_id=ENTITY_C,
        snapshot={"name": "王五", "entity_type": "character",
                  "attributes": {"status": "deleted"}},
        change_type="delete",
    )
    return db_path


# ============================================================
# 1. 集成三件套：basic happy path
# ============================================================


def test_build_context_returns_context_bundle(db_with_graph):
    """build_context 返回 ContextBundle 实例（含三个字段）。"""
    bundle = build_context(NOVEL_ID)
    assert isinstance(bundle, ContextBundle)
    assert isinstance(bundle.settings_text, str)
    assert bundle.settings_text  # 非空
    assert bundle.precision_metadata is not None
    assert bundle.projection is not None


def test_build_context_settings_text_contains_preamble_and_facts(db_with_graph):
    """settings_text = preamble + narrative facts（含精度声明 + 实体/关系段）。"""
    bundle = build_context(NOVEL_ID)
    text = bundle.settings_text
    # preamble 段
    assert "## 上下文精度声明" in text
    assert "history_precision: exact" in text
    # narrative facts 段（current 视图：张三 + 李四，王五 deleted 过滤）
    assert "## 实体" in text
    assert "张三" in text
    assert "李四" in text
    assert "## 关系" in text
    assert "友好" in text  # friend → 友好


def test_build_context_current_view_no_limitations(db_with_graph):
    """current 视图：main 分支，无 limitations。"""
    bundle = build_context(NOVEL_ID)
    assert bundle.precision_metadata.history_precision == "exact"
    assert bundle.precision_metadata.limitations == []


# ============================================================
# 2. version=N 语义：mixed + relationship_history_partial
# ============================================================


def test_build_context_version_view_mixed_precision(db_with_graph):
    """version=N → mixed precision + relationship_history_partial limitation。"""
    bundle = build_context(NOVEL_ID, version=1)
    pm = bundle.precision_metadata
    assert pm.history_precision == "mixed"
    assert LIMITATION_RELATIONSHIP_HISTORY_PARTIAL in pm.limitations
    # preamble 含 mixed 声明
    assert "history_precision: mixed" in bundle.settings_text
    assert "非完整世界快照" in bundle.settings_text


def test_build_context_version_view_entity_snapshot(db_with_graph):
    """version=1：张三 age=20（v1 快照），王五 alive 可见。"""
    bundle = build_context(NOVEL_ID, version=1)
    # 张三 age=20（v1），非 v2 的 25
    node_a = next(n for n in bundle.projection.nodes if n.id == ENTITY_A)
    assert node_a.attributes.get("age") == 20
    # 王五 v1 alive 可见（version 视图历史可见）
    assert ENTITY_C in {n.id for n in bundle.projection.nodes}


def test_build_context_version_view_relationship_current_main(db_with_graph):
    """version=N：关系用当前 main（含 friend + rival）。"""
    bundle = build_context(NOVEL_ID, version=1)
    rel_types = {l.relation_type for l in bundle.projection.links}
    assert "friend" in rel_types
    assert "rival" in rel_types  # version 不按 chapter 过滤


# ============================================================
# 3. chapter 视图：chapter precision + 关系按章节过滤
# ============================================================


def test_build_context_chapter_view_chapter_precision(db_with_graph):
    """chapter 视图 → chapter precision，关系按 start/end_chapter 过滤。"""
    bundle = build_context(NOVEL_ID, chapter=3)
    pm = bundle.precision_metadata
    assert pm.history_precision == "chapter"
    assert pm.limitations == []
    # at_chapter=3：rel_001(start=1)包含；rel_002(start=5)排除
    # 但 rel_002 端点王五已删 → 即使章节内也被端点过滤
    rel_types = {l.relation_type for l in bundle.projection.links}
    assert "friend" in rel_types
    assert "rival" not in rel_types


def test_build_context_chapter_view_preamble_includes_explanation(db_with_graph):
    bundle = build_context(NOVEL_ID, chapter=3)
    assert "关系按章节范围过滤" in bundle.settings_text


# ============================================================
# 4. branch fallback：entity_branch_fallback limitation
# ============================================================


def test_build_context_sim_branch_adds_fallback_limitation(db_with_graph):
    """sim_xxx 分支 → fallback + entity_branch_fallback limitation。"""
    bundle = build_context(NOVEL_ID, branch_id="sim_whatif")
    pm = bundle.precision_metadata
    # branch 视图：history_precision=exact（关系合并 overrides），但实体降级 main
    assert pm.history_precision == "exact"
    assert LIMITATION_ENTITY_BRANCH_FALLBACK in pm.limitations
    assert "entity_branch_fallback" in bundle.settings_text


# ============================================================
# 5. 防御性：novel_id 为空 / build_graph 异常 / 空 db
# ============================================================


def test_build_context_empty_novel_id_returns_empty_bundle():
    """novel_id 为空 → 返回空 ContextBundle（不抛异常，硬约束 6）。"""
    bundle = build_context("")
    assert isinstance(bundle, ContextBundle)
    # settings_text 仍含 preamble（默认 current/exact）
    assert "## 上下文精度声明" in bundle.settings_text
    assert "history_precision: exact" in bundle.settings_text
    # projection 为空
    assert bundle.projection.nodes == []
    assert bundle.projection.links == []


def test_build_context_none_novel_id_returns_empty_bundle():
    """novel_id=None → 返回空 ContextBundle（防御性）。"""
    bundle = build_context(None)  # type: ignore[arg-type]
    assert isinstance(bundle, ContextBundle)
    assert bundle.projection.nodes == []


def test_build_context_no_db_returns_empty_with_preamble(tmp_path, monkeypatch):
    """无 world_model.db → 返回空 projection + preamble（硬约束 6）。"""
    monkeypatch.setattr(
        "backend.app.world_model.init_db.get_world_model_db_path",
        lambda nid: tmp_path / "nonexistent.db",
    )
    bundle = build_context("no_such_novel")
    assert bundle.projection.nodes == []
    assert bundle.projection.links == []
    # settings_text 仍含 preamble（current/exact）
    assert "## 上下文精度声明" in bundle.settings_text
    assert bundle.precision_metadata.history_precision == "exact"


def test_build_context_build_graph_runtime_error_degrades(monkeypatch):
    """build_graph 抛 RuntimeError → 降级空 projection，不中断（硬约束 6 + 9）。"""
    def _raise_runtime(*args, **kwargs):
        raise RuntimeError("simulated graph build failure")

    monkeypatch.setattr(
        "backend.app.core.ai_context.context_builder.build_graph",
        _raise_runtime,
    )
    bundle = build_context("any_novel_id")
    # 降级：projection 为空，但 settings_text 仍可生成
    assert bundle.projection.nodes == []
    assert "## 上下文精度声明" in bundle.settings_text


def test_build_context_build_graph_unknown_error_degrades(monkeypatch):
    """build_graph 抛未知异常 → 降级空 projection（硬约束 6 兜底）。"""
    def _raise_value(*args, **kwargs):
        raise ValueError("unexpected error")

    monkeypatch.setattr(
        "backend.app.core.ai_context.context_builder.build_graph",
        _raise_value,
    )
    bundle = build_context("any_novel_id")
    assert bundle.projection.nodes == []
    assert "## 上下文精度声明" in bundle.settings_text


# ============================================================
# 6. 稳定性：相同输入 → 相同 settings_text → 相同 context_hash
# ============================================================


def test_build_context_stable_settings_text(db_with_graph):
    """相同输入 → 相同 settings_text（用户 T1/T3 核心约束）。"""
    b1 = build_context(NOVEL_ID)
    b2 = build_context(NOVEL_ID)
    assert b1.settings_text == b2.settings_text


def test_build_context_stable_hash(db_with_graph):
    """相同输入 → 相同 context_hash（T4 ContextHashFreezer 沿用 SHA-256 即可继承）。"""
    b1 = build_context(NOVEL_ID)
    b2 = build_context(NOVEL_ID)
    h1 = hashlib.sha256(b1.settings_text.encode("utf-8")).hexdigest()
    h2 = hashlib.sha256(b2.settings_text.encode("utf-8")).hexdigest()
    assert h1 == h2


def test_build_context_stable_version_view(db_with_graph):
    """version 视图稳定输出。"""
    b1 = build_context(NOVEL_ID, version=1)
    b2 = build_context(NOVEL_ID, version=1)
    assert b1.settings_text == b2.settings_text


def test_build_context_different_version_different_text(db_with_graph):
    """不同 version → 不同 settings_text（实体快照差异反映到文本）。"""
    b1 = build_context(NOVEL_ID, version=1)
    b2 = build_context(NOVEL_ID, version=2)
    # v1 含王五（alive），v2 不含王五（deleted 过滤）→ 文本必然不同
    assert b1.settings_text != b2.settings_text


# ============================================================
# 7. 三级粒度：world / entity / scene
# ============================================================


def test_build_context_world_granularity_default(db_with_graph):
    """默认 world 粒度：含全部存活实体 + 全部关系。"""
    bundle = build_context(NOVEL_ID)
    text = bundle.settings_text
    assert "## 实体" in text
    assert "## 关系" in text
    assert "张三" in text
    assert "李四" in text


def test_build_context_entity_granularity_focus(db_with_graph):
    """entity 粒度：仅含焦点实体 + 直系关系。"""
    bundle = build_context(
        NOVEL_ID, granularity="entity", focus_entity_id=ENTITY_A
    )
    text = bundle.settings_text
    assert "## 焦点实体" in text
    assert "张三" in text
    # entity 粒度不输出全局 "## 实体" 段
    assert "## 实体\n" not in text


def test_build_context_scene_granularity_chapter(db_with_graph):
    """scene 粒度：含章节相关实体 + 章节有效关系。"""
    bundle = build_context(NOVEL_ID, granularity="scene", chapter=3)
    text = bundle.settings_text
    # chapter=3：rel_001(start=1)有效 → 张三 + 李四 相关
    assert "## 第3章相关实体" in text
    assert "## 第3章有效关系" in text
    assert "张三" in text


def test_build_context_entity_granularity_without_focus_returns_empty_facts(db_with_graph):
    """entity 粒度缺 focus_entity_id → narrative 段为空，仅 preamble。"""
    bundle = build_context(NOVEL_ID, granularity="entity")
    # narrative_fact_compiler 缺焦点返回空串 → settings_text 仅含 preamble
    assert "## 焦点实体" not in bundle.settings_text
    assert "## 上下文精度声明" in bundle.settings_text


# ============================================================
# 8. novel_id 统一 str（无 int 转换）
# ============================================================


def test_build_context_accepts_str_novel_id(db_with_graph):
    """build_context 接受 str novel_id（M2.5 用户 T4 约束：统一 str）。"""
    bundle = build_context(NOVEL_ID)  # str
    assert isinstance(bundle, ContextBundle)
    assert bundle.projection is not None


def test_build_context_does_not_convert_novel_id_to_int(db_with_graph):
    """novel_id 全程保持 str，不转 int（避免与旧 ContextHashFreezer int 接口耦合）。"""
    # 用 str novel_id 调用，不应触发任何 int 转换异常
    bundle = build_context("test_novel_cb_001")
    # projection.meta.branch_id 应为 str
    assert isinstance(bundle.projection.meta.branch_id, str)


# ============================================================
# 9. 不缓存 / 不失效（无 IO 副作用）
# ============================================================


def test_build_context_is_pure_no_caching(db_with_graph):
    """build_context 不缓存：每次调用都重新构建（T4 ContextHashFreezer 才负责缓存）。"""
    # 调用两次得到不同对象（值相同但身份不同）
    b1 = build_context(NOVEL_ID)
    b2 = build_context(NOVEL_ID)
    assert b1 is not b2  # 不同对象实例
    assert b1.settings_text == b2.settings_text  # 值相同


def test_build_context_does_not_write_db(db_with_graph, tmp_path):
    """build_context 只读，不写 db（硬约束：纯只读）。"""
    db_path = db_with_graph
    size_before = db_path.stat().st_size
    build_context(NOVEL_ID)
    build_context(NOVEL_ID, version=1)
    build_context(NOVEL_ID, chapter=3)
    size_after = db_path.stat().st_size
    assert size_before == size_after  # 无写入


# ============================================================
# 10. ContextBundle 数据完整性
# ============================================================


def test_context_bundle_is_frozen(db_with_graph):
    """ContextBundle frozen=True（可哈希，便于测试断言）。"""
    bundle = build_context(NOVEL_ID)
    with pytest.raises((AttributeError, Exception)):
        bundle.settings_text = "tampered"  # type: ignore[misc]


def test_context_bundle_projection_meta_consistent_with_precision(db_with_graph):
    """projection.meta 与 precision_metadata 一致（同 view 推导）。"""
    bundle = build_context(NOVEL_ID, version=1)
    assert bundle.projection.meta.view == "version"
    assert bundle.projection.meta.history_precision == "mixed"
    assert bundle.precision_metadata.history_precision == "mixed"


def test_context_bundle_chapter_view_meta_consistent(db_with_graph):
    bundle = build_context(NOVEL_ID, chapter=5)
    assert bundle.projection.meta.view == "chapter"
    assert bundle.projection.meta.history_precision == "chapter"
    assert bundle.precision_metadata.history_precision == "chapter"
