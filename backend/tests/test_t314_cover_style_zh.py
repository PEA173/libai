# backend/tests/test_t314_cover_style_zh.py
"""T-314 · 参考图分析输出改成「纯视觉语言 + 中文」。

背景（2026-11-01 实测真实调用 POST /api/cover/analyze-style，120s 返回）：
    source: vision | model: qwen2.5-vl-3b-instruct
    mood: vibrant / lighting: even / keywords: [colorful, saturated, modern, streetwear, vibrant]
两个问题：① mood / lighting / texture / art_direction 是英文，界面直接给中文用户看；
② style_keywords 混进题材词/服装词（streetwear），不是纯视觉语言。

修法（任务边界）：只改真源 skills/cover_style_analyst/SKILL.md（T-275 已确认 get_prompt
优先读它），**不动** cover.py 里的内联默认，因此 test_prompt_skill_drift 仍按 WHITELIST
的 FAR 口径成立（那条白名单条目由本文件反向守着：只要技能侧回到英文，本文件先红）。

本文件锁八件事：
    a. 技能源码断言：四个显示字段要求中文 + style_keywords 纯视觉词禁令 + 结构契约不变；
    b. get_prompt("cover_style_analyst", …) 真调用返回新增要求（技能文件是真源）；
    c. 漂移测试仍绿 —— 由 pytest backend/tests/test_prompt_skill_drift.py 独立跑，不在此重复；
    d. 解析兼容：桩返回**中文** JSON ⇒ 字段正常落库；桩返回**旧英文** JSON ⇒ 也不崩、原样透传；
    e. 真实一次调用 —— 手工工况（视觉服务 8090 / 后端 8000），不进 pytest（本机 1.3–4 token/s）；
    f. 端点回归：POST /cover/analyze-style 等价路径返回 code=0 且字段齐全（style 8 + composition ≥10）；
    g. 反向验证：坏词探测器本身有效（能用用户实测输出里的 streetwear 复现报警），
       避免 d 的断言变成空转；并断言后端**不做翻译**（旧英文值原样保留 = 旧数据不迁移）。
"""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

import pytest
from PIL import Image

from app.api import cover as cover_mod
from app.api.cover import StyleAnalysisRequest, analyze_cover_style

SKILL_MD = Path(__file__).resolve().parents[2] / "skills" / "cover_style_analyst" / "SKILL.md"

# 四个必须中文的显示字段（键名 → 技能里必须出现的标签）
ZH_FIELDS = {
    "mood": "mood（氛围）",
    "lighting": "lighting（光型）",
    "texture": "texture（质感）",
    "art_direction": "art_direction（美术方向）",
}

# 纯视觉词禁令：这三类词都不许出现在 style_keywords
TOPIC_WORDS = ("废土", "仙侠", "赛博朋克", "校园", "末世", "武侠")
COSTUME_WORDS = ("streetwear", "和服", "西装", "校服", "军装")
IDENTITY_WORDS = ("学生", "武士", "少女", "侦探", "将军")
# 2026-11-02 实测第二轮（桩外真调用）暴露的第四类坏词：情绪/叙事词也算「非视觉语言」
MOOD_NARRATIVE_WORDS = ("神秘", "对峙", "悲伤", "紧张")

ZH_CHAR = re.compile(r"[\u4e00-\u9fff]")

# 技能输出骨架里的 8 个 style 字段（端点另外还会回填 raw_analysis，见 RETURNED_STYLE_KEYS）
STYLE_KEYS = {
    "color_palette", "mood", "lighting", "texture", "composition",
    "visual_density", "style_keywords", "art_direction",
}
RETURNED_STYLE_KEYS = STYLE_KEYS | {"raw_analysis"}

VISION_MODEL = {
    "id": "cfg-vision-1",
    "name": "tester/vision-model",
    "provider": "openai",
    "modelId": "tester/vision-model",
    "baseUrl": "https://upstream.invalid/v1",
    "capabilities": ["chat", "vision"],
    "apiKeys": [{"keyId": "k1", "key": "sk-test", "enabled": True}],
}

# 中文桩：改完之后模型应当返回的形态
ZH_JSON = json.dumps({
    "style": {
        "color_palette": ["#1B1032", "#FF4FA3", "#F5E6C8"],
        "mood": "压抑·神秘",
        "lighting": "逆光轮廓",
        "texture": "厚涂笔触",
        "composition": "中心对称",
        "visual_density": "balanced",
        "style_keywords": ["高饱和", "霓虹粉紫", "强对比", "中心对称", "柔和辉光"],
        "art_direction": "厚涂",
    },
    "composition": {
        "focal_subject": "背着光的人影",
        "character_desc": "长发、深色长风衣、侧身站立",
        "scene_desc": "雨夜霓虹街道，地面反光",
        "subject_area": "center",
        "shot_type": "medium",
        "foreground_elements": ["雨丝", "霓虹灯牌"],
        "background_desc": "纵深街道与雾",
        "negative_space": "画面上方大片留黑",
        "visual_hierarchy": "人影最亮，灯牌次亮，背景最暗",
        "camera_angle": "eye-level",
        "depth_of_field": "shallow",
        "atmosphere": "湿冷、安静",
    },
}, ensure_ascii=False)

# 旧英文桩：逐字复刻 2026-11-01 实测返回（旧记录形态，必须继续能解析）
LEGACY_EN_JSON = json.dumps({
    "style": {
        "color_palette": ["#FF69B4", "#FFD700", "#800080", "#00FF00", "#FF00FF"],
        "mood": "vibrant",
        "lighting": "even",
        "texture": "flat",
        "composition": "centered",
        "visual_density": "balanced",
        "style_keywords": ["colorful", "saturated", "modern", "streetwear", "vibrant"],
        "art_direction": "illustration",
    },
    "composition": {
        "focal_subject": "a girl in streetwear",
        "subject_area": "center",
        "shot_type": "medium",
        "foreground_elements": ["neon sign"],
        "background_desc": "city night",
        "negative_space": "top area",
        "visual_hierarchy": "subject first",
        "camera_angle": "eye-level",
        "depth_of_field": "shallow",
        "atmosphere": "energetic",
    },
})


def _png_data_url(w: int = 64, h: int = 64, color=(128, 64, 200)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _skill_body() -> str:
    return SKILL_MD.read_text(encoding="utf-8")


def _banned_keyword_hits(keywords) -> list:
    """把 style_keywords 里踩到题材/服装/人物身份词的那些挑出来（大小写不敏感）。"""
    hits = []
    for word in keywords or []:
        low = str(word).lower()
        for bad in TOPIC_WORDS + COSTUME_WORDS + IDENTITY_WORDS + MOOD_NARRATIVE_WORDS:
            if bad.lower() in low:
                hits.append(str(word))
                break
    return hits


def _skill_json_block(body: str) -> dict:
    """从技能正文里抠出输出 JSON 骨架（它是合法 JSON，占位符都是字符串）。"""
    start = body.index("{", body.index("Output EXACTLY this JSON"))
    return json.loads(body[start:].strip())


@pytest.fixture()
def _stub_vision(monkeypatch):
    """把 vision 模型与 call_llm 都换成桩，返回「最后一次实际发出的请求参数」。"""
    seen: dict = {}
    monkeypatch.setattr(cover_mod, "_vision_capable_models", lambda cfg=None: [dict(VISION_MODEL)])

    def _install(payload: str):
        async def _fake_call(**kwargs):
            seen.update(kwargs)
            return payload

        monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_call)
        return seen

    return _install


# ==================== a. 技能源码断言 ====================
class TestSkillFileRequirements:
    def test_four_display_fields_demand_chinese(self):
        body = _skill_body()
        for field, label in ZH_FIELDS.items():
            assert label in body, "技能里没有「" + label + " 必须中文」的标签：" + field
        assert "必须写简体中文" in body, "技能没把「中文」写成硬要求（模型会继续回英文）"
        assert "禁止写英文单词" in body, "缺少英文禁令，mood/lighting 仍可能回 vibrant/even"
        # 旧口径必须消失，否则模型拿到的仍是英文提示
        for stale in ("mood word", "lighting type", "texture/art direction"):
            assert stale not in body, "技能里还留着旧英文占位符：" + stale

    def test_style_keywords_must_be_pure_visual(self):
        body = _skill_body()
        assert "纯视觉" in body, "技能没有「纯视觉词」这条要求"
        assert "禁止出现题材词" in body, "缺少题材词禁令"
        assert "禁止出现题材词" in body and "服装词" in body, "缺少服装词禁令"
        assert "人物身份词" in body, "缺少人物身份词禁令"
        assert "情绪叙事词" in body, "缺少情绪/叙事词禁令（实测关键词里出现过「神秘」「对峙」）"
        assert "神秘" in body and "对峙" in body, "情绪叙事词没给反例"
        assert "streetwear" in body, "禁令没给服装词反例（模型不知道边界在哪）"
        # 禁令的反例必须被标成「不合格」，不能只是列出来
        bad_line = next(
            (line for line in body.splitlines() if "streetwear" in line), ""
        )
        assert "不合格" in body and bad_line, "streetwear 反例没有被标成不合格示例"

    def test_output_contract_unchanged(self):
        """结构契约不许被这次改口径顺手改掉（端点按 style/composition 两块解析）。"""
        payload = _skill_json_block(_skill_body())
        assert set(payload) == {"style", "composition"}, "输出骨架的顶层键变了"
        assert set(payload["style"]) == STYLE_KEYS, "style 字段集变了：" + str(
            sorted(set(payload["style"]) ^ STYLE_KEYS)
        )
        assert len(payload["composition"]) >= 10, "composition 字段被削减到 10 个以下"
        assert payload["style"]["color_palette"] == ["#RRGGBB", "#RRGGBB", "#RRGGBB"], (
            "color_palette 必须保持 #RRGGBB 口径"
        )
        assert "#RRGGBB" in _skill_body()

    def test_enum_fields_keep_english_contract(self):
        """视觉密度/景别/机位/景深这几个分级字段按任务要求「其余字段不变」。"""
        body = _skill_body()
        for enum_hint in ("dense/sparse/balanced", "close-up/medium/full/wide",
                          "eye-level/low-angle/bird-eye/dutch", "shallow/deep/middle"):
            assert enum_hint in body, "分级字段的枚举契约丢了：" + enum_hint


# ==================== b. get_prompt 真调用 ====================
class TestGetPromptServesNewRules:
    def test_served_prompt_carries_the_new_requirements(self):
        from app.core.prompt_registry import get_prompt, get_skill_body

        served = get_prompt("cover_style_analyst", "SENTINEL_MISSING_SKILL")
        assert "SENTINEL_MISSING_SKILL" not in served, "get_prompt 没读技能文件（回落到了内联默认）"
        assert served == (get_skill_body("cover_style_analyst") or "").strip()
        for marker in ("必须写简体中文", "纯视觉", "禁止出现题材词", "服装词", "streetwear", "#RRGGBB"):
            assert marker in served, "get_prompt 返回值缺少新增要求：" + marker
        for field_label in ZH_FIELDS.values():
            assert field_label in served, "get_prompt 返回值缺少中文要求：" + field_label

    def test_prompt_actually_sent_to_vision_model_contains_rules(self, _stub_vision):
        """b 的落地形态：真实调用点把技能正文放进 system prompt（不是只躺在文件里）。"""
        seen = _stub_vision(ZH_JSON)
        import asyncio

        asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
            analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))
        )
        system_prompt = seen["messages"][0]["content"]
        assert "必须写简体中文" in system_prompt, "送到模型的 system prompt 里没有中文要求"
        assert "纯视觉" in system_prompt


# ==================== d + f. 解析兼容 / 端点回归 ====================
class TestParseCompatibility:
    @pytest.mark.asyncio
    async def test_chinese_stub_lands_all_fields(self, _stub_vision):
        _stub_vision(ZH_JSON)
        res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

        assert res["code"] == 0
        data = res["data"]
        assert data["source"] == "vision"
        assert data["actual_model"] == VISION_MODEL["modelId"]

        style = data["style"]
        assert set(style) == RETURNED_STYLE_KEYS, "中文桩落库后 style 字段集不齐"
        for field in ("mood", "lighting", "texture", "art_direction", "composition"):
            assert ZH_CHAR.search(style[field]), field + " 不是中文：" + repr(style[field])
        assert style["mood"] == "压抑·神秘"
        assert style["art_direction"] == "厚涂"
        assert style["color_palette"] == ["#1B1032", "#FF4FA3", "#F5E6C8"]
        assert _banned_keyword_hits(style["style_keywords"]) == [], (
            "中文桩的关键词里混进了题材/服装/人物身份词：" + str(style["style_keywords"])
        )
        assert all(ZH_CHAR.search(kw) for kw in style["style_keywords"]), (
            "style_keywords 不是中文：" + str(style["style_keywords"])
        )

        comp = data["composition"]
        assert len(comp) >= 10, "composition 字段少于 10 个：" + str(sorted(comp))
        assert comp["focal_subject"] == "背着光的人影"
        assert comp["character_desc"] and comp["scene_desc"], "character_desc/scene_desc 没落库"
        assert comp["atmosphere"] == "湿冷、安静"

    @pytest.mark.asyncio
    async def test_legacy_english_stub_still_parses_verbatim(self, _stub_vision):
        """旧记录形态（全英文 + streetwear）不许报错，也不许被后端偷偷翻译。"""
        _stub_vision(LEGACY_EN_JSON)
        res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

        assert res["code"] == 0
        style = res["data"]["style"]
        assert set(style) == RETURNED_STYLE_KEYS
        assert style["mood"] == "vibrant", "旧值必须原样透传（旧数据不迁移）"
        assert style["lighting"] == "even"
        assert style["art_direction"] == "illustration"
        assert style["style_keywords"] == ["colorful", "saturated", "modern", "streetwear", "vibrant"]
        assert "streetwear" in _banned_keyword_hits(style["style_keywords"]), (
            "反向前提不成立：坏词探测器认不出旧数据里的 streetwear，d 的断言会空转"
        )
        assert res["data"]["composition"]["focal_subject"] == "a girl in streetwear"

    @pytest.mark.asyncio
    async def test_legacy_stub_with_missing_fields_keeps_defaults(self, _stub_vision):
        """更老的记录可能只有 mood：缺字段走模型默认值，不抛异常。"""
        _stub_vision(json.dumps({"style": {"mood": "epic"}, "composition": {}}))
        res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))
        style = res["data"]["style"]
        assert style["mood"] == "epic"
        assert style["color_palette"] == []
        assert style["style_keywords"] == []
        assert res["data"]["composition"]["depth_of_field"] == "shallow"

    @pytest.mark.asyncio
    async def test_endpoint_response_is_field_complete(self, _stub_vision):
        """f. 端点回归：字段齐全（style 8 个 + composition ≥10），响应结构不变。"""
        _stub_vision(ZH_JSON)
        res = await analyze_cover_style(StyleAnalysisRequest(reference_image=_png_data_url()))

        assert set(res) == {"code", "message", "data"}
        assert res["code"] == 0 and res["message"]
        data = res["data"]
        assert set(data) == {"style", "composition", "raw_analysis", "source", "actual_model"}
        assert STYLE_KEYS <= set(data["style"]), "style 少字段：" + str(sorted(STYLE_KEYS - set(data["style"])))
        assert len(data["composition"]) >= 10, "composition 字段数应 ≥10"
        assert data["raw_analysis"] == ZH_JSON, "原始分析文本必须如实回填（可追溯）"


# ==================== g. 反向验证：探测器自己有效 ====================
class TestReverseVerification:
    def test_detector_reproduces_the_measured_bad_output(self):
        """用 2026-11-01 实测返回复现报警，证明 d 的「无坏词」断言不是空转。"""
        measured = ["colorful", "saturated", "modern", "streetwear", "vibrant"]
        assert _banned_keyword_hits(measured) == ["streetwear"]

    def test_detector_catches_all_four_categories(self):
        assert _banned_keyword_hits(["废土", "高饱和"]) == ["废土"]
        assert _banned_keyword_hits(["和服", "强对比"]) == ["和服"]
        assert _banned_keyword_hits(["少女", "逆光"]) == ["少女"]
        assert _banned_keyword_hits(["高饱和", "霓虹粉紫", "强对比"]) == []

    def test_detector_catches_the_second_measured_sample(self):
        """2026-11-02 真调用拿到 ["黑暗","神秘","对峙"]：全是情绪/叙事词，不是视觉语言。"""
        assert _banned_keyword_hits(["黑暗", "神秘", "对峙"]) == ["神秘", "对峙"]

    def test_backend_never_translates_legacy_values(self):
        """旧数据不迁移：cover.py 里没有任何「英文→中文」的映射表被动过手脚。"""
        source = (Path(__file__).resolve().parents[1] / "app" / "api" / "cover.py").read_text(
            encoding="utf-8"
        )
        for pair in ("vibrant", "even", "streetwear"):
            assert '"' + pair + '": "' not in source, (
                "cover.py 里出现了英文→中文映射，等于偷偷迁移旧数据：" + pair
            )
