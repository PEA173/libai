"""Tests for crawler database split"""
import asyncio
import pytest
from pathlib import Path
from app.core.database import init_crawler_tables, get_db, get_standalone_db
from app.core.paths import CRAWLER_DB_PATH


@pytest.mark.asyncio
async def test_crawler_db_creates_tables():
    """crawler.db should have ranking and meme tables"""
    await init_crawler_tables()
    assert CRAWLER_DB_PATH.exists()

    db = await get_standalone_db("crawler")
    try:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        tables = {row[0] for row in await cursor.fetchall()}
        assert "ranking_books" in tables
        assert "memes" in tables
        assert "daily_ranking_snapshots" in tables
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_crawler_db_is_idempotent():
    """Running init twice should not fail"""
    await init_crawler_tables()
    await init_crawler_tables()  # Second call should be a no-op


@pytest.mark.asyncio
async def test_get_db_crawler_returns_separate_db():
    """get_db('crawler') should connect to crawler.db"""
    db = await get_standalone_db("crawler")
    try:
        cursor = await db.execute("PRAGMA database_list")
        rows = await cursor.fetchall()
        db_paths = [row[2] for row in rows]
        assert any("crawler.db" in p for p in db_paths)
    finally:
        await db.close()
