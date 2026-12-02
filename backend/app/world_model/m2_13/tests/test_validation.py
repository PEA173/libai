"""M2.13 Task 3 TDD Tests.

Task 3: Validation Layer - data safety check before WorldService.
"""
import pytest
from app.world_model.m2_13.entity_mapper import EntityCreateRequest
from app.world_model.m2_13.validation import ValidationResult, ImportValidator


class TestEntityValidation:
    def test_valid_entity(self):
        """合法 EntityCreateRequest。"""
        req = EntityCreateRequest(
            entity_id=None,
            entity_type="character",
            name="张三",
            attributes={"age": 25},
            source_file="Characters/张三.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        assert result.valid is True
        assert result.errors == []

    def test_missing_name(self):
        """name 为空 → 错误。"""
        req = EntityCreateRequest(
            entity_id=None,
            entity_type="character",
            name="",
            source_file="Characters/empty.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        assert result.valid is False
        assert any("name" in e.lower() for e in result.errors)

    def test_invalid_entity_id_pattern(self):
        """entity_id 不符合 pattern → 错误。"""
        req = EntityCreateRequest(
            entity_id="张三",
            entity_type="character",
            name="张三",
            source_file="Characters/张三.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        assert result.valid is False
        assert any("id" in e.lower() for e in result.errors)

    def test_valid_explicit_id(self):
        """显式合法 ID。"""
        req = EntityCreateRequest(
            entity_id="char_001",
            entity_type="character",
            name="张三",
            source_file="Characters/张三.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        assert result.valid is True

    def test_unknown_type_warning(self):
        """unknown type → 警告（Entity model 不支持，但允许导入）。"""
        req = EntityCreateRequest(
            entity_id=None,
            entity_type="unknown",
            name="某物",
            source_file="Misc/某物.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        # unknown type → 警告（非致命，允许导入）
        assert result.valid is True
        assert any("type" in w.lower() for w in result.warnings)

    def test_invalid_type(self):
        """非法 type → 警告。"""
        req = EntityCreateRequest(
            entity_id=None,
            entity_type="invalidtype",
            name="某物",
            source_file="Misc/某物.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        # 非法 type → 警告（非致命）
        assert any("type" in w.lower() for w in result.warnings)


class TestRelationshipValidation:
    def test_valid_relationship(self):
        """合法 Relationship 候选。"""
        validator = ImportValidator()
        result = validator.validate_relationship_candidate(
            source_id="char_zhangsan", target_id="char_lisi", relation_type="unknown"
        )
        assert result.valid is True

    def test_self_link_rejected(self):
        """自链接（source == target）→ 错误。"""
        validator = ImportValidator()
        result = validator.validate_relationship_candidate(
            source_id="char_zhangsan", target_id="char_zhangsan", relation_type="unknown"
        )
        assert result.valid is False
        assert any("self" in e.lower() for e in result.errors)

    def test_empty_target_rejected(self):
        """target 为空 → 错误。"""
        validator = ImportValidator()
        result = validator.validate_relationship_candidate(
            source_id="char_zhangsan", target_id="", relation_type="unknown"
        )
        assert result.valid is False


class TestValidationResult:
    def test_multiple_errors_collected(self):
        """多个错误全部收集。"""
        req = EntityCreateRequest(
            entity_id="bad id!",
            entity_type="character",
            name="",
            source_file="bad.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        assert result.valid is False
        assert len(result.errors) >= 2

    def test_warnings_not_fatal(self):
        """警告不阻止 valid。"""
        req = EntityCreateRequest(
            entity_id=None,
            entity_type="character",
            name="张三",
            source_file="Characters/张三.md",
        )
        validator = ImportValidator()
        result = validator.validate_entity(req)
        # 无警告 → valid
        assert result.valid is True
