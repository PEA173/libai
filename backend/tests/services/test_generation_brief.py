"""生成侧要拿到「本书分类」的榜上实测形状，而不是一个分类的数字全局写死。

为什么做（2026-09-26 对比 7 个孵化项目与 34 个分类榜单后发现）：
- 简介提示词里印着「本分类 58%」「本分类 35%」——那是**都市高武**的量出来的数，
  换成科幻末世（真实 69% / 39%）时我们在对模型报假数字；
- 书名提示词完全不知道本分类的形状：都市高武新书榜 30 本里
  52% 用「我」视角、35% 带？/！、42% 有转折，且**「签到」零先例**——
  于是它照样产出《兵王签到：从被退婚到镇压众生》，结构分 2/7、榜上第 6 百分位（线下）。
判定侧早就按分类现算了，生成侧却没把同一份事实交给模型：这是货不对板的根因。
"""
import json
import re
from unittest.mock import AsyncMock, patch

from app.api.incubate import STAGE_PROMPTS, GenerateStageRequest, IncubateContext, _ctx_text, generate_stage
from app.services.commercial_benchmark import generation_brief, load_profile


async def _prompt_for(category: str, stage: str) -> str:
    """真跑一次 generate_stage，把进模型的整段提示词抓回来（call_llm 打桩，不花钱）"""
    captured = {}

    async def fake(messages, **kwargs):
        captured["messages"] = messages
        if stage == "title":
            # 书名阶段只认候选数组，给别的会被「不像书名」门禁挡掉
            return json.dumps([{"title": "测试书名甲", "formula": "热词+身份", "hook": "钩子"}],
                              ensure_ascii=False)
        # 正文必须够长：简介阶段有「短得不可能是简介」门禁（#60）
        return json.dumps({"text": "测试产出" * 30}, ensure_ascii=False)

    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": category, "title": "测试书名"},
        ai_content={"title": {"accepted": "测试书名"}},
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(stage=stage, context=ctx))
    return "\n".join(m["content"] for m in captured["messages"])


def test_两个分类的brief要给出各自的比例():
    gao = load_profile("都市高武")
    ke = load_profile("科幻末世")
    assert gao and ke, "本机榜单数据缺失，这条测试没有意义"
    assert gao.intro_rates["【标签串】开头"] != ke.intro_rates["【标签串】开头"]
    b_gao = generation_brief("都市高武", kind="intro")
    b_ke = generation_brief("科幻末世", kind="intro")
    assert "%d%%" % round(gao.intro_rates["【标签串】开头"] * 100) in b_gao, b_gao
    assert "%d%%" % round(ke.intro_rates["【标签串】开头"] * 100) in b_ke, b_ke
    # 关键：不许把别的分类的比例端给这个分类
    assert "%d%%" % round(gao.intro_rates["【标签串】开头"] * 100) not in b_ke, (
        "科幻末世的提示词里出现了都市高武的比例：" + b_ke
    )


def test_提示词里不许再写死某个分类的比例():
    """写死的数字只对某一个分类成立，换分类就是假话"""
    for kind in ("title", "intro"):
        p = STAGE_PROMPTS[kind]
        assert "58%" not in p and "35%" not in p, f"{kind} 提示词里还有写死的分类比例"


def test_书名brief必须点名本分类零先例的套路词():
    b = generation_brief("都市高武", kind="title")
    assert "签到" in b, "都市高武新书榜里「签到」零先例，却没进禁令清单：" + b
    assert "零先例" in b, b


def test_书名brief要给出长度带与句式命中率():
    prof = load_profile("都市高武")
    b = generation_brief("都市高武", kind="title")
    assert "%d-%d 字" % (round(prof.title_len_p10), round(prof.title_len_p90)) in b, b
    for key in ("第一人称", "疑问/感叹", "反差或悬念"):
        assert key in b, f"缺 {key} 的命中率：" + b


def test_榜上书名只能当形状参照不许抄专名():
    b = generation_brief("都市高武", kind="title")
    assert "猎魔人小姐" in b or "高武：" in b, "没给真实书名样本，模型无从对齐形状：" + b
    assert ("不许" in b or "不得" in b) and ("专名" in b or "抄" in b), "缺少「只学句式、不许抄书名」的约束"


def test_没有该分类数据时要显式说未生成而不是编一份():
    """T-080：空串在上游是"正常值"——形状清单整块消失，模型和用户都看不出少了参照。
    所以无数据时必须返回一句显式的"未生成"，并且**一个百分比都不许编**。"""
    b = generation_brief("这个分类不存在吧", kind="title")
    assert b.strip(), "无榜数据时返回空串＝静默失效（T-080 之前的行为）"
    assert "未生成" in b, b
    assert "样本不足" in b or "语料不可用" in b, "未生成的理由必须说清是全榜没语料还是本分类样本不足：" + b
    assert not re.search(r"\d+(\.\d+)?%", b), "未生成说明里不许夹带任何百分比：" + b
    assert "结构分线" not in b and "字（90%" not in b, "无数据时不许给出长度带/达标线之类的形状指标：" + b
    assert generation_brief("", kind="title") == "", "没给分类时不该硬塞说明"


async def test_书名生成要把本分类形状送进提示词():
    """判定侧按分类现算，生成侧也必须拿到同一份事实，否则模型不知道要长什么样"""
    prof = load_profile("都市高武")
    content = await _prompt_for("都市高武", "title")
    assert "本分类在榜实测形状" in content, "书名提示词里仍没有榜上形状"
    assert "都市高武" in content
    assert "%d-%d 字" % (round(prof.title_len_p10), round(prof.title_len_p90)) in content
    assert "签到" in content, "本分类零先例的套路词没送到模型眼前"


async def test_简介生成要把本分类的字数带送进提示词():
    prof = load_profile("科幻末世")
    content = await _prompt_for("科幻末世", "intro")
    assert "本分类在榜实测形状" in content
    assert "%.0f-%.0f 字" % (round(prof.intro_len_p25), round(prof.intro_len_p75)) in content
    # 串台检查：都市高武的标签串命中率数字不能出现在科幻末世的提示词里
    gao = round(load_profile("都市高武").intro_rates["【标签串】开头"] * 100)
    mine = round(prof.intro_rates["【标签串】开头"] * 100)
    if gao != mine:
        assert "%d%%" % gao not in content, "端给模型的是别的分类的比例"


async def test_换分类时提示词里的形状跟着变():
    """同一份代码、唯一变量是分类——两次提示词不许一模一样"""
    a = await _prompt_for("都市高武", "title")
    b = await _prompt_for("东方仙侠", "title")
    assert a != b, "分类变了，榜上形状却没变：注入没生效或写死了"


async def test_没有榜单数据的分类要注入未生成说明且不报错():
    """不能凭空编一份形状，也不能安静地什么都不说——模型要知道这次没有参照。"""
    content = await _prompt_for("这个分类不存在吧", "title")
    block = re.search(r"【本分类在榜实测形状[^】]*】", content)
    assert block, "无基准时既不能编形状，也不能静默跳过（T-080）"
    assert "未生成" in block.group(0), block.group(0)
    assert not re.search(r"\d+(\.\d+)?%", block.group(0)), "未生成块里不许出现百分比：" + block.group(0)
    assert "结构分线" not in block.group(0), "未生成块里不许给达标线"


async def test_重写简介时旧简介不进上下文():
    """2026-09-26 实测两次：蓝图里带着旧简介去重生成，模型把旧简介**逐字**复读回来
    （连"严禁照抄其中任何一句"都压不住锚定，两次输出完全相同）。
    所以重写这一阶段自己的内容时，旧稿根本不该进上下文——只送"上一版为什么被否"。"""
    captured = {}

    async def fake(messages, **kwargs):
        captured["c"] = "\n".join(m["content"] for m in messages)
        return json.dumps({"text": "测试产出" * 30}, ensure_ascii=False)

    ctx = IncubateContext(
        blueprint={"channel": "男频", "category": "都市高武", "title": "武考零分？我靠被讨厌登顶江城",
                   "intro": "【极道碾压】江城第一世家苏家，婚礼现场未婚妻当众撕毁婚书……（旧版简介原文）"},
        ai_content={"title": {"accepted": "武考零分？我靠被讨厌登顶江城"}},
    )
    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(stage="intro", context=ctx))
    assert "旧版简介原文" not in captured["c"], "旧简介又被端回去了，模型只会照抄"
    # 书名要留着：简介必须与书名同题材同语气
    assert "武考零分" in captured["c"]


def test_别的阶段照常带简介进上下文():
    """只关掉"重写自己"这一种情形：世界观/人设等阶段要看得见简介才能前后一致"""
    ctx = IncubateContext(
        blueprint={"category": "都市高武", "intro": "旧版简介原文一句"},
    )
    assert "旧版简介原文一句" in _ctx_text(ctx, "world")
    assert "旧版简介原文一句" not in _ctx_text(ctx, "intro")
