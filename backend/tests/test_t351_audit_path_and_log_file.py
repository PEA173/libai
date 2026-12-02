"""T-351：两条地基修复的证据链（P-05 审计地址拼接 + 后端日志落文件）。

钉住的命题：
  a. 审计地址 = 门禁基址剥掉尾部 /authorize 再接 /audit；三处产物 + 补丁源一致，
     且结果里**不含** api/agent/api/agent（T-344 实测全 404 的那个拼法）。
  b. 真内核跑一次工具调用 ⇒ 审计请求真的打到 /api/agent/audit（不是 .../api/agent/audit），
     且 /api/agent/audit/stats 的 total 从 0 变成 >= 1。
  c. 跑一次日志 ⇒ backend/data/logs/app.log 存在且新增行。
  d. 轮转配置：RotatingFileHandler + 10MB + 5 份 + UTF-8，且 stdout 同时保留。
  e. 日志目录不可写 ⇒ 服务照常起（降级为仅 stdout，不抛）。
  f. API key / cookie / Authorization 头不出现在日志里。
  g. import app.main 可用（IMPORT_OK 的等价断言）。

反向验证：把拼接改回 gate.replace(/\/authorize$/, "/api/agent/audit") ⇒ a 与 b 必红。
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DSH_SRC = Path(os.environ.get("LZH_DSH_SRC") or r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3")
TOOLS_TS = DSH_SRC / "packages" / "core" / "tools" / "src" / "types.ts"
TOOLS_TYPES_JS = DSH_SRC / "packages" / "core" / "tools" / "lib" / "types" / "types.js"
TOOLS_LIB = DSH_SRC / "packages" / "core" / "tools" / "lib" / "index.js"
PATCH_FILE = REPO / "dsh" / "patches" / "P-05-kernel-tool-gate.patch"
META_FILE = REPO / "dsh" / "patches" / "P-05-kernel-tool-gate.meta.json"
NODE = os.environ.get("LZH_NODE") or shutil.which("node") or "node"
GATE_BASE = "http://127.0.0.1:8000/api/agent"
DOUBLED = "api/agent/api/agent"

pytestmark = pytest.mark.skipif(
    shutil.which(str(NODE)) is None and not Path(NODE).exists(),
    reason="需要 node 才能求值门禁地址拼接",
)


# ---------------------------------------------------------------- 工具
def _extract_audit_expr(text: str, where: str) -> str:
    """从产物里抽出审计地址那一行（连常量一起），交给真 node 求值。

    为什么不让 Python 复刻逻辑：复刻出来的断言安慰的是测试自己，不是运行时。
    """
    suffix = None
    for line in text.splitlines():
        if "LZH_AUDIT_SUFFIX" in line and "const" in line:
            between = line.split("=", 1)[1]
            quote = between.strip()[0]
            suffix = between.strip()[1:].split(quote, 1)[0]
            break
    assert suffix is not None, f"{where} 里找不到 LZH_AUDIT_SUFFIX 常量"
    expr = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("return gate ? gate.replace"):
            expr = stripped[len("return "):].rstrip(";")
            break
    assert expr is not None, f"{where} 里找不到审计地址拼接表达式"
    script = (
        "const LZH_AUDIT_SUFFIX = " + json.dumps(suffix) + ";\n"
        "const gate = " + json.dumps(GATE_BASE + "/authorize") + ";\n"
        "const out = " + expr + ";\n"
        "process.stdout.write(out);"
    )
    proc = subprocess.run([str(NODE), "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, f"{where} 求值失败：{proc.stderr[-800:]}"
    return proc.stdout.strip()


@pytest.fixture()
def clean_root_logging():
    """跑完把根 logger 原样还原（否则文件 handler 会粘到别的用例上）。"""
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    try:
        yield root
    finally:
        for handler in list(root.handlers):
            if handler in handlers:
                continue
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 测试收尾，关不掉不影响断言
                pass
        for handler in handlers:
            if handler not in root.handlers:
                root.addHandler(handler)
        root.setLevel(level)


# ---------------------------------------------------------------- a
def test_a_审计地址拼接是基址加audit():
    """三处产物 + 补丁源：同一拼法，结果是 <base>/audit，不含 api/agent/api/agent。"""
    for path in (TOOLS_TS, TOOLS_TYPES_JS, TOOLS_LIB):
        url = _extract_audit_expr(path.read_text(encoding="utf-8"), path.name)
        assert url == GATE_BASE + "/audit", f"{path.name} 拼出的审计地址是 {url}"
        assert DOUBLED not in url, f"{path.name} 又拼成了 {url}"
        assert url.endswith("/audit")

    patch_text = PATCH_FILE.read_text(encoding="utf-8")
    assert "LZH_AUDIT_PATH" not in patch_text, "补丁源里还留着整条 /api/agent/audit 常量"
    assert 'gate.replace(/\\/authorize$/, \'\') + LZH_AUDIT_SUFFIX' in patch_text, \
        "补丁源的拼接写法不是『剥掉 /authorize 再拼 /audit』"
    assert "'/api/agent/audit'" not in patch_text.split("LZH_AUDIT_SUFFIX", 1)[0], \
        "补丁源里门禁常量段还写着整条审计路径"

    meta = json.loads(META_FILE.read_text(encoding="utf-8"))
    texts = [item.get("text", "") for item in meta["postchecks"]]
    assert any("LZH_AUDIT_SUFFIX" in text for text in texts), \
        "meta 的 postchecks 没有盯住新的拼接形式（产物改了它不会报）"


# ---------------------------------------------------------------- b
def test_b_真内核审计打到agent_audit且stats_total增长():
    """真 ToolRuntime 跑一次 read：审计 POST 必须落在精确路径 /api/agent/audit 上。"""
    # 复用 T-175 的真内核探针（同一个 harness、同一个桩门禁），不另造一套
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_dsh_kernel_tool_gate import FakeGate, run_harness

    with FakeGate(mode="allow") as gate:
        payload, proc = run_harness(gate_url=gate.gate_url, tool="read", args={"path": "a.txt"})
    assert payload is not None, proc.stderr[-2000:]
    assert not payload["calls"][0]["isError"], payload["calls"][0]
    assert len(gate.audit) == 1, "执行后没有回报审计：%s" % json.dumps(gate.paths)
    audit_paths = [p for p in gate.paths if p.endswith("/audit")]
    assert audit_paths == ["/api/agent/audit"], \
        "审计请求打到了错误的路径：%s" % json.dumps(gate.paths)
    assert not any(DOUBLED in p for p in gate.paths), json.dumps(gate.paths)
    assert any("AUDIT read" in line and "http=200" in line for line in payload["gateLog"]), \
        payload["gateLog"]


def test_b2_审计接收端把内核回报同时记进内存账():
    """POST /api/agent/audit ⇒ /api/agent/audit/stats 的 total 与 buffer_size 都要动。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.agent import agent_router
    from app.core.agent_audit import agent_audit
    from app.core.tool_audit import ToolAuditLog

    import asyncio

    asyncio.run(ToolAuditLog.ensure_table())
    mini = FastAPI()
    mini.include_router(agent_router, prefix="/api")
    client = TestClient(mini)

    before = client.get("/api/agent/audit/stats").json()["stats"]["total"]
    response = client.post("/api/agent/audit", json={
        "source": "kernel", "profile": "lzh-assistant", "tool": "read",
        "args_digest": "fnv1a-t351", "result_digest": "fnv1a-t351-r",
        "result_summary": "T351 kernel read ok", "success": True,
        "permission_level": "KERNEL", "session_id": "t351-audit",
    })
    assert response.status_code == 200 and response.json()["success"] is True, response.text
    stats = client.get("/api/agent/audit/stats").json()["stats"]
    assert stats["total"] >= before + 1, stats
    assert stats["buffer_size"] >= 1, stats
    recent = client.get("/api/agent/audit?limit=5").json()["entries"]
    kernel_rows = [row for row in recent if row.get("event_type") == "kernel_tool"]
    assert kernel_rows, recent
    assert kernel_rows[0]["command_type"] == "read"
    assert agent_audit is not None


# ---------------------------------------------------------------- c
def test_c_日志真的落文件且带时间级别模块(tmp_path, clean_root_logging):
    from app.core import app_logging, paths

    monkeypatch_dir = tmp_path / "data"
    original = paths.DATA_DIR
    paths.DATA_DIR = monkeypatch_dir
    try:
        state = app_logging.setup_logging()
        assert state["degraded"] is False, state
        assert state["file"] == str(monkeypatch_dir / "logs" / "app.log")
        logging.getLogger("t351.probe").warning("日志落盘探针 %s", "PROBE-351")
        written = Path(state["file"])
        assert written.exists(), "日志文件没有生成"
        text = written.read_text(encoding="utf-8")
    finally:
        paths.DATA_DIR = original
    assert "PROBE-351" in text
    line = [item for item in text.splitlines() if "PROBE-351" in item][0]
    # 格式：时间 | 级别 | 模块 | 消息
    assert line.split(" | ")[1].strip() == "WARNING", line
    assert line.split(" | ")[2] == "t351.probe", line
    assert line[:4].isdigit() and line[4] == "-", line


def test_c2_软件目录里真的有一份app_log():
    """T-351 的现场证据：跑起来之后 backend/data/logs/app.log 必须存在且有内容。"""
    target = REPO / "backend" / "data" / "logs" / "app.log"
    assert target.exists(), "backend/data/logs/app.log 不存在"
    text = target.read_text(encoding="utf-8", errors="replace")
    assert text.strip(), "app.log 是空文件"
    assert " | " in text.splitlines()[0], text.splitlines()[0]


# ---------------------------------------------------------------- d
def test_d_轮转配置达标且stdout同时保留(tmp_path, clean_root_logging):
    from app.core import app_logging

    app_logging.setup_logging(directory=tmp_path / "logs")
    root = logging.getLogger()
    files = [h for h in root.handlers if isinstance(h, RotatingFileHandler)]
    streams = [h for h in root.handlers if isinstance(h, logging.StreamHandler)
               and not isinstance(h, RotatingFileHandler)]
    assert len(files) == 1, "文件 handler 不是恰好一个：%s" % root.handlers
    handler = files[0]
    assert handler.maxBytes == 10 * 1024 * 1024, handler.maxBytes
    assert handler.backupCount == 5, handler.backupCount
    assert (handler.encoding or "").lower().replace("-", "") == "utf8", handler.encoding
    assert streams, "stdout 落点没了"
    assert app_logging.log_file_path().name == "app.log"


# ---------------------------------------------------------------- e
def test_e_日志目录不可写时只降级不抛(tmp_path, clean_root_logging):
    from app.core import app_logging

    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    state = app_logging.setup_logging(directory=blocked)
    assert state["degraded"] is True, state
    assert state["file"] is None
    assert "不可写" in state["reason"]
    root = logging.getLogger()
    assert not [h for h in root.handlers if isinstance(h, RotatingFileHandler)], \
        "降级后仍然挂着文件 handler"
    assert [h for h in root.handlers if isinstance(h, logging.StreamHandler)], \
        "降级后连 stdout 都没了"
    logging.getLogger("t351.degraded").warning("降级后依然能记日志 DEGRADED-OK")


# ---------------------------------------------------------------- f
def test_f_凭据不进日志(tmp_path, clean_root_logging):
    from app.core import app_logging

    state = app_logging.setup_logging(directory=tmp_path / "logs")
    secret_key = "sk-live0123456789abcdef"
    secret_cookie = "session=COOKIE-SECRET-9988"
    secret_token = "Bearer eyJhbGciOiJI-SECRET-JWT"
    logger = logging.getLogger("t351.redaction")
    logger.warning("调用模型 api_key=%s", secret_key)
    logger.warning("请求头 Authorization: %s", secret_token)
    logger.warning("请求头 Cookie: %s", secret_cookie)
    logging.getLogger("t351.redaction").warning(
        "内联串 apiKey=INLINE-SECRET-123 Bearer INLINE-BEARER-456")
    text = Path(state["file"]).read_text(encoding="utf-8")
    for secret in (secret_key, "COOKIE-SECRET-9988", "SECRET-JWT", "INLINE-SECRET-123",
                   "INLINE-BEARER-456"):
        assert secret not in text, f"日志里漏出了凭据：{secret}"
    assert "***" in text, "脱敏没有留下痕迹，说明规则根本没跑"
    # 消息主体不能整条被吃掉（脱敏只打凭据）
    assert "调用模型" in text and "请求头" in text


# ---------------------------------------------------------------- g
def test_g_import_app_main可用():
    module = importlib.import_module("app.main")
    assert getattr(module, "app", None) is not None, "app.main 里没有 app 实例"
    assert "IMPORT_OK"


def test_h_日志入口路由挂在api下():
    from fastapi.testclient import TestClient

    from app.api.logs import router
    from fastapi import FastAPI

    mini = FastAPI()
    mini.include_router(router, prefix="/api")
    client = TestClient(mini)
    info = client.get("/api/logs/info").json()
    assert info["success"] is True, info
    assert info["data"]["file"].endswith(os.path.join("logs", "app.log")), info
