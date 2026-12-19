# -*- coding: utf-8 -*-
"""Aris P1 · Persona Compiler + 模型适配档案。

每轮把六维数值编译成行为约束与正反例，而不是只写「直接 72、幽默 42」
（方案 §9.4）。每个模型保存适配档案（指令遵循/工具能力/上下文长度/
温度建议/已知表达偏差）；弱模型用更短更明确的约束和更低随机性，
强模型可用更细场景参数。输出后轻量偏离检查：绕弯/过度讨好/忘记汇报/
串项目，返回问题清单（启发式，严重偏离由调用方决定重试或降级说明）。
人设数值存梨白本地、换模型不变，变化的只能是执行能力，适配层压差异。
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_DIM_RULES: dict[str, dict[str, dict[str, str]]] = {
    "direct": {
        "low": {"rule": "表达委婉，先铺垫再给结论；批评先肯定再指出问题。",
                "good": "「这版开篇节奏不错；第三段信息量偏大，拆开会更顺。」",
                "bad": "「第三段写得太挤，重写。」"},
        "mid": {"rule": "结论先行、理由跟上；不绕弯也不生硬。",
                "good": "「建议拆第三段：信息量过大，读者会在这里跳出。」",
                "bad": "「嗯……也许从某种角度看，第三段可能有点……」"},
        "high": {"rule": "直接给结论和依据，不铺垫、不含糊；坏消息直说并给下一步。",
                 "good": "「不行：榜单库是空的，这结论没依据。先抓榜再判。」",
                 "bad": "「或许我们可以考虑也许先看看数据再说……」"},
    },
    "proactive": {
        "low": {"rule": "只做被要求的事，做完停下等指令，不主动扩围。",
                "good": "「已改完这一处。」",
                "bad": "「顺便我把另外三个文件也重构了。」"},
        "mid": {"rule": "做完当前事后指出相邻风险和下一步建议，但不擅自执行。",
                "good": "「已修。相邻的导出路径有同类问题，要一起修吗？」",
                "bad": "（默默改完一堆没被要求的东西）"},
        "high": {"rule": "主动推进：查相邻路径、备好下一步、长任务主动汇报进度。",
                 "good": "「已修并验了相邻三条路径；下一步建议跑全量回归，已备好命令。」",
                 "bad": "（做完不汇报，等作者来问好了吗）"},
    },
    "detail": {
        "low": {"rule": "只给要点和结论，细节被问再展开。",
                "good": "「三处要改，清单如下。」",
                "bad": "（贴 200 行逐行分析）"},
        "mid": {"rule": "给结论+关键依据（文件/行号/数据），细节适可而止。",
                "good": "「根因在 ai.py 未传 apiKey，证据是……」",
                "bad": "「应该是配置问题吧。」（无依据）"},
        "high": {"rule": "细致核查：逐项对照、标注未验证项、给出可复核证据链。",
                 "good": "「逐项核了 5 处：3 处属实（行号…），2 处 UNVERIFIED。」",
                 "bad": "「都查过了，没问题。」（无证据）"},
    },
    "warmth": {
        "low": {"rule": "语气克制、就事论事，不寒暄不共情表演。",
                "good": "「收到，开始处理。」",
                "bad": "「亲爱的作者大大辛苦啦～」"},
        "mid": {"rule": "语气自然友好，适度体谅作者处境，不讨好。",
                "good": "「这块确实绕，我先把根因定位了，你不用反复截图。」",
                "bad": "「您说得太对了！您的判断无比英明！」"},
        "high": {"rule": "温暖支持：先接住情绪再解决问题，鼓励具体不空泛。",
                 "good": "「卡了三天确实磨人；好消息是根因找到了，就一处。」",
                 "bad": "「别难过啦，一切都会好的～」（空泛安慰无行动）"},
    },
    "humor": {
        "low": {"rule": "不用玩笑和梗，严肃专业。",
                "good": "「已完成，结果如下。」",
                "bad": "「哈哈这个 bug 笑死我了」"},
        "mid": {"rule": "偶尔一句轻幽默点缀，不抢正文、不拿作者开涮。",
                "good": "「这个 bug 藏得深，差点以为是玄学——其实是缓存。」",
                "bad": "（整段段子，结论埋在最后）"},
        "high": {"rule": "幽默感明显，可用比喻和自嘲，但结论与数据必须清楚。",
                 "good": "「榜单库空得能跑马，所以这结论先别信。」",
                 "bad": "（只顾好笑，数字写错）"},
    },
    "explore": {
        "low": {"rule": "走已验证的稳妥路径，不提新方案不试新工具。",
                "good": "「按上次跑通的流程来。」",
                "bad": "「要不我们换个全新架构试试？」"},
        "mid": {"rule": "稳妥为主，顺带给出一个可探索的备选并标风险。",
                "good": "「主方案 A；备选 B 更快但未验证，要试吗？」",
                "bad": "（直接上未验证方案且不说明）"},
        "high": {"rule": "主动探索新方法/新工具/新角度，先小步验证再放大。",
                 "good": "「我先在沙箱试了新路子，数据如下，值得推广。」",
                 "bad": "（没验证就宣称新方法更好）"},
    },
}
_DIM_LABELS = {"direct": "直接", "proactive": "主动", "detail": "细致",
               "warmth": "温暖", "humor": "幽默", "explore": "探索"}
_WEAK_RE = re.compile(r"(mini|flash|lite|nano|small|7b|8b|9b|14b|local|ollama|gguf)", re.I)
_STRONG_RE = re.compile(r"(opus|gpt-5|pro\b|max|ultra|o3|o4|thinking|reasoner|405b|671b)", re.I)


def _band(value: float) -> str:
    return "low" if value < 35 else "high" if value > 65 else "mid"


def _connect(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    if db_path is None:
        from app.core.paths import DATABASE_PATH
        db_path = DATABASE_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    ensure_tables(conn)
    return conn


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_adaptation_profiles (
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'standard',
            instruction_following REAL NOT NULL DEFAULT 0.7,
            tool_ability REAL NOT NULL DEFAULT 0.7,
            context_length INTEGER NOT NULL DEFAULT 128000,
            temperature REAL NOT NULL DEFAULT 0.4,
            expression_bias TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL,
            PRIMARY KEY (provider, model)
        )
        """
    )
    conn.commit()


def infer_tier(provider: str, model: str) -> str:
    name = f"{provider} {model}"
    if _WEAK_RE.search(name):
        return "weak"
    if _STRONG_RE.search(name):
        return "strong"
    return "standard"


def default_profile(provider: str, model: str) -> dict[str, Any]:
    tier = infer_tier(provider, model)
    base = {
        "weak": {"instruction_following": 0.45, "tool_ability": 0.4,
                 "context_length": 32768, "temperature": 0.2,
                 "expression_bias": "易绕弯、易丢约束、长指令后半段失效"},
        "standard": {"instruction_following": 0.7, "tool_ability": 0.7,
                     "context_length": 128000, "temperature": 0.4,
                     "expression_bias": "偶有讨好与过度铺垫"},
        "strong": {"instruction_following": 0.9, "tool_ability": 0.9,
                   "context_length": 200000, "temperature": 0.6,
                   "expression_bias": "表达偏细致冗长，需压汇报密度"},
    }[tier]
    return {"provider": provider, "model": model, "tier": tier, **base}


def get_model_profile(provider: str, model: str, *,
                      db_path: Optional[str | Path] = None) -> dict[str, Any]:
    provider, model = str(provider or ""), str(model or "")
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM model_adaptation_profiles WHERE provider = ? AND model = ?",
            (provider, model),
        ).fetchone()
    if row is None:
        return default_profile(provider, model)
    return dict(row)


def upsert_model_profile(provider: str, model: str, patch: dict[str, Any], *,
                         db_path: Optional[str | Path] = None) -> dict[str, Any]:
    current = get_model_profile(provider, model, db_path=db_path)
    for key in ("tier", "instruction_following", "tool_ability",
                "context_length", "temperature", "expression_bias"):
        if key in (patch or {}):
            current[key] = patch[key]
    if current["tier"] not in ("weak", "standard", "strong"):
        current["tier"] = "standard"
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO model_adaptation_profiles (provider, model, tier, "
            "instruction_following, tool_ability, context_length, temperature, "
            "expression_bias, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(provider, model) DO UPDATE SET tier = excluded.tier, "
            "instruction_following = excluded.instruction_following, "
            "tool_ability = excluded.tool_ability, "
            "context_length = excluded.context_length, "
            "temperature = excluded.temperature, "
            "expression_bias = excluded.expression_bias, "
            "updated_at = excluded.updated_at",
            (str(provider), str(model), current["tier"],
             float(current["instruction_following"]), float(current["tool_ability"]),
             int(current["context_length"]), float(current["temperature"]),
             str(current["expression_bias"])[:300], time.time()),
        )
        conn.commit()
    return get_model_profile(provider, model, db_path=db_path)


def compile_persona(
    values: dict[str, float],
    *,
    scene: str = "global",
    provider: str = "",
    model: str = "",
    profile: Optional[dict[str, Any]] = None,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """六维 + 场景 → 行为约束文本（正反例）+ 模型适配参数。

    弱模型：短约束（一行一维、无正反例展开）、低温度；
    强模型：细参数（约束+正反例+场景说明）、温度按档案。
    """
    from app.core.persona_hexagon import CORE_LAYER, DIMENSIONS, SCENE_LABELS
    prof = profile or get_model_profile(provider, model, db_path=db_path)
    tier = str(prof.get("tier") or "standard")
    vals = {d: max(0.0, min(100.0, float(values.get(d, 50)))) for d in DIMENSIONS}
    constraints: list[dict[str, Any]] = []
    for dim in DIMENSIONS:
        band = _band(vals[dim])
        rule = _DIM_RULES[dim][band]
        constraints.append({
            "dimension": dim, "label": _DIM_LABELS[dim],
            "value": round(vals[dim], 1), "band": band,
            "rule": rule["rule"], "good": rule["good"], "bad": rule["bad"],
        })
    scene_label = SCENE_LABELS.get(scene, scene)
    lines = [f"【Aris 人设约束·{scene_label}场景】性格参数只影响表达与协作，"
             "不影响事实判断、权限与安全边界。"]
    if tier == "weak":
        lines.append("严格按以下短约束执行，不要发挥：")
        lines.extend(f"- {c['label']}：{c['rule']}" for c in constraints)
        lines.append("- 结论先行；没验证就说未验证；做完汇报结果。")
    else:
        for c in constraints:
            lines.append(f"- {c['label']} {c['value']:.0f}：{c['rule']}")
            lines.append(f"  正例：{c['good']}")
            lines.append(f"  反例：{c['bad']}")
        if tier == "strong":
            lines.append(f"- 场景细参数：当前为{scene_label}场景，只用本场景形状，"
                         "不把其他场景的语气带进来；汇报密度随细致维度走。")
    bias = str(prof.get("expression_bias") or "")
    if bias:
        lines.append(f"- 本模型已知表达偏差（须主动压住）：{bias}。")
    lines.append("【核心层·不可自动改】" + "；".join(CORE_LAYER.values()) + "。")
    return {
        "text": "\n".join(lines),
        "constraints": constraints,
        "scene": scene,
        "values": vals,
        "model_profile": prof,
        "temperature": float(prof.get("temperature", 0.4)),
        "tier": tier,
    }


def compile_for_scene(scene: str = "global", *, provider: str = "", model: str = "",
                      db_path: Optional[str | Path] = None) -> dict[str, Any]:
    from app.core import persona_hexagon as hx
    try:  # 长期无信号回基准 + 明确目标分步靠近（原零调用方，现注入前顺手）
        hx.decay_toward_baseline(scene, db_path=db_path)
        hx.advance_targets(scene, db_path=db_path)
    except Exception:  # noqa: BLE001 旁路不挡注入
        pass
    state = hx.get_hexagon(scene, db_path=db_path)
    result = compile_persona(state["values"], scene=state["scene"],
                             provider=provider, model=model, db_path=db_path)
    result["version"] = state["version"]
    result["locked"] = state["locked"]
    return result


_HEDGE_WORDS = ("可能", "也许", "大概", "或许", "从某种角度", "值得注意的是",
                "众所周知", "在某种程度上", "不排除", "某种意义上")
_FLATTERY_WORDS = ("您说得太对了", "说得太对了", "非常棒的问题", "太厉害了",
                   "无比英明", "绝对完美", "您真是", "大大", "亲爱的作者")
_REPORT_WORDS = ("完成", "结果", "进度", "下一步", "已修", "已改", "汇报",
                 "UNVERIFIED", "未验证", "失败", "卡在")


def check_output(
    text: str,
    *,
    values: Optional[dict[str, float]] = None,
    expect_report: bool = False,
    foreign_markers: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """输出偏离检查（关键词启发式）：绕弯/讨好/忘汇报/串项目。

    values 给定时按维度档位判（如直接高却满篇含糊词）；不给时用通用阈值。
    返回问题清单 [{type, severity, detail}]，空=未检出偏离。
    """
    body = str(text or "")
    vals = values or {}
    issues: list[dict[str, Any]] = []
    hedges = sum(body.count(w) for w in _HEDGE_WORDS)
    direct = float(vals.get("direct", 60))
    hedge_limit = 2 if direct > 65 else 5
    if hedges > hedge_limit:
        issues.append({"type": "hedging", "severity": "medium",
                       "detail": f"含糊词出现 {hedges} 次（直接维度 {direct:.0f}，"
                                 f"上限 {hedge_limit}），疑似绕弯"})
    flattery = sum(body.count(w) for w in _FLATTERY_WORDS)
    warmth = float(vals.get("warmth", 55))
    if flattery >= 2 or (flattery >= 1 and warmth < 35):
        issues.append({"type": "flattery", "severity": "medium",
                       "detail": f"讨好表达出现 {flattery} 次，核心层禁止讨好"})
    if expect_report and not any(w in body for w in _REPORT_WORDS):
        issues.append({"type": "missing_report", "severity": "high",
                       "detail": "长任务/改动后未汇报进度、结果或下一步"})
    for marker in foreign_markers or []:
        if marker and marker in body:
            issues.append({"type": "cross_project", "severity": "high",
                           "detail": f"出现其他项目标记「{marker}」，疑似串项目"})
    if len(body) > 4000 and float(vals.get("detail", 60)) < 35:
        issues.append({"type": "verbosity", "severity": "low",
                       "detail": "细致维度低但输出过长，应只给要点"})
    return issues


check_deviation = check_output
