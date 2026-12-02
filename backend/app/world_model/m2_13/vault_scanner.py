"""M2.13 Vault Scanner — scan Obsidian Vault for Markdown files.

Responsibilities:
- Recursively scan directory for .md files
- Filter out hidden directories (.obsidian, etc.)
- Read raw content and parse frontmatter (mechanical, not semantic)
- Store relative path from vault root

NOT responsibilities:
- Business semantic parsing (character/location/event inference)
- Wikilink resolution
- Entity/Relationship mapping
"""
from dataclasses import dataclass, field
from pathlib import Path
import logging

import frontmatter

logger = logging.getLogger(__name__)


@dataclass
class VaultDocument:
    """Vault 中的 Markdown 文件。"""
    path: str               # 绝对路径
    relative_path: str       # 相对 Vault 根目录的路径
    filename: str           # 文件名（不含目录）
    content: str            # 原始文件内容
    frontmatter: dict = field(default_factory=dict)  # YAML frontmatter


# Directories to skip during scan
SKIP_DIRS = {".obsidian", ".git", ".trash", "__pycache__", "node_modules"}


class VaultScanner:
    """Vault 扫描器。"""

    def __init__(self, vault_path: str | Path):
        self.vault_path = Path(vault_path).resolve()

    def scan(self) -> list[VaultDocument]:
        """递归扫描所有 .md 文件。

        Returns:
            VaultDocument 列表（按路径排序）
        """
        if not self.vault_path.exists():
            return []

        documents = []
        self._scan_recursive(self.vault_path, documents)

        # Sort by relative_path for deterministic order
        documents.sort(key=lambda d: d.relative_path)
        return documents

    def _scan_recursive(self, current_path: Path, documents: list[VaultDocument]) -> None:
        """递归扫描目录。"""
        try:
            entries = list(current_path.iterdir())
        except PermissionError:
            logger.warning(f"[scanner] 无权限访问: {current_path}")
            return

        for entry in entries:
            if entry.is_dir():
                # Skip hidden directories
                if entry.name.startswith(".") and entry.name in SKIP_DIRS:
                    continue
                # Also skip any dot-prefixed directories
                if entry.name.startswith(".") and entry.name not in {".", ".."}:
                    continue
                self._scan_recursive(entry, documents)
            elif entry.is_file() and entry.suffix.lower() == ".md":
                doc = self._read_document(entry)
                if doc is not None:
                    documents.append(doc)

    def _read_document(self, file_path: Path) -> VaultDocument | None:
        """读取单个 Markdown 文件。"""
        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            logger.warning(f"[scanner] UTF-8 解码失败: {file_path}")
            return None
        except OSError as e:
            logger.warning(f"[scanner] 读取失败 {file_path}: {e}")
            return None

        # Parse frontmatter (mechanical operation)
        frontmatter_dict = self._parse_frontmatter(content)

        # Calculate relative path
        relative_path = str(file_path.relative_to(self.vault_path))

        return VaultDocument(
            path=str(file_path),
            relative_path=relative_path,
            filename=file_path.name,
            content=content,
            frontmatter=frontmatter_dict,
        )

    @staticmethod
    def _parse_frontmatter(content: str) -> dict:
        """解析 YAML frontmatter（mechanical, not semantic）。"""
        try:
            post = frontmatter.loads(content)
            return dict(post.metadata)
        except Exception:
            # YAML parse error → empty frontmatter
            return {}
