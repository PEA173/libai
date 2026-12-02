"""
T-183 = T-171 阶段 0 回归：一切数据只在软件目录内（用户规矩 D-25）。

覆盖审计表：A3（Agent-Reach 配置目录）、A4（工具结果缓存）、A6/A7/A8/A9/A10/A11（六个临时文件），
以及 C1/C2/C3/C5/C6/C9（第三方默认落点靠环境变量改道）。

每条测试都断言两件事：① 落点在**软件目录内**（比较路径前缀）；② 文件/目录**真的被创建**
（不是只检查参数拼串）。反向验证：把任一处的 dir= 去掉，对应测试必红。
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
VERIFIER = BACKEND_DIR / "scripts" / "verify_data_locality.py"

sys.path.insert(0, str(BACKEND_DIR))


# ============================================================
# 辅助：路径前缀断言 / 临时落点间谍
# ============================================================

def effective_data_root() -> Path:
    """当前生效的数据根：默认 backend/data；被 LIZUI_DATA_DIR 改道时（pytest 隔离）就是它。"""
    override = (os.environ.get("LIZUI_DATA_DIR") or "").strip()
    return Path(override) if override else BACKEND_DIR / "data"


def assert_under(child, root) -> None:
    """断言 child 位于 root 之内（比较解析后的路径前缀，跨盘/跨目录都不放过）。"""
    child_p, root_p = Path(child).resolve(), Path(root).resolve()
    assert child_p == root_p or root_p in child_p.parents, (
        "落点越界：%s 不在 %s 之内" % (child_p, root_p))


class TempSpy:
    """包一层 tempfile 的**真实现**：只观测落点，不改变行为（文件照常真的被创建）。"""

    def __init__(self) -> None:
        self.calls = []

    def install(self, monkeypatch) -> "TempSpy":
        real_mkdtemp = tempfile.mkdtemp
        real_mkstemp = tempfile.mkstemp
        real_ntf = tempfile.NamedTemporaryFile

        def mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            self.calls.append({"kind": "mkdtemp", "dir": kwargs.get("dir"),
                               "path": path, "existed": Path(path).is_dir()})
            return path

        def mkstemp(*args, **kwargs):
            fd, path = real_mkstemp(*args, **kwargs)
            self.calls.append({"kind": "mkstemp", "dir": kwargs.get("dir"),
                               "path": path, "existed": Path(path).is_file()})
            return fd, path

        def named_temporary_file(*args, **kwargs):
            handle = real_ntf(*args, **kwargs)
            self.calls.append({"kind": "NamedTemporaryFile", "dir": kwargs.get("dir"),
                               "path": handle.name, "existed": Path(handle.name).is_file()})
            return handle

        monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
        monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
        monkeypatch.setattr(tempfile, "NamedTemporaryFile", named_temporary_file)
        return self

    def kinds(self):
        return [c["kind"] for c in self.calls]

    def by_kind(self, kind):
        return [c for c in self.calls if c["kind"] == kind]

    def assert_all_created_in(self, root) -> None:
        assert self.calls, "没有观测到任何临时文件创建 —— 说明测试没走到写入点"
        for call in self.calls:
            assert call["existed"], "临时文件/目录没有被真正创建: %r" % call
            assert_under(call["path"], root)


@pytest.fixture
def software_tmp(tmp_path, monkeypatch):
    """把三个本地性常量整体改道到 tmp_path 下（模拟"软件目录内"，避免测试污染仓库）。"""
    from app.core import paths as app_paths
    root = tmp_path / "software-root"
    monkeypatch.setattr(app_paths, "TMP_DIR", root / "data" / "tmp")
    monkeypatch.setattr(app_paths, "TOOL_RESULTS_DIR", root / "cache" / "tool_results")
    monkeypatch.setattr(app_paths, "FONT_TMP_DIR", root / "cache" / "fonts-tmp")
    monkeypatch.setattr(app_paths, "AGENT_REACH_DIR", root / "data" / "agent-reach")
    return root


# ============================================================
# 0. 常量本身必须落在软件目录内（默认值，没有 monkeypatch）
# ============================================================

def test_locality_constants_live_inside_software_dir():
    """常量必须挂在软件目录的两个根上：DATA_DIR（backend/data）与 CACHE_DIR（backend/cache）。"""
    from app.core import paths as app_paths

    assert app_paths.ROOT_DIR.resolve() == BACKEND_DIR.resolve()
    # 数据类：跟着 DATA_DIR 走（pytest 里 DATA_DIR 被 conftest 改道到隔离目录，属预期）
    assert app_paths.TMP_DIR == app_paths.DATA_DIR / "tmp"                      # A6-A10
    assert app_paths.AGENT_REACH_DIR == app_paths.DATA_DIR / "agent-reach"      # A3
    assert_under(app_paths.TMP_DIR, effective_data_root())
    assert_under(app_paths.AGENT_REACH_DIR, effective_data_root())
    # 缓存类：CACHE_DIR 不被 LIZUI_DATA_DIR 改道，永远在 backend/cache 下
    assert app_paths.TOOL_RESULTS_DIR == app_paths.CACHE_DIR / "tool_results"   # A4
    assert app_paths.FONT_TMP_DIR == app_paths.CACHE_DIR / "fonts-tmp"          # A11
    for path in (app_paths.TOOL_RESULTS_DIR, app_paths.FONT_TMP_DIR,
                 app_paths.PLAYWRIGHT_BROWSERS_DIR, app_paths.NPM_CACHE_DIR,
                 app_paths.PNPM_STORE_DIR):
        assert_under(path, BACKEND_DIR)


# ============================================================
# a. 六个临时文件（A6/A7/A8/A9/A10/A11）：落点在软件目录内 + 文件真的被创建
# ============================================================

async def test_a6_book_import_tempfile_in_software_dir(software_tmp, monkeypatch):
    """A6 api/book.py: .lybook 导入中转文件。"""
    from fastapi import UploadFile
    from app.api import book as book_api

    seen = {}

    async def fake_import_novel(path_str):
        path = Path(path_str)
        seen["path"] = path
        seen["existed"] = path.is_file()
        seen["content"] = path.read_bytes()
        return {"novel_id": "n1"}

    monkeypatch.setattr(book_api, "import_novel", fake_import_novel)

    resp = await book_api.import_book(
        UploadFile(file=io.BytesIO(b"lybook-bytes"), filename="demo.lybook")
    )

    assert resp.code == 0
    assert seen["existed"], "中转文件没有被真正写出来"
    assert seen["content"] == b"lybook-bytes"
    assert_under(seen["path"], software_tmp)
    assert not seen["path"].exists(), "finally 里的清理没生效（会在软件目录里留下垃圾）"


async def test_a7_book_exporter_tempdirs_in_software_dir(software_tmp, monkeypatch):
    """A7 services/book_exporter.py: 导出/导入两个工作目录。"""
    from app.services import book_exporter as be

    spy = TempSpy().install(monkeypatch)

    class _Cursor:
        def __init__(self, rows):
            self._rows = rows

        async def fetchone(self):
            return self._rows[0] if self._rows else None

        async def fetchall(self):
            return self._rows

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _DB:
        async def close(self):
            return None

        def execute(self, sql, params=()):
            if "FROM novels" in sql:
                return _Cursor([("n1", "测试书", "", "", "[]", "draft", 3,
                                 "作者", "2026-01-01T00:00:00", "2026-01-01T00:00:00")])
            return _Cursor([("c1", "第一章", "正文正文", 1, 4, "draft",
                             "2026-01-01T00:00:00", "2026-01-01T00:00:00")])

    async def fake_db():
        return _DB()

    monkeypatch.setattr(be, "get_standalone_db", fake_db)

    out = await be.BookExporter().export("n1", output_path=str(software_tmp / "out.lybook"))
    assert Path(out).is_file()

    export_calls = spy.by_kind("mkdtemp")
    assert len(export_calls) == 1
    assert "lybook_export_" in export_calls[0]["path"]
    spy.assert_all_created_in(software_tmp)
    assert not Path(export_calls[0]["path"]).exists(), "导出工作目录没有被清理"

    # 导入侧：给一个缺 novel.json 的 zip，写入点仍必须先落在软件目录内
    bad_zip = software_tmp / "bad.lybook"
    bad_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("readme.txt", "no novel.json here")

    with pytest.raises(ValueError):
        await be.BookExporter().import_book(str(bad_zip))

    import_calls = [c for c in spy.by_kind("mkdtemp") if "lybook_import_" in c["path"]]
    assert len(import_calls) == 1
    assert_under(import_calls[0]["path"], software_tmp)
    assert import_calls[0]["existed"]


async def test_a8_youtube_transcript_tempdir_in_software_dir(software_tmp, monkeypatch):
    """A8 services/agent_reach_bridge.py: YouTube 字幕临时目录。"""
    from app.services import agent_reach_bridge as ar

    captured = {}

    async def fake_run_subprocess(cmd, timeout=60):
        out_dir = Path(cmd[cmd.index("-o") + 1]).parent
        captured["dir"] = out_dir
        captured["existed"] = out_dir.is_dir()
        (out_dir / "sub.zh.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n你好\n", encoding="utf-8")
        return ""

    monkeypatch.setattr(ar, "_run_subprocess", fake_run_subprocess)

    text = await ar.youtube_transcript("https://example.com/v")
    assert "你好" in text, "字幕文件没有被真正读到（说明临时目录不可写）"
    assert captured["existed"]
    assert_under(captured["dir"], software_tmp)
    assert "yt_sub_" in captured["dir"].name


async def test_a9_ollama_cli_modelfile_in_software_dir(software_tmp, monkeypatch):
    """A9 api/ollama.py: 系统 ollama CLI 注册用的 Modelfile。"""
    from app.api import ollama as ollama_api

    captured = {}

    class _Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        path = Path(cmd[cmd.index("-f") + 1])
        captured["path"] = path
        captured["existed"] = path.is_file()
        captured["env_tmp"] = kwargs.get("env", {}).get("TEMP")
        return _Proc()

    monkeypatch.setattr(ollama_api.subprocess, "run", fake_run)

    ok = await ollama_api._register_via_cli("demo-model", str(software_tmp / "m.gguf"))
    assert ok is True
    assert captured["existed"], "Modelfile 没有被真正创建"
    assert_under(captured["path"], software_tmp)
    assert not captured["path"].exists(), ":606 的 unlink 没生效"
    assert captured["env_tmp"], "子进程环境没有改道 TMP（审计 C9）"
    assert_under(captured["env_tmp"], software_tmp)


async def test_a10_ollama_manager_modelfile_in_software_dir(software_tmp, monkeypatch):
    """A10 core/ollama_manager.py: 内嵌引擎注册用的 Modelfile。"""
    from app.core import ollama_manager as om

    captured = {}

    class _Mgr:
        binary_path = "ollama"
        host = "127.0.0.1"
        port = 11434
        models_dir = software_tmp / "data" / "models"

        def invalidate_cache(self):
            return None

    async def _true():
        return True

    async def _none():
        return []

    class _Proc:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*cmd, **kwargs):
        path = Path(cmd[cmd.index("-f") + 1])
        captured["path"] = path
        captured["existed"] = path.is_file()
        captured["env_tmp"] = (kwargs.get("env") or {}).get("TEMP")
        return _Proc()

    monkeypatch.setattr(om, "check_ollama_running", _true)
    monkeypatch.setattr(om, "get_ollama_models", _none)
    monkeypatch.setattr(om, "get_manager", lambda: _Mgr())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    gguf = software_tmp / "model.gguf"
    gguf.parent.mkdir(parents=True, exist_ok=True)
    gguf.write_bytes(b"fake-gguf")

    result = await om.register_gguf_to_ollama(str(gguf), "demo-model")
    assert result["success"] is True, result
    assert captured["existed"], "Modelfile 没有被真正创建"
    assert_under(captured["path"], software_tmp)
    assert not captured["path"].exists(), ":649 的 unlink 没生效"
    assert_under(captured["env_tmp"], software_tmp)


def test_a11_glyph_temp_font_in_software_dir(software_tmp, monkeypatch):
    """A11 services/glyph_hash_engine.py: 字形指纹比对的临时字体。"""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    from app.services.glyph_hash_engine import GlyphHashEngine

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef"])
    builder.setupCharacterMap({})
    pen = TTGlyphPen(None)
    builder.setupGlyf({".notdef": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (1000, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "T183Probe", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    buf = io.BytesIO()
    builder.save(buf)
    font_data = buf.getvalue()

    spy = TempSpy().install(monkeypatch)

    engine = GlyphHashEngine.__new__(GlyphHashEngine)  # 跳过 __init__（不读缓存文件）
    engine._render_pua_glyph(font_data, "\ue000", size=32)

    calls = spy.by_kind("mkstemp")
    assert len(calls) == 1, "没有观到 mkstemp：写入点没走到"
    assert calls[0]["path"].endswith(".otf")
    assert calls[0]["existed"], "临时字体文件没有被真正创建"
    assert_under(calls[0]["path"], software_tmp)


def test_no_in_scope_tempfile_call_without_dir():
    """静态棘轮：这 6 个文件里任何 tempfile 创建都必须显式给 dir=（漏一个就红）。"""
    targets = [
        "app/api/book.py",
        "app/services/book_exporter.py",
        "app/services/agent_reach_bridge.py",
        "app/api/ollama.py",
        "app/core/ollama_manager.py",
        "app/services/glyph_hash_engine.py",
        "app/core/token_budget.py",
    ]
    pattern = re.compile(r"tempfile\.(mkstemp|mkdtemp|NamedTemporaryFile|TemporaryDirectory)\s*\(")
    # 另一条同类泄漏：哪怕不"创建"，直接把系统临时目录当下游落点使唤也算越界
    gettempdir = re.compile(r"tempfile\.gettempdir\s*\(")
    offenders = []
    for rel in targets:
        text = (BACKEND_DIR / rel).read_text(encoding="utf-8")
        for get_match in gettempdir.finditer(text):
            line = text[: get_match.start()].count("\n") + 1
            offenders.append("%s:%d 直接把 tempfile.gettempdir() 当落点" % (rel, line))
        for match in pattern.finditer(text):
            tail = text[match.end():match.end() + 400]
            # 取到本调用的第一个右括号为止（够用：这些调用都是单层参数）
            depth, end = 1, None
            for idx, ch in enumerate(tail):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        end = idx
                        break
            call = tail[: end or 200]
            if "dir=" not in call:
                line = text[: match.start()].count("\n") + 1
                offenders.append("%s:%d %s" % (rel, line, call.split("\n")[0]))
    from app.core import paths as app_paths

    assert not offenders, "这些临时文件落点没改道到软件目录内:\n" + "\n".join(offenders)
    assert app_paths.TMP_DIR == app_paths.DATA_DIR / "tmp"


# ============================================================
# b. A4 工具结果缓存
# ============================================================

def test_a4_tool_result_cache_in_software_dir(software_tmp, monkeypatch):
    from app.core import token_budget

    budget = token_budget.ToolResultBudget()
    persist_dir = Path(budget._persist_dir)
    assert persist_dir.is_dir(), "缓存目录没有被创建"
    assert_under(persist_dir, software_tmp)

    payload = "x" * 5000
    path = Path(budget._persist_result("demo_tool", payload))
    assert path.is_file(), "工具结果没有被真正落盘"
    assert_under(path, software_tmp)
    assert json.loads(path.read_text(encoding="utf-8"))["content"] == payload

    # 单例必须和默认值同一条落点（审计要求 :596 同步改）
    budget._persist_result("another_tool", "y")
    monkeypatch.setattr(token_budget, "_tool_result_budget_instance", None)
    singleton = token_budget.get_tool_result_budget()
    assert_under(singleton._persist_dir, software_tmp)


# ============================================================
# c. A3 Agent-Reach 配置目录
# ============================================================

def test_a3_agent_reach_config_dir_in_software_dir(software_tmp, monkeypatch):
    from app.services import agent_reach_bridge as ar

    reloaded = importlib.reload(ar)
    try:
        config_dir = Path(reloaded._REACH_CONFIG_DIR)
        assert config_dir.is_dir(), "渠道配置目录没有被真正创建"
        assert_under(config_dir, software_tmp)
        assert config_dir.name == "agent-reach"
    finally:
        importlib.reload(ar)  # 还原成真实常量，别把 reload 后的状态留给别的测试


# ============================================================
# d. 环境变量改道（启动脚本 + 入口模块）
# ============================================================

def test_d_backend_entry_redirects_third_party_env(monkeypatch):
    """真实 import 后读 os.environ：第三方默认落点必须指进软件目录。"""
    from app.core import locality, paths as app_paths

    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.delenv("npm_config_cache", raising=False)
    monkeypatch.delenv("SQLITE_TMPDIR", raising=False)
    applied = locality.apply_third_party_env()

    assert applied["PLAYWRIGHT_BROWSERS_PATH"] == str(app_paths.PLAYWRIGHT_BROWSERS_DIR)  # C1
    assert applied["npm_config_cache"] == str(app_paths.NPM_CACHE_DIR)                    # C2
    assert applied["SQLITE_TMPDIR"] == str(app_paths.TMP_DIR)                             # C5
    # C1/C2 是纯缓存 ⇒ 永远在 backend/cache 下；C5 跟着 DATA_DIR 走
    assert_under(os.environ["PLAYWRIGHT_BROWSERS_PATH"], BACKEND_DIR)
    assert_under(os.environ["npm_config_cache"], BACKEND_DIR)
    assert_under(os.environ["SQLITE_TMPDIR"], effective_data_root())

    # C6/C9：子进程 TMP/TEMP 也必须在软件目录内
    env = locality.child_env()
    for key in ("TMP", "TEMP", "TMPDIR"):
        assert_under(env[key], effective_data_root())
    assert Path(env["TEMP"]).is_dir()

    # 用户/启动脚本已经设过的值优先（那是回滚开关，不能被覆盖）
    monkeypatch.setenv("npm_config_cache", str(BACKEND_DIR))
    assert "npm_config_cache" not in locality.apply_third_party_env()


def test_d_start_script_and_npmrc_redirect_into_software_dir():
    """静态断言：启动脚本与仓库 .npmrc 都把第三方落点指向软件目录内。"""
    script = (REPO_ROOT / "start-all.ps1").read_text(encoding="utf-8")
    for key in ("PLAYWRIGHT_BROWSERS_PATH", "npm_config_cache", "SQLITE_TMPDIR",
                "TMP", "TEMP"):
        assert re.search(r"\$env:%s\b" % key, script), "start-all.ps1 没有设 %s" % key
    assert "backend\\data\\tmp" in script
    assert "backend\\cache" in script
    # 脚本里的落点必须是 $projectRoot 的相对拼接，不许出现写死的用户目录
    for line in script.splitlines():
        if "$env:" in line and ("Playwright" in line or "PLAYWRIGHT" in line):
            assert "$projectRoot" in line or "$localityCache" in line

    npmrc = (REPO_ROOT / ".npmrc").read_text(encoding="utf-8")
    assert re.search(r"^store-dir=\s*cache/pnpm-store\s*$", npmrc, re.M), "pnpm store 没有改道"
    assert "C:\\Users" not in npmrc and "~/" not in npmrc
    assert "user-export" not in npmrc  # 防止把白名单词表写进配置文件

    # 入口必须导入改道模块（导入即生效）
    main_src = (BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8")
    assert "from app.core import locality" in main_src


# ============================================================
# e/f/g. 检查脚本自身
# ============================================================

def _run_verifier(*args, encoding="utf-8"):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = encoding
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(VERIFIER), *args],
        capture_output=True, text=True, encoding=encoding, errors="replace",
        cwd=str(REPO_ROOT), env=env,
    )


def test_e_verifier_flags_temp_violation_then_clean(tmp_path):
    """在 %TEMP% 造一个文件 ⇒ 违例 + 退出码 1；删掉 ⇒ 退出码 0。"""
    baseline = tmp_path / "snapshot.json"
    first = _run_verifier("--save-baseline", str(baseline))
    assert first.returncode == 0, first.stdout + first.stderr
    assert baseline.is_file()

    probe_dir = Path(tempfile.gettempdir()) / "novel_tool_results"
    probe = probe_dir / "t183_probe.json"
    existed_before = probe_dir.exists()
    try:
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe.write_text("{}", encoding="utf-8")

        dirty = _run_verifier("--baseline", str(baseline))
        assert dirty.returncode == 1, dirty.stdout + dirty.stderr
        assert "违例数: 1" in dirty.stdout or "违例数: 2" in dirty.stdout, dirty.stdout
        assert "A4" in dirty.stdout, "违例没有映射回审计编号 A4:\n" + dirty.stdout
        assert "FAIL" in dirty.stdout
    finally:
        probe.unlink(missing_ok=True)
        if not existed_before:
            try:
                probe_dir.rmdir()
            except OSError:
                pass

    clean = _run_verifier("--baseline", str(baseline))
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "违例数: 0" in clean.stdout
    assert "PASS" in clean.stdout


def test_f_verifier_accepts_user_export_whitelist(tmp_path):
    """模拟"用户在界面上选 D:\\ 导出"：落进白名单理由 user-export ⇒ 不算违例。"""
    drive = Path("D:/")
    if not drive.exists():
        pytest.skip("本机没有 D: 盘，无法模拟'用户导出到 D:\\'")

    target = drive / "t183_user_export_probe.txt"
    allowlist = tmp_path / "allowlist.json"
    allowlist.write_text(json.dumps({
        "version": 1,
        "schema_note": "只允许 user-export：用户在界面上自己选了导出路径",
        "entries": [{
            "path": str(target),
            "reason": "user-export",
            "note": "测试模拟：用户在导出对话框里选了 D:\\ 下的文件",
        }],
    }, ensure_ascii=False), encoding="utf-8")

    baseline = tmp_path / "snapshot.json"
    assert _run_verifier("--save-baseline", str(baseline)).returncode == 0
    try:
        target.write_text("user exported", encoding="utf-8")
        allowed = _run_verifier("--baseline", str(baseline), "--allowlist", str(allowlist))
        assert allowed.returncode == 0, allowed.stdout + allowed.stderr
        assert "白名单放行: 1" in allowed.stdout, allowed.stdout
        assert "user-export" in allowed.stdout

        # 反证：同一条路径若换成任何别的理由，脚本必须拒绝运行（不许"临时豁免"）
        allowlist.write_text(json.dumps({
            "version": 1,
            "entries": [{"path": str(target), "reason": "临时豁免", "note": "后门"}],
        }, ensure_ascii=False), encoding="utf-8")
        refused = _run_verifier("--baseline", str(baseline), "--allowlist", str(allowlist))
        assert refused.returncode == 2, refused.stdout + refused.stderr
        assert "user-export" in refused.stdout + refused.stderr
    finally:
        target.unlink(missing_ok=True)

    after = _run_verifier("--baseline", str(baseline))
    assert after.returncode == 0, after.stdout


def test_g_scan_prunes_node_modules(tmp_path):
    """剪枝：node_modules 下新增文件不报；同层的普通文件必须报。"""
    sys.path.insert(0, str(VERIFIER.parent))
    try:
        import importlib as _il
        verify = _il.import_module("verify_data_locality")
    finally:
        sys.path.pop(0)

    root = tmp_path / "zone"
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "normal").mkdir()
    (root / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")

    zone = [{"name": "test-zone", "root": root, "depth": 3, "files_only": False}]
    before, stats = verify.scan_zones(zone)
    assert stats["pruned"] >= 1, "node_modules 没有被剪枝"

    (root / "node_modules" / "pkg" / "new-file.js").write_text("y", encoding="utf-8")
    (root / "normal" / "leak.txt").write_text("z", encoding="utf-8")
    after, _ = verify.scan_zones(zone)

    result = verify.diff_snapshots(before, after, [])
    paths = [v["path"] for v in result["violations"]]
    assert any("leak.txt" in p for p in paths), paths
    assert not any("node_modules" in p for p in paths), paths
    assert verify.prune_reason(str(root / "node_modules"), "node_modules")
    assert verify.prune_reason(str(root / "normal" / "leak.txt"), "leak.txt") is None

    audit, _what = verify.audit_id_for(r"C:\Users\x\AppData\Local\Temp\yt_sub_abc\sub.vtt")
    assert audit == "A8"
    assert verify.audit_id_for("C:/Users/x/.agent-reach/config.json")[0] == "A3"
