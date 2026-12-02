"""PHASE 7-A: 统一 JSON 修复管线回归测试 (v4.1 #32 融合).

覆盖:
  - thinking 剥离 (闭合 + 未闭合)
  - markdown 代码块提取
  - 数组 unwrap
  - 截断补全 (必须先于语法修复)
  - 语法修复 (缺逗号/尾逗号/单引号/注释)
  - 字符串内空白保留 (v4.1 #32 修复)
  - 花括号提取
  - 失败返回 None
"""

import sys
from pathlib import Path

# 确保 backend 在 sys.path
BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.json_repair import (
    safe_parse_json,
    strip_thinking,
    regex_fix_json,
)


class TestStripThinking:
    def test_closed_thinking_block(self):
        raw = " 好的，我来分析。\n{\"a\": 1}"
        assert strip_thinking(raw) == " 好的，我来分析。\n{\"a\": 1}"

    def test_unclosed_thinking_block(self):
        # thinking 标记: " thinking ..." 未闭合 (响应在  response 前截断)
        # AI-Reader 原行为: 未闭合块剥离到末尾 (视为截断响应)
        raw = " thinking 让我想想\n{\"a\": 1}"
        assert strip_thinking(raw) == ""

    def test_closed_thinking_block_preserves_after(self):
        # 闭合块: 剥离 thinking... response 之间的内容, 保留之后的内容
        raw = " thinking 让我想想 response {\"a\": 1}"
        assert strip_thinking(raw) == " {\"a\": 1}"


class TestSafeParseJson:
    def test_direct_parse(self):
        assert safe_parse_json('{"a": 1}') == {"a": 1}

    def test_markdown_fence(self):
        raw = "```json\n{\"name\": \"张三\"}\n```"
        assert safe_parse_json(raw) == {"name": "张三"}

    def test_array_unwrap(self):
        raw = '[{"name": "李四"}, {"name": "王五"}]'
        assert safe_parse_json(raw) == {"name": "李四"}

    def test_thinking_stripped(self):
        raw = " 让我分析一下\n{\"characters\": [{\"name\": \"赵六\"}]}"
        result = safe_parse_json(raw)
        assert result == {"characters": [{"name": "赵六"}]}

    def test_truncated_json_repaired(self):
        # 截断: 未闭合的花括号
        raw = '{"characters": [{"name": "孙七"}, {"name": "周八"}'
        result = safe_parse_json(raw)
        assert result is not None
        assert len(result["characters"]) == 2

    def test_trailing_comma_fixed(self):
        raw = '{"a": 1, "b": 2,}'
        assert safe_parse_json(raw) == {"a": 1, "b": 2}

    def test_single_quotes_fixed(self):
        raw = "{'a': 'hello'}"
        assert safe_parse_json(raw) == {"a": "hello"}

    def test_comment_removed(self):
        raw = '{"a": 1 // 注释\n, "b": 2}'
        assert safe_parse_json(raw) == {"a": 1, "b": 2}

    def test_missing_comma_fixed(self):
        # 字符串值之间缺逗号 (原 6 层正则能力范围)
        raw = '{"a": "1" "b": "2"}'
        assert safe_parse_json(raw) == {"a": "1", "b": "2"}

    def test_brace_extraction(self):
        raw = "前缀文本 {\"a\": 1} 后缀文本"
        assert safe_parse_json(raw) == {"a": 1}

    def test_failure_returns_none(self):
        assert safe_parse_json("完全不是 JSON") is None

    def test_empty_returns_none(self):
        assert safe_parse_json("") is None
        assert safe_parse_json(None) is None

    def test_whitespace_preserved_inside_strings(self):
        # v4.1 #32 关键修复: 字符串内空白不得被折叠
        raw = '{"title": "第一 章  相遇", "body": "他 说 话"}'
        assert safe_parse_json(raw) == {"title": "第一 章  相遇", "body": "他 说 话"}

    def test_whitespace_collapsed_outside_strings(self):
        # 字符串外空白折叠为单空格, 不影响解析
        raw = '{\n  "a": 1,\n  "b": 2\n}'
        assert safe_parse_json(raw) == {"a": 1, "b": 2}


class TestRegexFixJson:
    def test_whitespace_in_string_not_folded(self):
        # 直接验证 regex_fix_json 不破坏字符串内空白
        fixed = regex_fix_json('{"title": "第一 章  相遇"}')
        assert '"第一 章  相遇"' in fixed

    def test_escaped_quote_in_string(self):
        # 转义引号不应破坏字符串状态跟踪
        fixed = regex_fix_json('{"a": "他说\\"你好\\"", "b": 1}')
        assert fixed == '{"a": "他说\\"你好\\"", "b": 1}'
