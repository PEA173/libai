# backend/app/world_model/m2_11/tests/fixtures/causal_cases.py
import pytest
import sqlite3
from app.world_model.init_db import init_world_model_db


@pytest.fixture
def causal_chain_result(tmp_path, monkeypatch):
    """Create a CausalChainResult with full data for M2.11 testing."""
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(
        "app.world_model.init_db.get_world_model_db_path",
        lambda novel_id: db_path,
    )
    init_world_model_db(novel_id="test_novel", novel_name="测试小说")

    conn = sqlite3.connect(str(db_path))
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
        VALUES ('ev_zs_death', 'char_zs', 'main', 1, '{"status": "dead"}', 'evt_death');
    """)
    conn.commit()
    conn.close()

    from app.world_model.event_causality import get_causal_chain, DomainType
    return get_causal_chain(DomainType.ENTITY, "char_zs", "main", max_depth=10)
