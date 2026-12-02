"""重写要能收敛：不许抄邻居、轮次要给够

为什么改（2026-09-26 重写 21 格实测：7 格只过 1 格，越重写越差）：
- `world.cognition` 重写后与 `iron_rules` 的逐字重复从 26 字涨到 **39 字**。
  原因在我们自己：siblings 把邻居格子的**整段原文**喂给模型当"参考"，
  它照着抄是理所当然的——是我们递过去的。
- 处方只说"你还缺哪几件"，从没说过"不许复述邻居的句子"，
  于是重写只往缺的地方补，补完继续抄。
- 自动重写只给 2 轮（当初因为回退级联一次要等 4 分钟才压到 2）。
  超时白烧已修（provider 超时不再重试同一家），轮次该还给判定闭环。
"""
from app.api import incubate
from app.api.incubate import FieldTarget, IncubateContext, _field_prompt
from app.services.field_shape import rewrite_directive


def test_处方里必须写明不许抄邻居():
    d = rewrite_directive("cognition", ["与「iron_rules」逐字重复 39 字（同一句话别抄到两个格子）"])
    assert "逐字重复" in d or "抄" in d, d
    assert "不许" in d or "不要" in d, f"处方只是描述缺项，没给出禁止动作：{d}"


def test_提示词必须禁止复述邻居原文():
    prompt = _field_prompt(
        "world",
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实",
                    siblings="iron_rules：武道境界与社会存在感强绑定，被世人彻底遗忘或无视时气血值强制归零"),
        IncubateContext(blueprint={"channel": "男频", "category": "都市高武"}),
    )
    assert "12 字" in prompt or "逐字" in prompt, "提示词没有给出可执行的防抄尺度"


def test_重写轮次回到五轮():
    """#61 修好后没有理由再只给 2 轮：达标闭环要够次数才收敛"""
    assert incubate.FIELD_SHAPE_MAX_ROUNDS >= 5, incubate.FIELD_SHAPE_MAX_ROUNDS


async def test_整模块一次生成只调模型一次并切回各格():
    """这是新架构的立命之处：一次生成全篇，不是 N 次逐格。"""
    from unittest.mock import AsyncMock, patch

    from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

    doc = (
        "【世界认知核心】\n江城人只认拳头，拳头硬才有资格讲道理，弱者主动让路。\n"
        "【世界观铁则】\n1. 被世人遗忘则气血归零，违者沦为废人；"
        "2. 关注度可折成修为，若透支则反噬三日；3. 世家垄断播报渠道，违者全城追杀。"
    )
    calls = []

    async def fake(messages, **kwargs):
        calls.append(messages)
        return doc

    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "title": "T", "intro": "I" * 60},
        stage_contents={"title": {"draft": "T"}, "intro": {"draft": "I" * 60}},
    )
    req = GenerateStageRequest(
        stage="world",
        context=ctx,
        targets=[
            FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
            FieldTarget(key="iron_rules", label="世界观铁则", hint="至少 3 条，写清违反了会怎样"),
        ],
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        resp = await generate_stage(req)
    data = resp["data"]
    # 新架构的性质不是"永远只调一次"，而是"次数与格子数无关、只与重写轮数有关"：
    # 2 格若仍按旧路逐格生成，至少 2 次；这里必须 ≤ 整篇重写轮数上限
    assert len(calls) <= incubate.FIELD_SHAPE_MAX_ROUNDS, len(calls)
    for c in calls:
        joined = chr(10).join(m["content"] for m in c)
        assert "请只为这部作品补写" not in joined, "出现了逐格请求，说明还在一格一调"
        assert "共 2 节" in joined or "重写整篇" in joined, "请求不是整篇粒度"
    assert set(data["fields"]) == {"cognition", "iron_rules"}
    assert "拳头硬才有资格讲道理" in data["fields"]["cognition"]
    assert data["shapes"]["cognition"]["criteria"] is True
    assert data["unfilled"] == []


async def test_整篇漏写的节要如实报出来而不是编一段补上():
    from unittest.mock import AsyncMock, patch

    from app.api.incubate import GenerateStageRequest, IncubateContext, generate_stage

    async def fake(messages, **kwargs):
        return "【世界认知核心】\n江城人只认拳头，弱者让路，强者说话。"

    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武"},
        stage_contents={"title": {"draft": "T"}, "intro": {"draft": "I" * 60}},
    )
    req = GenerateStageRequest(
        stage="world",
        context=ctx,
        targets=[
            FieldTarget(key="cognition", label="世界认知核心"),
            FieldTarget(key="iron_rules", label="世界观铁则"),
        ],
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        resp = await generate_stage(req)
    data = resp["data"]
    assert data["unfilled"] == ["世界观铁则"], data["unfilled"]
    assert "iron_rules" not in data["fields"]
