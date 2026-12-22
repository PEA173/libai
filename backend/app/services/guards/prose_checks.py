"""可判定正文检查（自写词表，只借公开方法思路）。

机械查与模型自评严格分开：本模块全部是机械查，结论带证据位置；
防御性解释的语义部分只标「需模型/人工复核」，不冒充已判定。
"""
from __future__ import annotations

import re
import statistics
from typing import Any

# 神态/气氛/连接词套话（自写扩充，非任何博主词表）
CLICHE_LEXICON: dict[str, list[str]] = {
    "神态": ["嘴角勾起", "嘴角上扬", "嘴角微扬", "眸光一闪", "眼神一凛", "目光一凝",
             "瞳孔一缩", "眉头一皱", "眉心微蹙", "深吸一口气", "深深吸了口气",
             "喉结滚动", "指尖微颤", "脸色一变", "面色微变", "眼底闪过", "唇角微勾"],
    "气氛": ["空气仿佛凝固", "空气凝固", "时间仿佛静止", "气氛陡然", "寂静得可怕",
             "落针可闻", "寒意涌上", "冷汗直冒", "心头一震", "心中一凛", "不寒而栗",
             "压迫感扑面", "威压如山", "杀意凛然"],
    "连接": ["与此同时", "就在这时", "话音刚落", "紧接着", "下一刻", "刹那间",
             "一时间", "不知为何", "冥冥之中", "仿佛在诉说", "似乎在预示"],
    "总结腔": ["总而言之", "毫无疑问", "不言而喻", "可想而知", "显而易见",
               "这意味着", "也就是说", "换句话说"],
}

# 红线词扫描（通用敏感类别示例词，命中只提示人工复核，不宣称平台规则）
REDLINE_WORDS = ["自杀教程", "制毒", "贩毒", "枪支买卖", "爆炸物制作",
                 "未成年色情", "儿童色情", "强奸描写", "赌博网站", "洗钱教程"]

EXPLAIN_MARKERS = ["因为", "之所以", "原因是", "也就是说", "这意味着", "换句话说",
                   "要知道", "事实上", "实际上", "规则是", "原理是", "之所以如此"]
CONFLICT_MARKERS = ["动手", "出手", "打脸", "反击", "质问", "怒喝", "拔剑", "开战",
                    "翻脸", "摊牌", "揭穿", "对峙", "冲突", "挑衅"]


def _evidence(text: str, pos: int, span: int = 18) -> dict[str, Any]:
    return {"pos": pos, "quote": text[max(0, pos - 6):pos + span].replace("\n", " ")}


def check_cliche_density(text: str) -> dict[str, Any]:
    """套话密度：每 2000 字计数。<=2 过，2-3 警告，>3 不过。"""
    hits: list[dict[str, Any]] = []
    for cat, words in CLICHE_LEXICON.items():
        for w in words:
            for m in re.finditer(re.escape(w), text):
                hits.append({"word": w, "category": cat, **_evidence(text, m.start())})
    hits.sort(key=lambda h: h["pos"])
    chars = max(len(re.sub(r"\s", "", text)), 1)
    per2000 = round(len(hits) * 2000 / chars, 2)
    status = "pass" if per2000 <= 2 else ("warning" if per2000 <= 3 else "fail")
    return {"check": "cliche_density", "kind": "mechanical", "status": status,
            "count": len(hits), "chars": chars, "per_2000": per2000,
            "threshold": "每2000字<=2过，>3不过",
            "evidence": hits[:12],
            "fix": "神态/气氛套话改具体动作推进；连接词删减" if status != "pass" else ""}


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[。！？!?…]+|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) >= 2]


def check_sentence_rhythm(text: str) -> dict[str, Any]:
    """句长起伏：变异系数 + 连续等长句段。句数<12 不判定（明示）。"""
    sents = _sentences(text)
    lens = [len(s) for s in sents]
    if len(lens) < 12:
        return {"check": "sentence_rhythm", "kind": "mechanical", "status": "insufficient",
                "sentences": len(lens), "note": "句数不足12，不判定"}
    mean = statistics.mean(lens)
    cv = round(statistics.pstdev(lens) / mean, 3) if mean else 0
    runs, run = [], 1
    for i in range(1, len(lens)):
        if abs(lens[i] - lens[i - 1]) <= max(3, lens[i - 1] * 0.2):
            run += 1
        else:
            if run >= 5:
                runs.append({"start_sentence": i - run, "length": run})
            run = 1
    if run >= 5:
        runs.append({"start_sentence": len(lens) - run, "length": run})
    short_ratio = round(sum(1 for x in lens if x <= 12) / len(lens), 3)
    status = "pass" if cv >= 0.45 and not runs else ("warning" if cv >= 0.32 else "fail")
    return {"check": "sentence_rhythm", "kind": "mechanical", "status": status,
            "sentences": len(lens), "mean_len": round(mean, 1), "cv": cv,
            "short_ratio": short_ratio, "equal_length_runs": runs[:5],
            "threshold": "句长变异系数>=0.45且无连续5句等长为过",
            "evidence": [{"quote": sents[r["start_sentence"]][:40]} for r in runs[:3]],
            "fix": "长短句交错，冲突处短句加速" if status != "pass" else ""}


def check_defensive_exposition(text: str) -> dict[str, Any]:
    """防御性解释段（机械部分）：长段+解释标记密集、且位于冲突词之前。"""
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    flagged = []
    for i, p in enumerate(paras):
        markers = sum(p.count(m) for m in EXPLAIN_MARKERS)
        if len(p) >= 100 and markers >= 4:
            near_conflict = any(c in "".join(paras[i:i + 3]) for c in CONFLICT_MARKERS)
            flagged.append({"paragraph": i, "chars": len(p), "explain_markers": markers,
                            "before_conflict": near_conflict, "quote": p[:60]})
    hard = [f for f in flagged if f["before_conflict"]]
    status = "fail" if len(hard) >= 2 else ("warning" if flagged else "pass")
    return {"check": "defensive_exposition", "kind": "mechanical+semantic_review",
            "status": status, "flagged": flagged[:6],
            "semantic_note": "机械查只定位长解释段；是否泄爽感需模型/人工复核，不在此冒充判定",
            "threshold": ">=100字且解释标记>=4的段落，冲突前出现>=2段为不过",
            "fix": "冲突先行，动机规则塞进对话动作，信息后补" if status != "pass" else ""}


def scan_redline(text: str) -> dict[str, Any]:
    hits = []
    for w in REDLINE_WORDS:
        for m in re.finditer(re.escape(w), text):
            hits.append({"word": w, **_evidence(text, m.start())})
    return {"check": "redline_scan", "kind": "mechanical",
            "status": "fail" if hits else "pass", "hits": hits[:20],
            "note": "命中只提示人工复核语境，不宣称任何平台规则"}


def check_chapter_links(chapters: list[dict[str, Any]]) -> dict[str, Any]:
    issues = []
    nums = [c.get("chapter_number") for c in chapters if c.get("chapter_number") is not None]
    if nums:
        missing = [n for n in range(min(nums), max(nums) + 1) if n not in set(nums)]
        if missing:
            issues.append({"type": "missing_numbers", "evidence": missing[:20]})
        dup = sorted({n for n in nums if nums.count(n) > 1})
        if dup:
            issues.append({"type": "duplicate_numbers", "evidence": dup})
    for c in chapters:
        if len((c.get("content") or "").strip()) < 50:
            issues.append({"type": "near_empty", "chapter": c.get("chapter_number"),
                           "title": c.get("title", "")})
    titles = [c.get("title", "") for c in chapters if c.get("title")]
    dup_t = sorted({t for t in titles if titles.count(t) > 1})
    if dup_t:
        issues.append({"type": "duplicate_titles", "evidence": dup_t[:10]})
    return {"check": "chapter_links", "kind": "mechanical",
            "status": "fail" if issues else "pass", "issues": issues[:20],
            "note": "只查编号/空章/重题的硬衔接；情节衔接需交叉审"}


def check_name_consistency(chapters: list[dict[str, Any]], known_names: list[str]) -> dict[str, Any]:
    full = "\n".join(c.get("content") or "" for c in chapters)
    counts = {n: full.count(n) for n in known_names if n and len(n) >= 2}
    absent = [n for n, c in counts.items() if c == 0]
    similar = []
    names = list(counts)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1 and counts[a] and counts[b]:
                similar.append({"a": a, "b": b, "counts": [counts[a], counts[b]]})
    status = "warning" if (absent or similar) else "pass"
    return {"check": "name_consistency", "kind": "mechanical", "status": status,
            "known_names": len(counts), "absent_in_text": absent[:20],
            "similar_pairs": similar[:10],
            "note": "设定库有人物但正文零出现、或一字之差双名并存，均只提示复核"}


ENDING_SIGNALS = {
    "主线冲突解决": ["大仇得报", "真相大白", "尘埃落定", "终局", "决战", "了结", "和平", "新篇章"],
    "反派下场": ["伏诛", "身死", "陨落", "被擒", "认罪", "下场", "覆灭", "授首"],
    "核心配角归宿": ["成亲", "归隐", "远行", "继位", "安家", "团圆", "各奔前程", "留下"],
}


def ending_checklist(chapters: list[dict[str, Any]]) -> dict[str, Any]:
    tail = "\n".join(c.get("content") or "" for c in chapters[-3:])
    items = []
    for name, words in ENDING_SIGNALS.items():
        found = [w for w in words if w in tail]
        items.append({"item": name, "auto_evidence": found,
                      "status": "evidence_found" if found else "manual_required",
                      "note": "有信号词不等于写透；无信号必须人工勾选确认，不自动判过"})
    return {"check": "ending_closure", "kind": "mechanical+manual", "items": items,
            "status": "manual_required" if any(i["status"] == "manual_required" for i in items)
                      else "evidence_found"}


def structure_self_check() -> dict[str, Any]:
    return {"check": "structure_collision_selfcheck", "kind": "manual",
            "status": "manual_required",
            "note": "只做自查提示，不做查重、不宣称能测结构相似度",
            "items": ["换职业/场景：与对标书的职业与主场景是否已换",
                      "换冲突载体：核心冲突的载体/争夺物是否已换",
                      "换人物关系网：主角与关键人物的关系结构是否已换",
                      "打散顺序：前20章事件顺序是否已重组而非逐章对应"]}


def model_change_warning(prev_model: str, current_model: str,
                         already_warned: bool = False) -> dict[str, Any]:
    changed = bool(prev_model and current_model and prev_model != current_model)
    return {"check": "style_break_model_change", "changed": changed,
            "warn": changed and not already_warned,
            "message": ("同书更换生成模型可能造成文风断层，建议全本锁定同一文笔模型；"
                        "已换则抽查换模前后各一章句式与套话密度") if changed else ""}


def submission_precheck(chapters: list[dict[str, Any]], known_names: list[str] | None = None,
                        prev_model: str = "", current_model: str = "",
                        cross_model: str = "") -> dict[str, Any]:
    full = "\n".join(c.get("content") or "" for c in chapters)
    checks = [check_cliche_density(full), check_sentence_rhythm(full),
              check_defensive_exposition(full), scan_redline(full),
              check_chapter_links(chapters),
              check_name_consistency(chapters, known_names or []),
              ending_checklist(chapters), structure_self_check(),
              model_change_warning(prev_model, current_model)]
    cross = ({"available": True, "model": cross_model,
              "note": "交叉终审入口：用与生成不同的模型/视角审衔接、吃书、AI味"}
             if cross_model and cross_model != current_model else
             {"available": False,
              "note": "无第二模型，交叉终审降级为机械查+人工清单，明示未做模型交叉审"})
    summary = {"fail": sum(1 for c in checks if c.get("status") == "fail"),
               "warning": sum(1 for c in checks if c.get("status") == "warning"),
               "pass": sum(1 for c in checks if c.get("status") == "pass"),
               "manual_required": sum(1 for c in checks if c.get("status") == "manual_required")}
    return {"chapters": len(chapters), "chars": len(full), "checks": checks,
            "cross_review": cross, "summary": summary,
            "note": "机械查与人工/模型复核分开标注；人工项未勾选不算过"}


def precheck_report_text(report: dict[str, Any]) -> str:
    lines = ["投稿前自查报告（机械查+人工清单，人工项未确认不算过）",
             f"章节 {report['chapters']}，字数约 {report['chars']}",
             f"汇总：不过 {report['summary']['fail']}，警告 {report['summary']['warning']}，"
             f"过 {report['summary']['pass']}，待人工 {report['summary']['manual_required']}", ""]
    for c in report["checks"]:
        lines.append(f"- {c['check']}: {c.get('status', 'info')}")
        for ev in (c.get("evidence") or [])[:5]:
            lines.append(f"    证据：{ev.get('word', '')} {ev.get('quote', '')}")
        for it in c.get("items") or []:
            lines.append(f"    □ {it['item'] if isinstance(it, dict) else it}"
                         + (f"（信号：{it['auto_evidence']}）" if isinstance(it, dict) else ""))
        if c.get("fix"):
            lines.append(f"    改法：{c['fix']}")
    lines += ["", f"交叉终审：{report['cross_review']['note']}"]
    return "\n".join(lines) + "\n"
