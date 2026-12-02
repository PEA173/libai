"""
Creation Pipeline Database Migration
Adds tables for the full creation source -> integration -> incubation -> novel pipeline.

Tables created:
- creation_drafts
- sources, source_revisions
- artifacts, artifact_revisions
- processing_runs
- source_references (named so: REFERENCES is a SQLite reserved word)
- source_sets, source_set_memberships
- conflict_checks, conflict_results, integration_decisions
- integration_snapshots
- incubation_branches, incubation_revisions, incubation_finals
- entity_alignments, canonicalizations, materialization_maps
- initialization_manifests, manifest_nodes
- novels (addition columns: creation_intent_id, novel_revision_id)
- novel_revisions, novel_changesets
- import_bases, import_decisions
- events (event log)
"""
import logging

logger = logging.getLogger(__name__)


async def migrate_creation_pipeline(db) -> None:
    """Run all creation pipeline migrations."""
    await _create_creation_drafts(db)
    await _create_sources(db)
    await _create_artifacts(db)
    await _create_processing_runs(db)
    await _create_references(db)
    await _create_source_sets(db)
    await _create_conflicts(db)
    await _create_snapshots(db)
    await _create_incubation(db)
    await _create_canonicalization(db)
    await _create_manifests(db)
    await _create_novel_revisions(db)
    await _create_import_tables(db)
    await _create_import_documents(db)
    await _create_state_snapshots(db)
    await _create_context_manifests(db)
    await _create_projections(db)
    await _create_outbox(db)
    await _create_artifact_adoptions(db)
    await _extend_import_decisions(db)
    await _extend_changesets(db)
    await _extend_processing_runs(db)
    await _create_events(db)
    await _add_novel_columns(db)
    await _extend_formal_plan_tables(db)
    await _create_immutability_triggers(db)
    await _create_indexes(db)
    logger.info("[CreationPipeline] All migration tables created successfully")


async def _create_creation_drafts(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS creation_drafts (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT DEFAULT '新作品构思',
            status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','ABANDONED','COMPLETED')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        )
    """)
    logger.info("[CreationPipeline] creation_drafts table ready")


async def _create_sources(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            source_type TEXT NOT NULL CHECK(source_type IN (
                'INSPIRATION','RANKING','DECONSTRUCT','AI_IDEA','LEGACY'
            )),
            raw_content TEXT NOT NULL DEFAULT '',
            title TEXT DEFAULT '',
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','CONFIRMED','ARCHIVED','REMOVED')),
            authorship TEXT DEFAULT 'USER_AUTHORED' CHECK(authorship IN (
                'USER_AUTHORED','AI_GENERATED','DERIVED','SYSTEM_MAPPED'
            )),
            schema_version TEXT DEFAULT 'v1',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS source_revisions (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            parent_revision_ids TEXT DEFAULT '[]',
            branch_id TEXT DEFAULT 'main',
            revision_number INTEGER NOT NULL DEFAULT 1,
            schema_version TEXT DEFAULT 'v1',
            content_hash TEXT NOT NULL,
            content_json TEXT NOT NULL DEFAULT '{}',
            authorship TEXT DEFAULT 'USER_AUTHORED',
            provenance TEXT DEFAULT '',
            input_manifest TEXT DEFAULT '',
            confirmation_status TEXT DEFAULT 'DRAFT' CHECK(confirmation_status IN (
                'DRAFT','CONFIRMED'
            )),
            confirmed_scope TEXT DEFAULT '',
            confirmed_fingerprint TEXT DEFAULT '',
            freshness TEXT DEFAULT 'UNKNOWN' CHECK(freshness IN (
                'FRESH','STALE','RECOMPUTING','UNKNOWN'
            )),
            selection_mode TEXT DEFAULT 'FOLLOW_CURRENT' CHECK(selection_mode IN (
                'NOT_SELECTED','FOLLOW_CURRENT','PINNED_HISTORICAL'
            )),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_by TEXT DEFAULT '',
            UNIQUE(source_id, revision_number),
            FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] sources + source_revisions tables ready")


async def _create_artifacts(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS artifacts (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            artifact_type TEXT NOT NULL CHECK(artifact_type IN (
                'LOGIC_RECONSTRUCTION','AI_CONCEPT','FUSION','CANDIDATE'
            )),
            source_type TEXT DEFAULT 'AI_IDEA',
            title TEXT DEFAULT '',
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','CONFIRMED','ARCHIVED')),
            authorship TEXT DEFAULT 'AI_GENERATED',
            schema_version TEXT DEFAULT 'v1',
            external_dependencies TEXT DEFAULT 'NONE',
            provenance TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS artifact_revisions (
            id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            parent_revision_ids TEXT DEFAULT '[]',
            branch_id TEXT DEFAULT 'main',
            revision_number INTEGER NOT NULL DEFAULT 1,
            schema_version TEXT DEFAULT 'v1',
            content_hash TEXT NOT NULL,
            content_json TEXT DEFAULT '{}',
            authorship TEXT DEFAULT 'AI_GENERATED',
            provenance TEXT DEFAULT '',
            input_manifest TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_by TEXT DEFAULT '',
            UNIQUE(artifact_id, revision_number),
            FOREIGN KEY (artifact_id) REFERENCES artifacts(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] artifacts + artifact_revisions tables ready")


async def _create_processing_runs(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS processing_runs (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            logical_operation_id TEXT NOT NULL,
            operation_type TEXT NOT NULL CHECK(operation_type IN (
                'IDEA_PROCESS','RANKING_ANALYSIS','BOOK_DECONSTRUCT',
                'LOGIC_RECONSTRUCT','AI_CONCEPT','FUSION','CANONICALIZATION'
            )),
            input_revision_ids TEXT DEFAULT '[]',
            input_artifact_ids TEXT DEFAULT '[]',
            reference_ids TEXT DEFAULT '[]',
            selected_scopes TEXT DEFAULT '[]',
            actual_input_manifest TEXT NOT NULL DEFAULT '{}',
            prompt_version TEXT DEFAULT '',
            schema_version TEXT DEFAULT 'v1',
            model_provider TEXT DEFAULT '',
            model_name TEXT DEFAULT '',
            sampling_params TEXT DEFAULT '{}',
            tool_configuration TEXT DEFAULT '{}',
            retrieval_result_hashes TEXT DEFAULT '[]',
            external_evidence_hashes TEXT DEFAULT '[]',
            status TEXT DEFAULT 'QUEUED' CHECK(status IN (
                'QUEUED','RUNNING','COMPLETED','FAILED_RETRYABLE','CANCELLED'
            )),
            output_revision_id TEXT,
            output_artifact_revision_id TEXT,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            errors TEXT DEFAULT '',
            attempts INTEGER DEFAULT 0,
            retry_data TEXT DEFAULT '',
            idempotency_key TEXT UNIQUE,
            fencing_token TEXT DEFAULT '',
            operation_epoch INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] processing_runs table ready")


async def _create_references(db) -> None:
    # NOTE: the table is named `source_references` because REFERENCES is a
    # SQLite reserved word and can never be used as a bare table name
    # (an unquoted CREATE TABLE references always raises a syntax error).
    await db.execute("""
        CREATE TABLE IF NOT EXISTS source_references (
            id TEXT PRIMARY KEY,
            source_id TEXT,
            artifact_id TEXT,
            revision_id TEXT NOT NULL,
            target_processing_id TEXT,
            target_revision_id TEXT,
            dependency_type TEXT NOT NULL CHECK(dependency_type IN (
                'HARD_DEPENDENCY','REFERENCE_ONLY'
            )),
            normalized_scope TEXT NOT NULL,
            scope_fingerprint TEXT NOT NULL,
            content_fingerprint TEXT NOT NULL,
            provenance_reason TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(revision_id, normalized_scope),
            FOREIGN KEY (revision_id) REFERENCES source_revisions(id) ON DELETE CASCADE
        )
    """)
    # Legacy compat: if a quoted "references" table was ever created
    # (e.g. by an older test schema), copy its rows forward once.
    try:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='references'")
        if await cursor.fetchone():
            await db.execute("""
                INSERT OR IGNORE INTO source_references
                    (id, source_id, artifact_id, revision_id, target_processing_id,
                     target_revision_id, dependency_type, normalized_scope,
                     scope_fingerprint, content_fingerprint, provenance_reason, created_at)
                SELECT id, source_id, artifact_id, revision_id, target_processing_id,
                     target_revision_id, dependency_type, normalized_scope,
                     scope_fingerprint, content_fingerprint, provenance_reason, created_at
                FROM "references"
            """)
            logger.info("[CreationPipeline] migrated legacy \"references\" rows to source_references")
    except Exception as e:
        logger.warning(f"[CreationPipeline] legacy references compat skipped: {e}")
    logger.info("[CreationPipeline] source_references table ready")


async def _create_source_sets(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS source_sets (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            generation INTEGER NOT NULL DEFAULT 1,
            name TEXT DEFAULT '默认来源集',
            status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','ARCHIVED')),
            snapshot_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS source_set_memberships (
            id TEXT PRIMARY KEY,
            source_set_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            selected_revision_id TEXT NOT NULL,
            selection_mode TEXT DEFAULT 'FOLLOW_CURRENT' CHECK(selection_mode IN (
                'FOLLOW_CURRENT','PINNED_HISTORICAL'
            )),
            active INTEGER DEFAULT 1,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            removed_at TIMESTAMP,
            scope TEXT DEFAULT '',
            confirmation_fingerprint TEXT DEFAULT '',
            FOREIGN KEY (source_set_id) REFERENCES source_sets(id) ON DELETE CASCADE,
            FOREIGN KEY (selected_revision_id) REFERENCES source_revisions(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] source_sets + memberships ready")


async def _create_conflicts(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS conflict_checks (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            snapshot_id TEXT,
            check_type TEXT DEFAULT 'FULL',
            status TEXT DEFAULT 'RUNNING' CHECK(status IN (
                'RUNNING','COMPLETED','CANCELLED'
            )),
            input_fingerprint TEXT NOT NULL,
            result_summary TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS conflict_results (
            id TEXT PRIMARY KEY,
            conflict_check_id TEXT NOT NULL,
            conflict_type TEXT NOT NULL,
            severity TEXT NOT NULL CHECK(severity IN ('BLOCKING','ADVISORY')),
            description TEXT NOT NULL,
            affected_scope TEXT DEFAULT '',
            source_a_revision_id TEXT,
            source_b_revision_id TEXT,
            status TEXT DEFAULT 'UNRESOLVED' CHECK(status IN (
                'UNRESOLVED','RESOLVED','IGNORED','OVERRIDDEN'
            )),
            resolution TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            FOREIGN KEY (conflict_check_id) REFERENCES conflict_checks(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS integration_decisions (
            id TEXT PRIMARY KEY,
            conflict_id TEXT NOT NULL,
            conflict_check_id TEXT NOT NULL,
            snapshot_build_fingerprint TEXT NOT NULL,
            selected_outcome TEXT NOT NULL,
            affected_scope TEXT DEFAULT '',
            user_action TEXT NOT NULL,
            source_revision_refs TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (conflict_id) REFERENCES conflict_results(id) ON DELETE CASCADE,
            FOREIGN KEY (conflict_check_id) REFERENCES conflict_checks(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] conflicts + decisions tables ready")


async def _create_snapshots(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS integration_snapshots (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            source_set_generation INTEGER NOT NULL,
            source_set_id TEXT NOT NULL,
            build_set_fingerprint TEXT NOT NULL,
            revision_set TEXT NOT NULL DEFAULT '[]',
            dependency_closure TEXT NOT NULL DEFAULT '{}',
            hard_dependencies TEXT DEFAULT '[]',
            reference_only_deps TEXT DEFAULT '[]',
            scopes TEXT DEFAULT '[]',
            fingerprints TEXT DEFAULT '{}',
            integration_decisions TEXT DEFAULT '[]',
            final_result_json TEXT NOT NULL DEFAULT '{}',
            final_content_hash TEXT NOT NULL,
            schema_version TEXT DEFAULT 'v1',
            status TEXT DEFAULT 'CURRENT' CHECK(status IN (
                'CURRENT','OUTDATED','ARCHIVED'
            )),
            content TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE,
            FOREIGN KEY (source_set_id) REFERENCES source_sets(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] integration_snapshots table ready")


async def _create_incubation(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS incubation_branches (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            input_snapshot_hash TEXT NOT NULL,
            name TEXT DEFAULT '孵化分支',
            status TEXT DEFAULT 'ACTIVE' CHECK(status IN (
                'ACTIVE','COMPLETED','ABANDONED'
            )),
            upstream_outdated INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE,
            FOREIGN KEY (snapshot_id) REFERENCES integration_snapshots(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS incubation_revisions (
            id TEXT PRIMARY KEY,
            branch_id TEXT NOT NULL,
            parent_revision_ids TEXT DEFAULT '[]',
            branch_tag TEXT DEFAULT '',
            revision_number INTEGER NOT NULL DEFAULT 1,
            schema_version TEXT DEFAULT 'v1',
            content_hash TEXT NOT NULL,
            content_json TEXT NOT NULL DEFAULT '{}',
            authorship TEXT DEFAULT 'USER_AUTHORED' CHECK(authorship IN (
                'USER_AUTHORED','AI_GENERATED','DERIVED'
            )),
            provenance TEXT DEFAULT '',
            input_manifest TEXT DEFAULT '',
            decision_remove_ids TEXT DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_by TEXT DEFAULT '',
            UNIQUE(branch_id, revision_number),
            FOREIGN KEY (branch_id) REFERENCES incubation_branches(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS incubation_finals (
            id TEXT PRIMARY KEY,
            branch_id TEXT NOT NULL,
            revision_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            input_snapshot_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            content_json TEXT NOT NULL DEFAULT '{}',
            materialization_map TEXT NOT NULL DEFAULT '{}',
            canonicalization_result TEXT DEFAULT '{}',
            authorship TEXT DEFAULT 'USER_AUTHORED',
            finalized_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expected_revision TEXT,
            expected_current_version INTEGER,
            UNIQUE(branch_id),
            FOREIGN KEY (branch_id) REFERENCES incubation_branches(id) ON DELETE CASCADE,
            FOREIGN KEY (revision_id) REFERENCES incubation_revisions(id) ON DELETE CASCADE,
            FOREIGN KEY (snapshot_id) REFERENCES integration_snapshots(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] incubation tables ready")


async def _create_canonicalization(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS entity_alignments (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            source_entity_ids TEXT NOT NULL DEFAULT '[]',
            canonical_entity_id TEXT,
            alignment_status TEXT DEFAULT 'SUGGESTED' CHECK(alignment_status IN (
                'SUGGESTED','CONFIRMED','REJECTED'
            )),
            alignment_type TEXT DEFAULT 'MATCHED' CHECK(alignment_type IN (
                'MATCHED','ALIAS','MERGED','SPLIT','SEPARATE','AMBIGUOUS','NEW','DEPRECATED'
            )),
            decision TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            finalized_at TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS materialization_maps (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            incubation_node_id TEXT NOT NULL,
            incubation_entity_type TEXT NOT NULL,
            novel_entity_id TEXT DEFAULT '',
            mapping_status TEXT DEFAULT 'PENDING' CHECK(mapping_status IN (
                'PENDING','CREATED','REMAPPED','MERGED','SPLIT','DEPRECATED','DELETED'
            )),
            mapping_details TEXT DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] canonicalization tables ready")


async def _create_manifests(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS initialization_manifests (
            id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL,
            creation_intent_id TEXT UNIQUE,
            novel_id TEXT,
            manifest_version TEXT DEFAULT 'v1',
            content_hash TEXT NOT NULL,
            manifest_json TEXT NOT NULL DEFAULT '{}',
            status TEXT DEFAULT 'PENDING' CHECK(status IN (
                'PENDING','INITIALIZING','FAILED_RETRYABLE','READY'
            )),
            error_log TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS manifest_nodes (
            id TEXT PRIMARY KEY,
            manifest_id TEXT NOT NULL,
            object_type TEXT NOT NULL,
            object_key TEXT NOT NULL,
            object_id TEXT DEFAULT '',
            status TEXT DEFAULT 'PENDING' CHECK(status IN (
                'PENDING','RUNNING','COMPLETED','FAILED'
            )),
            dependency_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            error TEXT DEFAULT '',
            UNIQUE(manifest_id, object_type, object_key),
            FOREIGN KEY (manifest_id) REFERENCES initialization_manifests(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] manifest tables ready")


async def _create_novel_revisions(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS novel_revisions (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            revision_number INTEGER NOT NULL DEFAULT 1,
            change_set_id TEXT,
            content_hash TEXT NOT NULL,
            manifest_id TEXT,
            type TEXT DEFAULT 'CREATION' CHECK(type IN (
                'CREATION','IMPORT','EDIT','REVISION'
            )),
            summary TEXT DEFAULT '',
            state_fingerprint TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_by TEXT DEFAULT '',
            UNIQUE(novel_id, revision_number),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS novel_changesets (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            change_set_hash TEXT NOT NULL,
            before_fingerprints TEXT DEFAULT '{}',
            after_fingerprints TEXT DEFAULT '{}',
            affected_entities TEXT DEFAULT '[]',
            origin_operation TEXT NOT NULL,
            user_decision TEXT DEFAULT '',
            idempotency_key TEXT UNIQUE,
            status TEXT DEFAULT 'PENDING' CHECK(status IN ('PENDING','COMMITTED','ROLLED_BACK')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            committed_at TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] novel_revisions + changesets tables ready")


async def _create_import_tables(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS import_bases (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            baseline_version INTEGER NOT NULL DEFAULT 1,
            baseline_fingerprint TEXT NOT NULL,
            current_fingerprint TEXT NOT NULL,
            scope TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, baseline_version),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)

    await db.execute("""
        CREATE TABLE IF NOT EXISTS import_decisions (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            baseline_fingerprint TEXT NOT NULL,
            current_fingerprint TEXT NOT NULL,
            incoming_fingerprint TEXT NOT NULL,
            scope TEXT NOT NULL,
            object_identity TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('ACCEPT','REJECT','CONFLICT')),
            decision_reason TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] import tables ready")


async def _create_import_documents(db) -> None:
    """Import深水区工作态：scoped 文档当前行 + 不可变历史版本行。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS import_documents (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '',
            identity TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '{}',
            version INTEGER NOT NULL DEFAULT 1,
            origin TEXT NOT NULL DEFAULT 'IMPORTED' CHECK(origin IN (
                'USER_CREATED','IMPORTED','DERIVED','SYSTEM_CREATED'
            )),
            tombstone INTEGER NOT NULL DEFAULT 0,
            content_hash TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, scope, identity),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS import_document_versions (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '',
            identity TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '{}',
            origin_revision_number INTEGER NOT NULL DEFAULT 0,
            operation TEXT NOT NULL DEFAULT '' CHECK(operation IN (
                '', 'CREATE', 'APPLY', 'UNDO', 'USER_EDIT'
            )),
            content_hash TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] import documents ready")


async def _create_state_snapshots(db) -> None:
    """§82 Novel State Snapshot 不可变行。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS novel_state_snapshots (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            revision_number INTEGER NOT NULL DEFAULT 0,
            entity_revision_set TEXT NOT NULL DEFAULT '{}',
            state_fingerprint TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, revision_number),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] novel state snapshots ready")


async def _create_context_manifests(db) -> None:
    """§83 Context Manifest 不可变行 + 块级CAS状态行。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS context_manifests (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            novel_state_snapshot_id TEXT NOT NULL DEFAULT '',
            state_fingerprint TEXT NOT NULL DEFAULT '',
            prompt TEXT NOT NULL DEFAULT '',
            system_context TEXT NOT NULL DEFAULT '',
            retrieval_scope TEXT NOT NULL DEFAULT '[]',
            retriever_results_hashes TEXT NOT NULL DEFAULT '[]',
            tool_calls TEXT NOT NULL DEFAULT '[]',
            tool_returns TEXT NOT NULL DEFAULT '[]',
            context_order TEXT NOT NULL DEFAULT '[]',
            content_fingerprints TEXT NOT NULL DEFAULT '{}',
            blocks TEXT NOT NULL DEFAULT '[]',
            context_fingerprint TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS context_block_states (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            block_id TEXT NOT NULL DEFAULT '',
            block_type TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            content_hash TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '',
            manifest_id TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL DEFAULT 'USER_CREATED',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, block_id),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] context manifests ready")


async def _create_projections(db) -> None:
    """§115 Projection 版本保护：epoch 只增，旧版本写入拒绝。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS projection_versions (
            projection_key TEXT NOT NULL,
            novel_id TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            content_hash TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'CURRENT' CHECK(status IN (
                'CURRENT','REBUILD_PENDING'
            )),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (projection_key, novel_id),
            FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
        )
    """)
    logger.info("[CreationPipeline] projection versions ready")


async def _create_outbox(db) -> None:
    """可靠 Outbox：落库与投递分离，幂等消费 + 租约防重复Worker。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS outbox (
            id TEXT PRIMARY KEY,
            idempotency_key TEXT NOT NULL UNIQUE,
            aggregate TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN (
                'PENDING','DONE','FAILED'
            )),
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_token TEXT NOT NULL DEFAULT '',
            lease_expires TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    logger.info("[CreationPipeline] outbox ready")


async def _create_artifact_adoptions(db) -> None:
    """§19 Artifact→Source 采用记录：同 revision 只采用一次，可重放查询。"""
    await db.execute("""
        CREATE TABLE IF NOT EXISTS artifact_adoptions (
            id TEXT PRIMARY KEY,
            artifact_id TEXT NOT NULL,
            artifact_revision_id TEXT NOT NULL UNIQUE,
            source_id TEXT NOT NULL,
            source_revision_id TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL DEFAULT '',
            adopted_by TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(idempotency_key)
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS legacy_adoptions (
            id TEXT PRIMARY KEY,
            legacy_kind TEXT NOT NULL,
            legacy_ref TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '',
            source_id TEXT NOT NULL,
            revision_id TEXT NOT NULL,
            content_hash TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(legacy_kind, legacy_ref, scope)
        )
    """)
    logger.info("[CreationPipeline] artifact adoptions ready")


async def _table_cols(db, table: str) -> set:
    try:
        cur = await db.execute(f"PRAGMA table_info([{table}])")
        return {row[1] for row in await cur.fetchall()}
    except Exception:
        return set()


async def _extend_import_decisions(db) -> None:
    """decision↔ChangeSet绑定列（幂等 ALTER）。"""
    if "import_decisions" not in {
        r[0] for r in await (await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
    }:
        return
    cols = await _table_cols(db, "import_decisions")
    if "changeset_id" not in cols:
        await db.execute("ALTER TABLE [import_decisions] ADD COLUMN changeset_id TEXT NOT NULL DEFAULT ''")
        logger.info("[CreationPipeline] import_decisions.changeset_id added")


async def _extend_changesets(db) -> None:
    if "novel_changesets" not in {
        r[0] for r in await (await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
    }:
        return
    cols = await _table_cols(db, "novel_changesets")
    if "decision_ids" not in cols:
        await db.execute("ALTER TABLE [novel_changesets] ADD COLUMN decision_ids TEXT NOT NULL DEFAULT '[]'")
        logger.info("[CreationPipeline] novel_changesets.decision_ids added")


async def _extend_processing_runs(db) -> None:
    if "processing_runs" not in {
        r[0] for r in await (await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
    }:
        return
    cols = await _table_cols(db, "processing_runs")
    for col, defn in [
        ("lease_holder", "TEXT NOT NULL DEFAULT ''"),
        ("lease_expires", "TEXT NOT NULL DEFAULT ''"),
    ]:
        if col not in cols:
            try:
                await db.execute(f"ALTER TABLE [processing_runs] ADD COLUMN {col} {defn}")
                logger.info(f"[CreationPipeline] processing_runs.{col} added")
            except Exception as e:
                if "duplicate column" in str(e).lower():
                    logger.info(f"[CreationPipeline] processing_runs.{col} already exists, skipping")
                else:
                    raise


async def _create_events(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            aggregate_id TEXT NOT NULL,
            aggregate_type TEXT NOT NULL,
            aggregate_version INTEGER NOT NULL DEFAULT 0,
            sequence INTEGER NOT NULL DEFAULT 0,
            idempotency_key TEXT UNIQUE,
            action TEXT NOT NULL,
            before_state TEXT DEFAULT '{}',
            after_state TEXT DEFAULT '{}',
            actor TEXT DEFAULT '',
            metadata TEXT DEFAULT '{}',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(aggregate_id, sequence)
        )
    """)
    logger.info("[CreationPipeline] events table ready")


async def _add_novel_columns(db) -> None:
    """Add creation pipeline columns to existing novels table."""
    cursor = await db.execute("PRAGMA table_info(novels)")
    columns = {row[1] for row in await cursor.fetchall()}

    additions = [
        ("creation_intent_id", "TEXT DEFAULT ''"),
        ("creation_draft_id", "TEXT DEFAULT ''"),
        ("current_revision_id", "TEXT DEFAULT ''"),
        ("initialization_manifest_id", "TEXT DEFAULT ''"),
        ("novel_state_hash", "TEXT DEFAULT ''"),
        ("readiness_status", (
            "TEXT DEFAULT 'DRAFT' CHECK(readiness_status IN ("
            "'DRAFT','INITIALIZING','FAILED_RETRYABLE','READY'))"
        )),
    ]
    for col, defn in additions:
        if col not in columns:
            try:
                await db.execute(f"ALTER TABLE novels ADD COLUMN {col} {defn}")
                logger.info(f"[CreationPipeline] Added column novels.{col}")
            except Exception as e:
                logger.warning(f"[CreationPipeline] Column novels.{col} addition failed (may exist): {e}")


async def _extend_formal_plan_tables(db) -> None:
    """Extend existing pf_volume_plans / pf_chapter_plans with formal columns.

    Reuses the existing outline/plan system (no parallel outline):
    - outlines: formal outline nodes (chapter_range='formal:<key>')
    - chapters: stable chapter identity (id='{novel_id}_ch{N}')
    - pf_volume_plans / pf_chapter_plans: formal plans + dependency baseline
    Idempotent: checks PRAGMA table_info before ALTER.
    """
    async def _cols(table: str) -> set:
        try:
            cursor = await db.execute(f"PRAGMA table_info([{table}])")
            return {row[1] for row in await cursor.fetchall()}
        except Exception:
            return set()

    async def _table_exists(table: str) -> bool:
        try:
            cursor = await db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
            return await cursor.fetchone() is not None
        except Exception:
            return False

    if await _table_exists("pf_volume_plans"):
        existing = await _cols("pf_volume_plans")
        for col, defn in [
            ("title", "TEXT DEFAULT ''"),
            ("content_hash", "TEXT DEFAULT ''"),
            ("status", "TEXT DEFAULT 'CURRENT'"),
            ("source_final_id", "TEXT DEFAULT ''"),
            ("created_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
            ("updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
        ]:
            if col not in existing:
                try:
                    await db.execute(f"ALTER TABLE [pf_volume_plans] ADD COLUMN {col} {defn}")
                    logger.info(f"[CreationPipeline] Added column pf_volume_plans.{col}")
                except Exception as e:
                    logger.warning(f"[CreationPipeline] pf_volume_plans.{col} skipped: {e}")

    if await _table_exists("pf_chapter_plans"):
        existing = await _cols("pf_chapter_plans")
        for col, defn in [
            ("title", "TEXT DEFAULT ''"),
            ("goal", "TEXT DEFAULT ''"),
            ("core_event", "TEXT DEFAULT ''"),
            ("core_conflict", "TEXT DEFAULT ''"),
            ("cast", "TEXT DEFAULT '[]'"),
            ("reveals", "TEXT DEFAULT ''"),
            ("emotion_hook", "TEXT DEFAULT ''"),
            ("ending_hook", "TEXT DEFAULT ''"),
            ("next_link", "TEXT DEFAULT ''"),
            ("chapter_id", "TEXT DEFAULT ''"),
            ("content_hash", "TEXT DEFAULT ''"),
            ("status", "TEXT DEFAULT 'CURRENT'"),
            ("outline_fingerprint", "TEXT DEFAULT ''"),
            ("character_fingerprint", "TEXT DEFAULT ''"),
            ("world_fingerprint", "TEXT DEFAULT ''"),
            ("relationship_fingerprint", "TEXT DEFAULT ''"),
            ("item_fingerprint", "TEXT DEFAULT ''"),
            ("source_final_id", "TEXT DEFAULT ''"),
            ("created_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
            ("updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
        ]:
            if col not in existing:
                try:
                    await db.execute(f"ALTER TABLE [pf_chapter_plans] ADD COLUMN {col} {defn}")
                    logger.info(f"[CreationPipeline] Added column pf_chapter_plans.{col}")
                except Exception as e:
                    logger.warning(f"[CreationPipeline] pf_chapter_plans.{col} skipped: {e}")
        try:
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_pf_chapter_plans_novel_ch "
                "ON pf_chapter_plans(novel_id, chapter_no)")
        except Exception as e:
            logger.warning(f"[CreationPipeline] uq pf_chapter_plans skipped: {e}")


async def _create_immutability_triggers(db) -> None:
    """Database-level immutability guard (defense in depth).

    Service layer is the primary guard; these triggers make direct-SQL
    violations fail loudly instead of silently corrupting history:
    - source_revisions: content columns immutable; confirmation/freshness/
      selection dimensions remain mutable (independent axes by design).
    - artifact_revisions / incubation_revisions: fully immutable.
    - integration_snapshots: content immutable; status CURRENT/OUTDATED/ARCHIVED mutable.
    - incubation_finals / novel_revisions / integration_decisions / events:
      fully immutable (no UPDATE, no DELETE).
    All CREATE TRIGGER IF NOT EXISTS => idempotent and re-runnable.
    """
    triggers = [
        # source_revisions: block content mutation, allow confirmation/freshness/selection
        ("""CREATE TRIGGER IF NOT EXISTS trg_src_rev_no_content_update
            BEFORE UPDATE ON source_revisions
            WHEN OLD.content_hash IS NOT NEW.content_hash
              OR OLD.content_json IS NOT NEW.content_json
              OR OLD.revision_number IS NOT NEW.revision_number
              OR OLD.source_id IS NOT NEW.source_id
              OR OLD.branch_id IS NOT NEW.branch_id
            BEGIN SELECT RAISE(ABORT, 'source_revisions content is immutable'); END""",
         "[CreationPipeline] trigger trg_src_rev_no_content_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_src_rev_no_delete
            BEFORE DELETE ON source_revisions
            BEGIN SELECT RAISE(ABORT, 'source_revisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_src_rev_no_delete ready"),
        # artifact_revisions: fully immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_art_rev_no_update
            BEFORE UPDATE ON artifact_revisions
            BEGIN SELECT RAISE(ABORT, 'artifact_revisions is immutable'); END""",
         "[CreationPipeline] trigger trg_art_rev_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_art_rev_no_delete
            BEFORE DELETE ON artifact_revisions
            BEGIN SELECT RAISE(ABORT, 'artifact_revisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_art_rev_no_delete ready"),
        # incubation_revisions: fully immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_inc_rev_no_update
            BEFORE UPDATE ON incubation_revisions
            BEGIN SELECT RAISE(ABORT, 'incubation_revisions is immutable'); END""",
         "[CreationPipeline] trigger trg_inc_rev_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_inc_rev_no_delete
            BEFORE DELETE ON incubation_revisions
            BEGIN SELECT RAISE(ABORT, 'incubation_revisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_inc_rev_no_delete ready"),
        # integration_snapshots: content immutable, status mutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_snap_no_content_update
            BEFORE UPDATE ON integration_snapshots
            WHEN OLD.final_content_hash IS NOT NEW.final_content_hash
              OR OLD.final_result_json IS NOT NEW.final_result_json
              OR OLD.revision_set IS NOT NEW.revision_set
              OR OLD.source_set_generation IS NOT NEW.source_set_generation
              OR OLD.source_set_id IS NOT NEW.source_set_id
              OR OLD.build_set_fingerprint IS NOT NEW.build_set_fingerprint
            BEGIN SELECT RAISE(ABORT, 'integration_snapshots content is immutable'); END""",
         "[CreationPipeline] trigger trg_snap_no_content_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_snap_no_delete
            BEFORE DELETE ON integration_snapshots
            BEGIN SELECT RAISE(ABORT, 'integration_snapshots cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_snap_no_delete ready"),
        # incubation_finals: fully immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_inc_final_no_update
            BEFORE UPDATE ON incubation_finals
            BEGIN SELECT RAISE(ABORT, 'incubation_finals is immutable'); END""",
         "[CreationPipeline] trigger trg_inc_final_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_inc_final_no_delete
            BEFORE DELETE ON incubation_finals
            BEGIN SELECT RAISE(ABORT, 'incubation_finals cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_inc_final_no_delete ready"),
        # novel_revisions: fully immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_novel_rev_no_update
            BEFORE UPDATE ON novel_revisions
            BEGIN SELECT RAISE(ABORT, 'novel_revisions is immutable'); END""",
         "[CreationPipeline] trigger trg_novel_rev_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_novel_rev_no_delete
            BEFORE DELETE ON novel_revisions
            BEGIN SELECT RAISE(ABORT, 'novel_revisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_novel_rev_no_delete ready"),
        # integration_decisions: fully immutable (new decision instead of edit)
        ("""CREATE TRIGGER IF NOT EXISTS trg_integ_dec_no_update
            BEFORE UPDATE ON integration_decisions
            BEGIN SELECT RAISE(ABORT, 'integration_decisions is immutable'); END""",
         "[CreationPipeline] trigger trg_integ_dec_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_integ_dec_no_delete
            BEFORE DELETE ON integration_decisions
            BEGIN SELECT RAISE(ABORT, 'integration_decisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_integ_dec_no_delete ready"),
        # events: fully immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_events_no_update
            BEFORE UPDATE ON events
            BEGIN SELECT RAISE(ABORT, 'events is immutable'); END""",
         "[CreationPipeline] trigger trg_events_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_events_no_delete
            BEFORE DELETE ON events
            BEGIN SELECT RAISE(ABORT, 'events cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_events_no_delete ready"),
        # import_decisions: ledger immutable (§46/§99: 修改只能生成新Decision)
        ("""CREATE TRIGGER IF NOT EXISTS trg_import_dec_no_update
            BEFORE UPDATE ON import_decisions
            BEGIN SELECT RAISE(ABORT, 'import_decisions is immutable'); END""",
         "[CreationPipeline] trigger trg_import_dec_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_import_dec_no_delete
            BEFORE DELETE ON import_decisions
            BEGIN SELECT RAISE(ABORT, 'import_decisions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_import_dec_no_delete ready"),
        # import_document_versions: immutable history
        ("""CREATE TRIGGER IF NOT EXISTS trg_docver_no_update
            BEFORE UPDATE ON import_document_versions
            BEGIN SELECT RAISE(ABORT, 'import_document_versions is immutable'); END""",
         "[CreationPipeline] trigger trg_docver_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_docver_no_delete
            BEFORE DELETE ON import_document_versions
            BEGIN SELECT RAISE(ABORT, 'import_document_versions cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_docver_no_delete ready"),
        # novel_state_snapshots: immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_nss_no_update
            BEFORE UPDATE ON novel_state_snapshots
            BEGIN SELECT RAISE(ABORT, 'novel_state_snapshots is immutable'); END""",
         "[CreationPipeline] trigger trg_nss_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_nss_no_delete
            BEFORE DELETE ON novel_state_snapshots
            BEGIN SELECT RAISE(ABORT, 'novel_state_snapshots cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_nss_no_delete ready"),
        # context_manifests: immutable
        ("""CREATE TRIGGER IF NOT EXISTS trg_ctxm_no_update
            BEFORE UPDATE ON context_manifests
            BEGIN SELECT RAISE(ABORT, 'context_manifests is immutable'); END""",
         "[CreationPipeline] trigger trg_ctxm_no_update ready"),
        ("""CREATE TRIGGER IF NOT EXISTS trg_ctxm_no_delete
            BEFORE DELETE ON context_manifests
            BEGIN SELECT RAISE(ABORT, 'context_manifests cannot be deleted'); END""",
         "[CreationPipeline] trigger trg_ctxm_no_delete ready"),
    ]
    for sql, msg in triggers:
        try:
            await db.execute(sql)
            logger.info(msg)
        except Exception as e:
            logger.warning(f"[CreationPipeline] trigger skipped: {e}")


async def _create_indexes(db) -> None:
    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_sources_draft ON sources(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_source_revisions_source ON source_revisions(source_id)",
        "CREATE INDEX IF NOT EXISTS idx_source_revisions_freshness ON source_revisions(freshness)",
        "CREATE INDEX IF NOT EXISTS idx_artifacts_draft ON artifacts(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_processing_runs_draft ON processing_runs(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_source_references_revision ON source_references(revision_id)",
        "CREATE INDEX IF NOT EXISTS idx_source_sets_draft ON source_sets(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_source_set_memberships_set ON source_set_memberships(source_set_id)",
        "CREATE INDEX IF NOT EXISTS idx_snapshots_draft ON integration_snapshots(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_incubation_branches_draft ON incubation_branches(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_incubation_finals_branch ON incubation_finals(branch_id)",
        "CREATE INDEX IF NOT EXISTS idx_manifests_draft ON initialization_manifests(draft_id)",
        "CREATE INDEX IF NOT EXISTS idx_novel_revisions_novel ON novel_revisions(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_events_aggregate ON events(aggregate_id, aggregate_type)",
        "CREATE INDEX IF NOT EXISTS idx_import_bases_novel ON import_bases(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_import_decisions_novel ON import_decisions(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_import_docs_novel ON import_documents(novel_id, scope)",
        "CREATE INDEX IF NOT EXISTS idx_import_docver_novel ON import_document_versions(novel_id, scope, identity)",
        "CREATE INDEX IF NOT EXISTS idx_nss_novel ON novel_state_snapshots(novel_id)",
        # context_manifests 的正式结构以 task_id 为关联键，没有 novel_id；此前索引列写错，
        # 每次启动都会报 `no such column: novel_id` 并跳过该索引。
        "CREATE INDEX IF NOT EXISTS idx_ctxm_task ON context_manifests(task_id)",
        "CREATE INDEX IF NOT EXISTS idx_ctxblk_novel ON context_block_states(novel_id, block_id)",
        "CREATE INDEX IF NOT EXISTS idx_projection_novel ON projection_versions(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status)",
        "CREATE INDEX IF NOT EXISTS idx_artifact_adoptions_key ON artifact_adoptions(idempotency_key)",
    ]
    for idx_sql in indexes:
        try:
            await db.execute(idx_sql)
        except Exception as e:
            logger.warning(f"[CreationPipeline] Index creation skipped: {e}")
    logger.info("[CreationPipeline] Indexes created")
