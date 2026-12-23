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
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _fake_httpx_client(monkeypatch, outcomes, single_url=True):
    """outcomes: 每次 GET 的结果，Exception 实例则抛出，(status, payload) 或 status_code 返回。"""
    import httpx

    calls = {"count": 0, "timeouts": [], "urls": []}

    class FakeClient:
        def __init__(self, timeout=None, follow_redirects=None, **kwargs):
            calls["timeouts"].append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, headers=None):
            calls["urls"].append(url)
            outcome = outcomes[min(calls["count"], len(outcomes) - 1)]
            calls["count"] += 1
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, tuple):
                return _FakeMetaResponse(outcome[0], outcome[1])
            return _FakeMetaResponse(outcome)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(updater, "_HOT_META_RETRY_DELAY", 0)
    if single_url:
        monkeypatch.setenv("LZH_HOTPATCH_META_URL", "https://libai-feedback.915376513.workers.dev/updates/hot-meta")
    else:
        monkeypatch.delenv("LZH_HOTPATCH_META_URL", raising=False)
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
    # 单节点快速回退超时 10 秒（8-12 秒区间）
    assert calls["timeouts"] == [10.0, 10.0]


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


def test_p0_1_merge_system_proxies_ignores_no_proxy_shortcircuit(monkeypatch):
    """P0-1：仅设 NO_PROXY 时不短路 Windows 注册表系统代理，且保留 localhost 绕过。"""
    import urllib.request

    for var in ("http_proxy", "https_proxy", "all_proxy",
                "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,::1")
    monkeypatch.setattr(
        urllib.request,
        "getproxies_registry",
        lambda: {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
        raising=False,
    )
    merged = updater._merge_system_proxies()
    assert merged["http"] == "http://127.0.0.1:7890"
    assert merged["https"] == "http://127.0.0.1:7890"
    assert "127.0.0.1" in merged["no"]
    mounts = updater._build_httpx_mounts()
    assert "http://" in mounts and "https://" in mounts
    assert mounts.get("all://127.0.0.1") is None
    assert mounts.get("all://localhost") is None


def test_p0_2_multi_node_fallback_and_same_origin_mirror_download(monkeypatch):
    """P0-2：首节点超时自动切下一镜像节点，下载 URL 走胜出镜像同源不跳回 github.com。"""
    import httpx

    base = updater._base_of(updater.CURRENT_APP_VERSION)
    calls = _fake_httpx_client(
        monkeypatch,
        [
            httpx.TimeoutException("mirror1 timeout"),
            (200, {
                "ok": True,
                "version": f"{base}.9",
                "base_version": base,
                "file": f"hotpatch-{base}.9.lzhupd",
                "download_url": f"/updates/hotpatch-{base}.9.lzhupd",
                "sha256": "a" * 64,
            }),
        ],
        single_url=False,
    )
    result = updater.check_and_apply_hot_patch(apply=False)
    assert result["stage"] == "available", result
    assert result["version"] == f"{base}.9"
    assert calls["count"] == 2
    assert "hk.gh-proxy.com" in calls["urls"][0]
    assert "gh-proxy.com" in calls["urls"][1]
    # 验证同源下载解析：胜出镜像直接拉同目录下 .lzhupd，不拼 /updates/ 也不跳回 github.com
    dl_url = updater._resolve_download_url(
        {"file": f"hotpatch-{base}.9.lzhupd", "download_url": f"/updates/hotpatch-{base}.9.lzhupd"},
        calls["urls"][1],
    )
    assert dl_url.startswith("https://gh-proxy.com/https://github.com/PEA173/libai/releases/latest/download/")
    assert dl_url.endswith(f"/hotpatch-{base}.9.lzhupd")


def test_p1_2_invalid_json_meta_is_retryable(monkeypatch):
    """P1-2：脏 JSON 响应统一返回 retryable=True。"""
    _fake_httpx_client(monkeypatch, [(200, ValueError("bad json"))])
    result = updater.check_and_apply_hot_patch(apply=True)
    assert result["stage"] == "error", result
    assert result.get("retryable") is True


def test_p2_2_overlay_loader_skips_mismatched_base_version(tmp_path, monkeypatch):
    """P2-2：整包升级到新基线后，hotpatch_boot 跳过加载旧基线残留 overlay。"""
    overlay = tmp_path / "backend" / "hotpatch_overlay"
    (overlay / "app").mkdir(parents=True)
    (tmp_path / "backend" / "hotpatch_state.json").write_text(
        json.dumps({"applied_patch_version": "1.0.75.3", "base_version": "1.0.75"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("LZH_HOTPATCH_OVERLAY_DIR", str(overlay))
    monkeypatch.setenv("LZH_APP_VERSION", "1.0.76")
    import hotpatch_boot
    assert hotpatch_boot.install_hotpatch_overlay() == ""


def test_needs_restart_cleared_after_backend_restart(tmp_path, monkeypatch):
    """重启后待重启标记必须清：applied_at 早于进程启动=已重启消化。"""
    from datetime import datetime, timedelta
    monkeypatch.setenv("LZH_HOTPATCH_ROOT", str(tmp_path))
    state_path = tmp_path / "backend" / "hotpatch_state.json"
    state_path.parent.mkdir(parents=True)
    base = updater._base_of(updater.CURRENT_APP_VERSION)
    old = (datetime.now() - timedelta(hours=1)).isoformat()
    state_path.write_text(json.dumps({
        "applied_patch_version": base + ".3", "base_version": base,
        "applied_at": old, "needs_restart": True,
    }), encoding="utf-8")
    status = updater.hotpatch_status()
    assert status["needs_restart"] is False
    assert status["effective_version"] == base + ".3"
    assert json.loads(state_path.read_text(encoding="utf-8"))["needs_restart"] is False
    # 本进程内刚应用的补丁仍须待重启
    state_path.write_text(json.dumps({
        "applied_patch_version": base + ".4", "base_version": base,
        "applied_at": datetime.now().isoformat(), "needs_restart": True,
    }), encoding="utf-8")
    assert updater.hotpatch_status()["needs_restart"] is True
