"""
梨白 · 笔最好使 — 正式打包版后端启动入口（PyInstaller / Nuitka 独立运行）。
"""
import asyncio
import multiprocessing
import os
import sys


def main() -> None:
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

    import uvicorn
    from app.main import app

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
