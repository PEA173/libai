"""标准流编码硬化（T-472）。

崩溃链（本机实测，见 docs/T-472-日志编码健壮性.md）：
PowerShell/cmd 把 uvicorn 的 stdout 重定向到文件、未设 PYTHONUTF8 时，
sys.stdout 的编码取自 ANSI 代码页（chcp 936 → gbk）、errors 为 strict 或 surrogateescape。
任何一条含 emoji 的日志（如 "✅ 常驻内核已就绪"）在两处会炸：
  · logging.StreamHandler.emit 里 —— 整行日志被丢弃，日志里刷满 "--- Logging error ---" 的
    UnicodeEncodeError traceback（用户以为后端挂了，其实日志内容根本没落盘）；
  · 裸 print / sys.stdout.write 里 —— UnicodeEncodeError 直接抛给调用方，线程/进程随之倒下。
根因是"输出流编码取决于环境"，所以修在**流**上，而不是逐条日志去删 emoji。

本模块只做三件事，且必须在**任何日志之前**调用（app/main.py 首屏、setup_logging 入口）：
1. 可 reconfigure 的流 → reconfigure(encoding="utf-8", errors="replace")。
   就地生效是关键：uvicorn 在 import app 之前就把 sys.stderr 抓进了自己的 handler，
   换对象救不了它，就地改编码才救得了。
2. 不可 reconfigure 的纯字节流 → codecs.getwriter("utf-8") 兜底。
3. 两者都不成的文本流 → SanitizedStream 代理：先按该流自己的编码 errors="replace"
   压成它一定能写出的字符串，再交给它写 —— 它的 strict 编码器永远见不到不可编码字符。

只做编码健壮性：不改日志内容、不压缩输出体积、不加依赖。
"""
from __future__ import annotations

import codecs
import io
import logging
import sys
from typing import Any, Dict, Iterable, Optional

TARGET_ENCODING = "utf-8"
# 宁可出现 "?"，也绝不允许 UnicodeEncodeError 冒到调用方。
SAFE_ERRORS = "replace"
_HARDENED_MARK = "_lzh_stream_hardened"


class SanitizedStream(io.TextIOBase):
    """文本流代理：写之前先按底层流自己的编码做 replace 压缩，保证底层编码器不抛。

    用在"既不能 reconfigure、又不是纯字节流"的流上（第三方捕获器、自定义包装器）。
    """

    def __init__(self, raw: Any, name: str = "stream") -> None:
        self._raw = raw
        self._name = name
        setattr(self, _HARDENED_MARK, True)

    @property
    def encoding(self) -> str:
        return TARGET_ENCODING

    @property
    def errors(self) -> str:
        return SAFE_ERRORS

    @property
    def name(self) -> Any:
        return getattr(self._raw, "name", self._name)

    @property
    def buffer(self) -> Any:
        return getattr(self._raw, "buffer", None)

    def _sanitize(self, text: str) -> str:
        raw_encoding = getattr(self._raw, "encoding", None) or TARGET_ENCODING
        try:
            return text.encode(raw_encoding, SAFE_ERRORS).decode(raw_encoding, SAFE_ERRORS)
        except (LookupError, UnicodeError):
            return text.encode(TARGET_ENCODING, SAFE_ERRORS).decode(TARGET_ENCODING, SAFE_ERRORS)

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            text = str(text)
        try:
            return self._raw.write(self._sanitize(text))
        except (UnicodeError, OSError, ValueError):
            return len(text)  # 底层流已关/写不进去：日志丢失可以接受，抛异常不可以

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        try:
            self._raw.flush()
        except (OSError, ValueError):
            return  # 流已关闭：flush 失败不影响后续日志尝试

    def isatty(self) -> bool:
        try:
            return bool(self._raw.isatty())
        except (AttributeError, OSError, ValueError):
            return False

    def fileno(self) -> int:
        return self._raw.fileno()

    def writable(self) -> bool:
        return True


def _is_hardened(stream: Any) -> bool:
    return bool(getattr(stream, _HARDENED_MARK, False))


def _mark(stream: Any) -> Any:
    try:
        setattr(stream, _HARDENED_MARK, True)
    except (AttributeError, TypeError):
        return stream
    return stream


def _reconfigure_in_place(stream: Any) -> bool:
    """就地改编码；成功返回 True（含"改完复核"）。"""
    reconfigure = getattr(stream, "reconfigure", None)
    if not callable(reconfigure):
        return False
    try:
        reconfigure(encoding=TARGET_ENCODING, errors=SAFE_ERRORS)
    except (AttributeError, TypeError, ValueError, OSError, io.UnsupportedOperation):
        return False
    encoding = str(getattr(stream, "encoding", "") or "").lower().replace("-", "").replace("_", "")
    return encoding == "utf8" and getattr(stream, "errors", None) == SAFE_ERRORS


def _is_binary(stream: Any) -> bool:
    if isinstance(stream, (io.RawIOBase, io.BufferedIOBase)):
        return True
    return getattr(stream, "encoding", None) is None and not hasattr(stream, "buffer")


def harden_stream(stream: Any, name: str = "stream") -> Any:
    """把一个输出流钉成"永不因编码抛异常"的形态；已硬化过的原样返回。"""
    if stream is None or _is_hardened(stream) or not hasattr(stream, "write"):
        return stream
    if _reconfigure_in_place(stream):
        return _mark(stream)
    if _is_binary(stream):
        try:
            return _mark(codecs.getwriter(TARGET_ENCODING)(stream))
        except (LookupError, TypeError, ValueError):
            return _mark(SanitizedStream(stream, name))
    return _mark(SanitizedStream(stream, name))


def _iter_handlers() -> Iterable[logging.Handler]:
    yield from logging.getLogger().handlers
    for logger in list(logging.Logger.manager.loggerDict.values()):
        if isinstance(logger, logging.Logger):
            yield from logger.handlers


def _rebind_logging_streams(original: Any, hardened: Any) -> None:
    """换了流对象时，把已被 logging/uvicorn 抓走的旧引用改到新流上。"""
    try:
        handlers = list(_iter_handlers())
    except (RuntimeError, AttributeError):
        return
    for handler in handlers:
        try:
            if getattr(handler, "stream", None) is original:
                handler.stream = hardened
        except (AttributeError, RuntimeError):
            continue


def harden_standard_streams() -> Dict[str, Any]:
    """把 sys.stdout / sys.stderr 钉成 UTF-8 + replace；返回每个流实际走的路径。

    返回值形如 {"stdout": "reconfigured"|"wrapped"|"missing", "stderr": ...}，
    测试与诊断页据此判断，不靠猜。
    """
    state: Dict[str, Any] = {}
    for name in ("stdout", "stderr"):
        original: Optional[Any] = getattr(sys, name, None)
        if original is None:
            state[name] = "missing"
            continue
        hardened = harden_stream(original, name)
        if hardened is not original:
            setattr(sys, name, hardened)
            _rebind_logging_streams(original, hardened)
            state[name] = "wrapped"
        else:
            state[name] = "reconfigured"
    return state
