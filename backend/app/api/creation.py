"""
Creation Pipeline API — Full source→integration→incubation→novel pipeline.

Prefix: /api/creation
Tags: 创作来源处理中心
"""
import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.creation_pipeline import (
    Artifact,
    ArtifactRevision,
    ArtifactType,
    SourceType,
    ConflictSeverity,
    ConflictStatus,
    CreationDraft,
    DependencyType,
    IntegrationSnapshot,
    ManifestNode,
    MappingStatus,
    NovelStateSnapshot,
    ProcessingRun,
    Reference,
    SelectionMode,
    Source,
    SourceRevision,
    SourceSet,
    SourceSetMembership,
    SnapshotStatus,
    compute_hash,
    generate_id,
    now_iso,
    Authorship,
    FreshnessStatus,
)
from app.services import creation_pipeline as svc

logger = logging.getLogger(__name__)
# NOTE: no prefix here — main.py mounts with prefix="/api/creation",
# so endpoints are /api/creation/drafts (not /api/creation/creation/drafts).
router = APIRouter(prefix="", tags=["创作来源处理中心"])


# ==================== Helpers ====================

def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


def _err(msg: str, code: int = 400) -> Dict[str, Any]:
    return {"code": code, "message": msg, "data": None}


# ==================== Creation Draft ====================

class DraftCreateReq(BaseModel):
    user_id: str
    title: str = "新作品构思"


class DraftUpdateReq(BaseModel):
    title: Optional[str] = None
    status: Optional[str] = None


@router.post("/drafts")
async def create_draft(req: DraftCreateReq):
    draft = await svc.CreationDraftService.create(req.user_id, req.title)
    return _ok(draft.model_dump())


@router.get("/drafts")
async def list_drafts(user_id: str = Query(...)):
    drafts = await svc.CreationDraftService.list_by_user(user_id)
    return _ok([d.model_dump() for d in drafts])


@router.get("/drafts/{draft_id}")
async def get_draft(draft_id: str):
    draft = await svc.CreationDraftService.get(draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")
    return _ok(draft.model_dump())


@router.patch("/drafts/{draft_id}")
async def update_draft(draft_id: str, req: DraftUpdateReq):
    draft = await svc.CreationDraftService.get(draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")
    updated = await svc.CreationDraftService.update(draft_id, **req.model_dump(exclude_none=True))
    return _ok(updated.model_dump() if updated else None)


@router.post("/drafts/{draft_id}/abandon")
async def abandon_draft(draft_id: str):
    ok = await svc.CreationDraftService.abandon(draft_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Cannot abandon draft (already inactive)")
    return _ok({"draft_id": draft_id, "status": "ABANDONED"})


# ==================== Sources ====================

class SourceCreateReq(BaseModel):
    draft_id: str
    source_type: SourceType  # INSPIRATION | RANKING | DECONSTRUCT | AI_IDEA | LEGACY
    raw_content: str = ""
    title: str = ""
    description: str = ""
    authorship: Authorship = Authorship.USER_AUTHORED


@router.post("/drafts/{draft_id}/sources")
async def create_source(draft_id: str, req: SourceCreateReq):
    if req.draft_id != draft_id:
        raise HTTPException(status_code=400, detail="draft_id mismatch")
    src = Source(
        draft_id=draft_id,
        source_type=req.source_type,
        raw_content=req.raw_content,
        title=req.title,
        description=req.description,
        authorship=req.authorship,
    )
    await svc.SourceService.create(src)
    return _ok(src.model_dump())


@router.get("/drafts/{draft_id}/sources")
async def list_sources(draft_id: str):
    sources = await svc.SourceService.list_by_draft(draft_id)
    return _ok([s.model_dump() for s in sources])


@router.delete("/sources/{source_id}")
async def remove_source(source_id: str):
    ok = await svc.SourceService.remove(source_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Source not found")
    return _ok({"source_id": source_id})


# ==================== Revisions ====================

class RevisionCreateReq(BaseModel):
    source_id: str
    content_json: Dict[str, Any] = Field(default_factory=dict)
    authorship: Authorship = Authorship.USER_AUTHORED
    parent_ids: List[str] = Field(default_factory=list)
    branch: str = "main"
    provenance: str = ""
    input_manifest: str = ""


@router.post("/revisions")
async def create_revision(req: RevisionCreateReq):
    rev = await svc.RevisionService.create_revision(
        source_id=req.source_id,
        content_json=req.content_json,
        authorship=req.authorship,
        parent_ids=req.parent_ids,
        branch=req.branch,
        provenance=req.provenance,
        input_manifest=req.input_manifest,
    )
    return _ok(rev.to_dict())


@router.get("/revisions/{revision_id}")
async def get_revision(revision_id: str):
    rev = await svc.RevisionService.get(revision_id)
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    return _ok(rev.to_dict())


@router.get("/sources/{source_id}/revisions")
async def list_revisions(source_id: str):
    revs = await svc.RevisionService.list_by_source(source_id)
    return _ok([r.to_dict() for r in revs])


@router.post("/revisions/{revision_id}/confirm")
async def confirm_revision(revision_id: str, scope: str = "",
                            expected_version: Optional[int] = None):
    rev = await svc.RevisionService.confirm(revision_id, scope, expected_version)
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    return _ok(rev.to_dict())


class ConfirmCASReq(BaseModel):
    source_id: str
    expected_head_revision_id: str
    scope: str = ""


@router.post("/revisions/{revision_id}/confirm-cas")
async def confirm_revision_cas(revision_id: str, req: ConfirmCASReq):
    """Head-of-source CAS confirm.

    409 when: target missing / already confirmed / caller's view is stale
    (expected head != target) / head moved (a newer revision exists).
    """
    try:
        rev = await svc.RevisionService.confirm_cas(
            req.source_id, revision_id, req.expected_head_revision_id, req.scope)
    except svc.RevisionService.CASConflict as e:
        raise HTTPException(status_code=409, detail=f"CAS conflict: {e}")
    return _ok(rev.to_dict())


@router.post("/revisions/{revision_id}/pin")
async def pin_revision(revision_id: str, mode: SelectionMode = SelectionMode.PINNED_HISTORICAL,
                       expected_current_mode: Optional[str] = Query(None)):
    """Pin with optional CAS: when expected_current_mode is given, a moved
    selection is rejected with 409 instead of silently overwritten."""
    try:
        if expected_current_mode is not None:
            await svc.RevisionService.set_selection_cas(
                revision_id, mode, expected_current_mode)
        else:
            ok = await svc.RevisionService.set_selection(revision_id, mode)
            if not ok:
                raise HTTPException(status_code=404, detail="Revision not found")
    except svc.CASConflict as e:
        raise HTTPException(status_code=409, detail=f"CAS conflict: {e}")
    except svc.ScopeError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _ok({"revision_id": revision_id, "selection_mode": mode.value})


# ==================== Artifacts ====================

class ArtifactCreateReq(BaseModel):
    draft_id: str
    artifact_type: ArtifactType  # LOGIC_RECONSTRUCTION | AI_CONCEPT | FUSION | CANDIDATE
    title: str = ""
    description: str = ""
    source_type: str = "AI_IDEA"
    external_dependencies: str = "NONE"
    provenance: str = ""


@router.post("/drafts/{draft_id}/artifacts")
async def create_artifact(draft_id: str, req: ArtifactCreateReq):
    art = Artifact(
        draft_id=draft_id,
        artifact_type=req.artifact_type,
        source_type=req.source_type,
        title=req.title,
        description=req.description,
        external_dependencies=req.external_dependencies,
        provenance=req.provenance,
    )
    await svc.ArtifactService.create(art)
    return _ok(art.model_dump())


@router.get("/drafts/{draft_id}/artifacts")
async def list_artifacts(draft_id: str):
    arts = await svc.ArtifactService.list_by_draft(draft_id)
    return _ok(arts)


# ==================== Processing Runs ====================

class ProcessingRunCreateReq(BaseModel):
    draft_id: str
    logical_operation_id: str
    operation_type: str
    input_revision_ids: List[str] = Field(default_factory=list)
    input_artifact_ids: List[str] = Field(default_factory=list)
    actual_input_manifest: Dict[str, Any] = Field(default_factory=dict)
    model_provider: str = ""
    model_name: str = ""
    idempotency_key: Optional[str] = None


@router.post("/processing-runs")
async def create_processing_run(req: ProcessingRunCreateReq):
    run = ProcessingRun(
        draft_id=req.draft_id,
        logical_operation_id=req.logical_operation_id,
        operation_type=req.operation_type,
        input_revision_ids=req.input_revision_ids,
        input_artifact_ids=req.input_artifact_ids,
        actual_input_manifest=req.actual_input_manifest,
        model_provider=req.model_provider,
        model_name=req.model_name,
        idempotency_key=req.idempotency_key or generate_id(),
    )
    await svc.ProcessingRunService.create(run)
    return _ok({"id": run.id, "status": run.status.value})


@router.get("/processing-runs/{run_id}")
async def get_processing_run(run_id: str):
    run = await svc.ProcessingRunService.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Processing run not found")
    return _ok(run)


# ==================== References / DAG ====================

class ReferenceCreateReq(BaseModel):
    revision_id: str
    dependency_type: DependencyType = DependencyType.HARD_DEPENDENCY
    normalized_scope: str = ""
    content_fingerprint: str = ""
    provenance_reason: str = ""
    target_processing_id: Optional[str] = None
    target_revision_id: Optional[str] = None
    source_id: Optional[str] = None
    artifact_id: Optional[str] = None


@router.post("/references")
async def create_reference(req: ReferenceCreateReq):
    ref = Reference(
        revision_id=req.revision_id,
        dependency_type=req.dependency_type,
        normalized_scope=req.normalized_scope,
        content_fingerprint=req.content_fingerprint or compute_hash(req.normalized_scope),
        scope_fingerprint=compute_hash(req.normalized_scope),
        provenance_reason=req.provenance_reason,
        target_processing_id=req.target_processing_id,
        target_revision_id=req.target_revision_id,
        source_id=req.source_id,
        artifact_id=req.artifact_id,
    )
    await svc.ReferenceService.create(ref)
    return _ok({"id": ref.id, "is_hard": ref.is_hard})


@router.get("/revisions/{revision_id}/references")
async def list_references(revision_id: str):
    refs = await svc.ReferenceService.list_for_revision(revision_id)
    return _ok([r.model_dump() for r in refs])


@router.get("/revisions/{revision_id}/closure")
async def get_dependency_closure(revision_id: str, depth: int = Query(10, ge=1, le=20)):
    closure = await svc.ReferenceService.get_dependency_closure(revision_id, depth)
    return _ok({"revision_id": revision_id, "closure": list(closure), "count": len(closure)})


@router.post("/references/check-cycle")
async def check_cycle(graph: Dict[str, List[str]]):
    has_cycle = await svc.ReferenceService.detect_cycle(graph)
    return _ok({"has_cycle": has_cycle})


# ==================== Source Set ====================

class SourceSetCreateReq(BaseModel):
    draft_id: str
    name: str = "默认来源集"


class SourceSetAddReq(BaseModel):
    source_id: str
    revision_id: str
    selection_mode: SelectionMode = SelectionMode.FOLLOW_CURRENT
    scope: str = ""


@router.post("/source-sets")
async def create_source_set(req: SourceSetCreateReq):
    ss = await svc.SourceSetService.create(req.draft_id, req.name)
    return _ok(ss.model_dump())


@router.get("/drafts/{draft_id}/source-sets")
async def list_source_sets(draft_id: str):
    db = await svc.get_standalone_db()
    try:
        rows = await db.execute("SELECT * FROM source_sets WHERE draft_id=? ORDER BY created_at", (draft_id,))
        return _ok([dict(r) for r in await rows.fetchall()])
    finally:
        await db.close()


@router.post("/source-sets/{source_set_id}/add")
async def add_to_source_set(source_set_id: str, req: SourceSetAddReq):
    membership = await svc.SourceSetService.add_source(
        source_set_id, req.source_id, req.revision_id,
        req.selection_mode, req.scope,
    )
    return _ok(membership.model_dump())


@router.post("/source-sets/{source_set_id}/remove/{source_id}")
async def remove_from_source_set(source_set_id: str, source_id: str):
    ok = await svc.SourceSetService.remove_source(source_set_id, source_id)
    return _ok({"removed": ok})


@router.post("/source-sets/{source_set_id}/pin/{source_id}")
async def pin_in_source_set(source_set_id: str, source_id: str,
                             revision_id: str = Query(..., alias="revision_id")):
    ok = await svc.SourceSetService.pin_revision(source_set_id, source_id, revision_id)
    return _ok({"pinned": ok})


@router.get("/source-sets/{source_set_id}/active-revisions")
async def get_active_revisions(source_set_id: str):
    ss = await svc.SourceSetService.get(source_set_id)
    if not ss:
        raise HTTPException(status_code=404, detail="SourceSet not found")
    return _ok(ss.get_active_revisions())


# ==================== Freshness ====================

@router.post("/source-sets/{source_set_id}/freshness/recompute")
async def recompute_freshness(source_set_id: str):
    results = await svc.FreshnessService.recompute_for_source_set(source_set_id)
    return _ok(results)


# ==================== Conflict Check ====================

class ConflictAddReq(BaseModel):
    severity: str = "ADVISORY"
    description: str = ""
    affected_scope: str = ""
    source_a_revision: Optional[str] = None
    source_b_revision: Optional[str] = None


@router.post("/drafts/{draft_id}/conflict-check")
async def start_conflict_check(draft_id: str, snapshot_id: Optional[str] = None):
    check = await svc.ConflictCheckService.create_check(draft_id, snapshot_id)
    return _ok({"check_id": check.id, "status": check.status})


@router.post("/conflict-checks/{check_id}/conflict")
async def add_conflict(check_id: str, req: ConflictAddReq):
    conflict = await svc.ConflictCheckService.add_conflict(
        check_id,
        ConflictSeverity(req.severity),
        req.description,
        req.affected_scope,
        req.source_a_revision,
        req.source_b_revision,
    )
    return _ok(conflict.model_dump())


@router.post("/conflict-checks/{check_id}/complete")
async def complete_conflict_check(check_id: str, summary: str = ""):
    check = await svc.ConflictCheckService.complete(check_id, summary)
    return _ok(check.model_dump() if check else None)


@router.get("/conflict-checks/{check_id}")
async def get_conflict_check(check_id: str):
    check = await svc.ConflictCheckService.get(check_id)
    if not check:
        raise HTTPException(status_code=404, detail="Conflict check not found")
    return _ok(check.model_dump())


# ==================== Integration Decision ====================

class IntegrationDecisionReq(BaseModel):
    conflict_id: str
    snapshot_build_fingerprint: str
    selected_outcome: str
    affected_scope: str = ""
    user_action: str = ""
    source_revision_refs: List[str] = Field(default_factory=list)


@router.post("/integration-decisions")
async def create_integration_decision(req: IntegrationDecisionReq):
    from app.models.creation_pipeline import IntegrationDecision as ID
    dec = ID(
        conflict_id=req.conflict_id,
        conflict_check_id="",  # Will be set from conflict
        snapshot_build_fingerprint=req.snapshot_build_fingerprint,
        selected_outcome=req.selected_outcome,
        affected_scope=req.affected_scope,
        user_action=req.user_action,
        source_revision_refs=req.source_revision_refs,
    )
    await svc.IntegrationDecisionService.create(dec)
    return _ok(dec.model_dump())


# ==================== Snapshot ====================

class SnapshotCreateReq(BaseModel):
    draft_id: str
    source_set_id: str
    source_set_generation: int
    revision_set: List[str] = Field(default_factory=list)
    hard_dependencies: List[str] = Field(default_factory=list)
    reference_only_deps: List[str] = Field(default_factory=list)
    final_result_json: Dict[str, Any] = Field(default_factory=dict)
    content: str = ""
    expected_source_set_generation: Optional[int] = None


@router.post("/snapshots")
async def create_snapshot(req: SnapshotCreateReq):
    fps = {k: compute_hash(v) for k, v in req.final_result_json.items()}
    snapshot = IntegrationSnapshot(
        draft_id=req.draft_id,
        source_set_generation=req.source_set_generation,
        source_set_id=req.source_set_id,
        build_set_fingerprint=compute_hash(req.revision_set),
        revision_set=req.revision_set,
        hard_dependencies=req.hard_dependencies,
        reference_only_deps=req.reference_only_deps,
        fingerprints=fps,
        final_result_json=req.final_result_json,
        final_content_hash=compute_hash(req.final_result_json),
        content=req.content,
    )
    try:
        await svc.SnapshotService.create(
            snapshot, expected_source_set_generation=req.expected_source_set_generation)
    except svc.CASConflict as e:
        raise HTTPException(status_code=409, detail=f"CAS conflict: {e}")
    except svc.ScopeError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _ok({"id": snapshot.id, "content_hash": snapshot.final_content_hash,
                "integrity_ok": snapshot.verify_integrity()})


@router.get("/drafts/{draft_id}/snapshots")
async def list_snapshots(draft_id: str):
    db = await svc.get_standalone_db()
    try:
        rows = await db.execute(
            "SELECT id, source_set_generation, status, final_content_hash, created_at "
            "FROM integration_snapshots WHERE draft_id=? ORDER BY created_at DESC",
            (draft_id,),
        )
        return _ok([dict(r) for r in await rows.fetchall()])
    finally:
        await db.close()


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: str):
    snap = await svc.SnapshotService.get(snapshot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return _ok({
        "id": snap.id,
        "draft_id": snap.draft_id,
        "source_set_generation": snap.source_set_generation,
        "status": snap.status.value,
        "content_hash": snap.final_content_hash,
        "integrity_ok": snap.verify_integrity(),
        "revision_count": len(snap.revision_set),
        "created_at": snap.created_at,
    })


# ==================== Incubation ====================

class IncubationBranchCreateReq(BaseModel):
    draft_id: str
    snapshot_id: str
    name: str = "孵化分支"


@router.post("/incubation/branches")
async def create_incubation_branch(req: IncubationBranchCreateReq):
    branch = await svc.IncubationService.create_branch(
        req.draft_id, req.snapshot_id, name=req.name,
    )
    return _ok({"id": branch.id, "name": branch.name, "snapshot_id": branch.snapshot_id})


@router.get("/incubation/branches/{branch_id}")
async def get_incubation_branch(branch_id: str):
    branch = await svc.IncubationService.get_branch(branch_id)
    if not branch:
        raise HTTPException(status_code=404, detail="Branch not found")
    return _ok({
        "id": branch.id,
        "draft_id": branch.draft_id,
        "snapshot_id": branch.snapshot_id,
        "status": branch.status,
        "upstream_outdated": branch.upstream_outdated,
        "revision_count": len(branch.revisions),
        "has_final": branch.final is not None,
        "revisions": [r.to_dict() for r in branch.revisions],
    })


class IncubationRevisionReq(BaseModel):
    branch_id: str
    content_json: Dict[str, Any] = Field(default_factory=dict)
    authorship: Authorship = Authorship.USER_AUTHORED
    provenance: str = ""
    decision_remove_ids: List[str] = Field(default_factory=list)


@router.post("/incubation/revisions")
async def create_incubation_revision(req: IncubationRevisionReq):
    rev = await svc.IncubationService.create_revision(
        req.branch_id, req.content_json,
        authorship=req.authorship,
        provenance=req.provenance,
        decision_remove_ids=req.decision_remove_ids,
    )
    return _ok(rev.to_dict())


class IncubationFinalizeReq(BaseModel):
    branch_id: str
    revision_id: str
    snapshot_id: str
    input_snapshot_hash: str
    content_json: Dict[str, Any] = Field(default_factory=dict)
    expected_revision: Optional[str] = None
    expected_version: Optional[int] = None


@router.post("/incubation/finalize")
async def finalize_incubation(req: IncubationFinalizeReq):
    final = await svc.IncubationService.finalize(
        req.branch_id, req.revision_id, req.snapshot_id,
        req.input_snapshot_hash, req.content_json,
        expected_revision=req.expected_revision,
        expected_version=req.expected_version,
    )
    if not final:
        raise HTTPException(status_code=409, detail="Finalize failed: CAS conflict or already finalized")
    return _ok({
        "id": final.id,
        "branch_id": final.branch_id,
        "content_hash": final.content_hash,
        "finalized_at": final.finalized_at,
    })


@router.get("/incubation/finals/{final_id}")
async def get_incubation_final(final_id: str):
    """获取孵化 Final 详情"""
    final = await svc.IncubationService.get_final(final_id)
    if not final:
        raise HTTPException(status_code=404, detail="Incubation final not found")
    return _ok({
        "id": final.id,
        "branch_id": final.branch_id,
        "revision_id": final.revision_id,
        "snapshot_id": final.snapshot_id,
        "input_snapshot_hash": final.input_snapshot_hash,
        "content_hash": final.content_hash,
        "content_json": final.content_json,
        "materialization_map": final.materialization_map,
        "canonicalization_result": final.canonicalization_result,
        "authorship": final.authorship.value,
        "finalized_at": final.finalized_at,
        "expected_revision": final.expected_revision,
        "expected_version": final.expected_current_version,
    })


# ==================== Novel from Incubation Final ====================

class FromIncubationFinalReq(BaseModel):
    """从孵化 Final 创建正式作品"""
    final_id: str
    idempotency_key: Optional[str] = None


@router.post("/novels/from-incubation-final")
async def create_novel_from_incubation_final(req: FromIncubationFinalReq):
    """从孵化 Final 创建正式作品（幂等、基于不可变 Final）"""
    final = await svc.IncubationService.get_final(req.final_id)
    if not final:
        raise HTTPException(status_code=404, detail="Incubation final not found")

    # 将 final.content_json 转换为 FromIncubationRequest 格式
    content = final.content_json or {}
    # content_json 可能是 stage-keyed 或 flat-fields 格式，需要统一转换
    payload = _transform_final_to_incubation_request(final)

    # 使用 final_id 作为幂等键，防止重复创建
    idempotency_key = req.idempotency_key or f"final_{final.id}"

    # 调用已有的 from-incubation 逻辑（复用事务逻辑）
    from app.api.novel import create_novel_from_incubation, FromIncubationRequest

    request = FromIncubationRequest(**payload, idempotency_key=idempotency_key)
    return await create_novel_from_incubation(request)


def _transform_final_to_incubation_request(final: Any) -> Dict[str, Any]:
    """将 IncubationFinal.content_json 转换为 FromIncubationRequest 兼容格式

    content_json 可能是两种格式之一：
    1. Stage-keyed: {"category": {...}, "title": {...}, ...}
    2. Flat fields: {"world_fields": {...}, "gold_finger_fields": {...}, ...}
    """
    content = final.content_json or {}
    branch = final.branch  # IncubationBranch with draft_id

    # Base payload with minimal required fields
    payload = {
        "title": f"作品-{final.id[:8]}",
        "description": "",
        "genre": "",
        "tags": [],
        "source_incubation_id": branch.draft_id if branch else final.branch_id,
        "source_incubation_final_id": final.id,
        "one_liner": "",
        "selling_point": "",
        "story_core": "",
        "target_reader": "",
        "diagnosis_summary": "",
        "world_fields": {},
        "gold_finger_fields": {},
        "characters_fields": {},
        "outline_fields": {},
        "source_texts": [],
        "idempotency_key": f"final_{final.id}",
    }

    # Handle stage-keyed format: {"category": {"fields": {...}}, "title": {"text": "..."}}
    if isinstance(content, dict) and any(k in content for k in ["category", "title", "intro", "world", "gold_finger", "characters", "outline"]):
        stage_mapping = {
            "category": "world_fields",  # category stage doesn't map directly, but has channel/category/genres/tags
            "title": "title",
            "intro": "description",
            "world": "world_fields",
            "gold_finger": "gold_finger_fields",
            "characters": "characters_fields",
            "outline": "outline_fields",
        }

        for stage, field in stage_mapping.items():
            if stage in content:
                stage_data = content[stage]
                if isinstance(stage_data, dict):
                    if "fields" in stage_data:
                        payload[field] = stage_data["fields"]
                    elif "text" in stage_data and field == "title":
                        payload["title"] = stage_data["text"]
                    elif "text" in stage_data and field == "description":
                        payload["description"] = stage_data["text"]
                    else:
                        # Fallback: dump entire stage data
                        payload[field] = stage_data

        # Extract positioning fields from category if present
        if "category" in content:
            cat_data = content["category"]
            if isinstance(cat_data, dict) and "fields" in cat_data:
                fields = cat_data["fields"]
                payload["genre"] = fields.get("channel", "") or fields.get("category", "") or fields.get("genres", "")
                payload["tags"] = fields.get("tags", "").split(",") if fields.get("tags") else []

    # Handle flat-fields format (already in correct structure)
    elif isinstance(content, dict):
        for field in ["world_fields", "gold_finger_fields", "characters_fields", "outline_fields"]:
            if field in content:
                payload[field] = content[field]

    # If title/description still empty, try to extract from content
    if not payload["title"] and "title" in content:
        t = content["title"]
        if isinstance(t, dict):
            payload["title"] = t.get("text", "")
        elif isinstance(t, str):
            payload["title"] = t

    if not payload["description"] and "intro" in content:
        i = content["intro"]
        if isinstance(i, dict):
            payload["description"] = i.get("text", "")
        elif isinstance(i, str):
            payload["description"] = i

    return payload


# ==================== Canonicalization ====================

class AlignmentCreateReq(BaseModel):
    draft_id: str
    source_entity_ids: List[str]
    alignment_type: str = "MATCHED"
    decision: str = ""


@router.post("/canonicalization/alignments")
async def create_alignment(req: AlignmentCreateReq):
    align = await svc.CanonicalizationService.create_alignment(
        req.draft_id, req.source_entity_ids,
        alignment_type=req.alignment_type,
        decision=req.decision,
    )
    return _ok(align.model_dump())


class MappingCreateReq(BaseModel):
    draft_id: str
    incubation_node_id: str
    entity_type: str
    mapping_status: MappingStatus = MappingStatus.PENDING
    mapping_details: Dict[str, Any] = Field(default_factory=dict)


@router.post("/canonicalization/mappings")
async def create_mapping(req: MappingCreateReq):
    mmap = await svc.CanonicalizationService.create_mapping(
        req.draft_id, req.incubation_node_id, req.entity_type,
        req.mapping_status, req.mapping_details,
    )
    return _ok(mmap.model_dump())


# ==================== Initialization Manifest ====================

class ManifestCreateReq(BaseModel):
    draft_id: str
    manifest_json: Dict[str, Any] = Field(default_factory=dict)
    creation_intent_id: Optional[str] = None


@router.post("/manifests")
async def create_manifest(req: ManifestCreateReq):
    manifest = await svc.ManifestService.create(
        req.draft_id, req.manifest_json, req.creation_intent_id,
    )
    return _ok({"id": manifest.id, "status": manifest.status.value})


@router.post("/manifests/{manifest_id}/nodes")
async def add_manifest_node(manifest_id: str, object_type: str, object_key: str,
                             order: int = Query(0, ge=0)):
    node = await svc.ManifestService.add_node(manifest_id, object_type, object_key, order)
    return _ok(node.model_dump())


@router.post("/manifests/{manifest_id}/nodes/{object_key}/complete")
async def complete_manifest_node(manifest_id: str, object_key: str,
                                  object_id: str = "", error: str = ""):
    ok = await svc.ManifestService.complete_node(manifest_id, object_key, object_id, error)
    if not ok:
        raise HTTPException(status_code=404, detail="Node not found")
    return _ok({"completed": True, "object_key": object_key})


@router.post("/manifests/{manifest_id}/nodes/{object_key}/fail")
async def fail_manifest_node(manifest_id: str, object_key: str, error: str = ""):
    ok = await svc.ManifestService.fail_node(manifest_id, object_key, error)
    if not ok:
        raise HTTPException(status_code=404, detail="Node not found")
    return _ok({"failed": True, "object_key": object_key})


@router.get("/manifests/{manifest_id}")
async def get_manifest(manifest_id: str):
    manifest = await svc.ManifestService.get(manifest_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Manifest not found")
    return _ok({
        "id": manifest.id,
        "draft_id": manifest.draft_id,
        "status": manifest.status.value,
        "node_count": len(manifest.nodes),
        "completed_nodes": sum(1 for n in manifest.nodes if n.status == ManifestNodeStatus.COMPLETED),
    })


# ==================== Novel Creation ====================

class NovelCreateFromManifestReq(BaseModel):
    manifest_id: str
    title: str
    user_id: str = "system"


@router.post("/novels/create")
async def create_novel_from_manifest(req: NovelCreateFromManifestReq):
    try:
        novel_id, revision_id = await svc.NovelCreationService.create_from_manifest(
            req.manifest_id, req.title, req.user_id,
        )
        return _ok({
            "novel_id": novel_id,
            "revision_id": revision_id,
            "status": "CREATED",
        })
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[CreationPipeline] Novel creation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/novels/{novel_id}")
async def get_novel(novel_id: str):
    novel = await svc.NovelCreationService.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="Novel not found")
    return _ok(novel)


class FormalOutlineEnsureReq(BaseModel):
    incubation_content: Dict[str, Any] = Field(default_factory=dict)
    source_final_id: str = ""


@router.post("/novels/{novel_id}/formal-outline/ensure")
async def ensure_formal_outline(novel_id: str, req: FormalOutlineEnsureReq):
    """Idempotent: guarantee 第一卷 + 前三章 Plan exist as real rows."""
    novel = await svc.NovelCreationService.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="Novel not found")
    try:
        report = await svc.FormalOutlineService.ensure_formal_outline(
            novel_id, req.incubation_content, req.source_final_id)
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return _ok(report)


@router.get("/novels/{novel_id}/formal-outline")
async def get_formal_outline(novel_id: str):
    novel = await svc.NovelCreationService.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="Novel not found")
    data = await svc.FormalOutlineService.get_formal_outline(novel_id)
    return _ok(data)


# ==================== Novel Revision / ChangeSet ====================

class ChangeSetCreateReq(BaseModel):
    novel_id: str
    operation: str
    affected_entities: List[str] = Field(default_factory=list)
    before_fps: Dict[str, str] = Field(default_factory=dict)
    after_fps: Dict[str, str] = Field(default_factory=dict)
    user_decision: str = ""
    idempotency_key: Optional[str] = None


@router.post("/changesets")
async def create_changeset(req: ChangeSetCreateReq):
    cs = await svc.NovelChangeService.create_changeset(
        req.novel_id, req.operation, req.affected_entities,
        req.before_fps, req.after_fps, req.user_decision, req.idempotency_key,
    )
    return _ok({"id": cs.id, "hash": cs.change_set_hash, "status": cs.status})


@router.post("/changesets/{cs_id}/commit")
async def commit_changeset(cs_id: str, novel_id: str,
                            revision_summary: str = ""):
    rev = await svc.NovelChangeService.commit_changeset(cs_id, novel_id, revision_summary)
    if not rev:
        raise HTTPException(status_code=404, detail="ChangeSet or Novel not found")
    return _ok({
        "revision_id": rev.id,
        "revision_number": rev.revision_number,
        "novel_id": rev.novel_id,
    })


@router.get("/novels/{novel_id}/latest-revision")
async def get_latest_revision(novel_id: str):
    rev = await svc.NovelChangeService.get_latest_revision(novel_id)
    if not rev:
        return _ok(None)
    return _ok(rev.model_dump())


# ==================== Three-way Diff Import ====================

class ImportBaselineCreateReq(BaseModel):
    novel_id: str
    baseline_fingerprint: str
    current_fingerprint: str
    scope: str = ""


@router.post("/import/baselines")
async def create_import_baseline(req: ImportBaselineCreateReq):
    base = await svc.ImportService.create_baseline(
        req.novel_id, req.baseline_fingerprint, req.current_fingerprint, req.scope,
    )
    return _ok({"id": base.id, "version": base.baseline_version})


@router.get("/import/baselines/{novel_id}")
async def get_import_baseline(novel_id: str):
    base = await svc.ImportService.get_latest_baseline(novel_id)
    if not base:
        return _ok(None)
    return _ok(base.model_dump())


class ImportDecisionReq(BaseModel):
    novel_id: str
    baseline_fingerprint: str
    current_fingerprint: str
    incoming_fingerprint: str
    scope: str
    object_identity: str
    decision: str  # ACCEPT | REJECT | CONFLICT
    reason: str = ""


@router.post("/import/decisions")
async def record_import_decision(req: ImportDecisionReq):
    dec = await svc.ImportService.record_decision(
        req.novel_id, req.baseline_fingerprint, req.current_fingerprint,
        req.incoming_fingerprint, req.scope, req.object_identity,
        req.decision, req.reason,
    )
    return _ok({"id": dec.id, "decision": dec.decision})


@router.get("/import/decisions/{novel_id}/{object_identity}")
async def get_import_decision(novel_id: str, object_identity: str,
                               incoming_fingerprint: str = ""):
    dec = await svc.ImportService.get_decision(novel_id, object_identity, incoming_fingerprint)
    if not dec:
        return _ok(None)
    return _ok(dec.model_dump())


# ==================== Event Log ====================

class EventAppendReq(BaseModel):
    aggregate_id: str
    aggregate_type: str
    action: str
    before_state: Dict[str, Any] = Field(default_factory=dict)
    after_state: Dict[str, Any] = Field(default_factory=dict)
    actor: str = ""
    metadata: Dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = None


@router.post("/events")
async def append_event(req: EventAppendReq):
    event = await svc.EventService.append(
        req.aggregate_id, req.aggregate_type, req.action,
        req.before_state, req.after_state, req.actor,
        req.metadata, req.idempotency_key,
    )
    return _ok({
        "id": event.id,
        "sequence": event.sequence,
        "version": event.aggregate_version,
        "action": event.action,
        "created_at": event.created_at,
    })


@router.get("/events/{aggregate_id}/{aggregate_type}")
async def list_events(aggregate_id: str, aggregate_type: str,
                       limit: int = Query(50, ge=1, le=200)):
    events = await svc.EventService.list_events(aggregate_id, aggregate_type, limit)
    return _ok([e.model_dump() for e in events])


# ==================== Novel State Snapshot ====================

@router.get("/novels/{novel_id}/state-snapshot")
async def get_novel_state_snapshot(novel_id: str,
                                    revision_id: str = Query(...)):
    snap = await svc.NovelStateSnapshotService.build(novel_id, revision_id)
    return _ok({
        "novel_id": snap.novel_id,
        "revision_id": snap.revision_id,
        "state_fingerprint": snap.state_fingerprint,
        "entity_revision_set": snap.entity_revision_set,
        "created_at": snap.created_at,
    })


# ==================== Novel State Snapshot ====================

@router.get("/novels/{novel_id}/state-snapshot")
async def get_novel_state_snapshot(novel_id: str,
                                    revision_id: str = Query(...)):
    snap = await svc.NovelStateSnapshotService.build(novel_id, revision_id)
    return _ok({
        "novel_id": snap.novel_id,
        "revision_id": snap.revision_id,
        "state_fingerprint": snap.state_fingerprint,
        "entity_revision_set": snap.entity_revision_set,
        "created_at": snap.created_at,
    })


def _map_exc(e: Exception) -> HTTPException:
    """统一错误映射：CAS→409，缺失→404，越权→400，校验→422。"""
    if isinstance(e, svc.CASConflict):
        return HTTPException(status_code=409, detail=f"CAS conflict: {e}")
    if isinstance(e, svc.ScopeError):
        if "not found" in str(e):
            return HTTPException(status_code=404, detail=str(e))
        return HTTPException(status_code=400, detail=str(e))
    if isinstance(e, svc.ValidationError):
        return HTTPException(status_code=422, detail=str(e))
    raise e


# ==================== Import three-way diff + apply (§2) ====================

class ImportDiffReq(BaseModel):
    novel_id: str
    scope: str
    baseline_docs: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    incoming_docs: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


@router.post("/import/diff")
async def preview_import_diff(req: ImportDiffReq):
    """纯读预览：字段级三方 Diff + 基线指纹核验标记（不写库）。"""
    from app.services.creation_pipeline import (
        _baseline_fp_for_scope as _bf,
        _load_doc_map as _lm,
        _scope_fp as _sf,
    )
    try:
        base_norm = {k: svc.ImportDiffService.normalize_doc(v)
                     for k, v in req.baseline_docs.items()}
        incoming_norm = svc.ImportDiffService.normalize_scope_docs(req.incoming_docs)
        db = await svc.get_standalone_db()
        try:
            _, recorded = await _bf(db, req.novel_id, req.scope)
            rows = await db.execute(
                "SELECT * FROM import_documents WHERE novel_id=? AND scope=?",
                (req.novel_id, req.scope))
            cur_docs = {r["identity"]: json.loads(r["content"] or "{}")
                        for r in await rows.fetchall() if not r["tombstone"]}
        finally:
            await db.close()
        entries = svc.ImportDiffService.three_way_diff(
            base_norm, cur_docs, incoming_norm, scope=req.scope)
        return _ok({
            "entries": [e.model_dump() for e in entries],
            "baseline_verified": recorded is not None and _sf(base_norm) == recorded,
            "baseline_recorded": recorded is not None,
        })
    except (svc.ScopeError, svc.ValidationError, svc.CASConflict) as e:
        raise _map_exc(e)


class ImportDecisionIn(BaseModel):
    scope: str
    identity: str
    field: str = ""
    decision: str
    reason: str = ""
    novel_id: Optional[str] = None


class ImportApplyReq(BaseModel):
    novel_id: str
    approved_scopes: List[str]
    decisions: List[ImportDecisionIn] = Field(default_factory=list)
    baseline_docs: Dict[str, Dict[str, Dict[str, Any]]] = Field(default_factory=dict)
    incoming_docs: Dict[str, Dict[str, Dict[str, Any]]] = Field(default_factory=dict)
    expected_current_fingerprint: str
    idempotency_key: str
    actor: str = ""


@router.post("/import/apply")
async def apply_import(req: ImportApplyReq):
    try:
        result = await svc.ImportApplyService.apply(
            novel_id=req.novel_id,
            approved_scopes=req.approved_scopes,
            decisions=[{**d.model_dump(), "novel_id": d.novel_id or req.novel_id}
                       for d in req.decisions],
            baseline_docs=req.baseline_docs,
            incoming_docs=req.incoming_docs,
            expected_current_fingerprint=req.expected_current_fingerprint,
            idempotency_key=req.idempotency_key,
            actor=req.actor,
        )
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


class ImportSeedReq(BaseModel):
    novel_id: str
    scope: str
    docs: Dict[str, Dict[str, Any]]
    origin: str = "USER_CREATED"


@router.post("/import/seed")
async def seed_import_docs(req: ImportSeedReq):
    try:
        n = await svc.ImportApplyService.seed_documents(
            req.novel_id, req.scope, req.docs, req.origin)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"seeded": n})


class ImportEstablishReq(BaseModel):
    novel_id: str
    scopes: List[str]
    baseline_docs: Dict[str, Dict[str, Dict[str, Any]]] = Field(default_factory=dict)
    actor: str = ""


@router.post("/import/baselines/establish")
async def establish_import_baseline(req: ImportEstablishReq):
    """First-sync: record current content as the baseline (genesis only)."""
    try:
        result = await svc.ImportApplyService.establish_baseline(
            req.novel_id, req.scopes, req.baseline_docs, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


class ImportUserEditReq(BaseModel):
    novel_id: str
    scope: str
    identity: str
    patch: Dict[str, Any]
    actor: str = ""


@router.post("/import/user-edit")
async def apply_user_edit(req: ImportUserEditReq):
    """User channel edit of working state (versioned, bypasses import)."""
    try:
        result = await svc.ImportApplyService.apply_user_edit(
            req.novel_id, req.scope, req.identity, req.patch, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


class ImportDeleteReq(BaseModel):
    novel_id: str
    scope: str
    identity: str
    actor: str = ""


@router.post("/import/delete-document")
async def delete_import_document(req: ImportDeleteReq):
    """User channel delete: tombstone only, never physical."""
    try:
        result = await svc.ImportApplyService.delete_document(
            req.novel_id, req.scope, req.identity, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


@router.get("/novels/{novel_id}/import/decisions")
async def list_import_decisions(novel_id: str, limit: int = Query(200, ge=1, le=1000)):
    db = await svc.get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT * FROM import_decisions WHERE novel_id=? ORDER BY created_at DESC LIMIT ?",
            (novel_id, limit))
        return _ok([dict(r) for r in await cur.fetchall()])
    finally:
        await db.close()


# ==================== History / Undo (§8/§104) ====================

class NovelUndoReq(BaseModel):
    target_revision_number: int
    expected_current_revision: int
    actor: str = ""
    idempotency_key: Optional[str] = None


@router.post("/novels/{novel_id}/undo")
async def undo_novel(novel_id: str, req: NovelUndoReq):
    """Undo = 恢复历史内容的新 Revision（V1/V2 不可变，history 只增）。"""
    try:
        result = await svc.UndoService.undo_to_revision(
            novel_id, req.target_revision_number, req.expected_current_revision,
            req.actor, req.idempotency_key)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


@router.get("/novels/{novel_id}/revisions")
async def list_novel_revisions(novel_id: str, limit: int = Query(200, ge=1, le=1000)):
    db = await svc.get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT * FROM novel_revisions WHERE novel_id=? ORDER BY revision_number DESC LIMIT ?",
            (novel_id, limit))
        return _ok([dict(r) for r in await cur.fetchall()])
    finally:
        await db.close()


# ==================== Adopt / Pin-CAS / Reselect (§4/§19) ====================

class ArtifactAdoptReq(BaseModel):
    expected_artifact_revision_id: str
    adopted_by: str = ""
    idempotency_key: Optional[str] = None
    target_source_type: str = "AI_IDEA"


@router.post("/artifacts/{artifact_id}/adopt")
async def adopt_artifact(artifact_id: str, req: ArtifactAdoptReq):
    try:
        result = await svc.ArtifactAdoptService.adopt(
            artifact_id, req.expected_artifact_revision_id, req.adopted_by,
            req.idempotency_key, req.target_source_type)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


class SourceSetPinCASReq(BaseModel):
    source_id: str
    expected_generation: int


@router.post("/source-sets/{source_set_id}/pin-cas")
async def pin_source_set_cas(source_set_id: str, req: SourceSetPinCASReq):
    try:
        generation = await svc.SourceSetService.pin_revision_cas(
            source_set_id, req.source_id, req.expected_generation)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"generation": generation})


class SourceSetReselectReq(BaseModel):
    source_id: str
    revision_id: str
    expected_generation: int
    selection_mode: SelectionMode = SelectionMode.FOLLOW_CURRENT
    scope: str = ""


@router.post("/source-sets/{source_set_id}/reselect")
async def reselect_source_set(source_set_id: str, req: SourceSetReselectReq):
    """历史重选 = 新 membership 行（旧行失活保留），generation+1，全程 CAS。"""
    try:
        generation = await svc.SourceSetService.reselect_revision(
            source_set_id, req.source_id, req.revision_id,
            req.expected_generation, req.selection_mode, req.scope)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"generation": generation})


@router.get("/source-sets/{source_set_id}/memberships")
async def list_memberships(source_set_id: str):
    db = await svc.get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT * FROM source_set_memberships WHERE source_set_id=? ORDER BY added_at",
            (source_set_id,))
        return _ok([dict(r) for r in await cur.fetchall()])
    finally:
        await db.close()


# ==================== Manifest resume (§6) ====================

@router.post("/manifests/{manifest_id}/resume")
async def resume_manifest(manifest_id: str):
    try:
        result = await svc.ManifestService.resume_failed(manifest_id)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


# ==================== State snapshots (§82) ====================

@router.post("/novels/{novel_id}/state-snapshots")
async def persist_state_snapshot(novel_id: str):
    try:
        rec = await svc.FormalAIService.build_state_snapshot(novel_id)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(rec.model_dump())


@router.get("/novels/{novel_id}/state-snapshots/latest")
async def latest_state_snapshot(novel_id: str):
    db = await svc.get_standalone_db()
    try:
        import json as _json
        cur = await db.execute(
            "SELECT * FROM novel_state_snapshots WHERE novel_id=? "
            "ORDER BY revision_number DESC LIMIT 1", (novel_id,))
        row = await cur.fetchone()
        if not row:
            return _ok(None)
        d = dict(row)
        d["entity_revision_set"] = _json.loads(d.get("entity_revision_set") or "{}")
        return _ok(d)
    finally:
        await db.close()


# ==================== Formal AI (§3/§83-86) ====================

class FormalManifestReq(BaseModel):
    novel_id: str
    snapshot_id: str
    prompt: str
    system_context: str = ""
    retrieval_scope: List[str] = Field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    tool_returns: List[Dict[str, Any]] = Field(default_factory=list)
    actor: str = ""


@router.post("/formal-ai/manifests")
async def build_formal_manifest(req: FormalManifestReq):
    if req.novel_id == "":
        raise HTTPException(status_code=400, detail="novel_id required")
    try:
        rec = await svc.FormalAIService.assemble_manifest(
            req.novel_id, req.snapshot_id, req.prompt, req.system_context,
            req.retrieval_scope, req.tool_calls, req.tool_returns, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(rec.model_dump())


class FormalValidateReq(BaseModel):
    manifest_blocks: List[Dict[str, Any]]
    output_blocks: List[Dict[str, Any]]


@router.post("/formal-ai/validate")
async def validate_formal_output(req: FormalValidateReq):
    return _ok(svc.FormalAIService.validate_output(
        req.manifest_blocks, req.output_blocks))


class FormalBlockEdit(BaseModel):
    block_id: str
    expected_block_version: int
    new_content: Dict[str, Any]


class FormalApplyReq(BaseModel):
    novel_id: str
    manifest_id: str
    expected_state_fingerprint: str
    edits: List[FormalBlockEdit]
    actor: str = ""


@router.post("/formal-ai/apply")
async def apply_formal_blocks(novel_id: str, req: FormalApplyReq):
    if req.novel_id != novel_id:
        raise HTTPException(status_code=400, detail="novel_id mismatch (cross-novel rejected)")
    try:
        result = await svc.FormalAIService.apply_blocks(
            novel_id, req.manifest_id, req.expected_state_fingerprint,
            [e.model_dump() for e in req.edits], req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


# ==================== Projections (§115/§70) ====================

class ProjectionWriteReq(BaseModel):
    projection_key: str
    novel_id: str
    expected_version: int
    content_hash: str


@router.post("/projections/write")
async def write_projection(req: ProjectionWriteReq):
    try:
        version = await svc.ProjectionService.write(
            req.projection_key, req.novel_id, req.expected_version, req.content_hash)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"version": version})


@router.get("/projections/{projection_key}/{novel_id}")
async def read_projection(projection_key: str, novel_id: str):
    row = await svc.ProjectionService.get(projection_key, novel_id)
    return _ok(row)


class ProjectionRebuildReq(BaseModel):
    projection_key: str
    novel_id: str


@router.post("/projections/mark-rebuild")
async def mark_projection_rebuild(req: ProjectionRebuildReq):
    ok = await svc.ProjectionService.mark_rebuild_pending(
        req.projection_key, req.novel_id)
    return _ok({"marked": ok})


# ==================== Outbox + worker leases (§10/§31-32) ====================

class OutboxEnqueueReq(BaseModel):
    idempotency_key: str
    aggregate: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)


@router.post("/outbox/enqueue")
async def enqueue_outbox(req: OutboxEnqueueReq):
    return _ok(await svc.OutboxService.enqueue(
        req.idempotency_key, req.aggregate, req.payload))


class OutboxRelayReq(BaseModel):
    limit: int = 10
    consumer: str = "noop"


async def _outbox_consumer_noop(record: Dict[str, Any]) -> None:
    return None


async def _outbox_consumer_event_log(record: Dict[str, Any]) -> None:
    payload = record.get("payload") or {}
    await svc.EventService.append(
        str(payload.get("aggregate_id", record.get("aggregate", ""))),
        str(payload.get("aggregate_type", "outbox")),
        str(payload.get("action", "OUTBOX_DELIVERED")),
        payload.get("before", {}), payload.get("after", {}),
        "outbox-relay", {"outbox_id": record.get("id")},
        f"outbox:{record.get('id')}")


@router.post("/outbox/relay")
async def relay_outbox(req: OutboxRelayReq):
    consumers = {"noop": _outbox_consumer_noop, "event_log": _outbox_consumer_event_log}
    if req.consumer not in consumers:
        raise HTTPException(status_code=422, detail=f"unknown consumer: {req.consumer}")
    return _ok(await svc.OutboxService.relay(consumers[req.consumer], req.limit))


class RunClaimReq(BaseModel):
    holder: str
    ttl_seconds: int = 300


@router.post("/runs/{run_id}/claim")
async def claim_run(run_id: str, req: RunClaimReq):
    try:
        return _ok(await svc.WorkerLeaseService.claim_run(
            run_id, req.holder, req.ttl_seconds))
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)


class RunHeartbeatReq(BaseModel):
    holder: str
    token: str
    ttl_seconds: int = 300


@router.post("/runs/{run_id}/heartbeat")
async def heartbeat_run(run_id: str, req: RunHeartbeatReq):
    try:
        ok = await svc.WorkerLeaseService.heartbeat(
            run_id, req.holder, req.token, req.ttl_seconds)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"heartbeat": ok})


class RunCompleteReq(BaseModel):
    holder: str
    token: str
    output_revision_id: Optional[str] = None
    output_artifact_revision_id: Optional[str] = None


@router.post("/runs/{run_id}/complete-leased")
async def complete_leased_run(run_id: str, req: RunCompleteReq):
    try:
        ok = await svc.WorkerLeaseService.complete_with_lease(
            run_id, req.holder, req.token,
            req.output_revision_id, req.output_artifact_revision_id)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"completed": ok})


class RunCancelReq(BaseModel):
    expected_status: str
    actor: str = ""


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, req: RunCancelReq):
    try:
        ok = await svc.WorkerLeaseService.cancel_run(
            run_id, req.expected_status, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"cancelled": ok})


class RunReleaseReq(BaseModel):
    holder: str


@router.post("/runs/{run_id}/release")
async def release_run(run_id: str, req: RunReleaseReq):
    try:
        ok = await svc.WorkerLeaseService.release_lease(run_id, req.holder)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok({"released": ok})


# ==================== Legacy adapter (§13) ====================

class LegacyAdoptReq(BaseModel):
    draft_id: str
    legacy_kind: str
    legacy_ref: str
    scope: str = ""
    adopted_by: str = ""


@router.post("/legacy/adopt")
async def adopt_legacy(req: LegacyAdoptReq):
    try:
        result = await svc.LegacyAdapterService.import_legacy(
            req.draft_id, req.legacy_kind, req.legacy_ref, req.scope, req.adopted_by)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


# ==================== Alignment decide/remap (§5) ====================

class AlignmentDecideReq(BaseModel):
    expected_status: str = "SUGGESTED"
    new_status: str = "CONFIRMED"
    canonical_entity_id: Optional[str] = None
    decision: str = ""
    actor: str = ""


@router.post("/alignments/{alignment_id}/decide")
async def decide_alignment(alignment_id: str, req: AlignmentDecideReq):
    try:
        result = await svc.CanonicalizationService.decide_alignment(
            alignment_id, req.expected_status, req.new_status,
            req.canonical_entity_id, req.decision, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


class AlignmentRemapReq(BaseModel):
    draft_id: str
    canonical_entity_id: str
    merged_source_ids: List[str]
    actor: str = ""


@router.post("/canonicalization/remap")
async def remap_merge(req: AlignmentRemapReq):
    if req.draft_id == "":
        raise HTTPException(status_code=400, detail="draft_id required")
    try:
        result = await svc.CanonicalizationService.remap_for_merge(
            req.draft_id, req.canonical_entity_id, req.merged_source_ids, req.actor)
    except (svc.CASConflict, svc.ScopeError, svc.ValidationError) as e:
        raise _map_exc(e)
    return _ok(result)


@router.get("/drafts/{draft_id}/alignments")
async def list_alignments(draft_id: str):
    db = await svc.get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT * FROM entity_alignments WHERE draft_id=? ORDER BY created_at",
            (draft_id,))
        return _ok([dict(r) for r in await cur.fetchall()])
    finally:
        await db.close()


# ==================== Incubation branches (§31 recovery/long tasks) ====================

@router.get("/drafts/{draft_id}/incubation/branches")
async def list_incubation_branches(draft_id: str):
    db = await svc.get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT * FROM incubation_branches WHERE draft_id=? ORDER BY created_at",
            (draft_id,))
        return _ok([dict(r) for r in await cur.fetchall()])
    finally:
        await db.close()
