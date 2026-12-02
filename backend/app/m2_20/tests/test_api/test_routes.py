"""Task 7: API Layer — TDD RED Phase.

Tests for M2.20 RESTful API endpoints.

API Endpoints:
    POST   /api/v1/m2-20/artifacts              # Create artifact
    GET    /api/v1/m2-20/artifacts              # List artifacts
    GET    /api/v1/m2-20/artifacts/{id}         # Get artifact
    POST   /api/v1/m2-20/artifacts/{id}/review  # Submit review decision
    GET    /api/v1/m2-20/artifacts/{id}/snapshots  # List snapshots
    POST   /api/v1/m2-20/snapshots/{id}/export     # Export to DOCX
    GET    /api/v1/m2-20/assets                  # List assets
    GET    /api/v1/m2-20/assets/{id}             # Get asset metadata

Boundary:
    API Layer = Orchestration only
    Domain Services = Business rules
    Models / Repository = Data access
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    ArtifactType,
    ReviewState,
    ExportFormat,
    compute_content_hash,
)

# Import the API to be implemented (will fail until GREEN phase)
from app.m2_20.api.routes import (
    CreateArtifactRequest,
    ReviewDecisionRequest,
    ExportRequest,
    ArtifactResponse,
    ReviewResponse,
    SnapshotResponse,
    ExportResponse,
    AssetResponse,
)


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture
def sample_artifact_data():
    """Sample artifact data for API tests."""
    return {
        "title": "Test Character",
        "content": "# Zhang San\n\nA brave warrior.",
        "type": "character",
        "created_by": "AI",
    }


@pytest.fixture
def sample_review_decision():
    """Sample review decision data."""
    return {
        "decision": "accept",
        "reviewer": "author",
        "reason": None,
    }


@pytest.fixture
def sample_export_request():
    """Sample export request data."""
    return {
        "format": "markdown",
        "snapshot_id": "snap_test_001",
    }


# ============================================================
# Request/Response Schema Tests
# ============================================================

class TestCreateArtifactRequest:
    """Test CreateArtifactRequest schema."""

    def test_request_creation(self):
        """Verify CreateArtifactRequest can be created."""
        req = CreateArtifactRequest(
            title="Test",
            content="# Content",
            type="character",
        )
        assert req.title == "Test"
        assert req.content == "# Content"
        assert req.type == ArtifactType.CHARACTER

    def test_request_defaults(self):
        """Verify CreateArtifactRequest has correct defaults."""
        req = CreateArtifactRequest(
            title="Test",
            content="# Content",
        )
        assert req.type == ArtifactType.CHARACTER
        assert req.created_by == "AI"

    def test_request_extra_forbidden(self):
        """Verify extra fields are rejected."""
        with pytest.raises(Exception):
            CreateArtifactRequest(
                title="Test",
                content="# Content",
                unknown_field="fail",
            )


class TestReviewDecisionRequest:
    """Test ReviewDecisionRequest schema."""

    def test_accept_decision(self):
        """Verify accept decision request."""
        req = ReviewDecisionRequest(
            decision="accept",
            reviewer="author",
        )
        assert req.decision == "accept"
        assert req.reviewer == "author"

    def test_reject_decision(self):
        """Verify reject decision request."""
        req = ReviewDecisionRequest(
            decision="reject",
            reviewer="author",
            reason="Not suitable",
        )
        assert req.decision == "reject"
        assert req.reason == "Not suitable"

    def test_decision_validation(self):
        """Verify invalid decision is rejected."""
        with pytest.raises(Exception):
            ReviewDecisionRequest(
                decision="invalid",
                reviewer="author",
            )


class TestExportRequest:
    """Test ExportRequest schema."""

    def test_markdown_export_request(self):
        """Verify Markdown export request."""
        req = ExportRequest(
            format="markdown",
            snapshot_id="snap_test_001",
        )
        assert req.format == ExportFormat.MARKDOWN
        assert req.snapshot_id == "snap_test_001"

    def test_docx_export_request(self):
        """Verify DOCX export request."""
        req = ExportRequest(
            format="docx",
            snapshot_id="snap_test_001",
        )
        assert req.format == ExportFormat.DOCX


class TestArtifactResponse:
    """Test ArtifactResponse schema."""

    def test_response_creation(self):
        """Verify ArtifactResponse can be created."""
        resp = ArtifactResponse(
            id="art_test_001",
            title="Test",
            content="# Content",
            type="character",
            status="draft",
            created_by="AI",
            created_at=datetime.now(),
            content_hash="abc123",
        )
        assert resp.id == "art_test_001"
        assert resp.status == "draft"


class TestReviewResponse:
    """Test ReviewResponse schema."""

    def test_response_creation(self):
        """Verify ReviewResponse can be created."""
        resp = ReviewResponse(
            id="rev_test_001",
            artifact_id="art_test_001",
            state="pending",
        )
        assert resp.state == "pending"

    def test_accepted_response(self):
        """Verify accepted ReviewResponse."""
        resp = ReviewResponse(
            id="rev_test_001",
            artifact_id="art_test_001",
            state="accepted",
            decision_by="author",
        )
        assert resp.state == "accepted"
        assert resp.decision_by == "author"


class TestSnapshotResponse:
    """Test SnapshotResponse schema."""

    def test_response_creation(self):
        """Verify SnapshotResponse can be created."""
        resp = SnapshotResponse(
            id="snap_test_001",
            artifact_id="art_test_001",
            version=1,
            content="# Content",
            content_hash="hash",
            created_by="author",
        )
        assert resp.version == 1
        assert resp.artifact_id == "art_test_001"


class TestExportResponse:
    """Test ExportResponse schema."""

    def test_response_creation(self):
        """Verify ExportResponse can be created."""
        resp = ExportResponse(
            id="exp_test_001",
            snapshot_id="snap_test_001",
            format="markdown",
            file_path="/tmp/export.md",
            status="completed",
        )
        assert resp.format == "markdown"
        assert resp.status == "completed"


class TestAssetResponse:
    """Test AssetResponse schema."""

    def test_response_creation(self):
        """Verify AssetResponse can be created."""
        resp = AssetResponse(
            id="asset_test_001",
            title="Test Asset",
            type="character",
            file_path="/vault/characters/test.md",
            content_hash="hash",
        )
        assert resp.id == "asset_test_001"
        assert resp.type == "character"


# ============================================================
# API Contract Tests (Mock Tests)
# ============================================================

class TestAPIContracts:
    """Test API endpoint contracts (mock tests)."""

    def test_create_artifact_contract(self, sample_artifact_data):
        """Verify create artifact API contract."""
        # API should accept POST /artifacts with artifact data
        # Returns ArtifactResponse with id, status=DRAFT
        req = CreateArtifactRequest(**sample_artifact_data)
        assert req.title == sample_artifact_data["title"]
        assert req.type == ArtifactType.CHARACTER

    def test_review_decision_contract(self):
        """Verify review decision API contract."""
        # API should accept POST /artifacts/{id}/review
        # Returns ReviewResponse with updated state
        accept_req = ReviewDecisionRequest(
            decision="accept",
            reviewer="author",
        )
        assert accept_req.decision == "accept"

        reject_req = ReviewDecisionRequest(
            decision="reject",
            reviewer="author",
            reason="Not suitable",
        )
        assert reject_req.decision == "reject"

    def test_export_contract(self):
        """Verify export API contract."""
        # API should accept POST /snapshots/{id}/export
        # Returns ExportResponse with file_path
        req = ExportRequest(
            format="docx",
            snapshot_id="snap_test_001",
        )
        assert req.format == ExportFormat.DOCX

    def test_list_artifacts_contract(self):
        """Verify list artifacts API contract."""
        # API should return list of ArtifactResponse
        resp = ArtifactResponse(
            id="art_test_001",
            title="Test",
            content="# Content",
            type="character",
            status="draft",
            created_by="AI",
            created_at=datetime.now(),
            content_hash="hash",
        )
        assert resp.id is not None

    def test_list_snapshots_contract(self):
        """Verify list snapshots API contract."""
        # API should return list of SnapshotResponse for an artifact
        resp = SnapshotResponse(
            id="snap_test_001",
            artifact_id="art_test_001",
            version=1,
            content="# Content",
            content_hash="hash",
            created_by="author",
        )
        assert resp.artifact_id == "art_test_001"

    def test_list_assets_contract(self):
        """Verify list assets API contract."""
        # API should return list of AssetResponse
        resp = AssetResponse(
            id="asset_test_001",
            title="Test",
            type="character",
            file_path="/vault/test.md",
            content_hash="hash",
        )
        assert resp.id is not None


class TestAPIBoundary:
    """Test API Layer boundary: orchestration only."""

    def test_api_does_not_contain_business_rules(self):
        """Verify API layer delegates to domain services."""
        # API should call domain services, not implement rules directly
        # This is a structural test
        from app.m2_20.api import routes
        assert hasattr(routes, "router")
        assert routes.router.prefix == "/api/v1/m2-20"

    def test_api_uses_domain_services(self):
        """Verify API uses domain layer services."""
        from app.m2_20.api.routes import router
        # Router should be defined
        assert router is not None
