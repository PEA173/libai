"""M2.13 Task 5 Integration Tests.

End-to-end verification of Import Pipeline.
"""
import pytest
from pathlib import Path

from app.world_model.m2_13.import_pipeline import ImportPipeline


@pytest.fixture
def vault_path(tmp_path):
    """Create a realistic Obsidian Vault fixture."""
    vault = tmp_path / "vault"

    # Characters/
    chars = vault / "Characters"
    chars.mkdir(parents=True)
    (chars / "张三.md").write_text(
        "---\n"
        "type: character\n"
        "name: 张三\n"
        "id: char_zhang_san\n"
        "age: 25\n"
        "faction: 魔族\n"
        "---\n"
        "# 张三\n"
        "\n"
        "[[李四]]\n"
        "[[王五]]\n",
        encoding="utf-8",
    )
    (chars / "李四.md").write_text(
        "---\n"
        "type: character\n"
        "name: 李四\n"
        "---\n"
        "# 李四\n"
        "\n"
        "[[张三]]\n",
        encoding="utf-8",
    )
    (chars / "王五.md").write_text(
        "---\n"
        "type: character\n"
        "name: 王五\n"
        "id: char_wang_wu\n"
        "---\n"
        "# 王五\n",
        encoding="utf-8",
    )

    # Locations/
    locs = vault / "Locations"
    locs.mkdir(parents=True)
    (locs / "长安.md").write_text(
        "---\n"
        "type: location\n"
        "name: 长安\n"
        "---\n"
        "# 长安\n",
        encoding="utf-8",
    )
    (locs / "边关.md").write_text(
        "---\n"
        "type: location\n"
        "name: 边关\n"
        "---\n"
        "# 边关\n",
        encoding="utf-8",
    )

    # Events/
    events = vault / "Events"
    events.mkdir(parents=True)
    (events / "大战.md").write_text(
        "---\n"
        "type: event\n"
        "name: 边关大战\n"
        "---\n"
        "# 边关大战\n",
        encoding="utf-8",
    )
    (events / "和议.md").write_text(
        "---\n"
        "type: event\n"
        "name: 和议\n"
        "---\n"
        "# 和议\n",
        encoding="utf-8",
    )

    # Items/ (instead of Misc to avoid unknown type)
    items = vault / "Items"
    items.mkdir(parents=True)
    (items / "神秘物品.md").write_text(
        "---\n"
        "type: item\n"
        "name: 神秘物品\n"
        "---\n"
        "# 神秘物品\n"
        "\n"
        "[[张三]]\n",
        encoding="utf-8",
    )

    # Broken file: empty content → no name, no type → fails validation
    (vault / "broken.md").write_text("", encoding="utf-8")

    # Duplicate entity (same name as 张三.md → idempotency test)
    (vault / "duplicate.md").write_text(
        "---\n"
        "type: character\n"
        "name: 张三\n"
        "---\n"
        "# 张三 duplicate\n",
        encoding="utf-8",
    )

    return str(vault)


class TestEndToEndImport:
    def test_full_vault_import(self, vault_path, tmp_path):
        """完整 Vault 端到端导入。"""
        db_path = str(tmp_path / "test.db")
        pipeline = ImportPipeline(vault_path, "test_m213", db_path)
        report = pipeline.import_vault()

        # 10 files total
        assert report.total_files == 10
        # broken.md skipped, others processed (9)
        assert report.processed_files == 9
        # 8 unique entities (张三, 李四, 王五, 长安, 边关, 大战, 和议, 神秘物品)
        # duplicate.md → UPDATE, not CREATE
        assert report.created_entities == 8
        assert report.updated_entities == 1
        # broken.md error
        assert report.skipped_files == 1
        assert len(report.errors) == 1


class TestEntityVerification:
    def test_entities_correctly_stored(self, vault_path, tmp_path):
        """Entity 正确落库 entities_index。"""
        db_path = str(tmp_path / "test.db")
        pipeline = ImportPipeline(vault_path, "test_m213", db_path)
        pipeline.import_vault()

        # Verify 张三 (explicit id)
        zs = pipeline.world_service.find_entity(name="张三", entity_type="character")
        assert zs is not None
        assert zs.id == "char_zhang_san"
        assert zs.entity_type == "character"

        # Verify 李四 (folder + frontmatter type)
        ls = pipeline.world_service.find_entity(name="李四", entity_type="character")
        assert ls is not None
        assert ls.id.startswith("char_")
        assert ls.entity_type == "character"

        # Verify 长安 (location)
        ca = pipeline.world_service.find_entity(name="长安", entity_type="location")
        assert ca is not None
        assert ca.id.startswith("loc_")

        # Verify 神秘物品 (item)
        mw = pipeline.world_service.find_entity(name="神秘物品", entity_type="item")
        assert mw is not None
        assert mw.id.startswith("item_")


class TestRelationshipVerification:
    def test_relationships_correctly_generated(self, vault_path, tmp_path):
        """Relationship 正确生成。"""
        db_path = str(tmp_path / "test.db")
        pipeline = ImportPipeline(vault_path, "test_m213", db_path)
        report = pipeline.import_vault()

        # 张三 -> 李四, 张三 -> 王五 (2 rels from 张三.md)
        # 李四 -> 张三 (1 rel from 李四.md)
        # 神秘物品 -> 张三 (1 rel from 神秘物品.md)
        assert report.created_relationships == 4

        # Verify specific relationship exists
        zs = pipeline.world_service.find_entity(name="张三", entity_type="character")
        ls = pipeline.world_service.find_entity(name="李四", entity_type="character")
        rel = pipeline.world_service.find_relationship(
            source_id=zs.id, target_id=ls.id
        )
        assert rel is not None


class TestErrorIsolation:
    def test_error_file_does_not_block_others(self, vault_path, tmp_path):
        """错误文件隔离：broken.md 不影响其他文件。"""
        db_path = str(tmp_path / "test.db")
        pipeline = ImportPipeline(vault_path, "test_m213", db_path)
        report = pipeline.import_vault()

        # broken.md is the only error
        assert report.skipped_files == 1
        assert len(report.errors) == 1
        assert "broken.md" in report.errors[0]

        # All other files processed successfully
        assert report.processed_files == 9


class TestIdempotency:
    def test_second_import_is_idempotent(self, vault_path, tmp_path):
        """二次导入幂等：UPDATE not CREATE，0 duplicate。"""
        db_path = str(tmp_path / "test.db")

        # First import
        pipeline1 = ImportPipeline(vault_path, "test_m213", db_path)
        report1 = pipeline1.import_vault()
        assert report1.created_entities == 8
        first_rel_count = report1.created_relationships

        # Second import (same vault, same db)
        pipeline2 = ImportPipeline(vault_path, "test_m213", db_path)
        report2 = pipeline2.import_vault()

        # Idempotency checks
        assert report2.created_entities == 0  # No new entities
        assert report2.updated_entities == 9  # All 9 processed files updated
        assert report2.created_relationships == 0  # No duplicate rels
        assert report2.processed_files == 9  # All processed
        assert report2.skipped_files == 1  # broken.md still skipped
