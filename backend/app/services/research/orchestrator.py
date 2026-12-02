"""
ResearchOrchestrator - 统一检索入口（V3：委托 ResearchController）

V3 架构：User Query → Context Resolver → Intent Understanding → Research Planner
→ Research Controller（大脑）→ Answer Synthesizer → 对应 AI 助手

本模块保留全部 phase helpers（Search / Fetch / Read / Extract，复用现有
SearchService 与 web_read，不另建系统）与 ResearchOrchestrator 公共 API；
实际决策循环由 controller.ResearchController 执行（同一套系统）。
"""
import asyncio
import logging
import re
import time
from typing import List, Dict, Any, Tuple
from urllib.parse import urlparse

from .models import ResearchTask, ResearchPlan, Candidate, FilterResult, ResearchEvidencePack
from .candidate_filter import filter_candidates
from .evidence import build_evidence, dedup_sources, canonical_domain

logger = logging.getLogger(__name__)

# 安全边界：max_time（保持旧档兼容，Controller 复用）
_MAX_TIME_S = {
    "S0": 2,
    "S1": 5,
    "S2": 12,
    "S3": 18,
    "S4": 25,
}

# 硬性上限（防无限搜索，Controller 复用）
_MAX_RESEARCH_ROUNDS = 4
_MAX_PAGES = 18


async def _search_once(query: str, max_results: int = 8) -> List[Candidate]:
    """
    单次检索：调用现有 SearchService (DDG+Bing)
    保持与 ai.py 相同的 provider 逻辑
    """
    try:
        from app.core.search_provider import get_search_service
        svc = get_search_service()
        results = await svc.search(query, max_results=max_results)
        cands = []
        for r in results:
            cands.append(Candidate(
                title=r.title or "",
                author="",
                url=r.url or "",
                snippet=r.snippet or "",
                source=r.source or "",
                raw_text=f"{r.title} {r.snippet}",
                metadata={"rank": r.rank}
            ))
        return cands
    except Exception as e:
        logger.warning(f"[ResearchOrchestrator] search failed query={query[:30]} err={e}")
        return []

async def _web_read_candidate(candidate: Candidate, timeout: int = 8) -> Candidate:
    """
    对单个候选读取原始详情页并提取结构化元数据
    复用现有 web_read (Jina)，失败不阻断
    显式标记 fetch_status（ok / fetch_failed / snippet_only）
    """
    if not candidate.url or not candidate.url.startswith("http"):
        try:
            candidate.metadata["fetch_status"] = "fetch_failed"
        except Exception as exc:
            logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
        return candidate
    if not any(d in candidate.url for d in ["qidian.com", "fanqienovel.com", "zongheng.com", "qimao.com", "jjwxc.net", "ciweimao.com"]):
        try:
            from urllib.parse import unquote, parse_qs, urlparse as _up
            if "duckduckgo.com" in candidate.url and "uddg=" in candidate.url:
                decoded = unquote(candidate.url.split("uddg=")[-1].split("&")[0])
                if any(d in decoded for d in ["qidian.com", "fanqienovel.com", "zongheng.com", "qimao.com"]):
                    candidate.url = decoded
                else:
                    candidate.metadata["fetch_status"] = "snippet_only"
                    return candidate
            else:
                candidate.metadata["fetch_status"] = "snippet_only"
                return candidate
        except Exception:
            try:
                candidate.metadata["fetch_status"] = "snippet_only"
            except Exception as exc:
                logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
            return candidate
    try:
        from app.services.agent_reach_bridge import web_read
        from app.services.research.structured_extractor import extract_structured_metadata
        content = await asyncio.wait_for(web_read(candidate.url), timeout=timeout)
        if content and not content.startswith("[错误]"):
            candidate.metadata["original_page"] = content[:4000]
            candidate.metadata["has_structured"] = True
            candidate.metadata["fetch_status"] = "ok"
            structured = extract_structured_metadata(candidate.url, content, candidate.title)
            for key in ["title", "author", "platform", "category", "status", "word_count", "word_count_text"]:
                if structured.get(key) is not None:
                    candidate.metadata[key] = structured[key]
            for key in ["status_raw", "normalized_status"]:
                if structured.get(key) is not None:
                    candidate.metadata[key] = structured[key]
            candidate.raw_text = (candidate.raw_text or "") + "\n" + content[:4000]
            if structured.get("title"):
                candidate.title = structured["title"]
            if structured.get("author"):
                candidate.author = structured["author"]
        else:
            candidate.metadata["fetch_status"] = "fetch_failed"
    except Exception as e:
        logger.debug(f"web_read candidate failed {candidate.url[:40]} {e}")
        try:
            candidate.metadata["fetch_status"] = "fetch_failed"
        except Exception as exc:
            logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
    return candidate

async def _enrich_candidates_v2(candidates: list[Candidate], query: str, max_enrich: int = 6, timeout: int = 8) -> int:
    """
    批量结构化富化：对作品类任务的候选并发读取详情页
    复用 web_read，不新增 REACH。返回实际尝试读取的页面数。
    """
    from app.services.research.structured_extractor import is_novel_task, is_novel_url
    if not is_novel_task(query):
        for c in candidates:
            try:
                c.metadata.setdefault("fetch_status", "snippet_only")
            except Exception as exc:
                logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
        return 0
    to_enrich = []
    for cand in candidates:
        if len(to_enrich) >= max_enrich:
            break
        if cand.metadata.get("has_structured"):
            continue
        if is_novel_url(cand.url) or any(k in (cand.snippet or "") for k in ["万字", "连载", "完结", "作者"]):
            to_enrich.append(cand)
    if not to_enrich:
        to_enrich = [c for c in candidates[:max_enrich] if c.url and c.url.startswith("http")][:max_enrich]
    if not to_enrich:
        return 0
    try:
        await asyncio.gather(*[_web_read_candidate(c, timeout=timeout) for c in to_enrich], return_exceptions=True)
    except Exception as e:
        logger.debug(f"enrich gather failed {e}")
    try:
        _sel = set(id(c) for c in to_enrich)
        for c in candidates:
            if id(c) not in _sel and "fetch_status" not in c.metadata:
                c.metadata["fetch_status"] = "snippet_only"
    except Exception as exc:
        logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
    return len(to_enrich)

class ResearchOrchestrator:
    """公共 API 保持兼容；执行委托给 ResearchController（同一套系统）"""

    def __init__(self, plan: ResearchPlan, original_query: str, task: ResearchTask, trace_callback=None):
        self.plan = plan
        self.query = original_query
        self.task = task
        self.candidates: List[Candidate] = []
        self.seen_keys = set()
        self.sources: List[Dict[str, str]] = []
        self.start_time = time.monotonic()
        self._trace_callback = trace_callback
        self._intent = None
        self._pages_read = 0
        self._research_rounds = 1
        self._controller = None

    def _emit_trace(self, event_type: str, summary: str, metadata: dict = None):
        if self._trace_callback:
            try:
                self._trace_callback(event_type, summary, metadata or {})
            except Exception as e:
                logger.debug(f"[ResearchTrace] emit failed: {e}")

    def _get_intent(self):
        if self._intent is None:
            try:
                from .intent import parse_intent
                self._intent = parse_intent(self.query)
            except Exception:
                self._intent = None
        return self._intent

    def _should_stop(self, pass_count: int, unknown_count: int) -> Tuple[bool, str]:
        elapsed = time.monotonic() - self.start_time
        max_time = _MAX_TIME_S.get(self.plan.task_type.value, 15)
        if elapsed > max_time:
            return True, f"达到 max_time {max_time}s"
        target = self._target_count()
        if pass_count >= target:
            if len(self._dedup_domains()) >= self.plan.sources_required:
                return True, f"目标数量{target}且来源{self.plan.sources_required}满足"
        if len(self.candidates) >= 30:
            return True, "候选上限30"
        if len(self.plan.queries) == 0:
            return True, "无待查 Query"
        return False, ""

    def _target_count(self) -> int:
        m = re.search(r'(\d+)\s*本', self.query)
        if m:
            try:
                return int(m.group(1))
            except Exception as exc:
                logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
        m2 = re.search(r'Top\s*(\d+)', self.query, re.IGNORECASE)
        if m2:
            try:
                return int(m2.group(1))
            except Exception as exc:
                logger.debug("[ResearchOrchestrator] Suppressed: %s", exc)
        if "10本" in self.query:
            return 10
        if "5本" in self.query or "5 个" in self.query:
            return 5
        if self.plan.task_type.value == "S2":
            return 5
        if self.plan.task_type.value == "S3":
            return 5
        return 5

    def _dedup_domains(self) -> set:
        return set(canonical_domain(c.url) for c in self.candidates if c.url)

    async def run(self, max_candidates: int = 30) -> ResearchEvidencePack:
        """委托 ResearchController（大脑）。停止语义 DONE/TIMEOUT/ERROR，绝不 BLOCK。"""
        from .controller import ResearchController
        from .context import resolve as _resolve_ctx
        controller = ResearchController(
            self.plan, self.query, self.task,
            context=_resolve_ctx(self.query),
            trace_callback=self._trace_callback,
        )
        self._controller = controller
        pack = await controller.run(max_candidates=max_candidates)
        # 同步公共状态（兼容旧调用方）
        self.candidates = controller.candidates
        self.seen_keys = controller.seen_keys
        self._pages_read = controller._pages_read
        self._research_rounds = controller._research_rounds
        self._intent = controller._intent
        return pack

    def _generate_fallback_query(self, pass_list, unknown_list) -> str:
        try:
            from .gaps import detect_gaps, generate_next_query
            _intent = self._get_intent()
            _cands = self.candidates or []
            _ver = [{"candidate": c, "verdict": v} for c, v in (pass_list or [])]
            _unv = [{"candidate": c, "verdict": v} for c, v in (unknown_list or [])]
            _gaps = detect_gaps(_ver, _unv, _cands, _intent, self._target_count())
            if _gaps:
                _tried = getattr(self, "_tried_queries", None) or []
                for _g in sorted(_gaps, key=lambda g: g.priority):
                    _nq, _purpose = generate_next_query(_g, _intent, self.query, round_idx=0, tried=_tried)
                    if _nq:
                        return _nq
        except Exception as e:
            logger.debug(f"gap fallback failed, use legacy: {e}")
        base = "都市高武"
        if "都市高武" not in self.query and "高武" in self.query:
            base = "高武"
        if any("字数" in c for c in self.plan.constraints):
            return f"{base} 100万字 连载 书单"
        if any("非系统" in c for c in self.plan.constraints):
            return f"{base} 非系统流 小说 推荐"
        if "榜单" in self.query:
            return "起点 都市小说 热度 排名"
        return f"{base} 小说 推荐 热门"
