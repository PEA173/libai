"""Diff 生成器 — 将 Agent 的修改意图转化为结构化差异"""
from pydantic import BaseModel, Field
from enum import Enum
from typing import Optional
import difflib


class HunkType(str, Enum):
    EQUAL = "equal"
    INSERT = "insert"
    DELETE = "delete"
    REPLACE = "replace"


class DiffHunk(BaseModel):
    """单个差异块"""
    type: HunkType
    old_start: int = 0
    old_end: int = 0
    new_start: int = 0
    new_end: int = 0
    old_text: str = ""
    new_text: str = ""


class DiffResult(BaseModel):
    """完整 Diff 结果"""
    before: str = Field(description="修改前原文")
    after: str = Field(description="修改后文本")
    intent: str = Field(description="Agent 的修改意图说明")
    hunks: list[DiffHunk] = Field(default_factory=list, description="行级差异块")
    stats: dict = Field(default_factory=dict, description="统计： additions/deletions/changes")
    target_type: str = Field(default="chapter", description="修改目标类型：chapter/outline/character/foreshadowing/world_setting")
    target_id: Optional[int] = Field(default=None, description="修改目标 ID")


def generate_diff(
    before: str,
    after: str,
    intent: str = "",
    target_type: str = "chapter",
    target_id: int | None = None,
) -> DiffResult:
    """生成结构化 Diff"""
    before_lines = before.splitlines(keepends=True)
    after_lines = after.splitlines(keepends=True)

    matcher = difflib.SequenceMatcher(None, before_lines, after_lines)
    hunks: list[DiffHunk] = []
    additions = 0
    deletions = 0
    changes = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        old_text = "".join(before_lines[i1:i2])
        new_text = "".join(after_lines[j1:j2])
        # difflib 的 opcode tag 已经是小写（equal/insert/delete/replace），
        # 与 HunkType 的枚举值一一对应，直接构造即可。
        # 注：原始 brief 中 HunkType(tag.upper().replace("REPLACE", "REPLACE"))
        # 会导致 'EQUAL' is not a valid HunkType 错误，故改为直接传入 tag。
        hunk_type = HunkType(tag)
        hunks.append(DiffHunk(
            type=hunk_type,
            old_start=i1, old_end=i2,
            new_start=j1, new_end=j2,
            old_text=old_text, new_text=new_text,
        ))
        if tag == "insert":
            additions += (j2 - j1)
        elif tag == "delete":
            deletions += (i2 - i1)
        elif tag == "replace":
            changes += max(i2 - i1, j2 - j1)

    return DiffResult(
        before=before, after=after, intent=intent, hunks=hunks,
        stats={"additions": additions, "deletions": deletions, "changes": changes},
        target_type=target_type, target_id=target_id,
    )
