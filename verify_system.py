#!/usr/bin/env python3
"""系统自检：语法 / 导入 / 类型 / 服务存活 / 文档自洽 / 数据备份新鲜度。只读，不写任何业务数据。

用法：
    python verify_system.py            # 全量（含前端 tsc，约 1-2 分钟）
    python verify_system.py --fast     # 跳过 tsc 与后端导入，秒级
    python verify_system.py --no-tsc   # 只跳过 tsc

退出码：0 = 无 ERROR（WARN 不影响）；1 = 有 ERROR。
"""
from __future__ import annotations

import ast
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "ui-frontend"

SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__", ".venv", "venv",
             ".pytest_cache", ".turbo", "coverage", ".trae-tmp"}

errors: list[str] = []
warnings: list[str] = []
passed: list[str] = []


def ok(msg: str) -> None:
    passed.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def fail(msg: str) -> None:
    errors.append(msg)


def walk_files(base: Path, suffixes: tuple[str, ...]):
    if not base.exists():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(suffixes):
                yield Path(dirpath) / fn


# ── 1. Python 语法 ────────────────────────────────────────────
def check_python_syntax() -> None:
    n = bad = 0
    for f in walk_files(BACKEND / "app", (".py",)):
        n += 1
        try:
            ast.parse(f.read_text(encoding="utf-8", errors="replace"), filename=str(f))
        except SyntaxError as e:
            bad += 1
            fail(f"语法错误 {f.relative_to(ROOT)}:{e.lineno}: {e.msg}")
    if bad == 0:
        ok(f"backend/app Python 语法：{n} 个文件全部可解析")


# ── 2. 后端可导入（抓循环导入 / 缺依赖）────────────────────────
def check_backend_imports() -> None:
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            [sys.executable, "-c", "import app.main"],
            cwd=str(BACKEND), capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        warn("后端导入超时（180 秒）——通常是模块级在做网络/DB 初始化，不代表坏了")
        return
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-4:]
        fail("后端 `import app.main` 失败：" + " / ".join(tail))
    else:
        ok(f"后端 app.main 可导入（{time.monotonic() - t0:.1f}s）")


# ── 3. 前端类型 ──────────────────────────────────────────────
def check_tsc() -> None:
    if not (FRONTEND / "node_modules").exists():
        warn("ui-frontend/node_modules 不存在，跳过 tsc（先 npm install）")
        return
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            "npx tsc --noEmit", cwd=str(FRONTEND), shell=True,
            capture_output=True, text=True, timeout=900,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        warn("tsc 超时（900 秒）")
        return
    lines = [l for l in (r.stdout or "").splitlines() if " error TS" in l]
    if r.returncode != 0 or lines:
        for l in lines[:12]:
            fail(f"TS 类型错误：{l}")
        if len(lines) > 12:
            fail(f"…另有 {len(lines) - 12} 条 TS 错误")
    else:
        ok(f"前端 tsc --noEmit 无错（{time.monotonic() - t0:.0f}s）")


# ── 4. 服务存活（未启动只 WARN，不当故障）─────────────────────
def port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# 后端端口的唯一真源（T-396）：start-all.ps1、uvicorn 命令、backend/.env 的 API_PORT 三处一致
BACKEND_PORT = 8000


def check_services() -> None:
    targets = [
        ("Redis", "127.0.0.1", 6379, "warn", ".\\start-redis.ps1"),
        (
            "后端",
            "127.0.0.1",
            BACKEND_PORT,
            "warn",
            f"cd backend; python -m uvicorn app.main:app --port {BACKEND_PORT}",
        ),
        ("前端", "127.0.0.1", 5200, "warn", "cd ui-frontend; npm run dev"),
    ]
    for name, host, port, _level, hint in targets:
        if port_open(host, port):
            ok(f"{name} 端口 {port} 在线")
        else:
            warn(f"{name} 端口 {port} 未监听 —— 需要时：{hint}")
    # T-396：后端端口只有 8000 一个真源（start-all.ps1 / uvicorn / backend/.env 的 API_PORT
    # 全对齐到它）。反方向再报一次：谁把后端挪回 8001，这里当场说出来。
    if not port_open("127.0.0.1", BACKEND_PORT) and port_open("127.0.0.1", 8001):
        warn(
            f"后端在 8001 而不是 {BACKEND_PORT}："
            f"backend/.env 的 API_PORT 与 start-all.ps1 都已按 {BACKEND_PORT} 对齐"
        )


# ── 5. 关键路径存在 ──────────────────────────────────────────
def check_paths() -> None:
    required = [
        "backend/app/main.py",
        "backend/app/core/llm_helper.py",
        "backend/app/api/v1/inspiration.py",
        "ui-frontend/src/api/client.ts",
        "ui-frontend/src/stores/useNovelStore.ts",
        ".trae/rules/project_memory.md",
        "agents.md",
    ]
    missing = [p for p in required if not (ROOT / p).exists()]
    for p in missing:
        fail(f"关键文件缺失：{p}")
    if not missing:
        ok(f"关键文件 {len(required)} 项齐全")
    if not (ROOT / "redis" / "redis-server.exe").exists():
        warn("redis/redis-server.exe 不存在（本机未解压 Redis）")


# ── 6. 文档自洽：agents.md 引用的文件/命令必须真的存在 ─────────
# 本项来历：agents.md 长期写着「运行 python verify_system.py / verify_logic.py」，
# 而两个脚本从未入库，导致这条流程约束一直是空转。
DOC_PATH_RE = re.compile(
    r"[A-Za-z0-9_.\-/]+\.(?:tsx|jsx|ts|js|py|md|ps1|json|ya?ml)(?![A-Za-z0-9])"
)


def _doc_path_resolves(p: str) -> bool:
    """agents.md 里既有仓库根相对路径，也有 ui-frontend/backend 相对路径，都认。"""
    if (ROOT / p).exists():
        return True
    for base in (FRONTEND, BACKEND):
        if (base / p).exists():
            return True
    return False


def check_doc_consistency() -> None:
    # 仓库里跟踪的是 AGENTS.md，Windows 大小写不敏感所以两种写法都能读到；
    # 显式兼容，免得哪天在 Linux 上跑成「文档不存在，跳过」这种假通过
    doc = next((p for p in (ROOT / "AGENTS.md", ROOT / "agents.md") if p.exists()), None)
    if doc is None:
        warn("AGENTS.md 不存在，跳过文档自洽检查")
        return
    text = doc.read_text(encoding="utf-8", errors="replace")
    for script in ("verify_system.py", "verify_logic.py"):
        if script in text and not (ROOT / script).exists():
            fail(f"agents.md 引用了 {script}，但仓库根目录没有这个文件")
    # 只认带目录分隔符的相对路径：裸文件名（main.py）在多个目录下重名，判不了
    # 「移除台账」类小节（标题含 移除/删除/下线/台账）里列出的路径，记录的是
    # "曾经存在、现在已删"的清单——那不是失效引用，照报就变成每轮自检的固定噪音。
    # 按节作用域跳过，其余小节仍然逐个检查存在性。
    heading_re = re.compile(r"^\s*#{1,6}\s")
    ledger_re = re.compile(r"^\s*#{1,6}\s.*(移除|删除|下线|台账)")
    candidates: set[str] = set()
    in_ledger = False
    for line in text.splitlines():
        if heading_re.match(line):
            in_ledger = bool(ledger_re.match(line))
            continue
        if in_ledger:
            continue
        candidates |= {p for p in DOC_PATH_RE.findall(line) if "/" in p and not p.startswith("/")}
    missing = sorted(p for p in candidates if not _doc_path_resolves(p))
    for p in missing:
        warn(f"agents.md 提到的路径不存在：{p}")
    if not missing:
        ok(f"agents.md 提到的 {len(candidates)} 个路径全部存在")


# ── 7. 数据副本现状（只报状态，不催备份）─────────────────────
# 来历：09-23 清点发现 app.db / novel_assistant.db / uploads 等 2.4 GB 业务数据被
# .gitignore 挡着、不在版本控制里，于是写了 backup_data.py。
# 但用户已定：交付形态是本地软件，数据就放在软件目录里，**开发机侧不做备份工程**。
# 所以这里只如实报「有没有第二份拷贝」，不再催更新、不再要求多盘冗余——
# 真正的备份能力应该做给最终用户（软件内导出/恢复），不是做给开发机。
# 顺带记一条实测事实：F: 与 G: 是同一块物理盘（单盘 Storage Spaces，Simple 无冗余），
# 所以备到 F: 不算第二份。
BACKUP_ROOTS = [Path("E:/梨最好食数据备份"), Path("F:/梨最好食数据备份")]


def check_backup_state() -> None:
    found = False
    for root in BACKUP_ROOTS:
        latest_file = root / "latest.txt"
        if not latest_file.exists():
            continue
        stamp = latest_file.read_text(encoding="utf-8", errors="replace").strip()
        dest = root / stamp
        if not dest.exists():
            warn(f"{root} 的 latest.txt 指向 {stamp}，但该目录不存在")
            continue
        size_mb = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) / 1048576
        age_days = (time.time() - dest.stat().st_mtime) / 86400
        ok(f"存在数据副本 {root}（{stamp} · {size_mb:.0f} MB · {age_days:.1f} 天前）")
        found = True
    if not found:
        ok("开发机数据无第二份拷贝（软件目录内的原件即唯一副本，符合本地软件交付形态）")


def main() -> int:
    args = set(sys.argv[1:])
    fast = "--fast" in args
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("=" * 62)
    print("系统自检 verify_system.py")
    print("=" * 62)

    check_python_syntax()
    check_paths()
    check_doc_consistency()
    check_services()
    check_backup_state()
    if fast:
        warn("--fast：跳过后端导入与前端 tsc")
    else:
        if "--no-tsc" not in args:
            check_tsc()
        check_backend_imports()

    for m in passed:
        print(f"  [OK]   {m}")
    for m in warnings:
        print(f"  [WARN] {m}")
    for m in errors:
        print(f"  [FAIL] {m}")
    print("-" * 62)
    print(f"通过 {len(passed)} · 警告 {len(warnings)} · 失败 {len(errors)}")
    if errors:
        print("结论：系统自检未通过")
        return 1
    print("结论：系统自检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
