"""T-257 · V2 负向约束必须真的发出去，且不许假装用了。

覆盖：
  c. 桩截获请求体：非空 negative_prompt ⇒ 请求体里有该键且值正确；空串 ⇒ 不带该键
  d. 上游通道不支持负向约束 ⇒ 响应不回显 negative_prompt_used（空串 + negative_supported=False），
     且请求体里没有该键
  e. 落库记录的 negative_prompt 与真实发送内容一致（发不出去就存空）

全部用桩：不联网、不真调本机生图账号。
"""
from __future__ import annotations

import base64
import random
from io import BytesIO

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import (
    ConceptType,
    CoverConcept,
    GenerateV2Request,
)

MODEL_AGNES = {
    "id": "m-agnes",
    "name": "Agnes Image 2.5",
    "provider": "agnes",
    "modelId": "agnes-image-2.5-flash",
}

MODEL_OPENAI = {
    "id": "m-openai",
    "name": "OpenAI Image",
    "provider": "openai",
    "modelId": "gpt-image-1",
}


def _png(w: int, h: int) -> bytes:
    # 必须造出 > MIN_COVER_IMAGE_BYTES 的真 PNG：T-262 起「过小文件」会被判为失败，
    # 桩数据太小会让本该成功的用例走失败分支（断言本身不变）。
    rnd = random.Random(w * 1000 + h)
    raw = bytes(rnd.getrandbits(8) for _ in range(w * h * 3))
    out = BytesIO()
    Image.frombytes("RGB", (w, h), raw).save(out, format="PNG")
    data = out.getvalue()
    assert len(data) >= cover_mod.MIN_COVER_IMAGE_BYTES, f"桩图片过小: {len(data)}B"
    return data


class _StubResponse:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


class _BodyCapturingClient:
    """截获请求体，返回一张真 PNG。"""

    bodies: list = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        type(self).bodies.append(json)
        return _StubResponse({"data": [{"b64_json": base64.b64encode(_png(64, 64)).decode()}]})


def _stub(monkeypatch, model: dict):
    _BodyCapturingClient.bodies = []
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _BodyCapturingClient)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(model))
    monkeypatch.setattr(
        "app.core.llm_helper.get_model_credentials",
        lambda provider, model_id: ("k", "http://127.0.0.1:1", model.get("modelId")),
    )


def _v2_request(**kw) -> GenerateV2Request:
    concept = CoverConcept(
        concept_id="c1",
        concept_type=ConceptType.CHARACTER,
        title="测试概念",
        visual_story="a lone cultivator stands before a mountain gate",
    )
    return GenerateV2Request(concept=concept, width=256, height=340, **kw)


# ==================== c. 请求体里真的有 negative_prompt ====================

@pytest.mark.asyncio
async def test_agnes_text2img_sends_non_empty_negative(monkeypatch):
    _stub(monkeypatch, MODEL_AGNES)
    await cover_mod._text2img_agnes(
        dict(MODEL_AGNES), "a cover", "no text, no watermark", 64, 64, "standard",
    )
    body = _BodyCapturingClient.bodies[0]
    assert body.get("negative_prompt") == "no text, no watermark", body


@pytest.mark.asyncio
async def test_agnes_text2img_omits_empty_negative(monkeypatch):
    _stub(monkeypatch, MODEL_AGNES)
    await cover_mod._text2img_agnes(dict(MODEL_AGNES), "a cover", "", 64, 64, "standard")
    assert "negative_prompt" not in _BodyCapturingClient.bodies[0]
    await cover_mod._text2img_agnes(dict(MODEL_AGNES), "a cover", "   ", 64, 64, "standard")
    assert "negative_prompt" not in _BodyCapturingClient.bodies[1]


@pytest.mark.asyncio
async def test_v2_user_negative_reaches_upstream_body(monkeypatch):
    """用户写的「不要文字/不要水印」必须真的出现在发出去的请求体里。"""
    _stub(monkeypatch, MODEL_AGNES)
    resp = await cover_mod.generate_cover_v2(_v2_request(negative_prompt="不要文字, 不要水印"))
    body = _BodyCapturingClient.bodies[0]
    assert "negative_prompt" in body, "V2 的负向约束根本没发出去"
    assert "不要文字" in body["negative_prompt"] and "不要水印" in body["negative_prompt"]
    # 回显必须与真实发送一致
    assert resp["data"]["negative_prompt_used"] == body["negative_prompt"]
    assert resp["data"]["negative_supported"] is True


@pytest.mark.asyncio
async def test_v2_built_negative_reaches_upstream_body(monkeypatch):
    """即使用户没自定义，V2 构建出的负向模板也必须发出去（含 no text/no watermark）。"""
    _stub(monkeypatch, MODEL_AGNES)
    await cover_mod.generate_cover_v2(_v2_request())
    body = _BodyCapturingClient.bodies[0]
    assert "negative_prompt" in body
    assert body["negative_prompt"].strip(), "空的负向串不许发"
    assert "watermark" in body["negative_prompt"].lower()


@pytest.mark.asyncio
async def test_v2_empty_negative_sends_no_key(monkeypatch):
    """负向约束构建结果为空 ⇒ 请求体里不带这个键。"""
    _stub(monkeypatch, MODEL_AGNES)
    monkeypatch.setattr(cover_mod, "_build_v2_negative", lambda *a, **kw: "")
    await cover_mod.generate_cover_v2(_v2_request())
    assert "negative_prompt" not in _BodyCapturingClient.bodies[0]


# ==================== d. 上游不支持：不许假装用了 ====================

@pytest.mark.asyncio
async def test_unsupported_channel_does_not_echo_negative(monkeypatch):
    _stub(monkeypatch, MODEL_OPENAI)
    resp = await cover_mod.generate_cover_v2(
        _v2_request(negative_prompt="不要文字, 不要水印"),
    )
    data = resp["data"]
    assert data["negative_supported"] is False, "不支持负向约束的通道必须自报"
    assert data["negative_prompt_used"] == "", "不支持却回显了 negative_prompt_used（假装用了）"
    body = _BodyCapturingClient.bodies[0]
    assert "negative_prompt" not in body


def test_channel_capability_helper():
    assert cover_mod._v2_sends_negative(dict(MODEL_AGNES)) is True
    assert cover_mod._v2_sends_negative({"provider": "sdwebui", "modelId": "sd-xl"}) is True
    assert cover_mod._v2_sends_negative(dict(MODEL_OPENAI)) is False


# ==================== e. 落库内容与真实发送一致 ====================

@pytest.mark.asyncio
async def test_record_stores_only_sent_negative(monkeypatch):
    from app.core.database import _init_cover_records_table, get_db

    _stub(monkeypatch, MODEL_OPENAI)
    async for db in get_db():
        await _init_cover_records_table(db)
        await db.commit()
        break

    await cover_mod.generate_cover_v2(_v2_request(negative_prompt="不要文字"))

    async for db in get_db():
        cur = await db.execute(
            "SELECT negative_prompt FROM cover_records ORDER BY created_at DESC LIMIT 1"
        )
        row = await cur.fetchone()
        break
    assert row is not None
    assert (row["negative_prompt"] or "") == "", "没发出去的负向约束被当成功劳记进了记录"
