# -*- coding: utf-8 -*-
"""T-392：直接驱动生产入口 run_assistant_stream，取分段耗时（打点在 dsh_bridge 里）。

与 measure_t392_first_token.py 的区别：那个是旁路复刻（为了能读 stderr 时间线），
这个是**生产代码路径本身**，数字取自 done.timings。

用法（cwd=backend，需先把后端指向 8000 的门禁）：
    python scripts/measure_t392_stages.py --label base --runs 3
    python scripts/measure_t392_stages.py --label reuse --runs 2 --reuse
    DSH_MODEL_ID=agnes-2.5-flash python scripts/measure_t392_stages.py --label agnes --runs 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

try:
    from dotenv import load_dotenv

    load_dotenv(BACKEND / ".env", override=False)
except Exception as exc:  # noqa: BLE001
    print(f"[warn] dotenv 未加载：{type(exc).__name__}: {exc}", file=sys.stderr)

from app.core import dsh_bridge as B  # noqa: E402

DEFAULT_PROMPT = "用一句话解释什么是秋天。"


async def one_round(prompt: str, session_id: str, timeout_s: float) -> dict:
    started = time.perf_counter()
    events: list[dict] = []
    done: dict = {}
    sid = session_id
    async for evt in B.run_assistant_stream(prompt, tier="global", timeout_s=timeout_s,
                                           session_id=session_id):
        et = str(evt.get("type") or "")
        rec = {"t": round(time.perf_counter() - started, 3), "type": et}
        if et in ("thinking", "content"):
            rec["len"] = len(evt.get("content") or "")
        elif et == "status":
            rec["phase"] = evt.get("phase")
            if evt.get("usage"):
                rec["usage"] = evt.get("usage")
        elif et == "tool_call":
            rec["tool"] = evt.get("tool")
        elif et == "session":
            sid = evt.get("session_id") or sid
        events.append(rec)
        if et in ("done", "error"):
            done = evt
            break
    return {"events": events, "done": done, "session_out": sid}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--label", default="stage")
    ap.add_argument("--session", default="")
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--timeout", type=float, default=220.0)
    ap.add_argument("--backend-port", default="8000")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    if args.backend_port:
        os.environ["LZH_BACKEND_PORT"] = str(args.backend_port)
    out_path = Path(args.out) if args.out else BACKEND.parent / ".t392-stages.jsonl"
    sid = args.session
    for i in range(args.runs):
        res = await one_round(args.prompt, sid, args.timeout)
        done = res["done"]
        row = {
            "label": args.label,
            "run": i + 1,
            "model_env": os.environ.get("DSH_MODEL_ID", ""),
            "session_in": sid,
            "session_out": res["session_out"],
            "status": done.get("status") or ("ok" if done.get("type") == "done" else "?"),
            "elapsed_s": done.get("elapsed_s"),
            "timings": done.get("timings") or {},
            "usage": next((e["usage"] for e in res["events"] if e.get("usage")), None),
            "event_kinds": [e["type"] for e in res["events"]],
            "event_lens": [e.get("len", 0) for e in res["events"] if e["type"] in ("thinking", "content")],
            "attempt_models": [
                {"provider": a.provider, "model": a.model_id, "status": a.status,
                 "elapsed_s": a.elapsed_s}
                for a in (done.get("attempts") or ())
            ],
            "prompt": args.prompt,
        }
        if args.reuse and res["session_out"]:
            sid = res["session_out"]
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps(row, ensure_ascii=False))
        sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(main())
