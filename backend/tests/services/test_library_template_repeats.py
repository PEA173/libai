"""库内模板词检测：同一个作者的项目堆在一起，不能像同一个模子刻出来的。

实测（2026-09-28，用户「你这7个方案的书名太垃圾了」后复算）：
- 我生成的 7 个书名两两字面相似度 P90 = 0.083，而真实同分类新书榜前十两两 P90 = 0.000
  —— 我的书名比真爆款之间**更像彼此**；
- 「逆袭」我用了 3/7 本，全库 2220 本榜上只有 5 本（0.23%，任何单分类最高 2%）；
  「竟」3/7 本 vs 1.17%；「我靠」2/7 本 vs 1.35%；
- 但「开局」3/7 本 vs 全库 6.49%（玄幻脑洞单类 20%）——它在有的分类是真主流，不能一刀切。

所以判据必须同时满足两条：库里已被用过（≥2 本）且榜上本就是低先例。
只看"零先例套路词"抓不到它——逆袭在个别分类有 1-2 例；只看"榜上像不像"也抓不到——
它本来就是照着榜上形状写的。缺的维度是"跟你自己其他项目比"。
"""
import pytest

from app.services.commercial_benchmark import library_template_repeats

# 真实数据：本库 7 个书名 + 榜上 2220 本里 逆袭/竟/我靠 的实际命中率
LIB = [
    "末日供应商：我卖方案给全小区",
    "星际：天崩开局我靠匹配婚姻逆袭",
    "开局只剩一口剑，我斩了天道",
    "退休图书管理员竟在书中看到自己",
    "玄幻炼丹师：开局炸炉逆袭",
    "快递员逆袭：富豪竟抢着拜我为师",
    "废柴小徒竟掌九幽灵剑",
    "武考零分？我靠被讨厌登顶江城",
]
BOARD = {"逆袭": 0.002, "竟": 0.012, "我靠": 0.014, "开局": 0.065, "图书": 0.004, "剑": 0.03}


def _rate(w):
    return BOARD.get(w, 0.30)


def test_库里用过两次以上且榜上低先例的词要被抓出来():
    got = {w for w, _n, _r in library_template_repeats(LIB, _rate)}
    assert {"逆袭", "竟", "我靠"} <= got, f"这三个正是实测的模板味来源，却没抓到：{got}"


def test_榜上真有先例的词不许误杀():
    """「开局」在玄幻脑洞单类命中率 20%，一刀切禁掉就是拿别的分类结论打分"""
    got = {w for w, _n, _r in library_template_repeats(LIB, _rate, max_board_rate=0.05)}
    assert "开局" not in got, "开局是低先例线之上（6.5%），不该进禁令"


def test_只用过一次的词不算模板():
    got = {w for w, _n, _r in library_template_repeats(["废柴小徒竟掌九幽灵剑"], _rate)}
    assert got == set(), "库里只有一本时没有「重复」可言"


def test_计数与榜上比例要一起报出来():
    rows = library_template_repeats(LIB, _rate)
    hit = [x for x in rows if x[0] == "逆袭"]
    assert hit and hit[0][1] == 3 and abs(hit[0][2] - 0.002) < 1e-9, hit


def test_阈值边界要显式可配():
    """收紧到 1% 时「竟/我靠」应掉出禁令，用来验证参数真的生效而不是装饰"""
    got = {w for w, _n, _r in library_template_repeats(LIB, _rate, max_board_rate=0.01)}
    assert "逆袭" in got and "竟" not in got and "我靠" not in got
