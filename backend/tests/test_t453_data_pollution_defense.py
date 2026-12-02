# -*- coding: utf-8 -*-
"""T-453：数据污染的三道防线（回归）。

D1 隔离自证 / D2 内核路由「桩地址」闸门 / D3 模型配置「缩水」闸门。

纪律：所有用例只在 tmp 目录里读写 —— 用户真实的 backend/data、backend/config
一个字节都不碰（D1 反向用例只是**指向**真实目录并在写入之前就被拒，不发生写动作）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import dsh_bridge, dsh_profile, llm_helper, paths

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ============================================================
# D1 · 隔离自证
# ============================================================


def _isolate(monkeypatch, tmp_path: Path) -> dict:
    """把三个落点全都搬到 tmp，并声明 strict 隔离。"""
    data_dir = tmp_path / "data"
    dsh_home = tmp_path / "dsh-home"
    cfg = tmp_path / "config" / "model_config.json"
    monkeypatch.setenv(paths.ISOLATION_MODE_ENV, "strict")
    monkeypatch.setenv("LIZUI_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DSH_HOME", str(dsh_home))
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(paths, "DATA_DIR", data_dir, raising=False)
    return {"data": str(data_dir), "dsh": str(dsh_home), "cfg": str(cfg)}


def test_d1_strict_isolation_passes_and_reports_actual_paths(monkeypatch, tmp_path, capsys):
    want = _isolate(monkeypatch, tmp_path)
    report = paths.selfcheck_isolation("pytest-d1")

    assert report["ok"] is True
    assert report["violations"] == []
    assert report["claim"] == "strict"
    # 实际生效值 = 调用方给的 tmp（不是 .env 里的用户目录）
    assert report["paths"]["DATA_DIR"] == want["data"]
    assert report["paths"]["DSH_HOME"] == want["dsh"]
    assert report["paths"]["model_config"] == want["cfg"]
    printed = capsys.readouterr().out
    assert "[隔离自检]" in printed
    assert want["data"] in printed and want["dsh"] in printed and want["cfg"] in printed


def test_d1_strict_isolation_refuses_when_data_dir_is_real(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    # 模拟事故：环境声称隔离，实际 DATA_DIR 落在用户的 backend/data
    monkeypatch.setattr(paths, "DATA_DIR", paths.real_data_dir(), raising=False)

    with pytest.raises(paths.IsolationViolation) as exc:
        paths.selfcheck_isolation("pytest-d1-reverse")
    assert "DATA_DIR" in str(exc.value)
    assert "backend" in str(exc.value).lower() or "data" in str(exc.value).lower()


def test_d1_strict_isolation_refuses_when_model_config_is_real(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    real_cfg = paths.real_config_dir() / "model_config.json"
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(real_cfg))

    with pytest.raises(paths.IsolationViolation) as exc:
        paths.selfcheck_isolation("pytest-d1-reverse-cfg")
    assert "model_config" in str(exc.value)


def test_d1_weak_claim_warns_but_does_not_block_for_real_dsh_home(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.delenv(paths.ISOLATION_MODE_ENV, raising=False)
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("DSH_HOME", str(paths.real_data_dir() / "dsh-home"))

    report = paths.selfcheck_isolation("pytest-d1-weak")
    assert report["ok"] is True
    assert report["violations"] == []
    assert any("DSH_HOME" in w for w in report["warnings"])


def test_d1_no_claim_never_blocks_production_layout(monkeypatch, tmp_path):
    """正常生产运行（没声明隔离）不许被这道防线拦下 —— 否则装机即挂。"""
    for key in (*paths.ISOLATION_PATH_ENVS, paths.ISOLATION_MODE_ENV, "TESTING", "E2E_ISOLATED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(paths, "DATA_DIR", paths.real_data_dir(), raising=False)

    report = paths.selfcheck_isolation("pytest-d1-prod")
    assert report["claim"] == ""
    assert report["violations"] == []


def test_d1_dotenv_does_not_override_caller_isolation(tmp_path):
    """根因回归：设了 LIZUI_DATA_DIR=<tmp> 后启动，实际生效值必须是 tmp。

    事故第 ① 步是 llm_helper 在 import 期 `load_dotenv(override=True)` 把 .env 里的
    DSH_HOME 强写回 os.environ。这里用**子进程**复现真实启动顺序（.env 确实存在且
    里面写着用户的 dsh-home），断言调用方给的值胜出。
    """
    tmp = tmp_path / "iso"
    data_dir = tmp / "data"
    dsh_home = tmp / "dsh-home"
    data_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(
        {
            "LIZUI_DATA_DIR": str(data_dir),
            "DSH_HOME": str(dsh_home),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
    )
    env.pop(paths.ISOLATION_MODE_ENV, None)
    env.pop("LZH_MODEL_CONFIG_PATH", None)

    code = (
        "import json, os;"
        "from app.core import paths;"
        "from app.core import llm_helper;"
        "print(json.dumps({"
        "'env_dsh': os.environ.get('DSH_HOME'),"
        "'paths': paths.effective_isolation_paths()}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert Path(payload["env_dsh"]) == dsh_home
    assert Path(payload["paths"]["DATA_DIR"]) == data_dir
    assert Path(payload["paths"]["DSH_HOME"]) == dsh_home


# ============================================================
# D2 · 内核路由「桩地址」闸门
# ============================================================

MANAGED = "lzh-tools"


def _route_lab(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    """一套只读安全的实验台：tmp DSH_HOME（受管 profile + 旧路由）+ tmp 模型配置。"""
    home = tmp_path / "dsh-home"
    profile_dir = home / "profiles" / MANAGED
    profile_dir.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "config" / "model_config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "id": "ollama-local",
                        "modelId": "qwen2.5:7b",
                        "provider": "ollama",
                        "baseUrl": "http://127.0.0.1:11434",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old_block = dsh_profile.render_managed_block(
        {
            "route": "agnes",
            "modelId": "agnes-2.5-flash",
            "apiKeyEnv": "LZH_LLM_KEY",
            "api": "openai",
            "baseURL": "https://api.agnes.ai/v1",
            "models": ["agnes-2.5-flash"],
        }
    )
    patch = profile_dir / dsh_profile.PATCH_FILE_NAME
    patch.write_text("plugins:\n  - id: base\n" + old_block, encoding="utf-8")
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(cfg))
    monkeypatch.delenv(dsh_bridge.ROUTE_HOST_ALLOWLIST_ENV, raising=False)
    return home, cfg, patch


SUSPICIOUS_ROUTES = [
    ("deepseek", "deepseek-chat", "http://192.168.5.3:8871/v1"),   # 事故现场原值
    ("deepseek", "deepseek-chat", "http://10.0.0.9:8080/v1"),
    ("openai", "gpt-4o-mini", "http://198.18.0.1/v1"),
    ("openai", "gpt-4o-mini", "http://169.254.10.20/v1"),
    ("agnes", "agnes-2.5-flash", "http://172.20.0.5:8000/v1"),
    ("deepseek", "loops-stub-1", "https://api.deepseek.com/v1"),   # 桩命名 + 云端 provider
]


@pytest.mark.parametrize("provider,model_id,base_url", SUSPICIOUS_ROUTES)
def test_d2_refuses_suspicious_route_and_keeps_old_route(
    tmp_path, monkeypatch, caplog, provider, model_id, base_url
):
    caplog.set_level(logging.WARNING, logger="app.core.dsh_bridge")
    _home, _cfg, patch = _route_lab(tmp_path, monkeypatch)
    before = _sha(patch)

    ok, why = dsh_bridge._sync_profile_routes(
        MANAGED, candidate={"provider": provider, "modelId": model_id, "baseUrl": base_url}
    )

    assert ok is False, why
    assert "拒绝把疑似测试桩地址写入内核路由" in why
    # 旧路由逐字节未变（不是「写坏再回滚」）
    assert _sha(patch) == before
    assert "拒绝把疑似测试桩地址写入内核路由" in caplog.text


@pytest.mark.parametrize(
    "provider,model_id,base_url",
    [
        ("local-engine", "qwen2.5-vl-7b", "http://127.0.0.1:8090/v1"),
        ("ollama", "qwen2.5:7b", "http://127.0.0.1:11434"),
        ("llama_server", "qwen2.5:1.5b", "http://127.0.0.1:8080"),
        ("strata", "strata-1", "http://192.168.1.20:9000/v1"),
    ],
)
def test_d2_local_family_is_allowed(provider, model_id, base_url):
    assert dsh_bridge.route_write_refusal(provider, model_id, base_url) == ""


def test_d2_local_endpoint_is_actually_written(tmp_path, monkeypatch):
    _home, _cfg, patch = _route_lab(tmp_path, monkeypatch)

    ok, why = dsh_bridge._sync_profile_routes(MANAGED)  # 不传候选 = 用模型配置里选中的那条

    assert ok is True, why
    text = patch.read_text(encoding="utf-8")
    assert "http://127.0.0.1:11434" in text
    assert dsh_profile.MARK_BEGIN in text


def test_d2_allowlist_lets_lan_gateway_through(tmp_path, monkeypatch):
    _home, _cfg, patch = _route_lab(tmp_path, monkeypatch)
    monkeypatch.setenv(dsh_bridge.ROUTE_HOST_ALLOWLIST_ENV, "192.168.5.3")

    ok, why = dsh_bridge._sync_profile_routes(
        MANAGED,
        candidate={
            "provider": "deepseek",
            "modelId": "deepseek-chat",
            "baseUrl": "http://192.168.5.3:8871/v1",
        },
    )

    assert ok is True, why
    assert "192.168.5.3:8871" in patch.read_text(encoding="utf-8")


def test_d2_host_bucket_classification():
    assert dsh_bridge.host_bucket("127.0.0.1") == "loopback"
    assert dsh_bridge.host_bucket("localhost") == "loopback"
    assert dsh_bridge.host_bucket("::1") == "loopback"
    assert dsh_bridge.host_bucket("10.1.2.3") == "private"
    assert dsh_bridge.host_bucket("192.168.5.3") == "private"
    assert dsh_bridge.host_bucket("172.16.0.1") == "private"
    assert dsh_bridge.host_bucket("172.31.255.254") == "private"
    assert dsh_bridge.host_bucket("172.32.0.1") == ""
    assert dsh_bridge.host_bucket("198.18.0.1") == "reserved"
    assert dsh_bridge.host_bucket("169.254.1.1") == "reserved"
    assert dsh_bridge.host_bucket("api.deepseek.com") == ""


# ============================================================
# D3 · 模型配置「缩水」闸门
# ============================================================

_PROVIDERS_5 = ["agnes", "deepseek", "openai", "ollama", "local-engine"]
MODELS_14 = [
    {
        "id": f"m{i}",
        "modelId": f"model-{i}",
        "provider": _PROVIDERS_5[i % len(_PROVIDERS_5)],
    }
    for i in range(14)
]


def _cfg_lab(tmp_path: Path, monkeypatch, models: list[dict]) -> Path:
    cfg = tmp_path / "config" / "model_config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"models": models}, ensure_ascii=False, indent=2), encoding="utf-8")
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", None, raising=False)
    monkeypatch.delenv(llm_helper.CONFIG_SHRINK_ALLOW_ENV, raising=False)
    return cfg


def test_d3_refuses_collapse_14_to_1(tmp_path, monkeypatch):
    cfg = _cfg_lab(tmp_path, monkeypatch, MODELS_14)
    before = _sha(cfg)

    with pytest.raises(llm_helper.ConfigShrinkRefused) as exc:
        llm_helper.save_model_config({"models": [MODELS_14[0]]})

    assert "模型 14 → 1" in str(exc.value)
    # 旧文件哈希不变（不是「写坏再补救」）
    assert _sha(cfg) == before
    backups = sorted(cfg.parent.glob("model_config.json.bak-shrink-*"))
    assert backups, "被拒之前必须先落 .bak"


def test_d3_allows_14_to_13(tmp_path, monkeypatch):
    cfg = _cfg_lab(tmp_path, monkeypatch, MODELS_14)

    llm_helper.save_model_config({"models": MODELS_14[:-1]})

    saved = json.loads(cfg.read_text(encoding="utf-8"))
    assert len(saved["models"]) == 13


def test_d3_allow_flag_lets_forced_shrink_through(tmp_path, monkeypatch):
    cfg = _cfg_lab(tmp_path, monkeypatch, MODELS_14)
    monkeypatch.setenv(llm_helper.CONFIG_SHRINK_ALLOW_ENV, "1")

    llm_helper.save_model_config({"models": [MODELS_14[0]]})

    saved = json.loads(cfg.read_text(encoding="utf-8"))
    assert len(saved["models"]) == 1
    assert sorted(cfg.parent.glob("model_config.json.bak-shrink-*")), "强制放行也要留备份"


def test_d3_refuses_provider_collapse(tmp_path, monkeypatch):
    cfg = _cfg_lab(tmp_path, monkeypatch, MODELS_14[:5])  # 5 模型 / 5 提供商
    same_models = [dict(m, provider="agnes") for m in MODELS_14[:5]]

    with pytest.raises(llm_helper.ConfigShrinkRefused) as exc:
        llm_helper.save_model_config({"models": same_models})

    assert "提供商" in str(exc.value)
    assert len(json.loads(cfg.read_text(encoding="utf-8"))["models"]) == 5


def test_d3_verdict_boundaries():
    assert llm_helper.shrink_verdict((14, 5), (13, 5)) == ""
    assert llm_helper.shrink_verdict((14, 5), (7, 5)) == ""      # 恰好一半 = 放行
    assert "模型" in llm_helper.shrink_verdict((14, 5), (6, 5))
    assert llm_helper.shrink_verdict((3, 1), (1, 1)) == ""       # 旧 < 4 不判模型数
    assert "提供商" in llm_helper.shrink_verdict((2, 4), (2, 1))
