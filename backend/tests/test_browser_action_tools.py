"""
Unit tests for Browser Action Tools (browser.open_url, browser.read_page, browser.list_tabs, browser.close_tab)
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.core.browser_action_tools import (
    _browser_open_url,
    _browser_read_page,
    _browser_list_tabs,
    _browser_close_tab,
    initialize_browser_action_tools,
)
from app.core.agent_tool_registry import AgentToolRegistry


@pytest.mark.asyncio
async def test_browser_action_tools_execution():
    # 1. 注册工具
    initialize_browser_action_tools()
    names = AgentToolRegistry.get_tool_names()
    assert "browser.open_url" in names
    assert "browser.read_page" in names
    assert "browser.list_tabs" in names
    assert "browser.close_tab" in names

    # 2. Mock web_browser_service
    mock_session = MagicMock()
    mock_session.session_id = "test_tab_001"
    mock_session.title = "测试小说网"
    mock_session.loading = False
    mock_session.public_url.return_value = "https://example.com/novel"
    mock_session.public_state.return_value = {
        "session_id": "test_tab_001",
        "url": "https://example.com/novel",
        "title": "测试小说网",
        "loading": False,
    }

    mock_svc = MagicMock()
    mock_svc.get = AsyncMock(return_value=None)
    mock_svc.create_session = AsyncMock(return_value=mock_session)
    mock_svc.navigate = AsyncMock(return_value=mock_session)
    mock_svc.get_page_text_content = AsyncMock(return_value={
        "title": "测试小说网",
        "url": "https://example.com/novel",
        "headings": ["第1章 觉醒", "第2章 突破"],
        "content": "这里是测试章节正文内容，天地玄黄，宇宙洪荒。",
        "total_chars": 20,
    })
    mock_svc.list_active_sessions.return_value = [mock_session.public_state()]
    mock_svc._close_session = AsyncMock()

    with patch("app.services.web_browser_service.get_web_browser_service", return_value=mock_svc):
        with patch("app.core.a2ui_commands.a2ui_emit", new_callable=AsyncMock) as mock_a2ui:
            # A. 测试打开网页
            res_open = await _browser_open_url("https://example.com/novel", session_id="test_tab_001", switch_to_tab=True)
            assert res_open["success"] is True
            assert res_open["session_id"] == "test_tab_001"
            assert res_open["url"] == "https://example.com/novel"
            assert mock_a2ui.called

            # B. 测试读取网页正文
            res_read = await _browser_read_page(session_id="test_tab_001", max_chars=100)
            assert res_read["success"] is True
            assert res_read["title"] == "测试小说网"
            assert "测试章节正文内容" in res_read["content"]
            assert len(res_read["headings"]) == 2

            # C. 测试列出标签页
            res_list = await _browser_list_tabs()
            assert res_list["success"] is True
            assert res_list["total"] == 1
            assert res_list["tabs"][0]["session_id"] == "test_tab_001"

            # D. 测试关闭标签页
            res_close = await _browser_close_tab("test_tab_001")
            assert res_close["success"] is True
            assert res_close["session_id"] == "test_tab_001"
            assert mock_svc._close_session.called
