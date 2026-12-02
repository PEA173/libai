"""world_model.db schema DDL（per-novel，25 张表）。

所有表不含 novel_id（db 归属由 world_meta 标识）。
字段定义见 docs/superpowers/specs/sqlite-schema.md。

M2.1 新增（21-23）：entity_versions / entity_branches / entity_tags。
- 21 entity_versions：版本化世界模型核心，snapshot 存结构化 JSON（不存 Markdown 全文）
- 22 entity_branches：实体级分支树（与 world_branches 世界级分支互补）
- 23 entity_tags：跨实体搜索（如"所有背叛者""所有北方势力"）

M2.6 新增（24-25）：events / event_impacts。
- 24 events：事件时间线（Event Sourcing 核心，不可变事件事实）
- 25 event_impacts：事件影响桥接（事件→世界变化的因果链路）

M2.8 新增（26）：world_snapshots。
- 26 world_snapshots：世界状态物化缓存（避免重复重建，支持增量 replay）
- 同时为 events 表新增 event_sequence 列（INTEGER，分支内单调递增）

M2.9 新增（27）：relationship_versions。
- 27 relationship_versions：关系世界状态版本化（Entity 管状态演化，Relationship 管关系演化）
- 新增 M2_9_POST_BACKFILL_SQL 索引
"""

SCHEMA_SQL = """
-- 0. db 元信息
CREATE TABLE IF NOT EXISTS world_meta (
    id INTEGER PRIMARY KEY DEFAULT 1,
    novel_id TEXT NOT NULL,
    novel_name TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 1. 实体索引
CREATE TABLE IF NOT EXISTS entities_index (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT,
    branch_id TEXT NOT NULL DEFAULT 'main',
    origin_entity_id TEXT,
    file_path TEXT,
    importance INTEGER,
    status TEXT,
    approval_status TEXT NOT NULL DEFAULT 'approved',
    proposed_by TEXT,
    source_chapters TEXT,
    confidence REAL,
    content_hash TEXT,
    parsed_at TIMESTAMP,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (origin_entity_id) REFERENCES entities_index(id)
);
CREATE INDEX IF NOT EXISTS idx_entities_branch_type ON entities_index(branch_id, entity_type);
CREATE INDEX IF NOT EXISTS idx_entities_name ON entities_index(name);
CREATE INDEX IF NOT EXISTS idx_entities_origin ON entities_index(origin_entity_id);

-- 2. 关系（图谱边唯一真源，evidence 已实体化到 relationship_evidence）
CREATE TABLE IF NOT EXISTS relationships (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    relation_type TEXT,
    relation_group TEXT,
    classification_status TEXT NOT NULL DEFAULT 'classified',
    strength REAL,
    status TEXT,
    start_chapter INTEGER,
    end_chapter INTEGER,
    branch_id TEXT NOT NULL DEFAULT 'main',
    origin_relation_id TEXT,
    confidence REAL,
    proposed_by TEXT,
    approval_status TEXT NOT NULL DEFAULT 'approved',
    source_file TEXT,
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    FOREIGN KEY (source_id) REFERENCES entities_index(id),
    FOREIGN KEY (target_id) REFERENCES entities_index(id),
    FOREIGN KEY (branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (origin_relation_id) REFERENCES relationships(id)
);
CREATE INDEX IF NOT EXISTS idx_rel_endpoints ON relationships(source_id, target_id, branch_id);
CREATE INDEX IF NOT EXISTS idx_rel_branch_type ON relationships(branch_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_rel_start ON relationships(start_chapter);

-- 3. 关系变化历史
CREATE TABLE IF NOT EXISTS relationship_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relationship_id TEXT NOT NULL,
    change_type TEXT NOT NULL,
    from_value TEXT,
    to_value TEXT,
    change_chapter INTEGER,
    actor_type TEXT,
    actor_id TEXT,
    timestamp TIMESTAMP,
    FOREIGN KEY (relationship_id) REFERENCES relationships(id)
);
CREATE INDEX IF NOT EXISTS idx_relhist_rel ON relationship_history(relationship_id);
CREATE INDEX IF NOT EXISTS idx_relhist_chap ON relationship_history(change_chapter);

-- 4. 关系证据（实体化，替代 JSON）
CREATE TABLE IF NOT EXISTS relationship_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relationship_id TEXT NOT NULL,
    document_id TEXT,
    chapter INTEGER,
    quote TEXT NOT NULL DEFAULT '',
    paragraph_index INTEGER,
    char_start INTEGER,
    char_end INTEGER,
    extraction_note TEXT,
    confidence REAL DEFAULT 1.0,
    created_by TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (relationship_id) REFERENCES relationships(id),
    FOREIGN KEY (document_id) REFERENCES documents_index(id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_rel ON relationship_evidence(relationship_id);
CREATE INDEX IF NOT EXISTS idx_evidence_doc ON relationship_evidence(document_id);
CREATE INDEX IF NOT EXISTS idx_evidence_chap ON relationship_evidence(chapter);

-- 5. 事件索引（含 time_label/era/sort_order）
CREATE TABLE IF NOT EXISTS events_index (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    event_type TEXT,
    branch_id TEXT NOT NULL DEFAULT 'main',
    time_point INTEGER,
    time_label TEXT,
    era TEXT,
    sort_order REAL,
    parent_event_id TEXT,
    caused_by_event_id TEXT,
    impact TEXT,
    location_id TEXT,
    origin_entity_id TEXT,
    approval_status TEXT NOT NULL DEFAULT 'approved',
    proposed_by TEXT,
    source_chapters TEXT,
    confidence REAL,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (parent_event_id) REFERENCES events_index(id),
    FOREIGN KEY (caused_by_event_id) REFERENCES events_index(id),
    FOREIGN KEY (location_id) REFERENCES entities_index(id),
    FOREIGN KEY (origin_entity_id) REFERENCES events_index(id)
);
CREATE INDEX IF NOT EXISTS idx_events_branch_time ON events_index(branch_id, time_point);
CREATE INDEX IF NOT EXISTS idx_events_branch_sort ON events_index(branch_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_events_cause ON events_index(caused_by_event_id);

-- 6. 事件参与者
CREATE TABLE IF NOT EXISTS event_participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    role TEXT,
    branch_id TEXT NOT NULL DEFAULT 'main',
    FOREIGN KEY (event_id) REFERENCES events_index(id),
    FOREIGN KEY (entity_id) REFERENCES entities_index(id)
);
CREATE INDEX IF NOT EXISTS idx_evpart_event ON event_participants(event_id);
CREATE INDEX IF NOT EXISTS idx_evpart_entity ON event_participants(entity_id);
CREATE INDEX IF NOT EXISTS idx_evpart_branch_entity ON event_participants(branch_id, entity_id);

-- 7. 因果链
CREATE TABLE IF NOT EXISTS causal_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_id TEXT NOT NULL,
    target_event_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    probability REAL,
    confidence REAL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    evidence TEXT,
    FOREIGN KEY (source_event_id) REFERENCES events_index(id),
    FOREIGN KEY (target_event_id) REFERENCES events_index(id)
);
CREATE INDEX IF NOT EXISTS idx_causal_src ON causal_links(source_event_id, branch_id);
CREATE INDEX IF NOT EXISTS idx_causal_tgt ON causal_links(target_event_id, branch_id);

-- 8. 文档索引
CREATE TABLE IF NOT EXISTS documents_index (
    id TEXT PRIMARY KEY,
    doc_type TEXT NOT NULL,
    title TEXT NOT NULL,
    file_path TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    status TEXT,
    word_count INTEGER,
    volume TEXT,
    chapter_number INTEGER,
    content_hash TEXT,
    summary TEXT,
    parsed_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_docs_type_branch ON documents_index(doc_type, branch_id);
CREATE INDEX IF NOT EXISTS idx_docs_chapnum ON documents_index(chapter_number);
CREATE INDEX IF NOT EXISTS idx_docs_hash ON documents_index(content_hash);

-- 9. 文档-实体关联
CREATE TABLE IF NOT EXISTS document_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    mention_count INTEGER,
    first_position INTEGER,
    branch_id TEXT NOT NULL DEFAULT 'main',
    FOREIGN KEY (document_id) REFERENCES documents_index(id),
    FOREIGN KEY (entity_id) REFERENCES entities_index(id)
);
CREATE INDEX IF NOT EXISTS idx_docent_doc ON document_entities(document_id);
CREATE INDEX IF NOT EXISTS idx_docent_entity ON document_entities(entity_id);

-- 10. 文件索引（id↔文件名映射）
CREATE TABLE IF NOT EXISTS file_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    content_hash TEXT,
    file_mtime TIMESTAMP,
    parsed_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_file_entity ON file_index(entity_id);
CREATE INDEX IF NOT EXISTS idx_file_path ON file_index(file_path);

-- 11. 提取任务追踪
CREATE TABLE IF NOT EXISTS extraction_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT NOT NULL,
    target TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    model TEXT,
    prompt_hash TEXT,
    result_hash TEXT,
    result_summary TEXT,
    error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_jobs_type_status ON extraction_jobs(job_type, status);
CREATE INDEX IF NOT EXISTS idx_jobs_target ON extraction_jobs(target);

-- 12. 3D/2D 坐标持久化
CREATE TABLE IF NOT EXISTS graph_layout_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    x REAL,
    y REAL,
    z REAL,
    pinned INTEGER NOT NULL DEFAULT 0,
    layout_version TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(node_id, branch_id, node_type)
);
CREATE INDEX IF NOT EXISTS idx_layout_branch ON graph_layout_positions(branch_id);

-- 13. 分支树
CREATE TABLE IF NOT EXISTS world_branches (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    parent_branch_id TEXT,
    fork_event_id TEXT,
    branch_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    description TEXT,
    created_at TIMESTAMP,
    FOREIGN KEY (parent_branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (fork_event_id) REFERENCES events_index(id)
);
CREATE INDEX IF NOT EXISTS idx_branch_parent ON world_branches(parent_branch_id);
CREATE INDEX IF NOT EXISTS idx_branch_type_status ON world_branches(branch_type, status);

-- 14. 实体分支差异
CREATE TABLE IF NOT EXISTS entity_overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    branch_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    field_name TEXT NOT NULL,
    override_value TEXT,
    override_type TEXT NOT NULL,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (entity_id) REFERENCES entities_index(id)
);
CREATE INDEX IF NOT EXISTS idx_eov_branch_entity ON entity_overrides(branch_id, entity_id);

-- 15. 关系分支差异
CREATE TABLE IF NOT EXISTS relationship_overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    branch_id TEXT NOT NULL,
    relationship_id TEXT,
    operation TEXT NOT NULL,
    override_value TEXT,
    new_relation_data TEXT,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (relationship_id) REFERENCES relationships(id)
);
CREATE INDEX IF NOT EXISTS idx_rov_branch_rel ON relationship_overrides(branch_id, relationship_id);

-- 16. 分支快照
CREATE TABLE IF NOT EXISTS branch_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    branch_id TEXT NOT NULL,
    snapshot_path TEXT NOT NULL,
    snapshot_type TEXT NOT NULL,
    entity_count INTEGER,
    relation_count INTEGER,
    created_at TIMESTAMP,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id)
);

-- 17. 提案
CREATE TABLE IF NOT EXISTS world_change_proposals (
    id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    proposal_type TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    before_snapshot TEXT,
    after_snapshot TEXT,
    approval_status TEXT NOT NULL DEFAULT 'pending',
    approved_by TEXT,
    created_at TIMESTAMP,
    reviewed_at TIMESTAMP,
    review_note TEXT,
    FOREIGN KEY (branch_id) REFERENCES world_branches(id)
);
CREATE INDEX IF NOT EXISTS idx_prop_branch_status ON world_change_proposals(branch_id, approval_status);

-- 18. 审计
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    actor_type TEXT NOT NULL,
    actor_id TEXT,
    target_type TEXT NOT NULL,
    target_id TEXT,
    branch_id TEXT,
    before TEXT,
    after TEXT,
    proposal_id TEXT,
    timestamp TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_target ON audit_log(target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_log(actor_type, actor_id);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(timestamp);

-- 19. 合并请求
CREATE TABLE IF NOT EXISTS world_merge_requests (
    id TEXT PRIMARY KEY,
    source_branch_id TEXT NOT NULL,
    target_branch_id TEXT NOT NULL,
    diff_summary TEXT,
    conflict_report TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    requested_by TEXT,
    merged_by TEXT,
    created_at TIMESTAMP,
    merged_at TIMESTAMP,
    merge_note TEXT,
    FOREIGN KEY (source_branch_id) REFERENCES world_branches(id),
    FOREIGN KEY (target_branch_id) REFERENCES world_branches(id)
);

-- 20. 旧数据迁移映射
CREATE TABLE IF NOT EXISTS legacy_id_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    old_table TEXT NOT NULL,
    old_id TEXT NOT NULL,
    new_id TEXT NOT NULL,
    entity_type TEXT,
    migrated_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_legacy_old ON legacy_id_map(old_table, old_id);
CREATE INDEX IF NOT EXISTS idx_legacy_new ON legacy_id_map(new_id);

-- 21. 实体版本（版本化世界模型核心 — M2.1）
-- snapshot 存结构化 JSON（name/entity_type/attributes），不存 Markdown 全文。
-- Markdown 是 Source，SQLite 是 Projection；版本系统需快速 diff。
-- branch_id 为多态引用：可指向 world_branches.id（如 'main'）或 entity_branches.id
-- （'ebr_xxx'），故不加 FK 约束（SQLite 不支持多态 FK）。
CREATE TABLE IF NOT EXISTS entity_versions (
    id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    version INTEGER NOT NULL,
    parent_version_id TEXT,
    snapshot TEXT NOT NULL,
    change_type TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(entity_id, branch_id, version),
    FOREIGN KEY (entity_id) REFERENCES entities_index(id),
    FOREIGN KEY (parent_version_id) REFERENCES entity_versions(id)
);
CREATE INDEX IF NOT EXISTS idx_eversion_entity_branch ON entity_versions(entity_id, branch_id, version);
CREATE INDEX IF NOT EXISTS idx_eversion_parent ON entity_versions(parent_version_id);

-- 22. 实体分支（实体级分支树 — M2.1）
-- 与 world_branches（世界级分支）互补：entity_branches 追踪单个实体的版本分叉。
-- parent_branch_id 为多态引用：可指向 world_branches.id（如 'main'）或另一
-- entity_branches.id（'ebr_xxx'），故不加 FK 约束（SQLite 不支持多态 FK）。
CREATE TABLE IF NOT EXISTS entity_branches (
    id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_branch_id TEXT,
    fork_version_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (entity_id) REFERENCES entities_index(id),
    FOREIGN KEY (fork_version_id) REFERENCES entity_versions(id)
);
CREATE INDEX IF NOT EXISTS idx_ebranch_entity ON entity_branches(entity_id);
CREATE INDEX IF NOT EXISTS idx_ebranch_parent ON entity_branches(parent_branch_id);

-- 23. 实体标签（M2.1）
-- 支持跨实体搜索：所有"背叛者"、所有"北方势力"、所有"禁地"
CREATE TABLE IF NOT EXISTS entity_tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    category TEXT,
    created_by TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (entity_id) REFERENCES entities_index(id)
);
CREATE INDEX IF NOT EXISTS idx_etag_entity ON entity_tags(entity_id);
CREATE INDEX IF NOT EXISTS idx_etag_tag ON entity_tags(tag);
CREATE INDEX IF NOT EXISTS idx_etag_category ON entity_tags(category);

-- 24. 事件时间线（Event Sourcing 核心，不可变 — M2.6）
-- 事件是因果链的源头，entity/relationship 是事件的投影结果。
-- 事件主体不存 subject_entity_id/object_entity_id，通过 event_impacts 中间表关联。
-- parent_event_id 形成事件分支链（同构 entity_versions.parent_version_id）。
-- supersedes_event_id 形成不可变修正链（Tombstone 模式）。
-- status: active / superseded / deleted。不可 DELETE，修正通过新事件 + supersedes_event_id。
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    event_type TEXT NOT NULL,
    occurred_at TEXT,
    story_position TEXT,
    description TEXT NOT NULL,
    parent_event_id TEXT,
    supersedes_event_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    metadata TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (parent_event_id) REFERENCES events(id)
);
CREATE INDEX IF NOT EXISTS idx_events_novel_branch ON events(novel_id, branch_id);
CREATE INDEX IF NOT EXISTS idx_events_novel_position ON events(novel_id, story_position);
CREATE INDEX IF NOT EXISTS idx_events_parent ON events(parent_event_id);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(novel_id, status);

-- 25. 事件影响（事件→世界变化的桥接层 — M2.6）
-- 一个事件可影响多个实体/关系（如"战争爆发"同时影响 Faction A、Faction B、Character C）。
-- before_state/after_state 为 JSON，记录变更前后状态，支撑事件回放。
-- target_type: entity / relationship
-- impact_type: attribute_change / relationship_change / status_change
CREATE TABLE IF NOT EXISTS event_impacts (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    impact_type TEXT NOT NULL,
    before_state TEXT,
    after_state TEXT,
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (event_id) REFERENCES events(id)
);
CREATE INDEX IF NOT EXISTS idx_event_impacts_event ON event_impacts(event_id);
CREATE INDEX IF NOT EXISTS idx_event_impacts_target ON event_impacts(target_type, target_id);

-- 26. 世界状态快照（M2.8 World Materialization — 物化缓存）
-- 将 WorldProjection 序列化存储，避免重复重建。
-- event_cursor: 该快照已消费到的最后 event_sequence（INTEGER，可 O(1) 比较）。
-- fork_event_cursor: 分支继承点（what_if 分支从 main 的哪个 event_sequence 分叉）。
-- parent_snapshot_id: 分支继承的父快照（用于追溯继承链）。
-- is_valid: 0=已失效（新事件创建后标记失效），查询时只取 is_valid=1。
-- 快照身份：(novel_id, branch_id, chapter, event_cursor)
CREATE TABLE IF NOT EXISTS world_snapshots (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    chapter INTEGER,
    event_cursor INTEGER NOT NULL,
    projection_data TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    parent_snapshot_id TEXT,
    fork_event_cursor INTEGER,
    is_valid INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (parent_snapshot_id) REFERENCES world_snapshots(id)
);
CREATE INDEX IF NOT EXISTS idx_ws_novel_branch_chapter
    ON world_snapshots(novel_id, branch_id, chapter);
CREATE INDEX IF NOT EXISTS idx_ws_novel_branch_valid
    ON world_snapshots(novel_id, branch_id, is_valid);
CREATE INDEX IF NOT EXISTS idx_ws_cursor_lookup
    ON world_snapshots(novel_id, branch_id, chapter, event_cursor DESC);

-- 27. 关系世界状态版本（M2.9 Relationship World State Integration）
-- Entity 管状态演化，Relationship 管关系演化，形成平行结构。
-- snapshot 存结构化 JSON（source_entity_id/target_entity_id/relation_type/strength/status/start_chapter/end_chapter），
-- 与 entity_versions 同构：UNIQUE(relationship_id, branch_id, version) + parent_version_id 版本链。
-- branch_id 为多态引用：可指向 world_branches.id（如 'main'）或 entity_branches.id（'ebr_xxx'），故不加 FK 约束。
CREATE TABLE IF NOT EXISTS relationship_versions (
    id TEXT PRIMARY KEY,
    relationship_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    version INTEGER NOT NULL,
    parent_version_id TEXT,

    -- 关系核心字段（快照）
    source_entity_id TEXT NOT NULL,
    target_entity_id TEXT NOT NULL,
    relation_type TEXT,
    relation_group TEXT,
    strength REAL,
    status TEXT,
    start_chapter INTEGER,
    end_chapter INTEGER,

    -- 溯源
    change_type TEXT,
    trigger_event_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE(relationship_id, branch_id, version),
    FOREIGN KEY (relationship_id) REFERENCES relationships(id),
    FOREIGN KEY (parent_version_id) REFERENCES relationship_versions(id),
    FOREIGN KEY (source_entity_id) REFERENCES entities_index(id),
    FOREIGN KEY (target_entity_id) REFERENCES entities_index(id),
    FOREIGN KEY (trigger_event_id) REFERENCES events(id)
);
"""

SEED_MAIN_BRANCH_SQL = """
INSERT OR IGNORE INTO world_branches (id, name, parent_branch_id, branch_type, status, description, created_at)
VALUES ('main', '正史', NULL, 'canon', 'active', '正式世界线', CURRENT_TIMESTAMP);
"""

SEED_WORLD_META_SQL = """
INSERT OR REPLACE INTO world_meta (id, novel_id, novel_name, schema_version, created_at, updated_at)
VALUES (1, :novel_id, :novel_name, '1.4', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
"""

# M2.6 迁移：为已有 entity_versions / entity_branches 表新增列
# SQLite 不支持 ALTER TABLE ADD COLUMN IF NOT EXISTS，
# 由 init_db.py 的 run_m2_6_migration() 在 try-except 中执行
M2_6_MIGRATION_SQL = """
ALTER TABLE entity_versions ADD COLUMN trigger_event_id TEXT;
ALTER TABLE entity_branches ADD COLUMN fork_event_id TEXT;
"""

# M2.8 迁移：为 events 表新增 event_sequence 列 + 新建 world_snapshots 表
# event_sequence 先 ADD COLUMN（无默认值），由 Python 端回填。
# 回填逻辑：按 (novel_id, branch_id) 分组，按 story_position 排序分配自增序号。
# world_snapshots 表已含在 SCHEMA_SQL 中（CREATE TABLE IF NOT EXISTS），
# 新 db 直接创建，老 db 迁移后自动创建。
M2_8_MIGRATION_SQL = """
ALTER TABLE events ADD COLUMN event_sequence INTEGER;
"""

# M2.8 迁移后索引：event_sequence 回填完成后建立
# 由 init_db.py 的 _run_m2_8_migration() 在回填后执行
M2_8_POST_BACKFILL_SQL = """
CREATE INDEX IF NOT EXISTS idx_events_branch_sequence ON events(branch_id, event_sequence);
CREATE INDEX IF NOT EXISTS idx_ws_cursor_lookup ON world_snapshots(novel_id, branch_id, chapter, event_cursor DESC);
"""

# M2.9 迁移：relationship_versions 表已含在 SCHEMA_SQL 中（CREATE TABLE IF NOT EXISTS）
# 新 db 直接创建，老 db 迁移后自动创建。无需 ALTER TABLE。
M2_9_MIGRATION_SQL = ""

# M2.9 迁移后索引：relationship_versions 表创建后建立
# 由 init_db.py 的 _run_m2_9_migration() 在迁移后执行
M2_9_POST_BACKFILL_SQL = """
CREATE INDEX IF NOT EXISTS idx_rversion_rel_branch ON relationship_versions(relationship_id, branch_id, version);
CREATE INDEX IF NOT EXISTS idx_rversion_parent ON relationship_versions(parent_version_id);
CREATE INDEX IF NOT EXISTS idx_rversion_trigger_event ON relationship_versions(trigger_event_id);
"""
