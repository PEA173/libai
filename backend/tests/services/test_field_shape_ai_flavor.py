"""AI 味的可机检判定：复读、模板骨架、游戏数值腔、引号堆砌

为什么加这个（2026-09-26 用户实评「一眼就能看出是 ai 填写，全是 ai 味，质量极差」）：
- 44 格的形状判据只管**单格有没有写够件数**，于是"填满"被当成"写好"；
- 更糟的是其中几条判据（每格必须带数字刻度、必须写代价、铁则 3-5 条）
  直接把模型逼成填空模板：到处塞 `+9999`、`百分之五十`、`半径十米` 这类伪精确数字；
- 质感守卫跑的是真人**正文**语料，阈值又设在真人 p99 的 4-10 倍才报警，
  对这批内容给了 100 分 / 全 pass —— 那是假绿。

本文件只加**零 token 的本地判定**，且每条都用真实产出内容当夹具：
判定要能抓住我们自己生成的那一版，否则等于没修。
"""
from app.services.field_shape import check_field, has_criteria, rewrite_directive

# —— 以下夹具全部取自 ip_muh67zri_8rnftc 的真实产出（2026-09-26 13:xx 补齐的那批）——

REPEAT_LINE = "每击败一名敌人，围观群众的惊呼声化作可见的金色光点涌入体内"
WORLD_CORE = (
    "成熟模板：都市高武+系统签到。核心变量：武道境界与社会存在感挂钩，而非单纯气血值。"
    + REPEAT_LINE
    + "，光点不足时他的拳头会像玻璃一样脆弱。"
)
INNER_CORE = (
    "主内核是角色差：林尘的兵王身份是唯一的负面存在感燃料。次级组合是信息差。落点观察："
    + REPEAT_LINE
    + "。"
)


def test_跨格逐字复读必须被点名而不是各格自扫通过():
    fields = {"core_variable": WORLD_CORE, "inner_core": INNER_CORE}
    missing = check_field("inner_core", INNER_CORE, fields)
    assert any("重复" in m for m in missing), f"复读没被抓到：{missing}"
    assert any("core_variable" in m or "别的格子" in m for m in missing), (
        f"复读处方没点名跟谁重复：{missing}"
    )


def test_模板骨架回显字段名判不过():
    """「推演A：」「落点观察：」「具体表现为：」是把提示词的小标题抄进正文"""
    body = "推演A：主角被抹黑。推演B：主角反击。落点观察：读者会爽。具体表现为：三章一次。"
    missing = check_field("core_variable", body, {"core_variable": body})
    assert any("模板" in m or "小标题" in m for m in missing), f"模板腔没判过：{missing}"


def test_游戏数值腔判不过():
    body = (
        "系统激活后授予不灭金身圆满及基础战力+9999，"
        "每次出手消耗三成体力，冷却两个时辰，失败则境界跌落一层，"
        "连胜三场可额外获得一枚丹，丹效能提升修为百分之五十，"
        "每突破一境需再战十场，十场之内不得受伤，受伤则前功尽弃。"
    )
    missing = check_field("mechanism", body, {"mechanism": body})
    assert any("数值" in m for m in missing), f"+9999 这种游戏数值腔没判过：{missing}"


def test_概念加引号成瘾判不过():
    body = (
        "他的「社会存在感」归零，「武榜」除名，被称「武考零分」的「废物」，"
        "「退婚」当日「弹幕」跌破「冰点」，「金身」随之「破碎」。"
        "每一处都要靠「流量」换回「气血」，缺一则「系统」静默不响。"
    )
    missing = check_field("cognition", body, {"cognition": body})
    assert any("引号" in m for m in missing), f"引号堆砌没判过：{missing}"


def test_正常写法不得被误杀():
    """收紧尺子不能收紧到把正常设定一枪打死——这段没有上面任何一条 AI 味特征。

    注意：本格自己的形状要求（写清解释方式、推演链≥3 步）仍可能报缺，那是另一码事；
    这里只断言"新加的 AI 味判定"不误伤。
    """
    body = (
        "江城人信一句话：拳头硬的话才有资格讲道理。第三章起读者就能看到代价——"
        "主角在武考被人按在雨里，围观的人举着手机拍，他数着镜头里有几双眼睛，"
        "第三天后他才知道，被人看见本身就是这个世界的货币。"
    )
    missing = check_field("cognition", body, {"cognition": body})
    flavor = [m for m in missing if any(k in m for k in ("重复", "小标题", "游戏数值", "引号"))]
    assert flavor == [], f"正常设定被 AI 味判定误杀：{flavor}"


def test_复读处方要能直接当改写指令用():
    fields = {"core_variable": WORLD_CORE, "inner_core": INNER_CORE}
    missing = check_field("inner_core", INNER_CORE, fields)
    directive = rewrite_directive("inner_core", missing)
    assert directive and "重复" in directive, f"处方没有针对复读的改法：{directive}"


def test_判据存在性自检():
    """这几条是全局规则，不该只在个别格子上生效"""
    assert has_criteria("cognition") and has_criteria("mechanism")


def test_提示词必须先禁掉检测扣分的那几条():
    """红线：提示词禁的与检测扣分的必须同源，否则是"教它这么写再判它不合格" """
    from app.api.incubate import FieldTarget, IncubateContext, _field_prompt

    prompt = _field_prompt(
        "world",
        FieldTarget(key="cognition", label="世界认知核心", hint="这个世界的人如何理解现实"),
        IncubateContext(blueprint={"channel": "男频", "category": "都市高武"}),
    )
    for banned in ("推演A：", "落点观察", "逐字重复", "+9999", "引号"):
        assert banned in prompt, f"提示词没有禁掉「{banned}」，但判定会为此扣分"
