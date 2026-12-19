"""
模型清单管理器
支持在线同步 + 本地离线兜底 + 动态算力自适应过滤。
"""

import json
import logging
from pathlib import Path
from typing import Dict, List

import httpx

from app.core.paths import DATA_DIR, ROOT_DIR
from app.services import vram_estimate as _vram

logger = logging.getLogger(__name__)

MANIFEST_URL = "https://raw.githubusercontent.com/pearbestfood/model-registry/main/models-registry.json"
LOCAL_CACHE_FILE = DATA_DIR / "models-registry-cache.json"
LOCAL_DEFAULT_FILE = ROOT_DIR / "app" / "data" / "models-registry-default.json"


def _local_default_file() -> Path:
    """离线默认模型清单候选链（D-05）：打包态 spec collect_data_files('app')
    落 _internal/app/data/，旧口径 ROOT_DIR/app/data 在打包态指 exe 同级
    app/data（不存在），离线首跑清单恒空。_MEIPASS 优先，源码态回旧口径。"""
    import sys

    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "app" / "data" / "models-registry-default.json")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal" / "app" / "data" / "models-registry-default.json")
    candidates.append(LOCAL_DEFAULT_FILE)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


async def get_latest_model_registry() -> Dict:
    """
    非阻塞获取模型清单：先尝试在线同步，失败则自动读取本地缓存，无缓存则使用打包默认。
    """
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(MANIFEST_URL)
            if response.status_code == 200:
                data = response.json()
                LOCAL_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                with open(LOCAL_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                logger.info("[模型清单] 在线同步成功")
                return data
    except Exception as e:
        logger.debug(f"[模型清单] 在线同步失败（正常降级）: {e}")

    if LOCAL_CACHE_FILE.exists():
        try:
            with open(LOCAL_CACHE_FILE, "r", encoding="utf-8") as f:
                logger.info("[模型清单] 使用本地缓存")
                return json.load(f)
        except Exception as exc:
            logger.debug("[model_registry] Suppressed: %s", exc)

    _default_file = _local_default_file()
    if _default_file.exists():
        try:
            with open(_default_file, "r", encoding="utf-8") as f:
                logger.info("[模型清单] 使用本地默认清单")
                return json.load(f)
        except Exception as exc:
            logger.debug("[model_registry] Suppressed: %s", exc)

    return {"version": "fallback", "registry": []}


def estimate_vram_gb(
    params_b: float,
    bits: int = 4,
    quant: str = None,
    context_length: int = _vram.DEFAULT_CONTEXT_LENGTH,
) -> float:
    """
    估算模型运行所需显存 (GB)，走 vram_estimate 真源：
    需求 = 权重 + KV Cache(ctx) + 固定开销。
    bits 为名义量化档（4 = Q4_K_M），也可直接传 quant 量化名。

    示例: 8B Q4_K_M 4K ctx ≈ 5.98 GB（与推荐/预算器/群聊同口径）。
    """
    return _vram.estimate_vram_gb(params_b, quant=quant, context_length=context_length, bits=bits)


def match_models_to_hardware(
    registry: Dict,
    ram_gb: float,
    vram_gb: float,
) -> List[Dict]:
    """
    动态算力自适应过滤：
    遍历模型大库，用数学公式估算每个模型所需显存，与本地配置实时比对。

    三种状态:
      - perfect: 显存完全装得下，GPU 100% 加速
      - standard: 显存不够但 RAM 够，CPU+GPU 混合推理
      - overloaded: 硬件不足，不推荐
    """
    results = []
    registry_list = registry.get("registry", [])

    for model in registry_list:
        params_b = model.get("params_b", 0)
        # 按条目声明的量化档估（缺省 Q4_K_M），不再写死 bits=4
        required_vram = estimate_vram_gb(params_b, quant=model.get("quantization") or "Q4_K_M")

        status = "overloaded"
        reason = ""

        # 入选门槛与 fits 同口径：需求 ≤ 总显存 − OS 预留
        if _vram.fits_total(required_vram, vram_gb):
            status = "perfect"
            reason = f"完美适配您的 {vram_gb}GB 显存！模型将全部加载到独立显卡中，推理速度极快。"
        elif _vram.available_ram_gb(ram_gb) >= required_vram:
            status = "standard"
            reason = f"显存不足以全量装载（需 {required_vram}GB），将使用 CPU+GPU 混合推理，速度稍慢但可顺畅运行。"
        else:
            continue  # 硬件不足，直接跳过不推荐

        results.append({
            "name": model["name"],
            "ollama_tag": model.get("ollama_tag", ""),
            "category": model.get("category", ""),
            "tag_type": model.get("tag_type", "writing"),
            "params_b": params_b,
            "quantization": model.get("quantization", "Q4_K_M"),
            "command": model.get("command", ""),
            "download_url": model.get("download_url", ""),
            "repo_path": model.get("repo_path", ""),
            "reason": model.get("reason", ""),
            "required_vram_gb": required_vram,
            "status": status,
            "reason_fit": reason,
        })

    # perfect 在前，standard 在后；同级按参数量升序
    results.sort(key=lambda x: (0 if x["status"] == "perfect" else 1, x["params_b"]))

    return results
