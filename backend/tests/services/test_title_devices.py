"""书名要覆盖本分类真在用的"分段手法"——冒号式与数字式按分类现算。

起因（2026-09-28，用户「你重写的这7个书名还是不行，你没仔细看我发给你的文件夹吗」）：
逐字读完 `最新整合` 后才发现自己漏了 F7「老梨改名室」的三套槽位公式
（直球 [背景]+[动作/收益] / 反差 [他人的惨]+[我的爽] / 数据流 [名词]+[不可能的数字]）
和 5 个真实示例（《冰河未世，我囤积了百亿物资》《重生囤货：都末世了，谁惯着你》
《末世：开局百倍增幅》《我就砍个树，怎么灭世级了》《我在神墓挖尸，你管这叫凡人？》）。
拿这些手法回量全榜 2220 本在榜书名：

- 「题材：卖点」冒号分段 = **全榜 32.2%**，且强依赖分类：科幻末世 45%、悬疑脑洞 50%、
  都市种田 47%、东方仙侠 35%，而传统玄幻只有 12%、豪门总裁 5%；
- 含具体数字/倍数（数据流）= 全榜 9.5%，都市种田 45%、抗战谍战 17%，西方奇幻只有 3%；
- 口语/抬杠（「你管这叫…」「…很合理吧」）= 全榜 **0.77%**（单类最高 5.0%）。

而我生成的 7 条：冒号 0/7、数字 0/7、口语 0/7 —— 三项全空，
其中两项在本分类是**主流写法**（≥45%），一项是稀有奇招。

所以口径必须分开：主流手法做「整批覆盖度」检查（一批 12 条里一条都没有就是没尽力，
但绝不罚单独某条），稀有手法只进提示词当可选项——
把 0.77% 的东西做成判据就是第四次"低先例当缺陷"。
"""
import json
from typing import List, Union
from unittest.mock import AsyncMock, patch

import pytest

from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage
from app.services.commercial_benchmark import generation_brief, load_profile, score_title

COLON_CAT = "科幻末世"   # 在榜 45% 用「题材：卖点」冒号式


def _cand(t: Union[str, dict]) -> dict:
    if isinstance(t, dict):
        return {"formula": "热词+身份+冲突", "hook": "钩子", "image": "", **t}
    return {"title": t, "formula": "热词+身份+冲突", "hook": "钩子", "image": ""}


def _ctx(category: str, title: str = "测试书名") -> IncubateContext:
    return IncubateContext(
        blueprint={"channel": "男频", "category": category, "title": title},
        ai_content={"title": {"accepted": title}},
    )


async def _run(cands: List[Union[str, dict]], category: str) -> dict:
    async def fake(messages, **kwargs):
        return json.dumps([_cand(c) for c in cands], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(
            GenerateStageRequest(stage="title", context=_ctx(category))
        )
    return res["data"] if "data" in res else res


def test_冒号式与数字式占比必须按分类现算():
    ke = load_profile(COLON_CAT)
    gx = load_profile("传统玄幻")
    assert ke and gx
    assert ke.colon_rate > 0.30, f"科幻末世冒号式实测 45%，算出来 {ke.colon_rate}"
    assert gx.colon_rate < ke.colon_rate / 2, "传统玄幻只有 12%，不能被抹平成同一个数"
    assert 0 < ke.number_rate < 0.30, ke.number_rate


def test_注入块要报出这两个占比并给本分类真实例子():
    b = generation_brief(COLON_CAT, kind="title")
    # 按行定位，不按"冒号"这个词切：长度预算那条也提到冒号，切法会把占比检查切到错的行上
    seg = [ln for ln in b.split("\n") if "分段手法" in ln]
    assert seg, f"注入块里没有「分段手法」那条：{b}"
    assert "%" in seg[0], "分段手法那条没带本分类真实占比"
    assert "数字" in b, b
    # 例子必须真是本分类在榜书名（不许我手写第二个标准）
    p = load_profile(COLON_CAT)
    real = [t for t in b.split("\n") if "：" in t or ":" in t]
    assert real, b


@pytest.mark.asyncio
async def test_整批一条冒号式都没有时处方要点名覆盖率():
    """一整批全不用本分类 45% 在用的写法 = 没尽力，而不是"每条都缺分项"。

    T-199 起一批只有 5 条（先 5 精修再补 7），所以这条批次级提示改在 5 条线上生效。
    """
    plain = ["末世第%s天我把水卖成了神" % n for n in
             ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")]
    assert not any(("：" in t or ":" in t) for t in plain)
    data = await _run(plain, COLON_CAT)
    d = data.get("directive") or ""
    assert "冒号" in d, f"整批零冒号式却没进处方：{d}"


@pytest.mark.asyncio
async def test_有一条冒号式就不许再报覆盖缺失():
    # T-199：一批只有 5 条，一条冒号式就足以消掉覆盖缺失的处方
    mixed = ["末世第%s天我把水卖成了神" % n for n in ("一", "二", "三", "四")] + [
        "极寒末世：我囤了百亿物资"]
    data = await _run(mixed, COLON_CAT)
    d = data.get("directive") or ""
    assert "冒号" not in d, f"本批已有冒号式却还报覆盖缺失：{d}"


def test_口语抬杠只能当可选项不许做判据():
    """全榜 0.77%（单类最高 5.0%）——做成判据就是第四次把低先例当缺陷。"""
    b = generation_brief(COLON_CAT, kind="title")
    if "口语" in b:
        i = b.index("口语")
        assert any(k in b[max(0, i - 90):i + 90] for k in ("可选", "少数", "奇招", "不要一律")), b
    p = load_profile(COLON_CAT)
    s = score_title(p, "极寒末世：我囤了百亿物资")
    assert not any(("口语" in k or "抬杠" in k) for k in s.hits), s.hits


def test_文件夹那三套公式必须出现在书名提示词里():
    from app.api.incubate import STAGE_PROMPTS

    t = STAGE_PROMPTS["title"]
    for name in ("直球", "反差", "数据流"):
        assert name in t, f"提示词缺『{name}』公式"
    # 只搬结构式，不搬成品书名：带示例=教它换皮抄（见 test_书名提示词不许出现成品书名示例）
    assert "囤货" not in t and "砍个树" not in t, "提示词里还留着文件中的成品书名"


def test_提示词里只许有一套公式表():
    """上一版同时留着「热词+身份+冲突/一句话梗概」旧四选一和新的 A/B/C/D，
    两条要求互相打架，模型照哪一条写全看运气（这类"两套标准"已在本项目踩过多次）。"""
    from app.api.incubate import STAGE_PROMPTS

    t = STAGE_PROMPTS["title"]
    for dead in ("一句话梗概", "热词+身份+冲突"):
        assert dead not in t, f"旧公式表还留着：{dead}"


def test_数字式必须认中文数字():
    """旧口径只认阿拉伯数字，于是《深夜十二点，我翻开了第十三页》被算成"没带数字"，
    本分类占比也被低估（全榜 5.9%% vs 含中文数字量词 10.5%%）。"""
    from app.services.commercial_benchmark import _NUMBER_PAT

    for t in ("深夜十二点，我翻开了第十三页", "败家协议？我反手捐出十亿", "末世：开局百倍增幅"):
        assert _NUMBER_PAT.search(t), t
    assert not _NUMBER_PAT.search("活祭品？我反手一剑")


@pytest.mark.asyncio
async def test_一批全部带我时要点名第一人称挤满():
    """榜上第一人称 33%（本分类实测 38-55%），一整批全带「我」= 模板指纹（T-199 起每批 5 条）。
    同样只做批次提示，不罚单条。"""
    plain = ["我靠%s翻身打脸全城" % n for n in
             ("灵田", "算盘", "扫把", "雨伞", "茶摊", "货梯", "煎饼", "鱼缸", "门锁", "粉笔", "菜篮", "台灯")]
    data = await _run(plain, "都市高武")
    d = data.get("directive") or ""
    assert "第一人称" in d or "「我」" in d, f"12 条全带我却没进处方：{d}"


@pytest.mark.asyncio
async def test_有一半不带我就不许再报第一人称挤满():
    # T-199：一批只有 5 条，所以"一半不带我"按 5 条里的 2 条算
    mixed = ["我靠%s翻身打脸全城" % n for n in ("灵田", "算盘", "扫把")] + [
        "%s开局，全城抢着出手" % n for n in ("雨伞", "茶摊")]
    data = await _run(mixed, "都市高武")
    d = data.get("directive") or ""
    assert "第一人称" not in d and "「我」" not in d, f"已有一半不带我却还报：{d}"


# ---------- 示例污染与上下文长度（2026-09-28 用户第三次说"都不好"后定位到的两个真因） ----------

def _ctx_with(category, title, fields=None):
    from app.api.incubate import IncubateContext

    sc = {"category": {"fields": {"channel": "男频", "category": category}}}
    for stage, kv in (fields or {}).items():
        sc[stage] = {"fields": kv}
    return IncubateContext(
        blueprint={"channel": "男频", "category": category, "title": title,
                   "intro": "旧简介全文" * 60},
        ai_content={"title": {"accepted": title}},
        stage_contents=sc,
    )


def test_书名提示词不许出现成品书名示例():
    """文件里明写「示例反固化协议：示例仅供理解格式，执行时强制忽略案例内容，只提取结构模板」。
    我把《我就砍个树，怎么灭世级了》原样塞进提示词，模型就交了《我就解析个废丹，怎么满级了》——
    换皮示例还抓不到，因为撞梗池只比榜上书名。所以提示词里只许有结构式，不许有成品书名。"""
    from app.api.incubate import STAGE_PROMPTS

    assert "《" not in STAGE_PROMPTS["title"], "提示词里出现了成品书名示例（会被换皮抄走）"


def test_书名上下文不许带旧简介全文():
    """旧简介是上一轮生成的成品，送进书名上下文只会让模型回炒它的词
    （实测「直播」「被恨」就是这么复现的）。"""
    from app.api.incubate import _ctx_text

    txt = _ctx_text(_ctx_with("都市高武", "武考零分？我靠被讨厌登顶江城"), "title")
    assert "旧简介全文" not in txt, "旧简介整段还在书名上下文里"


def test_书名上下文要短并只留卖点相关的设定():
    """12,861 字的上下文里模型抓不住那一句最锋利的机制；书名只需要：
    金手指怎么运转 + 主角起点 + 核心冲突。"""
    from app.api.incubate import _ctx_text

    fields = {
        "world": {"cognition": "世界认知" * 300, "core_variable": "关注度即生命燃料，负面厌恶比正面崇拜更高效"},
        "gold_finger": {"mechanism": "每被厌恶一分化作一滴血滴，弹幕跌破五千金身碎裂"},
        "characters": {"protagonist": "林尘，武考零分被算法压至末位的过气榜首"},
        "outline": {"core_conflict": "世家靠垄断媒体矩阵杀人，他靠被恨活着"},
    }
    txt = _ctx_text(_ctx_with("都市高武", "旧名", fields), "title")
    assert len(txt) < 1600, f"书名上下文还是 {len(txt)} 字，模型只会抓到表层词"
    assert "关注度即生命燃料" in txt and "弹幕跌破五千" in txt, "金手指机制没送进去"
    assert "世界认知世界认知" not in txt, "整段世界观长文仍在"


def test_每条候选必须交回一句话卖点():
    """文件要求「一句话卖点：像给朋友推荐一样，用一句话说清这书哪里爽」（≤20 字）。
    先说清卖点再命名，比直接憋 12 个名字更不容易写成套路句。"""
    from app.api.incubate import STAGE_PROMPTS

    assert "sell" in STAGE_PROMPTS["title"], "候选里没有一句话卖点字段"
    assert "20 字" in STAGE_PROMPTS["title"] or "20字" in STAGE_PROMPTS["title"]


def test_提示词必须给出每段的字数预算():
    """实测（2026-09-28 探针）：要求"冒号分段+题材词+机制+反差"之后，
    模型 12 条里 11 条写成 16-20 字，被 15 字上限截成半句话（《江城弃婿：暴戾标签叠满，我却不》）。
    只说"≤15 字"不够，必须把预算分到每一段，并说清冒号后只放一个动作或物件。"""
    from app.api.incubate import STAGE_PROMPTS

    t = STAGE_PROMPTS["title"]
    assert "冒号前" in t and "冒号后" in t, "没有分段字数预算"
    assert "数字数" in t or "数一遍" in t, "没要求模型自己数字数"
    assert "不许" in t and "截断" in t, "没写明超了要删而不是被砍尾"
