#!/usr/bin/env python3
"""幂等为打包版 DSH (@deepseek-ai/dsh-headless) 应用并校验 P-09 实时流式补丁。

用法：
  python scripts/release/patch_dsh_json_stream.py           # 幂等打补丁并校验
  python scripts/release/patch_dsh_json_stream.py --check   # 仅校验，不修改文件
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATTERN = str(
    REPO_ROOT
    / "backend"
    / "dsh-runtime"
    / "node_modules"
    / "@deepseek-ai"
    / "dsh-headless"
    / "lib"
    / "json-stream-*.js"
)

MARKER = 'ctx.on("agent/assistant-stream", onAssistantStream, { global: true })'

OLD_BLOCK_1 = """function projectJsonRun(ctx, agent, sink, options = {}) {
\tconst maxStringBytes = options.maxStringBytes ?? 8192;
\tlet disposed = false;
\tlet stepUsage = {
\t\tusage: void 0,
\t\tcomplete: true
\t};
\tconst write = (event) => {
\t\tsink.write(`${boundJsonLine(event, maxStringBytes)}\\n`);
\t};
\tconst onSessionEvent = (session, event) => {
\t\tif (session !== agent.session) return;
\t\tswitch (event.type) {
\t\t\tcase "turn/start":
\t\t\t\twrite({
\t\t\t\t\ttype: "status",
\t\t\t\t\tphase: "turn_start",
\t\t\t\t\tturn: event.data.turn
\t\t\t\t});
\t\t\t\treturn;
\t\t\tcase "step/start":
\t\t\t\twrite({
\t\t\t\t\ttype: "status",
\t\t\t\t\tphase: "step_start",
\t\t\t\t\tturn: event.data.turn,
\t\t\t\t\tstep: event.data.step
\t\t\t\t});
\t\t\t\treturn;
\t\t\tcase "assistant/attempt":
\t\t\t\tstepUsage = addUsage(stepUsage, streamUsage(event.data.stream));
\t\t\t\treturn;
\t\t\tcase "assistant/message":
\t\t\t\tstepUsage = addUsage(stepUsage, event.data.usage ?? streamUsage(event.data.stream));
\t\t\t\tfor (const block of event.data.message.content) if (block.type === "reasoning") write({
\t\t\t\t\ttype: "thinking",
\t\t\t\t\ttext: block.text
\t\t\t\t});
\t\t\t\telse if (block.type === "text") write({
\t\t\t\t\ttype: "text",
\t\t\t\t\ttext: block.text
\t\t\t\t});
\t\t\t\treturn;"""

NEW_BLOCK_1 = """function projectJsonRun(ctx, agent, sink, options = {}) {
\tconst maxStringBytes = options.maxStringBytes ?? 8192;
\tlet disposed = false;
\tlet currentStep = 0;
\tlet stepStreamedText = false;
\tlet stepStreamedThinking = false;
\tlet stepUsage = {
\t\tusage: void 0,
\t\tcomplete: true
\t};
\tconst write = (event) => {
\t\tsink.write(`${boundJsonLine(event, maxStringBytes)}\\n`);
\t};
\tconst onAssistantStream = (payload) => {
\t\tif (disposed || !payload || payload.agent !== agent) return;
\t\tconst frame = payload.frame;
\t\tif (!frame) return;
\t\tif (frame.type === "start") {
\t\t\tif (typeof frame.step === "number") currentStep = frame.step;
\t\t\tif (stepStreamedText || stepStreamedThinking) {
\t\t\t\twrite({ type: "text_retract", step: currentStep });
\t\t\t}
\t\t\tstepStreamedText = false;
\t\t\tstepStreamedThinking = false;
\t\t\treturn;
\t\t}
\t\tif (frame.type === "chunk" && frame.chunk) {
\t\t\tconst ch = frame.chunk;
\t\t\tif (ch.type === "text-delta" && typeof ch.text === "string" && ch.text.length > 0) {
\t\t\t\tstepStreamedText = true;
\t\t\t\twrite({ type: "text_delta", text: ch.text, step: currentStep });
\t\t\t} else if (
\t\t\t\t(ch.type === "reasoning-delta" || ch.type === "thinking-delta") &&
\t\t\t\ttypeof ch.text === "string" &&
\t\t\t\tch.text.length > 0
\t\t\t) {
\t\t\t\tstepStreamedThinking = true;
\t\t\t\twrite({ type: "thinking_delta", text: ch.text, step: currentStep });
\t\t\t}
\t\t}
\t};
\tconst onSessionEvent = (session, event) => {
\t\tif (session !== agent.session) return;
\t\tswitch (event.type) {
\t\t\tcase "turn/start":
\t\t\t\twrite({
\t\t\t\t\ttype: "status",
\t\t\t\t\tphase: "turn_start",
\t\t\t\t\tturn: event.data.turn
\t\t\t\t});
\t\t\t\treturn;
\t\t\tcase "step/start":
\t\t\t\tcurrentStep = event.data.step ?? currentStep;
\t\t\t\tstepStreamedText = false;
\t\t\t\tstepStreamedThinking = false;
\t\t\t\twrite({
\t\t\t\t\ttype: "status",
\t\t\t\t\tphase: "step_start",
\t\t\t\t\tturn: event.data.turn,
\t\t\t\t\tstep: event.data.step
\t\t\t\t});
\t\t\t\treturn;
\t\t\tcase "assistant/attempt":
\t\t\t\tstepUsage = addUsage(stepUsage, streamUsage(event.data.stream));
\t\t\t\treturn;
\t\t\tcase "assistant/message":
\t\t\t\tstepUsage = addUsage(stepUsage, event.data.usage ?? streamUsage(event.data.stream));
\t\t\t\tfor (const block of event.data.message.content) if (block.type === "reasoning") write({
\t\t\t\t\ttype: "thinking",
\t\t\t\t\ttext: block.text,
\t\t\t\t\t...stepStreamedThinking ? { streamed: true } : {}
\t\t\t\t});
\t\t\t\telse if (block.type === "text") write({
\t\t\t\t\ttype: "text",
\t\t\t\t\ttext: block.text,
\t\t\t\t\t...stepStreamedText ? { streamed: true } : {}
\t\t\t\t});
\t\t\t\tstepStreamedText = false;
\t\t\t\tstepStreamedThinking = false;
\t\t\t\treturn;"""

OLD_BLOCK_2 = """\tconst stopSession = ctx.on("session/event", onSessionEvent);
\treturn {
\t\tfinish(text, reason) {
\t\t\tif (disposed) return;
\t\t\tsink.write(`${JSON.stringify({
\t\t\t\ttype: "final",
\t\t\t\tsessionId: agent.id,
\t\t\t\treason: reason ?? null,
\t\t\t\ttext
\t\t\t})}\\n`);
\t\t},
\t\tdispose() {
\t\t\tdisposed = true;
\t\t\tstopSession();
\t\t}
\t};"""

NEW_BLOCK_2 = """\tconst stopSession = ctx.on("session/event", onSessionEvent);
\tconst stopStream = ctx.on("agent/assistant-stream", onAssistantStream, { global: true });
\treturn {
\t\tfinish(text, reason) {
\t\t\tif (disposed) return;
\t\t\tsink.write(`${JSON.stringify({
\t\t\t\ttype: "final",
\t\t\t\tsessionId: agent.id,
\t\t\t\treason: reason ?? null,
\t\t\t\ttext
\t\t\t})}\\n`);
\t\t},
\t\tdispose() {
\t\t\tdisposed = true;
\t\t\tstopStream();
\t\t\tstopSession();
\t\t}
\t};"""


def find_target(explicit: str | None = None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.is_file():
            raise FileNotFoundError(f"指定的 json-stream 文件不存在: {p}")
        return p
    matches = sorted(glob.glob(DEFAULT_PATTERN))
    if not matches:
        raise FileNotFoundError(f"未找到打包版 DSH json-stream 文件: {DEFAULT_PATTERN}")
    return Path(matches[0])


def is_patched(text: str) -> bool:
    return (
        MARKER in text
        and '"text_delta"' in text
        and '"thinking_delta"' in text
        and '"text_retract"' in text
    )


def patch_file(target: Path, check_only: bool = False) -> int:
    text = target.read_text(encoding="utf-8")
    if is_patched(text):
        print(f"[patch_dsh_json_stream] OK (already patched): {target}")
        return 0
    if check_only:
        print(f"[patch_dsh_json_stream] FAIL (missing P-09 live delta patch): {target}", file=sys.stderr)
        return 1

    norm = text.replace("\r\n", "\n")
    if OLD_BLOCK_1 not in norm or OLD_BLOCK_2 not in norm:
        print(f"[patch_dsh_json_stream] FAIL (upstream snippet mismatch): {target}", file=sys.stderr)
        return 2

    patched = norm.replace(OLD_BLOCK_1, NEW_BLOCK_1, 1).replace(OLD_BLOCK_2, NEW_BLOCK_2, 1)
    if "\r\n" in text:
        patched = patched.replace("\n", "\r\n")
    target.write_text(patched, encoding="utf-8")

    # 语法校验
    res = subprocess.run(["node", "--check", str(target)], capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[patch_dsh_json_stream] FAIL (node --check failed): {res.stderr}", file=sys.stderr)
        return 3

    print(f"[patch_dsh_json_stream] PATCHED & VERIFIED: {target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="仅校验补丁是否在位，不修改文件")
    parser.add_argument("--file", default=None, help="显式指定 json-stream-*.js 路径")
    args = parser.parse_args()
    try:
        target = find_target(args.file)
    except FileNotFoundError as exc:
        print(f"[patch_dsh_json_stream] ERROR: {exc}", file=sys.stderr)
        return 1
    return patch_file(target, check_only=args.check)


if __name__ == "__main__":
    raise SystemExit(main())
