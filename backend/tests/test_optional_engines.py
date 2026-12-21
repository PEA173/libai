"""可选引擎（LibreOffice/Ollama）按需下载全链路测试：本地源模拟。

覆盖：未下载态如实 / 下载中进度落下载中心 / 哈希失败→重试成功 / 断点续传 /
zip 条目 Range 拉取 + CRC / 原子落位 / LibreOffice 挂载与 DSH 更新后重挂 /
安装器勾选消费 / 打包排除规则 / ollama_manager downloaded 来源解析。
真实下载源（npm / GitHub 镜像）在沙箱无外网，未在此验证（UNVERIFIED）。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import io
import json
import os
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.optional_engines import (  # noqa: E402
    ENGINE_ASR,
    ENGINE_BROWSER,
    ENGINE_CLOUDFLARED,
    ENGINE_LIBREOFFICE,
    ENGINE_OLLAMA,
    ENGINE_VISION,
    OptionalEngineService,
    installer_selection_path,
)


def _make_libreoffice_tgz(wasm_payload: bytes = b"\x00asm-fake-wasm" * 64) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        pkg = json.dumps({"name": "@deepseek-ai/libreoffice-kit-wasm", "version": "0.2.3"}).encode()
        for name, data in (
            ("package/package.json", pkg),
            ("package/assets/dsoffice.wasm", wasm_payload),
            ("package/assets/dsoffice.data", b"fake-data" * 32),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _make_ollama_zip(exe_payload: bytes = b"MZ" + b"\x90" * 4096) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ollama.exe", exe_payload)
        # 大文件条目：证明只 Range 拉 ollama.exe，不下整包
        zf.writestr("lib/ollama/cuda_v12/big.dll", os.urandom(300_000))
    return buf.getvalue()


class _RangeHandler(BaseHTTPRequestHandler):
    files: dict = {}
    range_log: list = []
    bytes_served: int = 0

    def log_message(self, *args):  # noqa: D102
        pass

    def do_HEAD(self):  # noqa: N802
        data = self.files.get(self.path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        data = self.files.get(self.path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        range_header = self.headers.get("Range") or ""
        start, end = 0, len(data) - 1
        status = 200
        if range_header.startswith("bytes="):
            spec = range_header[len("bytes="):]
            lo, _, hi = spec.partition("-")
            start = int(lo) if lo else 0
            end = int(hi) if hi else len(data) - 1
            end = min(end, len(data) - 1)
            status = 206
            type(self).range_log.append((self.path, start, end))
        chunk = data[start:end + 1]
        type(self).bytes_served += len(chunk)
        self.send_response(status)
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.end_headers()
        self.wfile.write(chunk)


@pytest.fixture()
def local_source(tmp_path, monkeypatch):
    tgz = _make_libreoffice_tgz()
    ollama_zip = _make_ollama_zip()
    _RangeHandler.files = {"/libreoffice.tgz": tgz, "/ollama.zip": ollama_zip}
    _RangeHandler.range_log = []
    _RangeHandler.bytes_served = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    data_dir = tmp_path / "data"
    node_modules = tmp_path / "runtime" / "dsh" / "node_modules"
    (node_modules / "@deepseek-ai").mkdir(parents=True)

    monkeypatch.setenv("LIBAI_ENGINE_LIBREOFFICE_URL", f"{base}/libreoffice.tgz")
    monkeypatch.setenv("LIBAI_ENGINE_LIBREOFFICE_SHA256", hashlib.sha256(tgz).hexdigest())
    monkeypatch.setenv("LIBAI_ENGINE_OLLAMA_URL", f"{base}/ollama.zip")
    monkeypatch.delenv("LIBAI_ENGINE_OLLAMA_SHA256", raising=False)
    monkeypatch.delenv("LIBAI_ENGINES_DIR", raising=False)
    monkeypatch.setenv("DOWNLOAD_TASKS_DB_PATH", str(tmp_path / "download_tasks.db"))
    # 本地源模拟必须绕过沙箱代理
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")

    service = OptionalEngineService(data_dir=data_dir, dsh_node_modules=node_modules)
    yield {
        "service": service,
        "data_dir": data_dir,
        "node_modules": node_modules,
        "tgz": tgz,
        "ollama_zip": ollama_zip,
        "base": base,
        "tmp_path": tmp_path,
    }
    server.shutdown()


def test_not_installed_state_is_honest(local_source):
    service = local_source["service"]
    for engine_id in (ENGINE_OLLAMA, ENGINE_LIBREOFFICE):
        status = service.status(engine_id)
        assert status["state"] == "not_installed", status
        assert status["installed"] is False
        assert status["available"] is False
        assert status["approx_size_mb"] in (35, 145)
        assert status["download_source_configured"] is True
        assert status["restart_required"] is False


def test_libreoffice_download_install_and_link(local_source):
    service = local_source["service"]
    status = asyncio.run(service._install_async(ENGINE_LIBREOFFICE))
    assert status["state"] == "installed", status
    assert status["installed"] is True
    assert status["available"] is True
    assert status["availability_source"] == "downloaded"
    assert status["hash_verified"] is True
    # 已挂载进 DSH 运行时 node_modules，office-kit 能解析到
    target = local_source["node_modules"] / "@deepseek-ai" / "libreoffice-kit-wasm"
    assert (target / "package.json").is_file()
    assert (target / "assets" / "dsoffice.wasm").is_file()
    # 下载中心有完成记录
    from app.services.download_task_store import list_tasks

    rows = list_tasks(kind="engine")
    assert any(r["ref_id"] == ENGINE_LIBREOFFICE and r["status"] == "completed" for r in rows)

    # 模拟 DSH 更新换掉 runtime：链接消失后状态查询自动重挂（不重下）
    if target.is_symlink():
        target.unlink()
    else:
        import shutil

        shutil.rmtree(target)
    assert not (target / "package.json").exists()
    status2 = service.status(ENGINE_LIBREOFFICE)
    assert status2["available"] is True
    assert (target / "package.json").is_file()


def test_libreoffice_hash_failure_then_retry(local_source, monkeypatch):
    service = local_source["service"]
    # 先给错误哈希：下载完成但校验失败 → failed，残片删除
    monkeypatch.setenv("LIBAI_ENGINE_LIBREOFFICE_SHA256", "0" * 64)
    status = asyncio.run(service._install_async(ENGINE_LIBREOFFICE))
    assert status["state"] == "failed", status
    assert "哈希" in status["error"]
    assert status["installed"] is False
    part = local_source["data_dir"] / "engines" / ".libreoffice.part"
    assert not part.exists()
    from app.services.download_task_store import list_tasks

    rows = list_tasks(kind="engine")
    assert any(r["ref_id"] == ENGINE_LIBREOFFICE and r["status"] == "failed" for r in rows)

    # 修好哈希后重试成功
    monkeypatch.setenv(
        "LIBAI_ENGINE_LIBREOFFICE_SHA256",
        hashlib.sha256(local_source["tgz"]).hexdigest(),
    )
    status2 = asyncio.run(service._install_async(ENGINE_LIBREOFFICE))
    assert status2["state"] == "installed", status2
    assert status2["available"] is True


def test_libreoffice_resume_from_part(local_source):
    service = local_source["service"]
    engines = local_source["data_dir"] / "engines"
    engines.mkdir(parents=True)
    tgz = local_source["tgz"]
    cut = len(tgz) // 2
    (engines / ".libreoffice.part").write_bytes(tgz[:cut])
    _RangeHandler.range_log = []
    status = asyncio.run(service._install_async(ENGINE_LIBREOFFICE))
    assert status["state"] == "installed", status
    # 服务端收到从 cut 处续传的 Range 请求
    assert any(path == "/libreoffice.tgz" and start == cut
               for path, start, _end in _RangeHandler.range_log), _RangeHandler.range_log


def test_ollama_zip_entry_range_download(local_source):
    service = local_source["service"]
    zip_size = len(local_source["ollama_zip"])
    _RangeHandler.bytes_served = 0
    service._install_blocking(ENGINE_OLLAMA)
    status = service.status(ENGINE_OLLAMA)
    assert status["state"] == "installed", status
    assert status["available"] is True
    assert status["availability_source"] == "downloaded"
    assert status["hash_verified"] is True  # zip 中央目录 CRC32
    exe = local_source["data_dir"] / "engines" / "ollama" / "ollama.exe"
    assert exe.read_bytes()[:2] == b"MZ"
    # 只拉了 ollama.exe 条目 + 中央目录，远小于整包
    assert _RangeHandler.bytes_served < zip_size, (
        _RangeHandler.bytes_served, zip_size)


def test_installer_selection_consumed_once(local_source, monkeypatch):
    service = local_source["service"]
    path = installer_selection_path(local_source["data_dir"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "selected": ["ollama", "libreoffice"], "source": "installer",
        "version": "1.0.71", "consumed": False,
    }), encoding="utf-8")
    started = []
    monkeypatch.setattr(service, "start_install", lambda eid: started.append(eid) or {})
    assert service.consume_installer_selection() == ["ollama", "libreoffice"]
    assert started == ["ollama", "libreoffice"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["consumed"] is True
    # 第二次启动不再重复下载
    assert service.consume_installer_selection() == []


def test_installer_selection_none_selected(local_source, monkeypatch):
    service = local_source["service"]
    path = installer_selection_path(local_source["data_dir"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"selected": [], "consumed": False}), encoding="utf-8")
    monkeypatch.setattr(
        service, "start_install",
        lambda eid: (_ for _ in ()).throw(AssertionError("不应启动下载")),
    )
    assert service.consume_installer_selection() == []
    assert json.loads(path.read_text(encoding="utf-8"))["consumed"] is True


def test_ollama_manager_downloaded_source(tmp_path):
    from app.core.ollama_manager import (
        BINARY_SOURCE_DOWNLOADED,
        BINARY_SOURCE_MISSING,
        resolve_engine_binary,
    )

    downloaded = tmp_path / "engines" / "ollama" / "ollama.exe"
    downloaded.parent.mkdir(parents=True)
    downloaded.write_bytes(b"MZ" + b"\x00" * 128)
    missing_embedded = str(tmp_path / "bin" / "ollama.exe")
    path, source = resolve_engine_binary(
        missing_embedded, candidates=[], downloaded_path=str(downloaded))
    assert (path, source) == (str(downloaded), BINARY_SOURCE_DOWNLOADED)

    path2, source2 = resolve_engine_binary(
        missing_embedded, candidates=[],
        downloaded_path=str(tmp_path / "nope" / "ollama.exe"))
    assert source2 == BINARY_SOURCE_MISSING


def test_pack_dsh_runtime_excludes_libreoffice_wasm(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "pack_dsh_runtime", repo / "scripts" / "release" / "pack_dsh_runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    src = tmp_path / "dsh-runtime"
    files = {
        "node_modules/@deepseek-ai/dsh/lib/bin.js": b"entry",
        "node_modules/@deepseek-ai/libreoffice-kit/lib/index.js": b"kit",
        "node_modules/@deepseek-ai/libreoffice-kit-wasm/package.json": b"{}",
        "node_modules/@deepseek-ai/libreoffice-kit-wasm/assets/dsoffice.wasm": b"wasm",
    }
    for rel, data in files.items():
        dest = src / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    kept, _skipped = module.collect_runtime_files(src)
    rels = [rel for _path, rel in kept]
    assert "node_modules/@deepseek-ai/dsh/lib/bin.js" in rels
    assert "node_modules/@deepseek-ai/libreoffice-kit/lib/index.js" in rels
    assert not any("libreoffice-kit-wasm" in rel for rel in rels), rels


def test_optional_engines_api(local_source, monkeypatch):
    import app.services.optional_engines as svc_module
    from app.api.optional_engines import install_optional_engine, list_optional_engines
    from fastapi import HTTPException

    monkeypatch.setattr(
        svc_module, "get_optional_engine_service", lambda: local_source["service"])
    payload = asyncio.run(list_optional_engines())
    engines = payload["data"]["engines"]
    assert [e["id"] for e in engines] == [
        ENGINE_OLLAMA, ENGINE_LIBREOFFICE, ENGINE_ASR,
        ENGINE_VISION, ENGINE_CLOUDFLARED, ENGINE_BROWSER]
    assert all("missing_files" in e for e in engines)
    assert all(e["state"] == "not_installed" for e in engines[:2])

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(install_optional_engine("nope"))
    assert exc_info.value.status_code == 404


def test_asr_repair_downloads_only_missing_decoder(local_source, monkeypatch):
    """语音补齐：本机已有 encoder/joiner/tokens 时只下载缺的 decoder。"""
    from app.services import asr_engine
    from app.services.optional_engines import ASR_MODEL_FILES, ASR_MODEL_NAME

    decoder = b"fake-decoder-fp32" * 128
    _RangeHandler.files["/asr/decoder-epoch-99-avg-1.onnx"] = decoder
    monkeypatch.setenv("LIBAI_ENGINE_ASR_URL", f"{local_source['base']}/asr")

    # 残缺随包目录：三件在、decoder 缺
    bundled = local_source["tmp_path"] / "bundled" / ASR_MODEL_NAME
    bundled.mkdir(parents=True)
    for name in ASR_MODEL_FILES:
        if "decoder" not in name:
            (bundled / name).write_bytes(b"local-" + name.encode())
    monkeypatch.setattr(asr_engine, "model_dir_candidates", lambda: [bundled])
    monkeypatch.setattr(asr_engine, "_dependency_ok", lambda: True)

    service = local_source["service"]
    before = _RangeHandler.bytes_served
    service._install_blocking(ENGINE_ASR)
    served = _RangeHandler.bytes_served - before
    assert served == len(decoder)  # 只下了 decoder，没重下已有三件

    install_model = service.install_dir(ENGINE_ASR) / ASR_MODEL_NAME
    for name in ASR_MODEL_FILES:
        assert (install_model / name).is_file()
    assert (install_model / "decoder-epoch-99-avg-1.onnx").read_bytes() == decoder
    assert (install_model / "tokens.txt").read_bytes().startswith(b"local-")
    status = service.status(ENGINE_ASR)
    assert status["installed"] is True
    manifest = json.loads(
        (service.install_dir(ENGINE_ASR) / "installed.json").read_text(encoding="utf-8"))
    assert manifest["downloaded_files"] == ["decoder-epoch-99-avg-1.onnx"]
    assert manifest["hash_verified"] is False  # 无官方哈希，如实不假装


# ==================== 新增三项：视觉 / cloudflared / 浏览器内核 ====================

def test_vision_repair_downloads_only_missing_mmproj(local_source, monkeypatch):
    """llama 视觉：二进制随包在位、主模型已有时只下载缺的 mmproj。"""
    from app.services import vision_engine
    from app.services.optional_engines import VISION_MODEL_FILES

    mmproj_name = VISION_MODEL_FILES[1][0]
    mmproj = b"GGUF" + b"\x00" * 2048
    _RangeHandler.files[f"/vision/{mmproj_name}"] = mmproj
    monkeypatch.setenv("LIBAI_ENGINE_VISION_URL", f"{local_source['base']}/vision")

    # 随包侧：llama-server.exe 在位 + 主模型已有（非官方文件名也认），mmproj 缺
    bin_dir = local_source["tmp_path"] / "bin"
    bin_dir.mkdir()
    (bin_dir / "llama-server.exe").write_bytes(b"MZ" + b"\x00" * 64)
    model_dir = local_source["tmp_path"] / "data" / "models" / "vision" / "qwen2.5-vl-3b-instruct"
    model_dir.mkdir(parents=True)
    (model_dir / "my-main-model.gguf").write_bytes(b"GGUF" + b"\x01" * 1024)
    monkeypatch.setattr(
        vision_engine, "resolve_paths",
        lambda: (str(bin_dir / "llama-server.exe"), str(model_dir),
                 str(local_source["tmp_path"] / "pid"), str(local_source["tmp_path"] / "log")))

    service = local_source["service"]
    before_status = service.status(ENGINE_VISION)
    assert before_status["state"] == "not_installed"
    assert any("mmproj" in m for m in before_status["missing_files"])
    assert not any("主模型" in m for m in before_status["missing_files"])

    before = _RangeHandler.bytes_served
    service._install_blocking(ENGINE_VISION)
    assert _RangeHandler.bytes_served - before == len(mmproj)  # 只下了 mmproj

    status = service.status(ENGINE_VISION)
    assert status["state"] == "installed" and status["available"] is True, status
    assert status["availability_source"] == "downloaded"
    assert status["missing_files"] == []
    assert status["hash_verified"] is False  # 无官方哈希清单，如实不假装
    manifest = json.loads(
        (service.install_dir(ENGINE_VISION) / "installed.json").read_text(encoding="utf-8"))
    assert manifest["downloaded_files"] == [mmproj_name]
    assert manifest["file_sha256"][mmproj_name] == hashlib.sha256(mmproj).hexdigest()

    # 消费方：vision_engine 能从补齐目录认到两件套
    mgr = vision_engine.VisionEngineManager(
        binary_path=str(bin_dir / "llama-server.exe"), model_dir=str(model_dir))
    pair = mgr.model_files()
    assert pair is not None and pair[1].endswith(mmproj_name)


def test_vision_bad_gguf_magic_fails_and_cleans_part(local_source, monkeypatch):
    from app.services import vision_engine
    from app.services.optional_engines import VISION_MODEL_FILES

    main_name, mmproj_name = VISION_MODEL_FILES[0][0], VISION_MODEL_FILES[1][0]
    _RangeHandler.files[f"/vision/{main_name}"] = b"GGUF" + b"\x00" * 512
    _RangeHandler.files[f"/vision/{mmproj_name}"] = b"NOT-A-GGUF" * 64
    monkeypatch.setenv("LIBAI_ENGINE_VISION_URL", f"{local_source['base']}/vision")
    empty_model = local_source["tmp_path"] / "empty-model"
    monkeypatch.setattr(
        vision_engine, "resolve_paths",
        lambda: (str(local_source["tmp_path"] / "no-llama.exe"), str(empty_model),
                 "pid", "log"))
    service = local_source["service"]
    status = asyncio.run(service._install_async(ENGINE_VISION))
    assert status["state"] == "failed" and "GGUF" in status["error"], status
    assert not (local_source["data_dir"] / "engines" /
                f".vision-{mmproj_name}.part").exists()


def test_cloudflared_download_hash_and_tunnel_lookup(local_source, monkeypatch):
    exe = b"MZ" + b"\x90" * 4096
    _RangeHandler.files["/cloudflared.exe"] = exe
    monkeypatch.setenv("LIBAI_ENGINE_CLOUDFLARED_URL",
                       f"{local_source['base']}/cloudflared.exe")
    # 先给错误哈希：失败可重试
    monkeypatch.setenv("LIBAI_ENGINE_CLOUDFLARED_SHA256", "0" * 64)
    service = local_source["service"]
    before = service.status(ENGINE_CLOUDFLARED)
    assert before["state"] == "not_installed"
    assert any("cloudflared" in m for m in before["missing_files"])
    status = asyncio.run(service._install_async(ENGINE_CLOUDFLARED))
    assert status["state"] == "failed" and "哈希" in status["error"], status

    monkeypatch.setenv("LIBAI_ENGINE_CLOUDFLARED_SHA256",
                       hashlib.sha256(exe).hexdigest())
    status2 = asyncio.run(service._install_async(ENGINE_CLOUDFLARED))
    assert status2["state"] == "installed" and status2["available"] is True, status2
    assert status2["hash_verified"] is True
    assert status2["missing_files"] == []

    # 消费方：隧道 find_binary 认下载落点
    monkeypatch.setenv("LIZUI_DATA_DIR", str(local_source["data_dir"]))
    monkeypatch.delenv("CLOUDFLARED_BIN", raising=False)
    from app.api.mobile_sync import CloudflareTunnelManager

    found = CloudflareTunnelManager().find_binary()
    assert found is not None and found.endswith(
        os.path.join("engines", "cloudflared", "cloudflared.exe")), found


def _make_browser_zip(inner: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(inner, b"MZ" + b"\x00" * 1024)
        zf.writestr(inner.rsplit("/", 1)[0] + "/resources.pak", b"pak" * 64)
    return buf.getvalue()


def test_browser_kernel_download_extract_and_partial_repair(local_source, monkeypatch):
    chrome_zip = _make_browser_zip("chrome-win64/chrome.exe")
    shell_zip = _make_browser_zip("chrome-headless-shell-win64/chrome-headless-shell.exe")
    _RangeHandler.files["/browser/chrome-win64.zip"] = chrome_zip
    _RangeHandler.files["/browser/chrome-headless-shell-win64.zip"] = shell_zip
    monkeypatch.setenv("LIBAI_ENGINE_BROWSER_URL", f"{local_source['base']}/browser")
    monkeypatch.setenv("LIBAI_BROWSER_REVISION", "9999")

    browsers_dir = local_source["tmp_path"] / "cache" / "ms-playwright"
    service = OptionalEngineService(
        data_dir=local_source["data_dir"], browsers_dir=browsers_dir)
    # 隔离：不认沙箱系统内核、不读真实 playwright 版本
    monkeypatch.setattr(service, "_system_browsers_dir",
                        lambda: local_source["tmp_path"] / "no-system")
    monkeypatch.setattr(service, "_playwright_chromium_info",
                        lambda: {"revision": "", "browser_version": "",
                                 "playwright_version": ""})

    before = service.status(ENGINE_BROWSER)
    assert before["state"] == "not_installed", before
    assert len(before["missing_files"]) == 2

    # 已有 Chromium、只缺无头壳：只下载无头壳那一份
    pre = browsers_dir / "chromium-9999" / "chrome-win64"
    pre.mkdir(parents=True)
    (pre / "chrome.exe").write_bytes(b"MZ" + b"\x00" * 128)
    mid = service.status(ENGINE_BROWSER)
    assert len(mid["missing_files"]) == 1 and "无头壳" in mid["missing_files"][0]

    served_before = _RangeHandler.bytes_served
    service._install_blocking(ENGINE_BROWSER)
    assert _RangeHandler.bytes_served - served_before == len(shell_zip)

    status = service.status(ENGINE_BROWSER)
    assert status["state"] == "installed" and status["available"] is True, status
    assert status["missing_files"] == []
    shell = (browsers_dir / "chromium_headless_shell-9999" /
             "chrome-headless-shell-win64" / "chrome-headless-shell.exe")
    assert shell.is_file()
    assert (browsers_dir / "chromium_headless_shell-9999" /
            "INSTALLATION_COMPLETE").is_file()
    from app.services.download_task_store import list_tasks

    rows = list_tasks(kind="engine")
    assert any(r["ref_id"] == ENGINE_BROWSER and r["status"] == "completed"
               and r["dest_path"] == str(browsers_dir) for r in rows)


def test_vision_split_pair_missing_is_explicit(local_source, monkeypatch):
    """主模型与 mmproj 分居两目录：missing_files 明示不在同一目录，不假装齐全。"""
    from app.services import vision_engine

    bundled = local_source["tmp_path"] / "bundled-vision"
    bundled.mkdir(parents=True)
    (bundled / "Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf").write_bytes(b"GGUF" + b"\x00" * 64)
    downloaded = (local_source["data_dir"] / "engines" / "vision"
                  / "qwen2.5-vl-3b-instruct")
    downloaded.mkdir(parents=True)
    (downloaded / "mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf").write_bytes(b"GGUF" + b"\x00" * 64)
    fake_bin = local_source["tmp_path"] / "llama-server.exe"
    fake_bin.write_bytes(b"MZ" + b"\x00" * 64)
    monkeypatch.setattr(
        vision_engine, "resolve_paths",
        lambda: (str(fake_bin), str(bundled), "", ""))
    service = OptionalEngineService(data_dir=local_source["data_dir"])
    status = service.status(ENGINE_VISION)
    assert status["available"] is False, status
    assert any("不在同一目录" in m for m in status["missing_files"]), status
