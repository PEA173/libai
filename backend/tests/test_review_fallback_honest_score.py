"""审稿本地兜底分数诚实口径 + 模型队列登记（2026-12-21 第2批）。

旧版：三维从 100 起扣，没检出问题 = 100 分，红线词不查不扣。
新版：上限 75 参考分（不是模型审稿分），红线命中扣分并列词。
"""
from app.core import model_queue
from app.services.unified_review_service import RULE_SCORE_CAP, UnifiedReviewService

CLEAN = (
    "门撞开了。老周拎着半壶冷酒。\n"
    "“人跑了？”掌柜连眼皮都没抬。\n"
    "“跑得连鞋都没穿。”老周往长凳上一坐，“城南码头刚封了口子。”\n"
    "窗外风卷着砂砾。掌柜推开账本：“天亮前带回来。”"
)


def test_fallback_score_capped_at_75_not_100():
    audit = UnifiedReviewService.run_deterministic_audit(CLEAN)
    assert audit["overall_score"] is not None
    assert audit["overall_score"] <= RULE_SCORE_CAP == 75


def test_redline_hits_deduct_and_are_listed():
    clean = UnifiedReviewService.run_deterministic_audit(CLEAN)
    dirty = UnifiedReviewService.run_deterministic_audit(
        CLEAN + "\n他听说有人在搞网络赌博平台和洗钱渠道。"
    )
    assert dirty["redline_penalty"] == 28
    assert {h["word"] for h in dirty["redline_hits"]} == {"网络赌博平台", "洗钱渠道"}
    assert dirty["overall_score"] < clean["overall_score"] - 15
    report = UnifiedReviewService.build_structured_report(
        dirty, "review_chief_editor", 1
    )
    assert "网络赌博平台" in report and "上限 75" in report
    assert "不是模型审稿分" in report


def test_model_queue_register_snapshot_finish():
    assert model_queue.snapshot() == []
    with model_queue.tracked("导入识别（全书设定抽取）"):
        snap = model_queue.snapshot()
        assert len(snap) == 1
        assert snap[0]["label"] == "导入识别（全书设定抽取）"
        assert snap[0]["elapsed_seconds"] >= 0
    assert model_queue.snapshot() == []
