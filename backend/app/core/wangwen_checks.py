"""番茄作家课堂接入检查（合同 v2 §4.10 的 17 条中可机械判定的部分）。

只做字面/结构判定，不假装语义判断：每条 issue 带 rule/evidence/fix，
level 为 P0/P1/P2 提醒强度。语义类（爽点四拍强弱、人物四坑等）留在
合同清单由模型按提示词判，本模块不冒充。
"""
from __future__ import annotations

import re

# 验证期节点（番茄课堂口径，可能随平台调整）
VERIFY_APPLY_WORDS = 80_000
VERIFY_AUTO_WORDS = 150_000
VERIFY_DAILY_WORDS = 4_000


def _issue(level, rule, evidence, fix):
    return {"level": level, "rule": rule, "evidence": evidence, "fix": fix}


def check_packaging(title: str, intro: str, tags: list[str], genre: str = "") -> list[dict]:
    """检查项 3/4/15：包装组合、标签匹配、多书名候选可比性（机械层）。"""
    issues = []
    t, i = (title or "").strip(), (intro or "").strip()
    if t and len(t) > 15:
        issues.append(_issue("P1", "书名≤15字优先(F)", f"书名 {len(t)} 字", "缩到 15 字内，保留题材词+身份词+核心梗"))
    if t and i and not any(ch in i for ch in t if len(ch) > 0 and ch not in "：:，,、 "):
        issues.append(_issue("P1", "包装组合-元素呼应(F)", "书名字符与简介零重合", "简介第一句呼应书名卖点，元素呼应/情绪同频/信息互补"))
    clean_tags = [x.strip() for x in (tags or []) if x and x.strip()]
    if not clean_tags:
        issues.append(_issue("P1", "标签精准分发(F)", "无标签", "选与正文强相关的主标签+副标签，标签决定推荐人群"))
    elif genre and not any(genre[:2] in x or x[:2] in genre for x in clean_tags):
        issues.append(_issue("P2", "标签与内容匹配(F)", f"题材「{genre}」与标签 {clean_tags} 无字面关联", "人工核标签是否蹭热错位，蹭热反噬读完"))
    if len(clean_tags) > 8:
        issues.append(_issue("P2", "标签精准分发(F)", f"标签 {len(clean_tags)} 个", "收敛到主副标签，过多稀释分发"))
    return issues


def check_cover(title: str, author: str, has_cover: bool, is_template: bool = False,
                title_on_cover: bool | None = None) -> list[dict]:
    """检查项 3：封面方法论机械层（层级/缩略图需人工或视觉模型，此处只查可判定项）。"""
    issues = []
    if not has_cover:
        issues.append(_issue("P1", "封面非模板(F)", "无封面", "做非模板封面：书名最大、品类符号第二、笔名最小可辨"))
        return issues
    if is_template:
        issues.append(_issue("P1", "封面非模板(F)", "模板/系统自带封面", "换非模板封面，验证期明确要求非模板（含书名笔名、无遮挡）"))
    if title_on_cover is False:
        issues.append(_issue("P1", "封面层级(F)", "封面无书名文字", "书名须为封面最大信息层，缩略图下可读"))
    if not (author or "").strip():
        issues.append(_issue("P2", "封面层级(F)", "无笔名", "笔名最小但可辨，验证期封面须含书名笔名"))
    return issues


_HOOK_SIGNALS = ["？", "?", "忽然", "突然", "竟然", "没想到", "就在这时", "下一刻", "猛地", "愣住", "倒吸"]
_SETTING_SIGNALS = ["大陆", "境界", "修炼体系", "分为", "等级", "宗门", "世界", "历史", "传说"]


def check_opening(text: str) -> list[dict]:
    """检查项 5/6/7：第一页页末钩、开篇三病、信息两极（字面信号层）。"""
    issues = []
    body = (text or "").strip()
    if not body:
        return [_issue("P1", "开篇检查(F)", "无开篇文本", "提供第一章文本再查（正文不自动进模型，须显式引用）")]
    first_page = body[:600]
    if not any(s in first_page[-200:] for s in _HOOK_SIGNALS):
        issues.append(_issue("P2", "第一页页末钩(F)", "第一页末段无悬念/转折字面信号",
                             "页末停在选择或揭晓前一刻；信号词只是机械提示，强弱需人工/AI 判"))
    setting_hits = sum(first_page.count(s) for s in _SETTING_SIGNALS)
    if setting_hits >= 4 and not any(s in first_page for s in _HOOK_SIGNALS):
        issues.append(_issue("P1", "开篇三病-设定倾倒(F)", f"第一页设定词命中 {setting_hits} 次且无钩子信号",
                             "删环境铺陈，冲突前置，第一页见冲突非背景介绍"))
    names = set(re.findall(r"[“\"]([^”\"]{1,6})[”\"]", first_page))
    if len(names) > 6:
        issues.append(_issue("P2", "期待感禁忌-人物过多(F)", f"第一页对话称呼 {len(names)} 种",
                             "同时出场人物收敛到 ≤2 为宜，其余延后登场"))
    return issues


def verification_milestone(word_count: int, platform: str = "fanqie") -> dict | None:
    """检查项 14：验证期节点提醒（仅番茄，课堂口径）。"""
    if platform != "fanqie" or word_count is None:
        return None
    base = {
        "word_count": word_count,
        "gap_to_apply": max(0, VERIFY_APPLY_WORDS - word_count),
        "gap_to_auto": max(0, VERIFY_AUTO_WORDS - word_count),
    }
    if word_count >= VERIFY_AUTO_WORDS:
        return {**base, "stage": "auto", "message": "已达 15 万字：按课堂口径自动进入推荐验证期（可能随平台调整）",
                "next_words": None}
    if word_count >= VERIFY_APPLY_WORDS:
        return {**base, "stage": "apply", "message": "已达 8 万字：可申请推荐验证期（连 3 日日更≥4000、非模板封面，课堂口径）",
                "next_words": VERIFY_AUTO_WORDS}
    return {**base, "stage": "before", "message": f"距 8 万字验证期申请节点还差 {VERIFY_APPLY_WORDS - word_count} 字（课堂口径）",
            "next_words": VERIFY_APPLY_WORDS}


_COMPLIANCE_HITS = {
    "自己抄自己": "旧作大段复用须核平台规则与合同约定",
    "照搬": "核是否搬运他人/课堂原文，独创表达与公有知识分开",
}


def check_compliance(text: str) -> list[dict]:
    """检查项 17：合规三查的机械提示（只提示自查，不下侵权结论）。"""
    issues = []
    for kw, fix in _COMPLIANCE_HITS.items():
        if kw in (text or ""):
            issues.append(_issue("P2", "合规三查(F)", f"文本含「{kw}」", fix))
    return issues


# ---- 平台动态（作家专区其他板块，2026-12-19 核实，F 级，限时活动标有效期）----
from datetime import date as _date

# 限时活动：过期后只提示复核，绝不当永久规则引用
PLATFORM_ACTIVITIES = [
    {"name": "万象新章计划第二期", "valid_from": "2026-12-16", "valid_to": "2026-12-31",
     "note": "基于官方题材库短漫剧做长篇二次创作，改编权利受平台协议约束",
     "url": "https://fanqienovel.com/writer/zone/article/7714307487918211096"},
    {"name": "妙笔生花，佳作有约征文", "valid_from": "2026-12-09", "valid_to": "2027-01-31",
     "note": "优质作品征文，单书最高25万元（活动页口径）",
     "url": "https://fanqienovel.com/writer/zone/article/7713927520076169241"},
    {"name": "千字万金第五期（短故事）", "valid_from": "2026-11-30", "valid_to": "2027-01-31",
     "note": "短故事五百万激励计划，投稿至2027-01-31",
     "url": "https://fanqienovel.com/writer/zone"},
    {"name": "佳作续签（限时替代完本续签）", "valid_from": "2026-11-05", "valid_to": "2026-12-31",
     "note": "完本续签2026-11-04停发，本活动为限时替代，过期须复核",
     "url": "https://fanqienovel.com/writer/zone"},
]

RATING_UPGRADE_DATE = "2026-12-18"  # 作品评分数据升级公告日，跨此点评分不可直接比较


def check_platform_dynamics(today: str | None = None, platform: str = "fanqie") -> list[dict]:
    """活动截止提醒：临近14天提醒赶节点，已过期提示复核是否续期。"""
    if platform != "fanqie":
        return []
    cur = _date.fromisoformat(today) if today else _date.today()
    issues = []
    for act in PLATFORM_ACTIVITIES:
        end = _date.fromisoformat(act["valid_to"])
        days = (end - cur).days
        if days < 0:
            issues.append(_issue("P2", "平台活动已过期须复核(F)",
                                 f"「{act['name']}」已于 {act['valid_to']} 截止",
                                 f"引用前到作家专区复核是否续期，不得按旧活动承诺；{act['url']}"))
        elif days <= 14:
            issues.append(_issue("P2", "平台活动临近截止(F)",
                                 f"「{act['name']}」{act['valid_to']} 截止，还剩 {days} 天",
                                 f"{act['note']}；要参加先核资格与标签要求，{act['url']}"))
    return issues


def check_complete_signing(author_level: int | None, word_count: int | None,
                           mode: str = "", min_words: int = 300_000) -> list[dict]:
    """完本签约模式（2026-10-12起）：Lv.0/1新作只能完本；完本达15万/30万字申签、3次机会、签约后锁定。"""
    issues = []
    if author_level is not None and author_level <= 1 and mode == "serial":
        issues.append(_issue("P1", "完本签约模式(F)", f"Lv.{author_level} 新作选了连载签约",
                             "2026-10-12起 Lv.0/1 新作只能走完本签约，Lv.2及以上才可选连载"))
    if mode == "complete" and word_count is not None and word_count < 150_000:
        issues.append(_issue("P1", "完本签约字数门槛(F)", f"完本稿 {word_count} 字",
                             "完本申签须完结且达15万/30万字（按主分类），未达先补完再申"))
    if mode == "complete":
        issues.append(_issue("P2", "完本签约申报纪律(F)", "完本模式整书审核",
                             "每书3次申请机会、签约后内容锁定、签约后由平台逐章发布；申签前全书自查"))
    return issues


def check_rating_comparison(before: str, after: str) -> list[dict]:
    """评分口径：跨2026-12-18评分数据升级点的涨跌不可直接归因内容。"""
    if before < RATING_UPGRADE_DATE <= after:
        return [_issue("P2", "评分口径升级(F)",
                       f"比较区间 {before}→{after} 跨 {RATING_UPGRADE_DATE} 评分数据升级",
                       "先分清口径变化与内容变化，再决定是否改稿，不拿跨口径涨跌下结论")]
    return []


_SAFETY_HITS = {
    "未成年恋爱": "安全指南禁止危害未成年人身心健康，涉未成年感情线须改年龄/删线",
    "真实名人": "现实名人原名原经历进反派/剧情有下架风险，改类型化虚构",
    "历史虚无": "安全指南禁止历史虚无主义与贬损英雄烈士，核历史表述",
}


def check_safety_content(text: str) -> list[dict]:
    """内容创作安全指南（2026-12-08）八类禁止的机械提示，只提示自查不下结论。"""
    issues = []
    for kw, fix in _SAFETY_HITS.items():
        if kw in (text or ""):
            issues.append(_issue("P2", "内容安全指南(F)", f"文本含「{kw}」", fix))
    return issues


# ---- 民间资料增补（夸克网盘84文档提炼，合同 v2.2 §4.12，C 级）----
# 民间经验非官方口径：只做结构/字面判定，语义强弱留合同清单由模型判。

_UNIT_FIVE = {
    "pressure": "压力来源", "info_gap": "信息差", "public_verify": "公开验证场",
    "settlement": "结算（资源/地位/名声迁移）", "next_stage": "下一舞台（成功触发的下一轮麻烦）",
}


def check_unit_five(unit: dict) -> list[dict]:
    """单元五格：压力/信息差/公开验证/结算/下一舞台，缺一格预警注水(C)。"""
    unit = unit or {}
    missing = [label for key, label in _UNIT_FIVE.items() if not str(unit.get(key) or "").strip()]
    if not missing:
        return []
    return [_issue("P1", "单元五格(C)", f"缺：{'、'.join(missing)}",
                   "补齐五格再写：收获须被围观见证才算结算，成功须触发下一轮麻烦")]


_FORMULA_CARD_FIELDS = {
    "trigger": "触发", "role_slots": "角色槽位", "beats": "节拍",
    "emotion_curve": "情绪曲线", "variables": "可替换变量", "variants": "变体",
    "linkage": "前后衔接", "start_state": "开始状态", "end_state": "结束状态",
}


def check_formula_card(card: dict) -> list[dict]:
    """拆书公式卡强制格式：九字段缺一按未交付计(C)。"""
    card = card or {}
    missing = [label for key, label in _FORMULA_CARD_FIELDS.items()
               if not (str(card.get(key) or "").strip() if not isinstance(card.get(key), (list, dict))
                       else card.get(key))]
    if not missing:
        return []
    return [_issue("P1", "拆书公式卡(C)", f"缺字段：{'、'.join(missing)}",
                   "按公式卡格式补齐：变量/变体/衔接与开始/结束状态是可拼接的前提")]


def check_dna_gate(hits: int, core_hit: bool, candidates: int = 0, target: int = 0,
                   head_book: bool = False) -> list[dict]:
    """对标 DNA 闸门：命中≥2且含核心维（物件本质/情绪基调）才适配，先淘汰再评分(C)。"""
    issues = []
    if hits < 2 or not core_hit:
        issues.append(_issue("P1", "对标DNA闸门(C)",
                             f"DNA命中{hits}维、核心维{'命中' if core_hit else '未命中'}",
                             "未过闸门不进评分：换对标书或先淘汰，不许凑数硬评"))
    if target and candidates < target:
        issues.append(_issue("P2", "对标供给不足(C)", f"对标{candidates}/{target}本",
                             "凑不满明示供给不足，不填数、不编在读"))
    if head_book:
        issues.append(_issue("P2", "书源可复制性(C)", "头部书成绩含推流与粉丝存量",
                             "引用其成绩须标注不可直接复制，新书榜/中腰部优先"))
    return issues


def _median(values: list[float]) -> float | None:
    vals = sorted(values)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def ranking_metrics(books: list[dict]) -> dict:
    """扫榜去偏指标(C)：日均在读/千字效率/标签产出倍数，全用中位数。

    books 每项可含 reading(在读)/days(连载天数)/words(字数)/tag。
    防编造：缺字段的书不进该指标样本并报样本数；算不了的指标不写（值为None）。
    """
    books = [b for b in (books or []) if isinstance(b, dict)]
    daily = [b["reading"] / b["days"] for b in books
             if isinstance(b.get("reading"), (int, float)) and isinstance(b.get("days"), (int, float)) and b["days"] > 0]
    per_k = [b["reading"] / (b["words"] / 1000) for b in books
             if isinstance(b.get("reading"), (int, float)) and isinstance(b.get("words"), (int, float)) and b["words"] > 0]
    all_reading = [b["reading"] for b in books if isinstance(b.get("reading"), (int, float))]
    overall = _median(all_reading)
    tag_median: dict[str, float] = {}
    for b in books:
        tag = str(b.get("tag") or "").strip()
        if tag and isinstance(b.get("reading"), (int, float)):
            tag_median.setdefault(tag, []).append(b["reading"])  # type: ignore[arg-type]
    tag_multiple = {}
    if overall:
        for tag, vals in tag_median.items():
            med = _median(vals)  # type: ignore[arg-type]
            if med is not None:
                tag_multiple[tag] = round(med / overall, 3)
    return {
        "daily_reading_median": _median(daily), "daily_sample": len(daily),
        "per_k_words_median": _median(per_k), "per_k_sample": len(per_k),
        "tag_output_multiple": tag_multiple,
        "note": "民间资料去偏指标(C)：中位数聚合，缺字段不进样本，单次快照不冒充趋势",
    }


def check_climax_duration(days: float, kind: str = "big") -> list[dict]:
    """高潮时长约束(C，二手参考非硬指标)：大高潮7-10天、小高潮约3天故事时长。"""
    if kind == "big" and not (7 <= days <= 10):
        return [_issue("P2", "高潮时长(C)", f"大高潮{days}天故事时长",
                       "参考7-10天：太短兑现不足、太长拖沓，舞台扩大须配时长约束")]
    if kind == "small" and days > 4:
        return [_issue("P2", "高潮时长(C)", f"小高潮{days}天故事时长",
                       "参考约3天，高潮后1-2章日常过渡")]
    return []


_CONFLICT_SIGNALS = ["冲突", "矛盾", "争", "抢", "欠", "秘密", "误会", "危机", "威胁", "选择", "代价", "消息"]


def check_daily_conflict(scenes: list[dict]) -> list[dict]:
    """日常须有冲突(C)：连续两章日常无冲突信号预警。scenes 每项含 text 或 has_conflict。"""
    issues, run = [], 0
    for idx, scene in enumerate(scenes or [], 1):
        has = scene.get("has_conflict")
        if has is None:
            has = any(s in str(scene.get("text") or "") for s in _CONFLICT_SIGNALS)
        run = 0 if has else run + 1
        if run >= 2:
            issues.append(_issue("P2", "日常冲突(C)", f"第{idx-1}-{idx}章连续日常无冲突信号",
                                 "日常段须有信息/关系/资源至少一项在动，纯日常并入相邻章"))
            run = 0
    return issues


COVER_TYPE_TEMPLATES = {
    "male": "男频热血字效：巨字书名+印章小字+留白+撞色，一个主字效方向",
    "female": "女频甜宠字效：柔字效+明亮底+留白，一个主字效方向",
}
_TYPE_STYLE_WORDS = ["巨字", "印章", "描边", "渐变", "烫金", "浮雕", "书法", "卡通", "霓虹", "水墨", "金属", "发光", "阴影", "立体"]


def check_cover_typography(prompt: str, title: str = "") -> list[dict]:
    """封面字效层(C)：字效词去堆叠、巨字中文逐字验字提示。不替代7平台规格。"""
    issues = []
    hits = [w for w in _TYPE_STYLE_WORDS if w in (prompt or "")]
    if len(hits) > 3:
        issues.append(_issue("P2", "封面字效去堆词(C)", f"字效词{len(hits)}个：{'、'.join(hits)}",
                             "一张封面只留一个主字效方向，删堆叠词"))
    if title:
        issues.append(_issue("P2", "封面逐字验字(C)", f"书名「{title}」{len(title)}字",
                             "生成后逐字核对每个字，错字/缺笔直接重做，不带错字导出"))
    return issues


_EXCLUDED_HITS = {
    "逻辑无所谓": "男频爽文立场与代入/逻辑认同冲突，按题材打折，不推广悬疑/女频/短篇",
    "先爽后好": "同上：爽点须有归因与代价，不许逻辑让位",
    "女配双标": "与女频主体性冲突，不接入",
    "词库当趋势": "词库无频次无数据只能当原料，不可多份互引充证据",
}


def check_excluded_content(text: str) -> list[dict]:
    """不接入清单字面提示(C)：冲突立场/词库当趋势，只提示自查不下结论。IP借用与合规走4.10/4.11。"""
    return [_issue("P2", "民间资料不接入(C)", f"文本含「{kw}」", fix)
            for kw, fix in _EXCLUDED_HITS.items() if kw in (text or "")]


_BRAINHOLE_MODULES = ["脑洞核心元素拆解", "适配赛道", "世界背景设定", "故事基础设定",
                      "主角完整设定", "主角核心目标", "开篇设计", "故事整体发展方向", "单元剧"]
_OUTDATED_OPENINGS = ["退婚流", "测天赋", "被踢出宗门", "被踢出队伍", "濒死获机缘", "废柴逆袭"]
_PROTAGONIST_FIELDS = ["姓名", "身份", "年龄", "性格", "核心动机", "行动动力", "缺陷"]


def check_brainhole_framework(text: str) -> list[dict]:
    """脑洞九模块机械检查(合同4.13)：模块齐全且按序/过时套路改造同段/
    主角字段/差异化清单/风险排雷/单元五格。只字面判定，语义质量由模型按合同判。"""
    import re as _re
    t = text or ""
    issues = []
    missing = [m for m in _BRAINHOLE_MODULES if m not in t]
    if missing:
        issues.append(_issue("P1", "脑洞九模块(4.13)", f"缺模块：{'、'.join(missing)}",
                             "按固定九模块顺序补齐，不得缺失"))
    else:
        positions = [t.index(m) for m in _BRAINHOLE_MODULES]
        if positions != sorted(positions):
            issues.append(_issue("P1", "脑洞九模块顺序(4.13)", "九模块未按固定顺序出现",
                                 "按拆解→赛道→世界→基础设定→主角→目标→开篇→方向→单元剧顺序输出"))
    for kw in _OUTDATED_OPENINGS:
        for m in _re.finditer(_re.escape(kw), t):
            window = t[max(0, m.start() - 80):m.end() + 160]
            if "改造" not in window:
                issues.append(_issue("P2", "过时开篇套路(4.13)", f"含「{kw}」且同段未见改造说明",
                                     "老套路须改造出新机制与新情绪并在同段写明改造点，原样照搬不合格"))
                break
    miss_p = [f for f in _PROTAGONIST_FIELDS if f not in t]
    if miss_p:
        issues.append(_issue("P2", "主角设定字段(4.13)", f"缺：{'、'.join(miss_p)}",
                             "主角须含姓名/身份/年龄/性格/核心动机/行动动力/缺陷，并说明代入感"))
    if "差异化" not in t:
        issues.append(_issue("P1", "差异化清单(4.13)", "未见差异化清单",
                             "与对标在世界观/身份关系/核心机制/关键桥段多项不同，逐项列明"))
    if not any(k in t for k in ("风险", "排雷")):
        issues.append(_issue("P1", "风险与排雷(4.13)", "未见风险/排雷段",
                             "末尾附差异化清单+风险与排雷至少2条"))
    unit_fields = [f for f in ("场景", "冲突", "行动", "结局") if f not in t]
    if "单元剧" in t and unit_fields:
        issues.append(_issue("P2", "单元五格(4.13)", f"单元剧缺字段：{'、'.join(unit_fields)}",
                             "单元剧至少1个：场景/冲突/行动/结局/对主线作用"))
    return issues
