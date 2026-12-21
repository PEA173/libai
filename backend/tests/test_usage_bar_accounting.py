"""用量底栏记账口径：snake_case usage 不许记成 0（2026-12-20）。"""
from app.core.dsh_bridge import normalize_step_usage


def test_normalize_snake_case_usage():
    norm = normalize_step_usage(
        {"input_tokens": 100, "output_tokens": 20,
         "cache_read_tokens": 30, "total_tokens": 150}
    )
    assert norm["prompt_tokens"] == 130
    assert norm["completion_tokens"] == 20
    assert norm["cached_tokens"] == 30
    assert norm["total_tokens"] == 150


def test_normalize_camel_case_unchanged():
    norm = normalize_step_usage(
        {"inputTokens": 100, "outputTokens": 20,
         "cacheReadTokens": 30, "totalTokens": 150}
    )
    assert norm == {
        "prompt_tokens": 130, "completion_tokens": 20,
        "cached_tokens": 30, "total_tokens": 150,
    }


def test_normalize_total_only_records_total():
    """只有 total、没有 in/out 拆分时总量照记，不整段丢弃假 0。"""
    norm = normalize_step_usage({"totalTokens": 999})
    assert norm["prompt_tokens"] == 999
    assert norm["total_tokens"] == 999


def test_normalize_gemini_usage_metadata():
    norm = normalize_step_usage(
        {"usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 10,
                           "cachedContentTokenCount": 20, "totalTokenCount": 60}}
    )
    assert norm == {"prompt_tokens": 50, "completion_tokens": 10,
                    "cached_tokens": 20, "total_tokens": 60}


def test_normalize_anthropic_cache_creation():
    """Anthropic input_tokens 不含 cache_read/creation，总输入须补齐。"""
    norm = normalize_step_usage(
        {"input_tokens": 100, "output_tokens": 20,
         "cache_read_input_tokens": 30, "cache_creation_input_tokens": 10}
    )
    assert norm["prompt_tokens"] == 140
    assert norm["cached_tokens"] == 30


def test_normalize_openai_prompt_includes_cached():
    """OpenAI prompt_tokens 已含 cached，不重复补（防双记）。"""
    norm = normalize_step_usage(
        {"prompt_tokens": 4713, "completion_tokens": 24, "total_tokens": 4737,
         "prompt_tokens_details": {"cached_tokens": 4096}}
    )
    assert norm == {"prompt_tokens": 4713, "completion_tokens": 24,
                    "cached_tokens": 4096, "total_tokens": 4737}


def test_record_step_usage_warns_when_no_usage(caplog):
    """step_end 无 usage 不记账但必须留痕，不许静默假 0。"""
    import logging

    from app.core.dsh_bridge import record_dsh_step_usage

    with caplog.at_level(logging.WARNING):
        assert record_dsh_step_usage(None, model_id="z-ai/glm-5.3-flash") is False
        assert record_dsh_step_usage({"weird": 1}, model_id="m") is False
    assert "无可记账 usage" in caplog.text


def test_today_usage_has_data_flag():
    """无记账行 has_data=False（前端显 —），有行 True 且总量真实。"""
    import asyncio

    import aiosqlite

    from app.services.token_tracker import TokenTrackerService

    async def run():
        db = await aiosqlite.connect(":memory:")
        await db.execute(
            "CREATE TABLE llm_token_logs (id INTEGER PRIMARY KEY, date_utc TEXT,"
            " model_name TEXT, provider_name TEXT DEFAULT '', request_count INT,"
            " input_cached INT, input_uncached INT, output_tokens INT, updated_at TEXT)"
        )
        empty = await TokenTrackerService.get_today_usage(db)
        assert empty["has_data"] is False
        assert empty["total_tokens"] == 0 and empty["request_count"] == 0
        await TokenTrackerService.record_usage(db, "z-ai/glm-5.3-flash", 100, 20, 30)
        got = await TokenTrackerService.get_today_usage(db)
        assert got["has_data"] is True
        assert got["request_count"] == 1 and got["total_tokens"] == 120
        await db.close()

    asyncio.run(run())


def test_stream_record_input_tokens_shape(monkeypatch):
    """流式 usage 为 input_tokens/output_tokens 形状时照记，不记 0。"""
    import asyncio

    from app.core import llm_helper

    calls = []

    async def fake_record(model_name, prompt_tokens, completion_tokens, cached_tokens, provider_name=""):
        calls.append((model_name, prompt_tokens, completion_tokens, cached_tokens))

    monkeypatch.setattr(llm_helper, "_record_token_usage", fake_record)

    async def run():
        assert llm_helper._record_stream_token_usage(
            "z-ai/glm-5.3-flash", {"input_tokens": 80, "output_tokens": 9}, "nvidia"
        ) is True
        await asyncio.sleep(0)

    asyncio.run(run())
    assert calls == [("z-ai/glm-5.3-flash", 80, 9, 0)]
