"""
本地模型推荐引擎
根据 GPU 显存自动分级推荐 GGUF 格式的端侧模型。
数据来源：魔搭社区 (ModelScope) GGUF 官方仓库。
下载链接使用 ModelScope 流式 API 直达通道。

新增：全网 GGUF 模型远程检索 + 本地硬件兼容性自动评估。
"""

import os
import re
import sys
import httpx
import logging
import asyncio
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from app.services import vram_estimate as _vram

logger = logging.getLogger(__name__)

# ============================================================
# ModelScope 直链构造：URL 一律由「仓库 + 真实文件名」推导，禁止手写
# ============================================================
# 手写直链出过事：modelscope 仓库里的文件名是全小写
# （qwen2.5-0.5b-instruct-q4_k_m.gguf），GLM/MiniCPM 用点号分隔量化后缀
# （glm-4-9b-chat-1m.Q4_K.gguf），7B/14B 的 q4_k_m 还是分片发布
# （qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf）。因此直链只允许从文件名生成，
# 分片命名由 parse_shard 校验，杜绝再拼出 404。
MODELSCOPE_FILE_URL = (
    "https://modelscope.cn/api/v1/models/{repo_path}/repo?Revision={revision}&FilePath={filename}"
)

_SHARD_RE = re.compile(r"^(?P<stem>.+)-(?P<index>\d{5})-of-(?P<total>\d{5})\.gguf$", re.IGNORECASE)


def parse_shard(filename: str) -> Optional[Tuple[int, int]]:
    """解析分片文件名里的 (序号, 总数)；不是分片返回 None。"""
    match = _SHARD_RE.match(filename)
    if not match:
        return None
    return int(match.group("index")), int(match.group("total"))


def modelscope_file_url(repo_path: str, filename: str, revision: str = "master") -> str:
    """ModelScope 单文件直达通道（rg 校验用 Range 0-1024 请求即可判定可用性）。"""
    return MODELSCOPE_FILE_URL.format(repo_path=repo_path, revision=revision, filename=filename)


def build_download_files(repo_path: str, filenames: List[str]) -> List[Dict[str, Any]]:
    """
    把「仓库 + 真实文件名清单」编译成下载清单。

    分片（-0000N-of-0000M.gguf）按序号升序返回，并在每条上带 shard_index / shard_count；
    单文件模型 shard_index 为 None、shard_count 为 1。命名不合法直接抛错，
    让写错的清单在导入/测试期就炸掉，而不是等用户点下载才 404。
    """
    if not filenames:
        raise ValueError(f"{repo_path} 没有给出任何 GGUF 文件名")

    shard_specs = [parse_shard(name) for name in filenames]
    if any(spec is not None for spec in shard_specs) and not all(spec is not None for spec in shard_specs):
        raise ValueError(f"{repo_path} 的分片与单文件混用：{filenames}")

    if all(spec is not None for spec in shard_specs):
        total = shard_specs[0][1]
        if len(filenames) < 2:
            raise ValueError(f"{repo_path} 只有一片却按分片命名：{filenames}")
        if any(spec[1] != total for spec in shard_specs):
            raise ValueError(f"{repo_path} 分片总数不一致：{filenames}")
        if sorted(spec[0] for spec in shard_specs) != list(range(1, total + 1)):
            raise ValueError(f"{repo_path} 分片序号不连续：{filenames}")
        ordered = [name for _, name in sorted(zip([spec[0] for spec in shard_specs], filenames))]
    else:
        ordered = list(filenames)

    files: List[Dict[str, Any]] = []
    for filename in ordered:
        shard = parse_shard(filename)
        files.append({
            "filename": filename,
            "download_url": modelscope_file_url(repo_path, filename),
            "shard_index": shard[0] if shard else None,
            "shard_count": shard[1] if shard else 1,
        })
    return files


def _gguf_entry(
    *,
    name: str,
    repo_path: str,
    filenames: List[str],
    tag: str,
    size: str,
    vram_required: str,
    desc: str,
    release_date: str = "2025-05",
    source: str = "ModelScope",
    use_cases: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """推荐条目构造器：download_url 由 files[0] 派生，永不手写。"""
    files = build_download_files(repo_path, filenames)
    return {
        "name": name,
        "source": source,
        "tag": tag,
        "size": size,
        "vram_required": vram_required,
        "desc": desc,
        "release_date": release_date,
        "use_cases": use_cases or [],
        "repo_path": repo_path,
        "download_url": files[0]["download_url"],
        "files": files,
        "is_sharded": len(files) > 1,
        "shard_count": files[0]["shard_count"],
    }


def _uc(*keys: str) -> List[Dict[str, str]]:
    """把用途键映射为前端展示的多用途标签列表。"""
    labels = {
        "writing": "写作续写",
        "polish": "润色改写",
        "reasoning": "深度推理",
        "analysis": "拆书分析",
        "long_context": "长篇设定",
        "general": "全能助手",
        "lightweight": "极速轻量",
        "uncensored": "无审查",
        "image_gen": "图像生成",
    }
    return [{"key": k, "label": labels[k]} for k in keys if k in labels]


WRITING_ZONE: List[Dict] = [
    _gguf_entry(
        name="Qwen3-0.6B (Q8_0)",
        repo_path="Qwen/Qwen3-0.6B-GGUF",
        filenames=["Qwen3-0.6B-Q8_0.gguf"],
        tag="超轻量极速",
        size="0.6B",
        vram_required="0.6GB",
        release_date="2025-05",
        use_cases=_uc("lightweight", "writing", "general"),
        desc="千问 3 极致轻量版（Q8_0 高精度量化），几乎不占显存，适合 2G~4G 显卡或低配本机秒出草稿与日常问答。",
    ),
    _gguf_entry(
        name="Qwen3-1.7B (Q8_0)",
        repo_path="Qwen/Qwen3-1.7B-GGUF",
        filenames=["Qwen3-1.7B-Q8_0.gguf"],
        tag="4G显卡轻量首选",
        size="1.7B",
        vram_required="1.7GB",
        release_date="2025-05",
        use_cases=_uc("lightweight", "writing", "polish", "general"),
        desc="千问 3 1.7B 高精度 Q8_0 版本，中文语感远超旧代小模型，4GB 显卡可全速显卡推理，兼顾续写、润色与轻量对话。",
    ),
    _gguf_entry(
        name="Qwen3-4B (Q4_K_M)",
        repo_path="Qwen/Qwen3-4B-GGUF",
        filenames=["Qwen3-4B-Q4_K_M.gguf"],
        tag="6G显卡写作首选",
        size="4B",
        vram_required="2.3GB",
        release_date="2025-05",
        use_cases=_uc("writing", "polish", "general", "lightweight"),
        desc="新一代千问 3 4B 模型，支持思考与直出双模式，6GB 显存即可 100% 显卡加速流畅写作与日常辅助。",
    ),
    _gguf_entry(
        name="Gemma-3-4B-IT (Q4_K_M)",
        repo_path="unsloth/gemma-3-4b-it-GGUF",
        filenames=["gemma-3-4b-it-Q4_K_M.gguf"],
        tag="多语言轻量",
        size="4B",
        vram_required="2.3GB",
        release_date="2025-03",
        use_cases=_uc("writing", "polish", "general"),
        desc="Google Gemma 3 4B 指令版，行文自然、节奏轻快，适合 6GB 显卡日常续写、润色与多语言对话。",
    ),
    _gguf_entry(
        name="Qwen3.5-4B (Q4_K_M)",
        repo_path="unsloth/Qwen3.5-4B-GGUF",
        filenames=["Qwen3.5-4B-Q4_K_M.gguf"],
        tag="新一代轻量全能",
        size="4B",
        vram_required="2.6GB",
        release_date="2026-03",
        use_cases=_uc("writing", "polish", "general", "analysis"),
        desc="千问 3.5 新一代 4B 小钢炮，中文文笔、润色改写与指令遵循显著提升，6GB 显存黄金规格。",
    ),
    _gguf_entry(
        name="Gemma-4-E2B-IT (Q4_K_M)",
        repo_path="unsloth/gemma-4-E2B-it-GGUF",
        filenames=["gemma-4-E2B-it-Q4_K_M.gguf"],
        tag="2026端侧新秀",
        size="2B",
        vram_required="2.9GB",
        release_date="2026-04",
        use_cases=_uc("writing", "general", "lightweight"),
        desc="Google 2026 年 Gemma 4 端侧轻量版，响应快、叙事自然，适合 6GB 显卡轻量创作与日常问答。",
    ),
    _gguf_entry(
        name="Gemma-4-E4B-IT (Q4_K_M)",
        repo_path="unsloth/gemma-4-E4B-it-GGUF",
        filenames=["gemma-4-E4B-it-Q4_K_M.gguf"],
        tag="新一代Gemma4",
        size="4B",
        vram_required="4.6GB",
        release_date="2026-04",
        use_cases=_uc("writing", "polish", "general", "long_context"),
        desc="Google 最新 Gemma 4 端侧主力模型，长文语感与创意表现优异，适合 8GB 显卡创作与润色。",
    ),
    _gguf_entry(
        name="Qwen3-8B (Q4_K_M)",
        repo_path="Qwen/Qwen3-8B-GGUF",
        filenames=["Qwen3-8B-Q4_K_M.gguf"],
        tag="8G显卡主力",
        size="8B",
        vram_required="4.7GB",
        release_date="2025-05",
        use_cases=_uc("writing", "polish", "general", "analysis"),
        desc="千问 3 8B 黄金尺寸，中文网文剧情推进、对话刻画与通用分析均衡，8GB 显卡首选。",
    ),
    _gguf_entry(
        name="Qwen3.5-9B (Q4_K_M)",
        repo_path="unsloth/Qwen3.5-9B-GGUF",
        filenames=["Qwen3.5-9B-Q4_K_M.gguf"],
        tag="8G~12G王牌创作",
        size="9B",
        vram_required="5.3GB",
        release_date="2026-03",
        use_cases=_uc("writing", "polish", "general", "long_context", "analysis"),
        desc="千问 3.5 9B 热门主力模型，文风细腻、逻辑稳定，写作、润色、通用助手与设定梳理全能胜任。",
    ),
]

ANALYSIS_ZONE: List[Dict] = [
    _gguf_entry(
        name="DeepSeek-R1-Distill-Qwen-1.5B (Q4_K_M)",
        repo_path="bartowski/DeepSeek-R1-Distill-Qwen-1.5B-GGUF",
        filenames=["DeepSeek-R1-Distill-Qwen-1.5B-Q4_K_M.gguf"],
        tag="4G轻量推理",
        size="1.5B",
        vram_required="1.0GB",
        release_date="2025-01",
        use_cases=_uc("reasoning", "analysis", "lightweight"),
        desc="DeepSeek R1 1.5B 轻量推理模型，极低显存即可跑思维链大纲推演与结构分析。",
    ),
    _gguf_entry(
        name="DeepSeek-R1-Distill-Qwen-7B (Q4_K_M)",
        repo_path="unsloth/DeepSeek-R1-Distill-Qwen-7B-GGUF",
        filenames=["DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf"],
        tag="深度思考/大纲推理",
        size="7B",
        vram_required="4.4GB",
        release_date="2025-01",
        use_cases=_uc("reasoning", "analysis", "long_context"),
        desc="DeepSeek R1 蒸馏 7B 推理模型，擅长复杂剧情逻辑推演、伏笔排布与大纲结构分析。",
    ),
    _gguf_entry(
        name="Gemma-3-12B-IT (Q4_K_M)",
        repo_path="unsloth/gemma-3-12b-it-GGUF",
        filenames=["gemma-3-12b-it-Q4_K_M.gguf"],
        tag="12G长文润色",
        size="12B",
        vram_required="6.8GB",
        release_date="2025-03",
        use_cases=_uc("polish", "writing", "analysis", "general"),
        desc="Google Gemma 3 12B 中大尺寸模型，叙事表现力与审稿润色质量出众，适配 12GB 显卡。",
    ),
]

LEARNING_ZONE: List[Dict] = [
    _gguf_entry(
        name="Qwen3-14B (Q4_K_M)",
        repo_path="Qwen/Qwen3-14B-GGUF",
        filenames=["Qwen3-14B-Q4_K_M.gguf"],
        tag="12G~16G旗舰",
        size="14B",
        vram_required="8.4GB",
        release_date="2025-05",
        use_cases=_uc("writing", "polish", "analysis", "long_context", "general"),
        desc="千问 3 14B 旗舰规格，兼具深度思考与高质量中文文学创作，12GB~16GB 显卡全能主力。",
    ),
    _gguf_entry(
        name="DeepSeek-R1-Distill-Qwen-14B (Q4_K_M)",
        repo_path="unsloth/DeepSeek-R1-Distill-Qwen-14B-GGUF",
        filenames=["DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf"],
        tag="16G深度拆书推理",
        size="14B",
        vram_required="8.4GB",
        release_date="2025-01",
        use_cases=_uc("reasoning", "analysis", "long_context"),
        desc="DeepSeek R1 14B 蒸馏强推理模型，适合长篇拆书、剧情冲突审计与复杂设定推演。",
    ),
    _gguf_entry(
        name="Qwen3.5-27B (Q4_K_M)",
        repo_path="unsloth/Qwen3.5-27B-GGUF",
        filenames=["Qwen3.5-27B-Q4_K_M.gguf"],
        tag="24G显卡顶级创作",
        size="27B",
        vram_required="15.6GB",
        release_date="2026-03",
        use_cases=_uc("writing", "polish", "long_context", "general"),
        desc="千问 3.5 27B 高阶大模型，长篇文笔与人物塑造接近云端旗舰，专为 24GB 显存打造。",
    ),
    _gguf_entry(
        name="Gemma-4-26B-A4B-IT (UD-Q4_K_XL)",
        repo_path="unsloth/gemma-4-26B-A4B-it-GGUF",
        filenames=["gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf"],
        tag="MoE高速长文",
        size="26B",
        vram_required="15.8GB",
        release_date="2026-04",
        use_cases=_uc("writing", "reasoning", "general", "long_context"),
        desc="Google Gemma 4 26B MoE 架构（仅激活 4B 参数），兼顾大模型智商与极高生成速度。",
    ),
    _gguf_entry(
        name="Qwen3-30B-A3B (Q4_K_M)",
        repo_path="Qwen/Qwen3-30B-A3B-GGUF",
        filenames=["Qwen3-30B-A3B-Q4_K_M.gguf"],
        tag="30B MoE极速全能",
        size="30B",
        vram_required="17.3GB",
        release_date="2025-05",
        use_cases=_uc("writing", "reasoning", "analysis", "long_context", "general"),
        desc="千问 3 30B MoE 稀疏激活架构（每次仅激活 3B），24G 显存可高速跑出旗舰级长篇与推理效果。",
    ),
    _gguf_entry(
        name="Qwen3-32B (Q4_K_M)",
        repo_path="Qwen/Qwen3-32B-GGUF",
        filenames=["Qwen3-32B-Q4_K_M.gguf"],
        tag="24G+终极全能",
        size="32B",
        vram_required="18.4GB",
        release_date="2025-05",
        use_cases=_uc("writing", "polish", "reasoning", "analysis", "long_context", "general"),
        desc="千问 3 32B 端侧天花板级模型，适合 RTX 3090/4090 或 32GB 统一内存主机进行深度创作与全书级拆书。",
    ),
    _gguf_entry(
        name="Qwen3.5-35B-A3B (Q4_K_M)",
        repo_path="unsloth/Qwen3.5-35B-A3B-GGUF",
        filenames=["Qwen3.5-35B-A3B-Q4_K_M.gguf"],
        tag="2026 MoE旗舰",
        size="35B",
        vram_required="20.5GB",
        release_date="2026-03",
        use_cases=_uc("writing", "reasoning", "analysis", "long_context", "general"),
        desc="千问 3.5 35B MoE 稀疏激活旗舰（仅激活 3B），24G+ 显存或大统一内存下的最新高速全能之选。",
    ),
    _gguf_entry(
        name="DeepSeek-V4-Pro-Qwen3.5-4B-Heretic (Q4_K_M)",
        repo_path="jaiesx/xtools-at-DeepSeek-V4-Pro-Qwen3.5-4B-heretic-GGUF",
        filenames=["DeepSeek-V4-Pro-Qwen3.5-4B-heretic-Q4_K_M.gguf"],
        tag="无审查轻量",
        size="4B",
        vram_required="3.0GB",
        release_date="2026-04",
        use_cases=_uc("uncensored", "writing", "polish", "lightweight"),
        desc="去对齐无审查轻量版（2.59 GB），4G 显存即可流畅运行，适合无题材限制的剧情推演与自由创作。",
    ),
    _gguf_entry(
        name="DeepSeek-V4-Pro-Qwen3.5-9B-Heretic (Q4_K_M)",
        repo_path="jaiesx/xtools-at-DeepSeek-V4-Pro-Qwen3.5-9B-heretic-GGUF",
        filenames=["DeepSeek-V4-Pro-Qwen3.5-9B-heretic-Q4_K_M.gguf"],
        tag="无审查主力",
        size="9B",
        vram_required="6.2GB",
        release_date="2026-04",
        use_cases=_uc("uncensored", "writing", "polish", "general"),
        desc="ModelScope 高人气无审查创作主力（5.38 GB），8G–12G 显存黄金甜点，兼顾文笔、角色扮演与自由题材表达。",
    ),
    _gguf_entry(
        name="Qwopus3.6-27B-v2-MTP-Heretic (Q4_K_M)",
        repo_path="cuzlin/Qwopus3.6-27B-v2-MTP-heretic-GGUF",
        filenames=["Qwopus3.6-27B-v2-MTP-heretic-Q4_K_M.gguf"],
        tag="无审查旗舰",
        size="27B",
        vram_required="18.0GB",
        release_date="2026-04",
        use_cases=_uc("uncensored", "writing", "polish", "long_context", "general"),
        desc="27B 大参数去对齐无审查旗舰（15.66 GB），24G 显存或大统一内存专享，长篇文风与复杂人物张力极强。",
    ),
    _gguf_entry(
        name="Z-Image-Turbo (Q4_K_M)",
        repo_path="unsloth/Z-Image-Turbo-GGUF",
        filenames=["z-image-turbo-Q4_K_M.gguf"],
        tag="极速生图",
        size="6B",
        vram_required="4.1GB",
        release_date="2026-03",
        use_cases=_uc("image_gen", "lightweight"),
        desc="极速端侧文生图模型（3.59 GB），6G 显存即可低步数稳定出图，适合小说封面底图与角色立绘快速打样。",
    ),
    _gguf_entry(
        name="Qwen-Image-2.1-Turbo (Q4_K_M)",
        repo_path="unsloth/Qwen-Image-2.1-Turbo-GGUF",
        filenames=["qwen-image-2.1-turbo-Q4_K_M.gguf"],
        tag="中文生图主力",
        size="7B",
        vram_required="4.5GB",
        release_date="2026-04",
        use_cases=_uc("image_gen"),
        desc="千问 2026 极速文生图主力（3.91 GB），中文提示词理解与国风/网文意境还原度极佳，6G–8G 显存友好。",
    ),
    _gguf_entry(
        name="FLUX.1-dev (Q4_0)",
        repo_path="gpustack/FLUX.1-dev-GGUF",
        filenames=["FLUX.1-dev-Q4_0.gguf"],
        tag="写实生图旗舰",
        size="12B",
        vram_required="11.0GB",
        release_date="2025-06",
        use_cases=_uc("image_gen"),
        desc="12B 写实与构图标杆文生图模型（9.56 GB），12G+ 显存可出电影级质感的小说封面与场景概念图。",
    ),
    _gguf_entry(
        name="Qwen-Image-Edit-2511 (Q4_K_M)",
        repo_path="unsloth/Qwen-Image-Edit-2511-GGUF",
        filenames=["qwen-image-edit-2511-Q4_K_M.gguf"],
        tag="图像编辑修图",
        size="14B",
        vram_required="13.8GB",
        release_date="2026-02",
        use_cases=_uc("image_gen"),
        desc="指令驱动的端侧图像编辑与参考图改图模型（11.96 GB），适合人物换装、背景替换与封面局部精修（下载后放入本地生图模型目录 sd_models 即可加载）。",
    ),
]


def entry_vram_requirement_gb(entry: Dict[str, Any]) -> float:
    """清单条目的显存需求（真源口径）：条目 vram_required 声明值约等于
    Q4 文件体积，按「文件体积 + KV + 固定开销」算需求，不再乘任何系数。
    与参数量口径对同一模型一致（Qwen3-8B：4.7+0.6+0.65=5.95 ≈ 8B Q4 的 5.98）。"""
    params_b = _vram.parse_params_b(str(entry.get("size") or entry.get("name") or ""))
    return _vram.estimate_from_file_gb(_parse_vram(entry.get("vram_required", "")), params_b)


def _enrich_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """返回带真源需求的条目副本：vram_required 改为真源需求（前端按「显存需求」展示），
    原声明值（约文件体积）保留在 file_size_gb / size_gb，供「体积」展示与排序。"""
    enriched = dict(entry)
    requirement = entry_vram_requirement_gb(entry)
    file_size_gb = _parse_vram(entry.get("vram_required", ""))
    enriched["file_size_gb"] = file_size_gb
    enriched["size_gb"] = file_size_gb
    enriched["vram_estimate_gb"] = requirement
    enriched["vram_required"] = f"{requirement:.1f}GB"
    return enriched


def get_recommendations(vram_gb: float = 6.0) -> Dict:
    """
    根据 GPU 显存大小返回分级推荐模型列表。
    入选门槛与 fits 判定同口径（vram_estimate 真源）：
    需求 ≤ 总显存 − OS 预留；等价于需求 ≤ effective_free。
    learning_zone 根据显存自适应裁剪：低显存隐藏大模型。
    """

    def _zone(entries: List[Dict]) -> List[Dict]:
        return [
            _enrich_entry(m)
            for m in entries
            if _vram.fits_total(entry_vram_requirement_gb(m), vram_gb)
        ]

    writing = _zone(WRITING_ZONE)
    analysis = _zone(ANALYSIS_ZONE)
    learning = _zone(LEARNING_ZONE)

    if not writing:
        writing = [_enrich_entry(WRITING_ZONE[0])]
    if not analysis:
        analysis = [_enrich_entry(ANALYSIS_ZONE[0])]
    if not learning:
        learning = [_enrich_entry(LEARNING_ZONE[0])]

    return {
        "vram_gb": vram_gb,
        "writing_zone": writing,
        "analysis_zone": analysis,
        "learning_zone": learning,
    }


def _parse_vram(vram_str: str) -> float:
    """解析 '4.8GB' 格式字符串为浮点数"""
    try:
        return float(vram_str.replace("GB", "").strip())
    except (ValueError, AttributeError):
        return 6.0


# ============================================================
# 全网 GGUF 模型远程检索 + 硬件兼容性评估
# ============================================================

def get_local_hardware_info() -> Dict[str, float]:
    """物理检测本地 RAM 和 GPU VRAM 容量"""
    import psutil
    ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)

    vram_gb = 4.0
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            creationflags=creationflags,
        ).decode().strip()
        vram_gb = round(float(output.split("\n")[0]) / 1024, 1)
    except Exception as exc:
        logger.debug("[model_recommend_engine] Suppressed: %s", exc)

    return {"ram_gb": ram_gb, "vram_gb": vram_gb}


def calculate_suitability(
    file_size_bytes: int,
    hw: Dict[str, float],
    params_b: Optional[float] = None,
) -> Dict[str, Any]:
    """
    核心显存防爆算法（真源口径 vram_estimate）：
    需求 = 文件体积 + KV Cache(4K ctx) + 固定开销；
    可用显存 = 总显存 − OS 预留，可用内存 = 总 RAM − RAM 预留（全仓统一常量）。
    """
    required_mem = _vram.estimate_from_file_bytes(file_size_bytes, params_b)

    free_vram = _vram.available_vram_gb(hw["vram_gb"])
    free_ram = _vram.available_ram_gb(hw["ram_gb"])

    if required_mem <= free_vram:
        return {
            "can_run": True,
            "mode": "gpu_full",
            "mode_label": "100% 极速显卡加速",
            "gpu_ratio": 100,
            "color": "green",
            "reason": "显存充足，模型可完全载入显卡，运行速度极快。",
        }
    elif required_mem <= (free_vram + free_ram):
        gpu_ratio = round((free_vram / required_mem) * 100) if required_mem > 0 else 0
        return {
            "can_run": True,
            "mode": "mixed",
            "mode_label": f"CPU+GPU 混合动力 ({gpu_ratio}% 显卡加速)",
            "gpu_ratio": gpu_ratio,
            "color": "orange",
            "reason": f"超出纯显存上限，将启用混合推理。其中 {gpu_ratio}% 权重载入显卡加速。",
        }
    elif required_mem <= free_ram:
        return {
            "can_run": True,
            "mode": "cpu_only",
            "mode_label": "纯 CPU 慢速运行",
            "gpu_ratio": 0,
            "color": "blue",
            "reason": "显存不足。模型将完全运行在内存中，速度较慢，容易造成电脑卡顿。",
        }
    else:
        return {
            "can_run": False,
            "mode": "insufficient",
            "mode_label": "不可用 (显存与内存严重不足)",
            "gpu_ratio": 0,
            "color": "red",
            "reason": f"该模型需要约 {round(required_mem, 2)} GB 内存，您的硬件无法支撑运行，载入极易导致崩溃。",
        }


# ========== 小白推荐算法：过滤 + 标记 + 排序 ==========

# 不推荐的量化格式黑名单（超大文件或极度退化）
_JUNK_QUANT_PATTERNS = ("f16", "f32", "bf16", "iq1", "iq2", "iq3")
# 黄金推荐量化格式优先级（从高到低）
_RECOMMENDED_QUANT_PATTERNS = ("q4_k_m", "q4_0", "q4_k_s", "q5_k_m", "q5_0", "q3_k_m")


def filter_and_curate_gguf_files(gguf_files: list) -> list:
    """
    [小白推荐算法]
    1. 过滤掉不实用的规格（F16/F32/BF16/IQ1-IQ3）
    2. 自动定位最适合用户硬件的黄金推荐文件（Q4_K_M 优先）
    3. 打上 is_recommended=True 标记，强制排到列表第一位
    """
    if not gguf_files:
        return []

    # 1. 过滤垃圾/高危规格
    curated = []
    for f in gguf_files:
        name = f.get("filename", "").lower()
        if any(p in name for p in _JUNK_QUANT_PATTERNS):
            continue
        curated.append(f)

    if not curated:
        curated = list(gguf_files)

    # 2. 寻找黄金推荐：优先 Q4_K_M 且 can_run
    best_idx = -1
    for idx, f in enumerate(curated):
        name = f.get("filename", "").lower()
        can_run = f.get("suitability", {}).get("can_run", False)
        if can_run and any(p in name for p in _RECOMMENDED_QUANT_PATTERNS):
            best_idx = idx
            break

    # 退而求其次：任意 can_run 的文件
    if best_idx == -1:
        for idx, f in enumerate(curated):
            if f.get("suitability", {}).get("can_run", False):
                best_idx = idx
                break

    # 3. 标记并置顶
    for idx, f in enumerate(curated):
        f["is_recommended"] = (idx == best_idx)

    if best_idx > 0:
        best = curated.pop(best_idx)
        curated.insert(0, best)

    return curated


# ============================================================
# T-381：全网 GGUF 检索的相关性排序（分词 → 过滤 → 打分 → 去重）
# ============================================================
# 用户原话：「目前大部分是模糊搜索，且没有关键字符高亮显示」。
# 这里只做三件事：把查询切成词做 AND 过滤、给每条结果一个可解释的分数、
# 把命中词落在哪个字段（matches）带回前端，前端据此高亮。
# 全部是纯函数，方便用桩数据直接断言排序，不依赖网络。

_SCORE_NAME_EXACT = 100        # 模型名完全等于整条查询
_SCORE_NAME_PREFIX = 90        # 模型名以整条查询开头
_SCORE_NAME_CONTAINS = 80      # 整条查询出现在模型名里
_SCORE_NAME_ALL_TERMS = 70     # 每个词都在模型名里，但没连成一句
_SCORE_NAME_PARTIAL = 62       # 模型名只命中一部分词
_SCORE_RELATED_MAX = 58        # 只命中 id / 作者 / 简介：降权，恒 < 60

# 参数量（3b / 0.5b）与量化（q4_k_m / q8_0 / f16）—— 命中这两类词说明用户在挑规格
_QUANT_TERM_RE = re.compile(r"^(?:iq[1-4]|q[2-8]|f16|bf16|fp16)(?:[_\-][a-z0-9]+)*$")
_SIZE_TERM_RE = re.compile(r"^\d+(?:\.\d+)?b$")


def tokenize_search_query(query: str) -> List[str]:
    """按空白与冒号切词：'qwen 3b gguf' / 'qwen3.5:9b' 切成 ['qwen3.5', '9b']（小写、去空、去重保序）"""
    terms: List[str] = []
    for raw in re.split(r"[\s:：]+", (query or "").strip()):
        term = raw.strip().lower()
        if term and term not in terms:
            terms.append(term)
    return terms


def _looks_like_quant_or_size(term: str) -> bool:
    return bool(_QUANT_TERM_RE.match(term) or _SIZE_TERM_RE.match(term))


def gguf_candidate_fields(model: Dict[str, Any]) -> Dict[str, str]:
    """取一条候选的四个可检索字段（缺字段从 repo_id 推，不编造简介）"""
    repo_id = str(model.get("repo_id") or model.get("id") or "").strip()
    name = str(model.get("name") or "").strip() or (repo_id.split("/")[-1] if repo_id else "")
    author = str(model.get("author") or model.get("owner") or "").strip()
    if not author and "/" in repo_id:
        author = repo_id.split("/")[0]
    return {
        "name": name,
        "id": repo_id,
        "author": author,
        "description": str(model.get("description") or "").strip(),
    }


def _terms_hit_in(text: str, terms: List[str]) -> List[str]:
    lowered = (text or "").lower()
    norm_text = lowered.replace("-", "").replace("_", "")
    hits: List[str] = []
    for term in terms:
        if not term:
            continue
        if term in lowered:
            hits.append(term)
        elif ("-" in term or "_" in term) and term.replace("-", "").replace("_", "") in norm_text:
            hits.append(term)
    return hits


def score_gguf_candidate(
    model: Dict[str, Any],
    terms: List[str],
    phrase: Optional[str] = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """
    给一条候选打分，并给出命中词的落位。

    分档（档间留 10 分，bonus 最多 +9，保证高档永远压过低档）：
      100 名字完全等于查询 / 90 名字前缀 / 80 名字内命中 /
      70 每个词都在名字里（没连成一句）/ 62~66 名字只命中一部分词 /
      <60 只命中 id、作者、简介（降权）。
    """
    if not terms:
        return 0, []
    phrase = " ".join(terms) if phrase is None else phrase

    fields = gguf_candidate_fields(model)
    matches: List[Dict[str, Any]] = []
    hits: Dict[str, List[str]] = {}
    for field in ("name", "id", "author", "description"):
        found = _terms_hit_in(fields[field], terms)
        if found:
            hits[field] = found
            matches.append({"field": field, "terms": found})
    if not hits:
        return 0, []

    coverage = len({term for found in hits.values() for term in found}) / len(terms)
    name_lower = fields["name"].lower()

    if name_lower == phrase:
        return _SCORE_NAME_EXACT, matches

    bonus = 0
    if "gguf" in name_lower:
        bonus += 3                     # 这是 GGUF 检索，名字里带 GGUF 更对口
    if any(_looks_like_quant_or_size(term) for term in hits.get("name", [])):
        bonus += 2                     # 参数量/量化命中
    bonus = min(bonus, 9)

    if phrase and name_lower.startswith(phrase):
        base = _SCORE_NAME_PREFIX
    elif phrase and phrase in name_lower:
        base = _SCORE_NAME_CONTAINS
    elif len(hits.get("name", [])) == len(terms):
        base = _SCORE_NAME_ALL_TERMS
    elif hits.get("name"):
        base = _SCORE_NAME_PARTIAL + round(4 * coverage)
    else:
        # 只命中 id / 作者 / 简介：降权，永远不到 60
        field_bonus = 6 * ("id" in hits) + 4 * ("author" in hits) + 2 * ("description" in hits)
        return min(_SCORE_RELATED_MAX, 40 + round(8 * coverage) + field_bonus), matches

    return min(base + bonus, base + 9), matches


def dedupe_gguf_candidates(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同名同来源只留一条（repo_id 相同也算同一条）"""
    kept: List[Dict[str, Any]] = []
    seen_repos: set = set()
    seen_names: set = set()
    for model in models or []:
        provider = str(model.get("provider") or "").strip().lower()
        fields = gguf_candidate_fields(model)
        repo_key = (provider, fields["id"].lower())
        name_key = (provider, fields["name"].lower())
        if repo_key in seen_repos or name_key in seen_names:
            continue
        seen_repos.add(repo_key)
        seen_names.add(name_key)
        kept.append(model)
    return kept


def rank_gguf_candidates(
    models: List[Dict[str, Any]],
    query: str,
    limit: int = 5,
) -> Dict[str, Any]:
    """
    去重 → 按词 AND 过滤 → 不够 3 条才放宽成 OR（relaxed=True）→ 按分数降序截断。

    relaxed 只在放宽「真的多出了结果」时才为 True：一条都没多出来却告诉用户
    「已放宽匹配」，等于编一句安慰话。
    """
    terms = tokenize_search_query(query)
    phrase = " ".join(terms)
    candidates = dedupe_gguf_candidates(models)

    if not terms:
        return {"query": query, "terms": [], "relaxed": False, "results": candidates[:limit]}

    scored: List[Tuple[int, Dict[str, Any], List[Dict[str, Any]]]] = []
    for candidate in candidates:
        score, matches = score_gguf_candidate(candidate, terms, phrase)
        if score > 0:
            scored.append((score, candidate, matches))

    and_hits = [
        item for item in scored
        if len({term for match in item[2] for term in match["terms"]}) == len(terms)
    ]
    chosen, relaxed = and_hits, False
    if len(and_hits) < 3 and len(scored) > len(and_hits):
        chosen, relaxed = scored, True

    ordered = sorted(
        chosen,
        key=lambda item: (
            -item[0],
            -int(item[1].get("downloads") or 0),
            gguf_candidate_fields(item[1])["name"].lower(),
        ),
    )

    results: List[Dict[str, Any]] = []
    for score, candidate, matches in ordered[:limit]:
        fields = gguf_candidate_fields(candidate)
        enriched = dict(candidate)
        if not enriched.get("name"):
            enriched["name"] = fields["name"]
        if not enriched.get("author"):
            enriched["author"] = fields["author"]
        enriched["description"] = fields["description"]
        enriched["repo_id"] = fields["id"] or enriched.get("repo_id", "")
        enriched["match_score"] = score
        enriched["matches"] = matches
        results.append(enriched)

    return {"query": query, "terms": terms, "relaxed": relaxed, "results": results}


class ModelSearchEngine:
    """双轨并发检索 HuggingFace 与 ModelScope 下所有相关的 GGUF 模型并自动分析兼容性"""

    @classmethod
    async def search_gguf_models(cls, query: str, limit: int = 5) -> Dict[str, Any]:
        """
        返回 {"query", "terms", "relaxed", "results"}。

        两件事和以前不同：先多取候选（pool_limit）再本地按相关性收敛，
        所以「谁先返回谁在前」不再成立；命中词落位（matches）随结果带出，
        供前端高亮。relaxed=True 表示 AND 语义不够 3 条、已放宽成任一命中。
        """
        hw = get_local_hardware_info()
        pool_limit = max(limit * 4, 20)
        # 兼容 Ollama 冒号写法（如 qwen3.5:9b / deepseek-r1:14b → qwen3.5 9b）
        remote_query = re.sub(r"[:：]+", " ", (query or "").strip())
        remote_query = re.sub(r"\s+", " ", remote_query).strip()
        tasks = [
            cls._search_huggingface(remote_query, pool_limit, hw),
            cls._search_modelscope(remote_query, pool_limit, hw),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        hf_results = results[0] if isinstance(results[0], list) else []
        ms_results = results[1] if isinstance(results[1], list) else []

        candidates = hf_results + ms_results
        # 仅当在线双源均无结果时（断网/受限）才启用内置精选回退，绝不用估算回退条目覆盖或抢占真实在线仓库
        if not candidates:
            candidates = await cls._fallback_search(remote_query, pool_limit, hw)

        ranked = rank_gguf_candidates(candidates, remote_query, limit)

        # 仅对最终排序胜出的 Top N 条 HuggingFace 结果并发补齐 GGUF 文件清单（避免串行拉 20 次详情超时）
        hf_need_detail = [
            m for m in ranked["results"]
            if m.get("provider") == "Hugging Face" and not m.get("gguf_files") and m.get("repo_id")
        ]
        if hf_need_detail:
            detail_lists = await asyncio.gather(
                *(cls._fetch_hf_gguf_files(m["repo_id"], hw) for m in hf_need_detail),
                return_exceptions=True,
            )
            for m, files in zip(hf_need_detail, detail_lists):
                if isinstance(files, list) and files:
                    m["gguf_files"] = files

        # 对每个模型的文件列表应用小白推荐算法
        for model in ranked["results"]:
            if model.get("gguf_files"):
                model["gguf_files"] = filter_and_curate_gguf_files(model["gguf_files"])

        return ranked

    # HuggingFace 镜像列表（按优先级排序）
    _HF_MIRRORS = [
        "https://huggingface.co",
        "https://hf-mirror.com",
    ]

    @classmethod
    async def _hf_api_get(cls, path: str, params: dict = None, timeout: float = 8.0) -> httpx.Response:
        """依次尝试 HF 镜像，返回第一个成功的响应"""
        last_error = None
        for mirror in cls._HF_MIRRORS:
            try:
                async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                    url = f"{mirror}{path}"
                    res = await client.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"})
                    if res.status_code < 500:
                        return res
                    last_error = Exception(f"{mirror} 返回 {res.status_code}")
            except Exception as e:
                last_error = e
                continue
        raise last_error or Exception("所有 HuggingFace 镜像不可用")

    @classmethod
    async def _fetch_hf_gguf_files(cls, model_id: str, hw: Dict[str, float]) -> List[Dict[str, Any]]:
        """获取单个 HuggingFace 仓库内的 GGUF 文件列表及显存适配度"""
        gguf_files: List[Dict[str, Any]] = []
        try:
            detail_res = await cls._hf_api_get(f"/api/models/{model_id}", timeout=8.0)
            if detail_res.status_code == 200:
                siblings = detail_res.json().get("siblings", [])
                for sib in siblings:
                    filename = sib.get("rfilename", "")
                    if filename.endswith(".gguf"):
                        size_bytes = sib.get("size") or (sib.get("lfs") or {}).get("size") or 4 * 1024 ** 3
                        suitability = calculate_suitability(size_bytes, hw)
                        gguf_files.append({
                            "filename": filename,
                            "size_gb": round(size_bytes / (1024 ** 3), 2),
                            "suitability": suitability,
                        })
        except Exception as exc:
            logger.debug("[model_recommend_engine] 拉取 HF 文件详情失败 (%s): %s", model_id, exc)
        return gguf_files

    @classmethod
    async def _search_huggingface(cls, query: str, limit: int, hw: Dict[str, float]) -> List[Dict[str, Any]]:
        models_data: List[Dict[str, Any]] = []
        try:
            res = await cls._hf_api_get(
                "/api/models",
                params={"search": query, "filter": "gguf", "sort": "downloads", "limit": limit},
            )
            items = res.json() if res.status_code == 200 else []
            if not isinstance(items, list):
                items = []
            # 模糊搜索无结果时，尝试精确查找（用户可能输入了完整的 model_id）
            if not items and "/" in query:
                try:
                    detail_res = await cls._hf_api_get(f"/api/models/{query}")
                    if detail_res.status_code == 200:
                        items = [detail_res.json()]
                except Exception as exc:
                    logger.debug("[model_recommend_engine] Suppressed: %s", exc)

            for item in items:
                if not isinstance(item, dict):
                    continue
                model_id = item.get("id", "")
                if not model_id:
                    continue
                models_data.append({
                    "provider": "Hugging Face",
                    "repo_id": model_id,
                    "url": f"https://huggingface.co/{model_id}",
                    "downloads": item.get("downloads", 0),
                    "likes": item.get("likes", 0),
                    "gguf_files": [],
                })
        except (httpx.ConnectError, httpx.TimeoutException, OSError):
            logger.info("HuggingFace 连接失败（可能被网络限制），仅使用 ModelScope 结果")
        except Exception as e:
            logger.info(f"HuggingFace 检索失败: {e}，仅使用 ModelScope 结果")
        return models_data

    # ─── 本地模型库（HuggingFace 被墙时的回退方案）───
    # 回退库只登记已验证条目：默认清单三区条目 + 本库原有新条目（Gemma-4-31B、
    # Mistral-Small-3.1-24B、Phi-4、InternLM3、Gemma-3-1B）。旧代条目
    # （Qwen2.5 / Gemma-2 / Yi-1.5 / Baichuan2 / Phi-3.5 / GLM-4-9B / MiniCPM3-4B /
    # Llama-3.1/3.2 / Mistral-7B-v0.3 / DeepSeek-R1-Distill-Llama-8B）已移除，
    # 不编造未验证的新仓库名（如 MiniCPM4.1-8B 无已验证 GGUF 仓库，暂不登记）。
    # Llama-4-Scout 已禁用：MoE 总量 109B（17B 仅激活参数），Q4 文件约 60GB+，
    # 按 17B 登记会严重低估体积/显存，本地推荐场景直接下架。
    # 同一仓库只登记一次（原 gemma/gemma2/3/4、glm/chatglm 重复登记已去重）；
    # 关键词层靠子串/归一化匹配命中，不需要为每个别名重复登记。
    # file_size_gb 为默认清单已验证的约文件体积（Q4）；无此字段时按真源权重公式估。
    _KNOWN_GGUF_REPOS: Dict[str, List[Dict[str, Any]]] = {
        "qwen": [
            {"repo_id": "Qwen/Qwen3-0.6B-GGUF", "name": "Qwen3-0.6B", "size_hint": "0.6B", "file_size_gb": 0.6, "quant": "Q8_0"},
            {"repo_id": "Qwen/Qwen3-1.7B-GGUF", "name": "Qwen3-1.7B", "size_hint": "1.7B", "file_size_gb": 1.7, "quant": "Q8_0"},
            {"repo_id": "Qwen/Qwen3-4B-GGUF", "name": "Qwen3-4B", "size_hint": "4B", "file_size_gb": 2.3},
            {"repo_id": "Qwen/Qwen3-8B-GGUF", "name": "Qwen3-8B", "size_hint": "8B", "file_size_gb": 4.7},
            {"repo_id": "Qwen/Qwen3-14B-GGUF", "name": "Qwen3-14B", "size_hint": "14B", "file_size_gb": 8.4},
            {"repo_id": "Qwen/Qwen3-30B-A3B-GGUF", "name": "Qwen3-30B-A3B", "size_hint": "30B", "file_size_gb": 17.3},
            {"repo_id": "Qwen/Qwen3-32B-GGUF", "name": "Qwen3-32B", "size_hint": "32B", "file_size_gb": 18.4},
            {"repo_id": "unsloth/Qwen3.5-4B-GGUF", "name": "Qwen3.5-4B", "size_hint": "4B", "file_size_gb": 2.6},
            {"repo_id": "unsloth/Qwen3.5-9B-GGUF", "name": "Qwen3.5-9B", "size_hint": "9B", "file_size_gb": 5.3},
            {"repo_id": "unsloth/Qwen3.5-27B-GGUF", "name": "Qwen3.5-27B", "size_hint": "27B", "file_size_gb": 15.6},
            {"repo_id": "unsloth/Qwen3.5-35B-A3B-GGUF", "name": "Qwen3.5-35B-A3B", "size_hint": "35B", "file_size_gb": 20.5},
        ],
        "gemma": [
            {"repo_id": "google/gemma-3-1b-it-GGUF", "name": "Gemma-3-1B-IT", "size_hint": "1B"},
            {"repo_id": "unsloth/gemma-3-4b-it-GGUF", "name": "Gemma-3-4B-IT", "size_hint": "4B", "file_size_gb": 2.3},
            {"repo_id": "unsloth/gemma-3-12b-it-GGUF", "name": "Gemma-3-12B-IT", "size_hint": "12B", "file_size_gb": 6.8},
            {"repo_id": "unsloth/gemma-4-E2B-it-GGUF", "name": "Gemma-4-E2B-IT", "size_hint": "2B", "file_size_gb": 2.9},
            {"repo_id": "unsloth/gemma-4-E4B-it-GGUF", "name": "Gemma-4-E4B-IT", "size_hint": "4B", "file_size_gb": 4.6},
            {"repo_id": "unsloth/gemma-4-26B-A4B-it-GGUF", "name": "Gemma-4-26B-A4B-IT", "size_hint": "26B", "file_size_gb": 15.8, "filename_base": "gemma-4-26B-A4B-it-UD", "quant": "Q4_K_XL"},
            {"repo_id": "unsloth/gemma-4-31b-it-GGUF", "name": "Gemma-4-31B-IT", "size_hint": "31B", "filename_base": "gemma-4-31B-it"},
        ],
        "deepseek": [
            {"repo_id": "bartowski/DeepSeek-R1-Distill-Qwen-1.5B-GGUF", "name": "DeepSeek-R1-Distill-Qwen-1.5B", "size_hint": "1.5B", "file_size_gb": 1.0},
            {"repo_id": "unsloth/DeepSeek-R1-Distill-Qwen-7B-GGUF", "name": "DeepSeek-R1-Distill-Qwen-7B", "size_hint": "7B", "file_size_gb": 4.4},
            {"repo_id": "unsloth/DeepSeek-R1-Distill-Qwen-14B-GGUF", "name": "DeepSeek-R1-Distill-Qwen-14B", "size_hint": "14B", "file_size_gb": 8.4},
        ],
        "mistral": [
            {"repo_id": "MaziyarPanahi/Mistral-Small-3.1-24B-Instruct-2503-GGUF", "name": "Mistral-Small-3.1-24B", "size_hint": "24B"},
        ],
        "phi": [
            {"repo_id": "microsoft/Phi-4-mini-instruct-gguf", "name": "Phi-4-mini-instruct", "size_hint": "3.8B"},
            {"repo_id": "microsoft/Phi-4-multimodal-instruct-gguf", "name": "Phi-4-multimodal", "size_hint": "5.6B"},
        ],
        "internlm": [
            {"repo_id": "unsloth/InternLM3-8B-Instruct-GGUF", "name": "InternLM3-8B-Instruct", "size_hint": "8B"},
        ],
        "heretic": [
            {"repo_id": "jaiesx/xtools-at-DeepSeek-V4-Pro-Qwen3.5-4B-heretic-GGUF", "name": "DeepSeek-V4-Pro-Qwen3.5-4B-Heretic", "size_hint": "4B", "file_size_gb": 2.59, "filename_base": "DeepSeek-V4-Pro-Qwen3.5-4B-heretic"},
            {"repo_id": "jaiesx/xtools-at-DeepSeek-V4-Pro-Qwen3.5-9B-heretic-GGUF", "name": "DeepSeek-V4-Pro-Qwen3.5-9B-Heretic", "size_hint": "9B", "file_size_gb": 5.38, "filename_base": "DeepSeek-V4-Pro-Qwen3.5-9B-heretic"},
            {"repo_id": "cuzlin/Qwopus3.6-27B-v2-MTP-heretic-GGUF", "name": "Qwopus3.6-27B-v2-MTP-Heretic", "size_hint": "27B", "file_size_gb": 15.66, "filename_base": "Qwopus3.6-27B-v2-MTP-heretic"},
        ],
        "image": [
            {"repo_id": "unsloth/Z-Image-Turbo-GGUF", "name": "Z-Image-Turbo", "size_hint": "6B", "file_size_gb": 3.59, "filename_base": "z-image-turbo"},
            {"repo_id": "unsloth/Qwen-Image-2.1-Turbo-GGUF", "name": "Qwen-Image-2.1-Turbo", "size_hint": "7B", "file_size_gb": 3.91, "filename_base": "qwen-image-2.1-turbo"},
            {"repo_id": "gpustack/FLUX.1-dev-GGUF", "name": "FLUX.1-dev", "size_hint": "12B", "file_size_gb": 9.56, "filename_base": "FLUX.1-dev", "quant": "Q4_0"},
            {"repo_id": "unsloth/Qwen-Image-Edit-2511-GGUF", "name": "Qwen-Image-Edit-2511", "size_hint": "14B", "file_size_gb": 11.96, "filename_base": "qwen-image-edit-2511"},
        ],
    }

    @classmethod
    async def _fallback_search(cls, query: str, limit: int, hw: Dict[str, float]) -> List[Dict[str, Any]]:
        """
        本地回退搜索：当 HuggingFace 不可用时，使用内置模型库进行精确匹配。
        采用三层匹配策略：精确匹配 → 模糊匹配 → 关键词匹配
        """
        query_lower = query.lower().strip()
        known_gguf_repos = cls._KNOWN_GGUF_REPOS

        # 收集所有仓库的扁平列表
        all_repos: List[Dict[str, str]] = []
        for repos in known_gguf_repos.values():
            all_repos.extend(repos)

        matched_repos: List[Dict[str, str]] = []
        seen_ids: set = set()

        # 辅助：将 repo_id 格式化为用户搜索友好的格式（/ 替换为 -）
        def _searchable(repo_id: str) -> str:
            return repo_id.lower().replace("/", "-")

        # 辅助：去掉所有分隔符（- / _），用于"gemma4"==>"gemma4"与"gemma-4"==>"gemma4"的归一化比较
        def _normalize(s: str) -> str:
            return s.lower().replace("/", "").replace("-", "").replace("_", "")

        query_normalized = _normalize(query_lower)

        # 第1层：精确匹配 repo_id 或 name（含归一化比较）
        for repo in all_repos:
            repo_id_lower = repo["repo_id"].lower()
            name_lower = repo["name"].lower()
            parts = repo_id_lower.split("/")
            searchable = _searchable(repo["repo_id"])
            if (query_lower == repo_id_lower
                    or query_lower == name_lower
                    or query_lower in parts
                    or query_lower == searchable  # 用户可能输入 "unsloth-gemma-4-26B" 而非 "unsloth/gemma-4-26B"
                    or query_lower.replace("-", "") == name_lower.replace("-", "")
                    or query_normalized == _normalize(repo_id_lower)  # "gemma4" == "gemma4" (归一化后)
                    or query_normalized == _normalize(name_lower)):
                if repo["repo_id"] not in seen_ids:
                    matched_repos.append(repo)
                    seen_ids.add(repo["repo_id"])

        # 查询词本身是家族关键词（如 qwen）时并入该家族全部登记：
        # 否则精确层只命中 owner 恰为 qwen 的仓库，unsloth 的 Qwen3.5 会被漏掉。
        if query_lower in known_gguf_repos:
            for repo in known_gguf_repos[query_lower]:
                if repo["repo_id"] not in seen_ids:
                    matched_repos.append(repo)
                    seen_ids.add(repo["repo_id"])

        # 第2层：模糊匹配 — 查询词作为子串出现在 repo_id/name 中（含归一化）
        if not matched_repos:
            for repo in all_repos:
                repo_id_lower = repo["repo_id"].lower()
                name_lower = repo["name"].lower()
                searchable = _searchable(repo["repo_id"])
                if (query_lower in repo_id_lower
                        or query_lower in name_lower
                        or query_lower in searchable
                        or query_normalized in _normalize(repo_id_lower)  # "gemma4" in "unslothgemma426ba4bitgguf"
                        or query_normalized in _normalize(name_lower)):
                    if repo["repo_id"] not in seen_ids:
                        matched_repos.append(repo)
                        seen_ids.add(repo["repo_id"])

        # 第3层：关键词匹配
        if not matched_repos:
            for keyword, repos in known_gguf_repos.items():
                if keyword in query_lower:
                    for repo in repos:
                        if repo["repo_id"] not in seen_ids:
                            matched_repos.append(repo)
                            seen_ids.add(repo["repo_id"])

        # 转换为 API 返回格式
        # 体积/适配走真源：文件体积优先用已验证 file_size_gb，否则按
        # 参数量×量化 bits 权重公式估（任意档位都有值，不再 size_map 缺档默认 4GB×0.6，
        # 30B/32B/35B 等大档不会被低估成小显存可跑）。
        models_data: List[Dict[str, Any]] = []
        for repo in matched_repos[:limit]:
            repo_id = repo["repo_id"]
            parts = repo_id.split("/")
            owner = parts[0]
            model_name = parts[1] if len(parts) > 1 else repo_id
            params_b = _vram.parse_params_b(str(repo.get("size_hint") or repo.get("name") or ""))
            quant = str(repo.get("quant") or _vram.DEFAULT_QUANT)
            est_size_gb = float(repo.get("file_size_gb") or _vram.weights_gb(params_b or 0, quant))
            est_size_bytes = int(est_size_gb * 1024 ** 3)
            suitability = calculate_suitability(est_size_bytes, hw, params_b=params_b)

            # 从 repo_id 推导真实文件名（ModelScope API 对 FilePath 大小写敏感）
            filename_base = repo.get("filename_base")
            if not filename_base:
                model_part = repo_id.split("/")[-1]  # e.g., "gemma-4-E4B-it-GGUF"
                if model_part.lower().endswith("-gguf"):
                    filename_base = model_part[:-5]  # 移除 "-GGUF" 后缀
                else:
                    filename_base = repo.get("name", model_name)
            filename = f"{filename_base}-{quant}.gguf"
            download_url = modelscope_file_url(repo_id, filename)

            models_data.append({
                "repo_id": repo_id,
                "name": repo.get("name", model_name),
                "owner": owner,
                "provider": "ModelScope",
                "url": f"https://modelscope.cn/models/{repo_id}",
                "downloads": 0,
                "likes": 0,
                "description": f"精选推荐 · {repo.get('size_hint', '?')} 参数",
                "gguf_files": [{
                    "filename": filename,
                    "download_url": download_url,
                    "size_gb": round(est_size_gb, 2),
                    "suitability": suitability,
                }],
                "size_hint": repo.get("size_hint", "?"),
            })

        return models_data

    @classmethod
    async def _search_modelscope(cls, query: str, limit: int, hw: Dict[str, float]) -> List[Dict[str, Any]]:
        """ModelScope 检索：使用真实 dolphin/models API（自动补 gguf 提升命中）。"""
        models_data: List[Dict[str, Any]] = []
        ms_query = query.strip()
        if ms_query and "gguf" not in ms_query.lower():
            ms_query = f"{ms_query} GGUF"
        elif not ms_query:
            ms_query = "GGUF"

        try:
            payload = {
                "PageSize": max(limit * 2, 20),
                "PageNumber": 1,
                "SortBy": "Default",
                "Name": ms_query,
                "Criterion": [{"Category": "models", "Predicate": "contains", "Values": ["gguf"]}],
            }
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                resp = await client.put(
                    "https://modelscope.cn/api/v1/dolphin/models",
                    json=payload,
                    headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_data = data.get("Data") if isinstance(data, dict) else None
                    items: List[Dict[str, Any]] = []
                    if isinstance(raw_data, dict):
                        model_obj = raw_data.get("Model")
                        if isinstance(model_obj, dict) and isinstance(model_obj.get("Models"), list):
                            items = model_obj["Models"]
                        elif isinstance(raw_data.get("Models"), list):
                            items = raw_data["Models"]
                        elif isinstance(raw_data.get("List"), list):
                            items = raw_data["List"]
                    elif isinstance(raw_data, list):
                        items = raw_data

                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        path = str(item.get("Path") or item.get("path") or "").strip()
                        name = str(item.get("Name") or item.get("name") or "").strip()
                        repo_id = f"{path}/{name}" if (path and name and "/" not in name) else (name or str(item.get("ModelId") or "").strip())
                        if not repo_id or "gguf" not in repo_id.lower():
                            continue
                        models_data.append({
                            "provider": "ModelScope",
                            "repo_id": repo_id,
                            "name": name or repo_id.split("/")[-1],
                            "owner": path or (repo_id.split("/")[0] if "/" in repo_id else ""),
                            "url": f"https://modelscope.cn/models/{repo_id}",
                            "downloads": item.get("Downloads", 0) or item.get("downloads", 0) or 0,
                            "description": str(item.get("ChineseName") or item.get("Description") or "").strip(),
                            "gguf_files": [],
                        })
                        if len(models_data) >= limit:
                            break
                    if models_data:
                        return models_data
        except Exception as e:
            logger.debug(f"ModelScope API 搜索失败: {e}")

        return models_data


def _pick_preferred_gguf_files(raw_files: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """从 ModelScope /repo/files 列表中挑出首选 GGUF 量化（优先 Q4_K_M / UD-Q4_K_XL / Q8_0）。"""
    ggufs = [
        f for f in raw_files
        if isinstance(f, dict)
        and str(f.get("Name") or "").lower().endswith(".gguf")
        and "mmproj" not in str(f.get("Name") or "").lower()
    ]
    if not ggufs:
        return [], 0

    single_files = [f for f in ggufs if not parse_shard(str(f.get("Name") or ""))]
    if single_files:
        for pat in ("q4_k_m", "ud-q4_k_xl", "q4_k_s", "q4_k", "q5_k_m", "q8_0"):
            for f in single_files:
                if pat in str(f.get("Name") or "").lower():
                    return [f], int(f.get("Size") or 0)
        chosen = single_files[0]
        return [chosen], int(chosen.get("Size") or 0)

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for f in ggufs:
        fn = str(f.get("Name") or "")
        stem = re.sub(r"-\d{5}-of-\d{5}\.gguf$", "", fn, flags=re.IGNORECASE)
        groups.setdefault(stem, []).append(f)
    for pat in ("q4_k_m", "ud-q4_k_xl", "q4_k_s", "q8_0", ""):
        for stem, group in groups.items():
            if not pat or pat in stem.lower():
                total_bytes = sum(int(x.get("Size") or 0) for x in group)
                return group, total_bytes
    return [], 0


async def fetch_live_gguf_recommendations(
    *,
    query: str = "",
    zone: str = "all",
    page: int = 1,
    limit: int = 8,
    free_vram_gb: Optional[float] = None,
    fit_only: bool = False,
    exclude_repos: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """实时向 ModelScope 拉取最新 GGUF 仓库与文件体积，并按显存可用上限过滤/标记。"""
    import asyncio as _asyncio

    excluded = {r.strip().lower() for r in (exclude_repos or []) if r and r.strip()}
    q = (query or "").strip()
    if not q:
        zone_queries = {
            "writing": ["Qwen3.5 GGUF", "Qwen3 GGUF", "Gemma-4 GGUF"],
            "polish": ["Gemma-4 GGUF", "Gemma-3 GGUF", "Qwen3.5 GGUF"],
            "reasoning": ["DeepSeek-R1 GGUF", "Qwen3 GGUF", "QwQ GGUF"],
            "analysis": ["DeepSeek-R1 GGUF", "Qwen3 GGUF", "Qwen3.5 GGUF"],
            "long_context": ["Qwen3.5 GGUF", "Gemma-4 GGUF", "Qwen3 GGUF"],
            "lightweight": ["Qwen3-4B GGUF", "Qwen3.5-4B GGUF", "Gemma-4-E2B GGUF"],
            "general": ["Qwen3.5 GGUF", "Qwen3 GGUF", "Gemma-4 GGUF"],
            "uncensored": ["heretic GGUF", "abliterated GGUF", "uncensored GGUF"],
            "image_gen": ["Qwen-Image GGUF", "Z-Image GGUF", "FLUX GGUF"],
        }
        pool = zone_queries.get(zone, ["Qwen3.5 GGUF", "Qwen3 GGUF", "Gemma-4 GGUF", "DeepSeek-R1 GGUF"])
        q = pool[(max(1, page) - 1) % len(pool)]
    elif "gguf" not in q.lower():
        q = f"{q} GGUF"

    payload = {
        "PageSize": 20,
        "PageNumber": max(1, page),
        "SortBy": "Default",
        "Name": q,
        "Criterion": [{"Category": "models", "Predicate": "contains", "Values": ["gguf"]}],
    }

    candidates: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.put(
                "https://modelscope.cn/api/v1/dolphin/models",
                json=payload,
                headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            raw_models = (((data.get("Data") or {}).get("Model") or {}).get("Models")) or []
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                path = str(item.get("Path") or "").strip()
                name = str(item.get("Name") or "").strip()
                repo_id = f"{path}/{name}" if (path and name and "/" not in name) else name
                if not repo_id or "gguf" not in repo_id.lower():
                    continue
                if repo_id.lower() in excluded:
                    continue
                candidates.append({
                    "repo_id": repo_id,
                    "name": name or repo_id.split("/")[-1],
                    "downloads": int(item.get("Downloads") or 0),
                    "desc": str(item.get("ChineseName") or item.get("Description") or "").strip(),
                })
                if len(candidates) >= limit * 2:
                    break

            async def _resolve_repo(cand: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                rid = cand["repo_id"]
                try:
                    fr = await client.get(
                        f"https://modelscope.cn/api/v1/models/{rid}/repo/files",
                        params={"Revision": "master"},
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=6.0,
                    )
                    if fr.status_code != 200:
                        return None
                    raw_files = ((fr.json().get("Data") or {}).get("Files")) or []
                    picked, total_bytes = _pick_preferred_gguf_files(raw_files)
                    if not picked or total_bytes <= 0:
                        return None
                    filenames = [str(f.get("Name") or "") for f in picked if f.get("Name")]
                    files = build_download_files(rid, filenames)
                    if not files:
                        return None
                    size_gb = round(total_bytes / (1024 ** 3), 1)
                    params_match = re.search(r"(\d+(?:\.\d+)?[BM])", cand["name"], re.IGNORECASE)
                    params_str = params_match.group(1).upper() if params_match else ""
                    # 真源口径：文件体积 + KV + 固定开销；fits 与入选门槛同口径
                    vram_est = _vram.estimate_from_file_gb(
                        total_bytes / (1024 ** 3), _vram.parse_params_b(cand["name"])
                    )
                    fits = None if free_vram_gb is None else (
                        free_vram_gb > 0 and _vram.fits_free(vram_est, free_vram_gb)
                    )
                    if fit_only and fits is False:
                        return None
                    use_cases = _uc(zone) if zone and zone != "all" else _uc("general", "writing")
                    return {
                        "name": cand["name"].removesuffix("-GGUF").removesuffix("-gguf"),
                        "zone": zone if zone and zone != "all" else "general",
                        "zone_label": use_cases[0]["label"] if use_cases else "全能助手",
                        "use_cases": use_cases,
                        "tag": f"ModelScope · {cand['downloads']:,} 下载" if cand["downloads"] else "ModelScope 实时发现",
                        "params": params_str,
                        "size_gb": size_gb,
                        "vram_estimate_gb": vram_est,
                        "fits_free_vram": fits,
                        "download_url": files[0]["download_url"],
                        "repo_path": rid,
                        "is_sharded": len(files) > 1,
                        "shard_count": files[0]["shard_count"],
                        "files": files,
                        "description": cand["desc"] or f"来自 ModelScope 实时检索（{rid}）",
                    }
                except Exception as exc:
                    logger.debug("fetch_live_gguf_recommendations 解析 %s 跳过: %s", rid, exc)
                    return None

            resolved = await _asyncio.gather(*(_resolve_repo(c) for c in candidates))
            items = [r for r in resolved if r is not None]
            items.sort(key=lambda it: (it["fits_free_vram"] is False, -it["size_gb"]))
            return items[:limit]
    except Exception as e:
        logger.debug("fetch_live_gguf_recommendations 失败: %s", e)
        return []
