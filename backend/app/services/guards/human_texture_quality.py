"""human_texture_quality.py — 有真实实现的"质感守卫"三条

为什么是这三条：2026-09-24 复盘一部被判定为垃圾的孵化成品时，注册表里挂着 9 个
texture 守卫，其中 8 个的实现文件从未存在，工厂函数把 ImportError 吞掉后返回
`status=pass, score=100`——假绿。真正写出来的只有这三条，因为它们的判据能用本地
语料量化，其余六条（生活质感、口吻多样性、段落节奏…）没有可靠基线，与其再挂一个
空名字，不如不注册。

阈值全部来自实测，不靠感觉（复算脚本见 `backend/scripts/measure_prose_baseline.py`）：
  真人正文 3836 章 / 911.4 万字  → 抽象词 中位 0.83/千字、p90 2.09、p99 3.91
  真人正文 500 章随机样本        → 设定腔套话 中位 0、p99 0.44/千字、最大 0.86
  同一批语料的空洞总结句占比      → 中位 1%、p99 6%、最大 29%（所以下面只给 warning）
warning 线取真人正文 p99（真人里最挤的 1% 才吃黄牌），fail 线取真人整批最大值。

注册名: cliche_sentence / emotion_summary / prompt_specificity
函数:   run_cliche_sentence_check / run_emotion_summary_check / run_prompt_specificity_check
"""
import re

# ── 判据词表 ──
ABSTRACT_WORDS = [
    "秩序", "命运", "权力", "人性", "博弈", "异化", "掌控", "规则", "代价", "孤独",
    "主宰", "极致", "彻底", "绝对", "冷酷", "布局", "认知", "本质", "宿命", "蜕变",
    "臣服", "尊严", "欲望", "恐惧", "疯狂", "绝望", "希望", "自由", "正义", "信仰",
]

# (模式, 人话说明)——说明会进 findings，让用户知道被扣在哪
CLICHE_PATTERNS = [
    (r"掌控[^。]{0,8}(?:命运|全局|一切)", "掌控…命运"),
    (r"确立[^。]{0,8}秩序", "确立…秩序"),
    (r"从[^。]{1,12}(?:蜕变|转变|逆转)[^。]{0,8}为", "从A蜕变为B"),
    (r"[^。]{0,6}的代价", "…的代价"),
    (r"满足[^。]{0,8}(?:欲|安全感)", "满足其…欲/安全感"),
    (r"(?:制定者|主宰者|操盘手|神祇|规则制定)", "自封称号式命名"),
    (r"(?:绝对|极致)[^。]{0,6}(?:忠诚|掌控|精准|高效|孤独)", "绝对/极致 + 抽象名词"),
    (r"淡淡一笑", "淡淡一笑"),
    (r"跪求", "跪求"),
    (r"(?:碾碎|碾压|横推)", "碾碎/碾压/横推"),
    (r"谁掌握[^。]{0,10}谁就是", "谁掌握X谁就是神"),
    (r"人性[^。]{0,8}(?:崩塌|挣扎|异化|博弈)", "人性…崩塌/博弈"),
    (r"在[^。]{0,10}与[^。]{0,10}之间(?:博弈|抉择)", "在A与B之间博弈"),
]

# 每条套话对应的改写方向。**只给作者看**（第三道门面板/禁句清单），不进提示词——
# 实测把这类建议塞进生成提示词会伤格式合规率且质量无提升（见 app/api/incubate.py 注释）。
CLICHE_FIX_HINTS = {
    "掌控…命运": "写他此刻具体能做什么、做不到什么（差多少钱、缺几个人、少哪样东西）",
    "从A蜕变为B": "写蜕变之后的行为差异：他说什么、做什么、不敢做什么",
    "…的代价": "代价要可计量（几年寿命／几条人命／多少斤粮），别只写「代价」二字",
    "自封称号式命名": "用具体职业、物件或编号命名（修井队队长、第三十七号避难所）",
    "绝对/极致 + 抽象名词": "换成可验证的程度：第几阶、几人份、多少字",
    "碾碎/碾压/横推": "写一个具体动作 + 旁观者的反应，不用暴力大词",
    "淡淡一笑": "写手上的动作和它造成的后果",
    "跪求": "写跪下去之后对方有没有回应、他接下来做了什么",
    "确立…秩序": "写立了什么规矩、谁被罚、罚了什么",
    "满足其…欲/安全感": "写读者会在哪一章觉得解气，以及解气前被压到什么地方",
    "谁掌握X谁就是神": "给出掌握的具体好处与代价，别用「就是神」收尾",
    "人性…崩塌/博弈": "写一个人为了具体利益做了哪件可记录的事",
    "在A与B之间博弈": "写他这一次选了哪边、当场失去了什么",
}

# 具体指称 / 可见动作：用来判定"这句话有没有落在场景上"
_CONCRETE_RE = re.compile(
    r"[0-9０-９]+|秒|分钟|小时|天|夜|章|元|块|斤|米|楼|门|窗|街|路|房|桌|刀|枪|车|"
    r"水|饭|纸|钱|字|号|层|箱|袋|瓶|根|张"
)
_ACTION_RE = re.compile(
    r"(说|问|答|喊|叫|走|跑|打|砍|劈|推|拉|拿|放|看|听|闻|摸|握|抓|踢|砸|翻|爬|跪|站|坐|转身|抬手)"
)
_SENT_SPLIT = re.compile(r"[。！？…；\n]+")

# ── 阈值（语料实测，见模块文档串）──
# 2026-09-26 改：原来 warn 取"真人 p99 的 2 倍以上"，于是一批 0.74/千字套话 +
# 3.97/千字抽象词（都已越过真人 p99）的 AI 味设定文案被打分 100 / 全 pass。
# 现在 warn 压在真人 p99（真人里最挤的 1% 才吃黄牌），fail 压在真人整批最大值。
CLICHE_WARN = 0.44
CLICHE_FAIL = 0.86
ABSTRACT_WARN = 3.91
ABSTRACT_FAIL = 7.82
CORPUS_ABSTRACT_P99 = 3.91
EMPTY_SUMMARY_WARN = 0.06

_MIN_SENT = 6  # 短于此的片段不参与句级统计（"别人求生，他开铺。"这类不算空洞句）


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if len(s.strip()) >= _MIN_SENT]


def _per_kilo(count: int, text: str) -> float:
    return count / max(len(text or "") / 1000, 1e-9)


def _grade(density: float, warn: float, fail: float) -> tuple[str, int]:
    """密度 → (status, score)。未超 warning 线一律满分，绝不给"未检测"发高分。"""
    if density <= warn:
        return "pass", 100
    if density < fail:
        return "warning", max(20, round(80 - 60 * (density - warn) / (fail - warn)))
    return "fail", 0


def _flag(level: str, category: str, message: str, evidence: list[str]) -> dict:
    return {"level": level, "category": category, "message": message, "evidence": evidence}


def run_cliche_sentence_check(text: str, chapter_no: int = 1) -> dict:
    """设定腔套话密度：命中 CLICHE_PATTERNS 的处数 / 千字。"""
    text = text or ""
    hits: list[str] = []
    per_label: dict[str, int] = {}
    for pattern, label in CLICHE_PATTERNS:
        found = re.findall(pattern, text)
        n = len(found)
        if n:
            per_label[label] = n
            hits.extend(re.findall(pattern + r"[^。]{0,4}", text)[:2])
    density = _per_kilo(sum(per_label.values()), text)
    status, score = _grade(density, CLICHE_WARN, CLICHE_FAIL)
    flags = []
    if status != "pass":
        level = "error" if status == "fail" else "warning"
        flags.append(_flag(
            level, "cliche_sentence",
            f"设定腔套话 {sum(per_label.values())} 处 = {density:.1f}/千字"
            f"（真人正文 p99 为 0.44/千字；阈值 warn {CLICHE_WARN}、fail {CLICHE_FAIL}）。"
            f"高频套路：{('、'.join(f'{k}×{v}' for k, v in sorted(per_label.items(), key=lambda x: -x[1])[:5]))}"
            f"——这些说法可以原样搬进任何一本末世文，说明这一格还没有真正的设计。",
            hits[:5],
        ))
    return {
        "status": status, "score": score, "flags": flags,
        "metrics": {
            "per_kilo": round(density, 2), "hits": sum(per_label.values()),
            "by_pattern": per_label, "warn_threshold": CLICHE_WARN, "fail_threshold": CLICHE_FAIL,
            "corpus_p99": 0.44, "chapter_no": chapter_no,
        },
        "summary": f"陈词滥调: {status} ({density:.1f}/千字)",
    }


def run_prompt_specificity_check(text: str, chapter_no: int = 1) -> dict:
    """抽象词密度（具体度代理指标）：只报"比正常高多少倍"，不假装能测文笔。"""
    text = text or ""
    hits = {w: text.count(w) for w in ABSTRACT_WORDS if text.count(w)}
    density = _per_kilo(sum(hits.values()), text)
    status, score = _grade(density, ABSTRACT_WARN, ABSTRACT_FAIL)
    flags = []
    if status != "pass":
        level = "error" if status == "fail" else "warning"
        flags.append(_flag(
            level, "prompt_specificity",
            f"抽象词 {sum(hits.values())} 次 = {density:.1f}/千字，"
            f"是真人正文 p99（{CORPUS_ABSTRACT_P99}/千字）的 {density / CORPUS_ABSTRACT_P99:.1f} 倍。"
            f"最密：{('、'.join(f'{k}×{v}' for k, v in sorted(hits.items(), key=lambda x: -x[1])[:6]))}。"
            f"整段只在描述概念，没有落到人、物、地点或时间上。",
            sorted(hits, key=lambda w: -hits[w])[:6],
        ))
    return {
        "status": status, "score": score, "flags": flags,
        "metrics": {
            "abstract_per_kilo": round(density, 2), "abstract_hits": hits,
            "vs_corpus_p99": round(density / CORPUS_ABSTRACT_P99, 1),
            "warn_threshold": ABSTRACT_WARN, "fail_threshold": ABSTRACT_FAIL,
            "corpus_median": 0.83, "chapter_no": chapter_no,
        },
        "summary": f"具体度检测: {status} ({density:.1f}/千字)",
    }


def run_emotion_summary_check(text: str, chapter_no: int = 1) -> dict:
    """空洞总结句占比：既无具体指称、也无动作/对白、却含抽象词的句子。

    刻意最高只给 warning：真人正文最"爱总结"的章节实测到 29%，单靠这一项定罪会误伤。
    """
    text = text or ""
    S = _sentences(text)
    empty = [
        s for s in S
        if not _CONCRETE_RE.search(s) and not _ACTION_RE.search(s) and any(w in s for w in ABSTRACT_WORDS)
    ]
    ratio = len(empty) / len(S) if S else 0.0
    if ratio >= EMPTY_SUMMARY_WARN:
        status, score = "warning", max(40, round(100 - 60 * ratio / 0.6))
    else:
        status, score = "pass", 100
    flags = []
    if status == "warning":
        flags.append(_flag(
            "warning", "emotion_summary",
            f"{len(empty)}/{len(S)} 句是纯结论句（无场景、无动作、无对白，只有抽象词）= {ratio:.0%}。"
            f"真人正文中位 1%、p99 6%。这些句子删掉不影响故事，说明它们是在总结而不是在写。",
            [e[:40] for e in empty[:3]],
        ))
    return {
        "status": status, "score": score, "flags": flags,
        "metrics": {
            "empty_summary_ratio": round(ratio, 3), "empty_count": len(empty),
            "sentence_count": len(S), "warn_threshold": EMPTY_SUMMARY_WARN,
            "corpus_median": 0.01, "corpus_max": 0.29, "chapter_no": chapter_no,
        },
        "summary": f"情感摘要: {status} ({ratio:.0%})",
    }
