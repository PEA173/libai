# backend/app/world_model/m2_16/tests/conftest.py
"""M2.16 test configuration and shared fixtures."""
import sys
from pathlib import Path

# Add backend directory to Python path
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import pytest


@pytest.fixture
def mock_simulation_result():
    """Mock SimulationResponse from M2.15."""
    return {
        "simulation_id": "sim_test_001",
        "diff": {
            "entities": [
                {
                    "entity_id": "char_zhang_san",
                    "entity_name": "张三",
                    "changes": [{"field": "age", "before": 25, "after": 30}],
                },
            ],
            "relationships": [
                {
                    "source_id": "char_zhang_san",
                    "target_id": "char_li_si",
                    "relation_type": "trust",
                    "before": 20,
                    "after": 80,
                },
            ],
        },
        "causal_chain": [
            {"id": "n1", "type": "intervention", "label": "age 25→30", "description": ""},
            {"id": "n2", "type": "entity_change", "label": "体力下降", "description": ""},
        ],
        "metrics": {"changed_entities": 1, "changed_relationships": 1},
    }


@pytest.fixture
def mock_world_snapshot():
    """Mock WorldSnapshotDTO."""
    return {
        "branch_id": "main",
        "entity_count": 10,
        "relationship_count": 15,
        "event_count": 5,
        "entities": [
            {"entity_id": "char_zhang_san", "name": "张三", "entity_type": "character", "state": {"age": 25}},
            {"entity_id": "char_li_si", "name": "李四", "entity_type": "character", "state": {"age": 28}},
        ],
        "relationships": [
            {"source_id": "char_zhang_san", "target_id": "char_li_si", "relation_type": "friend", "properties": {"trust": 20}},
        ],
    }


@pytest.fixture
def mock_narrative_context():
    """Mock NarrativeContextDTO."""
    return {
        "perspective": "third_person",
        "pace": "normal",
        "focus_entity_ids": ["char_zhang_san"],
        "recent_event_ids": ["evt_001", "evt_002"],
        "style_tags": ["dramatic", "realistic"],
        "user_settings": {},
        "available_perspectives": ["first_person", "third_person", "omniscient"],
        "available_tones": ["neutral", "dramatic", "concise", "dark", "light", "epic", "realistic"],
    }


@pytest.fixture
def mock_narrative_request():
    """Mock NarrativeRequest."""
    return {
        "simulation_id": "sim_test_001",
        "source_branch_id": "main",
        "narrative_mode": "explain",
        "perspective": "third_person",
        "focus_entity_ids": ["char_zhang_san"],
        "tone": "neutral",
        "style": "neutral",
        "language": "zh",
        "max_suggestions": 3,
    }


@pytest.fixture
def mock_explanation_response():
    """Mock NarrativeExplainResponse."""
    return {
        "simulation_id": "sim_test_001",
        "explanation": "由于张三年龄从 25 岁变为 30 岁，他与李四的信任关系发生了显著变化。",
        "style": "neutral",
        "perspective": "third_person",
        "confidence": 0.85,
        "referenced_entities": ["char_zhang_san", "char_li_si"],
        "referenced_events": ["evt_001"],
        "warnings": [],
        "created_at": "2026-08-05T10:00:00Z",
    }


@pytest.fixture
def mock_suggestions_response():
    """Mock NarrativeSuggestResponse."""
    return {
        "simulation_id": "sim_test_001",
        "suggestions": [
            {
                "id": "sugg_001",
                "type": "event_creation",
                "title": "张三离开军队",
                "description": "由于年龄增长，张三决定退役。",
                "confidence": 0.78,
                "related_entity_ids": ["char_zhang_san"],
                "potential_chain": ["evt_new_001", "evt_new_002"],
                "perspective": "third_person",
                "tone": "neutral",
            },
            {
                "id": "sugg_002",
                "type": "relationship_change",
                "title": "李四对张三态度转变",
                "description": "信任度提升导致关系缓和。",
                "confidence": 0.65,
                "related_entity_ids": ["char_zhang_san", "char_li_si"],
                "potential_chain": [],
                "perspective": "third_person",
                "tone": "neutral",
            },
        ],
        "perspective_used": "third_person",
    }
