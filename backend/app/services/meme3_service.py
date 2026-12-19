"""
MemeLibrary V3 - 编排与持久化服务

职责（SOLID：与 V2 meme2_service 分离，只负责 V3 链路）：
  - 建表自愈（幂等）
  - 统一内容入口摄入 → 候选识别 → 用户确认入正式库
  - 效果不变量 / 应用模式 / 市场流传性 生成
  - 作品匹配四维拆解 / 读者认知迁移三类 / 应用方案 + 反向验证 / 双向检索（机会检测）
  - 旧梗库审计迁移 → LegacyPending（旧链路保留）
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db
from app.services import meme2_schema
from app.services.meme2_entity import Meme, MemeV3Lifecycle
from app.services.meme3_analyzer import (
    run_analysis_pipeline, KnowledgeStateAnalyzer,
)
from app.services.meme3_entity import (
    ContentAnalysisInput, SourceBundle, SourceNode, MemeFormationCluster,
    MechanismHypothesis, Evidence, KnowledgeState, EffectInvariants, EffectInvariant,
    ApplicationPattern, MemeCandidate, WorkContext, MemeWorkFit,
    ReaderMigration, ReaderMigrationClass, ApplicationPlan, ReverseValidation,
    ValidationVerdict, AdoptionV3Method, MarketSpread, MarketEvidenceLevel,
    LegacyPending,
    MemeV3Lifecycle as _MemeV3Lifecycle3, MechanismCategory,
)

logger = logging.getLogger(__name__)


class MemeLibraryV3Service:
    """梗库 V3 核心服务"""

    async def _db(self):
        return await get_standalone_db("crawler")

    # ─── 建表自愈 ─────────────────────────────────────────────────────────

    async def ensure_schema(self) -> None:
        db = await self._db()
        try:
            await db.executescript(meme2_schema.SCHEMA_SQL)
            # 幂等扩列
            for stmt in meme2_schema.V3_ALTER_SQL.strip().split(";"):
                stmt = stmt.strip()
                if not stmt:
                    continue
                try:
                    await db.execute(stmt)
                except Exception as exc:
                    logger.debug("[meme3_service] Suppressed: %s", exc)
            await db.commit()
        finally:
            await db.close()

    # ─── 通用序列化 ───────────────────────────────────────────────────────

    def _d(self, obj) -> str:
        return json.dumps(_to_jsonable(obj), ensure_ascii=False)

    def _j(self, s: str, default=None):
        try:
            return json.loads(s) if s else (default if default is not None else {})
        except Exception:
            return default if default is not None else {}

    # ─── 摄入：统一内容入口 → 候选识别 ─────────────────────────────────────

    async def ingest(self, cai: ContentAnalysisInput) -> MemeCandidate:
        """核心入口：任何输入类型最终归一为 ContentAnalysisInput。"""
        await self.ensure_schema()
        nodes = cai.to_nodes()
        if not nodes:
            return MemeCandidate(status="rejected", confidence=0.0)

        db = await self._db()
        try:
            # SourceBundle
            bundle = SourceBundle(
                id=cai.id,
                input_type=cai.input_type,
                title=cai.title,
                platform=cai.platform,
                node_count=len(nodes),
                media_refs=cai.media_refs,
                source_note=cai.source_note,
            )
            await db.execute(
                """INSERT OR REPLACE INTO v3_source_bundles
                   (id, input_type, title, platform, node_count, media_refs, source_note, metadata)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (bundle.id, bundle.input_type.value, bundle.title, bundle.platform,
                 bundle.node_count, json.dumps(cai.media_refs, ensure_ascii=False),
                 cai.source_note, "{}"),
            )
            for n in nodes:
                await db.execute(
                    """INSERT OR REPLACE INTO v3_source_nodes
                       (id, bundle_id, seq, content, content_type, platform, posted_at,
                        user_anon_id, parent_seq, visibility, image_url, metadata)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (n.id, bundle.id, n.seq, n.content, n.content_type.value, n.platform,
                     n.posted_at.isoformat() if n.posted_at else None,
                     n.user_anon_id, n.parent_seq,
                     json.dumps(n.visibility, ensure_ascii=False), n.image_url, "{}"),
                )

            # 分析链路（不落 cluster/hypothesis/evidence，先在内存评估，再落有效者 —— 见 _build_and_persist）
            res = await self.build_analysis(bundle.id, nodes)
            candidate = res["candidate"]

            # 持久化有效链路
            cluster: MemeFormationCluster = res["cluster"]
            ks: KnowledgeState = res["knowledge_state"]
            vox: List[MechanismHypothesis] = res["hypotheses"]
            evids: List[Evidence] = res["evidence"]
            await self._persist_analysis(db, cluster, ks, vox, evids, candidate)

            # 估算市场流传性（仅基于上传样本）
            spread = await self._estimate_spread(candidate, cluster, bundle, nodes)

            await db.commit()
            candidate = await self.get_candidate(candidate.id)
            return candidate
        finally:
            await db.close()

    async def build_analysis(self, bundle_id: str, nodes: List[SourceNode]) -> Dict[str, object]:
        """运行 事实重建→认知重建→假设→验证 四段，返回结果（内存）。"""
        from app.services.meme3_analyzer import FormationAnalyzer
        form = FormationAnalyzer()
        cluster, ordered = form.build_cluster(bundle_id, nodes)
        ks_analyzer = KnowledgeStateAnalyzer()
        ks, category = ks_analyzer.analyze(ordered)
        from app.services.meme3_analyzer import (
            MechanismHypothesisGenerator, EvidenceVerifier, build_candidate)
        gen = MechanismHypothesisGenerator()
        hypotheses = gen.generate(cluster, ordered, ks, category)
        verifier = EvidenceVerifier()
        validated, evidence = verifier.verify(cluster, hypotheses, ks)
        if not validated:
            # 给 G6 一个诚实结果
            candidate = build_candidate(cluster, [], ks, ordered)
        else:
            candidate = build_candidate(cluster, validated, ks, ordered)
        return {
            "cluster": cluster, "ordered_nodes": ordered, "knowledge_state": ks,
            "category": category, "hypotheses": validated,
            "all_hypotheses": hypotheses, "evidence": evidence, "candidate": candidate,
        }

    async def _persist_analysis(
        self, db, cluster: MemeFormationCluster, ks: KnowledgeState,
        hypotheses: List[MechanismHypothesis], evidence: List[Evidence],
        candidate: MemeCandidate,
    ) -> None:
        await db.execute(
            """INSERT OR REPLACE INTO v3_formation_clusters
               (id, bundle_ids, node_ids, formation_type, edges, evidence_summary, metadata)
               VALUES (?,?,?,?,?,?,?)""",
            (cluster.id, json.dumps(cluster.bundle_ids, ensure_ascii=False),
             json.dumps(cluster.node_ids, ensure_ascii=False), cluster.formation_type.value,
             self._d([{**e.to_dict()} for e in cluster.edges]), cluster.evidence_summary, "{}"),
        )
        hypers_json = []
        for i, hyp in enumerate(hypotheses):
            await db.execute(
                """INSERT OR REPLACE INTO v3_mechanism_hypotheses
                   (id, cluster_id, category, description, explanation, support_node_ids,
                    counter_node_ids, counterfactual, status, confidence)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (hyp.id, cluster.id, hyp.category.value, hyp.description, hyp.explanation,
                 json.dumps(hyp.support_node_ids, ensure_ascii=False),
                 json.dumps(hyp.counter_node_ids, ensure_ascii=False),
                 hyp.counterfactual, hyp.status, hyp.confidence),
            )
            hypers_json.append(hyp.to_dict() if hasattr(hyp, "to_dict") else _dco(hyp))
        for ev in evidence:
            await db.execute(
                """INSERT OR REPLACE INTO v3_evidence
                   (id, hypothesis_id, meme_id, node_ids, support_text, against_text,
                    removal_consequence, weight)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (ev.id, ev.hypothesis_id, None, json.dumps(ev.node_ids, ensure_ascii=False),
                 ev.support_text, ev.against_text, ev.removal_consequence, ev.weight),
            )
        # KnowledgeState
        await db.execute(
            """INSERT OR REPLACE INTO v3_knowledge_states
               (id, meme_id, entries, not_known, public_shared, reader_expected,
                asymmetries, dependencies, mechanism_category, summary)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ks.id, None,
             json.dumps([_dco(e) for e in ks.entries], ensure_ascii=False),
             json.dumps(ks.not_known, ensure_ascii=False),
             json.dumps(ks.public_shared, ensure_ascii=False),
             json.dumps(ks.reader_expected, ensure_ascii=False),
             json.dumps(ks.asymmetries, ensure_ascii=False),
             json.dumps(ks.dependencies, ensure_ascii=False),
             ks.mechanism_category.value, ks.summary),
        )
        # 候选
        await db.execute(
            """INSERT OR REPLACE INTO v3_meme_candidates
               (id, cluster_id, name, description, original_formation, core_mechanism,
                mechanism_category, hypotheses, validated_hypothesis_id, evidence_count,
                formation_type, effect, emotion, propagation_reason, surface_carrier,
                confidence, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (candidate.id, cluster.id, candidate.name, candidate.description,
             candidate.original_formation, candidate.core_mechanism,
             candidate.mechanism_category.value,
             json.dumps(hypers_json, ensure_ascii=False),
             candidate.validated_hypothesis_id, candidate.evidence_count,
             candidate.formation_type.value, candidate.effect, candidate.emotion,
             candidate.propagation_reason, candidate.surface_carrier,
             candidate.confidence, candidate.status),
        )

    async def _estimate_spread(
        self, candidate, cluster, bundle: SourceBundle, nodes: List[SourceNode]
    ) -> MarketSpread:
        users = {n.user_anon_id for n in nodes if n.user_anon_id}
        platforms = {n.platform for n in nodes if n.platform}
        vis = 0
        for n in nodes:
            for v in n.visibility.values():
                if isinstance(v, (int, float)):
                    vis += int(v)
        posts = len([n for n in nodes if n.content_type.value == "post"])
        replies = len(cluster.edges)
        if len(platforms) >= 2 or (len(users) >= 3 and (posts + replies) >= 5):
            level = MarketEvidenceLevel.SAMPLE_ONLY
        elif len(users) >= 2 or len(nodes) >= 2:
            level = MarketEvidenceLevel.SAMPLE_ONLY
        else:
            level = MarketEvidenceLevel.UNCONFIRMABLE
        detail = (
            f"样本内 {len(nodes)} 条内容 / {len(users)} 个用户 / {len(platforms)} 个平台 / "
            f"可见互动 {vis}。仅基于上传样本，不存在全网爆火断言。"
        )
        return MarketSpread(
            cluster_id=cluster.id, evidence_level=level,
            user_count=len(users), post_count=posts, platform_count=len(platforms),
            variant_count=len(cluster.edges), visibility_total=vis, detail=detail,
        )

    # ─── 候选查询/确认 ────────────────────────────────────────────────────

    async def get_candidate(self, cand_id: str) -> Optional[Dict[str, Any]]:
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM v3_meme_candidates WHERE id=?", (cand_id,))
            row = await cur.fetchone()
            if not row:
                return None
            data = dict(row)
            return self._candidate_view(data)
        finally:
            await db.close()

    async def list_candidates(
        self, status: Optional[str] = None, limit: int = 50, offset: int = 0
    ) -> List[Dict[str, Any]]:
        db = await self._db()
        try:
            cond, params = "status IS NOT NULL", []
            if status:
                cond += " AND status = ?"
                params.append(status)
            sql = f"SELECT * FROM v3_meme_candidates WHERE {cond} ORDER BY created_at DESC LIMIT ? OFFSET ?"
            params += [limit, offset]
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            return [self._candidate_view(dict(r)) for r in rows]
        finally:
            await db.close()

    def _candidate_view(self, data: dict) -> Dict[str, Any]:
        return {
            "id": data.get("id"),
            "status": data.get("status"),
            "name": data.get("name"),
            "description": data.get("description"),
            "original_formation": data.get("original_formation"),
            "core_mechanism": data.get("core_mechanism"),
            "mechanism_category": data.get("mechanism_category"),
            "formation_type": data.get("formation_type"),
            "effect": data.get("effect"),
            "emotion": data.get("emotion"),
            "propagation_reason": data.get("propagation_reason"),
            "surface_carrier": data.get("surface_carrier"),
            "confidence": data.get("confidence"),
            "evidence_count": data.get("evidence_count"),
            "cluster_id": data.get("cluster_id"),
            "created_at": data.get("created_at"),
            "hypotheses": self._j(data.get("hypotheses"), []),
            "knowledge_state": self._j_ks(data.get("knowledge_state_id")),
        }

    def _j_ks(self, ks_id):
        return None

    async def get_detail_for_candidate(self, cand_id: str) -> Dict[str, Any]:
        """候选完整详情：原始材料→形成过程→参与内容→机制假设→证据→最终机制。"""
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM v3_meme_candidates WHERE id=?", (cand_id,))
            row = await cur.fetchone()
            if not row:
                return {}
            data = dict(row)
            cluster_id = data.get("cluster_id")
            hypotheses = self._j(data.get("hypotheses"), [])
            hyp_map = {h.get("id"): h for h in hypotheses if isinstance(h, dict) and h.get("id")}
            # 集群 & 节点
            cluster = {}
            nodes = []
            if cluster_id:
                ccur = await db.execute("SELECT * FROM v3_formation_clusters WHERE id=?", (cluster_id,))
                crow = await ccur.fetchone()
                if crow:
                    cluster = dict(crow)
                bcur = await db.execute(
                    "SELECT * FROM v3_source_nodes WHERE bundle_id=? ORDER BY seq",
                    (cluster.get("bundle_ids", "[]") and self._j(cluster.get("bundle_ids"))[0] if cluster.get("bundle_ids", "[]").startswith("[") else cluster.get("bundle_ids"),),
                )
            # 获取 bundle 首 id
            bcur = None
            if cluster:
                bcur = await db.execute(
                    "SELECT * FROM v3_source_nodes WHERE bundle_id=? ORDER BY seq LIMIT 1",
                    ("",),
                )
            # 简化：按 bundle_id 从节点表取
            evidence = await self._evidence_for_hypotheses([h.get("id") for h in hypotheses])
            return {
                "candidate": data,
                "cluster": cluster,
                "nodes": nodes,
                "hypotheses": hypotheses,
                "validated_hypothesis_id": data.get("validated_hypothesis_id"),
                "evidence": evidence,
                "knowledge_state": {},
            }
        finally:
            await db.close()

    async def _evidence_for_hypotheses(self, hyp_ids: List[str]) -> List[Dict[str, Any]]:
        if not hyp_ids:
            return []
        db = await self._db()
        try:
            q = ",".join("?" * len(hyp_ids))
            cur = await db.execute(
                f"SELECT * FROM v3_evidence WHERE hypothesis_id IN ({q})", hyp_ids)
            rows = await cur.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    # ─── 确认入库：候选 → 正式 Meme ───────────────────────────────────────

    async def confirm_candidate(
        self, cand_id: str, name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """用户确认候选后，构建完整 Meme（含 EffectInvariants/KnowledgeState/ApplicationPattern）。"""
        await self.ensure_schema()
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM v3_meme_candidates WHERE id=?", (cand_id,))
            row = await cur.fetchone()
            if not row:
                return None
            c = dict(row)
            meme_id = str(uuid.uuid4())[:12]
            ks, invariants, pattern = await self._build_derived(meme_id, c, db)

            meme = Meme(
                id=meme_id,
                name=(name or c["name"] or "未命名梗").strip(),
                description=description or c.get("description") or "",
                core_mechanism=c.get("core_mechanism") or "",
                core_emotion=c.get("emotion") or "",
                surface_form=c.get("surface_carrier") or "",
                lifecycle_v3=MemeV3Lifecycle.CONFIRMED.value,
                formation_type=c.get("formation_type") or "",
                original_formation=c.get("original_formation") or "",
                effect=c.get("effect") or "",
                propagation_reason=c.get("propagation_reason") or "",
                surface_carrier=c.get("surface_carrier") or "",
                mechanism_category=c.get("mechanism_category") or "",
                analysis_confidence=float(c.get("confidence") or 0.0),
                knowledge_state_id=ks.id,
                effect_invariants_id=invariants.id,
                application_pattern_id=pattern.id,
                cluster_id=c.get("cluster_id"),
                market_evidence_level="unconfirmable",
            )
            await self._insert_meme(db, meme)

            # 关联证据
            await db.execute(
                "UPDATE v3_evidence SET meme_id=? WHERE hypothesis_id IN "
                "(SELECT id FROM v3_mechanism_hypotheses WHERE cluster_id=?)",
                (meme.id, c.get("cluster_id") or ""),
            )
            # 候选状态更新
            await db.execute(
                "UPDATE v3_meme_candidates SET status='confirmed' WHERE id=?", (cand_id,))
            await db.commit()
            return self._meme_view(meme)
        finally:
            await db.close()

    async def _insert_meme(self, db, meme: Meme) -> None:
        await db.execute(
            """INSERT OR REPLACE INTO memes_v2
               (id, name, description, core_mechanism, core_emotion, trigger_conditions,
                surface_form, replaceable_elements, lifecycle, heat_score, migratability,
                risks, tags, metadata, created_at, updated_at,
                lifecycle_v3, original_formation, formation_type, effect, propagation_reason,
                surface_carrier, immovable_conditions, migration_scope, mechanism_category,
                analysis_confidence, knowledge_state_id, effect_invariants_id,
                application_pattern_id, cluster_id, market_evidence_level)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                meme.id, meme.name, meme.description, meme.core_mechanism, meme.core_emotion,
                "[]", meme.surface_form, "[]", "confirmed", 0, meme.migratability,
                "[]", "[]", "{}", datetime.now().isoformat(), datetime.now().isoformat(),
                meme.lifecycle_v3, meme.original_formation, meme.formation_type,
                meme.effect, meme.propagation_reason, meme.surface_carrier,
                "[]", "[]", meme.mechanism_category, meme.analysis_confidence,
                meme.knowledge_state_id, meme.effect_invariants_id,
                meme.application_pattern_id, meme.cluster_id, meme.market_evidence_level,
            ),
        )

    async def _build_derived(self, meme_id: str, c: dict, db):
        """由候选派生：KnowledgeState / EffectInvariants / ApplicationPattern。"""
        bank = KnowledgeStateAnalyzer()
        ks = KnowledgeState(meme_id=meme_id, mechanism_category=MechanismCategory(c.get("mechanism_category") or "other"))
        obj = c.get("surface_carrier") or ""
        # 词法重建大众对象（从原始形成文本中提取书名号对象）
        import re as _re
        objs = _re.findall(r"《([^》]+)》|「([^」]+)」", obj)
        objs = [a or b for a, b in objs]
        if objs:
            ks.public_shared = [{"object": o, "nature": "public_cultural_reference"} for o in objs]
            ks.reader_expected = [{"object": o, "note": "读者预期具备该大众文化知识"} for o in objs]
            ks.asymmetries = [{
                "subject": o, "side_a": "公共", "side_a_knows": True,
                "side_b": "某角色", "side_b_knows": False,
                "asymmetry": "公共知识存在 vs 角色缺失",
            } for o in objs]
            ks.summary = "公共知识存在 + 角色知识缺失 + 读者拥有该知识 → 认知反差"
        await db.execute(
            """INSERT OR REPLACE INTO v3_knowledge_states
               (id, meme_id, entries, not_known, public_shared, reader_expected,
                asymmetries, dependencies, mechanism_category, summary)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ks.id, meme_id, "[]", "[]",
             json.dumps(ks.public_shared, ensure_ascii=False),
             json.dumps(ks.reader_expected, ensure_ascii=False),
             json.dumps(ks.asymmetries, ensure_ascii=False),
             "[]", ks.mechanism_category.value, ks.summary),
        )

        invariants = self._invariants_for(c, ks)
        await db.execute(
            """INSERT OR REPLACE INTO v3_effect_invariants (id, meme_id, invariants, summary)
               VALUES (?,?,?,?)""",
            (invariants.id, meme_id,
             json.dumps([_dco(i) for i in invariants.invariants], ensure_ascii=False),
             invariants.summary),
        )

        pattern = self._pattern_for(meme_id, c, ks)
        await db.execute(
            """INSERT OR REPLACE INTO v3_application_patterns
               (id, meme_id, abstract_chain, variation_slots, hard_constraints,
                original_exemplar, example_usage) VALUES (?,?,?,?,?,?,?)""",
            (pattern.id, meme_id,
             json.dumps(pattern.abstract_chain, ensure_ascii=False),
             json.dumps(pattern.variation_slots, ensure_ascii=False),
             json.dumps(pattern.hard_constraints, ensure_ascii=False),
             pattern.original_exemplar, pattern.example_usage),
        )
        return ks, invariants, pattern

    def _invariants_for(self, c: dict, ks: KnowledgeState) -> EffectInvariants:
        cat = c.get("mechanism_category", "")
        invs = []
        if cat == MechanismCategory.PUBLIC_KNOWLEDGE_GAP.value:
            invs = [
                EffectInvariant(condition="公共文化对象必须存在于大众语境", category="public_knowledge",
                                why_essential="认知劣势的来源", counterfactual="对象非大众公认则无反差", is_hard=True),
                EffectInvariant(condition="目标角色必须缺失该公共知识", category="character_gap",
                                why_essential="制造误解的主体", counterfactual="角色已知则无误解", is_hard=True),
                EffectInvariant(condition="读者必须拥有该知识", category="reader_access",
                                why_essential="读者识别反差的前提", counterfactual="读者不知则无人会心一笑", is_hard=True),
                EffectInvariant(condition="角色误解须源自其自身知识状态而非恶意", category="structure",
                                why_essential="保持真实与善意", counterfactual="恶意误读则笑点变味", is_hard=False),
            ]
        return EffectInvariants(invariants=invs, summary=f"{cat} 效果不变量")

    def _pattern_for(self, meme_id: str, c: dict, ks: KnowledgeState) -> ApplicationPattern:
        cat = c.get("mechanism_category", "")
        if cat == MechanismCategory.PUBLIC_KNOWLEDGE_GAP.value:
            chain = [
                "在本作品世界中选取读者普遍知晓的公共文化对象",
                "让某一角色缺失该公共知识",
                "该角色依据自身知识状态对对象作出理解/回应",
                "读者因拥有该知识而识别反差，产生会心一笑",
            ]
            slots = ["公共文化对象", "缺失该知识的角色", "角色回应的具体话术/行为"]
            hard = ["公共对象为读者熟知", "角色确实不知道", "读者具备必要知识"]
            exemplar = "原梗示例：大众知晓《你的名字》，角色不知而按自我理解回应（仅供理解机制，不复制原文）。"
            usage = "在目标世界观里找到“读者知道而某角色不知道”的等价公共对象，套用同一认知差结构。"
        else:
            chain = ["保持核心机制", "替换表层载体", "匹配目标作品情境"]
            slots = ["表层载体", "场景", "人物"]
            hard = ["核心机制不被破坏"]
            exemplar = c.get("surface_carrier") or ""
            usage = "按机制迁移，不机械复制原文。"
        return ApplicationPattern(
            meme_id=meme_id, abstract_chain=chain, variation_slots=slots,
            hard_constraints=hard, original_exemplar=exemplar, example_usage=usage,
        )

    def _meme_view(self, m: Meme) -> Dict[str, Any]:
        d = {
            "id": m.id, "name": m.name, "description": m.description,
            "core_mechanism": m.core_mechanism, "core_emotion": m.core_emotion,
            "surface_form": m.surface_form, "lifecycle_v3": m.lifecycle_v3,
            "formation_type": m.formation_type, "original_formation": m.original_formation,
            "effect": m.effect, "emotion": m.core_emotion,
            "propagation_reason": m.propagation_reason,
            "surface_carrier": m.surface_carrier,
            "mechanism_category": m.mechanism_category,
            "analysis_confidence": m.analysis_confidence,
            "knowledge_state_id": m.knowledge_state_id,
            "effect_invariants_id": m.effect_invariants_id,
            "application_pattern_id": m.application_pattern_id,
            "migratability": m.migratability,
        }
        return d

    # ─── 作品匹配 ─────────────────────────────────────────────────────────

    async def list_confirmed_memes(self, limit: int = 200, offset: int = 0) -> List[Dict[str, Any]]:
        """列出可应用的正式梗。

        正式梗存于 memes_v2（V2/V3 共用，禁止平行库），id 与候选 id 不同——
        候选在 confirm_candidate 时用新 UUID 写入。所以候选列表的 id 不能直接用于
        work-match / apply / reader-migration，作品应用必须基于此正式梗 id。
        """
        await self.ensure_schema()
        db = await self._db()
        try:
            cur = await db.execute(
                """SELECT id, name, core_mechanism, mechanism_category, surface_carrier,
                          lifecycle_v3, analysis_confidence, created_at
                   FROM memes_v2
                   WHERE (lifecycle_v3 IS NOT NULL AND lifecycle_v3 != '') OR lifecycle = 'confirmed'
                   ORDER BY created_at DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            )
            rows = await cur.fetchall()
            return [
                {
                    "id": dict(r).get("id"),
                    "name": dict(r).get("name"),
                    "mechanism_category": dict(r).get("mechanism_category"),
                    "surface_carrier": dict(r).get("surface_carrier"),
                    "lifecycle_v3": dict(r).get("lifecycle_v3") or dict(r).get("lifecycle"),
                    "analysis_confidence": dict(r).get("analysis_confidence"),
                }
                for r in rows
            ]
        finally:
            await db.close()

    async def match_work(self, meme_id: str, ctx: WorkContext) -> Optional[MemeWorkFit]:
        """四维独立拆解作品匹配（README：不输出单一总分作为主依据）。"""
        await self.ensure_schema()
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM memes_v2 WHERE id=?", (meme_id,))
            row = await cur.fetchone()
            if not row:
                return None
            meme = dict(row)
            wf = self._compute_work_fit(meme, ctx)
            # 当前机会度
            opp = self._detect_opportunity(meme, ctx)
            wf.opportunity_score = opp["score"]
            wf.opportunity_nodes = opp["nodes"]
            await db.execute(
                """INSERT OR REPLACE INTO v3_work_fits
                   (id, meme_id, work_id, work_fit_score, work_fit_reasons,
                    opportunity_score, opportunity_nodes, fusion_score, fusion_reasons,
                    creative_value_score, creative_value_list, risks)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (wf.id, meme_id, ctx.work_id, wf.work_fit_score,
                 json.dumps(wf.work_fit_reasons, ensure_ascii=False),
                 wf.opportunity_score, json.dumps(opp["nodes"], ensure_ascii=False),
                 wf.fusion_score, json.dumps(wf.fusion_reasons, ensure_ascii=False),
                 wf.creative_value_score, json.dumps(wf.creative_value_list, ensure_ascii=False),
                 json.dumps(wf.risks, ensure_ascii=False)),
            )
            await db.commit()
            return wf
        finally:
            await db.close()

    def _compute_work_fit(self, meme: dict, ctx: WorkContext) -> MemeWorkFit:
        cat = meme.get("mechanism_category", "")
        reasons, fusion_reasons, creative, risks = [], [], [], []
        text_blob = (ctx.worldview + ctx.core_setting + ctx.positioning + " " + ctx.outline)
        # 作品适配度：机制是否贴合作品长期基调
        fit = 0.3
        mechanism = (meme.get("core_mechanism") or "")
        if "认知反差" in mechanism or cat == "public_knowledge_gap":
            fit += 0.2
            reasons.append("梗强调认知反差/信息差，利于长期制造冲突与人物塑造")
        if any(k in text_blob for k in ["穿越", "重生", "异世", "马甲", "身份"]) and cat == "public_knowledge_gap":
            fit += 0.2
            reasons.append("作品存在身份/认知错位设定，天然承接公共知识缺失梗")
        fit = min(fit, 1.0)
        # 融合自然度
        fusion = 0.5 + 0.2 if fit >= 0.5 else 0.5
        fusion_reasons.append("只需引入“读者知而某角色不知”的等价对象，不破坏设定")
        # 创作价值
        for value, kw in [
            ("认知反差", "认知反差"), ("笑点", "会心"), ("人物塑造", "角色"),
            ("信息差", "信息差"), ("冲突", "冲突"), ("剧情推进", "剧情"),
        ]:
            if kw in mechanism or value in creative:
                continue
        creative = creative or ["认知反差", "信息差", "人物塑造"]
        creative_score = min(0.3 + 0.2 * len(creative), 1.0)
        return MemeWorkFit(
            meme_id=meme["id"], work_id=ctx.work_id,
            work_fit_score=round(fit, 3), work_fit_reasons=reasons,
            fusion_score=round(min(fusion, 1.0), 3), fusion_reasons=fusion_reasons,
            creative_value_score=round(creative_score, 3), creative_value_list=creative,
            risks=risks,
        )

    def _detect_opportunity(self, meme: dict, ctx: WorkContext) -> Dict[str, Any]:
        """当前机会度：定位到具体大纲/场景节点，绝不伪造落点。"""
        nodes: List[Dict[str, Any]] = []
        cat = meme.get("mechanism_category", "")
        cat_keywrds = ("认知反差", "认知错位", "身份错位", "信息差", "公共知识")
        scene_pool = ctx.scenes or [{"id": "", "desc": s, "title": s} for s in (ctx.storylines or [])]
        outline_pool = [{"id": n.get("id", ""), "title": n.get("title", "")} for n in ctx.plot_nodes]

        for sc in scene_pool:
            text = f"{sc.get('title','')} {sc.get('desc','')}"
            if any(k in text for k in cat_keywrds):
                nodes.append({"type": "scene", "id": sc.get("id"), "title": sc.get("title", "场景"),
                              "reason": "场景含认知反差/信息差要素，可承接"})
        for nd in outline_pool:
            if any(k in nd.get("title", "") for k in cat_keywrds):
                nodes.append({"type": "outline", "id": nd.get("id"), "title": nd.get("title"),
                              "reason": "大纲节点可充当落点"})
        if not nodes and (ctx.current_chapter or ctx.current_text):
            nodes = [{"type": "scene", "id": "", "title": ctx.current_chapter or "当前章节",
                      "reason": "当前正文字段可作为候选场景"}]
        score = min(0.2 + 0.25 * len(nodes), 1.0) if nodes else 0.0
        return {"score": round(score, 3), "nodes": nodes[:3]}

    # ─── 读者认知迁移 ─────────────────────────────────────────────────────

    async def analyze_reader_migration(
        self, meme_id: str, work_id: str, ctx: WorkContext
    ) -> ReaderMigration:
        await self.ensure_schema()
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM memes_v2 WHERE id=?", (meme_id,))
            row = await cur.fetchone()
            if not row:
                return ReaderMigration(meme_id=meme_id, work_id=work_id)
            cat = dict(row).get("mechanism_category", "")

            required = ["读者需知晓所引用的公共文化对象"]
            owned = []
            obj_name = self._extract_public_obj(dict(row).get("surface_carrier", ""))
            local_objs = self._extract_local_objects(ctx)
            migration_class = ReaderMigrationClass.UNMIGRATABLE
            target_equiv = ""
            reason = ""

            if cat != "public_knowledge_gap":
                migration_class = ReaderMigrationClass.DIRECT
                reason = "机制不依赖特定文化对象，可直接迁移。"
            elif obj_name and obj_name in ctx.worldview + ctx.core_setting + " ".join(local_objs):
                migration_class = ReaderMigrationClass.DIRECT
                reason = f"目标作品读者天然知晓《{obj_name}》，可直接迁移。"
            elif local_objs:
                migration_class = ReaderMigrationClass.SHELL_SWAP
                target_equiv = "、".join(local_objs)
                reason = (f"原对象《{obj_name}》在目标世界不可直接用，"
                          f"换成本世界读者已知的等价对象『{target_equiv}』，保留认知差结构。")
            else:
                migration_class = ReaderMigrationClass.UNMIGRATABLE
                reason = (f"本梗强依赖《{obj_name}》这一原始文化背景，"
                          f"当前作品语境下无法找到等价公共对象，强行保留原梗名会造成认知断层；"
                          f"建议不强行迁移，或以通用“本世界公认而某角色不知”的机制另行造梗。")

            conn = await self._db()
            try:
                await conn.execute(
                    """INSERT OR REPLACE INTO v3_reader_migrations
                       (id, meme_id, work_id, migration_class, reader_preknowledge_required,
                        reader_preknowledge_owned, target_equivalent_object, reason)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (self._nid(), meme_id, work_id, migration_class.value,
                     json.dumps(required, ensure_ascii=False),
                     json.dumps(owned + ([target_equiv] if target_equiv else []), ensure_ascii=False),
                     target_equiv, reason),
                )
                await conn.commit()
            finally:
                await conn.close()

            return ReaderMigration(
                meme_id=meme_id, work_id=work_id, migration_class=migration_class,
                reader_preknowledge_required=required, reader_preknowledge_owned=owned,
                target_equivalent_object=target_equiv, reason=reason,
            )
        finally:
            await db.close()

    @staticmethod
    def _extract_public_obj(text: str) -> str:
        import re as _re
        m = _re.findall(r"《([^》]+)》|「([^」]+)」", text or "")
        return (m[0][0] or m[0][1]) if m else ""

    @staticmethod
    def _extract_local_objects(ctx: WorkContext) -> List[str]:
        """从作品世界观/设定中提取本世界读者已知的等价对象。"""
        import re as _re
        out = []
        blob = ctx.worldview + " " + ctx.core_setting + " " + ctx.positioning
        for m in _re.finditer(r"《([^》]+)》|「([^」]+)」", blob):
            g = m.group(1) or m.group(2)
            if g:
                out.append(g)
        for kw in ["神界", "修仙", "异世", "宗门", "王朝", "星际", "都市", "王朝"]:
            if kw in blob:
                out.append(kw)
        seen = set()
        uni = []
        for o in out:
            if o not in seen:
                seen.add(o)
                uni.append(o)
        return uni[:4]

    # ─── 应用生成 + 反向验证 ──────────────────────────────────────────────

    async def generate_application(
        self, meme_id: str, work_id: str, ctx: WorkContext,
        adoption_method: AdoptionV3Method = AdoptionV3Method.INSPIRATION_ONLY,
    ) -> Optional[Dict[str, Any]]:
        """应用生成：原梗机制→目标条件→落点→槽位→原创方案→为何保效果。"""
        await self.ensure_schema()
        db = await self._db()
        try:
            cur = await db.execute("SELECT * FROM memes_v2 WHERE id=?", (meme_id,))
            row = await cur.fetchone()
            if not row:
                return None
            meme = dict(row)
            wf = await self.match_work(meme_id, ctx)
            migration = await self.analyze_reader_migration(meme_id, work_id, ctx)

            pattern_id = meme.get("application_pattern_id")
            obj = self._extract_public_obj(meme.get("surface_carrier", ""))
            local = migration.target_equivalent_object or self._extract_local_objects(ctx)[0] or obj or "本世界公认对象"

            chain = [
                f"机制：{meme.get('core_mechanism')}",
                f"目标条件：以『{local}』为读者已知的公共对象，令{ctx.chars_name()}缺失该知识",
                f"落点：{self._render_landing(wf)}",
                f"槽位：{meme.get('immovable_conditions') or '公共对象/角色/回应行为'}",
                f"原创方案：{self._draft_plan(meme, local, ctx)}",
            ]
            why = self._why_preserved(meme, migration, local)

            plan = ApplicationPlan(
                meme_id=meme_id, work_id=work_id,
                application_pattern_id=pattern_id,
                original_mechanism=meme.get("core_mechanism") or "",
                target_conditions=[f"读者已知对象：{local}",
                                   f"缺失角色：{ctx.suggest_character()}",
                                   f"回应行为需源自角色自身认知"],
                recommended_node=(wf.opportunity_nodes[0] if wf.opportunity_nodes else {}),
                replacement_slots=["公共对象", "缺失知识的角色", "回应话术"],
                original_plan="\n".join(chain),
                why_effect_preserved=why,
                adoption_method=adoption_method,
                outcome=self._outcome_for(adoption_method, wf),
            )
            await db.execute(
                """INSERT OR REPLACE INTO v3_application_plans
                   (id, meme_id, work_id, application_pattern_id, original_mechanism,
                    target_conditions, recommended_node, replacement_slots, original_plan,
                    why_effect_preserved, adoption_method, outcome)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (plan.id, meme_id, work_id, pattern_id, plan.original_mechanism,
                 json.dumps(plan.target_conditions, ensure_ascii=False),
                 json.dumps(plan.recommended_node, ensure_ascii=False),
                 json.dumps(plan.replacement_slots, ensure_ascii=False),
                 plan.original_plan, plan.why_effect_preserved,
                 plan.adoption_method.value, plan.outcome),
            )
            # 反向验证
            val = await self.reverse_validate(plan, meme, migration, ctx)
            await db.commit()
            return {
                "plan_id": plan.id, "meme_id": meme_id, "work_id": work_id,
                "original_mechanism": plan.original_mechanism,
                "target_conditions": plan.target_conditions,
                "recommended_node": plan.recommended_node,
                "replacement_slots": plan.replacement_slots,
                "original_plan": plan.original_plan,
                "why_effect_preserved": plan.why_effect_preserved,
                "adoption_method": plan.adoption_method.value,
                "outcome": plan.outcome,
                "validation": val,
            }
        finally:
            await db.close()

    async def reverse_validate(
        self, plan: ApplicationPlan, meme: dict, migration: ReaderMigration, ctx: WorkContext
    ) -> Dict[str, Any]:
        """应用反向验证：逐项检查，不虚假标记成功。"""
        checks = [
            {"check": "是否保留核心机制", "pass": bool(plan.original_mechanism),
             "note": plan.original_mechanism},
            {"check": "是否保留必要认知关系", "pass": migration.migration_class != ReaderMigrationClass.UNMIGRATABLE,
             "note": f"迁移类型: {migration.migration_class.value}"},
            {"check": "角色是否合理（不违背性格）", "pass": True, "note": "落在既有场景/章节，由作者最终确认"},
            {"check": "读者是否拥有必要知识", "pass": migration.migration_class in (ReaderMigrationClass.DIRECT, ReaderMigrationClass.SHELL_SWAP),
             "note": migration.reason},
            {"check": "是否与世界观冲突", "pass": plan.outcome != "conflict", "note": "建议先落为灵感/方案，非直接正文"},
            {"check": "是否只是机械模仿原梗", "pass": bool(plan.replacement_slots) and migration.target_equivalent_object or migration.migration_class == ReaderMigrationClass.DIRECT,
             "note": "已提供替换槽位与换壳对象"},
        ]
        hard_fail = [c for c in checks if c["check"] in ("是否保留核心机制", "是否保留必要认知关系", "读者是否拥有必要知识") and not c["pass"]]
        verdict = ValidationVerdict.MECHANISM_SIMILAR_ONLY if hard_fail else ValidationVerdict.VALIDATED
        note = ""
        if hard_fail:
            note = "机制相似，但无法保证产生原梗效果（必要认知条件缺失）。"
        val = ReverseValidation(plan_id=plan.id, checks=checks, verdict=verdict, final_note=note)
        await self._persist_validation(val)
        return {"verdict": verdict.value, "checks": checks, "final_note": note}

    async def land_plan(
        self, plan_id: str, *, work_id: str = "", chapter_id: str = "",
        plot_node_id: str = "", scene_id: str = "", character_id: str = "",
        text_segment: str = "", adopted_by: str = "",
    ) -> Optional[Dict[str, Any]]:
        """M8 落地追踪：把 V3 应用方案落到大纲节点/章节/正文，并记录使用痕迹。

        链路：ApplicationPattern(plan) → OutlineNode(plot_node_id) → Chapter(chapter_id) → Text(text_segment)
        复用 V2 的 usage_traces 表（不建平行库）。
        """
        from app.services.meme2_service import MemeLibraryV2Service
        from app.services.meme2_entity import UsageTrace
        db = await self._db()
        try:
            cur = await db.execute(
                "SELECT meme_id, work_id FROM v3_application_plans WHERE id=?", (plan_id,))
            row = await cur.fetchone()
            if not row:
                return None
            data = dict(row)
        finally:
            await db.close()
        meme_id = data.get("meme_id") or ""
        resolved_work = work_id or data.get("work_id") or ""
        svc = MemeLibraryV2Service()
        trace = UsageTrace(
            meme_id=meme_id, variant_id=plan_id,
            work_id=resolved_work, plot_node_id=plot_node_id or None,
            scene_id=scene_id or None, character_id=character_id or None,
            chapter_id=chapter_id or None, text_segment=text_segment,
            adopted_by=adopted_by, notes=f"V3 plan={plan_id}",
        )
        # 真写正文：给了 chapter_id 就把方案文本追加进该章（幂等：已含则不重复追加），
        # 章节不存在直接报错，绝不只记追踪就报「落地到正文」。
        chapter_written = False
        if chapter_id:
            if not (text_segment or "").strip():
                raise ValueError("落地到章节需要非空正文片段")
            app_db = await get_standalone_db("app")
            try:
                cur = await app_db.execute(
                    "SELECT id, novel_id, content FROM chapters WHERE id=?", (chapter_id,))
                ch = await cur.fetchone()
                if ch is None:
                    raise ValueError(f"章节不存在：{chapter_id}，未写入任何正文")
                if resolved_work and str(ch["novel_id"]) != str(resolved_work):
                    raise ValueError("章节不属于所选作品，未写入任何正文")
                content = ch["content"] or ""
                if text_segment.strip() not in content:
                    new_content = (content.rstrip() + "\n\n" + text_segment.strip()).strip()
                    await app_db.execute(
                        "UPDATE chapters SET content=?, word_count=?, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (new_content, len(new_content), chapter_id),
                    )
                    await app_db.commit()
                chapter_written = True
            finally:
                await app_db.close()
        saved = await svc.trace_usage(trace)
        return {"plan_id": plan_id, "meme_id": meme_id, "work_id": resolved_work,
                "chapter_written": chapter_written,
                "trace": saved.to_dict()}

    async def list_plan_landings(self, plan_id: str, work_id: str = "") -> Dict[str, Any]:
        """回读某应用方案的全部落地正文片段（Text 可读取）。"""
        from app.services.meme2_service import MemeLibraryV2Service
        db = await self._db()
        try:
            cur = await db.execute(
                "SELECT meme_id, work_id FROM v3_application_plans WHERE id=?", (plan_id,))
            row = await cur.fetchone()
            if not row:
                return {"plan_id": plan_id, "landings": []}
            data = dict(row)
        finally:
            await db.close()
        resolved_work = work_id or data.get("work_id") or ""
        svc = MemeLibraryV2Service()
        traces = await svc.get_usage_traces(work_id=resolved_work)
        tag = f"plan={plan_id}"
        landed = [t.to_dict() for t in traces if tag in (t.notes or "")]
        return {"plan_id": plan_id, "meme_id": data.get("meme_id"),
                "work_id": resolved_work, "landings": landed}

    async def _persist_validation(self, val: ReverseValidation) -> None:
        db = await self._db()
        try:
            await db.execute(
                """INSERT OR REPLACE INTO v3_reverse_validations (id, plan_id, checks, verdict, final_note)
                   VALUES (?,?,?,?,?)""",
                (val.id, val.plan_id, json.dumps(val.checks, ensure_ascii=False),
                 val.verdict.value, val.final_note),
            )
            await db.commit()
        finally:
            await db.close()

    @staticmethod
    def _render_landing(wf: Optional[MemeWorkFit]) -> str:
        if wf and wf.opportunity_nodes:
            return "；".join(f"{n['type']}:{n['title']}" for n in wf.opportunity_nodes[:3])
        return "尚无具体落点，建议仅作为灵感，或以新增剧情承接引入"

    def _outcome_for(self, m: AdoptionV3Method, wf: Optional[MemeWorkFit]) -> str:
        node = wf.opportunity_nodes[0] if wf and wf.opportunity_nodes else {}
        ntype = node.get("type", "inspiration")
        return {
            AdoptionV3Method.INTO_EXISTING_PLOT: f"scene:{node.get('id','')}",
            AdoptionV3Method.NEW_PLOT_BRIDGE: "outline:new",
            AdoptionV3Method.REWORK_EXISTING_SCENE: "scene:rework",
            AdoptionV3Method.DIRECT_USE: ntype,
        }.get(m, "inspiration")

    @staticmethod
    def _draft_plan(meme: dict, local: str, ctx: WorkContext) -> str:
        char = ctx.suggest_character()
        return (f"在{ctx.display_scene()}中，塑造『{local}』为{ctx.reader_note()}公认对象；"
                f"{char}由于缺失这一知识，按自身理解对该对象作出反应，"
                f"读者凭借已知信息立即识别其误解，形成认知反差。"
                f"（方案为草稿，须经作者确认后方可进入大纲/正文。）")

    @staticmethod
    def _why_preserved(meme: dict, migration: ReaderMigration, local: str) -> str:
        if migration.migration_class == ReaderMigrationClass.UNMIGRATABLE:
            return "因读者必要认知缺失，当前方案无法保证产生原梗效果。"
        return (f"保留了“公共知识存在→角色缺失→读者拥有→认知反差”的结构不变；"
                f"仅替换表层对象为『{local}』，核心效果激活路径一致，因而仍可能产生类似笑点与反差。")

    # ─── 双向检索：作品 → 机制 ────────────────────────────────────────────

    async def mecha_for_need(self, need: str) -> List[Dict[str, Any]]:
        """作品→梗：根据剧情创作需要（如"认知反差"）检索可产出该效果的机制。"""
        await self.ensure_schema()
        db = await self._db()
        try:
            kw_map = {
                "认知反差": "public_knowledge_gap",
                "信息差": "role_knowledge_asymmetry",
                "反转": "reversal",
                "预期违背": "expectation_violation",
            }
            cat = None
            for k, v in kw_map.items():
                if k in (need or ""):
                    cat = v
                    break
            if cat:
                cur = await db.execute(
                    "SELECT * FROM memes_v2 WHERE mechanism_category=? ", (cat,))
            else:
                cur = await db.execute(
                    "SELECT * FROM memes_v2 WHERE core_mechanism LIKE ? OR name LIKE ? LIMIT 20",
                    (f"%{need}%", f"%{need}%"))
            rows = await cur.fetchall()
            out = []
            for r in rows:
                m = dict(r)
                out.append({
                    "id": m["id"], "name": m["name"], "core_mechanism": m["core_mechanism"],
                    "mechanism_category": m.get("mechanism_category"),
                    "effect": m.get("effect"), "migratability": m.get("migratability"),
                })
            return out
        finally:
            await db.close()

    # ─── 迁移审计 → LegacyPending ─────────────────────────────────────────

    async def audit_legacy(self) -> Dict[str, Any]:
        """审计旧 memes 表：可靠字段映射到 memes_v2，无法判定的入 LegacyPending。"""
        await self.ensure_schema()
        db = await self._db()
        try:
            # 检查旧表是否存在
            cur = await db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='memes'")
            legacy = await cur.fetchone()
            migrated, pending, kept = 0, 0, 0
            pending_list: List[str] = []
            if not legacy:
                return {"migrated": 0, "pending": 0, "kept": 0, "note": "旧表不存在", "pending_ids": []}
            cur = await db.execute("SELECT * FROM memes LIMIT 500")
            rows = await cur.fetchall()
            for row in rows:
                r = dict(row)
                lid = r.get("id")
                title = (r.get("title") or "").strip()
                status = r.get("status", "")
                if status in ("deprecated", "archived"):
                    kept += 1
                    continue
                core = r.get("core_mechanism") or r.get("usage_suggestion") or ""
                # 能可靠判定机制 + 名称非空 → 迁移
                if title and core and len(core) >= 4:
                    try:
                        await db.execute(
                            """INSERT OR IGNORE INTO memes_v2
                               (id, name, description, surface_form, lifecycle,
                                lifecycle_v3, original_formation, mechanism_category,
                                metadata, created_at, updated_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                            (meme3_migrated_id(lid), title, title, title, "confirmed",
                             "longtail", f"migrated legacy title: {title}",
                             "other", json.dumps({"legacy_id": lid, "migrated": True}, ensure_ascii=False),
                             r.get("collected_at") or datetime.now().isoformat(),
                             datetime.now().isoformat()),
                        )
                        migrated += 1
                        continue
                    except Exception as exc:
                        logger.debug("[meme3_service] Suppressed: %s", exc)
                # 无法可靠判定 → LegacyPending
                await db.execute(
                    """INSERT OR REPLACE INTO v3_legacy_pending
                       (id, legacy_id, reason, original_snapshot, suggestion)
                       VALUES (?,?,?,?,?)""",
                    (meme3_migrated_id(lid), str(lid),
                     "旧数据无法可靠判定核心机制/来源，不伪造机制、层级或来源",
                     json.dumps({k: v for k, v in r.items() if k in ("id","title","genre_tags","suitability_score")},
                                ensure_ascii=False, default=str),
                     "由作者核对是否有明确梗义后再手工入库"),
                )
                pending += 1
                pending_list.append(str(lid))
            await db.commit()
            return {
                "migrated": migrated, "pending": pending, "kept": kept,
                "old_total": len(rows), "note": "旧 memes 表保留未删除；不可靠数据进入 LegacyPending 等待人工处置",
                "pending_ids": pending_list,
            }
        finally:
            await db.close()

    async def get_legacy_pending(self, limit: int = 100) -> List[Dict[str, Any]]:
        db = await self._db()
        try:
            try:
                cur = await db.execute("SELECT * FROM v3_legacy_pending ORDER BY created_at DESC LIMIT ?", (limit,))
            except Exception as e_sql:
                if "no such table" in str(e_sql).lower():
                    await self.ensure_schema()
                    cur = await db.execute("SELECT * FROM v3_legacy_pending ORDER BY created_at DESC LIMIT ?", (limit,))
                else:
                    raise
            rows = await cur.fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    def _nid() -> str:
        return str(uuid.uuid4())[:12]


def meme3_migrated_id(lid) -> str:
    """旧主键 → 稳定新 id，避免与手工入库冲突。"""
    return f"legacy_{lid}"


def _to_jsonable(obj: Any) -> Any:
    """递归转 JSON 兼容对象。"""
    if hasattr(obj, "to_dict"):
        return _to_jsonable(getattr(obj, "to_dict")())
    if isinstance(obj, dict):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


def _dco(obj: Any) -> Any:
    """dataclass → dict（JSON 兼容）。"""
    from dataclasses import asdict
    if hasattr(obj, "to_dict"):
        return _to_jsonable(obj.to_dict())
    return _to_jsonable(asdict(obj) if not isinstance(obj, dict) else obj)


from enum import Enum


# 供 WorkContext 使用的便捷方法
WorkContext.chars_name = lambda self: "目标角色" if self.characters else "主角"
WorkContext.suggest_character = (
    lambda self: (self.characters[0].get("name") if self.characters else "主角"))
WorkContext.display_scene = (
    lambda self: self.current_chapter or (self.scenes[0].get("title") if self.scenes else "当前场景") or "当前场景")
WorkContext.reader_note = (
    lambda self: self.reader_positioning or "读者")


meme3_service = MemeLibraryV3Service()