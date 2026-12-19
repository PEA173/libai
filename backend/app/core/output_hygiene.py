# -*- coding: utf-8 -*-
"""output_hygiene.py — 模型输出中「内部载体信息」的工程层清洗（兜底）。

为什么需要：deconstruct 提示词已明令「交付正文严禁出现文件名/附件名/路径/工具名/扩展名」，
但 2026-12-16 的 v3.2 实测里模型仍会在表格单元格（文本依据列）里带出附件文件名
（如 ``holdout_cross_books.txt``）。提示词禁令只能降低概率，服务端在正文下发与
归档前再做一次确定性清洗，把「文件名形状的载体标识 / 磁盘路径 / 工具名 / 内部 ID 前缀」
摘掉，保证用户可见输出与归档记录 0 泄露。

边界（刻意保守）：
- 只摘 ASCII 形状的文件名（``xxx.txt`` / ``report_v2.md``）、带引号/书名号包裹的
  中文文件名、磁盘路径、``holdout_`` / ``fses_`` 等内部前缀、``attachment_id=...``、
  ``read_fusion_source_chapter(...)`` / ``search_fusion_source`` 这类内部工具名；
- 不动普通中文正文，不删「文件」「附件」这类正常词（只在它们构成空标签时清理）；
- 保护 HTTP(S) 链接：链接里的 ``.html`` / ``.json`` 等后缀不算载体泄露，不被误删；
- 流式场景用 ``StreamHygieneFilter``：对可能没写完的 ASCII 尾巴（含 URL）先滞留，
  下一片到了再判定，防止文件名被 chunk 边界切成两半而漏网；
- ``scrub_internal_handles_obj`` 递归清洗 JSON 结构中的字符串值（拆书/融合解析结果）。
"""
import re
from typing import Any, List, Optional, Tuple

# 会被当成源材料/导出物的扩展名（刻意不含 .py/.ts 等代码后缀，避免误伤技术对话）
_EXTS = r"(?:txt|text|md|markdown|json|jsonl|docx?|pdf|epub|mobi|azw3|xlsx?|csv|tsv|log|html?)"

# HTTP(S) 链接：先占位保护，最后原样恢复
_URL_RE = re.compile(
    r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+",
    re.IGNORECASE,
)
_PROTECT_OPEN = "\ue000"
_PROTECT_CLOSE = "\ue001"
_PROTECT_RE = re.compile(r"\ue000(\d+)\ue001")

# 1) ASCII 形状文件名：允许相对路径斜杠，多段点（a.b.txt）
_ASCII_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:[A-Za-z]:[\\/]|\.{0,2}[\\/])?"
    r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,80}\."
    + _EXTS +
    r"(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# 2) 被引号/书名号包住的中文文件名（只删除带引号的片段，避免吞掉整句）
_QUOTED_CN_FILENAME_RE = re.compile(
    r"[《「『“\"'`][^《》「」『』“”\"'`\n]{1,60}\." + _EXTS + r"[》」』”\"'`]",
    re.IGNORECASE,
)
# 2b) 书名号包住的书名 + 外部扩展名（如 《我的书》.txt）
_QUOTED_CN_NAME_EXT_RE = re.compile(
    r"[《「『“\"'`][^《》「」『』“”\"'`\n]{1,60}[》」』”\"'`]\s*\." + _EXTS + r"(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# 3) 磁盘路径 / 常见系统根路径（保留句中的点，尾部标点由回调剥掉）
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|~[\\/]|/(?:Users|home|tmp|var|mnt|data|root)/)"
    r"[^\s，。；、,;:：()（）\[\]【】《》\"'`<>]+"
)

# 4) 内部工具名（含整段调用括号），如 read_fusion_source_chapter(session_id=...)
_TOOL_CALL_RE = re.compile(
    r"(?:(?:read_fusion|search_fusion)_[A-Za-z0-9_]+|lzh_tools_(?:search|call)|skill_(?:load|lookup))"
    r"\s*\([^()\n]{0,500}\)",
    re.IGNORECASE,
)
_TOOL_NAME_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:(?:read_fusion|search_fusion)_[A-Za-z0-9_]+"
    r"|lzh_tools_(?:search|call)|skill_(?:load|lookup))(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# 4b) 工具协议词（模型把调用参数抄进正文）：has_more=false / next_chapter=5 / start_char=0
_PROTOCOL_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:has_more\s*=\s*(?:true|false)"
    r"|next_chapter\s*=\s*\d+|next_end_chapter\s*=\s*\d+"
    r"|next_start_char\s*=\s*\d+|start_char\s*=\s*\d+)",
    re.IGNORECASE,
)

# 5) 内部前缀标识（holdout_/upload_/fses_ 等，至少 2 个尾字符；前方允许紧贴中文）
_INTERNAL_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:holdout|upload|fusion|source_books?|sourcebook|attachment|attach|fses|att)_[A-Za-z0-9_\-]{2,}(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# 6) attachment_id=xxx / file_id: xxx 这类键值
_INTERNAL_KV_RE = re.compile(
    r"(?:attachment_id|attachmentId|att_id|file_id|session_attachment_id)\s*[=:：]\s*`?[A-Za-z0-9_\-]{4,}`?",
    re.IGNORECASE,
)

# 7) 删除后留下的空壳括号 / 空标签
_EMPTY_BRACKET_RE = re.compile(
    r"[（(【\[]\s*(?:(?:见|参见|依据|来自|出处|附件名?|文件名?|文件|附件|路径|来源|[，,、;；:：\-—])[ \t]*){0,4}[）)】\]]"
)
_DANGLING_LABEL_RE = re.compile(r"(?:附件名?|文件名?|路径|来源)\s*[:：]\s*(?=[）)】，。；、\s]|$)")
# 工具名被摘掉后残留的空行内代码：`` / ` ` / `  `（成对反引号才算，不碰代码块 ```）
_EMPTY_CODE_SPAN_RE = re.compile(r"(?<!`)``(?!`)|(?<!`)`[ \t]+`(?!`)")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([，。；、：）)】》])")
# 摘掉工具名后中文之间留下的悬空空格（「先用  逐本通读」→「先用逐本通读」）
_SPACE_BETWEEN_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def scrub_internal_handles(text: str) -> Tuple[str, int]:
    """清洗一段正文里的内部载体标识，返回 (清洗后文本, 命中次数)。"""
    if not text:
        return text, 0
    hits = 0

    # 先保护 URL（链接里的 .html/.json 等不是载体泄露，也不能被摘坏）
    protected: List[str] = []

    def _protect_url(m: re.Match) -> str:
        protected.append(m.group(0))
        return f"{_PROTECT_OPEN}{len(protected) - 1}{_PROTECT_CLOSE}"

    out = _URL_RE.sub(_protect_url, text)

    def _sub(pattern: re.Pattern, s: str) -> str:
        nonlocal hits
        new, n = pattern.subn("", s)
        hits += n
        return new

    # 工具整段调用要先于路径/文件名处理（否则括号里只被挖空，留半截调用签名）
    out = _sub(_TOOL_CALL_RE, out)
    # 路径要先于文件名处理（否则 D:\\data\\a.txt 只去掉 a.txt 留下路径）
    out = _sub(_PATH_RE, out)
    out = _sub(_ASCII_FILENAME_RE, out)
    out = _sub(_QUOTED_CN_NAME_EXT_RE, out)
    out = _sub(_QUOTED_CN_FILENAME_RE, out)
    out = _sub(_INTERNAL_KV_RE, out)
    out = _sub(_INTERNAL_PREFIX_RE, out)
    out = _sub(_TOOL_NAME_RE, out)
    out = _sub(_PROTOCOL_TOKEN_RE, out)
    # 工具名被摘掉后常留下空反引号（`` ）：无论是否命中其它规则都收干净
    out, _empty_n = _EMPTY_CODE_SPAN_RE.subn(" ", out)
    if _empty_n:
        hits += _empty_n
    if hits:
        # 清理摘掉后残留的空括号、孤立标签与多余空格/空行
        prev = None
        while prev != out:
            prev = out
            out = _EMPTY_BRACKET_RE.sub("", out)
            out = _DANGLING_LABEL_RE.sub("", out)
        out = _MULTI_SPACE_RE.sub(" ", out)
        out = _SPACE_BETWEEN_CJK_RE.sub("", out)
        out = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", out)
        out = _MULTI_NEWLINE_RE.sub("\n\n", out)

    if protected:
        out = _PROTECT_RE.sub(lambda m: protected[int(m.group(1))], out)
    # 无论有没有摘除内部标识，都把「空格 + 中文标点」收紧一次：
    # 摘掉工具名/协议词后常留下「逐本 ，每本」这种悬空空格，正文读起来像断字。
    out = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", out)
    return out, hits


def scrub_internal_handles_obj(obj: Any) -> Tuple[Any, int]:
    """递归清洗 JSON 结构中的字符串值（不改 dict 键，避免破坏下游 schema 字段名）。"""
    if isinstance(obj, str):
        return scrub_internal_handles(obj)
    if isinstance(obj, list):
        total = 0
        out: list = []
        for item in obj:
            cleaned, n = scrub_internal_handles_obj(item)
            total += n
            out.append(cleaned)
        return out, total
    if isinstance(obj, tuple):
        total = 0
        out_t: list = []
        for item in obj:
            cleaned, n = scrub_internal_handles_obj(item)
            total += n
            out_t.append(cleaned)
        return tuple(out_t), total
    if isinstance(obj, dict):
        total = 0
        out_d: dict = {}
        for key, value in obj.items():
            cleaned, n = scrub_internal_handles_obj(value)
            total += n
            out_d[key] = cleaned
        return out_d, total
    return obj, 0


# 流式尾巴：可组成文件名/路径/URL/行内反引号的 ASCII 字符（含冒号以保住 https://）
_TAIL_ASCII_RE = re.compile(r"[A-Za-z0-9_./\\:%?#=&+@~\-`]*$")
_TRAILING_WS_AFTER_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+$")
_CJK_HEAD_RE = re.compile(r"^[\u4e00-\u9fff]")
_TAIL_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]*$", re.IGNORECASE)
_MAX_TAIL_HOLD = 120
_MAX_URL_HOLD = 2000


class StreamHygieneFilter:
    """流式清洗器：滞留可能没写完的 ASCII 尾巴，chunk 到齐/结束时再洗。"""

    def __init__(self) -> None:
        self._pending = ""
        self._pending_ws = ""
        self.hits = 0
        self._ends_space = False

    def _release_ws(self, cleaned: str) -> str:
        """滞留的「中文后的空格」：下一段仍以中文开头就收紧，否则原样补回。"""
        if not self._pending_ws:
            return cleaned
        ws, self._pending_ws = self._pending_ws, ""
        if not cleaned:
            self._pending_ws = ws
            return cleaned
        stripped = cleaned.lstrip(" \t")
        if stripped and _CJK_HEAD_RE.match(stripped):
            return stripped
        return ws + cleaned

    def _join_dedupe(self, cleaned: str) -> str:
        if cleaned and self._ends_space and cleaned[0] in " \t":
            cleaned = cleaned.lstrip(" \t")
        if cleaned:
            self._ends_space = cleaned[-1] in " \t"
        return cleaned

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        buf = self._pending + chunk
        m = _TAIL_ASCII_RE.search(buf)
        cut = m.start() if m else len(buf)
        tail_len = len(buf) - cut
        if m is not None:
            url_m = _TAIL_URL_RE.search(buf)
            url_len = (len(buf) - url_m.start()) if url_m is not None else 0
            if tail_len <= _MAX_TAIL_HOLD:
                head, self._pending = buf[:cut], buf[cut:]
            elif url_m is not None and url_len <= _MAX_URL_HOLD:
                # URL 被切在 chunk 边界：整条 URL 滞留到下一片再判定（避免 .html 被误删）
                head, self._pending = buf[:url_m.start()], buf[url_m.start():]
            else:
                head, self._pending = buf, ""
        else:
            head, self._pending = buf, ""
        cleaned, n = scrub_internal_handles(head)
        self.hits += n
        cleaned = self._release_ws(cleaned)
        if cleaned:
            tw = _TRAILING_WS_AFTER_CJK_RE.search(cleaned)
            if tw:
                self._pending_ws += tw.group(0)
                cleaned = cleaned[:tw.start()]
        return self._join_dedupe(cleaned)

    def flush(self) -> str:
        if not self._pending:
            ws, self._pending_ws = self._pending_ws, ""
            return ws
        buf, self._pending = self._pending, ""
        cleaned, n = scrub_internal_handles(buf)
        self.hits += n
        cleaned = self._release_ws(cleaned)
        return self._join_dedupe(cleaned)
