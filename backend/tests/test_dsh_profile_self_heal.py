"""回归：能力闸门前置自愈 + 凭据检查先同步路由再注入密钥。

现场（2026-12-16）：
1. 项目目录从 G: 迁移到 D: 后，按档 profile 的 package.json 仍写着 G: 旧路径、
   插件链接与 cordis.yml 缺失；原流程是「能力闸门先判 → 通过后才 materialize」，
   于是闸门永远卡在「① 工具面白名单 未接通：profile 配置不存在」，自动落盘没机会跑。
2. profile 里受管路由段残留旧 provider（google，无可用 key），原 `_check_credentials_routes`
   先注入凭据再同步路由，注入先失败提前 return，路由同步永远轮不到，报「④ 凭据注入与路由生成
   未接通」而实际模型配置（agnes）完全可用。
"""

from __future__ import annotations

import json

import pytest

from app.core import dsh_bridge, dsh_profile
from app.core.dsh import capabilities as caps


def _write_model_config(tmp_path, monkeypatch) -> None:
    cfg = {
        "models": [
            {
                "id": "agnes-agnes-3.0-flash",
                "provider": "agnes",
                "modelId": "agnes-3.0-flash",
                "name": "agnes-3.0-flash",
                "baseUrl": "https://api.agnes-ai.cn/v1",
                "apiKeys": [{"key": "sk-test-plain-key", "enabled": True}],
                "enabled": True,
                "isDefault": True,
                "maxTokens": 8192,
            }
        ],
        "defaultModelId": "agnes-agnes-3.0-flash",
        "activeModelId": "agnes-agnes-3.0-flash",
    }
    path = tmp_path / "model_config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(path))


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    home = tmp_path / "dsh-home"
    home.mkdir()
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    _write_model_config(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.core.dsh_skill_catalog.sync_from_settings", lambda: (True, "测试桩：跳过技能目录")
    )
    monkeypatch.setattr(
        dsh_bridge,
        "_load_policy_for_tier",
        lambda tier: ({"access_mode": "full"}, True, "测试桩"),
    )
    return home


def test_空DSH_HOME下能力闸门自动落盘按档profile并四项全通(isolated):
    assert not (isolated / "profiles" / "lzh-brain-full" / "cordis.patch.yml").exists()

    caps_list = caps.assess_assistant_capabilities(tier="global", access_mode="full")

    bad = [c for c in caps_list if not c.ok]
    assert bad == [], [(c.key, c.evidence) for c in bad]
    profile_dir = isolated / "profiles" / "lzh-brain-full"
    assert (profile_dir / "cordis.patch.yml").is_file()
    assert (profile_dir / "package.json").is_file()
    pkg = json.loads((profile_dir / "package.json").read_text(encoding="utf-8"))
    dep = pkg["dependencies"]["@lzh/lzh-plugin"]
    assert dep.startswith("file:") and "__REPO__" not in dep
    assert "G:/" not in dep and "G:\\" not in dep


def test_受管路由残留旧provider时凭据检查先同步再注入不再假报未接通(isolated):
    ok_m, why_m = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=isolated)
    assert ok_m, why_m
    patch = isolated / "profiles" / "lzh-brain-full" / "cordis.patch.yml"
    text = patch.read_text(encoding="utf-8")
    stale = (
        f"{dsh_profile.MARK_BEGIN}\n"
        "- id: llm-pi-ai\n"
        "  config:\n"
        "    providers:\n"
        "      google:\n"
        "        apiKeyEnv: GEMINI_API_KEY\n"
        "        api: google-generative-ai\n"
        '        baseURL: "https://generativelanguage.googleapis.com/v1beta"\n'
        "        models:\n"
        "          - id: gemini-3.8-flash\n"
        "- id: agent-default-model\n"
        "  config:\n"
        "    provider: google\n"
        "    model: gemini-3.8-flash\n"
        f"{dsh_profile.MARK_END}\n"
    )
    if dsh_profile.MARK_BEGIN in text:
        begin = text.index(dsh_profile.MARK_BEGIN)
        end = text.index(dsh_profile.MARK_END) + len(dsh_profile.MARK_END) + 1
        merged = text[:begin] + stale + text[end:]
    else:
        merged = text + ("" if text.endswith("\n") else "\n") + stale
    patch.write_bytes(merged.encode("utf-8"))

    cap = caps._check_credentials_routes("lzh-brain-full", "global", access_mode="full")

    assert cap.ok, cap.evidence
    synced = patch.read_text(encoding="utf-8")
    assert "provider: agnes" in synced
    assert "gemini-3.8-flash" not in synced
