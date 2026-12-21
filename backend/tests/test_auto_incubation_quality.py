"""全自动孵化每步质检门：不合格必须判出，供前端自动重生成/明示降级。"""
from app.api.incubate import _stage_quality


def test_world_thin_fields_fail():
    q = _stage_quality("world", {"fields": {"cognition": "x" * 30}})
    assert not q["passed"] and q["degraded"]
    assert any("必填格" in i for i in q["issues"])


def test_world_complete_passes():
    fields = {k: "设定内容" * 10 for k in
              ("cognition", "core_variable", "iron_rules", "three_layers",
               "rule_story_binding", "protagonist_binding", "society_life")}
    assert _stage_quality("world", {"fields": fields})["passed"]


def test_title_no_recommended_fails():
    q = _stage_quality("title", {"candidates": [{"title": "x", "recommended": False}]})
    assert not q["passed"]


def test_intro_defects_fail():
    q = _stage_quality("intro", {"text": "x" * 150, "intro_defects": ["讲述腔"]})
    assert not q["passed"]


def test_degraded_flag_fails():
    q = _stage_quality("outline", {"degraded": True, "fields": {}})
    assert not q["passed"]
