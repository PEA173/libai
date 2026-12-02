# -*- coding: utf-8 -*-
"""商业标准层：从番茄榜在榜样本现算「这个分类能签约的形状」，判定书名/简介结构。

为什么存在（2026-09-25 走查实测）：软件原「AI 商业诊断」用一张关键词审美表，判定
方向是反的——榜上 1-11 名新书书名平均只拿 1.8/6 通过，而走查产出的
「灵气复苏：送外卖顺便修仙」拿 3/6 通过；表里 23 个"卖点词"有 10 个在榜上书名
命中率为 0/60（帝/龙/天骄/诸天/至尊/大佬/赘婿/战神/神医/签到）。

本模块不做审美判断，只做**该分类在榜样本的实测分布**：每条规则都能在 detail 里
报出命中率百分比与样本量，可复算、0 token。达标线取两级（用户 2026-09-25 拍定）：
P25 兜底（低于它 = 不进"推荐采纳"），P50 = 榜上中等（推荐）。

诚实边界：ranking_books 的 heat 列采集为 0，rank 每档重复两条（两个榜单混存），
所以只能按字数分层近似"同级书"；样本仅数十本/分类且来自单次同步，
分位数有噪声——因此达标结论表达为区间与百分位，不是绝对分数线。
样本不足时返回 None，调用方必须显示"无基准可用"，禁止默认放行。
"""
from __future__ import annotations

import logging
import os
import re
import statistics as st
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# 少于这么多本同级样本，分布没有意义 → 不给标准
MIN_SAMPLE = 20
# "同级书"近似：字数低于此值算在榜新书层（签约候选的真实对手）
NEW_BOOK_WORDS = 400_000

# 套路词候选池。注意：**不直接判它"过时"**——只有当该词在本分类在榜样本里
# 一次都没出现过（零先例）才判 fail。这样「战神/赘婿」在"战神赘婿"分类安全，
# 而「灵气复苏」在都市高武（实测 0/60）会被拦下。
CLICHE_WORDS = (
    "灵气复苏", "签到", "赘婿", "战神", "神医", "至尊", "大佬", "天骄", "万古", "诸天",
    "系统", "模拟器", "开局", "无敌", "重生", "穿越", "觉醒", "血脉", "空间", "金手指",
)
# 动作词候选池：先按本分类在榜书名的命中率筛出"该分类主流动作"（≥10%），
# 再用它判定。写死全局表会让「送外卖」的"卖"（本分类仅 3% 在榜书名含）白送一分。
MECH_WORDS = (
    "开出", "获得", "收容", "提取", "刻印", "推演", "镇压", "学", "抢", "卖", "吞", "囚",
    "刷", "签", "开局", "觉醒", "召唤", "驯", "模拟", "秒杀", "打脸", "逆袭", "镇", "斩",
    "吞噬", "复制", "吞噬", "抽取", "绑定", "解码", "推", "炼", "钓", "养", "种", "播",
)

# 书名分段手法（2026-09-28 逐字读用户自备提示词 F7「老梨改名室」后回量全榜得到）：
#   「题材：卖点」冒号分段 = 全榜 32.2%，但强依赖分类（科幻末世 45%/悬疑脑洞 50%/都市种田 47%，
#   而传统玄幻 12%、豪门总裁 5%）；含具体数字/倍数（数据流）= 全榜 9.5%（都市种田 45%）；
#   口语/抬杠（「你管这叫…」「…很合理吧」）= 全榜 0.77%，单类最高 5.0% —— 只当可选项，不做判据。
_COLON_PAT = re.compile(r"[：:]")
_NUMBER_PAT = re.compile(
    # 中文数字+量词也要认：《深夜十二点，我翻开了第十三页》在旧口径下被算成"没带数字"，
    # 本分类占比也随之低估（全榜只认阿拉伯数字 5.9%% vs 含中文数字量词 10.5%%）
    r"\d|百倍|千倍|万倍|亿倍|千亿|万亿|百亿|十亿|千万|无限|第一|亿|会亿点"
    r"|[一二两三四五六七八九十百千万亿]+[页天次倍亿年点成级星条章回关层楼名位]"
)
COLLOQ_WORDS = (
    "你管这叫", "谁惯着你", "不就是", "还说", "我寻思", "说好的", "合理吧", "什么鬼",
    "谁来管管", "你也配", "凭什么", "急什么", "怕什么", "怎么就",
)

# 结果宣告词：写书名时宣告「我变强了/我登顶了」的那类词。**不打分、不标红、不做排序键**，
# 只用来在提示词里报本榜真实占比（见 _declaration_rate）：实测走查产的 7 本里 86% 带，
# 而全榜 2220 本只有 3.4% 带——差的是分布，不是缺陷，所以不能当判据（榜上确有 3.4% 的先例）。
# 实测 1110 本新书榜只有 3.6% 带这类词（单类最高 6.7%），而我们生成的 7 本里 6 本带（86%）——
# 榜上的写法是给一件看得见的具体事（人皇幡、旱地拔葱、糯米、cos 山治、带蓝玉要饭），不是宣告境界。
_RESULT_DECLARATION = (
    "逆袭", "登顶", "无敌", "最强", "成神", "封神", "称王", "镇压", "横推", "变强",
    "救我", "杀穿", "问鼎", "傲视",
)

_PERSON = re.compile(r"我|咱")
_PUNCT = re.compile(r"[？！?]")
_CONTRAST = ("但", "可", "却", "竟", "还", "只能", "被迫", "别", "不是", "谁", "为何", "怎么", "？")
_TAG_STACK = re.compile(r"^【|【[^】]{2,}[+＋]")
_DIALOGUE = re.compile(r"[“\"]")
# 官方《如何起作品名称和写作品简介》把「她该何去何从？」这类自认为有悬念的空洞疑问句
# 明文列为反面写法；本机在榜简介以问号收尾的只占个位数百分比。
_HAS_DIGIT = re.compile(r"\d")
_SENT_TAIL = re.compile("[" + "".join(["。","！","”","\n"]) + "]")
_P_HOLLOW_END = re.compile(
    r"(何去何从|情归何处|该往哪去|将去向何方|该选哪|会迎来怎样|等待他[们]?的(会|是)|命运(将|会)?如何)"
)
# 「是 A 还是 B？」两难式收尾：只有当两边都是抽象词（整句无数字）时才判空洞，
# 带具体代价/筹码的两难（"签了七天丧命，不签明天断医药费"）不算——官方禁的是无信息抒情。
_P_EITHER_ABSTRACT = re.compile(r"是.{0,24}?(?:还是|，还是).{0,24}[？?]\s*$")

_QUANTIFIED = re.compile(
    r"(每[^\s，。]{0,4}(次|秒|分|天|章|级|星)|第?\d+[次秒分天章级星]|必出|只能|不能|获得|扣除|累积|叠加|解锁)"
)
# 读者承诺/排雷话术。男频写「无毒不虐／不慢热／先看三章」，女频写「双洁／1v1」——
# 实测（2220 本，男频 1140 / 女频 1080）：双洁在女频简介出现率 14%、1v1 6%，男频均为 0%。
# 词表只收男频话术时，女频简介会因"没写它根本不用的承诺语"被扣分（判定方向又反了）。
# 裸字「爽」必须去掉：它会被「炼丹爽点不断」这种被禁元词汇满足（实测踩到，见
# tests/services/test_narrative_voice.py::test_被禁的元词汇不许反过来给结构分）。
# 改成只认榜上真在用的话术（爽文/日更/爆更/不断更/不烂尾），全榜命中率 32.5% → 30.0%。
_PROMISE = re.compile(
    r"(无毒|不虐|不慢热|快节奏|单女主|无CP|杀伐|爽文|拒绝内耗|先看|双洁|1[vV]1"
    r"|日更|爆更|不断更|不烂尾)"
)


@dataclass(frozen=True)
class CommercialProfile:
    category: str
    layer: str                     # 新书层 / 全部在榜
    sample_n: int
    synced_at: str
    title_len_p10: float
    title_len_p90: float
    intro_len_p25: float
    intro_len_p50: float
    intro_len_p75: float
    title_p25: int
    title_p50: int
    title_p75: int
    intro_p25: int
    intro_p50: int
    title_mean: float
    intro_mean: float
    title_rates: Dict[str, float]
    intro_rates: Dict[str, float]
    mech_verbs: frozenset            # 该分类在榜书名里命中率 ≥10% 的动作词
    word_hits: Dict[str, int]        # 套路词候选在本分类的在榜命中次数（0=零先例）
    cat_prefix_rate: float           # 本分类在榜书名以「分类名（：｜之）」开头的比例
    corpus: Tuple[str, ...]        # 书名+简介全文，供"零需求词"命中计数
    title_scores: Tuple[int, ...]
    intro_scores: Tuple[int, ...]
    # 本分类在榜书名的"分段手法"占比（只做整批覆盖度提示，不参与单条打分）
    colon_rate: float = 0.0
    number_rate: float = 0.0
    colloq_rate: float = 0.0


@dataclass(frozen=True)
class Score:
    kind: str
    score: int
    max_score: int
    line: str                      # recommend / floor / below
    percentile: int
    hits: Dict[str, bool]
    missing: List[str]
    hits_detail: Dict[str, str]


# ---------------- 规则：每项 = (键, 判定, 依据文案) ----------------

def _r_len(p: CommercialProfile, text: str) -> bool:
    return p.title_len_p10 <= len(text) <= p.title_len_p90


def _r_mech(p: CommercialProfile, t: str):
    """书名是否含"本分类主流动作词"。该分类没有稳定主流动作词时不计入评分。"""
    if not p.mech_verbs:
        return None
    return any(v in t for v in p.mech_verbs)


def _r_cliche(p: CommercialProfile, t: str) -> bool:
    """书名里的套路词在本分类是否有先例。零先例（如都市高武的「灵气复苏」0/60）才判 fail；
    「战神/赘婿」在战神赘婿分类有大量先例 → 不判。"""
    zero_precedent = [w for w in CLICHE_WORDS if w in t and p.word_hits.get(w, 0) == 0]
    return not zero_precedent


def _r_end_not_hollow(p: CommercialProfile, t: str) -> bool:
    """简介结尾的问句有没有信息量。

    放过带筹码的两难（句中含数字/具体代价），只拦「何去何从 / 他该选哪边」这类无信息抒情收尾。
    官方教程明文把「她该何去何从？」列为反面写法；本机在榜以问号收尾的占比只有个位数。
    """
    body = (t or "").strip()
    if not body or not body.endswith(("？", "?")):
        return True
    tail = body[-60:]
    last = _SENT_TAIL.split(tail.rstrip("？?"))[-1].strip() or tail[-24:]
    if _P_HOLLOW_END.search(last):
        return False
    if _P_EITHER_ABSTRACT.search(tail) and not _HAS_DIGIT.search(tail):
        return False
    if len(last) <= 12 and not _HAS_DIGIT.search(last):
        return False
    return True


def _why_end_not_hollow(p: CommercialProfile) -> str:
    return (
        f"本分类只有 {100 - p.intro_rates['收尾不空洞'] * 100:.0f}% 简介以空洞疑问句收尾"
        f"（官方教程把「她该何去何从？」明文列为反面写法，n={p.sample_n}）"
    )


def _why_mech(p: CommercialProfile) -> str:
    if not p.mech_verbs:
        return f"本分类 {p.sample_n} 本在榜书名没有稳定主流动作词，此项不计入评分"
    return (
        f"本分类在榜书名的高频动作词是 {'、'.join(sorted(p.mech_verbs))}"
        f"（命中率≥10%，n={p.sample_n}）"
    )


def _r_no_cat_prefix(p: CommercialProfile, t: str):
    """书名不要拿分类全名当「分类名：故事」前缀——**只在本分类没有这种先例时才判**。

    男频六分类 660 本实测 0 例（「都市高武：…」这种形态直接淘汰）；
    女频「快穿」却是 43/60=72% 用「快穿：」开头，那里它就是主流写法。
    本分类主流这么写时判 fail，等于拿另一个分类的结论打分（旧关键词表的老毛病）。
    """
    cat = (p.category or "").strip()
    if not cat:
        return None
    if p.cat_prefix_rate >= 0.10:
        return None  # 本分类有这个惯例，不计入评分
    return not t.strip().startswith(cat)


def _why_no_cat_prefix(p: CommercialProfile) -> str:
    rate = p.cat_prefix_rate * 100
    if p.cat_prefix_rate >= 0.10:
        return (
            f"本分类 {rate:.0f}% 的在榜书名就用「{p.category}」开头（n={p.sample_n}），"
            "这类目前缀是本分类的惯例，不扣分"
        )
    return (
        f"本分类在榜书名只有 {rate:.0f}% 以分类全名「{p.category}」开头（n={p.sample_n}）；"
        "要写成钩子本身，题材词靠内容带出来"
    )


def _why_cliche(p: CommercialProfile) -> str:
    zero = [w for w, n in p.word_hits.items() if n == 0][:4]
    return f"套路词在本分类的零先例词：{'、'.join(zero) or '无'}（n={p.sample_n}）"


TITLE_RULES = [
    ("长度分位", lambda p, t: bool(t.strip()) and _r_len(p, t.strip()),
     lambda p: f"榜上 90% 书名长度落在 {p.title_len_p10:.0f}-{p.title_len_p90:.0f} 字（n={p.sample_n}）"),
    ("第一人称", lambda p, t: bool(_PERSON.search(t)),
     lambda p: f"榜上 {p.title_rates['第一人称'] * 100:.0f}% 书名带「我/咱」视角"),
    ("疑问/感叹", lambda p, t: bool(_PUNCT.search(t)),
     lambda p: f"榜上 {p.title_rates['疑问/感叹'] * 100:.0f}% 书名用？或！制造语气钩子"),
    ("反差或悬念", lambda p, t: any(c in t for c in _CONTRAST),
     lambda p: f"榜上 {p.title_rates['反差或悬念'] * 100:.0f}% 书名含转折/对峙词"),
    ("主流动作词", _r_mech, _why_mech),
    ("零先例套路词", _r_cliche, _why_cliche),
    ("不做分类名前缀", _r_no_cat_prefix, _why_no_cat_prefix),
]

INTRO_RULES = [
    ("【标签串】开头", lambda p, t: bool(_TAG_STACK.search(t[:80])),
     lambda p: f"榜上 {p.intro_rates['【标签串】开头'] * 100:.0f}% 简介开头给爽点契约/排雷标签"),
    ("字数分位", lambda p, t: p.intro_len_p25 <= len(t) <= p.intro_len_p75,
     lambda p: f"榜上简介 P25-P75 = {p.intro_len_p25:.0f}-{p.intro_len_p75:.0f} 字"),
    ("小剧场对白", lambda p, t: len(_DIALOGUE.findall(t)) >= 4,
     lambda p: f"榜上 {p.intro_rates['小剧场对白'] * 100:.0f}% 用带对手带反应的对话场景开场"),
    ("可量化刻度", lambda p, t: bool(_QUANTIFIED.search(t)),
     lambda p: f"榜上 {p.intro_rates['可量化刻度'] * 100:.0f}% 把金手指写成可数规则（每X次/必出/获得X）"),
    ("不以省略号收尾", lambda p, t: not (t.rstrip().endswith("……") or t.rstrip().endswith("…")),
     lambda p: f"榜上 {p.intro_rates['不以省略号收尾'] * 100:.0f}% 不用省略号留白收尾"),
    ("读者承诺/排雷", lambda p, t: bool(_PROMISE.search(t)),
     lambda p: f"榜上 {p.intro_rates['读者承诺/排雷'] * 100:.0f}% 明写无毒/不慢热/先看三章类承诺"),
    ("收尾不空洞", _r_end_not_hollow, _why_end_not_hollow),
]


def _p(vals: List[float], q: float) -> float:
    """显式分位（q=0.25 即 P25）。不用 statistics.quantiles 的索引猜位置——
    n=10 的返回点其实是 10%..90%，按 25/75 取会偏严，把兜底线画高。"""
    if not vals:
        return 0.0
    s = sorted(vals)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return float(s[i])


def _apply(rules, p: Optional[CommercialProfile], text: str) -> Dict[str, Optional[bool]]:
    """True=满足 / False=不满足 / None=本分类无法判定（不计入分母）"""
    out: Dict[str, Optional[bool]] = {}
    for key, fn, _ in rules:
        v = fn(p, text)
        out[key] = None if v is None else bool(v)
    return out


def _line_for(score: int, p25: int, p50: int) -> str:
    if score >= p50:
        return "recommend"
    if score >= p25:
        return "floor"
    return "below"


def _percentile(dist: Tuple[int, ...], score: int) -> int:
    if not dist:
        return 0
    return round(sum(1 for x in dist if x <= score) / len(dist) * 100)


def build_profile(
    rows: Iterable[Dict[str, Any]],
    category: str = "",
    synced_at: str = "",
) -> Optional[CommercialProfile]:
    """由在榜样本现算分布；样本不足返回 None（调用方须显示"无基准可用"）。"""
    items = [r for r in rows if (r.get("name") or "").strip()]
    new_layer = [r for r in items if (r.get("words") or 0) < NEW_BOOK_WORDS]
    if len(new_layer) >= MIN_SAMPLE:
        used, layer = new_layer, "新书层"
    elif len(items) >= MIN_SAMPLE:
        used, layer = items, "全部在榜"
    else:
        return None

    n = len(used)
    tl = [len(r["name"].strip()) for r in used]
    il = [len((r.get("description") or "").strip()) for r in used]
    t10, t90 = _p(tl, 0.10), _p(tl, 0.90)
    i25, i50, i75 = _p(il, 0.25), _p(il, 0.50), _p(il, 0.75)

    names = [r["name"].strip() for r in used]
    descs = [(r.get("description") or "").strip() for r in used]
    # 本分类主流动作词：命中率 ≥10% 才拿来当判定依据
    mech = frozenset(
        w for w in MECH_WORDS if sum(1 for x in names if w in x) / n >= 0.10
    )
    # 套路词先例：判书名只看书名先例（混入简介会让「灵气复苏」这类书名零命中的词免检）
    word_hits = {w: sum(1 for x in names if w in x) for w in CLICHE_WORDS}
    # 「分类名：」前缀在本分类到底有没有先例——男频六类实测 0/660，女频「快穿」却是 43/60=72%。
    # 拿男频的结论去判快穿，会把榜上主流写法判成缺陷，方向与旧关键词表一样是反的。
    cat_prefix_rate = (
        sum(1 for x in names if category and x.startswith(category)) / n if category else 0.0
    )
    colon_rate = sum(1 for x in names if _COLON_PAT.search(x)) / n
    number_rate = sum(1 for x in names if _NUMBER_PAT.search(x)) / n
    colloq_rate = sum(1 for x in names if any(w in x for w in COLLOQ_WORDS)) / n

    # 先建一个不带 rates 的骨架用于跑规则（rates 只用于文案，不参与判定）
    skeleton = CommercialProfile(
        category=category, layer=layer, sample_n=n, synced_at=synced_at,
        title_len_p10=t10, title_len_p90=t90,
        intro_len_p25=i25, intro_len_p50=i50, intro_len_p75=i75,
        title_p25=0, title_p50=0, title_p75=0, intro_p25=0, intro_p50=0,
        title_mean=0.0, intro_mean=0.0, title_rates={}, intro_rates={},
        mech_verbs=mech, word_hits=word_hits, cat_prefix_rate=cat_prefix_rate,
        corpus=(), title_scores=(), intro_scores=(),
    )

    t_scores, i_scores = [], []
    t_true = {k: 0 for k, _, _ in TITLE_RULES}
    i_true = {k: 0 for k, _, _ in INTRO_RULES}
    for r in used:
        name = r["name"].strip()
        desc = (r.get("description") or "").strip()
        th = _apply(TITLE_RULES, skeleton, name)
        ih = _apply(INTRO_RULES, skeleton, desc)
        t_scores.append(sum(1 for v in th.values() if v))
        i_scores.append(sum(1 for v in ih.values() if v))
        for k, v in th.items():
            t_true[k] += int(bool(v))
        for k, v in ih.items():
            i_true[k] += int(bool(v))

    tp25, tp50, tp75 = _p(t_scores, 0.25), _p(t_scores, 0.50), _p(t_scores, 0.75)
    ip25, ip50 = _p(i_scores, 0.25), _p(i_scores, 0.50)

    return CommercialProfile(
        category=category, layer=layer, sample_n=n, synced_at=synced_at,
        title_len_p10=t10, title_len_p90=t90,
        intro_len_p25=i25, intro_len_p50=i50, intro_len_p75=i75,
        title_p25=int(tp25), title_p50=int(tp50), title_p75=int(tp75),
        intro_p25=int(ip25), intro_p50=int(ip50),
        title_mean=round(st.mean(t_scores), 2), intro_mean=round(st.mean(i_scores), 2),
        title_rates={k: v / n for k, v in t_true.items()},
        intro_rates={k: v / n for k, v in i_true.items()},
        mech_verbs=mech, word_hits=word_hits, cat_prefix_rate=cat_prefix_rate,
        corpus=tuple(names + descs),
        title_scores=tuple(t_scores),
        intro_scores=tuple(i_scores),
        colon_rate=colon_rate, number_rate=number_rate, colloq_rate=colloq_rate,
    )


def load_profile(category: str, db_path: Optional[str] = None) -> Optional[CommercialProfile]:
    """只读打开 crawler.db 取该分类在榜样本；没有数据/样本不足 → None。

    路径按 DATA_DIR 解析而不是依赖进程 cwd——否则换个目录启动就静默变成
    "无基准可用"，判定全线失效还不报错。
    """
    if not category:
        return None
    if db_path:
        path = db_path
    else:
        from app.core.paths import CRAWLER_DB_PATH

        path = str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return None
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    con.row_factory = sqlite3.Row
    try:
        rows = [
            dict(r) for r in con.execute(
                "select name, words, description from ranking_books "
                "where category=? and name is not null and name<>''",
                (category,),
            )
        ]
        synced = con.execute(
            "select max(updated_at) from ranking_books where category=?", (category,)
        ).fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return build_profile(rows, category=category, synced_at=str(synced or ""))


def _board_titles(category: str, limit: int = 10, db_path: Optional[str] = None) -> List[str]:
    """本分类新书榜前 N 本的真实书名——只给模型当形状参照。"""
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select name from ranking_books where category=? and rank_type=? "
            "and name is not null and name<>'' order by cast(rank as integer) limit ?",
            (category, "新书榜", limit),
        ).fetchall()
        if not rows:
            rows = con.execute(
                "select name from ranking_books where category=? and name is not null and name<>'' limit ?",
                (category, limit),
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [str(r[0]).strip() for r in rows if str(r[0]).strip()]


def _board_tag_stacks(category: str, limit: int = 3, db_path: Optional[str] = None) -> List[str]:
    """本分类在榜简介首行真实写过的【标签串】——提示词的例子必须来自本书自己的分类。

    为什么不能给一个通用例子：提示词原来印着【杀伐果断+无系统+快节奏】，那是男频话术；
    豪门总裁在榜真实写法是【出租屋文学+拜金作精+重度恋爱脑】、快穿是【伪白莲｜不掉马｜心机攻略】。
    女频作者照男频例子写标签串，算法打不上本分类标签，读者也看不到本分类的爽点契约。
    """
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select description from ranking_books where category=? and rank_type=? "
            "and description is not null and description<>''",
            (category, "新书榜"),
        ).fetchall()
        if not rows:
            rows = con.execute(
                "select description from ranking_books where category=? "
                "and description is not null and description<>''",
                (category,),
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out: List[str] = []
    for r in rows:
        first = ((str(r[0]).strip().splitlines() or [""])[0]).strip()
        if not first.startswith("【") or "+" not in first:
            continue
        stack = first[:48]
        if stack not in out:
            out.append(stack)
        if len(out) >= limit:
            break
    return out


def _category_sample_n(category: str, db_path: Optional[str] = None) -> Optional[int]:
    """该分类在榜书名条数——用来把"样本不足"和"根本没语料"分开说。

    T-225：读不到 ≠ 0 本。库文件不存在是"确实没有语料"（0 本是事实）；
    打开/查询抛 sqlite 异常是"读不到"，因此返回 None，调用方必须说
    "暂时读不到语料"，不许把异常翻译成"这个分类没语料"（状态撒谎）。
    """
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return 0
    import sqlite3

    con = None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        row = con.execute(
            "select count(*) from ranking_books "
            "where category=? and name is not null and name<>''", (category,)
        ).fetchone()
        return int(row[0] or 0) if row else 0
    except sqlite3.Error as exc:
        logger.warning("[Benchmark] 分类语料条数读不到（不当成 0 本）: %s", exc)
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error as exc:
                logger.warning("[Benchmark] 关闭榜单库连接失败: %s", exc)


def category_sample_count(
    category: str, platform: Optional[str] = None, db_path: Optional[str] = None
) -> Optional[int]:
    """公开只读计数：该分类在 crawler.db 里**真实在榜**的条数（新旧书榜一起算）。

    T-222：界面上的「样本不足（N/M 本）」必须能回指到这个数——
    以前前端拿不到计数，只能把"没生成 / 加载中"统统写成"样本不足"（状态撒谎）。
    本函数只报数，**不参与判定**：阈值仍是 MIN_SAMPLE，判定逻辑一行未改。

    T-225：读不到返回 None（不是 0）。0 是"查过了，这个分类没语料"这个事实，
    异常是"没查到"这个未知——两者不能共用一个返回值。
    """
    if not platform:
        return _category_sample_n(category, db_path)

    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return 0
    import sqlite3

    con = None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        try:
            row = con.execute(
                "select count(*) from ranking_books "
                "where category=? and platform=? and name is not null and name<>''",
                (category, platform),
            ).fetchone()
        except sqlite3.Error:
            # 老库/精简快照没有 platform 列：退回"该分类在榜条数"（同一口径，只是不按平台切）
            row = con.execute(
                "select count(*) from ranking_books "
                "where category=? and name is not null and name<>''", (category,)
            ).fetchone()
        return int(row[0] or 0) if row else 0
    except sqlite3.Error as exc:
        logger.warning("[Benchmark] 分类语料条数读不到（不当成 0 本）: %s", exc)
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error as exc:
                logger.warning("[Benchmark] 关闭榜单库连接失败: %s", exc)


def _brief_unavailable(category: str, db_path: Optional[str] = None) -> str:
    """没有语料时给模型的显式说明——既不空着（等于没注入），也不编一份形状。

    "全榜没语料"和"这个分类样本太少"是两件事，理由必须分开写：
    前者该让用户去同步榜单，后者只是这个分类没人写，不能都糊成一句"数据缺失"。
    """
    status = board_corpus_status(db_path)
    sample_n = _category_sample_n(category, db_path)
    if status["available"] and sample_n is None:
        # T-225：读不到语料 ≠ 没有语料。这里不许写"样本不足（0/20 本）"——
        # 那个 0 是我们读不到，不是榜上真没有。
        reason = "「%s」的在榜语料这次没读到（榜单库打不开或读失败），说不清样本多少" % category
    elif status["available"]:
        reason = "「%s」在榜样本不足（%d/%d 本，样本不足不给分布）" % (
            category, sample_n, MIN_SAMPLE)
    else:
        reason = status["reason"]
    # 措辞注意：书名/简介阶段只认 JSON 输出，且提示词尾部明确禁止"解释性文字"，
    # 所以这里只禁编造、不让模型"说明情况"——否则它会在 JSON 后面缀一句说明，
    # 反过来被 _is_meta_output / JSON 解析判成无效产出。
    return (
        "【本分类在榜实测形状 · %s · 未生成：%s】本轮没有可用的榜上样本："
        "不要编造任何比例、长度带或「榜上先例」数字，也不要解释这件事，"
        "按通用写作规范直接产出内容。"
        % (category, reason)
    )


def _rates_line(rates: Dict[str, float], keys: List[str]) -> str:
    return "、".join("%s %.0f%%" % (k, rates.get(k, 0.0) * 100) for k in keys if k in rates)


def generation_brief(category: str, kind: str = "title", db_path: Optional[str] = None) -> str:
    """把「这个分类在榜上长什么样」写成模型能直接执行的短清单。

    为什么必须有：判定侧早就是按分类现算了，生成侧却只有一段通用套路话——
    简介提示词里那句「本分类 58%」是按都市高武量出来后写死的，换成科幻末世（真实 69%）
    就是在对模型报假数字；书名提示词更是完全不知道本分类的形状，于是照样产出
    《兵王签到：从被退婚到镇压众生》——「签到」在都市高武新书榜 0/30 先例，
    结构分 2/7、榜上第 6 百分位。数字与禁令一律现算，不再手写第二份标准。

    没有语料时**返回一句显式的"未生成"**，不再返回空串：
    空串在上游是"正常值"——提示词里那块形状清单直接消失，模型与用户都看不出
    这次生成少了参照（全新安装时 100% 命中）。调用方可以据此文案区分
    "没有形状参照"与"形状参照为空"。
    """
    if not str(category or "").strip():
        return ""
    p = load_profile(category, db_path)
    if p is None:
        return _brief_unavailable(category, db_path)
    titles = _board_titles(category, 10, db_path)
    if not titles:
        return _brief_unavailable(category, db_path)
    head = "【本分类在榜实测形状 · %s · 样本 %d 本，快照 %s】" % (
        category, p.sample_n, str(p.synced_at)[:10])

    if kind == "title":
        zero = sorted(w for w, n in p.word_hits.items() if n == 0)
        ev = corpus_evidence(db_path)
        prefix_rule = (
            "- 「%s：」这种分类名前缀在本分类在榜书名里占 %.0f%%，%s" % (
                category, p.cat_prefix_rate * 100,
                "是本分类的惯例，可以用" if p.cat_prefix_rate >= 0.10
                else "几乎没有先例，不要拿它当前缀")
        )
        core = SOUL_CORE.get(category, "")
        # 判据认的词必须原样出现在提示词里，并落成条数：只列词不给配额，模型 11/11 条都不用它
        if p.mech_verbs:
            verb_rule = (
                "- 主流动作词（验收会查这一项）：本分类在榜书名里命中率≥10%% 的词是 %s；"
                "一批 12 条里至少 3 条要把其中一个原样写进书名（放后半句，别都堆在开头）"
                % "、".join(sorted(p.mech_verbs))
            )
        else:
            verb_rule = (
                "- 主流动作词：本分类 %d 本在榜书名没有稳定高频词，这一项不计分，别硬蹭"
                % p.sample_n
            )
        return chr(10).join([
            head,
            ("- 情绪内核（这个分类的书名该卖什么，不是该描述什么）：%s" % core) if core else "",
            "- 长度：榜上 %.0f-%.0f 字（90%% 的书名都落在这个带子里）。"
            "**整条书名（含标点）必须写进这个带子**：冒号前只占 2-4 字题材词，"
            "冒号后的动作/物件写满 %d-%d 字（两段相加正好落在带子里，不许再多写一个字）。"
            "实测一批 12 条里 8 条写成 9-11 字因长度丢分，另有 8 条写成 16-20 字被 15 字上限"
            "截成半句话——两头都判不过" % (
                p.title_len_p10, p.title_len_p90,
                max(5, int(p.title_len_p10) - 4), int(p.title_len_p90) - 4),
            "- 句式命中率：" + _rates_line(
                p.title_rates, ["第一人称", "疑问/感叹", "反差或悬念", "主流动作词"]),
            prefix_rule,
            "- 收尾别宣告境界：全榜 %d 本在榜书名里只有 %.1f%% 带「逆袭/登顶/无敌/最强/成神/称王/杀穿」"
            "这类结果宣告词。榜上的尾巴是一件还没解决的事或一个反常现状，不是作者的自我评价" % (
                ev["sample_titles"], ev["declaration_rate"] * 100),
            "- 小众梗与黑话：全榜只有 %.1f%% 书名带英文/拼音缩写，圈内词读者看不懂就等于没写" % (
                ev["slang_rate"] * 100),
            "- 分段手法（本分类实测）：%.0f%% 的在榜书名用「题材：卖点」这种冒号分段、%.0f%% 带具体数字/倍数；"
            "本分类可参考的真写法：%s" % (
                p.colon_rate * 100, p.number_rate * 100,
                "、".join([t for t in titles if _COLON_PAT.search(t) or _NUMBER_PAT.search(t)][:3])
                or "（本分类前十没有这种写法，别硬凑）"),
            "- 口语/抬杠式（「你管这叫…」「…很合理吧」）全榜只有 %.2f%%、本分类 %.1f%%：属奇招，"
            "一批里最多试 1 条，别当默认句式" % (ev.get("colloq_rate", 0.0) * 100, p.colloq_rate * 100),
            verb_rule,
            "- 这些套路词在本分类在榜书名里**零先例**，写进去就判不过：%s" % (
                "、".join(zero) or "（无）"),
            "- 榜上真实书名（只学句式与人称，不许搬用其中的人名、门派、器物等专名）：" + " | ".join(titles),
            "- 结构分线：兜底 %d/%d、推荐 %d/%d" % (
                p.title_p25, len(TITLE_RULES), p.title_p50, len(TITLE_RULES)),
        ])

    ellipsis_ok = p.intro_rates["不以省略号收尾"]
    hollow_ok = p.intro_rates["收尾不空洞"]
    stacks = _board_tag_stacks(category, 3, db_path)
    ev = corpus_evidence(db_path)
    core_i = SOUL_CORE.get(category, "")
    return chr(10).join([
        head,
        ("- 情绪内核（简介要兑现的就是这句）：%s" % core_i) if core_i else "",
        "- 长度：榜上 P25-P75 = %.0f-%.0f 字（中位 %.0f 字）" % (
            p.intro_len_p25, p.intro_len_p75, p.intro_len_p50),
        "- 结构命中率：" + _rates_line(
            p.intro_rates,
            ["【标签串】开头", "小剧场对白", "可量化刻度", "读者承诺/排雷", "不以省略号收尾", "收尾不空洞"]),
        "- 反面写法在本分类的实际占比：省略号留白收尾 %.0f%%、空洞疑问句收尾 %.0f%%" % (
            (1 - ellipsis_ok) * 100, (1 - hollow_ok) * 100),
        "- 标签串的形态：全榜 %.0f%% 简介以「【」开头，但只有 %.1f%% 用「【a】+【b】+」这种加号串"
        "（另 %.1f%% 直接以引号开篇演对话）——照下面本分类真实样例的形态写，不要一律堆加号" % (
            ev["tag_head_rate"] * 100, ev["tag_plus_rate"] * 100, ev["quote_open_rate"] * 100),
        "- 语言纯净度（命中一条就被判缺陷、这条简介不给推荐）：全榜 %d 条简介正文里"
        "「故事讲述了/本书讲述/小说讲述/本书主角」是 0 条，「爽点/伏笔/大纲/卡文/毒点/钩子/期待感/铺垫/支线/剧情走向」"
        "最高只占 %.2f%%；正文里也不许漏英文词（榜上正文有先例的英文词只有几十个，rearranged 这类不在其中）" % (
            ev["sample_intros"], ev["voice_max_rate"] * 100),
        "- 「本书又名：」「注：」这类反向营销全榜只有 %.1f%%，只有反套路、乐子文才可考虑" % (
            ev["aka_rate"] * 100),
        "- 本分类在榜简介首行的真实标签串写法：" + (" ‖ ".join(stacks) if stacks else "（本分类在榜几乎没有标签串，别硬凑）"),
        "- 榜上真实书名（简介要与它同题材同语气）：" + " | ".join(titles[:5]),
        "- 结构分线：兜底 %d/%d、推荐 %d/%d" % (
            p.intro_p25, len(INTRO_RULES), p.intro_p50, len(INTRO_RULES)),
    ])


def _detail_map(rules, p: CommercialProfile, hits: Dict[str, bool]) -> Dict[str, str]:
    return {
        key: f"{'已满足' if hits[key] else '未满足'}｜{why(p)}"
        for key, _fn, why in rules
    }


def _unavailable(kind: str) -> Score:
    """无基准可用时的显式结果——绝不返回一个"看起来通过"的空判定。"""
    return Score(
        kind=kind, score=-1, max_score=6, line="unavailable", percentile=0,
        hits={}, missing=[], hits_detail={
            "unavailable": "本分类在榜样本不足（<MIN_SAMPLE），无基准可用；"
                           "请先同步该分类榜单，不要按默认放行"
        },
    )


def _tally(hits: Dict[str, Optional[bool]]):
    counted = [k for k, v in hits.items() if v is not None]
    score = sum(1 for k in counted if hits[k])
    missing = [k for k in counted if not hits[k]]
    return score, len(counted), missing


def _detail_map(rules, p: CommercialProfile, hits: Dict[str, Optional[bool]]) -> Dict[str, str]:
    out = {}
    for key, _fn, why in rules:
        v = hits.get(key)
        label = "不计入" if v is None else ("已满足" if v else "未满足")
        out[key] = f"{label}｜{why(p)}"
    return out


def score_title(p: CommercialProfile, title: str) -> Score:
    """书名结构判定。p 为 None（该分类样本不足）→ line='unavailable'，不给出 pass。"""
    if p is None:
        return _unavailable("title")
    hits = _apply(TITLE_RULES, p, (title or "").strip())
    s, counted, missing = _tally(hits)
    detail = _detail_map(TITLE_RULES, p, hits)
    # 光说"零先例套路词未满足"没用：作者不知道是哪几个词。把本书真正踩中的点名。
    if hits.get("零先例套路词") is False:
        t = (title or "").strip()
        found = [w for w in CLICHE_WORDS if w in t and p.word_hits.get(w, 0) == 0]
        if found:
            detail["零先例套路词"] += f"（本书命中：{'、'.join(found)}）"
    return Score(
        kind="title", score=s, max_score=counted,
        line=_line_for(s, p.title_p25, p.title_p50),
        percentile=_percentile(p.title_scores, s),
        hits={k: v for k, v in hits.items() if v is not None},
        missing=missing, hits_detail=detail,
    )


def score_intro(p: CommercialProfile, title: str, intro: str) -> Score:
    if p is None:
        return _unavailable("intro")
    hits = _apply(INTRO_RULES, p, (intro or "").strip())
    s, counted, missing = _tally(hits)
    return Score(
        kind="intro", score=s, max_score=counted,
        line=_line_for(s, p.intro_p25, p.intro_p50),
        percentile=_percentile(p.intro_scores, s),
        hits={k: v for k, v in hits.items() if v is not None},
        missing=missing, hits_detail=_detail_map(INTRO_RULES, p, hits),
    )


def term_hits(p: CommercialProfile, term: str) -> int:
    """该词在本分类样本（书名+简介）里出现多少条——0 就是"零既有需求"。"""
    if not term:
        return 0
    return sum(1 for text in p.corpus if term in text)


# 讲述腔 / 编辑元词汇：简介在「介绍这本书」而不是「演这本书」。
# 实测 2171 条在榜简介正文（剔掉【】标签行后统计，2026-09-28）：
#   故事讲述 / 本书讲述 / 小说讲述 / 本书主角 = 0 次；剧情走向 0.05%、爽点 0.05%、
#   伏笔 0.09%、大纲 0.05%、卡文 0.05%、毒点 0.09%、钩子 0.05%、期待感 0.00%、
#   铺垫 0.18%、支线 0.14%。
# 有先例的词**不进这张表**：系统 21.3%、金手指 4.6%、主角 5.2%、人设 1.5%、
# 主线 0.7%、世界观 0.59%、节奏 0.95%、后期 2.8%——罚它们就是第四次把低先例当缺陷。
# 出处：最新整合/0/2.【灵感熔炉与概念炼金协议】语言纯净度铁律第 1 条 + 步骤一 规则 C3。
NARRATIVE_VOICE = (
    "故事讲述", "本书讲述", "小说讲述", "本书主角", "剧情走向",
    "爽点", "伏笔", "大纲", "卡文", "毒点", "钩子", "期待感", "铺垫", "支线",
)

# 游戏化说法（同一份铁律第 2 条「去游戏化」）。**只采纳禁令，不采纳它给的替换表**：
# 实测「歼灭」0.0%、「清除」0.3%、「镇压」1.1%、「抹除」0.2%——把一种罕见说法换成另一种
# 罕见说法不叫修正。且这条必须按本分类先例放行：全榜 13 本用了它，其中游戏体育 3/120，
# 在「游戏体育」里罚「收割」就是第五次把低先例当缺陷。
GAMEY_WORDS = ("收割", "刷怪")

_TAG_LINE = re.compile(r"【[^】]*】")
_EN_TOKEN = re.compile(r"[A-Za-z]{5,}")
_BOARD_EN_CACHE: Dict[str, Optional[frozenset]] = {}
_BOARD_INTRO_CACHE: Dict[str, List[str]] = {}
_BOARD_TITLE_CACHE: Dict[str, List[str]] = {}
_EVIDENCE_CACHE: Dict[str, Dict[str, Any]] = {}
_VOICE_RATE_CACHE: Dict[str, Optional[float]] = {}
_TITLE_RATE_CACHE: Dict[str, Optional[float]] = {}
_VOICE_SAMPLE_N = [0]

# 语料不可用时统一用这句话，别让调用方自己编一个"0%"出来。
CORPUS_UNAVAILABLE = "榜单语料不可用"


def board_corpus_status(db_path: Optional[str] = None) -> Dict[str, Any]:
    """语料可用性三态：available=True 才允许把"没判出问题"说成"通过"。

    为什么需要（全新安装的真实形态：用户还没扫过榜，crawler.db 不存在或没表）：
    没有语料时本模块每一条判据都只能**不做判定**，但返回值形状一旦是 0.0 / [] / True，
    调用方就会把它读成"榜上 0% 这么写""榜上都有先例"——把"未检查"渲染成"通过"或
    "0.00% 实测"。所以判据一律返回 None 表示未检查，并在这里集中说明为什么没检查。
    """
    from app.core.paths import CRAWLER_DB_PATH

    path = str(db_path or CRAWLER_DB_PATH)
    titles = _all_board_titles(db_path)
    intros = _board_intros(db_path)
    if titles or intros:
        return {"available": True, "reason": "", "path": path,
                "sample_titles": len(titles), "sample_intros": len(intros)}
    # 理由里不写磁盘路径：这段文案会进提示词、也会进接口响应，
    # 用户不需要知道库在哪（路径仍留在 path 字段里供排查）。
    if not os.path.exists(path):
        reason = f"{CORPUS_UNAVAILABLE}：本地还没有榜单库（尚未同步榜单）"
    else:
        reason = f"{CORPUS_UNAVAILABLE}：榜单库里没有可用的在榜样本"
    return {"available": False, "reason": reason, "path": path,
            "sample_titles": 0, "sample_intros": 0}


def _board_intros(db_path: Optional[str] = None) -> List[str]:
    """全榜简介正文（剔掉【】标签行）——讲述腔词表和英文白名单的唯一依据。"""
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    key = str(path)
    if key in _BOARD_INTRO_CACHE:
        return _BOARD_INTRO_CACHE[key]
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select description from ranking_books "
            "where description is not null and length(description) > 60"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    bodies = [_TAG_LINE.sub("", str(r[0] or "")) for r in rows]
    _BOARD_INTRO_CACHE[key] = bodies
    return bodies


def _voice_rate(word: str, db_path: Optional[str] = None) -> Optional[float]:
    ck = f"{db_path or 'default'}|{word}"
    if ck not in _VOICE_RATE_CACHE:
        _VOICE_RATE_CACHE[ck] = _calc_voice_rate(word, db_path)
    return _VOICE_RATE_CACHE[ck]


def _calc_voice_rate(word: str, db_path: Optional[str] = None) -> Optional[float]:
    """该词在全榜简介正文里的占比；**没有语料时返回 None（未检查）而不是 0.0**。

    原来的 0.0 会被文案层算成"榜上 0 条简介正文只有 0 条（0.00%）"——
    把"没数据"印成"现场实测"，是最难发现的一种假数据：它读起来完全正常。
    """
    bodies = _board_intros(db_path)
    if not bodies:
        _VOICE_SAMPLE_N[0] = 0
        return None
    _VOICE_SAMPLE_N[0] = len(bodies)
    return sum(1 for x in bodies if word in x) / len(bodies)


def _all_board_titles(db_path: Optional[str] = None) -> List[str]:
    """全部分类、全部位置的在榜书名——文艺腔这条按"全榜有没有人这么写"判，
    不按分类判（它说的不是"像不像本分类"，是"番茄书名里根本不长这样"）。"""
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    key = str(path)
    if key in _BOARD_TITLE_CACHE:
        return _BOARD_TITLE_CACHE[key]
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select name from ranking_books where name is not null and name<>''"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    titles = [str(r[0]) for r in rows]
    _BOARD_TITLE_CACHE[key] = titles
    return titles


def _title_rate(word: str, db_path: Optional[str] = None) -> Optional[float]:
    """该词在全榜书名里的命中率（现场算，写死的数字会随榜单过期）。

    **没有语料时返回 None（未检查）**。原来返回 1.0，语义正好等于"榜上都有先例"，
    于是文艺腔这条判据在无数据时把每一条书名都放行——假绿里最危险的一种：
    它不报错、不显示 0，只是安静地什么都不判。
    """
    ck = f"{db_path or 'default'}|{word}"
    if ck not in _TITLE_RATE_CACHE:
        titles = _all_board_titles(db_path)
        _TITLE_RATE_CACHE[ck] = (
            sum(1 for t in titles if word in t) / len(titles)) if titles else None
    return _TITLE_RATE_CACHE[ck]


def _board_english_terms(db_path: Optional[str] = None) -> Optional[frozenset]:
    """榜上简介正文里真出现过的 ≥5 位字母词（galgame、debuff、faker…）。

    白名单外的才算残留——榜上 1.8% 的简介本来就用英文词，一律禁就是误杀。
    没有语料时返回 **None（未检查）**：空集合的语义是"榜上一个英文词都没用过"，
    于是 galgame/debuff 这类榜上真在用的词会被逐条判成"英文残留"——假红。
    """
    key = db_path or "default"
    if key not in _BOARD_EN_CACHE:
        bodies = _board_intros(db_path)
        if not bodies:
            _BOARD_EN_CACHE[key] = None
        else:
            terms: set = set()
            for body in bodies:
                terms.update(m.lower() for m in _EN_TOKEN.findall(body))
            _BOARD_EN_CACHE[key] = frozenset(terms)
    return _BOARD_EN_CACHE[key]


def corpus_evidence(db_path: Optional[str] = None) -> Dict[str, float]:
    """全榜层面的几条比例——提示词里的数字必须现场算，不许手写第二次。

    为什么：书名提示词原来印着「本分类 58%」那种按都市高武量出来写死的数，
    换个分类就在对模型报假数字。这几条是全库口径（不分类），但同样每天在变。
    """
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    key = f"ev:{path}"
    if key in _EVIDENCE_CACHE:
        return _EVIDENCE_CACHE[key]
    out = {
        # available=False 时下面那些 0.0 一律代表"没算出来"，不是"榜上是 0%"。
        # 这是本模块最容易骗人的一处：0.0% 读起来像实测，其实是没数据。
        "available": False,
        "sample_titles": 0, "sample_intros": 0,
        "declaration_rate": 0.0, "short_title_rate": 0.0, "slang_rate": 0.0,
        "voice_max_rate": 0.0, "aka_rate": 0.0, "tag_head_rate": 0.0,
        "tag_plus_rate": 0.0, "quote_open_rate": 0.0, "colloq_rate": 0.0,
    }
    if os.path.exists(path):
        import sqlite3

        try:
            con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        except sqlite3.Error:
            con = None
        if con is not None:
            try:
                titles = [str(r[0]) for r in con.execute(
                    "select name from ranking_books where name is not null and name<>''")]
                raw = [str(r[0]) for r in con.execute(
                    "select description from ranking_books "
                    "where description is not null and length(description) > 60")]
            except sqlite3.Error:
                titles, raw = [], []
            finally:
                con.close()
            n_t, n_i = len(titles), len(raw)
            out["sample_titles"], out["sample_intros"] = n_t, n_i
            out["available"] = bool(n_t or n_i)
            if n_t:
                out["declaration_rate"] = sum(
                    1 for t in titles if any(w in t for w in _RESULT_DECLARATION)) / n_t
                out["short_title_rate"] = sum(1 for t in titles if len(t) < 5) / n_t
                out["slang_rate"] = sum(
                    1 for t in titles if re.search(r"[A-Za-z]{2,}", t)) / n_t
                out["colloq_rate"] = sum(
                    1 for t in titles if any(w in t for w in COLLOQ_WORDS)) / n_t
            if n_i:
                out["voice_max_rate"] = max(
                    (sum(1 for x in _board_intros(db_path) if w in x) / n_i for w in NARRATIVE_VOICE),
                    default=0.0)
                out["aka_rate"] = sum(1 for x in raw if "又名" in x or re.search(r"注[:：]", x)) / n_i
                out["tag_head_rate"] = sum(1 for x in raw if _TAG_LINE.match(x.strip())) / n_i
                out["tag_plus_rate"] = sum(
                    1 for x in raw if re.match(r"^【[^】]{2,}】\s*[+＋]", x.strip())) / n_i
                out["quote_open_rate"] = sum(
                    1 for x in raw if re.match(r"^[“\"]", x.strip())) / n_i
    _EVIDENCE_CACHE[key] = out
    return out


def intro_defect_report(intro: str, category: str = "",
                        db_path: Optional[str] = None) -> Dict[str, Any]:
    """简介缺陷的**三态**结论：defects（判出问题）+ unchecked（没能判）+ corpus。

    为什么返回值必须分开（T-080）：defects 为空有两种完全不同的含义——
    "查过，没毛病"和"没语料，没查"。混成一个空列表，界面就会把后者渲染成"通过"，
    于是全新安装的用户看到的是"简介完美"，实际上一整族判据根本没有运行。
    调用方用 defects 决定是否拦，用 unchecked 决定文案写"通过"还是"未检查"。
    """
    t = intro or ""
    defects: List[str] = []
    unchecked: List[Dict[str, str]] = []
    if not t.strip():
        return {"defects": defects, "unchecked": unchecked, "checked_all": False,
                "corpus": board_corpus_status(db_path), "reason": "简介为空，没有可判的正文"}
    body = _TAG_LINE.sub("", t)
    n = len(_board_intros(db_path))

    for w in NARRATIVE_VOICE:
        if w not in body:
            continue
        rate = _voice_rate(w, db_path)
        if rate is None:
            unchecked.append({"check": "讲述腔", "word": w,
                              "reason": CORPUS_UNAVAILABLE + "：无简介正文可算占比"})
            break
        hits = int(round(rate * n))
        defects.append(
            f"讲述腔：正文出现「{w}」——榜上 {n} 条简介正文只有 {hits} 条（{rate * 100:.2f}%）这么写。"
            "简介要演这本书，不是向编辑介绍这本书"
        )

    terms = _board_english_terms(db_path)
    en_hits = [m for m in _EN_TOKEN.findall(body)
               if terms is None or m.lower() not in terms]
    if terms is None and en_hits:
        unchecked.append({"check": "英文残留", "word": en_hits[0],
                          "reason": CORPUS_UNAVAILABLE + "：拿不到榜上英文词白名单，"
                                    "无法区分「榜上真在用」与「模型漏进来的」"})
    elif terms is not None:
        for m in en_hits:
            defects.append(
                f"英文残留：正文里的「{m}」在全榜 {n} 条简介正文中零先例——"
                "是模型把英文词漏进了中文正文，要换成中文具体名词"
            )

    if not category:
        unchecked.append({"check": "游戏化", "reason": "调用方没给分类，本分类先例无从查起"})
    else:
        p = load_profile(category, db_path)
        if p is None:
            unchecked.append({"check": "游戏化",
                              "reason": CORPUS_UNAVAILABLE + "：拿不到「%s」在榜先例" % category})
        else:
            for w in GAMEY_WORDS:
                if w in body and term_hits(p, w) == 0:
                    defects.append(
                        f"游戏化：正文出现「{w}」——本分类「{category}」在榜 "
                        f"{len(p.corpus) // 2} 本的书名与简介里零先例。"
                        "要换成这个世界自己的说法，别用打怪术语"
                    )
    return {"defects": defects, "unchecked": unchecked,
            "checked_all": not unchecked, "corpus": board_corpus_status(db_path)}


def intro_defects(intro: str, category: str = "", db_path: Optional[str] = None) -> List[str]:
    """简介里的硬缺陷：讲述腔元词汇 + 英文词漏进正文 + 游戏化说法。
    **不进结构分，但扣「进推荐」资格**。空列表只表示"判过的都没问题"——
    哪些判据因缺语料没跑，看 intro_defect_report() 的 unchecked。

    为什么不算进结构分：结构分回答的是"像不像本分类的中位数"，这些是病句级缺陷
    （「书架竟自动 rearranged 成通往禁闭区的通道」「保证每日爆更，炼丹爽点不断」），
    榜上根本没有对照组，算进 7 分制只会把百分位整体推歪。
    出处：`最新整合/0/2.【灵感熔炉与概念炼金协议】.txt` 语言纯净度铁律第 1、2 条（去说明化、
    去游戏化）、`最新整合/步骤一…txt` 规则 C3（书名/简介严禁元词汇）——都在 2219 条真简介上验过占比。

    `category` 只影响游戏化那一条：它必须按本分类先例放行（「收割」在游戏体育有先例）。
    不传分类时那条**不跑**——所以调用方要么给分类，要么别说"这条已经查过"。
    """
    return intro_defect_report(intro, category, db_path)["defects"]


# 异源术语（出戏词）——文件《风骨转译协议》与《灵感熔炉》禁令第 2 条
# 「严禁在高武/修仙/奇幻背景下使用『系统面板』『删除键』『回收站』『Bug』等出戏的 IT/游戏术语，
#   必须包装为该世界的终极法则」。步骤一第 126 行举的反例原文就是
#   「在玄幻类型中使用科幻的『解析』逻辑」——我上一轮交的《我就解析个废丹》正好撞上。
# 只在古典语境分类生效，且**本分类在榜书名用过该词就放行**（有先例不罚，这条已错过四次）。
_ALIEN_TERMS = (
    "解析", "面板", "属性点", "经验值", "缓存", "加载", "回收站", "删除键", "服务器",
    "账号", "参数", "程序", "代码", "版本号", "补丁", "bug", "Bug", "BUG", "NPC",
    "数据流", "数据库", "建模", "量化", "算法", "权限", "管理员",
)
_CLASSIC_CATS = {
    "传统玄幻", "东方仙侠", "玄幻脑洞", "都市高武", "都市修真", "历史古代", "历史脑洞",
    "宫斗宅斗", "古代言情", "古风世情", "民国言情", "悬疑灵异", "玄幻言情",
}

# 文艺腔书名（`最新整合/资料分享(1)/…/第六期，书名、简介、封面/书名简介封面制作.pptx`
# 第 7 页「避坑指南」原话：「不要文艺：禁用（时光）（岁月）（命运）等词
#   （如《时光与你，皆成序章》直接毙掉）」）。
# 实测 2220 本在榜书名：时光 0 条、岁月 0 条、命运 1 条，合计 0.05%——
# 这是用户自备规范里被榜上数据证实得最干净的一条，所以做成判据。
# 同页另一条「书名超过 8 个字易被平台折叠」被 83.2% 的在榜书名直接证伪，因此**没做**。
# 阈值按实测走而不是照抄课件：榜上命中率一旦超过 _LITERARY_MAX_RATE 就自动闭嘴。
LITERARY_TITLE_WORDS = ("时光", "岁月", "命运")
_LITERARY_MAX_RATE = 0.002

# 每类一句"番茄核心"（步骤一【类型与流派风骨数据库】原话摘录，作为书名/简介该卖的情绪）
SOUL_CORE = {
    "传统玄幻": "剔除修炼的苦，放大结果的爽——本质是玄幻皮的系统爽文",
    "东方仙侠": "剔除修炼的苦，放大结果的爽——本质是玄幻皮的系统爽文",
    "玄幻脑洞": "规则级外挂带来的信息差碾压：主角看穿世界底层代码，用信息不对称降维打击",
    "都市高武": "超凡力量在现代社会的戏剧化展示——大隐隐于市的身份反差，对世俗规则的绝对践踏",
    "都市修真": "超凡力量在现代社会的戏剧化展示——大隐隐于市的身份反差，对世俗规则的绝对践踏",
    "科幻末世": "末日背景下的安全区凡尔赛：重点不是生存，而是主角在末日里过得比文明时代还滋润",
    "历史古代": "现代知识对古代文明的降维打击：拿出一样东西，看古代人集体震惊",
    "历史脑洞": "现代知识对古代文明的降维打击：拿出一样东西，看古代人集体震惊",
    "悬疑灵异": "规则的解读者与破坏者：恐怖只是题面，爽点是主角直接看穿答案、利用规则漏洞大杀四方",
    "悬疑脑洞": "规则的解读者与破坏者：恐怖只是题面，爽点是主角直接看穿答案、利用规则漏洞大杀四方",
    "战神赘婿": "身份反转的极致公式化：把先抑后扬的情绪过山车放大到极致",
    "都市种田": "带奇幻色彩的悠闲生活展示：不是奋斗，是金手指带来的躺平式致富",
    "都市日常": "带奇幻色彩的悠闲生活展示：不是奋斗，是金手指带来的躺平式致富",
    "都市脑洞": "规则级外挂带来的信息差碾压：主角看穿世界底层代码，用信息不对称降维打击",
    "豪门总裁": "手握标准答案的人生重考：用信息差对过去的一切做纠错和优化",
    "古代言情": "身份与婚约的错位被反复撕开：先抑后扬，悔与追妻的情绪过山车",
    "现代言情": "身份与婚约的错位被反复撕开：先抑后扬，悔与追妻的情绪过山车",
    "快穿": "一个世界一个身份的扮演与收割：看的是每次揭马甲时的集体反应",
    "宫斗宅斗": "在规则最密的地方反过来用规则：忍辱—摊牌—跪求的极致先抑后扬",
    "游戏体育": "把竞技的每一次胜利都写成可量化的 national 级情绪回报",
    "动漫衍生": "满级大佬回新手村：看点不是变强，是无敌的人能有多随意",
    "抗战谍战": "身份藏在刀尖上：马甲揭穿那一刻的集体震惊",
    "年代": "回到过去把遗憾逐条改写成收益：第一桶金与截胡",
    "职场婚恋": "把职场与婚姻都写成一场可翻盘的博弈：摊牌与后悔",
    "青春甜宠": "被偏爱到不讲理的确定性：甜要甜到具体动作上",
}


def soul_defect_report(category: str, text: str,
                       db_path: Optional[str] = None) -> Dict[str, Any]:
    """书名级缺陷的三态结论（defects / unchecked / corpus），口径同 intro_defect_report。

    没有语料时这里**不能真的去判**：异源词要先拿到本分类在榜先例才允许罚，
    文艺腔要拿到全榜命中率才允许罚。原来的写法在无语料时 precedent 恒空，
    于是「解析/面板/代码」一律被判成出戏——那不是严谨，是拿空白的先例当"零先例"。
    """
    if not text:
        return {"defects": [], "unchecked": [], "checked_all": False,
                "corpus": board_corpus_status(db_path), "reason": "书名为空，没有可判的文本"}
    defects: List[str] = []
    unchecked: List[Dict[str, str]] = []
    if category and category in _CLASSIC_CATS:
        p = load_profile(category, db_path)
        if p is None:
            if any(w in text for w in _ALIEN_TERMS):
                unchecked.append({"check": "异源词",
                                  "reason": CORPUS_UNAVAILABLE + "：拿不到「%s」在榜先例，"
                                            "不能把「没见过」当成「零先例」" % category})
        else:
            precedent = set()
            for name in p.corpus:
                for w in _ALIEN_TERMS:
                    if w in name:
                        precedent.add(w)
            for w in _ALIEN_TERMS:
                if w in text and w not in precedent:
                    defects.append(
                        f"异源词：「{w}」是科幻/IT 的说法，用在「{category}」里会出戏——"
                        "按风骨转译改成这个世界的法则说法（如 因果抹除/大道缺口/天机推演）"
                    )
    n = len(_all_board_titles(db_path))
    for w in LITERARY_TITLE_WORDS:
        if w not in text:
            continue
        rate = _title_rate(w, db_path)
        if rate is None:
            unchecked.append({"check": "文艺腔", "word": w,
                              "reason": CORPUS_UNAVAILABLE + "：拿不到全榜书名命中率"})
            continue
        if rate <= _LITERARY_MAX_RATE:
            defects.append(
                f"文艺腔：书名里的「{w}」在全榜 {n} 条在榜书名里只有 "
                f"{int(round(rate * n))} 条（{rate * 100:.2f}%）这么写——"
                "番茄书名要写卖点/反差，不写情绪形容词"
            )
    return {"defects": defects, "unchecked": unchecked,
            "checked_all": not unchecked, "corpus": board_corpus_status(db_path)}


def soul_defects(category: str, text: str, db_path: Optional[str] = None) -> List[str]:
    """书名级硬缺陷，两类都不进结构分但都扣「进推荐」资格：

    1. **异源词**——古典语境里出现 IT/游戏术语（文件《风骨转译协议》要求转译成本世界法则）。
       有先例就放行：本分类在榜书名里只要出现过该词，就不算出戏（否则又变成第五次"低先例当缺陷"）。
    2. **文艺腔**——「时光/岁月/命运」这类全榜几乎没人写的词。它不看分类（不是"像不像本分类"），
       看的是全榜实测命中率，超过 _LITERARY_MAX_RATE 就自动不判。

    只返回缺陷；哪些判据因缺语料没跑，看 soul_defect_report() 的 unchecked。
    """
    return soul_defect_report(category, text, db_path)["defects"]


def board_title_pool(category: str, db_path: Optional[str] = None) -> List[str]:
    """本分类全部在榜书名（撞梗比对的池子）。比 _board_titles 的前十更大：
    换皮往往抄的是第 15 名那种你看不见的位置。"""
    from app.core.paths import CRAWLER_DB_PATH

    path = db_path or str(CRAWLER_DB_PATH)
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select name from ranking_books where category=? and name is not null and name<>''",
            (category,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [str(r[0]).strip() for r in rows if str(r[0]).strip()]


# 撞梗阈值与第三道门的「书名撞梗」卡同源（incubate_prose_quality.TITLE_DICE_FAIL）：
# 两处各判一次却用两把尺子，就会出现"生成时放行、成品时被拦"。
CLASH_FAIL = 0.38


def homogeneity_of(candidates: List[str], board_titles: List[str],
                   threshold: float = CLASH_FAIL) -> Dict[str, Dict[str, Any]]:
    """每个书名的两个反同质化判定：撞梗（像榜上某本）与同质（像同批的另一条）。

    为什么不能只看榜上形状：把 10 本真实书名端给模型当参照，最容易写出的就是
    "换两个字复读"。实测真实共存的书名两两相似度都在线下，超线的确实是续作/跟风换皮。
    完全相同的条目（候选本身就是榜上书名）不计，否则自比对必得 1.0。
    """
    from app.services.incubate_prose_quality import _clean, _dice, _has_long_run

    out: Dict[str, Dict[str, Any]] = {}
    seen: List[str] = []
    for probe in candidates:
        pc = _clean(probe)
        best_sim, best_title = 0.0, ""
        for t in board_titles:
            if _clean(t) == pc:
                continue
            sim = _dice(probe, t) + (0.08 if _has_long_run(probe, t) else 0.0)
            if sim > best_sim:
                best_sim, best_title = sim, t
        dup_of, dup_sim = None, 0.0
        for t in seen:
            sim = _dice(probe, t) + (0.08 if _has_long_run(probe, t) else 0.0)
            if sim >= threshold and sim > dup_sim:
                dup_of, dup_sim = t, sim
        out[probe] = {
            "clash": {"sim": round(best_sim, 3), "with": best_title, "threshold": threshold},
            "duplicate_of": dup_of,
            "duplicate_sim": round(dup_sim, 3) if dup_of else 0.0,
        }
        seen.append(probe)
    return out


def library_template_repeats(
    titles: List[str],
    board_rate: Callable[[str], float],
    min_uses: int = 2,
    max_board_rate: float = 0.05,
) -> List[Tuple[str, int, float]]:
    """同一个作者库里被用过多次、而榜上本就是低先例的说法——"自我重复"的词。

    为什么需要它：本分类在榜形状判据只看"像不像这个分类"，跨批判重只看"这一批 3 条"，
    谁都不看"跟你另外 6 本项目像不像"。实测 7 本生成书名里「逆袭」出现 3 次
    （全库 2220 本榜上只有 0.23%）、「竟」3 次、「我靠」2 次，模型在套它自己的书面模板，
    而每一本单独看都"达本分类线"。

    两条线都要满足才算，避免拿别的分类结论一刀切：
    - 「开局」库里也用了 3 次，但全库榜上 6.49%、玄幻脑洞单类 20% → 不算模板，那是真主流；
    - 单字（如「我」5 次）门槛更高（≥3 次且榜上 ≤2%），因为常用字天然高命中。
    """
    cleaned = [re.sub(r"[《》【】\s：:，,。.!！?？…·—\-「」『』“”\"'（）()]", "", t or "") for t in titles]
    cleaned = [c for c in cleaned if c]
    cand: Set[str] = set()
    for c in cleaned:
        for n in (1, 2, 3):
            cand.update(c[i:i + n] for i in range(len(c) - n + 1))
    out: List[Tuple[str, int, float]] = []
    for w in cand:
        users = sum(1 for c in cleaned if w in c)
        floor = 3 if len(w) == 1 else min_uses
        cap = min(max_board_rate, 0.02) if len(w) == 1 else max_board_rate
        if users < floor:
            continue
        rate = float(board_rate(w) or 0.0)
        if rate > cap:
            continue
        out.append((w, users, rate))
    # 同一个重复只报最长的那个：报了「逆袭」就别再报「袭」
    out.sort(key=lambda x: (-len(x[0]), -x[1]))
    keep: List[Tuple[str, int, float]] = []
    for w, n, r in out:
        if any(w != k[0] and w in k[0] and n == k[1] for k in keep):
            continue
        keep.append((w, n, r))
    return sorted(keep, key=lambda x: (-x[1], x[0]))


def rewrite_instructions(score: Score) -> List[str]:
    """把缺项编译成可直接塞回模型的改写指令（#71 达标闭环用）。"""
    tips = {
        "长度分位": "把书名长度调进本分类主流区间，不要牺牲钩子去凑字",
        "第一人称": "改成主角自己的口吻/处境做主语（榜上一半书名带「我」）",
        "疑问/感叹": "用一个未回答的疑问或一句放话收尾，制造点击前的好奇",
        "反差或悬念": "书名里同时放两个不相容的东西（弱势身份 × 碾压结果）",
        "主流动作词": "书名用上本分类在榜书名的高频动作词（具体词见判定依据）",
        "零先例套路词": "去掉在本分类在榜样本里零先例的套路词，换成主角此刻的具体处境",
        "【标签串】开头": "简介首行补【爽点+排雷】标签串，例：【单女主+反派+战斗爽】",
        "字数分位": "把简介长度调进本分类主流区间",
        "小剧场对白": "用一段有对手、有回应的对话开场，而不是第三人称文案腔",
        "可量化刻度": "金手指给出可数规则（每天X、第X次必出、获得X能力）",
        "不以省略号收尾": "结尾改成宣言/质问/承诺，不要用省略号留白",
        "读者承诺/排雷": "补一句给读者的阅读承诺（无毒不虐/不慢热/先看三章）",
    }
    return [f"{m}：{tips[m]}" for m in score.missing if m in tips]
