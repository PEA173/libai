"""T-404：内核侧的「本轮禁用联网」—— 把「关」从提示词级变成**工具面级**。

判据（与 docs/T-404-内核联网禁用.md 一一对应）：

  ① 插件：LZH_WEB_OFF=1 ⇒ 工具面里**没有** web 相关工具（真内核注册表，逐条名单对比）；
  ② 插件：未设 / =0 ⇒ 工具面与改动前**逐条相等**（11 个，一个不多一个不少）；
  ③ 拦截点：禁用时 web_search / web_fetch 在 **dispatch 之前**被拒 ——
     模型拿得到一条中性原因，而 handler 零调用（marker 文件不出现）；
  ④ 桥：web_search=False ⇒ spawn env 带 LZH_WEB_OFF=1；None / True ⇒ 不带（参数化 3 例）；
  ⑤ 接线：两个助手入口（非流式 / 流式）与孵化入口都把 web_search 真的交下去。

为什么用真内核而不是源码正则：本任务的全部断言都是「调不动」。
只有在 patched ToolRuntime 的 prepareExecution → dispatchToolBody 这条真链上跑一次，
「模型看到什么 / handler 有没有被执行」才是事实（探针见 dsh/lzh-plugin/tests/web-off-harness.mjs）。
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core import dsh_bridge

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "dsh" / "lzh-plugin" / "tests" / "web-off-harness.mjs"
PLUGIN_INDEX = REPO / "dsh" / "lzh-plugin" / "lib" / "index.js"
NODE = os.environ.get("LZH_NODE") or shutil.which("node") or "node"

# 改动前的工具面（11 个）：只读 5 + 写 2 + 浏览器 4。
FACE_ALL = [
    "lzh_query_novels",
    "lzh_list_chapters",
    "lzh_read_chapter",
    "lzh_read_outline",
    "lzh_list_characters",
    "lzh_save_chapter_content",
    "lzh_update_outline",
    "lzh_browser_open",
    "lzh_browser_read",
    "lzh_browser_tabs",
    "lzh_browser_close",
]
# 禁网后：浏览器 4 个动作不注册（它们真的会打开任意网址），其余 7 个语义一个字节不改。
FACE_WEB_OFF = [name for name in FACE_ALL if not name.startswith("lzh_browser_")]
# web 相关名字：内核原生 web_search/web_fetch + 梨侧历史 reach_* + MCP/web 变体
WEB_MARKERS = ("web_search", "web_fetch", "reach_")
WEB_OFF_TEXT = "联网已关闭"


def _kernel_src() -> Path:
    """当前部署真正在跑的内核 checkout（与 dsh_bridge._cli_entry 同源，不写死路径）。"""
    return dsh_bridge._cli_entry().resolve().parents[3]


class _AllowAllGate:
    """桩门禁：一律放行，并记下被问过哪些工具（证明调用真的走到了 dispatch 前的那一段）。"""

    def __init__(self) -> None:
        self.tools: list[str] = []
        seen = self.tools

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名约定
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                try:
                    seen.append(str(json.loads(raw or "{}").get("tool") or ""))
                except ValueError:
                    seen.append("")
                body = json.dumps({"allowed": True, "message": "放行", "data": {}}).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/agent/authorize"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _AllowAllGate:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> bool:
        self.httpd.shutdown()
        return False


def _run_harness(tmp_path: Path, web_off: str | None) -> dict:
    """在真内核注册表上跑一次探针，回它的 JSON（不起后端、不联网）。"""
    if not Path(NODE).exists() and shutil.which(NODE) is None:
        pytest.skip("本机没有 node，跳过插件/内核侧用例")
    kernel = _kernel_src()
    if not (kernel / "packages" / "core" / "tools" / "lib" / "index.js").exists():
        pytest.skip(f"内核 checkout 没构建产物，跳过：{kernel}")
    marker_dir = tmp_path / "marker"
    env = {
        key: value
        for key, value in os.environ.items()
        # 父进程里的 LZH_* 一律不继承：否则「未设」这一半根本不是未设
        if not key.startswith("LZH_") and key != "DSH_SRC"
    }
    with _AllowAllGate() as gate:
        env.update({
            "DSH_SRC": str(kernel),
            "LZH_GATE_URL": gate.url,
            "LZH_PROFILE": "lzh-assistant",
        })
        if web_off is not None:
            env["LZH_WEB_OFF"] = web_off
        proc = subprocess.run(
            [NODE, str(HARNESS), "--marker", str(marker_dir)],
            cwd=str(REPO),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
            check=False,
        )
        assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
        gated = list(gate.tools)
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    out["gateCalls"] = gated
    out["stderr"] = proc.stderr
    return out


# ============================================================
# ① / ② / ③：插件侧工具面 + 拦截点（真内核）
# ============================================================

def test_禁网时插件工具面里没有web相关工具(tmp_path):
    """LZH_WEB_OFF=1 ⇒ 浏览器 4 个动作**不注册**；web 相关名字一个都不在面里。"""
    out = _run_harness(tmp_path, "1")

    assert out["pluginTools"] == FACE_WEB_OFF, out["pluginTools"]
    for name in out["pluginTools"]:
        assert not any(marker in name for marker in WEB_MARKERS), name
    dropped = [name for name in FACE_ALL if name not in out["pluginTools"]]
    assert dropped == [
        "lzh_browser_open",
        "lzh_browser_read",
        "lzh_browser_tabs",
        "lzh_browser_close",
    ], dropped
    # 中性文案必须进 stderr（验收可观测：内核日志里看得到「本轮 web 工具已禁用」一行）
    assert "本轮 web 工具已禁用" in out["stderr"], out["stderr"][-1500:]


def test_禁网时web工具看得到但调不动_且handler零调用(tmp_path):
    """工具面级禁网的第二种形态：内核原生的 web_search / web_fetch 仍可见，但被 tools.guard 拒绝。

    这条是本任务的核心：模型能看到工具（schema 还在），调用却**进不了 handler**
    （marker 不出现），拿到的是一条中性原因 —— 不是「提示它别联网」，是「不让它联网」。
    """
    out = _run_harness(tmp_path, "1")

    assert out["providerVisible"] == {"web_search": True, "web_fetch": True, "read": True}, (
        out["providerVisible"],
        "web 工具是内核原生提供方注册的，插件删不掉它们（只能拦），这一条把事实钉住",
    )
    for name in ("web_search", "web_fetch"):
        assert out["calls"][name]["isError"] is True, out["calls"][name]
        assert WEB_OFF_TEXT in out["calls"][name]["text"], out["calls"][name]
        assert out["marker"][name] is False, f"{name} 的 handler 被调用了（拦截点不在 dispatch 之前）"
    # 守卫是窄的：与联网无关的原生工具照旧能执行
    assert out["calls"]["read"]["isError"] is False, out["calls"]["read"]
    assert WEB_OFF_TEXT not in out["calls"]["read"]["text"], out["calls"]["read"]
    assert out["marker"]["read"] is True, "read 应该真的跑过（证明拒绝不是把整个工具面打死）"
    # 拒绝是**本地判定**：被拒的 web 工具一次都不回门禁（零往返）
    assert "web_search" not in out["gateCalls"], out["gateCalls"]
    assert "web_fetch" not in out["gateCalls"], out["gateCalls"]
    assert "read" in out["gateCalls"], out["gateCalls"]


@pytest.mark.parametrize("web_off", [None, "0"])
def test_未设或0时工具面与改动前逐条相等(tmp_path, web_off):
    """默认态**逐条相等**：不注入开关时，工具面 / 可执行性 / 门禁往返全都与改动前一样。"""
    out = _run_harness(tmp_path, web_off)

    assert out["pluginTools"] == FACE_ALL, out["pluginTools"]
    assert out["providerVisible"] == {"web_search": True, "web_fetch": True, "read": True}
    for name in ("web_search", "web_fetch", "read"):
        assert out["calls"][name]["isError"] is False, out["calls"][name]
        assert out["marker"][name] is True, f"{name} 在默认态必须能真的执行"
        assert WEB_OFF_TEXT not in out["calls"][name]["text"], out["calls"][name]
    assert "本轮 web 工具已禁用" not in out["stderr"], "默认态不许出现禁网日志"


# ============================================================
# ④：spawn env（参数化 3 例：None / True / False）
# ============================================================

@pytest.fixture()
def _stubbed_env(monkeypatch):
    """把 _build_env 的「路由同步 / 密钥注入 / 门禁地址」换成桩：只验 env 拼装。"""
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda *a, **k: (True, "stub"))
    monkeypatch.setattr(dsh_bridge, "_inject_provider_key", lambda *a, **k: (True, "stub"))
    monkeypatch.setattr(
        dsh_bridge,
        "resolve_gate_url",
        lambda env=None: ("http://127.0.0.1:9/api/agent/authorize", "stub"),
    )


@pytest.mark.parametrize(
    ("web_search", "expected"),
    [
        (False, "1"),
        (None, None),
        (True, None),
    ],
)
def test_spawn_env按三态参数化(_stubbed_env, web_search, expected):
    env, why = dsh_bridge._build_env(web_search=web_search)
    assert env is not None, why
    if expected is None:
        assert dsh_bridge.WEB_OFF_ENV not in env, "自判 / 强制都不许动 spawn env（保持现行为）"
    else:
        assert env[dsh_bridge.WEB_OFF_ENV] == expected


def test_父进程残留的开关被删掉(_stubbed_env, monkeypatch):
    """父进程里一个旧的 LZH_WEB_OFF=1 不许把「这轮允许联网」悄悄改成「禁网」。"""
    monkeypatch.setenv(dsh_bridge.WEB_OFF_ENV, "1")
    env, _ = dsh_bridge._build_env()
    assert env is not None
    assert dsh_bridge.WEB_OFF_ENV not in env
    env_auto, _ = dsh_bridge._build_env(web_search=None)
    assert dsh_bridge.WEB_OFF_ENV not in env_auto
    env_off, _ = dsh_bridge._build_env(web_search=False)
    assert env_off and env_off[dsh_bridge.WEB_OFF_ENV] == "1"


# ============================================================
# ⑤：接线 —— 两个助手入口 + 孵化入口真的把 web_search 交下去
# ============================================================

def _function_node(tree: ast.Module, name: str) -> ast.AsyncFunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} 不存在")


def _calls_to(node: ast.AST) -> list[ast.Call]:
    return [item for item in ast.walk(node) if isinstance(item, ast.Call)]


def _callee(call: ast.Call) -> str:
    return getattr(call.func, "attr", None) or getattr(call.func, "id", None) or ""


def test_run_assistant_task把三态交给每一次spawn():
    """回退链每一条候选都要带同一个值 —— 换模型不许把「关」换成「开」。"""
    tree = ast.parse(Path(dsh_bridge.__file__).read_text(encoding="utf-8-sig"))
    node = _function_node(tree, "run_assistant_task")
    spawns = [call for call in _calls_to(node) if _callee(call) == "run_dsh_task"]
    assert spawns, "run_assistant_task 里应该有 run_dsh_task 调用"
    for call in spawns:
        passed = {kw.arg: ast.unparse(kw.value) for kw in call.keywords}
        assert passed.get("web_search") == "web_search", (
            f"第 {call.lineno} 行的 spawn 没把 web_search 交下去：{passed}"
        )


def test_stream入口把三态交给spawn_env():
    tree = ast.parse(Path(dsh_bridge.__file__).read_text(encoding="utf-8-sig"))
    node = _function_node(tree, "run_assistant_stream")
    builds = [call for call in _calls_to(node) if _callee(call) == "_build_env"]
    assert builds, "run_assistant_stream 里应该有 _build_env 调用"
    for call in builds:
        passed = {kw.arg: ast.unparse(kw.value) for kw in call.keywords}
        assert passed.get("web_search") == "web_search", (
            f"第 {call.lineno} 行的 _build_env 没收到 web_search：{passed}"
        )


def test_孵化入口按请求的三态传下去():
    """孵化对话的「关」必须真进 spawn：web_search=request.web_search（三态原样交下去）。"""
    path = REPO / "backend" / "app" / "api" / "incubate.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    node = _function_node(tree, "assistant")
    spawns = [call for call in _calls_to(node) if _callee(call) == "run_assistant_task"]
    assert spawns, "孵化 chat 入口应该有一条 run_assistant_task 调用"
    passed = {kw.arg: ast.unparse(kw.value) for kw in spawns[0].keywords}
    assert passed.get("web_search") == "request.web_search", passed
