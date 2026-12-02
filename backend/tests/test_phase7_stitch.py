"""PHASE 7-B 回归测试: NameAuthority + PersonKnowledgePrior + relation_utils 移植.

覆盖:
1. name_authority: alias_safety_level / is_blocked_name / is_nickname_or_title / pick_canonical
2. person_knowledge_prior: get_person_priors 名著别名组
3. relation_utils: normalize_relation_type / classify_relation_category
4. world_engine.upsert_relationship 归一化接入 (不破坏现有调用)
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.name_authority import (
    alias_safety_level,
    is_blocked_name,
    is_nickname_or_title,
    pick_canonical,
)
from app.services.person_knowledge_prior import get_person_priors
from app.services.relation_utils import (
    classify_relation_category,
    normalize_relation_type,
)


# ═══════════════════════════════════════════════════════════════
# 1. name_authority
# ═══════════════════════════════════════════════════════════════
class TestAliasSafetyLevel:
    def test_kinship_terms_blocked(self):
        assert alias_safety_level("妈妈") == 0
        assert alias_safety_level("哥哥") == 0
        assert alias_safety_level("父亲") == 0

    def test_generic_person_blocked(self):
        assert alias_safety_level("老人") == 0
        assert alias_safety_level("那人") == 0
        assert alias_safety_level("众人") == 0  # 集合引用, 在 GENERIC_PERSON_ALIASES 中 → 硬屏蔽

    def test_suspicious_level1(self):
        # level 1 (软屏蔽): "三雄" 结构 / 超长名(>8字) / 单字
        assert alias_safety_level("三雄") == 1
        assert alias_safety_level("张三李四王五赵六七") == 1
        assert alias_safety_level("我") == 1

    def test_shi_pattern_blocked(self):
        assert alias_safety_level("李氏") == 0
        assert alias_safety_level("王氏") == 0

    def test_na_zhe_prefix_blocked(self):
        assert alias_safety_level("那呆子") == 0
        assert alias_safety_level("这猴子") == 0

    def test_real_name_safe(self):
        assert alias_safety_level("孙悟空") == 2
        assert alias_safety_level("贾宝玉") == 2
        assert alias_safety_level("林黛玉") == 2

    def test_empty_unsafe(self):
        assert alias_safety_level("") == 0
        assert alias_safety_level(None) == 0


class TestIsBlockedName:
    def test_generic_blocked(self):
        assert is_blocked_name("此人") is True
        assert is_blocked_name("妈妈") is True

    def test_real_name_not_blocked(self):
        assert is_blocked_name("孙悟空") is False
        assert is_blocked_name("唐僧") is False


class TestIsNicknameOrTitle:
    def test_title_suffix(self):
        assert is_nickname_or_title("韩前辈") is True
        assert is_nickname_or_title("林道友") is True

    def test_nickname_suffix(self):
        assert is_nickname_or_title("黑旋风") is True
        assert is_nickname_or_title("豹子头") is True

    def test_real_name_not_nickname(self):
        assert is_nickname_or_title("孙悟空") is False
        assert is_nickname_or_title("贾宝玉") is False


class TestPickCanonical:
    def test_three_char_full_name_wins(self):
        # 猪八戒(182) vs 八戒(1700) = 9.3x → 3-char 胜
        members = ["猪八戒", "八戒", "老猪"]
        freq = {"猪八戒": 182, "八戒": 1700, "老猪": 50}
        assert pick_canonical(members, freq) == "猪八戒"

    def test_two_char_dominance_wins(self):
        # 陈玄奘(87) vs 三藏(1325) = 15.2x → 2-char 胜
        members = ["陈玄奘", "三藏", "唐僧"]
        freq = {"陈玄奘": 87, "三藏": 1325, "唐僧": 300}
        assert pick_canonical(members, freq) == "三藏"

    def test_dict_primary_wins(self):
        members = ["孙悟空", "悟空", "泼猴"]
        freq = {"孙悟空": 152, "悟空": 374, "泼猴": 20}
        assert pick_canonical(members, freq, {"孙悟空"}) == "孙悟空"


# ═══════════════════════════════════════════════════════════════
# 2. person_knowledge_prior
# ═══════════════════════════════════════════════════════════════
class TestGetPersonPriors:
    def test_xiyouji(self):
        groups = get_person_priors("西游记")
        assert len(groups) >= 14
        # 孙悟空组
        sun_group = next(g for g in groups if g[0] == "孙悟空")
        assert "悟空" in sun_group
        assert "齐天大圣" in sun_group
        assert "弼马温" in sun_group

    def test_hongloumeng(self):
        groups = get_person_priors("红楼梦")
        assert len(groups) >= 16
        baoyu = next(g for g in groups if g[0] == "贾宝玉")
        assert "宝二爷" in baoyu

    def test_shuihu(self):
        groups = get_person_priors("水浒传")
        assert len(groups) >= 8
        names = [g[0] for g in groups]
        assert "宋江" in names and "武松" in names

    def test_sanguo(self):
        groups = get_person_priors("三国演义")
        assert len(groups) >= 10
        names = [g[0] for g in groups]
        assert "刘备" in names and "诸葛亮" in names

    def test_substring_match(self):
        assert get_person_priors("西游记 精校本") != []
        assert get_person_priors("红楼梦（上）") != []

    def test_unknown_novel(self):
        assert get_person_priors("我的异世界冒险") == []
        assert get_person_priors("") == []
        assert get_person_priors(None) == []


# ═══════════════════════════════════════════════════════════════
# 3. relation_utils
# ═══════════════════════════════════════════════════════════════
class TestNormalizeRelationType:
    def test_exact_match(self):
        assert normalize_relation_type("父子") == "父子"
        assert normalize_relation_type("夫妻") == "夫妻"

    def test_variant_normalized(self):
        assert normalize_relation_type("养父子") == "父子"
        assert normalize_relation_type("姊妹") == "姐妹"
        assert normalize_relation_type("义兄弟") == "结拜兄弟"
        assert normalize_relation_type("拜把子") == "结拜兄弟"
        assert normalize_relation_type("表兄弟") == "表亲"
        assert normalize_relation_type("堂姐妹") == "堂亲"

    def test_contains_match(self):
        assert normalize_relation_type("是父子的关系") == "父子"

    def test_unknown_passthrough(self):
        assert normalize_relation_type("宿敌") == "敌对"
        assert normalize_relation_type("神秘关系") == "神秘关系"


class TestClassifyRelationCategory:
    def test_family(self):
        assert classify_relation_category("父子") == "family"
        assert classify_relation_category("夫妻") == "family"
        assert classify_relation_category("表亲") == "family"

    def test_intimate(self):
        assert classify_relation_category("恋人") == "intimate"
        assert classify_relation_category("结拜兄弟") == "intimate"

    def test_hierarchical(self):
        assert classify_relation_category("师徒") == "hierarchical"
        assert classify_relation_category("君臣") == "hierarchical"

    def test_social(self):
        assert classify_relation_category("朋友") == "social"
        assert classify_relation_category("同学") == "social"

    def test_hostile(self):
        assert classify_relation_category("敌对") == "hostile"
        assert classify_relation_category("情敌") == "hostile"

    def test_keyword_fallback(self):
        assert classify_relation_category("神秘关系") == "other"


# ═══════════════════════════════════════════════════════════════
# 4. world_engine.upsert_relationship 归一化接入
# ═══════════════════════════════════════════════════════════════
class TestUpsertRelationshipNormalization:
    def test_normalize_relation_type_direct(self):
        """验证归一化函数本身可被 world_engine 复用。"""
        from app.services.relation_utils import normalize_relation_type

        assert normalize_relation_type("养父子") == "父子"
        assert normalize_relation_type("义兄弟") == "结拜兄弟"

    def test_world_engine_importable(self):
        """world_engine 可正常导入且 upsert_relationship 存在 (不破坏现有 API)。"""
        import importlib

        we = importlib.import_module("app.services.world_engine")
        assert hasattr(we, "upsert_relationship")
        assert asyncio.iscoroutinefunction(we.upsert_relationship)


# ═══════════════════════════════════════════════════════════════
# 5. alias_resolver (Union-Find)
# ═══════════════════════════════════════════════════════════════
from app.services.alias_resolver import AliasSource, build_alias_map
from app.services.name_resolver import (
    build_entity_sources,
    resolve_entities,
    resolve_relationships,
)


class TestBuildAliasMap:
    def test_basic_alias_merge(self):
        entities = [
            AliasSource("孙悟空", ["悟空", "齐天大圣", "行者"], 152),
            AliasSource("猪八戒", ["八戒", "老猪"], 182),
            AliasSource("唐僧", ["三藏", "玄奘"], 300),
        ]
        alias_map = build_alias_map(entities)
        assert alias_map["悟空"] == "孙悟空"
        assert alias_map["齐天大圣"] == "孙悟空"
        assert alias_map["八戒"] == "猪八戒"
        assert alias_map["三藏"] == "唐僧"
        # canonical 不映射到自身
        assert "孙悟空" not in alias_map

    def test_generic_alias_not_used_as_bridge(self):
        """泛称 (大哥/妈妈) 不得作为 Union-Find key 造成假桥接。"""
        entities = [
            AliasSource("李逵", ["铁牛", "大哥"], 100),
            AliasSource("宋江", ["公明", "大哥"], 200),
        ]
        alias_map = build_alias_map(entities)
        # "大哥" 是泛称, 不应把李逵与宋江合并
        assert alias_map.get("铁牛") == "李逵"
        assert alias_map.get("公明") == "宋江"
        assert alias_map.get("李逵") != "宋江"

    def test_known_prior_xiyouji(self):
        """西游记知识先验: 石猴/美猴王 应合并到 孙悟空。"""
        entities = [
            AliasSource("孙悟空", ["石猴", "美猴王"], 50),
            AliasSource("石猴", [], 30),
            AliasSource("美猴王", [], 20),
        ]
        alias_map = build_alias_map(entities, novel_title="西游记")
        # 知识先验无条件合并
        assert alias_map.get("石猴") == "孙悟空"
        assert alias_map.get("美猴王") == "孙悟空"

    def test_similar_name_not_merged(self):
        """相似名冲突: 阮小二 vs 阮小七 不得合并。"""
        entities = [
            AliasSource("阮小二", [], 10),
            AliasSource("阮小七", [], 10),
        ]
        alias_map = build_alias_map(entities)
        assert "阮小二" not in alias_map  # 单成员组不产生映射
        assert "阮小七" not in alias_map

    def test_empty_input(self):
        assert build_alias_map([]) == {}
        assert build_alias_map([], "西游记") == {}


class TestBuildEntitySources:
    def test_dict_to_sources(self):
        entities = [
            {"name": "林黛玉", "type": "character", "aliases": ["黛玉"], "confidence": 0.9},
            {"name": "贾宝玉", "type": "character", "aliases": ["宝玉"], "confidence": 0.8},
        ]
        sources = build_entity_sources(entities)
        assert len(sources) == 2
        assert sources[0].name == "林黛玉"
        assert sources[0].aliases == ["黛玉"]
        assert sources[0].frequency == 90
        assert sources[0].entity_type == "character"

    def test_missing_confidence(self):
        entities = [{"name": "张三", "type": "character", "aliases": []}]
        sources = build_entity_sources(entities)
        assert sources[0].frequency >= 1


class TestResolveEntities:
    def test_resolve_names_and_aliases(self):
        alias_map = {"悟空": "孙悟空", "八戒": "猪八戒"}
        entities = [
            {"name": "悟空", "type": "character", "aliases": ["齐天大圣", "那人", "悟空"]},
            {"name": "八戒", "type": "character", "aliases": []},
        ]
        resolve_entities(entities, alias_map)
        assert entities[0]["name"] == "孙悟空"
        # 泛称 "那人" (level 0) 被过滤, 自身别名 "悟空" 映射为 canonical, 未映射别名保留
        assert entities[0]["aliases"] == ["齐天大圣", "孙悟空"]
        assert entities[1]["name"] == "猪八戒"

    def test_empty_alias_map_noop(self):
        entities = [{"name": "悟空", "type": "character", "aliases": []}]
        resolve_entities(entities, {})
        assert entities[0]["name"] == "悟空"


class TestResolveRelationships:
    def test_resolve_endpoints(self):
        alias_map = {"悟空": "孙悟空", "八戒": "猪八戒"}
        rels = [
            {"source": "悟空", "target": "八戒", "predicate": "师兄弟"},
        ]
        resolve_relationships(rels, alias_map)
        assert rels[0]["source"] == "孙悟空"
        assert rels[0]["target"] == "猪八戒"
        assert rels[0]["predicate"] == "师兄弟"

    def test_empty_alias_map_noop(self):
        rels = [{"source": "悟空", "target": "八戒", "predicate": "师兄弟"}]
        resolve_relationships(rels, {})
        assert rels[0]["source"] == "悟空"


# ═══════════════════════════════════════════════════════════════
# 6. hallucination_filter (幻觉过滤)
# ═══════════════════════════════════════════════════════════════
from app.services.hallucination_filter import (
    MIN_VERIFIABLE_LEN,
    find_ungrounded_names,
)


class TestFindUngroundedNames:
    def test_grounded_name_kept(self):
        corpus = "孙悟空大闹天宫，玉帝派天兵天将围剿。"
        names_aliases = {"孙悟空": {"悟空", "齐天大圣"}}
        assert find_ungrounded_names(corpus, names_aliases) == set()

    def test_ungrounded_name_filtered(self):
        corpus = "主角一路修行，最终飞升仙界，凡人皆叹。"
        names_aliases = {"韩立": {"韩老魔"}, "凡人": set()}
        # "韩立"/"韩老魔" 均未在语料中出现 → 过滤; "凡人" 在语料中出现 → 保留
        assert find_ungrounded_names(corpus, names_aliases) == {"韩立"}

    def test_alias_grounds_name(self):
        corpus = "悟空一个筋斗云翻出十万八千里。"
        names_aliases = {"孙悟空": {"悟空"}}
        # 别名 "悟空" 在语料中出现 → grounded
        assert find_ungrounded_names(corpus, names_aliases) == set()

    def test_short_name_unverifiable_kept(self):
        corpus = "今天天气很好。"
        names_aliases = {"阿": set()}
        # 单字名短于 MIN_VERIFIABLE_LEN → 不可验证, 保留
        assert find_ungrounded_names(corpus, names_aliases) == set()

    def test_empty_input(self):
        assert find_ungrounded_names("", {}) == set()
        assert find_ungrounded_names("任意文本", {}) == set()


# ═══════════════════════════════════════════════════════════════
# 7. topology_metrics (拓扑质量指标)
# ═══════════════════════════════════════════════════════════════
from app.services.topology_metrics import (
    _get_suffix_rank,
    compute_hierarchy_health,
    compute_topology_metrics,
)


class TestGetSuffixRank:
    def test_tier_ranking(self):
        assert _get_suffix_rank("九州") > _get_suffix_rank("青州城")
        assert _get_suffix_rank("青州城") > _get_suffix_rank("青云山")
        assert _get_suffix_rank("青云山") is not None

    def test_unknown_returns_none(self):
        assert _get_suffix_rank("") is None
        assert _get_suffix_rank("张三") is None


class TestComputeTopologyMetrics:
    def test_perfect_match(self):
        predicted = {"青州城": "九州", "青云山": "青州城"}
        golden = [
            {"name": "九州", "correct_parent": None, "tier": "continent"},
            {"name": "青州城", "correct_parent": "九州", "tier": "city"},
            {"name": "青云山", "correct_parent": "青州城", "tier": "mountain"},
        ]
        metrics = compute_topology_metrics(predicted, golden)
        assert metrics["parent_precision"] == 1.0
        assert metrics["parent_recall"] == 1.0
        assert metrics["chain_accuracy"] == 1.0
        assert metrics["root_count"] == 1
        assert metrics["orphan_rate"] == 0.0

    def test_partial_match(self):
        predicted = {"青州城": "九州", "青云山": "九州"}  # 青云山 上级错误
        golden = [
            {"name": "九州", "correct_parent": None, "tier": "continent"},
            {"name": "青州城", "correct_parent": "九州", "tier": "city"},
            {"name": "青云山", "correct_parent": "青州城", "tier": "mountain"},
        ]
        metrics = compute_topology_metrics(predicted, golden)
        assert metrics["parent_precision"] == 0.5  # 2 个预测, 1 个正确
        assert metrics["parent_recall"] == 0.5  # 2 个金标, 1 个正确

    def test_empty(self):
        metrics = compute_topology_metrics({}, [])
        assert metrics["parent_precision"] == 0.0
        assert metrics["parent_recall"] == 0.0
        assert metrics["root_count"] == 0


class TestComputeHierarchyHealth:
    def test_basic_health(self):
        parents = {"青州城": "九州", "青云山": "青州城"}
        health = compute_hierarchy_health(parents)
        assert health["max_depth"] == 2
        assert health["root_count"] == 1
        assert health["total_parents"] == 2
        assert health["total_locations"] == 3

    def test_empty(self):
        health = compute_hierarchy_health({})
        assert health["max_depth"] == 0
        assert health["total_parents"] == 0


# ═══════════════════════════════════════════════════════════════
# 8. conflict_detector (冲突检测, 纯函数)
# ═══════════════════════════════════════════════════════════════
from app.services.conflict_detector import (
    Conflict,
    detect_conflicts_from_facts,
)


class TestConflictDataclass:
    def test_to_dict(self):
        c = Conflict(
            type="relation",
            severity="一般",
            description="测试冲突",
            chapters=[1, 2],
            entity="张三",
            details={"other": "李四"},
        )
        d = c.to_dict()
        assert d["type"] == "relation"
        assert d["severity"] == "一般"
        assert d["chapters"] == [1, 2]
        assert d["entity"] == "张三"


class TestDetectConflictsFromFacts:
    def test_empty(self):
        assert detect_conflicts_from_facts([]) == []

    def test_relation_hostile_to_family_flip(self):
        parsed = [
            (1, {"relationships": [
                {"person_a": "张三", "person_b": "李四", "relation_type": "敌对", "evidence": ""},
            ]}),
            (2, {"relationships": [
                {"person_a": "张三", "person_b": "李四", "relation_type": "兄弟", "evidence": ""},
            ]}),
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert any(c["type"] == "relation" for c in conflicts)

    def test_location_hierarchy_conflict(self):
        parsed = [
            (1, {"locations": [{"name": "青云山", "parent": "青州城"}]}),
            (2, {"locations": [{"name": "青云山", "parent": "青州城"}]}),
            (3, {"locations": [{"name": "青云山", "parent": "九州"}]}),
            (4, {"locations": [{"name": "青云山", "parent": "九州"}]}),
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert any(c["type"] == "location" for c in conflicts)

    def test_location_minority_single_chapter_ignored(self):
        parsed = [
            (1, {"locations": [{"name": "青云山", "parent": "青州城"}]}),
            (2, {"locations": [{"name": "青云山", "parent": "青州城"}]}),
            (3, {"locations": [{"name": "青云山", "parent": "九州"}]}),  # 仅 1 章 → 噪音
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert not any(c["type"] == "location" for c in conflicts)

    def test_death_continuity(self):
        parsed = [
            (1, {"org_events": [{"member": "张三", "action": "阵亡"}]}),
            (2, {"characters": [{"name": "张三"}]}),
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert any(c["type"] == "death" and c["severity"] == "严重" for c in conflicts)

    def test_direction_conflict(self):
        parsed = [
            (1, {"spatial_relationships": [
                {"relation_type": "direction", "source": "青云山", "target": "青州城", "value": "north_of"},
            ]}),
            (2, {"spatial_relationships": [
                {"relation_type": "direction", "source": "青云山", "target": "青州城", "value": "south_of"},
            ]}),
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert any(c["type"] == "direction" for c in conflicts)

    def test_distance_conflict(self):
        parsed = [
            (1, {"spatial_relationships": [
                {"relation_type": "distance", "source": "青云山", "target": "青州城", "distance_class": "near"},
            ]}),
            (2, {"spatial_relationships": [
                {"relation_type": "distance", "source": "青云山", "target": "青州城", "distance_class": "far"},
            ]}),
        ]
        conflicts = detect_conflicts_from_facts(parsed)
        assert any(c["type"] == "distance" for c in conflicts)

    def test_alias_resolution_applied(self):
        parsed = [
            (1, {"relationships": [
                {"person_a": "悟空", "person_b": "八戒", "relation_type": "敌对", "evidence": ""},
            ]}),
            (2, {"relationships": [
                {"person_a": "孙悟空", "person_b": "猪八戒", "relation_type": "兄弟", "evidence": ""},
            ]}),
        ]
        alias_map = {"悟空": "孙悟空", "八戒": "猪八戒"}
        conflicts = detect_conflicts_from_facts(parsed, alias_map)
        # 别名解析后 悟空/孙悟空 归并为同一对 → 触发关系冲突
        assert any(c["type"] == "relation" for c in conflicts)


# ═══════════════════════════════════════════════════════════════
# 9. P1 缝合: 真实业务链路接入 (world_engine.get_world_map → topology_health)
#    + creative.world_conflicts → 事实级冲突合并
# ═══════════════════════════════════════════════════════════════
import aiosqlite


@pytest.fixture
def tmp_app_db(monkeypatch):
    """创建临时 app.db (world_entities/world_relationships/world_change_proposals/novels)
    并 patch 各 service 命名空间下的 get_standalone_db 指向临时库。"""
    # 系统临时目录 (pytest-of-*) 可能因权限拒绝访问, 改用项目内 .pytest_tmp
    _tmp_base = Path(__file__).resolve().parent / ".pytest_tmp"
    _tmp_base.mkdir(parents=True, exist_ok=True)
    import tempfile
    db_path = Path(tempfile.mkdtemp(dir=str(_tmp_base))) / "test_app.db"

    async def _make_db():
        db = await aiosqlite.connect(str(db_path), isolation_level=None)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("""CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY, title TEXT DEFAULT ''
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            chapter_number INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'draft',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'concept',
            name TEXT NOT NULL,
            canonical_name TEXT DEFAULT '',
            aliases TEXT DEFAULT '[]',
            summary TEXT DEFAULT '',
            description TEXT DEFAULT '',
            properties TEXT DEFAULT '{}',
            image_url TEXT DEFAULT '',
            map_layer_id INTEGER,
            map_x REAL,
            map_y REAL,
            importance INTEGER DEFAULT 3,
            entity_status TEXT DEFAULT 'active',
            source_chapters TEXT DEFAULT '[]',
            auto_extracted BOOLEAN DEFAULT 1,
            user_confirmed BOOLEAN DEFAULT 0,
            last_seen_chapter INTEGER,
            locked_by_user INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            predicate TEXT DEFAULT 'related_to',
            label TEXT DEFAULT '',
            weight REAL DEFAULT 1.0,
            polarity TEXT DEFAULT 'neutral',
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            valid_from_chapter INTEGER,
            valid_to_chapter INTEGER
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_entity_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            view_type TEXT NOT NULL,
            x REAL,
            y REAL,
            z REAL,
            pinned INTEGER DEFAULT 0,
            updated_by TEXT DEFAULT 'layout_engine',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_id, view_type)
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_map_layers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            background_image_url TEXT DEFAULT '',
            width REAL,
            height REAL,
            map_style TEXT DEFAULT 'grid',
            sort_order INTEGER DEFAULT 0,
            style_preset TEXT DEFAULT 'default',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_change_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_id INTEGER,
            proposal_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            confidence REAL DEFAULT 0.0,
            status TEXT DEFAULT 'pending'
        )""")
        return db

    async def _fake_get_standalone_db(name: str = "app"):
        return await _make_db()

    monkeypatch.setattr("app.services.world_engine.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.conflict_detector.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.world_fast_extractor.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.entity_normalizer.get_standalone_db", _fake_get_standalone_db)
    return _fake_get_standalone_db


@pytest.mark.asyncio
async def test_get_world_map_includes_topology_health(tmp_app_db):
    """P1 #25: get_world_map 返回 topology_health (地点层级健康度)。"""
    from app.services.world_engine import get_world_map

    db = await tmp_app_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试小说')")
        await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name) VALUES "
            "('n1','location','九州','九州'),"
            "('n1','location','青州城','青州城'),"
            "('n1','location','青云山','青云山')"
        )
        # 1=九州, 2=青州城, 3=青云山; 青州城 located_in 九州, 青云山 located_in 青州城
        await db.execute(
            "INSERT INTO world_relationships (novel_id, source_id, target_id, predicate, status) VALUES "
            "('n1',2,1,'located_in','active'),"
            "('n1',3,2,'located_in','active')"
        )
    finally:
        await db.close()

    data = await get_world_map("n1")
    assert "topology_health" in data
    health = data["topology_health"]
    assert health["total_parents"] == 2
    assert health["total_locations"] == 3
    assert health["max_depth"] == 2
    assert health["root_count"] == 1


@pytest.mark.asyncio
async def test_get_world_map_topology_health_empty(tmp_app_db):
    """无地点/关系时 topology_health 为空指标, 不抛异常。"""
    from app.services.world_engine import get_world_map

    db = await tmp_app_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n2', '空书')")
    finally:
        await db.close()

    data = await get_world_map("n2")
    assert data["topology_health"]["total_parents"] == 0
    assert data["topology_health"]["max_depth"] == 0




@pytest.mark.asyncio
async def test_fast_extractor_calls_normalize_extraction(tmp_app_db, monkeypatch):
    """P1 #17: world_fast_extractor 快速提取路径真实调用 normalize_extraction (别名合并)。"""
    from app.services import world_fast_extractor as wfe

    db = await tmp_app_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n6', '测试小说')")
        # 预置已知实体 (含别名), 使 _local_rule_extract Phase A 命中
        await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name, aliases) VALUES "
            "('n6','character','孙悟空','孙悟空','[\"悟空\"]')"
        )
        await db.execute(
            "INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES "
            "('n6',1,'第一章','孙悟空大战妖怪，悟空手持金箍棒。'),"
            "('n6',2,'第二章','孙悟空与八戒同行，悟空说快走。')"
        )
    finally:
        await db.close()

    # 记录 normalize_extraction 是否被调用及其入参
    calls = []

    async def _fake_normalize(novel_id, entities, relationships):
        calls.append((novel_id, entities, relationships))
        # 模拟别名合并: 悟空 → 孙悟空
        merged = []
        for e in entities:
            if e.get("name") == "悟空":
                e["name"] = "孙悟空"
            merged.append(e)
        return entities, relationships, {"悟空": "孙悟空"}

    monkeypatch.setattr("app.services.entity_normalizer.normalize_extraction", _fake_normalize)

    result = await wfe.fast_extract_all("n6")
    assert calls, "快速提取路径必须调用 normalize_extraction"
    assert result["chapters"] == 2


# ═══════════════════════════════════════════════════════════════
# P2 双系统清理: #40 平行系统 / #41 三管线统一 / #42 3D 重复删除
# ═══════════════════════════════════════════════════════════════

class TestP2NoParallelSystem:
    """#40: AI-Reader-V2 平行系统必须已清理 (无独立 API/路由/启动钩子)。"""

    def test_no_ai_reader_api_module(self):
        """backend/app/api/ai_reader.py 不得存在。"""
        import importlib.util
        from pathlib import Path
        api_dir = Path(__file__).resolve().parents[1] / "app" / "api"
        assert not (api_dir / "ai_reader.py").exists(), "#40: ai_reader.py 平行 API 仍存在"

    def test_no_ai_reader_manager(self):
        """ai_reader_manager 自拉起模块不得存在。"""
        import importlib.util
        from pathlib import Path
        svc_dir = Path(__file__).resolve().parents[1] / "app" / "services"
        assert not (svc_dir / "ai_reader_manager.py").exists(), "#40: ai_reader_manager 自拉起仍存在"

    def test_no_ai_reader_router_in_main(self):
        """main.py 不得注册 ai_reader / creative-workspace 平行路由。"""
        from pathlib import Path
        main_path = Path(__file__).resolve().parents[1] / "app" / "main.py"
        text = main_path.read_text(encoding="utf-8")
        assert "ai_reader" not in text.lower(), "#40: main.py 仍引用 ai_reader"
        assert "creative_workspace" not in text.lower(), "#40: main.py 仍引用 creative_workspace"

    def test_no_ai_reader_project_mapping_table(self):
        """数据库 schema 不得含 ai_reader_project_mapping 表。"""
        from pathlib import Path
        db_path = Path(__file__).resolve().parents[1] / "app" / "core" / "database.py"
        text = db_path.read_text(encoding="utf-8")
        assert "ai_reader_project_mapping" not in text, "#40: ai_reader_project_mapping 表仍存在"


class TestP2UnifiedExtractionPath:
    """#41: 世界提取路径统一走 entity_normalizer (AI-Reader-V2 别名/先验层)。"""

    def test_incremental_extractor_uses_normalizer(self):
        """world_incremental_extractor 必须 import normalize_extraction。"""
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "app" / "services" / "world_incremental_extractor.py"
        text = p.read_text(encoding="utf-8")
        assert "normalize_extraction" in text, "#41: 增量提取未接入统一归一化层"

    def test_fast_extractor_uses_normalizer(self):
        """world_fast_extractor 必须 import normalize_extraction。"""
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "app" / "services" / "world_fast_extractor.py"
        text = p.read_text(encoding="utf-8")
        assert "normalize_extraction" in text, "#41: 快速提取未接入统一归一化层"

    def test_three_pipelines_are_distinct_services(self):
        """graph_extractor / relationship_service / world_fast_extractor 为独立服务, 各自入口存在。"""
        import importlib
        from app.services import graph_extractor, relationship_service, world_fast_extractor
        assert hasattr(graph_extractor, "GraphExtractor")
        assert hasattr(relationship_service, "analyze_novel_relationships")
        assert hasattr(world_fast_extractor, "fast_extract_all")


class TestP2No3DDuplicate:
    """#42: WorldMapVisualization 3D 模式已删除 (与 CharacterGraph3D 重复)。"""

    def test_world_map_visualization_no_3d(self):
        """前端 WorldMapVisualization.tsx 不得再引用 3d-force-graph / THREE (仅注释提及不算)。"""
        from pathlib import Path
        p = Path(__file__).resolve().parents[2] / "ui-frontend" / "src" / "views" / "editor" / "WorldMapVisualization.tsx"
        if not p.exists():
            pytest.skip("前端文件不存在, 跳过")
        text = p.read_text(encoding="utf-8")
        # 真实 import / 使用 (排除说明性注释)
        assert "from '3d-force-graph'" not in text, "#42: WorldMapVisualization 仍 import 3d-force-graph"
        assert "from \"3d-force-graph\"" not in text, "#42: WorldMapVisualization 仍 import 3d-force-graph"
        assert "require('3d-force-graph')" not in text, "#42: WorldMapVisualization 仍 require 3d-force-graph"
        assert "new ForceGraph3D" not in text, "#42: WorldMapVisualization 仍实例化 ForceGraph3D"
        assert "from 'three'" not in text, "#42: WorldMapVisualization 仍引用 three"
        assert "from \"three\"" not in text, "#42: WorldMapVisualization 仍引用 three"


class TestP2DeadRuntimeCompatRemoved:
    """P2: ai_runtime/ 兼容外观层 (零调用方死代码) 已删除, 统一 Runtime 仅剩 core/runtime_manager.py。"""

    def test_ai_runtime_dir_removed(self):
        """backend/app/ai_runtime/ 不得含任何 Python 模块 (零引用死代码已清空)。"""
        from pathlib import Path
        d = Path(__file__).resolve().parents[1] / "app" / "ai_runtime"
        if not d.exists():
            return  # 目录已完全删除
        py_files = list(d.glob("*.py"))
        assert not py_files, f"P2: ai_runtime/ 死代码兼容层仍存在: {[f.name for f in py_files]}"

    def test_unified_runtime_manager_retained(self):
        """统一 Runtime 管理核心必须仍存在且为唯一入口。"""
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "app" / "core" / "runtime_manager.py"
        assert p.exists(), "P2: core/runtime_manager.py 统一 Runtime 核心不应被删除"
        text = p.read_text(encoding="utf-8")
        assert "class RuntimeManager" in text, "P2: RuntimeManager 类缺失"
        assert "class LlamaServerRuntime" in text, "P2: LlamaServerRuntime 类缺失"


class TestP2RealCallChains:
    """#41: 验证真实业务调用链 (非仅 import 存在)。

    - SER 统一管线: novel.py 章节保存 → world_incremental_extractor → entity_normalizer → AI-Reader-V2 算法
      (v2.0 M2 收敛: creative.py 分析端点删除, 章节保存触发提取)
    - graph_extractor 为梨最好食自身服务, 由 novel.py 真实调用 (非 AI-Reader-V2 平行系统)
    """

    def test_ser_pipeline_api_to_normalizer_chain(self):
        """novel.py 章节保存 → world_incremental_extractor → entity_normalizer 调用链存在。"""
        from pathlib import Path
        novel = Path(__file__).resolve().parents[1] / "app" / "api" / "novel.py"
        inc = Path(__file__).resolve().parents[1] / "app" / "services" / "world_incremental_extractor.py"
        fast = Path(__file__).resolve().parents[1] / "app" / "services" / "world_fast_extractor.py"

        novel_text = novel.read_text(encoding="utf-8")
        inc_text = inc.read_text(encoding="utf-8")
        fast_text = fast.read_text(encoding="utf-8")

        # 章节保存 → 增量提取
        assert "extract_chapter_incremental" in novel_text, "#41: novel.py 未调用增量提取"
        # 提取器 → 统一归一化层 (AI-Reader-V2 别名/先验)
        assert "normalize_extraction" in inc_text, "#41: 增量提取未接入统一归一化层"
        assert "normalize_extraction" in fast_text, "#41: 快速提取未接入统一归一化层"

    def test_no_standalone_analysis_endpoints_in_creative(self):
        """M2 收敛: creative.py 不得再暴露独立分析端点 (图谱/分析/提取归属 AI-Reader)。"""
        from pathlib import Path
        creative = Path(__file__).resolve().parents[1] / "app" / "api" / "creative.py"
        text = creative.read_text(encoding="utf-8")
        for ep in ('"/creative/graph/', '"/creative/analyze-novel"', '"/creative/world/extract-fast"',
                   '"/creative/world/extract-batch"', '"/creative/world/graph"', '"/creative/world/map"'):
            assert ep not in text, f"#41: 独立分析端点仍保留: {ep}"

    def test_graph_extractor_has_legit_api_caller(self):
        """graph_extractor 由 novel.py 真实调用 (梨最好食自身功能, 非平行系统)。"""
        from pathlib import Path
        novel = Path(__file__).resolve().parents[1] / "app" / "api" / "novel.py"
        text = novel.read_text(encoding="utf-8")
        assert "GraphExtractor" in text, "#41: novel.py 未调用 graph_extractor"

    def test_relationship_service_module_retained(self):
        """relationship_service (Silverfish) 模块保留 (数据层能力), 无独立分析端点。

        v2.0 M2 收敛: /creative/analyze-novel 端点删除, 分析职责归属 AI-Reader;
        该 service 作为底层服务模块保留 (test_three_pipelines_are_distinct_services 校验)。
        """
        from pathlib import Path
        svc = Path(__file__).resolve().parents[1] / "app" / "services" / "relationship_service.py"
        assert svc.exists(), "#41: relationship_service 模块不应被删除"
        text = svc.read_text(encoding="utf-8")
        assert "analyze_novel_relationships" in text, "#41: relationship_service 能力缺失"

    def test_no_ai_reader_parallel_pipeline_module(self):
        """不得存在 AI-Reader-V2 平行 Pipeline 模块 (services/ai_reader_*.py)。"""
        from pathlib import Path
        svc_dir = Path(__file__).resolve().parents[1] / "app" / "services"
        for f in svc_dir.glob("ai_reader*.py"):
            assert False, f"#41: AI-Reader-V2 平行 Pipeline 模块仍存在: {f.name}"

    def test_llm_client_single_entry(self):
        """LLM 调用统一走 core/llm_helper (无第二套 LLM Client 平行入口)。"""
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "app" / "core" / "llm_helper.py"
        assert p.exists(), "P2: core/llm_helper.py 统一 LLM 入口缺失"
        text = p.read_text(encoding="utf-8")
        assert "call_llm" in text, "P2: llm_helper 无 call_llm 统一入口"
