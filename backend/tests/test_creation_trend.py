"""今日创作风向标：JSON 契约 / 兜底 / 缓存。"""
from __future__ import annotations

import json

import pytest

from app.services import creation_trend_service as svc


BOOKS = [
    {
        "name": "废土枪神", "author": "甲", "tags": ["废土", "枪械", "囤积"],
        "weeklyClicks": 120000, "collectionCount": 8000,
        "description": "机械系退役工匠在地下黑市卖军火。",
    },
    {
        "name": "万族入侵", "author": "乙", "tags": ["武道", "永久Buff", "面板"],
        "weeklyClicks": 98000, "collectionCount": 7000,
        "description": "武道平民把临时增益叠成永久被动。",
    },
    {
        "name": "全球求生", "author": "丙", "tags": ["求生", "交易", "两界"],
        "weeklyClicks": 87000, "collectionCount": 6000,
        "description": "跨世界交易面板，现实物资换异界神物。",
    },
    {
        "name": "不可名状", "author": "丁", "tags": ["克苏鲁", "调查员", "反差"],
        "weeklyClicks": 76000, "collectionCount": 5000,
        "description": "特调局新人其实是不可名状本身。",
    },
]


def _valid_payload() -> str:
    return json.dumps({
        "headline": "反内耗与降维收割主导",
        "thesis": "废土、武道、求生三条线都在做即时反馈。",
        "reader_emotion": "读者要当场拿回主动权。",
        "market_opportunity": "把规则反转做成可视化机制。",
        "writing_advice": ["书名直给", "简介写事件", "前三章兑现"],
        "risk_alerts": ["不要长铺垫", "不要圣母"],
        "hot_terms": [{"term": "数值贬值", "why": "标签高频", "evidence": "3 本命中"}],
        "inspirations": [{
            "title": "废土降临，全小区就我没重生",
            "one_liner": "卖一把枪，叠一层永久火力。",
            "protagonist": "地下黑市退役工匠",
            "mechanism": "每笔交易把临时收益转成永久被动",
            "opening": ["被帮派收保护费", "当场试枪反杀", "军方上门下大单"],
            "tags": ["废土", "枪械", "永久叠层"],
        }],
        "title_patterns": ["从[手艺]开始，我垄断了[体系]"],
        "opening_hooks": ["开局被规则惩罚"],
        "plot_devices": ["隔空交易面板"],
        "pitfalls": ["前三章不要铺世界观"],
    }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_generate_uses_llm_json_and_normalizes(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    calls = {"n": 0}

    async def fake_llm(**kwargs):
        if "待打磨灵感" in kwargs["messages"][1]["content"]:
            return json.dumps({"inspirations": [{"index": 0, "polished": [
                "废土降临，全小区就我没重生"]}]}, ensure_ascii=False)
        calls["n"] += 1
        return "```json\n" + _valid_payload() + "\n```"

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="新书榜", gender="male",
        category="都市", data_as_of="2026-10-23",
    )
    assert out["success"] is True
    assert out["source"] == "llm"
    assert out["headline"].startswith("反内耗")
    assert out["report"]["headline"].startswith("反内耗")
    assert len(out["inspirations"]) == 1
    assert out["inspirations"][0]["sellingPoints"][0] == "废土"
    assert calls["n"] == 1

    # 同榜单同日期第二次走缓存，不再调 LLM
    out2 = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="新书榜", gender="male",
        category="都市", data_as_of="2026-10-23",
    )
    assert out2["cached"] is True
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_llm_failure_falls_back_to_heuristic(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)

    async def boom(**kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", boom)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-23",
    )
    assert out["success"] is True
    assert out["source"] == "heuristic"
    assert 1 <= len(out["inspirations"]) <= 3
    assert out["hot_terms"], "兜底也必须给出热词"
    assert out["writing_advice"] and out["risk_alerts"]


@pytest.mark.asyncio
async def test_empty_books_returns_honest_failure(monkeypatch):
    out = await svc.generate_creation_trend(
        [], platform="fanqie", rank_type="阅读榜", gender="male", category="玄幻",
    )
    assert out["success"] is False
    assert out["source"] == "empty"


def test_repair_truncated_json_keeps_complete_prefix():
    """T-427：截断修复只丢尾部不完整元素，前面的完整成员要保住。"""
    raw = '{"a": 1, "b": [{"c": 2}, {"c": 3'
    fixed = svc._repair_truncated_json(raw)
    assert fixed == {"a": 1, "b": [{"c": 2}]}
    assert svc._extract_json(raw) == {"a": 1, "b": [{"c": 2}]}
    # 完全不是 JSON 的文本仍然返回 None（不猜）
    assert svc._repair_truncated_json("完全不是 JSON") is None


@pytest.mark.asyncio
async def test_truncated_llm_json_still_counts_as_llm(tmp_path, monkeypatch):
    """输出被 max_tokens 硬切时，救回已完整段落，不整份降级成启发式。

    实测事故（2026-12-11）：agnes-3.0-flash 输出正好 8192 token，
    JSON 缺尾部括号 → 旧逻辑整份丢弃 → 所有平台的风向标都只剩「本地兜底」。
    """
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    payload = json.dumps({
        "report": {"headline": "截断测试下的主判断", "overview": "先输出的这一段必须保住。"},
        "hotWords": [
            {"word": "数值贬值", "reason": "榜单高频", "usage": "写成账本"},
            {"word": "降维养老", "reason": "反差强", "usage": "开局即兑现"},
        ],
        "tags": ["废土", "面板"],
        "inspirations": [{
            "title": "被截断的灵感", "hook": "半句",
            "coreSetting": "这里开始被硬切",
        }],
    }, ensure_ascii=False)
    cut = payload[: payload.index('"coreSetting"') + 20]
    assert not cut.rstrip().endswith("}")

    async def fake_llm(**kwargs):
        return cut

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-24", force=True,
    )
    assert out["source"] == "llm", "截断不等于没生成，不能降级成启发式"
    assert out["report"]["headline"] == "截断测试下的主判断"
    assert out["hot_terms"][0]["term"] == "数值贬值"


def test_repair_truncated_json_keeps_complete_prefix():
    """T-427：截断修复只丢尾部不完整元素，前面的完整成员要保住。"""
    raw = '{"a": 1, "b": [{"c": 2}, {"c": 3'
    fixed = svc._repair_truncated_json(raw)
    assert fixed == {"a": 1, "b": [{"c": 2}]}
    assert svc._extract_json(raw) == {"a": 1, "b": [{"c": 2}]}
    # 完全不是 JSON 的文本仍然返回 None（不猜）
    assert svc._repair_truncated_json("完全不是 JSON") is None


@pytest.mark.asyncio
async def test_truncated_llm_json_still_counts_as_llm(tmp_path, monkeypatch):
    """输出被 max_tokens 硬切时，救回已完整段落，不整份降级成启发式。

    实测事故（2026-12-11）：agnes-3.0-flash 输出正好 8192 token，
    JSON 缺尾部括号 → 旧逻辑整份丢弃 → 所有平台的风向标都只剩「本地兜底」。
    """
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    payload = json.dumps({
        "report": {"headline": "截断测试下的主判断", "overview": "先输出的这一段必须保住。"},
        "hotWords": [
            {"word": "数值贬值", "reason": "榜单高频", "usage": "写成账本"},
            {"word": "降维养老", "reason": "反差强", "usage": "开局即兑现"},
        ],
        "tags": ["废土", "面板"],
        "inspirations": [{
            "title": "被截断的灵感", "hook": "半句",
            "coreSetting": "这里开始被硬切",
        }],
    }, ensure_ascii=False)
    cut = payload[: payload.index('"coreSetting"') + 20]
    assert not cut.rstrip().endswith("}")

    async def fake_llm(**kwargs):
        return cut

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-24", force=True,
    )
    assert out["source"] == "llm", "截断不等于没生成，不能降级成启发式"
    assert out["report"]["headline"] == "截断测试下的主判断"
    assert out["hot_terms"][0]["term"] == "数值贬值"


@pytest.mark.asyncio
async def test_default_model_failure_retries_with_backup(tmp_path, monkeypatch):
    """默认模型失败后换一次备胎（只在用户没显式指定模型时），别直接躺平给兜底。"""
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(svc, "_trend_backup_model", lambda exclude="": ("backup-model", "backup-prov"))
    payload = json.dumps({
        "report": {"headline": "备胎跑出来的判断", "overview": "第二模型成功。"},
        "hotWords": [{"word": "数值贬值", "reason": "高频", "usage": "写成账本"}],
        "tags": ["废土"], "inspirations": [],
        "writingToolkit": {"titlePatterns": ["从A开始"], "openingHooks": ["开局被罚"],
                           "characterArcs": ["从被动到主动"], "plotDevices": ["账本机制"],
                           "avoidPitfalls": ["不要长铺垫"]},
    }, ensure_ascii=False)
    seen = []

    async def fake_llm(**kw):
        seen.append(kw.get("model"))
        if len(seen) == 1:
            raise RuntimeError("primary down")
        return payload

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-25", force=True,
    )
    assert out["source"] == "llm"
    assert out["report"]["headline"] == "备胎跑出来的判断"
    assert len(seen) >= 2 and seen[0] != seen[1]


@pytest.mark.asyncio
async def test_explicit_model_does_not_switch_to_backup(tmp_path, monkeypatch):
    """用户显式指定模型时不换：结论必须可复现。"""
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(svc, "_trend_backup_model", lambda exclude="": ("backup-model", "backup-prov"))
    seen = []

    async def boom(**kw):
        seen.append(kw.get("model"))
        raise RuntimeError("model down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", boom)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="玄幻", data_as_of="2026-10-26", force=True,
        model="my-explicit-model", provider="my-prov",
    )
    assert out["source"] == "heuristic"
    assert seen and set(seen) == {"my-explicit-model"}


def _payload(headline, hot, title):
    return json.dumps({
        "report": {"headline": headline, "overview": headline + "的展开说明。",
                   "laneTrend": "赛道变化说明。", "topicOpportunity": "机会说明。",
                   "commercialAdvice": "建议说明。", "riskNotes": "风险说明。"},
        "hotWords": [{"word": w, "reason": "r", "usage": "u"} for w in hot],
        "inspirations": [{
            "title": title,
            "titleCandidates": [title, "诡异降临，全小区就我没重生", "规则怪谈：我能看见通关提示"],
            "hook": "一句话卖点", "coreSetting": "核心设定", "protagonist": "守夜人",
            "conflict": "冲突", "goldenFinger": "机制有代价",
            "sellingPoints": ["爽点"], "keywords": ["标签"],
        }],
    }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_daily_cache_heat_change_no_regen_and_cross_day_regen(tmp_path, monkeypatch):
    """当日已生成不重复生成：热度微变不击穿；跨天才自动生成新一期。"""
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(svc, "_today_str", lambda: "2026-12-19")
    calls = {"n": 0}

    async def fake_llm(**kwargs):
        if "待打磨灵感" in kwargs["messages"][1]["content"]:
            return json.dumps({"inspirations": [{"index": 0, "polished": [
                "诡异降临，全小区就我没重生"]}]}, ensure_ascii=False)
        calls["n"] += 1
        return _payload("第一版判断", ["数值贬值", "降维养老"], "诡异降临，全小区就我没重生")

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    kw = dict(platform="fanqie", rank_type="阅读榜", gender="male",
              category="悬疑脑洞", data_as_of="2026-12-19")
    out1 = await svc.generate_creation_trend(BOOKS, **kw)
    assert calls["n"] == 1 and out1["cached"] is False
    # 同日二次打开 + 热度变化：读当日缓存，不调模型，提示榜单已更新
    hotter = [dict(b, weeklyClicks=int(b["weeklyClicks"]) * 2) for b in BOOKS]
    out2 = await svc.generate_creation_trend(hotter, **kw)
    assert out2["cached"] is True and out2["cache_status"] == "today"
    assert out2["board_updated_since_generation"] is True
    assert calls["n"] == 1
    # 跨天：自动生成新一期
    monkeypatch.setattr(svc, "_today_str", lambda: "2026-12-20")
    out3 = await svc.generate_creation_trend(hotter, **kw)
    assert out3["cached"] is False and calls["n"] >= 2


@pytest.mark.asyncio
async def test_force_regen_avoids_duplicate_content(tmp_path, monkeypatch):
    """手动重生成：上一版要点喂模型避开，重复超阈值自动重试一次。"""
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(svc, "_today_str", lambda: "2026-12-19")
    prompts = []
    replies = [
        _payload("第一版判断", ["数值贬值", "降维养老"], "诡异降临，全小区就我没重生"),
        # 手动重生成第一稿与上一版重复 -> 应触发重试
        _payload("第一版判断", ["数值贬值", "降维养老"], "诡异降临，全小区就我没重生"),
        _payload("换个角度看供给侧", ["职业错位", "代价结算"], "说好苟命，我却在副本收租"),
    ]
    main_calls = {"n": 0}

    async def fake_llm(**kwargs):
        prompts.append(kwargs["messages"][1]["content"])
        if "待打磨灵感" in prompts[-1]:
            return json.dumps({"inspirations": [{"index": 0, "polished": [
                "诡异降临，全小区就我没重生", "说好苟命，我却在副本收租"]}]},
                ensure_ascii=False)
        main_calls["n"] += 1
        return replies[min(main_calls["n"] - 1, len(replies) - 1)]

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    kw = dict(platform="fanqie", rank_type="阅读榜", gender="male",
              category="悬疑脑洞", data_as_of="2026-12-19")
    await svc.generate_creation_trend(BOOKS, **kw)
    out = await svc.generate_creation_trend(BOOKS, force=True, **kw)
    assert main_calls["n"] == 3  # 首生成 + 重生成 + 防重复重试（打磨调用另计）
    assert any("避开上一版" in x for x in prompts)
    assert out["headline"] == "换个角度看供给侧"
    assert out["duplicate_check"]["duplicate"] is False
    assert out["inspirations"][0]["titleScore"] >= 80


def test_title_quality_gate_rejects_template_titles():
    # 用户四批差劲：v1 文艺怪句、v2 模板功能句、v3 压线结构句都必须淘汰，
    # 高品质锚点必须进 80/90 档（v4 品质要素标尺）
    bad = ["规则怪谈：我靠职业技能封神", "中式庇护所：从签到九叔开始", "国运副本：我为狙击手",
           "账房先生不收怪谈的税", "守夜人把污染卖给了银行", "狱警不许怪异探监",
           "末日庇护所：我囤了亿吨水", "全民求生：我有无限淡水", "末世囤货：我囤了亿吨物资",
           "规则怪谈：我能看见通关提示", "全民副本，我有无限物资", "狱警给诡异定刑期"]
    for t in bad:
        r = svc.score_title(t)
        assert r["score"] < 70, (t, r)
    for t in ["末日庇护所：我囤了亿吨水", "全民求生：我有无限淡水", "规则怪谈：我能看见通关提示"]:
        assert svc.score_title(t)["score"] <= 58
    # v3 压线胜出句：结构对但品质要素不足，全部 <80 门槛
    for t in ["列车求生：我被当成了大佬的崽", "全班被拉进末世，我交白卷",
              "刚进末世，NPC喊我老板", "别人逃命，我把规则怪谈开成宾馆",
              "末世第一夜，门外站着我自己"]:
        assert svc.score_title(t)["score"] < 80, (t, svc.score_title(t))
    # 高品质锚点（真实在榜高热）：80 档以上，90 档须 >=3 品质要素
    for t in ["系统想害我，我选择上交国家", "全球死考：刚下刑场你让我去考试",
              "恐怖游戏：开局皮嫁骨吓哭全球！", "末世：全小区重生，我不当圣母了",
              "开局诡宅，我被乘客当成厉诡"]:
        r = svc.score_title(t)
        assert r["score"] >= 80, (t, r)
        assert len(r["quality"]) >= 3, (t, r)
    assert svc.score_title("末世：全小区重生，我不当圣母了")["score"] >= 90
    # v5 用户锚点：宿舍求生只是及格线下限（70-75），三条负锚点全部 <80，
    # 正锚点是在榜名句 90+
    assert 70 <= svc.score_title("宿舍求生：我不当圣母了")["score"] <= 75
    assert svc.score_title("系统想害我，我选择上交国家")["score"] >= 90
    for t in ["末世签字即封楼，我不当圣母了", "全县唯一入殓师，诡异都跪喊我大嫂",
              "给仙帝办完葬礼，我变回12岁"]:
        assert svc.score_title(t)["score"] < 80, (t, svc.score_title(t))
    # 品质要素封顶：0 个封顶 70、1 个封顶 79、2 个封顶 88
    assert svc.score_title("狱警给诡异定刑期")["score"] <= 70
    # 候选选优：高品质句胜出，超 15 字候选剔除不截断
    good = svc.pick_best_title(bad + ["诡异降临，全小区就我没重生",
                                      "被规则怪谈选中当祭品，我反手举报了"])
    assert good["title"] == "诡异降临，全小区就我没重生"
    assert good["score"] >= 80
    # 候选内部近重复：同骨架换词只留一条，模板句排不进前三
    many = svc.pick_best_title(["诡异降临，全小区就我没重生", "刚进规则怪谈，NPC喊我老板",
                                "全班被拉进副本，我交白卷", "被诡异选中当祭品，我举报了",
                                "别人逃命，我把末世开成宾馆", "说好苟命，我却在副本收租",
                                "什么叫我成了怪谈的BOSS？",
                                "末世囤货：我囤了亿吨物资", "末日庇护所：我囤了亿吨水"])
    titles = [c["title"] for c in many["candidates"]]
    assert not any("亿吨" in t for t in titles[:3])
    assert len(titles) == len(set(titles))
    # 与历史书名重名/近似句式剔除
    picked = svc.pick_best_title(
        ["全民求生：我有无限淡水", "诡异降临，全小区就我没重生"],
        exclude={"全民求生：我有无限淡水"})
    assert picked["title"] == "诡异降临，全小区就我没重生"


@pytest.mark.asyncio
async def test_polish_stage_rewrites_and_gates_below_80(tmp_path, monkeypatch):
    """二阶段打磨：压线候选被模型重写成高品质才保留；打磨后仍 <80 淘汰。"""
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(svc, "_today_str", lambda: "2026-12-19")
    payload = json.dumps({
        "report": {"headline": "判断", "overview": "展开", "laneTrend": "赛道",
                   "topicOpportunity": "机会", "commercialAdvice": "建议",
                   "riskNotes": "风险"},
        "hotWords": [{"word": "数值贬值", "reason": "r", "usage": "u"}],
        "inspirations": [
            {"title": "刚进末世，NPC喊我老板",
             "titleCandidates": ["刚进末世，NPC喊我老板", "全班被拉进末世，我交白卷"],
             "hook": "卖点", "coreSetting": "设定", "protagonist": "保安",
             "conflict": "冲突", "goldenFinger": "机制有代价",
             "sellingPoints": ["爽点"], "keywords": ["标签"]},
            {"title": "狱警给诡异定刑期",
             "titleCandidates": ["狱警给诡异定刑期"],
             "hook": "卖点2", "coreSetting": "设定2", "protagonist": "狱警",
             "conflict": "冲突2", "goldenFinger": "机制有代价2",
             "sellingPoints": ["爽点"], "keywords": ["标签"]},
        ]}, ensure_ascii=False)

    async def fake_llm(**kwargs):
        if "待打磨灵感" in kwargs["messages"][1]["content"]:
            return json.dumps({"inspirations": [
                {"index": 0, "polished": ["末世降临，全小区就我没重生"]},
                {"index": 1, "polished": ["狱警给诡异定刑期"]},
            ]}, ensure_ascii=False)
        return payload

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="科幻末世", data_as_of="2026-12-19", force=True)
    titles = [x["title"] for x in out["inspirations"]]
    assert titles == ["末世降临，全小区就我没重生"]  # 第二条打磨后仍 <80 被淘汰
    assert out["inspirations"][0]["titleScore"] >= 80
    assert out["inspirations"][0]["titlePolished"] is True
