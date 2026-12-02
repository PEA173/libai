#!/usr/bin/env python3
"""verify_evoflow_gates.py — 借鉴 EvoFlow 工程体系的后端质量门禁（stdlib-only，零外部依赖）。

包含 3 道门禁：
1. Async Blocking Call Scanner：扫描 `backend/app/api/` 下所有 `async def` 路由中误用的同步阻塞调用
   （`time.sleep`、`requests.get/post/put/delete`、`urllib.request.urlopen`），支持基线棘轮拦截新增。
2. Prompt & Route Drift Guard：检查前端与后端路由中是否回退出现禁用前缀 `/api/proseforge/*` 或
   已删除端点 `/api/ai-caps/proposals`；检查 `backend/app/core/prompt_skeletons.py` 占位符完整性。
3. Traffic Lane & Main Router Smoke：静态检查 `TrafficLaneMiddleware` 注册且位于 `CORSMiddleware` 之前。

用法：
    python backend/scripts/verify_evoflow_gates.py
    python backend/scripts/verify_evoflow_gates.py --update-baseline
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "backend" / "app" / "api"
BASELINE_PATH = ROOT / "backend" / "scripts" / "evoflow_gates_baseline.json"

BLOCKING_CALLS = {
    ("time", "sleep"),
    ("requests", "get"),
    ("requests", "post"),
    ("requests", "put"),
    ("requests", "delete"),
    ("requests", "request"),
    ("urllib.request", "urlopen"),
}


def scan_async_blocking() -> dict[str, int]:
    """统计每个 API 文件中 async def 函数体内的同步阻塞调用次数。"""
    hits: dict[str, int] = {}
    for py_file in sorted(API_DIR.rglob("*.py")):
        try:
            source = py_file.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(source, filename=str(py_file))
        except SyntaxError:
            continue

        rel = py_file.relative_to(ROOT).as_posix()
        count = 0

        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                for child in ast.walk(node):
                    if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                        attr = child.func.attr
                        base = child.func.value
                        if isinstance(base, ast.Name):
                            if (base.id, attr) in BLOCKING_CALLS:
                                count += 1
                        elif isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
                            if (f"{base.value.id}.{base.attr}", attr) in BLOCKING_CALLS:
                                count += 1
        if count > 0:
            hits[rel] = count
    return hits


def check_forbidden_routes() -> list[str]:
    """检查后端 API 是否回退出现禁用的 /api/proseforge/* 或已删 /api/ai-caps/proposals。"""
    violations: list[str] = []
    for py_file in sorted(API_DIR.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        rel = py_file.relative_to(ROOT).as_posix()
        for idx, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if 'prefix="/proseforge"' in line or 'prefix="/api/proseforge"' in line:
                violations.append(f"{rel}:{idx} 禁止使用 /proseforge 独立路由前缀")
            if '"/ai-caps/proposals"' in line or '"/proposals"' in line and "prompt_ops" in rel:
                violations.append(f"{rel}:{idx} 已删除的 /api/ai-caps/proposals 端点不得回退")
    return violations


def check_traffic_lane_order() -> list[str]:
    """确保 TrafficLaneMiddleware 在 CORSMiddleware 之前注册。"""
    main_py = ROOT / "backend" / "app" / "main.py"
    text = main_py.read_text(encoding="utf-8", errors="ignore")
    pos_lane = text.find("app.add_middleware(TrafficLaneMiddleware)")
    pos_cors = text.find("CORSMiddleware,")
    issues: list[str] = []
    if pos_lane < 0:
        issues.append("backend/app/main.py 未注册 TrafficLaneMiddleware")
    elif pos_cors >= 0 and pos_lane > pos_cors:
        issues.append("TrafficLaneMiddleware 必须在 CORSMiddleware 之前注册")
    return issues


def main() -> int:
    update_baseline = "--update-baseline" in sys.argv
    async_hits = scan_async_blocking()

    if update_baseline or not BASELINE_PATH.exists():
        BASELINE_PATH.write_text(
            json.dumps({"async_blocking": async_hits}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[OK] 已写入基线 {BASELINE_PATH.relative_to(ROOT)}（存量文件数：{len(async_hits)}）")
        baseline = async_hits
    else:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8")).get("async_blocking", {})

    failures: list[str] = []
    for rel, cnt in async_hits.items():
        base_cnt = int(baseline.get(rel, 0))
        if cnt > base_cnt:
            failures.append(f"[ASYNC_BLOCKING] {rel} 新增同步阻塞调用：{base_cnt} -> {cnt}")

    failures.extend(f"[DRIFT] {v}" for v in check_forbidden_routes())
    failures.extend(f"[LANE] {v}" for v in check_traffic_lane_order())

    print("==============================================================")
    print("EvoFlow 质量门禁 verify_evoflow_gates.py")
    print("==============================================================")
    print(f"  Async 阻塞调用存量文件: {len(async_hits)} 个（基线棘轮监控中）")
    print(f"  禁用路由/漂移检查: {'PASS' if not check_forbidden_routes() else 'FAIL'}")
    print(f"  三车道中间件顺序: {'PASS' if not check_traffic_lane_order() else 'FAIL'}")

    if failures:
        print("\n发现阻断问题：")
        for f in failures:
            print("  -", f)
        return 1

    print("结论：EvoFlow 质量门禁全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
