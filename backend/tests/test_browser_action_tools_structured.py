"""
Unit tests for structured browser automation tools:
1. BrowserErrorCode enum and error format
2. browser.snapshot element ref assignments and caching
3. browser.interact ref validation and error reporting
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.browser_action_tools import (
    BrowserErrorCode,
    _browser_snapshot,
    _browser_interact,
    _BROWSER_SNAPSHOT_CACHE,
)


@pytest.fixture(autouse=True)
def clean_snapshots():
    _BROWSER_SNAPSHOT_CACHE.clear()
    yield
    _BROWSER_SNAPSHOT_CACHE.clear()


@pytest.mark.asyncio
async def test_browser_snapshot_assigns_structured_refs():
    """browser.snapshot should assign sequential refs (e1, e2, ...) to interactive elements."""
    mock_page = MagicMock()
    mock_page.evaluate = AsyncMock(return_value=[
        {"tag": "button", "text": "保存草稿", "type": "submit", "id": "save-btn", "selector": "#save-btn"},
        {"tag": "input", "text": "", "type": "text", "id": "title-input", "selector": "#title-input"},
    ])

    mock_sess = MagicMock()
    mock_sess.page = mock_page
    mock_sess.public_url = MagicMock(return_value="http://localhost:5200/editor")
    mock_sess.title = "测试作品 - 章节编辑"
    mock_sess.loading = False

    mock_svc = MagicMock()
    mock_svc.get = AsyncMock(return_value=mock_sess)

    with patch("app.services.web_browser_service.get_web_browser_service", return_value=mock_svc):
        res = await _browser_snapshot(session_id="sess_1")
        assert res["success"] is True
        assert res["url"] == "http://localhost:5200/editor"
        assert res["element_count"] == 2
        assert len(res["elements"]) == 2
        assert res["elements"][0]["ref"] == "e1"
        assert res["elements"][0]["text"] == "保存草稿"
        assert res["elements"][1]["ref"] == "e2"
        assert "sess_1" in _BROWSER_SNAPSHOT_CACHE


@pytest.mark.asyncio
async def test_browser_interact_fails_on_missing_or_invalid_ref():
    """Interacting with a non-existent ref must fail with ref_not_found error code."""
    mock_page = MagicMock()
    mock_sess = MagicMock()
    mock_sess.page = mock_page

    mock_svc = MagicMock()
    mock_svc.get = AsyncMock(return_value=mock_sess)

    with patch("app.services.web_browser_service.get_web_browser_service", return_value=mock_svc):
        # Without any snapshot taken
        res = await _browser_interact(session_id="sess_2", action="click", ref="e99")
        assert res["success"] is False
        assert res["error_code"] == BrowserErrorCode.REF_NOT_FOUND
        assert "不存在或已过期" in res["error"]


@pytest.mark.asyncio
async def test_browser_interact_fails_when_page_navigated_away():
    """When page navigates away after a snapshot, interacting with stale elements must be rejected."""
    # 1. Take snapshot on URL A
    mock_page = MagicMock()
    mock_page.evaluate = AsyncMock(return_value=[
        {"tag": "button", "text": "确认提交", "type": "submit", "id": "sub-btn", "selector": "#sub-btn"},
    ])
    mock_sess = MagicMock()
    mock_sess.page = mock_page
    mock_sess.public_url = MagicMock(return_value="http://localhost:5200/editor/page1")
    mock_sess.title = "第 1 页"
    mock_sess.loading = False

    mock_svc = MagicMock()
    mock_svc.get = AsyncMock(return_value=mock_sess)

    with patch("app.services.web_browser_service.get_web_browser_service", return_value=mock_svc):
        snap_res = await _browser_snapshot(session_id="sess_nav")
        assert snap_res["success"] is True
        assert snap_res["elements"][0]["ref"] == "e1"

        # 2. Simulate user/action navigating to URL B
        mock_sess.public_url = MagicMock(return_value="http://localhost:5200/editor/page2")

        # 3. Interacting with e1 should be rejected as stale
        act_res = await _browser_interact(session_id="sess_nav", action="click", ref="e1")
        assert act_res["success"] is False
        assert act_res["error_code"] == BrowserErrorCode.REF_NOT_FOUND
        assert "页面已发生跳转" in act_res["error"]

