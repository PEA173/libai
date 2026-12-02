import pytest
from app.core.mcp_tools import _mcp_discover_catalog, _mcp_mount_preset, MCP_PRESET_CATALOG
from app.core.subagent_tools import _invoke_subagent, BUILTIN_SUBAGENT_PROMPTS
from app.core.agent_tool_registry import AgentToolRegistry

@pytest.mark.asyncio
async def test_mcp_discover_catalog():
    # 1. Discover all presets
    res = await _mcp_discover_catalog()
    assert res["success"] is True
    all_presets = res["presets"]
    assert len(all_presets) == len(MCP_PRESET_CATALOG)
    ids = [p["id"] for p in all_presets]
    assert "sqlite_story_db" in ids
    assert "web_research_fetcher" in ids
    assert "filesystem_doc_bridge" in ids

    # 2. Filter by category
    res_db = await _mcp_discover_catalog(category="database")
    db_presets = res_db["presets"]
    assert len(db_presets) >= 1
    assert db_presets[0]["id"] == "sqlite_story_db"

    # 3. Search by keyword
    res_search = await _mcp_discover_catalog(query="微信")
    search_presets = res_search["presets"]
    assert len(search_presets) >= 1
    assert search_presets[0]["id"] == "wechat_article_sync"

@pytest.mark.asyncio
async def test_mcp_mount_preset():
    # Test mounting a valid preset
    res = await _mcp_mount_preset(preset_id="sqlite_story_db")
    # In test environment, it either mounts successfully or reports result
    assert "success" in res
    if res["success"]:
        assert "sqlite_story_db" in res.get("server_name", "")

    # Test invalid preset
    res_err = await _mcp_mount_preset(preset_id="non_existent_preset")
    assert res_err["success"] is False
    assert "未找到" in res_err.get("error", "")

def test_subagent_role_definitions():
    assert "review_de_ai" in BUILTIN_SUBAGENT_PROMPTS
    assert "character_advisor" in BUILTIN_SUBAGENT_PROMPTS
    assert "world_architect" in BUILTIN_SUBAGENT_PROMPTS
    assert "plot_analyst" in BUILTIN_SUBAGENT_PROMPTS
    assert "polishing_expert" in BUILTIN_SUBAGENT_PROMPTS

def test_tool_registry_registration():
    from app.core.subagent_tools import initialize_subagent_tools
    from app.core.mcp_tools import initialize_mcp_tools
    initialize_subagent_tools()
    initialize_mcp_tools()
    tool_names = AgentToolRegistry.get_tool_names()
    assert "invoke_subagent" in tool_names
    assert "mcp_discover_catalog" in tool_names
    assert "mcp_mount_preset" in tool_names

