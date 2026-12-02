"""Markdown Parser：frontmatter + 双链 + body sections 解析。
单向流入口，不写任何文件。"""
import re
from dataclasses import dataclass, field
from pathlib import Path
import frontmatter
import logging

logger = logging.getLogger(__name__)
WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")

@dataclass
class ParsedDocument:
    frontmatter: dict
    body: str
    wikilinks: list = field(default_factory=list)
    file_path: str = ""

def parse_markdown_file(path: Path) -> ParsedDocument | None:
    if not path.exists():
        return None
    try:
        post = frontmatter.load(str(path))
        body = post.content
        wikilinks = WIKILINK_RE.findall(body)
        return ParsedDocument(
            frontmatter=dict(post.metadata),
            body=body,
            wikilinks=wikilinks,
            file_path=str(path),
        )
    except Exception as e:
        logger.warning(f"[parser] 解析失败 {path}: {e}")
        return None
