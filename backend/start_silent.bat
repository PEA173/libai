@echo off
REM 梨最好食小说创作软件 - V10.4 静默后台启动脚本
REM 被 VBS 桥接器通过 Windows 注册表开机自启调用
REM Redis 与 Celery Worker 由 FastAPI startup_event 自动静默拉起，无需在此手动启动

cd /d "%~dp0"

REM 启动 FastAPI 后端（静默模式，无窗口）
start "" /b pythonw -m uvicorn app.main:app --host 0.0.0.0 --port 8000
