"""
P0-B-1：Fernet 基础设施单元测试
覆盖：
- encrypt → decrypt 往返
- 空值处理
- 错误 SECRET_KEY（密钥不匹配）
- 损坏密文 / 非 Fernet 格式
- mask_api_key / has_api_key 行为
- check_fernet_health 幂等且不抛异常

禁止触碰：model_config.json / apiKeys[].key / fallbackChain / 真实 API Key
"""
import pytest

from app.core import crypto


DEF_KEY = "p0b1-test-secret-key-with-sufficient-length-1234567890abcdef"


@pytest.fixture(autouse=True)
def _stable_secret(monkeypatch):
    """稳定 SECRET_KEY，保证测试确定性；用后自动还原。"""
    monkeypatch.setattr(crypto.settings, "SECRET_KEY", DEF_KEY)


# ---------- roundtrip ----------
def test_encrypt_decrypt_roundtrip():
    plain = "sk-test-super-secret-key"
    token = crypto.encrypt_api_key(plain)
    assert token
    assert token.startswith("gAAAAA")          # Fernet token 固定前缀
    assert plain not in token                   # 密文不含明文
    assert crypto.decrypt_api_key(token) == plain


# ---------- 空值处理 ----------
def test_empty_plaintext_roundtrip_is_noop():
    assert crypto.encrypt_api_key("") == ""
    assert crypto.decrypt_api_key("") == ""
    assert crypto.decrypt_api_key(None) == ""


# ---------- 错误 SECRET_KEY ----------
def test_decrypt_fails_with_wrong_secret_key(monkeypatch):
    plain = "sk-value-under-test"
    token = crypto.encrypt_api_key(plain)
    monkeypatch.setattr(crypto.settings, "SECRET_KEY", "a-different-but-valid-length-key-value-999999999999")
    assert crypto.decrypt_api_key(token) == ""   # 接口兼容：失败返回 ""


# ---------- 损坏密文 / 非 Fernet 格式 ----------
def test_decrypt_fails_with_corrupted_ciphertext():
    plain = "sk-value-under-test"
    token = crypto.encrypt_api_key(plain)
    corrupted = token[:-4] + "ZZZZ" if len(token) > 4 else token + "ZZZZ"
    assert crypto.decrypt_api_key(corrupted) == ""


def test_decrypt_fails_with_non_fernet_format():
    assert crypto.decrypt_api_key("clear-text-not-encrypted") == ""
    assert crypto.decrypt_api_key("sk-plain-leaked") == ""


# ---------- mask_api_key ----------
def test_mask_api_key() -> None:
    assert crypto.mask_api_key("sk-1234abcd") == "sk-1****abcd"   # 前4 sk-1 + 后4 abcd
    assert crypto.mask_api_key("short") == "****"                # len<=8 → ****
    assert crypto.mask_api_key("") == "****"
    assert crypto.mask_api_key(None) == "****"


# ---------- has_api_key ----------
def test_has_api_key():
    assert crypto.has_api_key(" x ") is True
    assert crypto.has_api_key("") is False
    assert crypto.has_api_key(None) is False


# ---------- check_fernet_health 幂等且不抛异常 ----------
def test_check_fernet_health_is_idempotent_and_safe(monkeypatch, caplog):
    monkeypatch.setattr(crypto, "_fernet_health_checked", False)
    assert crypto.check_fernet_health() is None   # 正常密钥不抛异常

    monkeypatch.setattr(crypto, "_fernet_health_checked", False)
    monkeypatch.setattr(crypto.settings, "SECRET_KEY", "")
    assert crypto.check_fernet_health() is None   # 缺失密钥仍不抛异常，仅告警
    assert any("SECRET_KEY 未设置" in r.message for r in caplog.records)