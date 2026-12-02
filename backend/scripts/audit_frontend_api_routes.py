#!/usr/bin/env python3
"""audit_frontend_api_routes.py — 全软件前后端路由交叉审计。

扫描 `ui-frontend/src/api/*.ts` 中所有 `client / clientV1 / aiClient` 请求路径，
与 FastAPI `app.routes` 实际注册的路由做精确/正则匹配，揪出：
1. 双重 `/api/api/` 路径错误
2. 指向不存在或已删除后端端点的死调用（404 隐患）
3. HTTP 方法不匹配（前端 POST 但后端只注册了 GET 等）
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
FRONTEND_SRC_DIR = ROOT / "ui-frontend" / "src"

sys.path.insert(0, str(BACKEND_DIR))
_TMP = Path(tempfile.mkdtemp(prefix="libai_route_audit_"))
os.environ["TESTING"] = "1"
os.environ["LIZUI_DATA_DIR"] = str(_TMP / "data")
os.environ["LIZUI_CONFIG_DIR"] = str(_TMP / "config")
(_TMP / "data").mkdir(parents=True, exist_ok=True)
(_TMP / "config").mkdir(parents=True, exist_ok=True)

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _collect_routes(routes, prefix: str = "") -> list[tuple[set[str], re.Pattern[str], str]]:
    out: list[tuple[set[str], re.Pattern[str], str]] = []
    for route in routes:
        orig_router = getattr(route, "original_router", None)
        if orig_router is not None and getattr(orig_router, "routes", None):
            inc_ctx = getattr(route, "include_context", None)
            r_prefix = getattr(inc_ctx, "prefix", "") or ""
            out.extend(_collect_routes(orig_router.routes, prefix + r_prefix))
            continue
        sub_routes = getattr(route, "routes", None)
        path = getattr(route, "path", "") or ""
        methods = getattr(route, "methods", None)
        if sub_routes:
            out.extend(_collect_routes(sub_routes, prefix + path))
        elif path and methods:
            full = prefix + path
            pattern_str = re.sub(r"\{[^}:]+:path\}", r".+", full)
            pattern_str = re.sub(r"\{[^}]+\}", r"[^/]+", pattern_str)
            out.append((set(methods), re.compile(f"^{pattern_str}$"), full))
    return out


def compile_backend_routes() -> list[tuple[set[str], re.Pattern[str], str]]:
    with TestClient(app) as client:
        # 触发一次请求确保所有路由挂载完毕
        client.get("/api/health")
        return _collect_routes(app.routes)


CALL_RE = re.compile(
    r"\b(client|clientV1|aiClient)\.(get|post|put|delete|patch)\s*(?:<[^>]*>)?\s*\(\s*([`'\"])([^`'\"]+)\3",
    re.MULTILINE,
)

FETCH_RE = re.compile(
    r"\bfetch\s*\(\s*([`'\"])((?:\$\{[^}]+\})?/api/[^`'\"]+)\1",
    re.MULTILINE,
)


def normalize_frontend_url(client_name: str, raw_url: str) -> str:
    url = raw_url.split("?", 1)[0].strip()
    # Strip trailing ${query} / ${params} / ${qs}
    url = re.sub(r"\$\{(?:query|params|qs|queryString|search)[^}]*\}$", "", url)
    # Strip leading ${API_BASE} / ${baseUrl}
    url = re.sub(r"^\$\{[^}]+\}", "", url)
    # Replace template ${...} with placeholder segment
    url = re.sub(r"\$\{[^}]+\}", "X", url)
    if url.startswith("http://") or url.startswith("https://"):
        return ""
    if client_name == "fetch":
        full = url
    elif client_name == "clientV1":
        if not url.startswith("/"):
            url = "/" + url
        full = "/api/v1" + url
    else:
        # client & aiClient have baseURL='/api'
        if not url.startswith("/"):
            url = "/" + url
        full = "/api" + url
    if len(full) > 1 and full.endswith("/"):
        full = full.rstrip("/")
    return full


def main() -> int:
    backend_routes = compile_backend_routes()
    total_calls = 0
    double_api: list[str] = []
    missing: list[str] = []
    method_mismatch: list[str] = []

    def _check_one(rel: str, line_no: int, method_u: str, full_path: str, raw_url: str) -> None:
        nonlocal total_calls
        if not full_path:
            return
        total_calls += 1
        if full_path.startswith("/api/api/"):
            double_api.append(f"{rel}:{line_no}  {method_u} {raw_url} -> {full_path}")
            return
        path_matched = False
        method_matched = False
        for r_methods, r_re, _ in backend_routes:
            if r_re.match(full_path) or r_re.match(full_path + "/"):
                path_matched = True
                if method_u == "ANY" or method_u in r_methods:
                    method_matched = True
                    break
        if not path_matched:
            missing.append(f"{rel}:{line_no}  {method_u} {full_path}  (raw={raw_url})")
        elif not method_matched:
            method_mismatch.append(f"{rel}:{line_no}  {method_u} {full_path}")

    for ts_file in sorted(FRONTEND_SRC_DIR.rglob("*.ts*")):
        if ts_file.suffix not in (".ts", ".tsx"):
            continue
        if "__tests__" in ts_file.parts or ".test." in ts_file.name or ".spec." in ts_file.name:
            continue
        text = ts_file.read_text(encoding="utf-8", errors="ignore")
        rel = ts_file.relative_to(ROOT).as_posix()
        for m in CALL_RE.finditer(text):
            cname, method, _, raw_url = m.groups()
            line_no = text.count("\n", 0, m.start()) + 1
            _check_one(rel, line_no, method.upper(), normalize_frontend_url(cname, raw_url), raw_url)
        for m in FETCH_RE.finditer(text):
            _, raw_url = m.groups()
            line_no = text.count("\n", 0, m.start()) + 1
            _check_one(rel, line_no, "ANY", normalize_frontend_url("fetch", raw_url), raw_url)

    print("==============================================================")
    print("前后端 API 路由交叉审计报告")
    print("==============================================================")
    print(f"后端注册路由数: {len(backend_routes)}")
    print(f"前端 API 调用数: {total_calls}")
    print(f"双重 /api/api/ 错误: {len(double_api)}")
    print(f"后端不存在的死路径 (404): {len(missing)}")
    print(f"HTTP 方法不匹配 (405): {len(method_mismatch)}")

    if double_api:
        print("\n[双重 /api/api/]")
        for x in double_api[:30]:
            print("  -", x)
    if missing:
        print(f"\n[后端不存在的死路径 (共 {len(missing)} 条)]")
        for x in missing[:120]:
            print("  -", x)
    if method_mismatch:
        print(f"\n[HTTP 方法不匹配 (共 {len(method_mismatch)} 条)]")
        for x in method_mismatch[:50]:
            print("  -", x)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
