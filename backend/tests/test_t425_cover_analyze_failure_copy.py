"""T-425 · 封面分析失败：说法要指向下一步，响应体不许带上游原文。

现场（真机取证）：
  · 本机视觉引擎（llama-server，127.0.0.1:8090）没起，模型配置里的 baseUrl 就是它；
  · POST /api/cover/analyze-style ⇒ HTTP 503，body.detail =
    「AI 服务暂时不可用，请稍后重试或使用本地模型。 (Last error: All connection attempts failed)」；
  · 界面照抄这句（半截英文），另一条横幅说「分析服务暂时繁忙」——都不告诉用户下一步。

本文件锁五件事：
  a. 四类失败各一条：本机模型没启动 / 上游连不上 / 上游拒绝 / 超时；
  b. 响应体里没有上游原文（connection attempts failed / ECONNREFUSED / 端点 URL / 状态码）；
  c. llm_helper 的优雅降级不再拼 (Last error: ...)，只说四句话之一；
  d. 本机引擎没就绪时**不去撞上游**（不白等 300s），直接说「本机视觉模型没在运行」；
  e. 前后端同一句话（cover.py 常量 == llm_helper 常量）。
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
    ANALYZE_ERROR_DETAILS,
    ANALYZE_LOCAL_MODEL_DOWN_MESSAGE,
    ANALYZE_LOCAL_MODEL_WARMING_MESSAGE,
    ANALYZE_REPLY_UNUSABLE_MESSAGE,
    ANALYZE_TIMEOUT_MESSAGE,
    ANALYZE_UPSTREAM_REJECTED_MESSAGE,
    ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE,
    StyleAnalysisRequest,
    analyze_cover_style,
)

# 响应体里不许出现的东西：上游原文 / 端点 / 内部词。
# （status_code 字段本身是协议的一部分，不在禁止之列）
FORBIDDEN_BODY = re.compile(
    r"http|ollama|chat/completions|traceback|connection attempts failed|econnrefused"
    r"|last error|8090|localhost|/v1",
    re.I,
)
# 出口那句人话还不许带数字（状态码 / 端口 / 版本号都不该出现在人话里）
FORBIDDEN_COPY = re.compile(r"\d")


def _png_data_url(w: int = 64, h: int = 64, color=(128, 64, 200)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _wire_body(exc) -> str:
    """复现 app.main 里 http_exception_handler 的响应体（同一套翻译函数）。"""
    from app.core.zh_error_translator import to_chinese_error

    zh = to_chinese_error(exc.detail)
    return json.dumps(
        {"success": False, "msg": zh, "message": zh, "detail": zh,
         "data": [], "status_code": exc.status_code},
        ensure_ascii=False,
    )


# 远端模型的夹具：baseUrl 不是本机，本机引擎探测天然跳过
REMOTE_VISION = {
    "id": "cfg-vision-1",
    "name": "tester/vision-model",
    "provider": "openai",
    "modelId": "tester/vision-model",
    "baseUrl": "https://upstream.invalid/v1",
    "capabilities": ["chat", "vision"],
    "apiKeys": [{"keyId": "k1", "key": "sk-test", "enabled": True}],
}

# 本机视觉引擎夹具（与 model_config.json 的 qwen2.5-vl 条目同形）
LOCAL_VISION = {
    "id": "cfg-local-vision",
    "name": "本地视觉模型",
    "provider": "custom",
    "modelId": "qwen2.5-vl-3b-instruct",
    "baseUrl": "http://127.0.0.1:8090/v1",
    "capabilities": ["chat", "vision"],
    "apiKeys": [],
}

GOOD_JSON = json.dumps({
    "style": {"color_palette": ["#112233"], "mood": "epic"},
    "composition": {"focal_subject": "a lone cultivator"},
})


def _stub_engine(monkeypatch, state: str) -> None:
    async def _state(_base_url: str) -> str:
        return state

    monkeypatch.setattr(cover_mod, "_local_engine_state", _state)


# ==================== a. 四类失败各一条 ====================

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc,base_url,expected",
    [
        (ConnectionError("All connection attempts failed"), "https://upstream.invalid/v1",
         ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE),
        (Exception("401 Unauthorized: invalid api key"), "https://upstream.invalid/v1",
         ANALYZE_UPSTREAM_REJECTED_MESSAGE),
        (Exception("429 rate limit exceeded"), "https://upstream.invalid/v1",
         ANALYZE_UPSTREAM_REJECTED_MESSAGE),
        (TimeoutError("ReadTimeout: timed out"), "https://upstream.invalid/v1",
         ANALYZE_TIMEOUT_MESSAGE),
        (ConnectionError("All connection attempts failed"), "http://127.0.0.1:8090/v1",
         ANALYZE_LOCAL_MODEL_DOWN_MESSAGE),
    ],
)
async def test_a_four_kinds_each_say_their_own_thing(monkeypatch, exc, base_url, expected):
    """四类失败各给一句话（同一句「繁忙」糊弄过去这条就红）。"""
    model = dict(REMOTE_VISION if "invalid" in base_url else LOCAL_VISION)
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [model])
    _stub_engine(monkeypatch, "ready")

    async def _boom(**_kwargs):
        raise exc

    monkeypatch.setattr("app.core.llm_helper.call_llm", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.detail == expected
    assert not FORBIDDEN_COPY.search(ei.value.detail), ei.value.detail
    body = _wire_body(ei.value)
    assert not FORBIDDEN_BODY.search(body), body


# ==================== b. 响应体不带上游原文 ====================

@pytest.mark.asyncio
async def test_b_real_machine_503_detail_is_not_forwarded(monkeypatch):
    """真机那句「…(Last error: All connection attempts failed)」不许原样出去。"""
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(REMOTE_VISION)])
    _stub_engine(monkeypatch, "ready")

    real_detail = (
        "AI 服务暂时不可用，请稍后重试或使用本地模型。"
        " (Last error: All connection attempts failed)"
    )

    async def _boom(**_kwargs):
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail=real_detail)

    monkeypatch.setattr("app.core.llm_helper.call_llm", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    body = _wire_body(ei.value)
    assert "Last error" not in body
    assert "connection attempts failed" not in body.lower()
    assert not FORBIDDEN_BODY.search(ei.value.detail), ei.value.detail


@pytest.mark.asyncio
async def test_b_missing_api_key_wording_never_reaches_user(monkeypatch):
    """鉴权缺失那条 HTTPException 原本带模型名与环境变量名，同样不许透。"""
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(REMOTE_VISION)])
    _stub_engine(monkeypatch, "ready")

    async def _boom(**_kwargs):
        from fastapi import HTTPException

        raise HTTPException(
            status_code=400,
            detail="未找到 custom/vision-model 的 API Key，请在模型配置中设置或配置环境变量 OPENAI_API_KEY",
        )

    monkeypatch.setattr("app.core.llm_helper.call_llm", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.detail == ANALYZE_UPSTREAM_REJECTED_MESSAGE
    body = _wire_body(ei.value)
    for leaked in ("API Key", "OPENAI_API_KEY", "vision-model", "环境变量"):
        assert leaked not in body


# ==================== c. llm_helper 不再拼 (Last error: ...) ====================

@pytest.mark.asyncio
async def test_c_llm_helper_graceful_detail_is_neutral(monkeypatch):
    """优雅降级的 detail 只能是四句话之一，绝不带上游原文。"""
    from fastapi import HTTPException

    from app.core import llm_helper

    async def _boom(*_args, **_kwargs):
        raise ConnectionError("All connection attempts failed")

    monkeypatch.setattr(llm_helper, "_call_llm_inner", _boom)

    with pytest.raises(HTTPException) as ei:
        await llm_helper.call_llm(
            messages=[{"role": "user", "content": "hi"}],
            model="qwen2.5-vl-3b-instruct",
            provider="openai",
            base_url="http://127.0.0.1:8090/v1",
            api_key="",
            timeout_seconds=5.0,
            no_fallback=True,
        )

    assert ei.value.status_code == 503
    assert ei.value.detail == llm_helper.FAILURE_LOCAL_MODEL_DOWN
    assert "Last error" not in str(ei.value.detail)
    assert "connection attempts" not in str(ei.value.detail).lower()


def test_c_no_raw_error_spliced_in_source():
    """源码级反向守卫：谁把上游原文拼回 detail，这条就红。"""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "core" / "llm_helper.py"
    text = src.read_text(encoding="utf-8")
    for leak in ('detail=f"{graceful_msg}', "str(last_error)[:200]", '{str(last_error)}'):
        assert leak not in text, f"detail 里又拼上游原文了：{leak}"


# ==================== d. 本机引擎没就绪：不去撞上游 ====================

@pytest.mark.asyncio
async def test_d_local_engine_down_does_not_call_upstream(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(LOCAL_VISION)])
    _stub_engine(monkeypatch, "stopped")

    async def _must_not_call(**_kwargs):
        raise AssertionError("本机引擎没起时不许去撞上游（会白等 300s）")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _must_not_call)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.status_code == 503
    assert ei.value.detail == ANALYZE_LOCAL_MODEL_DOWN_MESSAGE
    assert not FORBIDDEN_BODY.search(_wire_body(ei.value))


@pytest.mark.asyncio
async def test_d_local_engine_warming_says_loading(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(LOCAL_VISION)])
    _stub_engine(monkeypatch, "warming")

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

    assert ei.value.detail == ANALYZE_LOCAL_MODEL_WARMING_MESSAGE
    assert ei.value.detail != ANALYZE_LOCAL_MODEL_DOWN_MESSAGE


@pytest.mark.asyncio
async def test_d_remote_model_is_not_second_guessed(monkeypatch):
    """远端模型不读本机引擎状态：_local_engine_state 对非回环端点一律空串。"""
    assert await cover_mod._local_engine_state("https://upstream.invalid/v1") == ""
    assert await cover_mod._local_engine_state("") == ""

    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(REMOTE_VISION)])

    async def _ok(**_kwargs):
        return GOOD_JSON

    monkeypatch.setattr("app.core.llm_helper.call_llm", _ok)

    res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))
    assert res["code"] == 0


# ==================== e. 前后端同一句话 ====================

def test_e_backend_and_llm_helper_share_the_same_wording():
    from app.core import llm_helper

    assert ANALYZE_LOCAL_MODEL_DOWN_MESSAGE == llm_helper.FAILURE_LOCAL_MODEL_DOWN
    assert ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE == llm_helper.FAILURE_UNREACHABLE
    assert ANALYZE_UPSTREAM_REJECTED_MESSAGE == llm_helper.FAILURE_REJECTED
    assert ANALYZE_TIMEOUT_MESSAGE == llm_helper.FAILURE_TIMEOUT


def test_e_all_failure_messages_are_clean_and_distinct():
    from app.core.zh_error_translator import to_chinese_error

    assert len(ANALYZE_ERROR_DETAILS) >= 6
    assert len(set(ANALYZE_ERROR_DETAILS)) == len(ANALYZE_ERROR_DETAILS), "每类失败必须能区分"
    for msg in ANALYZE_ERROR_DETAILS:
        assert not FORBIDDEN_BODY.search(msg), msg
        assert not re.search(r"[0-9]", msg), f"不许出现状态码/数字: {msg}"
        assert msg == to_chinese_error(msg), "文案不该被错误翻译器改写"
        assert 0 < len(msg) <= 40


def test_e_frontend_copy_states_the_same_sentences():
    """前端 plainCopy 必须写着同样这几句（改了后端不改前端，这条红）。"""
    from pathlib import Path

    copy = (
        Path(__file__).resolve().parents[2]
        / "ui-frontend" / "src" / "design-system" / "copy" / "plainCopy.ts"
    ).read_text(encoding="utf-8")
    for msg in (
        ANALYZE_LOCAL_MODEL_DOWN_MESSAGE,
        ANALYZE_LOCAL_MODEL_WARMING_MESSAGE,
        ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE,
        ANALYZE_UPSTREAM_REJECTED_MESSAGE,
        ANALYZE_TIMEOUT_MESSAGE,
        ANALYZE_REPLY_UNUSABLE_MESSAGE,
    ):
        assert msg in copy, f"前端文案里没有这句话：{msg}"
