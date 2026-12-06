"""
测试模型配置中心：
1. 原子化删除提供商端点（DELETE /api/ai/model-config/providers/{id}）与 D3 放行
2. 清空密钥与单密钥更新不被旧密钥“复活”（_merge_api_keys 与 PUT /model-config）
3. 级联净化（defaultModelId 与 featureModelMapping 自动清理）
"""
import copy
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import llm_helper, paths, model_provider_store as store
from app.core.pipeline_config import settings as _auth_settings

# 删除类操作必须携带设备密钥（即使全局 AUTH_ENABLED=False）。
_DELETE_HEADERS = {"Authorization": f"Bearer {_auth_settings.AUTH_SECRET_KEY}"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """隔离的临时测试配置环境"""
    test_config_file = tmp_path / "model_config.json"
    initial_config = {
        "models": [
            {
                "id": "prov1-m1",
                "name": "Provider 1 Model 1",
                "provider": "prov1",
                "providerId": "prov1",
                "baseUrl": "https://api.prov1.com/v1",
                "apiKeys": [{"keyId": "k1", "key": "secret-k1", "label": "Key 1", "enabled": True}],
                "capabilities": ["chat"],
            },
            {
                "id": "prov1-m2",
                "name": "Provider 1 Model 2",
                "provider": "prov1",
                "providerId": "prov1",
                "baseUrl": "https://api.prov1.com/v1",
                "apiKeys": [{"keyId": "k1", "key": "secret-k1", "label": "Key 1", "enabled": True}],
                "capabilities": ["chat"],
            },
            {
                "id": "prov1-m3",
                "name": "Provider 1 Model 3",
                "provider": "prov1",
                "providerId": "prov1",
                "baseUrl": "https://api.prov1.com/v1",
                "apiKeys": [{"keyId": "k2", "key": "secret-k2", "label": "Key 2", "enabled": True}],
                "capabilities": ["chat"],
            },
            {
                "id": "prov2-m1",
                "name": "Provider 2 Model 1",
                "provider": "prov2",
                "providerId": "prov2",
                "baseUrl": "https://api.prov2.com/v1",
                "apiKeys": [{"keyId": "k3", "key": "secret-k3", "label": "Key 3", "enabled": True}],
                "capabilities": ["chat"],
            },
            {
                "id": "prov2-m2",
                "name": "Provider 2 Model 2",
                "provider": "prov2",
                "providerId": "prov2",
                "baseUrl": "https://api.prov2.com/v1",
                "apiKeys": [{"keyId": "k3", "key": "secret-k3", "label": "Key 3", "enabled": True}],
                "capabilities": ["chat"],
            },
        ],
        "providers": [
            {
                "id": "prov1",
                "name": "Provider One",
                "baseUrl": "https://api.prov1.com/v1",
                "protocol": "openai",
                "apiKeys": [{"keyId": "k1", "key": "secret-k1", "label": "Key 1", "enabled": True}],
                "enabled": True,
            },
            {
                "id": "prov2",
                "name": "Provider Two",
                "baseUrl": "https://api.prov2.com/v1",
                "protocol": "openai",
                "apiKeys": [{"keyId": "k3", "key": "secret-k3", "label": "Key 3", "enabled": True}],
                "enabled": True,
            },
            {
                "id": "orphan-prov",
                "name": "Orphan Provider",
                "baseUrl": "https://api.orphan.com/v1",
                "protocol": "openai",
                "apiKeys": [],
                "enabled": True,
            },
        ],
        "defaultModelId": "prov1-m1",
        "activeModelId": "prov1-m1",
        "featureModelMapping": {
            "chat": "prov1-m1",
            "outline": "prov2-m1",
        },
    }
    test_config_file.write_text(json.dumps(initial_config, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(paths, "model_config_path", lambda: test_config_file)
    monkeypatch.setattr(llm_helper, "model_config_file", lambda: test_config_file)

    app = FastAPI()
    app.include_router(ai_module.router, prefix="/api")
    # 与生产一致：删除请求先过设备密钥中间件，否则测试里的鉴权头从未被校验。
    from app.middleware.auth import AuthMiddleware

    app.add_middleware(AuthMiddleware, skip_paths=[])
    return TestClient(app)


def test_provider_delete_requires_device_token(client):
    resp = client.delete("/api/ai/model-config/providers/prov1")
    assert resp.status_code == 401


def test_atomic_delete_provider_success(client, tmp_path):
    """测试原子删除提供商：
    prov1 占 3 个模型（总计 5 个模型，删除后剩 2 个，缩水 60% > 50%），
    必须成功放行（allow_shrink=True），返回 200，且级联清洗默认模型和功能域映射。
    """
    resp = client.delete("/api/ai/model-config/providers/prov1", headers=_DELETE_HEADERS)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["code"] == 0
    assert data["data"]["deletedProviderId"] == "prov1"
    assert data["data"]["deletedModelCount"] == 3

    # 验证落盘数据
    saved_cfg = json.loads((tmp_path / "model_config.json").read_text(encoding="utf-8"))
    remaining_model_ids = [m["id"] for m in saved_cfg["models"]]
    assert remaining_model_ids == ["prov2-m1", "prov2-m2"]

    # 提供商列表不含 prov1
    remaining_prov_ids = [p["id"] for p in saved_cfg["providers"]]
    assert "prov1" not in remaining_prov_ids
    assert "prov2" in remaining_prov_ids

    # defaultModelId 原为 prov1-m1，应级联回退到存活的 prov2-m1
    assert saved_cfg.get("defaultModelId") == "prov2-m1"
    # featureModelMapping 中 chat 原指向 prov1-m1，应被清除或重定向
    assert saved_cfg.get("featureModelMapping", {}).get("chat") != "prov1-m1"
    assert saved_cfg.get("featureModelMapping", {}).get("outline") == "prov2-m1"


def test_atomic_delete_orphan_provider(client, tmp_path):
    """测试删除没有下属模型的孤立提供商"""
    resp = client.delete("/api/ai/model-config/providers/orphan-prov", headers=_DELETE_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["code"] == 0

    saved_cfg = json.loads((tmp_path / "model_config.json").read_text(encoding="utf-8"))
    remaining_prov_ids = [p["id"] for p in saved_cfg["providers"]]
    assert "orphan-prov" not in remaining_prov_ids
    assert len(saved_cfg["models"]) == 5  # 模型未受影响


def test_clear_api_key_single_model_not_resurrected(client, tmp_path):
    """测试单模型提交 apiKey='' 时，彻底清空密钥，不被旧 apiKeys 密钥池复活"""
    cfg_before = client.get("/api/ai/model-config").json()["data"]
    models = copy.deepcopy(cfg_before["models"])
    target = next(m for m in models if m["id"] == "prov2-m1")

    # 前端提交清空单密钥（与 ModelConfig.tsx 行 1758 真实口径对齐：非目标模型不携带 apiKeys）
    for m in models:
        if m["id"] != "prov2-m1":
            m.pop("apiKeys", None)
    target.pop("apiKeys", None)
    target["apiKey"] = ""

    put_resp = client.put("/api/ai/model-config", json={"models": models})
    assert put_resp.status_code == 200, put_resp.text

    saved_cfg = client.get("/api/ai/model-config").json()["data"]
    saved_m = next(m for m in saved_cfg["models"] if m["id"] == "prov2-m1")
    # apiKeys 必须为空，绝不能复活出 k3
    assert saved_m.get("apiKeys") == []

    # 磁盘上 provider 的 apiKeys 也已清空
    on_disk = json.loads((tmp_path / "model_config.json").read_text(encoding="utf-8"))
    prov2 = next(p for p in on_disk["providers"] if p["id"] == "prov2")
    assert prov2.get("apiKeys") == []


def test_clear_api_keys_array_not_resurrected(client, tmp_path):
    """测试提交 apiKeys=[] 时，彻底清空该模型密钥池"""
    cfg_before = client.get("/api/ai/model-config").json()["data"]
    models = copy.deepcopy(cfg_before["models"])
    for m in models:
        if m["id"] != "prov1-m3":
            m.pop("apiKeys", None)
    target = next(m for m in models if m["id"] == "prov1-m3")
    target["apiKeys"] = []

    put_resp = client.put("/api/ai/model-config", json={"models": models})
    assert put_resp.status_code == 200, put_resp.text

    saved_cfg = client.get("/api/ai/model-config").json()["data"]
    saved_m = next(m for m in saved_cfg["models"] if m["id"] == "prov1-m3")
    assert saved_m.get("apiKeys") == []


def test_remove_one_key_from_multi_keys(client, tmp_path):
    """测试从多密钥中删掉一个：剩下的保留，删掉的绝不被复活"""
    cfg_before = client.get("/api/ai/model-config").json()["data"]
    models = copy.deepcopy(cfg_before["models"])
    for m in models:
        if m["id"] != "prov1-m1":
            m.pop("apiKeys", None)
    target = next(m for m in models if m["id"] == "prov1-m1")
    # 构造原有两个密钥 k1 与 extra
    target["apiKeys"] = [
        {"keyId": "k1", "key": "secret-k1", "label": "Key 1", "enabled": True},
        {"keyId": "new", "key": "secret-extra", "label": "Key Extra", "enabled": True},
    ]
    # 先保存
    put1 = client.put("/api/ai/model-config", json={"models": models})
    assert put1.status_code == 200

    # 读取保存后的配置，获取自动生成的 extra keyId
    models_mod = client.get("/api/ai/model-config").json()["data"]["models"]
    for m in models_mod:
        if m["id"] != "prov1-m1":
            m.pop("apiKeys", None)
    target_mod = next(m for m in models_mod if m["id"] == "prov1-m1")
    print("DEBUG target_mod apiKeys:", target_mod["apiKeys"])
    extra_key = next(k for k in target_mod["apiKeys"] if k["keyId"] not in ("k1", "k2"))
    extra_id = extra_key["keyId"]

    # 用户在 UI 删除了 extra key，只提交剩下的 k1
    target_mod["apiKeys"] = [
        {"keyId": "k1", "label": "Key 1 (edited)", "enabled": True},
    ]

    put_resp = client.put("/api/ai/model-config", json={"models": models_mod})
    assert put_resp.status_code == 200
    print("DEBUG put_resp:", put_resp.json())

    saved_cfg = client.get("/api/ai/model-config").json()["data"]
    saved_m = next(m for m in saved_cfg["models"] if m["id"] == "prov1-m1")
    print("DEBUG saved_m apiKeys:", saved_m["apiKeys"])
    print("DEBUG on disk:", (tmp_path / "model_config.json").read_text(encoding="utf-8"))
    key_ids = [k["keyId"] for k in saved_m["apiKeys"]]
    assert "k1" in key_ids
    assert extra_id not in key_ids  # extra key 绝不能被复活
    assert put_resp.status_code == 200

    saved_cfg = client.get("/api/ai/model-config").json()["data"]
    saved_m = next(m for m in saved_cfg["models"] if m["id"] == "prov1-m1")
    key_ids = [k["keyId"] for k in saved_m["apiKeys"]]
    assert key_ids == ["k1"]
    assert extra_id not in key_ids  # extra key 绝不能被复活
