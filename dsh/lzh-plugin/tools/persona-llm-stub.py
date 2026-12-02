"""确定性「OpenAI 兼容」录制桩 —— verify-persona.sh 用它抓**模型真正收到的系统提示词**。

为什么要有它：人设泄漏的根因在"下发给模型的那段提示词"里（profile 覆盖 system-prompt），
而真模型跑出来的句子是概率的，不适合当闸门。于是：
  · 内核（node 真进程）、插件（真代码）、profile 装配（真 patch 链）、system-prompt
    插件（真 provider）全部是真的；
  · 只有"读提示词并回一句话"的那颗脑子换成本桩：它把每次请求的**完整 body** 落到
    --record 指定的文件，然后回一句固定文本（不吐 tool_call，避免拉起门禁依赖）。
闸门随后对落盘的 system prompt 做确定性断言：我们的 persona 在、禁词不在。

用法（由 verify-persona.sh 拉起，不要手工改端口）：
    python dsh/lzh-plugin/tools/persona-llm-stub.py --port 8733 --record <out>/req.jsonl

红线：只监听 127.0.0.1，只实现 /v1/chat/completions，不读任何业务文件、不碰数据库。
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECORD_PATH = ""
REPLY = "收到。"


def _sse(payload: dict) -> bytes:
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - 桩日志走 stderr，别混进 stdout
        sys.stderr.write("[persona-stub] " + (fmt % args) + "\n")

    def _read_body(self) -> bytes:
        length = int(self.headers.get("content-length") or 0)
        return self.rfile.read(length) if length else b"{}"

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
        raw = self._read_body()
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_response(404)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return

        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            body = {"_raw": raw.decode("utf-8", "replace")}

        if RECORD_PATH:
            with open(RECORD_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(body, ensure_ascii=False) + "\n")

        stream = body.get("stream") is not False
        if not stream:
            payload = json.dumps({
                "id": "chatcmpl-persona",
                "object": "chat.completion",
                "model": str(body.get("model") or "persona-stub"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": REPLY},
                             "finish_reason": "stop"}],
            }, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        for frame in (
            {"choices": [{"delta": {"role": "assistant", "content": ""}, "index": 0, "finish_reason": None}]},
            {"choices": [{"delta": {"content": REPLY}, "index": 0, "finish_reason": None}]},
            {"choices": [{"delta": {}, "index": 0, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ):
            self.wfile.write(_sse(frame))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main(argv: list[str] | None = None) -> int:
    global RECORD_PATH, REPLY
    parser = argparse.ArgumentParser(description="verify-persona.sh 的确定性录制桩")
    parser.add_argument("--port", type=int, default=8733)
    parser.add_argument("--record", default="")
    parser.add_argument("--reply", default="收到。")
    ns = parser.parse_args(argv)
    RECORD_PATH = ns.record
    REPLY = ns.reply
    server = ThreadingHTTPServer(("127.0.0.1", ns.port), _Handler)
    sys.stderr.write("[persona-stub] listening on http://127.0.0.1:%d/v1 record=%s\n" % (ns.port, RECORD_PATH))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
