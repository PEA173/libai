"""
矛盾推进检测 Guard（创作方法论引擎 P1）

定位：0 token 本地启发式**预检**——它量的是"本章结束后矛盾状态有没有发生变化的信号"，
与 scene_delta（场景位移）互补。语义级的矛盾结构判定（主要矛盾是什么、是否升级、
转化条件是否成立）由矛盾分析器完成：
    POST /api/incubate/methodology/contradiction/analyze

五维 delta 定义（与方法卡 method_contradiction_mapping 一致）：
- power          力量/资源对比变化（突破、夺位、失去、结契…）
- relation       人物关系变化（结盟、决裂、背叛、摊牌…）
- cognition      人物认知变化（醒悟、真相、决心、动摇…）
- information    信息差变化（得知、泄露、揭穿、识破…）
- conflict_shape 矛盾形态变化（开战、休战、升级、缓和…）

判定规则：
- 每维需 ≥2 次独立命中才计 true（单次命中视为弱信号，只进 findings 不进 delta，
  抑制"得到/发现"这类高频词造成的误报）
- 0 维变化 → fail（空转）；1 维 → warning（弱推进）；≥2 维 → pass（推进）
"""

import re
from typing import Any, Dict, List

# 五维状态变化信号词表（按长词优先排序，避免子串误命中）
_DELTA_LEXICON: Dict[str, List[str]] = {
    "power": [
        "一拳打爆", "实力暴涨", "突破至", "晋升为", "进阶", "升阶", "击败", "战败", "落败",
        "获胜", "取胜", "杀死", "击杀", "斩杀", "重伤垂死", "夺走", "夺得", "抢占", "失去",
        "签订契约", "结契", "吞并", "掌控", "接掌", "被逐出", "除名", "破产", "一夜暴富",
        "修炼有成", "伤势痊愈", "法宝到手", "灵石耗尽",
    ],
    "relation": [
        "撕破脸", "反目成仇", "结为同盟", "结盟", "决裂", "背叛了", "投靠", "倒戈", "效忠",
        "和解", "冰释", "翻脸", "结怨", "结仇", "收为徒弟", "拜师", "逐出师门", "联姻",
        "退婚", "订婚", "相认", "认出", "摊牌", "恩断义绝", "化敌为友", "反咬一口",
    ],
    "cognition": [
        "恍然大悟", "如梦初醒", "意识到自己", "明白过来", "想通了", "顿悟", "醒悟",
        "原来如此", "真相大白", "下定决心", "暗暗发誓", "改变了主意", "不再相信",
        "开始怀疑", "后怕不已", "信念动摇", "重新认识了", "第一次觉得",
    ],
    "information": [
        "得知", "获悉", "透露给", "泄露", "揭开", "揭穿", "识破", "拆穿", "暴露了",
        "打探到", "偷听到", "秘密被", "水落石出", "隐瞒了", "察觉到", "发现",
    ],
    "conflict_shape": [
        "正式开战", "宣战", "休战", "停战", "战火升级", "矛盾激化", "有所缓和", "暂时搁置",
        "新的敌人", "树敌", "结下梁子", "下达禁令", "解禁", "改了规矩", "立下新规",
        "换届", "重组", "大洗牌", "全面开战", "停手",
    ],
}

# 预编译：按维聚合为单个交替正则（长词在前，保证优先匹配）
_COMPILED: Dict[str, re.Pattern] = {
    dim: re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)))
    for dim, words in _DELTA_LEXICON.items()
}

_DELTA_LABELS = {
    "power": "力量/资源对比",
    "relation": "人物关系",
    "cognition": "人物认知",
    "information": "信息差",
    "conflict_shape": "矛盾形态",
}

_MIN_TEXT_LEN = 200
_HIT_THRESHOLD = 2  # 每维命中次数达到该值才计为 true


def run_conflict_delta_check(text: str, chapter_no: int = 1) -> Dict[str, Any]:
    """
    运行矛盾推进检测（0 token 启发式预检）

    Returns:
        guard 统一结构 {guard, status, score, max_score, findings, metrics, summary}
    """
    text = text or ""
    findings: List[Dict[str, Any]] = []
    delta = {dim: False for dim in _DELTA_LEXICON}
    hit_counts: Dict[str, int] = {}

    if len(text) < _MIN_TEXT_LEN:
        findings.append({
            "level": "warning",
            "category": "text_length",
            "message": f"文本仅 {len(text)} 字（<{_MIN_TEXT_LEN}），样本过短，判定不可靠",
            "suggestion": "补足 200 字后重新检查",
        })
        return {
            "guard": "conflict_delta",
            "status": "warning",
            "score": 50,
            "max_score": 100,
            "findings": findings,
            "metrics": {"delta": delta, "hit_counts": {}, "text_length": len(text),
                        "note": "文本过短，跳过启发式判定"},
            "summary": "文本过短，矛盾推进判定不可靠（语义级判定请运行矛盾分析器）",
        }

    for dim, pattern in _COMPILED.items():
        hits = pattern.findall(text)
        hit_counts[dim] = len(hits)
        if len(hits) >= _HIT_THRESHOLD:
            delta[dim] = True
            findings.append({
                "level": "info",
                "category": dim,
                "message": f"{_DELTA_LABELS[dim]}出现变化信号（{len(hits)} 处）",
                "evidence": sorted(set(hits))[:4],
            })
        elif len(hits) == 1:
            findings.append({
                "level": "info",
                "category": dim,
                "message": f"{_DELTA_LABELS[dim]}仅 1 处弱信号，未达变化判定线",
                "evidence": hits[:1],
            })

    changed = [d for d, v in delta.items() if v]
    score = min(100, 20 + len(changed) * 25)

    if not changed:
        status = "fail"
        verdict = "空转"
        findings.append({
            "level": "error",
            "category": "verdict",
            "message": (
                "五维均未检测到状态变化信号：力量对比、人物关系、人物认知、信息差、"
                "矛盾形态在本章大概率都没有改变，疑似空转章节"
            ),
            "suggestion": (
                "给主要矛盾加一次真实位移（新的阻力/新的信息/一次代价），"
                "或删掉本章直接并入下一章"
            ),
        })
    elif len(changed) == 1:
        status = "warning"
        verdict = "弱推进"
        findings.append({
            "level": "warning",
            "category": "verdict",
            "message": f"仅 {_DELTA_LABELS[changed[0]]} 出现变化信号，其余四维静止，推进强度偏弱",
            "suggestion": (
                "再让一个维度跟着动起来（认知变化没跟上关系变化，是人物没成长的典型信号）"
            ),
        })
    else:
        status = "pass"
        verdict = "推进"

    summary = (
        f"矛盾推进预检（0 token 启发式）：判定「{verdict}」，"
        f"{len(changed)}/5 维出现变化信号（{'、'.join(_DELTA_LABELS[c] for c in changed) if changed else '无'}）。"
        f"语义级矛盾结构与升级链判定请运行矛盾分析器（analyze_contradiction）"
    )

    return {
        "guard": "conflict_delta",
        "status": status,
        "score": score,
        "max_score": 100,
        "findings": findings,
        "metrics": {
            "delta": delta,
            "hit_counts": hit_counts,
            "verdict": verdict,
            "changed_dimensions": changed,
            "text_length": len(text),
            "chapter_no": chapter_no,
        },
        "summary": summary,
    }
