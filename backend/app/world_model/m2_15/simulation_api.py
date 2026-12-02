"""M2.15 Simulation API - FastAPI router exposing SimulationService.

Endpoints:
- POST /api/world/{novel_id}/simulation/preview   Preview (ephemeral)
- POST /api/world/{novel_id}/simulation/commit    Commit (persistent, creates branch)
- GET /api/world/{novel_id}/simulation/{sim_id}    Get simulation result
- GET /api/world/{novel_id}/branches              List branches
"""
from fastapi import APIRouter, HTTPException

from app.world_model.m2_15 import simulation_service
from app.world_model.m2_15.schemas import (
    SimulationPreviewRequest,
    SimulationCommitRequest,
    SimulationResponse,
    CommitResponse,
    BranchListResponse,
)

router = APIRouter(prefix="/api/world", tags=["simulation"])


@router.post("/{novel_id}/simulation/preview", response_model=SimulationResponse)
async def preview_simulation(novel_id: str, request: SimulationPreviewRequest) -> SimulationResponse:
    """Preview simulation (does not persist).

    Returns simulation result with diff and metrics.
    Does NOT create a new branch.
    """
    try:
        return simulation_service.preview(novel_id, request)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{novel_id}/simulation/commit", response_model=CommitResponse)
async def commit_simulation(novel_id: str, request: SimulationCommitRequest) -> CommitResponse:
    """Commit simulation (persistent, creates new branch).

    Returns new branch_id and simulation result.
    """
    try:
        result = await simulation_service.commit(novel_id, request)
        return CommitResponse(**result)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{novel_id}/simulation/{simulation_id}", response_model=SimulationResponse)
async def get_simulation_result(novel_id: str, simulation_id: str) -> SimulationResponse:
    """Get simulation result by ID."""
    result = await simulation_service.get_simulation_result(simulation_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Simulation {simulation_id} not found")
    return result


@router.get("/{novel_id}/branches", response_model=BranchListResponse)
async def list_branches(novel_id: str) -> BranchListResponse:
    """List all branches for a novel."""
    return await simulation_service.list_branches(novel_id)
