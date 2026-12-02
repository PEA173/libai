import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.api import incubate


@pytest.mark.asyncio
async def test_incubate_tool_loop_disabled():
    """测试当 INCUBATE_TOOL_LOOP 关闭时，走基础 _call_llm_active"""
    with patch.object(incubate, "INCUBATE_TOOL_LOOP", False):
        with patch.object(incubate, "_call_llm_active", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = "llm_result_sample"
            res = await incubate._call_incubate_generation([{"role": "user", "content": "hi"}])
            assert res == "llm_result_sample"
            mock_llm.assert_awaited_once()


@pytest.mark.asyncio
async def test_incubate_tool_loop_enabled_success():
    """测试当 INCUBATE_TOOL_LOOP 开启且 DSH 正常时，走 DSH 路径"""
    mock_dsh_res = MagicMock()
    mock_dsh_res.ok = True
    mock_dsh_res.status = "ok"
    mock_dsh_res.text = "dsh_result_sample"

    with patch.object(incubate, "INCUBATE_TOOL_LOOP", True):
        with patch("app.core.dsh_bridge.run_assistant_task", new_callable=AsyncMock) as mock_dsh:
            mock_dsh.return_value = mock_dsh_res
            with patch.object(incubate, "_call_llm_active", new_callable=AsyncMock) as mock_llm:
                res = await incubate._call_incubate_generation([{"role": "user", "content": "hi"}])
                assert res == "dsh_result_sample"
                mock_dsh.assert_awaited_once()
                mock_llm.assert_not_awaited()


@pytest.mark.asyncio
async def test_incubate_tool_loop_enabled_dsh_fail_fallback():
    """测试当 INCUBATE_TOOL_LOOP 开启但 DSH 返回失败状态时，平滑降级走 _call_llm_active"""
    mock_dsh_res = MagicMock()
    mock_dsh_res.ok = False
    mock_dsh_res.status = "error"
    mock_dsh_res.text = ""

    with patch.object(incubate, "INCUBATE_TOOL_LOOP", True):
        with patch("app.core.dsh_bridge.run_assistant_task", new_callable=AsyncMock) as mock_dsh:
            mock_dsh.return_value = mock_dsh_res
            with patch.object(incubate, "_call_llm_active", new_callable=AsyncMock) as mock_llm:
                mock_llm.return_value = "fallback_llm_result"
                res = await incubate._call_incubate_generation([{"role": "user", "content": "hi"}])
                assert res == "fallback_llm_result"
                mock_dsh.assert_awaited_once()
                mock_llm.assert_awaited_once()


@pytest.mark.asyncio
async def test_incubate_tool_loop_enabled_dsh_exception_fallback():
    """测试当 INCUBATE_TOOL_LOOP 开启但 DSH 抛出异常时，平滑降级走 _call_llm_active"""
    with patch.object(incubate, "INCUBATE_TOOL_LOOP", True):
        with patch("app.core.dsh_bridge.run_assistant_task", new_callable=AsyncMock) as mock_dsh:
            mock_dsh.side_effect = RuntimeError("Bridge subprocess crashed")
            with patch.object(incubate, "_call_llm_active", new_callable=AsyncMock) as mock_llm:
                mock_llm.return_value = "fallback_llm_result_after_crash"
                res = await incubate._call_incubate_generation([{"role": "user", "content": "hi"}])
                assert res == "fallback_llm_result_after_crash"
                mock_dsh.assert_awaited_once()
                mock_llm.assert_awaited_once()
