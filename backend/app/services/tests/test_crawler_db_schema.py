"""
Tests for crawler.db schema physical verification.
Verifies table existence, columns, types, defaults, PKs, and indexes.
"""
import sys
import pytest
import pytest_asyncio
import aiosqlite
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.paths import CRAWLER_DB_PATH


@pytest_asyncio.fixture(autouse=True)
async def ensure_crawler_db():
    from app.core.database import init_crawler_tables
    await init_crawler_tables()


@pytest.mark.asyncio
async def test_author_profiles_table_exists():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='author_profiles'"
        )
        row = await cursor.fetchone()
        assert row is not None, "author_profiles table should exist"


@pytest.mark.asyncio
async def test_author_profiles_schema():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute("PRAGMA table_info(author_profiles)")
        columns = await cursor.fetchall()
        col_map = {row[1]: row[2] for row in columns}

        expected = {
            "author_name": "TEXT",
            "platform": "TEXT",
            "calculated_weight": "REAL",
            "works_count": "INTEGER",
            "total_word_count": "INTEGER",
            "max_rank_achieved": "INTEGER",
            "completed_works": "INTEGER",
            "last_updated_at": "DATETIME",
        }
        for col_name, col_type in expected.items():
            assert col_name in col_map, f"Missing column: {col_name}"
            assert col_map[col_name] == col_type, (
                f"Column {col_name}: expected {col_type}, got {col_map[col_name]}"
            )


@pytest.mark.asyncio
async def test_author_profiles_default_weight():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute("PRAGMA table_info(author_profiles)")
        columns = await cursor.fetchall()
        col_defaults = {row[1]: row[4] for row in columns}

        assert col_defaults.get("calculated_weight") == "1.0", (
            f"calculated_weight default should be '1.0', got {col_defaults.get('calculated_weight')}"
        )


@pytest.mark.asyncio
async def test_author_profiles_primary_key():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute("PRAGMA table_info(author_profiles)")
        columns = await cursor.fetchall()
        pk_columns = [row[1] for row in columns if row[5] > 0]
        pk_columns.sort(key=lambda c: next(row[5] for row in columns if row[1] == c))

        assert pk_columns == ["author_name", "platform"], (
            f"Composite PK should be (author_name, platform), got {pk_columns}"
        )


@pytest.mark.asyncio
async def test_author_works_cache_table_exists():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='author_works_cache'"
        )
        row = await cursor.fetchone()
        assert row is not None, "author_works_cache table should exist"


@pytest.mark.asyncio
async def test_author_works_cache_schema():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute("PRAGMA table_info(author_works_cache)")
        columns = await cursor.fetchall()
        col_map = {row[1]: row[2] for row in columns}

        expected = {
            "id": "TEXT",
            "author_name": "TEXT",
            "title": "TEXT",
            "platform": "TEXT",
            "word_count": "INTEGER",
            "current_rank": "INTEGER",
        }
        for col_name, col_type in expected.items():
            assert col_name in col_map, f"Missing column: {col_name}"
            assert col_map[col_name] == col_type, (
                f"Column {col_name}: expected {col_type}, got {col_map[col_name]}"
            )


@pytest.mark.asyncio
async def test_author_works_cache_index():
    async with aiosqlite.connect(str(CRAWLER_DB_PATH)) as db:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_author_works_author'"
        )
        row = await cursor.fetchone()
        assert row is not None, "idx_author_works_author index should exist"
