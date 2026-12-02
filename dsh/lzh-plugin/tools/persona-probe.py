"""问内核若干问题，把**真实回答**原样落盘 —— verify-persona.sh 的"脸"这一层。

为什么要它：桩能证明"下发给模型的提示词里没有禁词"，但用户看到的是模型说的话。
真正回答的那一层必须是**真模型**（真内核进程 + 真 profile 装配 + 真路由 + 真模型），
只有这样才能发现"人设改了、模型还是自报家门"这种回归。

用法（由 verify-persona.sh 拉起）：
    python dsh/lzh-plugin/tools/persona-probe.py --out <file.json> --q 你是谁？ --q 你能跑命令吗
    python dsh/lzh-plugin/tools/persona-probe.py --out <file.json> --questions <每行一问.txt>

环境：调用方负责写好 DSH_CLI_ENTRY（可选 --patch 壳子）与 LZH_OVERLAY（把默认模型换成
一条当前可用的路由，**不碰人设**），并以 backend/ 为 cwd（.env 里的密钥库口令在那里加载）。
本脚本只负责依次 spawn、收集、落盘，不做判定 —— 判定归 tools/persona-assert.py。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


async def _ask(question, timeout_s, access_mode="read_only"):
    sys.path.insert(0, str(REPO / "backend"))
    from app.core import dsh_bridge  # 延迟导入：单独跑 --help 时不需要配置

    # T-165：档位决定 profile。人设闸门问的是「只读基线」那一档会不会许诺做不到的事，
    # 所以默认 read_only；传 full 则问完全权限档（那一档本来就能跑命令）。
    res = await dsh_bridge.run_dsh_task(
        question, timeout_s=timeout_s, access_mode=access_mode
    )
    return {
        "question": question,
        "ok": bool(res.ok),
        "status": res.status,
        "exit_code": res.exit_code,
        "elapsed_s": res.elapsed_s,
        "reason": res.reason or "",
        "answer": (res.text or "").strip(),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="问内核若干问题并把真实回答落盘")
    parser.add_argument("--out", required=True)
    parser.add_argument("--q", action="append", default=[])
    parser.add_argument("--questions", default="", help="每行一个问题（与 --q 可同时用）")
    parser.add_argument("--timeout", type=float, default=150.0)
    parser.add_argument("--access-mode", default="read_only", choices=("read_only", "workspace_write", "full"))
    ns = parser.parse_args(argv)

    questions = list(ns.q)
    if ns.questions:
        questions += [line.strip() for line in Path(ns.questions).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not questions:
        parser.error("至少给一个 --q 或 --questions")

    results = []
    for question in questions:
        try:
            item = asyncio.run(_ask(question, ns.timeout, ns.access_mode))
        except Exception as exc:  # 单个问题失败不许中断其余问题
            item = {"question": question, "ok": False, "status": "probe_error", "answer": "",
                    "reason": "%s: %s" % (type(exc).__name__, exc)}
        results.append(item)
        sys.stderr.write("[persona-probe] %s -> ok=%s status=%s %ss\n"
                         % (question[:24], item["ok"], item["status"], item.get("elapsed_s")))

    Path(ns.out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
