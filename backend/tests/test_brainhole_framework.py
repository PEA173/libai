import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.core.wangwen_checks import check_brainhole_framework

FULL = ("脑洞核心元素拆解 适配赛道 世界背景设定 故事基础设定 "
        "主角完整设定 姓名 身份 年龄 性格 核心动机 行动动力 缺陷 "
        "主角核心目标 开篇设计 故事整体发展方向 单元剧 场景 冲突 行动 结局 差异化清单 风险与排雷")

def test_full_passes():
    assert check_brainhole_framework(FULL) == []

def test_missing_modules_and_outdated():
    rules = [i["rule"] for i in check_brainhole_framework("退婚流开篇，主角被退婚")]
    assert any("九模块" in r for r in rules)
    assert any("过时" in r for r in rules)
    assert any("差异化" in r for r in rules)

def test_outdated_with_rework_ok():
    assert not any("过时" in i["rule"] for i in check_brainhole_framework(FULL + " 退婚流改造点：婚约是商业对赌"))
