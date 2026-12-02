"""
MemeLibrary V2 - 数据库 Schema 与迁移

新表设计遵循 V2 数据模型:
  meme_sources    — 原始素材（Source）
  memes           — 梗实体（Meme，替代旧 memes 表语义）
  meme_variants   — 使用形态（Variant）
  work_fits       — 作品适配关系
  plot_opportunities — 剧情机会
  usage_traces    — 使用追踪
  meme_relations  — 梗关联关系

旧 memes 表保留但标记为 deprecated，数据通过迁移脚本导入新表。
"""

SCHEMA_SQL = """
-- ─── Source: 原始素材 ───
CREATE TABLE IF NOT EXISTS meme_sources (
    id          TEXT PRIMARY KEY,
    source_id   TEXT NOT NULL,          -- 关联的 Source ID（来自旧系统或外部采集）
    platform    TEXT NOT NULL,          -- weibo/baidu/zhihu/toutiao/fanqie/rank
    keyword     TEXT NOT NULL,
    raw_text    TEXT NOT NULL,
    source_url  TEXT DEFAULT '',
    collected_at  TEXT DEFAULT (datetime('now')),
    heat_score  INTEGER DEFAULT 0,
    rank        INTEGER DEFAULT 0,
    trend_delta INTEGER DEFAULT 0,
    context_snapshot TEXT DEFAULT '',
    metadata    TEXT DEFAULT '{}',
    created_at  TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_meme_sources_platform ON meme_sources(platform);
CREATE INDEX IF NOT EXISTS idx_meme_sources_collected_at ON meme_sources(collected_at);
CREATE INDEX IF NOT EXISTS idx_meme_sources_heat ON meme_sources(heat_score DESC);

-- ─── Meme: 梗实体 ───
CREATE TABLE IF NOT EXISTS memes_v2 (
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    description             TEXT DEFAULT '',
    core_mechanism          TEXT DEFAULT '',
    core_emotion            TEXT DEFAULT '',
    trigger_conditions      TEXT DEFAULT '[]',
    surface_form            TEXT DEFAULT '',
    replaceable_elements    TEXT DEFAULT '[]',
    lifecycle               TEXT DEFAULT 'emerging',
    heat_score              INTEGER DEFAULT 0,
    migratability           REAL DEFAULT 0.5,
    risks                   TEXT DEFAULT '[]',
    related_meme_ids        TEXT DEFAULT '[]',
    synonym_variants        TEXT DEFAULT '[]',
    tags                    TEXT DEFAULT '[]',
    metadata                TEXT DEFAULT '{}',
    created_at              TEXT DEFAULT (datetime('now')),
    updated_at              TEXT DEFAULT (datetime('now')),
    UNIQUE(name)
);

CREATE INDEX IF NOT EXISTS idx_memes_v2_lifecycle ON memes_v2(lifecycle);
CREATE INDEX IF NOT EXISTS idx_memes_v2_heat ON memes_v2(heat_score DESC);
CREATE INDEX IF NOT EXISTS idx_memes_v2_name ON memes_v2(name);
CREATE INDEX IF NOT EXISTS idx_memes_v2_tags ON memes_v2(tags);

-- ─── V3 扩展列（原地演进，幂等 ADD COLUMN 见 V3_ALTER_SQL） ───

-- ─── Meme-Source 关联 ───
CREATE TABLE IF NOT EXISTS meme_sources_map (
    meme_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    primary_source INTEGER DEFAULT 0,
    imported_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (meme_id, source_id),
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES meme_sources(id) ON DELETE CASCADE
);

-- ─── Variant: 使用形态 ───
CREATE TABLE IF NOT EXISTS meme_variants (
    id                          TEXT PRIMARY KEY,
    meme_id                     TEXT NOT NULL,
    granularity                 TEXT NOT NULL,
    expression                  TEXT DEFAULT '',
    applicable_scenarios        TEXT DEFAULT '[]',
    trigger_conditions          TEXT DEFAULT '[]',
    creative_function           TEXT DEFAULT '',
    required_elements           TEXT DEFAULT '[]',
    replaceable_elements        TEXT DEFAULT '[]',
    not_applicable_conditions   TEXT DEFAULT '[]',
    migration_scope             TEXT DEFAULT '[]',
    examples                    TEXT DEFAULT '[]',
    rewrite_degree              REAL DEFAULT 0.5,
    notes                       TEXT DEFAULT '',
    created_at                  TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_variants_meme_id ON meme_variants(meme_id);
CREATE INDEX IF NOT EXISTS idx_variants_granularity ON meme_variants(granularity);

-- ─── WorkFit: 作品适配 ───
CREATE TABLE IF NOT EXISTS work_fits (
    id                      TEXT PRIMARY KEY,
    meme_id                 TEXT NOT NULL,
    work_id                 TEXT NOT NULL,
    fit_level               TEXT NOT NULL,
    fit_score               REAL DEFAULT 0.0,
    fit_reasons             TEXT DEFAULT '[]',
    worldview_compatible    INTEGER DEFAULT 1,
    tone_compatible         INTEGER DEFAULT 1,
    audience_match          INTEGER DEFAULT 1,
    conflicts               TEXT DEFAULT '[]',
    created_at              TEXT DEFAULT (datetime('now')),
    updated_at              TEXT DEFAULT (datetime('now')),
    UNIQUE(meme_id, work_id),
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_work_fits_work_id ON work_fits(work_id);
CREATE INDEX IF NOT EXISTS idx_work_fits_meme_id ON work_fits(meme_id);
CREATE INDEX IF NOT EXISTS idx_work_fits_level ON work_fits(fit_level);

-- ─── PlotOpportunity: 剧情机会 ───
CREATE TABLE IF NOT EXISTS plot_opportunities (
    id                      TEXT PRIMARY KEY,
    meme_id                 TEXT NOT NULL,
    work_id                 TEXT NOT NULL,
    variant_id              TEXT DEFAULT NULL,
    opportunity_type        TEXT DEFAULT '',
    location_desc           TEXT DEFAULT '',
    confidence              REAL DEFAULT 0.0,
    adoption_method         TEXT DEFAULT 'direct',
    adoption_notes          TEXT DEFAULT '',
    plot_node_id            TEXT DEFAULT NULL,
    scene_id                TEXT DEFAULT NULL,
    character_id            TEXT DEFAULT NULL,
    chapter_id              TEXT DEFAULT NULL,
    text_ref                TEXT DEFAULT NULL,
    created_at              TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE,
    FOREIGN KEY (variant_id) REFERENCES meme_variants(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_plot_opp_work_id ON plot_opportunities(work_id);
CREATE INDEX IF NOT EXISTS idx_plot_opp_meme_id ON plot_opportunities(meme_id);
CREATE INDEX IF NOT EXISTS idx_plot_opp_confidence ON plot_opportunities(confidence DESC);

-- ─── UsageTrace: 使用追踪 ───
CREATE TABLE IF NOT EXISTS usage_traces (
    id                      TEXT PRIMARY KEY,
    meme_id                 TEXT NOT NULL,
    variant_id              TEXT DEFAULT NULL,
    work_id                 TEXT NOT NULL,
    plot_node_id            TEXT DEFAULT NULL,
    scene_id                TEXT DEFAULT NULL,
    character_id            TEXT DEFAULT NULL,
    chapter_id              TEXT DEFAULT NULL,
    text_segment            TEXT DEFAULT '',
    adopted_at              TEXT DEFAULT (datetime('now')),
    adopted_by              TEXT DEFAULT '',
    notes                   TEXT DEFAULT '',
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_usage_traces_work_id ON usage_traces(work_id);
CREATE INDEX IF NOT EXISTS idx_usage_traces_meme_id ON usage_traces(meme_id);
CREATE INDEX IF NOT EXISTS idx_usage_traces_chapter_id ON usage_traces(chapter_id);

-- ─── MemeRelation: 梗关联 ───
CREATE TABLE IF NOT EXISTS meme_relations (
    id          TEXT PRIMARY KEY,
    meme_id_a   TEXT NOT NULL,
    meme_id_b   TEXT NOT NULL,
    relation_type TEXT NOT NULL,  -- related/synonym/opposite/evolution
    strength    REAL DEFAULT 0.5,
    created_at  TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (meme_id_a) REFERENCES memes_v2(id) ON DELETE CASCADE,
    FOREIGN KEY (meme_id_b) REFERENCES memes_v2(id) ON DELETE CASCADE,
    UNIQUE(meme_id_a, meme_id_b, relation_type)
);

CREATE INDEX IF NOT EXISTS idx_meme_relations_a ON meme_relations(meme_id_a);
CREATE INDEX IF NOT EXISTS idx_meme_relations_b ON meme_relations(meme_id_b);

-- ─── 语义索引表（用于语义检索） ───
CREATE TABLE IF NOT EXISTS meme_semantic_index (
    meme_id     TEXT PRIMARY KEY,
    semantic_vector TEXT DEFAULT '',  -- 简化版: 核心机制 + 适用情境的拼接文本
    created_at  TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (meme_id) REFERENCES memes_v2(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_semantic_index_vector ON meme_semantic_index(semantic_vector);

-- ─────────────────────────────────────────────────────────────────────────
-- V3 数据模型扩展（原地演进）
-- 链路: ContentAnalysisInput → SourceBundle → SourceNode → FormationCluster
--       → MechanismHypothesis → Evidence → Meme(EffectInvariants/KnowledgeState/ApplicationPattern)
--       → Variant → ReaderMigration → ApplicationPlan → ReverseValidation
-- ─────────────────────────────────────────────────────────────────────────

-- 原始证据层
CREATE TABLE IF NOT EXISTS v3_source_bundles (
    id          TEXT PRIMARY KEY,
    input_type  TEXT DEFAULT 'text_paste',
    title       TEXT DEFAULT '',
    platform    TEXT DEFAULT '',
    node_count  INTEGER DEFAULT 0,
    media_refs  TEXT DEFAULT '[]',
    source_note TEXT DEFAULT '',
    created_at  TEXT DEFAULT (datetime('now')),
    metadata    TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS v3_source_nodes (
    id          TEXT PRIMARY KEY,
    bundle_id   TEXT NOT NULL,
    seq         INTEGER DEFAULT 0,
    content     TEXT DEFAULT '',
    content_type TEXT DEFAULT 'comment',
    platform    TEXT DEFAULT '',
    posted_at   TEXT DEFAULT NULL,
    user_anon_id TEXT DEFAULT '',
    parent_seq  INTEGER DEFAULT NULL,
    parent_node_id TEXT DEFAULT NULL,
    visibility  TEXT DEFAULT '{}',
    image_url   TEXT DEFAULT '',
    media_refs  TEXT DEFAULT '[]',
    reliability REAL DEFAULT 0.5,
    created_at  TEXT DEFAULT (datetime('now')),
    metadata    TEXT DEFAULT '{}',
    FOREIGN KEY (bundle_id) REFERENCES v3_source_bundles(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_v3_nodes_bundle ON v3_source_nodes(bundle_id);
CREATE INDEX IF NOT EXISTS idx_v3_nodes_user ON v3_source_nodes(user_anon_id);

-- 梗形成分析层
CREATE TABLE IF NOT EXISTS v3_formation_clusters (
    id              TEXT PRIMARY KEY,
    bundle_ids      TEXT DEFAULT '[]',
    node_ids        TEXT DEFAULT '[]',
    formation_type  TEXT DEFAULT 'single_utterance',
    edges           TEXT DEFAULT '[]',
    evidence_summary TEXT DEFAULT '',
    created_at      TEXT DEFAULT (datetime('now')),
    metadata        TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_v3_cluster_form ON v3_formation_clusters(formation_type);

-- 机制假设
CREATE TABLE IF NOT EXISTS v3_mechanism_hypotheses (
    id              TEXT PRIMARY KEY,
    cluster_id      TEXT NOT NULL,
    category        TEXT DEFAULT 'other',
    description     TEXT DEFAULT '',
    explanation     TEXT DEFAULT '',
    support_node_ids TEXT DEFAULT '[]',
    counter_node_ids TEXT DEFAULT '[]',
    counterfactual  TEXT DEFAULT '',
    status          TEXT DEFAULT 'proposed',
    confidence      REAL DEFAULT 0.0,
    created_at      TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (cluster_id) REFERENCES v3_formation_clusters(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_v3_hyp_cluster ON v3_mechanism_hypotheses(cluster_id);

-- 证据绑定
CREATE TABLE IF NOT EXISTS v3_evidence (
    id                 TEXT PRIMARY KEY,
    hypothesis_id      TEXT DEFAULT '',
    meme_id            TEXT DEFAULT NULL,
    node_ids           TEXT DEFAULT '[]',
    support_text       TEXT DEFAULT '',
    against_text       TEXT DEFAULT '',
    removal_consequence TEXT DEFAULT '',
    weight             REAL DEFAULT 1.0,
    created_at         TEXT DEFAULT (datetime('now'))
);

-- 认知结构 KnowledgeState
CREATE TABLE IF NOT EXISTS v3_knowledge_states (
    id                  TEXT PRIMARY KEY,
    meme_id             TEXT DEFAULT NULL,
    entries             TEXT DEFAULT '[]',
    not_known           TEXT DEFAULT '[]',
    public_shared       TEXT DEFAULT '[]',
    reader_expected     TEXT DEFAULT '[]',
    asymmetries         TEXT DEFAULT '[]',
    dependencies        TEXT DEFAULT '[]',
    mechanism_category  TEXT DEFAULT 'other',
    summary             TEXT DEFAULT '',
    created_at          TEXT DEFAULT (datetime('now'))
);

-- 效果不变量 EffectInvariants
CREATE TABLE IF NOT EXISTS v3_effect_invariants (
    id          TEXT PRIMARY KEY,
    meme_id     TEXT DEFAULT NULL,
    invariants  TEXT DEFAULT '[]',
    summary     TEXT DEFAULT ''
);

-- 应用模式 ApplicationPattern
CREATE TABLE IF NOT EXISTS v3_application_patterns (
    id                  TEXT PRIMARY KEY,
    meme_id             TEXT NOT NULL,
    abstract_chain      TEXT DEFAULT '[]',
    variation_slots     TEXT DEFAULT '[]',
    hard_constraints    TEXT DEFAULT '[]',
    original_exemplar   TEXT DEFAULT '',
    example_usage       TEXT DEFAULT '',
    created_at          TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_v3_pattern_meme ON v3_application_patterns(meme_id);

-- 候选梗 MemeCandidate
CREATE TABLE IF NOT EXISTS v3_meme_candidates (
    id                   TEXT PRIMARY KEY,
    cluster_id           TEXT DEFAULT '',
    name                 TEXT DEFAULT '',
    description          TEXT DEFAULT '',
    original_formation   TEXT DEFAULT '',
    core_mechanism       TEXT DEFAULT '',
    mechanism_category   TEXT DEFAULT 'other',
    hypotheses           TEXT DEFAULT '[]',
    validated_hypothesis_id TEXT DEFAULT NULL,
    evidence_count       INTEGER DEFAULT 0,
    formation_type       TEXT DEFAULT 'single_utterance',
    effect               TEXT DEFAULT '',
    emotion              TEXT DEFAULT '',
    propagation_reason   TEXT DEFAULT '',
    surface_carrier      TEXT DEFAULT '',
    confidence           REAL DEFAULT 0.0,
    status               TEXT DEFAULT 'candidate',
    created_at           TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_v3_candidate_status ON v3_meme_candidates(status);

-- 作品模型/匹配（V3）
CREATE TABLE IF NOT EXISTS v3_work_fits (
    id                   TEXT PRIMARY KEY,
    meme_id              TEXT NOT NULL,
    work_id              TEXT NOT NULL,
    work_fit_score       REAL DEFAULT 0.0,
    work_fit_reasons     TEXT DEFAULT '[]',
    opportunity_score    REAL DEFAULT 0.0,
    opportunity_nodes    TEXT DEFAULT '[]',
    fusion_score         REAL DEFAULT 0.0,
    fusion_reasons       TEXT DEFAULT '[]',
    creative_value_score REAL DEFAULT 0.0,
    creative_value_list  TEXT DEFAULT '[]',
    risks                TEXT DEFAULT '[]',
    created_at           TEXT DEFAULT (datetime('now')),
    UNIQUE(meme_id, work_id)
);
CREATE INDEX IF NOT EXISTS idx_v3_workfit_work ON v3_work_fits(work_id);
CREATE INDEX IF NOT EXISTS idx_v3_workfit_meme ON v3_work_fits(meme_id);

-- 读者认知迁移
CREATE TABLE IF NOT EXISTS v3_reader_migrations (
    id                    TEXT PRIMARY KEY,
    meme_id               TEXT NOT NULL,
    work_id               TEXT NOT NULL,
    migration_class       TEXT DEFAULT 'unmigratable',
    reader_preknowledge_required TEXT DEFAULT '[]',
    reader_preknowledge_owned    TEXT DEFAULT '[]',
    target_equivalent_object     TEXT DEFAULT '',
    reason                TEXT DEFAULT '',
    created_at            TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_v3_migration_work ON v3_reader_migrations(work_id);

-- 应用方案
CREATE TABLE IF NOT EXISTS v3_application_plans (
    id                   TEXT PRIMARY KEY,
    meme_id              TEXT NOT NULL,
    work_id              TEXT NOT NULL,
    variant_id           TEXT DEFAULT NULL,
    application_pattern_id TEXT DEFAULT NULL,
    original_mechanism   TEXT DEFAULT '',
    target_conditions    TEXT DEFAULT '[]',
    recommended_node     TEXT DEFAULT '{}',
    replacement_slots    TEXT DEFAULT '[]',
    original_plan        TEXT DEFAULT '',
    why_effect_preserved TEXT DEFAULT '',
    adoption_method      TEXT DEFAULT 'inspiration_only',
    outcome              TEXT DEFAULT '',
    target_outline_node_id TEXT DEFAULT NULL,
    target_scene_id      TEXT DEFAULT NULL,
    target_character_id  TEXT DEFAULT NULL,
    created_at           TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_v3_plan_work ON v3_application_plans(work_id);
CREATE INDEX IF NOT EXISTS idx_v3_plan_meme ON v3_application_plans(meme_id);

-- 反向验证
CREATE TABLE IF NOT EXISTS v3_reverse_validations (
    id          TEXT PRIMARY KEY,
    plan_id     TEXT NOT NULL,
    checks      TEXT DEFAULT '[]',
    verdict     TEXT DEFAULT 'validated',
    final_note  TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_v3_valid_plan ON v3_reverse_validations(plan_id);

-- 市场流传性
CREATE TABLE IF NOT EXISTS v3_market_spreads (
    id                 TEXT PRIMARY KEY,
    meme_id            TEXT DEFAULT NULL,
    cluster_id         TEXT DEFAULT NULL,
    evidence_level     TEXT DEFAULT 'unconfirmable',
    earliest_posted_at TEXT DEFAULT NULL,
    user_count         INTEGER DEFAULT 0,
    post_count         INTEGER DEFAULT 0,
    platform_count     INTEGER DEFAULT 0,
    variant_count      INTEGER DEFAULT 0,
    visibility_total   INTEGER DEFAULT 0,
    detail             TEXT DEFAULT '',
    created_at         TEXT DEFAULT (datetime('now'))
);

-- 数据迁移遗留
CREATE TABLE IF NOT EXISTS v3_legacy_pending (
    id               TEXT PRIMARY KEY,
    legacy_id        TEXT NOT NULL,
    reason           TEXT DEFAULT '',
    original_snapshot TEXT DEFAULT '{}',
    suggestion       TEXT DEFAULT '',
    created_at       TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_v3_legacy_legacy ON v3_legacy_pending(legacy_id);
"""


# V3 原地演进：memes_v2 扩列（幂等 ADD COLUMN，try/except 包裹，重复执行安全）
V3_ALTER_SQL = """
ALTER TABLE memes_v2 ADD COLUMN lifecycle_v3 TEXT DEFAULT 'candidate';
ALTER TABLE memes_v2 ADD COLUMN original_formation TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN formation_type TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN effect TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN propagation_reason TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN surface_carrier TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN immovable_conditions TEXT DEFAULT '[]';
ALTER TABLE memes_v2 ADD COLUMN reader_cognitive_dependency TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN migration_scope TEXT DEFAULT '[]';
ALTER TABLE memes_v2 ADD COLUMN mechanism_category TEXT DEFAULT '';
ALTER TABLE memes_v2 ADD COLUMN analysis_confidence REAL DEFAULT 0.0;
ALTER TABLE memes_v2 ADD COLUMN knowledge_state_id TEXT DEFAULT NULL;
ALTER TABLE memes_v2 ADD COLUMN effect_invariants_id TEXT DEFAULT NULL;
ALTER TABLE memes_v2 ADD COLUMN application_pattern_id TEXT DEFAULT NULL;
ALTER TABLE memes_v2 ADD COLUMN cluster_id TEXT DEFAULT NULL;
ALTER TABLE memes_v2 ADD COLUMN market_evidence_level TEXT DEFAULT 'unconfirmable';
ALTER TABLE memes_v2 ADD COLUMN market_spread_detail TEXT DEFAULT '';
"""


# 迁移：从旧 memes 表导入数据到新 schema
MIGRATION_SQL = """
-- Step 1: 迁移 Source 数据（从旧 memes.raw_sources + title 推断）
INSERT OR IGNORE INTO meme_sources (id, platform, keyword, raw_text, collected_at, heat_score, rank)
SELECT 
    id,
    source,
    title,
    COALESCE(usage_suggestion, title),
    COALESCE(collected_at, datetime('now')),
    heat,
    rank
FROM memes
WHERE status != 'deprecated';

-- Step 2: 迁移 Meme 主数据
INSERT OR IGNORE INTO memes_v2 (id, name, description, surface_form, lifecycle, heat_score, tags, metadata, created_at, updated_at)
SELECT 
    id,
    title,
    usage_suggestion,
    title,  -- 旧系统无 core_mechanism，用 title 作表层形式
    CASE 
        WHEN suitability_score >= 0.8 THEN 'peak'
        WHEN suitability_score >= 0.5 THEN 'rising'
        ELSE 'emerging'
    END,
    heat,
    genre_tags,
    json_object('deprecated', 1, 'migrated_from', 'memes'),
    COALESCE(collected_at, datetime('now')),
    datetime('now')
FROM memes
WHERE status NOT IN ('deprecated', 'archived');

-- Step 3: 建立 Meme-Source 关联
INSERT OR IGNORE INTO meme_sources_map (meme_id, source_id, primary_source)
SELECT 
    m.id,
    ms.id,
    CASE WHEN ms.keyword = m.name THEN 1 ELSE 0 END
FROM memes_v2 m
JOIN meme_sources ms ON ms.keyword = m.title
WHERE m.id = ms.id OR m.id IN (SELECT id FROM memes_v2);

-- Step 4: 标记旧表为已迁移
UPDATE memes SET status = 'deprecated' WHERE status NOT IN ('deprecated', 'archived');
"""
