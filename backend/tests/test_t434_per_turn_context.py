"""T-434：切作品 / 切联网 / 换（同供应商）模型 ⇒ **不重建内核进程**。

判据（与 docs/T-434-常驻去重建.md 一一对应）：

  ① 插件：同一进程内改 env（P-11 的 per-turn 覆盖）⇒ 联网判据与作品作用域**立刻**生效，
     工具面恒定不变（11 个：挂载只发生一次，面不再随开关伸缩）；
  ② 桥：常驻进程身份（signature）不再含作品 / 联网 —— 换这两项不许换 pid；
  ③ 桥：每轮请求体真的带 env 覆盖与 model（这是 P-11 的协议面，傀儡内核可验）；
  ④ 内核补丁 P-11 在位（meta + 产物里都有 per-turn 处理）。

为什么同时有两条证据链：
  · ① 在**真内核注册表**上跑（探针 dsh/lzh-plugin/tests/per-turn-context-harness.mjs），
    "模型看得到但调不动 / 立刻能用"只有跑一次才是事实；
  · ③ 用傀儡内核（与 P-10 同一份行协议），断言的是**我们发出去的请求体**，
    真 node 只会把这两层混在一起，测不出"每轮带没带"。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core import dsh_bridge, dsh_resident

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "dsh" / "lzh-plugin" / "tests" / "per-turn-context-harness.mjs"
PLUGIN_INDEX = REPO / "dsh" / "lzh-plugin" / "lib" / "index.js"
P11_META = REPO / "dsh" / "patches" / "P-11-resident-per-turn-context.meta.json"
P11_PATCH = REPO / "dsh" / "patches" / "P-11-resident-per-turn-context.patch"
NODE = os.environ.get("LZH_NODE") or shutil.which("node") or "node"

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
WEB_OFF_TEXT = "联网已关闭"


def _kernel_src() -> Path:
    """当前部署真正在跑的内核 checkout（与 dsh_bridge._cli_entry 同源，不写死路径）。"""
    return dsh_bridge._cli_entry().resolve().parents[3]


class _RecordingGate:
    """桩门禁：一律放行，并把每次调用的 (tool, scope_novel_id) 记下来。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        seen = self.calls

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名约定
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                try:
                    body = json.loads(raw or "{}")
                except ValueError:
                    body = {}
                seen.append(
                    (str(body.get("tool") or ""), str(body.get("scope_novel_id") or ""))
                )
                reply = json.dumps(
                    {"allowed": True, "message": "放行", "data": {}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/agent/authorize"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _RecordingGate:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> bool:
        self.httpd.shutdown()
        return False


def _run_harness(tmp_path: Path) -> tuple[dict, list[tuple[str, str]]]:
    if not Path(NODE).exists() and shutil.which(NODE) is None:
        pytest.skip("本机没有 node，跳过插件/内核侧用例")
    kernel = _kernel_src()
    if not (kernel / "packages" / "core" / "tools" / "lib" / "index.js").exists():
        pytest.skip(f"内核 checkout 没构建产物，跳过：{kernel}")
    marker_dir = tmp_path / "marker"
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("LZH_") and key != "DSH_SRC"
    }
    with _RecordingGate() as gate:
        env.update({
            "DSH_SRC": str(kernel),
            "LZH_GATE_URL": gate.url,
            "LZH_PROFILE": "lzh-assistant",
        })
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
        calls = list(gate.calls)
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
    return json.loads(proc.stdout.strip().splitlines()[-1]), calls


# ============================================================
# ① 插件侧：同一进程内切作品 / 切联网立刻生效（真内核）
# ============================================================

def test_同一进程内切联网与切作品立刻生效(tmp_path):
    out, calls = _run_harness(tmp_path)
    assert out["ok"] is True

    # 工具面恒定：挂载一次定终身（开关不再伸缩工具面 ⇒ 不需要为它重建进程）
    assert out["face"] == FACE_ALL, out["face"]

    off = out["phases"]["off"]
    on = out["phases"]["on"]
    back = out["phases"]["back"]

    # 关网：原生 web 工具在 dispatch 之前被拒 ⇒ handler 零调用（marker 不出现）
    assert WEB_OFF_TEXT in off["webSearch"]["text"], off["webSearch"]
    assert off["webSearchRan"] is False, "被拒的调用不许留下执行痕迹"
    # 关网：浏览器动作同样被拒（T-404 是"不注册"，T-434 改成"注册但调不动"）
    assert WEB_OFF_TEXT in off["browser"]["text"], off["browser"]

    # 同一进程换成"作品 42 + 开网"：立刻可用（没有任何重载/重建动作）
    assert WEB_OFF_TEXT not in on["webSearch"]["text"], on["webSearch"]
    assert on["webSearchRan"] is True, "开网后 handler 必须真的跑"
    assert WEB_OFF_TEXT not in on["browser"]["text"], on["browser"]
    assert on["novelList"]["isError"] is False, on["novelList"]

    # 再切回"作品 7 + 关网"：判据是每次调用现读，不是挂载时的快照
    assert WEB_OFF_TEXT in back["webSearch"]["text"], back["webSearch"]
    assert back["webSearchRan"] is False

    # 门禁收到的作品作用域随轮次变化（同一 pid、同一进程）
    scopes = [scope for tool, scope in calls if tool == "novels.list"]
    assert scopes[:3] == ["42", "42", "7"], scopes


def test_插件每次调用现读env而不是挂载时定死():
    src = PLUGIN_INDEX.read_text(encoding="utf-8")
    assert "function novelId()" in src and "process.env.LZH_NOVEL_ID" in src
    assert "function webOff()" in src and "process.env.LZH_WEB_OFF" in src
    # 挂载期常量必须已经消失（回归：const NOVEL_ID / const WEB_OFF 会把值冻在进程上）
    assert "const NOVEL_ID = process.env.LZH_NOVEL_ID" not in src
    assert "const WEB_OFF = /^(1|true|yes|on)$/i.test" not in src
    # SESSION_ID 同属每轮事实：常驻进程跨会话复用，加载期常量会让只读检索
    # 记进空会话，随后写文件被 read-before-write 误拒。
    assert "process.env.LZH_SESSION_ID" in src
    assert "const SESSION_ID = process.env.LZH_SESSION_ID" not in src


# ============================================================
# ② 桥：进程身份不再含作品 / 联网
# ============================================================

def test_签名只管真正搬不动的三项():
    sig = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    assert "novel=" not in sig and "web=" not in sig
    assert sig == dsh_bridge.resident_signature("lzh-brain-rw", "auto")
    assert dsh_bridge.resident_signature("lzh-brain-rw", "read_only") != sig
    assert dsh_bridge.resident_signature("lzh-brain-full", "auto") != sig


# ============================================================
# ③ 桥：每轮请求体带 env 覆盖 + model（傀儡内核，与 P-10 同一份协议）
# ============================================================

FAKE_KERNEL = textwrap.dedent(
    '''
    import json, os, sys

    log = os.environ.get("T434_LOG") or ""

    def write(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    write({"type": "resident_ready", "pid": os.getpid()})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        if req.get("op") == "exit":
            break
        if log:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(req, ensure_ascii=False) + "\n")
        write({"type": "session", "sessionId": req.get("sessionId") or "session-t434"})
        write({"type": "thinking", "content": "想法"})
        write({"type": "text", "text": "收到"})
        write({"type": "final", "text": "收到"})
        write({"type": "turn_end", "ok": True, "reason": "completed"})
    '''
)


@pytest.fixture()
def fake_cmd(tmp_path, monkeypatch):
    script = tmp_path / "fake_resident_t434.py"
    script.write_text(FAKE_KERNEL, encoding="utf-8")
    log = tmp_path / "requests.jsonl"
    monkeypatch.setenv("T434_LOG", str(log))
    return [sys.executable, str(script)], log


@pytest.fixture(autouse=True)
def _clean_resident_state():
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    yield
    dsh_resident._KERNELS.clear()
    dsh_resident._FACTORIES.clear()
    dsh_bridge._RESIDENT_PINS.clear()
    dsh_bridge.reset_cooldowns()


class _Probe:
    url = "http://127.0.0.1:8000/api/agent/authorize"
    reached = True
    detail = ""
    source = "test"


def _patch_kernel(monkeypatch, fake_cmd):
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "test"))
    monkeypatch.setattr(
        dsh_bridge, "_build_env", lambda *a, **kw: ({"PYTHONIOENCODING": "utf-8"}, "test")
    )

    async def _fake_kernel(name, env, signature, label=""):
        return dsh_resident.ResidentKernel(
            key=signature,
            cmd=fake_cmd,
            env=env or {"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label=label or name,
        )

    monkeypatch.setattr(dsh_bridge, "_resident_kernel", _fake_kernel)


AGNES = {"provider": "agnes", "modelId": "agnes-2.5-flash", "baseUrl": "https://a/v1"}
AGNES2 = {"provider": "agnes", "modelId": "agnes-3.0-flash", "baseUrl": "https://a/v1"}


async def _round(candidates, *, novel_id=None, web_search=None, chat_session_id=""):
    timings: dict = {}
    attempts: list = []
    events = []
    async for evt in dsh_bridge._resident_stream(
        "只回答两个字：收到",
        name="lzh-brain-rw",
        gate_profile="global",
        access_mode="auto",
        candidates=candidates,
        session_id="",
        timeout_s=20.0,
        started=0.0,
        timings=timings,
        attempts=attempts,
        capabilities=(),
        gate_probe=_Probe(),
        novel_id=novel_id,
        web_search=web_search,
        chat_session_id=chat_session_id,
    ):
        events.append(evt)
    return events


def test_五轮一个pid且每轮请求体都带上下文(monkeypatch, fake_cmd):
    cmd, log_path = fake_cmd
    _patch_kernel(monkeypatch, cmd)

    plan = [
        dict(novel_id=1, web_search=False),
        dict(novel_id=2, web_search=True),
        dict(novel_id=2, web_search=True),
        dict(novel_id=3, web_search=False),
        dict(novel_id=3, web_search=True),
    ]

    async def scenario():
        pids = []
        models = []
        for kwargs in plan:
            events = await _round([AGNES], **kwargs)
            done = events[-1]
            pids.append((done.get("resident") or {}).get("pid"))
            models.append([a.model_id for a in done["attempts"]])
        kernel = dsh_resident.running_kernels()[0]
        stats = kernel.stats()
        await kernel.stop()
        return pids, models, stats

    pids, models, stats = asyncio.run(scenario())
    assert len(set(pids)) == 1, pids                 # d) 五轮只有一个 pid
    assert stats["turns"] == 5 and stats["restarts"] == 0
    assert all(m == ["agnes-2.5-flash"] for m in models)

    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 5
    seen = [(row["env"]["LZH_NOVEL_ID"], row["env"]["LZH_WEB_OFF"]) for row in rows]
    assert seen == [
        ("1", "1"), ("2", None), ("2", None), ("3", "1"), ("3", None)
    ], seen                                          # a/b：每轮真的换了上下文
    assert [row["model"]["modelId"] for row in rows] == ["agnes-2.5-flash"] * 5


def test_同供应商换模型不重建进程(monkeypatch, fake_cmd):
    cmd, log_path = fake_cmd
    _patch_kernel(monkeypatch, cmd)

    async def scenario():
        first = await _round([AGNES], novel_id=1)
        pid = (first[-1].get("resident") or {}).get("pid")
        second = await _round([AGNES2], novel_id=1)      # 用户换成同供应商另一条
        same_pid = (second[-1].get("resident") or {}).get("pid")
        kernel = dsh_resident.running_kernels()[0]
        await kernel.stop()
        return pid, same_pid, second

    pid, same_pid, second = asyncio.run(scenario())
    assert same_pid == pid, (pid, same_pid)              # c) pid 不变
    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [row["model"]["modelId"] for row in rows] == ["agnes-2.5-flash", "agnes-3.0-flash"]


def test_turn_context把未绑作品写成删除而不是空串():
    payload = dsh_bridge._resident_turn_context(
        novel_id=None, web_search=True, cand=AGNES, chat_session_id="chat-a"
    )
    assert payload["env"] == {
        "LZH_NOVEL_ID": None, "LZH_WEB_OFF": None,
        "LZH_SESSION_ID": "chat-a", "LZH_AUTHOR_RULES": None,
    }
    payload = dsh_bridge._resident_turn_context(
        novel_id="42", web_search=False, cand=AGNES, chat_session_id="chat-b"
    )
    assert payload["env"] == {
        "LZH_NOVEL_ID": "42", "LZH_WEB_OFF": "1",
        "LZH_SESSION_ID": "chat-b", "LZH_AUTHOR_RULES": None,
    }
    assert payload["model"] == {"provider": "agnes", "model": "agnes-2.5-flash"}


def test_resident_factory_rebuild_uses_current_turn_session(monkeypatch, fake_cmd):
    """常驻崩溃重建时，工厂 env 也必须是当前轮 sid，不能冻结成空值或首轮会话。"""
    cmd, _log_path = fake_cmd
    captured_env_sids: list[str] = []

    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "test"))

    def _build_env(*args, **kwargs):
        captured_env_sids.append(str(kwargs.get("session_id") or ""))
        return {"PYTHONIOENCODING": "utf-8"}, "test"

    monkeypatch.setattr(dsh_bridge, "_build_env", _build_env)
    monkeypatch.setattr(dsh_bridge, "_resident_kernel", _fake_kernel_for_factory(cmd))

    async def _no_kernel(*_args, **_kwargs):
        return None

    monkeypatch.setattr(dsh_resident, "kernel_for", _no_kernel)

    async def scenario():
        # kernel_for 返回 None 时 _resident_stream 会在注册 factory 后直接返回；
        # 取出刚注册的 factory 并执行，即模拟崩溃后的真实重建路径。
        events = await _round([AGNES], chat_session_id="chat-current-turn")
        assert events == []
        signature = dsh_bridge.resident_signature("lzh-brain-rw", "auto")
        factory = dsh_resident._FACTORIES[signature]
        await factory()

    asyncio.run(scenario())
    assert captured_env_sids == ["chat-current-turn"]


def _fake_kernel_for_factory(cmd):
    async def _fake_kernel(name, env, signature, label=""):
        return dsh_resident.ResidentKernel(
            key=signature,
            cmd=cmd,
            env=env or {"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label=label or name,
        )

    return _fake_kernel


# ============================================================
# ④ 内核补丁 P-11 在位
# ============================================================

def test_P11补丁在位且产物含每轮处理():
    assert P11_PATCH.is_file() and P11_META.is_file()
    meta = json.loads(P11_META.read_text(encoding="utf-8"))
    assert meta["id"] == "P-11"
    host = _kernel_src() / "packages" / "bundle" / "headless"
    for rel in ("src/index.ts", "lib/index.js"):
        text = (host / rel).read_text(encoding="utf-8")
        assert "residentEnvOverlay" in text, rel
        assert "applyResidentEnv" in text, rel
        assert "residentModelOverride" in text, rel
