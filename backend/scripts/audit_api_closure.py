import os
import re
import sys
import json
import asyncio
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.main import app, _mount_deferred_routers

async def main():
    print("[1/4] 挂载后端全部延迟路由...")
    await _mount_deferred_routers()
    
    openapi = app.openapi()
    paths_dict = openapi.get("paths", {})
    print(f"后端 OpenAPI 端点总数: {len(paths_dict)}")

    # 归一化后端路由为正则
    # 例如 /api/creative/info-gap/secret/{secret_id}
    # 替换 {xxx} 为 [^/]+
    compiled_routes = []
    for p, details in paths_dict.items():
        pattern_str = "^" + re.sub(r'\{[^}]+\}', r'[^/]+', p) + "$"
        methods = [m.upper() for m in details.keys() if m.upper() in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}]
        compiled_routes.append({
            "path": p,
            "pattern": re.compile(pattern_str),
            "methods": methods
        })

    print("[2/4] 扫描前端所有 API 调用...")
    ui_dir = backend_dir.parent / "ui-frontend" / "src"
    frontend_files = list(ui_dir.glob("**/*.ts")) + list(ui_dir.glob("**/*.tsx"))

    call_pattern = re.compile(
        r'(?:client|aiClient|axiosClient)\.(get|post|put|delete|patch)(?:<[^>]+>)?\s*\(\s*([`\'\"][^`\'\"]+[`\'\"])'
    )

    unmatched_calls = []
    method_mismatches = []
    total_calls = 0

    for f in frontend_files:
        try:
            content = f.read_text(encoding="utf-8")
        except Exception:
            continue

        for m in call_pattern.finditer(content):
            total_calls += 1
            method = m.group(1).upper()
            raw_url = m.group(2).strip("`'\"")
            rel_file = str(f.relative_to(backend_dir.parent))

            if raw_url.startswith("/api/"):
                actual_req_path = raw_url
            elif raw_url.startswith("/"):
                actual_req_path = "/api" + raw_url
            else:
                actual_req_path = "/api/" + raw_url

            # 忽略 query string
            path_only = actual_req_path.split("?")[0]
            # 把 ${...} 替换成 dummy 用于正则匹配
            normalized_req = re.sub(r'\$\{[^}]+\}', 'dummy_param', path_only)

            matched_path = False
            matched_method = False
            matched_target = None

            for cr in compiled_routes:
                if cr["pattern"].match(normalized_req):
                    matched_path = True
                    matched_target = cr["path"]
                    if method in cr["methods"]:
                        matched_method = True
                        break

            if not matched_path:
                unmatched_calls.append({
                    "file": rel_file,
                    "method": method,
                    "raw_url": raw_url,
                    "actual_req_path": actual_req_path,
                    "normalized_req": normalized_req
                })
            elif not matched_method:
                method_mismatches.append({
                    "file": rel_file,
                    "method": method,
                    "raw_url": raw_url,
                    "target_path": matched_target
                })

    print(f"\n[3/4] 统计结果:")
    print(f"前端调用总数: {total_calls}")
    print(f"HTTP 方法不匹配数: {len(method_mismatches)}")
    print(f"后端无对应路由 (直接 404): {len(unmatched_calls)}")

    # 去重聚类
    unique_unmatched = {}
    for u in unmatched_calls:
        key = (u["method"], u["raw_url"])
        if key not in unique_unmatched:
            unique_unmatched[key] = []
        unique_unmatched[key].append(u["file"])

    print(f"\n[4/4] 独特的 404 故障调用点 ({len(unique_unmatched)} 个):")
    for (m, url), files in sorted(unique_unmatched.items()):
        print(f"  [{m}] {url}")
        for file in files[:3]:
            print(f"       -> {file}")

    if method_mismatches:
        print(f"\n方法不匹配列表:")
        for mm in method_mismatches:
            print(f"  [{mm['method']}] {mm['raw_url']} (后端只支持其他方法) -> {mm['file']}")

if __name__ == "__main__":
    asyncio.run(main())
