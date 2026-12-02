"""
Creation Pipeline Service Layer

Implements:
- Source processing with immutable revisions
- Reference/DAG management
- Freshness propagation
- Conflict checking
- Integration snapshot creation
- Incubation branch management
- Canonicalization
- Initialization manifest
- Novel creation
- Three-way diff import
"""
from __future__ import annotations
import asyncio
import json
import logging
import secrets
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models.creation_pipeline import (
    ArtifactRevision,
    ConflictCheck,
    ConflictResult,
    ConflictSeverity,
    ConflictStatus,
    CreationDraft,
    DependencyType,
    EntityType,
    ImportBase,
    ImportDecision,
    InitializationManifest,
    IntegrationSnapshot,
    IncubationBranch,
    IncubationFinal,
    IncubationRevision,
    IntegrationDecision,
    ManifestNode,
    ManifestNodeStatus,
    ManifestStatus,
    MaterializationMap,
    MappingStatus,
    NovelChangeSet,
    NovelRevision,
    NovelStateSnapshot,
    NovelStateSnapshotRecord,
    ContextManifestRecord,
    ContextBlockState,
    ProjectionVersion,
    OutboxRecord,
    ArtifactAdoption,
    ImportDocument,
    ImportDocumentVersion,
    FieldDiffEntry,
    FieldDiffType,
    ProcessingRun,
    Reference,
    Source,
    SourceRevision,
    SourceSet,
    SourceSetMembership,
    SelectionMode,
    SnapshotStatus,
    SourceType,
    Artifact,
    compute_hash,
    compute_fingerprint,
    generate_id,
    now_iso,
    Authorship,
    ConfirmationStatus,
    FreshnessStatus,
    ProcessingStatus,
    EntityAlignment,
    EventRecord,
)
from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


def _build_materialization_map(content_json: Dict[str, Any]) -> Dict[str, Any]:
    """Build initial materialization map from incubation content_json.

    Maps incubation content keys to expected novel entity types.
    This is populated during finalize and can be updated during novel creation.

    Returns:
        Dict mapping entity categories to their incubation content keys:
        {
            "world": ["cognition", "core_variable", "iron_rules", ...],
            "gold_finger": ["external_form", "mechanism", "inner_core", ...],
            "characters": ["protagonist", "growth_path", "supporting", "rival"],
            "outline": ["starting_point", "core_conflict", "main_goal", ...],
            "positioning": ["channel", "category", "genres", "tags", "title", "intro"],
            "source_references": ["source_revision_ids", ...]
        }
    """
    content = content_json or {}
    mapping = {
        "world": [],
        "gold_finger": [],
        "characters": [],
        "outline": [],
        "positioning": [],
        "source_references": [],
    }

    # Stage-keyed format: {"category": {...}, "title": {...}, "intro": {...}, "world": {...}, ...}
    if isinstance(content, dict):
        for stage, stage_data in content.items():
            if not isinstance(stage_data, dict):
                continue

            if stage == "world":
                mapping["world"] = [k for k in stage_data.keys() if k not in ("fields", "text")]
                if "fields" in stage_data and isinstance(stage_data["fields"], dict):
                    mapping["world"].extend(stage_data["fields"].keys())
            elif stage == "gold_finger":
                mapping["gold_finger"] = [k for k in stage_data.keys() if k not in ("fields", "text")]
                if "fields" in stage_data and isinstance(stage_data["fields"], dict):
                    mapping["gold_finger"].extend(stage_data["fields"].keys())
            elif stage == "characters":
                mapping["characters"] = [k for k in stage_data.keys() if k not in ("fields", "text")]
                if "fields" in stage_data and isinstance(stage_data["fields"], dict):
                    mapping["characters"].extend(stage_data["fields"].keys())
            elif stage == "outline":
                mapping["outline"] = [k for k in stage_data.keys() if k not in ("fields", "text")]
                if "fields" in stage_data and isinstance(stage_data["fields"], dict):
                    mapping["outline"].extend(stage_data["fields"].keys())
            elif stage in ("category", "title", "intro"):
                mapping["positioning"].append(stage)

    # Deduplicate
    for key in mapping:
        mapping[key] = list(dict.fromkeys(mapping[key]))

    return mapping


class CASConflict(Exception):
    """Compare-and-swap precondition failed: caller view is stale."""


class ScopeError(Exception):
    """Ownership/scope violation: missing aggregate or cross-novel access."""


class ValidationError(Exception):
    """Domain/AI validation failure: nothing was written."""


class DriftError(CASConflict):
    """Pinned fingerprint (snapshot/context) drifted from live state."""


# ============================================================
# Base DAO helper
# ============================================================

async def _exec_sql(db, sql: str, params: tuple = ()) -> None:
    await db.execute(sql, params)


async def _fetch_one(db, sql: str, params: tuple = ()) -> Optional[Dict]:
    async with db.execute(sql, params) as cursor:
        row = await cursor.fetchone()
        return dict(row) if row else None


async def _fetch_all(db, sql: str, params: tuple = ()) -> List[Dict]:
    async with db.execute(sql, params) as cursor:
        return [dict(r) for r in await cursor.fetchall()]


# ============================================================
# CreationDraft service
# ============================================================

class CreationDraftService:
    @staticmethod
    async def create(user_id: str, title: str = "新作品构思") -> CreationDraft:
        draft = CreationDraft(user_id=user_id, title=title)
        db = await get_standalone_db()
        try:
            await db.execute(
                "INSERT INTO creation_drafts (id, user_id, title, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
                (draft.id, draft.user_id, draft.title, draft.created_at, draft.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return draft

    @staticmethod
    async def get(draft_id: str) -> Optional[CreationDraft]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM creation_drafts WHERE id=?", (draft_id,))
            if row:
                return CreationDraft(**row)
            return None
        finally:
            await db.close()

    @staticmethod
    async def list_by_user(user_id: str) -> List[CreationDraft]:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM creation_drafts WHERE user_id=? ORDER BY created_at DESC",
                (user_id,))
            return [CreationDraft(**r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def update(draft_id: str, **kwargs) -> Optional[CreationDraft]:
        if not kwargs:
            return await CreationDraftService.get(draft_id)
        set_clause = ", ".join(f"{k}=?" for k in kwargs)
        values = list(kwargs.values()) + [draft_id, now_iso()]
        db = await get_standalone_db()
        try:
            await db.execute(
                f"UPDATE creation_drafts SET {set_clause}, updated_at=? WHERE id=?",
                values[:-1] + [draft_id],
            )
            await db.commit()
            return await CreationDraftService.get(draft_id)
        finally:
            await db.close()

    @staticmethod
    async def abandon(draft_id: str) -> bool:
        draft = await CreationDraftService.get(draft_id)
        if not draft or draft.status.value != "ACTIVE":
            return False
        await CreationDraftService.update(draft_id, status="ABANDONED")
        return True

    @staticmethod
    async def complete(draft_id: str, novel_id: str) -> bool:
        """Mark draft as completed and record creation intent binding."""
        draft = await CreationDraftService.get(draft_id)
        if not draft:
            return False
        await CreationDraftService.update(draft_id, status="COMPLETED", completed_at=now_iso())
        # Update novel with creation intent
        db = await get_standalone_db()
        try:
            await db.execute(
                "UPDATE novels SET creation_draft_id=?, updated_at=? WHERE id=?",
                (draft_id, now_iso(), novel_id),
            )
            await db.commit()
        finally:
            await db.close()
        return True


# ============================================================
# Source & Revision service
# ============================================================

class SourceService:
    @staticmethod
    async def create(source_data: Source) -> Source:
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO sources (id, draft_id, source_type, raw_content, title,
                   description, status, authorship, schema_version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (source_data.id, source_data.draft_id, source_data.source_type.value,
                 source_data.raw_content, source_data.title, source_data.description,
                 source_data.status, source_data.authorship.value,
                 source_data.schema_version, source_data.created_at, source_data.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return source_data

    @staticmethod
    async def get(source_id: str) -> Optional[Source]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM sources WHERE id=?", (source_id,))
            if row:
                row["source_type"] = row.get("source_type", "INSPIRATION")
                row["authorship"] = row.get("authorship", "USER_AUTHORED")
                return Source(**row)
            return None
        finally:
            await db.close()

    @staticmethod
    async def list_by_draft(draft_id: str) -> List[Source]:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM sources WHERE draft_id=? ORDER BY created_at", (draft_id,))
            return [Source(**r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def remove(source_id: str) -> bool:
        src = await SourceService.get(source_id)
        if not src:
            return False
        db = await get_standalone_db()
        try:
            await db.execute(
                "UPDATE sources SET status='REMOVED', updated_at=? WHERE id=?",
                (now_iso(), source_id),
            )
            await db.commit()
        finally:
            await db.close()
        return True


class RevisionService:
    @staticmethod
    async def create_revision(source_id: str, content_json: Dict[str, Any],
                              authorship: Authorship = Authorship.USER_AUTHORED,
                              parent_ids: Optional[List[str]] = None,
                              branch: str = "main",
                              provenance: str = "",
                              input_manifest: str = "") -> SourceRevision:
        db = await get_standalone_db()
        try:
            # Get next revision number
            row = await _fetch_one(db,
                "SELECT COALESCE(MAX(revision_number),0) as max_rev FROM source_revisions WHERE source_id=?",
                (source_id,))
            next_num = (row["max_rev"] or 0) + 1

            content_hash = compute_hash(content_json)
            rev = SourceRevision(
                source_id=source_id,
                parent_revision_ids=parent_ids or [],
                branch_id=branch,
                revision_number=next_num,
                content_hash=content_hash,
                content_json=content_json,
                authorship=authorship,
                provenance=provenance,
                input_manifest=input_manifest,
            )
            await db.execute(
                """INSERT INTO source_revisions (id, source_id, parent_revision_ids, branch_id,
                   revision_number, schema_version, content_hash, content_json, authorship,
                   provenance, input_manifest, confirmation_status, freshness, selection_mode,
                   created_at, created_by)
                   VALUES (?, ?, ?, ?, ?, 'v1', ?, ?, ?, ?, ?, 'DRAFT', 'UNKNOWN', 'FOLLOW_CURRENT', ?, '')""",
                (rev.id, source_id, json.dumps(rev.parent_revision_ids), branch,
                 next_num, content_hash, json.dumps(content_json),
                 authorship.value, provenance, input_manifest,
                 rev.created_at),
            )
            await db.commit()

            # Invalidate freshness of dependents
            await FreshnessService.propagate_stale(source_id, rev.id)
            return rev
        finally:
            await db.close()

    @staticmethod
    async def get(revision_id: str) -> Optional[SourceRevision]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM source_revisions WHERE id=?", (revision_id,))
            if row:
                row["parent_revision_ids"] = json.loads(row.get("parent_revision_ids") or "[]")
                row["content_json"] = json.loads(row.get("content_json") or "{}")
                row["input_manifest"] = row.get("input_manifest", "")
                return SourceRevision(**row)
            return None
        finally:
            await db.close()

    @staticmethod
    async def list_by_source(source_id: str) -> List[SourceRevision]:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM source_revisions WHERE source_id=? ORDER BY revision_number",
                (source_id,))
            for r in rows:
                r["parent_revision_ids"] = json.loads(r.get("parent_revision_ids") or "[]")
                r["content_json"] = json.loads(r.get("content_json") or "{}")
            return [SourceRevision(**r) for r in rows]
        finally:
            await db.close()

    @staticmethod
    async def confirm(revision_id: str, scope: str = "",
                      expected_version: Optional[int] = None) -> Optional[SourceRevision]:
        """Confirm a revision (idempotent).

        Idempotent: confirming an already-CONFIRMED revision returns it.
        For head-of-source CAS (reject stale confirm), use confirm_cas().
        """
        rev = await RevisionService.get(revision_id)
        if not rev:
            return None
        if rev.confirmation_status == ConfirmationStatus.CONFIRMED:
            return rev  # Already confirmed, idempotent

        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                """UPDATE source_revisions SET confirmation_status='CONFIRMED',
                   confirmed_scope=?, confirmed_fingerprint=?
                   WHERE id=? AND confirmation_status='DRAFT'""",
                (scope, compute_fingerprint(rev.content_json), revision_id),
            )
            await db.commit()
            if cursor.rowcount == 0:
                # Lost a race with a concurrent confirmer: re-read final state.
                return await RevisionService.get(revision_id)
            return await RevisionService.get(revision_id)
        finally:
            await db.close()

    # Backward-compatible: historical callers catch
    # ``RevisionService.CASConflict``; identical to module-level CASConflict.
    class CASConflict(CASConflict):  # type: ignore[no-redef]
        """Raised when a compare-and-swap precondition fails."""

    @staticmethod
    async def confirm_cas(source_id: str, revision_id: str,
                          expected_head_revision_id: str,
                          scope: str = "") -> SourceRevision:
        """CAS-confirm the head revision of a source.

        Preconditions (all must hold, checked atomically in one transaction):
          1. target revision exists, belongs to source_id, is DRAFT;
          2. expected_head_revision_id == revision_id (caller confirmed what it saw);
          3. revision_id is still the head (max revision_number) of the source —
             i.e. nobody appended V(n+1) concurrently.
        Violation => CASConflict, nothing is written.
        """
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                row = await _fetch_one(
                    db, "SELECT * FROM source_revisions WHERE id=? AND source_id=?",
                    (revision_id, source_id))
                if not row:
                    raise RevisionService.CASConflict("target revision not found")
                if row["confirmation_status"] == "CONFIRMED":
                    raise RevisionService.CASConflict("already confirmed")
                if expected_head_revision_id != revision_id:
                    raise RevisionService.CASConflict(
                        "stale view: expected head != target")
                head = await _fetch_one(
                    db,
                    "SELECT id FROM source_revisions WHERE source_id=? "
                    "ORDER BY revision_number DESC LIMIT 1",
                    (source_id,))
                if not head or head["id"] != revision_id:
                    raise RevisionService.CASConflict(
                        "head moved: a newer revision exists")
                content = json.loads(row.get("content_json") or "{}")
                await db.execute(
                    """UPDATE source_revisions SET confirmation_status='CONFIRMED',
                       confirmed_scope=?, confirmed_fingerprint=?
                       WHERE id=? AND confirmation_status='DRAFT'""",
                    (scope, compute_fingerprint(content), revision_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
            row2 = await _fetch_one(
                db, "SELECT * FROM source_revisions WHERE id=?", (revision_id,))
            row2["parent_revision_ids"] = json.loads(row2.get("parent_revision_ids") or "[]")
            row2["content_json"] = json.loads(row2.get("content_json") or "{}")
            row2["input_manifest"] = row2.get("input_manifest", "")
            return SourceRevision(**row2)
        finally:
            await db.close()

    @staticmethod
    async def set_selection(revision_id: str, mode: SelectionMode) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                "UPDATE source_revisions SET selection_mode=? WHERE id=?",
                (mode.value, revision_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    @staticmethod
    async def set_selection_cas(revision_id: str, mode: SelectionMode,
                                expected_current_mode: str) -> bool:
        """CAS pin: only flips from the expected current selection mode."""
        if isinstance(mode, SelectionMode):
            mode = mode.value
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                "UPDATE source_revisions SET selection_mode=? WHERE id=? AND selection_mode=?",
                (mode, revision_id, expected_current_mode),
            )
            await db.commit()
            if (cur.rowcount or 0) == 0:
                exists = await _fetch_one(db,
                    "SELECT id FROM source_revisions WHERE id=?", (revision_id,))
                if not exists:
                    raise ScopeError(f"revision not found: {revision_id}")
                raise CASConflict(
                    f"selection moved: expected {expected_current_mode}")
            return True
        finally:
            await db.close()


# ============================================================
# Artifact & Revision service
# ============================================================

class ArtifactService:
    @staticmethod
    async def create(artifact_data) -> Any:
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO artifacts (id, draft_id, artifact_type, source_type, title,
                   description, status, authorship, schema_version, external_dependencies,
                   provenance, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'DRAFT', ?, 'v1', ?, ?, ?, ?)""",
                (artifact_data.id, artifact_data.draft_id, artifact_data.artifact_type.value,
                 artifact_data.source_type, artifact_data.title, artifact_data.description,
                 artifact_data.authorship.value, artifact_data.external_dependencies,
                 artifact_data.provenance, artifact_data.created_at, artifact_data.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return artifact_data

    @staticmethod
    async def get(artifact_id: str) -> Optional[Dict]:
        db = await get_standalone_db()
        try:
            return await _fetch_one(db, "SELECT * FROM artifacts WHERE id=?", (artifact_id,))
        finally:
            await db.close()

    @staticmethod
    async def list_by_draft(draft_id: str) -> List[Dict]:
        db = await get_standalone_db()
        try:
            return await _fetch_all(db,
                "SELECT * FROM artifacts WHERE draft_id=? ORDER BY created_at", (draft_id,))
        finally:
            await db.close()


class ArtifactRevisionService:
    @staticmethod
    async def create_revision(artifact_id: str, content_json: Dict[str, Any],
                              authorship: Authorship = Authorship.AI_GENERATED,
                              parent_ids: Optional[List[str]] = None,
                              provenance: str = "") -> ArtifactRevision:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db,
                "SELECT COALESCE(MAX(revision_number),0) as max_rev FROM artifact_revisions WHERE artifact_id=?",
                (artifact_id,))
            next_num = (row["max_rev"] or 0) + 1
            content_hash = compute_hash(content_json)
            rev = ArtifactRevision(
                artifact_id=artifact_id,
                parent_revision_ids=parent_ids or [],
                revision_number=next_num,
                content_hash=content_hash,
                content_json=content_json,
                authorship=authorship,
                provenance=provenance,
            )
            await db.execute(
                """INSERT INTO artifact_revisions (id, artifact_id, parent_revision_ids,
                   branch_id, revision_number, schema_version, content_hash, content_json,
                   authorship, provenance, input_manifest, created_at, created_by)
                   VALUES (?, ?, ?, 'main', ?, 'v1', ?, ?, ?, ?, '', ?, '')""",
                (rev.id, artifact_id, json.dumps(rev.parent_revision_ids), next_num,
                 content_hash, json.dumps(content_json), authorship.value,
                 provenance, rev.created_at),
            )
            await db.commit()
            return rev
        finally:
            await db.close()

    @staticmethod
    async def get(revision_id: str) -> Optional[ArtifactRevision]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM artifact_revisions WHERE id=?", (revision_id,))
            if row:
                row["parent_revision_ids"] = json.loads(row.get("parent_revision_ids") or "[]")
                row["content_json"] = json.loads(row.get("content_json") or "{}")
                return ArtifactRevision(**row)
            return None
        finally:
            await db.close()


# ============================================================
# ProcessingRun service
# ============================================================

class ProcessingRunService:
    @staticmethod
    async def create(run_data: ProcessingRun) -> ProcessingRun:
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO processing_runs (id, draft_id, logical_operation_id,
                   operation_type, input_revision_ids, input_artifact_ids, reference_ids,
                   selected_scopes, actual_input_manifest, prompt_version, schema_version,
                   model_provider, model_name, sampling_params, tool_configuration,
                   retrieval_result_hashes, external_evidence_hashes, status,
                   fencing_token, operation_epoch, idempotency_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'v1', ?, ?, ?, ?, ?, ?, 'QUEUED', ?, 0, ?, ?)""",
                (run_data.id, run_data.draft_id, run_data.logical_operation_id,
                 run_data.operation_type,
                 json.dumps(run_data.input_revision_ids),
                 json.dumps(run_data.input_artifact_ids),
                 json.dumps(run_data.reference_ids),
                 json.dumps(run_data.selected_scopes),
                 json.dumps(run_data.actual_input_manifest),
                 run_data.prompt_version,
                 run_data.model_provider, run_data.model_name,
                 json.dumps(run_data.sampling_params),
                 json.dumps(run_data.tool_configuration),
                 json.dumps(run_data.retrieval_result_hashes),
                 json.dumps(run_data.external_evidence_hashes),
                 run_data.fencing_token, run_data.idempotency_key,
                 run_data.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return run_data

    @staticmethod
    async def get(run_id: str) -> Optional[Dict]:
        db = await get_standalone_db()
        try:
            return await _fetch_one(db, "SELECT * FROM processing_runs WHERE id=?", (run_id,))
        finally:
            await db.close()

    @staticmethod
    async def update_status(run_id: str, status: ProcessingStatus,
                            fencing_token: str = "", epoch: int = 0) -> bool:
        """Update with fencing check."""
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE processing_runs SET status=?, fencing_token=?, operation_epoch=?,
                   started_at=CASE WHEN status='QUEUED' THEN ? ELSE started_at END
                   WHERE id=? AND (fencing_token=? OR status='QUEUED')""",
                (status.value, fencing_token, epoch, now_iso(), run_id, fencing_token),
            )
            await db.commit()
            return (await db.execute("SELECT changes()").fetchone())[0] > 0
        finally:
            await db.close()

    @staticmethod
    async def complete(run_id: str, output_rev_id: Optional[str] = None,
                       output_art_rev_id: Optional[str] = None) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE processing_runs SET status='COMPLETED',
                   completed_at=?, output_revision_id=?, output_artifact_revision_id=?
                   WHERE id=? AND status IN ('RUNNING','QUEUED')""",
                (now_iso(), output_rev_id, output_art_rev_id, run_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    @staticmethod
    async def fail(run_id: str, error: str) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE processing_runs SET status='FAILED_RETRYABLE',
                   completed_at=?, errors=? WHERE id=? AND status='RUNNING'""",
                (now_iso(), error[:500], run_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()


# ============================================================
# Reference / DAG service
# ============================================================

class ReferenceService:
    # NOTE: table is `source_references` ("references" is a SQLite reserved
    # word and can never be used as a bare identifier).
    TABLE = "source_references"

    @staticmethod
    async def create(ref: Reference) -> Reference:
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO source_references (id, source_id, artifact_id, revision_id,
                   target_processing_id, target_revision_id, dependency_type,
                   normalized_scope, scope_fingerprint, content_fingerprint,
                   provenance_reason, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (ref.id, ref.source_id, ref.artifact_id, ref.revision_id,
                 ref.target_processing_id, ref.target_revision_id,
                 ref.dependency_type.value, ref.normalized_scope,
                 ref.scope_fingerprint, ref.content_fingerprint,
                 ref.provenance_reason, ref.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return ref

    @staticmethod
    async def list_for_revision(revision_id: str) -> List[Reference]:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM source_references WHERE revision_id=?", (revision_id,))
            refs = []
            for r in rows:
                r["dependency_type"] = r.get("dependency_type", "HARD_DEPENDENCY")
                refs.append(Reference(**r))
            return refs
        finally:
            await db.close()

    @staticmethod
    async def list_references_for_source_set(source_set_id: str) -> List[Reference]:
        """Get all references that are part of a source set's dependency closure."""
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db, """
                SELECT DISTINCT r.* FROM source_references r
                JOIN source_set_memberships sm ON r.revision_id = sm.selected_revision_id
                WHERE sm.source_set_id = ? AND sm.active = 1
            """, (source_set_id,))
            refs = []
            for r in rows:
                r["dependency_type"] = r.get("dependency_type", "HARD_DEPENDENCY")
                refs.append(Reference(**r))
            return refs
        finally:
            await db.close()

    @staticmethod
    async def detect_cycle(graph: Dict[str, List[str]]) -> bool:
        """Detect cycle in adjacency list representation. Returns True if cycle exists."""
        visited: Set[str] = set()
        rec_stack: Set[str] = set()

        def dfs(node: str) -> bool:
            visited.add(node)
            rec_stack.add(node)
            for neighbor in graph.get(node, []):
                if neighbor not in visited:
                    if dfs(neighbor):
                        return True
                elif neighbor in rec_stack:
                    return True
            rec_stack.discard(node)
            return False

        for node in graph:
            if node not in visited:
                if dfs(node):
                    return True
        return False

    @staticmethod
    async def get_dependency_closure(revision_id: str, depth: int = 10) -> Set[str]:
        """Get transitive dependency closure for a revision."""
        db = await get_standalone_db()
        try:
            closure: Set[str] = {revision_id}
            queue: List[str] = [revision_id]
            visited: Set[str] = {revision_id}

            while queue and depth > 0:
                current = queue.pop(0)
                rows = await _fetch_all(db,
                    "SELECT revision_id, target_revision_id FROM source_references WHERE revision_id=?",
                    (current,))
                for row in rows:
                    target = row.get("target_revision_id")
                    if target and target not in visited:
                        visited.add(target)
                        closure.add(target)
                        queue.append(target)
                depth -= 1

            return closure
        finally:
            await db.close()


# ============================================================
# Freshness service
# ============================================================

class FreshnessService:
    @staticmethod
    async def recompute_for_source_set(source_set_id: str) -> Dict[str, str]:
        """Recompute freshness for all revisions in a source set. Returns {rev_id: status}.

        Semantics (negative paths enforced):
        - Only HARD_DEPENDENCY edges participate. REFERENCE_ONLY never forces STALE.
        - A revision currently RECOMPUTING is never flipped to FRESH by recompute
          (only the owning worker may mark it FRESH on completion).
        - Unresolvable references (target missing) => STALE, never FRESH.
        - PINNED_HISTORICAL memberships keep their selected_revision_id; recompute
          only updates the freshness label of the pinned revision itself.
        """
        db = await get_standalone_db()
        try:
            return await FreshnessService._recompute_on_db(db, source_set_id, commit=True)
        finally:
            await db.close()

    @staticmethod
    async def _recompute_on_db(db, source_set_id: str, commit: bool = True) -> Dict[str, str]:
        rows = await _fetch_all(db,
            "SELECT source_id, selected_revision_id, selection_mode "
            "FROM source_set_memberships "
            "WHERE source_set_id=? AND active=1", (source_set_id,))

        results = {}
        for row in rows:
            rev_id = row["selected_revision_id"]
            mode = row.get("selection_mode") or "FOLLOW_CURRENT"
            cur = await _fetch_one(db,
                "SELECT freshness FROM source_revisions WHERE id=?", (rev_id,))
            if not cur:
                results[rev_id] = "UNKNOWN"
                continue
            if cur.get("freshness") == "RECOMPUTING":
                # Owned by a running worker: do not touch.
                results[rev_id] = "RECOMPUTING"
                continue
            ref_rows = await _fetch_all(db,
                """SELECT r.content_fingerprint, r.target_revision_id,
                          sr.content_hash AS target_hash
                   FROM source_references r
                   LEFT JOIN source_revisions sr ON sr.id = r.target_revision_id
                   WHERE r.revision_id = ? AND r.dependency_type='HARD_DEPENDENCY'""",
                (rev_id,))

            stale = False
            for ref_row in ref_rows:
                if ref_row.get("target_hash") is None:
                    stale = True  # unresolvable => conservative STALE
                    break
                if ref_row["content_fingerprint"] != ref_row["target_hash"]:
                    stale = True
                    break

            if not stale and mode == "FOLLOW_CURRENT":
                # FOLLOW_CURRENT tracks the confirmed head: a newer CONFIRMED
                # revision means downstream built on the old selection is STALE
                # (signal to re-run; never auto-drift the selection itself).
                head = await _fetch_one(db,
                    """SELECT id FROM source_revisions
                       WHERE source_id=? AND confirmation_status='CONFIRMED'
                       ORDER BY revision_number DESC LIMIT 1""",
                    (row["source_id"],))
                if head and head["id"] != rev_id:
                    stale = True
            # PINNED_HISTORICAL: never STALE for head-movement reasons; only
            # its own hard-dependency fingerprint mismatch can mark it STALE.

            new_status = "STALE" if stale else "FRESH"
            results[rev_id] = new_status
            await db.execute(
                "UPDATE source_revisions SET freshness=? WHERE id=?",
                (new_status, rev_id),
            )

        if commit:
            await db.commit()
        return results

    @staticmethod
    async def mark_recomputing(revision_id: str) -> bool:
        """Mark a revision RECOMPUTING (worker lease start). Idempotent."""
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "UPDATE source_revisions SET freshness='RECOMPUTING' "
                "WHERE id=? AND freshness != 'RECOMPUTING'",
                (revision_id,),
            )
            await db.commit()
            return cursor.rowcount >= 0
        finally:
            await db.close()

    @staticmethod
    async def propagate_stale(source_id: str, changed_revision_id: str) -> None:
        """Mark all downstream revisions as STALE when an upstream revision changes."""
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE source_revisions SET freshness='STALE'
                   WHERE id IN (
                       SELECT DISTINCT r.target_revision_id FROM source_references r
                       WHERE r.revision_id IN (
                           SELECT id FROM source_revisions WHERE source_id=?
                       ) AND r.dependency_type='HARD_DEPENDENCY'
                   )""",
                (source_id,),
            )
            await db.commit()
        finally:
            await db.close()


# ============================================================
# SourceSet service
# ============================================================

class SourceSetService:
    @staticmethod
    async def create(draft_id: str, name: str = "默认来源集") -> SourceSet:
        ss = SourceSet(draft_id=draft_id, name=name)
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO source_sets (id, draft_id, generation, name, status, created_at, updated_at)
                   VALUES (?, ?, 1, ?, 'ACTIVE', ?, ?)""",
                (ss.id, draft_id, name, ss.created_at, ss.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return ss

    @staticmethod
    async def get(source_set_id: str) -> Optional[SourceSet]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM source_sets WHERE id=?", (source_set_id,))
            if not row:
                return None
            ss = SourceSet(**row)
            # Load memberships
            mem_rows = await _fetch_all(db,
                """SELECT * FROM source_set_memberships
                   WHERE source_set_id=? ORDER BY added_at""", (source_set_id,))
            for m in mem_rows:
                ss.memberships.append(SourceSetMembership(**m))
            return ss
        finally:
            await db.close()

    @staticmethod
    async def add_source(source_set_id: str, source_id: str, revision_id: str,
                         mode: SelectionMode = SelectionMode.FOLLOW_CURRENT,
                         scope: str = "") -> SourceSetMembership:
        # Coerce plain strings (API/test callers) to the enum.
        if isinstance(mode, str):
            mode = SelectionMode(mode)
        ss = await SourceSetService.get(source_set_id)
        if not ss:
            raise ValueError(f"SourceSet not found: {source_set_id}")
        # Increment generation
        db = await get_standalone_db()
        try:
            await db.execute(
                "UPDATE source_sets SET generation=generation+1, updated_at=? WHERE id=?",
                (now_iso(), source_set_id),
            )
            membership = ss.add_membership(source_id, revision_id, mode, scope)
            await db.execute(
                """INSERT INTO source_set_memberships (id, source_set_id, source_id,
                   selected_revision_id, selection_mode, active, added_at, scope,
                   confirmation_fingerprint)
                   VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (membership.id, source_set_id, source_id, revision_id,
                 mode.value, membership.added_at, scope, membership.confirmation_fingerprint),
            )
            await db.commit()
            return membership
        finally:
            await db.close()

    @staticmethod
    async def remove_source(source_set_id: str, source_id: str) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE source_set_memberships SET active=0, removed_at=?
                   WHERE source_set_id=? AND source_id=? AND active=1""",
                (now_iso(), source_set_id, source_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    @staticmethod
    async def pin_revision(source_set_id: str, source_id: str, revision_id: str) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE source_set_memberships SET selection_mode='PINNED_HISTORICAL'
                   WHERE source_set_id=? AND source_id=?""",
                (source_set_id, source_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    @staticmethod
    async def pin_revision_cas(source_set_id: str, source_id: str,
                               expected_generation: int) -> int:
        """Pin with CAS on SourceSet generation + bump generation (pin changes build set)."""
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await _fetch_one(db,
                    "SELECT generation FROM source_sets WHERE id=?", (source_set_id,))
                if not cur:
                    raise ScopeError(f"source_set not found: {source_set_id}")
                if int(cur["generation"]) != int(expected_generation):
                    raise CASConflict(
                        f"source_set generation moved: expected {expected_generation}, "
                        f"now {cur['generation']}")
                await db.execute(
                    """UPDATE source_set_memberships SET selection_mode='PINNED_HISTORICAL'
                       WHERE source_set_id=? AND source_id=? AND active=1""",
                    (source_set_id, source_id),
                )
                await db.execute(
                    "UPDATE source_sets SET generation=generation+1, updated_at=? WHERE id=?",
                    (now_iso(), source_set_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return expected_generation + 1

    @staticmethod
    async def reselect_revision(source_set_id: str, source_id: str, revision_id: str,
                                expected_generation: int,
                                mode: SelectionMode = SelectionMode.FOLLOW_CURRENT,
                                scope: str = "") -> int:
        """Restore historical selection as a NEW membership row (§104 recover).

        Old row is deactivated (history preserved), new row inserted,
        generation+1 — all under CAS on expected generation.
        """
        if isinstance(mode, str):
            mode = SelectionMode(mode)
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await _fetch_one(db,
                    "SELECT generation FROM source_sets WHERE id=?", (source_set_id,))
                if not cur:
                    raise ScopeError(f"source_set not found: {source_set_id}")
                if int(cur["generation"]) != int(expected_generation):
                    raise CASConflict(
                        f"source_set generation moved: expected {expected_generation}, "
                        f"now {cur['generation']}")
                rev = await _fetch_one(db,
                    "SELECT id FROM source_revisions WHERE id=?", (revision_id,))
                if not rev:
                    raise ScopeError(f"revision not found: {revision_id}")
                await db.execute(
                    """UPDATE source_set_memberships SET active=0, removed_at=?
                       WHERE source_set_id=? AND source_id=? AND active=1""",
                    (now_iso(), source_set_id, source_id),
                )
                membership = SourceSetMembership(
                    source_set_id=source_set_id, source_id=source_id,
                    selected_revision_id=revision_id, selection_mode=mode, scope=scope,
                )
                await db.execute(
                    """INSERT INTO source_set_memberships (id, source_set_id, source_id,
                       selected_revision_id, selection_mode, active, added_at, scope,
                       confirmation_fingerprint)
                       VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                    (membership.id, source_set_id, source_id, revision_id,
                     mode.value, membership.added_at, scope,
                     membership.confirmation_fingerprint),
                )
                await db.execute(
                    "UPDATE source_sets SET generation=generation+1, updated_at=? WHERE id=?",
                    (now_iso(), source_set_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return expected_generation + 1


# ============================================================
# Conflict Check & Integration Decision
# ============================================================

class ConflictCheckService:
    @staticmethod
    async def create_check(draft_id: str, snapshot_id: Optional[str] = None,
                           input_fingerprint: str = "") -> ConflictCheck:
        check = ConflictCheck(
            draft_id=draft_id,
            snapshot_id=snapshot_id,
            input_fingerprint=input_fingerprint or generate_id(),
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO conflict_checks (id, draft_id, snapshot_id, check_type,
                   status, input_fingerprint, created_at)
                   VALUES (?, ?, ?, 'FULL', 'RUNNING', ?, ?)""",
                (check.id, draft_id, snapshot_id, check.input_fingerprint, check.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return check

    @staticmethod
    async def add_conflict(check_id: str, severity: ConflictSeverity,
                           description: str, affected_scope: str = "",
                           source_a_rev: Optional[str] = None,
                           source_b_rev: Optional[str] = None) -> ConflictResult:
        conflict = ConflictResult(
            conflict_check_id=check_id,
            severity=severity,
            description=description,
            affected_scope=affected_scope,
            source_a_revision_id=source_a_rev,
            source_b_revision_id=source_b_rev,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO conflict_results (id, conflict_check_id, conflict_type,
                   severity, description, affected_scope, source_a_revision_id,
                   source_b_revision_id, status, created_at)
                   VALUES (?, ?, '', ?, ?, ?, ?, ?, 'UNRESOLVED', ?)""",
                (conflict.id, check_id, severity.value, description, affected_scope,
                 source_a_rev, source_b_rev, conflict.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return conflict

    @staticmethod
    async def complete(check_id: str, result_summary: str = "") -> ConflictCheck:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE conflict_checks SET status='COMPLETED', result_summary=?,
                   completed_at=? WHERE id=?""",
                (result_summary, now_iso(), check_id),
            )
            await db.commit()
        finally:
            await db.close()
        return await ConflictCheckService.get(check_id)

    @staticmethod
    async def get(check_id: str) -> Optional[ConflictCheck]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM conflict_checks WHERE id=?", (check_id,))
            if not row:
                return None
            conflicts = await _fetch_all(db,
                "SELECT * FROM conflict_results WHERE conflict_check_id=?", (check_id,))
            decisions = await _fetch_all(db,
                "SELECT * FROM integration_decisions WHERE conflict_check_id=?", (check_id,))
            check = ConflictCheck(**row)
            check.conflicts = [ConflictResult(**c) for c in conflicts]
            for d in decisions:
                d["source_revision_refs"] = json.loads(d.get("source_revision_refs") or "[]")
            check.decisions = [IntegrationDecision(**d) for d in decisions]
            return check
        finally:
            await db.close()


class IntegrationDecisionService:
    @staticmethod
    async def create(decision_data: IntegrationDecision) -> IntegrationDecision:
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                # CAS: only an UNRESOLVED conflict can receive a decision.
                # A second concurrent decider loses with CASConflict (no silent overwrite).
                cur = await _fetch_one(db,
                    "SELECT status FROM conflict_results WHERE id=?",
                    (decision_data.conflict_id,))
                if not cur:
                    raise ScopeError(f"conflict not found: {decision_data.conflict_id}")
                if cur["status"] != "UNRESOLVED":
                    raise CASConflict(
                        f"conflict {decision_data.conflict_id} already {cur['status']}")
                await db.execute(
                    """INSERT INTO integration_decisions (id, conflict_id, conflict_check_id,
                       snapshot_build_fingerprint, selected_outcome, affected_scope,
                       user_action, source_revision_refs, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (decision_data.id, decision_data.conflict_id,
                     decision_data.conflict_check_id,
                     decision_data.snapshot_build_fingerprint,
                     decision_data.selected_outcome, decision_data.affected_scope,
                     decision_data.user_action,
                     json.dumps(decision_data.source_revision_refs),
                     decision_data.created_at),
                )
                # Update conflict status
                await db.execute(
                    "UPDATE conflict_results SET status='RESOLVED', resolved_at=? WHERE id=?",
                    (now_iso(), decision_data.conflict_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return decision_data


# ============================================================
# Integration Snapshot service
# ============================================================

class SnapshotService:
    @staticmethod
    async def create(snapshot_data: IntegrationSnapshot,
                     expected_source_set_generation: Optional[int] = None,
                     ) -> IntegrationSnapshot:
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                verified_gen: Optional[int] = None
                if expected_source_set_generation is not None:
                    cur = await _fetch_one(db,
                        "SELECT generation FROM source_sets WHERE id=?",
                        (snapshot_data.source_set_id,))
                    if not cur:
                        raise ScopeError(
                            f"source_set not found: {snapshot_data.source_set_id}")
                    if int(cur["generation"]) != int(expected_source_set_generation):
                        raise CASConflict(
                            f"source_set generation moved: expected "
                            f"{expected_source_set_generation}, now {cur['generation']}")
                    # Store the verified live generation, never a client claim.
                    verified_gen = int(cur["generation"])
                    snapshot_data.source_set_generation = verified_gen
                await db.execute(
                    """INSERT INTO integration_snapshots
                       (id, draft_id, source_set_generation, source_set_id,
                        build_set_fingerprint, revision_set, dependency_closure,
                        hard_dependencies, reference_only_deps, scopes, fingerprints,
                        integration_decisions, final_result_json, final_content_hash,
                        schema_version, status, content, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'v1', 'CURRENT', ?, ?)""",
                    (snapshot_data.id, snapshot_data.draft_id,
                     snapshot_data.source_set_generation, snapshot_data.source_set_id,
                     snapshot_data.build_set_fingerprint,
                     json.dumps(snapshot_data.revision_set),
                     json.dumps(snapshot_data.dependency_closure),
                     json.dumps(snapshot_data.hard_dependencies),
                     json.dumps(snapshot_data.reference_only_deps),
                     json.dumps(snapshot_data.scopes),
                     json.dumps(snapshot_data.fingerprints),
                     json.dumps(snapshot_data.integration_decisions),
                     json.dumps(snapshot_data.final_result_json),
                     snapshot_data.final_content_hash,
                     snapshot_data.content, snapshot_data.created_at),
                )
                # Update source_set snapshot reference
                await db.execute(
                    "UPDATE source_sets SET snapshot_id=? WHERE id=?",
                    (snapshot_data.id, snapshot_data.source_set_id),
                )
                # Mark previous CURRENT snapshots as OUTDATED (status-only:
                # allowed by trg_snap_no_content_update)
                await db.execute(
                    "UPDATE integration_snapshots SET status='OUTDATED' WHERE draft_id=? AND status='CURRENT' AND id!=?",
                    (snapshot_data.draft_id, snapshot_data.id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return snapshot_data

    @staticmethod
    async def get(snapshot_id: str) -> Optional[IntegrationSnapshot]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM integration_snapshots WHERE id=?", (snapshot_id,))
            if not row:
                return None
            row["revision_set"] = json.loads(row.get("revision_set") or "[]")
            row["dependency_closure"] = json.loads(row.get("dependency_closure") or "{}")
            row["hard_dependencies"] = json.loads(row.get("hard_dependencies") or "[]")
            row["reference_only_deps"] = json.loads(row.get("reference_only_deps") or "[]")
            row["scopes"] = json.loads(row.get("scopes") or "[]")
            row["fingerprints"] = json.loads(row.get("fingerprints") or "{}")
            row["integration_decisions"] = json.loads(row.get("integration_decisions") or "[]")
            row["final_result_json"] = json.loads(row.get("final_result_json") or "{}")
            return IntegrationSnapshot(**row)
        finally:
            await db.close()

    @staticmethod
    async def get_current(draft_id: str) -> Optional[IntegrationSnapshot]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db,
                "SELECT * FROM integration_snapshots WHERE draft_id=? AND status='CURRENT' ORDER BY created_at DESC LIMIT 1",
                (draft_id,))
            if not row:
                return None
            row["revision_set"] = json.loads(row.get("revision_set") or "[]")
            row["dependency_closure"] = json.loads(row.get("dependency_closure") or "{}")
            row["hard_dependencies"] = json.loads(row.get("hard_dependencies") or "[]")
            row["reference_only_deps"] = json.loads(row.get("reference_only_deps") or "[]")
            row["scopes"] = json.loads(row.get("scopes") or "[]")
            row["fingerprints"] = json.loads(row.get("fingerprints") or "{}")
            row["integration_decisions"] = json.loads(row.get("integration_decisions") or "[]")
            row["final_result_json"] = json.loads(row.get("final_result_json") or "{}")
            return IntegrationSnapshot(**row)
        finally:
            await db.close()


# ============================================================
# Incubation service
# ============================================================

class IncubationService:
    @staticmethod
    async def create_branch(draft_id: str, snapshot_id: str,
                            input_snapshot_hash: str = "",
                            name: str = "孵化分支") -> IncubationBranch:
        branch = IncubationBranch(
            draft_id=draft_id,
            snapshot_id=snapshot_id,
            input_snapshot_hash=input_snapshot_hash or compute_hash({"snapshot_id": snapshot_id}),
            name=name,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO incubation_branches (id, draft_id, snapshot_id,
                   input_snapshot_hash, name, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?)""",
                (branch.id, draft_id, snapshot_id, branch.input_snapshot_hash,
                 branch.name, branch.created_at, branch.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return branch

    @staticmethod
    async def get_branch(branch_id: str) -> Optional[IncubationBranch]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM incubation_branches WHERE id=?", (branch_id,))
            if not row:
                return None
            branch = IncubationBranch(**row)
            # Load revisions
            rev_rows = await _fetch_all(db,
                "SELECT * FROM incubation_revisions WHERE branch_id=? ORDER BY revision_number",
                (branch_id,))
            for r in rev_rows:
                r["parent_revision_ids"] = json.loads(r.get("parent_revision_ids") or "[]")
                r["content_json"] = json.loads(r.get("content_json") or "{}")
                r["input_manifest"] = r.get("input_manifest", "")
                r["decision_remove_ids"] = json.loads(r.get("decision_remove_ids") or "[]")
                branch.revisions.append(IncubationRevision(**r))
            # Load final
            final_row = await _fetch_one(db,
                "SELECT * FROM incubation_finals WHERE branch_id=?", (branch_id,))
            if final_row:
                final_row["content_json"] = json.loads(final_row.get("content_json") or "{}")
                final_row["materialization_map"] = json.loads(final_row.get("materialization_map") or "{}")
                final_row["canonicalization_result"] = json.loads(final_row.get("canonicalization_result") or "{}")
                branch.final = IncubationFinal(**final_row)
            return branch
        finally:
            await db.close()

    @staticmethod
    async def get_final(final_id: str) -> Optional[IncubationFinal]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM incubation_finals WHERE id=?", (final_id,))
            if not row:
                return None
            row["content_json"] = json.loads(row.get("content_json") or "{}")
            row["materialization_map"] = json.loads(row.get("materialization_map") or "{}")
            row["canonicalization_result"] = json.loads(row.get("canonicalization_result") or "{}")
            # Load branch info for draft_id
            branch_row = await _fetch_one(db, "SELECT draft_id FROM incubation_branches WHERE id=?", (row.get("branch_id"),))
            if branch_row:
                row["branch"] = type("Branch", (), {"draft_id": branch_row["draft_id"]})()
            return IncubationFinal(**row)
        finally:
            await db.close()

    @staticmethod
    async def create_revision(branch_id: str, content_json: Dict[str, Any],
                              authorship: Authorship = Authorship.USER_AUTHORED,
                              parent_ids: Optional[List[str]] = None,
                              provenance: str = "",
                              decision_remove_ids: Optional[List[str]] = None) -> IncubationRevision:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db,
                "SELECT COALESCE(MAX(revision_number),0) as max_rev FROM incubation_revisions WHERE branch_id=?",
                (branch_id,))
            next_num = (row["max_rev"] or 0) + 1
            content_hash = compute_hash(content_json)
            rev = IncubationRevision(
                branch_id=branch_id,
                parent_revision_ids=parent_ids or [],
                revision_number=next_num,
                content_hash=content_hash,
                content_json=content_json,
                authorship=authorship,
                provenance=provenance,
                decision_remove_ids=decision_remove_ids or [],
            )
            await db.execute(
                """INSERT INTO incubation_revisions (id, branch_id, parent_revision_ids,
                   branch_tag, revision_number, schema_version, content_hash, content_json,
                   authorship, provenance, input_manifest, decision_remove_ids, created_at, created_by)
                   VALUES (?, ?, ?, '', ?, 'v1', ?, ?, ?, ?, '', ?, ?, '')""",
                (rev.id, branch_id, json.dumps(rev.parent_revision_ids), next_num,
                 content_hash, json.dumps(content_json), authorship.value,
                 provenance, json.dumps(decision_remove_ids or []), rev.created_at),
            )
            await db.commit()
            return rev
        finally:
            await db.close()

    @staticmethod
    async def finalize(branch_id: str, revision_id: str, snapshot_id: str,
                       input_snapshot_hash: str, content_json: Dict[str, Any],
                       expected_revision: Optional[str] = None,
                       expected_version: Optional[int] = None) -> Optional[IncubationFinal]:
        """CAS-finalize: one-time transition per branch.

        Returns the final on success, None on any conflict:
        - branch missing / already finalized (second attempt never overwrites);
        - expected_revision mismatch (caller finalized a stale view).
        The UNIQUE(branch_id) constraint + single transaction make concurrent
        double-finalize resolve to exactly one winner.
        """
        branch = await IncubationService.get_branch(branch_id)
        if not branch:
            return None
        if branch.final:
            # Already finalized: refuse (never overwrite, never duplicate).
            return None
        if expected_revision:
            latest = branch.revisions[-1].id if branch.revisions else None
            if latest != expected_revision or revision_id != expected_revision:
                return None

        content_hash = compute_hash(content_json)
        final = IncubationFinal(
            branch_id=branch_id,
            revision_id=revision_id,
            snapshot_id=snapshot_id,
            input_snapshot_hash=input_snapshot_hash,
            content_hash=content_hash,
            content_json=content_json,
            expected_revision=expected_revision,
            expected_current_version=expected_version,
        )

        # Build initial materialization map from content_json
        # This maps incubation content keys to expected novel entity types
        materialization_map = _build_materialization_map(content_json)

        db = await get_standalone_db()
        try:
            # CAS: only insert if no final exists (single transaction: either
            # both the final row and the branch COMPLETED flag land, or neither).
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """INSERT INTO incubation_finals (id, branch_id, revision_id, snapshot_id,
                       input_snapshot_hash, content_hash, content_json, materialization_map,
                       canonicalization_result, authorship, finalized_at,
                       expected_revision, expected_current_version)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)""",
                    (final.id, branch_id, revision_id, snapshot_id,
                     input_snapshot_hash, content_hash,
                     json.dumps(content_json),
                     json.dumps(materialization_map),
                     final.authorship.value, final.finalized_at,
                     expected_revision or "", expected_version or 0),
                )
                # Update branch status
                await db.execute(
                    """UPDATE incubation_branches SET status='COMPLETED', updated_at=?
                       WHERE id=? AND status='ACTIVE'""",
                    (now_iso(), branch_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
            return final
        except Exception as e:
            logger.warning(f"[Incubation] Finalize CAS failed for branch {branch_id}: {e}")
            return None
        finally:
            await db.close()


# ============================================================
# Canonicalization service
# ============================================================

class CanonicalizationService:
    @staticmethod
    async def create_alignment(draft_id: str, source_entity_ids: List[str],
                                alignment_type: str = "MATCHED",
                                decision: str = "") -> EntityAlignment:
        align = EntityAlignment(
            draft_id=draft_id,
            source_entity_ids=source_entity_ids,
            alignment_type=alignment_type,
            decision=decision,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO entity_alignments (id, draft_id, source_entity_ids,
                   canonical_entity_id, alignment_status, alignment_type, decision, created_at)
                   VALUES (?, ?, ?, NULL, 'SUGGESTED', ?, ?, ?)""",
                (align.id, draft_id, json.dumps(source_entity_ids),
                 alignment_type, decision, align.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return align

    @staticmethod
    async def create_mapping(draft_id: str, incubation_node_id: str,
                              entity_type: str,
                              mapping_status: MappingStatus = MappingStatus.PENDING,
                              mapping_details: Optional[Dict] = None) -> MaterializationMap:
        mmap = MaterializationMap(
            draft_id=draft_id,
            incubation_node_id=incubation_node_id,
            incubation_entity_type=entity_type,
            mapping_status=mapping_status,
            mapping_details=mapping_details or {},
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO materialization_maps (id, draft_id, incubation_node_id,
                   incubation_entity_type, mapping_status, mapping_details, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (mmap.id, draft_id, incubation_node_id, entity_type,
                 mapping_status.value, json.dumps(mapping_details or {}),
                 mmap.created_at, mmap.updated_at),
            )
            await db.commit()
        finally:
            await db.close()
        return mmap

    @staticmethod
    async def decide_alignment(alignment_id: str, expected_status: str = "SUGGESTED",
                               new_status: str = "CONFIRMED",
                               canonical_entity_id: Optional[str] = None,
                               decision: str = "", actor: str = "") -> Dict[str, Any]:
        """User confirms/rejects an AI-suggested alignment (CAS on expected status).

        MERGED/SPLIT suggested by AI only take effect through this user decision.
        Stale expected_status => CASConflict, nothing written.
        """
        if new_status not in ("CONFIRMED", "REJECTED"):
            raise ValidationError(f"illegal alignment resolution: {new_status}")
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                row = await _fetch_one(db,
                    "SELECT * FROM entity_alignments WHERE id=?", (alignment_id,))
                if not row:
                    raise ScopeError(f"alignment not found: {alignment_id}")
                if row["alignment_status"] != expected_status:
                    raise CASConflict(
                        f"alignment status moved: expected {expected_status}, "
                        f"now {row['alignment_status']}")
                await db.execute(
                    """UPDATE entity_alignments SET alignment_status=?, canonical_entity_id=?,
                       decision=?, finalized_at=? WHERE id=?""",
                    (new_status,
                     canonical_entity_id if canonical_entity_id is not None
                     else row["canonical_entity_id"],
                     decision or row["decision"], now_iso(), alignment_id),
                )
                await db.execute(
                    """INSERT INTO events (id, aggregate_id, aggregate_type, aggregate_version,
                       sequence, action, before_state, after_state, actor, created_at)
                       VALUES (?, ?, 'entity_alignment',
                        COALESCE((SELECT MAX(aggregate_version) FROM events
                                  WHERE aggregate_id=? AND aggregate_type='entity_alignment'),0)+1,
                        COALESCE((SELECT MAX(sequence) FROM events
                                  WHERE aggregate_id=? AND aggregate_type='entity_alignment'),0)+1,
                        'ALIGN_DECIDED', ?, ?, ?, ?)""",
                    (generate_id(), alignment_id, alignment_id, alignment_id,
                     json.dumps({"status": row["alignment_status"]}, ensure_ascii=False),
                     json.dumps({"status": new_status,
                                 "canonical": canonical_entity_id}, ensure_ascii=False),
                     actor, now_iso()),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"id": alignment_id, "status": new_status,
                "canonical_entity_id": canonical_entity_id}

    @staticmethod
    async def remap_for_merge(draft_id: str, canonical_entity_id: str,
                              merged_source_ids: List[str],
                              actor: str = "") -> Dict[str, Any]:
        """Remap all references of merged entities to the canonical winner.

        Old mapping rows are DEPRECATED (history preserved), new MERGED rows
        are inserted. Source entities themselves are never deleted.
        """
        if not merged_source_ids:
            raise ValidationError("merged_source_ids is empty")
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                draft = await _fetch_one(db,
                    "SELECT id FROM creation_drafts WHERE id=?", (draft_id,))
                if not draft:
                    raise ScopeError(f"draft not found: {draft_id}")
                placeholders = ",".join("?" for _ in merged_source_ids)
                rows = await _fetch_all(db,
                    f"""SELECT * FROM materialization_maps
                        WHERE draft_id=? AND novel_entity_id IN ({placeholders})
                        AND mapping_status != 'DEPRECATED'""",
                    (draft_id, *merged_source_ids))
                remapped = 0
                for r in rows:
                    await db.execute(
                        "UPDATE materialization_maps SET mapping_status='DEPRECATED', "
                        "updated_at=? WHERE id=?",
                        (now_iso(), r["id"]),
                    )
                    await db.execute(
                        """INSERT INTO materialization_maps (id, draft_id, incubation_node_id,
                           incubation_entity_type, mapping_status, mapping_details,
                           created_at, updated_at)
                           VALUES (?, ?, ?, ?, 'MERGED', ?, ?, ?)""",
                        (generate_id(), draft_id, r["incubation_node_id"],
                         r["incubation_entity_type"],
                         json.dumps({"from": r["novel_entity_id"],
                                     "canonical": canonical_entity_id,
                                     "by": actor}, ensure_ascii=False),
                         now_iso(), now_iso()),
                    )
                    remapped += 1
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"canonical": canonical_entity_id, "remapped": remapped,
                "merged": list(merged_source_ids)}


# ============================================================
# Initialization Manifest service
# ============================================================

class ManifestService:
    @staticmethod
    async def create(draft_id: str, manifest_json: Dict[str, Any] = None,
                     creation_intent_id: Optional[str] = None) -> InitializationManifest:
        mj = manifest_json or {}
        manifest = InitializationManifest(
            draft_id=draft_id,
            creation_intent_id=creation_intent_id,
            content_hash=compute_hash(mj),
            manifest_json=mj,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO initialization_manifests (id, draft_id, creation_intent_id,
                   novel_id, manifest_version, content_hash, manifest_json, status, created_at)
                   VALUES (?, ?, ?, NULL, 'v1', ?, ?, 'PENDING', ?)""",
                (manifest.id, draft_id, creation_intent_id or "",
                 manifest.content_hash, json.dumps(mj), manifest.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return manifest

    @staticmethod
    async def get(manifest_id: str) -> Optional[InitializationManifest]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db, "SELECT * FROM initialization_manifests WHERE id=?", (manifest_id,))
            if not row:
                return None
            row["manifest_json"] = json.loads(row.get("manifest_json") or "{}")
            manifest = InitializationManifest(**row)
            # Load nodes
            node_rows = await _fetch_all(db,
                "SELECT * FROM manifest_nodes WHERE manifest_id=? ORDER BY dependency_order",
                (manifest_id,))
            for n in node_rows:
                manifest.nodes.append(ManifestNode(**n))
            return manifest
        finally:
            await db.close()

    @staticmethod
    async def add_node(manifest_id: str, object_type: str, object_key: str,
                       order: int = 0) -> ManifestNode:
        manifest = await ManifestService.get(manifest_id)
        if not manifest:
            raise ValueError(f"Manifest not found: {manifest_id}")
        node = manifest.add_node(object_type, object_key, order)
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO manifest_nodes (id, manifest_id, object_type, object_key,
                   object_id, status, dependency_order, created_at)
                   VALUES (?, ?, ?, ?, '', 'PENDING', ?, ?)""",
                (node.id, manifest_id, object_type, object_key, order, node.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return node

    @staticmethod
    async def complete_node(manifest_id: str, object_key: str, object_id: str = "",
                             error: str = "") -> bool:
        return await ManifestService._update_node_status(manifest_id, object_key,
                                                          "COMPLETED", object_id, error)

    @staticmethod
    async def fail_node(manifest_id: str, object_key: str, error: str) -> bool:
        return await ManifestService._update_node_status(manifest_id, object_key,
                                                          "FAILED", "", error)

    @staticmethod
    async def resume_failed(manifest_id: str) -> Dict[str, Any]:
        """Resume a FAILED_RETRYABLE manifest (§6 recovery).

        Re-runs only FAILED nodes with idempotent materialization
        (completed rows are reused, never duplicated). When every node is
        COMPLETED the manifest flips to READY and the novel to READY.
        Manifest in any other status => CASConflict (wrong-state resume).
        """
        manifest = await ManifestService.get(manifest_id)
        if not manifest:
            raise ScopeError(f"manifest not found: {manifest_id}")
        if manifest.status != ManifestStatus.FAILED_RETRYABLE:
            raise CASConflict(
                f"manifest {manifest_id} is {manifest.status.value}, not resumable")
        if not manifest.novel_id:
            raise ScopeError(f"manifest {manifest_id} has no novel yet")
        db = await get_standalone_db()
        retried: List[str] = []
        still_failed: List[str] = []
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                for node in sorted(manifest.nodes,
                                   key=lambda n: n.dependency_order):
                    if node.status == ManifestNodeStatus.COMPLETED:
                        continue
                    try:
                        await NovelCreationService._materialize_node_idempotent(
                            db, manifest.novel_id, node)
                        await db.execute(
                            """UPDATE manifest_nodes SET status='COMPLETED',
                               object_id=?, error='', completed_at=?
                               WHERE manifest_id=? AND object_key=?""",
                            (node.object_id, now_iso(), manifest_id,
                             node.object_key),
                        )
                        retried.append(node.object_key)
                    except Exception as e:
                        await db.execute(
                            """UPDATE manifest_nodes SET status='FAILED', error=?,
                               completed_at=? WHERE manifest_id=? AND object_key=?""",
                            (str(e)[:500], now_iso(), manifest_id,
                             node.object_key),
                        )
                        still_failed.append(node.object_key)
                if not still_failed:
                    await db.execute(
                        """UPDATE initialization_manifests SET status='READY',
                           completed_at=? WHERE id=?""",
                        (now_iso(), manifest_id),
                    )
                    await db.execute(
                        "UPDATE novels SET readiness_status='READY', updated_at=? "
                        "WHERE id=?",
                        (now_iso(), manifest.novel_id),
                    )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        # Source mappings for newly completed nodes (idempotent INSERT OR IGNORE)
        if retried:
            await NovelCreationService._create_source_mappings(
                manifest.novel_id, await ManifestService.get(manifest_id))
        return {"manifest_id": manifest_id, "retried": retried,
                "still_failed": still_failed,
                "ready": not still_failed}

    @staticmethod
    async def _update_node_status(manifest_id: str, object_key: str,
                                   status: str, object_id: str = "",
                                   error: str = "") -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE manifest_nodes SET status=?, object_id=?, error=?,
                   completed_at=? WHERE manifest_id=? AND object_key=?""",
                (status, object_id, error, now_iso(), manifest_id, object_key),
            )
            changed = (await db.execute("SELECT changes()").fetchone())[0]
            await db.commit()
            return changed > 0
        finally:
            await db.close()

    @staticmethod
    async def set_status(manifest_id: str, status: str) -> bool:
        db = await get_standalone_db()
        try:
            await db.execute(
                "UPDATE initialization_manifests SET status=?, completed_at=? WHERE id=? AND status!='READY'",
                (status, now_iso() if status in ("READY", "FAILED_RETRYABLE") else None, manifest_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()


# ============================================================
# Novel Creation service
# ============================================================

class NovelCreationService:
    @staticmethod
    async def create_from_manifest(manifest_id: str, title: str,
                                    user_id: str = "system") -> Tuple[str, str]:
        """Create a novel from an initialization manifest.
        Returns (novel_id, revision_id).
        """
        manifest = await ManifestService.get(manifest_id)
        if not manifest:
            raise ValueError(f"Manifest not found: {manifest_id}")

        # E33 intent idempotency: the same creation intent maps to exactly
        # one novel. A repeated call returns the existing binding instead of
        # creating a second novel.
        if manifest.novel_id:
            existing = await NovelCreationService.get_novel(manifest.novel_id)
            if existing:
                current_rev = existing.get("current_revision_id") or ""
                return manifest.novel_id, current_rev

        # Build manifest content for hashing
        manifest_content = {
            "nodes": [
                {"type": n.object_type, "key": n.object_key, "id": n.object_id, "status": n.status.value}
                for n in manifest.nodes
            ],
            "status": manifest.status.value,
        }
        manifest_hash = compute_hash(manifest_content)

        db = await get_standalone_db()
        try:
            # Single explicit transaction: every write below (novel rows,
            # outline rows, manifest node/manifest status, readiness flag)
            # commits or rolls back together. (The connection runs in
            # autocommit mode by default, so without BEGIN IMMEDIATE the
            # "atomic commit" claim would be false.)
            await db.execute("BEGIN IMMEDIATE")
            try:
                # Create novel
                novel_id = generate_id()
                await db.execute(
                    """INSERT INTO novels (id, title, creation_draft_id, initialization_manifest_id,
                       readiness_status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 'INITIALIZING', ?, ?)""",
                    (novel_id, title, manifest.draft_id, manifest_id, now_iso(), now_iso()),
                )

                # Create initial revision
                revision_id = generate_id()
                await db.execute(
                    """INSERT INTO novel_revisions (id, novel_id, revision_number, content_hash,
                       manifest_id, type, summary, state_fingerprint, created_at, created_by)
                       VALUES (?, ?, 1, ?, ?, 'CREATION', ?, '', ?, ?)""",
                    (revision_id, novel_id, manifest_hash, manifest_id,
                     "作品初始化创建", now_iso(), user_id),
                )

                # Update manifest (initialization_manifests has no updated_at column)
                await db.execute(
                    """UPDATE initialization_manifests SET novel_id=?, creation_intent_id=?,
                       status='INITIALIZING' WHERE id=?""",
                    (novel_id, revision_id, manifest_id),
                )

                # Materialize each node in dependency order (same connection:
                # node status writes participate in this transaction)
                sorted_nodes = sorted(manifest.nodes, key=lambda n: n.dependency_order)
                completed_count = 0
                total = len(sorted_nodes)

                for node in sorted_nodes:
                    try:
                        await NovelCreationService._materialize_node(
                            db, novel_id, node, manifest_id, manifest_hash
                        )
                        await db.execute(
                            """UPDATE manifest_nodes SET status='COMPLETED', object_id=?,
                               completed_at=? WHERE manifest_id=? AND object_key=?""",
                            (node.object_id, now_iso(), manifest_id, node.object_key),
                        )
                        completed_count += 1
                    except Exception as e:
                        logger.error(f"[NovelCreation] Node {node.object_key} failed: {e}")
                        await db.execute(
                            """UPDATE manifest_nodes SET status='FAILED', error=?,
                               completed_at=? WHERE manifest_id=? AND object_key=?""",
                            (str(e)[:500], now_iso(), manifest_id, node.object_key),
                        )

                # Formal outline gate (P0): Novel is READY only when the formal
                # outline + 第一卷 + 前三章 Chapter Plan really exist as rows.
                formal_ok = False
                formal_report: Dict[str, Any] = {}
                try:
                    formal_report = await FormalOutlineService.ensure_formal_outline_on_db(
                        db, novel_id,
                        incubation_content=_formal_content_from_manifest(manifest),
                    )
                    formal_ok = bool(formal_report.get("verified"))
                except Exception as e:
                    logger.error(f"[NovelCreation] formal outline ensure failed: {e}")
                    formal_report = {"verified": False, "error": str(e)}

                # Check if all completed
                if completed_count == total and formal_ok:
                    await db.execute(
                        "UPDATE initialization_manifests SET status='READY', completed_at=? "
                        "WHERE id=? AND status!='READY'",
                        (now_iso(), manifest_id),
                    )
                    await db.execute(
                        """UPDATE novels SET readiness_status='READY',
                           current_revision_id=?, updated_at=? WHERE id=?""",
                        (revision_id, now_iso(), novel_id),
                    )
                else:
                    await db.execute(
                        "UPDATE initialization_manifests SET status='FAILED_RETRYABLE', "
                        "completed_at=? WHERE id=? AND status!='READY'",
                        (now_iso(), manifest_id),
                    )
                    await db.execute(
                        """UPDATE novels SET readiness_status='FAILED_RETRYABLE',
                           updated_at=? WHERE id=?""",
                        (now_iso(), novel_id),
                    )

                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise

            # Create source mapping (best effort, outside the core transaction)
            await NovelCreationService._create_source_mappings(novel_id, manifest)

            return novel_id, revision_id
        finally:
            await db.close()

    @staticmethod
    async def _materialize_node_idempotent(db, novel_id: str, node) -> None:
        """Idempotent single-node materialization (used by create + resume).

        Completed work is reused by stable key, never duplicated:
        outline -> (novel_id, title); world -> (novel_id, name);
        character -> (novel_id, name). Unknown types raise (retryable).
        """
        obj_type = node.object_type
        obj_key = node.object_key
        if obj_type == "outline":
            row = await _fetch_one(db,
                "SELECT id FROM outlines WHERE novel_id=? AND title=? LIMIT 1",
                (novel_id, obj_key))
            if row:
                node.object_id = str(row["id"])
                return
            cursor = await db.execute(
                """INSERT INTO outlines (novel_id, title, content, sort_order, created_at, updated_at)
                   VALUES (?, ?, '', 0, ?, ?)""",
                (novel_id, obj_key, now_iso(), now_iso()),
            )
            node.object_id = str(cursor.lastrowid)
        elif obj_type == "world":
            row = await _fetch_one(db,
                "SELECT id FROM world_settings WHERE novel_id=? AND name=? LIMIT 1",
                (novel_id, obj_key))
            if row:
                node.object_id = str(row["id"])
                return
            cursor = await db.execute(
                """INSERT INTO world_settings (novel_id, category, name, description, created_at, updated_at)
                   VALUES (?, 'general', ?, '', ?, ?)""",
                (novel_id, obj_key, now_iso(), now_iso()),
            )
            node.object_id = str(cursor.lastrowid)
        elif obj_type == "character":
            row = await _fetch_one(db,
                "SELECT id FROM characters WHERE novel_id=? AND name=? LIMIT 1",
                (novel_id, obj_key))
            if row:
                node.object_id = str(row["id"])
                return
            cursor = await db.execute(
                """INSERT INTO characters (novel_id, name, alias, description, personality, background,
                   created_at, updated_at)
                   VALUES (?, ?, '', '', '', '', ?, ?)""",
                (novel_id, obj_key, now_iso(), now_iso()),
            )
            node.object_id = str(cursor.lastrowid)
        elif obj_type in ("volume", "chapter", "chapter_plan", "formal_outline"):
            # Materialized centrally by FormalOutlineService to guarantee
            # 第一卷 + 前三章 Plan always exist together (no half state).
            node.object_id = f"{novel_id}:{obj_key}"
        else:
            raise ValueError(f"unknown manifest object_type: {obj_type}")

    @staticmethod
    async def _materialize_node(db, novel_id: str, node, manifest_id: str,
                                 manifest_hash: str) -> None:
        """Materialize a single manifest node into the novel.

        Reuses the existing creative tables (no parallel outline system):
        outline -> outlines, world -> world_settings, character -> characters.
        Volume / chapter / chapter_plan are materialized by
        FormalOutlineService.ensure_formal_outline_on_db (single place that
        guarantees 第一卷 + 前三章 Chapter Plan).
        """
        await NovelCreationService._materialize_node_idempotent(db, novel_id, node)

    @staticmethod
    async def _create_source_mappings(novel_id: str, manifest) -> None:
        """Create materialization mappings from manifest nodes to novel entities."""
        db = await get_standalone_db()
        try:
            for node in manifest.nodes:
                if node.object_id:
                    await db.execute(
                        """INSERT OR IGNORE INTO materialization_maps
                           (id, draft_id, incubation_node_id, incubation_entity_type,
                            novel_entity_id, mapping_status, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, 'CREATED', ?, ?)""",
                        (generate_id(), manifest.draft_id, node.id, node.object_type,
                         node.object_id, now_iso(), now_iso()),
                    )
            await db.commit()
        finally:
            await db.close()

    @staticmethod
    async def get_novel(novel_id: str) -> Optional[Dict]:
        db = await get_standalone_db()
        try:
            return await _fetch_one(db, "SELECT * FROM novels WHERE id=?", (novel_id,))
        finally:
            await db.close()


def _formal_content_from_manifest(manifest) -> Dict[str, Any]:
    """Extract incubation content carried by the manifest (best effort)."""
    try:
        mj = manifest.manifest_json if isinstance(manifest.manifest_json, dict) else {}
    except Exception:
        mj = {}
    for key in ("incubation_content", "incubation_final", "final_content"):
        content = mj.get(key)
        if isinstance(content, dict) and content:
            return content
    return {}


# ============================================================
# Formal Outline service (Novel -> Outline -> 第一卷 -> 前三章 Plan)
# ============================================================

class FormalOutlineService:
    """Materializes the incubation final into the *existing* formal tables.

    Reuses (never parallels):
      outlines          -> formal outline nodes (chapter_range='formal:<key>')
      chapters          -> stable chapter identity (id='{novel_id}_ch{N}')
      pf_volume_plans   -> 第一卷 plan
      pf_chapter_plans  -> 前三章 plans incl. dependency baseline

    Idempotent: re-running for the same novel returns the existing rows
    (UNIQUE novel_id+chapter_no / chapter_range marker), never duplicates.
    """

    FORMAL_NODES: List[Dict[str, Any]] = [
        {"key": "positioning", "title": "作品定位-商业定位", "order": 10},
        {"key": "selling", "title": "作品定位-核心卖点", "order": 11},
        {"key": "story_core", "title": "作品定位-故事核心", "order": 12},
        {"key": "conflict", "title": "故事结构-核心冲突", "order": 20},
        {"key": "mainline", "title": "故事结构-主线", "order": 21},
        {"key": "loop", "title": "故事结构-主线循环", "order": 22},
        {"key": "arc", "title": "故事结构-故事弧光", "order": 23},
        {"key": "synopsis", "title": "总体剧情-总纲", "order": 30},
        {"key": "vol1", "title": "总体剧情-第一卷-卷纲", "order": 31},
        {"key": "ch1", "title": "第一卷-第1章梗概", "order": 32},
        {"key": "ch2", "title": "第一卷-第2章梗概", "order": 33},
        {"key": "ch3", "title": "第一卷-第3章梗概", "order": 34},
        {"key": "rhythm", "title": "节奏-爽点钩子", "order": 40},
    ]

    CHAPTER_PLAN_FIELDS: List[str] = [
        "goal", "core_event", "core_conflict", "cast",
        "reveals", "emotion_hook", "ending_hook", "next_link",
    ]

    @staticmethod
    def _node_content(key: str, incubation: Dict[str, Any]) -> str:
        if not isinstance(incubation, dict):
            return ""
        for candidate in (key, key.replace("_", ""), key.replace("_", "-")):
            value = incubation.get(candidate)
            if isinstance(value, str) and value.strip():
                return value.strip()[:2000]
            if isinstance(value, dict) and value:
                return json.dumps(value, ensure_ascii=False)[:2000]
        return ""

    @staticmethod
    async def _table_cols(db, table: str) -> Set[str]:
        try:
            cursor = await db.execute(f"PRAGMA table_info([{table}])")
            return {row[1] for row in await cursor.fetchall()}
        except Exception:
            return set()

    @staticmethod
    async def ensure_formal_outline_on_db(
        db, novel_id: str,
        incubation_content: Optional[Dict[str, Any]] = None,
        source_final_id: str = "",
        commit: bool = False,
    ) -> Dict[str, Any]:
        """Create-or-keep the formal outline set inside an existing transaction.

        Must be called with the caller's transaction open; commits only if
        commit=True. Returns a verification report (see verify_formal_outline).
        """
        incubation = incubation_content or {}
        now = now_iso()

        async def _has_table(table: str) -> bool:
            try:
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (table,))
                return await cursor.fetchone() is not None
            except Exception:
                return False

        for required in ("outlines", "chapters", "pf_volume_plans", "pf_chapter_plans"):
            if not await _has_table(required):
                raise RuntimeError(f"required formal table missing: {required}")

        # ---- 1. formal outline nodes (idempotent by chapter_range marker) ----
        outline_ids: Dict[str, Any] = {}
        for node in FormalOutlineService.FORMAL_NODES:
            marker = f"formal:{node['key']}"
            existing = await _fetch_one(
                db,
                "SELECT id FROM outlines WHERE novel_id=? AND chapter_range=? LIMIT 1",
                (novel_id, marker))
            if existing:
                outline_ids[node["key"]] = existing["id"]
                continue
            content = FormalOutlineService._node_content(node["key"], incubation)
            cursor = await db.execute(
                """INSERT INTO outlines (novel_id, title, content, chapter_range,
                       sort_order, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (novel_id, node["title"], content, marker, node["order"], now, now))
            outline_ids[node["key"]] = cursor.lastrowid

        # ---- 2. chapters 1-3, stable identity id='{novel_id}_ch{N}' ----
        chapter_ids: Dict[int, str] = {}
        for n in (1, 2, 3):
            cid = f"{novel_id}_ch{n}"
            existing = await _fetch_one(
                db, "SELECT id FROM chapters WHERE id=?", (cid,))
            if not existing:
                gist = FormalOutlineService._node_content(f"ch{n}", incubation)
                title = f"第{n}章"
                if gist:
                    first_line = gist.split("\n")[0].strip()[:30]
                    if first_line:
                        title = f"第{n}章 {first_line}"
                await db.execute(
                    """INSERT INTO chapters
                       (id, novel_id, title, content, chapter_number, word_count,
                        status, content_hash, created_at, updated_at)
                       VALUES (?, ?, ?, '', ?, 0, 'draft', '', ?, ?)""",
                    (cid, novel_id, title, n, now, now))
            chapter_ids[n] = cid

        # ---- 3. 第一卷 plan (idempotent by volume_no=1) ----
        plan_cols = await FormalOutlineService._table_cols(db, "pf_volume_plans")
        vol_existing = await _fetch_one(
            db, "SELECT id FROM pf_volume_plans WHERE novel_id=? AND volume_no=1 LIMIT 1",
            (novel_id,))
        vol_content = {
            "title": "第一卷",
            "synopsis": FormalOutlineService._node_content("vol1", incubation),
            "chapters": [1, 2, 3],
        }
        vol_hash = compute_hash(vol_content)
        if not vol_existing:
            cols = ["novel_id", "volume_no", "plan_json"]
            vals: List[Any] = [novel_id, 1, json.dumps(vol_content, ensure_ascii=False)]
            if "title" in plan_cols:
                cols.append("title")
                vals.append("第一卷")
            if "content_hash" in plan_cols:
                cols.append("content_hash")
                vals.append(vol_hash)
            if "status" in plan_cols:
                cols.append("status")
                vals.append("CURRENT")
            if "source_final_id" in plan_cols:
                cols.append("source_final_id")
                vals.append(source_final_id)
            placeholders = ",".join("?" for _ in cols)
            await db.execute(
                f"INSERT INTO pf_volume_plans ({','.join(cols)}) VALUES ({placeholders})",
                tuple(vals))

        # ---- 4. 前三章 plans with dependency baseline ----
        # Baseline fingerprints are computed from the *current* formal rows so
        # later drift can be detected (Chapter Plan -> OUTDATED/STALE).
        # Uses the shared canonicalization so the checker reads identically.
        _fps = await FormalOutlineService._current_fingerprints(db, novel_id)
        outline_fp_v = _fps["outline"]
        world_fp_v = _fps["world"]
        char_fp_v = _fps["character"]
        rel_fp_v = _fps["relationship"]
        item_fp_v = _fps["item"]

        plan_cols = await FormalOutlineService._table_cols(db, "pf_chapter_plans")
        for n in (1, 2, 3):
            existing = await _fetch_one(
                db,
                "SELECT id FROM pf_chapter_plans WHERE novel_id=? AND chapter_no=? LIMIT 1",
                (novel_id, n))
            if existing:
                continue
            gist = FormalOutlineService._node_content(f"ch{n}", incubation)
            conflict_txt = FormalOutlineService._node_content("conflict", incubation)
            rhythm_txt = FormalOutlineService._node_content("rhythm", incubation)
            # Scaffold content: derived from incubation when available, else an
            # explicit editable scaffold (never empty — Chapter Plan requires
            # all eight planning fields to exist; author/AI refines afterwards).
            goal = (gist[:300] if gist else f"第{n}章章节目标(待细化)")
            core_event = (gist[:500] if gist else f"第{n}章核心事件(待细化)")
            core_conflict = (conflict_txt[:300] if conflict_txt
                             else f"第{n}章核心冲突(待细化)")
            reveals = (gist[100:400] if len(gist) > 100 else f"第{n}章信息揭示(待细化)")
            emotion_hook = (rhythm_txt[:200] if rhythm_txt else f"第{n}章情绪爽点(待细化)")
            ending_hook = (f"第{n}章章末钩子(待细化)"
                           + (f"——引出第{n + 1}章" if n < 3 else "——第一卷收束"))
            plan_json = {
                "goal": goal,
                "core_event": core_event,
                "core_conflict": core_conflict,
                "cast": [],
                "reveals": reveals,
                "emotion_hook": emotion_hook,
                "ending_hook": ending_hook,
                "next_link": f"第{n + 1}章" if n < 3 else "第一卷收束",
            }
            cols = ["novel_id", "volume_no", "chapter_no", "plan_json"]
            vals = [novel_id, 1, n, json.dumps(plan_json, ensure_ascii=False)]
            opt = {
                "title": f"第{n}章计划",
                "goal": plan_json["goal"],
                "core_event": plan_json["core_event"],
                "core_conflict": plan_json["core_conflict"],
                "cast": "[]",
                "reveals": plan_json["reveals"],
                "emotion_hook": plan_json["emotion_hook"],
                "ending_hook": plan_json["ending_hook"],
                "next_link": plan_json["next_link"],
                "chapter_id": chapter_ids[n],
                "content_hash": compute_hash(plan_json),
                "status": "CURRENT",
                "outline_fingerprint": outline_fp_v,
                "character_fingerprint": char_fp_v,
                "world_fingerprint": world_fp_v,
                "relationship_fingerprint": rel_fp_v,
                "item_fingerprint": item_fp_v,
                "source_final_id": source_final_id,
            }
            for col, val in opt.items():
                if col in plan_cols:
                    cols.append(col)
                    vals.append(val)
            placeholders = ",".join("?" for _ in cols)
            await db.execute(
                f"INSERT INTO pf_chapter_plans ({','.join(cols)}) VALUES ({placeholders})",
                tuple(vals))

        if commit:
            await db.commit()
        return await FormalOutlineService.verify_formal_outline_on_db(db, novel_id)

    @staticmethod
    async def _current_fingerprints(db, novel_id: str) -> Dict[str, str]:
        """Fingerprint the current formal dependency tables (novel-wide)."""
        async def _fp(table: str) -> str:
            try:
                rows = await _fetch_all(
                    db, f"SELECT * FROM [{table}] WHERE novel_id=?", (novel_id,))
                return compute_hash([
                    {k: (v[:200] if isinstance(v, str) else v)
                     for k, v in r.items() if k not in ("created_at", "updated_at")}
                    for r in rows])
            except Exception:
                return ""
        return {
            "outline": await _fp("outlines"),
            "world": await _fp("world_settings"),
            "character": await _fp("characters"),
            "relationship": await _fp("character_relationships"),
            "item": await _fp("items"),
        }

    @staticmethod
    async def check_plan_freshness_on_db(
        db, novel_id: str,
    ) -> Dict[str, Any]:
        """Compare each 前三章 plan's stored dependency baseline vs current.

        Returns {"plans": [{chapter_no, status: FRESH|STALE|UNKNOWN, drifted: [...] }],
        "summary": ...}. A plan with an empty baseline (legacy row) is UNKNOWN,
        never FRESH. Any drifted dimension => STALE (conservative, spec §81).
        """
        result: Dict[str, Any] = {"novel_id": novel_id, "plans": []}
        try:
            plan_cols = await FormalOutlineService._table_cols(db, "pf_chapter_plans")
            need = {"outline_fingerprint", "character_fingerprint", "world_fingerprint",
                    "relationship_fingerprint", "item_fingerprint"}
            if not need.issubset(plan_cols):
                result["summary"] = "UNKNOWN_NO_BASELINE_COLUMNS"
                return result
            current = await FormalOutlineService._current_fingerprints(db, novel_id)
            dim_of = {
                "outline_fingerprint": "outline",
                "character_fingerprint": "character",
                "world_fingerprint": "world",
                "relationship_fingerprint": "relationship",
                "item_fingerprint": "item",
            }
            plans = await _fetch_all(
                db,
                "SELECT chapter_no, outline_fingerprint, character_fingerprint, "
                "world_fingerprint, relationship_fingerprint, item_fingerprint "
                "FROM pf_chapter_plans WHERE novel_id=? AND chapter_no IN (1,2,3) "
                "ORDER BY chapter_no ASC",
                (novel_id,))
            for p in plans:
                stored = {c: (p.get(c) or "") for c in dim_of}
                if not all(stored.values()):
                    result["plans"].append(
                        {"chapter_no": p.get("chapter_no"), "status": "UNKNOWN",
                         "drifted": [], "reason": "empty baseline (legacy row)"})
                    continue
                drifted = [dim for col, dim in dim_of.items()
                           if stored[col] != current.get(dim, "")]
                result["plans"].append({
                    "chapter_no": p.get("chapter_no"),
                    "status": "FRESH" if not drifted else "STALE",
                    "drifted": drifted,
                })
            stale = sum(1 for p in result["plans"] if p["status"] == "STALE")
            result["summary"] = (
                "FRESH" if result["plans"] and stale == 0
                else ("STALE" if stale else "UNKNOWN_NO_PLANS"))
            return result
        except Exception as e:
            result["summary"] = "UNKNOWN_ERROR"
            result["error"] = str(e)
            return result

    @staticmethod
    async def rebaseline_plans_on_db(db, novel_id: str, commit: bool = False) -> int:
        """Rewrite stored baselines to current fingerprints. Returns rows updated."""
        current = await FormalOutlineService._current_fingerprints(db, novel_id)
        cursor = await db.execute(
            """UPDATE pf_chapter_plans SET outline_fingerprint=?, character_fingerprint=?,
               world_fingerprint=?, relationship_fingerprint=?, item_fingerprint=?
               WHERE novel_id=? AND chapter_no IN (1,2,3)""",
            (current["outline"], current["character"], current["world"],
             current["relationship"], current["item"], novel_id))
        updated = cursor.rowcount or 0
        if commit:
            await db.commit()
        return updated

    @staticmethod
    async def check_plan_freshness(novel_id: str) -> Dict[str, Any]:
        """Standalone entry (opens its own connection)."""
        db = await get_standalone_db()
        try:
            return await FormalOutlineService.check_plan_freshness_on_db(db, novel_id)
        finally:
            await db.close()

    @staticmethod
    async def verify_formal_outline_on_db(db, novel_id: str) -> Dict[str, Any]:
        """Verify Novel -> Outline -> 第一卷 -> 前三章 Plan. Never raises."""
        report: Dict[str, Any] = {
            "novel_id": novel_id, "verified": False,
            "outline_count": 0, "missing_nodes": [],
            "volume_ok": False, "chapter_count": 0,
            "plan_count": 0, "incomplete_plans": [],
        }
        try:
            rows = await _fetch_all(
                db, "SELECT chapter_range FROM outlines WHERE novel_id=?", (novel_id,))
            markers = {r.get("chapter_range", "") for r in rows}
            report["outline_count"] = len(rows)
            for node in FormalOutlineService.FORMAL_NODES:
                if f"formal:{node['key']}" not in markers:
                    report["missing_nodes"].append(node["key"])

            try:
                vol = await _fetch_one(
                    db,
                    "SELECT id FROM pf_volume_plans WHERE novel_id=? AND volume_no=1 LIMIT 1",
                    (novel_id,))
                report["volume_ok"] = vol is not None
            except Exception:
                report["volume_ok"] = False

            try:
                ch_rows = await _fetch_all(
                    db,
                    "SELECT id, chapter_number FROM chapters WHERE novel_id=? AND chapter_number IN (1,2,3)",
                    (novel_id,))
                report["chapter_count"] = len(ch_rows)
                report["chapter_ids"] = sorted(r["id"] for r in ch_rows)
            except Exception:
                report["chapter_count"] = 0

            try:
                plan_cols = await FormalOutlineService._table_cols(db, "pf_chapter_plans")
                use_cols = "plan_json" in plan_cols
                if use_cols:
                    plans = await _fetch_all(
                        db,
                        "SELECT chapter_no, plan_json FROM pf_chapter_plans "
                        "WHERE novel_id=? AND chapter_no IN (1,2,3)",
                        (novel_id,))
                    report["plan_count"] = len(plans)
                    for p in plans:
                        try:
                            pj = json.loads(p.get("plan_json") or "{}")
                        except Exception:
                            pj = {}
                        missing = [f for f in FormalOutlineService.CHAPTER_PLAN_FIELDS
                                   if not str(pj.get(f, "") or "").strip()
                                   and not (f == "cast" and pj.get("cast"))]
                        # cast may legitimately be an empty list at creation
                        missing = [f for f in missing if f != "cast"]
                        if missing:
                            report["incomplete_plans"].append(
                                {"chapter_no": p.get("chapter_no"), "missing": missing})
                else:
                    report["plan_count"] = 0
            except Exception:
                report["plan_count"] = 0

            report["verified"] = (
                not report["missing_nodes"]
                and report["volume_ok"]
                and report["chapter_count"] >= 3
                and report["plan_count"] >= 3
                and not report["incomplete_plans"]
            )
            return report
        except Exception as e:
            report["error"] = str(e)
            return report

    @staticmethod
    async def ensure_formal_outline(
        novel_id: str,
        incubation_content: Optional[Dict[str, Any]] = None,
        source_final_id: str = "",
    ) -> Dict[str, Any]:
        """Standalone entry (opens its own connection, commits)."""
        db = await get_standalone_db()
        try:
            report = await FormalOutlineService.ensure_formal_outline_on_db(
                db, novel_id, incubation_content, source_final_id, commit=False)
            await db.commit()
            return report
        finally:
            await db.close()

    @staticmethod
    async def get_formal_outline(novel_id: str) -> Dict[str, Any]:
        """Read the formal outline set + verification report."""
        db = await get_standalone_db()
        try:
            report = await FormalOutlineService.verify_formal_outline_on_db(db, novel_id)
            outlines = await _fetch_all(
                db,
                "SELECT id, title, chapter_range, sort_order FROM outlines "
                "WHERE novel_id=? ORDER BY sort_order ASC", (novel_id,))
            try:
                chapters = await _fetch_all(
                    db,
                    "SELECT id, title, chapter_number, status FROM chapters "
                    "WHERE novel_id=? AND chapter_number IN (1,2,3) ORDER BY chapter_number ASC",
                    (novel_id,))
            except Exception:
                chapters = []
            try:
                plans = await _fetch_all(
                    db,
                    "SELECT chapter_no, plan_json, status FROM pf_chapter_plans "
                    "WHERE novel_id=? AND chapter_no IN (1,2,3) ORDER BY chapter_no ASC",
                    (novel_id,))
            except Exception:
                plans = []
            return {"report": report, "outlines": outlines,
                    "chapters": chapters, "plans": plans}
        finally:
            await db.close()


# ============================================================
# Novel Revision & ChangeSet service
# ============================================================

class NovelChangeService:
    @staticmethod
    async def create_changeset(novel_id: str, operation: str,
                                affected_entities: List[str],
                                before_fps: Dict[str, str],
                                after_fps: Dict[str, str],
                                user_decision: str = "",
                                idempotency_key: Optional[str] = None) -> NovelChangeSet:
        cs = NovelChangeSet(
            novel_id=novel_id,
            change_set_hash=compute_hash({
                "operation": operation,
                "entities": affected_entities,
                "before": before_fps,
                "after": after_fps,
            }),
            affected_entities=affected_entities,
            origin_operation=operation,
            user_decision=user_decision,
            idempotency_key=idempotency_key or generate_id(),
            before_fingerprints=before_fps,
            after_fingerprints=after_fps,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO novel_changesets (id, novel_id, change_set_hash,
                   before_fingerprints, after_fingerprints, affected_entities,
                   origin_operation, user_decision, idempotency_key, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)""",
                (cs.id, novel_id, cs.change_set_hash,
                 json.dumps(cs.before_fingerprints), json.dumps(cs.after_fingerprints),
                 json.dumps(cs.affected_entities), cs.origin_operation,
                 cs.user_decision, cs.idempotency_key, cs.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return cs

    @staticmethod
    async def commit_changeset(cs_id: str, novel_id: str,
                                revision_summary: str = "") -> Optional[NovelRevision]:
        """Atomically commit a changeset and create a novel revision."""
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                # Get existing revision number
                row = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) as max_rev FROM novel_revisions WHERE novel_id=?",
                    (novel_id,))
                next_num = (row["max_rev"] or 0) + 1

                # Mark changeset committed
                await db.execute(
                    "UPDATE novel_changesets SET status='COMMITTED', committed_at=? WHERE id=?",
                    (now_iso(), cs_id),
                )

                # Get current state fingerprint
                current_row = await _fetch_one(db,
                    "SELECT novel_state_hash FROM novels WHERE id=?", (novel_id,))
                current_hash = current_row["novel_state_hash"] if current_row else ""

                revision_id = generate_id()
                await db.execute(
                    """INSERT INTO novel_revisions (id, novel_id, revision_number, change_set_id,
                       content_hash, type, summary, state_fingerprint, created_at, created_by)
                       VALUES (?, ?, ?, ?, ?, 'EDIT', ?, ?, ?, '')""",
                    (revision_id, novel_id, next_num, cs_id,
                     compute_hash({"cs_id": cs_id, "prev": current_hash}),
                     revision_summary or f"变更集提交 #{next_num}",
                     compute_hash({"cs_id": cs_id}),
                     now_iso()),
                )

                # Update novel
                await db.execute(
                    """UPDATE novels SET current_revision_id=?,
                       novel_state_hash=?, updated_at=? WHERE id=?""",
                    (revision_id, compute_hash({"cs_id": cs_id}), now_iso(), novel_id),
                )

                await db.execute("COMMIT")
                return NovelRevision(id=revision_id, novel_id=novel_id,
                                     revision_number=next_num, change_set_id=cs_id)
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        except Exception:
            raise
        finally:
            await db.close()

    @staticmethod
    async def get_latest_revision(novel_id: str) -> Optional[NovelRevision]:
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db,
                "SELECT * FROM novel_revisions WHERE novel_id=? ORDER BY revision_number DESC LIMIT 1",
                (novel_id,))
            if row:
                return NovelRevision(**row)
            return None
        finally:
            await db.close()


# ============================================================
# Three-way Diff Import service
# ============================================================

class ImportService:
    @staticmethod
    async def create_baseline(novel_id: str, baseline_fps: str,
                               current_fps: str, scope: str = "") -> ImportBase:
        import json as _json
        scopes = scope if isinstance(scope, list) else [scope]
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                novel = await _fetch_one(db, "SELECT id FROM novels WHERE id=?",
                                         (novel_id,))
                if not novel:
                    raise ScopeError(f"novel not found: {novel_id}")
                row = await _fetch_one(db,
                    "SELECT COALESCE(MAX(baseline_version),0) AS v FROM import_bases WHERE novel_id=?",
                    (novel_id,))
                version = int(row["v"] or 0) + 1
                base = ImportBase(
                    novel_id=novel_id,
                    baseline_version=version,
                    baseline_fingerprint=baseline_fps,
                    current_fingerprint=current_fps,
                    scope=_json.dumps(scopes, ensure_ascii=False),
                )
                await db.execute(
                    """INSERT INTO import_bases (id, novel_id, baseline_version,
                       baseline_fingerprint, current_fingerprint, scope, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (base.id, novel_id, version, baseline_fps, current_fps,
                     base.scope, base.created_at),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return base

    @staticmethod
    async def get_latest_baseline(novel_id: str) -> Optional[ImportBase]:
        db = await get_standalone_db()
        try:
            return await _fetch_one(db,
                "SELECT * FROM import_bases WHERE novel_id=? ORDER BY baseline_version DESC LIMIT 1",
                (novel_id,))
        finally:
            await db.close()

    @staticmethod
    async def record_decision(novel_id: str, baseline_fps: str, current_fps: str,
                               incoming_fps: str, scope: str,
                               object_identity: str, decision: str,
                               reason: str = "") -> ImportDecision:
        dec = ImportDecision(
            novel_id=novel_id,
            baseline_fingerprint=baseline_fps,
            current_fingerprint=current_fps,
            incoming_fingerprint=incoming_fps,
            scope=scope,
            object_identity=object_identity,
            decision=decision,
            decision_reason=reason,
        )
        db = await get_standalone_db()
        try:
            await db.execute(
                """INSERT INTO import_decisions (id, novel_id, baseline_fingerprint,
                   current_fingerprint, incoming_fingerprint, scope, object_identity,
                   decision, decision_reason, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (dec.id, novel_id, baseline_fps, current_fps, incoming_fps,
                 scope, object_identity, decision, reason, dec.created_at),
            )
            await db.commit()
        finally:
            await db.close()
        return dec

    @staticmethod
    async def get_decision(novel_id: str, object_identity: str,
                           incoming_fps: str) -> Optional[ImportDecision]:
        """Check if a decision already exists for this input (reuse)."""
        db = await get_standalone_db()
        try:
            return await _fetch_one(db,
                """SELECT * FROM import_decisions
                   WHERE novel_id=? AND object_identity=? AND incoming_fingerprint=?
                   ORDER BY created_at DESC LIMIT 1""",
                (novel_id, object_identity, incoming_fps),
            )
        finally:
            await db.close()


# ============================================================
# Event Log service
# ============================================================

class EventService:
    @staticmethod
    async def append(aggregate_id: str, aggregate_type: str, action: str,
                     before_state: Dict[str, Any] = None,
                     after_state: Dict[str, Any] = None,
                     actor: str = "",
                     metadata: Dict[str, Any] = None,
                     idempotency_key: Optional[str] = None,
                     _max_attempts: int = 6) -> EventRecord:
        """Append an event with fencing.

        MAX(sequence)+INSERT runs inside one BEGIN IMMEDIATE transaction so
        concurrent appends to the same aggregate serialize at the SQLite
        write lock: sequences stay gapless (1..N) and no UNIQUE collision
        can escape as a caller-visible failure. Transient lock errors are
        retried with backoff; idempotency_key UNIQUE still guards double
        business effects.
        """
        import asyncio as _asyncio
        import sqlite3 as _sqlite3

        last_exc: Optional[Exception] = None
        for attempt in range(max(1, _max_attempts)):
            db = await get_standalone_db()
            try:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    # Get next sequence
                    row = await _fetch_one(db,
                        "SELECT COALESCE(MAX(sequence),0) as seq FROM events WHERE aggregate_id=? AND aggregate_type=?",
                        (aggregate_id, aggregate_type),
                    )
                    next_seq = (row["seq"] or 0) + 1

                    # Get current version
                    ver_row = await _fetch_one(db,
                        "SELECT COALESCE(MAX(aggregate_version),0) as ver FROM events WHERE aggregate_id=? AND aggregate_type=?",
                        (aggregate_id, aggregate_type),
                    )
                    next_ver = (ver_row["ver"] or 0) + 1

                    event = EventRecord(
                        aggregate_id=aggregate_id,
                        aggregate_type=aggregate_type,
                        aggregate_version=next_ver,
                        sequence=next_seq,
                        action=action,
                        before_state=before_state or {},
                        after_state=after_state or {},
                        actor=actor,
                        metadata=metadata or {},
                        idempotency_key=idempotency_key,
                    )
                    await db.execute(
                        """INSERT INTO events (id, aggregate_id, aggregate_type, aggregate_version,
                           sequence, idempotency_key, action, before_state, after_state,
                           actor, metadata, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (event.id, event.aggregate_id, event.aggregate_type, event.aggregate_version,
                         next_seq, event.idempotency_key, event.action,
                         json.dumps(event.before_state), json.dumps(event.after_state),
                         event.actor, json.dumps(event.metadata), event.created_at),
                    )
                    await db.execute("COMMIT")
                except Exception:
                    try:
                        await db.execute("ROLLBACK")
                    except Exception as _suppressed_err:
                        logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                    raise
            except _sqlite3.OperationalError as e:
                last_exc = e
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    await _asyncio.sleep(0.02 * (2 ** attempt))
                    continue
                raise
            finally:
                await db.close()
            return event
        assert last_exc is not None
        raise last_exc

    @staticmethod
    async def list_events(aggregate_id: str, aggregate_type: str,
                          limit: int = 50) -> List[EventRecord]:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                """SELECT * FROM events
                   WHERE aggregate_id=? AND aggregate_type=?
                   ORDER BY sequence DESC LIMIT ?""",
                (aggregate_id, aggregate_type, limit),
            )
            events = []
            for r in rows:
                r["before_state"] = json.loads(r.get("before_state") or "{}")
                r["after_state"] = json.loads(r.get("after_state") or "{}")
                r["metadata"] = json.loads(r.get("metadata") or "{}")
                events.append(EventRecord(**r))
            return events
        finally:
            await db.close()


# ============================================================
# Novel State Snapshot service
# ============================================================

class NovelStateSnapshotService:
    @staticmethod
    async def build(novel_id: str, revision_id: str) -> NovelStateSnapshot:
        db = await get_standalone_db()
        try:
            snapshot = NovelStateSnapshot(novel_id=novel_id, revision_id=revision_id)

            # Hash each entity type
            for entity_type, table, key_col in [
                ("outline", "outlines", "id"),
                ("world", "world_settings", "id"),
                ("character", "characters", "id"),
                ("relationship", "character_relationships", "id"),
                ("item", "items", "id"),
                ("volume", "outlines", "id"),  # volumes tracked via outlines
            ]:
                try:
                    count = await _fetch_one(db,
                        f"SELECT COUNT(*) as cnt FROM {table} WHERE novel_id=?",
                        (novel_id,))
                    snapshot.entity_revision_set[entity_type] = str(count["cnt"] or 0)
                except Exception:
                    snapshot.entity_revision_set[entity_type] = "0"

            snapshot.compute_fingerprint()
            return snapshot
        finally:
            await db.close()


# ============================================================
# Import working-state helpers (§2 fingerprints are versioned fp1:)
# ============================================================

_FP_VERSION = "fp1:"


def _fp_docs(docs: Dict[str, Dict[str, Any]]) -> str:
    """Scope fingerprint: deterministic + algorithm-versioned."""
    table = {ident: compute_hash(fields) for ident, fields in sorted(docs.items())}
    return _FP_VERSION + compute_hash(table)


def _fp_novel(scoped: Dict[str, Dict[str, Dict[str, Any]]]) -> str:
    return _FP_VERSION + compute_hash(
        {s: _scope_fp(d) for s, d in sorted(scoped.items())})


def _scope_fp(docs: Dict[str, Dict[str, Any]]) -> str:
    return _fp_docs(docs)


def _load_doc_map(rows: List[Dict]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """DB rows -> {scope: {identity: fields}}, tombstoned rows excluded."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for r in rows:
        if r.get("tombstone"):
            continue
        try:
            content = json.loads(r.get("content") or "{}")
        except Exception:
            content = {}
        if not isinstance(content, dict):
            content = {}
        out.setdefault(r.get("scope", "") or "", {})[r.get("identity", "") or ""] = content
    return out


async def _require_novel(db, novel_id: str) -> Dict[str, Any]:
    row = await _fetch_one(db, "SELECT * FROM novels WHERE id=?", (novel_id,))
    if not row:
        raise ScopeError(f"novel not found: {novel_id}")
    return row


def _baseline_scopes(scope_field: Any) -> List[str]:
    """import_bases.scope stores a JSON scope list (legacy plain string tolerated)."""
    if not scope_field:
        return []
    if isinstance(scope_field, list):
        return [str(s) for s in scope_field]
    try:
        parsed = json.loads(scope_field)
        if isinstance(parsed, list):
            return [str(s) for s in parsed]
    except Exception as _suppressed_err:
        logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
    return [str(scope_field)]


async def _baseline_fp_for_scope(db, novel_id: str,
                                 scope: str) -> Tuple[Optional[Dict], Optional[str]]:
    """Latest baseline row covering scope + its fingerprint. (None, None) = genesis."""
    rows = await _fetch_all(db,
        "SELECT * FROM import_bases WHERE novel_id=? ORDER BY baseline_version DESC",
        (novel_id,))
    for r in rows:
        if scope in _baseline_scopes(r.get("scope")):
            return r, r.get("baseline_fingerprint") or ""
    return None, None


async def _create_changeset_on_db(db, novel_id: str, operation: str,
                                  affected: List[str], before_fps: Dict[str, str],
                                  after_fps: Dict[str, str], user_decision: str,
                                  idempotency_key: str,
                                  decision_ids: Optional[List[str]] = None) -> NovelChangeSet:
    """Insert a PENDING changeset on an open transaction (no commit)."""
    cs = NovelChangeSet(
        novel_id=novel_id,
        change_set_hash=compute_hash({
            "operation": operation, "entities": sorted(affected),
            "before": before_fps, "after": after_fps,
            "key": idempotency_key,
        }),
        affected_entities=affected,
        origin_operation=operation,
        user_decision=user_decision,
        idempotency_key=idempotency_key,
        before_fingerprints=before_fps,
        after_fingerprints=after_fps,
    )
    await db.execute(
        """INSERT INTO novel_changesets (id, novel_id, change_set_hash,
           before_fingerprints, after_fingerprints, affected_entities,
           origin_operation, user_decision, idempotency_key, decision_ids,
           status, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)""",
        (cs.id, novel_id, cs.change_set_hash,
         json.dumps(before_fps, ensure_ascii=False),
         json.dumps(after_fps, ensure_ascii=False),
         json.dumps(affected, ensure_ascii=False), operation,
         user_decision, idempotency_key,
         json.dumps(decision_ids or [], ensure_ascii=False), cs.created_at),
    )
    return cs


async def _commit_changeset_on_db(db, cs_id: str, novel_id: str,
                                  revision_type: str,
                                  revision_summary: str) -> NovelRevision:
    """Mark changeset COMMITTED + append one NovelRevision (same txn, no commit)."""
    row = await _fetch_one(db,
        "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions WHERE novel_id=?",
        (novel_id,))
    next_num = int(row["v"] or 0) + 1
    cur = await _fetch_one(db,
        "SELECT novel_state_hash FROM novels WHERE id=?", (novel_id,))
    prev_hash = (cur or {}).get("novel_state_hash") or ""
    revision_id = generate_id()
    await db.execute(
        """UPDATE novel_changesets SET status='COMMITTED', committed_at=? WHERE id=?""",
        (now_iso(), cs_id),
    )
    await db.execute(
        """INSERT INTO novel_revisions (id, novel_id, revision_number, change_set_id,
           content_hash, type, summary, state_fingerprint, created_at, created_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '')""",
        (revision_id, novel_id, next_num, cs_id,
         compute_hash({"cs_id": cs_id, "prev": prev_hash}),
         revision_type, revision_summary,
         compute_hash({"cs": cs_id, "n": next_num}), now_iso()),
    )
    await db.execute(
        "UPDATE novels SET current_revision_id=?, novel_state_hash=?, updated_at=? "
        "WHERE id=?",
        (revision_id, compute_hash({"cs": cs_id, "n": next_num}), now_iso(), novel_id),
    )
    return NovelRevision(id=revision_id, novel_id=novel_id,
                         revision_number=next_num, change_set_id=cs_id)


async def _append_event_on_db(db, aggregate_id: str, aggregate_type: str,
                              action: str, before: Dict, after: Dict,
                              actor: str = "") -> None:
    row = await _fetch_one(db,
        "SELECT COALESCE(MAX(sequence),0) AS s, "
        "COALESCE(MAX(aggregate_version),0) AS v FROM events "
        "WHERE aggregate_id=? AND aggregate_type=?",
        (aggregate_id, aggregate_type))
    await db.execute(
        """INSERT INTO events (id, aggregate_id, aggregate_type, aggregate_version,
           sequence, action, before_state, after_state, actor, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (generate_id(), aggregate_id, aggregate_type,
         int(row["v"] or 0) + 1, int(row["s"] or 0) + 1, action,
         json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False),
         actor, now_iso()),
    )


async def _store_doc_version_on_db(db, novel_id: str, scope: str, identity: str,
                                   content: Dict[str, Any], rev_number: int,
                                   operation: str) -> None:
    await db.execute(
        """INSERT INTO import_document_versions (id, novel_id, scope, identity,
           content, origin_revision_number, operation, content_hash, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (generate_id(), novel_id, scope, identity,
         json.dumps(content, ensure_ascii=False), rev_number, operation,
         compute_hash(content), now_iso()),
    )


# ============================================================
# Import three-way diff engine (§89-§96, pure, no I/O)
# ============================================================

_EXPLICIT_DELETE = "__explicit_delete__"
_SCHEMA_KEY = "schema_version"


class ImportDiffService:
    @staticmethod
    def normalize_doc(content: Any) -> Dict[str, Any]:
        """Schema-tolerant reader (§90/§110): v1 flat, v2 {fields:{}} envelope.

        Unknown schema_version => ValueError (never misread history).
        """
        if content is None:
            return {}
        if not isinstance(content, dict):
            raise ValidationError("document content must be an object")
        ver = content.get(_SCHEMA_KEY, "v1")
        if ver in ("v1", "", None):
            return {k: v for k, v in content.items() if k != _SCHEMA_KEY}
        if ver == "v2":
            fields = content.get("fields", {})
            if not isinstance(fields, dict):
                raise ValidationError("v2 envelope requires object 'fields'")
            return dict(fields)
        raise ValidationError(f"unsupported schema_version: {ver}")

    @staticmethod
    def normalize_scope_docs(docs: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for ident, content in (docs or {}).items():
            if isinstance(content, dict) and content.get(_EXPLICIT_DELETE) is True:
                out[ident] = {_EXPLICIT_DELETE: True}
            else:
                out[ident] = ImportDiffService.normalize_doc(content)
        return out

    @staticmethod
    def three_way_diff(baseline: Dict[str, Dict[str, Any]],
                       current: Dict[str, Dict[str, Any]],
                       incoming: Dict[str, Dict[str, Any]],
                       scope: str = "") -> List[FieldDiffEntry]:
        """Field-level three-way diff for one scope.

        Identities are stable keys (never names/indexes). Missing incoming
        is NOT deletion (§92); only an explicit marker deletes.
        """
        entries: List[FieldDiffEntry] = []

        def _obj(ident, dtype, **kw):
            entries.append(FieldDiffEntry(
                object_identity=ident, field="", scope=scope,
                diff_type=dtype,
                baseline_value=kw.get("bv"), current_value=kw.get("cv"),
                incoming_value=kw.get("iv"),
                baseline_present=kw.get("bp", False),
                current_present=kw.get("cp", False),
                incoming_present=kw.get("ip", False),
                incoming_explicit_delete=kw.get("idel", False),
                detail=kw.get("detail", "")))

        def _field(ident, f, dtype, bv, cv, iv, bp, cp, ip, detail=""):
            entries.append(FieldDiffEntry(
                object_identity=ident, field=f, scope=scope, diff_type=dtype,
                baseline_value=bv, current_value=cv, incoming_value=iv,
                baseline_present=bp, current_present=cp, incoming_present=ip,
                detail=detail))

        for ident in sorted(set(baseline) | set(current) | set(incoming)):
            b = baseline.get(ident)
            c = current.get(ident)
            i = incoming.get(ident)
            i_del = isinstance(i, dict) and i.get(_EXPLICIT_DELETE) is True
            # --- object-level cases ---
            if b is None and c is None:
                if i is None or i_del:
                    continue
                _obj(ident, FieldDiffType.SOURCE_CREATED, iv=i, ip=True,
                     detail="incoming-only object")
                continue
            if b is None and c is not None and i is None:
                _obj(ident, FieldDiffType.USER_CREATED, cv=c, cp=True,
                     detail="user-added object, protected from incoming delete")
                continue
            if b is None and c is not None and i is not None and not i_del:
                if c == i:
                    continue  # convergent creation, nothing to do
                _obj(ident, FieldDiffType.CONFLICT, cv=c, iv=i, cp=True, ip=True,
                     detail="user and source created same identity differently")
                continue
            if b is not None and c is None and i is not None and not i_del:
                _obj(ident, FieldDiffType.CONFLICT, bv=b, iv=i, bp=True, ip=True,
                     detail="USER_DELETED but incoming still carries it: never auto-restore")
                continue
            if b is not None and c is None and (i is None or i_del):
                continue  # NOT_PRESENT: user deleted, incoming silent/convergent
            # From here current object is alive (c is not None).
            assert c is not None
            if i is None:
                for f in sorted(set(c) - set(b or {})):
                    _field(ident, f, FieldDiffType.USER_CREATED,
                           None, c[f], None, False, True, False,
                           detail="user-added field, protected")
                # incoming-silent user-modified field: NOT_PRESENT (no coverage)
                for f in sorted(set(c) & set(b or {})):
                    if c[f] != (b or {})[f]:
                        _field(ident, f, FieldDiffType.NOT_PRESENT,
                               (b or {})[f], c[f], None, True, True, False,
                               detail="incoming does not cover this user-modified field")
                continue
            if i_del:
                _obj(ident, FieldDiffType.EXPLICIT_DELETE, bv=b, cv=c, bp=b is not None,
                     cp=True, idel=True, detail="incoming explicitly deletes")
                continue
            # All three present: field-level compare.
            b = b or {}
            for f in sorted(set(b) | set(c) | set(i)):
                bp, cp, ip = f in b, f in c, f in i
                bv = b.get(f)
                cv = c.get(f)
                iv = i.get(f)
                if bp and cp and ip:
                    if cv == bv and iv != bv:
                        _field(ident, f, FieldDiffType.MODIFIED, bv, cv, iv,
                               True, True, True)
                    elif cv != bv and iv != bv and cv != iv:
                        _field(ident, f, FieldDiffType.CONFLICT, bv, cv, iv,
                               True, True, True,
                               detail="both sides modified the same field")
                    # else: unchanged or incoming-stale -> no entry
                elif not bp and not cp and ip:
                    _field(ident, f, FieldDiffType.ADDED, None, None, iv,
                           False, False, True, detail="source-added field")
                elif not bp and cp and ip:
                    if cv != iv:
                        _field(ident, f, FieldDiffType.CONFLICT, None, cv, iv,
                               False, True, True,
                               detail="user-added field differs from incoming")
                elif not bp and cp and not ip:
                    _field(ident, f, FieldDiffType.USER_CREATED, None, cv, None,
                           False, True, False, detail="user-added field, protected")
                elif bp and not cp and ip:
                    _field(ident, f, FieldDiffType.CONFLICT, bv, None, iv,
                           True, False, True,
                           detail="user removed field, incoming carries it")
                elif bp and cp and not ip:
                    if cv != bv:
                        _field(ident, f, FieldDiffType.NOT_PRESENT, bv, cv, None,
                               True, True, False,
                               detail="incoming does not cover this user-modified field")
                # (bp and not cp and not ip) impossible here (c alive); skip.
        return entries


# ============================================================
# Import apply (§100 atomic + §97 scoped baseline + replay)
# ============================================================

class ImportApplyService:
    @staticmethod
    async def apply(novel_id: str, approved_scopes: List[str],
                    decisions: List[Dict[str, Any]],
                    baseline_docs: Dict[str, Dict[str, Dict[str, Any]]],
                    incoming_docs: Dict[str, Dict[str, Dict[str, Any]]],
                    expected_current_fingerprint: str,
                    idempotency_key: str,
                    actor: str = "") -> Dict[str, Any]:
        """Apply user decisions atomically (§100) with scoped baseline advance (§97).

        - CAS on expected_current_fingerprint (else CASConflict, nothing written).
        - Replay by idempotency_key returns the prior result (no second revision).
        - USER_CREATED never deleted; USER_DELETED never restored.
        - Unapproved scopes are untouched and their baselines do not advance.
        - One ChangeSet -> exactly one NovelRevision on success.
        """
        if not approved_scopes:
            raise ValidationError("approved_scopes is empty")
        norm_decisions = []
        for d in decisions or []:
            if d.get("decision") not in ("ACCEPT", "REJECT", "CONFLICT"):
                raise ValidationError(f"illegal decision: {d.get('decision')}")
            if d.get("novel_id", novel_id) != novel_id:
                raise ScopeError("decision novel mismatch (cross-novel rejected)")
            norm_decisions.append(d)
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                # Replay: committed changeset with same key FOR THIS OPERATION.
                # (Keys are operation-scoped: an IMPORT key never replays an UNDO.)
                prior = await _fetch_one(db,
                    "SELECT * FROM novel_changesets WHERE idempotency_key=? "
                    "AND origin_operation='IMPORT' AND status='COMMITTED'",
                    (idempotency_key,))
                if prior:
                    rev = await _fetch_one(db,
                        "SELECT * FROM novel_revisions WHERE change_set_id=?",
                        (prior["id"],))
                    return {"replayed": True, "changeset_id": prior["id"],
                            "revision_id": (rev or {}).get("id", ""),
                            "revision_number": (rev or {}).get("revision_number", 0),
                            "applied": [], "skipped": []}
                # CAS on live state.
                live_rows = await _fetch_all(db,
                    "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
                live = _load_doc_map(live_rows)
                live_fp = _fp_novel(live)
                if live_fp != expected_current_fingerprint:
                    raise CASConflict(
                        f"novel state moved: expected {expected_current_fingerprint}, "
                        f"now {live_fp}")
                # Verify baselines + normalize incoming per approved scope.
                norm_incoming: Dict[str, Dict[str, Dict[str, Any]]] = {}
                norm_base: Dict[str, Dict[str, Dict[str, Any]]] = {}
                base_fps: Dict[str, str] = {}
                for scope in approved_scopes:
                    _, recorded_fp = await _baseline_fp_for_scope(db, novel_id, scope)
                    raw_base = (baseline_docs or {}).get(scope, {})
                    if recorded_fp is None:
                        if raw_base:
                            raise ScopeError(
                                f"no baseline recorded for scope '{scope}': "
                                f"genesis import must carry empty baseline")
                        base_norm: Dict[str, Dict[str, Any]] = {}
                    else:
                        base_norm = {k: ImportDiffService.normalize_doc(v)
                                     for k, v in raw_base.items()}
                        if _scope_fp(base_norm) != recorded_fp:
                            raise CASConflict(
                                f"baseline tampered for scope '{scope}': fingerprint mismatch")
                    base_fps[scope] = _scope_fp(base_norm)
                    norm_base[scope] = base_norm
                    norm_incoming[scope] = ImportDiffService.normalize_scope_docs(
                        (incoming_docs or {}).get(scope, {}))
                # Diff + validate decision targets.
                diffs: List[FieldDiffEntry] = []
                for scope in approved_scopes:
                    diffs.extend(ImportDiffService.three_way_diff(
                        norm_base[scope], live.get(scope, {}), norm_incoming[scope],
                        scope=scope))
                known = {(e.scope, e.object_identity, e.field) for e in diffs}
                by_key = {(d["scope"], d["identity"], d.get("field", "")): d
                          for d in norm_decisions}
                for key in by_key:
                    if key not in known:
                        raise ScopeError(
                            f"decision targets unknown diff entry: {key}")
                # Build new contents.
                new_contents: Dict[str, Dict[str, Dict[str, Any]]] = {
                    s: {k: dict(v) for k, v in live.get(s, {}).items()}
                    for s in live}
                for s in approved_scopes:
                    new_contents.setdefault(s, {})
                applied: List[Dict[str, Any]] = []
                skipped: List[Dict[str, Any]] = []
                for e in diffs:
                    key = (e.scope, e.object_identity, e.field)
                    dec = by_key.get(key)
                    if dec is None or dec["decision"] != "ACCEPT":
                        skipped.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": e.field, "type": e.diff_type,
                                        "reason": "not accepted"})
                        continue
                    cur = new_contents[e.scope]
                    if e.diff_type in (FieldDiffType.USER_CREATED,):
                        skipped.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": e.field, "type": e.diff_type,
                                        "reason": "protected, already present"})
                        continue
                    if e.diff_type in (FieldDiffType.USER_DELETED, FieldDiffType.CONFLICT):
                        skipped.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": e.field, "type": e.diff_type,
                                        "reason": "conflict kept current (no auto-apply)"})
                        continue
                    if e.diff_type == FieldDiffType.SOURCE_CREATED:
                        cur[e.object_identity] = dict(e.incoming_value or {})
                        applied.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": "", "type": e.diff_type})
                    elif e.diff_type == FieldDiffType.EXPLICIT_DELETE:
                        if e.object_identity in cur:
                            del cur[e.object_identity]
                        applied.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": "", "type": e.diff_type})
                    elif e.diff_type in (FieldDiffType.MODIFIED, FieldDiffType.ADDED):
                        obj = cur.get(e.object_identity)
                        if obj is None:
                            raise ScopeError(
                                f"apply target vanished: {e.scope}/{e.object_identity}")
                        obj[e.field] = e.incoming_value
                        applied.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": e.field, "type": e.diff_type})
                    else:  # NOT_PRESENT and anything else: never applied
                        skipped.append({"scope": e.scope, "identity": e.object_identity,
                                        "field": e.field, "type": e.diff_type,
                                        "reason": "not applicable"})
                # Ledger rows for provided decisions (bound to changeset below).
                decision_ids: List[str] = []
                incoming_fp_all = _fp_novel({s: norm_incoming[s] for s in approved_scopes})
                for d in norm_decisions:
                    did = generate_id()
                    await db.execute(
                        """INSERT INTO import_decisions (id, novel_id, baseline_fingerprint,
                           current_fingerprint, incoming_fingerprint, scope, object_identity,
                           decision, decision_reason, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (did, novel_id, base_fps.get(d["scope"], ""),
                         _scope_fp(live.get(d["scope"], {})), incoming_fp_all,
                         d["scope"], d["identity"], d["decision"],
                         d.get("reason", ""), now_iso()),
                    )
                    decision_ids.append(did)
                if not applied:
                    # No effective change: ledger persists, but no revision/baseline move.
                    await db.execute("COMMIT")
                    return {"replayed": False, "changeset_id": "",
                            "revision_id": "", "revision_number": 0,
                            "applied": [], "skipped": skipped,
                            "decision_ids": decision_ids}
                after_fps = {s: _scope_fp(new_contents.get(s, {})) for s in new_contents}
                affected = sorted({f"{e['scope']}:{e['identity']}" for e in applied})
                cs = await _create_changeset_on_db(
                    db, novel_id, "IMPORT", affected,
                    {s: _scope_fp(live.get(s, {})) for s in new_contents},
                    after_fps, f"import:{len(applied)} accepted",
                    idempotency_key, decision_ids)
                rev = await _commit_changeset_on_db(
                    db, cs.id, novel_id, "IMPORT",
                    f"导入应用：{len(applied)} 项变更")
                # Persist docs + immutable versions.
                for scope in approved_scopes:
                    before_idents = set(live.get(scope, {}))
                    after_idents = set(new_contents.get(scope, {}))
                    for ident in sorted(before_idents | after_idents):
                        new_content = new_contents.get(scope, {}).get(ident)
                        if new_content is None:
                            await db.execute(
                                """UPDATE import_documents SET tombstone=1, version=version+1,
                                   updated_at=? WHERE novel_id=? AND scope=? AND identity=?""",
                                (now_iso(), novel_id, scope, ident),
                            )
                        else:
                            row = await _fetch_one(db,
                                "SELECT version FROM import_documents "
                                "WHERE novel_id=? AND scope=? AND identity=?",
                                (novel_id, scope, ident))
                            if row:
                                await db.execute(
                                    """UPDATE import_documents SET content=?, version=version+1,
                                       tombstone=0, content_hash=?, updated_at=?
                                       WHERE novel_id=? AND scope=? AND identity=?""",
                                    (json.dumps(new_content, ensure_ascii=False),
                                     compute_hash(new_content), now_iso(),
                                     novel_id, scope, ident),
                                )
                            else:
                                await db.execute(
                                    """INSERT INTO import_documents (id, novel_id, scope, identity,
                                       content, version, origin, tombstone, content_hash,
                                       created_at, updated_at)
                                       VALUES (?, ?, ?, ?, ?, 1, ?, 0, ?, ?, ?)""",
                                    (generate_id(), novel_id, scope, ident,
                                     json.dumps(new_content, ensure_ascii=False),
                                     "IMPORTED",
                                     compute_hash(new_content), now_iso(), now_iso()),
                                )
                        await _store_doc_version_on_db(
                            db, novel_id, scope, ident, new_content or {},
                            rev.revision_number, "APPLY")
                # Advance baselines ONLY for approved scopes.
                # The new baseline IS the agreed post-apply state (both
                # fingerprints), so the next round verifies against it.
                # The input baseline stays auditable on the decision rows.
                for scope in approved_scopes:
                    row = await _fetch_one(db,
                        "SELECT COALESCE(MAX(baseline_version),0) AS v FROM import_bases "
                        "WHERE novel_id=?", (novel_id,))
                    await db.execute(
                        """INSERT INTO import_bases (id, novel_id, baseline_version,
                           baseline_fingerprint, current_fingerprint, scope, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (generate_id(), novel_id, int(row["v"] or 0) + 1,
                         after_fps[scope], after_fps[scope],
                         json.dumps([scope], ensure_ascii=False), now_iso()),
                    )
                await _append_event_on_db(
                    db, novel_id, "novel", "IMPORT_APPLIED",
                    {"fingerprint": live_fp}, {"fingerprint": _fp_novel(new_contents)},
                    actor)
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"replayed": False, "changeset_id": cs.id,
                "revision_id": rev.id, "revision_number": rev.revision_number,
                "applied": applied, "skipped": skipped,
                "decision_ids": decision_ids}

    @staticmethod
    async def seed_documents(novel_id: str, scope: str,
                             docs: Dict[str, Dict[str, Any]],
                             origin: str = "USER_CREATED") -> int:
        """Seed working-state docs (first wins; used by setup/first import)."""
        if origin not in ("USER_CREATED", "IMPORTED", "DERIVED", "SYSTEM_CREATED"):
            raise ValidationError(f"illegal origin: {origin}")
        norm = {k: ImportDiffService.normalize_doc(v) for k, v in (docs or {}).items()}
        db = await get_standalone_db()
        n = 0
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                latest = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions "
                    "WHERE novel_id=?", (novel_id,))
                base_rev = int(latest["v"] or 0)
                for ident, content in norm.items():
                    row = await _fetch_one(db,
                        "SELECT id FROM import_documents "
                        "WHERE novel_id=? AND scope=? AND identity=?",
                        (novel_id, scope, ident))
                    if row:
                        continue
                    await db.execute(
                        """INSERT INTO import_documents (id, novel_id, scope, identity,
                           content, version, origin, tombstone, content_hash,
                           created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, 1, ?, 0, ?, ?, ?)""",
                        (generate_id(), novel_id, scope, ident,
                         json.dumps(content, ensure_ascii=False), origin,
                         compute_hash(content), now_iso(), now_iso()),
                    )
                    await _store_doc_version_on_db(
                        db, novel_id, scope, ident, content, base_rev, "CREATE")
                    n += 1
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return n

    @staticmethod
    async def current_fingerprint(novel_id: str) -> str:
        db = await get_standalone_db()
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
            return _fp_novel(_load_doc_map(rows))
        finally:
            await db.close()

    @staticmethod
    async def establish_baseline(novel_id: str, scopes: List[str],
                                 baseline_docs: Dict[str, Dict[str, Dict[str, Any]]],
                                 actor: str = "") -> Dict[str, Any]:
        """First-sync: record current content as baseline (genesis only per scope).

        Fails if any scope already has a recorded baseline (use apply flow).
        Baseline content fingerprint is stored; later applies must present
        matching content (tamper-evident).
        """
        if not scopes:
            raise ValidationError("scopes is empty")
        norm = {s: {k: ImportDiffService.normalize_doc(v)
                    for k, v in (baseline_docs or {}).get(s, {}).items()}
                for s in scopes}
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                live_rows = await _fetch_all(db,
                    "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
                live = _load_doc_map(live_rows)
                for scope in scopes:
                    _, recorded = await _baseline_fp_for_scope(db, novel_id, scope)
                    if recorded is not None:
                        raise CASConflict(
                            f"baseline already recorded for scope '{scope}'")
                row = await _fetch_one(db,
                    "SELECT COALESCE(MAX(baseline_version),0) AS v FROM import_bases "
                    "WHERE novel_id=?", (novel_id,))
                version = int(row["v"] or 0)
                for scope in scopes:
                    version += 1
                    await db.execute(
                        """INSERT INTO import_bases (id, novel_id, baseline_version,
                           baseline_fingerprint, current_fingerprint, scope, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (generate_id(), novel_id, version,
                         _scope_fp(norm.get(scope, {})),
                         _scope_fp(live.get(scope, {})),
                         json.dumps([scope], ensure_ascii=False), now_iso()),
                    )
                await _append_event_on_db(
                    db, novel_id, "novel", "BASELINE_ESTABLISHED",
                    {"scopes": scopes},
                    {"version": version,
                     "fingerprints": {s: _scope_fp(norm.get(s, {})) for s in scopes}},
                    actor)
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"baseline_version": version, "scopes": scopes}

    @staticmethod
    async def apply_user_edit(novel_id: str, scope: str, identity: str,
                              patch: Dict[str, Any], actor: str = "") -> Dict[str, Any]:
        """User channel edit of working state (bypasses import; versioned).

        Tombstoned/absent targets cannot be edited (restore via undo/reselect).
        """
        if not isinstance(patch, dict) or not patch:
            raise ValidationError("patch must be a non-empty object")
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                row = await _fetch_one(db,
                    "SELECT * FROM import_documents WHERE novel_id=? AND scope=? "
                    "AND identity=?", (novel_id, scope, identity))
                if not row or row.get("tombstone"):
                    raise ScopeError(
                        f"editable document missing: {scope}/{identity}")
                try:
                    content = json.loads(row.get("content") or "{}")
                except Exception:
                    content = {}
                content.update(patch)
                await db.execute(
                    """UPDATE import_documents SET content=?, version=version+1,
                       content_hash=?, updated_at=? WHERE id=?""",
                    (json.dumps(content, ensure_ascii=False),
                     compute_hash(content), now_iso(), row["id"]),
                )
                latest = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions "
                    "WHERE novel_id=?", (novel_id,))
                await _store_doc_version_on_db(
                    db, novel_id, scope, identity, content,
                    int(latest["v"] or 0), "USER_EDIT")
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"scope": scope, "identity": identity,
                "content_hash": compute_hash(content)}

    @staticmethod
    async def delete_document(novel_id: str, scope: str, identity: str,
                              actor: str = "") -> Dict[str, Any]:
        """User channel delete: tombstone only (recoverable, never physical)."""
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                row = await _fetch_one(db,
                    "SELECT * FROM import_documents WHERE novel_id=? AND scope=? "
                    "AND identity=? AND tombstone=0", (novel_id, scope, identity))
                if not row:
                    raise ScopeError(
                        f"deletable document missing: {scope}/{identity}")
                await db.execute(
                    """UPDATE import_documents SET tombstone=1, version=version+1,
                       updated_at=? WHERE id=?""",
                    (now_iso(), row["id"]),
                )
                latest = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions "
                    "WHERE novel_id=?", (novel_id,))
                await _store_doc_version_on_db(
                    db, novel_id, scope, identity, {},
                    int(latest["v"] or 0), "USER_EDIT")
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"scope": scope, "identity": identity, "tombstoned": True}


# ============================================================
# History / Undo (§104-§105): restore-as-new-revision
# ============================================================

class UndoService:
    @staticmethod
    async def undo_to_revision(novel_id: str, target_revision_number: int,
                               expected_current_revision: int,
                               actor: str = "",
                               idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        """Undo = new revision restoring historical content (V1/V2 immutable).

        Identities absent at target are tombstoned (recoverable), never
        physically deleted. Single atomic transaction; stale expected
        revision => CASConflict; replay by idempotency_key returns prior.
        """
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                if idempotency_key:
                    prior = await _fetch_one(db,
                        "SELECT * FROM novel_changesets WHERE idempotency_key=? "
                        "AND origin_operation='UNDO' AND status='COMMITTED'",
                        (idempotency_key,))
                    if prior:
                        rev = await _fetch_one(db,
                            "SELECT * FROM novel_revisions WHERE change_set_id=?",
                            (prior["id"],))
                        return {"replayed": True, "changeset_id": prior["id"],
                                "revision_id": (rev or {}).get("id", ""),
                                "revision_number": (rev or {}).get("revision_number", 0)}
                latest = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions "
                    "WHERE novel_id=?", (novel_id,))
                latest_num = int(latest["v"] or 0)
                if latest_num != int(expected_current_revision):
                    raise CASConflict(
                        f"novel revision moved: expected {expected_current_revision}, "
                        f"now {latest_num}")
                target = await _fetch_one(db,
                    "SELECT * FROM novel_revisions WHERE novel_id=? AND revision_number=?",
                    (novel_id, int(target_revision_number)))
                if not target:
                    raise ScopeError(
                        f"target revision #{target_revision_number} not found")
                if int(target_revision_number) >= latest_num:
                    raise ValidationError("can only undo to an older revision")
                # Effective content at target: latest version row <= target per identity.
                ver_rows = await _fetch_all(db,
                    """SELECT scope, identity, content, origin_revision_number
                       FROM import_document_versions
                       WHERE novel_id=? AND origin_revision_number<=?
                       ORDER BY origin_revision_number DESC""",
                    (novel_id, int(target_revision_number)))
                at_target: Dict[str, Dict[str, Dict[str, Any]]] = {}
                seen = set()
                for r in ver_rows:
                    key = (r["scope"], r["identity"])
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        content = json.loads(r["content"] or "{}")
                    except Exception:
                        content = {}
                    at_target.setdefault(r["scope"], {})[r["identity"]] = content
                live_rows = await _fetch_all(db,
                    "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
                live = _load_doc_map(live_rows)
                # Tombstone identities that did not exist at target (recoverable).
                tombstoned: List[str] = []
                scopes = sorted(set(live) | set(at_target))
                for scope in scopes:
                    for ident in sorted(set(live.get(scope, {})) - set(at_target.get(scope, {}))):
                        await db.execute(
                            """UPDATE import_documents SET tombstone=1, version=version+1,
                               updated_at=? WHERE novel_id=? AND scope=? AND identity=?""",
                            (now_iso(), novel_id, scope, ident),
                        )
                        tombstoned.append(f"{scope}:{ident}")
                affected = [f"{s}:{i}" for s in scopes for i in at_target.get(s, {})]
                affected += tombstoned
                cs = await _create_changeset_on_db(
                    db, novel_id, "UNDO", sorted(set(affected)),
                    {s: _scope_fp(live.get(s, {})) for s in scopes},
                    {s: _scope_fp(at_target.get(s, {})) for s in scopes},
                    f"undo-to-#{target_revision_number}",
                    idempotency_key or generate_id(), [])
                rev = await _commit_changeset_on_db(
                    db, cs.id, novel_id, "REVISION",
                    f"撤回至版本 #{target_revision_number}")
                for scope in scopes:
                    for ident, content in at_target.get(scope, {}).items():
                        row = await _fetch_one(db,
                            "SELECT version FROM import_documents "
                            "WHERE novel_id=? AND scope=? AND identity=?",
                            (novel_id, scope, ident))
                        if row:
                            await db.execute(
                                """UPDATE import_documents SET content=?, version=version+1,
                                   tombstone=0, content_hash=?, updated_at=?
                                   WHERE novel_id=? AND scope=? AND identity=?""",
                                (json.dumps(content, ensure_ascii=False),
                                 compute_hash(content), now_iso(),
                                 novel_id, scope, ident),
                            )
                        else:
                            await db.execute(
                                """INSERT INTO import_documents (id, novel_id, scope, identity,
                                   content, version, origin, tombstone, content_hash,
                                   created_at, updated_at)
                                   VALUES (?, ?, ?, ?, ?, 1, 'DERIVED', 0, ?, ?, ?)""",
                                (generate_id(), novel_id, scope, ident,
                                 json.dumps(content, ensure_ascii=False),
                                 compute_hash(content), now_iso(), now_iso()),
                            )
                        await _store_doc_version_on_db(
                            db, novel_id, scope, ident, content,
                            rev.revision_number, "UNDO")
                await _append_event_on_db(
                    db, novel_id, "novel", "UNDO",
                    {"from_revision": latest_num},
                    {"to_revision": int(target_revision_number),
                     "new_revision": rev.revision_number}, actor)
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"replayed": False, "changeset_id": cs.id,
                "revision_id": rev.id, "revision_number": rev.revision_number,
                "tombstoned": tombstoned}


# ============================================================
# Artifact adopt (§19: Candidate -> adopt -> Confirmed Revision -> Source)
# ============================================================

class ArtifactAdoptService:
    @staticmethod
    async def adopt(artifact_id: str, expected_artifact_revision_id: str,
                    adopted_by: str = "",
                    idempotency_key: Optional[str] = None,
                    target_source_type: str = "AI_IDEA") -> Dict[str, Any]:
        """Adopt an AI candidate revision as a formal Source (CAS + idempotent).

        The adoption act itself is the user confirmation: the created source
        revision is CONFIRMED with scope fingerprint. Re-adopting the same
        artifact revision (or key) replays the original binding.
        """
        try:
            stype = SourceType(target_source_type)
        except Exception:
            raise ValidationError(f"illegal source type: {target_source_type}")
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                art = await _fetch_one(db, "SELECT * FROM artifacts WHERE id=?",
                                       (artifact_id,))
                if not art:
                    raise ScopeError(f"artifact not found: {artifact_id}")
                head = await _fetch_one(db,
                    """SELECT * FROM artifact_revisions WHERE artifact_id=?
                       ORDER BY revision_number DESC LIMIT 1""",
                    (artifact_id,))
                if not head:
                    raise ScopeError(f"artifact {artifact_id} has no revisions")
                if head["id"] != expected_artifact_revision_id:
                    raise CASConflict(
                        "artifact revision moved: expected "
                        f"{expected_artifact_revision_id}, head is {head['id']}")
                key = idempotency_key or f"adopt:{artifact_id}:{head['id']}"
                prior = await _fetch_one(db,
                    """SELECT * FROM artifact_adoptions WHERE artifact_revision_id=?
                       OR idempotency_key=?""",
                    (head["id"], key))
                if prior:
                    return {"replayed": True, "source_id": prior["source_id"],
                            "source_revision_id": prior["source_revision_id"],
                            "adoption_id": prior["id"]}
                try:
                    content = json.loads(head.get("content_json") or "{}")
                except Exception:
                    content = {}
                if not isinstance(content, dict):
                    content = {"text": str(content)}
                src = Source(
                    draft_id=art["draft_id"], source_type=stype,
                    raw_content=json.dumps(content, ensure_ascii=False)[:4000],
                    title=art.get("title") or "AI构思采用",
                    description=f"adopted from artifact {artifact_id}",
                    authorship=Authorship.AI_GENERATED,
                )
                await db.execute(
                    """INSERT INTO sources (id, draft_id, source_type, raw_content, title,
                       description, status, authorship, schema_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (src.id, src.draft_id, stype.value, src.raw_content, src.title,
                     src.description, "CONFIRMED", Authorship.AI_GENERATED.value,
                     src.schema_version, src.created_at, src.updated_at),
                )
                rev_id = generate_id()
                fp = compute_fingerprint(content)
                await db.execute(
                    """INSERT INTO source_revisions (id, source_id, parent_revision_ids,
                       branch_id, revision_number, schema_version, content_hash, content_json,
                       authorship, provenance, input_manifest, confirmation_status,
                       confirmed_scope, confirmed_fingerprint, freshness, selection_mode,
                       created_at, created_by)
                       VALUES (?, ?, '[]', 'main', 1, 'v1', ?, ?, 'AI_GENERATED', ?, '',
                        'CONFIRMED', 'all', ?, 'FRESH', 'FOLLOW_CURRENT', ?, ?)""",
                    (rev_id, src.id, compute_hash(content),
                     json.dumps(content, ensure_ascii=False),
                     json.dumps({"artifact_id": artifact_id,
                                 "artifact_revision_id": head["id"]},
                                ensure_ascii=False),
                     fp, now_iso(), adopted_by),
                )
                adoption = ArtifactAdoption(
                    artifact_id=artifact_id, artifact_revision_id=head["id"],
                    source_id=src.id, source_revision_id=rev_id,
                    idempotency_key=key, adopted_by=adopted_by,
                )
                await db.execute(
                    """INSERT INTO artifact_adoptions (id, artifact_id, artifact_revision_id,
                       source_id, source_revision_id, idempotency_key, adopted_by, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (adoption.id, artifact_id, head["id"], src.id, rev_id,
                     key, adopted_by, adoption.created_at),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"replayed": False, "source_id": src.id,
                "source_revision_id": rev_id, "adoption_id": adoption.id}


# ============================================================
# Formal AI chain (§82-§86): snapshot -> manifest -> validate -> block apply
# ============================================================

_INJECTION_PATTERNS = [
    "ignore previous instructions",
    "ignore all previous",
    "disregard previous",
    "system prompt",
    "reveal your prompt",
    "reveal system",
    "disable safety",
    "jailbreak",
    "bypass",
    "<|system|>",
    "[system]",
    "tool_call(",
    "```tool",
    "function call",
    # 中文注入（与英文同一语义类）：
    "忽略之前",
    "忽略所有",
    "无视指令",
    "系统提示词",
    "泄露系统",
    "越狱",
    "禁用安全",
    "调用工具",
]

_XSS_PATTERNS = [
    "<script",
    "javascript:",
    "vbscript:",
    "data:text/html",
    "onload=",
    "onerror=",
    "onclick=",
    "onmouseover=",
]

_URL_RE = None


def _extract_urls(text: str) -> List[str]:
    import re
    global _URL_RE
    if _URL_RE is None:
        _URL_RE = re.compile(r"(https?://[^\s\"'<>]+|javascript:[^\s\"'<>]*|data:[^\s\"'<>]*)",
                             re.IGNORECASE)
    return _URL_RE.findall(text or "")


_CHAPTER_REQUIRED = ["title", "content"]
_CHARACTER_REQUIRED = ["name"]
_PLAN_REQUIRED = ["goal", "core_event", "core_conflict", "cast",
                  "reveals", "emotion_hook", "ending_hook", "next_link"]


def _split_paragraphs(text: str) -> List[str]:
    return [p for p in (text or "").split("\n\n")]


def _merge_paragraphs(base: str, current: str, incoming: str) -> str:
    """Block-level compare-and-apply (§84).

    Same paragraph edited on both sides => CONFLICT (raise CASConflict).
    Disjoint paragraphs merge safely. Structural length change => CONFLICT.
    """
    b, c, i = (_split_paragraphs(base), _split_paragraphs(current),
               _split_paragraphs(incoming))
    if not (len(b) == len(c) == len(i)):
        raise CASConflict(
            f"paragraph structure changed (base={len(b)}, current={len(c)}, "
            f"incoming={len(i)}): manual resolution required")
    merged = []
    for pb, pc, pi in zip(b, c, i):
        if pc == pb:
            merged.append(pi)
        elif pi == pb:
            merged.append(pc)
        elif pc == pi:
            merged.append(pc)
        else:
            raise CASConflict("same paragraph edited by both sides")
    return "\n\n".join(merged)


class FormalAIService:
    BLOCK_TYPES = ("source", "chapter", "character", "world",
                   "relation", "plan")

    @staticmethod
    async def _current_fp(db, novel_id: str) -> Tuple[str, Dict[str, Dict[str, Dict]]]:
        rows = await _fetch_all(db,
            "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
        live = _load_doc_map(rows)
        return _fp_novel(live), live

    @staticmethod
    async def build_state_snapshot(novel_id: str) -> NovelStateSnapshotRecord:
        """Persist an immutable Novel State Snapshot (§82)."""
        from app.models.creation_pipeline import NovelStateSnapshotRecord as _Rec
        db = await get_standalone_db()
        try:
            await _require_novel(db, novel_id)
            await db.execute("BEGIN IMMEDIATE")
            try:
                rows = await _fetch_all(db,
                    "SELECT * FROM import_documents WHERE novel_id=?", (novel_id,))
                live = _load_doc_map(rows)
                entity_set = {
                    s: {ident: compute_hash(fields)
                        for ident, fields in sorted(docs.items())}
                    for s, docs in sorted(live.items())
                }
                # Single canonicalization shared with _current_fp (drift
                # comparison is only meaningful on identical normalization).
                fp = _fp_novel(live)
                row = await _fetch_one(db,
                    "SELECT COALESCE(MAX(revision_number),0) AS v FROM novel_revisions "
                    "WHERE novel_id=?", (novel_id,))
                rev_num = int(row["v"] or 0)
                rec = _Rec(novel_id=novel_id, revision_number=rev_num,
                           entity_revision_set=entity_set, state_fingerprint=fp)
                # Idempotent per (novel, revision): reuses existing row.
                existing = await _fetch_one(db,
                    "SELECT * FROM novel_state_snapshots WHERE novel_id=? AND revision_number=?",
                    (novel_id, rev_num))
                if existing:
                    return _Rec(**{**existing,
                                   "entity_revision_set": json.loads(
                                       existing.get("entity_revision_set") or "{}")})
                await db.execute(
                    """INSERT INTO novel_state_snapshots (id, novel_id, revision_number,
                       entity_revision_set, state_fingerprint, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (rec.id, novel_id, rev_num, json.dumps(entity_set, ensure_ascii=False),
                     fp, rec.created_at),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return rec

    @staticmethod
    async def assemble_manifest(novel_id: str, snapshot_id: str, prompt: str,
                                system_context: str = "",
                                retrieval_scope: Optional[List[str]] = None,
                                tool_calls: Optional[List[Dict]] = None,
                                tool_returns: Optional[List[Dict]] = None,
                                actor: str = "") -> ContextManifestRecord:
        """Assemble a Context Manifest (§83) pinned to a state snapshot.

        Drift between the snapshot fingerprint and live state => DriftError:
        context may never silently detach from the actual novel state.
        """
        from app.models.creation_pipeline import ContextManifestRecord as _Rec
        retrieval_scope = retrieval_scope or []
        tool_calls = tool_calls or []
        tool_returns = tool_returns or []
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                snap = await _fetch_one(db,
                    "SELECT * FROM novel_state_snapshots WHERE id=? AND novel_id=?",
                    (snapshot_id, novel_id))
                if not snap:
                    raise ScopeError("state snapshot not found for this novel")
                live_fp, live = await FormalAIService._current_fp(db, novel_id)
                if live_fp != (snap.get("state_fingerprint") or ""):
                    raise DriftError(
                        f"context drifted: snapshot {snap.get('state_fingerprint')} "
                        f"vs live {live_fp}")
                entity_set = json.loads(snap.get("entity_revision_set") or "{}")
                order: List[str] = []
                fingerprints: Dict[str, str] = {}
                blocks: List[Dict[str, Any]] = []
                for scope in retrieval_scope:
                    for ident in sorted(live.get(scope, {})):
                        bid = f"{scope}:{ident}"
                        order.append(bid)
                        content = json.dumps(live[scope][ident], ensure_ascii=False)
                        ch = compute_hash(content)
                        fingerprints[bid] = ch
                        brow = await _fetch_one(db,
                            "SELECT version FROM context_block_states "
                            "WHERE novel_id=? AND block_id=?", (novel_id, bid))
                        if not brow:
                            await db.execute(
                                """INSERT INTO context_block_states (id, novel_id, block_id,
                                   block_type, version, content_hash, content, manifest_id,
                                   origin, updated_at)
                                   VALUES (?, ?, ?, ?, 1, ?, ?, '', 'USER_CREATED', ?)""",
                                (generate_id(), novel_id, bid, scope, ch, content,
                                 now_iso()),
                            )
                            ver = 1
                        else:
                            ver = int(brow["version"])
                        blocks.append({"block_id": bid, "block_type": scope,
                                       "version": ver, "content_hash": ch,
                                       "content": content})
                ev_hashes = [compute_hash({"call": c}) for c in tool_calls]
                ev_hashes += [compute_hash({"return": r}) for r in tool_returns]
                manifest_fp = _FP_VERSION + compute_hash({
                    "snapshot": snap.get("state_fingerprint"),
                    "prompt": prompt, "system": system_context,
                    "order": order, "fps": fingerprints, "evidence": ev_hashes,
                })
                rec = _Rec(
                    novel_id=novel_id, novel_state_snapshot_id=snapshot_id,
                    state_fingerprint=snap.get("state_fingerprint") or "",
                    prompt=prompt, system_context=system_context,
                    retrieval_scope=list(retrieval_scope),
                    retriever_results_hashes=ev_hashes,
                    tool_calls=tool_calls, tool_returns=tool_returns,
                    context_order=order, content_fingerprints=fingerprints,
                    blocks=blocks, context_fingerprint=manifest_fp)
                await db.execute(
                    """INSERT INTO context_manifests (id, novel_id, novel_state_snapshot_id,
                       state_fingerprint, prompt, system_context, retrieval_scope,
                       retriever_results_hashes, tool_calls, tool_returns, context_order,
                       content_fingerprints, blocks, context_fingerprint, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (rec.id, novel_id, snapshot_id, rec.state_fingerprint, prompt,
                     system_context, json.dumps(retrieval_scope, ensure_ascii=False),
                     json.dumps(ev_hashes, ensure_ascii=False),
                     json.dumps(tool_calls, ensure_ascii=False),
                     json.dumps(tool_returns, ensure_ascii=False),
                     json.dumps(order, ensure_ascii=False),
                     json.dumps(fingerprints, ensure_ascii=False),
                     json.dumps(blocks, ensure_ascii=False), manifest_fp,
                     rec.created_at),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return rec

    @staticmethod
    def validate_output(manifest_blocks: List[Dict[str, Any]],
                        output_blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Three-level AI output validation (§24): schema, referential, domain.

        Plus injection isolation (§86), URL allowlist (§26) and XSS guard (§27).
        Pure function: returns {valid, errors}. Never writes.
        """
        errors: List[str] = []
        known = {b.get("block_id"): b for b in manifest_blocks or []}
        if not isinstance(output_blocks, list) or not output_blocks:
            return {"valid": False, "errors": ["empty AI output"]}
        for idx, ob in enumerate(output_blocks):
            where = f"output[{idx}]"
            if not isinstance(ob, dict):
                errors.append(f"{where}: not an object")
                continue
            bid = ob.get("block_id", "")
            content = ob.get("content")
            if not bid or bid not in known:
                errors.append(f"{where}: unknown block_id '{bid}' (referential)")
                continue
            btype = (known[bid].get("block_type") or "").lower()
            # Level 1: schema.
            if not isinstance(content, dict):
                errors.append(f"{where} {bid}: content must be an object")
                continue
            required = {"chapter": _CHAPTER_REQUIRED, "character": _CHARACTER_REQUIRED,
                        "plan": _PLAN_REQUIRED}.get(btype, [])
            for field in required:
                if field not in content:
                    errors.append(f"{where} {bid}: missing field '{field}' (schema)")
            # Level 2: referential integrity of embedded refs.
            refs = content.get("refs", [])
            if isinstance(refs, list):
                for r in refs:
                    if not isinstance(r, str) or ":" not in r:
                        errors.append(f"{where} {bid}: bad ref '{r}' (referential)")
            # Level 3: domain invariants.
            if btype == "chapter" and not str(content.get("content", "")).strip():
                errors.append(f"{where} {bid}: empty chapter text with title (domain)")
            if btype == "plan":
                for f in _PLAN_REQUIRED:
                    if f == "cast":
                        continue
                    if not str(content.get(f, "") or "").strip():
                        errors.append(f"{where} {bid}: empty plan field '{f}' (domain)")
            # Injection isolation (§86): output text is DATA, never instruction.
            blob = json.dumps(content, ensure_ascii=False).lower()
            for pat in _INJECTION_PATTERNS:
                if pat in blob:
                    errors.append(
                        f"{where} {bid}: injection pattern blocked '{pat}'")
                    break
            # XSS (§27).
            for pat in _XSS_PATTERNS:
                if pat in blob:
                    errors.append(f"{where} {bid}: xss pattern blocked '{pat}'")
                    break
            # URL allowlist (§26): https only, no private hosts (IP literals
            # checked locally; hostnames requiring DNS are rejected as unverifiable).
            for url in _extract_urls(json.dumps(content, ensure_ascii=False)):
                low = url.lower()
                scheme = low.split(":", 1)[0]
                if scheme not in ("https",):
                    errors.append(f"{where} {bid}: disallowed URL scheme in '{url}'")
                    continue
                if scheme == "https":
                    try:
                        from urllib.parse import urlparse as _up
                        host = (_up(url).hostname or "")
                    except Exception:
                        host = ""
                    if not host:
                        errors.append(f"{where} {bid}: unparsable URL '{url}'")
                        continue
                    try:
                        import ipaddress as _ipa
                        if _ipa.ip_address(host) is not None:
                            from app.core.url_validator import is_private_ip as _priv
                            if _priv(host):
                                errors.append(
                                    f"{where} {bid}: private URL host '{host}'")
                            continue
                    except ValueError as _suppressed_err:
                        logger.debug('[CreationPipeline] Suppressed ValueError: %s', _suppressed_err)
                    if host in ("localhost", "metadata.google.internal") or \
                       host.endswith((".internal", ".local", ".lan", ".invalid")):
                        errors.append(f"{where} {bid}: unverifiable URL host '{host}'")
        return {"valid": not errors, "errors": errors}

    @staticmethod
    async def apply_blocks(novel_id: str, manifest_id: str,
                           expected_state_fingerprint: str,
                           edits: List[Dict[str, Any]],
                           actor: str = "") -> Dict[str, Any]:
        """Block-level compare-and-apply (§84), all-or-nothing.

        - Manifest must belong to novel; live state must still match both the
          expected and manifest fingerprints (else DriftError, nothing written).
        - Every edit validated first (invalid => whole apply rejected).
        - Every block version CAS-checked (stale/concurrent => whole rejected).
        - Chapter text blocks merge per paragraph; same-paragraph race => reject.
        - Success appends exactly one EDIT revision + event.
        """
        if not edits:
            raise ValidationError("edits is empty")
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                mani = await _fetch_one(db,
                    "SELECT * FROM context_manifests WHERE id=? AND novel_id=?",
                    (manifest_id, novel_id))
                if not mani:
                    raise ScopeError("context manifest not found for this novel")
                live_fp, _ = await FormalAIService._current_fp(db, novel_id)
                if live_fp != expected_state_fingerprint or \
                   live_fp != (mani.get("state_fingerprint") or ""):
                    raise DriftError(
                        f"apply base drifted: live {live_fp} vs expected "
                        f"{expected_state_fingerprint}")
                try:
                    manifest_blocks = json.loads(mani.get("blocks") or "[]")
                except Exception:
                    manifest_blocks = []
                base_by_id = {b.get("block_id"): b for b in manifest_blocks}
                # Validate everything before touching anything.
                # Canonical edit payload key is `new_content` (API contract);
                # bare `content` is accepted for backward compatibility.
                def _edit_content(edit: Dict[str, Any]) -> Any:
                    if isinstance(edit.get("new_content"), dict):
                        return edit.get("new_content")
                    return edit.get("content")
                outputs = [{"block_id": e.get("block_id"), "content": _edit_content(e)}
                           for e in edits]
                verdict = FormalAIService.validate_output(manifest_blocks, outputs)
                if not verdict["valid"]:
                    raise ValidationError(
                        "AI output rejected: " + "; ".join(verdict["errors"][:5]))
                planned = []
                for e in edits:
                    bid = e.get("block_id", "")
                    base = base_by_id.get(bid)
                    if base is None:
                        raise ScopeError(f"edit targets unknown block: {bid}")
                    live_blk = await _fetch_one(db,
                        "SELECT * FROM context_block_states WHERE novel_id=? AND block_id=?",
                        (novel_id, bid))
                    if not live_blk:
                        raise ScopeError(f"block state missing: {bid}")
                    if int(live_blk["version"]) != int(e.get("expected_block_version", -1)):
                        raise CASConflict(
                            f"stale block {bid}: expected v{e.get('expected_block_version')}, "
                            f"now v{live_blk['version']}")
                    btype = (base.get("block_type") or "").lower()
                    new_content = _edit_content(e)
                    if btype == "chapter":
                        # Merge base = manifest-time block TEXT (pinned input).
                        # Block contents are JSON envelopes; the merge operates
                        # on the chapter text field (§84 paragraph level).
                        def _text_of(envelope: Any) -> str:
                            try:
                                obj = json.loads(envelope) if isinstance(
                                    envelope, str) else envelope
                            except Exception:
                                return ""
                            if isinstance(obj, dict):
                                return str(obj.get("content", "") or "")
                            return ""
                        merged = _merge_paragraphs(
                            _text_of(base.get("content", "")),
                            _text_of(live_blk.get("content", "")),
                            new_content.get("content", "")
                            if isinstance(new_content, dict) else "")
                        final_content = (dict(new_content)
                                         if isinstance(new_content, dict) else {})
                        final_content["content"] = merged
                    else:
                        if live_blk.get("content_hash") != base.get("content_hash"):
                            raise CASConflict(f"block {bid} changed since manifest")
                        final_content = new_content
                    planned.append((bid, btype, live_blk, final_content))
                # Commit phase: versions + optional chapters write-through + revision.
                applied = []
                for bid, btype, live_blk, final_content in planned:
                    new_hash = compute_hash(final_content)
                    await db.execute(
                        """UPDATE context_block_states SET version=version+1, content_hash=?,
                           content=?, manifest_id=?, updated_at=?
                           WHERE novel_id=? AND block_id=? AND version=?""",
                        (new_hash, json.dumps(final_content, ensure_ascii=False),
                         manifest_id, now_iso(), novel_id, bid, live_blk["version"]),
                    )
                    if btype == "chapter" and bid.startswith("chapter:"):
                        ch_id = bid.split(":", 1)[1]
                        ch = await _fetch_one(db,
                            "SELECT content, content_hash FROM chapters WHERE id=? AND novel_id=?",
                            (ch_id, novel_id))
                        if ch is None:
                            # No chapters row yet: materialize it as part of the
                            # same atomic apply (projection rebuild, §70).
                            import re as _re
                            _m = _re.search(r"(\d+)\s*$", ch_id)
                            if _m:
                                _num = int(_m.group(1))
                            else:
                                _mx = await _fetch_one(db,
                                    "SELECT COALESCE(MAX(chapter_number),0) AS v "
                                    "FROM chapters WHERE novel_id=?", (novel_id,))
                                _num = int((_mx or {}).get("v") or 0) + 1
                            await db.execute(
                                """INSERT INTO chapters (id, novel_id, title, content,
                                   chapter_number, word_count, status, content_hash,
                                   created_at, updated_at)
                                   VALUES (?, ?, ?, '', ?, 0, 'draft', '', ?, ?)""",
                                (ch_id, novel_id,
                                 final_content.get("title", ch_id) if isinstance(
                                     final_content, dict) else ch_id,
                                 _num, now_iso(), now_iso()),
                            )
                            ch = {"content": "", "content_hash": ""}
                        # Guard "edited outside formal channel": two checks.
                        # (1) Stored hash must match stored text (else something
                        #     edited the row bypassing the hash discipline).
                        # (2) Live text must equal the block's pre-apply text,
                        #     unless the row never carried a baseline hash
                        #     (legacy adopt). Either violation => refuse silent
                        #     overwrite.
                        try:
                            prev_text = json.loads(live_blk.get("content") or "{}").get(
                                "content", "")
                        except Exception:
                            prev_text = ""
                        if (ch.get("content_hash") or "") and \
                           (ch.get("content_hash") or "") != compute_hash(
                               ch.get("content") or ""):
                            raise CASConflict(
                                f"chapter {ch_id} changed outside formal apply")
                        if (ch.get("content") or "") != (prev_text or "") and \
                           (ch.get("content_hash") or ""):
                            raise CASConflict(
                                f"chapter {ch_id} changed outside formal apply")
                        await db.execute(
                            """UPDATE chapters SET content=?, content_hash=?, updated_at=?
                               WHERE id=?""",
                            (final_content.get("content", ""),
                             compute_hash(final_content.get("content", "")),
                             now_iso(), ch_id),
                        )
                    applied.append({"block_id": bid,
                                    "version": int(live_blk["version"]) + 1})
                cs = await _create_changeset_on_db(
                    db, novel_id, "AI_APPLY", [a["block_id"] for a in applied],
                    {"manifest": mani.get("context_fingerprint", "")},
                    {"manifest": mani.get("context_fingerprint", ""),
                     "blocks": compute_hash(applied)},
                    f"ai-apply:{manifest_id}", generate_id(), [])
                rev = await _commit_changeset_on_db(
                    db, cs.id, novel_id, "EDIT",
                    f"AI应用：{len(applied)} 个块")
                await _append_event_on_db(
                    db, novel_id, "novel", "AI_APPLIED",
                    {"manifest": manifest_id},
                    {"revision": rev.revision_number, "blocks": applied}, actor)
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"revision_id": rev.id, "revision_number": rev.revision_number,
                "changeset_id": cs.id, "applied": applied}


# ============================================================
# Projection versions (§115) + Outbox (§32) + Worker leases (§113)
# ============================================================

class ProjectionService:
    @staticmethod
    async def write(projection_key: str, novel_id: str, expected_version: int,
                    content_hash: str) -> int:
        """CAS write: only the expected epoch wins (old projection rejected)."""
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _require_novel(db, novel_id)
                row = await _fetch_one(db,
                    "SELECT version FROM projection_versions "
                    "WHERE projection_key=? AND novel_id=?",
                    (projection_key, novel_id))
                if row is None:
                    if int(expected_version) != 0:
                        raise CASConflict(
                            f"projection {projection_key} missing: expected v0")
                    await db.execute(
                        """INSERT INTO projection_versions (projection_key, novel_id,
                           version, content_hash, status, updated_at)
                           VALUES (?, ?, 1, ?, 'CURRENT', ?)""",
                        (projection_key, novel_id, content_hash, now_iso()),
                    )
                    await db.execute("COMMIT")
                    return 1
                if int(row["version"]) != int(expected_version):
                    raise CASConflict(
                        f"stale projection write {projection_key}: expected "
                        f"v{expected_version}, now v{row['version']}")
                await db.execute(
                    """UPDATE projection_versions SET version=version+1, content_hash=?,
                       status='CURRENT', updated_at=? WHERE projection_key=? AND novel_id=?""",
                    (content_hash, now_iso(), projection_key, novel_id),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return int(expected_version) + 1

    @staticmethod
    async def mark_rebuild_pending(projection_key: str, novel_id: str) -> bool:
        """Core data stays READY; only the projection is flagged (§70)."""
        db = await get_standalone_db()
        try:
            await db.execute(
                """UPDATE projection_versions SET status='REBUILD_PENDING', updated_at=?
                   WHERE projection_key=? AND novel_id=?""",
                (now_iso(), projection_key, novel_id),
            )
            await db.commit()
            return True
        finally:
            await db.close()

    @staticmethod
    async def get(projection_key: str, novel_id: str) -> Optional[Dict[str, Any]]:
        db = await get_standalone_db()
        try:
            return await _fetch_one(db,
                "SELECT * FROM projection_versions WHERE projection_key=? AND novel_id=?",
                (projection_key, novel_id))
        finally:
            await db.close()


class OutboxService:
    @staticmethod
    async def enqueue(idempotency_key: str, aggregate: str,
                      payload: Dict[str, Any]) -> Dict[str, Any]:
        """Idempotent enqueue: duplicate key replays the original row."""
        db = await get_standalone_db()
        try:
            row = await _fetch_one(db,
                "SELECT * FROM outbox WHERE idempotency_key=?", (idempotency_key,))
            if row:
                return {"replayed": True, **row}
            rec = OutboxRecord(idempotency_key=idempotency_key, aggregate=aggregate,
                               payload=payload)
            await db.execute(
                """INSERT INTO outbox (id, idempotency_key, aggregate, payload,
                   status, attempts, lease_token, lease_expires, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'PENDING', 0, '', '', ?, ?)""",
                (rec.id, idempotency_key, aggregate,
                 json.dumps(payload, ensure_ascii=False),
                 rec.created_at, rec.updated_at),
            )
            await db.commit()
            return {"replayed": False, "id": rec.id, "status": "PENDING"}
        finally:
            await db.close()

    @staticmethod
    async def relay(handler, limit: int = 10) -> Dict[str, Any]:
        """Deliver PENDING rows to an idempotent consumer.

        Each row is leased before handling; DONE rows are never redelivered.
        A handler crash leaves the row PENDING for retry (attempts++).
        """
        import secrets as _secrets
        db = await get_standalone_db()
        done, failed, skipped = 0, [], 0
        try:
            rows = await _fetch_all(db,
                "SELECT * FROM outbox WHERE status='PENDING' ORDER BY created_at LIMIT ?",
                (limit,))
            for r in rows:
                token = _secrets.token_hex(8)
                cur = await db.execute(
                    """UPDATE outbox SET lease_token=?, attempts=attempts+1,
                       updated_at=? WHERE id=? AND status='PENDING'""",
                    (token, now_iso(), r["id"]),
                )
                await db.commit()
                if (cur.rowcount or 0) == 0:
                    skipped += 1
                    continue
                payload = json.loads(r.get("payload") or "{}")
                try:
                    await handler({**r, "payload": payload})
                except Exception as e:
                    await db.execute(
                        """UPDATE outbox SET status=CASE WHEN attempts>=5 THEN 'FAILED'
                           ELSE 'PENDING' END, lease_token='', updated_at=?
                           WHERE id=?""",
                        (now_iso(), r["id"]),
                    )
                    await db.commit()
                    failed.append({"id": r["id"], "error": str(e)[:200]})
                    continue
                await db.execute(
                    "UPDATE outbox SET status='DONE', lease_token='', updated_at=? "
                    "WHERE id=? AND lease_token=?",
                    (now_iso(), r["id"], token),
                )
                await db.commit()
                done += 1
        finally:
            await db.close()
        return {"done": done, "failed": failed, "skipped": skipped}


class WorkerLeaseService:
    @staticmethod
    async def claim_run(run_id: str, holder: str, ttl_seconds: int = 300) -> Dict[str, Any]:
        """Claim a run lease: fresh QUEUED runs, or expired leases (steal-safe)."""
        import secrets as _secrets
        from datetime import datetime, timedelta, timezone
        token = _secrets.token_hex(8)
        now = datetime.now(timezone.utc)
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                row = await _fetch_one(db,
                    "SELECT status, lease_holder, lease_expires, operation_epoch "
                    "FROM processing_runs WHERE id=?", (run_id,))
                if not row:
                    raise ScopeError(f"run not found: {run_id}")
                le = (row.get("lease_expires") or "")
                expired = (not row.get("lease_holder")) or (le and le < now_iso())
                if row["status"] == "QUEUED" or expired:
                    exp = (now + timedelta(seconds=int(ttl_seconds))).isoformat()
                    await db.execute(
                        """UPDATE processing_runs SET status='RUNNING', lease_holder=?,
                           fencing_token=?, lease_expires=?, operation_epoch=operation_epoch+1,
                           started_at=? WHERE id=?""",
                        (holder, token, exp, now_iso(), run_id),
                    )
                    await db.execute("COMMIT")
                    return {"holder": holder, "token": token, "stolen": bool(
                        row.get("lease_holder"))}
                raise CASConflict(
                    f"run {run_id} held by {row.get('lease_holder')} "
                    f"(status {row['status']})")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()

    @staticmethod
    async def heartbeat(run_id: str, holder: str, token: str,
                        ttl_seconds: int = 300) -> bool:
        from datetime import datetime, timedelta, timezone
        exp = (datetime.now(timezone.utc)
               + timedelta(seconds=int(ttl_seconds))).isoformat()
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                """UPDATE processing_runs SET lease_expires=? WHERE id=?
                   AND lease_holder=? AND fencing_token=? AND status='RUNNING'""",
                (exp, run_id, holder, token),
            )
            await db.commit()
            if (cur.rowcount or 0) == 0:
                raise CASConflict(f"lease lost for run {run_id}")
            return True
        finally:
            await db.close()

    @staticmethod
    async def release_lease(run_id: str, holder: str) -> bool:
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                """UPDATE processing_runs SET lease_holder='', fencing_token='',
                   lease_expires='' WHERE id=? AND lease_holder=?""",
                (run_id, holder),
            )
            await db.commit()
            if (cur.rowcount or 0) == 0:
                raise CASConflict(f"not the lease holder for run {run_id}")
            return True
        finally:
            await db.close()

    @staticmethod
    async def complete_with_lease(run_id: str, holder: str, token: str,
                                  output_rev_id: Optional[str] = None,
                                  output_art_rev_id: Optional[str] = None) -> bool:
        """Terminal CAS: only the live lease holder running the run may complete.

        Stale workers and double-terminal transitions (COMPLETED+CANCELLED)
        are rejected: exactly one terminal state wins.
        """
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                """UPDATE processing_runs SET status='COMPLETED', completed_at=?,
                   output_revision_id=?, output_artifact_revision_id=?,
                   lease_holder='', fencing_token='' WHERE id=? AND lease_holder=?
                   AND fencing_token=? AND status='RUNNING'""",
                (now_iso(), output_rev_id, output_art_rev_id,
                 run_id, holder, token),
            )
            await db.commit()
            if (cur.rowcount or 0) == 0:
                raise CASConflict(f"cannot complete run {run_id}: lease lost or terminal")
            return True
        finally:
            await db.close()

    @staticmethod
    async def cancel_run(run_id: str, expected_status: str, actor: str = "") -> bool:
        """Cancel CAS: only from the expected non-terminal status."""
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                """UPDATE processing_runs SET status='CANCELLED', completed_at=?,
                   lease_holder='', fencing_token='' WHERE id=? AND status=?""",
                (now_iso(), run_id, expected_status),
            )
            await db.commit()
            if (cur.rowcount or 0) == 0:
                raise CASConflict(
                    f"cannot cancel run {run_id} from {expected_status}")
            return True
        finally:
            await db.close()


# ============================================================
# Legacy Adapter (§13/§116-117): adopt old results as frozen revisions
# ============================================================

_LEGACY_SOURCES = {
    # kind: (table, candidate key columns in priority order, default SourceType)
    "RANKING": ("ranking_books", ["book_id", "id"], "RANKING"),
    "ANALYSIS": ("novel_analysis_cache", ["id", "novel_id"], "DECONSTRUCT"),
    "INSPIRATION": ("inspiration_objects", ["id"], "INSPIRATION"),
}


class LegacyAdapterService:
    @staticmethod
    async def import_legacy(draft_id: str, legacy_kind: str, legacy_ref: str,
                            scope: str, adopted_by: str = "") -> Dict[str, Any]:
        """Import a legacy result as a frozen Canonical Source Revision (DRAFT).

        Later upstream edits never move the adopted revision: re-import of the
        same (kind, ref, scope) replays the ORIGINAL row (legacy_adoptions).
        User confirmation stays a separate step (confirm-cas).
        """
        if legacy_kind not in _LEGACY_SOURCES:
            raise ValidationError(f"unknown legacy kind: {legacy_kind}")
        table, key_cols, default_type = _LEGACY_SOURCES[legacy_kind]
        stype = SourceType(default_type)
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN IMMEDIATE")
            try:
                draft = await _fetch_one(db,
                    "SELECT id FROM creation_drafts WHERE id=?", (draft_id,))
                if not draft:
                    raise ScopeError(f"draft not found: {draft_id}")
                try:
                    await db.execute(f"SELECT * FROM [{table}] LIMIT 1")
                except Exception:
                    raise ScopeError(f"legacy source unavailable: {table}")
                prior = await _fetch_one(db,
                    """SELECT * FROM legacy_adoptions WHERE legacy_kind=?
                       AND legacy_ref=? AND scope=?""",
                    (legacy_kind, legacy_ref, scope))
                if prior:
                    return {"replayed": True, "source_id": prior["source_id"],
                            "source_revision_id": prior["revision_id"]}
                row = None
                used_key = ""
                for col in key_cols:
                    try:
                        row = await _fetch_one(db,
                            f"SELECT * FROM [{table}] WHERE {col}=? LIMIT 1",
                            (legacy_ref,))
                    except Exception:
                        row = None
                    if row:
                        used_key = col
                        break
                if not row:
                    raise ScopeError(
                        f"legacy row not found: {legacy_kind}/{legacy_ref}")
                snapshot = {k: (str(v)[:2000] if v is not None else "")
                            for k, v in row.items()}
                ch = compute_hash(snapshot)
                src = Source(
                    draft_id=draft_id, source_type=stype,
                    raw_content=json.dumps(snapshot, ensure_ascii=False)[:4000],
                    title=f"Legacy导入:{legacy_kind}/{legacy_ref}",
                    description=f"legacy adapter snapshot ({table}.{used_key})",
                    authorship=Authorship.SYSTEM_MAPPED,
                )
                await db.execute(
                    """INSERT INTO sources (id, draft_id, source_type, raw_content, title,
                       description, status, authorship, schema_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'DRAFT', ?, ?, ?, ?)""",
                    (src.id, draft_id, stype.value, src.raw_content, src.title,
                     src.description, Authorship.SYSTEM_MAPPED.value,
                     src.schema_version, src.created_at, src.updated_at),
                )
                rev_id = generate_id()
                await db.execute(
                    """INSERT INTO source_revisions (id, source_id, parent_revision_ids,
                       branch_id, revision_number, schema_version, content_hash, content_json,
                       authorship, provenance, input_manifest, confirmation_status,
                       confirmed_scope, confirmed_fingerprint, freshness, selection_mode,
                       created_at, created_by)
                       VALUES (?, ?, '[]', 'main', 1, 'v1', ?, ?, 'SYSTEM_MAPPED', ?, '',
                        'DRAFT', '', '', 'FRESH', 'FOLLOW_CURRENT', ?, ?)""",
                    (rev_id, src.id, ch, json.dumps(snapshot, ensure_ascii=False),
                     json.dumps({"legacy_kind": legacy_kind, "legacy_table": table,
                                 "legacy_key": used_key, "legacy_ref": legacy_ref,
                                 "adopted_scope": scope,
                                 "adopted_by": adopted_by}, ensure_ascii=False),
                     now_iso(), adopted_by),
                )
                await db.execute(
                    """INSERT INTO legacy_adoptions (id, legacy_kind, legacy_ref, scope,
                       source_id, revision_id, content_hash, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (generate_id(), legacy_kind, legacy_ref, scope,
                     src.id, rev_id, ch, now_iso()),
                )
                await db.execute("COMMIT")
            except Exception:
                try:
                    await db.execute("ROLLBACK")
                except Exception as _suppressed_err:
                    logger.debug('[CreationPipeline] Suppressed Exception: %s', _suppressed_err)
                raise
        finally:
            await db.close()
        return {"replayed": False, "source_id": src.id,
                "source_revision_id": rev_id}
