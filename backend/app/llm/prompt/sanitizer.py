# backend/app/llm/prompt/sanitizer.py
"""Prompt 输入注入防护 - 清理控制字符、截断超长字段、转义花括号"""
import re
from typing import Any


class PromptSanitizer:
    """
    Prompt 输入注入防护
    
    处理流程:
    1. 移除控制字符 (\\x00-\\x1f, \\x7f)
    2. 截断超长字段 (默认 10000 字符)
    3. 转义花括号 (防止 Python f-string/format 注入)
    """
    
    # 控制字符正则：\\x00-\\x1f 和 \\x7f
    _CONTROL_CHARS_RE = re.compile(r'[\x00-\x1f\x7f]')
    
    # 默认最大字段长度
    DEFAULT_MAX_LENGTH = 10000

    @classmethod
    def sanitize_context(
        cls,
        context: dict[str, Any],
        max_length: int = DEFAULT_MAX_LENGTH
    ) -> dict[str, Any]:
        """
        清理上下文数据，防止 Prompt 注入
        
        Args:
            context: 原始上下文字典
            max_length: 字符串字段最大长度
            
        Returns:
            清理后的字典
        """
        cleaned = {}
        for key, value in context.items():
            if isinstance(value, str):
                # 1. 移除控制字符
                value = cls._remove_control_chars(value)
                # 2. 截断超长字段
                value = cls._truncate(value, max_length)
                # 3. 转义花括号
                value = cls._escape_braces(value)
            cleaned[key] = value
        return cleaned

    @classmethod
    def _remove_control_chars(cls, text: str) -> str:
        """
        移除控制字符
        
        移除 \\x00-\\x1f (C0 控制字符) 和 \\x7f (DEL)
        注意：保留 \\t (\\x09), \\n (\\x0a), \\r (\\x0d) 可能有意义，
        但根据设计文档，移除所有 \\x00-\\x1f 和 \\x7f
        """
        return cls._CONTROL_CHARS_RE.sub('', text)

    @classmethod
    def _truncate(cls, text: str, max_length: int) -> str:
        """
        截断超长字段
        """
        return text[:max_length]

    @classmethod
    def _escape_braces(cls, text: str) -> str:
        """
        转义花括号防止 Prompt 注入
        
        { -> {{ 
        } -> }}
        
        这是 Python str.format() 的转义方式，
        确保用户输入的花括号不会被误解析为格式化字段
        """
        return text.replace('{', '{{').replace('}', '}}')
