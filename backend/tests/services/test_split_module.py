"""整模块一篇生成后的切分逻辑

为什么换成这个架构（2026-09-26 两轮重写实测）：
- 逐格独立生成不收敛：44 格问的本来就是同一批世界事实，每格都会自己重述一遍。
  把邻居原文从 160 字压到 24 字防抄，重复反而从 26-39 字涨到 118-125 字，4 格 0 过。
- 判定只能发现重复；消除重复需要"同一篇里前面已经说过"这个视野，
  只有整模块一次生成才天然具备。

本文件只管切分这一步的纯本地逻辑，不碰模型调用。
"""
from app.services.field_shape import split_module_document

SECTIONS = [
    {"key": "cognition", "label": "世界认知核心"},
    {"key": "iron_rules", "label": "世界观铁则"},
    {"key": "three_layers", "label": "三层世界设定"},
]

NL = chr(10)


def test_按标记切出每节正文():
    doc = NL.join([
        "【世界认知核心】",
        "江城人信一句话：拳头硬才有资格讲道理。",
        "【世界观铁则】",
        "1. 被遗忘即气血归零；违者废人一个。",
        "2. 关注度可折成修为，若透支则反噬。",
        "【三层世界核心】",
        "核心层是武馆，扩展层是黑市。",
    ])
    out = split_module_document(doc, SECTIONS)
    assert set(out) == {"cognition", "iron_rules"}  # 第三节标题写错，不该被硬塞
    assert "拳头硬才有资格讲道理" in out["cognition"]
    assert "被遗忘即气血归零" in out["iron_rules"]
    assert "【" not in out["iron_rules"], "标记本身不该留在正文里"
    assert "核心层是武馆" not in out["iron_rules"], "认不出的节标题也必须当边界，否则内容串格"


def test_冒号写法也要认得():
    doc = NL.join(["世界认知核心：江城人只认拳头。", "", "世界观铁则：1. 被遗忘即死，违者清零。"])
    out = split_module_document(doc, SECTIONS)
    assert "江城人只认拳头" in out.get("cognition", "")
    assert "被遗忘即死" in out.get("iron_rules", "")


def test_漏写的节返回空而不是编一段():
    doc = NL.join(["【世界认知核心】", "江城人只认拳头。"])
    out = split_module_document(doc, SECTIONS)
    assert out["cognition"]
    assert out.get("iron_rules", "") == ""
    assert out.get("three_layers", "") == ""


def test_完全认不出结构时返回空表让上层报错():
    doc = "这个世界很复杂，有很多势力和规则，总之打打杀杀。"
    assert split_module_document(doc, SECTIONS) == {}


def test_markdown_标题与加粗也要认得():
    doc = NL.join([
        "## 世界认知核心",
        "江城人只认拳头，弱者让路。",
        "",
        "**世界观铁则**",
        "1. 被遗忘则气血归零，违者成废人。",
        "2. 关注度可折修为，透支则反噬。",
        "3. 世家掌播报渠道，违者追杀。",
    ])
    out = split_module_document(doc, SECTIONS)
    assert "江城人只认拳头" in out.get("cognition", ""), out
    assert "被遗忘则气血归零" in out.get("iron_rules", ""), out


def test_裸标题独占一行也要认得():
    doc = NL.join([
        "世界认知核心",
        "江城人只认拳头。",
        "",
        "世界观铁则",
        "1. 被遗忘即死，违者清零；2. 透支则反噬，若滥用则废。",
    ])
    out = split_module_document(doc, SECTIONS)
    assert out.get("cognition"), out
    assert out.get("iron_rules"), out


def test_行中间的词不算节标题():
    """"世界观铁则很重要"这种句子不该被当分节标题，否则会把上一节拦腰截断"""
    doc = NL.join(["世界认知核心", "江城人只认拳头，世界观铁则很重要。"])
    out = split_module_document(doc, SECTIONS)
    assert out.get("cognition", "").startswith("江城人只认拳头")
    assert "iron_rules" not in out, out


# ===== 只补 1 格时的标题写法（2026-09-26 20:52 浏览器实测 502 原文）=====
# 界面点「AI 补齐空格（1）」→ 模型交回的第一行是「【世界观】」（模块名），
# 不是被点名的那一节「力量层级与升级刻度」→ 切不出任何节 → 502。
# 内容其实写对了，是"只有一节时标题该写什么"没说清楚。


def test_只要一节时拿模块名当标题也要认得出来():
    doc = NL.join([
        "【世界观】",
        "初醒、凝晶、通脉、镇岳共九个层级，相邻约十倍落差，越级须付威名值翻倍的代价。",
    ])
    out = split_module_document(doc, [{"key": "power_ladder", "label": "力量层级与升级刻度"}])
    assert list(out) == ["power_ladder"], out
    assert "九个层级" in out["power_ladder"], out
    assert not out["power_ladder"].lstrip().startswith("【世界观】"), out


def test_多节请求时认不出节名不许把整篇塞给其中一格():
    """只有一节时才允许"整篇即此节"；两节以上猜错归属会把同一篇抄进两个格子，
    正是这次改造要消灭的那种跨格重复。"""
    doc = NL.join(["【世界观】", "一大段没有分节标题的混合正文。"])
    out = split_module_document(doc, [
        {"key": "cognition", "label": "世界认知核心"},
        {"key": "iron_rules", "label": "世界观铁则"},
    ])
    assert out == {}, out
