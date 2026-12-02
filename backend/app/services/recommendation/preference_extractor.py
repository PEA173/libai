from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, Any, Optional

@dataclass
class PreferenceResult:
    source: str  # explicit_preference | explicit_constraint | inferred_preference | none
    preferences: Dict[str, Any] = field(default_factory=dict)  # e.g. {"category": "都市高武", "status": "连载"}
    evidence: str = ""  # 证据原文
    confidence: float = 0.0
    gate_correction: Optional[str] = None  # 仅用于解释，不参与 Ranking

# 显式偏好关键词
_EXPLICIT_MARKERS = ["喜欢", "偏好", "想要", "最喜欢", "偏爱", "想看", "想要看", "希望是", "必须是"]
# 约束即偏好（显式）— 当用户直接写出分类/平台/状态时，视为显式
_CONSTRAINT_KEYS = ["category", "platform", "status", "word_count"]

def extract_preference(gate_result: Any, query: str) -> PreferenceResult:
    """
    使用 Gate 输出区分 explicit / inferred / none
    - gate_correction 仅用于解释，不参与 Ranking（只读）
    - 无明确偏好时 source=none，禁止臆造
    """
    raw = getattr(gate_result, "raw_text", query) if gate_result else query
    normalized = getattr(gate_result, "normalized_text", query) if gate_result else query
    selected_intent = getattr(gate_result, "selected_intent", None) if gate_result else None
    confidence = getattr(gate_result, "confidence", 0.0) if gate_result else 0.0
    # Gate 纠错仅用于透明解释
    gate_correction = None
    if gate_result and getattr(gate_result, "selected_correction", None):
        sc = gate_result.selected_correction
        gate_correction = f"{sc.from_token}->{sc.to_token} ({sc.reason})"

    # 1. 显式：raw 中直接包含偏好标记或明确约束
    # 若 intent 含 platform/category/limit 且 confidence 高，视为显式
    entities = {}
    if selected_intent and getattr(selected_intent, "entities", None):
        entities = selected_intent.entities or {}
    # 也尝试从 gate detected_entities
    if not entities and gate_result and getattr(gate_result, "detected_entities", None):
        entities = gate_result.detected_entities or {}

    # 检查显式标记
    has_explicit_marker = any(m in raw for m in _EXPLICIT_MARKERS)
    has_constraint_in_raw = False
    # 约束在 raw 中显式出现则为 explicit
    for key in ["都市", "高武", "玄幻", "连载", "完结", "番茄", "起点", "七猫"]:
        if key in raw:
            has_constraint_in_raw = True
            break

    preferences: Dict[str, Any] = {}
    if entities:
        # 映射 entities 到偏好
        if "category" in entities:
            preferences["category"] = entities["category"]
        if "platform" in entities:
            preferences["platform"] = entities["platform"]
        if "channel" in entities:
            preferences["channel"] = entities["channel"]
        if "limit" in entities:
            preferences["limit"] = entities["limit"]
        # 状态
        if "status" in entities:
            preferences["status"] = entities["status"]

    # 也从 query 文本直接提取（兜底）
    if "连载" in raw and "status" not in preferences:
        preferences["status"] = "ACTIVE"
    if "完结" in raw and "status" not in preferences:
        preferences["status"] = "COMPLETED"

    # 过滤仅 limit 的无意义偏好（“找5本书”无分类/平台）
    if preferences and set(preferences.keys()) == {"limit"}:
        return PreferenceResult(source="none", preferences={}, evidence="", confidence=0.0, gate_correction=gate_correction)

    # P1 区分：显式偏好 vs 显式约束 vs 推断偏好
    if preferences and has_explicit_marker:
        # 用户明确表达喜欢/偏好 — 真正的偏好
        return PreferenceResult(
            source="explicit_preference",
            preferences=preferences,
            evidence=f"用户原文显式偏好: {', '.join(preferences.keys())}",
            confidence=0.92,
            gate_correction=gate_correction,
        )
    if preferences and has_constraint_in_raw:
        # 本次任务约束（平台/分类/数量），不得冒充为用户偏好
        return PreferenceResult(
            source="explicit_constraint",
            preferences=preferences,
            evidence=f"本次任务约束: {', '.join(preferences.keys())}",
            confidence=0.90,
            gate_correction=gate_correction,
        )
    if preferences and not has_explicit_marker:
        # 仅通过 Gate 推断
        if confidence >= 0.70:
            return PreferenceResult(
                source="inferred_preference",
                preferences=preferences,
                evidence="基于 Gate 意图推断（上下文/领域词）",
                confidence=confidence * 0.8,
                gate_correction=gate_correction,
            )
        else:
            return PreferenceResult(source="none", preferences={}, evidence="", confidence=0.0, gate_correction=gate_correction)

    # 无偏好
    return PreferenceResult(source="none", preferences={}, evidence="", confidence=0.0, gate_correction=gate_correction)
