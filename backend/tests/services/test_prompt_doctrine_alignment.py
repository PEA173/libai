"""书名/简介的写法要求必须与检测同源，数字必须现场算。

依据（2026-09-28，用户让我「好好看看 `最新整合` 文件夹里关于书名和简介是怎么写的内容」后，
逐条读到并拿到全榜真数据上对账）：

- `步骤一（修改创作步骤…）.txt` 规则 BT1-BT5：书名 ≤15 字、卖点前置、禁小众梗、
  四大路径（市场对标/卖点直击/大众题材/人设驱动）；
- 同文件 BS1-BS4：简介四段式（起点定格→钩子投喂→主线预演→结局展望）+ 与书名、开篇三页一致；
- 同文件「反向营销/巨魔式导读」：`本书又名：`／`注：` 只给反套路乐子文；
- `0/2.【灵感熔炉与概念炼金协议】.txt`：`{极端身份/动作} + {离谱结果/反差现状}`、
  四种简介模板、【语言纯净度铁律】第 1 条「绝对禁止『故事讲述了…』『本书主角…』」；
- `系统性网文拆书分析框架提示词.txt`：书名/简介/开篇「三位一体」一致性诊断。

对账结果（2220 本在榜书名 / 2171 条在榜简介正文）：
四段式与「暴力直给」站得住；`本书又名` 只有 2.1%、以引号开篇只有 1.8%、
`【a】+【b】+` 加号串只有 3.2% —— 这几条是**写法可选项**，不能写成硬性要求，
更不能做判据（否则就是第四次把低先例当缺陷）。所以本文件同时守两条：
数字不许写死、提示词禁的词表必须与 `intro_defects` 用的是同一份。
"""
import gzip
import json
import sqlite3
from pathlib import Path

import pytest

from app.api.incubate import STAGE_PROMPTS, _intro_verdict
from app.services.commercial_benchmark import (
    NARRATIVE_VOICE,
    corpus_evidence,
    generation_brief,
)

# 榜单语料快照：真库 ranking_books 的原样导出（2210 本 / 34 分类，逐字未改，含书名与简介正文）。
# 为什么不直接读 backend/data/crawler.db：它是活的爬取产物（.gitignore *.db），
# conftest 又把 CRAWLER_DB_PATH 指到 per-session 临时目录（正确隔离），于是那里没有榜单语料——
# corpus_evidence() 恒 0、load_profile() 恒 None，本模块 9 条断言曾因此全变假红。
# 快照随测试版本化后，任何 pytest 环境（任意 tmp、任意 cwd、并行会话）都有同一份真数据可算。
#
# 重新生成（真库更新后想刷新快照时手动跑一次，不要放进测试）：
#   python -c "import gzip,json,sqlite3,pathlib; C=['book_id','rank','rank_type','name','category','words','description','updated_at']; \
#   con=sqlite3.connect('file:data/crawler.db?mode=ro',uri=True); \
#   rows=[list(r) for r in con.execute('select '+','.join(C)+' from ranking_books order by id')]; \
#   pathlib.Path('tests/fixtures/crawler_board_snapshot.json.gz').write_bytes( \
#       gzip.compress(json.dumps({'columns':C,'rows':rows},ensure_ascii=False,separators=(',',':')).encode(),9))"
SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "crawler_board_snapshot.json.gz"
SNAPSHOT_COLUMNS = ("book_id", "rank", "rank_type", "name", "category", "words", "description", "updated_at")

_BENCHMARK_CACHES = (
    "_EVIDENCE_CACHE",
    "_BOARD_INTRO_CACHE",
    "_BOARD_TITLE_CACHE",
    "_BOARD_EN_CACHE",
    "_VOICE_RATE_CACHE",
    "_TITLE_RATE_CACHE",
)


def _reset_benchmark_caches(sample_n: int = 0) -> None:
    from app.services import commercial_benchmark as cb

    for name in _BENCHMARK_CACHES:
        getattr(cb, name).clear()
    cb._VOICE_SAMPLE_N[0] = sample_n


@pytest.fixture(scope="module", autouse=True)
def board_db(tmp_path_factory):
    """把真榜快照装成隔离的 crawler.db，并让商业基准层按它现场算。

    整个模块都要语料：load_profile/generation_brief 没有 ranking_books 就返回 None，
    判定侧的讲述腔/英文白名单也拿不到先例。这里只装快照，不改任何断言口径。
    """
    from app.core import paths

    assert SNAPSHOT.is_file(), f"缺榜单语料快照：{SNAPSHOT}"
    with gzip.open(SNAPSHOT, "rt", encoding="utf-8") as f:
        snapshot = json.load(f)
    columns = snapshot["columns"]
    assert tuple(columns) == SNAPSHOT_COLUMNS, f"快照列变了：{columns}"

    db_path = tmp_path_factory.mktemp("board_corpus") / "crawler.db"
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "create table ranking_books (%s)" % ", ".join(f'"{c}"' for c in columns))
        con.executemany(
            "insert into ranking_books values (%s)" % ",".join("?" * len(columns)),
            snapshot["rows"])
        con.commit()
    finally:
        con.close()

    saved_path = paths.CRAWLER_DB_PATH
    from app.services import commercial_benchmark as cb

    saved_sample_n = cb._VOICE_SAMPLE_N[0]
    paths.CRAWLER_DB_PATH = db_path
    _reset_benchmark_caches(0)
    try:
        yield db_path
    finally:
        paths.CRAWLER_DB_PATH = saved_path
        _reset_benchmark_caches(saved_sample_n)


@pytest.fixture(scope="module")
def ev(board_db):
    """全榜证据必须从 board_db 现场算——模块 import 时就取会把临时目录的空库固化下来。"""
    return corpus_evidence(str(board_db))


def test_全榜证据数字必须现场算且不许漂出可信区间(ev):
    """词表一改就会在这里被抓住：宣告词若扩到误伤大片书名，比例会顶穿阈值。"""
    assert ev["sample_titles"] > 2000 and ev["sample_intros"] > 2000, ev
    assert 0.0 < ev["declaration_rate"] < 0.08, f"境界宣告词占比异常：{ev}"
    assert ev["voice_max_rate"] < 0.006, f"讲述腔词表里出现了有先例的词：{ev}"
    assert ev["tag_plus_rate"] < 0.08, f"加号标签串本就不是主流：{ev}"


def test_书名提示词要按本分类报出宣告词占比():
    b = generation_brief("都市高武", kind="title")
    assert "宣告" in b, b
    assert "%" in b.split("宣告")[1][:60], "宣告词那条没带上现场算的占比"


def test_书名提示词的尾巴要写现状不写境界():
    p = STAGE_PROMPTS["title"]
    assert "还没解决的事" in p, "公式尾巴还停在『结果/爽点』，模型只会写宣告"
    for w in ("登顶", "无敌", "最强", "称王"):
        assert w in p, f"禁境界宣告却没点名「{w}」"
    assert "结果/爽点" not in p, "旧公式还在，两条尾巴要求互相打架"


def test_书名提示词要禁小众黑话并给出真实占比():
    p = STAGE_PROMPTS["title"]
    assert "小众梗" in p or "黑话" in p, p


def test_简介提示词要写四段式而不是三段式():
    p = STAGE_PROMPTS["intro"]
    for act in ("起点定格", "钩子投喂", "主线预演", "结局展望"):
        assert act in p, f"四段式缺『{act}』"
    assert "三段式" not in p, "还留着旧的三段式表述"


def test_简介提示词要把讲述腔词表整条列出来():
    """同源红线：检测扣的词，提示词必须逐个禁过；漏一个就是"模型不知道、判却判它"。"""
    p = STAGE_PROMPTS["intro"]
    missing = [w for w in NARRATIVE_VOICE if w not in p]
    assert not missing, f"提示词没禁却被判缺陷的词：{missing}"


def test_简介提示词要禁英文残留并说明白名单口径():
    p = STAGE_PROMPTS["intro"]
    assert "英文" in p, "rearranged 这类漏词没有对应的禁令"


def test_简介长度不许写死五百字():
    """灵感熔炉那份提示词要求「严格 500 字」，而榜上 P50=298、P90=492——
    数字必须回到本分类分位，由 generation_brief 现场注入。"""
    p = STAGE_PROMPTS["intro"]
    assert "500 字" not in p, p
    assert "P25-P75" in p or "字数分位" in p, "没指向下方注入的本分类分位"


def test_本书又名只能当可选项不能当要求():
    p = STAGE_PROMPTS["intro"]
    if "又名" in p:
        i = p.index("又名")
        assert any(k in p[max(0, i - 120):i + 120] for k in ("可", "选", "不要一律", "少数")), \
            "「本书又名」榜上只有 2.1%，写成硬性要求就是造 AI 腔"


def test_简介缺陷要进结论并进下一轮处方():
    d = _intro_verdict("都市高武", "丹炉炸了，我拿废丹炼出九转金丹",
                       "【炼丹+系统】 林炎炸毁丹炉被逐出师门。保证每日爆更，炼丹爽点不断。")
    defects = d.get("intro_defects") or []
    assert any("爽点" in x for x in defects), f"讲述腔没进结论：{d.keys()}"
    assert "爽点" in (d.get("directive") or ""), f"缺陷没写进下一轮处方：{d.get('directive')}"


@pytest.mark.parametrize("category", ["都市高武", "科幻末世", "豪门总裁", "快穿"])
def test_四个分类的提示词数字都算得出来(category):
    for kind in ("title", "intro"):
        b = generation_brief(category, kind=kind)
        assert b and "榜上" in b, f"{category}/{kind} 没有注入形状"


def test_长度预算必须能落进本分类长度带():
    """提示词给的每段字数预算，两段相加必须够得着判据认的长度带，且不许顶破 15 字硬上限。

    实测两头的坑（2026-09-28）：
    - 科幻末世 ip_mugti5m6_cmr75p：预算写死「冒号前 2-5 字 + 冒号后 8-10 字」，模型照做得到 10-15 字，
      而本分类长度带下限是 12 字——一批 11 条里 8 条只因这一项各丢 1 分；
    - 我把它改成「冒号后必须写满 11-13 字」之后，悬疑脑洞 ip_mugto0hp_k7b86s 一批 12 条里
      **8 条写成 16-20 字被 15 字上限截成半句话**——把尾巴放长却不封顶，等于制造新的整批判废。
    """
    import re

    from app.services.commercial_benchmark import SOUL_CORE, load_profile

    checked = 0
    for cat in SOUL_CORE:
        p = load_profile(cat)
        if p is None:
            continue
        checked += 1
        brief = generation_brief(cat, kind="title")
        m = re.search(r"冒号后的动作/物件写满 (\d+)-(\d+) 字", brief)
        assert m, f"{cat} 的长度注入没给可执行的每段预算：{brief[:260]}"
        slo, shi = int(m.group(1)), int(m.group(2))
        lo, hi = int(p.title_len_p10), int(p.title_len_p90)
        assert 4 + slo >= lo, f"{cat}：照提示写最短只有 {4 + slo} 字，够不到带子下限 {lo} 字"
        assert 4 + shi <= hi, f"{cat}：照提示写最长 {4 + shi} 字，超出带子上限 {hi} 字"
        assert shi <= 15, f"{cat}：冒号后单段预算 {shi} 字已顶到硬上限，模型多写一个字就被截断"
    assert checked >= 4, f"没有足够的分类可核对（{checked}）"


def test_八股配额不许拿本分类零先例词凑():
    """配额逼模型凑「签到/重生」这类热点词，同批注入的情报又说这些词在本分类零先例——
    实测（2026-09-28 传统玄幻 ip_mugtklgv_2z9y95）11 条里 4 条因此丢分。
    两处必须同源：配额只准用本分类有先例的词。"""
    p = STAGE_PROMPTS["title"]
    i = p.find("番茄八股硬性配额")
    assert i >= 0, "书名提示词里没有八股配额段（改动请一并更新本测试）"
    seg = p[i:i + 900]
    assert any(k in seg for k in ("零先例", "有先例", "主流动作词")), (
        f"配额段没和「本分类零先例词」对齐：{seg[:400]}"
    )


def test_主流动作词必须给批次配额并点名候选():
    """验收项里唯一每条都丢的那一分（09-28 都市高武 ip_muh67zri_8rnftc：11/11 条都缺这一项）。

    注入块原先只把词干列在最后一行「本分类高频动作词：开局」，没说谁要用、用几条，
    模型就当没看见；配额段反而教它自造「靠 X」这种本分类没人用的说法。
    判据用的词表与提示词点名的词表必须是同一份，且要落成可执行的条数。
    """
    from app.services.commercial_benchmark import load_profile

    checked = 0
    for cat in ("都市高武", "科幻末世", "传统玄幻", "东方仙侠"):
        p = load_profile(cat)
        if p is None or not p.mech_verbs:
            continue
        checked += 1
        line = [ln for ln in generation_brief(cat, kind="title").split("\n")
                if ln.startswith("- 主流动作词")]
        assert line, f"{cat} 的注入块没有「主流动作词」那条"
        for v in p.mech_verbs:
            assert v in line[0], f"{cat}：注入没列出判据认的可词 {v}（判据与提示词不同源）"
        assert "至少" in line[0] and "条" in line[0], f"{cat}：只列词没给配额 {line[0]}"
    assert checked >= 2, f"可核对的分类太少（{checked}）"
