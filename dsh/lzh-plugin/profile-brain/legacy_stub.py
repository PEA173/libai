"""T-117C：legacy 冒烟用的确定性模型桩（OpenAI 兼容，JSON 与 SSE 两种形态都答）。

为什么单独一个文件：backend/scripts/lzh_llm_stub.py 只实现 SSE（内核走流式），而
legacy 链路是 llm_helper.call_llm（请求体 "stream": False）。本桩只做一件事：把
/v1/chat/completions 答成一句固定文本，于是「ASSISTANT_ENGINE 恢复成 legacy 后旧链路
仍正常」这条冒烟既不依赖外网、也不消耗真实配额。

红线：只监听 127.0.0.1；不读任何文件、不碰数据库、不记录任何密钥。
用法（由 dsh/lzh-plugin/verify-brain.sh 拉起）：python profile-brain/legacy_stub.py --port 8732
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_TEXT = "legacy-ok"


def _json_reply(model: str, text: str) -> bytes:
    return json.dumps(
        {
            "id": "chatcmpl-lzh-stub",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model or "legacy-stub-model",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _sse_reply(model: str, text: str) -> bytes:
    def frame(delta: dict, finish=None) -> bytes:
        body = {"choices": [{"delta": delta, "index": 0, "finish_reason": finish}]}
        return ("data: " + json.dumps(body, ensure_ascii=False) + "\n\n").encode("utf-8")

    return b"".join(
        [
            frame({"role": "assistant", "content": ""}),
            frame({"content": text}),
            frame({}, "stop"),
            b"data: [DONE]\n\n",
        ]
    )


class _Handler(BaseHTTPRequestHandler):
    text = _TEXT
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - 桩日志走 stderr，别混进 stdout
        sys.stderr.write("[legacy-stub] " + (fmt % args) + "\n")

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_response(404)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            body = {}
        model = str(body.get("model") or "")
        sys.stderr.write(
            "[legacy-stub] round messages=%d stream=%s\n"
            % (len(body.get("messages") or []), bool(body.get("stream")))
        )
        stream = bool(body.get("stream"))
        payload = _sse_reply(model, self.text) if stream else _json_reply(model, self.text)
        self.send_response(200)
        self.send_header(
            "content-type", "text/event-stream" if stream else "application/json"
        )
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-117C legacy 冒烟用的确定性模型桩")
    parser.add_argument("--port", type=int, default=8732)
    parser.add_argument("--text", default=_TEXT)
    ns = parser.parse_args(argv)
    _Handler.text = ns.text
    server = ThreadingHTTPServer(("127.0.0.1", ns.port), _Handler)
    sys.stderr.write("[legacy-stub] listening on http://127.0.0.1:%d/v1\n" % ns.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
