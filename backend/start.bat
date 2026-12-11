@echo off
REM 梨最好食小说创作软件 - V10.4 极简启动脚本
REM Redis 与 Celery Worker 由 FastAPI startup_event 自动静默拉起，无需手动开窗口
cd /d %~dp0
if exist "venv_win\Scripts\python.exe" (
    "venv_win\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
) else (
    python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
)
