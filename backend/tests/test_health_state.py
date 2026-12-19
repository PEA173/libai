"""健康诊断假报警修复（2026-12-19）：缓存/本地引擎单一真源判定四组合。

① 云端 + 无外部缓存 = 0 问题（进程内缓存正常、未启用本地模型信息级）
② 选中本地模型 + 引擎停 = 1 问题
③ 显式配置外部缓存却连不上 = 1 问题
④ 打包态与开发态同口径（①③在 LIZUI_PACKAGED=1 下结论不变）
"""
import asyncio
from unittest.mock import AsyncMock, patch

from app.services import health_diagnostics_v2 as hv2
from app.services import health_state as hs

CLOUD_CFG = {
    "activeModelId": "agnes-1",
    "defaultModelId": "agnes-1",
    "models": [{"id": "agnes-1", "name": "agnes-3.0-flash", "provider": "agnes", "enabled": True}],
}
LOCAL_SELECTED_CFG = {
    "activeModelId": "qwen-local",
    "defaultModelId": "qwen-local",
    "models": [
        {"id": "agnes-1", "provider": "agnes", "enabled": True},
        {"id": "qwen-local", "provider": "ollama", "enabled": True},
    ],
}


def _run_checks(cache_state, engine_state):
    with patch("app.services.health_state.get_cache_state", new=AsyncMock(return_value=cache_state)), \
            patch("app.services.health_state.get_local_engine_state", new=AsyncMock(return_value=engine_state)):
        cache = asyncio.run(hv2._check_cache_service())
        engine = asyncio.run(hv2._check_local_engine())
    return cache, engine


def _cloud_engine_state():
    return hs.assess_local_engine(
        responding=False, binary_installed=True,
        intent=hs.local_engine_intent(CLOUD_CFG, downloaded_count=0),
    )


def test_cloud_user_no_external_cache_zero_problems():
    cache_state = hs.assess_cache(ping_ok=False, port_open=False, explicit_external=False, in_process_ok=True)
    (c_status, c_summary, c_issues), (e_status, e_summary, e_issues) = _run_checks(cache_state, _cloud_engine_state())
    assert c_status == "ok" and c_issues == []
    assert "进程内缓存" in c_summary
    assert e_status == "ok" and e_issues == []
    assert e_summary == "未安装本地模型（云端正常）"  # 0 模型如实报未安装，不报就绪
    assert len(c_issues) + len(e_issues) == 0


def test_selected_local_model_engine_stopped_one_problem():
    cache_state = hs.assess_cache(ping_ok=False, port_open=False, explicit_external=False, in_process_ok=True)
    engine_state = hs.assess_local_engine(
        responding=False, binary_installed=True,
        intent=hs.local_engine_intent(LOCAL_SELECTED_CFG, downloaded_count=0),
    )
    (_, _, c_issues), (e_status, _, e_issues) = _run_checks(cache_state, engine_state)
    assert e_status == "warning"
    assert len(c_issues) + len(e_issues) == 1
    assert e_issues[0]["id"] == "ollama_down"
    assert e_issues[0]["fixable"] is True and e_issues[0]["fix_action"] == "start_ollama"


def test_explicit_external_cache_unreachable_one_problem():
    cache_state = hs.assess_cache(ping_ok=False, port_open=False, explicit_external=True, in_process_ok=True)
    (c_status, _, c_issues), (_, _, e_issues) = _run_checks(cache_state, _cloud_engine_state())
    assert c_status == "warning"
    assert len(c_issues) + len(e_issues) == 1
    assert c_issues[0]["id"] == "redis_down"
    assert c_issues[0]["fix_action"] == "start_redis"

    conflict = hs.assess_cache(ping_ok=False, port_open=True, explicit_external=True, in_process_ok=True)
    (c2_status, _, c2_issues), _ = _run_checks(conflict, _cloud_engine_state())
    assert c2_status == "warning"
    assert [i["id"] for i in c2_issues] == ["cache_port_conflict"]


def test_packaged_same_as_dev(monkeypatch):
    """打包态不再有特权口径：云端+无外部缓存仍 0 问题，显式配置连不上仍 1 问题。"""
    monkeypatch.setenv("LIZUI_PACKAGED", "1")
    cache_state = hs.assess_cache(ping_ok=False, port_open=False, explicit_external=False, in_process_ok=True)
    (_, _, c_issues), (_, _, e_issues) = _run_checks(cache_state, _cloud_engine_state())
    assert len(c_issues) + len(e_issues) == 0

    explicit = hs.assess_cache(ping_ok=False, port_open=False, explicit_external=True, in_process_ok=True)
    (_, _, c2_issues), _ = _run_checks(explicit, _cloud_engine_state())
    assert len(c2_issues) == 1


def test_engine_states_distinguish_running_installed_not_installed():
    cloud = hs.local_engine_intent(CLOUD_CFG, 0)
    running = hs.assess_local_engine(responding=True, binary_installed=True, intent=cloud)
    assert running["state"] == "running" and running["label"] == "本地模型引擎运行中"
    assert running["is_problem"] is False
    # 引擎空转 + 0 模型：模型真状态只报未安装，中性不绿
    assert running["model_state"] == "no_model"
    assert running["model_label"] == "未安装本地模型"
    assert running["model_tone"] == "neutral"

    installed = hs.assess_local_engine(responding=False, binary_installed=True, intent=cloud)
    assert installed["state"] == "installed_not_running"
    assert "已安装未启动" in installed["label"] and "云端正常" in installed["label"]
    assert installed["is_problem"] is False

    missing = hs.assess_local_engine(responding=False, binary_installed=False, intent=cloud)
    assert missing["state"] == "not_installed"
    assert "未安装" in missing["label"]
    assert missing["is_problem"] is False


def test_local_intent_enabled_downloaded_feature_mapping():
    enabled_only = {
        "activeModelId": "agnes-1",
        "models": [
            {"id": "agnes-1", "provider": "agnes", "enabled": True},
            {"id": "qwen-local", "provider": "ollama", "enabled": True},
        ],
    }
    assert hs.local_engine_intent(enabled_only, 0)["wanted"] is True

    disabled_local = {
        "activeModelId": "agnes-1",
        "models": [
            {"id": "agnes-1", "provider": "agnes", "enabled": True},
            {"id": "qwen-local", "provider": "ollama", "enabled": False},
        ],
    }
    assert hs.local_engine_intent(disabled_local, 0)["wanted"] is False
    assert hs.local_engine_intent(disabled_local, 2)["wanted"] is True  # 有已下载模型

    # 另一套本地引擎（local-engine）启用不算本引擎意图，不该触发未启动警告
    other_engine = {
        "activeModelId": "agnes-1",
        "models": [
            {"id": "agnes-1", "provider": "agnes", "enabled": True},
            {"id": "le-1", "provider": "local-engine", "providerId": "local-engine",
             "enabled": True, "baseUrl": "http://127.0.0.1:8090/v1"},
        ],
    }
    assert hs.local_engine_intent(other_engine, 0)["wanted"] is False

    feature = dict(CLOUD_CFG)
    feature["models"] = CLOUD_CFG["models"] + [{"id": "qwen-local", "provider": "local", "enabled": True}]
    feature["featureModelMapping"] = {"writing": "qwen-local"}
    intent = hs.local_engine_intent(feature, 0)
    assert intent["feature_local_count"] == 1 and intent["wanted"] is True


def test_explicit_external_cache_detection(tmp_path):
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    assert hs.explicit_external_cache_configured(env={}, env_file=empty_env) is False
    # 模板默认值不算显式配置
    assert hs.explicit_external_cache_configured(
        env={"REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379"}, env_file=empty_env) is False
    # 偏离默认值 / 给了 URL 才算
    assert hs.explicit_external_cache_configured(env={"REDIS_PORT": "6380"}, env_file=empty_env) is True
    assert hs.explicit_external_cache_configured(
        env={"REDIS_URL": "redis://127.0.0.1:6379/0"}, env_file=empty_env) is True
    env_file = tmp_path / "with.env"
    env_file.write_text("REDIS_HOST=192.168.1.10\n", encoding="utf-8")
    assert hs.explicit_external_cache_configured(env={}, env_file=env_file) is True


def test_count_downloaded_local_models(tmp_path):
    (tmp_path / "a.gguf").write_bytes(b"x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.GGUF").write_bytes(b"x")
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    (blobs / "sha256-abc").write_bytes(b"x")
    manifests = tmp_path / "manifests" / "registry" / "library" / "qwen"
    manifests.mkdir(parents=True)
    (manifests / "latest").write_bytes(b"x")
    assert hs.count_downloaded_local_models(tmp_path) == 3
    assert hs.count_downloaded_local_models(tmp_path / "nope") == 0


def test_in_process_cache_probe():
    assert hs.probe_in_process_cache() is True


def test_local_model_truth_five_states():
    """状态详情说谎修复：未安装/已安装未加载/加载中/运行中/引擎未启动五态分清。"""
    cloud = hs.local_engine_intent(CLOUD_CFG, 0)
    # 0 模型、引擎在空转 -> 未安装，中性
    s = hs.assess_local_engine(responding=True, binary_installed=True, intent=cloud,
                               installed_count=0, loaded_models=[])
    assert (s["model_state"], s["model_label"], s["model_tone"]) == ("no_model", "未安装本地模型", "neutral")
    assert s["summary"] == "未安装本地模型（云端正常）"
    # 已安装未加载 -> 中性，不绿
    s = hs.assess_local_engine(responding=True, binary_installed=True,
                               intent=hs.local_engine_intent(CLOUD_CFG, 2),
                               installed_count=2, loaded_models=[])
    assert s["model_state"] == "installed_not_loaded" and s["model_tone"] == "neutral"
    assert "已安装未加载" in s["model_label"] and s["summary"] == s["model_label"]
    # 加载中
    s = hs.assess_local_engine(responding=False, binary_installed=True,
                               intent=hs.local_engine_intent(LOCAL_SELECTED_CFG, 1),
                               installed_count=1, loading=True)
    assert s["model_state"] == "loading" and s["model_tone"] == "processing"
    assert s["is_problem"] is False  # 正在启动不算问题
    # 真驻留才运行中+绿
    s = hs.assess_local_engine(responding=True, binary_installed=True,
                               intent=hs.local_engine_intent(CLOUD_CFG, 1),
                               installed_count=1, loaded_models=["qwen3-8b"])
    assert s["model_state"] == "running" and s["model_tone"] == "success"
    assert s["model_label"] == "本地模型运行中：qwen3-8b" and s["summary"] == s["model_label"]
    # 已安装但引擎未启动（想用）-> 黄 + 诊断问题
    s = hs.assess_local_engine(responding=False, binary_installed=True,
                               intent=hs.local_engine_intent(CLOUD_CFG, 2),
                               installed_count=2, loaded_models=[])
    assert s["model_state"] == "engine_not_running" and s["model_tone"] == "warning"
    assert s["is_problem"] is True
    # 选了本地但 0 模型、引擎在跑 -> 未安装但黄（真缺模型）
    s = hs.assess_local_engine(responding=True, binary_installed=True,
                               intent=hs.local_engine_intent(LOCAL_SELECTED_CFG, 0),
                               installed_count=0, loaded_models=[])
    assert s["model_state"] == "no_model" and s["model_tone"] == "warning"
