"""T-472：日志编码健壮性 —— 含 emoji 的日志在 GBK 输出流上不许把进程/日志通道写崩。

真实崩溃现场：uvicorn 的 stdout 被重定向到文件、未设 PYTHONUTF8、代码页 cp936 时，
sys.stdout 编码是 gbk，errors 是 strict/surrogateescape；一条 "✅ 常驻内核已就绪"
就让 logging.StreamHandler.emit 抛 UnicodeEncodeError（日志整行丢失 + 满屏 traceback），
裸 print 则直接把进程带崩。

修法在流上（app/core/stream_encoding.py），所以这里测的是**流**，不是某条日志。
"""
from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import app_logging, stream_encoding

EMOJI_LINE = "✅ 常驻内核已就绪（T-472）"
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _strict_gbk_stream() -> io.TextIOWrapper:
    """强制 GBK 的 stdout：strict 编码 —— 写 emoji 必抛 UnicodeEncodeError。"""
    return io.TextIOWrapper(io.BytesIO(), encoding="gbk", errors="strict", write_through=True)


def _make_logger(handler: logging.Handler, name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def test_forced_gbk_stdout_does_not_raise(monkeypatch):
    """核心回归：GBK strict 的 stdout 上写含 emoji 的日志 —— 不抛，且字节可解码。"""
    raw = _strict_gbk_stream()
    monkeypatch.setattr(sys, "stdout", raw)
    monkeypatch.setattr(sys, "stderr", _strict_gbk_stream())

    state = stream_encoding.harden_standard_streams()
    assert state["stdout"] in {"reconfigured", "wrapped"}
    assert sys.stdout.errors == "replace"

    handler = app_logging._make_stream_handler(logging.INFO)
    logger = _make_logger(handler, "t472.stream")
    logger.info(EMOJI_LINE)  # 不抛就是重点
    handler.flush()

    data = raw.buffer.getvalue()
    assert data, "日志一条字节都没写出去"
    text = data.decode("utf-8")  # 能被 UTF-8 解码 = 走了容错通道而不是崩
    assert "常驻内核已就绪" in text
    assert "\u2705" in text


def test_binary_stdout_falls_back_to_utf8_writer(monkeypatch):
    """被重定向成纯字节流（无 reconfigure / 无 encoding）时走 codecs writer 兜底。"""
    sink = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", io.BytesIO())

    state = stream_encoding.harden_standard_streams()
    assert state["stdout"] == "wrapped"

    handler = app_logging._make_stream_handler(logging.INFO)
    logger = _make_logger(handler, "t472.binary")
    logger.info(EMOJI_LINE)
    handler.flush()

    text = sink.getvalue().decode("utf-8")
    assert "常驻内核已就绪" in text


class _StrictGBKTextStream:
    """既不能 reconfigure、也不是纯字节流的文本流：写入即按 gbk strict 编码校验。"""

    encoding = "gbk"
    errors = "strict"

    def __init__(self) -> None:
        self.chunks: list[str] = []

    def write(self, text: str) -> int:
        text.encode("gbk", "strict")  # 不可编码立刻抛，模拟真·strict 底层
        self.chunks.append(text)
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    @property
    def written(self) -> str:
        return "".join(self.chunks)


def test_unreconfigurable_text_stream_degrades_to_question_marks():
    """最后一层兜底：压不下的字符变成 "?"，绝不把 UnicodeEncodeError 交出去。"""
    raw = _StrictGBKTextStream()
    hardened = stream_encoding.harden_stream(raw, "stdout")
    assert hardened is not raw
    assert hardened.errors == "replace"

    hardened.write(EMOJI_LINE + "\n")  # 不抛
    assert "✅" not in raw.written
    assert "?" in raw.written
    assert "常驻内核已就绪（T-472）" in raw.written


def test_harden_stream_is_idempotent(monkeypatch):
    """重复调用不套娃：第二次拿到的还是同一个对象。"""
    monkeypatch.setattr(sys, "stdout", _strict_gbk_stream())
    monkeypatch.setattr(sys, "stderr", _strict_gbk_stream())
    stream_encoding.harden_standard_streams()
    first = sys.stdout
    stream_encoding.harden_standard_streams()
    assert sys.stdout is first


_SUBPROCESS_PRELUDE = """
import sys

{hardening}
import logging

logging.basicConfig(level=logging.INFO, stream=sys.stdout)
print({emoji!r})
logging.getLogger("t472").info({emoji!r})
"""


def _run_in_gbk_stdio(hardening: str) -> subprocess.CompletedProcess:
    """起一个真子进程：PYTHONIOENCODING=gbk（stdout strict），不设 PYTHONUTF8。"""
    script = _SUBPROCESS_PRELUDE.format(hardening=hardening, emoji=EMOJI_LINE)
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONUTF8", "PYTHONIOENCODING"}}
    env["PYTHONIOENCODING"] = "gbk"
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
    )


def test_subprocess_gbk_stdio_without_hardening_crashes():
    """对照证据：不打补丁时同一个 print 直接把进程写死 —— 这是"后端挂了"的真实机制。"""
    result = _run_in_gbk_stdio("# 不打补丁")
    assert result.returncode != 0
    assert b"UnicodeEncodeError" in result.stderr


def test_subprocess_gbk_stdio_with_hardening_survives():
    """打了补丁：同样的 emoji 输出，进程正常退出，stdout 是 UTF-8 字节。"""
    result = _run_in_gbk_stdio(
        "from app.core.stream_encoding import harden_standard_streams\n"
        "harden_standard_streams()"
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in result.stderr
    text = result.stdout.decode("utf-8")  # 编码被钉成 UTF-8：字节可解
    assert text.count("\u2705") == 2
