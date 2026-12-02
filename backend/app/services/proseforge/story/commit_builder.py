"""Chapter commit builder — records chapter completion and extracts events."""
from __future__ import annotations

import json
from typing import Any, Dict

import aiosqlite


def count_chinese(text: str) -> int:
    """Count Chinese characters in text."""
    return sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')


async def build_chapter_commit(
    db: aiosqlite.Connection,
    novel_id: int,
    chapter_no: int,
    content: str,
    title: str = "",
    guard_summary: dict | None = None,
) -> Dict[str, Any]:
    """Build and save a chapter commit record."""
    word_count = count_chinese(content)
    
    commit = {
        "chapter_no": chapter_no,
        "title": title,
        "word_count": word_count,
        "events": [],
        "guard_summary": guard_summary or {},
    }
    
    # Save to database
    await db.execute(
        "INSERT INTO pf_story_commits (novel_id, chapter_no, commit_json) VALUES (?, ?, ?)",
        (novel_id, chapter_no, json.dumps(commit, ensure_ascii=False)),
    )
    await db.commit()
    
    return commit
