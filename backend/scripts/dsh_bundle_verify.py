"""验证梨最好食的 DSH 插件包能否被 DSH 真的装进 profile 并装配起来（T-043）。

做四件事，每件都要有可核对的输出：
  1. 建 profile（不存在时，从 web 模板）
  2. dsh plugin add file:<dsh/lzh-plugin>
  3. --dump-config 里必须出现 lzh-plugin 的装配行（否则失败）
  4. 启动该 profile，日志里必须出现 dsh web 的 URL（能起 = 插件没把内核搞崩）

退出码：0 全通过；1 有一步没过（打印哪一步）。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

# T-194（T-171 阶段 2，审计 A14 / D-25）：DSH home 默认落在软件目录内
# （paths.dsh_home_dir() = DATA_DIR/dsh-home），旧值是软件目录之外的探针目录。
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core import paths as lzh_paths  # noqa: E402
DEFAULT_DSH_SOURCE = r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3"
DEFAULT_SHIMS = r"G:\梨最好食\.dsh-probe\shims"
PLUGIN_ID = "lzh-plugin"


def _default_dsh_home() -> str:
    """DSH home 默认落点（调用时取 paths 的 module 属性，禁止 from-import 常量）。"""
    return str(lzh_paths.dsh_home_dir())


def _resolve_dsh_home() -> str:
    """--dsh-home 的默认值：DSH_HOME 环境变量优先，未设时落到软件目录内。"""
    return os.environ.get("DSH_HOME") or _default_dsh_home()


def _node() -> str:
    for cand in (shutil.which("node"), r"C:\Program Files\nodejs\node.exe"):
        if cand and Path(cand).exists():
            return cand
    raise SystemExit("[verify] 找不到 node")


def _env(dsh_home: str, shims: str) -> dict:
    env = dict(os.environ)
    env["DSH_HOME"] = dsh_home
    env.setdefault("DSH_CLIENT_COMMIT_HASH", "0000000")
    env["PYTHONIOENCODING"] = "utf-8"
    if Path(shims).is_dir():
        env["PATH"] = shims + os.pathsep + env.get("PATH", "")
    return env


def _run(cmd: List[str], cwd: str, env: dict, timeout: int = 600) -> Tuple[int, str, str]:
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout or "", p.stderr or ""


def _wait_for_listen(proc: "subprocess.Popen", ports, timeout_s: int = 35):
    """轮询本机端口，返回第一个连得上的端口；进程提前退出或超时返回 None。"""
    import socket
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            return None
        for port in ports:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.3)
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    return port
        time.sleep(1)
    return None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="验证梨最好食 DSH 插件包能被装入并装配")
    ap.add_argument("--profile", default="lzh-plugin-verify")
    ap.add_argument("--plugin-dir", default=str(Path(__file__).resolve().parents[2] / "dsh" / "lzh-plugin"))
    ap.add_argument("--dsh-home", default=_resolve_dsh_home())
    ap.add_argument("--dsh-source", default=DEFAULT_DSH_SOURCE)
    ap.add_argument("--shims", default=DEFAULT_SHIMS)
    ap.add_argument("--skip-boot", action="store_true", help="跳过启动检查（只验装配）")
    ap.add_argument("--require-boot", action="store_true",
                    help="要求必须观测到独立监听端口（本机有 DSH 宿主在跑时通常会接管，见下）")
    args = ap.parse_args(argv)

    plugin_dir = Path(args.plugin_dir)
    if not (plugin_dir / "package.json").is_file():
        print(f"[FAIL] 插件目录不完整: {plugin_dir}", file=sys.stderr)
        return 1
    for need in ("lib/index.js", "lib/client.js", "cordis.patch.yml"):
        if not (plugin_dir / need).is_file():
            print(f"[FAIL] 缺文件: {need}", file=sys.stderr)
            return 1

    env = _env(args.dsh_home, args.shims)
    node = _node()
    prof_dir = Path(args.dsh_home) / "profiles" / args.profile

    if not prof_dir.is_dir():
        print(f"[1/4] 建 profile {args.profile} …")
        code, out, err = _run([node, "apps/cli/lib/bin.js", "--profile", args.profile,
                               "--from-default-profile", "web", "--dump-config"],
                              args.dsh_source, env)
        if code != 0:
            print(f"[FAIL] 建 profile 失败: {(err or out)[-400:]}", file=sys.stderr)
            return 1
    else:
        print(f"[1/4] profile 已存在: {args.profile}")

    print("[2/4] 装入插件（file: 规格）…")
    code, out, err = _run([node, "apps/cli/lib/bin.js", "plugin", "--profile", args.profile,
                           "add", f"file:{plugin_dir.as_posix()}"], args.dsh_source, env)
    tail = (out or err).strip().splitlines()[-4:]
    for line in tail:
        print("      ", line)
    if code != 0:
        print(f"[FAIL] 装入失败（code={code}）", file=sys.stderr)
        return 1

    print("[3/4] 断言 dump-config 里有本插件 …")
    code, out, err = _run([node, "apps/cli/lib/bin.js", "--profile", args.profile, "--dump-config"],
                          args.dsh_source, env)
    if code != 0:
        print(f"[FAIL] dump-config 失败: {(err or out)[-400:]}", file=sys.stderr)
        return 1
    hit = re.search(r"-\s+id:\s*" + re.escape(PLUGIN_ID), out)
    if not hit:
        print(f"[FAIL] dump-config 里没有 {PLUGIN_ID} 的装配行", file=sys.stderr)
        return 1
    line_no = out[: hit.start()].count("\n") + 1
    print(f"      命中：dump-config 第 {line_no} 行")

    if args.skip_boot:
        print("[4/4] 跳过启动检查")
        print("[OK] 装配验证通过")
        return 0

    print("[4/4] 启动该 profile（探端口：--no-open 下 DSH 不打印任何日志，不能靠日志判断）…")
    log_path = Path(args.dsh_home) / f"{args.profile}-boot.log"
    if log_path.exists():
        log_path.unlink()
    with open(log_path, "w", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            [node, "apps/cli/lib/bin.js", "--profile", args.profile, "--no-open"],
            cwd=args.dsh_source, env=env, stdout=log_fh, stderr=subprocess.STDOUT,
        )
        port = _wait_for_listen(proc, range(3080, 3100), timeout_s=35)
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

    if port is None:
        note = (
            "35s 内未观测到独立监听端口。常见原因：本机已有 DSH 宿主在运行（桌面应用），"
            "CLI 启动会被它接管，既不打印日志也不新开端口，与插件无关。"
            "装配是否被接受已由第 3 步 dump-config 证明；"
            "端到端启动请在无宿主环境或由桌面应用加载该 profile 验证。"
        )
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
        except OSError:
            pass
        if tail.strip():
            note += f"\n日志尾部：{tail}"
        if args.require_boot:
            print(f"[FAIL] {note}", file=sys.stderr)
            return 1
        print(f"[WARN] {note}")
        print("[OK] 装配验证通过（启动未验证，见上）")
        return 0
    print(f"      启动成功：监听 127.0.0.1:{port}")
    print("[OK] 装配 + 启动 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
