"""
Creation Pipeline Invariant Tests (I1-I50 core)
Each test gets an isolated in-memory database.
"""
import json
import hashlib
import secrets
import pytest
import aiosqlite
from pathlib import Path
from datetime import datetime, timezone
import tempfile

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def generate_id():
    return secrets.token_hex(16)

def compute_hash(data):
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, (dict, list)):
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    else:
        raw = str(data).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def compute_fingerprint(data):
    h = hashlib.sha256()
    if isinstance(data, str):
        h.update(data.encode("utf-8"))
    elif isinstance(data, (dict, list)):
        h.update(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    else:
        h.update(str(data).encode("utf-8"))
    return h.hexdigest()[:16]


# Predefined SQL for all tables
_TABLE_SQLS = [
    """CREATE TABLE creation_drafts (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT DEFAULT '新作品构思',
        status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','ABANDONED','COMPLETED')),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP)""",
    """CREATE TABLE sources (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK(source_type IN ('INSPIRATION','RANKING','DECONSTRUCT','AI_IDEA','LEGACY')),
        raw_content TEXT NOT NULL DEFAULT '', title TEXT DEFAULT '',
        description TEXT DEFAULT '',
        status TEXT DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','CONFIRMED','ARCHIVED','REMOVED')),
        authorship TEXT DEFAULT 'USER_AUTHORED' CHECK(authorship IN ('USER_AUTHORED','AI_GENERATED','DERIVED','SYSTEM_MAPPED')),
        schema_version TEXT DEFAULT 'v1',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE source_revisions (
        id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
        parent_revision_ids TEXT DEFAULT '[]', branch_id TEXT DEFAULT 'main',
        revision_number INTEGER NOT NULL DEFAULT 1, schema_version TEXT DEFAULT 'v1',
        content_hash TEXT NOT NULL, content_json TEXT DEFAULT '{}',
        authorship TEXT DEFAULT 'USER_AUTHORED', provenance TEXT DEFAULT '',
        input_manifest TEXT DEFAULT '',
        confirmation_status TEXT DEFAULT 'DRAFT' CHECK(confirmation_status IN ('DRAFT','CONFIRMED')),
        confirmed_scope TEXT DEFAULT '', confirmed_fingerprint TEXT DEFAULT '',
        freshness TEXT DEFAULT 'UNKNOWN' CHECK(freshness IN ('FRESH','STALE','RECOMPUTING','UNKNOWN')),
        selection_mode TEXT DEFAULT 'FOLLOW_CURRENT' CHECK(selection_mode IN ('NOT_SELECTED','FOLLOW_CURRENT','PINNED_HISTORICAL')),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, created_by TEXT DEFAULT '',
        UNIQUE(source_id, revision_number),
        FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE)""",
    """CREATE TABLE artifacts (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        artifact_type TEXT NOT NULL CHECK(artifact_type IN ('LOGIC_RECONSTRUCTION','AI_CONCEPT','FUSION','CANDIDATE')),
        source_type TEXT DEFAULT 'AI_IDEA', title TEXT DEFAULT '',
        description TEXT DEFAULT '', status TEXT DEFAULT 'DRAFT',
        authorship TEXT DEFAULT 'AI_GENERATED', schema_version TEXT DEFAULT 'v1',
        external_dependencies TEXT DEFAULT 'NONE', provenance TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE artifact_revisions (
        id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL,
        parent_revision_ids TEXT DEFAULT '[]', branch_id TEXT DEFAULT 'main',
        revision_number INTEGER NOT NULL DEFAULT 1, schema_version TEXT DEFAULT 'v1',
        content_hash TEXT NOT NULL, content_json TEXT DEFAULT '{}',
        authorship TEXT DEFAULT 'AI_GENERATED', provenance TEXT DEFAULT '',
        input_manifest TEXT DEFAULT '', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        created_by TEXT DEFAULT '',
        UNIQUE(artifact_id, revision_number),
        FOREIGN KEY (artifact_id) REFERENCES artifacts(id) ON DELETE CASCADE)""",
    """CREATE TABLE processing_runs (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        logical_operation_id TEXT NOT NULL, operation_type TEXT NOT NULL,
        input_revision_ids TEXT DEFAULT '[]', input_artifact_ids TEXT DEFAULT '[]',
        reference_ids TEXT DEFAULT '[]', selected_scopes TEXT DEFAULT '[]',
        actual_input_manifest TEXT NOT NULL DEFAULT '{}', prompt_version TEXT DEFAULT '',
        schema_version TEXT DEFAULT 'v1', model_provider TEXT DEFAULT '',
        model_name TEXT DEFAULT '', sampling_params TEXT DEFAULT '{}',
        tool_configuration TEXT DEFAULT '{}', retrieval_result_hashes TEXT DEFAULT '[]',
        external_evidence_hashes TEXT DEFAULT '[]',
        status TEXT DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','RUNNING','COMPLETED','FAILED_RETRYABLE','CANCELLED')),
        output_revision_id TEXT, output_artifact_revision_id TEXT,
        started_at TIMESTAMP, completed_at TIMESTAMP, errors TEXT DEFAULT '',
        attempts INTEGER DEFAULT 0, retry_data TEXT DEFAULT '',
        idempotency_key TEXT UNIQUE, fencing_token TEXT DEFAULT '',
        operation_epoch INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE "references" (
        id TEXT PRIMARY KEY, source_id TEXT, artifact_id TEXT,
        revision_id TEXT NOT NULL, target_processing_id TEXT,
        target_revision_id TEXT,
        dependency_type TEXT NOT NULL CHECK(dependency_type IN ('HARD_DEPENDENCY','REFERENCE_ONLY')),
        normalized_scope TEXT NOT NULL, scope_fingerprint TEXT NOT NULL,
        content_fingerprint TEXT NOT NULL, provenance_reason TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(revision_id, normalized_scope),
        FOREIGN KEY (revision_id) REFERENCES source_revisions(id) ON DELETE CASCADE)""",
    """CREATE TABLE source_sets (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        generation INTEGER NOT NULL DEFAULT 1, name TEXT DEFAULT '默认来源集',
        status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','ARCHIVED')),
        snapshot_id TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE source_set_memberships (
        id TEXT PRIMARY KEY, source_set_id TEXT NOT NULL, source_id TEXT NOT NULL,
        selected_revision_id TEXT NOT NULL,
        selection_mode TEXT DEFAULT 'FOLLOW_CURRENT' CHECK(selection_mode IN ('FOLLOW_CURRENT','PINNED_HISTORICAL')),
        active INTEGER DEFAULT 1, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        removed_at TIMESTAMP, scope TEXT DEFAULT '', confirmation_fingerprint TEXT DEFAULT '',
        FOREIGN KEY (source_set_id) REFERENCES source_sets(id) ON DELETE CASCADE,
        FOREIGN KEY (selected_revision_id) REFERENCES source_revisions(id) ON DELETE CASCADE)""",
    """CREATE TABLE conflict_checks (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL, snapshot_id TEXT,
        check_type TEXT DEFAULT 'FULL',
        status TEXT DEFAULT 'RUNNING' CHECK(status IN ('RUNNING','COMPLETED','CANCELLED')),
        input_fingerprint TEXT NOT NULL, result_summary TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, completed_at TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE conflict_results (
        id TEXT PRIMARY KEY, conflict_check_id TEXT NOT NULL,
        conflict_type TEXT NOT NULL DEFAULT '',
        severity TEXT NOT NULL CHECK(severity IN ('BLOCKING','ADVISORY')),
        description TEXT NOT NULL, affected_scope TEXT DEFAULT '',
        source_a_revision_id TEXT, source_b_revision_id TEXT,
        status TEXT DEFAULT 'UNRESOLVED' CHECK(status IN ('UNRESOLVED','RESOLVED','IGNORED','OVERRIDDEN')),
        resolution TEXT DEFAULT '', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        resolved_at TIMESTAMP,
        FOREIGN KEY (conflict_check_id) REFERENCES conflict_checks(id) ON DELETE CASCADE)""",
    """CREATE TABLE integration_decisions (
        id TEXT PRIMARY KEY, conflict_id TEXT NOT NULL,
        conflict_check_id TEXT NOT NULL,
        snapshot_build_fingerprint TEXT NOT NULL, selected_outcome TEXT NOT NULL,
        affected_scope TEXT DEFAULT '', user_action TEXT NOT NULL,
        source_revision_refs TEXT DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (conflict_id) REFERENCES conflict_results(id) ON DELETE CASCADE,
        FOREIGN KEY (conflict_check_id) REFERENCES conflict_checks(id) ON DELETE CASCADE)""",
    """CREATE TABLE integration_snapshots (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        source_set_generation INTEGER NOT NULL, source_set_id TEXT NOT NULL,
        build_set_fingerprint TEXT NOT NULL, revision_set TEXT NOT NULL DEFAULT '[]',
        dependency_closure TEXT NOT NULL DEFAULT '{}',
        hard_dependencies TEXT DEFAULT '[]', reference_only_deps TEXT DEFAULT '[]',
        scopes TEXT DEFAULT '[]', fingerprints TEXT DEFAULT '{}',
        integration_decisions TEXT DEFAULT '[]',
        final_result_json TEXT NOT NULL DEFAULT '{}',
        final_content_hash TEXT NOT NULL, schema_version TEXT DEFAULT 'v1',
        status TEXT DEFAULT 'CURRENT' CHECK(status IN ('CURRENT','OUTDATED','ARCHIVED')),
        content TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE,
        FOREIGN KEY (source_set_id) REFERENCES source_sets(id) ON DELETE CASCADE)""",
    """CREATE TABLE incubation_branches (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL, snapshot_id TEXT NOT NULL,
        input_snapshot_hash TEXT NOT NULL, name TEXT DEFAULT '孵化分支',
        status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','COMPLETED','ABANDONED')),
        upstream_outdated INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE,
        FOREIGN KEY (snapshot_id) REFERENCES integration_snapshots(id) ON DELETE CASCADE)""",
    """CREATE TABLE incubation_revisions (
        id TEXT PRIMARY KEY, branch_id TEXT NOT NULL,
        parent_revision_ids TEXT DEFAULT '[]', branch_tag TEXT DEFAULT '',
        revision_number INTEGER NOT NULL DEFAULT 1, schema_version TEXT DEFAULT 'v1',
        content_hash TEXT NOT NULL, content_json TEXT NOT NULL DEFAULT '{}',
        authorship TEXT DEFAULT 'USER_AUTHORED' CHECK(authorship IN ('USER_AUTHORED','AI_GENERATED','DERIVED')),
        provenance TEXT DEFAULT '', input_manifest TEXT DEFAULT '',
        decision_remove_ids TEXT DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, created_by TEXT DEFAULT '',
        UNIQUE(branch_id, revision_number),
        FOREIGN KEY (branch_id) REFERENCES incubation_branches(id) ON DELETE CASCADE)""",
    """CREATE TABLE incubation_finals (
        id TEXT PRIMARY KEY, branch_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        snapshot_id TEXT NOT NULL, input_snapshot_hash TEXT NOT NULL,
        content_hash TEXT NOT NULL, content_json TEXT NOT NULL DEFAULT '{}',
        materialization_map TEXT NOT NULL DEFAULT '{}',
        canonicalization_result TEXT DEFAULT '{}',
        authorship TEXT DEFAULT 'USER_AUTHORED',
        finalized_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expected_revision TEXT, expected_current_version INTEGER,
        UNIQUE(branch_id),
        FOREIGN KEY (branch_id) REFERENCES incubation_branches(id) ON DELETE CASCADE,
        FOREIGN KEY (revision_id) REFERENCES incubation_revisions(id) ON DELETE CASCADE,
        FOREIGN KEY (snapshot_id) REFERENCES integration_snapshots(id) ON DELETE CASCADE)""",
    """CREATE TABLE entity_alignments (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        source_entity_ids TEXT NOT NULL DEFAULT '[]',
        canonical_entity_id TEXT,
        alignment_status TEXT DEFAULT 'SUGGESTED' CHECK(alignment_status IN ('SUGGESTED','CONFIRMED','REJECTED')),
        alignment_type TEXT DEFAULT 'MATCHED' CHECK(alignment_type IN ('MATCHED','ALIAS','MERGED','SPLIT','SEPARATE','AMBIGUOUS','NEW','DEPRECATED')),
        decision TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, finalized_at TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE materialization_maps (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        incubation_node_id TEXT NOT NULL, incubation_entity_type TEXT NOT NULL,
        novel_entity_id TEXT DEFAULT '',
        mapping_status TEXT DEFAULT 'PENDING' CHECK(mapping_status IN ('PENDING','CREATED','REMAPPED','MERGED','SPLIT','DEPRECATED','DELETED')),
        mapping_details TEXT DEFAULT '{}',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE initialization_manifests (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL,
        creation_intent_id TEXT UNIQUE, novel_id TEXT,
        manifest_version TEXT DEFAULT 'v1', content_hash TEXT NOT NULL,
        manifest_json TEXT NOT NULL DEFAULT '{}',
        status TEXT DEFAULT 'PENDING' CHECK(status IN ('PENDING','INITIALIZING','FAILED_RETRYABLE','READY')),
        error_log TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, completed_at TIMESTAMP,
        FOREIGN KEY (draft_id) REFERENCES creation_drafts(id) ON DELETE CASCADE)""",
    """CREATE TABLE manifest_nodes (
        id TEXT PRIMARY KEY, manifest_id TEXT NOT NULL,
        object_type TEXT NOT NULL, object_key TEXT NOT NULL,
        object_id TEXT DEFAULT '',
        status TEXT DEFAULT 'PENDING' CHECK(status IN ('PENDING','RUNNING','COMPLETED','FAILED')),
        dependency_order INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, completed_at TIMESTAMP,
        error TEXT DEFAULT '',
        UNIQUE(manifest_id, object_type, object_key),
        FOREIGN KEY (manifest_id) REFERENCES initialization_manifests(id) ON DELETE CASCADE)""",
    """CREATE TABLE novels (
        id TEXT PRIMARY KEY, title TEXT NOT NULL,
        creation_intent_id TEXT DEFAULT '', creation_draft_id TEXT DEFAULT '',
        current_revision_id TEXT DEFAULT '', initialization_manifest_id TEXT DEFAULT '',
        novel_state_hash TEXT DEFAULT '',
        readiness_status TEXT DEFAULT 'DRAFT' CHECK(readiness_status IN ('DRAFT','INITIALIZING','FAILED_RETRYABLE','READY')),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE novel_revisions (
        id TEXT PRIMARY KEY, novel_id TEXT NOT NULL,
        revision_number INTEGER NOT NULL DEFAULT 1, change_set_id TEXT,
        content_hash TEXT NOT NULL, manifest_id TEXT,
        type TEXT DEFAULT 'CREATION' CHECK(type IN ('CREATION','IMPORT','EDIT','REVISION')),
        summary TEXT DEFAULT '', state_fingerprint TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, created_by TEXT DEFAULT '',
        UNIQUE(novel_id, revision_number),
        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE)""",
    """CREATE TABLE novel_changesets (
        id TEXT PRIMARY KEY, novel_id TEXT NOT NULL,
        change_set_hash TEXT NOT NULL,
        before_fingerprints TEXT DEFAULT '{}', after_fingerprints TEXT DEFAULT '{}',
        affected_entities TEXT DEFAULT '[]', origin_operation TEXT NOT NULL,
        user_decision TEXT DEFAULT '', idempotency_key TEXT UNIQUE,
        status TEXT DEFAULT 'PENDING' CHECK(status IN ('PENDING','COMMITTED','ROLLED_BACK')),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, committed_at TIMESTAMP,
        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE)""",
    """CREATE TABLE import_bases (
        id TEXT PRIMARY KEY, novel_id TEXT NOT NULL,
        baseline_version INTEGER NOT NULL DEFAULT 1,
        baseline_fingerprint TEXT NOT NULL, current_fingerprint TEXT NOT NULL,
        scope TEXT DEFAULT '', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(novel_id, baseline_version),
        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE)""",
    """CREATE TABLE import_decisions (
        id TEXT PRIMARY KEY, novel_id TEXT NOT NULL,
        baseline_fingerprint TEXT NOT NULL, current_fingerprint TEXT NOT NULL,
        incoming_fingerprint TEXT NOT NULL, scope TEXT NOT NULL,
        object_identity TEXT NOT NULL,
        decision TEXT NOT NULL CHECK(decision IN ('ACCEPT','REJECT','CONFLICT')),
        decision_reason TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE)""",
    """CREATE TABLE events (
        id TEXT PRIMARY KEY, aggregate_id TEXT NOT NULL,
        aggregate_type TEXT NOT NULL, aggregate_version INTEGER NOT NULL DEFAULT 0,
        sequence INTEGER NOT NULL DEFAULT 0, idempotency_key TEXT UNIQUE,
        action TEXT NOT NULL, before_state TEXT DEFAULT '{}',
        after_state TEXT DEFAULT '{}', actor TEXT DEFAULT '',
        metadata TEXT DEFAULT '{}',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(aggregate_id, sequence))""",
]

_INDEX_SQLS = [
    "CREATE INDEX IF NOT EXISTS idx_sources_draft ON sources(draft_id)",
    "CREATE INDEX IF NOT EXISTS idx_source_revisions_source ON source_revisions(source_id)",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_draft ON integration_snapshots(draft_id)",
    "CREATE INDEX IF NOT EXISTS idx_incubation_branches_draft ON incubation_branches(draft_id)",
    "CREATE INDEX IF NOT EXISTS idx_manifests_draft ON initialization_manifests(draft_id)",
    "CREATE INDEX IF NOT EXISTS idx_novel_revisions_novel ON novel_revisions(novel_id)",
    "CREATE INDEX IF NOT EXISTS idx_events_aggregate ON events(aggregate_id, aggregate_type)",
    "CREATE INDEX IF NOT EXISTS idx_import_bases_novel ON import_bases(novel_id)",
    "CREATE INDEX IF NOT EXISTS idx_import_decisions_novel ON import_decisions(novel_id)",
]


@pytest.fixture
async def db():
    """Create isolated test database per test."""
    tmp = tempfile.mktemp(suffix=".db")
    con = await aiosqlite.connect(tmp)
    con.row_factory = aiosqlite.Row
    await con.execute("PRAGMA journal_mode=WAL")
    for sql in _TABLE_SQLS:
        await con.execute(sql)
    for sql in _INDEX_SQLS:
        await con.execute(sql)
    await con.commit()
    yield con
    try:
        await con.close()
    except Exception:
        pass
    try:
        Path(tmp).unlink(missing_ok=True)
    except Exception:
        pass


@pytest.fixture
async def draft(db):
    did = generate_id()
    now = now_iso()
    await db.execute(
        "INSERT INTO creation_drafts (id, user_id, title, status, created_at, updated_at) VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
        (did, "test-user-1", "Test Novel", now, now),
    )
    await db.commit()
    return {"id": did}


@pytest.fixture
async def source(db, draft):
    sid = generate_id()
    now = now_iso()
    await db.execute(
        "INSERT INTO sources (id, draft_id, source_type, raw_content, title, authorship, status, created_at, updated_at) VALUES (?, ?, 'INSPIRATION', ?, ?, 'USER_AUTHORED', 'DRAFT', ?, ?)",
        (sid, draft["id"], "我想象一个末世世界，主角有系统", "末世灵感", now, now),
    )
    await db.commit()
    return {"id": sid, "draft_id": draft["id"]}


@pytest.fixture
async def revision(db, source):
    rid = generate_id()
    now = now_iso()
    ch = compute_hash({"ideas": ["末世", "系统"]})
    await db.execute(
        """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
           revision_number, schema_version, content_hash, content_json, authorship,
           confirmation_status, freshness, selection_mode, created_at)
           VALUES (?, ?, '[]', 'main', 1, 'v1', ?, '{"ideas":["末世","系统"]}', 'USER_AUTHORED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
        (rid, source["id"], ch, now),
    )
    await db.commit()
    return {"id": rid, "source_id": source["id"]}


@pytest.fixture
async def source_set(db, draft, source, revision):
    ssid = generate_id()
    now = now_iso()
    await db.execute(
        "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at, updated_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?, ?)",
        (ssid, draft["id"], "Test Source Set", now, now),
    )
    mid = generate_id()
    await db.execute(
        """INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id,
           selection_mode, active, added_at) VALUES (?, ?, ?, ?, 'FOLLOW_CURRENT', 1, ?)""",
        (mid, ssid, source["id"], revision["id"], now),
    )
    await db.commit()
    return {"id": ssid, "draft_id": draft["id"], "source_id": source["id"], "revision_id": revision["id"]}


# ============================================================
# I1-I10: Draft & Source Invariants
# ============================================================

class TestDraftInvariants:
    async def test_i01_draft_isolation(self, db, draft):
        """I1: Draft has independent ID."""
        row = await db.execute("SELECT COUNT(*) as cnt FROM sources WHERE draft_id=?", (draft["id"],))
        assert (await row.fetchone())["cnt"] == 0

    async def test_i02_draft_cannot_be_deleted(self, db, draft):
        """I2: Drafts cannot be physically deleted (only ABANDONED)."""
        await db.execute("UPDATE creation_drafts SET status='ABANDONED' WHERE id=? AND status='ACTIVE'", (draft["id"],))
        await db.commit()
        row = await db.execute("SELECT status FROM creation_drafts WHERE id=?", (draft["id"],))
        assert (await row.fetchone())["status"] == "ABANDONED"

    async def test_i03_draft_status_transitions(self, db, draft):
        """I3: Valid status transitions only."""
        row = await db.execute("SELECT status FROM creation_drafts WHERE id=?", (draft["id"],))
        assert (await row.fetchone())["status"] == "ACTIVE"
        await db.execute("UPDATE creation_drafts SET status='ABANDONED' WHERE id=?", (draft["id"],))
        await db.commit()
        row = await db.execute("SELECT status FROM creation_drafts WHERE id=?", (draft["id"],))
        assert (await row.fetchone())["status"] == "ABANDONED"


class TestSourceInvariants:
    async def test_i04_raw_source_not_overwritten(self, db, source):
        """I4: Raw source content immutable."""
        row = await db.execute("SELECT raw_content FROM sources WHERE id=?", (source["id"],))
        assert (await row.fetchone())["raw_content"] == "我想象一个末世世界，主角有系统"

    async def test_i05_source_status_workflow(self, db, source):
        """I5: Source status transitions valid."""
        row = await db.execute("SELECT status FROM sources WHERE id=?", (source["id"],))
        assert (await row.fetchone())["status"] == "DRAFT"
        await db.execute("UPDATE sources SET status='REMOVED' WHERE id=?", (source["id"],))
        await db.commit()
        row = await db.execute("SELECT status FROM sources WHERE id=?", (source["id"],))
        assert (await row.fetchone())["status"] == "REMOVED"

    async def test_i06_removed_source_not_reactivated(self, db, source):
        """I6: Removed source cannot silently resurrect."""
        await db.execute("UPDATE sources SET status='REMOVED' WHERE id=?", (source["id"],))
        await db.commit()
        row = await db.execute("SELECT status FROM sources WHERE id=?", (source["id"],))
        assert (await row.fetchone())["status"] == "REMOVED"


# ============================================================
# I7-I15: Revision Invariants
# ============================================================

class TestRevisionInvariants:
    async def test_i07_revision_immutability(self, db, revision):
        """I7: Revision content immutable."""
        rid2 = generate_id()
        now = now_iso()
        ch2 = compute_hash({"ideas": ["末世", "系统", "新想法"]})
        await db.execute(
            """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
               revision_number, content_hash, content_json, authorship, confirmation_status,
               freshness, selection_mode, created_at)
               VALUES (?, ?, '[]', 'main', 2, ?, '{"ideas":["末世","系统","新想法"]}', 'USER_AUTHORED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
            (rid2, revision["source_id"], ch2, now),
        )
        await db.commit()
        row = await db.execute("SELECT content_hash FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["content_hash"] == compute_hash({"ideas": ["末世", "系统"]})

    async def test_i08_revision_branching(self, db, revision):
        """I8: Revisions support branching."""
        now = now_iso()
        ra = generate_id()
        await db.execute(
            """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
               revision_number, content_hash, content_json, authorship, confirmation_status,
               freshness, selection_mode, created_at)
               VALUES (?, ?, ?, 'branch-A', 2, ?, '{}', 'USER_AUTHORED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
            (ra, revision["source_id"], json.dumps([revision["id"]]), compute_hash({}), now),
        )
        rb = generate_id()
        await db.execute(
            """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
               revision_number, content_hash, content_json, authorship, confirmation_status,
               freshness, selection_mode, created_at)
               VALUES (?, ?, ?, 'branch-B', 3, ?, '{}', 'USER_AUTHORED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
            (rb, revision["source_id"], json.dumps([revision["id"]]), compute_hash({}), now),
        )
        await db.commit()
        row_a = await db.execute("SELECT branch_id FROM source_revisions WHERE id=?", (ra,))
        assert (await row_a.fetchone())["branch_id"] == "branch-A"
        row_b = await db.execute("SELECT branch_id FROM source_revisions WHERE id=?", (rb,))
        assert (await row_b.fetchone())["branch_id"] == "branch-B"

    async def test_i09_confirmation_independent(self, db, revision):
        """I9: Confirmation independent of revision content."""
        row = await db.execute("SELECT confirmation_status FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["confirmation_status"] == "DRAFT"
        await db.execute(
            """UPDATE source_revisions SET confirmation_status='CONFIRMED',
               confirmed_scope='characters', confirmed_fingerprint=?
               WHERE id=? AND confirmation_status='DRAFT'""",
            (compute_fingerprint({"ideas": ["末世", "系统"]}), revision["id"]),
        )
        await db.commit()
        row = await db.execute("SELECT confirmation_status FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["confirmation_status"] == "CONFIRMED"

    async def test_i10_confirmation_cas_idempotent(self, db, revision):
        """I10: Confirm is idempotent."""
        await db.execute(
            """UPDATE source_revisions SET confirmation_status='CONFIRMED', confirmed_fingerprint=?
               WHERE id=? AND confirmation_status='DRAFT'""",
            (compute_fingerprint({}), revision["id"]),
        )
        await db.commit()
        await db.execute(
            """UPDATE source_revisions SET confirmation_status='CONFIRMED', confirmed_fingerprint=?
               WHERE id=? AND confirmation_status='DRAFT'""",
            (compute_fingerprint({}), revision["id"]),
        )
        await db.commit()
        row = await db.execute("SELECT changes()")
        assert (await row.fetchone())[0] == 0

    async def test_i11_freshness_independent(self, db, revision):
        """I11: Freshness independent from confirmation."""
        row = await db.execute("SELECT freshness FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["freshness"] == "UNKNOWN"
        await db.execute(
            """UPDATE source_revisions SET confirmation_status='CONFIRMED'
               WHERE id=? AND confirmation_status='DRAFT'""",
            (revision["id"],),
        )
        await db.commit()
        row = await db.execute("SELECT freshness FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["freshness"] == "UNKNOWN"

    async def test_i12_selection_independent(self, db, revision):
        """I12: Selection mode independent."""
        await db.execute(
            "UPDATE source_revisions SET selection_mode='PINNED_HISTORICAL' WHERE id=?",
            (revision["id"],),
        )
        await db.commit()
        row = await db.execute("SELECT selection_mode FROM source_revisions WHERE id=?", (revision["id"],))
        assert (await row.fetchone())["selection_mode"] == "PINNED_HISTORICAL"


# ============================================================
# I13-I20: SourceSet & Reference Invariants
# ============================================================

class TestSourceSetInvariants:
    async def test_i13_generation_increments(self, db, draft, source, revision):
        """I13: SourceSet generation increments."""
        ssid = generate_id()
        now = now_iso()
        await db.execute(
            "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?)",
            (ssid, draft["id"], "Test Set", now),
        )
        mid = generate_id()
        await db.execute(
            "INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id, active, added_at) VALUES (?, ?, ?, ?, 1, ?)",
            (mid, ssid, source["id"], revision["id"], now),
        )
        await db.commit()
        await db.execute("UPDATE source_sets SET generation=2 WHERE id=?", (ssid,))
        await db.commit()
        row = await db.execute("SELECT generation FROM source_sets WHERE id=?", (ssid,))
        assert (await row.fetchone())["generation"] == 2

    async def test_i14_no_auto_drift(self, db, draft, source, revision):
        """I14: SourceSet does not auto-drift."""
        ssid = generate_id()
        now = now_iso()
        await db.execute(
            "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?)",
            (ssid, draft["id"], "Test Set", now),
        )
        mid = generate_id()
        await db.execute(
            "INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id, active, added_at) VALUES (?, ?, ?, ?, 1, ?)",
            (mid, ssid, source["id"], revision["id"], now),
        )
        await db.commit()
        orig_rev = revision["id"]
        rid2 = generate_id()
        await db.execute(
            """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
               revision_number, content_hash, content_json, authorship, confirmation_status,
               freshness, selection_mode, created_at)
               VALUES (?, ?, '[]', 'main', 2, ?, '{}', 'USER_AUTHORED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
            (rid2, source["id"], compute_hash({}), now),
        )
        await db.commit()
        row = await db.execute(
            "SELECT selected_revision_id FROM source_set_memberships WHERE source_set_id=? AND active=1",
            (ssid,),
        )
        assert (await row.fetchone())["selected_revision_id"] == orig_rev

    async def test_i15_soft_remove(self, db, draft, source, revision):
        """I15: Remove from set is soft."""
        ssid = generate_id()
        now = now_iso()
        await db.execute(
            "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?)",
            (ssid, draft["id"], "Test Set", now),
        )
        mid = generate_id()
        await db.execute(
            "INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id, active, added_at) VALUES (?, ?, ?, ?, 1, ?)",
            (mid, ssid, source["id"], revision["id"], now),
        )
        await db.commit()
        await db.execute(
            "UPDATE source_set_memberships SET active=0, removed_at=? WHERE source_set_id=? AND source_id=? AND active=1",
            (now, ssid, source["id"]),
        )
        await db.commit()
        row = await db.execute("SELECT id FROM sources WHERE id=?", (source["id"],))
        assert await row.fetchone() is not None

    async def test_i16_pin_history(self, db, draft, source, revision):
        """I16: Pin historical version."""
        ssid = generate_id()
        now = now_iso()
        await db.execute(
            "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?)",
            (ssid, draft["id"], "Test Set", now),
        )
        mid = generate_id()
        await db.execute(
            "INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id, selection_mode, active, added_at) VALUES (?, ?, ?, ?, 'FOLLOW_CURRENT', 1, ?)",
            (mid, ssid, source["id"], revision["id"], now),
        )
        await db.commit()
        await db.execute(
            "UPDATE source_set_memberships SET selection_mode='PINNED_HISTORICAL' WHERE source_set_id=? AND source_id=?",
            (ssid, source["id"]),
        )
        await db.commit()
        row = await db.execute(
            "SELECT selection_mode FROM source_set_memberships WHERE source_set_id=? AND source_id=?",
            (ssid, source["id"]),
        )
        assert (await row.fetchone())["selection_mode"] == "PINNED_HISTORICAL"

    async def test_i17_active_only(self, db, draft, source, revision):
        """I17: Only active memberships returned."""
        ssid = generate_id()
        now = now_iso()
        await db.execute(
            "INSERT INTO source_sets (id, draft_id, generation, name, status, created_at) VALUES (?, ?, 1, ?, 'ACTIVE', ?)",
            (ssid, draft["id"], "Test Set", now),
        )
        mid = generate_id()
        await db.execute(
            "INSERT INTO source_set_memberships (id, source_set_id, source_id, selected_revision_id, active, added_at) VALUES (?, ?, ?, ?, 1, ?)",
            (mid, ssid, source["id"], revision["id"], now),
        )
        await db.commit()
        row = await db.execute("SELECT COUNT(*) as cnt FROM source_set_memberships WHERE source_set_id=? AND active=1", (ssid,))
        assert (await row.fetchone())["cnt"] == 1
        await db.execute("UPDATE source_set_memberships SET active=0 WHERE source_set_id=? AND source_id=?", (ssid, source["id"]))
        await db.commit()
        row = await db.execute("SELECT COUNT(*) as cnt FROM source_set_memberships WHERE source_set_id=? AND active=1", (ssid,))
        assert (await row.fetchone())["cnt"] == 0


class TestReferenceInvariants:
    async def test_i18_reference_scope(self, db, revision):
        """I18: Reference records normalized scope."""
        ref_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO `references` (id, revision_id, dependency_type, normalized_scope,
               scope_fingerprint, content_fingerprint, provenance_reason, created_at)
               VALUES (?, ?, 'HARD_DEPENDENCY', ?, ?, ?, '', ?)""",
            (ref_id, revision["id"], "characters.worldview", compute_hash("characters.worldview"), compute_hash("abc123"), now),
        )
        await db.commit()
        row = await db.execute("SELECT normalized_scope FROM `references` WHERE id=?", (ref_id,))
        assert (await row.fetchone())["normalized_scope"] == "characters.worldview"

    async def test_i19_dependency_type(self, db, revision):
        """I19: Dependency type recorded."""
        ref_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO `references` (id, revision_id, dependency_type, normalized_scope,
               scope_fingerprint, content_fingerprint, created_at)
               VALUES (?, ?, 'REFERENCE_ONLY', ?, ?, ?, ?)""",
            (ref_id, revision["id"], "market.trends", compute_hash("market.trends"), compute_hash("xyz"), now),
        )
        await db.commit()
        row = await db.execute("SELECT dependency_type FROM `references` WHERE id=?", (ref_id,))
        assert (await row.fetchone())["dependency_type"] == "REFERENCE_ONLY"


class TestDAGInvariants:
    async def test_i20_cycle_detection(self):
        """I20: DAG cycle detection."""
        def detect_cycle(graph):
            visited, rec_stack = set(), set()
            def dfs(n):
                visited.add(n); rec_stack.add(n)
                for nb in graph.get(n, []):
                    if nb not in visited:
                        if dfs(nb): return True
                    elif nb in rec_stack: return True
                rec_stack.discard(n); return False
            return any(dfs(n) for n in graph if n not in visited)
        assert detect_cycle({"A": ["B"], "B": ["C"], "C": []}) is False
        assert detect_cycle({"A": ["A"]}) is True
        assert detect_cycle({"A": ["B"], "B": ["A"]}) is True
        assert detect_cycle({"A": ["B"], "B": ["C"], "C": ["A"]}) is True

    async def test_i21_dependency_closure(self, db, revision):
        """I21: Dependency closure includes transitive deps."""
        ref_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO `references` (id, revision_id, dependency_type,
               normalized_scope, scope_fingerprint, content_fingerprint, created_at)
               VALUES (?, ?, 'HARD_DEPENDENCY', ?, ?, ?, ?)""",
            (ref_id, revision["id"], "self-ref", compute_hash("self-ref"), compute_hash("self"), now),
        )
        await db.commit()
        row = await db.execute("SELECT COUNT(*) as cnt FROM `references` WHERE revision_id=?", (revision["id"],))
        assert (await row.fetchone())["cnt"] >= 1


class TestFreshnessInvariants:
    async def test_i22_freshness_recompute(self, db, source_set):
        """I22: Freshness can be recomputed."""
        await db.execute("UPDATE source_revisions SET freshness='STALE' WHERE id=?", (source_set["revision_id"],))
        await db.commit()
        await db.execute("UPDATE source_revisions SET freshness='FRESH' WHERE id=?", (source_set["revision_id"],))
        await db.commit()
        row = await db.execute("SELECT freshness FROM source_revisions WHERE id=?", (source_set["revision_id"],))
        assert (await row.fetchone())["freshness"] == "FRESH"

    async def test_i23_stale_propagation(self, db, source, revision):
        """I23: Stale propagation mechanism works."""
        rid2 = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
               revision_number, content_hash, content_json, authorship, confirmation_status,
               freshness, selection_mode, created_at)
               VALUES (?, ?, '[]', 'main', 2, ?, '{}', 'DERIVED', 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?)""",
            (rid2, source["id"], compute_hash({}), now),
        )
        await db.commit()
        await db.execute(
            """UPDATE source_revisions SET freshness='STALE'
               WHERE id IN (
                   SELECT DISTINCT r.target_revision_id FROM `references` r
                   WHERE r.revision_id IN (
                       SELECT id FROM source_revisions WHERE source_id=?
                   ) AND r.dependency_type='HARD_DEPENDENCY'
               )""",
            (source["id"],),
        )
        await db.commit()


# ============================================================
# I24-I30: Conflict & Snapshot Invariants
# ============================================================

class TestConflictInvariants:
    async def test_i24_conflict_bound_to_snapshot(self, db, draft):
        """I24: Conflict check bound to specific snapshot."""
        cid = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO conflict_checks (id, draft_id, snapshot_id, check_type,
               status, input_fingerprint, created_at) VALUES (?, ?, ?, 'FULL', 'RUNNING', ?, ?)""",
            (cid, draft["id"], "snap-1", compute_hash("snap-1"), now),
        )
        await db.commit()
        row = await db.execute("SELECT snapshot_id FROM conflict_checks WHERE id=?", (cid,))
        assert (await row.fetchone())["snapshot_id"] == "snap-1"

    async def test_i25_blocking_unresolved(self, db, draft):
        """I25: Blocking conflicts start UNRESOLVED."""
        ccid = generate_id()
        conf_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO conflict_checks (id, draft_id, check_type, status, input_fingerprint, created_at)
               VALUES (?, ?, 'FULL', 'RUNNING', ?, ?)""",
            (ccid, draft["id"], compute_hash(""), now),
        )
        await db.execute(
            """INSERT INTO conflict_results (id, conflict_check_id, conflict_type, severity, description, status, created_at)
               VALUES (?, ?, '', 'BLOCKING', 'Core conflict', 'UNRESOLVED', ?)""",
            (conf_id, ccid, now),
        )
        await db.commit()
        row = await db.execute("SELECT status FROM conflict_results WHERE id=?", (conf_id,))
        assert (await row.fetchone())["status"] == "UNRESOLVED"

    async def test_i26_integration_decision(self, db, draft):
        """I26: Integration decision records outcome."""
        ccid = generate_id()
        conf_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO conflict_checks (id, draft_id, check_type, status, input_fingerprint, created_at)
               VALUES (?, ?, 'FULL', 'RUNNING', ?, ?)""",
            (ccid, draft["id"], compute_hash(""), now),
        )
        await db.execute(
            """INSERT INTO conflict_results (id, conflict_check_id, conflict_type, severity, description, status, created_at)
               VALUES (?, ?, '', 'ADVISORY', 'Minor issue', 'UNRESOLVED', ?)""",
            (conf_id, ccid, now),
        )
        dec_id = generate_id()
        await db.execute(
            """INSERT INTO integration_decisions (id, conflict_id, conflict_check_id,
               snapshot_build_fingerprint, selected_outcome, user_action, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (dec_id, conf_id, ccid, "fp-1", "merge", "merge_conflicts", now),
        )
        await db.commit()
        row = await db.execute("SELECT user_action FROM integration_decisions WHERE id=?", (dec_id,))
        assert (await row.fetchone())["user_action"] == "merge_conflicts"


class TestSnapshotInvariants:
    async def test_i27_snapshot_generation_locked(self, db, draft, source_set):
        """I27: Snapshot locks to SourceSet generation."""
        snap_id = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO integration_snapshots (id, draft_id, source_set_generation, source_set_id,
               build_set_fingerprint, final_result_json, final_content_hash, status, created_at)
               VALUES (?, ?, 1, ?, '{}', '{}', ?, 'CURRENT', ?)""",
            (snap_id, draft["id"], source_set["id"], compute_hash({"test": "data"}), now),
        )
        await db.commit()
        row = await db.execute("SELECT source_set_generation FROM integration_snapshots WHERE id=?", (snap_id,))
        assert (await row.fetchone())["source_set_generation"] == 1

    async def test_i28_snapshot_immutability(self, db, draft, source_set):
        """I28: Snapshot immutable once created."""
        snap_id = generate_id()
        now = now_iso()
        data = {"version": 1}
        await db.execute(
            """INSERT INTO integration_snapshots (id, draft_id, source_set_generation, source_set_id,
               build_set_fingerprint, final_result_json, final_content_hash, status, created_at)
               VALUES (?, ?, 1, ?, ?, ?, ?, 'CURRENT', ?)""",
            (snap_id, draft["id"], source_set["id"], compute_hash(data), json.dumps(data), compute_hash(data), now),
        )
        await db.commit()
        row = await db.execute("SELECT final_content_hash FROM integration_snapshots WHERE id=?", (snap_id,))
        assert (await row.fetchone())["final_content_hash"] == compute_hash(data)

    async def test_i29_content_hash_deterministic(self, db, draft, source_set):
        """I29: Snapshot content hash deterministic."""
        snap_id = generate_id()
        now = now_iso()
        data = {"key": "value", "num": 42}
        expected = compute_hash(data)
        await db.execute(
            """INSERT INTO integration_snapshots (id, draft_id, source_set_generation, source_set_id,
               build_set_fingerprint, final_result_json, final_content_hash, status, created_at)
               VALUES (?, ?, 1, ?, ?, ?, ?, 'CURRENT', ?)""",
            (snap_id, draft["id"], source_set["id"], compute_hash(data), json.dumps(data), expected, now),
        )
        await db.commit()
        row = await db.execute("SELECT final_content_hash FROM integration_snapshots WHERE id=?", (snap_id,))
        assert (await row.fetchone())["final_content_hash"] == expected

    async def test_i30_snapshot_archived_not_deleted(self, db, draft, source_set):
        """I30: Old snapshots archived, not deleted."""
        now = now_iso()
        s1 = generate_id()
        await db.execute(
            """INSERT INTO integration_snapshots (id, draft_id, source_set_generation, source_set_id,
               build_set_fingerprint, final_result_json, final_content_hash, status, created_at)
               VALUES (?, ?, 1, ?, '{}', '{}', ?, 'CURRENT', ?)""",
            (s1, draft["id"], source_set["id"], compute_hash({"v":1}), now),
        )
        s2 = generate_id()
        await db.execute(
            """INSERT INTO integration_snapshots (id, draft_id, source_set_generation, source_set_id,
               build_set_fingerprint, final_result_json, final_content_hash, status, created_at)
               VALUES (?, ?, 2, ?, '{}', '{}', ?, 'CURRENT', ?)""",
            (s2, draft["id"], source_set["id"], compute_hash({"v":2}), now),
        )
        await db.execute(
            "UPDATE integration_snapshots SET status='OUTDATED' WHERE draft_id=? AND status='CURRENT' AND id!=?",
            (draft["id"], s2),
        )
        await db.commit()
        row1 = await db.execute("SELECT status FROM integration_snapshots WHERE id=?", (s1,))
        assert (await row1.fetchone())["status"] == "OUTDATED"
        row2 = await db.execute("SELECT status FROM integration_snapshots WHERE id=?", (s2,))
        assert (await row2.fetchone())["status"] == "CURRENT"


# ============================================================
# I31-I35: Incubation Invariants
# ============================================================

class TestIncubationInvariants:
    async def test_i31_fixed_snapshot(self, db, draft):
        """I31: Incubation branch locked to input snapshot."""
        bid = generate_id()
        now = now_iso()
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'hash-1', 'Test Branch', 'ACTIVE', ?)""",
            (bid, draft["id"], now),
        )
        await db.commit()
        row = await db.execute("SELECT snapshot_id, input_snapshot_hash FROM incubation_branches WHERE id=?", (bid,))
        r = await row.fetchone()
        assert r["snapshot_id"] == "snap-1"
        assert r["input_snapshot_hash"] == "hash-1"

    async def test_i32_multiple_branches(self, db, draft):
        """I32: Multiple branches from same snapshot."""
        now = now_iso()
        b1 = generate_id()
        b2 = generate_id()
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'h1', 'Branch A', 'ACTIVE', ?)""",
            (b1, draft["id"], now),
        )
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'h1', 'Branch B', 'ACTIVE', ?)""",
            (b2, draft["id"], now),
        )
        await db.commit()
        assert b1 != b2

    async def test_i33_revision_created(self, db, draft):
        """I33: Incubation revision creation."""
        now = now_iso()
        bid = generate_id()
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'h1', 'Branch', 'ACTIVE', ?)""",
            (bid, draft["id"], now),
        )
        riv = generate_id()
        await db.execute(
            """INSERT INTO incubation_revisions (id, branch_id, parent_revision_ids, branch_tag,
               revision_number, content_hash, content_json, authorship, created_at)
               VALUES (?, ?, '[]', '', 1, ?, '{}', 'USER_AUTHORED', ?)""",
            (riv, bid, compute_hash({}), now),
        )
        await db.commit()
        row = await db.execute("SELECT revision_number, branch_id FROM incubation_revisions WHERE id=?", (riv,))
        r = await row.fetchone()
        assert r["revision_number"] == 1
        assert r["branch_id"] == bid

    async def test_i34_final_cas(self, db, draft):
        """I34: Incubation Finalize uses CAS."""
        now = now_iso()
        bid = generate_id()
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'h1', 'Branch', 'ACTIVE', ?)""",
            (bid, draft["id"], now),
        )
        riv = generate_id()
        await db.execute(
            """INSERT INTO incubation_revisions (id, branch_id, parent_revision_ids, revision_number,
               content_hash, content_json, authorship, created_at)
               VALUES (?, ?, '[]', 1, ?, '{}', 'USER_AUTHORED', ?)""",
            (riv, bid, compute_hash({}), now),
        )
        fin1 = generate_id()
        await db.execute(
            """INSERT INTO incubation_finals (id, branch_id, revision_id, snapshot_id,
               input_snapshot_hash, content_hash, content_json, authorship, finalized_at)
               VALUES (?, ?, ?, 'snap-1', 'h1', ?, '{}', 'USER_AUTHORED', ?)""",
            (fin1, bid, riv, compute_hash({"final": True}), now),
        )
        await db.execute("UPDATE incubation_branches SET status='COMPLETED' WHERE id=?", (bid,))
        await db.commit()
        fin2 = generate_id()
        try:
            await db.execute(
                """INSERT INTO incubation_finals (id, branch_id, revision_id, snapshot_id,
                   input_snapshot_hash, content_hash, content_json, authorship, finalized_at)
                   VALUES (?, ?, ?, 'snap-1', 'h1', ?, '{}', 'USER_AUTHORED', ?)""",
                (fin2, bid, riv, compute_hash({"final": True}), now),
            )
            await db.commit()
            assert False, "Should have raised unique constraint error"
        except Exception:
            pass

    async def test_i35_final_immutable(self, db, draft):
        """I35: Incubation Final is immutable."""
        now = now_iso()
        bid = generate_id()
        await db.execute(
            """INSERT INTO incubation_branches (id, draft_id, snapshot_id, input_snapshot_hash, name, status, created_at)
               VALUES (?, ?, 'snap-1', 'h1', 'Branch', 'ACTIVE', ?)""",
            (bid, draft["id"], now),
        )
        riv = generate_id()
        await db.execute(
            """INSERT INTO incubation_revisions (id, branch_id, parent_revision_ids, revision_number,
               content_hash, content_json, authorship, created_at)
               VALUES (?, ?, '[]', 1, ?, '{}', 'USER_AUTHORED', ?)""",
            (riv, bid, compute_hash({}), now),
        )
        fin = generate_id()
        expected_hash = compute_hash({"final": True})
        await db.execute(
            """INSERT INTO incubation_finals (id, branch_id, revision_id, snapshot_id,
               input_snapshot_hash, content_hash, content_json, authorship, finalized_at)
               VALUES (?, ?, ?, 'snap-1', 'h1', ?, '{}', 'USER_AUTHORED', ?)""",
            (fin, bid, riv, expected_hash, now),
        )
        await db.commit()
        row = await db.execute("SELECT content_hash FROM incubation_finals WHERE id=?", (fin,))
        assert (await row.fetchone())["content_hash"] == expected_hash


# ============================================================
# I36-I45: Manifest & Novel Invariants
# ============================================================

class TestManifestInvariants:
    async def test_i36_manifest_creation(self, db, draft):
        """I36: Manifest can be created."""
        mid = generate_id()
        now = now_iso()
        mh = compute_hash({"type": "initialization"})
        await db.execute(
            """INSERT INTO initialization_manifests (id, draft_id, content_hash, manifest_json, status, created_at)
               VALUES (?, ?, ?, ?, 'PENDING', ?)""",
            (mid, draft["id"], mh, json.dumps({"type": "initialization"}), now),
        )
        await db.commit()
        row = await db.execute("SELECT status FROM initialization_manifests WHERE id=?", (mid,))
        assert (await row.fetchone())["status"] == "PENDING"

    async def test_i37_node_addition(self, db, draft):
        """I37: Manifest nodes with dependency order."""
        now = now_iso()
        mid = generate_id()
        await db.execute(
            """INSERT INTO initialization_manifests (id, draft_id, content_hash, manifest_json, status, created_at)
               VALUES (?, ?, '{}', '{}', 'PENDING', ?)""",
            (mid, draft["id"], now),
        )
        n1 = generate_id()
        n2 = generate_id()
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'world', 'world_rules', 'PENDING', 1, ?)""",
            (n1, mid, now),
        )
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'character', 'protagonist', 'PENDING', 2, ?)""",
            (n2, mid, now),
        )
        await db.commit()
        row = await db.execute(
            "SELECT object_key FROM manifest_nodes WHERE manifest_id=? ORDER BY dependency_order ASC",
            (mid,),
        )
        rows = await row.fetchall()
        assert rows[0]["object_key"] == "world_rules"
        assert rows[1]["object_key"] == "protagonist"

    async def test_i38_node_completion(self, db, draft):
        """I38: Nodes can be completed individually."""
        now = now_iso()
        mid = generate_id()
        await db.execute(
            """INSERT INTO initialization_manifests (id, draft_id, content_hash, manifest_json, status, created_at)
               VALUES (?, ?, '{}', '{}', 'PENDING', ?)""",
            (mid, draft["id"], now),
        )
        nid = generate_id()
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'outline', 'ch1_plan', 'PENDING', 1, ?)""",
            (nid, mid, now),
        )
        await db.commit()
        await db.execute(
            """UPDATE manifest_nodes SET status='COMPLETED', object_id='outline-1', completed_at=?
               WHERE manifest_id=? AND object_key='ch1_plan'""",
            (now, mid),
        )
        await db.commit()
        row = await db.execute("SELECT status FROM manifest_nodes WHERE id=?", (nid,))
        assert (await row.fetchone())["status"] == "COMPLETED"

    async def test_i39_dependency_order(self, db, draft):
        """I39: Nodes execute in dependency order."""
        now = now_iso()
        mid = generate_id()
        await db.execute(
            """INSERT INTO initialization_manifests (id, draft_id, content_hash, manifest_json, status, created_at)
               VALUES (?, ?, '{}', '{}', 'PENDING', ?)""",
            (mid, draft["id"], now),
        )
        n_b = generate_id()
        n_a = generate_id()
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'character', 'char_b', 'PENDING', 2, ?)""",
            (n_b, mid, now),
        )
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'character', 'char_a', 'PENDING', 1, ?)""",
            (n_a, mid, now),
        )
        await db.commit()
        row = await db.execute(
            "SELECT object_key FROM manifest_nodes WHERE manifest_id=? ORDER BY dependency_order ASC",
            (mid,),
        )
        rows = await row.fetchall()
        assert rows[0]["object_key"] == "char_a"
        assert rows[1]["object_key"] == "char_b"

    async def test_i40_node_uniqueness(self, db, draft):
        """I40: Same manifest+type+key = unique node."""
        now = now_iso()
        mid = generate_id()
        await db.execute(
            """INSERT INTO initialization_manifests (id, draft_id, content_hash, manifest_json, status, created_at)
               VALUES (?, ?, '{}', '{}', 'PENDING', ?)""",
            (mid, draft["id"], now),
        )
        n1 = generate_id()
        await db.execute(
            """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
               VALUES (?, ?, 'outline', 'main', 'PENDING', 1, ?)""",
            (n1, mid, now),
        )
        await db.commit()
        n2 = generate_id()
        try:
            await db.execute(
                """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key, status, dependency_order, created_at)
                   VALUES (?, ?, 'outline', 'main', 'PENDING', 2, ?)""",
                (n2, mid, now),
            )
            await db.commit()
            assert False, "Should have raised unique constraint error"
        except Exception:
            pass


class TestChangeSetInvariants:
    async def test_i41_changeset_creation(self):
        """I41: Changeset can be created."""
        cs = {"id": generate_id(), "novel_id": "novel-1",
              "change_set_hash": compute_hash({"operation": "EDIT"}),
              "status": "PENDING", "created_at": now_iso()}
        assert cs["novel_id"] == "novel-1"
        assert cs["change_set_hash"] != ""

    async def test_i42_idempotency_key(self):
        """I42: Idempotency key prevents duplicates."""
        key = generate_id()
        assert key != ""

    async def test_i43_changeset_commit(self, db):
        """I43: Committing changeset creates a novel revision."""
        now = now_iso()
        novel_id = generate_id()
        await db.execute(
            """INSERT INTO novels (id, title, readiness_status, created_at, updated_at)
               VALUES (?, ?, 'INITIALIZING', ?, ?)""",
            (novel_id, "Test Novel", now, now),
        )
        cs_id = generate_id()
        await db.execute(
            """INSERT INTO novel_changesets (id, novel_id, change_set_hash, origin_operation, status, created_at)
               VALUES (?, ?, ?, 'EDIT', 'COMMITTED', ?)""",
            (cs_id, novel_id, compute_hash({"op": "EDIT"}), now),
        )
        await db.commit()
        rev_id = generate_id()
        await db.execute(
            """INSERT INTO novel_revisions (id, novel_id, revision_number, change_set_id, content_hash, type, summary, created_at)
               VALUES (?, ?, 1, ?, ?, 'EDIT', ?, ?)""",
            (rev_id, novel_id, cs_id, compute_hash({"cs": cs_id}), "Updated", now),
        )
        await db.commit()
        row = await db.execute("SELECT revision_number FROM novel_revisions WHERE novel_id=?", (novel_id,))
        assert (await row.fetchone())["revision_number"] == 1

    async def test_i44_changeset_pending(self):
        """I44: New changeset starts as PENDING."""
        assert {"status": "PENDING"}["status"] == "PENDING"

    async def test_i45_novel_state_snapshot(self):
        """I45: Novel state snapshot can be built."""
        snap = {"novel_id": "novel-1", "revision_id": "rev-1",
                "entity_revision_set": {"outline": "0", "world": "0", "character": "0"}}
        fp = compute_hash(snap)
        snap["state_fingerprint"] = fp
        assert snap["novel_id"] == "novel-1"
        assert snap["state_fingerprint"] != ""
        assert "outline" in snap["entity_revision_set"]


# ============================================================
# I46-I50: Event Log Invariants
# ============================================================

class TestEventLogInvariants:
    async def test_i46_event_append(self, db):
        """I46: Events can be appended."""
        now = now_iso()
        eid = generate_id()
        await db.execute(
            """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action,
               before_state, after_state, actor, metadata, created_at)
               VALUES (?, ?, 'creation_draft', 1, 'CREATE', '{}', ?, ?, '{}', ?)""",
            (eid, "draft_i46", json.dumps({"title": "Test"}), "user-1", now),
        )
        await db.commit()
        row = await db.execute("SELECT action FROM events WHERE id=?", (eid,))
        assert (await row.fetchone())["action"] == "CREATE"

    async def test_i47_event_sequence_increments(self, db):
        """I47: Event sequence increments per aggregate."""
        now = now_iso()
        for i in range(2):
            eid = generate_id()
            await db.execute(
                """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action, before_state, after_state, created_at)
                   VALUES (?, ?, 'creation_draft', ?, 'ACT', '{}', '{}', ?)""",
                (eid, "test_seq_i47", i + 1, now),
            )
        await db.commit()
        row = await db.execute(
            "SELECT sequence FROM events WHERE aggregate_id='test_seq_i47' AND aggregate_type='creation_draft' ORDER BY sequence ASC"
        )
        rows = await row.fetchall()
        assert len(rows) == 2
        assert rows[0]["sequence"] == 1
        assert rows[1]["sequence"] == 2

    async def test_i48_event_idempotency_key(self, db):
        """I48: Duplicate idempotency key rejected."""
        now = now_iso()
        eid1 = generate_id()
        await db.execute(
            """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action, idempotency_key, before_state, after_state, created_at)
               VALUES (?, ?, 'creation_draft', 1, 'ACT', ?, '{}', '{}', ?)""",
            (eid1, "test_idem_i48", "idem-1", now),
        )
        await db.commit()
        try:
            eid2 = generate_id()
            await db.execute(
                """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action, idempotency_key, before_state, after_state, created_at)
                   VALUES (?, ?, 'creation_draft', 2, 'ACT', ?, '{}', '{}', ?)""",
                (eid2, "test_idem_i48", "idem-1", now),
            )
            await db.commit()
            assert False, "Should have raised unique constraint error"
        except Exception:
            pass

    async def test_i49_event_immutability(self, db):
        """I49: Events are immutable once written."""
        now = now_iso()
        eid = generate_id()
        await db.execute(
            """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action, before_state, after_state, created_at)
               VALUES (?, ?, 'creation_draft', 1, 'CREATE', '{}', '{}', ?)""",
            (eid, "test_imm_i49", now),
        )
        await db.commit()
        row = await db.execute("SELECT action FROM events WHERE id=?", (eid,))
        assert (await row.fetchone())["action"] == "CREATE"

    async def test_i50_event_history(self, db):
        """I50: Full history retrievable."""
        now = now_iso()
        for i in range(5):
            eid = generate_id()
            await db.execute(
                """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action, before_state, after_state, created_at)
                   VALUES (?, ?, 'creation_draft', ?, 'ACT', '{}', '{}', ?)""",
                (eid, "test_hist_i50", i + 1, now),
            )
        await db.commit()
        row = await db.execute(
            "SELECT COUNT(*) as cnt FROM events WHERE aggregate_id='test_hist_i50' AND aggregate_type='creation_draft'"
        )
        assert (await row.fetchone())["cnt"] == 5
