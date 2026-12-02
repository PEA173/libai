# backend/tests/test_diff_generator.py
import pytest
from app.core.diff_generator import generate_diff, DiffResult, HunkType


def test_identical_text_produces_no_changes():
    result = generate_diff("hello\nworld\n", "hello\nworld\n", "无修改")
    assert all(h.type == HunkType.EQUAL for h in result.hunks)
    assert result.stats["additions"] == 0
    assert result.stats["deletions"] == 0


def test_insertion_detected():
    result = generate_diff("line1\nline3\n", "line1\nline2\nline3\n", "插入 line2")
    insert_hunks = [h for h in result.hunks if h.type == HunkType.INSERT]
    assert len(insert_hunks) >= 1
    assert result.stats["additions"] >= 1


def test_deletion_detected():
    result = generate_diff("line1\nline2\nline3\n", "line1\nline3\n", "删除 line2")
    delete_hunks = [h for h in result.hunks if h.type == HunkType.DELETE]
    assert len(delete_hunks) >= 1
    assert result.stats["deletions"] >= 1


def test_replace_detected():
    result = generate_diff("old text\n", "new text\n", "替换内容")
    replace_hunks = [h for h in result.hunks if h.type == HunkType.REPLACE]
    assert len(replace_hunks) >= 1
    assert result.stats["changes"] >= 1


def test_intent_and_target_preserved():
    result = generate_diff("a\n", "b\n", "测试意图", target_type="outline", target_id=42)
    assert result.intent == "测试意图"
    assert result.target_type == "outline"
    assert result.target_id == 42
