"""M2.13 Task 2 TDD Tests.

Task 2.1: EntityMapper — map VaultDocument to EntityCreateRequest.
"""
import pytest
from pathlib import Path

from app.world_model.m2_13.vault_scanner import VaultDocument
from app.world_model.m2_13.entity_mapper import EntityMapper, EntityCreateRequest


def _make_vault_doc(frontmatter: dict, content: str = "body",
                     filename: str = "张三.md", relative_path: str = "Characters/张三.md") -> VaultDocument:
    """Helper to create VaultDocument for testing."""
    return VaultDocument(
        path=f"/tmp/{relative_path}",
        relative_path=relative_path,
        filename=filename,
        content=content,
        frontmatter=frontmatter,
    )


class TestEntityTypeInference:
    def test_frontmatter_type_priority(self):
        """frontmatter.type 优先。"""
        doc = _make_vault_doc({"type": "character", "name": "张三"}, relative_path="Locations/张三.md")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.entity_type == "character"

    def test_folder_fallback(self):
        """目录推断 fallback。"""
        doc = _make_vault_doc({"name": "张三"}, relative_path="Locations/张三.md")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.entity_type == "location"

    def test_unknown_type_default(self):
        """无 frontmatter + 无匹配目录 → unknown。"""
        doc = _make_vault_doc({}, relative_path="Misc/张三.md")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.entity_type == "unknown"


class TestNameResolution:
    def test_frontmatter_name_priority(self):
        """frontmatter.name 优先。"""
        doc = _make_vault_doc({"name": "张三"}, filename="zhangsan.md")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.name == "张三"

    def test_filename_fallback(self):
        """文件名 fallback。"""
        doc = _make_vault_doc({}, filename="张三（少年）.md")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.name == "张三（少年）"


class TestIdentityPassthrough:
    def test_frontmatter_id_passed_through(self):
        """frontmatter.id 传递。"""
        doc = _make_vault_doc({"id": "char_001", "name": "张三"})
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.entity_id == "char_001"

    def test_no_id_results_in_none(self):
        """无 frontmatter.id → None。"""
        doc = _make_vault_doc({"name": "张三"})
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.entity_id is None


class TestAttributesPreserved:
    def test_frontmatter_attributes_preserved(self):
        """frontmatter 属性保留在 attributes 中。"""
        doc = _make_vault_doc({"name": "张三", "age": 25, "faction": "青云门"})
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.attributes["age"] == 25
        assert result.attributes["faction"] == "青云门"

    def test_type_name_excluded_from_attributes(self):
        """type 和 name 不包含在 attributes 中。"""
        doc = _make_vault_doc({"type": "character", "name": "张三", "age": 25})
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert "type" not in result.attributes
        assert "name" not in result.attributes
        assert "id" not in result.attributes


class TestWikilinkExtraction:
    def test_wikilinks_extracted(self):
        """Wikilinks 提取到 wikilinks 字段。"""
        doc = _make_vault_doc(
            {"name": "张三"},
            content="张三认识[[李四]]和[[王五]]。"
        )
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert "李四" in result.wikilinks
        assert "王五" in result.wikilinks

    def test_no_wikilinks_empty_list(self):
        """无 wikilinks → 空列表。"""
        doc = _make_vault_doc({"name": "张三"}, content="纯文本无链接。")
        mapper = EntityMapper()
        result = mapper.map_to_entity_create_request(doc)
        assert result.wikilinks == []
