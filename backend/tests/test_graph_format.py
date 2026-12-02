"""Tests for graph data format conversion (Standard Schema)."""
import pytest
from app.services.batch_graph_pipeline import _normalize_for_frontend


class TestNormalizeForFrontend:
    """Test _normalize_for_frontend converts to Standard Schema format."""

    def test_empty_input(self):
        result = _normalize_for_frontend([], [])
        assert result == {'entities': [], 'relationships': []}

    def test_single_entity_no_relationships(self):
        entities = [{'name': 'Alice', 'type': 'person'}]
        result = _normalize_for_frontend(entities, [])
        assert 'entities' in result
        assert 'relationships' in result
        assert len(result['entities']) == 1
        assert result['entities'][0]['name'] == 'Alice'
        assert result['entities'][0]['type'] == 'person'
        assert result['entities'][0]['role'] == 'neutral'

    def test_entity_with_description(self):
        entities = [{
            'name': 'Bob',
            'type': 'person',
            'description': 'A wizard',
            'aliases': ['Robert'],
            'rarity': 'legendary',
        }]
        result = _normalize_for_frontend(entities, [])
        entity = result['entities'][0]
        assert entity['description'] == 'A wizard'
        assert entity['aliases'] == ['Robert']
        assert entity['rarity'] == 'legendary'

    def test_relationships_format(self):
        relationships = [{
            'source': 'Alice',
            'target': 'Bob',
            'relation': 'friend',
            'type': 'social',
            'weight': 2,
            'evidence': 'Chapter 1',
        }]
        result = _normalize_for_frontend([], relationships)
        assert len(result['relationships']) == 1
        rel = result['relationships'][0]
        assert rel['source'] == 'Alice'
        assert rel['target'] == 'Bob'
        assert rel['relation'] == 'friend'
        assert rel['type'] == 'social'
        assert rel['weight'] == 2
        assert rel['evidence'] == 'Chapter 1'

    def test_role_inference_from_degree(self):
        """Role should be inferred based on connection degree."""
        entities = [
            {'name': 'Hero'},
            {'name': 'Villain'},
            {'name': 'Extra'},
        ]
        # Hero connects to 8+ nodes => protagonist
        # Villain connects to 4-7 => supporting
        # Extra connects to 1-3 => minor
        relationships = []
        for i in range(8):
            relationships.append({'source': 'Hero', 'target': f'target{i}'})
        for i in range(4):
            relationships.append({'source': 'Villain', 'target': f'villain_target{i}'})
        relationships.append({'source': 'Extra', 'target': 'Hero'})

        result = _normalize_for_frontend(entities, relationships)
        entities_by_name = {e['name']: e for e in result['entities']}
        assert entities_by_name['Hero']['role'] == 'protagonist'
        assert entities_by_name['Villain']['role'] == 'supporting'
        assert entities_by_name['Extra']['role'] == 'minor'

    def test_centrality_score(self):
        """centrality_score should be degree * 10, capped at 100."""
        entities = [{'name': 'A'}, {'name': 'B'}]
        relationships = []
        for i in range(15):
            relationships.append({'source': 'A', 'target': f'X{i}'})
        relationships.append({'source': 'B', 'target': 'A'})

        result = _normalize_for_frontend(entities, relationships)
        entities_by_name = {e['name']: e for e in result['entities']}
        assert entities_by_name['A']['centrality_score'] == 100
        assert entities_by_name['B']['centrality_score'] == 10

    def test_preserves_extra_fields(self):
        """Original entity fields should be preserved in entities."""
        entities = [{'name': 'X', 'type': 'location', 'custom': 'value'}]
        result = _normalize_for_frontend(entities, [])
        entity = result['entities'][0]
        assert entity['type'] == 'location'

    def test_missing_relation_defaults_to_type(self):
        """If relation field is missing, fall back to type field."""
        relationships = [{'source': 'A', 'target': 'B', 'type': 'romance'}]
        result = _normalize_for_frontend([], relationships)
        assert result['relationships'][0]['relation'] == 'romance'

    def test_default_relation_value(self):
        """If both relation and type are missing, default to '认识'."""
        relationships = [{'source': 'A', 'target': 'B'}]
        result = _normalize_for_frontend([], relationships)
        assert result['relationships'][0]['relation'] == '认识'

    def test_full_pipeline(self):
        """End-to-end test with realistic data."""
        entities = [
            {'name': '孙悟空', 'type': 'person', 'description': '齐天大圣', 'aliases': ['猴子', '大圣']},
            {'name': '唐僧', 'type': 'person', 'description': '取经人'},
            {'name': '猪八戒', 'type': 'person'},
            {'name': '白龙马', 'type': 'person'},
            {'name': '观音', 'type': 'deity'},
            {'name': '如来', 'type': 'deity'},
            {'name': '玉帝', 'type': 'deity'},
            {'name': '牛魔王', 'type': 'person'},
            {'name': '铁扇公主', 'type': 'person'},
            {'name': '红孩儿', 'type': 'person'},
        ]
        relationships = [
            {'source': '孙悟空', 'target': '唐僧', 'relation': '师徒', 'type': 'social', 'weight': 5},
            {'source': '孙悟空', 'target': '猪八戒', 'relation': '师兄弟', 'type': 'social', 'weight': 3},
            {'source': '孙悟空', 'target': '白龙马', 'relation': '师兄弟', 'type': 'social', 'weight': 2},
            {'source': '孙悟空', 'target': '观音', 'relation': '求助', 'type': 'social', 'weight': 4},
            {'source': '孙悟空', 'target': '如来', 'relation': '对手', 'type': 'conflict', 'weight': 5},
            {'source': '孙悟空', 'target': '玉帝', 'relation': '大闹天宫', 'type': 'conflict', 'weight': 5},
            {'source': '孙悟空', 'target': '牛魔王', 'relation': '结拜兄弟', 'type': 'social', 'weight': 4},
            {'source': '孙悟空', 'target': '铁扇公主', 'relation': '借扇', 'type': 'social', 'weight': 3},
            {'source': '孙悟空', 'target': '红孩儿', 'relation': '降伏', 'type': 'conflict', 'weight': 4},
            {'source': '唐僧', 'target': '猪八戒', 'relation': '师徒', 'type': 'social', 'weight': 3},
            {'source': '唐僧', 'target': '白龙马', 'relation': '师徒', 'type': 'social', 'weight': 2},
            {'source': '唐僧', 'target': '观音', 'relation': '祈求保佑', 'type': 'social', 'weight': 3},
            {'source': '唐僧', 'target': '如来', 'relation': '受命取经', 'type': 'social', 'weight': 4},
        ]

        result = _normalize_for_frontend(entities, relationships)
        assert 'entities' in result
        assert 'relationships' in result

        entities_by_name = {e['name']: e for e in result['entities']}
        assert entities_by_name['孙悟空']['role'] == 'protagonist'
        assert entities_by_name['唐僧']['role'] == 'supporting'

        assert len(result['relationships']) == 13
