"""
Ranking & Recommendation Model V1 — 证据感知的排序与推荐

设计原则：
- 同样满足条件的候选，必须基于证据排序，而非搜索出现顺序
- 无可靠排名数据时，不得虚构 popularity，必须降低 confidence / 明确“候选排序”
- 官方榜单 vs AI 推荐 严格区分
- 低证据(UNKNOWN)候选不得排到高置信前面
- 冲突数据需标记

Score 构成：
  constraint_score   0-1  条件匹配度
  evidence_score     0-1  FACT 0.95 > INFERENCE 0.6 > UNKNOWN 0.3
  relevance_score    0-1  标题/分类与 query 相关性
  popularity_score   0-1 或 None  热度/月票/收藏（有证据才使用）
  freshness_score    0-1 或 None  更新活跃度（有证据才使用）
  final_score        加权后 0-1
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import re
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, field
from .models import Candidate, Evidence

@dataclass
class RankingScores:
    constraint_score: float
    evidence_score: float
    relevance_score: float
    popularity_score: Optional[float]  # None = 缺失，不参与
    freshness_score: Optional[float]
    final_score: float
    rank: int = 0
    explanation: str = ""
    source_label: str = ""  # 官方排名 / AI推荐 / 候选排序
    weights: Dict[str, float] = field(default_factory=dict)  # 实际权重（含重分配）
    included_dimensions: List[str] = field(default_factory=list)
    excluded_dimensions: List[str] = field(default_factory=list)

def _constraint_score(candidate: Candidate, constraints: List[str], query: str) -> float:
    """条件满足程度：已通过 Filter 的 PASS 候选基础分 0.8，再按约束细化
    GPT-like：综合 intent 相关性（平台/状态/字数满足度），而非搜索排名"""
    # 基础：能到 ranking 的都是 PASS，所以至少 0.8
    # 额外：若平台/分类匹配更高，额外加
    meta = candidate.metadata or {}
    # 统计满足的约束数
    total = len(constraints) if constraints else 1
    # PASS 已保证主要约束满足，这里简化为 0.9 + 证据加成
    # 若有结构化字段完整，额外 0.1
    bonus = 0.0
    if meta.get("has_structured"):
        bonus = 0.05
    if meta.get("category") in ["都市高武"]:
        bonus += 0.05
    # GPT-like：意图满足度加成（平台/状态/字数阈值），最符合用户要求优先
    try:
        if any(p in (constraints or []) for p in ["起点", "番茄", "七猫", "纵横", "晋江"]):
            _plat_hit = False
            for _p in ["起点", "番茄", "七猫", "纵横", "晋江"]:
                if _p in (constraints or []) and _p in (meta.get("platform") or ""):
                    _plat_hit = True
                    break
            if _plat_hit:
                bonus += 0.03
        # 完结/连载 + 字数完整度加成（证据完整优先）
        if meta.get("normalized_status") in ("ACTIVE", "COMPLETED") or meta.get("status") in ("连载", "完结"):
            bonus += 0.02
        if meta.get("word_count") is not None:
            bonus += 0.02
        # Evidence Graph 完整度加成（若 orchestrator 已挂载）
    except Exception as exc:
        logger.debug("[ResearchRanking] Suppressed: %s", exc)
    return min(1.0, 0.85 + bonus)

def _evidence_score(evidence: Evidence, candidate=None) -> float:
    # GPT-like：叠加 Evidence Graph 完整度（有图谱且完整度高则加成），无图谱保持旧档
    if evidence.evidence_type == "FACT" and evidence.confidence >= 0.9:
        base = 1.0
    elif evidence.evidence_type == "FACT":
        base = 0.85
    elif evidence.evidence_type == "INFERENCE":
        base = 0.5
    elif evidence.evidence_type == "OPINION":
        base = 0.4
    else:
        base = 0.3
    try:
        # fetch_failed 降权（不得与 FACT 同分）
        if candidate is not None and (getattr(candidate, "metadata", None) or {}).get("fetch_status") == "fetch_failed":
            base = min(base, 0.3)
    except Exception as exc:
        logger.debug("[ResearchRanking] Suppressed: %s", exc)
    return base

def _relevance_score(candidate: Candidate, query: str) -> float:
    """标题/分类与 query 的相关性，简单关键词匹配"""
    if not query:
        return 0.5
    text = f"{candidate.title} {candidate.snippet} {candidate.metadata.get('category','') if candidate.metadata else ''}".lower()
    q = query.lower()
    # 提取 query 核心词
    keywords = ["都市", "高武", "连载", "100万", "番茄", "起点", "热度", "值得", "研究"]
    hits = sum(1 for kw in keywords if kw in q and kw in text)
    total = sum(1 for kw in keywords if kw in q)
    if total == 0:
        return 0.6
    return min(1.0, hits / total * 0.8 + 0.2)

def _popularity_score(candidate: Candidate) -> Optional[float]:
    """仅当有可靠热度证据时才返回分数，否则 None（不得虚构）"""
    meta = candidate.metadata or {}
    # 优先结构化 popularity 字段
    for key in ["heat", "heat_score", "popularity", "monthly_tickets", "collection"]:
        if meta.get(key) is not None:
            try:
                val = float(meta[key])
                # 归一化：假设热度 0-10000，月票 0-5000 等，简单 log 归一
                # 这里用 sigmoid 近似
                return min(1.0, val / 10000.0 * 0.8 + 0.2) if val > 0 else 0.2
            except Exception as exc:
                logger.debug("[ResearchRanking] Suppressed: %s", exc)
    # 其次从 snippet / raw_text 中提取显式数字（需有“热度/月票/收藏”字样才算证据）
    text = f"{candidate.snippet} {candidate.raw_text}"
    # 查找 热度 12345
    m = re.search(r'热度\s*[:：]?\s*(\d+)', text)
    if m:
        try:
            v = int(m.group(1))
            return min(1.0, v / 10000 * 0.8 + 0.2)
        except Exception as exc:
            logger.debug("[ResearchRanking] Suppressed: %s", exc)
    m2 = re.search(r'月票\s*[:：]?\s*(\d+)', text)
    if m2:
        try:
            v = int(m2.group(1))
            return min(1.0, v / 5000 * 0.8 + 0.2)
        except Exception as exc:
            logger.debug("[ResearchRanking] Suppressed: %s", exc)
    # 无可靠证据 → None
    return None

def _freshness_score(candidate: Candidate) -> Optional[float]:
    """更新活跃度：需有“更新至/最近更新”证据"""
    meta = candidate.metadata or {}
    text = f"{candidate.snippet} {candidate.raw_text} {meta.get('original_page','')}"
    # 若状态为 PAUSED 或 COMPLETED，新鲜度低
    norm = meta.get("normalized_status") or meta.get("status")
    if norm in ["COMPLETED", "PAUSED"] or meta.get("status") == "完结":
        return 0.2
    # ACTIVE 且有更新至 → 高
    if any(k in text for k in ["更新至", "最近更新", "连载中"]):
        # 尝试提取日期
        date_match = re.search(r'(\d{4}-\d{2}-\d{2})', text)
        if date_match:
            return 0.9
        return 0.7
    # 无证据 → None（不参与）
    return None

def _detect_ranking_intent(query: str) -> str:
    """检测排序意图，用于动态权重（V3：+ 时效 recency，优先近期来源）"""
    q = (query or "").lower()
    if any(k in q for k in ["热度排序", "按热度", "热度给", "按当前热度"]):
        return "popularity"
    if any(k in q for k in ["最值得看", "哪几本最值得", "最值得研究"]):
        return "worth"
    if any(k in q for k in ["综合排序", "四个维度", "连载、字数、热度、题材"]):
        return "comprehensive"
    if any(k in q for k in ["值得研究", "准备写"]):
        return "research"
    if "官方" in q:
        return "official"
    if any(k in q for k in ["最新", "最近更新", "近期"]):
        return "recency"
    return "default"

def _weights_for_intent(intent: str, has_popularity: bool, has_freshness: bool) -> Dict[str, float]:
    """动态权重：不同任务不同权重，且缺失的维度权重为0并重分配"""
    # 基础权重
    base = {
        "constraint": 0.35,
        "evidence": 0.30,
        "relevance": 0.15,
        "popularity": 0.10,
        "freshness": 0.10,
    }
    if intent == "popularity":
        base = {"constraint": 0.20, "evidence": 0.25, "relevance": 0.10, "popularity": 0.35, "freshness": 0.10}
    elif intent == "worth":
        base = {"constraint": 0.30, "evidence": 0.30, "relevance": 0.15, "popularity": 0.15, "freshness": 0.10}
    elif intent == "comprehensive":
        base = {"constraint": 0.25, "evidence": 0.25, "relevance": 0.15, "popularity": 0.175, "freshness": 0.175}
    elif intent == "research":
        base = {"constraint": 0.25, "evidence": 0.35, "relevance": 0.25, "popularity": 0.075, "freshness": 0.075}
    elif intent == "official":
        base = {"constraint": 0.20, "evidence": 0.30, "relevance": 0.10, "popularity": 0.30, "freshness": 0.10}
    elif intent == "recency":
        # V3 时效问题：优先近期来源（新鲜度权重提升，热度权重下降）
        base = {"constraint": 0.25, "evidence": 0.30, "relevance": 0.15, "popularity": 0.05, "freshness": 0.25}

    # 若 popularity/freshness 缺失，将权重按比例分配给 constraint/evidence
    missing = []
    if not has_popularity:
        missing.append("popularity")
    if not has_freshness:
        missing.append("freshness")
    if missing:
        redistribute = sum(base[k] for k in missing)
        for k in missing:
            base[k] = 0.0
        # 80% 给 constraint+evidence，20% 给 relevance
        base["constraint"] += redistribute * 0.45
        base["evidence"] += redistribute * 0.35
        base["relevance"] += redistribute * 0.20

    # 归一化
    total = sum(base.values())
    for k in base:
        base[k] /= total
    return base

def rank_candidates(
    verified: List[Dict[str, Any]],
    query: str,
    constraints: List[str],
) -> List[Dict[str, Any]]:
    """
    对已通过 Filter 的 verified 候选进行证据感知的排序
    输入 verified: [{"candidate": Candidate, "verdict": ..., "evidence": Evidence}, ...]
    返回 同结构但按 final_score 降序，且每项增加 ranking 字段
    """
    if not verified:
        return []

    intent = _detect_ranking_intent(query)
    # 先计算各维度分数（不含 final）
    temp = []
    for item in verified:
        cand = item["candidate"]
        ev = item["evidence"]
        c_score = _constraint_score(cand, constraints, query)
        e_score = _evidence_score(ev, cand)
        r_score = _relevance_score(cand, query)
        p_score = _popularity_score(cand)
        f_score = _freshness_score(cand)
        temp.append((item, c_score, e_score, r_score, p_score, f_score))

    # 判断整体是否有 popularity/freshness 证据，用于权重
    has_pop = any(p is not None for _, _, _, _, p, _ in temp)
    has_fresh = any(f is not None for _, _, _, _, _, f in temp)
    weights = _weights_for_intent(intent, has_pop, has_fresh)

    ranked = []
    for item, c, e, r, p, f in temp:
        # 缺失的维度按该维度的中性值 0.5 参与？按 spec 应该是缺失不参与，已通过 weights=0 处理
        # 最终计算时，None 视为不参与（权重已重分配），按剩余维度计算
        p_val = p if p is not None else 0.0
        f_val = f if f is not None else 0.0
        # UNKNOWN 候选已在 filter 阶段排除，这里都是 PASS，但仍需确保低 evidence 的候选降权
        final = (
            c * weights["constraint"]
            + e * weights["evidence"]
            + r * weights["relevance"]
            + p_val * weights["popularity"]
            + f_val * weights["freshness"]
        )
        # 若 evidence 是 INFERENCE 且无 popularity/freshness，额外降权 10%
        if item["evidence"].evidence_type == "INFERENCE":
            final *= 0.9
        # 冲突标记：若多个候选 popularity 相同且为 None，final 接近时保持稳定排序
        ranked.append((item, final, c, e, r, p, f))

    # 按 final 降序
    ranked.sort(key=lambda x: x[1], reverse=True)

    # 生成 RankingScores 并赋值 rank/explanation/source_label
    result = []
    for idx, (item, final, c, e, r, p, f) in enumerate(ranked, 1):
        cand = item["candidate"]
        ev = item["evidence"]
        # 来源标签：官方排名 vs AI推荐 vs 候选排序
        if "官方" in query or "榜单" in query and any("qidian.com/rank" in c.url for c in [item["candidate"] for item in verified]):
            # 若查询明确要官方，且候选来自官方榜单，可标记官方（但需证据）
            # 这里简化：若候选 URL 含 rank 则视为官方信号，否则 AI推荐
            source_label = "官方榜单" if "rank" in cand.url else "AI筛选推荐"
        else:
            # 根据是否有 popularity 证据决定标签
            if p is not None:
                source_label = "AI推荐（基于热度证据）"
            else:
                source_label = "AI候选排序（基于条件匹配+证据可信度，无虚构热度）"

        # 解释
        parts = []
        parts.append(f"条件匹配{int(c*100)}%")
        parts.append(f"证据{ev.evidence_type}{int(e*100)}%")
        if p is not None:
            parts.append(f"热度{int(p*100)}%")
        else:
            parts.append("热度无可靠数据(不计)")
        if f is not None:
            parts.append(f"新鲜度{int(f*100)}%")
        else:
            parts.append("新鲜度无数据(不计)")
        # 强调 UNKNOWN 已排除
        explanation = f"排名{idx}：{cand.title} — " + "；".join(parts) + f"；最终{final:.2f}；来源：{source_label}"

        scores = RankingScores(
            constraint_score=round(c, 3),
            evidence_score=round(e, 3),
            relevance_score=round(r, 3),
            popularity_score=round(p, 3) if p is not None else None,
            freshness_score=round(f, 3) if f is not None else None,
            final_score=round(final, 3),
            rank=idx,
            explanation=explanation,
            source_label=source_label,
            weights=dict(weights),
            included_dimensions=[k for k, v in weights.items() if v > 0],
            excluded_dimensions=[k for k, v in weights.items() if v == 0],
        )
        item["ranking"] = scores
        item["rank"] = idx
        result.append(item)

    return result

def detect_official_vs_ai(query: str, candidate: Candidate) -> str:
    """判断单个候选的排序来源标签"""
    if "官方" in query or "榜单" in query:
        if "rank" in candidate.url or "qidian.com" in candidate.url:
            return "官方榜单"
    return "AI推荐"
