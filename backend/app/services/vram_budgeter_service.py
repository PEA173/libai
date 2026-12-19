"""
本地模型显存预算器与开箱硬件向导 (VRAM Budgeter Service)
对标超越专业大模型客户端，解决本地作者跑私有化模型容易爆显存（OOM）、不知如何选量化、不知上下文开多大的核心痛点。
"""

import subprocess
import shutil
import logging
import math
from typing import Dict, Any, List, Optional

from app.services import vram_estimate as _vram

logger = logging.getLogger(__name__)

# 架构预设与量化表以 vram_estimate 真源为准，此处仅 re-export 保持旧引用兼容
MODEL_ARCH_PRESETS = _vram.MODEL_ARCH_PRESETS
QUANT_BITS = _vram.QUANT_BITS


class VRAMBudgeterService:
    """显存预算器与硬件开箱向导服务"""

    @classmethod
    def detect_hardware(cls) -> Dict[str, Any]:
        """
        物理探测当前设备 GPU 与物理内存
        """
        gpu_detected = False
        gpu_name = "未检测到独显"
        total_vram_mb = 0
        free_vram_mb = 0
        used_vram_mb = 0

        # 1. 尝试探测 NVIDIA 显卡
        if shutil.which("nvidia-smi"):
            try:
                cmd = [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.free,memory.used",
                    "--format=csv,noheader,nounits"
                ]
                output = subprocess.check_output(cmd, encoding="utf-8", errors="ignore", timeout=3)
                lines = [line.strip() for line in output.strip().split("\n") if line.strip()]
                if lines:
                    parts = [p.strip() for p in lines[0].split(",")]
                    if len(parts) >= 4:
                        gpu_name = parts[0]
                        total_vram_mb = float(parts[1])
                        free_vram_mb = float(parts[2])
                        used_vram_mb = float(parts[3])
                        gpu_detected = True
            except Exception as e:
                logger.warning(f"[VRAMBudgeter] nvidia-smi 执行失败: {e}")

        # 2. 探测物理系统 RAM
        system_ram_mb = 16384  # 默认降级 16GB
        system_free_ram_mb = 8192
        try:
            import psutil
            mem = psutil.virtual_memory()
            system_ram_mb = round(mem.total / (1024 * 1024))
            system_free_ram_mb = round(mem.available / (1024 * 1024))
        except Exception as e_mem:
            logger.debug(f"[VRAMBudgeter] psutil 内存探测失败: {e_mem}")

        return {
            "gpu_detected": gpu_detected,
            "gpu_name": gpu_name,
            "total_vram_gb": round(total_vram_mb / 1024, 2),
            "free_vram_gb": round(free_vram_mb / 1024, 2),
            "used_vram_gb": round(used_vram_mb / 1024, 2),
            "system_ram_gb": round(system_ram_mb / 1024, 2),
            "system_free_ram_gb": round(system_free_ram_mb / 1024, 2),
        }

    @classmethod
    def calculate_budget(
        cls,
        model_size_b: float,
        quantization: str = "Q4_K_M",
        context_length: int = 4096,
        hardware_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        精算指定模型规格下的显存预算与风险评估
        """
        if hardware_info is None:
            hardware_info = cls.detect_hardware()

        # 架构预设（层数展示）与需求估算全部走 vram_estimate 真源：
        # 需求 = 权重 + KV(ctx) + 固定开销，与推荐/注册表/群聊同口径
        arch = _vram.arch_preset_for_params(model_size_b)

        weights_gb = _vram.weights_gb(model_size_b, quantization)
        kv_cache_gb = _vram.kv_cache_gb(model_size_b, context_length)
        cuda_runtime_gb = _vram.FIXED_OVERHEAD_GB
        total_required_gb = _vram.estimate_vram_gb(model_size_b, quantization, context_length)

        # 5. 结合当前硬件进行风险研判
        total_vram_gb = hardware_info.get("total_vram_gb", 0.0)
        free_vram_gb = hardware_info.get("free_vram_gb", 0.0)
        gpu_detected = hardware_info.get("gpu_detected", False)

        if not gpu_detected or total_vram_gb <= 0.5:
            # CPU 纯推理模式
            sys_ram_gb = hardware_info.get("system_ram_gb", 16.0)
            sys_free_gb = hardware_info.get("system_free_ram_gb", 8.0)
            is_cpu_safe = total_required_gb <= (sys_free_gb * 0.85)
            status = "safe_cpu" if is_cpu_safe else "danger_cpu"
            safety_margin = round(sys_free_gb - total_required_gb, 2)
            offload_layers = 0
            safe_ctx_limit = 4096 if total_required_gb < 12 else 2048
            summary = (
                f"当前未检测到独立显卡，已切换为系统物理内存预算模式。"
                f"模型与上下文预计消耗 {total_required_gb} GB 内存（系统可用 {sys_free_gb} GB）。"
            )
        else:
            # 独立显卡模式：可用显存 = 总显存 − 统一 OS 预留（真源口径）
            available_vram_gb = _vram.available_vram_gb(total_vram_gb)
            safety_margin = round(available_vram_gb - total_required_gb, 2)

            total_layers = arch["layers"]
            if total_required_gb <= available_vram_gb:
                status = "safe"
                offload_layers = total_layers
                summary = f"显存极其充足，可实现 100% 全显卡加速（权重与 KV Cache 全部入显存，零延迟）。"
            elif total_required_gb <= total_vram_gb:
                status = "warning"
                # 显存轻度吃紧，建议稍微减小 context 或让出几层
                offload_layers = max(1, total_layers - 2)
                summary = f"显存处于临界安全水位，建议关闭高显存占用软件或将上下文控制在当前规模。"
            else:
                # 显存溢出，计算可卸载层数 (Hybrid CPU/GPU Offload)
                status = "danger"
                # 计算显存能吃下的最大层数比例
                # 假设每层均摊权重：
                layer_weight_gb = weights_gb / total_layers
                vram_for_layers = max(0.0, available_vram_gb - kv_cache_gb - cuda_runtime_gb)
                offload_layers = max(0, min(total_layers, int(vram_for_layers / max(0.01, layer_weight_gb))))
                summary = (
                    f"模型总需求 ({total_required_gb} GB) 超出可用显存 ({available_vram_gb} GB)！"
                    f"建议将显卡卸载层数设为 {offload_layers}/{total_layers} 层，其余由 CPU/内存承担。"
                )

            # 计算在纯显存模式下的最大安全上下文上限
            remaining_for_kv = max(0.0, available_vram_gb - weights_gb - cuda_runtime_gb)
            max_safe_ctx = int((remaining_for_kv / arch["kv_factor"]) * 1024)
            safe_ctx_limit = max(1024, min(32768, (max_safe_ctx // 1024) * 1024))

        return {
            "model_size_b": model_size_b,
            "quantization": quantization,
            "context_length": context_length,
            "weights_memory_gb": weights_gb,
            "kv_cache_memory_gb": kv_cache_gb,
            "cuda_runtime_gb": cuda_runtime_gb,
            "total_required_gb": total_required_gb,
            "safety_margin_gb": safety_margin,
            "status": status,
            "total_layers": arch["layers"],
            "recommended_gpu_layers": offload_layers,
            "safe_context_limit": safe_ctx_limit,
            "hardware": hardware_info,
            "summary": summary
        }

    @classmethod
    def get_hardware_wizard_recommendations(cls) -> Dict[str, Any]:
        """
        根据当前真实机器硬件，生成 3 档开箱即用最佳模型方案
        """
        hw = cls.detect_hardware()
        vram = hw.get("total_vram_gb", 0.0)
        gpu_detected = hw.get("gpu_detected", False)

        if not gpu_detected or vram < 4.0:
            # 纯 CPU 或 4G 以下显卡
            presets = [
                {
                    "tier": "speed",
                    "title": "极速流畅档",
                    "model_tag": "Qwen2.5-1.5B-Instruct-Q4_K_M",
                    "desc": "极低内存占用，秒级吐字，适合随想构思与对话",
                    "model_size_b": 1.5,
                    "quant": "Q4_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 1.8,
                    "mode": "CPU极速"
                },
                {
                    "tier": "balance",
                    "title": "创作推荐档",
                    "model_tag": "Qwen2.5-3B-Instruct-Q4_K_M",
                    "desc": "叙事逻辑与文笔俱佳，低功耗稳定运行",
                    "model_size_b": 3.0,
                    "quant": "Q4_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 2.9,
                    "mode": "CPU标准"
                },
                {
                    "tier": "quality",
                    "title": "深度思维档",
                    "model_tag": "Qwen2.5-7B-Instruct-Q4_K_M",
                    "desc": "强悍文学修辞与因果大纲能力，单句成文质量高",
                    "model_size_b": 7.0,
                    "quant": "Q4_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 5.4,
                    "mode": "CPU满血"
                }
            ]
        elif vram <= 6.5:
            # 6GB 显卡 (如 RTX 3060 6G Laptop / 2060 6G)
            presets = [
                {
                    "tier": "speed",
                    "title": "极速流畅档",
                    "model_tag": "Qwen2.5-3B-Instruct-Q5_K_M",
                    "desc": "纯显卡秒级响应，发热低",
                    "model_size_b": 3.0,
                    "quant": "Q5_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 3.4,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "balance",
                    "title": "创作推荐档（甜点级）",
                    "model_tag": "Qwen2.5-7B-Instruct-Q4_K_M",
                    "desc": "6GB显卡黄金标配，全显卡加速不爆显存",
                    "model_size_b": 7.0,
                    "quant": "Q4_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 5.1,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "quality",
                    "title": "深度思维档",
                    "model_tag": "Qwen2.5-14B-Instruct-Q3_K_M",
                    "desc": "大参数智商跃升，显卡+内存混合混合动力驱动",
                    "model_size_b": 14.0,
                    "quant": "Q3_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 8.2,
                    "mode": "显存+内存混合"
                }
            ]
        elif vram <= 10.0:
            # 8GB 显卡 (如 RTX 3070 8G / RTX 4060 8G)
            presets = [
                {
                    "tier": "speed",
                    "title": "极速流畅档",
                    "model_tag": "Qwen2.5-7B-Instruct-Q4_K_M",
                    "desc": "极速吐字，显存余量充足，后台多开无压力",
                    "model_size_b": 7.0,
                    "quant": "Q4_K_M",
                    "ctx": 8192,
                    "vram_req_gb": 5.6,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "balance",
                    "title": "创作推荐档（最强画质）",
                    "model_tag": "Qwen2.5-7B-Instruct-Q5_K_M",
                    "desc": "高精度权重，叙事行文细腻，显卡全负荷稳健输出",
                    "model_size_b": 7.0,
                    "quant": "Q5_K_M",
                    "ctx": 8192,
                    "vram_req_gb": 6.5,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "quality",
                    "title": "深度思维档",
                    "model_tag": "Qwen2.5-14B-Instruct-Q4_K_M",
                    "desc": "140亿参数大模型，部分层显卡加速，伏笔设计与大纲极强",
                    "model_size_b": 14.0,
                    "quant": "Q4_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 9.5,
                    "mode": "显存+内存混合"
                }
            ]
        elif vram <= 16.0:
            # 12GB ~ 16GB 显卡 (如 RTX 3060 12G / RTX 4070 12G / 4080 16G)
            presets = [
                {
                    "tier": "speed",
                    "title": "极速流畅档",
                    "model_tag": "Qwen2.5-7B-Instruct-Q8_0",
                    "desc": "满血无损权重，秒速成章，上下文可开到 16k",
                    "model_size_b": 7.0,
                    "quant": "Q8_0",
                    "ctx": 16384,
                    "vram_req_gb": 10.2,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "balance",
                    "title": "创作推荐档（旗舰画质）",
                    "model_tag": "Qwen2.5-14B-Instruct-Q4_K_M",
                    "desc": "14B满血显卡加载，超强长篇连续性与逻辑掌控力",
                    "model_size_b": 14.0,
                    "quant": "Q4_K_M",
                    "ctx": 8192,
                    "vram_req_gb": 10.5,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "quality",
                    "title": "深度思维档（极限智商）",
                    "model_tag": "Qwen2.5-32B-Instruct-Q3_K_M",
                    "desc": "320亿超大规模参数，顶格推理，跨卷伏笔与结构推演",
                    "model_size_b": 32.0,
                    "quant": "Q3_K_M",
                    "ctx": 4096,
                    "vram_req_gb": 16.2,
                    "mode": "100% 显存满载"
                }
            ]
        else:
            # 24GB 显卡 (RTX 3090 / 4090 / 专业卡)
            presets = [
                {
                    "tier": "speed",
                    "title": "极速流畅档",
                    "model_tag": "Qwen2.5-14B-Instruct-Q8_0",
                    "desc": "14B超高精度，16k超大上下文，极速创作",
                    "model_size_b": 14.0,
                    "quant": "Q8_0",
                    "ctx": 16384,
                    "vram_req_gb": 18.2,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "balance",
                    "title": "创作推荐档（32B主力）",
                    "model_tag": "Qwen2.5-32B-Instruct-Q4_K_M",
                    "desc": "32B旗舰创作主力，殿堂级行文质感与伏笔调度",
                    "model_size_b": 32.0,
                    "quant": "Q4_K_M",
                    "ctx": 8192,
                    "vram_req_gb": 21.0,
                    "mode": "100% 显卡加速"
                },
                {
                    "tier": "quality",
                    "title": "深度思维档（70B巅峰）",
                    "model_tag": "Qwen2.5-72B-Instruct-Q2_K",
                    "desc": "顶格巨无霸模型，超凡世界观构建与角色灵魂对话",
                    "model_size_b": 72.0,
                    "quant": "Q2_K",
                    "ctx": 4096,
                    "vram_req_gb": 26.5,
                    "mode": "显存+内存极限"
                }
            ]

        # 向导档位的显存需求按真源现算，不再用写死旧值（与 calculate_budget 同口径）
        for preset in presets:
            preset["vram_req_gb"] = _vram.estimate_vram_gb(
                preset["model_size_b"], preset["quant"], preset["ctx"]
            )

        return {
            "hardware": hw,
            "presets": presets
        }
