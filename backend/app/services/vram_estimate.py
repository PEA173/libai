"""显存需求估算真源（单一口径）。

此前六套口径并存（推荐适配 ×1.15、引擎推荐二次 ×1.15、注册表 ×1.25、
预算器权重+KV+0.65 且预留 1.2、群聊名字分桶 ×1.2+0.5、层卸载预留 0.5），
同一模型在不同页面「能不能跑」结论互相矛盾。本模块是唯一真源：

    需求(GB) = 权重 + KV Cache(ctx) + 固定开销
    权重     = 参数量(B) × 量化 bits/8 × 1.05（GGUF 元数据/非分块张量余量）
               或已知文件体积时直接用文件体积（文件本身就是量化后权重）
    KV       = ctx/1024 × kv_factor(参数量档位)（架构预设，含 GQA 估算）
    固定开销 = FIXED_OVERHEAD_GB（CUDA 上下文/计算缓冲）
    可用显存 = 总显存 − OS_RESERVE_GB（桌面/系统预留，全仓统一）
    effective_free（探测到的空闲再扣 OS 预留）与「总显存 − OS 预留」同口径：
    fits_total(req, total) == fits_free(req, total - OS_RESERVE_GB)

调用方只准用这里的函数/常量，不再自带系数。运行时层卸载（vram_detector）
保留逐层决策，但其预算预留 = KV + 固定开销（runtime_reserve_gb），与本口径对齐。
"""

import re
from typing import Optional

# 默认上下文：各展示/推荐/检查口径统一按 4K 估 KV（预算器可传实际 ctx）
DEFAULT_CONTEXT_LENGTH = 4096
# CUDA 上下文 + 计算缓冲固定开销（原预算器口径）
FIXED_OVERHEAD_GB = 0.65
# 桌面/系统显存预留：总显存 → 可用显存只扣这一份（原推荐适配/探测器口径 1.5）
OS_RESERVE_GB = 1.5
# 系统内存预留：总 RAM → 可用 RAM（原推荐适配口径）
RAM_RESERVE_GB = 4.0
# 权重余量系数：参数量推导权重时计入 GGUF 元数据/embedding 等非分块张量
WEIGHT_OVERHEAD_FACTOR = 1.05
# 名字里解析不到参数量时的保守兜底档（原群聊未知桶约 6GB 需求 ≈ 8B Q4）
UNKNOWN_PARAMS_B = 8.0

# 量化 bits/weight（原预算器表 + 常见档位补齐）
QUANT_BITS = {
    "Q2_K": 2.6,
    "Q3_K_S": 3.4,
    "Q3_K_M": 3.5,
    "Q3_K_L": 3.9,
    "Q4_0": 4.5,
    "Q4_K_S": 4.6,
    "Q4_K_M": 4.5,
    "UD-Q4_K_XL": 4.8,
    "Q5_0": 5.5,
    "Q5_K_M": 5.5,
    "Q6_K": 6.6,
    "Q8_0": 8.5,
    "FP16": 16.0,
    "F16": 16.0,
    "BF16": 16.0,
}
DEFAULT_QUANT = "Q4_K_M"

# 名义位数 → 代表量化（注册表旧签名 bits=4 指 Q4_K_M 这一档，不是 4.0 bits/weight）
_NOMINAL_BITS_TO_QUANT = {2: "Q2_K", 3: "Q3_K_M", 4: "Q4_K_M", 5: "Q5_K_M", 6: "Q6_K", 8: "Q8_0", 16: "FP16"}

# 模型架构预设：层数（预算器/层数展示用）与每 1K ctx 的 KV GB（原预算器口径）
MODEL_ARCH_PRESETS = {
    "1.5B": {"layers": 28, "hidden": 1536, "kv_factor": 0.04},
    "3B": {"layers": 36, "hidden": 2048, "kv_factor": 0.07},
    "7B": {"layers": 32, "hidden": 4096, "kv_factor": 0.14},
    "8B": {"layers": 32, "hidden": 4096, "kv_factor": 0.15},
    "14B": {"layers": 48, "hidden": 5120, "kv_factor": 0.22},
    "32B": {"layers": 64, "hidden": 5120, "kv_factor": 0.36},
    "70B": {"layers": 80, "hidden": 8192, "kv_factor": 0.65},
}


def arch_preset_for_params(params_b: float) -> dict:
    """按参数量匹配最近的架构预设（原预算器分档，集中到真源）。"""
    p = float(params_b or 0)
    if p <= 2.0:
        key = "1.5B"
    elif p <= 5.0:
        key = "3B"
    elif p <= 7.5:
        key = "7B"
    elif p <= 10.0:
        key = "8B"
    elif p <= 20.0:
        key = "14B"
    elif p <= 45.0:
        key = "32B"
    else:
        key = "70B"
    return MODEL_ARCH_PRESETS[key]


def quant_bits(quant: Optional[str] = None, bits: Optional[float] = None) -> float:
    """量化名或名义位数 → bits/weight。bits 为整数名义档（4=Q4_K_M）；小数按实际值用。"""
    if quant:
        return QUANT_BITS.get(str(quant).strip().upper(), QUANT_BITS[DEFAULT_QUANT])
    if bits is not None:
        if float(bits) == int(bits) and int(bits) in _NOMINAL_BITS_TO_QUANT:
            return QUANT_BITS[_NOMINAL_BITS_TO_QUANT[int(bits)]]
        return float(bits)
    return QUANT_BITS[DEFAULT_QUANT]


def weights_gb(params_b: float, quant: Optional[str] = None, bits: Optional[float] = None) -> float:
    """参数量推导的权重显存（GB）。"""
    return round(float(params_b or 0) * quant_bits(quant, bits) / 8.0 * WEIGHT_OVERHEAD_FACTOR, 2)


def kv_cache_gb(params_b: float, context_length: int = DEFAULT_CONTEXT_LENGTH) -> float:
    """KV Cache 显存（GB）：ctx/1024 × 架构档位 kv_factor。"""
    ctx = max(0, int(context_length or 0))
    return round((ctx / 1024.0) * arch_preset_for_params(params_b)["kv_factor"], 2)


def estimate_vram_gb(
    params_b: float,
    quant: Optional[str] = None,
    context_length: int = DEFAULT_CONTEXT_LENGTH,
    bits: Optional[float] = None,
) -> float:
    """真源需求：权重 + KV(ctx) + 固定开销。例：8B Q4_K_M 4K ctx ≈ 5.98GB。"""
    return round(
        weights_gb(params_b, quant, bits) + kv_cache_gb(params_b, context_length) + FIXED_OVERHEAD_GB,
        2,
    )


def infer_params_b_from_file_gb(file_size_gb: float, quant: Optional[str] = None) -> float:
    """只有文件体积时反推参数量（默认按 Q4_K_M），仅用于选 KV 档位。"""
    per_b = quant_bits(quant) / 8.0
    if per_b <= 0:
        return UNKNOWN_PARAMS_B
    return max(0.1, float(file_size_gb or 0) / per_b)


def estimate_from_file_gb(
    file_size_gb: float,
    params_b: Optional[float] = None,
    context_length: int = DEFAULT_CONTEXT_LENGTH,
) -> float:
    """已知文件体积时的真源需求：文件体积（即量化权重）+ KV + 固定开销。

    与参数量口径对同一模型结论一致：8B Q4 文件约 4.7GB →
    4.7 + 0.6 + 0.65 = 5.95GB ≈ estimate_vram_gb(8, 'Q4_K_M') 的 5.98GB。
    """
    p = float(params_b) if params_b else infer_params_b_from_file_gb(file_size_gb)
    return round(float(file_size_gb or 0) + kv_cache_gb(p, context_length) + FIXED_OVERHEAD_GB, 2)


def estimate_from_file_bytes(
    file_size_bytes: float,
    params_b: Optional[float] = None,
    context_length: int = DEFAULT_CONTEXT_LENGTH,
) -> float:
    return estimate_from_file_gb(float(file_size_bytes or 0) / (1024 ** 3), params_b, context_length)


def available_vram_gb(total_vram_gb: float) -> float:
    """总显存 → 模型可用显存（扣统一 OS 预留）。"""
    return max(0.0, float(total_vram_gb or 0) - OS_RESERVE_GB)


def available_ram_gb(total_ram_gb: float) -> float:
    return max(0.0, float(total_ram_gb or 0) - RAM_RESERVE_GB)


def fits_in_available(required_gb: float, available_gb: float) -> bool:
    return float(required_gb) <= max(0.0, float(available_gb or 0))


def fits_total(required_gb: float, total_vram_gb: float) -> bool:
    """入选门槛：需求 ≤ 总显存 − OS 预留。"""
    return fits_in_available(required_gb, available_vram_gb(total_vram_gb))


def fits_free(required_gb: float, free_vram_gb: float) -> bool:
    """fits 判定：free 须为 effective_free（已扣 OS 预留）或等价可用量，需求 ≤ free。

    与 fits_total 同口径：fits_total(req, T) == fits_free(req, T - OS_RESERVE_GB)。
    """
    return fits_in_available(required_gb, free_vram_gb)


def runtime_reserve_gb(
    params_b: Optional[float] = None,
    context_length: int = DEFAULT_CONTEXT_LENGTH,
    file_size_gb: Optional[float] = None,
) -> float:
    """运行时层卸载预算预留 = KV(ctx) + 固定开销（与真源需求的非权重部分一致）。"""
    if params_b:
        p = float(params_b)
    elif file_size_gb:
        p = infer_params_b_from_file_gb(file_size_gb)
    else:
        p = UNKNOWN_PARAMS_B
    return round(kv_cache_gb(p, context_length) + FIXED_OVERHEAD_GB, 2)


# Llama-4-Scout 是 MoE：17B 为激活参数，总量 109B，显存按总量算（不得按 17B）
_SCOUT_TOTAL_PARAMS_B = 109.0
_PARAMS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b(?![a-z])", re.IGNORECASE)
_QUANT_RE = re.compile(
    r"(ud-q4_k_xl|q[2-8](?:_k(?:_[sml])?|_0)?|iq[1-4][a-z0-9_]*|f16|bf16|fp16)",
    re.IGNORECASE,
)


def parse_params_b(model_name: str) -> Optional[float]:
    """从模型名解析总参数量（B）。MoE 取总量档（30B-A3B→30、26B-A4B→26），
    版本号不误判（qwen3.5-9b→9、llama3.2:1b→1），Scout 按总量 109。解析不到返回 None。"""
    name = str(model_name or "")
    lowered = name.lower()
    if "scout" in lowered and "17b" in lowered.replace("-", "").replace("_", ""):
        return _SCOUT_TOTAL_PARAMS_B
    values = [float(v) for v in _PARAMS_RE.findall(name)]
    values = [v for v in values if 0 < v <= 1000]
    return max(values) if values else None


def parse_quant(model_name: str) -> str:
    """从模型名解析量化档，解析不到按默认 Q4_K_M。"""
    match = _QUANT_RE.search(str(model_name or ""))
    if not match:
        return DEFAULT_QUANT
    quant = match.group(1).upper()
    return quant if quant in QUANT_BITS else DEFAULT_QUANT


def estimate_from_name(
    model_name: str,
    context_length: int = DEFAULT_CONTEXT_LENGTH,
) -> float:
    """按名字估需求（群聊预检/降级链用）：解析参数量+量化走真源，
    解析不到参数量时按 UNKNOWN_PARAMS_B 保守兜底，不再名字分桶。"""
    params_b = parse_params_b(model_name) or UNKNOWN_PARAMS_B
    return estimate_vram_gb(params_b, parse_quant(model_name), context_length)
