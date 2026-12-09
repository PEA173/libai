"""聊天图片 content block 的提取、限制与视觉转写。"""
import base64

import pytest

from app.services import chat_vision


def _messages(url: str):
    return [{"role": "user", "content": [
        {"type": "text", "text": "看看这张图"},
        {"type": "image_url", "image_url": {"url": url}},
    ]}]


def test_extract_data_url_image():
    raw = b"fake-png-bytes"
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    images = chat_vision.extract_user_images(_messages(url))
    assert len(images) == 1
    assert images[0]["mime"] == "image/png"
    assert base64.b64decode(images[0]["data"]) == raw


def test_reject_non_data_url_and_bad_base64():
    assert chat_vision.extract_user_images(_messages("https://example.com/a.png")) == []
    with pytest.raises(ValueError, match="不完整"):
        chat_vision.extract_user_images(_messages("data:image/png;base64,%%%not-base64"))


def test_plain_text_messages_have_no_images():
    assert chat_vision.extract_user_images([{"role": "user", "content": "你好"}]) == []


@pytest.mark.asyncio
async def test_no_vision_model_returns_actionable_error(monkeypatch):
    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [])
    with pytest.raises(ValueError, match="视觉模型"):
        await chat_vision.describe_user_images([{"mime": "image/png", "data": "eA=="}])


@pytest.mark.asyncio
async def test_local_engine_uses_small_image_and_long_timeout(monkeypatch):
    """本机视觉引擎是 CPU 推理：768px + 300s 才能跑完，不能用云端那套参数。"""
    from unittest.mock import AsyncMock

    import app.core.llm_helper as llm_helper

    monkeypatch.setattr("app.api.cover._vision_capable_models", lambda: [{
        "modelId": "vision-local", "provider": "local-engine",
        "baseUrl": "http://127.0.0.1:8090/v1", "enabled": True,
    }])
    seen = {}

    def fake_prepare(data, **kwargs):
        seen.update(kwargs)
        return b"jpeg", "image/jpeg", {}

    monkeypatch.setattr("app.api.cover._prepare_vision_image", fake_prepare)
    call = AsyncMock(return_value="图里是一张表格")
    monkeypatch.setattr(llm_helper, "call_llm", call)

    text = await chat_vision.describe_user_images(
        [{"mime": "image/png", "data": "eA==", "bytes": 1}]
    )
    assert "图里是一张表格" in text
    assert seen["max_edge"] <= 768
    assert call.await_args.kwargs["timeout_seconds"] >= 240
