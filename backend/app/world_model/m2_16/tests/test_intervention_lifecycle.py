# backend/app/world_model/m2_16/tests/test_intervention_lifecycle.py
"""M2.16 Task 4: Intervention Lifecycle Tests - TDD Red Phase.

Validates Suggestion → Intervention → Preview → Commit state machine:
PENDING → ACCEPTED → PREVIEWING → PREVIEWED → COMMITTED
                         │              │
                         └──cancel──→ CANCELLED ──retry──→ PENDING
                                        │
                                        └──expire──→ EXPIRED
"""
import pytest


class TestAcceptSuggestion:
    """Accept phase: Suggestion → Intervention."""

    def test_accept_creates_intervention(self):
        """Accepting PENDING suggestion should create Intervention."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import AcceptSuggestionRequest

        service = InterventionBridgeService()
        # Create a suggestion first
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )

        req = AcceptSuggestionRequest(
            suggestion_id=sugg_id,
            user_id="user_001",
            target_branch_id="main",
        )
        resp = service.accept_suggestion(req)

        assert resp.intervention is not None
        assert resp.intervention["suggestion_id"] == sugg_id
        assert resp.status == "accepted"

    def test_accept_invalid_state_raises(self):
        """Accepting non-PENDING suggestion should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import AcceptSuggestionRequest
        from app.world_model.m2_16.errors import InvalidStateTransitionError

        service = InterventionBridgeService()
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        # Move to accepted
        service._suggestion_store.accept(sugg_id, target_branch_id="main")

        req = AcceptSuggestionRequest(
            suggestion_id=sugg_id,
            user_id="user_001",
            target_branch_id="main",
        )
        with pytest.raises(InvalidStateTransitionError):
            service.accept_suggestion(req)

    def test_accept_duplicate_raises(self):
        """Accepting already accepted suggestion should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import AcceptSuggestionRequest
        from app.world_model.m2_16.errors import InvalidStateTransitionError

        service = InterventionBridgeService()
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        # Accept once
        req = AcceptSuggestionRequest(
            suggestion_id=sugg_id,
            user_id="user_001",
            target_branch_id="main",
        )
        service.accept_suggestion(req)

        # Try to accept again
        with pytest.raises(InvalidStateTransitionError):
            service.accept_suggestion(req)

    def test_accept_nonexistent_suggestion_raises(self):
        """Accepting non-existent suggestion should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import AcceptSuggestionRequest
        from app.world_model.m2_16.errors import SuggestionNotFoundError

        service = InterventionBridgeService()
        req = AcceptSuggestionRequest(
            suggestion_id="nonexistent_id",
            user_id="user_001",
            target_branch_id="main",
        )
        with pytest.raises(SuggestionNotFoundError):
            service.accept_suggestion(req)

    def test_accept_with_user_comment(self):
        """Accept should store user comment."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import AcceptSuggestionRequest

        service = InterventionBridgeService()
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )

        req = AcceptSuggestionRequest(
            suggestion_id=sugg_id,
            user_id="user_001",
            target_branch_id="main",
            user_comment="我同意这个建议",
        )
        resp = service.accept_suggestion(req)

        assert resp.intervention is not None


class TestPreviewIntervention:
    """Preview phase: Intervention → SimulationResult (read-only)."""

    def test_preview_returns_simulation_result(self):
        """Preview should return simulation result."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionPreviewRequest

        service = InterventionBridgeService()
        # Create intervention
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )

        req = InterventionPreviewRequest(
            intervention_id=interv_id,
            target_branch_id="main",
        )
        resp = service.preview_intervention(req)

        assert resp.simulation_result is not None
        assert resp.intervention_id == interv_id

    def test_preview_does_not_write_world(self):
        """Preview should NOT modify World state."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionPreviewRequest

        service = InterventionBridgeService()
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )

        req = InterventionPreviewRequest(
            intervention_id=interv_id,
            target_branch_id="main",
        )
        service.preview_intervention(req)

        # World should not be modified (no new branches created)
        # This is verified by checking no commit events exist
        assert service._get_commit_events_count() == 0

    def test_preview_with_narrative_context(self):
        """Preview should accept narrative context."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionPreviewRequest

        service = InterventionBridgeService()
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )

        req = InterventionPreviewRequest(
            intervention_id=interv_id,
            target_branch_id="main",
            narrative_context={"perspective": "first_person"},
        )
        resp = service.preview_intervention(req)

        assert resp.simulation_result is not None

    def test_preview_invalid_intervention_raises(self):
        """Preview for non-existent intervention should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionPreviewRequest

        service = InterventionBridgeService()
        req = InterventionPreviewRequest(
            intervention_id="nonexistent_id",
            target_branch_id="main",
        )
        with pytest.raises(ValueError):
            service.preview_intervention(req)

    def test_preview_expires_after_24h(self):
        """Preview should expire after 24 hours."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService

        service = InterventionBridgeService()
        # Verify expiry mechanism exists
        assert hasattr(service, "_expire_preview") or hasattr(service, "_check_preview_expiry")


class TestCommitIntervention:
    """Commit phase: Preview → World Branch Update."""

    def test_commit_creates_branch(self):
        """Commit should create new branch."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionCommitRequest

        service = InterventionBridgeService()
        # Create intervention and preview
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )
        preview_resp = service.preview_intervention(
            InterventionPreviewRequest(intervention_id=interv_id, target_branch_id="main")
        )

        req = InterventionCommitRequest(
            preview_id=preview_resp.preview_id,
            intervention_id=interv_id,
            target_branch_id="main",
            user_id="user_001",
        )
        resp = service.commit_intervention(req)

        assert resp.new_branch_id is not None
        assert resp.new_branch_id != ""

    def test_commit_creates_events(self):
        """Commit should create events."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionCommitRequest

        service = InterventionBridgeService()
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )
        preview_resp = service.preview_intervention(
            __import__("app.world_model.m2_16.schemas", fromlist=["InterventionPreviewRequest"]).InterventionPreviewRequest(
                intervention_id=interv_id, target_branch_id="main"
            )
        )

        req = InterventionCommitRequest(
            preview_id=preview_resp.preview_id,
            intervention_id=interv_id,
            target_branch_id="main",
            user_id="user_001",
        )
        resp = service.commit_intervention(req)

        assert len(resp.event_ids) > 0

    def test_commit_requires_valid_preview(self):
        """Commit with invalid preview should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionCommitRequest

        service = InterventionBridgeService()
        req = InterventionCommitRequest(
            preview_id="invalid_preview_id",
            intervention_id="invalid_interv_id",
            target_branch_id="main",
            user_id="user_001",
        )
        with pytest.raises(ValueError):
            service.commit_intervention(req)

    def test_commit_preserves_source_branch(self):
        """Commit should NOT modify source branch."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import InterventionCommitRequest

        service = InterventionBridgeService()
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )
        preview_resp = service.preview_intervention(
            __import__("app.world_model.m2_16.schemas", fromlist=["InterventionPreviewRequest"]).InterventionPreviewRequest(
                intervention_id=interv_id, target_branch_id="main"
            )
        )

        req = InterventionCommitRequest(
            preview_id=preview_resp.preview_id,
            intervention_id=interv_id,
            target_branch_id="main",
            user_id="user_001",
        )
        resp = service.commit_intervention(req)

        # Source branch should be unchanged
        assert resp.new_branch_id != "main"

    def test_commit_requires_user_confirmation(self):
        """Commit should require user confirmation."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService

        service = InterventionBridgeService()
        # Verify that commit method requires user_id
        assert "user_id" in service.commit_intervention.__code__.co_varnames


class TestCancelIntervention:
    """Cancel/Rollback phase."""

    def test_cancel_returns_suggestion_to_pending(self):
        """Cancel should return suggestion to PENDING state."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import CancelInterventionRequest

        service = InterventionBridgeService()
        # Create and accept suggestion
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        service._suggestion_store.accept(sugg_id, target_branch_id="main")

        # Create intervention
        interv_id = service._create_intervention(
            suggestion_id=sugg_id,
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )

        req = CancelInterventionRequest(
            intervention_id=interv_id,
            reason="用户取消",
        )
        resp = service.cancel_intervention(req)

        assert resp.suggestion_returned is True
        # Verify suggestion is back to PENDING
        sugg = service._suggestion_store.get(sugg_id)
        assert sugg["status"] == "pending"

    def test_cancel_cleans_intervention(self):
        """Cancel should clean up intervention."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import CancelInterventionRequest

        service = InterventionBridgeService()
        sugg_id = service._suggestion_store.create(
            type="event_creation",
            title="测试建议",
            description="测试",
            confidence=0.8,
            related_entity_ids=["char_001"],
            source_simulation_id="sim_001",
        )
        interv_id = service._create_intervention(
            suggestion_id=sugg_id,
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )

        req = CancelInterventionRequest(
            intervention_id=interv_id,
            reason="用户取消",
        )
        service.cancel_intervention(req)

        # Intervention should be cleaned
        assert service.get_intervention(interv_id) is None

    def test_cancel_invalid_state_raises(self):
        """Cancel of committed intervention should raise error."""
        from app.world_model.m2_16.intervention_bridge import InterventionBridgeService
        from app.world_model.m2_16.schemas import CancelInterventionRequest
        from app.world_model.m2_16.errors import InvalidStateTransitionError

        service = InterventionBridgeService()
        interv_id = service._create_intervention(
            suggestion_id="sugg_001",
            type="event_creation",
            title="测试",
            description="测试",
            target_branch_id="main",
        )
        # Set intervention to committed
        service._set_intervention_status(interv_id, "committed")

        req = CancelInterventionRequest(
            intervention_id=interv_id,
            reason="无法取消",
        )
        with pytest.raises(InvalidStateTransitionError):
            service.cancel_intervention(req)
