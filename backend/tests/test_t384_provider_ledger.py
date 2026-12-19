# -*- coding: utf-8 -*-
"""T-384 · 提供商账本（把「提供商」升格为一等配置对象）的验收用例。

覆盖任务书 a–f + 写路径兼容：
  a. 迁移幂等：同一份旧配置连跑两次 ⇒ 快照逐字节相同
  b. 归并正确：3 条同 baseUrl 的模型 ⇒ 1 个 provider + 3 个模型，apiKeys 只有一份
  c. 路由不断：迁移后 resolve(providerId) 与迁移前的 model.baseUrl 逐个相等（参数化覆盖全部模型）
  d. 本地视觉模型仍在：provider=custom + 127.0.0.1:8090 ⇒ local-engine，vision_engine 仍认得它
  e. 回滚：.bak-<时间戳> + 一条命令还原
  f. 真机：GET /api/ai/models 与 /api/ai/model-config 的模型数 / 每 provider 模型数正确
  g. 写路径：旧前端把 baseUrl/apiKeys 写回模型行 ⇒ 落盘仍是账本形态，密钥只有一份
  h. 往返：migrate(expand_back(x)) == x（.bak 丢失时的重建路径也成立）
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import model_provider_store as store  # noqa: E402
from app.core import llm_helper  # noqa: E402

REAL_CONFIG = BACKEND_DIR / "config" / "model_config.json"


@pytest.fixture()
def client():
    """只挂 ai 路由的迷你 app（与 test_model_config_isolation_t116 同一套路）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import ai as ai_module

    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")
    return TestClient(mini)


# --------------------------------------------------------------- 夹具
def _flat_model(mid: str, provider: str, base_url: str, keys=(), **extra) -> dict:
    model = {
        "id": mid,
        "name": mid,
        "modelId": mid,
        "provider": provider,
        "baseUrl": base_url,
        "maxTokens": 8192,
        "temperature": 0.7,
        "topP": 0.9,
        "frequencyPenalty": 0,
        "presencePenalty": 0,
        "isDefault": False,
        "enabled": True,
        "capabilities": ["chat"],
    }
    if keys:
        model["apiKeys"] = [dict(k) for k in keys]
    model.update(extra)
    return model


def _flat_config() -> dict:
    """旧形态（迁移前）样例：nvidia ×3 同 Key / ollama-cloud ×2 / 本地视觉 1 条。"""
    nv_key = {"keyId": "nvidia-key-1", "key": "nvapi-test-nvidia", "label": "nvidia-api-key", "enabled": True}
    oc_key = {"keyId": "ollama-cloud-key-1", "key": "ollama-cloud-test", "label": "ollama-cloud-api-key", "enabled": True}
    return {
        "models": [
            _flat_model("m-nv-1", "nvidia", "https://integrate.api.nvidia.com/v1", [nv_key], isDefault=True),
            _flat_model("m-nv-2", "nvidia", "https://integrate.api.nvidia.com/v1", [nv_key]),
            _flat_model("m-nv-3", "nvidia", "https://integrate.api.nvidia.com/v1", [nv_key]),
            _flat_model("m-oc-1", "custom", "https://ollama.com/v1", [oc_key]),
            _flat_model("m-oc-2", "custom", "https://ollama.com/v1", [oc_key]),
            _flat_model(
                "m-vision", "custom", "http://127.0.0.1:8090/v1",
                [{"keyId": "local-1", "key": "", "label": "本地 llama-server", "enabled": True}],
                modelId="qwen2.5-vl-3b-instruct", capabilities=["chat", "vision"],
            ),
            _flat_model("m-agnes", "agnes", "https://api.agnes-ai.cn/v1",
                        [{"keyId": "agnes-1", "key": "agnes-test-key", "label": "???", "enabled": True}]),
        ],
        "defaultModelId": "m-nv-1",
        "activeModelId": "m-nv-1",
        "fallbackChain": [{"id": "m-nv-1", "provider": "nvidia", "apiKey": "gAAAAA-fb"}],
    }


def _snapshot(config: dict) -> str:
    return json.dumps(config, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------- a. 幂等
def test_a_migration_is_idempotent():
    """同一份旧配置连跑两次 ⇒ 输出完全相同（快照比对）。"""
    config = _flat_config()
    first = store.migrate_config(copy.deepcopy(config))
    assert first["changed"] is True

    once = copy.deepcopy(config)
    store.migrate_config(once)
    snapshot_once = _snapshot(once)

    twice = copy.deepcopy(config)
    store.migrate_config(twice)
    second = store.migrate_config(twice)
    snapshot_twice = _snapshot(twice)

    assert second["changed"] is False, second
    assert second["keys_moved"] == 0
    assert snapshot_twice == snapshot_once

    third = store.migrate_config(copy.deepcopy(twice))
    assert third["changed"] is False
    assert _snapshot(twice) == snapshot_twice


def test_a2_disk_roundtrip_via_load_is_stable(tmp_path, monkeypatch):
    """经 load/save 真实落盘后再读：第二次加载不再改写文件（幂等到字节）。"""
    from app.core import llm_helper

    target = tmp_path / "cfg.json"
    target.write_text(json.dumps(_flat_config(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)

    llm_helper.load_model_config()
    first_bytes = target.read_bytes()
    stat_1 = target.stat().st_mtime_ns
    llm_helper.load_model_config()
    assert target.read_bytes() == first_bytes
    assert target.stat().st_mtime_ns == stat_1, "第二次加载又写了一次盘（迁移不幂等）"


# ---------------------------------------------------------------- b. 归并
def test_b_same_base_url_merges_into_one_provider():
    """3 条同 baseUrl 的模型 ⇒ 1 个 provider + 3 个模型，apiKeys 只有一份。"""
    config = _flat_config()
    store.migrate_config(config)

    providers = {p["id"]: p for p in store.provider_list(config)}
    assert "nvidia" in providers
    assert providers["nvidia"]["baseUrl"] == "https://integrate.api.nvidia.com/v1"
    assert len(providers["nvidia"]["apiKeys"]) == 1, providers["nvidia"]["apiKeys"]

    nv_models = [m for m in config["models"] if m.get("providerId") == "nvidia"]
    assert len(nv_models) == 3
    for model in nv_models:
        assert "apiKeys" not in model, "模型行还留着密钥（没治到病）"
        # 地址/路由作为兼容镜像留在模型行上（dsh_bridge 直接读原始文件），真源在账本
        assert model["baseUrl"] == providers["nvidia"]["baseUrl"]
        assert model["provider"] == "nvidia"
    assert providers["ollama-cloud"]["id"] == "ollama-cloud"
    assert len(providers["ollama-cloud"]["apiKeys"]) == 1
    assert sum(1 for m in config["models"] if m.get("providerId") == "ollama-cloud") == 2
    # 乱码 label 归零
    assert providers["agnes"]["apiKeys"][0]["label"] != "???"


def test_b2_merge_is_by_provider_not_by_model():
    """不同 provider 但同一 baseUrl 也会归并成一条（按 baseUrl 反推 id）。"""
    config = {
        "models": [
            _flat_model("x1", "custom", "https://api.example-llm.com/v1",
                        [{"keyId": "k1", "key": "gAAAAA-1", "label": "k", "enabled": True}]),
            _flat_model("x2", "custom", "https://api.example-llm.com/v1",
                        [{"keyId": "k1", "key": "gAAAAA-1", "label": "k", "enabled": True}]),
            _flat_model("x3", "custom", "https://api.example-llm.com/v1"),
        ]
    }
    store.migrate_config(config)
    providers = store.provider_list(config)
    assert len(providers) == 1, providers
    assert providers[0]["id"] == "example-llm"
    assert len(providers[0]["apiKeys"]) == 1
    assert len(config["models"]) == 3


# ---------------------------------------------------------------- c. 路由等价
def _real_models() -> list:
    if not REAL_CONFIG.is_file():
        return []
    data = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    models = [m for m in (data.get("models") or []) if isinstance(m, dict)]
    return [
        (m.get("id"), m.get("providerId"), m.get("provider"), m.get("baseUrl"))
        for m in models
    ]


@pytest.mark.parametrize("model_id,provider_id,pre_provider,pre_base_url", _real_models())
def test_c_route_equivalence_per_model(model_id, provider_id, pre_provider, pre_base_url):
    """迁移后 resolve(providerId).baseUrl == 迁移前 model.baseUrl（逐个模型相等）。

    「迁移前」的对照值取自 expand_back()——它按定义就是迁移前的扁平形态
    （provider/baseUrl/apiKeys 全在模型行上）。
    """
    committed = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    flat = {m["id"]: m for m in store.expand_back(committed)["models"]}
    pre = flat[model_id]

    data = json.loads(json.dumps(committed))
    store.migrate_config(data)          # 幂等，不会改已有账本
    store.hydrate_models(data)
    row = {m["id"]: m for m in data["models"]}[model_id]
    route = store.resolve_route(provider_id, data)

    assert route, provider_id
    assert route["baseUrl"] == (pre.get("baseUrl") or "").rstrip("/"), model_id
    assert route["protocol"] in store.PROTOCOLS
    # 路由字符串（llm_helper 的分支依据）与地址逐个保持
    assert row["provider"] == pre.get("provider"), model_id
    assert (row["baseUrl"] or "").rstrip("/") == (pre.get("baseUrl") or "").rstrip("/")
    # 迁移前后同一把 Key（keyId 集合逐个相等）
    assert [k.get("keyId") for k in (row.get("apiKeys") or [])] == [
        k.get("keyId") for k in (pre.get("apiKeys") or [])
    ]


def test_c2_legacy_route_string_still_resolves():
    """旧 route 字符串（如 custom / google）经 resolve_route 也能反查到账本条目。"""
    data = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    store.migrate_config(data)
    route = store.resolve_route("custom", data)
    assert route, "旧路由字符串 custom 没解析到账本条目"
    assert route["baseUrl"].startswith("http")
    google = store.resolve_route("google", data)
    assert google["protocol"] == "gemini"


# ---------------------------------------------------------------- d. 本地视觉
def test_d_local_vision_model_becomes_local_engine_provider():
    """provider=custom + 127.0.0.1:8090 ⇒ local-engine provider，vision_engine 仍认得它。"""
    from app.services import vision_engine as ve
    from app.core import llm_helper

    config = _flat_config()
    store.migrate_config(config)
    providers = {p["id"]: p for p in store.provider_list(config)}
    assert providers["local-engine"]["baseUrl"] == "http://127.0.0.1:8090/v1"
    assert providers["local-engine"]["protocol"] == store.DEFAULT_PROTOCOL
    model = [m for m in config["models"] if m["id"] == "m-vision"][0]
    assert model["providerId"] == "local-engine"
    # T-426：路由串不再是云端占位值 custom —— 它归账本 id；llm_helper 的
    # OPENAI_COMPATIBLE_PROVIDERS 认得 local-engine（否则真调用会被判「不支持的 provider」）
    assert model["provider"] == "local-engine"
    assert "local-engine" in llm_helper.OPENAI_COMPATIBLE_PROVIDERS

    store.hydrate_models(config)
    hydrated = [m for m in config["models"] if m["id"] == "m-vision"][0]
    assert llm_helper.__name__  # llm_helper 仍可导入
    assert ve.is_vision_model_entry(hydrated) is True
    out = ve.normalize_entry(hydrated)
    assert out["local_engine"] is True
    assert out["context_window"] == ve.CONTEXT_WINDOW
    assert "vision" in out["capabilities"]
    # 读视图投影出的路由同样是账本 id（T-426），回环免 Key 那条分支照旧生效
    assert hydrated["provider"] == "local-engine"
    assert hydrated["localEndpoint"] is True


def test_d2_local_engine_route_keeps_8090():
    config = _flat_config()
    store.migrate_config(config)
    route = store.resolve_route("local-engine", config)
    assert route["baseUrl"] == "http://127.0.0.1:8090/v1"
    assert store.canonical_provider_id("custom", "http://localhost:8090/v1") == "local-engine"


# ---------------------------------------------------------------- e. 回滚
def test_e_backup_and_one_command_rollback(tmp_path, monkeypatch):
    """迁移前留 .bak-<时间戳>，一条命令（脚本 --rollback）还原成逐字节相同。"""
    from scripts import migrate_model_providers as script

    target = tmp_path / "model_config.json"
    original = json.dumps(_flat_config(), ensure_ascii=False, indent=2)
    target.write_text(original, encoding="utf-8")

    rc = script.main(["--config", str(target)])
    assert rc == 0
    migrated = json.loads(target.read_text(encoding="utf-8"))
    assert migrated.get("providers"), "没有写出 providers 段"
    backups = sorted(target.parent.glob(target.name + ".bak-*"))
    assert backups, "迁移前没有留备份"

    rc = script.main(["--config", str(target), "--rollback"])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == original


# ---------------------------------------------------------------- h. 往返
def test_h_expand_back_roundtrip():
    """migrate(expand_back(x)) == x（.bak 丢失也能靠逆展开重建旧形态）。"""
    committed = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    flat = store.expand_back(committed)
    assert "providers" not in flat
    for model in flat["models"]:
        assert model.get("provider")
        assert "providerId" not in model
    again = copy.deepcopy(flat)
    store.migrate_config(again)
    assert _snapshot(again) == _snapshot(committed)


# ------------------------------------------- j/k/l. 账本 ↔ dsh_bridge 兼容层钉子
def _write_ledger_config(tmp_path, monkeypatch) -> dict:
    """把账本形态配置写到 tmp，并让 dsh_bridge / llm_helper 都读它。"""
    from app.core import llm_helper

    cfg = _flat_config()
    store.migrate_config(cfg)
    target = tmp_path / "ledger.json"
    target.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)
    return cfg


def test_j_ledger_keys_reach_dsh_bridge_single_provider(tmp_path, monkeypatch):
    """账本形态下 dsh_bridge 仍拿到正确密钥（单 provider）。"""
    from app.core import dsh_bridge

    _write_ledger_config(tmp_path, monkeypatch)
    # .env 层不许抢答：这条钉子只验证「密钥来自账本」
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "")

    cfg = dsh_bridge._read_model_config()
    nv = [m for m in cfg["models"] if m["providerId"] == "nvidia"]
    assert nv and all(m.get("apiKeys") for m in nv)
    assert nv[0]["apiKeys"][0]["key"] == "nvapi-test-nvidia"

    env = {}
    ok, why = dsh_bridge._inject_provider_key(
        env, candidate={"provider": "nvidia", "modelId": "m-nv-1",
                        "baseUrl": "https://integrate.api.nvidia.com/v1"},
    )
    assert ok is True, why
    assert dsh_bridge.KEY_ENV_NAME in env or "NVIDIA_API_KEY" in env, (env, why)


def test_j2_ledger_keys_reach_every_model_of_one_provider(tmp_path, monkeypatch):
    """一个 provider 下多个模型：账本里那**一份**密钥对每条模型都可用。"""
    from app.core import dsh_bridge

    _write_ledger_config(tmp_path, monkeypatch)
    monkeypatch.setattr(dsh_bridge, "_deployment_key", lambda name: "")

    cfg = dsh_bridge._read_model_config()
    nv_models = [m for m in cfg["models"] if m["providerId"] == "nvidia"]
    assert len(nv_models) == 3
    for model in nv_models:
        plain, why = dsh_bridge._read_model_key(model)
        assert plain == "nvapi-test-nvidia", (model["id"], why)
    # 账本里只有一份
    nv_provider = [p for p in cfg["providers"] if p["id"] == "nvidia"][0]
    assert len(nv_provider["apiKeys"]) == 1


def test_j3_projection_is_the_pin(tmp_path, monkeypatch):
    """反证：把兼容层关掉 ⇒ 模型行拿不到密钥（说明这两条钉子真的钉住了它）。"""
    from app.core import dsh_bridge

    _write_ledger_config(tmp_path, monkeypatch)
    monkeypatch.setattr(dsh_bridge, "_project_provider_keys", lambda cfg: None)
    cfg = dsh_bridge._read_model_config()
    assert all("apiKeys" not in m for m in cfg["models"])
    plain, why = dsh_bridge._read_model_key(cfg["models"][0])
    assert plain == "" and "apiKeys" in why


def test_k_mirror_is_regenerated_from_ledger(client):
    """镜像不是第二真源：改 provider 的 baseUrl ⇒ 该 provider 下所有模型行同步。"""
    body = client.get("/api/ai/model-config").json()["data"]
    new_url = "https://integrate.api.nvidia.com/v2"
    put = client.put("/api/ai/model-config/providers",
                     json={"providers": [{"id": "nvidia", "baseUrl": new_url}]})
    assert put.status_code == 200, put.text

    after = client.get("/api/ai/model-config").json()["data"]
    rows = [m for m in after["models"] if m["providerId"] == "nvidia"]
    # 用户真实配置里 nvidia 的模型数不固定；这里只要求「至少有一条」被同步，
    # 不再假设一定是 3 条（旧断言把用户数据当夹具，配置变化就假红）。
    assert len(rows) >= 1
    assert all(m["baseUrl"] == new_url for m in rows), [m["baseUrl"] for m in rows]

    from app.core import llm_helper

    on_disk = json.loads(Path(llm_helper.model_config_file()).read_text(encoding="utf-8"))
    assert [p for p in on_disk["providers"] if p["id"] == "nvidia"][0]["baseUrl"] == new_url
    for model in on_disk["models"]:
        if model["providerId"] == "nvidia":
            assert model["baseUrl"] == new_url

    # 旧客户端在模型行上写了一个不同的地址 ⇒ 落盘仍以账本为准（单真源）
    stale = [dict(m) for m in after["models"]]
    for model in stale:
        if model["providerId"] == "nvidia":
            model["baseUrl"] = "http://stale.example/v1"
    assert client.put("/api/ai/model-config", json={"models": stale}).status_code == 200
    on_disk = json.loads(Path(llm_helper.model_config_file()).read_text(encoding="utf-8"))
    provider = [p for p in on_disk["providers"] if p["id"] == "nvidia"][0]
    assert provider["baseUrl"] == new_url, "模型行把 provider 地址改回去了（双真源）"
    for model in on_disk["models"]:
        if model["providerId"] == "nvidia":
            assert model["baseUrl"] == new_url


def test_l_disk_has_no_model_level_keys():
    """磁盘上模型行里不许再出现任何密钥字段：apiKeys 出现次数 == provider 数。"""
    text = REAL_CONFIG.read_text(encoding="utf-8")
    data = json.loads(text)
    assert text.count('"apiKeys"') == len(data["providers"])
    for model in data["models"]:
        assert "apiKeys" not in model
        assert not [k for k in model if "key" in k.lower()], model


# ---------------------------------------------------------------- f. 真机接口
def test_f_api_models_and_provider_counts(client):
    """GET /api/ai/models 仍返回全部模型，且每个 provider 的模型数正确。"""
    expected = json.loads(REAL_CONFIG.read_text(encoding="utf-8"))
    expected_models = [m for m in expected["models"] if isinstance(m, dict)]
    expected_counts = {}
    for model in expected_models:
        expected_counts[model["providerId"]] = expected_counts.get(model["providerId"], 0) + 1

    body = client.get("/api/ai/models").json()
    assert body["code"] == 0
    data = body["data"]
    assert data["total"] == len(expected_models) == len(data["configuredModels"])
    got = {p["id"]: p["modelCount"] for p in data["providers"] if p.get("modelCount")}
    assert got == expected_counts, (got, expected_counts)
    for provider in data["providers"]:
        assert provider["protocol"] in store.PROTOCOLS
        assert {"modelCount", "keyCount", "baseUrl"} <= set(provider)


def test_f2_model_config_endpoint_has_providers_and_no_plaintext_keys(client):
    """GET /api/ai/model-config：带 providers 视图（模型数/密钥数），且绝不回传明文密钥。"""
    body = client.get("/api/ai/model-config").json()["data"]
    providers = body["providers"]
    assert providers, "GET /model-config 没有 providers 段"
    for provider in providers:
        assert {"id", "name", "baseUrl", "protocol", "modelCount", "keyCount"} <= set(provider)
        for key in provider["apiKeys"]:
            assert "maskedKey" in key and "key" not in key
    payload = json.dumps(body, ensure_ascii=False)
    assert "gAAAAA" not in payload, "响应里出现了密钥密文"
    for model in body["models"]:
        assert "apiKey" not in model
        for key in model.get("apiKeys") or []:
            assert "key" not in key


def test_h2_provider_key_edit_applies_to_every_model(client):
    """密钥只在 provider 层编辑：改一次，该 provider 下所有模型同时生效。"""
    body = client.get("/api/ai/model-config").json()["data"]
    nv = [p for p in body["providers"] if p["id"] == "nvidia"][0]
    assert nv["keyCount"] >= 1

    put = client.put(
        "/api/ai/model-config/providers",
        json={"providers": [{"id": "nvidia", "apiKeys": [
            {"keyId": nv["apiKeys"][0]["keyId"], "replace": True, "key": "nvapi-rotated-456",
             "label": "轮换后的密钥"},
        ]}]},
    )
    assert put.status_code == 200, put.text

    after = client.get("/api/ai/model-config").json()["data"]
    rows = [m for m in after["models"] if m["providerId"] == "nvidia"]
    # 同上：用户真实配置不保证每家有多条模型；有一条能证明「改一次全商生效」即可。
    assert len(rows) >= 1
    for model in rows:
        assert [k["keyId"] for k in model["apiKeys"]] == [nv["apiKeys"][0]["keyId"]]
    provider = [p for p in after["providers"] if p["id"] == "nvidia"][0]
    assert provider["keyCount"] == len(nv["apiKeys"])


# ---------------------------------------------------------------- g. 写路径兼容
def test_g_legacy_client_write_keeps_ledger_shape(client):
    """旧前端把 baseUrl/apiKeys 写在模型行上提交 ⇒ 落盘仍是账本形态，密钥只有一份。"""
    body = client.get("/api/ai/model-config").json()["data"]
    models = body["models"]
    target = [m for m in models if m["providerId"] == "nvidia"]
    assert target
    # 模拟旧弹窗：模型行带 baseUrl + 明文密钥
    for model in target:
        model["baseUrl"] = "https://integrate.api.nvidia.com/v1"
        model["apiKeys"] = [{"keyId": "nvidia-key-1", "key": "nvapi-test-123", "label": "nvidia-api-key",
                             "enabled": True}]

    put = client.put("/api/ai/model-config", json={"models": models})
    assert put.status_code == 200, put.text

    from app.core import llm_helper

    on_disk = json.loads(Path(llm_helper.model_config_file()).read_text(encoding="utf-8"))
    provider = {p["id"]: p for p in on_disk["providers"]}["nvidia"]
    assert len(provider["apiKeys"]) == 1, provider["apiKeys"]
    for model in on_disk["models"]:
        assert "apiKeys" not in model
        if model.get("providerId") == "nvidia":
            assert model["baseUrl"] == provider["baseUrl"]


# ------------------------------------------- P0 回归：密钥去重 / 同名模型解析
def test_sync_keys_dedupes_identical_values():
    """同一明文密钥被多次提交（keyId=new）时，账本只保留一条。"""
    pool = [{"keyId": "k1", "key": "sk-same", "label": "主密钥", "enabled": True}]
    merged = store.sync_keys(
        pool,
        [
            {"keyId": "k1", "key": "sk-same", "enabled": True},
            {"keyId": "new", "key": "sk-same", "label": "重复提交", "enabled": True},
        ],
        "测试商",
    )
    assert len(merged) == 1, merged
    assert merged[0]["keyId"] == "k1"


def test_duplicate_model_id_resolves_by_provider(tmp_path, monkeypatch):
    """同名模型跨商时，点名 provider 必须解析到该商，而不是列表里第一个。"""
    from app.core import llm_helper

    cfg = {
        "models": [
            {"id": "ly-gemini", "name": "ly", "providerId": "ly", "provider": "custom",
             "baseUrl": "https://ly.example/v1", "modelId": "gemini-3.8-flash", "enabled": True},
            {"id": "google-gemini", "name": "google", "providerId": "google", "provider": "google",
             "baseUrl": "https://generativelanguage.googleapis.com/v1beta",
             "modelId": "gemini-3.8-flash", "enabled": True},
        ],
        "providers": [
            {"id": "ly", "name": "ly", "baseUrl": "https://ly.example/v1", "protocol": "openai",
             "apiKeys": [{"keyId": "ly-k", "key": "sk-ly", "enabled": True}], "enabled": True},
            {"id": "google", "name": "Google", "baseUrl": "https://generativelanguage.googleapis.com/v1beta",
             "protocol": "gemini", "apiKeys": [{"keyId": "g-k", "key": "sk-g", "enabled": True}], "enabled": True},
        ],
        "defaultModelId": "ly-gemini",
        "activeModelId": "ly-gemini",
    }
    target = tmp_path / "duplicate-model-id.json"
    target.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)

    prov, _, _, base, _ = llm_helper.validate_and_resolve_model(
        model_id="gemini-3.8-flash", provider="google"
    )
    assert prov == "google"
    assert "generativelanguage" in base

    # 配置 id 是全局唯一键：即使调用方传了别的 provider，也按配置 id 命中真实商
    prov2, _, _, _, _ = llm_helper.validate_and_resolve_model(
        model_id="google-gemini", provider="custom"
    )
    assert prov2 == "google"


# ------------------------------------------- P1 回归：密钥来源 / custom 作用域 / fallback 缓存
def _write_config(tmp_path, cfg: dict) -> Path:
    target = tmp_path / "p1-model-config.json"
    target.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return target


def test_credentials_prefer_config_over_env(tmp_path, monkeypatch):
    """P1：配置账本里的 key 必须压过 .env（旧实现 env 优先，UI 改 key 不生效）。"""
    cfg = {
        "models": [{
            "id": "m-agnes", "name": "agnes", "providerId": "agnes", "provider": "agnes",
            "baseUrl": "https://api.agnes-ai.cn/v1", "modelId": "agnes-2.5-flash", "enabled": True,
        }],
        "providers": [{
            "id": "agnes", "name": "Agnes", "baseUrl": "https://api.agnes-ai.cn/v1",
            "protocol": "openai",
            "apiKeys": [{"keyId": "k-config", "key": "sk-config-wins", "enabled": True}],
            "enabled": True,
        }],
        "defaultModelId": "m-agnes",
        "activeModelId": "m-agnes",
    }
    target = _write_config(tmp_path, cfg)
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)
    monkeypatch.setenv("AGNES_API_KEY", "sk-env-should-lose")

    key, base, model = llm_helper.get_model_credentials("agnes", "agnes-2.5-flash")
    assert key == "sk-config-wins", (key, base, model)
    assert "api.agnes-ai.cn" in base


def test_credentials_scope_custom_keys_by_base_url(tmp_path, monkeypatch):
    """P1：两个 custom 端点不能共用第一家的密钥。"""
    cfg = {
        "models": [
            {"id": "m-ly", "name": "ly", "providerId": "ly", "provider": "custom",
             "baseUrl": "https://ly.example/v1", "modelId": "ly-model", "enabled": True},
            {"id": "m-bx", "name": "bx", "providerId": "bx", "provider": "custom",
             "baseUrl": "https://bx.example/v1", "modelId": "bx-model", "enabled": True},
        ],
        "providers": [
            {"id": "ly", "name": "ly", "baseUrl": "https://ly.example/v1", "protocol": "openai",
             "apiKeys": [{"keyId": "k-ly", "key": "sk-ly", "enabled": True}], "enabled": True},
            {"id": "bx", "name": "bx", "baseUrl": "https://bx.example/v1", "protocol": "openai",
             "apiKeys": [{"keyId": "k-bx", "key": "sk-bx", "enabled": True}], "enabled": True},
        ],
        "defaultModelId": "m-ly",
        "activeModelId": "m-ly",
    }
    target = _write_config(tmp_path, cfg)
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)

    key, base, _ = llm_helper.get_model_credentials("custom", "bx-model")
    assert key == "sk-bx", (key, base)
    assert "bx.example" in base


def test_save_config_invalidates_fallback_cache(tmp_path, monkeypatch):
    """P1：保存配置后 fallbackChain/fallbackConfig 缓存必须失效。"""
    llm_helper._FALLBACK_CHAIN_CACHE = [{"id": "stale"}]
    llm_helper._FALLBACK_CONFIG_CACHE = {"enabled": False}
    config = {
        "models": [],
        "providers": [],
        "fallbackChain": [],
        "fallbackConfig": {"enabled": True},
    }
    target = _write_config(tmp_path, config)
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)
    llm_helper.save_model_config(config, allow_shrink=True)
    assert llm_helper._FALLBACK_CHAIN_CACHE is None
    assert llm_helper._FALLBACK_CONFIG_CACHE is None


def test_models_api_ids_are_unique(client):
    """P1：/api/ai/models 的 configuredModels[].id 必须全局唯一（同名模型不能撞 id）。"""
    data = client.get("/api/ai/models").json()["data"]
    ids = [m.get("id") for m in data.get("configuredModels") or []]
    assert ids, data
    assert len(ids) == len(set(ids)), ids


def test_provider_only_key_is_findable_and_revealable(client, tmp_path, monkeypatch):
    """P1：0 模型的提供商账本密钥也能按 keyId 找到 / 查看。"""
    cfg = {
        "models": [],
        "providers": [{
            "id": "only", "name": "Only", "baseUrl": "https://only.example/v1",
            "protocol": "openai",
            "apiKeys": [{"keyId": "only-k", "key": "sk-only", "enabled": True}],
            "enabled": True,
        }],
        "defaultModelId": "",
        "activeModelId": "",
    }
    target = _write_config(tmp_path, cfg)
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)

    from app.api import ai as ai_module
    assert ai_module._find_stored_key_by_id("only-k") == "sk-only"

    # 功能漏修复批2：reveal-key 只认设备密钥，无凭据先验 401，再带密钥查看
    from app.core.pipeline_config import settings as _auth_settings
    monkeypatch.setattr(_auth_settings, "AUTH_SECRET_KEY", "t384-device-secret")
    assert client.post(
        "/api/ai/model-config/reveal-key", json={"providerId": "only", "keyId": "only-k"}
    ).status_code == 401
    resp = client.post(
        "/api/ai/model-config/reveal-key",
        json={"providerId": "only", "keyId": "only-k"},
        headers={"Authorization": "Bearer t384-device-secret"},
    )
    body = resp.json()
    assert body.get("code") == 0, body
    assert body.get("data", {}).get("key") == "sk-only"
