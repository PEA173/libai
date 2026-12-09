"""
Unit tests for Browser Action Tools (browser.open_url, browser.read_page, browser.list_tabs, browser.close_tab)
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.core import browser_action_tools as bat
from app.core.browser_action_tools import (
    _browser_open_url,
    _browser_read_page,
    _browser_list_tabs,
    _browser_close_tab,
    initialize_browser_action_tools,
)
from app.core.agent_tool_registry import AgentToolRegistry


@pytest.mark.asyncio
async def test_screenshot_vision_without_model_is_honest(monkeypatch):
    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [])
    result = await bat._describe_browser_screenshot(b"png", "https://example.com", "示例")
    assert result == {"available": False, "reason": "no_vision_model", "description": ""}


@pytest.mark.asyncio
async def test_screenshot_vision_sends_image_and_returns_summary(monkeypatch):
    import app.core.llm_helper as llm_helper

    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [{
        "modelId": "vision-test", "provider": "openai", "apiKey": "k", "baseUrl": "https://example.com/v1",
    }])
    monkeypatch.setattr(
        "app.api.cover._prepare_vision_image",
        lambda data, **kwargs: (b"jpeg", "image/jpeg", {}),
    )
    call = AsyncMock(return_value="页面中央有登录按钮")
    monkeypatch.setattr(llm_helper, "call_llm", call)

    result = await bat._describe_browser_screenshot(b"png", "https://example.com", "示例")
    assert result["available"] is True
    assert result["description"] == "页面中央有登录按钮"
    messages = call.await_args.kwargs["messages"]
    content = messages[1]["content"]
    assert any(part.get("type") == "image_url" for part in content)
    image_url = next(part["image_url"]["url"] for part in content if part.get("type") == "image_url")
    assert image_url.startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_screenshot_vision_local_engine_uses_small_image_and_long_timeout(monkeypatch):
    """本机视觉引擎是 CPU 推理：必须小图 + 长超时，否则必然被 90s 掐断。"""
    import app.core.llm_helper as llm_helper

    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [{
        "modelId": "vision-local", "provider": "local-engine",
        "baseUrl": "http://127.0.0.1:8090/v1",
    }])
    seen = {}

    def fake_prepare(data, **kwargs):
        seen.update(kwargs)
        return b"jpeg", "image/jpeg", {}

    monkeypatch.setattr("app.api.cover._prepare_vision_image", fake_prepare)
    call = AsyncMock(return_value="画面里有保存失败弹窗")
    monkeypatch.setattr(llm_helper, "call_llm", call)

    result = await bat._describe_browser_screenshot(b"png", "desktop://screen", "桌面")
    assert result["available"] is True
    assert seen["max_edge"] <= 768
    assert call.await_args.kwargs["timeout_seconds"] >= 240


@pytest.mark.asyncio
async def test_screenshot_vision_failure_keeps_screenshot(monkeypatch, tmp_path):
    import app.core.llm_helper as llm_helper
    from app.core import paths

    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [{
        "modelId": "vision-test", "provider": "openai", "apiKey": "k",
    }])
    monkeypatch.setattr("app.api.cover._prepare_vision_image", lambda data, **kwargs: (data, "image/png", {}))
    monkeypatch.setattr(llm_helper, "call_llm", AsyncMock(side_effect=RuntimeError("blind")))

    page = MagicMock()
    sess = MagicMock()
    sess.page = page
    sess.title = "示例"
    sess.public_url.return_value = "https://example.com"
    svc = MagicMock()
    svc.get = AsyncMock(return_value=sess)
    svc.capture_still = AsyncMock(return_value=b"\x89PNG\r\n\x1a\n-fake")
    monkeypatch.setattr("app.services.web_browser_service.get_web_browser_service", lambda: svc)

    result = await bat._browser_screenshot(session_id="tab1")
    assert result["success"] is True
    assert result["vision_available"] is False
    assert result["vision_reason"] == "vision_failed"
    assert result["visual_summary"] == ""
    assert __import__("pathlib").Path(result["path"]).is_file()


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
            open_kwargs = mock_a2ui.await_args.kwargs
            assert open_kwargs["target_url"] == "https://example.com/novel"
            assert open_kwargs["browser_session_id"] == "test_tab_001"
            assert "url=https%3A%2F%2Fexample.com%2Fnovel" in open_kwargs["view_path"]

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
