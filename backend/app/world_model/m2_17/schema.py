# backend/app/world_model/m2_17/schema.py
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS enhancements (
    enhancement_id TEXT PRIMARY KEY,
    narrative_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'processing',
    analysis_types TEXT NOT NULL,
    target_character_ids TEXT,
    analysis_version TEXT NOT NULL DEFAULT 'v1.0.0',
    emotion_analyses TEXT,
    motivation_analyses TEXT,
    conflict_analyses TEXT,
    summary_artifact_id TEXT,
    error_message TEXT,
    progress REAL DEFAULT 0.0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_enhancements_narrative_id ON enhancements(narrative_id);
CREATE INDEX IF NOT EXISTS idx_enhancements_status ON enhancements(status);
CREATE INDEX IF NOT EXISTS idx_enhancements_created_at ON enhancements(created_at);

CREATE TABLE IF NOT EXISTS summary_artifacts (
    summary_id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL,
    enhancement_id TEXT NOT NULL,
    source_event_ids TEXT NOT NULL,
    source_simulation_id TEXT,
    source_narrative_id TEXT NOT NULL,
    summary_content TEXT NOT NULL,
    metadata TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    previous_version_id TEXT,
    emotion_analysis_ids TEXT,
    motivation_analysis_ids TEXT,
    conflict_analysis_ids TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (enhancement_id) REFERENCES enhancements(enhancement_id)
);

CREATE INDEX IF NOT EXISTS idx_summary_chapter_id ON summary_artifacts(chapter_id);
CREATE INDEX IF NOT EXISTS idx_summary_enhancement_id ON summary_artifacts(enhancement_id);
CREATE INDEX IF NOT EXISTS idx_summary_previous_version ON summary_artifacts(previous_version_id);
CREATE INDEX IF NOT EXISTS idx_summary_created_at ON summary_artifacts(created_at);
"""
