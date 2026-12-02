"""T-370：本地视觉模型归位（读时归一）。

现场：模型配置里 qwen2.5-vl-3b-instruct 以「自定义 OpenAI 兼容」的身份和两个云端
nemotron 混列，窗口还显示「未识别」。它其实是 backend/bin/llama-server.exe 起在
127.0.0.1:8090 的本地视觉引擎（-c 4096）。

钉住：
  a  CONTEXT_WINDOW 就是 _build_command 里 -c 的值（只此一处真值，不写两份字面值）
  b  status 快照带 context_window —— 前端窗口读它，不再「未识别」
  c  normalize_entry 把脏条目（provider=custom + 8090）归成本地口径：local_engine /
     context_window / 能力补 chat+vision，且**不改写 provider**（那是 llm_helper 的路由字段）
  d  云端条目原样返回（不产生副本，不带 local_engine）
  e  is_vision_model_entry 三种形状：模型标识 / 127.0.0.1 / localhost / [::1]
  f  真实配置 backend/config/model_config.json 里那条就是它（数据来源回归闸门）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import app.services.vision_engine as ve


def _manager(tmp_path: Path) -> ve.VisionEngineManager:
    binary = tmp_path / "bin" / "llama-server.exe"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"fake-exe")
    # 模型文件在位、只是没启动：这才是「停止态」的场景。
    # 文件缺失是另一件事（state=model_missing），不拿它冒充停止。
    models = tmp_path / "models"
    models.mkdir(parents=True, exist_ok=True)
    (models / f"{ve.MODEL_ID}-Q4_K_M.gguf").write_bytes(b"fake-gguf")
    (models / "mmproj-qwen2.5-vl-3b-f16.gguf").write_bytes(b"fake-mmproj")
    return ve.VisionEngineManager(
        binary_path=str(binary),
        model_dir=str(models),
        pid_file=str(tmp_path / "vision_engine.pid"),
        log_file=str(tmp_path / "llama-server.log"),
        port_open=lambda host, port: False,
    )


DIRTY_ENTRY = {
    "id": "1793398897609",
    "name": "本地视觉模型 Qwen2.5-VL-3B（封面分析）",
    "provider": "custom",
    "baseUrl": "http://127.0.0.1:8090/v1",
    "modelId": "qwen2.5-vl-3b-instruct",
    "maxTokens": 8192,
    "capabilities": ["chat"],
}

CLOUD_ENTRY = {
    "id": "nemotron-nano",
    "name": "nemotron-3-nano:30b",
    "provider": "custom",
    "baseUrl": "https://ollama.com/v1",
    "modelId": "nemotron-3-nano:30b",
    "capabilities": ["chat"],
}


# ---------------------------------------------------------------- a. 窗口与启动参数同源

def test_a_context_window_is_the_same_truth_as_startup_argv(tmp_path):
    mgr = _manager(tmp_path)
    argv = mgr._build_command("model.gguf", "mmproj.gguf")

    assert ve.CONTEXT_WINDOW == 4096
    idx = argv.index("-c")
    # -c 后面那个数就是 CONTEXT_WINDOW：改常量即改启动参数，不存在两处字面值
    assert argv[idx + 1] == str(ve.CONTEXT_WINDOW)
    # 参数表里只有一处 -c，别的地方不许再塞窗口
    assert argv.count("-c") == 1


async def test_b_status_snapshot_carries_context_window(tmp_path):
    mgr = _manager(tmp_path)
    status = await mgr.status()
    assert status["model"] == ve.MODEL_ID
    assert status["context_window"] == ve.CONTEXT_WINDOW
    # 停止态也照报：可用性 ≠ 运行状态
    assert status["state"] == ve.STATE_STOPPED


# ---------------------------------------------------------------- c. 读时归一

def test_c_normalize_dirty_entry_into_local_engine():
    out = ve.normalize_entry(DIRTY_ENTRY)

    assert out["local_engine"] is True
    assert out["context_window"] == ve.CONTEXT_WINDOW
    assert "vision" in out["capabilities"]
    assert "chat" in out["capabilities"]
    # provider 不动：这是 llm_helper 的路由字段，改了会打断 8090 上的调用
    assert out["provider"] == "custom"
    # 其它字段原样保留
    assert out["name"] == DIRTY_ENTRY["name"]
    assert out["maxTokens"] == 8192
    assert out["baseUrl"] == DIRTY_ENTRY["baseUrl"]
    # 幂等：再归一一次不会长出重复能力
    again = ve.normalize_entry(out)
    assert again["capabilities"].count("vision") == 1


def test_c2_normalize_recognizes_loopback_without_model_id():
    """模型标识不认识，但 base_url 指向本机 8090 ⇒ 一样归本地（历史脏数据的主形状）。"""
    entry = {"provider": "custom", "baseUrl": "http://localhost:8090/v1", "modelId": "whatever-local"}
    out = ve.normalize_entry(entry)
    assert out["local_engine"] is True
    assert out["context_window"] == ve.CONTEXT_WINDOW


# ---------------------------------------------------------------- d. 云端条目原样

def test_d_cloud_entry_is_returned_untouched():
    out = ve.normalize_entry(CLOUD_ENTRY)
    assert out is CLOUD_ENTRY                      # 不产生副本
    assert "local_engine" not in out
    assert "context_window" not in out
    assert out["capabilities"] == ["chat"]


# ---------------------------------------------------------------- e. 判据的形状

@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"modelId": ve.MODEL_ID}, True),
        ({"modelId": "x", "baseUrl": "http://127.0.0.1:8090/v1"}, True),
        ({"modelId": "x", "baseUrl": "http://localhost:8090"}, True),
        ({"modelId": "x", "baseUrl": "http://[::1]:8090/v1"}, True),
        ({"modelId": "nemotron-3-nano:30b", "baseUrl": "https://ollama.com/v1"}, False),
        ({"modelId": "qwen2.5:7b", "baseUrl": "http://127.0.0.1:11434/v1"}, False),
        ({"modelId": "x"}, False),
        ({}, False),
    ],
)
def test_e_entry_predicate_shapes(entry, expected):
    assert ve.is_vision_model_entry(entry) is expected


# ---------------------------------------------------------------- f. 真实配置里那条

def test_f_real_model_config_entry_is_the_local_engine():
    cfg = Path(ve.__file__).resolve().parents[2] / "config" / "model_config.json"
    if not cfg.exists():                            # 打包态/测试隔离环境没有这份配置
        pytest.skip("没有 model_config.json")
    models = json.loads(cfg.read_text(encoding="utf-8")).get("models") or []
    hits = [m for m in models if m.get("modelId") == ve.MODEL_ID]
    assert hits, "配置里应当还有这条本地视觉模型"
    entry = hits[0]
    assert ve.is_vision_model_entry(entry) is True
    out = ve.normalize_entry(entry)
    assert out["local_engine"] is True
    assert out["context_window"] == 4096
    assert "vision" in out["capabilities"]
