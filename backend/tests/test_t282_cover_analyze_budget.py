"""T-282 · 参考图分析「跑得完」：缩图 + 限输出 + 单独放宽超时。

实测背景（2026-10-30/31 现场取证，见 docs/T-282-analyze-style-性能与超时.md）：
  · POST /api/cover/analyze-style（qwen2.5-vl-3b-instruct）⇒ 503，耗时 120.1s，
    响应体「AI 服务暂时不可用…(Last error: Provider custom timed out after 120s)」；
  · llama-server 实测：1024×1024 原图 prompt 侧 1396 token、生成 ~1.3–4 token/秒，
    一次分析要写 12+ 字段 ⇒ 50–230s，正好被全局 120s 掐死；
  · 前端 api/cover.ts 反而是 180s：后端已死，界面还在等。

本文件锁七件事：
  a. 送模型的 dataURL 长边 ≤768（1024×1024 / 3000×2000 两种输入），比例误差 <2%；
  b. 缩图不改变「能不能分析」：PNG / JPEG / 小图 / 非图片字节都能走到模型调用；
  c. max_tokens=700 与 timeout_seconds=300 确实传到 call_llm（桩断言入参）；
  d. 上游超时 ⇒ 走 300s 通道后的「超时」说法，不再报 120s、也不冒充服务繁忙；
  e. 失败文案四种（无模型/看不了图/繁忙/超时）互不相同且中性；
  f. 前端 analyzeCoverStyle 超时 300000ms（源码断言，必须 ≥ 后端）；
  + 缩图边界：长边已 ≤768 不放大、非图片字节原样送回、EXIF 竖图不被压扁。

全部用桩：不联网，不真调本机视觉服务。
"""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import (
    ANALYZE_MODEL_BLIND_MESSAGE,
    ANALYZE_NO_VISION_MESSAGE,
    ANALYZE_TIMEOUT_MESSAGE,
    ANALYZE_UPSTREAM_REJECTED_MESSAGE,
    ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE,
    StyleAnalysisRequest,
    VISION_MAX_EDGE,
    VISION_MAX_TOKENS,
    VISION_TIMEOUT_SECONDS,
    analyze_cover_style,
)
from app.core.zh_error_translator import to_chinese_error

FORBIDDEN = re.compile(
    r"http|ollama|llama|bad request|traceback|timeout|timed out|provider|status|\b\d+\b", re.I
)

VISION_MODEL = {
    "id": "cfg-vision-1",
    "name": "tester/vision-model",
    "provider": "openai",
    "modelId": "tester/vision-model",
    "baseUrl": "https://upstream.invalid/v1",
    "capabilities": ["chat", "vision"],
    "apiKeys": [{"keyId": "k1", "key": "sk-test", "enabled": True}],
}

GOOD_JSON = """{"style": {"color_palette": ["#112233"], "mood": "epic"},
 "composition": {"focal_subject": "a lone cultivator", "shot_type": "medium"}}"""


def _img_bytes(w: int = 1024, h: int = 1024, fmt: str = "PNG", color=(120, 40, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format=fmt)
    return buf.getvalue()


def _data_url(raw: bytes, fmt: str = "png") -> str:
    return f"data:image/{fmt};base64," + base64.b64encode(raw).decode()


def _posted_data_url(messages) -> str:
    """从 call_llm 的 messages 里取出真正送模型的 dataURL。"""
    content = messages[1]["content"]
    for part in content:
        if part.get("type") == "image_url":
            return part["image_url"]["url"]
    raise AssertionError(f"messages 里没有图片块: {content}")


def _decode(data_url: str) -> tuple:
    header, b64 = data_url.split(",", 1)
    mime = header.split(";")[0][len("data:"):]
    return base64.b64decode(b64), mime


def _install(monkeypatch, reply=GOOD_JSON):
    """装好 vision 模型清单 + 记录入参的 call_llm 桩。返回 seen 字典。"""
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])
    seen: dict = {}

    async def _fake_call(**kwargs):
        seen.update(kwargs)
        return reply

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_call)
    return seen


# ==================== a. 送模型的图被缩到长边 ≤768 ====================

@pytest.mark.asyncio
@pytest.mark.parametrize("w,h", [(1024, 1024), (3000, 2000)])
async def test_a_downscaled_before_model(monkeypatch, w, h):
    seen = _install(monkeypatch)
    raw = _img_bytes(w, h)

    res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(raw)))

    assert res["code"] == 0
    sent, mime = _decode(_posted_data_url(seen["messages"]))
    with Image.open(io.BytesIO(sent)) as im:
        sw, sh = im.size
    assert max(sw, sh) <= VISION_MAX_EDGE, f"{w}x{h} 送进去还是 {sw}x{sh}，没缩"
    assert max(sw, sh) == VISION_MAX_EDGE, "长边应正好压到上限（不要留一大堆余量）"
    assert abs((sw / sh) - (w / h)) / (w / h) < 0.02, "比例误差必须 <2%"
    assert mime == "image/jpeg", "缩图后统一按 JPEG 送（体积小）"
    if max(w, h) >= 1500:
        # 大图缩完字节数必须真变小；小尺寸纯色 PNG 本来就更小，不拿字节数当断言
        assert len(sent) < len(raw), "缩图后字节数必须真变小"


# ==================== b. 缩图不改变「能不能分析」 ====================

@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
async def test_b_png_and_jpeg_both_analyzable(monkeypatch, fmt):
    seen = _install(monkeypatch)

    res = await analyze_cover_style(
        StyleAnalysisRequest(reference_image=_data_url(_img_bytes(1600, 900, fmt=fmt)))
    )

    assert res["code"] == 0
    sent, mime = _decode(_posted_data_url(seen["messages"]))
    assert sent and mime.startswith("image/")
    assert res["data"]["source"] == "vision"


@pytest.mark.asyncio
async def test_b_small_image_is_not_upscaled(monkeypatch):
    seen = _install(monkeypatch)

    await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(_img_bytes(64, 64))))

    sent, _ = _decode(_posted_data_url(seen["messages"]))
    with Image.open(io.BytesIO(sent)) as im:
        assert im.size == (64, 64), "小图不放大，只缩不放"


@pytest.mark.asyncio
async def test_b_unreadable_bytes_pass_through(monkeypatch):
    """解码不了就不是缩图这一步的事：原样送回，能否分析交给上游照旧判定。"""
    seen = _install(monkeypatch)

    await analyze_cover_style(
        StyleAnalysisRequest(reference_image=_data_url(b"not-an-image-at-all"))
    )

    sent, mime = _decode(_posted_data_url(seen["messages"]))
    assert sent == b"not-an-image-at-all"
    assert mime == "image/png"


def test_b_prepare_keeps_aspect_for_portrait():
    """竖图（3000×4000，长边是高度）也别被压扁。"""
    out, mime, stats = cover_mod._prepare_vision_image(_img_bytes(3000, 4000))
    with Image.open(io.BytesIO(out)) as im:
        w, h = im.size
    assert (w, h) == (576, 768)
    assert stats["resized"] is True
    assert stats["src"] == "3000x4000" and stats["out"] == "576x768"


# ==================== c. 输出上限与超时确实传下去 ====================

def test_c_budget_constants_are_the_agreed_values():
    assert VISION_MAX_TOKENS == 700
    assert VISION_TIMEOUT_SECONDS == 300.0
    assert VISION_MAX_EDGE == 768


@pytest.mark.asyncio
async def test_c_max_tokens_and_timeout_reach_call_llm(monkeypatch):
    seen = _install(monkeypatch)

    await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(_img_bytes())))

    assert seen["max_tokens"] == 700, "请求体里必须带 max_tokens=700（不封顶会一路复述到超时）"
    assert seen["timeout_seconds"] == 300.0, "本链路的超时必须是调用侧传入的 300s"
    assert seen["no_fallback"] is True, "T-255 的「不许换模型」不能被顺手改掉"
    assert seen["temperature"] == pytest.approx(0.3)


@pytest.mark.asyncio
async def test_c_prompt_demands_bare_json(monkeypatch):
    seen = _install(monkeypatch)

    await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(_img_bytes())))

    system = seen["messages"][0]["content"]
    assert "no explanation" in system.lower()
    assert "null" in system.lower(), "字段缺失要说 null，不许长篇复述"


# ==================== d. 超时走 300s 通道，说法与其他失败不同 ====================

@pytest.mark.asyncio
async def test_d_timeout_is_not_the_120s_path_and_says_timeout(monkeypatch):
    """桩：上游按 300s 超时报错（等价于上游 sleep 到 300s 也没回来）。"""
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])
    seen: dict = {}

    async def _slow(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("Provider custom timed out after 300s")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _slow)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(_img_bytes())))

    assert seen["timeout_seconds"] == 300.0
    assert "120" not in str(seen["timeout_seconds"]), "不许再落到全局 120s"
    assert ei.value.status_code == 502
    assert ei.value.detail == ANALYZE_TIMEOUT_MESSAGE, "超时要单独说，不许冒充连不上"
    assert ei.value.detail != ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE


@pytest.mark.asyncio
async def test_d_upstream_unreachable_is_not_reported_as_timeout(monkeypatch):
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    async def _refused(**kwargs):
        raise ConnectionError("All connection attempts failed")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _refused)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await analyze_cover_style(StyleAnalysisRequest(reference_image=_data_url(_img_bytes())))

    assert ei.value.detail == ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE, "连不上 ≠ 超时"
    assert ei.value.detail != ANALYZE_TIMEOUT_MESSAGE


# ==================== e. 四种失败文案互不相同且中性 ====================

def test_e_failure_messages_are_distinct_and_neutral():
    msgs = (
        ANALYZE_NO_VISION_MESSAGE,
        ANALYZE_MODEL_BLIND_MESSAGE,
        ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE,
        ANALYZE_UPSTREAM_REJECTED_MESSAGE,
        ANALYZE_TIMEOUT_MESSAGE,
    )
    assert len(set(msgs)) == 5, "五种失败必须能区分（超时≠连不上≠被拒≠看不了图≠没模型）"
    for msg in msgs:
        assert not FORBIDDEN.search(msg), f"不许回显上游名/状态码/内部词: {msg}"
        assert msg == to_chinese_error(msg), f"文案不该被错误翻译器改写: {msg}"
        assert 0 < len(msg) <= 40


def test_e_timeout_marker_mapping():
    assert cover_mod._analysis_failure_detail(Exception("Provider x timed out after 300s")) == (
        ANALYZE_TIMEOUT_MESSAGE
    )
    assert cover_mod._analysis_failure_detail(Exception("ReadTimeout")) == ANALYZE_TIMEOUT_MESSAGE
    assert cover_mod._analysis_failure_detail(
        Exception("this model does not support image input")
    ) == ANALYZE_MODEL_BLIND_MESSAGE
    assert cover_mod._analysis_failure_detail(Exception("503 Service Unavailable")) == (
        ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE
    )
    assert cover_mod._analysis_failure_detail(Exception("401 Unauthorized")) == (
        ANALYZE_UPSTREAM_REJECTED_MESSAGE
    )
    assert cover_mod._analysis_failure_detail(
        ConnectionError("All connection attempts failed"), "http://127.0.0.1:8090/v1"
    ) == cover_mod.ANALYZE_LOCAL_MODEL_DOWN_MESSAGE


# ==================== f. 前端超时 ≥ 后端 ====================

def test_f_frontend_analyze_style_timeout_is_300s():
    src = (Path(__file__).resolve().parents[2] / "ui-frontend" / "src" / "api" / "cover.ts").read_text(
        encoding="utf-8"
    )
    call = re.search(r"client\.post<any>\('/cover/analyze-style'[^\n]*", src)
    assert call, "找不到 analyzeCoverStyle 的请求行"
    line = call.group(0)
    assert "300_000" in line, f"前端超时必须 ≥ 后端 300s，实际: {line}"
    assert "180_000" not in line, "旧的 180s 会让界面比后端先判死"
    # 后端 300s ⇒ 前端 >= 300s（单位换算 ts 用毫秒）
    assert 300_000 >= int(VISION_TIMEOUT_SECONDS * 1000)
