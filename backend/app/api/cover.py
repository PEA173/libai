"""
封面创作 V2 API — Cover Engine
架构：novel_info → AI Cover Director → CoverConcept ×4 → StyleAnalysis → Prompt Builder → text2img → pure illustration

V2 设计原则：
  1. 本地 sd-server 始终走 text-to-image（参考图仅用于 StyleAnalysis/CompositionAnalysis 提取）；
     云端支持图生图的通道在提供参考图且 reference_weight >= 0.5 时可选 img2img，失败自动回退 text2img
  2. CoverConcept 的每个字段独立驱动生成，不合并为单一 prompt 字符串
  3. AI 不生成中文文字，全部由前端 Canvas 叠加
  4. 生成历史持久化概念与参数，支持按作品隔离与参数回填

四种创作模式（对齐批准设计）：
  Mode 1: full_creation     — 全新创作：AI Director → 4 concepts → select → text2img
  Mode 2: style_reference   — 风格参考：ref_image → StyleAnalysis → Concept → text2img
  Mode 3: comp_reference    — 构图参考：ref_image → CompositionAnalysis → Concept → text2img
  Mode 4: style_and_comp    — 风格+构图：ref_image → Style+Comp Analysis → Concept → text2img

API 端点：
  POST /cover/director          — AI Cover Director（4 个 CoverConcept）
  POST /cover/analyze-style     — 参考图视觉风格+构图分析
  POST /cover/generate-v2       — V2 生成（concept/style/comp → pure illustration, NO reference image）
  POST /cover/generate          — V1 兼容端点
  POST /cover/generate-prompt   — V1 兼容端点
  GET  /cover/records           — 生成记录
  POST /cover/records           — 保存记录
  DELETE /cover/records/{id}    — 删除记录
  DELETE /cover/records         — 清空记录
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional, List, Literal
from enum import Enum
import base64
import io
import json
import os
from pathlib import Path
import re
import time
import uuid
import logging

import httpx
from app.core.prompt_registry import get_prompt
from app.data.cover_platform_presets import (
    COVER_EXPORT_SPECS,
    FREE_COMMERCIAL_FONT_REGISTRY,
    PLATFORM_GROUPS,
    PLATFORM_STYLE_PRESETS as STYLE_PRESETS,
    resolve_platform_style_preset,
)

logger = logging.getLogger(__name__)


# T-451 的「卡在哪一步」放进响应头 X-Cover-Failure-Kind，正文保持一句中性人话。
# T-463 时这标记到不了浏览器：main.py 的全局 HTTPException 拦截器重建响应体时没转交
# exc.headers，于是只能在本模块用 APIRoute 子类自建响应绕过。
# T-465 把根因修在拦截器上（headers 原样转交），此处的绕行已删除：现在 raise
# _cover_failure(...) 就够了，响应头、状态码、正文形状都由全局那一层统一给出。


router = APIRouter(prefix="/cover", tags=["封面创作"])


# 风格样张落盘目录（T-233/T-245：用软件自己的生图模型出的真图，一预设一张）
STYLE_PRESET_PREVIEW_DIR = Path(__file__).resolve().parents[3] / "ui-frontend" / "public" / "style-presets"
# 小于这个体积的文件只可能是损坏/占位产物，不算真样张。
STYLE_PRESET_PREVIEW_MIN_BYTES = 10 * 1024


def style_preset_thumbnail(preset_id: str) -> str:
    """预设样张的静态 URL（兼容开发源码目录与正式打包 dist 目录）。

    只有文件真实存在**且**大于 10KB 才给 URL——否则返回空串，前端回退色卡占位。
    这里绝不给"猜出来的"路径：死链会让卡片显示破图，比没有样张更糟。
    """
    if not preset_id or "/" in preset_id or "\\" in preset_id or ".." in preset_id:
        return ""
    candidates = [STYLE_PRESET_PREVIEW_DIR / f"{preset_id}.png"]
    try:
        from app.core.remote_web import resolve_dist_dir

        dist_dir = resolve_dist_dir()
        if dist_dir:
            candidates.append(dist_dir / "style-presets" / f"{preset_id}.png")
    except Exception as exc:
        logger.debug("[CoverStyle] resolve_dist_dir 检查跳过: %s", exc)

    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > STYLE_PRESET_PREVIEW_MIN_BYTES:
                return f"/style-presets/{preset_id}.png"
        except OSError as exc:
            logger.warning(f"[CoverStyle] 样张状态读取失败 {path.name}: {exc}")
    return ""


@router.get("/style-presets")
async def list_cover_style_presets():
    """可供前端直接渲染的六大平台分组封面风格预设（38套内置 + 用户自定义训练）。"""
    def _row(key: str, val: dict) -> dict:
        return {**val, "id": key, "thumbnail": style_preset_thumbnail(key)}

    presets = [_row(key, val) for key, val in STYLE_PRESETS.items()]
    presets += [_row(key, val) for key, val in _load_custom_style_presets().items()]
    return {
        "code": 0,
        "data": presets,
        "platform_groups": list(PLATFORM_GROUPS.values()),
        # 7 平台导出规格全表（含无风格预设组的 17K/纵横）；数值与前端注册表逐值一致（批2D）
        "export_specs": list(COVER_EXPORT_SPECS.values()),
        "font_registry": list(FREE_COMMERCIAL_FONT_REGISTRY.values()),
    }


# ==================== V2 数据模型 ====================

class CreationMode(str, Enum):
    """创作模式（对齐批准设计）"""
    FULL_CREATION = "full_creation"         # Mode 1: 全新创作
    STYLE_REFERENCE = "style_reference"     # Mode 2: 风格参考
    COMP_REFERENCE = "comp_reference"       # Mode 3: 构图参考
    STYLE_AND_COMP = "style_and_comp"       # Mode 4: 风格+构图


class ConceptType(str, Enum):
    """概念方案类型"""
    CHARACTER = "character"   # 以人物为主
    SCENE = "scene"           # 以场景为主
    CONFLICT = "conflict"     # 以冲突/对峙为主
    CONCEPT = "concept"       # 以抽象概念为主


class StyleData(BaseModel):
    """从参考图提取的视觉风格数据"""
    color_palette: List[str] = Field(default_factory=list, description="主色调色板 ['#hex']")
    mood: str = Field("", description="情绪氛围")
    lighting: str = Field("", description="光照类型")
    texture: str = Field("", description="纹理质感/艺术方向")
    composition: str = Field("", description="构图类型")
    visual_density: str = Field("", description="视觉密度 (dense/sparse/balanced)")
    style_keywords: List[str] = Field(default_factory=list, description="风格关键词列表")
    art_direction: str = Field("", description="艺术方向 (realistic/painterly/illustration/photographic)")
    raw_analysis: str = Field("", description="LLM 原始分析文本")


class CompositionData(BaseModel):
    """画面构成数据"""
    focal_subject: str = Field("", description="视觉焦点主体")
    character_desc: str = Field("", description="参考图中的人物/服装/姿态描述")
    scene_desc: str = Field("", description="参考图中的场景/地点/天气描述")
    subject_area: str = Field("", description="主体区域 (center/top-third/bottom-third)")
    shot_type: str = Field("", description="景别 (close-up/medium/full/wide)")
    foreground_elements: List[str] = Field(default_factory=list, description="前景元素列表")
    background_desc: str = Field("", description="背景描述")
    negative_space: str = Field("", description="留白区域描述")
    visual_hierarchy: str = Field("", description="视觉层级描述")
    camera_angle: str = Field("", description="镜头角度/透视 (eye-level/low-angle/bird-eye/dutch)")
    depth_of_field: str = Field("shallow", description="景深 (shallow/deep/middle)")
    atmosphere: str = Field("", description="整体氛围")


class CoverConcept(BaseModel):
    """
    封面视觉概念（AI Director 输出 ×4）
    每个字段独立驱动 Prompt Builder，不合并为单一字符串。
    """
    concept_id: str = Field(..., description="概念唯一 ID")
    concept_type: ConceptType = Field(..., description="概念类型")
    title: str = Field(..., description="概念标题（中文，用于 UI 展示）")

    # 核心视觉字段（每个都独立进入 Prompt Builder）
    visual_story: str = Field("", description="视觉故事（一句话描述画面在讲什么故事，英文）")
    subject: str = Field("", description="主体描述（画面核心主体，英文）")
    character: str = Field("", description="人物描述（主角外貌/服装/姿态，英文）")
    environment: str = Field("", description="环境描述（场景/背景/天气/时间，英文）")
    action: str = Field("", description="动作/张力（画面中的动态元素，英文）")
    composition: str = Field("", description="构图描述（画面布局/焦点/留白，英文）")
    camera: str = Field("", description="镜头语言（景别/角度/透视，英文）")
    focal_point: str = Field("", description="视觉焦点（画面最吸引眼球的位置，英文）")

    # 色彩与光影
    color_palette: List[str] = Field(default_factory=list, description="主色调 ['#hex1', '#hex2', '#hex3']")
    lighting: str = Field("", description="光照方案（如 rim light, golden hour, dramatic side light）")

    # 情绪与氛围
    mood: str = Field("", description="情绪氛围（如 epic, mysterious, tense, dreamy）")

    # 负面约束
    negative_constraints: str = Field("", description="该方案特定的负面约束（英文，如 no text, no watermark）")

    # UI 展示字段
    key_elements: List[str] = Field(default_factory=list, description="关键视觉元素列表")
    rationale: str = Field("", description="设计理由（中文，用于 UI 展示）")


class DirectorRequest(BaseModel):
    """AI Cover Director 请求"""
    novel_id: Optional[str] = Field(None, description="作品 ID（与 incubation 二选一）")
    gender: Literal["male", "female", "neutral"] = Field("neutral", description="目标读者性别")
    num_concepts: int = Field(4, ge=1, le=6, description="生成概念数量")
    model_id: Optional[str] = Field(None, description="用于Director的模型 ID")
    incubation: Optional[dict] = Field(
        None,
        description="孵化蓝图信息（title/category/genres/tags/intro/channel），传入时免查 novels 表，供孵化中心「书名与简介」阶段使用",
    )


class DirectorResponse(BaseModel):
    """AI Cover Director 响应"""
    novel_title: str = Field("", description="作品标题")
    genre: str = Field("", description="作品类型")
    synopsis: str = Field("", description="作品简介（截取前300字）")
    concepts: List[CoverConcept] = Field(..., description="4 个视觉概念")


class StyleAnalysisRequest(BaseModel):
    """参考图视觉风格+构图分析请求"""
    reference_image: str = Field(..., description="参考图: dataURL(base64) 或远程 URL")
    analyze_style: bool = Field(True, description="是否分析视觉风格")
    analyze_composition: bool = Field(True, description="是否分析构图")
    model_id: Optional[str] = Field(None, description="用于分析的模型 ID（必须是声明了 vision 的模型）")
    # T-255：color_stats = 用户显式点「按色彩估算风格」，只做像素统计，绝不冒充模型看图。
    mode: Literal["vision", "color_stats"] = Field("vision", description="分析方式：vision（模型看图）/ color_stats（色彩统计）")


class StyleAnalysisResponse(BaseModel):
    """参考图视觉风格+构图分析响应"""
    style: StyleData
    composition: CompositionData
    raw_analysis: str = Field("", description="LLM 原始分析文本")
    source: Literal["vision", "color_stats"] = Field("vision", description="实际分析来源")
    actual_model: str = Field("", description="实际参与分析的模型 ID（链路不换模型，如实回填）")


class GenerateV2Request(BaseModel):
    """V2 封面生成请求（禁止携带 reference image）"""
    concept: CoverConcept = Field(..., description="视觉概念（必须通过 CoverConcept 驱动生成）")
    style: Optional[StyleData] = Field(None, description="风格数据（从 analyze-style 获取）")
    composition: Optional[CompositionData] = Field(None, description="构图数据（从 analyze-style 获取）")
    creation_mode: CreationMode = Field(CreationMode.FULL_CREATION, description="创作模式")
    width: int = Field(1080, ge=64, le=4096, description="图片宽度")
    height: int = Field(1440, ge=64, le=4096, description="图片高度")
    quality: str = Field("standard", description="生成质量 (standard/high)")
    model_id: Optional[str] = Field(None, description="生图模型 ID")
    novel_id: Optional[str] = Field(None, description="关联作品 ID")
    negative_prompt: Optional[str] = Field(None, description="自定义负面提示词（可选覆盖）")
    style_preset: Optional[str] = Field(None, description="风格预设 id（见 /cover/style-presets）")
    style_strength: float = Field(0.8, ge=0.0, le=1.0, description="风格强度 0-1")
    reference_weight: float = Field(0.75, ge=0.0, le=1.0, description="参考图权重：人物/背景/场景约束强度")
    reference_image: Optional[str] = Field(None, description="构图参考图（高权重时用于 img2img；dataURL/URL）")
    style_reference_image: Optional[str] = Field(None, description="风格参考图（与构图参考分开；img2img 时一并传入）")
    title: Optional[str] = Field(None, description="小说书名（生成后叠加到封面）")
    author: Optional[str] = Field(None, description="作者名（生成后叠加到封面）")
    label: Optional[str] = Field(None, description="书名角标/标签（生成后叠加到封面）")
    seed: Optional[int] = Field(None, ge=0, le=2_147_483_647, description="固定种子（模型支持时）")
    # 批4-14：标题位置/竖排/目标平台进 prompt 组装（负空间与画幅按排版，不写死 top/3:4）
    title_position: Optional[Literal["top", "center", "bottom"]] = Field(None, description="标题位置")
    vertical_title: bool = Field(False, description="竖排标题")
    target_platforms: Optional[List[str]] = Field(None, description="目标平台 id 列表")


class GenerateV2Response(BaseModel):
    """V2 封面生成响应"""
    image_url: str
    concept_id: str
    concept_type: str
    prompt_used: str
    # 同一批参数确定性拼出的中文对照（不调 LLM）；空串表示这次没给中文
    prompt_used_zh: str = ""
    negative_prompt_used: str
    # 该通道是否真的支持负向约束；False 时 negative_prompt_used 必为空串
    negative_supported: bool = True
    engine: str
    created_at: float
    # 可选参数回显一律「真发到上游才回显」：
    #   seed —— 只有真的随请求发出且没被上游丢弃时才回显，否则 None + seed_ignored=True；
    #   quality —— 只有通道把它翻译成上游入参（sdwebui 的 steps）时才回显，否则空串 + True；
    #   style_preset —— 只有该 id 真查得到且强度 > 0（进了 prompt）时才回显，否则 None + False。
    seed: Optional[int] = None
    seed_ignored: bool = False
    quality_used: str = ""
    quality_ignored: bool = False
    style_preset: Optional[str] = None
    style_preset_applied: bool = False
    # 真实来源（只可能是本次实际调用的自家模型，不存在第三方兜底）
    provider: str = ""
    model_id: Optional[str] = None
    # P1-2：生成后标题安全区轻量亮度/杂乱度检测（辅助前端自动调暗压底或提示重生成）
    title_zone_check: Optional[dict] = None
    # 后端自动落库的 cover_records 主键（前端拿到后无需再 POST /records，避免重复记录）
    record_id: Optional[str] = None


# ==================== 通用常量与工具 ====================

V2_QUALITY_PREFIX = (
    "masterpiece, best quality, highly detailed, professional book cover, "
    "sharp focus, dramatic lighting, vibrant colors, "
)

DEFAULT_NEGATIVE_PROMPT_DEFAULT = (
"lowres, bad anatomy, bad hands, text, error, missing fingers, "
    "extra digit, fewer digits, cropped, worst quality, low quality, "
    "normal quality, jpeg artifacts, signature, watermark, username, blurry, "
    "ugly, deformed, disfigured, mutation, mutated, extra limbs, "
    "bad proportions, malformed limbs, missing arms, missing legs, "
    "extra arms, extra legs, fused fingers, too many fingers, long neck, "
    "double image, multilated, poorly drawn face, poorly drawn hands"
)

CONCEPT_RATIO_MAP = {
    "character": {"width": 1080, "height": 1440},
    "scene": {"width": 1440, "height": 1080},
    "conflict": {"width": 1080, "height": 1440},
    "concept": {"width": 1080, "height": 1080},
}

# 风格预设定义已迁移至 app.data.cover_platform_presets（六大平台组 · 38 套预设），顶部以 STYLE_PRESETS 导出。

_OPENAI_IMAGE_PROVIDERS = (
    "openai", "openrouter", "custom", "openai_compatible", "deepseek",
    "zhipu", "kimi", "doubao", "qianwen", "nvidia", "mimo", "meituan",
    "baichuan", "minimax", "moonshot", "wenxin", "hunyuan", "spark",
    "stepfun", "01-ai", "groq", "mistral", "cohere", "grok", "google",
    "anthropic", "llama_server", "agnes",
)


# ==================== V1 兼容模型 ====================

class CoverGenerateRequest(BaseModel):
    """V1 封面生成请求（向后兼容）"""
    engine: str = Field(..., pattern="^(text2img|img2img)$", description="生图引擎")
    prompt: Optional[str] = Field(
        None,
        max_length=2000,
        description="提示词；留空（不传）则按作品信息 + 风格预设自动生成",
    )
    negative_prompt: Optional[str] = Field(None, max_length=2000, description="负面提示词")
    quality: str = Field("standard", pattern="^(standard|high)$", description="生成质量")
    width: int = Field(1080, ge=64, le=4096, description="图片宽度")
    height: int = Field(1440, ge=64, le=4096, description="图片高度")
    model_id: Optional[str] = Field(None, description="生图模型 id")
    novel_id: Optional[str] = Field(None, description="关联作品 id")
    reference_image: Optional[str] = Field(None, description="图生图参考图")
    reference_images: Optional[List[str]] = Field(None, description="图生图多参考图列表")
    denoising_strength: Optional[float] = Field(0.65, ge=0.0, le=1.0, description="图生图变化程度")
    resize_mode: Optional[int] = Field(1, ge=0, le=3, description="图生图缩放模式")
    style_preset: Optional[str] = Field(None, description="风格预设 id")
    style_strength: float = Field(0.8, ge=0.0, le=1.0, description="风格强度 0-1")
    reference_weight: float = Field(0.75, ge=0.0, le=1.0, description="参考图权重")
    title: Optional[str] = Field(None, description="书名（生成后叠加）")
    author: Optional[str] = Field(None, description="作者名（生成后叠加）")
    seed: Optional[int] = Field(None, ge=0, le=2_147_483_647, description="固定种子")
    title_position: Optional[Literal["top", "center", "bottom"]] = Field(None, description="标题位置")
    vertical_title: bool = Field(False, description="竖排标题")
    target_platforms: Optional[List[str]] = Field(None, description="目标平台 id 列表")


class CoverPromptRequest(BaseModel):
    """V1 封面提示词生成请求"""
    novel_id: str = Field(..., description="作品 ID")


class CoverRecordCreate(BaseModel):
    """封面创作记录"""
    novel_id: Optional[str] = ""
    engine: str = "text2img"
    image_url: str
    prompt: str = ""
    negative_prompt: Optional[str] = ""
    model_id: Optional[str] = ""
    model_name: Optional[str] = ""
    quality: Optional[str] = "standard"
    width: Optional[int] = 768
    height: Optional[int] = 1024
    ratio: Optional[str] = "3:4"
    concept_id: Optional[str] = ""
    concept_type: Optional[str] = ""
    concept_title: Optional[str] = ""
    creation_mode: Optional[str] = ""
    seed: Optional[int] = None
    style_preset: Optional[str] = ""
    title_text: Optional[str] = ""
    author_text: Optional[str] = ""
    label_text: Optional[str] = ""
    # 批4-17：恢复所需的排版状态
    subtitle_text: Optional[str] = ""
    seal_text: Optional[str] = ""
    text_baked: bool = False
    title_position: Optional[str] = ""
    vertical_layout: bool = False
    title_color: Optional[str] = ""
    label_bg_color: Optional[str] = ""
    label_fg_color: Optional[str] = ""
    author_color: Optional[str] = ""
    target_platforms: Optional[str] = ""
    font_id: Optional[str] = ""
    layout_override: Optional[str] = ""
    texture_preset: Optional[str] = ""


# ==================== 核心工具函数 ====================

def _resolve_model(model_id: Optional[str]) -> dict:
    """解析生图模型（支持云端生图模型与本机 sd-server 边车引擎）"""
    from app.core.llm_helper import load_model_config, is_image_model
    from app.core.sd_server_runtime import get_sd_runtime

    if model_id == "sd-server-local":
        rt = get_sd_runtime()
        st = rt.status()
        if not st.get("running"):
            raise HTTPException(status_code=400, detail="本地生图引擎尚未启动，请先在「本地推理引擎」页启动生图模型")
        return {
            "id": "sd-server-local",
            "provider": "sd_server",
            "name": f"本地生图 · {st.get('active_model_name') or 'sd-server'}",
            "capabilities": ["image"],
        }

    config = load_model_config()
    models = config.get("models", [])
    if model_id:
        model = next((m for m in models if m.get("id") == model_id), None)
        if not model:
            logger.warning(f"[封面] 请求的生图模型不存在: {model_id}")
            raise _cover_failure(404, kind=COVER_STEP_IMAGE_MODEL_MISSING)
    else:
        image_models = [m for m in models if is_image_model(m)]
        if not image_models:
            rt = get_sd_runtime()
            if rt.is_running():
                st = rt.status()
                return {
                    "id": "sd-server-local",
                    "provider": "sd_server",
                    "name": f"本地生图 · {st.get('active_model_name') or 'sd-server'}",
                    "capabilities": ["image"],
                }
            logger.warning("[封面] 当前没有可用的生图模型")
            raise _cover_failure(400, kind=COVER_STEP_NO_IMAGE_MODEL)
        model = image_models[0]
    if not is_image_model(model):
        logger.warning(f"[封面] 所选模型不是生图模型: {model.get('id')}")
        raise _cover_failure(400, kind=COVER_STEP_NO_IMAGE_MODEL)
    return model


def _extract_base64(data_url_or_b64: str) -> bytes:
    """从 dataURL 或纯 base64 提取图片字节"""
    s = data_url_or_b64.strip()
    if s.startswith("data:"):
        comma = s.find(",")
        if comma == -1:
            raise HTTPException(status_code=400, detail="参考图 dataURL 格式不正确")
        s = s[comma + 1:]
    try:
        return base64.b64decode(s)
    except Exception:
        raise HTTPException(status_code=400, detail="参考图 base64 解码失败")


async def _fetch_remote_image(url: str) -> bytes:
    """抓取远程参考图"""
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            resp = await client.get(url, headers={
                "Referer": "https://fanqienovel.com/",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            })
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail="参考图抓取失败")
            return resp.content
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"[封面] 参考图抓取失败: {e}")
        raise HTTPException(status_code=502, detail="参考图读取失败，请换一张再试")


async def _load_reference_image_bytes(ref: str) -> bytes:
    """统一加载参考图字节：支持远程 URL、代理 URL、本地封面缓存路径、上传路径、dataURL/base64。"""
    s = (ref or "").strip()
    if not s:
        raise HTTPException(status_code=400, detail="参考图数据为空")
    if s.startswith(("http://", "https://")):
        return await _fetch_remote_image(s)
    if s.startswith(("/api/v1/ranking/proxy-image", "/api/v1/ranking/cover-proxy", "/api/ranking/proxy-image", "/api/ranking/cover-proxy")):
        from urllib.parse import urlparse, parse_qs
        qs = parse_qs(urlparse(s).query)
        target_url = (qs.get("url") or [""])[0]
        if target_url.startswith(("http://", "https://")):
            return await _fetch_remote_image(target_url)
    if s.startswith(("/api/v1/ranking/cover/", "/api/ranking/cover/")):
        book_id = s.rsplit("/", 1)[-1].split("?", 1)[0]
        cover_path = Path(__file__).resolve().parent.parent.parent / "data" / "covers" / f"{book_id}.jpg"
        if cover_path.is_file():
            return cover_path.read_bytes()
    if s.startswith("/api/uploads/"):
        from app.core.config import settings
        rel = s[len("/api/uploads/"):].split("?", 1)[0]
        up_path = settings.data_path / "uploads" / rel
        if up_path.is_file():
            return up_path.read_bytes()
    return _extract_base64(s)


# 生图失败时对外的唯一说法：中性人话，不回显模型名/端点/堆栈。
NEUTRAL_COVER_FAILURE_MESSAGE = "封面生成暂时失败，请稍后再试"

#: T-451：失败「卡在哪一步」的机器可判标记。
#: 为什么走响应头而不是 detail：detail 是对外那句中性人话（界面文案纪律），
#: 把步骤塞进 detail 就等于把内部结构写进界面；响应头只给前端选文案用，不进正文。
COVER_FAILURE_KIND_HEADER = "X-Cover-Failure-Kind"

#: 步骤标记 → 界面那一句「哪一步不行」（前端按它选文案，见 views/cover/coverFailureCopy.ts）
COVER_STEP_NO_IMAGE_MODEL = "no_image_model"
COVER_STEP_IMAGE_MODEL_MISSING = "image_model_missing"
COVER_STEP_IMAGE_MODEL_NOT_READY = "image_model_not_configured"
COVER_STEP_PROVIDER_UNSUPPORTED = "image_provider_unsupported"
COVER_STEP_REFERENCE_UNUSABLE = "reference_image_unusable"
COVER_STEP_REQUEST_INVALID = "request_invalid"
COVER_STEP_UPSTREAM_FAILED = "upstream_failed"


def _classify_cover_failure(status_code: int, detail: str = "") -> str:
    """一次生成失败卡在哪一步（只按状态码 + 中性 detail 里的关键词判，不猜）。"""
    text = str(detail or "")
    if status_code == 404:
        return COVER_STEP_IMAGE_MODEL_MISSING
    if "baseUrl" in text or "未配置" in text:
        return COVER_STEP_IMAGE_MODEL_NOT_READY
    if "不支持" in text:
        return COVER_STEP_PROVIDER_UNSUPPORTED
    if "参考图" in text:
        return COVER_STEP_REFERENCE_UNUSABLE
    if status_code == 400:
        return COVER_STEP_REQUEST_INVALID
    return COVER_STEP_UPSTREAM_FAILED


def _cover_failure(status_code: int = 502, kind: str = "") -> HTTPException:
    """统一失败出口：4xx 保留状态码，其余一律 502，文案始终中性。

    T-451：多带一个机器可判的「卡在哪一步」（响应头），界面据此给
    「哪一步不行 + 下一步做什么」；正文照旧只有那一句中性人话。
    """
    code = status_code if 400 <= status_code < 500 else 502
    headers = {COVER_FAILURE_KIND_HEADER: kind} if kind else None
    return HTTPException(
        status_code=code, detail=NEUTRAL_COVER_FAILURE_MESSAGE, headers=headers
    )


# ===== T-255 / T-425：参考图「分析」链路的诚实失败出口 =====
# 按「用户能做什么」分类，每类一句中性说法；界面在它下面配一句可执行下一步（plainCopy）。
# 上游原文（端点 / 状态码 / httpx 文案）、堆栈只进日志。
ANALYZE_NO_VISION_MESSAGE = "当前没有能看图的模型，暂时无法分析参考图"
ANALYZE_MODEL_BLIND_MESSAGE = "这个模型看不了图片，请换一个"
# 四类上游失败：与 app/core/llm_helper.py 的 FAILURE_* 逐字一致（tests 有对齐断言）
ANALYZE_LOCAL_MODEL_DOWN_MESSAGE = "本机视觉模型没在运行"
ANALYZE_LOCAL_MODEL_WARMING_MESSAGE = "本机视觉模型还在加载"
ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE = "连不上分析用的模型服务"
ANALYZE_UPSTREAM_REJECTED_MESSAGE = "模型服务拒绝了这次分析"
ANALYZE_TIMEOUT_MESSAGE = "这次分析超时了"
# 上游活着、但回的东西没法用（空回复 / 非 JSON / 字段不合法）
ANALYZE_REPLY_UNUSABLE_MESSAGE = "模型回了看不清的内容"
# 色彩统计降级必须自报家门，不许冒充模型看图。
ANALYZE_COLOR_STATS_NOTICE = "这是按色彩统计估算的（未经模型看图）"
ANALYZE_ERROR_DETAILS = (
    ANALYZE_NO_VISION_MESSAGE,
    ANALYZE_MODEL_BLIND_MESSAGE,
    ANALYZE_LOCAL_MODEL_DOWN_MESSAGE,
    ANALYZE_LOCAL_MODEL_WARMING_MESSAGE,
    ANALYZE_UPSTREAM_UNREACHABLE_MESSAGE,
    ANALYZE_UPSTREAM_REJECTED_MESSAGE,
    ANALYZE_TIMEOUT_MESSAGE,
    ANALYZE_REPLY_UNUSABLE_MESSAGE,
)

# ===== T-282：参考图送视觉模型前的预算（只在本链路生效，不动全局默认）=====
# 实测（docs/T-282-analyze-style-性能与超时.md）：
#   · 本机 3B VL 模型生成约 1.3–4 token/秒，一次分析要输出 12+ 字段（200–300 token）；
#   · 原尺寸 1024×1024 参考图 prompt 侧 1396 token，3000×2000 更高；
#   · 全局 fallback 超时 120s 正好把这条链路掐死。
VISION_MAX_EDGE = 768
VISION_JPEG_QUALITY = 85
VISION_MAX_TOKENS = 700
VISION_TIMEOUT_SECONDS = 300.0

# 只输出 JSON、缺失字段写 null：不加这句，3B 模型会先复述一遍提示词再输出，
# 白白多烧 100–200 token（本机 1.3–4 token/秒 ⇒ 多等 30–60 秒）。
VISION_OUTPUT_DISCIPLINE = (
    "\n\nOutput ONLY that JSON object: no explanation, no markdown, no restating the prompt.\n"
    "Use null for any field you cannot determine, and keep every string under 20 words."
)

# 上游说「这个模型根本不看图」的几种常见说法：这一类比「连不上」更可操作（换模型）。
_BLIND_MARKERS = (
    "does not support image", "multimodal", "image_url", "image input",
    "invalid image", "does not accept image",
)


def _vision_capable_models(cfg: Optional[dict] = None) -> List[dict]:
    """声明了 vision 能力且启用的模型。没声明就是不能看图——不许猜、不许试。"""
    if cfg is None:
        from app.core.llm_helper import load_model_config
        cfg = load_model_config()
    out: List[dict] = []
    for m in (cfg.get("models") or []):
        if m.get("enabled", True) is False:
            continue
        if "vision" in (m.get("capabilities") or []):
            out.append(m)
    return out


def _analysis_failure_detail(exc: Exception, base_url: str = "") -> str:
    """把上游异常折叠成一句人话（URL/状态码/堆栈只进日志）。

    能看图的模型被上游否掉 ⇒ 换模型；其余交给 llm_helper 的统一分类
    （本机未启动 / 连不上 / 被拒 / 超时各有各的说法）。
    """
    text = str(exc).lower()
    if any(k in text for k in _BLIND_MARKERS):
        return ANALYZE_MODEL_BLIND_MESSAGE
    from app.core.llm_helper import classify_llm_failure
    return classify_llm_failure(exc, base_url)[1]


def _analysis_http_failure_detail(exc: Exception, base_url: str = "") -> str:
    """call_llm 抛出的 HTTPException 也要折成人话。

    鉴权缺失那条原本带模型名与环境变量名（「未找到 xxx 的 API Key，请配置 YYY」），
    优雅降级那条原本拼着上游原文 —— 两种都不许原样进界面。
    """
    detail = str(getattr(exc, "detail", "") or "")
    if detail.strip() in ANALYZE_ERROR_DETAILS:
        return detail.strip()
    return _analysis_failure_detail(Exception(detail), base_url)


async def _local_engine_state(base_url: str) -> str:
    """本机回环端点 ⇒ 读一次视觉引擎状态；非本机一律空串（不掺和别人的服务）。"""
    from app.core.llm_helper import is_loopback_url
    if not is_loopback_url(base_url):
        return ""
    try:
        from app.services import vision_engine
        return str((await vision_engine.get_manager().status()).get("state") or "")
    except Exception as exc:
        logger.warning(f"[StyleAnalysis] 本机引擎状态读取失败（按可调用处理）: {exc}")
        return ""


_MIME_BY_FORMAT = {
    "JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif",
}


def _prepare_vision_image(
    data: bytes,
    max_edge: int = VISION_MAX_EDGE,
    quality: int = VISION_JPEG_QUALITY,
) -> tuple:
    """把参考图缩到长边 ≤ max_edge 再送视觉模型（T-282）。

    返回 (bytes, mime, stats)，stats 只进日志。缩图只影响「送进去多大」，
    不影响「能不能分析」：解码失败就原样送回，交给模型/上游照旧判定。
    """
    from PIL import Image, ImageOps

    fmt = _detect_image_format(data)
    original_mime = _MIME_BY_FORMAT.get(fmt[0] if fmt else "", "image/png")
    try:
        with Image.open(io.BytesIO(data)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
            w, h = img.size
            scale = min(1.0, float(max_edge) / float(max(w, h) or 1))
            if scale < 1.0:
                img = img.resize(
                    (max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS
                )
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            out = buf.getvalue()
            stats = {
                "src": f"{w}x{h}",
                "out": f"{img.size[0]}x{img.size[1]}",
                "kb": round(len(out) / 1024, 1),
                "resized": scale < 1.0,
            }
        return out, "image/jpeg", stats
    except Exception as exc:  # noqa: BLE001 - 缩图失败不许连累「这张图能不能分析」
        logger.warning(f"[StyleAnalysis] 缩图失败，按原图送模型: {exc}")
        return data, original_mime, {
            "src": "unknown", "out": "original",
            "kb": round(len(data) / 1024, 1), "resized": False,
        }


def _detect_image_format(data: bytes) -> Optional[tuple]:
    """按魔数判定真实图片格式，返回 (format, ext)；不是图片返回 None。

    不信任扩展名/Content-Type：错误页、第三方兜底图都可能伪装成 .png。
    """
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("PNG", ".png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("JPEG", ".jpg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("WEBP", ".webp")
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ("GIF", ".gif")
    return None


# 单张封面产物的下限：小于这个体积基本是错误页/占位图，不是封面。
MIN_COVER_IMAGE_BYTES = 1024

# 生图重试次数：单轮失败只记日志继续下一轮，全部用尽才对外失败。
# 逐轮收紧的 prompt 上限 —— Agnes/部分兼容层对长 prompt 不稳定（None = 不截断）。
MAX_COVER_GENERATION_ATTEMPTS = 3
COVER_RETRY_PROMPT_LIMITS: tuple = (None, 1500, 1500)


def _invalid_generated_image_reason(data: Optional[bytes]) -> Optional[str]:
    """判定生图产物是否合格：空字节 / 过小 / 非图片魔数 一律算失败。

    返回失败原因（只进日志，绝不出现在对用户的文案里）；None 表示这张图合格。
    不信任 Content-Type 与扩展名：错误页、截断响应都可能伪装成图片。
    """
    if not data:
        return "空字节（0B）"
    if len(data) < MIN_COVER_IMAGE_BYTES:
        return f"过小文件（{len(data)}B < {MIN_COVER_IMAGE_BYTES}B）"
    if _detect_image_format(data) is None:
        return "非图片魔数"
    return None


def _save_image(img_bytes: bytes) -> str:
    """保存生成图片：扩展名按真实魔数取，绝不产出「叫 .png 的 JPEG」。"""
    from app.core.config import settings
    detected = _detect_image_format(img_bytes)
    if detected is None:
        raise ValueError("产物不是有效图片（魔数校验未通过）")
    _fmt, ext = detected
    save_dir = settings.data_path / "uploads" / "cover_generated"
    save_dir.mkdir(parents=True, exist_ok=True)
    filename = f"cover_{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    file_path = save_dir / filename
    with open(file_path, "wb") as f:
        f.write(img_bytes)
    return f"/api/uploads/cover_generated/{filename}"


def _compose_grid(images: List[bytes], cols: int = 2) -> bytes:
    """将多张参考图合成网格图"""
    import io
    from PIL import Image
    imgs = [Image.open(io.BytesIO(b)).convert("RGB") for b in images]
    w = max(i.width for i in imgs)
    h = max(i.height for i in imgs)
    imgs = [i.resize((w, h)) for i in imgs]
    rows = (len(imgs) + cols - 1) // cols
    grid = Image.new("RGB", (w * cols, h * rows), (255, 255, 255))
    for idx, im in enumerate(imgs):
        grid.paste(im, ((idx % cols) * w, (idx // cols) * h))
    buf = io.BytesIO()
    grid.save(buf, format="PNG")
    return buf.getvalue()


def _is_agnes_image_model(model: dict) -> bool:
    """判断是否为 Agnes 生图模型"""
    name = (model.get("modelId") or model.get("name") or "").lower()
    return "agnes-image" in name


def _v2_sends_negative(model: dict) -> bool:
    """V2 真正会把负向约束发给上游的通道：SD WebUI、本地 sd-server 与 Agnes。

    OpenAI 兼容图片接口没有负向提示词入参 —— 这类通道不许回显 negative_prompt_used，
    否则界面显示"用了负向约束"而实际没发，属于假装。
    """
    if model.get("provider") in ("sdwebui", "sd_server"):
        return True
    return _is_agnes_image_model(model)


def _check_cover_title_zone_legibility(data: bytes) -> Optional[dict]:
    """P1-2 轻量标题区可读性检测：分析顶部 6%~36% 标题安全区的平均亮度与杂乱度。"""
    if not data:
        return None
    try:
        from io import BytesIO
        from PIL import Image, ImageStat

        with Image.open(BytesIO(data)) as img:
            gray = img.convert("L")
            w, h = gray.size
            if w < 16 or h < 16:
                return None
            box = (int(w * 0.08), int(h * 0.06), max(int(w * 0.92), 1), max(int(h * 0.36), 1))
            crop = gray.crop(box)
            stat = ImageStat.Stat(crop)
            mean_luma = float(stat.mean[0]) if stat.mean else 0.0
            std_luma = float(stat.stddev[0]) if stat.stddev else 0.0

        if mean_luma > 165.0:
            legibility = "bright"
            hint = "顶部标题区偏亮，建议加深压暗遮罩或使用深色描边字效"
        elif std_luma > 68.0:
            legibility = "busy"
            hint = "顶部标题区细节较多，建议开启压暗遮罩或换一张构图更简洁的底图"
        else:
            legibility = "good"
            hint = "顶部标题区留白与明暗适中，适合直接叠字排版"

        return {
            "title_zone_luma": round(mean_luma, 1),
            "title_zone_std": round(std_luma, 1),
            "legibility": legibility,
            "suggest_scrim": bool(mean_luma > 150.0 or std_luma > 62.0),
            "hint": hint,
        }
    except Exception as exc:  # noqa: BLE001 - 辅助检测失败不阻断封面返回
        logger.debug("[封面质检] 标题区亮度检测跳过: %s", exc)
        return None


def _normalize_cover_image(data: bytes, width: int, height: int) -> bytes:
    """
    把生图模型返回的图片归一到用户请求的封面尺寸/比例。

    背景：agnes-image-2.5-flash 实测会忽略 size，512x512 请求返回 1024x1024；
    直接存会导致封面工坊 3:4 画布被方图撑坏。这里先按目标比例中心裁切，
    再缩放到目标尺寸；裁切保留中心构图（封面主体通常在中心）。
    """
    if not data or width <= 0 or height <= 0:
        return data
    try:
        from io import BytesIO
        from PIL import Image, ImageOps

        with Image.open(BytesIO(data)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
            # 只有「尺寸已匹配 + 本来就是 PNG」才原样透传；JPEG 即使尺寸正好也重编码成 PNG，
            # 否则磁盘上会出现「叫 .png 的 JPEG」，静态服务 MIME 也跟着错。
            detected = _detect_image_format(data)
            if img.width == width and img.height == height and detected and detected[0] == "PNG":
                return data
            target_ratio = width / height
            src_ratio = img.width / img.height
            if abs(src_ratio - target_ratio) > 0.01:
                if src_ratio > target_ratio:
                    new_w = max(1, round(img.height * target_ratio))
                    left = max(0, (img.width - new_w) // 2)
                    img = img.crop((left, 0, left + new_w, img.height))
                else:
                    new_h = max(1, round(img.width / target_ratio))
                    top = max(0, (img.height - new_h) // 2)
                    img = img.crop((0, top, img.width, top + new_h))
            if img.size != (width, height):
                img = img.resize((width, height), Image.LANCZOS)
            out = BytesIO()
            img.save(out, format="PNG", optimize=True)
            normalized = out.getvalue()
            logger.info(
                f"[封面] 尺寸归一化: {img.width}x{img.height} -> {width}x{height}, "
                f"{len(data)} -> {len(normalized)} bytes"
            )
            return normalized
    except Exception as e:  # noqa: BLE001 - 归一化失败不能阻断出图
        logger.warning(f"[封面] 尺寸归一化失败，保留原图: {e}")
        return data


def _load_cjk_font(size: int):
    """加载中文字体；优先微软雅黑粗体，失败退回默认字体。"""
    from PIL import ImageFont

    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates = [
        os.path.join(windir, "Fonts", "msyhbd.ttc"),
        os.path.join(windir, "Fonts", "msyh.ttc"),
        os.path.join(windir, "Fonts", "simhei.ttf"),
        os.path.join(windir, "Fonts", "simsun.ttc"),
    ]
    for path in candidates:
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _wrap_title(draw, text: str, font, max_width: int, max_lines: int = 3) -> List[str]:
    """按像素宽度逐字换行（中文封面不能按空格断词）。"""
    lines: List[str] = []
    cur = ""
    for ch in text:
        trial = cur + ch
        if draw.textlength(trial, font=font) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and "".join(lines) != text:
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def _compose_cover_text(data: bytes, width: int, height: int, title: str = "", author: str = "") -> bytes:
    """在封面图上叠加书名/作者名（中文），不把文字交给生图模型。

    顶部加渐变暗带保证书名可读，底部加作者条；标题过宽自动缩字号/换行。
    """
    title = (title or "").strip()
    author = (author or "").strip()
    if not title and not author:
        return data
    try:
        from PIL import Image, ImageDraw

        with Image.open(io.BytesIO(data)) as src:
            img = src.convert("RGBA")
        w, h = img.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)

        # 顶部渐变（0 → 210），给书名让出对比度
        band_h = int(h * 0.34)
        for y in range(band_h):
            alpha = int(210 * (1 - y / max(1, band_h)) ** 0.75)
            od.line([(0, y), (w, y)], fill=(8, 10, 14, alpha))

        if title:
            max_w = int(w * 0.86)
            font_size = max(30, int(w * 0.105))
            lines: List[str] = []
            font = _load_cjk_font(font_size)
            for _ in range(6):
                font = _load_cjk_font(font_size)
                lines = _wrap_title(od, title, font, max_w, max_lines=3)
                widest = max((od.textlength(line, font=font) for line in lines), default=0)
                if widest <= max_w or font_size <= 30:
                    break
                font_size = max(30, int(font_size * 0.9))
            line_h = int(font_size * 1.18)
            total_h = line_h * len(lines)
            y = max(int(h * 0.055), int(h * 0.12 - total_h / 2))
            for line in lines:
                tw = od.textlength(line, font=font)
                x = (w - tw) / 2
                od.text((x, y), line, font=font, fill=(255, 255, 255, 255),
                        stroke_width=max(2, font_size // 16), stroke_fill=(0, 0, 0, 210))
                y += line_h

        if author:
            af = _load_cjk_font(max(18, int(w * 0.045)))
            label = f"作者：{author}"
            tw = od.textlength(label, font=af)
            pad = int(w * 0.04)
            bx, by = w - tw - pad, h - int(h * 0.075)
            od.rounded_rectangle(
                [bx - 10, by - 6, bx + tw + 10, by + int(w * 0.052) + 6],
                radius=8, fill=(8, 10, 14, 180),
            )
            od.text((bx, by), label, font=af, fill=(245, 245, 245, 245))

        out_img = Image.alpha_composite(img, overlay).convert("RGB")
        out = io.BytesIO()
        out_img.save(out, format="PNG", optimize=True)
        logger.info(f"[封面] 文字层已叠加: title={title!r}, author={author!r}")
        return out.getvalue()
    except Exception as e:  # noqa: BLE001 - 文字层失败不能阻断出图
        logger.warning(f"[封面] 书名/作者文字层失败，保留无字图: {e}")
        return data


def _persist_cover_image(data: bytes, width: int, height: int,
                         title: Optional[str], author: Optional[str],
                         *, tag: str = "封面", bake_text: bool = False) -> str:
    """归一 → (可选叠字，默认出纯净无字底图由前端 Canvas 所见即所得排版) → 魔数校验 → 落盘。"""
    try:
        img = _normalize_cover_image(data, width, height)
        if bake_text and (title or author):
            img = _compose_cover_text(img, width, height, title or "", author or "")
        if _detect_image_format(img) is None:
            raise ValueError("产物不是有效图片（魔数校验未通过）")
        return _save_image(img)
    except Exception as exc:  # noqa: BLE001 - 落盘失败必须转成中性错误，不向用户暴露内部细节
        logger.error(f"[{tag}] 封面产物落盘失败: {exc}", exc_info=True)
        raise _cover_failure()


def _fallback_style_analysis(img_bytes: bytes, reason: str) -> tuple[StyleData, CompositionData]:
    """基于真实像素统计提取色彩、光影对比度、质感方向与九宫格空间构图焦点。"""
    try:
        from PIL import Image, ImageOps, ImageStat, ImageFilter

        with Image.open(io.BytesIO(img_bytes)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
            small = img.resize((120, 120))
            gray = small.convert("L")
            gray_stat = ImageStat.Stat(gray)
            bright = gray_stat.mean[0] / 255.0
            contrast = gray_stat.stddev[0] / 128.0

            colors = small.quantize(colors=6).convert("RGB").getcolors(120 * 120) or []
            colors.sort(reverse=True)
            palette = ["#%02x%02x%02x" % c for _, c in colors[:4]]

            # 统计色温与饱和度
            rgb_mean = ImageStat.Stat(small).mean
            warm_bias = (rgb_mean[0] - rgb_mean[2]) / 255.0
            hsv_stat = ImageStat.Stat(small.convert("HSV"))
            sat_mean = hsv_stat.mean[1] / 255.0

            # 统计边缘锐度与三段空间构图焦点
            edges = gray.filter(ImageFilter.FIND_EDGES)
            top_edge = ImageStat.Stat(edges.crop((0, 0, 120, 40))).mean[0]
            mid_edge = ImageStat.Stat(edges.crop((0, 40, 120, 80))).mean[0]
            bot_edge = ImageStat.Stat(edges.crop((0, 80, 120, 120))).mean[0]
            center_edge = ImageStat.Stat(edges.crop((30, 25, 90, 95))).mean[0]
            overall_edge = max(1.0, ImageStat.Stat(edges).mean[0])

            if mid_edge >= top_edge and mid_edge >= bot_edge:
                subject_area = "center"
            elif bot_edge >= top_edge:
                subject_area = "bottom-third"
            else:
                subject_area = "top-third"

            neg_space = (
                "clean negative space in top-third for title typography"
                if top_edge <= bot_edge
                else "clean negative space in bottom-third for title typography"
            )
            focal_ratio = center_edge / overall_edge
            shot_type = "close-up" if focal_ratio > 1.35 else ("medium" if focal_ratio > 1.05 else "wide")
            camera_angle = "low-angle" if bot_edge > top_edge * 1.25 else ("bird-eye" if top_edge > bot_edge * 1.25 else "eye-level")

            if sat_mean < 0.18:
                art_dir = "ink wash / minimal illustration"
                texture = "monochrome ink and fine paper grain"
            elif overall_edge > 28 and sat_mean > 0.42:
                art_dir = "illustration"
                texture = "crisp cel-shaded / digital illustration brushwork"
            elif contrast > 0.45:
                art_dir = "painterly"
                texture = "rich impasto and high-contrast cinematic texture"
            else:
                art_dir = "photographic"
                texture = "photographic / cinematic smooth depth"

            temp_word = "warm golden" if warm_bias > 0.08 else ("cool cyan-blue" if warm_bias < -0.06 else "balanced")
            mood = "dark, tense, oppressive" if bright < 0.38 else "bright, airy" if bright > 0.68 else "balanced, cinematic"
            lighting = (
                f"low-key dramatic {temp_word} rim lighting"
                if bright < 0.38
                else f"high-key soft {temp_word} lighting"
                if bright > 0.68
                else f"natural contrast {temp_word} lighting"
            )
            visual_density = "dense" if overall_edge > 30 else ("sparse" if overall_edge < 14 else "balanced")
            style = StyleData(
                color_palette=palette,
                mood=mood,
                lighting=lighting,
                texture=texture,
                composition=f"{shot_type} {subject_area} cover composition",
                visual_density=visual_density,
                style_keywords=[art_dir, f"{temp_word} tone", "high contrast" if contrast > 0.4 else "soft gradient", "commercial book cover"],
                art_direction=art_dir,
                raw_analysis=f"fallback:{reason}",
            )
            comp = CompositionData(
                focal_subject=f"primary focal subject in {subject_area}",
                subject_area=subject_area,
                shot_type=shot_type,
                camera_angle=camera_angle,
                negative_space=neg_space,
                visual_hierarchy=f"{shot_type} framing with focal weight in {subject_area} and {neg_space}",
                background_desc=f"{temp_word} layered background with {visual_density} detail",
                scene_desc=f"{mood} scene with {lighting}",
                atmosphere=mood,
            )
            return style, comp
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[StyleAnalysis] 兜底色彩分析失败: {exc}")
        return (
            StyleData(mood="cinematic", style_keywords=["cinematic"], art_direction="photographic", raw_analysis=f"fallback:{reason}"),
            CompositionData(focal_subject="central subject", subject_area="center"),
        )


def _fallback_director_concepts(title: str, genre: str, synopsis: str) -> list[CoverConcept]:
    """Director 模型拒绝/非 JSON 时，基于 cover_prompt_service 规则引擎提取书籍题材、意象、道具、场景与色板，生成 4 套高完成度英文视觉概念方案。"""
    from app.services.cover_prompt_service import generate_cover_prompt

    analyzed = generate_cover_prompt({
        "name": title,
        "category": genre,
        "description": synopsis,
    })
    elems = analyzed.get("elements") or {}
    genre_label = analyzed.get("genre") or "Chinese web novel fantasy"
    gender_word = elems.get("gender") or "male"
    objs = elems.get("objects") or ["a glowing symbolic artifact of power"]
    primary_obj = objs[0]
    secondary_obj = objs[1] if len(objs) > 1 else primary_obj
    scene_desc = elems.get("scene") or "cinematic atmospheric fantasy landscape"
    genre_key = elems.get("genre") or "fantasy"

    palette_map = {
        "xianxia": ["#0b1d36", "#d4af37", "#7fe7dc"],
        "wuxia": ["#14181c", "#3b6e5c", "#c8a24b"],
        "urban": ["#0d1522", "#00d2ff", "#ff9e44"],
        "suspense": ["#0b0f12", "#8b1e2d", "#5e7a78"],
        "scifi": ["#111924", "#e06d3b", "#6ea4bf"],
        "history": ["#1e1010", "#a62c2b", "#d9b372"],
        "game": ["#091326", "#00e5ff", "#ffd166"],
        "romance": ["#2b192e", "#f4a5b8", "#fff1e6"],
    }
    pal = palette_map.get(genre_key, ["#0f172a", "#c9a227", "#e2e8f0"])
    costume = (
        "flowing embroidered robes with spiritual light accents"
        if genre_key in ("xianxia", "wuxia", "history")
        else "sharp tailored modern coat with dramatic silhouette"
        if genre_key in ("urban", "suspense", "romance")
        else "battle-worn tactical gear with glowing energy lines"
    )
    short_title = (title or "作品").strip()[:6]

    specs = [
        (
            "人物主视觉",
            ConceptType.CHARACTER,
            f"{genre_label} cover key art featuring a {gender_word} protagonist holding {primary_obj} amidst {scene_desc}",
            f"a {gender_word} protagonist with {primary_obj}",
            f"a {gender_word} protagonist wearing {costume}, expressive eyes, dynamic heroic posture",
            scene_desc,
            f"unleashing the power of {primary_obj} with swirling atmospheric particles",
            "centered hero composition with clean top-third negative space for title",
            "medium shot, slight low-angle hero perspective, shallow depth of field",
            f"the protagonist and {primary_obj}",
            "dramatic rim lighting and volumetric key light",
            "epic, charismatic, high-impact",
            f"突出《{short_title}》主角气场与核心金手指「{primary_obj[:28]}」，符合榜单高点击人物封面。",
        ),
        (
            "世界观奇观",
            ConceptType.SCENE,
            f"Breathtaking grand scale {genre_label} environment of {scene_desc} with a lone {gender_word} silhouette facing {secondary_obj}",
            f"grand panoramic view of {scene_desc} and {secondary_obj}",
            f"a small solitary {gender_word} silhouette in {costume} standing on the vantage point",
            f"vast {scene_desc} under dramatic sky and volumetric clouds",
            "wind sweeping across the landscape, glowing light beams piercing the mist",
            "rule-of-thirds wide environmental composition with expansive sky negative space at top",
            "wide establishing shot, epic scale perspective, deep depth of field",
            f"the monumental {scene_desc}",
            "god-ray volumetric lighting and atmospheric perspective",
            "mysterious, awe-inspiring, grand",
            f"以宏大世界观场景与光影奇观建立第一眼题材辨识度，顶部留出充足书名排版区。",
        ),
        (
            "戏剧冲突时刻",
            ConceptType.CONFLICT,
            f"High-tension {genre_label} confrontation in {scene_desc}, protagonist activating {primary_obj} against overwhelming dark shadow forces",
            f"dramatic clash between the {gender_word} protagonist with {primary_obj} and looming threat",
            f"a determined {gender_word} protagonist in {costume}, poised in mid-action",
            f"turbulent {scene_desc} filled with flying sparks and shattered debris",
            f"energy shockwave radiating from {primary_obj}, intense diagonal motion",
            "diagonal dynamic tension layout with top-third darkened for title legibility",
            "low-angle close-to-medium action shot, dramatic perspective",
            f"the clash point around {primary_obj}",
            "high-contrast chiaroscuro with bright energy glow",
            "tense, explosive, climactic",
            f"抓拍极具张力的破局爆发瞬间，用强明暗对比与对角线动势拉满爽感预期。",
        ),
        (
            "核心意象符号",
            ConceptType.CONCEPT,
            f"Iconic {genre_label} symbolic poster centered on {primary_obj} and {secondary_obj} suspended in ethereal light above {scene_desc}",
            f"{primary_obj} intertwined with {secondary_obj}",
            "",
            f"abstract atmospheric backdrop of {scene_desc} with layered mist",
            "floating luminous runes, particles and subtle energy ripples",
            "symmetrical central emblem composition with generous negative space",
            "macro close-up centered shot, shallow depth of field with creamy bokeh",
            primary_obj,
            "focused spotlight and golden rim glow against deep shadow",
            "mythic, symbolic, refined",
            f"提炼作品最具代表性的核心道具与图腾意象，极简高级、缩略图辨识度极强。",
        ),
    ]

    out: list[CoverConcept] = []
    for idx, (zh_label, ctype, vstory, subj, char_d, env_d, act_d, comp_d, cam_d, focal_d, light_d, mood_d, rat_zh) in enumerate(specs, 1):
        out.append(CoverConcept(
            concept_id=f"concept_{ctype.value}_{idx:02d}",
            concept_type=ctype,
            title=f"{short_title}·{zh_label}",
            visual_story=vstory,
            subject=subj,
            character=char_d,
            environment=env_d,
            action=act_d,
            composition=comp_d,
            camera=cam_d,
            focal_point=focal_d,
            color_palette=list(pal),
            lighting=light_d,
            mood=mood_d,
            negative_constraints="no text, no watermark, no letters, no logo, no border, subject blocking top title area",
            key_elements=[genre_label, primary_obj, scene_desc],
            rationale=rat_zh,
        ))
    return out


_CUSTOM_STYLE_PRESETS: Optional[dict] = None


def _custom_style_presets_path():
    from app.core.paths import DATA_DIR
    return DATA_DIR / "cover_style_presets.json"


def _load_custom_style_presets() -> dict:
    global _CUSTOM_STYLE_PRESETS
    if _CUSTOM_STYLE_PRESETS is not None:
        return _CUSTOM_STYLE_PRESETS
    path = _custom_style_presets_path()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            _CUSTOM_STYLE_PRESETS = data if isinstance(data, dict) else {}
        else:
            _CUSTOM_STYLE_PRESETS = {}
    except Exception as exc:
        logger.warning(f"[CoverStyle] 自定义预设读取失败: {exc}")
        _CUSTOM_STYLE_PRESETS = {}
    return _CUSTOM_STYLE_PRESETS


def get_style_preset(preset_id: str) -> Optional[dict]:
    pid = (preset_id or "").strip()
    return resolve_platform_style_preset(pid) or _load_custom_style_presets().get(pid)


def _infer_cover_typography(raw: bytes) -> dict:
    """从封面上下三分之一亮暗推断标题区/字色/描边，供训练预设复用。"""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        def avg(box):
            crop = im.crop(box).resize((1, 1))
            return crop.getpixel((0, 0))
        top = avg((0, 0, w, max(1, h // 4)))
        bottom = avg((0, int(h * 0.75), w, h))
        lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
        position = "top" if lum(top) <= lum(bottom) else "bottom"
        bg = top if position == "top" else bottom
        color = "#FFFFFF" if lum(bg) < 145 else "#141414"
        stroke = "#000000" if color == "#FFFFFF" else "#F5F5F5"
        return {
            "title_position": position,
            "title_color": color,
            "stroke_color": stroke,
            "stroke": True,
            "font_family": "Noto Serif SC, Songti SC, serif",
            "alignment": "center",
        }
    except Exception:
        return {"title_position": "top", "title_color": "#FFFFFF", "stroke_color": "#000000",
                "stroke": True, "font_family": "Noto Serif SC, Songti SC, serif", "alignment": "center"}


class TrainStyleRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    reference_images: List[str] = Field(default_factory=list)
    model_id: Optional[str] = None


@router.post("/style-presets/train")
async def train_style_preset(req: TrainStyleRequest):
    """用一张或多张榜单封面训练一个可复用的自定义风格预设。

    这里是“风格特征提取 + 预设固化”，不是模型权重微调：提取色板/明暗/氛围，
    生成可被 V2 prompt 直接消费的 prompt/negative/palette，落盘到 data 目录。
    """
    if not req.reference_images:
        raise HTTPException(status_code=400, detail="请先选择至少一张榜单封面")
    palettes: List[str] = []
    moods: List[str] = []
    lightings: List[str] = []
    compositions: List[str] = []
    typographies: List[dict] = []
    for url in req.reference_images[:6]:
        try:
            raw = await _load_reference_image_bytes(url)
            if not raw:
                continue
            style, _comp = _fallback_style_analysis(raw, "train_style")
            palettes.extend([c for c in (style.color_palette or []) if c])
            if style.mood:
                moods.append(style.mood)
            if style.lighting:
                lightings.append(style.lighting)
            if style.composition:
                compositions.append(style.composition)
            typographies.append(_infer_cover_typography(raw))
        except Exception as exc:
            logger.warning(f"[CoverStyleTrain] 参考图分析失败: {exc}")
    if not palettes:
        raise HTTPException(status_code=400, detail="参考图无法解析出有效风格")
    # 去重保序，最多 6 色
    palette = list(dict.fromkeys(palettes))[:6]
    mood = moods[0] if moods else "cinematic"
    lighting = lightings[0] if lightings else "dramatic lighting"
    preset_id = f"trained_{int(time.time())}_{uuid.uuid4().hex[:4]}"
    preset = {
        "label": req.name.strip(),
        "description": f"由 {len(req.reference_images)} 张榜单封面训练 · {mood} · {lighting}",
        "prompt": (
            f"custom trained cover style from ranking references, color palette {', '.join(palette)}, "
            f"{mood} atmosphere, {lighting}, cinematic character key art, "
            "detailed costume and material, atmospheric layered background, "
            "high contrast, polished commercial book cover, title-safe top area"
        ),
        "negative": "text, letters, Chinese characters, calligraphy, book title, author name, watermark, logo, blurry, low quality",
        "palette": palette,
        "composition": compositions[0] if compositions else "centered subject, strong title-safe negative space",
        "typography": typographies[0] if typographies else {},
        "trained": True,
        "source_count": len(req.reference_images),
        "created_at": time.time(),
    }
    custom = _load_custom_style_presets()
    custom[preset_id] = preset
    path = _custom_style_presets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    global _CUSTOM_STYLE_PRESETS
    _CUSTOM_STYLE_PRESETS = custom
    return {"code": 0, "message": "trained", "data": {"id": preset_id, **preset}}


# ==================== V2 Prompt Builder（核心） ====================


# ==================== 提示词与排版对齐（批4-14） ====================
_PLATFORM_EN_NAMES = {
    "qidian": "Qidian", "fanqie": "Fanqie", "qimao": "Qimao",
    "jinjiang": "Jinjiang", "17k": "17K", "zongheng": "Zongheng", "feilu": "Feilu",
}


def _aspect_label(width: int, height: int) -> str:
    if not width or not height:
        return "3:4"
    ratio = width / height
    for value, label in ((3/4, "3:4"), (5/7, "5:7"), (2/3, "2:3"), (1, "1:1"),
                         (4/3, "4:3"), (9/16, "9:16"), (16/9, "16:9"), (188/270, "188:270")):
        if abs(ratio - value) / value < 0.01:
            return label
    import math
    d = math.gcd(int(width), int(height)) or 1
    return f"{int(width)//d}:{int(height)//d}"


def _negative_space_clause(title_position: Optional[str], vertical: bool = False) -> str:
    if vertical:
        return "clean darkened negative space on the right 28% for vertical book title"
    if title_position == "bottom":
        return "clean darkened negative space at bottom 30% for book title"
    if title_position == "center":
        return "clean darkened negative space in the center band for book title, subject above and below the title band"
    return "clean darkened negative space at top 30% for book title"


def _apply_prompt_layout(prompt: str, *, width: int, height: int,
                         title_position: Optional[str] = None, vertical: bool = False,
                         target_platforms: Optional[List[str]] = None) -> str:
    """把画幅/负空间子句按当前排版拼进 prompt，并去掉冲突的旧写死子句。

    底部标题 ⇒ 负空间在底部；5:7 画布 ⇒ 写 5:7。prompt_used 回显的就是拼完的这串，
    界面「本次实际提示词」可直接核对（批4 验收）。
    """
    import re as _re
    cleaned = _re.sub(
        r",?\s*clean (?:darkened |light )?negative space (?:at top \d+%|at bottom \d+%|in the center band|on the right \d+%|in top-third|in bottom-third)[^,]*",
        "", prompt or "", flags=_re.I)
    cleaned = _re.sub(r",?\s*vertical \d+:\d+ book cover composition", "", cleaned, flags=_re.I)
    cleaned = _re.sub(r"\s*,\s*,", ", ", cleaned).strip(" ,")
    aspect = _aspect_label(width, height)
    platform = ""
    if target_platforms:
        name = _PLATFORM_EN_NAMES.get(str(target_platforms[0]))
        if name:
            platform = f" for {name} platform cover"
    clause = (f"vertical {aspect} book cover composition{platform}, "
              f"{_negative_space_clause(title_position, vertical)}, no text, no watermark")
    return f"{cleaned}, {clause}" if cleaned else clause


def _build_v2_prompt(
    concept: CoverConcept,
    style: Optional[StyleData] = None,
    composition: Optional[CompositionData] = None,
    style_preset: Optional[str] = None,
    style_strength: float = 0.8,
    reference_weight: float = 0.75,
) -> str:
    """
    V2 统一 Prompt Builder：将 CoverConcept 的每个字段独立注入 prompt，
    并在提供 style（风格参考）或 composition（构图参考）时将其作为高优先约束。
    """
    parts = [V2_QUALITY_PREFIX]

    # 0. 参考图核心风格与构图前置（当用户提供风格参考/构图参考时，置于 prompt 前段以确保生图模型优先遵从）
    if reference_weight > 0 and (style or composition):
        strength_word = "strictly match" if reference_weight >= 0.8 else "closely follow" if reference_weight >= 0.5 else "loosely inspired by"
        parts.append(f"reference-conditioned cover, {strength_word} the reference cover")
        if style:
            if style.art_direction:
                parts.append(f"reference art direction: {style.art_direction}")
            if style.texture:
                parts.append(f"reference texture: {style.texture}")
            if style.color_palette:
                parts.append("reference color palette: " + ", ".join(style.color_palette[:4]))
            if style.lighting:
                parts.append(f"reference lighting: {style.lighting}")
            if style.mood:
                parts.append(f"reference mood: {style.mood}")
            if style.style_keywords:
                parts.extend(style.style_keywords[:4])
        if composition:
            if composition.shot_type:
                parts.append(f"reference shot framing: {composition.shot_type} shot")
            if composition.camera_angle:
                parts.append(f"reference camera angle: {composition.camera_angle}")
            if composition.subject_area:
                parts.append(f"reference layout: focal subject placed in {composition.subject_area}")
            if composition.negative_space:
                parts.append(f"reference negative space: {composition.negative_space}")
            if composition.visual_hierarchy:
                parts.append(f"visual hierarchy: {composition.visual_hierarchy}")
            if composition.focal_subject:
                parts.append(f"focal composition anchor: {composition.focal_subject}")
            if composition.character_desc:
                parts.append(f"character pose and styling reference: {composition.character_desc}")
            if composition.background_desc:
                parts.append(f"background spatial layout: {composition.background_desc}")
            if composition.scene_desc:
                parts.append(f"scene layout: {composition.scene_desc}")

    # 1. visual_story — 画面核心故事（最高优先级）
    if concept.visual_story:
        parts.append(concept.visual_story.strip().rstrip("."))

    # 2. subject — 画面主体
    if concept.subject:
        parts.append(f"featuring {concept.subject.strip()}")

    # 3. character — 人物描述（服装/外貌/姿态）
    if concept.character:
        parts.append(concept.character.strip())

    # 4. environment — 环境/场景/天气/时间
    if concept.environment:
        parts.append(f"in {concept.environment.strip()}")

    # 5. action — 动态元素/张力
    if concept.action:
        parts.append(concept.action.strip())

    # 6. composition — 画面布局（有构图参考时以构图参考为准，同时保留概念构图关键词兼容回显）
    if concept.composition:
        parts.append(f"{concept.composition.strip()} composition")

    # 7. camera — 景别/角度/透视
    if concept.camera:
        parts.append(concept.camera.strip())

    # 8. focal_point — 视觉焦点
    if concept.focal_point:
        parts.append(f"focal point on {concept.focal_point.strip()}")

    # 9. color_palette — 色彩方案（若已提供参考图 style.color_palette 且权重 >= 0.7，以参考图色板为主）
    if concept.color_palette and not (style and style.color_palette and reference_weight >= 0.7):
        colors = concept.color_palette[:3]
        if len(colors) == 1:
            parts.append(f"dominant color {colors[0]}")
        elif len(colors) == 2:
            parts.append(f"color palette {colors[0]} and {colors[1]}")
        else:
            parts.append(f"color palette {colors[0]}, {colors[1]}, and {colors[2]}")

    # 10. lighting — 光照方案
    if concept.lighting and not (style and style.lighting and reference_weight >= 0.7):
        parts.append(f"{concept.lighting.strip()} lighting")

    # 11. mood — 情绪氛围
    if concept.mood and not (style and style.mood and reference_weight >= 0.7):
        parts.append(f"{concept.mood.strip()} atmosphere")

    # 12. StyleData 尾段锚定
    if style:
        if style.visual_density:
            parts.append(f"{style.visual_density} visual density")
        if reference_weight >= 0.85:
            parts.append("strictly preserve reference art style, brushwork texture, lighting contrast and color grading")

    # 13. CompositionData 尾段锚定
    if composition and reference_weight >= 0.85:
        parts.append("strictly preserve reference camera framing, subject placement, spatial depth and title negative space")

    # 14. 风格预设（独立于参考图；若已有高权重风格参考图则弱化预设，防止默认覆盖参考图画风）
    preset = get_style_preset(style_preset or "")
    effective_preset_strength = style_strength * (0.35 if (style and reference_weight >= 0.6) else 1.0)
    if preset and effective_preset_strength > 0:
        tokens = [t.strip() for t in (preset.get("prompt") or "").split(",") if t.strip()]
        if tokens:
            keep = max(1, min(len(tokens), round(len(tokens) * max(0.2, effective_preset_strength))))
            parts.append("art style: " + ", ".join(tokens[:keep]))
        if not concept.color_palette and not (style and style.color_palette) and preset.get("palette"):
            parts.append("palette " + ", ".join(preset["palette"][:3]))

    # 15. 封面构图提示
    if composition and composition.subject_area:
        parts.append(f"vertical book cover layout, focal subject in {composition.subject_area}")
    else:
        parts.append("vertical book cover layout, centered arrangement")

    prompt = ", ".join(p.strip().rstrip(",") for p in parts if p.strip())

    # 生图提示词总控迁移到 skill：编辑 skills/cover_v2_prompt/SKILL.md 即可改变
    # 最终艺术指导；{base_prompt} 是结构化概念/参考图约束的锚点。
    try:
        skill_text = (get_prompt("cover_v2_prompt", "") or "").strip()
        if skill_text:
            positive = skill_text.split("NEGATIVE:", 1)[0].strip()
            if "{base_prompt}" in positive:
                prompt = positive.replace("{base_prompt}", prompt).strip().strip(",")
            elif positive:
                prompt = f"{prompt}, {positive}"
    except Exception as skill_err:  # noqa: BLE001 - skill 缺失不能阻断生图
        logger.debug(f"[封面V2] cover_v2_prompt skill 读取失败: {skill_err}")

    return prompt


# ==================== 中文提示词（「本次实际提示词」的中文对照） ====================
# 用户原话：「生成图片后下面显示的提示词增加中文版，也就是英文和对应翻译的中文」。
#
# 纪律：这里**绝不调 LLM**（本地模型一次 60 秒，界面等不起），全部由与英文 prompt
# 同一批参数确定性地拼出来；也绝不编造英文里没有的内容——查不到中文说法的片段，
# 一律原样附上并标注「（原文）」，让用户看到的就是真实参数。
PROMPT_ZH_VERBATIM = "（原文）"
# V1 手写提示词：整句都是用户自己的话，做机器翻译只会失真，如实标注即可。
PROMPT_USED_ZH_HANDWRITTEN = "（你手写的描述，未做翻译）"
# V1 留空时后端按作品信息自动生成英文提示词，同样不做机器翻译。
PROMPT_USED_ZH_AUTO = "（按作品信息自动生成，未做翻译）"

# 英文参数 -> 中文说法（整段匹配，不做逐词替换：逐词替换会拼出没人写过的句子）
_ZH_PHRASES = {
    "centered": "居中",
    "centered composition": "居中构图",
    "cinematic composition": "电影构图",
    "cinematic": "电影感",
    "rule of thirds": "三分法构图",
    "symmetrical composition": "对称构图",
    "vertical composition": "竖向构图",
    "negative space": "留白",
    "top light": "顶光",
    "top lighting": "顶光",
    "rim light": "轮廓光",
    "backlight": "逆光",
    "backlighting": "逆光",
    "side light": "侧光",
    "dramatic side light": "戏剧侧光",
    "golden hour": "黄金时刻",
    "moonlight": "月光",
    "candlelight": "烛光",
    "natural light": "自然光",
    "soft light": "柔光",
    "hard light": "硬光",
    "low-key lighting": "低调光",
    "high-key lighting": "高调光",
    "shallow depth of field": "浅景深",
    "deep depth of field": "深景深",
    "close-up": "特写",
    "medium shot": "中景",
    "full shot": "全景",
    "wide shot": "远景",
    "low angle": "低角度",
    "high angle": "高角度",
    "eye level": "平视",
    "bird's eye": "俯视",
    "dutch angle": "斜角",
    "sitting": "静坐",
    "seated": "静坐",
    "seated meditation": "静坐",
    "meditation": "静坐",
    "standing": "站立",
    "epic": "史诗",
    "solemn": "庄重",
    "mysterious": "神秘",
    "dreamy": "梦幻",
    "tense": "紧张",
    "serene": "静谧",
    "dark": "暗调",
    "realistic": "写实",
    "painterly": "手绘",
    "illustration": "插画",
    "photographic": "摄影感",
    "sparse": "疏朗",
    "dense": "浓密",
    "balanced": "均衡",
}

# 题材词（中文直接命中；英文走映射）。按表内顺序先命中者为准。
_ZH_GENRES = {
    "仙侠": "仙侠",
    "修仙": "仙侠",
    "xianxia": "仙侠",
    "cultivation": "仙侠",
    "玄幻": "玄幻",
    "xuanhuan": "玄幻",
    "奇幻": "奇幻",
    "fantasy": "奇幻",
    "都市": "都市",
    "urban": "都市",
    "悬疑": "悬疑",
    "suspense": "悬疑",
    "mystery": "悬疑",
    "thriller": "悬疑",
    "推理": "推理",
    "detective": "推理",
    "言情": "言情",
    "romance": "言情",
    "科幻": "科幻",
    "sci-fi": "科幻",
    "science fiction": "科幻",
    "cyberpunk": "科幻",
    "历史": "历史",
    "historical": "历史",
    "军事": "军事",
    "military": "军事",
    "末世": "末世",
    "apocalypse": "末世",
    "无限流": "无限流",
    "游戏": "游戏",
    "国风": "国风",
}

# 颜色名（非 #hex 的写法，如视觉模型常回的 "deep blue"）
_ZH_COLOR_WORDS = {
    "deep blue": "深蓝",
    "dark blue": "深蓝",
    "navy": "深蓝",
    "blue": "蓝",
    "gold": "古金",
    "golden": "古金",
    "black": "墨黑",
    "white": "雪白",
    "red": "赤红",
    "crimson": "绯红",
    "green": "青绿",
    "emerald": "翠绿",
    "purple": "紫",
    "violet": "紫罗兰",
    "silver": "银灰",
    "orange": "橙",
    "brown": "棕",
    "gray": "灰",
    "grey": "灰",
    "teal": "青碧",
    "cyan": "青碧",
    "pink": "粉",
    "bronze": "青铜",
}

_ZH_MALE_RE = re.compile(r"\b(male|man|men|boy|gentleman|he|his|him|king|prince|monk|swordsman)\b")
_ZH_FEMALE_RE = re.compile(r"\b(female|woman|women|girl|lady|queen|princess|she|her|hers|goddess)\b")


def _zh_norm(text: str) -> str:
    """归一化一段英文参数值，用于整段查表。"""
    return re.sub(r"\s+", " ", (text or "").strip().strip(".").strip(",").replace("-", " ").replace("_", " ")).lower()


def _zh_lookup(value: str, table: dict) -> str:
    low = _zh_norm(value)
    if not low:
        return ""
    for key, zh in table.items():
        if _zh_norm(key) == low:
            return zh
    return ""


def _zh_segment(label: str, value: str, table: Optional[dict] = None) -> str:
    """一段参数 -> 「标签：中文」；查不到中文说法就原样附上并标（原文）。"""
    raw = (value or "").strip().rstrip(".")
    if not raw:
        return ""
    mapped = _zh_lookup(raw, table or _ZH_PHRASES)
    if mapped:
        return f"{label}：{mapped}" if label else mapped
    return f"{label}：{raw}{PROMPT_ZH_VERBATIM}" if label else f"{raw}{PROMPT_ZH_VERBATIM}"


def _hex_to_zh_color(value: str) -> str:
    """#hex -> 中文色名（按色相/明度/饱和度判定，确定性）。"""
    raw = (value or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return ""
    try:
        r, g, b = int(raw[0:2], 16) / 255, int(raw[2:4], 16) / 255, int(raw[4:6], 16) / 255
    except ValueError:
        return ""
    mx, mn = max(r, g, b), min(r, g, b)
    delta = mx - mn
    light = (mx + mn) / 2
    sat = 0.0 if delta == 0 else delta / (1 - abs(2 * light - 1) or 1)
    if sat < 0.12:
        if light < 0.2:
            return "墨黑"
        if light < 0.45:
            return "深灰"
        if light < 0.75:
            return "灰"
        if light < 0.92:
            return "浅灰"
        return "雪白"
    if mx == r:
        hue = (60 * ((g - b) / delta)) % 360
    elif mx == g:
        hue = 60 * ((b - r) / delta + 2)
    else:
        hue = 60 * ((r - g) / delta + 4)
    if hue < 15 or hue >= 345:
        return "赤红"
    if hue < 30:
        return "橙"
    if hue < 62:
        return "古金"
    if hue < 150:
        return "墨绿" if light < 0.3 else "青绿"
    if hue < 190:
        return "青碧"
    if hue < 255:
        if light < 0.32:
            return "深蓝"
        return "宝蓝" if light < 0.55 else "天蓝"
    if hue < 290:
        return "深紫" if light < 0.3 else "紫"
    return "品红"


def _zh_color(value: str) -> str:
    """颜色值（#hex 或英文色名）-> 中文色名；两者都认不出就返回空串。"""
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith("#"):
        return _hex_to_zh_color(raw)
    named = _zh_lookup(raw, _ZH_COLOR_WORDS)
    if named:
        return named
    if re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        return _hex_to_zh_color(raw)
    return ""


def _zh_palette(values: List[str], label: str) -> str:
    names: List[str] = []
    leftovers: List[str] = []
    for value in (values or [])[:3]:
        name = _zh_color(value)
        if name:
            names.append(name)
        elif (value or "").strip():
            leftovers.append(value.strip())
    segs: List[str] = []
    if names:
        segs.append(f"{label}：{'＋'.join(names)}")
    if leftovers:
        segs.append(f"{label}原文：{'、'.join(leftovers)}{PROMPT_ZH_VERBATIM}")
    return " · ".join(segs)


def _resolve_genre_zh(text: str) -> str:
    """从概念文本里认出题材词；认不出就不写（不许编题材）。"""
    haystack = (text or "").lower()
    for key, zh in _ZH_GENRES.items():
        if key.lower() in haystack:
            return zh
    return ""


def _resolve_gender_zh(text: str) -> str:
    """从主体/人物/故事里认主角性别；认不出就不写。"""
    raw = text or ""
    female = bool(_ZH_FEMALE_RE.search(raw.lower())) or any(w in raw for w in ("少女", "女子", "女性"))
    male = bool(_ZH_MALE_RE.search(raw.lower())) or any(w in raw for w in ("少年", "男子", "男性"))
    if female and not male:
        return "女性主角"
    if male and not female:
        return "男性主角"
    return ""


def _build_v2_prompt_zh(
    concept: CoverConcept,
    style: Optional[StyleData] = None,
    composition: Optional[CompositionData] = None,
    style_preset: Optional[str] = None,
    style_strength: float = 0.8,
    reference_weight: float = 0.75,
) -> str:
    """V2 中文提示词：与 _build_v2_prompt 同一批参数、同样的顺序，确定性拼接。"""
    segs: List[str] = []

    genre = _resolve_genre_zh(
        " ".join([concept.title or "", concept.visual_story or "", " ".join(concept.key_elements or []), concept.rationale or ""])
    )
    if genre:
        segs.append(f"{genre}封面")

    gender = _resolve_gender_zh(" ".join([concept.subject or "", concept.character or "", concept.visual_story or ""]))
    if gender:
        segs.append(gender)

    for label, value in (
        ("主体", concept.subject),
        ("人物", concept.character),
        ("背景", concept.environment),
        ("动作", concept.action),
        ("构图", concept.composition),
        ("镜头", concept.camera),
        ("焦点", concept.focal_point),
        ("光照", concept.lighting),
        ("氛围", concept.mood),
    ):
        seg = _zh_segment(label, value)
        if seg:
            segs.append(seg)

    if concept.color_palette:
        palette_seg = _zh_palette(concept.color_palette, "配色")
        if palette_seg:
            segs.append(palette_seg)

    if style:
        for label, value in (("画风", style.art_direction), ("参考光照", style.lighting), ("参考氛围", style.mood)):
            seg = _zh_segment(label, value)
            if seg:
                segs.append(seg)
        if style.color_palette:
            palette_seg = _zh_palette(style.color_palette[:4], "参考配色")
            if palette_seg:
                segs.append(palette_seg)
        if style.style_keywords:
            segs.append(f"参考关键词：{'、'.join(style.style_keywords[:4])}{PROMPT_ZH_VERBATIM}")

    if composition:
        for label, value in (
            ("参考景别", composition.shot_type),
            ("参考机位", composition.camera_angle),
            ("参考主体", composition.focal_subject),
            ("参考背景", composition.background_desc),
        ):
            seg = _zh_segment(label, value)
            if seg:
                segs.append(seg)
        if (style or composition) and reference_weight > 0:
            if reference_weight >= 0.8:
                segs.append("严格贴合参考图")
            elif reference_weight >= 0.5:
                segs.append("靠近参考图")
            else:
                segs.append("弱参考")

    preset = get_style_preset(style_preset or "")
    if preset and style_strength > 0:
        # visual 是预设自带的中文一句话纲领（T-233），直接用中文，不留英文残渣
        visual = (preset.get("visual") or "").strip()
        if visual:
            segs.append(f"艺术风格：{visual}")
        else:
            tokens = [t.strip() for t in (preset.get("prompt") or "").split(",") if t.strip()]
            if tokens:
                segs.append(f"艺术风格：{'、'.join(tokens[:3])}{PROMPT_ZH_VERBATIM}")

    segs.append("竖版封面 · 居中排布")

    neg_source = f"{concept.negative_constraints or ''} {DEFAULT_NEGATIVE_PROMPT_DEFAULT}".lower()
    if "text" in neg_source:
        segs.append("画面内无文字")
    if "watermark" in neg_source:
        segs.append("无水印")

    return " · ".join(seg for seg in segs if seg)


def _build_v1_prompt_zh(handwritten: bool) -> str:
    """V1 的中文行：手写/自动生成都如实标注，不做机器翻译。"""
    return PROMPT_USED_ZH_HANDWRITTEN if handwritten else PROMPT_USED_ZH_AUTO



def _build_v2_negative(
    concept: CoverConcept,
    negative_prompt: Optional[str] = None,
    style_preset: Optional[str] = None,
    style_strength: float = 0.8,
) -> str:
    """V2 负面提示词：默认模板 + 概念特定约束 + 风格预设约束"""
    base = (negative_prompt or get_prompt("default_negative", DEFAULT_NEGATIVE_PROMPT_DEFAULT)).strip()
    if concept.negative_constraints:
        base = f"{base}, {concept.negative_constraints}"
    preset = get_style_preset(style_preset or "")
    if preset and style_strength >= 0.5 and preset.get("negative"):
        base = f"{base}, {preset['negative']}"
    try:
        skill_text = (get_prompt("cover_v2_prompt", "") or "").strip()
        if "NEGATIVE:" in skill_text:
            skill_neg = skill_text.split("NEGATIVE:", 1)[1].strip()
            if skill_neg:
                base = f"{base}, {skill_neg}"
    except Exception:
        logger.debug('[cover] 生成封面提示词时忽略异常', exc_info=True)
    return base


# ==================== 生图 Provider（text2img only） ====================

def _trace_out(trace: Optional[dict]) -> dict:
    """通道能力回执：记录本轮真正发到上游的可选参数（seed/quality），供端点如实回显。"""
    return trace if trace is not None else {}


async def _text2img_sdwebui(model: dict, prompt: str, neg_prompt: str,
                            width: int, height: int, quality: str,
                            seed: Optional[int] = None,
                            trace: Optional[dict] = None) -> bytes:
    """SD WebUI text2img"""
    trace = _trace_out(trace)
    from app.core.llm_helper import get_model_credentials
    _, base_url, _ = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "http://127.0.0.1:7860").rstrip("/")
    steps = 30 if quality == "high" else 20
    # 只有本通道把 quality 翻译成上游入参（steps）；别的通道忽略它，必须自报 quality_ignored。
    trace["quality_applied"] = True
    payload = {
        "prompt": prompt, "negative_prompt": neg_prompt,
        "width": width, "height": height, "steps": steps,
        "cfg_scale": 7, "batch_size": 1,
    }
    if seed is not None:
        payload["seed"] = int(seed)
        trace["seed_sent"] = True
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(f"{base}/sdapi/v1/txt2img", json=payload)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接 SD WebUI: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"SD WebUI 生成失败: {resp.text[:300]}")
    data = resp.json()
    images = data.get("images") or []
    if not images:
        raise HTTPException(status_code=502, detail="SD WebUI 未返回图片")
    return base64.b64decode(images[0])


async def _text2img_agnes(model: dict, prompt: str, neg_prompt: str,
                          width: int, height: int, quality: str,
                          seed: Optional[int] = None,
                          trace: Optional[dict] = None) -> bytes:
    """Agnes 生图：/images/generations + extra_body"""
    trace = _trace_out(trace)
    from app.core.llm_helper import get_model_credentials
    api_key, base_url, actual_model = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="生图模型缺少 baseUrl")
    model_name = actual_model or model.get("modelId") or model.get("name") or "agnes-image-2.1-flash"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model_name, "prompt": prompt,
        "size": f"{width}x{height}",
        "extra_body": {"response_format": "b64_json"},
    }
    _neg = (neg_prompt or "").strip()
    if _neg:
        payload["negative_prompt"] = _neg
    if seed is not None:
        payload["seed"] = int(seed)
        trace["seed_sent"] = True
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
            # 部分 Agnes 兼容层不接受 negative_prompt 或 seed；显式重试一次去掉不支持的字段，不因参数丢图。
            if resp.status_code != 200:
                retried = False
                if "negative_prompt" in payload:
                    logger.warning(f"[Agnes] negative_prompt 被拒绝，去掉重试: {resp.text[:160]}")
                    payload.pop("negative_prompt", None)
                    retried = True
                if seed is not None and "seed" in payload:
                    logger.warning(f"[Agnes] seed 被拒绝，去掉 seed 重试: {resp.text[:160]}")
                    payload.pop("seed", None)
                    trace["seed_sent"] = False
                    trace["seed_dropped"] = True
                    retried = True
                if retried:
                    resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"生图接口调用失败: {resp.text[:300]}")
    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="生图接口未返回图片")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"])
    if first.get("url"):
        return await _fetch_remote_image(first["url"])
    raise HTTPException(status_code=502, detail="生图接口返回格式不支持")


async def _text2img_openai_compatible(model: dict, prompt: str, neg_prompt: str,
                                     width: int, height: int, quality: str,
                                     seed: Optional[int] = None,
                                     trace: Optional[dict] = None) -> bytes:
    """OpenAI 兼容 text2img"""
    trace = _trace_out(trace)
    from app.core.llm_helper import get_model_credentials
    api_key, base_url, actual_model = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="生图模型缺少 baseUrl")
    model_name = actual_model or model.get("modelId") or model.get("name")
    if not model_name:
        raise HTTPException(status_code=400, detail="生图模型未配置（modelId 缺失）")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model_name, "prompt": prompt, "n": 1,
        "size": f"{width}x{height}", "response_format": "b64_json",
    }
    if seed is not None:
        payload["seed"] = int(seed)
        trace["seed_sent"] = True
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
            if resp.status_code != 200 and seed is not None:
                logger.warning(f"[OpenAI-Image] seed 被拒绝，去掉 seed 重试: {resp.text[:160]}")
                payload.pop("seed", None)
                trace["seed_sent"] = False
                trace["seed_dropped"] = True
                resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"生图接口调用失败: {resp.text[:300]}")
    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="生图接口未返回图片")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"])
    if first.get("url"):
        return await _fetch_remote_image(first["url"])
    raise HTTPException(status_code=502, detail="生图接口返回格式不支持")


async def _text2img_dispatch(model: dict, prompt: str, neg_prompt: str,
                             width: int, height: int, quality: str,
                             seed: Optional[int] = None,
                             trace: Optional[dict] = None) -> bytes:
    """按 provider 分发 text2img。trace 回执本轮真正发到上游的可选参数。"""
    trace = _trace_out(trace)
    provider = model.get("provider", "")
    if provider == "sd_server":
        from app.core.sd_server_runtime import get_sd_runtime
        if seed is not None:
            trace["seed_sent"] = True
        return await get_sd_runtime().generate_image(
            prompt,
            negative_prompt=neg_prompt,
            width=width,
            height=height,
            seed=seed,
        )
    if provider == "sdwebui":
        return await _text2img_sdwebui(model, prompt, neg_prompt, width, height, quality, seed,
                                       trace=trace)
    if provider in ("ollama", "local"):
        raise HTTPException(status_code=400, detail="Ollama 不支持文生图")
    if _is_agnes_image_model(model):
        return await _text2img_agnes(model, prompt, neg_prompt, width, height, quality, seed,
                                     trace=trace)
    if provider in _OPENAI_IMAGE_PROVIDERS:
        return await _text2img_openai_compatible(model, prompt, neg_prompt, width, height, quality,
                                                 seed, trace=trace)
    raise HTTPException(status_code=400, detail=f"暂不支持该生图供应商: {provider}")


# ==================== V1 生图函数（保留向后兼容） ====================

async def _generate_sdwebui(model: dict, req: CoverGenerateRequest, ref_bytes_list: List[bytes], trace: Optional[dict] = None) -> bytes:
    trace = _trace_out(trace)
    trace["quality_applied"] = True  # quality 在本通道翻译成 steps
    from app.core.llm_helper import get_model_credentials
    _, base_url, _ = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "http://127.0.0.1:7860").rstrip("/")
    steps = 30 if req.quality == "high" else 20
    neg_prompt = req.negative_prompt or get_prompt("default_negative", DEFAULT_NEGATIVE_PROMPT_DEFAULT)
    if req.engine == "img2img":
        if not ref_bytes_list:
            raise HTTPException(status_code=400, detail="图生图需要参考图")
        payload = {
            "init_images": [base64.b64encode(ref_bytes_list[0]).decode()],
            "prompt": req.prompt, "negative_prompt": neg_prompt,
            "width": req.width, "height": req.height, "steps": steps,
            "cfg_scale": 7, "batch_size": 1,
            "denoising_strength": req.denoising_strength, "resize_mode": req.resize_mode,
        }
        url = f"{base}/sdapi/v1/img2img"
    else:
        payload = {
            "prompt": req.prompt, "negative_prompt": neg_prompt,
            "width": req.width, "height": req.height, "steps": steps,
            "cfg_scale": 7, "batch_size": 1,
        }
        url = f"{base}/sdapi/v1/txt2img"
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(url, json=payload)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接 SD WebUI: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"SD WebUI 生成失败: {resp.text[:300]}")
    data = resp.json()
    images = data.get("images") or []
    if not images:
        raise HTTPException(status_code=502, detail="SD WebUI 未返回图片")
    return base64.b64decode(images[0])


async def _generate_openai_compatible(model: dict, req: CoverGenerateRequest, ref_bytes_list: List[bytes]) -> bytes:
    from app.core.llm_helper import get_model_credentials
    api_key, base_url, actual_model = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="生图模型缺少 baseUrl")
    model_name = actual_model or model.get("modelId") or model.get("name")
    if not model_name:
        raise HTTPException(status_code=400, detail="生图模型未配置（modelId 缺失）")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    size = f"{req.width}x{req.height}"
    if req.engine == "img2img":
        if not ref_bytes_list:
            raise HTTPException(status_code=400, detail="图生图需要参考图")
        edit_bytes = ref_bytes_list[0] if len(ref_bytes_list) == 1 else _compose_grid(ref_bytes_list)
        url = f"{base}/images/edits"
        try:
            async with httpx.AsyncClient(timeout=300) as client:
                resp = await client.post(
                    url,
                    data={"model": model_name, "prompt": req.prompt, "n": "1", "size": size},
                    files={"image": ("reference.png", edit_bytes, "image/png")},
                    headers={"Authorization": headers.get("Authorization", "")} if api_key else {},
                )
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")
        if resp.status_code in (404, 405):
            raise HTTPException(status_code=400, detail="当前生图服务不支持图生图")
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"图生图接口调用失败: {resp.text[:300]}")
    else:
        payload = {"model": model_name, "prompt": req.prompt, "n": 1, "size": size, "response_format": "b64_json"}
        url = f"{base}/images/generations"
        try:
            async with httpx.AsyncClient(timeout=300) as client:
                resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"生图接口调用失败: {resp.text[:300]}")
    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="生图接口未返回图片")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"])
    if first.get("url"):
        return await _fetch_remote_image(first["url"])
    raise HTTPException(status_code=502, detail="生图接口返回格式不支持")


async def _generate_agnes_image(model: dict, req: CoverGenerateRequest, ref_bytes_list: List[bytes]) -> bytes:
    from app.core.llm_helper import get_model_credentials
    api_key, base_url, actual_model = get_model_credentials(model.get("provider", ""), model.get("id", ""))
    base = (base_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="生图模型缺少 baseUrl")
    model_name = actual_model or model.get("modelId") or model.get("name") or "agnes-image-2.0-flash"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    size = f"{req.width}x{req.height}"
    extra_body: dict = {"response_format": "b64_json"}
    if req.engine == "img2img":
        if not ref_bytes_list:
            raise HTTPException(status_code=400, detail="图生图需要参考图")
        extra_body["image"] = [
            "data:image/png;base64," + base64.b64encode(b).decode() for b in ref_bytes_list
        ]
        # 让模型保留参考图的人物/场景，但不要把参考书上的标题文字一起复制。
        strength = max(0.35, min(0.75, 0.35 + float(getattr(req, "reference_weight", 0.75) or 0.75) * 0.35))
        extra_body["strength"] = strength
    payload = {
        "model": model_name,
        "prompt": req.prompt,
        "size": size,
        "extra_body": extra_body,
    }
    _neg = (req.negative_prompt or "").strip()
    if _neg:
        payload["negative_prompt"] = _neg
    url = f"{base}/images/generations"
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200 and "negative_prompt" in payload:
                logger.warning(f"[Agnes] negative_prompt 被拒绝，去掉重试: {resp.text[:160]}")
                payload.pop("negative_prompt", None)
                resp = await client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"生图接口调用失败: {resp.text[:300]}")
    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="生图接口未返回图片")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"])
    if first.get("url"):
        return await _fetch_remote_image(first["url"])
    raise HTTPException(status_code=502, detail="生图接口返回格式不支持")


async def _generate_ollama(model: dict, req: CoverGenerateRequest, ref_bytes_list: List[bytes]) -> bytes:
    raise HTTPException(status_code=400, detail="Ollama 不支持生成图片")


# ==================== V2 API 端点 ====================

@router.post("/director")
async def cover_director(req: DirectorRequest):
    """
    AI Cover Director：读取作品信息，调用 LLM 生成 4 个差异化的视觉概念方案。
    每个概念包含完整的结构化字段（visual_story/subject/character/environment/action/composition/camera/focal_point/color_palette/lighting/mood/negative_constraints）。
    """
    from app.core.llm_helper import call_llm

    # 孵化蓝图模式：直接使用孵化项目蓝图信息（不查 novels 表）
    if req.incubation and isinstance(req.incubation, dict) and req.incubation.get("title"):
        inc = req.incubation
        genres_list = inc.get("genres") or []
        tags_list = inc.get("tags") or []
        novel = {
            "id": "",
            "title": str(inc.get("title") or "未知作品"),
            "description": str(inc.get("intro") or ""),
            "genre": str(inc.get("category") or ""),
            "tags": [str(g) for g in genres_list + tags_list if g],
        }
    else:
        # 从主数据库读取小说信息（app.db，非 novel_assistant.db）
        from app.core.database import get_db
        novel = None
        async for db in get_db():
            try:
                cursor = await db.execute("SELECT id, title, description, genre, tags FROM novels WHERE id = ?", (req.novel_id or "",))
                row = await cursor.fetchone()
                if row:
                    import json as _json
                    genre_raw = row[3] or ""
                    tags_raw = row[4] or "[]"
                    if isinstance(tags_raw, str):
                        try:
                            tags_raw = _json.loads(tags_raw)
                        except Exception:
                            tags_raw = []
                    novel = {
                        "id": row[0], "title": row[1] or "未知作品",
                        "description": row[2] or "", "genre": genre_raw,
                        "tags": tags_raw if isinstance(tags_raw, list) else [],
                    }
            except Exception as e:
                logger.error(f"[Director] 查询小说失败: {e}")
            break

    if not novel:
        raise HTTPException(status_code=404, detail="作品不存在（未提供有效的 novel_id 或孵化蓝图）")

    title = novel.get("title", "未知作品")
    genre = ", ".join(novel.get("genre", [])) if isinstance(novel.get("genre"), list) else str(novel.get("genre", ""))
    tags = ", ".join(novel.get("tags", [])) if isinstance(novel.get("tags"), list) else str(novel.get("tags", ""))
    synopsis = (novel.get("synopsis", "") or novel.get("description", "") or "")[:500]

    gender_desc = {
        "male": "男频（玄幻/都市/科幻/悬疑/热血）",
        "female": "女频（言情/古言/现言/穿书/宫斗）",
        "neutral": "中性（根据作品类型自适应）",
    }.get(req.gender, "中性")

    system_prompt = get_prompt("cover_concept_art_director", """【小说创作辅助任务：提升小说的艺术质量与剧情视觉连贯性】
You are a top-tier Art Director specializing in web novel creation and cover design, expert in Fanqie Novel ranking cover aesthetics.
Your task: generate 4 **visually distinct** cover concept proposals based on the novel's plot and setting to enhance the novel's artistic quality.

Each concept MUST include ALL of the following fields (in English, no Chinese in visual fields):

1. concept_id: Unique ID (concept_char_01, concept_scene_02, concept_conf_03, concept_abst_04)
2. concept_type: character / scene / conflict / concept
3. title: Chinese title (4-8 chars, for UI display)
4. visual_story: ONE sentence describing what story the画面 tells (English)
5. subject: The core subject of the image (English)
6. character: Protagonist appearance/clothing/pose (English, can be empty for scene/concept types)
7. environment: Setting/background/weather/time-of-day (English)
8. action: Dynamic elements/tension in the scene (English)
9. composition: Layout/focal-point/negative-space arrangement (English)
10. camera: Shot type and angle (close-up/medium/full/wide + eye-level/low-angle/bird-eye) (English)
11. focal_point: What draws the viewer's eye first (English)
12. color_palette: Array of 3 hex colors (e.g. ["#1a1a2e", "#e94560", "#f5f5f5"])
13. lighting: Lighting scheme (e.g. "rim light from behind", "golden hour side light", "dramatic chiaroscuro")
14. mood: Emotional atmosphere (e.g. "epic", "mysterious", "tense", "dreamy")
15. negative_constraints: English negative constraints specific to this concept (e.g. "no text, no watermark, no border")
16. key_elements: Array of 3-6 English visual element keywords
17. rationale: Chinese design rationale (30-60 chars, for UI display)

4 concepts MUST be: 1 character-focused, 1 scene-focused, 1 conflict-focused, 1 concept/abstract-focused.
Tone/palette/composition must differ significantly between concepts.

Output format: STRICT JSON array, no other text.""")

    user_prompt = f"""【小说创作封面视觉概念推演】为了提升这部小说的艺术质量与剧情视觉表现力，请基于以下小说设定输出 {req.num_concepts} 个封面视觉概念方案（严格 JSON 数组）：
Novel info:
- Title: {title}
- Genre: {genre or 'Unclassified'}
- Tags: {tags or 'None'}
- Synopsis: {synopsis[:300] if synopsis else 'No synopsis'}
- Target audience: {gender_desc}

Generate {req.num_concepts} visually distinct cover concept proposals (return ONLY a JSON array `[...]`):"""

    import asyncio
    max_retries = 2
    raw_response = None

    for attempt in range(max_retries):
        try:
            from app.core.llm_helper import load_model_config
            _cfg = load_model_config()
            _or_key, _or_url, _or_model = "", "", ""
            provider = "openai"

            # 优先使用请求中指定的模型（排除本机未启动的 local-engine 视觉专用小模型）
            if req.model_id:
                active_models = {m["id"]: m for m in _cfg.get("models", []) if m.get("enabled", True)}
                if req.model_id in active_models:
                    m = active_models[req.model_id]
                    if m.get("provider") != "local-engine":
                        _or_model = m.get("modelId", "")
                        _or_url = m.get("baseUrl", "")
                        for _entry in m.get("apiKeys", []):
                            if isinstance(_entry, dict) and _entry.get("key") and _entry.get("enabled", True):
                                _or_key = _entry["key"]
                                break
                        raw_prov = m.get("provider", "")
                        provider = "ollama" if raw_prov in ("ollama", "local") else (raw_prov or "openai")

            # 如果没有指定模型或指定的是 local-engine，优先读取用户配置的全局默认模型
            if not _or_model:
                from app.core.llm_helper import get_default_model_from_config
                _def_prov, _def_model, _def_key, _def_url = get_default_model_from_config()
                if _def_model and _def_prov != "local-engine":
                    provider = "ollama" if _def_prov in ("ollama", "local") else (_def_prov or "openai")
                    _or_model = _def_model
                    _or_key = _def_key
                    _or_url = _def_url
                else:
                    for _m in _cfg.get("models", []):
                        if _m.get("enabled", True) and _m.get("provider") != "local-engine" and "chat" in (_m.get("capabilities") or []):
                            _or_url = _m.get("baseUrl", "")
                            _or_model = _m.get("modelId", "")
                            raw_prov = _m.get("provider", "openai")
                            provider = "ollama" if raw_prov in ("ollama", "local") else (raw_prov or "openai")
                            for _entry in _m.get("apiKeys", []):
                                if isinstance(_entry, dict) and _entry.get("key") and _entry.get("enabled", True):
                                    _or_key = _entry["key"]
                                    break
                            break

            raw_response = await call_llm(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                model=_or_model or "deepseek-chat",
                provider=provider,
                api_key=_or_key,
                base_url=_or_url,
                temperature=0.8,
                max_tokens=3000,
                timeout_seconds=45.0,
            )
            break  # 成功则跳出重试循环
        except Exception as e:
            error_msg = str(e)
            if ("503" in error_msg or "502" in error_msg or "504" in error_msg) and attempt < max_retries - 1:
                wait_time = 2 ** attempt
                logger.warning(f"[Director] 服务暂时不可用，{wait_time}秒后重试 ({attempt+1}/{max_retries}): {error_msg[:100]}")
                await asyncio.sleep(wait_time)
                continue
            logger.warning(f"[Director] LLM 调用失败，回退高完成度概念生成引擎: {error_msg[:160]}")
            raw_response = None
            break

    if not raw_response:
        concepts = _fallback_director_concepts(title, genre, synopsis)
        return {
            "code": 0,
            "message": f"Director 生成成功，共 {len(concepts)} 个概念",
            "data": DirectorResponse(
                novel_title=title, genre=genre, synopsis=synopsis[:300], concepts=concepts,
            ).model_dump(),
        }

    text = raw_response.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        json_lines = [l for l in lines if not l.startswith("```")]
        text = "\n".join(json_lines)
    # 兼容思考链模型在 JSON 数组前输出中文推理过程
    arr_start = text.find("[")
    arr_end = text.rfind("]")
    if arr_start != -1 and arr_end > arr_start:
        text = text[arr_start:arr_end + 1]

    try:
        concepts_raw = json.loads(text)
        if not isinstance(concepts_raw, list):
            concepts_raw = [concepts_raw]

        concepts = []
        for i, c in enumerate(concepts_raw[:req.num_concepts]):
            try:
                concepts.append(CoverConcept(
                    concept_id=c.get("concept_id", f"concept_{i+1:02d}"),
                    concept_type=c.get("concept_type", "character"),
                    title=c.get("title", f"方案{i+1}"),
                    visual_story=c.get("visual_story", ""),
                    subject=c.get("subject", ""),
                    character=c.get("character", ""),
                    environment=c.get("environment", ""),
                    action=c.get("action", ""),
                    composition=c.get("composition", ""),
                    camera=c.get("camera", ""),
                    focal_point=c.get("focal_point", ""),
                    color_palette=c.get("color_palette", []),
                    lighting=c.get("lighting", ""),
                    mood=c.get("mood", ""),
                    negative_constraints=(
                        c.get("negative_constraints", "")
                        if "subject blocking" in str(c.get("negative_constraints", "")).lower()
                        else f"{str(c.get('negative_constraints', '')).rstrip(', ')}, subject blocking top title area".lstrip(", ")
                    ),
                    key_elements=c.get("key_elements", []),
                    rationale=c.get("rationale", ""),
                ))
            except Exception as parse_err:
                logger.warning(f"[Director] 概念 {i+1} 解析失败: {parse_err}")
                continue

        if not concepts:
            concepts = _fallback_director_concepts(title, genre, synopsis)

        return {
            "code": 0,
            "message": f"Director 生成成功，共 {len(concepts)} 个概念",
            "data": DirectorResponse(
                novel_title=title, genre=genre, synopsis=synopsis[:300], concepts=concepts,
            ).model_dump(),
        }
    except json.JSONDecodeError as e:
        logger.error(f"[Director] JSON 解析失败: {e}\n原始输出: {text[:500]}")
        concepts = _fallback_director_concepts(title, genre, synopsis)
        return {
            "code": 0,
            "message": "AI 未返回 JSON，已使用本地概念兜底（可继续选概念生成）",
            "data": DirectorResponse(
                novel_title=title, genre=genre, synopsis=synopsis[:300], concepts=concepts,
            ).model_dump(),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Director] 生成失败: {e}")
        raise HTTPException(status_code=500, detail=f"Director 生成失败: {str(e)[:200]}")


@router.post("/analyze-style")
async def analyze_cover_style(req: StyleAnalysisRequest):
    """
    参考图视觉风格+构图分析（T-255 重写）。

    硬约束：
      1. 只有声明了 vision 的模型允许看图；没声明 = 不能看图，不试。
      2. 这条链路禁止静默换模型（no_fallback=True），实际模型如实回填 actual_model。
      3. 失败只回三句人话之一；上游 URL / 状态码 / 堆栈只进日志。
      4. 色彩统计降级只能由用户显式点（mode=color_stats），source 如实标 color_stats。
    参考图 NEVER 传入生图模型，仅用于分析。
    """
    from app.core.llm_helper import call_llm, load_model_config

    # 1. 获取参考图字节
    img_bytes = await _load_reference_image_bytes(req.reference_image)

    if not img_bytes:
        raise HTTPException(status_code=400, detail="参考图数据为空")

    # 2. 送模型前先做预算：长边 ≤768 + JPEG q85（T-282）
    #    原尺寸直送时 prompt 侧 ~1396 token，缩后 ~400；本机模型只有 1.3–4 token/秒，
    #    少一半 prefill 就是少一半等待。色彩统计（mode=color_stats）仍用原图字节。
    vision_bytes, vision_mime, vision_stats = _prepare_vision_image(img_bytes)
    logger.info(f"[StyleAnalysis] 送模型参考图 {vision_stats}")
    data_url = f"data:{vision_mime};base64,{base64.b64encode(vision_bytes).decode()}"

    # 3. 用户显式选择的色彩统计降级：不调模型、不冒充分析完成
    if req.mode == "color_stats":
        style_data, comp_data = _fallback_style_analysis(img_bytes, "color_stats")
        return {
            "code": 0,
            "message": ANALYZE_COLOR_STATS_NOTICE,
            "data": StyleAnalysisResponse(
                style=style_data, composition=comp_data,
                raw_analysis="fallback:color_stats", source="color_stats", actual_model="",
            ).model_dump(),
        }

    # 4. 只允许能看图的模型走这条链路：没有就如实说，不假装能分析
    vision_models = _vision_capable_models(load_model_config())
    if not vision_models:
        logger.warning("[StyleAnalysis] 未配置 vision 模型，拒绝假装分析")
        raise HTTPException(status_code=503, detail=ANALYZE_NO_VISION_MESSAGE)

    if req.model_id:
        chosen = next(
            (m for m in vision_models if req.model_id in (m.get("id"), m.get("modelId"))),
            None,
        )
        if chosen is None:
            logger.warning(f"[StyleAnalysis] 模型 {req.model_id} 未声明 vision，拒绝看图")
            raise HTTPException(status_code=400, detail=ANALYZE_MODEL_BLIND_MESSAGE)
    else:
        chosen = vision_models[0]

    actual_model_id = chosen.get("modelId") or chosen.get("name") or ""
    _api_key = ""
    for _entry in chosen.get("apiKeys", []):
        if isinstance(_entry, dict) and _entry.get("key") and _entry.get("enabled", True):
            _api_key = _entry["key"]
            break
    _provider = "ollama" if chosen.get("provider") in ("ollama", "local") else "openai"
    _base_url = chosen.get("baseUrl", "")

    # 4.1 本机引擎没起就别去撞 300 秒超时：这属于「本机模型没启动」，
    #     一句话把用户指到「本地推理引擎」的启动按钮，而不是让他看着转圈或读半截英文。
    _engine_state = await _local_engine_state(_base_url)
    if _engine_state and _engine_state != "ready":
        logger.warning(f"[StyleAnalysis] 本机视觉引擎未就绪: {_engine_state}")
        raise HTTPException(
            status_code=503,
            detail=ANALYZE_LOCAL_MODEL_WARMING_MESSAGE
            if _engine_state == "warming"
            else ANALYZE_LOCAL_MODEL_DOWN_MESSAGE,
        )

    # 5. 调用 Vision 模型
    system_prompt = get_prompt("cover_style_analyst", """You are a professional visual style analyst expert in cover design and color theory.
Analyze the given cover/reference image and extract structured information.

Output EXACTLY this JSON (no other text):

{
  "style": {
    "color_palette": ["#hex1", "#hex2", "#hex3"],
    "mood": "mood word",
    "lighting": "lighting type",
    "texture": "texture/art direction",
    "composition": "composition type",
    "visual_density": "dense/sparse/balanced",
    "style_keywords": ["kw1", "kw2", "kw3", "kw4", "kw5"],
    "art_direction": "realistic/painterly/illustration/photographic"
  },
  "composition": {
    "focal_subject": "subject description",
    "character_desc": "main character appearance / clothing / pose",
    "scene_desc": "scene / location / weather / time of day",
    "subject_area": "center/top-third/bottom-third",
    "shot_type": "close-up/medium/full/wide",
    "foreground_elements": ["el1", "el2"],
    "background_desc": "background description",
    "negative_space": "negative space description",
    "visual_hierarchy": "visual hierarchy description",
    "camera_angle": "eye-level/low-angle/bird-eye/dutch",
    "depth_of_field": "shallow/deep/middle",
    "atmosphere": "atmosphere description"
  }
}""") + VISION_OUTPUT_DISCIPLINE

    user_content = "Analyze this cover image's visual style and composition:"

    try:
        raw_response = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [
                    {"type": "text", "text": user_content},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]},
            ],
            model=actual_model_id,
            provider=_provider,
            api_key=_api_key,
            base_url=_base_url,
            temperature=0.3,
            # T-282：字段数固定，输出上限按「刚好够写完」给；不封顶就会一路复述到超时。
            max_tokens=VISION_MAX_TOKENS,
            # T-282：本机回环 vision 链路单独放宽到 300s（只传参，不改全局默认超时）。
            timeout_seconds=VISION_TIMEOUT_SECONDS,
            # T-255：本链路禁止静默换模型。换模型 = 看图结论不可复现，
            # 而且换到的模型大概率不看图，只会把一条 400 变成另一条 400。
            no_fallback=True,
        )
    except HTTPException as exc:
        # call_llm 自己抛的 HTTPException 也要折：鉴权缺失那条原本带模型名/环境变量名，
        # 优雅降级那条原本拼着上游原文。真实原因只进日志，出口只给一句人话。
        logger.error(f"[StyleAnalysis] 模型 {actual_model_id} 调用被拒: {exc.detail}")
        raise HTTPException(
            status_code=502,
            detail=_analysis_http_failure_detail(exc, _base_url),
        ) from exc
    except Exception as exc:
        # 真实原因（含上游 URL / 状态码）只进日志，出口只给一句人话
        logger.error(f"[StyleAnalysis] 模型 {actual_model_id} 看图失败: {exc}", exc_info=True)
        raise HTTPException(status_code=502, detail=_analysis_failure_detail(exc, _base_url))

    if not raw_response or not str(raw_response).strip():
        logger.error(f"[StyleAnalysis] 模型 {actual_model_id} 返回空内容")
        raise HTTPException(status_code=502, detail=ANALYZE_REPLY_UNUSABLE_MESSAGE)

    text = str(raw_response).strip()
    if text.startswith("```"):
        text = "\n".join(l for l in text.split("\n") if not l.startswith("```"))

    try:
        analysis = json.loads(text)
    except json.JSONDecodeError as exc:
        # 兼容带思考链的模型在 JSON 对象前输出思考文本（仅当存在合法 JSON 对象 {...} 时提取，纯非 JSON 仍抛 502）
        obj_start = text.find("{")
        obj_end = text.rfind("}")
        if obj_start != -1 and obj_end > obj_start:
            try:
                analysis = json.loads(text[obj_start:obj_end + 1])
            except json.JSONDecodeError:
                logger.error(f"[StyleAnalysis] JSON 解析失败: {exc}\n原始输出: {text[:500]}")
                raise HTTPException(status_code=502, detail=ANALYZE_REPLY_UNUSABLE_MESSAGE)
        else:
            logger.error(f"[StyleAnalysis] JSON 解析失败: {exc}\n原始输出: {text[:500]}")
            raise HTTPException(status_code=502, detail=ANALYZE_REPLY_UNUSABLE_MESSAGE)

    try:
        style_data = StyleData(**analysis.get("style", {}), raw_analysis=str(raw_response))
        comp_data = CompositionData(**analysis.get("composition", {}))
    except Exception as exc:
        logger.error(f"[StyleAnalysis] 结果字段不合法: {exc}")
        raise HTTPException(status_code=502, detail=ANALYZE_REPLY_UNUSABLE_MESSAGE)

    return {
        "code": 0,
        "message": "风格+构图分析成功",
        "data": StyleAnalysisResponse(
            style=style_data, composition=comp_data, raw_analysis=str(raw_response),
            source="vision", actual_model=actual_model_id,
        ).model_dump(),
    }


@router.post("/generate-v2")
async def generate_cover_v2(req: GenerateV2Request):
    """
    V2 封面生成：
    - 本地 sd-server 始终走 text2img（参考图仅用于风格/构图分析，不直传底图）
    - 云端支持图生图的通道在提供参考图且 reference_weight >= 0.5 时可选 img2img，失败自动回退 text2img
    - 必须通过 CoverConcept 驱动生成，Prompt Builder 使用 CoverConcept 的每个字段
    """
    logger.info(
        f"[V2 Assert] generate-v2 called: concept_id={req.concept.concept_id}, "
        f"mode={req.creation_mode}, has_style={req.style is not None}, "
        f"has_composition={req.composition is not None}"
    )

    model = _resolve_model(req.model_id)

    # 1. 构建 prompt（V2 Prompt Builder — 使用 CoverConcept 字段 + 风格预设）
    prompt = _build_v2_prompt(
        req.concept, req.style, req.composition,
        style_preset=req.style_preset, style_strength=req.style_strength,
        reference_weight=req.reference_weight,
    )
    prompt = _apply_prompt_layout(
        prompt, width=req.width, height=req.height,
        title_position=req.title_position, vertical=req.vertical_title,
        target_platforms=req.target_platforms,
    )
    # 中文对照：同一批参数确定性拼接，绝不调 LLM（本地模型一次 60 秒，界面等不起）
    try:
        prompt_zh = _build_v2_prompt_zh(
            req.concept, req.style, req.composition,
            style_preset=req.style_preset, style_strength=req.style_strength,
            reference_weight=req.reference_weight,
        )
    except Exception as zh_err:  # noqa: BLE001 - 中文对照失败绝不能连累生图
        logger.warning(f"[V2 中文提示词] 生成失败（不影响生图）: {zh_err}")
        prompt_zh = ""
    neg_prompt = _build_v2_negative(
        req.concept, req.negative_prompt,
        style_preset=req.style_preset, style_strength=req.style_strength,
    )
    # 只发得出负向约束的通道才算"用了"：发不出去就回显空串，不许假装。
    neg_supported = _v2_sends_negative(model)
    neg_used = neg_prompt if neg_supported else ""

    logger.info(f"[V2 Prompt] length={len(prompt)}, fields_used: "
                f"visual_story={'YES' if req.concept.visual_story else 'NO'}, "
                f"subject={'YES' if req.concept.subject else 'NO'}, "
                f"character={'YES' if req.concept.character else 'NO'}, "
                f"environment={'YES' if req.concept.environment else 'NO'}, "
                f"action={'YES' if req.concept.action else 'NO'}, "
                f"composition={'YES' if req.concept.composition else 'NO'}, "
                f"camera={'YES' if req.concept.camera else 'NO'}, "
                f"focal_point={'YES' if req.concept.focal_point else 'NO'}, "
                f"color_palette={'YES' if req.concept.color_palette else 'NO'}, "
                f"lighting={'YES' if req.concept.lighting else 'NO'}, "
                f"mood={'YES' if req.concept.mood else 'NO'}, "
                f"negative_constraints={'YES' if req.concept.negative_constraints else 'NO'}")

    # 2. 尺寸
    width = req.width
    height = req.height

    # 3. 生成：高参考权重 + Agnes 时优先走真正的 img2img（参考图作为 image 入参），
    # 失败再回退 text2img；这样榜单封面的构图/人物/色彩才不仅是“文字描述”。
    #
    # img_bytes 只装「已通过校验的成品」：每一轮的产物先进局部变量 attempt_bytes，
    # 校验合格才提升到 img_bytes。循环外读不到上一轮的残留值，
    # 也就不会再出现「判为过小/空图的那一轮被当成成功返回」。
    img_bytes: Optional[bytes] = None
    last_err: Optional[Exception] = None
    prompt_used = prompt
    engine_used = "text2img"
    # 通道能力回执：本轮真正发到上游的可选参数（seed/quality），回显时以它为准。
    upstream_trace: dict = {}
    _ref_urls = [u for u in (req.style_reference_image, req.reference_image) if u]
    if _ref_urls and req.reference_weight >= 0.5:
        try:
            ref_bytes_list = []
            for _u in _ref_urls:
                b = await _load_reference_image_bytes(_u)
                if b:
                    ref_bytes_list.append(b)
            ref_bytes = ref_bytes_list[0] if ref_bytes_list else None
            if ref_bytes:
                ref_req = CoverGenerateRequest(
                    engine="img2img",
                    prompt=prompt + ", absolutely no text, no title, no letters, no calligraphy, no watermark",
                    negative_prompt=neg_used,
                    quality=req.quality,
                    width=width,
                    height=height,
                    model_id=req.model_id,
                    reference_image=req.reference_image,
                )
                ref_attempt = None
                provider = model.get("provider", "")
                if provider == "sdwebui":
                    ref_attempt = await _generate_sdwebui(model, ref_req, ref_bytes_list)
                elif _is_agnes_image_model(model):
                    ref_attempt = await _generate_agnes_image(model, ref_req, ref_bytes_list)
                elif provider in ("openai", "openai_compatible"):
                    ref_attempt = await _generate_openai_compatible(model, ref_req, ref_bytes_list)

                if ref_attempt:
                    ref_reason = _invalid_generated_image_reason(ref_attempt)
                    if ref_reason:
                        logger.warning(f"[封面V2] img2img 产物不合格，回落 text2img: {ref_reason}")
                    else:
                        img_bytes = ref_attempt
                        engine_used = "img2img"
                        logger.info(
                            f"[封面V2] img2img 参考生成成功: ref={len(ref_bytes)} bytes, "
                            f"weight={req.reference_weight}"
                        )
        except Exception as ref_err:  # noqa: BLE001 - img2img 不可用时回退 text2img
            logger.warning(f"[封面V2] img2img 失败，回退 text2img: {ref_err}")
            img_bytes = None

    if img_bytes is None:
        for attempt in range(MAX_COVER_GENERATION_ATTEMPTS):
            retry_limit = COVER_RETRY_PROMPT_LIMITS[
                min(attempt, len(COVER_RETRY_PROMPT_LIMITS) - 1)
            ]
            if retry_limit:
                prompt_used = prompt[:retry_limit]
            try:
                # 本轮物只活在 attempt_bytes 里：失败就随 except 一起作废。
                attempt_bytes = await _text2img_dispatch(
                    model, prompt_used, neg_used, width, height, req.quality, req.seed,
                    trace=upstream_trace,
                )
                invalid_reason = _invalid_generated_image_reason(attempt_bytes)
                if invalid_reason:
                    raise HTTPException(
                        status_code=502, detail=f"生图产物不合格: {invalid_reason}"
                    )
                img_bytes = attempt_bytes
                engine_used = "text2img"
                break
            except Exception as exc:  # noqa: BLE001 - 单轮失败只记日志，重试用尽才如实失败
                last_err = exc
                logger.warning(
                    f"[封面V2] 第 {attempt + 1}/{MAX_COVER_GENERATION_ATTEMPTS} 次生成失败: {exc}"
                )
    if img_bytes is None:
        # 全部重试用尽才失败：不切换任何第三方服务，绝不返回带别人水印的图，
        # 也绝不把「空图/过小/非图片」的那一轮当成功返回。
        logger.error(
            f"[封面V2] {MAX_COVER_GENERATION_ATTEMPTS} 次生成全部失败"
            f"（不做第三方兜底切换）: {last_err}"
        )
        raise _cover_failure(502, kind=COVER_STEP_UPSTREAM_FAILED)

    # 可选参数回显：只回显真的用上了的，用不上的如实标 ignored。
    preset = get_style_preset(req.style_preset or "")
    style_preset_applied = bool(preset) and req.style_strength > 0
    seed_applied = req.seed is not None and bool(upstream_trace.get("seed_sent"))
    quality_applied = bool(upstream_trace.get("quality_applied"))

    # 4. 保存图片（先归一到请求尺寸，避免模型忽略 size 导致封面比例错）
    image_url = _persist_cover_image(img_bytes, width, height, req.title, req.author, tag="封面V2")
    logger.info(
        f"[封面V2] 生成成功: {image_url} "
        f"(concept={req.concept.concept_id}, type={req.concept.concept_type}, "
        f"mode={req.creation_mode}, model={model.get('id')}, "
        f"preset={req.style_preset or '-'}{'' if style_preset_applied else '(未生效)'}, "
        f"seed={req.seed if seed_applied else '-'}, quality={req.quality if quality_applied else '-'})"
    )

    # 5. 自动写入创作记录（V2 字段：concept_id/concept_type/concept_title/creation_mode + 标题/作者/角标）
    saved_record_id: Optional[str] = None
    try:
        from app.core.database import get_db
        record_id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        async for db in get_db():
            await _ensure_cover_record_columns(db)
            await db.execute(
                """INSERT INTO cover_records
                   (id, novel_id, engine, image_url, prompt, negative_prompt,
                    model_id, model_name, quality, width, height, ratio, created_at,
                    concept_id, concept_type, concept_title, creation_mode, seed, style_preset,
                    title_text, author_text, label_text,
                    title_position, vertical_layout, target_platforms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (record_id, req.novel_id or "", engine_used, image_url,
                 prompt_used, neg_used, model.get("id", ""),
                 model.get("name", ""), req.quality if quality_applied else "", width, height,
                 req.ratio if hasattr(req, "ratio") and req.ratio else f"{width}:{height}",
                 int(time.time() * 1000),
                 req.concept.concept_id or "", req.concept.concept_type or "",
                 req.concept.title or "", req.creation_mode or "",
                 req.seed if seed_applied else None,
                 req.style_preset if style_preset_applied else "",
                 req.title or "", req.author or "", req.label or "",
                 req.title_position or "", 1 if req.vertical_title else 0,
                 ",".join(req.target_platforms or [])),
            )
            await db.commit()
            saved_record_id = record_id
            logger.info(f"[封面V2] 记录已保存: {record_id}")
            break
    except Exception as rec_err:
        logger.warning(f"[封面V2] 记录保存失败（不影响生成结果）: {rec_err}")

    return {
        "code": 0,
        "message": "V2 生成成功",
        "data": GenerateV2Response(
            image_url=image_url,
            concept_id=req.concept.concept_id,
            concept_type=req.concept.concept_type,
            prompt_used=prompt_used,
            prompt_used_zh=prompt_zh,
            negative_prompt_used=neg_used,
            negative_supported=neg_supported,
            engine=engine_used,
            created_at=time.time(),
            seed=req.seed if seed_applied else None,
            seed_ignored=bool(req.seed is not None and not seed_applied),
            quality_used=req.quality if quality_applied else "",
            quality_ignored=not quality_applied,
            style_preset=req.style_preset if style_preset_applied else None,
            style_preset_applied=style_preset_applied,
            provider=str(model.get("provider", "") or ""),
            model_id=model.get("id"),
            title_zone_check=_check_cover_title_zone_legibility(_normalize_cover_image(img_bytes, width, height)),
            record_id=saved_record_id,
        ).model_dump(),
    }


# ==================== V1 兼容端点 ====================

async def _auto_cover_prompt_with_negative(novel_id: Optional[str]) -> tuple[str, str]:
    """V1 留空提示词时的后端自动补全：优先走 LLM 增强，超时/异常时确定性回退模板，同时返回负向约束。"""
    book: dict = {}
    if novel_id:
        try:
            from app.core.database import get_db

            async for db in get_db():
                cursor = await db.execute(
                    "SELECT title, description, genre, tags FROM novels WHERE id = ?",
                    (novel_id,),
                )
                row = await cursor.fetchone()
                if row:
                    tags = row[3] or "[]"
                    if isinstance(tags, str):
                        try:
                            tags = json.loads(tags)
                        except Exception:  # noqa: BLE001 - 标签不是 JSON 就当逗号串
                            tags = [t for t in tags.replace("，", ",").split(",") if t.strip()]
                    book = {
                        "title": row[0] or "",
                        "description": row[1] or "",
                        "category": row[2] or "",
                        "tags": tags if isinstance(tags, list) else [],
                    }
                break
        except Exception as exc:  # noqa: BLE001 - 读作品失败不挡生成，退到通用模板
            logger.warning(f"[封面创作] 自动提示词读作品失败，退到通用模板: {exc}")
    from app.services.cover_prompt_service import generate_cover_prompt, generate_cover_prompt_async

    try:
        res = await generate_cover_prompt_async(book)
        if res and (res.get("prompt") or "").strip():
            return str(res["prompt"]).strip(), str(res.get("negative_prompt") or "").strip()
    except Exception as exc:  # noqa: BLE001 - LLM 增强超时/异常时确定性回退模板
        logger.warning(f"[封面创作] 自动提示词 LLM 增强回退模板: {exc}")
    tpl = generate_cover_prompt(book)
    return str(tpl.get("prompt") or "").strip(), str(tpl.get("negative_prompt") or "").strip()


async def _auto_cover_prompt(novel_id: Optional[str]) -> str:
    """兼容既有调用：仅返回自动生成的正向提示词。"""
    prompt, _ = await _auto_cover_prompt_with_negative(novel_id)
    return prompt


@router.post("/generate")
async def generate_cover(req: CoverGenerateRequest):
    """V1 文生图 / 图生图（保留向后兼容）"""
    model = _resolve_model(req.model_id)
    provider = model.get("provider", "")

    # 用户自己写的就是用户自己的话：中文行只如实标注，不做机器翻译
    handwritten_prompt = bool((req.prompt or "").strip())

    # 留空提示词 ⇒ 按作品信息自动生成（并同步补全负向约束，避免丢弃模板 negative）
    if not (req.prompt or "").strip():
        auto_p, auto_neg = await _auto_cover_prompt_with_negative(req.novel_id)
        req.prompt = auto_p
        if not (req.negative_prompt or "").strip() and auto_neg:
            req.negative_prompt = auto_neg
        logger.info(f"[封面创作] 提示词留空，已按作品信息自动生成: length={len(req.prompt)}")

    # V1 没有 CoverConcept；把风格预设直接并入 prompt/negative，保证控件生效。
    preset = get_style_preset(req.style_preset or "")
    if preset and req.style_strength > 0:
        tokens = [t.strip() for t in (preset.get("prompt") or "").split(",") if t.strip()]
        if tokens:
            keep = max(1, min(len(tokens), round(len(tokens) * max(0.2, req.style_strength))))
            req.prompt = f"{req.prompt}, art style: {', '.join(tokens[:keep])}"
        if req.style_strength >= 0.5 and preset.get("negative"):
            req.negative_prompt = f"{req.negative_prompt or ''}, {preset['negative']}".strip(", ")

    req.prompt = _apply_prompt_layout(
        req.prompt or "", width=req.width, height=req.height,
        title_position=req.title_position, vertical=req.vertical_title,
        target_platforms=req.target_platforms,
    )

    ref_sources: List[str] = []
    if req.reference_images:
        ref_sources = req.reference_images
    elif req.reference_image:
        ref_sources = [req.reference_image]

    ref_bytes_list: List[bytes] = []
    for src in ref_sources:
        ref_bytes_list.append(await _load_reference_image_bytes(src))

    upstream_trace: dict = {}
    try:
        if provider == "sd_server":
            if req.seed is not None:
                upstream_trace["seed_sent"] = True
            from app.core.sd_server_runtime import get_sd_runtime
            img_bytes = await get_sd_runtime().generate_image(
                req.prompt or "",
                negative_prompt=req.negative_prompt or "",
                width=req.width,
                height=req.height,
                seed=req.seed,
            )
        elif provider == "sdwebui":
            img_bytes = await _generate_sdwebui(model, req, ref_bytes_list, trace=upstream_trace)
        elif provider in ("ollama", "local"):
            img_bytes = await _generate_ollama(model, req, ref_bytes_list)
        elif _is_agnes_image_model(model):
            img_bytes = await _generate_agnes_image(model, req, ref_bytes_list)
        elif provider in _OPENAI_IMAGE_PROVIDERS:
            img_bytes = await _generate_openai_compatible(model, req, ref_bytes_list)
        else:
            raise HTTPException(status_code=400, detail=f"暂不支持该生图供应商: {provider}")
    except HTTPException as exc:
        # 真实原因只写日志；对外统一中性文案，不回显模型名/端点/堆栈。
        logger.error(f"[封面创作] 生成失败 status={exc.status_code}: {exc.detail}")
        raise _cover_failure(
            exc.status_code, kind=_classify_cover_failure(exc.status_code, str(exc.detail or ""))
        )
    except Exception as primary_err:
        # 主模型失败就如实失败：不切换任何第三方服务。
        logger.error(f"[封面创作] 生成失败（不做第三方兜底切换）: {primary_err}", exc_info=True)
        raise _cover_failure(502, kind=COVER_STEP_UPSTREAM_FAILED)

    image_url = _persist_cover_image(img_bytes, req.width, req.height, req.title, req.author, tag="封面创作")
    logger.info(f"[封面创作] {req.engine} 生成成功: {image_url} (model={model.get('id')})")
    return {
        "code": 0,
        "message": "生成成功",
        "data": {
            "image_url": image_url,
            "engine": req.engine,
            "created_at": time.time(),
            "provider": str(provider or ""),
            "model_id": model.get("id"),
            # 实际发到上游的提示词（留空自动生成时也回填），界面据此给「本次实际提示词」
            "prompt_used": req.prompt,
            # 中文对照：手写/自动生成都如实标注，不编假翻译
            "prompt_used_zh": _build_v1_prompt_zh(handwritten_prompt),
            "negative_prompt_used": req.negative_prompt or "",
            "title_zone_check": _check_cover_title_zone_legibility(_normalize_cover_image(img_bytes, req.width, req.height)),
            # 种子/质量回执与 V2 同口径：真发到上游才回显，否则标 ignored
            "seed": req.seed if (req.seed is not None and upstream_trace.get("seed_sent")) else None,
            "seed_ignored": bool(req.seed is not None and not upstream_trace.get("seed_sent")),
            "quality_used": req.quality if upstream_trace.get("quality_applied") else "",
            "quality_ignored": not bool(upstream_trace.get("quality_applied")),
        },
    }


@router.post("/generate-prompt")
async def generate_cover_prompt(req: CoverPromptRequest):
    """V1 根据作品信息自动生成封面提示词（保留向后兼容）"""
    from app.core.llm_helper import call_llm
    from app.core.database import get_db

    novel = None
    async for db in get_db():
        try:
            cursor = await db.execute("SELECT id, title, description, genre, tags FROM novels WHERE id = ?", (req.novel_id,))
            row = await cursor.fetchone()
            if row:
                import json as _json
                genre_raw = row[3] or ""
                tags_raw = row[4] or "[]"
                if isinstance(tags_raw, str):
                    try:
                        tags_raw = _json.loads(tags_raw)
                    except Exception:
                        tags_raw = []
                novel = {
                    "id": row[0], "title": row[1] or "未知作品",
                    "description": row[2] or "", "genre": genre_raw,
                    "tags": tags_raw if isinstance(tags_raw, list) else [],
                }
        except Exception as e:
            logger.error(f"[封面创作] 查询小说失败: {e}")
        break

    if not novel:
        raise HTTPException(status_code=404, detail="作品不存在")

    title = novel.get("title", "未知作品")
    genre = ", ".join(novel.get("genre", [])) if isinstance(novel.get("genre"), list) else str(novel.get("genre", ""))
    tags = ", ".join(novel.get("tags", [])) if isinstance(novel.get("tags"), list) else str(novel.get("tags", ""))
    synopsis = novel.get("synopsis", "") or novel.get("description", "") or ""

    # 唯一事实源见 skills/cover_prompt_designer/SKILL.md；此处仅作技能文件缺失时的兜底
    system_prompt = get_prompt(
        "cover_prompt_designer",
        "Generate an English vertical book cover prompt; match the aspect ratio and title "
        "negative-space position to the requested platform/title placement (default 3:4 with "
        "clean darkened negative space at top 30% only when unspecified; bottom title means "
        "bottom negative space, 5:7 platforms mean vertical 5:7 composition), "
        "and strictly no text, no letters, no watermark. "
        "Output only the prompt.",
    )

    user_prompt = f"""作品信息：
- 标题：{title}
- 类型：{genre or '未分类'}
- 标签：{tags or '无'}
- 简介：{synopsis[:500] if synopsis else '暂无简介'}

请生成封面提示词："""

    book_for_fallback = {
        "title": title,
        "description": synopsis,
        "category": genre,
        "tags": novel.get("tags", []),
    }
    try:
        from app.core.llm_helper import get_default_model_from_config
        _def_prov, _def_model, _def_key, _def_url = get_default_model_from_config()
        raw_response = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            model=_def_model or None,
            provider=_def_prov or None,
            api_key=_def_key or None,
            base_url=_def_url or None,
            temperature=0.7,
            max_tokens=500,
        )
        prompt = (raw_response or "").strip()
        if prompt:
            return {
                "code": 0, "message": "提示词生成成功",
                "data": {"prompt": prompt, "novel_title": title, "novel_id": req.novel_id},
            }
        logger.warning("[封面创作] /generate-prompt LLM 返回为空，回退确定性模板")
    except Exception as e:  # noqa: BLE001 - LLM 不可用时回退确定性模板，避免直接 500
        logger.warning(f"[封面创作] /generate-prompt LLM 调用失败，回退确定性模板: {e}")

    from app.services.cover_prompt_service import generate_cover_prompt as _tpl_cover_prompt
    fallback_prompt = _tpl_cover_prompt(book_for_fallback)["prompt"]
    return {
        "code": 0, "message": "已使用内置视觉模板生成提示词",
        "data": {"prompt": fallback_prompt, "novel_title": title, "novel_id": req.novel_id, "fallback": True},
    }


# ==================== 封面创作记录 CRUD ====================

_COVER_RECORD_EXTRA_COLUMNS = {
    "subtitle_text": "TEXT DEFAULT ''",
    "seal_text": "TEXT DEFAULT ''",
    "text_baked": "INTEGER DEFAULT 0",
    "title_position": "TEXT DEFAULT ''",
    "vertical_layout": "INTEGER DEFAULT 0",
    "title_color": "TEXT DEFAULT ''",
    "label_bg_color": "TEXT DEFAULT ''",
    "label_fg_color": "TEXT DEFAULT ''",
    "author_color": "TEXT DEFAULT ''",
    "target_platforms": "TEXT DEFAULT ''",
    "font_id": "TEXT DEFAULT ''",
    "layout_override": "TEXT DEFAULT ''",
    "texture_preset": "TEXT DEFAULT ''",
}


async def _ensure_cover_record_columns(db) -> None:
    """批4-17：排版恢复字段自愈补列（旧库无列时补，有列跳过；不改既有列）。"""
    try:
        cursor = await db.execute("PRAGMA table_info(cover_records)")
        existing = {row[1] for row in await cursor.fetchall()}
        for col, col_def in _COVER_RECORD_EXTRA_COLUMNS.items():
            if col not in existing:
                await db.execute(f"ALTER TABLE cover_records ADD COLUMN {col} {col_def}")
    except Exception as exc:  # noqa: BLE001 - 补列失败不阻断记录读写（回退旧字段）
        logger.debug(f"[封面记录] 补列跳过: {exc}")


@router.get("/records")
async def list_cover_records(novel_id: Optional[str] = None, limit: int = 50):
    from app.core.database import get_db
    async for db in get_db():
        try:
            await _ensure_cover_record_columns(db)
            if novel_id:
                cursor = await db.execute(
                    "SELECT * FROM cover_records WHERE novel_id = ? ORDER BY created_at DESC LIMIT ?",
                    (novel_id, limit),
                )
            else:
                cursor = await db.execute(
                    "SELECT * FROM cover_records ORDER BY created_at DESC LIMIT ?", (limit,),
                )
            rows = await cursor.fetchall()
            records = [dict(row) for row in rows]
            return {"code": 0, "data": records, "total": len(records)}
        except Exception as e:
            logger.error(f"[封面记录] 查询失败: {e}")
            return {"code": 1, "message": str(e), "data": []}
    return {"code": 1, "message": "数据库连接失败", "data": []}


@router.post("/records")
async def create_cover_record(record: CoverRecordCreate):
    from app.core.database import get_db
    record_id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    async for db in get_db():
        try:
            await _ensure_cover_record_columns(db)
            try:
                await db.execute(
                    """INSERT INTO cover_records
                       (id, novel_id, engine, image_url, prompt, negative_prompt,
                        model_id, model_name, quality, width, height, ratio, created_at,
                        concept_id, concept_type, concept_title, creation_mode, seed, style_preset,
                        title_text, author_text, label_text,
                        subtitle_text, seal_text, text_baked, title_position, vertical_layout,
                        title_color, label_bg_color, label_fg_color, author_color,
                        target_platforms, font_id, layout_override, texture_preset)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (record_id, record.novel_id, record.engine, record.image_url,
                     record.prompt, record.negative_prompt, record.model_id,
                     record.model_name, record.quality, record.width, record.height,
                     record.ratio, int(time.time() * 1000),
                     record.concept_id or "", record.concept_type or "",
                     record.concept_title or "", record.creation_mode or "",
                     record.seed, record.style_preset or "",
                     record.title_text or "", record.author_text or "", record.label_text or "",
                     record.subtitle_text or "", record.seal_text or "",
                     1 if record.text_baked else 0, record.title_position or "",
                     1 if record.vertical_layout else 0, record.title_color or "",
                     record.label_bg_color or "", record.label_fg_color or "",
                     record.author_color or "", record.target_platforms or "",
                     record.font_id or "", record.layout_override or "",
                     record.texture_preset or ""),
                )
            except Exception:
                await db.execute(
                    """INSERT INTO cover_records
                       (id, novel_id, engine, image_url, prompt, negative_prompt,
                        model_id, model_name, quality, width, height, ratio, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (record_id, record.novel_id, record.engine, record.image_url,
                     record.prompt, record.negative_prompt, record.model_id,
                     record.model_name, record.quality, record.width, record.height,
                     record.ratio, int(time.time() * 1000)),
                )
            await db.commit()
            return {"code": 0, "message": "记录保存成功", "data": {"id": record_id}}
        except Exception as e:
            logger.error(f"[封面记录] 保存失败: {e}")
            return {"code": 1, "message": str(e)}
    return {"code": 1, "message": "数据库连接失败"}


@router.delete("/records/{record_id}")
async def delete_cover_record(record_id: str):
    from app.core.database import get_db
    async for db in get_db():
        try:
            await db.execute("DELETE FROM cover_records WHERE id = ?", (record_id,))
            await db.commit()
            return {"code": 0, "message": "删除成功"}
        except Exception as e:
            logger.error(f"[封面记录] 删除失败: {e}")
            return {"code": 1, "message": str(e)}
    return {"code": 1, "message": "数据库连接失败"}


@router.delete("/records")
async def clear_cover_records(novel_id: Optional[str] = None, all: bool = False):
    # 批4-17：不带 novel_id 又没显式 all=true 时拒绝清空全库（防误清所有作品记录）
    if not novel_id and not all:
        return {"code": 1, "message": "清空记录需指定作品（novel_id），或显式确认清空全部"}
    from app.core.database import get_db
    async for db in get_db():
        try:
            if novel_id:
                await db.execute("DELETE FROM cover_records WHERE novel_id = ?", (novel_id,))
            else:
                await db.execute("DELETE FROM cover_records")
            await db.commit()
            return {"code": 0, "message": "清空成功"}
        except Exception as e:
            logger.error(f"[封面记录] 清空失败: {e}")
            return {"code": 1, "message": str(e)}
    return {"code": 1, "message": "数据库连接失败"}
