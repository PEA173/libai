import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.guards.prose_checks import (
    check_cliche_density, check_sentence_rhythm, check_defensive_exposition,
    scan_redline, submission_precheck, model_change_warning)

CLICHE = ("他嘴角勾起，眸光一闪，深吸一口气。空气仿佛凝固，落针可闻。"
          "与此同时，她瞳孔一缩，心头一震。话音刚落，寒意涌上。") * 3
CLEAN = "他把碗推过去。吃。女孩摇头，筷子在桌上滚了两圈停住。门外有人喊价，"
CLEAN = (CLEAN + "三文一斤，喊得比昨天急。她站起来，椅子腿刮地，刺耳。") * 4
UNIFORM = "。".join(["他走进房间里面看着窗外远处的山峰和河流"] * 16) + "。"
EXPLAIN = ("因为这套规则之所以如此，是因为当年定下规矩的人考虑了很多，"
           "也就是说任何人动手之前都要先弄清楚原理是什么，事实上这意味着"
           "冲突双方都必须遵守，换句话说规则是不可逾越的，要知道历史上"
           "曾经有人因为不懂这个原因而吃过大亏，所以大家都格外谨慎小心。\n"
           "他怒喝一声，拔剑反击，两人当场翻脸对峙。") * 2


def test_cliche_density_fail_with_evidence():
    r = check_cliche_density(CLICHE)
    assert r["status"] == "fail" and r["per_2000"] > 3 and r["evidence"]
    assert check_cliche_density(CLEAN)["status"] == "pass"


def test_sentence_rhythm_uniform_fail():
    assert check_sentence_rhythm(UNIFORM)["status"] in ("fail", "warning")
    assert check_sentence_rhythm("短。")["status"] == "insufficient"


def test_defensive_exposition_flagged():
    r = check_defensive_exposition(EXPLAIN)
    assert r["status"] in ("warning", "fail") and r["flagged"]
    assert "semantic_note" in r


def test_redline_and_precheck():
    assert scan_redline("这里有制毒教程")["status"] == "fail"
    chapters = [{"chapter_number": 1, "title": "起", "content": CLICHE},
                {"chapter_number": 3, "title": "起", "content": "短"}]
    rep = submission_precheck(chapters, known_names=["林峰", "林锋", "不存在的人"])
    assert rep["summary"]["fail"] >= 1
    assert rep["cross_review"]["available"] is False  # 无第二模型明示降级
    checks = {c["check"]: c for c in rep["checks"]}
    assert checks["chapter_links"]["status"] == "fail"
    assert checks["ending_closure"]["status"] == "manual_required"
    assert checks["structure_collision_selfcheck"]["status"] == "manual_required"


def test_model_change_warning_once():
    assert model_change_warning("a", "b")["warn"] is True
    assert model_change_warning("a", "b", already_warned=True)["warn"] is False
    assert model_change_warning("a", "a")["warn"] is False
