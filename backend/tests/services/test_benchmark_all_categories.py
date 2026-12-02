"""基准与提示词必须覆盖番茄全部榜单分类（男频+女频），不能按某一类的实测结论一刀切。

实测（2026-09-26，本机 crawler.db 2220 本 / 34 分类 / 男频 1140 + 女频 1080）：
- 「书名不许用分类名做前缀」这条判据的依据是**男频六分类 660 本 0 例**；
  女频「快穿」分类却是 43/60 = **72%** 用「快穿：」开头。按男频结论硬判，
  快穿项目《快穿：嘿嘿，大馋丫头来了！》这种榜上真实形状会被判「未满足」——
  跟当年那张关键词表把榜上前十判成 1.8/6 是同一类反向缺陷。
- 「读者承诺/排雷」的词表（无毒/不虐/不慢热/先看…）是男频话术，
  女频的排雷词「双洁」14%、「1v1」6% 一个都不认 → 女频简介白扣分，
  而提示词里给的例子【杀伐果断+无系统+快节奏】也是男频腔。
所以：形状数字、前缀该不该用、例子，全部按本书分类现算。
"""
import sqlite3

import pytest

from app.api.incubate import STAGE_PROMPTS
from app.core.paths import CRAWLER_DB_PATH
from app.services.commercial_benchmark import (
    generation_brief,
    load_profile,
    score_intro,
    score_title,
)
from tests.conftest import board_corpus_path_or_none

# 收集阶段就要知道"有没有语料"（skipif 与 parametrize 都在那时决定），所以直接问 conftest：
# 它装的那份才是本会话的语料。以前读 CRAWLER_DB_PATH，而 conftest 那时还没把路径指过去，
# 于是 9 条用例永远按"缺语料"跳过——有数据也不跑，是最难发现的一种假绿（T-080）。
_CORPUS_DB = board_corpus_path_or_none() or CRAWLER_DB_PATH


def _has_ranking_corpus() -> bool:
    """仅在隔离测试库确实有榜单样本时运行数据依赖基准。

    这里不得为了让测试变绿而回读生产 crawler.db；
    缺少测试语料时明确跳过本模块，而不是用 mode=ro 连接不存在的文件。
    """
    if not _CORPUS_DB.is_file():
        return False
    con = None
    try:
        con = sqlite3.connect(f"file:{_CORPUS_DB}?mode=ro", uri=True)
        table = con.execute(
            "select 1 from sqlite_master where type='table' and name='ranking_books'"
        ).fetchone()
        if not table:
            return False
        return con.execute("select 1 from ranking_books limit 1").fetchone() is not None
    except sqlite3.Error:
        return False
    finally:
        if con is not None:
            con.close()


HAS_RANKING_CORPUS = _has_ranking_corpus()


def _categories() -> list:
    # 无隔离语料时保留少量参数化条目，使 pytest 正常收集并以明确 SKIP 结案；
    # 绝不回读生产 crawler.db，也不把“没有样本”伪装成通过。
    if not HAS_RANKING_CORPUS:
        return ["都市高武", "豪门总裁", "快穿"]
    con = sqlite3.connect(f"file:{_CORPUS_DB}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute(
            "select distinct category from ranking_books order by category")]
    finally:
        con.close()


# ---------- 覆盖度：34 个分类都要有可注入的形状 ----------

@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
@pytest.mark.parametrize("category", _categories())
def test_每个在榜分类都要给出书名与简介形状(category):
    """提示词按分类注入以后，任何一类缺形状都会静默退化成通用套路话"""
    b_title = generation_brief(category, kind="title")
    b_intro = generation_brief(category, kind="intro")
    assert category in b_title, f"{category} 的书名形状里没有本分类名"
    assert category in b_intro, f"{category} 的简介形状里没有本分类名"
    for b in (b_title, b_intro):
        assert "样本" in b and "字" in b, f"{category} 形状缺样本量或长度带：{b[:120]}"


@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_男频与女频的形状不是同一份():
    """如果两类的命中率数字完全一样，说明注入根本没按分类走"""
    male = generation_brief("都市高武", kind="intro")
    female = generation_brief("豪门总裁", kind="intro")
    assert male != female


# ---------- 分类名前缀判据要跟着本分类的实际写法走 ----------

@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_快穿的真实榜上书名不许被前缀判据误伤():
    p = load_profile("快穿")
    assert p, "快穿无基准"
    real = "快穿：嘿嘿，大馋丫头来了！"
    s = score_title(p, real)
    assert s.hits.get("不做分类名前缀") is not False, (
        "快穿在榜 72% 的书名都用「快穿：」开头，判据却仍在扣分：" + s.hits_detail["不做分类名前缀"]
    )


@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_男频分类仍然要拦分类名前缀():
    p = load_profile("都市高武")
    s = score_title(p, "都市高武：我靠吞噬嫉妒成神")
    assert s.hits["不做分类名前缀"] is False, "收紧了快穿的口子不能把男频一起放过"


@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_前缀判据必须自己报出本分类的真实比例():
    """不计入不等于沉默：界面和模型都要看到"这一类 72% 就是这么写的" """
    p = load_profile("快穿")
    detail = score_title(p, "快穿：测试").hits_detail["不做分类名前缀"]
    assert p.cat_prefix_rate >= 0.5, "快穿样本的前缀率应当很高，先复核数据"
    assert "%d%%" % round(p.cat_prefix_rate * 100) in detail, detail


# ---------- 女频排雷承诺要认得出来 ----------

@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_女频的双洁承诺要被认成读者承诺():
    p = load_profile("豪门总裁")
    # 故意不含男频话术（无毒/不虐/先看三章），只留女频自己的排雷词，否则这条会假绿
    intro = (
        "【先婚后爱+双洁+1v1】\n"
        "她签的是一份为期两年的婚姻合同，到期就各自自由。 "
        "他以为这只是各取所需，直到她把离婚协议拍在桌上，他才第一次慌了。 "
        "全文一对一，从头到尾只有彼此。"
    )
    s = score_intro(p, "测试书名", intro)
    assert s.hits["读者承诺/排雷"] is True, "女频的排雷话术不在词表里：" + s.hits_detail["读者承诺/排雷"]


@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_男频的承诺判据不受影响():
    p = load_profile("都市高武")
    s = score_intro(p, "T", "无毒不虐，不慢热，先看三章。" * 20)
    assert s.hits["读者承诺/排雷"] is True


# ---------- 提示词里不许留只属于某一分类/频道的话术 ----------

def test_书名提示词不许写死男频结论():
    p = STAGE_PROMPTS["title"]
    for token in ("男频", "660"):
        assert token not in p, f"书名提示词里还写死了「{token}」，女频分类会被带偏"


@pytest.mark.skipif(not HAS_RANKING_CORPUS, reason="缺少隔离测试榜单语料，不读取生产库")
def test_简介提示词给的标签串例子要能由本分类提供():
    """例子换成模型真能在本分类榜上看到的写法，而不是男频腔的【杀伐果断+无系统+快节奏】"""
    b = generation_brief("豪门总裁", kind="intro")
    assert "【" in b, "简介形状没给出本分类真实的标签串例子：" + b
    assert "杀伐果断" not in b, "端给女频分类的还是男频例子"
    assert "杀伐果断" not in STAGE_PROMPTS["intro"]
