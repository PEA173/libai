"""书名前置阶段（钩子三问）+ 候选分批 + 参考书名槽的纯本地逻辑（T-199）。

三件事各自解决一个坑：
1. 顺序：动笔起名前先锁定"会进书名的三项"（世界/舞台、能力或资源钩子、核心对立或卖点）。
   三项缺一项就不算 ready —— 后端只给状态，不追问用户，可跳过。
2. 批次：第一批 5 条（精修），再补 7 条；补批必须与已有 5 条去重且不高度相似，总数 12。
3. 参考书名：接受 <=8 条，**只抽结构指纹做软约束**，原文一个字都不进提示词
   （进了就会被复述成换皮书名）；候选还要对参考书名与榜池过撞梗/相似度闸门。

本模块零 token、零网络、零 DB：批处理与指纹都可离线复算，方便回归。
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TITLE_BATCH_FIRST = 5
TITLE_BATCH_SUPPLEMENT = 7
TITLE_TOTAL = TITLE_BATCH_FIRST + TITLE_BATCH_SUPPLEMENT
REFERENCE_LIMIT = 8
REFERENCE_CLASH_THRESHOLD = 0.38

HOOK_FIELDS: Tuple[Tuple[str, str], ...] = (
    ("stage", "世界/舞台"),
    ("hook", "能力或资源钩子"),
    ("conflict", "核心对立或卖点"),
)

_NORM_PUNCT = re.compile(r"[\s《》〈〉“”\"'、，,。.：:！!？?—\-·]")
_ACTION_WORDS = (
    "开局", "签到", "觉醒", "绑定", "拿走", "买下", "卖掉", "杀了", "跪", "打", "抢",
    "赚", "封神", "登顶", "横扫", "碾压", "回收", "捡", "偷", "养", "种", "背", "扛",
)


def _norm(text: str) -> str:
    return _NORM_PUNCT.sub("", str(text or ""))


def normalize_hook(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """钩子三问归一：只留三项 + 是否跳过；不校验内容（用户可能只写一句）"""
    payload = payload or {}
    out: Dict[str, Any] = {k: str(payload.get(k) or "").strip() for k, _ in HOOK_FIELDS}
    out["skipped"] = bool(payload.get("skipped"))
    return out


def hook_state(hook: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """title_ready：三项全齐才 True。跳过不等于齐备（跳过照样 false，只是不拦人）。"""
    h = normalize_hook(hook)
    present = {k: bool(h[k]) for k, _ in HOOK_FIELDS}
    missing = [label for k, label in HOOK_FIELDS if not present[k]]
    return {
        "title_ready": not missing,
        "missing": missing,
        "present": present,
        "skipped": h["skipped"],
        "hook": h,
    }


def hook_prompt_block(hook: Optional[Dict[str, Any]]) -> str:
    """三项原样全给，**不截断**：钩子被砍半句，书名就落不到那个卖点上"""
    state = hook_state(hook)
    hook = state["hook"]
    if not any(hook[k] for k, _ in HOOK_FIELDS):
        return "【书名钩子三问｜未填写】用户跳过了这一步：请从已有分类/流派/标签/来源素材里反推这三个钩子，不要因此索要信息。"
    rows = ["【书名钩子三问（起名前先锁定的结构项，原样全给，不许删改）】"]
    for key, label in HOOK_FIELDS:
        rows.append("- %s：%s" % (label, hook[key] or "（未填）"))
    if state["missing"]:
        rows.append("- 缺项：%s（缺项时仍要起名，但要避开靠缺项才能成立的写法）"
                    % "、".join(state["missing"]))
    if hook["skipped"]:
        rows.append("- 用户标记了「跳过」：按已有定位反推，不要反问。")
    return "\n".join(rows)


def normalize_reference_titles(raw: Optional[Sequence[Any]], limit: int = REFERENCE_LIMIT) -> List[str]:
    """参考书名归一：去书名号/空白、去空、去重、截到 8 条（保序）"""
    out: List[str] = []
    seen: set = set()
    for item in list(raw or []):
        text = str(item or "").strip().strip("《》〈〉").strip()
        text = re.sub(r"\s+", "", text)
        if not text:
            continue
        key = _norm(text)
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(ordered[int(pos)])
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def reference_fingerprint(reference_titles: Optional[Sequence[Any]]) -> Dict[str, Any]:
    """把 <=8 条参考书名压成**结构数字**：这就是全部能进提示词的东西。

    为什么不给原文：模型一旦看得到成品书名，就会写"换两个字复读"的那条
    （撞梗池只挡得住榜上书名，挡不住提示词里的例子）。
    """
    titles = normalize_reference_titles(reference_titles)
    if not titles:
        return {"available": False, "count": 0, "titles": []}
    lengths = [float(len(_norm(t))) for t in titles]
    colon = sum(1 for t in titles if re.search(r"[：:]", t)) / len(titles)
    digit = sum(1 for t in titles if re.search(r"\d", t)) / len(titles)
    question = sum(1 for t in titles if re.search(r"[？?]\s*$", t)) / len(titles)
    action_first = sum(
        1 for t in titles
        if _ACTION_WORDS and any(_norm(t).startswith(w) or w in _norm(t)[:4] for w in _ACTION_WORDS)
    ) / len(titles)
    return {
        "available": True,
        "count": len(titles),
        # 原文只在内部用于闸门比对（guards），**不进任何提示词**
        "titles": titles,
        "length": {
            "p25": round(_percentile(lengths, 0.25), 1),
            "p50": round(_percentile(lengths, 0.5), 1),
            "p75": round(_percentile(lengths, 0.75), 1),
            "min": int(min(lengths)),
            "max": int(max(lengths)),
        },
        "colon_rate": round(colon, 2),
        "digit_rate": round(digit, 2),
        "question_rate": round(question, 2),
        "action_first_rate": round(action_first, 2),
    }


def fingerprint_block(fingerprint: Optional[Dict[str, Any]]) -> str:
    """提示词里只放这一段（全是数字与占比，没有任何一条参考书名原文）"""
    fp = fingerprint or {}
    if not fp.get("available"):
        return ""
    length = fp.get("length") or {}
    return (
        "【参考书名结构指纹｜只给数字，不给原文】用户给了 %d 本对标书，它们的结构是："
        "字数 P25/中位/P75 = %s/%s/%s（区间 %s-%s 字）、冒号分段占 %.0f%%、带数字占 %.0f%%、"
        "疑问句收尾占 %.0f%%、动作词前置占 %.0f%%。"
        "学它们的节奏与结构，**不许复刻任何一条具体书名，也不许写成一字之差**。"
        % (
            int(fp.get("count") or 0),
            length.get("p25"), length.get("p50"), length.get("p75"),
            length.get("min"), length.get("max"),
            float(fp.get("colon_rate") or 0) * 100,
            float(fp.get("digit_rate") or 0) * 100,
            float(fp.get("question_rate") or 0) * 100,
            float(fp.get("action_first_rate") or 0) * 100,
        )
    )


def batch_block(
    batch: str,
    existing_titles: Optional[Sequence[str]] = None,
    mix: Optional[Dict[str, int]] = None,
) -> str:
    """分批指令：第一批 5 条、补批 7 条，并把"已有 5 条"的手法分布端回去"""
    existing = [str(t).strip() for t in (existing_titles or []) if str(t).strip()]
    if batch == "supplement":
        mix = mix or {}
        mix_line = ""
        if mix:
            mix_line = "已有 5 条的手法分布：%s。" % "、".join("%s×%d" % (k, mix.get(k, 0)) for k in "ABCD")
        return (
            "【本轮是补批：只要 %d 条】上文「12 个」是整轮（%d 精修 + %d 补给）的总量口径。\n"
            "已有 %d 条候选（**必须与它们去重，且两两相似度 <%.2f，否则视为同质作废**）：%s\n"
            "%s补批要补整轮配额缺的那几项：五大公式合计 >=6、情绪暴力 >=3、结果前置 >=4、"
            "A/B/C/D 四种手法每种合计 >=2。\n"
            "只输出这 %d 条的 JSON 数组。"
            % (
                TITLE_BATCH_SUPPLEMENT, TITLE_BATCH_FIRST, TITLE_BATCH_SUPPLEMENT,
                len(existing),
                REFERENCE_CLASH_THRESHOLD,
                "、".join("《%s》" % t for t in existing) or "（无，等同第一批）",
                (mix_line + "\n") if mix_line else "",
                TITLE_BATCH_SUPPLEMENT,
            )
        )
    return (
        "【本轮是第一批：只要 %d 条（精修）】上文「12 个」是整轮（%d 精修 + %d 补给）的总量口径，"
        "本批只交 %d 条，但每条都要真达标：五大公式 >=3 条、情绪暴力词 >=2 条、结果前置 >=2 条、"
        "A/B/C/D 四种手法各 >=1 条（这 %d 条是用户先看到的门面，宁可少一条也不要凑数）。\n"
        "只输出这 %d 条的 JSON 数组。"
        % (TITLE_BATCH_FIRST, TITLE_BATCH_FIRST, TITLE_BATCH_SUPPLEMENT,
           TITLE_BATCH_FIRST, TITLE_BATCH_FIRST, TITLE_BATCH_FIRST)
    )


def dedupe_against(
    existing: Sequence[str],
    candidates: Sequence[Dict[str, Any]],
    threshold: float = REFERENCE_CLASH_THRESHOLD,
) -> Dict[str, Any]:
    """补批去重：与已有候选同名/一字之差/相似度超线的一律丢掉（丢的理由要说清楚）"""
    from app.services.title_review import one_char_diff, similarity

    kept: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    seen = [str(t).strip() for t in existing if str(t).strip()]
    for cand in candidates:
        title = str(cand.get("title") or "").strip()
        if not title:
            continue
        hit = None
        for prev in seen:
            if _norm(title) == _norm(prev):
                hit = {"reason": "同名", "against": prev}
            elif one_char_diff(title, prev):
                hit = {"reason": "一字之差", "against": prev}
            else:
                sim = similarity(title, prev)
                if sim >= threshold:
                    hit = {"reason": "高度相似", "against": prev, "sim": round(sim, 4)}
            if hit:
                break
        if hit:
            dropped.append({"title": title, **hit})
            continue
        kept.append(cand)
        seen.append(title)
    return {"kept": kept, "dropped": dropped}


def detect_batch(instruction: str, existing_titles: Sequence[str], requested: str = "") -> str:
    """补批意图识别：显式字段优先，其次看"再补/补 7/继续"这类说法"""
    if requested in ("first", "supplement"):
        return requested
    text = str(instruction or "")
    if re.search(r"再补|补\s*\d+\s*条|补批|再来|继续出|不够", text):
        return "supplement"
    if existing_titles and not text:
        return "supplement"
    return "first"


def compose_rename_fallback(fields: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """改名兜底（模型不可用时）：**不追问、自己拟一个可用值**，并给 1-2 句依据。

    依据必须点出它用了哪些真字段（类型/主题/核心对立/现有书名），否则用户没法判断。
    """
    fields = fields or {}
    category = str(fields.get("category") or "").strip()
    conflict = str(fields.get("core_conflict") or "").strip()
    sell = str(fields.get("sell_point") or "").strip()
    hook = str(fields.get("hook") or "").strip()
    current = str(fields.get("current_title") or "").strip()
    parts: List[str] = []
    if conflict:
        core = re.split(r"[。；;，,、]", conflict)[0]
        core = re.sub(r"^(核心冲突|核心对立|核心矛盾)[:：]?", "", core).strip()
        parts.append(core[:9])
    if sell:
        parts.append(re.split(r"[。；;，,、]", sell)[0][:7])
    if hook:
        parts.append(re.split(r"[。；;，,、]", hook)[0][:6])
    if category and category not in "".join(parts):
        parts.insert(0, category[:4])
    body = "".join(p for p in parts if p)
    title = (body[:12] + ("局" if len(body) >= 3 else "")) if body else ""
    if not title:
        title = (current[:12] or "未命名开局")
    title = title.strip("《》：: ") or "未命名开局"
    used = []
    if category:
        used.append("类型「%s」" % category)
    if conflict:
        used.append("核心对立")
    if sell:
        used.append("卖点")
    if hook:
        used.append("钩子")
    if current:
        used.append("现有书名")
    basis = "按%s自拟：保留原有爽点取向，改成「%s」这种一眼能看出题材与冲突的写法。" % (
        "、".join(used) if used else "现有标题", title)
    return {"title": title[:15], "basis": basis, "source": "local"}
