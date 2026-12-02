"""T-121：供应商目录单真源（后端一份，前后端共用）。

覆盖（对应任务书写明的 a..g）：
a. 目录里每个供应商 baseUrls 至少有一个非空地址（含 requiresKey=false 的本地类）
b. 一致性契约：llm_helper.PROVIDER_BASE_URLS / _ENV_KEY_MAP 与目录逐项相等（已从目录派生）
c. 地区偏好：双地址供应商 cn 取国内、intl 取国外、auto 按模块文档写的规则；
   单地址供应商在任何偏好下都返回同一个地址
d. 用户手填 baseUrl 优先于地区偏好（不被覆盖）
e. GET /api/ai/providers 返回条目数与目录一致，字段逐项断言
f. 我们自己的 4 类 provider 都在目录里；现有模型配置里的 provider 全部能解析出地址
g. 没有重复 id（含别名）、没有空 name、category 只允许五种

离线：全部用例不发任何网络请求，只读本地配置与内存里的目录。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import llm_helper
from app.core import provider_catalog as pc

# 我们自己（本软件）在用的 provider，一个都不许从目录里消失
OUR_PROVIDERS = ("agnes", "nvidia", "custom", "ollama")

# 确实是「国内站 + 国际站」双地址的供应商。
# 写死成字面量是刻意的：删掉其中一条地址，本组用例必须变红（c 的反向验证靠它）。
EXPECTED_DUAL_REGION = ("zhipu", "kimi", "qianwen", "siliconflow")


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")  # router 自带 /ai 前缀
    return TestClient(mini)


# --------------------------------------------------------------------- a
def test_a_every_provider_has_at_least_one_url():
    """每家都至少有一条真实地址——本地/自建类也不许留空。"""
    missing = [
        entry.id
        for entry in pc.iter_entries()
        if not any((url or "").strip() for url in entry.base_urls.values())
    ]
    assert not missing, f"这些供应商没有默认地址：{missing}"

    # 本地/自建（requires_key=False）同样必须有地址，且必须是 http(s)
    for entry in pc.iter_entries():
        if entry.requires_key:
            continue
        assert entry.single_base_url.startswith(("http://", "https://")), entry.id


# --------------------------------------------------------------------- b
def test_b_base_urls_table_is_derived_from_catalog():
    """PROVIDER_BASE_URLS 必须逐项等于目录派生结果（别名也展开）。"""
    derived = pc.derived_provider_base_urls()
    assert llm_helper.PROVIDER_BASE_URLS == derived
    for entry in pc.iter_entries():
        for key in entry.all_ids:
            assert key in llm_helper.PROVIDER_BASE_URLS, f"{key} 没进派生表"
            assert llm_helper.PROVIDER_BASE_URLS[key] == pc.table_default_url(entry), key


def test_b_env_key_map_is_derived_from_catalog():
    """_ENV_KEY_MAP 必须逐项等于目录派生结果；空 key_env 的供应商不得凭空出现。"""
    derived = pc.derived_env_key_map()
    assert llm_helper._ENV_KEY_MAP == derived
    for entry in pc.iter_entries():
        for key in entry.all_ids:
            if entry.key_env:
                assert llm_helper._ENV_KEY_MAP[key] == entry.key_env, key
            else:
                assert key not in llm_helper._ENV_KEY_MAP, key
    # 自建端点的例外：目录里有建议地址，但兜底表必须留空（地址只能由用户填）
    for pid in ("custom", "openai_compatible"):
        assert llm_helper.PROVIDER_BASE_URLS[pid] == "", pid
        assert pc.get_provider(pid).single_base_url.startswith("http"), pid

    # 环境认证的既有契约（T-112）：自建端点 custom 不应绑定特定厂商的环境变量
    assert llm_helper.env_key_name("deepseek") == "DEEPSEEK_API_KEY"
    assert llm_helper.env_key_name("custom") == ""


# --------------------------------------------------------------------- c
def test_c_dual_region_providers_exist_and_resolve():
    """这四家是真的双站；cn / intl 各取各的。"""
    for pid in EXPECTED_DUAL_REGION:
        entry = pc.PROVIDERS[pid]
        urls = entry.base_urls
        assert "cn" in urls, f"{pid} 缺国内站地址"
        assert "intl" in urls, f"{pid} 缺国际站地址"
        assert urls["cn"] != urls["intl"], f"{pid} 两个地区写了同一个地址"
        assert pc.resolve_base_url(pid, "cn") == urls["cn"]
        assert pc.resolve_base_url(pid, "intl") == urls["intl"]


def test_c_auto_follows_detected_region(monkeypatch):
    """auto 的规则：按本机区域推断，cn → 国内站，intl → 国际站。"""
    for pid in EXPECTED_DUAL_REGION:
        urls = pc.PROVIDERS[pid].base_urls
        monkeypatch.setattr(pc, "detect_local_region", lambda: "cn")
        assert pc.resolve_base_url(pid, "auto") == urls["cn"]
        monkeypatch.setattr(pc, "detect_local_region", lambda: "intl")
        assert pc.resolve_base_url(pid, "auto") == urls["intl"]

def test_c_auto_uses_explicit_region_env(monkeypatch):
    """文档里的第一条规则：显式设置了 PROVIDER_REGION_DETECTED 就以它为准。"""
    zhipu = pc.PROVIDERS["zhipu"].base_urls
    monkeypatch.delenv("PROVIDER_REGION_DETECTED", raising=False)
    monkeypatch.setenv("PROVIDER_REGION_DETECTED", "intl")
    assert pc.detect_local_region() == "intl"
    assert pc.resolve_base_url("zhipu", "auto") == zhipu["intl"]
    monkeypatch.setenv("PROVIDER_REGION_DETECTED", "cn")
    assert pc.detect_local_region() == "cn"
    assert pc.resolve_base_url("zhipu", "auto") == zhipu["cn"]


def test_c_single_url_provider_never_changes():
    """只有一个地址的供应商：任何偏好（含 auto）都返回那一个地址。"""
    singles = [entry for entry in pc.iter_entries() if len(entry.base_urls) == 1]
    assert len(singles) >= 20, "单地址供应商数量异常，目录可能被写坏"
    for entry in singles:
        expected = entry.single_base_url
        for pref in ("auto", "cn", "intl"):
            assert pc.resolve_base_url(entry.id, pref) == expected, (entry.id, pref)


def test_c_local_providers_ignore_region():
    """本地/自建走 local 键，不参与地区选择。"""
    for pid in ("ollama", "local", "lmstudio", "llama_server", "custom", "openai_compatible"):
        entry = pc.get_provider(pid)
        assert entry is not None, pid
        assert entry.category in ("本地", "自建")
        for pref in ("auto", "cn", "intl"):
            assert pc.resolve_base_url(pid, pref) == entry.single_base_url, pid


# --------------------------------------------------------------------- d
def test_d_user_base_url_beats_region_preference():
    """模型条目里手填的 baseUrl 永远优先，不被地区偏好覆盖。"""
    user_url = "https://my-own-proxy.example.com/v1"
    for pref in ("auto", "cn", "intl"):
        model = {"provider": "zhipu", "baseUrl": user_url}
        assert pc.effective_base_url(model, pref) == user_url, pref

    # 没填 → 按目录 + 偏好解析
    zhipu = pc.PROVIDERS["zhipu"].base_urls
    assert pc.effective_base_url({"provider": "zhipu"}, "intl") == zhipu["intl"]
    assert pc.effective_base_url({"provider": "zhipu"}, "cn") == zhipu["cn"]

    # 填了空白 → 当作没填，回落到目录（不能返回空地址）
    kimi = pc.PROVIDERS["kimi"].base_urls
    assert pc.effective_base_url({"provider": "kimi", "baseUrl": "   "}, "cn") == kimi["cn"]

    # 别名同样生效
    assert pc.effective_base_url({"provider": "moonshot"}, "cn") == kimi["cn"]


# --------------------------------------------------------------------- e
def test_e_providers_endpoint_matches_catalog(client):
    resp = client.get("/api/ai/providers")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    data = body["data"]

    assert data["total"] == len(pc.PROVIDERS)
    assert len(data["providers"]) == len(pc.PROVIDERS)
    assert data["region"] == "auto"
    assert data["resolved_region"] in ("cn", "intl")
    assert tuple(data["categories"]) == pc.ALLOWED_CATEGORIES

    by_id = {item["id"]: item for item in data["providers"]}
    assert set(by_id) == set(pc.PROVIDERS)

    expected_keys = {
        "id", "name", "category", "base_urls", "base_url",
        "requires_key", "key_env", "docs_url", "aliases",
        "address_source", "upstream", "overlay",
    }
    for pid, entry in pc.PROVIDERS.items():
        item = by_id[pid]
        assert set(item.keys()) == expected_keys, pid
        assert item["name"] == entry.name
        assert item["category"] == entry.category
        assert item["category"] in pc.ALLOWED_CATEGORIES
        assert item["base_urls"] == dict(entry.base_urls)
        assert item["base_url"] == pc.resolve_base_url(pid, "auto")
        assert item["base_url"].startswith(("http://", "https://"))
        assert item["requires_key"] is entry.requires_key
        assert item["key_env"] == entry.key_env
        assert item["docs_url"] == entry.docs_url
        assert item["docs_url"].startswith(("http://", "https://"))
        assert item["aliases"] == list(entry.aliases)
        assert item["address_source"] in ("overlay", "upstream")
        # 分层块逐字段断言（T-123 同步只写 upstream）
        assert set(item["upstream"].keys()) == {"api", "env", "npm", "doc"}, pid
        assert item["upstream"]["api"] == entry.upstream.api
        assert item["upstream"]["env"] == entry.upstream.env
        assert item["upstream"]["npm"] == entry.upstream.npm
        assert item["upstream"]["doc"] == entry.upstream.doc
        assert set(item["overlay"].keys()) == {
            "zh_name", "category", "base_urls", "requires_key",
            "requires_user_address", "notes",
        }, pid
        assert item["overlay"]["zh_name"] == entry.overlay.zh_name
        assert item["overlay"]["category"] == entry.overlay.category
        assert item["overlay"]["base_urls"] == dict(entry.overlay.base_urls)
        assert item["overlay"]["requires_key"] is entry.overlay.requires_key
        assert item["overlay"]["requires_user_address"] is entry.overlay.requires_user_address
        assert item["overlay"]["notes"] == entry.overlay.notes


def test_e_providers_endpoint_honours_region_param(client):
    resp = client.get("/api/ai/providers", params={"region": "intl"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["region"] == "intl"
    assert data["resolved_region"] == "intl"
    by_id = {item["id"]: item for item in data["providers"]}
    for pid in EXPECTED_DUAL_REGION:
        assert by_id[pid]["base_url"] == pc.PROVIDERS[pid].base_urls["intl"]

    cn = client.get("/api/ai/providers", params={"region": "cn"}).json()["data"]
    cn_by_id = {item["id"]: item for item in cn["providers"]}
    for pid in EXPECTED_DUAL_REGION:
        assert cn_by_id[pid]["base_url"] == pc.PROVIDERS[pid].base_urls["cn"]

    # 非法偏好直接拒绝，不静默改成 auto
    assert client.get("/api/ai/providers", params={"region": "mars"}).status_code == 400


# --------------------------------------------------------------------- f
@pytest.mark.parametrize("provider", OUR_PROVIDERS)
def test_f_our_providers_are_in_catalog(provider):
    assert provider in pc.PROVIDERS, f"{provider} 不在目录里"
    entry = pc.PROVIDERS[provider]
    assert entry.single_base_url.startswith(("http://", "https://"))


def test_f_every_configured_provider_resolves():
    """模型配置里的 provider 必须在目录里、且能解析出地址（防"配置用了目录里没有的 provider"）。"""
    config = llm_helper.load_model_config()
    models = config.get("models") or []
    if not models:
        pytest.skip("当前模型配置为空，无从校验")

    problems = []
    for model in models:
        provider = str(model.get("provider") or "").strip()
        label = model.get("id") or model.get("modelId") or "<unknown>"
        if not provider:
            problems.append(f"{label}: 没有 provider 字段")
            continue
        if pc.get_provider(provider) is None:
            problems.append(f"{label}: provider={provider!r} 不在目录里")
            continue
        resolved = pc.effective_base_url(model)
        if not resolved.startswith(("http://", "https://")):
            problems.append(f"{label}: provider={provider!r} 解析不出地址")
    assert not problems, "模型配置与目录不一致：" + "; ".join(problems)


def test_f_default_model_table_does_not_drift():
    """PROVIDER_DEFAULT_MODELS 的每个 provider 也得在目录里（防第三张表悄悄漂）。"""
    unknown = [key for key in llm_helper.PROVIDER_DEFAULT_MODELS if pc.get_provider(key) is None]
    assert not unknown, f"PROVIDER_DEFAULT_MODELS 出现目录外 provider：{unknown}"


# --------------------------------------------------------------------- g
def test_g_catalog_hygiene():
    assert len(pc.PROVIDERS) >= 30, "目录条目数异常"

    seen_ids = set()
    for entry in pc.iter_entries():
        assert entry.id == entry.id.strip() and entry.id, "id 不能带空白"
        assert entry.name.strip(), f"{entry.id} 的 name 为空"
        assert entry.category in pc.ALLOWED_CATEGORIES, f"{entry.id}: {entry.category}"
        assert entry.docs_url.startswith(("http://", "https://")), entry.id
        # overlay 自己只能写 cn/intl/local；扁平视图多出来的 api 键是上游单地址兜底
        assert set(entry.overlay.base_urls.keys()) <= set(pc.ALLOWED_URL_KEYS), entry.id
        allowed_flat = set(pc.ALLOWED_URL_KEYS) | {pc.UPSTREAM_URL_KEY}
        assert set(entry.base_urls.keys()) <= allowed_flat, entry.id
        for url in entry.base_urls.values():
            assert url.strip() == url and url.startswith(("http://", "https://")), entry.id
        # requires_key=True 的供应商必须声明密钥变量名
        if entry.requires_key:
            assert entry.key_env.strip(), f"{entry.id} 需要密钥但没写 key_env"
        for key in entry.all_ids:
            assert key not in seen_ids, f"id/别名重复：{key}"
            seen_ids.add(key)

    # 下拉框顺序不重复（id 集合与条目数一致）
    assert len(pc.PROVIDERS) == len(pc.iter_entries())


# ------------------------------------------------------------------- 分层
def test_layers_stay_separated_for_sync():
    """上游可同步字段与人工覆盖字段必须分开：叠加优先级写死在结构里。"""
    for entry in pc.iter_entries():
        # overlay 是人工层，必须齐（中文名/分类/是否需要密钥）
        assert entry.overlay.zh_name.strip(), entry.id
        assert entry.overlay.category in pc.ALLOWED_CATEGORIES, entry.id
        assert isinstance(entry.overlay.requires_key, bool), entry.id
        # key_env 只有 upstream.env 一处真源，overlay 不另抄
        assert entry.key_env == entry.upstream.env.strip(), entry.id
        assert entry.docs_url == entry.upstream.doc.strip(), entry.id

        if entry.overlay.base_urls:
            # 人工写了地址 ⇒ 一律以覆盖层为准（同步改 upstream.api 不会生效）
            assert entry.address_source == "overlay", entry.id
            assert entry.base_urls == dict(entry.overlay.base_urls), entry.id
        else:
            # 没写 ⇒ 上游单地址兜底，且只有这一个键
            assert entry.address_source == "upstream", entry.id
            assert entry.base_urls == {pc.UPSTREAM_URL_KEY: entry.upstream.api}, entry.id
            assert entry.upstream.api.startswith("http"), entry.id

    # 自建端点：目录给建议地址，兜底表留空（唯一例外）
    assert {e.id for e in pc.iter_entries() if e.overlay.requires_user_address} == {"custom"}
    assert pc.table_default_url(pc.PROVIDERS["custom"]) == ""
    assert pc.PROVIDERS["custom"].single_base_url.startswith("http")

    # 至少这几家是覆盖层（双站/人工校正），证明分层确实在用
    overlay_ids = {entry.id for entry in pc.iter_entries() if entry.address_source == "overlay"}
    assert {"zhipu", "kimi", "qianwen", "siliconflow", "ollama"} <= overlay_ids


def test_overlay_wins_over_upstream_api():
    """构造一条 upstream 与 overlay 冲突的数据：overlay 必须赢。"""
    synthetic = pc.ProviderEntry(
        id="synthetic",
        upstream=pc.UpstreamFields(
            api="https://upstream.example/v1", env="SYNTHETIC_KEY", npm="", doc="https://upstream.example/doc",
        ),
        overlay=pc.OverlayFields(
            zh_name="合成供应商",
            category="聚合",
            base_urls={"cn": "https://cn.example/v1"},
            requires_key=True,
            notes="",
        ),
    )
    assert synthetic.address_source == "overlay"
    assert synthetic.base_urls == {"cn": "https://cn.example/v1"}
    assert synthetic.single_base_url == "https://cn.example/v1"

    # 没写 overlay 地址时，上游单地址兜底
    bare = pc.ProviderEntry(
        id="bare",
        upstream=pc.UpstreamFields(
            api="https://only.example/v1", env="BARE_KEY", npm="", doc="https://only.example/doc",
        ),
        overlay=pc.OverlayFields(zh_name="裸供应商", category="聚合", base_urls={}, requires_key=True, notes=""),
    )
    assert bare.address_source == "upstream"
    assert bare.single_base_url == "https://only.example/v1"
