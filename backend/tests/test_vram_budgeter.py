"""
显存预算器与开箱向导单测
"""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.vram_budgeter_service import VRAMBudgeterService


def test_vram_budgeter():
    # 1. 硬件探测
    hw = VRAMBudgeterService.detect_hardware()
    print("Detected Hardware:", hw)
    assert "system_ram_gb" in hw

    # 2. 模拟 8GB 显卡计算 7B Q4_K_M
    mock_8g_hw = {
        "gpu_detected": True,
        "gpu_name": "NVIDIA GeForce RTX 4060",
        "total_vram_gb": 8.0,
        "free_vram_gb": 6.5,
        "used_vram_gb": 1.5,
        "system_ram_gb": 32.0,
        "system_free_ram_gb": 20.0
    }
    budget_7b = VRAMBudgeterService.calculate_budget(
        model_size_b=7.0,
        quantization="Q4_K_M",
        context_length=4096,
        hardware_info=mock_8g_hw
    )
    print("7B Budget on 8G GPU:", budget_7b["status"], budget_7b["total_required_gb"], "GB")
    assert budget_7b["status"] == "safe"
    assert budget_7b["total_required_gb"] < 6.5
    assert budget_7b["recommended_gpu_layers"] == 32

    # 3. 模拟 8GB 显卡计算 32B Q4_K_M (必然溢出并给出分层建议)
    budget_32b = VRAMBudgeterService.calculate_budget(
        model_size_b=32.0,
        quantization="Q4_K_M",
        context_length=4096,
        hardware_info=mock_8g_hw
    )
    print("32B Budget on 8G GPU:", budget_32b["status"], budget_32b["total_required_gb"], "GB")
    assert budget_32b["status"] == "danger"
    assert budget_32b["recommended_gpu_layers"] < 64

    # 4. 开箱向导推荐
    wizard = VRAMBudgeterService.get_hardware_wizard_recommendations()
    assert "presets" in wizard
    assert len(wizard["presets"]) == 3
    print("Presets Count:", len(wizard["presets"]))
    for p in wizard["presets"]:
        print(f" - [{p['tier']}] {p['title']}: {p['model_tag']} (需显存 {p['vram_req_gb']}GB)")

    print("=== VRAM BUDGETER TESTS PASSED ===")


if __name__ == "__main__":
    test_vram_budgeter()
