"""今日创作风向标：把榜单快照变成可执行的市场简报。

契约对齐炼字工坊 `/api/fanqie/writing-trends`（2026-10-23 实抓）：
- report: headline / overview / readerMood / laneTrend / topicOpportunity / commercialAdvice / riskNotes
- hotWords: word / reason / usage
- inspirations: title / hook / coreSetting / protagonist / conflict / goldenFinger / openingScene / sellingPoints / keywords
- writingToolkit: titlePatterns / openingHooks / characterArcs / plotDevices / avoidPitfalls

设计边界：
- 只读本地榜单快照，不抓站外数据；LLM 只做归纳，不允许编造榜单外的书。
- LLM 失败/超时/JSON 不合法时回退确定性启发式，并标注 source=heuristic。
- 缓存按“快照日期 + 平台/榜种/性别/分类 + 榜单指纹”失效。
- 同时输出前端兼容别名（headline/thesis/hot_terms/...），避免旧组件断。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "creation_trend"


def _resolve_cache_dir() -> Path:
    import os
    # CACHE_DIR 被显式改过（测试注入 tmp_path）时以它为准，
    # 否则环境变量会绕过测试隔离、读到真实缓存。
    default = Path(__file__).resolve().parents[2] / "data" / "creation_trend"
    if Path(CACHE_DIR) != default:
        return Path(CACHE_DIR)
    data_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "creation_trend"
    return CACHE_DIR


def _llm_timeout() -> float:
    import os
    try:
        v = float(os.getenv("CREATION_TREND_LLM_TIMEOUT", "180") or "180")
    except (TypeError, ValueError):
        v = 180.0
    return max(15.0, min(v, 300.0))


def _trend_total_budget() -> float:
    """风向标一次生成的总时限（秒）。

    以前每一步各有超时（主跑 240 + 结构化补跑 120 + 备胎再来一轮 +
    书名打磨 180×2 + 防重复重写 240…），串行最坏能跑二十多分钟，
    前端 400 秒先超时、按钮一直转圈，用户以为卡死（2026-12-22 实测）。
    现在整次生成一个总预算，各步只能用剩下的时间，预算耗尽就回退兜底/跳过打磨，
    保证请求在前端超时前有终点。
    """
    import os
    try:
        v = float(os.getenv("CREATION_TREND_TOTAL_TIMEOUT", "300") or "300")
    except (TypeError, ValueError):
        v = 300.0
    return max(60.0, min(v, 360.0))


def _llm_model() -> tuple[str, str]:
    """获取风向标生成模型：优先使用系统当前活跃/默认模型，支持环境变量显式指定。"""
    import os
    if "CREATION_TREND_MODEL" in os.environ:
        return (
            os.environ["CREATION_TREND_MODEL"],
            os.environ.get("CREATION_TREND_PROVIDER", "nvidia"),
        )
    try:
        from app.core.llm_helper import get_default_model_from_config
        provider, model_id, api_key, base_url = get_default_model_from_config()
        if model_id and provider:
            return model_id, provider
    except Exception as exc:
        logger.debug("[CreationTrend] 获取默认模型配置失败: %s", exc)
    return (
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "nvidia",
    )

def _trend_backup_model(exclude: str = "") -> Optional[tuple]:
    """默认模型失败时的「备胎」：配置里第一个已启用、非图像、与失败模型不同的模型。

    只在调用方**没有显式指定模型**时启用（显式指定 = 就想用它，换掉会失去可复现性）。
    实测价值：默认 nvidia/glm-5.3-flash 生成大 JSON 常超时熔断，而 agnes-3.0-flash
    在同机握手只要 1.4s，一直是空着的。
    """
    try:
        from app.core.llm_helper import load_model_config

        cfg = load_model_config() or {}
        for m in cfg.get("models") or []:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid or mid == exclude or not m.get("enabled", True):
                continue
            prov = str(m.get("provider") or m.get("providerId") or "").strip()
            if not prov:
                continue
            caps = [str(c).lower() for c in (m.get("capabilities") or [])]
            inputs = [str(c).lower() for c in (m.get("inputTypes") or [])]
            name = str(m.get("name") or "").lower()
            if "image" in name or any("image" in c for c in caps + inputs):
                continue
            return (mid, prov)
    except Exception as exc:
        logger.debug("[CreationTrend] 选备胎模型失败: %s", exc)
    return None


_GENERIC_TAGS = {
    "小说", "作品", "男生", "女生", "男频", "女频", "连载", "完本", "免费",
    "热门", "推荐", "精品", "签约", "VIP", "都市", "玄幻",
}


def _safe_text(v: Any, limit: int = 240) -> str:
    s = str(v or "").strip()
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+", " ", s)
    # 扫榜书名/简介进入 AI 前也必须过同一套误映射纠偏，
    # 例如“神通老”必须纠正为“神通者”。
    try:
        from app.services.pua_mapping import clean_ranking_text
        s = clean_ranking_text(s)
    except Exception:
        logger.debug('[creation_trend] 忽略异常', exc_info=True)
    return s[:limit]


def _clamp_title_15(title: Any) -> str:
    """将所有灵感推荐书名严格控制在 15 字以内（去书名号与尾部多余标点）。"""
    s = _safe_text(title, 60).strip("《》「」『』\"'“”‘’ ")
    if len(s) <= 15:
        return s
    cut = s[:15].rstrip("：:，,、；;—-· ")
    return cut or s[:15]



# ---- 书名质量门 v5（2026-12-19 用户判 v4 真跑四条只有《宿舍求生：我不当圣母了》看得过去） ----
# v5 拆解（用户标准，正/负锚点校准）：
#   下限锚点《宿舍求生：我不当圣母了》封顶74（用户补充：只是四条里唯一看得下去，
#     不是水平标准，还要提高）：有可代入场景+态度，但场景+题材拼贴、无具体冲突
#     事件/众人反应/悬念，态度短语也是借来的——这只是及格线。胜出须明显高过它。
#   正锚点是在榜高品质名句：《末世：全小区重生，我不当圣母了》100（场景+众人
#     前提翻转+态度）、《全球死考：刚下刑场你让我去考试》96、《系统想害我，
#     我选择上交国家》92（具体冲突+态度选择+梗）。
#   负锚点1《末世签字即封楼，我不当圣母了》90->封顶74：前半是机制黑话（谁让签？
#     签了为什么封楼？读者无从代入），后半直接复刻锚点短语「不当圣母」——没有
#     具体场景承接态度，梗是借来的，两个钩子互不因果。
#   负锚点2《全县唯一入殓师，诡异都跪喊我大嫂》88-><80：猎奇身份+众人跪喊堆梗，
#     全县是抽象范围不是代入场景，主角没有态度/选择，「大嫂」称呼无来由，
#     只有身份猎奇和泛化爽感，没有一件事在发生。
#   负锚点3《给仙帝办完葬礼，我变回12岁》85-><80：两个猎奇事件拼贴无因果
#     （办葬礼为什么变回12岁？变小了要干什么？），无代入场景、无主角态度，
#     悬念是困惑不是好奇。
# v5 规则：90 档核心门=可代入场景+主角明确态度/选择（缺一封顶88）；
#   机制黑话+锚点短语复刻封顶74；猎奇身份+跪喊堆梗（无场景无态度）封顶74；
#   无因果事件拼贴（无场景无态度）封顶74。v4 为候选量身加的强反差/梗词
#   （全X唯一/给X办完/变回N岁/喊我大嫂等）删除——唯一性、猎奇服务、年龄变化
#   本身不是反差。
# v3 病灶（实测）：关键词堆分——题材/身份/场景/事件/反差各给固定分，生成句把词堆齐就
# 71-83「压线及格」，而真实在榜 TOP50 书名用 v3 打分中位只有 43 分（《系统想害我，
# 我选择上交国家》77、《全球死考：刚下刑场你让我去考试》77 是真实高热里最高的之一）。
# 即 v3 分数与真实品质脱钩：结构齐全 != 让人想点。
# v4 标尺（校准到在榜高品质锚点，分数是内部相对标尺）：
#   90 档 高品质：结构齐 + 至少 3 个品质要素（强反差句式/众人反应/梗与口语传播/
#        悬念留白/画面特异），一秒有画面、有梗、想点开看第一章怎么收场。
#        锚点《末世：全小区重生，我不当圣母了》《恐怖游戏：开局皮嫁骨吓哭全球！》
#   80 档 可用：结构齐 + 2 个品质要素，反差或梗至少占一个，胜出门槛线。
#        锚点《系统想害我，我选择上交国家》《开局诡宅，我被乘客当成厉诡》
#   70 档 压线结构句：题材+身份/场景+事件齐全但品质要素 <=1，结构对、不好看，
#        封顶 70，胜出门槛下淘汰（v3 胜出句多属此档）。
#   <60 模板功能句/文艺怪句/只有机制没有事件，封顶不变。
# 生成机制：每条灵感先发散 20 候选 -> 后端打分 -> 模型按标尺批判淘汰并对 Top 重写
# 打磨一轮（_polish_titles）-> 合并选优，胜出 <80 的灵感淘汰不凑数；兜底模板
# 过不了 80 时明示降级（titleDegraded），不冒充高品质。
TITLE_PASS_SCORE = 80
TITLE_QUALITY_SCORE = 90
# 真标尺（沙箱 crawler.db 番茄在榜 1903 本去重实测，2026-12-19）：
# 高热书名卖的是「一件反常的具体事」不是功能清单——《系统想害我，我选择上交国家》
# 《开局诡宅，我被乘客当成厉诡》《末世：全小区重生，我不当圣母了》
# 《全球死考：刚下刑场你让我去考试》：具体身份/场景 + 反常行为或结果 + 反差/悬念，
# 口语化，能脑补第一章画面。结构占比：逗号分段 46%、冒号 33%、带数字 27%、问号 10%；
# 长度中位 14 字、97% <=15 字。
# v2 为什么不及格：奖励「题材：我有无限X / 我囤了亿吨X」功能占有句——这类短语在
# 1903 本在榜书名中出现 0 次（我有无限/无限物资/囤了/亿吨/我能看见/通关提示全为 0，
# 囤仅 0.4%、我有仅 0.6%）；且「我」冒充身份、题材与卖点同词重复计分、亿冒充钩子，
# 模板句虚高到 90。v3：模板功能句封顶，画面/反差/悬念才是高分项，90 分须四项齐。
_TITLE_GENRE = ("规则怪谈", "怪谈", "怪异", "诡异", "副本", "末世", "末日", "废土", "求生",
                "庇护所", "国运", "重生", "穿越", "修仙", "玄幻", "仙侠", "都市",
                "高武", "灵气复苏", "丧尸", "污染", "惊悚", "悬疑", "灵异", "科幻",
                "星际", "机甲", "异能", "觉醒", "种田", "年代", "豪门", "总裁",
                "快穿", "宫斗", "宅斗", "古言", "现言", "武道", "江湖", "朝堂",
                "监狱", "医院", "学校", "直播", "游戏", "神明", "克苏鲁", "调查局",
                "恐怖", "列车", "公路", "荒岛", "天灾", "极寒", "诡宅", "死考", "系统",
                "武侠", "异世界", "盗墓", "风水", "狐仙", "序列", "恋综", "苦主",
                "缝尸", "入殓", "殡葬", "仙帝", "宗门", "诡城", "灵堂", "鬼", "永夜", "尸变")
# 具体身份（「我」不算身份，单独只给 3 分——v2 把「我」当身份 +15 是虚高源头之一）
_TITLE_IDENTITY = ("法官", "调查员", "工匠", "狙击手", "医生", "教师", "警察", "狱警",
                   "收容员", "守夜人", "打更人", "仵作", "账房", "司机", "厨师", "保安",
                   "公务员", "实习生", "助理", "判官", "巡检", "维修工", "快递员", "道士",
                   "天师", "师父", "赘婿", "女帝", "皇帝", "王爷", "王妃", "夫人", "少爷",
                   "小姐", "首富", "农民", "渔民", "猎户", "郎中", "枪手", "队长",
                   "乘客", "邻居", "全班", "同桌", "村民", "房东", "老板", "杂役",
                   "路人甲", "预言家", "欺诈师", "法医", "萌娃", "虫母", "大佬",
                   "帮主", "无常", "夫君", "大人", "老婆", "员工", "黄毛", "榜一", "明星",
                   "入殓师", "殡葬师", "验房师", "骑手", "黄牛", "缝尸人", "面馆老板", "祖师爷", "验尸官",
                   "婆婆", "儿媳", "嫡女", "庶女", "太后", "皇后", "贵妃", "丫鬟", "新娘", "闺蜜")
# 具体场景/物件：能脑补画面的落点（保安亭/刑场/诡宅式，在榜高热常用）
_TITLE_SCENE = ("保安亭", "刑场", "诡宅", "列车", "小区", "学校", "医院", "监狱", "宿舍",
                "教室", "考场", "宾馆", "村庄", "县城", "仓库", "安全屋", "庇护所",
                "精神病院", "公路", "荒岛", "副本", "门外", "夜里", "第一夜", "灵堂", "葬礼", "宗门口",
                "婆家", "娘家", "婚礼", "产房", "冷宫", "后宫", "月子中心",
                "国家", "全校", "全场", "祭品", "恐怖游戏", "终焉", "噩梦", "破庙", "班级", "世界")
# 反常行为/结果：谁对谁做了什么、结果多离谱（卖点写成事件，不是功能）
_TITLE_ACTION = ("暴富", "吓哭", "上交", "熬死", "挖矿", "卖房", "包租", "不当", "掀",
                 "收编", "收容成", "举报", "交了白卷", "开店", "收房租", "定刑期",
                 "主宰", "假扮", "镇百鬼", "升级万物", "躺平", "摆烂", "享乐",
                 "殴打", "抢了", "偷了", "杀了", "吃了", "养了", "种田", "卖了",
                 "收租", "开成", "逃命", "兑换", "坦白", "自爆", "破防", "致富",
                 "成神", "长生", "复活", "听得见", "说谎", "喊我", "当成", "选中",
                 "出手", "成了", "全重生", "都重生", "站着", "去考试", "交白卷", "夜会",
                 "诱哄", "撞见", "验尸", "认错", "跑路", "中奖", "主宰", "掀起", "死后",
                 "举报", "肘击", "收租", "吓哭", "熬死", "镇", "殴打", "抢机缘",
                 "挖矿", "暴富", "上交", "交白卷", "享乐", "破防", "喊我", "当成",
                 "假扮", "夜会", "验尸", "复苏", "出手", "躺平", "摆烂", "降临", "没重生",
                 "跪喊", "排队", "办葬礼", "盖棺", "变回", "收摊", "卖功法", "缝", "镇",
                 "喂火", "定损", "理赔", "验尸", "收破烂", "熔出", "投诉", "不嫁", "离婚", "退婚")
# 反差/身份错位
_TITLE_CONTRAST = ("却", "竟", "反手", "反杀", "没想到", "说好", "你管这叫", "谁说",
                   "凭什么", "被迫", "无所谓", "别人", "害我", "我自己", "什么叫", "被拉进", "就我", "全球", "全民", "全都",
                   "只有我", "唯独", "偏偏", "刚", "才知", "原来", "错位", "假扮")
# 悬念/结果好奇
_TITLE_SUSPENSE = ("？", "?", "怎么", "谁", "咋", "吗", "才知", "发现",
                   "没想到", "没了", "不对劲", "警告", "没重生", "我自己", "门外站着",
                   "变回", "没人记得", "忘了我的脸")
_TITLE_COLLOQUIAL = ("无所谓", "咋", "诶", "香", "摆烂", "躺平", "苟", "肝", "破防",
                     "不当圣母", "你让我", "我选择", "会上瘾", "阴到", "最野")
# 强反差句式（品质要素）：不是有「却/刚」就算，要形成预期翻转的完整句式
_TITLE_STRONG_CONTRAST = (
    r"说好.{1,8}却", r"你管.{0,6}叫", r"别人.{1,8}我", r"全.{1,5}就我",
    r"被.{0,4}当成", r"什么叫", r"无所谓", r"害我.{0,8}我选择",
    r"刚.{1,8}就", r"不当", r"反手", r"偏偏", r"唯独", r"只有我",
    r"不是.{1,6}是", r"以为.{1,8}结果", r"谁说", r"凭什么",
    r"死后.{0,6}(掀|成|变)", r"重生.{0,6}没", r"没重生", r"就我没",
    r"刚.{1,8}你让我", r"你让我去", r"下刑场", r"开局.{1,8}吓哭",
)
# 众人反应（品质要素）：旁人/群体被主角行为波及，画面有第二张脸
_TITLE_CROWD = ("全小区", "全球", "全班", "全校", "全场", "村民", "乘客", "邻居",
                "各国", "所有人", "众人", "全世界", "NPC", "诡异们", "怪物们",
                "同事", "同学", "全村", "全城", "观众", "弹幕", "网友",
                "全楼", "全基地", "全公司", "全家", "娘家人", "婆家人")
_TITLE_CROWD_REACTION = ("吓哭", "破防", "喊我", "当成", "重生", "没重生", "跪",
                         "疯了", "傻眼", "震惊", "围观", "举报", "求我", "怕我",
                         "认我", "叫我", "追着", "躲着", "排队", "跪求", "别签字")
# 梗/口语传播（品质要素）：能被读者复述转发的具体短语，不是泛口语词
_TITLE_MEME = ("上交国家", "不当圣母", "交白卷", "无所谓", "摆烂", "躺平", "享乐",
               "暴富", "破防", "会上瘾", "阴到没边", "肘击", "收租",
               "举报了", "我举报", "吓哭全球", "熬死", "镇百鬼", "殴打黄毛",
               "皮嫁骨", "会出手", "躺平香", "不当人", "摆烂了", "苟命",
               "吃利息", "收房租", "当祭品", "当NPC",
               "跪求", "假扮神明")
_TITLE_DECLARATION = ("封神", "无敌", "最强", "成神", "登顶", "横推", "碾压", "吊打",
                      "称王", "问鼎", "傲视", "杀穿")
_TITLE_CLICHE = ("签到", "系统流", "我为", "从零开始")
_TITLE_VAGUE = ("职业技能", "技能", "能力", "力量", "命运", "之路", "传奇", "崛起")
# 模板功能句（v2 高分句式，在榜 1903 本中 0 命中）：功能占有/数量宣告，不是事件
_TITLE_TEMPLATE = ("我有无限", "无限物资", "无限淡水", "囤了亿吨", "亿吨物资", "亿吨水",
                   "囤满仓库", "囤满了", "我能看见通关提示", "通关提示", "无限升级",
                   "无限叠", "觉醒收容职业", "我有复活次数", "囤满安全屋")
_TITLE_FUNCTION = ("无限", "升级", "觉醒", "系统", "空间", "物资", "淡水", "囤",
                   "签到", "金手指", "异能", "商城", "面板", "复制", "吞噬", "提取")
_TITLE_MUNDANE = ("银行", "探监", "社保", "工资条", "退休金", "房租", "物业", "的税",
                  "交税", "纳税", "罚款单", "存成了", "永久账户")
_TITLE_ABSTRACT = ("污染", "怪谈", "怪异", "诡异", "规则", "不可名状")
# v5 核心门：可代入场景（读者自己住过/上过/干过的地方，两难一秒成立；
# 全县/全球/全宗是抽象范围不算）+ 主角明确态度/选择（拒绝/选择/摆烂式表态）
_TITLE_EVERYDAY_SCENE = ("宿舍", "小区", "班级", "全班", "教室", "学校", "公司",
                         "办公室", "家里", "家门口", "村里", "全村", "邻居", "同桌",
                         "室友", "房东", "楼下", "楼上", "门外", "考场", "医院", "婆家", "娘家", "婚礼",
                         "列车", "宾馆", "保安亭", "刑场", "诡宅", "村庄", "县城")
_TITLE_ATTITUDE = ("不当", "不救", "不管", "不借", "不开门", "拒绝", "我选择",
                   "偏不", "就不", "摆烂", "躺平", "举报", "上交",
                   "反手", "无所谓", "不陪", "不伺候", "不养", "自己滚",
                   "你让我", "不带他", "不带她", "关门", "不嫁", "不娶", "离婚")
# 猎奇身份：靠职业本身猎奇、读者无代入的身份（堆梗降权用）
_TITLE_NOVELTY_IDENTITY = ("入殓师", "殡葬师", "缝尸人", "验尸官", "仵作",
                           "打更人", "守夜人", "收容员", "验房师", "黄牛")
# 锚点短语：从在榜名句借来的梗，没有具体场景承接就是复刻
_TITLE_ANCHOR_PHRASE = ("不当圣母", "上交国家", "吓哭全球", "全小区重生", "反手举报")
# 机制黑话：X即Y式规则宣告，读者不知道谁在逼谁、为什么（签字即封楼）
_TITLE_OPAQUE_MECHANISM = (r"(签字|签了|盖章|按手印|投票|登记|报名)即",
                           r"即(封楼|封城|锁门|清零|淘汰|抹杀)")


def score_title(title: Any, *, evidence_terms: Optional[List[str]] = None) -> Dict[str, Any]:
    """书名打分 v5（0-100）：品质要素分，不是关键词堆分。

    结构分（<=38）：题材/身份/场景/事件/长度/分段——齐全只是入场券。
    品质要素（决定档位）：强反差句式 +20、众人反应 +18、梗/口语传播 +18、
    悬念留白 +16、画面特异 +12；反差+梗同现 +8、众人+反差同现 +6（传播性）。
    档位封顶：品质要素 0 个封顶 70（压线结构句）、1 个封顶 79、2 个封顶 88，
    >=3 个才可能 90+。模板功能句封顶 58、只有功能没事件封顶 60、怪句封顶 55。
    胜出门槛 TITLE_PASS_SCORE=80（见 _normalize_inspirations / _polish_titles）。
    """
    t = _clamp_title_15(title)
    if not t:
        return {"title": "", "score": 0, "basis": "空书名", "features": [], "quality": []}
    ev = [str(x) for x in (evidence_terms or []) if str(x).strip()]
    score = 0
    reasons: List[str] = []
    features: List[str] = []
    quality: List[str] = []

    def _hit(words) -> str:
        return next((w for w in words if w in t), "")

    genre = _hit(_TITLE_GENRE) or next((w for w in ev if len(w) >= 2 and w in t), "")
    identity = _hit(_TITLE_IDENTITY)
    scene = next((w for w in _TITLE_SCENE if w in t and w != genre), "")
    action = _hit(_TITLE_ACTION)
    contrast = _hit(_TITLE_CONTRAST)
    suspense = _hit(_TITLE_SUSPENSE)
    colloquial = _hit(_TITLE_COLLOQUIAL)
    template = _hit(_TITLE_TEMPLATE)
    function = _hit(_TITLE_FUNCTION)
    has_number = any(c.isdigit() for c in t) or bool(
        re.search(r"[一二三四五六七八九十百千万亿][个年月日夜次倍层级名]", t))
    # --- 结构分（入场券，堆满也只有 38） ---
    if genre:
        score += 8; features.append("题材"); reasons.append(f"题材「{genre}」+8")
    else:
        reasons.append("缺题材信号，读者不知道看什么")
    if identity:
        score += 6; features.append("身份"); reasons.append(f"具体身份「{identity}」+6")
    elif "我" in t:
        score += 2; reasons.append("只有「我」不算身份+2")
    if scene:
        score += 6; features.append("场景"); reasons.append(f"具体场景「{scene}」+6")
    if action:
        score += 12; features.append("事件"); reasons.append(f"反常行为/结果「{action}」+12")
    if 11 <= len(t) <= 15:
        score += 4; reasons.append("长度在榜单带内+4")
    elif 8 <= len(t) <= 10:
        score += 2; reasons.append("偏短+2")
    elif len(t) < 6:
        score -= 8; reasons.append("过短玄虚-8")
    if any(p in t for p in ("：", ":", "，")):
        tail = re.split(r"[：:，]", t, maxsplit=1)[-1]
        if any(w in tail for w in _TITLE_ACTION + _TITLE_CONTRAST + _TITLE_SUSPENSE):
            score += 2; reasons.append("分段后半是事件+2")
        elif template:
            score -= 4; reasons.append("分段后半是功能宣告-4")
    if has_number and not template:
        score += 3; features.append("数字"); reasons.append("具体数字+3")
    # --- 品质要素（决定 70/80/90 档） ---
    strong = next((p for p in _TITLE_STRONG_CONTRAST if re.search(p, t)), "")
    if strong:
        score += 20; quality.append("强反差"); features.append("强反差")
        reasons.append("强反差句式（预期翻转）+20")
    crowd = _hit(_TITLE_CROWD)
    if identity and identity == crowd:
        score -= 6; features.remove("身份")
        reasons.append("身份与众人同词不重复计分-6")
    if scene and scene == crowd:
        score -= 6; features.remove("场景")
        reasons.append("场景与众人同词不重复计分-6")
    crowd_react = _hit(_TITLE_CROWD_REACTION)
    if crowd and (crowd_react or action or strong):
        score += 18; quality.append("众人反应"); features.append("众人反应")
        reasons.append(f"众人反应「{crowd}」+18")
    meme = _hit(_TITLE_MEME) or (colloquial if colloquial in ("咋", "诶", "香") else "")
    if meme:
        score += 18; quality.append("梗"); features.append("梗")
        reasons.append(f"梗/口语传播「{meme}」+18")
    if suspense:
        score += 16; quality.append("悬念"); features.append("悬念")
        reasons.append(f"悬念留白「{suspense}」+16")
    # 画面特异：具体场景/身份 + 反常行为同现，能脑补第一章（只有题材词+动词不算）
    if action and (scene or identity) and (strong or crowd or suspense or meme):
        score += 12; quality.append("画面"); features.append("画面")
        reasons.append("画面特异（具体落点+反常行为）+12")
    if "强反差" in quality and "梗" in quality:
        score += 8; reasons.append("反差+梗同现，传播性+8")
    if "众人反应" in quality and "强反差" in quality:
        score += 6; reasons.append("众人+反差同现+6")
    # --- 罚分与封顶 ---
    decl = [w for w in _TITLE_DECLARATION if w in t]
    if decl:
        pen = min(24, 12 * len(decl)); score -= pen
        reasons.append(f"结果宣告「{'/'.join(decl)}」-{pen}")
    for w in _TITLE_CLICHE:
        if w in t:
            score -= 12; reasons.append(f"套路词「{w}」-12")
    if _hit(_TITLE_VAGUE) and not action:
        score -= 6; reasons.append("卖点空泛-6")
    weird = bool(_hit(_TITLE_MUNDANE) and _hit(_TITLE_ABSTRACT)
                 and not contrast and not suspense)
    if weird:
        score -= 16; reasons.append("文艺怪句（抽象词+日常比喻、无反差画面）-16")
    caps = []
    if template:
        caps.append(58)
        reasons.append(f"模板功能句「{template}」封顶58（在榜1903本0命中）")
    if function and not action and not strong:
        caps.append(60)
        reasons.append("只有功能词没有事件，封顶60")
    if not genre:
        caps.append(62 if len(quality) < 2 else 79)
        reasons.append("缺题材信号，封顶79（词堆品质要素不冒充高品质）")
    if not action and not strong and not suspense:
        caps.append(64)
        reasons.append("没有事件/反差/悬念，封顶64")
    if weird:
        caps.append(55)
    # --- v5 核心门与降权（用户判 v4 四条只有宿舍求生看得过去） ---
    everyday = _hit(_TITLE_EVERYDAY_SCENE)
    # 态度须是完整表态：「我不当」无宾语不算态度（词堆刷分实证 100 分）
    attitude = _hit(tuple(w for w in _TITLE_ATTITUDE if w != "不当"))
    if not attitude and re.search(r"不当.{1,5}$|不当.{1,4}[，。？！]", t):
        attitude = "不当…"
    anchor_phrase = _hit(_TITLE_ANCHOR_PHRASE)
    if everyday and attitude:
        score += 6; features.append("代入场景+态度")
        reasons.append(f"可代入场景「{everyday}」+主角态度「{attitude}」+6（90档核心门）")
    elif not (attitude and _hit(("害我", "被迫", "选中", "逼我"))):
        caps.append(88)
        reasons.append("缺可代入场景+态度（或具体冲突+态度选择），封顶88")
    # 及格线封顶：只有场景+借来的态度短语、没有具体冲突事件/众人/悬念
    # （宿舍求生式），只是看得下去，封顶74，胜出必须明显高过这条线
    if _hit(_TITLE_ANCHOR_PHRASE) and everyday and not crowd and not suspense:
        caps.append(74)
        reasons.append("只有场景+态度短语、无具体冲突事件，及格线封顶74")
    # 锚点组合复刻：把在榜名句的场景/前提+态度整套搬过来换个标点，不是新书名
    if ("重生" in t and "不当圣母" in t and t != "末世：全小区重生，我不当圣母了") or \
            ("选中当祭品" in t and "举报" in t):
        caps.append(74)
        reasons.append("锚点组合复刻（前提+态度整套照搬名句），封顶74")
    # 锚点梗短语本身不给高分：新书名里出现不当圣母/上交国家/吓哭全球，
    # 梗是借来的（真锚点原名除外），封顶79逼模型从本设定长新梗
    if re.search(r"不当(那个谁|大哥|谁)", t):
        caps.append(74)
        reasons.append("态度对象含糊（不当那个谁式），读者不知道拒绝什么，封顶74")
    if anchor_phrase and t not in ("末世：全小区重生，我不当圣母了",
                                   "系统想害我，我选择上交国家",
                                   "恐怖游戏：开局皮嫁骨吓哭全球",
                                   "恐怖游戏：开局皮嫁骨吓哭全球！"):
        caps.append(79)
        reasons.append(f"锚点梗「{anchor_phrase}」是借来的，新书名封顶79")
    opaque = next((p for p in _TITLE_OPAQUE_MECHANISM if re.search(p, t)), "")
    if opaque:
        caps.append(74)
        reasons.append("机制黑话（X即Y规则宣告，读者无从代入）封顶74")
    # 锚点短语复刻：无代入场景、且前半没有具体冲突/事件承接（害我/皮嫁骨式
    # 真冲突不算复刻），只是把名句的梗贴到空壳上
    if anchor_phrase and not everyday and not _hit(("害我", "皮嫁骨", "被当成", "刚下", "开局")):
        caps.append(74)
        reasons.append(f"锚点短语「{anchor_phrase}」无场景无具体冲突承接，复刻封顶74")
    novelty = _hit(_TITLE_NOVELTY_IDENTITY)
    kneel_shout = bool(re.search(r"跪(喊|求|拜)|喊我(大嫂|祖宗|老板|判官|大哥|爷爷)", t))
    if novelty and kneel_shout and not attitude and not everyday:
        caps.append(74)
        reasons.append(f"猎奇身份「{novelty}」+跪喊堆梗，无场景无态度，封顶74")
    splice = bool(re.search(r"(办完|送走|埋了|缝完|超度完).{0,6}[，,].{0,4}(变回|变成|穿越回|成了|回到)", t))
    if splice and not attitude and not everyday:
        caps.append(74)
        reasons.append("无因果事件拼贴（猎奇事件+状态变化，无场景无态度）封顶74")
    # 档位封顶：结构再齐，品质要素不够也不许冒充高分（v3 压线病灶）
    qn = len(quality)
    if qn == 0:
        caps.append(70); reasons.append("品质要素0个，压线结构句封顶70")
    elif qn == 1:
        caps.append(79); reasons.append("品质要素只有1个，封顶79（未达80门槛）")
    elif qn == 2:
        caps.append(88); reasons.append("品质要素2个，封顶88（90档须>=3个）")
    if caps:
        score = min(score, min(caps))
    return {"title": t, "score": max(0, min(100, score)),
            "basis": "；".join(reasons) or "无明显钩子",
            "features": features, "quality": quality}


# 基因词 -> 书名里能用的具体题材词：分类名（悬疑脑洞/科幻末世）和抽象基因
# （信息差/载具升级）塞进书名是病句（「刚进悬疑脑洞」），必须先映射。
_TITLE_GENE_MAP = {
    "悬疑脑洞": "规则怪谈", "科幻末世": "末世", "都市脑洞": "都市",
    "玄幻脑洞": "玄幻", "历史脑洞": "古代", "古言脑洞": "古言",
    "现言脑洞": "现言", "悬疑灵异": "灵异", "废土求生": "废土",
    "末日囤货": "末日", "载具升级": "列车", "信息差": "规则怪谈",
    "概念异能": "异能", "金手指错位": "玄幻", "设定流": "玄幻",
}


def _title_gene(word: str) -> str:
    w = str(word or "").strip()
    if w in _TITLE_GENE_MAP:
        return _TITLE_GENE_MAP[w]
    for suf in ("求生", "升级", "囤货", "脑洞"):
        if w.endswith(suf) and len(w) > len(suf):
            base = w[: -len(suf)]
            if any(g in base or base in g for g in _TITLE_GENRE):
                return base
    return w



def pick_best_title(candidates: List[Any], *, exclude: Optional[set] = None,
                    evidence_terms: Optional[List[str]] = None) -> Dict[str, Any]:
    """候选书名打分选优；与榜上书/历史灵感重名或近似句式（bigram>0.6）直接剔除。
    返回全部候选（最多 12 个）供卡面备选与验收对照。"""
    exclude = {str(x).strip() for x in (exclude or set()) if str(x).strip()}
    scored, seen = [], set()
    for c in candidates or []:
        raw = c.get("title") if isinstance(c, dict) else c
        if len(str(raw or "").strip("《》「」『』\"\'“”‘’ ")) > 15:
            continue  # 超长候选剔除，不截断成病句
        t = _clamp_title_15(raw)
        if not t or t in seen:
            continue
        seen.add(t)
        if t in exclude or any(_bigram_similarity(t, e) > 0.6 for e in exclude):
            continue
        scored.append(score_title(t, evidence_terms=evidence_terms))
    scored.sort(key=lambda x: -x["score"])
    # 候选内部去近重复（v3 更严）：bigram>0.5 或同模板骨架只留一条，
    # 8 个候选不能是同一句式换词（v2 囤亿吨连排四条就是这么来的）
    def _skeleton(t: str) -> str:
        for w in _TITLE_TEMPLATE + _TITLE_GENRE:
            t = t.replace(w, "X")
        return re.sub(r"[0-9一二三四五六七八九十百千万亿]", "N", t)
    kept: List[Dict[str, Any]] = []
    for c in scored:
        if any(_bigram_similarity(c["title"], k["title"]) > 0.5 for k in kept):
            continue
        sk = _skeleton(c["title"])
        if len(sk) >= 4 and any(_skeleton(k["title"]) == sk for k in kept):
            continue
        if sum(1 for k in kept if k["title"][:4] == c["title"][:4]) >= 2:
            continue  # 同一开头最多留 2 条，8 候选不能全是「末日列车：我…」
        # 概念级去重：共享标志性词组（幼崽/被动技/上交国家）的同概念换词最多留 2 条
        _common = set(_TITLE_GENRE) | {"我被", "成了", "我成", "大家", "所有", "第一"}
        def _grams(t):
            return {t[i:i+2] for i in range(len(t) - 1)} - _common
        cg = _grams(c["title"])
        if sum(1 for k in kept if cg & _grams(k["title"])) >= 2:
            continue
        kept.append(c)
    best = kept[0] if kept else {"title": "", "score": 0, "basis": "无可用候选", "features": [], "quality": []}
    return {**best, "candidates": kept[:12]}


def _as_list(v: Any, limit: int = 8) -> List[str]:
    if isinstance(v, list):
        return [_safe_text(x, 200) for x in v if _safe_text(x, 200)][:limit]
    if isinstance(v, str) and v.strip():
        return [_safe_text(v, 200)][:limit]
    return []


def _parse_tags(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [_safe_text(t, 20) for t in raw if _safe_text(t, 20)]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            val = json.loads(s)
            if isinstance(val, list):
                return [_safe_text(t, 20) for t in val if _safe_text(t, 20)]
        except Exception:
            logger.debug('[creation_trend] 忽略异常', exc_info=True)
        return [_safe_text(t, 20) for t in re.split(r"[,，/|、\s]+", s) if _safe_text(t, 20)]
    return []


def _book_line(i: int, b: Dict[str, Any]) -> str:
    tags = "、".join(_parse_tags(b.get("tags"))[:6]) or "无标签"
    desc = _safe_text(b.get("description"), 160) or "无简介"
    return (
        f"{i + 1}. 《{_safe_text(b.get('name'), 40)}》 作者:{_safe_text(b.get('author'), 30)} "
        f"| 标签:{tags} | 热度:{b.get('weeklyClicks') or b.get('heat') or 0} "
        f"| 收藏:{b.get('collectionCount') or 0} | 简介:{desc}"
    )


def _top_tags(books: List[Dict[str, Any]], limit: int = 10) -> List[Tuple[str, int]]:
    counter: Dict[str, int] = {}
    for b in books:
        for t in _parse_tags(b.get("tags")):
            if t and t not in _GENERIC_TAGS and len(t) <= 12:
                counter[t] = counter.get(t, 0) + 1
    return sorted(counter.items(), key=lambda x: (-x[1], x[0]))[:limit]


_CONCEPT_RULES = [
    ("数值贬值", ("贬值", "物价", "亿倍", "商城", "降价", "通胀", "面板", "属性", "数值"),
     "把物价/战力折算成极端数字，读者一眼能看到阶层差。",
     "设定外界物价极高、主角系统物价极低，用微小付出换极道资源。"),
    ("降维养老", ("养老", "退休", "种田", "日常", "躺平", "经营", "无敌", "满级"),
     "满级大佬主动退守日常，用松弛感对冲高压竞争。",
     "主角开局是退役天花板，在现代/低武环境开小作坊，用漫不经心反衬周围惊骇。"),
    ("手搓工业", ("手搓", "作坊", "子弹", "工业", "军火", "机械", "黑火药", "工匠", "锻造", "炼器"),
     "废土/求生背景下，纯手工制造带来秩序重建与掌控感。",
     "从火药、弹壳、齿轮等基础消耗品切入，用参数优化逐步垄断资源。"),
    ("阵营搅局", ("汉东", "阵营", "派系", "空降", "官场", "名义", "势力", "家族", "王朝", "宗门", "朝堂"),
     "读者厌倦隐忍发育，更想看主角空降后直接掀桌。",
     "给主角不可动摇的官方/监察身份，开局撕破派系平衡，把两方大佬拖入自证。"),
    ("规则侵蚀", ("怪谈", "规则", "收容", "怪异", "克苏鲁", "诡异", "污染", "禁忌", "诅咒"),
     "怪谈流主角从逃生者变成规则本身，反向吞噬怪异。",
     "第一章完成生理/身份异变，让官方与邪祟同时误判，靠收容同类获得权柄。"),
    ("错位降临", ("错投", "错位", "重生", "年代", "投放", "求生", "千禧", "穿越", "转生", "召唤", "异世界"),
     "全民穿越/求生背景下，把主角投到错误但资源丰裕的时间点。",
     "同期宿主在荒野求生，主角在和平年代/上游时间线反向兜售资源，形成剪刀差。"),
]


_CATEGORY_TERMS = {
    "西方奇幻": ["领主种田", "种族战争", "西幻职业"],
    "东方仙侠": ["凡人流", "宗门内卷", "长生资源"],
    "科幻末世": ["废土求生", "载具升级", "末日囤货"],
    "都市日常": ["反内耗", "生活流", "烟火气"],
    "都市修真": ["都市长生", "灵气复苏", "扮猪吃虎"],
    "都市高武": ["武道面板", "高考武道", "气血堆叠"],
    "历史古代": ["权谋", "种田", "科举"],
    "战神赘婿": ["赘婿反转", "豪门打脸", "身份揭露"],
    "都市种田": ["年代经营", "物资差价", "返乡"],
    "传统玄幻": ["废柴逆袭", "血脉觉醒", "宗门大比"],
    "历史脑洞": ["历史推演", "工业革命", "制度降维"],
    "悬疑脑洞": ["规则怪谈", "副本", "信息差"],
    "都市脑洞": ["概念异能", "脑洞设定", "反套路"],
    "玄幻脑洞": ["金手指错位", "设定流", "诸天"],
    "悬疑灵异": ["民俗", "收容", "灵异调查"],
    "抗战谍战": ["谍战", "情报", "阵营"],
    "游戏体育": ["电竞", "副本", "体育竞技"],
    "动漫衍生": ["同人", "综漫", "角色收集"],
    "男频衍生": ["诸天", "影视", "角色扮演"],
}


_CONCEPT_CARDS = {
    "手搓工业": {
        "title": "废土黑作坊：从搓子弹开始",
        "hook": "别人抢物资，我在废墟里搓军火。",
        "coreSetting": "废土方舟底层没有工厂，只有黑作坊；主角用最原始的手工台，把弹壳、火药、齿轮做成可交易的硬通货。",
        "protagonist": "方舟最底层的军械修理工，手指有旧伤，算料比算账还快。",
        "conflict": "上层垄断图纸与原料，主角只能用废料反向仿制，还要防同行举报。",
        "goldenFinger": "手工台自带公差修正：只要亲手拆过一遍，就能用废料复刻并优化 5% 性能；代价是每批只能做 3 件。",
        "openingScene": "第一章主角在漏雨的工棚里搓出第一颗合格子弹，被帮派按头收保护费；第二章他当众用这颗子弹打穿帮派的刀，换来第一笔订单；第三章军方采购员循着弹道找来，要求一个月内交一万发。",
        "sellingPoints": ["废料变军火的逆袭", "参数优化的硬核爽感", "从作坊到军火寡头"],
        "keywords": ["废土", "手搓", "军火"],
    },
    "错位降临": {
        "title": "错位降临：我在80年代进货",
        "hook": "全民被投放求生，只有我落在了物资过剩的年代。",
        "coreSetting": "全民求生游戏把宿主投放到荒野，主角却被错投到 80 年代；他用年代差价囤货，再反向卖回求生区。",
        "protagonist": "在 80 年代街头长大的倒爷，鼻子比狗灵，最会看供需。",
        "conflict": "求生区物资越来越贵，主角的年代渠道却被官方注意，必须解释货源。",
        "goldenFinger": "错位背包：能把 80 年代普通商品标记为“求生区稀缺物资”，但每次只能带一箱，且要付双倍运费。",
        "openingScene": "第一章主角在 80 年代供销社门口醒来，发现求生区弹幕在求一瓶淡水；第二章他用两块钱买下一箱汽水，换回求生区一块金子；第三章求生区排行榜第一的工会找上门，要包下他所有货。",
        "sellingPoints": ["年代差价的暴利", "两界倒卖的爽感", "被大佬抢着合作的排面"],
        "keywords": ["年代", "求生", "倒卖"],
    },
    "数值贬值": {
        "title": "物价贬值十亿倍，我靠商城成神",
        "hook": "别人买不起一粒丹，我的商城标价零点零零零六。",
        "coreSetting": "全球绑定玩家模板，外界物价高到离谱；主角的商城物价贬值十亿倍，用零钱买神装。",
        "protagonist": "被分到最危险堂口的外门弟子，穷得只剩一枚铜板，但会算汇率。",
        "conflict": "主角的低价货源打破宗门经济秩序，长老要查他的账，反派要抢他的商城。",
        "goldenFinger": "贬值商城：所有商品按十亿分之一计价，但每日限购 3 件，且不能转卖同一件物品。",
        "openingScene": "第一章主角在伏妖堂领到第一枚铜板，随手买下史诗级纯阳剑；第二章他用一把剑换光整条街的疗伤丹，被同门举报；第三章宗门长老亲自查账，却发现他的购买记录合法得可怕。",
        "sellingPoints": ["一块钱买神装的暴爽", "合法合规气死反派", "从外门弟子到宗门供应商"],
        "keywords": ["商城", "贬值", "面板"],
    },
    "降维养老": {
        "title": "满级之后，我回村种田",
        "hook": "别人争榜一，我把满级号开回了新手村。",
        "coreSetting": "高武世界人人内卷，主角在巅峰后隐退，回村开小卖部；村里的鸡毛蒜皮，在高手眼里全是降维打击。",
        "protagonist": "退役的天下第一，腰间挂着旧剑，日常只关心菜价和天气。",
        "conflict": "旧敌与新一代天才不断上门试探，主角只想关门午睡，却总被逼出手。",
        "goldenFinger": "满级感知：能一眼看穿任何人的境界与破绽，但出手一次要消耗三天“养老心情”。",
        "openingScene": "第一章主角在村口小卖部找零，被路过的宗门天才当成凡人；第二章天才的护道者认出了他腰间的旧剑，当场跪下；第三章旧敌的徒弟带人围村，主角用一根竹竿把所有人挑进河里。",
        "sellingPoints": ["满级装凡人的反差", "种田日常与降维打击", "大佬排队送资源的排面"],
        "keywords": ["养老", "无敌", "种田"],
    },
    "规则侵蚀": {
        "title": "我把怪谈收容成员工",
        "hook": "别人被怪谈追杀，我给怪谈发工牌。",
        "coreSetting": "怪谈降临现实，官方收容失效；主角能把怪谈收进自己的“异常事务所”，让它们按规则打工。",
        "protagonist": "刚转正的实习调查员，胆子小但记规则极快，随身带着一本员工手册。",
        "conflict": "怪谈想反噬，官方想收编，主角必须在两套规则之间保住事务所。",
        "goldenFinger": "异常劳动合同：只要让怪谈亲口承认一条规则，就能把它收为员工；员工违约会被规则反噬。",
        "openingScene": "第一章主角在凶宅里被无脸怪谈堵门，掏出劳动合同让对方签字；第二章无脸怪谈成了前台，把上门挑衅的怨灵吓哭；第三章官方清理局上门，要求主角交出所有员工。",
        "sellingPoints": ["怪谈打工的荒诞感", "用规则反杀规则", "事务所逐渐壮大的经营爽"],
        "keywords": ["怪谈", "规则", "收容"],
    },
    "阵营搅局": {
        "title": "空降第一天，我把两派全掀了",
        "hook": "别人站队，我直接把棋盘掀了。",
        "coreSetting": "派系林立的权力场，主角带着一纸调令空降；他不站队，只按规则办事，谁挡路就查谁。",
        "protagonist": "从外地调来的纪检干部，履历干净，笑起来温和，下手极狠。",
        "conflict": "本地两派试探、拉拢、威胁，主角用一份旧账把双方都拖下水。",
        "goldenFinger": "过目不忘的账本：只要看过一遍的票据，就能在脑内还原资金链；代价是每用一次都会头痛。",
        "openingScene": "第一章主角到任，两派在接风宴上轮流敬酒；第二章他当众念出一张被销毁的报销单，满桌安静；第三章两派连夜结盟，准备把他调走。",
        "sellingPoints": ["空降掀桌的爽感", "账本打脸的硬核", "两派大佬集体破防"],
        "keywords": ["阵营", "空降", "官场"],
    },
}


def _market_concepts(books: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    out = []
    for word, kws, reason, usage in _CONCEPT_RULES:
        hit = 0
        for b in books:
            text = f"{b.get('name', '')} {b.get('description', '')} {' '.join(_parse_tags(b.get('tags')))}"
            if any(k in text for k in kws):
                hit += 1
        if hit:
            out.append({
                "word": word,
                "reason": reason,
                "usage": usage,
                "evidence": f"{hit} 本上榜作品命中",
            })
    return out


def _dedupe_hot(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen = set()
    for item in items:
        word = (item.get("word") or "").strip()
        if not word or word in seen:
            continue
        seen.add(word)
        out.append(item)
        if len(out) >= 7:
            break
    return out


def _fingerprint(books: List[Dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for b in books[:30]:
        h.update(str(b.get("name", "")).encode("utf-8", "ignore"))
        h.update(b"|")
        h.update(str(b.get("author", "")).encode("utf-8", "ignore"))
        h.update(b"|")
        h.update(str(b.get("weeklyClicks") or b.get("heat") or "").encode("utf-8", "ignore"))
    return h.hexdigest()[:16]


def _close_json_tail(head: str) -> Optional[str]:
    """把一段被截断的 JSON 头补成可解析文本：补未闭合字符串 + 逆序补齐括号。"""
    stack: List[str] = []
    in_str = False
    esc = False
    for ch in head:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
    if in_str:
        # 截断在字符串中间：先闭合引号（去掉悬挂的反斜杠，避免把转义引号当成真引号）
        if esc:
            head = head[:-1]
        head += '"'
    if not stack:
        return None
    return head + "".join(reversed(stack))


def _repair_truncated_json(raw: str) -> Optional[dict]:
    """截断修复：模型在 max_tokens 处被硬切时，尽量救回已经完整输出的部分。

    实测（2026-12-11，本机 agnes-3.0-flash）：输出正好吃满 8192 token 被截断，
    JSON 缺尾部括号 → 整份丢掉、降级成启发式。这里按「先丢尾部不完整元素、
    再原位补括号」的顺序尝试，至少保住 report / hotWords 这些先输出的段落。
    """
    s = raw[raw.find("{"):] if "{" in raw else raw
    if not s.startswith("{"):
        return None
    marks: List[int] = []
    for token in (",", "}", "]"):
        idx = s.rfind(token)
        while idx > 0 and len(marks) < 60:
            marks.append(idx)
            idx = s.rfind(token, 0, idx)
    for idx in sorted(marks, reverse=True):
        head = re.sub(r",\s*$", "", s[:idx].rstrip())
        repaired = _close_json_tail(head)
        if not repaired:
            continue
        try:
            obj = json.loads(repaired)
        except Exception:
            continue
        if isinstance(obj, dict) and obj:
            return obj
    return None


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    s = text.strip()
    # 剥离思考模型可能输出的推理块，避免内部花括号干扰 JSON 定位
    s = re.sub(r"<think>[\s\S]*?</think>", "", s, flags=re.I).strip()
    candidates: List[str] = []
    # 优先尝试 markdown ```json ... ``` 围栏块
    for m in re.finditer(r"```(?:json)?\\s*([\\s\\S]*?)```", s, flags=re.I):
        candidates.append(m.group(1).strip())
    s_unfenced = re.sub(r"^```(?:json)?\\s*", "", s, flags=re.I)
    s_unfenced = re.sub(r"\\s*```$", "", s_unfenced)
    start, end = s_unfenced.find("{"), s_unfenced.rfind("}")
    if start >= 0 and end > start:
        candidates.append(s_unfenced[start:end + 1])
    # 被 max_tokens 硬切的输出没有收尾 }，上面的切片不会产生候选；从起始 { 截到末尾仍可修
    if start >= 0:
        candidates.append(s_unfenced[start:])

    for raw_json in candidates:
        if not raw_json:
            continue
        for attempt in (raw_json, re.sub(r",\\s*([}\\]])", r"\\1", raw_json)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
        # T-427：解析不了 ≠ 没内容 —— 截断的 JSON 先做截断修复，别整份丢成启发式
        repaired = _repair_truncated_json(raw_json)
        if repaired:
            logger.info(
                "[CreationTrend] LLM 输出被截断，已修复尾部并保留 %d 个顶层键: %s",
                len(repaired), "、".join(list(repaired)[:6]),
            )
            return repaired
    return None


def _heuristic(books: List[Dict[str, Any]], tag_names: List[str], category: str = "") -> dict:
    """确定性兜底：只从榜单标题/标签/简介/品类取词，不编造具体书目。"""
    concepts = _market_concepts(books)
    cwords = [c["word"] for c in concepts]
    cat_terms = _CATEGORY_TERMS.get((category or "").strip(), [])
    tags = list(dict.fromkeys(cat_terms + list(tag_names)))[:7]
    if not tags:
        tags = ["强冲突", "即时反馈", "身份反差"]
    # 品类词/榜单标签常常不足 7 个；补足可解释的通用创作概念，
    # 但每个都标成“通用概念”，不伪装成榜单实证。
    for _c in ["规则具象化", "即时反馈", "身份反差", "降维打击", "反内耗", "复利机制"]:
        if len(tags) >= 7:
            break
        if _c not in tags:
            tags.append(_c)
    top = books[:4]
    h0 = tags[0] if tags else (cwords[0] if cwords else t0)
    h1 = tags[1] if len(tags) > 1 else (cwords[1] if len(cwords) > 1 else t1)
    names = [(_safe_text(b.get("name"), 24), _parse_tags(b.get("tags"))) for b in top]
    t0 = tags[0]
    t1 = tags[1] if len(tags) > 1 else "强冲突"
    # 兜底只给经过结构筛选的灵感，不为了凑数硬生成 4 条。
    protagonists = [
        "被体系低估的边缘人，手里有一张别人看不懂的底牌。",
        "刚拿到编制的新人，遇事极度冷静，坚信组织力量大于个人英雄主义。",
        "带着前世记忆重生的普通人，戒断虚荣，只算长期账。",
        "在底层讨生活的匠人，靠一门被看不起的手艺吃饭。",
    ]
    title_tpls = [
        "{a}降临，全小区就我没重生",
        "说好苟命，我却在{a}收租",
        "别人逃命，我把{a}开成宾馆",
        "被{a}选中当祭品，我反手举报了",
    ]
    hook_tpls = [
        "用《{n}》的题材外壳，换一个‘收益立刻到账’的机制。",
        "别人拼死拼活，我的{b}正在吃利息。",
        "不装少爷之后，全世界都以为我是隐形巨鳄。",
        "规则越狠，我越能用它反杀。",
    ]
    openings = [
        "第一段主角正在被规则惩罚，读者先看到损失；第二段主角用一个小动作让规则反向生效，收益当场到账。",
        "主角在众人面前被羞辱，系统/账本弹出只有他能看到的收益；他当场用这笔收益买下第一个筹码。",
        "主角接到必死任务，没有逃跑，而是把任务面板拍在官方桌上，要求按规则结算。",
        "主角在豪华专柜前退掉撑场面的奢侈品，用省下的钱盘下即将拆迁的铺面。",
    ]
    mechanisms = [
        "把{a}的代价转嫁给对手，把{b}的收益留给自己；每次使用都要有可见代价。",
        "把{b}做成可存储的账户，每日结算未用额度，按复利滚存。",
        "把{a}拆成可验证的规则条款，指出对手触犯的那一条，强行降维。",
        "用{b}做抵押，向更高一级的体系借资源，再用对手的规则还债。",
    ]
    inspirations = []
    cat_prefix = (category or "").strip()
    for i in range(3):
        n, btags = names[i] if i < len(names) else ("", [])
        a = btags[0] if btags else tags[i % len(tags)]
        b = btags[1] if len(btags) > 1 else tags[(i + 1) % len(tags)]
        genre_label = cat_prefix or a
        inspirations.append({
            "title": _clamp_title_15(title_tpls[i].format(a=_title_gene(a), b=b)),
            "hook": hook_tpls[i].format(n=n or f"{genre_label}热榜样本", b=b),
            "coreSetting": f"围绕「{genre_label}」赛道高频卖点「{a} × {b}」，把核心代价转嫁给对手、收益即时兑现。",
            "protagonist": protagonists[i],
            "conflict": "体系用规则惩罚主角，主角用同一套规则反向执法。",
            "goldenFinger": mechanisms[i].format(a=a, b=b),
            "openingScene": openings[i],
            "sellingPoints": ["即时反馈", "规则反差", "降维打击"],
            "keywords": [a, b, "即时反馈"],
        })
    return {
        "report": {
            "headline": f"{h0}与{h1}主导，读者要的是即时反馈",
            "overview": f"本期榜单里 {h0}、{h1} 的密度最高；上榜作品普遍把‘被低估的身份’和‘可立即验证的收益’放在前三章，先给结果再补解释。",
            "readerMood": "无评论/评分证据，不判断读者情绪；本报告只依据排名、标签与热度硬指标。",
            "laneTrend": f"{h0}与{h1}正在合流：用可验证的机制替代空泛的境界说明。",
            "topicOpportunity": "把‘降维/错位/规则反转’做成可视化机制：每一章都给一次可验证的收益，同时保留一个更大的代价。",
            "commercialAdvice": "书名直接点出核心金手指与冲突；简介第一屏写清主角处境、金手指、第一章要发生的具体事件；前三章至少完成一次跨阶收益。",
            "riskNotes": "前三章不要铺世界观、不要写群像、不要用长段心理独白；不要给主角设置道德包袱过重的‘圣母’选择。",
        },
        "hotWords": _dedupe_hot(
            [{"word": t, "reason": "当前品类的市场概念", "usage": "按该品类的读者预期落地"}
             for t in cat_terms]
            + [{"word": c["word"], "reason": c["reason"], "usage": c["usage"]} for c in concepts]
            + [
                {"word": t, "reason": ("榜单标签/标题高频出现" if c > 0 else "通用创作概念（非榜单实证）"),
                 "usage": (f"{c} 本上榜作品命中" if c > 0 else "作为可执行方向，需结合本书设定落地")}
                for t, c in [(t, dict(_top_tags(books, 7)).get(t, 0)) for t in tags[:7]]
            ]
        ),
        "tags": tags,
        "sentimentKeywords": [],  # 无评论证据，情绪词下线（2026-12-19 风向标改版）
        "inspirations": inspirations,
        "writingToolkit": {
            "titlePatterns": [
                "从[基础手艺/微小资源]开始，我垄断了[庞大体系/整个行业]",
                "全球[绝境求生/大逃杀]：只有我[技能/视角]",
                "说好[隐忍养老/做个杂役]，你却把[核心资源/主力]全抓了？",
                "武道通天：从[一次性消耗品]到[永久被动词条]",
            ],
            "openingHooks": [
                "开局给出一个看似必死的极端倒计时，主角用违背常理但合乎底层逻辑的操作瞬间逆转判定。",
                "主角正在吃垃圾/被羞辱，眼前弹窗/系统/账本显示所有人都看不到的收益。",
                "系统开局发布反人类新手任务，主角立刻亮明证件或拨打报警电话，将个人危机转嫁给社会系统。",
                "展现一个具有绝对神圣感的恐怖实体，主角却拿出菜刀或律法文书，将其视为可拆解的耗材或罪犯。",
            ],
            "characterArcs": [
                "从被动受制于死亡规则的恐慌逃生者，成长为制定并利用规则反噬副本的幕后判官。",
                "从盲目追逐名利虚荣的内耗庸人，蜕变为主宰自身节奏、享受清净生活的精神掌控者。",
                "从单打独斗随时可能被抹杀的系统宿主，转变为指挥组织资源、反向榨干外挂的战略专家。",
                "从敬畏古老神明的边缘凡人，进化为视邪神为进阶养分、以杀戮打破神话垄断的破壁人。",
            ],
            "plotDevices": [
                "规则漏洞卡点：在规则判定的最后一秒，利用语言歧义或物理隔绝强行规避负面惩罚。",
                "组织协同降维：当主角遭遇无法逾越的技术壁垒时，通过后方智囊团数万份演算报告直接抄近道。",
                "他人疯狂脑补：主角做出最朴实无华的选择，周围利益集团却因恐惧其背景而自动脑补出惊天棋局。",
                "复利数值显现：每隔十到二十章进行一次储蓄资源盘点，用具体直观的数字增长给读者即时爽感反馈。",
            ],
            "avoidPitfalls": [
                "切忌把智斗写成降智光环，所有配角必须具备符合其身份的本能反应与求生欲。",
                "切忌都市生活流滑向无事生非的家庭伦理撕逼，主角的核心必须是自洽与赚钱搞建设。",
                "切忌前三章铺世界观/写群像/长段心理独白；读者要先看到事件。",
                "切忌给主角设置道德包袱过重的‘圣母’选择；读者会直接弃书。",
            ],
        },
    }


def _normalize_hot(obj: dict, fallback: list) -> list:
    raw = obj.get("hotWords") or obj.get("hot_terms") or []
    out = []
    for item in raw:
        if isinstance(item, dict):
            word = _safe_text(item.get("word") or item.get("term"), 20)
            if word:
                out.append({
                    "word": word,
                    "reason": _safe_text(item.get("reason") or item.get("why"), 180),
                    "usage": _safe_text(item.get("usage") or item.get("evidence"), 180),
                })
        elif isinstance(item, str) and item.strip():
            out.append({"word": _safe_text(item, 20), "reason": "", "usage": ""})
    return (out or fallback)[:7]


def _normalize_inspirations(obj: dict, fallback: list, exclude_titles: Optional[set] = None,
                            evidence_terms: Optional[List[str]] = None) -> list:
    raw = obj.get("inspirations") or []
    out = []
    seen_titles = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_cands = item.get("titleCandidates") or item.get("title_candidates") or []
        picked = pick_best_title([item.get("title")] + list(raw_cands),
                                 exclude=(exclude_titles or set()) | seen_titles,
                                 evidence_terms=evidence_terms)
        title = picked["title"]
        if not title or title in seen_titles:
            continue
        # 第一阶段不按书名分淘汰灵感：书名弱 != 灵感弱，80 门槛在二阶段
        # 打磨后执行（_polish_titles），给模型批判重写的机会。
        # （实测默认模型第一阶段候选常只有 26-52 分，提前淘汰会全走模板兜底）
        # 宁缺毋滥：标题、卖点、主角、金手指至少 3 项成立才算“可写灵感”。
        strength = sum(1 for value in (
            item.get("hook") or item.get("one_liner"),
            item.get("coreSetting"),
            item.get("protagonist"),
            item.get("goldenFinger") or item.get("mechanism"),
            item.get("conflict"),
        ) if _safe_text(value, 260))
        if strength < 3:
            continue
        seen_titles.add(title)
        opening = item.get("openingScene") or item.get("opening")
        if isinstance(opening, list):
            opening = " ".join(_as_list(opening, 4))
        out.append({
            "title": title,
            "titleScore": picked["score"],
            "titleScoreBasis": picked["basis"],
            "titleCandidates": picked["candidates"],
            "hook": _safe_text(item.get("hook") or item.get("one_liner"), 160),
            "coreSetting": _safe_text(item.get("coreSetting"), 300),
            "protagonist": _safe_text(item.get("protagonist"), 160),
            "conflict": _safe_text(item.get("conflict"), 220),
            "goldenFinger": _safe_text(item.get("goldenFinger") or item.get("mechanism"), 260),
            "openingScene": _safe_text(opening, 360),
            "sellingPoints": _as_list(item.get("sellingPoints") or item.get("tags"), 5),
            "keywords": _as_list(item.get("keywords"), 5),
        })
    # 最多保留 5 条；质量不够就返回更少，绝不补足固定条数。
    if out:
        return out[:5]
    fb = []
    for x in fallback:
        if not (x.get("title") and x.get("hook")):
            continue
        if x["title"] in (exclude_titles or set()):
            continue
        sc = score_title(x["title"], evidence_terms=evidence_terms)
        fb.append({**x, "titleScore": sc["score"], "titleScoreBasis": sc["basis"],
                   "titleCandidates": [sc],
                   # 本地模板兜底恒明示降级：模板分再高也不是模型打磨的高品质书名
                   "titleDegraded": True,
                   "titleQualityNote": (
                       f"本地模板兜底（书名 {sc['score']} 分），未经模型二阶段打磨，"
                       "仅供参考，建议手动重新生成")})
    return fb[:2]


def _normalize(obj: dict, books: List[Dict[str, Any]], source: str, category: str = "",
               exclude_titles: Optional[set] = None,
               evidence_terms: Optional[List[str]] = None) -> dict:
    top = _top_tags(books)
    fallback = _heuristic(books, [t for t, _ in top], category)
    report = obj.get("report") if isinstance(obj.get("report"), dict) else {}
    report = {
        "headline": _safe_text(report.get("headline") or obj.get("headline"), 80) or fallback["report"]["headline"],
        "overview": _safe_text(report.get("overview") or obj.get("thesis"), 400) or fallback["report"]["overview"],
        "readerMood": "无评论/评分证据，不判断读者情绪；只依据排名、标签与热度硬指标。",
        "laneTrend": _safe_text(report.get("laneTrend"), 300) or fallback["report"]["laneTrend"],
        "topicOpportunity": _safe_text(report.get("topicOpportunity") or obj.get("market_opportunity"), 320) or fallback["report"]["topicOpportunity"],
        "commercialAdvice": _safe_text(report.get("commercialAdvice") or " ".join(_as_list(obj.get("writing_advice"), 4)), 400) or fallback["report"]["commercialAdvice"],
        "riskNotes": _safe_text(report.get("riskNotes") or " ".join(_as_list(obj.get("risk_alerts"), 4)), 400) or fallback["report"]["riskNotes"],
    }
    toolkit = obj.get("writingToolkit") if isinstance(obj.get("writingToolkit"), dict) else {}
    toolkit = {
        "titlePatterns": _as_list(toolkit.get("titlePatterns") or obj.get("title_patterns"), 6) or fallback["writingToolkit"]["titlePatterns"],
        "openingHooks": _as_list(toolkit.get("openingHooks") or obj.get("opening_hooks"), 6) or fallback["writingToolkit"]["openingHooks"],
        "characterArcs": _as_list(toolkit.get("characterArcs"), 6) or fallback["writingToolkit"]["characterArcs"],
        "plotDevices": _as_list(toolkit.get("plotDevices") or obj.get("plot_devices"), 6) or fallback["writingToolkit"]["plotDevices"],
        "avoidPitfalls": _as_list(toolkit.get("avoidPitfalls") or obj.get("pitfalls"), 6) or fallback["writingToolkit"]["avoidPitfalls"],
    }
    hot_words = _normalize_hot(obj, fallback["hotWords"])
    data = {
        "report": report,
        "hotWords": hot_words,
        "tags": _as_list(obj.get("tags"), 10) or fallback["tags"],
        "sentimentKeywords": [],
        "inspirations": _normalize_inspirations(obj, fallback["inspirations"],
                                                exclude_titles=exclude_titles,
                                                evidence_terms=evidence_terms),
        "writingToolkit": toolkit,
        "source": source,
    }
    # 前端兼容别名（旧组件/旧缓存）
    data.update({
        "headline": report["headline"],
        "thesis": report["overview"],
        "reader_emotion": report["readerMood"],
        "market_opportunity": report["topicOpportunity"],
        "lane_trend": report["laneTrend"],
        "writing_advice": [report["commercialAdvice"]] if report["commercialAdvice"] else [],
        "risk_alerts": [report["riskNotes"]] if report["riskNotes"] else [],
        "hot_terms": [{"term": x["word"], "why": x["reason"], "evidence": x["usage"]} for x in hot_words],
        "title_patterns": toolkit["titlePatterns"],
        "opening_hooks": toolkit["openingHooks"],
        "plot_devices": toolkit["plotDevices"],
        "pitfalls": toolkit["avoidPitfalls"],
        "character_arcs": toolkit["characterArcs"],
        "inspirations_compat": [{
            "title": x["title"], "one_liner": x["hook"], "protagonist": x["protagonist"],
            "mechanism": x["goldenFinger"], "opening": [x["openingScene"]] if x["openingScene"] else [],
            "tags": x["sellingPoints"],
        } for x in data["inspirations"]],
    })
    return data


def _cache_path(key: str) -> Path:
    cache_dir = _resolve_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{key}.json"


def _read_cache(key: str, max_age_seconds: Optional[int] = None) -> Optional[dict]:
    """读缓存文件。默认不按时长过期——当日缓存口径由调用方按生成日期判定，
    6h TTL 会让同一天上午生成的风向标下午自动重生成（用户明确不要）。"""
    p = _cache_path(key)
    if not p.exists():
        return None
    try:
        if max_age_seconds is not None and \
                (datetime.now().timestamp() - p.stat().st_mtime) > max_age_seconds:
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


_CACHE_VERSION = "v20"


def _daily_cache_key(latest: str, platform: str, rank_type: str,
                     gender: str, category: str) -> str:
    """当日缓存键：只含期号日期+榜单范围，不含热度指纹——
    榜单热度微变/历史快照变化不再击穿缓存自动重生成。"""
    raw = f"{_CACHE_VERSION}_{latest}_{platform}_{rank_type}_{gender}_{category}"
    return raw.replace("/", "_").replace("\\", "_").replace(" ", "_")


def _scope_history(platform: str, rank_type: str, gender: str,
                   category: str) -> List[dict]:
    """同榜单范围的历史期缓存（含旧 v14 指纹键文件），按生成时间新→旧。"""
    out = []
    try:
        files = sorted(_resolve_cache_dir().glob("*.json"),
                       key=lambda f: f.stat().st_mtime, reverse=True)
    except Exception:
        return out
    for f in files[:200]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        if (str(d.get("platform") or "") == platform
                and str(d.get("rank_type") or "") == rank_type
                and str(d.get("gender") or "") == gender
                and str(d.get("category") or "") == category):
            out.append(d)
    return out


def _avoid_material(prev: Optional[dict], history: List[dict]) -> Dict[str, Any]:
    """上一版+历史期号的避重复素材：热词/结论/灵感与候选书名。"""
    titles: set = set()
    for d in ([prev] if prev else []) + list(history or []):
        if not isinstance(d, dict):
            continue
        for ins in d.get("inspirations") or []:
            if isinstance(ins, dict) and ins.get("title"):
                titles.add(str(ins["title"]).strip())
        for cand in d.get("candidates") or []:
            t = ((cand.get("expansion") or {}).get("title")
                 if isinstance(cand, dict) else None)
            if t:
                titles.add(str(t).strip())
    hot, headline, thesis = [], "", ""
    if isinstance(prev, dict):
        hot = [str(h.get("word") or h.get("term") or "")
               for h in (prev.get("hotWords") or prev.get("hot_terms") or [])
               if isinstance(h, dict)]
        hot = [h for h in hot if h]
        headline = str(prev.get("headline") or "")
        thesis = str(prev.get("thesis") or "")
    return {"titles": titles, "hotWords": hot,
            "headline": headline, "thesis": thesis}


def duplicate_report(data: dict, avoid: Dict[str, Any]) -> Dict[str, Any]:
    """与上一版的重复检查：热词重合/灵感书名重名/结论句相似。硬指标不参与。"""
    prev_hot = set(avoid.get("hotWords") or [])
    cur_hot = {str(h.get("word") or "") for h in data.get("hotWords") or []
               if isinstance(h, dict)} - {""}
    hot_overlap = (len(prev_hot & cur_hot) / min(len(prev_hot), len(cur_hot))
                   if prev_hot and cur_hot else 0.0)
    title_dups = [str(i.get("title")) for i in data.get("inspirations") or []
                  if isinstance(i, dict)
                  and str(i.get("title") or "").strip() in (avoid.get("titles") or set())]
    headline_sim = _bigram_similarity(str(data.get("headline") or ""),
                                      str(avoid.get("headline") or ""))
    thesis_sim = _bigram_similarity(str(data.get("thesis") or ""),
                                    str(avoid.get("thesis") or ""))
    dup = bool(title_dups) or hot_overlap > 0.5 or headline_sim > 0.6 or thesis_sim > 0.6
    return {"duplicate": dup, "hotOverlap": round(hot_overlap, 3),
            "titleDuplicates": title_dups,
            "headlineSimilarity": round(headline_sim, 3),
            "thesisSimilarity": round(thesis_sim, 3)}


def _write_cache(key: str, data: dict) -> None:
    try:
        path = _cache_path(key)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        logger.warning("[CreationTrend] 缓存写入失败: %s", exc)


# 响应里 unavailable_reason 的合法取值（前端逐条有对应人话，禁止再糊成一句"样本不足"）
UNAVAILABLE_REASONS = (
    "empty_corpus",
    "too_few_samples",
    "ai_not_configured",
    "upstream_failed",
    "structure_changed",
)

# T-225：LLM 这一条链路会以三种方式不产出 AI 简报，必须分开说。
# 以前三种都塌成 source=heuristic（界面只有一句"本地兜底"），用户看不出
# "这台机器没接 AI" 和 "模型这次报了错" —— 未知被说成了某个具体状态。
AI_UNAVAILABLE_REASONS = ("ai_not_configured", "ai_timeout", "ai_error")


def _ai_channel_ready(model: str, provider: str, feature_domain: Optional[str] = "market_radar") -> Optional[bool]:
    """这台机器有没有可用的 AI 凭据——只回答有无，读不到就返回 None（不猜）。

    问的是 call_llm 自己用的那条解析路径（白名单 + 凭据），所以答案与真正
    调用时一致；换成"看环境变量"会漏掉模型配置里存的 key。

    feature_domain=None 时不做功能域映射，确保用户显式选择的模型不会被
    featureModelMapping 静默顶替。
    """
    try:
        from app.core.llm_helper import validate_and_resolve_model

        r_provider, _r_model, api_key, base_url, _cid = validate_and_resolve_model(
            model_id=model, provider=provider, feature_domain=feature_domain,
        )
    except ValueError as exc:
        # 白名单里一个可用模型都没有：这就是"没配置 AI"，不是未知
        logger.info("[CreationTrend] 没有可用模型，判为未接入 AI: %s", exc)
        return False
    except Exception as exc:  # 配置本身读不到：未知，绝不冒充"没配置"
        logger.info("[CreationTrend] AI 凭据状态读不到: %s", exc)
        return None
    if r_provider in ("ollama", "llama_server"):
        return True  # 本地模型不需要 key
    return bool(api_key and base_url)


def _min_sample() -> int:
    try:
        from app.services.commercial_benchmark import MIN_SAMPLE
        return int(MIN_SAMPLE)
    except Exception:  # 阈值读不到也不许编一个数出来
        logger.warning("[CreationTrend] 读取 MIN_SAMPLE 失败")
        return 0


def _in_board_count(category: str, platform: str = "") -> Optional[int]:
    """该分类在本机榜单库里真实在榜的条数（现算，不是字面量）；读不到返回 None。

    T-225：异常不许变成 0——0 在调用方等于"这个分类没语料"，那是把"读不到"
    说成了具体结论。
    """
    try:
        from app.services.commercial_benchmark import category_sample_count
        n = category_sample_count(category, platform or None)
    except Exception as exc:
        logger.warning("[CreationTrend] 在榜条数读取失败（不当成 0 本）: %s", exc)
        return None
    return None if n is None else int(n)


def build_availability(
    snapshot_count: int, category: str, platform: str = "", *, reason: Optional[str] = None
) -> dict:
    """把"这份报告到底可用不可用、为什么"显式写进响应。

    T-222：以前响应只有 source（llm/heuristic），前端拿不到"没生成 / 样本不足 / 取数失败"
    的区别，于是把 undefined 也渲染成"样本不足"——状态撒谎。这里一次说清四件事：
    available / sample_count / min_sample / unavailable_reason。

    sample_count 口径：crawler.db 里该分类真实在榜条数（新旧书榜一起算）；
    库里查不到（分类名对不上等）才退回快照条数，避免"有数据却报没数据"。
    """
    min_sample = _min_sample()
    db_count = _in_board_count(category, platform)
    if db_count is None:
        # 在榜条数读不到：只报这一期快照里真拿到的书数，绝不把"读不到"写成 0 本
        logger.info("[CreationTrend] 在榜条数读不到，sample_count 退回快照条数")
        sample_count = int(snapshot_count or 0)
    else:
        sample_count = db_count if db_count > 0 else int(snapshot_count or 0)
    available = bool(snapshot_count) and sample_count >= min_sample
    if reason in UNAVAILABLE_REASONS:
        available = False
    elif not available:
        reason = "empty_corpus" if sample_count <= 0 else "too_few_samples"
    else:
        reason = None
    return {
        "available": available,
        "sample_count": int(sample_count),
        "min_sample": min_sample,
        "unavailable_reason": reason,
        "snapshot_count": int(snapshot_count or 0),
    }



# ================= 2026-12-19 风向标改版：范围/硬指标/证据/候选制 =================
# 用户批准整套：面板头标清范围、后端先算硬指标模型只解读、热词证据化、
# 灵感候选制、与完整解读合并一份。数字全部后端确定性计算，前端可核；
# 无历史快照明说样本不足、只做当日截面，禁止编造占比/转型结论。
CONTRACT_VERSION = 2
METRICS_VERSION = 1

_PLATFORM_LABELS = {
    "fanqie": "番茄小说", "qidian": "起点中文网", "qimao": "七猫中文网",
    "faloo": "飞卢小说", "feilu": "飞卢小说", "jjwxc": "晋江文学城",
    "zhihu_yanyan": "盐言故事", "yanyue": "盐言故事", "hongguo": "红果短剧",
}
_GENDER_LABELS = {"male": "男频", "female": "女频", "short": "短故事",
                  "mixed": "混合", "all": "全部"}


def _book_name(b: Dict[str, Any]) -> str:
    return _safe_text(b.get("name") or b.get("title"), 60)


def _book_rank(b: Dict[str, Any], idx: int) -> int:
    try:
        r = int(b.get("rank") or 0)
    except (TypeError, ValueError):
        r = 0
    return r if r > 0 else idx + 1


def _book_heat(b: Dict[str, Any]) -> float:
    for key in ("heat", "weeklyClicks", "readCount", "read_count"):
        try:
            v = float(b.get(key) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return 0.0


def _book_words(b: Dict[str, Any]) -> int:
    for key in ("words", "wordCount", "word_count"):
        try:
            v = int(float(b.get(key) or 0))
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return 0


def _norm_books(books: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    seen = set()
    for i, b in enumerate(books or []):
        if not isinstance(b, dict):
            continue
        name = _book_name(b)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({
            "name": name,
            "author": _safe_text(b.get("author"), 30),
            "rank": _book_rank(b, i),
            "heat": _book_heat(b),
            "words": _book_words(b),
            "tags": _parse_tags(b.get("tags")),
            "category": _safe_text(b.get("category"), 30),
            "bookId": str(b.get("bookId") or b.get("book_id") or b.get("id") or ""),
            "description": _safe_text(b.get("description") or b.get("synopsis"), 200),
        })
    out.sort(key=lambda x: x["rank"])
    return out[:30]


def build_scope(platform: str, rank_type: str, gender: str, category: str,
                books: List[Dict[str, Any]], data_as_of: str,
                snapshot_at: str = "") -> Dict[str, Any]:
    """面板头范围：单分类结论不许冒充全网风向，范围必须写在脸上。"""
    top = _norm_books(books)
    scope = {
        "platform": platform,
        "platformLabel": _PLATFORM_LABELS.get(platform, platform or "未知平台"),
        "gender": gender,
        "genderLabel": _GENDER_LABELS.get(gender, gender or ""),
        "rankType": rank_type,
        "category": category or "全部分类",
        "sampleTopN": len(top),
        "snapshotDate": data_as_of,
        "snapshotAt": snapshot_at or data_as_of,
    }
    scope["scopeText"] = (
        f"{scope['platformLabel']} · {scope['genderLabel']} · {rank_type} · "
        f"{scope['category']} · Top{len(top)} 样本 · 快照 {data_as_of}"
        "（单榜单截面，不是全网风向）"
    )
    return scope


def _median(values: List[float]) -> Optional[float]:
    vals = sorted(v for v in values if v and v > 0)
    if not vals:
        return None
    mid = len(vals) // 2
    if len(vals) % 2:
        return float(vals[mid])
    return (vals[mid - 1] + vals[mid]) / 2.0


def _cross_section(books: List[Dict[str, Any]]) -> Dict[str, Any]:
    heats = [b["heat"] for b in books if b["heat"] > 0]
    words = [b["words"] for b in books if b["words"] > 0]
    total_heat = sum(heats)
    top3 = sum(sorted(heats, reverse=True)[:3])
    buckets = {"<30万": 0, "30-60万": 0, "60-100万": 0, "100-200万": 0, ">200万": 0}
    for w in words:
        if w < 300000:
            buckets["<30万"] += 1
        elif w < 600000:
            buckets["30-60万"] += 1
        elif w < 1000000:
            buckets["60-100万"] += 1
        elif w < 2000000:
            buckets["100-200万"] += 1
        else:
            buckets[">200万"] += 1
    return {
        "bookCount": len(books),
        "heatMedian": _median(heats),
        "heatTop3Share": round(top3 / total_heat, 4) if total_heat else None,
        "wordsMedian": _median([float(w) for w in words]),
        "wordsBuckets": buckets,
        "wordsSampleCount": len(words),
        "topTags": [{"tag": t, "count": c,
                     "share": round(c / len(books), 4) if books else 0}
                    for t, c in _top_tags(
                        [{"tags": b["tags"]} for b in books], 10)],
    }


def _compare(current: List[Dict[str, Any]], baseline: List[Dict[str, Any]]) -> Dict[str, Any]:
    cur = {b["name"]: b for b in current}
    base = {b["name"]: b for b in baseline}
    risers, droppers = [], []
    for name, b in cur.items():
        if name in base:
            delta = base[name]["rank"] - b["rank"]
            item = {"name": name, "from": base[name]["rank"],
                    "to": b["rank"], "delta": delta}
            if delta > 0:
                risers.append(item)
            elif delta < 0:
                droppers.append(item)
    risers.sort(key=lambda x: -x["delta"])
    droppers.sort(key=lambda x: x["delta"])
    new_entries = [{"name": b["name"], "rank": b["rank"]}
                   for b in current if b["name"] not in base]
    dropouts = [{"name": b["name"], "prevRank": b["rank"]}
                for b in baseline if b["name"] not in cur]
    cur_tags = dict(_top_tags([{"tags": b["tags"]} for b in current], 50))
    base_tags = dict(_top_tags([{"tags": b["tags"]} for b in baseline], 50))
    tag_deltas = []
    for tag in set(cur_tags) | set(base_tags):
        d = cur_tags.get(tag, 0) - base_tags.get(tag, 0)
        if d:
            tag_deltas.append({"tag": tag, "current": cur_tags.get(tag, 0),
                               "baseline": base_tags.get(tag, 0), "delta": d})
    tag_deltas.sort(key=lambda x: -abs(x["delta"]))
    cur_cs, base_cs = _cross_section(current), _cross_section(baseline)

    def _delta(key):
        a, b = cur_cs.get(key), base_cs.get(key)
        return round(a - b, 4) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None

    return {
        "risers": risers[:5],
        "droppers": droppers[:5],
        "newEntries": new_entries[:10],
        "newEntriesTotal": len(new_entries),
        "dropouts": dropouts[:10],
        "dropoutsTotal": len(dropouts),
        "tagDeltas": tag_deltas[:10],
        "heatMedianDelta": _delta("heatMedian"),
        "heatTop3ShareDelta": _delta("heatTop3Share"),
        "wordsMedianDelta": _delta("wordsMedian"),
    }


def compute_hard_metrics(
    books: List[Dict[str, Any]],
    history_snapshots: Optional[List[Dict[str, Any]]] = None,
    data_as_of: str = "",
) -> Dict[str, Any]:
    """硬指标：排名升降/新进/掉榜/标签增减/热度与字数变化，后端算、前端可核。

    history_snapshots: [{date, books}, ...]（含当前期或不含均可，按日期去重，
    以 data_as_of 为当前期）。少于 2 个日期 = 无历史，明说样本不足只做截面。
    """
    current = _norm_books(books)
    snaps: Dict[str, List[Dict[str, Any]]] = {}
    for snap in history_snapshots or []:
        if not isinstance(snap, dict):
            continue
        date = str(snap.get("date") or "")[:10]
        snap_books = _norm_books(snap.get("books") or [])
        if date and snap_books:
            snaps[date] = snap_books
    if data_as_of and current:
        snaps[data_as_of[:10]] = current
    dates = sorted(snaps)
    metrics: Dict[str, Any] = {
        "metricsVersion": METRICS_VERSION,
        "snapshotDates": dates,
        "snapshotCount": len(dates),
        "current": _cross_section(current),
        "hasHistory": len(dates) >= 2,
        "vsYesterday": None,
        "vsBaseline": None,
        "baselineDate": None,
        "baselineDaysAgo": None,
    }
    if len(dates) < 2:
        metrics["historyNote"] = (
            "历史快照不足（仅当日截面），不做升降/转型判断；"
            "积累至少 2 天快照后自动给出真趋势。")
        return metrics
    current_date = dates[-1]
    prev_date = dates[-2]
    metrics["vsYesterday"] = {
        "fromDate": prev_date, "toDate": current_date,
        **_compare(snaps[current_date], snaps[prev_date]),
    }
    # 7 天基线：取距当前 5-9 天内最接近 7 天的一期；没有就用最老一期并如实标天数
    try:
        cur_dt = datetime.strptime(current_date, "%Y-%m-%d")
        dated = [(abs((cur_dt - datetime.strptime(d, "%Y-%m-%d")).days - 7), d,
                  (cur_dt - datetime.strptime(d, "%Y-%m-%d")).days)
                 for d in dates[:-1]]
        dated.sort()
        _diff, baseline_date, days_ago = dated[0]
    except ValueError:
        baseline_date, days_ago = dates[0], None
    metrics["baselineDate"] = baseline_date
    metrics["baselineDaysAgo"] = days_ago
    metrics["vsBaseline"] = {
        "fromDate": baseline_date, "toDate": current_date,
        "daysAgo": days_ago,
        **_compare(snaps[current_date], snaps[baseline_date]),
    }
    metrics["historyNote"] = (
        f"基于 {len(dates)} 天快照（{dates[0]} ~ {current_date}），"
        f"基线为 {days_ago} 天前（{baseline_date}）。")
    return metrics


def evidence_hot_words(books: List[Dict[str, Any]],
                       metrics: Optional[Dict[str, Any]] = None,
                       limit: int = 7) -> List[Dict[str, Any]]:
    """热词证据化：命中本数 + 代表书（书名+排名），结论可回指。"""
    norm = _norm_books(books)
    tag_delta = {}
    if metrics and metrics.get("vsBaseline"):
        tag_delta = {d["tag"]: d["delta"]
                     for d in metrics["vsBaseline"].get("tagDeltas", [])}
    out = []
    for tag, count in _top_tags([{"tags": b["tags"]} for b in norm], 20):
        reps = [b for b in norm if tag in b["tags"]][:3]
        out.append({
            "word": tag,
            "hitCount": count,
            "share": round(count / len(norm), 4) if norm else 0,
            "tagDelta": tag_delta.get(tag),
            "representatives": [
                {"name": b["name"], "rank": b["rank"],
                 "author": b["author"], "bookId": b["bookId"]}
                for b in reps],
            "reason": f"Top{len(norm)} 中 {count} 本命中该标签",
            "usage": "代表书见证据列表，结论可回指书名与排名",
        })
        if len(out) >= limit:
            break
    return out


def _bigram_similarity(a: str, b: str) -> float:
    def grams(t):
        t = re.sub(r"\s+", "", t or "")
        return {t[i:i + 2] for i in range(len(t) - 1)} or {t}
    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def build_candidates(books: List[Dict[str, Any]],
                     metrics: Optional[Dict[str, Any]] = None,
                     category: str = "",
                     limit: int = 12,
                     exclude_titles: Optional[set] = None,
                     variant: int = 0) -> List[Dict[str, Any]]:
    """灵感候选制：先列 8-12 候选（卖点/基因来源/差异/市场依据评分带依据），
    用户挑 1 个才扩写（expansion 预置，含书名<=15字/简介/前三章钩子/
    金手指代价/网文认知合同检查）。差异度检查防换皮：候选间卖点相似度
    过高直接剔除，不凑数编造。"""
    norm = _norm_books(books)
    if not norm:
        return []
    evidence = evidence_hot_words(norm, metrics, limit=10)
    tag_delta = {}
    if metrics and metrics.get("vsBaseline"):
        tag_delta = {d["tag"]: d["delta"]
                     for d in metrics["vsBaseline"].get("tagDeltas", [])}
    genes: List[Tuple[str, Dict[str, Any]]] = []
    for ev in evidence:
        genes.append((ev["word"], ev))
    for term in _CATEGORY_TERMS.get((category or "").strip(), []):
        if term not in [g for g, _ in genes]:
            genes.append((term, {"word": term, "hitCount": 0, "share": 0,
                                 "representatives": []}))
    candidates: List[Dict[str, Any]] = []
    # 基因两两组合（主基因 x 副基因错位），保证候选彼此不同
    combos: List[Tuple[str, str]] = []
    words = [g for g, _ in genes]
    for i, main in enumerate(words):
        for j in (1, 2, 3):
            if i + j < len(words):
                combos.append((main, words[i + j]))
    ev_by_word = {g: ev for g, ev in genes}
    # 手动重生成时按代次轮换组合顺序，避免每次同一批候选
    if variant and combos:
        shift = (variant * 3) % len(combos)
        combos = combos[shift:] + combos[:shift]
    # sub 是基因名词（诡异/副本/求生），模板里只能作名词宾语，不能填进动词位
    # （「只有我能诡异」「垄断副本」是病句）；卖点用固定直白词，差异靠 main 与句式。
    # v3 句式：具体事件/身份错位/反差/悬念各一，禁功能占有模板
    # （我有无限X/囤了亿吨X 在榜 1903 本 0 命中，见 score_title v3 标尺）
    title_tpls = [
        "{main}降临，全小区就我没重生",
        "说好苟命，我却在{main}收租",
        "什么叫我成了{main}的BOSS？",
        "被{main}选中当祭品，我反手举报了",
        "别人逃命，我把{main}开成宾馆",
        "全班被拉进{main}，我交白卷",
        "{main}第一夜，门外站着我自己",
        "刚进{main}，NPC喊我老板",
    ]
    for main, sub in combos:
        if len(candidates) >= limit:
            break
        ev = ev_by_word.get(main, {})
        hit = int(ev.get("hitCount") or 0)
        share = float(ev.get("share") or 0)
        delta = tag_delta.get(main) or 0
        # 市场依据评分（公式写明，不编）：命中占比 0-50 + 命中本数 0-30 + 标签增减 -10..20
        score = int(round(min(50, share * 200) + min(30, hit * 3)
                          + max(-10, min(20, delta * 4))))
        score = max(0, min(100, score))
        selling = f"{main} x {sub}：把「{main}」的已验证需求，换到「{sub}」的处境里兑现"
        # 差异度按基因组合判（卖点句式相同不算换皮，基因相同才算）
        if any(set(c.get("genes") or []) == {main, sub} for c in candidates):
            continue
        if any(_bigram_similarity(f"{main}{sub}",
                                  "".join(c.get("genes") or [])) > 0.8
               for c in candidates):
            continue  # 差异度检查：换皮候选剔除
        reps = ev.get("representatives") or []
        cand_titles = [tpl.format(main=_title_gene(main), sub=sub) for tpl in title_tpls]
        picked_title = pick_best_title(
            cand_titles, exclude=(exclude_titles or set())
            | {str((c.get("expansion") or {}).get("title") or "")
               for c in candidates},
            evidence_terms=[main, sub])
        title = picked_title["title"]
        if not title:
            continue
        intro = (f"主角被「{sub}」的规则逼到绝境，却发现「{main}」正是破局的钥匙；"
                 "第一章当场兑现一次跨阶收益，代价随之找上门。")
        expansion = {
            "title": title,
            "intro": intro,
            "openingHooks": [
                f"第一章：主角在「{sub}」的公开场合被当众判死/羞辱，「{main}」机制当场反向生效，收益到账。",
                "第二章：收益引来体系内大人物查账，主角用规则本身自证合法，反手拿下第一个筹码。",
                "第三章：代价第一次结算，主角必须在保住收益与保住同伴之间二选一，钩子拉满。",
            ],
            "goldenFinger": f"「{main}」机制：收益即时兑现、可验证；每次使用积累一笔可见代价。",
            "goldenFingerCost": "代价与收益同账：用得越狠，结算时被体系收走的东西越贵，不能无脑无敌。",
            "titleScore": picked_title["score"],
            "titleScoreBasis": picked_title["basis"],
            "titleCandidates": picked_title["candidates"],
            "titleDegraded": True,
            "titleQualityNote": (
                f"确定性模板书名（{picked_title['score']} 分），扩写前建议用模型"
                "按高品质标尺二阶段打磨"),
            "cognitionChecks": [
                {"item": "书名<=15字且达80分门槛", "pass": len(title) <= 15 and picked_title["score"] >= TITLE_PASS_SCORE,
                 "note": f"《{title}》{len(title)} 字，书名分 {picked_title['score']}（{picked_title['basis']}）"},
                {"item": "简介第一屏写清处境/金手指/第一章事件",
                 "pass": bool(intro), "note": "简介含处境、机制与第一章兑现"},
                {"item": "前三章钩子与即时反馈", "pass": True,
                 "note": "第一章兑现、第二章查账、第三章代价结算"},
                {"item": "金手指有代价", "pass": True, "note": "代价同账结算"},
                {"item": "与榜上书差异", "pass": bool(reps),
                 "note": ("基因来自代表书但处境/机制错位，非换皮"
                          if reps else "无代表书证据，立项前需人工核差异")},
            ],
        }
        candidates.append({
            "id": f"cand_{len(candidates) + 1}_{main}_{sub}",
            "genes": [main, sub],
            "sellingPoint": selling,
            "geneSources": reps,
            "difference": f"借「{main}」的已验证需求，但主角处境与兑现方式换成「{sub}」，不复刻代表书的身份与开局。",
            "marketEvidence": {
                "hitCount": hit,
                "share": share,
                "tagDelta": delta if metrics and metrics.get("hasHistory") else None,
                "score": score,
                "scoreBasis": (f"命中 {hit} 本（占比 {round(share * 100, 1)}%）"
                               + (f"，基线以来标签 {delta:+d}" if metrics and metrics.get("hasHistory") else "，无历史不计增减")
                               + "；评分=占比(<=50)+命中(<=30)+增减(-10..20)"),
            },
            "expansion": expansion,
        })
    return candidates


def candidate_diversity(candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    """候选差异度体检：两两卖点相似度，>0.55 视为换皮风险。"""
    pairs = []
    max_sim = 0.0
    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            sim = _bigram_similarity(
                "".join(candidates[i].get("genes") or [])
                or candidates[i].get("sellingPoint", ""),
                "".join(candidates[j].get("genes") or [])
                or candidates[j].get("sellingPoint", ""))
            max_sim = max(max_sim, sim)
            if sim > 0.55:
                pairs.append({"a": candidates[i].get("id"),
                              "b": candidates[j].get("id"),
                              "similarity": round(sim, 3)})
    return {"maxSimilarity": round(max_sim, 3), "flaggedPairs": pairs,
            "ok": not pairs}


_TITLE_RUBRIC = """书名高品质标尺 v5（后端按此打分，胜出 <80 分淘汰）：
90 档高品质 = 可代入场景（宿舍/小区/班级/公司/家里/村里等读者住过干过的地方）
+ 主角明确态度/选择（不当/不救/拒绝/我选择/摆烂/举报式表态）+ 具体冲突事件
+ 至少 3 个品质要素；缺场景或缺态度封顶 88。
下限锚点《宿舍求生：我不当圣母了》只有场景+态度、没有具体冲突事件，只是及格线
（74 分），胜出书名必须明显高过它，不许拿它当水平标准。
正锚点（在榜高品质名句，冲这个水准）：《末世：全小区重生，我不当圣母了》
《全球死考：刚下刑场你让我去考试》《系统想害我，我选择上交国家》。
负锚点（用户判不行，禁止同类）：《末世签字即封楼，我不当圣母了》机制黑话+复刻锚点短语；
《全县唯一入殓师，诡异都跪喊我大嫂》猎奇身份+跪喊堆梗、无场景无态度；
《给仙帝办完葬礼，我变回12岁》无因果事件拼贴。猎奇职业/唯一性/年龄变化本身不是卖点。
先定可代入场景+主角态度，再发散句式；每条自检：场景在哪、主角态度是什么、
读者为什么想点——答不上来就删。结构齐（题材+具体身份/场景+反常事件）只是入场券；
80 档可用 = 结构齐 + 2 个品质要素；70 档压线结构句淘汰。
品质要素五种：强反差句式（说好X却Y/别人X我Y/全X就我没/被当成/什么叫/无所谓/反手）、
众人反应（全小区/全班/乘客/村民/NPC 被波及：吓哭/破防/喊我/当成/没重生）、
梗与口语传播（上交国家/不当圣母/交白卷/摆烂/躺平/享乐/暴富/破防/收租/举报了）、
悬念留白（什么叫我成了…？/门外站着我自己/才知/没了）、
画面特异（具体场景/身份+反常行为，能脑补第一章）。
高品质锚点（学品质不抄名不拼贴）：《末世：全小区重生，我不当圣母了》
《恐怖游戏：开局皮嫁骨吓哭全球！》《系统想害我，我选择上交国家》
《全球死考：刚下刑场你让我去考试》《开局诡宅，我被乘客当成厉诡》。
压线反例（62-74 分，禁止同类）：《列车求生：我被当成了大佬的崽》
《全班被拉进末世，我交白卷》《刚进末世，NPC喊我老板》。
模板功能句（我有无限X/囤了亿吨X/通关提示）封顶 58，文艺怪句与封神/无敌宣告禁止。"""


def _split_polished(items) -> List[str]:
    out: List[str] = []
    for x in items or []:
        for part in re.split(r"[\n；;]", str(x or "")):
            part = part.strip().strip("《》「」『』\"''“”‘’ ")
            # 只剥列表序号前缀（1. / 1、/ - ），不剥书名本身的数字开头、不拆顿号
            part = re.sub(r"^(?:[-·]\s*|\d{1,2}[.、)]\s*)", "", part).strip()
            if part:
                out.append(part)
    return out[:20]


async def _polish_titles(data: dict, *, books, category, exclude_titles,
                         evidence_terms, model, provider, domain, timeout) -> dict:
    """二阶段：模型按高品质标尺批判第一阶段候选，对每条灵感重写打磨 8 个新候选，
    与原候选合并打分选优；胜出仍 <80 的灵感淘汰。打磨调用失败时同样执行 80 门槛
    （只留第一阶段已 >=80 的），全淘汰则回退本地兜底并明示降级，不交压线货。"""
    inspirations = data.get("inspirations") or []
    if not inspirations or data.get("source") != "llm":
        return data
    if any("titleDegraded" in ins for ins in inspirations):
        return data  # 第一阶段全被淘汰走的本地兜底，已明示降级，不再打磨
    polished_by_idx: Dict[int, List[str]] = {}
    try:
        from app.core.llm_helper import call_llm as _polish_llm
        brief = []
        for i, ins in enumerate(inspirations):
            cands = ins.get("titleCandidates") or []
            brief.append({
                "index": i,
                "hook": ins.get("hook"), "coreSetting": ins.get("coreSetting"),
                "protagonist": ins.get("protagonist"),
                "goldenFinger": ins.get("goldenFinger"),
                "currentBest": {"title": ins.get("title"), "score": ins.get("titleScore")},
                "candidates": [{"title": c.get("title"), "score": c.get("score")}
                               for c in cands[:12]],
            })
        board = "、".join(str(b.get("name") or "") for b in books[:15])
        raw = await asyncio.wait_for(
            _polish_llm(
                messages=[
                    {"role": "system", "content":
                     "你是网文书名主编，只输出严格 JSON，不要解释不要围栏，"
                     "不要输出思考过程、不要英文分析，第一个字符就是 {"
                     "你的工作是淘汰压线书名、重写出高品质书名，宁缺毋滥。"},
                    {"role": "user", "content":
                     f"{_TITLE_RUBRIC}\n\n榜单在榜书名（禁止重名/拼贴片段）：{board}\n\n"
                     f"待打磨灵感：{json.dumps(brief, ensure_ascii=False)}\n\n"
                     "任务：逐条批判现有候选（先查可代入场景+主角态度，缺一就是压线货；"
                     "猎奇身份堆梗/机制黑话/无因果拼贴/复刻锚点短语直接淘汰），"
                     "然后为每条灵感发散重写 20 个新候选书名：保留题材与核心设定，"
                     "每条 <=15 字（逐字数，超长直接作废）、至少 3 个品质要素冲 90 档、"
                     "20 条开头互不相同（不许全是同一题材词冒号开头）、跨 8 句式、"
                     "与现有候选和榜单书名都不重名不近似；禁止直接套用锚点短语"
                     "（上交国家/不当圣母/全小区重生/吓哭全球/反手举报了/就我没重生/收租）"
                     "拼贴——这些梗一律不许出现在候选里，梗要从本灵感设定里长出来；"
                     "禁止功能句（能看到提示/无限/金手指/被动技无敌）。不要输出分析过程。\n"
                     '输出 JSON：{"inspirations":[{"index":0,"polished":["书名1","...共20条"]}]}'},
                ],
                model=model, provider=provider, temperature=0.9,
                max_tokens=4096, novel_id="system_market_radar",
                feature_domain=domain, skip_auto_injection=True, use_cache=False),
            timeout=min(float(timeout), 180.0))
        obj = _extract_json(str(raw or "")) or {}
        for item in obj.get("inspirations") or []:
            if isinstance(item, dict) and isinstance(item.get("index"), int) \
                    and 0 <= item["index"] < len(inspirations):
                polished_by_idx[item["index"]] = _split_polished(item.get("polished"))
    except Exception as exc:
        logger.warning("[CreationTrend] 书名二阶段打磨失败（%s），按 80 门槛过滤第一阶段", exc)
    kept, seen = [], set()
    for i, ins in enumerate(inspirations):
        old_titles = [c.get("title") for c in (ins.get("titleCandidates") or [])]
        picked = pick_best_title(
            polished_by_idx.get(i, []) + [ins.get("title")] + old_titles,
            exclude=(exclude_titles or set()) | seen,
            evidence_terms=evidence_terms)
        if picked["score"] < TITLE_PASS_SCORE or not picked["title"]:
            logger.info("[CreationTrend] 灵感书名打磨后仍 %s 分 <80，淘汰《%s》",
                        picked["score"], ins.get("title"))
            continue
        seen.add(picked["title"])
        kept.append({**ins, "title": picked["title"],
                     "titleScore": picked["score"],
                     "titleScoreBasis": picked["basis"],
                     "titleCandidates": picked["candidates"],
                     "titleDegraded": False, "titleQualityNote": "",
                     "titlePolished": bool(polished_by_idx.get(i))})
    if not kept and polished_by_idx:
        # 第一轮打磨全军覆没：点名失败再打磨一轮，不直接交模板兜底
        try:
            from app.core.llm_helper import call_llm as _polish_llm2
            raw = await asyncio.wait_for(
                _polish_llm2(
                    messages=[
                        {"role": "system", "content":
                         "你是网文书名主编，只输出严格 JSON，不要解释不要围栏。"},
                        {"role": "user", "content":
                         f"{_TITLE_RUBRIC}\n\n上一轮重写全部未达 80 分被淘汰。"
                         "被淘汰的候选与死因（不许再写同类，尤其不许再用"
                         "不当圣母/上交国家/反手举报了/就我没重生/收租这些借来的梗）："
                         + "；".join(
                             f"《{c.get('title')}》{c.get('score')}分"
                             for ins in inspirations
                             for c in (ins.get("titleCandidates") or [])[:3])
                         + "。"
                         "常见死因：无可代入场景、无主角态度、猎奇身份堆梗、机制黑话、"
                         "无因果拼贴、抄锚点短语、同前缀刷屏、超 15 字、"
                         "品质要素不足、功能句。这一轮换完全不同的切入点："
                         "先定可代入场景（宿舍/小区/班级/公司/家里）和主角态度（拒绝/选择/摆烂），"
                         "再发散句式；每条自检场景在哪、态度是什么、为什么想点。\n"
                         f"待打磨灵感：{json.dumps(brief, ensure_ascii=False)}\n"
                         "每条灵感发散重写 20 个候选：<=15 字、>=3 品质要素、开头互不相同、"
                         "不套锚点短语、不写功能句。\n"
                         '输出 JSON：{"inspirations":[{"index":0,"polished":["书名1","...共20条"]}]}'},
                    ],
                    model=model, provider=provider, temperature=1.0,
                    max_tokens=4096, novel_id="system_market_radar",
                    feature_domain=domain, skip_auto_injection=True, use_cache=False),
                timeout=min(float(timeout), 180.0))
            obj = _extract_json(str(raw or "")) or {}
            retry_by_idx: Dict[int, List[str]] = {}
            for item in obj.get("inspirations") or []:
                if isinstance(item, dict) and isinstance(item.get("index"), int) \
                        and 0 <= item["index"] < len(inspirations):
                    retry_by_idx[item["index"]] = _split_polished(item.get("polished"))
            seen = set()
            for i, ins in enumerate(inspirations):
                old_titles = [c.get("title") for c in (ins.get("titleCandidates") or [])]
                picked = pick_best_title(
                    retry_by_idx.get(i, []) + polished_by_idx.get(i, [])
                    + [ins.get("title")] + old_titles,
                    exclude=(exclude_titles or set()) | seen,
                    evidence_terms=evidence_terms)
                if picked["score"] < TITLE_PASS_SCORE or not picked["title"]:
                    continue
                seen.add(picked["title"])
                kept.append({**ins, "title": picked["title"],
                             "titleScore": picked["score"],
                             "titleScoreBasis": picked["basis"],
                             "titleCandidates": picked["candidates"],
                             "titleDegraded": False, "titleQualityNote": "",
                             "titlePolished": True})
        except Exception as exc:
            logger.warning("[CreationTrend] 书名打磨重试失败: %s", exc)
    if kept:
        data["inspirations"] = kept
    else:
        # 全淘汰：回退本地兜底模板并明示降级（_normalize_inspirations 兜底分支）
        fallback = _heuristic(books, [t for t, _ in _top_tags(books)], category)
        data["inspirations"] = _normalize_inspirations(
            {}, fallback["inspirations"], exclude_titles=exclude_titles,
            evidence_terms=evidence_terms)
        data["title_gate_fallback"] = True
        data["title_gate_reason"] = ("polish_failed" if not polished_by_idx
                                     else "below_80_after_polish")
    data["inspirations_compat"] = [{
        "title": x["title"], "one_liner": x["hook"], "protagonist": x["protagonist"],
        "mechanism": x["goldenFinger"], "opening": [x["openingScene"]] if x["openingScene"] else [],
        "tags": x["sellingPoints"],
    } for x in data["inspirations"]]
    return data


async def _generate_creation_trend_impl(
    books: List[Dict[str, Any]],
    *,
    platform: str,
    rank_type: str,
    gender: str,
    category: str,
    data_as_of: str = "",
    force: bool = False,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    history_snapshots: Optional[List[Dict[str, Any]]] = None,
    snapshot_at: str = "",
    historical: bool = False,
) -> dict:
    import time as _time
    _deadline = _time.monotonic() + _trend_total_budget()

    def _remaining() -> float:
        return max(0.0, _deadline - _time.monotonic())

    raw_books = [b for b in (books or []) if isinstance(b, dict)]
    snapshot_count = len(raw_books)
    books = raw_books[:30]
    if not books:
        return {
            "success": False,
            "message": "当前分类没有榜单快照，请先同步榜单数据。",
            "source": "empty",
            **build_availability(0, category, platform, reason="empty_corpus"),
        }

    latest = data_as_of or _today_str()
    fp = _fingerprint(books)
    # 硬指标/范围/证据先算（确定性），模型只解读，不许编数字
    scope = build_scope(platform, rank_type, gender, category, books,
                        latest, snapshot_at)
    hard_metrics = compute_hard_metrics(books, history_snapshots, latest)
    evidence_words = evidence_hot_words(books, hard_metrics)
    # 当日缓存：键只含期号+范围。同一天已生成直接读缓存秒开，不调模型；
    # 榜单当日更新（指纹变）只提示可手动刷新，不自动重生成；
    # 跨天（生成日期不是今天）才自动生成新一期；手动 force 才重生成。
    # 历史期号（用户在期号选择器选定）已生成同样直接读，不重生成。
    key = _daily_cache_key(latest, platform, rank_type, gender, category)
    prev = _read_cache(key)
    if not force and prev and "available" in prev:
        generated_day = str(prev.get("generated_at") or "")[:10]
        # 降级版（模型失败/书名全淘汰兜底）不作当日命中：模型恢复后自动重生成，
        # 不让上午的失败锁死全天；历史期号用户显式选定则照读。
        degraded = bool(prev.get("ai_unavailable_reason") or prev.get("title_gate_fallback"))
        if historical or (generated_day == _today_str() and not degraded):
            prev["cached"] = True
            prev["cache_status"] = "historical" if historical else "today"
            prev["board_updated_since_generation"] = bool(
                prev.get("board_fingerprint") and prev["board_fingerprint"] != fp)
            return prev
    history = _scope_history(platform, rank_type, gender, category)
    if prev is None and history:
        # 旧键缓存迁移只认当前缓存版本：版本键升级（如书名标尺 v19→v20）后
        # 旧版当日缓存不得沿用冒充新版，只作避重复素材。
        cand = history[0]
        if str(cand.get("data_as_of") or "") == latest \
                and cand.get("cache_version") == _CACHE_VERSION:
            prev = cand
    avoid = _avoid_material(prev, history)
    board_titles = {str(b.get("name") or "").strip() for b in books}
    exclude_titles = set(avoid["titles"]) | board_titles
    generation_count = int((prev or {}).get("generation_count") or 0) + 1
    candidates = build_candidates(
        books, hard_metrics, category,
        exclude_titles=exclude_titles, variant=generation_count - 1)

    top_tags = _top_tags(books, 10)
    prompt_books = "\n".join(_book_line(i, b) for i, b in enumerate(books[:30]))
    prompt_tags = "、".join(f"{t}({c})" for t, c in top_tags) or "无标签"

    schema = {
        "report": {
            "headline": "一句话总判断，<=40字",
            "overview": "市场主叙事，120-180字，必须引用榜单里的题材/标签",
            "readerMood": "固定写：无评论证据，不判断读者情绪",
            "laneTrend": "赛道变化，80-140字",
            "topicOpportunity": "可切入的机会，80-140字",
            "commercialAdvice": "写作建议，80-160字，具体到书名/简介/前三章",
            "riskNotes": "风险提醒，80-160字，具体到不能写什么",
        },
        "hotWords": [{"word": "热词", "reason": "为什么热", "usage": "怎么用"}],
        "tags": ["7个题材标签"],
        "sentimentKeywords": [],
        "inspirations": [{
            "title": "选定的新书标题，严格<=15字",
            "titleCandidates": ["8个候选书名，各<=15字，跨句式各一，每条是一件反常的具体事且至少含2个品质要素"],
            "hook": "一句话卖点，<=40字",
            "coreSetting": "世界/核心设定，80-160字",
            "protagonist": "主角身份/性格/处境，60-120字",
            "conflict": "核心冲突，60-120字",
            "goldenFinger": "金手指/机制，60-140字",
            "sellingPoints": ["3个爽点/反差"],
            "keywords": ["3个标签"],
        }],
        "writingToolkit": {
            "titlePatterns": ["4条可套用标题句式"],
            "openingHooks": ["4条开篇钩子"],
            "characterArcs": ["4条人物弧线"],
            "plotDevices": ["4个剧情装置"],
            "avoidPitfalls": ["4条避坑提醒"],
        },
    }
    default_system = (
        "你是中文网文市场分析师，只根据用户给出的榜单快照归纳，不编造不存在的书或数据。"
        "你的输出必须是严格 JSON，不要 Markdown 代码围栏，不要解释。"
        "所有结论都要能回指到榜单里的书名、标签或排名；没有证据就写‘样本不足’。"
        "inspirations 不写开局/前三章，不要生成 openingScene。"
    )
    try:
        from app.core.prompt_registry import get_prompt
        system = get_prompt("trend_wind_vane", default_system)
    except Exception:
        system = default_system
    metrics_brief = json.dumps({
        "scope": scope["scopeText"],
        "hasHistory": hard_metrics["hasHistory"],
        "historyNote": hard_metrics.get("historyNote"),
        "current": hard_metrics["current"],
        "vsYesterday": hard_metrics.get("vsYesterday"),
        "vsBaseline": hard_metrics.get("vsBaseline"),
        "evidenceHotWords": [
            {"word": e["word"], "hitCount": e["hitCount"],
             "representatives": e["representatives"]}
            for e in evidence_words],
    }, ensure_ascii=False)
    user = f"""【范围】{scope['scopeText']}
【硬指标（后端确定性计算，你只能解读这些数字，禁止编造占比/升降/转型结论；无历史时只做当日截面）】
{metrics_brief}
【Top30】
{prompt_books}

【标签分布】
{prompt_tags}

【任务】
生成“今日创作风向标”，面向正在决定下一本书写什么的作者。
0. **硬性体积约束**：整份 JSON 总字数（含键名）控制在 4600 字以内。宁可少写一条灵感、少一条工具条目，也不要把输出堆到被 max_tokens 截断 —— 截断一次，整份报告就作废。
   要求：
1. report.headline 一句话总判断；overview 说明市场主叙事，必须写出“哪两类/三类分流”，不要空泛。
2. 提炼 6 个 hotWords：必须是 3-6 字的**市场概念**（如“数值贬值/降维养老/手搓工业/阵营搅局/规则侵蚀/错位降临”），不要用“玄幻/穿越/系统”这种题材标签。每个给 reason（为什么现在有效）与 usage（具体怎么写）。
3. 只给真正达到可写标准的原创灵感，1-3 个即可；宁缺毋滥，不要为了凑数编造。不要直接抄榜单书名；**每条灵感的书名 title 必须严格控制在 15 字以内**；每个含 title/hook/coreSetting/protagonist/conflict/goldenFinger/sellingPoints/keywords；**不要写开局/前三章，不要生成 openingScene**。
   - protagonist 必须是具体职业/身份（如“基层法官助理/退役军工工匠/刚转正的实习调查员”），不能只写“底层少年”。
   - goldenFinger 必须有代价或限制，不能无脑无敌。
   - sellingPoints 是 3 条读者爽点，不是标签堆砌。
4. writingToolkit 的 5 个数组各 4 条；每条用“名称：解释”的结构，解释要具体到动作/场景，禁止“要写好人物”这类空话。
5. 严禁编造数据；没有证据的字段用“样本不足”而不是猜；不要复用榜单书名作为灵感标题。
6. 书名质量（v5 高品质标尺，用户判 v4 四条只有《宿舍求生：我不当圣母了》看得过去）：
   - 档位定义（后端按此打分，胜出 <80 分的灵感会被淘汰，宁缺毋滥）：
     90 档高品质 = 可代入场景（宿舍/小区/班级/公司/家里/村里）+ 主角明确态度/选择
     （不当/不救/拒绝/我选择/摆烂/举报）+ 具体冲突事件 + 至少 3 个品质要素；
     缺场景或缺态度封顶 88。《宿舍求生：我不当圣母了》只是及格线下限（74 分，
     只有场景+态度没有具体冲突），胜出必须明显高过它；正锚点冲在榜名句水准
     （全小区重生不当圣母/全球死考/上交国家）。先定场景+态度+冲突事件再发散。
     80 档可用 = 结构齐 + 2 个品质要素；70 档压线直接淘汰。
     负锚点禁止同类：《末世签字即封楼，我不当圣母了》机制黑话+复刻锚点短语、
     《全县唯一入殓师，诡异都跪喊我大嫂》猎奇身份跪喊堆梗、《给仙帝办完葬礼，我变回12岁》
     无因果拼贴——猎奇职业/唯一性/年龄变化本身不是卖点，没有场景和态度就是不行。
   - 品质要素五种：①强反差句式（说好X却Y/别人X我Y/全X就我没/被当成/什么叫/无所谓/害我却被我反手）
     ②众人反应（全小区/全班/乘客/村民/NPC 被主角行为波及：吓哭/破防/喊我/当成/没重生）
     ③梗与口语传播（上交国家/不当圣母/交白卷/摆烂/躺平/享乐/暴富/破防/收租/举报了，能被读者复述转发）
     ④悬念留白（什么叫我成了…？/门外站着我自己/才知/没了）⑤画面特异（具体场景/身份+反常行为，能脑补第一章）。
   - 高品质锚点（学品质不抄名、不拼贴片段）：《末世：全小区重生，我不当圣母了》
     《恐怖游戏：开局皮嫁骨吓哭全球！》《系统想害我，我选择上交国家》
     《全球死考：刚下刑场你让我去考试》《开局诡宅，我被乘客当成厉诡》——
     共同点：具体处境+反常行为+旁人反应或梗，念一遍就想点。
   - 每条灵感给 8 个 titleCandidates：跨句式（事件开局/身份错位/反常行为+结果/
     众人反应/口语吐槽/悬念结果/数字落具体事/低身份反转）各一，
     每条至少含 2 个品质要素，其中至少 3 条冲 90 档（3 个品质要素）。
     后端打分后还会二阶段发散 20 条批判打磨，第一阶段宁可大胆，不要平庸句。
   - 反例（压线货，禁止同类）：《列车求生：我被当成了大佬的崽》《全班被拉进末世，我交白卷》
     《刚进末世，NPC喊我老板》《别人逃命，我把规则怪谈开成宾馆》——结构对但品质要素不足/梗弱，
     v4 打分 62-74，全部淘汰；《末日庇护所：我囤了亿吨水》《全民求生：我有无限淡水》
     《规则怪谈：我能看见通关提示》模板功能句封顶 58；《账房先生不收怪谈的税》文艺怪句禁；
     禁封神/无敌/最强式宣告，禁只有身份没有事件。
   - 自检：每个候选先答三问——可代入场景在哪、主角态度是什么、读者为什么想点；
     答不上来或品质要素 <2 个的删掉重写；8 个不得共用同一开头/同一场景词，
     场景、身份、事件至少换两样；念一遍想不想点，不想点就重写。

{{avoid_block}}
【JSON 结构】
{json.dumps(schema, ensure_ascii=False, indent=2)}
"""
    avoid_block = ""
    if prev or avoid["titles"]:
        avoid_block = (
            "【避开上一版，不要重复生成相同内容】\n"
            f"上一版热词：{'、'.join(avoid['hotWords']) or '无'}——本版热词至少一半要换新角度；\n"
            f"上一版结论：{avoid['headline']} {avoid['thesis']}——结论句不得复述，换判断角度；\n"
            "已用过的灵感/候选书名（禁止重名与近似句式）："
            f"{'、'.join(sorted(avoid['titles'])[:30]) or '无'}。\n")
    user = user.replace("{avoid_block}", avoid_block)
    # T-225：AI 这一环没成，也得说清是哪一种没成（未配置 / 超时 / 模型报错）。
    # 三种都仍然给本地兜底内容（source=heuristic），但原因必须能分开读。
    # T-427：默认模型失败后允许换一次「备胎」（仅限用户没显式指定模型时）——
    # 实测默认模型 nvidia/glm-5.3-flash 在生成长 JSON 时经常 120s 超时并熔断，
    # 而配置里同时启用着 agnes-3.0-flash（握手 1.4s），却没人用它。
    source = "llm"
    ai_unavailable_reason: Optional[str] = None
    eff_model = model or ""
    eff_provider = provider or None
    used_model = ""
    try:
        from app.core.llm_helper import call_llm
        cfg_model, cfg_provider = _llm_model()
        eff_model = model or cfg_model
        # 当调用方显式传了 model 但未传 provider 时，交由 call_llm 按 model 自动解析对应 provider，避免错配
        eff_provider = provider if provider else (None if model else cfg_provider)
        # 用户显式选了模型时，禁止功能域映射把它顶替成别的模型（Token 大盘也按真实模型记账）
        domain = None if model else "market_radar"
        if _ai_channel_ready(eff_model, eff_provider or cfg_provider, feature_domain=domain) is False:
            logger.info("[CreationTrend] AI 通道未配置，直接用本地兜底")
            ai_unavailable_reason = "ai_not_configured"
            data = _normalize({}, books, source="heuristic", category=category, exclude_titles=exclude_titles, evidence_terms=[e["word"] for e in evidence_words])
        else:
            # 与 llm_helper 的读超时对齐；原来 120s 上限会让慢模型在后台被提前判死
            eff_timeout = min(max(float(_llm_timeout()), 240.0), max(_remaining(), 15.0))
            # 候选链：显式指定模型 → 只打它（尊重调用方，结论可复现）；
            # 走系统默认 → 失败后可以换一个已启用的其它文本模型再试一次。
            attempts: List[tuple] = [(eff_model, eff_provider)]
            if not model:
                _backup = _trend_backup_model(exclude=eff_model)
                if _backup:
                    attempts.append(_backup)
            obj = None
            last_error = ""
            for idx, (try_model, try_provider) in enumerate(attempts):
                if idx > 0 and _remaining() < 30:
                    logger.warning("[CreationTrend] 总时限将耗尽，跳过备胎模型，回退兜底")
                    break
                try:
                    raw = await asyncio.wait_for(
                        call_llm(
                            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                            model=try_model,
                            provider=try_provider,
                            temperature=0.55,
                            max_tokens=12288,
                            novel_id="system_market_radar",
                            feature_domain=domain,
                            skip_auto_injection=True,
                            use_cache=False,
                        ),
                        timeout=eff_timeout,
                    )
                    obj = _extract_json(str(raw or ""))
                    if not obj and str(raw or "").strip():
                        # 首次返回自然语言分析时，静默补跑一次结构化整理（不落 AI 解读历史表）
                        reformat_raw = await asyncio.wait_for(
                            call_llm(
                                messages=[
                                    {
                                        "role": "system",
                                        "content": "你是结构化整理助手。请把用户提供的榜单 AI 解读文本严格整理成指定的 JSON 对象，不要输出任何解释或 Markdown 围栏；所有 inspirations[].title 必须严格控制在 15 字以内。",
                                    },
                                    {
                                        "role": "user",
                                        "content": f"【榜单解读原文】\n{str(raw)[:6000]}\n\n【目标 JSON 结构】\n{json.dumps(schema, ensure_ascii=False)}",
                                    },
                                ],
                                model=try_model,
                                provider=try_provider,
                                temperature=0.2,
                                max_tokens=8192,
                                novel_id="system_market_radar",
                                feature_domain=domain,
                                skip_auto_injection=True,
                                use_cache=False,
                            ),
                            timeout=min(eff_timeout, 120.0, max(_remaining(), 15.0)),
                        )
                        obj = _extract_json(str(reformat_raw or ""))
                    if obj:
                        used_model = try_model
                        break
                    last_error = "非 JSON"
                except asyncio.TimeoutError:
                    last_error = "超时"
                except Exception as exc:
                    last_error = "%s: %s" % (type(exc).__name__, exc)
                logger.warning(
                    "[CreationTrend] 第 %d/%d 个模型 %s 未成（%s），%s",
                    idx + 1, len(attempts), try_model, last_error,
                    "换备胎重试" if idx + 1 < len(attempts) else "回退启发式",
                )
            if obj:
                data = _normalize(obj, books, source="llm", category=category, exclude_titles=exclude_titles, evidence_terms=[e["word"] for e in evidence_words])
                _pm, _pp = (used_model or eff_model), eff_provider
                if not model:
                    _bk = _trend_backup_model(exclude=_pm)
                    if _bk:
                        _pm, _pp = _bk
                data = await _polish_titles(
                    data, books=books, category=category,
                    exclude_titles=exclude_titles,
                    evidence_terms=[e["word"] for e in evidence_words],
                    model=_pm, provider=_pp, domain=domain, timeout=min(eff_timeout, max(_remaining(), 1.0)))
            else:
                ai_unavailable_reason = "ai_timeout" if last_error == "超时" else "ai_error"
                data = _normalize({}, books, source="heuristic", category=category, exclude_titles=exclude_titles, evidence_terms=[e["word"] for e in evidence_words])
    except Exception as exc:
        logger.warning(
            "[CreationTrend] LLM 失败（model=%s provider=%s，%s: %s），回退启发式",
            eff_model, eff_provider, type(exc).__name__, exc,
        )
        ai_unavailable_reason = "ai_error"
        data = _normalize({}, books, source="heuristic", category=category, exclude_titles=exclude_titles, evidence_terms=[e["word"] for e in evidence_words])

    # 防重复：与上一版比热词/书名/结论，超阈值自动重试一次（只重试模型版；
    # 兜底版靠候选轮换+书名去重，重复情况如实标注不假装）。
    dup = duplicate_report(data, avoid) if prev else {
        "duplicate": False, "hotOverlap": 0.0, "titleDuplicates": [],
        "headlineSimilarity": 0.0, "thesisSimilarity": 0.0}
    if dup["duplicate"] and source == "llm" and not ai_unavailable_reason and _remaining() > 60:
        try:
            from app.core.llm_helper import call_llm as _retry_llm
            retry_user = user + (
                "\n【上一稿与上一版重复，必须重写】"
                f"热词重合 {dup['hotOverlap']}，重复书名 {dup['titleDuplicates']}，"
                f"结论相似度 {dup['headlineSimilarity']}。"
                "热词换新角度、书名全部换新、结论换判断，禁止只换同义词。")
            raw2 = await asyncio.wait_for(
                _retry_llm(
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": retry_user}],
                    model=eff_model, provider=eff_provider,
                    temperature=0.85, max_tokens=12288,
                    novel_id="system_market_radar", feature_domain=domain,
                    skip_auto_injection=True, use_cache=False),
                timeout=min(max(float(_llm_timeout()), 240.0), max(_remaining(), 1.0)))
            obj2 = _extract_json(str(raw2 or ""))
            if obj2:
                data2 = _normalize(obj2, books, source="llm", category=category,
                                   exclude_titles=exclude_titles,
                                   evidence_terms=[e["word"] for e in evidence_words])
                _pm2, _pp2 = (used_model or eff_model), eff_provider
                if not model:
                    _bk2 = _trend_backup_model(exclude=_pm2)
                    if _bk2:
                        _pm2, _pp2 = _bk2
                data2 = await _polish_titles(
                    data2, books=books, category=category,
                    exclude_titles=exclude_titles,
                    evidence_terms=[e["word"] for e in evidence_words],
                    model=_pm2, provider=_pp2, domain=domain,
                    timeout=min(max(float(_llm_timeout()), 240.0), max(_remaining(), 1.0)))
                dup2 = duplicate_report(data2, avoid)
                if not dup2["duplicate"] or dup2["hotOverlap"] < dup["hotOverlap"]:
                    data, dup = data2, dup2
        except Exception as exc:
            logger.warning("[CreationTrend] 防重复重试失败: %s", exc)
    data["duplicate_check"] = dup
    if dup["duplicate"]:
        data["duplicate_warning"] = "本版与上一版仍有重复（已自动重试一次），可手动重新生成。"
    # 热词证据化合并：LLM 的 reason/usage 保留，命中数/代表书以后端为准；
    # LLM 热词无命中证据时标 hitCount=0，前端须提示慎用，不许冒充实证。
    ev_by_word = {e["word"]: e for e in evidence_words}
    merged_hot = []
    for hw in data.get("hotWords") or []:
        ev = ev_by_word.get(hw.get("word"))
        merged_hot.append({
            **hw,
            "hitCount": ev["hitCount"] if ev else 0,
            "share": ev["share"] if ev else 0,
            "tagDelta": ev.get("tagDelta") if ev else None,
            "representatives": ev["representatives"] if ev else [],
        })
    for ev in evidence_words:
        if ev["word"] not in {h["word"] for h in merged_hot}:
            merged_hot.append(ev)
    data["hotWords"] = merged_hot[:7]
    data["hot_terms"] = [
        {"term": h["word"], "why": h.get("reason", ""),
         "evidence": h.get("usage", ""), "hitCount": h.get("hitCount", 0),
         "share": h.get("share", 0), "tagDelta": h.get("tagDelta"),
         "representatives": h.get("representatives", [])}
        for h in data["hotWords"]]
    data.update({
        "success": True,
        "version": CONTRACT_VERSION,
        "contractVersion": CONTRACT_VERSION,
        "scope": scope,
        "hardMetrics": hard_metrics,
        "evidenceHotWords": evidence_words,
        "candidates": candidates,
        "candidateDiversity": candidate_diversity(candidates),
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "data_as_of": latest,
        "issue": latest.replace("-", ""),
        "books_count": len(books),
        # 日期与 _today_str 同源：当日缓存按 generated_at 日期判定，
        # 两处各取一次 now 会在跨午夜/时钟口径不一致时把当日版误判跨天重生成
        "generated_at": f"{_today_str()}T{datetime.now().strftime('%H:%M:%S')}",
        "cached": False,
        "cache_status": "generated",
        "board_fingerprint": fp,
        "board_updated_since_generation": False,
        "generation_count": generation_count,
        # None = 这一次真的用上了 AI；否则说明是哪一种没成（前端逐条有人话）
        "ai_unavailable_reason": ai_unavailable_reason,
        "cache_version": _CACHE_VERSION,
        **build_availability(snapshot_count, category, platform),
    })
    _write_cache(key, data)
    return data


_TREND_LOCKS: Dict[str, Any] = {}


async def generate_creation_trend(books, **kwargs) -> dict:
    """同范围同日并发只生成一次（防双击/多面板重复调模型烧额度）。"""
    latest = kwargs.get("data_as_of") or _today_str()
    key = _daily_cache_key(latest, kwargs.get("platform", ""), kwargs.get("rank_type", ""),
                           kwargs.get("gender", ""), kwargs.get("category", ""))
    lock = _TREND_LOCKS.setdefault(key, asyncio.Lock())

    async def _run():
        async with lock:
            return await _generate_creation_trend_impl(books, **kwargs)

    try:
        # 总预算 + 排队/收尾余量；仍超就明示超时可重试，不让前端无限转圈
        return await asyncio.wait_for(_run(), timeout=_trend_total_budget() + 60.0)
    except asyncio.TimeoutError:
        logger.warning("[CreationTrend] 生成总时限耗尽（key=%s），明示超时", key)
        return {
            "success": False,
            "message": "风向标生成超时，模型响应太慢，请稍后重试。",
            "source": "empty",
            **build_availability(len(books or []), kwargs.get("category", ""),
                                 kwargs.get("platform", ""), reason="upstream_failed"),
        }
