# backend/tests/test_v1_group_chat.py
# V1 群聊专项测试：角色/预算/重复/错误/用法

import asyncio
from unittest.mock import patch, AsyncMock

import pytest
from app.api.group_chat import (
    get_role_by_turn, ROLES,
    check_duplicate_level, estimate_input_budget, truncate_context,
    _run_group_chat_core, _run_group_chat_with_sse, classify_error,
    resolve_model_credentials,
)


@pytest.fixture(autouse=True)
def _isolate_cross_session_memory(monkeypatch):
    """核心执行器收尾会提取/保存跨会话记忆（真实 LLM + 网络）。

    单测必须打桩：否则跑完一轮要等真实请求，本机实测 >180s 甚至挂住。
    """
    async def _none(*args, **kwargs):
        return None

    monkeypatch.setattr("app.api.group_chat.extract_session_memory", _none)
    monkeypatch.setattr("app.api.group_chat.save_memory", _none)


def test_role_rotation_1_model():
    assert get_role_by_turn(0)["name"] == "发起者"

def test_role_rotation_2_models():
    assert [get_role_by_turn(i)["name"] for i in range(2)] == ["发起者","挑战者"]

def test_role_rotation_3_models():
    assert [get_role_by_turn(i)["name"] for i in range(3)] == ["发起者","挑战者","整合者"]

def test_role_rotation_4_models():
    assert [get_role_by_turn(i)["name"] for i in range(4)] == ["发起者","挑战者","整合者","补充者"]

def test_role_rotation_5plus():
    assert [get_role_by_turn(i)["name"] for i in range(5)] == ["发起者","挑战者","整合者","补充者","发起者"]
    assert [get_role_by_turn(i)["name"] for i in range(8)] == ["发起者","挑战者","整合者","补充者","发起者","挑战者","整合者","补充者"]

def test_estimate_budget():
    msgs = [{"content":"hello world " * 100}]
    budget = estimate_input_budget(msgs)
    assert budget > 0
    # truncate must keep system and user
    long_msgs = [{"role":"system","content":"sys"},{"role":"user","content":"q"},{"role":"assistant","content":"a"*5000},{"role":"assistant","content":"b"*5000}]
    truncated = truncate_context(long_msgs.copy(), max_chars=6000)
    assert truncated[0]["content"] == "sys"
    assert truncated[1]["content"] == "q"

def test_duplicate_exact():
    hist = [{"role":"user","content":"q"}, {"role":"assistant","status":"success","content":"我喜欢猫，它很可爱","model_name":"A"}]
    res = check_duplicate_level("我喜欢猫，它很可爱", hist)
    assert res["level"] == "EXACT_DUPLICATE"
    assert res["duplicate_of"] == "A"

def test_duplicate_valid_different():
    hist = [{"role":"user","content":"q"}, {"role":"assistant","status":"success","content":"我喜欢猫，它很可爱","model_name":"A"}]
    res = check_duplicate_level("完全不同的观点：世界观需要重构，建议引入时间线分支", hist)
    assert res["level"] == "VALID_DIFFERENT"
    assert res["duplicate_of"] is None

def test_duplicate_short():
    hist = [{"role":"user","content":"q"}, {"role":"assistant","status":"success","content":"好的","model_name":"A"}]
    # short duplicate shouldn't be HIGH, but if exact short, may be EXACT
    res = check_duplicate_level("好的", hist)
    assert res["level"] in ("EXACT_DUPLICATE","SHORT_DUPLICATE","VALID_DIFFERENT")

def test_classify_error():
    assert classify_error("模型调用超时（180s）") == "TIMEOUT"
    assert classify_error("显存不足") == "VRAM"
    assert classify_error("余额不足") == "QUOTA"
    assert classify_error("已取消") == "CANCELLED"
    assert classify_error("401 unauthorized") == "AUTH"
    assert classify_error("404 not found") == "MODEL_NOT_FOUND"
    assert classify_error("network error") == "NETWORK"

@pytest.mark.asyncio
async def test_core_sse_non_sse_consistency():
    async def fake_llm(*a, **kw):
        return "测试内容"
    with patch("app.api.group_chat.call_llm", side_effect=fake_llm):
        with patch("app.api.group_chat.check_api_quota", new_callable=AsyncMock) as mq:
            mq.return_value={"has_quota":True,"balance":10,"msg":""}
            with patch("app.api.group_chat.check_vram_available", new_callable=AsyncMock) as mv:
                mv.return_value=(True,"")
                with patch("app.api.group_chat.load_memory", new_callable=AsyncMock) as ml:
                    ml.return_value=None
                    # 非SSE 收集 final
                    final = None
                    async for ev in _run_group_chat_core([{"id":"m1","provider":"deepseek","name":"M1","modelId":"deepseek-chat"},{"id":"m2","provider":"deepseek","name":"M2","modelId":"deepseek-chat"}], "话题", 1, 0.7, 100):
                        if ev.get("type")=="complete":
                            final = ev
                    assert final is not None
                    assert final["success"]
                    assert len([e for e in final["conversation"] if e["role"]=="assistant"])==2
                    roles = [e["role_label"] for e in final["conversation"] if e["role"]=="assistant"]
                    assert roles == ["发起者","挑战者"]

@pytest.mark.asyncio
async def test_core_single_model_failure_not_crash():
    async def fake_llm_fail(*a, **kw):
        raise Exception("provider error 500")
    with patch("app.api.group_chat.call_llm", side_effect=fake_llm_fail):
        with patch("app.api.group_chat.check_api_quota", new_callable=AsyncMock) as mq:
            mq.return_value={"has_quota":True,"balance":10,"msg":""}
            with patch("app.api.group_chat.check_vram_available", new_callable=AsyncMock) as mv:
                mv.return_value=(True,"")
                with patch("app.api.group_chat.load_memory", new_callable=AsyncMock) as ml:
                    ml.return_value=None
                    final = None
                    async for ev in _run_group_chat_core([{"id":"m1","provider":"deepseek","name":"M1"},{"id":"m2","provider":"deepseek","name":"M2"}], "话题", 1, 0.7, 100):
                        if ev.get("type")=="complete":
                            final = ev
                    # 熔断：第一次失败后第二次失败率>50%会 abort，最终 error_count==1 且 truncated True
                    assert final is not None
                    assert final["error_count"]==1
                    assert final["truncated"] is True


def test_resolve_model_credentials_supports_apikeys_pool_and_model_field():
    cfg = {
        "models": [
            {
                "id": "m-pool",
                "provider": "deepseek",
                "model": "deepseek-chat",
                "baseUrl": "https://api.deepseek.com/v1",
                "apiKeys": [
                    {"key": "sk-disabled", "enabled": False},
                    {"key": "sk-active-pool", "enabled": True},
                ],
            }
        ]
    }
    api_key, base_url, model_id, provider = resolve_model_credentials(
        {"id": "m-pool", "provider": "deepseek", "name": "DeepSeek"},
        config=cfg,
    )
    assert api_key == "sk-active-pool"
    assert base_url == "https://api.deepseek.com/v1"
    assert model_id == "deepseek-chat"
    assert provider == "deepseek"


@pytest.mark.asyncio
async def test_sse_emits_model_id_on_response():
    import json

    async def fake_llm(*a, **kw):
        return "SSE 回复内容"

    with patch("app.api.group_chat.call_llm", side_effect=fake_llm), \
         patch("app.api.group_chat.check_api_quota", new_callable=AsyncMock, return_value={"has_quota": True, "balance": 10, "msg": ""}), \
         patch("app.api.group_chat.check_vram_available", new_callable=AsyncMock, return_value=(True, "")), \
         patch("app.api.group_chat.load_memory", new_callable=AsyncMock, return_value=None):
        events = []
        async for chunk in _run_group_chat_with_sse(
            [
                {"id": "m1", "provider": "deepseek", "name": "M1", "modelId": "deepseek-chat"},
                {"id": "m2", "provider": "deepseek", "name": "M2", "modelId": "deepseek-chat"},
            ],
            "测试话题",
            1,
            0.7,
            100,
            [{"role": "user", "content": "测试话题"}],
        ):
            if chunk.startswith("data: "):
                events.append(json.loads(chunk[6:]))
        response_events = [e for e in events if e.get("event") == "response"]
        assert len(response_events) == 2
        assert [e.get("model_id") for e in response_events] == ["m1", "m2"]
