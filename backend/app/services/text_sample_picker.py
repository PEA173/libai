"""从已入库正文里机械派生：原文样本片段（按场景类型）与可统计的文风量。

为什么要有这个模块（09-24 查证）：
`deconstruct_engine.L2_SYSTEM_PROMPT` 里确实要求过「sample_texts = 从原文直接截取的
精彩片段，保留原文用词，30-100 字」，但那段提示词在整个引擎里**没有任何调用点**
（v3 管线改走「分块章纲 + 全书报告」），而合成基因的 `_genes_from_report` 又把
`sample_texts={}` 写死成空 —— 结果 9 张素材卡、v7/v8 整包缓存里它全是空字典，
前端也零引用。也就是说：原文样例从来没被要求过、从来没被填过、也从来没被投喂过。

补它的理由来自调研结论：**仿语气这件事，只有 few-shot 原文起作用，描述性风格卡传不了
句式与节奏**（从业者实测一致；英文传统里的 copywork / Franklin 复写法也是同一件事）。

关键是**不需要模型**：拆书时喂进去的那段正文本来就在内存里（`full_text`），
机械派生即可 —— 0 token、不动提示词、不升 `DECON_CACHE_VER`、不触发任何重拆。
直接用它而不是回库查章节，还顺带避开了"样本落在拆解范围之外"这个坑。
"""
from __future__ import annotations

import re

# ── 额度约束（改数字前先看这段）─────────────────────────────
# 注入侧每个维度每本只有 STAGE_SECTION_CAP=300 字，且 capSection 按整行累加、
# 装不下就整行丢。所以**每条样本必须压成一格一行、且 2 条能塞进 300 字**，
# 否则"存了 6 条"等于"投喂时只剩 1 条"。
# 130 字样本 + 短标签 ≈ 136 字/行，两条 273 字 < 300。
SLICE_CHARS = 130
MAX_SAMPLES = 6          # 存进 coverage 的条数（展示用）
INJECT_SAMPLES = 2       # 允许进上下文的条数（受上面的额度约束）

# 中文引号一律用转义写：直接贴全角引号曾被编辑器归一成 ASCII 引号，
# 把 raw 字符串提前截断成语法错误。
QUOTE_OPEN = "「“‘"
QUOTE_CLOSE = "」”’"
_SENT_END = ("。", "！", "？", "…", "\n") + (QUOTE_OPEN[1], QUOTE_CLOSE[1])

_WS_RE = re.compile(r"\s+")
_QUOTED_RE = re.compile(f"[{QUOTE_OPEN}]([^{QUOTE_CLOSE}]{{1,400}})[{QUOTE_CLOSE}]")

# 场景启发式词表。刻意用"关键词计数"而不是语义判断：
# 机械、可复算、可解释——错了能看出来是哪张词表的问题，不会像模型那样静默胡说。
# 已知局限：含「打」「空」「地」「想」这类单字，噪声不小（苏打/打造/天空都会命中）。
# 兜底不是把词表调得更精细，而是每条样本都带 score 一起存 —— 展示与投喂时能看出
# 这段是靠几分命中的，低分样本不至于被当成权威结论。
SCENE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "对白": ("说", "道", "问", "答", "吼", "冷笑", "开口", "回应", "喃喃"),
    "打斗": ("打", "轰", "斩", "拳", "脚", "剑", "刀", "爆", "冲", "闪", "挡", "劈", "重创"),
    "环境": ("风", "云", "光", "影", "色", "空", "气", "味", "天", "地", "山", "雨", "雪", "雾"),
    "心理": ("想", "觉得", "意识到", "心里", "脑海", "明白", "暗道", "猜测", "记得"),
    "搞笑": ("笑", "哈", "逗", "居然", "竟然", "无语", "愣", "吐槽", "离谱"),
}


def _normalize(text: str) -> str:
    """压掉行首缩进与多余空行，但保留换行——节奏感就在分段里（展示时可见）。"""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    out: list[str] = []
    for ln in lines:
        if ln:
            out.append(ln)
        elif out and out[-1] != "":
            out.append("")
    return "\n".join(out).strip()


def body_char_count(full_text: str) -> int:
    """正文规范字数 = len(_normalize(正文))，概览 cov.chars 与 style_stats.chars 的
    唯一度量衡（统一常量）。此前两处各算各的：cov 用 len(原文) 含行首缩进与空行，
    文风用 len(规范化)，同一份报告差出一万六千字（24.7万 vs 23.1万）。"""
    return len(_normalize(full_text))


def _flat(text: str) -> str:
    """投喂用的单行形态：capSection 按行截断，样本内部换行会被拆成多行而挤掉后一条。"""
    return _WS_RE.sub(" ", text or "").strip()


def _trim_to_sentence(text: str, limit: int) -> str:
    """截到 limit 字以内，并收尾在句末标点，不切半句。"""
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = max((window.rfind(p) for p in _SENT_END if p), default=-1)
    return (window[: cut + 1] if cut >= limit // 3 else window.rstrip()) + "…"


def _keyword_hits(text: str, words: tuple[str, ...]) -> int:
    return sum(text.count(w) for w in words)


def _windows(body: str, size: int):
    """不重叠滑窗，成本 O(正文总长)。"""
    for start in range(0, max(1, len(body) - size + 1), size):
        yield body[start:start + size]


_CHAPTER_HEAD_RE = re.compile(r"第\s*(\d+)\s*章")
# 纯标点/省略号/分隔线行：站点水印与分卷残留常写成 "......" "----" "。"
_NOISE_LINE_RE = re.compile(r"^[\s。．.·…\-—_=*＃#]+$")
# 被切剩的半句起手就是这些——中文里能用逗号开的只有上一句的尾巴
_LEAD_CONT = "，、。；：…—”』）」’"


def _chapter_index(body: str) -> list[tuple[int, int]]:
    """[(偏移, 章号)]，按偏移升序。样本落在哪一章就标哪一章——
    只给一段原文不给出处，想回看上下文都找不到。"""
    return [(m.start(), int(m.group(1))) for m in _CHAPTER_HEAD_RE.finditer(body)]


def _chapter_at(index: list[tuple[int, int]], pos: int) -> int | None:
    lo, hi = 0, len(index) - 1
    found = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if index[mid][0] <= pos:
            found = index[mid][1]
            lo = mid + 1
        else:
            hi = mid - 1
    return found


def _clean_lead(slice_: str) -> tuple[str, int]:
    """返回 (去掉残头的文本, 该文本在入参里的起始偏移)。

    滑窗是机械切的，边界上必然是残句（实证：样本以「答应。\\n......\\n。\\n\\n第45章…」
    或「，“你想想…」起手）。300 字额度里每一行都要能直接读，残头白吃预算。
    偏移要一起给，否则「样本落在第几章」会按窗口起点算到上一章去。
    """
    lines = slice_.split("\n")
    out: list[str] = []
    dropping = True
    for ln in lines:
        stripped = ln.strip()
        if dropping and (not stripped or _NOISE_LINE_RE.match(stripped)):
            continue
        if dropping and _CHAPTER_HEAD_RE.match(stripped) and len(stripped) <= 20:
            continue
        if dropping and stripped and stripped[0] in _LEAD_CONT:
            # 「，xxx」是上一句被切剩的尾巴。只切掉标点本身：整窗就一行的时候，
            # 连行一起丢会把真正要样本的内容清空。
            kept = stripped.lstrip(_LEAD_CONT)
            if kept:
                out.append(kept)
                dropping = False
            continue
        dropping = False
        out.append(ln)

    body_text = "\n".join(out)
    # 残尾之后紧跟的「第N章」是干净起点：整行连同标题一起跳过
    m = _CHAPTER_HEAD_RE.search(body_text)
    if m and m.start() <= 40:
        nl = body_text.find("\n", m.end())
        body_text = body_text[nl + 1:] if nl >= 0 else body_text[m.end():]

    result = body_text.strip()
    if not result:
        return slice_.strip(), 0
    # 清洗后的文本必然是入参的子串（最多少了行首标点），用回查定位比逐行累加长度可靠
    probe = result[: min(16, len(result))]
    return result, max(0, slice_.find(probe))


def _strip_lead_noise(slice_: str) -> str:
    return _clean_lead(slice_)[0]



def pick_text_samples(
    full_text: str,
    *,
    first_chapter_no: int | None = None,
    max_samples: int = MAX_SAMPLES,
    slice_chars: int = SLICE_CHARS,
) -> list[dict]:
    """按场景类型各挑一段原文，供下游 few-shot 学文体与节奏。

    返回 [{scene, label, text, chapter_no, score}]，条数 ≤ max_samples，
    每条 `_flat(text)` 长度 ≤ slice_chars（保证 2 条能塞进 300 字额度）。

    开篇段永远排第一（它是"这本书怎么起手"的唯一证据），其余按场景取分最高的窗口；
    某类场景在全文里没有明显窗口（得分 0）就不硬凑。
    """
    body = _normalize(full_text)
    if not body:
        return []

    win_size = slice_chars
    wins = list(_windows(body, win_size))
    ch_idx = _chapter_index(body)

    def _mk(scene: str, idx: int, score: int | None) -> dict:
        raw = wins[idx]
        cleaned, lead = _clean_lead(raw)
        ch = _chapter_at(ch_idx, idx * win_size + lead)
        return {
            "scene": scene,
            "label": f"{scene}原文",
            "text": _trim_to_sentence(cleaned, win_size),
            "chapter_no": ch if ch is not None else first_chapter_no,
            "score": score,
        }

    samples: list[dict] = [_mk("开篇", 0, None)]

    used_starts: set[int] = {0}
    for scene, words in SCENE_KEYWORDS.items():
        best_idx, best_score = -1, 0
        for i, w in enumerate(wins):
            if i in used_starts:
                continue
            if scene == "对白":
                # 对白段以引号内字数为主信号，关键词只是加权（"说道""问道"常不带引号外特征）
                score = _dialogue_density(w) + _keyword_hits(w, words) // 2
            else:
                score = _keyword_hits(w, words)
            if score > best_score:
                best_score, best_idx = score, i
        if best_idx < 0:
            continue
        used_starts.add(best_idx)
        samples.append(_mk(scene, best_idx, best_score))
        if len(samples) >= max_samples:
            break

    return samples[:max_samples]


def _dialogue_density(text: str) -> int:
    """引号内字数——网文对白用「」或“”，两种都算。"""
    return sum(len(q) for q in _QUOTED_RE.findall(text))


# ── 文风统计量（仿语气轴）───────────────────────────────────
# 调研结论：`author_style.signature` 这类散文描述不可执行，仿语气真正吃的是
# 可统计的形式特征 + 原文样本。这些全部能从正文纯算术得到，不需要模型。
_SENT_SPLIT_RE = re.compile(r"[。！？…；]")


def compute_style_stats(full_text: str) -> dict:
    """从正文算出文风形式特征。缺数据时给保守默认值，不抛异常。"""
    body = _normalize(full_text)
    if not body:
        return {
            "chars": 0, "avg_sentence_len": 0.0, "median_sentence_len": 0,
            "sentence_len_p90": 0, "dialogue_char_ratio": 0.0,
            "avg_paragraph_len": 0.0, "paragraph_count": 0,
            "exclamation_ratio": 0.0, "question_ratio": 0.0,
        }

    sentences = [s for s in _SENT_SPLIT_RE.split(body) if s.strip()]
    lens = sorted(len(_flat(s)) for s in sentences) or [0]
    paragraphs = [p for p in body.split("\n") if p.strip()]
    para_lens = [len(_flat(p)) for p in paragraphs] or [0]
    dialogue_chars = _dialogue_density(body)

    def _p(quantile: float) -> int:
        idx = min(len(lens) - 1, max(0, int(round((len(lens) - 1) * quantile))))
        return lens[idx]

    return {
        "chars": len(body),
        "avg_sentence_len": round(sum(lens) / len(lens), 1),
        "median_sentence_len": _p(0.5),
        "sentence_len_p90": _p(0.9),          # 长句上限：爆点书普遍压得很低
        "dialogue_char_ratio": round(dialogue_chars / len(body), 3),
        "avg_paragraph_len": round(sum(para_lens) / len(para_lens), 1),
        "paragraph_count": len(paragraphs),
        "exclamation_ratio": round(body.count("！") / len(body), 4),
        "question_ratio": round(body.count("？") / len(body), 4),
    }
