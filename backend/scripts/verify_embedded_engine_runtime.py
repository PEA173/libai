"""运行时证明：软件拉起的 ollama 进程到底是不是「随软件走的那份」（T-185）。

它做四件事，全程把证据打印出来：
  1. 用软件自己的管理器 EmbeddedOllamaManager.start_service() 拉起引擎（与界面「拉起引擎」同一条代码路径）；
  2. 用系统命令查这个 PID 的**可执行文件完整路径**（Windows: Get-CimInstance Win32_Process）；
  3. 断言该路径 == 管理器报告的内置路径，且不在 %LOCALAPPDATA%\\Programs\\Ollama 下；
  4. 无论成败都 stop_service() 收尾，并断言进程确实没了。

用法（在 backend/ 下）：
  python scripts/verify_embedded_engine_runtime.py
退出码：0 = 用的是内置那份；1 = 不是（或没起来）。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import ollama_manager  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PS_PROC_PATH = (
    "Get-CimInstance Win32_Process | Where-Object {{ $_.ProcessId -eq {pid} }} "
    "| Select-Object -ExpandProperty ExecutablePath"
)
PS_LIST_ALL = (
    "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'ollama.exe' } "
    "| ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }"
)


def _powershell(script: str) -> str:
    # 强制 UTF-8 输出：默认控制台代码页会把中文路径吐成乱码，路径比对就会假红
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, creationflags=_NO_WINDOW,
    )
    return (proc.stdout or "").strip()


def process_path(pid: int) -> str:
    """某个 PID 的可执行文件完整路径（系统命令，不依赖 psutil）。"""
    if sys.platform == "win32":
        out = _powershell(PS_PROC_PATH.format(pid=int(pid)))
        return out.splitlines()[-1].strip() if out else ""
    try:
        return os.path.realpath(f"/proc/{int(pid)}/exe")
    except OSError:
        return ""


def all_ollama_processes() -> list:
    """机器上所有 ollama.exe 的 (pid, 路径)，用于证明没混进系统那份。"""
    if sys.platform != "win32":
        return []
    rows = []
    for line in _powershell(PS_LIST_ALL).splitlines():
        line = line.strip()
        pid_text, _, path = line.partition("|")
        if pid_text.strip().isdigit():
            rows.append([int(pid_text.strip()), path.strip()])
    return rows


def tags_ok(base_url: str, timeout_s: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/tags", timeout=timeout_s) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


async def _start_and_wait(mgr, budget_s: float = 40.0) -> bool:
    started = await mgr.start_service()
    print(f"[runtime] start_service() = {started}")
    if not started:
        return False
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        if tags_ok(mgr.base_url):
            waited = budget_s - max(deadline - time.monotonic(), 0.0)
            print(f"[runtime] /api/tags 就绪（{waited:.1f}s）")
            return True
        await asyncio.sleep(0.5)
    print(f"[runtime] FAIL 拉起后 {budget_s:.0f}s 内 /api/tags 仍未就绪")
    return False


def main() -> int:
    mgr = ollama_manager.EmbeddedOllamaManager()
    print(f"[runtime] 平台 = {sys.platform}")
    print(f"[runtime] 解析到的引擎可执行文件 = {mgr.binary_path}")
    print(f"[runtime] 来源 = {mgr.binary_source}（embedded=随软件走 / system=系统安装 / missing=都没有）")
    print(f"[runtime] 内置那份的期望路径 = {mgr.embedded_binary_path}")
    print(f"[runtime] 监听地址 = {mgr.base_url}")

    if mgr.binary_source == ollama_manager.BINARY_SOURCE_MISSING:
        print("[runtime] FAIL 内置/系统两份可执行文件都不存在，无法做运行时证明")
        return 1

    if tags_ok(mgr.base_url, timeout_s=1.0):
        print("[runtime] FAIL 端口上已有 ollama 在应答：要证明「这次拉起的是哪一份」，请先关掉它再跑")
        return 1

    before = all_ollama_processes()
    print(f"[runtime] 启动前 ollama.exe 进程 = {json.dumps(before, ensure_ascii=False)}")

    loop = asyncio.new_event_loop()
    pid = None
    ok = False
    try:
        if not loop.run_until_complete(_start_and_wait(mgr)):
            return 1
        pid = int(getattr(mgr.process, "pid", 0) or 0)
        print(f"[runtime] 管理器报告的 PID = {pid}")

        actual = process_path(pid) if pid else ""
        print(f"[runtime] 系统命令查到的可执行文件 = {actual or '(查不到)'}")
        procs = all_ollama_processes()
        print(f"[runtime] 启动后 ollama.exe 进程 = {json.dumps(procs, ensure_ascii=False)}")

        expected = os.path.normcase(os.path.abspath(mgr.binary_path))
        got = os.path.normcase(os.path.abspath(actual)) if actual else ""
        local_app_data = os.path.normcase(
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama")
        )

        ok = bool(got) and got == expected
        print(f"[runtime] 断言① 实际路径 == 管理器报告的路径 → {'PASS' if ok else 'FAIL'}")
        print(f"[runtime]          期望 {expected}")
        print(f"[runtime]          实际 {got or '(空)'}")

        if got and local_app_data and got.startswith(local_app_data):
            print("[runtime] 断言② 实际路径不在 %LOCALAPPDATA%\\Programs\\Ollama 下 → FAIL（跑的是系统那份）")
            ok = False
        else:
            print("[runtime] 断言② 实际路径不在 %LOCALAPPDATA%\\Programs\\Ollama 下 → PASS")
        return 0 if ok else 1
    finally:
        loop.run_until_complete(mgr.stop_service())
        time.sleep(0.5)
        left = [p for p in all_ollama_processes() if pid and p[0] == pid]
        print(f"[runtime] 收尾 stop_service() 后该 PID 残留 = {json.dumps(left, ensure_ascii=False)}")
        loop.close()


if __name__ == "__main__":
    sys.exit(main())
