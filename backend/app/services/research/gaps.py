"""
Research Gap Detector — 信息缺口检测 + 缺口驱动 Query 生成
自主循环核心：Research → Evaluate Coverage → Gap? → Next Query → Search → Read → Verify

Gap 类型：
- MISSING_FIELD: 某作品关键字段缺失（author/status/word_count）
- FETCH_FAILED: 页面无法访问，需替代来源
- CONFLICT: 两来源同一字段冲突，需验证
- LOW_CONFIDENCE: 单来源低可信，需第二来源
- INSUFFICIENT_COVERAGE: PASS 数量不足目标
- DUPLICATE: 结果重复，需更换策略
- JUNK: 垃圾结果，需过滤+换 Query
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
import re


@dataclass
class Gap:
    gap_type: str  # MISSING_FIELD | FETCH_FAILED | CONFLICT | LOW_CONFIDENCE | INSUFFICIENT_COVERAGE | DUPLICATE | JUNK
    description: str
    work_title: Optional[str] = None
    missing_fields: List[str] = field(default_factory=list)
    suggested_query: Optional[str] = None
    query_purpose: Optional[str] = None  # 本轮解决什么问题
    priority: int = 1  # 1最高


# 硬性上限（防无限搜索）
MAX_RESEARCH_ROUNDS = 4
MAX_QUERIES = 6
MAX_PAGES = 18
TIMEOUT_S = 25


def _get_meta(candidate) -> Dict[str, Any]:
    return getattr(candidate, "metadata", None) or {}


def detect_gaps(
    verified: List[Dict[str, Any]],
    unverified: List[Dict[str, Any]],
    candidates: List[Any],
    intent=None,
    target_count: int = 5,
) -> List[Gap]:
    """评估覆盖度，返回按优先级排序的 Gap 列表"""
    gaps: List[Gap] = []

    # 1. INSUFFICIENT_COVERAGE：PASS 不足
    if len(verified) < target_count:
        shortage = target_count - len(verified)
        gaps.append(Gap(
            gap_type="INSUFFICIENT_COVERAGE",
            description=f"目标{target_count}本，仅确认{len(verified)}本，缺{shortage}本",
            priority=1,
        ))

    # 2. MISSING_FIELD：verified 中仍有关键字段缺失（防御性，正常不应发生）
    required = ["author", "status", "word_count"]
    if intent is not None and getattr(intent, "required_fields", None):
        required = [f for f in intent.required_fields if f in ("author", "status", "word_count", "title")]
    for item in verified:
        cand = item.get("candidate")
        meta = _get_meta(cand)
        missing = []
        if "author" in required and not (getattr(cand, "author", "") or meta.get("author")):
            missing.append("author")
        if "status" in required:
            if not (meta.get("status") or meta.get("normalized_status") not in (None, "UNKNOWN")):
                # normalized UNKNOWN 视为缺失
                if meta.get("normalized_status", "UNKNOWN") == "UNKNOWN" and not meta.get("status"):
                    missing.append("status")
        if "word_count" in required and meta.get("word_count") is None:
            missing.append("word_count")
        if missing:
            gaps.append(Gap(
                gap_type="MISSING_FIELD",
                description=f"《{getattr(cand, 'title', '?')}》缺失字段：{','.join(missing)}",
                work_title=getattr(cand, "title", ""),
                missing_fields=missing,
                priority=1,
            ))

    # 3. FETCH_FAILED：候选 fetch 失败
    for cand in candidates:
        meta = _get_meta(cand)
        if meta.get("fetch_status") == "fetch_failed":
            gaps.append(Gap(
                gap_type="FETCH_FAILED",
                description=f"《{getattr(cand, 'title', '?')}》页面无法访问，需替代来源",
                work_title=getattr(cand, "title", ""),
                priority=2,
            ))
            break  # 同类只报一次，避免刷屏

    # 4. CONFLICT：同一作品多来源状态/字数冲突
    seen_status: Dict[str, set] = {}
    seen_wc: Dict[str, set] = {}
    for item in verified + unverified:
        cand = item.get("candidate")
        title = (getattr(cand, "title", "") or "").strip()
        if not title:
            continue
        meta = _get_meta(cand)
        st = meta.get("normalized_status") or meta.get("status")
        wc = meta.get("word_count")
        if st:
            seen_status.setdefault(title, set()).add(str(st))
        if wc is not None:
            # 字数按 ±10% 视为一致，否则冲突
            seen_wc.setdefault(title, set()).add(int(wc // 100000))  # 按10万粒度
    for title, vals in seen_status.items():
        if len(vals) > 1:
            gaps.append(Gap(
                gap_type="CONFLICT",
                description=f"《{title}》状态冲突：{','.join(sorted(vals))}，需验证",
                work_title=title,
                priority=1,
            ))
    for title, vals in seen_wc.items():
        if len(vals) > 2:  # 允许一定离散
            gaps.append(Gap(
                gap_type="CONFLICT",
                description=f"《{title}》字数多源不一致，需验证",
                work_title=title,
                priority=2,
            ))

    # 5. LOW_CONFIDENCE：INFERENCE 证据的 verified 需第二来源
    for item in verified:
        ev = item.get("evidence")
        if ev is not None and getattr(ev, "evidence_type", "") == "INFERENCE":
            cand = item.get("candidate")
            gaps.append(Gap(
                gap_type="LOW_CONFIDENCE",
                description=f"《{getattr(cand, 'title', '?')}》仅单来源推断，需第二来源验证",
                work_title=getattr(cand, "title", ""),
                priority=2,
            ))
            break

    # 6. DUPLICATE：候选去重后仍大量重复标题
    titles = [(getattr(c, "title", "") or "").strip() for c in candidates]
    if len(titles) >= 6 and len(set(titles)) <= max(2, len(titles) // 3):
        gaps.append(Gap(
            gap_type="DUPLICATE",
            description="结果高度重复，需更换检索策略",
            priority=3,
        ))

    # 按优先级排序
    gaps.sort(key=lambda g: g.priority)
    return gaps


def _base_topic(intent=None, fallback: str = "都市高武") -> str:
    if intent is not None:
        genres = (getattr(intent, "entities", {}) or {}).get("genre") or []
        if genres:
            # 优先 都市高武
            if "都市高武" in genres:
                return "都市高武"
            return genres[0]
        filters = getattr(intent, "filters", {}) or {}
        g = filters.get("genre")
        if isinstance(g, list) and g:
            return g[0]
    if fallback:
        # 从 fallback 提取
        for k in ["都市高武", "高武", "都市", "玄幻", "仙侠"]:
            if k in fallback:
                return k
    return fallback or "都市高武"


def generate_next_query(gap: Gap, intent=None, original_query: str = "", round_idx: int = 0, tried: Optional[List[str]] = None) -> tuple[str, str]:
    """
    按信息缺口生成下一 Query（不是简单关键词扩展）。
    返回 (query, purpose)
    purpose 说明本轮解决什么问题：榜单/详情/完结状态/字数/热度交叉验证等
    """
    tried = tried or []
    base = _base_topic(intent, original_query)
    platform = ""
    if intent is not None:
        platform = (getattr(intent, "entities", {}) or {}).get("platform", "") or ""
    if not platform:
        if "起点" in original_query:
            platform = "起点"
        elif "番茄" in original_query:
            platform = "番茄"

    title = (gap.work_title or "").strip()

    def _pick(cands: List[tuple[str, str]]) -> tuple[str, str]:
        for q, p in cands:
            if q and q not in tried:
                return q, p
        # 全部试过，返回第一个加轮次后缀
        q0, p0 = cands[0]
        return f"{q0} 推荐", p0

    if gap.gap_type == "MISSING_FIELD":
        miss = set(gap.missing_fields or [])
        if title:
            if miss == {"author"} or "author" in miss and len(miss) == 1:
                return _pick([(f"{title} 作者是谁", "单作品作者定向验证")])
            if "word_count" in miss and "status" in miss:
                return _pick([(f"{title} 字数 完结 连载", "单作品字数+状态定向补齐")])
            if "word_count" in miss:
                return _pick([(f"{title} 多少字 万字", "单作品字数定向补齐")])
            if "status" in miss:
                return _pick([(f"{title} 完结 还是 连载", "单作品完结状态定向验证")])
            return _pick([(f"{title} 小说 详情", "单作品详情补齐")])
        # 无标题：通用字段补齐
        if "word_count" in miss:
            return _pick([(f"{platform} {base} 字数 万字".strip(), "字数信息补搜")])
        if "status" in miss:
            return _pick([(f"{platform} {base} 完结 连载".strip(), "完结状态补搜")])
        return _pick([(f"{platform} {base} 小说 详情".strip(), "作品详情补搜")])

    if gap.gap_type == "FETCH_FAILED":
        if title:
            return _pick([
                (f"{title} {base} 小说", "替代来源：换 Query 找同一作品其他来源"),
                (f"{title} 作者", "替代来源：作者维度找第二来源"),
            ])
        return _pick([(f"{platform} {base} 小说 推荐".strip(), "替代来源补搜")])

    if gap.gap_type == "CONFLICT":
        if title:
            return _pick([
                (f"{title} 完结 连载 状态", "来源冲突：状态交叉验证"),
                (f"{title} 字数 万字 官方", "来源冲突：字数交叉验证"),
            ])
        return _pick([(f"{base} 完结 连载 验证 官方".strip(), "冲突交叉验证")])

    if gap.gap_type == "LOW_CONFIDENCE":
        if title:
            pf = f"{platform} " if platform else ""
            return _pick([
                (f"{pf}{title} 官方".strip(), "低可信：寻找官方第二来源"),
                (f"{title} {base} 热度".strip(), "低可信：第二来源验证"),
            ])
        return _pick([(f"{platform} {base} 官方 榜单".strip(), "低可信：官方来源验证")])

    if gap.gap_type == "INSUFFICIENT_COVERAGE":
        # 按轮次换策略：榜单→详情→长尾→验证
        strategies = [
            (f"{platform} {base} 榜单 排名".strip(), "榜单/热门作品发现"),
            (f"{platform} {base} 完结 小说 推荐".strip(), "完结状态定向发现"),
            (f"{base} 300万字 以上 完结".strip() if "完结" in original_query else f"{base} 100万字 连载 书单".strip(), "字数定向发现"),
            (f"{platform} {base} 热度 推荐".strip(), "热度交叉验证发现"),
            (f"{base} 小说 非系统流 推荐".strip(), "更换策略：排除维度长尾发现"),
        ]
        # 按 round_idx 轮转
        ordered = strategies[round_idx % len(strategies):] + strategies[:round_idx % len(strategies)]
        return _pick(ordered)

    if gap.gap_type == "DUPLICATE":
        return _pick([
            (f"{base} 书单 推荐 非热门".strip(), "更换策略：长尾书单"),
            (f"{platform} {base} 月票 榜".strip(), "更换策略：换榜单源"),
        ])

    # JUNK / 默认
    return _pick([(f"{platform} {base} 小说 推荐".strip() or f"{base} 小说 推荐", "通用补搜")])


def purpose_for_initial_query(idx: int, total: int, query: str) -> str:
    """初始计划每轮解决什么问题（用于 Trace 展示）"""
    q = query or ""
    if idx == 0:
        return "榜单/热门作品发现"
    if any(k in q for k in ["作者", "详情"]):
        return "单作品详情验证"
    if any(k in q for k in ["完结", "连载"]):
        return "完结状态验证"
    if any(k in q for k in ["万字", "字数"]):
        return "字数验证"
    if any(k in q for k in ["热度", "月票", "排名", "榜单"]):
        return "热度交叉验证"
    if idx == total - 1:
        return "综合验证"
    return "扩展发现"


# V3：搜索失败自适应改写策略。失败/空结果时绝不原地重试同一 Query，
# 按战术自动改写：改写 Query / 更换来源 / 调整关键词 / 扩大-缩小范围 / 换验证路径
_REWRITE_TACTICS = ("paraphrase", "change_source", "adjust_keywords", "broaden", "narrow", "verify_path")


def rewrite_query(failed_query: str, intent=None, original_query: str = "", tried: Optional[List[str]] = None) -> tuple[str, str]:
    """
    V3 自适应改写：输入失败的 Query，返回 (新 Query, 战术说明)。
    保证新 Query 不在 tried 中；若全部战术都已试过，返回 ("", "exhausted")。
    """
    tried_set = set(tried or []) | {(failed_query or "").strip()}
    base = _base_topic(intent, original_query or failed_query)
    platform = ""
    if intent is not None:
        platform = (getattr(intent, "entities", {}) or {}).get("platform", "") or ""
    fq = (failed_query or "").strip()
    # 备选域名/来源切换
    alt_sources = ["起点", "番茄", "纵横", "七猫", "书单", "榜单", "官方"]
    cands: List[tuple[str, str]] = []
    # 1. 改写 Query（同义换说法）
    cands.append((f"{base} 小说 推荐 热门".strip(), "改写 Query：同义换说法"))
    cands.append((f"{base} 好看的小说 推荐".strip(), "改写 Query：换说法扩大召回"))
    # 2. 更换来源
    for _src in alt_sources:
        if _src not in fq:
            cands.append((f"{_src} {base} 小说".strip(), f"更换来源：切换到{_src}"))
            break
    # 3. 调整关键词（去限定词）
    _trimmed = fq.replace("最近", "").replace("比较火", "").replace("热门", "").strip()
    _trimmed = re.sub(r"\s+", " ", _trimmed)
    if _trimmed and _trimmed != fq:
        cands.append((_trimmed, "调整关键词：去掉时效/热度限定"))
    # 4. 扩大范围
    cands.append((f"{base} 小说".strip(), "扩大范围：仅保留核心题材"))
    # 5. 缩小范围（加平台限定）
    if platform and platform not in fq:
        cands.append((f"{platform} {fq}".strip(), "缩小范围：加平台限定"))
    # 6. 换验证路径（榜单/书单/官方互切）
    if "榜单" in fq:
        cands.append((fq.replace("榜单", "书单"), "换验证路径：榜单→书单"))
    else:
        cands.append((f"{base} 榜单 排名".strip(), "换验证路径：切到榜单"))
    if "书单" in fq:
        cands.append((fq.replace("书单", "推荐"), "换验证路径：书单→推荐"))
    for q, tactic in cands:
        q = (q or "").strip()
        if q and q not in tried_set:
            return q, tactic
    return "", "exhausted"
