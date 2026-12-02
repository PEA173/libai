#!/usr/bin/env python
"""数据本地性验收脚本（T-183 = T-171 阶段 0 的回归门禁）。

判据（写死，不留解释空间）：
    跑一次主要流程后，**软件目录以外**的新增/改动文件数必须为 0。
    唯一白名单理由：user-export（用户在界面上主动选定的导出路径）。

用法（三种模式）：
    python backend/scripts/verify_data_locality.py                       # 立刻前后各快照一次（自查扫描面）
    python backend/scripts/verify_data_locality.py --observe 30           # 只观察 30 秒（软件在别的窗口跑）
    python backend/scripts/verify_data_locality.py --run "python -m pytest tests/x.py -q"
                                                                         # 跑一次流程，再快照差分
    python backend/scripts/verify_data_locality.py --baseline snap.json   # 用已存的"改前"快照做基线
    python backend/scripts/verify_data_locality.py --save-baseline snap.json
                                                                         # 把本次"改前"快照沉成基线（后续阶段用）
    python backend/scripts/verify_data_locality.py --list-zones           # 打印观察区与剪枝理由

退出码：0 = 干净；1 = 有违例；2 = 参数/白名单配置错误（与 argparse 一致）。

三条设计取舍（决定了这脚本有没有意义）：
1. %TEMP% 必须扫：审计里 8 条"自动写入(必改)"全在 %TEMP% 下，是最大的泄漏面。
2. ~/.dsh 必须显式剪枝并写明理由：它是桌面宿主应用自己的 home，不排除会天天误报，
   误报几次之后脚本就没人看了（审计 C7 备注）。
3. 白名单只允许 user-export 一种理由：允许写"临时豁免"就等于给自己开后门。
   脚本对白名单做**词表校验**，出现任何别的理由直接拒绝运行（退出码 2），
   而不是"忽略不认识的理由"。

快照只记 (路径, mtime_ns, size, 类型)，不读文件内容（快且不惊动杀软）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# 自锁 UTF-8：Windows 默认 cp936 会让中文输出变乱码（人看不懂、断言也会挂）。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_CONFIG = 2

REASON_USER_EXPORT = "user-export"
# 白名单理由词表：只有这一个。新增理由必须改代码 + review，不接受"临时豁免"。
ALLOWED_REASONS = frozenset({REASON_USER_EXPORT})

_SCRIPT = Path(__file__).resolve()
DEFAULT_SOFTWARE_ROOT = _SCRIPT.parents[2]          # backend/scripts/xxx.py → 仓库根
DEFAULT_ALLOWLIST = DEFAULT_SOFTWARE_ROOT / "docs" / "audit" / "data-locality-allowlist.json"


# ============================================================
# 观察区（软件目录以外，我们只扫这几片）
# ============================================================

def _env_dir(name: str) -> Optional[Path]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        return Path(os.path.abspath(os.path.expandvars(os.path.expanduser(raw))))
    except OSError:
        return None


def _fixed_drives() -> List[Path]:
    """本机固定磁盘的盘符根目录。"""
    drives: List[Path] = []
    try:
        listing = os.listdrives()  # Python 3.12+
    except AttributeError:
        listing = [sys.prefix[:3]]
    for raw in listing:
        try:
            p = Path(raw)
            if p.exists():
                drives.append(p)
        except OSError:
            continue
    return drives


def build_zones(software_root: Path) -> List[Dict[str, Any]]:
    """返回 [(名字, 根, 最大深度, 只记文件)]。

    深度语义：记录"相对根的层数 <= max_depth"的条目；目录继续下潜直到 max_depth。
    max_depth=1 就是"只看顶层"，这样 %TEMP% 里我们的 lybook_* / yt_sub_* 一定被看到。
    """
    home = _env_dir("USERPROFILE")
    local = _env_dir("LOCALAPPDATA")
    roaming = _env_dir("APPDATA")
    temp = _env_dir("TEMP") or _env_dir("TMP")
    programdata = _env_dir("PROGRAMDATA")

    zones: List[Dict[str, Any]] = []

    def add(name: str, root: Optional[Path], depth: int, files_only: bool = False) -> None:
        if root is None:
            return
        try:
            if not root.exists():
                return
        except OSError:
            return
        zones.append({"name": name, "root": root, "depth": depth, "files_only": files_only})

    # —— 审计 8 条 %TEMP% 泄漏的观察面（A4/A5/A6/A7/A8/A9/A10 + C6）——
    add("temp-top", temp, 1)
    # —— 用户 home 顶层与一层：A1/A2/A3/A12/A13/C2/C4/C7 都在这两片 ——
    add("userprofile", home, 2)
    # 已知嫌疑点的定点观察区（比整片 AppData 便宜，也比"整片扫"精确）
    if home:
        for sub, why in (
            (".novel_assistant", "A1 情节记忆库"),
            (".ai-reader-v2", "A2 AI-Reader-V2 数据"),
            (".agent-reach", "A3 渠道配置"),
            (".ollama", "A12/A13 本地模型"),
            (".npm", "C2 npm 包缓存"),
            (".cache", "C4 HF/ST 模型缓存"),
        ):
            # 注意：~/.dsh（C7）**故意不设为观察区** —— 它是桌面宿主应用自己的 home，
            # 与本软件的 DSH_HOME 混在一起，只能靠 mtime 人工判归属（见 prune_reason 与审计 6.2）。
            add(f"suspect:{sub} ({why})", home / sub, 1)
    # —— 审计里"第三方硬编码"的安装期落点（C1/C3）——
    if local:
        add("localappdata-top", local, 1)
        add("suspect:pnpm (C3 pnpm store)", local / "pnpm", 2)
    add("appdata-roaming-top", roaming, 1)
    if local:
        add("locallow-top", local / "Low", 1)
    # —— 仓库旁边冒出新目录（软件目录的祖父目录）——
    add("software-grandparent", software_root.parent.parent, 2)
    # —— DSH_HOME 回归（审计 A14 / C7）——
    add("dsh-home-legacy (A14)", software_root.parent.parent / ".dsh-probe", 2)
    add("programdata", programdata, 2)
    # —— 盘符根目录：只有普通文件才报，目录不报（审计 6.2）——
    for drive in _fixed_drives():
        add(f"drive-root:{drive}", drive, 1, files_only=True)
    return zones


# ============================================================
# 剪枝：每条都必须写明"为什么这不是本软件写的"
# ============================================================

def prune_reason(path: str, name: str) -> Optional[str]:
    """返回剪枝理由；None 表示必须记录进快照。规则**只按名字/路径**，不看内容。"""
    low = path.lower()
    lname = name.lower()

    if lname == "node_modules":
        return "第三方包管理器产物（审计 C2/C3：由包管理器自己的断言负责，运行期只读）"
    if "ms-playwright" in low:
        return "Playwright 内核安装期产物（审计 C1：安装脚本断言，运行期只读）"
    if lname == ".git":
        return "版本库内部对象（非软件运行期写入）"
    if lname == "__pycache__":
        return "Python 字节码缓存（落在源码目录内，不构成越界写入）"
    if low.endswith("\\appdata") or "/appdata" in low:
        # home 这片只走到 depth=2，AppData 三个子树有各自独立的观察区，避免重复扫描
        return "AppData 三个子树有独立观察区（localappdata-top / appdata-roaming-top / locallow-top）"

    # 系统 / 杀软 / 安装器（审计 6.2 明确列出）
    if lname in {"packages", "microsoft", "windowsapps", "windowspowershell", "temp"}:
        if "\\local\\" in low or low.endswith("\\appdata\\local"):
            return "系统/商店应用目录（%LOCALAPPDATA%\\Packages / Microsoft 等，非本软件写入）"
    if lname in {"package cache", "microsoft", "windows defender", "microsoft defender antivirus",
                 "usoshared", "microsoftupdate"}:
        return "系统安装器/杀软目录（%PROGRAMDATA%\\Microsoft / Package Cache 等）"
    if re.search(r"mps?cmdrun|mpengine|mpcache|scoped_dir|mscorsvw|windows\s*defender", lname):
        return "Windows Defender 扫描临时目录（系统/杀软）"
    if lname in {"crashpad", "crashreports", "dumps"}:
        return "进程崩溃转储目录（系统组件自己管理）"

    # 桌面宿主应用自己的 home（审计 C7 备注：与本软件 DSH_HOME 是两个东西）
    if re.search(r"[/\\]\.dsh([/\\]|$)", low):
        return "桌面宿主应用自己的 home（审计 C7 备注：与本软件的 DSH_HOME 不是同一个东西）"
    return None


# ============================================================
# 违例 → 审计表编号
# ============================================================

_AUDIT_RULES: Sequence[Tuple[str, str, str]] = (
    (r"[/\\]\.novel_assistant([/\\]|$)", "A1", "情节记忆库 SQLite"),
    (r"[/\\]\.ai-reader-v2([/\\]|$)", "A2", "AI-Reader-V2 库/向量库"),
    (r"[/\\]\.agent-reach([/\\]|$)", "A3", "Agent-Reach 渠道配置目录"),
    (r"[/\\]novel_tool_results([/\\]|$)", "A4", "工具结果持久化缓存"),
    (r"[/\\]lzh_chrome_[^/\\]*", "A5", "内置浏览器 Chrome profile"),
    (r"[/\\]import_[0-9a-f]+\.lybook$", "A6", ".lybook 导入中转文件"),
    (r"[/\\]lybook_(export|import)_[^/\\]*", "A7", ".lybook 导出/导入工作目录"),
    (r"[/\\]yt_sub_[^/\\]*", "A8", "YouTube 字幕临时目录"),
    (r"\.modelfile$", "A9/A10", "注册 Ollama 模型的 Modelfile"),
    (r"[/\\]fonts-tmp([/\\]|$)|\.otf$", "A11", "字形指纹比对临时字体"),
    (r"[/\\]\.ollama([/\\]|$)", "A12/A13", "本地模型文件（GGUF blobs/manifests）"),
    (r"[/\\]dsh-home([/\\]|$)", "A14", "DSH 内核 home"),
    (r"[/\\]ms-playwright([/\\]|$)", "C1", "Playwright 浏览器内核"),
    (r"[/\\]\.npm([/\\]|$)|npm-cache", "C2", "npm 包缓存"),
    (r"[/\\]pnpm(-store)?([/\\]|$)", "C3", "pnpm store"),
    (r"huggingface", "C4", "HuggingFace/sentence-transformers 模型缓存"),
    (r"[/\\]playwright[-_](artifacts|chromiumdev)", "C6", "Playwright 启动期临时目录"),
    (r"[/\\]\.dsh([/\\]|$)", "C7", "DSH 内核默认 home"),
    (r"[/\\]node_modules([/\\]|$)", "C2/C3", "包管理器产物"),
)


def audit_id_for(path: str) -> Tuple[str, str]:
    """把一条越界路径映射回审计表编号。映射不上就明确说"审计表外"。"""
    normalized = path.replace("\\", "/")
    low = normalized.lower()
    for pattern, audit, what in _AUDIT_RULES:
        if re.search(pattern, low):
            return audit, what
    return "UNMAPPED", "审计表未收录的越界路径（需要新增审计条目或修掉）"


# ============================================================
# 快照与差分
# ============================================================

def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def scan_zones(zones: Iterable[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """扫全部观察区，返回 (快照, 统计)。快照只记元数据，不读内容。"""
    snapshot: Dict[str, Dict[str, Any]] = {}
    stats: Dict[str, Any] = {"zones": 0, "entries": 0, "pruned": 0, "errors": 0,
                             "prune_reasons": {}, "per_zone": {}}
    started = time.time()

    for zone in zones:
        zone_count = 0
        stack: List[Tuple[str, int]] = [(str(zone["root"]), 0)]
        while stack:
            directory, depth = stack.pop()
            try:
                with os.scandir(directory) as it:
                    children = list(it)
            except OSError:
                stats["errors"] += 1
                continue
            for child in children:
                child_path = os.path.join(directory, child.name)
                depth_here = depth + 1
                if depth_here > zone["depth"]:
                    continue
                try:
                    is_dir = child.is_dir(follow_symlinks=False)
                except OSError:
                    stats["errors"] += 1
                    continue
                if is_dir and zone["files_only"]:
                    continue
                reason = prune_reason(child_path, child.name)
                if reason:
                    stats["pruned"] += 1
                    stats["prune_reasons"][reason] = stats["prune_reasons"].get(reason, 0) + 1
                    continue
                try:
                    st = child.stat(follow_symlinks=False)
                except OSError:
                    stats["errors"] += 1
                    continue
                key = _key(child_path)
                if key in snapshot:
                    continue  # 观察区有重叠，先到先得
                snapshot[key] = {
                    "path": os.path.abspath(child_path),
                    "kind": "dir" if is_dir else "file",
                    "size": 0 if is_dir else int(st.st_size),
                    "mtime": int(st.st_mtime_ns),
                }
                zone_count += 1
                if is_dir and depth_here < zone["depth"]:
                    stack.append((child_path, depth_here))
        stats["zones"] += 1
        stats["per_zone"][zone["name"]] = zone_count

    stats["entries"] = len(snapshot)
    stats["seconds"] = round(time.time() - started, 2)
    return snapshot, stats


def _load_allowlist(path: Optional[Path]) -> List[Dict[str, str]]:
    """读白名单并做词表校验。理由不在 ALLOWED_REASONS 内 → 直接拒绝（退出码 2）。"""
    if path is None or not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries") or []
    bad = [e for e in entries if str(e.get("reason") or "") not in ALLOWED_REASONS]
    if bad:
        print(
            "白名单拒绝加载：只允许理由 " + REASON_USER_EXPORT + "（用户在界面选路径导出）。\n"
            "以下条目用了别的理由：\n"
            + "\n".join("  - %s → %r" % (e.get("path"), e.get("reason")) for e in bad)
            + "\n审计口径（t171 6.2）：允许写'临时豁免'就等于给自己开后门；要放宽先改代码 + review。",
            file=sys.stderr,
        )
        raise SystemExit(EXIT_CONFIG)
    return [
        {"path": os.path.normcase(os.path.abspath(os.path.expandvars(os.path.expanduser(str(e["path"]))))),
         "reason": str(e["reason"]),
         "note": str(e.get("note") or "")}
        for e in entries
    ]


def _allowlisted(path: str, allowlist: Sequence[Dict[str, str]]) -> Optional[Dict[str, str]]:
    target = os.path.normcase(os.path.abspath(path))
    for entry in allowlist:
        root = entry["path"]
        if target == root or target.startswith(root + os.sep):
            return entry
    return None


def diff_snapshots(before: Dict[str, Dict[str, Any]],
                   after: Dict[str, Dict[str, Any]],
                   allowlist: Sequence[Dict[str, str]]) -> Dict[str, Any]:
    violations: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    exempted: List[Dict[str, Any]] = []

    for key, entry in after.items():
        old = before.get(key)
        if old is None:
            change = "新增目录" if entry["kind"] == "dir" else "新增文件"
        elif entry["kind"] == "file" and (entry["size"] != old["size"] or entry["mtime"] != old["mtime"]):
            change = "内容改动"
        else:
            # 目录的 mtime/size 会因子项增删而变，本身没有判定意义 → 不报
            continue
        hit = _allowlisted(entry["path"], allowlist)
        audit, what = audit_id_for(entry["path"])
        record = {"path": entry["path"], "kind": entry["kind"], "change": change,
                  "audit": audit, "what": what}
        if hit:
            record["reason"] = hit["reason"]
            exempted.append(record)
        else:
            violations.append(record)

    for key, entry in before.items():
        if key not in after:
            warnings.append({"path": entry["path"], "kind": entry["kind"], "change": "消失"})

    violations.sort(key=lambda r: (r["audit"], r["path"]))
    warnings.sort(key=lambda r: r["path"])
    return {"violations": violations, "warnings": warnings, "exempted": exempted}


# ============================================================
# 子进程环境（真实运行必须在"和启动脚本同等"的环境下跑）
# ============================================================

def child_env(software_root: Path) -> Tuple[Dict[str, str], Path]:
    """给 --run 的子进程改道 TMP/TEMP：真实运行时 TMP 本来就被启动脚本指到软件目录内。"""
    data_root = Path(os.environ.get("LIZUI_DATA_DIR") or (software_root / "backend" / "data"))
    tmp = data_root / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    for key in ("TMP", "TEMP", "TMPDIR"):
        env[key] = str(tmp)
    return env, tmp


# ============================================================
# CLI
# ============================================================

def _print_zones(zones: Sequence[Dict[str, Any]]) -> None:
    print("观察区（软件目录以外，只扫这几片）：")
    for zone in zones:
        kind = "只记文件" if zone["files_only"] else "文件+目录"
        print("  - %-52s %-12s 深度 %d" % (zone["name"], kind, zone["depth"]))
        print("      根: %s" % zone["root"])
    print("\n剪枝规则（每条都写明理由；不改就一直是这些）：")
    for sample, reason in (
        ("任意 */node_modules/", "第三方包管理器产物（审计 C2/C3 由包管理器断言）"),
        ("任意 *ms-playwright*", "Playwright 内核安装期产物（C1，安装脚本断言）"),
        ("%LOCALAPPDATA%\\Packages、\\Microsoft", "系统/商店应用目录"),
        ("%PROGRAMDATA%\\Microsoft、Package Cache", "系统安装器"),
        ("%TEMP%\\MpCmdRun* / MpEngine / ScopedDir*", "Windows Defender 扫描临时目录"),
        ("~/.dsh", "桌面宿主应用自己的 home（C7 备注，非本软件所写）"),
        ("~/.git、__pycache__", "版本库/字节码缓存（非运行期业务写入）"),
        ("<home>\\AppData", "三个 AppData 子树有独立观察区，避免重复扫描"),
    ):
        print("  - %-44s %s" % (sample, reason))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify_data_locality.py",
        description="数据本地性验收：跑一次流程后，软件目录以外的新增/改动文件数必须为 0。",
        epilog="退出码：0=干净，1=有违例，2=参数/白名单配置错误。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--software-root", default=str(DEFAULT_SOFTWARE_ROOT),
                        help="软件根目录（默认: %(default)s）")
    parser.add_argument("--run", default=None,
                        help="两次快照之间执行一次流程（shell 命令，cwd=软件根）。例：--run \"python -m pytest tests/test_x.py -q\"")
    parser.add_argument("--observe", type=float, default=None,
                        help="不跑流程，只观察 N 秒（软件在别的窗口跑时用）")
    parser.add_argument("--baseline", default=None,
                        help="用已保存的快照文件当'改前'基线（后续阶段把已迁移项沉成基线）")
    parser.add_argument("--save-baseline", default=None,
                        help="把本次'改前'快照存到该文件（供以后 --baseline 用）")
    parser.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST),
                        help="白名单文件（默认: %(default)s；只接受理由 user-export）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出（给 CI 用）")
    parser.add_argument("--list-zones", action="store_true", help="只打印观察区与剪枝理由")
    parser.add_argument("--max-report", type=int, default=40, help="最多打印多少条违例明细（默认 40）")
    args = parser.parse_args(argv)

    software_root = Path(os.path.abspath(os.path.expanduser(args.software_root)))
    zones = build_zones(software_root)

    if args.list_zones:
        _print_zones(zones)
        return EXIT_OK

    allowlist = _load_allowlist(Path(os.path.abspath(args.allowlist)) if args.allowlist else None)

    print("=" * 78)
    print("数据本地性验收（T-171 阶段 0 门禁）")
    print("  软件根        : %s" % software_root)
    print("  白名单        : %s（%d 条，理由仅 %s）" %
          (args.allowlist or "(未配置)", len(allowlist), REASON_USER_EXPORT))
    print("=" * 78)

    if args.baseline:
        baseline_path = Path(os.path.abspath(args.baseline))
        payload = json.loads(baseline_path.read_text(encoding="utf-8"))
        before = {k: dict(v) for k, v in (payload.get("entries") or {}).items()}
        print("改前快照：复用基线 %s（%d 条）" % (baseline_path, len(before)))
    else:
        print("改前快照：开始扫描 %d 个观察区…" % len(zones))
        before, stats = scan_zones(zones)
        print("          完成：%d 条，剪枝 %d 条，读取错误 %d 次，耗时 %.2fs"
              % (stats["entries"], stats["pruned"], stats["errors"], stats["seconds"]))
        if args.save_baseline:
            out = Path(os.path.abspath(args.save_baseline))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"version": 1, "created_at": int(time.time()),
                                       "software_root": str(software_root),
                                       "entries": before}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            print("          已把该快照存为基线: %s" % out)

    if args.run:
        env, tmp = child_env(software_root)
        print("-" * 78)
        print("执行流程：%s" % args.run)
        print("  （子进程 TMP/TEMP/TMPDIR = %s，与启动脚本 start-all.ps1 的改道一致）" % tmp)
        print("-" * 78)
        rc = subprocess.run(args.run, shell=True, cwd=str(software_root), env=env).returncode
        print("-" * 78)
        print("流程退出码：%d（流程自身失败不算本地性违例，但请先看它为什么失败）" % rc)
    elif args.observe is not None and args.observe > 0:
        print("观察 %.1f 秒（请在另一个窗口跑软件流程）…" % args.observe)
        time.sleep(args.observe)

    print("改后快照：开始扫描…")
    after, stats2 = scan_zones(zones)
    print("          完成：%d 条，剪枝 %d 条，读取错误 %d 次，耗时 %.2fs"
          % (stats2["entries"], stats2["pruned"], stats2["errors"], stats2["seconds"]))

    result = diff_snapshots(before, after, allowlist)
    violations = result["violations"]
    warnings = result["warnings"]
    exempted = result["exempted"]

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("")
        print("=" * 78)
        print("违例数: %d   白名单放行: %d   消失(仅 WARN): %d" %
              (len(violations), len(exempted), len(warnings)))
        print("=" * 78)
        if violations:
            print("\n违例明细（越界路径 → 审计表编号）：")
            for item in violations[: args.max_report]:
                print("  [%s] %s" % (item["audit"], item["path"]))
                print("        原因: %s / %s / %s" % (item["change"], item["what"], item["kind"]))
            if len(violations) > args.max_report:
                print("  … 另有 %d 条未打印（--max-report 调整）" % (len(violations) - args.max_report))
            by_audit: Dict[str, int] = {}
            for item in violations:
                by_audit[item["audit"]] = by_audit.get(item["audit"], 0) + 1
            print("\n按审计编号汇总: " + ", ".join("%s×%d" % (k, v) for k, v in sorted(by_audit.items())))
        if exempted:
            print("\n白名单放行（reason=%s）：" % REASON_USER_EXPORT)
            for item in exempted[: args.max_report]:
                print("  - %s" % item["path"])
        if warnings:
            print("\n消失条目（只 WARN，可能是系统 GC / 用户自己删的）：")
            for item in warnings[:10]:
                print("  ~ %s" % item["path"])

        print("\n剪枝统计（这些没算进违例，理由见 --list-zones）：")
        for reason, count in sorted(stats2["prune_reasons"].items(), key=lambda kv: -kv[1])[:8]:
            print("  %5d 条  %s" % (count, reason))

    print("")
    if violations:
        print("结论: FAIL —— 软件目录以外出现 %d 个新增/改动条目，违反规矩 D-25。" % len(violations))
        return EXIT_VIOLATION
    print("结论: PASS —— 软件目录以外新增/改动为 0。")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
