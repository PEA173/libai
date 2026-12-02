"""
ResearchController — 自主研究的大脑（V3 §二/§五/§六/§九）

```text
User Query → Context Resolver → Intent Understanding → Research Planner
→ Research Controller
   ├─ Query Generator ＋ 自适应改写（失败绝不原地重试）
   ├─ Search ＋ Result Ranker（复用 SearchService）
   ├─ Page Fetcher ＋ Page Reader ＋ Fact Extractor（复用 web_read）
   ├─ Evidence Tracker（复用 evidence / evidence_graph）
   ├─ Conflict Resolver（来源质量＋时间＋第三来源＋最佳判断）
   └─ Gap Detector（复用 gaps）
→ Controller 判断 CONTINUE / VERIFY / FINISH
→ Answer Synthesizer（只返回对话，绝不写回创作数据）
```

核心原则：
- Research Controller 才是大脑；Search 只是工具；Evidence 只是依据；
  Evaluator 只判断是否继续研究。任何组件都不能成为用户回答的门禁。
- 停止语义：DONE / TIMEOUT / ERROR。预算耗尽或异常时，
  基于目前最佳证据直接回答，并明确哪些内容无法确认。绝不 BLOCK。
- 与 orchestrator.py 是同一套系统（复用其 phase helpers），不是第二套检索。
"""
from __future__ import annotations
import asyncio
import logging
import re
import time
from typing import List, Dict, Any, Optional, Tuple

from . import orchestrator as _orch
from .models import ResearchTask, ResearchPlan, Candidate, FilterResult, ResearchEvidencePack
from .context import ResearchContext, GLOBAL_ASSISTANT, resolve as resolve_context, assert_no_writeback

logger = logging.getLogger(__name__)

# 来源质量排序（冲突裁决用）：官方 > 权威 > 专业媒体 > 社区 > 网络
_SOURCE_QUALITY = {"官方": 5, "权威机构": 4, "专业媒体": 3, "社区": 2, "网络": 1}

# 策略
STRATEGY_SINGLE = "single_round"      # 简单问题 → 一轮搜索
STRATEGY_MULTI = "multi_round"        # 复杂问题 → 多轮搜索
STRATEGY_COMPARE = "compare_parallel"  # 比较问题 → 并行研究多个对象
STRATEGY_VERIFY = "verify"            # 真实性问题 → 独立来源验证
STRATEGY_RECENCY = "recency_first"    # 时效问题 → 优先近期来源
STRATEGY_FUZZY = "fuzzy_first"        # 模糊需求 → 先理解，再检索


def select_strategy(intent, task: ResearchTask) -> str:
    """V3 §六：工具选择＋搜索策略自适应"""
    itype = getattr(intent, "intent", "") if intent is not None else ""
    if itype == "compare":
        return STRATEGY_COMPARE
    if itype == "verify":
        return STRATEGY_VERIFY
    if itype == "simple_fact":
        return STRATEGY_SINGLE
    if getattr(intent, "time_scope", None) == "recent" or getattr(intent, "ranking_preference", None) == "recency":
        return STRATEGY_RECENCY
    ttype = getattr(getattr(task, "task_type", None), "value", "")
    if ttype in ("S0", "S1"):
        return STRATEGY_SINGLE
    if ttype in ("S3", "S4"):
        return STRATEGY_MULTI
    # S2：约束多则多轮，否则单轮
    constraints = getattr(task, "constraints", None) or []
    if len(constraints) >= 3:
        return STRATEGY_MULTI
    return STRATEGY_SINGLE


def _target_count(query: str, task: ResearchTask) -> int:
    m = re.search(r'(\d+)\s*本', query or "")
    if m:
        try:
            return int(m.group(1))
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
    m2 = re.search(r'Top\s*(\d+)', query or "", re.IGNORECASE)
    if m2:
        try:
            return int(m2.group(1))
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
    if "10本" in (query or ""):
        return 10
    if "5本" in (query or "") or "5 个" in (query or ""):
        return 5
    ttype = getattr(getattr(task, "task_type", None), "value", "")
    if ttype in ("S2", "S3"):
        return 5
    return 5


def _extract_compare_entities(intent, query: str) -> List[str]:
    """比较对象列表（并行研究用）：优先书名号，其次 comparison_target 切分"""
    if intent is not None:
        works = (getattr(intent, "entities", {}) or {}).get("works") or []
        if len(works) >= 2:
            return works[:4]
    ct = getattr(intent, "comparison_target", None) if intent is not None else None
    if ct:
        parts = [p.strip(" 《》\"' ") for p in re.split(r'\s+vs\s+', ct) if p.strip()]
        if len(parts) >= 2:
            return parts[:4]
    # 回退：从 query 切比较连词
    parts = [p.strip() for p in re.split(r'[Vv][Ss]|对比|比较|和|与|、', query or "") if p.strip()]
    # 过滤掉过长的描述性片段
    shorts = [p[:16] for p in parts if 1 < len(p) < 24]
    return shorts[:4] if len(shorts) >= 2 else []


def resolve_conflicts(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    V3 §九冲突处理：识别冲突 → 比较时间 → 判断来源质量 → 得出当前最佳判断。
    无法解决：明确告诉用户存在冲突。仍然正常回答（返回 resolutions + notes）。
    每项 resolution：{title, field, options, chosen, reason, confidence, resolved}
    """
    from collections import defaultdict
    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for it in items:
        cand = it.get("candidate")
        title = (getattr(cand, "title", "") or "").strip()
        if not title:
            continue
        meta = getattr(cand, "metadata", None) or {}
        ev = it.get("evidence")
        stype = getattr(ev, "source_type", "网络") if ev is not None else "网络"
        conf = float(getattr(ev, "confidence", 0.0) or 0.0) if ev is not None else 0.0
        for fld, val in (("status", meta.get("normalized_status") or meta.get("status")),
                         ("word_count", meta.get("word_count"))):
            if val is None or val == "" or val == "UNKNOWN":
                continue
            text = f"{getattr(cand, 'snippet', '')} {getattr(cand, 'raw_text', '')} {meta.get('original_page', '')}"
            fresh_bonus = 0.2 if re.search(r'2026|2025|最近更新|更新至', text or "") else 0.0
            grouped[(title, fld)].append({
                "value": str(val), "source_type": stype,
                "quality": _SOURCE_QUALITY.get(stype, 1),
                "confidence": conf, "fresh": fresh_bonus,
                "url": getattr(cand, "url", ""),
            })
    resolutions: List[Dict[str, Any]] = []
    notes: List[str] = []
    for (title, fld), opts in grouped.items():
        values = {o["value"] for o in opts}
        if len(values) <= 1:
            continue
        # 按值聚合打分：证据置信总和＋来源质量＋新鲜度
        scores: Dict[str, float] = {}
        support: Dict[str, List[str]] = {}
        for o in opts:
            scores[o["value"]] = scores.get(o["value"], 0.0) + o["confidence"] + 0.1 * o["quality"] + o["fresh"]
            support.setdefault(o["value"], []).append(f"{o['source_type']}({o['url'][:40]})")
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        chosen, top = ranked[0]
        runner = ranked[1][1] if len(ranked) > 1 else 0.0
        # 明确领先（多源一致或分差显著）→ 已解决；否则未解决但给出更可信一方
        agree_count = len(support[chosen])
        resolved = agree_count >= 2 or (top - runner) >= 0.5
        fname = "状态" if fld == "status" else "字数"
        if resolved:
            reason = f"{agree_count} 个独立来源一致" if agree_count >= 2 else "来源质量＋证据置信显著更高"
            notes.append(f"《{title}》{fname}存在多源分歧，已按{reason}判定为{chosen}。")
        else:
            notes.append(
                f"《{title}》{fname}存在冲突未完全解决："
                + "；".join(f"{v}（{len(support[v])}源：{support[v][0]}）" for v, _ in ranked)
                + f"。当前更可信的是{chosen}，建议以官方页面为准。"
            )
        resolutions.append({
            "title": title, "field": fld,
            "options": [{"value": v, "support_count": len(support[v])} for v, _ in ranked],
            "chosen": chosen, "reason": reason if resolved else "相对更可信（分歧仍存在）",
            "confidence": round(min(0.95, top / max(1, len(opts))), 2),
            "resolved": resolved,
        })
    return resolutions, notes


class ResearchController:
    """自主研究大脑。构造参数与 ResearchOrchestrator 兼容，另接受 context。"""

    def __init__(self, plan: ResearchPlan, original_query: str, task: ResearchTask,
                 context: Optional[ResearchContext] = None, trace_callback=None):
        self.plan = plan
        self.query = original_query
        self.task = task
        self.context = context or resolve_context(original_query)
        assert_no_writeback(self.context)
        self.candidates: List[Candidate] = []
        self.seen_keys = set()
        self.start_time = time.monotonic()
        self._trace_callback = trace_callback
        self._intent = None
        self._pages_read = 0
        self._research_rounds = 1
        self._tried_queries: List[str] = []
        self.strategy = STRATEGY_MULTI
        self.status = "DONE"

    # -- trace / intent --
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

    def _target_count(self) -> int:
        return _target_count(self.query, self.task)

    def _generate_fallback_query(self, pass_list, unknown_list) -> str:
        try:
            from .gaps import detect_gaps, generate_next_query
            _gaps = detect_gaps(
                [{"candidate": c, "verdict": v} for c, v in (pass_list or [])],
                [{"candidate": c, "verdict": v} for c, v in (unknown_list or [])],
                self.candidates, self._get_intent(), self._target_count())
            if _gaps:
                for _g in sorted(_gaps, key=lambda g: g.priority):
                    _nq, _ = generate_next_query(_g, self._get_intent(), self.query, tried=self._tried_queries)
                    if _nq:
                        return _nq
        except Exception as e:
            logger.debug(f"gap fallback failed: {e}")
        base = "都市高武" if "都市高武" not in self.query and "高武" in self.query else "都市高武"
        if any("字数" in c for c in self.plan.constraints):
            return f"{base} 100万字 连载 书单"
        return f"{base} 小说 推荐 热门"

    def _dedup_domains(self) -> set:
        from .evidence import canonical_domain
        return {canonical_domain(c.url) for c in self.candidates if c.url}

    def _max_time(self) -> float:
        return _orch._MAX_TIME_S.get(self.task.task_type.value, 15)

    def _time_left(self) -> float:
        return self._max_time() - (time.monotonic() - self.start_time)

    async def _search_adaptive(self, query: str, max_results: int = 8) -> Tuple[List[Candidate], str]:
        """
        自适应搜索：失败/空结果绝不原地重试，自动改写。
        返回 (候选, 实际使用的 query)。改写记录进 tried。
        """
        from .gaps import rewrite_query
        q = (query or "").strip()
        if q and q not in self._tried_queries:
            self._tried_queries.append(q)
        else:
            q, _ = rewrite_query(q, self._get_intent(), self.query, self._tried_queries)
            if not q:
                return [], query
            self._tried_queries.append(q)
        results = await _orch._search_once(q, max_results=max_results)
        if not results:
            # 空结果 → 换战术改写再试一次（预算内）
            nq, tactic = rewrite_query(q, self._get_intent(), self.query, self._tried_queries)
            if nq:
                self._emit_trace("QUERY_REWRITTEN", f"搜索无结果，自动改写（{tactic}）：{nq[:40]}", {"tactic": tactic})
                self._tried_queries.append(nq)
                results = await _orch._search_once(nq, max_results=max_results)
                return results, nq
        return results, q

    async def _enrich(self, cands: List[Candidate]) -> None:
        if not cands or self._pages_read >= 18 or self._time_left() <= 4:
            return
        try:
            from app.services.research.structured_extractor import is_novel_task as _is_novel_q
            if _is_novel_q(self.query):
                # 2026-10-03（用户授权解冻修复）：此处原写 `await _orch._enrich_candidates_v2(...)`
                # 但 `_orch` 从未定义——每次必抛 NameError 并被下方 except 静默吞掉，
                # 页面阅读器自该重构起从未工作过（实证：连续多轮研究"累计0页"）。
                from app.services.research.orchestrator import _enrich_candidates_v2 as _enrich_v2
                budget = min(6, 18 - self._pages_read)
                n = await _enrich_v2(cands, self.query, max_enrich=budget, timeout=7)
                self._pages_read += n
            else:
                for _c in cands:
                    try:
                        _c.metadata.setdefault("fetch_status", "snippet_only")
                    except Exception as _suppressed_err:
                        logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        except Exception as e:
            # 升级为 warning：这条 except 曾把上面的 NameError 静默吞了很久
            logger.warning(f"[ResearchEnrich] 页面富化失败（不影响研究继续）: {e}")

    async def _research_entities_parallel(self, entities: List[str]) -> List[Candidate]:
        """比较问题：并行研究多个对象（同一引擎，不新增系统）"""

        async def _one(ent: str) -> List[Candidate]:
            q = f"{ent} 小说 作者 状态 字数"
            res, _ = await self._search_adaptive(q)
            await self._enrich(res[:3])
            return res

        merged: List[Candidate] = []
        try:
            groups = await asyncio.gather(*[_one(e) for e in entities[:4]], return_exceptions=True)
            for g in groups:
                if isinstance(g, list):
                    merged.extend(g)
        except Exception as e:
            logger.debug(f"parallel research failed: {e}")
        return merged

    async def run(self, max_candidates: int = 30) -> ResearchEvidencePack:
        """Controller 主循环。绝不 BLOCK；异常/超时 → 最佳证据＋ unknowns 直接回答。"""
        from .candidate_filter import filter_candidates
        from .evidence import build_evidence, dedup_sources
        try:
            return await self._run_inner(max_candidates)
        except Exception as e:
            logger.warning(f"[ResearchController] ERROR path, best-effort answer: {e}", exc_info=True)
            self.status = "ERROR"
            return self._best_effort_pack(error=str(e))

    def _best_effort_pack(self, error: str = "") -> ResearchEvidencePack:
        """ERROR/TIMEOUT：基于目前最佳证据直接回答，并明确无法确认项"""
        from .candidate_filter import filter_candidates
        from .evidence import build_evidence, dedup_sources
        try:
            pass_list, _, unknown_list = filter_candidates(self.candidates, self.plan.constraints, self.query)
        except Exception:
            pass_list, unknown_list = [], []
        verified = []
        for cand, verdict in pass_list:
            try:
                verified.append({"candidate": cand, "verdict": verdict, "evidence": build_evidence(cand, verdict, claim=cand.title)})
            except Exception as _suppressed_err:
                logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        unverified = []
        for cand, verdict in unknown_list:
            try:
                unverified.append({"candidate": cand, "verdict": verdict, "evidence": build_evidence(cand, verdict, claim=cand.title)})
            except Exception as _suppressed_err:
                logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        unknowns = [f"《{c.title}》：{v.reason}" for c, v in unknown_list[:5]]
        if error:
            unknowns.append(f"研究过程异常（已尽力整理已有结果）：{error[:120]}")
        try:
            from .ranking import rank_candidates
            verified = rank_candidates(verified, self.query, self.plan.constraints)
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        pack = ResearchEvidencePack(
            objective=self.plan.objective, queries=list(self._tried_queries),
            candidates=self.candidates[:30], verified=verified, unverified=unverified,
            sources=dedup_sources(self.candidates), conflicts=list(unknowns),
            summary=f"研究目标：{self.plan.objective}；状态{self.status}，基于目前最佳证据直接回答，{len(verified)}个候选，{len(unknowns)}项无法确认。",
        )
        pack.status = self.status
        pack.strategy = self.strategy
        pack.unknowns = unknowns
        try:
            pack.intent = self._get_intent().to_dict() if self._get_intent() is not None else None
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        self._emit_trace("RESEARCH_COMPLETED", f"研究结束（{self.status}）：基于最佳证据回答", {"status": self.status})
        return pack

    async def _run_inner(self, max_candidates: int) -> ResearchEvidencePack:
        from .candidate_filter import filter_candidates
        from .evidence import build_evidence, dedup_sources
        from .gaps import detect_gaps, generate_next_query, purpose_for_initial_query, MAX_RESEARCH_ROUNDS, MAX_QUERIES
        from .evidence_graph import build_work_graph, build_claim_evidence_map

        intent = self._get_intent()
        self.strategy = select_strategy(intent, self.task)
        # Step 0: 理解需求（Trace：理解需求）
        if intent is not None:
            self._emit_trace("INTENT_UNDERSTOOD", f"正在理解需求：{intent.intent}", {
                "intent": intent.intent, "entities": intent.entities, "filters": intent.filters,
                "ranking_preference": intent.ranking_preference, "source_preference": intent.source_preference,
                "assistant": self.context.assistant,
            })
        else:
            self._emit_trace("INTENT_UNDERSTOOD", "正在理解需求", {"assistant": self.context.assistant})

        # 研究计划图（动态可改）
        queries = list(self.plan.queries)
        purposes = {qq: purpose_for_initial_query(i, len(queries), qq) for i, qq in enumerate(queries)}
        steps = [{"goal": purposes.get(qq, "检索发现"), "purpose": purposes.get(qq, ""), "query": qq} for qq in queries]
        try:
            self.plan.steps = steps
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
        self._emit_trace("PLAN_CREATED", f"制定方案：策略{self.strategy}，计划{len(queries)}步", {
            "strategy": self.strategy, "steps": steps,
            "assistant": self.context.assistant,
        })
        self._emit_trace("RESEARCH_STARTED", f"研究启动：{self.task.task_type.value}", {
            "task_type": self.task.task_type.value, "queries": queries,
        })

        all_candidates: List[Candidate] = []
        query_idx = 0
        consecutive_no_new = 0
        timed_out = False

        # 比较问题：先并行研究各对象，再进入主循环
        if self.strategy == STRATEGY_COMPARE:
            entities = _extract_compare_entities(intent, self.query)
            if len(entities) >= 2 and self._time_left() > 6:
                self._emit_trace("RESEARCH_ROUND_STARTED", f"并行研究{len(entities)}个对象：{','.join(entities)}", {})
                for cand in await self._research_entities_parallel(entities):
                    key = cand.key()
                    if key and key not in self.seen_keys:
                        self.seen_keys.add(key)
                        all_candidates.append(cand)

        # 简单问题：一轮搜索即可（预算收紧）
        max_q = 1 if self.strategy == STRATEGY_SINGLE else min(self.plan.max_queries, MAX_QUERIES)

        while query_idx < len(queries) and query_idx < max_q:
            if self._time_left() <= 0:
                timed_out = True
                break
            q = queries[query_idx]
            query_idx += 1
            purpose = purposes.get(q, "检索发现")
            self._emit_trace("QUERY_STARTED", f"正在搜索：{q[:40]}…（{purpose}）", {"query": q, "purpose": purpose})
            results, used_q = await self._search_adaptive(q)
            if used_q != q:
                queries[query_idx - 1] = used_q
            self._emit_trace("QUERY_COMPLETED", f"搜索完成：获得{len(results)}条候选线索", {"result_count": len(results)})
            new_cands = []
            for cand in results:
                key = cand.key()
                if not key or key in self.seen_keys:
                    continue
                self.seen_keys.add(key)
                all_candidates.append(cand)
                new_cands.append(cand)
            if new_cands:
                self._emit_trace("PAGE_FETCH_STARTED", f"正在阅读：本轮{len(new_cands)}个候选页面…", {})
                await self._enrich(new_cands)
                self._emit_trace("PAGE_FETCH_COMPLETED", f"阅读完成：累计{self._pages_read}页", {})
            pass_list, _, unknown_list = filter_candidates(all_candidates, self.plan.constraints, self.query)
            self._emit_trace("EVIDENCE_VERIFYING", f"正在验证：确认{len(pass_list)}个，待验证{len(unknown_list)}个", {})
            target = self._target_count()
            if len(pass_list) >= target and len(self._dedup_domains_for(all_candidates)) >= self.plan.sources_required:
                break
            if len(all_candidates) >= 30 or not self.plan.queries:
                break
            if not new_cands:
                consecutive_no_new += 1
                if consecutive_no_new >= 1:
                    if len(pass_list) < target and query_idx < max_q:
                        fb = self._generate_fallback_query(pass_list, unknown_list)
                        if fb and fb not in queries and fb not in self._tried_queries:
                            queries.append(fb)
                            purposes[fb] = "缺口补搜"
                            try:
                                self.plan.steps.append({"goal": "缺口补搜", "purpose": "缺口补搜", "query": fb})
                            except Exception as _suppressed_err:
                                logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
                            consecutive_no_new = 0
                            continue
                    break
            else:
                consecutive_no_new = 0
            if len(pass_list) < target and query_idx >= len(queries) and query_idx < max_q:
                fb = self._generate_fallback_query(pass_list, unknown_list)
                if fb and fb not in queries and fb not in self._tried_queries:
                    queries.append(fb)
                    purposes[fb] = "缺口补搜"

        self.candidates = all_candidates[:max_candidates]
        # 兜底补读
        try:
            from app.services.research.structured_extractor import is_novel_task as _is_novel_q
            if _is_novel_q(self.query) and self._time_left() > 4:
                unread = [c for c in self.candidates if not c.metadata.get("has_structured") and c.metadata.get("fetch_status") not in ("ok", "fetch_failed")]
                if unread:
                    self._emit_trace("PAGE_FETCH_STARTED", f"正在阅读：兜底补读{min(len(unread), 4)}个候选…", {})
                    await self._enrich(unread[:4])
                    self._emit_trace("PAGE_FETCH_COMPLETED", f"阅读完成：累计{self._pages_read}页", {})
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)

        self._emit_trace("CANDIDATE_FILTER_STARTED", f"开始候选筛选，共{len(self.candidates)}个候选", {})
        pass_list, fail_list, unknown_list = filter_candidates(self.candidates, self.plan.constraints, self.query)
        self._emit_trace("CANDIDATE_FILTER_COMPLETED", f"候选筛选完成，确认{len(pass_list)}个", {
            "pass_count": len(pass_list), "fail_count": len(fail_list), "unknown_count": len(unknown_list)})

        # 自主循环 Phase 2：Gap → CONTINUE / VERIFY / FINISH
        gaps_resolved: List[str] = []
        _round = 1
        tried = list(queries) + list(self._tried_queries)
        while _round < MAX_RESEARCH_ROUNDS:
            _gaps = detect_gaps(
                [{"candidate": c, "verdict": v, "evidence": None} for c, v in pass_list],
                [{"candidate": c, "verdict": v} for c, v in unknown_list],
                self.candidates, intent, self._target_count())
            if not _gaps:
                break
            active = [g for g in _gaps if f"{g.gap_type}:{g.work_title}:{','.join(g.missing_fields)}" not in gaps_resolved]
            # 简单策略已有答案：覆盖度缺口不强制多轮，直接完成
            if self.strategy == STRATEGY_SINGLE:
                active = [g for g in active if g.gap_type != "INSUFFICIENT_COVERAGE"]
            if not active:
                break
            # 还有缺口但预算/时间耗尽 → TIMEOUT（基于最佳证据回答）
            if self._time_left() <= 3 or query_idx >= max_q or self._pages_read >= 18:
                timed_out = True
                break
            # 真实性问题：强制独立来源验证轮
            gap = active[0]
            decision = "VERIFY" if gap.gap_type in ("CONFLICT", "LOW_CONFIDENCE") else "CONTINUE"
            self._emit_trace("GAP_DETECTED", f"发现信息缺口（{decision}）：{gap.description}", {"gap_type": gap.gap_type})
            nq, purpose = generate_next_query(gap, intent, self.query, round_idx=_round, tried=tried)
            if not nq or nq in tried:
                break
            tried.append(nq)
            queries.append(nq)
            try:
                self.plan.steps.append({"goal": purpose, "purpose": purpose, "query": nq})
            except Exception as _suppressed_err:
                logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)
            self._emit_trace("RESEARCH_ROUND_STARTED", f"继续搜索（第{_round+1}轮）：{nq[:40]}…（{purpose}）", {})
            res, _ = await self._search_adaptive(nq)
            query_idx += 1
            _round += 1
            self._research_rounds = _round
            new2 = []
            for cand in res:
                key = cand.key()
                if not key or key in self.seen_keys:
                    continue
                self.seen_keys.add(key)
                self.candidates.append(cand)
                new2.append(cand)
            if new2:
                self._emit_trace("PAGE_FETCH_STARTED", f"正在阅读：补搜轮{len(new2)}个新候选…", {})
                await self._enrich(new2[:4])
                self._emit_trace("PAGE_FETCH_COMPLETED", f"阅读完成：累计{self._pages_read}页", {})
            pass_list, fail_list, unknown_list = filter_candidates(self.candidates, self.plan.constraints, self.query)
            gaps_resolved.append(f"{gap.gap_type}:{gap.description}")
            self._emit_trace("RESEARCH_ROUND_COMPLETED", f"第{_round}轮完成：确认{len(pass_list)}个", {})
            if len(pass_list) >= self._target_count() and not [g for g in active if g.priority == 1]:
                break
            if not new2:
                break

        # Evidence 绑定＋图谱
        self._emit_trace("EVIDENCE_STARTED", f"开始证据绑定，处理{len(pass_list)}个PASS候选", {})
        verified, unverified = [], []
        for cand, verdict in pass_list:
            verified.append({"candidate": cand, "verdict": verdict, "evidence": build_evidence(cand, verdict, claim=cand.title)})
        for cand, verdict in unknown_list:
            unverified.append({"candidate": cand, "verdict": verdict, "evidence": build_evidence(cand, verdict, claim=cand.title)})
        self._emit_trace("EVIDENCE_COMPLETED", f"证据绑定完成，验证{len(verified)}个声明", {})
        evidence_graphs, claim_evidence_map = [], {}
        try:
            graphs = []
            for item in verified:
                g = build_work_graph(item["candidate"], item.get("evidence"), item.get("verdict"))
                item["evidence_graph"] = g
                graphs.append(g)
            evidence_graphs = [g.to_dict() for g in graphs]
            claim_evidence_map = build_claim_evidence_map(graphs)
        except Exception as e:
            logger.debug(f"evidence graph failed: {e}")

        sources = dedup_sources(self.candidates)
        # 排序（整理）
        self._emit_trace("SYNTHESIS_STARTED", "开始证据综合与排序", {"verified_count": len(verified)})
        try:
            from .ranking import rank_candidates
            verified = rank_candidates(verified, self.query, self.plan.constraints)
        except Exception as e:
            logger.warning(f"ranking failed: {e}")
        self._emit_trace("SYNTHESIS_COMPLETED", f"证据综合完成，输出{len(verified)}个最终候选", {})

        # 冲突裁决（最佳判断；未解决也如实告知＋正常回答）
        conflict_resolutions, conflict_notes = resolve_conflicts(verified + unverified)
        if conflict_resolutions:
            self._emit_trace("CONFLICT_RESOLVED", f"验证冲突：{len(conflict_resolutions)}项已裁决", {})

        conflicts = []
        if not pass_list and unknown_list:
            conflicts.append(f"未找到完全满足条件的候选，共{len(unknown_list)}个待验证项（以下为当前最佳结果）")
        if self._target_count() > len(pass_list):
            conflicts.append(f"目标{self._target_count()}本，但仅确认{len(pass_list)}本满足条件（其余{len(unknown_list)}个信息不足）")
        conflicts.extend(conflict_notes)
        try:
            failed = [c.title for c in self.candidates if (c.metadata or {}).get("fetch_status") == "fetch_failed"]
            if failed:
                conflicts.append(f"部分页面无法访问已尝试替代来源：{','.join(failed[:3])}（未伪造字段）")
        except Exception as _suppressed_err:
            logger.debug('[ResearchController] Suppressed Exception: %s', _suppressed_err)

        unknowns = [f"《{c.title}》：{v.reason}" for c, v in unknown_list[:5]]
        if verified and any("ranking" in it for it in verified):
            ranking_info = "已按证据排序"
        else:
            ranking_info = "按搜索顺序（无足够排序证据）"
        status = "TIMEOUT" if timed_out else "DONE"
        self.status = status
        summary = f"研究目标：{self.plan.objective}；检索{query_idx}次（{self._research_rounds}轮，策略{self.strategy}），候选{len(self.candidates)}个，确认{len(verified)}个，待验证{len(unverified)}个，独立来源{len(sources)}个，实读{self._pages_read}页。{ranking_info}"
        if status == "TIMEOUT":
            summary += "（达到预算，基于目前最佳证据直接回答）"

        pack = ResearchEvidencePack(
            objective=self.plan.objective, queries=queries[:query_idx],
            candidates=self.candidates, verified=verified, unverified=unverified,
            sources=sources, conflicts=conflicts, summary=summary,
        )
        pack.sources = sources
        try:
            pack.intent = intent.to_dict() if intent is not None and hasattr(intent, "to_dict") else None
        except Exception:
            pack.intent = None
        pack.evidence_graphs = evidence_graphs
        pack.claim_evidence_map = claim_evidence_map
        pack.gaps_resolved = gaps_resolved
        pack.research_rounds = self._research_rounds
        pack.pages_read = self._pages_read
        pack.status = status
        pack.strategy = self.strategy
        pack.conflict_resolutions = conflict_resolutions
        pack.unknowns = unknowns
        self._emit_trace("RESEARCH_COMPLETED", f"已完成（{status}）：确认{len(verified)}个候选", {"status": status})
        return pack

    def _dedup_domains_for(self, cands: List[Candidate]) -> set:
        from .evidence import canonical_domain
        return {canonical_domain(c.url) for c in cands if c.url}


async def run_research(query: str, context: Optional[ResearchContext] = None,
                       trace_callback=None, max_candidates: int = 30) -> ResearchEvidencePack:
    """
    双助手共享入口：全局 / 创作助手调用同一引擎，仅上下文不同。
    返回 pack（status DONE/TIMEOUT/ERROR），只读不写回。
    """
    from .task_detector import detect_task
    from .query_planner import build_plan
    ctx = context or resolve_context(query)
    assert_no_writeback(ctx)
    task = detect_task(query)
    plan = build_plan(task, query)
    controller = ResearchController(plan, query, task, context=ctx, trace_callback=trace_callback)
    return await controller.run(max_candidates=max_candidates)
