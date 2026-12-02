# -*- coding: utf-8 -*-
"""
后端看门狗 v2：Windows 下 uvicorn 的 socket accept 循环偶发死亡
（netstat 仍显示 LISTENING 但连接被拒，2026-10-01 当天复现 4 次）。
本进程每 20s 健康检查一次，失败则杀掉旧进程重启 uvicorn，30s 内自愈。

v2 新增（2026-10-01 进程爆炸事故）：
- 停止时**杀整棵进程树**（taskkill /F /T）：uvicorn 会「静默跟随启动」Celery
  worker 子进程，terminate 只杀主进程会让 Celery 变孤儿——历史累积到 14 个。
- **启动时清理孤儿**：按命令行匹配杀掉所有残留的 uvicorn(8000)/Celery worker/
  其他看门狗，保证「1 看门狗 → 1 uvicorn → 1 celery」单实例水位。
- 探测绕过代理（本进程可能继承 shell 注入的 http_proxy）。

启动（后台）：
  venv_win/Scripts/python.exe watchdog.py
退出：Ctrl+C（会同时终止它拉起的 uvicorn 子进程树）。
"""
import os
import subprocess
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(BASE, "venv_win", "Scripts", "python.exe")
# timeout-keep-alive 5：缩短 keep-alive 半开连接的存活，缓解 accept 假死
CMD = [
    PY, "-m", "uvicorn", "app.main:app",
    "--host", "127.0.0.1", "--port", "8000",
    "--timeout-keep-alive", "5",
]
CHECK_URL = "http://127.0.0.1:8000/api/novel/list"
INTERVAL = 20

# 孤儿判定：命令行包含这些片段的 python 进程都是本后端体系的一员，
# 看门狗启动时会清场（自己拉起的除外——拉起后有 PID 记录）。
ORPHAN_PATTERNS = [
    "uvicorn app.main:app",
    "celery -A app.core.celery_app",
    "watchdog.py",
]

# 探测必须绕过代理：本进程可能继承 shell 注入的 http_proxy（127.0.0.1:54843），
# 走代理探测本地端口会得到 502 假阴性。
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def alive() -> bool:
    try:
        with _opener.open(CHECK_URL, timeout=6) as resp:
            if resp.status != 200:
                return False
    except Exception:
        return False
    # 预热第二个数据库（incubation.db）：冷启动后首请求要建连接/初始化，
    # 实测 5.7s——前端编辑器打开时会被它占住连接排队（2026-10-02 实测）
    try:
        with _opener.open('http://127.0.0.1:8000/api/incubate/sync/version', timeout=10):
            pass
    except Exception:
        pass
    return True


def _run(cmd, timeout=15):
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def kill_tree(pid: int) -> None:
    """Windows 杀整棵进程树（terminate 只杀主进程，Celery 子进程会变孤儿）。"""
    _run(["taskkill", "/F", "/T", "/PID", str(pid)])


def list_python_pids():
    """返回 [(pid, cmdline)]。主通道 PowerShell（wmic 已被新版 Windows 移除，
    FileNotFoundError 直接崩——2026-10-02 实测）；tasklist 兜底（仅 PID）。"""
    out = []
    try:
        r = _run([
            "powershell", "-NoProfile", "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }",
        ])
        if r.returncode == 0 and r.stdout:
            for line in r.stdout.decode("gbk", errors="ignore").splitlines():
                line = line.strip()
                if "|" not in line:
                    continue
                pid, _, cl = line.partition("|")
                pid = pid.strip()
                if pid.isdigit():
                    out.append((int(pid), cl.strip() or ""))
    except Exception:
        pass
    if out:
        return out
    try:
        r = _run(["tasklist", "/FI", "IMAGENAME eq python.exe", "/FO", "CSV", "/NH"])
        if r.returncode == 0 and r.stdout:
            for line in r.stdout.decode("gbk", errors="ignore").splitlines():
                if "python.exe" not in line.lower():
                    continue
                parts = [p.strip('"') for p in line.split('","')]
                if len(parts) >= 2 and parts[1].isdigit():
                    out.append((int(parts[1]), ""))
    except Exception:
        pass
    return out


def cleanup_orphans(keep_pids) -> int:
    """杀掉所有匹配 ORPHAN_PATTERNS 的残留 python 进程（keep_pids 除外）。
    返回清理数量。"""
    killed = 0
    for pid, cmdline in list_python_pids():
        if pid in keep_pids or not cmdline:
            continue
        if any(pat in cmdline for pat in ORPHAN_PATTERNS):
            print(f"[watchdog] killing orphan {pid}: {cmdline[:80]}", flush=True)
            kill_tree(pid)
            killed += 1
    return killed


def start_backend() -> subprocess.Popen:
    return subprocess.Popen(CMD, cwd=BASE)


def stop_backend(proc: subprocess.Popen) -> None:
    """两段式停止：先 SIGTERM 让 uvicorn 优雅关闭（SQLite 正常收尾、-wal/-shm
    清理——强杀会让僵尸 Celery 持有 WAL 映射，新连接只读回退 = save_failed，
    2026-10-02 事故实锤），8s 后仍存活才强杀整棵树并清场孤儿。"""
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        except Exception:
            pass
        if proc.poll() is None:
            kill_tree(proc.pid)
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        cleanup_orphans({proc.pid, os.getpid()})


def main() -> None:
    me = os.getpid()
    print(f"[watchdog] v2 starting (pid={me})...", flush=True)
    # 启动清场：上一任看门狗/孤儿 uvicorn/Celery 全部击杀，保证单实例
    pids = list_python_pids()
    others = [pid for pid, _ in pids if pid != me]
    n = cleanup_orphans(set(others) | {me})
    print(f"[watchdog] orphan cleanup done, killed {n}", flush=True)
    if others:
        time.sleep(2)  # 给端口释放留时间

    print("[watchdog] starting backend...", flush=True)
    proc = start_backend()
    # 给冷启动留启动窗口（模型加载等），前 3 次检查宽限
    grace = 3
    while True:
        time.sleep(INTERVAL)
        if alive():
            grace = max(grace - 1, 0) if grace else 0
            # 定期巡检：防其他来源又拉起重复实例（如 start-all.ps1 手滑）
            if int(time.time()) % (INTERVAL * 15) < INTERVAL:
                if cleanup_orphans({proc.pid, me}) > 0:
                    print("[watchdog] removed duplicate instances", flush=True)
            continue
        if grace > 0:
            print("[watchdog] still warming up, grace remaining:", grace, flush=True)
            grace -= 1
            continue
        print("[watchdog] backend unhealthy, restarting...", flush=True)
        stop_backend(proc)
        time.sleep(2)
        proc = start_backend()
        grace = 2


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("[watchdog] exiting", flush=True)
        sys.exit(0)
