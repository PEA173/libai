import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.core.wangwen_checks import check_brainhole_framework

FULL = ("脑洞核心元素拆解 适配赛道 平台适配 题材四格 唯一平台分类 世界背景设定 故事基础设定 "
        "主角完整设定 姓名 身份 年龄 性格 核心动机 行动动力 缺陷 "
        "主角核心目标 开篇设计 麻烦危机期限期待 黄金一句第一句代入感 爽点关系反馈 复仇升级 五禁忌自查 金手指首秀悬念线代价边界 故事整体发展方向 单元剧痛点步数结果一集一问题 场景 冲突 行动 结局 差异化清单人物剧情关系抄骨换皮 风险与排雷 开篇钩：醒来被全宗追杀 中段追更点：每卷揭一层身世 结尾回收：回收开篇灭门真相承诺")

def test_full_passes():
    assert check_brainhole_framework(FULL) == []

def test_missing_modules_and_outdated():
    rules = [i["rule"] for i in check_brainhole_framework("退婚流开篇，主角被退婚")]
    assert any("九模块" in r for r in rules)
    assert any("过时" in r for r in rules)
    assert any("差异化" in r for r in rules)

def test_bagu_plus_suspense_line_required():
    rules = [i["rule"] for i in check_brainhole_framework(FULL.replace("金手指首秀悬念线", ""))]
    assert any("八股+" in r for r in rules)

def test_amnesia_opening_needs_rework():
    rules = [i["rule"] for i in check_brainhole_framework(FULL + " 失忆开局，主角观察环境推理身份")]
    assert any("过时" in r for r in rules)

def test_outdated_with_rework_ok():
    assert not any("过时" in i["rule"] for i in check_brainhole_framework(FULL + " 退婚流改造点：婚约是商业对赌"))

def test_topic_grid_required():
    rules = [i["rule"] for i in check_brainhole_framework(FULL.replace("题材四格 唯一平台分类 ", ""))]
    assert any("题材四格" in r for r in rules)

def test_forbidden_zone_grading():
    rules = [i["rule"] for i in check_brainhole_framework(FULL + " 灵异题材直接写")]
    assert any("禁区分级" in r for r in rules)
    ok = check_brainhole_framework(FULL + " 灵异改规则怪谈，可改造级写明改造手法")
    assert not any("禁区分级" in i["rule"] for i in ok)

def test_opening_template_and_taboo_required():
    rules = [i["rule"] for i in check_brainhole_framework(FULL.replace("复仇升级 五禁忌自查 ", ""))]
    assert any("开篇三模板" in r for r in rules)
    assert any("五禁忌" in r for r in rules)

def test_ensemble_and_villain_checks():
    rules = [i["rule"] for i in check_brainhole_framework(FULL + " 群像众人 反派登场")]
    assert any("群像四查" in r for r in rules)
    assert any("反派三模型" in r for r in rules)
    ok = check_brainhole_framework(FULL + " 群像双面性独立主线 反派信念型结构性困境")
    assert not any("群像四查" in i["rule"] or "反派三模型" in i["rule"] for i in ok)


def test_unit_goldfinger_bone_419():
    rules = [i["rule"] for i in check_brainhole_framework(
        FULL.replace("痛点步数结果一集一问题 ", "").replace("代价边界", "").replace("抄骨换皮", ""))]
    assert any("单元三件套(4.19)" in r for r in rules)
    assert any("金手指边界(4.19)" in r for r in rules)
    assert any("抄骨不抄皮(4.19)" in r for r in rules)

def test_retention_points_required_423():
    rules = [i["rule"] for i in check_brainhole_framework(FULL.replace("中段追更点：每卷揭一层身世 ", ""))]
    assert any("三处续看点(4.23)" in r for r in rules)
    # 空话不算答出
    bad = FULL.replace("开篇钩：醒来被全宗追杀", "开篇钩：精彩")
    assert any("三处续看点(4.23)" in i["rule"] for i in check_brainhole_framework(bad))
