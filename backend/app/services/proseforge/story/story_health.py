"""Story health check — three-tier: OK / WARN / FAIL. Adapted from ProseForge."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


import json
from typing import Any, Dict, List

import aiosqlite


async def check_story_health(db: aiosqlite.Connection, novel_id: int) -> Dict[str, Any]:
    """Run story health checks against the database.
    
    Returns:
        {
            "status": "OK" | "WARN" | "FAIL",
            "contract_count": int,
            "commit_count": int,
            "warnings": [str],
            "failures": [str],
            "empty_hints": [str],
        }
    """
    warnings: List[str] = []
    failures: List[str] = []
    
    # Count contracts and commits
    cursor = await db.execute(
        "SELECT COUNT(*) FROM pf_story_contracts WHERE novel_id = ? AND contract_type = 'chapter'",
        (novel_id,)
    )
    contract_count = (await cursor.fetchone())[0]
    
    cursor = await db.execute(
        "SELECT COUNT(*) FROM pf_story_commits WHERE novel_id = ?",
        (novel_id,)
    )
    commit_count = (await cursor.fetchone())[0]
    
    # Check for uncommitted chapters
    if contract_count > commit_count:
        warnings.append(
            f"{contract_count} 个合同但只有 {commit_count} 个提交 — "
            f"{contract_count - commit_count} 个章节未提交"
        )
    
    # Check contracts without matching commits
    cursor = await db.execute("""
        SELECT sc.chapter_no FROM pf_story_contracts sc
        LEFT JOIN pf_story_commits scom ON sc.novel_id = scom.novel_id AND sc.chapter_no = scom.chapter_no
        WHERE sc.novel_id = ? AND sc.contract_type = 'chapter' AND scom.id IS NULL
    """, (novel_id,))
    uncommitted = await cursor.fetchall()
    if uncommitted:
        ch_nums = [row[0] for row in uncommitted]
        warnings.append(f"以下章节有合同但无提交: {ch_nums}")
    
    # Check commits without contracts
    cursor = await db.execute("""
        SELECT scom.chapter_no FROM pf_story_commits scom
        LEFT JOIN pf_story_contracts sc ON scom.novel_id = sc.novel_id AND scom.chapter_no = sc.chapter_no
        WHERE scom.novel_id = ? AND sc.id IS NULL
    """, (novel_id,))
    no_contract = await cursor.fetchall()
    if no_contract:
        ch_nums = [row[0] for row in no_contract]
        warnings.append(f"以下章节有提交但无合同: {ch_nums}")
    
    # Check for empty commits (word_count <= 0)
    cursor = await db.execute(
        "SELECT chapter_no, commit_json FROM pf_story_commits WHERE novel_id = ?",
        (novel_id,)
    )
    commits = await cursor.fetchall()
    for ch_no, commit_json_str in commits:
        try:
            commit = json.loads(commit_json_str) if commit_json_str else {}
            wc = commit.get("word_count", 0)
            if wc <= 0:
                failures.append(f"空提交: ch{ch_no} word_count={wc}")
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[story_health] Suppressed: %s", exc)
    
    # Determine tier
    if failures:
        status = "FAIL"
    elif warnings:
        status = "WARN"
    else:
        status = "OK"
    
    empty_hints = []
    if contract_count == 0:
        empty_hints.append("当前还没有合同（未开始写作流程）")
    if commit_count == 0:
        empty_hints.append("当前还没有提交（未开始写作流程）")
    
    return {
        "status": status,
        "contract_count": contract_count,
        "commit_count": commit_count,
        "warnings": warnings,
        "failures": failures,
        "issues": failures + warnings,
        "empty_hints": empty_hints,
    }
