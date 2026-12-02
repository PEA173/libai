"""M2.13 Vault Scanner TDD Tests.

Task 1: Obsidian Vault Scanner — scan directory for .md files.
"""
import pytest
from pathlib import Path

from app.world_model.m2_13.vault_scanner import VaultScanner, VaultDocument


class TestVaultScanner:
    def test_scan_empty_directory(self, tmp_path):
        """扫描空目录 → 返回空列表。"""
        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert result == []

    def test_scan_finds_markdown_files(self, tmp_path):
        """扫描含 .md 文件的目录。"""
        (tmp_path / "Characters").mkdir()
        (tmp_path / "Characters" / "张三.md").write_text("张三内容")
        (tmp_path / "Locations").mkdir()
        (tmp_path / "Locations" / "京城.md").write_text("京城内容")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 2
        filenames = [doc.filename for doc in result]
        assert "张三.md" in filenames
        assert "京城.md" in filenames

    def test_scan_ignores_hidden_directories(self, tmp_path):
        """忽略隐藏目录（如 .obsidian/）。"""
        (tmp_path / ".obsidian").mkdir()
        (tmp_path / ".obsidian" / "config.md").write_text("config")
        (tmp_path / "Characters").mkdir()
        (tmp_path / "Characters" / "张三.md").write_text("内容")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 1
        assert result[0].filename == "张三.md"

    def test_scan_ignores_non_markdown_files(self, tmp_path):
        """忽略非 .md 文件。"""
        (tmp_path / "readme.txt").write_text("readme")
        (tmp_path / "image.png").write_bytes(b"fake png")
        (tmp_path / "Characters").mkdir()
        (tmp_path / "Characters" / "张三.md").write_text("内容")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 1
        assert result[0].filename == "张三.md"

    def test_vault_document_contains_content(self, tmp_path):
        """VaultDocument 包含文件内容。"""
        (tmp_path / "Characters").mkdir()
        (tmp_path / "Characters" / "张三.md").write_text("张三的内容")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 1
        assert result[0].content == "张三的内容"

    def test_vault_document_contains_frontmatter(self, tmp_path):
        """VaultDocument 包含 frontmatter。"""
        (tmp_path / "Characters").mkdir()
        content = "---\ntype: character\nname: 张三\n---\n张三的内容"
        (tmp_path / "Characters" / "张三.md").write_text(content)

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 1
        assert result[0].frontmatter["type"] == "character"
        assert result[0].frontmatter["name"] == "张三"

    def test_scan_nested_directories(self, tmp_path):
        """递归扫描嵌套目录。"""
        (tmp_path / "Characters" / "Protagonists").mkdir(parents=True)
        (tmp_path / "Characters" / "Protagonists" / "张三.md").write_text("主角张三")
        (tmp_path / "Characters" / "Antagonists").mkdir(parents=True)
        (tmp_path / "Characters" / "Antagonists" / "李四.md").write_text("反派李四")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 2

    def test_vault_document_stores_relative_path(self, tmp_path):
        """VaultDocument 存储相对路径。"""
        (tmp_path / "Characters").mkdir()
        (tmp_path / "Characters" / "张三.md").write_text("内容")

        scanner = VaultScanner(tmp_path)
        result = scanner.scan()
        assert len(result) == 1
        # relative_path 从 vault_path 开始
        assert "Characters" in result[0].relative_path
        assert "张三.md" in result[0].relative_path
