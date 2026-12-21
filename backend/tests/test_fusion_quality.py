# -*- coding: utf-8 -*-
"""百书熔炉阶段一质量闸门（纯文本检查）。"""
from app.core.fusion_quality import (
    build_fusion_retry_prompt,
    fusion_plan_count,
    plan_fusion_stage1_retry,
    validate_fusion_stage1,
)


# 取自 2026-12-17 20:18 真模型续轮实际输出结构：字母标注方案 + 表后再说「下面拍板」
LETTERED = """方向判断（15 行内）：可迁移基因 5 条。

### 方案 A —— 越界金手指 × 推理破题
1+1>2 交叉点 1：越界 × 推理。
1+1>2 交叉点 2：越界 × 信息差打脸。
漏洞 1（规则冲突）：A：读一次扣积分。B：隐藏层分层。
漏洞 2（收益套利）：A：不提示解法。B：随破题衰减。
漏洞 3（画风节奏）：A：统一规则本源表述。B：恐怖服务解谜。

### 方案 B —— 配方合成 × 保底攒 N
1+1>2 交叉点 1：配方 × 保底。
1+1>2 交叉点 2：配方 × 资源积累打脸。
漏洞 1（规则冲突）：A：等级封顶。B：临时窗口。
漏洞 2（收益套利）：A：碎片过期。B：冷却期。
漏洞 3（画风节奏）：A：间隙合成。B：越级后紧接压迫。

### 方案 C —— 诡异副本 × 死考积分
1+1>2 交叉点 1：诡异 × 积分。
1+1>2 交叉点 2：保底 × 推理。
漏洞 1（规则冲突）：A：只给机会不给答案。B：后期更致命。
漏洞 2（收益套利）：A：乱触发反噬。B：消耗品。
漏洞 3（画风节奏）：A：压缩恐怖。B：道具复用。
修复 A/B 均给建议。

### 方案 D —— 全要素融合
1+1>2 交叉点 1：越界 × 配方。
1+1>2 交叉点 2：保底 × 信息差打脸。
漏洞 1（规则冲突）：A：读取上限。B：等级封顶。
漏洞 2（收益套利）：A：配方衰减。B：冷却期。
漏洞 3（画风节奏）：A：分阶段解锁。B：考试压节奏。
修复 A/B 均给建议。

### 6 行并排拍板对比卡
| 拍板维度 | 方案A | 方案B | 方案C | 方案D |
|---|---|---|---|---|
| 金手指核心 | 越界 | 配方 | 保底 | 三合一 |
| 世界规则骨架 | 死考 | 资源 | 副本 | 死考 |
| 主爽点 | 推理 | 积累 | 打脸 | 全开 |
| 最大风险 | 画风跳 | 掏空 | 稀释 | 信息爆炸 |
| 长线追读 | 稳 | 强 | 强 | 最强 |
| 商业适配 | 漫剧 | 真人剧 | 真人剧 | 漫剧 |

**我的推荐**：方案 C 最贴基调。下面拍板（选一套进入阶段二，或微调）：
"""

DIRECTION_ONLY = """方向判断（15 行内）：
### 可迁移基因
1. 越界金手指。2. 配方成长。3. 规则双读。
### 关键分歧
规则空间质地 / 金手指形态 / 爽点重心。
读者承诺：读者想看的 a 是废品变神器当众兑现，恐惧的 b 是原料断供饿死。
主角欲望是攒够船票离开垃圾星，终点是成为航线定价者。
标签一致性自查：杀伐果断与苟互斥，选苟中带刺，转变弧在第三卷。
已用 ask_user_question 问 2-3 个方向选择题，等用户回答后再出方案。
"""


BAD = """要点：5 本书已读完。
### 二、爆款核心梗（候选 2 条）
1. 末日死考 + 熔合金手指 + 直播反杀：65000N、±0.2mm。
2. 垫底觉醒 + 战锤式高天花板。
- 老油条：贺铮型，前期对手后期盟友。
- 机器人：憨仔型，负责情感刀点。
"""

GOOD = """### 方向一：规则定价·末世拍卖行
1+1>2 交叉点 1：主角当众念出拆分条款，反派不知道每次清算对象是自己。
1+1>2 交叉点 2：合成残留人格替主角完成清算。
漏洞 1（规则冲突）：拆分条款与一次交割冲突。修复 A：第 0 条例外；修复 B：申诉即承认定价权。建议 B。
漏洞 2（收益套利）：无限赊账。修复 A：信用降级；修复 B：废权联盟。建议组合。
漏洞 3（画风冲突）：恐怖 vs 团队。修复 A：冷规则恐怖；修复 B：双人搭档。建议 A。

### 方向二：缺陷逆向·垃圾炼金师
1+1>2 交叉点 1：坏法互补合成后残留坏法人格反噬。
1+1>2 交叉点 2：辐射峰值点定位第三件造物。
漏洞 1（规则冲突）：坏法抵消不可逆。修复 A：休眠层；修复 B：反派触发。建议组合。
漏洞 2（收益套利）：复制坏法特征。修复 A：消耗记忆；修复 B：读取器。建议 A。
漏洞 3（画风冲突）：喜剧 vs 冷血。修复 A：冷面 AI；修复 B：独处时喜剧。建议 B。

### 方向三：倒计时囚笼·氧气经济学家
1+1>2 交叉点 1：迪化副官把配额指令执行成绑人，反证账本权威。
1+1>2 交叉点 2：用资历排序的字面义逼反派先让氧。
漏洞 1（规则冲突）：呼吸不均匀。修复 A：应激系数；修复 B：反派制造应激。建议 B。
漏洞 2（收益套利）：让队友测算。修复 A：只有主角能测；修复 B：队友记仇。建议 A。
漏洞 3（画风冲突）：密闭 vs 热血。修复 A：冷智热情；修复 B：移动车队。建议 B。

### 四、全案拍板决策对比卡（6 行并排）
| 对比维度 | 方案一 | 方案二 | 方案三 |
|---|---|---|---|
| 操作位+主骨架 | 规则定价 | 缺陷工匠 | 微操止损 |
| 开篇 300 字切点 | 拍卖行 | 废城 | 避难所 |
| 前三章节拍 | 条款反转 | 当众合成 | 算账指认 |
| 初始资源 | 面板 | 废铁 | 记忆 |
| 写作难度 | 中 | 中高 | 低 |
| 商业适配 | AI 漫剧 | 真人剧 | 真人剧 |
"""



_CAND_ROWS = [
    ("残骸定价师", "设定", "规则定价", "攒船票", "黑市压价", "当众反杀价", "拍卖行"),
    ("规则怪谈猎人", "高潮", "规则博弈", "救妹妹", "怪谈杀人", "看穿规则收割", "废墟遗迹"),
    ("迪化军团长", "情绪", "迪化补刀", "活命", "部下过度执行", "误会立威", "拾荒营地"),
    ("记忆金属工匠", "设定", "残影指路", "找回记忆", "人格分裂", "残影爆料", "沉船坟场"),
    ("氧气经济学家", "高潮", "资源配给", "保住舱位", "氧气断供", "账本逼宫", "殖民舱"),
    ("副本设计师", "情绪", "副本反制", "赎身", "玩家猎杀", "规则反噬", "危险副本"),
    ("黑市掮客", "设定", "信息差交易", "垄断渠道", "同行围剿", "反向报价", "跨阵营黑市"),
    ("倒计时囚徒", "高潮", "倒计时破局", "洗清罪名", "死考淘汰", "微观察翻盘", "死考考场"),
]
CANDIDATES = "候选清单：\n" + "\n".join(
    f"{i}. **{t}**：一句话。灵感类型={k}；机制={m}；欲望={d}；冲突={c}；回报={r}；舞台={w}。"
    for i, (t, k, m, d, c, r, w) in enumerate(_CAND_ROWS, 1)
) + "\n"

# smelt-full6 round2 形态：10 个候选同一合成发动机换场景，无变量表
FAKE_CANDIDATES = "候选清单：\n" + "\n".join(
    f"{i}. **合成{scene}**：主角靠合成面板在{scene}把废品变神器。主发动机=逆向改造。"
    for i, scene in enumerate(
        ["垃圾站", "军团", "怪谈站", "军工厂", "殡仪馆", "职业树", "黑市", "副本", "天灾", "逃亡船"], 1)
) + "\n"

EXPANSION = """### 一、核心脑洞
废土残骸里沉淀词条，主角熔同品阶词条升阶。
书名：《拾荒者把废品卖出天价》100 分表自评 82 分（钩子 16/品类信号 18）。
简介：拾荒者主角靠残骸词条翻身，当前矛盾是黑市断供。
第 1 章微试演：前 300 字垃圾场危机，1000 字内当众兑现，人物 3 个，6 步节拍，变量清单 3 项。
一卷循环表：大循环主题是定价权之争；实力/地位/宝物三中循环；地图势力三层。
三轮升级预演：每轮回报变成下一轮压力。
交叉点 A：合成链 × 迪化执行。交叉点 B：微观察 × 评级打脸。
漏洞 1（规则冲突）：修复 A/B。漏洞 2（收益套利）：修复 A/B。漏洞 3（画风节奏）：修复 A/B。
基因三列映射：源书机制[事实] | 抽象内核[推断] | 新映射。
语义自检：情绪 a/b 单主项；精准打脸证据句；计划—意外证据句；创新三问证据句。
折算系数 0.6（推导：按前 3 章原料账试演位置测算）。
脑洞核心元素拆解：词条合成。适配赛道：男频末世。世界背景设定：废土。
故事基础设定：熔词条升阶带代价。主角完整设定：拾荒者。主角核心目标：定价权。
开篇设计：垃圾场危机，金手指首秀见异常标签悬念线，只抛不解。故事整体发展方向：三轮升级。单元剧：黑市一单。
差异化清单：世界观/身份/机制/桥段多项不同。风险与排雷：数值通胀、节奏拖沓。
"""

EXPANSION_MISSING_PACKAGING = """### 一、核心脑洞
废土残骸合成词条。交叉点 A：合成×迪化。交叉点 B：微观察×打脸。
漏洞 1：修复 A/B。漏洞 2：修复 A/B。漏洞 3：修复 A/B。
折算系数 0.6，封顶 +2 阶，冷却 3 章，压抑:释放≈4:6。
"""


def test_bad_stage1_reports_source_and_fake_precision():
    issues = validate_fusion_stage1(BAD)
    joined = "\n".join(issues)
    assert "源书角色标签" in joined
    assert "伪精确数值" in joined


def test_old_three_plan_form_no_longer_passes():
    # 旧契约「3 套方案+6 行拍板卡」正是续轮重复拼接的根源，不能再算达标
    assert validate_fusion_stage1(GOOD) != []
    assert validate_fusion_stage1(LETTERED) != []


def test_candidate_stages_each_pass():
    assert validate_fusion_stage1(DIRECTION_ONLY) == []
    assert validate_fusion_stage1(CANDIDATES) == []
    assert validate_fusion_stage1(EXPANSION) == []
    # 只提一句「方向判断」不算方向阶段齐全
    assert validate_fusion_stage1("方向判断：随便写写。") != []
    # 候选不足 8 个不通过
    assert validate_fusion_stage1("\n".join(CANDIDATES.splitlines()[:5])) != []


def test_retry_prompt_contains_requirements():
    prompt = build_fusion_retry_prompt(["阶段一未产出方向判断"])
    assert "阶段一未产出方向判断" in prompt
    assert "可迁移基因" in prompt and "关键分歧" in prompt
    assert "ask_user_question" in prompt
    assert "不要列候选" in prompt
    assert "6 行" not in prompt and "3 套" not in prompt
    assert "不要进入阶段二" in prompt


def test_ask_prompt_forces_real_question_card():
    from app.core.fusion_quality import build_fusion_ask_prompt

    prompt = build_fusion_ask_prompt()
    assert "ask_user_question" in prompt
    assert "挑 1 个候选" in prompt
    assert "不要重复正文" in prompt
    assert "不要进入阶段二" in prompt


def test_lettered_plans_still_counted_for_old_form_detection():
    assert fusion_plan_count(LETTERED) == 4


def test_stage_aware_retry_selection():
    # 方向阶段齐全 -> complete（提问与否由 ai.py 的 ask 续轮兜底）
    assert plan_fusion_stage1_retry(DIRECTION_ONLY, asked_user=True)["stage"] == "complete"
    assert plan_fusion_stage1_retry(CANDIDATES, asked_user=True)["stage"] == "complete"
    assert plan_fusion_stage1_retry(EXPANSION, asked_user=True)["stage"] == "complete"

    # 已提问但正文没产出 -> 等回答，禁止自动续轮替作者选推荐项
    waiting = plan_fusion_stage1_retry("我先把源书读完。", asked_user=True)
    assert waiting["stage"] == "waiting_user"
    assert waiting["issues"] == [] and waiting["prompt"] == ""

    # 没产出也没提问 -> 先方向判断+提问
    pending = plan_fusion_stage1_retry("我先把源书读完。", asked_user=False)
    assert pending["stage"] == "direction_pending"
    assert "可迁移基因" in pending["prompt"]

    # 旧三套形态 -> 回到候选制，不补拍板卡
    partial = plan_fusion_stage1_retry(GOOD, asked_user=True)
    assert partial["stage"] == "plans_incomplete"
    assert "候选" in partial["prompt"]
    assert "拍板对比卡" in partial["prompt"]  # 明确说不要再补
    assert "不要再补拍板对比卡" in partial["prompt"]


def test_fake_candidates_blocked_by_diversity_check():
    issues = validate_fusion_stage1(FAKE_CANDIDATES)
    joined = "\n".join(issues)
    assert "差异度不足" in joined
    assert "变量表" in joined
    plan = plan_fusion_stage1_retry(FAKE_CANDIDATES, asked_user=True)
    assert plan["stage"] == "candidates_incomplete"
    assert "变量表" in plan["prompt"] and "精准打脸" in plan["prompt"]


def test_expansion_missing_packaging_blocked():
    issues = validate_fusion_stage1(EXPANSION_MISSING_PACKAGING)
    joined = "\n".join(issues)
    assert "书名" in joined and "简介" in joined and "微试演" in joined
    assert "循环表" in joined
    assert "叙事数值无依据" in joined
    plan = plan_fusion_stage1_retry(EXPANSION_MISSING_PACKAGING, asked_user=True)
    assert plan["stage"] == "expansion_incomplete"
    assert "微试演" in plan["prompt"]


def test_stage_aware_direction_cannot_cover_fake_candidates():
    # 方向判断齐全 + 假候选：按最高阶段（候选）判，不许任一齐全即过
    assert validate_fusion_stage1(DIRECTION_ONLY + "\n" + FAKE_CANDIDATES) != []


def test_justified_narrative_number_passes():
    assert validate_fusion_stage1(EXPANSION) == []


def test_direction_missing_ab_blocked():
    text = "方向判断：可迁移基因三条。关键分歧两条。"
    issues = validate_fusion_stage1(text)
    assert any("a/b" in i for i in issues)
