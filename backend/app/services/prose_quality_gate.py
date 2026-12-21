# -*- coding: utf-8 -*-
"""正文质检门（短篇成稿 + 批量连写共用）。

病根（2026-12-20 创作链路核查 P0）：短篇奇数节整节是模型思考/规划稿，
照单全收报 8/8 假完成；目标 12000 字出 28941 字不校验；节拍抽样抽掉
付费卡点节；批量连写目标 2200 字出 1145 字半句截断、指令未兑现仍报
completed。本模块只做确定性机械校验：思考识别/剥离、正文有效性、
字数偏差、半句截断、指令兑现、节拍必选。issues 分 blocking（不得
计入完成/进成稿）与 degrading（可保留草稿但状态必须明示降级）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

BLOCKING_CODES = {"empty", "thinking_only", "thinking_leak", "too_short_body",
                  "json_pollution", "truncated_extreme", "word_count_extreme"}

_META_LINE_RES = [
    re.compile(r"^用户(要求|让我|希望我|的意思是)"),
    re.compile(r"^让我(仔细|先|重新)?(分析|构思|梳理|规划|想想|理解|开始写)"),
    re.compile(r"^让我(写|改)[：:，,。]?\s*$"),
    re.compile(r"^(我需要先|我来分析|我先分析|先分析|分析要求|思考过程|构思如下|规划如下|以下是我的(分析|构思|规划))"),
    re.compile(r"^\*\*[^*]{1,40}\*\*\s*[：:]"),
    re.compile(r"^#{1,6}\s+\S"),
    re.compile(r"^(节拍目标|核心场景|排版要求|文风铁律|场景\s*\d+|段落\s*\d+|结构规划|大纲规划|写作要求|注意事项|注意)[：:（(]"),
    re.compile(r"^(开篇|场景\d+|收束|结尾钩子|高潮|反转点)[（(][^）)]*字[）)]"),
    re.compile(r"^(等等|不对|哦不)[，,].*(让我|改|违反|重写)"),
    re.compile(r"^(JSON\s*合法|直接输出结果)"),
    re.compile(r"目标(净)?字数(约|是|为)?\s*\d+"),
    re.compile(r"(约|大概)\s*\d+\s*[-~～]\s*\d+\s*字"),
    re.compile(r"段落\s*\d+\s*[：:].*=\s*约?\s*\d+\s*字"),
    re.compile(r"(节拍目标|从大纲|看大纲|按照大纲|development_stages)"),
    re.compile(r"^(所以)?第\s*\d+\s*节(是|开头|节拍|对应|共|，|。)"),
    re.compile(r"^(上一节结尾|上一节|核心内容|核心冲突|本节|这一节|接下来我|现在开始写|让我加入|让我重新看|让我再)"),
    re.compile(r"^\d+[.、]\s*(这是第|第\s*\d+\s*节|看大纲)"),
    re.compile(r"[-~～]\s*\d+\s*$"),
    re.compile(r"^好的[，,].*(以下|开始|让我)"),
    re.compile(r"^以下是(本节|正文|第)"),
    # 线C复核补强（fix2），与前端 shortDraftQuality.ts 同口径；
    # 2026-12-20 复测发现后端此段丢失、前端镜像仍在，按镜像恢复。
    re.compile(r"^\s*[+\-]?\d+\s*(?:[+\-=]\s*\d+\s*)+$"),
    re.compile(r"^\s*[+\-]\d+\s*$"),
    re.compile(r"^(let me|i need to|i should|the user (wants|asked)|first,? i|now i (will|need)|okay,? (let|so))\b", re.I),
    re.compile(r"^(【|\[|\(|（)\s*(思考|推理|规划|构思|分析)"),
    re.compile(r"^(思考|推理|规划|构思)\s*[：:]"),
    re.compile(r"(这一节|本节|这一章|本章)[^。\n]{0,20}?(要让读者|让读者|付费卡点|钩子留|反转点)"),
    re.compile(r"^(为了|为)(制造|营造|留住|埋)[^。\n]{0,16}?(钩子|卡点|悬念|伏笔|反转)[，,]?我(安排|让|写)"),
    re.compile(r"^我(安排|设计)(他|她|主角|这一节|本节|这里)"),
    re.compile(r"（[^）]{0,30}?(埋伏笔|后面回收|后文回收|这里.*钩子|付费卡点)[^）]{0,20}?）"),
    re.compile(r"(max_tokens|reasoning_effort|temperature\s*=|system\s*prompt|系统提示词)"),
    re.compile(r"^```"),
    re.compile(r'^\s*[{\[]\s*"(content|section|beat|word_count|issues|title|text)"\s*:'),
    re.compile(r'"(content|word_count|valid_sections|quality_status)"\s*:'),
    re.compile(r"让我(数|算|检查|核对).{0,8}字数|字数(大约|约|大概)\s*\d+|需要再(扩充|扩写|补写)"),
    re.compile(r"\b(let me think|i need to write|the user wants)\b", re.I),
]
_DISCIPLINE_ECHO = ("不写排比", "升华总结", "对话带潜台词", "竖屏短段", "白描动作",
                    "不堆形容词", "结尾留钩子", "完整句收尾", "第一人称我写",
                    "纯小说正文", "禁止思考", "净字数")
_JSON_POLLUTION_RES = [
    re.compile(r"```\s*(json|JSON)?"),
    re.compile(r'^\s*[{\[]\s*"(content|section|beat|word_count|issues|title|text)"\s*:', re.M),
    re.compile(r'"(content|word_count|valid_sections|quality_status|thinking_markers)"\s*:\s*["\d\[{]'),
]
_EXPLICIT_THINK_RE = re.compile(
    r"(【|\[|\(|（)\s*(思考|推理|规划|构思)\s*(】|\]|\)|）|[：:])"
    r"|\b(let me think|the user wants|i need to write)\b", re.I)
_BULLET_RE = re.compile(r"^\s*[-*•]\s+")
_BULLET_PLAN_KEYWORDS = (
    "字", "排版", "第一人称", "章节头", "纯小说", "严禁", "单段", "钩子",
    "场景", "节拍", "对白", "对话", "不要", "不能", "必须", "注意",
)
_SEPARATOR_RE = re.compile(r"^\s*(---+|\*\*\*+|___+)\s*$")
_THINK_BLOCK_RE = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TERMINAL_CHARS = set("。！？…”’」』）】…—~.!?\"')]")
_TRUNCATED_END_CHARS = set("，、；：,;:·")


def net_words(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _is_meta_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if _SEPARATOR_RE.match(s):
        return True
    if sum(1 for k in _DISCIPLINE_ECHO if k in s) >= 2:
        return True
    if any(rx.search(s) for rx in _META_LINE_RES):
        return True
    if _BULLET_RE.match(s) and any(k in s for k in _BULLET_PLAN_KEYWORDS):
        return True
    return False


def _is_self_correction(line: str) -> bool:
    return bool(re.match(r"^(等等|不对|哦不)[，,].*(让我|改|违反|重写)", line.strip()))


def strip_thinking(text: str) -> Dict[str, Any]:
    """剥离思考/规划稿。开头规划块整块丢弃找正文起点；正文中间散落
    规划段逐段删，自我纠正段连同被否定的上一段一起删；纯规划稿返回
    content 为空、thinking_only=True。"""
    raw = _THINK_BLOCK_RE.sub("", str(text or ""))
    # 未闭合 <think>：整尾都是思考稿，丢弃（不救回尾巴当正文）
    raw = re.sub(r"<(think|thinking|reasoning)>.*", "", raw,
                 flags=re.IGNORECASE | re.DOTALL).strip()
    if not raw:
        return {"content": "", "removed_ratio": 1.0, "markers": 0,
                "body_markers": 0, "thinking_only": True}
    raw_words = max(1, net_words(raw))
    lines = raw.splitlines()
    nonempty = [(i, ln) for i, ln in enumerate(lines) if ln.strip()]
    markers = sum(1 for _, ln in nonempty if _is_meta_line(ln))
    start = 0
    if nonempty and _is_meta_line(nonempty[0][1]):
        start = None
        for pos, (i, ln) in enumerate(nonempty):
            if _SEPARATOR_RE.match(ln.strip()):
                if pos + 1 < len(nonempty):
                    start = nonempty[pos + 1][0]
                    break
                continue
            if _is_meta_line(ln) or _BULLET_RE.match(ln.strip()) or re.match(r'^\d+[.、]\s', ln.strip()):
                continue
            if len(ln.strip()) < 8:
                continue
            following = nonempty[pos:pos + 10]
            meta_ratio = sum(1 for _, l in following if _is_meta_line(l)) / max(1, len(following))
            if meta_ratio < 0.3:
                start = i
                break
        if start is None:
            return {"content": "", "removed_ratio": 1.0, "markers": markers,
                    "body_markers": markers, "thinking_only": True}
    body = "\n".join(lines[start:]).strip()
    body_markers = sum(
        1 for ln in lines[start:]
        if ln.strip() and not _SEPARATOR_RE.match(ln.strip())
        and (_is_meta_line(ln) or (_BULLET_RE.match(ln.strip())
             and any(k in ln for k in _BULLET_PLAN_KEYWORDS))))
    paras = re.split(r"\n\s*\n", body)
    kept: List[str] = []
    for para in paras:
        p = para.strip()
        if not p:
            continue
        plines = [ln for ln in p.splitlines() if ln.strip()]
        if any(_is_self_correction(ln) for ln in plines):
            if kept:
                kept.pop()
            continue
        meta_lines = sum(1 for ln in plines if _is_meta_line(ln) or _BULLET_RE.match(ln.strip()))
        if plines and meta_lines == len(plines):
            continue
        if plines and meta_lines >= 2 and meta_lines / len(plines) >= 0.5:
            rest = [ln for ln in plines if not _is_meta_line(ln)]
            if rest and net_words("\n".join(rest)) >= 20:
                kept.append("\n".join(rest))
            continue
        kept.append(p)
    content = "\n\n".join(kept).strip()
    removed_ratio = 1.0 - net_words(content) / raw_words
    return {
        "content": content,
        "removed_ratio": round(max(0.0, removed_ratio), 3),
        "markers": markers,
        "body_markers": body_markers,
        "thinking_only": not content,
    }


def _issue(code: str, message: str) -> Dict[str, str]:
    return {"code": code, "message": message,
        "severity": "blocking" if code in BLOCKING_CODES else "degrading"}


_STYLE_CLAUSE_WORDS = (
    "爽点前置", "对话推进", "章末钩子", "节奏", "文风", "排版", "钩子",
    "短句", "长句", "第一人称", "第三人称", "视角", "不要注水", "紧凑",
)
_CLAUSE_SPLIT_RE = re.compile(r"[，。；;、\n]+")
_CLAUSE_PREFIX_RE = re.compile(
    r"^(接第?\s*\d+\s*章|本章|这一章|请|必须|一定要|务必|要写到|写出|安排|兑现|章末|结尾|开头)[：:，,]?\s*"
)


def _bigrams(s: str) -> set:
    s = re.sub(r"[\s，。；：、！？“”‘’「」『』（）()《》…—·,.!?;:\"']", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def instruction_missing_clauses(instruction: str, body: str) -> List[str]:
    """指令中未在正文兑现的剧情子句（标题不算）。子句与正文汉字
    二元组覆盖率 <0.2 视为未兑现；风格子句不要求字面出现。"""
    text = str(instruction or "").strip()
    if not text:
        return []
    body_grams = _bigrams(body)
    missing: List[str] = []
    plot_clauses = 0
    for raw_clause in _CLAUSE_SPLIT_RE.split(text):
        clause = _CLAUSE_PREFIX_RE.sub("", raw_clause.strip()).strip("：: ")
        if len(clause) < 4:
            continue
        if len(clause) <= 8 and any(w in clause for w in _STYLE_CLAUSE_WORDS):
            continue
        grams = _bigrams(clause)
        if len(grams) < 3:
            continue
        plot_clauses += 1
        covered = len(grams & body_grams) / len(grams)
        if covered < 0.2:
            missing.append(clause)
    if plot_clauses == 0:
        return []
    if plot_clauses == 1 or len(missing) * 2 > plot_clauses:
        return missing
    return [c for c in missing if len(_bigrams(c) & body_grams) == 0]


def validate_prose(
    text: str,
    target_words: int = 0,
    *,
    min_ratio: float = 0.45,
    max_ratio: float = 1.7,
    instruction: str = "",
    min_body_words: int = 200,
    payoff_promise: str = "",
    protagonist: str = "",
) -> Dict[str, Any]:
    """校验一段生成正文，返回清洗后正文 + issues + ok/blocking。"""
    stripped = strip_thinking(text)
    content = stripped["content"]
    issues: List[Dict[str, str]] = []
    words = net_words(content)
    if not str(text or "").strip():
        issues.append(_issue("empty", "模型返回为空"))
    elif _EXPLICIT_THINK_RE.search(str(text or "")):
        issues.append(_issue("thinking_leak", "输出含显式思考标记，整节拦截重写"))
    elif any(rx.search(str(text or "")) for rx in _JSON_POLLUTION_RES):
        issues.append(_issue("json_pollution",
                             "输出含 JSON/代码围栏污染，不是纯小说正文，整节拦截重写"))
    elif stripped["thinking_only"] or not content:
        issues.append(_issue("thinking_only", "整段是模型思考/规划稿，没有可用的小说正文"))
    else:
        if stripped["markers"] >= 3 and stripped["removed_ratio"] >= 0.5:
            issues.append(_issue(
                "thinking_stripped",
                f"已剥离思考/规划稿（占原文约 {int(stripped['removed_ratio'] * 100)}%），请复核本节正文完整性"))
        residual = [ln for ln in content.splitlines() if ln.strip() and _is_meta_line(ln)]
        if stripped.get("body_markers", 0) > 0:
            issues.append(_issue(
                "thinking_leak",
                f"正文区混入 {stripped['body_markers']} 处思考/元叙述标记，整节拦截重写"))
        elif len(residual) >= 1:
            issues.append(_issue("thinking_leak", f"正文仍残留 {len(residual)} 行思考/规划稿，未能剥净"))
        elif stripped["markers"] >= 4:
            # 思考与正文多段交织（如规划→草稿→再规划→定稿）时机械剥离
            # 不可靠，救回的文本仍可能混着规划句：整节拦截重写，不冒险进成稿。
            issues.append(_issue(
                "thinking_leak",
                f"输出含 {stripped['markers']} 处思考/规划标记且与正文交织，整节拦截重写"))
        if words < min_body_words:
            issues.append(_issue("too_short_body", f"正文仅 {words} 字，不构成完整一节/一章"))
        tail = content.rstrip()
        if tail:
            last = tail[-1]
            if last in _TRUNCATED_END_CHARS or last not in _TERMINAL_CHARS:
                _ratio0 = words / target_words if target_words else 0
                issues.append(_issue(
                    "truncated_extreme" if _ratio0 > 1.7 else "truncated",
                    f"正文疑似半句截断（结尾「…{tail[-12:]}」无终止标点）"))
        if target_words and target_words > 0:
            ratio = words / target_words
            if ratio < min_ratio:
                issues.append(_issue(
                    "word_count_low",
                    f"字数严重不足：目标约 {target_words} 字，实际 {words} 字（{int(ratio * 100)}%）"))
            elif ratio > max_ratio:
                issues.append(_issue(
                    "word_count_extreme" if ratio > 2 else "word_count_high",
                    f"字数严重超标：目标约 {target_words} 字，实际 {words} 字（{ratio:.1f} 倍）"))
        if payoff_promise or protagonist:
            try:
                from app.core.wangwen_checks import check_payoff_ledger
                _ledger = check_payoff_ledger(
                    "", [{"number": 1, "text": content}], protagonist=protagonist)
            except Exception:
                _ledger = []
            for _it in _ledger:
                issues.append(_issue("payoff_ledger", _it.get("evidence") or _it.get("rule", "")))
            if payoff_promise:
                _settle = ("清算", "打脸", "赔偿", "赔钱", "道歉", "认错", "下跪",
                           "被开除", "被抓", "曝光", "反杀", "回报", "到账")
                if not any(k in content for k in _settle):
                    issues.append(_issue(
                        "payoff_missing",
                        f"承诺的爽点「{payoff_promise[:40]}」正文无结算落地（对手代价/主角回报），降级重写"))
        missing = instruction_missing_clauses(instruction, content)
        if missing:
            issues.append(_issue("instruction_missing", "作者指令未在正文兑现：" + "；".join(missing[:4])))
    blocking = any(i["severity"] == "blocking" for i in issues)
    return {
        "ok": not issues,
        "blocking": blocking,
        "content": content,
        "words": words,
        "target_words": int(target_words or 0),
        "ratio": round(words / target_words, 3) if target_words else None,
        "issues": issues,
        "thinking_removed_ratio": stripped["removed_ratio"],
        "thinking_markers": stripped["markers"],
    }


_PAYWALL_RE = re.compile(r"付费卡点|第一重.*反转|中段.*反转")


def select_short_beats(beat_names: Sequence[str], total_sections: int) -> List[str]:
    """节数少于内置节拍数时抽样：首节、付费卡点节、末节必选，其余
    均匀补齐。旧均匀抽样 12 选 8 恰好抽掉付费卡点节。"""
    beats = list(beat_names)
    n = len(beats)
    total = max(1, int(total_sections))
    if total >= n:
        return beats + [f"推进与反转（第 {i} 节）" for i in range(n + 1, total + 1)]
    mandatory = {0, n - 1}
    for i, name in enumerate(beats):
        if _PAYWALL_RE.search(str(name)):
            mandatory.add(i)
            break
    idx = sorted({round(i * (n - 1) / max(1, total - 1)) for i in range(total)})
    for must in sorted(mandatory):
        if must in idx:
            continue
        candidates = [j for j in idx if j not in mandatory]
        if not candidates:
            break
        nearest = min(candidates, key=lambda j: (abs(j - must), j))
        idx[idx.index(nearest)] = must
        idx = sorted(set(idx))
    while len(idx) < total:
        for cand in range(n):
            if cand not in idx:
                idx.append(cand)
                break
        idx = sorted(set(idx))
    return [beats[i] for i in idx[:total]]


def word_deviation_issue(total_words: int, target_words: int,
        tolerance: float = 0.35) -> Optional[Dict[str, str]]:
    """全篇字数与目标偏差超容忍带时返回 degrading issue。"""
    if not target_words or target_words <= 0:
        return None
    ratio = total_words / target_words
    if abs(ratio - 1.0) <= tolerance:
        return None
    return _issue(
        "total_word_deviation",
        f"全篇字数与目标偏差过大：目标 {target_words} 字，实际 {total_words} 字（{ratio:.1f} 倍），不能按达标成稿上报")


# ---------- 对话开篇/章节字数机械核（2026-12-20 B线） ----------
# 病根：对话里模型宣称「每章约1800-2200字」实际三章合计约1500汉字；
# 改稿宣称「约1900汉字」实际仍未达1800。模型报的字数不可信，必须机械数。
# 口径：宣称「汉字」按汉字数核；宣称「字/字符」按净字数（去空白，含标点，
# 与 net_words/编辑器 word_count 同口径）核。容忍带 ±15%（约数宣称的合理误差），
# 超出即判宣称与实际不符，由调用方拦截明示（附机械核注脚），不许静默放行。

_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_CHAPTER_HEAD_RE = re.compile(
    r"(?m)^#{0,3}\s*(第[一二三四五六七八九十百\d]+章[^\n]{0,30})$"
)
# 汇报/自检段标题：章节正文到此为止，后面的汇报文字不算正文字数
_REPORT_HEAD_RE = re.compile(
    r"(?m)^#{1,3}\s*(执行结果汇报|字数核对|自查|自检|提问卡|下一步|汇报)[^\n]*$"
)
_RANGE_CLAIM_RE = re.compile(
    r"每章[^0-9]{0,6}(\d{3,5})\s*[-~～—–]\s*(\d{3,5})\s*(汉字|字|字符)"
)
_SINGLE_CLAIM_RES = (
    # 「扩到约 1900 汉字」「正文汉字约 1900」「约1900字」
    re.compile(r"(?:扩到|写到|达到|共|合计|正文汉字|汉字实数|字数)[^0-9]{0,8}约?\s*(\d{3,5})\s*(汉字|字|字符)?"),
    re.compile(r"约\s*(\d{3,5})\s*(汉字|字符)"),
    re.compile(r"每章约\s*(\d{3,5})\s*(汉字|字|字符)"),
    # 「本章约 2000 字，已达标」——模型最常见的单章宣称口径，此前漏解析
    re.compile(r"(?:本章|这章|单章|一章)[^0-9]{0,8}约\s*(\d{3,5})\s*(汉字|字|字符)"),
)
_USER_TARGET_RES = (
    re.compile(r"每章[^0-9]{0,6}(\d{3,5})\s*[-~～—–]\s*(\d{3,5})\s*(汉字|字|字符)"),
    re.compile(r"每章约\s*(\d{3,5})\s*(汉字|字|字符)"),
    re.compile(r"(?:一章|单章|本章|这章|第三章|第\d+章)[^0-9]{0,10}(\d{3,5})\s*(汉字|字|字符)"),
)


def han_count(text: str) -> int:
    return len(_HAN_RE.findall(str(text or "")))


def split_chapter_bodies(answer: str) -> List[Dict[str, Any]]:
    """按「第N章」标题切正文；汇报段之后不算正文。无标题返回空表。"""
    text = str(answer or "")
    heads = list(_CHAPTER_HEAD_RE.finditer(text))
    if not heads:
        return []
    # 同一章重复标题（如「第三章（改稿后全文）」+「第三章 摊账」）只留最后一个
    dedup: List[Any] = []
    for h in heads:
        title = h.group(1).strip()
        key = re.match(r"第[一二三四五六七八九十百\d]+章", title).group(0)  # type: ignore[union-attr]
        if dedup and dedup[-1][0] == key and h.start() - dedup[-1][1].end() < 80:
            dedup[-1] = (key, h)
        else:
            dedup.append((key, h))
    report = _REPORT_HEAD_RE.search(text, dedup[-1][1].end())
    end_all = report.start() if report else len(text)
    chapters: List[Dict[str, Any]] = []
    for i, (_key, h) in enumerate(dedup):
        start = h.end()
        end = dedup[i + 1][1].start() if i + 1 < len(dedup) else end_all
        body = text[start:end].strip().strip("-").strip()
        chapters.append({
            "title": h.group(1).strip(),
            "han": han_count(body),
            "net_words": net_words(body),
        })
    return chapters


def _parse_claim(user_message: str, answer: str) -> Optional[Dict[str, Any]]:
    """解析字数宣称/目标：优先回答里的宣称，其次用户给的目标。"""
    for source, text in (("answer", answer), ("user", user_message)):
        m = _RANGE_CLAIM_RE.search(text or "")
        if m:
            return {"source": source, "per_chapter": True,
                    "low": int(m.group(1)), "high": int(m.group(2)),
                    "unit": m.group(3), "raw": m.group(0)}
    # 回答里的单值宣称（扩到约1900汉字）——只在回答确有章节正文时才核，
    # 避免把讨论字数的普通对话误判（调用方已保证有章节标题才进这里）。
    for rx in _SINGLE_CLAIM_RES:
        m = rx.search(answer or "")
        if m and int(m.group(1)) >= 500:
            unit = m.group(2) or "字"
            return {"source": "answer", "per_chapter": True,
                    "low": int(m.group(1)), "high": int(m.group(1)),
                    "unit": unit, "raw": m.group(0)}
    for rx in _USER_TARGET_RES:
        m = rx.search(user_message or "")
        if m:
            groups = [g for g in m.groups() if g]
            if len(groups) >= 3 and str(groups[0]).isdigit() and str(groups[1]).isdigit():
                return {"source": "user", "per_chapter": True,
                        "low": int(groups[0]), "high": int(groups[1]),
                        "unit": groups[2], "raw": m.group(0)}
            return {"source": "user", "per_chapter": True,
                    "low": int(groups[0]), "high": int(groups[0]),
                    "unit": groups[1] if len(groups) > 1 else "字",
                    "raw": m.group(0)}
    return None


def check_chapter_word_claim(user_message: str, answer: str,
                             tolerance: float = 0.15) -> Dict[str, Any]:
    """机械核对章节字数宣称。返回 applicable/ok/chapters/claim/issues/message。

    applicable=False：回答里没有章节正文，或没有任何字数宣称/目标——不核。
    ok=False：至少一章实际字数落在宣称带 ±tolerance 之外。
    """
    chapters = split_chapter_bodies(answer)
    if not chapters:
        return {"applicable": False, "ok": True, "chapters": [],
                "claim": None, "issues": [], "message": ""}
    claim = _parse_claim(user_message, answer)
    if not claim:
        return {"applicable": False, "ok": True, "chapters": chapters,
                "claim": None, "issues": [], "message": ""}
    unit = claim["unit"]
    key = "han" if unit == "汉字" else "net_words"
    low_bound = claim["low"] * (1 - tolerance)
    high_bound = claim["high"] * (1 + tolerance)
    issues: List[str] = []
    for ch in chapters:
        actual = int(ch[key])
        if actual < low_bound or actual > high_bound:
            issues.append(
                f"「{ch['title']}」实际{unit} {actual}（汉字 {ch['han']} / 净字数 {ch['net_words']}），"
                f"宣称/目标每章 {claim['low']}"
                + (f"-{claim['high']}" if claim["high"] != claim["low"] else "")
                + f" {unit}，超出 ±{int(tolerance * 100)}% 容忍带"
            )
    total_han = sum(int(c["han"]) for c in chapters)
    total_net = sum(int(c["net_words"]) for c in chapters)
    if issues:
        message = (
            "字数机械核未达标：" + "；".join(issues)
            + f"。{len(chapters)} 章合计汉字 {total_han} / 净字数 {total_net}。"
            "上文的字数宣称与实际不符，以本机械计数为准，未达标不得按达标上报；"
            "需要补足字数时请明确说「补到目标字数」再续写。"
        )
    else:
        message = (
            f"字数机械核达标：{len(chapters)} 章合计汉字 {total_han} / 净字数 {total_net}，"
            f"每章落在宣称 {claim['low']}"
            + (f"-{claim['high']}" if claim["high"] != claim["low"] else "")
            + f" {unit} 的容忍带内。"
        )
    return {"applicable": True, "ok": not issues, "chapters": chapters,
            "claim": claim, "issues": issues, "message": message,
            "total_han": total_han, "total_net_words": total_net}
