"""
模型架构自动检测引擎 + 参数预设模板
支持: Safetensors header / HuggingFace model_index.json / Civitai hash 查表
"""

import json
import struct
import os
import logging
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

# ============================================================
# 一、架构预设注册表 (Preset Registry)
# ============================================================

ARCHITECTURE_PRESETS: Dict[str, Dict[str, Any]] = {
    # ---- Flux 系列 ----
    "flux_dev": {
        "label": "FLUX.1 [dev]",
        "type": "image",
        "defaults": {
            "steps": 28,
            "guidance_scale": 3.5,
            "shift": 3.0,
            "width": 1024,
            "height": 1024,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 28,  "min": 10,  "max": 50,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 3.5, "min": 1.0, "max": 10.0,"step": 0.1,"label": "提示词引导度 (CFG)"},
            "shift":            {"type": "float",   "default": 3.0, "min": 0.0, "max": 10.0,"step": 0.1,"label": "Shift", "visible": False},
            "width":            {"type": "integer", "default": 1024,"min": 256, "max": 2048,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 1024,"min": 256, "max": 2048,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["FlowMatchEulerDiscreteScheduler"],
        "notes": "Flow-Match 调度；CFG 3.5 附近最佳",
    },
    "flux_schnell": {
        "label": "FLUX.1 [schnell]",
        "type": "image",
        "defaults": {
            "steps": 4,
            "guidance_scale": 1.0,
            "width": 1024,
            "height": 1024,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 4,   "min": 1,   "max": 8,   "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 1.0, "min": 1.0, "max": 3.0, "step": 0.1,"label": "提示词引导度 (CFG)", "visible": False},
            "width":            {"type": "integer", "default": 1024,"min": 256, "max": 2048,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 1024,"min": 256, "max": 2048,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["FlowMatchEulerDiscreteScheduler"],
        "notes": "蒸馏模型，步数 >8 或 CFG >3 会崩图",
    },

    # ---- SDXL 系列 ----
    "sdxl_base": {
        "label": "SDXL Base",
        "type": "image",
        "defaults": {
            "steps": 30,
            "guidance_scale": 7.0,
            "width": 1024,
            "height": 1024,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 30,  "min": 15,  "max": 50,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 7.0, "min": 1.0, "max": 15.0,"step": 0.5,"label": "提示词引导度 (CFG)"},
            "width":            {"type": "integer", "default": 1024,"min": 512, "max": 2048,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 1024,"min": 512, "max": 2048,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["EulerA", "DPM++ 2M Karras", "DPM++ SDE Karras"],
        "notes": "Euler a / DPM++ 2M Karras 为常用调度器",
    },
    "sdxl_turbo": {
        "label": "SDXL Turbo / Lightning",
        "type": "image",
        "defaults": {
            "steps": 6,
            "guidance_scale": 1.5,
            "width": 1024,
            "height": 1024,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 6,   "min": 1,   "max": 10,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 1.5, "min": 1.0, "max": 3.0, "step": 0.1,"label": "提示词引导度 (CFG)"},
            "width":            {"type": "integer", "default": 1024,"min": 512, "max": 2048,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 1024,"min": 512, "max": 2048,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["EulerA", "LCM"],
        "notes": "快速模型，低 CFG；LCM 调度可进一步提速",
    },

    # ---- SD 1.5 ----
    "sd_1_5": {
        "label": "Stable Diffusion 1.5",
        "type": "image",
        "defaults": {
            "steps": 20,
            "guidance_scale": 7.5,
            "width": 512,
            "height": 512,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 20,  "min": 10,  "max": 40,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 7.5, "min": 1.0, "max": 15.0,"step": 0.5,"label": "提示词引导度 (CFG)"},
            "width":            {"type": "integer", "default": 512, "min": 256, "max": 1024,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 512, "min": 256, "max": 1024,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["EulerA", "DDIM", "PNDM", "DPM++ 2M Karras"],
        "notes": "经典扩散模型",
    },

    # ---- 视频模型 ----
    "wan_video_2_1": {
        "label": "Wan2.1 Video",
        "type": "video",
        "defaults": {
            "steps": 30,
            "guidance_scale": 5.0,
            "fps": 16,
            "num_frames": 81,
            "width": 832,
            "height": 480,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 30,  "min": 20,  "max": 50,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 5.0, "min": 1.0, "max": 9.0, "step": 0.5,"label": "提示词引导度 (CFG)"},
            "fps":              {"type": "integer", "default": 16,  "min": 8,   "max": 30,  "step": 1,  "label": "帧率 (FPS)"},
            "num_frames":       {"type": "integer", "default": 81,  "min": 17,  "max": 145, "step": 4,  "label": "帧数"},
            "width":            {"type": "integer", "default": 832, "min": 256, "max": 1280,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 480, "min": 256, "max": 1280,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["FlowMatchEulerDiscreteScheduler"],
        "notes": "视频模型，fps/帧数为必填项",
    },
    "cogvideox": {
        "label": "CogVideoX",
        "type": "video",
        "defaults": {
            "steps": 50,
            "guidance_scale": 6.0,
            "fps": 8,
            "num_frames": 49,
            "width": 720,
            "height": 480,
        },
        "schema": {
            "steps":            {"type": "integer", "default": 50,  "min": 20,  "max": 80,  "step": 1,  "label": "生成步数 (Steps)"},
            "guidance_scale":   {"type": "float",   "default": 6.0, "min": 1.0, "max": 12.0,"step": 0.5,"label": "提示词引导度 (CFG)"},
            "fps":              {"type": "integer", "default": 8,   "min": 4,   "max": 24,  "step": 1,  "label": "帧率 (FPS)"},
            "num_frames":       {"type": "integer", "default": 49,  "min": 17,  "max": 145, "step": 2,  "label": "帧数"},
            "width":            {"type": "integer", "default": 720, "min": 256, "max": 1280,"step": 64, "label": "宽度"},
            "height":           {"type": "integer", "default": 480, "min": 256, "max": 1280,"step": 64, "label": "高度"},
        },
        "scheduler_options": ["CogVideoX-DDIM"],
        "notes": "CogVideoX 视频生成模型",
    },
}

# ============================================================
# 二、Safetensors Header 指纹检测
# ============================================================

def detect_from_safetensors(file_path: str) -> Optional[str]:
    """读取 safetensors 文件头 (前 8 + header_size 字节)，按 key 指纹返回架构 ID"""
    try:
        with open(file_path, "rb") as f:
            raw = f.read(8)
            if len(raw) < 8:
                return None
            header_size = struct.unpack("<Q", raw)[0]
            if header_size > 100 * 1024 * 1024:  # sanity: >100MB header 不合理
                return None
            header_bytes = f.read(header_size)
            if len(header_bytes) < header_size:
                return None
        header_json = json.loads(header_bytes.decode("utf-8"))
        keys = list(header_json.keys())

        # Flux 特征
        if any("double_blocks." in k for k in keys):
            if any("guidance_in." in k for k in keys):
                return "flux_dev"
            return "flux_schnell"
        # SDXL 特征
        if any("conditioner.embedders.1.model.transformer." in k for k in keys):
            return "sdxl_base"
        # Wan Video 特征
        if any("model.diffusion_model.joint_blocks" in k for k in keys):
            return "wan_video_2_1"
        # CogVideoX 特征
        if any("transformer.h." in k for k in keys) and any("final_layer" in k for k in keys):
            return "cogvideox"
        # SD 1.5 / 2.x 特征
        if any("model.diffusion_model.input_blocks" in k for k in keys):
            return "sd_1_5"
    except Exception as e:
        logger.debug(f"detect_from_safetensors failed: {e}")
    return None


# ============================================================
# 三、HuggingFace model_index.json 检测
# ============================================================

def detect_from_model_index(model_index_path: str) -> Optional[str]:
    """读取 HuggingFace Diffusers 的 model_index.json，按 _class_name 识别架构"""
    try:
        with open(model_index_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        cls_name = data.get("_class_name", "")

        if cls_name == "FluxPipeline":
            # 区分 Dev vs Schnell
            transformer_cfg = data.get("transformer", [None, None])
            if isinstance(transformer_cfg, list) and len(transformer_cfg) >= 2:
                cfg_path = os.path.join(
                    os.path.dirname(model_index_path),
                    transformer_cfg[1] if isinstance(transformer_cfg[1], str) else "",
                    "config.json",
                )
                if os.path.exists(cfg_path):
                    with open(cfg_path, "r", encoding="utf-8") as cf:
                        tcfg = json.load(cf)
                    if tcfg.get("guidance_embeds", False):
                        return "flux_dev"
                    return "flux_schnell"
            return "flux_dev"  # 保守默认

        if cls_name in ("StableDiffusionXLPipeline", "StableDiffusionXLImg2ImgPipeline"):
            return "sdxl_base"
        if cls_name in ("StableDiffusionPipeline", "StableDiffusionImg2ImgPipeline"):
            return "sd_1_5"
        if cls_name in ("WanPipeline", "WanImageToVideoPipeline"):
            return "wan_video_2_1"
        if cls_name in ("CogVideoXPipeline", "CogVideoXImageToVideoPipeline"):
            return "cogvideox"
    except Exception as e:
        logger.debug(f"detect_from_model_index failed: {e}")
    return None


# ============================================================
# 四、按模型文件路径自动检测 (统一入口)
# ============================================================

def detect_architecture(model_path: str) -> Optional[str]:
    """
    根据本地路径自动检测模型架构:
    1. 若为目录 → 查 model_index.json (Diffusers 格式)
    2. 若为 .safetensors 文件 → 读 header 指纹
    3. 若为 .ckpt 文件 → 同样尝试 safetensors header (部分 ckpt 也带 json header)
    返回架构 ID (如 'flux_dev') 或 None
    """
    if not model_path or not os.path.exists(model_path):
        return None

    if os.path.isdir(model_path):
        idx = os.path.join(model_path, "model_index.json")
        if os.path.exists(idx):
            return detect_from_model_index(idx)
        # 也检查子目录中的 config.json
        for sub in ("transformer", "unet", "vae"):
            cfg = os.path.join(model_path, sub, "config.json")
            if os.path.exists(cfg):
                try:
                    with open(cfg, "r", encoding="utf-8") as f:
                        cfg_data = json.load(f)
                    cls = cfg_data.get("_class_name", "")
                    if "Flux" in cls:
                        if cfg_data.get("guidance_embeds", False):
                            return "flux_dev"
                        return "flux_schnell"
                    if "SDXL" in cls or "StableDiffusionXL" in cls:
                        return "sdxl_base"
                    if "Wan" in cls:
                        return "wan_video_2_1"
                    if "CogVideoX" in cls:
                        return "cogvideox"
                except Exception as exc:
                    logger.debug("[model_architecture] Suppressed: %s", exc)
        return None

    if model_path.endswith((".safetensors", ".ckpt", ".pt", ".bin")):
        return detect_from_safetensors(model_path)

    return None


# ============================================================
# 五、对外 API: 获取架构预设
# ============================================================

def get_preset_for_architecture(arch_id: str) -> Optional[Dict[str, Any]]:
    """按架构 ID 返回完整预设 (含 schema + defaults + notes)"""
    return ARCHITECTURE_PRESETS.get(arch_id)


def list_architectures() -> List[Dict[str, Any]]:
    """列出所有已注册的架构预设（供前端下拉选项用）"""
    result = []
    for arch_id, preset in ARCHITECTURE_PRESETS.items():
        result.append({
            "id": arch_id,
            "label": preset["label"],
            "type": preset["type"],
            "notes": preset.get("notes", ""),
        })
    return result
