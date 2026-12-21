# -*- coding: utf-8 -*-
"""AI 续写爽点质检（长篇残留线C）。

报告实测（.work-creation-flow/long）：续写把「退烧药三百块、只有十七块」
的核心压力用路人免费送药化解、无打脸/收益兑现，还编造前文没有的
「之前拆过三块铁皮」，且没有任何质检发现。本模块是纯程序确定性检查
（不调模型）：只在前文明确立了压力/羞辱/金手指时才判，避免日常续写误报。

三项：
- pressure_dissolved_free：前文有金钱/资源压力，续写靠免费赠送/不要钱
  直接化解，且主角没有付出代价或靠自身能力换取；
- no_payoff：前文有羞辱压迫 + 主角已握金手指/优势，续写整段无打脸、
  无收益、无升级兑现；
- fabricated_prior：续写用「之前/上次/曾经…」追述前文不存在的具体
  经历（数量+物件等可核对细节在前文查无此物）。

返回 {"passed": bool, "issues": [{code, severity, message, evidence}]}，
调用方据此拦截落稿（write/stream 门禁）或明示（/ai/continue quality 字段）。
"""
from __future__ import annotations

import re
from typing import Dict, List

# 前文压力信号：钱不够 / 买不起 / 欠债 / 救命资源缺口
_PRESSURE_RE = re.compile(
    r"(买不起|不够钱|钱不够|没钱|只有[零一二三四五六七八九十百千万\d]+块|"
    r"[零一二三四五六七八九十百千万\d]+块[^。]{0,12}(只有|仅剩|还差)|"
    r"还差[零一二三四五六七八九十百千万\d]+|欠[了下]?[零一二三四五六七八九十百千万\d]+|"
    r"药钱|救命钱|凑不齐|付不起|囊中羞涩|身无分文)"
)
# 免费化解信号：赠送/免单直接解掉压力
_FREE_GIFT_RE = re.compile(
    r"(不要钱|不用付钱|不用给钱|免费送|白送|送给你|送你了|算我送|"
    r"塞进[^。]{0,10}怀里|塞给[^。]{0,8}[：:，,]|不收钱|免了这笔|不用还了|"
    r"拿去吧[^。]{0,10}(不要钱|送你)|白拿|赠予|无偿)"
)
# 主角付出代价 / 靠能力换取（有则不算免费化解）
_COST_RE = re.compile(
    r"(掏出|付了|给了他[零一二三四五六七八九十百千万\d]+|卖了|当掉|抵押|"
    r"出价|成交|买下|换来|换取|代价|欠下人情|答应[^。]{0,8}条件|签下)"
)
# 前文羞辱压迫信号
_OPPRESSION_RE = re.compile(
    r"(踩进泥|踩在脚下|当众嘲笑|嘲笑|羞辱|看不起|废物|赶出|扔出|欺负|"
    r"压价|克扣|抢走|夺走|跪下|磕头|辱骂|冷笑|不屑|贱民|蝼蚁)"
)
# 主角已握优势（金手指/能力/筹码）
_ADVANTAGE_RE = re.compile(
    r"(金手指|系统|词条|合成|觉醒|异能|功法|传承|空间|灵泉|面板|技能|"
    r"检测到|获得[^。]{0,10}(能力|词条|技能|功法)|突破|进阶)"
)
# 续写兑现信号：打脸 / 收益 / 升级 / 局势翻转
_PAYOFF_RE = re.compile(
    r"(打脸|当众|震惊|倒吸一口凉气|脸色铁青|脸色大变|僵在脸上|后悔|跪|"
    r"认输|求饶|不敢再|出价|买下|成交|赚了|到账|收获|获得|升级|突破|进阶|"
    r"熟练度|翻盘|反杀|击杀|斩杀|碾压|扬眉吐气|刮目相看|哑口无言)"
)
# 追述前文信号
_PRIOR_RE = re.compile(r"(之前|以前|上次|曾经|早就|过去|前几天|昨日|昨天|那天)")
# 可核对的具体细节：数量+量词+物件
_DETAIL_RE = re.compile(
    r"([零一二三四五六七八九十百千万两\d]+[块个只条把瓶包份张件颗枚株头匹辆间座])"
    r"([\u4e00-\u9fff]{1,4})"
)
_STOP_TAIL = set("的人了是在有和与就都也把被让给对从到过着地得之")


def _sentence_with(text: str, m: re.Match) -> str:
    start = max(text.rfind("。", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
    end = text.find("。", m.end())
    if end < 0:
        end = len(text)
    return text[start:end + 1].strip()[:120]


def _fabricated_prior(existing: str, generated: str) -> List[Dict]:
    issues: List[Dict] = []
    for m in _PRIOR_RE.finditer(generated):
        clause = generated[m.start():m.start() + 40]
        clause = re.split(r"[。！？\n]", clause)[0]
        for d in _DETAIL_RE.finditer(clause):
            qty, noun = d.group(1), d.group(2)
            noun = noun.rstrip("".join(_STOP_TAIL))
            if len(noun) < 1:
                continue
            # 数量+物件、或物件本身在前文出现过 → 不是编造
            if qty + noun in existing or noun in existing:
                continue
            issues.append({
                "code": "fabricated_prior",
                "severity": "defect",
                "message": f"编造前文：续写追述「{clause.strip()}」，其中「{qty}{noun}」在前文从未出现",
                "evidence": _sentence_with(generated, m),
            })
            return issues  # 一条足够明示，避免刷屏
    return issues


def check_continuation_quality(existing: str, generated: str) -> Dict:
    """对一段 AI 续写做爽点质检。existing 为续写前正文，generated 为新生成文本。"""
    existing = existing or ""
    generated = generated or ""
    issues: List[Dict] = []
    if not generated.strip():
        return {"passed": True, "issues": []}

    has_pressure = bool(_PRESSURE_RE.search(existing))
    gift = _FREE_GIFT_RE.search(generated)
    if has_pressure and gift and not _COST_RE.search(generated):
        issues.append({
            "code": "pressure_dissolved_free",
            "severity": "defect",
            "message": "爽点消解：前文的核心金钱/资源压力被免费赠送直接化解，主角未付出代价、未靠自身能力换取",
            "evidence": _sentence_with(generated, gift),
        })

    if (
        _OPPRESSION_RE.search(existing)
        and _ADVANTAGE_RE.search(existing)
        and len(generated) >= 120
        and not _PAYOFF_RE.search(generated)
    ):
        issues.append({
            "code": "no_payoff",
            "severity": "defect",
            "message": "无兑现：前文有羞辱压迫且主角已握金手指/优势，续写整段无打脸、无收益、无升级兑现",
            "evidence": generated.strip()[:120],
        })

    issues.extend(_fabricated_prior(existing, generated))
    return {"passed": not issues, "issues": issues}


# 定向修正指令（write/stream 门禁 fix 轮用；追加式修正只能靠反转/兑现 salvage，
# 修正后仍不过门禁则 gate_passed=false，隔离预览待作者采纳，不自动落稿）
FIX_INSTRUCTIONS = {
    "pressure_dissolved_free": (
        "【定向修正·爽点消解】刚才的续写把前文核心压力用免费赠送化解了。"
        "追加一段反转：这份「免费」要么是陷阱/另有图谋，要么主角拒绝白拿、"
        "靠自己的金手指/能力当场换取所需并付出明确代价；压力必须由主角行动解决，"
        "禁止路人无条件送解药式收尾。只输出新内容。"
    ),
    "no_payoff": (
        "【定向修正·爽点兑现】前文有羞辱压迫且主角已握优势，续写至今无兑现。"
        "追加一段当场兑现：打脸羞辱者/获得收益/能力升级至少一项，"
        "让围观者态度翻转。只输出新内容。"
    ),
    "fabricated_prior": (
        "【定向修正·编造前文】续写追述了前文不存在的经历。"
        "追加内容不得再引用该编造细节，后续情节只许使用前文已出现的事实；"
        "如需新设定，必须写成当下新发生的事。只输出新内容。"
    ),
}

# 生成前提示纪律（/ai/continue 与 write/stream 骨架共用口径）
PROMPT_DISCIPLINE = (
    "# 爽点纪律（必须遵守）\n"
    "- 前文立下的核心压力（钱不够/买不起/欠债/救命资源缺口/羞辱压迫）禁止用路人免费赠送、"
    "心软免单、无条件帮忙直接化解；压力只能由主角靠自身能力/金手指行动解决，并付出代价或换取收益。\n"
    "- 前文有羞辱压迫且主角已握金手指/优势时，本段必须兑现至少一项：打脸、收益到账、能力升级、局势翻转，"
    "禁止主角全程隐忍、感恩戴德式收尾。\n"
    "- 禁止编造前文没有的经历：不得用「之前/上次/曾经」追述前文未出现的具体事件、数量与物件；"
    "新设定只能写成当下新发生的事。"
)
