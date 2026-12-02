"""M2.20 Database Migration — Table Creation & Schema Migration.

Follows the init_world_model_db() pattern from M2.6/M2.8/M2.9.
All operations are idempotent (CREATE TABLE IF NOT EXISTS).
Atomic transactions with ROLLBACK on failure.
"""

# ============================================================
# M2.20 Schema SQL — New tables for Artifact/Review/Snapshot/Export
# ============================================================

M2_20_SCHEMA_SQL = """
-- Artifacts table: stores all artifact types
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    metadata JSON DEFAULT '{}'
);

-- Index on artifact type for filtered queries
CREATE INDEX IF NOT EXISTS idx_artifacts_type ON artifacts(type);

-- Index on artifact created_at for time-sorted queries
CREATE INDEX IF NOT EXISTS idx_artifacts_created_at ON artifacts(created_at);

-- Snapshots table: immutable version chain
CREATE TABLE IF NOT EXISTS snapshots (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_by TEXT NOT NULL,
    review_id TEXT,
    parent_snapshot_id TEXT,
    FOREIGN KEY (artifact_id) REFERENCES artifacts(id)
);

-- Unique constraint: one version number per artifact
CREATE UNIQUE INDEX IF NOT EXISTS idx_snapshots_artifact_version
    ON snapshots(artifact_id, version);

-- Index on parent_snapshot_id for version chain traversal
CREATE INDEX IF NOT EXISTS idx_snapshots_parent ON snapshots(parent_snapshot_id);

-- Reviews table: tracks author decisions
CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decision_by TEXT,
    decision_at TIMESTAMP,
    reason TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (artifact_id) REFERENCES artifacts(id)
);

-- Index on review status for filtered queries
CREATE INDEX IF NOT EXISTS idx_reviews_status ON reviews(status);

-- Index on artifact_id for review lookups
CREATE INDEX IF NOT EXISTS idx_reviews_artifact ON reviews(artifact_id);

-- Publishing exports table: records of snapshot exports
CREATE TABLE IF NOT EXISTS publishing_exports (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    format TEXT NOT NULL,
    file_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    metadata JSON DEFAULT '{}',
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id)
);

-- Index on snapshot_id for export lookups
CREATE INDEX IF NOT EXISTS idx_publishing_exports_snapshot ON publishing_exports(snapshot_id);
"""


def run_m2_20_migration(conn) -> None:
    """Execute M2.20 schema migration.

    Idempotent: all CREATE TABLE/INDEX use IF NOT EXISTS.
    Must be called within an atomic transaction.

    Args:
        conn: sqlite3.Connection with PRAGMA foreign_keys = ON
    """
    conn.executescript(M2_20_SCHEMA_SQL)
