"""T-185「内置本地推理引擎」真实性验收（离线：不启动真进程、不联网、不动 bin/** 里的文件）。

钉死四件事：
1. 内置优先：resolve_paths() 在开发态/打包态（sys.frozen 桩）都指向 bin/ollama*，且内置那份
   真实存在时 resolve_engine_binary() 必须选内置，哪怕机器上同时装了 Ollama；
2. 两份都没有：状态明确"未就绪"，error 文案中性（不含路径/端口/异常名），技术细节只进 diagnostic；
3. 内置缺失但系统装了：回退到系统那份，同时 binary_source="system" + 真实路径，可诊断；
4. 打包清单：verify_bundle_manifest.py 缺一项退出码 1，齐全退出码 0（用临时木偶目录验证）。
"""

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import app.api.ollama as ollama_api
import app.core.ollama_manager as ollama_manager

BACKEND_DIR = Path(__file__).resolve().parent.parent
MANIFEST_SCRIPT = BACKEND_DIR / "scripts" / "verify_bundle_manifest.py"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _load_manifest_module():
    spec = importlib.util.spec_from_file_location("t185_verify_bundle_manifest", MANIFEST_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _fake_manager(binary_path: str, binary_source: str = None):
    """只提供 _probe_ollama 读取的字段；不碰任何真实进程。"""
    return types.SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        host="127.0.0.1",
        port=11434,
        binary_path=binary_path,
        models_dir="",
        pid_file_path="",
        process=None,
        binary_source=binary_source if binary_source is not None else "",
        embedded_binary_path=binary_path,
    )


def _stub_probes(monkeypatch):
    monkeypatch.setattr(ollama_manager, "is_port_open", lambda host, port: False)
    monkeypatch.setattr(ollama_manager, "is_pid_running_as_ollama", lambda pid: False)


def _neutrality_violations(text: str, extra_forbidden=()) -> list:
    """中性文案检查：路径 / 端口 / 异常名 / 内部字段名一样都不许出现。"""
    lowered = (text or "").lower()
    violations = []
    for token in ("11434", "11435", "ollama.exe", "backend", "\\", "/", "bin/", "error", "exception", "traceback", "binary_source"):
        if token in lowered:
            violations.append(token)
    for token in extra_forbidden:
        if token and token.lower() in lowered:
            violations.append(token)
    return violations


# ============================================================
# a. 内置路径优先（开发态 / 打包态桩）
# ============================================================

def test_a_resolve_paths_dev_mode_points_at_embedded_bin():
    binary_path, _, _ = ollama_manager.resolve_paths()
    ext = ".exe" if sys.platform == "win32" else ""
    assert Path(binary_path) == BACKEND_DIR / "bin" / f"ollama{ext}"
    assert Path(binary_path).is_file(), "内置那份必须真实存在，否则「内置优先」这条断言没有意义"


def test_a_resolve_paths_frozen_stub_prefers_exe_sibling_bin(tmp_path, monkeypatch):
    exe_dir = tmp_path / "app"
    (exe_dir / "bin").mkdir(parents=True)
    fake_bin = exe_dir / "bin" / "ollama.exe"
    fake_bin.write_bytes(b"MZ")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "梨最好食.exe"), raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "meipass"), raising=False)

    binary_path, models_dir, pid_file_path = ollama_manager.resolve_paths()
    assert Path(binary_path) == fake_bin, "打包态必须先在 exe 同级 bin/ 找，而不是 _MEIPASS"
    # 模型/PID 是持久化数据：只能落在 exe 同级的 data/，进 _MEIPASS 就会每次重启丢模型
    assert Path(models_dir).parent == exe_dir / "data"
    assert Path(pid_file_path).parent == exe_dir / "data"
    assert str(tmp_path / "meipass") not in str(models_dir)


def test_a_builtin_wins_even_when_system_ollama_installed(tmp_path):
    builtin = tmp_path / "backend" / "bin" / "ollama.exe"
    builtin.parent.mkdir(parents=True)
    builtin.write_bytes(b"MZ")
    system = tmp_path / "LOCALAPPDATA" / "Programs" / "Ollama" / "ollama.exe"
    system.parent.mkdir(parents=True)
    system.write_bytes(b"MZ")

    path, source = ollama_manager.resolve_engine_binary(str(builtin), candidates=[str(system)])
    assert (path, source) == (str(builtin), ollama_manager.BINARY_SOURCE_EMBEDDED)


# ============================================================
# b. 内置缺失 + 系统缺失 ⇒ 明确"未就绪"，文案中性
# ============================================================

def test_b_resolve_engine_binary_reports_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty-localappdata"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "empty-programfiles"))
    monkeypatch.setattr(ollama_manager.shutil, "which", lambda name: None)

    expected = str(tmp_path / "backend" / "bin" / "ollama.exe")
    path, source = ollama_manager.resolve_engine_binary(expected)
    assert source == ollama_manager.BINARY_SOURCE_MISSING
    assert path == expected, "缺失时要返回内置那份的期望路径（诊断用），不能编一个存在的路径"


def test_b_probe_reports_not_ready_with_neutral_copy(tmp_path, monkeypatch):
    missing = str(tmp_path / "nothing-here" / "bin" / "ollama.exe")
    monkeypatch.setattr(
        ollama_manager, "get_manager",
        lambda: _fake_manager(missing, ollama_manager.BINARY_SOURCE_MISSING),
    )
    _stub_probes(monkeypatch)

    result = _run(ollama_api._probe_ollama())

    assert result["binary_present"] is False
    assert result["binary_source"] == ollama_manager.BINARY_SOURCE_MISSING
    assert result["running"] is False
    assert result["engine_state"] == ollama_api.ENGINE_STATE_NOT_LISTENING
    assert result["error_code"] == "engine_missing"
    assert ("未就绪" in result["error"]) or ("不可用" in result["error"]), "必须明确说未就绪/不可用，不能沉默也不能假装可用"
    assert _neutrality_violations(result["error"], extra_forbidden=(str(tmp_path),)) == [], "用户可见文案必须中性"
    # 技术细节不许丢：只放进 diagnostic（日志/诊断用），不进用户文案
    assert "binary_source" in result["diagnostic"]
    assert str(tmp_path) in result["diagnostic"]


def test_b_start_service_refuses_when_both_missing(tmp_path, monkeypatch):
    missing = str(tmp_path / "nothing-here" / "bin" / "ollama.exe")
    monkeypatch.setattr(ollama_manager, "resolve_paths", lambda: (missing, str(tmp_path / "data"), str(tmp_path / "data" / "ollama.pid")))
    monkeypatch.setattr(ollama_manager, "system_ollama_candidates", lambda: [])
    _stub_probes(monkeypatch)

    mgr = ollama_manager.EmbeddedOllamaManager()
    assert mgr.binary_source == ollama_manager.BINARY_SOURCE_MISSING
    assert _run(mgr.start_service()) is False, "两份都没有时绝不能假装拉起成功"


# ============================================================
# c. 内置缺失 + 系统存在 ⇒ 用系统那份，但必须标明用的是哪一份
# ============================================================

def test_c_resolve_engine_binary_falls_back_to_system(tmp_path):
    builtin_missing = str(tmp_path / "backend" / "bin" / "ollama.exe")
    system = tmp_path / "LOCALAPPDATA" / "Programs" / "Ollama" / "ollama.exe"
    system.parent.mkdir(parents=True)
    system.write_bytes(b"MZ")

    path, source = ollama_manager.resolve_engine_binary(builtin_missing, candidates=[str(system)])
    assert (path, source) == (str(system), ollama_manager.BINARY_SOURCE_SYSTEM)


def test_c_manager_and_probe_label_the_system_binary(tmp_path, monkeypatch):
    builtin_missing = str(tmp_path / "backend" / "bin" / "ollama.exe")
    system = tmp_path / "LOCALAPPDATA" / "Programs" / "Ollama" / "ollama.exe"
    system.parent.mkdir(parents=True)
    system.write_bytes(b"MZ")

    monkeypatch.setattr(
        ollama_manager, "resolve_paths",
        lambda: (builtin_missing, str(tmp_path / "backend" / "data"), str(tmp_path / "backend" / "data" / "ollama.pid")),
    )
    monkeypatch.setattr(ollama_manager, "system_ollama_candidates", lambda: [str(system)])

    mgr = ollama_manager.EmbeddedOllamaManager()
    assert mgr.binary_path == str(system)
    assert mgr.binary_source == ollama_manager.BINARY_SOURCE_SYSTEM
    assert mgr.embedded_binary_path == builtin_missing, "内置那份期望路径要留档，否则分不清「没带」和「带了没用上」"

    monkeypatch.setattr(ollama_manager, "get_manager", lambda: mgr)
    _stub_probes(monkeypatch)
    result = _run(ollama_api._probe_ollama())

    assert result["binary_present"] is True
    assert result["binary_source"] == ollama_manager.BINARY_SOURCE_SYSTEM, "回退了就必须在状态里标明是系统那份"
    assert result["binary_path"] == str(system)
    assert result["error"] is None


# ============================================================
# d. 打包清单脚本：缺一项退出码 1，齐全退出码 0
# ============================================================

def _puppet_bundle(tmp_path) -> Path:
    manifest = _load_manifest_module()
    root = tmp_path / "dist" / "梨最好食"
    (root / "bin").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "data" / "models").mkdir(parents=True)
    for name in manifest.REQUIRED_BIN_FILES:
        (root / "bin" / name).write_bytes(b"MZ")
    for name in manifest.REQUIRED_CONFIG_FILES:
        (root / "config" / name).write_text(json.dumps({"providers": []}), encoding="utf-8")
    return root


def _run_manifest(root: Path):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, str(MANIFEST_SCRIPT), "--root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
    )


def test_d_manifest_passes_on_complete_bundle(tmp_path):
    root = _puppet_bundle(tmp_path)
    proc = _run_manifest(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK" in proc.stdout


def test_d_manifest_fails_when_one_engine_file_missing(tmp_path):
    root = _puppet_bundle(tmp_path)
    (root / "bin" / "libllama.dll").unlink()
    proc = _run_manifest(root)
    assert proc.returncode == 1, "少一个引擎依赖必须红"
    assert "libllama.dll" in proc.stdout


def test_d_manifest_fails_when_data_skeleton_missing(tmp_path):
    root = _puppet_bundle(tmp_path)
    (root / "data" / "models").rmdir()
    proc = _run_manifest(root)
    assert proc.returncode == 1, "空目录骨架缺失也必须红（安装器最容易漏它）"
    assert "data/models" in proc.stdout


def test_d_manifest_repo_backend_is_complete():
    """仓库 backend/ 现在这份必须通过（否则说明清单本身写错了）。"""
    proc = _run_manifest(BACKEND_DIR)
    assert proc.returncode == 0, proc.stdout + proc.stderr
