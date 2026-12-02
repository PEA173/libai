"""T-254 · 生图诚实性：主模型失败就如实失败，绝不静默换第三方服务。

覆盖：
  a. 主模型失败 => 明确错误 + 零外呼（不碰 pollinations）+ 不伪装成功
  b. 兜底代码已从源码删除（生图路径里 pollinations 计数为 0）
  c. negative_prompt 为空 => 请求体无该键；非空 => 有该键
  d. JPEG 输入 => 产物扩展名与真实魔数一致（不许叫 .png 的 JPEG）
  e. 失败不写 cover_records；成功写且来源字段真实
  f. 失败文案中性（不含模型名/端点/堆栈）
  g. 非图片字节 => 如实失败、不落盘

全部用桩：不联网、不真调本机生图账号。
"""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import (
    ConceptType,
    CoverConcept,
    CoverGenerateRequest,
    GenerateV2Request,
    NEUTRAL_COVER_FAILURE_MESSAGE,
    _detect_image_format,
    _persist_cover_image,
)
from app.core.config import settings

COVER_SRC = Path(cover_mod.__file__)
APP_API_DIR = COVER_SRC.parent
APP_SERVICES_DIR = COVER_SRC.parents[1] / "services"

MODEL = {
    "id": "m-agnes",
    "name": "Agnes Image 2.5",
    "provider": "agnes",
    "modelId": "agnes-image-2.5-flash",
}


# ==================== 工具 ====================

def _png(w: int, h: int) -> bytes:
    out = BytesIO()
    Image.new("RGB", (w, h), (30, 40, 50)).save(out, format="PNG")
    return out.getvalue()


def _jpeg(w: int, h: int) -> bytes:
    out = BytesIO()
    Image.new("RGB", (w, h), (200, 120, 60)).save(out, format="JPEG")
    return out.getvalue()


def _upload_path(url: str) -> Path:
    return settings.data_path / "uploads" / "cover_generated" / url.rsplit("/", 1)[1]


def _v2_request(**kw) -> GenerateV2Request:
    concept = CoverConcept(
        concept_id="c1",
        concept_type=ConceptType.CHARACTER,
        title="测试概念",
        visual_story="a lone cultivator stands before a mountain gate",
    )
    return GenerateV2Request(concept=concept, width=256, height=340, **kw)


class _NetworkRecorder:
    """任何真实外呼都被记下来 —— 用来断言「零请求」。"""

    calls: list = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kw):
        type(self).calls.append(("GET", str(url)))
        raise AssertionError(f"不允许外呼: {url}")

    async def post(self, url, **kw):
        type(self).calls.append(("POST", str(url)))
        raise AssertionError(f"不允许外呼: {url}")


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


async def _cover_record_rows():
    from app.core.database import get_db

    async for db in get_db():
        cur = await db.execute("SELECT COUNT(*) FROM cover_records")
        row = await cur.fetchone()
        return int(row[0])
    return 0


async def _ensure_cover_records_table():
    from app.core.database import _init_cover_records_table, get_db

    async for db in get_db():
        await _init_cover_records_table(db)
        await db.commit()
        break


async def _last_cover_record():
    from app.core.database import get_db

    async for db in get_db():
        cur = await db.execute(
            "SELECT model_id, model_name, engine, image_url FROM cover_records "
            "ORDER BY created_at DESC LIMIT 1"
        )
        return await cur.fetchone()
    return None


# ==================== a. 主模型失败：零外呼、明确报错 ====================

@pytest.mark.asyncio
async def test_v2_primary_failure_does_not_call_third_party(monkeypatch):
    _NetworkRecorder.calls = []
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _NetworkRecorder)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise RuntimeError("agnes 429 at https://api.agnes.example/v1/images/generations")

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await cover_mod.generate_cover_v2(_v2_request())

    assert ei.value.status_code == 502
    assert ei.value.detail == NEUTRAL_COVER_FAILURE_MESSAGE
    assert _NetworkRecorder.calls == [], "主模型失败后仍有外部请求 —— 兜底没删干净"
    assert not hasattr(cover_mod, "_generate_pollinations")


@pytest.mark.asyncio
async def test_v1_primary_failure_does_not_call_third_party(monkeypatch):
    _NetworkRecorder.calls = []
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _NetworkRecorder)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise RuntimeError("agnes upstream error")

    monkeypatch.setattr(cover_mod, "_generate_agnes_image", _boom)

    req = CoverGenerateRequest(engine="text2img", prompt="a cover", width=256, height=340)
    with pytest.raises(cover_mod.HTTPException) as ei:
        await cover_mod.generate_cover(req)

    assert ei.value.status_code == 502
    assert ei.value.detail == NEUTRAL_COVER_FAILURE_MESSAGE
    assert _NetworkRecorder.calls == [], "V1 仍在失败后外呼第三方"
    assert not hasattr(cover_mod, "_generate_pollinations")


@pytest.mark.asyncio
async def test_http_response_body_reports_failure_not_success(monkeypatch):
    """走真实 ASGI 路由，看用户实际拿到的响应体（含状态码与 body）。"""
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(cover_mod.router, prefix="/api")

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise RuntimeError("agnes 500 https://api.agnes.example/v1/images/generations")

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _boom)

    payload = {
        "concept": {
            "concept_id": "c1",
            "concept_type": "character",
            "title": "测试概念",
            "visual_story": "a lone cultivator stands before a mountain gate",
        },
        "width": 256,
        "height": 340,
    }
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/cover/generate-v2", json=payload)

    assert resp.status_code == 502
    body = resp.json()
    assert body["detail"] == NEUTRAL_COVER_FAILURE_MESSAGE
    text = resp.text.lower()
    for leak in ("pollinations", "agnes", "https", "traceback", "agnes-image"):
        assert leak not in text, f"失败响应里回显了内部信息: {leak}"
    assert "image_url" not in text, "失败响应不能带图（否则就是伪装成功）"


# ==================== b. 兜底代码已删除 ====================

def _code_part(line: str) -> str:
    """去掉行内注释后的代码部分（注释里提到 pollinations 是允许的）。"""
    return line.split("#", 1)[0]


def test_no_third_party_fallback_in_generation_source():
    src = COVER_SRC.read_text(encoding="utf-8")
    offenders = [ln.strip() for ln in src.splitlines() if "pollinations" in _code_part(ln).lower()]
    assert offenders == [], f"生图路径仍有兜底代码: {offenders}"
    assert "image.pollinations.ai" not in src


def test_no_third_party_fallback_in_cover_related_services():
    targets = [p for p in APP_API_DIR.rglob("*.py") if "cover" in p.name.lower()]
    targets += [p for p in APP_SERVICES_DIR.rglob("*.py") if "cover" in p.name.lower() or "image" in p.name.lower()]
    assert targets, "没有找到生图相关模块，扫描目标为空"
    for path in targets:
        src = path.read_text(encoding="utf-8", errors="ignore")
        offenders = [ln.strip() for ln in src.splitlines() if "pollinations" in _code_part(ln).lower()]
        assert offenders == [], f"{path.name} 仍有第三方兜底: {offenders}"


# ==================== c. negative_prompt 空串不发 ====================

def _stub_agnes(monkeypatch):
    _BodyCapturingClient.bodies = []
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _BodyCapturingClient)

    def _creds(provider, model_id):
        return ("k", "http://127.0.0.1:1", "agnes-image-2.5-flash")

    monkeypatch.setattr("app.core.llm_helper.get_model_credentials", _creds)


@pytest.mark.asyncio
async def test_empty_negative_prompt_is_omitted(monkeypatch):
    _stub_agnes(monkeypatch)
    req = CoverGenerateRequest(
        engine="text2img", prompt="a cover", negative_prompt="", width=64, height=64,
    )
    await cover_mod._generate_agnes_image(dict(MODEL), req, [])
    body = _BodyCapturingClient.bodies[0]
    assert body["prompt"] == "a cover"
    assert "negative_prompt" not in body, "空 negative_prompt 仍被发送（agnes 会间歇性拒收）"


@pytest.mark.asyncio
async def test_none_negative_prompt_is_omitted(monkeypatch):
    _stub_agnes(monkeypatch)
    req = CoverGenerateRequest(engine="text2img", prompt="a cover", width=64, height=64)
    await cover_mod._generate_agnes_image(dict(MODEL), req, [])
    assert "negative_prompt" not in _BodyCapturingClient.bodies[0]


@pytest.mark.asyncio
async def test_non_empty_negative_prompt_is_sent(monkeypatch):
    _stub_agnes(monkeypatch)
    req = CoverGenerateRequest(
        engine="text2img", prompt="a cover", negative_prompt="blurry, text", width=64, height=64,
    )
    await cover_mod._generate_agnes_image(dict(MODEL), req, [])
    assert _BodyCapturingClient.bodies[0]["negative_prompt"] == "blurry, text"


# ==================== d. 产物必须真图片格式 ====================

def test_jpeg_at_exact_size_is_not_saved_as_png():
    url = _persist_cover_image(_jpeg(256, 340), 256, 340, None, None, tag="t254")
    path = _upload_path(url)
    assert path.is_file()
    data = path.read_bytes()
    fmt, ext = _detect_image_format(data)
    assert fmt in ("PNG", "JPEG")
    suffix = path.suffix.lower()
    assert suffix in (".png", ".jpg", ".jpeg"), suffix
    assert (suffix == ".png") == (fmt == "PNG"), f"扩展名 {suffix} 与真实格式 {fmt} 不一致"


def test_resized_jpeg_is_reencoded_to_png():
    url = _persist_cover_image(_jpeg(1000, 1000), 256, 340, None, None, tag="t254")
    path = _upload_path(url)
    fmt, _ext = _detect_image_format(path.read_bytes())
    assert fmt == "PNG", "尺寸不匹配时 JPEG 必须重编码成 PNG"


def test_png_passthrough_still_works():
    data = _png(256, 340)
    url = _persist_cover_image(data, 256, 340, None, None, tag="t254")
    path = _upload_path(url)
    assert _detect_image_format(path.read_bytes())[0] == "PNG"
    assert path.suffix == ".png"


def test_non_image_bytes_fail_honestly_and_are_not_saved():
    before = set(p.name for p in (settings.data_path / "uploads" / "cover_generated").glob("*")) \
        if (settings.data_path / "uploads" / "cover_generated").is_dir() else set()
    with pytest.raises(cover_mod.HTTPException) as ei:
        _persist_cover_image(b"<html>502 Bad Gateway</html>", 256, 340, None, None, tag="t254")
    assert ei.value.detail == NEUTRAL_COVER_FAILURE_MESSAGE
    after_dir = settings.data_path / "uploads" / "cover_generated"
    after = set(p.name for p in after_dir.glob("*")) if after_dir.is_dir() else set()
    assert after == before, "非图片字节被落盘了"


# ==================== e. cover_records 只在真成功时写 ====================

@pytest.mark.asyncio
async def test_failure_writes_no_cover_record(monkeypatch):
    await _ensure_cover_records_table()
    before = await _cover_record_rows()

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise RuntimeError("agnes 429")

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _boom)

    with pytest.raises(cover_mod.HTTPException):
        await cover_mod.generate_cover_v2(_v2_request())

    assert await _cover_record_rows() == before, "失败也写了 cover_records（垃圾记录）"


@pytest.mark.asyncio
async def test_success_writes_record_with_real_source(monkeypatch):
    await _ensure_cover_records_table()
    before = await _cover_record_rows()

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _ok(*a, **kw):
        return _png(1024, 1024)

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _ok)

    resp = await cover_mod.generate_cover_v2(_v2_request())
    assert resp["code"] == 0
    assert resp["data"]["provider"] == MODEL["provider"]
    assert resp["data"]["model_id"] == MODEL["id"]

    assert await _cover_record_rows() == before + 1
    row = await _last_cover_record()
    assert row["model_id"] == MODEL["id"]
    assert row["model_name"] == MODEL["name"]


# ==================== f. 失败文案中性 ====================

@pytest.mark.asyncio
async def test_failure_text_is_neutral(monkeypatch):
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise RuntimeError(
            "POST https://api.agnes.example/v1/images/generations failed: 429 agnes-image-2.5-flash was rejected\n"
            'Traceback (most recent call last):\n  File "cover.py", line 1, in <module>'
        )

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _boom)

    with pytest.raises(cover_mod.HTTPException) as ei:
        await cover_mod.generate_cover_v2(_v2_request())
    detail = ei.value.detail
    lowered = detail.lower()
    for leak in ("agnes", "http", "traceback", "file ", "429", "pollinations", "api."):
        assert leak not in lowered, f"失败文案回显了内部信息: {leak}"
    assert detail == NEUTRAL_COVER_FAILURE_MESSAGE


@pytest.mark.asyncio
async def test_v1_failure_text_is_neutral(monkeypatch):
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL))

    async def _boom(*a, **kw):
        raise cover_mod.HTTPException(status_code=502, detail="生图接口调用失败: {'error': 'agnes 429'}")

    monkeypatch.setattr(cover_mod, "_generate_agnes_image", _boom)

    req = CoverGenerateRequest(engine="text2img", prompt="a cover", width=256, height=340)
    with pytest.raises(cover_mod.HTTPException) as ei:
        await cover_mod.generate_cover(req)
    assert ei.value.detail == NEUTRAL_COVER_FAILURE_MESSAGE
    assert "agnes" not in ei.value.detail.lower()
