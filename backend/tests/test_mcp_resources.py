# backend/tests/test_mcp_resources.py
import sqlite3
from unittest.mock import patch
import pytest
from app.core.mcp_resources import MCPResourceManager, mcp_resource_manager


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Ensure tests run strictly isolated from production database and vaults."""
    fake_db = tmp_path / "test_app.db"
    fake_vaults = tmp_path / "test_vaults"
    fake_vaults.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_PATH", str(fake_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")

    with sqlite3.connect(str(fake_db)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS world_settings (id INTEGER PRIMARY KEY, novel_id INTEGER, category TEXT, name TEXT, content TEXT, description TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS characters (id INTEGER PRIMARY KEY, novel_id INTEGER, name TEXT, alias TEXT, description TEXT, personality TEXT, background TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS outlines (id INTEGER PRIMARY KEY, novel_id INTEGER, title TEXT, content TEXT, chapter_range TEXT, sort_order INTEGER DEFAULT 0)")
        conn.execute("CREATE TABLE IF NOT EXISTS foreshadowings (id INTEGER PRIMARY KEY, novel_id INTEGER, title TEXT, content TEXT, category TEXT, recovery_level TEXT, status TEXT, plant_chapter INTEGER, priority INTEGER DEFAULT 0, description TEXT, resolve_chapter INTEGER)")
        conn.execute("CREATE TABLE IF NOT EXISTS item_trajectories (id INTEGER PRIMARY KEY, novel_id INTEGER, item_name TEXT, current_holder TEXT, current_location TEXT, status TEXT, last_chapter INTEGER, description TEXT, first_chapter INTEGER, timeline TEXT)")

    with patch("app.core.paths.DATABASE_PATH", fake_db):
        yield fake_db


@pytest.mark.asyncio
async def test_list_resources_empty_novel():
    """空小说应返回空概要"""
    result = await mcp_resource_manager.list_resources(999999)
    assert "资源总览" in result
    # 空小说没有数据，各类型应为空字符串


@pytest.mark.asyncio
async def test_get_unknown_resource_type():
    """未知资源类型应返回错误"""
    result = await mcp_resource_manager.get_resource(1, "unknown_type", 1)
    assert "错误" in result


@pytest.mark.asyncio
async def test_get_nonexistent_resource():
    """不存在的资源 ID 应返回错误"""
    result = await mcp_resource_manager.get_resource(999999, "character", 999999)
    assert "错误" in result


@pytest.mark.asyncio
async def test_list_single_type_invalid():
    """无效类型应返回错误"""
    result = await mcp_resource_manager.list_resources(1, "invalid_type")
    assert "错误" in result


def test_singleton_pattern():
    """MCPResourceManager 应为单例"""
    mgr1 = MCPResourceManager()
    mgr2 = MCPResourceManager()
    assert mgr1 is mgr2


def test_resource_types_defined():
    """资源类型列表应包含 5 种"""
    assert len(MCPResourceManager.RESOURCE_TYPES) == 5
    assert "world_setting" in MCPResourceManager.RESOURCE_TYPES
    assert "character" in MCPResourceManager.RESOURCE_TYPES
    assert "outline" in MCPResourceManager.RESOURCE_TYPES
    assert "foreshadowing" in MCPResourceManager.RESOURCE_TYPES
    assert "item_trajectory" in MCPResourceManager.RESOURCE_TYPES
