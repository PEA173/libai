from pathlib import Path
from backend.app.world_model.parser import parse_markdown_file

FIXTURE = Path(__file__).parent / "fixtures" / "test_vault" / "test_novel_001"

def test_parse_frontmatter():
    doc = parse_markdown_file(FIXTURE / "02_人物" / "char_aaa111李云.md")
    assert doc.frontmatter["id"] == "char_aaa111"  # id 纯 nanoid，脱离名字（架构冻结决策）
    assert doc.frontmatter["entity_type"] == "character"
    assert doc.frontmatter["name"] == "李云"
    assert doc.frontmatter["aliases"] == ["李少侠", "云公子"]

def test_parse_body():
    doc = parse_markdown_file(FIXTURE / "02_人物" / "char_aaa111李云.md")
    assert "李云是青云山弟子" in doc.body
    assert "## 经历" in doc.body

def test_parse_wikilinks():
    doc = parse_markdown_file(FIXTURE / "02_人物" / "char_aaa111李云.md")
    assert "王雪" in doc.wikilinks

def test_parse_chapter():
    doc = parse_markdown_file(FIXTURE / "06_章节" / "chap_001.md")
    assert doc.frontmatter["doc_type"] == "chapter"
    assert doc.frontmatter["chapter_number"] == 1

def test_parse_missing_file_returns_none():
    assert parse_markdown_file(FIXTURE / "nonexistent.md") is None
