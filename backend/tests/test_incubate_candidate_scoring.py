"""AI 给的书名候选要各自带榜上结构分 + 撞梗/同质判定，而不是让新手凭感觉挑一个。

起因（2026-09-26 对比 7 个孵化项目与 34 个分类 2220 本榜单）：
- 判定侧（score_title/score_intro）按分类现算，但**生成**这一步只把候选铺出来：
  榜上第 6 百分位的《兵王签到：从被退婚到镇压众生》和第 100 百分位的候选长得一模一样；
- 一次给 3 条、默认取第一条（data["text"] 喂全自动流水线），等于把模型碰运气写的顺序当推荐；
- 把榜上真实书名喂给模型学形状之后，最容易写出的就是"换两个字复读"——
  《开箱必出神话级，阁下该如何应对》与在榜那本相似度 0.96，必须单独判出来。
阈值 0.38 是校准过的：2220 本真实在榜书名两两比对，超线的只有续作与跟风换皮（9.5%）。
"""
import json
from typing import List, Union
from unittest.mock import AsyncMock, patch

import pytest

from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

CATEGORY = "都市高武"

# 全部取自都市高武新书榜真实前十；BAD 是走查实测产出的那种
BEST = "因为太无敌，我被重生者抢破头？"      # 6/7，P100
GOOD = "开箱必出神话级，阁下如何应对？"        # 5/7，P84
BAD = "兵王签到：从被退婚到镇压众生"          # 2/7，P6，含本分类零先例的「签到」
CLONE = "开箱必出神话级，阁下该如何应对"       # 与 GOOD 相似度 0.96


def _cand(t: Union[str, dict]) -> dict:
    if isinstance(t, dict):
        return {"formula": "热词+身份+冲突", "hook": "钩子", "image": "", **t}
    return {"title": t, "formula": "热词+身份+冲突", "hook": "钩子", "image": ""}


def _ctx(category: str = CATEGORY, title: str = "测试书名") -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": category, "title": title},
        ai_content={"title": {"accepted": title}},
    )


async def _run_title(cands: List[Union[str, dict]], category: str = CATEGORY) -> dict:
    async def fake(messages, **kwargs):
        return json.dumps([_cand(c) for c in cands], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(
            GenerateStageRequest(stage="title", context=_ctx(category), reasoning_pilot=False)
        )
    return res["data"] if "data" in res else res


async def _run_intro(text: str, category: str = CATEGORY) -> dict:
    async def fake(messages, **kwargs):
        return json.dumps({"text": text}, ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(
            GenerateStageRequest(stage="intro", context=_ctx(category), reasoning_pilot=False)
        )
    return res["data"] if "data" in res else res


@pytest.mark.asyncio
async def test_每个候选都带榜上结构分():
    data = await _run_title([BAD, GOOD, BEST])
    cands = data["candidates"]
    assert len(cands) == 3
    for c in cands:
        assert "score" in c and "max_score" in c, f"候选没打分：{c}"
        assert c["line"] in ("recommend", "floor", "below"), c
        assert isinstance(c["percentile"], int), c
        assert "clash" in c, c


@pytest.mark.asyncio
async def test_候选按榜上结构分从高到低排():
    data = await _run_title([BAD, GOOD, BEST])
    titles = [c["title"] for c in data["candidates"]]
    assert titles == [BEST, GOOD, BAD], titles


@pytest.mark.asyncio
async def test_默认取的是分最高的候选():
    """全自动流水线与「采纳」都吃 data["text"]，不能继续吃模型给的第一条"""
    data = await _run_title([BAD, GOOD, BEST])
    assert data["text"] == BEST


@pytest.mark.asyncio
async def test_线下候选要带着缺项和处方():
    """不达标不能只报一个分：要写清缺哪件、换什么，否则用户只能再盲点一次重新生成"""
    data = await _run_title([BAD])
    # 按标题取，不按位置取：现名与这批同分或更高时，守卫会把现名摆到第一行做对照
    c = [x for x in data["candidates"] if x["title"] == BAD][0]
    assert c["missing"], "零先例套路词、第一人称等缺项一条都没点名"
    assert "签到" in json.dumps(c["missing_detail"], ensure_ascii=False), (
        "扣分却没点名本书踩中的是哪个零先例词：" + json.dumps(c["missing_detail"], ensure_ascii=False)
    )
    assert isinstance(data.get("directive"), str) and data["directive"], "整批都不达标却没给改写处方"


@pytest.mark.asyncio
async def test_简介也带结构分与缺项():
    text = (
        "【极道碾压+杀伐果断+无女主+快节奏】\n"
        "江城第一世家苏家，婚礼现场未婚妻当众撕毁婚书。林尘转身离去，"
        "绑定至高兵王系统，每天签到一次必出神话级奖励。"
        "别人苦练十年，他一次签到顶十年。先看三章，无毒不虐。" * 3
    )
    data = await _run_intro(text)
    assert data["intro_score"]["max_score"] == 7
    assert data["intro_score"]["line"] in ("recommend", "floor", "below")
    assert data["benchmark"]["category"] == CATEGORY


@pytest.mark.asyncio
async def test_没有榜单基准时不许伪造分数():
    """无基准 = 不给评级。填 0 分会被界面显示成"差得很远"，那是另一种假"""
    data = await _run_title([GOOD], category="这个分类不存在吧")
    assert not data["benchmark"]["available"], data["benchmark"]
    for c in data["candidates"]:
        assert c.get("score") is None, f"无基准却给了分：{c}"
    assert data["text"] == GOOD, "没基准也要照常产出候选，只是不排名"


@pytest.mark.asyncio
async def test_打分不额外调用模型():
    """闭环必须是 0-token：一次生成 = 一次 call_llm，打分走本地判据"""
    calls = {"n": 0}

    async def fake(messages, **kwargs):
        calls["n"] += 1
        return json.dumps([_cand(GOOD)], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(stage="title", context=_ctx()))
    assert calls["n"] == 1


# ---------- 反同质化：形状要像榜上，但不能是榜上某本的换皮 ----------

@pytest.mark.asyncio
async def test_与在榜书名撞梗的候选不许进推荐():
    """照形状写最容易写成"换两个字复读榜上某本"，必须点名撞的是哪一本"""
    data = await _run_title([GOOD, CLONE, BEST])
    by_title = {c["title"]: c for c in data["candidates"]}
    assert by_title[CLONE]["clash"]["sim"] >= 0.38, by_title[CLONE]["clash"]
    assert by_title[CLONE]["clash"]["with"] == GOOD, "没点名撞的是哪一本"
    assert by_title[CLONE]["recommended"] is False
    assert by_title[GOOD]["clash"]["sim"] < 0.38, "真实榜上书名不该被判撞梗（阈值误杀）"
    assert by_title[GOOD]["recommended"] is True
    # 换皮那条即使结构分够高也不许排到前面
    assert [c["title"] for c in data["candidates"]][0] != CLONE


@pytest.mark.asyncio
async def test_候选两两同质等于只给了一个方案():
    """3 个候选必须走不同卖点，互相像到 0.38 以上时后一条是废票（#76 的根因之一）"""
    data = await _run_title(
        ["末世：我开局拥有一艘驱逐舰", "末世：我开局拥有两艘航母"], category="科幻末世"
    )
    by_title = {c["title"]: c for c in data["candidates"]}
    assert by_title["末世：我开局拥有两艘航母"]["duplicate_of"] == "末世：我开局拥有一艘驱逐舰"
    assert by_title["末世：我开局拥有两艘航母"]["recommended"] is False


@pytest.mark.asyncio
async def test_噱头必须落成书名里真有的具体意象():
    """模型自称的钩子词要能在书名里找到，找不到就是空话——不校验等于让它随便编"""
    data = await _run_title([
        {"title": GOOD, "formula": "f", "hook": "h", "image": "神话级"},
        {"title": BEST, "formula": "f", "hook": "h", "image": "星际机甲"},
    ])
    by_title = {c["title"]: c for c in data["candidates"]}
    assert by_title[GOOD]["image_ok"] is True
    assert by_title[BEST]["image_ok"] is False, "「星际机甲」根本不在书名里却算数"


# ---------- 库内自我重复：榜上判据看不见，只有跨项目比对才看得见 ----------

# 库里模板词：不依赖本机实时数据（书名会被一次次重生成改掉），直接钉一份夹具
LIB_WITH_CLONES = [
    "星际：天崩开局我靠匹配婚姻逆袭",
    "玄幻炼丹师：开局炸炉逆袭",
    "快递员逆袭：富豪竟抢着拜我为师",
    "废柴小徒竟掌九幽灵剑",
]


@pytest.mark.asyncio
async def test_复用库里模板词的书名不许进推荐():
    """「逆袭」在科幻末世在榜只有 0.8%，却已经出现在库里 3 个书名里。
    再生成一条带它的书名，形状分再高也是自我重复。"""
    from app.api import incubate as inc

    with patch.object(inc, "_library_titles", return_value=LIB_WITH_CLONES):
        data = await _run_title(
            ["末世：我靠鉴宝逆袭全球", "星际：天崩开局我靠匹配婚姻"], category="科幻末世"
        )
    by_title = {c["title"]: c for c in data["candidates"]}
    clone = by_title["末世：我靠鉴宝逆袭全球"]
    assert clone["recommended"] is False, f"带「逆袭」却仍进推荐：{clone}"
    assert clone["library_repeats"], "没点名是哪几个词在用滥"
    assert "逆袭" in "".join(clone["library_repeats"])
    # 另一条不含模板词的照常可推荐（不许把整批一起打死）
    assert by_title["星际：天崩开局我靠匹配婚姻"]["library_repeats"] == []


@pytest.mark.asyncio
async def test_超长的候选不许被硬切成半句话还进推荐():
    """2026-09-28 实测：模型写「七天内资产归零？我反手买下整条街」16 字，
    后端 `t[:15]` 直接切掉尾字 → 界面上是一条读不通的《…我反手买下整条》，
    形状分照样 5/7 并被我采纳。切坏的书名不是"勉强能用"，是废品，必须剔除并说清。"""
    long_title = "七天内资产归零？我反手买下整条街"
    assert len(long_title) > 15
    data = await _run_title([long_title, GOOD], category="都市脑洞")
    by_title = {c["title"]: c for c in data["candidates"]}
    chopped = by_title[long_title[:15]]
    assert chopped["recommended"] is False, f"被切掉的半句话竟还能推荐：{chopped}"
    assert chopped["truncated"] is True
    assert "16 字" in chopped["truncated_detail"] or "超" in chopped["truncated_detail"], chopped
    # 同批里完整的那条必须顶上，而不是让整批变成垃圾
    assert data["text"] == GOOD


@pytest.mark.asyncio
async def test_书名一次要出十二条候选并全部判分保留():
    """2026-09-28 用户要求"无论用什么模型都必须达爆款"。实测这把形状尺分不出前十与后段
    （3.63 vs 3.67），提示词与判据都无法保证爆款——还能做的只有加大采样量再择优。
    3 条是上限就等于把命中率锁死：一次调用要 12 条，全部真实判分，一条都不许多余地丢掉。"""
    from app.api.incubate import STAGE_PROMPTS

    assert "12 个差异化书名候选" in STAGE_PROMPTS["title"], "提示词还在只要 3 条"
    titles = ["我靠%s还债，债主却排了三天队" % n for n in
              ("算盘", "扫把", "雨伞", "茶摊", "货梯", "煎饼", "鱼缸", "门锁", "粉笔", "菜篮", "台灯", "门帘")]
    assert len(titles) == 12
    data = await _run_title(titles)
    assert len(data["candidates"]) == 12, f"12 条被砍到 {len(data['candidates'])} 条"
    for c in data["candidates"]:
        assert c["score"] is not None, c


@pytest.mark.asyncio
async def test_整批超字数时处方必须点名长度而不是空转五轮():
    """2026-09-28 实测（科幻末世 ip_mugti5m6）：模型一次交回 18/20/17 字三条，
    全部被截断判废，界面显示「第 1/5 轮」并给了处方——可处方只讲疑问句、反差、意象，
    没有一个字提"你超了 15 字"。照这份处方再跑 4 轮也不会长对，等于白烧 4 次调用。"""
    long1 = "开局匹配瘫痪妻，三天后我成了银河统帅"   # 18 字
    long2 = "匹配进度0.01%，我的妻子是女元帅"      # 18 字
    assert len(long1) > 15 and len(long2) > 15
    data = await _run_title([long1, long2], category="科幻末世")
    d = data.get("directive") or ""
    assert d, "整批被截断却没有回灌处方"
    assert "18 字" in d, f"处方没报出模型真实写了几字（假数字）：{d}"
    assert "不许砍尾" in d, f"处方没给可执行的改法：{d}"


@pytest.mark.asyncio
async def test_不超长时不许误报截断():
    data = await _run_title([GOOD], category="都市脑洞")
    c = data["candidates"][0]
    assert "truncated" not in c or c["truncated"] is False, c
    assert c["recommended"] is True


@pytest.mark.asyncio
async def test_换书名不许比现在这条更差():
    """2026-09-28 我自己踩的：为消掉「竟」把《废柴小徒竟掌九幽灵剑》换成
    《七日生死，剑魂救我》，分数没跌但钩子明显更空——分一样就照换，等于越修越差。
    新批最高分**不高于**现有时，必须标出来，不许自动替换。"""
    from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

    inc = "因为太无敌，我被重生者抢破头？"  # 都市高武 6/7 P100
    captured_ctx = IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "title": inc},
        ai_content={"title": {"accepted": inc}},
    )

    async def fake(messages, **kwargs):
        return json.dumps([_cand(x) for x in ["废柴小徒竟掌九幽灵剑", "七日生死，剑魂救我"]], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(stage="title", context=captured_ctx))
    d = data["data"] if "data" in data else data
    assert d["incumbent"]["title"] == inc
    assert d["incumbent"]["score"] == 6, d["incumbent"]
    assert d["downgrade"] is True, f"新批不如现有那条却没标出来：{d['incumbent']}"
    assert "不比现在" in d["downgrade_note"] or "更差" in d["downgrade_note"], d["downgrade_note"]
    # 且不许把更差的那条当成默认写回值
    assert d["text"] != "七日生死，剑魂救我"


@pytest.mark.asyncio
async def test_首轮没有现书名时不许误报换差():
    from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

    ctx = IncubateContext(blueprint={"channel": "男频", "category": "都市高武"})

    async def fake(messages, **kwargs):
        return json.dumps([_cand(BEST)], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
    d = data["data"] if "data" in data else data
    assert d["incumbent"] is None
    assert d["downgrade"] is False
@pytest.mark.asyncio
async def test_库内重复要写进提示词而不是只事后扣分():
    """提示词禁的与检测扣分的必须同源——只事后扣分，用户看到的是莫名其妙的拒绝"""
    captured = {}

    async def fake(messages, **kwargs):
        captured["c"] = "\n".join(m["content"] for m in messages)
        return json.dumps([_cand(BEST)], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        with patch("app.api.incubate._library_titles", return_value=LIB_WITH_CLONES):
            await generate_stage(GenerateStageRequest(stage="title", context=_ctx("科幻末世")))
    assert "逆袭" in captured["c"], "库里已经用了 3 次的「逆袭」没进提示词的禁令"
    assert "自己" in captured["c"] or "已用过" in captured["c"], "没说清这是跨项目自我重复"


@pytest.mark.asyncio
async def test_重写轮要把上一版的处方端回模型():
    """不告诉模型上一批废在哪，「重新生成」就只是再赌一次同一批套话"""
    from app.api.incubate import StageRevise

    captured = {}

    async def fake(messages, **kwargs):
        captured["c"] = "\n".join(m["content"] for m in messages)
        return json.dumps([_cand(BEST)], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(
            GenerateStageRequest(
                stage="title",
                context=_ctx(),
                revise=StageRevise(directive="第一人称：改成主角自己的口吻", rejected=[BAD]),
            )
        )
    assert BAD in captured["c"], "上一版被废的书名没回给模型"
    assert "第一人称：改成主角自己的口吻" in captured["c"], "缺项处方没回给模型"


@pytest.mark.asyncio
async def test_首轮不带处方时不许出现修订段():
    captured = {}

    async def fake(messages, **kwargs):
        captured["c"] = "\n".join(m["content"] for m in messages)
        return json.dumps([_cand(BEST)], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(stage="title", context=_ctx()))
    assert "上一版" not in captured["c"]
    assert "被否" not in captured["c"]


@pytest.mark.asyncio
async def test_现名自己不进推荐时不许拿它的分数当护栏():
    """2026-09-28 玄幻脑洞实测：现名《我就解析个废丹，怎么满级了》5/7，但被异源词判「不进推荐」。
    降级守卫只比分数，于是把同批 3 条 4/7 的干净候选全挡在门外——
    软件一边说这条不该用，一边又护着它不许换，两头矛盾。
    该由用户拍"丢几项形状分换掉一条出戏的名字"，而不是被静默拦下。"""
    inc = "开局解析万法，我反手镇压全球？"  # 都市高武 7/7，但「解析」在本分类零先例
    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": CATEGORY, "title": inc},
        ai_content={"title": {"accepted": inc}},
    )

    async def fake(messages, **kwargs):
        return json.dumps([_cand(t) for t in [
            "全球高武：我解析了所有武技",  # 4/7，同样带异源词 → 不能当放行理由
            "武考落榜，S级装甲找我绑定",  # 4/7，干净
        ]], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
    d = data["data"] if "data" in data else data
    assert d["incumbent"]["score"] == 7, d["incumbent"]
    assert d["downgrade"] is False, "现名自己就不进推荐，不许再用它的分数挡住干净候选"
    assert "不进推荐" in d["downgrade_head"], d["downgrade_head"]
    assert "得你拍" in d["downgrade_note"], d["downgrade_note"]
    # 现名仍要摆在候选里，用户才看得见这个取舍
    inc_rows = [c for c in d["candidates"] if c.get("incumbent")]
    assert inc_rows and inc_rows[0]["recommended"] is False, d["candidates"]
    assert d["text"] == "武考落榜，S级装甲找我绑定", d["text"]


@pytest.mark.asyncio
async def test_现名干净时降级守卫照旧拦():
    """反向防误杀：放行不能顺手拆护栏——现名没缺陷、新批分更低，仍要标降级并保留现名。"""
    inc = "武考零分？我靠被讨厌登顶江城"  # 都市高武 6/7 P100，无病
    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": CATEGORY, "title": inc},
        ai_content={"title": {"accepted": inc}},
    )

    async def fake(messages, **kwargs):
        return json.dumps([_cand(t) for t in [
            "武考落榜，S级装甲找我绑定",  # 4/7
            "一拳打爆武考场，全网跪了",
        ]], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
    d = data["data"] if "data" in data else data
    assert d["downgrade"] is True, f"现名干净、新批更低却没拦住：{d['incumbent']}"
    assert "不比现在" in d["downgrade_note"], d["downgrade_note"]
    assert d["text"] == inc, d["text"]


@pytest.mark.asyncio
async def test_平局不算更好也不许静默换成新那条():
    """代码注释一直写着「分数一样也算没变好，不许静默替换」，实现却用的严格小于——
    实测（2026-09-28 都市高武 ip_muh67zri_8rnftc）：现名《武考零分？我靠被讨厌登顶江城》6/7，
    新批顶到《武考零分？我靠全网唾弃登顶榜首》也是 6/7，尾巴更空泛，却被当成默认写回值。
    注释与实现必须一致：不高于现名就不许换。"""
    from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

    inc = "武考零分？我靠被讨厌登顶江城"  # 都市高武 6/7 P100
    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": CATEGORY, "title": inc},
        ai_content={"title": {"accepted": inc}},
    )

    async def fake(messages, **kwargs):
        return json.dumps([_cand("武考零分？我靠全网唾弃登顶榜首")], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
    d = data["data"] if "data" in data else data
    assert d["incumbent"]["score"] == 6, d["incumbent"]
    assert d["downgrade"] is True, f"新批与现名同分却当成可以换：{d}"
    assert d["text"] == inc, d["text"]
    assert any(c.get("incumbent") for c in d["candidates"]), "现名行没被摆进候选，用户看不到对照"
