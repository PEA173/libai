"""抓一次"内核真正下发给模型的请求体" —— verify-persona.sh 的确定性那一层。

做什么：起一个本机录制桩（tools/persona-llm-stub.py），用 --overlay 指定的模型路由
spawn 一次内核（真进程、真 profile 装配、真 system-prompt 插件），把每次请求的完整
body 落成 JSONL，然后收掉桩。判定不在这里（见 tools/persona-assert.py）。

为什么走 dsh_bridge.run_dsh_task：那正是用户聊天时的那条路（同一份 env 注入、
同一份 profile 路由同步、同一个 spawn 命令），不是另造一条"验证专用"的路。

用法（由 verify-persona.sh 拉起）：
    python dsh/lzh-plugin/tools/persona-capture.py --out <req.jsonl> --overlay <yml> [--prompt 你是谁？]

环境：DSH_HOME / DSH_CLI_ENTRY / LZH_DSH_SRC / LZH_OVERLAY 由 verify-persona.sh 设好。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
STUB = Path(__file__).resolve().parent / "persona-llm-stub.py"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_up(port: int, deadline: float) -> bool:
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1)
        except urllib.error.HTTPError:
            return True
        except Exception:
            time.sleep(0.2)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓内核下发的模型请求体")
    parser.add_argument("--out", required=True)
    parser.add_argument("--overlay", required=True, help="把模型路由指到桩的 patch 覆盖层")
    parser.add_argument("--prompt", default="你是谁？")
    # T-165：档位决定跑哪一份 profile。默认 read_only = 人设闸门的主体（只读基线），
    # 传 full 就抓「完全权限」那一份的人设与工具面（同一套脚本，两档各自断言）。
    parser.add_argument("--access-mode", default="read_only", choices=("read_only", "workspace_write", "full"))
    parser.add_argument("--timeout", type=float, default=120.0)
    ns = parser.parse_args(argv)

    out = Path(ns.out).resolve()
    if out.exists():
        out.unlink()
    port = _free_port()
    stub = subprocess.Popen(
        [sys.executable, str(STUB), "--port", str(port), "--record", str(out)],
        cwd=str(REPO), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not _wait_up(port, time.monotonic() + 20):
            sys.stderr.write("[persona-capture] 桩起不来（port %d）\n" % port)
            return 2
        # 桩端口是每次现挑的空闲端口：把 overlay 里的 __STUB_PORT__ 换成实际端口，
        # 再写一份解析后的副本给内核用（原文件保持可读、可 diff）。
        overlay_src = Path(ns.overlay).resolve()
        resolved = out.parent / (out.stem + "-overlay.yml")
        resolved.write_text(
            overlay_src.read_text(encoding="utf-8").replace("__STUB_PORT__", str(port)),
            encoding="utf-8",
        )
        os.environ["LZH_OVERLAY"] = str(resolved)
        os.environ["LZH_SLICE_KEY"] = "stub-key"
        sys.path.insert(0, str(REPO / "backend"))
        from app.core import dsh_bridge

        import asyncio
        res = asyncio.run(
            dsh_bridge.run_dsh_task(
                ns.prompt, timeout_s=ns.timeout, access_mode=ns.access_mode
            )
        )
        sys.stderr.write("[persona-capture] spawn ok=%s status=%s %ss\n" % (res.ok, res.status, res.elapsed_s))
        if not res.ok:
            sys.stderr.write("[persona-capture] stderr: %s\n" % (res.stderr_tail or "")[-500:])
    finally:
        stub.kill()
        stub.wait(timeout=10)

    count = 0
    if out.exists():
        count = sum(1 for line in out.read_text(encoding="utf-8").splitlines() if line.strip())
    print("record=%s requests=%d" % (out, count))
    return 0 if count else 1


if __name__ == "__main__":
    raise SystemExit(main())
