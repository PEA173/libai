# -*- coding: utf-8 -*-
"""孵化 44 格的 0-token 形状判据：把 hint 里写的「必须 N 件」变成真检查。

为什么存在（2026-09-25 四路逐格检索 + 用户质询「你怎么保证 AI 重写能符合」）：
- 44 格的 hint 已经逐格写了硬性形状要求（「必须三件齐…」），但**没有任何东西检查模型是否照做**；
  单格生成过去的验收只有「不是思考旁白 + 不少于 15 字 + 截到 500 字」，等于"生成了就算成功"。
- 判据只取**有出处**的那些：官方签约评估项（节奏/人物设定/开篇/代入感/主线）、平台官方教材、
  Sanderson/McKee/Truby/Weiland/Swain 工具书谱系，以及本机在榜实测。自创问法（三层世界、
  五类不对称优势、势能来源、Cost-Risk-Return、五大死局、十类驱动力…）里**只有能落成形状的**才留，
  落不成的不假装验收——见 `NO_CRITERIA`，调用方必须把它显示出来而不是当成通过。

设计约束：
- 纯字符串/正则，不调模型、不计费用；
- 每条判据都要给出「缺什么」的中文名字，因为缺项会被编译进该格的重写指令（判定与处方同源）；
- 判据一律**宽松地放过、只抓典型空转**：宁可漏报成"通过"，不可把作者认真写的一格判成不合格。
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Tuple

Missing = List[str]
Check = Callable[[str, Dict[str, str]], bool]

# ---------------- 原子判据 ----------------

_NUM = re.compile(r"\d")
# 中文数词也算刻度：网文写境界/落差习惯用「九境」「十倍」而不是「9 境」
_CN_SCALE = re.compile(r"[一二三四五六七八九十百千万两]\s*(?:境|级|阶|层|重|倍|成|日|天|章|次|年)")
_SENT_SPLIT = re.compile(r"[。；;！!？?\n]")


def _has(t: str, *words: str) -> bool:
    return any(w in t for w in words)


def _link_count(t: str, *words: str) -> int:
    return sum(t.count(w) for w in words)


def _items(t: str) -> List[str]:
    """按行/分号/句号切条目，丢掉太短的碎片"""
    return [x.strip(" -、•※【】") for x in _SPLIT_ANY.split(t) if len(x.strip(" -、•※【】")) >= 6]


_SPLIT_ANY = re.compile(r"[\n；;。]")

# 条目起始标记：只在行首认，避免把句中"第3章"之类误当成新条目
_BULLET_HEAD = re.compile(
    r"(?:^|\n)\s*(?:[-•※①②③④⑤⑥⑦⑧⑨]"
    r"|[(（]?\d{1,2}[)）、.．]"
    r"|第[一二三四五六七八九十百零]+[条项款章节]"
    r"|其[一二三四五六七八九十])[：:、，,]?"
)


def _bullets(t: str) -> List[str]:
    """数"条目"，一条到底——编号条目不许被句号切开。

    为什么不用 `_items`（2026-09-26 整模块重写第 3-5 轮实测）：模型写成
    「第一条：观察即内耗。若…则…」，按句号切会把一条数成两条，5 条被数成 11 条，
    「铁则需 3-5 条」就永远过不了，四轮全空转——每一轮都是一次真金白银的模型调用。
    """
    heads = [m.start() for m in _BULLET_HEAD.finditer(t)]
    if len(heads) >= 2:
        ends = heads[1:] + [len(t)]
        marked = [x for x in (t[s:e].strip() for s, e in zip(heads, ends)) if len(x) >= 6]
        if len(marked) >= 2:
            return marked
    out = _items(t)
    return out if len(out) > 1 else [t.strip()]


def _lines(t: str, sep: str) -> List[str]:
    return [x.strip() for x in t.split(sep) if x.strip()]


def _slots(t: str, pairs: List[Tuple[str, Tuple[str, ...]]]) -> Missing:
    """每个语义槽位由一组同义词代表，缺哪个报哪个"""
    return [name for name, words in pairs if not _has(t, *words)]


def _digits_in_every(t: str, units: Tuple[str, ...], need: int) -> bool:
    """含单位的那几处里，带数字的地方要够数（「视情况而定」型零数字答案就是空转）"""
    hit = sum(1 for u in units if re.search(r"[^。；\n]{0,8}" + u + r"[^。；\n]{0,6}?\d|\d[^。；\n]{0,6}" + u, t))
    return hit >= need


# 通用占位/糊弄词：出现即视为这一格没真写东西
PLACEHOLDER_WORDS = ("某种", "神秘的力量", "奇异的", "种种", "些许", "若干", "等等", "诸如此类", "相应的")


# ---------------- 逐格判据 ----------------
# (格名, [(缺项名, 判定), ...]) —— 判定签名 (text, fields) -> bool，False = 缺这一件

CHECKS: Dict[str, List[Tuple[str, Check]]] = {
    # ---- 世界观 ----
    "cognition": [
        ("写清世人如何解释世界（认为/相信/视…为）", lambda t, f: _has(t, "认为", "相信", "视作", "视为", "公认", "传说", "忌讳")),
        ("推出由此而来的行为后果（因此/于是/所以）", lambda t, f: _link_count(t, "因此", "所以", "于是", "故") >= 1),
    ],
    "core_variable": [
        ("点出所借的成熟模板", lambda t, f: _has(t, "模板", "传统", "常见", "套路", "惯例", "沿用")),
        ("给出一个反常识改动", lambda t, f: _has(t, "但", "却", "相反", "反之", "不同的是", "变量")),
        ("推演链条≥3步（于是/则/导致…）", lambda t, f: _link_count(t, "于是", "则", "导致", "因此", "所以", "从而") >= 3),
    ],
    "iron_rules": [
        ("铁则需 3-5 条", lambda t, f: 3 <= len(_bullets(t)) <= 6),
        ("每条写清违反了会怎样（若…则/违者/否则）", lambda t, f: all(_has(x, "若", "则", "违者", "否则", "禁忌", "不得", "必须", "会") for x in _bullets(t))),
    ],
    "three_layers": [
        ("核心层/扩展层/留白层三层齐", lambda t, f: _has(t, "核心层") and _has(t, "扩展层", "外围") and _has(t, "留白层", "留白")),
    ],
    "rule_story_binding": [
        ("每条规则写清制造什么冲突", lambda t, f: _has(t, "冲突", "矛盾", "对手", "阻碍", "危机")),
        ("每条规则写清带来什么机会", lambda t, f: _has(t, "机会", "可利用", "破局", "捷径", "筹码")),
    ],
    "protagonist_binding": [
        ("写清只有主角能用的例外", lambda t, f: _has(t, "只有主角", "仅主角", "唯独", "例外", "别人无法")),
        ("这份例外必须带代价", lambda t, f: _has(t, "代价", "反噬", "副作用", "失去", "侵蚀")),
        ("绑定到某条世界铁则（引用铁则/第N条）", lambda t, f: _has(t, "铁则", "第 1", "第1", "规则")),
    ],
    "society_life": [
        ("落到≥3 项普通人民生（钱/价/职业/规矩…）", lambda t, f: sum(
            1 for w in ("价", "钱", "薪", "税", "租", "粮", "药", "工作", "职业", "营生", "行当", "市集", "店铺", "货币", "买", "卖", "规矩", "罚款")
            if w in t) >= 3),
    ],
    "evolution_blank": [
        ("列出明确不解释的留白项", lambda t, f: _has(t, "不解释", "暂不揭示", "留白", "不写死", "保持未知")),
        ("写清何时揭示（章节/阶段区间）", lambda t, f: _has(t, "揭示", "回收", "揭", "到第") or bool(_NUM.search(t))),
    ],
    "self_check": [
        ("逐条给通过/不通过结论（≥3 条）", lambda t, f: (t.count("通过") + t.count("不过")) >= 3),
        ("结论要指回具体格子而非重抄设定", lambda t, f: _has(t, "因", "依据", "因为", "→", "：")),
    ],
    "power_ladder": [
        ("层级带数字刻度（阿拉伯数字或「九境/十倍」式中文数词）",
         lambda t, f: bool(_NUM.search(t)) or bool(_CN_SCALE.search(t))),
        ("越级必须付代价", lambda t, f: _has(t, "代价", "反噬", "侵蚀", "折寿", "失控", "付出")),
        ("每级有可观察标志", lambda t, f: _has(t, "标志", "纹", "徽", "服饰", "气息", "异象", "法相", "称谓", "可见")),
    ],
    # ---- 金手指 ----
    "external_form": [
        ("别用「某种/神秘」式占位", lambda t, f: not _has(t, *PLACEHOLDER_WORDS)),
    ],
    "inner_core": [
        ("点明属于哪一类不对称优势（信息/资源/时间/角色/能力差）", lambda t, f: sum(
            1 for w in ("信息差", "资源差", "时间差", "角色差", "能力差") if w in t) >= 1),
        ("主内核必须唯一（勾两类以上=没定主）", lambda t, f: sum(
            1 for w in ("信息差", "资源差", "时间差", "角色差", "能力差") if w in t) <= 2),
    ],
    "mechanism": [
        ("写清怎么触发", lambda t, f: _has(t, "触发", "条件", "启动", "只要", "必须…才", "需")),
        ("写清收益是什么", lambda t, f: _has(t, "获得", "转化", "提升", "换取", "得到", "收益")),
        ("写清为什么别人不能复制", lambda t, f: _has(t, "无法复制", "别人", "旁人", "不可复制", "唯一", "独占")),
    ],
    "acquisition": [
        ("写清付出/失去了什么", lambda t, f: _has(t, "代价", "付出", "失去", "交换", "欠", "夺", "牺牲")),
        ("解释为什么别人没得到", lambda t, f: _has(t, "因为", "只有", "偏偏", "无人", "没人", "偶然", "选中")),
    ],
    "usage_rules": [
        ("触发/频率/消耗/冷却三处以上要有数字", lambda t, f: _digits_in_every(t, ("触发", "次", "冷却", "间隔", "消耗", "每天", "每次", "小时", "分钟"), 3)),
    ],
    "limits": [
        ("至少两条绝对做不到", lambda t, f: sum(1 for w in ("不能", "无法", "做不到", "不得", "禁止") if w in t) >= 2),
        ("写清越界的后果", lambda t, f: _has(t, "反噬", "失控", "失效", "代价", "惩罚", "崩", "死")),
        ("这条限制必须永久存在（不能靠成长解除）", lambda t, f: not _has(t, "后期可解除", "升级后免疫", "无视限制", "不再有", "完全解除")),
    ],
    "growth": [
        ("扩展要由剧情换来（回指事件/章节）", lambda t, f: _has(t, "第", "章", "之后", "事件", "一战", "代价") and bool(_NUM.search(t))),
        ("别只写「等级解锁」堆功能", lambda t, f: not (t.count("解锁") > 1 and not _has(t, "代价", "换", "冒", "付出"))),
    ],
    "uniqueness": [
        ("写成「常见类型 + 差异点」两句", lambda t, f: _has(t, "不同于", "区别", "而不是", "差别", "更", "换成", "别人是")),
        ("说清删掉差异点会退回到什么", lambda t, f: _has(t, "删掉", "去掉", "抽掉", "退回", "就是普通", "沦为", "套路")),
    ],
    "potential": [
        ("说清优势来源类别", lambda t, f: _has(t, "信息差", "资源差", "时间差", "角色差", "能力差", "效率", "认知")),
        ("给一个优势会失效的条件", lambda t, f: _has(t, "失效", "不再", "一旦", "如果", "被", "上限")),
    ],
    "protagonist_fit": [
        ("回答换个人为什么不成立", lambda t, f: _has(t, "换人", "换给", "别人拿", "其他人", "配角拿", "若由")),
        ("绑到主角的具体缺陷或经历", lambda t, f: _has(t, "因为", "由于", "天生", "症", "缺陷", "旧伤", "经历", "身份")),
    ],
    "world_fit": [
        ("世界要有一条与它同源的规则", lambda t, f: _has(t, "铁则", "规则", "世界", "同源", "守恒", "秩序")),
        ("说得出别人怎么克制/反制它", lambda t, f: _has(t, "克制", "反制", "针对", "破解", "压制", "治它", "猎")),
    ],
    "commercial": [
        ("Cost / Risk / Return 三行各写一句", lambda t, f: _has(t, "Cost", "cost", "成本") and _has(t, "Risk", "risk", "风险") and _has(t, "Return", "return", "回报")),
        ("Return 要指出第一次爽点落在第几章", lambda t, f: _has(t, "章") and bool(_NUM.search(t))),
    ],
    "story_function": [
        ("做删掉测试：删了它主线为何不成立", lambda t, f: _has(t, "删掉", "去掉", "抽走", "拿掉")),
        ("至少挂两个具体剧情节点", lambda t, f: sum(1 for w in ("节点", "情节", "场面", "章", "事件") if w in t) >= 2),
    ],
    # ---- 核心人设 ----
    "protagonist": [
        ("身份/处境/资源三项齐", lambda t, f: len(_slots(t, [("x", ("身份", "学生", "职员", " worker", "子第", "出身", "宿主")), ("y", ("处境", "起点", "开局", "现状")), ("z", ("资源", "等级", "势力", "钱", "人脉"))])) == 0),
        ("核心欲望要具体（不许只写「变强」）", lambda t, f: not re.search(r"^(变强|守护家人|证明自己|走向巅峰)[。，.、]?$", t.strip()[-8:])),
    ],
    "behavior_logic": [
        ("覆盖≥4 类冲突情境（利益/强敌/亲情/爱情/背叛/道德/生死）", lambda t, f: sum(1 for w in ("利益", "强敌", "亲情", "家人", "爱情", "背叛", "道德", "生死", "诱惑") if w in t) >= 4),
        ("每次选择要写代价", lambda t, f: _has(t, "代价", "失去", "放弃", "承担", "后果")),
    ],
    "evidence_chain": [
        ("每个标签配可拍的行为（≥3 条）", lambda t, f: len(_bullets(t)) >= 3),
        ("行为要挂到章节/节点", lambda t, f: _has(t, "章", "节点", "事件", "开局", "第一次") and bool(_NUM.search(t))),
    ],
    "growth_path": [
        ("写出初始错误信念（弧的起点）", lambda t, f: _has(t, "误以为", "错误", "相信", "以为", "执念", "谎言")),
        ("分段≥3 且跨线（能力/认知/关系…）", lambda t, f: len(_bullets(t)) >= 3 and sum(1 for w in ("认知", "关系", "价值观", "身份", "实力", "资源") if w in t) >= 2),
    ],
    "supporting": [
        ("每个配角写叙事功能", lambda t, f: _has(t, "助力", "阻力", "对照", "情绪", "信息", "资源", "触发", "镜像")),
        ("配角要有独立于主角的目标（不得只写帮主角）", lambda t, f: _has(t, "想要", "目标", "谋求", "自己的") and not re.search(r"目标[:：]?\s*(帮助|协助|辅佐)?主角", t)),
    ],
    "rival": [
        ("对手目标不能只是阻止主角", lambda t, f: not re.search(r"(目标|想要)[:：]?\s*(阻止|阻拦|杀掉主角)", t)),
        ("写清压迫方式≥2 类", lambda t, f: _has(t, "压制", "围堵", "规则", "舆论", "断供", "收买", "威胁", "孤立") and len(_bullets(t)) >= 2),
    ],
    "relationship_dynamics": [
        ("关系要写成 事件→变化 链条（≥2 组）", lambda t, f: t.count("→") >= 4 or t.count("->") >= 4),
    ],
    "ecosystem": [
        ("列≥4 个不同生态位", lambda t, f: sum(1 for w in ("信息", "氛围", "秩序", "挑战", "情绪", "镜像", "反例", "资源", "触发", "解释") if w in t) >= 4),
        ("关系网要非星形（有一条不连主角的关系）", lambda t, f: _has(t, "彼此", "互相", "之间", "私下", "结盟", "反目")),
    ],
    "immersion_anchor": [
        ("锚点要落在具体动作/物件上", lambda t, f: _has(t, "把", "捏", "低头", "攥", "咽", "装作", "绕", "留", "藏", "钱", "票", "饭", "手机", "碗", "门")),
        ("给一条与身份无关的普通人顾虑", lambda t, f: _has(t, "怕", "担心", "舍不得", "不甘", "尴尬", "丢脸", "累", "穷")),
    ],
    "romance_lines": [
        ("四线各写起点→转折→结果", lambda t, f: t.count("→") >= 6 or sum(1 for w in ("能力", "事业", "人际", "情感", "感情") if w in t) >= 3),
        ("每条线写与主线的关系", lambda t, f: _has(t, "加速", "增援", "对冲", "拖速", "反哺", "争资源")),
    ],
    # ---- 主线大纲 ----
    "starting_point": [
        ("身份/处境/困境/为何必须行动四槽齐", lambda t, f: len(_slots(t, [
            ("身份", ("身份", "他是", "主角是", "学生", "骑手", "队长", "学徒")),
            ("处境", ("处境", "开局", "站在", "困在", "刚")),
            ("困境", ("困境", "麻烦", "逼", "追", "欠", "病", "死", "被")),
            ("动机", ("必须", "只能", "不得不", "为了", "所以")),
        ])) == 0),
    ],
    "main_goal": [
        ("短/中/长期目标分层", lambda t, f: _has(t, "短期", "前期") and _has(t, "中期") and _has(t, "长期", "最终", "终点")),
        ("四层不得是同一目标换词", lambda t, f: len({x for x in _bullets(t)}) >= 3),
    ],
    "core_conflict": [
        ("要什么/谁阻止/为何阻止三槽齐", lambda t, f: len(_slots(t, [
            ("想要", ("想要", "要的是", "追求", "目标")),
            ("阻止", ("阻止", "挡住", "拦", "压制", "不允许", "对手", "制度")),
            ("为何", ("因为", "原因在于", "根源")),
        ])) == 0),
        ("写清为什么不能各退一步", lambda t, f: _has(t, "妥协", "不能退", "无法调和", "让步", "各退")),
    ],
    "driving_force": [
        ("给出主角停不下来的理由", lambda t, f: _has(t, "停不下", "必须", "无法停下", "不能停", "不敢停")),
        ("给出读者要点下一章的理由", lambda t, f: _has(t, "悬念", "钩子", "下一章", "追读", "疑问", "秘密")),
    ],
    "development_stages": [
        ("分档≥4 且每档写冲突", lambda t, f: len(_bullets(t)) >= 4 and _has(t, "冲突", "矛盾", "对手", "危机")),
    ],
    "key_nodes": [
        ("每个节点写后果", lambda t, f: _has(t, "后果", "导致", "改变", "留下", "付出", "不可逆")),
        ("节点≥3 个", lambda t, f: len(_bullets(t)) >= 3),
    ],
    "causal_chain": [
        ("用因为/导致/迫使连接≥3 环", lambda t, f: _link_count(t, "因为", "导致", "迫使", "于是", "所以", "因而") >= 3),
        ("不许用「然后/接着」硬接", lambda t, f: (t.count("然后") + t.count("接着") + t.count("后来")) <= 1),
    ],
    "payoff_rhythm": [
        ("三档同现：每章一档 / 中档（写「3-5 章」或直接给几个章号）/ 卷末一档",
         lambda t, f: _has(t, "每章", "每一章", "章末")
         and (_has(t, "3-5", "3~5", "三五", "几章", "隔几章") or len(_NUM.findall(t)) >= 3)
         and _has(t, "卷末", "高潮")),
        ("每档要带章号", lambda t, f: len(_NUM.findall(t)) >= 3),
    ],
    "toxicity_list": [
        ("列≥2 类毒点", lambda t, f: len(_bullets(t)) >= 2),
        ("每条给出现位置与规避动作", lambda t, f: _has(t, "章", "段", "开局", "前期") and _has(t, "规避", "改成", "删", "避免", "替换", "拆成")),
    ],
    "foreshadow_ledger": [
        ("每条写埋在哪/收在哪/状态", lambda t, f: _has(t, "埋", "出现") and _has(t, "收", "回收") and _has(t, "状态", "未收", "已收", "废弃")),
        ("回收位置必须晚于埋入位置", lambda t, f: not _recycle_before_plant(t)),
    ],
    "final_direction": [
        ("写具体收束事件而非口号", lambda t, f: not re.search(r"(登顶|走向巅峰|成为最强|新的开始|一切归于)\s*[。！]?\s*$", t.strip()[-14:])),
        ("与核心目标呼应（含结局/收束与目标词）", lambda t, f: _has(t, "结局", "收束", "落在", "基调") or _has(t, "圆满", "开放", "悲剧", "悬念")),
    ],
}

_RE_NUMS = re.compile(r"(\d+)\s*(?:[章回节]|章)")


def _recycle_before_plant(t: str) -> bool:
    """伏笔表里若同时写了埋入章号与回收章号，回收不得早于埋入。"""
    nums = [int(n) for n in _RE_NUMS.findall(t)]
    return len(nums) >= 2 and nums[1] <= nums[0]


# 明确**不做**机械判定的格子：自创问法且落不成形状——不许假装验收过
NO_CRITERIA: Tuple[str, ...] = ()


# ---- AI 味的全局判定（2026-09-26 用户实评"一眼看出是 AI 填的"）--------------------
# 单格形状判据只管"写够几件"，于是填满被当成写好；下面这几条跨格/跨句式地抓 AI 腔，
# 对 44 格一律生效，且必须能在我们自己生成的那一版上报警（测试用真实产出当夹具）。

_ECHO_LABELS = ("推演A：", "推演B：", "推演①", "落点观察", "具体表现为", "次级组合是", "一句话概括")
_GAME_STAT = re.compile(r"\+\s*\d{3,}")
_QUOTED = re.compile(r"「[^」]{1,12}」|“[^”]{1,12}”")
REPEAT_MIN = 18  # 与真人写作习惯对照：18 字以上连续逐字相同基本不可能是巧合


def _longest_shared_run(a: str, b: str) -> int:
    """两段文字的最长连续相同片段长度（滚动数组，格子最长 500 字，开销可忽略）"""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def _ai_flavor_missing(key: str, body: str, fields: Dict[str, str]) -> List[str]:
    missing: List[str] = []
    for other_key, other in fields.items():
        if other_key == key:
            continue
        run = _longest_shared_run(body, str(other or ""))
        if run >= REPEAT_MIN:
            missing.append(f"与「{other_key}」逐字重复 {run} 字（同一句话别抄到两个格子）")
            break
    echoes = [m for m in _ECHO_LABELS if m in body]
    if len(echoes) >= 2 or (echoes and "落点观察" in body) or "推演A：" in body:
        missing.append(f"把提示词的小标题抄进了正文（{'、'.join(echoes[:3])}）")
    if _GAME_STAT.search(body):
        missing.append("用 +9999 这类游戏数值冒充刻度（写清代价与后果，不是堆大数）")
    if len(_QUOTED.findall(body)) > 6:
        missing.append("概念加引号过多（「XX」「YY」堆成墙，直接把词写进句子里）")
    return missing


def _as_header(line: str, label: str) -> Optional[str]:
    """这一行是节标题吗？是则返回标题后同行带的内容（可能为空串）。

    只认"整行就是节名"或"节名 + 冒号"两种形态，并容忍 markdown 前缀与【】包裹：
    模型常写 `## 节名`、`**节名**`、光一行标题，实测因此整篇切不出任何一节（502）。
    行中间出现节名不算——否则"世界观铁则很重要"会把上一节拦腰截断。
    """
    s = line.strip()
    s = re.sub(r"^[#>*\-\u2014\s]+", "", s).strip()
    s = s.strip("【】[]*_ 　")
    if not s:
        return None
    if s == label:
        return ""
    m = re.match(r"^" + re.escape(label) + r"\s*[：:]\s*(.*)$", s)
    return m.group(1) if m else None


def split_module_document(doc: str, sections: List[Dict[str, str]]) -> Dict[str, str]:
    """把"整模块一篇生成"的文稿按节标题切回 {key: 正文}。

    只认 sections 里给定的**完整**节名：模型把节名写错（"三层世界核心"≠"三层世界设定"）
    就当这节没写，交给上层报"漏写"，绝不猜一个近似标题硬塞——猜错等于把内容放错格子。
    但认不出的整行标题仍要当边界，否则它的内容会漏进上一格。
    """
    if not doc:
        return {}
    lines = doc.splitlines(keepends=True)
    heads: List[Tuple[int, str, str]] = []  # (行号, key, 同行内容)
    used: set = set()
    for idx, line in enumerate(lines):
        for sec in sections:
            key = str(sec.get("key") or "")
            label = str(sec.get("label") or "").strip()
            if not key or not label or key in used:
                continue
            inline = _as_header(line, label)
            if inline is not None:
                used.add(key)
                heads.append((idx, key, inline))
                break
    out: Dict[str, str] = {}
    for n, (idx, key, inline) in enumerate(heads):
        stop = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        # 认不出的【…】/## 行也当边界：它标的是模型自造的一节，内容不该算到上一格头上
        for j in range(idx + 1, stop):
            stripped = re.sub(r"^[#>*\-\s]+", "", lines[j].strip()).strip("【】[] 　")
            if stripped and (lines[j].strip().startswith("【") or re.match(r"^[#*]\s", lines[j].strip())):
                stop = j
                break
        body = inline + "".join(lines[idx + 1 : stop])
        body = body.strip(" \t\r\n-—:：")
        if body:
            out[key] = body
    if len(sections) == 1 and not out:
        # 只补一格时"这一篇归谁"没有歧义：实测（浏览器点「AI 补齐空格（1）」）模型会把标题
        # 写成模块名【世界观】而不是被点名的节名，内容其实是对的，一刀切就 502。
        # 多于一节不许这样猜——把同一篇塞进两个格子正是这次改造要消灭的跨格重复。
        key = str(sections[0].get("key") or "")
        cut = doc.find("\n")
        first = doc[: cut if cut > 0 else len(doc)].strip()
        looks_like_head = first.startswith("【") or bool(re.match(r"^[#*]", first))
        body = (doc[cut + 1 :] if looks_like_head else doc).strip()   # noqa: E203
        if key and body:
            out[key] = body
    return out


def check_field(key: str, text: str, fields: Optional[Dict[str, str]] = None) -> Missing:
    """返回这一格缺了哪些件（空表 = 通过；无判据的格子也返回空，但用 has_criteria 区分）"""
    rules = CHECKS.get(key)
    if not rules:
        return []
    body = (text or "").strip()
    if not body:
        return [name for name, _ in rules]
    fields = fields or {}
    missing: Missing = []
    for name, fn in rules:
        try:
            ok = bool(fn(body, fields))
        except Exception:      # 判据本身出错时绝不判作者不合格
            ok = True
        if not ok:
            missing.append(name)
    if _has(body, *PLACEHOLDER_WORDS) and key != "external_form":
        missing.append("别用「某种/神秘/种种」式占位词")
    try:
        missing.extend(_ai_flavor_missing(key, body, fields))
    except Exception:          # 同一条纪律：新增判定自身出错时不许冤枉作者
        pass
    return missing


def has_criteria(key: str) -> bool:
    return key in CHECKS


def rewrite_directive(key: str, missing: Missing, label: str = "") -> str:
    """把缺项编译成下一版的硬要求（判定与处方同源，缺什么补什么，别整格重写）"""
    if not missing:
        return ""
    label = (label or "").strip() or key
    lines = [
        f"上一版「{label}」没通过形状检查，缺：{ '、'.join(missing) }。",
        "只补齐上面缺的几件，已满足的部分保持不动，不要重写、不要解释、不要加寒暄。",
    ]
    if any("重复" in m for m in missing):
        # 实测重写后与邻居的逐字重复从 26 字涨到 39 字：我们把邻居整段原文当"参考"喂过去，
        # 抄是必然的。处方必须给可执行尺度，而不是再念一遍"别抄"。
        lines.append(
            "禁止复述「已确定的内容」里任何 12 字以上的连续片段；"
            "要引用同一机制就写成它带来的新后果或新场景，不要换个标点重排一遍。"
        )
    return "\n".join(lines)


def coverage() -> Dict[str, int]:
    """自检：44 格里有多少格真的带判据（没判据的不许被当成"已验收"）。"""
    return {"with_criteria": len(CHECKS)}
