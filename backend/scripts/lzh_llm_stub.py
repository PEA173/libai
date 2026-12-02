"""确定性「OpenAI 兼容」模型桩 —— 只给 T-115 的内核工具面联调用。

为什么需要它：本机模型管理里现在是 T-112 的目录外测试模型（nvidia/vendor-unlisted-model-9000），
拿它跑真机是 404，无法证明「内核真的调了梨侧工具」。所以端到端证据把**模型**换成这个桩：
    · 内核（node 真进程）、插件（lib/index.js 真代码）、门禁（FastAPI 真端点）、审计（真库）
      四者都是真的；只有"产生 tool_call 的那颗脑子"是脚本化的（这叫确定性，不叫绕过）。
    · 桩按剧本回答：第 1 轮吐一次 tool_call，第 2 轮把工具结果原样摘进最终文本，
      于是 stdout 里能看到**真库数据**（作品标题），审计里能看到**真调用**。

用法（由 dsh/lzh-plugin/verify-tools.sh 拉起，不要手工改端口）：
    python backend/scripts/lzh_llm_stub.py --port 8731 --tool lzh_query_novels --args '{"keyword":""}'

红线：它只监听 127.0.0.1，只实现 /v1/chat/completions 的 SSE 形态，不读任何文件、不碰数据库。
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _sse(payload: dict) -> bytes:
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")


def _chunk(delta: dict, finish_reason=None, usage: dict | None = None) -> dict:
    body = {"choices": [{"delta": delta, "index": 0, "finish_reason": finish_reason}]}
    if usage is not None:
        body["usage"] = usage
    return body


class _Handler(BaseHTTPRequestHandler):
    tool_name = "lzh_query_novels"
    tool_args = "{}"
    final_prefix = "内核工具面联调"

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - 桩的日志走 stderr，别混进 stdout
        sys.stderr.write("[llm-stub] " + (fmt % args) + "\n")

    def _read_json(self) -> dict:
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {}

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_response(404)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return

        body = self._read_json()
        messages = body.get("messages") or []
        tool_messages = [m for m in messages if str(m.get("role")) == "tool"]
        offered = [
            str((t.get("function") or {}).get("name") or "")
            for t in (body.get("tools") or [])
            if isinstance(t, dict)
        ]
        sys.stderr.write(
            "[llm-stub] round messages=%d tool_results=%d offered_tools=%s\n"
            % (len(messages), len(tool_messages), ",".join(offered) or "(none)")
        )

        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()

        if not tool_messages:
            # 第 1 轮：要求调用梨侧工具（工具名必须真在内核下发的 tools 里）
            frames = [
                _chunk({"role": "assistant", "content": ""}),
                _chunk({
                    "tool_calls": [{
                        "index": 0,
                        "id": "call_lzh_1",
                        "type": "function",
                        "function": {"name": self.tool_name, "arguments": self.tool_args},
                    }],
                }),
                _chunk({}, finish_reason="tool_calls"),
            ]
        else:
            # 第 2 轮：把工具结果摘进最终答复（stdout 因此带真库数据）
            latest = str(tool_messages[-1].get("content") or "")
            excerpt = latest.strip().replace("\n", " ")[:600]
            frames = [
                _chunk({"role": "assistant", "content": ""}),
                _chunk({"content": self.final_prefix + "：工具返回 = " + excerpt}),
                _chunk({}, finish_reason="stop", usage={"prompt_tokens": 1, "completion_tokens": 1}),
            ]
        for frame in frames:
            self.wfile.write(_sse(frame))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-115 内核工具面联调用的确定性模型桩")
    parser.add_argument("--port", type=int, default=8731)
    parser.add_argument("--tool", default="lzh_query_novels")
    parser.add_argument("--args", default="{}")
    parser.add_argument("--prefix", default="内核工具面联调")
    ns = parser.parse_args(argv)

    _Handler.tool_name = ns.tool
    _Handler.tool_args = ns.args
    _Handler.final_prefix = ns.prefix
    server = ThreadingHTTPServer(("127.0.0.1", ns.port), _Handler)
    sys.stderr.write(
        "[llm-stub] listening on http://127.0.0.1:%d/v1 (tool=%s)\n" % (ns.port, ns.tool)
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
