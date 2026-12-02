# -*- coding: utf-8 -*-
"""商业标准层：番茄榜在榜样本现算分布 → 书名/简介结构判定（0 token，可复算）。

为什么存在（2026-09-25 走查 + 榜单对照实测）：软件原「AI 商业诊断」是关键词审美表，
判定方向是反的——榜上 1-11 名新书书名平均只拿 1.8/6 通过，而走查产出的
「灵气复苏：送外卖顺便修仙」拿 3/6 通过；表里 23 个"卖点词"有 10 个在榜上
书名命中率为 0/60。本模块改用该分类在榜样本的实测分布当标准。

达标线两级（用户 2026-09-25 拍定）：P25 兜底、P50 = 榜上中等（推荐）。
样本不足必须返回"无基准可用"，禁止默认放行（假绿）。

真实分布相关的断言读**本会话的隔离 crawler.db**（conftest 用真榜快照装的那一份）；
不许回读 backend/data/crawler.db：那是活爬取产物，conftest 的隔离守卫会直接判违规。
"""
import pytest

from app.services.commercial_benchmark import (
    INTRO_RULES,
    MIN_SAMPLE,
    TITLE_RULES,
    build_profile,
    load_profile,
    score_intro,
    score_title,
    term_hits,
)

# T-080：以前这里硬编码 data/crawler.db（生产库），real fixture 一不跳过就会撞上
# conftest 的隔离守卫（DATABASE ISOLATION VIOLATION）。改为读本会话隔离库，语料由 conftest 统一装。
# 这一条也不能在 import 期判（那时 fixtures 还没跑）——改成运行期由 _require_corpus 判。
from app.core import paths as _paths


@pytest.fixture(autouse=True)
def _require_corpus(board_corpus):
    """没有榜单语料的会话（LIZUI_TEST_NO_BOARD_CORPUS=1）整模块跳过，不拿空样本冒充基准。"""
    if load_profile("都市高武") is None:
        pytest.skip("本会话无榜单语料，不拿空样本冒充基准")

# ---- 走查本项目的真实产出（原样字符串，钉住"它必须被判在线下"） ----
OUR_TITLE = "灵气复苏：送外卖顺便修仙"
OUR_INTRO = (
    "灵气复苏第三年，江城人都在考修行证，只有陈默把证考到一半，跑去送外卖了。\n\n"
    "白天，他是穿梭在高楼与老城区之间的底层骑手；夜晚，他是那个二十年前被逐出山门、"
    "武力爆表却不敢出手的极道天才。\n\n"
    "“谁挡我送单，我就让谁明白，武力这东西，爆表以后其实很无聊。”\n\n"
    "当全城修行者都在公开场合比拼等级时，陈默的视网膜上却浮现出诡异的红色坐标"
    "——那是系统生成的“最优配送路径”。\n\n"
    "鬼屋里的钉子？送。\n老小区争不下来的水眼？送。\n黑市里做假的丹药？送。\n\n"
    "他利用外卖员的合法移动权，在监控盲区与天网警报的夹缝中，以最小动作清场。"
    "每一单灰色委托，都是他离真相更近一步的筹码，也是他暴露身份的倒计时。\n\n"
    "直到那天，天网警报首次在他身上响起。\n\n是继续送完这一单，还是动手？\n\n"
    "陈默看了一眼手机上的剩余时间，嘴角微扬。\n\n“超时扣钱，还是动手清场？”\n\n"
    "这一次，他选了后者。\n\n而在老城区深处，那个穿道袍的老头递来的铜盆里，"
    "水面正映出他小时候的脸……"
)


def _rows(samples):
    return [{"rank": r, "name": n, "words": w, "description": d} for (r, n, w, d) in samples]


@pytest.fixture(scope="module")
def real():
    p = load_profile("都市高武")
    if p is None:
        pytest.skip("crawler.db 无该分类足够样本")
    return p


def test_规则项固定为书名七项简介七项():
    # 第 7 条是「不做分类名前缀」：实测六个男频分类 660 本在榜书名里 0 例拿分类全名开头，
    # 而旧六条给《都市高武：我靠吞噬嫉妒成神》打了满分线。
    assert len(TITLE_RULES) == 7
    assert len(INTRO_RULES) == 7   # +收尾不空洞（官方明文反面举例）


def test_样本不足时无基准可用不得假绿():
    """少于 MIN_SAMPLE 本必须给 unavailable——这条是"拿别的分类/空样本冒充标准"的闸门。"""
    tiny = _rows([(1, "一本", 200000, "短"), (2, "两本", 200000, "短")])
    assert build_profile(tiny, category="都市高武", synced_at="x") is None
    assert build_profile([], category="都市高武", synced_at="x") is None
    s = score_title(None, OUR_TITLE)
    assert s.line == "unavailable"
    assert s.score == -1, "无基准时不得给出可被当成通过的分数"
    assert s.missing == []


def test_真实榜上分布的命中率与走查实测一致(real):
    """钉住这条线是怎么画出来的（走查实测：书名中位 4/6、简介中位 3/6）。"""
    assert real.sample_n >= 20
    # 加进第 7 条「不做分类名前缀」后，在榜样本几乎人人 +1（它们本来就不犯这个形）
    assert real.title_p50 in (4, 5), real.title_p50
    assert 4 <= real.title_mean <= 5, real.title_mean
    assert real.title_rates["不做分类名前缀"] == 1.0
    assert real.intro_p50 == 4, real.intro_p50   # 新判据在榜样本全过 → 中位从 3 抬到 4
    # 单项命中率应落在实测区间附近（样本会随同步变化，给容忍带而不是精确值）
    assert 0.35 <= real.title_rates["第一人称"] <= 0.70
    assert 0.40 <= real.intro_rates["【标签串】开头"] <= 0.80
    assert real.intro_rates["不以省略号收尾"] >= 0.85
    assert real.title_rates["零先例套路词"] == 1.0


def test_走查产出的书名判在线下并点名缺项(real):
    s = score_title(real, OUR_TITLE)
    assert s.score == 2, f"实测应为 2/7，现在 {s.score}（{s.hits}）"
    assert s.line == "below"
    assert s.percentile <= 30
    joined = "".join(s.missing)
    for need in ("第一人称", "反差", "套路词"):
        assert need in joined, f"缺项未点名 {need}：{s.missing}"


def test_走查产出的简介判在线下并点名缺项(real):
    s = score_intro(real, OUR_TITLE, OUR_INTRO)
    # 不锁死具体分数：榜上样本每天重爬，本分类字数分位一收窄，1 分和 2 分是会换的。
    # 这条测试真正的契约是"这种简介必须落到线下，并且把缺的写法逐条点名"。
    assert s.score <= 2, f"走查产出的垃圾简介竟判到 {s.score}/7（{s.hits}）"
    assert s.line == "below"
    joined = "".join(s.missing)
    for need in ("标签串", "小剧场", "可量化", "省略号"):
        assert need in joined, f"缺项未点名 {need}：{s.missing}"


def test_榜上真书名不应被判在线下(real):
    """标准不能把在榜书自己判成不合格——否则就是反向标准（旧诊断器正是如此）。"""
    rows = _rows(
        [
            (r["rank"], r["name"], r["words"], r["description"])
            for r in _load_rows("都市高武")
            if (r["words"] or 0) < 400000
        ]
    )
    below = [x["name"] for x in rows if score_title(real, x["name"]).line == "below"]
    assert len(below) / len(rows) <= 0.30, f"榜上同级书被误判过低：{below}"


def _load_rows(category):
    import sqlite3

    con = sqlite3.connect(f"file:{_paths.CRAWLER_DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(
            "select rank,name,words,description from ranking_books where category=?", (category,)
        )]
    finally:
        con.close()


def test_零需求词按该分类实测给命中数(real):
    """「外卖/顺便」在真实榜上是 0/60——标准必须能把它报成零既有需求。"""
    assert term_hits(real, "外卖") == 0
    assert term_hits(real, "顺便") == 0
    assert term_hits(real, "神") > 5


def test_detail里带实测百分比而不是形容词(real):
    s = score_title(real, OUR_TITLE)
    assert "%" in s.hits_detail["第一人称"], s.hits_detail["第一人称"]
    assert "n=" in list(s.hits_detail.values())[0], "判定依据里要能看到样本量"


# ---- 新增判据：书名不要拿分类全名当「分类名：故事」前缀 ----
# 实测（2026-09-25 本机 crawler.db，六个男频分类共 660 本在榜书名）：以分类全名开头 **0 例**。
# 而走查产出《都市高武：我靠吞噬嫉妒成神》正是这个形状，旧六条全过 → 商业诊断判"优秀"。
# 根因在生成提示词写着"复用分类/流派/标签热词"，模型照字面把分类名抄进书名。
# 短题材词前缀（"高武：…""玄幻：…"）榜上有先例，不判。
WALKTHROUGH_TITLE = "都市高武：我靠吞噬嫉妒成神"


def test_书名以分类全名开头必须判不通过(real):
    s = score_title(real, WALKTHROUGH_TITLE)
    assert s.hits["不做分类名前缀"] is False, s.hits
    assert "不做分类名前缀" in s.missing, s.missing


def test_依据里要写出零先例这个事实(real):
    why = score_title(real, WALKTHROUGH_TITLE).hits_detail["不做分类名前缀"]
    assert "都市高武" in why and "%" in why and "n=" in why, why


def test_榜上真书名不会被这一条误杀(real):
    """反向抽查：整批在榜书名必须全部通过，否则这条判据就是在制造新审美。"""
    names = [r["name"].strip() for r in _load_rows("都市高武") if r["name"].strip()]
    bad = [n for n in names if score_title(real, n).hits["不做分类名前缀"] is False]
    assert bad == [], f"这些在榜书名被误杀：{bad}"
    assert len(names) >= 20, len(names)


def test_短题材词前缀不算违规(real):
    assert score_title(real, "高武：开局永比呆萌校花高一境").hits["不做分类名前缀"] is True


def test_这条必须真的把走查书名拉出推荐线(real):
    s = score_title(real, WALKTHROUGH_TITLE)
    assert s.line != "recommend", (s.score, s.percentile, s.missing)


# ---- S 级新增：简介「收尾不空洞」（官方明文反面举例）----
# 番茄官方《如何起作品名称和写作品简介》把「她该何去何从？」这类**自认为有悬念的空洞疑问句**
# 明文列为反面写法；本机都市高武在榜实测以问号收尾只有 3%。
# 而我们的简介提示词过去写着「结尾钩子：开放式提问…」——等于官方禁什么我们教什么。
HOLLOW_END = "觉醒三年，他终于站到武殿最前面。此刻他面前有两扇门，一边是失散的妹妹，一边是害他满门的仇人。他该选哪边？"
HOLLOW_END2 = "当最后一段记忆融合，他是成为执掌黑暗的君王，还是彻底沦为无数阴暗人格的容器？"


def test_空洞疑问收尾必须判不通过(real):
    for t in (HOLLOW_END, HOLLOW_END2):
        s = score_intro(real, "都市高武：我靠吞噬嫉妒成神", t * 6)
        assert s.hits["收尾不空洞"] is False, t


def test_带筹码的具体两难不算空洞(real):
    """官方禁的是"无信息量的抒情提问"，不是所有问号——带具体代价/物件的两难要放过。"""
    text = ("他只有两个选择：把妹妹从名单上划掉，或者把自己的名字签上去。"
            "签了，七天内会有人来收他的命；不签，妹妹的医药费明天就断。"
            "他拿起笔，笔尖在纸上顿出一个墨点。")
    s = score_intro(real, "都市高武：我靠吞噬嫉妒成神", text)
    assert s.hits["收尾不空洞"] is True, s.hits_detail["收尾不空洞"]


def test_收尾不空洞要进判据表且依据带实测(real):
    keys = [k for k, _, _ in INTRO_RULES]
    assert "收尾不空洞" in keys
    why = score_intro(real, "T", HOLLOW_END * 6).hits_detail["收尾不空洞"]
    assert "%" in why and "n=" in why, why
