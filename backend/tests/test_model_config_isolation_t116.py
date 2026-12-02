"""T-116：模型配置路径可注入 + 测试侧硬隔离/硬熔断。

事故（2026-10-27）：测试走 PUT /api/ai/model-config → save_model_config()，把用户真实的
backend/config/model_config.json（.gitignore 忽略、内含加密 key、7 条真实模型）覆盖成
只剩 1 条虚构模型 vendor-unlisted-model-9000 —— 用户所有模型消失、AI 全不可用。

本文件钉死四件事：
  a. LZH_MODEL_CONFIG_PATH 真的改道（端点读写都落在它上面，真实文件 mtime/sha 不变）
  b. 未设该变量时默认仍指向真实仓库路径（只读断言，不写）
  c. 熔断器在工作：路径解析成真实仓库路径 ⇒ pytest.fail
  d. DSH_HOME 在测试里指向 tmp，profile 写入落在 tmp，真实 home 不被创建
  e. 走完生产写入口（save_model_config + PUT 端点）真实文件 sha256 一字未变
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_module
from app.core import dsh_bridge, llm_helper, paths

try:  # pytest 把 tests 当包导入（backend/tests/__init__.py 存在）
    from tests.conftest import REAL_MODEL_CONFIG_PATH, assert_model_config_isolated
except ImportError:  # 兜底：rootdir 直接插 sys.path 的情形
    from conftest import REAL_MODEL_CONFIG_PATH, assert_model_config_isolated  # type: ignore

REAL_CONFIG = Path(REAL_MODEL_CONFIG_PATH)


def _sha256(path: Path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _real_fingerprint():
    """(sha256, mtime_ns)：真实配置文件的完整指纹。"""
    if not REAL_CONFIG.exists():
        return (None, None)
    st = REAL_CONFIG.stat()
    return (_sha256(REAL_CONFIG), st.st_mtime_ns)


@pytest.fixture(autouse=True)
def _allow_wholesale_model_list(monkeypatch):
    """T-453/D3：本模块的用例都是「在 tmp 副本上**整体替换**模型列表」的口径
    （t116 事故的复现路径），缩水闸门需要显式放行。

    真实文件不是靠这个开关守的：conftest 已把 LZH_MODEL_CONFIG_PATH 改道到 tmp，
    本模块另有 sha256/mtime 指纹断言（真实文件一字未变）。
    """
    monkeypatch.setenv(llm_helper.CONFIG_SHRINK_ALLOW_ENV, "1")


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(ai_module.router, prefix="/api")
    return TestClient(mini)


def _model(model_id: str, model_name_id: str, **extra) -> dict:
    m = {
        "id": model_id,
        "name": "T-116 探针模型",
        "provider": "nvidia",
        "modelId": model_name_id,
        "baseUrl": "https://integrate.api.nvidia.com/v1",
        "maxTokens": 1024,
        "temperature": 0.7,
        "enabled": True,
    }
    m.update(extra)
    return m


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- a. env 覆盖生效
def test_env_override_redirects_reads_and_writes(tmp_path, monkeypatch, client):
    """LZH_MODEL_CONFIG_PATH 改道后，端点读的是它、写的是它，真实文件纹丝不动。"""
    sha_before, mtime_before = _real_fingerprint()

    target = _write_json(
        tmp_path / "override" / "x.json",
        {
            "models": [_model("cfg-t116-override", "t116-override-model")],
            "defaultModelId": "cfg-t116-override",
        },
    )
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(target))

    # 入口本身
    assert paths.model_config_path() == target
    assert llm_helper.model_config_file() == target
    assert Path(llm_helper.model_config_file()).resolve() != REAL_CONFIG

    # 端点读取：来自 override 文件（不是真实 7 条）
    body = client.get("/api/ai/model-config").json()
    ids = [m.get("id") for m in body["data"]["models"]]
    assert ids == ["cfg-t116-override"], ids

    # 端点写入：落在 override 文件
    put = client.put(
        "/api/ai/model-config",
        json={"models": [_model("cfg-t116-after-put", "t116-after-put")],
              "defaultModelId": "cfg-t116-after-put"},
    )
    assert put.status_code == 200, put.text
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert [m["id"] for m in on_disk["models"]] == ["cfg-t116-after-put"]

    # 真实文件：sha 与 mtime 都没变
    sha_after, mtime_after = _real_fingerprint()
    assert sha_after == sha_before, "真实 model_config.json 被改写了"
    assert mtime_after == mtime_before, "真实 model_config.json 的 mtime 变了（被写过）"


# ------------------------------------------------------- b. 未设时默认真实路径
def test_default_path_when_env_unset(monkeypatch):
    """不设变量 ⇒ 默认仍指向真实仓库路径（只读断言，绝不写）。"""
    sha_before, mtime_before = _real_fingerprint()
    monkeypatch.delenv("LZH_MODEL_CONFIG_PATH", raising=False)
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None)

    resolved = Path(paths.model_config_path()).resolve()
    assert resolved == REAL_CONFIG
    assert llm_helper.model_config_file().resolve() == REAL_CONFIG

    sha_after, mtime_after = _real_fingerprint()
    assert (sha_after, mtime_after) == (sha_before, mtime_before)


# ------------------------------------------------------------------ c. 熔断有效
def test_breaker_fires_when_path_resolves_to_repo(monkeypatch):
    """模拟"路径解析成真实仓库路径"：熔断器必须 pytest.fail，而不是放行。"""
    monkeypatch.delenv("LZH_MODEL_CONFIG_PATH", raising=False)
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None)
    assert Path(paths.model_config_path()).resolve() == REAL_CONFIG  # 前置：确实指向真实

    with pytest.raises(pytest.fail.Exception, match="T-116 熔断"):
        assert_model_config_isolated()


def test_breaker_is_quiet_when_isolated(tmp_path, monkeypatch):
    """反面对照：指到 tmp 时熔断器不响（否则它就只是噪声）。"""
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(_write_json(tmp_path / "ok.json", {"models": []})))
    assert assert_model_config_isolated() == Path(paths.model_config_path())


# ------------------------------------------------------- d. DSH_HOME 指向 tmp
def test_dsh_home_points_to_tmp_and_profile_writes_land_there(tmp_path):
    """DSH_HOME 在测试中指向 tmp；profile 写入落在 tmp，真实 home 不出现该 profile。"""
    home = Path(dsh_bridge._dsh_home()).resolve()
    tmp_root = Path(tmp_path).resolve()
    assert str(home).startswith(str(tmp_root)), f"DSH_HOME 没指向 tmp：{home}"
    assert home != Path(dsh_bridge.DEFAULT_DSH_HOME).resolve()

    prof = Path(dsh_bridge._profile_dir("t116-probe"))
    prof.mkdir(parents=True, exist_ok=True)
    (prof / "cordis.patch.yml").write_text("- id: t116\n  disabled: true\n", encoding="utf-8")
    assert (prof / "cordis.patch.yml").is_file()
    assert str(prof.resolve()).startswith(str(tmp_root)), "profile 写入没落在 tmp"

    real_probe = Path(dsh_bridge.DEFAULT_DSH_HOME) / "profiles" / "t116-probe"
    assert not real_probe.exists(), f"真实 DSH profile 被创建了：{real_probe}"


# ------------------------------------- e. 生产写入口跑完，真实文件 sha256 不变
def test_real_config_sha256_unchanged_after_production_writers(client):
    """save_model_config 与 PUT /model-config 都跑一遍，真实文件 sha256 一字未变。"""
    sha_before, _ = _real_fingerprint()

    cfg = llm_helper.load_model_config()
    cfg["models"] = [_model("cfg-t116-direct-save", "t116-direct-save")]
    cfg["defaultModelId"] = "cfg-t116-direct-save"
    llm_helper.save_model_config(cfg)
    llm_helper.set_active_model("cfg-t116-direct-save")

    put = client.put(
        "/api/ai/model-config",
        json={"models": [_model("cfg-t116-endpoint", "t116-endpoint")],
              "defaultModelId": "cfg-t116-endpoint"},
    )
    assert put.status_code == 200, put.text

    # 写确实发生了 —— 但发生在 tmp 副本上
    active = Path(llm_helper.model_config_file())
    assert active.resolve() != REAL_CONFIG
    assert "cfg-t116-endpoint" in active.read_text(encoding="utf-8")

    sha_after, _ = _real_fingerprint()
    assert sha_after == sha_before, "生产写入口把真实 model_config.json 写坏了"


# ------------------------------- 虚构模型只能在 tmp 配置里造，不许进真实文件
def test_fictional_model_id_is_built_in_tmp_config_only(client):
    """需要"目录外/不存在模型"的用例，一律在 tmp 配置里造（事故里的那条 id）。"""
    sha_before, _ = _real_fingerprint()
    fictional = "vendor-unlisted-model-9000"

    put = client.put(
        "/api/ai/model-config",
        json={"models": [_model("cfg-t116-unlisted", fictional)],
              "defaultModelId": "cfg-t116-unlisted"},
    )
    assert put.status_code == 200, put.text

    tmp_cfg = Path(llm_helper.model_config_file())
    assert fictional in tmp_cfg.read_text(encoding="utf-8")
    assert _real_fingerprint()[0] == sha_before
    if REAL_CONFIG.exists():
        assert fictional not in REAL_CONFIG.read_text(encoding="utf-8"), \
            "真实用户配置里不该出现虚构模型 id"
