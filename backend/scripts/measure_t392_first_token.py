# -*- coding: utf-8 -*-
"""T-392 首字时延拆解探针（只测量，不改生产行为）。

用法（必须 cwd=backend，才 import 得到 app.*）：
    python scripts/measure_t392_first_token.py --label base --runs 3
    python scripts/measure_t392_first_token.py --model agnes-2.5-flash --runs 2
    python scripts/measure_t392_first_token.py --session session-xxx --runs 1

打点口径（全部 perf_counter 秒，相对 spawn 调用前那一刻）：
    t_prep        进程内准备（profile 落盘 / 门禁探测 / 路由同步 / env 注入）
    t_spawn       spawn 返回到 stderr 第一行（CLI 冷启动）
    t_session     spawn 到内核 session 事件
    t_first_token spawn 到第一条 thinking/content（模型首字）
    t_gen         thinking 开始到 content
    t_done        content 到子进程退出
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


def pick_candidates(model: str) -> list[dict]:
    """和 run_assistant_stream 同一条来源：选中模型 + fallbackChain；--model 只挑一条。"""
    cfg = B._read_model_config()
    if model:
        models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
        for m in models:
            if str(m.get("modelId") or "") == model or str(m.get("name") or "") == model:
                cand = B._candidate(m, "explicit")
                if cand:
                    return [cand]
        raise SystemExit(f"模型配置里找不到 {model}")
    return B.fallback_candidates(cfg, B.fallback_policy(cfg)) or [None]


async def _read_stderr(proc, marks: dict) -> None:
    first = True
    timeline = marks.setdefault("stderr_timeline", [])
    while True:
        try:
            raw = await proc.stderr.readline()
        except (OSError, ValueError):
            return
        if not raw:
            return
        text = raw.decode("utf-8", "replace").strip()
        if len(timeline) < 60:
            timeline.append([round(time.perf_counter() - marks["t0"], 3), text[:200]])
        if first:
            marks["stderr_first"] = time.perf_counter() - marks["t0"]
            marks["stderr_first_line"] = text[:160]
            first = False


async def one_run(args, cand: dict, session_id: str) -> dict:
    marks: dict = {}
    t_start = time.perf_counter()
    marks["t0"] = t_start
    rec: dict = {
        "label": args.label,
        "model": (cand or {}).get("modelId", "?"),
        "provider": (cand or {}).get("provider", "?"),
        "session_in": session_id,
        "prompt": args.prompt,
    }

    # ---- 进程内准备（与 run_assistant_stream 逐项对齐）----
    access_mode, access_why = B._access_mode_for_gate(args.tier, None)
    name = B._profile_name(args.profile, access_mode)
    rec["profile"] = name
    rec["access_mode"] = access_mode
    t = time.perf_counter()
    prepared, prepare_why = B._prepare_tier_profile(name)
    rec["prep_profile_s"] = round(time.perf_counter() - t, 3)
    if not prepared:
        raise SystemExit("profile 落盘失败：" + str(prepare_why))
    t = time.perf_counter()
    gate_profile = B._gate_profile_for_tier(args.tier)
    probe = await B.probe_gate_url()
    rec["prep_gate_s"] = round(time.perf_counter() - t, 3)
    rec["gate_reached"] = probe.reached
    if not probe.reached:
        raise SystemExit("门禁不可达：" + str(probe.detail))
    t = time.perf_counter()
    env, env_why = B._build_env(name, gate_profile, candidate=cand, access_mode=access_mode)
    rec["prep_env_s"] = round(time.perf_counter() - t, 3)
    if env is None:
        raise SystemExit("env 构造失败：" + str(env_why))
    rec["prep_total_s"] = round(time.perf_counter() - t_start, 3)

    # ---- spawn + 打点 ----
    entry = B._cli_entry()
    cmd = [B._node_bin(), str(entry), "--profile", name, B.DSH_JSON_FLAG]
    if session_id:
        cmd += ["--session-id", session_id]
    cmd.append(args.prompt)
    t0 = time.perf_counter()
    marks["t0"] = t0
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(B._kernel_cwd(entry)),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=8 * 1024 * 1024,
    )
    rec["spawn_syscall_s"] = round(time.perf_counter() - t0, 3)

    events: list[dict] = []
    deadline = t0 + args.timeout
    stderr_task = asyncio.create_task(_read_stderr(proc, marks))
    sid_out = ""
    first_visible = None
    thinking_at = None
    content_at = None
    while True:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            rec["timeout"] = True
            break
        try:
            raw = await asyncio.wait_for(proc.stdout.readline(), remaining)
        except asyncio.TimeoutError:
            rec["timeout"] = True
            break
        if not raw:
            break
        ts = time.perf_counter() - t0
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            events.append({"t": round(ts, 3), "type": "non_json"})
            continue
        for parsed in B.parse_dsh_event(obj):
            et = parsed.get("type")
            ev = {"t": round(ts, 3), "type": et}
            if et == "session":
                sid_out = parsed.get("session_id") or sid_out
                ev["session_id"] = sid_out
            elif et in ("thinking", "content", "final"):
                ev["len"] = len(parsed.get("content") or "")
            elif et == "tool_call":
                ev["tool"] = parsed.get("tool")
            if et == "status":
                # step_end 带 provider 真实用量：prompt token 数就是「prompt 负担」的硬证据
                usage = (obj.get("usage") if isinstance(obj, dict) else None) or parsed.get("usage")
                if usage:
                    ev["usage"] = usage
                    rec.setdefault("usage", usage)
                ev["phase"] = parsed.get("phase")
            events.append(ev)
            if et == "session" and "t_session" not in rec:
                rec["t_session"] = round(ts, 3)
            if et in ("thinking", "content", "tool_call") and first_visible is None:
                first_visible = (et, ts)
                rec["t_first_token"] = round(ts, 3)
                rec["first_kind"] = et
            if et == "thinking" and thinking_at is None:
                thinking_at = ts
            if et == "content" and content_at is None:
                content_at = ts
    try:
        await asyncio.wait_for(proc.wait(), 10.0)
    except asyncio.TimeoutError:
        await B._terminate(proc)
        await asyncio.wait_for(proc.wait(), 10.0)
        rec["killed"] = True
    exit_ts = time.perf_counter() - t0
    stderr_task.cancel()
    rec["t_exit"] = round(exit_ts, 3)
    rec["returncode"] = proc.returncode
    rec["stderr_first"] = round(marks.get("stderr_first", -1), 3)
    rec["stderr_first_line"] = marks.get("stderr_first_line", "")
    if thinking_at is not None and content_at is not None:
        rec["t_gen"] = round(content_at - thinking_at, 3)
    if content_at is not None:
        rec["t_done"] = round(exit_ts - content_at, 3)
    rec["session_out"] = sid_out
    rec["stderr_timeline"] = marks.get("stderr_timeline", [])[:40]
    rec["events"] = events
    rec["ok"] = bool(first_visible)
    return rec


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--model", default="")
    ap.add_argument("--profile", default="")
    ap.add_argument("--tier", default="global")
    ap.add_argument("--session", default="")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--label", default="run")
    ap.add_argument("--timeout", type=float, default=200.0)
    # 真后端跑在 8000（start-all.ps1 / uvicorn --port 8000）。本脚本没有 uvicorn 的
    # argv，resolve_gate_url 会掉到 settings.API_PORT=8001（没人监听）——显式给
    # LZH_BACKEND_PORT=8000，让门禁地址与真后端一致，不是绕过探测。
    ap.add_argument("--backend-port", default="8000")
    ap.add_argument("--out", default="")
    ap.add_argument("--reuse", action="store_true", help="把上一轮 session_out 传给下一轮")
    args = ap.parse_args()

    if args.backend_port:
        os.environ["LZH_BACKEND_PORT"] = str(args.backend_port)
    cands = pick_candidates(args.model)
    cand = cands[0]
    sid = args.session
    out_path = Path(args.out) if args.out else BACKEND.parent / ".t392-measure.jsonl"
    for i in range(args.runs):
        rec = await one_run(args, cand, sid)
        rec["run"] = i + 1
        if args.reuse and rec.get("session_out"):
            sid = rec["session_out"]
        rec["session_next"] = sid
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        slim = {k: v for k, v in rec.items() if k != "events"}
        print(json.dumps(slim, ensure_ascii=False))
        sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(main())
