"""T-267 · 封面创作「提示词」：留空由后端生成，写了原样送到上游。

缺陷形态（改前）：
  - 前端根本没有提示词输入框（`grep TextArea ui-frontend/src/views/cover/` 零命中），
    用户没法用自己的话创作封面；
  - 顺手要防住一个更坏的陷阱：V2 端点（`/cover/generate-v2`）的 schema 里**没有**
    `prompt` 字段，把用户写的字塞进去会被 pydantic 静默丢弃，界面却报「成功了」。
    所以「写了提示词」必须走 V1 `/cover/generate`，本文件把这层保证钉住。

覆盖：
  a. 留空（不传 prompt）⇒ 200，`prompt_used` = 按作品信息自动生成的那条模板提示词，
     且它就是发到上游的那一串（不是另算一条糊弄界面）；
  b. 写了 ⇒ `prompt_used` 以用户原文开头（风格预设只往后追加，不改写用户写的字），
     且上游收到的就是它；
  c. V2 端点 schema 里没有 prompt 字段：传进去既不报错也不生效（prompt_used 里没有用户文本）；
  d. 空串与不传等价（前端「留空」两种形态都不许把空提示词发到上游）。

全部用桩：不联网、不真调本机生图账号。
"""
from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from app.api import cover as cover_mod

MODEL_AGNES = {
    "id": "m-agnes",
    "name": "Agnes Image 2.5",
    "provider": "agnes",
    "modelId": "agnes-image-2.5-flash",
}

USER_PROMPT = "a lone lighthouse keeper at midnight, teal fog, cinematic"


def _png(width: int = 512, height: int = 512) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (12, 24, 36)).save(buf, format="PNG")
    return buf.getvalue()


def _stub_upstream(monkeypatch, model: dict = MODEL_AGNES):
    """桩到最深一层（真正发给生图模型的那一次）：记录它收到的 prompt。"""
    calls: list = []

    async def _fake(model_, req, ref_bytes=None, *a, **kw):
        calls.append(
            {
                "prompt": getattr(req, "prompt", None),
                "negative_prompt": getattr(req, "negative_prompt", None),
            }
        )
        return _png()

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(model))
    monkeypatch.setattr(cover_mod, "_generate_agnes_image", _fake)
    monkeypatch.setattr(cover_mod, "_generate_sdwebui", _fake)
    monkeypatch.setattr(cover_mod, "_generate_ollama", _fake)
    monkeypatch.setattr(cover_mod, "_generate_openai_compatible", _fake)
    # 不落盘：这一层与提示词无关，桩掉省得往 data/ 里写测试图
    monkeypatch.setattr(cover_mod, "_persist_cover_image", lambda *a, **kw: "http://test/cover.png")
    return calls


async def _post_v1(payload: dict):
    """走真实 ASGI 路由，拿用户实际收到的状态码与响应体。"""
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(cover_mod.router, prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/cover/generate", json=payload)


async def _post_v2(payload: dict):
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(cover_mod.router, prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/cover/generate-v2", json=payload)


BASE_V1 = {"engine": "text2img", "quality": "standard", "width": 512, "height": 512}


@pytest.mark.anyio
async def test_blank_prompt_is_auto_generated_and_reported(monkeypatch):
    """a. 留空 ⇒ 后端按作品信息生成，prompt_used 就是发出去的那串。"""
    calls = _stub_upstream(monkeypatch)
    resp = await _post_v1(dict(BASE_V1))
    assert resp.status_code == 200, resp.text
    used = resp.json()["data"]["prompt_used"]
    assert used and isinstance(used, str)
    # 模板特征（cover_prompt_service.generate_cover_prompt 的输出）
    assert "novel cover art" in used
    assert "professional book cover" in used
    # 真发到上游的就是它，不是另算一条糊弄界面
    assert calls and calls[0]["prompt"] == used


@pytest.mark.anyio
async def test_written_prompt_reaches_upstream_verbatim(monkeypatch):
    """b. 写了 ⇒ prompt_used 以用户原文开头，上游收到的也是它。"""
    calls = _stub_upstream(monkeypatch)
    resp = await _post_v1({**BASE_V1, "prompt": USER_PROMPT})
    assert resp.status_code == 200, resp.text
    used = resp.json()["data"]["prompt_used"]
    assert used.startswith(USER_PROMPT), used
    assert calls and calls[0]["prompt"] == used


@pytest.mark.anyio
async def test_written_prompt_kept_when_style_preset_merges(monkeypatch):
    """b2. 风格预设只往后追加，不改写用户写的字（否则用户会怀疑自己的话被改写）。"""
    calls = _stub_upstream(monkeypatch)
    preset_id = next(iter(cover_mod.STYLE_PRESETS))
    resp = await _post_v1({**BASE_V1, "prompt": USER_PROMPT, "style_preset": preset_id, "style_strength": 0.8})
    assert resp.status_code == 200, resp.text
    used = resp.json()["data"]["prompt_used"]
    assert used.startswith(USER_PROMPT), used
    assert "art style:" in used
    assert calls and calls[0]["prompt"] == used


@pytest.mark.anyio
async def test_empty_string_prompt_equals_blank(monkeypatch):
    """d. 空串与不传等价：前端两种「留空」形态都不许把空提示词发给上游。"""
    calls = _stub_upstream(monkeypatch)
    resp = await _post_v1({**BASE_V1, "prompt": "   "})
    assert resp.status_code == 200, resp.text
    used = resp.json()["data"]["prompt_used"]
    assert "novel cover art" in used
    assert calls and calls[0]["prompt"] == used


def test_v2_schema_has_no_prompt_field():
    """c. V2 端点不认 prompt：schema 里没有这个字段（传了会被静默丢弃）。"""
    fields = cover_mod.GenerateV2Request.model_fields
    assert "prompt" not in fields
    # V1 反而是真的有这个字段（留空 ⇒ Optional）
    assert "prompt" in cover_mod.CoverGenerateRequest.model_fields
    assert cover_mod.CoverGenerateRequest.model_fields["prompt"].is_required() is False


@pytest.mark.anyio
async def test_v2_ignores_prompt_in_payload(monkeypatch):
    """c2. 就算有人把 prompt 塞进 V2，它也不会生效（prompt_used 里没有那段字）。"""
    calls = _stub_upstream(monkeypatch)

    async def _dispatch(model_, prompt, neg, w, h, quality, seed=None, trace=None):
        calls.append({"prompt": prompt, "negative_prompt": neg})
        return _png()

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _dispatch)
    payload = {
        "concept": {
            "concept_id": "c1",
            "concept_type": "character",
            "title": "方案甲",
            "visual_story": "a lone cultivator stands before a mountain gate",
        },
        "prompt": USER_PROMPT,
        "width": 256,
        "height": 340,
    }
    resp = await _post_v2(payload)
    assert resp.status_code == 200, resp.text
    used = resp.json()["data"]["prompt_used"]
    assert USER_PROMPT not in used
    assert calls and USER_PROMPT not in calls[0]["prompt"]


@pytest.mark.anyio
async def test_auto_prompt_without_novel_is_still_usable():
    """留空且没有作品信息时也要给出可用的通用模板（不返回空串）。"""
    prompt = await cover_mod._auto_cover_prompt(None)
    assert isinstance(prompt, str) and len(prompt) > 100
    assert "no text" in prompt
