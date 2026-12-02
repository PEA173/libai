import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.api.health import _repair_start_ollama, health_repair, _RepairRequest


@pytest.mark.asyncio
async def test_repair_start_ollama_already_running():
    mock_mgr = MagicMock()
    mock_mgr.is_ollama_responding = AsyncMock(return_value=True)

    with patch("app.core.ollama_manager.get_manager", return_value=mock_mgr):
        res = await _repair_start_ollama()
        assert res["success"] is True
        assert "运行中" in res["message"]


@pytest.mark.asyncio
async def test_repair_start_ollama_binary_missing():
    mock_mgr = MagicMock()
    mock_mgr.is_ollama_responding = AsyncMock(return_value=False)
    mock_mgr.binary_source = "missing"
    mock_mgr.binary_path = "/nonexistent/ollama"
    mock_mgr.embedded_binary_path = "/nonexistent/ollama"

    with patch("app.core.ollama_manager.get_manager", return_value=mock_mgr), \
         patch("os.path.exists", return_value=False):
        res = await _repair_start_ollama()
        assert res["success"] is False
        assert "未检测到 Ollama 引擎程序" in res["message"]


@pytest.mark.asyncio
async def test_repair_start_ollama_success():
    mock_mgr = MagicMock()
    # First call returns False, second call (in loop) returns True
    mock_mgr.is_ollama_responding = AsyncMock(side_effect=[False, True])
    mock_mgr.binary_source = "embedded"
    mock_mgr.binary_path = "backend/bin/ollama.exe"
    mock_mgr.start_service = AsyncMock(return_value=True)

    with patch("app.core.ollama_manager.get_manager", return_value=mock_mgr), \
         patch("os.path.exists", return_value=True):
        res = await _repair_start_ollama()
        assert res["success"] is True
        assert "已成功拉起" in res["message"]
        mock_mgr.start_service.assert_awaited_once()


@pytest.mark.asyncio
async def test_health_repair_endpoint_start_ollama():
    mock_mgr = MagicMock()
    mock_mgr.is_ollama_responding = AsyncMock(return_value=True)

    with patch("app.core.ollama_manager.get_manager", return_value=mock_mgr):
        req = _RepairRequest(action="start_ollama")
        res = await health_repair(req)
        assert res["success"] is True
        assert res["action"] == "start_ollama"
