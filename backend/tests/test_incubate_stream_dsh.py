import pytest
from app.api.incubate import _prepare_incubate_chat_messages, AssistantRequest
from app.core import dsh_bridge


@pytest.mark.asyncio
async def test_incubate_chat_prepare_messages():
    req = AssistantRequest(
        action="chat",
        stage="core_梗",
        content="给我推荐三个反套路核心梗",
        history=[{"role": "user", "content": "你好"}, {"role": "assistant", "content": "你好！"}],
        novel_id="test-novel-1",
    )
    messages, stage_content = await _prepare_incubate_chat_messages(req)
    assert stage_content == "给我推荐三个反套路核心梗"
    assert len(messages) >= 3
    assert messages[0]["role"] == "system"
    assert "作品定位" in messages[0]["content"] or "对话要求" in messages[0]["content"] or "孵化" in messages[0]["content"]
    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"] == "给我推荐三个反套路核心梗"


@pytest.mark.asyncio
async def test_incubate_action_stream_prepare_messages():
    # 测试起草动作
    req_draft = AssistantRequest(
        action="draft",
        stage="core_梗",
        content="",
        novel_id="test-novel-1",
    )
    messages, stage_content = await _prepare_incubate_chat_messages(req_draft)
    assert "起草本阶段内容" in stage_content
    assert "当前阶段还没有内容" in stage_content
    assert "起草硬性要求" in messages[0]["content"]

    # 测试分析动作
    req_analyze = AssistantRequest(
        action="analyze",
        stage="core_梗",
        content="主角拥有因果倒置系统",
        novel_id="test-novel-1",
    )
    messages_a, stage_content_a = await _prepare_incubate_chat_messages(req_analyze)
    assert "分析当前内容" in stage_content_a
    assert "主角拥有因果倒置系统" in stage_content_a
    assert "输出格式规范" in messages_a[0]["content"]


@pytest.mark.asyncio
async def test_incubate_assistant_stream_endpoint(monkeypatch):
    from app.api.incubate import assistant_stream

    recorded = []

    async def fake_stream(prompt, **kwargs):
        recorded.append({"prompt": prompt, **kwargs})
        yield {"type": "thinking", "content": "正在思考"}
        yield {"type": "content", "content": "推荐方案"}
        yield {"type": "done", "elapsed_s": 0.2}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)

    req = AssistantRequest(
        action="chat",
        stage="core_梗",
        content="测试流式",
        novel_id="novel-inc-100",
    )
    response = await assistant_stream(req)
    assert response.status_code == 200
    assert response.media_type == "text/event-stream"

    # 读取流式帧
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk)

    full_output = "".join(chunks)
    assert "正在思考" in full_output
    assert "推荐方案" in full_output

    assert len(recorded) == 1
    assert recorded[0]["tier"] == "incubation"
    assert recorded[0]["novel_id"] == "novel-inc-100"
    # 流式孵化同样必须兜底合成 sid：前端漏传时当轮写操作不能被 fail-closed 误拒。
    assert str(recorded[0].get("chat_session_id") or "").startswith("incubate-")


@pytest.mark.asyncio
async def test_incubate_assistant_stream_keeps_explicit_session(monkeypatch):
    from app.api.incubate import assistant_stream

    recorded = []

    async def fake_stream(prompt, **kwargs):
        recorded.append({"prompt": prompt, **kwargs})
        yield {"type": "done", "elapsed_s": 0.1}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    req = AssistantRequest(
        action="chat",
        stage="core_梗",
        content="测试流式会话",
        novel_id="novel-inc-100",
        chat_session_id="incubate-explicit-1",
    )
    response = await assistant_stream(req)
    async for _chunk in response.body_iterator:
        pass

    assert recorded[0]["chat_session_id"] == "incubate-explicit-1", "显式会话不得被覆盖"
