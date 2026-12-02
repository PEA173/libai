"""Task 8: Migration Integration — TDD RED Phase.

Tests for M2.20 database migration.

Migration requirements:
    - Idempotent (CREATE TABLE IF NOT EXISTS)
    - Does not break existing M2.8-M2.19 schema
    - Creates 4 new tables: artifacts, reviews, snapshots, publishing_exports
    - Creates indexes for query performance
    - Updates schema_version to 2.20
"""
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest


class TestMigration220:
    """Test M2.20 migration."""

    @pytest.fixture
    def db_path(self):
        """Create a temporary database for testing."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            path = f.name
        yield Path(path)
        # Cleanup
        if os.path.exists(path):
            os.unlink(path)

    @pytest.fixture
    def conn(self, db_path):
        """Create a database connection."""
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.close()

    def test_migration_220_function_exists(self):
        """Verify migrate_m2_20 function exists."""
        from app.m2_20.migration import run_m2_20_migration
        assert callable(run_m2_20_migration)

    def test_migration_creates_artifacts_table(self, conn):
        """Verify migration creates artifacts table."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        # Check table exists
        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='artifacts'"
        ).fetchone()
        assert result is not None

    def test_migration_creates_reviews_table(self, conn):
        """Verify migration creates reviews table."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='reviews'"
        ).fetchone()
        assert result is not None

    def test_migration_creates_snapshots_table(self, conn):
        """Verify migration creates snapshots table."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='snapshots'"
        ).fetchone()
        assert result is not None

    def test_migration_creates_publishing_exports_table(self, conn):
        """Verify migration creates publishing_exports table."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='publishing_exports'"
        ).fetchone()
        assert result is not None

    def test_migration_idempotent(self, conn):
        """Verify migration can be run multiple times without error."""
        from app.m2_20.migration import run_m2_20_migration

        # Run twice
        run_m2_20_migration(conn)
        run_m2_20_migration(conn)

        # Should not raise
        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='artifacts'"
        ).fetchone()
        assert result is not None

    def test_migration_creates_indexes(self, conn):
        """Verify migration creates indexes."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        # Check indexes exist
        indexes = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'"
        ).fetchall()
        index_names = {row[0] for row in indexes}

        # Should have at least some of these indexes
        expected_indexes = {
            "idx_artifacts_type",
            "idx_reviews_status",
            "idx_snapshots_artifact_version",
            "idx_publishing_exports_snapshot",
        }
        # At least one expected index should exist
        assert len(expected_indexes & index_names) > 0

    def test_artifacts_table_schema(self, conn):
        """Verify artifacts table has correct columns."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        columns = conn.execute("PRAGMA table_info(artifacts)").fetchall()
        column_names = {col[1] for col in columns}

        expected_columns = {"id", "type", "title", "content", "content_hash", "created_by"}
        assert expected_columns.issubset(column_names)

    def test_reviews_table_schema(self, conn):
        """Verify reviews table has correct columns."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        columns = conn.execute("PRAGMA table_info(reviews)").fetchall()
        column_names = {col[1] for col in columns}

        expected_columns = {"id", "artifact_id", "status", "decision_by"}
        assert expected_columns.issubset(column_names)

    def test_snapshots_table_schema(self, conn):
        """Verify snapshots table has correct columns."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        columns = conn.execute("PRAGMA table_info(snapshots)").fetchall()
        column_names = {col[1] for col in columns}

        expected_columns = {"id", "artifact_id", "version", "content", "content_hash", "parent_snapshot_id"}
        assert expected_columns.issubset(column_names)

    def test_publishing_exports_table_schema(self, conn):
        """Verify publishing_exports table has correct columns."""
        from app.m2_20.migration import run_m2_20_migration
        run_m2_20_migration(conn)

        columns = conn.execute("PRAGMA table_info(publishing_exports)").fetchall()
        column_names = {col[1] for col in columns}

        expected_columns = {"id", "snapshot_id", "format", "file_path"}
        assert expected_columns.issubset(column_names)


class TestMigrationIntegration:
    """Test M2.20 migration integration with existing schema."""

    @pytest.fixture
    def db_path(self):
        """Create a temporary database for testing."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            path = f.name
        yield Path(path)
        if os.path.exists(path):
            os.unlink(path)

    @pytest.fixture
    def conn_with_existing_schema(self, db_path):
        """Create a connection with existing M2.8-M2.19 schema."""
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")

        # Create a table that simulates existing schema
        conn.execute("""
            CREATE TABLE IF NOT EXISTS world_meta (
                id INTEGER PRIMARY KEY DEFAULT 1,
                novel_id TEXT NOT NULL,
                novel_name TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS entities_index (
                id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                name TEXT NOT NULL
            )
        """)
        conn.commit()
        yield conn
        conn.close()

    def test_migration_preserves_existing_tables(self, conn_with_existing_schema):
        """Verify M2.20 migration does not break existing tables."""
        from app.m2_20.migration import run_m2_20_migration

        conn = conn_with_existing_schema

        # Run M2.20 migration
        run_m2_20_migration(conn)

        # Check existing tables still exist
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        table_names = {row[0] for row in tables}

        assert "world_meta" in table_names
        assert "entities_index" in table_names

    def test_migration_adds_new_tables(self, conn_with_existing_schema):
        """Verify M2.20 Migration adds new tables alongside existing."""
        from app.m2_20.migration import run_m2_20_migration

        conn = conn_with_existing_schema

        # Run M2.20 migration
        run_m2_20_migration(conn)

        # Check new tables exist
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        table_names = {row[0] for row in tables}

        assert "artifacts" in table_names
        assert "reviews" in table_names
        assert "snapshots" in table_names
        assert "publishing_exports" in table_names
