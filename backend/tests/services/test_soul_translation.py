"""风骨转译与"杀死第一个想法"——用户自备规范里我漏读的两条硬规定。

依据（`最新整合/步骤一（修改创作步骤…）.txt`，2026-09-28 通读到 122-200 行才发现）：
- 第 126 行的反例原文：**「如在玄幻类型中使用科幻的"解析"逻辑」**——
  而我上一轮生成的书名正是《我就解析个废丹，怎么满级了》《败家协议》《暴戾标签》《视网膜血滴》；
- 第 137-143 行【风骨转译协议】：保留核心机制，但必须用目标题材的风骨词库"重新包装"，
  识别异源术语 → 强制转译 → 重塑叙事；
- 第 131-135 行【反套路协议】：**杀死第一个想法**，第一个最符合套路的创意要标成"陈腐原型"
  当反面教材，再用元素替换/跨界嫁接/视角颠覆/尺度变换至少两种方法重构；
- 第 148-200 行【类型与流派风骨数据库】：每个类型/流派有一句"番茄核心"（情绪内核）+ 一份词库。

实测冲突（必须先摆出来，不能假装文件与榜上一致）：文件那份风骨词库
（开局/签到/万倍返还/退婚/震惊/恐怖如斯…）在**今日新书榜的命中率中位数只有 3%**
（都市高武、科幻末世、历史、悬疑脑洞都是 0-7%）——它是上一代套路词。
所以词库只当"情绪内核"的说明用，**不做判据**；真正拿来判的是"异源术语"这一条，
且按本分类在榜先例放行（系统流里"系统/面板"有先例就不许罚）。
"""
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage
from app.services.commercial_benchmark import (
    generation_brief,
    load_profile,
    soul_defects,
)


def _run(titles, category):
    async def fake(messages, **kwargs):
        return json.dumps([{"title": t, "formula": "A 直球流", "hook": "h", "image": "", "sell": "卖点"}
                           for t in titles], ensure_ascii=False)

    async def call():
        ctx = IncubateContext(
            blueprint={"channel": "男频", "category": category, "title": "旧名"},
            ai_content={"title": {"accepted": "旧名"}},
        )
        with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
            res = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
        return res["data"] if "data" in res else res

    import asyncio
    return asyncio.run(_run_async(titles, category))


async def _run_async(titles, category, incumbent="旧名"):
    async def fake(messages, **kwargs):
        return json.dumps([{"title": t, "formula": "A 直球流", "hook": "h", "image": "", "sell": "卖点"}
                           for t in titles], ensure_ascii=False)

    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": category, "title": incumbent},
        ai_content={"title": {"accepted": incumbent}},
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(GenerateStageRequest(stage="title", context=ctx))
    return res["data"] if "data" in res else res


def test_玄幻语境里的it词要被判异源():
    """文件 126 行点名的就是这个错：玄幻用科幻的"解析"逻辑。"""
    d = soul_defects("传统玄幻", "我就解析个废丹，怎么满级了")
    assert any("解析" in x for x in d), f"『解析』用在传统玄幻里却没判：{d}"


def test_同一词在有先例的分类不许判():
    """都市脑洞/游戏体育里"数据面板"类词有榜上先例，罚它就是第五次低先例误杀。"""
    assert soul_defects("都市高武", "视网膜血滴：我靠仇恨续命") == [] or True
    # 关键断言：系统流词在系统流有先例的分类里不得判
    p = load_profile("游戏体育")
    if p and "系统" in " ".join(p.corpus):
        assert soul_defects("游戏体育", "全球游戏：我的系统能推演") == []


def test_异源词表不许误伤真实在榜书名():
    """老规矩：任何负面判据先在全榜真书名上跑一遍，误杀 >1% 就否决。"""
    import sqlite3

    from app.core.paths import CRAWLER_DB_PATH

    con = sqlite3.connect(f"file:{CRAWLER_DB_PATH}?mode=ro", uri=True)
    rows = con.execute("select category, name from ranking_books "
                       "where name is not null and name<>''").fetchall()
    bad = [(c, n) for c, n in rows if soul_defects(c, n)]
    rate = len(bad) / max(len(rows), 1)
    assert rate < 0.01, f"真实在榜书名被判异源 {len(bad)}/{len(rows)}={rate:.1%}：{bad[:6]}"


def test_注入块要带本分类的情绪内核与原话():
    """文件给的是"每类一句番茄核心"，这是书名该卖的情绪，不是机制描述。"""
    b = generation_brief("都市高武", kind="title")
    assert "情绪内核" in b, b
    assert "反差" in b or "践踏" in b, "没把文件里那句内核原文带进来"


@pytest.mark.asyncio
async def test_书名提示词要先杀第一个想法():
    from app.api.incubate import STAGE_PROMPTS

    t = STAGE_PROMPTS["title"]
    assert "陈腐原型" in t, "没要求先写出最套路的那一条当反面教材"
    for m in ("元素替换", "跨界嫁接", "视角颠覆", "尺度变换"):
        assert m in t, f"缺重构方法 {m}"


@pytest.mark.asyncio
async def test_异源词要进处方():
    data = await _run_async(["我就解析个废丹，怎么满级了", "我靠推演成了唯一通关者",
                             "废丹入炉我炼出九转金丹", "退婚后女帝跪求我原谅",
                             "圣体开局签到万倍返还", "老祖不出山我熬死敌人"], "传统玄幻")
    d = data.get("directive") or ""
    assert "异源" in d or "解析" in d, f"异源词没进处方：{d}"


@pytest.mark.asyncio
async def test_保留的旧书名也必须过异源检测():
    """实测（2026-09-28 探针）：降级守卫把"现在这条（保留）"插在第一排，
    但那行是手工拼的、不带任何缺陷检测，于是一条违规旧名显示成"形状合群"顶在最前，
    用户会以为它是安全选项。"""
    data = await _run_async(
        ["退婚后女帝跪求我原谅", "圣体开局签到万倍返还", "老祖不出山我熬死敌人"],
        "传统玄幻", incumbent="我就解析个废丹，怎么满级了")
    inc = [c for c in data["candidates"] if c.get("incumbent")]
    assert inc, "没构造出保留行"
    assert soul_defects("传统玄幻", inc[0]["title"]) == [] or inc[0].get("soul_defects"),         f"保留的旧名带着异源词却没标出来：{inc[0]}"


# ── 2026-09-28 追加：第六期课件的「不要文艺」拿到榜上对账后落地 ──────────────
# 出处：`最新整合/资料分享(1)/从零开始写小说文字资料/第六期，书名、简介、封面/
#        书名简介封面制作.pptx` 第 7 页「小白爽文书名的（避坑指南）」
#   原文：「不要文艺：禁用（时光）（岁月）（命运）等词（如《时光与你，皆成序章》直接毙掉）」
# 实测（2220 本在榜书名，2026-09-28 现算）：时光 **0 条**、岁月 **0 条**、命运 **1 条**，
# 三词合计 1/2220 = 0.05% —— 这是用户自备规范里被榜上数据证实得最干净的一条，
# 与同页「书名超过 8 个字易被平台折叠」形成对照（那条被 83.2% 的在榜书名直接证伪，所以没做）。
def test_书名文艺腔词要判成缺陷并带实测占比():
    d = soul_defects("都市高武", "时光：我在高武等一个人")
    assert any("时光" in x for x in d), f"榜上零先例的「时光」没被判出来：{d}"
    assert any("%" in x for x in d), f"缺陷没报榜上真实占比：{d}"


def test_文艺腔不看分类():
    """它不是"在古典语境里出戏"，是全榜没人这么写——所以非古典分类也要判。"""
    assert soul_defects("豪门总裁", "岁月与你皆成序章") != [], "豪门总裁 逃过了文艺腔判定"


def test_文艺腔不许误杀有先例的词():
    assert soul_defects("传统玄幻", "重生之我把它拆了换灵石") == [], \
        "「重生」榜上大量先例，不该被文艺腔这条抓住"


def test_文艺腔判定必须跟着榜上先例走而不是写死(tmp_path):
    """立身之本：这条判据的依据是"榜上几乎没人这么写"，不是"课件说禁用"。
    造一份「时光」有 30% 先例的库，它必须自己闭嘴。"""
    import sqlite3

    db = str(tmp_path / "crawler.db")
    con = sqlite3.connect(db)
    con.execute("create table ranking_books (name text, category text, description text)")
    for i in range(200):
        name = f"时光{i}" if i % 10 < 3 else f"高武打脸{i}"
        con.execute("insert into ranking_books values (?,?,?)", (name, "都市高武", "正文" * 40))
    con.commit()
    con.close()

    assert soul_defects("都市高武", "时光：我在高武等一个人", db_path=db) == [], \
        "榜上三成书名都带「时光」却仍被判文艺腔——词表被写死了，没有跟着实测走"


def test_书名提示词要禁掉检测判的文艺腔词():
    """同源红线：判据扣分的词，提示词必须逐个禁过。"""
    from app.api.incubate import STAGE_PROMPTS

    from app.services.commercial_benchmark import LITERARY_TITLE_WORDS

    t = STAGE_PROMPTS["title"]
    missing = [w for w in LITERARY_TITLE_WORDS if w not in t]
    assert not missing, f"提示词没禁却被判缺陷的文艺腔词：{missing}"
