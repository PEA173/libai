"""给梨最好食的 DSH profile 安装原生插件(可复用脚本)。

背景(T-021A 查实):
- `dsh plugin --profile <name> add <pkg>` 与桌面应用「插件」页共用同一套 runPluginCommand,
  且 reconcile() 会自动把新依赖写进 `dsh.profile.bundles` —— 所以"装插件"本来就能做, 只是此前没接。
- `desktop` profile 被 CLI 硬拒(args.ts:81-86), 因此只能装到我们自己的 profile。

用法:
  python scripts/dsh_install_plugin.py --profile lzh-app --package @kyf-eng/dsh-threads
  python scripts/dsh_install_plugin.py --profile lzh-app --package @kyf-eng/dsh-threads --check-only --json

退出码:
  0=成功(且三条证据同时成立) 2=profile 创建失败 3=dump-config 失败
  4=profile 非法(desktop 或多字符) 5=plugin add 失败 6=证据不全

**绝不伪造成功**: 判定只认 dump-config 命中 + dependencies + bundles 三条同时成立。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# T-194（T-171 阶段 2，审计 A14 / D-25）：DSH home 默认落在软件目录内
# （paths.dsh_home_dir() = DATA_DIR/dsh-home），旧值是软件目录之外的探针目录。
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core import paths as lzh_paths  # noqa: E402
DEFAULT_DSH_SOURCE = r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3"
DEFAULT_SHIMS = r"G:\梨最好食\.dsh-probe\shims"
PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,31}$")


def _default_dsh_home() -> str:
    """DSH home 默认落点（调用时取 paths 的 module 属性，禁止 from-import 常量）。"""
    return str(lzh_paths.dsh_home_dir())


def _resolve_dsh_home() -> str:
    """--dsh-home 的默认值：DSH_HOME 环境变量优先，未设时落到软件目录内。"""
    return os.environ.get("DSH_HOME") or _default_dsh_home()


def _node() -> str:
    """找 node 可执行文件(子 shell 的 PATH 里常常没有 node)。"""
    for cand in (shutil.which("node"), r"C:\Program Files\nodejs\node.exe"):
        if cand and Path(cand).exists():
            return cand
    raise SystemExit("[dsh-install] 找不到 node 可执行文件")


def _env(dsh_home: str, shims: str) -> Dict[str, str]:
    env = dict(os.environ)
    env["DSH_HOME"] = dsh_home
    env.setdefault("DSH_CLIENT_COMMIT_HASH", "0000000")
    env["PYTHONIOENCODING"] = "utf-8"
    if Path(shims).is_dir():
        env["PATH"] = shims + os.pathsep + env.get("PATH", "")
    return env


def _run(cmd: List[str], cwd: str, env: Dict[str, str]) -> Tuple[int, str, str]:
    proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _profile_dir(dsh_home: str, profile: str) -> Path:
    return Path(dsh_home) / "profiles" / profile


def ensure_profile(profile: str, dsh_home: str, dsh_source: str, env: Dict[str, str]) -> bool:
    """profile 不存在则从出厂 web 模板创建。返回是否新建。"""
    if _profile_dir(dsh_home, profile).is_dir():
        return False
    code, out, err = _run([_node(), "apps/cli/lib/bin.js", "--profile", profile,
                           "--from-default-profile", "web", "--dump-config"], dsh_source, env)
    if code != 0:
        raise RuntimeError(f"创建 profile 失败(code={code}): {(err or out)[-600:]}")
    return True


def dump_config(profile: str, dsh_source: str, env: Dict[str, str]) -> str:
    code, out, err = _run([_node(), "apps/cli/lib/bin.js", "--profile", profile, "--dump-config"],
                          dsh_source, env)
    if code != 0:
        raise RuntimeError(f"dump-config 失败(code={code}): {(err or out)[-600:]}")
    return out


def plugin_in_dump(dump: str, package: str) -> bool:
    return (f"name: '{package}'" in dump) or (f'name: "{package}"' in dump)


def package_declared(profile: str, dsh_home: str, package: str) -> Tuple[bool, bool]:
    """返回 (在 dependencies?, 在 dsh.profile.bundles?)。"""
    pkg_json = _profile_dir(dsh_home, profile) / "package.json"
    if not pkg_json.is_file():
        return False, False
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
    except Exception:
        return False, False
    deps = data.get("dependencies") or {}
    bundles = ((data.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    return package in deps, package in bundles


def list_declared(profile: str, dsh_home: str) -> List[str]:
    """已在该 profile 依赖里的包名(不调 CLI, 快)。"""
    pkg_json = _profile_dir(dsh_home, profile) / "package.json"
    if not pkg_json.is_file():
        return []
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
    except Exception:
        return []
    return sorted((data.get("dependencies") or {}).keys())


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="给梨最好食的 DSH profile 安装原生插件")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--package", required=True, help="npm 包名或 github:owner/repo")
    ap.add_argument("--dsh-home", default=_resolve_dsh_home())
    ap.add_argument("--dsh-source", default=DEFAULT_DSH_SOURCE)
    ap.add_argument("--shims", default=DEFAULT_SHIMS)
    ap.add_argument("--check-only", action="store_true", help="只校验, 不安装")
    ap.add_argument("--json", action="store_true", help="输出单个 JSON 对象(供后端解析)")
    args = ap.parse_args(argv)

    result: Dict[str, Any] = {
        "ok": False, "profile": args.profile, "package": args.package,
        "created_profile": False, "check_only": bool(args.check_only),
        "evidence": {"dump_config": False, "dependencies": False, "bundles": False},
        "error": None, "add_output_tail": [],
    }
    human: List[str] = []

    def finish(code: int) -> int:
        result["code"] = code
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            for line in human:
                print(line)
            if result["error"]:
                print(f"[dsh-install] {result['error']}", file=sys.stderr)
        return code

    if args.profile.lower() == "desktop":
        result["error"] = "desktop profile 由桌面应用独占管理, CLI 不可操作"
        human.append(f"[dsh-install] 拒绝: {result['error']}")
        return finish(4)
    if not PROFILE_RE.match(args.profile):
        result["error"] = f"profile 名不合法(只允许 a-z0-9-): {args.profile}"
        human.append(f"[dsh-install] 拒绝: {result['error']}")
        return finish(4)

    env = _env(args.dsh_home, args.shims)
    try:
        result["created_profile"] = ensure_profile(args.profile, args.dsh_home, args.dsh_source, env)
    except RuntimeError as exc:
        result["error"] = str(exc)
        human.append(f"[dsh-install] {exc}")
        return finish(2)

    human.append(f"[dsh-install] profile={args.profile} 新建={result['created_profile']}")

    if not args.check_only:
        try:
            code, out, err = _run([_node(), "apps/cli/lib/bin.js", "plugin", "--profile",
                                   args.profile, "add", args.package], args.dsh_source, env)
        except Exception as exc:  # noqa: BLE001 - 子进程异常一律按失败返回, 不静默
            result["error"] = f"调用 dsh plugin 失败: {exc}"
            human.append(f"[dsh-install] {result['error']}")
            return finish(5)
        tail = (out or err).strip().splitlines()[-6:]
        result["add_output_tail"] = tail
        human.append("[dsh-install] plugin add 输出尾 6 行:")
        for line in tail:
            human.append(f"    {line}")
        if code != 0:
            result["error"] = f"安装失败(code={code})"
            human.append(f"[dsh-install] {result['error']}")
            return finish(5)

    try:
        dump = dump_config(args.profile, args.dsh_source, env)
    except RuntimeError as exc:
        result["error"] = str(exc)
        human.append(f"[dsh-install] {exc}")
        return finish(3)

    in_dump = plugin_in_dump(dump, args.package)
    dep, bundle = package_declared(args.profile, args.dsh_home, args.package)
    result["evidence"] = {"dump_config": in_dump, "dependencies": dep, "bundles": bundle}
    human.append(f"[dsh-install] 证据: dump-config 含该插件={in_dump} dependencies={dep} bundles={bundle}")

    if not (in_dump and dep and bundle):
        result["error"] = "三条证据未同时成立(不视为安装成功)"
        human.append(f"[dsh-install] 校验失败: {result['error']}")
        return finish(6)

    result["ok"] = True
    human.append("[dsh-install] OK: 插件已安装且已并入 bundles; 重启该 profile 后生效")
    return finish(0)


if __name__ == "__main__":
    raise SystemExit(main())
