"""
Answer Quality - Commit Contract Tests（FAIL 阻断提交的契约证明）

验证 build_commit_instruction：
- FAIL → allow_commit=False，原文不得提交，占位不含原文；
- PARTIAL → 原文 + disclaimer；
- PASS / 无门禁 → 原样提交。
"""
import pytest
from app.services.answer_quality.models import ValidationResult
from app.services.answer_quality.service import build_commit_instruction


def _v(name: str, severity: str, message: str = "msg") -> ValidationResult:
    return ValidationResult(name, severity, message)


class TestCommitContract:
    def test_fail_blocks_commit(self):
        verdicts = [
            _v("book_category", "BLOCKER", "分类混淆"),
            _v("evidence", "MAJOR", "无证据"),
            _v("format", "INFO", "ok"),
        ]
        instr = build_commit_instruction("FAIL", verdicts)
        assert instr.allow_commit is False
        assert instr.commit_action == "block"
        assert instr.blocker_count == 1
        assert instr.major_count == 1
        assert "1 个阻断项" in instr.block_reason
        assert "1 个主要问题" in instr.block_reason
        assert instr.disclaimer == ""

    def test_fail_without_verdicts_still_blocks(self):
        instr = build_commit_instruction("FAIL", [])
        assert instr.allow_commit is False
        assert instr.commit_action == "block"

    def test_partial_commits_with_disclaimer(self):
        verdicts = [_v("format", "MINOR", "表格缺失"), _v("relevance", "INFO", "ok")]
        instr = build_commit_instruction("PARTIAL", verdicts)
        assert instr.allow_commit is True
        assert instr.commit_action == "commit_with_disclaimer"
        assert "1 处细节" in instr.disclaimer
        # 面向用户的中性提示：不回显内部校验器名/规则明细
        assert "表格缺失" not in instr.disclaimer
        assert "[" not in instr.disclaimer

    def test_partial_without_minors_plain_commit(self):
        instr = build_commit_instruction("PARTIAL", [_v("relevance", "INFO", "ok")])
        assert instr.allow_commit is True
        assert instr.commit_action == "commit"
        assert instr.disclaimer == ""

    def test_pass_plain_commit(self):
        verdicts = [_v("relevance", "INFO", "ok"), _v("format", "INFO", "ok")]
        instr = build_commit_instruction("PASS", verdicts)
        assert instr.allow_commit is True
        assert instr.commit_action == "commit"
        assert instr.block_reason == ""
        assert instr.disclaimer == ""

    def test_block_reason_contains_no_raw_answer(self):
        raw = "《斗破苍穹》是都市高武小说，分类：玄幻"
        verdicts = [_v("book_category", "BLOCKER", "分类混淆：目标 '都市高武'")]
        instr = build_commit_instruction("FAIL", verdicts)
        # 阻断原因仅由 validator 描述构成，不得内嵌原始答案全文
        assert raw not in instr.block_reason
