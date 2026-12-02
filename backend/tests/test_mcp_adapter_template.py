"""MCP 适配器模板工具的参数容错（模型常把 adapter_name 当参数）。"""
from __future__ import annotations

import pytest

from app.core.mcp_tools import _mcp_get_adapter_template


@pytest.mark.asyncio
async def test_adapter_name_alias_is_normalized():
    r = await _mcp_get_adapter_template(adapter_name="wechat_chat_reader")
    assert r["success"] is True
    assert r["template_type"] == "wechat"
    assert "wechat" in r["code_template"].lower() or "微信" in r["code_template"]


@pytest.mark.asyncio
async def test_template_type_still_works():
    r = await _mcp_get_adapter_template(template_type="douyin")
    assert r["success"] is True
    assert r["template_type"] == "douyin"


@pytest.mark.asyncio
async def test_unknown_type_falls_back_to_general():
    r = await _mcp_get_adapter_template(template_type="not-a-real-adapter")
    assert r["success"] is True
    assert r["template_type"] == "general"
