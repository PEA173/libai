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
    # 黄金一句(合同4.20)：楔子/序章开局、第一句过长无钩，只字面提示
    head = body[:40]
    if any(k in head for k in ("楔子", "序章", "引子")):
        issues.append(_issue("P2", "黄金一句-楔子序章(4.20)", "以楔子/序章/引子开局",
                             "删楔子序章，看点前置到第一句，背景信息跟着事件释放"))
    first_sentence = re.split(r"[。！？!?\n]", body, maxsplit=1)[0]
    if len(first_sentence) > 120 and not any(x in first_sentence for x in _HOOK_SIGNALS):
        issues.append(_issue("P2", "黄金一句(4.20)", f"第一句 {len(first_sentence)} 字且无钩子信号",
                             "第一句/前两句亮看点或危机，不先铺垫背景；卖点金手指不拖过第三章"))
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



# 三处续看点（合同4.23）：选题/脑洞阶段强制问清，机械查只判标注有无与是否答出具体内容
_RETENTION_POINTS = [
    ("开篇钩", ("开篇钩", "开篇续看点", "开篇续看")),
    ("中段追更点", ("中段追更点", "中段续看点", "中段续看")),
    ("结尾回收", ("结尾回收", "结局回收", "结尾续看点")),
]
_RETENTION_EMPTY = ("待定", "暂无", "未定", "以后再说", "精彩", "好看", "吸引人")

def retention_point_missing(text: str) -> list[str]:
    """返回未答出的续看点名：无标注、或标注后只有空话/过短都算没答出，不假过。"""
    t = text or ""
    missing = []
    for name, labels in _RETENTION_POINTS:
        answered = False
        for lab in labels:
            idx = t.find(lab)
            while idx >= 0:
                tail = t[idx + len(lab): idx + len(lab) + 80]
                tail = tail.split("\n")[0].strip(" ：:—-|·")
                # 去掉同行后续标注，避免拿下一项内容充数
                for other in ("开篇钩", "中段追更", "结尾回收", "结局回收"):
                    if other in tail:
                        tail = tail.split(other)[0].strip(" ：:—-|·；;")
                if len(tail) >= 6 and not any(w == tail or tail.startswith(w) for w in _RETENTION_EMPTY):
                    answered = True
                    break
                idx = t.find(lab, idx + len(lab))
            if answered:
                break
        if not answered:
            missing.append(name)
    return missing

_BRAINHOLE_MODULES = ["脑洞核心元素拆解", "适配赛道", "世界背景设定", "故事基础设定",
                      "主角完整设定", "主角核心目标", "开篇设计", "故事整体发展方向", "单元剧"]
_OUTDATED_OPENINGS = ["退婚流", "测天赋", "被踢出宗门", "被踢出队伍", "濒死获机缘", "废柴逆袭", "失忆开局", "失忆醒来"]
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
    # 八股+悬念线(合同4.14)：开篇设计须见悬念线字面信号，只查有无，语义按合同判
    if "开篇设计" in t and not any(k in t for k in ("悬念线", "悬念源")):
        issues.append(_issue("P2", "八股+悬念线(4.14)", "开篇设计未见悬念线/悬念源",
                             "金手指首秀加具体反常、与主角切身相关的悬念线，过悬念四问，第一章只抛不解"))
    # 题材先行四格+唯一平台分类(合同4.16)：适配赛道须见四格/分类字面信号，只查有无
    if "适配赛道" in t and not any(k in t for k in ("题材四格", "唯一平台分类", "平台分类")):
        issues.append(_issue("P2", "题材四格(4.16)", "适配赛道未见题材四格/唯一平台分类",
                             "写大纲前过四格：大方向剧情/感情、时代背景≤3收敛1、必选剧情设定+性向、按需时空/金手指/世界观，组合出唯一平台分类"))
    # 禁区分级(合同4.16)：提及禁区/灵异须见分级或改造手法字面信号
    if any(k in t for k in ("禁区", "灵异")) and not any(
            k in t for k in ("红线级", "可改造", "易扑", "规则怪谈", "改造手法")):
        issues.append(_issue("P2", "禁区分级(4.16)", "提及禁区/灵异但未见分级或改造手法",
                             "红线级默认不碰、可改造级写改造手法（如灵异改规则怪谈）、易扑级与审核禁区分开"))
    # 开篇三模板+五禁忌(合同4.17)：开篇设计须见三型之一与禁忌自查字面信号
    if "开篇设计" in t and not any(k in t for k in ("复仇升级", "关系张力", "环境压迫")):
        issues.append(_issue("P2", "开篇三模板(4.17)", "开篇设计未见复仇升级/关系张力/环境压迫选型",
                             "三章先选一型写明理由不混搭，三章内完成小结算/关系变化/换到第一份资源"))
    if "开篇设计" in t and "禁忌" not in t:
        issues.append(_issue("P2", "开篇五禁忌(4.17)", "开篇设计未见五禁忌自查",
                             "逐项查：设定倾倒/主角被动/报菜名介绍/误会硬拖/章末无钩子"))
    # 群像/反派(合同4.18)：提及群像须见四查信号，提及反派须见三模型/结构性困境信号
    if "群像" in t and not any(k in t for k in ("双面性", "独立主线", "功能分工")):
        issues.append(_issue("P2", "群像四查(4.18)", "提及群像但未见双面性/独立主线/功能分工",
                             "群像查双面性、独立主线、细节留白、功能分工与死亡节点"))
    if "反派" in t and not any(k in t for k in ("信念型", "创伤型", "利益型", "结构性困境")):
        issues.append(_issue("P2", "反派三模型(4.18)", "提及反派但未见信念/创伤/利益选型或结构性困境",
                             "反派选一型立住，强大来自结构性困境，留一处柔软不降智"))
    # 单元叙事/设定边界(合同4.19)：单元剧须见痛点步数结果信号，金手指须见代价/边界信号
    if "单元剧" in t and not any(k in t for k in ("痛点", "步数", "一集一问题", "核心问题")):
        issues.append(_issue("P2", "单元三件套(4.19)", "单元剧未见痛点+步数+结果/一集一问题",
                             "单元开局落具体痛点、解决步数、可见结果，一章只主攻一个核心问题"))
    if "金手指" in t and not any(k in t for k in ("代价", "边界", "不能", "失效", "克制")):
        issues.append(_issue("P2", "金手指边界(4.19)", "提及金手指但未见代价/边界",
                             "金手指四边界齐全：能做什么、不能做什么、成长条件、失效/被克制，设定代价须真支付"))
    if "差异化" in t and not any(k in t for k in ("抄骨", "学骨", "骨架", "换皮")):
        issues.append(_issue("P2", "抄骨不抄皮(4.19)", "差异化清单未见学骨换皮说明",
                             "对标只学骨架节拍情绪曲线，不抄桥段关系配置标志性设定，逐项标明学骨换皮"))
    # 245条全量补全(合同4.19)：场景六格/爽点多层/期待危机/反派长线/开篇麻烦
    if "单元剧" in t and not any(k in t for k in ("选择", "代价", "钩子")):
        issues.append(_issue("P2", "场景六格(4.19)", "单元剧未见目标-麻烦-选择-代价-后果-钩子",
                             "重要场景过六格，无选择或无代价判无力，后果落到具体人/资源/关系"))
    if "爽点" in t and not any(k in t for k in ("多层", "旧账", "身份", "地位", "余波", "压抑")):
        issues.append(_issue("P2", "爽点多层(4.19)", "提及爽点但未见多层结算/压抑余波",
                             "高潮一次解决多层（麻烦+旧账+身份地位+关系+资源），爽前压抑爽后余波"))
    if "开篇设计" in t and not any(k in t for k in ("麻烦", "危机", "期限", "倒计时", "期待")):
        issues.append(_issue("P2", "期待危机(4.19)", "开篇设计未见麻烦/危机/期限与期待安排",
                             "开篇先给麻烦目标卖点，读者明确在等什么、可能失去什么、期限代价是什么"))
    if "反派" in t and not any(k in t for k in ("长线", "阶段", "清算", "压迫", "动机")):
        issues.append(_issue("P2", "反派长线(4.19)", "提及反派但未见长线经营/阶段交锋",
                             "反派自洽动机持续压迫，阶段交锋抬高期待，最终清算才够爽"))
    # 黄金一句/代入/创新/关系反馈/赛道适配(合同4.20)：只查字面信号有无
    if "开篇设计" in t and not any(k in t for k in ("黄金一句", "第一句", "前两句")):
        issues.append(_issue("P2", "黄金一句(4.20)", "开篇设计未见黄金一句/第一句安排",
                             "第一句/前两句亮看点不铺垫，卖点金手指不拖过第三章，楔子序章开局判毒点"))
    if "开篇设计" in t and not any(k in t for k in ("代入感", "代入")):
        issues.append(_issue("P2", "代入感三要素(4.20)", "开篇设计未见代入感安排",
                             "开篇查人设/代入/期待三要素且代入优先，身份处境具体可代入"))
    if "差异化" in t and not any(k in t for k in ("人物", "剧情", "关系")):
        issues.append(_issue("P2", "创新在人物剧情(4.20)", "差异化未见人物/剧情/关系层创新",
                             "换设定名词不算创新，创新落到人物关系、切入角度与剧情走向"))
    if "爽点" in t and not any(k in t for k in ("关系反馈", "夸奖", "羡慕", "崇拜", "态度", "震惊", "反应")):
        issues.append(_issue("P2", "爽点关系反馈(4.20)", "提及爽点但未见关系反馈信号",
                             "爽在事后关系变化：夸奖/羡慕/崇拜/态度翻转/地位话语权变化，结算落到具体人的反应"))
    if "适配赛道" in t and not any(k in t for k in ("平台适配", "适配", "选站")):
        issues.append(_issue("P2", "赛道平台适配(4.20)", "适配赛道未见平台适配判断",
                             "先查赛道题材切入与平台是否适配，错位先给换站/换切入，不只劝努力"))
    miss_r = retention_point_missing(t)
    if miss_r:
        issues.append(_issue("P1", "三处续看点(4.23)", f"未答出：{'、'.join(miss_r)}",
                             "选题须逐项答清：开篇钩（读者为何点开读下去）/中段追更点（中段靠什么追更）/结尾回收（结尾回收什么承诺），每项写具体场面或承诺，答不出明示不假过"))
    unit_fields = [f for f in ("场景", "冲突", "行动", "结局") if f not in t]
    if "单元剧" in t and unit_fields:
        issues.append(_issue("P2", "单元五格(4.13)", f"单元剧缺字段：{'、'.join(unit_fields)}",
                             "单元剧至少1个：场景/冲突/行动/结局/对主线作用"))
    return issues


def plan_length(target_words: int, chapter_words: int = 3000,
                chapters_per_volume: int = 120) -> dict:
    """篇幅公式反推（太白金番对照补缺，线A）：目标总字数→总章数/卷数/
    每卷字数，数字自洽（线A实测模型给200~300万字+3卷+每卷100~150章，
    乘出来只有约122万，自相矛盾）。只做算术，不替作者定目标。"""
    tw = max(0, int(target_words or 0))
    cw = max(500, int(chapter_words or 3000))
    cpv = max(10, int(chapters_per_volume or 120))
    chapters = -(-tw // cw) if tw else 0
    volumes = -(-chapters // cpv) if chapters else 0
    return {"target_words": tw, "chapter_words": cw, "total_chapters": chapters,
            "chapters_per_volume": cpv, "volumes": volumes,
            "words_per_volume": cw * cpv,
            "check": chapters * cw >= tw}


def check_length_plan(target_words: int, volumes: int, chapters_per_volume: int,
                      chapter_words: int = 3000) -> list[dict]:
    """核对作者/模型给的篇幅三数是否自洽，偏差>20%报P1。"""
    if not target_words or not volumes or not chapters_per_volume:
        return [_issue("P2", "篇幅公式", "目标字数/卷数/每卷章数缺项",
                       "先定目标总字数，再反推卷数与章数（plan_length）")]
    implied = volumes * chapters_per_volume * max(500, chapter_words)
    if abs(implied - target_words) / target_words > 0.2:
        return [_issue("P1", "篇幅公式自洽",
                       f"{volumes}卷×{chapters_per_volume}章×{chapter_words}字≈{implied}字，"
                       f"与目标{target_words}字偏差超20%",
                       "按 plan_length 反推：总章数=目标字数/章字数，卷数=总章数/每卷章数")]
    return []


_OUTLINE_FIELDS = ("目标", "冲突", "爽点", "章末钩")
_CHAPTER_HEAD_RE = re.compile(r"(?m)^\s*(?:#{1,4}\s*)?(?:\*\*)?第\s*(\d+)\s*章(?:\*\*)?")


def _chapter_blocks(text: str) -> list[tuple[int, str]]:
    """逐章切块：只认行首章题（**第 1 章**/第1章），正文里提及的
    「第3章兑现」不算新章；同章号多块取最长（章纲块胜过提及句）。"""
    t = text or ""
    heads = list(_CHAPTER_HEAD_RE.finditer(t))
    best: dict[int, str] = {}
    order: list[int] = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(t)
        num, block = int(m.group(1)), t[m.start():end]
        if num not in best:
            order.append(num)
            best[num] = block
        elif len(block) > len(best[num]):
            best[num] = block
    return [(n, best[n]) for n in order]


def check_chapter_outline_fields(text: str) -> list[dict]:
    """章纲字段化自检（太白金番对照补缺）：逐章查目标/冲突/爽点兑现/
    章末钩四字段，缺字段的章逐章报，不以全篇含关键词冒充逐章齐全。
    爽点字段另查承诺-兑现账（见 check_payoff_ledger）：只有围观变色/
    算清/倒计时这类弱兑现、又没明示延期期限的，逐章报 P1。"""
    chapters = _chapter_blocks(text or "")
    if not chapters:
        return [_issue("P2", "章纲字段化", "未识别到逐章章纲",
                       "每章一行：目标/冲突/爽点兑现/章末钩")]
    issues = []
    for num, b in chapters:
        missing = [f for f in _OUTLINE_FIELDS
                   if f not in b and not (f == "章末钩" and "钩子" in b)]
        if missing:
            issues.append(_issue("P1", "章纲字段化",
                                 f"第{num}章缺字段：{'、'.join(missing)}",
                                 "补齐目标/冲突/爽点兑现/章末钩四字段再生成正文"))
    # 承诺-兑现账：爽点字段弱兑现且无延期期限逐章报（字段齐全不等于兑现）
    issues += check_payoff_ledger(text)
    return issues


def check_batch_generation_gate(chapter_count: int, approved: bool = False) -> list[dict]:
    """小批量生成前审批（太白金番对照补缺）：单批>5章须作者审批，
    防连写跑偏整批返工。approved=作者已确认本批章纲。"""
    n = int(chapter_count or 0)
    if n > 5 and not approved:
        return [_issue("P1", "小批量生成审批", f"本批 {n} 章超过5章且未审批",
                       "拆成≤5章一批，先批章纲再生成；或作者明确批准整批")]
    return []


def check_publish_gate(chapters: list[dict]) -> list[dict]:
    """目录状态发布门禁（太白金番对照补缺）：发布前查空章/字数过短/
    章号不连续。chapters=[{number, word_count}]，只查结构不查语义。"""
    issues = []
    nums = []
    for c in chapters or []:
        n = int(c.get("number") or 0)
        nums.append(n)
        wc = int(c.get("word_count") or 0)
        if wc <= 0:
            issues.append(_issue("P0", "发布门禁-空章", f"第{n}章0字", "补正文或移出发布目录"))
        elif wc < 800:
            issues.append(_issue("P1", "发布门禁-短章", f"第{n}章仅{wc}字",
                                 "确认是刻意短章还是未写完"))
    if nums and nums != list(range(min(nums), max(nums) + 1)):
        issues.append(_issue("P1", "发布门禁-章号连续", f"章号 {nums} 不连续",
                             "补缺章或重排目录后再发布"))
    return issues


# ---- 承诺-兑现账（线C：爽点兑现是长篇熔炼最大短板）----
# 合同口径：EC-08 爽点落在主角身上、期待要加期限与兑现；4.5 只吊不给
# P1、爽点四拍压抑蓄势→反转释放→围观确认→新期待；4.9 精准打脸须由
# 主角主动操作触发、围观反应分层；4.14 每章推进悬念一小步同时兑现
# 一个小爽点。机械层只查：爽点字段是否只有弱兑现、承诺是否在章内
# 落地或明示延期（带期限）、压力是否免费化解、兑现是否落在主角身上。
# 语义强弱（打脸够不够疼）不假装程序化，留合同清单由模型判。

# 弱兑现信号：只有情绪/认知变化或准备动作，没有结算（资源/地位/名声
# 迁移、对手付出代价）。单独出现且无结算信号 = 本章没兑现。
_WEAK_PAYOFF_SIGNALS = ("围观", "变色", "愣住", "愣了", "倒吸", "震惊", "算清",
                        "研究", "倒计时", "亮起", "期待", "意识到", "察觉",
                        "脸色变", "咽了回去", "没说话", "沉默")
# 结算信号：对手付出代价 / 主角拿到回报 / 格局改变（单元五格的结算）。
_SETTLEMENT_SIGNALS = ("赔偿", "赔付", "交出", "认输", "认错", "道歉", "下跪",
                       "被抓", "被捕", "拉走", "带走", "夺回", "拿回", "到手",
                       "晋升", "突破", "升级", "获胜", "打赢", "击退", "反杀",
                       "清算", "打脸", "社死", "身败名裂", "滚出", "退位",
                       "让位", "归还", "奖励", "奖金", "升职",
                       "翻盘", "逆转", "揭穿", "实价", "偿还", "赔钱", "拉回",
                       "跃升", "话语权", "认怂", "低头", "服软", "求饶")
# 明示延期：必须带期限（第N章/三天后/到期/午时等时间锁），只说"以后"
# 不算（合同4.5：期待要有时间锁，只吊不给 P1）。
_DEFER_RE = re.compile(
    r"(延期|延后|推迟|留到|等到|到期|倒计时)[^。\n]{0,24}?"
    r"(第\s*\d+\s*章|\d+\s*(?:天|日|章|小时)后|三天后|午时|明日|明天|今晚|期限)"
    r"|(第\s*\d+\s*章|\d+\s*(?:天|日|章)后|三天后)[^。\n]{0,16}?(兑现|结算|清算|到期)"
)
# 压力免费化解：对手无因退让/放过，没有主角操作与代价交换的因果。
_FREE_RESOLVE_RES = [
    re.compile(r"(突然|莫名|无缘无故|不知为何|鬼使神差)[^。\n]{0,24}?"
               r"(退后|退让|收手|放过|算了|道歉|离开|转身走|不再追究|放他一马)"),
    re.compile(r"(算了|放他一马|放你一马|不再追究|就此作罢|既往不咎)"
               r"[^。\n]{0,20}?(转身|离开|走了|收手|放人)"),
    re.compile(r"(对手|反派|强者|豪门|敌人)[^。\n]{0,16}?"
               r"(突然|莫名|无故)[^。\n]{0,16}?(忌惮|退缩|不敢|放过)"),
]
# 兑现不在场：结算发生时主角明确不在现场（线A第3章实测形态）。
_ABSENT_RE = re.compile(r"(没去现场|不在场|不在现场|没到场|未到场|坐在[^。\n]{0,8}?(后屋|家里|屋里)[^。\n]{0,12}?等)")


def _payoff_field(block: str) -> str:
    """抽章纲块的爽点字段（爽点兑现：…到下一字段/句号后字段为止）。"""
    m = re.search(r"爽点(?:兑现)?\s*[：:]\s*(.+?)(?=(?:目标|冲突|章末钩|钩子)\s*[：:]|$)",
                  block, re.S)
    return m.group(1).strip() if m else ""


def _has_settlement(text: str) -> bool:
    return any(s in (text or "") for s in _SETTLEMENT_SIGNALS)


def _is_weak_payoff(field: str) -> bool:
    """爽点字段只有弱兑现信号、无结算信号 = 没兑现（围观变色不算爽点）。"""
    f = field or ""
    return bool(f) and not _has_settlement(f) and any(
        s in f for s in _WEAK_PAYOFF_SIGNALS)


def _bigrams_zh(s: str) -> set:
    s = re.sub(r"[\s，。；：、！？“”‘’「」『』（）()《》…—·,.!?;:\\'\"]", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def check_payoff_ledger(outline_text: str = "", chapters=None,
                        protagonist: str = "") -> list[dict]:
    """承诺-兑现账：章纲承诺的爽点须章内兑现或明示延期（带期限）。

    outline_text：逐章章纲（第N章…爽点兑现：…）。chapters：正文章节
    [{number, text}] 或纯文本列表，与章纲同章号对账；无章纲时只查
    正文的压力免费化解/兑现不在场。protagonist：主角名，查爽点是否
    落在主角身上（EC-08）。全部 P1（只吊不给/爽点不在主角身上），
    接现有门禁作降级/续轮依据，不另起一套。"""
    issues: list[dict] = []
    promises: dict[int, str] = {}
    for num, b in _chapter_blocks(outline_text or ""):
        field = _payoff_field(b)
        if field:
            promises[num] = field
            if _is_weak_payoff(field):
                # 大兑现可明示延期（时间锁），但每章仍须一个小爽点
                # （合同4.14）；延期只免"只吊不给"，不免本章弱兑现。
                deferred = bool(_DEFER_RE.search(b))
                issues.append(_issue(
                    "P1", "承诺-兑现账·弱兑现(EC-08/4.5)",
                    f"第{num}章爽点只有「{field[:40]}」，无结算（对手代价/主角回报）"
                    + ("，大兑现已明示延期但本章无小兑现" if deferred
                       else "且未明示延期期限"),
                    "本章给一个小兑现（主角主动触发、围观分层确认）；大兑现延期须明示到第几章/何时到期（时间锁）"))
    for idx, ch in enumerate(chapters or [], 1):
        if isinstance(ch, dict):
            num = int(ch.get("number") or idx)
            text = str(ch.get("text") or ch.get("content") or "")
        else:
            num, text = idx, str(ch or "")
        if not text.strip():
            continue
        for rx in _FREE_RESOLVE_RES:
            m = rx.search(text)
            if m:
                issues.append(_issue(
                    "P1", "承诺-兑现账·压力免费化解(4.5/4.9)",
                    f"第{num}章压力无因化解：「{m.group(0)[:40]}」",
                    "退让须由主角主动操作/底牌/代价交换触发并写明因果，不许对手突然忌惮收手"))
                break
        if protagonist and _has_settlement(text) and (
                _ABSENT_RE.search(text) or protagonist not in text):
            issues.append(_issue(
                "P1", "承诺-兑现账·爽点不在主角身上(EC-08)",
                f"第{num}章有结算但主角「{protagonist}」不在场/未出现",
                "兑现帧主角须在场并由其主动操作触发，围观反应分层（对手/同伴/旁观者至少两类）"))
        promise = promises.get(num, "")
        if promise and not _is_weak_payoff(promise):
            grams = _bigrams_zh(promise)
            covered = len(grams & _bigrams_zh(text)) / len(grams) if grams else 1.0
            if covered < 0.15 and not _DEFER_RE.search(text):
                issues.append(_issue(
                    "P1", "承诺-兑现账·章内未兑现(EC-08/4.14)",
                    f"第{num}章章纲承诺「{promise[:40]}」在正文无落地且未明示延期",
                    "章内兑现承诺的爽点，或在正文/章末钩明示延期期限（第几章/何时到期）"))
    return issues
