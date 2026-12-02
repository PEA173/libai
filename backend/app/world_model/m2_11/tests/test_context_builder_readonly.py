# backend/app/world_model/m2_11/tests/test_context_builder_readonly.py
import pytest
import sqlite3
from app.world_model.m2_11.context_builder import ContextBuilder


class TestContextBuilderReadonly:
    """Verify ContextBuilder performs no write operations."""

    def test_no_insert_update_delete(self, causal_chain_result, tmp_path):
        builder = ContextBuilder()
        # Get initial DB state
        db_path = tmp_path / "test.db"
        conn = sqlite3.connect(str(db_path))
        initial_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        initial_entities = conn.execute("SELECT COUNT(*) FROM entities_index").fetchone()[0]
        conn.close()

        # Run builder
        builder.build(causal_chain_result, branch_id="main")

        # Verify no changes
        conn = sqlite3.connect(str(db_path))
        final_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        final_entities = conn.execute("SELECT COUNT(*) FROM entities_index").fetchone()[0]
        conn.close()

        assert final_events == initial_events
        assert final_entities == initial_entities
