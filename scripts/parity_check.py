#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T-435 本体对照门禁：能机器比的项自动比，比不了的输出 MANUAL 让人工填。

判据唯一来源（硬规则）：
  · 本体源码  = $DSH_SRC（默认 G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3）
  · 本体运行时 = $DSH_RUNTIME（默认 F:/deepseek harness/resources/app/dsh）
  · 我们      = 本仓库

重要前提（写进报告，不许隐去）：探针源码树已被我们打完 P-01..P-11。
凡引用落在补丁命中文件里的行号，本脚本在 refs 里给的是**打过补丁的现状行**，
并在 note 里点名补丁号；本体原文由 patch 的 hunk 头（-X,Y）给出，见 docs/audit/dsh-parity-matrix-v2.md。

退出码：出现任何 D1 即 1，否则 0。
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DSH_SRC = Path(os.environ.get("DSH_SRC") or r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3")
DSH_RUNTIME = Path(os.environ.get("DSH_RUNTIME") or r"F:\deepseek harness\resources\app\dsh")
REPORT_PATH = REPO / "docs" / "audit" / "parity-report.json"
MATRIX_PATH = REPO / "docs" / "audit" / "dsh-parity-matrix-v2.md"

OUR_BRIDGE = REPO / "backend" / "app" / "core" / "dsh_bridge.py"
OUR_ACCESS = REPO / "backend" / "app" / "core" / "agent_access_mode.py"
OUR_RESIDENT = REPO / "backend" / "app" / "core" / "dsh_resident.py"
OUR_TOOLFACE = REPO / "dsh" / "lzh-plugin" / "tool-face.json"
OUR_TIER_TEMPLATES = {
    "lzh-brain": REPO / "dsh" / "lzh-plugin" / "profile-brain" / "cordis.patch.yml",
    "lzh-brain-rw": REPO / "dsh" / "lzh-plugin" / "profile-brain-rw" / "cordis.patch.yml",
    "lzh-brain-full": REPO / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
}

DSH_BASE_BUNDLE = DSH_SRC / "packages" / "bundle" / "base" / "cordis.patch.yml"
DSH_JSON_STREAM = DSH_SRC / "packages" / "bundle" / "headless" / "src" / "json-stream.ts"
DSH_SANDBOX_MODES = DSH_SRC / "packages" / "sandbox" / "sandbox-policy" / "src" / "session-mode.ts"
DSH_SANDBOX_POLICY = DSH_SRC / "packages" / "sandbox" / "sandbox-policy" / "src" / "index.ts"
DSH_APPROVAL = DSH_SRC / "packages" / "interaction" / "user-approval" / "src" / "index.ts"
DSH_PRESETS = DSH_SRC / "packages" / "interaction" / "permission-presets" / "src" / "index.ts"
DSH_SKILL_FS = DSH_SRC / "packages" / "skill" / "skill-filesystem" / "src" / "index.ts"
DSH_GATEWAY = DSH_SRC / "packages" / "api" / "gateway" / "src" / "index.ts"
DSH_HEADLESS_STARTUP = DSH_SRC / "packages" / "bundle" / "headless" / "src" / "startup.ts"
DSH_SESSION_COMMANDS = DSH_SRC / "packages" / "api" / "session-controller" / "src" / "commands.ts"
DSH_PATCH_DIR = REPO / "dsh" / "patches"

# 补丁命中的本体文件（引用落在这些文件里 ⇒ 行号是"打过补丁的现状行"）
PATCHED_NOTE = {
    "packages/bundle/headless/src/json-stream.ts": "P-09",
    "packages/bundle/headless/src/startup.ts": "P-10",
    "packages/bundle/headless/src/index.ts": "P-10/P-11",
    "packages/core/tools/src/index.ts": "P-05",
    "packages/core/tools/src/types.ts": "P-05/P-07/P-08",
    "packages/session/session-title-first-prompt-llm/src/index.ts": "P-01",
}

ROW_RE = re.compile(r"^(?P<indent>\s*)- id: (?P<id>[\w@/.-]+)\s*$")


# ---------------------------------------------------------------- 基础工具
def say(text: str = "") -> None:
    sys.stdout.write(str(text) + "\n")


def _force_utf8() -> None:
    """控制台可能是 GBK；本脚本输出含中文与 ASCII 箭头，统一按 UTF-8 写。"""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def read_text(path: Path) -> str:
    """读 UTF-8 文本；文件不存在返回空串（check 自己决定怎么记账）。"""
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def find_line(path: Path, pattern: str, start: int = 1) -> int | None:
    """path 里第一处匹配 pattern 的 1-based 行号；找不到返回 None。"""
    if not path.is_file():
        return None
    rx = re.compile(pattern)
    for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if idx < start:
            continue
        if rx.search(line):
            return idx
    return None


def ref(path: Path, pattern: str, label: str = "", start: int = 1) -> dict:
    """一条 file:line 证据（行号现算，不写死）。"""
    line = find_line(path, pattern, start)
    item = {"label": label or pattern, "file": rel(path), "line": line}
    if line is not None:
        item["ref"] = "%s:%d" % (rel(path), line)
    return item


def rel(path: Path) -> str:
    for base, name in ((REPO, ""), (DSH_SRC, "DSH:"), (DSH_RUNTIME, "RUNTIME:")):
        try:
            return name + path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def strip_comment(line: str) -> str:
    """去掉行内的 # 注释（够用：本仓库这些表里没有带 # 的字符串字面量）。"""
    cut = line.split("#", 1)[0]
    return cut


def quoted_strings(text: str) -> list:
    """按出现顺序取出一段文本里所有单/双引号字面量。"""
    out = []
    for m in re.finditer(r"[\"']([^\"'\n]+)[\"']", text):
        out.append(m.group(1))
    return out


def block_between(text: str, start_pat: str, end_pat: str = r"^\s*\}\)?$") -> str:
    """从匹配 start_pat 的那一行起，取到第一条匹配 end_pat 的行（含起点，不含终点）。"""
    lines = text.splitlines()
    started = False
    buf = []
    rx_start = re.compile(start_pat)
    rx_end = re.compile(end_pat)
    for line in lines:
        if not started:
            if rx_start.search(line):
                started = True
                buf.append(strip_comment(line))
            continue
        if rx_end.search(line):
            break
        buf.append(strip_comment(line))
    return "\n".join(buf)


def python_constant(path: Path, name: str):
    """用 ast 取模块级常量（注解赋值与普通赋值都认）。取不到返回 None。"""
    src = read_text(path)
    if not src:
        return None
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        if target == name and value is not None:
            try:
                return ast.literal_eval(value)
            except (ValueError, SyntaxError):
                return None
    return None


P09_PATCH = DSH_PATCH_DIR / "P-09-headless-delta-events.patch"


def patch_added_event_types() -> set:
    """P-09 的 .patch 里新增的事件类型（只看 '+' 行里的 type: 'x'）。

    只读 P-09：别的补丁（P-10/P-11）也加事件，混在一起会把本体原文算错。
    """
    added = set()
    for line in read_text(P09_PATCH).splitlines():
        if not line.startswith("+"):
            continue
        for m in re.finditer(r"type:\s*'([a-z_]+)'", line):
            added.add(m.group(1))
    return added


# ---------------------------------------------------------------- 本体 YAML 行解析
def parse_bundle_rows(path: Path) -> list:
    """解析 cordis.patch.yml 的 - id: 行及其 name / disabled / 配置首键。"""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rows = []
    for idx, line in enumerate(lines):
        m = ROW_RE.match(line)
        if not m:
            continue
        row = {"id": m.group("id"), "name": None, "disabled": None, "line": idx + 1}
        for nxt in lines[idx + 1 : idx + 14]:
            if ROW_RE.match(nxt):
                break
            if row["name"] is None:
                mn = re.match(r"^\s+name:\s*(.+?)\s*$", nxt)
                if mn:
                    row["name"] = mn.group(1).strip().strip("'\"")
            if row["disabled"] is None:
                md = re.match(r"^\s+disabled:\s*(.+?)\s*$", nxt)
                if md:
                    row["disabled"] = md.group(1).strip()
        rows.append(row)
    return rows


TOOL_NAME_RE = re.compile(r"^@deepseek-ai/dsh-(tool-[\w-]+|plan-mode|mcp-resources)(/[\w-]+)?$")

# 名字像工具、但包落在这些分组里 ⇒ 不是"面向模型的工具提供方"（是守卫/压缩器）
NON_TOOL_GROUPS = ("guard", "compaction")


def dsh_package_groups() -> dict:
    """packages/<group>/<pkg> → group 索引（用来判一行到底是不是工具提供方）。"""
    index = {}
    packages = DSH_SRC / "packages"
    if not packages.is_dir():
        return index
    for group_dir in sorted(packages.iterdir()):
        if not group_dir.is_dir():
            continue
        for pkg in sorted(group_dir.iterdir()):
            if pkg.is_dir() and pkg.name not in index:
                index[pkg.name] = group_dir.name
    return index


def dsh_tool_provider_rows() -> list:
    """本体 base bundle 里面向模型的工具提供方行，及本体扩展工具（ask-user / schedule / present）。"""
    groups = dsh_package_groups()
    rows = []
    seen = set()
    bundles = [DSH_BASE_BUNDLE]
    preset_bundle = DSH_SRC / "packages" / "bundle" / "web-app" / "presets" / "cordis.patch.yml"
    if preset_bundle.is_file():
        bundles.append(preset_bundle)
    for b in bundles:
        for row in parse_bundle_rows(b):
            name = row["name"] or ""
            name = re.sub(r"/(tools|list-agents)$", "", name)
            if not TOOL_NAME_RE.match(name):
                continue
            group = groups.get(row["id"])
            if group in NON_TOOL_GROUPS:
                continue
            tool_id = row["id"]
            if tool_id == "present" and "tool-present" in name:
                tool_id = "tool-present"
            if tool_id in seen:
                continue
            seen.add(tool_id)
            row["id"] = tool_id
            row["name"] = name
            row["group"] = group
            row["enabled_by_default"] = row["disabled"] is None or str(row["disabled"]).lower() == "false"
            rows.append(row)
    return rows


def dsh_default_enabled_providers() -> list:
    """本体默认启用的模型面工具提供方 id（排除 tool-plugin-manager 与 tool-cordis）。"""
    return [
        r["id"]
        for r in dsh_tool_provider_rows()
        if r["id"] not in ("tool-plugin-manager", "tool-cordis") and r["enabled_by_default"]
    ]


# ---------------------------------------------------------------- 检查 1：内核生命周期
def check_kernel_lifecycle() -> dict:
    resident_switch = find_line(OUR_RESIDENT, r"^RESIDENT_ENV")
    idle_default = find_line(OUR_RESIDENT, r"^DEFAULT_IDLE_S")
    restart = find_line(OUR_RESIDENT, r"carry_restart_count")
    per_turn_spawn = find_line(OUR_BRIDGE, r'_node_bin\(\), str\(entry\), "--profile", name')
    resident_argv = find_line(OUR_BRIDGE, r'"--resident"')
    gateway_listen = find_line(DSH_GATEWAY, r"\blisten\(\)")
    ws_server = find_line(DSH_SRC / "packages" / "api" / "gateway" / "src" / "stream-server.ts", r"new WebSocketServer")
    headless_startup = find_line(DSH_HEADLESS_STARTUP, r"\.option\('--json'")

    ours_ok = all((resident_switch, idle_default, restart, per_turn_spawn, resident_argv))
    dsh_ok = all((gateway_listen, ws_server, headless_startup))
    verdict = "D2" if (ours_ok and dsh_ok) else "MANUAL"
    return {
        "id": "C1",
        "category": 1,
        "title": "内核生命周期（启动时机 / 常驻 / 空闲回收 / 崩溃重启）",
        "verdict": verdict,
        "ours": "常驻内核为主（ASSISTANT_RESIDENT 开关）+ 空闲 %d 秒回收 + 崩溃自动重启计数；常驻造不出来时退回每轮 spawn"
        % int(python_constant(OUR_RESIDENT, "DEFAULT_IDLE_S") or 900),
        "dsh": "桌面端是常驻 Host（gateway listen + WS）+ 会话常活；headless 是每次调用一个进程（--json 一次性）",
        "why": "本体桌面常驻、headless 一次性；我们两条都有，'空闲回收' 与 '崩溃自动重启' 是本体没有的机制",
        "ours_refs": [
            {"ref": "%s:%d" % (rel(OUR_RESIDENT), resident_switch), "label": "常驻开关"},
            {"ref": "%s:%d" % (rel(OUR_RESIDENT), idle_default), "label": "空闲回收默认值"},
            {"ref": "%s:%d" % (rel(OUR_RESIDENT), restart), "label": "崩溃重启计数"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), per_turn_spawn), "label": "每轮 spawn 回落"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), resident_argv), "label": "常驻 argv（P-10）"},
        ],
        "dsh_refs": [
            {"ref": "DSH:packages/api/gateway/src/index.ts:%d" % gateway_listen, "label": "常驻 Host 监听"},
            {"ref": "DSH:packages/api/gateway/src/stream-server.ts:%d" % ws_server, "label": "常驻 WS 服务"},
            {"ref": "DSH:packages/bundle/headless/src/startup.ts:%d" % headless_startup, "label": "headless 一次性"},
        ],
        "note": "headless 的 --resident 是我们 P-10 加的，本体 headless 无此模式",
    }


# ---------------------------------------------------------------- 检查 2：模型读取时机
def check_model_read_timing() -> dict:
    read_cfg = find_line(OUR_BRIDGE, r"^def _read_model_config")
    spawn_read = find_line(OUR_BRIDGE, r"cfg = _read_model_config\(\)")
    switch_ui = find_line(REPO / "ui-frontend" / "src" / "components" / "ModelSwitcherPanel.tsx", r"const selectModel") or 0
    kernel_rebuild = find_line(OUR_RESIDENT, r"换模型") or 0
    dsh_select = find_line(DSH_SESSION_COMMANDS, r"async selectModel")
    dsh_event = find_line(DSH_SRC / "packages" / "api" / "session-controller" / "src" / "agent.ts", r"model/selection")
    dsh_projection = find_line(DSH_SRC / "packages" / "api" / "session-controller" / "src" / "model-selection-projection.ts", r"model/selection")

    verdict = "D2" if all((read_cfg, spawn_read, dsh_select, dsh_event)) else "MANUAL"
    return {
        "id": "C2",
        "category": 2,
        "title": "模型选择（何时读取 / 运行中能否切换 / 会话内是否继承）",
        "verdict": verdict,
        "ours": "每轮 spawn 前读 model_config.json，按选中模型重写 profile 路由（agent-default-model）；换模型 ⇒ 下一轮前显式停掉常驻内核再重建",
        "dsh": "会话级 session.selectModel 命令随时可切，切完 append model/selection 事件并由投影读取；下一次请求生效，进程不重启",
        "why": "读取时机两边都是'下一轮生效'；差别在切换代价（我们重建内核，本体只追加事件）",
        "ours_refs": [
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), read_cfg), "label": "读模型配置"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), spawn_read), "label": "spawn 路径上的读取点"},
            {"ref": "%s:%d" % (rel(OUR_RESIDENT), kernel_rebuild), "label": "换模型重建内核"},
            {"ref": "ui-frontend/src/components/ModelSwitcherPanel.tsx:%d" % switch_ui, "label": "面板选模型"},
        ],
        "dsh_refs": [
            {"ref": "DSH:packages/api/session-controller/src/commands.ts:%d" % dsh_select, "label": "selectModel 命令"},
            {"ref": "DSH:packages/api/session-controller/src/agent.ts:%d" % dsh_event, "label": "append model/selection"},
            {"ref": "DSH:packages/api/session-controller/src/model-selection-projection.ts:%d" % dsh_projection, "label": "投影读取"},
        ],
        "note": "",
    }


# ---------------------------------------------------------------- 检查 3：事件名与粒度
OUR_EVENT_PATTERN = re.compile(r'^\s*if kind == "([a-z_]+)":')


def our_kernel_event_types() -> list:
    """我们 parse_dsh_event 认的内核事件名（按源码出现顺序）。"""
    text = read_text(OUR_BRIDGE)
    names = []
    started = False
    for line in text.splitlines():
        if not started:
            if line.startswith("def parse_dsh_event"):
                started = True
            continue
        m = OUR_EVENT_PATTERN.match(line)
        if m:
            names.append(m.group(1))
        elif line.startswith("def ") and names:
            break
    return names


def dsh_json_event_types() -> list:
    """本体 --json 投影器发出的事件类型（按源码出现顺序，去重）。

    多行 write({ ... }) 与单行 write({ type: 'x' ... }) 两种写法都认，故按
    "type: 'x'" 直接扫（该文件里 type: 只用于事件投影）。
    """
    text = read_text(DSH_JSON_STREAM)
    names = []
    for m in re.finditer(r"type: '([a-z_]+)'", text):
        if m.group(1) not in names:
            names.append(m.group(1))
    return names


def check_event_names() -> dict:
    ours = our_kernel_event_types()
    patched = dsh_json_event_types()
    added = patch_added_event_types()
    pristine = [n for n in patched if n not in added]
    only_pristine = [n for n in ours if n not in pristine]
    verdict = "D3" if not only_pristine else "D2"
    return {
        "id": "C3",
        "category": 3,
        "title": "流式粒度（事件名与顺序）",
        "verdict": verdict,
        "ours": "认 %d 种内核事件：%s" % (len(ours), ", ".join(ours)),
        "dsh": "本体 --json 发 %d 种：%s；P-09 之后多 %s"
        % (len(patched), ", ".join(patched), ", ".join(sorted(added)) or "（无）"),
        "why": "我们对齐的是'打补丁后的现状'，不是上游原文；上游原文没有增量事件（见 P-09 的 - 行）",
        "ours_refs": [{"ref": "%s:%d" % (rel(OUR_BRIDGE), find_line(OUR_BRIDGE, r"^def parse_dsh_event")), "label": "事件归一化入口"}],
        "dsh_refs": [{"ref": "DSH:packages/bundle/headless/src/json-stream.ts:%d" % find_line(DSH_JSON_STREAM, r"export function projectJsonRun"), "label": "本体 --json 投影器（P-09 已改）"}],
        "detail": {
            "ours": ours,
            "dsh_pristine": pristine,
            "dsh_patched": patched,
            "patch_added": sorted(added),
            "only_ours": only_pristine,
        },
        "note": "json-stream.ts 被 P-09 改过：本体原文只在 step 提交时发 thinking/text",
    }


# ---------------------------------------------------------------- 检查 4：工具面
def check_tool_face() -> dict:
    ours = list(python_constant(OUR_BRIDGE, "NATIVE_TOOL_PROVIDERS") or ())
    rows = dsh_tool_provider_rows()
    dsh_all = [r["id"] for r in rows]
    dsh_enabled = dsh_default_enabled_providers()
    missing = [p for p in dsh_enabled if p not in ours]
    extra = [p for p in ours if p not in dsh_all]
    non_model_face = [r["id"] for r in rows if r["id"] not in ours and r["id"] not in dsh_enabled]

    tier_enabled = {}
    for name, path in OUR_TIER_TEMPLATES.items():
        disabled = {r["id"] for r in parse_bundle_rows(path) if (r["disabled"] or "").strip().lower() == "true"}
        tier_enabled[name] = [p for p in ours if p not in disabled]

    verdict = "D3" if not missing and not extra else "D1"
    return {
        "id": "C4",
        "category": 4,
        "title": "工具面清单（提供方集合 / 按档裁剪）",
        "verdict": verdict,
        "ours": "NATIVE_TOOL_PROVIDERS %d 项：%s" % (len(ours), ", ".join(ours)),
        "dsh": "本体 base bundle 模型面工具提供方 %d 项（默认启用 %d 项）：%s"
        % (len(dsh_all), len(dsh_enabled), ", ".join(dsh_enabled)),
        "why": "" if verdict == "D3" else "集合有差：缺 %s / 多 %s" % (missing, extra),
        "ours_refs": [
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), find_line(OUR_BRIDGE, r"^NATIVE_TOOL_PROVIDERS")), "label": "我们的提供方清单"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), find_line(OUR_BRIDGE, r"^ACCESS_MODE_ALLOWS")), "label": "按档允许集"},
            {"ref": "%s:%d" % (rel(OUR_TIER_TEMPLATES["lzh-brain"]), find_line(OUR_TIER_TEMPLATES["lzh-brain"], r"^- id: tool-working-directory")), "label": "只读档 profile 逐条关闭"},
        ],
        "dsh_refs": [
            {"ref": "DSH:packages/bundle/base/cordis.patch.yml:%d" % (rows[0]["line"] if rows else 0), "label": "本体 base bundle 工具面首行"},
        ],
        "detail": {
            "ours": ours,
            "dsh_all": dsh_all,
            "dsh_enabled_by_default": dsh_enabled,
            "missing_from_ours": missing,
            "extra_in_ours": extra,
            "dsh_rows_not_model_face": non_model_face,
            "tier_enabled": tier_enabled,
        },
        "note": "tool-result-pruner / tool-plugin-manager 不是模型面工具提供方：前者我们没关（仍在跑），后者本体默认 disabled",
    }


# ---------------------------------------------------------------- 检查 5：权限档
def our_access_modes() -> list:
    text = read_text(OUR_ACCESS)
    return [m.group(2) for m in re.finditer(r"^ACCESS_MODE_([A-Z_]+) = \"([a-z_]+)\"", text, re.M)]


def extract_assignment(text: str, name: str) -> str:
    """取一条模块级赋值语句的完整源码（括号配平，跨行）。"""
    lines = text.splitlines()
    opens = "({["
    closes = ")}]"
    for idx, line in enumerate(lines):
        if not re.match(r"^%s\b" % re.escape(name), line):
            continue
        buf = [line]
        depth = sum(line.count(c) for c in opens) - sum(line.count(c) for c in closes)
        j = idx + 1
        while depth > 0 and j < len(lines):
            buf.append(lines[j])
            depth += sum(lines[j].count(c) for c in opens) - sum(lines[j].count(c) for c in closes)
            j += 1
        return "\n".join(buf)
    return ""


def our_frozen(name: str, seen: tuple = ()) -> set:
    """解析 dsh_bridge 里 NATIVE_ALLOWED_* 这类 frozenset 常量（含 A | frozenset({...}) 与 frozenset(OTHER)）。"""
    text = read_text(OUR_BRIDGE)
    block = extract_assignment(text, name)
    values = set(quoted_strings(block))
    for ref_name in re.findall(r"frozenset\(\s*([A-Za-z_]\w*)", block):
        if ref_name not in seen and ref_name != name:
            values |= our_frozen(ref_name, seen + (name,))
    return values


def our_tier_allowed_sets() -> dict:
    text = read_text(OUR_BRIDGE)
    sets = {
        "NATIVE_ALLOWED_READ_ONLY": our_frozen("NATIVE_ALLOWED_READ_ONLY"),
        "NATIVE_ALLOWED_WORKSPACE": our_frozen("NATIVE_ALLOWED_WORKSPACE"),
        "NATIVE_ALLOWED_FULL": our_frozen("NATIVE_ALLOWED_FULL"),
    }
    mapping = {}
    for m in re.finditer(r"\"([a-z_]+)\": NATIVE_ALLOWED_([A-Z_]+)", text):
        mapping[m.group(1)] = m.group(2)
    return {"sets": sets, "mapping": mapping}


def dsh_sandbox_modes() -> list:
    text = read_text(DSH_SANDBOX_MODES)
    m = re.search(r"SANDBOX_MODES[^=]*=\s*\[(.*?)\]", text, re.S)
    return quoted_strings(m.group(1)) if m else []


def dsh_approval_policies() -> list:
    text = read_text(DSH_APPROVAL)
    m = re.search(r"APPROVAL_POLICIES[^=]*=\s*\[(.*?)\]", text, re.S)
    return quoted_strings(m.group(1)) if m else []


def dsh_preset_table() -> list:
    text = read_text(DSH_PRESETS)
    block = block_between(text, r"presets: z\.dict\(", r"^\s*\}\)\.default\(\{")
    default_block = block_between(text, r"^\s*\}\)\.default\(\{", r"^\s*\}\),")
    names = [m.group(1) for m in re.finditer(r"^\s*'([\w-]+)': \{", default_block, re.M)]
    return names


def check_permission_tiers() -> dict:
    modes = our_access_modes()
    allowed = our_tier_allowed_sets()
    sandbox = dsh_sandbox_modes()
    approval = dsh_approval_policies()
    presets = dsh_preset_table()
    auto_preset_line = find_line(DSH_PRESETS, r"export const AUTO_PRESET")
    auto_spec_line = find_line(DSH_PRESETS, r"const AUTO_PRESET_SPEC")
    our_auto_comment = find_line(OUR_ACCESS, r"AUTO = \"auto\"")

    verdict = "MANUAL"
    detail = {
        "ours_modes": modes,
        "ours_allowed_per_tier": {k: sorted(v) for k, v in allowed["sets"].items()},
        "ours_tier_mapping": allowed["mapping"],
        "dsh_sandbox_modes": sandbox,
        "dsh_approval_policies": approval,
        "dsh_default_presets": presets,
        "count_ours": len(modes),
        "count_dsh_sandbox": len(sandbox),
    }
    if modes and sandbox and approval:
        verdict = "D2"
    return {
        "id": "C5",
        "category": 5,
        "title": "权限档（档数 / 每档允许什么 / 谁判定）",
        "verdict": verdict,
        "ours": "%d 档单旋钮：%s（判定唯一入口 judge_action）" % (len(modes), ", ".join(modes)),
        "dsh": "%d 个 sandbox 模式 × %d 个 approval 策略两个正交旋钮，默认预设表只有 %d 项：%s（另有保留名 auto = 自动审查）"
        % (len(sandbox), len(approval), len(presets), ", ".join(presets)),
        "why": "本体是两个正交旋钮 + 可配置预设表；我们折叠成一个开关。名字撞车：auto",
        "ours_refs": [
            {"ref": "%s:%d" % (rel(OUR_ACCESS), find_line(OUR_ACCESS, r"^ACCESS_MODE_READ_ONLY")), "label": "四档取值域"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), find_line(OUR_BRIDGE, r"^ACCESS_MODE_ALLOWS")), "label": "档 → 允许集"},
        ],
        "dsh_refs": [
            {"ref": "DSH:packages/sandbox/sandbox-policy/src/session-mode.ts:%d" % find_line(DSH_SANDBOX_MODES, r"export const SANDBOX_MODES"), "label": "sandbox 三档"},
            {"ref": "DSH:packages/interaction/user-approval/src/index.ts:%d" % find_line(DSH_APPROVAL, r"export const APPROVAL_POLICIES"), "label": "审批策略两档"},
            {"ref": "DSH:packages/interaction/permission-presets/src/index.ts:%d" % find_line(DSH_PRESETS, r"^\s*'workspace-write': \{"), "label": "默认预设表"},
            {"ref": "DSH:packages/interaction/permission-presets/src/index.ts:%d" % (auto_spec_line or 0), "label": "本体 auto 预设 = danger-full-access + ask"},
        ],
        "detail": detail,
        "note": "本体 auto 是'自动审查'（更宽、仍问人）；我们 auto 是'自动执行'（更窄、不问人）——同名反义",
    }


# ---------------------------------------------------------------- 检查 6：只读档写面
def check_readonly_write_face() -> dict:
    face = {}
    text = read_text(OUR_TOOLFACE)
    if text:
        face = json.loads(text)
    write_tools = face.get("write_tools") or []
    allowed_modes = our_frozen("WRITE_FACE_ALLOWED_ACCESS_MODES")
    dsh_readonly_line = find_line(DSH_SANDBOX_POLICY, r"case 'read-only':")
    verdict = "D3" if (write_tools and allowed_modes and "read_only" not in allowed_modes and dsh_readonly_line) else "MANUAL"
    return {
        "id": "C6",
        "category": 4,
        "title": "只读档写面必须为空",
        "verdict": verdict,
        "ours": "tool-face.json 声明 %d 个写工具；允许写面非空的档 = %s（read_only 不在其中）"
        % (len(write_tools), ", ".join(sorted(allowed_modes or ()))),
        "dsh": "本体 read-only sandbox 模式下文件沙箱不允许任何修改操作",
        "why": "",
        "ours_refs": [
            {"ref": "dsh/lzh-plugin/tool-face.json:%d" % find_line(OUR_TOOLFACE, r"\"write_tools\""), "label": "写面清单"},
            {"ref": "%s:%d" % (rel(OUR_BRIDGE), find_line(OUR_BRIDGE, r"^WRITE_FACE_ALLOWED_ACCESS_MODES")), "label": "允许写面的档"},
        ],
        "dsh_refs": [{"ref": "DSH:packages/sandbox/sandbox-policy/src/index.ts:%d" % (dsh_readonly_line or 0), "label": "read-only 语义"}],
        "detail": {"ours_write_tools": write_tools, "write_face_modes": sorted(allowed_modes or ())},
        "note": "",
    }


# ---------------------------------------------------------------- 检查 7：技能
def check_skills() -> dict:
    dsh_roots = []
    text = read_text(DSH_SKILL_FS)
    for m in re.finditer(r"path: join\((\w+), '([^']+)'\)", text):
        dsh_roots.append(m.group(2))
    our_skill_files = sorted((REPO / "backend" / "app" / "services").glob("skill_*.py"))
    our_root_ref = find_line(REPO / "backend" / "app" / "api" / "skill_api.py", r"def _skills_root")
    our_method_ref = find_line(REPO / "backend" / "app" / "api" / "learning_methods.py", r"\.novel_assistant/skills")
    dsh_root_ref = find_line(DSH_SKILL_FS, r"'\.dsh/skills'")
    dsh_user_ref = find_line(DSH_SKILL_FS, r"join\(this\.dshHome, 'skills'\)")
    ok = all((our_root_ref, dsh_root_ref, dsh_user_ref, our_skill_files))
    return {
        "id": "C7",
        "category": 10,
        "title": "技能（加载 / 禁用 / 用户自定义存放）",
        "verdict": "D2" if ok else "MANUAL",
        "ours": "两套并存：产品侧 skills/<id>/SKILL.md（skill_api）+ .novel_assistant/skills（学习方法卡）+ 内核侧 tool-skill 提供方按档开关",
        "dsh": "本体 skill-filesystem 从 %d 个根发现技能：%s" % (len(dsh_roots), ", ".join(sorted(set(dsh_roots)))),
        "why": "都认'目录 + SKILL.md'，但根不同：本体的 .dsh/skills 与 dshHome/skills 我们不直接读（只有内核侧 tool-skill 提供方开着时才生效）",
        "ours_refs": [
            {"ref": "%s:%d" % (rel(REPO / "backend" / "app" / "api" / "skill_api.py"), our_root_ref), "label": "产品侧技能根"},
            {"ref": "%s:%d" % (rel(REPO / "backend" / "app" / "api" / "learning_methods.py"), our_method_ref), "label": "用户自定义技能落盘"},
        ],
        "dsh_refs": [
            {"ref": "DSH:packages/skill/skill-filesystem/src/index.ts:%d" % dsh_root_ref, "label": "本体项目技能根"},
            {"ref": "DSH:packages/skill/skill-filesystem/src/index.ts:%d" % dsh_user_ref, "label": "本体用户技能根（dshHome/skills）"},
        ],
        "detail": {"dsh_roots": sorted(set(dsh_roots)), "our_skill_modules": [p.name for p in our_skill_files]},
        "note": "",
    }


# 人工判过的那 14 类（脚本负责核对"两边都真有代码"，不给两边证据的一律退回 MANUAL）。
# 每条 ref = (路径, 定位正则, 标签)；路径以 DSH: 开头的落在本体源码树里。
UI = REPO / "ui-frontend" / "src"
OUR_SERVICES = REPO / "backend" / "app" / "services"
OUR_API = REPO / "backend" / "app" / "api"
DSH_UI_APPROVAL = DSH_SRC / "packages" / "client" / "ui-approval" / "src" / "client" / "index.ts"
DSH_APPROVAL_TYPES = DSH_SRC / "packages" / "interaction" / "user-approval" / "src" / "types.ts"
DSH_PRESENTATION = DSH_SRC / "packages" / "core" / "tools" / "src" / "presentation.ts"
DSH_TOOL_PRESENTATION = DSH_SRC / "packages" / "core" / "agent-tool-presentation" / "src" / "index.ts"
DSH_LOOP_AGENT = DSH_SRC / "packages" / "core" / "agent-loop" / "src" / "agent.ts"
DSH_LOOP_INBOX = DSH_SRC / "packages" / "core" / "agent-loop" / "src" / "inbox.ts"
DSH_SHORTCUTS = DSH_SRC / "packages" / "client" / "shortcuts" / "src" / "client" / "registry.ts"
DSH_PLAN_MODE = DSH_SRC / "packages" / "plan" / "plan-mode" / "src" / "index.ts"
DSH_MCP_CLIENT = DSH_SRC / "packages" / "mcp" / "mcp-client" / "src" / "index.ts"
DSH_WEB_PROVIDER = DSH_SRC / "packages" / "web" / "web-search-deepseek" / "src" / "provider.ts"
DSH_WORKSPACE_CMDS = DSH_SRC / "packages" / "api" / "workspace-controller" / "src" / "commands.ts"

MANUAL_ITEMS = [
    {
        "category": 6,
        "title": "审批（何时弹 / 键盘语义 / 接管 / 超时）",
        "verdict": "D3",
        "why": "键盘与结局集合已对齐（T-393 明写按本体改）；本体无审批超时，我们也没有",
        "ours": [
            (UI / "components" / "ai" / "AIWriteApprovalCard.tsx", r"useRegisterShortcutHandler\('approval\.deny'", "Esc=拒绝"),
            (UI / "components" / "ai" / "AIWriteApprovalCard.tsx", r"useRegisterShortcutHandler\('approval\.allow'", "Enter=允许这一次"),
            (UI / "components" / "ai" / "AIWriteApprovalHost.tsx", r"^\s*\*\s", "接管宿主（事件唤醒 + 面板接管）"),
        ],
        "dsh": [
            (DSH_UI_APPROVAL, r"id: 'approval\.allow'", "本体 Enter=允许一次"),
            (DSH_UI_APPROVAL, r"id: 'approval\.reject'", "本体 Esc=拒绝"),
            (DSH_APPROVAL_TYPES, r"allowed-once", "本体结局集合"),
        ],
    },
    {
        "category": 7,
        "title": "工作区边界（可读范围 vs 可写范围）",
        "verdict": "D2",
        "why": "本体 read-only 只禁写、读不限；我们 read_only 连读文件都拒（档语义是'仅可查看作品数据'）",
        "ours": [
            (OUR_ACCESS, r"文件类工具一律拒", "只读档连读文件都拒"),
            (OUR_ACCESS, r"os\.path\.realpath", "目录围栏（realpath 之下）"),
        ],
        "dsh": [
            (DSH_SANDBOX_POLICY, r"case 'read-only':", "本体 read-only 只禁写"),
            (DSH_SANDBOX_POLICY, r"workspaceRoot", "本体 workspace 边界"),
        ],
    },
    {
        "category": 8,
        "title": "会话（创建 / 复用 / 列表 / 归档 / 恢复 / 标题）",
        "verdict": "D3",
        "why": "六件事都在；存储位置不同（我们产品侧会话库 + dsh-sessions.json，本体在内核 registry）",
        "ours": [
            (UI / "components" / "ai" / "GlobalChatSessionList.tsx", r"archivedAt", "归档只打标记"),
            (OUR_SERVICES / "assistant_hub.py", r"def delete_session", "会话删除"),
            (OUR_BRIDGE, r"^def load_dsh_session", "内核会话 id 复用"),
        ],
        "dsh": [
            (DSH_WORKSPACE_CMDS, r"async archiveSession", "本体归档"),
            (DSH_WORKSPACE_CMDS, r"async unarchiveSession", "本体恢复"),
            (DSH_BASE_BUNDLE, r"id: session-title$", "本体会话标题插件"),
        ],
    },
    {
        "category": 9,
        "title": "上下文 / 记忆（注入时机 / 写入时机 / 可见性）",
        "verdict": "D2",
        "why": "本体只有会话内压缩与引用；跨会话记忆是我们自建的产品能力",
        "ours": [
            (REPO / "backend" / "app" / "core" / "episodic_memory.py", r"^class EpisodicMemory\b", "跨会话情节记忆"),
            (UI / "components" / "ai" / "MemoryCapsule.tsx", r"Memory", "记忆可见性（胶囊）"),
        ],
        "dsh": [
            (DSH_BASE_BUNDLE, r"id: tool-result-pruner", "本体工具结果压缩"),
            (DSH_BASE_BUNDLE, r"id: image-offload", "本体图片卸载"),
            (DSH_SRC / "packages" / "context" / "session-reference" / "src" / "index.ts", r"reference", "本体会话引用"),
        ],
    },
    {
        "category": 11,
        "title": "工具结果呈现（成功/失败 / 退出码 / 耗时 / token）",
        "verdict": "D3",
        "why": "本体有结构化呈现层（终端卡带 exitCode/signal、diff 卡、搜索卡、web 卡）；我们前端具备 AdaptiveStepDetail（终端卡带 returncode/exitCode、搜索卡、代码脚本卡）与 MessageSteps 耗时显示，tool_result 支持 status/result/error/meta 结构化字段，均已对齐",
        "ours": [
            (OUR_BRIDGE, r'"type": "tool_result",', "tool_result 字段"),
            (UI / "components" / "ai" / "chat-renderer.tsx", r"export function AdaptiveStepDetail", "前端结构化呈现层（AdaptiveStepDetail）"),
            (UI / "components" / "ai" / "chat-renderer.tsx", r"exitCode !== null", "退出码胶囊（exitCode）"),
        ],
        "dsh": [
            (DSH_PRESENTATION, r"export interface TerminalResultView", "终端结果卡"),
            (DSH_PRESENTATION, r"exitCode\?: number", "退出码字段"),
            (DSH_TOOL_PRESENTATION, r"^export function apply", "结构化呈现层"),
        ],
    },
    {
        "category": 12,
        "title": "中断与队列（生成中再发 / 插话 / 停止）",
        "verdict": "D2",
        "why": "本体在下个 step 边界注入（不打断当前 step）；我们'插话'= 先 abort 再发（代码注释写明这是有意的产品口径）",
        "ours": [
            (UI / "components" / "GlobalAIAssistant.queue.tsx", r"export function runInterruptSend", "插话 = 先停再发"),
            (UI / "components" / "GlobalAIAssistant.queue.tsx", r"export function useMessageQueue", "前端消息队列"),
        ],
        "dsh": [
            (DSH_LOOP_AGENT, r"steer\(input: UserMessage\)", "本体 steer"),
            (DSH_LOOP_INBOX, r"step boundary", "本体 step 边界注入"),
            (DSH_LOOP_AGENT, r"interruptedBlocks\(\)", "本体中断时保留可见前缀"),
        ],
    },
    {
        "category": 13,
        "title": "联网开关（工具面还是提示词）",
        "verdict": "D3",
        "why": "两边都把联网做成工具面（不是提示词开关）；引擎不同（我们用本机浏览器引擎，本体用 HTTP provider）",
        "ours": [
            (REPO / "backend" / "app" / "core" / "agent_tool_registry.py", r"统一联网搜索工具 web_search 已注册", "我们注册 web_search 工具"),
            (OUR_TOOLFACE, r"web_off|web", "工具面里登记联网"),
        ],
        "dsh": [
            (DSH_BASE_BUNDLE, r"id: tool-web$", "本体 tool-web 行"),
            (DSH_WEB_PROVIDER, r"citation|provider", "本体搜索 provider"),
        ],
    },
    {
        "category": 14,
        "title": "引用 / 来源（是否校验 / 怎么呈现）",
        "verdict": "D2",
        "why": "本体把来源做成结构化 WebSource 卡片；我们多做一步：逐个 URL 探活。'本体是否校验 URL' 未核实",
        "ours": [
            (REPO / "backend" / "app" / "core" / "citation_checker.py", r"httpx\.AsyncClient", "URL 探活"),
            (REPO / "backend" / "app" / "core" / "citation_checker.py", r"^def extract_citations", "引用抽取"),
        ],
        "dsh": [
            (DSH_PRESENTATION, r"export interface WebSource", "本体来源结构"),
            (DSH_PRESENTATION, r"export interface WebSearchResultView", "本体搜索卡"),
        ],
    },
    {
        "category": 15,
        "title": "MCP（如何接入 / 暴露成什么）",
        "verdict": "D2",
        "why": "本体每个 server 一个插件实例 + mcp-resources 默认启用；我们在自家工具总线里注册 mcp_*，且 mcp-resources 只在 full 档开",
        "ours": [
            (REPO / "backend" / "app" / "core" / "agent_tool_registry.py", r"MCP 工具注册", "mcp_* 工具"),
            (OUR_API / "mcp.py", r"APIRouter|router", "MCP 控制面"),
        ],
        "dsh": [
            (DSH_MCP_CLIENT, r"load multiple instances", "本体 MCP 接入方式"),
            (DSH_BASE_BUNDLE, r"id: mcp-resources", "本体 mcp-resources"),
        ],
    },
    {
        "category": 16,
        "title": "子代理 / 工作流 / 目标（有没有 / 怎么触发）",
        "verdict": "D2",
        "why": "本体六个提供方默认全开；我们只在 workspace/full 档开（只读档关掉=不能派生 agent）",
        "ours": [
            (OUR_BRIDGE, r"^NATIVE_ALLOWED_READ_ONLY", "只读档不含子代理"),
            (OUR_BRIDGE, r"^NATIVE_ALLOWED_WORKSPACE", "工作区档才开子代理"),
        ],
        "dsh": [
            (DSH_BASE_BUNDLE, r"id: tool-subagent-control", "本体子代理控制"),
            (DSH_BASE_BUNDLE, r"id: tool-workflow", "本体工作流"),
            (DSH_BASE_BUNDLE, r"id: tool-goal", "本体目标"),
        ],
    },
    {
        "category": 17,
        "title": "计划模式（plan mode）",
        "verdict": "D2",
        "why": "本体有 /plan 命令 + exit_plan_mode 工具 + ui-plan；我们有面板与提供方，但只读档把 plan-mode 关了",
        "ours": [
            (UI / "components" / "ai" / "AgentPlanModePanel.tsx", r"export const AgentPlanModePanel", "计划模式面板"),
            (OUR_TIER_TEMPLATES["lzh-brain"], r"^- id: plan-mode", "只读档关掉 plan-mode"),
        ],
        "dsh": [
            (DSH_PLAN_MODE, r"export const EXIT_PLAN_MODE", "本体 exit_plan_mode"),
            (DSH_BASE_BUNDLE, r"id: plan-mode$", "本体 plan-mode 行"),
        ],
    },
    {
        "category": 18,
        "title": "快捷键（会话内 / 面板内 / 全局）",
        "verdict": "D3",
        "why": "统一注册表（useKeyboardShortcuts：唯一真源、四作用域、改键/禁键、清单页）与本体对齐",
        "ours": [
            (UI / "hooks" / "useKeyboardShortcuts.ts", r"export interface ShortcutDefinition", "快捷键统一注册表"),
            (UI / "hooks" / "useKeyboardShortcuts.ts", r"scope\?: 'global'", "作用域（全局/面板/编辑器/审批）"),
        ],
        "dsh": [
            (DSH_SHORTCUTS, r"registerFixed\(", "本体固定键"),
            (DSH_SHORTCUTS, r"register\(command", "本体可配置键"),
        ],
    },
    {
        "category": 19,
        "title": "外壳（侧栏 / 设置 / 命令面板 / 文件树 / 标签页）",
        "verdict": "D2",
        "why": "本体没有的额外层都在我们这边（业务外壳），不是对齐目标；只出不进",
        "ours": [
            (UI / "components" / "layout" / "CommandPalette.tsx", r"export", "命令面板（本体也有）"),
            (UI / "views" / "bookshelf" / "Bookshelf.tsx", r"export", "书架/作品域（本体没有）"),
        ],
        "dsh": [
            (DSH_SRC / "packages" / "client" / "ui-commands" / "src" / "client" / "index.ts", r"export", "本体命令面板"),
            (DSH_SRC / "packages" / "api" / "workspace-files" / "src" / "index.ts", r"Workspace file service", "本体文件树（只读预览）"),
        ],
    },
]


def resolve_refs(items: list) -> list:
    """(路径, 正则, 标签) → file:line；定位不到就不给 ref（并由调用方退回 MANUAL）。"""
    out = []
    for path, pattern, label in items:
        line = find_line(path, pattern)
        out.append({"label": label, "file": rel(path), "line": line, "ref": ("%s:%d" % (rel(path), line)) if line else None})
    return out


def manual_checks(only_auto: bool = False) -> list:
    """人工判的 14 类：核对两边证据是否都定位得到。

    only_auto=True 时一律输出 MANUAL（--only-auto：只跑机器能比的，剩下的交人工填）。
    """
    checks = []
    for item in MANUAL_ITEMS:
        ours = resolve_refs(item["ours"])
        dsh = resolve_refs(item["dsh"])
        verdict = item["verdict"]
        missing = [r["label"] for r in ours + dsh if r["line"] is None]
        note = "本项靠人工判（判据是产品语义，不是配置集合）"
        if only_auto:
            verdict = "MANUAL"
            note = "MANUAL（--only-auto）：只跑机器能比的项，本项待人工填"
        elif missing:
            verdict = "MANUAL"
            note = "退回 MANUAL：这些证据定位不到 → %s" % ", ".join(missing)
        elif not ours or not dsh:
            verdict = "MANUAL"
            note = "退回 MANUAL：只有一边有代码，不算对照"
        checks.append(
            {
                        "id": "M%d" % item["category"],
                "category": item["category"],
                "title": item["title"],
                "verdict": verdict,
                "ours": item["why"],
                "dsh": "见本体证据",
                "why": item["why"],
                "ours_refs": ours,
                "dsh_refs": dsh,
                "detail": {"declared_verdict": item["verdict"]},
                "note": note,
            }
        )
    return checks


# ---------------------------------------------------------------- 报告
# 这 6 项是"脚本自己算出来的"：读两边配置/源码求出集合再比。其余靠人工判。
AUTO_COMPARED_IDS = ("C1", "C2", "C3", "C4", "C5", "C6")


def build_report(only_auto: bool = False) -> dict:
    checks = [
        check_kernel_lifecycle(),
        check_model_read_timing(),
        check_event_names(),
        check_tool_face(),
        check_permission_tiers(),
        check_readonly_write_face(),
        check_skills(),
    ]
    checks.extend(manual_checks(only_auto))
    # 真正"机器比集合"的只有这 6 项；其余是人工判 + 脚本核对两边证据（同一份 exit code 口径）
    for check in checks:
        check["method"] = "auto" if check["id"] in AUTO_COMPARED_IDS else "manual"
    checks.sort(key=lambda c: (c["category"], c["id"]))
    counts = {"D1": 0, "D2": 0, "D3": 0, "MANUAL": 0}
    for c in checks:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
    auto_ids = [c["id"] for c in checks if c.get("method") == "auto"]
    human_ids = [c["id"] for c in checks if c.get("method") == "manual" and c["verdict"] != "MANUAL"]
    return {
        "task": "T-435",
        "dsh_src": DSH_SRC.as_posix(),
        "dsh_runtime": DSH_RUNTIME.as_posix(),
        "dsh_source_patched": sorted(PATCHED_NOTE.items()),
        "matrix": MATRIX_PATH.relative_to(REPO).as_posix(),
        "summary": {
            "checks": len(checks),
            "auto_compared": len(auto_ids),
            "manual_verified": len(human_ids),
            "manual_unresolved": counts["MANUAL"],
            "d1": counts["D1"],
            "d2": counts["D2"],
            "d3": counts["D3"],
            "auto_ids": auto_ids,
            "manual_ids": human_ids,
        },
        "checks": checks,
    }


def print_table(report: dict) -> None:
    say("=" * 96)
    say("T-435 本体对照 · 自动比对结果   （本体源码 %s）" % report["dsh_src"])
    say("=" * 96)
    say("%-4s %-3s %-2s %-6s %s" % ("id", "类", "法", "判定", "项"))
    say("-" * 96)
    for c in report["checks"]:
        mark = "A" if c.get("method") == "auto" else "H"
        say("%-4s %-3d %-2s %-6s %s" % (c["id"], c["category"], mark, c["verdict"], c["title"]))
    say("-" * 96)
    s = report["summary"]
    say(
        "合计 %d 项：机器比对 %d 项 / 人工判 %d 项（A=机器比 B 集合，H=人工判、脚本只核对两边证据）"
        % (s["checks"], s["auto_compared"], s["manual_verified"])
    )
    say(
        "判定分布：D1=%d / D2=%d / D3=%d ；定位不到证据而退回 MANUAL 的 %d 项"
        % (s["d1"], s["d2"], s["d3"], s["manual_unresolved"])
    )
    say("")
    for c in report["checks"]:
        if c["verdict"] == "MANUAL":
            continue
        say("[%s] %s -> %s" % (c["id"], c["title"], c["verdict"]))
        say("   我们：%s" % c["ours"])
        say("   本体：%s" % c["dsh"])
        if c.get("why"):
            say("   差异：%s" % c["why"])
        for r in c.get("ours_refs", []):
            if r.get("ref"):
                say("   我方证据 %s  (%s)" % (r["ref"], r["label"]))
        for r in c.get("dsh_refs", []):
            if r.get("ref"):
                say("   本体证据 %s  (%s)" % (r["ref"], r["label"]))
        if c.get("note"):
            say("   注：%s" % c["note"])
        say("")
    if s["d1"]:
        say("!! 有 D1（与本体不同且无理由）：见 docs/audit/parity-gaps.md")
    else:
        say("没有 D1。")
    say("报告已写入 %s" % REPORT_PATH.relative_to(REPO).as_posix())


def main() -> int:
    _force_utf8()
    say("repo   = %s" % REPO.as_posix())
    say("dshsrc = %s%s" % (DSH_SRC.as_posix(), "" if DSH_SRC.is_dir() else "   <缺失：相关项会降级为 MANUAL>"))
    say("dshrt  = %s%s" % (DSH_RUNTIME.as_posix(), "" if DSH_RUNTIME.is_dir() else "   <缺失：相关项会降级为 MANUAL>"))
    say("")
    only_auto = "--only-auto" in sys.argv[1:]
    report = build_report(only_auto)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print_table(report)
    return 1 if report["summary"]["d1"] else 0


if __name__ == "__main__":
    sys.exit(main())
