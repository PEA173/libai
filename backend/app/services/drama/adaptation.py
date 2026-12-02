"""漫剧工坊 · 内容自动化（批 2 后半）

四步：小说解析 → 改编圣经 → 分集候选 → 单集剧本
设计依据：docs/product-analysis/AI漫剧_业务对象与数据库设计_v1.md §2/§3.1、
         行业口径见 docs/product-analysis/AI漫剧全自动生产线_调研报告_2026-10-03.md

三条不可协商的规矩：
1. 所有 LLM 调用走 app.core.llm_helper.call_llm（规则 C），并用 json_schema 强制结构化。
2. 集数**绝不用字数除法**：先把文本换算成「可影视化时长」，再对 5 档单集时长各出一个候选，
   交人选定（调研报告 §2 行业口径 + 用户拍板）。
3. 每一步都落库并回写来源引用，界面只报真正生效的量 —— 抽样分析必须标抽样比例，
   不许把"看了前 8 章"说成"读完整本"。
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
import uuid
from typing import Any, Dict, List, Optional, Tuple

import aiosqlite

from app.core.llm_helper import DEFAULT_MODEL, call_llm
from app.core.paths import DATABASE_PATH
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# 折算锚点：**可影视化字数（已按类别权重压缩后）** → 成片秒数。
# 出处是从业者口径而非我的猜测：4 万字→60 集（科技日报）、5 万字/60 集，
# 按 60 集 × 约 75 秒 ≈ 75 分钟成片反推 → 40000 / 4500 ≈ **8.9 小说字/成片秒**。
# 注意 8.9 是对**原始字数**的经验值，权重已经把心理/环境压缩过一轮，直接套 8.9 会二次压缩。
# 典型构成（台词30/旁白25/动作20/心理15/环境7/不可视3）下 Σ(类字数×权重)/Σ类字数 ≈ 0.755，
# 故锚点取 8.9 × 0.755 ≈ **6.7**，使典型构成的 4 万字原著落回 ~75 分钟成片。
# 这是**未经验证的假设**，必须可通过入参覆盖，并在界面上显示出来。
CHARS_PER_SCREEN_SECOND = 6.7

# 各类文本相对"直接可拍程度"的权重（1.0 = 原文字数基本等于成片内容）。
# 心理/环境/不可视觉化会被压缩或转行为，所以权重低于 1；台词最"占时长"。
CATEGORY_WEIGHTS = {
    "dialogue": 1.0,
    "narration": 0.9,
    "action": 0.8,
    "psychology": 0.35,     # 行为化后大幅压缩
    "environment": 0.25,    # 一个建立镜头带走
    "non_visual": 0.0,      # 不占时长
}

CANDIDATE_EPISODE_SECONDS = (60, 90, 120, 150, 180)
EPISODE_TOLERANCE = 0.15
SHOT_MAX_SECONDS = 5.0
SEGMENT_MAX_SECONDS = 15.0


def _now() -> int:
    return int(time.time())


def _new_id() -> str:
    return uuid.uuid4().hex


def strip_punct(text: str) -> str:
    """去掉标点/分隔符/符号，只留汉字、字母、数字 —— 台词占比的分母口径。

    用 unicodedata 而不是手写字符表：「」『』【】·～ 漏一个不会报错，
    只会让引号本身被算进字数、占比静默偏移。
    """
    return "".join(ch for ch in (text or "")
                   if not unicodedata.category(ch).startswith(("P", "Z", "S")))


# 引号内文字 = 台词，这条纯规则可算，不交给模型（模型会把"占比"当"字数"填）
QUOTED_RES = (
    re.compile("“[^”]*”"),   # 中文弯双引号
    re.compile(r'"[^"]*"'),        # 直双引号
    re.compile("「[^」]*」"),   # 日式引号
    re.compile("『[^』]*』"),
)


def _quoted_spans(text: str) -> List[Tuple[int, int]]:
    """四类引号的匹配区间；剔除被外层包住的嵌套引号（「」里套『』不重复计）。"""
    spans = [(m.start(), m.end()) for rx in QUOTED_RES for m in rx.finditer(text or "")]
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    kept: List[Tuple[int, int]] = []
    for start, end in spans:
        if any(a <= start and end <= b for a, b in kept):
            continue
        kept.append((start, end))
    return kept


def count_dialogue_chars(text: str) -> int:
    """引号内去标点字数 —— 台词量的本地可算锚点。"""
    return sum(len(strip_punct(text[s:e])) for s, e in _quoted_spans(text))


def normalize_category_ratio(ratio: Dict[str, Any], *, step: str = "文本分类占比") -> Dict[str, float]:
    """把模型给的百分比归一化成 0~1 权重；合计偏离 100 太多直接抛错，不静默接受。"""
    unknown = set(ratio) - set(CATEGORY_WEIGHTS)
    if unknown:
        raise ValueError(f"{step}：出现未知类别 {sorted(unknown)}")
    missing = set(CATEGORY_WEIGHTS) - set(ratio)
    if missing:
        raise ValueError(f"{step}：缺少类别 {sorted(missing)}")
    vals = {}
    for k, v in ratio.items():
        try:
            vals[k] = float(v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{step}：类别 {k} 的值不是数字（{v!r}）") from exc
    total = sum(vals.values())
    if total <= 0:
        raise ValueError(f"{step}：占比合计为 {total}，无法归一化")
    # 模型可能给 0~1 也可能给百分数，按合计判断量纲后统一
    scale = 1.0 if total <= 1.5 else 100.0
    normalized = {k: v / scale for k, v in vals.items()}
    s = sum(normalized.values())
    if not 0.9 <= s <= 1.1:
        raise ValueError(f"{step}：占比合计 {round(s * 100, 1)}% 偏离 100% 超过 ±10%，拒绝使用")
    return {k: v / s for k, v in normalized.items()}


def build_category_chars(ratio: Dict[str, float], *, measured_chars: int,
                         measured_dialogue_chars: int, total_chars: int) -> Dict[str, Any]:
    """本地实测台词占比 + 模型判定难分类别占比 → 全书分类字数。

    模型自报的 dialogue 占比只作对照、不进计算（它数不清字数，上一轮把 100% 填成了 100）。
    其余四类按模型比例分摊到「非台词部分」，再乘到总字数上。
    """
    if measured_chars <= 0:
        raise ValueError("本地实测正文为 0 字，无法测算文本构成（拒绝拿模型占比凑数）")
    if total_chars <= 0:
        raise ValueError(f"总字数为 {total_chars}，无法折算")
    dialogue_ratio = min(1.0, measured_dialogue_chars / measured_chars)
    rest = 1.0 - dialogue_ratio
    model_rest = sum(v for k, v in ratio.items() if k != "dialogue")
    if model_rest <= 0:
        raise ValueError("模型给出的非台词类别占比合计为 0，无法分摊剩余部分")

    final = {"dialogue": dialogue_ratio}
    for k, v in ratio.items():
        if k != "dialogue":
            final[k] = rest * (v / model_rest)
    chars = {k: int(round(v * total_chars)) for k, v in final.items()}
    return {
        "category_chars": chars,
        "basis": {
            "measured_chars": measured_chars,
            "measured_dialogue_chars": measured_dialogue_chars,
            "dialogue_ratio_measured": round(dialogue_ratio, 4),
            "dialogue_ratio_model": round(ratio.get("dialogue", 0.0), 4),
            "model_ratio": {k: round(v, 4) for k, v in ratio.items()},
            "total_chars_used": total_chars,
            "note": "台词占比由引号规则对全书正文本地实测；心理/环境/旁白/不可视化四类由模型"
                    "判定占比后分摊到非台词部分。已知误差：书名号与强调引号会被计进台词，占比偏高。",
        },
    }


def db() -> aiosqlite.Connection:
    """独立连接；建表由 core/database.py 的 _init_drama_tables 负责，这里只读写。"""
    return aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)


def _text_db(store: str) -> aiosqlite.Connection:
    """正文所在库的连接：'app'=创作侧 app.db，'library'=下载书库 novel_assistant.db。

    两个库都有 novels/chapters 但**列不一样**，且 id 交集为 0 —— 绑定时必须记住来自哪个库，
    否则拿着书库的 novel_id 去 app.db 查章节只会查到空，看起来像"这本书没正文"。
    """
    from app.services.drama.projects import _library_db_path

    path = _library_db_path() if store == "library" else str(DATABASE_PATH)
    return aiosqlite.connect(path, timeout=30.0)


# ==================== 纯函数：可影视化时长与集数候选（0 token，可单测） ====================

def estimate_runtime(category_chars: Dict[str, int], *,
                     chars_per_second: float = CHARS_PER_SCREEN_SECOND) -> Dict[str, Any]:
    """小说分类字数 → 可影视化秒数。

    公式：Σ(该类字数 × 该类可拍权重) ÷ 每秒小说字数锚点。
    锚点与权重都是**未验证假设**，随结果一起返回，界面必须显示，不许当成事实。
    """
    unknown = set(category_chars) - set(CATEGORY_WEIGHTS)
    if unknown:
        raise ValueError(f"未知的文本类别，拒绝猜折算率: {sorted(unknown)}")
    if chars_per_second <= 0:
        raise ValueError(f"折算锚点必须为正数，收到 {chars_per_second}")
    weighted = {k: round(n * CATEGORY_WEIGHTS[k], 1) for k, n in category_chars.items()}
    effective = round(sum(weighted.values()), 1)
    total = round(effective / chars_per_second, 1)
    return {
        "category_chars": category_chars,
        "effective_chars_by_category": weighted,
        "effective_chars": effective,
        "estimated_runtime_seconds": total,
        "assumption": {
            "chars_per_screen_second": chars_per_second,
            "category_weights": CATEGORY_WEIGHTS,
            "verified": False,
            "source": "从业者口径反推（4 万字→60 集，科技日报）；本机未验证",
        },
    }


def build_episode_candidates(runtime_seconds: float,
                             total_seconds_target: int) -> List[Dict[str, Any]]:
    """对每档单集时长出一个候选；不排序不推荐，交人定（禁止黑盒"AI 觉得多少集最好"）。"""
    out: List[Dict[str, Any]] = []
    for i, ep_sec in enumerate(CANDIDATE_EPISODE_SECONDS):
        count = max(1, round(runtime_seconds / ep_sec))
        planned = count * ep_sec
        lo = total_seconds_target * (1 - EPISODE_TOLERANCE)
        hi = total_seconds_target * (1 + EPISODE_TOLERANCE)
        out.append({
            "candidate_label": chr(ord("A") + i),
            "episode_seconds": ep_sec,
            "episode_count": count,
            "planned_total_seconds": planned,
            "within_platform_total": bool(lo <= planned <= hi),
            "shots_per_episode_min": max(1, int(ep_sec * 0.6 // SEGMENT_MAX_SECONDS) + 1),
            "notes": "" if lo <= planned <= hi else
                     f"计划 {planned}s 不在单部目标 {total_seconds_target}s 的 ±15% 内",
        })
    return out


# ==================== 节拍 → 集 的确定性分组（0 token） ====================

def build_beat_windows(beats: List[Dict[str, Any]], episode_count: int) -> Dict[str, Any]:
    """把有序节拍清单连续分给每一集 —— 切点因此天然落在章节节点上，不需要"AI 觉得"。

    节拍数 < 集数时会有空窗集：空窗集号如实列出交给界面提示人工指定原著范围，
    不静默把同一批节拍重复分给多集。
    """
    if episode_count <= 0:
        raise ValueError(f"集数必须为正数，收到 {episode_count}")
    n = len(beats)
    windows: List[Dict[str, Any]] = []
    start = 0
    for ep in range(1, episode_count + 1):
        size = n // episode_count + (1 if ep <= n % episode_count else 0)
        chunk = beats[start:start + size]
        start += size
        windows.append({
            "ep": ep,
            "beat_count": len(chunk),
            "chapter_ref_start": chunk[0].get("chapter_ref", "") if chunk else "",
            "chapter_ref_end": chunk[-1].get("chapter_ref", "") if chunk else "",
            "beats": chunk,
        })
    return {
        "windows": windows,
        "empty_window_eps": [w["ep"] for w in windows if not w["beats"]],
        "basis": {
            "method": "ordered_beats_contiguous_split",
            "beats_total": n,
            "episode_count": episode_count,
            "note": "按节拍清单顺序连续分组，未做叙事判断；节拍数少于集数时会出现空窗集",
        },
    }


# ==================== 台词/旁白语速折算（渲染时长与分集都依赖它） ====================

# 行业口径 200~220 字/分 = 3.33~3.67 字/秒；本机 Kokoro 实测短句 3.10 字/秒、长句 4.34。
# 取**最慢**的 3.1 作默认：宁可把时长估长（多报警），也不要估短导致成片超时/镜头不够。
DEFAULT_SPEECH_CPS = 3.1

LINE_KINDS = ("dialogue", "narration", "action")
SPEECH_LINE_KINDS = ("dialogue", "narration")


def line_speech_seconds(kind: str, text: str, *, cps: float = DEFAULT_SPEECH_CPS) -> float:
    """只有台词与旁白占口播时长。列名是 est_speech_seconds，画面行就必须是 0。"""
    if cps <= 0:
        raise ValueError(f"语速必须为正数（字/秒），收到 {cps}")
    if kind not in LINE_KINDS:
        raise ValueError(f"未知的行类型 {kind!r}，不在 {LINE_KINDS} 内")
    if kind not in SPEECH_LINE_KINDS:
        return 0.0
    return round(len(strip_punct(text or "")) / cps, 2)


def scene_seq_of(line: Dict[str, Any]) -> int:
    """取场号。空值按 1，但 0/负数/非整数**不**做兜底 —— 那是模型写错了，要让它炸出来。"""
    raw = line.get("scene_seq")
    if raw is None or raw == "":
        return 1
    return int(raw)


def scene_stats(lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    """场号健康度：场数=行数说明模型没分组，场号倒退说明它把顺序写乱了。"""
    seqs: List[int] = []
    for i, ln in enumerate(lines):
        try:
            s = scene_seq_of(ln)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"lines[{i}].scene_seq 不是整数：{ln.get('scene_seq')!r}") from exc
        if s < 1:
            raise ValueError(f"lines[{i}].scene_seq={s} 必须从 1 开始")
        seqs.append(s)
    scenes_total = len(set(seqs))
    return {
        "lines_total": len(seqs),
        "scenes_total": scenes_total,
        "scenes_degenerate": scenes_total == len(seqs) and len(seqs) > 1,
        "scene_out_of_order": any(b < a for a, b in zip(seqs, seqs[1:])),
    }


def estimate_speech_seconds(lines: List[Dict[str, Any]], *,
                            cps: float = DEFAULT_SPEECH_CPS) -> Dict[str, Any]:
    """按行累加口播时长 —— 分镜与自动剪辑的节奏都吃这个数。

    和折算锚点同一规矩：这是**未验证假设**，必须随结果返回假设本身；
    且真实成片要靠 TTS 实测 cps 回写（见 docs/product-analysis/TTS选型_漫剧配音_2026-10-04.md）。
    """
    if cps <= 0:
        raise ValueError(f"语速必须为正数（字/秒），收到 {cps}")
    per_kind: Dict[str, int] = {k: 0 for k in LINE_KINDS}
    for i, ln in enumerate(lines):
        kind = ln.get("kind")
        if kind not in per_kind:
            raise ValueError(f"lines[{i}] 的 kind={kind!r} 不在 {LINE_KINDS} 内，拒绝猜它占不占时长")
        per_kind[kind] += len(strip_punct(ln.get("text") or ""))
    spoken = per_kind["dialogue"] + per_kind["narration"]
    return {
        "chars_by_kind": per_kind,
        "spoken_chars": spoken,
        "est_speech_seconds": round(spoken / cps, 1),
        "assumption": {
            "chars_per_second": cps,
            "verified": False,
            "source": "行业口径 200~220 字/分 + 本机 Kokoro 实测短句 3.10 字/秒，取最慢值；"
                      "逐音色实测待 TTS 接入后回写",
        },
    }


# ==================== LLM 步骤 ====================

def _extract_json(text: Any) -> Dict[str, Any]:
    """从模型回复里抠出 JSON：容忍 ```json 围栏、前后解释文字、以及单键包装。

    注意：本仓库的 json_schema 参数**只在 Ollama 原生通道生效**
    （llm_helper.py:411 把它塞进 payload["format"]），OpenAI 兼容/Anthropic 通道
    会静默忽略它。所以结构化必须靠提示词 + 这里的手工校验，不能指望网关强制。
    """
    if not isinstance(text, str):
        raise ValueError(f"网关返回的不是字符串而是 {type(text).__name__}")
    body = text.strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body)
    try:
        obj = json.loads(body)
    except ValueError:
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            raise ValueError(f"回复里找不到 JSON；前 200 字：{body[:200]}")
        obj = json.loads(body[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError(f"期望 JSON 对象，实际是 {type(obj).__name__}")
    # 模型爱把结果包一层（{"story_graph": {...}}）：单键且值是对象时剥掉
    if len(obj) == 1:
        inner = next(iter(obj.values()))
        if isinstance(inner, dict):
            obj = inner
    return obj


def _require_keys(obj: Dict[str, Any], required: List[str], step: str) -> None:
    missing = [k for k in required if k not in obj]
    if missing:
        raise ValueError(
            f"{step}：模型返回缺少必需字段 {missing}；实际字段 {sorted(obj)[:12]}。"
            f"已拒绝入库，不静默补空结构。")


def _require_item_keys(obj: Dict[str, Any], key: str, required: List[str], step: str) -> List[Any]:
    """逐项校验必需子字段 —— 网关的 json_schema 在非 Ollama 通道不生效，本地不查就是 500。"""
    items = obj.get(key)
    if not isinstance(items, list):
        raise ValueError(f"{step}：{key} 必须是数组，实际是 {type(items).__name__}")
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise ValueError(f"{step}：{key}[{i}] 必须是对象，实际是 {type(it).__name__}")
        missing = [k for k in required if k not in it]
        if missing:
            raise ValueError(f"{step}：{key}[{i}] 缺少字段 {missing}，已拒绝入库")
    return items


async def _ask_json(system: str, user: str, schema: Dict[str, Any], *,
                    model: str, provider: str, max_tokens: int,
                    novel_id: str = "", step: str = "LLM 步骤") -> Dict[str, Any]:
    """统一走网关。结构化靠提示词 + 事后校验（网关的 json_schema 在非 Ollama 通道无效）。"""
    schema_hint = json.dumps({"required": schema.get("required", []),
                              "shape": schema.get("properties", {})}, ensure_ascii=False)
    text = await call_llm(
        messages=[
            {"role": "system",
             "content": system + "\n\n必须只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码块，"
                                 f"且必须包含这些顶层键：{schema.get('required', [])}。"
                                 f"结构形状：{schema_hint}"},
            {"role": "user", "content": user},
        ],
        model=model, provider=provider, temperature=0.3, max_tokens=max_tokens,
        json_schema=schema, novel_id=novel_id, skip_auto_injection=True,
    )
    obj = _extract_json_guarded(text, max_tokens=max_tokens, step=step)
    _require_keys(obj, schema.get("required", []), step)
    return obj


def _extract_json_guarded(text: Any, *, max_tokens: int, step: str) -> Dict[str, Any]:
    """解析失败时把"疑似被 max_tokens 截断"说出来，别丢一句 json 语法错给界面。

    本机实测踩过：3000 输出 token 的 StoryGraph 请求，模型正好吐满 3000 就断，
    报的是 "Expecting ',' delimiter: line 142"，看不出根因是截断（与拆书管线同一类病）。
    """
    try:
        return _extract_json(text)
    except ValueError as exc:
        msg = f"{step}：模型输出无法解析为 JSON（{exc}）"
        if isinstance(text, str) and not text.rstrip().endswith("}"):
            msg += (f"；回复末尾不是 }}，很可能被 max_tokens={max_tokens} 截断了 —— "
                    f"要么提高输出预算，要么减少要求输出的条目数。末 60 字：{text[-60:]!r}")
        raise ValueError(msg) from exc


STORY_GRAPH_SCHEMA = {
    "type": "object",
    "properties": {
        "mainline": {"type": "string"},
        "subplots": {"type": "array", "items": {"type": "string"}},
        "characters": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "role": {"type": "string"},
            "goal": {"type": "string"}, "conflict": {"type": "string"}},
            "required": ["name", "role", "goal", "conflict"]}},
        "scenes": {"type": "array", "items": {"type": "string"}},
        "events": {"type": "array", "items": {"type": "object", "properties": {
            "desc": {"type": "string"}, "chapter_ref": {"type": "string"},
            "visualizable": {"type": "boolean"},
            "beat_type": {"type": "string",
                          "enum": ["hook", "escalation", "reveal", "payoff", "cliffhanger", "filler"]}},
            "required": ["desc", "chapter_ref", "visualizable", "beat_type"]}},
        "foreshadow": {"type": "array", "items": {"type": "object", "properties": {
            "planted": {"type": "string"}, "paid_off": {"type": "string"},
            "reveal_no_earlier_than": {"type": "string"}},
            "required": ["planted", "paid_off", "reveal_no_earlier_than"]}},
        "category_ratio": {
            "type": "object",
            "description": "六类文本各占全书的百分数（0~100），合计必须≈100。**不是字数**，"
                           "台词字数由本地引号规则实测，这里只判比例。",
            "properties": {
                "dialogue": {"type": "number"}, "narration": {"type": "number"},
                "action": {"type": "number"}, "psychology": {"type": "number"},
                "environment": {"type": "number"}, "non_visual": {"type": "number"}},
            "required": ["dialogue", "narration", "action", "psychology", "environment", "non_visual"]},
        "must_keep": {"type": "array", "items": {"type": "string"}},
        "cuttable": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["mainline", "subplots", "characters", "scenes", "events",
                 "foreshadow", "category_ratio", "must_keep", "cuttable"],
}

ADAPT_SYSTEM_DEFAULT = (
"你是竖屏漫剧改编编剧。改编只有五种动作，必须显式声明用了哪一种：\n"
    "保留（核心人物关系/世界观/冲突/目标/反转/因果/关键伏笔/成长）；\n"
    "压缩（长心理描写、日常过程）；\n"
    "重排（可改信息出现顺序，但不得破坏因果）；\n"
    "转化（心理→行为：手指发抖/呼吸急促/后退/眼神/台词，而不是让旁白念『他很害怕』）；\n"
    "新增（冷开场、过渡台词、解释性台词、视觉化反应；禁止新增主线、核心人物、世界规则、结局）。\n"
    "竖屏硬规则：R01 前 1~3 秒必须出现冲突/结果/异常/强视觉；R02 不从背景介绍开场；"
    "R03 每 10~20 秒必须有一次信息/情绪/关系/目标/危险变化；R04 长心理描写行为化；"
    "R05 大段环境描写压成 1 个建立镜头；R06 多人长对白拆成 说话者→反应者→说话者→细节；"
    "R07 支线若不推动主线/不塑造核心人物/不提供关键信息/不制造爽点，就砍；"
    "R08 每集结构 Hook→Development→Escalation→Payoff/Cliffhanger；"
    "R09 结尾不是『未完待续』，而是让观众产生一个必须继续看的问题。"
)


async def analyze_story_graph(project_id: str, *, model: str = DEFAULT_MODEL,
                              provider: str = "deepseek", sample_chapters: int = 8) -> Dict[str, Any]:
    """步骤 1：小说 → StoryGraph。

    分工原则：**能本地算的绝不问模型**。台词字数由引号规则对全书正文逐章实测（0 token，
    不受 sample_chapters 限制）；模型只出「结构」和它擅长的「难分类别占比」。
    结构分析仍是抽样的，抽样比例如实回写，不许把"看了前 8 章"说成"读完整本"。
    """
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM drama_projects WHERE id=?", (project_id,))
        project = await cur.fetchone()
        if not project:
            raise ValueError(f"漫剧项目不存在：{project_id}")
        novel_id = project["novel_id"]
        store = project["text_store"] or "app"

    measured_chars = 0
    measured_dialogue = 0
    measured_chapters = 0
    chapters: List[Dict[str, Any]] = []
    if novel_id:
        # 创作侧 app.db 与下载书库 novel_assistant.db 的 chapters 列不一样
        # （书库没有 summary/content_hash/status），一条 SQL 打两个库会直接 no such column。
        summary_col = "'' AS summary" if store == "library" else "COALESCE(summary,'') AS summary"
        async with _text_db(store) as tconn:
            tconn.row_factory = aiosqlite.Row
            cur = await tconn.execute("SELECT COALESCE(content,'') AS content FROM chapters "
                                      "WHERE novel_id=?", (novel_id,))
            while True:
                row = await cur.fetchone()
                if row is None:
                    break
                text = row["content"] or ""
                if not text.strip():
                    continue
                measured_chars += len(strip_punct(text))
                measured_dialogue += count_dialogue_chars(text)
                measured_chapters += 1
            await cur.close()

            cur = await tconn.execute(
                f"SELECT id, title, {summary_col}, word_count, "
                "SUBSTR(content,1,1500) AS head FROM chapters WHERE novel_id=? "
                "ORDER BY CAST(chapter_number AS INTEGER) LIMIT ?",
                (novel_id, sample_chapters),
            )
            chapters = [dict(r) for r in await cur.fetchall()]
    if not chapters:
        raise ValueError(
            f"《{project['title']}》的正文还没有进本地章节表（源类型={project['source_type']}，"
            f"novel_id={novel_id or '空'}），解析无从读起。榜单源请在项目页点「抓正文入库」，"
            f"等任务跑到「完成」再回来；导入源会在立项时自动落库，若为空说明文件里没切出章节。"
            f"拒绝在没读过正文的情况下编造故事图谱。")

    total_words = project["word_count"] or sum(c["word_count"] or 0 for c in chapters)
    read_words = sum(c["word_count"] or 0 for c in chapters)
    sample_ratio = round(read_words / total_words, 4) if total_words else 0.0

    corpus = "\n\n".join(
        f"【{c['title']}】(第{c['id']}章, {c['word_count']}字)\n"
        f"摘要：{c['summary'] or '无'}\n开头原文：{c['head']}" for c in chapters)

    payload = await _ask_json(
        get_prompt(
            "drama_structure_analyzer",
            "你是长篇小说结构分析器。只输出 JSON。"
            "category_ratio 填六类文本各占全书的百分数（例如 dialogue: 30 表示 30%），合计必须≈100；"
            "**这里不是字数**，字数与台词量由系统本地实测，你数不清。\n"
            "输出预算有限，必须克制：subplots≤6、characters≤8、scenes≤10、events≤12、"
            "foreshadow≤6、must_keep≤6、cuttable≤6，每条描述≤40 字。",
        ),
        f"书名：{project['title']}\n总字数：{total_words}\n以下提供前 {len(chapters)} 章（占全书 "
        f"{sample_ratio*100:.1f}%）的摘要与开头原文，请据此产出故事图谱：\n\n{corpus}",
        STORY_GRAPH_SCHEMA, model=model, provider=provider, max_tokens=6000,
        novel_id=novel_id, step="StoryGraph 解析")

    _require_item_keys(payload, "events",
                       ["desc", "chapter_ref", "visualizable", "beat_type"], "StoryGraph 解析")
    _require_item_keys(payload, "characters",
                       ["name", "role", "goal", "conflict"], "StoryGraph 解析")
    _require_item_keys(payload, "foreshadow",
                       ["planted", "paid_off", "reveal_no_earlier_than"], "StoryGraph 解析")

    ratio = normalize_category_ratio(payload["category_ratio"], step="StoryGraph 文本占比")
    built = build_category_chars(ratio, measured_chars=measured_chars,
                                 measured_dialogue_chars=measured_dialogue,
                                 total_chars=total_words)
    runtime = estimate_runtime(built["category_chars"])
    graph_payload = {**payload, "category_ratio": ratio,
                     "category_chars": built["category_chars"],
                     "category_basis": built["basis"]}

    graph_id = _new_id()
    async with db() as conn:
        conn.row_factory = aiosqlite.Row   # 独立连接，不设就是 tuple —— ["v"] 会在运行时才炸
        cur = await conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM drama_story_graph "
                                 "WHERE project_id=?", (project_id,))
        version = (await cur.fetchone())["v"] + 1
        await conn.execute(
            "INSERT INTO drama_story_graph (id, project_id, version, payload, visualizable,"
            " source_refs, created_at) VALUES (?,?,?,?,?,?,?)",
            (graph_id, project_id, version,
             json.dumps(graph_payload, ensure_ascii=False),
             json.dumps({"events_visualizable": sum(1 for e in payload["events"] if e["visualizable"]),
                         "events_total": len(payload["events"])}, ensure_ascii=False),
             json.dumps({"sampled_chapters": [c["id"] for c in chapters],
                         "sample_ratio": sample_ratio,
                         "read_words": read_words, "total_words": total_words,
                         "measured_chapters": measured_chapters,
                         "measured_chars": measured_chars,
                         "llm": {"requested_provider": provider, "requested_model": model,
                                 "note": "实际应答模型由网关降级链决定，可能不等于此处请求值"}},
                        ensure_ascii=False),
             _now()))
        await conn.execute("UPDATE drama_projects SET status='adapting', updated_at=? WHERE id=?",
                           (_now(), project_id))
        await conn.commit()
    logger.info("[漫剧] StoryGraph 完成 %s｜结构抽样 %.1f%%｜台词实测覆盖 %d 章 %d 字｜可影视化 %.0fs",
                project_id[:8], sample_ratio * 100, measured_chapters, measured_chars,
                runtime["estimated_runtime_seconds"])
    return {"story_graph_id": graph_id, "version": version, "sample_ratio": sample_ratio,
            "category_basis": built["basis"], **runtime, "graph": graph_payload}


async def plan_episodes(project_id: str) -> List[Dict[str, Any]]:
    """步骤 2：分集候选 A~E —— **0 token 纯计算**。

    原实现在这里让模型一次性给出 5 档方案的全部切点（本机 2.5 万字样本=139 个切点），
    2500 输出预算直接截断。切点本来就不需要"AI 觉得"：节拍清单是有序的，按集数连续分组
    即落在章节节点上；分组方式是启发式且已在 metrics.cut_basis 里写明，不冒充叙事判断。
    """
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT payload FROM drama_story_graph WHERE project_id=? "
            "ORDER BY version DESC, created_at DESC LIMIT 1",
            (project_id,))
        row = await cur.fetchone()
        if not row:
            raise ValueError("还没有故事图谱，先跑解析（analyze）")
        cur = await conn.execute(
            "SELECT target_total_seconds, target_episode_seconds, title FROM drama_projects WHERE id=?",
            (project_id,))
        project = await cur.fetchone()
    graph = json.loads(row["payload"])
    # category_basis 只有"台词本地实测"之后的解析结果才有；缺它=修复前的旧图谱，拒绝凑数
    if not isinstance(graph.get("category_chars"), dict) or not isinstance(graph.get("category_basis"), dict):
        raise ValueError("现有故事图谱缺少本地实测的分类字数（属修复前的旧结果），"
                         "请重新跑解析（analyze）再生成分集方案。")
    runtime = estimate_runtime(graph["category_chars"])
    candidates = build_episode_candidates(runtime["estimated_runtime_seconds"],
                                          project["target_total_seconds"])
    beats = [{"chapter_ref": e["chapter_ref"], "beat_type": e["beat_type"], "desc": e["desc"]}
             for e in graph["events"] if e["beat_type"] != "filler"]

    windows = {c["candidate_label"]: build_beat_windows(beats, c["episode_count"])
               for c in candidates}
    now = _now()
    async with db() as conn:
        await conn.execute("DELETE FROM drama_episode_plans WHERE project_id=?", (project_id,))
        for c in candidates:
            await conn.execute(
                "INSERT INTO drama_episode_plans (id, project_id, candidate_label, episode_seconds,"
                " episode_count, runtime_estimate_seconds, metrics, cut_points, chosen, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (_new_id(),
                 project_id, c["candidate_label"], c["episode_seconds"], c["episode_count"],
                 int(runtime["estimated_runtime_seconds"]),
                 json.dumps({"planned_total_seconds": c["planned_total_seconds"],
                             "within_platform_total": c["within_platform_total"],
                             "shots_per_episode_min": c["shots_per_episode_min"],
                             "notes": c["notes"],
                             "cut_basis": windows[c["candidate_label"]]["basis"],
                             "empty_window_eps": windows[c["candidate_label"]]["empty_window_eps"]},
                            ensure_ascii=False),
                 json.dumps(windows[c["candidate_label"]]["windows"], ensure_ascii=False),
                 0, now))
        await conn.commit()
    logger.info("[漫剧] 分集候选完成 %s｜%d 个方案（0 token，切点为确定性节拍分组）",
                project_id[:8], len(candidates))
    return [dict(c, windows=windows[c["candidate_label"]]["windows"]) for c in candidates]


async def choose_plan(project_id: str, candidate_label: str) -> int:
    """人选定方案后，按该方案建集（幂等：先清未开工的集）。"""
    label = (candidate_label or "").strip().upper()
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM drama_episode_plans WHERE project_id=? AND candidate_label=?",
            (project_id, label))
        plan = await cur.fetchone()
        if not plan:
            raise ValueError(f"候选方案 {label} 不存在，请从 A~E 里选")
        cur = await conn.execute("SELECT COUNT(*) AS c FROM drama_episodes WHERE project_id=?",
                                 (project_id,))
        existing = (await cur.fetchone())["c"]
        if existing and existing != plan["episode_count"]:
            raise ValueError(
                f"该项目已有 {existing} 集，与方案 {label} 的 {plan['episode_count']} 集不符。"
                f"要改集数请先手工处理已有集，不自动删。")
        await conn.execute("UPDATE drama_episode_plans SET chosen=0 WHERE project_id=?", (project_id,))
        await conn.execute("UPDATE drama_episode_plans SET chosen=1 WHERE id=?", (plan["id"],))
        created = 0
        now = _now()
        for seq in range(1, plan["episode_count"] + 1):
            cur = await conn.execute(
                "SELECT id FROM drama_episodes WHERE project_id=? AND seq=?", (project_id, seq))
            if await cur.fetchone():
                continue
            await conn.execute(
                "INSERT INTO drama_episodes (id, project_id, seq, title, source_chapter_refs,"
                " duration_seconds, duration_override, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (_new_id(), project_id, seq, "", "[]",
                 plan["episode_seconds"], 0, "draft", now, now))
            created += 1
        await conn.execute("UPDATE drama_projects SET status='ready', updated_at=? WHERE id=?",
                           (now, project_id))
        await conn.commit()
    logger.info("[漫剧] 选定方案 %s/%s｜新建 %d 集", project_id[:8], label, created)
    return created


# ==================== 步骤 3：改编圣经 ====================

ADAPT_OPERATIONS = ("keep", "compress", "reorder", "convert", "add", "cut")
OPERATION_CN = {"keep": "保留", "compress": "压缩", "reorder": "重排",
                "convert": "转化", "add": "新增", "cut": "砍除"}

# 政策是平台/竖屏硬规则的翻译，代码写死。让模型"选政策"等于让它决定红线在哪。
BIBLE_POLICIES = {
    "narration_policy": "convert_to_action",   # R04 长心理描写行为化
    "dialogue_policy": "tighten",              # R06 长对白拆分
    "hook_policy": "front_load",               # R01 前 1~3 秒见冲突
    "pacing_policy": "change_every_15s",       # R03 每 10~20 秒一次变化
}

BIBLE_SCHEMA = {
    "type": "object",
    "properties": {
        "narrative_style": {"type": "string",
                            "description": "本项目视觉风格与选型理由（3D/2D/真人仿制等），≤60 字"},
        "character_rules": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "appearance": {"type": "string"},
            "voice_hint": {"type": "string"},
            "consistency_anchor": {"type": "string",
                                   "description": "跨镜头必须不变的 2~3 个可视化特征"}},
            "required": ["name", "appearance", "consistency_anchor"]}},
        "world_rules": {"type": "array", "items": {"type": "string"}},
        "adaptation_changes": {"type": "array", "items": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": list(ADAPT_OPERATIONS)},
            "target": {"type": "string"}, "reason": {"type": "string"},
            "source_ref": {"type": "string"}},
            "required": ["operation", "target", "reason"]}},
        "forbidden_changes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["narrative_style", "character_rules", "world_rules",
                 "adaptation_changes", "forbidden_changes"],
}


async def build_adaptation_bible(project_id: str, *, model: str = DEFAULT_MODEL,
                                 provider: str = "deepseek") -> Dict[str, Any]:
    """步骤 3：故事图谱 → 改编圣经（记「改了什么」与「禁止改什么」，后续每步都要吃它）。"""
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM drama_projects WHERE id=?", (project_id,))
        project = await cur.fetchone()
        if not project:
            raise ValueError(f"漫剧项目不存在：{project_id}")
        cur = await conn.execute(
            "SELECT id, version, payload FROM drama_story_graph WHERE project_id=? "
            "ORDER BY version DESC, created_at DESC LIMIT 1", (project_id,))
        grow = await cur.fetchone()
    if not grow:
        raise ValueError("还没有故事图谱，先跑解析（analyze）")
    graph = json.loads(grow["payload"])
    basis = graph.get("category_basis")
    if not isinstance(basis, dict):
        raise ValueError("故事图谱缺本地实测依据（旧结果），请重新解析后再建圣经")

    payload = await _ask_json(
        get_prompt("adapt", ADAPT_SYSTEM_DEFAULT) +
        "\n\n现在产出「改编圣经」：只列本项目具体要动的东西，不要讲通用道理。"
        "adaptation_changes 每条必须声明 operation（keep/compress/reorder/convert/add/cut 六选一），"
        "target 指到原著的具体对象（人物/事件/设定/某章），reason 说明为什么。"
        "forbidden_changes 写「改编中绝对不许动的东西」。"
        "输出克制：character_rules≤8、world_rules≤8、adaptation_changes≤12、forbidden_changes≤8。",
        f"书名：{project['title']}\n总字数：{project['word_count']}\n"
        f"文本构成（台词实测占比 {basis['dialogue_ratio_measured']*100:.1f}%）："
        f"{json.dumps(graph['category_chars'], ensure_ascii=False)}\n"
        f"主线：{graph.get('mainline','')}\n支线：{json.dumps(graph.get('subplots',[]), ensure_ascii=False)}\n"
        f"人物：{json.dumps(graph.get('characters',[]), ensure_ascii=False)}\n"
        f"节拍：{json.dumps(graph.get('events',[]), ensure_ascii=False)}\n"
        f"伏笔：{json.dumps(graph.get('foreshadow',[]), ensure_ascii=False)}\n"
        f"原著必须保留：{json.dumps(graph.get('must_keep',[]), ensure_ascii=False)}\n"
        f"原著可砍：{json.dumps(graph.get('cuttable',[]), ensure_ascii=False)}",
        BIBLE_SCHEMA, model=model, provider=provider, max_tokens=4000,
        novel_id=project["novel_id"], step="改编圣经")

    _require_item_keys(payload, "character_rules",
                       ["name", "appearance", "consistency_anchor"], "改编圣经")
    changes = _require_item_keys(payload, "adaptation_changes",
                                 ["operation", "target", "reason"], "改编圣经")
    for i, ch in enumerate(changes):
        if ch["operation"] not in ADAPT_OPERATIONS:
            raise ValueError(f"改编圣经：adaptation_changes[{i}].operation={ch['operation']!r} "
                             f"不在六种动作 {ADAPT_OPERATIONS} 内，拒绝入库（不替它猜一个）")

    by_op: Dict[str, int] = {op: 0 for op in ADAPT_OPERATIONS}
    for ch in changes:
        by_op[ch["operation"]] += 1

    bible_id = _new_id()
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM drama_adaptation_bibles "
                                 "WHERE project_id=?", (project_id,))
        version = (await cur.fetchone())["v"] + 1
        await conn.execute(
            "INSERT INTO drama_adaptation_bibles (id, project_id, version, narrative_style,"
            " narration_policy, dialogue_policy, hook_policy, pacing_policy, character_rules,"
            " world_rules, adaptation_changes, forbidden_changes, source_graph_version, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (bible_id, project_id, version, payload["narrative_style"],
             BIBLE_POLICIES["narration_policy"], BIBLE_POLICIES["dialogue_policy"],
             BIBLE_POLICIES["hook_policy"], BIBLE_POLICIES["pacing_policy"],
             json.dumps(payload["character_rules"], ensure_ascii=False),
             json.dumps(payload["world_rules"], ensure_ascii=False),
             json.dumps(changes, ensure_ascii=False),
             json.dumps(payload["forbidden_changes"], ensure_ascii=False),
             grow["version"], _now()))
        await conn.commit()
    logger.info("[漫剧] 改编圣经完成 %s v%d｜改动 %d 条（图谱 v%d 派生）",
                project_id[:8], version, len(changes), grow["version"])
    return {"bible_id": bible_id, "version": version,
            "source_graph_version": grow["version"], "policies": BIBLE_POLICIES,
            "changes_total": len(changes), "changes_by_operation": by_op,
            "forbidden_total": len(payload["forbidden_changes"]),
            "character_rules_total": len(payload["character_rules"]),
            "bible": payload}


# ==================== 步骤 4：单集剧本 ====================

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "本集标题，≤14 字"},
        "cold_open": {"type": "string",
                      "description": "第 1~3 秒的画面+台词（R01），台词≤10 字"},
        "lines": {"type": "array", "items": {"type": "object", "properties": {
            "scene_seq": {"type": "integer"},
            "kind": {"type": "string", "enum": list(LINE_KINDS)},
            "speaker": {"type": "string", "description": "dialogue 行必填具体人名；narration 填「旁白」"},
            "text": {"type": "string"},
            "emotion": {"type": "string", "description": "供 TTS 取音色/情绪，可空"}},
            "required": ["scene_seq", "kind", "speaker", "text"]}},
        "cliffhanger": {"type": "string", "description": "R09：让观众产生一个必须继续看的问题"},
    },
    "required": ["title", "cold_open", "lines", "cliffhanger"],
}


def validate_script_lines(lines: List[Dict[str, Any]], step: str) -> None:
    """kind 必须合法，且台词必须有说话人 —— 配音取不到音色的行不该进生产线。"""
    if not lines:
        raise ValueError(f"{step}：剧本没有任何行，拒绝入库")
    for i, ln in enumerate(lines):
        kind = ln.get("kind")
        if kind not in LINE_KINDS:
            raise ValueError(f"{step}：lines[{i}].kind={kind!r} 不在 {LINE_KINDS} 内")
        if kind == "dialogue" and not (ln.get("speaker") or "").strip():
            raise ValueError(f"{step}：lines[{i}] 是台词但没有说话人，拒绝入库")


def render_script_body(cold_open: str, lines: List[Dict[str, Any]]) -> str:
    """结构化行 → 给人读的剧本串。库里同时存行表，给人读的那份不参与任何计算。"""
    kind_cn = {"dialogue": "台词", "narration": "旁白", "action": "画面"}
    out = [f"【冷开场】{cold_open}"]
    scene_so_far = None
    for i, ln in enumerate(lines, 1):
        scene = scene_seq_of(ln)
        if scene != scene_so_far:
            scene_so_far = scene
            out.append(f"—— 场 {scene} ——")
        emo = f"（{ln['emotion']}）" if ln.get("emotion") else ""
        out.append(f"{i:>3}. {kind_cn[ln['kind']]}｜{ln['speaker']}{emo}：{ln['text']}")
    return "\n".join(out)


async def write_episode_script(episode_id: str, *, model: str = DEFAULT_MODEL,
                               provider: str = "deepseek") -> Dict[str, Any]:
    """步骤 4：单集剧本。**行数与口播时长一律本地算**，模型只写内容。"""
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM drama_episodes WHERE id=?", (episode_id,))
        episode = await cur.fetchone()
        if not episode:
            raise ValueError(f"集不存在：{episode_id}")
        project_id = episode["project_id"]
        cur = await conn.execute("SELECT * FROM drama_projects WHERE id=?", (project_id,))
        project = await cur.fetchone()
        cur = await conn.execute(
            "SELECT candidate_label, episode_seconds, cut_points FROM drama_episode_plans "
            "WHERE project_id=? AND chosen=1", (project_id,))
        plan = await cur.fetchone()
        if not plan:
            raise ValueError("还没有选定分集方案（choose-plan），无法定位本集的原著范围")
        cur = await conn.execute(
            "SELECT * FROM drama_adaptation_bibles WHERE project_id=? "
            "ORDER BY version DESC LIMIT 1", (project_id,))
        bible = await cur.fetchone()
        if not bible:
            raise ValueError("还没有改编圣经，先跑 build-bible：剧本必须照着「改了什么/禁止改什么」写")
    windows = json.loads(plan["cut_points"] or "[]")
    window = next((w for w in windows if w.get("ep") == episode["seq"]), None)
    beats = (window or {}).get("beats") or []
    manual_refs = json.loads(episode["source_chapter_refs"] or "[]")
    if not beats and not manual_refs:
        raise ValueError(
            f"第 {episode['seq']} 集既没有节拍窗口也没有人工指定原著范围，"
            f"拒绝凭空写剧本（方案 {plan['candidate_label']} 的空窗集需先在分集方案里指定章节）。")

    payload = await _ask_json(
        get_prompt("adapt", ADAPT_SYSTEM_DEFAULT) + "\n\n写「单集剧本」。风格与政策由改编圣经规定，不许自行改政策：\n"
        f"叙述政策={BIBLE_POLICIES['narration_policy']}；对白政策={BIBLE_POLICIES['dialogue_policy']}；"
        f"开场政策={BIBLE_POLICIES['hook_policy']}；节奏政策={BIBLE_POLICIES['pacing_policy']}。\n"
        "lines 是逐行清单，kind 只能是 dialogue/narration/action；"
        "dialogue 行的 speaker 必须是具体人名（要拿去配音，不能留空），narration 行 speaker 填「旁白」。"
        "scene_seq 是场号：同一场内的多行必须共用同一个场号，场号从 1 开始按出现顺序递增，"
        "禁止每行都新开一场（一集通常 2~5 场）。"
        "禁止输出「他很害怕」这类被念出来的心理描述，把它转成行为。",
        f"书名：{project['title']}｜本集：第 {episode['seq']} 集｜单集时长预算：{episode['duration_seconds']}s\n"
        f"cold_open 只允许占前 1~3 秒：按 {DEFAULT_SPEECH_CPS} 字/秒算，**不超过 {int(3 * DEFAULT_SPEECH_CPS)} 个字**，"
        "超出的部分挪到后面的行里。\n"
        f"视觉风格：{bible['narrative_style'] or '（圣经未填）'}\n"
        f"绝对不许改动的东西：{bible['forbidden_changes']}\n"
        f"本集认领的原著节拍：{json.dumps(beats, ensure_ascii=False)}\n"
        f"人工指定原著范围：{json.dumps(manual_refs, ensure_ascii=False)}\n"
        f"人物规则：{bible['character_rules']}\n"
        f"世界规则：{bible['world_rules']}\n"
        f"本集改动授权：{bible['adaptation_changes']}\n\n"
        "结构必须是 Hook→Development→Escalation→Payoff/Cliffhanger（R08）。"
        f"行数预算约 {max(6, int(episode['duration_seconds'] // 6))} 行以内。",
        SCRIPT_SCHEMA, model=model, provider=provider, max_tokens=4000,
        novel_id=project["novel_id"], step=f"第{episode['seq']}集剧本")

    lines = _require_item_keys(payload, "lines", ["scene_seq", "kind", "speaker", "text"],
                               f"第{episode['seq']}集剧本")
    validate_script_lines(lines, f"第{episode['seq']}集剧本")

    speech = estimate_speech_seconds(lines)
    dialogue_count = sum(1 for ln in lines if ln["kind"] == "dialogue")
    narration_count = sum(1 for ln in lines if ln["kind"] == "narration")
    budget = episode["duration_seconds"] or plan["episode_seconds"]
    over = speech["est_speech_seconds"] > budget * (1 + EPISODE_TOLERANCE)
    cold_open_seconds = round(len(strip_punct(payload["cold_open"])) / DEFAULT_SPEECH_CPS, 1)

    script_id = _new_id()
    now = _now()
    basis = {
        "candidate_label": plan["candidate_label"],
        "bible_version": bible["version"],
        "beats_used": len(beats),
        "manual_chapter_refs": len(manual_refs),
        "lines_total": len(lines),
        "scene": scene_stats(lines),
        "speech": speech,
        "duration_budget_seconds": budget,
        "over_budget": bool(over),
        "cold_open_seconds": cold_open_seconds,
        "cold_open_over_3s": bool(cold_open_seconds > 3.0),
    }
    body = render_script_body(payload["cold_open"], lines)
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM drama_scripts "
                                 "WHERE episode_id=?", (episode_id,))
        version = (await cur.fetchone())["v"] + 1
        await conn.execute(
            "INSERT INTO drama_scripts (id, episode_id, version, cold_open, body, dialogue_count,"
            " narration_count, est_speech_seconds, source_bible_version, basis, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (script_id, episode_id, version, payload["cold_open"], body, dialogue_count,
             narration_count, int(round(speech["est_speech_seconds"])), bible["version"],
             json.dumps(basis, ensure_ascii=False), now))
        for i, ln in enumerate(lines, 1):
            await conn.execute(
                "INSERT INTO drama_script_lines (id, script_id, episode_id, seq, scene_seq, kind,"
                " speaker, text, emotion, est_speech_seconds, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (_new_id(), script_id, episode_id, i, scene_seq_of(ln), ln["kind"],
                 (ln.get("speaker") or "").strip(), ln["text"], (ln.get("emotion") or "").strip(),
                 line_speech_seconds(ln["kind"], ln["text"]), now))
        await conn.execute(
            "UPDATE drama_episodes SET title=?, opening_hook=?, cliffhanger=?, status='scripted',"
            " updated_at=? WHERE id=?",
            (payload["title"], payload["cold_open"], payload["cliffhanger"], now, episode_id))
        await conn.commit()
    logger.info("[漫剧] 单集剧本完成 %s 第%d集 v%d｜%d 行 %d 场（台词%d/旁白%d）｜口播 %.1fs / 预算 %ds%s",
                project_id[:8], episode["seq"], version, len(lines), scene_stats(lines)["scenes_total"],
                dialogue_count, narration_count,
                speech["est_speech_seconds"], budget, "｜超预算" if over else "")
    return {"script_id": script_id, "version": version, "dialogue_count": dialogue_count,
            "narration_count": narration_count, "lines_total": len(lines),
            "est_speech_seconds": speech["est_speech_seconds"],
            "duration_budget_seconds": budget, "speech_by_kind": speech["chars_by_kind"],
            **basis}


async def list_episodes(project_id: str) -> List[Dict[str, Any]]:
    """集清单 + 每集最新剧本与镜头进度（0 token）。没有剧本的集 script 返回 None，不给空壳。"""
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT e.*, s.id AS script_id, s.version AS script_version, s.dialogue_count,"
            " s.narration_count, s.est_speech_seconds, s.basis AS script_basis,"
            " (SELECT COUNT(*) FROM drama_script_lines l WHERE l.script_id=s.id) AS line_count,"
            " (SELECT GROUP_CONCAT(scene_seq) FROM drama_script_lines l2 WHERE l2.script_id=s.id"
            "   ORDER BY l2.seq) AS scene_seqs"
            " FROM drama_episodes e LEFT JOIN drama_scripts s"
            " ON s.episode_id = e.id AND s.version = (SELECT MAX(version) FROM drama_scripts"
            "     WHERE episode_id = e.id)"
            " WHERE e.project_id=? ORDER BY e.seq", (project_id,))
        rows = [dict(r) for r in await cur.fetchall()]
        cur = await conn.execute(
            "SELECT episode_id, COUNT(*) AS total,"
            " SUM(CASE WHEN best_image_media_id<>'' THEN 1 ELSE 0 END) AS imaged"
            " FROM drama_shots WHERE episode_id IN (SELECT id FROM drama_episodes WHERE project_id=?)"
            " GROUP BY episode_id", (project_id,))
        shots = {r["episode_id"]: dict(r) for r in await cur.fetchall()}

    out: List[Dict[str, Any]] = []
    for r in rows:
        basis = json.loads(r.pop("script_basis") or "{}") if r.get("script_id") else {}
        script = None
        if r.get("script_id"):
            # 场号健康度从**落库的行**算，不读 basis：旧剧本写于检查存在之前，
            # 读 basis 会让它们显示成"没有场号问题"。
            seqs = [x for x in str(r.get("scene_seqs") or "").split(",") if x != ""]
            scene = scene_stats([{"scene_seq": x} for x in seqs]) if seqs else (basis.get("scene") or {})
            script = {"id": r["script_id"], "version": r["script_version"],
                      "dialogue_count": r["dialogue_count"],
                      "narration_count": r["narration_count"],
                      "line_count": r["line_count"],
                      "est_speech_seconds": r["est_speech_seconds"],
                      "over_budget": bool(basis.get("over_budget")),
                      "cold_open_seconds": basis.get("cold_open_seconds"),
                      "scenes_total": scene.get("scenes_total"),
                      "scenes_degenerate": bool(scene.get("scenes_degenerate")),
                      "scene_out_of_order": bool(scene.get("scene_out_of_order"))}
        s = shots.get(r["id"], {"total": 0, "imaged": 0})
        out.append({**r, "source_chapter_refs": json.loads(r.get("source_chapter_refs") or "[]"),
                    "script": script,
                    "shots_total": s["total"], "shots_imaged": s["imaged"] or 0})
    return out


# ==================== 免费读：让界面重开时看得见已落库的产物（0 token） ====================

async def get_latest_story_graph(project_id: str) -> Optional[Dict[str, Any]]:
    """回读最新图谱并就地重算时长 —— 与 analyze 的返回同形，界面不必分两套渲染。"""
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT version, payload, source_refs FROM drama_story_graph WHERE project_id=? "
            "ORDER BY version DESC, created_at DESC LIMIT 1", (project_id,))
        row = await cur.fetchone()
    if not row:
        return None
    graph = json.loads(row["payload"])
    refs = json.loads(row["source_refs"] or "{}")
    chars = graph.get("category_chars")
    basis = graph.get("category_basis")
    if not isinstance(chars, dict) or not isinstance(basis, dict):
        # 修复前的旧图谱：分类字数是模型凑的，不拿来冒充估算结果
        return None
    runtime = estimate_runtime(chars)
    return {"story_graph_id": None, "version": row["version"],
            "sample_ratio": refs.get("sample_ratio", 0), "category_basis": basis,
            "graph": graph, **runtime}


async def list_episode_plans(project_id: str) -> List[Dict[str, Any]]:
    """回读 A~E 候选（含已选标记），把落库的 metrics/cut_points 还原成候选同形结构。"""
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT candidate_label, episode_seconds, episode_count, runtime_estimate_seconds,"
            " metrics, cut_points, chosen FROM drama_episode_plans WHERE project_id=?"
            " ORDER BY episode_seconds", (project_id,))
        rows = [dict(r) for r in await cur.fetchall()]
    out: List[Dict[str, Any]] = []
    for r in rows:
        m = json.loads(r["metrics"] or "{}")
        out.append({"candidate_label": r["candidate_label"],
                    "episode_seconds": r["episode_seconds"],
                    "episode_count": r["episode_count"],
                    "runtime_estimate_seconds": r["runtime_estimate_seconds"],
                    "planned_total_seconds": m.get("planned_total_seconds",
                                                   r["episode_seconds"] * r["episode_count"]),
                    "within_platform_total": bool(m.get("within_platform_total")),
                    "shots_per_episode_min": m.get("shots_per_episode_min", 0),
                    "notes": m.get("notes", ""),
                    "empty_window_eps": m.get("empty_window_eps", []),
                    "cut_basis": m.get("cut_basis", {}),
                    "chosen": bool(r["chosen"]),
                    "windows": json.loads(r["cut_points"] or "[]")})
    return out


async def get_latest_bible(project_id: str) -> Optional[Dict[str, Any]]:
    async with db() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM drama_adaptation_bibles WHERE project_id=?"
            " ORDER BY version DESC LIMIT 1", (project_id,))
        row = await cur.fetchone()
    if not row:
        return None
    r = dict(row)
    changes = json.loads(r["adaptation_changes"] or "[]")
    by_op: Dict[str, int] = {}
    for ch in changes:
        by_op[str(ch.get("operation"))] = by_op.get(str(ch.get("operation")), 0) + 1
    return {"bible_id": r["id"], "version": r["version"],
            "source_graph_version": r["source_graph_version"],
            "policies": {k: r[k] for k in ("narration_policy", "dialogue_policy",
                                           "hook_policy", "pacing_policy")},
            "changes_total": len(changes), "changes_by_operation": by_op,
            "forbidden_total": len(json.loads(r["forbidden_changes"] or "[]")),
            "character_rules_total": len(json.loads(r["character_rules"] or "[]")),
            "bible": {"narrative_style": r["narrative_style"],
                      "adaptation_changes": changes,
                      "forbidden_changes": json.loads(r["forbidden_changes"] or "[]")}}
