# -*- coding: utf-8 -*-
"""B线要害修复回归（2026-12-20）：pool回退 / 书名分频道 / CP污染过滤 / 字数机械核。

背景：自由发散女频无CP真跑不及格——pool 503无回退、CP榜单书污染无CP发散、
书名提示词男频八股、开篇宣称1800-2200/章实际三章共约1500无机械核。
"""
import asyncio
import json

import pytest


# ---------- ③ CP污染过滤 ----------

def test_无CP识别与CP证据过滤():
    from app.services.incubation_channel_guards import (
        anchors_no_cp, cp_filter_note, filter_cp_evidence, is_no_cp_positioning,
    )

    assert is_no_cp_positioning(["无CP", "大女主"])
    assert anchors_no_cp({"channel": "女频", "tags": ["无CP"]}, ["无CP大女主"])
    assert not is_no_cp_positioning(["甜宠", "1v1"])

    evidence = [
        {"name": "认错夫君，崔大人说他愿为爱做替", "tags": '["宫斗宅斗"]', "category": "宫斗宅斗"},
        {"name": "被权臣强娶后逃脱，才知是重生", "tags": "[]", "category": "宫斗宅斗"},
        {"name": "上朝第一天，吃瓜自爆我女扮男装", "tags": "[]", "category": "古言脑洞"},
        {"name": "不嫁人，我专盘全族账", "tags": '["无CP"]', "category": "宫斗宅斗"},
    ]
    kept, removed = filter_cp_evidence(evidence)
    assert [k["name"] for k in kept] == ["上朝第一天，吃瓜自爆我女扮男装", "不嫁人，我专盘全族账"]
    assert {r["cp_signal"] for r in removed} == {"夫君", "强娶"}
    note = cp_filter_note(removed, len(kept))
    assert "已剔除" in note and "剩余可用证据 2 本" in note


@pytest.mark.asyncio
async def test_pool准备_无CP过滤证据并明示(monkeypatch):
    from app.api import incubate

    async def fake_evidence(anchors, limit=12):
        materials = [
            "《认错夫君，崔大人说他愿为爱做替》(作者:x, 分类:宫斗宅斗)",
            "《上朝第一天，吃瓜自爆我女扮男装》(作者:y, 分类:古言脑洞)",
        ]
        evidence = [
            {"name": "认错夫君，崔大人说他愿为爱做替", "tags": "[]", "category": "宫斗宅斗"},
            {"name": "上朝第一天，吃瓜自爆我女扮男装", "tags": "[]", "category": "古言脑洞"},
        ]
        return materials, evidence

    async def fake_pack(**kwargs):
        return {"markdown": "", "meta": {}}

    monkeypatch.setattr(incubate, "_fetch_ranking_evidence", fake_evidence)
    import app.services.wangwen_cognition as wc
    monkeypatch.setattr(wc, "build_market_cognition", fake_pack)

    req = incubate.PoolSourceRequest(
        source="ai",
        anchors={"channel": "女频", "category": "古代言情",
                 "genres": ["大女主流", "无CP流"], "tags": ["无CP", "大女主"],
                 "story_length": "long"},
        must_include=["无CP大女主"], count=8,
    )
    ctx = await incubate._prepare_pool_source(req)
    assert ctx["no_cp"] is True
    assert [e["name"] for e in ctx["evidence"]] == ["上朝第一天，吃瓜自爆我女扮男装"]
    assert ctx["cp_filter"]["removed"][0]["cp_signal"] == "夫君"
    assert "无CP证据过滤·已剔除" in ctx["constraint_text"]
    assert "认错夫君" not in ctx["materials_prompt"]
    # pool 系统提示词主编口径按频道（retest2-B：此前写死男频主编）
    assert ctx["system_prompt"].startswith("你是女频网文资深主编")


# ---------- ② 书名分频道 ----------

def test_书名口径四档():
    from app.services.incubation_channel_guards import title_channel_directive

    # 前端 blueprint.channel 真实取值 'female'/'male'，中文口径也要认（retest2-B）
    assert "女频无CP" in title_channel_directive("female", no_cp=True)
    assert "照配额执行" in title_channel_directive("male")
    female_no_cp = title_channel_directive("女频", no_cp=True)
    assert "女频无CP" in female_no_cp and "男频八股" in female_no_cp
    assert "夫君/嫁娶/宠" in female_no_cp
    female = title_channel_directive("女频")
    assert "频道口径覆盖·女频" in female and "无CP" not in female.split("】")[0]
    male = title_channel_directive("男频")
    assert "男频" in male and "照配额执行" in male
    short = title_channel_directive("", story_length="short")
    assert "短篇" in short and "16~25" in short


@pytest.mark.asyncio
async def test_书名生成_女频无CP注入覆盖段(monkeypatch):
    from app.api import incubate

    captured = {}

    async def fake_gen(messages, **kwargs):
        captured.setdefault("messages", messages)  # 试点路先生成后评审，只看第一次生成提示词
        return json.dumps([{"title": "祠堂摊账，我盘清全族", "formula": "A",
                            "hook": "摊账清算", "image": "账"}], ensure_ascii=False)

    monkeypatch.setattr(incubate, "_call_incubate_generation", fake_gen)
    req = incubate.GenerateStageRequest(
        stage="title",
        context=incubate.IncubateContext(blueprint={
            "channel": "female", "category": "古代言情", "story_length": "long",
            "core_genres": "大女主流, 无CP流", "key_tags": "无CP, 大女主, 古言",
        }),
    )
    data = await incubate.generate_stage(req)
    prompt = captured["messages"][1]["content"]
    assert "频道口径覆盖·女频无CP大女主" in prompt
    # 试点路瘦身提示词不再带男频八股基线，覆盖段直接进事实卡（冲突时以覆盖段为准）
    assert data["data"]["stage"] == "title"


# ---------- ① pool 回退 ----------

def test_备用池派生候选(monkeypatch):
    from app.core import llm_helper

    config = {"models": [
        {"id": "m1", "modelId": "agnes-3.0-flash", "provider": "agnes", "enabled": True},
        {"id": "m2", "modelId": "meta/llama-3-70b-instruct", "provider": "nvidia",
         "enabled": True, "baseUrl": "https://example.invalid/v1"},
        {"id": "m3", "modelId": "本地视觉模型 Qwen2.5-VL-3B", "provider": "local-engine",
         "enabled": True},
        {"id": "m4", "modelId": "disabled-model", "provider": "nvidia", "enabled": False},
        {"id": "m5", "modelId": "no-key-model", "provider": "nvidia", "enabled": True},
    ]}
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: config)

    def fake_creds(provider, model_id):
        if model_id == "m2":
            return ("k", "https://example.invalid/v1", "meta/llama-3-70b-instruct")
        return ("", "", "")

    monkeypatch.setattr(llm_helper, "get_model_credentials", fake_creds)
    derived = llm_helper._derived_fallback_candidates("agnes", "agnes-3.0-flash", set())
    assert [(d["provider"], d["model"]) for d in derived] == [
        ("nvidia", "meta/llama-3-70b-instruct")]


def test_熔断文案带冷却剩余():
    from app.core.llm_helper import classify_llm_failure

    kind, msg = classify_llm_failure(
        Exception("circuit open: 全部候选模型都在熔断冷却中（agnes/x（冷却剩余约42秒））"))
    assert kind == "circuit" and "冷却剩余约42秒" in msg


@pytest.mark.asyncio
async def test_pool失败明示回退与本地证据(monkeypatch):
    from app.api import incubate

    async def fake_prepare(request):
        return {
            "blocked": None, "source": "ai", "want": 8,
            "must_include": [], "must_exclude": [],
            "evidence": [{"name": "上朝第一天，吃瓜自爆我女扮男装"}],
            "cp_filter": {"no_cp": True, "removed": [], "kept": 1, "note": ""},
            "strategy": "", "strategy_label": "",
        }

    async def boom(messages, **kwargs):
        raise Exception("circuit open: 全部候选模型都在熔断冷却中（agnes/x（冷却剩余约42秒））")

    monkeypatch.setattr(incubate, "_prepare_pool_source", fake_prepare)
    monkeypatch.setattr(incubate, "_pool_source_messages", lambda ctx, creativity_guard="": [])
    monkeypatch.setattr(incubate, "_resolve_ideation_sampling",
                        lambda t: (0.8, 0.88, 0.15, ""))
    monkeypatch.setattr(incubate, "_call_llm_active", boom)
    monkeypatch.setattr(incubate, "fallback_candidate_labels",
                        lambda *a, **k: ["nvidia/meta/llama-3-70b-instruct"])

    req = incubate.PoolSourceRequest(source="ai", anchors={}, count=8)
    out = await incubate.pool_source(req)
    assert out["code"] == 1
    data = out["data"]
    assert data["cards"] == [] and data["degraded"] is True
    assert data["reason"]["code"] == "circuit"
    assert "冷却剩余约42秒" in data["reason"]["msg"]
    assert data["fallback"]["attempted"] is True
    assert data["fallback"]["candidates"] == ["nvidia/meta/llama-3-70b-instruct"]
    assert data["fallback"]["local_evidence_count"] == 1
    assert "未编造" in data["fallback"]["note"]


@pytest.mark.asyncio
async def test_quality_check_503降级未评分不500(monkeypatch):
    from app.api import incubate

    async def boom(messages, **kwargs):
        raise Exception("AI 服务暂不可用(503)")

    monkeypatch.setattr(incubate, "_call_llm_active", boom)
    monkeypatch.setattr(incubate, "fallback_candidate_labels", lambda *a, **k: [])
    req = incubate.QualityCheckRequest(blueprint={}, stage_contents={})
    out = await incubate.quality_check(req)
    assert out["code"] == 0
    assert out["data"]["passed"] is None
    assert out["data"]["degraded"] is True
    assert out["data"]["score_status"] == "unavailable"


# ---------- ④ 字数机械核 ----------

def test_开篇三章宣称与实际不符():
    from app.services.prose_quality_gate import check_chapter_word_claim

    body = "沈蘅玉站在祠堂里，看着族长把茶盏摔在地上，碎瓷溅到她脚面上，她没有退。" * 12
    answer = ("下面是三章全文，每章约1800–2200字。\n"
              f"## 第一章 摔盏\n{body}\n## 第二章 缺口\n{body}\n## 第三章 摊账\n{body}\n")
    check = check_chapter_word_claim("写开篇三章，每章约1800-2200字", answer)
    assert check["applicable"] is True and check["ok"] is False
    assert len(check["chapters"]) == 3 and len(check["issues"]) == 3
    assert "未达标" in check["message"]


def test_改稿宣称汉字数不符_汇报段不算正文():
    from app.services.prose_quality_gate import check_chapter_word_claim

    body = "第二日，沈蘅玉把全族的历年账目摊在了祠堂正堂，一页一页翻给族老看。" * 30
    answer = (f"### 第三章（改稿后全文）\n## 第三章 摊账\n{body}\n"
              "### 执行结果汇报\n- 改稿内容：第三章扩到约 1900 汉字，达标。\n")
    check = check_chapter_word_claim("改第三章", answer)
    assert check["applicable"] is True and check["ok"] is False
    assert check["claim"]["unit"] == "汉字" and check["claim"]["low"] == 1900
    assert len(check["chapters"]) == 1


def test_字数达标与无宣称不误伤():
    from app.services.prose_quality_gate import check_chapter_word_claim

    body = "沈蘅玉把账册摊在祠堂正堂，一页一页翻给族老看，谁拿了公中的银子谁自己站出来说话。" * 55
    ok = check_chapter_word_claim(
        "每章约1800-2200字", "每章约1800-2200字。\n## 第一章 摊账\n" + body)
    assert ok["applicable"] is True and ok["ok"] is True
    none = check_chapter_word_claim("写一章看看", "## 第一章 摊账\n" + body)
    assert none["applicable"] is False
    # 「本章约N字」是模型最常见宣称口径，必须解析（retest2-B 实测漏检）
    inflated = check_chapter_word_claim(
        "写一章", "## 第一章 摊账\n" + body + "\n\n## 汇报\n本章约3000字，已达标。")
    assert inflated["applicable"] is True and inflated["ok"] is False


@pytest.mark.asyncio
async def test_对话门禁_字数不符附注脚明示(monkeypatch):
    from app.api import ai as ai_api

    body = "沈蘅玉站在祠堂里，看着族长把茶盏摔在地上，她没有退。" * 15
    answer = ("下面是三章全文，每章约1800-2200字。\n"
              f"## 第一章 摔盏\n{body}\n## 第二章 缺口\n{body}\n## 第三章 摊账\n{body}")

    class FakeReport:
        verdicts = []
        decision = "PASS"
        risk_tier = ""
        answer_hash = ""
        claims = []
        repair_count = 0

    async def fake_eval(user_message, ans):
        return FakeReport()

    monkeypatch.setattr(ai_api, "_evaluate_quality_report", fake_eval)
    payload = await ai_api._assess_answer_quality_enforced(
        "写开篇三章正文，每章约1800-2200字", answer)
    assert payload["gate_decision"] == "WORD_COUNT_MISMATCH"
    assert payload["allow_commit"] is True
    assert "系统字数机械核" in payload["repaired_answer"]
    assert "未达标" in payload["repaired_answer"]
    assert payload["issues"][0]["validator"] == "chapter_word_count"



@pytest.mark.asyncio
async def test_call_llm_手写链为空时回退备用池(monkeypatch):
    """pool 503 根因回归：fallbackChain 为空时直连调用曾直接 503，
    现在应自动派生已启用备用模型接住。"""
    from app.core import llm_helper

    calls = []

    async def fake_inner(provider, key, base_url, model, *args, **kwargs):
        calls.append(model)
        if model == "primary-dead-b":
            raise Exception("503 Service Unavailable")
        return "OK-FROM-BACKUP"

    class _PoolMgr:
        @staticmethod
        async def get_pool(*a, **k):
            return None

    monkeypatch.setattr(llm_helper, "_call_llm_inner", fake_inner)
    monkeypatch.setattr(llm_helper, "_load_fallback_chain", lambda: [])
    monkeypatch.setattr(llm_helper, "_load_fallback_config", lambda: {
        "enabled": True, "timeoutSeconds": 5, "maxRetriesPerProvider": 1,
        "backoffBaseSeconds": 0, "backoffMaxSeconds": 0, "backoffJitter": 0,
        "recognizeAsRetryable": [503],
    })
    monkeypatch.setattr(llm_helper, "load_model_config", lambda: {"models": [
        {"id": "pb", "modelId": "primary-dead-b", "provider": "agnes", "enabled": True},
        {"id": "bk", "modelId": "backup-live-b", "provider": "nvidia",
         "enabled": True, "baseUrl": "http://backup"},
    ]})
    monkeypatch.setattr(llm_helper, "get_model_credentials",
                        lambda provider, model_id: ("k", "http://backup", "backup-live-b"))
    monkeypatch.setattr(llm_helper, "_get_provider_semaphore",
                        lambda p: asyncio.Semaphore(1))
    monkeypatch.setattr("app.core.key_rotator.get_key_pool_manager", lambda: _PoolMgr())

    result = await llm_helper.call_llm(
        [{"role": "user", "content": "hi"}],
        model="primary-dead-b", provider="agnes",
        api_key="k", base_url="http://primary",
    )
    assert result == "OK-FROM-BACKUP"
    assert calls == ["primary-dead-b", "backup-live-b"]
