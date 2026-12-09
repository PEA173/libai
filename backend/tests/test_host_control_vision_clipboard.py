"""桌面控制闭环：截图视觉理解、剪贴板边界与能力门禁。"""

import pytest

from app.core import host_control_tools as hct
from app.core.agent_tool_registry import AgentToolRegistry


@pytest.mark.asyncio
async def test_capture_screen_returns_vision_summary_without_png_bytes(monkeypatch):
    # _grab 是 _host_capture_screen 内部定义的同步函数；直接模拟线程结果即可。
    captured = {
        "path": "C:\\captures\\screen.png",
        "width": 1920,
        "height": 1080,
        "bytes": 123,
        "png": b"raw-png-bytes",
    }

    async def fake_grab_thread(func, *args, **kwargs):
        return dict(captured)

    monkeypatch.setattr(hct.asyncio, "to_thread", fake_grab_thread)

    async def fake_describe(png, url, title, question=""):
        assert png == b"raw-png-bytes"
        assert question == "错误框里写了什么"
        return {"available": True, "reason": "", "description": "有一个保存失败弹窗"}

    monkeypatch.setattr(
        "app.core.browser_action_tools._describe_browser_screenshot",
        fake_describe,
    )

    result = await hct._host_capture_screen(question="错误框里写了什么")
    assert result["success"] is True
    assert result["visual_summary"] == "有一个保存失败弹窗"
    assert result["vision_available"] is True
    assert "png" not in result


@pytest.mark.asyncio
async def test_capture_screen_vision_failure_is_explicit(monkeypatch):
    async def fake_to_thread(func, *args, **kwargs):
        return {
            "path": "C:\\captures\\screen.png",
            "width": 800,
            "height": 600,
            "bytes": 10,
            "png": b"png",
        }

    monkeypatch.setattr(hct.asyncio, "to_thread", fake_to_thread)

    async def fake_describe(png, url, title, question=""):
        return {"available": False, "reason": "vision_failed", "description": ""}

    monkeypatch.setattr(
        "app.core.browser_action_tools._describe_browser_screenshot",
        fake_describe,
    )
    result = await hct._host_capture_screen()
    assert result["success"] is True
    assert result["vision_available"] is False
    assert result["vision_reason"] == "vision_failed"
    assert result["visual_summary"] == ""


@pytest.mark.asyncio
async def test_clipboard_read_truncates_and_empty_write_rejected(monkeypatch):
    async def fake_to_thread(func, *args, **kwargs):
        return "秘" * 50

    monkeypatch.setattr(hct.asyncio, "to_thread", fake_to_thread)
    result = await hct._host_clipboard_read(max_chars=10)
    assert result["success"] is True
    assert result["text"] == "秘" * 10
    assert result["length"] == 50
    assert result["truncated"] is True

    rejected = await hct._host_clipboard_write("")
    assert rejected["success"] is False


def test_new_host_tools_require_computer_use_capability():
    hct.initialize_host_control_tools()
    for name in ("host.capture_screen", "host.clipboard_read", "host.clipboard_write"):
        meta = AgentToolRegistry.get_tool_metadata(name)
        assert meta is not None
        assert meta["permission_level"] == "SYSTEM"
        assert meta["capability"] == "computer_use"

    capture = AgentToolRegistry.get_tool_metadata("host.capture_screen")
    assert "analyze" in capture["schema"]["properties"]
    assert "question" in capture["schema"]["properties"]
