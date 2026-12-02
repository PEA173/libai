"""漫剧内容自动化的纯函数测试（0 token，不碰 LLM、不碰数据库）

重点是负控制：折算锚点被写错、类别名拼错时，必须**报错**而不是静默给出一个看似合理的数。
"""

import math

import pytest

from app.services.drama.adaptation import (
    CANDIDATE_EPISODE_SECONDS,
    CHARS_PER_SCREEN_SECOND,
    CATEGORY_WEIGHTS,
    DEFAULT_SPEECH_CPS,
    STORY_GRAPH_SCHEMA,
    build_category_chars,
    build_beat_windows,
    build_episode_candidates,
    count_dialogue_chars,
    estimate_runtime,
    estimate_speech_seconds,
    line_speech_seconds,
    normalize_category_ratio,
    render_script_body,
    scene_stats,
    strip_punct,
    validate_script_lines,
)

# 一份典型男频章的文本构成（3174 字那章的量级）
TYPICAL = {"dialogue": 900, "narration": 500, "action": 1000,
           "psychology": 400, "environment": 250, "non_visual": 124}


def test_每类权重都必须存在且不超过1():
    assert set(CATEGORY_WEIGHTS) == {"dialogue", "narration", "action",
                                     "psychology", "environment", "non_visual"}
    assert all(0 <= w <= 1 for w in CATEGORY_WEIGHTS.values())
    assert CATEGORY_WEIGHTS["non_visual"] == 0.0


def test_折算结果必须落在从业者口径量级():
    """4 万字小说应换算成 60~110 分钟成片量级；差一个数量级说明锚点错了。"""
    chars = {k: int(v * (40000 / sum(TYPICAL.values()))) for k, v in TYPICAL.items()}
    r = estimate_runtime(chars)
    minutes = r["estimated_runtime_seconds"] / 60
    assert 55 <= minutes <= 130, f"4 万字换算出 {minutes:.0f} 分钟，超出从业者口径量级"
    assert r["assumption"]["verified"] is False, "未验证的假设必须自带 verified=False 标记"


def test_锚点必须复现从业者口径():
    """8.9 原文字/成片秒是外部口径；加权后锚点若被随手改动，4 万字就不会落在 75 分钟附近。"""
    chars = {k: int(v * (40000 / sum(TYPICAL.values()))) for k, v in TYPICAL.items()}
    minutes = estimate_runtime(chars)["estimated_runtime_seconds"] / 60
    assert 60 <= minutes <= 90, f"4 万字典型构成换算出 {minutes:.1f} 分钟，与从业者 75 分钟口径不符"
    assert CHARS_PER_SCREEN_SECOND == pytest.approx(8.9 * 0.755, abs=0.3)


def test_假设必须随结果一起返回():
    r = estimate_runtime(TYPICAL)
    assert r["assumption"]["chars_per_screen_second"] == CHARS_PER_SCREEN_SECOND
    assert "category_weights" in r["assumption"]
    assert r["effective_chars"] <= sum(TYPICAL.values()), "加权后有效字数不该超过原文字数"


def test_不可视觉化文本不占时长():
    a = estimate_runtime({**TYPICAL, "non_visual": 0})
    b = estimate_runtime({**TYPICAL, "non_visual": 99999})
    assert a["estimated_runtime_seconds"] == b["estimated_runtime_seconds"]


# ---------- 负控制：以下都必须抛错，不能静默给数 ----------

def test_负控制_未知类别必须抛错():
    with pytest.raises(ValueError, match="未知的文本类别"):
        estimate_runtime({"dialoge": 100})  # 故意拼错


def test_负控制_锚点非正数必须抛错():
    with pytest.raises(ValueError):
        estimate_runtime(TYPICAL, chars_per_second=0)
    with pytest.raises(ValueError):
        estimate_runtime(TYPICAL, chars_per_second=-8.0)


def test_负控制_候选必须覆盖五档且标签连续():
    cands = build_episode_candidates(5400, 7200)
    assert [c["episode_seconds"] for c in cands] == list(CANDIDATE_EPISODE_SECONDS)
    assert [c["candidate_label"] for c in cands] == ["A", "B", "C", "D", "E"]


def test_候选要如实标出是否落在平台单部时长内():
    # 90 分钟成片(5400s)，单部目标 120 分钟(7200s)：短档必然不达标
    cands = build_episode_candidates(5400, 7200)
    assert any(not c["within_platform_total"] for c in cands), "应有方案被标为超界"
    for c in cands:
        if not c["within_platform_total"]:
            assert c["notes"], "不达标方案必须写明原因，不许留空"


def test_每集时长不得低于一镜上限():
    """单镜最长 5 秒，所以单集 60 秒至少要 12 镜 —— 校验 shots 下限不为 0/负。"""
    for c in build_episode_candidates(5400, 7200):
        assert c["shots_per_episode_min"] >= 1
        assert c["episode_seconds"] % 1 == 0 or math.isclose(c["episode_seconds"],
                                                            round(c["episode_seconds"]))
        assert c["episode_seconds"] >= 5 * 2, "单集时长至少能容纳两个满长镜头"


# ==================== 节拍 → 集 分组（0 token 确定性） ====================

def test_节拍分组_连续不重复不遗漏():
    beats = [{"chapter_ref": f"第{i}章", "beat_type": "hook", "desc": str(i)} for i in range(1, 8)]
    got = build_beat_windows(beats, 3)
    assert [w["beat_count"] for w in got["windows"]] == [3, 2, 2]
    flat = [b["desc"] for w in got["windows"] for b in w["beats"]]
    assert flat == [str(i) for i in range(1, 8)], "节拍必须既不重复也不遗漏"
    assert got["empty_window_eps"] == []
    assert got["windows"][1]["chapter_ref_start"] == "第4章"


def test_节拍分组_节拍不够时点名空窗集():
    """2.5 万字样本只有 7 个节拍却要 48 集 —— 空窗必须列出来交人工，不许重复派发。"""
    got = build_beat_windows([{"chapter_ref": "第1章", "beat_type": "hook", "desc": "a"}], 3)
    assert [w["beat_count"] for w in got["windows"]] == [1, 0, 0]
    assert got["empty_window_eps"] == [2, 3]
    assert got["basis"]["method"] == "ordered_beats_contiguous_split"


def test_负控制_集数非正数必须抛错():
    with pytest.raises(ValueError, match="集数必须为正数"):
        build_beat_windows([], 0)


# ==================== 口播时长（分镜节奏与自动剪辑都吃这个数） ====================

LINES = [{"kind": "dialogue", "text": "今晚的月亮很圆。"},
         {"kind": "narration", "text": "超凡历2029年，五月十八日。"},
         {"kind": "action", "text": "他握紧了刀。"}]


def test_口播只算台词与旁白_动作不占口播():
    r = estimate_speech_seconds(LINES)
    assert r["chars_by_kind"] == {"dialogue": 7, "narration": 13, "action": 5}
    assert r["spoken_chars"] == 20
    assert r["est_speech_seconds"] == round(20 / DEFAULT_SPEECH_CPS, 1)
    assert r["assumption"]["verified"] is False, "语速假设未实测，必须带 verified=False"


def test_负控制_未知行类型与非法语速必须抛错():
    with pytest.raises(ValueError, match=r"lines\[0\] 的 kind='sfx'"):
        estimate_speech_seconds([{"kind": "sfx", "text": "boom"}])
    with pytest.raises(ValueError, match="语速必须为正数"):
        estimate_speech_seconds(LINES, cps=0)


def test_去标点计数():
    assert strip_punct("半岛沉没。") == "半岛沉没"
    assert len(strip_punct("超凡历2029年，五月十八日。")) == 13
    # 日式/中式书名号与间隔号也必须被剥掉，否则引号本身会混进字数
    assert strip_punct("《孤舟》·夜") == "孤舟夜"


def test_画面行不占口播时长():
    """列名是 est_speech_seconds：给 action 行填 7.7 秒就是把画面时长冒充成口播时长。"""
    assert line_speech_seconds("dialogue", "今晚的月亮很圆。") == round(7 / DEFAULT_SPEECH_CPS, 2)
    assert line_speech_seconds("narration", "夜里十一点。") > 0
    assert line_speech_seconds("action", "他站在讲台上，同学注视。") == 0.0
    with pytest.raises(ValueError, match="未知的行类型"):
        line_speech_seconds("sfx", "boom")


def test_场号健康度要抓出每行一场():
    per_line = [{"scene_seq": i, "kind": "action", "text": "x"} for i in range(1, 5)]
    got = scene_stats(per_line)
    assert got == {"lines_total": 4, "scenes_total": 4, "scenes_degenerate": True,
                   "scene_out_of_order": False}
    grouped = scene_stats([{"scene_seq": 1, "kind": "action", "text": "x"},
                           {"scene_seq": 1, "kind": "dialogue", "text": "y"},
                           {"scene_seq": 2, "kind": "action", "text": "z"}])
    assert grouped["scenes_total"] == 2 and grouped["scenes_degenerate"] is False
    assert scene_stats([{"scene_seq": 2, "kind": "action", "text": "x"},
                        {"scene_seq": 1, "kind": "action", "text": "y"}])["scene_out_of_order"] is True
    assert scene_stats([])["scenes_degenerate"] is False


def test_负控制_场号非法必须抛错():
    with pytest.raises(ValueError, match="必须从 1 开始"):
        scene_stats([{"scene_seq": 0, "kind": "action", "text": "x"}])
    with pytest.raises(ValueError, match="不是整数"):
        scene_stats([{"scene_seq": "第一幕", "kind": "action", "text": "x"}])


# ==================== 文本构成：台词本地实测 + 模型占比 ====================

def test_模型只许报占比不许报字数():
    """守卫上一轮的真实事故：schema 里写 category_chars 等于让模型去数数，它填了 100 当占比。"""
    assert "category_ratio" in STORY_GRAPH_SCHEMA["required"]
    assert "category_chars" not in STORY_GRAPH_SCHEMA["properties"]


def test_台词只算引号内():
    text = "他低声说：“今晚的月亮很圆。”随即转身离开，风把门撞上了。"
    assert count_dialogue_chars(text) == len(strip_punct("今晚的月亮很圆"))


def test_四类引号都认():
    for text in ("他说：“一二三”", '他说:"一二三"', "他说「一二三」", "他说『一二三』"):
        assert count_dialogue_chars(text) == 3, text


def test_嵌套引号不重复计():
    text = "广播里喊着「重复一遍，『请勿靠近边界』，听清楚了吗」，他关小了音量。"
    assert count_dialogue_chars(text) == len(strip_punct("重复一遍请勿靠近边界听清楚了吗"))


def test_占比归一化接受百分数也接受零点几():
    percent = {"dialogue": 30, "narration": 25, "action": 20,
               "psychology": 15, "environment": 7, "non_visual": 3}
    frac = {k: v / 100 for k, v in percent.items()}
    assert normalize_category_ratio(percent) == pytest.approx(normalize_category_ratio(frac))
    got = normalize_category_ratio(percent)
    assert sum(got.values()) == pytest.approx(1.0)


def test_占比合计偏离太多必须抛错():
    bad = {"dialogue": 60, "narration": 30, "action": 20,
           "psychology": 15, "environment": 7, "non_visual": 3}  # 合计 135%
    with pytest.raises(ValueError, match="偏离 100%"):
        normalize_category_ratio(bad)


def test_负控制_模型把占比当字数填必须抛错():
    """上一轮真实事故：模型返回 dialogue:35 … 合计 100 却当成字数用 → 成片算出 10 秒。"""
    as_chars = {"dialogue": 3500, "narration": 3000, "action": 1500,
                "psychology": 1500, "environment": 300, "non_visual": 200}
    with pytest.raises(ValueError, match="偏离 100%"):
        normalize_category_ratio(as_chars)


def test_负控制_缺类别与非数字值必须抛错():
    with pytest.raises(ValueError, match="缺少类别"):
        normalize_category_ratio({"dialogue": 50, "narration": 50})
    with pytest.raises(ValueError, match="未知类别"):
        normalize_category_ratio({"dialogue": 20, "narration": 20, "action": 20,
                                  "psychology": 20, "environment": 15, "dialog": 5})
    with pytest.raises(ValueError, match="不是数字"):
        normalize_category_ratio({"dialogue": "约三成", "narration": 25, "action": 20,
                                  "psychology": 15, "environment": 7, "non_visual": 3})


def test_分类字数_台词以实测为准不吃模型占比():
    ratio = normalize_category_ratio({"dialogue": 90, "narration": 5, "action": 2,
                                      "psychology": 2, "environment": 0.5, "non_visual": 0.5})
    # 实测：1000 字里 200 字是台词 → 台词占比 20%，模型说的 90% 必须被丢弃
    out = build_category_chars(ratio, measured_chars=1000, measured_dialogue_chars=200,
                               total_chars=10000)
    assert out["category_chars"]["dialogue"] == 2000
    assert out["basis"]["dialogue_ratio_measured"] == pytest.approx(0.2)
    assert out["basis"]["dialogue_ratio_model"] == pytest.approx(0.9)
    assert sum(out["category_chars"].values()) == pytest.approx(10000, abs=3)
    # 剩余 8000 字按模型比例（5:2:2:0.5:0.5 = 10:4:4:1:1）分摊
    assert out["category_chars"]["narration"] == 4000


def test_负控制_没实测到正文不许凑数():
    ratio = normalize_category_ratio({"dialogue": 30, "narration": 25, "action": 20,
                                      "psychology": 15, "environment": 7, "non_visual": 3})
    with pytest.raises(ValueError, match="实测正文为 0"):
        build_category_chars(ratio, measured_chars=0, measured_dialogue_chars=0,
                             total_chars=10000)
    with pytest.raises(ValueError, match="总字数"):
        build_category_chars(ratio, measured_chars=100, measured_dialogue_chars=10,
                             total_chars=0)


# ==================== JSON 抠取：网关的 json_schema 在非 Ollama 通道无效，靠这里兜底 ====================

from app.services.drama.adaptation import (  # noqa: E402
    _extract_json, _extract_json_guarded, _require_item_keys, _require_keys)


def test_能吞下markdown围栏():
    assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_能吞下前后解释文字():
    assert _extract_json('好的，结果如下：\n{"a": 1}\n希望有帮助') == {"a": 1}


def test_能剥掉单键包装():
    assert _extract_json('{"story_graph": {"a": 1}}') == {"a": 1}


def test_多键不许误剥():
    assert _extract_json('{"a": 1, "b": {"c": 2}}') == {"a": 1, "b": {"c": 2}}


def test_负控制_完全不是JSON必须抛错():
    with pytest.raises(ValueError, match="找不到 JSON"):
        _extract_json("抱歉，我无法完成这个请求。")


def test_负控制_缺必需字段必须抛错且不静默补空():
    with pytest.raises(ValueError, match="缺少必需字段"):
        _require_keys({"mainline": "x"}, ["mainline", "events", "category_ratio"], "故事解析")


def test_负控制_非字符串输入必须抛错():
    with pytest.raises(ValueError):
        _extract_json(None)


def test_逐项子字段缺一个就要报错():
    """网关 json_schema 在非 Ollama 通道不生效；events[i] 少 visualizable 会在写库时才炸。"""
    ok = {"events": [{"desc": "a", "chapter_ref": "1", "visualizable": True, "beat_type": "hook"}]}
    assert _require_item_keys(ok, "events", ["desc", "visualizable"], "StoryGraph") == ok["events"]
    with pytest.raises(ValueError, match=r"events\[0\] 缺少字段"):
        _require_item_keys({"events": [{"desc": "a"}]}, "events", ["desc", "visualizable"], "StoryGraph")
    with pytest.raises(ValueError, match="必须是数组"):
        _require_item_keys({"events": {"desc": "a"}}, "events", ["desc"], "StoryGraph")
    with pytest.raises(ValueError, match="必须是对象"):
        _require_item_keys({"events": ["一句话"]}, "events", ["desc"], "StoryGraph")


def test_截断的输出必须点名max_tokens():
    """真实事故：模型吐满 3000 token 被切断，接口只报 json 语法错，根因看不出来。"""
    with pytest.raises(ValueError, match=r"max_tokens=100"):
        _extract_json_guarded('{"mainline": "x", "events": [{"desc": ', max_tokens=100,
                              step="StoryGraph 解析")


def test_完整JSON不许多嘴报截断():
    got = _extract_json_guarded('{"mainline": "x"}', max_tokens=100, step="StoryGraph 解析")
    assert got == {"mainline": "x"}


# ==================== 单集剧本行的可生产性校验 ====================

PRODUCIBLE = [{"kind": "dialogue", "speaker": "林九", "text": "谁？"},
              {"kind": "narration", "speaker": "旁白", "text": "夜里十一点。"},
              {"kind": "action", "speaker": "", "text": "雨落在铁皮上"}]


def test_台词必须有说话人才算可生产():
    validate_script_lines(PRODUCIBLE, "第1集剧本")
    with pytest.raises(ValueError, match="没有说话人"):
        validate_script_lines([{"kind": "dialogue", "speaker": "  ", "text": "走"}], "第1集剧本")


def test_负控制_未知kind与空剧本必须抛错():
    with pytest.raises(ValueError, match=r"lines\[0\]\.kind='sfx'"):
        validate_script_lines([{"kind": "sfx", "speaker": "", "text": "boom"}], "第1集剧本")
    with pytest.raises(ValueError, match="没有任何行"):
        validate_script_lines([], "第1集剧本")


def test_剧本正文由结构化行渲染且不丢行():
    body = render_script_body("雨夜，警报响了。", [
        {"scene_seq": 1, "kind": "dialogue", "speaker": "林九", "text": "谁？", "emotion": "警觉"},
        {"scene_seq": 2, "kind": "action", "speaker": "", "text": "门被推开"}])
    assert "【冷开场】雨夜，警报响了。" in body
    assert "台词｜林九（警觉）：谁？" in body
    assert "画面｜：门被推开" in body
    assert "场 2" in body
