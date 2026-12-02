"""一轮一次请求：重写轮次由调用方驱动，不许塞进一个 HTTP 请求里

为什么改（2026-09-26 19:57 实测）：
- 「5 轮直到达标」写在后端一个 for 循环里 = 一次点击要打 5 次模型。
  2 节 189.8s / 10 节 287.9s 后被回退链掐死（502），而前端 aiClient 的上限是 300s——
  这个架构在真实链路上**永远跑不完一次**。
- 更要命的是它把过程全部藏起来：界面上只有一个转圈的按钮，既没有"第几轮"，
  也没有中断（点停止要等整批 5 轮跑完才生效），完全违背"随时可停、缺陷写到脸上"。
- 轮次上限本身不变（还是 5 轮），只是搬到调用方：每轮一次请求，
  上一轮的正文回传成 `current`，后端用同一套 0-token 判据算出还缺什么，
  在提示词里进"修订模式"——判定与处方仍然同源。
"""
from unittest.mock import AsyncMock, patch

from app.api import incubate
from app.api.incubate import FieldTarget, GenerateStageRequest, IncubateContext, generate_stage

BAD_DOC = "【世界认知核心】\n江城人只认拳头。\n【世界观铁则】\n1. 强者说了算。"


def _req(targets):
    return GenerateStageRequest(
        stage="world",
        context=IncubateContext(
            blueprint={"channel": "男频", "category": "都市高武", "title": "T", "intro": "I" * 60},
            stage_contents={"title": {"draft": "T"}, "intro": {"draft": "I" * 60}},
        ),
        targets=targets,
    )


async def _run(req, doc=BAD_DOC):
    calls = []
    kwargs = []

    async def fake(messages, **kw):
        calls.append(messages[0]["content"])
        kwargs.append(kw)
        return doc

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        resp = await generate_stage(req)
    return resp["data"], calls, kwargs


async def test_一次请求只调一次模型哪怕形状没过():
    data, calls, _ = await _run(_req([
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
        FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条"),
    ]))
    assert len(calls) == 1, f"一个请求打了 {len(calls)} 次模型：用户点一次要等 N 倍时间且无法中断"
    assert data["rounds"] == 1, data["rounds"]
    assert data["unresolved"], "没过形状却什么都没回报，界面就没有下一轮的处方"


async def test_整模块一次的等待预算要够一节文档写完():
    """实测（09-26 20:22，带真实 hint 的 10 节）：nvidia 一档要 103.1s 才回，
    而 fallbackConfig.timeoutSeconds 默认 120s —— 差 17 秒就整轮白烧。
    一次请求既然只有一轮，就该把这一轮的预算给够，而不是让默认值掐死它。"""
    _, _, kwargs = await _run(_req([
        FieldTarget(key="cognition", label="世界认知核心", hint="h"),
        FieldTarget(key="iron_rules", label="世界观铁则", hint="h"),
    ]))
    passed = kwargs[0].get("timeout_seconds")
    assert passed and passed >= 180, f"整模块一轮仍吃默认 120s：{kwargs[0]}"


async def test_没过的项目要编译成下一轮的处方随响应带回():
    data, _, _ = await _run(_req([
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
        FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条，写清违反了会怎样"),
    ]))
    d = data["directive"]
    assert "世界观铁则" in d, f"处方没点名是哪一节：{d}"
    assert "铁则需 3-5 条" in d, f"处方不是由同一套判据算出来的（应复述缺件原文）：{d}"


async def test_回传草稿时提示词要进修订模式并带上缺项():
    prev = "【世界观铁则】\n1. 被世人遗忘则气血归零，违者沦为废人。"
    _, calls, _kw = await _run(_req([
        FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条，写清违反了会怎样",
                    current=prev, revise=True),
    ]))
    prompt = calls[0]
    assert "已有草稿" in prompt or "保持不动" in prompt, f"没有进修订模式，等于把写过的重来一遍：{prompt[:200]}"
    assert "被世人遗忘则气血归零" in prompt, "没把上一版正文交给模型，它无法只补缺项"
    assert "铁则需 3-5 条" in prompt, f"没把上一版没过的那几件写进处方：{prompt[:300]}"


async def test_全新空格子仍然是从零写整篇():
    _, calls, _kw = await _run(_req([
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
        FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条"),
    ]))
    assert "请为这部作品一次性写出" in calls[0], calls[0][:200]


async def test_只剩一格要补时也不许退回整批JSON老路():
    """老路会返回阶段级键名（self_check 之类），前端按空格子清单过滤后写入 0 格，
    却仍然报"全部通过"——只有走整模块路径才有 shapes/unfilled 可报。"""
    data, calls, _kw = await _run(_req([
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
    ]))
    assert "degraded" not in data, "退回了整批 JSON 老路"
    assert "shapes" in data and "unfilled" in data, list(data)
    assert list(data["fields"]) == ["cognition"], data["fields"]
    assert "请为这部作品一次性写出" in calls[0], calls[0][:200]


def test_轮次上限还是五轮_搬去调用方不等于取消达标闭环():
    assert incubate.FIELD_SHAPE_MAX_ROUNDS >= 5, incubate.FIELD_SHAPE_MAX_ROUNDS

async def test_修订模式必须要求每一节都重新输出():
    """实测第 3 轮修订时模型只交回 8/10 节（把没改的两节整节丢了）：
    漏写会被前端算成"这一格还没填"，等于越修越退。"""
    prev = "【世界观铁则】\n1. 被世人遗忘则气血归零，违者沦为废人。"
    _, calls, _kw = await _run(_req([
        FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条", current=prev, revise=True),
        FieldTarget(key="cognition", label="世界认知核心", hint="h"),
    ]))
    prompt = calls[0]
    assert "每一节都要输出" in prompt or "一节都不能少" in prompt, prompt[-400:]
