"""统一 JSON 修复管线 (v4.1 缝合决策 #32 融合).

融合 AI-Reader-V2 的 thinking 剥离 + 截断补全 与 梨最好食 现有 6 层语法修复.

六阶段管线 (v4.1 顺序修正: 截断补全必须先于语法修复):
  1. thinking 剥离 (AI-R _strip_thinking)
  2. markdown 代码块提取
  3. 直接解析 + 数组 unwrap (fast path)
  4. 截断补全 (AI-R truncation repair)
  5. 语法修复 (梨 _regex_fix_json, 增加"非字符串上下文"空白折叠约束)
  6. 花括号提取

调用方负责 Schema 校验 (SER / SchemaValidator / FactValidator).

v4.1 关键修复:
  - 梨 _regex_fix_json 原空白折叠 (re.sub(r"\\s+", " ", body)) 会破坏字符串内空白,
    已增加"非字符串上下文"约束 (_collapse_ws_outside_strings)。
  - 梨缺失 thinking 剥离, 已吸收 AI-R _strip_thinking。
  - 截断补全必须先于语法修复, 否则语法修复会破坏截断边界。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════
# 阶段 1: thinking 剥离 (AI-Reader-V2 _strip_thinking)
# ═══════════════════════════════════════════════════════════════

def strip_thinking(text: str) -> str:
    """剥离  thinking... response 块, 包括未闭合的 (截断响应).

    来自 AI-Reader-V2 llm_client._strip_thinking。
    先剥离闭合块, 再剥离未闭合块 (响应在  response 前被截断)。
    """
    result = re.sub(r" thinking[\s\S]*? response", "", text)
    result = re.sub(r" thinking[\s\S]*$", "", result)
    return result


# ═══════════════════════════════════════════════════════════════
# 阶段 2: markdown 代码块提取
# ═══════════════════════════════════════════════════════════════

def _extract_markdown_fence(text: str) -> Optional[str]:
    """提取 markdown 代码块内容 (```json ... ```)。"""
    code_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if code_match:
        return code_match.group(1).strip()
    return None


# ═══════════════════════════════════════════════════════════════
# 阶段 3: 直接解析 + 数组 unwrap
# ═══════════════════════════════════════════════════════════════

def _try_parse(text: str) -> Optional[Dict[str, Any]]:
    """尝试直接解析, 若为数组则 unwrap 第一个 dict 元素。"""
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                return item
        return None
    if isinstance(result, dict):
        return result
    return None


# ═══════════════════════════════════════════════════════════════
# 阶段 4: 截断补全 (AI-Reader-V2 _extract_json 截断修复)
# ═══════════════════════════════════════════════════════════════

def _repair_truncated_json(text: str) -> Optional[Dict[str, Any]]:
    """渐进闭合括号修复 max_tokens 截断。

    来自 AI-Reader-V2 llm_client._extract_json 截断修复段。
    仅当文本以 { 或 [ 开头时尝试; 失败时逐步移除尾部不完整值。
    """
    if not (text.startswith("{") or text.startswith("[")):
        return None
    repair_text = text
    for _ in range(10):
        opens = repair_text.count("{") - repair_text.count("}")
        open_arr = repair_text.count("[") - repair_text.count("]")
        suffix = "]" * max(open_arr, 0) + "}" * max(opens, 0)
        if not suffix:
            break
        try:
            repaired = json.loads(repair_text + suffix)
            if isinstance(repaired, list):
                for item in repaired:
                    if isinstance(item, dict):
                        return item
                return None
            if isinstance(repaired, dict):
                return repaired
            return None
        except json.JSONDecodeError:
            repair_text = repair_text.rsplit(",", 1)[0] if "," in repair_text else repair_text[:-1]
            continue
    return None


# ═══════════════════════════════════════════════════════════════
# 阶段 5: 语法修复 (梨 _regex_fix_json + 非字符串上下文空白折叠)
# ═══════════════════════════════════════════════════════════════

def _collapse_ws_outside_strings(text: str) -> str:
    """折叠字符串外的空白为单空格, 保留字符串内的空白。

    v4.1 #32 修复: 原实现 re.sub(r"\\s+", " ", body) 会破坏字符串内空白
    (如 "第一 章" 被折叠为 "第一 章" 的空白丢失)。本函数逐字符跟踪
    字符串状态, 仅在字符串外折叠空白。
    """
    result: list[str] = []
    in_string = False
    escape = False
    for ch in text:
        if in_string:
            result.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
                result.append(ch)
            elif ch.isspace():
                if result and result[-1] != " ":
                    result.append(" ")
            else:
                result.append(ch)
    return "".join(result)


def regex_fix_json(text: str) -> str:
    """使用正则修复 LLM 常见的 JSON 语法错误 (仅结构性修复)。

    继承梨 _regex_fix_json 全部规则, 并修复空白折叠的字符串上下文问题:
      - 去除尾部逗号 (对象/数组最后一个元素后的逗号)
      - 将单引号替换为双引号
      - 去除注释
      - 修复对象间缺逗号 (}{ → }, {)
      - 修复字段间缺逗号 (跨行 & 单行场景)
      - 空白折叠仅作用于字符串外
    不做语义重建 (截断修复、自动补全闭合括号等)。
    """
    # 提取最外层花括号内容
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
        body = text[brace_start : brace_end + 1]
    else:
        body = text

    # 去除单行注释
    body = re.sub(r"//.*?\n", "\n", body)
    # 去除多行注释
    body = re.sub(r"/\*[\s\S]*?\*/", "", body)
    # 单引号 -> 双引号
    body = body.replace("'", '"')

    # 修复对象间缺逗号: } 后紧跟 { 时插入逗号
    body = re.sub(r"\}\s*\{", r"}, {", body)
    # 修复字段间缺逗号 (跨行场景): "value"\n"key" → "value",\n"key"
    body = re.sub(r'"\s*\n\s*"', r'",\n    "', body)

    # 去除对象内尾部逗号: ,} -> }
    body = re.sub(r",\s*}", "}", body)
    # 去除数组内尾部逗号: ,] -> ]
    body = re.sub(r",\s*]", "]", body)

    # v4.1 #32: 空白折叠仅作用于字符串外, 保留字符串内空白
    body = _collapse_ws_outside_strings(body)

    # 修复字段间缺逗号 (单行场景, 空白已折叠): "value" "key" → "value", "key"
    body = re.sub(r'"\s+"', r'", "', body)

    return body.strip()


# ═══════════════════════════════════════════════════════════════
# 阶段 6: 花括号提取
# ═══════════════════════════════════════════════════════════════

def _extract_braces(text: str) -> Optional[Dict[str, Any]]:
    """提取最外层 { } 对并解析。"""
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
        inner = text[brace_start : brace_end + 1]
        return _try_parse(inner)
    return None


# ═══════════════════════════════════════════════════════════════
# 统一入口
# ═══════════════════════════════════════════════════════════════

def safe_parse_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """统一 LLM JSON 解析入口 (v4.1 #32 六阶段管线)。

    顺序: thinking剥离 → markdown提取 → 直接解析 → 截断补全 → 语法修复 → 花括号提取。
    调用方负责 Schema 校验。失败返回 None (不抛异常)。
    """
    if not raw_text or not raw_text.strip():
        logger.warning("[json_repair] LLM 返回内容为空")
        return None

    text = raw_text.strip()

    # 阶段 1: thinking 剥离
    text = strip_thinking(text)
    if not text.strip():
        logger.warning("[json_repair] thinking 剥离后内容为空")
        return None

    # 阶段 2: markdown 代码块提取
    fence = _extract_markdown_fence(text)
    if fence:
        text = fence

    # 阶段 3: 直接解析 + 数组 unwrap
    result = _try_parse(text)
    if result is not None:
        return result

    # 阶段 4: 截断补全 (必须先于语法修复)
    result = _repair_truncated_json(text)
    if result is not None:
        logger.warning("[json_repair] 截断补全成功")
        return result

    # 阶段 5: 语法修复 + 重试
    fixed = regex_fix_json(text)
    result = _try_parse(fixed)
    if result is not None:
        return result

    # 阶段 6: 花括号提取
    result = _extract_braces(text)
    if result is not None:
        return result

    logger.error("[json_repair] JSON 解析全部兜底失败, 前 800 字符: %s", raw_text[:800])
    return None
