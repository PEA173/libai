import pytest
from pydantic import ValidationError
from backend.app.world_model.models import (
    Entity, Relationship, RelationshipEvidence, Event, Document,
    ExtractionJob, GraphLayoutPosition, Branch, Proposal, WorldMeta
)


def test_entity_valid():
    e = Entity(id="char_abc123", entity_type="character", name="李云", branch_id="main")
    assert e.id == "char_abc123"
    assert e.approval_status == "approved"


def test_entity_rejects_bad_id_format():
    with pytest.raises(ValidationError):
        Entity(id="invalid_id", entity_type="character", name="李云", branch_id="main")


def test_relationship_unclassified():
    r = Relationship(
        id="rel_xyz789", source_id="char_abc123", target_id="char_def456",
        branch_id="main", classification_status="unclassified"
    )
    assert r.relation_type is None
    assert r.classification_status == "unclassified"


def test_event_with_time_label():
    ev = Event(id="evt_mmm001", name="李云拜师", branch_id="main",
               time_point=1, time_label="建安十三年", era="三国时期")
    assert ev.time_label == "建安十三年"


def test_graph_layout_position_pinned_default():
    p = GraphLayoutPosition(node_id="char_abc123", node_type="entity", branch_id="main", x=1.0, y=2.0)
    assert p.pinned == 0


def test_world_meta_singleton():
    m = WorldMeta(novel_id="test_001", novel_name="测试", schema_version="1.0")
    assert m.id == 1
