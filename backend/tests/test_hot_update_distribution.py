"""热补丁分发链路测试：白名单/验签/回滚/E2E 查-下-应用/overlay 加载。

全部用一次性测试密钥对，绝不碰真实私钥。
"""
import base64
import hashlib
import http.server
import json
import os
import sys
import threading
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services import updater  # noqa: E402
from app.services.updater import (  # noqa: E402
    LzhUpdater,
    UpdateApplyError,
    UpdateVerificationError,
    validate_patch_path,
)


def _keypair():
    priv = Ed25519PrivateKey.generate()
    seed = priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption())
    pub = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(seed).decode(), base64.b64encode(pub).decode()


@pytest.fixture()
def signing(monkeypatch):
    seed, pub = _keypair()
    monkeypatch.setenv("LZH_UPDATE_SIGNING_KEY", seed)
    monkeypatch.setenv("LZH_UPDATE_PUBLIC_KEY", pub)
    return seed, pub


def _bundle(tmp_path, files, version="1.0.71.1", base="1.0.71", extra_actions=None):
    meta = {"version": version, "min_supported_version": base,
            "release_notes": "测试补丁"}
    if extra_actions:
        meta["actions"] = extra_actions
    out = tmp_path / f"hotpatch-{version}.lzhupd"
    LzhUpdater.create_bundle(files, meta, out)
    return out


def test_whitelist_allows_only_effective_paths():
    assert validate_patch_path("frontend/index.html")
    assert validate_patch_path("skills/foo/SKILL.md")
    assert validate_patch_path("backend/_internal/contracts/identity.md")
    assert validate_patch_path("backend/_internal/app/llm/prompt/x.yaml")
    assert validate_patch_path("backend/hotpatch_overlay/app/services/foo.py")
    for bad in ("desktop/main.mjs", "backend/bin/llama-server.exe",
                "backend/app/services/foo.py", "data/app.db",
                "backend/_internal/app/services/foo.py",
                "backend/config/update_public_key.txt",
                "frontend/../backend/bin/x.dll"):
        with pytest.raises(UpdateVerificationError):
            validate_patch_path(bad)


def test_sign_verify_and_tamper_rejected(tmp_path, signing):
    bundle = _bundle(tmp_path, {"frontend/index.html": b"<html>v2</html>"})
    manifest = LzhUpdater.verify_bundle(
        bundle, current_version="1.0.71", enforce_patch_whitelist=True)
    assert manifest.version == "1.0.71.1"
    assert manifest.signature

    tampered = tmp_path / "tampered.lzhupd"
    with zipfile.ZipFile(bundle) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name.startswith("payload/"):
                data = b"<html>evil</html>"
            zout.writestr(name, data)
    with pytest.raises(UpdateVerificationError):
        LzhUpdater.verify_bundle(tampered, current_version="1.0.71",
                                 enforce_patch_whitelist=True)


def test_unsigned_and_wrong_key_rejected(tmp_path, signing, monkeypatch):
    monkeypatch.delenv("LZH_UPDATE_SIGNING_KEY")
    unsigned = _bundle(tmp_path, {"frontend/index.html": b"x"})
    with pytest.raises(UpdateVerificationError):
        LzhUpdater.verify_bundle(unsigned, current_version="1.0.71")

    monkeypatch.setenv("LZH_UPDATE_SIGNING_KEY", signing[0])
    signed = _bundle(tmp_path, {"frontend/index.html": b"y"})
    _, other_pub = _keypair()
    monkeypatch.setenv("LZH_UPDATE_PUBLIC_KEY", other_pub)
    with pytest.raises(UpdateVerificationError):
        LzhUpdater.verify_bundle(signed, current_version="1.0.71")


def test_incompatible_version_rejected(tmp_path, signing):
    bundle = _bundle(tmp_path, {"frontend/index.html": b"x"},
                     version="1.0.72.1", base="1.0.72")
    with pytest.raises(UpdateVerificationError):
        LzhUpdater.verify_bundle(bundle, current_version="1.0.71",
                                 enforce_patch_whitelist=True)


def test_apply_and_rollback_removes_added_files(tmp_path, signing):
    root = tmp_path / "resources"
    (root / "frontend" / "subdir").mkdir(parents=True)
    (root / "frontend" / "exist.txt").write_text("old", encoding="utf-8")
    bundle = _bundle(
        tmp_path,
        {"frontend/exist.txt": b"new", "frontend/added.txt": b"added"},
        extra_actions=[{"action": "delete", "path": "frontend/subdir"}],
    )
    with pytest.raises(UpdateApplyError):
        LzhUpdater.apply_bundle(bundle, root, current_version="1.0.71",
                                enforce_patch_whitelist=True)
    assert (root / "frontend" / "exist.txt").read_text() == "old"
    assert not (root / "frontend" / "added.txt").exists()
    assert (root / "frontend" / "subdir").is_dir()


def test_e2e_check_download_apply(tmp_path, signing, monkeypatch):
    # 临时安装布局（模拟 resources/）
    root = tmp_path / "resources"
    (root / "frontend").mkdir(parents=True)
    (root / "backend").mkdir()
    (root / "frontend" / "index.html").write_text("v1", encoding="utf-8")
    before = hashlib.sha256((root / "frontend" / "index.html").read_bytes()).hexdigest()

    bundle = _bundle(tmp_path, {
        "frontend/index.html": b"v2-patched",
        "backend/hotpatch_overlay/app/hotpatch_probe.py": b"VALUE = 'patched'\n",
    })
    meta = {
        "ok": True, "kind": "hot-patch", "version": "1.0.71.1",
        "base_version": "1.0.71", "min_supported_version": "1.0.71",
        "file": bundle.name, "download_url": f"/updates/{bundle.name}",
        "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "size": bundle.stat().st_size, "release_notes": "E2E 测试补丁",
        "published_at": "2026-12-22T00:00:00+08:00",
    }
    serve_dir = tmp_path / "serve"
    (serve_dir / "updates").mkdir(parents=True)
    (serve_dir / "updates" / "hot-meta").write_text(json.dumps(meta), encoding="utf-8")
    (serve_dir / "updates" / bundle.name).write_bytes(bundle.read_bytes())

    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(  # noqa: E731
        *a, directory=str(serve_dir), **kw)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for var in ("http_proxy", "https_proxy", "all_proxy",
                    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                    "no_proxy", "NO_PROXY"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("LZH_HOTPATCH_ROOT", str(root))
        monkeypatch.setenv(
            "LZH_HOTPATCH_META_URL",
            f"http://127.0.0.1:{server.server_address[1]}/updates/hot-meta")
        monkeypatch.setattr(updater, "CURRENT_APP_VERSION", "1.0.71")

        result = updater.check_and_apply_hot_patch(apply=True)
        assert result["stage"] == "applied", result
        assert result["needs_restart"] is True
        after = hashlib.sha256(
            (root / "frontend" / "index.html").read_bytes()).hexdigest()
        assert before != after
        assert (root / "frontend" / "index.html").read_text() == "v2-patched"
        assert (root / "backend" / "hotpatch_overlay" / "app"
                / "hotpatch_probe.py").exists()
        state = json.loads(
            (root / "backend" / "hotpatch_state.json").read_text(encoding="utf-8"))
        assert state["applied_patch_version"] == "1.0.71.1"

        # 再查一次：已是最新，不重复应用
        again = updater.check_and_apply_hot_patch(apply=True)
        assert again["stage"] == "up-to-date", again
    finally:
        server.shutdown()


def test_overlay_loader_loads_patched_module(tmp_path):
    overlay = tmp_path / "backend" / "hotpatch_overlay"
    (overlay / "app").mkdir(parents=True)
    (overlay / "app" / "hotpatch_probe_mod.py").write_text(
        "VALUE = 'from-overlay'\n", encoding="utf-8")
    (tmp_path / "backend" / "hotpatch_state.json").write_text(
        json.dumps({"applied_patch_version": "1.0.71.1"}), encoding="utf-8")

    os.environ["LZH_HOTPATCH_OVERLAY_DIR"] = str(overlay)
    try:
        import hotpatch_boot
        assert hotpatch_boot.install_hotpatch_overlay() == "1.0.71.1"
        sys.modules.pop("app.hotpatch_probe_mod", None)
        import importlib
        mod = importlib.import_module("app.hotpatch_probe_mod")
        assert mod.VALUE == "from-overlay"
    finally:
        os.environ.pop("LZH_HOTPATCH_OVERLAY_DIR", None)
        sys.modules.pop("app.hotpatch_probe_mod", None)
        sys.meta_path[:] = [
            f for f in sys.meta_path
            if f.__class__.__name__ != "_OverlayFinder"
        ]


# ── 查补丁超时/重试/文案（2026-12-22 安装版截图：查补丁失败：timed out）──

class _FakeMetaResponse:
    def __init__(self, status_code):
        self.status_code = status_code

    def json(self):
        return {}


def _fake_httpx_client(monkeypatch, outcomes):
    """outcomes: 每次 GET 的结果，Exception 实例则抛出，否则作 status_code 返回。"""
    import httpx

    calls = {"count": 0, "timeouts": []}

    class FakeClient:
        def __init__(self, timeout=None, follow_redirects=None):
            calls["timeouts"].append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, headers=None):
            outcome = outcomes[min(calls["count"], len(outcomes) - 1)]
            calls["count"] += 1
            if isinstance(outcome, Exception):
                raise outcome
            return _FakeMetaResponse(outcome)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(updater, "_HOT_META_RETRY_DELAY", 0)
    return calls


def test_hot_meta_404_is_up_to_date_not_failure(monkeypatch):
    # 暂无补丁 ≠ 失败：不重试、不报 error（前端据此不显示重试按钮）
    calls = _fake_httpx_client(monkeypatch, [404])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "up-to-date", result
    assert "暂无" in result["message"]
    assert calls["count"] == 1


def test_hot_meta_timeout_retries_once_then_succeeds(monkeypatch):
    import httpx

    calls = _fake_httpx_client(
        monkeypatch, [httpx.TimeoutException("timed out"), 404])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "up-to-date", result
    assert calls["count"] == 2
    # 超时放宽到 60 秒，不再是旧的单次 20 秒
    assert calls["timeouts"] == [60.0, 60.0]


def test_hot_meta_timeout_twice_chinese_message(monkeypatch):
    import httpx

    calls = _fake_httpx_client(
        monkeypatch, [httpx.TimeoutException("timed out")])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "error", result
    assert calls["count"] == 2
    assert "查补丁超时" in result["message"]
    assert "timed out" not in result["message"]
    assert result.get("retryable") is True


def test_hot_meta_connect_error_chinese_message(monkeypatch):
    import httpx

    _fake_httpx_client(
        monkeypatch,
        [httpx.ConnectError("[Errno 11001] getaddrinfo failed")])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "error", result
    assert "连不上更新服务器" in result["message"]
    assert "getaddrinfo" not in result["message"]
    assert result.get("retryable") is True


def test_hot_meta_server_5xx_retries_once(monkeypatch):
    calls = _fake_httpx_client(monkeypatch, [503, 404])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "up-to-date", result
    assert calls["count"] == 2
