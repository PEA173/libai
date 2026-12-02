"""M2.5-T1 NarrativeFactCompiler 回归测试。

覆盖用例（用户 T1 约束 + spec 验收）：
1. character / location 节点映射（entity_type→中文标签）
2. attributes（summary）映射
3. 关系编译（friend/rival + 章节范围 + 强度标签）
4. deleted 状态过滤（实体不编译 + 孤儿边剔除）
5. 空图处理（None / 空 nodes / 空 links）
6. scene 粒度章节过滤
7. entity 粒度焦点实体 + 直系关系
8. 稳定排序（相同输入→相同输出，context_hash 稳定性）
9. 强度标签阈值（>=7 较高 / >=4 中等 / else 较低）
10. 未知 relation_type 回退原值

验证硬约束：
- 3：Pydantic 强校验（输入 GraphProjection）
- 6：防御性默认值（缺字段不抛异常）
- 纯函数：无 IO、无 DB
"""
import hashlib

import pytest

from backend.app.core.ai_context.narrative_fact_compiler import (
    compile_narrative_facts,
)
from backend.app.world_model.models import (
    GraphLink,
    GraphMeta,
    GraphNode,
    GraphProjection,
)

# 默认 meta（测试夹具复用）
DEFAULT_META = GraphMeta(
    view="current",
    branch_id="main",
    version=None,
    at_chapter=None,
    history_precision="exact",
    relationship_versioning=False,
)


def _node(
    nid: str,
    name: str,
    entity_type: str = "character",
    importance: int = 5,
    status: str | None = "alive",
    attributes: dict | None = None,
) -> GraphNode:
    return GraphNode(
        id=nid,
        name=name,
        entity_type=entity_type,
        importance=importance,
        status=status,
        attributes=attributes or {},
    )


def _link(
    source: str,
    target: str,
    relation_type: str = "related",
    strength: float = 5.0,
    start_chapter: int | None = None,
    end_chapter: int | None = None,
) -> GraphLink:
    return GraphLink(
        source=source,
        target=target,
        relation_type=relation_type,
        strength=strength,
        start_chapter=start_chapter,
        end_chapter=end_chapter,
    )


def _projection(nodes, links, meta=None) -> GraphProjection:
    return GraphProjection(
        nodes=nodes, links=links, meta=meta or DEFAULT_META
    )


# ============================================================
# 1. 节点映射：character / location
# ============================================================


def test_character_node_compiled_with_label():
    p = _projection([_node("char_001", "林冲", "character", attributes={"summary": "八十万禁军教头"})], [])
    out = compile_narrative_facts(p, granularity="world")
    assert "林冲（角色）：八十万禁军教头" in out


def test_location_node_compiled_with_label():
    p = _projection([_node("loc_001", "梁山泊", "location", attributes={"summary": "水泊聚义地"})], [])
    out = compile_narrative_facts(p, granularity="world")
    assert "梁山泊（地点）：水泊聚义地" in out


def test_node_without_summary_omits_colon_section():
    p = _projection([_node("char_001", "无名氏", "character", attributes={})], [])
    out = compile_narrative_facts(p, granularity="world")
    assert "无名氏（角色）" in out
    assert "：" not in out  # 无 summary 时不带冒号段


# ============================================================
# 2. 关系编译
# ============================================================


def test_relation_compiled_with_chapter_and_strength():
    p = _projection(
        [_node("char_1", "李维"), _node("char_2", "赵明")],
        [_link("char_1", "char_2", "enemy", strength=8.0, start_chapter=12)],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "李维与赵明存在敌对关系" in out
    assert "首次出现于第12章" in out
    assert "强度较高" in out


def test_relation_without_start_chapter_omits_clause():
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙")],
        [_link("char_1", "char_2", "friend", strength=5.0)],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "甲与乙存在友好关系" in out
    assert "首次出现于" not in out


def test_unknown_relation_type_falls_back_to_raw():
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙")],
        [_link("char_1", "char_2", "sworn_brothers", strength=5.0)],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "甲与乙存在sworn_brothers关系" in out


# ============================================================
# 3. 强度标签阈值
# ============================================================


@pytest.mark.parametrize("strength,expected", [(7.0, "较高"), (4.0, "中等"), (3.9, "较低"), (0.0, "较低"), (10.0, "较高")])
def test_strength_label_thresholds(strength, expected):
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙")],
        [_link("char_1", "char_2", "friend", strength=strength)],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert f"强度{expected}" in out


# ============================================================
# 4. deleted 状态过滤
# ============================================================


def test_deleted_entity_excluded_from_world():
    p = _projection(
        [
            _node("char_1", "活人", status="alive"),
            _node("char_2", "死人", status="deleted"),
        ],
        [],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "活人" in out
    assert "死人" not in out


def test_deleted_entity_status_from_attributes():
    """status 可在 attributes.status（M2.4 graph_builder 透传 resolved.attributes.status）。"""
    p = _projection(
        [
            _node("char_1", "活人", status=None, attributes={"status": "alive"}),
            _node("char_2", "死人", status=None, attributes={"status": "deleted"}),
        ],
        [],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "活人" in out
    assert "死人" not in out


def test_orphan_link_to_deleted_entity_filtered():
    """端点为已删实体的孤儿边剔除（继承 M2.4 端点过滤契约）。"""
    p = _projection(
        [
            _node("char_1", "活人", status="alive"),
            _node("char_2", "死人", status="deleted"),
        ],
        [_link("char_1", "char_2", "friend", strength=5.0)],
    )
    out = compile_narrative_facts(p, granularity="world")
    assert "活人" in out
    assert "死人" not in out
    assert "活人与死人存在友好关系" not in out  # 孤儿边剔除


# ============================================================
# 5. 空图处理
# ============================================================


def test_none_projection_returns_empty():
    assert compile_narrative_facts(None, granularity="world") == ""


def test_empty_graph_returns_empty():
    p = _projection([], [])
    assert compile_narrative_facts(p, granularity="world") == ""


def test_empty_graph_entity_granularity_returns_empty():
    p = _projection([], [])
    assert compile_narrative_facts(p, granularity="entity", focus_entity_id="char_x") == ""


# ============================================================
# 6. scene 粒度章节过滤
# ============================================================


def test_scene_filters_relations_by_chapter():
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙"), _node("char_3", "丙")],
        [
            _link("char_1", "char_2", "friend", strength=5.0, start_chapter=1, end_chapter=10),
            _link("char_1", "char_3", "rival", strength=8.0, start_chapter=15, end_chapter=20),
        ],
    )
    # 第5章：friend 有效，rival 无效
    out5 = compile_narrative_facts(p, granularity="scene", chapter=5)
    assert "甲与乙存在友好关系" in out5
    assert "甲与丙存在敌对关系" not in out5
    assert "第5章相关实体" in out5

    # 第17章：rival 有效，friend 无效
    out17 = compile_narrative_facts(p, granularity="scene", chapter=17)
    assert "甲与丙存在敌对关系" in out17
    assert "甲与乙存在友好关系" not in out17


def test_scene_without_chapter_returns_empty():
    p = _projection([_node("char_1", "甲")], [])
    assert compile_narrative_facts(p, granularity="scene", chapter=None) == ""


def test_scene_open_ended_chapter_range():
    """start_chapter=None 表示自古有效；end_chapter=None 表示至今有效。"""
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙")],
        [_link("char_1", "char_2", "friend", strength=5.0, start_chapter=None, end_chapter=None)],
    )
    out = compile_narrative_facts(p, granularity="scene", chapter=999)
    assert "甲与乙存在友好关系" in out  # 无界范围任意章节有效


# ============================================================
# 7. entity 粒度焦点实体 + 直系关系
# ============================================================


def test_entity_granularity_focus_and_direct_relations():
    p = _projection(
        [_node("char_1", "甲"), _node("char_2", "乙"), _node("char_3", "丙")],
        [
            _link("char_1", "char_2", "friend", strength=5.0),
            _link("char_2", "char_3", "rival", strength=8.0),  # 非焦点直系
        ],
    )
    out = compile_narrative_facts(p, granularity="entity", focus_entity_id="char_1")
    assert "焦点实体" in out
    assert "甲（角色）" in out
    assert "甲与乙存在友好关系" in out
    # 乙丙关系不涉及焦点甲，不应出现
    assert "乙与丙存在敌对关系" not in out


def test_entity_granularity_missing_focus_returns_empty():
    p = _projection([_node("char_1", "甲")], [])
    assert compile_narrative_facts(p, granularity="entity", focus_entity_id="char_999") == ""


def test_entity_granularity_without_focus_id_returns_empty():
    p = _projection([_node("char_1", "甲")], [])
    assert compile_narrative_facts(p, granularity="entity", focus_entity_id=None) == ""


def test_entity_granularity_deleted_focus_omits_relations():
    p = _projection(
        [_node("char_1", "甲", status="deleted"), _node("char_2", "乙")],
        [_link("char_1", "char_2", "friend", strength=5.0)],
    )
    out = compile_narrative_facts(p, granularity="entity", focus_entity_id="char_1")
    # 焦点实体自身仍编译（供历史查看），但其关系剔除（避免孤儿边）
    assert "甲（角色）" in out
    assert "甲与乙存在友好关系" not in out


# ============================================================
# 8. 稳定排序（context_hash 稳定性）
# ============================================================


def test_stable_output_same_input_same_hash():
    """相同输入→相同输出→相同 hash（用户 T1 核心约束）。"""
    nodes = [
        _node("char_b", "乙", importance=3, attributes={"summary": "次"}),
        _node("char_a", "甲", importance=8, attributes={"summary": "主"}),
        _node("char_c", "丙", importance=8, attributes={"summary": "并列主"}),
    ]
    links = [
        _link("char_a", "char_b", "friend", strength=5.0),
        _link("char_c", "char_a", "rival", strength=8.0),
    ]
    p = _projection(nodes, links)
    out1 = compile_narrative_facts(p, granularity="world")
    out2 = compile_narrative_facts(p, granularity="world")
    assert out1 == out2
    assert hashlib.sha256(out1.encode("utf-8")).hexdigest() == hashlib.sha256(out2.encode("utf-8")).hexdigest()


def test_stable_sort_importance_desc_then_id_asc():
    """importance 降序，同 importance 按 id 升序。"""
    nodes = [
        _node("char_z", "低", importance=2),
        _node("char_a", "高甲", importance=9),
        _node("char_b", "高乙", importance=9),
    ]
    p = _projection(nodes, [])
    out = compile_narrative_facts(p, granularity="world")
    lines = out.split("\n")
    # 过滤掉 section 标题行，取实体行
    entity_lines = [ln for ln in lines if "（角色）" in ln]
    assert entity_lines[0].startswith("高甲")
    assert entity_lines[1].startswith("高乙")
    assert entity_lines[2].startswith("低")


def test_stable_sort_links_by_source_target_relation():
    """关系按 source + target + relation_type 升序。"""
    nodes = [_node("char_a", "甲"), _node("char_b", "乙"), _node("char_c", "丙")]
    links = [
        _link("char_c", "char_a", "z_type", strength=5.0),
        _link("char_a", "char_b", "friend", strength=5.0),
        _link("char_a", "char_b", "ally", strength=5.0),
    ]
    p = _projection(nodes, links)
    out = compile_narrative_facts(p, granularity="world")
    rel_lines = [ln for ln in out.split("\n") if "存在" in ln]
    # char_a->char_b:ally < char_a->char_b:friend < char_c->char_a:z_type
    assert "同盟" in rel_lines[0]
    assert "友好" in rel_lines[1]
    assert "z_type" in rel_lines[2]


# ============================================================
# 9. 防御性：非法/缺字段不抛异常
# ============================================================


def test_node_with_non_dict_attributes_does_not_crash():
    """attributes 非 dict 时降级为空（硬约束 6）。"""
    n = GraphNode(
        id="char_1", name="甲", entity_type="character",
        importance=5, status="alive", attributes={},
    )
    n.attributes = "not-a-dict"  # 模拟脏数据绕过 Pydantic（运行时防御）
    p = _projection([n], [])
    out = compile_narrative_facts(p, granularity="world")
    assert "甲（角色）" in out  # 不抛异常，降级处理


def test_node_with_non_int_importance_defaults_to_3():
    n = GraphNode(
        id="char_1", name="甲", entity_type="character",
        importance=5, status="alive", attributes={},
    )
    n.importance = "bad"  # 模拟脏数据
    p = _projection([n], [])
    out = compile_narrative_facts(p, granularity="world")
    assert "甲（角色）" in out  # 不抛异常
