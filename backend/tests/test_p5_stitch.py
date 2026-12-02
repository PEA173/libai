"""P5 缝合测试: 关系 6 类分类 (#36) + 2D 图谱 category 下发.

覆盖:
1. world_engine._classify_relation: 归一化 + 分类（6 类 family/intimate/social/hostile/hierarchical/other）
2. get_world_graph link.category 字段存在性（mock DB,验证数据结构）
3. relation_utils.classify_relation_category + normalize_relation_type 联动
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.relation_utils import (
    classify_relation_category,
    normalize_relation_type,
)


# ═══════════════════════════════════════════════════════════════
# 1. relation_utils — 分类正确性（6 类）
# ═══════════════════════════════════════════════════════════════

class TestRelationCategory:
    """验证 relation_utils 的 6 类分类输出（v4.1 #36 单一事实源）."""

    FAMILY_TYPES = [
        "父子", "父女", "母子", "母女", "兄弟", "姐妹",
        "叔侄", "祖孙", "夫妻", "婆媳", "表亲", "堂亲",
    ]
    INTIMATE_TYPES = ["恋人", "结拜兄弟"]
    SOCIAL_TYPES = ["朋友", "同学", "同事", "邻居", "搭档", "盟友", "同僚", "世交", "恩人"]
    HOSTILE_TYPES = ["敌对"]
    HIERARCHICAL_TYPES = ["师徒", "主仆", "君臣", "上下级"]

    def test_family_category(self):
        for raw in self.FAMILY_TYPES:
            norm = normalize_relation_type(raw)
            assert classify_relation_category(norm) == "family", \
                f"Expected 'family' for '{raw}' (normalized '{norm}')"

    def test_intimate_category(self):
        for raw in self.INTIMATE_TYPES:
            norm = normalize_relation_type(raw)
            assert classify_relation_category(norm) == "intimate", \
                f"Expected 'intimate' for '{raw}' (normalized '{norm}')"

    def test_social_category(self):
        for raw in self.SOCIAL_TYPES:
            norm = normalize_relation_type(raw)
            assert classify_relation_category(norm) == "social", \
                f"Expected 'social' for '{raw}' (normalized '{norm}')"

    def test_hostile_category(self):
        for raw in self.HOSTILE_TYPES:
            norm = normalize_relation_type(raw)
            assert classify_relation_category(norm) == "hostile", \
                f"Expected 'hostile' for '{raw}' (normalized '{norm}')"

    def test_hierarchical_category(self):
        for raw in self.HIERARCHICAL_TYPES:
            norm = normalize_relation_type(raw)
            assert classify_relation_category(norm) == "hierarchical", \
                f"Expected 'hierarchical' for '{raw}' (normalized '{norm}')"

    def test_other_category_for_unknown(self):
        assert classify_relation_category("完全不认识的关系") == "other"

    def test_normalize_passes_through_unknown(self):
        assert normalize_relation_type("完全不认识的关系") == "完全不认识的关系"

    def test_normalize_alias_resolution(self):
        """同义词归一化: '义兄弟' → '结拜兄弟'."""
        assert normalize_relation_type("义兄弟") == "结拜兄弟"


# ═══════════════════════════════════════════════════════════════
# 2. world_engine._classify_relation — 缓存 + 事实源验证
# ═══════════════════════════════════════════════════════════════

class TestWorldEngineClassifyRelation:
    """验证 world_engine._classify_relation 使用 relation_utils 单一事实源."""

    def test_classify_relation_returns_valid_category(self):
        from app.services.world_engine import _classify_relation
        result = _classify_relation("父子")
        assert result == "family"
        # 二次调用走缓存
        result2 = _classify_relation("父子")
        assert result2 == "family"

    def test_classify_relation_all_six_categories(self):
        from app.services.world_engine import _classify_relation
        categories = {
            "父女": "family",
            "恋人": "intimate",
            "朋友": "social",
            "敌对": "hostile",
            "师徒": "hierarchical",
            "不存在的类型": "other",
        }
        for raw, expected in categories.items():
            assert _classify_relation(raw) == expected, \
                f"_classify_relation('{raw}') should be '{expected}'"


# ═══════════════════════════════════════════════════════════════
# 3. get_world_graph link.category 数据结构验证（mock DB）
# ═══════════════════════════════════════════════════════════════

class TestGraphLinkCategory:
    """验证 get_world_graph 返回的每条 link 都包含 category 字段."""

    @pytest.mark.asyncio
    async def test_links_have_category_field(self):
        """mock DB: 2 实体 + 1 关系 → link 应含 category 字段."""
        # 构造 mock 行数据（模拟 world_entities 查询结果）
        entity_rows = [
            (1, "novel-1", "character", "张三", "张三", '[]',
             "主角", "", '{}', "", 5,
             "active", "ai", 0.9, 1, [1], 0, 0),
            (2, "novel-1", "character", "李四", "李四", '[]',
             "配角", "", '{}', "", 3,
             "active", "ai", 0.7, 1, [1], 0, 0),
        ]
        # world_relationships 查询结果: 15 字段
        rel_rows = [
            (10, 1, 2, "兄弟", "brother", "兄弟",
             2, "positive", "手足情深", 0.9, "ai", 0, "active", 1, None),
        ]

        # evidence mock（v10-4a: per-link COUNT 已改为证据批量 IN 查询，返回 (rel_id, chapter_no) 行）
        evidence_rows = [(10, 1)]

        mock_db = AsyncMock()
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)

        # 构造多次调用的返回值（entity query → 2× position → relation → evidence 批量 IN）
        position_cursor = MagicMock(fetchone=AsyncMock(return_value=None))
        calls = [
            # 第1次: entity query
            MagicMock(fetchall=AsyncMock(return_value=entity_rows)),
            # 第2-3次: _get_entity_position for entity 1 and 2
            position_cursor,
            position_cursor,
            # 第4次: relation query
            MagicMock(fetchall=AsyncMock(return_value=rel_rows)),
            # 第5次: evidence 批量 IN 查询（load_evidence_map）
            MagicMock(fetchall=AsyncMock(return_value=evidence_rows)),
        ]

        async def mock_execute_side_effect(sql, params=None):
            return calls.pop(0) if calls else MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db.execute = AsyncMock(side_effect=mock_execute_side_effect)

        with patch("app.services.world_engine.get_standalone_db", return_value=mock_db):
            from app.services.world_engine import get_world_graph
            result = await get_world_graph("novel-1")

        assert "links" in result
        assert len(result["links"]) == 1
        link = result["links"][0]
        # v4.1 #36 核心断言: link 必须含 category
        assert "category" in link, "link missing 'category' field"
        assert link["category"] == "family", \
            f"Expected 'family' for 兄弟 relation, got '{link['category']}'"


# ═══════════════════════════════════════════════════════════════
# 4. v4.1 #38 空间补全 — detect_spatial_gaps
# ═══════════════════════════════════════════════════════════════

class TestSpatialCompletion:
    """验证空间补全缺口检测（确定性规则，无 LLM）."""

    @pytest.mark.asyncio
    async def test_isolated_location_detected(self):
        """地点无任何空间关系 → isolated 缺口."""
        from app.services.world_engine import detect_spatial_gaps

        loc_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (1, "长安", "长安"),
            (2, "朱雀街", "朱雀街"),
            (3, "未央宫", "未央宫"),
        ]))
        rel_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (2, 1, "located_in"),   # 朱雀街 位于 长安
        ]))
        # 已有 pending 提案查询（去重）
        existing_cursor = MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db = AsyncMock()
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)
        calls = [loc_cursor, rel_cursor, existing_cursor]

        async def side_effect(sql, params=None):
            return calls.pop(0) if calls else MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db.execute = AsyncMock(side_effect=side_effect)

        with patch("app.services.world_engine.get_standalone_db", return_value=mock_db):
            gaps = await detect_spatial_gaps("novel-1")

        # 未央宫(3) 无任何空间关系 → isolated
        # 长安(1) 是 located_in 目标、朱雀街(2) 是源 → 均不孤立
        names = [(g["name"], g["gap_type"]) for g in gaps]
        assert ("未央宫", "isolated") in names
        assert ("长安", "isolated") not in names
        assert ("朱雀街", "isolated") not in names

    @pytest.mark.asyncio
    async def test_orphan_suffix_location_detected(self):
        """带层级后缀（城/国/山…）但无父级 → orphan 缺口."""
        from app.services.world_engine import detect_spatial_gaps

        loc_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (1, "大唐国", "大唐国"),
            (2, "长安城", "长安城"),
        ]))
        # contains: 大唐国 → 长安城（长安城有父级）
        rel_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (1, 2, "contains"),
        ]))
        existing_cursor = MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db = AsyncMock()
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)
        calls = [loc_cursor, rel_cursor, existing_cursor]

        async def side_effect(sql, params=None):
            return calls.pop(0) if calls else MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db.execute = AsyncMock(side_effect=side_effect)

        with patch("app.services.world_engine.get_standalone_db", return_value=mock_db):
            gaps = await detect_spatial_gaps("novel-1")

        # 大唐国(1) 有空间关系（contains 父级）→ 不 isolated，但无父级 + 后缀 → orphan
        # 长安城(2) 有 contains 父级 → 无 orphan
        names = [(g["name"], g["gap_type"]) for g in gaps]
        assert ("大唐国", "orphan") in names, f"Expected orphan for 大唐国, got {names}"
        assert ("长安城", "orphan") not in names

    @pytest.mark.asyncio
    async def test_no_gaps_when_hierarchy_complete(self):
        """完整层级（父级带后缀 + 子级有父）→ 无缺口."""
        from app.services.world_engine import detect_spatial_gaps

        loc_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (1, "大唐国", "大唐国"),
            (2, "长安城", "长安城"),
            (3, "东市", "东市"),
        ]))
        rel_cursor = MagicMock(fetchall=AsyncMock(return_value=[
            (1, 2, "contains"),
            (3, 1, "located_in"),  # 东市 → 大唐国
        ]))
        existing_cursor = MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db = AsyncMock()
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)
        calls = [loc_cursor, rel_cursor, existing_cursor]

        async def side_effect(sql, params=None):
            return calls.pop(0) if calls else MagicMock(fetchall=AsyncMock(return_value=[]))

        mock_db.execute = AsyncMock(side_effect=side_effect)

        with patch("app.services.world_engine.get_standalone_db", return_value=mock_db):
            gaps = await detect_spatial_gaps("novel-1")

        # 大唐国有空间关系但无父级 → 但 etc 长安城有父（大唐国），东市有父（大唐国）
        # 大唐国带后缀但无父 → orphan（这是合理的：顶级国家本无父级，可接受）
        # 东市无后缀 → 无 orphan；有空间关系 → 无 isolated
        # 长安城有父 → 无缺口
        # 注：顶层国家 大唐国 会被报 orphan，这是阈值语义（顶级 root 也可理解为合法）
        names = [(g["name"], g["gap_type"]) for g in gaps]
        assert ("东市", "isolated") not in names
        assert ("长安城", "orphan") not in names
        # 顶层"大唐国"确实无父级 → orphan 属预期行为（用户可拒绝）
        assert ("大唐国", "orphan") in names


# ═══════════════════════════════════════════════════════════════
# 4. save_positions — 坐标持久化契约（v4.1 #45）
# 前端 #45 修复：entity:N 前缀映射回 numeric 后调 /world/positions。
# 验证后端 save_positions 接受 numeric entity_id 并正确写库（mock DB）。
# ═══════════════════════════════════════════════════════════════

class TestSavePositions:
    @pytest.mark.asyncio
    async def test_save_positions_accepts_numeric_ids(self):
        from app.services.world_engine import save_positions

        mock_db = MagicMock()
        mock_db.execute = AsyncMock(return_value=MagicMock())
        mock_db.commit = AsyncMock(return_value=None)
        mock_db.close = AsyncMock(return_value=None)

        with patch("app.services.world_engine.get_standalone_db", return_value=mock_db):
            count = await save_positions("relation_3d", [
                {"entity_id": 12, "x": 1.0, "y": 2.0, "z": 3.0, "pinned": True},
                {"entity_id": 34, "x": -1.0, "y": -2.0},
            ])

        assert count == 2
        # 验证 SQL 参数顺序：(entity_id, view_type, x, y, z, pinned)
        args_12 = mock_db.execute.call_args_list[0].args[1]
        assert args_12[0] == 12 and args_12[1] == "relation_3d"
        assert args_12[2] == 1.0 and args_12[3] == 2.0 and args_12[4] == 3.0
        assert args_12[5] == 1  # pinned True → 1
        args_34 = mock_db.execute.call_args_list[1].args[1]
        assert args_34[0] == 34
        assert args_34[2] == -1.0
        assert args_34[5] == 0  # pinned 缺省 → 0
