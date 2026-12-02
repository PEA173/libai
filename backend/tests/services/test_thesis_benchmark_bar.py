# -*- coding: utf-8 -*-
"""商业诊断的判定线必须来自番茄榜实测分布，不是关键词审美表。

为什么单独锁这一组测试（2026-09-25 实测）：旧降级模板给榜上 1-11 名新书书名
平均只打 1.8/6 通过，却给走查产出的「灵气复苏：送外卖顺便修仙」打 3/6 通过——
标准是反向的；并且它把「简介含 …… / 含？」直接判成"读者期待 pass"，
主动奖励 AI 文案腔。

这里用同一套请求对象跑诊断的纯规则路径（不依赖 LLM），断言方向被纠正过来。
需要真实榜单快照（crawler.db），没有则跳过——不用编造样本冒充标准。
"""
import os

import pytest

from app.api.thesis import ThesisDiagnoseRequest, _diagnose_fallback
from app.services.commercial_benchmark import load_profile

CRAWLER_DB = os.path.join("data", "crawler.db")

OUR_TITLE = "灵气复苏：送外卖顺便修仙"
OUR_INTRO = (
    "灵气复苏第三年，江城人都在考修行证，只有陈默把证考到一半，跑去送外卖了。\n\n"
    "白天，他是穿梭在高楼与老城区之间的底层骑手；夜晚，他是那个二十年前被逐出山门、"
    "武力爆表却不敢出手的极道天才。\n\n"
    "“谁挡我送单，我就让谁明白，武力这东西，爆表以后其实很无聊。”\n\n"
    "当全城修行者都在公开场合比拼等级时，陈默的视网膜上却浮现出诡异的红色坐标"
    "——那是系统生成的“最优配送路径”。\n\n"
    "他利用外卖员的合法移动权，在监控盲区与天网警报的夹缝中，以最小动作清场。\n\n"
    "而在老城区深处，那个穿道袍的老头递来的铜盆里，水面正映出他小时候的脸……"
)
# 番茄都市高武榜真实在榜书名（crawler.db 快照）
RANK_TITLES = [
    "高武：看不起斩魄刀，流刃若火呢",
    "因为太无敌，我被重生者抢破头？",
    "开箱必出神话级，阁下如何应对？",
    "你管这叫精神病？这分明是先知！",
]


@pytest.fixture(scope="module")
def has_db():
    if not os.path.exists(CRAWLER_DB):
        pytest.skip("本机无 crawler.db 榜单快照")
    if load_profile("都市高武") is None:
        pytest.skip("crawler.db 样本不足")


def _title_req(title: str) -> ThesisDiagnoseRequest:
    return ThesisDiagnoseRequest(scope="title", title=title, category="都市高武", channel="male")


def _intro_req(title: str, intro: str) -> ThesisDiagnoseRequest:
    return ThesisDiagnoseRequest(scope="intro", title=title, intro=intro, category="都市高武")


def _rating_rank(r: str) -> int:
    return {"不合格": 0, "合格": 1, "优秀": 2}.get(r, -1)


def test_榜上真书名的评级不得低于走查产出的垃圾书名(has_db):
    ours = _rating_rank(_diagnose_fallback(_title_req(OUR_TITLE))["rating"])
    for t in RANK_TITLES:
        r = _rating_rank(_diagnose_fallback(_title_req(t))["rating"])
        assert r >= ours, f"标准仍然反向：榜上书「{t}」判 {r}，垃圾书名判 {ours}"


def test_垃圾书名必须被判不合格(has_db):
    res = _diagnose_fallback(_title_req(OUR_TITLE))
    assert res["rating"] == "不合格", res
    names = "".join(c["name"] for c in res["checks"])
    assert "套路词" in names and "第一人称" in names, res["checks"]


def test_省略号收尾不能再被判成读者期待通过(has_db):
    """旧规则里「简介含 …… 就 pass」正是本次产出被放行的原因之一。"""
    res = _diagnose_fallback(_intro_req(OUR_TITLE, OUR_INTRO))
    hit = [c for c in res["checks"] if "省略号" in c["name"]]
    assert hit, f"检查项里根本没有省略号收尾判定：{[c['name'] for c in res['checks']]}"
    assert hit[0]["status"] == "fail", hit


def test_判定依据必须给实测命中率与样本量(has_db):
    res = _diagnose_fallback(_title_req(OUR_TITLE))
    detail = " ".join(c["detail"] for c in res["checks"])
    assert "%" in detail, detail
    assert "n=" in detail, detail


def test_无基准分类不得给出合格或优秀(has_db):
    """没有该分类榜单样本时宁可说"无基准"，也不能拿默认评级冒充通过（假绿禁止）。"""
    res = _diagnose_fallback(ThesisDiagnoseRequest(scope="title", title=OUR_TITLE, category="不存在的分类xyz"))
    assert res["rating"] == "无基准", res
    assert res.get("benchmark") is None
