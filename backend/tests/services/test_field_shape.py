# -*- coding: utf-8 -*-
"""44 格形状判据：hint 里写的「必须 N 件」必须变成真检查，且判据本身不许误杀。

背景（2026-09-25 用户质询「你怎么保证 AI 重写能符合」）：单格生成过去的验收只有
「不是思考旁白 + ≥15 字 + 截到 500 字」，等于"生成了就算成功"；44 格的 hint 已经逐格
写了硬性形状要求，却没有任何东西检查模型是否照做。

这里锁四类行为：
1. 典型空转必须被抓（只给名词的机制、零数字的使用规则、"然后…然后…"的因果链、
   无章号的节奏、靠成长解除的限制、回收早于埋设的伏笔）；
2. 作者认真写的一格不许被误杀——判据宁可漏报不可假阴；
3. 缺项必须能编译成"只补这几件"的改写指令（判定与处方同源）；
4. 判据代码自己抛异常时，默认按通过处理，不许把 bug 算成作者的缺陷。
"""
import pytest

from app.services.field_shape import (
    CHECKS,
    _bullets,
    check_field,
    has_criteria,
    rewrite_directive,
)


def test_四十四格全部带判据():
    """新增格子时这里会红——提醒同时补判据，别让某格永远"自动生成即通过"。"""
    assert len(CHECKS) == 44, sorted(set(
        "cognition core_variable iron_rules three_layers rule_story_binding protagonist_binding "
        "society_life evolution_blank self_check power_ladder external_form inner_core mechanism "
        "acquisition usage_rules limits growth uniqueness potential protagonist_fit world_fit "
        "commercial story_function protagonist behavior_logic evidence_chain growth_path supporting "
        "rival relationship_dynamics ecosystem immersion_anchor romance_lines starting_point main_goal "
        "core_conflict driving_force development_stages key_nodes causal_chain payoff_rhythm "
        "toxicity_list foreshadow_ledger final_direction".split()
    ) - set(CHECKS))


@pytest.mark.parametrize("key,text,should_flag", [
    ("iron_rules", "强者为尊，弱肉强食，适者生存。", True),
    ("mechanism", "这是一个系统，能让主角变强。", True),
    ("usage_rules", "触发条件：情绪波动时。频率：视情况而定。消耗：无。", True),
    ("causal_chain", "主角进了学院，然后他被人打，然后他反击，然后赢了。", True),
    ("payoff_rhythm", "张弛有度，节奏紧凑，爽点密集，读者爱看。", True),
    ("external_form", "某种神秘的古玉，蕴藏着种种力量。", True),
    ("foreshadow_ledger", "伏笔A：第 9 章埋，第 3 章收，状态未收。", True),
    ("limits", "不能连续使用两次；若强行越界，心魇会反噬宿主。后期可解除这条限制。", True),
    ("power_ladder", "有很多境界，越级也没有代价，看不出标志。", True),
])
def test_典型空转必须被抓(key, text, should_flag):
    assert bool(check_field(key, text, {})) is should_flag, (key, check_field(key, text, {}))


@pytest.mark.parametrize("key,text", [
    ("iron_rules",
     "1. 若有人公开使用三级以上灵压，则全城碑吏即刻围捕，违者废其经脉。\n"
     "2. 若连续七日不向碑亭缴租，则户籍降等，不得参加武考。\n"
     "3. 若私藏禁区泥土，则三日内必须交验，否则以乱党论处。\n"
     "4. 若越级挑战而不登记，则胜负皆不入档。"),
    ("power_ladder", "共九境，每境落差约十倍，越级必受反噬；可见标志是左臂黑纹每破境增一道。"),
    ("mechanism",
     "触发：对方对主角产生嫉妒且双方有视线接触；收益：把该情绪转化为修为并继承对方一段记忆；"
     "不可复制：心魇只认情感解离症宿主，常人植入三秒即被反噬吞掉意识。"),
    ("foreshadow_ledger", "伏笔A：第 3 章埋（碑吏多看了他一眼），第 21 章收（他是碑亭暗桩），状态：已收。"),
    ("payoff_rhythm",
     "每章末尾给一个信息差兑现；第 3、7、11 章各结算一次中等冲突；第 30 章卷末大高潮。"),
])
def test_作者认真写的不许被误杀(key, text):
    assert check_field(key, text, {}) == [], check_field(key, text, {})


def test_空文本按全部缺项报而不是一句通过():
    assert len(check_field("core_conflict", "   ", {})) == len(CHECKS["core_conflict"])


def test_没有判据的格子必须被承认是没有判据():
    """不许把"查不了"报成"通过了"——调用方要靠 has_criteria 区分。"""
    assert has_criteria("absolutely_not_a_field") is False
    assert has_criteria("core_conflict") is True


def test_处方只点名缺的几件并要求保留已满足部分():
    directive = rewrite_directive("mechanism", ["写清收益是什么", "写清为什么别人不能复制"])
    assert "写清收益是什么" in directive and "写清怎么触发" not in directive
    assert "只补齐" in directive and "不要重写" in directive


def test_判据自身出错时按通过处理(monkeypatch):
    """判据 bug 不许算成作者的缺陷；宁可漏报。"""
    from app.services import field_shape

    def boom(_t, _f):
        raise RuntimeError("判据写坏了")

    monkeypatch.setitem(field_shape.CHECKS, "core_conflict", [("一定会挂的判据", boom)])
    assert check_field("core_conflict", "主角要活命，仇人要他死，双方不可能谈。", {}) == []


# ===== 条目切分：编号条目不许被句号拆碎 =====
# 实测（2026-09-26 20:40 整模块重写第 3-5 轮）：模型写出 5 条「第N条：标题。若…则…」，
# 判据却数出 11 条 → 「铁则需 3-5 条」永远过不了，四轮全空转。
# 这是判据读不懂，不是作者没写；空转的每一轮都是一次真金白银的模型调用。

_CN_RULES = (
    "第一条：观察即内耗。若宿主被彻底无视连续超过七十二小时，则气血值归零，境界跌碎。\n"
    "第二条：愤怒燃尽。若以杀意换瞬时突破而失败，则光点反噬，气血降五成。\n"
    "第三条：关注度可折价。若动用超越当前境界的力量，则扣当日曝光量一成。"
)

_NUM_RULES = (
    "1. 语言即契约。立约者违约则失去一种感官。\n"
    "2. 名字有重量。被叫出真名者不得离开半径十米，否则血脉倒流。\n"
    "3. 沉默计费。每小时无人提及他，则扣除一日寿命。"
)


def test_中文序号的第N条要按一条算一条():
    assert len(_bullets(_CN_RULES)) == 3
    assert check_field("iron_rules", _CN_RULES) == []


def test_数字编号跨句也算同一条():
    assert len(_bullets(_NUM_RULES)) == 3
    assert check_field("iron_rules", _NUM_RULES) == []


def test_只有两条时仍然不许过():
    """修误杀不许把标准修没：条数不够就是要拦。"""
    t = "第一条：甲。违者则失去视觉。\n第二条：乙。破例则失去听觉。"
    assert len(_bullets(t)) == 2
    assert "铁则需 3-5 条" in check_field("iron_rules", t)


def test_没有编号时仍然按句子切条目():
    assert len(_bullets("他不说话，只是把刀放下。他转身离开大厅。门在他身后缓缓合上。")) == 3
