"""
增量差分热更新引擎 (.lzhupd) 专项单元测试 (Task 16.1)
=====================================================
涵盖：
1. 语义化版本比对逻辑；
2. Feed 更新元数据检查与版本兼容性判定；
3. .lzhupd 更新包打包与 SHA256 验签；
4. 篡改文件/损坏包安全拦截；
5. 文件增/删/改多原语应用；
6. 写入故障时原子安全回滚（保证原始文件无损）。
"""

import os
import shutil
import tempfile
from pathlib import Path
import pytest

@pytest.fixture(autouse=True)
def _signing_keys(monkeypatch):
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    priv = Ed25519PrivateKey.generate()
    seed = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setenv("LZH_UPDATE_SIGNING_KEY", base64.b64encode(seed).decode())
    monkeypatch.setenv("LZH_UPDATE_PUBLIC_KEY", base64.b64encode(pub).decode())


from app.services.updater import (
    LzhUpdater,
    UpdateManifest,
    UpdateVerificationError,
    UpdateApplyError,
    _compare_versions,
    _calculate_sha256,
)


def test_version_comparison():
    """验证语义化版本比较"""
    assert _compare_versions("1.0.0", "1.0.0") == 0
    assert _compare_versions("1.1.0", "1.0.0") == 1
    assert _compare_versions("1.0.0", "1.1.0") == -1
    assert _compare_versions("2.0.0", "1.9.9") == 1
    assert _compare_versions("1.0.1", "1.0.0.1") == 1


def test_feed_check_update():
    """验证 Feed 元数据解析与兼容性判定"""
    feed = {
        "latest_version": "1.2.0",
        "min_supported_version": "1.0.0",
        "release_notes": "性能优化与大纲升级",
        "download_url": "https://example.com/update-1.2.0.lzhupd",
    }
    # 正常升级
    res = LzhUpdater.check_update_from_feed("1.0.5", feed)
    assert res.has_update is True
    assert res.is_compatible is True
    assert res.latest_version == "1.2.0"

    # 已是最新版本
    res_latest = LzhUpdater.check_update_from_feed("1.2.0", feed)
    assert res_latest.has_update is False

    # 当前版本低于最低兼容基线
    feed_strict = {
        "latest_version": "2.0.0",
        "min_supported_version": "1.5.0",
        "release_notes": "重大重构",
    }
    res_incompat = LzhUpdater.check_update_from_feed("1.1.0", feed_strict)
    assert res_incompat.has_update is True
    assert res_incompat.is_compatible is False
    assert "低于最低支持版本" in res_incompat.error_message


def test_create_and_verify_bundle(tmp_path):
    """验证差分包创建与 SHA256 验签流程"""
    bundle_path = tmp_path / "update_1_1_0.lzhupd"
    files = {
        "ui/dist/index.html": b"<html><body>V1.1 NovelOS</body></html>",
        "backend/app/version.py": b'VERSION = "1.1.0"\n',
    }
    manifest_meta = {
        "version": "1.1.0",
        "min_supported_version": "1.0.0",
        "release_notes": "全新界面引擎与本地大纲树",
    }

    # 打包
    LzhUpdater.create_bundle(files, manifest_meta, bundle_path)
    assert bundle_path.exists()

    # 验签通过
    manifest = LzhUpdater.verify_bundle(bundle_path, current_version="1.0.0")
    assert manifest.version == "1.1.0"
    assert "ui/dist/index.html" in manifest.checksums
    assert manifest.checksums["ui/dist/index.html"] == _calculate_sha256(files["ui/dist/index.html"])


def test_tampered_bundle_rejection(tmp_path):
    """验证文件被恶意篡改或损坏时安全拒绝"""
    bundle_path = tmp_path / "tampered.lzhupd"
    files = {
        "app/test.txt": b"original content",
    }
    manifest_meta = {"version": "1.1.0", "min_supported_version": "1.0.0"}
    LzhUpdater.create_bundle(files, manifest_meta, bundle_path)

    # 模拟篡改 payload 内容
    import zipfile
    tampered_bundle = tmp_path / "tampered_bad.lzhupd"
    with zipfile.ZipFile(bundle_path, "r") as zf_in, zipfile.ZipFile(tampered_bundle, "w") as zf_out:
        for item in zf_in.infolist():
            data = zf_in.read(item.filename)
            if item.filename == "payload/app/test.txt":
                data = b"malicious injected bytes"
            zf_out.writestr(item, data)

    with pytest.raises(UpdateVerificationError) as exc_info:
        LzhUpdater.verify_bundle(tampered_bundle)
    assert "哈希校验失败" in str(exc_info.value)


def test_incompatible_version_rejection(tmp_path):
    """验证低版本客户端尝试跨越最低基线时拒绝"""
    bundle_path = tmp_path / "update_2_0.lzhupd"
    files = {"app/code.py": b"# v2 code"}
    manifest_meta = {"version": "2.0.0", "min_supported_version": "1.5.0"}
    LzhUpdater.create_bundle(files, manifest_meta, bundle_path)

    with pytest.raises(UpdateVerificationError) as exc_info:
        LzhUpdater.verify_bundle(bundle_path, current_version="1.2.0")
    assert "版本不兼容" in str(exc_info.value)


def test_apply_bundle_with_add_patch_delete(tmp_path):
    """验证多原语更新应用（新增、覆盖、删除）"""
    target_root = tmp_path / "app_root"
    target_root.mkdir()

    # 原有文件
    (target_root / "keep.txt").write_text("keep this", encoding="utf-8")
    (target_root / "modify.txt").write_text("old version", encoding="utf-8")
    (target_root / "obsolete.txt").write_text("to be deleted", encoding="utf-8")

    # 构建更新包
    bundle_path = tmp_path / "patch.lzhupd"
    files = {
        "modify.txt": b"new upgraded version",
        "new_feature.txt": b"brand new file",
    }
    manifest_meta = {
        "version": "1.1.0",
        "min_supported_version": "1.0.0",
        "actions": [{"action": "delete", "path": "obsolete.txt"}],
    }
    LzhUpdater.create_bundle(files, manifest_meta, bundle_path)

    # 执行应用
    result = LzhUpdater.apply_bundle(bundle_path, target_root, current_version="1.0.0")
    assert result["success"] is True
    assert result["version"] == "1.1.0"

    # 验证文件状态
    assert (target_root / "keep.txt").read_text(encoding="utf-8") == "keep this"
    assert (target_root / "modify.txt").read_text(encoding="utf-8") == "new upgraded version"
    assert (target_root / "new_feature.txt").read_text(encoding="utf-8") == "brand new file"
    assert not (target_root / "obsolete.txt").exists()


def test_apply_bundle_atomic_rollback(tmp_path, monkeypatch):
    """验证在应用过程中发生异常时，全量自动回滚并保持原貌"""
    target_root = tmp_path / "app_root_err"
    target_root.mkdir()

    (target_root / "critical.py").write_text("original critical logic", encoding="utf-8")
    (target_root / "legacy.txt").write_text("legacy file", encoding="utf-8")

    bundle_path = tmp_path / "bad_patch.lzhupd"
    files = {
        "critical.py": b"modified logic",
        "failing.py": b"crash trigger",
    }
    manifest_meta = {
        "version": "1.2.0",
        "min_supported_version": "1.0.0",
        "actions": [{"action": "delete", "path": "legacy.txt"}],
    }
    LzhUpdater.create_bundle(files, manifest_meta, bundle_path)

    # 模拟写入 failing.py 时抛出 OS 写入权限异常
    real_write_bytes = Path.write_bytes

    def fake_write_bytes(self, content):
        if "failing.py" in self.name:
            raise OSError("模拟磁盘故障写入受阻")
        return real_write_bytes(self, content)

    monkeypatch.setattr(Path, "write_bytes", fake_write_bytes)

    with pytest.raises(UpdateApplyError) as exc_info:
        LzhUpdater.apply_bundle(bundle_path, target_root, current_version="1.0.0")
    assert "已执行回滚" in str(exc_info.value)

    # 验证已安全恢复回滚：critical.py 依然是旧内容，legacy.txt 依然存在
    assert (target_root / "critical.py").read_text(encoding="utf-8") == "original critical logic"
    assert (target_root / "legacy.txt").read_text(encoding="utf-8") == "legacy file"


@pytest.mark.asyncio
async def test_update_http_endpoints():
    """验证热更新 HTTP 端点 (Task 16.1)"""
    from httpx import AsyncClient, ASGITransport
    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. 读当前版本与更新状态
        chk_resp = await client.get("/api/settings/update/check")
        assert chk_resp.status_code == 200
        chk_data = chk_resp.json()
        # 铁律：该端点不联网未检查，不许报 success/has_update=False 冒充已检查
        assert chk_data["success"] is False
        assert chk_data["data"]["checked"] is False
        assert chk_data["data"]["has_update"] is None
        assert "current_version" in chk_data["data"]

        # 2. 基于 Feed 查询
        feed_resp = await client.post(
            "/api/settings/update/check-feed",
            json={
                "feed_data": {
                    "latest_version": "1.3.0",
                    "min_supported_version": "1.0.0",
                    "release_notes": "端到端热更新能力",
                }
            },
        )
        assert feed_resp.status_code == 200
        feed_data = feed_resp.json()
        assert feed_data["success"] is True
        assert feed_data["data"]["has_update"] is True
        assert feed_data["data"]["latest_version"] == "1.3.0"



def test_unsigned_bundle_rejected(tmp_path, monkeypatch):
    monkeypatch.delenv("LZH_UPDATE_SIGNING_KEY", raising=False)
    bundle = tmp_path / "unsigned.lzhupd"
    LzhUpdater.create_bundle({"a.txt": b"x"}, {"version": "1.1.0"}, bundle)
    with pytest.raises(UpdateVerificationError, match="签名"):
        LzhUpdater.verify_bundle(bundle)


def test_path_traversal_rejected(tmp_path):
    bundle = tmp_path / "evil.lzhupd"
    LzhUpdater.create_bundle({"../evil.txt": b"x"}, {"version": "1.1.0"}, bundle)
    with pytest.raises(UpdateVerificationError, match="路径"):
        LzhUpdater.apply_bundle(bundle, tmp_path / "root")
    assert not (tmp_path / "evil.txt").exists()


def test_no_public_key_rejected(tmp_path, monkeypatch):
    """未配公钥 fail-closed：有签名也拒绝。"""
    bundle = tmp_path / "signed.lzhupd"
    LzhUpdater.create_bundle({"a.txt": b"x"}, {"version": "1.1.0"}, bundle)
    monkeypatch.delenv("LZH_UPDATE_PUBLIC_KEY", raising=False)
    # 沙箱/仓库未 provisioning 公钥文件时应拒绝；若已配公钥则签名不匹配同样拒绝
    with pytest.raises(UpdateVerificationError):
        LzhUpdater.verify_bundle(bundle)


def test_invalid_public_key_rejected(tmp_path, monkeypatch):
    bundle = tmp_path / "signed.lzhupd"
    LzhUpdater.create_bundle({"a.txt": b"x"}, {"version": "1.1.0"}, bundle)
    monkeypatch.setenv("LZH_UPDATE_PUBLIC_KEY", "not-base64!!")
    with pytest.raises(UpdateVerificationError, match="公钥"):
        LzhUpdater.verify_bundle(bundle)


def test_wrong_public_key_signature_rejected(tmp_path, monkeypatch):
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    bundle = tmp_path / "signed.lzhupd"
    LzhUpdater.create_bundle({"a.txt": b"x"}, {"version": "1.1.0"}, bundle)
    other_pub = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setenv("LZH_UPDATE_PUBLIC_KEY", base64.b64encode(other_pub).decode())
    with pytest.raises(UpdateVerificationError, match="签名"):
        LzhUpdater.verify_bundle(bundle)
