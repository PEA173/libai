"""
梨白 · 笔最好使 — 正式打包版后端启动入口（PyInstaller / Nuitka 独立运行）。

启动期日志纪律（批次 S / P0-1 + P1-4）：
  app.main 在导入大量 api 模块之后才 setup_logging()，任何一个模块导入失败
  都会让日志零落盘。所以本入口在 import uvicorn / app.main 之前就先装好
  一份独立、只写文件的 bootstrap logger（startup.log），并挂上进程级与线程级
  未捕获异常钩子 + atexit 退出记录。它不挂 root、不 propagate，不干扰
  app_logging.setup_logging() 的 app.log / stdout 双落点。

  三类退出可区分：正常 = 有 EXIT 行；异常 = 有 UNCAUGHT 行 + EXIT(error)；
  强杀 = 只有 BOOT 行、没有 EXIT（taskkill /F 时 atexit 不执行）。
"""
import asyncio
import atexit
import logging
import multiprocessing
import os
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

_BOOT_LOGGER = logging.getLogger("libai.startup")
_BOOT_HANDLER = None
_EXIT_REASON = "normal"


def _bootstrap_log_dir() -> Path:
    """与 app_logging.log_dir() 同口径：LIZUI_DATA_DIR/logs，随软件目录走。"""
    data_dir = os.getenv("LIZUI_DATA_DIR")
    if not data_dir:
        if getattr(sys, "frozen", False):
            root = Path(sys.executable).parent.absolute()
        else:
            root = Path(__file__).parent.absolute()
        data_dir = str(root / "data")
    return Path(data_dir) / "logs"


def _bootstrap_logging() -> None:
    """启动即写 startup.log；目录不可用时只退回 stderr，绝不让启动失败。"""
    global _BOOT_HANDLER
    try:
        target = _bootstrap_log_dir()
        target.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            str(target / "startup.log"),
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
            errors="replace",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
        )
        _BOOT_LOGGER.addHandler(handler)
        _BOOT_LOGGER.setLevel(logging.INFO)
        _BOOT_LOGGER.propagate = False
        _BOOT_HANDLER = handler
        _BOOT_LOGGER.info(
            "BOOT pid=%s frozen=%s data=%s",
            os.getpid(),
            getattr(sys, "frozen", False),
            target,
        )
    except Exception as exc:  # noqa: BLE001 - bootstrap 失败必须降级，不能反噬启动
        sys.stderr.write("[startup-log] 无法创建启动日志: %s\n" % exc)


def _install_crash_hooks() -> None:
    """进程级 + 线程级未捕获异常都写 startup.log，再交给默认钩子。"""

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        global _EXIT_REASON
        _EXIT_REASON = "error"
        _BOOT_LOGGER.critical(
            "UNCAUGHT_THREAD thread=%s\n%s",
            getattr(args.thread, "name", "<unknown>"),
            "".join(
                traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
            ),
        )

    def _excepthook(exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        global _EXIT_REASON
        _EXIT_REASON = "error"
        _BOOT_LOGGER.critical(
            "UNCAUGHT pid=%s\n%s",
            os.getpid(),
            "".join(traceback.format_exception(exc_type, exc, tb)),
        )
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception as exc2:  # noqa: BLE001 - 默认钩子失败不能盖掉原始异常记录
            sys.stderr.write("[startup-log] 默认异常钩子失败: %s\n" % exc2)

    threading.excepthook = _thread_hook
    sys.excepthook = _excepthook


def _record_exit() -> None:
    """atexit 尽力记录退出原因；强杀时不会触发，正是「强杀」的判据。"""
    try:
        _BOOT_LOGGER.info("EXIT pid=%s reason=%s", os.getpid(), _EXIT_REASON)
        if _BOOT_HANDLER is not None:
            _BOOT_HANDLER.flush()
    except Exception as exc:  # noqa: BLE001 - 退出阶段异常一律吞掉，不影响进程退出
        sys.stderr.write("[startup-log] 写退出记录失败: %s\n" % exc)


def main() -> None:
    # 第一件事：在任何第三方 import 之前就把日志兜底装好
    _bootstrap_logging()
    _install_crash_hooks()
    atexit.register(_record_exit)

    multiprocessing.freeze_support()
    if sys.platform == "win32":
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        except Exception:
            pass

    os.environ.setdefault("LIZUI_PACKAGED", "1")
    os.environ.setdefault("LZH_WEB_STATIC", "on")

    port = int(os.environ.get("LIZUI_PORT") or os.environ.get("PORT") or "18765")
    host = os.environ.get("LIZUI_HOST") or "127.0.0.1"
    os.environ["API_PORT"] = str(port)
    # 内部网关回调（dsh_bridge 等）始终走本机回环，即使开启局域网共享（LIZUI_HOST=0.0.0.0）也不改变
    os.environ["API_HOST"] = "127.0.0.1" if host in ("0.0.0.0", "::", "") else str(host)

    _BOOT_LOGGER.info("START pid=%s port=%s host=%s", os.getpid(), port, host)

    # 热更新 overlay：必须在 import app.* 之前装，后端代码补丁才生效
    try:
        from hotpatch_boot import install_hotpatch_overlay

        _patch_ver = install_hotpatch_overlay()
        if _patch_ver:
            _BOOT_LOGGER.info("HOTPATCH_OVERLAY patch=%s", _patch_ver)
    except Exception as _hp_exc:  # noqa: BLE001 - overlay 失败退回整包代码
        _BOOT_LOGGER.warning("HOTPATCH_OVERLAY_FAILED %s", _hp_exc)

    import uvicorn
    from app.main import app

    _BOOT_LOGGER.info("APP_READY pid=%s", os.getpid())
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
