"""M2.15 Task 0 TDD Red Tests.

Task 0: Simulation API - FastAPI router exposing SimulationService.
Tests verify the frozen API contract from Section 11.
"""
import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI

# These imports should fail in TDD Red phase (module doesn't exist yet)
from app.world_model.m2_15.simulation_api import router


@pytest.fixture
def client():
    """Create test client with the simulation router."""
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


class TestPreviewEndpoint:
    def test_preview_returns_200(self, client):
        """POST /simulation/preview returns 200 with simulation result."""
        response = client.post(
            "/api/world/test-novel/simulation/preview",
            json={
                "base_branch_id": "main",
                "interventions": [],
            },
        )
        assert response.status_code == 200

    def test_preview_returns_simulation_id(self, client):
        """Preview response contains simulation_id."""
        response = client.post(
            "/api/world/test-novel/simulation/preview",
            json={
                "base_branch_id": "main",
                "interventions": [],
            },
        )
        data = response.json()
        assert "simulation_id" in data

    def test_preview_returns_diff(self, client):
        """Preview response contains diff."""
        response = client.post(
            "/api/world/test-novel/simulation/preview",
            json={
                "base_branch_id": "main",
                "interventions": [],
            },
        )
        data = response.json()
        assert "diff" in data

    def test_preview_returns_causal_chain(self, client):
        """Preview response contains causal_chain."""
        response = client.post(
            "/api/world/test-novel/simulation/preview",
            json={
                "base_branch_id": "main",
                "interventions": [],
            },
        )
        data = response.json()
        assert "causal_chain" in data


class TestPreviewDoesNotPersist:
    def test_preview_does_not_create_branch(self, client):
        """Preview should NOT create a new branch."""
        # Get initial branch list
        response_before = client.get("/api/world/test-novel/branches")
        branches_before = response_before.json()["branches"]

        # Run preview
        client.post(
            "/api/world/test-novel/simulation/preview",
            json={
                "base_branch_id": "main",
                "interventions": [],
            },
        )

        # Get branch list after preview
        response_after = client.get("/api/world/test-novel/branches")
        branches_after = response_after.json()["branches"]

        assert len(branches_before) == len(branches_after)


class TestCommitEndpoint:
    def test_commit_returns_200(self, client):
        """POST /simulation/commit returns 200 with branch_id."""
        response = client.post(
            "/api/world/test-novel/simulation/commit",
            json={
                "base_branch_id": "main",
                "name": "Test What-if",
                "interventions": [],
            },
        )
        assert response.status_code == 200

    def test_commit_returns_branch_id(self, client):
        """Commit response contains new branch_id."""
        response = client.post(
            "/api/world/test-novel/simulation/commit",
            json={
                "base_branch_id": "main",
                "name": "Test What-if",
                "interventions": [],
            },
        )
        data = response.json()
        assert "branch_id" in data
        assert data["branch_id"] != "main"

    def test_commit_returns_simulation_id(self, client):
        """Commit response contains simulation_id."""
        response = client.post(
            "/api/world/test-novel/simulation/commit",
            json={
                "base_branch_id": "main",
                "name": "Test What-if",
                "interventions": [],
            },
        )
        data = response.json()
        assert "simulation_id" in data


class TestCommitPersists:
    def test_commit_creates_branch(self, client):
        """Commit should create a new branch."""
        # Get initial branch list
        response_before = client.get("/api/world/test-novel/branches")
        branches_before = response_before.json()["branches"]

        # Run commit
        response = client.post(
            "/api/world/test-novel/simulation/commit",
            json={
                "base_branch_id": "main",
                "name": "Test What-if",
                "interventions": [],
            },
        )
        data = response.json()

        # Get branch list after commit
        response_after = client.get("/api/world/test-novel/branches")
        branches_after = response_after.json()["branches"]

        assert len(branches_after) == len(branches_before) + 1
        assert data["branch_id"] in [b["id"] for b in branches_after]


class TestSimulationResultQuery:
    def test_get_simulation_result(self, client):
        """GET /simulation/{simulation_id} returns simulation result."""
        # First create a simulation via commit
        commit_response = client.post(
            "/api/world/test-novel/simulation/commit",
            json={
                "base_branch_id": "main",
                "name": "Test Query",
                "interventions": [],
            },
        )
        simulation_id = commit_response.json()["simulation_id"]

        # Query the result
        response = client.get(
            f"/api/world/test-novel/simulation/{simulation_id}",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["simulation_id"] == simulation_id


class TestBranchList:
    def test_get_branches(self, client):
        """GET /branches returns branch list."""
        response = client.get("/api/world/test-novel/branches")
        assert response.status_code == 200
        data = response.json()
        assert "branches" in data
        assert isinstance(data["branches"], list)

    def test_branches_have_id_and_parent(self, client):
        """Each branch should have id and parent fields."""
        response = client.get("/api/world/test-novel/branches")
        data = response.json()
        for branch in data["branches"]:
            assert "id" in branch
            assert "parent" in branch
