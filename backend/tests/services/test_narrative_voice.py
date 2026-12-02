"""简介不许写成「介绍这本书」——榜上 2219 条真简介几乎没人用讲述腔词。

起因（2026-09-28，用户「你给我好好看看这个文件夹中关于书名和简介是怎么写的内容」后，
把 `最新整合/0/2.【灵感熔炉与概念炼金协议】.txt` 的【语言纯净度铁律】第 1 条
「去说明化：绝对禁止『故事讲述了…』『本书主角…』」和 `步骤一` 的规则 C3
「严禁在书名、简介中使用元词汇」拿到 2219 条在榜简介正文上实测）：

- 说明文说法：故事讲述了 / 本书讲述 / 本书主角 / 小说讲述 / 剧情走向 = **0/2219**；
- 编辑元词汇：爽点 0.05%、伏笔 0.09%、大纲 0.05%、卡文 0.05%、毒点 0.09%、
  钩子 0.05%、期待感 0.00%、铺垫 0.18%、支线 0.14%；
- 而有先例的词不能禁：系统 21.3%、金手指 4.6%、主角 5.2%、人设 1.5%、主线 0.7%、
  世界观 0.59%、节奏 0.95%（这些是本分类的正常说法，罚它们就是第四次判罚低先例）；
- 中英混排：榜上正文里出现过的 ≥5 位字母词共 45 个（galgame、debuff、faker…），
  而我们的成品里有一句「书架竟自动 rearranged 成通往禁闭区的通道」——
  rearranged 不在这 45 个词里，是模型把英文词漏进了正文，必须点名。

所以这条**不进结构分**（结构分是"像不像本分类"，这里是"有没有把读者当外行的病句"），
做成缺陷：写进 defects、扣掉「进推荐」资格，并把词表同时放进提示词。
"""
import pytest

from app.services.commercial_benchmark import (
    NARRATIVE_VOICE,
    intro_defects,
    load_profile,
)

# 本轮实测成品（ip_mugtpymt / ip_mugts5v4 / ip_mugto0hp 的已采纳简介节选）
DRAFT_WITH_META_WORDS = (
    "【炼丹+逆袭+系统+爆炸+升级流】 主角林炎刚炸毁丹炉，被宗门逐出师门。 "
    "凭此底牌，他连炼三品聚气丹，震惊外门弟子。 保证每日爆更，炼丹爽点不断。"
)
DRAFT_WITH_PROMISE_WORDS = (
    "【男频+都市脑洞+快递员逆袭+系统+富豪拜师】 林凡被裁员欠债，绝境中激活快递逆袭系统。 "
    "保证每日更新，不烂尾，爽点层出不穷。"
)
DRAFT_WITH_ENGLISH_RESIDUE = (
    "【无系统】＋【普通人开局】+【书中自见】 退休图书管理员李明整理旧籍时，"
    "书页随即亮起金光，书架竟自动 rearranged 成通往禁闭区的通道。"
)
DRAFT_BOARD_STYLE = (
    "【无系统+无敌+爽文+无女主+玄幻】 陈观楼获得长生法，却发现这个世界根本没有灵气。 "
    "他只好把《养气术》练到第九层，一拳打穿了县衙的门。“阁下的拳头，有点硬。”"
)


def _words(text):
    return [d.split("：")[1].split("（")[0].strip() for d in intro_defects(text)]


def test_讲述腔词表里的词在榜上必须真的接近零():
    """词表的立身之本：任何词只要在榜上简介正文里有像样的先例，就必须从禁词表里放出去。"""
    import sqlite3

    from app.core.paths import CRAWLER_DB_PATH

    con = sqlite3.connect(f"file:{CRAWLER_DB_PATH}?mode=ro", uri=True)
    rows = con.execute(
        "select description from ranking_books where description is not null"
    ).fetchall()
    import re

    bodies = [re.sub(r"【[^】]*】", "", r[0]) for r in rows if len(r[0] or "") > 20]
    n = len(bodies)
    assert n > 2000, f"样本太少，这条测试没有说服力（n={n}）"
    for w in NARRATIVE_VOICE:
        hits = sum(1 for x in bodies if w in x)
        assert hits / n < 0.006, f"「{w}」榜上有 {hits}/{n} = {hits/n:.2%} 先例，不许再当禁词"


def test_有先例的词不许被误判():
    """上一版差点把「世界观/节奏/人设/金手指/主角/系统」一起塞进禁词表——
    它们在榜上有 0.59%~21.3% 的先例，罚它们就是第四次犯"低先例当缺陷"。"""
    for w in ("世界观", "节奏", "人设", "金手指", "主角", "系统", "主线", "后期"):
        text = f"【玄幻+系统】 这本书里的主角有自己的世界观与节奏，金手指只是支线之一，{w}很重要。"
        flagged = [d for d in intro_defects(text) if w in d]
        assert not flagged, f"「{w}」有榜上先例却被判成缺陷：{flagged}"


def test_编辑元词汇要被点名():
    hits = intro_defects(DRAFT_WITH_META_WORDS)
    assert any("爽点" in d for d in hits), f"「炼丹爽点不断」这种编辑话术竟然过了：{hits}"
    hits2 = intro_defects(DRAFT_WITH_PROMISE_WORDS)
    assert any("爽点" in d for d in hits2), f"「爽点层出不穷」竟然过了：{hits2}"


def test_缺陷明细要报出榜上的真实占比():
    """用户红线：判据必须把"扣在哪、榜上多少"写到脸上，不能只丢一个词。"""
    d = intro_defects(DRAFT_WITH_META_WORDS)
    assert d, "没判出来"
    assert "%" in d[0], f"没报真实占比：{d[0]}"


def test_英文残留要判出来而榜上用过的英文词不许判():
    hits = intro_defects(DRAFT_WITH_ENGLISH_RESIDUE)
    assert any("rearranged" in d for d in hits), f"英文漏进正文却没判：{hits}"
    # 白名单必须从**本次语料**现取：原来写死 ("galgame","debuff","faker")，
    # 而 2026-10-25 入库快照里 debuff 出现 0 次（galgame 1 次、faker 2 次）——
    # 榜单换血后写死的样本会变成"这个词榜上没人用过"，测试前提就失效了（T-080 实测）。
    # 所以先钉住白名单非空，再对白名单里真实存在的词逐个验证不误判。
    from app.services.commercial_benchmark import _board_english_terms

    terms = _board_english_terms()
    assert terms, "本次语料里没有任何英文词，这条测试没有意义"
    samples = [w for w in ("galgame", "faker") if w in terms]
    assert samples, f"语料里连 galgame/faker 都没有了，白名单口径要重新核对：{sorted(terms)[:10]}"
    for w in samples:
        text = f"【都市】 他穿越到了{w}的世界里，代价是每晚都要重新结算。"
        assert not any(w in d for d in intro_defects(text)), f"「{w}」榜上有先例，不许判"
    # 反证：白名单外的词必须照判，别把"不误杀"做成"什么都不判"
    outside = "zzzresidue"
    assert outside not in terms
    assert any("英文残留" in d for d in intro_defects(f"【都市】 他被 {outside} 系统选中了。"))


def test_说明文开头要判出来():
    hits = intro_defects("故事讲述了林默在末世里开便利店，然后一步步变强的过程。")
    assert any("故事讲述" in d for d in hits), hits


def test_榜上真实简介的误判率必须接近零():
    """全库真简介当负例：判出来说明词表有毒。"""
    import sqlite3

    from app.core.paths import CRAWLER_DB_PATH

    con = sqlite3.connect(f"file:{CRAWLER_DB_PATH}?mode=ro", uri=True)
    rows = con.execute(
        "select category, description from ranking_books "
        "where description is not null and length(description) > 60"
    ).fetchall()
    bad = [(c, d[:24]) for c, d in rows if intro_defects(d)]
    rate = len(bad) / max(len(rows), 1)
    assert rate < 0.03, f"真实在榜简介被判缺陷 {len(bad)}/{len(rows)} = {rate:.1%}：{bad[:5]}"


def test_榜上样式的正常简介不该有缺陷():
    assert intro_defects(DRAFT_BOARD_STYLE) == [], intro_defects(DRAFT_BOARD_STYLE)


def test_被禁的元词汇不许反过来给结构分():
    """同源红线实测踩到的坑：读者承诺判据里有个裸字「爽」，
    于是「炼丹爽点不断」这种被禁写法反倒把这条判据勾上了——
    提示词禁的与判据奖励的是同一个词。"""
    from app.services.commercial_benchmark import score_intro

    p = load_profile("玄幻脑洞")
    assert p
    meta_only = score_intro(p, "丹炉炸了，我拿废丹炼出九转金丹",
                            "【炼丹+系统】 林炎炸毁丹炉被逐出师门，觉醒丹火系统，每炼一丹得一点真火。"
                            "这一炉丹的爽点谁都拦不住。")
    assert meta_only.hits.get("读者承诺/排雷") is not True, \
        f"「爽点」这种被禁元词汇竟然满足了读者承诺判据：{meta_only.hits}"
    real = score_intro(p, "丹炉炸了，我拿废丹炼出九转金丹",
                       "【炼丹+系统】 林炎炸毁丹炉被逐出师门，觉醒丹火系统，每炼一丹得一点真火。"
                       "本书无毒不虐，先看三章。")
    assert real.hits.get("读者承诺/排雷") is True, "榜上真承诺话术被判不过，词表改坏了"


def test_已存内容的商业诊断要零成本列出病句():
    """第 8 步「完成孵化」前的商业诊断读的是已存文本，不是新生成——
    病句只有在这条路上能看见，才算"写到脸上"，也不用为了看一眼再烧一次付费调用。"""
    from app.api.thesis import _benchmark_diagnose

    req = _diagnose_req("丹炉炸了，我拿废丹炼出九转金丹",
                        "【炼丹+系统】 林炎炸毁丹炉被逐出师门。凭此底牌连炼三品聚气丹。保证每日爆更，炼丹爽点不断。")
    out = _benchmark_diagnose(req)
    names = [c["name"] for c in out["checks"]]
    assert any("讲述腔" in n or "病句" in n for n in names), f"诊断里没有病句这一项：{names}"
    hit = [c for c in out["checks"] if "病句" in c["name"]]
    assert hit, f"诊断里没有病句项：{[c['name'] for c in out['checks']]}"
    assert "爽点" in hit[0]["detail"], hit[0]
    assert hit[0]["status"] in ("warn", "fail"), hit[0]


def test_病句不许混进结构分评级(monkeypatch):
    """缺陷不是"形状不像本分类"，把它算进 rating 就会把整条 P 分位线推歪。
    同一份文本：把缺陷检测摘掉再诊断一次，评级与结构分必须一模一样。"""
    from app.api import thesis

    req = _diagnose_req("丹炉炸了，我拿废丹炼出九转金丹", DRAFT_WITH_META_WORDS)
    with_defects = thesis._benchmark_diagnose(req)
    monkeypatch.setattr(thesis, "intro_defects", lambda *a, **k: [])
    without = thesis._benchmark_diagnose(req)
    assert with_defects["rating"] == without["rating"], (
        with_defects["rating"], without["rating"])
    assert with_defects["benchmark"]["score"] == without["benchmark"]["score"]
    assert any("病句" in c["name"] for c in with_defects["checks"]), "缺陷项没接进诊断"
    assert not any("病句" in c["name"] for c in without["checks"]), "摘掉检测后仍留了缺陷项"


def _diagnose_req(title: str, intro: str):
    from app.api.thesis import ThesisDiagnoseRequest

    return ThesisDiagnoseRequest(title=title, intro=intro, category="玄幻脑洞", scope="intro")


# ── 2026-09-28 追加：语言纯净度铁律第 2 条「去游戏化」──────────────────────
# 出处：`最新整合/0/2.【灵感熔炉与概念炼金协议】.txt`
#   「去游戏化：在严肃/高武/末世场景下，严禁使用"收割"、"刷怪"等轻浮词汇。
#     请使用"歼灭"、"清除"、"镇压"、"抹除"」
# 实测（2220 本，书名+简介）：禁令侧 收割/刷怪 全榜只有 **13 本**，分散在 9 个分类
#   （游戏体育 3/120、都市高武 2/60、都市种田 2/60、古言脑洞 2/60…，多数分类 0 先例）；
#   替换侧 歼灭 0.0%、清除 0.3%、镇压 1.1%、抹除 0.2% —— **它给的四个替换词同样几乎无先例**。
# 所以：只采纳禁令、按本分类先例放行（游戏体育里"收割"有先例就不许罚），
#       替换表不采纳（那是把一种罕见说法换成另一种罕见说法）。
def test_游戏化词只在本分类零先例时判缺陷():
    text = "他在第七层地牢里收割了一整层的守卫，刷怪刷到了领主。"
    d = intro_defects(text, category="传统玄幻")
    assert any("收割" in x for x in d), f"本分类零先例的「收割」没判出来：{d}"
    assert any("%" in x or "先例" in x for x in d), f"没报出实测依据：{d}"

    ok = intro_defects(text, category="游戏体育")
    assert not any("收割" in x for x in ok), f"「收割」在游戏体育分类有先例却被判：{ok}"


def test_游戏化词不许判给榜上真实简介():
    """老规矩：负面判据先在全榜真简介上跑一遍，误杀 >1% 就否决。
    这条与上面那条的区别只在于**带 category**——不带分类时游戏化分支根本不跑。"""
    import sqlite3

    from app.core.paths import CRAWLER_DB_PATH

    con = sqlite3.connect(f"file:{CRAWLER_DB_PATH}?mode=ro", uri=True)
    rows = con.execute("select category, description from ranking_books "
                       "where description is not null and length(description) > 60").fetchall()
    bad = [(c, d[:24]) for c, d in rows if intro_defects(d, category=c or "")]
    rate = len(bad) / max(len(rows), 1)
    assert rate < 0.03, f"真实在榜简介被判缺陷 {len(bad)}/{len(rows)} = {rate:.1%}：{bad[:5]}"


def test_简介提示词要禁掉检测判的游戏化词():
    """同源红线；另一半口径（**不许**把「歼灭/清除/镇压/抹除」写成推荐替换）
    由上面的实测注释守着——那四个词榜上同样几乎没有先例。"""
    from app.api.incubate import STAGE_PROMPTS

    from app.services.commercial_benchmark import GAMEY_WORDS

    p = STAGE_PROMPTS["intro"]
    missing = [w for w in GAMEY_WORDS if w not in p]
    assert not missing, f"提示词没禁却被判缺陷的游戏化词：{missing}"


def test_真实调用链要把分类传进简介缺陷检测():
    """不传分类 = 这条检测静默不跑，界面却照样显示"没有病句"，是假绿。"""
    from app.api.incubate import _intro_verdict

    d = _intro_verdict("传统玄幻", "废丹入腹，我靠垃圾堆满级",
                       "【玄幻+系统】 他在第七层地牢里收割了一整层的守卫，"
                       "每一层都要重新结算一次代价，谁拦都没用。")
    assert any("收割" in x for x in (d.get("intro_defects") or [])), \
        f"走真实入口时游戏化词没被判出来（分类没传进检测？）：{d.get('intro_defects')}"
