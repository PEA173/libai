"""
GPU 显存检测与模型自动选择引擎

功能：
1. 实时检测 GPU 型号、总显存、已用显存、可用显存
2. 根据任务类型 + 可用显存，自动选择最优本地模型（五级渐进降级）
3. 支持 nvidia-smi / torch.cuda / ollama /ps 多源探测
"""

import os
import sys
import time
import subprocess
import logging
import threading
from typing import Dict, Optional, Tuple, List

logger = logging.getLogger(__name__)

# ========== 五级模型降级链 ==========
# 按显存需求从大到小排列，自动选择能装入当前显存的最大模型
MODEL_CHAIN: Dict[str, List[Dict]] = {
    "chat": [
        {"name": "qwen2.5-7b-instruct", "vram_gb": 4.8, "tag": "对话(7B)"},
        {"name": "qwen2.5-3b-instruct", "vram_gb": 2.1, "tag": "对话(3B)"},
        {"name": "qwen2.5-1.5b-instruct", "vram_gb": 1.2, "tag": "对话(1.5B)"},
        {"name": "qwen2.5-0.5b-instruct", "vram_gb": 0.5, "tag": "对话(0.5B)"},
    ],
    "writing": [
        {"name": "qwen2.5-7b-instruct", "vram_gb": 4.8, "tag": "极速续写(7B)"},
        {"name": "qwen2.5-3b-instruct", "vram_gb": 2.1, "tag": "轻量续写(3B)"},
        {"name": "qwen2.5-1.5b-instruct", "vram_gb": 1.2, "tag": "极速草稿(1.5B)"},
        {"name": "qwen2.5-0.5b-instruct", "vram_gb": 0.5, "tag": "极速响应(0.5B)"},
    ],
    "analysis": [
        {"name": "glm-4-9b-chat-1m", "vram_gb": 5.8, "tag": "深度分析(9B)"},
        {"name": "qwen2.5-7b-instruct", "vram_gb": 4.8, "tag": "标准分析(7B)"},
        {"name": "qwen2.5-3b-instruct", "vram_gb": 2.1, "tag": "轻量分析(3B)"},
        {"name": "qwen2.5-1.5b-instruct", "vram_gb": 1.2, "tag": "快速分析(1.5B)"},
    ],
    "learning": [
        {"name": "glm-4-9b-chat-1m", "vram_gb": 5.8, "tag": "百万上下文(9B)"},
        {"name": "qwen2.5-7b-instruct", "vram_gb": 4.8, "tag": "标准学习(7B)"},
        {"name": "minicpm3-4b", "vram_gb": 2.6, "tag": "轻量学习(4B)"},
        {"name": "qwen2.5-3b-instruct", "vram_gb": 2.1, "tag": "快速学习(3B)"},
    ],
    "market_radar": [
        {"name": "qwen2.5-7b-instruct", "vram_gb": 4.8, "tag": "深度扫榜(7B)"},
        {"name": "qwen2.5-3b-instruct", "vram_gb": 2.1, "tag": "标准扫榜(3B)"},
        {"name": "qwen2.5-1.5b-instruct", "vram_gb": 1.2, "tag": "快速扫榜(1.5B)"},
    ],
}

# 上下文窗口额外显存开销估算 (GB per 1K tokens)
CTX_OVERHEAD_PER_1K_TOKENS = 0.2

# GPU 显存预留（系统 + 桌面占用）
VRAM_RESERVED_GB = 1.5


class GPUInfo:
    """GPU 信息数据类"""
    def __init__(self):
        self.name: str = "Unknown"
        self.total_vram_gb: float = 0.0
        self.used_vram_gb: float = 0.0
        self.free_vram_gb: float = 0.0
        self.driver_version: str = ""
        self.cuda_version: str = ""


def detect_gpu_via_nvidia_smi() -> Optional[GPUInfo]:
    """通过 nvidia-smi 检测 GPU 信息（最可靠）"""
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,driver_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=creationflags,
        )
        if result.returncode != 0:
            return None

        parts = result.stdout.strip().split(",")
        if len(parts) < 5:
            return None

        info = GPUInfo()
        info.name = parts[0].strip()
        total_mb = float(parts[1].strip())
        free_mb = float(parts[3].strip())
        info.total_vram_gb = round(total_mb / 1024, 1)
        # nvidia-smi 的 memory.used 字段不包含 Ollama 通过 mmap 加载的模型显存，
        # 因此用 total - free 计算实际占用更准确
        info.used_vram_gb = round((total_mb - free_mb) / 1024, 1)
        info.free_vram_gb = round(free_mb / 1024, 1)
        info.driver_version = parts[4].strip()
        return info
    except Exception as e:
        logger.debug(f"nvidia-smi 检测失败: {e}")
        return None


def detect_compute_capability() -> Optional[Tuple[int, int]]:
    """
    探测当前 GPU 的 CUDA Compute Capability（如 GTX 1060 → (6, 1)）。

    用途：推理引擎的算子能力门控。Ollama 的 Flash Attention 要求
    compute capability >= 7.0（Volta 及之后），Pascal/SM6.x 上开启无效甚至退化；
    据此决定是否注入 OLLAMA_FLASH_ATTENTION / llama-server --flash-attn。

    Returns:
        (major, minor)；探测失败或无 NVIDIA GPU 时返回 None（调用方按"不支持"处理）。
    """
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
            creationflags=creationflags,
        )
        if result.returncode != 0:
            return None
        first = result.stdout.strip().splitlines()[0].strip() if result.stdout.strip() else ""
        if "." not in first:
            return None
        major_s, minor_s = first.split(".", 1)
        return int(major_s), int(minor_s)
    except Exception as e:
        logger.debug(f"compute capability 探测失败: {e}")
        return None


def supports_flash_attention(min_major: int = 7) -> bool:
    """
    当前 GPU 是否满足 Flash Attention 所需的架构门控（默认 SM >= 7.0）。

    探测失败时返回 False —— 保守策略：宁可不开，也不要在老卡上引入
    不可预期的 kernel 退化或启动失败。
    """
    cap = detect_compute_capability()
    if cap is None:
        return False
    return cap[0] >= min_major


def detect_gpu_via_torch() -> Optional[GPUInfo]:
    """通过 PyTorch CUDA 检测 GPU 信息（备选）"""
    try:
        import torch
        if not torch.cuda.is_available():
            return None

        info = GPUInfo()
        info.name = torch.cuda.get_device_name(0)
        total = torch.cuda.get_device_properties(0).total_mem / (1024 ** 3)
        free = torch.cuda.mem_get_info(0)[0] / (1024 ** 3)
        info.total_vram_gb = round(total, 1)
        info.free_vram_gb = round(free, 1)
        info.used_vram_gb = round(total - free, 1)
        info.cuda_version = torch.version.cuda or ""
        return info
    except Exception as e:
        logger.debug(f"torch.cuda 检测失败: {e}")
        return None


def detect_gpu() -> GPUInfo:
    """
    多源 GPU 检测：nvidia-smi → torch.cuda → 兜底
    返回可用显存信息
    """
    info = detect_gpu_via_nvidia_smi()
    if info:
        return info

    info = detect_gpu_via_torch()
    if info:
        return info

    # 兜底：无 GPU 或检测失败
    info = GPUInfo()
    info.name = "No GPU detected"
    info.total_vram_gb = 0.0
    info.free_vram_gb = 0.0
    return info


def get_effective_free_vram(gpu_info: GPUInfo) -> float:
    """计算有效可用显存（扣除系统预留）"""
    return max(0.0, gpu_info.free_vram_gb - VRAM_RESERVED_GB)


def select_best_model(
    task_type: str,
    max_tokens: int = 2000,
    gpu_info: Optional[GPUInfo] = None,
    registered_models: Optional[List[str]] = None,
) -> Tuple[str, str]:
    """
    根据任务类型和可用显存，自动选择最优本地模型。

    策略：
    1. 优先从预定义降级链中匹配已注册模型
    2. 如果预定义链中没有匹配的已注册模型，尝试从已注册模型中按大小选择

    Args:
        task_type: 任务类型 (writing/analysis/learning/market_radar/chat)
        max_tokens: 预期输出 token 数
        gpu_info: GPU 信息（None 则自动检测）
        registered_models: 已注册的 Ollama 模型列表（None 则跳过可用性检查）

    Returns:
        (model_name, tier_description)
        如果无可用本地模型，返回 ("", "无可用本地模型")
    """
    if gpu_info is None:
        gpu_info = detect_gpu()

    free_vram = get_effective_free_vram(gpu_info)
    ctx_overhead = (max_tokens / 1024) * CTX_OVERHEAD_PER_1K_TOKENS

    chain = MODEL_CHAIN.get(task_type, MODEL_CHAIN.get("chat", MODEL_CHAIN["writing"]))

    # 策略1：从预定义降级链中匹配已注册模型
    for tier in chain:
        required = tier["vram_gb"] + ctx_overhead
        if required <= free_vram:
            if registered_models is not None:
                import re
                tier_norm = re.sub(r'[^a-z0-9]', '', tier["name"].lower())
                found = any(
                    re.sub(r'[^a-z0-9]', '', m.split(":")[0].lower()) == tier_norm
                    for m in registered_models
                )
                if not found:
                    continue
            return tier["name"], tier["tag"]

    # 策略2：预定义链无匹配，从已注册模型中按模型大小（参数量）降级选择
    if registered_models:
        # 模型大小估算：基于模型名中的参数量标识
        import re
        model_sizes = []
        for m in registered_models:
            name = m.split(":")[0] if ":" in m else m
            name_lower = name.lower()
            # 估算参数量
            params_b = 0
            vram_est = 0
            if "0.5b" in name_lower:
                params_b = 0.5
                vram_est = 0.5
            elif "1.5b" in name_lower or "1.6b" in name_lower:
                params_b = 1.5
                vram_est = 1.2
            elif "3b" in name_lower:
                params_b = 3
                vram_est = 2.1
            elif "e4b" in name_lower or "a4b" in name_lower:
                # MoE 模型：E4B=4B 有效参数，A4B=4B 活跃参数
                params_b = 4
                vram_est = 3.0
            elif "4b" in name_lower:
                params_b = 4
                vram_est = 2.6
            elif "7b" in name_lower:
                params_b = 7
                vram_est = 4.8
            elif "8b" in name_lower:
                params_b = 8
                vram_est = 5.5
            elif "9b" in name_lower:
                params_b = 9
                vram_est = 5.8
            elif "14b" in name_lower:
                params_b = 14
                vram_est = 9.0
            elif "26b" in name_lower or "27b" in name_lower:
                params_b = 26
                vram_est = 16.0
            elif "32b" in name_lower:
                params_b = 32
                vram_est = 20.0
            elif "70b" in name_lower or "72b" in name_lower:
                params_b = 70
                vram_est = 40.0
            else:
                # 未知大小，保守估计 7B
                params_b = 7
                vram_est = 5.0

            model_sizes.append((name, params_b, vram_est))

        # 按参数量从大到小排序，选能装入显存的最大模型
        model_sizes.sort(key=lambda x: x[1], reverse=True)
        for name, params_b, vram_est in model_sizes:
            if vram_est + ctx_overhead <= free_vram:
                return name, f"已注册模型({params_b}B)"

    # 五级全部失败：尝试 CPU 推理
    return "", "显存不足，需使用云端模型或 CPU 推理"


def get_vram_status_bar() -> Dict:
    """
    返回前端可用的显存状态信息。
    用于在 ModelStatusIndicator 或设置页面展示显存水位。

    合并 nvidia-smi GPU 显存数据 + Ollama 模型实际占用（含系统内存 mmap）。
    """
    gpu = detect_gpu()

    # 获取 Ollama 模型占用信息
    ollama_model_name = None
    ollama_model_size_gb = 0.0
    ollama_model_vram_gb = 0.0
    # 服务在线与是否有模型驻留是两个状态；/api/ps 返回空 models 仍说明 Ollama 在线。
    ollama_service_online = False
    try:
        import httpx, json
        # 1. 获取 Ollama 运行中的模型（/api/ps）
        # PHASE 5-F：endpoint 来自统一 Runtime 配置，禁止硬编码
        try:
            from app.core.llm_helper import get_runtime_base_url
            ollama_base = get_runtime_base_url("ollama").rstrip("/")
        except Exception:
            ollama_base = "http://127.0.0.1:11434"
        try:
            with httpx.Client(timeout=3.0, trust_env=False) as _hc:
                resp = _hc.get(f"{ollama_base}/api/ps")
            if resp.status_code == 200:
                ollama_service_online = True
                ps_data = resp.json()
                for m in ps_data.get("models", []):
                    ollama_model_name = m.get("name", "")
                    # size_vram: GPU 显存占用 (bytes)
                    if m.get("size_vram", 0) > 0:
                        ollama_model_vram_gb = m["size_vram"] / (1024**3)
                    # size: 模型总大小 (bytes)
                    if m.get("size", 0) > 0:
                        ollama_model_size_gb = m["size"] / (1024**3)
                    break
        except Exception as exc:
            logger.debug("[VRAMDetector] Suppressed: %s", exc)

        # 2. 如果 Ollama ps 未返回模型信息，从 model_config 获取 GGUF 文件大小
        if not ollama_model_name or ollama_model_size_gb == 0:
            try:
                from app.core.paths import model_config_path
                _cfg_path = model_config_path()
                if _cfg_path.exists():
                    with open(_cfg_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                    local_models = cfg.get("local_models", [])
                    # 从 WorkerPool 获取当前活跃模型
                    try:
                        from app.core.model_worker_pool import get_worker_pool
                        pool = get_worker_pool()
                        if pool.active_model:
                            ollama_model_name = pool.active_model
                    except Exception as exc:
                        logger.debug("[VRAMDetector] Suppressed: %s", exc)
                    # 查找 GGUF 文件大小
                    for lm in local_models:
                        if ollama_model_name and lm.get("name") == ollama_model_name:
                            gguf_path = lm.get("path", "")
                            if gguf_path and os.path.exists(gguf_path):
                                ollama_model_size_gb = os.path.getsize(gguf_path) / (1024**3)
                            break
            except Exception as exc:
                logger.debug("[VRAMDetector] Suppressed: %s", exc)
    except Exception as exc:
        logger.debug("[VRAMDetector] Suppressed: %s", exc)

    # 计算实际 GPU 显存占用（nvidia-smi 的 total - free）
    gpu_used = gpu.used_vram_gb
    # 如果 Ollama 模型有 GPU 显存占用且 nvidia-smi 没反映出来，补充
    if ollama_model_vram_gb > 0 and ollama_model_vram_gb > gpu_used:
        gpu_used = ollama_model_vram_gb

    # 总资源占用 = GPU 显存占用 + 模型系统内存占用（模型总大小 - GPU 部分）
    model_sys_ram_gb = max(0, ollama_model_size_gb - ollama_model_vram_gb)
    total_used_gb = gpu_used + (ollama_model_size_gb if ollama_model_size_gb > 0 else 0)

    effective_free = get_effective_free_vram(gpu)

    if gpu.total_vram_gb == 0:
        level = "none"
        color = "gray"
        text = "未检测到 GPU"
    elif effective_free < 1.0:
        level = "critical"
        color = "red"
        text = f"显存严重不足 (模型可用上限 {effective_free:.1f}GB)"
    elif effective_free < 3.0:
        level = "low"
        color = "orange"
        text = f"显存较低 (模型可用上限 {effective_free:.1f}GB)"
    elif effective_free < 6.0:
        level = "medium"
        color = "blue"
        text = f"显存充足 (模型可用上限 {effective_free:.1f}GB)"
    else:
        level = "high"
        color = "green"
        text = f"显存充裕 (模型可用上限 {effective_free:.1f}GB)"

    return {
        "gpu_name": gpu.name,
        "total_vram_gb": gpu.total_vram_gb,
        "used_vram_gb": round(gpu_used, 1),
        "free_vram_gb": gpu.free_vram_gb,
        "effective_free_vram_gb": round(effective_free, 1),
        "level": level,
        "color": color,
        "text": text,
        "driver_version": gpu.driver_version,
        "cuda_version": gpu.cuda_version,
        # 服务连接状态独立于模型推理状态：闲置时 inference_mode=idle，但服务仍可能在线。
        "ollama_service_online": ollama_service_online,
        # 模型占用信息
        "model_name": ollama_model_name,
        "model_size_gb": round(ollama_model_size_gb, 1),
        "model_vram_gb": round(ollama_model_vram_gb, 1),
        "model_sys_ram_gb": round(model_sys_ram_gb, 1),
        "total_used_gb": round(total_used_gb, 1),
        # 推理模式
        "inference_mode": "gpu" if ollama_model_vram_gb > 0 else ("cpu" if ollama_model_size_gb > 0 else "idle"),
        "has_gpu": gpu.total_vram_gb > 0,
    }


# ---------- 带 TTL 缓存的显存状态 ----------
#
# `get_vram_status_bar()` 要起 `nvidia-smi` 子进程、再同步 HTTP 问一次 Ollama，
# 单次 200ms 起、Ollama 卡住时能到秒级 —— 全是**阻塞调用**。它被 `/api/health/vram-status`
# 直接跑在事件循环里，而前端有多个组件在轮询这个接口，于是每次轮询都把推帧的
# `screencastFrameAck` 一起堵住，实测把帧率从 60 拽到 20 上下（滚动时更惨）。
#
# 两道保险，缺一不可：
#   1. 调用方用 `asyncio.to_thread` 把它挪出事件循环（见 api/health.py）；
#   2. 这里加 2s TTL + 单飞（同一时刻只让一个线程真去算），把并发轮询合并成一次。
_VRAM_STATUS_TTL = 2.0
_VRAM_STATUS_CACHE: Optional[Dict] = None
_VRAM_STATUS_TS = 0.0
_VRAM_STATUS_LOCK = threading.Lock()


def get_vram_status_bar_cached(ttl: float = _VRAM_STATUS_TTL) -> Dict:
    """`get_vram_status_bar()` 的缓存版。线程安全，供 `asyncio.to_thread` 调用。

    双检锁：命中缓存直接返回；未命中才拿锁，拿锁后**再查一次**缓存（等锁期间
    可能已被别的线程算好），仍然过期才算 —— 避免 N 个并发请求同时起 N 个
    nvidia-smi 子进程。
    """
    global _VRAM_STATUS_CACHE, _VRAM_STATUS_TS

    cached = _VRAM_STATUS_CACHE
    if cached is not None and (time.monotonic() - _VRAM_STATUS_TS) < ttl:
        return cached

    with _VRAM_STATUS_LOCK:
        if _VRAM_STATUS_CACHE is not None and (time.monotonic() - _VRAM_STATUS_TS) < ttl:
            return _VRAM_STATUS_CACHE
        data = get_vram_status_bar()
        _VRAM_STATUS_CACHE = data
        _VRAM_STATUS_TS = time.monotonic()
        return data

# ============================================================================
# llama-server GPU 层卸载估算（-ngl 按显存算，不再写死 999）
# ============================================================================
#
# 估算链：
#   可用显存   = get_effective_free_vram(detect_gpu())（拿不到 → 0 → 纯 CPU）
#   单层显存   ≈ 模型文件字节数 × 量化权重字节占比 / 总层数(block_count)
#   预留       = GPU_LAYERS_RESERVE_GB（KV cache + 计算缓冲）
#   offload    = clamp(floor((可用显存 − 预留) / 单层显存), 0, 总层数)
#
# 为什么单层要乘「量化权重字节占比」：GGUF 里除了重复的分块权重，
# 还有 token_embd / output_norm / output 这些**不分层**的张量，
# 它们不会随 -ngl 上卡，按文件总量 / 层数会系统性高估单层占用。
# 主流 7B 级模型这部分占 7%~10%（Q4 下更小），故默认取 0.9；
# 这是估算常数，不是测量值 —— 因此估算路径一律标 estimated=True。

GB = 1024 ** 3

# KV cache / 计算缓冲预留（GB）
GPU_LAYERS_RESERVE_GB = 0.5
# 模型信息读不到时的回退层数（llama.cpp 会自行截断到真实层数）
GPU_LAYERS_FALLBACK = 999
# 分块权重字节占整个 GGUF 文件的比例
PER_LAYER_WEIGHT_SHARE = 0.9
# 配置里出现这个「全层卸载」旧哨兵值时，视为未指定 → 走显存估算
GPU_LAYERS_LEGACY_ALL = 999

# GGUF 文件类型（general.file_type）→ 每权重比特数，仅用于日志/参数量粗估
GGUF_FILE_TYPE_BITS = {
    0: 32.0,   # ALL_F32
    1: 16.0,   # MOSTLY_F16
    2: 4.5,    # MOSTLY_Q4_0
    3: 5.0,    # MOSTLY_Q4_1
    7: 8.5,    # MOSTLY_Q8_0
    8: 5.5,    # MOSTLY_Q5_0
    9: 6.0,    # MOSTLY_Q5_1
    10: 2.6,   # MOSTLY_Q2_K
    11: 3.4,   # MOSTLY_Q3_K_S
    12: 3.9,   # MOSTLY_Q3_K_M
    13: 4.3,   # MOSTLY_Q3_K_L
    14: 4.6,   # MOSTLY_Q4_K_S
    15: 4.8,   # MOSTLY_Q4_K_M
    16: 5.6,   # MOSTLY_Q5_K_S
    17: 5.7,   # MOSTLY_Q5_K_M
    18: 6.6,   # MOSTLY_Q6_K
}

# GGUF 元数据值类型 → struct 格式（8/9 = string/array 单独处理）
_GGUF_FIXED = {
    0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i",
    6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d",
}
_GGUF_VALUE_STRING = 8
_GGUF_VALUE_ARRAY = 9
# 单个数组最多跳过的元素数：tokenizer 词表约 15 万项，超过这个数就不再解析，
# 直接回退（宁可 estimated 回退，也不在大文件上卡住启动）
_GGUF_MAX_ARRAY_ELEMENTS = 300000


def _gguf_read_len(fh, long_len: bool) -> int:
    """读 GGUF 字符串/数组长度（v2/v3 是 u64，v1 是 u32）。"""
    import struct

    raw = fh.read(8 if long_len else 4)
    if len(raw) != (8 if long_len else 4):
        raise ValueError("GGUF 头截断：长度字段读不全")
    return int(struct.unpack("<Q" if long_len else "<I", raw)[0])


def _gguf_read_value(fh, value_type: int, long_len: bool):
    """读一个元数据值。定长类型返回值，string 返回值，array 跳过并返回 None。"""
    import struct

    if value_type in _GGUF_FIXED:
        fmt = _GGUF_FIXED[value_type]
        size = struct.calcsize(fmt)
        raw = fh.read(size)
        if len(raw) != size:
            raise ValueError("GGUF 头截断：元数据值读不全")
        return struct.unpack(fmt, raw)[0]
    if value_type == _GGUF_VALUE_STRING:
        n = _gguf_read_len(fh, long_len)
        raw = fh.read(n)
        if len(raw) != n:
            raise ValueError("GGUF 头截断：字符串值读不全")
        return raw.decode("utf-8", "ignore")
    if value_type == _GGUF_VALUE_ARRAY:
        elem_type = struct.unpack("<I", fh.read(4))[0]
        count = _gguf_read_len(fh, long_len)
        if count > _GGUF_MAX_ARRAY_ELEMENTS:
            raise ValueError(f"GGUF 数组过大（{count} 项），跳过解析")
        for _ in range(count):
            _gguf_read_value(fh, elem_type, long_len)
        return None
    raise ValueError(f"未知的 GGUF 元数据类型: {value_type}")


def parse_gguf_header(fh) -> Dict:
    """从 GGUF 流里解析 block_count / file_type / architecture（只读 KV 头，不碰张量）。

    入参是**已打开的二进制流**（文件或 io.BytesIO），方便单测喂合成头。
    解析失败抛 ValueError（调用方 read_gguf_layer_meta 负责降级 + 告警）。
    """
    import struct

    magic = fh.read(4)
    if magic != b"GGUF":
        raise ValueError("不是 GGUF 文件（magic 不匹配）")
    version = struct.unpack("<I", fh.read(4))[0]
    if version not in (2, 3):
        raise ValueError(f"不支持的 GGUF 版本: {version}（仅解析 v2/v3）")
    long_len = True
    tensor_count = struct.unpack("<Q", fh.read(8))[0]
    kv_count = struct.unpack("<Q", fh.read(8))[0]

    meta: Dict = {
        "version": version,
        "tensor_count": tensor_count,
        "architecture": "",
        "block_count": 0,
        "file_type": -1,
        "bits_per_weight": 0.0,
    }
    for _ in range(kv_count):
        key_len = _gguf_read_len(fh, long_len)
        key = fh.read(key_len).decode("utf-8", "ignore")
        value_type = struct.unpack("<I", fh.read(4))[0]
        value = _gguf_read_value(fh, value_type, long_len)
        if key == "general.architecture" and isinstance(value, str):
            meta["architecture"] = value
        elif key == "general.file_type" and isinstance(value, int):
            meta["file_type"] = int(value)
        elif key.endswith(".block_count") and isinstance(value, int) and value > 0:
            meta["block_count"] = int(value)
    meta["bits_per_weight"] = GGUF_FILE_TYPE_BITS.get(int(meta["file_type"]), 0.0)
    return meta


def read_gguf_layer_meta(model_path: str) -> Dict:
    """读 GGUF 头拿层数/量化信息；读不到返回 {}（调用方走回退并标注 estimated）。"""
    if not model_path or not os.path.isfile(model_path):
        return {}
    try:
        with open(model_path, "rb") as fh:
            meta = parse_gguf_header(fh)
        meta["file_size_bytes"] = os.path.getsize(model_path)
        return meta
    except Exception as e:
        logger.warning(f"[GPU层估算] GGUF 头解析失败 {model_path}: {e}")
        return {}


# 经验值：7B Q4_K_M 的 GGUF 约 4.4GB / 28 层 ≈ 0.157GB 每层（含非分块张量）
GGUF_BYTES_PER_LAYER_ESTIMATE = 0.157


def guess_block_count_from_size(model_bytes: int) -> int:
    """按文件大小粗估层数（GGUF 头读不到时的降级路径，纯函数）。

    只参与「单层占用 / 可用显存」这个**比值**：小模型的估值偏小，clamp 后仍是
    全层（正确）；大模型的估值偏差在 5% 内，不影响该上多少层的判断。
    """
    if int(model_bytes or 0) <= 0:
        return 0
    return max(1, int(round((int(model_bytes) / GB) / GGUF_BYTES_PER_LAYER_ESTIMATE)))


def estimate_gpu_layers(
    available_vram_gb: float,
    model_bytes: int,
    block_count: int,
    weight_share: float = PER_LAYER_WEIGHT_SHARE,
    reserve_gb: float = GPU_LAYERS_RESERVE_GB,
    fallback_layers: int = GPU_LAYERS_FALLBACK,
) -> Dict:
    """按显存估算可卸载层数（**纯函数**：不探测硬件、不读文件，便于单测）。

    Args:
        available_vram_gb: 有效可用显存（get_effective_free_vram 的结果，拿不到传 0）
        model_bytes: 模型文件字节数（<=0 视为模型信息缺失）
        block_count: GGUF 里的总层数（<=0 视为模型信息缺失）
        weight_share: 分块权重字节占文件比例
        reserve_gb: KV cache / 计算缓冲预留
        fallback_layers: 模型信息缺失时的回退层数

    Returns:
        {"offloaded": int, "total": int, "estimated": bool, "per_layer_gb": float,
         "budget_gb": float, "source": "estimate" | "no_gpu" | "fallback"}
    """
    total = int(block_count or 0)
    vram = max(0.0, float(available_vram_gb or 0.0))
    reserve = max(0.0, float(reserve_gb))
    budget = vram - reserve

    if total <= 0 or int(model_bytes or 0) <= 0:
        return {
            "offloaded": int(fallback_layers),
            "total": int(fallback_layers),
            "estimated": True,
            "per_layer_gb": 0.0,
            "budget_gb": round(budget, 2),
            "source": "fallback",
        }

    per_layer_gb = (int(model_bytes) / GB) * float(weight_share) / total
    if per_layer_gb <= 0:
        return {
            "offloaded": int(fallback_layers),
            "total": total,
            "estimated": True,
            "per_layer_gb": 0.0,
            "budget_gb": round(budget, 2),
            "source": "fallback",
        }

    if vram <= 0:
        return {
            "offloaded": 0,
            "total": total,
            "estimated": True,
            "per_layer_gb": round(per_layer_gb, 3),
            "budget_gb": 0.0,
            "source": "no_gpu",
        }

    if budget <= 0:
        offloaded = 0
    else:
        offloaded = int(budget // per_layer_gb)
    offloaded = max(0, min(offloaded, total))

    return {
        "offloaded": offloaded,
        "total": total,
        "estimated": True,
        "per_layer_gb": round(per_layer_gb, 3),
        "budget_gb": round(budget, 2),
        "source": "estimate",
    }

