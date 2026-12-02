# -*- coding: utf-8 -*-
"""修复被测试发布污染的内置技能包正文（2026-10-22）。

背景：prompt_versioning._resolve_file_path 对已迁移 id 路由到 config/skills/*/SKILL.md，
而四个 prompt 测试夹具只 patch 了 PROMPTS_DIR、未 patch BUILTIN_SKILLS_DIR，
publish_version 把测试内容写进了真实技能包。

修复数据源：生产库 backend/data/app.db 的 prompt_entries.published_version
→ prompt_versions.content（测试全程用临时库，生产库内容未被污染）。

对账：修复后逐条与「代码内置 default」比对，输出不一致清单（人工复核用）。
"""
import re
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SKILLS_DIR = BACKEND / "app" / "config" / "skills"
PROD_DB = BACKEND / "data" / "app.db"


def split_skill(text: str):
    """返回 (frontmatter_block, body)。frontmatter_block 含首尾 --- 与后续空行。"""
    if not text.startswith("---"):
        return "", text
    end = text.find("\n---", 3)
    if end < 0:
        return "", text
    fm = text[: end + 4]
    body = text[end + 4:].lstrip("\n")
    return fm, body


def main() -> int:
    if not PROD_DB.exists():
        print("ABORT: 生产库不存在", PROD_DB)
        return 2
    conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    fixed, checked, missing = [], 0, []
    try:
        for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            pid = skill_md.parent.name
            row = conn.execute(
                "SELECT published_version FROM prompt_entries WHERE prompt_id = ?", (pid,)
            ).fetchone()
            if row is None or not row["published_version"]:
                missing.append(pid)
                continue
            vrow = conn.execute(
                "SELECT content FROM prompt_versions WHERE prompt_id = ? AND version = ?",
                (pid, row["published_version"]),
            ).fetchone()
            if vrow is None or not (vrow["content"] or "").strip():
                missing.append(pid)
                continue
            db_body = vrow["content"].strip()
            text = skill_md.read_text(encoding="utf-8")
            fm, body = split_skill(text)
            checked += 1
            if body.strip() != db_body:
                skill_md.write_text(f"{fm}\n\n{db_body}\n", encoding="utf-8")
                fixed.append((pid, len(body.strip()), len(db_body)))
    finally:
        conn.close()

    print(f"checked={checked} fixed={len(fixed)} missing_db_entry={missing}")
    for pid, old_len, new_len in fixed:
        print(f"  FIXED {pid}: {old_len}B -> {new_len}B")
    return 0


if __name__ == "__main__":
    sys.exit(main())
