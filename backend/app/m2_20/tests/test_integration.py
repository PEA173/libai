"""Task 9: Integration Tests & Regression — TDD RED Phase.

End-to-end integration tests for M2.20.

Test Categories:
    1. Author Production Pipeline (M2.19 → M2.20 full workflow)
    2. Authority Boundary (AI cannot publish)
    3. Snapshot Integrity (immutable versions)
    4. Publishing Export Boundary (Snapshot-bound)
    5. Asset Vault Boundary (Markdown = Source, DB = Index)
    6. Contract Compliance (C1-C5)
"""
import pytest
from datetime import datetime

from app.m2_20.contracts import (
    ArtifactType,
    ReviewState,
    ExportFormat,
    compute_content_hash,
)
from app.m2_20.models.artifact import (
    Artifact,
    ArtifactStatus,
    PlotArtifact,
)
from app.m2_20.review.state_machine import (
    ReviewStateMachine,
    ReviewItem,
    InvalidReviewTransitionError,
)
from app.m2_20.snapshot.snapshot import SnapshotManager
from app.m2_20.publishing.export import (
    PublishingPipeline,
    create_export,
)
from app.m2_20.adapters.plot_adapter import (
    PlotPlanAdapter,
    PlotPlanDTO,
)
from app.m2_20.asset.asset import (
    AssetVault,
    Asset,
    AssetType,
    create_asset_from_markdown,
)


# ============================================================
# Task 9.1 — Author Production Pipeline Integration
# ============================================================

class TestAuthorProductionPipeline:
    """Test complete M2.19 → M2.20 author workflow."""

    def test_full_pipeline_accept_flow(self):
        """Verify complete ACCEPT workflow: PlotPlan → Export."""
        # Step 1: M2.19 PlotPlan (simulated)
        plot_plan_data = {
            "id": "pp_test_001",
            "title": "The Hero's Journey",
            "status": "accepted",
            "arc": {
                "chapters": [
                    {"chapter_number": 1, "title": "Beginning", "description": "Hero departs."},
                    {"chapter_number": 2, "title": "Challenge", "description": "Hero faces obstacles."},
                ],
                "turning_points": [
                    {"chapter_number": 1, "event": "Call to adventure", "impact": "high"},
                ],
            },
            "candidate_ids": ["cand_001", "cand_002"],
            "created_by": "AI",
        }

        # Step 2: Convert to PlotArtifact via Adapter
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(plot_plan_data)

        assert artifact.type == ArtifactType.PLOT
        assert artifact.status == ArtifactStatus.DRAFT
        assert artifact.created_by == "AI"

        # Step 3: Author Review (ACCEPT)
        sm = ReviewStateMachine()
        review = sm.create_review_item(artifact.id)
        sm.accept(review, decided_by="author")

        assert review.state == ReviewState.ACCEPTED
        assert review.decision_by == "author"

        # Step 4: Create Snapshot from accepted review
        snapshot_manager = SnapshotManager()
        snapshot = snapshot_manager.create_snapshot(
            artifact_id=artifact.id,
            content=artifact.content,
            created_by="author",
            review_id=review.id,
        )

        assert snapshot.version == 1
        assert snapshot.artifact_id == artifact.id
        assert snapshot.review_id == review.id

        # Step 5: Publishing Export
        export = create_export(snapshot, ExportFormat.MARKDOWN)

        assert export.snapshot_id == snapshot.id
        assert export.format == ExportFormat.MARKDOWN
        assert export.metadata["version"] == snapshot.version

    def test_full_pipeline_reject_flow(self):
        """Verify complete REJECT workflow: PlotPlan → Rejected."""
        # Step 1: M2.19 PlotPlan
        plot_plan_data = {
            "id": "pp_test_002",
            "title": "Rejected Plot",
            "status": "accepted",
            "arc": {"chapters": [], "turning_points": []},
            "candidate_ids": [],
            "created_by": "AI",
        }

        # Step 2: Convert to PlotArtifact
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(plot_plan_data)

        # Step 3: Author Review (REJECT)
        sm = ReviewStateMachine()
        review = sm.create_review_item(artifact.id)
        sm.reject(review, decided_by="author", reason="Does not fit narrative")

        assert review.state == ReviewState.REJECTED
        assert review.reason == "Does not fit narrative"

        # Step 4: No Snapshot created for rejected review
        snapshot_manager = SnapshotManager()
        assert not snapshot_manager.has_snapshots(artifact.id)

    def test_version_chain_creation(self):
        """Verify multiple edits create version chain."""
        # Create artifact
        artifact = PlotArtifact(
            id="art_version_test",
            title="Versioned Plot",
            content="# Version 1\n\nInitial content.",
            created_by="AI",
        )

        # Accept and create v1
        sm = ReviewStateMachine()
        review1 = sm.create_review_item(artifact.id)
        sm.accept(review1, decided_by="author")

        snapshot_manager = SnapshotManager()
        snap1 = snapshot_manager.create_snapshot(
            artifact_id=artifact.id,
            content="# Version 1\n\nInitial content.",
            created_by="author",
            review_id=review1.id,
        )

        # Update artifact content (simulating edit)
        artifact.content = "# Version 2\n\nUpdated content."

        # Accept and create v2
        review2 = sm.create_review_item(artifact.id)
        sm.accept(review2, decided_by="author")

        snap2 = snapshot_manager.create_snapshot(
            artifact_id=artifact.id,
            content="# Version 2\n\nUpdated content.",
            created_by="author",
            review_id=review2.id,
        )

        # Verify version chain
        assert snap1.version == 1
        assert snap2.version == 2
        assert snap2.parent_snapshot_id == snap1.id

        # Verify v1 unchanged
        retrieved_v1 = snapshot_manager.get_snapshot(snap1.id)
        assert "Initial content" in retrieved_v1.content


# ============================================================
# Task 9.2 — Authority Boundary Test
# ============================================================

class TestAuthorityBoundary:
    """Test AI cannot publish directly."""

    def test_ai_cannot_accept_review(self):
        """Verify AI cannot accept a review."""
        sm = ReviewStateMachine()
        review = sm.create_review_item("art_test_001")

        with pytest.raises(InvalidReviewTransitionError):
            sm.accept(review, decided_by="AI")

    def test_ai_cannot_reject_review(self):
        """Verify AI cannot reject a review."""
        sm = ReviewStateMachine()
        review = sm.create_review_item("art_test_001")

        with pytest.raises(InvalidReviewTransitionError):
            sm.reject(review, decided_by="AI", reason="AI says no")

    def test_ai_generated_artifact_is_draft(self):
        """Verify AI-generated artifact starts as DRAFT."""
        plot_plan_data = {
            "id": "pp_ai_001",
            "title": "AI Generated Plot",
            "status": "accepted",
            "arc": {"chapters": [], "turning_points": []},
            "candidate_ids": ["cand_001"],
            "created_by": "AI",
        }

        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(plot_plan_data)

        # Must be DRAFT, not ACCEPTED
        assert artifact.status == ArtifactStatus.DRAFT
        assert artifact.status != ArtifactStatus.ACCEPTED

    def test_artifact_cannot_skip_review(self):
        """Verify artifact cannot skip review to become ACCEPTED."""
        artifact = PlotArtifact(
            id="art_skip_test",
            title="Skip Review Test",
            content="# Test",
            created_by="AI",
        )

        # Cannot directly transition DRAFT → ACCEPTED
        assert not artifact.can_transition_to(ArtifactStatus.ACCEPTED)

        # Must go through REVIEW first
        assert artifact.can_transition_to(ArtifactStatus.REVIEW)


# ============================================================
# Task 9.3 — Snapshot Integrity Test
# ============================================================

class TestSnapshotIntegrity:
    """Test Snapshot immutability and integrity."""

    def test_snapshot_immutability(self):
        """Verify Snapshot cannot be modified after creation."""
        from app.m2_20.contracts import Snapshot

        content = "# Immutable\n\nCannot change."
        snapshot = Snapshot(
            id="snap_immutable_001",
            artifact_id="art_test_001",
            version=1,
            content=content,
            content_hash=compute_content_hash(content),
            created_at=datetime.now(),
            created_by="author",
            review_id="rev_001",
        )

        # Attempting to modify should raise an error
        with pytest.raises(Exception):
            snapshot.content = "Modified"

    def test_snapshot_chain_integrity(self):
        """Verify version chain preserves history."""
        snapshot_manager = SnapshotManager()

        # Create v1
        snap1 = snapshot_manager.create_snapshot(
            artifact_id="art_chain_test",
            content="# V1\n\nOriginal.",
            created_by="author",
            review_id="rev_001",
        )

        # Create v2
        snap2 = snapshot_manager.create_snapshot(
            artifact_id="art_chain_test",
            content="# V2\n\nUpdated.",
            created_by="author",
            review_id="rev_002",
        )

        # Create v3
        snap3 = snapshot_manager.create_snapshot(
            artifact_id="art_chain_test",
            content="# V3\n\nFinal.",
            created_by="author",
            review_id="rev_003",
        )

        # Verify chain integrity
        chain = snapshot_manager.get_snapshot_chain("art_chain_test")
        assert len(chain) == 3

        # Verify each version is preserved
        assert "Original" in chain[0].content
        assert "Updated" in chain[1].content
        assert "Final" in chain[2].content

        # Verify parent links
        assert chain[0].parent_snapshot_id is None
        assert chain[1].parent_snapshot_id == chain[0].id
        assert chain[2].parent_snapshot_id == chain[1].id

    def test_snapshot_content_hash_verification(self):
        """Verify content hash matches content."""
        snapshot_manager = SnapshotManager()

        content = "# Hash Test\n\nContent for hashing."
        snap = snapshot_manager.create_snapshot(
            artifact_id="art_hash_test",
            content=content,
            created_by="author",
        )

        assert snap.content_hash == compute_content_hash(content)


# ============================================================
# Task 9.4 — Publishing Export Boundary Test
# ============================================================

class TestPublishingExportBoundary:
    """Test export is bound to Snapshot, not Artifact."""

    def test_export_uses_snapshot_id(self):
        """Verify export references Snapshot, not Artifact."""
        snapshot_manager = SnapshotManager()

        snap = snapshot_manager.create_snapshot(
            artifact_id="art_export_test",
            content="# Export Content",
            created_by="author",
            review_id="rev_001",
        )

        export = create_export(snap, ExportFormat.MARKDOWN)

        # Export is bound to snapshot
        assert export.snapshot_id == snap.id

    def test_same_snapshot_same_export_hash(self):
        """Verify same Snapshot produces same export hash."""
        snapshot_manager = SnapshotManager()

        snap = snapshot_manager.create_snapshot(
            artifact_id="art_hash_export",
            content="# Same Content",
            created_by="author",
        )

        export1 = create_export(snap, ExportFormat.MARKDOWN)
        export2 = create_export(snap, ExportFormat.MARKDOWN)

        assert export1.metadata["content_hash"] == export2.metadata["content_hash"]

    def test_different_versions_different_exports(self):
        """Verify different Snapshot versions produce different exports."""
        snapshot_manager = SnapshotManager()

        snap1 = snapshot_manager.create_snapshot(
            artifact_id="art_diff_test",
            content="# Version 1",
            created_by="author",
        )

        snap2 = snapshot_manager.create_snapshot(
            artifact_id="art_diff_test",
            content="# Version 2",
            created_by="author",
        )

        export1 = create_export(snap1, ExportFormat.MARKDOWN)
        export2 = create_export(snap2, ExportFormat.MARKDOWN)

        assert export1.metadata["content_hash"] != export2.metadata["content_hash"]


# ============================================================
# Task 9.5 — Asset Vault Boundary Test
# ============================================================

class TestAssetVaultBoundary:
    """Test Markdown = Source, DB = Index boundary."""

    def test_markdown_is_source_of_truth(self):
        """Verify Markdown content is the source of truth."""
        content = "# Source Content\n\nThis is the source."

        asset = create_asset_from_markdown(
            asset_id="asset_source_001",
            title="Source Test",
            file_path="/vault/characters/test.md",
            content=content,
        )

        # Asset content should match Markdown source
        assert asset.content == content

    def test_asset_index_in_vault(self):
        """Verify Asset is stored as index in vault."""
        vault = AssetVault()

        asset = create_asset_from_markdown(
            asset_id="asset_vault_001",
            title="Vault Test",
            file_path="/vault/characters/vault_test.md",
            content="# Vault Content",
        )

        vault.add_asset(asset)

        # Vault stores asset index
        retrieved = vault.get_asset("asset_vault_001")
        assert retrieved.id == "asset_vault_001"
        assert retrieved.file_path == "/vault/characters/vault_test.md"

    def test_asset_type_detection(self):
        """Verify asset type is detected from file path."""
        char_asset = create_asset_from_markdown(
            asset_id="asset_type_001",
            title="Character",
            file_path="/vault/characters/zhang_san.md",
            content="# Zhang San",
        )

        chap_asset = create_asset_from_markdown(
            asset_id="asset_type_002",
            title="Chapter",
            file_path="/vault/chapters/chapter_01.md",
            content="# Chapter 1",
        )

        assert char_asset.type == AssetType.CHARACTER
        assert chap_asset.type == AssetType.CHAPTER


# ============================================================
# Task 9.6 — Contract Compliance Test
# ============================================================

class TestContractCompliance:
    """Verify C1-C5 contracts are maintained."""

    def test_c1_artifact_types(self):
        """C1: All 5 artifact types exist."""
        types = {t.value for t in ArtifactType}
        assert types == {"character", "chapter", "plot", "world", "timeline"}

    def test_c2_review_transitions(self):
        """C2: Review state machine transitions."""
        from app.m2_20.contracts import VALID_REVIEW_TRANSITIONS, ReviewState

        # PENDING can transition to ACCEPTED, REJECTED, EXPIRED
        assert ReviewState.ACCEPTED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]
        assert ReviewState.REJECTED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]
        assert ReviewState.EXPIRED in VALID_REVIEW_TRANSITIONS[ReviewState.PENDING]

        # ACCEPTED is terminal
        assert VALID_REVIEW_TRANSITIONS[ReviewState.ACCEPTED] == set()

    def test_c3_snapshot_frozen(self):
        """C3: Snapshot is frozen (immutable)."""
        from app.m2_20.contracts import Snapshot

        assert Snapshot.model_config.get("frozen") is True

    def test_c4_export_formats(self):
        """C4: Export formats include MARKDOWN and DOCX."""
        formats = {f.value for f in ExportFormat}
        assert "markdown" in formats
        assert "docx" in formats

    def test_c5_plot_plan_metadata(self):
        """C5: PlotPlanMetadata has required fields."""
        from app.m2_20.contracts import PlotPlanMetadata

        metadata = PlotPlanMetadata(
            source="m2_19",
            candidate_ids=["cand_001"],
            arc_structure={"chapters": []},
        )

        assert metadata.source == "m2_19"
        assert len(metadata.candidate_ids) == 1
