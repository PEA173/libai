"""
MemeLibrary V2 - 核心服务层

提供:
  - Meme / Source / Variant CRUD
  - 作品适配分析 (WorkFit)
  - 剧情机会分析 (PlotOpportunity)
  - 承接建议 (AdoptionMethod)
  - 多维评分推荐
  - 孵化阶段反向推荐
  - 语义检索
  - 使用追踪
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_standalone_db
from app.services.meme2_entity import (
    Source, Meme, Variant, WorkFit, PlotOpportunity, UsageTrace,
    MemeRecommendResult, IncubationRecommendation,
    MemeLifecycle, VariantGranularity, FitLevel, AdoptionMethod,
)

logger = logging.getLogger(__name__)

# 推荐评分权重
RECOMMEND_WEIGHTS = {
    "market_value": 0.15,
    "work_fit": 0.25,
    "opportunity": 0.20,
    "fusion": 0.15,
    "creative_value": 0.15,
    "migration_potential": 0.10,
}
CONFLICT_RISK_PENALTY = 0.20  # 冲突风险每增加 0.1，总分扣除 0.02


class MemeLibraryV2Service:
    """梗库 V2 核心服务"""

    def __init__(self, db=None):
        self._db = db

    async def _get_db(self):
        if self._db:
            return self._db
        return await get_standalone_db("crawler")

    # ─── Source 操作 ──────────────────────────────────────────────────────

    async def create_source(self, source: Source) -> Source:
        db = await self._get_db()
        try:
            await db.execute(
                """INSERT INTO meme_sources
                   (id, platform, keyword, raw_text, source_url,
                    collected_at, heat_score, rank, trend_delta, context_snapshot, metadata)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    source.id, source.platform, source.keyword,
                    source.raw_text, source.source_url, source.collected_at.isoformat(),
                    source.heat_score, source.rank, source.trend_delta,
                    source.context_snapshot, json.dumps(source.metadata, ensure_ascii=False),
                ),
            )
            await db.commit()
            return source
        finally:
            await db.close()

    async def get_source(self, source_id: str) -> Optional[Source]:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT * FROM meme_sources WHERE id = ?", (source_id,)
            )
            row = await cursor.fetchone()
            return Source.from_row(row) if row else None
        finally:
            await db.close()

    async def list_sources(
        self,
        platform: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        sort_by: str = "heat_score",
    ) -> List[Source]:
        db = await self._get_db()
        try:
            conditions = ["1=1"]
            params: List[Any] = []
            if platform:
                conditions.append("platform = ?")
                params.append(platform)
            sql = f"SELECT * FROM meme_sources WHERE {' AND '.join(conditions)} ORDER BY {sort_by} DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [Source.from_row(r) for r in rows]
        finally:
            await db.close()

    # ─── Meme 操作 ────────────────────────────────────────────────────────

    async def create_meme(self, meme: Meme, source_ids: Optional[List[str]] = None) -> Meme:
        db = await get_standalone_db("crawler")
        try:
            await db.execute(
                """INSERT OR IGNORE INTO memes_v2
                   (id, name, description, core_mechanism, core_emotion,
                    trigger_conditions, surface_form, replaceable_elements,
                    lifecycle, heat_score, migratability, risks, tags, metadata)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    meme.id, meme.name, meme.description, meme.core_mechanism,
                    meme.core_emotion,
                    json.dumps(meme.trigger_conditions, ensure_ascii=False),
                    meme.surface_form,
                    json.dumps(meme.replaceable_elements, ensure_ascii=False),
                    meme.lifecycle.value, meme.heat_score, meme.migratability,
                    json.dumps(meme.risks, ensure_ascii=False),
                    json.dumps(meme.tags, ensure_ascii=False),
                    json.dumps(meme.metadata, ensure_ascii=False),
                ),
            )
            if source_ids:
                for sid in source_ids:
                    await db.execute(
                        """INSERT OR IGNORE INTO meme_sources_map (meme_id, source_id)
                           VALUES (?, ?)""",
                        (meme.id, sid),
                    )
            await db.commit()
            return meme
        finally:
            await db.close()

    async def get_meme(self, meme_id: str, include_variants: bool = False) -> Optional[Meme]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute("SELECT * FROM memes_v2 WHERE id = ?", (meme_id,))
            row = await cursor.fetchone()
            if not row:
                return None
            meme = Meme.from_row(row)
            if include_variants:
                meme.variants = await self.get_variants_by_meme(meme_id)
            return meme
        finally:
            await db.close()

    async def list_memes(
        self,
        lifecycle: Optional[str] = None,
        tag: Optional[str] = None,
        min_heat: int = 0,
        limit: int = 30,
        offset: int = 0,
        search_keyword: Optional[str] = None,
    ) -> List[Meme]:
        db = await get_standalone_db("crawler")
        try:
            conditions = ["1=1"]
            params: List[Any] = []
            if lifecycle:
                conditions.append("lifecycle = ?")
                params.append(lifecycle)
            if min_heat > 0:
                conditions.append("heat_score >= ?")
                params.append(min_heat)
            if search_keyword:
                conditions.append("(name LIKE ? OR description LIKE ? OR core_mechanism LIKE ?)")
                pattern = f"%{search_keyword}%"
                params.extend([pattern, pattern, pattern])
            sql = f"SELECT * FROM memes_v2 WHERE {' AND '.join(conditions)} ORDER BY heat_score DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [Meme.from_row(r) for r in rows]
        finally:
            await db.close()

    async def update_meme(self, meme_id: str, updates: Dict[str, Any]) -> Optional[Meme]:
        db = await get_standalone_db("crawler")
        try:
            set_clause = ", ".join(f"{k} = ?" for k in updates if k != "id")
            if set_clause:
                set_clause += ", updated_at = ?"
                updates["updated_at"] = datetime.now().isoformat()
            values = list(updates.values())
            values.append(meme_id)
            await db.execute(
                f"UPDATE memes_v2 SET {set_clause} WHERE id = ?",
                values,
            )
            await db.commit()
            return await self.get_meme(meme_id)
        finally:
            await db.close()

    async def delete_meme(self, meme_id: str) -> bool:
        """删除梗时保留引用关系（级联删除 Variant，WorkFit 保留但标记废弃）"""
        db = await get_standalone_db("crawler")
        try:
            await db.execute("DELETE FROM memes_v2 WHERE id = ?", (meme_id,))
            await db.commit()
            return True
        finally:
            await db.close()

    # ─── Variant 操作 ─────────────────────────────────────────────────────

    async def create_variant(self, variant: Variant) -> Variant:
        db = await get_standalone_db("crawler")
        try:
            await db.execute(
                """INSERT INTO meme_variants
                   (id, meme_id, granularity, expression, applicable_scenarios,
                    trigger_conditions, creative_function, required_elements,
                    replaceable_elements, not_applicable_conditions,
                    migration_scope, examples, rewrite_degree, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    variant.id, variant.meme_id, variant.granularity.value,
                    variant.expression,
                    json.dumps(variant.applicable_scenarios, ensure_ascii=False),
                    json.dumps(variant.trigger_conditions, ensure_ascii=False),
                    variant.creative_function,
                    json.dumps(variant.required_elements, ensure_ascii=False),
                    json.dumps(variant.replaceable_elements, ensure_ascii=False),
                    json.dumps(variant.not_applicable_conditions, ensure_ascii=False),
                    json.dumps(variant.migration_scope, ensure_ascii=False),
                    json.dumps(variant.examples, ensure_ascii=False),
                    variant.rewrite_degree, variant.notes,
                ),
            )
            await db.commit()
            return variant
        finally:
            await db.close()

    async def get_variants_by_meme(self, meme_id: str) -> List[Variant]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT * FROM meme_variants WHERE meme_id = ? ORDER BY id",
                (meme_id,),
            )
            rows = await cursor.fetchall()
            return [Variant.from_row(r) for r in rows]
        finally:
            await db.close()

    async def update_variant(self, variant_id: str, updates: Dict[str, Any]) -> Optional[Variant]:
        db = await get_standalone_db("crawler")
        try:
            set_clause = ", ".join(f"{k} = ?" for k in updates if k not in ("id",))
            values = list(updates.values())
            values.append(variant_id)
            await db.execute(
                f"UPDATE meme_variants SET {set_clause} WHERE id = ?",
                values,
            )
            await db.commit()
            return await self.get_variant(variant_id)
        finally:
            await db.close()

    async def get_variant(self, variant_id: str) -> Optional[Variant]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT * FROM meme_variants WHERE id = ?", (variant_id,)
            )
            row = await cursor.fetchone()
            return Variant.from_row(row) if row else None
        finally:
            await db.close()

    # ─── WorkFit 操作 ─────────────────────────────────────────────────────

    async def analyze_work_fit(
        self,
        meme_id: str,
        work_id: str,
        work_context: Dict[str, Any],
    ) -> WorkFit:
        """
        分析梗对作品的适配度。
        
        work_context 包含:
          worldview, core_setting, character_structure, tone, target_audience, existing_materials
        """
        db = await get_standalone_db("crawler")
        try:
            # 检查是否已存在
            cursor = await db.execute(
                "SELECT * FROM work_fits WHERE meme_id = ? AND work_id = ?",
                (meme_id, work_id),
            )
            existing = await cursor.fetchone()
            
            fit_score, reasons, conflicts = await self._calculate_fit_score(
                meme_id, work_context
            )
            
            fit_level = self._score_to_fit_level(fit_score)
            
            if existing:
                await db.execute(
                    """UPDATE work_fits SET fit_level=?, fit_score=?, fit_reasons=?,
                       worldview_compatible=?, tone_compatible=?, audience_match=?,
                       conflicts=?, updated_at=? WHERE id=?""",
                    (
                        fit_level.value, fit_score,
                        json.dumps(reasons, ensure_ascii=False),
                        int(all("worldview" not in c.lower() for c in conflicts)),
                        int(all("tone" not in c.lower() and "调性" not in c for c in conflicts)),
                        int(all("audience" not in c.lower() and "受众" not in c for c in conflicts)),
                        json.dumps(conflicts, ensure_ascii=False),
                        datetime.now().isoformat(),
                        existing[0],
                    ),
                )
                fit_id = existing[0]
            else:
                fit_id = str(uuid.uuid4())[:12]
                await db.execute(
                    """INSERT INTO work_fits
                       (id, meme_id, work_id, fit_level, fit_score, fit_reasons,
                        worldview_compatible, tone_compatible, audience_match, conflicts)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        fit_id, meme_id, work_id, fit_level.value, fit_score,
                        json.dumps(reasons, ensure_ascii=False),
                        int(all("worldview" not in c.lower() for c in conflicts)),
                        int(all("tone" not in c.lower() and "调性" not in c for c in conflicts)),
                        int(all("audience" not in c.lower() and "受众" not in c for c in conflicts)),
                        json.dumps(conflicts, ensure_ascii=False),
                    ),
                )
            await db.commit()
            
            return WorkFit(
                id=fit_id, meme_id=meme_id, work_id=work_id,
                fit_level=fit_level, fit_score=fit_score,
                fit_reasons=reasons, conflicts=conflicts,
            )
        finally:
            await db.close()

    async def get_work_fits(self, work_id: str) -> List[WorkFit]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT * FROM work_fits WHERE work_id = ? ORDER BY fit_score DESC",
                (work_id,),
            )
            rows = await cursor.fetchall()
            return [WorkFit.from_row(r) for r in rows]
        finally:
            await db.close()

    async def get_meme_work_fits(self, meme_id: str) -> List[WorkFit]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT * FROM work_fits WHERE meme_id = ? ORDER BY fit_score DESC",
                (meme_id,),
            )
            rows = await cursor.fetchall()
            return [WorkFit.from_row(r) for r in rows]
        finally:
            await db.close()

    # ─── PlotOpportunity 操作 ────────────────────────────────────────────

    async def analyze_plot_opportunities(
        self,
        meme_id: str,
        work_id: str,
        work_state: Dict[str, Any],
    ) -> List[PlotOpportunity]:
        """
        分析当前作品中的剧情机会。
        
        work_state 包含:
          outline, current_chapter, current_scene, character_states, plot_conflicts, pending_nodes
        """
        db = await get_standalone_db("crawler")
        try:
            opportunities = []
            
            # 检查是否有现有剧情节点可承接
            pending_nodes = work_state.get("pending_nodes", [])
            current_chapter = work_state.get("current_chapter")
            character_states = work_state.get("character_states", {})
            plot_conflicts = work_state.get("plot_conflicts", [])
            
            meme = await self.get_meme(meme_id, include_variants=True)
            if not meme:
                return []
            
            variants = getattr(meme, "variants", [])
            
            # 分析每个 Variant 的机会
            for variant in variants:
                confidence = await self._calculate_opportunity_confidence(
                    meme, variant, work_state
                )
                
                if confidence > 0.3:  # 只返回有足够置信度的机会
                    opp = PlotOpportunity(
                        id=str(uuid.uuid4())[:12],
                        meme_id=meme_id,
                        work_id=work_id,
                        variant_id=variant.id,
                        opportunity_type=self._infer_opportunity_type(variant, work_state),
                        location_desc=self._describe_location(variant, work_state),
                        confidence=confidence,
                        adoption_method=self._suggest_adoption_method(meme, variant, work_state),
                        adoption_notes=self._generate_adoption_notes(meme, variant, work_state),
                    )
                    opportunities.append(opp)
            
            # 如果没有具体机会但有潜在适配，生成孵化推荐
            if not opportunities and meme.migratability > 0.5:
                opp = PlotOpportunity(
                    id=str(uuid.uuid4())[:12],
                    meme_id=meme_id,
                    work_id=work_id,
                    opportunity_type="incubation",
                    location_desc="当前暂无具体剧情节点，建议作为创作灵感或新增大纲节点",
                    confidence=meme.migratability * 0.5,
                    adoption_method=AdoptionMethod.INSPIRATION,
                    adoption_notes="适合在孵化阶段作为核心机制引入",
                )
                opportunities.append(opp)
            
            # 保存机会记录
            for opp in opportunities:
                await db.execute(
                    """INSERT OR REPLACE INTO plot_opportunities
                       (id, meme_id, work_id, variant_id, opportunity_type, location_desc,
                        confidence, adoption_method, adoption_notes)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        opp.id, opp.meme_id, opp.work_id, opp.variant_id,
                        opp.opportunity_type, opp.location_desc, opp.confidence,
                        opp.adoption_method.value, opp.adoption_notes,
                    ),
                )
            await db.commit()
            
            return opportunities
        finally:
            await db.close()

    async def get_plot_opportunities(self, work_id: str) -> List[PlotOpportunity]:
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT * FROM plot_opportunities WHERE work_id = ? ORDER BY confidence DESC",
                (work_id,),
            )
            rows = await cursor.fetchall()
            return [PlotOpportunity.from_row(r) for r in rows]
        finally:
            await db.close()

    # ─── 推荐算法 ─────────────────────────────────────────────────────────

    async def recommend_memes(
        self,
        work_id: str,
        work_context: Dict[str, Any],
        limit: int = 10,
        exclude_meme_ids: Optional[List[str]] = None,
    ) -> List[MemeRecommendResult]:
        """
        多维度评分推荐。
        
        不只看热度，而是综合:
          - 市场价值
          - 作品适配度
          - 当前机会度
          - 自然融合度
          - 创作价值
          - 迁移潜力
          - 冲突风险惩罚
        """
        db = await get_standalone_db("crawler")
        try:
            exclude = set(exclude_meme_ids or [])
            
            # 获取候选梗（高热 + 高迁移性）
            cursor = await db.execute(
                """SELECT * FROM memes_v2 
                   WHERE heat_score > 0 AND id NOT IN ({})
                   ORDER BY heat_score DESC, migratability DESC
                   LIMIT ?""".format(",".join(["?"] * max(len(exclude), 1))),
                list(exclude) + [limit * 3],
            )
            candidates = [Meme.from_row(r) for r in await cursor.fetchall()]
            
            results = []
            for meme in candidates:
                if meme.id in exclude:
                    continue
                
                # 计算各维度分数
                market_value = await self._calc_market_value(meme)
                work_fit_score, fit_reasons = await self._calc_work_fit_score(meme, work_context)
                opportunity_score = await self._calc_opportunity_score(meme, work_id)
                fusion_score = await self._calc_fusion_score(meme, work_context)
                creative_value = await self._calc_creative_value(meme)
                migration_potential = meme.migratability
                
                # 冲突风险
                conflict_risk = await self._calc_conflict_risk(meme, work_context)
                
                # 综合评分
                final_score = (
                    market_value * RECOMMEND_WEIGHTS["market_value"] +
                    work_fit_score * RECOMMEND_WEIGHTS["work_fit"] +
                    opportunity_score * RECOMMEND_WEIGHTS["opportunity"] +
                    fusion_score * RECOMMEND_WEIGHTS["fusion"] +
                    creative_value * RECOMMEND_WEIGHTS["creative_value"] +
                    migration_potential * RECOMMEND_WEIGHTS["migration_potential"]
                )
                
                # 冲突风险惩罚
                final_score *= (1 - conflict_risk * CONFLICT_RISK_PENALTY)
                
                # 找最佳 Variant
                variants = await self.get_variants_by_meme(meme.id)
                best_variant = max(variants, key=lambda v: v.rewrite_degree) if variants else None
                
                # 生成解释
                reasons = self._generate_recommendation_reasons(
                    meme, work_fit_score, opportunity_score, fusion_score, conflict_risk
                )
                
                result = MemeRecommendResult(
                    meme_id=meme.id,
                    meme_name=meme.name,
                    variant_id=best_variant.id if best_variant else None,
                    variant_granularity=best_variant.granularity.value if best_variant else "",
                    market_value=market_value,
                    work_fit_score=work_fit_score,
                    opportunity_score=opportunity_score,
                    fusion_score=fusion_score,
                    creative_value=creative_value,
                    migration_potential=migration_potential,
                    conflict_risk=conflict_risk,
                    final_score=round(final_score, 3),
                    reasons=reasons,
                    suitable_granularity=best_variant.granularity.value if best_variant else "work",
                    can_place_where=self._suggest_placement(meme, work_context),
                    how_to_modify=self._suggest_modification(meme),
                    current_plot_node=self._find_plot_node(meme, work_id),
                    adoption_method=self._suggest_adoption_method(meme, best_variant, work_context).value if best_variant else AdoptionMethod.INSPIRATION.value,
                    adoption_notes=self._generate_adoption_notes(meme, best_variant, work_context) if best_variant else "建议作为创作灵感",
                )
                results.append(result)
            
            # 按综合分排序
            results.sort(key=lambda x: x.final_score, reverse=True)
            return results[:limit]
        finally:
            await db.close()

    # ─── 孵化推荐 ─────────────────────────────────────────────────────────

    async def recommend_for_incubation(
        self,
        genre: str,
        worldview: str,
        core_setting: str,
        limit: int = 10,
    ) -> List[IncubationRecommendation]:
        """
        孵化阶段推荐：从题材定位反向寻找可用梗。
        不需要作品已有剧情。
        """
        db = await get_standalone_db("crawler")
        try:
            # 获取高迁移性梗
            cursor = await db.execute(
                """SELECT * FROM memes_v2 
                   WHERE migratability >= 0.6 AND heat_score > 0
                   ORDER BY migratability DESC, heat_score DESC
                   LIMIT ?""",
                (limit * 2,),
            )
            candidates = [Meme.from_row(r) for r in await cursor.fetchall()]
            
            results = []
            for meme in candidates:
                # 检查题材匹配
                genre_match = self._check_genre_match(meme, genre)
                if not genre_match:
                    continue
                
                # 分析可形成的冲突
                suggested_conflicts = self._suggest_potential_conflicts(meme, worldview)
                suggested_characters = self._suggest_character_types(meme)
                suggested_scenes = self._suggest_scene_types(meme)
                suggested_nodes = self._suggest_outline_nodes(meme)
                
                fit_score = (genre_match + meme.migratability) / 2
                
                results.append(IncubationRecommendation(
                    meme_id=meme.id,
                    meme_name=meme.name,
                    core_mechanism=meme.core_mechanism,
                    suitable_genres=[genre],
                    suggested_conflicts=suggested_conflicts,
                    suggested_characters=suggested_characters,
                    suggested_scenes=suggested_scenes,
                    suggested_outline_nodes=suggested_nodes,
                    fit_score=round(fit_score, 3),
                    reasons=[f"题材匹配度 {genre_match:.2f}", f"迁移性强 ({meme.migratability:.2f})"],
                ))
                
                if len(results) >= limit:
                    break
            
            results.sort(key=lambda x: x.fit_score, reverse=True)
            return results[:limit]
        finally:
            await db.close()

    # ─── 语义检索 ─────────────────────────────────────────────────────────

    async def semantic_search(
        self,
        query: str,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        语义扩展检索：表面关键词不同，但核心机制相同的梗也能检索出来。
        简化版：基于关键词 + 核心机制文本的模糊匹配。
        """
        db = await get_standalone_db("crawler")
        try:
            query_lower = query.lower()
            
            # 关键词匹配
            cursor = await db.execute(
                """SELECT * FROM memes_v2 
                   WHERE name LIKE ? OR description LIKE ? OR core_mechanism LIKE ?
                   LIMIT ?""",
                (f"%{query}%", f"%{query}%", f"%{query}%", limit * 2),
            )
            candidates = [Meme.from_row(r) for r in await cursor.fetchall()]
            
            # 如果结果不足，尝试语义扩展
            if len(candidates) < limit:
                extended_queries = await self._expand_query(query)
                for ext_q in extended_queries:
                    if len(candidates) >= limit:
                        break
                    ext_cursor = await db.execute(
                        """SELECT * FROM memes_v2 
                           WHERE core_mechanism LIKE ? OR description LIKE ?
                           LIMIT ?""",
                        (f"%{ext_q}%", f"%{ext_q}%", limit),
                    )
                    ext_rows = await ext_cursor.fetchall()
                    for row in ext_rows:
                        meme = Meme.from_row(row)
                        if meme not in candidates:
                            candidates.append(meme)
            
            return [m.to_dict() for m in candidates[:limit]]
        finally:
            await db.close()

    # ─── 使用追踪 ─────────────────────────────────────────────────────────

    async def trace_usage(
        self,
        trace: UsageTrace,
    ) -> UsageTrace:
        db = await get_standalone_db("crawler")
        try:
            await db.execute(
                """INSERT INTO usage_traces
                   (id, meme_id, variant_id, work_id, plot_node_id, scene_id,
                    character_id, chapter_id, text_segment, adopted_at, adopted_by, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    trace.id, trace.meme_id, trace.variant_id, trace.work_id,
                    trace.plot_node_id, trace.scene_id, trace.character_id,
                    trace.chapter_id, trace.text_segment,
                    trace.adopted_at.isoformat(), trace.adopted_by, trace.notes,
                ),
            )
            await db.commit()
            return trace
        finally:
            await db.close()

    async def get_usage_traces(
        self,
        meme_id: Optional[str] = None,
        work_id: Optional[str] = None,
        chapter_id: Optional[str] = None,
    ) -> List[UsageTrace]:
        db = await get_standalone_db("crawler")
        try:
            conditions = ["1=1"]
            params: List[Any] = []
            if meme_id:
                conditions.append("meme_id = ?")
                params.append(meme_id)
            if work_id:
                conditions.append("work_id = ?")
                params.append(work_id)
            if chapter_id:
                conditions.append("chapter_id = ?")
                params.append(chapter_id)
            
            sql = f"SELECT * FROM usage_traces WHERE {' AND '.join(conditions)} ORDER BY adopted_at DESC"
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [UsageTrace.from_row(r) for r in rows]
        finally:
            await db.close()

    # ─── 内部计算方法 ─────────────────────────────────────────────────────

    async def _calculate_fit_score(
        self, meme_id: str, work_context: Dict[str, Any]
    ) -> Tuple[float, List[str], List[str]]:
        """计算适配度分数及理由"""
        meme = await self.get_meme(meme_id)
        if not meme:
            return 0.0, [], []
        
        score = 0.0
        reasons = []
        conflicts = []
        
        # 世界观兼容
        worldview = work_context.get("worldview", "")
        if worldview and meme.core_mechanism:
            if any(kw in worldview for kw in meme.tags):
                score += 0.3
                reasons.append(f"世界观标签匹配: {meme.tags[:3]}")
        
        # 调性兼容
        tone = work_context.get("tone", "")
        if tone and meme.core_emotion:
            if tone in meme.core_emotion or meme.core_emotion in tone:
                score += 0.2
                reasons.append(f"情绪调性匹配: {meme.core_emotion}")
        
        # 核心机制适配
        core_setting = work_context.get("core_setting", "")
        if core_setting and meme.core_mechanism:
            if any(kw in core_setting for kw in meme.core_mechanism.split()):
                score += 0.3
                reasons.append("核心机制与设定契合")
        
        # 检查冲突
        existing_materials = work_context.get("existing_materials", [])
        for mat in existing_materials:
            if meme.name in mat or any(kw in mat for kw in meme.risks):
                conflicts.append(f"与已有素材冲突: {mat}")
                score -= 0.1
        
        return min(max(score, 0.0), 1.0), reasons, conflicts

    def _score_to_fit_level(self, score: float) -> FitLevel:
        if score >= 0.8:
            return FitLevel.HIGH
        elif score >= 0.6:
            return FitLevel.MIGRATABLE
        elif score >= 0.4:
            return FitLevel.OPPORTUNITY
        elif score >= 0.2:
            return FitLevel.POTENTIAL
        return FitLevel.NOT_RECOMMENDED

    async def _calc_market_value(self, meme: Meme) -> float:
        """市场价值：基于热度和生命周期"""
        lifecycle_bonus = {
            MemeLifecycle.EMERGING: 0.8,
            MemeLifecycle.RISING: 1.0,
            MemeLifecycle.PEAK: 0.9,
            MemeLifecycle.DECLINING: 0.5,
            MemeLifecycle.CLASSIC: 0.7,
        }
        heat_factor = min(meme.heat_score / 100, 1.0) if meme.heat_score > 0 else 0.3
        lifecycle = meme.lifecycle if isinstance(meme.lifecycle, MemeLifecycle) else MemeLifecycle.RISING
        return round(heat_factor * 0.6 + lifecycle_bonus[lifecycle] * 0.4, 3)

    async def _calc_work_fit_score(self, meme_id: str, work_context: Dict) -> Tuple[float, List[str]]:
        """作品适配分数"""
        score, reasons, _ = await self._calculate_fit_score(meme_id, work_context)
        return score, reasons

    async def _calc_opportunity_score(self, meme_id: str, work_id: str) -> float:
        """当前机会度"""
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                "SELECT AVG(confidence) FROM plot_opportunities WHERE meme_id = ? AND work_id = ?",
                (meme_id, work_id),
            )
            row = await cursor.fetchone()
            return float(row[0]) if row and row[0] else 0.0
        finally:
            await db.close()

    async def _calc_fusion_score(self, meme: Meme, work_context: Dict) -> float:
        """自然融合度：基于可替换元素数量"""
        replaceable = len(meme.replaceable_elements)
        base_score = min(replaceable / 5, 1.0) * 0.5  # 可替换元素越多，融合越容易
        lifecycle = meme.lifecycle if isinstance(meme.lifecycle, MemeLifecycle) else MemeLifecycle.RISING
        lifecycle_factor = {
            MemeLifecycle.EMERGING: 0.7,
            MemeLifecycle.RISING: 0.9,
            MemeLifecycle.PEAK: 0.8,
            MemeLifecycle.DECLINING: 0.6,
            MemeLifecycle.CLASSIC: 0.8,
        }.get(lifecycle, 0.7)
        return round(base_score + lifecycle_factor * 0.5, 3)

    async def _calc_creative_value(self, meme: Meme) -> float:
        """创作价值：基于核心机制的抽象程度"""
        mechanism_clarity = 0.5
        if meme.core_mechanism and len(meme.core_mechanism) > 10:
            mechanism_clarity = 0.8
        emotion_depth = 0.5
        if meme.core_emotion:
            emotion_depth = 0.7
        return round((mechanism_clarity + emotion_depth) / 2, 3)

    async def _calc_conflict_risk(self, meme: Meme, work_context: Dict) -> float:
        """冲突风险"""
        risk_count = len(meme.risks)
        base_risk = min(risk_count / 5, 1.0) * 0.5
        return round(base_risk, 3)

    def _generate_recommendation_reasons(
        self, meme: Meme, fit_score: float, opp_score: float,
        fusion_score: float, conflict_risk: float
    ) -> List[str]:
        reasons = []
        if fit_score >= 0.7:
            reasons.append(f"作品适配度高 ({fit_score:.2f})")
        elif fit_score >= 0.5:
            reasons.append(f"作品可适配 ({fit_score:.2f})")
        if opp_score >= 0.5:
            reasons.append(f"当前有机会落地 ({opp_score:.2f})")
        if fusion_score >= 0.6:
            reasons.append("易于自然融合")
        if conflict_risk < 0.3:
            reasons.append("冲突风险低")
        elif conflict_risk > 0.6:
            reasons.append(f"注意冲突风险 ({conflict_risk:.2f})")
        if not reasons:
            reasons.append("综合评分中等，建议参考其他推荐")
        return reasons

    def _suggest_placement(self, meme: Meme, work_context: Dict) -> str:
        """建议放置位置"""
        if work_context.get("current_chapter"):
            return f"当前章节: {work_context['current_chapter']}"
        if work_context.get("pending_nodes"):
            return f"待处理剧情节点: {len(work_context['pending_nodes'])} 个"
        return "可作为新增剧情节点引入"

    def _suggest_modification(self, meme: Meme) -> str:
        """建议改写方式"""
        if meme.replaceable_elements:
            return f"可替换元素: {', '.join(meme.replaceable_elements[:3])}"
        if meme.surface_form != meme.core_mechanism:
            return "建议剥离表层形式，提取核心机制后重构"
        return "可直接使用，或根据作品调性微调"

    def _find_plot_node(self, meme_id: str, work_id: str) -> str:
        """查找当前可承接的剧情节点"""
        # 简化实现：返回最近的机会描述
        return "参考 plot_opportunities 表中的 location_desc 字段"

    # ─── 孵化推荐辅助方法 ─────────────────────────────────────────────────

    def _check_genre_match(self, meme: Meme, genre: str) -> float:
        """检查题材匹配度"""
        if not meme.tags:
            return 0.5  # 默认中等匹配
        genre_keywords = genre.split()
        matches = sum(1 for kw in genre_keywords if any(kw in tag for tag in meme.tags))
        return min(matches / max(len(genre_keywords), 1), 1.0)

    def _suggest_potential_conflicts(self, meme: Meme, worldview: str) -> List[str]:
        """建议潜在冲突"""
        conflicts = []
        if "冲突" in meme.core_mechanism or "矛盾" in meme.core_mechanism:
            conflicts.append("核心机制已含冲突元素")
        if meme.core_emotion and "愤怒" in meme.core_emotion:
            conflicts.append("可激发角色间的情感冲突")
        if not conflicts:
            conflicts.append("需结合世界观构建具体冲突")
        return conflicts[:3]

    def _suggest_character_types(self, meme: Meme) -> List[str]:
        """建议人物类型"""
        chars = []
        if "主角" in meme.surface_form or "英雄" in meme.surface_form:
            chars.append("主角型")
        if "配角" in meme.surface_form or "助手" in meme.surface_form:
            chars.append("配角型")
        if not chars:
            chars.append("可根据核心机制定义")
        return chars[:3]

    def _suggest_scene_types(self, meme: Meme) -> List[str]:
        """建议场景类型"""
        scenes = []
        for sc in meme.trigger_conditions:
            if "场景" in sc or "场合" in sc:
                scenes.append(sc)
        if not scenes:
            scenes.append("高冲突场景")
            scenes.append("人物对峙场景")
        return scenes[:3]

    def _suggest_outline_nodes(self, meme: Meme) -> List[str]:
        """建议大纲节点"""
        nodes = []
        if "开端" in meme.core_mechanism or "引入" in meme.core_mechanism:
            nodes.append("开篇引入")
        if "转折" in meme.core_mechanism or "高潮" in meme.core_mechanism:
            nodes.append("情节转折")
        if not nodes:
            nodes.append("可插入任意剧情节点")
        return nodes[:3]

    # ─── 机会分析辅助方法 ─────────────────────────────────────────────────

    async def _calculate_opportunity_confidence(
        self, meme: Meme, variant: Variant, work_state: Dict
    ) -> float:
        """计算机会置信度"""
        confidence = 0.0
        
        # 大纲匹配
        outline = work_state.get("outline", "")
        if outline and variant.expression:
            if any(kw in outline for kw in variant.applicable_scenarios):
                confidence += 0.3
        
        # 当前章节匹配
        current_chapter = work_state.get("current_chapter", "")
        if current_chapter:
            if any(kw in current_chapter for kw in variant.trigger_conditions):
                confidence += 0.2
        
        # 角色状态匹配
        char_states = work_state.get("character_states", {})
        for char_id, state in char_states.items():
            if any(kw in str(state) for kw in variant.required_elements):
                confidence += 0.2
        
        # 冲突匹配
        conflicts = work_state.get("plot_conflicts", [])
        for conflict in conflicts:
            if any(kw in str(conflict) for kw in variant.creative_function.split()):
                confidence += 0.15
        
        return min(confidence, 1.0)

    def _infer_opportunity_type(self, variant: Variant, work_state: Dict) -> str:
        """推断机会类型"""
        if work_state.get("outline"):
            return "outline"
        if work_state.get("current_chapter"):
            return "scene"
        if work_state.get("pending_nodes"):
            return "conflict"
        return "incubation"

    def _describe_location(self, variant: Variant, work_state: Dict) -> str:
        """描述可落地位置"""
        parts = []
        if work_state.get("current_chapter"):
            parts.append(f"当前章节: {work_state['current_chapter']}")
        if work_state.get("outline"):
            parts.append("大纲节点")
        if work_state.get("pending_nodes"):
            parts.append(f"{len(work_state['pending_nodes'])}个待处理节点")
        return " + ".join(parts) if parts else "当前暂无具体剧情承接，建议作为新增节点"

    def _suggest_adoption_method(
        self, meme: Meme, variant: Optional[Variant], work_state: Dict
    ) -> AdoptionMethod:
        """建议承接方式"""
        if not variant:
            return AdoptionMethod.INSPIRATION
        
        if work_state.get("current_chapter") and work_state.get("pending_nodes"):
            return AdoptionMethod.GENERATE_PLOT
        elif work_state.get("current_chapter"):
            return AdoptionMethod.INTEGRATE_EXISTING
        elif work_state.get("outline"):
            return AdoptionMethod.NEW_NODE
        elif variant.rewrite_degree > 0.7:
            return AdoptionMethod.ADAPTED
        elif variant.rewrite_degree < 0.3:
            return AdoptionMethod.DIRECT
        return AdoptionMethod.INSPIRATION

    def _generate_adoption_notes(
        self, meme: Meme, variant: Optional[Variant], work_state: Dict
    ) -> str:
        """生成承接说明"""
        if not variant:
            return f"核心机制: {meme.core_mechanism}。建议结合世界观逐步引入。"
        
        method = self._suggest_adoption_method(meme, variant, work_state)
        notes_map = {
            AdoptionMethod.DIRECT: "可直接植入当前剧情，无需大幅修改。",
            AdoptionMethod.ADAPTED: "建议根据作品调性进行改写后再植入。",
            AdoptionMethod.INTEGRATE_EXISTING: "可融入已有剧情线，增强张力。",
            AdoptionMethod.GENERATE_PLOT: "建议生成新的剧情节点来承接此梗。",
            AdoptionMethod.NEW_NODE: "适合作为新增大纲节点引入。",
            AdoptionMethod.INSPIRATION: "适合作为创作灵感，暂不强制植入。",
            AdoptionMethod.DEFERRED: "当前时机不成熟，建议暂缓引入。",
        }
        return notes_map.get(method, "建议进一步评估后决定承接方式。")

    # ─── 语义扩展 ─────────────────────────────────────────────────────────

    async def _expand_query(self, query: str) -> List[str]:
        """基于核心机制的语义扩展"""
        # 简化版：返回查询本身和相关关键词
        expansions = [query]
        
        # 尝试从数据库中找相关梗
        db = await get_standalone_db("crawler")
        try:
            cursor = await db.execute(
                """SELECT core_mechanism FROM memes_v2 
                   WHERE name LIKE ? LIMIT 3""",
                (f"%{query}%",),
            )
            rows = await cursor.fetchall()
            for row in rows:
                if row and row[0]:
                    expansions.append(row[0])
        finally:
            await db.close()
        
        return list(set(expansions))[:5]


# 单例服务
meme2_service = MemeLibraryV2Service()
