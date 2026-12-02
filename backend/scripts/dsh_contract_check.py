"""DSH 契约自检 —— 升级前先跑这个，红哪条就知道要改哪。

为什么需要: 梨最好食 依赖的全是 DSH 内部接口（座位名 / slots API / uiRenderer.mount /
客户端 __ModuleLoader__ 产物格式 / 插件工具注册 / CLI 参数）。这些在 rc 阶段会变，
而且失效方式常常是「静默的」——页面空白、插件不渲染、控制台无报错。所以把假设写成断言。

用法:
  python scripts/dsh_contract_check.py
  python scripts/dsh_contract_check.py --json
  python scripts/dsh_contract_check.py --source "G:/path/to/deepseek-harness"

退出码: 0=全部成立; 1=有契约不成立（打印哪条、在哪个文件找不到）。
只读: 本脚本不修改任何文件、不启进程。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable, List, Optional

DEFAULT_SOURCE = os.environ.get("DSH_SOURCE") or r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3"


@dataclass
class Check:
    id: str
    what: str
    why: str
    ok: bool = False
    evidence: str = ""


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _find(root: Path, rel_glob: str) -> List[Path]:
    return sorted(p for p in root.glob(rel_glob) if p.is_file())


def _grep(root: Path, rel_glob: str, pattern: str, limit: int = 1) -> List[str]:
    rx = re.compile(pattern)
    hits: List[str] = []
    for f in _find(root, rel_glob):
        for i, line in enumerate(_read(f).splitlines(), 1):
            if rx.search(line):
                hits.append(f"{f.relative_to(root).as_posix()}:{i}: {line.strip()[:110]}")
                if len(hits) >= limit:
                    return hits
    return hits


def first(root: Path, rel_glob: str, pattern: str) -> Optional[str]:
    hits = _grep(root, rel_glob, pattern, 1)
    return hits[0] if hits else None


def build_checks(root: Path) -> List[Check]:
    checks: List[Check] = []

    def add(cid: str, what: str, why: str, probe: Callable[[], Optional[str]]) -> None:
        c = Check(cid, what, why)
        try:
            ev = probe()
        except Exception as exc:
            ev = None
            c.evidence = f"探测异常: {exc}"
        if ev:
            c.ok = True
            c.evidence = ev
        elif not c.evidence:
            c.evidence = "未命中"
        checks.append(c)

    # 1) 座位
    add("seat.root-single", "root 座位是单槽（占据者可顶掉 DSH 的壳）",
        "断 => 我们的布局顶不掉 DSH 的 AppFrame",
        lambda: first(root, "packages/client/ui-renderer/src/**/*.ts", r"kind: .single."))
    add("seat.shell-overlay", "shell.overlay 是加法型浮层槽",
        "断 => UI 插件无法浮在我们的界面上",
        lambda: first(root, "packages/client/**/*.ts*", r"shell\.overlay"))
    add("seat.frame-seats", "AppFrame 用 renderSlot 渲染 sidebar/main/details",
        "断 => 无法把插件放进侧栏/主区/右栏",
        lambda: first(root, "packages/client/ui-layout/src/**/*.tsx", r"renderSlot\(.(sidebar|main|details)."))

    # 2) slots API
    add("api.slots.register", "slots.register({ name }, Component)",
        "断 => 插件 UI 注册不进来",
        lambda: first(root, "packages/client/ui-slots/src/**/*.ts", r"^\s*register\("))
    add("api.slots.renderSlot", "renderSlot(name, props, opts)",
        "断 => 我们无法在自己布局里渲染插件",
        lambda: first(root, "packages/client/ui-slots/src/**/*.ts", r"^\s*renderSlot\("))
    add("api.slots.inject", "slots.inject(...) 组合式注册",
        "断 => 官方注册范式失效（多插件连带）",
        lambda: first(root, "packages/client/**/*.ts*", r"slots\.inject\("))

    # 3) 渲染器挂载面
    add("api.uiRenderer.mount", "uiRenderer.mount(container): () => void",
        "断 => 无法把界面挂到指定 DOM 节点",
        lambda: first(root, "packages/client/ui-renderer/src/client/*.ts", r"mount:\s*\(\s*container"))

    # 4) 客户端插件产物格式（最容易变）
    add("fmt.moduleLoader", "window.__ModuleLoader__.load({ id, factory })",
        "断 => 我们的前端整个加载不了（白屏）",
        lambda: first(root, "packages/client/modules/src/**/*.ts", r"__ModuleLoader__"))
    add("fmt.client-export", "package.json 声明 ./client 入口",
        "断 => 插件客户端一半不被加载",
        lambda: first(root, "packages/client/*/package.json", r"/client"))
    add("fmt.dsh-client-inject", "package.json dsh.client.inject 声明依赖服务",
        "断 => 插件 apply 拿不到 slots 服务",
        lambda: first(root, "packages/client/*/package.json", r"inject"))

    # 5) CLI 契约
    add("cli.profile", "--profile <name>",
        "断 => 无法用独立 profile 隔离生产与实验",
        lambda: first(root, "apps/cli/src/args.ts", r"--profile"))
    add("cli.dump-config", "--dump-config",
        "断 => 无法在不启动的情况下核对装配（取证全靠它）",
        lambda: first(root, "apps/cli/src/args.ts", r"dump-config"))
    add("cli.plugin-add", "plugin add <pkg>（含 reconcile 自动写 bundles）",
        "断 => 无法真装插件",
        lambda: first(root, "apps/cli/src/plugin.ts", r"add"))
    add("cli.desktop-locked", "desktop profile 被 CLI 硬拒",
        "变 => 可能误向桌面 profile 写入",
        lambda: first(root, "apps/cli/src/args.ts", r"desktop"))

    # 6) 版本锚点
    def _version() -> Optional[str]:
        p = root / "package.json"
        if not p.is_file():
            return None
        m = re.search(r'"version"\s*:\s*"([^"]+)"', _read(p))
        return f"version={m.group(1)}" if m else None

    add("meta.version", "DSH 版本号（升级基线可追溯）",
        "无版本记录 => 升级不可追溯", _version)

    return checks


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="DSH 契约自检（升级前必跑）")
    ap.add_argument("--source", default=DEFAULT_SOURCE, help="DSH 源码目录")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    root = Path(args.source)
    if not root.is_dir():
        payload = {"ok": False, "source": str(root), "error": "DSH 源码目录不存在", "checks": []}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"[FAIL] DSH 源码目录不存在: {root}")
            print("       用 --source 指定，或设 DSH_SOURCE 环境变量")
        return 1

    checks = build_checks(root)
    bad = [c for c in checks if not c.ok]
    if args.json:
        print(json.dumps({"ok": not bad, "source": str(root),
                          "checks": [asdict(c) for c in checks]}, ensure_ascii=False))
    else:
        print(f"DSH 契约自检  source={root}")
        print("-" * 78)
        for c in checks:
            print(f"[{'PASS' if c.ok else 'FAIL'}] {c.id:24} {c.what}")
            if not c.ok:
                print(f"        后果: {c.why}")
            print(f"        证据: {c.evidence}")
        print("-" * 78)
        print(f"通过 {len(checks) - len(bad)} / 失败 {len(bad)}")
        if bad:
            print("结论：有契约不成立 —— 升级前必须逐条确认（改 bundle/patch，不要改 DSH core）")
        else:
            print("结论：契约全部成立，可以按影子 profile 流程升级")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
