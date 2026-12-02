"""T-175：内核工具调用前置门禁（P-05 补丁）的证据链。

钉住的命题（全部在**真内核注册表** ToolRuntime 上跑，不是看源码猜）：
  a. 原生 read 被门禁拒绝 ⇒ handler 零调用（标记文件不存在）+ 模型只看到人话理由
  b. 原生 bash/pwsh 被门禁拒绝 ⇒ 命令未执行（标记文件不存在）
  c. 放行 ⇒ handler 真执行，且结果摘要回报到梨侧审计端点（POST /api/agent/audit）
  d. 门禁不可达 ⇒ 不执行 + 中性文案（不含 fetch failed / 端口 / 端点名）
  e. 授权往返超时（桩 3s）⇒ 不执行（内核 2s 就断）
  f. 同一轮相同工具+参数复用一次授权裁决（两次调用只往返一次）
  g. 梨侧插件的 5 个工具**没有双重授权**（内核让位 + 插件自调 authorize，每次只往返一次）
  h. 补丁 --check 可应用、--status 显示 applied、meta 声明完整；让位名单与 tool-face.json 一致
反向验证：把回调短路成永远放行 ⇒ a/b 必红；把"门禁失败即放行" ⇒ d 必红。

为什么这么测：本任务的断言是"调用前拦住、handler 零调用"。只有在真 ToolRuntime 上跑一次，
才能证明拦截点真的在 tool.execute() 之前；用标记文件而不是日志，是因为日志可以事后补。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DSH_SRC = Path(os.environ.get("LZH_DSH_SRC") or r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3")
HARNESS = REPO / "dsh" / "lzh-plugin" / "tests" / "kernel-gate-harness.mjs"
TOOLS_LIB = DSH_SRC / "packages" / "core" / "tools" / "lib" / "index.js"
PATCH_FILE = REPO / "dsh" / "patches" / "P-05-kernel-tool-gate.patch"
META_FILE = REPO / "dsh" / "patches" / "P-05-kernel-tool-gate.meta.json"
FACE_FILE = REPO / "dsh" / "lzh-plugin" / "tool-face.json"
# T-142 打开写面后，2 个写工具的内核让位名单由 P-07 追加（T-189 授权：判据取「P-05 字面量 ∪ P-07 add() 名单」）
PATCH_FILE_WRITE = REPO / "dsh" / "patches" / "P-07-write-face-kernel-yield.patch"
# T-338 的浏览器动作面（4 个工具）与写面同法：P-08 追加到让位名单（判据取三份补丁的并集）
PATCH_FILE_BROWSER = REPO / "dsh" / "patches" / "P-08-browser-face-kernel-yield.patch"
NODE = os.environ.get("LZH_NODE") or shutil.which("node") or "node"
NEUTRAL = "这一步没有通过检查，未执行"
CLOSED_PORT_GATE = "http://127.0.0.1:1/api/agent/authorize"

pytestmark = pytest.mark.skipif(
    not Path(NODE).exists() and shutil.which(str(NODE)) is None,
    reason="需要 node 才能驱动真内核注册表",
)


# --------------------------------------------------------------------------- 桩门禁
class FakeGate:
    """梨侧 authorize + audit + 领域端点的最小桩。

    数的是**往返次数**：authorize 一条 = 一次真实授权往返。审计与领域端点分表记。
    """

    def __init__(self, *, mode: str = "allow", message: str = "这一步超出你当前的权限范围，未执行",
                 delay: float = 0.0):
        self.mode = mode
        self.message = message
        self.delay = delay
        self.authorize: list[dict] = []
        self.audit: list[dict] = []
        self.tools: list[tuple[str, dict]] = []
        # T-351：原始路径全量留档。只按后缀（endswith("/audit")）记账会放过
        # /api/agent/api/agent/audit 这种拼错的地址 —— 那正是 P-05 当年漏网的原因。
        self.paths: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *_args):  # 桩的日志不能混进被测输出
                return

            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = {}
                path = self.path.split("?", 1)[0]
                outer.paths.append(path)
                # 先记账再睡：超时用例要证明"请求确实发出去了，只是没等到回包"
                if path.endswith("/authorize"):
                    outer.authorize.append(body)
                    if outer.delay:
                        time.sleep(outer.delay)
                elif path.endswith("/audit"):
                    outer.audit.append(body)
                    if outer.delay:
                        time.sleep(outer.delay)
                else:
                    outer.tools.append((path, body))
                    if outer.delay:
                        time.sleep(outer.delay)
                if path.endswith("/authorize"):
                    if outer.mode == "http500":
                        status, payload = 500, {"allowed": False, "message": ""}
                    elif outer.mode == "deny":
                        status, payload = 200, {"code": 0, "success": False,
                                                "allowed": False, "message": outer.message, "data": {}}
                    else:
                        status, payload = 200, {"code": 0, "success": True,
                                                "allowed": True, "message": "放行", "data": {}}
                elif path.endswith("/audit"):
                    status, payload = 200, {"code": 0, "success": True}
                else:
                    status, payload = 200, {"code": 0, "success": True, "allowed": True,
                                            "message": "放行", "data": {"count": 0, "items": []}}
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    @property
    def gate_url(self) -> str:
        return self.base + "/api/agent/authorize"

    def __enter__(self) -> "FakeGate":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.server.shutdown()
        self.server.server_close()


# --------------------------------------------------------------------------- 跑内核探针
def run_harness(*, gate_url: str, tool: str = "read", args: dict | None = None,
                marker: Path | None = None, repeat: int = 1, lib: Path | None = None,
                with_plugin: bool = False, timeout: int = 90) -> tuple[dict | None, subprocess.CompletedProcess]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("LZH_")}
    env["DSH_SRC"] = str(DSH_SRC)
    env["PYTHONIOENCODING"] = "utf-8"
    env["LZH_PROFILE"] = "lzh-assistant"
    if gate_url:
        env["LZH_GATE_URL"] = gate_url
    cmd = [str(NODE), str(HARNESS), "--tool", tool,
           "--args", json.dumps(args or {}, ensure_ascii=False), "--repeat", str(repeat)]
    if marker is not None:
        cmd += ["--marker", str(marker)]
    if lib is not None:
        cmd += ["--lib", str(lib)]
    if with_plugin:
        cmd += ["--with-plugin"]
    proc = subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    payload = None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except ValueError:
                continue
    return payload, proc


def _flip_lib(tmp_path: Path, replacements: list[tuple[str, str]]) -> Path:
    """把已构建产物拷一份并翻转一行判定 —— 反向验证专用（checkout 一个字节都不动）。"""
    text = TOOLS_LIB.read_text(encoding="utf-8")
    for old, new in replacements:
        assert old in text, f"反向验证锚点不在构建产物里：{old}"
        text = text.replace(old, new)
    # 必须放在原产物旁边：构建产物 import 的是裸包名（@deepseek-ai/cordis 等），
    # 放到临时目录会 ERR_MODULE_NOT_FOUND。测完由调用方 finally 删掉，绝不覆盖原产物。
    out = TOOLS_LIB.parent / ("index.t175flip-%d-%d.js" % (os.getpid(), len(replacements)))
    out.write_text(text, encoding="utf-8")
    return out


# --------------------------------------------------------------------------- a / b
def test_a_原生read被拒绝时handler零调用(tmp_path):
    marker = tmp_path / "read-executed.marker"
    with FakeGate(mode="deny") as gate:
        payload, proc = run_harness(gate_url=gate.gate_url, tool="read",
                                    args={"path": "C:/windows/win.ini"}, marker=marker)
    assert payload is not None, proc.stderr[-2000:]
    assert not marker.exists(), "handler 被执行了：门禁没有拦在 dispatch 之前"
    call = payload["calls"][0]
    assert call["isError"] is True
    assert "HANDLER_RAN" not in call["text"]
    assert "这一步超出你当前的权限范围，未执行" in call["text"], call["text"]
    assert len(gate.authorize) == 1
    body = gate.authorize[0]
    assert body["tool"] == "read" and body["source"] == "kernel"
    assert body["profile"] == "lzh-assistant"
    assert str(body["args_digest"]).startswith("fnv1a-")
    assert gate.audit == [], "被拒绝的调用不该报审计成功"


def test_b_原生shell被拒绝时命令未执行(tmp_path):
    for tool in ("bash", "pwsh"):
        marker = tmp_path / f"shell-executed-{tool}.marker"
        with FakeGate(mode="deny") as gate:
            payload, proc = run_harness(gate_url=gate.gate_url, tool=tool,
                                        args={"command": "echo T175 > " + marker.name}, marker=marker)
        assert payload is not None, proc.stderr[-2000:]
        assert not marker.exists(), f"{tool} 的命令被执行了"
        assert payload["calls"][0]["isError"] is True
        assert len(gate.authorize) == 1


# --------------------------------------------------------------------------- c
def test_c_放行后真执行且结果摘要回报审计(tmp_path):
    marker = tmp_path / "allowed.marker"
    with FakeGate(mode="allow") as gate:
        payload, proc = run_harness(gate_url=gate.gate_url, tool="read",
                                    args={"path": "a.txt"}, marker=marker)
    assert payload is not None, proc.stderr[-2000:]
    assert marker.exists(), "放行后 handler 没有执行"
    call = payload["calls"][0]
    assert call["isError"] is False and "HANDLER_RAN:read" in call["text"]
    assert len(gate.authorize) == 1
    assert len(gate.audit) == 1, "执行后没有回报审计"
    row = gate.audit[0]
    assert row["tool"] == "read" and row["profile"] == "lzh-assistant"
    assert row["success"] is True
    assert "HANDLER_RAN:read" in row["result_summary"]
    assert str(row["result_digest"]).startswith("fnv1a-")


def test_c2_梨侧审计端点把内核回报落库():
    import asyncio

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.agent import agent_router
    from app.core.tool_audit import ToolAuditLog

    # 与 main.py 的挂载一致（prefix="/api"）：真实地址就是 /api/agent/audit
    # 测试环境把 DATABASE_PATH 指到会话临时库（tests/conftest.py autouse），
    # 先把审计表按**生产同一段 DDL**建出来（ensure_table 就是业务代码那条路径）。
    asyncio.run(ToolAuditLog.ensure_table())
    mini = FastAPI()
    mini.include_router(agent_router, prefix="/api")
    client = TestClient(mini)
    session_id = "t175-audit-%d" % int(time.time() * 1000)
    response = client.post("/api/agent/audit", json={
        "source": "kernel", "profile": "lzh-assistant", "tool": "read",
        "args_digest": "fnv1a-deadbeef-3", "result_digest": "fnv1a-cafe0001-9",
        "result_summary": "HANDLER_RAN:read:a.txt", "success": True,
        "permission_level": "KERNEL", "session_id": session_id,
    })
    assert response.status_code == 200 and response.json()["success"] is True, response.text
    rows = asyncio.run(ToolAuditLog.query(session_id=session_id, limit=5))
    assert rows, "梨侧审计表里没有这一行"
    row = rows[0]
    assert row["tool_name"] == "read"
    assert row["success"] is True
    assert row["permission_level"] == "KERNEL"
    args = json.loads(row["arguments"])
    assert args["profile"] == "lzh-assistant" and args["tier"] == "global"
    assert "HANDLER_RAN:read" in json.dumps(json.loads(row["result"]), ensure_ascii=False)


# --------------------------------------------------------------------------- d / e
def test_d_门禁不可达时不执行且文案中性(tmp_path):
    marker = tmp_path / "unreachable.marker"
    payload, proc = run_harness(gate_url=CLOSED_PORT_GATE, tool="read",
                                args={"path": "a.txt"}, marker=marker)
    assert payload is not None, proc.stderr[-2000:]
    assert not marker.exists(), "门禁不可达竟然还执行了（fail-open）"
    call = payload["calls"][0]
    assert call["isError"] is True
    assert call["text"] == "Error: " + NEUTRAL, call["text"]
    for leak in ("fetch failed", "ECONN", "127.0.0.1", "8000", "/api/agent/authorize", "authorize", ":1/"):
        assert leak not in call["text"], f"中性文案里漏出了 {leak}: {call['text']}"
    assert "DENY(unreachable)" in proc.stderr
    assert "lzh-gate" in proc.stderr


def test_e_授权往返超时不执行(tmp_path):
    marker = tmp_path / "timeout.marker"
    with FakeGate(mode="allow", delay=3.0) as gate:
        started = time.monotonic()
        payload, proc = run_harness(gate_url=gate.gate_url, tool="read",
                                    args={"path": "a.txt"}, marker=marker)
        elapsed = time.monotonic() - started
    assert payload is not None, proc.stderr[-2000:]
    assert not marker.exists(), "超时后仍然执行了（fail-open）"
    call = payload["calls"][0]
    assert call["isError"] is True and call["text"] == "Error: " + NEUTRAL
    assert call["elapsedMs"] < 2900, f"内核没有在 2s 断掉：{call['elapsedMs']}ms"
    assert elapsed < 6
    assert len(gate.authorize) == 1, "超时用例里门禁请求本身应该已经发出"


# --------------------------------------------------------------------------- f
def test_f_同一轮重复调用复用授权(tmp_path):
    marker = tmp_path / "dedupe.marker"
    with FakeGate(mode="allow") as gate:
        payload, proc = run_harness(gate_url=gate.gate_url, tool="read",
                                    args={"path": "same.txt"}, marker=marker, repeat=2)
    assert payload is not None, proc.stderr[-2000:]
    assert marker.exists()
    assert len(payload["calls"]) == 2 and all(not c["isError"] for c in payload["calls"])
    assert len(gate.authorize) == 1, f"相同工具+参数重复往返了 {len(gate.authorize)} 次"
    assert any("REUSE read" in line for line in payload["gateLog"]), payload["gateLog"]


# --------------------------------------------------------------------------- g
def test_g_插件5个工具没有双重授权(tmp_path):
    """内核让位 + 插件自调 authorize ⇒ 每次调用只有一次授权往返。"""
    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    kernel_names = [item["kernel"] for item in face["tools"]]
    assert kernel_names, "tool-face.json 里没有声明工具面"
    with FakeGate(mode="allow") as gate:
        payload, proc = run_harness(gate_url=gate.gate_url, tool=kernel_names[0],
                                    args={}, with_plugin=True)
    assert payload is not None, proc.stderr[-2000:]
    assert not payload["calls"][0]["isError"], payload["calls"][0]
    assert len(gate.authorize) == 1, f"授权往返 {len(gate.authorize)} 次（双重授权）"
    assert len(gate.tools) == 1, "领域端点调用次数不是 1"
    assert not any(kernel_names[0] in line for line in payload["gateLog"]), (
        "内核侧又拦了一次自带门禁的工具面：" + json.dumps(payload["gateLog"], ensure_ascii=False))


# --------------------------------------------------------------------------- h
def test_h_补丁check能过且让位名单与契约一致():
    meta = json.loads(META_FILE.read_text(encoding="utf-8"))
    assert meta["files"] == ["packages/core/tools/src/types.ts",
                             "packages/core/tools/src/index.ts"]
    for key in ("invalidation", "rebuild", "derived", "beforeSha256", "postchecks"):
        assert meta.get(key), f"meta 缺少 {key}"
    assert "唯一的『pre-execute 之后、tool.execute 之前』位置" in meta["invalidation"], \
        "invalidation 判据必须写清『上游改了这个执行点就失效』"

    status = subprocess.run(["python", "backend/scripts/dsh_patch.py", "--status"],
                            cwd=str(REPO), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=180)
    assert status.returncode == 0, status.stdout + status.stderr
    applied = "P-05 order=50  applied" in status.stdout
    assert applied or "P-05 order=50  absent" in status.stdout, status.stdout
    if not applied:
        # 只有上游基线才谈得上"试打"；打过之后的树必然在同一处报冲突（那是引擎的语义）。
        done = subprocess.run(["python", "backend/scripts/dsh_patch.py", "--check", "--only", "P-05"],
                              cwd=str(REPO), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        assert done.returncode == 0, done.stdout + done.stderr
        assert "--check 结论：全部可应用" in done.stdout
    # 已应用 ⇒ 产物里必须有门禁（否则等于"补丁在位、运行时没生效"）
    lib_text = TOOLS_LIB.read_text(encoding="utf-8")
    assert "lzh-gate" in lib_text and "这一步没有通过检查，未执行" in lib_text
    # T-351：审计地址改为「剥掉 /authorize 再接 /audit」，产物里应是 LZH_AUDIT_SUFFIX 段后缀。
    # 只断言**代码行**：注释里为了记教训写下了错误拼法，整份产物做 not-in 会被自己绊倒。
    audit_lines = [ln for ln in lib_text.splitlines() if "return gate ? gate.replace" in ln]
    assert len(audit_lines) == 1, audit_lines
    assert "LZH_AUDIT_SUFFIX" in audit_lines[0] and "api/agent/api/agent" not in audit_lines[0]

    # 让位名单 = P-05 的 Set 字面量 ∪ P-07 追加的写工具名（T-142 之后契约有 7 个内核名）。
    # 判据双向：契约里有而两个补丁都没声明 ⇒ 漏声明；补丁声明了而契约没有 ⇒ 多声明。
    face_doc = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    contract = {item["kernel"] for item in face_doc["tools"]}
    # T-338：浏览器动作面在 browser_tools.items（不在 tools 里），同样要求内核让位
    contract |= {
        item["kernel"] for item in (face_doc.get("browser_tools") or {}).get("items") or []
    }
    declared: set[str] = set()

    patch_text = PATCH_FILE.read_text(encoding="utf-8")
    begin = patch_text.index("const LZH_SELF_GATED_TOOLS")
    block = patch_text[begin:patch_text.index("])", begin)]
    for line in block.splitlines():
        # 补丁里新增行带 '+' 前缀（hunk 语法），先去前缀再取字面量
        line = line.strip().lstrip("+").strip().strip(",")
        if line.startswith("'lzh_") and line.endswith("'"):
            declared.add(line.strip("'"))

    write_patch_text = PATCH_FILE_WRITE.read_text(encoding="utf-8")
    for line in write_patch_text.splitlines():
        # P-07 的写法：for (const lzhWriteTool of ['lzh_x', 'lzh_y']) { ...Set.add(lzhWriteTool) }
        line = line.strip().lstrip("+").strip()
        if "of [" in line and "lzh_" in line:
            for name in line.split("[", 1)[1].split("]", 1)[0].split(","):
                name = name.strip().strip("'").strip('"')
                if name.startswith("lzh_"):
                    declared.add(name)
        # P-07 也可能直接写进 Set 字面量（hunk 里带 + 前缀）
        elif line.startswith("'lzh_") and line.endswith("',"):
            declared.add(line.strip(",").strip("'"))

    browser_patch_text = PATCH_FILE_BROWSER.read_text(encoding="utf-8")
    for line in browser_patch_text.splitlines():
        # P-08 的写法与 P-07 同形：for (const lzhBrowserTool of ['lzh_x', ...]) { ...add() }
        line = line.strip().lstrip("+").strip()
        if "of [" in line and "lzh_" in line:
            for name in line.split("[", 1)[1].split("]", 1)[0].split(","):
                name = name.strip().strip("'").strip('"')
                if name.startswith("lzh_"):
                    declared.add(name)

    missing = sorted(contract - declared)
    extra = sorted(declared - contract)
    assert not missing, f"内核让位名单漏声明（契约里有、补丁没声明）: {missing}"
    assert not extra, f"内核让位名单多声明（补丁声明了、契约里没有）: {extra}"


# --------------------------------------------------------------------------- 反向验证
def test_反向验证_短路成永远放行后ab必须红(tmp_path):
    # T-461 起门禁的第一读是 let（等待通道可能改写它），锚点跟着改；语义不变：
    # 翻转之后 allowed 恒真 ⇒ 门禁等于短路成永远放行 ⇒ 前面的拒绝断言必然失效。
    lib = _flip_lib(tmp_path, [("let allowed = record.allowed === true;", "let allowed = true;")])
    try:
        marker = tmp_path / "shortcircuit.marker"
        with FakeGate(mode="deny") as gate:
            payload, proc = run_harness(gate_url=gate.gate_url, tool="read",
                                        args={"path": "a.txt"}, marker=marker, lib=lib)
        assert payload is not None, proc.stderr[-2000:]
        assert marker.exists(), "短路后 handler 仍未执行 ⇒ 说明 a/b 的断言没有穿透力（不可能发生）"
        assert "HANDLER_RAN" in payload["calls"][0]["text"]
    finally:
        lib.unlink(missing_ok=True)


def test_反向验证_门禁失败即放行后d必须红(tmp_path):
    lib = _flip_lib(tmp_path, [(
        '\t\tlzhGateLog("DENY(unreachable) " + toolName + " profile=" + profile + " url=" + url + " 原因=" + reason);\n'
        '\t\treturn {\n\t\t\tallowed: false,',
        '\t\tlzhGateLog("DENY(unreachable) " + toolName + " profile=" + profile + " url=" + url + " 原因=" + reason);\n'
        '\t\treturn {\n\t\t\tallowed: true,',
    )])
    try:
        marker = tmp_path / "failopen.marker"
        payload, proc = run_harness(gate_url=CLOSED_PORT_GATE, tool="read",
                                    args={"path": "a.txt"}, marker=marker, lib=lib)
        assert payload is not None, proc.stderr[-2000:]
        assert marker.exists(), "把『门禁失败即放行』翻上去后仍未执行 ⇒ d 的断言没有穿透力"
    finally:
        lib.unlink(missing_ok=True)
