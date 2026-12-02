"""T-255 · 参考图「使用并分析风格」的诚实链路。

实测背景（2026-10-30 现场取证，见 docs/）：
  · GET /api/v1/ranking/proxy-image 取图 200 / 135,125 字节；
  · 把图打成 dataURL 打 POST /api/cover/analyze-style ⇒ 15.4s 后 HTTP 503，
    响应体里带着上游原文：Client error '400 Bad Request' for url 'https://ollama.com/v1/chat/completions'；
  · model_config.json 里 7 个模型的 capabilities 全是 ['chat'] / ['image']，没有一个能看图；
  · 失败后还静默换了备用模型（换到另一个同样不看图的模型，再 400）。

本文件锁七件事：
  a. 上游 400 时返回体不含 http / ollama / 400 / Traceback（正则断言）；
  b. 分析链路不换模型：call_llm 必须带 no_fallback=True，且结果如实回填 actual_model；
  f. 三种失败文案互不相同、都不含内部码；
  + 没有 vision 模型 ⇒ 503 且文案中性（并明确不调上游）；
  + mode=color_stats ⇒ 只做色彩统计，source=color_stats，且绝不调模型；
  + 指定了不看图的模型 ⇒ 400「这个模型看不了图片，请换一个」；
  + 模型返回非 JSON ⇒ 502，绝不偷偷降级成色彩统计冒充「分析完成」。

全部用桩：不联网、不真调本机账号（本机有 429 限频）。
"""
from __future__ import annotations

import base64
import io
import json
import re

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import (
    ANALYZE_COLOR_STATS_NOTICE,
    ANALYZE_ERROR_DETAILS,
    ANALYZE_MODEL_BLIND_MESSAGE,
    ANALYZE_NO_VISION_MESSAGE,
    ANALYZE_REPLY_UNUSABLE_MESSAGE,
    ANALYZE_UPSTREAM_REJECTED_MESSAGE,
    StyleAnalysisRequest,
    analyze_cover_style,
)
from app.core.zh_error_translator import to_chinese_error

FORBIDDEN = re.compile(r"http|ollama|bad request|traceback|\b400\b", re.I)


def _png_data_url(w: int = 64, h: int = 64, color=(128, 64, 200)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


VISION_MODEL = {
    "id": "cfg-vision-1",
    "name": "tester/vision-model",
    "provider": "openai",
    "modelId": "tester/vision-model",
    "baseUrl": "https://upstream.invalid/v1",
    "capabilities": ["chat", "vision"],
    "apiKeys": [{"keyId": "k1", "key": "sk-test", "enabled": True}],
}

GOOD_JSON = json.dumps({
    "style": {"color_palette": ["#112233"], "mood": "epic", "lighting": "rim light"},
    "composition": {"focal_subject": "a lone cultivator", "shot_type": "medium"},
})


def _wire_body(exc) -> str:
    """复现 app.main 里 http_exception_handler 的响应体（同一套翻译函数）。"""
    zh = to_chinese_error(exc.detail)
    return json.dumps(
        {"success": False, "msg": zh, "message": zh, "detail": zh,
         "data": [], "status_code": exc.status_code},
        ensure_ascii=False,
    )


# ==================== a. 上游 400：响应体不许回显上游原文 ====================

@pytest.mark.asyncio
async def test_a_upstream_400_body_has_no_internal_detail(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    upstream = (
        "AI 服务暂时不可用 (Last error: Client error '400 Bad Request' for url "
        "'https://ollama.com/v1/chat/completions'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/400)"
    )

    async def _boom(**kwargs):
        raise RuntimeError(upstream)

    monkeypatch.setattr("app.core.llm_helper.call_llm", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    exc = ei.value
    assert exc.status_code == 502
    # T-425：上游明说 400（模型不收这张图/参数不对）⇒ 归「上游拒绝」，不再笼统说「繁忙」
    assert exc.detail == ANALYZE_UPSTREAM_REJECTED_MESSAGE

    body = _wire_body(exc)
    assert not FORBIDDEN.search(body), body
    for leaked in ("ollama", "chat/completions", "developer.mozilla.org", "400"):
        assert leaked not in body.lower()


# ==================== b. 不换模型 + actual_model 如实回填 ====================

@pytest.mark.asyncio
async def test_b_no_silent_model_switch_and_actual_model_reported(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    seen: dict = {}
    calls = {"fallback_read": 0}

    class _Boom:
        """任何「摸备用模型」的动作都记一次，测试要求它保持 0。"""

        def __getattr__(self, name):
            calls["fallback_read"] += 1
            raise AssertionError(f"分析链路碰了 error_recovery.{name}")

    monkeypatch.setattr("app.core.error_recovery._recovery_instance", _Boom(), raising=False)

    async def _fake_call(**kwargs):
        seen.update(kwargs)
        return GOOD_JSON

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_call)

    res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))
    data = res["data"]

    assert seen.get("no_fallback") is True, "分析链路必须显式关闭 fallback 换模型"
    assert seen.get("model") == VISION_MODEL["modelId"]
    assert data["actual_model"] == VISION_MODEL["modelId"], "实际用的模型必须如实回填"
    assert data["source"] == "vision"
    assert calls["fallback_read"] == 0


def test_b_error_recovery_switch_can_refuse_fallback():
    """开关本身：关掉后连「备用模型」都不许摸；默认行为不变（仍允许）。"""
    from app.core.error_recovery import ErrorRecoveryPipeline

    pipe = ErrorRecoveryPipeline()
    pipe.set_fallback_model("backup-model")
    kwargs = {"model": "primary-model"}
    assert pipe._switch_to_fallback(kwargs) is True
    assert kwargs["model"] == "backup-model"

    pipe.set_fallback_allowed(False)
    kwargs = {"model": "primary-model"}
    assert pipe._switch_to_fallback(kwargs) is False
    assert kwargs["model"] == "primary-model", "关掉开关后绝不许改 model"
    # 默认值保持不变，别的链路行为不受影响
    assert ErrorRecoveryPipeline().get_stats()["fallback_allowed"] is True


# ==================== 没有 vision 模型：503 + 不碰上游 ====================

@pytest.mark.asyncio
async def test_no_vision_model_fails_honestly_without_upstream_call(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [])

    async def _must_not_call(**kwargs):
        raise AssertionError("没有能看图的模型时不许调用上游")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _must_not_call)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.status_code == 503
    assert ei.value.detail == ANALYZE_NO_VISION_MESSAGE
    assert not FORBIDDEN.search(_wire_body(ei.value))


# ==================== 指定了不看图的模型：选择即拦 ====================

@pytest.mark.asyncio
async def test_blind_model_request_rejected_before_upstream(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    async def _must_not_call(**kwargs):
        raise AssertionError("看不了图的模型不许发给上游")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _must_not_call)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(
            StyleAnalysisRequest(reference_image=_png_data_url(), model_id="1789071247539")
        )

    assert ei.value.status_code == 400
    assert ei.value.detail == ANALYZE_MODEL_BLIND_MESSAGE


# ==================== 色彩统计降级：用户点了才做，且自报家门 ====================

@pytest.mark.asyncio
async def test_color_stats_mode_never_calls_model(monkeypatch):
    async def _must_not_call(**kwargs):
        raise AssertionError("色彩统计不许调模型")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _must_not_call)
    # 没有被要求就不能"顺手"用降级：这里连 vision 解析都不该发生
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [])

    res = await analyze_cover_style(
        StyleAnalysisRequest(reference_image=_png_data_url(), mode="color_stats")
    )

    assert res["code"] == 0
    assert res["message"] == ANALYZE_COLOR_STATS_NOTICE
    data = res["data"]
    assert data["source"] == "color_stats"
    assert data["actual_model"] == ""
    assert data["style"]["color_palette"], "色彩统计至少要给出色板"
    assert data["raw_analysis"] == "fallback:color_stats"


# ==================== 非 JSON：不偷偷降级冒充完成 ====================

@pytest.mark.asyncio
async def test_non_json_reply_fails_instead_of_pretending(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    async def _garbage(**kwargs):
        return "抱歉，我看不太懂这张图。"

    monkeypatch.setattr("app.core.llm_helper.call_llm", _garbage)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.status_code == 502
    # T-425：模型回了看不懂的东西 ≠ 连不上 —— 单独一句话，别混成「繁忙」
    assert ei.value.detail == ANALYZE_REPLY_UNUSABLE_MESSAGE


# ==================== f. 失败文案互不相同且不含内部码 ====================

def test_f_three_failure_messages_are_distinct_and_clean():
    assert len(ANALYZE_ERROR_DETAILS) >= 6, "四类上游失败 + 看不了图 + 没模型，各说各的"
    assert len(set(ANALYZE_ERROR_DETAILS)) == len(ANALYZE_ERROR_DETAILS), "每类失败必须能区分"

    for msg in ANALYZE_ERROR_DETAILS:
        assert not re.search(r"[0-9]", msg), f"不许出现状态码/数字: {msg}"
        assert not FORBIDDEN.search(msg), msg
        assert msg == to_chinese_error(msg), "文案不该被错误翻译器改写"
        assert 0 < len(msg) <= 40


# ==================== 模型清单：只有声明了 vision 才算能看图 ====================

def test_vision_models_only_those_declaring_capability(monkeypatch):
    cfg = {"models": [
        {"id": "a", "modelId": "a", "capabilities": ["chat"]},
        {"id": "b", "modelId": "b", "capabilities": ["chat", "vision"]},
        {"id": "c", "modelId": "c", "capabilities": ["image"]},
        {"id": "d", "modelId": "d", "capabilities": ["vision"], "enabled": False},
        {"id": "e", "modelId": "e"},
    ]}
    got = cover_mod._vision_capable_models(cfg)
    assert [m["id"] for m in got] == ["b"], "没声明 vision / 已禁用 的模型都不许进分析下拉"
