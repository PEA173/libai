# -*- coding: utf-8 -*-
"""推理模型高质量生成试点模块（针对 agnes-3.0-flash 等弱推理模型）。

对症解决 7 个根因：
1. 思考通道与正文通道分离：剥离 <think> 块，程序检测未闭合 <think> 与中英文思考稿泄漏；
2. 截断检测：识别半句话截断与严重欠字，绝不把坏稿当完成；
3. 瘦身聚焦提示词：按步骤只喂最小事实卡片 + 本步 4 条硬标准 + 1 对好坏样板，不塞全量合同与跨阶段杂文；
4. 拆小步：书名只出 5 条裸标题再由独立评审挑最优；简介/开篇只出纯正文不自评；短篇单节先出 4 行骨架再写正文；
5. 生成与评审严格分离：独立评审只看原文与最小客观约束，输出逐项 pass/fail + 原文子串证据 + missing；
6. 证据子串程序校验：空白归一化校验，编造引文整份评审作废；0-token 机械硬否决托底；
7. 定向局部重写上限与降级：硬项不过只带着缺项重写（最多 max_rewrites 次），耗尽标 degraded 并列原因。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PILOT_STAGES: Tuple[str, ...] = ("title", "intro", "opening")
DEFAULT_MAX_REWRITES: int = 2
DEFAULT_REASONING_EFFORT: str = "low"


@dataclass(frozen=True)
class HardCriterion:
    id: str
    label: str
    pass_rule: str
    fail_rule: str


# ============================================================
# 1. 思考稿泄漏检测 + 截断检测（0-token 硬防线）
# ============================================================

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think\b|</think>", flags=re.IGNORECASE)

_THINKING_LEAK_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?:^|\n)\s*Thinking\s+Process\s*[:：]", re.IGNORECASE), "英文 Thinking Process 思考稿泄漏"),
    (re.compile(r"(?:^|\n)\s*(?:1\.|Step\s*1)\s*(?:Analyze|Understand|Review|Draft|Break\s+down)\s+the\b", re.IGNORECASE), "英文分步思考草稿泄漏"),
    (re.compile(r"(?:^|\n)\s*(?:Let\s+me\s+think|Let's\s+analyze|Wait,\s+let\s+me|First,\s+I\s+need\s+to)\b", re.IGNORECASE), "英文思考自言自语泄漏"),
    (re.compile(r"(?:^|\n)\s*(?:思考过程|推理过程|分析需求|第一步[：:]\s*分析|让我先分析|我需要先构思|接下来我需要)", re.IGNORECASE), "中文思考过程草稿泄漏"),
    (re.compile(r"\*\*(?:Thinking|Analysis|Drafting|Constraint\s+Check|Word\s+Count)\*\*", re.IGNORECASE), "Markdown 思考草稿标题泄漏"),
)

_SENTENCE_END_CHARS = set("。！？!?\"”’』」…—）】)")


def strip_thinking_blocks(text: str) -> str:
    """剥离规范闭合的 <think>...</think> 块（不掩盖未闭合的残缺思考稿）。"""
    if not text:
        return ""
    return _THINK_BLOCK_RE.sub("", str(text)).strip()


def detect_thinking_leak(text: str) -> Optional[str]:
    """检测文本是否泄漏了思考过程。命中返回原因字符串，干净返回 None。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if _THINK_OPEN_RE.search(raw):
        return "存在未闭合或残留的 <think> 标签"
    for rx, label in _THINKING_LEAK_PATTERNS:
        if rx.search(raw[:1200]):
            return label
    return None


def detect_truncation(
    text: str,
    *,
    min_chars: int = 0,
    require_sentence_end: bool = True,
) -> Optional[str]:
    """检测正文是否被截断（严重欠字或半句话戛然而止）。"""
    clean = str(text or "").strip()
    if not clean:
        return "输出为空（可能思考耗尽未产出正文）"
    zh_len = len(re.sub(r"\s+", "", clean))
    if min_chars > 0 and zh_len < min_chars:
        return f"正文过短（仅 {zh_len} 字，低于下限 {min_chars} 字，疑似思考耗尽或提前截断）"
    if require_sentence_end and clean[-1] not in _SENTENCE_END_CHARS:
        return f"末尾疑似半句话截断（结尾字符为「{clean[-8:]}」）"
    return None


def check_prose_section_guard(
    text: str,
    *,
    target_words: int = 1200,
    min_ratio: float = 0.7,
) -> Tuple[str, List[str]]:
    """短篇单节正文 0-token 硬守卫：先剥离闭合 <think>，再查思考稿泄漏与截断。"""
    cleaned = strip_thinking_blocks(text)
    issues: List[str] = []
    leak = detect_thinking_leak(cleaned)
    if leak:
        issues.append(f"思考稿泄漏：{leak}")
    min_chars = max(300, int(target_words * min_ratio))
    trunc = detect_truncation(cleaned, min_chars=min_chars, require_sentence_end=True)
    if trunc:
        issues.append(f"正文截断：{trunc}")
    return cleaned, issues


# ============================================================
# 2. 三处硬标准定义（书名 / 简介 / 开篇，缺一判不过）
# ============================================================

TITLE_CRITERIA: Tuple[HardCriterion, ...] = (
    HardCriterion(
        id="genre_signal",
        label="品类信号",
        pass_rule="书名含目标读者一眼能认出的题材/职业/场景身份词，证据抄出书名中对应词。",
        fail_rule="玄虚文艺短名或泛泛词，看不出赛道与场景。",
    ),
    HardCriterion(
        id="unique_selling_point",
        label="唯一卖点",
        pass_rule="书名含具体核心卖点、机制或核心事件钩子（非万金油套话），证据抄出对应短语。",
        fail_rule="只有最强/无敌/绝世/逆袭等空泛形容词，换到别的书也成立。",
    ),
    HardCriterion(
        id="action_or_contrast",
        label="主角动作或反差",
        pass_rule="书名含主角具体动作（查账/清算/拒婚/收租等）或明确身份/规则反差，证据抄出对应片段。",
        fail_rule="纯静止名词堆砌或静态贴标签，无动作无反差。",
    ),
    HardCriterion(
        id="no_template_or_false_hint",
        label="无模板句与编造暗示",
        pass_rule="无沈小姐/顾总/傅爷/战神归来等空转模板，且不暗示与设定矛盾的CP或不存在情节；证据抄出书名原文。",
        fail_rule="命中模板空转句，或在无CP定位下暗示CP，或标题党编造不存在情节。",
    ),
)

INTRO_CRITERIA: Tuple[HardCriterion, ...] = (
    HardCriterion(
        id="lead_selling_point",
        label="前两句直给卖点",
        pass_rule="前两句（约前60字内）直接点明主角当下处境与核心卖点/异常事件，不卖关子不铺背景；证据抄出前两句原文。",
        fail_rule="前两句是世界观介绍、抒情废话或谜语，看不到卖点与主角困境。",
    ),
    HardCriterion(
        id="concrete_conflict_and_payoff",
        label="具体冲突与爽点预告",
        pass_rule="包含具体压迫/危机以及主角反击后的具体收益或爽点画面；证据抄出体现冲突或爽点结果的原文片段。",
        fail_rule="只有抽象设定说明，没有具体冲突，或只憋屈不给爽点预告。",
    ),
    HardCriterion(
        id="consistent_with_premise",
        label="与书名定位一致",
        pass_rule="简介卖点与书名/核心设定呼应，无CP定位下绝无CP感情线承诺；证据抄出呼应核心设定的原文片段。",
        fail_rule="简介与书名割裂、无CP定位夹带CP钩子、或出现定位里没有的虚假设定。",
    ),
    HardCriterion(
        id="no_meta_or_hollow_ending",
        label="无讲述腔与空洞收尾",
        pass_rule="无「本书讲述/故事讲述/爽点/伏笔/大纲」等编辑元词，无「他该何去何从？」式空洞问句，无思考稿泄漏；证据抄出正文自然收尾句。",
        fail_rule="出现讲述腔/编辑元词/英文泄漏/思考稿泄漏，或用空洞问句/省略号敷衍收尾。",
    ),
)

OPENING_CRITERIA: Tuple[HardCriterion, ...] = (
    HardCriterion(
        id="golden_sentence",
        label="黄金一句抓人",
        pass_rule="第一句或前两句直接给反常、贴身危机或具体冲突事件；证据原样抄出第一句或前两句。",
        fail_rule="第一句/前两句是背景铺垫、天气环境描写或抽象感悟。",
    ),
    HardCriterion(
        id="immersion_four_questions",
        label="代入四问可答",
        pass_rule="原文同时交代清①主角是谁（身份处境）②缺什么（具体诉求）③怕失去什么（威胁代价）④下一步干什么（具体动作）；证据抄出对应原文。",
        fail_rule="四问缺任一问（例如没写怕失去什么，或主角被动没有下一步动作）。",
    ),
    HardCriterion(
        id="gold_finger_debut",
        label="金手指首秀异常信息与追问",
        pass_rule="金手指或核心卖点明确不拖过第3章（开篇即露头或明确写清前三章内出现），且首秀带具体反常信息并引发读者追问；证据抄出对应原文。",
        fail_rule="卖点/金手指未出现或拖过第3章，或只是平铺直叙的能力介绍无异常无追问。",
    ),
    HardCriterion(
        id="no_prologue_poison",
        label="无楔子序章与设定倾倒",
        pass_rule="无楔子/序章/引子开局，无大段世界观设定倾倒，直接从当下事件切入；证据抄出切入事件原句。",
        fail_rule="以楔子/序章开局，或大段讲大陆/境界/宗门历史无事件推进。",
    ),
)

STAGE_CRITERIA: Dict[str, Tuple[HardCriterion, ...]] = {
    "title": TITLE_CRITERIA,
    "intro": INTRO_CRITERIA,
    "opening": OPENING_CRITERIA,
}


# ============================================================
# 3. 证据子串程序校验 + 0-token 机械硬否决
# ============================================================

_OUTER_QUOTES = "「」『』“”\"'《》【】"
_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$", re.UNICODE)


def normalize_for_evidence(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", "", str(text).replace("\u3000", " "))


def verify_evidence_in_source(evidence: str, source_text: str) -> bool:
    """空白归一化后严格校验引文是原文连续子串（≥2字防单字凑数）。"""
    src_norm = normalize_for_evidence(source_text)
    if not src_norm:
        return False
    ev = (evidence or "").strip()
    while len(ev) >= 2 and ev[0] in _OUTER_QUOTES and ev[-1] in _OUTER_QUOTES:
        ev = ev[1:-1].strip()
    ev_norm = normalize_for_evidence(ev)
    if not ev_norm or _PUNCT_ONLY_RE.match(ev_norm):
        return False
    min_len = 2 if len(src_norm) > 4 else 1
    return len(ev_norm) >= min_len and ev_norm in src_norm


_NO_CP_POSITIVE = ("无cp", "不嫁", "拒婚", "大女主", "独美", "不谈恋爱", "无男主")
_CP_HINT_WORDS = (
    "夫君", "亡夫", "前夫", "新婚", "强娶", "替嫁", "嫁给", "娶了", "娶她",
    "娇妻", "娇养", "宠妻", "甜宠", "追妻", "宠妃", "独宠", "盛宠",
    "替身", "白月光", "朱砂痣", "1v1", "双洁", "先婚后爱", "婚后",
    "和离后", "休夫", "王妃", "太子妃", "世子妃", "相公", "郎君", "求宠", "病娇",
)
_TEMPLATE_TITLE_RES = (
    re.compile(r"(?:沈|苏|林|顾|傅|陆|霍|厉|慕)(?:小姐|总|爷|少)[^。]{0,16}?(?:马甲|追妻|别虐|别逃|高攀|又掉了|白月光|替身|甜宠|娇妻|后悔|夫人|求宠)"),
    re.compile(r"^(?:沈|苏|顾|傅|陆|霍|厉|慕)小姐[，,：:！!？?]?"),
    re.compile(r"^(?:战神|龙王|赘婿|兵王|神医)(?:归来|无敌|下山|出狱|崛起)$"),
)
_META_INTRO_WORDS = ("本书讲述", "故事讲述", "小说讲述", "本书主角", "爽点", "伏笔", "大纲", "卡文", "毒点", "钩子", "期待感")
_HOLLOW_ENDING_RE = re.compile(r"(?:何去何从|将走向何方|能否逆袭|会怎样选择)[？?]\s*$")
_PROLOGUE_RE = re.compile(r"^\s*(?:[#*【\[]*\s*)?(楔子|序章|引子|前传|背景介绍)")
_SETTING_WORDS = ("大陆", "境界", "修炼体系", "分为", "等级", "宗门", "世界观", "历史悠久", "传说", "纪元")
_EVENT_WORDS = ("？", "?", "！", "!", "忽然", "突然", "竟然", "猛地", "踹开", "刀", "血", "死", "押", "抢", "逼", "砸", "锁")
_LATE_GF_RE = re.compile(
    r"(?:第\s*(?:[4-9]|[1-9]\d+)\s*章|第[四五六七八九十百]+章|数万字|十几章|后面才|后期才)"
    r"[^。\n]{0,14}?(?:金手指|系统|外挂|卖点|觉醒|登场|出现|激活)"
)


def mechanical_hard_vetoes(
    stage: str,
    text: str,
    *,
    no_cp: bool = False,
) -> Dict[str, Tuple[str, str]]:
    """各试点阶段的 0-token 机械硬否决：返回 {criterion_id: (evidence, missing)}。"""
    vetoes: Dict[str, Tuple[str, str]] = {}
    body = (text or "").strip()

    leak = detect_thinking_leak(body)
    if leak:
        target_id = {
            "title": "no_template_or_false_hint",
            "intro": "no_meta_or_hollow_ending",
            "opening": "no_prologue_poison",
        }[stage]
        vetoes[target_id] = (body[:30], f"检测到思考稿泄漏（{leak}），严禁把思考过程当正文")
        return vetoes

    if stage == "title":
        t = body.strip("《》").strip()
        if not t or len(t) <= 2:
            vetoes["genre_signal"] = (t, "书名为空或过短（≤2字），无品类信号")
            vetoes["unique_selling_point"] = (t, "书名为空或过短，无具体卖点")
        elif len(t) > 18:
            vetoes["no_template_or_false_hint"] = (t[:18], f"长篇书名过长（{len(t)}字），易被截断")
        for rx in _TEMPLATE_TITLE_RES:
            m = rx.search(t)
            if m:
                vetoes["no_template_or_false_hint"] = (m.group(0), f"命中空转模板句「{m.group(0)}」")
                break
        if no_cp and "no_template_or_false_hint" not in vetoes:
            compact = re.sub(r"\s+", "", t.lower())
            if not any(pos in compact for pos in _NO_CP_POSITIVE):
                for sig in _CP_HINT_WORDS:
                    if sig in compact:
                        vetoes["no_template_or_false_hint"] = (sig, f"无CP定位下含CP暗示词「{sig}」")
                        break
    elif stage == "intro":
        trunc = detect_truncation(body, min_chars=60, require_sentence_end=True)
        if trunc:
            vetoes["no_meta_or_hollow_ending"] = (body[-20:], trunc)
        for mw in _META_INTRO_WORDS:
            if mw in body:
                vetoes["no_meta_or_hollow_ending"] = (mw, f"含讲述腔/编辑元词「{mw}」")
                break
        if _HOLLOW_ENDING_RE.search(body):
            vetoes["no_meta_or_hollow_ending"] = (body[-12:], "以空洞反问句收尾")
        if no_cp:
            compact = re.sub(r"\s+", "", body.lower())
            if not any(pos in compact for pos in _NO_CP_POSITIVE):
                for sig in _CP_HINT_WORDS:
                    if sig in compact:
                        vetoes["consistent_with_premise"] = (sig, f"无CP定位下简介出现CP钩子词「{sig}」")
                        break
    elif stage == "opening":
        trunc = detect_truncation(body, min_chars=80, require_sentence_end=True)
        if trunc:
            vetoes["no_prologue_poison"] = (body[-20:], trunc)
        m_pro = _PROLOGUE_RE.search(body[:40])
        if m_pro:
            vetoes["no_prologue_poison"] = (m_pro.group(0), f"以「{m_pro.group(1)}」开局属楔子/序章毒点")
        else:
            first_page = body[:600]
            hits = sum(first_page.count(w) for w in _SETTING_WORDS)
            if hits >= 4 and not any(w in first_page for w in _EVENT_WORDS):
                vetoes["no_prologue_poison"] = (first_page[:36], f"前段设定词命中{hits}次且无事件，属纯设定倾倒")
        m_late = _LATE_GF_RE.search(body)
        if m_late:
            vetoes["gold_finger_debut"] = (m_late.group(0), "金手指/核心卖点拖过第3章")

    return vetoes


# ============================================================
# 4. 瘦身聚焦生成提示词（只喂最小事实 + 4 条硬规 + 1 对好坏样板）
# ============================================================

def _compact_facts_block(facts: Dict[str, Any]) -> str:
    lines: List[str] = []
    if facts.get("channel"):
        lines.append(f"- 频道：{facts['channel']}")
    if facts.get("category"):
        lines.append(f"- 分类：{facts['category']}")
    if facts.get("no_cp"):
        lines.append("- CP 约束：明确无CP（严禁任何恋爱/夫君/娇妻/追妻暗示）")
    if facts.get("title"):
        lines.append(f"- 书名：{facts['title']}")
    if facts.get("premise"):
        lines.append(f"- 核心设定与卖点：{str(facts['premise'])[:320]}")
    if facts.get("protagonist"):
        lines.append(f"- 主角处境：{str(facts['protagonist'])[:180]}")
    if facts.get("gold_finger"):
        lines.append(f"- 金手指/核心底牌：{str(facts['gold_finger'])[:180]}")
    if facts.get("board_shape"):
        lines.append(f"- 本分类榜上形状（照形状写，不抄书名）：{str(facts['board_shape'])[:360]}")
    if facts.get("avoid"):
        lines.append(f"- 必须避开的上一版/已有写法：{str(facts['avoid'])[:240]}")
    if facts.get("revise"):
        lines.append(f"- 上一版没过关的原因与改法：{str(facts['revise'])[:240]}")
    if facts.get("hook_block"):
        lines.append(str(facts["hook_block"]))
    if facts.get("fingerprint_block"):
        lines.append(str(facts["fingerprint_block"]))
    if facts.get("batch_note"):
        lines.append(str(facts["batch_note"]))
    if facts.get("channel_directive"):
        lines.append(str(facts["channel_directive"]))
    return "\n".join(lines) if lines else "- 无额外设定"


def build_focused_generation_messages(
    stage: str,
    facts: Dict[str, Any],
    *,
    missing_directive: str = "",
) -> List[Dict[str, str]]:
    """为弱推理模型构造短小、聚焦、带正反例打样的生成提示词（单步约 500–800 字）。"""
    fact_block = _compact_facts_block(facts)
    rewrite_part = f"\n\n【本轮只修上次没过的硬项】\n{missing_directive}" if missing_directive else ""

    if stage == "title":
        sys_p = "你是中文网文书名编辑。直接输出严格 JSON 字符串数组，不要解释、不要思考过程。"
        user_p = (
            f"请基于下方作品信息，只输出 **{max(1, min(12, int(facts.get('title_count') or 5)))} 个** 高质量书名（每条 8–15 字，严格 JSON 字符串数组，如 [\"书名1\", ...]）。\n\n"
            f"【作品核心事实】\n{fact_block}\n\n"
            "【4 条硬标准（每条书名必须全部满足）】\n"
            "1. 品类信号：一眼看出题材/职业/场景身份；\n"
            "2. 唯一卖点：带具体金手指/核心事件或具体物件，不写「最强/无敌/绝世」空词；\n"
            "3. 主角动作或反差：有具体反手动作或身份/规则反差；\n"
            "4. 无模板与无编造：禁「沈小姐/顾总/战神归来」空转模板，无CP定位绝不出现任何婚恋/夫君/宠/追妻词。\n\n"
            "【好坏样板（只学结构，不抄原词）】\n"
            "- 好样板：《怪异监狱：我值夜班不许鬼探监》（品类+具体卖点+反差动作齐）\n"
            "- 好样板（无CP）：《不嫁人，我靠查假账盘空全族》（身份动作+卖点齐，无CP）\n"
            "- 坏样板：《微光之城》（无品类无卖点）、《沈小姐，你的马甲又掉了》（空转模板）"
            f"{rewrite_part}\n\n只输出 JSON 字符串数组，第一个字符必须是 [。"
        )
    elif stage == "intro":
        sys_p = "你是中文网文简介编辑。直接输出纯简介正文（120–240字），不要 JSON，不要自评，不要思考过程。"
        user_p = (
            f"请基于下方作品信息，直接写出一段 **120–240 字** 的网文简介。\n\n"
            f"【作品核心事实】\n{fact_block}\n\n"
            "【4 条硬标准（缺一不过）】\n"
            "1. 前两句（前60字内）直接给主角当下处境 + 核心卖点/异常事件，不铺背景不卖关子；\n"
            "2. 写出具体危机/压迫 + 主角反击拿到的具体爽点结果；\n"
            "3. 与书名和设定完全一致，无CP定位绝不写感情线承诺；\n"
            "4. 禁「本书讲述/故事讲述/爽点/伏笔/大纲」等元词，禁「他该何去何从？」空洞问句收尾。\n\n"
            "【好坏样板（只学节奏，不抄内容）】\n"
            "- 好样板：\"狱警林野值夜班第一天，探监名单上赫然写着三年前死去的自己。只要按规矩拒签探监单，就能从违约怪异身上剥走一条规则。别人都怕厉鬼半夜敲窗，林野却守着铁门挨个罚款——想探监？先把你的杀人规律交出来当押金。\"\n"
            "- 坏样板：\"本书讲述了一个普通少年在危机四伏的大陆上不断成长的故事，面对重重考验，他究竟该何去何从？\""
            f"{rewrite_part}\n\n直接输出简介正文，不要加任何标题或解释。"
        )
    elif stage == "opening":
        sys_p = "你是中文网文开篇主编。直接输出 260–480 字的开篇首段/开篇设计正文，不要 JSON，不要思考过程。"
        user_p = (
            f"请基于下方作品信息，直接写出 **260–480 字** 的第一章开篇（或精炼开篇首段），必须直接进入具体现场。\n\n"
            f"【作品核心事实】\n{fact_block}\n\n"
            "【4 条硬标准（缺一不过）】\n"
            "1. 黄金一句：第一句或前两句直接给反常/贴身危机/具体事件；\n"
            "2. 代入四问齐全：写清主角是谁（身份处境）、缺什么（紧迫诉求）、怕失去什么（具体威胁代价）、下一步干什么（立刻要做的动作）；\n"
            "3. 金手指/核心卖点首秀：明确落在本章（不拖过第3章），且首次显形抛出具体反常信息并引发读者追问（为什么会这样/接下来怎么破）；\n"
            "4. 零毒点：禁「楔子/序章/引子」，禁大段世界观/境界/历史介绍。\n\n"
            "【好坏样板（只学结构，不抄内容）】\n"
            "- 好样板：\"账房门被踹开时，沈清正把最后一页假账按进炭盆。身为沈家最不受待见的庶女管账，她只剩三天交齐三百两亏空，交不出就会被二叔送去填债抵命，她当即反锁账房要连夜核出真账。刚摸到亡母留下的验账铜镜，镜面没显银两真伪，反倒浮出一行血字：『三日后祭祖，二叔要换你的命』——母亲已死五年，这行字是谁写进镜里的？\"\n"
            "- 坏样板：\"楔子：太初纪元，苍穹大陆分为九大境界……少年林凡出身平凡，渴望有朝一日成为强者。\""
            f"{rewrite_part}\n\n直接输出开篇正文，不要加任何标题或说明。"
        )
    else:
        raise ValueError(f"不支持的试点阶段: {stage}")

    return [
        {"role": "system", "content": sys_p},
        {"role": "user", "content": user_p},
    ]


def build_short_section_skeleton_messages(
    *,
    title: str,
    genre: str,
    premise: str,
    sec_idx: int,
    total_sections: int,
    beat: str,
    prev_tail: str = "",
) -> List[Dict[str, str]]:
    """短篇单节第一步（拆小步）：先列 4 行本节动作骨架（约 150 字），避免模型边想边写泄漏草稿。"""
    return [
        {
            "role": "system",
            "content": "你是短篇小说分场策划。只输出 4 行编号骨架（1. 到 4.），总计不超过 180 字，不要任何思考过程。",
        },
        {
            "role": "user",
            "content": (
                f"短篇《{title}》（{genre}），第 {sec_idx}/{total_sections} 节【{beat}】。\n"
                f"核心设定：{premise[:260]}\n"
                + (f"上节结尾：{prev_tail[-220:]}\n" if prev_tail else "本节为开篇第1节，前100字直入冲突现场。\n")
                + "请用 4 行写出本节四拍动作骨架：\n"
                "1. 开场现场与贴身危机\n2. 主角反手试探/行动\n3. 冲突升级或信息反转\n4. 节尾强钩子"
            ),
        },
    ]


def build_short_section_prose_messages(
    *,
    title: str,
    genre: str,
    skeleton: str,
    sec_idx: int,
    total_sections: int,
    target_words: int = 1200,
    prev_tail: str = "",
    rewrite_reason: str = "",
) -> List[Dict[str, str]]:
    """短篇单节第二步（按骨架填肉）：聚焦 1000–1500 字，低推理档，防思考耗尽与泄漏。"""
    fix_line = f"\n【重写要求】上一稿被拦原因：{rewrite_reason}。本轮只输出纯中文小说正文，写到完整句号收尾。" if rewrite_reason else ""
    return [
        {
            "role": "system",
            "content": (
                "你是一线短篇小说作家。严格按给定 4 拍骨架写第一人称「我」纯小说正文，"
                "单段不超过 3 行，高密度动作与对话。严禁输出思考过程、标题、章节号或英文草稿。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"请撰写短篇《{title}》（{genre}）第 {sec_idx}/{total_sections} 节正文，目标 {target_words} 字，须写满 {int(target_words*0.85)}~{int(target_words*1.15)} 字（低于 {int(target_words*0.7)} 字判不合格重写；4 拍每拍约 {max(1,target_words//4)} 字，不要提前收尾）。\n"
                + (f"承接上节结尾：\n{prev_tail[-260:]}\n" if prev_tail else "")
                + f"本节 4 拍骨架：\n{skeleton}\n"
                f"{fix_line}\n"
                "直接从故事第一句正文开始写，写完第 4 拍节尾钩子后用完整句号/问号收尾。"
            ),
        },
    ]


# ============================================================
# 5. 独立评审 + 原文证据校验 + 定向重写闭环
# ============================================================

def build_independent_review_messages(
    stage: str,
    candidate_text: str,
    facts: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """独立评审提示词：只给待评原文与最小客观约束，绝不给生成理由。"""
    criteria = STAGE_CRITERIA[stage]
    f = facts or {}
    fact_lines = [
        f"- {k}：{v}"
        for k, v in (
            ("分类", f.get("category")),
            ("频道", f.get("channel")),
            ("无CP约束", "是（严禁任何CP暗示）" if f.get("no_cp") else ""),
            ("书名", f.get("title") if stage != "title" else ""),
            ("核心设定", str(f.get("premise") or "")[:220]),
        )
        if v
    ]
    crit_lines = [
        f"- id={c.id}（{c.label}）｜过：{c.pass_rule}｜不过：{c.fail_rule}"
        for c in criteria
    ]
    return [
        {
            "role": "system",
            "content": (
                "你是独立、严格的网文质检评审员。只审查【待评审原文】，不听任何辩护。\n"
                "规则：逐项判 pass 或 fail；每项 pass 必须原样抄出【待评审原文】中至少2字的连续子串作为 evidence；"
                "找不到原文证据必须判 fail；禁止编造引文；只输出合法 JSON 对象。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"阶段：{stage}\n"
                f"客观约束：\n" + ("\n".join(fact_lines) if fact_lines else "- 无") + "\n\n"
                f"【待评审原文】\n{(candidate_text or '').strip()}\n\n"
                f"【硬门槛逐项清单（缺一判不过）】\n" + "\n".join(crit_lines) + "\n\n"
                '只输出 JSON：{"stage":"' + stage + '","items":[{"id":"...","status":"pass|fail","evidence":"原文原样连续子串","missing":"fail时写清缺什么"}]}'
            ),
        },
    ]


def _parse_json_obj(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    s = strip_thinking_blocks(str(raw or "")).strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    a, b = s.find("{"), s.rfind("}")
    if a >= 0 and b > a:
        try:
            obj = json.loads(s[a : b + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError as exc:
            logger.debug("[reasoning_quality_pilot] JSON 解析失败: %s", exc)
    return None


def parse_title_candidates(raw: str) -> List[str]:
    """从聚焦书名生成结果中提取干净候选书名列表（剥离 <think>）。"""
    s = strip_thinking_blocks(str(raw or "")).strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s).strip()
    arr = None
    try:
        arr = json.loads(s)
    except ValueError:
        a, b = s.find("["), s.rfind("]")
        if a >= 0 and b > a:
            try:
                arr = json.loads(s[a : b + 1])
            except ValueError as exc:
                logger.debug("[reasoning_quality_pilot] 书名数组解析失败: %s", exc)
    out: List[str] = []
    seen = set()
    if isinstance(arr, list):
        for item in arr:
            t = str(item.get("title") if isinstance(item, dict) else item or "").strip().strip("《》").strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
    return out


def verify_independent_review(
    stage: str,
    raw_review: Any,
    source_text: str,
    *,
    no_cp: bool = False,
) -> Dict[str, Any]:
    """解析独立评审 + 校验引文真实子串 + 叠加 0-token 机械硬否决。"""
    criteria = STAGE_CRITERIA[stage]
    vetoes = mechanical_hard_vetoes(stage, source_text, no_cp=no_cp)
    parsed = _parse_json_obj(raw_review)
    invalid_reasons: List[str] = []
    raw_map: Dict[str, Dict[str, Any]] = {}

    if parsed is None:
        invalid_reasons.append("评审输出非合法 JSON，整份评审作废")
    else:
        items_raw = parsed.get("items")
        if not isinstance(items_raw, list):
            invalid_reasons.append("评审缺少 items 列表，整份评审作废")
        else:
            for e in items_raw:
                if isinstance(e, dict) and e.get("id"):
                    raw_map[str(e["id"]).strip()] = e

    items_out: List[Dict[str, Any]] = []
    for c in criteria:
        e = raw_map.get(c.id)
        if e is None:
            invalid_reasons.append(f"漏检「{c.label}({c.id})」，整份评审作废")
            status, ev, ev_ok, miss = "fail", "", False, f"评审未输出「{c.label}」"
        else:
            st = str(e.get("status") or "").strip().lower()
            ev = str(e.get("evidence") or "").strip()
            miss = str(e.get("missing") or "").strip()
            if st not in ("pass", "fail"):
                invalid_reasons.append(f"「{c.label}」状态非法({st!r})，整份评审作废")
                status, ev_ok = "fail", False
                miss = miss or f"「{c.label}」状态非法"
            elif st == "pass":
                ev_ok = verify_evidence_in_source(ev, source_text)
                if not ev_ok:
                    invalid_reasons.append(f"「{c.label}」编造或缺失原文引文({ev!r})，整份评审作废")
                    status = "fail"
                    miss = f"引文不在原文中，「{c.label}」按不过处理"
                else:
                    status = "pass"
            else:
                if ev:
                    ev_ok = verify_evidence_in_source(ev, source_text)
                    if not ev_ok:
                        invalid_reasons.append(f"「{c.label}」fail 引文不在原文中({ev!r})，整份评审作废")
                else:
                    ev_ok = True
                status = "fail"
                miss = miss or f"未通过「{c.label}」：{c.fail_rule}"

        vetoed = False
        if c.id in vetoes:
            m_ev, m_miss = vetoes[c.id]
            status = "fail"
            vetoed = True
            if m_ev:
                ev = m_ev
                ev_ok = verify_evidence_in_source(m_ev, source_text)
            miss = m_miss

        items_out.append(
            {
                "id": c.id,
                "label": c.label,
                "status": status,
                "evidence": ev,
                "evidence_verified": ev_ok,
                "missing": miss if status == "fail" else "",
                "vetoed_by_mechanical": vetoed,
            }
        )

    review_valid = len(invalid_reasons) == 0
    failed = [x for x in items_out if x["status"] != "pass"]
    passed = review_valid and len(failed) == 0
    missing_list = list(invalid_reasons)
    for x in failed:
        line = f"{x['label']}：{x['missing']}"
        if line not in missing_list:
            missing_list.append(line)

    return {
        "stage": stage,
        "passed": passed,
        "review_valid": review_valid,
        "invalid_reasons": invalid_reasons,
        "items": items_out,
        "failed_items": failed,
        "missing_list": missing_list,
    }


LLMCallable = Callable[[List[Dict[str, str]], Dict[str, Any]], Awaitable[str]]


async def run_focused_pilot(
    stage: str,
    facts: Dict[str, Any],
    call_fn: LLMCallable,
    *,
    max_rewrites: int = DEFAULT_MAX_REWRITES,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> Dict[str, Any]:
    """执行推理模型聚焦试点闭环（瘦身生成 → 独立评审+证据校验 → 定向重写上限 → 降级收口）。

    返回完整可审计指标：output_text、candidates(书名)、verdict、passed、degraded、
    degraded_reasons、llm_calls、rewrite_count、elapsed_s、history。
    """
    t0 = time.perf_counter()
    llm_calls = 0
    directive = ""
    no_cp = bool(facts.get("no_cp"))
    history: List[Dict[str, Any]] = []
    last_text = ""
    last_candidates: List[str] = []
    last_verdict: Dict[str, Any] = {}

    for attempt in range(max(0, max_rewrites) + 1):
        gen_msgs = build_focused_generation_messages(stage, facts, missing_directive=directive)
        gen_kwargs = {
            "reasoning_effort": reasoning_effort,
            # 实测 agnes-3.0-flash 即使 reasoning_effort=low 仍会先消耗 1000-2500 reasoning_tokens，
            # max_tokens 低于 2000 会把额度全耗在思考链里导致 content=""，必须给足思考+正文总预算。
            "max_tokens": 4096,
            "temperature": 0.65 if stage == "title" else 0.7,
        }
        raw_gen = await call_fn(gen_msgs, gen_kwargs)
        llm_calls += 1
        cleaned = strip_thinking_blocks(raw_gen)

        if stage == "title":
            cands = parse_title_candidates(cleaned)
            last_candidates = cands
            # 先过 0-token 机械硬否决，挑出干净候选进独立评审（最多评前 3 条控成本）
            surviving = [t for t in cands if not mechanical_hard_vetoes("title", t, no_cp=no_cp)]
            to_review = surviving[:3] if surviving else (cands[:1] if cands else [""])
            best_text = to_review[0]
            best_verdict: Dict[str, Any] = {}
            for cand in to_review:
                if not cand:
                    v = verify_independent_review("title", None, "", no_cp=no_cp)
                else:
                    rev_msgs = build_independent_review_messages("title", cand, facts)
                    raw_rev = await call_fn(
                        rev_msgs,
                        {"reasoning_effort": "low", "max_tokens": 3500, "temperature": 0.1},
                    )
                    llm_calls += 1
                    v = verify_independent_review("title", raw_rev, cand, no_cp=no_cp)
                best_text, best_verdict = cand, v
                if v["passed"]:
                    break
            candidate_text, verdict = best_text, best_verdict
        else:
            candidate_text = cleaned
            # 0-token 机械硬否决命中（如思考稿泄漏/截断/楔子）直接省掉一次评审调用，立刻进入定向重写
            mech = mechanical_hard_vetoes(stage, candidate_text, no_cp=no_cp)
            if mech:
                verdict = verify_independent_review(
                    stage,
                    {"stage": stage, "items": [{"id": c.id, "status": "fail", "evidence": "", "missing": c.fail_rule} for c in STAGE_CRITERIA[stage]]},
                    candidate_text,
                    no_cp=no_cp,
                )
            else:
                rev_msgs = build_independent_review_messages(stage, candidate_text, facts)
                raw_rev = await call_fn(
                    rev_msgs,
                    {"reasoning_effort": "low", "max_tokens": 3500, "temperature": 0.1},
                )
                llm_calls += 1
                verdict = verify_independent_review(stage, raw_rev, candidate_text, no_cp=no_cp)

        last_text, last_verdict = candidate_text, verdict
        history.append(
            {
                "attempt": attempt,
                "passed": verdict["passed"],
                "review_valid": verdict["review_valid"],
                "missing_list": list(verdict["missing_list"]),
            }
        )
        if verdict["passed"]:
            return {
                "stage": stage,
                "passed": True,
                "degraded": False,
                "degraded_reasons": [],
                "output_text": candidate_text,
                "candidates": last_candidates,
                "verdict": verdict,
                "rewrite_count": attempt,
                "llm_calls": llm_calls,
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "history": history,
            }
        directive = "\n".join(f"- {m}" for m in verdict["missing_list"][:5])

    return {
        "stage": stage,
        "passed": False,
        "degraded": True,
        "degraded_reasons": list(last_verdict.get("missing_list") or ["耗尽定向重写次数仍未过硬门槛"]),
        "output_text": last_text,
        "candidates": last_candidates,
        "verdict": last_verdict,
        "rewrite_count": max(0, max_rewrites),
        "llm_calls": llm_calls,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "history": history,
    }


async def run_short_section_pilot(
    *,
    title: str,
    genre: str,
    premise: str,
    sec_idx: int,
    total_sections: int,
    beat: str,
    call_fn: LLMCallable,
    target_words: int = 1200,
    prev_tail: str = "",
    max_rewrites: int = 2,
) -> Dict[str, Any]:
    """短篇单节正文两步法试点：先 4 行动作骨架 → 按骨架写正文 → 泄漏/截断硬守卫 + 定向重写。"""
    t0 = time.perf_counter()
    llm_calls = 0

    skel_msgs = build_short_section_skeleton_messages(
        title=title, genre=genre, premise=premise,
        sec_idx=sec_idx, total_sections=total_sections, beat=beat, prev_tail=prev_tail,
    )
    raw_skel = await call_fn(skel_msgs, {"reasoning_effort": "low", "max_tokens": 2500, "temperature": 0.5})
    llm_calls += 1
    skeleton = strip_thinking_blocks(raw_skel)

    rewrite_reason = ""
    last_text = ""
    last_issues: List[str] = []
    for attempt in range(max(0, max_rewrites) + 1):
        prose_msgs = build_short_section_prose_messages(
            title=title, genre=genre, skeleton=skeleton,
            sec_idx=sec_idx, total_sections=total_sections,
            target_words=target_words, prev_tail=prev_tail,
            rewrite_reason=rewrite_reason,
        )
        raw_prose = await call_fn(
            prose_msgs,
            {"reasoning_effort": "low", "max_tokens": 6000, "temperature": 0.72},
        )
        llm_calls += 1
        cleaned, issues = check_prose_section_guard(raw_prose, target_words=target_words)
        last_text, last_issues = cleaned, issues
        if not issues:
            return {
                "passed": True,
                "degraded": False,
                "issues": [],
                "skeleton": skeleton,
                "content": cleaned,
                "word_count": len(re.sub(r"\s+", "", cleaned)),
                "rewrite_count": attempt,
                "llm_calls": llm_calls,
                "elapsed_s": round(time.perf_counter() - t0, 2),
            }
        rewrite_reason = "；".join(issues)

    return {
        "passed": False,
        "degraded": True,
        "issues": last_issues,
        "skeleton": skeleton,
        "content": last_text,
        "word_count": len(re.sub(r"\s+", "", last_text)),
        "rewrite_count": max(0, max_rewrites),
        "llm_calls": llm_calls,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
