"""应用日志落盘（T-351）。

为什么要有这个模块：在此之前全库只有 logging.basicConfig 一条配置，
**没有任何 FileHandler** —— 日志只写 stdout，用户重启终端/关窗口就全没了，
出问题无据可查。

落点纪律（D-25 数据就地）：日志随软件目录走 → DATA_DIR/logs/app.log，
不写用户目录、不写临时目录。DATA_DIR 在**调用时**从 app.core.paths 取，
所以 LIZUI_DATA_DIR 改道与 monkeypatch.setattr(paths, "DATA_DIR", ...) 都生效。

两份落点：RotatingFileHandler（单文件 10MB、保留 5 份、UTF-8）+ stdout（开发可见）。
日志目录不可写时**降级为仅 stdout 并在日志里说明**，绝不让启动失败。

写盘前统一脱敏：API key / cookie / Authorization 头一律不进日志文件。
"""
from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional

from app.core import paths
from app.core.stream_encoding import harden_standard_streams, harden_stream

LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "app.log"
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# 脱敏顺序：先整行头（会把行尾 token 一起吃掉），再零散的 bearer / sk- 串，最后 key=value。
_REDACTION_RULES = (
    (re.compile(r"(?i)\b(authorization)\s*[:=]\s*[^\r\n]*"), r"\1: ***"),
    (re.compile(r"(?i)\b(set-cookie|cookie)\s*[:=]\s*[^\r\n]*"), r"\1: ***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{4,}"), "Bearer ***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{4,}"), "sk-***"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|password|passwd)\b"
            r"(\s*[:=]\s*)([\"']?)[^\s\"',;&}]{3,}\3"
        ),
        r"\1\2***",
    ),
    (re.compile(r"(?i)([?&](?:key|api_key|access_token|token)=)[^&\s]{3,}"), r"\1***"),
)


def redact(text: str) -> str:
    """把一段文本里的凭据替换成 ***（幂等；替换处不保留原文长度）。"""
    if not text:
        return text
    cleaned = text
    for pattern, replacement in _REDACTION_RULES:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class RedactingFilter(logging.Filter):
    """过滤器：只改消息正文，不动级别/模块/时间；挂在每个 handler 上（幂等）。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - logging 约定
        try:
            rendered = record.getMessage()
        except Exception:  # noqa: BLE001 - 格式化失败原样放行，脱敏不许反噬调用方
            return True
        cleaned = redact(rendered)
        if cleaned != rendered:
            record.msg = cleaned
            record.args = ()
        return True


def log_dir() -> Path:
    """日志目录（调用时取 DATA_DIR，禁止 from-import 常量）。"""
    return Path(paths.DATA_DIR) / LOG_DIR_NAME


def log_file_path() -> Path:
    """日志文件完整路径：<软件目录>/data/logs/app.log。"""
    return log_dir() / LOG_FILE_NAME


def _tag(handler: logging.Handler) -> logging.Handler:
    handler._lzh_app_log = True  # type: ignore[attr-defined]
    return handler


class _SafeRotatingFileHandler(RotatingFileHandler):
    """Windows 下防 WinError 32 独占锁崩溃的安全文件轮转 Handler。"""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except (PermissionError, OSError) as err:
            # Windows 下多进程/句柄未释放时抑制进程直接挂掉，降级为继续写入当前文件
            sys.stderr.write(f"[Logging] 文件轮转受限已安全降级: {err}\n")


def _make_file_handler(directory: Path, level: int) -> Optional[RotatingFileHandler]:
    """建文件 handler；目录不可写/文件打不开时返回 None（调用方降级，不抛）。"""
    handler: Optional[RotatingFileHandler] = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = _SafeRotatingFileHandler(
            str(directory / LOG_FILE_NAME),
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        if handler is not None:
            handler.close()
        return None
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    handler.addFilter(RedactingFilter())
    _tag(handler)
    return handler


class _StdoutHandler(logging.StreamHandler):
    """每次 emit 都取当前 sys.stdout，并确保它是"编码不会抛"的形态。

    pytest 的捕获流在收尾时会被关掉；把构造时的流钉死，解释器退出阶段
    （atexit 里还有日志）就会抛 "I/O operation on closed file"。

    T-472：流取自环境（重定向到 GBK 控制台/文件时编码是 cp936），
    所以每条记录都先过一遍 harden_stream —— 已硬化的流是原样返回，没有额外开销。
    最后一道兜底：即使格式化/写入仍抛 UnicodeEncodeError，也只把这条降级成
    ASCII（"?"），绝不把异常抛回调用方。
    """

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = harden_stream(sys.stdout, "stdout")
        try:
            super().emit(record)
        except UnicodeEncodeError:
            self._emit_ascii_fallback(record)

    def _emit_ascii_fallback(self, record: logging.LogRecord) -> None:
        try:
            safe = self.format(record).encode("ascii", "replace").decode("ascii")
            self.stream.write(safe + self.terminator)
            self.flush()
        except (UnicodeError, OSError, ValueError):
            return  # 连 ASCII 都写不进去（流已关）：这条日志丢弃，但调用方不受影响


def _make_stream_handler(level: int) -> logging.StreamHandler:
    handler = _StdoutHandler(stream=harden_stream(sys.stdout, "stdout"))
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    handler.addFilter(RedactingFilter())
    _tag(handler)
    return handler


def setup_logging(level: int = logging.INFO,
                  directory: Optional[Path] = None) -> Dict[str, Any]:
    """配置根日志：文件 + stdout 双落点，返回本次实际生效的落点。

    返回 {"file": <路径或 None>, "degraded": bool, "reason": str} —— 测试与诊断页据此
    判断"是写盘还是只剩 stdout"，不靠猜。

    幂等：本模块加的 handler 带 _lzh_app_log 标记，重复调用先摘掉旧的再装新的
    （Windows 上必须先 close，否则文件句柄占用会让 pytest 的 tmp_path 清理报错）。
    """
    # T-472：先把标准流钉成 UTF-8/replace，再谈 handler —— 否则任何一条含 emoji 的
    # 日志在 GBK 控制台/重定向下都会在 emit 里抛 UnicodeEncodeError。
    harden_standard_streams()

    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_lzh_app_log", False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 关不掉旧 handler 不影响装新的
                root.debug("[Logging] 旧日志 handler 关闭失败", exc_info=True)

    target_dir = Path(directory) if directory is not None else log_dir()
    state: Dict[str, Any] = {"file": None, "degraded": False, "reason": ""}

    root.addHandler(_make_stream_handler(level))
    file_handler = _make_file_handler(target_dir, level)
    if file_handler is None:
        state["degraded"] = True
        state["reason"] = "日志目录不可写：%s" % target_dir
    else:
        root.addHandler(file_handler)
        state["file"] = str(target_dir / LOG_FILE_NAME)
    root.setLevel(level)

    if file_handler is not None:
        logging.getLogger(__name__).info("[Logging] 日志文件落点 %s（%dMB × %d 份）",
                                        state["file"], MAX_BYTES // (1024 * 1024), BACKUP_COUNT)
    else:
        logging.getLogger(__name__).warning(
            "[Logging] %s，已降级为仅控制台输出（功能照常运行）", state["reason"])
    return state
