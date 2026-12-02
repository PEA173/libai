import pytest
from app.services.creative_engine import TensionAnalyzer, TensionLevel


def test_tension_multidimensional_metrics():
    analyzer = TensionAnalyzer()
    # 动作激烈的战斗场景
    battle_text = (
        "剑气纵横三万里，一剑光寒十九洲！林云拔剑暴起，剑锋撕裂虚空，"
        "直刺黑袍人的咽喉！轰！两股狂暴的力量在半空激战交锋，鲜血飞溅！"
        "“你休想得逞！”林云怒吼，杀意彻底沸腾，生死决战一触即发！"
        "然而就在此时，虚空深处竟传来一道令人心悸的冷笑？"
    )

    point = analyzer.analyze_chapter_tension(battle_text)
    assert point.tension >= 70
    assert point.conflict_density > 0
    assert point.dialogue_ratio > 0
    assert point.hook_strength >= 60  # 章尾悬念触发
    assert point.pacing_score >= 50


def test_tension_quiet_scene():
    analyzer = TensionAnalyzer()
    # 悠闲的日常场景
    peaceful_text = (
        "春风和煦，阳光正好。林云坐在庭院树荫下悠闲品茶，"
        "偶尔抬头赏月，与身旁的师弟闲聊几句日常琐事。"
        "修行之道，一张一弛，打坐冥想之后，身心格外宁静安详。"
    )

    point = analyzer.analyze_chapter_tension(peaceful_text)
    assert point.tension <= 45
    assert point.conflict_density == 0.0


def test_tension_curve_includes_objective_metrics():
    analyzer = TensionAnalyzer()
    chapters = [
        {"chapter": 1, "content": "日常修炼，打坐休息，闲聊品茶。"},
        {"chapter": 2, "content": "强敌杀来！轰！拔剑决战，生死搏杀，鲜血染红长空！突破！"},
    ]

    curve = analyzer.generate_tension_curve(chapters)
    assert len(curve) == 2
    assert "pacing_score" in curve[0]
    assert "dialogue_ratio" in curve[0]
    assert "conflict_density" in curve[0]
    assert "hook_strength" in curve[0]
    assert curve[1]["tension"] > curve[0]["tension"]
