# -*- coding: utf-8 -*-
"""孵化频道守卫（2026-12-20 B线女频无CP真跑不及格修复）。

三件事，全部纯函数、0 token：
1. 无CP定位识别：锚点/蓝图里出现「无CP/不谈恋爱/独美」等即判定，不靠模型自觉。
2. CP向榜单证据过滤：无CP发散时，榜单证据里强CP信号的书（夫君/强娶/娇养/
   追妻/甜宠/1v1…）必须剔除并明示剔了几本——此前自动注入 12 本多为 CP 言情，
   把无CP自由发散污染成同模板。剔除只看书名/标签/分类的强信号，
   「不嫁/拒婚/无CP/大女主」是无CP正信号，命中即保留（防误杀）。
3. 书名提示词分频道：基线 STAGE_PROMPTS["title"] 是番茄男频八股配额
   （战神/赘婿/神豪/杀疯了/碾压全场）。女频/女频无CP/短篇必须有自己的口径
   覆盖段，压在基线之后、明说「与上文冲突时以本段为准」，否则模型照男频
   八股给古言无CP起名（B线实测多条男频八股味、无古言场景身份）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_NO_CP_PATTERNS = (
    "无cp", "nocp", "不谈恋爱", "无感情线", "无恋爱",
    "不嫁人", "拒绝恋爱", "独美", "无男主",
)


def _flatten_text(values: Iterable[Any]) -> str:
    parts: List[str] = []
    for v in values:
        if v is None:
            continue
        if isinstance(v, (list, tuple, set)):
            parts.extend(str(x) for x in v if x is not None)
        elif isinstance(v, dict):
            parts.extend(str(x) for x in v.values() if x is not None)
        else:
            parts.append(str(v))
    return " ".join(parts)


def is_no_cp_positioning(*value_groups: Any) -> bool:
    """锚点/蓝图/必含要素任一处明说无CP即判定（大小写/空格不敏感）。"""
    compact = re.sub(r"\s+", "", _flatten_text(value_groups).lower())
    return any(pat in compact for pat in _NO_CP_PATTERNS)


def anchors_no_cp(anchors: Optional[Dict[str, Any]], *extra: Any) -> bool:
    a = anchors or {}
    return is_no_cp_positioning(
        a.get("channel"), a.get("category"), a.get("genres"), a.get("tags"),
        a.get("must_include"), a.get("custom_prompt"), *extra,
    )


def blueprint_no_cp(blueprint: Optional[Dict[str, Any]], *extra: Any) -> bool:
    bp = blueprint or {}
    return is_no_cp_positioning(
        bp.get("channel"), bp.get("category"), bp.get("core_genres"),
        bp.get("key_tags"), bp.get("genres"), bp.get("tags"), bp.get("genre"),
        bp.get("concept"), bp.get("one_liner"), *extra,
    )


# 无CP正信号：命中即保留，哪怕书名里也有婚嫁字眼（「不嫁人，我专盘全族账」）。
_NO_CP_POSITIVE = ("无cp", "不嫁", "拒婚", "大女主", "独美", "不谈恋爱", "无男主")

# 强CP信号：书名/标签出现即判 CP 向。只收「感情线是卖点」的词，
# 不收「婚/嫁」裸字——宅斗权谋书名里出现婚嫁背景不等于 CP 卖点，
# 但「夫君/强娶/娇养/追妻」这类关系词出现，卖点就是 CP。
_CP_STRONG = (
    "夫君", "亡夫", "前夫", "新婚", "强娶", "替嫁", "嫁给", "娶了", "娶她",
    "娇妻", "娇养", "宠妻", "甜宠", "追妻", "宠妃", "独宠", "盛宠",
    "替身", "白月光", "朱砂痣", "1v1", "双洁", "先婚后爱", "婚后",
    "和离后", "休夫", "王妃", "太子妃", "世子妃", "将军夫人", "侯夫人",
    "娘娘", "贵妃", "宠妾", "纳妾", "冲喜", "入赘", "赘婿", "入梦缠",
    "红眼要抱抱", "为爱做替", "愿为爱", "沉沦", "心动", "暗恋", "初恋",
    "男朋友", "女朋友", "老公", "老婆", "媳妇", "相公", "郎君",
    "感情线", "恋爱", "更疯", "病娇", "偏执",
)


def cp_signal_of(name: str = "", tags: str = "", category: str = "",
                 description: str = "") -> str:
    """返回命中的强CP信号词；无信号或命中无CP正信号返回空串。

    书名+标签+分类是主判据；简介不单独判（简介里提一句婚事不代表卖点是 CP），
    故 description 不参与判定，仅保留参数位。
    """
    compact = re.sub(r"\s+", "", f"{name or ''} {tags or ''} {category or ''}".lower())
    if any(pos in compact for pos in _NO_CP_POSITIVE):
        return ""
    for sig in _CP_STRONG:
        if sig in compact:
            return sig
    return ""


def filter_cp_evidence(
    evidence: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """把榜单证据分成 (保留, 剔除)；剔除项带 cp_signal 说明剔除理由。"""
    kept: List[Dict[str, Any]] = []
    removed: List[Dict[str, Any]] = []
    for item in evidence or []:
        if not isinstance(item, dict):
            kept.append(item)  # type: ignore[arg-type]
            continue
        sig = cp_signal_of(
            str(item.get("name") or item.get("title") or ""),
            str(item.get("tags") or ""),
            str(item.get("category") or ""),
        )
        if sig:
            removed.append({**item, "cp_signal": sig})
        else:
            kept.append(item)
    return kept, removed


def cp_filter_note(removed: Sequence[Dict[str, Any]], kept_count: int) -> str:
    """给模型/界面的明示文案：剔了几本、为什么、还剩几本；不许静默。"""
    if not removed:
        return ""
    names = "、".join(
        "《%s》(%s)" % (r.get("name") or r.get("title") or "?", r.get("cp_signal"))
        for r in removed[:6]
    )
    more = "等共 %d 本" % len(removed) if len(removed) > 6 else "共 %d 本" % len(removed)
    tail = (
        "；本地榜单暂无无CP向证据，本轮按无榜单证据发散，禁止编造榜单结论。"
        if kept_count == 0 else "。"
    )
    return (
        "【无CP证据过滤·已剔除】本次定位为无CP，已从榜单证据中剔除 CP 向书目"
        + more + "：" + names + "。剩余可用证据 %d 本" % kept_count + tail
        + "被剔除书目的感情线结构不得作为本轮创意依据。"
    )


def title_channel_of(channel: str = "", *, story_length: str = "",
                     no_cp: bool = False) -> str:
    """归一到四档：short / female_no_cp / female / male（未知按 male 基线）。"""
    if str(story_length or "").strip().lower() == "short":
        return "short"
    # 前端 blueprint.channel 真实取值是 'female'/'male'（StageAiGenerateButton
    # channelMap），只认「女」会把女频误判男频、反注入男频八股口径（retest2-B 坐实）
    ch = str(channel or "").strip().lower()
    if "女" in ch or ch in ("female", "f", "women", "woman"):
        return "female_no_cp" if no_cp else "female"
    return "male"


_FEMALE_TITLE_DIRECTIVE = (
    "【频道口径覆盖·女频（与上文男频八股配额冲突时以本段为准）】\n"
    "- 本书是女频，上文「番茄八股硬性配额」里的男频身份词与情绪暴力词"
    "（战神/赘婿/神豪/杀疯了/碾压全场/血洗/横扫/全网震惊/开局满级/签到）"
    "一律不用，配额条数改按本段公式凑；\n"
    "- 女频书名卖点 = 主角身份处境 + 她亲手做的那个动作/拿到的那个结果，"
    "身份要落到本分类的具体场景身份（宅斗的掌家/管账/嫡庶，宫斗的位分/宫权，"
    "现言的职业/财产/关系位置），不许只有态度没有场景；\n"
    "- 公式配额（12 条）：①身份处境+反手动作 ≥3 条；②具体物件/账目/文书+结果 ≥3 条；"
    "③别人要求她怎样+她反着来还赢了 ≥3 条；④数字/期限+具体筹码 ≥2 条；其余自由；\n"
    "- 情绪词用女频读者认的说法（翻盘/清算/立住/夺回/不认/自己挣），"
    "不用男频暴力词硬译；毒点词（管家婆/债主跪满地/粮价翻十倍这类逻辑反或贬损主角的说法）禁用；\n"
    "- 每条书名里必须能看见一个本分类场景词或身份词，看不见的条目自查删掉重写。"
)

_FEMALE_NO_CP_TITLE_DIRECTIVE = (
    "【频道口径覆盖·女频无CP大女主（与上文男频八股配额冲突时以本段为准）】\n"
    "- 本书是女频无CP：上文男频八股配额（战神/赘婿/神豪/杀疯了/碾压全场/血洗/横扫/"
    "全网震惊/开局满级/签到）一律不用；同时禁止一切 CP 向书名信号——"
    "夫君/嫁娶/宠/替身/追妻/王妃/娘娘/心动/暗恋等词不得出现在书名里，"
    "卖点不许落在「被谁爱/嫁给谁/谁追她」上；\n"
    "- 卖点 = 她掌握的资源/权力/手艺 + 她亲手清算或立住的那件事。"
    "身份落到具体场景（掌钱/管账/掌家/行医/经商/断案/守城等本分类真身份），"
    "态度句（如「不嫁人」）必须再带一个具体场景或物件，不许只有态度没有场景；\n"
    "- 公式配额（12 条）：①具体资源/账目/文书+她怎么处置 ≥4 条；"
    "②全族/满朝/众人怎样+她一句话/一个动作翻盘 ≥3 条；"
    "③拒绝被安排的人生+她自己挣到的具体东西 ≥3 条；④数字/期限+筹码 ≥2 条；\n"
    "- 情绪词用清算/立住/夺回/不认/自己挣/盘清这类女频无CP读者认的说法；"
    "毒点词（管家婆/债主跪满地/粮价翻十倍这类逻辑反或贬损主角的说法）禁用；\n"
    "- 自查：把书名里的主角换成男主还成立的，多半是男频八股，删掉重写。"
)

_MALE_TITLE_DIRECTIVE = (
    "【频道口径·男频】上文番茄八股配额即本频道口径，照配额执行；"
    "身份词与情绪暴力词只用本分类有先例的说法，不跨分类硬凑。"
)

_SHORT_TITLE_DIRECTIVE = (
    "【频道口径·短篇】短篇标题走 16~25 字「人物关系+核心事件+情绪结果」公式，"
    "不用长篇男频八股配额（战神/赘婿/开局满级/签到那套不适用于短篇）。"
)


def title_channel_directive(channel: str = "", *, story_length: str = "",
                            no_cp: bool = False) -> str:
    """按频道返回书名口径覆盖段；调用方压在基线提示词之后注入。"""
    kind = title_channel_of(channel, story_length=story_length, no_cp=no_cp)
    return {
        "short": _SHORT_TITLE_DIRECTIVE,
        "female_no_cp": _FEMALE_NO_CP_TITLE_DIRECTIVE,
        "female": _FEMALE_TITLE_DIRECTIVE,
        "male": _MALE_TITLE_DIRECTIVE,
    }[kind]


def intro_channel_directive(channel: str = "", *, story_length: str = "",
                            no_cp: bool = False) -> str:
    """简介同理分频道：女频/无CP 不用男频情绪暴力词硬译。"""
    kind = title_channel_of(channel, story_length=story_length, no_cp=no_cp)
    if kind == "female_no_cp":
        return (
            "【频道口径覆盖·女频无CP简介】不用男频情绪暴力词（杀疯了/碾压全场/血洗/横扫/"
            "全网震惊）；爽感结果用清算/立住/夺回/盘清/自己挣这类说法直给。"
            "简介卖点落在她掌握的资源与亲手清算的事上，不写感情线承诺、不出现 CP 向钩子；"
            "首行标签串照本分类真实样例，无CP/大女主标签如实写。"
        )
    if kind == "female":
        return (
            "【频道口径覆盖·女频简介】不用男频情绪暴力词（杀疯了/碾压全场/血洗/横扫/"
            "全网震惊）硬译；爽感结果用翻盘/清算/立住/夺回这类女频说法直给，"
            "场景与身份落到本分类具体处境。"
        )
    if kind == "short":
        return "【频道口径·短篇简介】短篇导语走第一人称强冲突口径，不用长篇男频八股说法。"
    return ""
