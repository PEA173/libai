"""批次 G：创作策略（锁定内容/边界/去AI味）接入正文生成链路。

覆盖：
- 策略规整（camel/snake 兼容、上限）
- 提示块文案（锁定/边界/去AI味/补充要求）
- 锁定内容事后校验
- /ai/write/stream 真实接线（系统提示包含策略块、done.report 带 strategy_applied）
- /ai/draw-card-compare 真实接线（策略进入 system prompt）
"""
import json

import pytest

from app.api.ai import (
    _check_locked_content,
    _inject_strategy_into_messages,
    _normalize_generation_strategy,
    _strategy_prompt_blocks,
    ai_write_stream,
    draw_card_compare,
    DrawCardCompareRequest,
)


def test_inject_strategy_into_chat_system_message():
    """所有 AI 对话入口共用：策略块写进 system，不改原列表。"""
    strategy = _normalize_generation_strategy({
        "goals": ["de_ai"],
        "boundaries": ["pov"],
        "locked_spans": [{"text": "锁定句。"}],
    })
    original = [
        {"role": "system", "content": "基础系统提示"},
        {"role": "user", "content": "写一段"},
    ]
    injected = _inject_strategy_into_messages(original, strategy)
    assert injected is not original
    assert injected[0]["content"].startswith("基础系统提示")
    assert "作者创作策略" in injected[0]["content"]
    assert "锁定句。" in injected[0]["content"] and "叙事视角" in injected[0]["content"]
    assert "作者创作策略" not in original[0]["content"]

    no_system = _inject_strategy_into_messages([{"role": "user", "content": "hi"}], strategy)
    assert no_system[0]["role"] == "system"
    assert no_system[1]["content"] == "hi"


@pytest.mark.asyncio
async def test_persona_review_injects_author_strategy(monkeypatch):
    """审稿必须按作者策略判定（锁定内容/边界/去AI味），不能只按通用偏好。"""
    import app.services.unified_review_service as review_service

    captured: dict = {}

    async def fake_call_llm(messages, **kwargs):
        captured["messages"] = messages
        return "审稿报告"

    monkeypatch.setattr(review_service, "call_llm", fake_call_llm)

    result = await review_service.UnifiedReviewService.review_chapter(
        content="第一章正文，人物推门而入，雨水顺着伞骨落下。" * 8,
        persona="review_de_ai",
        chapter_no=1,
        novel_id="novel-strategy-test",
        strategy={
            "goals": ["de_ai"],
            "boundaries": ["pov"],
            "locked_spans": [{"text": "雨水顺着伞骨落下。"}],
            "custom_prompt": "不要写雨夜",
        },
    )
    system_prompt = captured["messages"][0]["content"]
    assert "作者创作策略" in system_prompt
    assert "雨水顺着伞骨落下。" in system_prompt
    assert "叙事视角" in system_prompt
    assert "去AI味高阶禁令" in system_prompt
    assert "不要写雨夜" in system_prompt
    assert "审稿标尺" in system_prompt
    assert result["report"] == "审稿报告"


def test_normalize_accepts_camel_and_snake():
    strategy = _normalize_generation_strategy({
        "goals": ["de_ai"],
        "boundaries": ["pov", "plot_facts"],
        "lockedSpans": [{"text": " 他沉默了很久。 "}],
        "customPrompt": "不要写雨夜",
    })
    assert strategy["locked_spans"] == [{"index": 0, "text": "他沉默了很久。"}]
    blocks = "\n".join(_strategy_prompt_blocks(strategy))
    assert "作者绝对锁定内容" in blocks and "他沉默了很久。" in blocks
    assert "创作边界硬性纪律" in blocks and "叙事视角" in blocks
    assert "去AI味高阶禁令" in blocks
    assert "不要写雨夜" in blocks


def test_normalize_caps_locked_spans_and_text():
    long_one = _normalize_generation_strategy({"locked_spans": [{"text": "字" * 800}]})
    assert len(long_one["locked_spans"][0]["text"]) == 500
    many = _normalize_generation_strategy({
        "locked_spans": [{"text": f"句{i}"} for i in range(30)]
    })
    assert len(many["locked_spans"]) == 20
    assert _normalize_generation_strategy("not-a-dict") == {}


def test_check_locked_content_rejects_missing_span():
    strategy = {"locked_spans": [{"index": 0, "text": "原句必须保留。"}]}
    assert _check_locked_content("原句必须保留。", "新增内容。", strategy) is None
    failed = _check_locked_content("", "新增内容。", strategy)
    assert failed is not None and failed["ok"] is False
    assert _check_locked_content("", "随便写", {}) is None


@pytest.mark.asyncio
async def test_write_stream_injects_strategy_and_reports_it(monkeypatch):
    """直写链路：策略块必须真的进 system prompt，done.report 必须能证明已应用。"""
    captured: dict = {}

    async def fake_build_ctx(_request):
        return {
            "novel_title": "测试书", "chapter_number": 1, "title": "第一章",
            "existing_text": "已有正文。", "prev_tail": "", "selling_point": "",
            "outline_text": "", "facts_text": "", "chars_text": "", "beliefs_text": "",
            "rels_text": "", "world_text": "", "timeline_text": "", "conflict_text": "",
            "long_memory_text": "", "para_profile": None,
        }

    async def fake_stream(_url, _model, messages, _temperature, **kwargs):
        captured["messages"] = messages
        yield 'data: {"type":"content","content":"新正文继续推进。"}\n\n'
        yield 'data: {"type":"done"}\n\n'

    async def fake_llm(**kwargs):
        return json.dumps({
            "conflict_escalated": True, "emotion_progressed": True,
            "causal_actions": True, "task_completed": True,
            "padding_detected": False, "hook_value": "中", "notes": "",
        })

    async def fake_ollama_name(name):
        return name

    monkeypatch.setattr("app.api.ai._build_write_context", fake_build_ctx)
    monkeypatch.setattr("app.api.ai.stream_ollama_native", fake_stream)
    monkeypatch.setattr("app.api.ai._resolve_ollama_model_name", fake_ollama_name)
    monkeypatch.setattr("app.core.narrative_engine.NarrativeEngine.warm_sem", lambda self: None)
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)

    def _no_card_service():
        raise RuntimeError("测试环境不落库")

    monkeypatch.setattr("app.services.generation_card_service.get_card_service", _no_card_service)
    # 平台预设准则：本书选了番茄预设，续写 system prompt 必须带准则（线C接通）
    monkeypatch.setattr(
        "app.services.platform_preset_service.platform_preset_prompt_fragment",
        lambda novel_id: "【番茄平台写作准则】章尾严格卡在情绪悬念最高点。" if novel_id == "novel-strategy-test" else "",
    )
    monkeypatch.setattr(
        "app.services.platform_preset_service.get_active_platform_preset",
        lambda novel_id: {
            "presetId": "fanqie_burst", "name": "番茄新媒体爆款流",
            "targetPlatform": "番茄小说",
        },
    )

    response = await ai_write_stream({
        "novel_id": "novel-strategy-test",
        "chapter_number": 1,
        "title": "第一章",
        "existing_text": "已有正文。",
        "provider": "ollama",
        "model": "test:1b",
        "target_word_count": 100,
        "strategy": {
            "goals": ["de_ai"],
            "boundaries": ["pov"],
            "locked_spans": [{"text": "已有正文。"}],
        },
    })
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

    system_prompt = captured["messages"][0]["content"]
    assert "作者绝对锁定内容" in system_prompt and "已有正文。" in system_prompt
    assert "创作边界硬性纪律" in system_prompt and "叙事视角" in system_prompt
    assert "去AI味高阶禁令" in system_prompt

    done_line = [ln for ln in body.splitlines() if '"type": "done"' in ln][-1]
    report = json.loads(done_line[6:])["report"]
    assert report["strategy_applied"]["locked_spans"] == 1
    assert report["strategy_applied"]["boundaries"] == ["pov"]
    assert "locked_violation" not in report  # 追加式续写不会破坏已有锁定句
    # P0-2 门禁契约：前端隔离预览靠 gate_passed 裁决落稿，必须显式给出
    assert report["generated_chars"] >= len("新正文继续推进。")  # 含定向修正轮追加
    assert report["gate_passed"] == (not report.get("defects"))
    # 平台准则真注入证据：system prompt 带准则 + report 明示应用的预设
    assert "平台预设准则" in system_prompt and "番茄平台写作准则" in system_prompt
    assert report["platform_preset_applied"]["preset_id"] == "fanqie_burst"
    assert report["platform_preset_applied"]["target_platform"] == "番茄小说"
    assert report["platform_preset_applied"]["chars"] > 0


@pytest.mark.asyncio
async def test_draw_card_compare_injects_strategy(monkeypatch):
    captured: dict = {}

    async def fake_call(messages, **kwargs):
        captured["messages"] = messages
        return "候选正文"

    monkeypatch.setattr("app.api.ai.call_llm", fake_call)

    result = await draw_card_compare(DrawCardCompareRequest(
        prompt="写一段开场",
        count=1,
        strategy={"locked_spans": [{"text": "锁定句。"}], "boundaries": ["pov"]},
    ))
    assert result["code"] == 0
    system_prompt = captured["messages"][0]["content"]
    assert "作者绝对锁定内容" in system_prompt and "锁定句。" in system_prompt
    assert "创作边界硬性纪律" in system_prompt
