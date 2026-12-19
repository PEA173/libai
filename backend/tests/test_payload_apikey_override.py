"""payload apiKey 透传 DSH 主臂：覆盖优先级 / 无 key 回落 / 日志无明文 / 指纹。"""
import json
import logging

import pytest

from app.core import dsh_bridge


@pytest.fixture()
def cfg_file(tmp_path, monkeypatch):
    cfg = {
        "models": [
            {
                "id": "m1", "modelId": "agnes-3.0-flash", "provider": "agnes",
                "baseUrl": "https://api.agnes-ai.cn/v1", "enabled": True,
                "apiKeys": [{"key": "sk-config-old-key-0001", "enabled": True}],
            }
        ],
        "providers": [],
    }
    path = tmp_path / "model_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(dsh_bridge, "_model_config_path", lambda: path)
    monkeypatch.setattr(dsh_bridge, "_profile_route_declarations", lambda name: ([], ""))
    monkeypatch.setattr(dsh_bridge, "_profile_default_model", lambda name: ("", "", ""))
    return path


CAND = {"provider": "agnes", "modelId": "agnes-3.0-flash", "baseUrl": "https://api.agnes-ai.cn/v1"}


def test_override_wins_over_config(cfg_file, caplog):
    env = {}
    with caplog.at_level(logging.INFO):
        ok, why = dsh_bridge._inject_provider_key(
            env, profile="lzh-brain", candidate=CAND, override_key="sk-payload-new-key-9999"
        )
    assert ok
    assert env[dsh_bridge._key_env_for("agnes")] == "sk-payload-new-key-9999"
    assert "sk-payload-new-key-9999" not in why
    assert "sk-payload-new-key-9999" not in caplog.text
    assert "payload 临时覆盖" in why


def test_no_override_falls_back_to_config(cfg_file):
    env = {}
    ok, _why = dsh_bridge._inject_provider_key(env, profile="lzh-brain", candidate=CAND)
    assert ok
    assert env[dsh_bridge._key_env_for("agnes")] == "sk-config-old-key-0001"


def test_fingerprint_changes_with_config_key(cfg_file):
    fp1 = dsh_bridge._config_key_fingerprint("agnes")
    assert fp1 and "sk-config" not in fp1
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg["models"][0]["apiKeys"][0]["key"] = "sk-config-rotated-key-0002"
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
    fp2 = dsh_bridge._config_key_fingerprint("agnes")
    assert fp2 and fp2 != fp1
    assert dsh_bridge._config_key_fingerprint("ollama") == ""
    assert dsh_bridge._config_key_fingerprint("nonexistent") == ""
