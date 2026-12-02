"""云端聚合文本清洗管线。

竞品（炼字工坊/白梦）不是让客户端解 PUA，而是在云端聚合层就把 HTML、
实体、编码、PUA 字体字符统一清洗后再下发。梨最好食的云端源接入也应走这里：

  HTTP/API 原始响应
    → 去 script/style/HTML 标签 + html.unescape
    → Unicode NFKC（全角/兼容字符归一）
    → 去零宽字符/控制字符
    → PUA 映射（复用下载链路的 decode_pua_text，单表真源）
    → 段落/空白归一
    → 质量门（残留 PUA、乱码、过短）
"""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Any, Dict

_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAGS_RE = re.compile(r"</?(?:p|div|br|li|h[1-6]|tr|section|article)[^>]*>", re.I)
_SCRIPT_RE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.I | re.S)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_PUA_RE = re.compile(r"[\ue000-\uf8ff]")


def clean_cloud_text(raw: str) -> Dict[str, Any]:
    """清洗一段云端聚合文本；返回正文与可审计的清洗计数。"""
    source = raw or ""
    without_scripts = _SCRIPT_RE.sub("", source)
    with_breaks = _BLOCK_TAGS_RE.sub("\n", without_scripts)
    no_tags = _TAG_RE.sub("", with_breaks)
    text = html.unescape(no_tags)

    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # PUA 只走下载链路同一张表，避免云端/客户端两套映射漂移。
    pua_before = len(_PUA_RE.findall(text))
    try:
        from app.services.novel_downloader import decode_pua_text

        text = decode_pua_text(text)
    except Exception:
        # 清洗器不能因下载模块不可用而丢正文；残留 PUA 由质量门标出。
        pass
    pua_after = len(_PUA_RE.findall(text))

    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()

    flags = []
    if pua_after:
        flags.append(f"residual_pua:{pua_after}")
    if len(text) < 20:
        flags.append("too_short")
    if "\ufffd" in text:
        flags.append("replacement_char")

    return {
        "text": text,
        "original_chars": len(source),
        "cleaned_chars": len(text),
        "pua_before": pua_before,
        "pua_after": pua_after,
        "quality_flags": flags,
    }
