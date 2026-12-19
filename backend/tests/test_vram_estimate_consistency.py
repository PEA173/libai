"""
显存口径一致性单测（审计 §5 第 3、4 项）

真源：app.services.vram_estimate（需求 = 权重 + KV(4K ctx) + 固定开销，
可用 = 总显存 − OS 预留）。同一模型在六个调用点的「能不能全显存跑」
结论必须一致：
  1. 推荐入选门槛 get_recommendations / entry_vram_requirement_gb
  2. 引擎推荐列表 ollama._engine_recommendations 的 fits_free_vram（无二次 ×1.15）
  3. 注册表 model_registry.estimate_vram_gb / match_models_to_hardware
  4. 预算器 VRAMBudgeterService.calculate_budget
  5. 群聊预检 group_chat.estimate_model_vram_gb
  6. 层卸载 vram_detector.estimate_gpu_layers（预留 = KV + 固定开销）
另覆盖回退库刷新：旧条目移除、无重复登记、30B/32B 体积不低估、Scout 禁用。
"""

import asyncio

import pytest

from app.api import group_chat, ollama as ollama_api
from app.core import vram_detector as vd
from app.services import vram_estimate as ve
from app.services.model_recommend_engine import (
    LEARNING_ZONE,
    WRITING_ZONE,
    ModelSearchEngine,
    calculate_suitability,
    entry_vram_requirement_gb,
    get_recommendations,
)
from app.services.model_registry import estimate_vram_gb as registry_estimate
from app.services.model_registry import match_models_to_hardware
from app.services.vram_budgeter_service import VRAMBudgeterService

GB = 1024 ** 3

# (参数量, 群聊/注册表用名, 默认清单条目名, 约文件体积 GB, 层数)
MODELS = [
    (4, "qwen3:4b", "Qwen3-4B (Q4_K_M)", 2.3, 36),
    (8, "qwen3:8b", "Qwen3-8B (Q4_K_M)", 4.7, 36),
    (14, "qwen3:14b", "Qwen3-14B (Q4_K_M)", 8.4, 40),
    (32, "qwen3:32b", "Qwen3-32B (Q4_K_M)", 18.4, 64),
]
TOTALS = [6.0, 8.0, 12.0, 16.0, 24.0]


def _catalog_entry(name):
    for entry in [*WRITING_ZONE, *LEARNING_ZONE]:
        if entry["name"] == name:
            return entry
    raise AssertionError(name)


def test_truth_formula_8b_q4():
    # 权重 8×4.5/8×1.05=4.73 + KV 0.6 + 固定 0.65 ≈ 5.98
    assert ve.estimate_vram_gb(8, "Q4_K_M") == pytest.approx(5.98, abs=0.02)
    # 文件口径与参数口径对同一模型接近（4.7 文件 → 5.95）
    assert ve.estimate_from_file_gb(4.7, 8) == pytest.approx(5.95, abs=0.02)
    # ctx 越大 KV 越大
    assert ve.estimate_vram_gb(8, "Q4_K_M", 16384) > ve.estimate_vram_gb(8, "Q4_K_M", 4096)


def test_parse_params_and_quant():
    assert ve.parse_params_b("Qwen3-30B-A3B") == 30       # MoE 取总量
    assert ve.parse_params_b("gemma-4-26B-A4B-it") == 26
    assert ve.parse_params_b("qwen3.5:9b") == 9           # 版本号不误判
    assert ve.parse_params_b("llama3.2:1b") == 1
    assert ve.parse_params_b("Llama-4-Scout-17B-16E") == 109  # Scout 按总量，不按激活 17B
    assert ve.parse_params_b("some-model") is None
    assert ve.parse_quant("qwen3-8b-q8_0") == "Q8_0"
    assert ve.parse_quant("qwen3:8b") == "Q4_K_M"


def test_gate_and_fits_same_caliber():
    for total in TOTALS:
        for req in [1.0, 3.3, 5.98, 9.8, 20.99]:
            assert ve.fits_total(req, total) == ve.fits_free(req, total - ve.OS_RESERVE_GB)


@pytest.mark.parametrize("total", TOTALS)
@pytest.mark.parametrize("params,name,entry_name,file_gb,layers", MODELS)
def test_all_call_sites_agree(params, name, entry_name, file_gb, layers, total):
    effective_free = total - ve.OS_RESERVE_GB
    expected = ve.fits_total(ve.estimate_vram_gb(params, "Q4_K_M"), total)

    # 1. 推荐入选门槛（条目需求走真源）
    entry = _catalog_entry(entry_name)
    assert ve.fits_total(entry_vram_requirement_gb(entry), total) is expected
    rec = get_recommendations(total)
    in_rec = any(
        m["name"] == entry_name
        for zone in ("writing_zone", "analysis_zone", "learning_zone")
        for m in rec[zone]
    )
    assert in_rec is expected

    # 1b. 搜索适配 calculate_suitability：gpu_full 当且仅当装得下
    suit = calculate_suitability(int(file_gb * GB), {"vram_gb": total, "ram_gb": 32.0}, params_b=params)
    assert (suit["mode"] == "gpu_full") is expected

    # 2. 引擎推荐列表：入选且 fits（不在列表 = 门槛已排除，结论同为装不下；
    #    16GB+ 档位会剪掉小体积条目，故只对 8B 以上断言在列情况）
    items = ollama_api._engine_recommendations(total_vram_gb=total, free_vram_gb=effective_free)
    item = next((it for it in items if it["name"] == entry_name), None)
    if item is not None:
        # 无二次放大：预计显存 == 真源需求（不是 vram_required×1.15）
        assert item["vram_estimate_gb"] == pytest.approx(entry_vram_requirement_gb(entry), abs=0.01)
        assert item["size_gb"] == pytest.approx(file_gb, abs=0.01)
        assert item["fits_free_vram"] is expected
    elif params >= 8:
        assert expected is False

    # 3. 注册表
    assert registry_estimate(params) == ve.estimate_vram_gb(params, "Q4_K_M")
    matched = match_models_to_hardware(
        {"registry": [{"name": name, "params_b": params, "quantization": "Q4_K_M"}]},
        ram_gb=32.0, vram_gb=total,
    )
    assert matched and (matched[0]["status"] == "perfect") is expected

    # 4. 预算器
    budget = VRAMBudgeterService.calculate_budget(
        model_size_b=params, quantization="Q4_K_M", context_length=4096,
        hardware_info={
            "gpu_detected": True, "gpu_name": "test", "total_vram_gb": total,
            "free_vram_gb": effective_free, "used_vram_gb": ve.OS_RESERVE_GB,
            "system_ram_gb": 32.0, "system_free_ram_gb": 20.0,
        },
    )
    assert budget["total_required_gb"] == ve.estimate_vram_gb(params, "Q4_K_M")
    assert (budget["status"] == "safe") is expected

    # 5. 群聊预检（名字解析走真源，无分桶、无 ×1.2+0.5）
    assert group_chat.estimate_model_vram_gb(name) == ve.estimate_vram_gb(params, "Q4_K_M")
    assert ve.fits_free(group_chat.estimate_model_vram_gb(name), effective_free) is expected

    # 6. 层卸载：全层卸载当且仅当真源口径装得下（预留 = KV + 固定开销）
    layers_out = vd.estimate_gpu_layers(effective_free, int(file_gb * GB), layers)
    assert (layers_out["offloaded"] == layers) is expected


def test_group_chat_unknown_and_scout_not_bucketed():
    # 未知名字保守按 8B 档，不再固定 6.0×1.2+0.5
    assert group_chat.estimate_model_vram_gb("mystery-model") == ve.estimate_vram_gb(8, "Q4_K_M")
    # Scout 按总量 109B，需求远超 17B 口径
    assert group_chat.estimate_model_vram_gb("llama-4-scout-17b") > ve.estimate_vram_gb(70, "Q4_K_M")
    # 名字含 1b 不再误命中小桶：14b 模型就是 14B 需求
    assert group_chat.estimate_model_vram_gb("model-14b") == ve.estimate_vram_gb(14, "Q4_K_M")


def test_budgeter_wizard_req_from_truth():
    wizard = VRAMBudgeterService.get_hardware_wizard_recommendations()
    for preset in wizard["presets"]:
        assert preset["vram_req_gb"] == ve.estimate_vram_gb(
            preset["model_size_b"], preset["quant"], preset["ctx"]
        )


# ---------------- 回退库刷新（第 3 项） ----------------

def _fallback(query, hw=None):
    return asyncio.run(
        ModelSearchEngine._fallback_search(query, 20, hw or {"vram_gb": 8.0, "ram_gb": 32.0})
    )


def test_fallback_no_old_entries_no_duplicates():
    repos = [r for group in ModelSearchEngine._KNOWN_GGUF_REPOS.values() for r in group]
    repo_ids = [r["repo_id"].lower() for r in repos]
    assert len(repo_ids) == len(set(repo_ids)), "同一仓库重复登记"
    blob = " ".join(repo_ids + [r["name"].lower() for r in repos])
    for old in ("qwen2.5", "gemma-2", "yi-1.5", "baichuan", "phi-3.5",
                "glm-4-9b", "minicpm3", "llama-3", "scout", "mistral-7b"):
        assert old not in blob, f"旧条目未移除: {old}"
    # gemma / glm 不再多键重复登记
    assert "gemma2" not in ModelSearchEngine._KNOWN_GGUF_REPOS
    assert "chatglm" not in ModelSearchEngine._KNOWN_GGUF_REPOS


@pytest.mark.parametrize("query", ["glm", "minicpm", "llama", "scout", "yi", "baichuan"])
def test_fallback_old_family_search_empty(query):
    assert _fallback(query) == []


def test_fallback_gemma2_query_returns_only_new_gemma():
    # 搜旧名命中家族关键词时只给新代条目，不再推 Gemma-2
    names = [m["name"] for m in _fallback("gemma-2")]
    assert names and all("Gemma-2" not in n for n in names)


def test_fallback_new_entries_and_big_sizes_not_underestimated():
    qwen = _fallback("qwen")
    names = [m["name"] for m in qwen]
    assert "Qwen3.5-35B-A3B" in names and "Qwen3-32B" in names and "Qwen3-30B-A3B" in names
    by_name = {m["name"]: m for m in qwen}
    # 30B/32B 体积按真实档位（旧 size_map 缺档默认 4.0×0.6=2.4GB 的 bug 不再有）
    assert by_name["Qwen3-30B-A3B"]["gguf_files"][0]["size_gb"] == pytest.approx(17.3, abs=0.1)
    assert by_name["Qwen3-32B"]["gguf_files"][0]["size_gb"] == pytest.approx(18.4, abs=0.1)
    # 8GB 显存下 30B/32B 不得判 gpu_full
    for big in ("Qwen3-30B-A3B", "Qwen3-32B", "Qwen3.5-35B-A3B"):
        assert by_name[big]["gguf_files"][0]["suitability"]["mode"] != "gpu_full"
    # gemma 搜一次只出现一遍
    gemma_names = [m["name"] for m in _fallback("gemma")]
    assert len(gemma_names) == len(set(gemma_names))
    assert "Gemma-4-31B-IT" in gemma_names
