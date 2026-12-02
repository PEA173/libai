# backend/app/world_model/m2_11/tests/test_context_builder.py
import pytest
from app.world_model.m2_11.context_builder import ContextBuilder
from app.world_model.m2_11.models import NarrativeContext, EventContext


class TestContextBuilder:
    def test_build_returns_narrative_context(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        assert isinstance(ctx, NarrativeContext)

    def test_event_chain_populated(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        assert len(ctx.event_chain) == 4

    def test_event_context_fields(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        evt = ctx.event_chain[0]
        assert isinstance(evt, EventContext)
        assert evt.event_id == "evt_political"
        assert evt.depth == 0

    def test_entities_populated(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        assert len(ctx.entities) >= 1
        assert ctx.entities[0].entity_id == "char_zs"

    def test_branch_id_propagated(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        assert ctx.branch_id == "main"

    def test_root_event_id_populated(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main")
        assert ctx.root_event_id == "evt_political"

    def test_focus_entity_ids_filter(self, causal_chain_result):
        builder = ContextBuilder()
        ctx = builder.build(causal_chain_result, branch_id="main", focus_entity_ids=["char_zs"])
        assert all("char_zs" in e.entity_ids for e in ctx.event_chain if e.entity_ids)
