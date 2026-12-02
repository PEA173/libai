"""M2.13 Task 4 TDD Tests.

Task 4: Import Pipeline - orchestrate Scanner → Mapper → Validator → WorldService.
"""
import pytest
from pathlib import Path

from app.world_model.m2_13.import_pipeline import ImportPipeline, ImportReport


class TestEmptyVault:
    def test_empty_vault_returns_zero_report(self, tmp_path):
        """空 Vault → 所有计数为 0。"""
        vault = tmp_path / "vault"
        vault.mkdir()

        pipeline = ImportPipeline(vault_path=str(vault), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        assert report.total_files == 0
        assert report.processed_files == 0
        assert report.created_entities == 0
        assert report.errors == []


class TestSingleFileImport:
    def test_single_file_creates_entity(self, tmp_path):
        """单文件导入 → 创建 1 个 Entity。"""
        vault = tmp_path / "vault" / "Characters"
        vault.mkdir(parents=True)
        (vault / "张三.md").write_text("---\ntype: character\n---\n# 张三\n\n[[李四]]", encoding="utf-8")

        pipeline = ImportPipeline(vault_path=str(tmp_path / "vault"), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        assert report.total_files == 1
        assert report.processed_files == 1
        assert report.created_entities == 1
        assert report.errors == []


class TestDuplicateImport:
    def test_duplicate_import_updates(self, tmp_path):
        """重复导入同一文件 → UPDATE 而非 CREATE。"""
        vault = tmp_path / "vault" / "Characters"
        vault.mkdir(parents=True)
        (vault / "张三.md").write_text("---\ntype: character\n---\n# 张三\n", encoding="utf-8")

        pipeline = ImportPipeline(vault_path=str(tmp_path / "vault"), novel_id="test_novel", db_path=str(tmp_path / "test.db"))

        # 第一次导入
        report1 = pipeline.import_vault()
        assert report1.created_entities == 1
        assert report1.updated_entities == 0

        # 第二次导入（重复）
        report2 = pipeline.import_vault()
        assert report2.processed_files == 1
        assert report2.updated_entities == 1
        assert report2.created_entities == 0


class TestErrorIsolation:
    def test_error_file_does_not_block_others(self, tmp_path):
        """错误文件隔离 → 其他文件继续导入。"""
        vault = tmp_path / "vault"
        vault.mkdir()
        chars = vault / "Characters"
        chars.mkdir()
        (chars / "张三.md").write_text("---\ntype: character\n---\n# 张三\n", encoding="utf-8")
        (vault / "bad.md").write_text("", encoding="utf-8")  # 空内容 → 无 name
        (chars / "李四.md").write_text("---\ntype: character\n---\n# 李四\n", encoding="utf-8")

        pipeline = ImportPipeline(vault_path=str(vault), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        assert report.total_files == 3
        assert report.processed_files == 2  # 张三 + 李四
        assert report.skipped_files == 1  # bad.md
        assert len(report.errors) == 1


class TestWikilinkRelationship:
    def test_wikilink_creates_relationship(self, tmp_path):
        """wikilink → 创建 Relationship。"""
        vault = tmp_path / "vault" / "Characters"
        vault.mkdir(parents=True)
        (vault / "张三.md").write_text("---\ntype: character\n---\n[[李四]]", encoding="utf-8")
        (vault / "李四.md").write_text("---\ntype: character\n---\n# 李四", encoding="utf-8")

        pipeline = ImportPipeline(vault_path=str(tmp_path / "vault"), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        assert report.created_entities == 2
        assert report.created_relationships == 1


class TestImportReportStatistics:
    def test_report_statistics_correct(self, tmp_path):
        """ImportReport 统计正确。"""
        vault = tmp_path / "vault" / "Characters"
        vault.mkdir(parents=True)
        (vault / "a.md").write_text("---\ntype: character\n---\n# A\n", encoding="utf-8")
        (vault / "b.md").write_text("---\ntype: character\n---\n# B\n", encoding="utf-8")
        (vault / "bad.md").write_text("", encoding="utf-8")

        pipeline = ImportPipeline(vault_path=str(tmp_path / "vault"), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        assert report.total_files == 3
        assert report.processed_files == 2
        assert report.created_entities == 2
        assert report.skipped_files == 1


class TestTransactionRollback:
    def test_failed_file_rolls_back(self, tmp_path):
        """失败文件 rollback → 不影响成功文件。"""
        vault = tmp_path / "vault" / "Characters"
        vault.mkdir(parents=True)
        (vault / "good.md").write_text("---\ntype: character\n---\n# Good\n", encoding="utf-8")
        (vault / "bad.md").write_text("", encoding="utf-8")  # 无 name → 错误

        pipeline = ImportPipeline(vault_path=str(tmp_path / "vault"), novel_id="test_novel", db_path=str(tmp_path / "test.db"))
        report = pipeline.import_vault()

        # Good 文件应成功
        assert report.processed_files == 1
        assert report.created_entities == 1

        # Bad 文件被跳过
        assert report.skipped_files == 1
