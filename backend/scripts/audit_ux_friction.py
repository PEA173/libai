# -*- coding: utf-8 -*-
"""
audit_ux_friction.py
全系统操作与用户体验、流畅度、页面切换、面板展开收起全角落深度审计工具
"""

import os
import re
import sys
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = PROJECT_ROOT / "ui-frontend" / "src"

def load_all_files():
    file_map = {}
    for p in FRONTEND_DIR.rglob("*"):
        if p.is_file() and p.suffix in (".ts", ".tsx"):
            if "test" in p.name.lower() or "spec" in p.name.lower() or ".d.ts" in p.name.lower():
                continue
            try:
                rel = str(p.relative_to(PROJECT_ROOT)).replace("\\", "/")
                file_map[rel] = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass
    return file_map

def audit(file_map):
    results = {
        "listener_leaks": [],
        "interval_leaks": [],
        "drawers_without_destroy": [],
        "modals_without_destroy": [],
        "popup_clamping_risks": [],
        "ime_composition_risks": [],
        "router_scroll_status": [],
    }

    print(f"Loaded {len(file_map)} production TS/TSX files into memory.", flush=True)

    # 1. Listener leaks
    for rel, content in file_map.items():
        if "addEventListener" in content:
            adds = re.findall(r"addEventListener\s*\(\s*['\"]([^'\"]+)['\"]", content)
            removes = re.findall(r"removeEventListener\s*\(\s*['\"]([^'\"]+)['\"]", content)
            unremoved = set(adds) - set(removes)
            if unremoved:
                results["listener_leaks"].append({
                    "file": rel,
                    "adds": adds,
                    "removes": removes,
                    "unremoved": list(unremoved)
                })

    # 2. Interval leaks
    for rel, content in file_map.items():
        if "setInterval" in content and "clearInterval" not in content:
            results["interval_leaks"].append(rel)

    # 3. Drawers & Modals retention (destroyOnClose / destroyOnHidden)
    for rel, content in file_map.items():
        # Drawer detection
        drawer_matches = re.finditer(r"<Drawer\b([^>]*)>", content, re.DOTALL)
        for m in drawer_matches:
            props = m.group(1)
            if "destroyOnClose" not in props and "destroyOnHidden" not in props:
                results["drawers_without_destroy"].append({
                    "file": rel,
                    "props_preview": props.strip()[:100]
                })
        # Modal detection
        modal_matches = re.finditer(r"<Modal\b([^>]*)>", content, re.DOTALL)
        for m in modal_matches:
            props = m.group(1)
            if "destroyOnClose" not in props:
                results["modals_without_destroy"].append({
                    "file": rel,
                    "props_preview": props.strip()[:100]
                })

    # 4. Viewport clamping / popup edge overflow
    for rel, content in file_map.items():
        if ("getBoundingClientRect" in content or "clientRect" in content) and any(kw in rel.lower() for kw in ["popup", "peek", "tooltip", "contextmenu", "float", "hover", "menu"]):
            has_clamp = ("Math.max" in content or "Math.min" in content) and ("innerWidth" in content or "innerHeight" in content or "clientWidth" in content)
            if not has_clamp:
                results["popup_clamping_risks"].append(rel)

    # 5. IME composition check on hotkey handlers
    for rel, content in file_map.items():
        if ("onKeyDown" in content or "keydown" in content) and any(key in content for key in ["Enter", "Backspace", "Space"]):
            has_composing = "isComposing" in content
            if not has_composing and any(kw in rel.lower() for kw in ["editor", "input", "chat", "search", "bar"]):
                results["ime_composition_risks"].append(rel)

    # 6. Router scroll restoration
    for rel, content in file_map.items():
        if "router" in rel.lower() or "app.tsx" in rel.lower():
            has_scroll = "ScrollRestoration" in content or "window.scrollTo" in content or "scrollToTop" in content
            results["router_scroll_status"].append({
                "file": rel,
                "has_scroll": has_scroll
            })

    return results

if __name__ == "__main__":
    file_map = load_all_files()
    res = audit(file_map)
    out_path = PROJECT_ROOT / "backend" / "data" / "ux_audit_raw.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    
    print("\n" + "="*70, flush=True)
    print("【系统体验与流畅度全景审计报告】", flush=True)
    print("="*70, flush=True)
    print(f"1. 潜在事件监听未注销 (Event Listener Leaks): {len(res['listener_leaks'])} 处", flush=True)
    for item in res["listener_leaks"][:10]:
        print(f"   - {item['file']}: 未卸载事件 {item['unremoved']}", flush=True)
    if len(res["listener_leaks"]) > 10:
        print(f"   ... 还有 {len(res['listener_leaks']) - 10} 处", flush=True)

    print(f"\n2. 潜在定时器未清理 (Interval Leaks): {len(res['interval_leaks'])} 处", flush=True)
    for f in res["interval_leaks"]:
        print(f"   - {f}", flush=True)

    print(f"\n3. 抽屉未配置 destroyOnClose/destroyOnHidden (DOM常驻膨胀): {len(res['drawers_without_destroy'])} 处", flush=True)
    for item in res["drawers_without_destroy"][:10]:
        print(f"   - {item['file']}", flush=True)
    if len(res["drawers_without_destroy"]) > 10:
        print(f"   ... 还有 {len(res['drawers_without_destroy']) - 10} 处", flush=True)

    print(f"\n4. 弹窗未配置 destroyOnClose (隐藏后滞留DOM): {len(res['modals_without_destroy'])} 处", flush=True)
    for item in res["modals_without_destroy"][:10]:
        print(f"   - {item['file']}", flush=True)
    if len(res["modals_without_destroy"]) > 10:
        print(f"   ... 还有 {len(res['modals_without_destroy']) - 10} 处", flush=True)

    print(f"\n5. 浮层/划词菜单缺少视口边界截断防溢出 (Boundary Clamping Risk): {len(res['popup_clamping_risks'])} 处", flush=True)
    for f in res["popup_clamping_risks"]:
        print(f"   - {f}", flush=True)

    print(f"\n6. 键盘事件缺少输入法 IME isComposing 防误触 (IME Conflict Risk): {len(res['ime_composition_risks'])} 处", flush=True)
    for f in res["ime_composition_risks"]:
        print(f"   - {f}", flush=True)

    print(f"\n7. 路由层滚动恢复与复位状态 (Router Scroll):", flush=True)
    for item in res["router_scroll_status"]:
        print(f"   - {item['file']}: {'具备复位' if item['has_scroll'] else '【缺失】无显式滚动复位'}", flush=True)
