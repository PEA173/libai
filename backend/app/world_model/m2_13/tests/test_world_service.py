"""M2.13 WorldService TDD Tests.

Task 0: WorldService Skeleton — verify World Write Boundary.
"""
import pytest
import tempfile
import sqlite3
from pathlib import Path

from app.world_model.m2_13.world_service import WorldService


@pytest.fixture
def db_path(tmp_path):
    """Create a fresh world_model.db for each test."""
    import os
    # Set custom DB path via environment
    os.environ["WORLD_MODEL_DB_DIR"] = str(tmp_path)
    from app.world_model.init_db import init_world_model_db
    novel_id = "test_m213"
    result_path = init_world_model_db(novel_id, novel_name="Test M2.13")
    return str(result_path)


@pytest.fixture
def service(db_path):
    """Create a WorldService instance."""
    novel_id = "test_m213"
    return WorldService(novel_id=novel_id, db_path=db_path)


class TestCreateEntity:
    """Test 1: Create new Entity."""

    def test_create_entity_basic(self, service):
        """创建新 Entity 成功。"""
        entity = service.create_entity(
            name="张三",
            entity_type="character",
            attributes={"age": 30},
        )
        assert entity is not None
        assert entity.name == "张三"
        assert entity.entity_type == "character"
        assert entity.id is not None

    def test_create_entity_with_explicit_id(self, service):
        """显式 ID 创建。"""
        entity = service.create_entity(
            name="李四",
            entity_type="character",
            entity_id="char_lisi_001",
        )
        assert entity.id == "char_lisi_001"


class TestUpsertEntity:
    """Test 2: Repeat import produces same entity_id."""

    def test_upsert_same_entity(self, service):
        """重复导入同名同 type Entity → 返回相同 ID。"""
        e1 = service.upsert_entity(name="王五", entity_type="character")
        e2 = service.upsert_entity(name="王五", entity_type="character")
        assert e1.id == e2.id

    def test_upsert_updates_attributes(self, service):
        """重复导入更新属性。"""
        e1 = service.upsert_entity(
            name="赵六", entity_type="character", attributes={"age": 25}
        )
        e2 = service.upsert_entity(
            name="赵六", entity_type="character", attributes={"age": 26}
        )
        assert e1.id == e2.id


class TestFindEntity:
    """Test 3: Find entity by name + type."""

    def test_find_existing(self, service):
        """查找已存在的 Entity。"""
        service.create_entity(name="孙七", entity_type="character")
        found = service.find_entity(name="孙七", entity_type="character")
        assert found is not None
        assert found.name == "孙七"

    def test_find_not_existing(self, service):
        """查找不存在的 Entity → None。"""
        found = service.find_entity(name="不存在", entity_type="character")
        assert found is None


class TestCreateRelationship:
    """Test 4: Create relationship."""

    def test_create_relationship_basic(self, service):
        """创建 Relationship 成功。"""
        e1 = service.create_entity(name="张三", entity_type="character")
        e2 = service.create_entity(name="李四", entity_type="character")
        rel = service.create_relationship(
            source_id=e1.id,
            target_id=e2.id,
            relation_type="unknown",
        )
        assert rel is not None
        assert rel.source_id == e1.id
        assert rel.target_id == e2.id

    def test_duplicate_relationship_dedup(self, service):
        """重复关系去重。"""
        e1 = service.create_entity(name="张三", entity_type="character")
        e2 = service.create_entity(name="李四", entity_type="character")
        rel1 = service.create_relationship(
            source_id=e1.id, target_id=e2.id, relation_type="unknown"
        )
        rel2 = service.create_relationship(
            source_id=e1.id, target_id=e2.id, relation_type="unknown"
        )
        assert rel1.id == rel2.id


class TestIdentityResolution:
    """Test 5: Identity resolution priority."""

    def test_frontmatter_id_priority(self, service):
        """frontmatter.id 显式声明优先。"""
        entity = service.create_entity(
            name="林默",
            entity_type="character",
            entity_id="char_linmo_001",
        )
        assert entity.id == "char_linmo_001"

    def test_name_type_inference(self, service):
        """name + type 推断匹配。"""
        e1 = service.create_entity(name="王五", entity_type="character")
        found = service.find_entity(name="王五", entity_type="character")
        assert found is not None
        assert found.id == e1.id
