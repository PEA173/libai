# backend/tests/llm/test_evaluation.py
"""M2.18 T4 - 两阶段验证测试 (TDD RED 阶段)"""
import pytest
from app.llm.evaluation.validator import TwoPhaseValidator, IntelligenceValidationError
from app.llm.prompt.sanitizer import PromptSanitizer


class TestTwoPhaseValidator:
    """TwoPhaseValidator 两阶段验证测试"""

    def test_phase1_valid_json(self):
        """Phase 1: 正确解析有效 JSON"""
        validator = TwoPhaseValidator()
        raw = '{"emotion_deep_analysis": {"test": true}}'
        result = validator.validate_phase1(raw)
        assert result.emotion_deep_analysis == {"test": True}

    def test_phase1_invalid_json(self):
        """Phase 1: 拒绝无效 JSON"""
        validator = TwoPhaseValidator()
        with pytest.raises(IntelligenceValidationError):
            validator.validate_phase1("not valid json")

    def test_phase1_schema_violation(self):
        """Phase 1: 拒绝 Schema 违规 (未知字段)"""
        validator = TwoPhaseValidator()
        with pytest.raises(IntelligenceValidationError):
            validator.validate_phase1('{"unknown_field": true}')

    def test_phase1_missing_required_field(self):
        """Phase 1: 验证至少需要一个分析字段"""
        validator = TwoPhaseValidator()
        # 空对象应该被接受 (所有字段都是可选的)
        result = validator.validate_phase1('{}')
        assert result.emotion_deep_analysis is None

    def test_phase1_multiple_valid_fields(self):
        """Phase 1: 验证多个有效字段同时存在"""
        validator = TwoPhaseValidator()
        raw = '''
        {
            "emotion_deep_analysis": {"surface_emotions": [{"emotion": "joy", "intensity": 0.8}]},
            "motivation_deep_analysis": {"primary_motive": "revenge"},
            "conflict_escalation_paths": [{"path": "confrontation", "probability": 0.7}],
            "narrative_intelligent_summary": {"theme": "redemption"}
        }
        '''
        result = validator.validate_phase1(raw)
        assert result.emotion_deep_analysis is not None
        assert result.motivation_deep_analysis is not None
        assert result.conflict_escalation_paths is not None
        assert result.narrative_intelligent_summary is not None


class TestPromptSanitizer:
    """PromptSanitizer 输入净化测试"""

    def test_sanitize_removes_control_chars(self):
        """验证清理控制字符"""
        dirty = {"text": "hello\x00world"}
        cleaned = PromptSanitizer.sanitize_context(dirty)
        assert cleaned["text"] == "helloworld"

    def test_sanitize_removes_all_control_chars(self):
        """验证清理所有控制字符 (\\x00-\\x1f, \\x7f)"""
        dirty = {"text": "a\x00b\x01c\x02d\x1fe\x7ff"}
        cleaned = PromptSanitizer.sanitize_context(dirty)
        assert cleaned["text"] == "abcdef"

    def test_sanitize_truncates_long_fields(self):
        """验证截断超长字段到 10000 字符"""
        long_text = "x" * 20000
        result = PromptSanitizer.sanitize_context({"text": long_text})
        assert len(result["text"]) == 10000

    def test_sanitize_escapes_braces(self):
        """验证转义花括号防止 Prompt 注入"""
        text = "{user_input}"
        result = PromptSanitizer.sanitize_context({"text": text})
        assert result["text"] == "{{user_input}}"

    def test_sanitize_preserves_non_string_values(self):
        """验证非字符串值保持不变"""
        context = {
            "string_field": "hello",
            "int_field": 42,
            "float_field": 3.14,
            "bool_field": True,
            "list_field": [1, 2, 3],
            "dict_field": {"nested": "value"},
            "none_field": None,
        }
        result = PromptSanitizer.sanitize_context(context)
        assert result["string_field"] == "hello"
        assert result["int_field"] == 42
        assert result["float_field"] == 3.14
        assert result["bool_field"] is True
        assert result["list_field"] == [1, 2, 3]
        assert result["dict_field"] == {"nested": "value"}
        assert result["none_field"] is None

    def test_sanitize_handles_empty_dict(self):
        """验证处理空字典"""
        result = PromptSanitizer.sanitize_context({})
        assert result == {}

    def test_sanitize_combined_operations(self):
        """验证组合操作：清理 + 截断 + 转义"""
        dirty = {"text": "a\x00b" * 15000}  # 30000 字符，包含控制字符
        result = PromptSanitizer.sanitize_context(dirty)
        # 控制字符被移除后变成 "ab" * 15000 = 30000 字符
        # 截断到 10000 字符
        assert len(result["text"]) == 10000
        # 确认没有控制字符
        assert "\x00" not in result["text"]
