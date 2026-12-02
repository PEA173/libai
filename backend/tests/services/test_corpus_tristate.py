# -*- coding: utf-8 -*-
"""T-080：没有榜单语料时，判据必须说"未检查"，不许静默放行也不许印伪数据。

背景（T-077 实测）：conftest 曾把 CRAWLER_DB_PATH 指到一个没人创建的文件，这和
"全新安装、用户还没扫过榜"是同一种状态。产品在这个状态下有 5 处失真：
  · _title_rate 返回 1.0 → 语义正好等于"榜上都有先例"，文艺腔/异源判据全部放行；
  · load_profile 恒 None → generation_brief 恒空（提示词注入整块消失）+ 游戏化整族不判；
  · _board_english_terms 恒空 → 榜上真在用的 galgame/debuff 被误判英文残留；
  · _calc_voice_rate 返回 0.0 → 缺陷文案印出"榜上 0 条简介正文只有 0 条（0.00%）"，
    把"没数据"说成"现场实测"。
本文件的每一条都在钉住三态：可用 → 正常判定；不可用 → 明确"未检查"。
"""
import pytest

from app.services.commercial_benchmark import (
    CORPUS_UNAVAILABLE,
    _board_english_terms,
    _calc_voice_rate,
    _title_rate,
    board_corpus_status,
    corpus_evidence,
    generation_brief,
    intro_defect_report,
    intro_defects,
    soul_defect_report,
)

# 含讲述腔词与英文词的简介（真成品节选写法）
DRAFT = "【都市】 他穿越到了galgame的世界里，故事讲述了林默一路变强的过程。"


# ---------- 有语料：三态必须是"可用"，判据照常工作 ----------

def test_有语料时状态为可用并带样本量(board_corpus_path):
    st = board_corpus_status()
    assert st["available"] is True, st
    assert st["sample_titles"] > 2000 and st["sample_intros"] > 2000, st
    assert corpus_evidence()["available"] is True
    assert _title_rate("时光") is not None
    assert _board_english_terms() is not None


def test_有语料时brief不是占位的未生成说明(board_corpus_path):
    brief = generation_brief("都市高武", kind="title")
    assert "未生成" not in brief, brief[:200]
    assert "在榜实测形状" in brief


# ---------- 无此料：四处失真逐一钉住 ----------

def test_无语料时书名命中率不许返回1_0(no_board_corpus):
    """1.0 的语义是"榜上都有先例"——它会让文艺腔/异源判据把每条书名都放行。"""
    assert board_corpus_status()["available"] is False
    assert _title_rate("时光") is None, "无榜单书名时命中率必须是 None（未检查），不是 1.0"
    rep = soul_defect_report("都市高武", "时光里的旧书店")
    assert not any("文艺腔" in d for d in rep["defects"]), rep
    assert any(u["check"] == "文艺腔" for u in rep["unchecked"]), rep
    assert rep["checked_all"] is False


def test_无语料时generation_brief要标记未生成而不是空串(no_board_corpus):
    """空串在上游是"正常值"：形状清单整块消失，模型和用户都看不出少了参照。"""
    brief = generation_brief("都市高武", kind="intro")
    assert brief.strip(), "无榜数据时仍返回空串＝静默失效"
    assert "未生成" in brief and "未生成" in brief.splitlines()[0]
    assert "%" not in brief.splitlines()[0], "未生成说明里不许夹带任何百分比"
    assert CORPUS_UNAVAILABLE in brief


def test_无语料时讲述腔不许产出伪百分比(no_board_corpus):
    """原来的 0.0 会被文案算成"榜上 0 条简介正文只有 0 条（0.00%）"——伪实测。"""
    assert _calc_voice_rate("故事讲述", None) is None
    rep = intro_defect_report(DRAFT, category="")
    joined = "".join(rep["defects"])
    assert "0.00%" not in joined and "榜上 0 条" not in joined, rep["defects"]
    assert any(u["check"] == "讲述腔" for u in rep["unchecked"]), rep
    # 兼容入口也不许把伪数据放出去
    assert "0.00%" not in "".join(intro_defects(DRAFT))


def test_无语料时英文白名单为空不许判英文残留(no_board_corpus):
    """空集合的语义是"榜上一个英文词都没用过"——galgame/debuff 会被逐条误杀。"""
    assert _board_english_terms() is None, "无简介语料时必须 None（未检查），不是空集合"
    rep = intro_defect_report(DRAFT)
    assert not any("英文残留" in d for d in rep["defects"]), rep["defects"]
    assert any(u["check"] == "英文残留" for u in rep["unchecked"]), rep


def test_无语料时未传分类也要记一条未检查(no_board_corpus):
    """游戏化那条靠本分类先例放行；没有先例就不许说"已经查过"。"""
    rep = intro_defect_report("【无系统】他在末世里收割人心。", category="")
    assert any(u["check"] == "游戏化" for u in rep["unchecked"]), rep["unchecked"]


def test_无语料时异源词不许拿空白先例当零先例(no_board_corpus):
    """precedent 恒空时原来的写法把所有 IT 词都判成出戏——那是假红。"""
    rep = soul_defect_report("传统玄幻", "解析面板")
    assert not any("异源词" in d for d in rep["defects"]), rep["defects"]
    assert any(u["check"] == "异源词" for u in rep["unchecked"]), rep


def test_无语料时全榜证据要自报没数据(no_board_corpus):
    ev = corpus_evidence()
    assert ev["available"] is False
    assert ev["sample_titles"] == 0
