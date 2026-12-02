"""T-062：孵化上下文必须是「双向」的 —— 任何一步都能看到其它步骤（含后续步骤）已填的内容。

回归的是这两个真实问题：
1. 只有 world/gold_finger/characters/outline 四个框架阶段进上下文，
   创作来源 / 分类 / 书名简介里填的东西根本不进；
2. 生成书名时把其它阶段的字段整段丢弃（只留 TITLE_KEYS），
   用户觉得"改书名"这一步与前面填的内容无关。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.api.incubate import _ctx_text


def _ctx(stage_contents=None, ai_content=None, blueprint=None, sources_text=""):
    return SimpleNamespace(
        stage_contents=stage_contents or {},
        ai_content=ai_content or {},
        blueprint=blueprint or {},
        sources_text=sources_text,
    )


def test_后续步骤已填内容会进前序步骤的上下文():
    """生成「世界观」时，后面的大纲已经填了 —— 必须能看到。"""
    ctx = _ctx(stage_contents={
        "outline": {"fields": {"core_conflict": "主角与宗门的三次对决", "payoff_rhythm": "每 3 章一次"}},
    })
    text = _ctx_text(ctx, "world")
    assert "主线大纲" in text
    assert "主角与宗门的三次对决" in text


def test_当前步骤自己的内容不回灌():
    """避免模型回炒自己的稿子。"""
    ctx = _ctx(stage_contents={"world": {"fields": {"iron_rules": "灵气不可外借"}}})
    text = _ctx_text(ctx, "world")
    assert "灵气不可外借" not in text


def test_非框架阶段的内容也要进上下文():
    """创作来源/分类/书名简介不在四框架里，旧实现完全不收。"""
    ctx = _ctx(
        stage_contents={
            "source": {"draft": "我想写一个无限流开局杀的故事"},
            "category": {"fields": {"channel": "男频", "category": "科幻"}},
        },
        blueprint={"genre": "男频-科幻"},
    )
    text = _ctx_text(ctx, "outline")
    assert "无限流开局杀" in text
    assert "男频" in text


def test_书名阶段不再整段丢弃其它阶段字段():
    ctx = _ctx(stage_contents={
        "world": {"fields": {"core_variable": "灵石即寿命", "iron_rules": "不可逆天改命", "misc": "额外设定甲乙丙"}},
    })
    text = _ctx_text(ctx, "title")
    # 主键全量
    assert "灵石即寿命" in text
    # 非主键也要有摘要，不能被整段丢掉
    assert "额外设定甲乙丙" in text


def test_AI生成但未采纳的内容也会进上下文():
    ctx = _ctx(ai_content={"characters": {"generated": "主角：陈默，冷面毒舌，前朝遗孤"}})
    text = _ctx_text(ctx, "world")
    assert "陈默" in text


# ===== 事实表（硬约束层，T-067）=====

def test_事实表用禁令措辞而非参考措辞():
    ctx = _ctx(
        blueprint={"title": "谎言纪元", "genre": "男频-废土"},
        stage_contents={
            "characters": {"fields": {"protagonist": "「陈默」，冷面毒舌"}},
            "world": {"fields": {"core_variable": "灵石即寿命", "iron_rules": "不可逆天改命"}},
            "outline": {"fields": {"core_conflict": "与宗门三次对决", "foreshadow_ledger": "第1章玉佩第40章回收"}},
        },
    )
    text = _ctx_text(ctx, "gold_finger")
    assert "<fact_sheet>" in text and "</fact_sheet>" in text
    assert "《谎言纪元》" in text
    assert "陈默" in text
    assert "灵石即寿命" in text
    assert "第1章玉佩第40章回收" in text
    # 硬约束措辞：这是与"参考资料"式注入的本质区别
    assert "禁止改名" in text
    assert "不得另起人物" in text
    assert "一律作废" in text


def test_事实表排在上下文最前面():
    ctx = _ctx(
        blueprint={"genre": "男频-废土"},
        stage_contents={"characters": {"fields": {"protagonist": "「陈默」"}}},
    )
    text = _ctx_text(ctx, "outline")
    assert text.index("<fact_sheet>") < text.index("分类与标签："), "事实表必须在最前，否则会被后文冲淡"


def test_事实表不含当前阶段自己的草稿():
    """正在改的东西还没定，不能反过来约束自己。"""
    ctx = _ctx(stage_contents={
        "world": {"fields": {"iron_rules": "正在改的铁则-不该出现在事实表"}},
        "characters": {"fields": {"protagonist": "「陈默」"}},
    })
    text = _ctx_text(ctx, "world")
    sheet = text.split("</fact_sheet>")[0]
    assert "正在改的铁则" not in sheet
    assert "陈默" in sheet


def test_什么都没填时不产生空事实表():
    text = _ctx_text(_ctx(), "world")
    assert "<fact_sheet>" not in text


def test_只有分类时事实表仅含分类与一致性要求():
    """分类也是已定事实，所以事实表存在是**正确**的；只是不该凭空长出别的行。"""
    text = _ctx_text(_ctx(blueprint={"genre": "男频-科幻"}), "world")
    sheet = text.split("</fact_sheet>")[0]
    assert "<fact_sheet>" in text
    assert "分类：男频-科幻" in sheet
    assert "主要角色" not in sheet
