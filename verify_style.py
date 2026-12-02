#!/usr/bin/env python3
"""视觉令牌体检 verify_style.py：硬编码颜色棘轮 + 三层令牌自洽。

不做"把 549 种色一次清完"的硬闸门，那只会天天红、从此没人看。做成和
verify_logic.py 同一套棘轮：存量记进 verify_style_baseline.json（按文件计数，
行号漂移不误报），任何文件**新增**硬编码颜色即 FAIL、退出码 1。

    python verify_style.py                     # 只读扫描 + 与基线对比
    python verify_style.py --update-baseline   # 把当前值写成新基线（收紧）
    python verify_style.py --allow ui-frontend/src/styles   # 额外豁免（可多次/逗号分隔）
    python verify_style.py --top 20            # 顺带打印最脏的 N 个文件

统计口径：hex（#rgb / #rgba / #rrggbb / #rrggbbaa）+ rgb()/rgba() 数值字面量。
令牌定义目录（ui-frontend/src/design-system/tokens）默认豁免——那里就是唯一
允许写字面量的地方。

退出码：0 = 无新增硬编码颜色且三层令牌自洽；1 = 有新增或令牌层不自洽。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONT_SRC = ROOT / "ui-frontend" / "src"
TOKENS = FRONT_SRC / "design-system" / "tokens"
BASELINE_FILE = ROOT / "verify_style_baseline.json"

SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__", ".venv", "venv", ".pytest_cache"}
SCAN_SUFFIXES = (".ts", ".tsx", ".css", ".less", ".scss")

# 默认豁免：令牌定义本身（那里必须写字面量）
DEFAULT_ALLOW = ("ui-frontend/src/design-system/tokens",)

HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
RGB_RE = re.compile(
    r"\brgba?\(\s*[\d.]+%?\s*,\s*[\d.]+%?\s*,\s*[\d.]+%?\s*(?:,\s*[\d.]+%?\s*)?\)"
)
COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
CSS_BLOCK_RE = re.compile(r"(?P<sel>[^{}]+)\{(?P<body>[^{}]*)\}")
CSS_VAR_RE = re.compile(r"--ds-(?P<name>[a-z0-9-]+)\s*:\s*(?P<value>[^;]+);")
TS_ENTRY_RE = re.compile(r"'([a-z0-9-]+)'\s*:\s*'([^']*)'")

LIGHT_SEL = ":root"
DARK_SEL = "[data-theme='dark']"

errors: list[str] = []
warnings: list[str] = []
passed: list[str] = []


def ok(m: str) -> None:
    passed.append(m)


def warn(m: str) -> None:
    warnings.append(m)


def fail(m: str) -> None:
    errors.append(m)


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT)).replace("\\", "/")


def walk(base: Path):
    if not base.exists():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(SCAN_SUFFIXES):
                yield Path(dirpath) / fn


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


# ── 硬编码颜色棘轮 ───────────────────────────────────────────
def scan_colors(allow: tuple[str, ...]) -> tuple[dict[str, int], dict[str, int], int]:
    """返回 (每文件计数, 每种字面量出现次数, 不同色值种数)。"""
    per_file: dict[str, int] = {}
    per_value: dict[str, int] = {}
    for f in walk(FRONT_SRC):
        r = rel(f)
        if any(r == a or r.startswith(a + "/") for a in allow):
            continue
        text = read(f)
        hits = HEX_RE.findall(text) + RGB_RE.findall(text)
        if not hits:
            continue
        per_file[r] = len(hits)
        for h in hits:
            key = re.sub(r"\s+", "", h.lower())
            per_value[key] = per_value.get(key, 0) + 1
    return per_file, per_value, len(per_value)


def check_hardcoded_colors(allow: tuple[str, ...], update_baseline: bool, top: int) -> None:
    current, per_value, distinct = scan_colors(allow)
    total = sum(current.values())

    if top > 0 and current:
        print(f"  分布 top {min(top, len(current))}（硬编码颜色出现次数）：")
        for p, n in sorted(current.items(), key=lambda kv: -kv[1])[:top]:
            print(f"    {n:5d}  {p}")
        print()

    if update_baseline or not BASELINE_FILE.exists():
        BASELINE_FILE.write_text(
            json.dumps(
                {"total": total, "distinct": distinct, "per_file": dict(sorted(current.items()))},
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
        verb = "已按当前值收紧" if update_baseline else "基线缺失，已生成"
        warn(f"{verb}：硬编码颜色基线 = {total} 次 / {distinct} 种 / {len(current)} 个文件"
             f"（{BASELINE_FILE.name}）；此后任何文件新增即 FAIL。")
        return

    data = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    baseline = data.get("per_file", {})
    base_total = int(data.get("total", sum(baseline.values())))
    base_distinct = int(data.get("distinct", 0))

    worse = sorted(
        ((p, n, baseline.get(p, 0)) for p, n in current.items() if n > baseline.get(p, 0)),
        key=lambda x: -(x[1] - x[2]),
    )
    if worse:
        for p, n, b in worse:
            fail(f"新增硬编码颜色：{p} 由 {b} 次升到 {n} 次（+{n - b}；"
                 "规范：取 --ds-alias-* / --ds-comp-*，不要写字面量）")
        warn(f"基线 {base_total} → 当前 {total}。要么改用令牌变量，"
             "要么确实接受现状再跑 --update-baseline")
    elif total < base_total:
        ok(f"无新增硬编码颜色；且比基线少 {base_total - total} 次，可跑 --update-baseline 收紧")
    else:
        ok(f"无新增硬编码颜色（基线 {base_total} 次 / {len(baseline)} 个文件）")

    if distinct < base_distinct:
        warn(f"色值种类比基线少 {base_distinct - distinct} 种（收紧时一并记进基线）")
    elif distinct > base_distinct:
        warn(f"色值种类比基线多 {distinct - base_distinct} 种（{base_distinct} → {distinct}）："
             "同一文件内换色不改计数，但仍是新硬编码色，建议一并收敛")


# ── z-index 字面量棘轮（T-023：档位唯一来源是 tokens/layers.ts 的 DS_Z）──

ZINDEX_BASELINE_FILE = ROOT / "verify_zindex_baseline.json"
ZINDEX_RE = re.compile(r"z-?index\s*:\s*(-?\d+)", re.I)


def scan_zindex(allow: tuple[str, ...]) -> dict[str, int]:
    """返回 {文件: z-index 字面量处数}。"""
    per_file: dict[str, int] = {}
    for f in walk(FRONT_SRC):
        r = rel(f)
        if any(r == a or r.startswith(a + "/") for a in allow):
            continue
        hits = ZINDEX_RE.findall(read(f))
        if hits:
            per_file[r] = len(hits)
    return per_file


def check_zindex_literals(allow: tuple[str, ...], update_baseline: bool, top: int) -> None:
    current = scan_zindex(allow)
    total = sum(current.values())

    if top > 0 and current:
        print(f"  z-index 分布 top {min(top, len(current))}：")
        for p, n in sorted(current.items(), key=lambda kv: -kv[1])[:top]:
            print(f"    {n:5d}  {p}")
        print()

    if update_baseline or not ZINDEX_BASELINE_FILE.exists():
        ZINDEX_BASELINE_FILE.write_text(
            json.dumps({"total": total, "per_file": dict(sorted(current.items()))},
                       ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        verb = "已按当前值收紧" if update_baseline else "基线缺失，已生成"
        warn(f"{verb}：z-index 字面量基线 = {total} 处 / {len(current)} 个文件"
             f"（{ZINDEX_BASELINE_FILE.name}）；此后任何文件新增即 FAIL。")
        return

    data = json.loads(ZINDEX_BASELINE_FILE.read_text(encoding="utf-8"))
    baseline = data.get("per_file", {})
    base_total = int(data.get("total", sum(baseline.values())))

    worse = sorted(
        ((p, n, baseline.get(p, 0)) for p, n in current.items() if n > baseline.get(p, 0)),
        key=lambda x: -(x[1] - x[2]),
    )
    if worse:
        for p, n, b in worse:
            fail(f"新增 z-index 字面量：{p} 由 {b} 处升到 {n} 处（+{n - b}；"
                 "规范：从 tokens/layers.ts 取 DS_Z.*，不要写数字）")
        warn(f"基线 {base_total} → 当前 {total}。要么改用 DS_Z，"
             "要么确实接受现状再跑 --update-baseline")
    elif total < base_total:
        ok(f"无新增 z-index 字面量；且比基线少 {base_total - total} 处，可跑 --update-baseline 收紧")
    else:
        ok(f"无新增 z-index 字面量（基线 {base_total} 处 / {len(baseline)} 个文件）")


# ── 三层令牌自洽（static → alias → component）───────────────
def css_blocks(path: Path) -> dict[str, dict[str, str]]:
    text = COMMENT_RE.sub("", read(path))
    out: dict[str, dict[str, str]] = {}
    for m in CSS_BLOCK_RE.finditer(text):
        sel = re.sub(r"\s+", " ", m.group("sel")).strip()
        body = m.group("body")
        out[sel] = {v.group("name"): v.group("value").strip() for v in CSS_VAR_RE.finditer(body + ";")}
    return out


def ts_map(path: Path, const: str) -> dict[str, str]:
    text = read(path)
    m = re.search(r"export const " + const + r"\s*=\s*\{(?P<body>.*?)\}\s*as const;", text, re.S)
    if not m:
        return {}
    return {e.group(1): e.group(2) for e in TS_ENTRY_RE.finditer(m.group("body"))}


def diff_maps(label: str, css: dict[str, str], ts: dict[str, str]) -> None:
    if not css or not ts:
        fail(f"{label}：取不到令牌（css {len(css)} 项 / ts {len(ts)} 项）")
        return
    only_css = sorted(set(css) - set(ts))
    only_ts = sorted(set(ts) - set(css))
    differs = sorted(k for k in set(css) & set(ts) if css[k] != ts[k])
    if only_css:
        fail(f"{label}：CSS 有而 TS 无 {len(only_css)} 项（{', '.join(only_css[:5])}）")
    if only_ts:
        fail(f"{label}：TS 有而 CSS 无 {len(only_ts)} 项（{', '.join(only_ts[:5])}）")
    for k in differs[:5]:
        fail(f"{label}：值不一致 --ds-{k} CSS={css[k]!r} TS={ts[k]!r}")
    if not (only_css or only_ts or differs):
        ok(f"{label}：{len(css)} 项 CSS 与 TS 同值同键")


def check_layers() -> None:
    required = [
        "static.css", "static.ts", "alias.css", "alias.ts", "component.css", "component.ts",
        "index.css", "index.ts",
    ]
    missing = [n for n in required if not (TOKENS / n).exists()]
    if missing:
        fail(f"令牌层文件缺失：{', '.join(missing)}（预期在 {rel(TOKENS)}/）")
        return

    static_blocks = css_blocks(TOKENS / "static.css")
    alias_blocks = css_blocks(TOKENS / "alias.css")
    comp_blocks = css_blocks(TOKENS / "component.css")

    diff_maps("static 浅色层", static_blocks.get(LIGHT_SEL, {}), ts_map(TOKENS / "static.ts", "dsStatic"))
    diff_maps("static 暗色层", static_blocks.get(DARK_SEL, {}), ts_map(TOKENS / "static.ts", "dsStaticDark"))
    diff_maps("alias 浅色层", alias_blocks.get(LIGHT_SEL, {}), ts_map(TOKENS / "alias.ts", "dsAlias"))
    diff_maps("alias 暗色层", alias_blocks.get(DARK_SEL, {}), ts_map(TOKENS / "alias.ts", "dsAliasDark"))
    diff_maps("component 层", comp_blocks.get(LIGHT_SEL, {}), ts_map(TOKENS / "component.ts", "dsComponent"))

    # 分层纪律：字面量只能待在 static 层；alias 只准引用 static 层**已定义**的变量，component 只准引用 alias 层已定义的变量。
    # 不按前缀断言：层由文件 + @import 顺序表达，变量名不带层中缀。
    # 教训：曾按 var(--ds-alias-*) 前缀断言，而该前缀并不存在，导致上层全部指向空变量、检查却照样通过。
    _ref_re = re.compile(r"var\((--ds-[a-z0-9-]+)\)")
    static_names = set().union(*[set(b) for b in static_blocks.values()]) if static_blocks else set()
    alias_names = set().union(*[set(b) for b in alias_blocks.values()]) if alias_blocks else set()
    for name, blocks, lower_names, lower_label in (
        ("alias.css", alias_blocks, static_names, "static"),
        ("component.css", comp_blocks, alias_names, "alias"),
    ):
        literals = []
        unknown_ref = []
        for sel, vars_ in blocks.items():
            for k, v in vars_.items():
                if HEX_RE.search(v) or RGB_RE.search(v):
                    literals.append(f"{sel} --ds-{k}")
                    continue
                for ref in _ref_re.findall(v):
                    # css_blocks 的键不含 --ds- 前缀，引用名含前缀，比较前先归一
                    if ref[len("--ds-"):] not in lower_names:
                        unknown_ref.append(f"--ds-{k} -> var({ref})")
        if literals:
            fail(f"{name} 出现字面量色值（{', '.join(literals[:5])}）；上层只准引用下层变量")
        if unknown_ref:
            fail(f"{name} 有 {len(unknown_ref)} 处引用了 {lower_label} 层不存在的变量：{', '.join(unknown_ref[:5])}")
        if not (literals or unknown_ref):
            ok(f"{name}：{len(blocks.get(LIGHT_SEL, {}))} 项全部引用 {lower_label} 层已定义变量，无字面量")

    index_ts = read(TOKENS / "index.ts")
    for sym in ("dsStatic", "dsStaticDark", "dsAlias", "dsAliasDark", "dsComponent"):
        if not re.search(r"export\s*\{[^}]*\b" + sym + r"\b", index_ts):
            fail(f"tokens/index.ts 未导出 {sym}")
    if all(re.search(r"export\s*\{[^}]*\b" + s + r"\b", index_ts) for s in
           ("dsStatic", "dsAlias", "dsComponent")):
        ok("tokens/index.ts 已导出三层令牌（static / alias / component）")

    index_css = read(TOKENS / "index.css")
    absent = [n for n in ("static.css", "alias.css", "component.css") if n not in index_css]
    if absent:
        fail(f"tokens/index.css 未 @import：{', '.join(absent)}")
    else:
        ok("tokens/index.css 已按 static → alias → component 顺序 @import")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--update-baseline", action="store_true", help="把当前值写成新基线（收紧）")
    ap.add_argument("--allow", action="append", default=[], help="额外豁免目录（可多次或逗号分隔）")
    ap.add_argument("--top", type=int, default=10, help="打印最脏的 N 个文件，默认 10")
    args = ap.parse_args()

    allow = list(DEFAULT_ALLOW)
    for raw in args.allow:
        for part in raw.split(","):
            part = part.strip().replace("\\", "/").rstrip("/")
            if part and part not in allow:
                allow.append(part)

    print("=" * 62)
    print("视觉令牌体检 verify_style.py")
    print("=" * 62)
    print(f"  扫描 {rel(FRONT_SRC)}（{'/'.join(s.lstrip('.') for s in SCAN_SUFFIXES)}）"
          f"，豁免 {', '.join(allow)}")
    print()

    check_hardcoded_colors(tuple(allow), args.update_baseline, args.top)
    check_zindex_literals(tuple(allow), args.update_baseline, args.top)
    check_layers()

    for m in passed:
        print(f"  [OK]   {m}")
    for m in warnings:
        print(f"  [WARN] {m}")
    for m in errors:
        print(f"  [FAIL] {m}")
    print("-" * 62)
    print(f"通过 {len(passed)} · 警告 {len(warnings)} · 失败 {len(errors)}")
    if errors:
        print("结论：视觉令牌体检未通过")
        return 1
    print("结论：视觉令牌体检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
