"""把「装真正的 DSH 原生插件」接给梨最好食后端（T-021C）。

链路：本模块 -> scripts/dsh_install_plugin.py -> dsh CLI -> pnpm install -> profile 的
package.json 与 dsh.profile.bundles。判定只认脚本回报的三条证据，**本层不做任何"看起来装上了"的乐观判断**。

开关：PLUGIN_NATIVE。默认关闭（未设/0/legacy），关闭时端点直接 409 并说明原因 ——
     不做"半开"状态，避免前端以为能用。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import paths as lzh_paths

_PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,31}$")
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dsh_install_plugin.py"
_DEFAULT_PROFILE = "lzh-app"
_ENV = "PLUGIN_NATIVE"
_TRUTHY = {"1", "true", "yes", "on", "dsh"}
_TIMEOUT = 240


def native_enabled() -> bool:
    return os.environ.get(_ENV, "").strip().lower() in _TRUTHY


def default_profile() -> str:
    return (os.environ.get("PLUGIN_NATIVE_PROFILE") or _DEFAULT_PROFILE).strip() or _DEFAULT_PROFILE


def _default_dsh_home() -> str:
    """DSH home 默认落点（调用时取 paths 的 module 属性，禁止 from-import 常量）。

    T-194（T-171 阶段 2，审计 A14 / D-25）：旧值是软件目录之外的探针目录，
    现在由 paths.dsh_home_dir() 给出 DATA_DIR/dsh-home，LIZUI_DATA_DIR 改道即跟随。
    """
    return str(lzh_paths.dsh_home_dir())


def dsh_home() -> str:
    """DSH_HOME 环境变量优先，未设时落到软件目录内。"""
    return os.environ.get("DSH_HOME") or _default_dsh_home()


def validate_profile(profile: str) -> Optional[str]:
    """返回错误说明；None 表示合法。"""
    if not profile:
        return "profile 不能为空"
    if profile.lower() == "desktop":
        return "desktop profile 由桌面应用独占管理，后端不可操作"
    if not _PROFILE_RE.match(profile):
        return "profile 名只能包含小写字母、数字与连字符（最长 32）"
    return None


def _profile_json(profile: str) -> Optional[Dict[str, Any]]:
    p = Path(dsh_home()) / "profiles" / profile / "package.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_installed(profile: Optional[str] = None) -> Dict[str, Any]:
    """只读：列出该 profile 的依赖与 bundles（不调 CLI，快）。"""
    prof = profile or default_profile()
    data = _profile_json(prof)
    if data is None:
        return {"profile": prof, "exists": False, "dependencies": [], "bundles": []}
    deps = sorted((data.get("dependencies") or {}).keys())
    bundles = ((data.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    return {"profile": prof, "exists": True, "dependencies": deps, "bundles": bundles}


def status(profile: Optional[str] = None) -> Dict[str, Any]:
    prof = profile or default_profile()
    info = list_installed(prof)
    return {
        "enabled": native_enabled(),
        "switch": _ENV,
        "profile": prof,
        "dsh_home": dsh_home(),
        "script": str(_SCRIPT),
        "script_exists": _SCRIPT.is_file(),
        **{k: v for k, v in info.items() if k != "profile"},
    }


def install(profile: str, package: str, check_only: bool = False) -> Dict[str, Any]:
    """调用脚本真装。返回脚本回报的 JSON（含 code/evidence/error）。"""
    if not _SCRIPT.is_file():
        return {"ok": False, "code": -1, "error": f"安装脚本不存在: {_SCRIPT}"}
    cmd: List[str] = [sys.executable, str(_SCRIPT), "--profile", profile,
                      "--package", package, "--json"]
    if check_only:
        cmd.append("--check-only")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(_SCRIPT.parent.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -2, "error": f"安装超时（>{_TIMEOUT}s）"}
    payload: Optional[Dict[str, Any]] = None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                payload = None
    if payload is None:
        return {
            "ok": False,
            "code": proc.returncode,
            "error": "脚本没有返回可解析的 JSON",
            "stdout_tail": (proc.stdout or "")[-400:],
            "stderr_tail": (proc.stderr or "")[-400:],
        }
    payload.setdefault("exit_code", proc.returncode)
    return payload
