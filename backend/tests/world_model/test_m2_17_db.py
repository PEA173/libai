# backend/tests/world_model/test_m2_17_db.py
import pytest
import tempfile
import os
from pathlib import Path
from app.world_model.m2_17.init_db import init_m2_17_db, get_m2_17_db_path


class TestM2_17Database:
    def test_init_creates_db_file(self, tmp_path):
        novel_id = "test_novel_001"
        db_path = tmp_path / f"{novel_id}_m2_17.db"
        init_m2_17_db(str(db_path))
        assert db_path.exists()

    def test_init_creates_tables(self, tmp_path):
        db_path = tmp_path / "test_m2_17.db"
        init_m2_17_db(str(db_path))
        import sqlite3
        conn = sqlite3.connect(str(db_path))
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        tables = {row[0] for row in cursor.fetchall()}
        assert "enhancements" in tables
        assert "summary_artifacts" in tables
        conn.close()

    def test_init_idempotent(self, tmp_path):
        db_path = tmp_path / "test_m2_17_idempotent.db"
        init_m2_17_db(str(db_path))
        init_m2_17_db(str(db_path))  # Second call should not fail
        assert db_path.exists()
