"""T-262 · 生图重试不许把「判为过小/空图」的那一轮当成功返回。

缺陷形态（T-257 真跑探针抓到）：``img_bytes = await _text2img_dispatch(...)`` 先赋值、
随后才 raise；外层 ``if not img_bytes`` 判为假 ⇒ 接口 200 + 一张空/过小的图。

覆盖：
  a. 三次都返回空字节 => 接口 502（不是 200），不落盘、不写 cover_records
  b. 三次都返回过小图（真 PNG 但 < 1KB）=> 同上
  c. 第一次失败、第二次成功 => 200 且返回的就是第二次的字节
  d. 循环外读不到上一轮的 img_bytes（源码结构 + 行为双断言）
  e. seed：上游拒绝并丢弃它 => 响应不回显（seed=None）且 seed_ignored=True
  f. quality：Agnes/OpenAI 兼容通道忽略 => quality_used="" + quality_ignored=True；
     sdwebui 真的翻成 steps => 回显真实值
  g. style_preset：无效 id => style_preset_applied=False 且不回显；有效 id => True
  h. （外部）回归 pytest -q -k cover + import app.main + 三棘轮

全部用桩：不联网、不真调本机生图账号。
"""
from __future__ import annotations

import base64
import json
import random
import re
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import (
    ConceptType,
    CoverConcept,
    GenerateV2Request,
    NEUTRAL_COVER_FAILURE_MESSAGE,
    STYLE_PRESETS,
)
from app.core.config import settings

COVER_SRC = Path(cover_mod.__file__)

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
MODEL_SDWEBUI = {
    "id": "m-sd",
    "name": "SD XL",
    "provider": "sdwebui",
    "modelId": "sd-xl",
}


# ==================== 工具 ====================

def _png(tag: int = 0, w: int = 64, h: int = 64) -> bytes:
    """可区分内容的真 PNG：tag 不同 => 字节不同，且远大于 1KB。"""
    rnd = random.Random(tag)
    raw = bytes(rnd.getrandbits(8) for _ in range(w * h * 3))
    out = BytesIO()
    Image.frombytes("RGB", (w, h), raw).save(out, format="PNG")
    return out.getvalue()


def _tiny_png() -> bytes:
    """真 PNG 但体积远小于 MIN_COVER_IMAGE_BYTES（魔数合法、尺寸过小）。"""
    out = BytesIO()
    Image.new("RGB", (4, 4), (10, 20, 30)).save(out, format="PNG")
    data = out.getvalue()
    assert data.startswith(b"\x89PNG"), "桩数据必须是真 PNG"
    assert len(data) < cover_mod.MIN_COVER_IMAGE_BYTES
    return data


def _v2_request(**kw) -> GenerateV2Request:
    concept = CoverConcept(
        concept_id="c1",
        concept_type=ConceptType.CHARACTER,
        title="测试概念",
        visual_story="a lone cultivator stands before a mountain gate",
    )
    return GenerateV2Request(concept=concept, width=256, height=340, **kw)


def _v2_payload(**kw) -> dict:
    body = {
        "concept": {
            "concept_id": "c1",
            "concept_type": "character",
            "title": "测试概念",
            "visual_story": "a lone cultivator stands before a mountain gate",
        },
        "width": 256,
        "height": 340,
    }
    body.update(kw)
    return body


async def _post_v2(payload: dict):
    """走真实 ASGI 路由，拿到用户实际收到的 HTTP 状态码与响应体。"""
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(cover_mod.router, prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/cover/generate-v2", json=payload)


def _stub_dispatch(monkeypatch, outputs, model: dict = MODEL_AGNES):
    """按顺序吐出预设产物（Exception 实例直接抛），并记录每轮的入参。"""
    calls: list = []
    seq = list(outputs)

    async def _dispatch(model_, prompt, neg, w, h, quality, seed=None, trace=None):
        calls.append({"prompt": prompt, "seed": seed, "quality": quality})
        if not seq:
            raise AssertionError("重试次数超出桩数据，说明循环没有按预期停下")
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _dispatch)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(model))
    return calls


def _spy_persist(monkeypatch):
    """拦住落盘，把真正交给落盘环节的字节记下来。"""
    captured: list = []

    def _fake(data, width, height, title, author, *, tag="封面"):
        captured.append(data)
        return "http://test/fake-cover.png"

    monkeypatch.setattr(cover_mod, "_persist_cover_image", _fake)
    return captured


def _cover_dir_files() -> set:
    d = settings.data_path / "uploads" / "cover_generated"
    return set(p.name for p in d.glob("*")) if d.is_dir() else set()


async def _ensure_cover_records_table() -> None:
    from app.core.database import _init_cover_records_table, get_db

    async for db in get_db():
        await _init_cover_records_table(db)
        await db.commit()
        break


async def _cover_record_rows() -> int:
    from app.core.database import get_db

    async for db in get_db():
        cur = await db.execute("SELECT COUNT(*) FROM cover_records")
        row = await cur.fetchone()
        return int(row[0])
    return 0


class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        # 失败分支会把上游响应体截断写进日志，桩必须提供 text。
        self.text = json.dumps(payload, ensure_ascii=False)[:300]

    def json(self):
        return self._payload


class _ImageClient:
    """通用桩：按 URL 分辨通道，记录请求体，回一张真 PNG。"""

    bodies: list = []
    image: bytes = b""

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        type(self).bodies.append({"url": str(url), "json": json})
        b64 = base64.b64encode(type(self).image).decode()
        if "sdapi" in str(url):
            return _Resp(200, {"images": [b64]})
        return _Resp(200, {"data": [{"b64_json": b64}]})


def _stub_http(monkeypatch, model: dict, image: bytes):
    _ImageClient.bodies = []
    _ImageClient.image = image
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _ImageClient)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(model))
    monkeypatch.setattr(
        "app.core.llm_helper.get_model_credentials",
        lambda provider, model_id: ("k", "http://127.0.0.1:1", model.get("modelId")),
    )


# ==================== a. 三次空字节 => 502，不落盘、不写记录 ====================

async def test_a_all_attempts_empty_bytes_returns_502(monkeypatch):
    await _ensure_cover_records_table()
    before_rows = await _cover_record_rows()
    before_files = _cover_dir_files()

    calls = _stub_dispatch(monkeypatch, [b"", b"", b""])
    captured = _spy_persist(monkeypatch)

    resp = await _post_v2(_v2_payload())

    assert resp.status_code == 502, f"空图被当成成功返回了（HTTP {resp.status_code}）"
    body = resp.json()
    assert body["detail"] == NEUTRAL_COVER_FAILURE_MESSAGE
    assert "image_url" not in resp.text, "失败响应不许带图"
    for leak in ("agnes", "http", "traceback", "http://test/fake-cover.png"):
        assert leak not in resp.text.lower(), f"失败文案回显了内部信息: {leak}"

    assert len(calls) == cover_mod.MAX_COVER_GENERATION_ATTEMPTS, "没把重试用尽"
    assert captured == [], "不合格产物被送去落盘了"
    assert _cover_dir_files() == before_files, "失败场景落盘了"
    assert await _cover_record_rows() == before_rows, "失败场景写了 cover_records"


# ==================== b. 三次过小图 => 502，不落盘、不写记录 ====================

async def test_b_all_attempts_too_small_returns_502(monkeypatch):
    await _ensure_cover_records_table()
    before_rows = await _cover_record_rows()
    before_files = _cover_dir_files()

    tiny = _tiny_png()
    calls = _stub_dispatch(monkeypatch, [tiny, tiny, tiny])
    captured = _spy_persist(monkeypatch)

    resp = await _post_v2(_v2_payload())

    assert resp.status_code == 502, f"过小文件被当成成功返回了（HTTP {resp.status_code}）"
    assert resp.json()["detail"] == NEUTRAL_COVER_FAILURE_MESSAGE
    assert len(calls) == cover_mod.MAX_COVER_GENERATION_ATTEMPTS
    assert captured == []
    assert _cover_dir_files() == before_files
    assert await _cover_record_rows() == before_rows


# ==================== c. 第一次失败、第二次成功 => 返回第二次的字节 ====================

async def test_c_second_attempt_bytes_are_the_ones_returned(monkeypatch):
    first = _png(tag=1)
    second = _png(tag=2)
    assert first != second

    calls = _stub_dispatch(monkeypatch, [b"", second])
    captured = _spy_persist(monkeypatch)

    resp = await _post_v2(_v2_payload())

    assert resp.status_code == 200, resp.text
    assert len(calls) == 2, "成功之后还在重试"
    assert captured == [second], "落盘的不是第二次成功的字节（残留了失败轮的数据）"
    assert resp.json()["data"]["image_url"] == "http://test/fake-cover.png"


async def test_c2_first_too_small_then_good(monkeypatch):
    good = _png(tag=7)
    calls = _stub_dispatch(monkeypatch, [_tiny_png(), good])
    captured = _spy_persist(monkeypatch)

    resp = await _post_v2(_v2_payload())

    assert resp.status_code == 200, resp.text
    assert len(calls) == 2
    assert captured == [good]


# ==================== d. 循环外读不到上一轮 img_bytes ====================

def test_d_attempt_bytes_are_scoped_to_one_round():
    src = COVER_SRC.read_text(encoding="utf-8")
    assert "img_bytes = await _text2img_dispatch" not in src, (
        "又回到了「先赋值再 raise」的老写法：失败轮的字节会留在 img_bytes 里"
    )
    start = src.index("for attempt in range(MAX_COVER_GENERATION_ATTEMPTS)")
    end = src.index("if img_bytes is None:\n        # 全部重试用尽")
    loop_body = src[start:end]
    assigns = [
        ln.strip() for ln in loop_body.splitlines()
        if re.match(r"^\s*img_bytes\s*=", ln)
    ]
    assert assigns == ["img_bytes = attempt_bytes"], assigns
    assert "attempt_bytes = await _text2img_dispatch" in loop_body
    # 校验必须发生在赋值之前：先判合格，才允许提升为本轮结果
    assert loop_body.index("_invalid_generated_image_reason(attempt_bytes)") < \
        loop_body.index("img_bytes = attempt_bytes")


async def test_d_stale_round_never_reaches_persist(monkeypatch):
    """空图 / 过小图 / 非图片魔数 三种坏产物轮着来，全都不许被当成功。"""
    calls = _stub_dispatch(monkeypatch, [b"", _tiny_png(), b"<html>502 Bad Gateway</html>"])
    captured = _spy_persist(monkeypatch)

    resp = await _post_v2(_v2_payload())

    assert resp.status_code == 502
    assert len(calls) == cover_mod.MAX_COVER_GENERATION_ATTEMPTS
    assert captured == [], "把上一轮/本轮的坏字节送进了落盘环节"


# ==================== e. seed 被上游丢弃 => 不回显 ====================

class _SeedRejectingClient:
    """带 seed 就 400；不带 seed 才成功 —— 模拟上游拒收并丢弃该字段。"""

    bodies: list = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        # 必须存副本：重试时上游函数会 pop("seed") 修改同一个 dict。
        type(self).bodies.append(dict(json or {}))
        if "seed" in (json or {}):
            return _Resp(400, {"error": "unknown field: seed"})
        return _Resp(200, {"data": [{"b64_json": base64.b64encode(_png(tag=5)).decode()}]})


async def test_e_seed_dropped_by_upstream_is_not_echoed(monkeypatch):
    _SeedRejectingClient.bodies = []
    monkeypatch.setattr(cover_mod.httpx, "AsyncClient", _SeedRejectingClient)
    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL_AGNES))
    monkeypatch.setattr(
        "app.core.llm_helper.get_model_credentials",
        lambda provider, model_id: ("k", "http://127.0.0.1:1", MODEL_AGNES["modelId"]),
    )
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(seed=123456))
    data = resp["data"]

    assert any("seed" in b for b in _SeedRejectingClient.bodies), "第一轮应该带 seed 出去"
    assert any("seed" not in b for b in _SeedRejectingClient.bodies), "上游拒收后应该去掉 seed 重发"
    assert data["seed"] is None, "seed 被上游丢弃却回显成了生效值"
    assert data["seed_ignored"] is True


async def test_e2_seed_kept_when_upstream_accepts_it(monkeypatch):
    _stub_http(monkeypatch, MODEL_AGNES, _png(tag=6))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(seed=123456))
    data = resp["data"]

    assert _ImageClient.bodies[0]["json"]["seed"] == 123456, "seed 没真的发出去"
    assert data["seed"] == 123456
    assert data["seed_ignored"] is False


# ==================== f. quality 只有 sdwebui 真的用 ====================

async def test_f_quality_ignored_on_agnes(monkeypatch):
    _stub_http(monkeypatch, MODEL_AGNES, _png(tag=8))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(quality="high"))
    data = resp["data"]

    sent = _ImageClient.bodies[0]["json"]
    assert "steps" not in sent and "quality" not in sent, "Agnes 通道根本没接 quality"
    assert data["quality_ignored"] is True, "Agnes 忽略 quality 却回显成生效了"
    assert data["quality_used"] == ""


async def test_f2_quality_ignored_on_openai_compatible(monkeypatch):
    _stub_http(monkeypatch, MODEL_OPENAI, _png(tag=9))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(quality="high"))
    data = resp["data"]

    sent = _ImageClient.bodies[0]["json"]
    assert "steps" not in sent
    assert data["quality_ignored"] is True
    assert data["quality_used"] == ""


async def test_f3_quality_echoed_when_sdwebui_really_uses_it(monkeypatch):
    _stub_http(monkeypatch, MODEL_SDWEBUI, _png(tag=10))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(quality="high"))
    data = resp["data"]

    sent = _ImageClient.bodies[0]["json"]
    assert sent["steps"] == 30, "high 档没翻成 30 steps"
    assert data["quality_used"] == "high"
    assert data["quality_ignored"] is False


# ==================== g. style_preset 无效 id 不许回显成已应用 ====================

async def test_g_invalid_style_preset_not_applied(monkeypatch):
    _stub_http(monkeypatch, MODEL_AGNES, _png(tag=11))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(style_preset="no-such-preset-id"))
    data = resp["data"]

    assert data["style_preset_applied"] is False
    assert data["style_preset"] is None, "查不到的预设 id 被打成了已应用"
    assert "art style:" not in data["prompt_used"]


async def test_g2_valid_style_preset_applied(monkeypatch):
    preset_id = next(iter(STYLE_PRESETS))
    _stub_http(monkeypatch, MODEL_AGNES, _png(tag=12))
    _spy_persist(monkeypatch)

    resp = await cover_mod.generate_cover_v2(_v2_request(style_preset=preset_id))
    data = resp["data"]

    assert data["style_preset_applied"] is True
    assert data["style_preset"] == preset_id
    assert "art style:" in data["prompt_used"], "标了已应用却没进 prompt"
