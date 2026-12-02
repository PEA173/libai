"""
P0-B-3：fallbackChain[].apiKey 加密迁移（方案 A，仅持久化层）

覆盖：
- 明文 apiKey → 密文 + encrypted:true
- encrypted:true → 解密为内存明文
- 空 apiKey / ollama 固定值兼容
- 幂等 / roundtrip / 消费点无感
- 不触碰 call_llm / fallback resolver / provider adapter（仅边界函数）

本测试只操作构造的内存 dict，不触碰真实 model_config.json 与 apiKeys 池结构。
"""
import hashlib
from unittest.mock import patch

from app.core import llm_helper, crypto

DEF_KEY = "p0b3-test-secret-key-with-sufficient-length-1234567890abcdef"


def _real_config_snapshot():
    """真实 model_config.json 的内容指纹，用于断言测试未污染用户配置。"""
    path = llm_helper.model_config_file()
    try:
        with open(path, "rb") as fh:
            return hashlib.md5(fh.read()).hexdigest()
    except OSError:
        return None


def _fb(apiKey="sk-fb-plain", encrypted=None, apiKeys=None):
    entry = {
        "id": "fb1",
        "provider": "openai_compatible",
        "modelId": "model-fb",
        "apiKey": apiKey,
        "priority": 1,
    }
    if encrypted is not None:
        entry["encrypted"] = encrypted
    if apiKeys is not None:
        entry.pop("apiKey", None)
        entry["apiKeys"] = apiKeys
    return entry


# ---------- 明文 apiKey → 密文 ----------
def test_plaintext_fallback_migrates_to_ciphertext():
    config = {"fallbackChain": [_fb(apiKey="sk-fb-secret")]}
    assert llm_helper._has_plaintext_fallback_keys(config) is True

    changed = llm_helper._encrypt_fallback_keys_inplace(config)
    entry = config["fallbackChain"][0]

    assert changed is True
    assert entry["encrypted"] is True
    assert entry["apiKey"].startswith("gAAAAA")
    assert "sk-fb-secret" not in entry["apiKey"]
    # 非密钥字段不加密
    assert entry["id"] == "fb1"
    assert entry["provider"] == "openai_compatible"


# ---------- encrypted:true → 解密为明文 ----------
def test_encrypted_fallback_decrypts_to_plaintext():
    encrypted = crypto.encrypt_api_key("sk-fb-in-memory")
    config = {"fallbackChain": [_fb(apiKey=encrypted, encrypted=True)]}

    llm_helper._decrypt_fallback_keys_inplace(config)
    entry = config["fallbackChain"][0]
    assert entry["apiKey"] == "sk-fb-in-memory"
    assert entry["encrypted"] is False


# ---------- 空 apiKey / 固定值兼容 ----------
def test_empty_or_fixed_fallback_key_not_encrypted():
    # 空 apiKey：不迁移、不置标志
    cfg_empty = {"fallbackChain": [_fb(apiKey="")]}
    assert llm_helper._has_plaintext_fallback_keys(cfg_empty) is False
    changed = llm_helper._encrypt_fallback_keys_inplace(cfg_empty)
    assert changed is False
    assert cfg_empty["fallbackChain"][0].get("apiKey") == ""
    assert cfg_empty["fallbackChain"][0].get("encrypted", False) is False

    # ollama 固定值 "ollama"：同样按明文统一加密（迁移后解密还原），兼容消费
    cfg_ollama = {"fallbackChain": [_fb(apiKey="ollama")]}
    assert llm_helper._has_plaintext_fallback_keys(cfg_ollama) is True


# ---------- 幂等 ----------
def test_fallback_migration_is_idempotent():
    config = {"fallbackChain": [_fb(apiKey="sk-fb-idempotent")]}
    llm_helper._encrypt_fallback_keys_inplace(config)
    first = config["fallbackChain"][0]["apiKey"]
    assert config["fallbackChain"][0]["encrypted"] is True

    changed_again = llm_helper._encrypt_fallback_keys_inplace(config)
    assert changed_again is False
    assert config["fallbackChain"][0]["apiKey"] == first


# ---------- roundtrip / 消费点无感 ----------
def test_fallback_roundtrip_and_consumer_noop():
    config = {"fallbackChain": [_fb(apiKey="sk-fb-cycle")]}

    # save：深拷贝加密写盘，内存保持明文,消费点拿明文
    with patch("app.core.llm_helper.safe_save_json") as mock_save, \
         patch("app.core.key_rotator.get_key_pool_manager"):
        llm_helper.save_model_config(config)
        saved = mock_save.call_args.args[1]
        assert saved["fallbackChain"][0]["apiKey"].startswith("gAAAAA")
        assert saved["fallbackChain"][0]["encrypted"] is True
        # 内存 config 未污染 → fb.get("apiKey") 拿明文
        assert config["fallbackChain"][0]["apiKey"] == "sk-fb-cycle"
        assert config["fallbackChain"][0].get("encrypted", False) is False

    # load：从加密磁盘视图解密回明文
    # 注意：必须同时 patch safe_save_json —— load_model_config 内部有迁移分支会
    # 调用 save_model_config 写回真实 model_config.json，否则会污染用户配置。
    before = _real_config_snapshot()
    with patch("app.core.llm_helper.safe_load_json", return_value=saved), \
         patch("app.core.llm_helper.safe_save_json"), \
         patch("app.core.key_rotator.get_key_pool_manager"):
        loaded = llm_helper.load_model_config()
        assert loaded["fallbackChain"][0]["apiKey"] == "sk-fb-cycle"
    assert _real_config_snapshot() == before, "load_model_config 不得写坏真实 model_config.json"


# ---------- load_model_config 全量迁移路径（apiKeys + fallback 双链）----------
def test_load_migrates_both_chains(monkeypatch):
    raw = {
        "models": [{"id": "m1", "apiKeys": [{"keyId": "k1", "key": "sk-model-plain", "enabled": True}]}],
        "fallbackChain": [_fb(apiKey="sk-fb-plain")],
        "defaultModelId": "m1",
    }
    with patch("app.core.llm_helper.safe_load_json", return_value=raw), \
         patch("app.core.llm_helper.safe_save_json"), \
         patch("app.core.key_rotator.get_key_pool_manager"):
        loaded = llm_helper.load_model_config()
        assert loaded["models"][0]["apiKeys"][0]["key"] == "sk-model-plain"
        assert loaded["fallbackChain"][0]["apiKey"] == "sk-fb-plain"
        assert loaded["models"][0]["apiKeys"][0].get("encrypted", False) is False
        assert loaded["fallbackChain"][0].get("encrypted", False) is False


# ---------- 空链 / 缺失 ----------
def test_missing_fallback_noop():
    assert llm_helper._has_plaintext_fallback_keys({}) is False
    assert llm_helper._encrypt_fallback_keys_inplace({}) is False
    assert llm_helper._decrypt_fallback_keys_inplace({}) is None