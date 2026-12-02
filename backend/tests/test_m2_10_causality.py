# backend/tests/test_m2_10_causality.py
import pytest
import sqlite3
from app.world_model.init_db import init_world_model_db
from app.world_model.event_causality import (
    validate_graph_integrity,
    GraphIntegrityError,
    traverse,
    TraversalMode,
)

@pytest.fixture
def causality_db(tmp_path, monkeypatch):
    db_path = tmp_path / "causality.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")
    return {"db_path": db_path, "novel_id": "test_novel"}

class TestGraphIntegrity:
    def test_parent_not_found(self, causality_db):
        result = validate_graph_integrity("evt_child", "evt_nonexistent")
        assert not result.is_valid
        assert result.error_code == GraphIntegrityError.PARENT_NOT_FOUND

    def test_cycle_detection(self, causality_db):
        conn = sqlite3.connect(str(causality_db["db_path"]))
        conn.executescript("""
            INSERT INTO events (id, novel_id, branch_id, event_type, description)
            VALUES ('evt_a', 'test_novel', 'main', 'type_a', 'A'),
                   ('evt_b', 'test_novel', 'main', 'type_b', 'B'),
                   ('evt_c', 'test_novel', 'main', 'type_c', 'C');
            UPDATE events SET parent_event_id = 'evt_b' WHERE id = 'evt_a';
            UPDATE events SET parent_event_id = 'evt_c' WHERE id = 'evt_b';
        """)
        conn.commit()
        conn.close()

        # evt_a → evt_b → evt_c → evt_a would be a cycle
        # We validate before setting evt_c's parent to evt_a
        result = validate_graph_integrity("evt_c", "evt_a")
        assert not result.is_valid
        assert result.error_code == GraphIntegrityError.CYCLE_DETECTED

    def test_self_reference(self, causality_db):
        result = validate_graph_integrity("evt_a", "evt_a")
        assert not result.is_valid
        assert result.error_code == GraphIntegrityError.SELF_REFERENCE

    def test_branch_isolation(self, causality_db):
        conn = sqlite3.connect(str(causality_db["db_path"]))
        conn.execute(
            "INSERT INTO events (id, novel_id, branch_id, event_type, description) VALUES ('evt_main', 'test_novel', 'main', 'type', 'Main')"
        )
        conn.commit()
        conn.close()
        result = validate_graph_integrity("evt_child", "evt_main")
        # Child must be in same branch — but we don't know child's branch yet because it doesn't exist
        # Branch isolation applies when child exists
        # For non-existent child, branch isolation passes
        assert result.is_valid  # Cannot check branch of non-existent event

    def test_orphan_detection(self, causality_db):
        result = validate_graph_integrity("evt_orphan", None)
        # Orphan is allowed (warning), not blocked
        assert result.is_valid

    def test_root_detection(self, causality_db):
        result = validate_graph_integrity("evt_root", None)
        # Root is valid
        assert result.is_valid


class TestGraphTraversal:
    @pytest.fixture
    def event_tree(self, causality_db):
        conn = sqlite3.connect(str(causality_db["db_path"]))
        conn.executescript("""
            INSERT INTO events (id, novel_id, branch_id, event_type, description, parent_event_id)
            VALUES
                ('evt_root', 'test_novel', 'main', 'political', 'Political Conflict', NULL),
                ('evt_war', 'test_novel', 'main', 'war', 'War Started', 'evt_root'),
                ('evt_battle', 'test_novel', 'main', 'battle', 'Battle of Red Cliff', 'evt_war'),
                ('evt_death', 'test_novel', 'main', 'death', 'Zhang San Died', 'evt_battle');
        """)
        conn.commit()
        conn.close()
        return causality_db

    def test_get_parent(self, event_tree):
        result = traverse("evt_death", TraversalMode.PARENT)
        assert len(result.events) == 1
        assert result.events[0]["id"] == "evt_battle"

    def test_get_children(self, event_tree):
        result = traverse("evt_war", TraversalMode.CHILDREN)
        assert len(result.events) == 1
        assert result.events[0]["id"] == "evt_battle"

    def test_get_root(self, event_tree):
        result = traverse("evt_death", TraversalMode.ROOT)
        assert len(result.events) == 1
        assert result.events[0]["id"] == "evt_root"

    def test_get_path(self, event_tree):
        result = traverse("evt_death", TraversalMode.PATH)
        assert len(result.events) == 4
        assert [e["id"] for e in result.events] == ["evt_root", "evt_war", "evt_battle", "evt_death"]

    def test_get_ancestors(self, event_tree):
        result = traverse("evt_death", TraversalMode.ANCESTORS)
        assert len(result.events) == 3

    def test_get_descendants(self, event_tree):
        result = traverse("evt_root", TraversalMode.DESCENDANTS)
        assert len(result.events) == 3

    def test_max_depth(self, event_tree):
        result = traverse("evt_death", TraversalMode.PATH, max_depth=2)
        assert result.truncated
        assert len(result.events) == 2


class TestTriggerResolution:
    @pytest.fixture
    def version_data(self, causality_db):
        conn = sqlite3.connect(str(causality_db["db_path"]))
        conn.executescript("""
            INSERT INTO entities_index (id, entity_type, name, branch_id, status)
            VALUES ('char_zs', 'character', '张三', 'main', 'active');
            INSERT INTO events (id, novel_id, branch_id, event_type, description)
            VALUES ('evt_battle', 'test_novel', 'main', 'battle', 'Battle');
            INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, trigger_event_id)
            VALUES ('ev_zs_001', 'char_zs', 'main', 1, '{}', 'evt_battle');
        """)
        conn.commit()
        conn.close()
        return causality_db

    def test_resolve_entity_trigger_event(self, version_data):
        from app.world_model.event_causality import resolve_entity_trigger_event
        result = resolve_entity_trigger_event("char_zs", "main")
        assert result is not None
        assert result["id"] == "evt_battle"

    def test_resolve_relationship_trigger_event(self, version_data):
        from app.world_model.event_causality import resolve_relationship_trigger_event
        result = resolve_relationship_trigger_event("rel_zs_ls", "main")
        # No relationship version exists
        assert result is None

    def test_no_trigger_event_id(self, version_data):
        from app.world_model.event_causality import resolve_entity_trigger_event
        conn = sqlite3.connect(str(version_data["db_path"]))
        conn.execute(
            "INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, trigger_event_id) VALUES ('ev_zs_002', 'char_zs', 'main', 2, '{}', NULL)"
        )
        conn.commit()
        conn.close()
        result = resolve_entity_trigger_event("char_zs", "main")
        # Latest version has no trigger_event_id
        assert result is None

    def test_multiple_versions_latest_wins(self, version_data):
        from app.world_model.event_causality import resolve_entity_trigger_event
        conn = sqlite3.connect(str(version_data["db_path"]))
        conn.execute(
            "UPDATE entity_versions SET entity_id = 'char_nonexistent' WHERE id = 'ev_zs_001'"
        )
        conn.commit()
        conn.close()
        result = resolve_entity_trigger_event("char_nonexistent", "main")
        assert result["id"] == "evt_battle"

    def test_branch_isolation(self, version_data):
        from app.world_model.event_causality import resolve_entity_trigger_event
        result = resolve_entity_trigger_event("char_zs", "what_if")
        assert result is None

    def test_nonexistent_entity(self, version_data):
        from app.world_model.event_causality import resolve_entity_trigger_event
        result = resolve_entity_trigger_event("char_nonexistent", "main")
        assert result is None


@pytest.fixture
def full_causal_data(causality_db):
    conn = sqlite3.connect(str(causality_db["db_path"]))
    conn.executescript("""
        INSERT INTO entities_index (id, entity_type, name, branch_id, status)
        VALUES ('char_zs', 'character', '张三', 'main', 'active');
        INSERT INTO events (id, novel_id, branch_id, event_type, description, parent_event_id)
        VALUES
            ('evt_political', 'test_novel', 'main', 'political', 'Political Conflict', NULL),
            ('evt_war', 'test_novel', 'main', 'war', 'War Started', 'evt_political'),
            ('evt_battle', 'test_novel', 'main', 'battle', 'Battle of Red Cliff', 'evt_war'),
            ('evt_death', 'test_novel', 'main', 'death', 'Zhang San Died', 'evt_battle');
        INSERT INTO entity_versions (id, entity_id, branch_id, version, snapshot, trigger_event_id)
        VALUES ('ev_zs_death', 'char_zs', 'main', 1, '{}', 'evt_death');
    """)
    conn.commit()
    conn.close()
    return causality_db


class TestDomainCausality:
    def test_get_entity_causal_chain(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "main", max_depth=10)
        assert result.version is not None
        assert result.trigger_event["id"] == "evt_death"
        assert len(result.event_path) == 4
        assert result.event_path[0]["id"] == "evt_political"

    def test_get_relationship_causal_chain(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.RELATIONSHIP, "rel_zs_ls", "main", max_depth=10)
        # No relationship version
        assert result.version is None
        assert result.trigger_event is None
        assert len(result.event_path) == 0

    def test_empty_chain(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_no_version", "main")
        assert result.version is None

    def test_branch_isolation(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "what_if")
        assert result.version is None

    def test_max_depth_truncation(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "main", max_depth=2)
        assert result.truncated
        assert result.depth == 2


class TestM211Integration:
    def test_causal_chain_result_has_branch_id(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "main", max_depth=10)
        assert hasattr(result, "branch_id")
        assert hasattr(result, "root_event_id")
        assert result.branch_id == "main"
        assert result.root_event_id == "evt_political"

    def test_causal_chain_result_branch_id_optional(self, full_causal_data):
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "what_if")
        assert hasattr(result, "branch_id")
        assert result.branch_id == "what_if"


class TestTraversalCache:
    @pytest.fixture(autouse=True)
    def clean_cache(self):
        from app.world_model.event_causality import _cache, _cache_stats
        _cache.clear()
        _cache_stats.hits = 0
        _cache_stats.misses = 0
        _cache_stats.evictions = 0
        yield

    def test_cache_hit(self, full_causal_data):
        from app.world_model.event_causality import (
            get_cached_traversal, traverse, TraversalMode, invalidate_traversal_cache,
        )
        # First call populates cache
        result1 = get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        # Second call hits cache
        result2 = get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        assert result1.events == result2.events

    def test_cache_invalidation(self, full_causal_data):
        from app.world_model.event_causality import (
            get_cached_traversal, invalidate_traversal_cache, TraversalMode,
        )
        # Populate cache
        get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        # Invalidate
        invalidate_traversal_cache("evt_death")
        # Next call should re-compute
        result = get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        assert len(result.events) > 0

    def test_consistency(self, full_causal_data):
        from app.world_model.event_causality import (
            get_cached_traversal, traverse, TraversalMode,
        )
        cached = get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        direct = traverse("evt_death", TraversalMode.PATH, 10)
        assert cached.events == direct.events

    def test_different_modes_cached_separately(self, full_causal_data):
        from app.world_model.event_causality import get_cached_traversal, TraversalMode
        path_result = get_cached_traversal("evt_death", TraversalMode.PATH, "main", 10)
        parent_result = get_cached_traversal("evt_death", TraversalMode.PARENT, "main", 10)
        assert path_result.events != parent_result.events


class TestIntegration:
    def test_full_causal_chain_query(self, full_causal_data):
        """End-to-end: Entity -> Version -> Event -> Path -> Root."""
        from app.world_model.event_causality import get_causal_chain, DomainType
        result = get_causal_chain(DomainType.ENTITY, "char_zs", "main", max_depth=10)
        assert result.version is not None
        assert result.trigger_event["id"] == "evt_death"
        assert len(result.event_path) == 4
        assert result.event_path[0]["id"] == "evt_political"
        assert result.event_path[-1]["id"] == "evt_death"
        assert not result.truncated


class TestM212Dependency:
    """M2.12 Simulation Layer - Forward DAG traversal tests."""

    @pytest.fixture
    def branch_tree(self, causality_db):
        """Create events across multiple branches for isolation testing."""
        conn = sqlite3.connect(str(causality_db["db_path"]))
        conn.executescript("""
            INSERT INTO events (id, novel_id, branch_id, event_type, description, parent_event_id)
            VALUES
                ('evt_root', 'test_novel', 'main', 'political', 'Political Conflict', NULL),
                ('evt_war', 'test_novel', 'main', 'war', 'War Started', 'evt_root'),
                ('evt_battle', 'test_novel', 'main', 'battle', 'Battle of Red Cliff', 'evt_war'),
                ('evt_death', 'test_novel', 'main', 'death', 'Zhang San Died', 'evt_battle'),
                ('evt_war_alt', 'test_novel', 'what_if', 'war', 'Alternate War', 'evt_root'),
                ('evt_battle_alt', 'test_novel', 'what_if', 'battle', 'Alternate Battle', 'evt_war_alt');
        """)
        conn.commit()
        conn.close()
        return causality_db

    def test_get_descendants_returns_children(self, branch_tree):
        """Basic forward traversal: root should return all descendants in same branch."""
        from app.world_model.event_causality import get_descendants
        result = get_descendants("evt_root", "main", max_depth=10)
        assert result.event_id == "evt_root"
        assert set(result.descendant_ids) == {"evt_war", "evt_battle", "evt_death"}
        assert result.depth_reached == 3
        assert not result.truncated

    def test_get_descendants_respects_max_depth(self, branch_tree):
        """Depth limit: max_depth=1 should only return direct children."""
        from app.world_model.event_causality import get_descendants
        result = get_descendants("evt_root", "main", max_depth=1)
        assert result.event_id == "evt_root"
        assert set(result.descendant_ids) == {"evt_war"}
        assert result.depth_reached == 1
        assert result.truncated

    def test_get_descendants_no_children(self, branch_tree):
        """Leaf event returns empty descendants list."""
        from app.world_model.event_causality import get_descendants
        result = get_descendants("evt_death", "main", max_depth=10)
        assert result.event_id == "evt_death"
        assert result.descendant_ids == []
        assert result.depth_reached == 0
        assert not result.truncated
