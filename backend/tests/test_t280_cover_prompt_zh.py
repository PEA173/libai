"""T-280 · 「本次实际提示词」的中英对照（prompt_used_zh）。

用户原话：「生成图片后下面显示的提示词增加中文版，也就是英文和对应翻译的中文」。

纪律（本文件逐条钉住）：
  d. 后端在 prompt_used 之外新增 prompt_used_zh：非空、是中文、**绝不调 LLM**
     （本地模型一次 60 秒，界面等不起），且确定性可复现；
  e. 同一份参数的中文与英文语义对应：题材中文名、主角性别、背景、配色逐项对上；
  f. 手写提示词：英文行=原文、中文行如实标注「（你手写的描述，未做翻译）」，不编假翻译；
  g. 不许编造：英文里没有的题材/性别不出现；认不出中文说法的片段原样附上并标「（原文）」。

全部用桩：不联网、不真调本机生图账号、不真调 LLM。
"""
from __future__ import annotations

import random
import re
from io import BytesIO

from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import ConceptType, CoverConcept, GenerateV2Request

MODEL_AGNES = {
    "id": "m-agnes",
    "name": "Agnes Image 2.5",
    "provider": "agnes",
    "modelId": "agnes-image-2.5-flash",
}

# 一份「参数齐全」的概念：题材、主角性别、背景、配色都能从参数里查出来
GENRE_TITLE = "国风仙侠·孤剑"
SUBJECT = "a young man seated in meditation"
ENVIRONMENT = "misty mountain landscape"
PALETTE = ["#0B1B3A", "#C8A24B"]
USER_PROMPT = "a lone lighthouse keeper at midnight, teal fog, cinematic"
BASE_V1 = {"engine": "text2img", "quality": "standard", "width": 512, "height": 512}

CJK = re.compile(r"[\u4e00-\u9fff]")


def _png(width: int = 512, height: int = 512) -> bytes:
    """必须造出 > MIN_COVER_IMAGE_BYTES 的真 PNG：纯色图会被判「过小文件」而走失败分支。"""
    rnd = random.Random(width * 1000 + height)
    raw = bytes(rnd.getrandbits(8) for _ in range(width * height * 3))
    buf = BytesIO()
    Image.frombytes("RGB", (width, height), raw).save(buf, format="PNG")
    data = buf.getvalue()
    assert len(data) >= cover_mod.MIN_COVER_IMAGE_BYTES, f"桩图片过小: {len(data)}B"
    return data


def _concept(**kw) -> CoverConcept:
    payload = dict(
        concept_id="c1",
        concept_type=ConceptType.CHARACTER,
        title=GENRE_TITLE,
        visual_story=f"{SUBJECT} on a floating stone, holding an ancient sword",
        subject=SUBJECT,
        character="dark hooded robe",
        environment=ENVIRONMENT,
        action="sword floating in mid air",
        composition="cinematic composition",
        camera="shallow depth of field",
        focal_point="the sword",
        color_palette=list(PALETTE),
        lighting="top light",
        mood="solemn",
        negative_constraints="no text, no watermark",
        key_elements=["ancient sword", "floating stone"],
        rationale="国风仙侠题材的静修画面",
    )
    payload.update(kw)
    return CoverConcept(**payload)


def _v2_request(**kw) -> GenerateV2Request:
    concept = kw.pop("concept", None) or _concept()
    return GenerateV2Request(concept=concept, width=256, height=340, **kw)


def _stub_v2(monkeypatch) -> list:
    """桩在真正发上游那一层（_text2img_dispatch）：绝不联网。"""
    calls: list = []

    async def _fake_text2img(model_, prompt, neg, width, height, quality, seed=None, trace=None):
        calls.append({"prompt": prompt, "negative_prompt": neg})
        return _png(256, 340)

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL_AGNES))
    monkeypatch.setattr(cover_mod, "_text2img_dispatch", _fake_text2img)
    monkeypatch.setattr(cover_mod, "_persist_cover_image", lambda *a, **kw: "http://test/cover.png")
    return calls


def _stub_v1(monkeypatch) -> list:
    calls: list = []

    async def _fake(model_, req, ref_bytes=None, *a, **kw):
        calls.append({"prompt": getattr(req, "prompt", None)})
        return _png()

    monkeypatch.setattr(cover_mod, "_resolve_model", lambda _mid=None: dict(MODEL_AGNES))
    for name in ("_generate_agnes_image", "_generate_sdwebui", "_generate_ollama", "_generate_openai_compatible"):
        monkeypatch.setattr(cover_mod, name, _fake)
    monkeypatch.setattr(cover_mod, "_persist_cover_image", lambda *a, **kw: "http://test/cover.png")
    return calls


def _spy_llm(monkeypatch) -> list:
    """把 LLM 网关换成「一被调用就记下来」的桩。"""
    import app.core.llm_helper as llm_helper

    calls: list = []

    async def _spy(*a, **kw):
        calls.append((a, kw))
        raise AssertionError("生成中文对照时不许调 LLM（本地模型一次 60 秒，界面等不起）")

    monkeypatch.setattr(llm_helper, "call_llm", _spy)
    return calls


async def _post_v1(payload: dict):
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(cover_mod.router, prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/cover/generate", json=payload)


# ==================== d. 非空、中文、零外呼 ====================

async def test_v2_prompt_used_zh_is_present_and_chinese(monkeypatch):
    """d1. V2 响应在 prompt_used 之外多了 prompt_used_zh，且它真的是中文。"""
    calls = _stub_v2(monkeypatch)
    data = (await cover_mod.generate_cover_v2(_v2_request()))["data"]
    zh = data["prompt_used_zh"]
    assert isinstance(zh, str) and zh.strip(), "prompt_used_zh 缺失或为空"
    assert len(CJK.findall(zh)) >= 10, f"中文太少，不像中文对照：{zh}"
    assert data["prompt_used"].strip(), "英文那一行不许因此消失"
    assert calls and calls[0]["prompt"] == data["prompt_used"], "英文行必须是真发出去的那一串"


async def test_v2_prompt_used_zh_never_calls_llm(monkeypatch):
    """d2. 零外呼：整条中文对照链路一次 LLM 都不许调。"""
    llm_calls = _spy_llm(monkeypatch)
    _stub_v2(monkeypatch)
    data = (await cover_mod.generate_cover_v2(_v2_request()))["data"]
    assert data["prompt_used_zh"].strip()
    assert llm_calls == [], "生成中文对照时调了 LLM"


def test_v2_prompt_used_zh_is_deterministic():
    """d3. 同一份参数两次拼接结果一字不差（没有随机数/时间戳/模型参与）。"""
    first = cover_mod._build_v2_prompt_zh(_concept())
    second = cover_mod._build_v2_prompt_zh(_concept())
    assert first == second
    assert first.strip()


def test_v2_response_schema_declares_prompt_used_zh():
    assert "prompt_used_zh" in cover_mod.GenerateV2Response.model_fields


async def test_zh_is_not_the_english_prompt_copied_over(monkeypatch):
    """反向验证的守卫：中文行必须带中文结构标记，把英文原样搬过来就会红。"""
    _stub_v2(monkeypatch)
    data = (await cover_mod.generate_cover_v2(_v2_request()))["data"]
    zh, en = data["prompt_used_zh"], data["prompt_used"]
    assert zh != en, "中文行就是英文原样，等于没做中文版"
    for marker in ("配色：", "光照：", "构图："):
        assert marker in zh, f"中文行缺结构化中文标记 {marker}：{zh}"


# ==================== e. 中英文逐项语义对应 ====================

async def test_zh_corresponds_to_en_parameters_item_by_item(monkeypatch):
    """e. 题材中文名 / 主角性别 / 背景 / 配色——逐项断言。"""
    _stub_v2(monkeypatch)
    data = (await cover_mod.generate_cover_v2(_v2_request()))["data"]
    zh, en = data["prompt_used_zh"], data["prompt_used"]

    # 1) 题材：题材来自同一份概念参数（标题/理由）——中文里必须有题材中文名
    assert "仙侠" in zh, zh
    # 2) 主角性别：从同一份概念的 subject/character/visual_story 里认出来
    assert "男性主角" in zh, zh
    # 3) 背景：中文行标出「背景：」，并把英文原文原样带上（不编中文景色）
    assert f"背景：{ENVIRONMENT}（原文）" in zh, zh
    assert ENVIRONMENT in en, "英文 prompt 里也该有同一句背景"
    # 4) 配色：两个色值各自对上一个中文色名
    assert "深蓝" in zh, zh
    assert "古金" in zh, zh
    assert "配色：" in zh, zh
    # 5) 主体/结构也要对上：英文的主体描述在中文行里同样出现（标原文，不许编）
    assert f"主体：{SUBJECT}（原文）" in zh, zh
    # 6) 光照：英文的 "top light" 对中文「顶光」
    assert "光照：顶光" in zh, zh


def test_zh_palette_maps_hex_and_named_colors():
    """配色映射：hex 与英文色名都要能查出来，查不出来才留原文。"""
    assert cover_mod._zh_color("#0B1B3A") == "深蓝"
    assert cover_mod._zh_color("#C8A24B") == "古金"
    assert cover_mod._zh_color("deep blue") == "深蓝"
    assert cover_mod._zh_color("完全认不出的颜色") == ""
    zh = cover_mod._build_v2_prompt_zh(_concept(color_palette=["完全认不出的颜色"]))
    assert "配色原文：完全认不出的颜色（原文）" in zh, zh


# ==================== g. 不许编造 ====================

def test_no_genre_no_gender_no_invention():
    """题材/性别查不出来就不写，绝不给概念安一个它没有的题材或主角。"""
    concept = _concept(
        title="概念乙",
        visual_story="rain over an empty street",
        subject="an empty street",
        character="",
        environment="rain over an empty street",
        rationale="",
        key_elements=[],
        mood="",
        lighting="",
        color_palette=[],
        negative_constraints="no text",
    )
    zh = cover_mod._build_v2_prompt_zh(concept)
    for genre in set(cover_mod._ZH_GENRES.values()):
        assert genre not in zh, f"没题材却写出了「{genre}」：{zh}"
    assert "男性主角" not in zh and "女性主角" not in zh, zh
    # 认不出中文说法的片段原样附上并标（原文）
    assert "背景：rain over an empty street（原文）" in zh, zh


def test_female_protagonist_is_detected():
    zh = cover_mod._build_v2_prompt_zh(
        _concept(
            subject="a young woman standing on a bridge",
            visual_story="a young woman standing on a bridge above the city",
            character="white cloak",
        )
    )
    assert "女性主角" in zh, zh
    assert "男性主角" not in zh, zh


# ==================== f. 手写提示词 ====================

async def test_v1_handwritten_prompt_zh_is_honest_label(monkeypatch):
    """f. 手写 ⇒ 英文行=原文；中文行如实标注「（你手写的描述，未做翻译）」。"""
    calls = _stub_v1(monkeypatch)
    resp = await _post_v1({**BASE_V1, "prompt": USER_PROMPT})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["prompt_used"].startswith(USER_PROMPT)
    assert calls and calls[0]["prompt"] == data["prompt_used"]
    assert data["prompt_used_zh"] == "（你手写的描述，未做翻译）"
    assert data["prompt_used_zh"] == cover_mod.PROMPT_USED_ZH_HANDWRITTEN


async def test_v1_auto_prompt_zh_is_honest_label(monkeypatch):
    """f2. 留空自动生成同样不做机器翻译，如实标注来源。"""
    _stub_v1(monkeypatch)
    resp = await _post_v1(dict(BASE_V1))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["prompt_used"].strip()
    assert data["prompt_used_zh"] == "（按作品信息自动生成，未做翻译）"
    assert data["prompt_used_zh"] == cover_mod.PROMPT_USED_ZH_AUTO
