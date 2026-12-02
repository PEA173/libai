# -*- coding: utf-8 -*-
"""集中式中文错误翻译器 to_chinese_error 的单元测试。"""
from app.core.zh_error_translator import to_chinese_error


class TestChinesePassthrough:
    """已含中文的消息必须原样返回，不做二次处理。"""

    def test_chinese_detail_unchanged(self):
        assert to_chinese_error("小说不存在") == "小说不存在"

    def test_chinese_with_ascii_fragments_unchanged(self):
        assert to_chinese_error("仅支持 .txt / .md / .docx 格式") == "仅支持 .txt / .md / .docx 格式"

    def test_empty_and_none(self):
        assert to_chinese_error(None) == "请求失败"
        assert to_chinese_error("") == "请求失败"


class TestPhraseMapping:
    """高频短语映射表必须命中。"""

    def test_not_found_variants(self):
        assert "不存在" in to_chinese_error("Chapter not found")
        assert "不存在" in to_chinese_error("Entity not found")
        assert "不存在" in to_chinese_error("Summary not found")
        assert "不存在" in to_chinese_error("Artifact not found")
        assert "不存在" in to_chinese_error("Snapshot not found")
        assert "不存在" in to_chinese_error("Asset not found")
        assert "不存在" in to_chinese_error("Enhancement not found")

    def test_auth_variants(self):
        assert "登录" in to_chinese_error("Not authenticated")
        assert "凭据" in to_chinese_error("Authentication credentials were not provided")
        assert "过期" in to_chinese_error("Invalid or expired token")

    def test_permission(self):
        assert "权限" in to_chinese_error("Permission denied")
        assert "禁止" in to_chinese_error("Forbidden")

    def test_validation(self):
        assert "必填" in to_chinese_error("novel_id is required")
        assert "不能为空" in to_chinese_error("text cannot be empty")
        assert "有效字段" in to_chinese_error("No valid fields to update")

    def test_database(self):
        assert "锁定" in to_chinese_error("database is locked")
        assert "不存在" in to_chinese_error("Database not found")

    def test_network(self):
        assert "连接" in to_chinese_error("Connection refused")
        assert "超时" in to_chinese_error("Request timeout")

    def test_model(self):
        assert "模型" in to_chinese_error("model not found")
        assert "未配置" in to_chinese_error("No LLM provider configured")

    def test_guard_names(self):
        # 静态英文已改中文，但翻译器仍需兜底覆盖
        assert "守卫" in to_chinese_error("guard_names must contain exactly one guard name") or "必须恰好包含" in to_chinese_error("guard_names must contain exactly one guard name")


class TestPatternFallback:
    """动态拼接错误的正则兜底。"""

    def test_trailing_not_found(self):
        assert to_chinese_error("Story 42 not found") == "Story 42不存在"

    def test_suggestion_not_found(self):
        assert to_chinese_error("Suggestion abc-123 not found") == "建议abc-123不存在"

    def test_intervention_not_found(self):
        assert to_chinese_error("Intervention 42 not found") == "干预记录42不存在"

    def test_failed_to(self):
        assert to_chinese_error("Failed to load model") == "load model失败"

    def test_unable_to(self):
        assert "无法" in to_chinese_error("Unable to connect to database")

    def test_invalid_prefix(self):
        assert to_chinese_error("Invalid decision: x") == "decision: x无效"

    def test_unsupported_prefix(self):
        assert "不支持" in to_chinese_error("Unsupported export format: epub")

    def test_exceeded_limit(self):
        assert "超过" in to_chinese_error("Exceeded token limit")


class TestFinalFallback:
    """完全未知英文必须保留原文并加中文说明。"""

    def test_unknown_english_kept_with_prefix(self):
        result = to_chinese_error("Something entirely unknown here")
        assert "操作失败" in result
        assert "Something entirely unknown here" in result

    def test_mixed_with_chinese_returns_as_is(self):
        result = to_chinese_error("数据库 connection failed")
        # 已含中文 → 原样返回
        assert result == "数据库 connection failed"
